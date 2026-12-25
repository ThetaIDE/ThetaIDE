"""Unit and integration tests for the Documentation Core Plugin."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workspace_helpers import workspace

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PyQt6.QtCore import QPoint, QPointF, Qt
    from PyQt6.QtGui import QTextCursor, QTextDocument, QWheelEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QWidget
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    from frontend.app import Window
    from src.app.api.desktop import FileTreeItem, FileTreeWidget
    from src.plugins.app.bundled.documentation import DocumentationPlugin
    from src.plugins.app.bundled.documentation.content import get_all_articles, get_article_by_id, search_articles
    from src.plugins.app.bundled.documentation.panel import DocumentationPanel
    HAS_PYQT6 = True
except ImportError:
    HAS_PYQT6 = False


@unittest.skipIf(not HAS_PYQT6, "PyQt6 not installed in current environment")
class TestDocumentationPlugin(unittest.TestCase):
    class HeadlessTerminalPanel(QWidget):
        """Avoid starting a real shell in tests concerned only with documentation."""

        def __init__(self, *, parent=None, **_kwargs):
            super().__init__(parent)
            self.terminals = []

        def configure(self, **_kwargs):
            pass

        def set_font_size(self, _size):
            pass

        def apply_theme(self, _theme):
            pass

    def make_window(self, data_dir):
        with (
            patch("frontend.app.TerminalPanel", self.HeadlessTerminalPanel),
            patch.object(Window, "init_default_experiment", lambda _self: None),
        ):
            return Window(data_dir=data_dir, workspace=workspace(Path(data_dir) / "workspace"))

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="theta_test_docs_")
        self.window = self.make_window(self.temp_dir)

    def tearDown(self):
        self.window.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_documentation_plugin_discovered_as_core(self):
        """Documentation plugin is discovered automatically and flagged as a core plugin."""
        manager = self.window.plugin_manager
        self.assertIn("documentation", manager.manifests)
        manifest = manager.manifests["documentation"]
        self.assertEqual(manifest.id, "documentation")
        self.assertEqual(manifest.name, "Documentation")
        self.assertTrue(manifest.is_core, "Documentation must be recognized as a core plugin")

    def test_documentation_disabled_on_initialization(self):
        """Core plugin starts disabled on clean initialization with zero system overhead."""
        manager = self.window.plugin_manager
        self.assertFalse(manager.is_plugin_enabled("documentation"))
        self.assertNotIn("documentation", manager.instances)
        self.assertNotIn("documentation", self.window.tabs.tabs)
        self.assertNotIn("documentation", self.window.tabs.tab_order)

        if "documentation" in self.window.plugin_sliders:
            self.assertFalse(self.window.plugin_sliders["documentation"].isChecked())

    def test_enable_and_disable_lifecycle(self):
        """Enabling adds the Documentation pane to SideTabs; disabling removes it with zero footprint."""
        manager = self.window.plugin_manager

        # 1. Enable plugin
        success = manager.enable_plugin("documentation")
        self.assertTrue(success)
        self.assertTrue(manager.is_plugin_enabled("documentation"))
        self.assertIn("documentation", manager.instances)
        instance = manager.instances["documentation"]
        self.assertIsInstance(instance, DocumentationPlugin)
        self.assertIsInstance(instance.panel, DocumentationPanel)

        # Tab must be present in SideTabs
        self.assertIn("documentation", self.window.tabs.tabs)
        self.assertIn("documentation", self.window.tabs.tab_order)

        self.window.tabs.setCurrentWidget(instance.panel)
        instance.panel.select_article("hotkeys", new_tab=True)
        self.window.menu_actions["close_tab"].trigger()
        self.assertEqual(instance.panel.document_tabs.keys(), ["first_experiment"])
        self.assertEqual(instance.panel.current_article_id, "first_experiment")

        # 2. Disable plugin
        success = manager.disable_plugin("documentation")
        self.assertTrue(success)
        self.assertFalse(manager.is_plugin_enabled("documentation"))
        self.assertNotIn("documentation", manager.instances)

        # Tab must be cleanly unmounted from SideTabs
        self.assertNotIn("documentation", self.window.tabs.tabs)
        self.assertNotIn("documentation", self.window.tabs.tab_order)
        self.assertIsNone(instance.panel)
        self.assertIsNone(instance.context)

    def test_a_plugin_panel_offers_icons(self):
        """A choice saved while the plugin was off applies as its panel appears."""
        self.window.settings_manager.set("sidebar", "icons", "documentation", "documentation_lined")
        self.window.plugin_manager.enable_plugin("documentation")
        entry = self.window.tabs.tabs["documentation"]
        self.assertEqual(entry["icon"], "documentation_lined")
        self.assertEqual([option.name for option in entry["icon_options"]],
                         ["documentation", "documentation_lined", "documentation_simple"])
        context = self.window.plugin_manager.instances["documentation"].context
        with self.assertRaisesRegex(ValueError, "must include"):
            context.add_sidebar_tab("other", QWidget(), "Other", icon_name="file", icon_options={"folder": "Folder"})

    def test_cannot_uninstall_core_plugin(self):
        """Core plugins ship with the IDE and cannot be deleted via uninstall."""
        manager = self.window.plugin_manager
        self.assertIn("documentation", manager.manifests)
        manifest = manager.manifests["documentation"]
        plugin_dir = manifest.plugin_dir

        with self.assertRaises(ValueError):
            manager.uninstall_plugin("documentation")

        # Must still exist on disk and in manifests
        self.assertTrue(plugin_dir.exists())
        self.assertIn("documentation", manager.manifests)

    def test_settings_plugins_page_display(self):
        """Settings UI displays Documentation in Plugins without an uninstall button."""
        self.window.settings_view.build_pages()  # settings pages are built on first open
        self.window.refresh_plugins_ui()
        self.assertTrue(hasattr(self.window, "plugin_cards"))
        self.assertIn("documentation", self.window.plugin_sliders)

        slider = self.window.plugin_sliders["documentation"]
        self.assertFalse(slider.isChecked())

        # Toggle on via slider
        slider.click()
        self.assertTrue(slider.isChecked())
        self.assertTrue(self.window.plugin_manager.is_plugin_enabled("documentation"))
        self.assertIn("documentation", self.window.tabs.tabs)

        # Toggle off via slider
        slider.click()
        self.assertFalse(slider.isChecked())
        self.assertFalse(self.window.plugin_manager.is_plugin_enabled("documentation"))
        self.assertNotIn("documentation", self.window.tabs.tabs)

    def test_documentation_content_articles(self):
        """Comprehensive documentation articles cover core IDE and ML concepts."""
        articles = get_all_articles()
        self.assertGreaterEqual(len(articles), 8)

        expected_ids = {
            "overview", "ui_panels", "learning_paradigms",
            "blendrl_hybrid", "hotkeys", "config_system",
            "cluster_slurm", "plugins_guide", "cli_workflows", "troubleshooting"
        }
        actual_ids = {art.id for art in articles}
        self.assertTrue(expected_ids.issubset(actual_ids))

        # Check search functionality
        slurm_results = search_articles("slurm")
        self.assertGreater(len(slurm_results), 0)
        self.assertTrue(any(art.id == "cluster_slurm" for art in slurm_results))

        hydra_results = search_articles("hydra")
        self.assertGreater(len(hydra_results), 0)

    def test_panel_navigation_and_search(self):
        """DocumentationPanel displays selected article and filters list on search input."""
        context = self.window.plugin_manager.contexts.get("documentation")
        panel = DocumentationPanel(context=context)

        # The first-run guide is the default article
        self.assertEqual(panel.current_article_id, "first_experiment")
        self.assertEqual(panel.browser.document().begin().text(), "Run your first experiment")
        self.assertIn("theta_validation/success/online_smoke", panel.browser.toPlainText())
        self.assertIn('href="ide://component_hub"', panel.browser.toHtml())
        self.assertIn('href="ide://results"', panel.browser.toHtml())

        # Double-click a different article, keeping the first-run guide available.
        panel.resize(1000, 720)
        panel.show()
        app.processEvents()
        tree = panel.outline.tree
        article = next(item for item in panel.article_items() if item.data(0, Qt.ItemDataRole.UserRole)[1] == "hotkeys")
        tree.scrollToItem(article)
        pos = tree.visualItemRect(article).center()
        self.assertTrue(panel.document_tabs.isHidden())
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        self.assertEqual(panel.document_tabs.keys(), ["hotkeys"])
        QTest.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        self.assertEqual(panel.current_article_id, "hotkeys")
        self.assertEqual(panel.browser.document().begin().text(), get_article_by_id("hotkeys").title)
        self.assertIn("Control+B", panel.browser.toPlainText())
        self.assertIn("Leader key", panel.browser.toPlainText())
        self.assertEqual(panel.document_tabs.keys(), ["first_experiment", "hotkeys"])
        self.assertFalse(panel.document_tabs.isHidden())
        panel.document_tabs.bar.setCurrentIndex(0)
        self.assertEqual(panel.current_article_id, "first_experiment")
        self.assertTrue(panel.close_current_tab())
        self.assertEqual(panel.current_article_id, "hotkeys")
        self.assertTrue(panel.document_tabs.isHidden())

        outline = panel.outline
        self.assertTrue(outline.search.isHidden())
        outline.btn_search.click()
        self.assertFalse(outline.search.isHidden())
        outline.search.setText("paradigms")
        self.assertGreater(len(panel.article_items()), 0)
        self.assertLess(len(panel.article_items()), len(get_all_articles()))
        QTest.keyClick(outline.search, Qt.Key.Key_Escape)
        self.assertTrue(outline.search.isHidden())
        self.assertEqual(outline.search.text(), "")
        self.assertEqual(len(panel.article_items()), len(get_all_articles()))

        panel.cleanup()

    def test_panel_uses_a_read_only_shared_file_tree(self):
        panel = DocumentationPanel()
        self.addCleanup(panel.deleteLater)
        self.assertEqual(panel.layout().count(), 1)
        self.assertIs(panel.layout().itemAt(0).widget(), panel.splitter)
        outline = panel.splitter.widget(0)
        self.assertIsInstance(outline, FileTreeWidget)
        tools = {button.button_id for group in outline.header_layout.groups.values() for button in group}
        self.assertEqual(tools, {"collapse_all", "expand_all", "search"})
        self.assertTrue(all(isinstance(item, FileTreeItem) for item in panel.article_items()))

    def test_code_blocks_render_as_one_box(self):
        """Qt paints a <pre> background per line (stripes); each block becomes a one-cell table."""
        from src.plugins.app.bundled.documentation.panel import _boxed_code_blocks

        article = get_article_by_id("cli_workflows")
        blocks = article.html_content.count("<pre><code")
        self.assertGreater(blocks, 0)
        boxed = _boxed_code_blocks(article.html_content)
        self.assertNotIn("<pre><code", boxed)
        self.assertEqual(boxed.count('<table class="code"'), blocks)
        doc = QTextDocument()
        doc.setHtml(boxed)
        self.assertIn("theta launch <group>/<experiment> plot_only=true", doc.toPlainText())

    def test_open_article_follows_a_theme_switch(self):
        from frontend.theme import BUILTINS

        panel = DocumentationPanel(context=None)
        self.addCleanup(panel.deleteLater)
        self.addCleanup(self.window.theme_manager.apply, BUILTINS["Gruvbox Dark"])
        panel.show()
        self.window.theme_manager.apply(BUILTINS["Gruvbox Light"])
        app.processEvents()
        light = BUILTINS["Gruvbox Light"]["colors"]
        self.assertIn(light["text"], panel.browser.document().defaultStyleSheet())
        category = panel.outline.tree.topLevelItem(0)
        self.assertEqual(category.foreground(0).color().name(), light["muted"])

    def test_architecture_article_shows_both_diagrams(self):
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QTextDocument

        from src.plugins.app.bundled.documentation.panel import DIAGRAM_DIR

        article = get_article_by_id("architecture")
        self.assertIsNotNone(article)
        for name in sorted(p.stem for p in DIAGRAM_DIR.glob("*.svg")):
            self.assertIn(f'<img src="diagram:{name}"', article.html_content)
            self.assertIn(f'<a href="diagram:{name}">', article.html_content)  # click to open full size

        panel = DocumentationPanel(context=None)
        self.addCleanup(panel.deleteLater)
        panel.show()
        panel.select_article("architecture")
        app.processEvents()
        image = panel.browser.document().resource(
            QTextDocument.ResourceType.ImageResource.value, QUrl("diagram:architecture_overview"))
        self.assertFalse(image.isNull())

    def test_diagrams_render_in_the_current_theme(self):
        from frontend.theme import BUILTINS
        from src.plugins.app.bundled.documentation.panel import DIAGRAM_DIR, diagram_svg, render_diagram

        names = sorted(p.stem for p in DIAGRAM_DIR.glob("*.svg"))
        self.assertEqual(names, ["architecture_overview", "launch_sequence"])
        for theme in ("Gruvbox Dark", "Gruvbox Light"):
            self.window.theme_manager.apply(BUILTINS[theme])
            colors = BUILTINS[theme]["colors"]
            for name in names:
                svg = diagram_svg(name)
                self.assertNotIn("{{text}}", svg)  # every placeholder an element uses is filled in
                self.assertNotIn("{{accent_soft}}", svg)
                self.assertIn(colors["text"], svg)
                self.assertIn(colors["accent"], svg)  # the live telemetry path
                image = render_diagram(name, 860)
                self.assertEqual(image.width(), 860)
                self.assertGreater(image.height(), 400)
        self.window.theme_manager.apply(BUILTINS["Gruvbox Dark"])
        self.assertTrue(render_diagram("no_such_diagram", 860).isNull())
        self.assertIsNone(diagram_svg("../content"))  # names are plain file stems, never paths

    def test_clicking_a_diagram_opens_it_full_size(self):
        from PyQt6.QtCore import QUrl

        from src.plugins.app.bundled.documentation.panel import DiagramDialog

        panel = DocumentationPanel(context=None)
        self.addCleanup(panel.deleteLater)
        panel.show()
        panel._on_anchor_clicked(QUrl("diagram:launch_sequence"))
        app.processEvents()
        dialogs = [d for d in panel.findChildren(DiagramDialog) if d.isVisible()]
        self.assertEqual(len(dialogs), 1)
        self.assertEqual(dialogs[0].windowTitle(), "What happens when you launch training")
        self.assertFalse(dialogs[0].image.pixmap().isNull())
        dialogs[0].close()

    def test_outline_is_categories_articles_and_sections(self):
        from src.plugins.app.bundled.documentation.content import ARTICLES
        from src.plugins.app.bundled.documentation.panel import ARTICLE, CATEGORY, SECTION, article_sections

        panel = DocumentationPanel(context=None)
        self.addCleanup(panel.deleteLater)
        role = Qt.ItemDataRole.UserRole
        categories = [panel.outline.tree.topLevelItem(i) for i in range(panel.outline.tree.topLevelItemCount())]
        self.assertEqual([c.text(0) for c in categories], list(dict.fromkeys(a.category for a in ARTICLES)))
        self.assertTrue(all(c.data(0, role)[0] == CATEGORY and c.isExpanded() for c in categories))
        self.assertEqual(len(panel.article_items()), len(ARTICLES))
        self.assertEqual(panel.outline.tree.currentItem().data(0, role), (ARTICLE, "first_experiment", None))
        for item in panel.article_items():
            kind, article_id, _ = item.data(0, role)
            self.assertEqual(kind, ARTICLE)
            self.assertTrue(item.icon(0).isNull())
            article = get_article_by_id(article_id)
            sections = [item.child(i) for i in range(item.childCount())]
            self.assertEqual([s.text(0) for s in sections], article_sections(article))
            self.assertTrue(all(s.data(0, role)[0] == SECTION for s in sections))

    def article_item(self, panel, article_id):
        return next(i for i in panel.article_items() if i.data(0, Qt.ItemDataRole.UserRole)[1] == article_id)

    def expanded_articles(self, panel):
        return sorted(i.data(0, Qt.ItemDataRole.UserRole)[1] for i in panel.article_items() if i.isExpanded())

    def test_category_headers_collapse_with_one_click(self):
        panel = DocumentationPanel(context=None)
        self.addCleanup(panel.deleteLater)
        header = panel.outline.tree.topLevelItem(0)
        panel._on_outline_clicked(header)
        self.assertFalse(header.isExpanded())
        panel._on_outline_clicked(header)
        self.assertTrue(header.isExpanded())

    def test_only_the_current_article_shows_sections(self):
        panel = DocumentationPanel(context=None)
        self.addCleanup(panel.deleteLater)
        panel._on_outline_clicked(self.article_item(panel, "launching"))
        self.assertEqual(self.expanded_articles(panel), ["launching"])
        tree = panel.outline.tree
        tree.setCurrentItem(self.article_item(panel, "cli_workflows"))
        self.assertEqual(panel.current_article_id, "cli_workflows")
        active = self.article_item(panel, "cli_workflows")
        panel._on_outline_clicked(active)
        active.setExpanded(False)
        self.article_item(panel, "launching").setExpanded(True)
        self.assertEqual(self.expanded_articles(panel), ["cli_workflows"])

    def test_expand_all_and_collapse_all(self):
        panel = DocumentationPanel(context=None)
        self.addCleanup(panel.deleteLater)
        categories = [panel.outline.tree.topLevelItem(i) for i in range(panel.outline.tree.topLevelItemCount())]
        panel.outline.btn_collapse.click()
        self.assertFalse(any(c.isExpanded() for c in categories))
        self.assertEqual(self.expanded_articles(panel), ["first_experiment"])
        panel.outline.btn_expand.click()
        self.assertTrue(all(c.isExpanded() for c in categories))
        self.assertEqual(self.expanded_articles(panel), ["first_experiment"])

    def test_expansion_survives_rebuilding_the_outline(self):
        panel = DocumentationPanel(context=None)
        self.addCleanup(panel.deleteLater)
        panel.outline.btn_collapse.click()
        panel._on_outline_clicked(self.article_item(panel, "launching"))
        panel.outline.search.setText("install")  # still matches the open article, so it stays open
        panel.outline.search.setText("")
        self.assertEqual(panel.current_article_id, "launching")
        self.assertEqual(self.expanded_articles(panel), ["launching"])

    def shown_panel(self, width=1400, height=800):
        panel = DocumentationPanel(context=None)
        self.addCleanup(panel.deleteLater)
        panel.resize(width, height)
        panel.show()
        app.processEvents()
        return panel

    def test_selection_follows_the_reading_position(self):
        """One indicator: the selected outline entry is the section being read."""
        panel = self.shown_panel()
        panel.select_article("launching")
        app.processEvents()
        bar = panel.browser.verticalScrollBar()
        selected = []
        for value in range(0, bar.maximum() + 1, 10):
            bar.setValue(value)
            current = panel.outline.tree.currentItem().data(0, Qt.ItemDataRole.UserRole)
            if not selected or selected[-1] != current:
                selected.append(current)
        sections = self.article_item(panel, "launching").childCount()
        self.assertEqual(selected[0], ("article", "launching", None))  # above the first section
        self.assertEqual([anchor for _, _, anchor in selected[1:]], [f"sec-{i}" for i in range(sections)])

    def test_clicking_any_section_puts_it_at_the_top(self):
        """Even an article's last sections: the page leaves just enough room after its last line."""
        for width, height in ((1400, 800), (1000, 500)):
            panel = self.shown_panel(width, height)
            for article_id in ("launching", "ui_panels", "results_browser", "cli_workflows"):
                item = self.article_item(panel, article_id)
                for j in range(item.childCount()):
                    section = self.article_item(panel, article_id).child(j)
                    anchor = section.data(0, Qt.ItemDataRole.UserRole)[2]
                    panel._on_outline_clicked(section)
                    app.processEvents()
                    heading_y = dict((name, y) for y, name in panel._section_tops())[anchor]
                    offset = heading_y - panel.browser.verticalScrollBar().value()
                    self.assertTrue(-40 <= offset <= 2, (article_id, anchor, offset))
                    self.assertEqual(panel.outline.tree.currentItem().data(0, Qt.ItemDataRole.UserRole)[2], anchor)
                # The room after the last line is just enough: nothing left to scroll past the last section
                bar = panel.browser.verticalScrollBar()
                if panel.browser.document().rootFrame().frameFormat().bottomMargin() > 0:
                    self.assertLessEqual(bar.maximum() - bar.value(), 1, article_id)

    def test_clicking_a_section_opens_its_article_and_scrolls_to_it(self):
        panel = DocumentationPanel(context=None)
        self.addCleanup(panel.deleteLater)
        panel.resize(1200, 700)
        panel.show()
        app.processEvents()
        item = next(i for i in panel.article_items() if i.data(0, Qt.ItemDataRole.UserRole)[1] == "launching")
        last_section = item.child(item.childCount() - 1)
        panel._on_outline_clicked(last_section)
        app.processEvents()
        self.assertEqual(panel.current_article_id, "launching")
        self.assertGreater(panel.browser.verticalScrollBar().value(), 0)

    def test_page_title_and_top_padding_scroll_with_the_article(self):
        from src.plugins.app.bundled.documentation.panel import ARTICLE_TOP_MARGIN, article_body

        article = get_article_by_id("overview")
        body = article_body(article)
        self.assertNotIn("Welcome to Theta-IDE</p>", body)
        self.assertIn('<p class="doc-heading"><a name="sec-0"></a>', body)
        panel = self.shown_panel()
        panel.select_article(article.id)
        document = panel.browser.document()
        self.assertEqual(document.begin().text(), article.title)
        self.assertEqual(document.begin().next().text(), article.summary)
        title = QTextCursor(document)
        self.assertEqual(panel.browser.cursorRect(title).top(), ARTICLE_TOP_MARGIN)
        panel.reader_scroll_bar.setValue(ARTICLE_TOP_MARGIN)
        self.assertEqual(panel.browser.cursorRect(title).top(), 0)
        panel.reader_scroll_bar.setValue(0)
        self.assertEqual(panel.browser.cursorRect(title).top(), ARTICLE_TOP_MARGIN)

    def test_article_column_stays_centered_as_the_pane_resizes(self):
        from src.plugins.app.bundled.documentation.panel import TEXT_WIDTH

        panel = self.shown_panel(width=1500)
        column = panel.browser.parentWidget()
        self.assertEqual(column.width(), TEXT_WIDTH)
        left_margins = []
        for width in (1500, 900):
            panel.resize(width, 800)
            app.processEvents()
            left = column.x()
            right = panel.page.width() - left - column.width()
            self.assertLessEqual(abs(left - right), 1)
            left_margins.append(left)
        self.assertLess(column.width(), TEXT_WIDTH)
        self.assertLess(left_margins[1], left_margins[0])

    def test_scroll_bar_stays_at_the_right_edge_of_the_reader(self):
        panel = self.shown_panel(width=1500)
        bar = panel.reader_scroll_bar
        browser_bar = panel.browser.verticalScrollBar()
        self.assertTrue(bar.isVisible())
        self.assertFalse(browser_bar.isVisible())
        for width in (1500, 900):
            panel.resize(width, 700)
            app.processEvents()
            self.assertLess(panel.page.width() - bar.geometry().right(), 8)
            self.assertGreater(bar.x(), panel.browser.parentWidget().geometry().right())
            self.assertGreater(bar.maximum(), 0)
            self.assertEqual(bar.maximum(), browser_bar.maximum())
            self.assertEqual(bar.pageStep(), browser_bar.pageStep())

        bar.setValue(bar.maximum())
        self.assertEqual(browser_bar.value(), bar.value())
        browser_bar.setValue(browser_bar.maximum() // 2)
        self.assertEqual(bar.value(), browser_bar.value())
        panel.select_article("launching")
        self.assertEqual(bar.value(), 0)
        self.assertEqual(bar.maximum(), browser_bar.maximum())

    def test_article_scrolls_from_both_margins(self):
        panel = self.shown_panel(width=1500)
        page = panel.page
        column = panel.browser.parentWidget()
        y = page.height() // 2
        left = QPoint(column.x() // 2, y)
        right = QPoint((column.geometry().right() + panel.reader_scroll_bar.x()) // 2, y)
        for pos in (left, right):
            self.assertIsNone(page.childAt(pos))
            for pixels, angle in ((0, -120), (-30, 0)):
                with self.subTest(pos=pos, pixels=pixels, angle=angle):
                    panel.reader_scroll_bar.setValue(0)
                    event = QWheelEvent(
                        QPointF(pos), QPointF(page.mapToGlobal(pos)), QPoint(0, pixels), QPoint(0, angle),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False,
                    )
                    app.sendEvent(page, event)
                    self.assertTrue(event.isAccepted())
                    self.assertGreater(panel.browser.verticalScrollBar().value(), 0)
                    self.assertEqual(panel.reader_scroll_bar.value(), panel.browser.verticalScrollBar().value())

    def test_reader_typography_follows_appearance_settings(self):
        manager = self.window.plugin_manager
        self.assertTrue(manager.enable_plugin("documentation"))
        panel = manager.instances["documentation"].panel
        panel.select_article("cli_workflows")
        settings = self.window.settings_manager
        for role, size in (("doc_title", 33), ("doc_heading", 24), ("doc_body", 18), ("code", 16)):
            settings.set("appearance", "typography", "editorial", role, {"family": "JetBrains Mono", "size": size})
        settings.set("appearance", "typography_theme", "editorial")
        app.processEvents()

        doc = panel.browser.document()
        title = get_article_by_id("cli_workflows").title
        title_font = doc.find(title).charFormat().font()
        self.assertEqual(title_font.family(), "JetBrains Mono")
        self.assertEqual(title_font.pixelSize(), 33)
        heading = doc.find("Running Experiments", 0, QTextDocument.FindFlag.FindCaseSensitively)
        self.assertEqual(heading.charFormat().font().pixelSize(), 24)
        self.assertEqual(doc.begin().next().begin().fragment().charFormat().font().pixelSize(), 18)
        command = doc.find("theta launch theta_validation/success/online_smoke")
        self.assertFalse(command.isNull())
        self.assertEqual(command.charFormat().font().pixelSize(), 16)

        settings.set("appearance", "zoom", 1.5)
        self.assertEqual(doc.find(title).charFormat().font().pixelSize(), round(33 * 1.5))
        settings.set("appearance", "typography_theme", "theta")
        self.assertEqual(doc.find(title).charFormat().font().pixelSize(), 45)
        self.assertEqual(panel.current_article_id, "cli_workflows")

    def test_state_persistence_in_settings(self):
        """Enabled and disabled states persist across sessions in settings.toml."""
        manager = self.window.plugin_manager

        # Enable and persist
        manager.enable_plugin("documentation")
        self.assertIn("documentation", self.window.settings_manager.plugins_enabled)

        # Reload with new window
        window2 = self.make_window(self.temp_dir)
        self.assertTrue(window2.plugin_manager.is_plugin_enabled("documentation"))
        self.assertIn("documentation", window2.tabs.tabs)

        # Disable in window2
        window2.plugin_manager.disable_plugin("documentation")
        self.assertNotIn("documentation", window2.settings_manager.plugins_enabled)
        window2.close()

        # Reload with window3 - must remain disabled
        window3 = self.make_window(self.temp_dir)
        self.assertFalse(window3.plugin_manager.is_plugin_enabled("documentation"))
        self.assertNotIn("documentation", window3.tabs.tabs)
        window3.close()


if __name__ == "__main__":
    unittest.main()


def test_guides_are_thetas_own_when_the_workspace_has_a_docs_folder(tmp_path):
    (tmp_path / "docs" / "guides").mkdir(parents=True)
    root = Path(__file__).resolve().parents[1]
    code = "from src.plugins.app.bundled.documentation.content import ARTICLES; print(len(ARTICLES))"
    result = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True,
                            env={**os.environ, "PYTHONPATH": str(root)})
    assert int(result.stdout) > 0, result.stderr
