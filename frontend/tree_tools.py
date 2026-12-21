"""Shared filetree widgets, toolbar layout, selection actions and appearance."""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from itertools import count

from PyQt6.QtCore import QByteArray, QMimeData, QPoint, QRect, QSettings, QSize, Qt, pyqtProperty, pyqtSignal
from PyQt6.QtGui import QActionGroup, QColor, QDrag, QFont, QFontMetrics, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (QApplication, QLayout, QMenu, QMessageBox, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
                             QToolButton, QTreeWidget, QTreeWidgetItem, QWidget, QWidgetItem)

from src.app.services.file_activity import NO_ACTIVITY, latest, path_activity
from src.app.services.knowledge_archive import ArchiveMove, copy_entry, move_entry, original_paths

from .sidetabs import svg_icon
from .theme import theme_color

TOOL_ICON_COLORS = {
    (QIcon.Mode.Normal, QIcon.State.Off): "text",
    (QIcon.Mode.Active, QIcon.State.Off): "accent",
    (QIcon.Mode.Selected, QIcon.State.Off): "accent",
    (QIcon.Mode.Disabled, QIcon.State.Off): "disabled",
    (QIcon.Mode.Normal, QIcon.State.On): "accent",
    (QIcon.Mode.Active, QIcon.State.On): "accent",
    (QIcon.Mode.Selected, QIcon.State.On): "accent",
    (QIcon.Mode.Disabled, QIcon.State.On): "disabled",
}


class ExplorerTree(QTreeWidget):
    """A side-panel tree whose rows and group headings follow the typography theme.

    The stylesheet sets these properties: ``compactTypography`` (lighter rows, bold only for groups
    and the selection) and the family, pixel size and weight of group headings. An empty family or
    a zero size keeps the tree's own.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._typography = {"compactTypography": False, "groupFamily": "", "groupPixelSize": 0,
                            "groupWeight": int(QFont.Weight.Bold)}

    def _set_typography(self, name, value):
        if value != self._typography[name]:
            self._typography[name] = value
            self.scheduleDelayedItemsLayout()
            self.viewport().update()

    compactTypography = pyqtProperty(bool, lambda self: self._typography["compactTypography"],
                                     lambda self, value: self._set_typography("compactTypography", value))
    groupFamily = pyqtProperty(str, lambda self: self._typography["groupFamily"],
                               lambda self, value: self._set_typography("groupFamily", value))
    groupPixelSize = pyqtProperty(int, lambda self: self._typography["groupPixelSize"],
                                  lambda self, value: self._set_typography("groupPixelSize", value))
    groupWeight = pyqtProperty(int, lambda self: self._typography["groupWeight"],
                               lambda self, value: self._set_typography("groupWeight", value))


def group_heading_font(tree: QWidget) -> QFont:
    """The font of a group heading in ``tree``: the typography theme's, else the tree's font larger and bold."""
    font = QFont(tree.font())
    family, size = tree.property("groupFamily") or "", tree.property("groupPixelSize") or 0
    if family:
        font.setFamilies([family])
    if size:
        font.setPixelSize(size)
    elif tree.property("compactTypography") and font.pixelSize() > 0:
        font.setPixelSize(round(font.pixelSize() * 7 / 6))
    else:
        font.setPointSize(max(font.pointSize() + 2, 14) if font.pointSize() > 0 else 14)
    font.setWeight(QFont.Weight(tree.property("groupWeight") or int(QFont.Weight.Bold)))
    return font


def folder_icon() -> QIcon:
    return svg_icon("folder", TOOL_ICON_COLORS)


def style_tool_button(button: QToolButton, icon_name: str, tooltip: str = "") -> QToolButton:
    """Make `button` a 30 × 30 header button with a themed SVG icon (refresh_tool_icons recolors it)."""
    button.setProperty("svg_icon", icon_name)
    button.setIcon(svg_icon(icon_name, TOOL_ICON_COLORS))
    button.setIconSize(QSize(16, 16))
    button.setFixedSize(30, 30)
    button.setStyleSheet("padding: 0;")
    if tooltip:
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
    return button


def square_tool_button(icon_name: str, tooltip: str = "") -> QToolButton:
    return style_tool_button(QToolButton(), icon_name, tooltip)


def refresh_tool_icons(widget) -> None:
    """Re-render every header button under `widget` in the current theme's colors."""
    for button in widget.findChildren(QToolButton):
        name = button.property("svg_icon")
        if name:
            button.setIcon(svg_icon(name, TOOL_ICON_COLORS))


