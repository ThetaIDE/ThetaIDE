"""A scrollable hierarchy of chart series with visibility switches."""
from collections import defaultdict
from os.path import commonprefix

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtWidgets import QHeaderView, QTreeWidget, QTreeWidgetItem

from .theme import theme_color
from .widgets import ToggleSlider


class RunLegend(QTreeWidget):
    visibility_changed = pyqtSignal()
    MAX_HEIGHT = 180
    ROW_HEIGHT = 28
    DEFAULT_VISIBLE_SEEDS = 5

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Run legend")
        self.setColumnCount(2)
        self.setHeaderHidden(True)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(1, 48)
        self.setIndentation(16)
        self.setUniformRowHeights(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.itemExpanded.connect(self._resize_rows)
        self.itemCollapsed.connect(self._resize_rows)
        self._scope = None
        self._names = ()
        self._colors = {}
        self._resolved_colors = {}
        self._hidden_by_default = set()
        self._extra = set()  # what a group's switch leaves off: each is switched on by itself
        self._visibility = {}
        self._leaves = {}
        self._groups = {}

    def names(self):
        """The run keys the legend lists."""
        return self._names

    def includes(self, key):
        return self._visibility.get(key, key not in self._hidden_by_default)

    def set_runs(self, scope, colors, describe):
        """Update run keys and colors. Describe a set of keys with paths and tooltips."""
        names = tuple(colors)
        if scope != self._scope or names != self._names:
            same_scope = scope == self._scope
            expanded = {path for path, (item, _, _) in self._groups.items() if item.isExpanded()}
            scroll = self.verticalScrollBar().value()
            if not same_scope:
                self._visibility.clear()
            self._scope, self._names = scope, names
            self.clear()
            self._leaves.clear()
            self._groups.clear()
            self._resolved_colors = {}
            descriptions = describe(names)
            seeds = defaultdict(list)
            for name, label in descriptions.items():
                if label.seed is not None:
                    seeds[label.path[:-1]].append((label.seed, name))
            self._hidden_by_default = {
                name for group in seeds.values()
                for _, name in sorted(group, key=lambda pair: pair[0])[self.DEFAULT_VISIBLE_SEEDS:]
            } | {name for name, label in descriptions.items() if label.extra}
            self._extra = {name for name, label in descriptions.items() if label.extra}
            # Suppress shared context, leaving at least one label on every row.
            prefix = commonprefix([label.path[:-1] for label in descriptions.values()])
            paths = {name: label.path[len(prefix):] for name, label in descriptions.items()}
            prefixes = {path[:i] for path in paths.values() for i in range(1, len(path))}
            self.setRootIsDecorated(bool(prefixes))
            for name, path in paths.items():
                parent = self
                for i, part in enumerate(path if path in prefixes else path[:-1], 1):
                    prefix = path[:i]
                    if prefix not in self._groups:
                        item = self._row(parent, part, " / ".join(prefix))
                        switch = self._switch(item, f"Show runs in {' / '.join(prefix)}", True)
                        members = []
                        switch.toggled.connect(lambda checked, runs=members: self._toggle(
                            [run for run in runs if not checked or run not in self._extra] or runs, checked))
                        self._groups[prefix] = item, switch, members
                    parent, _, members = self._groups[prefix]
                    members.append(name)
                tooltip = descriptions[name].tooltip
                item = self._row(parent, descriptions[name].row if path in prefixes else path[-1], tooltip)
                switch = self._switch(item, f"Show {tooltip}", self.includes(name))
                switch.toggled.connect(lambda checked, source=name: self._toggle((source,), checked))
                self._leaves[name] = item, switch
            for path, (item, _, _) in self._groups.items():
                item.setExpanded(same_scope and path in expanded)
            self._sync_switches()
            self._resize_rows()
            self.verticalScrollBar().setValue(scroll if same_scope else 0)

        self._colors = colors
        self.refresh_colors()

    def refresh_colors(self):
        resolved = {name: theme_color(color) for name, color in self._colors.items()}
        if resolved != self._resolved_colors:
            for name, color in resolved.items():
                swatch = QPixmap(10, 10)
                swatch.fill(QColor(color))
                self._leaves[name][0].setIcon(0, QIcon(swatch))
            for item, _, names in self._groups.values():
                shared = {resolved[name] for name in names}
                if len(shared) == 1:  # one method: its color shows while its seeds are folded away
                    swatch = QPixmap(10, 10)
                    swatch.fill(QColor(shared.pop()))
                    item.setIcon(0, QIcon(swatch))
            self._resolved_colors = resolved

    def _row(self, parent, label, tooltip):
        item = QTreeWidgetItem(parent, [label])
        item.setSizeHint(0, QSize(0, self.ROW_HEIGHT))
        item.setToolTip(0, tooltip)
        return item

    def _switch(self, item, text, checked):
        switch = ToggleSlider(checked)
        switch.setAccessibleName(text)
        switch.setToolTip(text)
        self.setItemWidget(item, 1, switch)
        return switch

    def _toggle(self, names, checked):
        self._visibility.update(dict.fromkeys(names, checked))
        self._sync_switches()
        self.visibility_changed.emit()

    def _sync_switches(self):
        for name, (_, switch) in self._leaves.items():
            self._set_checked(switch, self.includes(name))
        for _, switch, names in self._groups.values():
            self._set_checked(switch, any(self.includes(name) for name in names))

    @staticmethod
    def _set_checked(switch, checked):
        if switch.isChecked() != checked:
            blocked = switch.blockSignals(True)
            switch.setChecked(checked)
            switch.blockSignals(blocked)

    def _resize_rows(self, *_):
        height = 2 * self.frameWidth()
        item = self.topLevelItem(0)
        while item is not None and height < self.MAX_HEIGHT:
            height += self.ROW_HEIGHT
            item = self.itemBelow(item)
        self.setFixedHeight(min(self.MAX_HEIGHT, height))
