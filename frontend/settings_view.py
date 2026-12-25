"""Organized, tabbed Settings view: category side-tabs on the left, the chosen page on the right."""
from __future__ import annotations

import sys
from functools import partial
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List

from PyQt6.QtCore import QByteArray, QEvent, QKeyCombination, QRectF, QSignalBlocker, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QIcon, QKeyEvent, QKeySequence, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from src.app.workspace import PROJECT_ROOT

from .hotkeys import DOUBLE_ACTION_SHORTCUT, action_key_from_event, action_key_sequence, is_modifier_key, parse_action_key
from .config_panel.controls import BOX_COLUMN_MARGINS, CONTENT_WIDTH
from .settings_controls import SettingsSection, settings_page, settings_row, settings_rule
from .settings import ACTION_BINDINGS, default_hotkey_bindings
from .sidetabs import ICON_SIZE, TAB_ICON_COLORS, svg_icon
from .theme import (
    DEFAULT_TYPOGRAPHY_THEME, TYPOGRAPHY_ROLES, TYPOGRAPHY_SIZE_RANGE, TYPOGRAPHY_THEMES, default_typography_family,
    resolve_typography, theme_color, typography_families, typography_overrides,
)
from .theme_gallery import ThemeGallery
from .typography_gallery import TypographyGallery
from .widgets import SmoothScrollArea, SpinBox as QSpinBox, ToggleSlider, label

if TYPE_CHECKING:
    from .app import Window

ICON_DIR = Path(__file__).resolve().parent / "icons"


def get_settings_icon(name: str, size: int = 20) -> QIcon:
    """Render icons/<name>.svg with current theme's text and accent colors."""
    p = Path(name)
    if p.exists() and p.is_file():
        source_path = p
    elif (ICON_DIR / f"{name}.svg").exists():
        source_path = ICON_DIR / f"{name}.svg"
    elif (ICON_DIR / name).exists():
        source_path = ICON_DIR / name
    else:
        return QIcon()

    source = source_path.read_text(encoding="utf-8")
    ratio = QApplication.instance().devicePixelRatio() if QApplication.instance() else 1.0
    icon = QIcon()

    colors = {
        (QIcon.Mode.Normal, QIcon.State.Off): "muted",
        (QIcon.Mode.Active, QIcon.State.Off): "text",
        (QIcon.Mode.Normal, QIcon.State.On): "accent",
        (QIcon.Mode.Active, QIcon.State.On): "accent",
    }
    for (mode, state), role in colors.items():
        rendered_src = source.replace("currentColor", theme_color(role)).encode("utf-8")
        renderer = QSvgRenderer(QByteArray(rendered_src))
        pixmap = QPixmap(round(size * ratio), round(size * ratio))
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter, QRectF(0, 0, pixmap.width(), pixmap.height()))
        painter.end()
        pixmap.setDevicePixelRatio(ratio)
        icon.addPixmap(pixmap, mode, state)
    return icon


TAB_SPECS = [
    {
        "id": "appearance",
        "title": "Appearance",
        "subtitle": "Theme, display scale, and workspace layout",
        "icon": "appearance",
    },
    {
        "id": "plugins",
        "title": "Plugins",
        "subtitle": "Manage bundled and community plugins",
        "icon": "plugins_core",
    },
    {
        "id": "hotkeys",
        "title": "Hotkeys",
        "subtitle": "Keyboard shortcuts for panes and menu actions",
        "icon": "hotkeys",
    },
    {
        "id": "backend",
        "title": "Training Pipeline",
        "subtitle": "The Python environment that composes configs and runs training",
        "icon": "backend",
    },
    {
        "id": "terminal",
        "title": "Terminal",
        "subtitle": "Appearance, shell, start folder and Python environment for the Terminal pane",
        "icon": "terminal",
    },
    {
        "id": "editor",
        "title": "Text Editor",
        "subtitle": "Default editor and text editing preferences",
        "icon": "editor",
    },
    {
        "id": "workspaces",
        "title": "Workspaces",
        "subtitle": "Workspace data, the settings file, and settings presets",
        "icon": "storage",
    },
]

ALL_TAB_SPECS = TAB_SPECS
 

AVAILABLE_PANES = [
    ("settings", "Settings"),
    ("components", "Components"),
    ("component_hub", "Component Hub"),
    ("config", "Experiment Builder"),
    ("monitor", "Training Monitor"),
    ("results", "Results Browser"),
    ("discussion", "Discussion"),
    ("knowledge", "Knowledge Base"),
    ("queue", "Job Queue"),
    ("terminal", "Terminal"),
    ("console", "Console"),
    ("none", "— Unassigned / Disabled —"),
]

DEFAULT_MENU_SHORTCUTS = [
    ("launch_training", "Launch training", "F5"),
    ("stop_run", "Stop training", "Shift+F5"),
    ("new_experiment", "New document / experiment", "Ctrl+N"),
    ("open_text_file", "Open text file", "Ctrl+O"),
    ("reload_components", "Reload component code", "Ctrl+Alt+R"),
    ("export_config", "Save As YAML…", "Ctrl+Shift+S"),
    ("save_config", "Save document / configuration", "Ctrl+S"),
    ("split_tab_right", "Split experiment tab right", "Ctrl+\\"),
    ("add_to_queue", "Add to queue", "Ctrl+Shift+Q"),
    ("toggle_queue", "Start or pause queue", "Ctrl+Shift+R"),
    ("start_demo", "Start simulated demo", "Ctrl+F5"),
    ("zoom_in", "Zoom in (increase text size)", "Ctrl++"),
    ("zoom_out", "Zoom out (decrease text size)", "Ctrl+-"),
    ("reset_zoom", "Reset zoom (default text size)", "Ctrl+0"),
    ("open_launcher", "Open launcher (panels, plugins, settings, commands)", "Ctrl+Space"),
    ("open_docs", "Open the documentation", "F1"),
    ("show_key_hints", "Show keyboard shortcuts", "Shift+F1"),
    ("restart_app", "Restart ThetaIDE", ""),
    ("quit", "Quit", "Ctrl+Q"),
]


# Sidebar panes the app always has, in their default order; plugin tabs follow them.
BUILT_IN_PANES = (
    ("components", "Components"),
    ("component_hub", "Component Hub"),
    ("config", "Experiment Builder"),
    ("workflows", "Workflows"),
    ("monitor", "Training Monitor"),
    ("results", "Results Browser"),
    ("discussion", "Discussion"),
    ("knowledge", "Knowledge Base"),
    ("queue", "Job Queue"),
    ("terminal", "Terminal"),
    ("console", "Console"),
)

SIDE_TAB_ICON = 20      # px
SIDE_TAB_ICON_GAP = 8   # px of space between a settings tab's icon and its label


class SettingsSideTabButton(QToolButton):
    """Button in the left settings navigation bar."""

    def __init__(self, tab_id: str, title: str, icon_name: str, parent=None):
        super().__init__(parent)
        self.tab_id = tab_id
        self.title_text = title
        self.icon_name = icon_name
        self.setObjectName("settingsSideTab")
        self.setCheckable(True)
        self.setAutoRaise(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setText(title.replace("&", "&&"))  # a lone & would mark a mnemonic
        self.setToolTip(f"Configure {title}")
        self.setIconSize(QSize(SIDE_TAB_ICON + SIDE_TAB_ICON_GAP, SIDE_TAB_ICON))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(38)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_icon()

    def refresh_icon(self):
        icon = get_settings_icon(self.icon_name, SIDE_TAB_ICON)
        if not icon.isNull():
            self.setIcon(_with_trailing_gap(icon))


def _with_trailing_gap(icon: QIcon) -> QIcon:
    """The icon on a canvas SIDE_TAB_ICON_GAP px wider, transparent on the right, so the
    tab's text sits a little further from it (QToolButton has no icon-text spacing setting)."""
    ratio = QApplication.instance().devicePixelRatio() if QApplication.instance() else 1.0
    padded = QIcon()
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Active, QIcon.Mode.Selected, QIcon.Mode.Disabled):
        for state in (QIcon.State.Off, QIcon.State.On):
            glyph = icon.pixmap(QSize(SIDE_TAB_ICON, SIDE_TAB_ICON), ratio, mode, state)
            canvas = QPixmap(round((SIDE_TAB_ICON + SIDE_TAB_ICON_GAP) * ratio), round(SIDE_TAB_ICON * ratio))
            canvas.setDevicePixelRatio(ratio)
            canvas.fill(Qt.GlobalColor.transparent)
            painter = QPainter(canvas)
            painter.drawPixmap(0, 0, glyph)
            painter.end()
            padded.addPixmap(canvas, mode, state)
    return padded


class DynamicStackedWidget(QStackedWidget):
    """QStackedWidget sized by its current page only.

    A plain QStackedWidget's layout takes its minimum height from the tallest page, so inside a
    scroll area every short page gained the Hotkeys page's height of empty space to scroll into.
    Hidden pages get the Ignored size policy, which the stacked layout skips. Width is
    unconstrained to prevent child sizeHint blowup in the QScrollArea. The height hints include the
    stack's contents margins. The stack must be the scroll area's widget itself: a layout around it
    would ask the stacked layout (tallest page) instead of heightForWidth below.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentChanged.connect(self._fit_current_page)

    def addWidget(self, widget):
        index = super().addWidget(widget)
        self._fit_current_page()
        return index

    def _fit_current_page(self, _index=None):
        current = self.currentWidget()
        for i in range(self.count()):
            page = self.widget(i)
            if page is current:
                page.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            else:
                page.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.updateGeometry()
        # The stack sits in the scroll area's viewport, which has no layout, so the new size hint
        # never reaches the scroll area on its own; ask it to re-fit the page now.
        area = self.parentWidget().parentWidget() if self.parentWidget() else None
        if isinstance(area, QScrollArea):
            QApplication.sendEvent(area, QEvent(QEvent.Type.LayoutRequest))

    def _vertical_margins(self) -> int:
        margins = self.contentsMargins()
        return margins.top() + margins.bottom()

    def minimumSizeHint(self) -> QSize:
        curr = self.currentWidget()
        h = curr.minimumSizeHint().height() if curr is not None else 0
        return QSize(0, h + self._vertical_margins())

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        # QStackedLayout.heightForWidth returns the tallest of *all* pages, and the scroll area
        # sizes its content from it whenever pages hold word-wrapped labels. Answer for the
        # current page only.
        curr = self.currentWidget()
        if curr is None:
            return self._vertical_margins()
        margins = self.contentsMargins()
        inner = max(0, width - margins.left() - margins.right())
        hfw = curr.heightForWidth(inner) if curr.hasHeightForWidth() else -1
        return max(hfw, curr.minimumSizeHint().height()) + self._vertical_margins()

    def sizeHint(self) -> QSize:
        curr = self.currentWidget()
        h = curr.sizeHint().height() if curr is not None else 0
        return QSize(0, h + self._vertical_margins())


class SettingsDetailWindow(QFrame):
    """The settings page area: the active category's header over its scrollable page.

    The page's boxes form a centered column as wide as the Experiments and Components boxes
    (CONTENT_WIDTH); wider windows leave the space on both sides empty.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("settingsOverlayLayer")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.current_tab_id = "appearance"

        self.outer_layout = QHBoxLayout(self)
        self.outer_layout.setContentsMargins(0, 0, 0, 0)
        self.outer_layout.setSpacing(0)

        self.card = QFrame(self)
        self.card.setObjectName("settingsDetailCard")
        self.card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(24, 20, 24, 20)
        card_layout.setSpacing(14)

        header_row = QHBoxLayout()
        header_row.setSpacing(12)

        self.icon_label = QLabel()
        self.icon_label.setFixedSize(28, 28)
        self.icon_label.setScaledContents(True)
        header_row.addWidget(self.icon_label)

        self.title_label = label("Settings", "heading")
        header_row.addWidget(self.title_label, 1)

        card_layout.addLayout(header_row)

        # Subtle separator
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setObjectName("settingsSeparator")
        card_layout.addWidget(sep)

        # Content Area: Scrollable stacked pages (vertical only, no horizontal scrollbars)
        self.scroll_area = SmoothScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setObjectName("settingsScrollArea")
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.verticalScrollBar().setSingleStep(16)
        if hasattr(self.scroll_area, "viewport") and self.scroll_area.viewport():
            self.scroll_area.viewport().setAutoFillBackground(True)

        self.pages_stack = DynamicStackedWidget()
        self.pages_stack.setMaximumWidth(CONTENT_WIDTH)
        self.pages_stack.setContentsMargins(*BOX_COLUMN_MARGINS)
        self.scroll_area.setWidget(self.pages_stack)
        self.scroll_area.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        card_layout.addWidget(self.scroll_area, 1)

        self.outer_layout.addWidget(self.card, 1)

    def set_header(self, title: str, icon_name: str):
        self.title_label.setText(title)
        icon = get_settings_icon(icon_name, 28)
        if not icon.isNull():
            pix = icon.pixmap(28, 28)
            self.icon_label.setPixmap(pix)
            self.icon_label.setVisible(True)
        else:
            self.icon_label.setVisible(False)


