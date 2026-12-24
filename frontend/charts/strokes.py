"""Curve drawing whose cost grows with the number of points, not with its square.

Qt's raster engine strokes a path as one shape, so a noisy curve that crosses the same pixel rows many times
costs far more than its length suggests: 2,000 points took about 50 ms. The same curve drawn as short runs of
points looks the same and takes about a tenth of that.
"""
from __future__ import annotations

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QPainter, QPen, QPolygonF

RUN = 16  # segments per run: shorter runs cost more calls, longer ones more rasterizing


def runs(points: list[QPointF]):
    """Consecutive stretches of `points`, each starting on the last point of the one before."""
    for start in range(0, len(points) - 1, RUN):
        yield points[start:start + RUN + 1]


def stroke(painter: QPainter, points: list[QPointF], pen: QPen):
    """Draw the line through `points`. A dashed pen carries its pattern across runs."""
    pen = QPen(pen)
    dashed = pen.style() != Qt.PenStyle.SolidLine
    if dashed:
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    painter.setPen(pen)
    travelled = 0.0
    for run in runs(points):
        if dashed:
            pen.setDashOffset(travelled / (pen.widthF() or 1.0))
            painter.setPen(pen)
            travelled += sum(((b.x() - a.x()) ** 2 + (b.y() - a.y()) ** 2) ** 0.5 for a, b in zip(run, run[1:]))
        painter.drawPolyline(QPolygonF(run))


def fill_under(painter: QPainter, points: list[QPointF], base: float, brush):
    """Fill between the line and `base`.

    Not antialiased: neighbouring runs then share no pixel, so a translucent fill has no seams. Its top
    edge lies under the line drawn over it.
    """
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(brush)
    for run in runs(points):
        painter.drawPolygon(QPolygonF([QPointF(run[0].x(), base), *run, QPointF(run[-1].x(), base)]))
    painter.restore()
