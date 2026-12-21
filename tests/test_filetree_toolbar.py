"""Unit tests for the ConfigTreeWidget header toolbar:
- 2-row layout with left and right groups per row
- 4 creation buttons positioned on row 2 left
- Draggable buttons that can be reordered within groups and moved between groups
- Persistence and resetting to default layout
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtCore import QPoint, QSettings, Qt
from PyQt6.QtWidgets import QApplication, QMenu, QTreeWidget

app = QApplication.instance() or QApplication(sys.argv[:1])

from frontend.config_tree import ConfigTreeWidget, DraggableToolButton, TreeHeaderWidget
from frontend.tree_tools import FileTreeItem, FileTreeWidget
from src.app.workspace import workspace_layout
from workspace_helpers import workspace


class TestFileTreeToolbar(unittest.TestCase):
    def setUp(self):
        QSettings("ThetaIDE", "ThetaIDE").clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        base = Path(self.temp_dir.name).resolve()
        self.root = workspace(base) / workspace_layout("profiles")
        self.experiments = base / workspace_layout("experiments")
        (self.experiments / "cartpole").mkdir(parents=True)
        (self.experiments / "cartpole" / "exp1.yaml").write_text("experiment_id: exp1\n", encoding="utf-8")
        self.tree_exp = ConfigTreeWidget(root_dir=self.root, mode="experiments")

    def tearDown(self):
        self.tree_exp.close()
        self.temp_dir.cleanup()
        QSettings("ThetaIDE", "ThetaIDE").clear()


    def test_buttons_are_draggable(self):
        """Verify toolbar buttons are DraggableToolButton instances."""
        for b in [
            self.tree_exp.btn_new_group,
            self.tree_exp.btn_new_subfolder,
            self.tree_exp.btn_new_experiment,
            self.tree_exp.btn_duplicate,
            self.tree_exp.btn_refresh,
            self.tree_exp.btn_launch,
            self.tree_exp.btn_delete,
        ]:
            self.assertIsInstance(b, DraggableToolButton)

    def test_reorder_buttons_within_group(self):
        """Verify moving a button within the same group reorders it."""
        hw = self.tree_exp.header_widget
        # Move 'copy' (index 3) to the beginning (index 0) of row2_left
        hw.move_button("copy", "row2_left", 0)

        r2_left_ids = [b.button_id for b in hw.header_layout.groups["row2_left"]]
        self.assertEqual(r2_left_ids, ["copy", "new_folder", "new_subfolder", "new_file"])

    def test_move_button_between_groups(self):
        """Verify moving a button between different groups."""
        hw = self.tree_exp.header_widget
        # Move 'copy' from row2_left to row1_right at index 0
        hw.move_button("copy", "row1_right", 0)

        r2_left_ids = [b.button_id for b in hw.header_layout.groups["row2_left"]]
        self.assertNotIn("copy", r2_left_ids)
        self.assertEqual(r2_left_ids, ["new_folder", "new_subfolder", "new_file"])

        r1_right_ids = [b.button_id for b in hw.header_layout.groups["row1_right"]]
        self.assertIn("copy", r1_right_ids)
        self.assertEqual(r1_right_ids, ["copy", "launch", "export", "raw_yaml"])


    def test_results_toolbar_reorders_persists_and_resets(self):
        from frontend.results.explorer import RunExplorer

        explorer = RunExplorer()
        try:
            self.assertIsInstance(explorer.btn_archive, DraggableToolButton)
            self.assertIsInstance(explorer.btn_delete, DraggableToolButton)
            explorer.header_widget.move_button("archive", "row1_left", 0)
            restored = RunExplorer()
            try:
                self.assertEqual(restored.header_layout.groups["row1_left"][0].button_id, "archive")
                restored.reset_toolbar_layout()
                self.assertEqual([b.button_id for b in restored.header_layout.groups["row2_left"]],
                                 ["archive", "trash", "add_to_archive"])
            finally:
                restored.close()
        finally:
            explorer.close()


    def test_components_mode_default_layout(self):
        """Verify components mode has creation buttons on row 2 left."""
        tree_comp = ConfigTreeWidget(root_dir=self.root, mode="components")
        try:
            hw = tree_comp.header_widget
            groups = hw.header_layout.groups
            self.assertEqual([b.button_id for b in groups["row1_left"]], ["reload", "collapse_all", "expand_all", "search", "sort"])
            self.assertEqual([b.button_id for b in groups["row1_right"]], ["plus", "hub", "raw_yaml"])
            self.assertEqual([b.button_id for b in groups["row2_left"]], ["copy", "deep_copy"])
            self.assertEqual([b.button_id for b in groups["row2_right"]], ["trash", "add_to_archive"])
        finally:
            tree_comp.close()

    def test_config_toolbar_and_context_menu_use_the_same_delete_target(self):
        (self.root / "agent").mkdir(parents=True)
        (self.root / "agent" / "ppo.yaml").touch()
        components = ConfigTreeWidget(root_dir=self.root, mode="components")
        self.addCleanup(components.close)
        for widget, path in ((self.tree_exp, "experiment/cartpole/exp1.yaml"), (components, "agent/ppo.yaml")):
            with self.subTest(mode=widget.mode), patch.object(widget, "prompt_delete") as delete:
                self.assertFalse(widget.btn_delete.isEnabled())
                widget.select_file(path, emit_signal=False)
                self.assertTrue(widget.btn_delete.isEnabled())
                widget.btn_delete.click()
                action = widget.build_context_menu(widget.tree.currentItem()).actions()[-1]
                self.assertEqual(action.text(), "Delete…")
                action.trigger()
                self.assertEqual([call.args for call in delete.call_args_list], [(path,), (path,)])

    def test_archiving_an_experiment_updates_its_tree_and_reports_its_removed_path(self):
        from src.app.services.knowledge_archive import restore_entry

        widget = self.tree_exp
        widget.archive_directory = Path(self.temp_dir.name) / "archive"
        relative = "experiment/cartpole/exp1.yaml"
        removed = []
        widget.file_deleted.connect(removed.append)
        widget.select_file(relative, emit_signal=False)
        widget.btn_add_to_archive.click()
        self.assertEqual(removed, [relative])
        self.assertFalse(widget.select_file(relative, emit_signal=False))
        self.assertFalse(widget.location(relative).exists())
        self.assertEqual(restore_entry(widget.archive_directory / "exp1.yaml"), (widget.location(relative).resolve(),))
        widget.populate()
        widget.select_file(relative, emit_signal=False)
        self.assertEqual(widget.tree.currentItem().text(0), "exp1")

    def test_expanding_a_group_follows_lazy_single_subfolders(self):
        widget = self.tree_exp
        folder = self.experiments / "nested"
        leaf = folder / "only" / "deeper"
        leaf.mkdir(parents=True)
        (folder / "alongside.yaml").touch()
        (leaf / "experiment.yaml").touch()
        widget.populate()
        top = widget._directory_item("experiment/nested")
        self.assertEqual(top.childCount(), 0)

        top.setExpanded(True)

        only = widget._directory_item("experiment/nested/only", load=False)
        deeper = widget._directory_item("experiment/nested/only/deeper", load=False)
        self.assertEqual(only.text(0), "only")
        self.assertEqual(deeper.text(0), "deeper")
        self.assertTrue(only.isExpanded())
        self.assertTrue(deeper.isExpanded())
        self.assertEqual(deeper.child(0).text(0), "experiment")

    def test_updated_sort_reorders_collapsed_ancestors_and_restores_default(self):
        root = self.experiments
        older = root / "alpha" / "zulu"
        newer = root / "alpha" / "other"
        sibling = root / "zeta"
        for folder in (older, newer, sibling):
            folder.mkdir(parents=True)
            file = folder / "existing.yaml"
            file.touch()
        original = time.time() + 60
        for folder in (older, newer, sibling, root / "alpha"):
            os.utime(folder, (original, original))
            file = folder / "existing.yaml"
            if file.exists():
                stamp = original + (30 if folder == sibling else 20 if folder == newer else 10)
                os.utime(file, (stamp, stamp))
        widget = self.tree_exp
        widget.populate()
        tree = widget.tree
        alpha = widget._directory_item("experiment/alpha")
        self.assertEqual(alpha.childCount(), 0)
        menu = widget.btn_sort.findChild(QMenu)
        actions = {action.text(): action for action in menu.actions()}
        self.assertEqual(list(actions), ["Default", "Alphabetical", "Last created", "Last updated"])
        actions["Last updated"].trigger()
        self.assertEqual(tree.topLevelItem(0).text(0), "zeta")
        self.assertEqual(alpha.childCount(), 0)
        new_file = older / "deep.yaml"
        new_file.touch()
        os.utime(new_file, (original + 50, original + 50))
        os.utime(older, (original, original))
        widget._refresh_changed_files(added=[new_file])
        self.assertIs(tree.topLevelItem(0), alpha)
        self.assertEqual(alpha.childCount(), 0)
        alpha.setExpanded(True)
        self.assertEqual(alpha.child(0).text(0), "zulu")
        tree.setCurrentItem(alpha.child(0))
        actions["Default"].trigger()
        self.assertEqual([alpha.child(i).text(0) for i in range(2)], ["other", "zulu"])
        self.assertIs(tree.currentItem(), alpha.child(1))
        self.assertTrue(alpha.isExpanded())

    def test_date_modes_use_distinct_timestamps_and_keep_folders_first(self):
        widget = FileTreeWidget()
        self.addCleanup(widget.close)
        tree = QTreeWidget(widget)
        widget._connect_file_tree(tree)
        alpha = FileTreeItem(tree, ["alpha"], folder=True)
        beta = FileTreeItem(tree, ["beta"], folder=True)
        FileTreeItem(alpha, ["edited"], activity=(1, 20))
        FileTreeItem(beta, ["created"], activity=(10, 10))
        FileTreeItem(tree, ["latest file"], activity=(50, 50))
        widget._change_sort_mode("created")
        self.assertEqual([tree.topLevelItem(i).text(0) for i in range(3)], ["beta", "alpha", "latest file"])
        widget._change_sort_mode("updated")
        self.assertEqual([tree.topLevelItem(i).text(0) for i in range(3)], ["alpha", "beta", "latest file"])
        widget._change_sort_mode("name")
        self.assertEqual([tree.topLevelItem(i).text(0) for i in range(3)], ["alpha", "beta", "latest file"])


if __name__ == "__main__":
    unittest.main()
