"""Project Docs: browse and read everything in the project's docs/ folder (plans, reports, guides, notes).

The tree is Theta's shared filetree (FileTreeWidget): reload, collapse, expand, search and trash, with the
toolbar layout saved per tree. It is rescanned whenever the page is shown or reloaded. Text files render
beside it (Markdown formatted) and turn into an editor when clicked or typed into; anything else opens in
its default application on double-click.
"""
from datetime import datetime
from pathlib import Path
from stat import S_ISDIR
import re

from PyQt6.QtCore import QEvent, QFile, QPoint, QSignalBlocker, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import (QColor, QDesktopServices, QFont, QKeySequence, QPalette, QSyntaxHighlighter,
                         QTextBlockFormat, QTextCharFormat, QTextCursor)
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                             QSplitter, QStackedWidget, QTextBrowser, QTreeWidget, QVBoxLayout,
                             QWidget)

from src.app.services.file_activity import NO_ACTIVITY, stat_activity
from src.app.services.knowledge_archive import move_entry, original_paths, restore_entry, trash_entry

from .breadcrumbs import tree_choices
from .document_tabs import DocumentTabs, DocumentTree
from .sidetabs import svg_icon
from .theme import theme_color
from .tree_tools import (TOOL_ICON_COLORS, DraggableToolButton, FileTreeItem, FileTreeWidget, folder_icon, refresh_tool_icons,
                         style_tool_button)

TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".yaml", ".yml", ".json", ".toml", ".csv", ".log", ".py"}
MARKDOWN_SUFFIXES = {".md", ".markdown"}
SKIPPED_NAMES = {"__pycache__", ".DS_Store"}
READING_FONT_PX = 13
CODE_FONTS = ["Menlo", "Monaco", "Cascadia Code", "Consolas", "monospace"]
PATH_ROLE = Qt.ItemDataRole.UserRole
MTIME_ROLE = Qt.ItemDataRole.UserRole + 1


def open_externally(path):
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class DocItem(FileTreeItem):
    """Folders sort before files by name; the Modified column sorts by time, not text."""

    def __lt__(self, other):
        tree = self.treeWidget()
        if tree is not None and not tree.isSortingEnabled():
            return super().__lt__(other)
        column = tree.sortColumn() if tree else 0
        if column == 1:
            return (self.data(0, MTIME_ROLE) or 0) < (other.data(0, MTIME_ROLE) or 0)
        mine, theirs = self.is_dir(), other.is_dir()
        if mine != theirs:
            return mine  # folders first in ascending order
        return self.text(0).lower() < other.text(0).lower()

    def path(self):
        return Path(self.data(0, PATH_ROLE))

    def is_dir(self):
        return self.sort_folder


