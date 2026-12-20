"""Interactive Documentation panel widget for Theta-IDE.

Left: an outline of the documentation (category headers that collapse, articles, and each
article's sections). Right: the article title, summary, and body scroll together in a
column that wraps at a readable width.
"""
from __future__ import annotations

import html
import re
from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtCore import QByteArray, QEvent, QRectF, QSignalBlocker, QSize, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QFont, QIcon, QImage, QPainter, QPixmap, QTextDocument
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QScrollBar,
    QSplitter,
    QTextBrowser,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.app.api.desktop import (
    BreadcrumbChoice,
    DocumentTabs,
    DocumentTree,
    DraggableToolButton,
    FileTreeItem,
    FileTreeWidget,
    current_theme,
    refresh_tool_icons,
    style_tool_button,
    svg_icon,
    theme_color,
    typography_style,
)

from .content import ARTICLES, FIRST_RUN, DocArticle, search_articles

if TYPE_CHECKING:
    from src.app.api.desktop import PluginContext

_OUTLINE_ICON_COLORS = {(QIcon.Mode.Normal, QIcon.State.Off): "text"}
_CODE_BLOCK = re.compile(r"<pre><code(?:\s[^>]*)?>(.*?)</code></pre>", re.DOTALL)
_SECTION = re.compile(r"<h3>(.*?)</h3>", re.DOTALL)
_LEADING_H2 = re.compile(r"^\s*<h2>.*?</h2>", re.DOTALL)
_HEADING = re.compile(r"<h([234])>(.*?)</h\1>", re.DOTALL)
_TAG = re.compile(r"<[^>]+>")

TEXT_WIDTH = 780
ARTICLE_TOP_MARGIN = 100
_TEXT_ROLES = ("doc_title", "doc_heading", "doc_body", "code")

# Articles embed diagrams/NAME.svg as <img src="diagram:NAME">; their colours are {{role}} placeholders
DIAGRAM_DIR = Path(__file__).resolve().parent / "diagrams"
DIAGRAM_SCHEME = "diagram"
_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
_SVG_TITLE = re.compile(r"<title>(.*?)</title>", re.DOTALL)

# Outline item kinds, stored in Qt.ItemDataRole.UserRole as (kind, article_id, anchor)
CATEGORY, ARTICLE, SECTION = "category", "article", "section"


def _resized(font: QFont, factor: float) -> QFont:
    """A copy of `font` scaled by `factor`. The app font may be sized in pixels, in which case
    pointSizeF() is -1, so scale whichever unit it uses."""
    scaled = QFont(font)
    if font.pointSizeF() > 0:
        scaled.setPointSizeF(font.pointSizeF() * factor)
    elif font.pixelSize() > 0:
        scaled.setPixelSize(max(9, round(font.pixelSize() * factor)))
    return scaled


def _theme_key():
    return tuple(sorted(current_theme()["colors"].items()))


def _boxed_code_blocks(article_html: str) -> str:
    """Wrap each <pre><code> block in a one-cell table.

    Qt's rich text paints a <pre> background line by line (every line is its own block), so code
    showed as separated stripes, and it ignores border-radius. A table cell is one solid box with
    padding and a border, which is what a code block should look like.
    """
    border, fill = theme_color("border"), theme_color("surface")
    return _CODE_BLOCK.sub(
        lambda m: (f'<table class="code" width="100%" cellspacing="0" cellpadding="12" border="1" '
                   f'style="border-color: {border}; border-style: solid; background-color: {fill};">'
                   f'<tr><td><pre>{m.group(1)}</pre></td></tr></table>'),
        article_html,
    )


def article_sections(article: DocArticle) -> list[str]:
    """The plain-text titles of an article's sections (its <h3> headings), in order."""
    return [html.unescape(_TAG.sub("", title)).strip() for title in _SECTION.findall(article.html_content)]


