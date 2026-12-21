"""Config tabs and panes (frontend.config_panes), following Obsidian's tab model."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtCore import QMimeData, QPointF, Qt
from PyQt6.QtGui import QDropEvent
from PyQt6.QtWidgets import QApplication, QSplitter

app = QApplication.instance() or QApplication(sys.argv[:1])

from frontend.config_panes import OPEN_SPLIT, OPEN_TAB, TAB_MIME, ConfigWorkspace, _restorable
from frontend.config_viewer import ConfigViewer
from frontend.document_tabs import TAB_HEIGHT
from src.app.workspace import WorkspacePaths, create_identity


class ConfigTabsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        create_identity(Path(self.tmp.name))
        self.paths = WorkspacePaths(Path(self.tmp.name))
        self.root = self.paths.profiles
        self.locate = self.paths.config_location
        self.exp_dir = self.paths.experiments / "demo"
        self.exp_dir.mkdir(parents=True)
        self.files = {}
        for number, seed in ((1, 42), (2, 7), (3, 99)):
            path = self.exp_dir / f"exp{number}.yaml"
            path.write_text(f"experiment_id: exp{number}\nseed: {seed}\n", encoding="utf-8")
            self.files[number] = path
        self.f1, self.f2, self.f3 = self.files[1], self.files[2], self.files[3]
        self.ws = self.workspace()

    def workspace(self):
        ws = ConfigWorkspace(workspace=self.paths)
        ws._poll_timer.stop()  # Tests drive disk synchronization explicitly.
        self.addCleanup(ws.deleteLater)
        return ws

    @staticmethod
    def rel(number):
        return f"experiment/demo/exp{number}.yaml"

    def open(self, number, target="here", ws=None):
        return (ws or self.ws).open_file(self.files[number], self.rel(number), target)

    @staticmethod
    def labels(pane):
        return [pane.tabText(i) for i in range(pane.count())]


class TestOpening(ConfigTabsCase):
    def test_click_replaces_the_active_tab(self):
        first = self.open(1)
        second = self.open(2)
        self.assertIs(first, second)
        self.assertEqual(self.ws.count(), 1)
        self.assertEqual(self.labels(self.ws.active_pane()), ["exp2"])
        self.assertEqual(second.raw_data["seed"], 7)

    def test_repeated_single_opens_reuse_one_tab(self):
        for number in (1, 1, 1, 2, 2, 3):
            self.open(number)
        self.assertEqual(self.ws.count(), 1)
        self.assertFalse(self.ws.is_pinned(self.ws.current_viewer()))

    def test_click_on_an_open_file_focuses_its_tab(self):
        first = self.open(1)
        self.open(2, OPEN_TAB)
        self.assertIs(self.open(1), first)
        self.assertEqual(self.ws.count(), 2)
        self.assertIs(self.ws.current_viewer(), first)

    def test_pinned_tab_is_kept_and_the_file_opens_beside_it(self):
        pinned = self.open(1)
        self.open(2, OPEN_TAB)
        self.ws.focus_viewer(pinned)
        self.ws.set_pinned(pinned, True)
        opened = self.open(3)
        self.assertIsNot(opened, pinned)
        self.assertEqual(self.labels(self.ws.active_pane()), ["exp1", "exp3", "exp2"])
        self.assertFalse(self.ws.active_pane().tabIcon(0).isNull())
        self.assertTrue(self.ws.active_pane().tabIcon(1).isNull())

    def test_new_tab_opens_after_the_current_tab(self):
        first = self.open(1)
        self.open(2, OPEN_TAB)
        self.ws.focus_viewer(first)
        self.open(3, OPEN_TAB)
        self.assertEqual(self.labels(self.ws.active_pane()), ["exp1", "exp3", "exp2"])
        self.assertIs(self.open(1, OPEN_TAB), first)
        self.assertEqual(self.ws.count(), 3)

    def test_unsaved_edits_are_never_replaced(self):
        self.ws.auto_save = False
        viewer = self.open(1)
        viewer.auto_save = False
        viewer.raw_data["seed"] = 1234
        viewer.is_dirty = True
        viewer.dirty_changed.emit(True)
        self.assertEqual(self.labels(self.ws.active_pane()), ["exp1 ●"])
        self.assertFalse(self.ws.is_pinned(viewer))  # editing does not pin
        other = self.open(2)
        self.assertIsNot(other, viewer)
        self.assertEqual(viewer.raw_data["seed"], 1234)
        self.assertEqual(self.labels(self.ws.active_pane()), ["exp1 ●", "exp2"])

    def test_auto_save_writes_pending_edits_before_replacing(self):
        viewer = self.open(1)
        viewer.raw_data["seed"] = 5
        viewer.is_dirty = True
        self.assertIs(self.open(2), viewer)
        self.assertIn("seed: 5", self.f1.read_text())

    def test_unknown_target_is_rejected(self):
        with self.assertRaises(ValueError):
            self.open(1, "pinned")

    def test_current_tab_changed_is_announced_once_per_change(self):
        events = []
        self.ws.current_tab_changed.connect(lambda rel, viewer: events.append(rel))
        self.open(1)
        self.open(1)
        self.open(2)
        self.assertEqual(events, [self.rel(1), self.rel(2)])

    def test_tab_bar_is_visible_only_while_the_pane_has_multiple_tabs(self):
        self.ws.show()
        self.addCleanup(self.ws.hide)
        bar = self.ws.active_pane().tabBar()
        self.assertFalse(bar.isVisible())

        self.open(1)
        self.assertFalse(bar.isVisible())

        second = self.open(2, OPEN_TAB)
        self.assertTrue(bar.isVisible())
        self.assertEqual(bar.sizeHint().height(), TAB_HEIGHT)

        self.ws.close_viewer(second)
        self.assertFalse(bar.isVisible())
        self.assertTrue(self.ws.current_viewer().isVisible())


class TestPinsAndClosing(ConfigTabsCase):
    def test_double_clicking_a_tab_toggles_its_pin(self):
        viewer = self.open(1)
        bar = self.ws.active_pane().tabBar()
        bar.tabBarDoubleClicked.emit(0)
        self.assertTrue(self.ws.is_pinned(viewer))
        bar.tabBarDoubleClicked.emit(0)
        self.assertFalse(self.ws.is_pinned(viewer))

    def test_tab_menu_offers_pin_close_and_split(self):
        viewer = self.open(1)
        menu = self.ws.active_pane().tab_menu(viewer)
        texts = [a.text() for a in menu.actions() if not a.isSeparator()]
        self.assertEqual(texts, ["Pin", "Close", "Close Others", "Split Right", "Split Down"])
        menu.actions()[0].trigger()
        self.assertTrue(self.ws.is_pinned(viewer))
        self.assertEqual(self.ws.active_pane().tab_menu(viewer).actions()[0].text(), "Unpin")

    def test_close_others_keeps_pinned_tabs(self):
        keep = self.open(1)
        pinned = self.open(2, OPEN_TAB)
        self.ws.set_pinned(pinned, True)
        self.open(3, OPEN_TAB)
        self.ws.close_others(keep)
        self.assertEqual(self.ws.viewers(), [keep, pinned])

    def test_closing_tabs(self):
        self.open(1)
        self.open(2, OPEN_TAB)
        self.open(3, OPEN_TAB)
        self.assertTrue(self.ws.close_current_tab())
        self.assertEqual(self.labels(self.ws.active_pane()), ["exp1", "exp2"])
        self.ws.close_tabs_matching(lambda rel: "exp2" in rel)
        self.assertEqual(self.labels(self.ws.active_pane()), ["exp1"])
        self.ws.active_pane().tabCloseRequested.emit(0)
        self.assertEqual(self.ws.count(), 0)
        self.assertIs(self.ws.current_viewer(), self.ws._fallback_viewer)

    def test_cycling_stays_in_the_active_pane(self):
        self.open(1)
        self.open(2, OPEN_TAB)
        self.open(3, OPEN_TAB)
        pane = self.ws.active_pane()
        pane.setCurrentIndex(0)
        self.ws.next_tab()
        self.ws.next_tab()
        self.assertEqual(pane.currentIndex(), 2)
        self.ws.next_tab()
        self.assertEqual(pane.currentIndex(), 0)
        self.ws.prev_tab()
        self.assertEqual(pane.currentIndex(), 2)

    def test_file_rename_updates_every_tab_of_the_file(self):
        viewer = self.open(1)
        copy = self.ws.split(viewer)
        renamed = []
        self.ws.file_renamed.connect(lambda old, new: renamed.append((old, new)))
        new_rel = "experiment/demo/renamed.yaml"
        viewer.file_renamed.emit(self.rel(1), new_rel)
        self.assertEqual(copy.current_rel_path, new_rel)
        self.assertEqual([self.labels(p) for p in self.ws.panes()], [["renamed"], ["renamed"]])
        self.assertEqual(renamed, [(self.rel(1), new_rel)])


class TestPanes(ConfigTabsCase):
    def test_split_right_shows_the_file_in_a_new_active_pane(self):
        viewer = self.open(1)
        copy = self.ws.split(viewer)
        left, right = self.ws.panes()
        self.assertEqual(self.ws._root.orientation(), Qt.Orientation.Horizontal)
        self.assertIsNot(copy, viewer)
        self.assertEqual(copy.current_rel_path, self.rel(1))
        self.assertIs(self.ws.active_pane(), right)
        self.assertIs(self.ws.current_viewer(), copy)
        self.assertFalse(left.tabBar().property("activePane"))
        self.assertTrue(right.tabBar().property("activePane"))

    def test_open_to_the_right(self):
        self.open(1)
        viewer = self.open(2, OPEN_SPLIT)
        self.assertEqual([self.labels(p) for p in self.ws.panes()], [["exp1"], ["exp2"]])
        self.assertIs(self.ws.current_viewer(), viewer)

    def test_clicks_open_in_the_active_pane(self):
        left = self.open(1)
        self.open(2, OPEN_SPLIT)
        self.ws.focus_viewer(left)
        self.open(3)
        self.assertEqual([self.labels(p) for p in self.ws.panes()], [["exp3"], ["exp2"]])
        self.open(2)  # open in the other pane: focus it there rather than duplicate it
        self.assertIs(self.ws.active_pane(), self.ws.panes()[1])
        self.assertEqual(self.ws.count(), 2)

    def test_open_in_new_tab_can_show_a_file_open_in_another_pane(self):
        self.open(1)
        self.open(2, OPEN_SPLIT)
        self.open(1, OPEN_TAB)
        self.assertEqual([self.labels(p) for p in self.ws.panes()], [["exp1"], ["exp2", "exp1"]])

    def test_double_click_uses_the_same_pane_as_the_first_click(self):
        self.open(1)
        right = self.open(2, OPEN_SPLIT)
        keep_previous = self.ws.open_from_tree(self.f1, self.rel(1), False)
        self.assertEqual(self.ws.current_viewer().current_rel_path, self.rel(1))
        keep_previous()
        self.assertIs(self.ws.active_pane(), self.ws.pane_of(right))
        self.assertEqual([self.labels(p) for p in self.ws.panes()], [["exp1"], ["exp2", "exp1"]])

    def test_a_save_in_one_pane_reloads_the_files_other_tabs(self):
        viewer = self.open(1)
        copy = self.ws.split(viewer)
        viewer.raw_data["seed"] = 11
        self.assertTrue(viewer.save_to_disk())
        self.assertEqual(copy.raw_data["seed"], 11)

    def test_splitting_down_nests_and_closing_folds_the_layout(self):
        viewer = self.open(1)
        right = self.ws.split(viewer, Qt.Orientation.Horizontal)
        bottom = self.ws.split(right, Qt.Orientation.Vertical)
        nested = self.ws._root.widget(1)
        self.assertIsInstance(nested, QSplitter)
        self.assertEqual(nested.orientation(), Qt.Orientation.Vertical)
        self.assertEqual(len(self.ws.panes()), 3)
        self.ws.close_viewer(right)
        self.assertEqual(len(self.ws.panes()), 2)
        self.assertFalse(any(isinstance(self.ws._root.widget(i), QSplitter) for i in range(self.ws._root.count())))
        self.ws.close_viewer(viewer)
        self.assertEqual(self.ws.panes(), [self.ws.pane_of(bottom)])
        self.assertIs(self.ws.current_viewer(), bottom)

    def test_closing_the_active_panes_last_tab_activates_a_neighbour(self):
        left = self.open(1)
        right = self.open(2, OPEN_SPLIT)
        self.ws.close_viewer(right)
        self.assertEqual(len(self.ws.panes()), 1)
        self.assertIs(self.ws.current_viewer(), left)

    def test_moving_a_tab_between_panes(self):
        first = self.open(1)
        self.open(2, OPEN_TAB)
        third = self.open(3, OPEN_SPLIT)
        left, right = self.ws.panes()
        self.ws.move_viewer(first, right, 0)
        self.assertEqual([self.labels(p) for p in self.ws.panes()], [["exp2"], ["exp1", "exp3"]])
        self.assertIs(self.ws.current_viewer(), first)
        self.ws.move_viewer(third, right, 0)
        self.assertEqual(self.labels(right), ["exp3", "exp1"])
        self.ws.move_viewer(self.ws.viewers()[0], right, 5)  # the last tab leaves: its pane closes
        self.assertEqual(self.ws.panes(), [right])
        self.assertEqual(self.labels(right), ["exp3", "exp1", "exp2"])

    def test_dropping_a_dragged_tab_on_another_tab_bar_moves_it(self):
        first = self.open(1)
        self.open(2, OPEN_TAB)
        self.open(3, OPEN_SPLIT)
        right_bar = self.ws.panes()[1].tabBar()
        mime = QMimeData()
        mime.setData(TAB_MIME, b"config-tab")
        self.ws._dragged = first
        event = QDropEvent(QPointF(right_bar.tabRect(0).center()), Qt.DropAction.MoveAction, mime,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        right_bar.dropEvent(event)
        self.ws._dragged = None
        self.assertEqual([self.labels(p) for p in self.ws.panes()], [["exp2"], ["exp1", "exp3"]])

    def test_dragging_a_tab_out_of_its_bar_starts_a_pane_drag(self):
        from PyQt6.QtTest import QTest
        first = self.open(1)
        self.open(2, OPEN_TAB)
        self.ws.resize(800, 500)
        self.ws.show()
        self.addCleanup(self.ws.hide)
        bar = self.ws.active_pane().tabBar()
        start = bar.tabRect(0).center()
        with patch.object(ConfigWorkspace, "_drag_viewer") as drag:
            QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=start)
            QTest.mouseMove(bar, start + start.__class__(5, 0))  # sideways: the bar reorders
            drag.assert_not_called()
            QTest.mouseMove(bar, start + start.__class__(0, bar.height() + 40))
            QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=start + start.__class__(0, bar.height() + 40))
        drag.assert_called_once_with(first, bar)

    def test_middle_click_on_a_tab_closes_it(self):
        from PyQt6.QtTest import QTest
        self.open(1)
        self.open(2, OPEN_TAB)
        self.ws.resize(800, 500)
        self.ws.show()
        self.addCleanup(self.ws.hide)
        bar = self.ws.active_pane().tabBar()
        QTest.mouseClick(bar, Qt.MouseButton.MiddleButton, pos=bar.tabRect(0).center())
        self.assertEqual(self.labels(self.ws.active_pane()), ["exp2"])


class TestLayoutSession(ConfigTabsCase):
    def build_layout(self):
        first = self.open(1)
        self.ws.set_pinned(first, True)
        self.open(2)  # beside the pinned tab
        self.open(3, OPEN_SPLIT)
        self.ws.focus_viewer(self.ws.panes()[0].widget(1))
        return self.ws.layout_state()

    def test_layout_state_records_splits_tabs_pins_and_the_active_pane(self):
        state = self.build_layout()
        self.assertEqual(state["active"], 0)
        root = state["root"]
        self.assertEqual(root["split"], "horizontal")
        self.assertEqual([c["tabs"] for c in root["children"]], [
            [{"path": self.rel(1), "pinned": True}, {"path": self.rel(2), "pinned": False}],
            [{"path": self.rel(3), "pinned": False}],
        ])
        self.assertEqual([c["current"] for c in root["children"]], [1, 0])

    def test_restore_rebuilds_the_layout_and_loads_only_visible_tabs(self):
        state = self.build_layout()
        restored = self.workspace()
        loaded = []
        original = ConfigViewer.load_file

        def load(viewer, path, rel):
            loaded.append(rel)
            return original(viewer, path, rel)

        events = []
        restored.current_tab_changed.connect(lambda rel, viewer: events.append(rel))
        with patch.object(ConfigViewer, "load_file", load):
            self.assertTrue(restored.restore_layout(self.locate, state))
            self.assertEqual(sorted(loaded), [self.rel(2), self.rel(3)])
            self.assertEqual(events, [self.rel(2)])
            self.assertEqual(restored.layout_state()["root"]["children"], state["root"]["children"])
            self.assertEqual(restored.layout_state()["active"], 0)
            hidden = restored.panes()[0].widget(0)
            self.assertTrue(restored.is_pinned(hidden))
            self.assertEqual(hidden.raw_data, {})
            restored.reload_open_files()
            restored.refresh_component_choices()
            self.assertEqual(hidden.raw_data, {})  # Refreshes do not load hidden forms.
            restored.focus_viewer(hidden)
            self.assertEqual(hidden.raw_data["seed"], 42)

    def test_restarting_never_pins_or_adds_tabs(self):
        # The old preview model restored every tab pinned, so each launch added one more tab.
        ws = self.ws
        self.open(1, ws=ws)
        for _ in range(3):
            state = ws.layout_state()
            ws = self.workspace()
            ws.restore_layout(self.locate, state)
            self.assertFalse(ws.is_pinned(ws.current_viewer()))
            self.open(2, ws=ws)
            self.open(3, ws=ws)
            self.assertEqual(ws.count(), 1)

    def test_restore_drops_missing_files_and_empty_panes(self):
        state = self.build_layout()
        self.f3.unlink()
        restored = self.workspace()
        self.assertTrue(restored.restore_layout(self.locate, state))
        self.assertEqual([self.labels(p) for p in restored.panes()], [["exp1", "exp2"]])
        self.assertEqual(restored.current_viewer().current_rel_path, self.rel(2))

    def test_unrestorable_layouts_leave_one_empty_pane(self):
        for state in ({}, None, {"root": {"tabs": [{"path": "experiment/demo/gone.yaml"}]}},
                      {"root": {"split": "horizontal", "children": "bad"}}):
            restored = self.workspace()
            self.assertFalse(restored.restore_layout(self.locate, state))
            self.assertEqual((len(restored.panes()), restored.count()), (1, 0))

    def test_restore_requires_an_empty_workspace(self):
        state = self.build_layout()
        with self.assertRaises(ValueError):
            self.ws.restore_layout(self.locate, state)

    def test_restorable_cleans_malformed_entries(self):
        node = {"split": "diagonal", "sizes": [0, "x"], "children": [
            {"tabs": [{"path": self.rel(1), "pinned": "yes"}, {"path": self.rel(1)}, 7], "current": 9},
            {"tabs": [{"path": self.rel(2)}], "current": 0},
        ]}
        self.assertEqual(_restorable(node, self.locate, [0]), {
            "split": "horizontal", "sizes": [1, 1], "children": [
                {"tabs": [{"path": self.rel(1), "pinned": False}], "current": 0, "index": 0},
                {"tabs": [{"path": self.rel(2), "pinned": False}], "current": 0, "index": 1},
            ]})


class TestDiskSynchronization(ConfigTabsCase):
    def test_external_atomic_save_refreshes_open_form(self):
        viewer = self.open(1)
        replacement = self.f1.with_suffix(".tmp")
        replacement.write_text("experiment_id: exp1\nseed: 123\n", encoding="utf-8")
        replacement.replace(self.f1)
        self.ws._reload_external_changes()
        self.assertEqual(viewer.raw_data["seed"], 123)

    def test_external_save_does_not_overwrite_dirty_form(self):
        viewer = self.open(1)
        viewer.is_dirty = True
        viewer.raw_data["seed"] = 99
        self.f1.write_text("experiment_id: exp1\nseed: 123\n", encoding="utf-8")
        self.ws._reload_external_changes()
        self.assertEqual(viewer.raw_data["seed"], 99)
        self.assertTrue(viewer.is_dirty)

    def test_refresh_button_reloads_all_open_forms_and_removes_deleted_sweep(self):
        from frontend.config_panel.controls import ConfigBox
        from frontend.config_tree import ConfigTreeWidget
        self.f1.write_text("methods: {BlendRL: {agent: ppo, model: dnn}}\ntuning: {component: search}\n")
        v1 = self.open(1)
        v2 = self.open(2, OPEN_TAB)
        tree = ConfigTreeWidget(root_dir=self.root, mode="experiments")
        self.addCleanup(tree.close)
        tree.refresh_requested.connect(self.ws.reload_open_files)
        self.f1.write_text("methods: {BlendRL: {agent: ppo, model: blendrl}}\n")
        self.f2.write_text("seed: 123\n")
        tree.btn_refresh.click()
        self.assertEqual(v1.raw_data["methods"]["BlendRL"]["model"], "blendrl")
        self.assertNotIn("tuning", v1.raw_data)
        self.assertFalse(any(box.property("configSection") == "sweep" for box in v1.findChildren(ConfigBox)))
        self.assertEqual(v2.raw_data["seed"], 123)
        self.assertEqual(self.ws._disk_contents[str(self.f1)], self.f1.read_bytes())

    def test_manual_refresh_preserves_unsaved_form_and_disk_changes(self):
        self.ws.auto_save = False
        viewer = self.open(1)
        viewer.raw_data["seed"] = 99
        viewer.is_dirty = True
        self.f1.write_text("seed: 123\n")
        self.ws.reload_open_files()
        self.assertEqual(viewer.raw_data["seed"], 99)
        self.assertTrue(viewer.is_dirty)
        self.assertEqual(self.f1.read_text(), "seed: 123\n")


if __name__ == "__main__":
    unittest.main()
