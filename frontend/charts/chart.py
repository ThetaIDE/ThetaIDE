"""Dependency-free metric chart shared by the Training monitor and the Results panel.

Drawing a curve costs far more than anything else here, so curves are drawn in groups, each kept as a
transparent picture. Switching one curve off draws its group again and stacks the pictures.
"""
import math
from bisect import bisect_left
from dataclasses import dataclass
from operator import le
from time import perf_counter

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import QWidget

from ..theme import current_theme, paint_font, theme_color
from .strokes import fill_under, stroke

SPREAD, SEEDS = "spread", "seeds"  # of a point that is an average: the deviation, and of how many it is
GROUP = 6  # curves to a picture: fewer means less to draw again, more means fewer pictures to keep
SHADED = 12  # with more curves than this, the shading under each would only muddy the others
MOST_GROUPS = 8  # pictures a chart keeps, however many curves it has
REFIT_BELOW = 0.6  # a held y-axis is fitted again once the curves left on it need less than this much of it


@dataclass(frozen=True)
class Axes:
    """Where values fall on the plot."""

    area: QRectF
    xlo: float
    xhi: float
    lo: float
    hi: float
    step: float

    def x_of(self, steps):
        return self.area.left() + self.area.width() * (steps - self.xlo) / max(1e-12, self.xhi - self.xlo)

    def y_of(self, value):
        return self.area.bottom() - self.area.height() * (value - self.lo) / max(1e-12, self.hi - self.lo)

    def line_of(self, points, metric):
        x_scale = self.area.width() / max(1e-12, self.xhi - self.xlo)
        y_scale = self.area.height() / max(1e-12, self.hi - self.lo)
        left, bottom = self.area.left() - self.xlo * x_scale, self.area.bottom() + self.lo * y_scale
        return [QPointF(left + m["step"] * x_scale, bottom - m[metric] * y_scale) for m in points]


class Allowance:
    """The drawing time all patient charts share in one turn of the event loop, so that input is answered."""

    SECONDS = 0.025
    spent = 0.0  # seconds spent drawing curves, ever
    _until: float | None = None

    @classmethod
    def left(cls) -> bool:
        if cls._until is None:
            cls._until = perf_counter() + cls.SECONDS
            QTimer.singleShot(0, cls._next_turn)
        return perf_counter() < cls._until

    @classmethod
    def _next_turn(cls):
        cls._until = None


