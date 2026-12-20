"""Config tabs arranged in side-by-side panes, following Obsidian's tab model.

Clicking a file opens it in the active tab, replacing what that tab showed. If the file is already
open, its tab is focused instead. If the active tab is pinned, the file opens in a new tab beside it.
Double-clicking a file opens it in a new tab. A tab is pinned only by the user.
"""
from pathlib import Path
from typing import Callable, Optional

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QFileSystemWatcher, QMimeData, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QDrag, QIcon, QKeySequence, QMouseEvent, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QMenu,
    QMessageBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .config_viewer import ConfigViewer
from .document_tabs import DocumentTabBar
from .sidetabs import svg_icon

OPEN_HERE, OPEN_TAB, OPEN_SPLIT = "here", "tab", "split"
TAB_MIME = "application/x-theta-config-tab"
DRAG_OUT_MARGIN = 12  # px a dragged tab must leave its bar vertically before it can move to another pane
PIN_ICON_COLORS = {
    (QIcon.Mode.Normal, QIcon.State.Off): "accent",
    (QIcon.Mode.Active, QIcon.State.Off): "accent",
    (QIcon.Mode.Selected, QIcon.State.Off): "accent",
    (QIcon.Mode.Disabled, QIcon.State.Off): "disabled",
}
_ORIENTATIONS = {"horizontal": Qt.Orientation.Horizontal, "vertical": Qt.Orientation.Vertical}


def tab_label(rel_path: str) -> str:
    """Tab text for a config: its stem, or <group>/_base for group defaults."""
    p = Path(rel_path)
    return f"{p.parent.name}/_base" if p.stem == "_base" else p.stem


