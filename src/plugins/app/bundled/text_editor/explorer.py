"""Native, lazy filesystem views for the editor and its related component files."""

from __future__ import annotations

import os
from pathlib import Path

from PyQt6.QtCore import QDir, QFile, QObject, QSize, QSortFilterProxyModel, Qt, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QLabel,
    QMessageBox,
    QSizePolicy,
    QSplitter,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

try:  # QFileSystemModel moved to QtGui in newer Qt 6 releases.
    from PyQt6.QtGui import QFileSystemModel
except ImportError:
    from PyQt6.QtWidgets import QFileSystemModel

from src.app.api.desktop import (
    NO_ACTIVITY,
    BreadcrumbChoice,
    DraggableToolButton,
    FileTreeWidget,
    current_theme,
    directory_activity,
    invalidate_activity,
    latest,
    path_activity,
    refresh_tool_icons,
    style_tool_button,
    svg_icon,
)

_GENERATED_DIRECTORIES = {"__pycache__", ".git", ".venv", "venv", "node_modules", ".pytest_cache", ".mypy_cache", ".ruff_cache"}


class _ActivityScan(QObject):
    finished = pyqtSignal(object, object, object, object)


def _editor_activity(root, related, cache):
    def include(path, folder):
        return not folder or path.name not in _GENERATED_DIRECTORIES

    directory_activity(root, include, cache)
    related_activity = {}
    for path in related:
        try:
            folder = path.is_dir()
        except OSError:
            continue
        if folder:
            dates = directory_activity(path, include, cache)
            related_activity.update((child, activity) for child, activity in cache.items()
                                    if child.is_relative_to(path))
        else:
            dates = cache[path] if path in cache else path_activity(path)
            cache[path] = dates
        for ancestor in (path, *path.parents):
            related_activity[ancestor] = latest(related_activity.get(ancestor, NO_ACTIVITY), dates)
    return cache, related_activity


class _ScopeFilter(QSortFilterProxyModel):
    """Filter cached Qt filesystem entries without traversing directories ourselves."""

    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.setSourceModel(source)
        self.owned: tuple[Path, ...] | None = None
        self.anchor: Path | None = None
        self.date_index = None
        self.activity = {}
        self.refresh_icons()
        self.sort(0)

    def refresh_icons(self):
        colors = {(QIcon.Mode.Normal, QIcon.State.Off): "muted",
                  (QIcon.Mode.Selected, QIcon.State.Off): "text"}
        self._folder_icon = svg_icon("folder", colors, size=16)
        self._file_icon = svg_icon("file", colors, size=16)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DecorationRole and index.column() == 0:
            return self._folder_icon if self.sourceModel().isDir(self.mapToSource(index)) else self._file_icon
        return super().data(index, role)

    def lessThan(self, left, right):
        model = self.sourceModel()
        left_dir, right_dir = model.isDir(left), model.isDir(right)
        if left_dir != right_dir:
            return left_dir
        if self.date_index is not None:
            left_date = self.activity.get(model.filePath(left), NO_ACTIVITY)[self.date_index]
            right_date = self.activity.get(model.filePath(right), NO_ACTIVITY)[self.date_index]
            if left_date != right_date:
                return left_date > right_date
        return model.fileName(left).casefold() < model.fileName(right).casefold()

    def set_activity(self, date_index, activity):
        self.date_index = date_index
        self.activity = activity
        self.invalidate()

    def set_owned_paths(self, paths):
        self.owned = tuple(paths)
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        model = self.sourceModel()
        index = model.index(row, 0, parent)
        path = Path(model.filePath(index))
        if path.name in _GENERATED_DIRECTORIES and model.isDir(index):
            if self.owned is None and not (self.anchor and self.anchor.is_relative_to(path)):
                return False
        if self.owned is None:
            return True
        return any(path == owned or path.is_relative_to(owned) or owned.is_relative_to(path) for owned in self.owned)


