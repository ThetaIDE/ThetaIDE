"""Qt graphics items for the workflow diagram: node boxes, their derived ports, and connection wires.

A node's ports come from its components' declarations (``src.app.pipeline.workflow.ports``); the
items only draw them. Outputs sit on the right edge, inputs on the left.
"""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QGraphicsItem, QGraphicsObject, QGraphicsPathItem, QStyleOptionGraphicsItem, QWidget

from frontend.theme import theme_color
from src.app.pipeline.workflow.document import ExperimentNode, PlotNode, Source
from src.app.pipeline.workflow.ports import METRICS, NodePorts

# Output kinds the diagram colours; any other port uses the text colour.
ERROR = "#fb4934"  # the stylesheet's error red, resolved through the theme
PORT_COLORS = {"dataset": "#06b6d4", "checkpoint": "#a855f7", METRICS: "#10b981"}


def port_color(name: str, formats=()) -> QColor:
    if name in PORT_COLORS:
        return QColor(PORT_COLORS[name])
    if METRICS in formats:
        return QColor(PORT_COLORS[METRICS])
    return QColor(theme_color("text"))


class PortItem(QGraphicsObject):
    """A port anchor: ``name`` is an output port (dataset, checkpoint, metrics) or an input configuration key."""

    clicked = pyqtSignal(object)  # self

    RADIUS = 6.0
    HOVER_RADIUS = 8.5

    def __init__(self, name: str, formats: tuple[str, ...], is_input: bool, parent_box: NodeBoxItem):
        super().__init__(parent_box)
        self.name = name
        self.formats = tuple(formats)
        self.is_input = is_input
        self.parent_box = parent_box
        self.hovered = False
        self.highlighted = False
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        kind = "Input" if is_input else "Output"
        shown = ", ".join(f for f in self.formats if f != METRICS)
        self.setToolTip(f"<b>{name}</b> · {kind}" + (f"<br>{shown}" if shown else ""))

    @property
    def node_id(self) -> str:
        return self.parent_box.node.id

    def color(self) -> QColor:
        return port_color(self.name, self.formats)

    def boundingRect(self) -> QRectF:
        r = self.HOVER_RADIUS + 3.0
        return QRectF(-r, -r, 2 * r, 2 * r)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        r = self.HOVER_RADIUS
        path.addEllipse(-r, -r, 2 * r, 2 * r)
        return path

    def paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget: QWidget | None = None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.HOVER_RADIUS if (self.hovered or self.highlighted) else self.RADIUS
        color = self.color()
        if self.highlighted:
            painter.setPen(QPen(color, 3.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(0, 0), r + 2.5, r + 2.5)
        painter.setPen(QPen(QColor(theme_color("surface")), 1.5))
        painter.setBrush(QBrush(color))
        painter.drawEllipse(QPointF(0, 0), r, r)

    def hoverEnterEvent(self, event) -> None:
        self.hovered = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        self.hovered = False
        self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self)
            event.accept()
        else:
            super().mousePressEvent(event)

    def scene_center(self) -> QPointF:
        return self.mapToScene(QPointF(0, 0))


def _wire_path(p1: QPointF, p2: QPointF) -> QPainterPath:
    path = QPainterPath()
    path.moveTo(p1)
    dx, dy = p2.x() - p1.x(), p2.y() - p1.y()
    if dx > 40:
        offset = max(40.0, dx * 0.5)
        path.cubicTo(QPointF(p1.x() + offset, p1.y()), QPointF(p2.x() - offset, p2.y()), p2)
    else:
        loop = max(70.0, abs(dy) * 0.5 + 40.0)
        bend = 50 if dy >= 0 else -50
        path.cubicTo(QPointF(p1.x() + loop, p1.y() + bend), QPointF(p2.x() - loop, p2.y() + bend), p2)
    return path


