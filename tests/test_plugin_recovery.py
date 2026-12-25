"""Plugins that fail, change or cannot be read while Theta runs: nothing is left behind or lost."""
import json
import os
import time
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
pytest.importorskip("PyQt6")
from PyQt6.QtCore import QEvent, QProcess, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QMessageBox, QToolButton, QWidget

QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
app = QApplication.instance() or QApplication(["theta-tests"])

from frontend.app import Window
from frontend.hub.dialog import HubComponentCard
from src.app.components.installer import HubInstaller
from src.app.components.models import HubComponent, ReleaseInfo
from src.app.workspace import WorkspacePaths
from workspace_helpers import workspace

SOURCE = '''
from PyQt6.QtWidgets import QLabel
from src.app.api.desktop import Plugin

class Panel(Plugin):
    def activate(self, context):
        self.context, self.runs = context, []
        context.add_sidebar_tab("{panel}", QLabel("{id}"), "{id}")
        context.register_command("{id}.run", "Run {id}", lambda: self.runs.append(1), default_hotkey={hotkey!r})
        {activate}
    def deactivate(self):
        {deactivate}
{extra}
'''


def package(root, plugin_id, version="1.0.0", *, panel=None, hotkey=None, activate="pass", deactivate="pass",
            extra="", **manifest):
    """Write a plugin package folder and return its manifest."""
    meta = {"id": plugin_id, "name": plugin_id.title(), "kind": "plugin", "version": version, "storage_version": 3,
            "api_version": 1, "payload": {"implementations": ["__init__.py"], "resources": [], "configs": {}},
            "capabilities": [{"id": plugin_id, "kind": "plugin", "entry_point": "__init__.py:Panel"}], **manifest}
    root.mkdir(parents=True, exist_ok=True)
    (root / ".theta_component.json").write_text(json.dumps(meta))
    (root / "plugin.json").write_text(json.dumps({"id": plugin_id, "name": plugin_id.title(), "sdk": ">=3.0,<4"}))
    (root / "__init__.py").write_text(SOURCE.format(id=plugin_id, panel=panel or plugin_id, hotkey=hotkey,
                                                    activate=activate, deactivate=deactivate, extra=extra))
    return meta


def release(tmp_path, plugin_id, version="1.0.0", *, sha256="", **options):
    """A Hub listing whose release is a local archive."""
    root = tmp_path / f"source-{plugin_id}-{version}"
    meta = package(root, plugin_id, version, **options)
    archive = tmp_path / f"{plugin_id}-{version}.zip"
    with ZipFile(archive, "w") as bundle:
        for file in root.iterdir():
            bundle.write(file, file.name)
    component = HubComponent.from_dict(meta)
    component.releases = {version: ReleaseInfo(version, archive.as_uri(), sha256)}
    return component


@pytest.fixture
def ide(tmp_path, monkeypatch):
    root = workspace(tmp_path / "workspace")
    monkeypatch.setattr("frontend.hub.client.HubClient.fetch_index_async", lambda *a, **k: None)
    installer = HubInstaller(root, WorkspacePaths(root).data_dir)
    windows = []

    def install(plugin_id, version="1.0.0", **options):
        component = release(tmp_path, plugin_id, version, **options)
        installer.install(component, install_dependencies=False)
        return installer.resolve_target_dir(component)

    def open_window(*enabled):
        window = Window(data_dir=tmp_path, workspace=root)
        windows.append(window)
        for pid in enabled:
            assert window.plugin_manager.enable_plugin(pid), window.plugin_manager.errors
        return window

    def hub(window, action, component):
        """Run a Hub operation to its end and return (success, message)."""
        done, client = [], window.hub_client
        client.components = [component]
        client.refresh_installed_status()
        signal = client.installFinished if action == "install" else client.uninstallFinished
        signal.connect(lambda *result: done.append(result))
        getattr(client, f"{action}_async")(component)
        deadline = time.monotonic() + 20
        while not done and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        assert done, "the operation never finished"
        return done[0][1:]

    yield SimpleNamespace(root=root, tmp=tmp_path, installer=installer, install=install, open=open_window, hub=hub)
    for window in windows:
        window.close()


def tooltips(window, plugin_id):
    window.settings_view.build_pages()
    window.refresh_plugins_ui()
    cards = window.plugin_cards
    card = next(cards.itemAt(i).widget() for i in range(cards.count())
                if cards.itemAt(i).widget().property("configSection") == plugin_id)
    return [button.toolTip() for button in card.findChildren(QToolButton)]


