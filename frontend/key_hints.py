"""Keyboard hints: a brief overlay that points each shortcut at the control it works on.

    ┌──┐
    │▣ │──[⌃B][3] Training monitor        ▷        +
    │▤ │──[⌃B][4] Results browser          │        └─[⌘N] New
    └──┘                                   └─[F5] Launch training

Sidebar panels are found from the pane bindings. Any other widget joins by naming the menu action it stands for,
``button.setProperty("keyHint", "launch_training")``, so the hint follows the user's rebinding. A panel's own
QShortcut is included when its ``whatsThis`` says what it does, and its ``objectName`` can stand in for the menu
action. Shortcuts with nothing on screen go in a card.

HotkeyManager opens and closes the overlay; keys keep working while it is up.
"""
from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PyQt6.QtWidgets import QWidget

from .hotkeys import COMMAND_BINDING, action_key_sequence
from .settings import ACTION_BINDINGS, KEY_HINTS_BINDING
from .theme import theme_color

HINT_PROPERTY = "keyHint"
HINTS_TIMEOUT_MS = 2500
FADE_MS = 150
MARGIN = 16
GAP = 14  # between a control and its badge
PADDING = 8
COLUMN_GAP = 28


@dataclass(frozen=True)
class KeyHint:
    keys: tuple[str, ...]  # pressed one after another, e.g. ("⌃B", "3")
    title: str
    widget: QWidget | None = None  # what to point at; None lists the hint in the card
    sidebar: bool = False
    local: bool = False  # belongs to the current panel


def _native(sequence: QKeySequence) -> str:
    return sequence.toString(QKeySequence.SequenceFormat.NativeText)


def _pane_hints(window) -> list[KeyHint]:
    """The Action-key bindings, pointing at their sidebar buttons."""
    manager, tabs = window.hotkey_manager, window.tabs
    if not manager.enabled:
        return []
    name = manager.action_key_here()
    action = _native(action_key_sequence(name)) or name
    hints = []
    for pane_id, combo in manager.settings_manager.hotkey_bindings.items():
        key = str(combo).strip().upper().removeprefix("ACTION").strip(" +")
        if not key:
            continue
        keys = (action, action if key == "ACTION" else key)
        if pane_id in ACTION_BINDINGS:
            hints.append(KeyHint(keys, ACTION_BINDINGS[pane_id]))
        elif pane_id == "settings":
            hints.append(KeyHint(keys, "Settings", tabs.settings_button, sidebar=True))
        elif pane_id in tabs.tabs:
            entry = tabs.tabs[pane_id]
            button = entry["button"]
            if not button.isVisible() and entry["visible"] and (bin_id := tabs.bin_of(pane_id)):
                button = tabs.bins[bin_id]["header"]  # inside a collapsed group
            hints.append(KeyHint(keys, entry["text"], button if button.isVisible() else None, sidebar=True))
    for context in window.plugin_manager.contexts.values():
        for key, command_id in context.action_key_commands().items():
            command = window.command_registry.get_command(command_id)
            if command is not None and manager._bound_pane(key) == COMMAND_BINDING + command_id:
                hints.append(KeyHint((action, action if key == "ACTION" else key), command.title))
    return hints


def _marked_widgets(page) -> dict[str, QWidget]:
    """Menu action id or shortcut name -> the control on this page that does the same thing."""
    marked = {}
    for widget in page.findChildren(QWidget) if page is not None else []:
        action_id = widget.property(HINT_PROPERTY)
        if action_id and widget.isVisible() and not widget.visibleRegion().isEmpty():
            marked.setdefault(action_id, widget)
    return marked


def collect_hints(window) -> list[KeyHint]:
    """Every shortcut that works on the current screen, with the control it stands for if one is visible."""
    page = window.tabs.currentWidget()
    hints = _pane_hints(window)
    marked = _marked_widgets(page)
    bound = {hint.title for hint in hints}
    for action_id, action in window.menu_actions.items():
        if action_id == "show_key_hints" and ACTION_BINDINGS[KEY_HINTS_BINDING] in bound:
            continue  # its Action-key binding is listed
        if action.isEnabled() and not action.shortcut().isEmpty():
            title = action.text().replace("&", "").rstrip("….")
            hints.append(KeyHint((_native(action.shortcut()),), title, marked.get(action_id)))
    for shortcut in page.findChildren(QShortcut) if page is not None else []:
        parent = shortcut.parent()
        if shortcut.whatsThis() and shortcut.isEnabled() and isinstance(parent, QWidget) and parent.isVisible():
            hints.append(KeyHint((_native(shortcut.key()),), shortcut.whatsThis(),
                                 marked.get(shortcut.objectName()), local=True))
    for context in window.plugin_manager.contexts.values():
        for command_id, shortcut in context._hotkey_shortcuts.items():
            command = window.command_registry.get_command(command_id)
            if command is not None:
                hints.append(KeyHint((_native(shortcut.key()),), command.title))
    return hints


