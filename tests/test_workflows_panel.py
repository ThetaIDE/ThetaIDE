"""The Workflows panel: its tree of saved workflows, the diagram with derived ports, and Run."""

import os
import sys
from pathlib import Path
from unittest import mock

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv[:1])

from frontend.workflows.workflows_panel import VALIDATION_DELAY_MS, WorkflowsPanel, node_id_for  # noqa: E402
from src.app.pipeline.workflow.document import ExperimentNode, PlotNode, WorkflowGraph  # noqa: E402
from src.app.pipeline.workflow.ports import NodePorts  # noqa: E402
from src.app.workspace import WorkspacePaths  # noqa: E402

T = "theta.transitions/v1"
ONLINE = NodePorts({"metrics": (), "dataset": (T,), "checkpoint": ("sb3.zip",)}, {},
                   settings={"eval_episodes": 0, "env.num_envs": 1, "save_dataset": True, "group": "g"})
OFFLINE = NodePorts({"metrics": (), "checkpoint": ("d3rlpy.d3",)}, {"dataset_path": (T,)},
                    settings={"eval_episodes": 0, "env.num_envs": 1})
PLOT = NodePorts({}, {"sources": ("metrics",)})


def fake_ports(graph, node_id):
    node = graph.nodes[node_id]
    if isinstance(node, PlotNode):
        return PLOT
    if node.experiment == "G/Broken":
        return NodePorts({}, {}, "Unknown experiment")
    return ONLINE if node.experiment.endswith("Online") else OFFLINE


DOCUMENT = {"nodes": {"online": {"experiment": "G/Online", "pos": [0, 0]},
                      "offline": {"experiment": "G/Offline", "pos": [320, 0]},
                      "compare": {"plot": "convergence", "pos": [640, 0]}},
            "connections": [{"from": "online.dataset", "to": "offline.dataset_path"},
                            {"from": ["online.metrics", "offline.metrics"], "to": "compare.sources"}]}


@pytest.fixture
def panel(tmp_path):
    paths = WorkspacePaths(tmp_path)
    widget = WorkflowsPanel(paths=paths, derive_ports=fake_ports)
    yield widget
    widget.deleteLater()


def save(panel, workflow_id, document=DOCUMENT) -> Path:
    path = panel.workflow_dir / f"{workflow_id}.yaml"
    WorkflowGraph.from_dict(document).save_yaml(path)
    panel.tree.populate()
    return path


def tree_rows(panel):
    rows = []
    panel.tree._visit(lambda item: rows.append(item.text(0)))
    return rows


def test_a_new_panel_starts_an_empty_workflow(panel):
    assert panel.scene.graph.nodes == {} and panel.source_path is None
    assert panel.params_box.workflow_id == "Workflows/Untitled"
    panel.validate_run()
    assert not panel.btn_run.isEnabled() and "Add an experiment node" in panel.btn_run.toolTip()


def test_the_tree_lists_saved_workflows_by_group(panel):
    save(panel, "Workflows Dev/Online vs Offline")
    save(panel, "Other/Second")
    assert tree_rows(panel) == ["Other", "Second", "Workflows Dev", "Online vs Offline"]
    panel.tree.filter_tree("second")
    assert [r for r in range(panel.tree.tree.topLevelItemCount()) if not panel.tree.tree.topLevelItem(r).isHidden()] == [0]


def test_archiving_a_workflow_removes_its_row_and_restores_to_the_same_group(panel):
    from src.app.services.knowledge_archive import restore_entry

    first = save(panel, "Group/Online vs Offline")
    second = save(panel, "Other/Online vs Offline")
    panel.tree.archive_directory = panel.paths.knowledge_archive
    for path in (first, second):
        panel.load_file(path)
        panel.tree.btn_add_to_archive.click()
        assert panel.source_path is None
        assert panel.tree._find(path) is None
        assert not path.exists()
    assert restore_entry(panel.paths.knowledge_archive / "Online vs Offline.yaml") == (first,)
    assert restore_entry(panel.paths.knowledge_archive / "Online vs Offline (2).yaml") == (second,)
    panel.tree.populate()
    assert tree_rows(panel) == ["Group", "Online vs Offline", "Other", "Online vs Offline"]


def test_selecting_a_workflow_loads_it_with_derived_ports_and_wires(panel):
    path = save(panel, "Workflows Dev/Online vs Offline")
    panel.load_file(path)
    assert panel.source_path == path
    assert (panel.params_box.name, panel.params_box.group) == ("Online vs Offline", "Workflows Dev")
    items = panel.scene.node_items
    assert set(items["online"].output_items) == {"metrics", "dataset", "checkpoint"}
    assert set(items["offline"].input_items) == {"dataset_path"}
    assert set(items["compare"].input_items) == {"sources"}
    # One wire per connection source.
    assert sorted(f"{w.source} -> {w.connection.target}" for w in panel.scene.string_items) == [
        "offline.metrics -> compare.sources", "online.dataset -> offline.dataset_path",
        "online.metrics -> compare.sources"]


