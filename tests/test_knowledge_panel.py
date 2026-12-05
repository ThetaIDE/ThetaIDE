"""Knowledge Base panel: one button per knowledge space whose sidebar tab exists."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PyQt6.QtCore import QUrl
    from PyQt6.QtWidgets import QApplication, QWidget
    app = QApplication.instance() or QApplication(sys.argv[:1])
    from frontend.knowledge_panel import PROJECT_DOCS, KnowledgePanel
    from frontend.project_docs import source_position
    from frontend.tree_tools import FileTreeWidget
    from frontend.sidetabs import SideTabs
    HAS_PYQT6 = True
except ImportError:
    HAS_PYQT6 = False


@unittest.skipIf(not HAS_PYQT6, "PyQt6 not installed in current environment")
class TestKnowledgePanel(unittest.TestCase):
    def setUp(self):
        self.tabs = SideTabs()
        self.pages = {}
        for tab_id, icon in (("components", "components"), ("results", "results"), ("discussion", "discussion")):
            self.add(tab_id, icon)
        self.panel = KnowledgePanel(self.tabs)
        self.tabs.addTab(self.panel, "Knowledge Base", "knowledge", "Knowledge", tab_id="knowledge")

    def add(self, tab_id, icon):
        self.pages[tab_id] = QWidget()
        self.tabs.addTab(self.pages[tab_id], tab_id, icon, tab_id, tab_id=tab_id)

    def shown(self):
        return [b.tab_id for b in self.panel.buttons]

    def test_only_existing_spaces_are_shown(self):
        self.assertEqual(self.shown(), ["results", "discussion"])

    def test_plugin_spaces_follow_their_tabs(self):
        self.add("zotero", "archive")
        self.add("documentation", "documentation")
        self.assertEqual(self.shown(), ["documentation", "results", "discussion", "zotero"])
        self.tabs.removeTab("zotero")
        self.assertEqual(self.shown(), ["documentation", "results", "discussion"])

    def test_a_space_opens_inside_the_knowledge_base_with_a_back_bar(self):
        self.tabs.setCurrentWidget(self.panel)
        self.panel.buttons[1].click()
        page = self.pages["discussion"]
        self.assertIs(self.tabs.currentWidget(), self.panel)
        self.assertIs(self.panel.stack.currentWidget(), self.panel.space_page)
        self.assertIs(page.parentWidget(), self.panel.space_page)
        self.assertEqual(self.panel.space_title.text(), "Discussion")
        self.assertTrue(self.tabs.is_lent("discussion"))

    def test_back_returns_the_page_to_its_tab(self):
        self.tabs.setCurrentWidget(self.panel)
        self.panel.buttons[1].click()
        self.panel.back_button.click()
        self.assertIs(self.panel.stack.currentWidget(), self.panel.home)
        self.assertFalse(self.tabs.is_lent("discussion"))
        self.assertGreaterEqual(self.tabs.stack.indexOf(self.pages["discussion"]), 0)

    def test_opening_the_tab_elsewhere_takes_the_page_back(self):
        self.tabs.setCurrentWidget(self.panel)
        self.panel.buttons[0].click()
        self.tabs.setCurrentWidget(self.pages["results"])  # its sidebar button, the View menu or the launcher
        self.assertIs(self.tabs.currentWidget(), self.pages["results"])
        self.assertFalse(self.tabs.is_lent("results"))
        self.assertIs(self.panel.stack.currentWidget(), self.panel.home)

    def test_opening_another_space_returns_the_first(self):
        self.tabs.setCurrentWidget(self.panel)
        self.panel.buttons[0].click()
        self.panel.buttons[1].click()
        self.assertFalse(self.tabs.is_lent("results"))
        self.assertTrue(self.tabs.is_lent("discussion"))

    def test_removing_a_lent_tab_returns_it_first(self):
        self.add("zotero", "archive")
        self.tabs.setCurrentWidget(self.panel)
        next(b for b in self.panel.buttons if b.tab_id == "zotero").click()
        self.tabs.removeTab("zotero")
        self.assertIs(self.panel.stack.currentWidget(), self.panel.home)
        self.assertNotIn("zotero", self.shown())


@unittest.skipIf(not HAS_PYQT6, "PyQt6 not installed in current environment")
class TestProjectDocs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.docs = self.root / "docs"
        (self.docs / "plans").mkdir(parents=True)
        (self.docs / "README.md").write_text("# Index\n\nSee [the plan](plans/PLAN.md).\n", encoding="utf-8")
        (self.docs / "plans" / "PLAN.md").write_text("# The plan\n\nStep one.\n", encoding="utf-8")
        (self.docs / "plans" / "notes.yaml").write_text("key: value\n", encoding="utf-8")
        self.tabs = SideTabs()
        self.panel = KnowledgePanel(self.tabs, docs_dir=self.docs)

    def tearDown(self):
        self.tmp.cleanup()

    def open_docs(self):
        button = next(b for b in self.panel.buttons if b.tab_id == PROJECT_DOCS)
        button.click()
        view = self.panel.docs_view
        view.reload()
        return view

    def test_shown_only_while_the_docs_folder_exists(self):
        self.assertIn(PROJECT_DOCS, [b.tab_id for b in self.panel.buttons])
        missing = KnowledgePanel(SideTabs(), docs_dir=self.root / "nowhere")
        self.assertNotIn(PROJECT_DOCS, [b.tab_id for b in missing.buttons])

    def test_opens_on_the_readme_and_lists_every_file(self):
        view = self.open_docs()
        self.assertIs(self.panel.stack.currentWidget(), self.panel.space_page)
        self.assertIs(view.parentWidget(), self.panel.space_page)
        self.assertEqual(view.current, self.docs / "README.md")
        listed = {item.path().name for item in view.docs_tree.items()}
        self.assertEqual(listed, {"README.md", "plans", "PLAN.md", "notes.yaml"})

    def test_relative_links_open_inside_the_viewer(self):
        view = self.open_docs()
        view._on_link(QUrl("plans/PLAN.md"))
        self.assertEqual(view.current, self.docs / "plans" / "PLAN.md")
        self.assertIn("Step one.", view.browser.toPlainText())

    def test_uses_the_shared_filetree_toolbar(self):
        tree = self.open_docs().docs_tree
        self.assertIsInstance(tree, FileTreeWidget)
        buttons = {b.button_id for group in tree.header_layout.groups.values() for b in group}
        self.assertEqual(buttons, {"reload", "collapse_all", "expand_all", "search", "trash"})

    def test_search_button_reveals_the_filter_and_hides_non_matching_files(self):
        tree = self.open_docs().docs_tree
        self.assertTrue(tree.search.isHidden())
        tree.btn_search.click()
        self.assertFalse(tree.search.isHidden())
        tree.search.setText("plan.md")
        visible = {item.text(0) for item in tree.items() if not item.isHidden()}
        self.assertEqual(visible, {"plans", "PLAN.md"})
        tree.btn_search.click()
        self.assertTrue(tree.search.isHidden())
        self.assertTrue(all(not item.isHidden() for item in tree.items()))

    def test_files_and_folders_inside_docs_can_be_deleted(self):
        tree = self.open_docs().docs_tree
        plan = tree.item_for(self.docs / "plans" / "PLAN.md")
        self.assertEqual(tree.deletion_targets([plan]), [self.docs / "plans" / "PLAN.md"])
        self.assertEqual(tree.deletion_targets([tree.item_for(self.docs / "plans")]), [self.docs / "plans"])

    def test_back_returns_to_the_buttons(self):
        self.open_docs()
        self.assertEqual(self.panel.space_title.text(), "Project Docs")
        self.panel.back_button.click()
        self.assertIs(self.panel.stack.currentWidget(), self.panel.home)

    def test_click_to_edit_then_leave_saves_and_renders(self):
        view = self.open_docs()
        view.select(self.docs / "plans" / "PLAN.md")
        self.assertFalse(view.editing())
        rendered = view.browser.toPlainText().index("Step one")
        view.start_edit(rendered, 0)
        self.assertTrue(view.editing())
        self.assertEqual(view.editor.toPlainText(), "# The plan\n\nStep one.\n")
        self.assertEqual(view.editor.textCursor().position(), view.editor.toPlainText().index("Step one"))
        view.editor.textCursor().insertText("First, ")
        view.finish_edit()
        self.assertFalse(view.editing())
        self.assertEqual((self.docs / "plans" / "PLAN.md").read_text(encoding="utf-8"),
                         "# The plan\n\nFirst, Step one.\n")
        self.assertIn("First, Step one.", view.browser.toPlainText())

    def test_switching_files_saves_an_open_edit(self):
        view = self.open_docs()
        view.select(self.docs / "plans" / "notes.yaml")
        view.start_edit(0, 0)
        view.editor.setPlainText("key: changed\n")
        view.editor.document().setModified(True)
        view.select(self.docs / "README.md")
        self.assertFalse(view.editing())
        self.assertEqual((self.docs / "plans" / "notes.yaml").read_text(encoding="utf-8"), "key: changed\n")

    def test_unmodified_edit_does_not_rewrite_the_file(self):
        view = self.open_docs()
        readme = self.docs / "README.md"
        os.utime(readme, (1_000_000, 1_000_000))
        view.select(readme)
        view.start_edit(0, 0)
        view.finish_edit()
        self.assertEqual(readme.stat().st_mtime, 1_000_000)


@unittest.skipIf(not HAS_PYQT6, "PyQt6 not installed in current environment")
class TestSourcePosition(unittest.TestCase):
    def test_finds_clicked_words_despite_markdown_syntax(self):
        source = "# Title\n\nSome **bold** words and more text.\n"
        rendered = "Some bold words and more text."
        offset = rendered.index("words and")
        self.assertEqual(source_position(rendered, offset, 1, 2, source), source.index("words and"))

    def test_prefers_the_match_nearest_the_block(self):
        source = "repeat line here\n" * 3
        self.assertEqual(source_position("repeat line here", 0, 2, 3, source), 2 * len("repeat line here\n"))


if __name__ == "__main__":
    unittest.main()