class Chart(QWidget):
    """Small dependency-free plot; drawing only, no synthetic data hidden here.

    Axes fit the data with round tick values. `reference` (e.g. an environment's maximum
    reward) caps the y-axis and is drawn as a dashed line once the data approaches it.
    `band` names a per-point spread (e.g. "reward_std") drawn as a shaded ±1 band.
    """
    # x of the data point under the mouse (e.g. for an inspector showing every metric at that step)
    point_hovered = pyqtSignal(float)

    def __init__(self, metric="reward", title="Episode reward", band=None, zero_based=True):
        super().__init__()
        self.metric, self.title, self.band = metric, title, band
        self.zero_based = zero_based  # False fits the y-axis to the data (small changes stay visible)
        self.series = []
        self.xmax = None
        self.reference = None
        self.empty_text = "Launch training to see live metrics"
        self.corner = None
        self.setMinimumHeight(185)
        self.setMinimumWidth(240)
        self.setMouseTracking(True)
        self.hover_point = None
        self.zoom_start = None
        self.zoom_current = None
        self.custom_x_range = None
        self.baseline_series = []
        self.smoothing = 0.0
        self.primary = None  # a series name: hovering snaps only to its points, and it is drawn thicker, on top
        self.on_top = None  # a series name: it is drawn over the others
        self.hover_all = False  # the hover card lists every series' value at the hovered step, not just one
        # Live drawing: hold_y lets the y-axis grow (with headroom) but never shrink, so it does not jump
        # with every new point; show_future shades the part of a fixed x-extent not trained yet; the
        # newest point of each series named in live_series (still training) is marked.
        self.hold_y = False
        self.show_future = False
        self.live_series: set[str] = set()
        self._extent = None  # (lo, hi, step) of the current series, worked out once per set_series
        self._held = None  # (lo, hi) the y-axis has grown to while hold_y is on
        self._held_for = None, frozenset()  # the metric and series names the held range was grown for
        # Every series that may be switched on and off here, in order. It fixes which curves share a picture.
        self.roster: tuple[str, ...] = ()
        # Draw many curves over several turns of the event loop, showing them as they are ready.
        self.patient = False
        self._data_version = 0  # counts changes of the drawn points
        self._refit = False  # curves were switched on or off since the held range was grown
        self._replaced = False  # the last series given have none in common with those before
        self._sources = {}  # series name -> (points as given, how many, for which metric, those that have it, _extremes())
        self._groups = {}  # group -> (what it shows, pixmap)
        self._layer = None  # (what it shows, pixmap) of everything but the hover card and zoom selection

    def set_series(self, series, xmax=None, reference=None):
        """xmax fixes the x-axis extent (e.g. a run's training budget) instead of fitting the data."""
        self.xmax, self.reference = xmax, reference
        before, self._sources = self._sources, {}
        self.series = []
        for name, metrics, color in series:
            known = before.get(name)
            if known is None or known[0] is not metrics or known[1] != len(metrics) or known[2] != (self.metric, self.band):
                # Live runs report different metrics on different rows; skip points missing this chart's metric.
                points = [m for m in metrics if m.get(self.metric) is not None]
                known = (metrics, len(metrics), (self.metric, self.band), points,
                         self._extremes(points) if points else None)
            self._sources[name] = known
            self.series.append((name, known[3], color))
        metric, names = self._held_for
        if metric != self.metric or not names & self._sources.keys():
            self._held = None
        self._refit = names != self._sources.keys()
        self._replaced = not before.keys() & self._sources.keys()
        self._held_for = self.metric, frozenset(self._sources)
        self._extent = None
        self._data_version += 1
        self.update()

    def _spans(self):
        """_extremes() of each series that has points."""
        return [known[4] for known in self._sources.values() if known[4] is not None]

    def _y_extent(self):
        """The y-axis of the drawn points, held while hold_y is on; worked out once per set of series."""
        if self._extent is None:
            spans = self._spans()
            if spans:
                spans += [self._extremes(points) for _, points, _ in self.baseline_series]
            self._extent = (self._hold(*self._rounded(min(span[0] for span in spans), max(span[1] for span in spans)))
                            if spans else (0.0, 1.0, 0.25))
        return self._extent

    def _axes(self):
        area = QRectF(52, 45, self.width() - 74, self.height() - 80)
        xlo, xhi = self.custom_x_range if self.custom_x_range else (0.0, float(self._x_most()))
        return Axes(area, xlo, xhi, *self._y_extent())

    def _x_most(self):
        return self.xmax or max((span[2] for span in self._spans()), default=10000)

    def _hold(self, lo, hi, step):
        if not self.hold_y:
            self._held = None
            return lo, hi, step
        if self._held is not None and self._refit and hi - lo < REFIT_BELOW * (self._held[1] - self._held[0]):
            self._held = None
        if self._held is not None:
            held_lo, held_hi = self._held
            if lo >= held_lo and hi <= held_hi:
                lo, hi = held_lo, held_hi
            else:  # grow past the new point by a share of the span, so the next few points fit as well
                span = max(hi, held_hi) - min(lo, held_lo)
                lo = min(held_lo, lo - 0.15 * span) if lo < held_lo else held_lo
                hi = max(held_hi, hi + 0.15 * span) if hi > held_hi else held_hi
                step = nice_step((hi - lo) / 4)
                lo, hi = math.floor(lo / step) * step, math.ceil(hi / step) * step
        self._held = (lo, hi)
        return lo, hi, nice_step((hi - lo) / 4)

    def set_baseline_series(self, series):
        """Curves of something finished to compare with, drawn dashed behind the others: (name, points, color)."""
        self.baseline_series = [(name, points, color) for name, metrics, color in series
                                if (points := [m for m in metrics if m.get(self.metric) is not None])]
        self._extent = None
        self._data_version += 1
        self.update()

    def set_smoothing(self, factor: float):
        """Exponential moving average smoothing factor (0.0 = raw, up to 0.99)."""
        self.smoothing = max(0.0, min(0.99, factor))
        self.update()

    def _smooth_points(self, points: list[dict], factor: float) -> list[dict]:
        if factor <= 0 or len(points) <= 1:
            return points
        smoothed = []
        last = None
        for p in points:
            val = p.get(self.metric)
            if val is None:
                continue
            if last is None:
                last = val
            else:
                last = last * factor + val * (1.0 - factor)
            smoothed.append({**p, self.metric: last})
        return smoothed

    def set_metric(self, metric, title):
        if metric != self.metric:  # redrawing the same metric keeps the hovered point
            self.hover_point = None
            self._extent = None
        self.metric, self.title = metric, title
        self.update()

    def set_corner_widget(self, widget):
        """Place a small control (e.g. a metric selector) in the chart's top-right corner."""
        widget.setParent(self)
        self.corner = widget
        self.position_corner()

    def position_corner(self):
        if self.corner is not None:
            self.corner.adjustSize()
            self.corner.move(self.width() - self.corner.width() - 12, 6)

    def resizeEvent(self, event):
        self.position_corner()
        super().resizeEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self.zoom_start is not None:
            self.zoom_current = pos
            self.update()
            return

        area = QRectF(52, 45, self.width() - 74, self.height() - 80)
        if not area.contains(pos) or not self.series:
            if self.hover_point is not None:
                self.hover_point = None
                self.update()
            return

        axes = self._axes()
        closest = None
        min_dist = float("inf")
        for name, metrics, color in self._snap_series():
            if not metrics:
                continue
            under = axes.xlo + (pos.x() - area.left()) / area.width() * (axes.xhi - axes.xlo)
            if self._sources[name][4][4]:  # sorted: only the points either side of the mouse can be nearest
                after = bisect_left(metrics, under, key=lambda m: m["step"])
                metrics = metrics[max(0, after - 1):after + 1]
            for m in metrics:
                s = m["step"]
                if s < axes.xlo or s > axes.xhi:
                    continue
                sx, sy = axes.x_of(s), axes.y_of(m[self.metric])
                dist = abs(pos.x() - sx)
                if dist < min_dist and dist < 35:
                    min_dist = dist
                    closest = (sx, sy, s, m[self.metric], name, color)

        if closest != self.hover_point:
            self.hover_point = closest
            self.update()
            if closest is not None:
                self.point_hovered.emit(float(closest[2]))

    def leaveEvent(self, event):
        if self.hover_point is not None or self.zoom_start is not None:
            self.hover_point = None
            self.zoom_start = None
            self.zoom_current = None
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            area = QRectF(52, 45, self.width() - 74, self.height() - 80)
            if area.contains(event.position()):
                self.zoom_start = event.position()
                self.zoom_current = event.position()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.zoom_start is not None:
            end_pos = event.position()
            area = QRectF(52, 45, self.width() - 74, self.height() - 80)
            xmax = self._x_most()
            xlo, xhi = self.custom_x_range if self.custom_x_range else (0.0, float(xmax))

            def step_of(x):
                norm = (x - area.left()) / max(1e-12, area.width())
                return xlo + norm * (xhi - xlo)

            if abs(end_pos.x() - self.zoom_start.x()) > 15:
                s1 = step_of(min(self.zoom_start.x(), end_pos.x()))
                s2 = step_of(max(self.zoom_start.x(), end_pos.x()))
                s1 = max(0.0, s1)
                s2 = min(float(xmax), s2)
                if s2 - s1 > 10:
                    self.custom_x_range = (s1, s2)
            self.zoom_start = None
            self.zoom_current = None
            self.update()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.custom_x_range = None
            self.hover_point = None
            self.update()
        super().mouseDoubleClickEvent(event)

    def _snap_series(self):
        """The series hovering may snap to: only the primary one when it is plotted, else all."""
        primary = [entry for entry in self.series if entry[0] == self.primary]
        return primary or self.series

    def _extremes(self, points):
        """(lowest and highest of what `points` draw, band included; the last x; the highest value; if x is sorted)."""
        values = [m[self.metric] for m in points]
        lo, hi = min(values), max(values)
        if self.band:
            spreads = [(m[self.metric], m.get(self.band)) for m in points if m.get(self.band) is not None]
            hi = max([hi, *(mean + spread for mean, spread in spreads)])
            # Rewards cannot go below zero; other spreads (e.g. a loss averaged over seeds) can.
            floor = 0.0 if self.zero_based else -math.inf
            lo = min([lo, *(max(floor, mean - spread) for mean, spread in spreads)])
        steps = [m["step"] for m in points]
        return lo, hi, max(steps), max(values), all(map(le, steps, steps[1:]))

    def _rounded(self, lo, hi):
        """The y-axis around these values: (lo, hi, step), ending on round ticks."""
        if self.zero_based:
            lo, hi = min(lo, 0.0), max(hi, 0.0)
        if hi == lo:
            lo, hi = lo - 0.5 * (abs(lo) or 1), hi + 0.5 * (abs(hi) or 1)
        pad = (hi - lo) * 0.05
        lo, hi = (lo if self.zero_based and lo == 0 else lo - pad), hi + pad
        step = nice_step((hi - lo) / 4)
        lo, hi = math.floor(lo / step) * step, math.ceil(hi / step) * step
        if self.reference is not None and hi >= self.reference * 0.9:
            hi = self.reference  # close to the ceiling: show the full scale up to the maximum
            step = nice_step((hi - lo) / 4)
        return lo, hi, step

    def _layer_key(self):
        """Everything the plot layer's picture depends on."""
        corner = self.corner.width() if self.corner is not None and self.corner.isVisible() else None
        return (self.size(), self.devicePixelRatioF(), self.font(), tuple(current_theme()["colors"].values()), corner,
                self._data_version, self.metric, self.title, self.xmax, self.reference, self.band, self.zero_based,
                self.custom_x_range, self.smoothing, self.primary, self.on_top, self.hold_y, self.show_future,
                frozenset(self.live_series), self.empty_text)

    def paintEvent(self, event):
        """The plot comes from a picture kept until something in it changes, so hovering only draws the card."""
        key = self._layer_key()
        picture = None
        if self._layer is None or self._layer[0] != key:
            picture, finished = self._draw_plot()
            if finished:
                self._layer = key, picture
            else:
                QTimer.singleShot(0, self.update)
                # What a chart showed of the same curves stays until all of them are drawn again.
                if self._layer is not None and self._layer[0][:2] == key[:2] and not self._replaced:
                    picture = self._layer[1]
        painter = QPainter(self)
        painter.drawPixmap(0, 0, picture or self._layer[1])
        if self.hover_point is not None or self.zoom_start is not None:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._paint_overlay(painter)

    def _picture(self, background):
        ratio = self.devicePixelRatioF()
        picture = QPixmap(math.ceil(self.width() * ratio), math.ceil(self.height() * ratio))
        picture.setDevicePixelRatio(ratio)
        picture.fill(background)
        return picture

    @property
    def _shaded(self):
        return len(self.series) <= SHADED

    def _reading(self, point):
        """A point's value as the hover card writes it: an average with its deviation and how many seeds it is of."""
        text = f"{point[self.metric]:.4g}"
        return f"{text} ± {point[SPREAD]:.2g} ({point[SEEDS]})" if SEEDS in point else text

    def _curve_groups(self):
        """The series in drawing order, split into the groups that are drawn as one picture each."""
        top = self.primary or self.on_top
        curves = [entry for entry in self.series if entry[1] and entry[0] != top]
        order = {name: i for i, name in enumerate(self.roster)}
        size = max(GROUP, math.ceil(max(len(order), len(curves)) / MOST_GROUPS))
        groups = {}
        for i, entry in enumerate(curves):
            groups.setdefault(order.get(entry[0], i) // size, []).append(entry)
        groups = dict(sorted(groups.items()))
        if last := [entry for entry in self.series if entry[1] and entry[0] == top]:
            groups["top"] = last
        return groups

    def _draw_plot(self):
        """(the plot as a picture, whether every curve is in it)."""
        axes = self._axes()
        picture = self._picture(QColor(theme_color("panel")))
        painter = QPainter(picture)
        self._paint_frame(painter, axes)
        groups = self._curve_groups()
        # What a group's picture depends on besides its curves.
        look = (self.size(), self.devicePixelRatioF(), self.font(), tuple(current_theme()["colors"].values()), axes,
                self.metric, self.band, self.smoothing, self.primary, self._shaded)
        finished = True
        kept = {}
        for group, curves in groups.items():
            shows = look, [(name, color, name in self.live_series) for name, _, color in curves], [
                points for _, points, _ in curves]
            before = self._groups.get(group)
            if (before is not None and before[0][:2] == shows[:2]
                    and all(new is old for new, old in zip(shows[2], before[0][2]))):
                kept[group] = before
            elif self.patient and not Allowance.left():
                finished = False
                continue
            else:
                started = perf_counter()
                drawn = self._picture(Qt.GlobalColor.transparent)
                layer = QPainter(drawn)
                layer.setRenderHint(QPainter.RenderHint.Antialiasing)
                layer.setClipRect(axes.area)
                for curve in curves:
                    self._paint_curve(layer, axes, *curve)
                layer.end()
                kept[group] = shows, drawn
                Allowance.spent += perf_counter() - started
            painter.drawPixmap(0, 0, kept[group][1])
        self._groups = kept
        if not self._spans():
            painter.setPen(QColor(theme_color("muted")))
            painter.drawText(axes.area, Qt.AlignmentFlag.AlignCenter, self.empty_text)
        painter.end()
        return picture, finished

    def forget_pictures(self):
        """Let go of the pictures: the chart is out of sight."""
        self._groups, self._layer = {}, None

    def _paint_frame(self, painter, axes):
        """Everything but the curves: title, ticks, the reference, the part still to train and any baseline."""
        area = axes.area
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(paint_font(self, 10))
        painter.setPen(QColor(theme_color("text")))
        # Stop short of the corner control (e.g. a Hide button) so a long title never runs under it.
        corner = self.corner.width() + 8 if self.corner is not None and self.corner.isVisible() else 0
        reserved = 170 if self.reference is not None else 0
        room = self.width() - 32 - corner - reserved
        painter.drawText(16, 24, painter.fontMetrics().elidedText(self.title, Qt.TextElideMode.ElideMiddle, max(40, room)))
        spans = self._spans()
        lo, hi, step, xlo, xhi = axes.lo, axes.hi, axes.step, axes.xlo, axes.xhi
        x_of, y_of = axes.x_of, axes.y_of

        if self.custom_x_range:
            painter.setFont(paint_font(self, 8))
            painter.setPen(QColor(theme_color("comment")))
            painter.drawText(QRectF(16, 28, 220, 16), Qt.AlignmentFlag.AlignLeft, "Zoomed (double-click to reset)")

        painter.setFont(paint_font(self, 8))
        value = lo
        while value <= hi + step * 1e-6:
            y = y_of(value)
            painter.setPen(QColor(theme_color("raised")))
            painter.drawLine(int(area.left()), int(y), int(area.right()), int(y))
            painter.setPen(QColor(theme_color("muted")))
            painter.drawText(QRectF(0, y - 8, 46, 16), Qt.AlignmentFlag.AlignRight, format_tick(value, step))
            value += step
        # Round x ticks (0, 25k, 50k…), not quarters of the extent: a 99,328-step budget would read 24.832k.
        x_step = nice_step((xhi - xlo) / 4)
        tick = math.ceil(xlo / x_step - 1e-9) * x_step
        while tick <= xhi + x_step * 1e-6:
            x = x_of(tick)
            painter.drawText(QRectF(x - 30, area.bottom() + 8, 60, 18), Qt.AlignmentFlag.AlignCenter,
                             format_tick(tick, x_step))
            tick += x_step
        if self.reference is not None and spans:
            if hi >= self.reference:
                painter.setPen(QPen(QColor(theme_color("comment")), 1, Qt.PenStyle.DashLine))
                y = y_of(self.reference)
                painter.drawLine(int(area.left()), int(y), int(area.right()), int(y))
                painter.drawText(QRectF(area.right() - 90, y + 2, 88, 14), Qt.AlignmentFlag.AlignRight,
                                 f"max {self.reference:g}")
            else:
                painter.setPen(QColor(theme_color("muted")))
                painter.drawText(QRectF(area.right() - 160, 12, 160, 16), Qt.AlignmentFlag.AlignRight,
                                 f"max possible {self.reference:g} ↑")

        # A held y-axis leaves headroom: a dashed line marks the highest value so far, below the top
        if self.hold_y and spans:
            peak = max(span[3] for span in spans)
            if peak < hi - step * 0.25:
                painter.setPen(QPen(QColor(theme_color("border")), 1, Qt.PenStyle.DashLine))
                painter.drawLine(int(area.left()), int(y_of(peak)), int(area.right()), int(y_of(peak)))

        painter.save()
        painter.setClipRect(area)

        # The part of a fixed x-extent (the training budget) the run has not reached yet
        if self.show_future and self.xmax and spans:
            reached = x_of(max(span[2] for span in spans))
            if reached < area.right():
                future = QColor(theme_color("text"))
                future.setAlpha(8)
                painter.fillRect(QRectF(reached, area.top(), area.right() - reached, area.height()), future)

        for _, points, color in self.baseline_series:
            stroke(painter, axes.line_of(points, self.metric),
                   QPen(blended(theme_color(color), theme_color("panel"), 0.75), 1.5, Qt.PenStyle.DashLine))

        painter.restore()

    def _paint_curve(self, painter, axes, name, raw_metrics, color):
        """One curve, with its band or shading, and its newest point while it is still growing."""
        area = axes.area
        metrics = self._smooth_points(raw_metrics, self.smoothing) if self.smoothing > 0 else raw_metrics

        banded = self.band and len(raw_metrics) > 1 and all(m.get(self.band) is not None for m in raw_metrics)
        if banded:
            band = QPainterPath()
            first = raw_metrics[0]
            band.moveTo(axes.x_of(first["step"]), axes.y_of(first[self.metric] + first[self.band]))
            for m in raw_metrics[1:]:
                band.lineTo(axes.x_of(m["step"]), axes.y_of(m[self.metric] + m[self.band]))
            for m in reversed(raw_metrics):
                band.lineTo(axes.x_of(m["step"]), axes.y_of(max(axes.lo, m[self.metric] - m[self.band])))
            band.closeSubpath()
            fill = QColor(theme_color(color))
            fill.setAlpha(35 if self.smoothing > 0 else 45)
            painter.fillPath(band, fill)

        # If smoothed, draw faint raw background line
        if self.smoothing > 0 and len(raw_metrics) > 1:
            stroke(painter, axes.line_of(raw_metrics, self.metric),
                   QPen(blended(theme_color(color), theme_color("panel"), 60 / 255), 1))

        if len(metrics) == 1:
            # Single data point (e.g. fast smoke-test runs): draw glowing marker and dashed level line
            m0 = metrics[0]
            mx, my = axes.x_of(m0["step"]), axes.y_of(m0[self.metric])
            pen_color = QColor(theme_color(color))

            # Faint horizontal dashed line across the plot to make the value obvious
            painter.setPen(QPen(pen_color, 1, Qt.PenStyle.DashLine))
            painter.drawLine(int(area.left()), int(my), int(area.right()), int(my))

            # Glowing point marker
            glow_color = QColor(pen_color)
            glow_color.setAlpha(45)
            painter.setBrush(glow_color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QRectF(mx - 8, my - 8, 16, 16))

            painter.setPen(QPen(pen_color, 2))
            painter.setBrush(QColor(theme_color("panel")))
            painter.drawEllipse(QRectF(mx - 5, my - 5, 10, 10))
            painter.setBrush(pen_color)
            painter.drawEllipse(QRectF(mx - 2.5, my - 2.5, 5, 5))
            painter.setBrush(Qt.BrushStyle.NoBrush)

            # Value label next to the marker
            val_text = f"{m0[self.metric]:.1f}" if abs(m0[self.metric]) >= 1 else f"{m0[self.metric]:.3f}"
            painter.setFont(paint_font(self, 8, QFont.Weight.Bold))
            painter.setPen(pen_color)
            painter.drawText(QRectF(mx + 10, my - 10, 140, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{val_text} (step {int(m0['step'])})")
        else:
            line = axes.line_of(metrics, self.metric)
            # Subtle gradient fill underneath the curve (WandB / modern telemetry look)
            if not banded and self._shaded:
                grad = QLinearGradient(0, area.top(), 0, area.bottom())
                top_c = QColor(theme_color(color))
                top_c.setAlpha(20 if self.smoothing > 0 else 28)
                bot_c = QColor(theme_color(color))
                bot_c.setAlpha(2)
                grad.setColorAt(0.0, top_c)
                grad.setColorAt(1.0, bot_c)
                fill_under(painter, line, area.bottom(), grad)

            stroke(painter, line, QPen(QColor(theme_color(color)), 3.5 if name == self.primary else 2))

            if name in self.live_series:  # the newest point, where the curve is growing
                lx, ly = axes.x_of(metrics[-1]["step"]), axes.y_of(metrics[-1][self.metric])
                halo = QColor(theme_color(color))
                halo.setAlpha(60)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(halo)
                painter.drawEllipse(QRectF(lx - 7, ly - 7, 14, 14))
                painter.setBrush(QColor(theme_color(color)))
                painter.drawEllipse(QRectF(lx - 3.5, ly - 3.5, 7, 7))
                painter.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_overlay(self, painter):
        """The zoom selection being dragged, and the hovered point with its card."""
        area = QRectF(52, 45, self.width() - 74, self.height() - 80)
        # Selection rectangle during drag-to-zoom
        if self.zoom_start is not None and self.zoom_current is not None:
            zx1 = min(self.zoom_start.x(), self.zoom_current.x())
            zx2 = max(self.zoom_start.x(), self.zoom_current.x())
            z_rect = QRectF(zx1, area.top(), max(2.0, zx2 - zx1), area.height())
            z_fill = QColor(theme_color("primary"))
            z_fill.setAlpha(35)
            painter.fillRect(z_rect, z_fill)
            painter.setPen(QPen(QColor(theme_color("primary")), 1, Qt.PenStyle.DashLine))
            painter.drawRect(z_rect)

        # Hover point, crosshair guideline, and value tooltip card
        if self.hover_point is not None:
            hx, hy, h_step, h_val, h_name, h_color = self.hover_point
            # Vertical guideline
            painter.setPen(QPen(QColor(theme_color("raised")), 1, Qt.PenStyle.DashLine))
            painter.drawLine(int(hx), int(area.top()), int(hx), int(area.bottom()))

            # Outer glow and inner circle marker
            painter.setPen(QPen(QColor(theme_color(h_color)), 2))
            painter.setBrush(QColor(theme_color("panel")))
            painter.drawEllipse(QRectF(hx - 5, hy - 5, 10, 10))
            painter.setBrush(QColor(theme_color(h_color)))
            painter.drawEllipse(QRectF(hx - 2.5, hy - 2.5, 5, 5))

            # Floating tooltip card: the hovered value, or (hover_all) every series' nearest value
            near = [(name, min(metrics, key=lambda m: abs(m["step"] - h_step)), color)
                    for name, metrics, color in self.series
                    if metrics and (name == h_name or self.hover_all)
                    # Only series that span the hovered step: a run that stopped earlier has no value there,
                    # and its last point would read as if it did.
                    and min(m["step"] for m in metrics) <= h_step <= max(m["step"] for m in metrics)]
            rows = [(name, self._reading(point), color) for name, point, color in near]
            averaged = any(SEEDS in point for _, point, _ in near)
            rows = rows or [(h_name, f"{h_val:.4g}", h_color)]
            values = 112 if averaged else 58  # room for the value column
            card_w = values + 162 if len(rows) > 1 else 190 if averaged else 136
            card_h = 46 if len(rows) == 1 else 26 + 17 * len(rows)
            cx = hx + 12 if hx + 12 + card_w <= area.right() else hx - 12 - card_w
            cy = max(area.top() + 4, min(hy - 23, area.bottom() - card_h - 4))
            card_rect = QRectF(cx, cy, card_w, card_h)

            painter.setBrush(QColor(theme_color("raised")))
            painter.setPen(QPen(QColor(theme_color("border")), 1))
            painter.drawRoundedRect(card_rect, 5, 5)

            painter.setFont(paint_font(self, 8))
            painter.setPen(QColor(theme_color("muted")))
            painter.drawText(QRectF(cx + 8, cy + 5, card_w - 16, 16), Qt.AlignmentFlag.AlignLeft, f"Step: {int(h_step):,}")
            if len(rows) == 1:
                painter.setPen(QColor(theme_color("text")))
                painter.setFont(paint_font(self, 9, QFont.Weight.Bold))
                painter.drawText(QRectF(cx + 8, cy + 22, card_w - 16, 18), Qt.AlignmentFlag.AlignLeft, rows[0][1] if averaged else f"{self.title}: {h_val:.2f}")
            else:
                for i, (name, value, color) in enumerate(rows):
                    y = cy + 22 + 17 * i
                    bold = name == (self.primary or h_name)
                    painter.setFont(paint_font(self, 8, QFont.Weight.Bold if bold else QFont.Weight.Normal))
                    painter.setPen(QColor(theme_color(color)))
                    painter.drawText(QRectF(cx + 8, y, card_w - values - 12, 16), Qt.AlignmentFlag.AlignLeft,
                                     painter.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, int(card_w - values - 16)))
                    painter.setPen(QColor(theme_color("text")))
                    painter.drawText(QRectF(cx + card_w - values - 8, y, values, 16), Qt.AlignmentFlag.AlignRight, value)


def blended(color, background, share):
    """`color` at `share` opacity over `background`, as an opaque color: overlapping strokes do not darken."""
    over, under = QColor(color), QColor(background)
    return QColor(*(round(a * share + b * (1 - share)) for a, b in zip(over.getRgb()[:3], under.getRgb()[:3])))


def nice_step(raw):
    """Round a raw tick interval up to 1, 2, 2.5 or 5 times a power of ten."""
    if raw <= 0:
        return 1.0
    magnitude = 10 ** math.floor(math.log10(raw))
    return next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw * (1 - 1e-9))


def format_tick(value, step):
    """Tick label with just enough decimals for the tick interval (2.5-steps need one more)."""
    if abs(value) < step / 1e6:
        return "0"
    if abs(value) >= 1000 and step >= 100:
        return f"{value / 1000:g}k"
    exponent = math.floor(math.log10(step))
    mantissa = round(step / 10 ** exponent, 6)
    decimals = max(0, -exponent + (1 if mantissa == 2.5 else 0))
    return f"{value:.{decimals}f}"
