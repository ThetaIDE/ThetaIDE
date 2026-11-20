"""A live feed of every client's tool calls: who called what, with which arguments, and how it went."""
from __future__ import annotations

import json

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import DataTable, Static

from ..activity import OWN_CLIENT, Row, to_rows
from ..client import McpClient, McpError
from ..fmt import clock, duration, inline_args, pretty_result
from .keys import DetailScroll


class ActivityView(Vertical):
    BINDINGS = [
        Binding("a", "own", "own calls"),
        Binding("f", "follow", "follow"),
        Binding("j", "down", show=False),
        Binding("k", "up", show=False),
        Binding("G", "bottom", show=False),
        Binding("l", "step_in", show=False),
        Binding("enter", "step_in", "details"),
    ]
    DEFAULT_CSS = """
    ActivityView DataTable { height: 2fr; }
    ActivityView #activity-detail { height: 1fr; border-top: solid $panel-lighten-2; }
    """

    def __init__(self, client: McpClient, **kwargs):
        super().__init__(**kwargs)
        self.client = client
        self.events: list[dict] = []
        self.rows: list[Row] = []
        self.show_own = False
        self.status = "live"

    def compose(self) -> ComposeResult:
        table = DataTable(id="activity-table", cursor_type="row")
        for name in ("time", "client", "call", "arguments", "result"):
            table.add_column(name, key=name)
        yield table
        with DetailScroll(id="activity-detail", back_to="#activity-table"):
            yield Static(id="activity-text")

    @property
    def table(self) -> DataTable:
        return self.query_one(DataTable)

    def set_events(self, events: list[dict], status: str) -> None:
        self.events, self.status = events, status
        self._fill()

    def _fill(self) -> None:
        table = self.table
        follow = table.row_count == 0 or table.cursor_row >= table.row_count - 1
        rows = [r for r in to_rows(self.events) if self.show_own or r.client != OWN_CLIENT]
        table.clear()
        for row in rows:
            table.add_row(*self._cells(row), key=str(row.seq))
        self.rows = rows
        if follow and rows:
            table.move_cursor(row=len(rows) - 1, animate=False)
        if not rows:
            self._detail(Text("No tool calls yet. Agents' calls appear here as they happen.", "dim"))

    def _cells(self, row: Row) -> tuple:
        when = clock(row.time)
        if row.kind == "session":
            return when, row.client, Text("connected" if row.started else "disconnected", "dim"), "", ""
        if row.kind == "approval":
            color = {"approved": "green", "rejected": "red", "expired": "yellow"}.get(row.outcome or "", "yellow")
            return when, row.client, Text(f"approval: {row.title}", "yellow"), row.tool, \
                Text(row.outcome or "waiting", color)
        tool = Text(row.tool, "yellow" if row.mutating else "")
        if row.finished is None:
            result = Text("running…", "cyan")
        else:
            result = Text(f"{'error' if row.is_error else 'ok'} {duration(row.duration_ms)}  "
                          f"{(row.preview or '').splitlines()[0][:80] if row.preview else ''}",
                          "red" if row.is_error else "green")
        return when, row.client, tool, inline_args(row.arguments)[:80], result

    @on(DataTable.RowHighlighted, "#activity-table")
    def _highlighted(self, event: DataTable.RowHighlighted) -> None:
        row = self._row(event.cursor_row)
        if row and row.kind == "call":
            self._detail(Text.assemble((f"{row.client} → {row.tool}\n", "bold"),
                                       (inline_args(row.arguments) + "\n\n", "dim"), row.preview or ""))

    @on(DataTable.RowSelected, "#activity-table")
    def _selected(self, event: DataTable.RowSelected) -> None:
        row = self._row(event.cursor_row)
        if row and row.kind == "call" and row.call is not None:
            self._load_call(row)
        self.query_one("#activity-detail").focus()

    def _row(self, index: int) -> Row | None:
        return self.rows[index] if 0 <= index < len(self.rows) else None

    @work(exclusive=True, group="activity-call")
    async def _load_call(self, row: Row) -> None:
        try:
            detail = await self.client.call_detail(row.call)
        except McpError as error:
            self._detail(Text(str(error), "red"))
            return
        if detail is None:
            self._detail(Text("The server no longer remembers this call (or is too old to say).", "dim"))
            return
        self._detail(Text.assemble((f"{row.client} → {row.tool}\n", "bold"),
                                   json.dumps(detail.get("arguments") or {}, indent=2), "\n\n",
                                   (pretty_result(detail.get("result") or ""),
                                    "red" if detail.get("is_error") else "")))

    def _detail(self, text: Text) -> None:
        self.query_one("#activity-text", Static).update(text)

    def action_own(self) -> None:
        self.show_own = not self.show_own
        self.app.say("Showing this TUI's own calls too." if self.show_own else "Hiding this TUI's own calls.",
                     timeout=2)
        self._fill()

    def action_down(self) -> None:
        self.table.action_cursor_down()

    def action_up(self) -> None:
        self.table.action_cursor_up()

    def action_bottom(self) -> None:
        self.table.action_scroll_bottom()

    def action_follow(self) -> None:
        """f: to the newest call; the feed then follows new ones while the cursor stays on the last row."""
        if self.table.row_count:
            self.table.move_cursor(row=self.table.row_count - 1, animate=False)
        self.table.focus()

    def action_step_in(self) -> None:
        self.table.action_select_cursor()