class DocsTree(FileTreeWidget):
    """The docs/ folder in Theta's shared filetree.

    ``file_selected`` carries the selected file (None for a folder); ``path_trashed`` carries a file or
    folder after it was moved to the system Trash.
    """

    file_selected = pyqtSignal(object)
    path_trashed = pyqtSignal(object)
    paths_restored = pyqtSignal(object)
    about_to_refresh = pyqtSignal()
    refreshed = pyqtSignal()

    mode = "project_docs"

    def __init__(self, docs_dir, parent=None, settings_manager=None, *, archive=False, prepare_archive=None):
        super().__init__(parent)
        self.docs_dir = Path(docs_dir).resolve()
        self.settings_manager = settings_manager
        self.archive = archive
        self._prepare_archive_edit = prepare_archive
        self.folder_label = "Archive" if archive else "docs"
        if archive:
            self.mode = "knowledge_archive"
            self.archive_toolbar_group = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.btn_refresh = self._tool_button("reload", f"Reload {self.folder_label} from disk", "reload")
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_collapse = self._tool_button("collapse_all", "Collapse all folders in the tree", "collapse_all")
        self.btn_collapse.clicked.connect(self.collapse_all)
        self.btn_expand = self._tool_button("expand_all", "Expand all folders in the tree", "expand_all")
        self.btn_expand.clicked.connect(self.expand_all)
        self.btn_search = self._tool_button("search", f"Filter {self.folder_label}", "search")
        if archive:
            self.btn_restore = self._tool_button("undo", "Restore selected archive entry", "restore")
            self.btn_restore.setEnabled(False)
            self.btn_restore.clicked.connect(self._restore_selected)
        self._init_tree_toolbar(layout)

        self.search = QLineEdit()
        self.search.setPlaceholderText(f"Filter {self.folder_label}…")
        self.search.textChanged.connect(self.filter_tree)
        self.watch_search()
        layout.addWidget(self.search)

        self.tree = DocumentTree()
        self.tree.setHeaderLabels(["Name", "Modified"])
        self.tree.setIndentation(20)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self._default_column_sort = (0, Qt.SortOrder.AscendingOrder)
        self.tree.setColumnWidth(0, 240)
        self.tree.currentItemChanged.connect(self._current_changed)
        self.tree.itemClicked.connect(self._toggle_folder)
        self.tree.itemActivated.connect(self._activated)
        self._connect_file_tree(self.tree)
        layout.addWidget(self.tree, 1)

    def _tool_button(self, icon_name, tooltip, button_id):
        return style_tool_button(DraggableToolButton(button_id), icon_name, tooltip)

    def _toolbar_groups(self):
        return {
            "row1_left": [self.btn_refresh, self.btn_collapse, self.btn_expand, self.btn_search],
            "row1_right": [self.btn_restore] if self.archive else [],
            "row2_left": [],
            "row2_right": [],
        }

    def refresh_icons(self):
        refresh_tool_icons(self)
        self.header_widget.update()
        for item in self.items():
            self._set_icon(item)

    # ── Contents ─────────────────────────────────────────────────────────────

    def items(self):
        def walk(item):
            for i in range(item.childCount()):
                child = item.child(i)
                yield child
                yield from walk(child)
        return list(walk(self.tree.invisibleRootItem()))

    def item_for(self, path):
        path = str(Path(path))
        return next((item for item in self.items() if item.data(0, PATH_ROLE) == path), None)

    def current_path(self):
        item = self.tree.currentItem()
        return item.path() if item is not None else None

    def refresh(self):
        """The toolbar's reload: let the viewer save an open edit, then rescan."""
        self.about_to_refresh.emit()
        self.populate()
        self.refreshed.emit()

    def populate(self):
        """Rescan docs/, keeping expansion, selection and the filter."""
        expanded = {item.data(0, PATH_ROLE) for item in self.items() if item.isExpanded()}
        current = self.current_path()
        blocked = self.tree.blockSignals(True)
        try:
            self.tree.setSortingEnabled(False)
            self.tree.clear()
            if self.docs_dir.is_dir():
                self._add_children(self.tree.invisibleRootItem(), self.docs_dir, (self.docs_dir,))
            if self.sort_mode == "default":
                self.tree.setSortingEnabled(True)
            else:
                self._sort_file_items(self.tree)
            for item in self.items():
                if item.data(0, PATH_ROLE) in expanded:
                    item.setExpanded(True)
            if current is not None and self.item_for(current) is not None:
                self.tree.setCurrentItem(self.item_for(current))
        finally:
            self.tree.blockSignals(blocked)
        self.filter_tree(self.search.text())
        self._update_delete_action()

    def _apply_file_sort(self):
        header = self.tree.header()
        if self.sort_mode == "default":
            self.tree.setSortingEnabled(True)
            self.tree.sortByColumn(*self._default_column_sort)
            return
        if self.tree.isSortingEnabled():
            self._default_column_sort = (header.sortIndicatorSection(), header.sortIndicatorOrder())
        self.tree.setSortingEnabled(False)
        if self.sort_mode in ("created", "updated"):
            for item in self.items():
                try:
                    item.sort_activity = stat_activity(item.path().stat())
                except OSError:
                    item.sort_activity = NO_ACTIVITY
        self._sort_file_items(self.tree)

    def _set_icon(self, item):
        item.setIcon(0, folder_icon() if item.is_dir() else svg_icon("file", TOOL_ICON_COLORS))

    def _add_children(self, parent, folder, ancestors):
        canonical = ancestors[-1]
        try:
            entries = sorted(folder.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for path in entries:
            if path.name in SKIPPED_NAMES or path.name.startswith("."):
                continue
            if self.archive and path.is_symlink():
                continue
            try:
                info = path.stat()
            except OSError:
                info = None
            is_dir = info is not None and S_ISDIR(info.st_mode)
            activity = stat_activity(info) if info is not None else NO_ACTIVITY
            item = DocItem(parent, [path.name, ""], folder=is_dir, activity=activity)
            item.setData(0, PATH_ROLE, str(path))
            item.setToolTip(0, path.relative_to(self.docs_dir).as_posix())
            self._set_icon(item)
            if is_dir:
                target = path.resolve() if path.is_symlink() else canonical / path.name
                if target not in ancestors:
                    self._add_children(item, path, (*ancestors, target))
            else:
                mtime = info.st_mtime if info is not None else 0.0
                item.setData(0, MTIME_ROLE, mtime)
                item.setText(1, datetime.fromtimestamp(mtime).strftime("%Y-%m-%d") if mtime else "")

    def filter_tree(self, text):
        """Show files whose path under docs/ contains the text, and the folders that hold them."""
        needle = text.strip().lower()

        def visit(item):
            if item.is_dir():
                shown = any([visit(item.child(i)) for i in range(item.childCount())]) or not needle
            else:
                rel = item.path().relative_to(self.docs_dir).as_posix().lower()
                shown = not needle or needle in rel
            item.setHidden(not shown)
            if needle and item.is_dir():
                item.setExpanded(shown)
            return shown

        root = self.tree.invisibleRootItem()
        with QSignalBlocker(self.tree):
            for i in range(root.childCount()):
                visit(root.child(i))

    def expand_all(self):
        with QSignalBlocker(self.tree):
            super().expand_all()

    def select(self, path, notify=True):
        """Reveal and select ``path``; with notify False, ``file_selected`` is not emitted."""
        item = self.item_for(path)
        if item is None:
            return
        with QSignalBlocker(self.tree):
            parent = item.parent()
            while parent is not None:
                parent.setExpanded(True)
                parent = parent.parent()
        blocked = self.tree.blockSignals(not notify or self.tree.signalsBlocked())
        try:
            self.tree.setCurrentItem(item)
        finally:
            self.tree.blockSignals(blocked)
        self.tree.scrollToItem(item)
        self._update_delete_action()

    # ── Selection and actions ────────────────────────────────────────────────

    def _toggle_folder(self, item, _column):
        if item.is_dir() and item.childCount():
            item.setExpanded(not item.isExpanded())

    def _follow_folder_chain(self, folder):
        """Follow a lone subfolder and preview a document if it is the only choice."""
        if self._following_folders:
            return
        preview = True
        with self._without_folder_following():
            while folder.is_dir():
                visible = [folder.child(i) for i in range(folder.childCount()) if not folder.child(i).isHidden()]
                preview = preview and len(visible) == 1
                child = self._only_folder(item for item in visible if item.is_dir())
                if child is None:
                    if preview:
                        self.tree.setCurrentItem(visible[0])
                        self.tree.scrollToItem(visible[0])
                    return
                folder = child
                folder.setExpanded(True)

    def _current_changed(self, item, _previous):
        if item is not None and not item.is_dir() and not self.tree.document_mouse_selection:
            self.file_selected.emit(item.path())

    def _activated(self, item, _column):
        if not item.is_dir() and item.path().suffix.lower() not in TEXT_SUFFIXES:
            open_externally(item.path())

    def _add_context_actions(self, menu, item, _items):
        path = item.path()
        menu.addAction(svg_icon("open_external", TOOL_ICON_COLORS), "Open externally", lambda: open_externally(path))
        menu.addAction("Reveal in file manager", lambda: open_externally(path if path.is_dir() else path.parent))
        menu.addAction("Copy path", lambda: QApplication.clipboard().setText(str(path)))
        if self.archive and (entries := self.deletion_targets([item])):
            entry = entries[0]
            try:
                label = "Restore" if original_paths(entry) else "Restore to…"
            except (OSError, ValueError):
                label = "Restore"
            menu.addAction(self.btn_restore.icon(), label, lambda: self._restore(entry))
        if not self.archive and path.suffix.lower() in TEXT_SUFFIXES and path.is_file():
            from src.app.artifact_links import file_link
            from src.app.workspace import WorkspacePaths

            try:
                link = file_link(WorkspacePaths(self.docs_dir.parent), "doc", path)
            except (KeyError, OSError, ValueError, RuntimeError):
                return
            menu.addAction("Copy Theta Link", lambda: QApplication.clipboard().setText(link.url()))

    def deletion_targets(self, items):
        targets = []
        for item in items:
            path = item.path()
            if path != self.docs_dir and path.is_relative_to(self.docs_dir) and path.exists():
                if self.archive:
                    path = self.docs_dir / path.relative_to(self.docs_dir).parts[0]
                targets.append(path)
        return list(dict.fromkeys(targets))

    def archive_entries(self, items):
        return [move_entry(path) for path in self.deletion_targets(items)
                if path.parent.resolve().is_relative_to(self.docs_dir)]

    def _prepare_archive(self, entries):
        if self._prepare_archive_edit is not None and not self._prepare_archive_edit():
            return []
        return entries

    def _archive_sources_removed(self, sources):
        for path in sources:
            self.path_trashed.emit(path)
        self.populate()

    def _update_delete_action(self):
        super()._update_delete_action()
        if self.archive:
            self.btn_restore.setEnabled(self.btn_delete.isEnabled())

    def _restore_selected(self):
        targets = self.deletion_targets(self.tree.selectedItems())
        if targets:
            self._restore(targets[0])

    def _restore(self, path):
        try:
            folder = None
            if not original_paths(path):
                folder = QFileDialog.getExistingDirectory(self, "Restore archive entry to folder")
                if not folder:
                    return
        except (OSError, ValueError) as exc:
            self._restore_finished(path, None, str(exc))
            return
        submit = getattr(getattr(self.window(), "backend", None), "restore_from_knowledge_archive", None)
        if submit is not None:
            submit(path, folder, lambda paths, error: self._restore_finished(path, paths, error))
        else:
            try:
                paths = restore_entry(path, folder=folder)
            except (OSError, ValueError) as exc:
                self._restore_finished(path, None, str(exc))
            else:
                self._restore_finished(path, paths, None)

    def _restore_finished(self, path, paths, error):
        if error is not None:
            QMessageBox.warning(self, "Restore failed", error)
            return
        self.path_trashed.emit(path)
        self.populate()
        self.paths_restored.emit(paths)

    def _prompt_delete_targets(self, targets):
        names = "\n".join(f"{self.folder_label}/{path.relative_to(self.docs_dir).as_posix()}" for path in targets)
        answer = QMessageBox.question(
            self, "Delete archived items" if self.archive else "Delete docs", f"Move to the system Trash?\n\n{names}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self._prepare_archive_edit is not None and not self._prepare_archive_edit():
            return
        for path in targets:
            try:
                if self.archive:
                    trash_entry(path, lambda item: QFile.moveToTrash(str(item))[0])
                elif not QFile.moveToTrash(str(path))[0]:
                    raise OSError(f"Could not move {path} to the system Trash.")
            except OSError as exc:
                QMessageBox.warning(self, "Delete failed", str(exc))
                continue
            self.path_trashed.emit(path)
        self.populate()


class MarkdownHighlighter(QSyntaxHighlighter):
    """Light Markdown coloring for the source editor: headings, emphasis, code, links and list markers."""

    RULES = (
        (r"^#{1,6}\s.*$", "accent", True),
        (r"\*\*[^*]+\*\*|__[^_]+__", "text", True),
        (r"`[^`]+`", "number", False),
        (r"\[[^\]]*\]\([^)]*\)", "secondary", False),
        (r"^\s*(?:[-*+]|\d+\.)\s", "accent", False),
        (r"^>.*$", "muted", False),
    )

    def __init__(self, document):
        super().__init__(document)
        self.refresh()

    def refresh(self):
        self.rules = []
        for pattern, role, bold in self.RULES:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(theme_color(role)))
            if bold:
                fmt.setFontWeight(QFont.Weight.Bold)
            self.rules.append((re.compile(pattern), fmt))
        self.fence = QTextCharFormat()
        self.fence.setForeground(QColor(theme_color("comment")))
        self.rehighlight()

    def highlightBlock(self, text):
        in_fence = self.previousBlockState() == 1
        if text.lstrip().startswith("```"):
            self.setFormat(0, len(text), self.fence)
            self.setCurrentBlockState(0 if in_fence else 1)
            return
        self.setCurrentBlockState(1 if in_fence else 0)
        if in_fence:
            self.setFormat(0, len(text), self.fence)
            return
        for pattern, fmt in self.rules:
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), fmt)