def test_parameters_and_inspector_share_the_middle_column(panel):
    panel.resize(1200, 750)
    panel.show()
    panel.load_file(save(panel, "G/W"))
    app.processEvents()
    middle = panel.splitter.widget(1)
    assert panel.splitter.widget(0) is panel.tree and panel.splitter.widget(2) is panel.canvas_view
    assert middle.widget(0) is panel.params_scroll and middle.widget(1) is panel.inspector_panel
    assert panel.params_scroll.horizontalScrollBar().maximum() == 0
    canvas = panel.canvas_view.geometry()
    panel.scene.node_items["offline"].setSelected(True)
    app.processEvents()
    assert panel.inspector_panel.isVisible() and panel.canvas_view.geometry() == canvas


def test_vertical_diagram_ports_wire_previews_and_saved_placement(panel):
    path = save(panel, "G/W")
    panel.load_file(path)
    scene = panel.scene
    online, offline, plot = (scene.node_items[n] for n in ("online", "offline", "compare"))
    assert online.sceneBoundingRect().bottom() < offline.y() < plot.y()
    outputs = list(online.output_items.values())
    assert all(p.y() == online.boundingRect().bottom() for p in outputs)
    assert len({p.x() for p in outputs}) == len(outputs)
    assert all(p.y() == 0 for p in offline.input_items.values())

    wire = next(w for w in scene.string_items if w.source.node == "online" and w.connection.target.node == "compare")
    route = wire.path()
    start, end = wire.src_port_item.scene_center(), wire.tgt_port_item.scene_center()
    first, last = route.elementAt(1), route.elementAt(route.elementCount() - 2)
    assert first.x == start.x() and first.y > start.y()
    assert last.x == end.x() and last.y < end.y()
    assert not any(offline.sceneBoundingRect().contains(route.pointAtPercent(i / 100)) for i in range(101))
    for port, dest in ((wire.src_port_item, end), (wire.tgt_port_item, start)):
        scene.on_port_clicked(port)
        scene.temp_wire.set_target_pos(dest, is_valid=True)
        assert scene.temp_wire.path() == route
        scene._cancel_wire_drag()

    offline.moveBy(350, 25)
    assert wire.path() != route
    moved = offline.pos()
    panel.run_workflow()
    panel.load_file(path)
    loaded = panel.scene.node_items["offline"].pos()
    # Workflow files round each document coordinate to a tenth.
    assert (loaded.x(), loaded.y()) == pytest.approx((moved.x(), moved.y()), abs=0.1)


def test_adding_nodes_extends_the_diagram_downward(panel):
    first = panel.add_experiment_node("G/Online")
    second = panel.add_plot_node("convergence")
    assert panel.scene.node_items[second.id].y() > panel.scene.node_items[first.id].sceneBoundingRect().bottom()


def test_an_invalid_saved_workflow_is_reported_not_loaded(panel):
    path = panel.workflow_dir / "G" / "old.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("id: old\nstrings: []\n")
    with mock.patch.object(QMessageBox, "warning") as warning:
        panel.load_file(path)
    assert "Unknown workflow keys" in warning.call_args.args[2]
    assert panel.source_path is None


def test_ports_connect_only_by_contract(panel):
    online = panel.add_experiment_node("G/Online")
    offline = panel.add_experiment_node("G/Offline")
    plot = panel.add_plot_node("convergence", "Learning curve")
    assert (online.id, offline.id, plot.id) == ("online", "offline", "learning_curve")
    panel.refresh_ports()
    items = panel.scene.node_items
    scene = panel.scene
    # An artifact does not feed a plot, and metrics do not feed a dataset key.
    assert not scene.connect_ports(items["online"].output_items["dataset"], items["learning_curve"].input_items["sources"])
    assert not scene.connect_ports(items["online"].output_items["metrics"], items["offline"].input_items["dataset_path"])
    assert not scene.connect_ports(items["online"].output_items["checkpoint"], items["offline"].input_items["dataset_path"])
    assert scene.connect_ports(items["online"].output_items["dataset"], items["offline"].input_items["dataset_path"])
    # A plot's sources gather several metrics outputs into one connection.
    assert scene.connect_ports(items["online"].output_items["metrics"], items["learning_curve"].input_items["sources"])
    assert scene.connect_ports(scene.node_items["offline"].output_items["metrics"],
                               scene.node_items["learning_curve"].input_items["sources"])
    assert [c.to_dict() for c in scene.graph.connections] == [
        {"from": "online.dataset", "to": "offline.dataset_path"},
        {"from": ["online.metrics", "offline.metrics"], "to": "learning_curve.sources"}]
    # A connection back upstream would form a cycle.
    assert not scene.connect_ports(scene.node_items["offline"].output_items["metrics"],
                                   scene.node_items["learning_curve"].input_items["sources"])


