"""Discussion experiments, saved runs, figures and LaTeX documents, using the shared tree tools and Results catalog."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QLineEdit, QMenu, QMessageBox,
                             QTreeWidget, QVBoxLayout)

from src.app.artifact_links import file_link
from src.app.services.knowledge_archive import move_entry

from ..document_tabs import DocumentTree
from ..sidetabs import svg_icon
from ..tree_tools import (TOOL_ICON_COLORS, DraggableToolButton, FileTreeItem, FileTreeWidget, GroupItemDelegate,
                          folder_icon, group_heading_font,
                          refresh_tool_icons, style_tool_button)
from . import latex, model

class DiscussionTree(FileTreeWidget):
    """Experiment tree with figure and LaTeX document leaves.

    ``figure_selected`` carries the selected figure file, or None when the selection is not a
    figure; ``document_selected`` does the same for ``.tex`` documents and follows it.
    ``experiment_selected`` carries the experiment of the selection ("" for a group or folder).
    Documents sit beside figures, or directly under a group or folder, or at the top level for
    the whole workspace.

    Figure and document leaves have a context menu, F2 and Delete shortcuts.
    Every node offers **New report** and **New presentation**, as does the toolbar's new-document
    button for the selection. ``rename_requested`` asks the panel to rename a leaf;
    ``about_to_modify`` is emitted before a leaf's files change, so pending text is saved first.
    """

    figure_selected = pyqtSignal(object)
    document_selected = pyqtSignal(object)
    experiment_selected = pyqtSignal(str)
    rename_requested = pyqtSignal(object)
    about_to_modify = pyqtSignal(object)
    refresh_requested = pyqtSignal()
    populated = pyqtSignal()

    mode = "discussion"

    def __init__(self, paths, parent=None, settings_manager=None):
        super().__init__(parent)
        self.paths = paths
        self.settings_manager = settings_manager
        self.runs = []
        self._init_ui()
        self.populate()

    # ── Toolbar ──────────────────────────────────────────────────────────────

    def _tool_button(self, icon_name, tooltip, button_id):
        button = style_tool_button(DraggableToolButton(button_id), icon_name, tooltip)
        return button

    def _toolbar_groups(self):
        return {
            "row1_left": [self.btn_refresh, self.btn_collapse, self.btn_expand, self.btn_search],
            "row1_right": [self.btn_new_document],
            "row2_left": [],
            "row2_right": [],
        }

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.btn_refresh = self._tool_button("reload", "Reload experiments, runs and figures from disk", "reload")
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_collapse = self._tool_button("collapse_all", "Collapse all folders in the tree", "collapse_all")
        self.btn_collapse.clicked.connect(self.collapse_all)
        self.btn_expand = self._tool_button("expand_all", "Expand all folders in the tree", "expand_all")
        self.btn_expand.clicked.connect(self.expand_all)
        self.btn_search = self._tool_button("search", "Search Discussion", "search")
        self.btn_new_document = self._tool_button("new_file", "New LaTeX report or presentation", "new_document")
        self.btn_new_document.clicked.connect(self._new_document_menu)

        style_tool_button(self.btn_sort, "filter", "Sort and filter Discussion files")
        self.sort_menu.setAccessibleName(self.btn_sort.accessibleName())
        self.sort_menu.setStyleSheet("""
            QMenu::item { padding: 4px 30px 4px 12px; }
            QMenu::indicator { subcontrol-origin: padding; subcontrol-position: right center; right: 10px; }
        """)
        self.sort_menu.addSeparator()
        self.file_type_actions = {}
        for kind, title in (("document", "LaTeX"), ("figure", "Figure")):
            action = self.sort_menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(True)
            action.toggled.connect(lambda: self.filter_tree(self.search.text()))
            self.file_type_actions[kind] = action

        self._init_tree_toolbar(layout)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search Discussion…")
        self.search.textChanged.connect(self.filter_tree)
        self.watch_search()
        layout.addWidget(self.search)

        self.tree = DocumentTree()
        self.tree.setHeaderHidden(True)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.itemClicked.connect(self._toggle_folder)
        self.tree.setIndentation(20)
        self.tree.setItemDelegate(GroupItemDelegate(self.tree))
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.currentItemChanged.connect(self._current_changed)
        self._connect_file_tree(self.tree)
        shortcut = QShortcut(QKeySequence(Qt.Key.Key_F2), self.tree)
        shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        shortcut.activated.connect(self._rename_selected)
        layout.addWidget(self.tree, 1)

    def _toggle_folder(self, item, _column):
        if item.sort_folder:
            item.setExpanded(not item.isExpanded())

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

    def _expanded(self) -> set[str]:
        expanded = set()
        self._visit(lambda item: expanded.add(item.data(0, Qt.ItemDataRole.UserRole)["rel"])
                    if item.isExpanded() else None)
        return expanded

    def _set_icon(self, item, data):
        kind = data.get("type")
        if kind in ("folder", "experiment", "run"):
            item.setIcon(0, folder_icon())
        elif kind == "figure":
            item.setIcon(0, svg_icon("plots", TOOL_ICON_COLORS))
        elif kind == "document":
            item.setIcon(0, svg_icon("file", TOOL_ICON_COLORS))
        else:
            item.setIcon(0, QIcon())

    def _item(self, text, data):
        item = FileTreeItem([text], folder=data["type"] not in ("figure", "document"),
                            path=Path(data["path"]) if "path" in data else None)
        item.setData(0, Qt.ItemDataRole.UserRole, data)
        item.setToolTip(0, data["rel"])
        self._set_icon(item, data)
        if data.get("is_group"):
            font = group_heading_font(self.tree.font())
            item.setFont(0, font)
            item.setData(0, Qt.ItemDataRole.FontRole, font)
        return item

    def populate(self, select: Path | None = None):
        """Rebuild from disk, keeping expansion and selection (or selecting ``select``)."""
        first = self.tree.topLevelItemCount() == 0
        expanded = self._expanded()
        current = select or self._figure_at(self.tree.currentItem()) or self._data().get("rel")
        blocked = self.tree.blockSignals(True)
        try:
            self.tree.clear()
            for node in model.experiment_tree(self.paths, self.runs):
                self._add_node(self.tree.invisibleRootItem(), node)
            self._add_documents(self.tree.invisibleRootItem(), "")
            self._sort_file_items(self.tree)
            self._visit(lambda item: item.setExpanded(
                item.data(0, Qt.ItemDataRole.UserRole)["rel"] in expanded
                or (first and bool(item.data(0, Qt.ItemDataRole.UserRole).get("is_group")))))
            if self.search.text() or any(not action.isChecked() for action in self.file_type_actions.values()):
                self.filter_tree(self.search.text())
        finally:
            self.tree.blockSignals(blocked)
        item = self._find(current) if current else None
        if item is not None:
            if select is not None:
                self._reveal_item(item)
            self.tree.setCurrentItem(item)  # emits the selection again
        elif current:
            self._current_changed(None, True)  # the selection is gone
        self._update_delete_action()
        self.populated.emit()

    def set_runs(self, entries):
        """Use the same catalog entries and saved-run identities as Results."""
        self.runs = list(entries)
        self.populate()

    def refresh(self):
        self.populate()
        self.refresh_requested.emit()

    def _add_node(self, parent, node):
        data = {"type": node.kind, "rel": node.rel, "is_group": node.kind == "group"}
        item = self._item(node.name, data)
        for child in node.children:
            self._add_node(item, child)
        self._add_documents(item, node.rel)
        if node.kind in ("experiment", "run"):
            for path in model.figures(self.paths, node.rel):
                figure = self._item(path.stem, {"type": "figure", "rel": f"{node.rel}/{path.stem}",
                                                "path": str(path), "experiment": node.rel})
                item.addChild(figure)
        if item.childCount():
            parent.addChild(item)

    def _add_documents(self, item, rel):
        for path in latex.documents(self.paths, rel):
            name = f"{rel}/{path.name}" if rel else path.name
            item.addChild(self._item(path.stem, {"type": "document", "rel": name, "path": str(path),
                                                 "experiment": rel}))

    def _find(self, target):
        """The item of a figure path, or of a group, folder or experiment rel."""
        found = []
        key = ("path", str(target)) if isinstance(target, Path) else ("rel", str(target))

        def check(item):
            data = item.data(0, Qt.ItemDataRole.UserRole) or {}
            if not found and data.get(key[0]) == key[1] and (key[0] == "path"
                                                             or data.get("type") not in ("figure", "document")):
                found.append(item)

        self._visit(check)
        return found[0] if found else None

    def filter_tree(self, text):
        query = text.strip().casefold()
        enabled_types = {kind for kind, action in self.file_type_actions.items() if action.isChecked()}
        restrict_types = len(enabled_types) != len(self.file_type_actions)

        def match(item):
            data = item.data(0, Qt.ItemDataRole.UserRole) or {}
            kind = data.get("type")
            matches_text = query in item.text(0).casefold() or query in data.get("rel", "").casefold()
            if kind in self.file_type_actions:
                visible = kind in enabled_types and matches_text
            else:
                children = [match(item.child(i)) for i in range(item.childCount())]
                visible = any(children) or (not restrict_types and matches_text)
                if visible and (query or restrict_types):
                    item.setExpanded(True)
            item.setHidden(not visible)
            return visible

        with self._without_folder_following():
            for index in range(self.tree.topLevelItemCount()):
                match(self.tree.topLevelItem(index))
        self._update_delete_action()

    # ── Selection ────────────────────────────────────────────────────────────

    def _data(self):
        item = self.tree.currentItem()
        return (item.data(0, Qt.ItemDataRole.UserRole) or {}) if item is not None else {}

    def selected_figure(self) -> Path | None:
        data = self._data()
        return Path(data["path"]) if data.get("type") == "figure" else None

    def selected_document(self) -> Path | None:
        data = self._data()
        return Path(data["path"]) if data.get("type") == "document" else None

    def selected_experiment(self) -> str:
        data = self._data()
        if data.get("type") == "figure":
            return data["experiment"]
        return data["rel"] if data.get("type") in ("experiment", "run") else ""

    def selected_node(self) -> str:
        """The tree node new documents go to: the selection's folder, or the top level ("")."""
        data = self._data()
        if data.get("type") in ("figure", "document"):
            return data["experiment"]
        return data.get("rel", "")

    def select_document(self, path: Path):
        self.select_figure(path)

    def select_figure(self, path: Path):
        item = self._find(Path(path))
        if item is not None:
            self._reveal_item(item)
            self.tree.setCurrentItem(item)

    @staticmethod
    def breadcrumb_openable(item):
        data = item.data(0, Qt.ItemDataRole.UserRole) or {}
        return data.get("type") in ("experiment", "run", "figure", "document")

    def open_breadcrumb_item(self, item):
        self._reveal_item(item)
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)

    def _reveal_item(self, item):
        if item.isHidden():
            kind = item.data(0, Qt.ItemDataRole.UserRole)["type"]
            if kind in self.file_type_actions:
                self.file_type_actions[kind].setChecked(True)
            if item.isHidden():
                self.search.clear()
        parent = item.parent()
        while parent is not None:
            parent.setExpanded(True)
            parent = parent.parent()

    def _current_changed(self, current, previous):
        if previous is None and current is None:
            return
        self.experiment_selected.emit(self.selected_experiment())
        self.figure_selected.emit(self.selected_figure())
        self.document_selected.emit(self.selected_document())

    # ── Adding figures ───────────────────────────────────────────────────────

    def add_figure(self, experiment: str, capability: str) -> Path:
        path = model.create_figure(self.paths, experiment, capability)
        self.populate(select=path)
        return path

    # ── Documents ────────────────────────────────────────────────────────────

    def add_document(self, rel: str, template: str) -> Path:
        path = latex.create_document(self.paths, rel, template)
        self.populate(select=path)
        return path

    def _new_document(self, rel, template):
        try:
            self.add_document(rel, template)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "New document", str(exc))

    def _add_new_document_actions(self, menu, rel):
        where = f" in {rel.split('/')[-1]}" if rel else ""
        for template, label in latex.TEMPLATES.items():
            menu.addAction(f"New {label.lower()}{where}", lambda t=template: self._new_document(rel, t))

    def _new_document_menu(self):
        menu = QMenu(self)
        self._add_new_document_actions(menu, self.selected_node())
        button = self.btn_new_document
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        menu.deleteLater()

    # ── Managing figures and documents ───────────────────────────────────────

    def _figure_at(self, item) -> Path | None:
        """The figure or document file of a leaf."""
        data = (item.data(0, Qt.ItemDataRole.UserRole) or {}) if item is not None else {}
        return Path(data["path"]) if data.get("type") in ("figure", "document") else None

    def _add_context_actions(self, menu, item, _items):
        path = self._figure_at(item)
        if path is not None:
            menu.addAction("Rename…", lambda: self.rename_requested.emit(path))
            menu.addAction("Duplicate", lambda: self.duplicate_figure(path))
            try:
                link = file_link(self.paths, "report" if path.suffix == latex.SUFFIX else "figure", path)
            except (KeyError, OSError, ValueError, RuntimeError):
                return
            menu.addAction("Copy Theta Link", lambda: QApplication.clipboard().setText(link.url()))
            return
        data = item.data(0, Qt.ItemDataRole.UserRole) or {}
        self._add_new_document_actions(menu, data.get("rel", ""))

    def deletion_targets(self, items):
        if not items:
            return []
        item = items[0]  # Discussion uses single selection.
        path = self._figure_at(item)
        if path is not None:
            return [(None, [path])]

        paths = []

        def collect(child):
            path = self._figure_at(child)
            if path is not None:
                paths.append(path)

        self._visit(collect, item)
        if not paths:
            return []
        folder = item.data(0, Qt.ItemDataRole.UserRole)["rel"]
        return [(folder, paths)]

    def _prompt_delete_targets(self, targets):
        folder, paths = targets[0]
        if folder is None:
            self.prompt_delete(paths[0])
            return
        count = len(paths)
        documents = sum(path.suffix == latex.SUFFIX for path in paths)
        parts = [f"{n} {noun}{'' if n == 1 else 's'}" for n, noun in
                 ((count - documents, "figure"), (documents, "document")) if n]
        answer = QMessageBox.question(
            self, "Delete discussion folder",
            f"Delete '{folder}' and all {' and '.join(parts)} and associated discussion text inside it?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        errors = self._delete_figures(paths)
        if errors:
            QMessageBox.warning(self, "Delete failed", "\n".join(f"{path.name}: {error}" for path, error in errors))

    def archive_entries(self, items):
        return [move_entry(path) for _, paths in self.deletion_targets(items) for path in paths]

    def _prepare_archive(self, entries):
        moves = []
        for entry in entries:
            path = entry.sources[0]
            self.about_to_modify.emit(path)
            sidecar = model.discussion_path(path)
            moves.append(move_entry(path, sidecar) if path.suffix != latex.SUFFIX and sidecar.is_file() else entry)
        return moves

    def _archive_sources_removed(self, sources):
        self.populate()

    def _rename_selected(self):
        path = self._figure_at(self.tree.currentItem())
        if path is not None:
            self.rename_requested.emit(path)

    def duplicate_figure(self, path: Path) -> Path:
        self.about_to_modify.emit(Path(path))
        path = Path(path)
        copy = latex.duplicate_document(path) if path.suffix == latex.SUFFIX else model.duplicate_figure(path)
        self.populate(select=copy)
        return copy

    def prompt_delete(self, path: Path) -> bool:
        path = Path(path)
        if path.suffix == latex.SUFFIX:
            title, text = "Delete document", f"Delete the document '{path.stem}'?"
        else:
            extra = " and its discussion" if model.discussion_path(path).is_file() else ""
            title, text = "Delete figure", f"Delete the figure '{path.stem}'{extra}?"
        answer = QMessageBox.question(
            self, title, text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return False
        try:
            self.delete_figure(path)
        except OSError as exc:
            QMessageBox.warning(self, "Delete failed", str(exc))
            return False
        return True

    def delete_figure(self, path: Path):
        errors = self._delete_figures([Path(path)])
        if errors:
            raise errors[0][1]

    def _delete_figures(self, paths: list[Path]) -> list[tuple[Path, OSError]]:
        errors = []
        selected = self._figure_at(self.tree.currentItem())
        for path in paths:
            self.about_to_modify.emit(path)
            try:
                if path.suffix == latex.SUFFIX:
                    latex.delete_document(self.paths, path)
                else:
                    model.delete_figure(path)
            except OSError as exc:
                errors.append((path, exc))
        if selected is not None and selected in paths and not selected.is_file():
            item = self._find(selected)
            parent = item.parent() if item is not None else None
            if parent is not None:
                self.tree.setCurrentItem(parent)
        self.populate()
        return errors
