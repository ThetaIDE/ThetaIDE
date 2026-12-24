"""Unit tests for component actions: opening code in editor and uninstalling/deleting components."""
from pathlib import Path
import pytest

from src.app.workspace import WorkspacePaths
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from frontend.component_actions import (
    find_component_assets,
    DeleteComponentDialog,
)
from frontend.config_viewer import ConfigViewer
from frontend.config_panel.controls import SUBTLE_ICON_COLORS
from frontend.components_panel import ComponentsPanel
from frontend.sidetabs import svg_icon
from src.app.components.installer import HubInstaller
from src.app.config_resolution import ConfigResolver
from src.app.services.plugin_scaffolder import PluginScaffolder, ScaffoldOptions

from hub_test_support import native_component
from src.app.workspace import workspace_layout
from workspace_helpers import workspace


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_svg_icons_exist_and_render(qapp):
    """Test that pencil.svg and trash.svg icons exist and load properly."""
    pencil = svg_icon("pencil", SUBTLE_ICON_COLORS)
    assert not pencil.isNull()

    trash = svg_icon("trash", SUBTLE_ICON_COLORS)
    assert not trash.isNull()


def test_find_component_assets_multi_config_package(tmp_path):
    ws = tmp_path / "workspace"
    component = native_component(tmp_path, "atari-env", kind="env", configs={
        "env/atari/pong.yaml": "name: pong\n",
        "env/atari/breakout.yaml": "name: breakout\n",
    })
    installer = HubInstaller(workspace(ws), tmp_path / "state")
    installer.install(component, install_dependencies=False)
    source = installer.resolve_target_dir(component)
    first = installer.paths.resolve_config("env/atari/pong.yaml")
    assert first == source / "configs/env/atari/pong.yaml"
    assets = find_component_assets(first, "env/atari/pong.yaml", workspace_dir=ws)
    assert assets["is_component"] is True
    assert assets["is_hub_installed"] is True
    assert assets["action_type"] == "uninstall"
    assert assets["comp_name"] == component.name
    assert assets["primary_code_file"] == source / "provider.py"
    # Uninstalling removes only the package; profiles live inside it.
    assert set(assets["owned_paths"]) == {source}


def test_find_component_assets_local_scaffolded_component(tmp_path, monkeypatch):
    ws = tmp_path / "workspace"
    result = PluginScaffolder(ws).scaffold(ScaffoldOptions(name="myfirstmlp", kind="model"))
    assert result.success, result.error
    # A scaffolded component keeps its profile in its own package.
    config = ws / workspace_layout("components", "myfirstmlp/configs/model/myfirstmlp.yaml")
    code = ws / workspace_layout("components", "myfirstmlp/myfirstmlp_model.py")
    assert config.is_file() and not WorkspacePaths(ws).profiles.exists()
    def no_selector_scan(*_args, **_kwargs):
        pytest.fail("Looking up one component file must not enumerate every config selector")

    monkeypatch.setattr(ConfigResolver, "selectors", no_selector_scan)
    assets = find_component_assets(config, workspace_dir=ws)
    assert assets["is_component"] is True
    assert assets["is_hub_installed"] is False
    assert assets["action_type"] is None
    assert assets["primary_code_file"] == code
    assert set(assets["owned_paths"]) == {code.parent}


