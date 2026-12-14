"""Qt graphics items for the workflow diagram: node boxes, their derived ports, and connection wires.

A node's ports come from its components' declarations (``src.app.pipeline.workflow.ports``); the
items only draw them. Inputs sit on the top edge and outputs on the bottom.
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


def _wire_path(p1: QPointF, p2: QPointF, scene) -> QPainterPath:
    path = QPainterPath(p1)
    dy = p2.y() - p1.y()
    offset = max(40.0, abs(dy) * 0.5)
    start_control = p1 + QPointF(0, offset)
    end_control = p2 - QPointF(0, offset)
    if dy < 0 and abs(p2.x() - p1.x()) < NodeBoxItem.MIN_WIDTH:
        # Loop beside the nodes when the target is directly upstream.
        side = max(p1.x(), p2.x()) + NodeBoxItem.MIN_WIDTH * 0.65
        middle = QPointF(side, (p1.y() + p2.y()) / 2)
        path.cubicTo(start_control, QPointF(side, start_control.y()), middle)
        path.cubicTo(QPointF(side, end_control.y()), end_control, p2)
    else:
        path.cubicTo(start_control, end_control, p2)
    if dy > 0 and scene is not None:
        # A connection can skip a stage, e.g. two experiments feeding the same plot.
        obstacles = QRectF()
        for item in scene.items(path):
            if isinstance(item, NodeBoxItem):
                rect = item.sceneBoundingRect()
                if p1.y() < rect.top() and rect.bottom() < p2.y():
                    obstacles = obstacles.united(rect)
        if not obstacles.isEmpty():
            sides = (obstacles.left() - 24, obstacles.right() + 24)
            side = min(sides, key=lambda x: abs(p1.x() - x) + abs(p2.x() - x))
            upper = (p1.y() + obstacles.top()) / 2
            lower = (obstacles.bottom() + p2.y()) / 2
            path = QPainterPath(p1)
            path.cubicTo(QPointF(p1.x(), upper), QPointF(side, upper), QPointF(side, obstacles.top()))
            path.lineTo(side, obstacles.bottom())
            path.cubicTo(QPointF(side, lower), QPointF(p2.x(), lower), p2)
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
        start, end = self.src_port_item.scene_center(), self.tgt_port_item.scene_center()
        self.setPath(_wire_path(start, end, self.src_port_item.scene()))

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
        if self.src_port_item.is_input:
            p1, p2 = p2, p1
        self.setPath(_wire_path(p1, p2, self.src_port_item.scene()))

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

    MIN_WIDTH = 224.0
    PORT_SLOT_WIDTH = 76.0
    PORT_BAND_HEIGHT = 26.0
    TITLE_HEIGHT = 46.0

    # Saved diagrams use the original horizontal canvas axes. Map their spacing
    # to the wider, shorter footprint of a node in the vertical view.
    DEPTH_SCALE = 0.625
    LANE_SCALE = 1.6

    @classmethod
    def document_position(cls, x: float, y: float) -> tuple[float, float]:
        return (y / cls.DEPTH_SCALE, x / cls.LANE_SCALE)

    def __init__(self, node: ExperimentNode | PlotNode, ports: NodePorts | None = None, extra_inputs=(),
                 extra_outputs=()):
        super().__init__()
        self.node = node
        self.ports = ports
        self.setAcceptHoverEvents(True)
        self.input_items: dict[str, PortItem] = {}
        self.output_items: dict[str, PortItem] = {}
        inputs = dict(ports.inputs) if ports else {}
        outputs = dict(ports.outputs) if ports else {}
        # Ports a saved connection names stay drawn while derivation is pending or failed.
        for name in extra_inputs:
            inputs.setdefault(name, ())
        for name in extra_outputs:
            outputs.setdefault(name, ())
        self.width = max(self.MIN_WIDTH, self.PORT_SLOT_WIDTH * max(len(inputs), len(outputs)))
        self.title_y = self.PORT_BAND_HEIGHT if inputs else 0.0
        self.height = self.title_y + self.TITLE_HEIGHT + (self.PORT_BAND_HEIGHT if outputs else 0.0)
        self.setPos(node.pos[1] * self.LANE_SCALE, node.pos[0] * self.DEPTH_SCALE)
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                      | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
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

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self.width, self.height)

    def _build_ports(self, inputs, outputs) -> None:
        for is_input, ports, items in ((True, inputs, self.input_items), (False, outputs, self.output_items)):
            for index, (name, formats) in enumerate(ports.items()):
                item = PortItem(name, formats, is_input, self)
                item.setPos(self.width * (index + 0.5) / len(ports), 0 if is_input else self.height)
                items[name] = item

    def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.node.pos = self.document_position(self.x(), self.y())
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

        title_font = QFont()
        title_font.setPointSize(10)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor(theme_color("text")))
        title_rect = QRectF(10, self.title_y + 3, self.width - 20, 22)
        align = Qt.AlignmentFlag.AlignCenter
        elide = Qt.TextElideMode.ElideRight
        painter.drawText(title_rect, align, painter.fontMetrics().elidedText(self.title, elide, int(title_rect.width())))

        small = QFont()
        small.setPointSize(8)
        painter.setFont(small)
        painter.setPen(QColor(theme_color(ERROR if failed else "muted")))
        text = self.ports.error if failed else (self.subtitle if self.ports is not None else f"{self.subtitle} · …")
        subtitle_rect = QRectF(10, self.title_y + 24, self.width - 20, 17)
        metrics = painter.fontMetrics()
        painter.drawText(subtitle_rect, align, metrics.elidedText(text, elide, int(subtitle_rect.width())))

        painter.setPen(QColor(theme_color("muted")))
        for items, top in ((self.input_items, 6), (self.output_items, self.height - self.PORT_BAND_HEIGHT)):
            for name, item in items.items():
                slot_width = self.width / len(items)
                rect = QRectF(item.x() - slot_width / 2 + 4, top, slot_width - 8, self.PORT_BAND_HEIGHT - 6)
                painter.drawText(rect, align, metrics.elidedText(name, elide, int(rect.width())))