class RenderedView(QTextBrowser):
    """The rendered document. A plain click (not on a link, not a text selection) or a typing key asks to
    edit, carrying the rendered position and its y in the viewport."""

    edit_requested = pyqtSignal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._press = None

    def mousePressEvent(self, event):
        self._press = event.position().toPoint() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        point = event.position().toPoint()
        press, self._press = self._press, None
        if (press is None or event.button() != Qt.MouseButton.LeftButton or self.anchorAt(point)
                or self.textCursor().hasSelection()
                or (point - press).manhattanLength() > QApplication.startDragDistance()):
            return
        self.edit_requested.emit(self.cursorForPosition(point).position(), point.y())

    def keyPressEvent(self, event):
        typing = (event.text() and event.text().isprintable()) or event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        plain = not event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier)
        if typing and plain:
            self.edit_requested.emit(self.cursorForPosition(QPoint(4, 4)).position(), 4)
            return
        super().keyPressEvent(event)


class SourceEditor(QPlainTextEdit):
    """The file's source. Esc or focus moving elsewhere asks to leave; Ctrl/Cmd+S asks to save."""

    leave_requested = pyqtSignal()
    save_requested = pyqtSignal()

    def _is_save(self, event):
        return event.matches(QKeySequence.StandardKey.Save)

    def event(self, event):
        # Take Ctrl+S before the window's application-wide Save shortcut does.
        if event.type() == QEvent.Type.ShortcutOverride and (self._is_save(event) or event.key() == Qt.Key.Key_Escape):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if self._is_save(event):
            self.save_requested.emit()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.leave_requested.emit()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() not in (Qt.FocusReason.PopupFocusReason, Qt.FocusReason.ActiveWindowFocusReason):
            self.leave_requested.emit()