def answer(monkeypatch):
    """Say yes to questions; return the (title, text) of each question and warning."""
    asked, warned = [], []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda _p, title, text, *a: asked.append((title, text)) or QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, title, text, *a: warned.append(text))
    return asked, warned


# ── the Hub changes a plugin that is running ─────────────────────────────────

def test_the_hub_updates_a_running_plugin_and_keeps_its_place(ide):
    ide.install("alpha")
    window = ide.open("alpha")
    order = ["alpha", *(tab for tab in window.tabs.tab_order if tab != "alpha")]
    window.tabs.apply_tab_order(order)
    window.tabs.new_bin(["alpha"], name="Mine")
    window.save_layout()
    window.tabs.setCurrentWidget(window.tabs.tabs["alpha"]["widget"])
    before = (list(window.tabs.tab_order), window.tabs.bins_state())

    assert ide.hub(window, "install", release(ide.tmp, "alpha", "2.0.0"))[0]

    manager = window.plugin_manager
    assert manager.is_plugin_active("alpha") and manager.manifests["alpha"].version == "2.0.0"
    assert (list(window.tabs.tab_order), window.tabs.bins_state()) == before
    assert window.tabs.currentWidget() is window.tabs.tabs["alpha"]["widget"]
    assert "alpha" in window.settings_manager.plugins_enabled
    window.tabs.ungroup(next(iter(window.tabs.bins)))
    assert window.settings_manager.get("sidebar", "bins", default=[]) == []  # the layout is saved again


def test_a_failed_update_puts_the_running_plugin_back(ide):
    ide.install("alpha")
    window = ide.open("alpha")
    success, message = ide.hub(window, "install", release(ide.tmp, "alpha", "2.0.0", sha256="0" * 64))
    assert not success and "Checksum" in message
    assert window.plugin_manager.is_plugin_active("alpha")
    assert window.plugin_manager.manifests["alpha"].version == "1.0.0"
    assert "alpha" in window.tabs.tabs


def test_an_update_waits_for_unsaved_work(ide):
    ide.install("alpha", extra="    def can_deactivate(self): return False")
    window = ide.open("alpha")
    success, message = ide.hub(window, "install", release(ide.tmp, "alpha", "2.0.0"))
    assert not success and "unsaved work" in message
    assert window.plugin_manager.is_plugin_active("alpha") and not window._layout_held
    window.plugin_manager.instances["alpha"].can_deactivate = lambda: True


def test_updating_a_dependency_restarts_the_plugin_that_runs_it(ide):
    ide.install("base")
    ide.install("alpha", dependencies={"components": ["base"]})
    window = ide.open("alpha")
    first = window.plugin_manager.instances["alpha"]
    assert ide.hub(window, "install", release(ide.tmp, "base", "2.0.0"))[0]
    assert window.plugin_manager.instances["alpha"] is not first
    assert not window.plugin_manager.is_plugin_active("base")


def test_the_hub_uninstalls_a_running_plugin(ide):
    target = ide.install("alpha")
    window = ide.open("alpha")
    window.settings_manager.default_text_editor = "alpha"
    assert ide.hub(window, "uninstall", release(ide.tmp, "alpha"))[0]
    assert not target.exists() and "alpha" not in window.tabs.tabs
    assert "alpha" not in window.settings_manager.plugins_enabled
    assert window.settings_manager.default_text_editor == "system"


# ── uninstalling from Settings ───────────────────────────────────────────────

def test_a_linked_plugin_is_unlinked_and_its_folder_kept(ide, monkeypatch):
    from src.app.components.development import ComponentDevelopment
    folder = ide.tmp / "mine" / "alpha"
    package(folder, "alpha")
    ComponentDevelopment(ide.root).link(folder)
    window = ide.open("alpha")
    asked, warned = answer(monkeypatch)
    assert "Remove the link to Alpha" in tooltips(window, "alpha")
    window.uninstall_plugin_from_settings("alpha")
    assert str(folder) in asked[0][1] and not warned
    assert (folder / "__init__.py").is_file()
    assert WorkspacePaths(ide.root).linked_packages == ()
    assert "alpha" not in window.plugin_manager.manifests and "alpha" not in window.tabs.tabs
    assert window.statusBar().currentMessage() == "Removed the link to plugin: Alpha"


