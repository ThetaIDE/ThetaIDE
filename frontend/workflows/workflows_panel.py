"""The Workflows panel: compose experiments and plots as a diagram, save it, and queue it.

Nodes are experiments from the Experiments panel and plot components that build Discussion
figures. Their ports are derived from the components' declarations
(``src.app.pipeline.workflow.ports.node_ports``) off the GUI thread, once per change of what
they depend on. Run saves ``config/workflow/<group>/<name>.yaml`` and emits ``run_requested``
with the workflow id; the window queues it, where the launch check preflights every node.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from PyQt6.QtCore import QEvent, QObject, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QFrame,
    QGroupBox,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from frontend.config_panel.controls import CONTENT_WIDTH, PAGE_MARGINS, PAGE_SPACING
from frontend.sidetabs import svg_icon
from frontend.breadcrumbs import BreadcrumbTitle
from frontend.widgets import SmoothScrollArea, label
from src.app.pipeline.workflow.document import NODE_ID, ExperimentNode, PlotNode, WorkflowGraph
from src.app.pipeline.workflow.executor import run_issues

from .canvas import WorkflowCanvasView, WorkflowScene
from .diagram_items import NodeBoxItem, StringItem
from .connection_params import ConnectionParametersBox
from .params import WorkflowParametersBox, identity_error
from .tree import WorkflowTree, workflow_id

BUTTON_ICON_COLORS = {
    (QIcon.Mode.Normal, QIcon.State.Off): "text",
    (QIcon.Mode.Disabled, QIcon.State.Off): "disabled",
}
# An edit disables Run until this long after the last change, like the experiment validator.
VALIDATION_DELAY_MS = 250


def node_id_for(name: str, taken) -> str:
    """A node id from a name: lowercase letters, digits and '_', unique in the graph."""
    base = re.sub(r"[^a-z0-9_]+", "_", name.lower()).strip("_") or "node"
    base = base if base[0].isalpha() or base[0] == "_" else f"n_{base}"
    candidate, index = base, 2
    while candidate in taken:
        candidate, index = f"{base}_{index}", index + 1
    return candidate


class _PortsWorker(QObject):
    """Derives node ports in background threads; ``derived`` arrives on the GUI thread."""

    derived = pyqtSignal(str, object, object)  # node id, cache key, NodePorts

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self.paths = paths

    def start(self, graph_dict: dict, node_id: str, key) -> None:
        def work():
            from src.app.pipeline.workflow.ports import NodePorts, node_ports
            try:
                result = node_ports(WorkflowGraph.from_dict(graph_dict), node_id, paths=self.paths)
            except Exception as exc:
                result = NodePorts({}, {}, str(exc))
            self.derived.emit(node_id, key, result)
        threading.Thread(target=work, name=f"workflow-ports-{node_id}", daemon=True).start()


class WorkflowsPanel(QWidget):
    """``run_requested`` carries the saved workflow's id (``<group>/<name>``) once Run has saved it.

    ``derive_ports(graph, node_id)`` replaces background derivation (tests pass a synchronous one).
    """

    workflow_changed = pyqtSignal()
    run_requested = pyqtSignal(str)

    def __init__(self, log_fn=None, parent=None, *, paths=None, settings_manager=None, derive_ports=None):
        super().__init__(parent)
        from src.app.workspace import WorkspacePaths
        self.paths = paths or WorkspacePaths.for_process()
        self.log_fn = log_fn or (lambda msg: None)
        self.selected_item = None
        self.source_path: Path | None = None  # the saved file the diagram came from, if any
        self.run_problems: list[str] | None = None  # None while a check is pending
        self.ports: dict[str, object] = {}
        self._port_keys: dict[str, str] = {}
        self._derive = derive_ports
        self._worker = _PortsWorker(self.paths, self)
        self._worker.derived.connect(self._ports_derived)
        self.validation_timer = QTimer(self)
        self.validation_timer.setSingleShot(True)
        self.validation_timer.setInterval(VALIDATION_DELAY_MS)
        self.validation_timer.timeout.connect(self.validate_run)
        self._init_ui(settings_manager)
        self.new_workflow()

    @property
    def workflow_dir(self) -> Path:
        return self.paths.config_location("workflow")

    def _init_ui(self, settings_manager):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(18, 14, 18, 14)
        root_layout.setSpacing(10)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        self.tree = WorkflowTree(self.workflow_dir, settings_manager=settings_manager)
        self.tree.file_selected.connect(self.load_file)
        self.tree.paths_archived.connect(self._workflows_archived)
        self.tree.btn_new.clicked.connect(self.new_workflow)
        self.tree.btn_add_node.clicked.connect(self._add_node_menu)
        self.tree.btn_zoom_fit.clicked.connect(lambda: self.canvas_view.zoom_fit())
        self.tree.btn_run.clicked.connect(self.run_workflow)
        self.btn_run = self.tree.btn_run
        self.splitter.addWidget(self.tree)

        self.scene = WorkflowScene(ports_for=self.ports.get)
        self.scene.graph_changed.connect(self._on_graph_modified)
        self.scene.selection_changed_custom.connect(self._on_selection_changed)
        self.canvas_view = WorkflowCanvasView(self.scene)
        self.params_box = WorkflowParametersBox(self.scene.graph, settings=self.shared_settings)
        self.params_box.edited.connect(self._on_params_edited)
        params_page = QWidget()  # laid out like the Experiment page's boxes
        params_page.setMaximumWidth(CONTENT_WIDTH)
        params_layout = QVBoxLayout(params_page)
        params_layout.setContentsMargins(*PAGE_MARGINS)
        params_layout.setSpacing(PAGE_SPACING)
        self.title = BreadcrumbTitle("Untitled")
        params_layout.addWidget(self.title)
        params_layout.addWidget(self.params_box)
        # One box per connection: what transfers between its nodes.
        self.connection_layout = QVBoxLayout()
        self.connection_layout.setContentsMargins(0, 0, 0, 0)
        self.connection_layout.setSpacing(PAGE_SPACING)
        params_layout.addLayout(self.connection_layout)
        params_layout.addStretch()
        self.connection_boxes: list[ConnectionParametersBox] = []
        self._connection_keys: list = []
        self.params_scroll = SmoothScrollArea()
        self.params_scroll.setWidgetResizable(True)
        self.params_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.params_scroll.setWidget(params_page)

        self.inspector_panel = self._create_inspector_panel()
        parameters = QSplitter(Qt.Orientation.Vertical)
        parameters.addWidget(self.params_scroll)
        parameters.addWidget(self.inspector_panel)
        parameters.setChildrenCollapsible(False)
        parameters.setSizes([360, 280])

        self.splitter.addWidget(parameters)
        self.splitter.addWidget(self.canvas_view)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 1)
        self.splitter.setSizes([220, 480, 540])
        root_layout.addWidget(self.splitter, 1)

    # ── Ports ────────────────────────────────────────────────────────────────

    def _port_key(self, node_id: str) -> str:
        """What a node's ports depend on: the node minus its placement, and the workflow params for experiments."""
        node = self.scene.graph.nodes[node_id]
        data = {k: v for k, v in node.to_dict().items() if k not in ("pos", "label")}
        if isinstance(node, ExperimentNode):
            data["workflow params"] = self.scene.graph.params
        return json.dumps(data, sort_keys=True, default=str)

    def refresh_ports(self) -> None:
        """Derive the ports of every node whose dependencies changed since its last derivation."""
        graph = self.scene.graph
        for node_id in list(graph.nodes):
            key = self._port_key(node_id)
            if self._port_keys.get(node_id) == key:
                continue
            self._port_keys[node_id] = key
            self.ports.pop(node_id, None)
            if self._derive is not None:
                self._ports_derived(node_id, key, self._derive(graph, node_id))
            else:
                self._worker.start(graph.to_dict(), node_id, key)
        for node_id in set(self.ports) - set(graph.nodes):
            del self.ports[node_id]
            self._port_keys.pop(node_id, None)

    def _ports_derived(self, node_id: str, key, ports) -> None:
        if self._port_keys.get(node_id) != key or node_id not in self.scene.graph.nodes:
            return  # superseded by a later edit
        self.ports[node_id] = ports
        self.scene.refresh_node(node_id)
        if isinstance(self.selected_item, NodeBoxItem) and self.selected_item.node.id == node_id:
            self._on_selection_changed(self.scene.node_items[node_id])
        self.schedule_validation()

    def shared_settings(self) -> dict:
        """Settings every experiment node's configuration has, with the first node's value."""
        derived = [self.ports.get(nid) for nid in self.scene.graph.experiment_nodes()]
        derived = [p for p in derived if p is not None and not p.error]
        if not derived:
            return {}
        keys = set(derived[0].settings).intersection(*(p.settings for p in derived[1:]))
        return {key: derived[0].settings[key] for key in sorted(keys)}

    # ── Adding nodes ─────────────────────────────────────────────────────────

    def _add_node_menu(self):
        menu = QMenu(self)
        experiments = menu.addMenu("Experiment")
        groups: dict[str, QMenu] = {}
        for name in self.experiment_names():
            group, _, rest = name.partition("/")
            if rest:
                groups.setdefault(group, experiments.addMenu(group)).addAction(
                    rest, lambda n=name: self.add_experiment_node(n))
            else:
                experiments.addAction(name, lambda n=name: self.add_experiment_node(n))
        experiments.setEnabled(not experiments.isEmpty())
        plots = menu.addMenu("Plot")
        for selector, title in self.plot_components():
            plots.addAction(title, lambda s=selector, t=title: self.add_plot_node(s, t))
        plots.setEnabled(not plots.isEmpty())
        button = self.tree.btn_add_node
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        menu.deleteLater()

    def experiment_names(self) -> list[str]:
        from src.app.services.catalog import list_experiments
        return sorted(entry["name"] for entry in list_experiments(workspace=self.paths.root))

    def plot_components(self) -> list[tuple[str, str]]:
        from src.app.core.plotting.figures import figure_capabilities
        return [(capability.id, capability.metadata.get("label") or capability.id)
                for _package, capability in figure_capabilities(paths=self.paths)]

    def _new_position(self) -> tuple[float, float]:
        center = self.canvas_view.mapToScene(self.canvas_view.viewport().rect().center())
        if self.scene.node_items:
            last = max(self.scene.node_items.values(), key=lambda item: item.sceneBoundingRect().bottom())
            rect = last.sceneBoundingRect()
            x, y = rect.center().x() - NodeBoxItem.MIN_WIDTH / 2, rect.bottom() + 80
        else:
            x, y = center.x() - NodeBoxItem.MIN_WIDTH / 2, center.y() - NodeBoxItem.TITLE_HEIGHT / 2
        return NodeBoxItem.document_position(x, y)

    def add_experiment_node(self, experiment: str):
        node_id = node_id_for(experiment.rsplit("/", 1)[-1], self.scene.graph.nodes)
        node = ExperimentNode(node_id, experiment, pos=self._new_position())
        item = self.scene.add_node_to_scene(node)
        self.canvas_view.ensureVisible(item)
        self.log_fn(f"Added experiment node '{node_id}' ({experiment}).")
        return node

    def add_plot_node(self, plot: str, title: str = ""):
        node_id = node_id_for(title or plot, self.scene.graph.nodes)
        node = PlotNode(node_id, plot, pos=self._new_position())
        item = self.scene.add_node_to_scene(node)
        self.canvas_view.ensureVisible(item)
        self.log_fn(f"Added plot node '{node_id}' ({plot}).")
        return node

    # ── Icons ────────────────────────────────────────────────────────────────

    def changeEvent(self, event):
        # A theme switch sets the application palette, which reaches every widget as a PaletteChange.
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "tree"):
            self.tree.refresh_icons()

    def _icon_button(self, text: str, icon_name: str) -> QPushButton:
        button = QPushButton(text)
        button.setIcon(svg_icon(icon_name, BUTTON_ICON_COLORS, size=16))
        button.setIconSize(QSize(16, 16))
        return button

    # ── Inspector ────────────────────────────────────────────────────────────

    def _create_inspector_panel(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QFrame()
        container.setObjectName("workflowInspector")
        self.inspector_layout = QVBoxLayout(container)
        self.inspector_layout.setContentsMargins(12, 10, 12, 10)
        self.inspector_layout.setSpacing(10)
        self.inspector_title = label("", "eyebrow")
        self.inspector_layout.addWidget(self.inspector_title)
        self.inspector_content = QVBoxLayout()
        self.inspector_content.setSpacing(8)
        self.inspector_layout.addLayout(self.inspector_content)
        self.inspector_layout.addStretch()
        scroll.setWidget(container)
        scroll.hide()  # shown only while a node or wire is selected
        return scroll

    def _clear_layout(self, layout):
        while layout is not None and layout.count():
            item = layout.takeAt(0)
            if item.widget() is not None:
                # hide() first: a parentless widget with a queued show would open as its own window.
                item.widget().hide()
                item.widget().deleteLater()
            elif item.layout() is not None:
                self._clear_layout(item.layout())

    def _on_selection_changed(self, selected_item):
        self.selected_item = selected_item
        self._clear_layout(self.inspector_content)
        if isinstance(selected_item, NodeBoxItem):
            self._show_node_inspector(selected_item.node)
        elif isinstance(selected_item, StringItem):
            self._show_string_inspector(selected_item)
        self.inspector_panel.setVisible(isinstance(selected_item, (NodeBoxItem, StringItem)))

    def _label_editor(self, node):
        self.inspector_content.addWidget(label("Label", "muted"))
        editor = QLineEdit(node.label)
        editor.setPlaceholderText(node.id)

        def changed(text):
            node.label = text.strip()
            item = self.scene.node_items.get(node.id)
            if item is not None:
                item.update()
            self.schedule_validation()
        editor.textChanged.connect(changed)
        self.inspector_content.addWidget(editor)

    def _show_node_inspector(self, node):
        self.inspector_title.setText(f"NODE: {node.id}")
        self._label_editor(node)
        ports = self.ports.get(node.id)
        if isinstance(node, ExperimentNode):
            self.inspector_content.addWidget(label(f"Experiment: <b>{node.experiment}</b>", "text"))
            self.inspector_content.addWidget(label("Overrides", "muted"))
            overrides = QPlainTextEdit("\n".join(node.overrides))
            overrides.setPlaceholderText("key=value (one per line)")
            overrides.setMaximumHeight(80)

            def overrides_changed():
                node.overrides = [line.strip() for line in overrides.toPlainText().splitlines() if line.strip()]
                self.schedule_validation()
            overrides.textChanged.connect(overrides_changed)
            self.inspector_content.addWidget(overrides)
        else:
            self.inspector_content.addWidget(label(f"Plot: <b>{node.plot}</b>", "text"))
            self.inspector_content.addWidget(self._plot_parameters(node))
        box = QGroupBox("Ports")
        layout = QVBoxLayout(box)
        layout.setSpacing(4)
        if ports is None:
            layout.addWidget(label("Deriving from the components…", "muted"))
        elif ports.error:
            layout.addWidget(label(ports.error, "muted"))
        else:
            for caption, mapping in (("Inputs", ports.inputs), ("Outputs", ports.outputs)):
                if mapping:
                    layout.addWidget(label(f"{caption}:", "muted"))
                    for name, formats in mapping.items():
                        shown = ", ".join(f for f in formats if f != "metrics")
                        layout.addWidget(label(f"• <b>{name}</b>" + (f" ({shown})" if shown else "")))
        self.inspector_content.addWidget(box)
        delete = self._icon_button("Delete Node", "trash")
        delete.clicked.connect(lambda: self.scene.remove_node_from_scene(node.id))
        self.inspector_content.addWidget(delete)

    def _plot_parameters(self, node):
        """The plot component's figure parameters, in the Discussion figure box; sources come from wires."""
        from .plot_params import PlotParametersBox
        try:
            box = PlotParametersBox(node, paths=self.paths)
        except Exception as exc:
            return label(str(exc), "muted")
        box.changed.connect(self.schedule_validation)
        box.rename_requested.connect(lambda name: self._rename_plot(node, box, name))
        return box

    def _rename_plot(self, node, box, name):
        from src.app.pipeline.workflow.executor import figure_name
        previous = node.label
        node.label = name.strip()
        try:
            figure_name(node)
        except ValueError as exc:
            node.label = previous
            box.rename_failed(str(exc))
            return
        box.render()
        self.scene.node_items[node.id].update()
        self.schedule_validation()

    def _show_string_inspector(self, wire: StringItem):
        connection, source = wire.connection, wire.source
        self.inspector_title.setText("CONNECTION")
        box = QGroupBox(connection.title)
        layout = QVBoxLayout(box)
        layout.addWidget(label(f"<b>From:</b> {source}"))
        layout.addWidget(label(f"<b>To:</b> {connection.target}"))
        self.inspector_content.addWidget(box)
        self.inspector_content.addWidget(label("Edit this connection in the parameters column.", "muted"))
        if (settings := self.connection_box(connection)) is not None:
            self.params_scroll.ensureWidgetVisible(settings)
        disconnect = self._icon_button("Disconnect", "unlink")
        disconnect.clicked.connect(lambda: self.scene.disconnect(connection, source))
        self.inspector_content.addWidget(disconnect)

    # ── Loading ──────────────────────────────────────────────────────────────

    def _show_graph(self, graph: WorkflowGraph, name: str, group: str):
        self.ports.clear()
        self._port_keys.clear()
        self.params_box.set_graph(graph, name, group)
        self.scene.set_graph(graph)
        self.refresh_ports()
        self.canvas_view.zoom_fit()

    def new_workflow(self):
        self.source_path = None
        self._show_graph(WorkflowGraph(), "Untitled", "Workflows")
        self.tree.select(None)
        self._update_title()

    def _update_title(self):
        tree = self.tree.tree
        self.title.set_tree_path(tree, tree.currentItem(), self.tree.open_breadcrumb_item,
                                 openable=self.tree.breadcrumb_openable, fallback="Untitled")

    def _workflows_archived(self, paths):
        if self.source_path is not None and any(self.source_path.is_relative_to(path) for path in paths):
            self.source_path = None
            self._update_title()

    def load_file(self, path: Path):
        path = Path(path)
        try:
            graph = WorkflowGraph.load_yaml(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Load workflow", str(exc))
            return
        identity = workflow_id(self.workflow_dir, path)
        group, _, name = identity.rpartition("/")
        self.source_path = path
        self._show_graph(graph, name, group)
        self.tree.select(path)
        self._update_title()
        self.log_fn(f"Loaded workflow {identity}.")

    # ── Run ──────────────────────────────────────────────────────────────────

    def schedule_validation(self):
        """Like the experiment validator: an edit disables Run until the debounced check passes."""
        self.run_problems = None
        self.btn_run.setEnabled(False)
        self.btn_run.setToolTip("Checking the workflow…")
        self.validation_timer.start()

    def run_issues(self) -> list[str]:
        graph = self.scene.graph
        issues = run_issues(graph)
        if error := identity_error(self.params_box.name, self.params_box.group):
            issues.append(error)
        try:
            WorkflowGraph.from_dict(graph.to_dict())
        except ValueError as exc:
            issues.extend(line.strip() for line in str(exc).splitlines()[1:])
        for node_id in graph.nodes:
            ports = self.ports.get(node_id)
            if ports is None:
                issues.append(f"Deriving the ports of '{node_id}'…")
            elif ports.error:
                issues.append(f"Node '{node_id}': {ports.error}")
        for node in graph.plot_nodes().values():
            if not graph.inputs(node.id):
                issues.append(f"Connect the experiments plot node '{node.id}' draws.")
        return issues

    def validate_run(self) -> list[str]:
        self.validation_timer.stop()
        self.refresh_ports()  # an edit may change what a node composes to
        self.run_problems = self.run_issues()
        self.btn_run.setEnabled(not self.run_problems)
        if self.run_problems:
            more = len(self.run_problems) - 1
            extra = f"\n(+{more} more issue{'' if more == 1 else 's'})" if more else ""
            self.btn_run.setToolTip(f"Cannot run: {self.run_problems[0]}{extra}")
        else:
            self.btn_run.setToolTip(f"Save and queue {self.params_box.workflow_id}")
        return self.run_problems

    def run_workflow(self):
        """Save the diagram to ``config/workflow/<group>/<name>.yaml``, then ask the window to queue it."""
        if self.validate_run():
            return
        identity = self.params_box.workflow_id
        target = self.workflow_dir / f"{identity}.yaml"
        if target != self.source_path and target.exists():
            answer = QMessageBox.question(
                self, "Run workflow", f"Replace the saved workflow '{identity}' with this diagram?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            self.scene.graph.save_yaml(target)
        except OSError as exc:
            QMessageBox.warning(self, "Run workflow", f"Could not save {target}: {exc}")
            return
        self.source_path = target
        self.tree.populate(select=target)
        self._update_title()
        self.log_fn(f"Saved workflow {identity}: {target}")
        self.run_requested.emit(identity)

    def _on_params_edited(self):
        self.schedule_validation()

    def _on_graph_modified(self):
        self.sync_connection_boxes()
        self.workflow_changed.emit()
        self.schedule_validation()

    # ── Connection boxes ─────────────────────────────────────────────────────

    def connection_box(self, connection) -> ConnectionParametersBox | None:
        return next((box for box in self.connection_boxes if box.connection is connection), None)

    def sync_connection_boxes(self) -> None:
        """One box per connection, in document order; rebuilt only when the connections change."""
        graph = self.scene.graph
        keys = [(id(c), c.title, type(graph.nodes.get(c.target.node))) for c in graph.connections]
        if keys == self._connection_keys:
            return
        self._connection_keys = keys
        for box in self.connection_boxes:
            box.hide()
            box.deleteLater()
        self.connection_boxes = []
        for connection in graph.connections:
            try:
                box = ConnectionParametersBox(graph, connection, paths=self.paths)
            except ValueError as exc:  # settings the document check would also refuse
                self.log_fn(str(exc))
                continue
            box.changed.connect(self._on_connection_edited)
            box.rename_requested.connect(lambda name, c=connection, b=box: self._rename_connection(c, b, name))
            self.connection_layout.addWidget(box)
            self.connection_boxes.append(box)

    def _on_connection_edited(self):
        self.workflow_changed.emit()
        self.schedule_validation()

    def _rename_connection(self, connection, box, name: str) -> None:
        """Name a connection: its id, unique among the workflow's connections."""
        if not NODE_ID.fullmatch(name):
            box.rename_failed("Start with a letter or underscore; use letters, digits, _ or -")
            return
        if any(c.id == name for c in self.scene.graph.connections if c is not connection):
            box.rename_failed(f"Another connection is named '{name}'")
            return
        connection.id = name
        self._connection_keys = []  # titles changed
        self.sync_connection_boxes()
        self._on_connection_edited()