def test_disconnecting_one_source_keeps_the_others(panel):
    panel.load_file(save(panel, "G/W"))
    scene = panel.scene
    wire = next(w for w in scene.string_items if str(w.source) == "online.metrics")
    scene.disconnect(wire.connection, wire.source)
    assert [c.to_dict() for c in scene.graph.connections][1] == {"from": "offline.metrics", "to": "compare.sources"}
    scene.remove_node_from_scene("offline")
    assert [c.to_dict() for c in scene.graph.connections] == []


def test_edits_disable_run_until_the_debounced_check(panel):
    assert panel.validation_timer.interval() == VALIDATION_DELAY_MS
    panel.load_file(save(panel, "G/W"))
    assert not panel.btn_run.isEnabled() and panel.validation_timer.isActive()
    panel.validate_run()
    assert panel.btn_run.isEnabled(), panel.btn_run.toolTip()
    panel.add_experiment_node("G/Broken")
    assert not panel.btn_run.isEnabled()
    panel.validate_run()
    assert "Unknown experiment" in panel.btn_run.toolTip()


def test_a_plot_without_connections_cannot_run(panel):
    panel.add_experiment_node("G/Online")
    panel.add_plot_node("convergence")
    panel.validate_run()
    assert "Connect the experiments plot node 'convergence' draws" in panel.btn_run.toolTip()


def test_run_saves_to_group_and_name_then_requests_the_run(panel):
    panel.load_file(save(panel, "G/W"))
    panel.params_box.editors["name"].setText("Mine")
    requested = []
    panel.run_requested.connect(requested.append)
    panel.run_workflow()
    target = panel.workflow_dir / "G" / "Mine.yaml"
    assert requested == ["G/Mine"]
    assert WorkflowGraph.load_yaml(target).to_dict() == WorkflowGraph.from_dict(DOCUMENT).to_dict()
    assert panel.tree._key(panel.tree.tree.currentItem()) == target


def test_run_asks_before_replacing_another_saved_workflow(panel):
    existing = save(panel, "G/Taken", {"description": "mine", "nodes": {"a": {"experiment": "G/Online"}}})
    panel.load_file(save(panel, "G/W"))
    panel.params_box.editors["name"].setText("Taken")
    requested = []
    panel.run_requested.connect(requested.append)
    with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
        panel.run_workflow()
    assert requested == [] and WorkflowGraph.load_yaml(existing).description == "mine"


def test_saved_workflows_can_be_deleted(panel):
    path = save(panel, "G/W")
    tree = panel.tree
    item = tree._find(path)
    assert tree.deletion_targets([item]) == [path]
    assert tree.deletion_targets([tree.tree.topLevelItem(0)]) == []
    with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        tree._prompt_delete_targets([path])
    assert not path.exists() and tree_rows(panel) == []


def test_the_inspector_shows_a_node_or_a_connection(panel):
    panel.load_file(save(panel, "G/W"))
    panel.show()
    app.processEvents()
    assert not panel.inspector_panel.isVisible()
    panel.scene.node_items["offline"].setSelected(True)
    assert panel.inspector_panel.isVisible() and panel.inspector_title.text() == "NODE: offline"
    panel.scene.clearSelection()
    wire = next(w for w in panel.scene.string_items if str(w.connection.target) == "offline.dataset_path")
    wire.setSelected(True)
    assert panel.inspector_title.text() == "CONNECTION"
    from PyQt6.QtWidgets import QComboBox
    assert panel.inspector_panel.findChild(QComboBox) is None  # its settings live in its box
    stray = [w for w in QApplication.topLevelWidgets() if w.isVisible() and w is not panel]
    assert stray == []


def test_the_parameter_box_edits_identity_timestamp_and_params(panel):
    panel.load_file(save(panel, "G/W"))
    box = panel.params_box
    assert box.graph is panel.scene.graph
    box.editors["timestamp"].setChecked(False)
    assert panel.scene.graph.timestamp is False
    # Params offers the settings every experiment node shares, minus the workflow's own identity keys.
    assert list(panel.shared_settings()) == ["env.num_envs", "eval_episodes"]
    box.set_workflow_param("eval_episodes", 0)
    box.editors["params.eval_episodes"].setValue(10)
    assert panel.scene.graph.params == {"eval_episodes": 10}
    box.remove_workflow_param("eval_episodes")
    assert panel.scene.graph.params == {} and "params.eval_episodes" not in box.editors
    box.editors["group"].setText("")
    panel.validate_run()
    assert "Group uses letters" in panel.btn_run.toolTip()


