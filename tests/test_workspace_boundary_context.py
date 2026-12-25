import json

import pytest

from src.app.workspace import WorkspacePaths
from src.app.pipeline.datasets import resolve_dataset_for_method
from src.app.workspace_inventory import inventory
from src.app.workspace import workspace_layout
from workspace_helpers import workspace_paths


def test_a_relative_dataset_path_is_anchored_to_its_workspace(tmp_path, monkeypatch):
    first, second = (WorkspacePaths(tmp_path / name, application=tmp_path / "app") for name in ("one", "two"))
    unrelated = tmp_path / "cwd"
    unrelated.mkdir()
    monkeypatch.chdir(unrelated)
    cfg = {"dataset_path": workspace_layout("datasets", "iris.npz")}
    for paths in (first, second):
        with pytest.raises(FileNotFoundError, match="Check dataset_path"):
            resolve_dataset_for_method("method", {}, cfg, paths=paths)
        target = paths.datasets / "iris.npz"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"dataset sentinel")
        assert resolve_dataset_for_method("method", {}, cfg, paths=paths) == target


def test_dataset_path_is_the_only_dataset_home(tmp_path):
    paths = workspace_paths(tmp_path / "workspace")
    (paths.datasets).mkdir(parents=True)
    (paths.datasets / "iris.npz").write_bytes(b"x")
    with pytest.raises(FileNotFoundError, match="set the experiment's dataset_path"):
        resolve_dataset_for_method("method", {}, {"env": {"dataset_name": "iris"}}, paths=paths)


def test_explicit_external_input_is_preserved(tmp_path):
    paths = workspace_paths(tmp_path / "workspace")
    external = tmp_path / "external.npz"
    external.write_bytes(b"external sentinel")
    assert resolve_dataset_for_method("method", {}, {"dataset_path": str(external)}, paths=paths) == external


def test_inventory_preserves_ignored_bytes_modes_and_external_references(tmp_path):
    paths = workspace_paths(tmp_path / "workspace", application=tmp_path / "application")
    dataset = paths.datasets / "ignored.npz"
    dataset.parent.mkdir(parents=True)
    dataset.write_bytes(b"ignored local input")
    dataset.chmod(0o640)
    recipe = paths.experiments / "ignored.yaml"
    recipe.parent.mkdir(parents=True)
    recipe.write_text("dataset_path: /external/data.npz\n")
    first = inventory(paths)
    assert inventory(paths) == first
    record = next(item for item in first["files"] if item["path"] == workspace_layout("datasets", "ignored.npz"))
    assert record["mode"] == 0o640
    assert record["tracked"] is False
    assert next(item for item in first["files"] if item["path"] == workspace_layout("experiments", "ignored.yaml"))["selector"] == "experiment/ignored.yaml"
    assert first["dataset_references"] == [{"file": workspace_layout("experiments", "ignored.yaml"), "field": "dataset_path",
                                               "value": "/external/data.npz", "external": True}]
    assert dataset.read_bytes() == b"ignored local input"


def test_inventory_anchors_installed_files_to_the_shared_store(tmp_path):
    paths = WorkspacePaths(tmp_path / "workspace", application=tmp_path / "app", store=tmp_path / "store")
    paths.root.mkdir()
    package_file = paths.installed_components / "example" / "component.py"
    package_file.parent.mkdir(parents=True)
    package_file.write_text("value = 42\n")
    report = inventory(paths)
    assert report["store"] == str(paths.store)
    [(origin, relative)] = [(item["origin"], item["path"]) for item in report["files"]]
    assert origin == "store"
    assert relative == package_file.relative_to(paths.store).as_posix()


