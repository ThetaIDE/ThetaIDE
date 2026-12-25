"""An independent app plugin works through the SDK host facade alone.

The fixture plugin imports only ``src.app.api``; it never touches the host
window. Its module records every import in a marker file so tests can prove
that refused activation and headless discovery execute no plugin code.
"""
from workspace_helpers import workspace
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication

from src.app.components.installer import HubInstaller
from src.app.components.models import HubComponent, ReleaseInfo
from test_sdk_boundary import private_references

ROOT = Path(__file__).resolve().parents[1]

PLUGIN_SOURCE = '''\
from pathlib import Path

from src.app.api.desktop import Plugin, label
from src.app.api.workspace import WorkspacePaths

# Every import is recorded so tests can prove when plugin code ran.
_MARKER = Path(__file__).with_name("imported.log")
with _MARKER.open("a") as _stream:
    _stream.write("imported\\n")


class LatticeNotes(Plugin):
    def activate(self, context):
        self.context = context
        self.paths = context.workspace_paths()
        assert isinstance(self.paths, WorkspacePaths)
        self.restyled = 0
        self.opened = []
        self.actions = []
        self.widget = label("Lattice notes")
        context.add_sidebar_tab("lattice_notes", self.widget, "Lattice notes")
        context.register_command("lattice_notes.activations", "Lattice: activations", self.activations)
        context.add_appearance_listener(self.restyle)
        context.register_editor("Lattice notes", self.open_file, make_default=context.activated_explicitly,
                                actions=(self.widget, self.actions.append))
        context.set_setting("activations", context.get_setting("activations", 0) + 1)
        context.set_editor_preference("wrap_lines", True)

    def activations(self):
        return self.context.get_setting("activations")

    def restyle(self):
        self.restyled += 1

    def open_file(self, path, line=None, column=None):
        self.opened.append((Path(path), line))
        return True

    def deactivate(self):
        self.widget.deleteLater()
'''


class Tabs:
    """Minimal sidebar honoring the calls PluginContext makes."""

    def __init__(self):
        self.tabs = {}
        self.current = None

    def addTab(self, widget, text, icon=None, short=None, tab_id=None, visible=True, knowledge=None, icon_options=()):
        self.tabs[tab_id] = {"widget": widget, "text": text, "visible": visible, "knowledge": knowledge}

    def removeTab(self, tab_id):
        self.tabs.pop(tab_id, None)

    def setCurrentWidget(self, widget):
        self.current = widget


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def install_fixture(tmp_path, *, sdk=">=3.0,<4", plugin_id="lattice_notes"):
    archive = tmp_path / f"{plugin_id}.zip"
    meta = {"id": plugin_id, "name": "Lattice notes", "kind": "plugin", "version": "0.3.0",
            "storage_version": 3, "api_version": 1,
            "payload": {"implementations": ["__init__.py"], "resources": [], "configs": {}},
            "capabilities": [{"id": plugin_id, "kind": "plugin", "entry_point": "__init__.py:LatticeNotes"}]}
    with ZipFile(archive, "w") as bundle:
        bundle.writestr(".theta_component.json", json.dumps(meta))
        bundle.writestr("plugin.json", json.dumps({"id": plugin_id, "name": "Lattice notes",
                                                   "entry_point": "LatticeNotes", "sdk": sdk,
                                                   "commands": ["lattice_notes.activations"]}))
        bundle.writestr("__init__.py", PLUGIN_SOURCE)
    component = HubComponent.from_dict(meta)
    component.releases = {"0.3.0": ReleaseInfo("0.3.0", archive.as_uri(), "")}
    installer = HubInstaller(workspace(tmp_path / "workspace"), tmp_path / "state")
    installer.install(component, install_dependencies=False)
    return installer.paths, installer.resolve_target_dir(component)


def host(paths, tmp_path):
    from frontend.editor_service import EditorService
    from frontend.plugins.commands import CommandRegistry
    from frontend.plugins.manager import PluginManager
    from frontend.plugins.slots import ExtensionSlotRegistry
    from frontend.settings import SettingsManager
    from frontend.theme import ThemeManager

    settings = SettingsManager(paths.data_dir)
    logs = []
    window = SimpleNamespace(
        log=logs.append, store=SimpleNamespace(root=paths.data_dir), workspace_paths=paths,
        command_registry=CommandRegistry(), extension_slots=ExtensionSlotRegistry(), tabs=Tabs(),
        settings_manager=settings, theme_manager=ThemeManager(tmp_path / ".appearance.json"),
        editor_service=EditorService(settings))
    manager = PluginManager(window, paths=paths, settings_manager=settings)
    window.plugin_manager = manager
    manager.discover()
    return window, manager, logs


def imports(package_root):
    marker = package_root / "imported.log"
    return marker.read_text().count("imported") if marker.is_file() else 0


def test_fixture_source_uses_only_the_sdk(tmp_path):
    source = tmp_path / "plugin.py"
    source.write_text(PLUGIN_SOURCE)
    assert private_references(source) == []
    assert "window" not in PLUGIN_SOURCE


