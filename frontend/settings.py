"""Shared Theta preferences and workspace-local editor session state."""
from __future__ import annotations

import copy
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import tomllib
from PyQt6.QtCore import QFileSystemWatcher, QLockFile, QObject, QTimer, pyqtSignal

from src.app.user_settings import toml_text, user_settings_path

# ---------------------------------------------------------------------------
# Default settings — these are written verbatim into a fresh settings.toml
# (with the comments intact) on first run.
# ---------------------------------------------------------------------------

_DEFAULT_TOML = """\
# =============================================================================
# Theta-IDE Settings  (settings.toml)
# =============================================================================
# Edit this file directly in your favourite text editor; Theta-IDE will pick up
# changes automatically without restarting.
#
# Shared by every workspace. Editor sessions have their own state.

[appearance]
# Active color theme.  Built-in choices:
#   "Gruvbox Dark", "Gruvbox Light", "Nord", "Dracula", "Catppuccin",
#   "Catppuccin Macchiato", "Catppuccin Latte", "Paper",
#   "Apollo", "Athena", "Ares", "Dionysus", "Poseidon"
theme = "Catppuccin"

# Use the Theta logo instead of the gear on the Settings sidebar button.
settings_button_logo = false

# Show the developer Reload button at the bottom right of the window.
show_reload_button = false

# Display zoom factor (1.0 = 100%). Use Cmd++ / Cmd+- to resize.
zoom = 1.0

# Typography theme: "theta", "editorial" or "terminal".
typography_theme = "theta"

# Show all resolved group defaults in the experiment configuration panel.
# When disabled (false), only explicit overrides and configured methods are shown.
show_resolved_defaults = false

# Show default hyperparameters for algorithms in experiment methods
show_method_agent_defaults = false

# Show default architecture parameters for models in experiment methods
show_method_model_defaults = false

# Show all default parameters across methods and experiments
show_all_default_params = false

[sidebar]
# Canonical panel IDs, in left-to-right display order.
order = [
    "components",
    "component_hub",
    "config",
    "workflows",
    "monitor",
    "results",
    "discussion",
    "knowledge",
    "terminal",
    "console",
]

# Subset of order that is shown by default.  Hidden panels are still available
# via View → <Panel Name>.
visible = [
    "components",
    "component_hub",
    "config",
    "results",
    "discussion",
    "knowledge",
    "terminal",
    "console",
]

# Panel shown when Theta opens: "last" returns to the panel you left, or name a
# panel id from order (e.g. "terminal"). reopen_panel applies when you open Theta;
# restart_panel when Theta restarts itself (Restart ThetaIDE, the Reload button).
reopen_panel = "last"
restart_panel = "last"

# Icons chosen in Settings → Appearance → Sidebar, by panel id. Panels not listed
# show their default icon.
#
#   [sidebar.icons]
#   config = "config"

[plugins]
# List of plugin IDs that are currently enabled.
enabled = []

[components]
# Prompt for confirmation when deleting a component from the components panel.
confirm_delete = true

[editor]
# Default editor for files opened within Theta. Enabling Text Editor selects "text_editor".
# "system" opens files using the operating system's file association.
default_text_editor = "system"
wrap_lines = false

[hotkeys]
# Enable custom keyboard shortcuts.
enabled = true

# Primary action key (leader / chord modifier).
# Press or hold this key, then press a number key to switch panes.
# Default: "ctrl+b" (tmux-style prefix). Also supports: "caps_lock", "alt", "ctrl", "meta", "ctrl+tab", etc.
action_key = "ctrl+b"

# Leader timeout in seconds for sequential presses (e.g. tap Action key, then press number).
leader_timeout = 1.5

# When true, the Terminal pane takes precedence over IDE action hotkeys so tmux
# and shell keybindings (e.g. tmux prefix, ctrl/caps shortcuts) work uninterrupted.
terminal_precedence = true

# The action key to use in the Terminal pane while it takes precedence. It is never sent to
# the shell. Empty = none.
terminal_action_key = "ctrl+cmd+b"

# Repeating the active pane's shortcut returns to the previous pane.
repeat_returns_to_previous_pane = false

# Pane navigation shortcuts: "Action + <key>" or "Action + Action" for a double tap.
[hotkeys.bindings]
settings = "Action + 0"
components = "Action + 1"
config = "Action + 2"
monitor = "Action + 3"
results = "Action + 4"
terminal = "Action + 7"
console = "Action + 8"
"@previous_pane" = "Action + ;"
"@key_hints" = "Action + ?"

[terminal]
# Shell for the Terminal pane, as a command line. Empty = detect automatically
# (Windows: PowerShell 7, then Windows PowerShell, then cmd; Linux/macOS: your login shell).
# Examples: "pwsh -NoLogo", "cmd.exe", "C:/Program Files/Git/bin/bash.exe --login", "/bin/zsh -l"
shell = ""

# Shell command run when an interactive terminal session starts.
startup_command = ""

# Folder new shells start in. Empty = the workspace root.
cwd = ""

# Put the backend venv (venv/) first on PATH, so python, pytest and run_pipeline.py
# use the project's environment without activating it by hand.
activate_venv = true

# Show the shell list and New shell button beside the terminal.
show_frame = true

[training]
# Local soft targets. Workload demand is estimated and learned automatically.
cpu_percent = 75
memory_percent = 75
# Maximum active training workers across experiments, seeds and trials. 0 = automatic.
max_parallel = 0
threads_per_job = 2

[shortcuts]
# Application-wide keyboard shortcuts (customizable in Settings -> Hotkeys).
zoom_in = "Ctrl++"
zoom_out = "Ctrl+-"
reset_zoom = "Ctrl+0"
open_launcher = "Ctrl+Space"
open_docs = "F1"
restart_app = ""
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def file_revision(path):
    try:
        state = path.stat()
        return state.st_ino, state.st_mtime_ns, state.st_size
    except OSError:
        return None


@contextmanager
def settings_lock(path: Path):
    """Serialize preference reads and writes across desktop and runner processes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(path) + ".lock")
    if not lock.tryLock(5000):
        raise OSError(f"Could not lock {path}")
    try:
        yield
    finally:
        lock.unlock()