def test_a_plugin_written_in_the_workspace_has_no_uninstall_button(ide):
    package(ide.installer.paths.components / "alpha", "alpha")
    window = ide.open("alpha")
    assert not any("Uninstall" in tip or "link" in tip for tip in tooltips(window, "alpha"))
    with pytest.raises(ValueError, match="did not install"):
        window.plugin_manager.uninstall_plugin("alpha")


def test_a_refused_uninstall_says_so_and_changes_nothing(ide, monkeypatch):
    target = ide.install("base")
    ide.install("alpha", dependencies={"components": ["base"]})
    window = ide.open("base")
    order = list(window.tabs.tab_order)
    _, warned = answer(monkeypatch)
    window.uninstall_plugin_from_settings("base")
    assert "still installed" in warned[0] and "required by alpha" in warned[0]
    assert target.is_dir() and window.plugin_manager.is_plugin_active("base")
    assert list(window.tabs.tab_order) == order
    assert "Uninstalled" not in window.statusBar().currentMessage()


# ── plugins that fail ────────────────────────────────────────────────────────

SPAWN = 'self.process = context.spawn_process("/bin/sleep", ["60"]); self.process.start(); self.process.waitForStarted()'


def test_a_plugin_that_fails_to_start_leaves_nothing_and_says_why(ide):
    ide.install("alpha", activate=f"{SPAWN}; self.manifest.process = self.process; raise RuntimeError('no licence')")
    window = ide.open()
    window.settings_view.build_pages()
    window.plugin_sliders["alpha"].click()
    manager = window.plugin_manager
    assert "alpha" not in window.tabs.tabs and window.command_registry.get_command("alpha.run") is None
    process = manager.manifests["alpha"].process
    process.waitForFinished(5000)
    assert process.state() == QProcess.ProcessState.NotRunning
    assert not window.plugin_sliders["alpha"].isChecked()
    assert window.statusBar().currentMessage() == "Couldn't turn on Alpha: no licence"
    assert window.plugin_warnings["alpha"].text() == "no licence"
    ide.installer.uninstall(release(ide.tmp, "alpha"))  # nothing holds its package


def test_a_plugin_that_fails_to_stop_is_still_withdrawn(ide):
    ide.install("alpha", activate=SPAWN, deactivate="raise RuntimeError('stuck')")
    window = ide.open("alpha")
    manager = window.plugin_manager
    process = manager.instances["alpha"].process
    assert manager.disable_plugin("alpha")
    process.waitForFinished(5000)
    assert process.state() == QProcess.ProcessState.NotRunning
    assert "alpha" not in window.tabs.tabs and not manager.is_plugin_active("alpha")
    assert not manager.is_plugin_enabled("alpha") and "stuck" in manager.errors["alpha"]
    # Its code may still be running, so its files stay until Theta exits.
    with pytest.raises(RuntimeError, match="restart Theta"):
        ide.installer.uninstall(release(ide.tmp, "alpha"))


def test_closing_theta_ends_the_processes_of_a_plugin_that_fails_to_stop(ide):
    ide.install("alpha", activate=SPAWN, deactivate="raise RuntimeError('stuck')")
    window = ide.open("alpha")
    process = window.plugin_manager.instances["alpha"].process
    window.close()
    process.waitForFinished(5000)
    assert process.state() == QProcess.ProcessState.NotRunning


def test_two_plugins_cannot_share_a_panel(ide):
    ide.install("alpha", panel="shared")
    ide.install("beta", panel="shared")
    window = ide.open("alpha")
    manager = window.plugin_manager
    assert not manager.enable_plugin("beta")
    assert "'shared' is already used by Alpha" in manager.errors["beta"]
    assert window.tabs.tab_order.count("shared") == 1
    assert manager.disable_plugin("alpha") and manager.enable_plugin("beta")
    window.grab()  # paints the sidebar


# ── packages that cannot be read ─────────────────────────────────────────────

def damage(target, text="{"):
    manifest = target / ".theta_component.json"
    manifest.chmod(0o644)
    manifest.write_text(text)


