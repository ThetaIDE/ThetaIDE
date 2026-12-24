"""Package format v3 and the workspace layout, end to end."""
import json
import zipfile

import pytest
from workspace_helpers import workspace

from src.app.components.installer import HubInstaller
from src.app.components.models import HubComponent, ReleaseInfo
from src.app.pipeline.compose import compose_experiment
from src.app.workspace import WorkspacePaths, workspace_layout


def authored_model(workspace):
    root = workspace / workspace_layout("components", "roundtrip")
    (root / "configs/model/roundtrip").mkdir(parents=True)
    (root / "model.py").write_text("class Model:\n    value = 5\n")
    (root / "configs/model/roundtrip/default.yaml").write_text("architecture: roundtrip\nwidth: 8\n")
    (root / ".theta_component.json").write_text(json.dumps({
        "id": "roundtrip", "name": "Round trip", "kind": "model", "version": "1.0.0",
        "storage_version": 3, "api_version": 1,
        "capabilities": [{"id": "roundtrip", "kind": "model", "entry_point": "model.py:Model"}],
        "payload": {"implementations": ["model.py"], "resources": [],
                    "configs": {"model/roundtrip/default.yaml": "configs/model/roundtrip/default.yaml"}},
        "config_path": "model/roundtrip/default.yaml"}))
    return root / "configs/model/roundtrip/default.yaml"


def test_v3_export_install_resolve_override_and_uninstall(tmp_path):
    from src.app.services.component_exporter import ComponentExporter, ComponentExportOptions
    source = tmp_path / "author"
    profile = authored_model(source)
    archive = tmp_path / "roundtrip.zip"
    result = ComponentExporter(workspace_root=source).export(
        profile, options=ComponentExportOptions(export_format="zip", output_path=archive, version="1.0.0"))
    assert result.success, result.error
    with zipfile.ZipFile(archive) as bundle:
        meta = json.loads(bundle.read(".theta_component.json"))
    assert meta["storage_version"] == 3
    assert set(meta["payload"]["configs"]) == {"model/roundtrip/default.yaml"}

    installer = HubInstaller(workspace(tmp_path / "workspace"), tmp_path / "state")
    component = HubComponent.from_dict(meta)
    component.releases = {"1.0.0": ReleaseInfo("1.0.0", archive.as_uri(), "")}
    assert installer.install(component, install_dependencies=False)
    paths = installer.paths
    resolved = paths.config_resolver().resolve("model/roundtrip/default.yaml", required=True)
    assert resolved.package.id == "roundtrip" and resolved.origin != "workspace"
    assert resolved.file.is_relative_to(installer.resolve_target_dir(component))
    assert not paths.profiles.exists(), "installing never writes the user's config root"

    from src.app.components.configuration import ConfigurationFiles
    override = ConfigurationFiles(paths).create_override("model/roundtrip/default.yaml")
    override.write_text("architecture: roundtrip\nwidth: 99\n")
    assert paths.resolve_config("model/roundtrip/default.yaml") == override
    assert installer.uninstall(component)
    assert paths.config_resolver().resolve("model/roundtrip/default.yaml").file == override
    assert override.read_text() == "architecture: roundtrip\nwidth: 99\n"
    assert not (paths.root / "in").exists()


def test_storage_2_archives_are_rejected(tmp_path):
    meta = {"id": "old", "name": "Old", "kind": "model", "version": "1.0.0", "storage_version": 2, "api_version": 1,
            "capabilities": [{"id": "old", "kind": "model", "entry_point": "model.py:Model"}],
            "payload": {"implementations": ["model.py"], "resources": [],
                        "configs": {"model/old.yaml": "configs/model/old.yaml"}}}
    archive = tmp_path / "old.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(".theta_component.json", json.dumps(meta))
        bundle.writestr("model.py", "class Model: pass\n")
        bundle.writestr("configs/model/old.yaml", "architecture: old\n")
    installer = HubInstaller(workspace(tmp_path / "workspace"), tmp_path / "state")
    component = HubComponent.from_dict(meta)
    component.releases = {"1.0.0": ReleaseInfo("1.0.0", archive.as_uri(), "")}
    with pytest.raises(ValueError, match="storage_version: 3"):
        installer.install(component, install_dependencies=False)
    assert not installer.paths.installed_components.exists()


def test_composition_from_the_workspace_experiments_and_profiles(tmp_path):
    """Workspace-wide group defaults, absolute defaults, interpolation and nested group references."""
    paths = WorkspacePaths(tmp_path)
    (paths.profiles / "model/nested").mkdir(parents=True)
    (paths.profiles / "model/nested/wide.yaml").write_text("architecture: wide\nwidth: ${seed}\n")
    (paths.experiments / "group").mkdir(parents=True)
    (paths.experiments / "_base.yaml").write_text("# @package _global_\nseed: 321\n")
    (paths.experiments / "group/_base.yaml").write_text(
        "# @package _global_\ndefaults:\n  - override /model: nested/wide\n  - _self_\nno_plot: true\n")
    (paths.experiments / "group/run.yaml").write_text(
        "# @package _global_\ndefaults:\n  - _self_\nexperiment_id: run\n")
    composed = compose_experiment("group/run", workspace=paths)
    assert composed.cfg.seed == 321
    assert composed.cfg.model.architecture == "wide"
    assert composed.cfg.model.width == 321
    assert composed.cfg.no_plot is True
    assert paths.config_resolver().resolve("experiment/group/run").file == paths.experiments / "group/run.yaml"
    assert paths.config_selector(paths.experiments / "group/run.yaml") == "experiment/group/run.yaml"
    assert paths.config_selector(paths.profiles / "model/nested/wide.yaml") == "model/nested/wide.yaml"
    assert paths.config_selector(tmp_path / "elsewhere.yaml") is None


def test_experiments_in_the_profiles_folder_are_refused(tmp_path):
    from src.app.pipeline.exceptions import ConfigurationError
    paths = WorkspacePaths(tmp_path)
    paths.experiments.mkdir(parents=True)
    (paths.experiments / "run.yaml").write_text("# @package _global_\n{}\n")
    (paths.profiles / "experiment").mkdir(parents=True)
    (paths.profiles / "experiment/stray.yaml").write_text("# @package _global_\n{}\n")
    assert "experiment/stray.yaml" not in paths.config_resolver().selectors("experiment")
    with pytest.raises(ConfigurationError, match="config group experiment lives in experiments/"):
        compose_experiment("run", workspace=paths)


def test_a_workspace_cannot_replace_the_core_config(tmp_path):
    from src.app.pipeline.exceptions import ConfigurationError
    paths = WorkspacePaths(tmp_path)
    (paths.experiments).mkdir(parents=True)
    (paths.experiments / "run.yaml").write_text("# @package _global_\n{}\n")
    paths.profiles.mkdir(parents=True)
    (paths.profiles / "config.yaml").write_text("seed: 1\n")
    with pytest.raises(ConfigurationError, match="experiments/_base.yaml"):
        compose_experiment("run", workspace=paths)
    from frontend.config_model import ConfigTree
    assert ConfigTree(paths.profiles, workspace=paths)  # browsing still works; only composing stops


def test_datasets_live_in_the_workspace_datasets(tmp_path):
    paths = WorkspacePaths(tmp_path)
    assert paths.datasets == tmp_path / workspace_layout("datasets")
