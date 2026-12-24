"""The Training monitor's live views: status strip, every chart, and system use.

Each view is given runs (RunState, frontend/live_run.py), one per agent of the selected one, and draws them;
none of them reads files or knows where the records came from.
"""

from __future__ import annotations

import re
import time
from datetime import datetime

from PyQt6.QtCore import QEvent, QPoint, QRect, QTimer
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ..charts.chart import SEEDS, SPREAD
from ..live_run import RunState, format_duration
from ..model import reads_static_dataset
from ..results.data import chart_points, thin
from ..results.plot_grid import PlotGrid, chart_title
from ..theme import theme_color
from ..widgets import label
from .selection import PALETTE

SYSTEM_LABELS = {
    "cpu_percent": "CPU  ·  % of one core, training process and its children",
    "rss_mb": "Memory  ·  MB, training process and its children",
    "host_cpu_percent": "Machine CPU  ·  %",
    "host_mem_percent": "Machine memory  ·  %",
    "host_load_1m": "Machine load  ·  1-minute average",
    "threads": "Threads",
    "children": "Child processes",
}
HOVERED_TOGETHER = 12  # hovering averages lists each one's value up to this many, and beyond it only the nearest
SPEED_EASING = 0.7  # share of the previous speed kept at each reading: the status strip's speed is eased


def latest_problem(lives: dict[str, RunState]) -> tuple[str, dict] | None:
    """(agent, event) of the newest warning or error any agent reported, or None."""
    problems = [(agent, live.problem) for agent, live in lives.items() if live.problem is not None]
    if not problems:  # nothing was reported: what their curves say
        return next(((agent, {"level": "warning", "message": live.warning})
                     for agent, live in lives.items() if live.warning), None)
    # The last of several at the same time, as a stable sort would leave it.
    return max(reversed(problems), key=lambda pair: pair[1].get("t") or 0, default=None)


def _system_title(key: str) -> str:
    gpu = re.fullmatch(r"gpu(\d+)_mem_(allocated|reserved)_mb", key)
    if gpu:
        return f"GPU {gpu[1]} memory {gpu[2]}  ·  MB"
    utilization = re.fullmatch(r"gpu(\d+)_utilization_percent", key)
    if utilization:
        return f"GPU {utilization[1]} engine utilization  ·  %"
    return SYSTEM_LABELS.get(key, key)


def busiest(lives: dict[str, RunState]) -> RunState | None:
    """The agent that reported most recently: pipelines train their agents one after another."""
    reporting = [live for live in lives.values() if live.last_update is not None]
    return max(reporting, key=lambda live: live.last_update) if reporting else None


# ── Status strip ─────────────────────────────────────────────────────────────