@pytest.mark.parametrize("text", ["{", "[]", None])
def test_a_damaged_plugin_is_shown_and_can_be_reinstalled(ide, text):
    target = ide.install("alpha")
    if text is None:
        (target / ".theta_component.json").unlink()
    else:
        damage(target, text)
    window = ide.open()
    component = release(ide.tmp, "alpha", "2.0.0")
    if text is not None:
        assert "alpha" in window.plugin_manager.unreadable
        assert "Uninstall alpha" in tooltips(window, "alpha")
    window.hub_client.components = [component]
    window.hub_client.refresh_installed_status()
    card = HubComponentCard(component, window.hub_client)
    card.update_action_state()
    assert component.is_installed and component.installed_problem and card.source_label.text() == "Can't load"
    assert ide.hub(window, "install", component)[0]
    assert component.installed_problem is None
    assert window.plugin_manager.manifests["alpha"].version == "2.0.0" and not window.plugin_manager.unreadable
    kept = list(window.workspace_paths.state("retained_packages").glob("alpha/*/__init__.py"))
    assert len(kept) == 1  # the folder it replaced


def test_a_damaged_plugin_can_be_uninstalled(ide, monkeypatch):
    for plugin_id in ("alpha", "beta"):
        damage(ide.install(plugin_id))
    window = ide.open()
    _, warned = answer(monkeypatch)
    window.uninstall_plugin_from_settings("alpha")
    assert not warned and "alpha" not in window.plugin_manager.unreadable
    assert ide.hub(window, "uninstall", release(ide.tmp, "beta"))[0]
    assert not list(ide.installer.paths.installed_app.glob("*/__init__.py"))


def test_a_plugin_for_another_sdk_says_so(ide):
    target = ide.install("alpha")
    meta = json.loads((target / ".theta_component.json").read_text())
    damage(target, json.dumps({**meta, "compatibility": {"sdk": ">=99"}}))
    window = ide.open()
    assert "99" in window.plugin_manager.unreadable["alpha"].reason


def test_an_unreadable_plugin_keeps_its_on_or_off_choice(ide):
    target = ide.install("alpha")
    package(ide.tmp / "beta", "beta")
    manifest = (target / ".theta_component.json").read_text()
    window = ide.open("alpha")
    manager = window.plugin_manager
    manager.disable_plugin("alpha")
    manager.enabled_states["elsewhere"] = True  # a plugin only another workspace has
    damage(target)
    manager.discover()
    manager.save_states()
    damage(target, manifest)
    window.close()
    reopened = ide.open()
    assert "alpha" in reopened.settings_manager.get("plugins", "disabled")
    assert not reopened.plugin_manager.is_plugin_active("alpha")
    assert "elsewhere" in reopened.settings_manager.plugins_enabled


# ── settings button and hotkeys ──────────────────────────────────────────────

def test_only_a_plugin_with_settings_has_a_settings_button(ide):
    ide.install("alpha")
    ide.install("beta", extra="    def get_settings_widget(self, context): return QLabel('settings')")
    window = ide.open("alpha", "beta")
    assert "Alpha Settings" not in tooltips(window, "alpha")
    assert "Beta Settings" in tooltips(window, "beta")


def press(window, key, modifiers=Qt.KeyboardModifier.NoModifier, text=""):
    window.hotkey_manager.eventFilter(window, QKeyEvent(QEvent.Type.KeyPress, key, modifiers, text))


def test_a_shortcut_can_be_given_to_a_command_that_had_none(ide):
    ide.install("alpha")
    window = ide.open("alpha")
    context = window.plugin_manager.contexts["alpha"]
    assert not context._hotkey_shortcuts
    window.settings_manager.set("shortcuts", "alpha", "run", "Ctrl+Alt+J")
    app.processEvents()
    assert context._hotkey_shortcuts["alpha.run"].key().toString() == "Ctrl+Alt+J"


def test_a_command_answers_to_the_action_key(ide):
    from frontend.hotkeys import get_ctrl_modifier
    from frontend.key_hints import collect_hints
    ide.install("alpha", hotkey="Action + 6")
    window = ide.open("alpha")
    runs = window.plugin_manager.instances["alpha"].runs
    window.settings_manager.set("hotkeys", "action_key", "ctrl+b")
    press(window, Qt.Key.Key_B, get_ctrl_modifier())
    press(window, Qt.Key.Key_6, text="6")
    assert runs == [1]
    assert any(hint.title == "Run alpha" and hint.keys[-1] == "6" for hint in collect_hints(window))
    # A key the user gave to a panel stays with that panel.
    window.settings_manager.set("hotkeys", "bindings", "results", "Action + 6")
    press(window, Qt.Key.Key_B, get_ctrl_modifier())
    press(window, Qt.Key.Key_6, text="6")
    assert runs == [1]
    assert window.tabs.currentWidget() is window.tabs.tabs["results"]["widget"]