def source_position(rendered_text, offset, block_index, block_count, source):
    """The source position of a click in the rendered document: the clicked words matched in the source
    (Markdown syntax moves text around), the nearest match to the block's share of the file winning."""
    estimate = round(len(source) * block_index / max(1, block_count))
    before = rendered_text[max(0, offset - 16):offset]
    for snippet, shift in ((rendered_text[offset:offset + 16], 0), (before, len(before)), (rendered_text[:24], 0)):
        if len(snippet.strip()) < 4:
            continue
        hits = [match.start() for match in re.finditer(re.escape(snippet), source)]
        if hits:
            return min(hits, key=lambda hit: abs(hit - estimate)) + shift
    return source.rfind("\n", 0, estimate) + 1


class ProjectDocsView(QWidget):
    """The docs/ filetree on the left; the selected file on the right, rendered until it is clicked or typed
    into, then edited as source until Esc or focus leaves it (which saves and renders it again)."""

    def __init__(self, docs_dir, parent=None, settings_manager=None, *, archive=False):
        super().__init__(parent)
        self.docs_dir = Path(docs_dir).resolve()
        self.current = None
        self._editable = False
        self._loaded = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 16)
        outer.setSpacing(12)

        self.docs_tree = DocsTree(self.docs_dir, settings_manager=settings_manager, archive=archive,
                                  prepare_archive=self._save_before_archive)
        self.docs_tree.file_selected.connect(self.show_file)
        self.docs_tree.path_trashed.connect(self._trashed)
        self.docs_tree.about_to_refresh.connect(self.commit_edit)
        self.docs_tree.refreshed.connect(self._remove_missing_tabs)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)
        self.document_tabs = None
        if not archive:
            self.document_tabs = DocumentTabs(self._activate_tab, self._tab_choices)
            self.docs_tree.tree.set_document_clicks(
                lambda item: not item.is_dir() and item.path().suffix.lower() in TEXT_SUFFIXES,
                self._open_clicked_document,
            )
            right_layout.addWidget(self.document_tabs)
        self.path_label = QLabel("")
        self.path_label.setObjectName("knowledgeSpaceDescription")
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.browser = RenderedView()
        self.browser.setObjectName("projectDocText")
        self.browser.setOpenLinks(False)
        self.browser.anchorClicked.connect(self._on_link)
        self.browser.edit_requested.connect(self.start_edit)
        self.editor = SourceEditor()
        self.editor.setObjectName("projectDocEditor")
        self.editor.leave_requested.connect(self.finish_edit)
        self.editor.save_requested.connect(self.save)
        self.editor.document().modificationChanged.connect(lambda _modified: self._update_path_label())
        self.highlighter = None
        self.content = QStackedWidget()
        self.content.addWidget(self.browser)
        self.content.addWidget(self.editor)
        right_layout.addWidget(self.path_label)
        right_layout.addWidget(self.content, 1)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.docs_tree)
        self.splitter.addWidget(right)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([360, 840])
        outer.addWidget(self.splitter, 1)

    def refresh_icons(self):
        self.docs_tree.refresh_icons()
        if self.highlighter is not None:
            self.highlighter.refresh()

    def editing(self):
        return self.content.currentWidget() is self.editor

    # ── scanning ─────────────────────────────────────────────────────────────

    def showEvent(self, event):
        super().showEvent(event)
        self.reload()

    def leave(self):
        """The page is being put away: save any edit."""
        self.commit_edit()

    def reload(self):
        if not self.commit_edit():
            return
        first_load = not self._loaded
        self._loaded = True
        scroll = self.browser.verticalScrollBar().value()
        self.docs_tree.populate()
        selected = self.current
        self._remove_missing_tabs()
        if self.current != selected:
            return  # the tab switch already rendered the next document
        target = selected if selected and selected.is_file() else None
        if target is None and first_load and not self.docs_tree.archive:
            target = self.docs_dir / "README.md"
        if target is not None and target.is_file():
            self.select(target)
            if target == selected:
                self._render_file()
                self.browser.verticalScrollBar().setValue(scroll)
        else:
            if self.docs_tree.archive:
                message = ("Select an archived item to preview it." if self.docs_tree.tree.topLevelItemCount()
                           else "Use Add to Archive in a file tree to move items here.")
            else:
                message = "" if self.docs_dir.is_dir() else f"No docs folder at {self.docs_dir}"
            self._clear(message)

    def _clear(self, message=""):
        self.current = None
        self._editable = False
        self.editor.document().setModified(False)
        self.content.setCurrentWidget(self.browser)
        self.path_label.setText("")
        self.browser.setPlainText(message)

    def _trashed(self, path):
        if self.document_tabs is not None:
            self._remove_missing_tabs()
            return
        if self.current is not None and (self.current == path or self.current.is_relative_to(path)):
            self._clear()

    # ── showing files ────────────────────────────────────────────────────────

    def select(self, path):
        return self.show_file(Path(path))

    def _open_clicked_document(self, item, new_tab):
        path = item.path()
        return self.document_tabs.open_from_tree(
            lambda separate: self.show_file(path, new_tab=separate), new_tab,
            scroll=self.browser.verticalScrollBar().value())

    def _tab_choices(self):
        return tree_choices(
            self.docs_tree.tree, None, 0, lambda item: self.show_file(item.path(), new_tab=True),
            openable=lambda item: not item.is_dir(),
        )

    def _activate_tab(self, path):
        if path is not None:
            return self.select(path)
        if not self.commit_edit():
            return False
        self._clear()
        self.docs_tree.tree.setCurrentItem(None)
        return True

    def _remove_missing_tabs(self):
        if self.document_tabs is not None:
            self.document_tabs.remove_matching(lambda path: not path.is_file())

    def close_current_tab(self):
        if self.document_tabs is None:
            return False
        return self.document_tabs.close_current_tab()

    def _update_path_label(self):
        path = self.current
        if path is None:
            self.path_label.setText("")
            return
        try:
            shown = f"{self.docs_tree.folder_label}/{path.relative_to(self.docs_dir).as_posix()}"
        except ValueError:
            shown = str(path)
        try:
            modified = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        except OSError:
            modified = "?"
        if self.editing():
            state = "editing, unsaved" if self.editor.document().isModified() else "editing"
            self.path_label.setText(f"{shown}  ·  {state}  ·  Esc to preview")
        else:
            hint = "  ·  click to edit" if self._editable else ""
            self.path_label.setText(f"{shown}  ·  modified {modified}{hint}")

    def show_file(self, path, *, new_tab=False):
        path = Path(path)
        if not path.is_file():
            return False
        if path == self.current:
            self.docs_tree.select(path, notify=False)
            return True
        if not self.commit_edit():
            if self.current is not None:
                self.docs_tree.select(self.current, notify=False)
            return False
        self.current = path
        self.docs_tree.select(path, notify=False)
        scroll = 0
        if self.document_tabs is not None:
            tooltip = str(path.relative_to(self.docs_dir)) if path.is_relative_to(self.docs_dir) else str(path)
            scroll = self.document_tabs.show_document(path, path.name, tooltip,
                                                      scroll=self.browser.verticalScrollBar().value(), new_tab=new_tab)
        self._render_file()
        self.browser.verticalScrollBar().setValue(scroll)
        return True

    def _render_file(self):
        path = self.current
        self.content.setCurrentWidget(self.browser)
        suffix = path.suffix.lower()
        self._editable = False
        if suffix not in TEXT_SUFFIXES:
            self.browser.setPlainText(f"{path.name} isn't a text file. Double-click it in the tree to open it.")
            self._update_path_label()
            return
        try:
            text = path.read_text(encoding="utf-8")
            self._editable = not self.docs_tree.archive
        except UnicodeDecodeError:
            text = path.read_text(encoding="utf-8", errors="replace")  # shown, but never written back
        except OSError as exc:
            self.browser.setPlainText(f"Couldn't read {path.name}: {exc}")
            self._update_path_label()
            return
        self._update_path_label()
        self.browser.setSearchPaths([str(path.parent)])  # relative images in Markdown
        self._apply_reading_style(markdown=suffix in MARKDOWN_SUFFIXES)
        if suffix in MARKDOWN_SUFFIXES:
            self.browser.setMarkdown(text)
            self._space_blocks()
        else:
            self.browser.setPlainText(text)

    # ── editing ──────────────────────────────────────────────────────────────

    def start_edit(self, rendered_position=0, viewport_y=0):
        """Swap the rendered view for the source, with the cursor where the click landed."""
        if self.current is None or not self._editable or self.editing():
            return
        source = self.current.read_text(encoding="utf-8")
        document = self.browser.document()
        block = document.findBlock(rendered_position)
        position = source_position(block.text(), rendered_position - block.position(), block.blockNumber(),
                                   document.blockCount(), source)
        markdown = self.current.suffix.lower() in MARKDOWN_SUFFIXES
        if markdown and self.highlighter is None:
            self.highlighter = MarkdownHighlighter(self.editor.document())
        elif not markdown and self.highlighter is not None:
            self.highlighter.setDocument(None)
            self.highlighter = None
        elif markdown and self.highlighter.document() is None:
            self.highlighter.setDocument(self.editor.document())
        self.editor.setPlainText(source)
        self.editor.document().setModified(False)
        self.content.setCurrentWidget(self.editor)
        cursor = self.editor.textCursor()
        cursor.setPosition(min(max(0, position), len(source)))
        self.editor.setTextCursor(cursor)
        self.editor.setFocus(Qt.FocusReason.OtherFocusReason)
        self.editor.centerCursor()
        line_height = max(1, self.editor.fontMetrics().lineSpacing())
        offset = round((self.editor.cursorRect().top() - viewport_y) / line_height)
        bar = self.editor.verticalScrollBar()
        bar.setValue(bar.value() + offset)
        self._update_path_label()

    def save(self):
        """Write the editor's text to the file, if it changed."""
        if self.current is None or not self.editing() or not self.editor.document().isModified():
            return True
        try:
            self.current.write_text(self.editor.toPlainText(), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Save failed", f"Could not save {self.current.name}:\n{exc}")
            return False
        self.editor.document().setModified(False)
        self.docs_tree.populate()
        self._update_path_label()
        return True

    def commit_edit(self):
        """Save and leave the editor, if it is open."""
        return not self.editing() or self.finish_edit()

    def _save_before_archive(self):
        return self.commit_edit()

    def finish_edit(self):
        """Save, then show the file rendered again near the same place."""
        if not self.editing():
            return True
        if not self.save():
            return False
        bar = self.editor.verticalScrollBar()
        fraction = bar.value() / bar.maximum() if bar.maximum() else 0.0
        self.content.setCurrentWidget(self.browser)
        if self.current is not None:
            self._render_file()
            browser_bar = self.browser.verticalScrollBar()
            browser_bar.setValue(round(fraction * browser_bar.maximum()))
        return True

    def _apply_reading_style(self, markdown):
        """Markdown reads in the UI's sans font with theme-colored links; other text stays monospace."""
        font = QFont(QApplication.font()) if markdown else QFont("Menlo")
        if not markdown:
            font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPixelSize(READING_FONT_PX if markdown else READING_FONT_PX - 1)
        self.browser.document().setDefaultFont(font)
        palette = self.browser.palette()
        palette.setColor(QPalette.ColorRole.Link, QColor(theme_color("secondary")))
        self.browser.setPalette(palette)

    def _space_blocks(self):
        """Qt's Markdown import leaves paragraphs touching, colors links its own blue and sets code in a
        font that can resolve to a serif; give paragraphs room and use the theme and a real code font."""
        link = QColor(theme_color("secondary"))
        code_background = QColor(theme_color("base"))
        cursor = QTextCursor(self.browser.document())
        cursor.beginEditBlock()
        block = self.browser.document().begin()
        while block.isValid():
            fmt = QTextBlockFormat(block.blockFormat())
            if fmt.nonBreakableLines():  # a fenced code block: one block per line, kept together
                last_line = not block.next().isValid() or not block.next().blockFormat().nonBreakableLines()
                fmt.setTopMargin(0)
                fmt.setBottomMargin(10 if last_line else 0)
                fmt.setBackground(code_background)
                fmt.setLineHeight(100, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            else:
                if fmt.headingLevel():
                    fmt.setTopMargin(18 if fmt.headingLevel() <= 2 else 12)
                    fmt.setBottomMargin(6)
                elif block.textList() is None:
                    fmt.setBottomMargin(max(fmt.bottomMargin(), 8))
                else:
                    fmt.setBottomMargin(max(fmt.bottomMargin(), 3))
                fmt.setLineHeight(135, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            cursor.setPosition(block.position())
            cursor.setBlockFormat(fmt)
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                char = fragment.charFormat()
                change = QTextCharFormat()
                if char.isAnchor():
                    change.setForeground(link)
                if char.fontFixedPitch() or char.fontFamilies() and "monospace" in char.fontFamilies():
                    change.setFontFamilies(CODE_FONTS)
                if change.properties():
                    cursor.setPosition(fragment.position())
                    cursor.setPosition(fragment.position() + fragment.length(), QTextCursor.MoveMode.KeepAnchor)
                    cursor.mergeCharFormat(change)
                it += 1
            block = block.next()
        cursor.endEditBlock()
        self.browser.document().setModified(False)

    def _on_link(self, url):
        if url.scheme() in ("http", "https", "mailto"):
            QDesktopServices.openUrl(url)
            return
        if not url.path():
            if url.fragment():
                self.browser.scrollToAnchor(url.fragment())
            return
        base = self.current.parent if self.current is not None else self.docs_dir
        target = Path(url.toLocalFile()) if url.isLocalFile() else (base / url.path())
        target = target.resolve()
        if target.is_file() and target.suffix.lower() in TEXT_SUFFIXES:
            self.select(target)
        elif target.exists():
            open_externally(target)
