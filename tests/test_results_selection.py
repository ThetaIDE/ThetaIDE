"""The results tree displays the selected scope rather than accumulating switches."""
import os
import sys

import pytest

pytest.importorskip("PyQt6")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from frontend.results.data import Manifest
from frontend.results.explorer import RunExplorer
from frontend.tree_tools import svg_icon

app = QApplication.instance() or QApplication(sys.argv[:1])


def test_history_lists_completed_runs_and_reveals_the_exact_saved_run():
    explorer = RunExplorer()
    older = "nested/exp/20260101-000000"
    newer = "nested/exp/20260102-000000"
    entries = [
        {"group": "g", "experiment_id": older, "finished": True,
         "agents": [{"name": "first", "finished": "2026-01-03T08:00:00Z"},
                    {"name": "second", "finished": "2026-01-03T11:00:00+01:00"}]},
        {"group": "g", "experiment_id": newer, "finished": True,
         "agents": [{"name": "first", "finished": "2026-01-03T09:30:00Z"}]},
        {"group": "g", "experiment_id": "legacy", "finished": True, "has_run_logs": True},
        {"group": "g", "experiment_id": "running", "finished": False, "agents": [{"name": "first"}]},
    ]
    explorer.set_runs(entries)
    explorer.resize(360, 260)
    explorer.show()
    app.processEvents()
    assert explorer.select_run("g", newer)
    original = explorer.tree.currentItem()
    explorer.collapse_all()

    explorer.btn_history.click()
    assert explorer.history.isVisible()
    assert not explorer.tree.isVisible()
    assert explorer.history.count() == 3
    assert older in explorer.history.item(0).toolTip()
    assert newer in explorer.history.item(1).toolTip()
    assert "Completion time unavailable" in explorer.history.item(2).toolTip()
    explorer.search.setText("20260102")
    assert explorer.history.item(0).isHidden()
    explorer.btn_history.click()
    assert explorer.tree.currentItem() == original
    assert not original.parent().isExpanded()

    explorer.search.clear()
    explorer.btn_history.click()
    assert not explorer.history.item(0).isHidden()
    entries[1]["agents"][0]["finished"] = "2026-01-03T10:30:00Z"
    explorer.set_runs(entries, rebuild_tree=False)
    assert newer in explorer.history.item(0).toolTip()
    explorer.search.setText("20260101")
    assert explorer.history.item(0).isHidden()
    item = explorer.history.item(1)
    QTest.mouseClick(explorer.history.viewport(), Qt.MouseButton.LeftButton,
                     pos=explorer.history.visualItemRect(item).center())
    assert not explorer.btn_history.isChecked()
    assert explorer.tree.isVisible()
    assert {(source.experiment_id, source.agent) for source in explorer.checked_sources()} == {
        (older, "first"), (older, "second"),
    }
    row = explorer.tree.currentItem()
    while row is not None:
        assert row.isExpanded()
        row = row.parent()
    explorer.deleteLater()


def test_selection_replaces_previous_scope_and_restores_version():
    explorer = RunExplorer()
    entries = [
        {"group": "g", "experiment_id": name, "agents": [{"name": "a", "started": date}, {"name": "b"}]}
        for name, date in [("z", "2026-01-01T00:00:00"), ("a", "2026-02-01T00:00:00")]
    ]
    explorer.set_runs(entries)
    group = explorer.tree.topLevelItem(0)
    explorer.tree.setCurrentItem(group)
    assert {s.experiment_id for s in explorer.checked_sources()} == {"a"}
    run = group.child(0)
    assert [run.child(i).text(0) for i in range(run.childCount())] == ["a", "b"]
    explorer.add_manifest(Manifest("g", "a", {"a": ["version_0", "version_1"], "b": ["version_0", "version_1"]}, []))
    explorer.tree.setCurrentItem(run)
    assert {(s.agent, s.version) for s in explorer.checked_sources()} == {("a", "version_1"), ("b", "version_1")}
    agent = run.child(0)
    explorer.tree.setCurrentItem(agent.child(0))
    assert [(s.agent, s.version) for s in explorer.checked_sources()] == [("a", "version_0")]
    assert not run.flags() & Qt.ItemFlag.ItemIsUserCheckable
    explorer.set_runs(entries)
    explorer.add_manifest(Manifest("g", "a", {"a": ["version_0", "version_1"], "b": ["version_0", "version_1"]}, []))
    assert [(s.agent, s.version) for s in explorer.checked_sources()] == [("a", "version_0")]
    assert explorer.select_run("g", "z")
    assert {s.experiment_id for s in explorer.checked_sources()} == {"z"}
    explorer.deleteLater()


