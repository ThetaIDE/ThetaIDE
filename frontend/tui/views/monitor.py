"""The window's Training Monitor in the terminal: a strip of runs, headline cards, then one boxed live chart per
metric, in sections (eval, train, losses…) laid out as a grid.

Nothing here repaints unless what it shows changed: the clock redraws one card, only when its text changes, a
new poll redraws only the charts whose curves moved, and no update lays the screen out again unless the grid's
shape changed. Static.update lays the whole screen out by default, which made the Monitor flicker each second.
"""
from __future__ import annotations

import re
from datetime import datetime

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widget import Widget
from textual.widgets import Static

from ..chart import RUN_COLORS, Line, render_chart
from ..client import McpClient
from ..fmt import clock, compact_number, elapsed, finite, format_value, is_pending, status_color, with_spread
from ..runs import seed_progress
from ..series import (
    SeriesSource,
    base_name,
    combine_seeds,
    describe,
    has_seeds,
    metric_names,
    primary_metric,
    sections,
)
from ..widgets import set_text

RECENT = 6
WATCHED = 8
BOX_MIN = 30
BOX_WIDE = 46  # a box's width, roughly, when the Monitor picks how many fit a row
MAX_COLUMNS = 4
LIVE_SECONDS = 5.0
# Shown in the second card when the run logs one, as the window's monitor does.
SECOND = ("losses/total_loss", "train/loss", "losses/loss", "losses/train/loss", "losses/value_loss", "val/loss")


def watched_runs(runs: list[dict]) -> list[dict]:
    """What is training, then the most recent others, at most WATCHED."""
    pending = [r for r in runs if is_pending(r)]
    recent = [r for r in runs if not is_pending(r)][: max(0, RECENT - max(0, len(pending) - 2))]
    return (pending + recent)[:WATCHED]


def grid_layout(groups: list[tuple[str, list[str]]], columns: int) -> tuple:
    """Rows of `columns` boxes, the sections flowing on: a short section shares its row with the next one rather
    than leave the rest of the row empty. Each row is (section, its metrics there, whether the section starts
    there, the section's size) for each section it holds."""
    rows: list[list] = [[]]
    for group, metrics in groups:
        for i, metric in enumerate(metrics):
            if sum(len(segment[1]) for segment in rows[-1]) == columns:
                rows.append([])
            row = rows[-1]
            if row and row[-1][0] == group:  # the section goes on in this row
                row[-1] = (group, (*row[-1][1], metric), row[-1][2], row[-1][3])
            else:
                row.append((group, (metric,), i == 0, len(metrics)))
    rows = [tuple(row) for row in rows if row]
    return tuple(rows)


class MetricBox(Widget, can_focus=True):
    """One boxed chart. Textual repaints it only when its curves, size or focus change."""

    DEFAULT_CSS = """
    MetricBox { border: round ansi_bright_black; border-title-color: ansi_default;
                border-subtitle-color: ansi_bright_black; height: 6; width: 1fr; }
    MetricBox:focus { border: round ansi_cyan; border-title-style: bold; }
    """

    def __init__(self, metric: str):
        super().__init__()
        self.metric = metric
        self.lines: list[Line] = []
        self.band = False
        self.border_title = describe(metric).label
        self.drawn: tuple | None = None

    def show(self, lines: list[Line], main: dict | None, band: bool) -> None:
        info = describe(self.metric)
        title = f"{info.label}  [b]{with_spread(main, info.fmt)}[/b]"
        if main is None:
            subtitle = "not logged"
        else:
            values = [v for v in (main.get("min") or []) + (main.get("max") or []) if finite(v)]
            parts = [f"range {compact_number(min(values))}–{compact_number(max(values))}" if values else ""]
            if main.get("seeds"):
                parts.append(f"{main['seeds']} seeds")
            if main.get("last_step") is not None:
                parts.append(f"step {compact_number(main['last_step'])}")
            subtitle = " · ".join(p for p in parts if p)
        # A poll that brought nothing new (a run between logging steps, or a finished run) repaints nothing.
        drawn = (title, subtitle, band, tuple((tuple(ln.steps), tuple(ln.values), ln.color, tuple(ln.low or ()),
                                               tuple(ln.high or ())) for ln in lines))
        if drawn == self.drawn:
            return
        self.drawn = drawn
        self.lines, self.band = lines, band
        if title != self.border_title:
            self.border_title = title
        if subtitle != self.border_subtitle:
            self.border_subtitle = subtitle
        self.refresh()

    def render(self) -> Text:
        size = self.content_size
        if size.width < 2 or size.height < 1:
            return Text()
        chart = render_chart(self.lines, size.width, size.height, label_width=0, bare=True, band=self.band)
        return Text("\n").join(chart.rows)