def test_find_component_assets_loose_config(tmp_path):
    """Test resolving a standalone config not tied to any component code."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / workspace_layout("profiles") / "agent").mkdir(parents=True)

    cfg = ws / workspace_layout("profiles") / "agent" / "my_custom_loose_agent.yaml"
    cfg.write_text("agent: custom\n")

    assets = find_component_assets(cfg, "agent/my_custom_loose_agent.yaml", workspace_dir=ws)
    assert assets["is_component"] is False
    assert assets["is_hub_installed"] is False
    assert assets["action_type"] == "delete_config"
    assert assets["owned_paths"] == [cfg]


def test_delete_component_dialog(qapp, tmp_path):
    """Test DeleteComponentDialog interactions."""
    files = [tmp_path / "foo.yaml", tmp_path / "src" / "foo"]

    # A standalone config has its own delete confirmation.
    dlg_local = DeleteComponentDialog("myfirstmlp", files)
    assert dlg_local.windowTitle() == "Delete Configuration"
    assert dlg_local.dont_ask_again is False
    dlg_local.chk_dont_ask.setChecked(True)
    dlg_local._on_confirm()
    assert dlg_local.dont_ask_again is True
    dlg_local.deleteLater()

    # Hub component: should say "Uninstall Component"
    dlg_hub = DeleteComponentDialog("Atari", files, is_hub_installed=True)
    assert "Uninstall Component" in dlg_hub.windowTitle()
    dlg_hub.deleteLater()


def test_config_viewer_component_buttons(qapp, tmp_path):
    """Test btn_edit_code, btn_export_component, and btn_delete_component layout and visibility."""
    viewer = ConfigViewer()
    assert hasattr(viewer, "btn_edit_code")
    assert hasattr(viewer, "btn_export_component")
    assert hasattr(viewer, "btn_delete_component")

    # In default mode (not component mode), buttons are hidden
    cfg = tmp_path / "test.yaml"
    cfg.write_text("key: value\n")
    viewer.load_file(cfg, "test.yaml")
    assert viewer.btn_edit_code.isHidden()
    assert viewer.btn_export_component.isHidden()
    assert viewer.btn_delete_component.isHidden()

    # In component mode, buttons are shown when a file is loaded
    viewer.is_component_mode = True
    viewer.load_file(cfg, "test.yaml")
    assert not viewer.btn_edit_code.isHidden()
    assert not viewer.btn_export_component.isHidden()
    assert not viewer.btn_delete_component.isHidden()

    # Verify relative layout: pencil -> export -> trash
    hb_layout = viewer.header_bar.layout()
    idx_pencil = -1
    idx_export = -1
    idx_trash = -1
    for i in range(hb_layout.count()):
        w = hb_layout.itemAt(i).widget()
        if w is viewer.btn_edit_code:
            idx_pencil = i
        elif w is viewer.btn_export_component:
            idx_export = i
        elif w is viewer.btn_delete_component:
            idx_trash = i

    assert idx_pencil != -1
    assert idx_export != -1
    assert idx_trash != -1
    assert idx_pencil < idx_export < idx_trash
    assert idx_export == idx_pencil + 1
    assert idx_trash == idx_export + 1

    viewer.deleteLater()


def test_components_panel_integration(qapp, tmp_path, monkeypatch):
    """Test ComponentsPanel wiring for editor opening, auto-save on navigation, and component export/deletion."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    ws = workspace(tmp_path / "ws")
    monkeypatch.setenv("THETA_WORKSPACE", str(ws))
    monkeypatch.setenv("THETA_DATA_DIR", str(ws / ".thetaide"))
    result = PluginScaffolder(ws).scaffold(ScaffoldOptions(name="sample_mlp", kind="model"))
    assert result.success, result.error
    cfg = ws / workspace_layout("components", "sample_mlp/configs/model/sample_mlp.yaml")
    cfg.write_text("architecture: sample_mlp\nhidden_sizes: [64, 64]\n")
    cfg2 = WorkspacePaths(ws).profiles / "model/another_model.yaml"
    cfg2.parent.mkdir(parents=True)
    cfg2.write_text("architecture: another_model\n")
    code_dir = ws / workspace_layout("components", "sample_mlp")
    code_file = code_dir / "sample_mlp_model.py"

    panel = ComponentsPanel()
    # Point tree to test root
    panel.components_tree.root_dir = WorkspacePaths(ws).profiles
    panel.on_component_selected(cfg, "model/sample_mlp.yaml")

    # Assert viewer is in component mode and buttons are visible
    assert panel.viewer.is_component_mode is True
    assert not panel.viewer.btn_edit_code.isHidden()
    assert not panel.viewer.btn_export_component.isHidden()
    assert panel.viewer.btn_delete_component.isHidden()

    # Test auto-save when switching components
    panel.viewer.raw_data["hidden_sizes"] = [128, 128]
    panel.viewer.is_dirty = True
    panel.resize(1000, 600)
    panel.show()
    tree = panel.components_tree.tree
    item = panel.components_tree.find_file_item("model/another_model.yaml")
    tree.scrollToItem(item)
    qapp.processEvents()
    pos = tree.visualItemRect(item).center()
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert panel.viewer.current_path == cfg2 and panel.document_tabs.keys() == ["model/another_model.yaml"]
    QTest.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    # Verify cfg was automatically saved with the modified hidden_sizes
    assert "128" in cfg.read_text()
    tabs = panel.document_tabs
    assert set(tabs.keys()) == {"model/sample_mlp.yaml", "model/another_model.yaml"}

    # Switch back from the strip, then reopen from the tree without duplicating the tab.
    tabs.bar.setCurrentIndex(tabs.keys().index("model/sample_mlp.yaml"))
    assert panel.viewer.current_path == cfg
    panel.on_component_selected(cfg, "model/sample_mlp.yaml")
    assert len(tabs.keys()) == 2

    # Test open in editor
    opened_targets = []
    monkeypatch.setattr("frontend.component_actions.open_in_editor", lambda p: opened_targets.append(p) or True)
    panel.open_active_component_in_editor()
    assert len(opened_targets) == 1
    assert opened_targets[0] == code_file.parent
    assert (ws / ".thetaide/archive/components/context/sample_mlp.md").is_file()

    # Test export component dialog wiring
    from frontend.export_dialog import ExportComponentDialog
    from src.app.services.component_exporter import ComponentExportResult
    mock_res = ComponentExportResult(success=True, export_path=tmp_path / "export.zip", files_included=["file1"])
    monkeypatch.setattr(ExportComponentDialog, "exec", lambda self: 1)
    monkeypatch.setattr(ExportComponentDialog, "__init__", lambda self, *args, **kwargs: setattr(self, "export_result", mock_res) or setattr(self, "comp_name", "SampleMLP") or None)
    monkeypatch.setattr("PyQt6.QtWidgets.QMessageBox.information", lambda *args, **kwargs: None)
    panel.prompt_export_active_component()

    # Calling the removal action directly must also protect authored source.
    panel.prompt_delete_active_component()

    assert cfg.exists()
    assert code_file.exists()

    panel.deleteLater()


