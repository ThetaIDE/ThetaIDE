"""Shared document and run titles with one menu per level of the path."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from PyQt6 import sip
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QWidget

from .widgets import ElidedLabel


@dataclass
class BreadcrumbChoice:
    label: str
    activate: Callable[[], None] | None = None
    children: Callable[[], Iterable["BreadcrumbChoice"]] | None = None
    current: bool = False


def _fill_menu(menu, choices):
    # Submenus are populated only when opened, including directories loaded on demand.
    for choice in choices:
        text = choice.label.replace("&", "&&")
        if choice.children is not None:
            submenu = menu.addMenu(text)
            if choice.current:
                submenu.menuAction().setCheckable(True)
                submenu.menuAction().setChecked(True)
            submenu.aboutToShow.connect(lambda m=submenu, c=choice: _fill_branch(m, c))
        elif choice.activate is not None:
            action = menu.addAction(text, choice.activate)
            action.setCheckable(choice.current)
            action.setChecked(choice.current)


def _fill_branch(menu, choice):
    menu.clear()
    if choice.activate is not None:
        menu.addAction("Open " + choice.label.replace("&", "&&"), choice.activate)
        menu.addSeparator()
    _fill_menu(menu, choice.children())
    if not menu.actions():
        menu.addAction("No items").setEnabled(False)


def populate_choice_menu(menu, choices):
    menu.clear()
    _fill_menu(menu, choices())
    if not menu.actions():
        menu.addAction("No items").setEnabled(False)


def tree_path(item):
    path = []
    while item is not None:
        path.append(item)
        item = item.parent()
    return path[::-1]


def tree_choices(tree, current, depth, activate, *, openable, branch=None, load=None):
    """Offer the siblings at a title level, using the panel's own tree rows."""
    if current is not None and sip.isdeleted(current):
        return
    path = tree_path(current)
    if depth and len(path) < depth:
        return
    parent = path[depth - 1] if depth else tree.invisibleRootItem()

    def children(parent):
        if sip.isdeleted(parent):
            return
        if load is not None and parent is not tree.invisibleRootItem():
            load(parent)
        for index in range(parent.childCount()):
            item = parent.child(index)
            can_open = openable(item)
            has_children = branch(item) if branch else bool(item.childCount())
            if can_open or has_children:
                def open_item(item=item):
                    if not sip.isdeleted(item):
                        activate(item)

                yield BreadcrumbChoice(item.text(0), open_item if can_open else None,
                                       (lambda item=item: children(item)) if has_children else None, item in path)

    yield from children(parent)


class BreadcrumbButton(QPushButton):
    """A keyboard-accessible heading that can shrink in a narrow pane."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setObjectName("breadcrumbButton")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._caption = text

    def text(self):
        return self._caption

    def setText(self, text):
        self._caption = text
        self.setAccessibleName(text)
        self._elide()
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def _elide(self):
        width = max(0, self.contentsRect().width() - 4)
        caption = self.fontMetrics().elidedText(self._caption, Qt.TextElideMode.ElideMiddle, width)
        super().setText(caption.replace("&", "&&"))

    def sizeHint(self):
        hint = super().sizeHint()
        hint.setWidth(self.fontMetrics().horizontalAdvance(self._caption) + 6)
        return hint

    def minimumSizeHint(self):
        hint = self.sizeHint()
        hint.setWidth(min(hint.width(), 32))
        return hint

    def set_choices(self, choices):
        if self.menu() is not None:
            old = self.menu()
            self.setMenu(None)
            old.deleteLater()
        if choices is None:
            self.unsetCursor()
            return
        menu = QMenu(self)
        menu.aboutToShow.connect(lambda: populate_choice_menu(menu, choices))
        self.setMenu(menu)
        self.setCursor(Qt.CursorShape.PointingHandCursor)


class BreadcrumbTitle(QWidget):
    def __init__(self, text="", parent=None, *, leading_separator=False):
        super().__init__(parent)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(6)
        self.row.addStretch()
        self.leading_separator = leading_separator
        self.buttons = []
        self._owned = []
        self.setText(text)

    def text(self):
        return " / ".join(button.text() for button in self.buttons)

    def setText(self, text):
        self.set_path([text])

    def set_path(self, labels, choices=None, *, buttons=None, editors=None):
        labels = tuple(labels)
        widgets = (buttons or {}, editors or {})
        if (labels == getattr(self, "_labels", None) and widgets == self._widgets
                and (choices is None) == (self._choices is None)):
            self._choices = choices
            return
        self._labels = labels
        self._widgets = widgets
        self._choices = choices
        for item in reversed(range(self.row.count() - 1)):
            widget = self.row.takeAt(item).widget()
            widget.hide()
        for widget in self._owned:
            widget.deleteLater()
        self._owned = []
        self.buttons = []
        for index, text in enumerate(labels):
            if index or self.leading_separator:
                separator = QLabel("/")
                separator.setObjectName("heading")
                separator.setProperty("typographyRole", "breadcrumb")
                self._insert(separator, owned=True)
            button = (buttons or {}).get(index)
            if button is None:
                button = BreadcrumbButton() if choices is not None else ElidedLabel()
                if isinstance(button, QLabel):
                    button.setObjectName("heading")
                    button.setTextFormat(Qt.TextFormat.PlainText)
                self._owned.append(button)
            button.setProperty("typographyRole", "breadcrumb" if index < len(labels) - 1 else "document")
            button.setText(text)
            button.setToolTip(" / ".join(labels[:index + 1]))
            if isinstance(button, BreadcrumbButton):
                button.set_choices(None if choices is None else lambda i=index: self._choices(i))
            self.buttons.append(button)
            self._insert(button)
            if editor := (editors or {}).get(index):
                self.row.insertWidget(self.row.count() - 1, editor)
                editor.hide()

    def _insert(self, widget, *, owned=False):
        self.row.insertWidget(self.row.count() - 1, widget)
        widget.show()
        if owned:
            self._owned.append(widget)

    def set_tree_path(self, tree, item, activate, *, openable, fallback="", **kwargs):
        path = tree_path(item)
        if not path:
            self.set_path([fallback], lambda depth: tree_choices(tree, None, depth, activate,
                                                                 openable=openable, **kwargs))
            return
        self.set_path([row.text(0) for row in path],
                      lambda depth: tree_choices(tree, tree.currentItem() if sip.isdeleted(item) else item,
                                                 depth, activate, openable=openable, **kwargs))


def reveal_tree_item(tree, item):
    """Reveal a menu selection before triggering the tree's normal selection handler."""
    for parent in tree_path(item)[:-1]:
        parent.setExpanded(True)
    tree.setCurrentItem(item)
    tree.scrollToItem(item)