class ConfigTabBar(DocumentTabBar):
    """Tab bar for one pane. A tab dragged out of it can be dropped on another pane's bar."""

    def __init__(self, pane):
        super().__init__(pane)
        self.pane = pane
        self._pressed_viewer = None
        self.setAcceptDrops(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setProperty("activePane", True)

    def mousePressEvent(self, event):
        workspace = self.pane.workspace
        workspace._set_active(self.pane, emit=False)
        index = self.tabAt(event.position().toPoint())
        left = event.button() == Qt.MouseButton.LeftButton
        self._pressed_viewer = self.pane.widget(index) if left and index >= 0 else None
        super().mousePressEvent(event)
        if event.button() != Qt.MouseButton.MiddleButton:
            workspace._emit_current()

    def mouseMoveEvent(self, event):
        viewer = self._pressed_viewer
        outside = abs(event.position().y() - self.height() / 2) > self.height() / 2 + DRAG_OUT_MARGIN
        if viewer is not None and event.buttons() & Qt.MouseButton.LeftButton and outside:
            self._pressed_viewer = None
            # End the bar's own reordering before the tab leaves it.
            super().mouseReleaseEvent(QMouseEvent(
                QEvent.Type.MouseButtonRelease, event.position(), event.globalPosition(),
                Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, event.modifiers()))
            self.pane.workspace._drag_viewer(viewer, self)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._pressed_viewer = None
        super().mouseReleaseEvent(event)

    def _accepts(self, event):
        return event.mimeData().hasFormat(TAB_MIME) and self.pane.workspace._dragged is not None

    def dragEnterEvent(self, event):
        if self._accepts(event):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if self._accepts(event):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        if not self._accepts(event):
            return super().dropEvent(event)
        index = self.tabAt(event.position().toPoint())
        self.pane.workspace.move_viewer(self.pane.workspace._dragged, self.pane,
                                        index if index >= 0 else self.count())
        event.acceptProposedAction()


class ConfigPane(QTabWidget):
    """One group of config tabs. A workspace splits several of these side by side."""

    def __init__(self, workspace):
        super().__init__()
        self.workspace = workspace
        self.setProperty("documentTabs", True)
        self.setTabBar(ConfigTabBar(self))
        self.setTabBarAutoHide(True)
        self.setTabsClosable(True)
        self.setMovable(True)
        self.setDocumentMode(True)
        self.setAcceptDrops(True)
        # A click anywhere in the pane focuses something inside it, which makes it the active pane.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        bar = self.tabBar()
        bar.setDrawBase(False)
        self.tabCloseRequested.connect(lambda index: workspace.close_viewer(self.widget(index)))
        self.currentChanged.connect(lambda _index: workspace._on_pane_current_changed(self))
        bar.tabBarDoubleClicked.connect(self._on_tab_double_clicked)
        bar.customContextMenuRequested.connect(self._show_tab_menu)

    def viewers(self) -> list:
        return [self.widget(i) for i in range(self.count())]

    def _on_tab_double_clicked(self, index):
        if index >= 0:
            self.workspace.toggle_pinned(self.widget(index))

    def tab_menu(self, viewer) -> QMenu:
        workspace = self.workspace
        menu = QMenu(self)
        entries = [
            ("Unpin" if workspace.is_pinned(viewer) else "Pin", lambda: workspace.toggle_pinned(viewer), True),
            None,
            ("Close", lambda: workspace.close_viewer(viewer), True),
            ("Close Others", lambda: workspace.close_others(viewer),
             any(v is not viewer and not workspace.is_pinned(v) for v in self.viewers())),
            None,
            ("Split Right", lambda: workspace.split(viewer, Qt.Orientation.Horizontal), True),
            ("Split Down", lambda: workspace.split(viewer, Qt.Orientation.Vertical), True),
        ]
        for entry in entries:
            if entry is None:
                menu.addSeparator()
                continue
            text, handler, enabled = entry
            action = menu.addAction(text)
            action.setEnabled(enabled)
            action.triggered.connect(handler)
        return menu

    def _show_tab_menu(self, pos):
        index = self.tabBar().tabAt(pos)
        if index >= 0:
            self.tab_menu(self.widget(index)).exec(self.tabBar().mapToGlobal(pos))

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(TAB_MIME) and self.workspace._dragged is not None:
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasFormat(TAB_MIME) and self.workspace._dragged is not None:
            self.workspace.move_viewer(self.workspace._dragged, self, self.count())
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class ConfigWorkspace(QWidget):
    """Config tabs in panes that split side by side or stacked, each tab an independent ConfigViewer.

    - Clicking a file replaces the active tab unless that tab is pinned or the file is already open.
    - Opening a file in a new tab or in a pane to the right is always explicit.
    - Tabs are pinned only from the tab menu or by double-clicking the tab, and show a pin icon.
    - Tabs move between panes by dragging; a pane closes when its last tab leaves.
    - The layout (splits, tabs, pins, active tab per pane, active pane) is saved and restored exactly.
    """

    current_tab_changed = pyqtSignal(str, object)  # (rel_path, viewer) of the active pane's tab
    file_renamed = pyqtSignal(str, str)            # (old_rel, new_rel)
    dirty_state_changed = pyqtSignal(str, bool)    # (rel_path, is_dirty)
    dirty_changed = pyqtSignal(bool)               # is_dirty of current viewer
    save_requested = pyqtSignal(object)            # the viewer that saved
    config_changed = pyqtSignal()

    def __init__(self, settings_manager=None, parent=None, *, workspace=None, workspace_open=True, navigation_tree=None):
        super().__init__(parent)
        self.workspace = workspace
        self.navigation_tree = navigation_tree
        self.settings_manager = settings_manager
        self.auto_save = True
        self.btn_save = None

        self._pinned: set[ConfigViewer] = set()
        self._deferred_viewers: set[ConfigViewer] = set()
        self._restored_config_root: Optional[Path] = None
        self._restoring = False
        self._moving = False
        self._dragged: Optional[ConfigViewer] = None
        self._emitted = None  # (viewer, rel_path) last announced through current_tab_changed

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._root = self._new_splitter(Qt.Orientation.Horizontal)
        layout.addWidget(self._root)
        self._active = self._new_pane()
        self._root.addWidget(self._active)
        if not workspace_open:
            self._active.setAcceptDrops(False)
            self._active.tabBar().setAcceptDrops(False)
            return
        if navigation_tree is not None:
            navigation_tree.document_opener = self.open_from_tree

        self._disk_contents: dict[str, bytes] = {}
        self._disk_stamps = {}
        self._file_watcher = QFileSystemWatcher(self)
        self._reload_timer = QTimer(self)
        self._reload_timer.setSingleShot(True)
        self._reload_timer.setInterval(200)
        self._reload_timer.timeout.connect(self._reload_external_changes)
        self._file_watcher.fileChanged.connect(lambda _: self._reload_timer.start())
        self._file_watcher.directoryChanged.connect(lambda _: self._reload_timer.start())
        # Some filesystems do not deliver watcher events for atomic replacement.
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(750)
        self._poll_timer.timeout.connect(self._reload_external_changes)
        self._poll_timer.start()

        # Used when no tab is open, so current_viewer() is never None.
        self._fallback_viewer = ConfigViewer(
            settings_manager=self.settings_manager, parent=self, workspace=self.workspace
        )
        self._fallback_viewer.hide()

        QApplication.instance().focusChanged.connect(self._on_focus_changed)
        self._setup_shortcuts()

    # ------------------------------------------------------------------ structure

    def _new_splitter(self, orientation):
        splitter = QSplitter(orientation)
        splitter.setChildrenCollapsible(False)
        return splitter

    def _new_pane(self) -> ConfigPane:
        return ConfigPane(self)

    def panes(self) -> list[ConfigPane]:
        """Every pane, in layout order (left to right, top to bottom)."""
        found = []

        def walk(widget):
            if isinstance(widget, ConfigPane):
                found.append(widget)
            elif isinstance(widget, QSplitter):
                for i in range(widget.count()):
                    walk(widget.widget(i))

        walk(self._root)
        return found

    def active_pane(self) -> ConfigPane:
        return self._active

    def viewers(self) -> list[ConfigViewer]:
        return [v for pane in self.panes() for v in pane.viewers() if isinstance(v, ConfigViewer)]

    def count(self) -> int:
        """Number of open tabs across all panes."""
        return sum(pane.count() for pane in self.panes())

    def pane_of(self, viewer) -> Optional[ConfigPane]:
        return next((pane for pane in self.panes() if pane.indexOf(viewer) >= 0), None)

    def _viewers_for(self, rel_path: str) -> list[ConfigViewer]:
        norm = Path(rel_path).as_posix()
        return [v for v in self.viewers() if v.current_rel_path and Path(v.current_rel_path).as_posix() == norm]

    def current_viewer(self) -> ConfigViewer:
        """The active pane's current tab, or the fallback viewer if no tab is open."""
        viewer = self._active.currentWidget()
        if isinstance(viewer, ConfigViewer):
            self._materialize(viewer)
            return viewer
        return self._fallback_viewer

    def _setup_shortcuts(self):
        # Closing and splitting are File menu actions with configurable shortcuts.
        bindings = [
            (QKeySequence("Ctrl+Tab"), self.next_tab),
            (QKeySequence("Ctrl+Shift+Tab"), self.prev_tab),
        ]
        self._shortcuts = []
        for sequence, handler in bindings:
            shortcut = QShortcut(sequence, self)
            shortcut.activated.connect(handler)
            self._shortcuts.append(shortcut)

    # ------------------------------------------------------------------ active pane

    def _set_active(self, pane: ConfigPane, emit: bool = True):
        if pane is not self._active:
            self._active = pane
            self._refresh_active_style()
        if emit:
            self._emit_current()

    def _refresh_active_style(self):
        panes = self.panes()
        for pane in panes:
            bar = pane.tabBar()
            active = pane is self._active or len(panes) == 1
            if bar.property("activePane") != active:
                bar.setProperty("activePane", active)
                bar.style().unpolish(bar)
                bar.style().polish(bar)

    def _pane_containing(self, widget) -> Optional[ConfigPane]:
        while widget is not None:
            if isinstance(widget, ConfigPane):
                return widget if widget.workspace is self else None
            widget = widget.parentWidget()
        return None

    def _on_focus_changed(self, _old, new):
        if sip.isdeleted(self):
            return
        pane = self._pane_containing(new)
        if pane is not None and pane is not self._active:
            self._set_active(pane)

    def _on_pane_current_changed(self, pane: ConfigPane):
        if self._restoring or self._moving:
            return
        viewer = pane.currentWidget()
        if isinstance(viewer, ConfigViewer):
            self._materialize(viewer)  # every pane's current tab is on screen
            if self.isVisible() and getattr(viewer, "_choices_stale", False):
                viewer._choices_stale = False
                viewer._render_boxes()
        if pane is self._active:
            self._emit_current()

    def _emit_current(self):
        """Announce the active tab when it, or the file it shows, has changed."""
        if self._restoring or self._moving:
            return
        viewer = self.current_viewer()
        rel = (viewer.current_rel_path or "") if viewer is not self._fallback_viewer else ""
        key = (viewer, rel)
        if key == self._emitted:
            return
        self._emitted = key
        self.current_tab_changed.emit(rel, viewer)
        self.dirty_changed.emit(viewer.is_dirty if viewer is not self._fallback_viewer else False)

    def focus_viewer(self, viewer: ConfigViewer):
        pane = self.pane_of(viewer)
        if pane is None:
            return
        self._set_active(pane, emit=False)
        self._materialize(viewer)
        pane.setCurrentWidget(viewer)
        self._emit_current()

    # ------------------------------------------------------------------ opening

    def open_from_tree(self, file_path, rel_path, new_tab):
        """Open a clicked file now and keep the replaced config if a double-click follows."""
        if new_tab:
            self.open_file(file_path, rel_path, OPEN_TAB)
            return None
        pane = self._active
        previous = pane.currentWidget()
        if previous is None:
            self.open_file(file_path, rel_path)
            return None
        old_path, old_rel = previous.current_path, previous.current_rel_path
        scroll = previous.scroll.verticalScrollBar().value()
        viewer = self.open_file(file_path, rel_path)
        if self._active is not pane:
            def open_in_original_pane():
                if not sip.isdeleted(pane) and not sip.isdeleted(viewer) and self.current_viewer() is viewer:
                    self._set_active(pane, emit=False)
                    self.open_file(file_path, rel_path, OPEN_TAB)

            return open_in_original_pane
        if old_path is None or viewer is not previous or viewer.current_rel_path == old_rel:
            return None
        opened_rel = viewer.current_rel_path

        def keep_previous():
            if (sip.isdeleted(viewer) or self._active is not pane or pane.currentWidget() is not viewer
                    or viewer.current_rel_path != opened_rel or not old_path.is_file()):
                return
            if not any(other.current_rel_path == old_rel for other in pane.viewers()):
                self._insert_deferred_viewer(pane, pane.indexOf(viewer), old_path, old_rel, scroll=scroll)

        return keep_previous

    def open_file(self, file_path: Path | str, rel_path: str, target: str = OPEN_HERE) -> ConfigViewer:
        """Open a config.

        OPEN_HERE focuses the file's tab if it is open, else shows it in the active tab, or in a new tab
        beside it when that tab is pinned or holds edits it cannot save. OPEN_TAB focuses the file's tab
        in the active pane, else opens a new tab there. OPEN_SPLIT opens it in a new pane to the right.
        """
        if target not in (OPEN_HERE, OPEN_TAB, OPEN_SPLIT):
            raise ValueError(f"Unknown open target: {target}")
        norm = Path(rel_path).as_posix()
        pane = self._active
        if target == OPEN_SPLIT:
            return self._open_in_new_tab(self._insert_pane(pane, Qt.Orientation.Horizontal), file_path, norm)

        existing = self._viewers_for(norm)
        if target == OPEN_TAB:
            existing = [v for v in existing if self.pane_of(v) is pane]
        else:
            existing.sort(key=lambda v: self.pane_of(v) is not pane)  # prefer the active pane
        if existing:
            viewer = existing[0]
            if viewer in self._deferred_viewers:
                self._materialize(viewer)
            self.focus_viewer(viewer)
            return viewer

        current = pane.currentWidget()
        if target == OPEN_HERE and isinstance(current, ConfigViewer) and current not in self._pinned:
            current.flush_pending_save()
            if not current.is_dirty:
                current.load_file(Path(file_path), norm)
                self._update_tab(current)
                self._sync_file_watches()
                self._emit_current()
                return current
        return self._open_in_new_tab(pane, file_path, norm)

    def _open_in_new_tab(self, pane: ConfigPane, file_path, norm: str) -> ConfigViewer:
        viewer = self._create_viewer()
        viewer.load_file(Path(file_path), norm)
        self._set_active(pane, emit=False)
        index = pane.currentIndex() + 1 if pane.count() else 0
        pane.insertTab(index, viewer, tab_label(norm))
        self._update_tab(viewer)
        pane.setCurrentWidget(viewer)
        self._emit_current()
        self._sync_file_watches()
        return viewer

    def _create_viewer(self) -> ConfigViewer:
        viewer = ConfigViewer(
            settings_manager=self.settings_manager, parent=self, workspace=self.workspace
        )
        viewer.navigation_tree = self.navigation_tree
        viewer.auto_save = self.auto_save
        viewer.btn_save = self.btn_save
        viewer.config_changed.connect(self.config_changed.emit)
        viewer.save_requested.connect(lambda v=viewer: self._remember_saved_file(v))
        viewer.save_requested.connect(lambda v=viewer: self.save_requested.emit(v))
        viewer.dirty_state_changed.connect(lambda _p, d, v=viewer: self._on_viewer_dirty_changed(v, d))
        viewer.dirty_changed.connect(lambda d, v=viewer: self._on_viewer_dirty_changed(v, d))
        viewer.file_renamed.connect(self._on_viewer_file_renamed)
        viewer.dir_renamed.connect(self.on_dir_renamed)
        return viewer

    def _materialize(self, viewer):
        if viewer not in self._deferred_viewers:
            return
        self._deferred_viewers.remove(viewer)
        viewer.load_file(viewer.current_path, viewer.current_rel_path)
        viewer.scroll.verticalScrollBar().setValue(viewer._deferred_scroll)
        # Loading already discovers the current config generation.
        self._sync_file_watches()

    # ------------------------------------------------------------------ panes

    def _insert_pane(self, pane: ConfigPane, orientation) -> ConfigPane:
        """A new empty pane after `pane`, splitting the space `pane` had."""
        parent = pane.parentWidget()
        index = parent.indexOf(pane)
        new = self._new_pane()
        if parent.count() == 1 or parent.orientation() == orientation:
            sizes = parent.sizes()
            parent.setOrientation(orientation)
            parent.insertWidget(index + 1, new)
            if sum(sizes):
                half = sizes[index] // 2
                sizes[index] -= half
                sizes.insert(index + 1, half)
                parent.setSizes(sizes)
        else:
            sizes = parent.sizes()
            nested = self._new_splitter(orientation)
            parent.replaceWidget(index, nested)
            nested.addWidget(pane)
            nested.addWidget(new)
            pane.show()
            parent.setSizes(sizes)
            nested.setSizes([1, 1])
        self._refresh_active_style()
        return new

    def _remove_pane(self, pane: ConfigPane):
        """Drop an empty pane and fold away splitters left with a single child."""
        panes = self.panes()
        if len(panes) == 1:
            return
        position = panes.index(pane)
        splitter = pane.parentWidget()
        pane.setParent(None)
        pane.deleteLater()
        while splitter is not self._root and splitter.count() == 1:
            child, outer = splitter.widget(0), splitter.parentWidget()
            outer.replaceWidget(outer.indexOf(splitter), child)
            child.show()
            splitter.deleteLater()
            splitter = outer
        if self._root.count() == 1 and isinstance(self._root.widget(0), QSplitter):
            inner = self._root.widget(0)
            sizes = inner.sizes()
            self._root.setOrientation(inner.orientation())
            for child in [inner.widget(i) for i in range(inner.count())]:
                self._root.addWidget(child)
            inner.setParent(None)
            inner.deleteLater()
            self._root.setSizes(sizes)
        if pane is self._active:
            remaining = self.panes()
            self._active = remaining[min(position, len(remaining) - 1)]
        self._refresh_active_style()

    def split(self, viewer: ConfigViewer, orientation=Qt.Orientation.Horizontal) -> Optional[ConfigViewer]:
        """Show `viewer`'s file in a new pane beside its own (right, or below for vertical)."""
        pane = self.pane_of(viewer)
        if pane is None or not viewer.current_path:
            return None
        viewer.flush_pending_save()  # the copy reads the file as it now is
        return self._open_in_new_tab(self._insert_pane(pane, orientation),
                                     viewer.current_path, viewer.current_rel_path)

    def split_current(self):
        viewer = self._active.currentWidget()
        if isinstance(viewer, ConfigViewer):
            self.split(viewer, Qt.Orientation.Horizontal)

    def move_viewer(self, viewer: ConfigViewer, pane: ConfigPane, index: int):
        """Move a tab to `index` in `pane`, which may be the pane it is already in."""
        source = self.pane_of(viewer)
        if source is None:
            return
        if source is pane:
            source.tabBar().moveTab(source.indexOf(viewer), max(0, min(index, source.count() - 1)))
        else:
            self._moving = True
            try:
                source.removeTab(source.indexOf(viewer))
                pane.insertTab(max(0, min(index, pane.count())), viewer, tab_label(viewer.current_rel_path or ""))
                self._update_tab(viewer)
            finally:
                self._moving = False
            if source.count() == 0:
                self._remove_pane(source)
        self._set_active(pane, emit=False)
        pane.setCurrentWidget(viewer)
        self._emit_current()

    def _drag_viewer(self, viewer: ConfigViewer, bar: ConfigTabBar):
        mime = QMimeData()
        mime.setData(TAB_MIME, b"config-tab")
        drag = QDrag(bar)
        drag.setMimeData(mime)
        index = bar.pane.indexOf(viewer)
        if index >= 0:
            drag.setPixmap(bar.grab(bar.tabRect(index)))
        self._dragged = viewer
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            self._dragged = None

    # ------------------------------------------------------------------ pins and tab text

    def is_pinned(self, viewer) -> bool:
        return viewer in self._pinned

    def set_pinned(self, viewer: ConfigViewer, pinned: bool):
        (self._pinned.add if pinned else self._pinned.discard)(viewer)
        self._update_tab(viewer)

    def toggle_pinned(self, viewer: ConfigViewer):
        self.set_pinned(viewer, viewer not in self._pinned)

    def _update_tab(self, viewer: ConfigViewer):
        pane = self.pane_of(viewer)
        if pane is None:
            return
        index = pane.indexOf(viewer)
        rel = viewer.current_rel_path or ""
        pane.setTabText(index, tab_label(rel) + (" ●" if viewer.is_dirty else ""))
        pane.setTabToolTip(index, rel)
        pane.setTabIcon(index, svg_icon("pin", PIN_ICON_COLORS, 14) if viewer in self._pinned else QIcon())

    def refresh_icons(self):
        """Re-render pin icons in the current theme's colors."""
        for viewer in self.viewers():
            self._update_tab(viewer)

    # ------------------------------------------------------------------ closing

    def _confirm_close(self, viewer: ConfigViewer) -> bool:
        viewer.flush_pending_save()  # auto-save edits typed just before closing, without a prompt
        if not viewer.is_dirty:
            return True
        name = Path(viewer.current_rel_path or "").name or "Configuration"
        res = QMessageBox.question(
            self,
            "Unsaved Changes",
            f"Save changes to '{name}' before closing?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if res == QMessageBox.StandardButton.Save:
            return viewer.save_to_disk()
        return res == QMessageBox.StandardButton.Discard

    def _discard(self, viewer: ConfigViewer):
        pane = self.pane_of(viewer)
        self._pinned.discard(viewer)
        self._deferred_viewers.discard(viewer)
        pane.removeTab(pane.indexOf(viewer))
        viewer.deleteLater()
        if pane.count() == 0:
            self._remove_pane(pane)

    def close_viewer(self, viewer) -> bool:
        """Close a tab, prompting if it has unsaved edits. Returns True if it closed."""
        if not isinstance(viewer, ConfigViewer) or self.pane_of(viewer) is None:
            return False
        if not self._confirm_close(viewer):
            return False
        self._discard(viewer)
        self._sync_file_watches()
        self._emit_current()
        return True

    def close_current_tab(self) -> bool:
        return self.close_viewer(self._active.currentWidget())

    def close_others(self, viewer: ConfigViewer):
        """Close the other unpinned tabs in `viewer`'s pane."""
        pane = self.pane_of(viewer)
        for other in pane.viewers() if pane else []:
            if other is not viewer and other not in self._pinned and not self.close_viewer(other):
                break

    def close_tabs_matching(self, predicate: Callable[[str], bool]) -> None:
        """Close every tab whose rel_path matches predicate, without save prompts."""
        for viewer in self.viewers():
            if viewer.current_rel_path and predicate(viewer.current_rel_path):
                self._discard(viewer)
        self._sync_file_watches()
        self._emit_current()

    def next_tab(self):
        pane = self._active
        if pane.count() > 1:
            pane.setCurrentIndex((pane.currentIndex() + 1) % pane.count())

    def prev_tab(self):
        pane = self._active
        if pane.count() > 1:
            pane.setCurrentIndex((pane.currentIndex() - 1) % pane.count())

    # ------------------------------------------------------------------ viewer events

    def _on_viewer_dirty_changed(self, viewer: ConfigViewer, is_dirty: bool):
        if not viewer.current_rel_path:
            return
        self._update_tab(viewer)
        self.dirty_state_changed.emit(Path(viewer.current_rel_path).as_posix(), is_dirty)
        if viewer is self._active.currentWidget():
            self.dirty_changed.emit(is_dirty)

    def _on_viewer_file_renamed(self, old_rel: str, new_rel: str):
        """Point every tab of a renamed config at its new path."""
        old_norm, new_norm = Path(old_rel).as_posix(), Path(new_rel).as_posix()
        for viewer in self.viewers():
            rel = Path(viewer.current_rel_path or "").as_posix()
            if rel == old_norm:
                viewer.current_path = Path(str(viewer.current_path)[:-len(old_norm)]) / new_norm
                viewer.current_rel_path = new_norm
            if rel in (old_norm, new_norm):
                self._update_tab(viewer)
        self.file_renamed.emit(old_rel, new_rel)
        self._sync_file_watches()

    def on_dir_renamed(self, old_dir_rel: str, new_dir_rel: str):
        """Update open tabs when an entire directory/group is renamed."""
        old_prefix = Path(old_dir_rel).as_posix().rstrip("/") + "/"
        new_prefix = Path(new_dir_rel).as_posix().rstrip("/") + "/"
        rels = dict.fromkeys(Path(v.current_rel_path).as_posix() for v in self.viewers() if v.current_rel_path)
        for old_rel in rels:
            if old_rel.startswith(old_prefix):
                self._on_viewer_file_renamed(old_rel, new_prefix + old_rel[len(old_prefix):])

    # ------------------------------------------------------------------ disk synchronization

    def refresh_component_choices(self) -> None:
        """Refresh open config forms after installed component files change."""
        self.invalidate_component_choices()
        if self.isVisible():
            self.refresh_visible_choices()

    def invalidate_component_choices(self):
        for viewer in self.viewers() + [self._fallback_viewer]:
            if viewer not in self._deferred_viewers and (viewer.current_path or viewer.raw_data):
                viewer._choices_stale = True

    def refresh_visible_choices(self):
        refreshed = False
        for viewer in [pane.currentWidget() for pane in self.panes()] + [self._fallback_viewer]:
            if isinstance(viewer, ConfigViewer) and getattr(viewer, "_choices_stale", False):
                viewer._choices_stale = False
                viewer._render_boxes()
                refreshed = True
        return refreshed

    def reload_open_files(self) -> None:
        """Reload clean tabs on explicit refresh, retaining unsaved form edits."""
        from .config_panel.catalogs import invalidate_config_tree
        invalidate_config_tree()
        for viewer in self.viewers() + [self._fallback_viewer]:
            if viewer in self._deferred_viewers or not (viewer.current_path or viewer.raw_data):
                continue
            viewer.reload_data(force_tree_refresh=False)
            if not viewer.is_dirty and viewer.current_path and viewer.current_path.is_file():
                try:
                    self._disk_contents[str(viewer.current_path)] = viewer.current_path.read_bytes()
                except OSError:
                    pass
        self._sync_file_watches()
        self.config_changed.emit()

    def _loaded_paths(self) -> set[str]:
        return {str(v.current_path) for v in self.viewers() if v not in self._deferred_viewers and v.current_path}

    def _sync_file_watches(self):
        files = self._loaded_paths()
        desired = {p for p in files if Path(p).is_file()} | {str(Path(p).parent) for p in files if Path(p).parent.is_dir()}
        watched = set(self._file_watcher.files()) | set(self._file_watcher.directories())
        if watched - desired:
            self._file_watcher.removePaths(list(watched - desired))
        if desired - watched:
            self._file_watcher.addPaths(list(desired - watched))
        self._disk_contents = {p: value for p, value in self._disk_contents.items() if p in files}
        for path in files:
            if path not in self._disk_contents and Path(path).is_file():
                try:
                    self._disk_contents[path] = Path(path).read_bytes()
                except OSError:
                    pass

    def _remember_saved_file(self, viewer: ConfigViewer):
        """Record a save, and show it in the file's other clean tabs."""
        if viewer.current_path and viewer.current_path.is_file():
            self._disk_contents[str(viewer.current_path)] = viewer.current_path.read_bytes()
            for other in self.viewers():
                if (other is not viewer and other not in self._deferred_viewers and not other.is_dirty
                        and other.current_path == viewer.current_path):
                    other.reload_data(force_tree_refresh=False)
        self._sync_file_watches()

    def _reload_external_changes(self):
        viewers = self.viewers()
        paths = self._loaded_paths()
        self._disk_stamps = {path: stamp for path, stamp in self._disk_stamps.items() if path in paths}
        watch_changed = False
        for path in paths:
            try:
                stat = Path(path).stat()
                stamp = stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
                if self._disk_stamps.get(path) == stamp:
                    continue
                watch_changed = True
                contents = Path(path).read_bytes()
            except OSError:
                watch_changed |= self._disk_stamps.pop(path, None) is not None
                continue
            if self._disk_contents.get(path) == contents:
                self._disk_stamps[path] = stamp
                continue
            matching = [v for v in viewers if v not in self._deferred_viewers and str(v.current_path) == path]
            if any(v.is_dirty for v in matching):
                continue  # Never overwrite an unsaved form.
            for viewer in matching:
                viewer.reload_data(force_tree_refresh=True)
            self._disk_contents[path] = contents
            self._disk_stamps[path] = stamp
            if self.current_viewer() in matching:
                self.config_changed.emit()
        if watch_changed:
            self._sync_file_watches()  # Atomic saves replace the watched inode.

    # ------------------------------------------------------------------ session layout

    def layout_state(self) -> dict:
        """The split structure, each pane's tabs and pins, and the active pane, for the session file."""
        def node(widget):
            if isinstance(widget, QSplitter):
                horizontal = widget.orientation() == Qt.Orientation.Horizontal
                return {"split": "horizontal" if horizontal else "vertical", "sizes": widget.sizes(),
                        "children": [node(widget.widget(i)) for i in range(widget.count())]}
            tabs = [{"path": Path(v.current_rel_path).as_posix(), "pinned": v in self._pinned}
                    for v in widget.viewers() if isinstance(v, ConfigViewer) and v.current_rel_path]
            return {"tabs": tabs, "current": max(widget.currentIndex(), 0)}

        return {"root": node(self._root), "active": self.panes().index(self._active)}

    def restore_layout(self, config_root, state) -> bool:
        """Rebuild a saved layout, loading only each pane's visible tab. False if nothing was restorable."""
        if self.count():
            raise ValueError("Restore requires an empty config workspace")
        root_dir = Path(config_root)
        tree = _restorable(state.get("root") if isinstance(state, dict) else None, root_dir, [0])
        if tree is None:
            return False
        self._restored_config_root = root_dir
        leaves = []
        self._restoring = True
        try:
            for pane in self.panes():
                pane.setParent(None)
                pane.deleteLater()
            if "children" in tree:
                self._root.setOrientation(_ORIENTATIONS[tree["split"]])
                for child in tree["children"]:
                    self._build(child, self._root, root_dir, leaves)
                self._root.setSizes(tree["sizes"])
            else:
                self._build(tree, self._root, root_dir, leaves)
            wanted = state.get("active")
            self._active = next((pane for pane, index in leaves if index == wanted), leaves[0][0])
        finally:
            self._restoring = False
        for pane in self.panes():
            if isinstance(pane.currentWidget(), ConfigViewer):
                self._materialize(pane.currentWidget())
        self._refresh_active_style()
        self._emit_current()
        return True

    def _build(self, node, splitter: QSplitter, root_dir: Path, leaves: list):
        if "children" in node:
            nested = self._new_splitter(_ORIENTATIONS[node["split"]])
            splitter.addWidget(nested)
            for child in node["children"]:
                self._build(child, nested, root_dir, leaves)
            nested.setSizes(node["sizes"])
            return
        pane = self._new_pane()
        splitter.addWidget(pane)
        leaves.append((pane, node["index"]))
        for tab in node["tabs"]:
            self._insert_deferred_viewer(pane, pane.count(), root_dir / tab["path"], tab["path"], pinned=tab["pinned"])
        pane.setCurrentIndex(node["current"])

    def _insert_deferred_viewer(self, pane, index, path, rel_path, *, pinned=False, scroll=0):
        viewer = self._create_viewer()
        viewer._deferred_load = True
        viewer._deferred_scroll = scroll
        viewer.current_path = path
        viewer.current_rel_path = rel_path
        self._deferred_viewers.add(viewer)
        if pinned:
            self._pinned.add(viewer)
        pane.insertTab(index, viewer, tab_label(rel_path))
        self._update_tab(viewer)


def _restorable(node, root_dir: Path, counter: list) -> Optional[dict]:
    """A saved layout node with missing files, empty panes and one-child splits removed, or None.

    Each pane keeps its position in the saved layout as "index", so the active pane can be found again.
    """
    if not isinstance(node, dict):
        return None
    if "children" in node:
        children = node.get("children")
        if not isinstance(children, list):
            return None
        sizes = node.get("sizes")
        if not (isinstance(sizes, list) and len(sizes) == len(children)
                and all(isinstance(s, int) and s > 0 for s in sizes)):
            sizes = [1] * len(children)
        kept = [(child, size) for child, size in
                ((_restorable(c, root_dir, counter), s) for c, s in zip(children, sizes)) if child is not None]
        if not kept:
            return None
        if len(kept) == 1:
            return kept[0][0]
        split = node.get("split") if node.get("split") in _ORIENTATIONS else "horizontal"
        return {"split": split, "sizes": [s for _, s in kept], "children": [c for c, _ in kept]}
    index = counter[0]
    counter[0] += 1
    saved = node.get("tabs")
    saved = saved if isinstance(saved, list) else []
    current = node.get("current")
    current_path = saved[current].get("path") if (
        isinstance(current, int) and 0 <= current < len(saved) and isinstance(saved[current], dict)) else None
    tabs, seen = [], set()
    for tab in saved:
        path = tab.get("path") if isinstance(tab, dict) else None
        if isinstance(path, str) and path not in seen and (root_dir / path).is_file():
            seen.add(path)
            tabs.append({"path": path, "pinned": tab.get("pinned") is True})
    if not tabs:
        return None
    paths = [t["path"] for t in tabs]
    return {"tabs": tabs, "current": paths.index(current_path) if current_path in paths else 0, "index": index}