def test_independent_plugin_lifecycle_through_the_facade(qapp, tmp_path, monkeypatch):
    from frontend.launcher import invoke_plugin_command

    paths, package_root = install_fixture(tmp_path)
    monkeypatch.chdir(tmp_path)  # an unrelated CWD; the plugin must use the selected workspace
    window, manager, logs = host(paths, tmp_path)

    assert manager.command_owner("lattice_notes.activations") == "lattice_notes"
    assert imports(package_root) == 0
    assert invoke_plugin_command(window, "lattice_notes.activations"), logs
    assert imports(package_root) == 1
    plugin = manager.instances["lattice_notes"]
    assert plugin.paths.root == paths.root != Path.cwd()
    assert "lattice_notes" in window.tabs.tabs
    assert window.command_registry.get_command("lattice_notes.activations").callback() == 1
    # Explicit enabling made the plugin the default editor; host file routing reaches it.
    assert window.settings_manager.default_text_editor == "lattice_notes"
    assert window.editor_service.open_file(paths.root / "notes.md", line=3)
    assert plugin.opened == [((paths.root / "notes.md").resolve(), 3)]
    window.settings_manager.default_text_editor = "system"
    assert window.editor_service.perform_action(plugin.widget, "save")
    assert plugin.actions == ["save"]  # the active pane owns menu actions
    assert window.settings_manager.get("editor", "wrap_lines") is True
    before = plugin.restyled
    window.theme_manager.changed.emit()
    window.settings_manager.changed.emit()
    assert plugin.restyled == before + 2
    window.theme_manager.set_zoom(1.2)
    assert plugin.restyled == before + 3

    assert manager.disable_plugin("lattice_notes")
    assert "lattice_notes" not in window.tabs.tabs
    assert window.command_registry.get_command("lattice_notes.activations") is None
    assert "lattice_notes" not in dict(window.editor_service.providers())
    assert not window.editor_service.perform_action(plugin.widget, "save")
    released = plugin.restyled
    window.theme_manager.changed.emit()
    window.settings_manager.changed.emit()
    assert plugin.restyled == released  # listeners were released with the context

    # Restoring saved state is not an explicit choice: the user's default editor stays.
    window.settings_manager.default_text_editor = "system"
    manager.enabled_states["lattice_notes"] = True
    manager.initialize_plugins()
    restored = manager.instances["lattice_notes"]
    assert not manager.contexts["lattice_notes"].activated_explicitly
    assert window.settings_manager.default_text_editor == "system"
    assert restored.activations() == 2  # plugin-scoped settings persisted
    assert manager.disable_plugin("lattice_notes")


@pytest.mark.parametrize("sdk", [">=1.0,<2", ">=2.0,<3", ">=4", "definitely not a range", None])
def test_incompatible_sdk_requirement_is_refused_before_import(qapp, tmp_path, sdk):
    paths, package_root = install_fixture(tmp_path, sdk=sdk)
    window, manager, logs = host(paths, tmp_path)
    assert "lattice_notes" in manager.manifests  # discovered from metadata
    assert not manager.enable_plugin("lattice_notes")
    assert any("sdk" in line.lower() for line in logs), logs
    assert imports(package_root) == 0
    assert "lattice_notes" not in manager.instances and "lattice_notes" not in window.tabs.tabs


def test_headless_catalog_lists_the_plugin_without_qt_or_its_code(tmp_path):
    paths, package_root = install_fixture(tmp_path)
    code = (
        "import sys\nfrom pathlib import Path\nfrom src.app.workspace import WorkspacePaths\n"
        "from src.app.core.provider_catalog import get_catalog\n"
        f"paths = WorkspacePaths(Path({str(paths.root)!r}), {str(paths.data_dir)!r})\n"
        "caps = [c for p in get_catalog(paths).packages for c in p.capabilities if c.kind == 'plugin']\n"
        "plugin = next(c for c in caps if c.id == 'lattice_notes')\n"
        "assert plugin.metadata['sdk'] == '>=3.0,<4', plugin.metadata\n"
        "assert not [k for k in sys.modules if k.startswith('PyQt6')]\n")
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert imports(package_root) == 0


def test_declared_command_rejects_multiple_providers_before_activation(qapp, tmp_path):
    from dataclasses import replace

    from frontend.launcher import invoke_plugin_command

    paths, package_root = install_fixture(tmp_path)
    window, manager, _ = host(paths, tmp_path)
    manager.manifests["second_notes"] = replace(manager.manifests["lattice_notes"], id="second_notes")
    with pytest.raises(ValueError, match="lattice_notes, second_notes"):
        invoke_plugin_command(window, "lattice_notes.activations")
    assert imports(package_root) == 0


