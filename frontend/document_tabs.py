"""Horizontal document tabs for panels with one shared editor or reader."""

from PyQt6.QtCore import QSignalBlocker, Qt
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QMenu, QTabBar, QToolButton, QWidget

from .breadcrumbs import populate_choice_menu
from .tree_tools import ExplorerTree


TAB_HEIGHT = 34


class DocumentTree(ExplorerTree):
    """Open immediately and retain the previous tab if Qt reports a double-click."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.document_mouse_selection = False
        self._double_click = False
        self._document_row = None
        self._open_document = None
        self._last_click = None

    def set_document_clicks(self, document_row, open_document):
        """Bind openable rows to a handler that can return a callback for retaining the replaced tab."""
        if self._document_row is None:
            self.itemClicked.connect(self._open_single_click)
        self._document_row = document_row
        self._open_document = open_document

    def _clicked_document(self, event):
        if self._document_row is None or event.button() != Qt.MouseButton.LeftButton or event.modifiers():
            return None
        item = self.itemAt(event.position().toPoint())
        return item if item is not None and self._document_row(item) else None

    def mousePressEvent(self, event):
        self._double_click = False
        self._last_click = None
        self._press_position = event.position()
        self.document_mouse_selection = self._clicked_document(event) is not None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self.document_mouse_selection |= self._double_click
        try:
            super().mouseReleaseEvent(event)
        finally:
            self.document_mouse_selection = False
            self._double_click = False

    def mouseDoubleClickEvent(self, event):
        item = self._clicked_document(event)
        previous = self._last_click
        self._last_click = None
        # Opening the first file can rebuild or expand the tree before the second press.
        same_click = False
        if previous is not None and event.button() == Qt.MouseButton.LeftButton and not event.modifiers():
            offset = event.position() - previous[0]
            same_click = max(abs(offset.x()), abs(offset.y())) <= QApplication.styleHints().mouseDoubleClickDistance()
        if not same_click and item is None:
            super().mouseDoubleClickEvent(event)
            return
        self.document_mouse_selection = False
        self._double_click = True
        if same_click:
            keep_previous = previous[1]
            if keep_previous is not None:
                keep_previous()
        else:
            self._open_document(item, True)
        event.accept()

    def _open_single_click(self, item, _column):
        if self.document_mouse_selection and not self._double_click:
            self._last_click = (self._press_position, self._open_document(item, False))


class DocumentTabBar(QTabBar):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("documentTabs", True)

    def sizeHint(self):
        hint = super().sizeHint()
        hint.setHeight(TAB_HEIGHT)
        return hint

    def tabSizeHint(self, index):
        hint = super().tabSizeHint(index)
        hint.setHeight(TAB_HEIGHT)
        return hint

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            index = self.tabAt(event.position().toPoint())
            if index >= 0:
                self.tabCloseRequested.emit(index)
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.MiddleButton:
            super().mouseReleaseEvent(event)


class DocumentTabs(QWidget):
    """Track open items by key. The panel owns document loading and saving.

    ``activate(key)`` displays an item, or clears the view for None. Return
    False to keep the current view, for example when its edits cannot be saved.
    After displaying an item, the panel calls ``show_document`` to select its tab.
    """

    def __init__(self, activate, choices, parent=None):
        super().__init__(parent)
        self.setObjectName("documentTabStrip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._activate = activate
        self.current_key = None
        self._scroll_positions = {}
        self.bar = DocumentTabBar(self)
        self.bar.setDrawBase(False)
        self.bar.setExpanding(False)
        self.bar.setMovable(True)
        self.bar.setTabsClosable(True)
        self.bar.setUsesScrollButtons(True)
        self.bar.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.bar.setFixedHeight(TAB_HEIGHT)
        self.bar.currentChanged.connect(self._select)
        self.bar.tabBarClicked.connect(self._select_parked)
        self.bar.tabCloseRequested.connect(self._close)
        self._set_active_style(False)

        self.open_button = QToolButton(self)
        self.open_button.setObjectName("openDocumentTab")
        self.open_button.setText("+")
        self.open_button.setToolTip("Open in a new tab")
        self.open_button.setAccessibleName("Open in a new tab")
        self.open_button.setFixedSize(TAB_HEIGHT, TAB_HEIGHT)
        menu = QMenu(self.open_button)
        menu.aboutToShow.connect(lambda: populate_choice_menu(menu, choices))
        self.open_button.setMenu(menu)
        self.open_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.bar)
        layout.addWidget(self.open_button)
        layout.addStretch(1)
        self.hide()

    def keys(self):
        return [self.bar.tabData(i) for i in range(self.bar.count())]

    def _index(self, key):
        return next((i for i in range(self.bar.count()) if self.bar.tabData(i) == key), -1)

    def _set_active_style(self, active):
        if self.bar.property("documentActive") != active:
            self.bar.setProperty("documentActive", active)
            self.bar.style().unpolish(self.bar)
            self.bar.style().polish(self.bar)
            self.bar.update()

    def open_from_tree(self, open_document, new_tab, *, scroll=None):
        """Open now and capture the replaced tab for the double-click handler."""
        if new_tab or self.current_key is None:
            open_document(new_tab)
            return None
        previous = self.current_key
        index = self._index(previous)
        title = self.bar.tabText(index)
        tooltip = self.bar.tabToolTip(index)
        open_document(False)
        current = self.current_key
        if self._index(previous) >= 0 or self._index(current) != index:
            return None

        def keep_previous():
            current_index = self._index(current)
            if current_index < 0 or self.current_key != current or self._index(previous) >= 0:
                return
            with QSignalBlocker(self.bar):
                self.bar.insertTab(current_index, title)
                self.bar.setTabData(current_index, previous)
                self.bar.setTabToolTip(current_index, tooltip)
                self.bar.setCurrentIndex(current_index + 1)
            if scroll is not None:
                self._scroll_positions[previous] = scroll
            self.setVisible(self.bar.count() >= 2)

        return keep_previous

    def show_document(self, key, title, tooltip=None, *, scroll=None, new_tab=False):
        """Select this tab and return its last scroll position, if supplied by the reader."""
        if scroll is not None and self.current_key is not None:
            self._scroll_positions[self.current_key] = scroll
        with QSignalBlocker(self.bar):
            index = self._index(key)
            if index < 0:
                index = -1 if new_tab else self._index(self.current_key)
                if index < 0:
                    index = self.bar.insertTab(self.bar.currentIndex() + 1, title)
                else:
                    self._scroll_positions.pop(self.current_key, None)
                self.bar.setTabData(index, key)
            self.bar.setTabText(index, title)
            self.bar.setTabToolTip(index, tooltip or title)
            self.bar.setCurrentIndex(index)
        self.current_key = key
        self._set_active_style(True)
        self.setVisible(self.bar.count() >= 2)
        return self._scroll_positions.get(key, 0)

    def park(self):
        """Keep the tabs available while the panel shows a view with no document."""
        self.current_key = None
        self._set_active_style(False)

    def rename(self, old, new, title, tooltip=None):
        index = self._index(old)
        if index >= 0:
            self.bar.setTabData(index, new)
            self.bar.setTabText(index, title)
            self.bar.setTabToolTip(index, tooltip or title)
            if self.current_key == old:
                self.current_key = new
            if old in self._scroll_positions:
                self._scroll_positions[new] = self._scroll_positions.pop(old)

    def remove_matching(self, matches):
        """Drop missing items, switching to the nearest surviving tab if needed."""
        keys = self.keys()
        removed = {key for key in keys if matches(key)}
        if self.current_key in removed:
            index = keys.index(self.current_key)
            neighbors = keys[index + 1:] + keys[:index][::-1]
            target = next((key for key in neighbors if key not in removed), None)
            if self._activate(target) is False:
                return False
            if target is None:
                self.park()
        with QSignalBlocker(self.bar):
            for index in reversed(range(self.bar.count())):
                if self.bar.tabData(index) in removed:
                    self.bar.removeTab(index)
        for key in removed:
            self._scroll_positions.pop(key, None)
        self.setVisible(self.bar.count() >= 2)
        return True

    def _select(self, index):
        key = self.bar.tabData(index)
        if key is not None and key != self.current_key and self._activate(key) is False:
            with QSignalBlocker(self.bar):
                self.bar.setCurrentIndex(self._index(self.current_key))

    def _select_parked(self, index):
        if self.current_key is None and index == self.bar.currentIndex():
            self._select(index)

    def _close(self, index):
        key = self.bar.tabData(index)
        return self.remove_matching(lambda item: item == key)

    def close_current_tab(self):
        if self.current_key is not None:
            return self._close(self._index(self.current_key))
        return False