def _parse_toml_file(path: Path) -> dict:
    """Read and parse a TOML file; return an empty dict on any error."""
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _write_toml_file(path: Path, data: dict) -> None:
    """Serialise *data* as minimal TOML and write it atomically.

    It does **not** preserve user comments (that would require ``tomlkit``),
    but it never corrupts the file.
    """
    content = toml_text(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(content, encoding="utf-8")
    # On Windows, replacing a file another process briefly holds open (antivirus, the search indexer, a
    # second ThetaIDE watching it) fails with "Access is denied"; it clears within moments, so retry.
    for attempt in range(20):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.025 * (attempt + 1))


# ---------------------------------------------------------------------------
# SettingsManager
# ---------------------------------------------------------------------------

# Action + <digit> pane shortcuts before the user edits them.
PREVIOUS_PANE_BINDING = "@previous_pane"
KEY_HINTS_BINDING = "@key_hints"
# Bindings that act on the window instead of opening one pane, with their titles.
ACTION_BINDINGS = {PREVIOUS_PANE_BINDING: "Previous pane", KEY_HINTS_BINDING: "Show keyboard shortcuts"}
_DEFAULT_HOTKEY_BINDINGS = tomllib.loads(_DEFAULT_TOML)["hotkeys"]["bindings"]
DEFAULT_HOTKEY_PANES = tuple(key for key in _DEFAULT_HOTKEY_BINDINGS if key not in ACTION_BINDINGS)


def default_hotkey_bindings() -> dict[str, str]:
    return dict(_DEFAULT_HOTKEY_BINDINGS)