class StatusStrip(QWidget):
    """Status · (the run's name) · elapsed · speed · time left, for the selected run.

    Speed and time left show while the run trains; "Updated" when it has gone quiet, or for a finished run.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(18)
        self._row = row
        self.badge = label("", "badge")
        row.addWidget(self.badge)
        row.addStretch()
        self.fields: dict[str, object] = {}
        self.captions: dict[str, object] = {}
        for key, caption in (("elapsed", "Elapsed"), ("speed", "Speed"), ("eta", "Time left"), ("updated", "Updated")):
            self.captions[key] = label(caption, "muted")
            row.addWidget(self.captions[key])
            self.fields[key] = label("—")
            row.addWidget(self.fields[key])
        self._speed: float | None = None  # smoothed speed of the run in `_speed_of`
        self._speed_of: RunState | None = None

    def _smoothed_rate(self, latest: RunState | None, live: bool) -> float | None:
        """The run's speed, eased toward each new reading so the number does not jitter every second."""
        rate = latest.rate() if latest is not None and live else None
        if rate and self._speed and latest is self._speed_of:
            rate = SPEED_EASING * self._speed + (1 - SPEED_EASING) * rate
        self._speed, self._speed_of = rate, latest
        return rate

    def add_title(self, *widgets: QWidget):
        """Put `widgets` (the run's name and description) after the badge, before the numbers."""
        for i, widget in enumerate(widgets):
            self._row.insertWidget(1 + i, widget)

    def add_trailing(self, widget: QWidget):
        """Put `widget` (e.g. buttons) at the end of the row."""
        self._row.addWidget(widget)

    def _show_fields(self, *keys: str):
        for key in self.fields:
            self.captions[key].setVisible(key in keys)
            self.fields[key].setVisible(key in keys)

    def show_run(self, status: str, lives: dict[str, RunState], started: float | None, live: bool, now=None):
        now = time.time() if now is None else now
        latest = busiest(lives)
        stalled = live and latest is not None and latest.stalled(now)
        if live and latest is not None and latest.stage in ("testing", "starting", "diagnostics"):
            status = latest.stage
        self.badge.setText(("STALLED" if stalled else status or "—").upper())
        tone = "#fb4934" if stalled or status in ("failed", "error") else theme_color("accent")
        self.badge.setStyleSheet(f"color: {tone};")
        if started is None and latest is not None and latest.start:
            started = (latest.start.get("run") or {}).get("started")
        end = latest.finish.get("t") if latest is not None and latest.finish else None
        self.fields["elapsed"].setText(format_duration((end or now) - started) if started and (live or end) else "—")
        rate = self._smoothed_rate(latest, live and status not in ("testing", "starting", "diagnostics"))
        self.fields["speed"].setText(f"{rate:,.0f} steps/s" if rate else "—")
        eta = None
        if latest is not None and live and rate and latest.budget and latest.progress() is not None:
            eta = max(0.0, (latest.budget - latest.progress()) / rate)
            if eta >= 90:  # over a minute and a half, tens of seconds are noise
                eta = round(eta / 10) * 10
        self.fields["eta"].setText(format_duration(eta))
        if latest is None or latest.last_update is None:
            self.fields["updated"].setText("—")
        elif live:
            ago = now - latest.last_update
            self.fields["updated"].setText(f"{format_duration(ago)} ago" + ("  ⚠ no new data" if stalled else ""))
        else:
            self.fields["updated"].setText(datetime.fromtimestamp(latest.last_update).strftime("%Y-%m-%d %H:%M"))
        if live:
            self._show_fields(*(("updated",) if stalled else ()))
        else:
            self._show_fields("updated")


# ── Charts: every metric each agent logged ───────────────────────────────────


def budget_extent(lives: dict[str, RunState], axis: str) -> float | None:
    """The x-extent to fix the charts to: the largest training budget, while every run is within it.

    Fixing it keeps a live curve from being squeezed sideways each time it grows. Runs read from disk
    have no budget, and epochs-based ones are not measured in transitions: those charts fit the data.
    """
    if axis != "transitions":
        return None
    budgets = [live.budget for live in lives.values() if live.budget]
    if not budgets:
        return None
    reached = max((live.progress() or 0.0 for live in lives.values()), default=0.0)
    return float(max(budgets)) if reached <= max(budgets) else None


def curve_points(points, metric) -> list[dict]:
    """A run's (x, y) points, or an average's (x, mean, spread, seeds), as the chart draws them."""
    if points and len(points[0]) == 4:
        return [{"step": x, metric: mean, SPREAD: spread, SEEDS: seeds} for x, mean, spread, seeds in points]
    return chart_points(points, metric)


