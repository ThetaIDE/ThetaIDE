"""PluginContext host API facade providing controlled IDE access to plugins."""
from __future__ import annotations
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple, Union

import re

from PyQt6.QtCore import QCoreApplication, QObject, QProcess, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import QDockWidget, QMainWindow, QWidget

from src.app.services.processes import kill_process_tree
from .commands import Command
from .slots import ExtensionSlot
from ..hotkeys import action_shortcut_key
from ..sidetabs import IconOption
from ..theme import typography_style

if TYPE_CHECKING:
    from ..app import Window


class _SectionStore:
    """``get``/``set`` access to one section of the host settings."""

    def __init__(self, settings, section: str):
        self._settings = settings
        self._section = section

    def _check(self, section: str) -> None:
        if section != self._section:
            raise PermissionError(f"Plugin settings access is limited to the {self._section!r} section")

    def get(self, section: str, *keys: str, default: Any = None) -> Any:
        self._check(section)
        return self._settings.get(section, *keys, default=default)

    def set(self, section: str, *keys_and_value: Any) -> None:
        self._check(section)
        self._settings.set(section, *keys_and_value)


class PluginContext:
    """The host execution context passed to a Plugin when it is activated.

    This is the supported host facade of the Theta SDK (``src.app.api.desktop``).
    Plugins use its services rather than attributes of the host window; every
    registration made through it is undone by ``cleanup``.
    """

    def __init__(self, plugin_id: str, window: Window, storage_file: Path, *, activated_explicitly: bool = False):
        self.plugin_id = plugin_id
        self._window = window
        self._storage_file = storage_file
        self._activated_explicitly = bool(activated_explicitly)
        self._editor_registered = False
        self._appearance_listeners: List[Callable[[], None]] = []
        self._hub_listeners: Dict[Callable[[], None], Callable[..., None]] = {}
        self._registered_tabs: List[str] = []
        self._experiment_listeners: List[Callable[[Optional[str], Optional[str]], None]] = []
        self._storage_cache: Optional[Dict[str, Any]] = None  # lazy-loaded on first access
        self._tracked_processes: List[QProcess] = []
        self._contributed_actions: List[Tuple[str, str]] = []  # (slot_id, action_id)
        self._registered_commands: List[str] = []
        self._command_hotkeys: Dict[str, Tuple[str, Callable[[], None]]] = {}  # id -> (default, callback)
        self._hotkey_shortcuts: Dict[str, QShortcut] = {}
        self._hotkeys_follow_settings = False
        self._docks: Dict[str, QDockWidget] = {}

    @property
    def activated_explicitly(self) -> bool:
        """True when the user enabled the plugin now, False when restoring saved state."""
        return self._activated_explicitly

    def ide_session(self) -> Any:
        """The IDE session: the window-shaped surface of runs, the selected experiment and its validation,
        launching (``queue_current``), the job runner and the Hub client.

        It is for plugins that drive the IDE as a user would. Its attributes are duck-typed and versioned with the
        IDE, not the SDK: probe optional ones with ``getattr``. Prefer this context's own services where one exists.
        """
        return self._window

    def parent_widget(self) -> Optional[QWidget]:
        """Host widget to parent dialogs and Qt objects to. Treat it as an opaque QWidget."""
        return self._window if isinstance(self._window, QWidget) else None

    # ── Sidebar & UI Contributions ──────────────────────────────────────────

    def add_sidebar_tab(
        self,
        tab_id: str,
        widget: QWidget,
        title: str,
        icon_name: Optional[str] = None,
        short_label: Optional[str] = None,
        visible: bool = True,
        knowledge: Optional[str] = None,
        icon_options: Optional[Dict[str, str]] = None,
    ) -> None:
        """Add a panel to the IDE's primary vertical sidebar.
        
        Args:
            tab_id: Unique string identifier for this tab. One that another panel has raises ValueError.
            widget: QWidget to display when tab is selected.
            title: Full display title (and tooltip).
            icon_name: SVG icon name in frontend/icons/ or absolute path to an .svg.
            short_label: Short name for launcher searches and panels without an icon (defaults to title).
            visible: Whether the panel shows in the sidebar before the user chooses; Settings and the
                user's saved layout decide after that.
            knowledge: A one-line description. With one, the panel is also a space in the Knowledge
                Base, after the core spaces, for panels of reading and reference (papers, notes).
            icon_options: Icons the user can choose from in Settings, as {icon name: label}. Names
                resolve like ``icon_name``, the default, which must be one of them.
        """
        if icon_options and icon_name not in icon_options:
            raise ValueError(f"icon_options for {tab_id!r} must include its icon_name {icon_name!r}")
        options = [IconOption(name, label, self._resolve_icon(name)) for name, label in (icon_options or {}).items()]
        if owner := self._panel_owner(tab_id):
            raise ValueError(f"its panel ID {tab_id!r} is already used by {owner}; only one of them can be on")

        if hasattr(self._window, "tabs") and self._window.tabs is not None:
            self._window.tabs.addTab(
                widget=widget,
                text=title,
                icon=self._resolve_icon(icon_name),
                short=short_label or title,
                tab_id=tab_id,
                visible=visible,
                knowledge=knowledge,
                icon_options=options,
            )
            if tab_id not in self._registered_tabs:
                self._registered_tabs.append(tab_id)

    def _panel_owner(self, tab_id: str) -> Optional[str]:
        """Who already has a panel under this ID: a plugin's name, or Theta. None when it is free."""
        tabs = getattr(self._window, "tabs", None)
        if tabs is None or tab_id not in getattr(tabs, "tabs", ()):
            return None
        if tab_id in self._registered_tabs:
            return "this plugin"
        manager = getattr(self._window, "plugin_manager", None)
        for plugin_id, context in getattr(manager, "contexts", {}).items():
            if tab_id in context._registered_tabs:
                return manager.manifests[plugin_id].name if plugin_id in manager.manifests else plugin_id
        return "Theta"

    def _resolve_icon(self, icon_name: Optional[str]) -> Optional[str]:
        """A bundled icon's name or a file, looking in the plugin's own folder for a name the host lacks."""
        if not icon_name or not hasattr(self._window, "plugin_manager"):
            return icon_name
        manifest = self._window.plugin_manager.manifests.get(self.plugin_id)
        builtin_icon_dir = Path(__file__).resolve().parent.parent / "icons"
        if (not manifest or not manifest.plugin_dir or Path(icon_name).is_file()
                or (builtin_icon_dir / f"{icon_name}.svg").is_file()):
            return icon_name
        for candidate in (icon_name, f"{icon_name}.svg", f"{self.plugin_id}.svg", f"{manifest.id}.svg"):
            if (manifest.plugin_dir / candidate).is_file():
                return str(manifest.plugin_dir / candidate)
        return icon_name

    def remove_sidebar_tab(self, tab_id: str) -> None:
        """Remove a contributed panel from the sidebar."""
        if hasattr(self._window, "tabs") and self._window.tabs is not None:
            self._window.tabs.removeTab(tab_id)
        if tab_id in self._registered_tabs:
            self._registered_tabs.remove(tab_id)

    def select_sidebar_tab(self, tab_id: str, *, reveal: bool = False) -> None:
        """Switch to a sidebar tab, optionally revealing it in the sidebar."""
        if reveal:
            self._window.switch_to_pane(tab_id)
            return
        if hasattr(self._window, "tabs") and self._window.tabs is not None:
            entry = self._window.tabs.tabs.get(tab_id)
            if entry and "widget" in entry:
                self._window.tabs.setCurrentWidget(entry["widget"])

    def add_dock_widget(
        self,
        dock_id: str,
        widget: QWidget,
        title: str,
        area: Qt.DockWidgetArea = Qt.DockWidgetArea.RightDockWidgetArea,
    ) -> Optional[QDockWidget]:
        """Dock `widget` beside the editor area (right side by default) and return the dock.

        The plugin may show, hide, raise and resize the returned dock. Returns None when the
        host has no main window. The dock is withdrawn by `remove_dock_widget` or on deactivation;
        the plugin keeps ownership of `widget`.
        """
        if not isinstance(self._window, QMainWindow):
            return None
        self.remove_dock_widget(dock_id)
        dock = QDockWidget(title, self._window)
        dock.setObjectName(f"plugin.{self.plugin_id}.{dock_id}")
        dock.setWidget(widget)
        self._window.addDockWidget(area, dock)
        self._docks[dock_id] = dock
        return dock

    def remove_dock_widget(self, dock_id: str) -> None:
        """Withdraw a dock added by `add_dock_widget`; its widget is detached, not deleted."""
        dock = self._docks.pop(dock_id, None)
        if dock is None:
            return
        widget = dock.widget()
        if widget is not None:
            widget.setParent(None)
        if isinstance(self._window, QMainWindow):
            self._window.removeDockWidget(dock)
        dock.deleteLater()

    def open_settings(self, page: Optional[str] = None) -> None:
        """Open Settings (not a sidebar tab, so select_sidebar_tab can't), on `page` (e.g. "hotkeys") if given."""
        if hasattr(self._window, "show_settings"):
            self._window.show_settings(page)

    def open_component_hub(self) -> None:
        """Open the Component Hub panel."""
        self.select_sidebar_tab("component_hub")

    # ── Extension Slots ──────────────────────────────────────────────────────

    def contribute_to_slot(
        self,
        slot_id: str,
        action_id: str,
        factory_or_widget: Union[Callable[[], Optional[QWidget]], QWidget],
        priority: int = 100,
    ) -> None:
        """Contribute a widget or action button to a named UI extension slot."""
        if hasattr(self._window, "extension_slots") and self._window.extension_slots is not None:
            slot = self._window.extension_slots.get_slot(slot_id)
            if slot:
                slot.add_action(action_id, factory_or_widget, priority=priority)
                pair = (slot_id, action_id)
                if pair not in self._contributed_actions:
                    self._contributed_actions.append(pair)

    def remove_from_slot(self, slot_id: str, action_id: str) -> None:
        """Remove a previously contributed action from an extension slot."""
        if hasattr(self._window, "extension_slots") and self._window.extension_slots is not None:
            slot = self._window.extension_slots.get_slot(slot_id, create=False)
            if slot:
                slot.remove_action(action_id)
        pair = (slot_id, action_id)
        if pair in self._contributed_actions:
            self._contributed_actions.remove(pair)

    # ── Commands & Hotkeys ───────────────────────────────────────────────────

    def register_command(
        self,
        command_id: str,
        title: str,
        callback: Callable[[], None],
        default_hotkey: Optional[str] = None,
        keywords: Tuple[str, ...] = (),
        category: str = "Plugin",
        icon: Optional[str] = None,
        detail: str = "",
    ) -> Command:
        """Register a command for the launcher, bound to an application-wide hotkey.

        `default_hotkey` (for example "Ctrl+Shift+Space") applies until the user sets a
        `[shortcuts] <command_id>` value in Settings; an empty value there disables it.
        "Action + <key>" answers to the user's action key, unless they gave that key to a panel.
        Rebinding follows settings changes; `command_hotkey` reports the effective hotkey.
        """
        cmd = Command(
            command_id=command_id,
            title=title,
            callback=callback,
            default_hotkey=default_hotkey,
            keywords=keywords,
            category=category,
            icon=icon,
            plugin_id=self.plugin_id,
            detail=detail,
        )
        if hasattr(self._window, "command_registry") and self._window.command_registry is not None:
            self._window.command_registry.register_command(cmd)
            if command_id not in self._registered_commands:
                self._registered_commands.append(command_id)
        self._command_hotkeys[command_id] = (default_hotkey or "", callback)
        self._follow_settings()
        self._bind_hotkey(command_id)
        return cmd

    def unregister_command(self, command_id: str) -> None:
        """Unregister a command previously contributed by this plugin."""
        if hasattr(self._window, "command_registry") and self._window.command_registry is not None:
            self._window.command_registry.unregister_command(command_id)
        if command_id in self._registered_commands:
            self._registered_commands.remove(command_id)
        self._command_hotkeys.pop(command_id, None)
        self._unbind_hotkey(command_id)

    def command_hotkey(self, command_id: str) -> str:
        """The hotkey a registered command currently answers to ('' when it has none).

        This is the user's `[shortcuts] <command_id>` setting when present, else the default.
        Settings nest a dotted ID: `orbit.toggle` is `[shortcuts.orbit] toggle`.
        """
        default = self._command_hotkeys.get(command_id, ("", None))[0]
        settings = getattr(self._window, "settings_manager", None)
        value = settings.get("shortcuts", *command_id.split("."), default=None) if settings is not None else None
        return value if isinstance(value, str) else default

    def _bind_hotkey(self, command_id: str) -> None:
        self._unbind_hotkey(command_id)
        entry = self._command_hotkeys.get(command_id)
        # Same normalization as host menu shortcuts: "cmd"/"command" mean Ctrl.
        sequence = re.sub(r"(?i)\b(cmd|command)\b", "Ctrl", self.command_hotkey(command_id).strip())
        if entry is None or not sequence or not isinstance(self._window, QWidget):
            return
        if action_shortcut_key(sequence):
            return  # HotkeyManager answers these; see action_key_commands
        shortcut = QShortcut(QKeySequence(sequence), self._window)
        shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        shortcut.activated.connect(entry[1])
        self._hotkey_shortcuts[command_id] = shortcut

    def action_key_commands(self) -> Dict[str, str]:
        """The commands bound to the action key, as {second key: command ID}."""
        keys = {command_id: action_shortcut_key(self.command_hotkey(command_id)) for command_id in self._command_hotkeys}
        return {key: command_id for command_id, key in keys.items() if key}

    def _follow_settings(self) -> None:
        settings = getattr(self._window, "settings_manager", None)
        if not self._hotkeys_follow_settings and settings is not None and hasattr(settings, "changed"):
            settings.changed.connect(self._rebind_hotkeys)
            self._hotkeys_follow_settings = True

    def _stop_following_settings(self) -> None:
        if self._hotkeys_follow_settings:
            try:
                self._window.settings_manager.changed.disconnect(self._rebind_hotkeys)
            except (TypeError, RuntimeError):
                pass
            self._hotkeys_follow_settings = False

    def _unbind_hotkey(self, command_id: str) -> None:
        shortcut = self._hotkey_shortcuts.pop(command_id, None)
        if shortcut is not None:
            shortcut.setEnabled(False)
            shortcut.deleteLater()

    def _rebind_hotkeys(self) -> None:
        for command_id in list(self._command_hotkeys):
            self._bind_hotkey(command_id)

    # ── Process Management & Supervision ─────────────────────────────────────

    def track_process(self, process: QProcess) -> QProcess:
        """Register a QProcess to be tracked and cleanly terminated on plugin deactivation or IDE exit."""
        if process not in self._tracked_processes:
            self._tracked_processes.append(process)
            try:
                process.destroyed.connect(lambda: self._untrack_process(process))
            except Exception:
                pass
        return process

    def _untrack_process(self, process: QProcess) -> None:
        if process in self._tracked_processes:
            self._tracked_processes.remove(process)

    def spawn_process(
        self,
        program: str,
        arguments: Optional[List[str]] = None,
        working_dir: Optional[Union[str, Path]] = None,
        parent: Optional[QObject] = None,
    ) -> QProcess:
        """Create and track a QProcess configured with the given executable and arguments."""
        proc = QProcess(parent or self._window)
        proc.setProgram(program)
        if arguments:
            proc.setArguments(arguments)
        if working_dir:
            proc.setWorkingDirectory(str(working_dir))
        return self.track_process(proc)

    # ── Workspace & Environment ──────────────────────────────────────────────

    def workspace_paths(self):
        """The host's selected `WorkspacePaths` (workspace, state and application roots).

        Plugins resolve research inputs, results and state from this object rather than
        from the process CWD or application module constants.
        """
        paths = getattr(self._window, "workspace_paths", None)
        if paths is None:
            from src.app.workspace import WorkspacePaths
            paths = WorkspacePaths.for_process()
        return paths

    def get_workspace_dir(self) -> Path:
        """Return the root workspace directory."""
        return self.workspace_paths().root

    def get_data_dir(self) -> Path:
        """Return the workspace's state folder. A plugin keeps its own files under ``plugins/`` in it."""
        return self.workspace_paths().data_dir

    def log(self, message: str) -> None:
        """Log a message to the IDE console / status log."""
        prefix = f"[{self.plugin_id}]"
        if hasattr(self._window, "log") and callable(self._window.log):
            self._window.log(f"{prefix} {message}")
        else:
            print(f"{prefix} {message}")

    def show_status_message(self, message: str, timeout_ms: int = 4000) -> None:
        """Display a transient message on the main window status bar."""
        if hasattr(self._window, "statusBar"):
            status_bar = self._window.statusBar()
            if status_bar:
                status_bar.showMessage(message, timeout_ms)

    def mark_startup(self, event: str, **details: Any) -> None:
        """Record a startup-trace event (a no-op unless startup tracing is enabled)."""
        from ..startup import mark
        mark(event, plugin=self.plugin_id, **details)

    # ── Editors, Appearance & Configuration ──────────────────────────────────

    def register_editor(
        self,
        name: str,
        open_file: Callable[..., bool],
        open_folder: Optional[Callable[..., bool]] = None,
        prepare_copy: Optional[Callable[[], bool]] = None,
        *,
        make_default: bool = False,
        actions: tuple[QWidget, Callable[[str], Any]] | None = None,
    ) -> None:
        """Offer this plugin as a text-editor provider for host file actions.

        ``open_file(path, line=None, column=None)`` opens one file; ``open_folder(root, **kw)``
        opens a component folder; ``prepare_copy()`` may refuse a component copy while
        unsaved buffers exist. ``make_default`` selects this provider as the user's
        default editor (do so only when the user enabled the plugin explicitly).
        Pass ``actions=(panel, callback)`` to receive editor menu actions while that
        panel is active.
        """
        service = getattr(self._window, "editor_service", None)
        if service is None:
            return
        service.register(self.plugin_id, name, open_file, open_folder, prepare_copy, actions=actions)
        self._editor_registered = True
        settings = getattr(self._window, "settings_manager", None)
        if make_default and settings is not None:
            settings.default_text_editor = self.plugin_id

    def unregister_editor(self) -> None:
        """Withdraw this plugin's editor provider."""
        service = getattr(self._window, "editor_service", None)
        if service is not None and self._editor_registered:
            service.unregister(self.plugin_id)
        self._editor_registered = False

    def editor_preference(self, key: str, default: Any = None) -> Any:
        """A user preference from the host's editor settings page (e.g. ``wrap_lines``)."""
        settings = getattr(self._window, "settings_manager", None)
        return default if settings is None else settings.get("editor", key, default=default)

    def set_editor_preference(self, key: str, value: Any) -> None:
        """Update a host editor preference; the host settings page shows the change."""
        settings = getattr(self._window, "settings_manager", None)
        if settings is not None:
            settings.set("editor", key, value)

    def ui_zoom(self) -> float:
        """The user's interface zoom factor."""
        settings = getattr(self._window, "settings_manager", None)
        return float(getattr(settings, "zoom", 1.0) or 1.0)

    def ui_text_styles(self, *roles: str) -> tuple[tuple[str, int], ...]:
        """Get a (font family, display-pixel size) pair for each appearance typography role."""
        theme = getattr(self._window, "theme_manager", None)
        if theme is not None:
            return theme.text_styles(*roles)
        return tuple(typography_style(role, self.ui_zoom()) for role in roles)

    def add_appearance_listener(self, callback: Callable[[], None]) -> None:
        """Call ``callback()`` after the theme or appearance settings change."""
        if callback in self._appearance_listeners:
            return
        for signal in self._appearance_signals():
            signal.connect(callback)
        self._appearance_listeners.append(callback)

    def remove_appearance_listener(self, callback: Callable[[], None]) -> None:
        """Stop calling a listener added with ``add_appearance_listener``."""
        if callback not in self._appearance_listeners:
            return
        self._appearance_listeners.remove(callback)
        for signal in self._appearance_signals():
            try:
                signal.disconnect(callback)
            except (TypeError, RuntimeError):
                pass

    def _appearance_signals(self):
        theme = getattr(self._window, "theme_manager", None)
        settings = getattr(self._window, "settings_manager", None)
        return [signal for signal in (getattr(theme, "changed", None), getattr(theme, "typography_changed", None),
                                      getattr(settings, "changed", None)) if signal is not None]

    def tree_toolbar_store(self):
        """Settings store for shared tree toolbars (pass as ``settings_manager`` to
        ``TreeToolbarPersistence`` widgets), or None when the host keeps no settings.
        Access is limited to the host's tree-toolbar section."""
        settings = getattr(self._window, "settings_manager", None)
        return None if settings is None else _SectionStore(settings, "filetree")

    # ── Component Hub ────────────────────────────────────────────────────────

    def hub_components(self) -> List[Dict[str, Any]]:
        """Hub index entries (``id``, ``name``, ``kind``, ``tags``, ``description``).

        Uses the loaded index, else the last cached copy; empty when neither exists.
        """
        client = getattr(self._window, "hub_client", None)
        if client is None:
            return []
        records = [{"id": c.id, "name": c.name, "kind": c.kind, "tags": list(c.tags or []),
                    "description": c.description} for c in (getattr(client, "components", None) or [])]
        cache_file = getattr(client, "cache_file", None)
        if not records and cache_file and Path(cache_file).is_file():
            try:
                data = json.loads(Path(cache_file).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            records = [dict(item) for item in (data.get("components", []) if isinstance(data, dict) else [])
                       if isinstance(item, dict) and item.get("id")]
        return records

    def add_hub_index_listener(self, callback: Callable[[], None]) -> None:
        """Call ``callback()`` whenever the Hub index finishes loading."""
        client = getattr(self._window, "hub_client", None)
        if client is None or not hasattr(client, "indexLoaded") or callback in self._hub_listeners:
            return
        relay = lambda *_args: callback()  # noqa: E731 - disconnected in remove/cleanup
        client.indexLoaded.connect(relay)
        self._hub_listeners[callback] = relay

    def remove_hub_index_listener(self, callback: Callable[[], None]) -> None:
        """Stop calling a listener added with ``add_hub_index_listener``."""
        relay = self._hub_listeners.pop(callback, None)
        client = getattr(self._window, "hub_client", None)
        if relay is not None and client is not None:
            try:
                client.indexLoaded.disconnect(relay)
            except (TypeError, RuntimeError):
                pass

    def is_managed_file(self, path: Union[str, Path], *, include_descendants=False) -> bool:
        """Check whether a path belongs to or optionally contains an installed package."""
        client = getattr(self._window, "hub_client", None)
        if client is None:
            return False
        if include_descendants:
            return client.installer.is_installed_file(path, include_descendants=True)
        return client.installer.is_installed_file(path)

    def config_catalog(self, force_reload: bool = False):
        """The host's parsed configuration catalog for the selected workspace, or None."""
        from ..config_panel.catalogs import config_tree
        return config_tree(force_reload)

    def notify_config_files_changed(self) -> None:
        """Tell the host that configuration files changed on disk, so catalogs reload."""
        from ..config_panel.catalogs import invalidate_config_tree
        invalidate_config_tree()

    # ── Experiment State & Event Subscriptions ───────────────────────────────

    def get_current_experiment(self) -> Optional[str]:
        """Return the currently selected experiment name, e.g. 'group/experiment'."""
        return getattr(self._window, "current_experiment", None)

    def get_active_config_path(self) -> Optional[Path]:
        """Return the Path to the currently active config file, if any."""
        path = getattr(self._window, "active_config_path", None)
        return Path(path) if path else None

    def add_experiment_change_listener(
        self, callback: Callable[[Optional[str], Optional[str]], None]
    ) -> None:
        """Register a callback for when the active experiment config changes.
        
        Callback signature: callback(experiment_name: str | None, file_path: str | None)
        """
        if callback not in self._experiment_listeners:
            self._experiment_listeners.append(callback)

    def remove_experiment_change_listener(
        self, callback: Callable[[Optional[str], Optional[str]], None]
    ) -> None:
        """Unregister an experiment change listener."""
        if callback in self._experiment_listeners:
            self._experiment_listeners.remove(callback)

    def notify_experiment_changed(
        self, exp_name: Optional[str], file_path: Optional[str]
    ) -> None:
        """Internal dispatch called by Window when user selects a new config."""
        for listener in list(self._experiment_listeners):
            try:
                listener(exp_name, file_path)
            except Exception as exc:
                self.log(f"Error in experiment change listener: {exc}")

    # ── Plugin-Scoped Persistence ────────────────────────────────────────────

    def _read_storage(self) -> Dict[str, Any]:
        if self._storage_cache is not None:
            return self._storage_cache
        if not self._storage_file.exists():
            self._storage_cache = {}
            return self._storage_cache
        try:
            self._storage_cache = json.loads(self._storage_file.read_text(encoding="utf-8"))
        except Exception:
            self._storage_cache = {}
        return self._storage_cache

    def _write_storage(self, data: Dict[str, Any]) -> None:
        self._storage_cache = data
        try:
            self._storage_file.parent.mkdir(parents=True, exist_ok=True)
            self._storage_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            self.log(f"Failed to save plugin storage: {exc}")

    def get_setting(self, key: str, default: Any = None) -> Any:
        """Retrieve a saved setting value for this plugin."""
        data = self._read_storage()
        return data.get(key, default)

    def set_setting(self, key: str, value: Any) -> None:
        """Save a setting value for this plugin."""
        data = self._read_storage()
        data[key] = value
        self._write_storage(data)

    # ── Cleanup ──────────────────────────────────────────────────────────────

    def cleanup(self) -> None:
        """Withdraw everything the plugin added and end its processes.

        One step that fails does not keep the others from running; what went wrong is raised at the end.
        """
        errors = []

        def attempt(step, *args):
            try:
                step(*args)
            except Exception as exc:
                errors.append(str(exc) or type(exc).__name__)

        for process in list(self._tracked_processes):
            attempt(self._end_process, process)
        self._tracked_processes.clear()
        for tab_id in list(self._registered_tabs):
            attempt(self.remove_sidebar_tab, tab_id)
        for slot_id, action_id in list(self._contributed_actions):
            attempt(self.remove_from_slot, slot_id, action_id)
        for command_id in dict.fromkeys([*self._registered_commands, *self._command_hotkeys]):
            attempt(self.unregister_command, command_id)
        attempt(self._stop_following_settings)
        for dock_id in list(self._docks):
            attempt(self.remove_dock_widget, dock_id)
        attempt(self.unregister_editor)
        for callback in list(self._appearance_listeners):
            attempt(self.remove_appearance_listener, callback)
        for callback in list(self._hub_listeners):
            attempt(self.remove_hub_index_listener, callback)
        self._experiment_listeners.clear()
        self._storage_cache = None
        if errors:
            raise RuntimeError("; ".join(errors))

    def _end_process(self, proc: QProcess) -> None:
        """Kill a tracked process and everything it started."""
        try:
            import psutil
        except ImportError:
            psutil = None
        if proc.state() == QProcess.ProcessState.NotRunning:
            return
        pid = int(proc.processId())
        if pid > 0 and psutil is not None:
            try:
                parent = psutil.Process(pid)
                for child in parent.children(recursive=True):
                    try:
                        child.kill()
                    except Exception:
                        pass
                try:
                    parent.kill()
                except Exception:
                    pass
            except Exception:
                pass
        elif pid > 0:
            try:
                import signal
                os.kill(pid, signal.SIGKILL)
            except Exception:
                pass
        try:
            if proc.state() != QProcess.ProcessState.NotRunning:
                if proc.parent() is not self._window and proc.parent() is not QCoreApplication.instance():
                    proc.setParent(QCoreApplication.instance())
                    proc.finished.connect(proc.deleteLater)
                proc.kill()
        except Exception as exc:
            self.log(f"Error terminating child process via Qt: {exc}")
