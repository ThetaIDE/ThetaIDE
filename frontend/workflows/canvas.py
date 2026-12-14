"""The workflow diagram: a QGraphicsScene over a WorkflowGraph, and its pan/zoom view.

Each connection source is drawn as one wire. Dragging from an output to a compatible input
connects them (``ports.can_connect``): metrics feed a plot's data sources, and an artifact
feeds a configuration key whose components read its format. Ports come from ``ports_for``,
which the panel supplies; a node whose ports are still pending draws the ports its saved
connections name.
"""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPen, QWheelEvent
from PyQt6.QtWidgets import QGraphicsScene, QGraphicsSceneMouseEvent, QGraphicsView

from frontend.theme import theme_color
from src.app.pipeline.workflow.document import Connection, PlotNode, Source, Target, WorkflowGraph
from src.app.pipeline.workflow.ports import can_connect

from .diagram_items import NodeBoxItem, PortItem, StringItem, TempStringItem


class WorkflowScene(QGraphicsScene):
    graph_changed = pyqtSignal()
    selection_changed_custom = pyqtSignal(object)  # NodeBoxItem | StringItem | None

    GRID_SIZE = 24.0

    def __init__(self, graph: WorkflowGraph | None = None, parent=None, *, ports_for=None):
        super().__init__(parent)
        self.setSceneRect(-2000, -2000, 4000, 4000)
        self.graph = graph or WorkflowGraph()
        self.ports_for = ports_for or (lambda node_id: None)
        self.node_items: dict[str, NodeBoxItem] = {}
        self.string_items: list[StringItem] = []
        self.active_drag_port: PortItem | None = None
        self.temp_wire: TempStringItem | None = None
        self.hovered_target_port: PortItem | None = None
        self.selectionChanged.connect(self._on_scene_selection_changed)
        self.rebuild_from_graph()

    # ── Building ─────────────────────────────────────────────────────────────

    def set_graph(self, graph: WorkflowGraph) -> None:
        self.graph = graph
        self.rebuild_from_graph()
        self.graph_changed.emit()

    def _named_ports(self, node_id):
        inputs = [c.target.key for c in self.graph.connections if c.target.node == node_id]
        outputs = [s.port for c in self.graph.connections for s in c.sources if s.node == node_id]
        return inputs, outputs

    def _make_node_item(self, node) -> NodeBoxItem:
        inputs, outputs = self._named_ports(node.id)
        item = NodeBoxItem(node, self.ports_for(node.id), inputs, outputs)
        item.position_changed.connect(self._on_node_position_changed)
        for port in [*item.input_items.values(), *item.output_items.values()]:
            port.clicked.connect(self.on_port_clicked)
        return item

    def rebuild_from_graph(self) -> None:
        selected = [item.node.id for item in self.selectedItems() if isinstance(item, NodeBoxItem)]
        self.clear()
        self.node_items.clear()
        self.string_items = []
        self.active_drag_port = self.temp_wire = self.hovered_target_port = None
        for node in self.graph.nodes.values():
            item = self._make_node_item(node)
            self.addItem(item)
            self.node_items[node.id] = item
        self.setSceneRect(self.sceneRect().united(self.itemsBoundingRect().adjusted(-100, -100, 100, 100)))
        self._add_wires()
        for node_id in selected:
            if node_id in self.node_items:
                self.node_items[node_id].setSelected(True)

    def _add_wires(self):
        for connection in self.graph.connections:
            target = self.node_items[connection.target.node].input_items.get(connection.target.key)
            for source in connection.sources:
                origin = self.node_items[source.node].output_items.get(source.port)
                if origin is not None and target is not None:
                    wire = StringItem(connection, source, origin, target)
                    self.addItem(wire)
                    self.string_items.append(wire)

    def refresh_node(self, node_id: str) -> None:
        """Redraw one node with its current ports, keeping the view and selection."""
        old = self.node_items.get(node_id)
        if old is None:
            return
        selected = old.isSelected()
        for wire in list(self.string_items):
            self.removeItem(wire)
        self.string_items = []
        self.removeItem(old)
        item = self._make_node_item(self.graph.nodes[node_id])
        self.addItem(item)
        self.node_items[node_id] = item
        self._add_wires()
        item.setSelected(selected)

    # ── Editing ──────────────────────────────────────────────────────────────

    def add_node_to_scene(self, node) -> NodeBoxItem:
        if node.id in self.graph.nodes:
            raise ValueError(f"A node '{node.id}' already exists")
        self.graph.nodes[node.id] = node
        item = self._make_node_item(node)
        self.addItem(item)
        self.node_items[node.id] = item
        self._on_node_position_changed(item)
        return item

    def remove_node_from_scene(self, node_id: str) -> None:
        self.graph.nodes.pop(node_id, None)
        kept = []
        for connection in self.graph.connections:
            if connection.target.node == node_id:
                continue
            sources = tuple(s for s in connection.sources if s.node != node_id)
            if sources:
                connection.sources = sources  # in place: the connection keeps its id and settings
                kept.append(connection)
        self.graph.connections = kept
        self.rebuild_from_graph()
        self.graph_changed.emit()

    def disconnect(self, connection: Connection, source: Source) -> None:
        """Remove one source of a connection, and the connection once it has none."""
        sources = tuple(s for s in connection.sources if s != source)
        if sources:
            connection.sources = sources  # in place: the connection keeps its id and settings
        else:
            self.graph.connections = [c for c in self.graph.connections if c is not connection]
        self.rebuild_from_graph()
        self.graph_changed.emit()

    def connect_ports(self, output: PortItem, input_: PortItem) -> bool:
        """Connect an output to an input. A plot's sources gather several outputs; any other input takes one."""
        if not self._compatible(output, input_):
            return False
        source, target = Source(output.node_id, output.name), Target(input_.node_id, input_.name)
        existing = next((c for c in self.graph.connections if c.target == target), None)
        gathers = isinstance(self.graph.nodes[target.node], PlotNode) and existing is not None
        if gathers:
            if source in existing.sources:
                return False
            candidate = Connection((*existing.sources, source), target, existing.id, dict(existing.settings))
        else:
            candidate = Connection((source,), target)
        connections = [c if c.target != target else candidate for c in self.graph.connections]
        if existing is None:
            connections.append(candidate)
        try:  # the document's own rules (no cycles) decide
            WorkflowGraph.from_dict({**self.graph.to_dict(), "connections": [c.to_dict() for c in connections]})
        except ValueError:
            return False
        if gathers:
            existing.sources = candidate.sources  # in place: a plot's connection keeps its id and box
        else:
            self.graph.connections = connections
        self.rebuild_from_graph()
        self.graph_changed.emit()
        return True

    def _compatible(self, output: PortItem, input_: PortItem) -> bool:
        if output.is_input or not input_.is_input or output.node_id == input_.node_id:
            return False
        return can_connect(output.name, output.formats, isinstance(self.graph.nodes[input_.node_id], PlotNode),
                           input_.formats)

    # ── Interaction ──────────────────────────────────────────────────────────

    def _on_node_position_changed(self, node_item: NodeBoxItem) -> None:
        bounds = node_item.sceneBoundingRect().adjusted(-100, -100, 100, 100)
        if not self.sceneRect().contains(bounds):
            self.setSceneRect(self.sceneRect().united(bounds))
        for wire in self.string_items:
            wire.update_path()
        self.graph_changed.emit()

    def _on_scene_selection_changed(self) -> None:
        selected = [item for item in self.selectedItems() if isinstance(item, (NodeBoxItem, StringItem))]
        self.selection_changed_custom.emit(selected[0] if selected else None)

    def on_port_clicked(self, port_item: PortItem) -> None:
        if self.active_drag_port is None:
            self.active_drag_port = port_item
            port_item.highlighted = True
            port_item.update()
            self.temp_wire = TempStringItem(port_item)
            self.addItem(self.temp_wire)
        else:
            self._finalize_connection(port_item)

    def _pair(self, a: PortItem, b: PortItem):
        return (b, a) if a.is_input else (a, b)

    def _find_compatible_port_at(self, scene_pos: QPointF, snap_distance: float = 30.0) -> PortItem | None:
        start = self.active_drag_port
        best, best_distance = None, snap_distance
        for node_item in self.node_items.values():
            candidates = node_item.output_items if start.is_input else node_item.input_items
            for port in candidates.values():
                if not self._compatible(*self._pair(start, port)):
                    continue
                distance = math.hypot(port.scene_center().x() - scene_pos.x(), port.scene_center().y() - scene_pos.y())
                if distance < best_distance:
                    best, best_distance = port, distance
        return best

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if self.temp_wire and self.active_drag_port:
            target = self._find_compatible_port_at(event.scenePos())
            if target is not self.hovered_target_port:
                for port, on in ((self.hovered_target_port, False), (target, True)):
                    if port is not None:
                        port.highlighted = on
                        port.update()
                self.hovered_target_port = target
            if target is not None:
                self.temp_wire.set_target_pos(target.scene_center(), is_valid=True)
            else:
                self.temp_wire.set_target_pos(event.scenePos(), is_valid=False)
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton and self.temp_wire:
            self._cancel_wire_drag()
            event.accept()
            return
        super().mousePressEvent(event)

    def _finalize_connection(self, port_item: PortItem) -> None:
        start = self.active_drag_port
        self._cancel_wire_drag()
        if start is not None and start.is_input != port_item.is_input:
            self.connect_ports(*self._pair(start, port_item))

    def _cancel_wire_drag(self) -> None:
        for port in (self.active_drag_port, self.hovered_target_port):
            if port is not None:
                port.highlighted = False
                port.update()
        self.active_drag_port = self.hovered_target_port = None
        if self.temp_wire is not None:
            self.removeItem(self.temp_wire)
            self.temp_wire = None

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            for item in self.selectedItems():
                if isinstance(item, NodeBoxItem):
                    self.remove_node_from_scene(item.node.id)
                    break
                if isinstance(item, StringItem):
                    self.disconnect(item.connection, item.source)
                    break
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self.temp_wire:
            self._cancel_wire_drag()
            event.accept()
            return
        super().keyPressEvent(event)

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        painter.fillRect(rect, QColor(theme_color("base")))
        painter.setPen(QPen(QColor(theme_color("raised")), 1.2))
        step = int(self.GRID_SIZE)
        left, top = int(rect.left()) - int(rect.left()) % step, int(rect.top()) - int(rect.top()) % step
        points = [QPointF(x, y) for x in range(left, int(rect.right()), step) for y in range(top, int(rect.bottom()), step)]
        if points:
            painter.drawPoints(points)


class WorkflowCanvasView(QGraphicsView):
    """Pan (middle button or Alt-drag) and zoom (wheel) over the diagram."""

    def __init__(self, scene: WorkflowScene, parent=None):
        super().__init__(scene, parent)
        self.workflow_scene = scene
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
                            | QPainter.RenderHint.TextAntialiasing)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self._panning = False
        self._pan_start = QPointF()

    def wheelEvent(self, event: QWheelEvent) -> None:
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        if 0.3 <= self.transform().m11() * factor <= 2.5:
            self.scale(factor, factor)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.MiddleButton or (
                event.button() == Qt.MouseButton.LeftButton and event.modifiers() & Qt.KeyboardModifier.AltModifier):
            self._panning = True
            self._pan_start = event.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._panning:
            delta = event.pos() - self._pan_start
            self._pan_start = event.pos()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(delta.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(delta.y()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._panning:
            self._panning = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def zoom_fit(self) -> None:
        rect = self.workflow_scene.itemsBoundingRect()
        if not rect.isEmpty():
            self.fitInView(rect.adjusted(-60, -60, 60, 60), Qt.AspectRatioMode.KeepAspectRatio)