def normalize_hotkey_combo(text: str) -> str:
    """Normalize user input (e.g. '1', 'Action + 1', 't', 'Action + T') to canonical 'Action + <KEY>' or empty."""
    cleaned = text.strip()
    if not cleaned or cleaned.lower() in ("none", "unassigned", "-", "disabled", "clear", ""):
        return ""
    lower = cleaned.lower()
    if lower.startswith("action"):
        cleaned = cleaned[6:]
    elif lower.startswith("leader"):
        cleaned = cleaned[6:]
    # Strip any leading/trailing spaces and plus signs (e.g. " + 1" -> "1", "+ C" -> "C")
    cleaned = cleaned.strip(" +").strip()
    cleaned = cleaned.upper()
    if not cleaned:
        return ""
    if cleaned == "ACTION":
        return DOUBLE_ACTION_SHORTCUT
    return f"Action + {cleaned}"


def normalize_menu_shortcut(shortcut_str: str) -> str:
    """Normalize user-entered shortcut string for Qt QKeySequence.

    Replaces 'cmd' and 'command' with 'Ctrl' so that macOS command shortcuts
    are properly parsed by QKeySequence on all platforms.
    """
    if not shortcut_str:
        return ""
    import re
    return re.sub(r"(?i)\b(cmd|command)\b", "Ctrl", str(shortcut_str).strip())


def _action_chord(combo: str, modifier) -> str:
    """The menu-style key sequence ("Meta+R" for ⌃R on macOS) that ``Action + R`` also answers to.

    None when the action modifier is the menu-shortcut modifier (Ctrl on Linux and Windows, ⌘ on
    macOS): menu shortcuts own those chords, and the action key still works as a leader there."""
    if (modifier is None or modifier == Qt.KeyboardModifier.ControlModifier
            or not combo.startswith("Action + ") or combo == DOUBLE_ACTION_SHORTCUT):
        return ""
    key = QKeySequence(combo[len("Action + "):])
    if key.count() != 1:
        return ""
    chord = QKeySequence(QKeyCombination(modifier, key[0].key()))
    return chord.toString(QKeySequence.SequenceFormat.PortableText)


def _set_shortcut_state(editor, state):
    if editor.property("shortcutState") != state:
        editor.setProperty("shortcutState", state)
        editor.style().polish(editor)
        editor.update()


class ActionKeyEdit(QLineEdit):
    """Record a key combination, including a modifier pressed by itself."""

    bindingChanged = pyqtSignal(str)
    _is_hotkey_editor = True

    def __init__(self, binding: str, parent=None):
        super().__init__(parent)
        self._binding = ""
        self._recording = False
        self._modifier_key = None
        self.setReadOnly(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_binding(binding)

    def set_binding(self, binding: str):
        self._binding = binding
        if not self._recording:
            self.setPlaceholderText("Unassigned")
            self.setText(action_key_sequence(binding).toString(QKeySequence.SequenceFormat.NativeText))

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._recording = True
        self.setPlaceholderText("Press a key or key combination…")
        self.clear()
        _set_shortcut_state(self, "recording")

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._recording = False
        self._modifier_key = None
        self.set_binding(self._binding)
        _set_shortcut_state(self, "")

    def event(self, event):
        if self._recording and isinstance(event, QKeyEvent):
            kind = event.type()
            if kind == QEvent.Type.ShortcutOverride:
                event.accept()
                return True
            if kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                if not event.isAutoRepeat():
                    self._record_key(event)
                return True
        return super().event(event)

    def _record_key(self, event: QKeyEvent):
        key = event.key()
        if event.type() == QEvent.Type.KeyPress:
            if is_modifier_key(key) and key != Qt.Key.Key_CapsLock:
                self._modifier_key = key
                return
        elif key != self._modifier_key:
            return
        binding = action_key_from_event(event)
        if binding is not None:
            self._recording = False
            self.set_binding(binding)
            self.clearFocus()
            self.bindingChanged.emit(binding)


class HotkeyComboEdit(QLineEdit):
    """Interactive hotkey input field for pane navigation chords.

    Accepts keyboard input directly (e.g. pressing '1' sets 'Action + 1',
    pressing 'T' sets 'Action + T', pressing the leader sets 'Action + Action',
    and Backspace/Delete clears).
    """

    comboChanged = pyqtSignal(str)
    _is_hotkey_editor = True

    def __init__(self, canonical_combo: str = "", parent=None, *,
                 is_action_key: Callable[[QKeyEvent], bool]):
        super().__init__(parent)
        self._is_action_key = is_action_key
        self._canonical_combo = canonical_combo
        self.setText(canonical_combo)
        self.setPlaceholderText("Unassigned")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.editingFinished.connect(self._on_editing_finished)

    def clear_binding(self):
        self.set_canonical_combo("")
        self.comboChanged.emit("")

    def get_canonical_combo(self) -> str:
        return self._canonical_combo

    def set_canonical_combo(self, combo: str):
        self._canonical_combo = combo
        self.blockSignals(True)
        self.setText(combo)
        self.blockSignals(False)

    def keyPressEvent(self, event):
        if self._is_action_key(event):
            if not event.isAutoRepeat():
                self.set_canonical_combo(DOUBLE_ACTION_SHORTCUT)
                self.comboChanged.emit(DOUBLE_ACTION_SHORTCUT)
            return

        key = event.key()
        # Ignore pure modifiers alone
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta):
            super().keyPressEvent(event)
            return

        # Clear on Backspace or Delete
        if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            self.set_canonical_combo("")
            self.comboChanged.emit("")
            return

        # Cancel / exit focus on Escape
        if key == Qt.Key.Key_Escape:
            self.clearFocus()
            return

        # Check for digit (0-9)
        if Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            digit = str(key - Qt.Key.Key_0)
            combo = f"Action + {digit}"
            self.set_canonical_combo(combo)
            self.comboChanged.emit(combo)
            return

        # Check for letter/printable text
        text = ";" if key == Qt.Key.Key_Semicolon else event.text().strip().upper()
        if text and len(text) == 1 and (text.isalnum() or text in "+-_/;?"):
            combo = f"Action + {text}"
            self.set_canonical_combo(combo)
            self.comboChanged.emit(combo)
            return

        super().keyPressEvent(event)

    def _on_editing_finished(self):
        normalized = normalize_hotkey_combo(self.text())
        if normalized != self._canonical_combo:
            self.set_canonical_combo(normalized)
            self.comboChanged.emit(normalized)

class MenuShortcutEdit(QLineEdit):
    """Interactive hotkey input field for application menu shortcuts.

    When clicked or focused, enters listening mode to capture a single key combo,
    overwriting whatever was there previously. Backspace/Delete clears the shortcut,
    Escape cancels and restores the previous shortcut.
    """

    keySequenceChanged = pyqtSignal(QKeySequence)
    comboChanged = pyqtSignal(str)
    _is_hotkey_editor = True

    def __init__(self, key_sequence: QKeySequence | str = "", parent=None):
        super().__init__(parent)
        self._is_recording = False
        self._canonical_sc = ""
        self._has_conflict = False
        self.setReadOnly(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setPlaceholderText("Unassigned")
        if key_sequence:
            self.setKeySequence(key_sequence)
        else:
            self._update_appearance()

    def keySequence(self) -> QKeySequence:
        return QKeySequence(self._canonical_sc) if self._canonical_sc else QKeySequence()

    def setKeySequence(self, seq: QKeySequence | str):
        if isinstance(seq, QKeySequence):
            sc_str = seq.toString(QKeySequence.SequenceFormat.PortableText)
        else:
            sc_str = str(seq or "")
        norm = normalize_menu_shortcut(sc_str)
        self._canonical_sc = norm
        self._is_recording = False
        self.setText(self.keySequence().toString(QKeySequence.SequenceFormat.NativeText))
        if not norm:
            self.setPlaceholderText("Unassigned")
        self._update_appearance()
        if not self.signalsBlocked():
            self.keySequenceChanged.emit(self.keySequence())
            self.comboChanged.emit(norm)

    def set_conflict_style(self, has_conflict: bool):
        if self._has_conflict != has_conflict:
            self._has_conflict = has_conflict
            self._update_appearance()

    def _update_appearance(self):
        state = "recording" if self._is_recording else "conflict" if self._has_conflict else ""
        _set_shortcut_state(self, state)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        self._start_recording()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._start_recording()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if self._is_recording:
            self._stop_recording(revert=True)

    def _start_recording(self):
        self._is_recording = True
        self.setPlaceholderText("Press shortcut…")
        self.setText("")
        self._update_appearance()

    def _stop_recording(self, revert: bool = False):
        self._is_recording = False
        if revert:
            self.setText(self.keySequence().toString(QKeySequence.SequenceFormat.NativeText))
        if not self._canonical_sc:
            self.setPlaceholderText("Unassigned")
        self._update_appearance()

    def keyPressEvent(self, event: QKeyEvent):
        key = event.key()
        mods = event.modifiers()

        # 1. Escape cancels recording
        if key == Qt.Key.Key_Escape:
            self._stop_recording(revert=True)
            self.clearFocus()
            event.accept()
            return

        # 2. Backspace or Delete without modifiers clears the shortcut
        if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) and not (mods & ~Qt.KeyboardModifier.KeypadModifier):
            self.setKeySequence("")
            self.clearFocus()
            event.accept()
            return

        # 3. Pure modifier keys: show live modifier feedback while waiting for combination key
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta):
            parts = []
            if mods & Qt.KeyboardModifier.ControlModifier:
                parts.append("Cmd" if sys.platform == "darwin" else "Ctrl")
            if mods & Qt.KeyboardModifier.AltModifier:
                parts.append("Option" if sys.platform == "darwin" else "Alt")
            if mods & Qt.KeyboardModifier.ShiftModifier:
                parts.append("Shift")
            if mods & Qt.KeyboardModifier.MetaModifier:
                parts.append("Ctrl" if sys.platform == "darwin" else "Meta")
            if parts:
                self.setText(" + ".join(parts) + " + …")
            event.accept()
            return

        # 4. Main key pressed with or without modifiers
        comb = event.keyCombination()
        seq = QKeySequence(comb)
        sc_str = seq.toString(QKeySequence.SequenceFormat.PortableText)
        norm = normalize_menu_shortcut(sc_str)

        if norm:
            self.setKeySequence(norm)
            self.clearFocus()
            event.accept()
            return

        super().keyPressEvent(event)