class FileExplorer(FileTreeWidget):
    fileActivated = pyqtSignal(object)
    pathTrashed = pyqtSignal(object)
    openFolderRequested = pyqtSignal()
    rootChanged = pyqtSignal()
    actionRequested = pyqtSignal(str)
    toggleRequested = pyqtSignal()
    delete_toolbar_group = "row2_right"
    archive_toolbar_group = "row2_right"

    def __init__(self, parent=None, settings_manager=None, *, is_managed=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.is_managed = is_managed
        self.mode = "text_editor"
        self._expanded_toolbar_groups = None
        self.setObjectName("editorFileExplorer")
        self.root: Path | None = None
        self._related_paths: tuple[Path, ...] = ()
        self._owned_paths: tuple[Path, ...] = ()
        self._pending_path: Path | None = None
        self.file_model = QFileSystemModel(self)
        self.file_model.setReadOnly(True)
        self.file_model.setOption(QFileSystemModel.Option.DontUseCustomDirectoryIcons, True)
        self.file_model.setFilter(QDir.Filter.AllDirs | QDir.Filter.Files | QDir.Filter.Hidden | QDir.Filter.NoDotAndDotDot)
        self.file_model.sort(0, Qt.SortOrder.AscendingOrder)
        self._loaded_directories = set()
        self.file_model.directoryLoaded.connect(self._directory_loaded)
        self._activity_cache = {}
        self._related_activity = {}
        self._activity_dirty = set()
        self._activity_reset = False
        self._activity_running = False
        self._activity_relay = _ActivityScan()
        self._activity_relay.finished.connect(self._activity_finished)
        self._activity_timer = QTimer(self)
        self._activity_timer.setSingleShot(True)
        self._activity_timer.setInterval(80)
        self._activity_timer.timeout.connect(self._scan_activity)
        self.file_model.rowsInserted.connect(self._changed_rows)
        self.file_model.rowsAboutToBeRemoved.connect(self._removing_rows)
        self.file_model.dataChanged.connect(self._changed_entry)
        self.source_filter = _ScopeFilter(self.file_model, self)
        self.related_filter = _ScopeFilter(self.file_model, self)
        self.related_filter.set_owned_paths(())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 6, 4)
        layout.setSpacing(6)
        self.action_buttons = {}
        for action, icon, title in (
            ("new", "new_file", "New document"),
            ("open", "file", "Open file…"),
            ("open_folder", "folder", "Open folder…"),
            ("up", "folder_up", "Go to parent folder"),
            ("save", "save", "Save"),
            ("save_as", "save_as", "Save as…"),
            ("toggle", "sidebar_collapse", "Collapse file tree"),
            ("undo", "undo", "Undo"),
            ("redo", "redo", "Redo"),
            ("find", "search", "Find / Replace"),
            ("wrap", "wrap", "Wrap lines"),
            ("collapse_all", "collapse_all", "Collapse folders"),
            ("recover", "reload", "Recover editor"),
        ):
            button = style_tool_button(DraggableToolButton(action), icon, title)
            self.action_buttons[action] = button
            if action not in ("wrap", "recover", "toggle", "collapse_all", "open_folder", "up"):
                button.clicked.connect(lambda _checked=False, a=action: self.actionRequested.emit(a))
        self.up_button = self.action_buttons["up"]
        self.up_button.setEnabled(False)
        self.up_button.clicked.connect(self.go_up)
        self.open_button = self.action_buttons["open_folder"]
        self.open_button.clicked.connect(self.openFolderRequested.emit)
        self.collapse_button = self.action_buttons["collapse_all"]
        self.collapse_button.clicked.connect(self.collapse_all)
        self.toggle_button = self.action_buttons["toggle"]
        self.toggle_button.clicked.connect(self.toggleRequested.emit)
        self.action_buttons["wrap"].setCheckable(True)
        self._init_tree_toolbar(layout)
        self.action_buttons["recover"].hide()
        self.empty_label = QLabel("Open a folder to browse files.")
        self.empty_label.setWordWrap(True)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.empty_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.empty_label)
        self.sections = QSplitter(Qt.Orientation.Vertical)
        layout.addWidget(self.sections, 1)
        source_section = QWidget()
        source_layout = QVBoxLayout(source_section)
        source_layout.setContentsMargins(0, 0, 0, 0)
        source_layout.setSpacing(4)
        self.root_label = QLabel()
        self.root_label.setObjectName("explorerRoot")
        self.root_label.setTextFormat(Qt.TextFormat.PlainText)
        self.root_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        source_layout.addWidget(self.root_label)
        self.source_tree = self._tree(self.source_filter)
        source_layout.addWidget(self.source_tree, 1)
        self.sections.addWidget(source_section)
        self.related_section = QWidget()
        related_layout = QVBoxLayout(self.related_section)
        related_layout.setContentsMargins(0, 6, 0, 0)
        related_layout.setSpacing(4)
        related_title = QLabel("RELATED FILES")
        related_title.setObjectName("explorerHeading")
        related_title.setToolTip("Owned profiles and assets outside this source folder; these open their actual installed files.")
        related_layout.addWidget(related_title)
        self.related_tree = self._tree(self.related_filter)
        related_layout.addWidget(self.related_tree, 1)
        self.sections.addWidget(self.related_section)
        self.sections.setSizes([400, 160])
        self.sections.hide()
        self.related_section.hide()
        self.apply_theme()

    def _toolbar_groups(self):
        buttons = self.action_buttons
        return {
            "row1_left": [buttons[action] for action in ("new", "open", "open_folder", "up", "save", "save_as")],
            "row1_right": [buttons["toggle"]],
            "row2_left": [buttons[action] for action in ("undo", "redo", "find", "wrap", "collapse_all")],
            "row2_right": [buttons["recover"]],
        }

    def detach_toggle_button(self):
        """Keep the customized position while the same control lives beside the tabs."""
        groups = self.header_widget.header_layout.groups
        self._expanded_toolbar_groups = {key: list(buttons) for key, buttons in groups.items()}
        self.header_widget.set_groups({
            key: [button for button in buttons if button is not self.toggle_button]
            for key, buttons in groups.items()
        })
        self.header_widget.header_layout.removeWidget(self.toggle_button)

    def restore_toggle_button(self):
        if self._expanded_toolbar_groups is not None:
            self.header_widget.set_groups(self._expanded_toolbar_groups)
            self._expanded_toolbar_groups = None

    def _tree(self, model):
        tree = QTreeView()
        tree.setModel(model)
        tree.setHeaderHidden(True)
        tree.setUniformRowHeights(True)
        tree.setIndentation(20)
        tree.setIconSize(QSize(16, 16))
        tree.setRootIsDecorated(True)
        tree.setItemsExpandable(True)
        tree.setExpandsOnDoubleClick(False)
        tree.setAnimated(False)
        tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        for column in (1, 2, 3):
            tree.hideColumn(column)
        tree.expanded.connect(lambda index: self._follow_loaded_folders(tree, index))
        tree.clicked.connect(lambda index: self._click(tree, index))
        tree.activated.connect(lambda index: self._activate(tree, index))
        tree.doubleClicked.connect(lambda index: self._enter_directory(tree, index))
        self._connect_file_tree(tree)
        return tree

    def _add_context_actions(self, menu, index, _items):
        source = index.model().mapToSource(index)
        if source.isValid() and not self.file_model.isDir(source):
            path = Path(self.file_model.filePath(source))
            menu.addAction("Open", lambda: self.fileActivated.emit(path))

    def deletion_targets(self, items):
        for index in items:
            proxy = index.model()
            source = proxy.mapToSource(index)
            if not source.isValid() or self.root is None:
                continue
            path = Path(self.file_model.filePath(source))
            if proxy is self.source_filter:
                scopes = (self.root,) if path != self.root else ()
            else:
                scopes = self._related_paths
            # A link can be trashed itself. Its children may resolve beyond the explorer's scope.
            location = path.parent.resolve() / path.name
            if any(path.is_relative_to(scope) and location.is_relative_to(scope) for scope in scopes):
                return [path]
        return []

    def _prompt_delete_targets(self, targets):
        path = targets[0]
        if self.is_managed is not None and self.is_managed(path, include_descendants=path.is_dir()):
            QMessageBox.warning(self, "Cannot delete", "This item belongs to or contains an installed component.")
            return
        answer = QMessageBox.question(
            self, "Delete file or folder", f"Move this item to the system Trash?\n\n{path}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            moved, _ = QFile.moveToTrash(str(path))
            if moved:
                self.path_changed(path)
                self.pathTrashed.emit(path)
            else:
                QMessageBox.warning(self, "Delete failed", f"Could not move {path} to the system Trash.")

    def archive_entries(self, items):
        entries = []
        for path in self.deletion_targets(items):
            managed = self.is_managed is not None and self.is_managed(path, include_descendants=path.is_dir())
            entries.append(self.archive_file_entry(path, move=not managed))
        return entries

    def _archive_sources_removed(self, sources):
        for path in sources:
            self.path_changed(path)
            self.pathTrashed.emit(path)

    def _click(self, tree, index):
        source = tree.model().mapToSource(index)
        if source.isValid() and self.file_model.isDir(source):
            # The disclosure arrow is handled by QTreeView itself; clicked is
            # emitted for the row's icon/name, so either target toggles once.
            tree.setExpanded(index, not tree.isExpanded(index))
        else:
            self._activate(tree, index)

    def _activate(self, tree, index):
        source = tree.model().mapToSource(index)
        if source.isValid() and not self.file_model.isDir(source):
            self.fileActivated.emit(Path(self.file_model.filePath(source)))

    def _enter_directory(self, tree, index):
        source = tree.model().mapToSource(index)
        if source.isValid() and self.file_model.isDir(source):
            self.open_root(self.file_model.filePath(source), self._owned_paths)

    def go_up(self):
        if self.root and self.root.parent != self.root:
            self.open_root(self.root.parent, self._owned_paths)

    def open_root(self, root, owned_paths=()):
        root = Path(root).expanduser().resolve()
        if not root.is_dir():
            raise ValueError(f"Folder does not exist: {root}")
        owned = tuple(sorted({Path(path).expanduser().resolve() for path in owned_paths}))
        related = tuple(path for path in owned if not path.is_relative_to(root))
        if self.root == root and self._related_paths == related:
            self._owned_paths = owned
            return
        self.root, self._related_paths, self._owned_paths = root, related, owned
        self.up_button.setEnabled(root.parent != root)
        self.empty_label.hide()
        self.sections.show()
        self.source_filter.anchor = root
        self.source_filter.invalidateFilter()
        self._pending_path = None
        self.root_label.setText(root.name)
        self.root_label.setToolTip(str(root))
        self.source_tree.setAccessibleName(f"Files in {root.name}")
        self.related_tree.setAccessibleName("Related component files")
        common = Path(os.path.commonpath([str(root), *(str(path.parent) for path in related)]))
        self.file_model.setRootPath(str(common))
        self.source_tree.setRootIndex(self.source_filter.mapFromSource(self.file_model.index(str(root))))
        self.source_tree.clearSelection()
        self.source_tree.collapseAll()
        self.related_filter.set_owned_paths(related)
        self.related_tree.setRootIndex(self.related_filter.mapFromSource(self.file_model.index(str(common))))
        self.related_tree.clearSelection()
        self.related_tree.collapseAll()
        self.related_section.setVisible(bool(related))
        self._update_delete_action()
        self.setToolTip(str(root))
        self._apply_file_sort()
        self.rootChanged.emit()

    def _apply_file_sort(self):
        self._activity_reset = True
        self._activity_cache = {}
        self._related_activity = {}
        self._activity_dirty.clear()
        self._update_sort_proxies()
        if self.root and self.sort_mode in ("created", "updated"):
            self._activity_timer.start()

    def _update_sort_proxies(self):
        index = {"created": 0, "updated": 1}.get(self.sort_mode)
        for proxy, activity in ((self.source_filter, self._activity_cache),
                                (self.related_filter, self._related_activity)):
            proxy.set_activity(index, {str(path): dates for path, dates in activity.items()} if index is not None else {})

    def path_changed(self, path):
        path = Path(path)
        if self.root and self.sort_mode in ("created", "updated") and (
                path.is_relative_to(self.root) or any(path.is_relative_to(owned) for owned in self._related_paths)):
            self._activity_dirty.add(path)
            self._activity_timer.start()

    def _changed_rows(self, parent, first, last):
        if self.sort_mode in ("created", "updated"):
            for row in range(first, last + 1):
                index = self.file_model.index(row, 0, parent)
                if index.isValid():
                    self.path_changed(self.file_model.filePath(index))

    def _removing_rows(self, parent, first, last):
        self._changed_rows(parent, first, last)
        indexes = (self.file_model.index(row, 0, parent) for row in range(first, last + 1))
        removed = tuple(self.file_model.filePath(index).rstrip("/") + "/" for index in indexes
                        if self.file_model.isDir(index))
        if removed:
            self._loaded_directories = {path for path in self._loaded_directories
                                        if not (path.rstrip("/") + "/").startswith(removed)}

    def _changed_entry(self, first, last, _roles):
        self._changed_rows(first.parent(), first.row(), last.row())

    def _scan_activity(self):
        if self._activity_running or not self.root or self.sort_mode not in ("created", "updated"):
            return
        self._activity_running = True
        self._activity_reset = False
        root, related = self.root, self._related_paths
        dirty, self._activity_dirty = self._activity_dirty, set()
        previous = self._activity_cache
        relay = self._activity_relay

        def scan():
            cache = previous.copy()
            invalidate_activity(cache, dirty)
            cache, related_dates = _editor_activity(root, related, cache)
            relay.finished.emit(root, related, cache, related_dates)

        QThreadPool.globalInstance().start(scan)

    def _activity_finished(self, root, related, cache, related_dates):
        self._activity_running = False
        if self.sort_mode not in ("created", "updated"):
            return
        if not self._activity_reset and (root, related) == (self.root, self._related_paths):
            self._activity_cache = cache
            self._related_activity = related_dates
            self._update_sort_proxies()
        if self._activity_reset or self._activity_dirty:
            self._activity_timer.start()

    def collapse_all(self):
        self.source_tree.collapseAll()
        self.related_tree.collapseAll()

    def breadcrumb_path(self, path):
        """Read one directory per open title menu, even before Qt loads its tree rows."""
        base = self.root if self.root and path.is_relative_to(self.root) else path.parent
        relative = path.relative_to(base)

        def choices(depth):
            parent = base.joinpath(*relative.parts[:depth])
            return self._breadcrumb_files(parent, path)

        return relative.parts, choices

    def _breadcrumb_files(self, directory, current):
        try:
            entries = sorted(directory.iterdir(), key=lambda entry: (not entry.is_dir(), entry.name.casefold()))
        except OSError:
            return
        for entry in entries:
            if entry.is_dir():
                if entry.name not in _GENERATED_DIRECTORIES:
                    yield BreadcrumbChoice(entry.name, children=lambda entry=entry: self._breadcrumb_files(entry, current))
            elif entry.is_file():
                yield BreadcrumbChoice(entry.name, lambda entry=entry: self.fileActivated.emit(entry),
                                       current=entry == current)

    def reveal(self, path):
        """Follow document tabs; programmatic selection never opens another file."""
        self.source_tree.clearSelection()
        self.related_tree.clearSelection()
        self._pending_path = Path(path).resolve() if path else None
        self._reveal_pending()

    def _directory_loaded(self, directory):
        self._loaded_directories.add(directory)
        self._reveal_pending()
        source = self.file_model.index(directory)
        for tree in (self.source_tree, self.related_tree):
            self._follow_loaded_folders(tree, tree.model().mapFromSource(source))

    def _follow_loaded_folders(self, tree, index):
        if self._following_folders or not index.isValid() or not tree.isExpanded(index):
            return
        root = tree.rootIndex()
        if index == root:
            return
        ancestor = index.parent()
        while ancestor.isValid() and ancestor != root:
            if not tree.isExpanded(ancestor):
                return
            ancestor = ancestor.parent()
        if ancestor != root:
            return

        model = tree.model()
        with self._without_folder_following():
            while self.file_model.filePath(model.mapToSource(index)) in self._loaded_directories:
                children = (model.index(row, 0, index) for row in range(model.rowCount(index)))
                folder = self._only_folder(
                    child for child in children if self.file_model.isDir(model.mapToSource(child))
                )
                if folder is None or self.file_model.fileInfo(model.mapToSource(folder)).isSymLink():
                    break
                tree.expand(folder)
                index = folder

    def _reveal_pending(self):
        path = self._pending_path
        if path is None or self.root is None:
            return
        if path.is_relative_to(self.root):
            tree = self.source_tree
        elif any(path == owned or path.is_relative_to(owned) for owned in self._related_paths):
            tree = self.related_tree
        else:
            self._pending_path = None
            return
        index = tree.model().mapFromSource(self.file_model.index(str(path)))
        if not index.isValid():
            return  # QFileSystemModel is still loading the directory.
        parent = index.parent()
        while parent.isValid() and parent != tree.rootIndex():
            tree.expand(parent)
            parent = parent.parent()
        tree.setCurrentIndex(index)
        tree.scrollTo(index)
        self._pending_path = None

    def apply_theme(self):
        colors = current_theme()["colors"]
        for proxy, tree in ((self.source_filter, self.source_tree), (self.related_filter, self.related_tree)):
            proxy.refresh_icons()
            tree.viewport().update()
        refresh_tool_icons(self)
        self.setStyleSheet(
            f"QWidget#editorFileExplorer {{ background: {colors['panel']}; border-radius: 6px; }}"
            f"QLabel#explorerHeading {{ color: {colors['muted']}; font-size: 10px; font-weight: 600; letter-spacing: 1px; }}"
            f"QLabel#explorerRoot {{ color: {colors['text']}; font-weight: 600; padding: 4px; }}"
            f"QSplitter::handle {{ background: {colors['panel']}; }}"
        )