def _rendered_headings(article_html: str) -> str:
    """Give headings explicit styles and anchor each section for the outline."""
    count = iter(range(1_000_000))

    def heading(match):
        level, title = match.groups()
        anchor = f'<a name="sec-{next(count)}"></a>' if level == "3" else ""
        style = "doc-subheading" if level == "4" else "doc-heading"
        # Qt applies its own relative font size to h2–h4, overriding explicit pixel sizes.
        return f'<p class="{style}">{anchor}{title}</p>'

    return _HEADING.sub(heading, article_html)


def article_body(article: DocArticle) -> str:
    """The article's HTML as the page shows it: without its opening <h2> (the page header already
    titles it), with anchored sections and boxed code blocks."""
    return _boxed_code_blocks(_rendered_headings(_LEADING_H2.sub("", article.html_content, count=1)))


def diagram_svg(name: str) -> str | None:
    """diagrams/NAME.svg with its {{role}} placeholders filled in from the current theme."""
    path = DIAGRAM_DIR / f"{name}.svg"
    if not name.isidentifier() or not path.is_file():
        return None
    colors = dict(current_theme()["colors"])
    accent, base = QColor(colors["accent"]).getRgbF()[:3], QColor(colors["base"]).getRgbF()[:3]
    colors["accent_soft"] = QColor.fromRgbF(*(a * 0.18 + b * 0.82 for a, b in zip(accent, base))).name()  # pale accent
    return _PLACEHOLDER.sub(lambda m: colors.get(m.group(1), m.group(0)), path.read_text(encoding="utf-8"))


def diagram_title(name: str) -> str:
    match = _SVG_TITLE.search(diagram_svg(name) or "")
    return html.unescape(match.group(1).strip()) if match else name


def render_diagram(name: str, width: int, ratio: float = 1.0) -> QImage:
    """The diagram drawn `width` px wide in the current theme, for a screen at `ratio`."""
    svg = diagram_svg(name)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8"))) if svg else None
    if renderer is None or not renderer.isValid():
        return QImage()
    box = renderer.viewBoxF()
    image = QImage(round(width * ratio), round(width * box.height() / box.width() * ratio),
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, image.width(), image.height()))
    painter.end()
    image.setDevicePixelRatio(ratio)
    return image


class DocBrowser(QTextBrowser):
    """The article view. Supplies diagram:NAME images, drawn in the current theme at the text width."""

    resized = pyqtSignal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def loadResource(self, kind, url):
        if url.scheme() == DIAGRAM_SCHEME and kind == QTextDocument.ResourceType.ImageResource.value:
            return render_diagram(url.path(), TEXT_WIDTH, self.devicePixelRatioF())
        return super().loadResource(kind, url)


class DocPage(QFrame):
    """Route wheel input over the page margins to the article."""

    def __init__(self, browser: DocBrowser):
        super().__init__()
        self.browser = browser

    def wheelEvent(self, event):
        delta = event.pixelDelta().y()
        if delta and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            bar = self.browser.verticalScrollBar()
            bar.setValue(bar.value() - delta)
            event.accept()
        else:
            self.browser.wheelEvent(event)


class DiagramDialog(QDialog):
    """A diagram at full size, for reading the labels the text column shrinks."""

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(diagram_title(name))
        box = QSvgRenderer(QByteArray(diagram_svg(name).encode("utf-8"))).viewBoxF()
        natural_width, natural_height = box.width(), box.height()
        screen = (parent.screen() if parent is not None else None) or self.screen()
        room = screen.availableGeometry() if screen is not None else None
        width = round(natural_width * 1.4)
        if room is not None:
            width = min(width, round(room.width() * 0.92))
        image = render_diagram(name, width, self.devicePixelRatioF())
        self.image = QLabel()
        self.image.setPixmap(QPixmap.fromImage(image))
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll = QScrollArea()
        scroll.setWidget(self.image)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(scroll)
        height = round(width * natural_height / natural_width) + 40
        if room is not None:
            height = min(height, round(room.height() * 0.9))
        self.resize(width + 40, height)


