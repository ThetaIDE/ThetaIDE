"""Knowledge Base panel: one large button per knowledge space.

Most spaces are sidebar tabs, and a space is shown only while its tab exists. A plugin makes its panel a
space by passing ``knowledge`` (a one-line description) to ``add_sidebar_tab``, so plugin spaces appear
and disappear as their plugins are enabled or disabled; they come after the core spaces, in sidebar order.
Project Docs and the workspace Archive are shown inside this panel.
"""
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStackedWidget,
                             QVBoxLayout, QWidget)

from .project_docs import ProjectDocsView
from .sidetabs import svg_icon

PROJECT_DOCS = "project_docs"
PROJECT_DOCS_ICON = "notes"
ARCHIVE = "archive"

KNOWLEDGE_SPACES = (
    ("documentation", "Documentation", "Guides and reference for every part of Theta."),
    (PROJECT_DOCS, "Project Docs", "Plans, reports and notes in the project's docs/ folder."),
    ("results", "Results", "Every metric of every run, side by side."),
    ("discussion", "Discussion", "Figures and notes on what the experiments show."),
    (ARCHIVE, "Archive", "Archived files and saved exports from your file trees."),
)

SPACE_ICON_SIZE = 34
SPACE_ICON_COLORS = {
    (QIcon.Mode.Normal, QIcon.State.Off): "muted",
}


