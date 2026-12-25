"""Hotkey and action-key manager for Theta-IDE.

Supports two pane-switching modes for any configured action key:

  - **Leader / modal**: tap Action key, then press a shortcut key within
    ``leader_timeout`` seconds.  Displayed in the status bar while active.
  - **Chorded**: hold Action key and press a shortcut key simultaneously.

While the Terminal takes precedence, the Action key goes to the shell there and
``terminal_action_key`` (Ctrl+Command+B by default) takes its place.

Default action key: Ctrl+B (tmux-style prefix).

    Action + 0 → Settings
    Action + 1 → Components
    Action + 2 → Experiment (config)
    Action + 3 → Training monitor
    Action + 4 → Results browser
    Action + 7 → Terminal
    Action + 8 → Console
    Action + ; → Previous pane
    Action + ? → Show keyboard shortcuts on the current screen

Plugins bind their own panels' keys through their commands' default hotkeys.

Configure the action key, leader timeout, terminal precedence, and pane
mappings in settings.toml under [hotkeys].
"""
from __future__ import annotations

import logging
import re
import sys
from typing import TYPE_CHECKING, Optional

from PyQt6.QtCore import QEvent, QKeyCombination, QObject, Qt, QTimer
from PyQt6.QtGui import QKeyEvent, QKeySequence
from PyQt6.QtWidgets import QApplication, QWidget

from .settings import ACTION_BINDINGS, KEY_HINTS_BINDING, PREVIOUS_PANE_BINDING

if TYPE_CHECKING:
    from .app import Window
    from .settings import SettingsManager

logger = logging.getLogger(__name__)

DOUBLE_ACTION_SHORTCUT = "Action + Action"
COMMAND_BINDING = "@command:"  # precedes a plugin command's ID where a pane ID would be


def action_shortcut_key(combo: str) -> str | None:
    """The key pressed after the action key in "Action + <key>", or None for any other shortcut."""
    match = re.fullmatch(r"\s*action\s*\+\s*(\S+)\s*", combo, re.IGNORECASE)
    return match[1].upper() if match else None

# ---------------------------------------------------------------------------
# Launcher keywords for panes
# ---------------------------------------------------------------------------

# Extra words the launcher matches for each pane (keyword -> pane ID).
PANE_KEYWORDS: dict[str, str] = {
    "preferences": "settings",
    "experiment": "config",
    "experiments": "config",
    "builder": "config",
    "training_monitor": "monitor",
    "results_browser": "results",
    "history": "results",
    "job_queue": "queue",
    "term": "terminal",
    "docs": "documentation",
    "doc": "documentation",
    "knowledge_base": "knowledge",
    "kb": "knowledge",
    "library": "knowledge",
}

# ---------------------------------------------------------------------------
# Key codes that are pure modifier keys.
# When the action key is one of these, matching is done by key code alone
# (the OS sets the key as its own modifier, so requiring an *additional*
# modifier would never fire).
# ---------------------------------------------------------------------------

_MODIFIER_KEY_CODES: frozenset[Qt.Key] = frozenset({
    Qt.Key.Key_Control,
    Qt.Key.Key_Shift,
    Qt.Key.Key_Alt,
    Qt.Key.Key_Meta,
    Qt.Key.Key_AltGr,
    Qt.Key.Key_Super_L,
    Qt.Key.Key_Super_R,
    Qt.Key.Key_CapsLock,
})
_KEY_CODES = {name.removeprefix("Key_").lower(): key for name, key in Qt.Key.__members__.items()}


def is_modifier_key(key: int) -> bool:
    return key in _MODIFIER_KEY_CODES


# ---------------------------------------------------------------------------
# macOS Ctrl ↔ Meta swap helpers
#
# Qt remaps physical keys on macOS so that user-visible names stay intuitive:
#
#   Physical key  │ Qt Key code   │ Qt Modifier
#   ──────────────┼───────────────┼─────────────────
#   Control  (⌃)  │ Key_Meta      │ MetaModifier      ← "ctrl" in Theta
#   Command  (⌘)  │ Key_Control   │ ControlModifier   ← "cmd" / "meta"
#   Option   (⌥)  │ Key_Alt       │ AltModifier
#
# These helpers return the correct Qt value per-platform so that "ctrl+b"
# always means the physical Control+B the user intends (tmux default).
# ---------------------------------------------------------------------------

