"""Component Hub navigation and first-load window behavior."""

from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtWidgets import QApplication, QWidget

from frontend.hub.client import HubClient
from frontend.hub.dialog import HubView
from src.app.components.models import HubComponent
from src.app.workspace import WorkspacePaths


class WindowShowRecorder(QObject):
    def __init__(self):
        super().__init__()
        self.windows = []

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            # Record immediately: layout insertion can reparent and hide a window
            # before QApplication.topLevelWidgets() would see it after loading.
            self.windows.append((type(watched).__name__, watched.windowTitle()))
        return False


def test_components_globe_opens_hub_panel(own_workspace, monkeypatch):
    app = QApplication.instance() or QApplication([])
    from frontend.app import Window
    from frontend.component_actions import ComponentDevelopmentActions
    from frontend.plugins.context import PluginContext

    paths = WorkspacePaths(own_workspace)
    window = Window(paths.data_dir, workspace=paths.root)
    try:
        window.show()
        components = window.components_panel
        hub = window.component_hub_panel
        hub_tab = window.tabs.tabs["component_hub"]
        assert hub_tab["icon"] == "hub"
        assert not hub_tab["button"].icon().isNull()
        assert not components.btn_hub.isCheckable()
        assert hub.hub_view is None

        window.tabs.setCurrentWidget(components)
        rel_path = "plot/thetalib/tuning.yaml"
        assert components.components_tree.select_file(rel_path)
        components.viewer.raw_data["dpi"] = 240
        components.viewer.is_dirty = True

        components.btn_hub.click()
        app.processEvents()
        assert window.tabs.currentWidget() is hub
        assert hub_tab["button"].isChecked()
        assert hub.hub_view.isVisible()
        assert hub.hub_view.client is window.hub_client
        assert "dpi: 240" in (paths.config_location(rel_path)).read_text()

        components.reload_components(target_rel_path=rel_path)
        assert window.tabs.currentWidget() is hub

        hub.hub_view.btn_search.click()
        hub.hub_view.search_input.setText("example")
        window.tabs.tabs["components"]["button"].click()
        assert window.tabs.currentWidget() is components
        assert components.active_rel_path == rel_path
        hub_tab["button"].click()
        assert window.tabs.currentWidget() is hub
        assert hub.hub_view.search_input.isVisible()
        assert hub.hub_view.search_input.text() == "example"

        window.tabs.setCurrentWidget(components)
        context = PluginContext("test", window, paths.data_dir / "test.json")
        context.open_component_hub()
        assert window.tabs.currentWidget() is hub

        copy_sources = []
        monkeypatch.setattr(components.components_tree, "begin_deep_copy_component", copy_sources.append)
        config = paths.config_location(rel_path)
        ComponentDevelopmentActions(paths.root, hub.hub_view, window.hub_client).deep_copy(config)
        assert window.tabs.currentWidget() is components
        assert copy_sources == [config]
    finally:
        window.close()
        app.processEvents()


def test_first_hub_load_does_not_flash_windows(tmp_path):
    app = QApplication.instance() or QApplication([])
    client = HubClient(tmp_path, tmp_path / '.thetaide')
    view = HubView(client)
    view.show()
    app.processEvents()
    recorder = WindowShowRecorder()
    app.installEventFilter(recorder)
    try:
        client.components = [
            HubComponent(id=kind, name=kind.title(), kind=kind, version='1.0.0')
            for kind in ('model', 'method', 'env', 'data', 'eval', 'plot', 'suite', 'experiment', 'plugin')
        ]
        # First delivery builds cards; subsequent deliveries reuse them.
        for _ in range(2):
            client.indexLoaded.emit(client.components)
            app.processEvents()
        assert len(view.cards) == len(client.components) - 1
        assert 'plugin' not in view.cards  # app plugins are in the plugin Hub
        assert view.cards['model'].act_copy.isVisible()
        assert not view.cards['experiment'].act_copy.isVisible()
        assert recorder.windows == []
    finally:
        app.removeEventFilter(recorder)
        view.close()
        view.deleteLater()