class KeyHintOverlay(QWidget):
    """Dims the window and draws a badge beside each control. It takes no focus; a click dismisses it."""

    dismissed = pyqtSignal()

    def __init__(self, window, hints: list[KeyHint], note: str):
        super().__init__(window)
        self.setObjectName("keyHintOverlay")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName("Keyboard shortcuts")
        self.setAccessibleDescription("; ".join(f"{hint.title}: {' '.join(hint.keys)}" for hint in hints))
        self.hints = hints
        self.note = note
        self.badges: list[tuple[KeyHint, QRect, QRect]] = []  # hint, the control, its badge
        self.rows: list[tuple[KeyHint, QRect]] = []
        self.headings: list[tuple[str, QRect]] = []
        self.card = QRect()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(HINTS_TIMEOUT_MS)
        self.timer.timeout.connect(self.dismissed)
        self.fade = QVariantAnimation(self)
        self.fade.setDuration(FADE_MS)
        self.fade.setStartValue(1.0)
        self.fade.setEndValue(0.0)
        self.fade.valueChanged.connect(lambda _value: self.update())
        self.fade.finished.connect(self._faded)
        window.installEventFilter(self)

    def open(self):
        self.setGeometry(self.parentWidget().rect())
        self.ensurePolished()
        self._arrange()
        self.show()
        self.raise_()
        self.timer.start()

    def close_hints(self):
        """Fade out, then go away. Clicks already reach the window underneath."""
        self.timer.stop()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.fade.start()

    def _faded(self):
        self.hide()
        self.deleteLater()

    # ── layout ───────────────────────────────────────────────────────────────

    def _key_font(self) -> QFont:
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        return font

    def _line_height(self) -> int:
        return QFontMetrics(self._key_font()).height() + 8

    def _keys_width(self, keys) -> int:
        metrics = QFontMetrics(self._key_font())
        return sum(self._key_width(metrics, key) + 3 for key in keys) - 3

    def _key_width(self, metrics, key) -> int:
        return max(self._line_height() - 4, metrics.horizontalAdvance(key) + 10)

    def _hint_width(self, hint) -> int:
        return self._keys_width(hint.keys) + PADDING + QFontMetrics(self.font()).horizontalAdvance(hint.title)

    def _target_rect(self, widget) -> QRect:
        return QRect(widget.mapTo(self.parentWidget(), QPoint(0, 0)), widget.size())

    def _arrange(self):
        self.badges.clear()
        pointed = [(hint, self._target_rect(hint.widget)) for hint in self.hints if hint.widget is not None]
        sidebar = [pair for pair in pointed if pair[0].sidebar]
        controls = [pair for pair in pointed if not pair[0].sidebar]
        labels_right = max((rect.right() + GAP + self._hint_width(hint) + 2 * PADDING for hint, rect in sidebar),
                           default=0)
        self._arrange_card(labels_right + MARGIN)
        taken = [self.card] if self.rows else []
        # Right to left, so a badge pushed down hangs from a line that clears the ones beside it.
        for hint, target in sorted(controls, key=lambda pair: -pair[1].left()):
            size = self._badge_size(hint)
            left = min(target.center().x() - PADDING, self.width() - MARGIN - size.width())
            self._place(hint, target, QRect(QPoint(max(MARGIN, left), target.bottom() + GAP), size), taken)
        for hint, target in sorted(sidebar, key=lambda pair: pair[1].top()):
            size = self._badge_size(hint)
            self._place(hint, target, QRect(QPoint(target.right() + GAP, target.center().y() - size.height() // 2),
                                            size), taken)

    def _badge_size(self, hint) -> QSize:
        return QSize(self._hint_width(hint) + 2 * PADDING, self._line_height() + 4)

    def _place(self, hint, target, badge, taken):
        """Move the badge down past the ones already placed, or up when the window ends first."""
        for step in (1, -1):
            spot = QRect(badge)
            while clash := next((other for other in taken if other.adjusted(-4, -4, 4, 4).intersects(spot)), None):
                spot.moveTop(clash.bottom() + 6 if step > 0 else clash.top() - 6 - spot.height())
            if MARGIN // 2 <= spot.top() and spot.bottom() <= self.height() - MARGIN // 2:
                break
        taken.append(spot)
        self.badges.append((hint, target, spot))

    def _arrange_card(self, left):
        """The shortcuts with nothing to point at, in columns along the bottom."""
        self.rows.clear()
        self.headings.clear()
        listed = [hint for hint in self.hints if hint.widget is None]
        groups = [(title, group) for title, group in (("On this screen", [h for h in listed if h.local]),
                                                      ("Anywhere", [h for h in listed if not h.local])) if group]
        if not groups:
            self.card = QRect()
            return
        line = self._line_height() + 4
        column = max(self._hint_width(hint) for hint in listed)
        available = max(column, self.width() - left - MARGIN - 4 * PADDING)
        columns = max(1, min(4, (available + COLUMN_GAP) // (column + COLUMN_GAP)))
        width = columns * column + (columns - 1) * COLUMN_GAP
        width = max(width, min(available, QFontMetrics(self.font()).horizontalAdvance(self.note)))
        height = line + sum(line * (1 + -(-len(group) // columns)) for _, group in groups)
        self.card = QRect(0, 0, width + 4 * PADDING, height + 3 * PADDING)
        self.card.moveLeft(left + max(0, (self.width() - MARGIN - left - self.card.width()) // 2))
        self.card.moveBottom(self.height() - 2 * MARGIN)
        x, y = self.card.left() + 2 * PADDING, self.card.top() + PADDING
        for title, group in groups:
            self.headings.append((title, QRect(x, y, width, line)))
            y += line
            depth = -(-len(group) // columns)
            for index, hint in enumerate(group):
                self.rows.append((hint, QRect(x + index // depth * (column + COLUMN_GAP), y + index % depth * line,
                                              column, line)))
            y += depth * line
        self.headings.append((self.note, QRect(x, y + PADDING // 2, width, line)))

    # ── events ───────────────────────────────────────────────────────────────

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize and obj is self.parentWidget() and self.isVisible():
            self.dismissed.emit()
        return False

    def mousePressEvent(self, event):
        event.accept()
        self.dismissed.emit()

    def wheelEvent(self, event):
        event.accept()  # scrolling the page would leave the badges pointing at the wrong place

    # ── drawing ──────────────────────────────────────────────────────────────

    def paintEvent(self, event):
        painter = QPainter(self)
        if self.fade.state() == QVariantAnimation.State.Running:
            painter.setOpacity(self.fade.currentValue())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scrim = QPainterPath()
        scrim.addRect(QRectF(self.rect()))
        holes = QPainterPath()
        for _, target, _ in self.badges:
            holes.addRoundedRect(QRectF(target.adjusted(-2, -2, 2, 2)), 6, 6)
        painter.fillPath(scrim.subtracted(holes.simplified()), QColor(0, 0, 0, 130))

        accent = QColor(theme_color("accent"))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for hint, target, badge in self.badges:
            painter.setPen(QPen(accent, 1.5))
            painter.drawRoundedRect(QRectF(target.adjusted(-2, -2, 2, 2)), 6, 6)
            self._draw_pointer(painter, hint, target, badge)
        for hint, _, badge in self.badges:
            self._draw_panel(painter, badge, accent)
            self._draw_hint(painter, hint, badge.adjusted(PADDING, 0, -PADDING, 0))

        if self.rows:
            self._draw_panel(painter, self.card, QColor(theme_color("border")))
            for hint, rect in self.rows:
                self._draw_hint(painter, hint, rect)
            painter.setFont(self.font())
            painter.setPen(QColor(theme_color("muted")))
            for text, rect in self.headings:
                painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        painter.end()

    @staticmethod
    def _draw_pointer(painter, hint, target, badge):
        if hint.sidebar:
            start = QPointF(target.right() + 3, target.center().y())
            end = QPointF(badge.left(), badge.center().y())
        else:
            x = min(max(target.center().x(), badge.left() + PADDING), badge.right() - PADDING)
            below = badge.top() > target.bottom()
            start = QPointF(target.center().x(), target.bottom() + 3 if below else target.top() - 3)
            end = QPointF(x, badge.top() if below else badge.bottom())
        painter.drawLine(start, end)

    @staticmethod
    def _draw_panel(painter, rect, border):
        painter.setPen(QPen(border, 1))
        painter.setBrush(QColor(theme_color("surface")))
        painter.drawRoundedRect(QRectF(rect), 6, 6)
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def _draw_hint(self, painter, hint, rect):
        font = self._key_font()
        metrics = QFontMetrics(font)
        painter.setFont(font)
        x, height = rect.left(), self._line_height() - 4
        for key in hint.keys:
            chip = QRectF(x, rect.center().y() - height / 2 + 0.5, self._key_width(metrics, key), height)
            painter.setPen(QColor(theme_color("border")))
            painter.setBrush(QColor(theme_color("base")))
            painter.drawRoundedRect(chip, 4, 4)
            painter.setPen(QColor(theme_color("accent")))
            painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, key)
            x += round(chip.width()) + 3
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setFont(self.font())
        painter.setPen(QColor(theme_color("text")))
        x += PADDING - 3
        painter.drawText(QRect(x, rect.top(), rect.right() - x + 2, rect.height()),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, hint.title)