class GroupItemDelegate(QStyledItemDelegate):
    """Draws group rows as headings: larger bold text, a subtle rule under them, more room above."""

    def is_group(self, index) -> bool:
        """Whether `index` is a group heading (the experiment tree marks them in its item data)."""
        data = index.data(Qt.ItemDataRole.UserRole)
        return isinstance(data, dict) and bool(data.get("is_group"))

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        tree = option.widget
        if tree is None:
            return
        if self.is_group(index):
            option.font = group_heading_font(tree)
        elif tree.property("compactTypography"):
            option.font = QFont(tree.font())
            selected = bool(option.state & QStyle.StateFlag.State_Selected)
            option.font.setWeight(QFont.Weight.DemiBold if selected else QFont.Weight.Normal)
        else:
            return
        option.fontMetrics = QFontMetrics(option.font)

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if self.is_group(index):
            painter.save()
            painter.setPen(QPen(QColor(theme_color("border")), 1))
            y = option.rect.bottom() - 1
            painter.drawLine(option.rect.left() + 4, y, option.rect.right() - 4, y)
            painter.restore()

    def sizeHint(self, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        hint = super().sizeHint(opt, index)
        if self.is_group(index):
            return QSize(hint.width(), hint.height() + 10)
        return hint


class TreeHeaderActions:
    """Search, collapse all and expand all, for a widget with `tree`, `search` (a line edit) and
    `btn_search` (a checkable button). Call `watch_search()` once both exist: Esc then closes the search."""

    def watch_search(self):
        self.search.hide()
        self.search.installEventFilter(self)
        self.btn_search.setCheckable(True)
        self.btn_search.setChecked(False)
        self.btn_search.clicked.connect(self.toggle_search)

    def toggle_search(self, checked: bool | None = None):
        """Show or hide the filter; hiding it clears the filter."""
        if checked is None:
            checked = self.search.isHidden()
        self.btn_search.setChecked(checked)
        self.search.setVisible(checked)
        if checked:
            self.search.setFocus()
            self.search.selectAll()
        else:
            self.search.clear()

    def eventFilter(self, obj, event):
        if obj is getattr(self, "search", None) and event.type() == event.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.toggle_search(False)
            return True
        return super().eventFilter(obj, event)

    def collapse_all(self):
        """Collapse every node of the tree."""
        self.tree.collapseAll()

    def expand_all(self):
        """Expand every node of the tree."""
        self.tree.expandAll()


TREE_BUTTON_MIME = "application/x-theta-tree-button"


class DraggableToolButton(QToolButton):
    """Square header tool button with drag-and-drop reordering support."""

    def __init__(self, button_id: str, parent=None):
        super().__init__(parent)
        self.button_id = button_id
        self._drag_start_pos = None
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_pos = event.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (event.buttons() & Qt.MouseButton.LeftButton) and self._drag_start_pos is not None:
            dist = (event.pos() - self._drag_start_pos).manhattanLength()
            if dist >= QApplication.startDragDistance():
                self._start_drag()
                self._drag_start_pos = None
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_start_pos = None
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        p = self.parentWidget()
        if p is not None and hasattr(p, "contextMenuEvent"):
            p.contextMenuEvent(event)
        else:
            super().contextMenuEvent(event)

    def _start_drag(self):
        self.setDown(False)
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(TREE_BUTTON_MIME, QByteArray(self.button_id.encode("utf-8")))
        drag.setMimeData(mime)

        pixmap = self.grab()
        ghost = QPixmap(pixmap.size())
        ghost.fill(Qt.GlobalColor.transparent)
        painter = QPainter(ghost)
        painter.setOpacity(0.75)
        painter.drawPixmap(0, 0, pixmap)
        painter.end()

        drag.setPixmap(ghost)
        drag.setHotSpot(self._drag_start_pos or QPoint(pixmap.width() // 2, pixmap.height() // 2))
        toolbar = self.parentWidget()
        if isinstance(toolbar, TreeHeaderWidget):
            toolbar.begin_drag()
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            if isinstance(toolbar, TreeHeaderWidget):
                toolbar.end_drag()


class TreeHeaderLayout(QLayout):
    """Layout managing two rows of toolbar buttons with left and right groups per row."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[QWidgetItem] = []
        self.groups: dict[str, list[DraggableToolButton]] = {
            "row1_left": [],
            "row1_right": [],
            "row2_left": [],
            "row2_right": [],
        }

    def addItem(self, item):
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def row_count(self) -> int:
        return max((int(match.group(1)) for key, buttons in self.groups.items()
                    if buttons and (match := re.fullmatch(r"row([1-9][0-9]*)_(?:left|right)", key))), default=1)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        width = max((30 * count + 4 * max(0, count - 1)
                     for row in range(1, self.row_count() + 1)
                     if (count := sum(len(self.groups.get(f"row{row}_{side}", []))
                                      for side in ("left", "right")))), default=30)
        return QSize(width, self.row_count() * 34 - 4)

    def setGeometry(self, rect: QRect):
        super().setGeometry(rect)
        for row in range(1, self.row_count() + 1):
            y = rect.top() + (row - 1) * 34
            left = self.groups.get(f"row{row}_left", [])
            right = self.groups.get(f"row{row}_right", [])
            for index, button in enumerate(left):
                button.setGeometry(QRect(rect.left() + index * 34, y, 30, 30))
            x = rect.right() - (len(right) * 34 - 4) + 1
            for index, button in enumerate(right):
                button.setGeometry(QRect(x + index * 34, y, 30, 30))


class TreeHeaderWidget(QWidget):
    """Header toolbar widget with two rows and 4 draggable/reorderable button groups."""

    layout_changed = pyqtSignal()

    def __init__(self, tree_widget: "FileTreeWidget", parent=None):
        super().__init__(parent)
        self.tree_widget = tree_widget
        self.setAcceptDrops(True)
        self.header_layout = TreeHeaderLayout(self)
        self._drop_info = None  # (group_key, target_index, (kind, rect))
        self._dragging = False

    def set_groups(self, groups: dict[str, list[DraggableToolButton]]):
        # Remove unoccupied rows while retaining each occupied row's left/right alignment.
        rows = sorted({int(m.group(1)) for key, buttons in groups.items()
                       if buttons and (m := re.fullmatch(r"row([1-9][0-9]*)_(?:left|right)", key))})
        normalized = {}
        for new_row, old_row in enumerate(rows, 1):
            for side in ("left", "right"):
                normalized[f"row{new_row}_{side}"] = list(groups.get(f"row{old_row}_{side}", []))
        # Keep the original two-row keys available to callers, even if a row is empty.
        for row in range(1, max(2, len(rows)) + 1):
            for side in ("left", "right"):
                normalized.setdefault(f"row{row}_{side}", [])
        self.header_layout.groups = normalized
        self.header_layout._items.clear()
        for buttons in normalized.values():
            for button in buttons:
                self.header_layout.addWidget(button)
        self.header_layout.invalidate()
        self._update_size()
        self.header_layout.setGeometry(self.contentsRect())
        self.update()

    def _update_size(self):
        height = self.header_layout.minimumSize().height() + (34 if self._dragging else 0)
        self.setFixedHeight(height)
        self.updateGeometry()

    def begin_drag(self):
        self._dragging = True
        self._update_size()

    def end_drag(self):
        self._dragging = False
        self._drop_info = None
        self._update_size()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.header_layout.setGeometry(self.contentsRect())

    def sizeHint(self) -> QSize:
        size = self.header_layout.sizeHint()
        return QSize(size.width(), size.height() + (34 if self._dragging else 0))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _calc_drop_info(self, pos: QPoint):
        w = self.width()
        row = min(max(1, pos.y() // 34 + 1), self.header_layout.row_count() + 1)
        side = "left" if pos.x() <= w / 2 else "right"
        group_key = f"row{row}_{side}"
        buttons = self.header_layout.groups.get(group_key, [])
        y = (row - 1) * 34
        if not buttons:
            return (group_key, 0, ("box", QRect(0 if side == "left" else w - 30, y, 30, 30)))
        for idx, btn in enumerate(buttons):
            geom = btn.geometry()
            if pos.x() < geom.center().x():
                return (group_key, idx, ("line", QRect(max(0, geom.left() - 2), geom.top() + 2, 2, 26)))
        geom = buttons[-1].geometry()
        return (group_key, len(buttons), ("line", QRect(min(w - 2, geom.right() + 2), geom.top() + 2, 2, 26)))

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(TREE_BUTTON_MIME):
            event.acceptProposedAction()
            self._drop_info = self._calc_drop_info(event.position().toPoint())
            self.update()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(TREE_BUTTON_MIME):
            event.acceptProposedAction()
            self._drop_info = self._calc_drop_info(event.position().toPoint())
            self.update()

    def dragLeaveEvent(self, event):
        self._drop_info = None
        self.update()

    def dropEvent(self, event):
        if event.mimeData().hasFormat(TREE_BUTTON_MIME):
            event.acceptProposedAction()
            button_id = bytes(event.mimeData().data(TREE_BUTTON_MIME)).decode("utf-8")
            if self._drop_info:
                target_group, target_idx, _ = self._drop_info
                self.move_button(button_id, target_group, target_idx)
            self._drop_info = None
            self.update()

    def move_button(self, button_id: str, target_group: str, target_idx: int):
        src_group = None
        src_idx = None
        target_btn = None
        for g_name, b_list in self.header_layout.groups.items():
            for idx, b in enumerate(b_list):
                if b.button_id == button_id:
                    src_group = g_name
                    src_idx = idx
                    target_btn = b
                    break
            if src_group:
                break

        match = re.fullmatch(r"row([1-9][0-9]*)_(?:left|right)", target_group)
        if not target_btn or not match or int(match.group(1)) > self.header_layout.row_count() + 1:
            return
        self.header_layout.groups.setdefault(target_group, [])

        if src_group == target_group:
            if src_idx == target_idx or target_idx == src_idx + 1:
                return
            self.header_layout.groups[src_group].pop(src_idx)
            if target_idx > src_idx:
                target_idx -= 1
            self.header_layout.groups[target_group].insert(target_idx, target_btn)
        else:
            self.header_layout.groups[src_group].pop(src_idx)
            self.header_layout.groups[target_group].insert(target_idx, target_btn)

        self.set_groups(self.header_layout.groups)
        self.layout_changed.emit()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        reset_act = menu.addAction("Reset Toolbar Layout")
        reset_act.triggered.connect(self.tree_widget.reset_toolbar_layout)
        menu.exec(event.globalPos())

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_info:
            painter = QPainter(self)
            try:
                acc_color = QColor(theme_color("accent"))
            except Exception:
                acc_color = QColor("#fabd2f")
            pen = QPen(acc_color, 2)
            painter.setPen(pen)
            kind, geom = self._drop_info[2]
            if kind == "line":
                painter.fillRect(geom, acc_color)
            elif kind == "box":
                pen.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.drawRect(geom.adjusted(1, 1, -1, -1))
            painter.end()



class TreeToolbarPersistence:
    """Persist and reset the shared toolbar groups for each tree mode."""

    def _load_toolbar_groups(self) -> dict[str, list[DraggableToolButton]]:
        defaults = self._default_toolbar_groups()
        all_buttons = {b.button_id: b for g in defaults.values() for b in g}

        saved_state = None
        if self.settings_manager:
            try:
                saved_state = self.settings_manager.get("filetree", f"buttons_{self.mode}", default=None)
            except Exception:
                saved_state = None
        if not saved_state:
            settings = QSettings("ThetaIDE", "ThetaIDE")
            raw = settings.value(f"filetree_buttons_{self.mode}", None)
            if raw and isinstance(raw, str):
                try:
                    saved_state = json.loads(raw)
                except Exception:
                    saved_state = None

        if not isinstance(saved_state, dict):
            return defaults

        loaded_groups = {key: [] for key in defaults}
        placed = set()
        for g_name, b_ids in saved_state.items():
            if not re.fullmatch(r"row([1-9][0-9]*)_(?:left|right)", g_name) or not isinstance(b_ids, list):
                continue
            # A valid layout can never need more rows than it has buttons.
            if int(g_name.split("_")[0][3:]) > len(all_buttons):
                continue
            loaded_groups.setdefault(g_name, [])
            for bid in b_ids:
                if isinstance(bid, str) and bid in all_buttons and bid not in placed:
                    loaded_groups[g_name].append(all_buttons[bid])
                    placed.add(bid)

        # Append any newly added / missing buttons to their default location
        for g_name, b_list in defaults.items():
            for b in b_list:
                if b.button_id not in placed:
                    loaded_groups[g_name].append(b)
                    placed.add(b.button_id)

        return loaded_groups

    def _save_toolbar_layout(self):
        state = {
            g_name: [b.button_id for b in btn_list]
            for g_name, btn_list in self.header_widget.header_layout.groups.items()
        }
        if self.settings_manager:
            try:
                self.settings_manager.set("filetree", f"buttons_{self.mode}", state)
            except Exception:
                pass
        try:
            settings = QSettings("ThetaIDE", "ThetaIDE")
            settings.setValue(f"filetree_buttons_{self.mode}", json.dumps(state))
        except Exception:
            pass

    def reset_toolbar_layout(self):
        """Reset the header toolbar buttons to their default 2-row layout."""
        self.header_widget.set_groups(self._default_toolbar_groups())
        self._save_toolbar_layout()


class FileTreeItem(QTreeWidgetItem):
    """A row whose sort key is computed once before Qt compares siblings."""

    _sequence = count()

    def __init__(self, *args, folder=False, path=None, activity=None):
        super().__init__(*args)
        self.sort_folder = folder
        self.sort_path = path
        self.sort_activity = activity
        self.default_order = next(self._sequence)
        self.sort_key = (self.default_order,)

    def __lt__(self, other):
        if isinstance(other, FileTreeItem):
            return self.sort_key < other.sort_key
        return super().__lt__(other)


class FileTreeWidget(TreeToolbarPersistence, TreeHeaderActions, QWidget):
    """Filetree chrome and commands. Subclasses resolve items to targets and confirm deletion."""

    sort_toolbar_group = "row1_left"
    delete_toolbar_group = "row1_right"
    archive_toolbar_group = "row1_right"
    archive_directory = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self._file_views = set()
        self._active_file_view = None
        self._following_folders = False
        self.sort_mode = "default"
        self.btn_sort = style_tool_button(DraggableToolButton("sort"), "sort", "Sort files")
        self.sort_menu = QMenu(self.btn_sort)
        actions = QActionGroup(self.sort_menu)
        for mode, label in (("default", "Default"), ("name", "Alphabetical"),
                            ("created", "Last created"), ("updated", "Last updated")):
            action = self.sort_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(mode == self.sort_mode)
            action.triggered.connect(lambda _checked, mode=mode: self._change_sort_mode(mode))
            actions.addAction(action)
        self.sort_menu.setAccessibleName("Sort files")
        self.btn_sort.clicked.connect(
            lambda: self.sort_menu.popup(self.btn_sort.mapToGlobal(QPoint(0, self.btn_sort.height()))))
        self.btn_delete = style_tool_button(DraggableToolButton("trash"), "trash", "Delete selected items")
        self.btn_delete.setEnabled(False)
        self.btn_delete.clicked.connect(self._request_delete)
        self.btn_add_to_archive = style_tool_button(
            DraggableToolButton("add_to_archive"), "archive", "Archive selected items")
        self.btn_add_to_archive.setEnabled(False)
        self.btn_add_to_archive.clicked.connect(self._request_archive)

    def _default_toolbar_groups(self):
        groups = self._toolbar_groups()
        if self.sort_toolbar_group is not None:
            groups.setdefault(self.sort_toolbar_group, []).append(self.btn_sort)
        if self.delete_toolbar_group is not None:
            groups.setdefault(self.delete_toolbar_group, []).append(self.btn_delete)
        if self.archive_toolbar_group is not None:
            groups.setdefault(self.archive_toolbar_group, []).append(self.btn_add_to_archive)
        return groups

    def _toolbar_groups(self):
        return {}

    def _tool_button(self, icon_name, tooltip, button_id):
        return style_tool_button(DraggableToolButton(button_id), icon_name, tooltip)

    def _tree_items(self, parent=None):
        """Yield descendants in display order, starting below the given parent."""
        if parent is None:
            parent = self.tree.invisibleRootItem()
        for index in range(parent.childCount()):
            child = parent.child(index)
            yield child
            yield from self._tree_items(child)

    def _visit(self, function, parent=None):
        for item in self._tree_items(parent):
            function(item)

    def _init_tree_toolbar(self, layout):
        self.header_widget = TreeHeaderWidget(self)
        self.header_widget.set_groups(self._load_toolbar_groups())
        self.header_widget.layout_changed.connect(self._save_toolbar_layout)
        self.header_layout = self.header_widget.header_layout
        layout.addWidget(self.header_widget)

    def _change_sort_mode(self, mode):
        if self.sort_mode == "default" and mode != "default":
            for tree in self._file_views:
                if isinstance(tree, QTreeWidget):
                    parents = [tree.invisibleRootItem()]
                    while parents:
                        parent = parents.pop()
                        for index in range(parent.childCount()):
                            item = parent.child(index)
                            if isinstance(item, FileTreeItem):
                                item.default_order = index
                                parents.append(item)
        self.sort_mode = mode
        self._apply_file_sort()

    def _apply_file_sort(self):
        for tree in self._file_views:
            if isinstance(tree, QTreeWidget):
                self._sort_file_items(tree, restore_default=True)

    def _item_activity(self, item):
        if item.sort_activity is not None:
            return item.sort_activity
        return path_activity(item.sort_path) if item.sort_path is not None else NO_ACTIVITY

    def _sort_file_items(self, tree, *, restore_default=False):
        mode = self.sort_mode
        if mode == "default" and not restore_default:
            return
        date_index = {"created": 0, "updated": 1}.get(mode)

        def visit(parent):
            activity = NO_ACTIVITY
            for index in range(parent.childCount()):
                item = parent.child(index)
                if not isinstance(item, FileTreeItem):
                    continue
                children = visit(item)
                if mode == "default":
                    item.sort_key = (item.default_order,)
                    continue
                item_activity = NO_ACTIVITY
                if date_index is not None:
                    item_activity = latest(self._item_activity(item), children)
                    activity = latest(activity, item_activity)
                date_key = () if date_index is None else (-item_activity[date_index],)
                name = item.text(0)
                item.sort_key = (not item.sort_folder, *date_key, name.casefold(), name, item.default_order)
            return activity

        visit(tree.invisibleRootItem())
        tree.sortItems(0, Qt.SortOrder.AscendingOrder)

    def _connect_file_tree(self, tree):
        tree.setProperty("thetaFileTree", True)
        self._file_views.add(tree)
        if self._active_file_view is None:
            self._active_file_view = tree
        tree.installEventFilter(self)
        if isinstance(tree, QTreeWidget):
            tree.itemExpanded.connect(self._follow_folder_chain)
            tree.itemSelectionChanged.connect(lambda: self._file_selection_changed(tree))
        else:
            tree.selectionModel().selectionChanged.connect(lambda: self._file_selection_changed(tree))
        tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tree.customContextMenuRequested.connect(lambda position: self._context_menu(position, tree))

    @contextmanager
    def _without_folder_following(self):
        previous = self._following_folders
        self._following_folders = True
        try:
            yield
        finally:
            self._following_folders = previous

    def expand_all(self):
        with self._without_folder_following():
            super().expand_all()

    @staticmethod
    def _only_folder(folders):
        first = next(folders, None)
        return first if next(folders, None) is None else None

    def _follow_folder_chain(self, folder):
        if self._following_folders:
            return
        with self._without_folder_following():
            while isinstance(folder, FileTreeItem) and folder.sort_folder:
                children = (folder.child(i) for i in range(folder.childCount()))
                folder = self._only_folder(child for child in children
                                           if isinstance(child, FileTreeItem) and child.sort_folder
                                           and not child.isHidden())
                if folder is None or (folder.sort_path is not None and folder.sort_path.is_symlink()):
                    break
                folder.setExpanded(True)

    @staticmethod
    def _selected_items(tree):
        if tree is None:
            return []
        if isinstance(tree, QTreeWidget):
            return tree.selectedItems()
        return tree.selectionModel().selectedRows(0)

    def _file_selection_changed(self, tree):
        if self._selected_items(tree):
            self._active_file_view = tree
        self._update_delete_action()

    def eventFilter(self, obj, event):
        if obj in self._file_views:
            if event.type() == event.Type.FocusIn:
                self._active_file_view = obj
                self._update_delete_action()
            elif (self.delete_toolbar_group is not None and event.type() == event.Type.KeyPress
                  and event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)):
                self._delete_from_view(obj)
                return True
        return super().eventFilter(obj, event)

    def _update_delete_action(self):
        items = self._selected_items(self._active_file_view)
        self.btn_delete.setEnabled(self.delete_toolbar_group is not None and bool(self.deletion_targets(items)))
        entries = self._archive_entries(items)
        self.btn_add_to_archive.setEnabled(bool(entries))
        if entries:
            action = self._archive_label(entries)
            self.btn_add_to_archive.setToolTip(action)
            self.btn_add_to_archive.setAccessibleName(action)

    def _request_delete(self):
        self._delete_from_view(self._active_file_view)

    def _delete_from_view(self, tree):
        targets = self.deletion_targets(self._selected_items(tree)) if self.delete_toolbar_group is not None else []
        if targets:
            self._prompt_delete_targets(targets)

    def _archive_path(self):
        workspace = getattr(self.window(), "workspace_paths", None)
        return self.archive_directory or (workspace.knowledge_archive if workspace is not None else None)

    def archive_entries(self, items):
        """Return moves for editable items or (name, writer) pairs for exported copies."""
        return []

    @staticmethod
    def archive_file_entry(path, *, move=True):
        """Build an archive entry from a path for filetree implementations."""
        return move_entry(path) if move else copy_entry(path)

    def _archive_entries(self, items):
        if items and self.archive_toolbar_group is not None and self._archive_path() is not None:
            return self.archive_entries(items)
        return []

    def _request_archive(self):
        self._save_archive(self._archive_entries(self._selected_items(self._active_file_view)))

    def _save_archive(self, entries):
        if not entries or not (entries := self._prepare_archive(entries)):
            return
        directory = self._archive_path()
        window = self.window()
        submit = getattr(getattr(window, "backend", None), "save_to_knowledge_archive", None)
        if submit is not None:
            submit(directory, entries, self._archive_finished)
        else:
            from src.app.services.knowledge_archive import save_entries

            try:
                result = save_entries(directory, entries)
            except OSError as exc:
                self._archive_finished(None, str(exc))
            else:
                self._archive_finished(result, None)

    def _archive_finished(self, result, error):
        saved, errors = result if result is not None else ([], [error])
        window = self.window()
        if saved:
            sources = tuple(path for item in saved for path in original_paths(item))
            if sources:
                self._archive_sources_removed(sources)
            panel = getattr(window, "knowledge_panel", None)
            if panel is not None:
                panel.refresh_archive()
            if hasattr(window, "statusBar"):
                message = ("Added to Knowledge Base Archive" if len(saved) == 1
                           else f"Added {len(saved)} items to Knowledge Base Archive")
                window.statusBar().showMessage(message, 5000)
        if errors:
            QMessageBox.warning(self, "Could not archive items", "\n".join(errors))

    def _prepare_archive(self, entries):
        return entries

    def _archive_sources_removed(self, sources):
        pass

    @staticmethod
    def _archive_label(entries):
        moves = sum(isinstance(entry, ArchiveMove) for entry in entries)
        if moves == len(entries):
            return "Add to Archive"
        if moves:
            return "Archive items and save protected copies"
        return "Save a copy to Archive"

    def _add_context_actions(self, menu, item, items):
        pass

    def build_context_menu(self, item, tree=None):
        tree = self._active_file_view if tree is None else tree
        menu = QMenu(tree)
        selected = self._selected_items(tree)
        items = selected if item in selected else [item]
        self._add_context_actions(menu, item, items)
        entries = self._archive_entries(items)
        targets = self.deletion_targets(items) if self.delete_toolbar_group is not None else []
        if entries or targets:
            if menu.actions():
                menu.addSeparator()
        if entries:
            menu.addAction(self.btn_add_to_archive.icon(), self._archive_label(entries), lambda: self._save_archive(entries))
        if targets:
            menu.addAction(self.btn_delete.icon(), "Delete…", lambda: self._prompt_delete_targets(targets))
        if menu.actions():
            return menu
        menu.deleteLater()
        return None

    def _context_menu(self, position, tree=None):
        tree = self._active_file_view if tree is None else tree
        item_widget = isinstance(tree, QTreeWidget)
        item = tree.itemAt(position) if item_widget else tree.indexAt(position)
        if item is None or (not item_widget and not item.isValid()):
            return
        menu = self.build_context_menu(item, tree)
        if menu is not None:
            self._active_file_view = tree
            if item not in self._selected_items(tree):
                (tree.setCurrentItem if item_widget else tree.setCurrentIndex)(item)
            self._update_delete_action()
            menu.exec(tree.viewport().mapToGlobal(position))
            menu.deleteLater()