class ChartsView(QWidget):
    """One chart per logged metric, grouped by prefix in folding sections, one series per agent (or run).

    `header` (e.g. the Overview's cards) scrolls with the charts, above them. `lead` is (group, widget): a
    chart of the caller's drawn first in that group's section while a single run is shown; metrics in
    `exclude` are then left out, because it draws them. Comparing runs, every metric is charted here.
    `toolbar` sits on the first section's heading row and `group_columns` sets a section's columns.
    """

    def __init__(self, parent=None, header: QWidget | None = None, lead=None, toolbar: QWidget | None = None,
                 group_columns: dict[str, int] | None = None, show_caption: bool = True):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        top = QHBoxLayout()
        self.caption = label("", "muted")
        self.caption.setVisible(show_caption)
        top.addWidget(self.caption, 1)
        self.show_all = QPushButton("Show all plots")
        self.show_all.clicked.connect(self._show_all)
        self.show_all.hide()
        top.addWidget(self.show_all)
        layout.addLayout(top)
        self.grid = PlotGrid()
        self.grid.configure(collapsible=True, header=header, lead=lead, toolbar=toolbar, group_columns=group_columns,
                            compact_hide=True)
        self.grid.hide_requested.connect(self._hide)
        layout.addWidget(self.grid, 1)
        self.hidden: set[str] = set()
        self.exclude: set[str] = set()
        self.axis_name = "step"
        self._lives: dict[str, RunState] = {}  # everything the legend lists
        self._hidden_lives: frozenset[str] = frozenset()  # those switched off in it
        self._on_top: str | None = None
        self._first: str | None = None
        self._behind: dict[str, tuple[RunState, str]] = {}  # name -> (finished run, color), drawn dashed
        self._colors: dict[str, str] | None = None
        self._live = False
        self._comparing = False
        self._axis = "step"
        self._series_colors: dict[str, str] = {}
        self._drawn: dict[tuple[str, str], tuple[list, list]] = {}  # (series, metric) -> (points, as drawn)
        self._scroll_viewport = None
        self._near: dict = {}  # the charts in view when they were last drawn
        self._chart_state = None
        self._viewport_timer = QTimer(self)
        self._viewport_timer.setSingleShot(True)
        self._viewport_timer.timeout.connect(self._update_charts)
        self._redrawing = QTimer(self)  # one chart at a time, so that input is handled in between
        self._redrawing.setInterval(0)
        self._redrawing.timeout.connect(self._redraw_next)
        self._to_redraw: list = []
        self.grid.show_metrics([], "Metrics appear here as the run logs them.")  # the header, before any data

    def use_scroll_viewport(self, scroll):
        self._scroll_viewport = scroll.viewport()
        self._scroll_viewport.installEventFilter(self)
        self.grid.body.installEventFilter(self)
        scroll.verticalScrollBar().valueChanged.connect(self._schedule_viewport)
        scroll.horizontalScrollBar().valueChanged.connect(self._schedule_viewport)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest):
            self._schedule_viewport()
        return super().eventFilter(watched, event)

    def _schedule_viewport(self, *_):
        if not self._viewport_timer.isActive():
            self._viewport_timer.start(0)

    def _hide(self, metric):
        self.hidden.add(metric)
        self._show_again()

    def _show_all(self):
        self.hidden.clear()
        self._show_again()

    def _show_again(self):
        self.show_lives(self._lives, self._colors, self._live, comparing=self._comparing,
                        hidden=self._hidden_lives, on_top=self._on_top, first=self._first)

    def show_lives(self, lives: dict[str, RunState], colors: dict[str, str] | None = None, live: bool = False,
                   *, comparing: bool | None = None, hidden=frozenset(), on_top: str | None = None,
                   first: str | None = None):
        """One series per entry of `lives` (label -> run), in `colors[label]` when given.

        `colors` is given when several runs are compared; `live` draws for a run still training: the
        x-axis fixed to its budget, a y-axis that only grows, and each curve's newest point marked. Entries
        named in `hidden` are switched off; `on_top` is drawn over the others. The metric `first` is charted
        full width above the rest.
        """
        for name, before in self._lives.items():
            if lives.get(name) is not before:
                before.show(self, ())
        self._lives, self._colors, self._live = lives, colors, live
        self._hidden_lives, self._on_top, self._first = frozenset(hidden), on_top, first
        everything, lives = lives, self._visible()
        self._comparing = colors is not None if comparing is None else comparing
        by_updates = any(reads_static_dataset(each.config.get("paradigm")) for each in lives.values())
        # One axis for every curve, so that they line up. A row without it is left out: Lightning repeats
        # each row without its transitions.
        self._axis = "transitions" if not by_updates and any(each.has_transitions for each in lives.values()) else "step"
        metrics = list(dict.fromkeys(metric for each in lives.values() for metric in each.metrics))
        self.axis_name = ("environment steps" if self._axis == "transitions"
                          else "training updates" if by_updates else "logged step")
        self._series_colors = {
            name: (colors or {}).get(name) or PALETTE[i % len(PALETTE)] for i, name in enumerate(everything)
        }
        shown = [m for m in metrics if m not in self.hidden]
        hidden = len(metrics) - len(shown)
        # Comparing runs, the lead chart (the selected run's alone) steps aside and every metric is charted.
        comparing = self._comparing
        self.grid.lead_hidden = comparing
        visible = shown if comparing or self.grid.lead is None else [m for m in shown if m not in self.exclude]
        self.show_all.setVisible(bool(hidden))
        self.show_all.setText(f"Show all plots ({hidden} hidden)")
        if not metrics:
            empty = "Metrics appear here as the run logs them."
        elif not shown:
            empty = "Every plot is hidden."
        else:
            empty = ""  # the rest are drawn by the lead chart
        described = [entry for each in lives.values() for entry in each.descriptions]
        self.grid.descriptions = {
            metric: max(matches, key=lambda entry: len(entry[0]))[1] for metric in visible
            if (matches := [(name, text) for name, text in described
                            if name == metric or name.endswith("/") and metric.startswith(name)])}
        self.grid.show_metrics(visible, empty, hero=first)
        for metric in visible:
            self.grid.card(metric)  # refresh help even when only the run configuration changed
        names = ", ".join(lives) or "no agents yet"
        self.caption.setText(f"{len(metrics)} metrics  ·  x-axis: {self.axis_name}  ·  {names}")
        self._chart_state = (budget_extent(lives, self._axis), live,
                             frozenset(name for name, each in lives.items() if live and not each.is_finished()))
        if self._scroll_viewport is None:
            self._update_charts()
        else:
            self._schedule_viewport()  # Qt may still be assigning geometry to new cards.

    def compare_with(self, runs: dict[str, tuple[RunState, str]]):
        """Draw the curves of these finished runs, name -> (run, color), dashed behind the others."""
        for name, (before, _) in self._behind.items():
            if runs.get(name, (None,))[0] is not before:
                before.show(self, ())
        self._behind = runs

    def _visible(self) -> dict[str, RunState]:
        return {name: each for name, each in self._lives.items() if name not in self._hidden_lives}

    def show_waiting(self, text: str):
        """Nothing is known of the run to show yet: empty charts, laid out as they are."""
        self.release()
        self._lives, self._drawn, self._chart_state = {}, {}, None
        self._redrawing.stop()
        for chart in self.grid.charts().values():
            chart.empty_text = text
            chart._monitor_state = None, ()
            chart.set_baseline_series([])
            chart.set_series([])

    def release(self):
        """The view went out of sight: no curve needs to be sent to it until it is shown again."""
        for each in (*self._lives.values(), *(run for run, _ in self._behind.values())):
            each.show(self, ())

    def _update_charts(self):
        if self._chart_state is None:
            return
        charts = self._charts_in_view()
        for chart in self._near.values():
            if chart not in charts.values():
                chart.forget_pictures()
        self._near = charts
        wanted = {(metric, self._axis) for metric in charts}
        lives = self._visible()
        for name, each in self._lives.items():
            each.show(self, {curve for curve in wanted if curve[0] in each.metrics} if name in lives else ())
        for each, _ in self._behind.values():
            each.show(self, {curve for curve in wanted if curve[0] in each.metrics})
        drawn, self._drawn = self._drawn, {}
        self._to_redraw = []
        for metric, chart in charts.items():
            curves = {name: each.points(metric, self._axis) for name, each in lives.items()
                      if metric in each.metrics}
            if None in curves.values():
                continue  # on its way: the chart keeps what it shows until then
            series = [(name, self._chart_points(drawn, name, metric, points), self._series_colors[name])
                      for name, points in curves.items() if points]
            behind = [(name, self._chart_points(drawn, ("behind", name), metric, points), color)
                      for name, (each, color) in self._behind.items()
                      if metric in each.metrics and (points := each.points(metric, self._axis))]
            title = chart_title(metric)
            state = (self._chart_state, title, self._on_top,
                     *([(name, color) for name, _, color in each] for each in (series, behind)))
            points = [points for _, points, _ in (*series, *behind)]
            before = getattr(chart, "_monitor_state", (None, ()))
            if state == before[0] and all(new is old for new, old in zip(points, before[1])):
                continue
            self._to_redraw.append((metric, chart, title, series, behind, (state, points)))
        if self._scroll_viewport is None:
            while self._to_redraw:
                self._redraw_next()
        else:
            self._redrawing.start()

    def _redraw_next(self):
        if not self._to_redraw:
            self._redrawing.stop()
            return
        metric, chart, title, series, behind, chart._monitor_state = self._to_redraw.pop(0)
        xmax, live, training = self._chart_state
        chart.set_metric(metric, title)
        chart.hold_y = live
        chart.live_series = training
        chart.show_future = live and xmax is not None  # a stopped run will not reach the rest
        chart.roster, chart.on_top = tuple(self._lives), self._on_top
        chart.patient = self._scroll_viewport is not None
        chart.band = SPREAD if any(points and SPREAD in points[0] for _, points, _ in series) else None
        chart.hover_all = chart.band is not None and 1 < len(series) <= HOVERED_TOGETHER
        chart.empty_text = "No data for the runs shown"
        chart.set_baseline_series(behind)
        chart.set_series(series, xmax)

    def _chart_points(self, drawn, name, metric, points):
        """`points` as the chart draws them: the same list as last time if they are the same."""
        before = drawn.get((name, metric))
        if before is None or before[0] is not points:
            before = points, curve_points(points, metric)
        self._drawn[name, metric] = before
        return before[1]

    def _charts_in_view(self):
        """The charts on screen, and those a little beyond it, ready to scroll in."""
        viewport = self._scroll_viewport
        if viewport is None:
            return self.grid.charts()
        if not viewport.isVisible():
            return {}
        near = viewport.rect().adjusted(0, -100, 0, 100)
        return {metric: chart for metric, chart in self.grid.charts().items() if chart.isVisible()
                and near.intersects(QRect(viewport.mapFromGlobal(chart.mapToGlobal(QPoint())), chart.size()))}


