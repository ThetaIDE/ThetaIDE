"""Knowledge Base panel: one button per knowledge space whose sidebar tab exists."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PyQt6.QtCore import Qt, QUrl
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QWidget
    app = QApplication.instance() or QApplication(sys.argv[:1])
    from frontend.knowledge_panel import ARCHIVE, PROJECT_DOCS, KnowledgePanel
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

    def add(self, tab_id, icon, knowledge=None):
        self.pages[tab_id] = QWidget()
        self.tabs.addTab(self.pages[tab_id], tab_id, icon, tab_id, tab_id=tab_id, knowledge=knowledge)

    def shown(self):
        return [b.tab_id for b in self.panel.buttons]

    def test_only_existing_spaces_are_shown(self):
        self.assertEqual(self.shown(), ["results", "discussion"])

    def test_plugin_spaces_follow_their_tabs(self):
        self.add("papers", "archive", knowledge="Papers to read.")
        self.add("documentation", "documentation")
        self.add("notes", "archive", knowledge="Notes.")
        self.add("plots", "archive")  # a panel that is not a knowledge space
        self.assertEqual(self.shown(), ["documentation", "results", "discussion", "papers", "notes"])
        self.tabs.removeTab("papers")
        self.assertEqual(self.shown(), ["documentation", "results", "discussion", "notes"])

    def test_a_plugin_space_shows_its_tab_title_and_description(self):
        self.add("papers", "archive", knowledge="Papers to read.")
        self.tabs.setCurrentWidget(self.panel)
        button = next(b for b in self.panel.buttons if b.tab_id == "papers")
        self.assertEqual(button.description_label.text(), "Papers to read.")
        button.click()
        self.assertEqual(self.panel.space_title.text(), "papers")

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
        self.add("papers", "archive", knowledge="Papers to read.")
        self.tabs.setCurrentWidget(self.panel)
        next(b for b in self.panel.buttons if b.tab_id == "papers").click()
        self.tabs.removeTab("papers")
        self.assertIs(self.panel.stack.currentWidget(), self.panel.home)
        self.assertNotIn("papers", self.shown())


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

    def test_document_tabs_keep_the_source_editor_open_when_save_fails(self):
        view = self.open_docs()
        readme = self.docs / "README.md"
        plan = self.docs / "plans" / "PLAN.md"
        tabs = view.document_tabs
        assert tabs.isHidden()
        self.panel.resize(950, 600)
        self.panel.show()
        self.addCleanup(self.panel.close)
        tree = view.docs_tree.tree
        item = view.docs_tree.item_for(plan)
        item.parent().setExpanded(True)
        app.processEvents()
        pos = tree.visualItemRect(item).center()
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        assert view.current == plan and tabs.keys() == [plan] and tabs.isHidden()
        QTest.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        assert tabs.keys() == [readme, plan]
        assert not tabs.isHidden()
        view.start_edit()
        view.editor.insertPlainText("Revised ")
        with patch.object(view, "save", return_value=False):
            tabs.bar.setCurrentIndex(0)
            assert tabs.bar.currentIndex() == 1
            assert view.current == plan and view.editing()
            assert not self.panel.close_current_tab()
        tabs.bar.setCurrentIndex(0)
        assert view.current == readme
        assert plan.read_text().startswith("# Revised ")
        plan.unlink()
        view.docs_tree.refresh()
        assert tabs.keys() == [readme] and tabs.isHidden()
        assert self.panel.close_current_tab() and view.current is None

    def test_expanding_a_folder_previews_its_only_nested_document(self):
        outer = self.docs / "reports"
        inner = outer / "weekly"
        inner.mkdir(parents=True)
        report = inner / "SUMMARY.md"
        report.write_text("# Summary\n\nThis week's report.", encoding="utf-8")
        view = self.open_docs()
        docs_tree = view.docs_tree
        tree = docs_tree.tree
        self.panel.resize(800, 600)
        self.panel.show()
        self.addCleanup(self.panel.close)
        app.processEvents()

        folder = docs_tree.item_for(outer)
        index = tree.indexFromItem(folder)
        rect = tree.visualRect(index)
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        self.assertTrue(folder.isExpanded())
        self.assertTrue(docs_tree.item_for(inner).isExpanded())
        self.assertEqual(docs_tree.current_path(), report)
        self.assertEqual(view.current, report)
        self.assertIn("This week's report.", view.browser.toPlainText())

        view.select(self.docs / "README.md")
        arrow = rect.center()
        arrow.setX(rect.left() - tree.indentation() // 2)
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=arrow)
        self.assertFalse(folder.isExpanded())
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=arrow)
        self.assertTrue(folder.isExpanded())
        self.assertEqual(view.current, report)

    def test_folder_expansion_stops_at_choices_and_bulk_expansion_keeps_the_preview(self):
        outer = self.docs / "reports"
        inner = outer / "weekly"
        inner.mkdir(parents=True)
        for name in ("one.md", "two.md"):
            (inner / name).touch()
        singleton = self.docs / "reference" / "README.md"
        singleton.parent.mkdir()
        singleton.touch()
        view = self.open_docs()
        tree = view.docs_tree
        readme = self.docs / "README.md"

        tree.item_for(outer).setExpanded(True)
        self.assertTrue(tree.item_for(inner).isExpanded())
        self.assertEqual(view.current, readme)

        tree.btn_expand.click()
        self.assertTrue(tree.item_for(singleton.parent).isExpanded())
        self.assertEqual(view.current, readme)

        tree.collapse_all()
        tree.search.setText("reference")
        self.assertTrue(tree.item_for(singleton.parent).isExpanded())
        self.assertEqual(view.current, readme)

    def test_uses_the_shared_filetree_toolbar(self):
        tree = self.open_docs().docs_tree
        self.assertIsInstance(tree, FileTreeWidget)
        buttons = {b.button_id for group in tree.header_layout.groups.values() for b in group}
        self.assertEqual(buttons, {"reload", "collapse_all", "expand_all", "search", "sort", "trash", "add_to_archive"})

    def test_archive_hides_both_items_and_can_restore_or_delete_them(self):
        from unittest.mock import patch

        from PyQt6.QtWidgets import QMessageBox

        docs = self.open_docs()
        tree = docs.docs_tree
        source = self.docs / "plans" / "PLAN.md"
        other = self.docs / "plans" / "notes.yaml"
        original = source.read_text(encoding="utf-8")
        tree.select(source)
        item = tree.item_for(source)
        menu = tree.build_context_menu(item)
        action = next(action for action in menu.actions() if action.text() == "Add to Archive")
        self.assertFalse(action.icon().isNull())
        action.trigger()
        self.assertIsNone(tree.item_for(source))
        self.assertFalse(source.exists())
        tree.select(other)
        self.assertTrue(tree.btn_add_to_archive.isEnabled())
        tree.btn_add_to_archive.click()
        self.assertIsNone(tree.item_for(other))

        self.panel.open_space(ARCHIVE)
        archive = self.panel.archive_view
        archive.reload()
        self.assertEqual(self.panel.space_title.text(), "Archive")
        first = self.panel.archive_dir / "PLAN.md"
        second = self.panel.archive_dir / "notes.yaml"
        self.assertEqual(first.read_text(encoding="utf-8"), original)
        archive.select(first)
        self.assertIn("Step one.", archive.browser.toPlainText())
        archive_tree = archive.docs_tree
        menu = archive_tree.build_context_menu(archive_tree.item_for(first))
        actions = {action.text(): action for action in menu.actions()}
        self.assertIn("Delete…", actions)
        self.assertNotIn("Add to Archive", actions)
        actions["Restore"].trigger()
        self.assertFalse(first.exists())
        self.assertEqual(source.read_text(encoding="utf-8"), original)
        self.assertIsNone(archive.current)
        archive.select(second)
        self.assertTrue(archive_tree.btn_delete.isEnabled())
        # Stand in for the OS Trash without touching the user's Trash during the test.
        def trash(path):
            Path(path).rename(self.root / "trashed.yaml")
            return True, ""

        with patch("frontend.project_docs.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
                patch("frontend.project_docs.QFile.moveToTrash", side_effect=trash):
            archive_tree.btn_delete.click()
        self.assertFalse(second.exists())
        self.assertFalse(other.exists())
        self.assertEqual((self.root / "trashed.yaml").read_text(), "key: value\n")
        self.assertIsNone(archive.current)

    def test_archiving_a_folder_keeps_its_relative_paths(self):
        tree = self.open_docs().docs_tree
        tree.select(self.docs / "plans")
        tree.btn_add_to_archive.click()
        self.assertTrue((self.panel.archive_dir / "plans" / "PLAN.md").is_file())
        self.assertTrue((self.panel.archive_dir / "plans" / "notes.yaml").is_file())
        self.assertFalse((self.docs / "plans").exists())
        self.panel.open_space(ARCHIVE)
        self.panel.archive_view.reload()
        archive = self.panel.archive_view.docs_tree
        archive.select(self.panel.archive_dir / "plans")
        archive.btn_restore.click()
        self.assertTrue((self.docs / "plans" / "PLAN.md").is_file())

    def test_an_untracked_copy_can_be_restored_to_a_chosen_folder(self):
        from unittest.mock import patch

        archive_file = self.panel.archive_dir / "legacy.txt"
        archive_file.parent.mkdir(parents=True)
        archive_file.write_text("from an older version")
        self.panel.open_space(ARCHIVE)
        self.panel.archive_view.reload()
        tree = self.panel.archive_view.docs_tree
        menu = tree.build_context_menu(tree.item_for(archive_file))
        action = next(action for action in menu.actions() if action.text() == "Restore to…")
        with patch("frontend.project_docs.QFileDialog.getExistingDirectory", return_value=str(self.docs)):
            action.trigger()
        self.assertFalse(archive_file.exists())
        self.assertEqual((self.docs / "legacy.txt").read_text(), "from an older version")

    def test_results_archive_uses_the_workspace_data_directory(self):
        from unittest.mock import patch
        from zipfile import ZipFile

        from PyQt6.QtWidgets import QMainWindow
        from frontend.local_backend import LocalBackend
        from frontend.results.explorer import RunExplorer
        from src.app.workspace import WorkspacePaths

        paths = WorkspacePaths(self.root, data_dir=self.root / "custom-state")
        source = paths.results / "logs" / "team" / "example" / "output.txt"
        source.parent.mkdir(parents=True)
        source.write_text("Example result", encoding="utf-8")
        window = QMainWindow()
        self.addCleanup(window.close)
        window.workspace_paths = paths
        window.backend = LocalBackend(window, workspace=paths)
        self.addCleanup(window.backend.shutdown)
        tabs = SideTabs()
        window.setCentralWidget(tabs)
        explorer = RunExplorer()
        tabs.addTab(explorer, "Results", "results", "Results", tab_id="results")
        panel = window.knowledge_panel = KnowledgePanel(tabs, archive_dir=paths.knowledge_archive)
        tabs.addTab(panel, "Knowledge Base", "knowledge", "Knowledge", tab_id="knowledge")
        window.show()
        explorer.set_runs([{"group": "team", "experiment_id": "example", "has_run_logs": True}])
        explorer.tree.setCurrentItem(explorer.tree.topLevelItem(0))
        self.assertTrue(explorer.btn_add_to_archive.isEnabled())
        explorer.btn_add_to_archive.click()
        tabs.setCurrentWidget(panel)
        panel.open_space(ARCHIVE)
        window.backend.wait(5000)
        app.processEvents()

        destination = paths.knowledge_archive / "team.zip"
        with ZipFile(destination) as archive:
            self.assertEqual(archive.read("logs/team/example/output.txt"), b"Example result")
        self.assertIsNotNone(panel.archive_view.docs_tree.item_for(destination))
        self.assertTrue(source.is_file())
        panel.archive_view.select(destination)
        with patch("frontend.project_docs.QFileDialog.getExistingDirectory", return_value=str(self.docs)):
            panel.archive_view.docs_tree.btn_restore.click()
        window.backend.wait(5000)
        app.processEvents()
        self.assertFalse(destination.exists())
        self.assertTrue((self.docs / "team.zip").is_file())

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