class OutlineTree(DocumentTree):
    def drawBranches(self, painter, rect, index):
        data = index.data(Qt.ItemDataRole.UserRole)
        if not data or data[0] != ARTICLE:
            super().drawBranches(painter, rect, index)


class DocumentationOutline(FileTreeWidget):
    """Read-only article navigation with Theta's shared tree controls."""

    mode = "documentation"
    sort_toolbar_group = None
    delete_toolbar_group = None
    archive_toolbar_group = None

    def __init__(self, context: PluginContext | None = None):
        super().__init__()
        self.settings_manager = context.tree_toolbar_store() if context is not None else None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.btn_collapse = style_tool_button(
            DraggableToolButton("collapse_all"), "collapse_all", "Collapse all categories")
        self.btn_collapse.clicked.connect(self.collapse_all)
        self.btn_expand = style_tool_button(DraggableToolButton("expand_all"), "expand_all", "Expand all categories")
        self.btn_expand.clicked.connect(self.expand_all)
        self.btn_search = style_tool_button(DraggableToolButton("search"), "search", "Search documentation")
        self._init_tree_toolbar(layout)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search documentation…")
        self.search.setClearButtonEnabled(True)
        self.watch_search()
        layout.addWidget(self.search)

        self.tree = OutlineTree()
        self.tree.setAccessibleName("Documentation contents")
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(20)
        self.tree.setIconSize(QSize(20, 20))
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._connect_file_tree(self.tree)
        layout.addWidget(self.tree, 1)

    def _toolbar_groups(self):
        return {"row1_left": [self.btn_collapse, self.btn_expand, self.btn_search]}

    def expand_all(self):
        self._set_categories_expanded(True)

    def collapse_all(self):
        self._set_categories_expanded(False)

    def _set_categories_expanded(self, expanded: bool):
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item.childCount():
                item.setExpanded(expanded)