def test_expand_indicators_follow_method_children_and_survive_a_rebuild():
    explorer = RunExplorer()
    entries = [{"group": "g", "experiment_id": "exp", "agents": [{"name": "single"}, {"name": "multi"}]}]
    explorer.set_runs(entries)
    experiment = explorer.tree.topLevelItem(0).child(0)
    requested = []
    explorer.manifest_wanted.connect(lambda *run: requested.append(run))
    experiment.setExpanded(True)
    assert requested == [("g", "exp")]

    def has_children(item):
        return explorer.tree.model().hasChildren(explorer.tree.indexFromItem(item))

    assert not has_children(experiment.child(0))
    assert not has_children(experiment.child(1))
    manifest = Manifest("g", "exp", {"single": ["version_0"], "multi": ["version_0", "version_1"]}, [])
    explorer.add_manifest(manifest)
    assert not has_children(experiment.child(0))
    method = experiment.child(1)
    assert has_children(method)
    method.setExpanded(True)
    explorer.tree.setCurrentItem(method.child(0))

    explorer.set_runs(entries, {manifest.run_key: manifest})
    method = explorer.tree.topLevelItem(0).child(0).child(1)
    assert method.isExpanded()
    assert explorer.tree.currentItem() == method.child(0)
    explorer.deleteLater()


def test_unstamped_methods_share_an_experiment_with_stamped_runs():
    explorer = RunExplorer()
    stamp = "20260101-000000"
    explorer.set_runs([
        {"group": "g", "experiment_id": "exp", "agents": [{"name": "plain"}]},
        {"group": "g", "experiment_id": f"exp/{stamp}", "agents": [{"name": "saved"}]},
    ])
    experiment = explorer.tree.topLevelItem(0).child(0)
    plain, saved = experiment.child(0), experiment.child(1)
    assert (plain.text(0), saved.text(0), saved.child(0).text(0)) == ("plain", stamp, "saved")
    assert explorer.select_run("g", "exp")
    assert [(s.experiment_id, s.agent) for s in explorer.checked_sources()] == [("exp", "plain")]
    assert explorer.deletion_targets([plain]) == [("g", "exp")]
    assert explorer.deletion_targets([experiment]) == [("g", "exp"), ("g", f"exp/{stamp}")]
    explorer.apply_filter(stamp)
    assert plain.isHidden()
    assert not experiment.isHidden()
    assert not saved.isHidden()
    explorer.deleteLater()


def test_result_folder_icons_keep_the_theme_accent_across_states():
    explorer = RunExplorer()
    explorer.set_runs([{"group": "g", "experiment_id": "nested/exp/20260101-000000", "agents": [{"name": "a"}]}])
    folder = explorer.tree.topLevelItem(0).child(0)
    experiment = folder.child(0)
    normal, off = QIcon.Mode.Normal, QIcon.State.Off
    size = QSize(20, 20)
    for row, name in ((folder, "folder"), (experiment, "config"), (experiment.child(0), "folder")):
        accent = svg_icon(name, {(normal, off): "accent"}).pixmap(size).toImage()
        for mode in (normal, QIcon.Mode.Active, QIcon.Mode.Selected):
            for state in (off, QIcon.State.On):
                assert row.icon(0).pixmap(size, mode, state).toImage() == accent
    explorer.deleteLater()


def test_delete_selection_expands_experiments_and_deduplicates_groups():
    explorer = RunExplorer()
    explorer.set_runs([
        {"group": "g", "experiment_id": name, "agents": [{"name": "a"}]}
        for name in ("x/20260101-000000", "x/20260102-000000", "y")
    ])
    group = explorer.tree.topLevelItem(0)
    group.child(0).setSelected(True)
    group.child(0).child(0).setSelected(True)
    group.child(1).setSelected(True)
    assert explorer.deletion_targets() == [
        ("g", "x/20260101-000000"), ("g", "x/20260102-000000"), ("g", "y")]
    received = []
    explorer.delete_selection_requested.connect(received.append)
    explorer.btn_delete.click()
    assert received == [explorer.deletion_targets()]
    group.setSelected(True)
    assert explorer.deletion_targets() == [("g", None)]
    explorer.deleteLater()


def test_add_figure_uses_the_selected_experiment_or_saved_run():
    explorer = RunExplorer()
    explorer.set_runs([
        {"group": "g", "experiment_id": "nested/exp/20260101-000000", "agents": [{"name": "a"}]},
    ])
    group = explorer.tree.topLevelItem(0)
    folder = group.child(0)
    experiment = folder.child(0)
    run = experiment.child(0)
    requested = []
    explorer.add_figure_requested.connect(requested.append)
    for item in (None, group, folder):
        explorer.tree.setCurrentItem(item)
        assert not explorer.btn_add_figure.isEnabled()
    for item in (experiment, run, run.child(0)):
        explorer.tree.setCurrentItem(item)
        assert explorer.btn_add_figure.isEnabled()
        explorer.btn_add_figure.click()
    assert requested == ["g/nested/exp", "g/nested/exp/20260101-000000", "g/nested/exp/20260101-000000"]
    explorer.deleteLater()


