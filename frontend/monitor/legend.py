"""One line of colored names above the charts, one for each method. A click switches a method on or off.

Only the first few curves are drawn at first, the same number of seeds for each method; the rest wait until they
are switched on in their method's menu. What was switched is kept for each run while the desktop is open.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from os.path import commonprefix

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QMenu, QSizePolicy, QToolButton, QWidget

from ..method_labels import RunLegendLabel
from ..theme import theme_color

SEEDS_SHOWN = 5  # of one method, until more are switched on
CURVES_SHOWN = 12  # of all methods together
SPACING = 6
SWATCH = 10


def first_shown(groups: list[list[str]]) -> set[str]:
    """The curves drawn until something is switched: the first seeds of each method, as many of one as of another."""
    each = 1
    while each < SEEDS_SHOWN and sum(min(len(group), each + 1) for group in groups) <= CURVES_SHOWN:
        each += 1
    return set([name for group in groups for name in group[:each]][:CURVES_SHOWN])


def swatch(color: str, on: bool) -> QIcon:
    picture = QPixmap(2 * SWATCH, 2 * SWATCH)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor(color))
    if on:
        painter.setBrush(QColor(color))
    painter.drawRoundedRect(1, 1, 2 * SWATCH - 3, 2 * SWATCH - 3, 4, 4)
    painter.end()
    picture.setDevicePixelRatio(2)
    return QIcon(picture)


class _Menu(QMenu):
    """Stays open while its rows are switched."""

    def mouseReleaseEvent(self, event):
        action = self.actionAt(event.position().toPoint())
        if action is not None and action.isEnabled() and action.isCheckable():
            action.trigger()
        else:
            super().mouseReleaseEvent(event)


class _Chip(QToolButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("legendChip")
        self.setCheckable(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setIconSize(QSize(SWATCH, SWATCH))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.look = None  # (color, whether on) of its swatch


class MethodLegend(QWidget):
    visibility_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Run legend")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._run = None
        self._labels: dict[str, RunLegendLabel] = {}
        self._colors: dict[str, str] = {}
        self._groups: dict[tuple[str, ...], list[str]] = {}  # path of a method -> its curves
        self._first: set[str] = set()
        # run -> (method path -> whether on, curve -> whether on), of what the user switched. A seed listed under
        # its method's average is another curve than the same seed listed by itself.
        self._switched: dict[object, tuple[dict[tuple[str, ...], bool], dict[tuple[str, bool], bool]]] = {}
        self._chips: dict[tuple[str, ...], _Chip] = {}
        self._more = _Chip(self)
        self._more.setCheckable(False)
        self._more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._more.setMenu(_Menu(self._more))
        self._more.menu().aboutToShow.connect(self._fill_more)
        self._more.hide()
        self._beyond: list[tuple[str, ...]] = []  # methods there is no room for on the line

    def names(self) -> tuple[str, ...]:
        return tuple(self._labels)

    def chips(self) -> dict[str, _Chip]:
        """method -> its button, by the text it goes by here."""
        return {self._text(path): chip for path, chip in self._chips.items()}

    def includes(self, name: str) -> bool:
        methods, curves = self._switched.get(self._run, ({}, {}))
        return methods.get(self._path(name), True) and curves.get(self._curve(name), name in self._first)

    def set_runs(self, run, colors: Mapping[str, str], describe: Callable[[tuple], dict[str, RunLegendLabel]]):
        """List these curves of a run (an id, whose switches are remembered), each with its color."""
        if run != self._run or tuple(colors) != tuple(self._labels):
            self._run, self._labels = run, describe(tuple(colors))
            self._groups = {}
            for name in self._labels:
                self._groups.setdefault(self._path(name), []).append(name)
            for members in self._groups.values():
                members.sort(key=self._place)
            self._first = first_shown([[name for name in members if not self._labels[name].averaged]
                                       for members in self._groups.values()])
            self._lay_chips()
        self._colors = dict(colors)
        self._refresh()

    def _path(self, name):
        label = self._labels.get(name)
        if label is None:
            return ()
        return label.path if label.average or label.seed is None and not label.averaged else label.path[:-1]

    def _curve(self, name):
        return name, name in self._labels and self._labels[name].averaged

    def _place(self, name):
        label = self._labels[name]
        return not label.average, label.seed is None, label.seed or 0

    def _text(self, path):
        """The end of a method's path: what the others listed do not share."""
        shared = len(commonprefix([each[:-1] for each in self._groups]))
        return " / ".join(path[min(shared, len(path) - 1):])

    def _lay_chips(self):
        for path in self._chips.keys() - self._groups.keys():
            self._chips.pop(path).deleteLater()
        for path in self._groups:
            if path not in self._chips:
                chip = self._chips[path] = _Chip(self)
                chip.clicked.connect(lambda _=False, path=path: self.switch(path))
        self._chips = {path: self._chips[path] for path in self._groups}
        for path, members in self._groups.items():
            chip = self._chips[path]
            if len(members) > 1 and chip.menu() is None:
                chip.setMenu(_Menu(chip))
                chip.menu().aboutToShow.connect(lambda path=path: self._fill(self._chips[path].menu(), path))
            elif len(members) == 1:
                chip.setMenu(None)
            chip.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup if len(members) > 1
                              else QToolButton.ToolButtonPopupMode.DelayedPopup)

    # ── Switching ────────────────────────────────────────────────────────────

    def switch(self, path):
        """Switch a method off, or on again as it was."""
        methods, curves = self._switched.setdefault(self._run, ({}, {}))
        methods[path] = not any(map(self.includes, self._groups[path]))
        if methods[path] and not any(map(self.includes, self._groups[path])):  # none was ever drawn
            curves[self._curve(self._groups[path][0])] = True
        self._changed()

    def switch_curve(self, name: str, on: bool):
        methods, curves = self._switched.setdefault(self._run, ({}, {}))
        path = self._path(name)
        if not methods.get(path, True):  # its method was off: only this one comes on
            curves.update(dict.fromkeys(map(self._curve, self._groups[path]), False))
            methods[path] = True
        curves[self._curve(name)] = on
        self._changed()

    def switch_all(self, path, on: bool):
        methods, curves = self._switched.setdefault(self._run, ({}, {}))
        methods[path] = True
        curves.update(dict.fromkeys(map(self._curve, self._groups[path]), on))
        self._changed()

    def _changed(self):
        self._refresh()
        self.visibility_changed.emit()

    def _fill(self, menu, path):
        menu.clear()
        rows = {}
        for name in self._groups[path]:
            label = self._labels[name]
            rows[name] = row = menu.addAction("Average" if label.average else label.path[-1])
            row.setCheckable(True)
        everything = menu.addAction("Show all")
        everything.setCheckable(True)

        def tick():
            for name, row in rows.items():
                row.setChecked(self.includes(name))
            everything.setChecked(all(map(self.includes, rows)))

        for name, row in rows.items():
            row.triggered.connect(lambda on, name=name: (self.switch_curve(name, on), tick()))
        menu.insertSeparator(everything)
        everything.triggered.connect(lambda on: (self.switch_all(path, on), tick()))
        tick()

    def _fill_more(self):
        menu = self._more.menu()
        menu.clear()
        for path in self._beyond:
            row = menu.addAction(self._chips[path].icon(), self._text(path))
            row.setCheckable(True)
            row.setChecked(self._chips[path].isChecked())
            row.triggered.connect(lambda _=False, path=path: self.switch(path))

    # ── Drawing ──────────────────────────────────────────────────────────────

    def refresh_colors(self):
        self._refresh()

    def _refresh(self):
        for path, chip in self._chips.items():
            members = self._groups[path]
            shown = sum(map(self.includes, members))
            text = self._text(path)
            averaged = any(self._labels[name].average for name in members)
            seeds = len(members)
            if not averaged and seeds > 1:
                text += f"  {shown}/{seeds}"  # never fewer than there are without saying so
                tip = f"{shown} of {seeds} seeds shown. The arrow lists them all."
            else:
                tip = (f"Average of {seeds - 1} seeds. The arrow lists them." if averaged
                       else self._labels[members[0]].tooltip)
            look = theme_color(self._colors[members[0]]), shown > 0
            if chip.look != look:
                chip.look = look
                chip.setIcon(swatch(*look))
            if chip.text() != text:
                chip.setText(text)
                chip.setAccessibleName(text)
            chip.setToolTip(f"{tip}\nClick to {'hide' if shown else 'show'}.")
            chip.setChecked(shown > 0)
        self._arrange()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def sizeHint(self):
        return QSize(0, max([chip.sizeHint().height() for chip in self._chips.values()], default=0))

    def minimumSizeHint(self):
        return self.sizeHint()

    def _arrange(self):
        """The methods that fit on one line; a last button lists the others."""
        widths = {path: chip.sizeHint().width() for path, chip in self._chips.items()}
        height, room = self.sizeHint().height(), self.width()
        fits = sum(widths.values()) + SPACING * (len(widths) - 1) <= room
        self._more.setText(f"+{len(widths)} more")
        limit = room if fits else room - self._more.sizeHint().width() - SPACING
        x, self._beyond = 0, []
        for path, chip in self._chips.items():
            if self._beyond or x + widths[path] > limit and x:
                self._beyond.append(path)
                chip.hide()
                continue
            chip.setGeometry(x, 0, widths[path], height)
            chip.show()
            x += widths[path] + SPACING
        self._more.setVisible(bool(self._beyond))
        if self._beyond:
            self._more.setText(f"+{len(self._beyond)} more")
            self._more.setGeometry(x, 0, self._more.sizeHint().width(), height)
        self.updateGeometry()