class KnowledgeSpaceButton(QPushButton):
    """A large, quiet card: icon, title and one line of description."""

    def __init__(self, tab_id, title, description, icon_name, parent=None):
        super().__init__(parent)
        self.tab_id = tab_id
        self.icon_name = icon_name
        self.setObjectName("knowledgeSpace")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(QSize(200, 120))
        self.setAccessibleName(title)
        self.setToolTip(f"Open {title}")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(6)
        layout.addStretch(1)
        self.icon_label = QLabel()
        self.icon_label.setObjectName("knowledgeSpaceIcon")
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("knowledgeSpaceTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.description_label = QLabel(description)
        self.description_label.setObjectName("knowledgeSpaceDescription")
        self.description_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.description_label.setWordWrap(True)
        for label in (self.icon_label, self.title_label, self.description_label):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            layout.addWidget(label)
        layout.addStretch(1)
        self.refresh_icon()

    def refresh_icon(self):
        icon = svg_icon(self.icon_name, SPACE_ICON_COLORS, SPACE_ICON_SIZE) if self.icon_name else QIcon()
        self.icon_label.setPixmap(icon.pixmap(SPACE_ICON_SIZE, SPACE_ICON_SIZE))
        self.icon_label.setVisible(not icon.isNull())


class KnowledgePanel(QWidget):
    """Big buttons filling the panel, one per available knowledge space.

    Opening a space shows it here, under a "‹ Knowledge Base" bar: a sidebar tab's page is lent by the
    sidebar (SideTabs.lend) and goes back to its own tab on Back, or when that tab is opened any other
    way. Project Docs and Archive are this panel's own pages.
    """

    paths_restored = pyqtSignal(object)

    def __init__(self, tabs, docs_dir=None, settings_manager=None, parent=None, *, archive_dir=None):
        super().__init__(parent)
        self.tabs = tabs
        self.settings_manager = settings_manager
        self.docs_dir = Path(docs_dir) if docs_dir is not None else None
        self.archive_dir = Path(archive_dir) if archive_dir is not None else None
        if self.archive_dir is None and self.docs_dir is not None:
            from src.app.workspace import WorkspacePaths

            self.archive_dir = WorkspacePaths(self.docs_dir.parent).knowledge_archive
        self.buttons = []
        self.docs_view = None
        self.archive_view = None
        self.current_space = None  # the space on the space page, or None on the home page
        self.stack = QStackedWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.stack)

        self.home = QWidget()
        self.stack.addWidget(self.home)
        outer = QVBoxLayout(self.home)
        outer.setContentsMargins(28, 24, 28, 28)
        outer.setSpacing(16)
        header = QHBoxLayout()
        title = QLabel("Knowledge Base")
        title.setObjectName("knowledgeHeader")
        header.addWidget(title)
        header.addStretch(1)
        outer.addLayout(header)
        self.grid = QGridLayout()
        self.grid.setSpacing(14)
        outer.addLayout(self.grid, 1)
        self.empty_label = QLabel("No knowledge spaces are available.")
        self.empty_label.setObjectName("knowledgeSpaceDescription")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(self.empty_label, 1)

        self.space_page = QWidget()
        self.stack.addWidget(self.space_page)
        page = QVBoxLayout(self.space_page)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("knowledgeBar")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(16, 8, 16, 8)
        bar_layout.setSpacing(10)
        self.back_button = QPushButton("‹  Knowledge Base")
        self.back_button.setObjectName("knowledgeBack")
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.setToolTip("Back to the Knowledge Base")
        self.back_button.clicked.connect(self.show_home)
        self.space_title = QLabel("")
        self.space_title.setObjectName("knowledgeHeader")
        bar_layout.addWidget(self.back_button)
        bar_layout.addWidget(self.space_title)
        bar_layout.addStretch(1)
        page.addWidget(bar)
        self.space_body = QVBoxLayout()
        self.space_body.setContentsMargins(0, 0, 0, 0)
        page.addLayout(self.space_body, 1)

        tabs.tabsChanged.connect(self.rebuild)
        self.rebuild()

    def has_project_docs(self):
        return self.docs_dir is not None and self.docs_dir.is_dir()

    def available_spaces(self):
        core = [(space_id, title, description) for space_id, title, description in KNOWLEDGE_SPACES
                if space_id != ARCHIVE and (space_id in self.tabs.tabs
                                            or (space_id == PROJECT_DOCS and self.has_project_docs()))]
        core_ids = {space_id for space_id, _, _ in KNOWLEDGE_SPACES}
        plugins = [(tab_id, self.tabs.tabs[tab_id]["text"], self.tabs.tabs[tab_id]["knowledge"])
                   for tab_id in self.tabs.tab_order
                   if tab_id not in core_ids and self.tabs.tabs[tab_id].get("knowledge")]
        archive = [space for space in KNOWLEDGE_SPACES if space[0] == ARCHIVE and self.archive_dir is not None]
        return core + plugins + archive

    def icon_for(self, space_id):
        if space_id == ARCHIVE:
            return "archive"
        return PROJECT_DOCS_ICON if space_id == PROJECT_DOCS else self.tabs.tabs[space_id]["icon"]

    def showEvent(self, event):
        super().showEvent(event)
        self.rebuild()  # docs/ may have appeared or gone since the panel was built

    def rebuild(self):
        spaces = self.available_spaces()
        if [b.tab_id for b in self.buttons] == [s[0] for s in spaces]:
            return
        for button in self.buttons:
            self.grid.removeWidget(button)
            button.hide()
            button.deleteLater()
        self.buttons = []
        columns = 2 if len(spaces) == 4 else max(1, min(3, len(spaces)))
        for i, (tab_id, title, description) in enumerate(spaces):
            button = KnowledgeSpaceButton(tab_id, title, description, self.icon_for(tab_id), self.home)
            button.clicked.connect(lambda _checked=False, tid=tab_id: self.open_space(tid))
            self.grid.addWidget(button, i // columns, i % columns)
            self.buttons.append(button)
        for c in range(3):
            self.grid.setColumnStretch(c, 1 if c < columns else 0)
        self.empty_label.setVisible(not spaces)

    # ── spaces ───────────────────────────────────────────────────────────────

    def open_space(self, space_id):
        """Show a space on the space page, below the back bar."""
        if space_id == self.current_space:
            self.stack.setCurrentWidget(self.space_page)
            return
        self._close_space()
        if space_id == PROJECT_DOCS:
            if not self.has_project_docs():
                return
            if self.docs_view is None:
                self.docs_view = ProjectDocsView(self.docs_dir, settings_manager=self.settings_manager)
                self.docs_view.docs_tree.archive_directory = self.archive_dir
            widget = self.docs_view
        elif space_id == ARCHIVE:
            if self.archive_dir is None:
                return
            if self.archive_view is None:
                self.archive_view = ProjectDocsView(self.archive_dir, settings_manager=self.settings_manager, archive=True)
                self.archive_view.docs_tree.paths_restored.connect(self.paths_restored)
            widget = self.archive_view
        else:
            widget = self.tabs.lend(space_id, release=lambda sid=space_id: self._released(sid))
            if widget is None:
                return
        self.current_space = space_id
        self.space_title.setText(next(title for sid, title, _ in self.available_spaces() if sid == space_id))
        self.space_body.addWidget(widget, 1)
        widget.show()
        self.stack.setCurrentWidget(self.space_page)
        if callable(getattr(widget, "activate", None)):
            widget.activate()

    def open_project_docs(self):
        self.open_space(PROJECT_DOCS)

    def close_current_tab(self):
        active = self.space_body.itemAt(0)
        close = getattr(active.widget(), "close_current_tab", None) if active is not None else None
        return close() if callable(close) else False

    def _close_space(self):
        """Take the current space off the space page; a lent page goes back to its sidebar tab."""
        space_id = self.current_space
        if space_id is None:
            return
        if space_id in (PROJECT_DOCS, ARCHIVE):
            view = self.docs_view if space_id == PROJECT_DOCS else self.archive_view
            view.leave()
            self.space_body.removeWidget(view)
            view.hide()
            self.current_space = None
        else:
            self.tabs.return_lent(space_id)  # calls _released

    def _released(self, space_id):
        """The sidebar wants a lent page back: detach it and show the buttons."""
        widget = self.tabs.tabs[space_id]["widget"]
        self.space_body.removeWidget(widget)
        if self.current_space == space_id:
            self.current_space = None
            self.stack.setCurrentWidget(self.home)

    def show_home(self):
        self._close_space()
        self.stack.setCurrentWidget(self.home)

    def refresh_icons(self):
        for button in self.buttons:
            button.refresh_icon()
        if self.docs_view is not None:
            self.docs_view.refresh_icons()
        if self.archive_view is not None:
            self.archive_view.refresh_icons()

    def refresh_archive(self):
        if self.current_space == ARCHIVE:
            self.archive_view.reload()
