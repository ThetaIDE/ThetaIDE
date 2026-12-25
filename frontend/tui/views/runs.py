"""The workspace's runs, with the selected one's metrics, curves, output or config below."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from rich.table import Table
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widget import Widget
from textual.widgets import DataTable, Input, OptionList, Static
from textual.widgets.option_list import Option

from ..chart import RUN_COLORS, Line, chart_text, render_chart, smooth
from ..client import McpClient, McpError
from ..fmt import (
    compact_number,
    elapsed,
    finite,
    fit,
    format_value,
    is_pending,
    open_file,
    pretty_result,
    save_images,
    short_time,
    sparkline,
    status_color,
    with_spread,
)
from ..runs import matches, seed_progress, seed_text
from ..series import (
    SeriesSource,
    combine_seeds,
    describe,
    metric_names,
    metric_rows,
    names_of,
    primary_metric,
    sections,
    seed_name,
)
from ..widgets import LegibleHighlight
from .keys import DetailScroll, StepsBack

MAX_PLOTTED = 8
METRIC_POINTS = 48  # points per curve behind the metrics table: its trend and its min and max
PANES = (("metrics", "m"), ("plot", "p"), ("output", "o"), ("config", "i"), ("figures", "f"))
PROBLEM = re.compile(r"error|exception|traceback|failed|nan\b", re.I)


def read_logs(data: object) -> dict:
    """get_run_logs' reply, even when the server cut it short (tool results are capped at 12 000 characters, so
    long lines can break the JSON): the "tail" text is recovered from the broken reply."""
    if isinstance(data, dict):
        return data
    if not isinstance(data, str):
        return {}
    at = data.find('"tail": "')
    if at < 0:
        return {"tail": data}
    body = re.sub(r"\s*… \[truncated[^\]]*\]\s*$", "", data[at + 9:])
    body = re.sub(r'"\s*}\s*$', "", body)

    def unescape(match: re.Match) -> str:
        c = match.group(1)
        if len(c) == 5:
            return chr(int(c[1:], 16))
        return {"n": "\n", "t": "\t", "r": ""}.get(c, c)

    lines = re.search(r'"lines": (\d+)', data)
    return {"tail": re.sub(r"\\(u[0-9a-fA-F]{4}|.)", unescape, body), "lines": int(lines.group(1)) if lines else None,
            "cut": True}


TABLE_KEYS = [
    Binding("j", "cursor_down", "down", show=False),
    Binding("k", "cursor_up", "up", show=False),
    Binding("G", "scroll_bottom", "bottom", show=False),
    Binding("ctrl+d,ctrl+f", "page_down", "page down", show=False),
    Binding("ctrl+u,ctrl+b", "page_up", "page up", show=False),
]


class FigureList(StepsBack, LegibleHighlight):
    """The run's images: Enter opens one in the image viewer."""

    back_to = "#runs-table"
    BINDINGS = [
        Binding("j", "cursor_down", show=False),
        Binding("k", "cursor_up", show=False),
        Binding("G", "last", show=False),
        Binding("enter", "select", "open image"),
        *StepsBack.BACK_KEYS,
    ]


def run_cell(run: dict) -> Text:
    """The run's id, and its label when it has one: the id is what commands and agents take."""
    text = Text(run["id"], "bold" if is_pending(run) else "")
    if run.get("label"):
        text.append(f"  {run['label']}", "cyan")
    return text


def status_cell(run: dict) -> Text:
    """The status, the seed it is on, and for a queued or running run how long since it started."""
    status = run.get("status") or ""
    progress = seed_progress(run)
    text = Text(status + (f" {progress}" if progress else ""), status_color(status))
    if is_pending(run) and run.get("started"):
        text.append(f" · {elapsed(run.get('started'))}", "dim")
    return text


class MetricsTable(StepsBack, DataTable):
    """The run's metrics, by section: Enter plots the one under the cursor, e lists each seed."""

    back_to = "#runs-table"
    BINDINGS = [*TABLE_KEYS, Binding("enter", "select_cursor", "plot it"), Binding("e", "seeds", "each seed"),
                *StepsBack.BACK_KEYS]

    def action_seeds(self) -> None:
        next(a for a in self.ancestors if isinstance(a, RunsView)).action_seeds()