class SettingsView(QWidget):
    """Complete, organized settings view: category side-tabs on the left, the chosen page beside them."""

    def __init__(self, window: Window, parent=None, *, lazy=False):
        super().__init__(parent)
        self.window = window
        self.active_tab_id: str | None = None
        self.action_key_edit: ActionKeyEdit | None = None
        self.terminal_action_key_edit: ActionKeyEdit | None = None
        self.tab_buttons: Dict[str, SettingsSideTabButton] = {}
        self.pane_hotkey_edits: Dict[str, HotkeyComboEdit] = {}
        self.pane_conflict_labels: Dict[str, QLabel] = {}
        self.menu_shortcut_edits: Dict[str, MenuShortcutEdit] = {}
        self.menu_conflict_labels: Dict[str, QLabel] = {}
        self.notification_toggles: Dict[str, ToggleSlider] = {}
        self.slider_term: ToggleSlider | None = None
        self.conflict_banner: QFrame | None = None
        self.conflict_banner_label: QLabel | None = None
        self.menu_conflict_banner: QFrame | None = None
        self.menu_conflict_banner_label: QLabel | None = None

        # Main horizontal layout: Side-tab on the left, Content stack on the right
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ── 1. Left Side-Tab ───────────────────────────────────────────────────
        self.sidebar_frame = QFrame()
        self.sidebar_frame.setObjectName("settingsSidebar")

        sb_layout = QVBoxLayout(self.sidebar_frame)
        sb_layout.setContentsMargins(10, 16, 10, 14)
        sb_layout.setSpacing(6)

        # Navigation tabs list
        for spec in TAB_SPECS:
            tid = spec["id"]
            btn = SettingsSideTabButton(tid, spec["title"], spec["icon"], self.sidebar_frame)
            btn.clicked.connect(lambda _, t=tid: self.on_tab_button_clicked(t))
            self.tab_buttons[tid] = btn
            sb_layout.addWidget(btn)

        sb_layout.addStretch()

        layout.addWidget(self.sidebar_frame)

        # ── 2. Right: the active category's page ─────────────────────────────
        self.settings_window = SettingsDetailWindow(self)
        layout.addWidget(self.settings_window, 1)

        # ── 3. Build Pages inside the Settings Window ─────────────────────────
        self.page_widgets: Dict[str, QWidget] = {}
        self._page_builders = {
            "appearance": self._build_appearance_page,
            "plugins": self._build_plugins_page,
            "hotkeys": self._build_hotkeys_page,
            "backend": self._build_backend_page,
            "terminal": self._build_terminal_page,
            "editor": self._build_editor_page,
            "workspaces": self._build_workspaces_page,
        }
        if not lazy:
            self.build_pages()

        # Apply initial styling
        self.refresh_styles()

        # Keep hotkeys & settings in sync with live settings changes
        if hasattr(self.window, "settings_manager") and self.window.settings_manager:
            self.window.settings_manager.changed.connect(self.sync_from_settings)

    # ── Page Builders ────────────────────────────────────────────────────────

    def build_pages(self):
        """Construct the settings pages inside the settings window stack."""
        for tab_id in self._page_builders:
            self._ensure_page(tab_id)

    def _ensure_page(self, tab_id):
        if tab_id not in self.page_widgets and tab_id in self._page_builders:
            page = self._page_builders[tab_id]()
            self.page_widgets[tab_id] = page
            self.settings_window.pages_stack.addWidget(page)

    def _build_appearance_page(self) -> QWidget:
        page = settings_page()
        layout = page.layout()
        theme = SettingsSection("Themes")
        self.theme_gallery = ThemeGallery(self.window.theme_manager)
        self.theme_gallery.theme_selected.connect(self.window.settings_theme_selected)
        theme.add_widget(self.theme_gallery)
        layout.addWidget(theme)

        layout.addWidget(self._build_typography_section())

        panels = SettingsSection("Sidebar", "Choose which panels show in the sidebar, and the icon for those that offer several.")
        layout.addWidget(panels)
        self.panes_grid = QVBoxLayout()
        self.panes_grid.setSpacing(8)
        panels.add_layout(self.panes_grid)
        self.rebuild_pane_switches()
        if getattr(self.window, "tabs", None) is not None:
            self.window.tabs.tabsChanged.connect(self.rebuild_pane_switches)
            self.window.tabs.tabVisibilityChanged.connect(self._sync_pane_switch)
            self.window.tabs.tabIconChanged.connect(self._sync_pane_icon)
        panels.add_action("Restore default sidebar", self.window.reset_sidebar_layout,
                          "Show all panels and restore their original order")

        layout_section = SettingsSection("Layout")
        layout.addWidget(layout_section)
        sidebar = layout_section.add_subsection("Sidebar behavior")
        self.window.settings_button_logo_toggle = ToggleSlider(
            checked=self.window.settings_manager.settings_button_logo
        )
        self.window.settings_button_logo_toggle.toggled.connect(
            lambda enabled: self.window.settings_manager.set("appearance", "settings_button_logo", enabled)
        )
        sidebar.add_setting("Use Theta logo for Settings", self.window.settings_button_logo_toggle)
        self.window.auto_hide_slider = ToggleSlider(
            checked=bool(self.window.settings_manager.get("sidebar", "auto_hide", default=False)))
        self.window.auto_hide_slider.setToolTip("Hide the sidebar until you hover the left edge")
        self.window.auto_hide_slider.setAccessibleName("Toggle sidebar auto-hide")
        self.window.auto_hide_slider.toggled.connect(lambda on: self.window.tabs.set_auto_hide(on))
        sidebar.add_setting("Auto-hide sidebar", self.window.auto_hide_slider,
                            help_text="Hover over the left edge to reveal the sidebar.")
        self.start_panel_combos = {}
        for key, title, help_text in (
            ("reopen_panel", "Panel on reopen", "The panel Theta shows when you bring its running window back."),
            ("restart_panel", "Panel on restart", "The panel Theta shows after Restart ThetaIDE or Reload."),
        ):
            combo = QComboBox()
            combo.setAccessibleName(title)
            combo.currentIndexChanged.connect(lambda index, k=key: self._select_start_panel(k, index))
            sidebar.add_setting(title, combo, help_text=help_text)
            self.start_panel_combos[key] = combo
        self._refresh_start_panels()
        if getattr(self.window, "tabs", None) is not None:
            self.window.tabs.tabsChanged.connect(self._refresh_start_panels)
        self.window.settings_manager.changed.connect(self._refresh_start_panels)
        sidebar.add_action("Reset UI layout", self._reset_ui_layout, "Restore default pane sizes and layout")

        defaults = layout_section.add_subsection("Experiment panel defaults")
        self.defaults_toggle = ToggleSlider(checked=self.window.settings_manager.show_resolved_defaults)
        self.defaults_toggle.toggled.connect(self._on_show_resolved_defaults_toggled)
        self.window.toggle_resolved_defaults = self.defaults_toggle
        defaults.add_setting("Show resolved defaults", self.defaults_toggle)

        self.method_agent_defaults_toggle = ToggleSlider(checked=self.window.settings_manager.show_method_agent_defaults)
        self.method_agent_defaults_toggle.toggled.connect(self._on_show_method_agent_defaults_toggled)
        defaults.add_setting("Show algorithm defaults in Methods", self.method_agent_defaults_toggle)

        self.method_model_defaults_toggle = ToggleSlider(checked=self.window.settings_manager.show_method_model_defaults)
        self.method_model_defaults_toggle.toggled.connect(self._on_show_method_model_defaults_toggled)
        defaults.add_setting("Show model defaults in Methods", self.method_model_defaults_toggle)

        self.all_defaults_toggle = ToggleSlider(checked=self.window.settings_manager.show_all_default_params)
        self.all_defaults_toggle.toggled.connect(self._on_show_all_default_params_toggled)
        defaults.add_setting("Show all default parameters", self.all_defaults_toggle)
        developer = layout_section.add_subsection("Developer")
        self._add_developer_settings(developer)
        return page

    def _refresh_start_panels(self):
        panes = self._pane_names()
        for key, combo in self.start_panel_combos.items():
            chosen = self.window.settings_manager.start_panel(key == "restart_panel")
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItem("Last used panel", "last")
                for pid, name in panes:
                    combo.addItem(name, pid)
                selected = combo.findData(chosen)
                if selected < 0:
                    combo.addItem(f"{chosen} (unavailable; opens the last used panel)", chosen)
                    selected = combo.count() - 1
                combo.setCurrentIndex(selected)

    def _select_start_panel(self, key, index):
        value = self.start_panel_combos[key].itemData(index)
        if value:
            self.window.settings_manager.set("sidebar", key, value)

    def _pane_names(self):
        """(id, name) of every sidebar tab: the built-in panes first, then any a plugin added."""
        tabs = getattr(self.window, "tabs", None)
        present = tabs.tabs if tabs is not None else {}
        panes = [(pid, name) for pid, name in BUILT_IN_PANES if pid in present]
        known = {pid for pid, _ in panes}
        for tid, entry in present.items():
            if tid not in known:
                panes.append((tid, entry.get("text") or entry.get("short") or tid.capitalize()))
        return panes

    def _reset_ui_layout(self):
        self.window.restoreState(self.window.default_layout)
        self.window.statusBar().showMessage("Restored default UI layout.", 4000)

    def _add_developer_settings(self, section):
        self.reload_button_toggle = ToggleSlider(checked=self.window.settings_manager.show_reload_button)
        self.reload_button_toggle.setAccessibleName("Show Reload button in footer")
        self.reload_button_toggle.setToolTip("Show a button at the bottom right to restart ThetaIDE and load code changes.")
        self.reload_button_toggle.toggled.connect(
            lambda enabled: self.window.settings_manager.set("appearance", "show_reload_button", bool(enabled))
        )
        section.add_setting("Show reload button in footer", self.reload_button_toggle)

    def rebuild_pane_switches(self):
        """One visibility switch per sidebar tab: the built-in panes first, then any a plugin added."""
        grid = getattr(self, "panes_grid", None)
        if grid is None:
            return
        # Hide what's taken out as well as deleting it: deleteLater only runs once the event loop does,
        # and plugins add their tabs (and so rebuild this) while the window is still being built. Until
        # then the old labels and switches stayed visible, piled up at the card's top-left corner.
        while grid.count():
            item = grid.takeAt(0)
            widget = item.widget()
            widget.hide()
            widget.deleteLater()

        tabs = getattr(self.window, "tabs", None)
        pane_metadata = self._pane_names()

        self.window.pane_sliders = {}
        self.pane_icon_buttons = {}  # panel id -> {icon name: button}
        for pid, name in pane_metadata:
            slider = ToggleSlider(checked=tabs.is_tab_visible(pid))
            slider.setToolTip(f"Show or hide {name} in the sidebar")
            slider.setAccessibleName(f"Toggle {name} visibility in sidebar")
            slider.toggled.connect(lambda chk, p=pid: self.window.on_pane_slider_toggled(p, chk))
            self.window.pane_sliders[pid] = slider
            row = QWidget()
            row.setProperty("configBoxBody", True)
            row.setLayout(settings_row(name, slider, actions=self._pane_icon_choices(pid, name, row)))
            grid.addWidget(row)
        if hasattr(self.window, "update_pane_sliders_state"):
            self.window.update_pane_sliders_state()

    def _pane_icon_choices(self, pid, name, row):
        """One button per icon the panel offers; none for a panel with a single icon."""
        entry = self.window.tabs.tabs[pid]
        group = QButtonGroup(row)
        buttons = {}
        for option in entry["icon_options"]:
            button = QToolButton()
            button.setObjectName("iconChoice")
            button.setCheckable(True)
            button.setFixedSize(30, 30)
            button.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
            button.setIcon(svg_icon(option.source, TAB_ICON_COLORS))
            button.setChecked(option.source == entry["icon"])
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(option.title)
            button.setAccessibleName(f"{name} icon: {option.title}")
            button.clicked.connect(
                lambda _checked, icon=option.name: self.window.settings_manager.set("sidebar", "icons", pid, icon)
            )
            group.addButton(button)
            buttons[option.name] = button
        self.pane_icon_buttons[pid] = buttons
        return tuple(buttons.values())

    def _sync_pane_icon(self, tab_id, icon):
        """A panel's icon changed (settings.toml, a preset): check its button to match."""
        button = self.pane_icon_buttons.get(tab_id, {}).get(icon)
        if button is not None:
            button.setChecked(True)

    def _refresh_pane_icons(self):
        for pid, buttons in getattr(self, "pane_icon_buttons", {}).items():
            entry = self.window.tabs.tabs.get(pid)
            for option in entry["icon_options"] if entry else ():
                buttons[option.name].setIcon(svg_icon(option.source, TAB_ICON_COLORS))

    def _sync_pane_switch(self, tab_id, visible):
        """A tab was shown or hidden elsewhere (layout restore, plugin, hotkey): move its switch to match."""
        slider = getattr(self.window, "pane_sliders", {}).get(tab_id)
        if slider is not None and slider.isChecked() != visible:
            slider.blockSignals(True)
            slider.setChecked(visible)
            slider.blockSignals(False)

    def _on_show_resolved_defaults_toggled(self, checked: bool):
        if hasattr(self.window, "settings_manager") and self.window.settings_manager:
            self.window.settings_manager.show_resolved_defaults = checked

    def _on_show_method_agent_defaults_toggled(self, checked: bool):
        if hasattr(self.window, "settings_manager") and self.window.settings_manager:
            self.window.settings_manager.show_method_agent_defaults = checked

    def _on_show_method_model_defaults_toggled(self, checked: bool):
        if hasattr(self.window, "settings_manager") and self.window.settings_manager:
            self.window.settings_manager.show_method_model_defaults = checked

    def _on_show_all_default_params_toggled(self, checked: bool):
        if hasattr(self.window, "settings_manager") and self.window.settings_manager:
            self.window.settings_manager.show_all_default_params = checked

    def _build_plugins_page(self) -> QWidget:
        page = settings_page()
        self.window.plugin_cards = QVBoxLayout()
        self.window.plugin_cards.setSpacing(page.layout().spacing())
        page.layout().addLayout(self.window.plugin_cards)
        self.window.refresh_plugins_ui()

        browse = QPushButton("Browse plugins on the Hub…")
        browse.setCursor(Qt.CursorShape.PointingHandCursor)
        browse.clicked.connect(lambda: self.window.open_plugin_hub())
        page.layout().addWidget(browse, 0, Qt.AlignmentFlag.AlignLeft)
        return page

    def _build_hotkeys_page(self) -> QWidget:
        page = settings_page()
        action = SettingsSection("Action key")
        self.action_key_edit = ActionKeyEdit(self.window.settings_manager.action_key)
        self.action_key_edit.bindingChanged.connect(
            lambda binding: self._on_action_key_recorded("action_key", "Action key", binding))
        action.add_setting("Leader key", self.action_key_edit,
                           help_text="Select the field and press a key or combination. Click away to cancel.")
        self.slider_term = ToggleSlider(checked=self.window.settings_manager.hotkeys_terminal_precedence)
        self.slider_term.toggled.connect(self._on_terminal_precedence_toggled)
        action.add_setting("Terminal takes precedence", self.slider_term,
                           help_text="Send the action key to the shell when the terminal has focus.")
        self.terminal_action_key_edit = ActionKeyEdit(self.window.settings_manager.terminal_action_key)
        record_terminal_key = partial(self._on_action_key_recorded, "terminal_action_key", "Terminal action key")
        self.terminal_action_key_edit.bindingChanged.connect(record_terminal_key)
        self.terminal_action_key_edit.setEnabled(self.window.settings_manager.hotkeys_terminal_precedence)
        self.slider_term.toggled.connect(self.terminal_action_key_edit.setEnabled)
        action.add_setting("Terminal action key", self.terminal_action_key_edit,
                           actions=(self._clear_button("Terminal action key", lambda: record_terminal_key("")),),
                           help_text="Press this in the terminal instead of the leader key. The shell never receives it.")
        page.layout().addWidget(action)

        panes = SettingsSection(
            "Pane shortcuts",
            "Select a shortcut and press its second key. Press the leader key to assign a double tap.",
        )
        sm = self.window.settings_manager
        self.slider_repeat_pane = ToggleSlider(checked=sm.hotkeys_repeat_returns_to_previous_pane)
        self.slider_repeat_pane.toggled.connect(
            lambda checked: sm.set("hotkeys", "repeat_returns_to_previous_pane", checked)
        )
        panes.add_setting(
            "Repeat shortcut to return to previous pane",
            self.slider_repeat_pane,
            help_text="Press the active pane’s shortcut again to return to the last pane you used.",
        )
        self.conflict_banner, self.conflict_banner_label = self._shortcut_banner(panes)
        bindings = sm.hotkey_bindings
        tracked = self._get_all_tracked_panes()
        tracked.extend({"id": binding, "title": title} for binding, title in ACTION_BINDINGS.items())
        for pane in tracked:
            pid, title = pane["id"], pane["title"]
            edit = HotkeyComboEdit(
                bindings.get(pid) or "",
                is_action_key=lambda event: self.window.hotkey_manager.is_action_key(event),
            )
            edit.comboChanged.connect(lambda combo, p=pid: self._on_pane_hotkey_changed(p, combo))
            self.pane_hotkey_edits[pid] = edit
            self.pane_conflict_labels[pid] = self._add_shortcut(
                panes, title, edit, edit.clear_binding,
                tooltip=f"{pid} · {pane['status']}" if "status" in pane else title,
            )
        panes.add_action("Restore default pane shortcuts", self._reset_pane_mappings_to_default)
        page.layout().addWidget(panes)

        menu = SettingsSection("Menu shortcuts", "Select a shortcut and press a key combination. Escape cancels recording.")
        self.menu_conflict_banner, self.menu_conflict_banner_label = self._shortcut_banner(menu)
        for aid, title, default in DEFAULT_MENU_SHORTCUTS:
            saved = self.window.settings_manager.get("shortcuts", aid, default=default)
            edit = MenuShortcutEdit(normalize_menu_shortcut(default if saved is None else saved))
            edit.setProperty("_action_id", aid)
            edit.setProperty("_default_sc", default)
            edit.keySequenceChanged.connect(lambda seq, a=aid: self._on_menu_shortcut_changed(a, seq))
            self.menu_shortcut_edits[aid] = edit
            self.menu_conflict_labels[aid] = self._add_shortcut(
                menu, title, edit, lambda _, e=edit: e.setKeySequence(""),
            )
        menu.add_action("Restore default menu shortcuts", self._reset_menu_shortcuts_to_default)
        page.layout().addWidget(menu)
        self._validate_hotkey_conflicts()
        return page

    @staticmethod
    def _shortcut_banner(section):
        banner = QFrame()
        layout = QVBoxLayout(banner)
        layout.setContentsMargins(0, 0, 0, 0)
        message = label("", "configError", wrap=True)
        layout.addWidget(message)
        banner.hide()
        section.add_widget(banner)
        return banner, message

    @staticmethod
    def _clear_button(title, clear):
        button = QToolButton()
        button.setText("×")
        button.setToolTip(f"Clear shortcut for {title}")
        button.setAccessibleName(button.toolTip())
        button.clicked.connect(clear)
        return button

    @staticmethod
    def _add_shortcut(section, title, editor, clear, *, tooltip=""):
        button = SettingsView._clear_button(title, clear)
        editor.setToolTip("Select to record a shortcut. Backspace clears it.")
        section.add_setting(title, editor, actions=(button,), tooltip=tooltip)
        warning = label("", "configError", wrap=True)
        warning.hide()
        section.add_widget(warning)
        return warning

    def _get_pane_title(self, pane_id: str) -> str:
        """Resolve a human-readable title for a pane ID."""
        if pane_id in ACTION_BINDINGS:
            return ACTION_BINDINGS[pane_id]
        for pid, title in AVAILABLE_PANES:
            if pid == pane_id:
                return title
        if hasattr(self.window, "tabs") and hasattr(self.window.tabs, "tabs") and pane_id in self.window.tabs.tabs:
            t = self.window.tabs.tabs[pane_id].get("text")
            if t:
                return t
        if hasattr(self.window, "plugin_manager") and hasattr(self.window.plugin_manager, "plugins"):
            for p in self.window.plugin_manager.plugins.values():
                if getattr(p, "id", None) == pane_id or getattr(p, "panel_id", None) == pane_id:
                    return getattr(p, "name", pane_id.replace("_", " ").title())
        return pane_id.replace("_", " ").title()

    def _get_all_tracked_panes(self) -> List[dict]:
        """Aggregate all panels across built-ins, open tabs, sidebar config, plugins, and saved bindings."""
        sm = self.window.settings_manager if hasattr(self.window, "settings_manager") else None
        tracked = []
        seen = set()

        present_tabs = getattr(getattr(self.window, "tabs", None), "tabs", {})

        # 1. Canonical built-in panels. Optional plugin panes appear below only
        # while their plugin has actually contributed a tab.
        for pid, title in AVAILABLE_PANES:
            if pid == "none" or pid in seen or (pid not in present_tabs and pid != "settings"):
                continue
            seen.add(pid)
            tracked.append({
                "id": pid,
                "title": title,
                "is_builtin": True,
            })

        # 2. Open / dynamic tabs
        if hasattr(self.window, "tabs"):
            tab_order = getattr(self.window.tabs, "tab_order", [])
            for pid in tab_order:
                if pid not in seen and pid != "none":
                    seen.add(pid)
                    tracked.append({
                        "id": pid,
                        "title": self._get_pane_title(pid),
                        "is_builtin": False,
                    })

        # 3. Sidebar order panels from settings
        if sm:
            sidebar_order = sm.get("sidebar", "order", default=[])
            if isinstance(sidebar_order, list):
                for pid in sidebar_order:
                    if pid not in seen and pid != "none" and pid in present_tabs:
                        seen.add(pid)
                        tracked.append({
                            "id": pid,
                            "title": self._get_pane_title(pid),
                            "is_builtin": False,
                        })

        # 4. Plugins (active and inactive)
        if hasattr(self.window, "plugin_manager") and hasattr(self.window.plugin_manager, "plugins"):
            for plugin_id, plugin in self.window.plugin_manager.plugins.items():
                pid = getattr(plugin, "panel_id", None) or plugin_id
                if pid not in seen and pid != "none":
                    seen.add(pid)
                    tracked.append({
                        "id": pid,
                        "title": getattr(plugin, "name", pid.replace("_", " ").title()),
                        "is_builtin": False,
                    })

        # 5. Any previously bound pane IDs from settings.toml
        if sm:
            saved_bindings = sm.get("hotkeys", "bindings", default={})
            if isinstance(saved_bindings, dict):
                for pid in saved_bindings.keys():
                    if pid not in seen and pid != "none" and (pid == "settings" or pid in present_tabs):
                        seen.add(pid)
                        tracked.append({
                            "id": pid,
                            "title": self._get_pane_title(pid),
                            "is_builtin": False,
                        })

        # Decorate each pane with current status (Active, Hidden, Inactive Plugin, etc.)
        for pane in tracked:
            pid = pane["id"]
            if pid == "settings":
                pane["status"] = "Global Panel"
            elif hasattr(self.window, "tabs") and hasattr(self.window.tabs, "has_tab") and self.window.tabs.has_tab(pid):
                pane["status"] = "Active"
            elif sm:
                sidebar_visible = sm.get("sidebar", "visible", default=[])
                enabled_plugins = sm.get("plugins", "enabled", default=[])
                if isinstance(sidebar_visible, list) and pid not in sidebar_visible and pid in sm.get("sidebar", "order", default=[]):
                    pane["status"] = "Hidden in sidebar"
                elif isinstance(enabled_plugins, list) and pid not in enabled_plugins and hasattr(self.window, "plugin_manager"):
                    pane["status"] = "Inactive plugin"
                else:
                    pane["status"] = "Active"
            else:
                pane["status"] = "Active"

        return tracked

    def _get_menu_action_title(self, action_id: str) -> str:
        """Resolve a human-readable title for a menu action ID."""
        for aid, title, _ in DEFAULT_MENU_SHORTCUTS:
            if aid == action_id:
                return title
        return action_id.replace("_", " ").title()

    def _validate_hotkey_conflicts(self) -> bool:
        """Scan all pane hotkey assignments and application menu shortcuts for duplicates/conflicts,
        updating warning banners, per-row alerts, and highlighting conflicting fields.

        Returns True if any conflicts are detected, False otherwise.
        """
        # combo_key -> list of (category, identifier, title)
        combo_map: Dict[str, List[tuple[str, str, str]]] = {}
        combo_display: Dict[str, str] = {}

        # 1. Pane hotkeys. With a modifier action key (ctrl+b), "Action + R" also
        # answers to that modifier held with R, which a menu shortcut can claim first.
        sm = getattr(self.window, "settings_manager", None)
        _, action_modifier = parse_action_key(sm.action_key) if sm and getattr(sm, "action_key", None) else (None, None)
        pane_keys: Dict[str, List[str]] = {}
        for pid, edit in self.pane_hotkey_edits.items():
            raw_text = edit.text().strip()
            combo = normalize_hotkey_combo(raw_text)
            if combo:
                title = self._get_pane_title(pid)
                keys = [(combo.upper(), combo)]
                chord = _action_chord(combo, action_modifier)
                if chord:
                    chord_display = QKeySequence(chord).toString(QKeySequence.SequenceFormat.NativeText)
                    keys.append((chord.upper(), chord_display))
                pane_keys[pid] = [key for key, _ in keys]
                for key, display in keys:
                    if key not in combo_display:
                        combo_display[key] = display
                    combo_map.setdefault(key, []).append(("pane", pid, title))

        if sm:
            for name, setting, title in ((sm.action_key, "action_key", "Action key"),
                                         (sm.terminal_action_key, "terminal_action_key", "Terminal action key")):
                sequence = action_key_sequence(name)
                key = sequence.toString(QKeySequence.SequenceFormat.PortableText).upper()
                if key:
                    display = sequence.toString(QKeySequence.SequenceFormat.NativeText)
                    combo_display.setdefault(key, display)
                    combo_map.setdefault(key, []).append(("action_key", setting, title))

        # 3. Application menu shortcuts
        for aid, edit in self.menu_shortcut_edits.items():
            seq = edit.keySequence()
            sc_str = seq.toString(QKeySequence.SequenceFormat.PortableText).strip()
            norm = normalize_menu_shortcut(sc_str)
            if norm:
                title = self._get_menu_action_title(aid)
                key = norm.upper()
                if key not in combo_display:
                    combo_display[key] = seq.toString(QKeySequence.SequenceFormat.NativeText)
                combo_map.setdefault(key, []).append(("menu", aid, title))

        conflicts = {c: items for c, items in combo_map.items() if len(items) > 1}
        has_conflicts = len(conflicts) > 0

        for banner, message, menu_only in (
            (self.conflict_banner, self.conflict_banner_label, False),
            (self.menu_conflict_banner, self.menu_conflict_banner_label, True),
        ):
            if banner is None:
                continue
            shortcuts = [combo_display[key] for key, items in sorted(conflicts.items())
                         if not menu_only or any(category == "menu" for category, _, _ in items)]
            message.setText("Conflicting shortcuts: " + ", ".join(shortcuts))
            banner.setVisible(bool(shortcuts))

        # Update Pane hotkey per-row styling and warnings
        conflicting_pids = {target_id for items in conflicts.values() for cat, target_id, _ in items if cat == "pane"}
        for pid, edit in self.pane_hotkey_edits.items():
            warn_lbl = self.pane_conflict_labels.get(pid)
            if pid in conflicting_pids:
                other_titles = [t for key in pane_keys.get(pid, [])
                                for cat, target_id, t in combo_map.get(key, []) if target_id != pid]
                other_str = ", ".join(dict.fromkeys(other_titles))

                _set_shortcut_state(edit, "conflict")
                if warn_lbl:
                    warn_lbl.setText(f"Conflict: also assigned to {other_str}")
                    warn_lbl.setVisible(True)
            else:
                _set_shortcut_state(edit, "")
                if warn_lbl:
                    warn_lbl.setText("")
                    warn_lbl.setVisible(False)

        # Update Menu shortcut per-row styling and warnings
        conflicting_aids = {target_id for items in conflicts.values() for cat, target_id, _ in items if cat == "menu"}
        for aid, edit in self.menu_shortcut_edits.items():
            warn_lbl = self.menu_conflict_labels.get(aid)
            if aid in conflicting_aids:
                seq = edit.keySequence()
                sc_str = seq.toString(QKeySequence.SequenceFormat.PortableText).strip()
                norm = normalize_menu_shortcut(sc_str).upper()
                other_titles = [t for cat, target_id, t in combo_map.get(norm, []) if target_id != aid]
                other_str = ", ".join(other_titles)
                edit.set_conflict_style(True)
                if warn_lbl:
                    warn_lbl.setText(f"Conflict: also assigned to {other_str}")
                    warn_lbl.setVisible(True)
            else:
                edit.set_conflict_style(False)
                if warn_lbl:
                    warn_lbl.setText("")
                    warn_lbl.setVisible(False)

        return has_conflicts

    def _on_action_key_recorded(self, setting: str, title: str, binding: str):
        self.window.settings_manager.set("hotkeys", setting, binding)
        label = action_key_sequence(binding).toString(QKeySequence.SequenceFormat.NativeText)
        self.window.statusBar().showMessage(f"{title} set to {label}" if label else f"{title} cleared", 3000)

    def _on_terminal_precedence_toggled(self, checked: bool):
        if hasattr(self.window, "settings_manager"):
            self.window.settings_manager.set("hotkeys", "terminal_precedence", checked)

    def _on_pane_hotkey_changed(self, pane_id: str, combo_str: str):
        normalized = normalize_hotkey_combo(combo_str)
        sm = getattr(self.window, "settings_manager", None)
        if sm:
            bindings = dict(sm.hotkey_bindings)
            if normalized or pane_id in ACTION_BINDINGS:
                bindings[pane_id] = normalized
            elif pane_id in bindings:
                del bindings[pane_id]
            sm.set("hotkeys", "bindings", bindings)

        if hasattr(self.window, "statusBar") and self.window.statusBar():
            title = self._get_pane_title(pane_id)
            if normalized:
                self.window.statusBar().showMessage(f"Shortcut for {title} set to {normalized}", 3000)
            else:
                self.window.statusBar().showMessage(f"Shortcut for {title} cleared", 3000)

    def _reset_pane_mappings_to_default(self):
        sm = getattr(self.window, "settings_manager", None)
        default_bindings = default_hotkey_bindings()
        if sm:
            sm.set("hotkeys", "bindings", default_bindings)

        for pid, edit in self.pane_hotkey_edits.items():
            expected = default_bindings.get(pid, "")
            edit.set_canonical_combo(expected)

        self._validate_hotkey_conflicts()

        if hasattr(self.window, "statusBar") and self.window.statusBar():
            self.window.statusBar().showMessage("Restored default pane navigation shortcuts.", 3000)

    def _on_menu_shortcut_changed(self, action_id: str, sequence: QKeySequence):
        seq_str = sequence.toString(QKeySequence.SequenceFormat.PortableText)
        if hasattr(self.window, "settings_manager"):
            self.window.settings_manager.set("shortcuts", action_id, seq_str)
        if hasattr(self.window, "menu_actions") and action_id in self.window.menu_actions:
            action = self.window.menu_actions[action_id]
            norm = normalize_menu_shortcut(seq_str)
            if norm:
                seq = QKeySequence(norm)
                if action_id == "zoom_in":
                    shortcuts = [seq]
                    if norm.endswith("+"):
                        shortcuts.append(QKeySequence(norm[:-1] + "="))
                    elif norm.endswith("="):
                        shortcuts.append(QKeySequence(norm[:-1] + "+"))
                    action.setShortcuts(shortcuts)
                else:
                    action.setShortcut(seq)
            else:
                action.setShortcut(QKeySequence())

        # Validate conflicts across all inputs
        has_conflicts = self._validate_hotkey_conflicts()

        if hasattr(self.window, "statusBar") and self.window.statusBar():
            title = self._get_menu_action_title(action_id)
            warn_lbl = self.menu_conflict_labels.get(action_id)
            if has_conflicts and warn_lbl and warn_lbl.isVisible():
                self.window.statusBar().showMessage(f"Warning for {title}: {warn_lbl.text()}", 4000)
            elif seq_str:
                display = sequence.toString(QKeySequence.SequenceFormat.NativeText)
                self.window.statusBar().showMessage(f"Shortcut for {title} set to {display}", 3000)
            else:
                self.window.statusBar().showMessage(f"Shortcut for {title} cleared", 3000)

    def _reset_menu_shortcuts_to_default(self):
        for aid, _, default_sc in DEFAULT_MENU_SHORTCUTS:
            norm = normalize_menu_shortcut(default_sc)
            seq = QKeySequence(norm)
            if aid in self.menu_shortcut_edits:
                self.menu_shortcut_edits[aid].blockSignals(True)
                self.menu_shortcut_edits[aid].setKeySequence(seq)
                self.menu_shortcut_edits[aid].blockSignals(False)
            if hasattr(self.window, "settings_manager"):
                self.window.settings_manager.set("shortcuts", aid, default_sc)
            if hasattr(self.window, "menu_actions") and aid in self.window.menu_actions:
                action = self.window.menu_actions[aid]
                if aid == "zoom_in":
                    shortcuts = [seq]
                    if norm.endswith("+"):
                        shortcuts.append(QKeySequence(norm[:-1] + "="))
                    elif norm.endswith("="):
                        shortcuts.append(QKeySequence(norm[:-1] + "+"))
                    action.setShortcuts(shortcuts)
                else:
                    action.setShortcut(seq)
        self._validate_hotkey_conflicts()
        if hasattr(self.window, "statusBar") and self.window.statusBar():
            self.window.statusBar().showMessage("Restored default application menu shortcuts.", 3000)

    def _build_typography_section(self):
        section = SettingsSection("Typography")
        settings = self.window.settings_manager
        themes = section.add_subsection("Typography theme")
        self.typography_gallery = TypographyGallery(settings.typography)
        self.typography_gallery.theme_selected.connect(
            lambda key: settings.set("appearance", "typography_theme", key)
        )
        themes.add_widget(self.typography_gallery)

        custom = section.add_subsection("Customize theme")
        self.typography_role = QComboBox()
        self.typography_role.setAccessibleName("Text style")
        for key, role in TYPOGRAPHY_ROLES.items():
            self.typography_role.addItem(role.label, key)
        custom.add_setting("Text style", self.typography_role)

        self.typography_font = QComboBox()
        self.typography_font.setAccessibleName("Font family")
        self.typography_font.addItem("Default", "")
        for family in typography_families():
            self.typography_font.addItem(family, family)
        self.typography_font.activated.connect(
            lambda index: settings.set(
                "appearance", "typography", self._typography_theme(), self.typography_role.currentData(),
                "family", self.typography_font.itemData(index),
            )
        )
        custom.add_setting("Font family", self.typography_font)

        self.typography_size = QSpinBox()
        self.typography_size.setAccessibleName("Font size")
        self.typography_size.setRange(*TYPOGRAPHY_SIZE_RANGE)
        self.typography_size.setSuffix(" px")
        self.typography_size.setKeyboardTracking(False)
        self.typography_size.valueChanged.connect(
            lambda size: settings.set(
                "appearance", "typography", self._typography_theme(), self.typography_role.currentData(), "size", size,
            )
        )
        custom.add_setting("Font size", self.typography_size, tooltip="Font size at 100% display scale")
        custom.add_action("Reset theme", self._reset_typography_theme,
                          "Restore every text style of this typography theme")
        self.typography_role.currentIndexChanged.connect(self._sync_typography_controls)
        self._sync_typography_controls()
        section.add_widget(settings_rule())
        current_pct = int(round(getattr(self.window, "zoom_factor", 1.0) * 100))
        zoom_control = QWidget()
        zoom_control.setObjectName("displayScale")
        zoom_row = QHBoxLayout(zoom_control)
        zoom_row.setContentsMargins(0, 0, 0, 0)
        zoom_row.setSpacing(10)

        btn_zoom_out = QPushButton("−")
        btn_zoom_out.setToolTip("Zoom out (decrease text size)")
        btn_zoom_out.setAccessibleName("Zoom out")
        btn_zoom_out.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_zoom_out.clicked.connect(self.window.zoom_out)
        zoom_row.addWidget(btn_zoom_out)

        self.window.zoom_percent_label = label(f"{current_pct}%", "badge")
        self.window.zoom_percent_label.setAccessibleName("Display scale")
        self.window.zoom_percent_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        zoom_row.addWidget(self.window.zoom_percent_label)

        btn_zoom_in = QPushButton("+")
        btn_zoom_in.setToolTip("Zoom in (increase text size)")
        btn_zoom_in.setAccessibleName("Zoom in")
        btn_zoom_in.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_zoom_in.clicked.connect(self.window.zoom_in)
        zoom_row.addWidget(btn_zoom_in)
        zoom_row.addStretch(1)

        section.add_setting("Display scale", zoom_control, expand=True)
        return section

    def _typography_theme(self):
        key = self.window.settings_manager.typography_theme
        return key if key in TYPOGRAPHY_THEMES else DEFAULT_TYPOGRAPHY_THEME

    def _sync_typography_controls(self):
        settings = self.window.settings_manager
        theme, key = self._typography_theme(), self.typography_role.currentData()
        chosen = typography_overrides(theme, settings.typography)[key]
        size = resolve_typography(theme, settings.typography)[key]["size"] or TYPOGRAPHY_ROLES[key].size
        self.typography_gallery.sync(theme, settings.typography)
        with QSignalBlocker(self.typography_size):
            default = default_typography_family(key, theme, settings.typography)
            self.typography_font.setItemText(0, f"{default} (default)")
            self.typography_font.setCurrentIndex(self.typography_font.findData(chosen["family"]))
            self.typography_size.setValue(size)

    def _reset_typography_theme(self):
        self.window.settings_manager.set("appearance", "typography", self._typography_theme(), {})

    def sync_from_settings(self):
        """Keep UI in sync with settings_manager without triggering feedback loops."""
        sm = getattr(self.window, "settings_manager", None)
        if not sm:
            return

        if hasattr(self, "terminal_shell_sidebar_slider"):
            with QSignalBlocker(self.terminal_shell_sidebar_slider):
                self.terminal_shell_sidebar_slider.setChecked(sm.terminal_show_shell_sidebar)
        if hasattr(self, "terminal_startup_command_edit"):
            edit = self.terminal_startup_command_edit
            if not edit.isModified() and edit.text() != sm.terminal_startup_command:
                edit.setText(sm.terminal_startup_command)

        # 1. Terminal precedence
        if hasattr(self, "slider_term") and self.slider_term:
            self.slider_term.blockSignals(True)
            self.slider_term.setChecked(sm.hotkeys_terminal_precedence)
            self.slider_term.blockSignals(False)

        if hasattr(self, "slider_repeat_pane"):
            with QSignalBlocker(self.slider_repeat_pane):
                self.slider_repeat_pane.setChecked(sm.hotkeys_repeat_returns_to_previous_pane)

        if self.action_key_edit is not None:
            self.action_key_edit.set_binding(sm.action_key)
            self.terminal_action_key_edit.set_binding(sm.terminal_action_key)
            self.terminal_action_key_edit.setEnabled(sm.hotkeys_terminal_precedence)

        # 3. Pane navigation hotkey edits
        if hasattr(self, "pane_hotkey_edits") and self.pane_hotkey_edits:
            bindings = sm.hotkey_bindings
            for pid, edit in self.pane_hotkey_edits.items():
                expected = bindings.get(pid, "")
                if edit.get_canonical_combo() != expected:
                    edit.set_canonical_combo(expected)

        # 4. Menu shortcut edits
        if hasattr(self, "menu_shortcut_edits") and self.menu_shortcut_edits:
            for aid, edit in self.menu_shortcut_edits.items():
                default_sc = edit.property("_default_sc") or ""
                sc = sm.get("shortcuts", aid, default=default_sc)
                if sc is None:
                    sc = default_sc
                norm = normalize_menu_shortcut(sc)
                seq = QKeySequence(norm)
                if edit.keySequence() != seq:
                    edit.blockSignals(True)
                    edit.setKeySequence(seq)
                    edit.blockSignals(False)

        self._validate_hotkey_conflicts()

        # 5. Zoom controls sync
        zoom_val = getattr(self.window, "zoom_factor", sm.zoom)
        zoom_pct = int(round(zoom_val * 100))
        if hasattr(self.window, "zoom_percent_label") and self.window.zoom_percent_label:
            self.window.zoom_percent_label.setText(f"{zoom_pct}%")

        if hasattr(self, "typography_gallery"):
            self._sync_typography_controls()

        # Settings sidebar icon
        if hasattr(self.window, "settings_button_logo_toggle") and self.window.settings_button_logo_toggle:
            self.window.settings_button_logo_toggle.blockSignals(True)
            self.window.settings_button_logo_toggle.setChecked(sm.settings_button_logo)
            self.window.settings_button_logo_toggle.blockSignals(False)

        if hasattr(self, "reload_button_toggle"):
            self.reload_button_toggle.blockSignals(True)
            self.reload_button_toggle.setChecked(sm.show_reload_button)
            self.reload_button_toggle.blockSignals(False)

        # 7. Experiment panel resolved defaults toggle
        if hasattr(self, "defaults_toggle") and self.defaults_toggle:
            is_def = bool(sm.get("appearance", "show_resolved_defaults", default=False))
            self.defaults_toggle.blockSignals(True)
            self.defaults_toggle.setChecked(is_def)
            self.defaults_toggle.blockSignals(False)

        if hasattr(self, "method_agent_defaults_toggle") and self.method_agent_defaults_toggle:
            is_ag = bool(sm.get("appearance", "show_method_agent_defaults", default=False))
            self.method_agent_defaults_toggle.blockSignals(True)
            self.method_agent_defaults_toggle.setChecked(is_ag)
            self.method_agent_defaults_toggle.blockSignals(False)

        if hasattr(self, "method_model_defaults_toggle") and self.method_model_defaults_toggle:
            is_mo = bool(sm.get("appearance", "show_method_model_defaults", default=False))
            self.method_model_defaults_toggle.blockSignals(True)
            self.method_model_defaults_toggle.setChecked(is_mo)
            self.method_model_defaults_toggle.blockSignals(False)

        if hasattr(self, "all_defaults_toggle") and self.all_defaults_toggle:
            is_all = bool(sm.get("appearance", "show_all_default_params", default=False))
            self.all_defaults_toggle.blockSignals(True)
            self.all_defaults_toggle.setChecked(is_all)
            self.all_defaults_toggle.blockSignals(False)



    def _build_terminal_page(self) -> QWidget:
        """Appearance and shell preferences for the Terminal pane."""
        from .terminal.pty_session import available_shells, get_default_shell

        sm = self.window.settings_manager
        page = settings_page()
        layout = page.layout()
        appearance = SettingsSection("Shell list")
        self.terminal_shell_sidebar_slider = ToggleSlider(checked=sm.terminal_show_shell_sidebar)
        self.terminal_shell_sidebar_slider.setAccessibleName("Show shell sidebar")
        self.terminal_shell_sidebar_slider.setToolTip("Show the shell list and New shell button beside the terminal")
        self.terminal_shell_sidebar_slider.toggled.connect(lambda on: sm.set("terminal", "show_frame", on))
        appearance.add_setting("Show shell sidebar", self.terminal_shell_sidebar_slider)
        layout.addWidget(appearance)

        shell = SettingsSection("Shell sessions", "Changes apply to the next shell you open. Restart the current terminal to apply them now.")
        self.terminal_shell_combo = QComboBox()
        default = get_default_shell()
        self.terminal_shell_combo.addItem(f"Auto-detect ({Path(default[0]).stem})", "")
        self.terminal_shell_combo.setItemData(0, " ".join(default), Qt.ItemDataRole.ToolTipRole)
        for name, command in available_shells():
            self.terminal_shell_combo.addItem(name, command)
            self.terminal_shell_combo.setItemData(self.terminal_shell_combo.count() - 1, command,
                                                  Qt.ItemDataRole.ToolTipRole)
        self.terminal_shell_combo.addItem("Custom command…", None)
        shell.add_setting("Shell", self.terminal_shell_combo)

        self.terminal_shell_edit = QLineEdit()
        self.terminal_shell_edit.setPlaceholderText('e.g. "C:/tools/nu.exe" or /bin/zsh -l')
        shell.add_setting("Command", self.terminal_shell_edit, expand=True)

        self.terminal_shell_status = label("", "muted")
        self.terminal_shell_status.setWordWrap(True)
        shell.add_widget(self.terminal_shell_status)

        self.terminal_startup_command_edit = QLineEdit(sm.terminal_startup_command)
        self.terminal_startup_command_edit.setPlaceholderText("Optional")
        self.terminal_startup_command_edit.editingFinished.connect(self._save_terminal_startup_command)
        shell.add_setting("Startup command", self.terminal_startup_command_edit, expand=True,
                          help_text="Run once in each new or restarted interactive shell.")

        # Start folder
        self.terminal_cwd_edit = QLineEdit(sm.terminal_cwd)
        self.terminal_cwd_edit.setPlaceholderText("Workspace folder")
        browse = QPushButton("Browse…")
        browse.setCursor(Qt.CursorShape.PointingHandCursor)
        browse.clicked.connect(self._browse_terminal_cwd)
        shell.add_setting("Start folder", self.terminal_cwd_edit, expand=True, actions=(browse,))

        self.terminal_venv_slider = ToggleSlider(checked=sm.terminal_activate_venv)
        self.terminal_venv_slider.setAccessibleName("Toggle project venv in the terminal")
        self.terminal_venv_slider.toggled.connect(lambda on: sm.set("terminal", "activate_venv", bool(on)))
        shell.add_setting("Use project environment", self.terminal_venv_slider,
                          help_text="Put the project venv first on PATH for commands run in this shell.")
        shell.add_action("Restart terminal", self._restart_terminal, "Close the current shell and reopen it with these settings")
        layout.addWidget(shell)
        from .extension_settings import ExtensionSettings
        layout.addWidget(ExtensionSettings("settings.site", self, workspace=self.window.workspace_paths))
        layout.addStretch()

        self._load_terminal_shell(sm.terminal_shell)
        self.terminal_shell_combo.currentIndexChanged.connect(self._on_terminal_shell_picked)
        self.terminal_shell_edit.editingFinished.connect(self._on_terminal_command_edited)
        self.terminal_cwd_edit.editingFinished.connect(
            lambda: sm.set("terminal", "cwd", self.terminal_cwd_edit.text().strip()))
        return page

    def _load_terminal_shell(self, shell: str):
        """Show the saved shell: a matching preset, auto-detect, or Custom with its command line."""
        index = self.terminal_shell_combo.findData(shell) if shell else 0
        custom = index < 0
        if custom:
            index = self.terminal_shell_combo.count() - 1
        self.terminal_shell_combo.blockSignals(True)
        self.terminal_shell_combo.setCurrentIndex(index)
        self.terminal_shell_combo.blockSignals(False)
        self.terminal_shell_edit.setText(shell)
        self.terminal_shell_edit.setEnabled(custom)
        self._update_terminal_shell_status(shell)

    def _update_terminal_shell_status(self, shell: str):
        from .terminal.pty_session import parse_shell_command

        if shell and parse_shell_command(shell) is None:
            self.terminal_shell_status.setText("That program was not found, so the default shell will be used.")
            self.terminal_shell_status.setObjectName("configError")
        else:
            self.terminal_shell_status.setText("")
            self.terminal_shell_status.setObjectName("muted")
        self.terminal_shell_status.style().polish(self.terminal_shell_status)
        self.terminal_shell_status.setVisible(bool(self.terminal_shell_status.text()))

    def _on_terminal_shell_picked(self, index: int):
        command = self.terminal_shell_combo.itemData(index)
        if command is None:  # Custom: edit the command line; it is saved when editing finishes
            self.terminal_shell_edit.setEnabled(True)
            self.terminal_shell_edit.setFocus()
            return
        self.terminal_shell_edit.setText(command)
        self.terminal_shell_edit.setEnabled(False)
        self._update_terminal_shell_status(command)
        self.window.settings_manager.set("terminal", "shell", command)

    def _on_terminal_command_edited(self):
        command = self.terminal_shell_edit.text().strip()
        self._update_terminal_shell_status(command)
        self.window.settings_manager.set("terminal", "shell", command)

    def _save_terminal_startup_command(self):
        edit = self.terminal_startup_command_edit
        command = edit.text().strip()
        self.window.settings_manager.set("terminal", "startup_command", command)
        edit.setText(command)
        edit.setModified(False)

    def _browse_terminal_cwd(self):
        _, start, _ = self.window.terminal_config()
        folder = QFileDialog.getExistingDirectory(self, "Terminal start folder", start)
        if folder:
            self.terminal_cwd_edit.setText(folder)
            self.window.settings_manager.set("terminal", "cwd", folder)

    def _restart_terminal(self):
        panel = getattr(self.window, "terminal_panel", None)
        if panel is None:
            return
        command, cwd, env = self.window.terminal_config()
        panel.configure(command=command, cwd=cwd, env=env,
                        startup_command=self.window.settings_manager.terminal_startup_command)
        panel.terminal.restart_session()  # the active shell; other open shells pick it up on restart
        self.window.statusBar().showMessage("Terminal restarted with the new settings.", 4000)

    def _build_backend_page(self) -> QWidget:
        page = settings_page()
        layout = page.layout()
        environment = SettingsSection("Python environment")
        for caption, value in (("Interpreter", sys.executable), ("Project folder", str(PROJECT_ROOT))):
            field = QLineEdit(value)
            field.setReadOnly(True)
            environment.add_setting(caption, field, expand=True)
        environment.add_action("Check pipeline", self.window.test_backend_connection,
                               "Compose the base experiment to check the training environment")
        self.window.settings_backend_status = label("", "muted", wrap=True)
        environment.add_widget(self.window.settings_backend_status)
        layout.addWidget(environment)
        layout.addWidget(self._build_resource_budget_card())
        layout.addWidget(self._build_job_logs_card())
        layout.addWidget(self._build_run_notifications_card())
        return page

    def _build_job_logs_card(self):
        from src.app.services.job_logs import log_days
        settings = self.window.settings_manager
        card = SettingsSection("Job logs", "Run records and results are always kept. When a job starts, the output logs "
                                           "of jobs that finished longer ago than this move to the system Trash.")
        self.job_log_days = control = QSpinBox()
        control.setObjectName("training_job_log_days")
        control.setRange(0, 3650)
        control.setSuffix(" days")
        control.setSpecialValueText("Forever")
        control.setValue(log_days(settings.settings_path))
        control.valueChanged.connect(lambda value: settings.set("training", "job_log_days", value))
        card.add_setting("Keep job logs for", control, compact=True)
        return card

    def _build_resource_budget_card(self):
        from src.app.services.resource_budget import ResourceBudget, host_capacity, learned_usage, GIB
        card = SettingsSection("Local resource limits",
                               "Theta starts new workers as CPU and memory become available.")
        layout = card.layout
        settings = self.window.settings_manager
        self.resource_controls = {}
        for key, title, default, minimum, maximum, suffix in (
            ('cpu_percent', 'CPU budget', 75, 1, 100, '%'),
            ('memory_percent', 'Memory budget', 75, 10, 95, '%'),
            ('max_parallel', 'Maximum training workers', 0, 0, 100000, ''),
            ('threads_per_job', 'CPU threads per worker', 2, 1, 1024, ''),
        ):
            control = QSpinBox()
            control.setRange(minimum, maximum)
            control.setSuffix(suffix)
            if key == 'max_parallel':
                control.setSpecialValueText('Automatic')
                control.setToolTip('Shared limit across local experiments, training seeds and trials. '
                                   '1 runs one worker at a time; 0 uses available resource budgets.')
            try:
                value = float(settings.get('training', key, default=default))
                control.setValue(int(value))
            except (TypeError, ValueError, OverflowError):
                control.setValue(default)
            control.setObjectName('training_' + key)
            card.add_setting(title, control, compact=True)
            self.resource_controls[key] = control
            control.valueChanged.connect(lambda value, k=key: settings.set('training', k, value))
        self.resource_budget_summary = label('', 'muted')
        self.resource_budget_summary.setWordWrap(True)
        layout.addWidget(self.resource_budget_summary)
        def refresh():
            for key, control in self.resource_controls.items():
                try:
                    value = float(settings.get('training', key, default=control.value()))
                    value = int(value)
                    control.blockSignals(True)
                    control.setValue(value)
                except (TypeError, ValueError, OverflowError):
                    pass
                finally:
                    control.blockSignals(False)
            values = {k: c.value() for k, c in self.resource_controls.items()}
            budget = ResourceBudget.from_settings(values)
            try:
                cores, total, available = host_capacity()
            except Exception:
                self.resource_budget_summary.setText('System measurements are unavailable. New jobs will wait.')
                return
            profiles, typical_memory, typical_cpu = 0, .75 * GIB, 1.
            active, used_memory, used_cpu = 0, 0, 0
            jobs = getattr(self.window, 'jobs', None)
            if jobs is not None:
                try:
                    usage = learned_usage(jobs.jobs_dir / 'resource_usage.db')
                    profiles, typical_memory, typical_cpu = usage['profiles'], usage['memory'], usage['cpu']
                    active, used_memory, used_cpu = usage['active'], usage['used_memory'], usage['used_cpu']
                except Exception:
                    pass  # the first run has no profile database yet
            room = max(0, total * budget.memory_percent / 100 - used_memory)
            typical_cpu = max(typical_cpu, budget.threads(cores))
            slots = max(0, min(int((budget.cpu_slots(cores) - used_cpu) / typical_cpu), int(room // typical_memory)))
            if budget.max_parallel:
                slots = min(slots, max(0, budget.max_parallel - active))
            source = f'Learned estimate ({profiles} workload profiles)' if profiles else 'Initial estimate'
            self.resource_budget_summary.setText(
                f'{source}: room for approximately {slots} more typical CPU tasks · '
                f'{total * budget.memory_percent / 100 / GIB:.1f} GiB Theta RAM target. '
                f'{active} active workers · '
                f'{"worker limit " + str(budget.max_parallel) if budget.max_parallel else "automatic worker limit"}. '
                'Per-experiment and trial limits also apply. Resource budgets can reduce concurrency further.')
        for control in self.resource_controls.values():
            control.valueChanged.connect(refresh)
        from PyQt6.QtCore import QTimer
        self._refresh_resource_budget = refresh
        self.resource_budget_timer = QTimer(card)
        self.resource_budget_timer.timeout.connect(lambda: self.isVisible() and self.active_tab_id == "backend" and refresh())
        self.resource_budget_timer.start(2000)
        refresh()
        for title, running in (("Pause new starts", False), ("Resume waiting jobs", True)):
            card.add_action(title, lambda _checked=False, start=running: self.window.set_queue_running(start))
        note = label("Targets apply to local Theta workers, including evaluation. Usage may exceed a target "
                     "by five percentage points before new starts pause. Running jobs continue.", "muted", wrap=True)
        layout.addWidget(note)
        return card

    def _build_run_notifications_card(self) -> QFrame:
        """Build controls for the completion toast and its chime."""
        card = SettingsSection("Run notifications")
        settings = self.window.settings_manager
        self.notification_toggles = {}
        for key, title in (("toast", "Show completion toast"), ("sound", "Play a chime")):
            toggle = ToggleSlider(checked=bool(settings.get("notifications", key, default=True)))
            toggle.toggled.connect(lambda checked, setting=key: settings.set("notifications", setting, checked))
            card.add_setting(title, toggle)
            self.notification_toggles[key] = toggle

        card.add_action("Try notification", self._try_run_notification)
        return card

    def _try_run_notification(self):
        """Preview the selected run-completion notification settings."""
        from uuid import uuid4

        from .run_notifier import describe

        notifier = self.window.run_notifier
        run = {"id": f"settings-preview-{uuid4().hex}", "simulated": True,
               "config": {"name": "example_run"}, "metrics": []}
        if self.window.settings_manager.get("notifications", "toast", default=True):
            notifier.show(describe("completed", "example_run"), run)
        if self.window.settings_manager.get("notifications", "sound", default=True):
            notifier.play("completed")

    def _build_editor_page(self) -> QWidget:
        page = settings_page()
        card = SettingsSection("Editing")
        self.default_editor_combo = QComboBox()
        card.add_setting("Default text editor", self.default_editor_combo)
        self.editor_wrap_toggle = ToggleSlider()
        card.add_setting("Wrap long lines", self.editor_wrap_toggle)
        self.default_editor_combo.currentIndexChanged.connect(self._select_default_editor)
        self.editor_wrap_toggle.toggled.connect(lambda value: self.window.settings_manager.set("editor", "wrap_lines", value))
        card.add_widget(label("Enable the Text Editor plugin to edit files inside ThetaIDE.", "muted", wrap=True))
        card.add_action("Manage plugins", lambda: self.show_tab("plugins"))
        page.layout().addWidget(card)
        self.window.editor_service.providersChanged.connect(self._refresh_editor_settings)
        self.window.settings_manager.changed.connect(self._refresh_editor_settings)
        self._refresh_editor_settings()
        return page

    def _refresh_editor_settings(self):
        sm = self.window.settings_manager
        self.default_editor_combo.blockSignals(True)
        self.default_editor_combo.clear()
        for provider_id, name in self.window.editor_service.providers():
            self.default_editor_combo.addItem(name, provider_id)
        selected = self.default_editor_combo.findData(sm.default_text_editor)
        if selected < 0:
            self.default_editor_combo.addItem(f"{sm.default_text_editor} (unavailable; uses system editor)", sm.default_text_editor)
            selected = self.default_editor_combo.count() - 1
        self.default_editor_combo.setCurrentIndex(selected)
        self.default_editor_combo.blockSignals(False)
        self.editor_wrap_toggle.blockSignals(True)
        self.editor_wrap_toggle.setChecked(bool(sm.get("editor", "wrap_lines", default=False)))
        self.editor_wrap_toggle.blockSignals(False)

    def _select_default_editor(self, index):
        value = self.default_editor_combo.itemData(index)
        if value:
            self.window.settings_manager.default_text_editor = value

    def _build_workspaces_page(self) -> QWidget:
        page = settings_page()
        data = SettingsSection("Workspace data")
        path = QLineEdit(str(getattr(self.window.store, "root", "Unknown")))
        path.setReadOnly(True)
        data.add_setting("Data folder", path, expand=True)
        self.window.settings_runs_count_label = label(str(len(getattr(self.window, "runs", []))))
        data.add_setting("Run records", self.window.settings_runs_count_label)
        page.layout().addWidget(data)

        settings_file = SettingsSection("Settings file", "ThetaIDE reloads changes when you save the file.")
        settings_file.add_action("Open settings.toml", self.window.open_settings_file,
                                 str(self.window.settings_manager.settings_path))
        page.layout().addWidget(settings_file)

        from .presets_view import PresetBox
        self.presets = PresetBox(self.window)
        page.layout().addWidget(self.presets)
        return page

    def showEvent(self, event):
        """Settings always shows a page: the first category until another is chosen."""
        super().showEvent(event)
        if self.active_tab_id is None:
            self.show_tab(TAB_SPECS[0]["id"])

    def on_tab_button_clicked(self, tab_id: str):
        self.show_tab(tab_id)

    def show_tab(self, tab_id: str):
        """Activate the given category and show its page."""
        self._ensure_page(tab_id)
        if tab_id not in self.page_widgets:
            return
        self.sync_from_settings()
        self.refresh_styles()

        self.active_tab_id = tab_id
        if tab_id == "backend" and hasattr(self, "_refresh_resource_budget"):
            self._refresh_resource_budget()
        for tid, btn in self.tab_buttons.items():
            btn.setChecked(tid == tab_id)

        spec = next((s for s in ALL_TAB_SPECS if s["id"] == tab_id), None)
        title = spec["title"] if spec else tab_id.title()
        icon_name = spec["icon"] if spec else "settings"
        self.settings_window.set_header(title, icon_name)
        self.settings_window.current_tab_id = tab_id

        self.settings_window.pages_stack.setCurrentWidget(self.page_widgets[tab_id])
        self.settings_window.scroll_area.verticalScrollBar().setValue(0)  # every page opens at its top

    def refresh_styles(self):
        """Theme refresh: update custom styles, icons, and colors."""
        self._refresh_pane_icons()
        panel_col = theme_color("panel")
        surface_col = theme_color("surface")
        border_col = theme_color("border")
        accent_col = theme_color("accent")
        text_col = theme_color("text")
        muted_col = theme_color("muted")

        zoom = getattr(self.window, "zoom_factor", 1.0) if hasattr(self, "window") else 1.0
        font_12 = max(8, round(12 * zoom))
        # Sidebar styling
        self.sidebar_frame.setStyleSheet(f"""
            QFrame#settingsSidebar {{
                background-color: {panel_col};
                border-right: 1px solid {border_col};
            }}
            QToolButton#settingsSideTab {{
                text-align: left;
                padding-left: 12px;
                border: 1px solid transparent;
                border-radius: 6px;
                background-color: transparent;
                color: {muted_col};
                font-size: {font_12}px;
                font-weight: 500;
            }}
            QToolButton#settingsSideTab:hover {{
                background-color: {surface_col};
                color: {text_col};
            }}
            QToolButton#settingsSideTab:checked {{
                background-color: {surface_col};
                border: 1px solid {accent_col};
                color: {accent_col};
                font-weight: 600;
            }}
            QFrame#settingsSidebarSeparator {{
                color: {border_col};
                background-color: {border_col};
                max-height: 1px;
                margin-top: 4px;
                margin-bottom: 4px;
            }}
        """)

        sidebar_width = self.sidebar_frame.layout().sizeHint().width()
        self.sidebar_frame.setFixedWidth(max(220, sidebar_width))
        for button in self.tab_buttons.values():
            button.setFixedHeight(max(38, button.fontMetrics().height() + 12))

        # Settings detail window styling
        self.settings_window.setStyleSheet(f"""
            QFrame#settingsOverlayLayer {{
                background-color: transparent;
                border: none;
            }}
            QFrame#settingsDetailCard {{
                background-color: {panel_col};
                border: none;
            }}
            QFrame#card {{
                background-color: {surface_col};
                border: 1px solid {border_col};
                border-radius: 8px;
            }}
            QFrame#placeholderCard {{
                background-color: {surface_col};
                border: 1px dashed {border_col};
                border-radius: 8px;
            }}
            QFrame#settingsSeparator {{
                color: {border_col};
                background-color: {border_col};
                max-height: 1px;
            }}
            QScrollArea#settingsScrollArea {{
                background-color: {panel_col};
                border: none;
            }}
            QScrollArea#settingsScrollArea > QWidget > QWidget {{
                background-color: {panel_col};
            }}
            QScrollBar:horizontal {{
                height: 0px;
                border: none;
            }}
            QLineEdit[shortcutState="conflict"] {{
                border-color: {theme_color("focus")};
            }}
            QLineEdit[shortcutState="recording"] {{
                border-color: {accent_col};
                color: {accent_col};
            }}
        """)

        # Refresh icons on buttons
        for btn in self.tab_buttons.values():
            btn.refresh_icon()

        if self.active_tab_id:
            spec = next((s for s in ALL_TAB_SPECS if s["id"] == self.active_tab_id), None)
            if spec:
                self.settings_window.set_header(spec["title"], spec["icon"])