# ── System: resource use over time ───────────────────────────────────────────


class SystemView(QWidget):
    """CPU, memory and GPU memory of the training process over time, from its own samples."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        self.caption = label("", "muted")
        self.caption.setWordWrap(True)
        layout.addWidget(self.caption)
        self.grid = PlotGrid()
        self.grid.configure(compact_hide=True)
        layout.addWidget(self.grid, 1)
        self._stamp = None  # what the charts were last drawn from

    def show_lives(self, lives: dict[str, RunState], colors: dict[str, str] | None = None):
        """Resource use per entry of `lives`, each against seconds since its own first sample."""
        stamp = [(agent, live, len(live.system), live.system[-1][0] if live.system else None,
                  (colors or {}).get(agent)) for agent, live in lives.items()]
        if stamp == self._stamp:
            return
        self._stamp = stamp
        samples = [(agent, t, data) for agent, live in lives.items() for t, data in live.system]
        keys: dict[str, None] = {}
        for _, _, data in samples:
            for key in data:
                keys.setdefault(key)
        ordered = [k for k in SYSTEM_LABELS if k in keys] + sorted(k for k in keys if k not in SYSTEM_LABELS)
        names = [f"system/{key}" for key in ordered]
        self.grid.show_metrics(
            names,
            "No resource samples. They come from the training process itself: this run predates the telemetry "
            "stream, or ran with telemetry.system_interval=0.",
        )
        starts = {agent: min(t for t, _ in run.system) for agent, run in lives.items() if run.system}
        longest = max((t - starts[a] for a, t, _ in samples), default=0.0)
        self.caption.setText(
            f"{len(samples)} samples over {format_duration(longest)}  ·  x-axis: seconds since each run's first sample"
            if samples
            else ""
        )
        for key, name in zip(ordered, names):
            chart = self.grid.cards[name].chart
            self.grid.cards[name].hide_button.hide()
            series = []
            for i, agent in enumerate(lives):
                points = [(t - starts[agent], data[key]) for t, data in lives[agent].system if key in data]
                if points:
                    color = (colors or {}).get(agent) or PALETTE[i % len(PALETTE)]
                    series.append((agent, thin(chart_points(points, name), name), color))
            chart.set_metric(name, _system_title(key))
            chart.set_series(series)
