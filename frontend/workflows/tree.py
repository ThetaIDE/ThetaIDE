"""The Workflows panel's filetree: the workspace's saved workflows by group, on the shared tree tools."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QAbstractItemView, QLineEdit, QMessageBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from src.app.services.knowledge_archive import move_entry

from ..sidetabs import svg_icon
from ..tree_tools import (TOOL_ICON_COLORS, DraggableToolButton, FileTreeItem, FileTreeWidget, GroupItemDelegate,
                          group_heading_font, refresh_tool_icons, style_tool_button)


def workflow_id(directory: Path, path: Path) -> str:
    """A saved workflow's identity: its path below the workflow folder, without ``.yaml``."""
    return Path(path).relative_to(directory).with_suffix("").as_posix()


class WorkflowTree(FileTreeWidget):
    """Saved workflows, ``<workspace config>/workflow/<group>/<name>.yaml``, under their group.

    Selecting a workflow emits ``file_selected`` with its path. The header holds the diagram's
    commands: ``btn_new``, ``btn_add_node``, ``btn_zoom_fit`` and ``btn_run``, which the panel connects.
    """

    file_selected = pyqtSignal(object)
    paths_archived = pyqtSignal(object)

    mode = "workflows"
    delete_toolbar_group = "row2_right"

    def __init__(self, directory: Path, parent=None, settings_manager=None):
        super().__init__(parent)
        self.directory = Path(directory)
        self.settings_manager = settings_manager
        self._init_ui()
        self.populate()

    # ── Toolbar ──────────────────────────────────────────────────────────────

    def _tool_button(self, icon_name, tooltip, button_id):
        return style_tool_button(DraggableToolButton(button_id), icon_name, tooltip)

    def _toolbar_groups(self):
        return {
            "row1_left": [self.btn_refresh, self.btn_collapse, self.btn_expand, self.btn_search],
            "row1_right": [self.btn_run],
            "row2_left": [self.btn_new, self.btn_add_node, self.btn_zoom_fit],
            "row2_right": [],
        }

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.btn_refresh = self._tool_button("reload", "Reload saved workflows from disk", "reload")
        self.btn_refresh.clicked.connect(lambda: self.populate())
        self.btn_collapse = self._tool_button("collapse_all", "Collapse all groups in the tree", "collapse_all")
        self.btn_collapse.clicked.connect(self.collapse_all)
        self.btn_expand = self._tool_button("expand_all", "Expand all groups in the tree", "expand_all")
        self.btn_expand.clicked.connect(self.expand_all)
        self.btn_search = self._tool_button("search", "Filter workflows", "search")
        self.btn_new = self._tool_button("new_file", "Start a new workflow", "new_workflow")
        self.btn_add_node = self._tool_button("plus", "Add an experiment or plot node to the diagram", "add_node")
        self.btn_zoom_fit = self._tool_button("zoom_fit", "Fit all nodes in view", "zoom_fit")
        self.btn_run = self._tool_button("launch", "Queue the workflow", "run")
        self.btn_run.setEnabled(False)
        self.btn_run.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)

        self._init_tree_toolbar(layout)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter workflows…")
        self.search.textChanged.connect(self.filter_tree)
        self.watch_search()
        layout.addWidget(self.search)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(20)
        self.tree.setItemDelegate(GroupItemDelegate(self.tree))
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.currentItemChanged.connect(self._current_changed)
        self._connect_file_tree(self.tree)
        layout.addWidget(self.tree, 1)

    def refresh_icons(self):
        refresh_tool_icons(self)
        self.header_widget.update()
        self._visit(lambda item: self._set_icon(item, item.data(0, Qt.ItemDataRole.UserRole) or {}))

    # ── Contents ─────────────────────────────────────────────────────────────

    def _visit(self, function, parent=None):
        parent = parent or self.tree.invisibleRootItem()
        for index in range(parent.childCount()):
            child = parent.child(index)
            function(child)
            self._visit(function, child)

    def _set_icon(self, item, data):
        item.setIcon(0, svg_icon("workflow", TOOL_ICON_COLORS) if data.get("type") == "file" else QIcon())

    def _item(self, text, data, tooltip=""):
        item = FileTreeItem([text], folder=data["type"] == "group",
                            path=Path(data["path"]) if "path" in data else None)
        item.setData(0, Qt.ItemDataRole.UserRole, data)
        if tooltip:
            item.setToolTip(0, tooltip)
        self._set_icon(item, data)
        if data.get("is_group"):
            font = group_heading_font(self.tree.font())
            item.setFont(0, font)
            item.setData(0, Qt.ItemDataRole.FontRole, font)
        return item

    def saved_files(self) -> list[Path]:
        if not self.directory.is_dir():
            return []
        return sorted((p for p in self.directory.rglob("*.yaml")
                       if not any(part.startswith(".") for part in p.relative_to(self.directory).parts)),
                      key=lambda p: workflow_id(self.directory, p).lower())

    def populate(self, select: Path | None = None):
        """Rebuild from disk, keeping expansion and the selection (or selecting ``select``) without loading it."""
        first = self.tree.topLevelItemCount() == 0
        collapsed = set()
        self._visit(lambda item: collapsed.add(item.data(0, Qt.ItemDataRole.UserRole).get("rel"))
                    if item.childCount() and not item.isExpanded() else None)
        current = Path(select) if select is not None else self._key(self.tree.currentItem())
        blocked = self.tree.blockSignals(True)
        try:
            self.tree.clear()
            folders: dict[str, QTreeWidgetItem] = {}
            for path in self.saved_files():
                parts = workflow_id(self.directory, path).split("/")
                parent = self.tree.invisibleRootItem()
                for depth in range(len(parts) - 1):
                    rel = "/".join(parts[:depth + 1])
                    if rel not in folders:
                        folders[rel] = self._item(parts[depth], {"type": "group", "rel": rel, "is_group": depth == 0})
                        parent.addChild(folders[rel])
                    parent = folders[rel]
                parent.addChild(self._item(path.stem, {"type": "file", "path": str(path)}, str(path)))
            self._sort_file_items(self.tree)
            for rel, item in folders.items():
                item.setExpanded(first or rel not in collapsed)
            if self.search.text():
                self.filter_tree(self.search.text())
            item = self._find(current) if current is not None else None
            if item is not None:
                self.tree.setCurrentItem(item)
        finally:
            self.tree.blockSignals(blocked)
        self._update_delete_action()

    @staticmethod
    def _key(item):
        data = (item.data(0, Qt.ItemDataRole.UserRole) or {}) if item is not None else {}
        return Path(data["path"]) if data.get("type") == "file" else None

    def _find(self, key):
        found = []
        self._visit(lambda item: found.append(item) if not found and self._key(item) == key else None)
        return found[0] if found else None

    def select(self, path: Path | None):
        """Mark a saved workflow as the loaded one, without loading it again."""
        item = self._find(Path(path)) if path is not None else None
        blocked = self.tree.blockSignals(True)
        try:
            self.tree.setCurrentItem(item)
        finally:
            self.tree.blockSignals(blocked)
        self._update_delete_action()

    @staticmethod
    def breadcrumb_openable(item):
        return WorkflowTree._key(item) is not None

    def open_breadcrumb_item(self, item):
        from ..breadcrumbs import reveal_tree_item

        if item.isHidden():
            self.search.clear()
        reveal_tree_item(self.tree, item)

    def filter_tree(self, text):
        query = text.strip().lower()

        def visit(item) -> bool:
            if item.childCount():
                visible = sum(visit(item.child(i)) for i in range(item.childCount())) > 0
                item.setHidden(bool(query) and not visible)
                if query and visible:
                    item.setExpanded(True)
                return visible
            shown = not query or query in item.text(0).lower()
            item.setHidden(not shown)
            return shown

        root = self.tree.invisibleRootItem()
        for index in range(root.childCount()):
            visit(root.child(index))
        self._update_delete_action()

    def _current_changed(self, current, _previous):
        key = self._key(current)
        if key is not None:
            self.file_selected.emit(key)

    # ── Deleting saved workflows ─────────────────────────────────────────────

    def _add_context_actions(self, menu, item, _items):
        pass

    def deletion_targets(self, items):
        key = self._key(items[0]) if items else None
        return [key] if key is not None else []

    def archive_entries(self, items):
        paths = [self._key(item) or self.directory / item.data(0, Qt.ItemDataRole.UserRole)["rel"]
                 for item in items]
        return [move_entry(path) for path in paths if path.exists()]

    def _archive_sources_removed(self, sources):
        self.populate()
        self.paths_archived.emit(sources)

    def _prompt_delete_targets(self, targets):
        path = targets[0]
        answer = QMessageBox.question(
            self, "Delete workflow", f"Delete the saved workflow '{workflow_id(self.directory, path)}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            path.unlink()
        except OSError as exc:
            QMessageBox.warning(self, "Delete failed", str(exc))
        self.populate()