class SettingsManager(QObject):
    """Single source of truth for all Theta-IDE user preferences.

    Signals
    -------
    changed
        Emitted whenever any preference changes, whether caused by an in-app
        GUI action or a live file-system edit.
    """

    changed = pyqtSignal()

    def __init__(self, data_dir: Path | None, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self.session_path = None
        if data_dir is not None:
            p = Path(data_dir)
            state = p.parent if p.name == "runs" or p.parent.name == ".thetaide" else p
            self.session_path = state / "settings.toml"
        self.settings_path = user_settings_path()
        self._data: dict = {}

        with settings_lock(self.settings_path):
            if not self.settings_path.exists():
                self.settings_path.write_text(_DEFAULT_TOML, encoding="utf-8")
        self._reload()
        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._on_file_changed)
        self._watcher.directoryChanged.connect(self._on_file_changed)
        self._watcher.addPath(str(self.settings_path.parent))
        self._watch_files()
        # Some filesystems miss watcher notifications for another process's atomic replace.
        self._poll = QTimer(self)
        self._poll.setInterval(500)
        self._poll.timeout.connect(self._poll_shared_settings)
        self._poll.start()

    # ------------------------------------------------------------------
    # Public read API
    # ------------------------------------------------------------------

    def get(self, *keys: str, default: Any = None) -> Any:
        """Return a (possibly nested) value by dot-path keys.

        Example::

            mgr.get("appearance", "theme")
        """
        node: Any = self._data
        for k in keys:
            if not isinstance(node, dict):
                return default
            node = node.get(k, None)
            if node is None:
                return default
        return node

    def section(self, key: str) -> dict:
        """Return a whole top-level section as a dict (or empty dict)."""
        return dict(self._data.get(key, {}))

    # ------------------------------------------------------------------
    # Public write API
    # ------------------------------------------------------------------

    def set(self, *keys_and_value: Any) -> None:
        """Set a (possibly nested) preference and persist to the owning settings file.

        The last positional argument is the value; all preceding arguments are
        the key path.

        Example::

            mgr.set("appearance", "theme", "Nord")
            mgr.set("sidebar", "visible", ["components", "config"])
        """
        if len(keys_and_value) < 2:  # noqa: PLR2004
            raise ValueError("set() requires at least one key and a value.")
        *keys, value = keys_and_value

        self.set_many({tuple(keys): value})

    def set_many(self, updates: dict[tuple[str, ...], Any]) -> None:
        """Commit related preferences with one atomic write and one notification.

        Equal effective values are ignored. Publish the new in-memory state only
        after persistence succeeds, so subscribers always see a complete commit.
        """
        missing = object()
        pending = {}
        for keys, value in updates.items():
            if not keys or not all(isinstance(key, str) for key in keys):
                raise ValueError("Settings paths must contain one or more string keys.")
            if self.get(*keys, default=missing) != value:
                pending[keys] = copy.deepcopy(value)
        if not pending:
            return

        self._commit(pending)
        self.changed.emit()

    def _commit(self, updates):
        locations = {}
        for keys, value in updates.items():
            path = self.session_path if keys[0] == "session" else self.settings_path
            if path is None:
                raise ValueError("Workspace session settings require an open workspace")
            locations.setdefault(path, {})[keys] = value
        for path, values in locations.items():
            with settings_lock(path):
                original = _parse_toml_file(path)
                on_disk = copy.deepcopy(original)
                for keys, value in values.items():
                    node = on_disk
                    for key in keys[:-1]:
                        if not isinstance(node.get(key), dict):
                            node[key] = {}
                        node = node[key]
                    node[keys[-1]] = value
                if on_disk != original:
                    self._watcher.removePath(str(path))
                    try:
                        _write_toml_file(path, on_disk)
                    finally:
                        self._watch_files()
        self._reload()

    def persist_key(self, section: str, key: str, value: Any) -> None:
        """Persist a value without notifying the window that already applied it."""
        self.persist_many(section, {key: value})

    def persist_many(self, section: str, values: dict[str, Any]) -> None:
        """Persist values the UI already applied and notify it of concurrent edits."""
        if values:
            expected = copy.deepcopy(self._data)
            expected.setdefault(section, {}).update(values)
            self._commit({(section, key): value for key, value in values.items()})
            if self._data != expected:
                self.changed.emit()

    # ------------------------------------------------------------------
    # Presets: a copy of settings.toml before each one, so it can be undone
    # ------------------------------------------------------------------

    PRESET_BACKUPS_KEPT = 5

    def preset_backups(self) -> list[Path]:
        """Copies of settings.toml saved before a preset was applied, newest first."""
        return sorted(self.settings_path.parent.glob("settings.before-preset-*.toml"), reverse=True)

    def backup_before_preset(self) -> Path:
        """Copy settings.toml beside itself before a preset changes it; keep the last few copies."""
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = self.settings_path.with_name(f"settings.before-preset-{stamp}.toml")
        with settings_lock(self.settings_path):
            backup.write_bytes(self.settings_path.read_bytes())
        for old in self.preset_backups()[self.PRESET_BACKUPS_KEPT:]:
            old.unlink(missing_ok=True)
        return backup

    def restore_backup(self, backup: Path) -> None:
        """Put back settings.toml as a preset backup saved it, and drop that backup."""
        content = Path(backup).read_bytes()
        tomllib.loads(content.decode("utf-8"))  # never replace the settings with a damaged copy
        with settings_lock(self.settings_path):
            tmp = self.settings_path.with_suffix(".toml.tmp")
            tmp.write_bytes(content)
            tmp.replace(self.settings_path)
        Path(backup).unlink(missing_ok=True)
        self._on_file_changed(str(self.settings_path))

    # ------------------------------------------------------------------
    # Convenience helpers for the most-touched sections
    # ------------------------------------------------------------------

    @property
    def theme(self) -> str:
        return self.get("appearance", "theme", default="Catppuccin")

    @property
    def settings_button_logo(self) -> bool:
        return bool(self.get("appearance", "settings_button_logo", default=False))

    @property
    def show_reload_button(self) -> bool:
        return bool(self.get("appearance", "show_reload_button", default=False))

    @property
    def typography_theme(self) -> str:
        value = self.get("appearance", "typography_theme", default="theta")
        return value if isinstance(value, str) else "theta"

    @property
    def typography(self) -> dict:
        """Font family and size choices, by typography theme and then text role."""
        value = self.get("appearance", "typography", default={})
        return value if isinstance(value, dict) else {}

    @property
    def zoom(self) -> float:
        try:
            return float(self.get("appearance", "zoom", default=1.0))
        except (ValueError, TypeError):
            return 1.0

    @zoom.setter
    def zoom(self, val: float) -> None:
        self.set("appearance", "zoom", round(float(val), 2))

    @property
    def show_resolved_defaults(self) -> bool:
        return bool(self.get("appearance", "show_resolved_defaults", default=False))

    @show_resolved_defaults.setter
    def show_resolved_defaults(self, val: bool) -> None:
        self.set("appearance", "show_resolved_defaults", bool(val))

    @property
    def visual_layer_editor(self) -> bool:
        return bool(self.get("appearance", "visual_layer_editor", default=True))

    @visual_layer_editor.setter
    def visual_layer_editor(self, val: bool) -> None:
        self.set("appearance", "visual_layer_editor", bool(val))

    @property
    def show_method_agent_defaults(self) -> bool:
        return bool(self.get("appearance", "show_method_agent_defaults", default=False))

    @show_method_agent_defaults.setter
    def show_method_agent_defaults(self, val: bool) -> None:
        self.set("appearance", "show_method_agent_defaults", bool(val))

    @property
    def show_method_model_defaults(self) -> bool:
        return bool(self.get("appearance", "show_method_model_defaults", default=False))

    @show_method_model_defaults.setter
    def show_method_model_defaults(self, val: bool) -> None:
        self.set("appearance", "show_method_model_defaults", bool(val))

    @property
    def show_all_default_params(self) -> bool:
        return bool(self.get("appearance", "show_all_default_params", default=False))

    @show_all_default_params.setter
    def show_all_default_params(self, val: bool) -> None:
        self.set("appearance", "show_all_default_params", bool(val))

    @property
    def sidebar_order(self) -> list[str]:
        v = self.get("sidebar", "order", default=[])
        return list(v) if isinstance(v, list) else []

    @property
    def sidebar_visible(self) -> list[str]:
        v = self.get("sidebar", "visible", default=[])
        return list(v) if isinstance(v, list) else []

    @property
    def sidebar_icons(self) -> dict[str, str]:
        """The icon chosen for each panel, by panel id."""
        v = self.get("sidebar", "icons", default={})
        return dict(v) if isinstance(v, dict) else {}

    def start_panel(self, restart: bool) -> str:
        """The panel id to show when Theta opens or restarts, or "last" for the panel left open."""
        value = self.get("sidebar", "restart_panel" if restart else "reopen_panel", default="last")
        return value if isinstance(value, str) and value else "last"

    @property
    def plugins_enabled(self) -> list[str]:
        v = self.get("plugins", "enabled", default=[])
        return list(v) if isinstance(v, list) else []

    @property
    def default_text_editor(self) -> str:
        value = self.get("editor", "default_text_editor", default="system")
        return value if isinstance(value, str) and value else "system"

    @default_text_editor.setter
    def default_text_editor(self, value: str) -> None:
        self.set("editor", "default_text_editor", value)

    @property
    def confirm_delete_component(self) -> bool:
        return bool(self.get("components", "confirm_delete", default=True))

    @confirm_delete_component.setter
    def confirm_delete_component(self, val: bool) -> None:
        self.set("components", "confirm_delete", bool(val))

    @property
    def hotkeys_enabled(self) -> bool:
        return bool(self.get("hotkeys", "enabled", default=True))

    @property
    def action_key(self) -> str:
        return str(self.get("hotkeys", "action_key", default="ctrl+b"))

    @property
    def hotkeys_leader_timeout(self) -> float:
        try:
            return float(self.get("hotkeys", "leader_timeout", default=1.5))
        except (ValueError, TypeError):
            return 1.5

    @property
    def hotkeys_terminal_precedence(self) -> bool:
        return bool(self.get("hotkeys", "terminal_precedence", default=True))

    @property
    def terminal_action_key(self) -> str:
        return str(self.get("hotkeys", "terminal_action_key", default="ctrl+cmd+b")).strip()

    @property
    def hotkeys_repeat_returns_to_previous_pane(self) -> bool:
        return bool(self.get("hotkeys", "repeat_returns_to_previous_pane", default=False))

    @property
    def terminal_shell(self) -> str:
        return str(self.get("terminal", "shell", default="") or "").strip()

    @property
    def terminal_startup_command(self) -> str:
        value = self.get("terminal", "startup_command", default="")
        return value.strip() if isinstance(value, str) else ""

    @property
    def terminal_cwd(self) -> str:
        return str(self.get("terminal", "cwd", default="") or "").strip()

    @property
    def terminal_activate_venv(self) -> bool:
        return bool(self.get("terminal", "activate_venv", default=True))

    @property
    def terminal_show_shell_sidebar(self) -> bool:
        return bool(self.get("terminal", "show_frame", default=True))

    @property
    def hotkey_bindings(self) -> dict[str, str]:
        v = self.get("hotkeys", "bindings", default=None)
        if not isinstance(v, dict):
            return default_hotkey_bindings()
        bindings = dict(v)
        for binding in ACTION_BINDINGS:
            bindings.setdefault(binding, _DEFAULT_HOTKEY_BINDINGS[binding])
        return bindings

    @property
    def shortcuts(self) -> dict[str, str]:
        v = self.get("shortcuts", default=None)
        return dict(v) if isinstance(v, dict) else {}

    def _reload(self) -> None:
        self._shared_revision = file_revision(self.settings_path)
        self._data = _parse_toml_file(self.settings_path)
        self._data["session"] = _parse_toml_file(self.session_path).get("session", {}) if self.session_path else {}

    def _watch_files(self) -> None:
        watched = self._watcher.files()
        for path in (self.settings_path, self.session_path):
            if path is not None and path.exists() and str(path) not in watched:
                self._watcher.addPath(str(path))

    def _poll_shared_settings(self):
        if file_revision(self.settings_path) != self._shared_revision:
            self._on_file_changed(str(self.settings_path))

    def _on_file_changed(self, path: str) -> None:
        # Atomic replacement detaches the watch on some platforms.
        if path in self._watcher.files():
            self._watcher.removePath(path)
        old_data = self._data
        self._reload()
        self._watch_files()
        if old_data != self._data:
            self.changed.emit()
