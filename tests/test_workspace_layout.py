"""Workflows sit among the experiments without being one; the user's versions of installed settings are overrides."""
import pytest

from src.app.components.installer import HubInstaller
from src.app.config_resolution import ConfigurationError, configuration_context
from src.app.pipeline.launch_config import frozen_config
from src.app.workspace import workspace_layout
from test_override_lifecycle import release
from workspace_helpers import workspace_paths


@pytest.fixture
def paths(tmp_path, monkeypatch):
    paths = workspace_paths(tmp_path / "workspace")
    monkeypatch.setenv("THETA_WORKSPACE", str(paths.root))
    for file in (paths.experiments / "group/run.yaml", paths.workflows / "group/chain.yaml", paths.profiles / "model/mine.yaml"):
        file.parent.mkdir(parents=True)
        file.write_text("{}\n")
    return paths


def test_each_config_file_has_one_selector(paths):
    files = {"experiment/group/run.yaml": paths.root / "experiments/group/run.yaml",
             "workflow/group/chain.yaml": paths.root / "experiments/workflows/group/chain.yaml",
             "model/mine.yaml": paths.root / "overrides/configs/model/mine.yaml"}
    for selector, file in files.items():
        assert paths.config_location(selector) == file and paths.config_selector(file) == selector
    assert paths.config_selector(paths.experiments) == "experiment" and paths.config_location("experiment") == paths.experiments
    assert paths.config_selector(paths.workflows) == "workflow" and paths.config_selector(paths.profiles) is None
    resolver = paths.config_resolver()
    assert set(files) <= set(resolver.selectors())
    assert resolver.selectors("experiment") == ["experiment/group/run.yaml"]
    assert resolver.resolve("experiment/workflows/group/chain") is None


def test_a_launch_snapshot_keeps_workflows_apart_from_experiments(paths):
    with frozen_config(paths) as snapshot:
        assert paths.workflows == snapshot / "workflow" and (paths.workflows / "group/chain.yaml").is_file()
        assert (paths.experiments / "group/run.yaml").is_file() and not (paths.experiments / "workflows").exists()
        assert paths.config_resolver().selectors("experiment") == ["experiment/group/run.yaml"]


@pytest.mark.parametrize("group,home", [("experiment", "experiments"), ("workflow", "workflows")])
def test_overrides_hold_neither_experiments_nor_workflows(paths, group, home):
    stray = paths.profiles / group / "stray.yaml"
    stray.parent.mkdir()
    stray.write_text("{}\n")
    assert paths.config_resolver().resolve(f"{group}/stray") is None
    with pytest.raises(ConfigurationError, match=workspace_layout(home)):
        with configuration_context(paths):
            pass


def test_experiment_tree_leaves_workflows_to_their_panel(paths):
    from PyQt6.QtWidgets import QApplication
    from frontend.config_model import ConfigTree
    from frontend.config_tree import ConfigTreeWidget
    app = QApplication.instance() or QApplication([])  # noqa: F841 (kept alive for the widgets)
    tree = ConfigTreeWidget(root_dir=paths.profiles, mode="experiments")
    try:
        assert tree.get_available_groups() == ["group"]
        assert [tree.tree.topLevelItem(i).text(0) for i in range(tree.tree.topLevelItemCount())] == ["group"]
    finally:
        tree.close()
    assert ConfigTree(paths.profiles).experiment_groups == ["group"]


def test_edit_your_version_opens_an_override_of_an_installed_component(paths, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QApplication, QPushButton
    from frontend.components_panel import ComponentsPanel
    app = QApplication.instance() or QApplication([])  # noqa: F841 (kept alive for the widgets)
    HubInstaller(paths.root, paths.data_dir).install(release(tmp_path, "1.0.0", 17), install_dependencies=False)
    selector = "model/boundary.yaml"
    installed = paths.installed_components / "boundary-net/configs" / selector
    panel = ComponentsPanel()
    try:
        panel.on_component_selected(installed, selector)
        assert panel.viewer._hub_read_only()
        button = next(b for b in panel.viewer.findChildren(QPushButton) if b.text() == "Edit your version")
        assert button.isEnabled()
        button.click()
        mine = paths.profiles / selector
        assert mine.read_text() == installed.read_text()
        assert panel.active_path == panel.viewer.current_path == mine and not panel.viewer._hub_read_only()
        assert paths.config_resolver().resolve(selector).file == mine
        assert panel.document_tabs.keys().count(selector) == 1
    finally:
        panel.close()