class StringItem(QGraphicsPathItem):
    """One drawn wire: one ``source`` of a connection into its target port."""

    def __init__(self, connection, source: Source, src_port_item: PortItem, tgt_port_item: PortItem):
        super().__init__()
        self.connection = connection
        self.source = source
        self.src_port_item = src_port_item
        self.tgt_port_item = tgt_port_item
        self.setZValue(-1)
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable | QGraphicsItem.GraphicsItemFlag.ItemIsFocusable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_path()

    def update_path(self) -> None:
        self.setPath(_wire_path(self.src_port_item.scene_center(), self.tgt_port_item.scene_center()))

    def paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget: QWidget | None = None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.isSelected():
            painter.setPen(QPen(QColor(theme_color("accent")), 6.0))
            painter.drawPath(self.path())
            pen = QPen(QColor(theme_color("text")), 3.0)
        else:
            pen = QPen(self.src_port_item.color(), 2.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(self.path())


class TempStringItem(QGraphicsPathItem):
    """The wire drawn while connecting from a port."""

    def __init__(self, src_port_item: PortItem):
        super().__init__()
        self.src_port_item = src_port_item
        self.target_pos = src_port_item.scene_center()
        self.is_valid = False
        self.setZValue(10)
        self.update_path()

    def set_target_pos(self, pos: QPointF, is_valid: bool = False) -> None:
        self.target_pos, self.is_valid = pos, is_valid
        self.update_path()

    def update_path(self) -> None:
        p1, p2 = self.src_port_item.scene_center(), self.target_pos
        offset = max(30.0, abs(p2.x() - p1.x()) * 0.5) * (-1 if self.src_port_item.is_input else 1)
        path = QPainterPath()
        path.moveTo(p1)
        path.cubicTo(QPointF(p1.x() + offset, p1.y()), QPointF(p2.x() - offset, p2.y()), p2)
        self.setPath(path)

    def paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget: QWidget | None = None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.is_valid:
            pen = QPen(self.src_port_item.color(), 3.0, Qt.PenStyle.DashLine)
        else:
            pen = QPen(QColor(theme_color("muted")), 2.0, Qt.PenStyle.DotLine)
        painter.setPen(pen)
        painter.drawPath(self.path())


class NodeBoxItem(QGraphicsObject):
    """A draggable experiment or plot node with its derived ports."""

    position_changed = pyqtSignal(object)  # self

    WIDTH = 250.0
    HEADER_HEIGHT = 36.0
    PORT_ROW_HEIGHT = 24.0

    def __init__(self, node: ExperimentNode | PlotNode, ports: NodePorts | None = None, extra_inputs=(),
                 extra_outputs=()):
        super().__init__()
        self.node = node
        self.ports = ports
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                      | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.setPos(*node.pos)
        self.input_items: dict[str, PortItem] = {}
        self.output_items: dict[str, PortItem] = {}
        inputs = dict(ports.inputs) if ports else {}
        outputs = dict(ports.outputs) if ports else {}
        # Ports a saved connection names stay drawn while derivation is pending or failed.
        for name in extra_inputs:
            inputs.setdefault(name, ())
        for name in extra_outputs:
            outputs.setdefault(name, ())
        self._build_ports(inputs, outputs)
        if ports is not None and ports.error:
            self.setToolTip(ports.error)

    @property
    def subtitle(self) -> str:
        if isinstance(self.node, ExperimentNode):
            return self.node.experiment
        return f"plot · {self.node.plot}"

    @property
    def title(self) -> str:
        return self.node.label or self.node.id

    def _height(self) -> float:
        rows = max(len(self.input_items), len(self.output_items), 1)
        return self.HEADER_HEIGHT + rows * self.PORT_ROW_HEIGHT + 14.0

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self.WIDTH, self._height())

    def _build_ports(self, inputs, outputs) -> None:
        y = self.HEADER_HEIGHT + 16.0
        for name, formats in inputs.items():
            item = PortItem(name, formats, True, self)
            item.setPos(0, y)
            self.input_items[name] = item
            y += self.PORT_ROW_HEIGHT
        y = self.HEADER_HEIGHT + 16.0
        for name, formats in outputs.items():
            item = PortItem(name, formats, False, self)
            item.setPos(self.WIDTH, y)
            self.output_items[name] = item
            y += self.PORT_ROW_HEIGHT

    def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.node.pos = (self.pos().x(), self.pos().y())
            self.position_changed.emit(self)
        return super().itemChange(change, value)

    def paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget: QWidget | None = None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.boundingRect()
        failed = self.ports is not None and self.ports.error
        border = QColor(theme_color("accent") if self.isSelected() else theme_color(ERROR if failed else "border"))
        painter.setPen(QPen(border, 2.0 if self.isSelected() else 1.2))
        painter.setBrush(QBrush(QColor(theme_color("surface"))))
        painter.drawRoundedRect(rect, 8.0, 8.0)

        header = QPainterPath()
        header.addRoundedRect(QRectF(0, 0, self.WIDTH, self.HEADER_HEIGHT), 8.0, 8.0)
        cut = QPainterPath()
        cut.addRect(0, self.HEADER_HEIGHT - 6, self.WIDTH, 6)
        painter.fillPath(header.united(cut), QBrush(QColor(theme_color("panel"))))
        painter.setPen(QPen(QColor(theme_color("border")), 1.0))
        painter.drawLine(0, int(self.HEADER_HEIGHT), int(self.WIDTH), int(self.HEADER_HEIGHT))

        title_font = QFont()
        title_font.setPointSize(10)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor(theme_color("text")))
        title = painter.fontMetrics().elidedText(self.title, Qt.TextElideMode.ElideRight, int(self.WIDTH - 20))
        painter.drawText(QRectF(10, 4, self.WIDTH - 20, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         title)

        small = QFont()
        small.setPointSize(7)
        painter.setFont(small)
        painter.setPen(QColor(theme_color(ERROR if failed else "muted")))
        text = self.ports.error if failed else (self.subtitle if self.ports is not None else f"{self.subtitle} · …")
        text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(self.WIDTH - 20))
        painter.drawText(QRectF(10, 20, self.WIDTH - 20, 12), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         text)

        port_font = QFont()
        port_font.setPointSize(8)
        painter.setFont(port_font)
        metrics = painter.fontMetrics()
        painter.setPen(QColor(theme_color("muted")))
        for name, item in self.input_items.items():
            rect = QRectF(12, item.pos().y() - 10, self.WIDTH * 0.46 - 12, 20)
            painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             metrics.elidedText(name, Qt.TextElideMode.ElideRight, int(rect.width())))
        for name, item in self.output_items.items():
            rect = QRectF(self.WIDTH * 0.54, item.pos().y() - 10, self.WIDTH * 0.46 - 12, 20)
            painter.drawText(rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             metrics.elidedText(name, Qt.TextElideMode.ElideRight, int(rect.width())))