class RunsTable(DataTable):
    BINDINGS = [*TABLE_KEYS, Binding("enter,l", "select_cursor", "step in")]


class MetricPicker(StepsBack, LegibleHighlight):
    """Beside the plot: the run's metrics by section, the plotted one highlighted. Focused (h from the plot), j k
    plot each metric in turn; l or Enter steps back into the plot."""

    back_to = "#runs-table"
    BINDINGS = [
        Binding("j", "cursor_down", show=False),
        Binding("k", "cursor_up", show=False),
        Binding("G", "last", show=False),
        Binding("enter,l,right", "to_plot", "plot"),
        *StepsBack.BACK_KEYS,
    ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.names: tuple[str, ...] = ()

    @property
    def view(self) -> RunsView:
        return next(a for a in self.ancestors if isinstance(a, RunsView))

    def show(self, groups: list[tuple[str, list[str]]], current: str | None) -> None:
        names = tuple(name for _, metrics in groups for name in metrics)
        if names != self.names:
            self.names = names
            options: list[Option] = []
            for group, metrics in groups:
                options.append(Option(Text(group, "dim bold"), disabled=True))
                options += [Option(Text(fit(describe(name).label, 26).rstrip()), id=name) for name in metrics]
            self.clear_options()
            self.add_options(options)
        if current in names:
            index = self.get_option_index(current)
            if self.highlighted != index:
                self.highlighted = index

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        event.stop()
        if self.has_focus and event.option.id:  # moved by the keys, not following the plot
            self.view.show_metric(event.option.id)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.action_to_plot()

    def action_to_plot(self) -> None:
        self.view.query_one(Plot).focus()


class Plot(StepsBack, Widget, can_focus=True):
    """A braille chart with axes, drawn at whatever size the widget has. Focused, it chooses what it shows."""

    back_to = "#runs-table"
    BINDINGS = [
        Binding("j,down", "metric(1)", "next metric"),
        Binding("k,up", "metric(-1)", "previous metric"),
        Binding("b", "band", "band"),
        Binding("e", "seeds", "seeds"),
        Binding("h,left", "to_list", "metrics", show=False),
        Binding("escape", "leave", "back"),
    ]
    DEFAULT_CSS = "Plot { border-left: blank; } Plot:focus { border-left: outer $accent; }"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.lines: list[Line] = []
        self.log_y = False
        self.band = False

    @property
    def view(self) -> RunsView:
        return next(a for a in self.ancestors if isinstance(a, RunsView))

    def action_metric(self, by: int) -> None:
        self.view.action_metric(by)

    def action_band(self) -> None:
        self.view.action_band()

    def action_seeds(self) -> None:
        self.view.action_seeds()

    def action_to_list(self) -> None:
        self.view.query_one(MetricPicker).focus()

    def show(self, lines: list[Line], log_y: bool, band: bool) -> None:
        self.lines, self.log_y, self.band = lines, log_y, band
        self.refresh()

    def render(self) -> Text:
        size = self.content_size
        if size.width < 12 or size.height < 4:
            return Text()
        return chart_text(render_chart(self.lines, size.width, size.height, log_y=self.log_y, band=self.band))


class RunsView(Vertical):
    BINDINGS = [
        Binding("slash", "filter", "filter"),
        Binding("escape", "clear_filter", "clear filter", show=False),
        Binding("space,v", "mark", "mark"),
        Binding("V", "mark_all", "mark all shown", show=False),
        Binding("r", "refresh", "reload", show=False),
        Binding("u", "unmark", "unmark all", show=False),
        Binding("R", "pending_only", "training only", show=False),
        Binding("m", "pane('metrics')", "metrics", show=False),
        Binding("p", "pane('plot')", "plot", show=False),
        Binding("o", "pane('output')", "output", show=False),
        Binding("i", "pane('config')", "config", show=False),
        Binding("f", "pane('figures')", "figures", show=False),
        Binding("P", "render_plot", "PNG plot"),
        Binding("O", "open_png", "open PNG", show=False),
        Binding("right_square_bracket", "metric(1)", "next metric", show=False),
        Binding("left_square_bracket", "metric(-1)", "previous metric", show=False),
        Binding("L", "log_y", "log axis", show=False),
        Binding("s", "smooth", "smoothing", show=False),
        Binding("c", "compare", "compare"),
        Binding("S", "stop", "stop run"),
        Binding("n", "launch", "launch"),
        Binding("w", "wait", "wait for runs", show=False),
        Binding("z", "tall", "tall list", show=False),
    ]
    DEFAULT_CSS = """
    RunsView #runs-filter { display: none; height: 1; border: none; padding: 0 1; }
    RunsView #runs-filter.open { display: block; }
    RunsView RunsTable { height: auto; max-height: 40%; }
    RunsView.tall RunsTable { max-height: 70%; }
    RunsView #runs-panes { height: 1; background: $boost; }
    RunsView #runs-detail-box { height: 1fr; }
    RunsView #runs-message { height: auto; color: $text-muted; }
    RunsView #runs-plot-box, RunsView #runs-metrics, RunsView #runs-figures, RunsView #runs-detail {
        height: 1fr; display: none; }
    RunsView #runs-plot-metrics { width: 28; height: 1fr; border: none; padding: 0; }
    /* the plotted metric stays marked while the plot has the keys */
    RunsView #runs-plot-metrics > .option-list--option-highlighted { color: $accent; text-style: bold;
        background: $boost; }
    RunsView #runs-plot-metrics:focus > .option-list--option-highlighted { color: $block-cursor-foreground;
        background: $block-cursor-background; }
    RunsView #runs-plot { width: 1fr; height: 1fr; }
    RunsView #runs-metrics, RunsView #runs-figures { border: none; }
    RunsView #runs-text { height: auto; }
    """

    def __init__(self, client: McpClient, **kwargs):
        super().__init__(**kwargs)
        self.client = client
        self.source = SeriesSource(client)
        self.runs: list[dict] = []
        self.visible_runs: list[dict] = []
        self.filter_text = ""
        self.pending_only = False
        self.marked: set[str] = set()
        self.pane = "metrics"
        self.metric: str | None = None
        self.metric_names: list[str] = []
        self.row_metric: dict[str, str] = {}  # the metrics table's row -> the metric it plots
        self.log_y = False
        self.smoothing = 0.0
        self.band = True  # b: the min/max band around a single curve
        self.split_seeds = False  # e: a multi-seed run as one line per seed
        self.compare_text: str | None = None
        self.loaded_for: tuple | None = None
        self.loaded_at = 0.0

    def compose(self) -> ComposeResult:
        yield Input(placeholder="filter runs (Esc clears)", id="runs-filter")
        table = RunsTable(id="runs-table", cursor_type="row", zebra_stripes=False)
        table.add_column(" ", key="mark", width=1)
        table.add_column("run", key="id")
        table.add_column("status", key="status")
        table.add_column("experiment", key="experiment")
        table.add_column("method", key="method")
        table.add_column("environment", key="environment")
        table.add_column("seed", key="seed")
        table.add_column("started", key="started")
        yield table
        yield Static(id="runs-panes")
        with Vertical(id="runs-detail-box"):
            yield Static(id="runs-message")
            with Horizontal(id="runs-plot-box"):
                yield MetricPicker(id="runs-plot-metrics")
                yield Plot(id="runs-plot")
            metrics = MetricsTable(id="runs-metrics", cursor_type="row")
            for name in ("section", "metric", "last", "min", "max", "points", "trend"):
                metrics.add_column("" if name == "section" else name, key=name)
            yield metrics
            yield FigureList(id="runs-figures")
            with DetailScroll(id="runs-detail", back_to="#runs-table"):
                yield Static(id="runs-text")

    def on_mount(self) -> None:
        self.set_interval(3.0, self._live)
        self._draw_panes()

    @property
    def table(self) -> RunsTable:
        return self.query_one(RunsTable)

    # ── The list ─────────────────────────────────────────────

    def set_runs(self, runs: list[dict]) -> None:
        self.runs = runs
        self._fill_table()

    def _fill_table(self) -> None:
        table = self.table
        current = self.current_id
        self.visible_runs = [r for r in self.runs if matches(r, self.filter_text)
                             and (not self.pending_only or is_pending(r))]
        table.clear()
        for run in self.visible_runs:
            status = run.get("status") or ""
            progress = seed_progress(run)
            table.add_row(
                Text("●", "magenta") if run["id"] in self.marked else "",
                run_cell(run),
                status_cell(run),
                run.get("experiment") or "",
                run.get("method") or "",
                run.get("environment") or "",
                seed_text(run),
                short_time(run.get("started")),
                key=run["id"],
            )
        if current and any(r["id"] == current for r in self.visible_runs):
            table.move_cursor(row=table.get_row_index(current), animate=False, scroll=True)
        self._load_detail()

    @property
    def current_id(self) -> str | None:
        table = self.table
        if not self.visible_runs or table.row_count == 0:
            return None
        row = min(max(table.cursor_row, 0), table.row_count - 1)
        return self.visible_runs[row]["id"] if row < len(self.visible_runs) else None

    @property
    def current(self) -> dict | None:
        rid = self.current_id
        return next((r for r in self.runs if r["id"] == rid), None)

    def focus_run(self, run_id: str, pane: str | None = None, metric: str | None = None) -> None:
        """Another tab asked to show a run (Monitor: Enter)."""
        self.filter_text = ""
        self.pending_only = False
        self.query_one("#runs-filter", Input).value = ""
        self._fill_table()
        if any(r["id"] == run_id for r in self.visible_runs):
            self.table.move_cursor(row=self.table.get_row_index(run_id), animate=False)
        if metric:
            self.metric = metric
        if pane:
            self.action_pane(pane)
        self.table.focus()

    @on(DataTable.RowHighlighted, "#runs-table")
    def _highlighted(self) -> None:
        self.compare_text = None if self.pane != "output" or not self.marked else self.compare_text
        self._load_detail()

    # ── Keys ─────────────────────────────────────────────────

    def action_filter(self) -> None:
        box = self.query_one("#runs-filter", Input)
        box.add_class("open")
        box.focus()

    @on(Input.Changed, "#runs-filter")
    def _filter_changed(self, event: Input.Changed) -> None:
        self.filter_text = event.value
        self._fill_table()

    @on(Input.Submitted, "#runs-filter")
    def _filter_done(self) -> None:
        self.table.focus()

    def action_clear_filter(self) -> None:
        box = self.query_one("#runs-filter", Input)
        box.value = ""
        box.remove_class("open")
        self.filter_text = ""
        self._fill_table()
        self.table.focus()

    def action_mark(self) -> None:
        rid = self.current_id
        if rid:
            self.marked.symmetric_difference_update({rid})
            self.table.update_cell(rid, "mark", Text("●", "magenta") if rid in self.marked else "")
            self.table.action_cursor_down()
            self._load_detail(force=True)

    def action_mark_all(self) -> None:
        self.marked = {r["id"] for r in self.visible_runs}
        self._fill_table()
        self._draw_panes()

    def action_refresh(self) -> None:
        self.app.refresh_runs()
        self._load_detail(force=True)

    def action_unmark(self) -> None:
        self.marked.clear()
        self._fill_table()

    def action_pending_only(self) -> None:
        self.pending_only = not self.pending_only
        self._fill_table()

    def action_tall(self) -> None:
        self.toggle_class("tall")

    def action_pane(self, pane: str) -> None:
        if pane == "plot" and self.pane == "metrics":  # plot the metric under the table's cursor
            table = self.query_one("#runs-metrics", MetricsTable)
            if table.row_count and table.is_valid_row_index(table.cursor_row):
                key = str(table.coordinate_to_cell_key((table.cursor_row, 0)).row_key.value)
                self.metric = self.row_metric.get(key, key)
        stepped_in = self.query_one("#runs-detail-box").has_focus_within
        self.pane = pane
        self.compare_text = None
        self._draw_panes()
        self._load_detail(force=True)
        if stepped_in:  # switched from inside a pane: go on in the new one
            self._pane_widget().focus()

    def show_metric(self, name: str) -> None:
        """Plot `name` (chosen in the list beside the plot)."""
        if name != self.metric:
            self.metric = name
            self._load_detail(force=True)

    def action_metric(self, by: int) -> None:
        if self.metric_names:
            at = self.metric_names.index(self.metric) if self.metric in self.metric_names else 0
            self.metric = self.metric_names[(at + by) % len(self.metric_names)]
            if self.pane != "plot":
                self.action_pane("plot")
            else:
                self._load_detail(force=True)

    def action_log_y(self) -> None:
        self.log_y = not self.log_y
        self._load_detail(force=True)

    def action_smooth(self) -> None:
        steps = (0.0, 0.6, 0.8, 0.9, 0.95)
        self.smoothing = steps[(steps.index(self.smoothing) + 1) % len(steps)] if self.smoothing in steps else 0.0
        self.app.say(f"Smoothing {self.smoothing:g}" if self.smoothing else "No smoothing", timeout=2)
        self._load_detail(force=True)

    @work(group="runs-act")
    async def action_compare(self) -> None:
        ids = list(self.marked)
        if len(ids) < 2:
            self.app.say("Mark two or more runs (Space), then compare them.", "yellow")
            return
        self.pane = "output"
        self._draw_panes()
        self._message(f"Comparing {len(ids)} runs…")
        try:
            outcome = await self.client.call_tool("compare_runs", {"run_ids": ids})
            self.compare_text = pretty_result(outcome.text)
        except McpError as error:
            self.compare_text = str(error)
        self._message("Compared the marked runs · Enter steps in, Esc steps back, a pane key (m p o i f) leaves.")
        self._text(Text(self.compare_text))
        self._show_pane()

    def action_launch(self) -> None:
        self.app.open_tool("launch_experiment")

    def lookup(self, ref: str) -> dict | None:
        """A run by id, id prefix, label, or anything it matches."""
        needle = ref.lower()
        for test in (lambda r: r["id"] == ref, lambda r: r["id"].startswith(ref),
                     lambda r: (r.get("label") or "").lower() == needle, lambda r: matches(r, ref)):
            found = next((r for r in self.runs if test(r)), None)
            if found:
                return found
        return None

    def command(self, action: str, arg: str = "") -> None:
        """A ":" command for this tab: open, filter, plot, show, compare, wait, stop."""
        if action == "open":
            target = self.lookup(arg) if arg else None
            if target:
                self.focus_run(target["id"])
            else:
                self.app.say(f"No run matches {arg}.", "yellow")
        elif action == "filter":
            box = self.query_one("#runs-filter", Input)
            box.value = arg
            box.set_class(bool(arg), "open")
            self.filter_text = arg
            self._fill_table()
            self.table.focus()
        elif action == "plot":
            if arg:
                names = self.metric_names
                self.metric = next((n for n in names if n == arg), None) or next(
                    (n for n in names if arg.lower() in n.lower()), arg)
            self.action_pane("plot")
        elif action == "show":
            pane = "output" if arg in ("logs", "log") else next((p for p, _ in PANES if p.startswith(arg)), "metrics")
            self.action_pane(pane)
        elif action == "compare":
            self.action_compare()
        elif action == "wait":
            self.action_wait()
        elif action == "stop":
            target = self.lookup(arg) if arg else self.current
            if target is None:
                self.app.say("No such run.", "yellow")
            else:
                self.ask_stop(target)

    def action_wait(self) -> None:
        ids = list(self.marked) if self.marked else [self.current_id] if self.current_id else []
        ids = [i for i in ids if is_pending(next((r for r in self.runs if r["id"] == i), None))]
        if not ids:
            self.app.say("None of the chosen runs is queued or running.", "yellow")
        else:
            self.app.open_tool("wait_for_runs", {"run_ids": ", ".join(ids)}, run=True)

    def action_stop(self) -> None:
        if self.current:
            self.ask_stop(self.current)

    def ask_stop(self, run: dict) -> None:
        if not is_pending(run):
            self.app.say(f"{run.get('label') or run['id']} is not queued or running.", "yellow")
            return
        from .dialogs import ConfirmScreen

        def answered(yes: bool | None) -> None:
            if yes:
                self._stop(run["id"])

        self.app.push_screen(ConfirmScreen(f"Stop {run.get('label') or run['id']}?", "The run's process is ended."),
                             answered)

    @work(group="runs-act")
    async def _stop(self, run_id: str) -> None:
        try:
            outcome = await self.client.call_tool("stop_run", {"run_id": run_id})
            self.app.say(outcome.text[:300] or f"Stopping {run_id}.", "red" if outcome.is_error else "white")
        except McpError as error:
            self.app.say(str(error), "red")
        self.app.refresh_runs()

    # ── The detail pane ──────────────────────────────────────

    def _draw_panes(self) -> None:
        text = Text(" ")
        for pane, key in PANES:
            text.append(f" {key} {pane} ", "bold reverse" if pane == self.pane else "dim")
        if self.marked:
            text.append(f"   {len(self.marked)} marked", "magenta")
        self.query_one("#runs-panes", Static).update(text)

    def _message(self, text: str, style: str = "") -> None:
        self.query_one("#runs-message", Static).update(Text(text, style))

    def _text(self, renderable) -> None:
        self.query_one("#runs-text", Static).update(renderable)

    def _live(self) -> None:
        run = self.current
        every = 3 if self.pane == "output" else 10
        if run and is_pending(run) and self.display and time.monotonic() - self.loaded_at >= every:
            self._load_detail(force=True)

    def _load_detail(self, force: bool = False) -> None:
        if not self.is_mounted or self.compare_text is not None:
            return
        plotted = self._plotted_ids()
        key = (self.pane, self.current_id, tuple(plotted), self.metric, self.log_y, self.smoothing, self.band,
               self.split_seeds)
        if not force and key == self.loaded_for:
            return
        self.loaded_for = key
        self._draw_panes()
        self._show_pane()
        self._fetch(self.pane, self.current_id, plotted)

    def _pane_widget(self) -> Widget:
        """The widget that shows the current pane, and takes the keyboard when you step into it."""
        selector = {"plot": "#runs-plot", "metrics": "#runs-metrics", "figures": "#runs-figures"}.get(
            self.pane, "#runs-detail")
        if self.compare_text is not None:
            selector = "#runs-detail"
        return self.query_one(selector)

    def _show_pane(self) -> None:
        shown = self._pane_widget()
        if isinstance(shown, Plot):
            shown = self.query_one("#runs-plot-box")
        for selector in ("#runs-plot-box", "#runs-metrics", "#runs-figures", "#runs-detail"):
            widget = self.query_one(selector)
            widget.display = widget is shown

    @on(DataTable.RowSelected, "#runs-table")
    def _step_in(self) -> None:
        """Enter or l on a run: into its pane (the plot, the metrics, the figures or the text)."""
        self._pane_widget().focus()

    @on(DataTable.RowSelected, "#runs-metrics")
    def _plot_metric(self, event: DataTable.RowSelected) -> None:
        key = str(event.row_key.value)
        self.metric = self.row_metric.get(key, key)  # a seed's row plots its metric
        self.action_pane("plot")
        self.query_one("#runs-plot", Plot).focus()

    def _plotted_ids(self) -> list[str]:
        if self.marked:
            return [r["id"] for r in self.runs if r["id"] in self.marked][:MAX_PLOTTED]
        return [self.current_id] if self.current_id else []

    @work(exclusive=True, group="runs-detail")
    async def _fetch(self, pane: str, run_id: str | None, plotted: list[str]) -> None:
        self.loaded_at = time.monotonic()
        if pane == "plot":
            await self._show_plot(plotted)
            return
        if not run_id:
            self._message("No run selected.")
            self._text("")
            return
        if pane == "figures":
            await self._show_figures(run_id)
            return
        if pane == "metrics":
            await self._show_metrics(run_id)
            return
        tool, args = {"metrics": ("get_run_metrics", {}), "output": ("get_run_logs", {"tail": 300}),
                      "config": ("get_run_config", {})}[pane]
        try:
            outcome = await self.client.call_tool(tool, {"run_id": run_id, **args})
        except McpError as error:
            self._message(str(error), "red")
            return
        if outcome.is_error:
            self._message(outcome.text, "red")
            self._text("")
            return
        data = outcome.json()
        self._message("")
        if pane == "output":
            logs = read_logs(data if data is not None else outcome.text)
            text = Text()
            if logs.get("lines") is not None:
                text.append(f"{logs['lines']} lines" + (" · live" if is_pending(self.current) else "") + "\n", "dim")
            for line in (logs.get("tail") or logs.get("note") or "").splitlines():
                text.append(line + "\n", "red" if PROBLEM.search(line) else "")
            self._text(text)
            self.query_one("#runs-detail", DetailScroll).scroll_end(animate=False)
        else:
            self._text(Text(pretty_result(outcome.text) if data is None else json.dumps(data, indent=2)))

    async def _show_figures(self, run_id: str) -> None:
        figures_list = self.query_one("#runs-figures", FigureList)
        try:
            data = await self.client.call_json("list_figures", {"run_id": run_id}) or {}
        except McpError as error:
            self._message(str(error), "red")
            return
        figures = data.get("figures") or []
        figures_list.clear_options()
        if not figures:
            self._message((data.get("note") or "This run has no image files.") + " P renders a plot of its metrics.")
            return
        self._message(f"{len(figures)} image{'s' if len(figures) != 1 else ''}, newest first · Enter steps in, "
                      "Enter again opens one in your image viewer, Esc steps back")
        figures_list.add_options([Option(Text.assemble(
            (fit(f.get("modified") or "", 17), "dim"), " ",
            (fit(f"{max(1, round(f['bytes'] / 1024))} KB" if f.get("bytes") else "", 8), "dim"), " ", f["path"]),
            id=f["path"]) for f in figures])
        figures_list.highlighted = 0

    @on(OptionList.OptionSelected, "#runs-figures")
    def _open_figure(self, event: OptionList.OptionSelected) -> None:
        path = Path(event.option.id)
        if not path.is_absolute():
            path = Path(self.app.candidate.workspace or self.app.workspace) / path
        open_file(path)
        self.app.say(f"Opened {path}", timeout=4)

    @work(group="runs-act")
    async def action_render_plot(self) -> None:
        """P: plot_metrics renders the chosen runs (and metric) as a PNG, opened in the image viewer."""
        ids = (list(self.marked) or ([self.current_id] if self.current_id else []))[:6]
        if not ids:
            return
        self.app.say("Rendering a PNG plot…", timeout=30)
        args = {"run_ids": ids, **({"metrics": [self.metric]} if self.metric else {})}
        try:
            outcome = await self.client.call_tool("plot_metrics", args)
        except McpError as error:
            self.app.say(str(error), "red")
            return
        paths = save_images(outcome.content, "plot")
        if paths:
            self.png = paths[0]
            open_file(self.png)
            self.app.say(f"Plot saved to {self.png} and opened (O opens it again).", timeout=10)
        else:
            self.app.say(outcome.text[:300] or "plot_metrics returned no image.", "red" if outcome.is_error else "white")

    def action_open_png(self) -> None:
        if getattr(self, "png", None):
            open_file(self.png)

    async def _show_metrics(self, run_id: str) -> None:
        """The run's metrics from its curves (every metric and seed; get_run_metrics' reply is capped), by section
        as the Monitor shows them: one row per metric, across seeds their mean ± std; with e each seed's too."""
        try:
            raw = await self.source.load([run_id], METRIC_POINTS, every=True)
        except McpError as error:
            self._message(str(error), "red")
            return
        self._fill_metrics(raw[0] if raw else {})

    def _fill_metrics(self, run: dict) -> None:
        table = self.query_one("#runs-metrics", MetricsTable)
        under = None
        if table.row_count and table.is_valid_row_index(table.cursor_row):
            under = table.coordinate_to_cell_key((table.cursor_row, 0)).row_key.value
        rows = metric_rows(run, self.split_seeds)
        table.clear()
        before, self.row_metric = self.row_metric, {row.key: row.plot for row in rows}
        if not rows:
            self._message("No metrics logged yet.", "dim")
            return
        seeded = any(row.data.get("seeds") for row in rows)
        missing = len(names_of(combine_seeds(run))) - len({row.plot for row in rows})
        hint = "Enter steps in; Enter again plots the metric under the cursor"
        if seeded:
            hint += f" · e {'mean of seeds' if self.split_seeds else 'each seed'}"
        if missing > 0:
            hint += f" · {missing} more metrics not loaded (P plots every one)"
        self._message(hint + ".", "dim")
        last_section = None
        for row in rows:
            info = describe(row.plot)
            mins = [v for v in row.data.get("min") or [] if finite(v)]
            maxs = [v for v in row.data.get("max") or [] if finite(v)]
            seeds = row.data.get("seeds")
            count = row.data.get("count")
            points = f"{count // seeds} × {seeds}" if seeds and count else str(count if count is not None else "")
            curve = sparkline([v if finite(v) else float("nan") for v in row.data.get("mean") or []], 24)
            note = f" {row.data['nonfinite']} non-finite" if row.data.get("nonfinite") else ""
            seed_row = row.seed is not None
            table.add_row(
                Text(row.section if row.section != last_section and not seed_row else "", "dim bold"),
                Text(("  " if seed_row else "") + row.label, "dim" if seed_row else ""),
                Text(format_value(row.data.get("last"), info.fmt) if seed_row else with_spread(row.data, info.fmt),
                     justify="right"),
                Text(format_value(min(mins), info.fmt) if mins else "", justify="right"),
                Text(format_value(max(maxs), info.fmt) if maxs else "", justify="right"),
                Text(points, justify="right"),
                Text(curve + note, "dim cyan" if seed_row else "cyan"),
                key=row.key,
            )
            last_section = row.section
        keys = [row.key for row in rows]
        # The same metric stays under the cursor through a refresh or e (a seed row's metric when its row goes).
        target = under if under in keys else before.get(under or "", under)
        table.move_cursor(row=keys.index(target) if target in keys else 0, animate=False)
        self.metric_names = list(dict.fromkeys(row.plot for row in rows))

    async def _show_plot(self, ids: list[str]) -> None:
        plot = self.query_one("#runs-plot", Plot)
        if not ids:
            self._message("Select a run, or mark several with Space to compare their curves.")
            plot.show([], False, False)
            self.query_one(MetricPicker).show([], None)
            return
        try:
            raw = await self.source.load(ids, max(40, plot.size.width * 2), every=True)
        except McpError as error:
            self._message(str(error), "red")
            return
        combined = [combine_seeds(r) for r in raw]
        data = raw if self.split_seeds else combined
        # one name per metric, whether or not seeds are split, in the metrics table's (the Monitor's) order
        groups = sections(metric_names(combined))
        self.metric_names = [name for _, names in groups for name in names]
        if self.metric not in self.metric_names:
            self.metric = primary_metric(self.metric_names)
        lines = []
        legend = Text()
        curves = []  # (label, data) for each line: a run, or with e a run's seed
        for run in data:
            label = next((r.get("label") for r in self.runs if r["id"] == run["run_id"]), None) or run["run_id"]
            metrics = run.get("metrics", {})
            if self.split_seeds and (seeds := [n for n in metrics if (seed_name(n) or ("", "", ""))[2] == self.metric]):
                curves += [(f"{label} seed {seed_name(n)[1]}", metrics[n]) for n in seeds]
            else:
                curves.append((label, metrics.get(self.metric or "")))
        for i, (label, m) in enumerate(curves):
            color = RUN_COLORS[i % len(RUN_COLORS)] if len(curves) > 1 else "cyan"
            if m:
                lines.append(Line(m["step"], smooth(m["mean"], self.smoothing), color, m.get("min"), m.get("max")))
            legend.append(f"● {fit(label, 24).strip()}  ", color)
        head = Text.assemble(
            (self.metric or "no metrics", "bold"),
            (f"   j k metric · L log{' on' if self.log_y else ''} · s smooth {self.smoothing:g} · "
             f"b band{' on' if self.band else ' off'} · e {'each seed' if self.split_seeds else 'mean of seeds'}",
             "dim"))
        self._message("")
        self.query_one("#runs-message", Static).update(Text("\n").join([head, legend]))
        plot.show(lines, self.log_y, band=self.band and len(lines) == 1)
        self.query_one(MetricPicker).show(groups, self.metric)

    def action_band(self) -> None:
        self.band = not self.band
        self._load_detail(force=True)

    def action_seeds(self) -> None:
        self.split_seeds = not self.split_seeds
        self._load_detail(force=True)