def get_ctrl_key() -> Qt.Key:
    """Qt key code for the physical Control key (⌃ on macOS)."""
    return Qt.Key.Key_Meta if sys.platform == "darwin" else Qt.Key.Key_Control

def get_ctrl_modifier() -> Qt.KeyboardModifier:
    """Qt modifier flag for the physical Control key."""
    return Qt.KeyboardModifier.MetaModifier if sys.platform == "darwin" else Qt.KeyboardModifier.ControlModifier

def get_meta_key() -> Qt.Key:
    """Qt key code for the physical Command/Meta key (⌘ on macOS)."""
    return Qt.Key.Key_Control if sys.platform == "darwin" else Qt.Key.Key_Meta

def get_meta_modifier() -> Qt.KeyboardModifier:
    """Qt modifier flag for the physical Command/Meta key."""
    return Qt.KeyboardModifier.ControlModifier if sys.platform == "darwin" else Qt.KeyboardModifier.MetaModifier

_ctrl_key = get_ctrl_key
_ctrl_mod = get_ctrl_modifier
_meta_key = get_meta_key
_meta_mod = get_meta_modifier


def _action_modifiers() -> dict[str, Qt.KeyboardModifier]:
    return {
        "ctrl": get_ctrl_modifier(),
        "alt": Qt.KeyboardModifier.AltModifier,
        "shift": Qt.KeyboardModifier.ShiftModifier,
        "cmd" if sys.platform == "darwin" else "meta": get_meta_modifier(),
        "keypad": Qt.KeyboardModifier.KeypadModifier,
    }


def action_key_from_event(event: QKeyEvent) -> str | None:
    """Serialize one key press using the Action setting's physical modifier names."""
    try:
        key = Qt.Key(event.key())
    except ValueError:
        return None
    if key == Qt.Key.Key_unknown:
        return None
    if key == get_ctrl_key():
        return "ctrl"
    if key == get_meta_key():
        return "cmd" if sys.platform == "darwin" else "meta"
    if key == Qt.Key.Key_CapsLock:
        return "caps_lock"
    name = key.name.removeprefix("Key_").lower()
    if is_modifier_key(key):
        return name
    modifiers = [name for name, flag in _action_modifiers().items() if event.modifiers() & flag]
    return "+".join([*modifiers, name])


def action_key_sequence(key_name: str) -> QKeySequence:
    if not key_name:
        return QKeySequence()
    key, modifiers = parse_action_key(key_name)
    if key is None:
        return QKeySequence()
    if is_modifier_key(key):
        modifiers = None
    return QKeySequence(QKeyCombination(modifiers or Qt.KeyboardModifier.NoModifier, key))


# ---------------------------------------------------------------------------
# parse_action_key
# ---------------------------------------------------------------------------