def test_bundled_plugins_declare_the_sdk_range_they_use():
    manifests = sorted((ROOT / "src/plugins/app/bundled").glob("*/plugin.json"))
    inventory = json.loads((ROOT / "src/plugins/inventory.json").read_text())
    def provides_a_panel(root):
        manifest = json.loads((ROOT / root / ".theta_component.json").read_text())
        return any(capability["kind"] == "plugin" for capability in manifest["capabilities"])

    assert {manifest.parent.relative_to(ROOT).as_posix() for manifest in manifests} == {
        package["root"] for package in inventory["packages"] if provides_a_panel(package["root"])
    }
    from src.app.api import sdk_requirement_error
    for manifest in manifests:
        spec = json.loads(manifest.read_text()).get("sdk")
        assert spec and sdk_requirement_error(spec) is None, manifest


def test_dock_and_hotkey_services_follow_settings_and_cleanup(qapp, tmp_path):
    from PyQt6.QtWidgets import QMainWindow, QWidget

    from frontend.plugins.commands import CommandRegistry
    from frontend.plugins.context import PluginContext
    from frontend.settings import SettingsManager

    class Host(QMainWindow):
        def __init__(self):
            super().__init__()
            self.settings_manager = SettingsManager(tmp_path / "state")
            self.command_registry = CommandRegistry()

        def log(self, message):
            pass

    window = Host()
    context = PluginContext("orbit", window, tmp_path / "orbit.json")
    panel = QWidget()
    dock = context.add_dock_widget("side", panel, "Orbit")
    assert dock is not None and dock.widget() is panel and window.dockWidgetArea(dock).name == "RightDockWidgetArea"
    assert dock.objectName() == "plugin.orbit.side"

    hits = []
    context.register_command("orbit.toggle", "Orbit: toggle", lambda: hits.append(1), default_hotkey="Ctrl+Shift+Space")
    assert context.command_hotkey("orbit.toggle") == "Ctrl+Shift+Space"
    shortcut = context._hotkey_shortcuts["orbit.toggle"]
    assert shortcut.key().toString() == "Ctrl+Shift+Space"
    shortcut.activated.emit()
    assert hits == [1]

    # A Settings -> Hotkeys value replaces the default; an empty one disables the hotkey.
    window.settings_manager.set("shortcuts", "orbit", "toggle", "Ctrl+Alt+O")
    window.settings_manager.changed.emit()
    assert context.command_hotkey("orbit.toggle") == "Ctrl+Alt+O"
    assert context._hotkey_shortcuts["orbit.toggle"].key().toString() == "Ctrl+Alt+O"
    window.settings_manager.set("shortcuts", "orbit", "toggle", "")
    window.settings_manager.changed.emit()
    assert "orbit.toggle" not in context._hotkey_shortcuts

    context.cleanup()
    assert window.command_registry.get_command("orbit.toggle") is None
    assert context._docks == {} and panel.parent() is None  # the plugin keeps its widget
    window.settings_manager.set("shortcuts", "orbit", "toggle", "Ctrl+Alt+P")
    window.settings_manager.changed.emit()
    assert context._hotkey_shortcuts == {}


def test_sdk_3_requirements_are_satisfied():
    from src.app.api import SDK_VERSION, sdk_requirement_error
    assert SDK_VERSION == "3.15"
    assert sdk_requirement_error(">=3.0,<4") is None
    assert sdk_requirement_error(">=3.1,<4") is None
    assert "requires Theta SDK" in sdk_requirement_error(">=2.4,<3")  # 3.0 removed the source snapshot exports


def test_sdk_3_15_exports_launch_errors_toasts_and_the_ide_session():
    from src.app.api import desktop, errors
    from src.app.services.config_service import LaunchError
    from frontend.toast import Toast
    from frontend.plugins.context import PluginContext
    assert errors.LaunchError is LaunchError and desktop.Toast is Toast
    assert issubclass(LaunchError, Exception) and LaunchError("taken", conflict=True).conflict
    window = object()
    context = PluginContext("orbit", window, Path("unused.json"))
    assert context.ide_session() is window


def test_the_window_says_where_a_runs_output_is_or_why_there_is_none(tmp_path):
    """Plugins that drive the IDE read a run's output through the session."""
    from types import SimpleNamespace
    from frontend.app import Window
    jobs = SimpleNamespace(jobs_dir=tmp_path, log_lines=lambda job_id: ["live"] if job_id == "j1" else [])
    window = SimpleNamespace(jobs=jobs)
    (tmp_path / "j2.log").write_text("epoch 1\nepoch 2\n", encoding="utf-8")
    read = lambda run: Window.log_lines_for_run(window, run)  # noqa: E731
    assert read({"backend": {"job_id": "j1"}}) == (["live"], "")
    assert read({"backend": {"job_id": "j2"}}) == (["epoch 1", "epoch 2"], "")
    assert read({"backend": {"job_id": "j3"}}) == ([], "No output was saved for this run (j3.log is missing).")
    assert "outside ThetaIDE" in read({"backend": {}})[1]
    assert "no pipeline output" in read({"simulated": True})[1]