class DocumentationPanel(QWidget):
    """Main documentation browser panel in Theta-IDE."""

    def __init__(self, context: PluginContext | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.context = context
        self.setObjectName("documentationPanel")
        self.current_article_id: str | None = None
        self._styled_for = None
        self._collapsed_categories: set[str] = set()
        self._anchor_tops: list[tuple[float, str]] | None = None  # (y, anchor) of each section; lazily
        self._last_heading_scroll: float | None = None
        self._active_section: str | None = None
        self._init_ui()
        self._text_styles = self._resolve_text_styles()
        self._apply_theme()
        self._populate_articles()
        self._fit_contents_width()
        self.select_article(FIRST_RUN)
        if context is not None:
            context.add_appearance_listener(self._refresh_appearance)

    def _init_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(12)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(10)
        splitter.setChildrenCollapsible(False)

        self.outline = DocumentationOutline(self.context)
        self.outline.search.textChanged.connect(self._on_search_changed)
        self.outline.tree.itemClicked.connect(self._on_outline_clicked)
        self.outline.tree.currentItemChanged.connect(self._on_outline_selection)
        self.outline.tree.itemActivated.connect(self._on_outline_activated)
        self.outline.tree.set_document_clicks(self._opens_article, self._open_clicked_article)
        self.outline.tree.itemExpanded.connect(lambda item: self._remember_expansion(item, expanded=True))
        self.outline.tree.itemCollapsed.connect(lambda item: self._remember_expansion(item, expanded=False))
        splitter.addWidget(self.outline)

        # Right: the article in a centered column with a scrollbar at the reader edge.
        self.browser = DocBrowser()
        self.page = DocPage(self.browser)
        self.page.setObjectName("docPage")
        gutter_width = 24
        reader_layout = QGridLayout(self.page)
        reader_layout.setContentsMargins(gutter_width, 0, 0, 0)
        reader_layout.setSpacing(0)
        reader_layout.setColumnMinimumWidth(1, gutter_width)
        reader_layout.setColumnStretch(0, 1)
        self.reader_scroll_bar = QScrollBar(Qt.Orientation.Vertical)
        reader_layout.addWidget(self.reader_scroll_bar, 0, 1, Qt.AlignmentFlag.AlignRight)

        centered_column = QHBoxLayout()
        centered_column.setSpacing(0)
        reader_layout.addLayout(centered_column, 0, 0)
        column = QWidget()
        column.setObjectName("docColumn")
        column.setMaximumWidth(TEXT_WIDTH)
        centered_column.addStretch()
        centered_column.addWidget(column, 1)
        centered_column.addStretch()

        page_layout = QVBoxLayout(column)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(0)

        self.browser.setObjectName("docText")
        self.browser.setFrameShape(QFrame.Shape.NoFrame)
        self.browser.setOpenExternalLinks(False)
        self.browser.setOpenLinks(False)
        self.browser.anchorClicked.connect(self._on_anchor_clicked)
        self.browser.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.browser.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.browser.document().setDocumentMargin(0)
        browser_scroll_bar = self.browser.verticalScrollBar()
        browser_scroll_bar.rangeChanged.connect(self._update_reader_scroll_bar)
        browser_scroll_bar.valueChanged.connect(self.reader_scroll_bar.setValue)
        self.reader_scroll_bar.valueChanged.connect(browser_scroll_bar.setValue)
        # The outline follows the reading position: the section whose heading has scrolled to the top
        browser_scroll_bar.valueChanged.connect(self._sync_outline_to_scroll)
        self.browser.document().documentLayout().documentSizeChanged.connect(self._forget_anchor_tops)
        self.browser.resized.connect(self._on_reader_resized)
        page_layout.addWidget(self.browser, 1)

        reader = QWidget()
        reader_column = QVBoxLayout(reader)
        reader_column.setContentsMargins(0, 0, 0, 0)
        reader_column.setSpacing(0)
        self.document_tabs = DocumentTabs(self._activate_tab, self._tab_choices)
        reader_column.addWidget(self.document_tabs)
        reader_column.addWidget(self.page, 1)
        splitter.addWidget(reader)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        self.splitter = splitter
        root.addWidget(splitter, 1)

    def _fit_contents_width(self, cap: int = 320):
        """Open the outline wide enough for the longest article title (up to `cap` px)."""
        tree = self.outline.tree
        metrics = tree.fontMetrics()
        longest = max((metrics.horizontalAdvance(art.title) for art in ARTICLES), default=200)
        chrome = 2 * tree.frameWidth() + 2 * tree.indentation() + 24 + 16
        self.splitter.setSizes([min(cap, longest + chrome), 900])

    # ── Theme ───────────────────────────────────────────────────────────────────

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and self._styled_for is not None and self.context is None:
            self._refresh_appearance()

    def _resolve_text_styles(self):
        if self.context is not None:
            return self.context.ui_text_styles(*_TEXT_ROLES)
        return tuple(typography_style(role) for role in _TEXT_ROLES)

    def _refresh_appearance(self):
        theme_changed = self._styled_for != _theme_key()
        styles = self._resolve_text_styles()
        if not theme_changed and styles == self._text_styles:
            return
        bar = self.browser.verticalScrollBar()
        scroll = bar.value()
        anchor = self.current_section()
        old_top = next((y for y, name in self._section_tops() if name == anchor), 0)
        self._text_styles = styles
        self._apply_theme()
        if theme_changed:
            self._populate_articles()  # outline item colors
        self._render_article(next((art for art in ARTICLES if art.id == self.current_article_id), None))
        new_top = next((y for y, name in self._section_tops() if name == anchor), 0)
        bar.setValue(round(scroll + new_top - old_top))
        self._mark_current_article()

    def _apply_theme(self):
        """Apply the reader's frame and outline colors."""
        self._styled_for = _theme_key()
        border = theme_color("border")
        refresh_tool_icons(self.outline)
        self.page.setStyleSheet(
            f"QFrame#docPage {{ background: {theme_color('base')}; border: 1px solid {border}; border-radius: 10px; }} "
            "QWidget#docColumn { background: transparent; } "
            "QTextBrowser#docText { background: transparent; border: 0; padding: 0; }"
        )

    def _article_css(self) -> str:
        """Use QTextDocument's rich text styles for the full article."""
        text_col, accent_col, border = theme_color("text"), theme_color("accent"), theme_color("border")
        surface = theme_color("surface")
        (title_family, title_size), (heading_family, heading_size), (body_family, body_size), (code_family, code_size) = (
            self._text_styles
        )
        return f"""
            body {{ color: {text_col}; font-family: "{body_family}"; font-size: {body_size}px; }}
            p, li {{ line-height: 150%; }}
            p {{ margin-top: 0; margin-bottom: 14px; }}
            ul, ol {{ margin-top: 4px; margin-bottom: 16px; }}
            li {{ margin-bottom: 6px; }}
            .doc-heading, .doc-subheading {{ font-family: "{heading_family}"; font-weight: 700; line-height: 125%; }}
            .doc-heading {{ margin-top: 26px; margin-bottom: 10px; font-size: {heading_size}px; }}
            .doc-subheading {{ margin-top: 18px; margin-bottom: 7px; font-size: {max(6, round(heading_size * 0.8))}px; }}
            code, pre {{ font-family: "{code_family}"; font-size: {code_size}px; }}
            code {{ background-color: {surface}; }}
            pre {{ margin: 0; line-height: 135%; white-space: pre-wrap; }}
            a {{ color: {accent_col}; text-decoration: underline; }}
            img {{ max-width: 100%; }}
            table {{ margin-top: 8px; margin-bottom: 16px; border-color: {border};
                     border-style: solid; border-collapse: collapse; }}
            th, td {{ border: 1px solid {border}; text-align: left; }}
            th {{ background-color: {surface}; }}
            table.callout td {{ background-color: {surface}; border-left: 3px solid {accent_col}; }}
            table.callout p {{ margin: 0; }}
            hr {{ background-color: {border}; margin-top: 20px; margin-bottom: 20px; }}
            .doc-title {{ font-family: "{title_family}"; font-size: {title_size}px; font-weight: 700;
                          margin-bottom: 8px; }}
            .doc-summary {{ color: {theme_color("muted")}; margin-bottom: 0; }}
            .doc-rule {{ margin-top: 18px; margin-bottom: 16px; }}
        """

    # ── Outline ─────────────────────────────────────────────────────────────────

    def _populate_articles(self):
        """Rebuild the outline from articles matching the search, in reading order."""
        query = self.outline.search.text().strip()
        categories: dict[str, list[DocArticle]] = {}
        for article in search_articles(query):
            categories.setdefault(article.category, []).append(article)

        tree = self.outline.tree
        folder_icon = svg_icon("folder", _OUTLINE_ICON_COLORS)
        category_font = _resized(tree.font(), 0.88)
        category_font.setBold(True)
        category_font.setCapitalization(QFont.Capitalization.AllUppercase)
        category_font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 106)
        section_font = _resized(tree.font(), 0.95)
        muted = QColor(theme_color("muted"))

        with QSignalBlocker(tree):
            tree.clear()
            for category, articles in categories.items():
                cat_item = FileTreeItem(tree, [category], folder=True)
                cat_item.setData(0, Qt.ItemDataRole.UserRole, (CATEGORY, None, None))
                cat_item.setFont(0, category_font)
                cat_item.setForeground(0, muted)
                cat_item.setIcon(0, folder_icon)
                cat_item.setFlags(Qt.ItemFlag.ItemIsEnabled)  # toggle the header without selecting it
                for art in articles:
                    art_item = FileTreeItem(cat_item, [art.title])
                    art_item.setData(0, Qt.ItemDataRole.UserRole, (ARTICLE, art.id, None))
                    art_item.setToolTip(0, f"{art.title}\n{art.summary}")
                    for i, section in enumerate(article_sections(art)):
                        sec_item = FileTreeItem(art_item, [section])
                        sec_item.setData(0, Qt.ItemDataRole.UserRole, (SECTION, art.id, f"sec-{i}"))
                        sec_item.setFont(0, section_font)
                        sec_item.setForeground(0, muted)
                        sec_item.setToolTip(0, section)
                    art_item.setExpanded(art.id == self.current_article_id)
                # Searching shows every match without recording temporary expansion.
                cat_item.setExpanded(bool(query) or category not in self._collapsed_categories)

            if not categories:
                empty = FileTreeItem(tree, ["No matching topics found"])
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
        self._mark_current_article()

    def article_items(self) -> list[QTreeWidgetItem]:
        """The outline's article entries, in order."""
        tree = self.outline.tree
        items = []
        for i in range(tree.topLevelItemCount()):
            cat_item = tree.topLevelItem(i)
            items.extend(cat_item.child(j) for j in range(cat_item.childCount()))
        return items

    def _remember_expansion(self, item: QTreeWidgetItem, expanded: bool):
        kind, article_id, _ = item.data(0, Qt.ItemDataRole.UserRole) or (None, None, None)
        if kind == CATEGORY:
            (self._collapsed_categories.discard if expanded else self._collapsed_categories.add)(item.text(0))
        elif kind == ARTICLE:
            is_current = article_id == self.current_article_id
            if expanded != is_current:
                with QSignalBlocker(self.outline.tree):
                    item.setExpanded(is_current)

    def _mark_current_article(self):
        """Resync the outline after rebuilding its rows or the article."""
        self._sync_outline_to_scroll(force=True)

    # ── Following the reading position ──────────────────────────────────────────

    def _on_reader_resized(self):
        self._pad_document_end()
        self._update_reader_scroll_bar()
        self._sync_outline_to_scroll()

    def _update_reader_scroll_bar(self):
        source = self.browser.verticalScrollBar()
        with QSignalBlocker(self.reader_scroll_bar):
            self.reader_scroll_bar.setRange(source.minimum(), source.maximum())
            self.reader_scroll_bar.setPageStep(source.pageStep())
            self.reader_scroll_bar.setSingleStep(source.singleStep())
            self.reader_scroll_bar.setValue(source.value())

    def _pad_document_end(self):
        """Leave just enough room after the last line for the last section to scroll to the top of the
        view, and no more: the page then stops scrolling exactly there. Articles whose last section
        already reaches the top get no room at all."""
        doc = self.browser.document()
        frame = doc.rootFrame()
        fmt = frame.frameFormat()
        self._section_tops()  # measures the last heading's scroll position
        target = self._last_heading_scroll
        room = 0.0
        if target is not None:
            content_end = doc.documentLayout().documentSize().height() - fmt.bottomMargin()
            room = max(0.0, target + self.browser.viewport().height() - content_end)
        if abs(fmt.bottomMargin() - room) >= 1:
            fmt.setBottomMargin(room)
            frame.setFrameFormat(fmt)

    def _forget_anchor_tops(self, *_):
        self._anchor_tops = None  # re-measured on the next scroll: the text re-flowed

    def _section_tops(self) -> list[tuple[float, str]]:
        """(y, anchor) for each section heading in the open article, top to bottom. Also notes where
        the view scrolls to when the last heading is put at its top."""
        if self._anchor_tops is None:
            self._last_heading_scroll = None
            doc = self.browser.document()
            if doc.textWidth() <= 0:
                return []
            layout = doc.documentLayout()
            layout.documentSize()  # Resolve lazy layout before measuring anchors.
            tops: dict[str, float] = {}
            block = doc.begin()
            while block.isValid():
                it = block.begin()
                while not it.atEnd():
                    fragment = it.fragment()
                    if fragment.isValid():
                        for name in fragment.charFormat().anchorNames():
                            if name.startswith("sec-") and name not in tops:
                                tops[name] = layout.blockBoundingRect(block).top()
                                self._last_heading_scroll = tops[name]  # scrollToAnchor aligns the block's top
                    it += 1
                block = block.next()
            self._anchor_tops = sorted((y, name) for name, y in tops.items())
        return self._anchor_tops

    def current_section(self) -> str | None:
        """The anchor of the section being read: the last heading at or above the top of the view.
        (The room after the last line lets every heading get there, so the line can stay fixed.)"""
        line = self.browser.verticalScrollBar().value() + 24  # a heading just below the top edge counts
        current = None
        for y, name in self._section_tops():
            if y <= line:
                current = name
        return current

    def _sync_outline_to_scroll(self, _value=None, *, force=False):
        """Select the section being read (or the article, above its first section). This is the only
        indicator, so the selected entry is always where the page is."""
        anchor = self.current_section()
        if anchor == self._active_section and not force:
            return
        self._active_section = anchor
        article = next((i for i in self.article_items()
                        if i.data(0, Qt.ItemDataRole.UserRole)[1] == self.current_article_id), None)
        if article is None:
            return
        target = next((article.child(j) for j in range(article.childCount())
                       if article.child(j).data(0, Qt.ItemDataRole.UserRole)[2] == anchor), article)
        tree = self.outline.tree
        with QSignalBlocker(tree):
            tree.setCurrentItem(target)
            if article.parent().isExpanded():
                tree.scrollToItem(target)

    def _on_outline_selection(self, item: QTreeWidgetItem | None, _previous):
        if item is None or self.outline.tree.document_mouse_selection:
            return
        kind, article_id, _ = item.data(0, Qt.ItemDataRole.UserRole) or (None, None, None)
        if kind == ARTICLE and article_id != self.current_article_id:
            self.select_article(article_id)

    def _on_outline_activated(self, item: QTreeWidgetItem, column: int):
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data and data[0] == SECTION:
            self._on_outline_clicked(item, column)

    def _on_outline_clicked(self, item: QTreeWidgetItem, _column: int = 0):
        if self.outline.tree.document_mouse_selection:
            return
        kind, article_id, anchor = item.data(0, Qt.ItemDataRole.UserRole) or (None, None, None)
        if kind == CATEGORY:
            item.setExpanded(not item.isExpanded())
        elif kind == ARTICLE and article_id != self.current_article_id:
            self.select_article(article_id)
        elif kind == SECTION:
            if article_id != self.current_article_id:
                self.select_article(article_id)
            self.browser.scrollToAnchor(anchor)

    def _on_search_changed(self, _text: str):
        self._populate_articles()
        # Keep the open article if it matches. Otherwise open the first match.
        ids = [item.data(0, Qt.ItemDataRole.UserRole)[1] for item in self.article_items()]
        if ids and self.current_article_id not in ids:
            self.select_article(ids[0])

    # ── Article ─────────────────────────────────────────────────────────────────

    def _opens_article(self, item):
        kind, article_id, _ = item.data(0, Qt.ItemDataRole.UserRole) or (None, None, None)
        return kind in (ARTICLE, SECTION) and article_id != self.current_article_id

    def _open_clicked_article(self, item, new_tab):
        _, article_id, anchor = item.data(0, Qt.ItemDataRole.UserRole)

        def open_article(separate):
            if self.select_article(article_id, new_tab=separate) and anchor:
                self.browser.scrollToAnchor(anchor)

        return self.document_tabs.open_from_tree(
            open_article, new_tab, scroll=self.browser.verticalScrollBar().value())

    def _tab_choices(self):
        categories = {}
        for article in ARTICLES:
            categories.setdefault(article.category, []).append(
                BreadcrumbChoice(article.title, lambda article_id=article.id: self.select_article(article_id, new_tab=True)))
        for category, articles in categories.items():
            yield BreadcrumbChoice(category, children=lambda choices=articles: choices)

    def _activate_tab(self, article_id):
        if article_id is not None:
            return self.select_article(article_id)
        self.current_article_id = None
        self._render_article(None)
        with QSignalBlocker(self.outline.tree):
            self.outline.tree.setCurrentItem(None)
            for item in self.article_items():
                item.setExpanded(False)
        return True

    def close_current_tab(self):
        return self.document_tabs.close_current_tab()

    def select_article(self, article_id: str, *, new_tab=False):
        article: DocArticle | None = next((art for art in ARTICLES if art.id == article_id), None)
        if not article:
            return False
        if self.current_article_id == article_id:
            return True
        bar = self.browser.verticalScrollBar()
        self.current_article_id = article_id
        scroll = self.document_tabs.show_document(article_id, article.title, scroll=bar.value(), new_tab=new_tab)
        self._collapsed_categories.discard(article.category)
        for item in self.article_items():
            is_current = item.data(0, Qt.ItemDataRole.UserRole)[1] == article_id
            if is_current:
                item.parent().setExpanded(True)
            item.setExpanded(is_current)

        self._render_article(article)
        bar.setValue(scroll)
        self._mark_current_article()
        return True

    def _render_article(self, article: DocArticle | None):
        title = html.escape(article.title) if article else "Select an article"
        content = f'<p class="doc-title">{title}</p>'
        if article:
            content += f'<p class="doc-summary">{html.escape(article.summary)}</p><hr class="doc-rule">'
            content += article_body(article)
        with QSignalBlocker(self.browser.verticalScrollBar()):
            document = self.browser.document()
            document.setDefaultStyleSheet(self._article_css())
            self.browser.setHtml(f"<html><body>{content}</body></html>")
            frame = document.rootFrame()
            frame_format = frame.frameFormat()
            frame_format.setTopMargin(ARTICLE_TOP_MARGIN)
            frame.setFrameFormat(frame_format)
            self._anchor_tops = None
            self._pad_document_end()
            self.browser.verticalScrollBar().setValue(0)
        self._update_reader_scroll_bar()

    def _on_anchor_clicked(self, url: QUrl):
        url_str = url.toString()
        if url_str.startswith("ide://"):
            self._navigate_ide(url_str.replace("ide://", ""))
        elif url.scheme() == DIAGRAM_SCHEME:
            self.open_diagram(url.path())
        elif url_str.startswith("#"):
            self.browser.scrollToAnchor(url_str.lstrip("#"))  # internal anchor in the article
        elif url.scheme() == "https":
            QDesktopServices.openUrl(url)
        elif any(art.id == url_str for art in ARTICLES):
            self.select_article(url_str)  # a link to another article

    def open_diagram(self, name: str) -> DiagramDialog | None:
        if diagram_svg(name) is None:
            return None
        dialog = DiagramDialog(name, self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        return dialog

    # ── IDE navigation ──────────────────────────────────────────────────────────

    def _navigate_ide(self, pane_id: str):
        if pane_id == "settings" and self.context and hasattr(self.context, "open_settings"):
            self.context.open_settings()  # Settings isn't a sidebar tab
        elif self.context and hasattr(self.context, "select_sidebar_tab"):
            self.context.select_sidebar_tab(pane_id, reveal=True)

    def cleanup(self):
        """Clean up resources on deactivation."""
        if self.context is not None:
            self.context.remove_appearance_listener(self._refresh_appearance)
        self.context = None
        self.browser.clear()