def test_standard_model_actor_critic_wrapper():
    """Test that StandardModelActorCriticWrapper adapts a pure standard model (only forward()) to RL protocols."""
    import torch
    import torch.nn as nn
    from src.app.core.protocols import StandardModelActorCriticWrapper

    class PureForwardModel(nn.Module):
        def __init__(self):
            super().__init__()
            self.linear = nn.Linear(4, 2)

        def forward(self, x, **kwargs):
            return self.linear(x)

    model = PureForwardModel()
    wrapper = StandardModelActorCriticWrapper(model, obs_dim=4, n_actions=2)

    obs = torch.randn(5, 4)
    res = wrapper.get_action_and_value(obs)
    assert res.action.shape == (5,)
    assert res.logprob.shape == (5,)
    assert res.value.shape == (5, 1)

    probs = wrapper.get_action_probs(obs)
    assert probs.shape == (5, 2)
    assert torch.allclose(probs.sum(dim=-1), torch.ones(5))


def test_hub_views_split_experiment_components_from_app_plugins(qapp, tmp_path):
    """Verify both Hub views show the appropriate kinds from the shared registry."""
    from frontend.hub.client import HubClient
    from frontend.hub.dialog import HubView
    from src.app.components.models import HubComponent

    client = HubClient(workspace_dir=tmp_path, data_dir=tmp_path / ".thetaide")
    # Mock components across all kinds
    client.components = [
        HubComponent(id="obsidian-notes", name="Obsidian", kind="plugin", version="0.1.0"),
        HubComponent(id="antigravity", name="Antigravity", kind="plugin", version="0.1.5"),
        HubComponent(id="dnn", name="DNN", kind="model", version="1.0.0"),
        HubComponent(id="sb3-suite", name="SB3 Suite", kind="method", version="1.0.0"),
        HubComponent(id="atari-env", name="Atari", kind="env", version="1.0.0"),
        HubComponent(id="basic_suite", name="Basic Suite", kind="suite", version="1.0.0"),
    ]

    # 1. Component Hub: experiment components only
    view_comp = HubView(client, audience="components")
    view_comp._populate_cards(client.components)
    assert {c.component.kind for c in view_comp.cards.values()} == {"suite", "model", "method", "env"}
    kinds = view_comp.kind_list
    assert [kinds.item(i).text() for i in range(kinds.count())] == [
        "All kinds", "Algorithms", "Environments", "Models", "Suites"]

    # 2. Plugin Hub: app plugins only
    view_plug = HubView(client, audience="plugins")
    view_plug._populate_cards(client.components)
    assert {c.component.kind for c in view_plug.cards.values()} == {"plugin"}
    assert view_plug.kind_list.isHidden()  # plugins are the only kind

    view_comp.deleteLater()
    view_plug.deleteLater()