def test_plot_and_component_export_consume_effective_profiles_from_two_workspaces(tmp_path, monkeypatch):
    from src.app.core.plotting.base import BasePlotter
    from src.app.services.component_exporter import ComponentExporter, ComponentExportOptions
    from src.app.components.configuration import ConfigurationFiles
    from test_config_provenance import provider
    from zipfile import ZipFile
    unrelated = tmp_path / 'launch'
    unrelated.mkdir()
    monkeypatch.chdir(unrelated)
    for width, name in enumerate(('one', 'two'), 17):
        paths = WorkspacePaths(tmp_path / name)
        provider(paths, 'independent', width)
        (paths.experiments / 'probe').mkdir(parents=True)
        (paths.experiments / 'probe/run.yaml').write_text(f'group: probe\nseed: {width}\n')
        override = ConfigurationFiles(paths).create_override('model/fixture/net')
        override.write_text(f'architecture: net\nwidth: {width + 10}\n')
        result = ComponentExporter(paths).export(override, ComponentExportOptions(output_path=paths.root / 'model.zip'))
        assert result.success, result.error
        with ZipFile(result.export_path) as archive:
            assert f'width: {width + 10}' in archive.read('configs/model/fixture/net.yaml').decode()
        plotter = BasePlotter('manager', paths=paths)
        assert plotter.get_experiment_config('probe/run')['seed'] == width
        saved = paths.results / 'logs/probe/run/config.yaml'
        saved.parent.mkdir(parents=True)
        saved.write_text(f'group: probe\nseed: {width + 100}\n')
        assert plotter.get_experiment_config('probe/run')['seed'] == width + 100
    assert not list(unrelated.iterdir())


def test_site_template_configuration_creates_user_override(tmp_path):
    from src.app.sites.catalog import configure, load, defaults_path
    from component_fixtures import install_fixture
    paths = WorkspacePaths(tmp_path)
    install_fixture(paths, "template-site", tmp_path / "archives")
    resolved = paths.config_resolver().resolve('site/lattice/_defaults.yaml', required=True)
    assert resolved.package.id == 'template-site'
    original = resolved.file.read_bytes()
    configure(paths, 'lattice/default', {'host': 'test-alias', 'remote_root': '/scratch/test'})
    assert resolved.file.read_bytes() == original
    # Only your own settings are copied: the cluster's still come from the package and its updates.
    assert (paths.profiles / 'site/lattice/_user.yaml').is_file()
    assert defaults_path(paths, 'lattice/default') == resolved.file
    assert load(paths, 'lattice/default')['connection']['host'] == 'test-alias'
    assert not paths.components.exists()


def test_plotters_receive_the_workspace_explicitly(tmp_path):
    from src.app.core.plotting.base import BasePlotter
    class Plotter(BasePlotter):
        def __init__(self, *, paths): super().__init__('manager', paths=paths)
    paths = WorkspacePaths(tmp_path)
    assert Plotter(paths=paths).workspace == paths
    class NoWorkspace(BasePlotter):
        def __init__(self): super().__init__('manager')
    with pytest.raises(TypeError, match='paths'):
        NoWorkspace()


def test_plot_worker_environment_uses_explicit_workspace(tmp_path, monkeypatch):
    from src.app.pipeline.runtime import get_subprocess_env, get_pythonpath_entries
    first, second = workspace_paths(tmp_path / 'one'), workspace_paths(tmp_path / 'two')
    monkeypatch.setenv('THETA_WORKSPACE', str(first.root))
    env = get_subprocess_env(paths=second)
    assert env['THETA_WORKSPACE'] == str(second.root)
    assert env['THETA_DATA_DIR'] == str(second.data_dir)
    assert get_pythonpath_entries(paths=second)[0] == str(second.application)


def test_editor_group_metadata_uses_usr_profile(tmp_path):
    from frontend.config_model import ConfigTree
    paths = WorkspacePaths(tmp_path)
    base = paths.experiments / 'example/_base.yaml'
    base.parent.mkdir(parents=True)
    base.write_text('# @package _global_\nparadigm: supervised\nenv: example\nmethods: {first: {model: example}}\n')
    group = ConfigTree(paths.profiles, workspace=paths).group('example')
    assert group.has_base and group.paradigm == 'supervised'
    assert group.env == 'example' and group.base_methods['first']['model'] == 'example'