def test_nested_params_are_edited_as_dotted_keys(panel):
    panel.load_file(save(panel, "G/W", {**DOCUMENT, "params": {"env": {"num_envs": 2}}}))
    assert panel.scene.graph.params == {"env.num_envs": 2}


def test_node_ids_come_from_names():
    assert node_id_for("Online vs Offline", {}) == "online_vs_offline"
    assert node_id_for("Online", {"online": 1}) == "online_2"
    assert node_id_for("2nd", {}) == "n_2nd"


def test_a_pending_node_draws_the_ports_its_connections_name(panel, tmp_path):
    pending = WorkflowsPanel(paths=WorkspacePaths(tmp_path), derive_ports=lambda graph, node_id: None)
    pending.load_file(save(pending, "G/W"))
    assert set(pending.scene.node_items["online"].output_items) == {"dataset", "metrics"}
    assert len(pending.scene.string_items) == 3
    pending.validate_run()
    assert "Deriving the ports" in pending.btn_run.toolTip()
    pending.deleteLater()


def test_a_plot_nodes_parameters_use_the_figure_box_without_its_sources(panel):
    from frontend.workflows.plot_params import PlotParametersBox
    panel.load_file(save(panel, "G/W", {**DOCUMENT, "nodes": {**DOCUMENT["nodes"], "compare": {
        "plot": "convergence", "label": "Curves", "params": {"metric": "eval/reward"}}}}))
    panel.show()
    panel.scene.node_items["compare"].setSelected(True)
    app.processEvents()
    box = panel.inspector_panel.findChild(PlotParametersBox)
    assert box is not None and "sources" not in box.editors and box.editors["metric"].text() == "eval/reward"
    box.set_param("line_width", 4)
    node = panel.scene.graph.nodes["compare"]
    assert node.params == {"metric": "eval/reward", "line_width": 4}
    assert not panel.btn_run.isEnabled()  # an edit rechecks Run
    panel._rename_plot(node, box, "Online vs Offline")
    assert node.label == "Online vs Offline"
    panel._rename_plot(node, box, "bad/name")
    assert node.label == "Online vs Offline"


def test_every_connection_has_a_settings_box_in_the_parameters_column(panel):
    panel.load_file(save(panel, "G/W", {**DOCUMENT, "connections": [
        {"id": "experience", "from": "online.dataset", "to": "offline.dataset_path", "runs": "random"},
        DOCUMENT["connections"][1]]}))
    boxes = panel.connection_boxes
    assert [box.doc.name for box in boxes] == ["experience", "online.metrics, offline.metrics ⇒ compare.sources"]
    experience, plot = boxes
    assert experience.property("configBox") and experience.editors["runs"] is not None
    assert not plot.editors  # a plot input has no settings yet; its box is ready for them
    experience.set_param("runs", "best")
    experience.add_param("metric")
    experience.set_param("metric", "eval/reward")
    assert panel.scene.graph.connections[0].settings == {"runs": "best", "metric": "eval/reward"}
    assert not panel.btn_run.isEnabled()  # an edit rechecks Run
    panel.validate_run()
    assert panel.btn_run.isEnabled(), panel.btn_run.toolTip()
    experience.remove_param("metric")
    panel.validate_run()
    assert "runs: best needs a metric" in panel.btn_run.toolTip()


def test_naming_a_connection_sets_its_id_and_saves_with_the_workflow(panel):
    panel.load_file(save(panel, "G/W"))
    box = panel.connection_boxes[0]
    connection = box.connection
    panel._rename_connection(connection, box, "2bad")
    panel._rename_connection(connection, panel.connection_boxes[0], "experience")
    assert connection.id == "experience" and panel.connection_boxes[0].doc.name == "experience"
    panel._rename_connection(panel.scene.graph.connections[1], panel.connection_boxes[1], "experience")
    assert panel.scene.graph.connections[1].id is None
    panel.validate_run()
    panel.run_workflow()
    saved = WorkflowGraph.load_yaml(panel.workflow_dir / "G" / "W.yaml")
    assert saved.connections[0].to_dict() == {"id": "experience", "from": "online.dataset", "to": "offline.dataset_path"}


def test_connection_boxes_follow_the_wires(panel):
    panel.load_file(save(panel, "G/W"))
    assert len(panel.connection_boxes) == 2
    plot_box = panel.connection_boxes[1]
    wire = next(w for w in panel.scene.string_items if str(w.source) == "online.metrics")
    panel.scene.disconnect(wire.connection, wire.source)
    # The plot connection keeps its object (and box) when one of its sources goes.
    assert panel.connection_boxes[1].connection is plot_box.connection
    assert panel.connection_boxes[1].doc.name == "offline.metrics ⇒ compare.sources"
    panel.scene.remove_node_from_scene("online")
    assert [box.doc.name for box in panel.connection_boxes] == ["offline.metrics ⇒ compare.sources"]