class Card(Static):
    DEFAULT_CSS = "Card { border: round ansi_bright_black; height: 5; width: 1fr; padding: 0 1; }"

    def show(self, title: str, value: str, subtitle: str, color: str | None = None) -> None:
        if (title, value, subtitle, color) == getattr(self, "shown", None):
            return
        self.shown = (title, value, subtitle, color)
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(title + "\n", "dim")
        text.append(value + "\n", f"bold {color}" if color else "bold")
        text.append(subtitle, "dim")
        self.update(text, layout=False)  # a card's size never depends on its text


class MonitorView(Vertical):
    BINDINGS = [
        Binding("j,down", "move(1, 0)", "down", show=False),
        Binding("k,up", "move(-1, 0)", "up", show=False),
        Binding("l,right", "move(0, 1)", "right", show=False),
        Binding("h,left", "move(0, -1)", "left", show=False),
        Binding("home", "move_to(0)", "top", show=False),
        Binding("G,end", "move_to(-1)", "bottom", show=False),
        Binding("ctrl+d", "move(3, 0)", "half page down", show=False),
        Binding("ctrl+u", "move(-3, 0)", "half page up", show=False),
        Binding("right_square_bracket", "cycle(1)", "next run"),
        Binding("left_square_bracket", "cycle(-1)", "previous run"),
        Binding("enter", "open", "plot in Runs"),
        Binding("a", "overlay", "overlay all"),
        Binding("e", "split", "split seeds"),
        Binding("b", "bell", "bell"),
        Binding("r", "reload", "reload", show=False),
    ]
    DEFAULT_CSS = """
    MonitorView #strip { height: 1; }
    MonitorView #cards { height: 5; }
    MonitorView #grid { height: 1fr; }
    MonitorView .section { height: 1; color: ansi_bright_black; text-style: bold; }
    MonitorView .metric-row { height: auto; }
    MonitorView .metric-row.headed { margin-top: 1; }
    MonitorView .segment, MonitorView .boxes { height: auto; }
    MonitorView #monitor-footer { height: 1; color: ansi_bright_black; }
    """

    def __init__(self, client: McpClient, **kwargs):
        super().__init__(**kwargs)
        self.client = client
        self.source = SeriesSource(client)
        self.runs: list[dict] = []
        self.watched: list[dict] = []
        self.run_id: str | None = None
        self.overlay = False
        self.split = False
        self.data: list[dict] | None = None  # as fetched
        self.error = ""
        self.fetching = False  # not `loading`: that is Textual's reactive, which covers the whole view with a spinner
        self.boxes: dict[str, MetricBox] = {}
        self.grid_rows: list[list[MetricBox]] = []
        self.layout_key: tuple = ()
        self.focus_at = (0, 0)
        self.last_event: tuple[float, str, str] | None = None

    def compose(self) -> ComposeResult:
        yield Static(id="strip")
        yield Horizontal(id="cards")
        yield VerticalScroll(id="grid", can_focus=False)
        yield Static(id="monitor-footer")

    def on_mount(self) -> None:
        self.set_interval(LIVE_SECONDS, self._tick)
        self.set_interval(1.0, self._clock)

    # ── Inputs ───────────────────────────────────────────────

    def set_runs(self, runs: list[dict], event: tuple[float, str, str] | None = None) -> None:
        before = [r["id"] for r in self.shown]
        self.runs = runs
        self.watched = watched_runs(runs)
        if event:
            self.last_event = event
        self._draw_strip()
        self._draw_cards()
        self._draw_footer()
        if [r["id"] for r in self.shown] != before:
            self.data = None
            self.load()

    @property
    def run(self) -> dict | None:
        return next((r for r in self.watched if r["id"] == self.run_id), self.watched[0] if self.watched else None)

    @property
    def shown(self) -> list[dict]:
        if self.overlay:
            return self.watched
        return [self.run] if self.run else []

    @property
    def visible(self) -> bool:
        return self.is_attached and self.display and self.region.width > 0

    def _tick(self) -> None:
        if any(is_pending(r) for r in self.shown) and (self.visible or self.data is None):
            self.load()

    def _clock(self) -> None:
        if self.run and is_pending(self.run) and self.visible:
            self._draw_cards()

    def on_show(self) -> None:
        self.load()
        self._focus_box()

    def on_resize(self) -> None:
        self._rebuild()

    # ── Data ─────────────────────────────────────────────────

    @property
    def columns(self) -> int:
        width = self.size.width or 100
        return max(1, min(MAX_COLUMNS, width // BOX_WIDE, width // BOX_MIN))

    @work(exclusive=True, group="monitor-series")
    async def load(self) -> None:
        ids = [r["id"] for r in self.shown]
        if not ids:
            self.data = []
            self._rebuild()
            return
        self.fetching = True
        if self.data is None:
            self._draw_footer()  # "Loading metrics…"; a live refresh says nothing
        points = max(20, (self.size.width or 100) // self.columns * 2)
        try:
            data = await self.source.load(ids, points, every=True)
        except Exception as error:  # noqa: BLE001 - shown in the footer; the next tick tries again
            self.error = str(error)
        else:
            if ids == [r["id"] for r in self.shown]:
                self.data, self.error = data, ""
        self.fetching = False
        self._rebuild()
        self._draw_cards()
        self._draw_footer()

    @property
    def combined(self) -> list[dict]:
        if self.data is None:
            return []
        return self.data if self.split else [combine_seeds(r) for r in self.data]

    def _mine(self) -> dict | None:
        run = self.run
        return next((s for s in self.combined if run and s["run_id"] == run["id"]), None)

    def _names(self) -> list[str]:
        if self.overlay:
            return metric_names(self.combined)
        return sorted((self._mine() or {}).get("metrics", {}))

    # ── Drawing ──────────────────────────────────────────────

    def _color_of(self, run_id: str) -> str:
        ids = [r["id"] for r in self.shown]
        return RUN_COLORS[(ids.index(run_id) if run_id in ids else 0) % len(RUN_COLORS)]

    def _draw_strip(self) -> None:
        text = Text(no_wrap=True, overflow="ellipsis")
        current = self.run
        for i, r in enumerate(self.watched):
            is_current = current is not None and r["id"] == current["id"]
            text.append(" " if i else "")
            text.append("●", self._color_of(r["id"]) if self.overlay else status_color(r.get("status")))
            style = "bold reverse" if is_current and not self.overlay else "bold" if is_current else "dim"
            text.append(f" {r.get('label') or r['id'][:10]} ", "" if self.overlay and not is_current else style)
        if not self.watched:
            text.append("No runs yet. Launch one from an agent or the window.", "dim")
        set_text(self.query_one("#strip", Static), text)

    def _draw_cards(self) -> None:
        row = self.query_one("#cards", Horizontal)
        run = self.run
        if run is None:
            if row.display:
                row.display = False
            return
        if not row.display:
            row.display = True
        metrics = (self._mine() or {}).get("metrics", {})
        names = list(metrics)
        rewards = [n for n in names if re.search("reward|return", base_name(n), re.I) and not n.endswith("_std")]
        headline = primary_metric(rewards or names)
        second = next((m for m in SECOND if m in metrics), None) or next(
            (n for n in names if "loss" in n.lower() and n != headline), None)
        step = max([m.get("last_step") or 0 for m in metrics.values()] or [0])
        bad = sum(m.get("nonfinite") or 0 for m in metrics.values())
        if is_pending(run):
            subtitle = f"for {elapsed(run.get('started'))}"
        else:
            started = run.get("started")
            try:
                when = datetime.fromisoformat(str(started)).strftime("%b %d %H:%M") if started else "?"
            except ValueError:
                when = str(started)
            subtitle = f"started {when}" + (f" · {len(run['seeds'])} seeds" if run.get("seeds") else "")
        cards = [
            ("STATUS", " · ".join(p for p in (run.get("status") or "?", seed_progress(run)) if p), subtitle,
             status_color(run.get("status"))),
            ("STEP", compact_number(step) if step else "—",
             " · ".join(p for p in (run.get("method"), run.get("environment")) if p), None),
        ]
        for name in (headline, second):
            if name:
                info = describe(name)
                seeds = metrics[name].get("seeds")
                cards.append((info.label.upper(), with_spread(metrics[name], info.fmt),
                              f"mean of {seeds} seeds" if seeds else info.description or name, None))
        if bad:
            cards.append(("NaN / INF", str(bad), "values that were not finite", "red"))
        # The cards are mounted once; the ones not needed are hidden, so the clock never remounts them.
        existing = list(row.query(Card))
        if len(existing) < len(cards):
            more = [Card() for _ in range(len(cards) - len(existing))]
            row.mount_all(more)
            existing += more
        for i, card in enumerate(existing):
            wanted = i < len(cards)
            if card.display != wanted:
                card.display = wanted
            if wanted:
                card.show(*cards[i])

    def _draw_footer(self) -> None:
        parts = []
        if self.error:
            parts.append(Text(self.error, "red"))
        elif self.data is None and self.fetching:
            parts.append(Text("Loading metrics…"))
        elif self.data is not None and self.shown and not self._names():
            parts.append(Text("No metrics yet: they appear as the run logs them."))
        if self.overlay:
            parts.append(Text("all runs overlaid"))
        if has_seeds(self.data):
            parts.append(Text("each seed" if self.split else "mean of seeds"))
        if not getattr(self.app, "bell_on", True):
            parts.append(Text("bell off"))
        if self.source.coarse:
            parts.append(Text("coarse curves (update the Theta MCP plugin)"))
        if self.last_event:
            when, run_id, status = self.last_event
            parts.append(Text.assemble(f"{clock(when)} {run_id} ", (status, status_color(status))))
        set_text(self.query_one("#monitor-footer", Static), Text("   ").join(parts) if parts else Text())

    def _rebuild(self) -> None:
        """Lay the grid out again when the metrics or the columns change; otherwise only new curves."""
        if not self.is_mounted:
            return
        if self.data is None and self.boxes:
            # Curves for another run or the overlay are on their way: keep the grid as it is rather than blank
            # it and lay it out twice.
            self._draw_footer()
            return
        names = self._names()
        height = self.app.size.height
        chart_rows = 5 if height >= 40 else 4 if height >= 30 else 3
        columns = self.columns
        layout = grid_layout(sections(names), columns)
        key = (layout, columns, chart_rows)
        if key != self.layout_key:
            self.layout_key = key
            grid = self.query_one("#grid", VerticalScroll)
            grid.remove_children()
            self.boxes, self.grid_rows, widgets = {}, [], []
            for segments in layout:
                headed = any(start for _, _, start, _ in segments)
                parts, row_boxes = [], []
                for group, metrics, start, count in segments:
                    boxes = [MetricBox(m) for m in metrics]
                    for box in boxes:
                        box.styles.height = chart_rows + 2
                        self.boxes[box.metric] = box
                    row_boxes += boxes
                    heading = [Static(Text.assemble(group.upper(), (f" {count}", "dim")) if start else Text(""),
                                      classes="section")] if headed else []
                    segment = Vertical(*heading, Horizontal(*boxes, classes="boxes"), classes="segment")
                    segment.styles.width = f"{100 * len(metrics) / columns:.4f}%"
                    parts.append(segment)
                self.grid_rows.append(row_boxes)
                widgets.append(Horizontal(*parts, classes="metric-row headed" if headed else "metric-row"))
            grid.mount_all(widgets)
            self.call_after_refresh(self._focus_box)
        self._fill_boxes()
        self._draw_footer()

    def _fill_boxes(self) -> None:
        data = self.combined
        shown = self.shown
        primary = self.run["id"] if self.run else None
        for metric, box in self.boxes.items():
            others: list[Line] = []
            main_line, main = None, None
            for run in shown:
                m = next((s for s in data if s["run_id"] == run["id"]), {}).get("metrics", {}).get(metric)
                if not m:
                    continue
                line = Line(m["step"], m["mean"], self._color_of(run["id"]) if len(shown) > 1 else "cyan",
                            m.get("min"), m.get("max"))
                if run["id"] == primary:
                    main, main_line = m, line
                else:
                    others.append(line)
            if main_line is None and others:
                main_line = others.pop(0)
                main = next((s["metrics"][metric] for s in data if metric in s.get("metrics", {})), None)
            # The selected run's curve last, so it is drawn on top.
            box.show(others + ([main_line] if main_line else []), main, band=len(shown) == 1)

    # ── Focus ────────────────────────────────────────────────

    def _focus_box(self) -> None:
        if not self.grid_rows or not self.visible:
            return
        row = min(self.focus_at[0], len(self.grid_rows) - 1)
        col = min(self.focus_at[1], len(self.grid_rows[row]) - 1)
        self.focus_at = (row, col)
        box = self.grid_rows[row][col]
        box.focus(scroll_visible=False)
        self.query_one("#grid", VerticalScroll).scroll_to_widget(box, animate=False)

    @property
    def focused_metric(self) -> str | None:
        if not self.grid_rows:
            return None
        row, col = self.focus_at
        try:
            return self.grid_rows[row][col].metric
        except IndexError:
            return None

    def action_move(self, rows: int, cols: int) -> None:
        if not self.grid_rows:
            return
        row, col = self.focus_at
        if cols:
            col += cols
            if col >= len(self.grid_rows[row]) and row + 1 < len(self.grid_rows):
                row, col = row + 1, 0
            elif col < 0 and row > 0:
                row -= 1
                col = len(self.grid_rows[row]) - 1
        row = max(0, min(len(self.grid_rows) - 1, row + rows))
        col = max(0, min(len(self.grid_rows[row]) - 1, col))
        self.focus_at = (row, col)
        self._focus_box()

    def action_move_to(self, row: int) -> None:
        self.focus_at = (row if row >= 0 else len(self.grid_rows) - 1, 0)
        self._focus_box()

    def action_cycle(self, by: int) -> None:
        if not self.watched:
            return
        ids = [r["id"] for r in self.watched]
        current = self.run["id"] if self.run else ids[0]
        self.run_id = ids[(ids.index(current) + by) % len(ids)]
        self._switched()

    def action_overlay(self) -> None:
        self.overlay = not self.overlay
        self._switched()

    def _switched(self) -> None:
        self.data = None
        self._draw_strip()
        self._draw_cards()
        self._rebuild()
        self.load()

    def action_split(self) -> None:
        self.split = not self.split
        self._rebuild()
        self._draw_cards()

    def action_bell(self) -> None:
        self.app.action_toggle_bell()
        self._draw_footer()

    def action_reload(self) -> None:
        self.app.refresh_runs()
        self.load()

    def action_open(self) -> None:
        if self.run:
            self.app.open_run(self.run["id"], self.focused_metric)