def parse_action_key(key_name: str) -> tuple[Optional[Qt.Key], Optional[Qt.KeyboardModifier]]:
    """Parse a human-readable action-key string into ``(Qt.Key, modifier | None)``.

    Names always refer to *physical* keys, regardless of platform:

      ``ctrl``        → physical Control key  (⌃ on macOS)
      ``cmd``/``meta``→ physical Command/Meta key  (⌘ on macOS)
      ``alt``         → physical Option/Alt key  (⌥ on macOS)
      ``ctrl+b``      → physical Control + B  (the tmux default)

    Qt swaps Ctrl and Meta internally on macOS; the helpers above handle
    that transparently so callers never need to think about it.
    """
    cleaned = key_name.strip().lower().replace(" ", "_")

    # Single-token lookup — always resolves to the *physical* key
    _SINGLE: dict[str, tuple[Qt.Key, Optional[Qt.KeyboardModifier]]] = {
        "caps_lock": (Qt.Key.Key_CapsLock, None),
        "capslock":  (Qt.Key.Key_CapsLock, None),
        "caps":      (Qt.Key.Key_CapsLock, None),
        "ctrl":      (get_ctrl_key(),      get_ctrl_modifier()),
        "control":   (get_ctrl_key(),      get_ctrl_modifier()),
        "alt":       (Qt.Key.Key_Alt,       Qt.KeyboardModifier.AltModifier),
        "option":    (Qt.Key.Key_Alt,       Qt.KeyboardModifier.AltModifier),
        "meta":      (get_meta_key(),      get_meta_modifier()),
        "cmd":       (get_meta_key(),      get_meta_modifier()),
        "command":   (get_meta_key(),      get_meta_modifier()),
        "super":     (get_meta_key(),      get_meta_modifier()),
        "win":       (get_meta_key(),      get_meta_modifier()),
        "shift":     (Qt.Key.Key_Shift,     Qt.KeyboardModifier.ShiftModifier),
        "space":     (Qt.Key.Key_Space,     None),
        "spacebar":  (Qt.Key.Key_Space,     None),
        "tab":       (Qt.Key.Key_Tab,       None),
        "escape":    (Qt.Key.Key_Escape,    None),
        "esc":       (Qt.Key.Key_Escape,    None),
    }
    if cleaned in _SINGLE:
        return _SINGLE[cleaned]

    # Compound "modifier+key" (e.g. "ctrl+b", "alt+space", "cmd+grave")
    if "+" in cleaned or (cleaned.count("-") >= 1 and cleaned != "-"):
        delim = "+" if "+" in cleaned else "-"
        parts = [p.strip() for p in cleaned.split(delim)]
        mod = Qt.KeyboardModifier.NoModifier
        key: Optional[Qt.Key] = None
        for p in parts:
            if p in ("ctrl", "control"):
                mod |= _ctrl_mod()
            elif p in ("alt", "option"):
                mod |= Qt.KeyboardModifier.AltModifier
            elif p in ("meta", "cmd", "command", "super", "win"):
                mod |= _meta_mod()
            elif p in ("shift",):
                mod |= Qt.KeyboardModifier.ShiftModifier
            elif p == "keypad":
                mod |= Qt.KeyboardModifier.KeypadModifier
            else:
                key = _KEY_CODES.get(p)
        if key is not None:
            return key, mod if mod != Qt.KeyboardModifier.NoModifier else None

    # Fallback: bare Qt.Key name
    if cleaned in _KEY_CODES:
        return _KEY_CODES[cleaned], None

    logger.warning("Unknown action_key %r; falling back to Ctrl+B.", key_name)
    return Qt.Key.Key_B, _ctrl_mod()


# ---------------------------------------------------------------------------
# HotkeyManager
# ---------------------------------------------------------------------------