def test_batch_delete_refreshes_once_after_all_callbacks(monkeypatch):
    from types import SimpleNamespace
    from frontend.results.panel import ResultsPanel
    from PyQt6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    calls, callbacks, completed = [], [], []

    def delete(*args):
        calls.append(args[:-1])
        callbacks.append(args[-1])

    panel = SimpleNamespace(
        unfinished=set(), status=SimpleNamespace(setText=lambda text: None),
        loader=SimpleNamespace(backend=SimpleNamespace(delete_run=delete, delete_group=delete)),
        _run_action_done=lambda *args: completed.append(args),
    )
    ResultsPanel._delete_selection(panel, [("g", "a"), ("h", None)])
    assert calls == [("g", "a"), ("h",)]
    callbacks[0](None, "failed")
    assert completed == []
    callbacks[1](None, None)
    assert completed == [("Delete", "failed")]


def test_a_workflow_run_is_one_row_holding_every_nodes_runs():
    explorer = RunExplorer()
    stamp = "20261129-180802_e2e69566"
    explorer.set_runs([{"group": "g", "experiment_id": f"W/{stamp}/{node}", "agents": [{"name": method}]}
                       for node, method in (("online", "DQN"), ("offline", "CQL"))])
    workflow = explorer.tree.topLevelItem(0).child(0)
    run = workflow.child(0)
    assert (workflow.text(0), run.text(0), run.data(0, Qt.ItemDataRole.UserRole)) == ("W", stamp, "workflow")
    assert [run.child(i).text(0) for i in range(run.childCount())] == ["offline", "online"]
    explorer.tree.setCurrentItem(run)
    assert {(s.experiment_id, s.agent) for s in explorer.checked_sources()} == {
        (f"W/{stamp}/online", "DQN"), (f"W/{stamp}/offline", "CQL")}
    requested = []
    explorer.add_figure_requested.connect(requested.append)
    explorer.btn_add_figure.click()
    assert requested == [f"g/W/{stamp}"]
    run.setSelected(True)
    assert explorer.deletion_targets() == [("g", f"W/{stamp}/offline"), ("g", f"W/{stamp}/online")]
    explorer.deleteLater()


def test_a_selected_workflow_run_adds_its_own_top_level_files():
    from types import SimpleNamespace
    from frontend.results.panel import ResultsPanel
    stamp = "20261129-180802_e2e69566"
    explorer = RunExplorer()
    explorer.set_runs([{"group": "g", "experiment_id": f"W/{stamp}/online", "agents": [{"name": "DQN"}]}])
    workflow = explorer.tree.topLevelItem(0).child(0).child(0)
    assert explorer.workflow_run() is None
    explorer.tree.setCurrentItem(workflow)
    assert explorer.workflow_run() == ("g", f"W/{stamp}")
    node = Manifest("g", f"W/{stamp}/online", {}, [{"path": "logs/node.csv", "agent": "DQN"}])
    whole = Manifest("g", f"W/{stamp}", {}, [{"path": f"plots/g/W/{stamp}/Curves.png", "agent": None},
                                             {"path": "logs/node.csv", "agent": "online"}])
    panel = SimpleNamespace(explorer=explorer, run_keys=lambda: [node.run_key],
                            loader=SimpleNamespace(manifests={node.run_key: node, whole.run_key: whole}))
    manifests = ResultsPanel.manifests(panel)
    assert manifests[0] is node
    assert [a["path"] for a in manifests[1].artifacts] == [f"plots/g/W/{stamp}/Curves.png"]
    explorer.deleteLater()


def test_a_saved_figure_spec_is_a_figure_drawn_by_the_desktop():
    from pathlib import Path
    from frontend.results.artifacts import FigureViewer
    from src.app.services.catalog import _artifact_kind
    assert _artifact_kind("plots", Path("plots/g/W/s/Curves.vl.json"), {}) == "figure"
    assert _artifact_kind("logs", Path("logs/g/W/s/workflow.json"), {}) != "figure"
    viewer = FigureViewer()
    for data, message in ((b"{", "not valid JSON"), (b'{"$schema": "other"}', "not a Vega-Lite figure")):
        with pytest.raises(ValueError, match=message):
            viewer.show_data("Curves.vl.json", data)
    assert viewer.web is None
    viewer.deleteLater()