class HotkeyManager(QObject):
    """Application-wide event filter for Action-key pane shortcuts.

    Every configured action key is handled identically — there is no
    special-casing of specific keys.  The two activation modes are:

    1. **Leader (modal)**: tap Action key → status bar prompt appears →
       press a shortcut key within ``leader_timeout`` seconds → switch pane.
    2. **Chord**: hold Action key, press a shortcut key before releasing → switch pane.

    Pressing Action a second time switches to its assigned pane, if any.
    An unassigned second tap or Escape cancels leader mode.
    Auto-repeated key events are ignored for the action trigger.
    """

    def __init__(self, window: "Window", settings_manager: "SettingsManager") -> None:
        super().__init__(window)
        self.window = window
        self.settings_manager = settings_manager

        tabs = getattr(window, "tabs", None)
        self._current_pane = tabs.currentWidget() if tabs is not None else None
        self._previous_pane: QWidget | None = None
        if tabs is not None:
            tabs.stack.currentChanged.connect(self._record_pane_change)

        # Leader / chord state
        self._leader_active = False
        self._action_key_held = False  # True while action key is physically down
        self._terminal_bypassed = False  # armed by the terminal's action key: Theta takes the next key
        self._double_tap_key_held = False

        self._key_hints: QWidget | None = None  # the shortcut overlay while it is up
        self._key_hints_closing = False  # closed by the key press being handled

        self._leader_timer = QTimer(self)
        self._leader_timer.setSingleShot(True)
        self._leader_timer.timeout.connect(self._on_leader_timeout)

        self.reload_settings()
        self.settings_manager.changed.connect(self.reload_settings)

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        if hasattr(self.window, "installEventFilter"):
            self.window.installEventFilter(self)

    def reload_settings(self) -> None:
        """Re-read hotkey configuration from the settings manager."""
        self.enabled = self.settings_manager.hotkeys_enabled
        self.action_key_name = self.settings_manager.action_key
        self.action_key_code, self.action_modifier = parse_action_key(self.action_key_name)
        self.terminal_action_key_name = self.settings_manager.terminal_action_key
        self.terminal_action_key_code, self.terminal_action_modifier = (
            parse_action_key(self.terminal_action_key_name) if self.terminal_action_key_name else (None, None)
        )
        self.leader_timeout = self.settings_manager.hotkeys_leader_timeout
        self.terminal_precedence = self.settings_manager.hotkeys_terminal_precedence
        self.repeat_returns_to_previous_pane = self.settings_manager.hotkeys_repeat_returns_to_previous_pane

        # Reset transient state on any settings change
        self._action_key_held = False
        self._double_tap_key_held = False
        self._cancel_leader()

    def cleanup(self) -> None:
        """Remove event filters cleanly on window shutdown."""
        self._cancel_leader()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        if hasattr(self.window, "removeEventFilter"):
            self.window.removeEventFilter(self)

    # ── Terminal detection ────────────────────────────────────────────────

    def is_in_terminal(self, watched: Optional[QObject] = None) -> bool:
        """Return True if the user is currently inside the terminal pane."""
        terminal_panel = getattr(self.window, "terminal_panel", None)
        if terminal_panel is None:
            return False

        tabs = getattr(self.window, "tabs", None)
        if tabs and hasattr(tabs, "currentWidget"):
            try:
                if tabs.currentWidget() is not terminal_panel:
                    return False
                return True
            except RuntimeError:
                return False

        if watched is not None and isinstance(watched, QWidget):
            if watched is terminal_panel or terminal_panel.isAncestorOf(watched):
                return True

        app = QApplication.instance()
        if app:
            focus_w = app.focusWidget()
            if focus_w and (focus_w is terminal_panel or terminal_panel.isAncestorOf(focus_w)):
                return True

        return False

    def _uses_terminal_action_key(self, watched: Optional[QObject] = None) -> bool:
        return self.terminal_precedence and self.is_in_terminal(watched)

    def action_key_here(self) -> str:
        """The action key to press on the current screen."""
        return (self._uses_terminal_action_key() and self.terminal_action_key_name) or self.action_key_name

    def _terminal_owns_keys(self, watched: Optional[QObject] = None) -> bool:
        """Whether keys go to the shell rather than to an armed Action key or the shortcut overlay."""
        return self._key_hints is None and not self._terminal_bypassed and self._uses_terminal_action_key(watched)

    # ── Key matching ──────────────────────────────────────────────────────

    def is_action_key(self, event: QKeyEvent) -> bool:
        """Return True if *event* matches the configured action key.

        Modifier-only keys (CapsLock, Meta, Ctrl, …) are matched by key code
        alone — no separate modifier check needed, because the OS reports the
        key itself as its own modifier.

        Compound keys (e.g. Ctrl+B) require both the key code and the modifier.
        """
        return self._matches(event, self.action_key_code, self.action_modifier)

    def is_terminal_action_key(self, event: QKeyEvent) -> bool:
        return self._matches(event, self.terminal_action_key_code, self.terminal_action_modifier)

    def _is_action_key_here(self, event: QKeyEvent, watched: Optional[QObject] = None) -> bool:
        """Whether *event* is the action key where it was pressed. The shell keeps the usual one until Theta is armed."""
        if self._uses_terminal_action_key(watched) and self.is_terminal_action_key(event):
            return True
        return not self._terminal_owns_keys(watched) and self.is_action_key(event)

    @staticmethod
    def _matches(event: QKeyEvent, code: Optional[Qt.Key], modifier: Optional[Qt.KeyboardModifier]) -> bool:
        key, mods = event.key(), event.modifiers()
        if code is None or key != code:
            return False
        if mods & Qt.KeyboardModifier.ShiftModifier and not (
            key == Qt.Key.Key_Shift
            or (modifier and modifier & Qt.KeyboardModifier.ShiftModifier)
        ):
            return False

        # Modifier-only key: key code match is sufficient
        if code in _MODIFIER_KEY_CODES:
            return True

        required = modifier or Qt.KeyboardModifier.NoModifier
        if not required & Qt.KeyboardModifier.KeypadModifier:
            mods &= ~Qt.KeyboardModifier.KeypadModifier
        return mods == required

    @staticmethod
    def _is_question_mark(event: QKeyEvent) -> bool:
        """Most layouts type ? with Shift, which otherwise keeps a key from being a pane shortcut."""
        return event.key() == Qt.Key.Key_Question or event.text() == "?"

    def _pane_for_key(self, event: QKeyEvent) -> str | None:
        if self._is_question_mark(event):
            return self._bound_pane("?")
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            return None
        key = event.key()
        # A held modifier can change or suppress the text for these keys.
        if Qt.Key.Key_0 <= key <= Qt.Key.Key_9 or Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            target = chr(key)
        elif key == Qt.Key.Key_Semicolon:
            target = ";"
        else:
            target = event.text().strip().upper()
        return self._bound_pane(target) if target else None

    def _is_armed_pane_key(self, event: QKeyEvent) -> bool:
        """Whether an armed Action key turns this key into a pane shortcut, ahead of menu shortcuts."""
        if not (self._leader_active or self._action_key_held):
            return False
        if self._key_hints is not None and event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier
        ):
            return False  # the overlay also shows menu shortcuts, such as Ctrl+0
        return self._pane_for_key(event) is not None

    def is_in_hotkey_editor(self, watched: Optional[QObject] = None) -> bool:
        """Return True if a hotkey or shortcut editor field is currently focused or being edited."""
        app = QApplication.instance()
        focus_w = app.focusWidget() if app else None
        for w in (watched, focus_w):
            if w is not None:
                if getattr(w, "_is_hotkey_editor", False):
                    return True
                cname = w.__class__.__name__
                if cname in ("HotkeyComboEdit", "MenuShortcutEdit", "QKeySequenceEdit"):
                    return True
        return False

    # ── Event filter ──────────────────────────────────────────────────────

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # This filter sees every event in the app (a theme switch alone sends ~100k style/polish
        # events), so bail out on anything that isn't a key event before doing any other work.
        etype = event.type()
        if etype not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.ShortcutOverride):
            return False
        if etype == QEvent.Type.ShortcutOverride:
            # Qt checks menu shortcuts before delivering KeyPress.
            if not isinstance(event, QKeyEvent):
                return False
            if (
                self.enabled
                and not self.is_in_hotkey_editor(watched)
                and (
                    self._is_action_key_here(event, watched)
                    or (not self._terminal_owns_keys(watched) and (
                        self._is_armed_pane_key(event)
                        or (self._key_hints is not None and event.key() == Qt.Key.Key_Escape)
                    ))
                )
            ):
                event.accept()
                return True
            if self._key_hints is not None and not is_modifier_key(event.key()):
                self._cancel_leader()  # any other key closes the overlay and still does its job
            return False

        if not self.enabled:
            return super().eventFilter(watched, event)

        # When actively recording or editing a hotkey/shortcut, do not intercept keys
        if self.is_in_hotkey_editor(watched):
            self._cancel_leader()
            self._action_key_held = False
            return super().eventFilter(watched, event)

        # The second tap may have moved focus to the terminal while still held.
        if self._double_tap_key_held and isinstance(event, QKeyEvent) and event.key() in (
            self.action_key_code, self.terminal_action_key_code
        ):
            if event.isAutoRepeat():
                return True
            self._double_tap_key_held = False
            if etype == QEvent.Type.KeyRelease:
                return True

        # When the terminal pane is active, let it handle all keys uninterrupted
        if self._terminal_owns_keys(watched) and not (
            isinstance(event, QKeyEvent) and self._is_action_key_here(event, watched)
        ):
            self._action_key_held = False
            return super().eventFilter(watched, event)

        if etype == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            return self._handle_key_press(watched, event)
        if etype == QEvent.Type.KeyRelease and isinstance(event, QKeyEvent):
            return self._handle_key_release(watched, event)

        return super().eventFilter(watched, event)

    def _handle_key_press(self, watched: QObject, event: QKeyEvent) -> bool:
        key = event.key()

        # ── Step 1: action key pressed ────────────────────────────────────
        if self._is_action_key_here(event, watched):
            if event.isAutoRepeat():
                return True  # swallow auto-repeat silently
            if self._key_hints is not None:
                self._cancel_leader()  # start the shortcut the overlay shows from its first key
            if self._leader_active:
                pane_id = self._bound_pane("Action")
                self._action_key_held = False
                self._cancel_leader()
                if pane_id:
                    self._double_tap_key_held = True
                    self._activate_pane_binding(pane_id)
            else:
                self._action_key_held = True
                self._terminal_bypassed = self._uses_terminal_action_key(watched)
                self._activate_leader()
            return True

        # Shift+digit (e.g. '!' from Shift+1) must not trigger navigation
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and not self._is_question_mark(event):
            return False

        # ── Step 2: pure modifier keys never disturb leader state ─────────
        if is_modifier_key(key):
            return False

        # ── Step 3: only proceed if action mode is active ─────────────────
        is_modifier_chord = bool(self.action_modifier and event.modifiers() & self.action_modifier == self.action_modifier)
        if not (self._leader_active or self._action_key_held or is_modifier_chord):
            return False

        # ── Step 4: Escape cancels action mode ────────────────────────────
        if key == Qt.Key.Key_Escape and self.action_key_name not in ("escape", "esc"):
            self._action_key_held = False
            self._cancel_leader()
            return True

        pane_id = self._pane_for_key(event)

        if pane_id:
            if event.isAutoRepeat():
                return True
            self._action_key_held = False
            self._cancel_leader()
            self._activate_pane_binding(pane_id)
            return True

        # ── Step 6: any other key → cancel leader, let event pass through ──
        self._action_key_held = False
        self._cancel_leader()
        return False

    def _handle_key_release(self, watched: QObject, event: QKeyEvent) -> bool:
        key = event.key()

        # Action trigger released
        if self._is_action_key_here(event, watched):
            self._action_key_held = False
            # Do NOT cancel leader — tap-then-type still needs it active
            return True

        # Key code released (e.g. B released when Ctrl was already released)
        if key in (self.action_key_code, self.terminal_action_key_code):
            self._action_key_held = False
            return False

        # Modifier component released (e.g. Ctrl released in Ctrl+B chord)
        if is_modifier_key(key):
            self._action_key_held = False

        return False

    # ── Leader mode ───────────────────────────────────────────────────────

    def _activate_leader(self) -> None:
        self._leader_active = True
        if self.leader_timeout > 0:
            self._leader_timer.start(int(self.leader_timeout * 1000))
        sb = self.window.statusBar() if hasattr(self.window, "statusBar") else None
        if sb:
            key_label = self.action_key_here().replace("_", "+").title()
            timeout_ms = int(self.leader_timeout * 1000) if self.leader_timeout > 0 else 0
            second_tap = f"{key_label} to switch panes" if self._bound_pane("Action") else f"{key_label} to cancel"
            sb.showMessage(
                f"Action [{key_label}] · Press a pane shortcut · {second_tap} · Esc to cancel",
                timeout_ms,
            )

    def _cancel_leader(self) -> None:
        self._leader_active = False
        self._terminal_bypassed = False
        self._leader_timer.stop()
        self._close_key_hints()
        sb = self.window.statusBar() if hasattr(self.window, "statusBar") else None
        if sb and sb.currentMessage().startswith("Action ["):
            sb.clearMessage()

    def _on_leader_timeout(self) -> None:
        self._cancel_leader()

    # ── Shortcut overlay ──────────────────────────────────────────────────

    def toggle_key_hints(self) -> None:
        """Point every shortcut on the current screen at its control for a moment, or stop doing so.

        The Action key stays armed meanwhile, so a pane's second key alone opens it.
        """
        if self._key_hints is not None or self._key_hints_closing:
            self._cancel_leader()
            return
        from .key_hints import KeyHintOverlay, collect_hints

        note = "Press any shortcut to use it. Esc closes."
        if self.enabled and self._uses_terminal_action_key() and not self.terminal_action_key_name:
            note += " Choose an action key for the terminal in Settings → Hotkeys."
        self.window.tabs.hold_bar(True)
        overlay = KeyHintOverlay(self.window, collect_hints(self.window), note)
        overlay.dismissed.connect(self._cancel_leader)
        self._leader_timer.stop()
        self._leader_active = self.enabled
        self._key_hints = overlay
        overlay.open()

    def _close_key_hints(self) -> None:
        overlay, self._key_hints = self._key_hints, None
        if overlay is None:
            return
        overlay.close_hints()
        self.window.tabs.hold_bar(False)
        # The key that closed the overlay may be its own shortcut, which must not reopen it.
        self._key_hints_closing = True
        QTimer.singleShot(0, self._key_hints_closed)

    def _key_hints_closed(self) -> None:
        self._key_hints_closing = False

    # ── Pane navigation ───────────────────────────────────────────────────

    def _record_pane_change(self, index: int) -> None:
        current = self.window.tabs.widget(index) if index >= 0 else None
        if current is not self._current_pane:
            self._previous_pane = self._current_pane
            self._current_pane = current

    def switch_to_previous_pane(self) -> bool:
        """Return to the last active pane if it is still available."""
        previous = self._previous_pane
        if previous is None:
            return False
        if previous is self.window.settings_panel:
            return self.switch_to_pane("settings")
        for pane_id, entry in self.window.tabs.tabs.items():
            if entry["widget"] is previous:
                return self.switch_to_pane(pane_id)
        return False

    def _activate_pane_binding(self, pane_id: str) -> bool:
        if pane_id == PREVIOUS_PANE_BINDING:
            return self.switch_to_previous_pane()
        if pane_id == KEY_HINTS_BINDING:
            self.toggle_key_hints()
            return True
        if pane_id.startswith(COMMAND_BINDING):
            command = self.window.command_registry.get_command(pane_id.removeprefix(COMMAND_BINDING))
            if command is None:
                return False
            command.callback()
            return True
        if self.repeat_returns_to_previous_pane and self._current_pane is not None:
            target = (self.window.settings_panel if pane_id == "settings"
                      else self.window.tabs.tabs.get(pane_id, {}).get("widget"))
            if target is self._current_pane:
                return self.switch_to_previous_pane()
        return self.switch_to_pane(pane_id)

    def _bound_pane(self, key: str) -> Optional[str]:
        """The pane bound to ``Action + key`` in ``hotkeys.bindings``, else the plugin command that asks for it."""
        target = f"ACTION + {key}".upper()
        for pid, combo in self.settings_manager.hotkey_bindings.items():
            normalized = str(combo).strip().upper()
            if not normalized.startswith("ACTION"):
                normalized = f"ACTION + {normalized}"
            if normalized == target:
                return pid
        for context in getattr(getattr(self.window, "plugin_manager", None), "contexts", {}).values():
            if command_id := context.action_key_commands().get(key.upper()):
                return COMMAND_BINDING + command_id
        return None

    def get_pane_id_by_index(self, index: int) -> Optional[str]:
        """The pane bound to ``Action + <index>``."""
        return self._bound_pane(str(index))

    def switch_to_pane_by_index(self, index: int) -> bool:
        """Switch to the pane mapped to *index*."""
        pane_id = self.get_pane_id_by_index(index)
        if not pane_id:
            sb = self.window.statusBar() if hasattr(self.window, "statusBar") else None
            if sb:
                sb.showMessage(f"No pane mapped to Action + {index}", 2500)
            return False
        if pane_id in ACTION_BINDINGS or pane_id.startswith(COMMAND_BINDING):
            return self._activate_pane_binding(pane_id)
        return self.switch_to_pane(pane_id, index=index)

    def switch_to_pane(self, pane_id: str, index: Optional[int] = None) -> bool:
        """Switch the view to *pane_id*, unhiding it if necessary."""
        key_label = f"Action + {index}" if index is not None else "Hotkey"

        # Special case: Settings lives outside the normal tab stack
        if pane_id == "settings":
            panel = getattr(self.window, "settings_panel", None)
            if panel is not None and hasattr(self.window, "tabs"):
                self.window.tabs.setCurrentWidget(panel)
                sb = self.window.statusBar() if hasattr(self.window, "statusBar") else None
                if sb:
                    sb.showMessage(f"Switched to {pane_id.title()} ({key_label})", 3000)
                return True
            return False

        tabs = getattr(self.window, "tabs", None)
        if not tabs or not hasattr(tabs, "tabs"):
            return False

        if pane_id not in tabs.tabs:
            return False

        # If the tab is hidden, make it visible first
        if not tabs.is_tab_visible(pane_id):
            tabs.set_tab_visible(pane_id, True)
            if hasattr(self.window, "pane_sliders") and pane_id in self.window.pane_sliders:
                slider = self.window.pane_sliders[pane_id]
                slider.blockSignals(True)
                slider.setChecked(True)
                slider.blockSignals(False)
            if hasattr(self.window, "save_layout"):
                self.window.save_layout()

        entry = tabs.tabs[pane_id]
        tabs.setCurrentWidget(entry["widget"])
        display_name = entry.get("short") or entry.get("text") or pane_id.capitalize()
        sb = self.window.statusBar() if hasattr(self.window, "statusBar") else None
        if sb:
            sb.showMessage(f"Switched to {display_name} ({key_label})", 3000)
        return True
