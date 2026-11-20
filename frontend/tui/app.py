"""The ThetaIDE TUI: finds (or starts) a workspace's MCP server, then shows its runs, a live training monitor, the
activity feed, and the daemon's approval requests."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from pathlib import Path

from rich.table import Table
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.theme import BUILTIN_THEMES
from textual.widgets import ContentSwitcher, Input, Static

from frontend.launch_match import LaunchItem

from . import launcher
from .activity import OWN_CLIENT, changes_runs
from .client import McpClient, McpError
from .commands import TAB_NAMES, form_values, launch_values, parse
from .discovery import Candidate, candidates
from .fmt import PENDING
from .logo import WIDTH as LOGO_WIDTH
from .logo import logo
from .look import LOOK, DarkerOnLight
from .runs import list_all, status_changes
from .series import describe
from .views.activity import ActivityView
from .views.configs import ConfigsView, experiment_name
from .views.dialogs import ApprovalScreen, ConfirmScreen, HelpScreen
from .views.launcher import LauncherScreen
from .views.monitor import MonitorView
from .views.runs import PANES, RunsView
from .views.tools import ToolsView
from .widgets import set_text

ACTIVE_SECONDS = 5.0  # while something trains
IDLE_SECONDS = 30.0  # otherwise now and then, since agents launch runs too
WAIT_SECONDS = 20  # long polls
KEEP_EVENTS = 1000
CHORD_SECONDS = 1.0  # g, then g (top), t or T (next or previous tab)
LOGO_MIN_WIDTH = 72  # narrower terminals get the offline page without the logo, so its text keeps room
TABS = ("runs", "monitor", "tools", "activity", "configs")
# The terminal's own colors and background: every surface is the terminal's default background, and gray means
# the terminal's bright black. A light terminal gets the light ANSI theme (its cursor reads on white), with blue
# for the accent cyan would be on a dark one.
def _theme(light: bool):
    base = BUILTIN_THEMES["ansi-light" if light else "ansi-dark"]
    return type(base)(**{**base.__dict__, "name": "theta-ansi-light" if light else "theta-ansi",
                         "accent": "ansi_blue" if light else "ansi_cyan"})


THEME = _theme(False)


class Tabs(ContentSwitcher):
    """The tabs' bodies. A plain switcher: no tab strip widget and no animated underline; the header draws the
    tab names."""

    @property
    def active(self) -> str | None:
        return self.current

    @active.setter
    def active(self, tab: str) -> None:
        self.current = tab


class OnlineView(Container):
    """The online screen's tabs, composed together once there is a client."""

    DEFAULT_CSS = "OnlineView { height: 1fr; }"

    def __init__(self, client: McpClient, tools: list[dict], workspace: Path):
        super().__init__()
        self.client = client
        self.tools = tools
        self.workspace = workspace

    def compose(self) -> ComposeResult:
        with Tabs(initial="runs", id="tabs"):
            yield Container(RunsView(self.client, id="runs-view"), id="runs", classes="tab")
            yield Container(MonitorView(self.client, id="monitor-view"), id="monitor", classes="tab")
            yield Container(ToolsView(self.client, self.tools, id="tools-view"), id="tools", classes="tab")
            yield Container(ActivityView(self.client, id="activity-view"), id="activity", classes="tab")
            yield Container(ConfigsView(self.client, self.workspace, id="configs-view"), id="configs", classes="tab")


class ThetaApp(App):
    TITLE = "ThetaIDE TUI"
    ENABLE_COMMAND_PALETTE = False  # ":" is the command line
    CSS = """
    Screen { background: ansi_default; }
    #topbar { height: 1; padding: 0 1; }
    #banner { height: 1; padding: 0 1; }
    #offline { padding: 1 2; }
    #switcher, #main, ContentSwitcher { height: 1fr; }
    .tab { padding: 0 1; height: 1fr; }
    DataTable:ansi > .datatable--header, DataTable > .datatable--header {
        background: ansi_default; color: ansi_bright_black; text-style: bold;
    }
    RunsView, MonitorView, ToolsView, ActivityView, ConfigsView { height: 1fr; }
    """
    BINDINGS = [
        Binding("q", "quit", "quit"),
        Binding("ctrl+c", "quit", "quit", show=False, priority=True),
        Binding("Q", "stop_daemon", "stop daemon", show=False),
        Binding("question_mark", "help", "keys"),
        Binding("colon,ctrl+space", "command", "launcher"),
        Binding("1", "tab('runs')", "Runs", show=False),
        Binding("2", "tab('monitor')", "Monitor", show=False),
        Binding("3", "tab('tools')", "Tools", show=False),
        Binding("4", "tab('activity')", "Activity", show=False),
        Binding("5", "tab('configs')", "Configs", show=False),
        Binding("tab", "step_tab(1)", "next tab", show=False, priority=True),
        Binding("shift+tab", "step_tab(-1)", "previous tab", show=False, priority=True),
        Binding("d", "launch('daemon')", "start daemon"),
        Binding("w", "launch('window')", "start window"),
        Binding("r", "search", "look again"),
    ]

    def __init__(self, workspace: Path, url: str | None = None, token: str | None = None,
                 launch: str | None = None, ide_command: str | None = None, bell: bool = True,
                 find: Callable[..., list[Candidate]] = candidates,
                 make_client: Callable[[Candidate], McpClient] = McpClient):
        super().__init__(ansi_color=True)
        theme = _theme(LOOK.light)
        self.register_theme(theme)
        self.theme = theme.name
        self.animation_level = "none"  # nothing slides or fades: every frame is drawn once
        self.workspace = workspace
        self.url, self.token = url, token
        self.launch_kind = launch
        self.ide_command = ide_command
        self.bell_on = bell
        self.find = find
        self.make_client = make_client
        self.phase = "searching"  # searching | offline | launching | online
        self.client: McpClient | None = None
        self.candidate: Candidate | None = None
        self.tools: list[dict] = []
        self.runs: list[dict] = []
        self.statuses: dict[str, str] | None = None
        self.events: list[dict] = []
        self.feed = "live"
        self.seen_calls = 0
        self.pending: list[dict] = []
        self.approval_open: str | None = None
        self.runs_wake = asyncio.Event()
        self.experiments: list[str] | None = None  # for :launch's completion, read when ":" first opens
        self.g_pressed = 0.0

    @property
    def base(self):
        """The main screen. App.query_one searches the screen on top, which may be a dialog."""
        return self.screen_stack[0]

    def compose(self) -> ComposeResult:
        yield Static(id="topbar")
        with ContentSwitcher(initial="offline", id="switcher"):
            yield Static("Looking for ThetaIDE's MCP server…", id="offline")
            yield Container(id="main")
        yield Static(id="banner")
        # No key footer: it docks over the bottom row (the ":" line), and ? lists the keys.

    def on_mount(self) -> None:
        self._draw_topbar()
        self.action_search(launch_after=self.launch_kind)

    # ── Connecting ───────────────────────────────────────────

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        offline_only = {"launch", "search"}
        online_only = {"tab", "step_tab", "stop_daemon", "command"}
        if action in offline_only:
            return self.phase in ("offline", "launching") and (action == "search" or self.phase == "offline")
        if action == "step_tab" and isinstance(self.focused, Input):
            return False  # Tab moves between a form's fields
        if action in online_only:
            return self.phase == "online"
        return True

    async def _try(self, candidate: Candidate) -> bool:
        client = self.make_client(candidate)
        try:
            await client.connect()
            tools = await client.list_tools()
        except (McpError, OSError):
            await client.close()
            return False
        await self._online(client, candidate, tools)
        return True

    @work(exclusive=True, group="connect")
    async def action_search(self, launch_after: str | None = None) -> None:
        self.phase = "searching"
        self._offline_text(Text("Looking for ThetaIDE's MCP server…"))
        found = self.find(workspace=self.workspace, url=self.url, token=self.token)
        errors = []
        for candidate in found:
            client = self.make_client(candidate)
            try:
                await client.connect()
                tools = await client.list_tools()
            except (McpError, OSError) as error:
                errors.append(f"{candidate.source} ({candidate.url}): {error}")
                await client.close()
                continue
            await self._online(client, candidate, tools)
            return
        self.phase = "offline"
        self._show_offline(errors)
        if launch_after:
            self.action_launch(launch_after)

    @work(exclusive=True, group="connect")
    async def action_launch(self, kind: str) -> None:
        try:
            launched = launcher.launch(self.workspace, kind, self.ide_command)
        except (OSError, RuntimeError) as error:
            self.phase = "offline"
            self._show_offline([str(error)])
            return
        self.phase = "launching"
        started = time.monotonic()
        what = "Starting the ThetaIDE daemon" if kind == "daemon" else "Starting ThetaIDE with its MCP server"

        def show(seconds: int, error: str = "") -> None:
            self._offline_text(Text.assemble(
                (error or f"{what}… ({seconds} s)", "red" if error else "yellow"),
                (f"\n{' '.join(launched.command)}\noutput: {launched.log}\n\nr look again · q quit", "dim")))

        timer = self.set_interval(1.0, lambda: show(round(time.monotonic() - started)))
        show(0)
        found = await launcher.wait_for_server(self.workspace, self._try)
        timer.stop()
        if not found:
            show(0, f"{'The daemon' if kind == 'daemon' else 'ThetaIDE'} did not start its MCP server within "
                    f"2 minutes. See {launched.log}.")

    def get_line_filters(self):
        filters = list(super().get_line_filters())
        return [*filters, DarkerOnLight()] if LOOK.light else filters

    def _offline_text(self, text: Text) -> None:
        self._offline_shown = text
        title = "ThetaIDE TUI"
        info = Text.assemble((title, "bold cyan"), "\n", ("─" * len(title), "cyan"), "\n",
                             ("workspace ", "bold"), (f"{self.workspace}\n\n", "dim"), text)
        page: Text | Table = info
        if self.size.width >= LOGO_MIN_WIDTH:  # fastfetch-style: the logo left of the text, when it fits
            page = Table.grid(padding=(0, 3))
            page.add_column(width=LOGO_WIDTH, no_wrap=True)
            page.add_column(ratio=1)
            page.add_row(logo(), info)
        self.base.query_one("#offline", Static).update(page)

    def on_resize(self) -> None:
        if self.phase != "online" and getattr(self, "_offline_shown", None) is not None:
            self._offline_text(self._offline_shown)  # show or hide the logo for the new width

    def _show_offline(self, errors: list[str]) -> None:
        text = Text("No ThetaIDE MCP server is running for this workspace.\n", "yellow")
        for error in errors:
            text.append(f"tried {error}\n", "dim")
        ide = self.ide_command or " ".join(launcher.ide_command())
        text.append_text(Text.assemble(
            "\n", ("d", "bold"), " start the ThetaIDE daemon: no window, approve agents' changes here ",
            (f"({' '.join(launcher.daemon_command())})", "dim"), "\n",
            ("w", "bold"), " start the ThetaIDE window with its MCP server ", (f"({ide})", "dim"), "\n",
            ("r", "bold"), " look again (after turning the server on in ThetaIDE: Settings → Community Plugins → "
                           "Theta MCP Server)\n",
            ("q", "bold"), " quit\n\n",
            ("Needs the Theta MCP Server plugin from the Component Hub. Agents use the same server; their tool "
             "calls appear in the Activity tab. Runs keep training whether or not a server is running.", "dim")))
        self._offline_text(text)

    async def _online(self, client: McpClient, candidate: Candidate, tools: list[dict]) -> None:
        self.phase = "online"
        self.client, self.candidate, self.tools = client, candidate, tools
        await self.base.query_one("#main", Container).mount(OnlineView(client, tools, Path(candidate.workspace or self.workspace)))
        self.base.query_one("#switcher", ContentSwitcher).current = "main"
        self.base.query_one(RunsView).table.focus()
        self._draw_topbar()
        self._follow_runs()
        self._follow_activity()
        if candidate.approver_token:
            self._follow_approvals()

    # ── Following the server ─────────────────────────────────

    def refresh_runs(self) -> None:
        self.runs_wake.set()

    @work(group="follow-runs")
    async def _follow_runs(self) -> None:
        while self.client:
            try:
                runs, _total, _partial = await list_all(self.client)
            except McpError as error:
                self.say(f"Runs: {error}", "red")
            else:
                self._runs_loaded(runs)
            self.runs_wake.clear()
            active = any(r.get("status") in PENDING for r in self.runs)
            try:
                await asyncio.wait_for(self.runs_wake.wait(), ACTIVE_SECONDS if active else IDLE_SECONDS)
            except asyncio.TimeoutError:
                pass

    def _runs_loaded(self, runs: list[dict]) -> None:
        changed = status_changes(self.statuses, runs)
        self.statuses = {r["id"]: r.get("status") or "" for r in runs}
        self.runs = runs
        ended = [c for c in changed if c[2] not in PENDING]
        event = (time.time(), ended[-1][0], ended[-1][2]) if ended else None
        self.base.query_one(RunsView).set_runs(runs)
        self.base.query_one(MonitorView).set_runs(runs, event)
        if ended:
            # A run finished or failed: say so on every tab, and ring the bell.
            last = ended[-1]
            text = f"{last[0]} {last[2]}" if len(ended) == 1 else \
                f"{len(ended)} runs ended: " + ", ".join(f"{i} {s}" for i, _, s in ended)
            failed = any(s == "failed" for _, _, s in ended)
            self.say(text, "red" if failed else "green" if last[2] == "completed" else "yellow", timeout=20)
            if self.bell_on:
                self.bell()
        self._draw_tab_labels()

    @work(group="follow-activity")
    async def _follow_activity(self) -> None:
        epoch, since = "", 0
        while self.client:
            try:
                page = await self.client.activity(since, WAIT_SECONDS)
            except McpError as error:
                if error.status == 404:
                    self._set_feed("unsupported")
                    return
                self._set_feed("reconnecting")
                await asyncio.sleep(2)
                continue
            if page.get("epoch") != epoch:
                # A new server (ThetaIDE restarted): its log starts over.
                fresh = epoch != "" and since > 0
                epoch, since = page.get("epoch", ""), 0
                if fresh:
                    self.events = []
                    continue
            since = page.get("next", since)
            new = page.get("events") or []
            if new:
                self.events = (self.events + new)[-KEEP_EVENTS:]
                if changes_runs(new):
                    self.refresh_runs()
            self._set_feed("live", bool(new))

    def _set_feed(self, status: str, changed: bool = True) -> None:
        if status != self.feed or changed:
            self.feed = status
            self.base.query_one(ActivityView).set_events(self.events, status)
            self._draw_topbar()
            self._draw_tab_labels()

    @work(group="follow-approvals")
    async def _follow_approvals(self) -> None:
        version = -1
        while self.client:
            try:
                page = await self.client.approvals(version, WAIT_SECONDS)
            except McpError:
                version = -1
                await asyncio.sleep(2)
                continue
            version = page.get("version", -1)
            self.pending = list(page.get("pending") or [])
            self._draw_topbar()
            self._next_approval()

    def _next_approval(self) -> None:
        if self.approval_open or not self.pending:
            return
        approval = self.pending[0]
        self.approval_open = approval["id"]

        def decided(approve: bool | None) -> None:
            self.approval_open = None
            self.pending = [a for a in self.pending if a["id"] != approval["id"]]  # the next poll confirms it
            self._decide(approval["id"], bool(approve))
            self._draw_topbar()
            self._next_approval()

        self.push_screen(ApprovalScreen(approval, len(self.pending)), decided)

    @work(group="decide")
    async def _decide(self, approval_id: str, approve: bool) -> None:
        try:
            if not await self.client.decide(approval_id, approve):
                self.say("That request was already decided or expired.", "yellow")
        except McpError as error:
            self.say(str(error), "red")

    # ── Drawing ──────────────────────────────────────────────

    def say(self, text: str, color: str = "white", timeout: float = 8) -> None:
        banner = self.base.query_one("#banner", Static)
        set_text(banner, Text(text, f"bold {color}", no_wrap=True, overflow="ellipsis"))
        if getattr(self, "_banner_timer", None):
            self._banner_timer.stop()
        self._banner_timer = self.set_timer(timeout, lambda: set_text(banner, ""))

    def _draw_topbar(self) -> None:
        """One line, as the Ink TUI: the tabs on the left (the current one underlined), the server on the right."""
        left = Text(no_wrap=True, overflow="ellipsis")
        right = Text(no_wrap=True, overflow="ellipsis", justify="right")
        if self.phase == "online" and self.candidate:
            active = self.base.query_one(Tabs).active
            running = sum(r.get("status") in ("running", "starting") for r in self.runs)
            calls = sum(e.get("kind") == "call_started" and e.get("client") != OWN_CLIENT for e in self.events)
            if active == "activity":
                self.seen_calls = calls
            unread = max(0, calls - self.seen_calls)
            for i, tab in enumerate(TABS):
                left.append("   " if i else "")
                left.append(tab.capitalize(), "bold underline cyan" if tab == active else "bright_black")
                if tab == "monitor" and running:
                    left.append(f" {running}", "cyan")
                if tab == "activity" and unread:
                    left.append(f" {unread}", "magenta")
            if self.pending:
                right.append(f"{len(self.pending)} awaiting approval   ", "bold yellow")
            right.append(f"{self.candidate.kind or 'server'} ", "dim")
            right.append("●" if self.feed != "reconnecting" else "● reconnecting",
                         {"live": "green", "reconnecting": "yellow"}.get(self.feed, "bright_black"))
        else:
            left.append("ThetaIDE ", "bold cyan")
            left.append(str(self.workspace), "dim")
        grid = Table.grid(expand=True)
        grid.add_column(ratio=1, no_wrap=True)
        grid.add_column(no_wrap=True, justify="right")
        grid.add_row(left, right)
        topbar = self.base.query_one("#topbar", Static)
        key = (left.markup, right.markup)
        if getattr(topbar, "_shown_key", None) != key:
            topbar._shown_key = key
            topbar.update(grid, layout=False)

    def _draw_tab_labels(self) -> None:
        if self.phase == "online" and self.screen_stack:
            self._draw_topbar()

    def _tab_shown(self, tab: str) -> None:
        """Give the focus to the tab now showing, unless it already has it."""
        if self.base.query_one(Tabs).active != tab:
            return
        pane = self.base.query_one(f"#{tab}")
        focused = self.focused
        if focused is not None and pane in focused.ancestors:
            return
        views = {"runs": RunsView, "monitor": MonitorView, "tools": ToolsView, "activity": ActivityView,
                 "configs": ConfigsView}
        widget = self.base.query_one(views[tab])
        if isinstance(widget, MonitorView):
            widget._focus_box()  # its Show handler already loads the curves
        elif isinstance(widget, (ToolsView, ConfigsView)):
            widget.focus_default()
        else:
            widget.table.focus()

    # ── Actions ──────────────────────────────────────────────

    def action_tab(self, tab: str) -> None:
        tabs = self.base.query_one(Tabs)
        if tabs.active != tab:
            # Hiding the focused widget would move the focus to a neighbour in the old tab: let go of it first
            # (the new tab's view takes it once shown).
            self.base.set_focus(None)
            tabs.active = tab
            self._draw_topbar()
            self.call_after_refresh(self._tab_shown, tab)

    def action_step_tab(self, by: int) -> None:
        tabs = self.base.query_one(Tabs)
        self.action_tab(TABS[(TABS.index(tabs.active) + by) % len(TABS)])

    def open_tool(self, name: str, values: dict[str, str] | None = None, run: bool = False) -> None:
        """Show a tool's form in the Tools tab (Runs: n launches), or call it at once."""
        self.action_tab("tools")
        if not self.base.query_one(ToolsView).open_tool(name, values, run):
            self.say(f"The server has no tool called {name}.", "red")

    def open_run(self, run_id: str, metric: str | None = None) -> None:
        self.action_tab("runs")
        self.base.query_one(RunsView).focus_run(run_id, "plot", metric)

    def action_toggle_bell(self) -> None:
        self.bell_on = not self.bell_on
        self.say(f"Bell {'on' if self.bell_on else 'off'}.", timeout=2)

    # ── vi chords ────────────────────────────────────────────

    def on_key(self, event) -> None:
        """gg, gt and gT. Keys typed into a field never get here: the field takes them."""
        if self.phase != "online" or self.screen is not self.base:
            return
        pending = time.monotonic() - self.g_pressed < CHORD_SECONDS
        self.g_pressed = 0.0
        if event.character == "g" and not pending:
            self.g_pressed = time.monotonic()
        elif pending and event.character in ("g", "t", "T"):
            if event.character == "g":
                self._to_top()
            else:
                self.action_step_tab(1 if event.character == "t" else -1)
        else:
            return
        event.stop()

    def _to_top(self) -> None:
        focused = self.focused
        if focused is None:
            return
        monitor = next((a for a in focused.ancestors if isinstance(a, MonitorView)), None)
        if monitor is not None:
            monitor.action_move_to(0)
        elif hasattr(focused, "action_scroll_top"):
            focused.action_scroll_top()  # DataTable: the first row
        elif hasattr(focused, "action_first"):
            focused.action_first()  # OptionList
        else:
            focused.scroll_home(animate=False)

    # ── The command line ─────────────────────────────────────

    def launcher_items(self) -> list[LaunchItem]:
        """What the launcher lists right now: tabs, Runs' panes and commands, runs, experiments, tools, metrics."""
        runs_view = self.base.query_one(RunsView)

        def in_runs(do: Callable[[RunsView], object]) -> Callable[[], None]:
            def go() -> None:
                self.action_tab("runs")
                result = do(runs_view)
                if asyncio.iscoroutine(result):
                    self.run_worker(result)
            return go

        item = LaunchItem
        items = [item(f"tab:{tab}", tab.title(), "Tab", lambda t=tab: self.action_tab(t), shortcut=str(i),
                      keywords=("tab",)) for i, tab in enumerate(TAB_NAMES, 1)]
        for pane, key in PANES:
            items.append(item(f"pane:{pane}", f"Show {pane}", "Pane", in_runs(lambda v, p=pane: v.action_pane(p)),
                              detail="of the selected run", shortcut=key))
        commands = [
            ("launch", "Launch an experiment", "the launch form", "n", lambda: self.open_tool("launch_experiment")),
            ("refresh", "Reload the runs", "", "r", self.refresh_runs),
            ("compare", "Compare the marked runs", "mean and spread across seeds", "c",
             in_runs(lambda v: v.action_compare())),
            ("wait", "Wait for the marked runs", "or the selected one", "w", in_runs(lambda v: v.action_wait())),
            ("stop", "Stop the selected run", "asks first", "S", in_runs(lambda v: v.command("stop"))),
            ("filter", "Filter the runs", "", "/", in_runs(lambda v: v.action_filter())),
            ("pending", "Only queued and running runs", "again shows all", "R",
             in_runs(lambda v: v.action_pending_only())),
            ("mark-all", "Mark every run shown", "", "V", in_runs(lambda v: v.action_mark_all())),
            ("unmark", "Unmark all runs", "", "u", in_runs(lambda v: v.action_unmark())),
            ("png", "Render the plot as a PNG", "and open it", "P", in_runs(lambda v: v.action_render_plot())),
            ("bell", f"Turn the bell {'off' if self.bell_on else 'on'}", "rings when a run finishes or fails", "",
             self.action_toggle_bell),
            ("help", "Keys and commands", "", "?", self.action_help),
            ("quit", "Quit", "the daemon keeps running", "q", lambda: self.run_worker(self.action_quit())),
        ]
        if self.candidate and self.candidate.kind == "daemon":
            commands.append(("shutdown", "Stop the daemon and quit", "asks first; runs keep training", "Q",
                             self.action_stop_daemon))
        items += [item(f"command:{key}", title, "Command", action, detail=detail, shortcut=shortcut)
                  for key, title, detail, shortcut, action in commands]
        for run in self.runs:
            label = run.get("label")
            items.append(item(
                f"run:{run['id']}", run["id"] + (f"  {label}" if label else ""), "Run",
                in_runs(lambda v, rid=run["id"]: v.command("open", rid)),
                detail=" · ".join(str(p) for p in (run.get("experiment"), run.get("status")) if p),
                keywords=tuple(str(run[k]) for k in ("experiment", "method", "environment") if run.get(k))))
        for name in self.experiments or []:
            items.append(item(f"experiment:{name}", f"Launch {name}", "Experiment",
                              lambda n=name: self.open_tool("launch_experiment", {"path": n}),
                              detail="the launch form, filled in"))
        for tool in self.tools:
            first = (tool.get("description") or "").split(". ")[0].strip().rstrip(".")
            items.append(item(f"tool:{tool['name']}", tool["name"], "Tool", lambda n=tool["name"]: self.open_tool(n),
                              detail=first, keywords=("call",)))
        for name in runs_view.metric_names:
            items.append(item(f"metric:{name}", f"Plot {describe(name).label}", "Metric",
                              in_runs(lambda v, n=name: v.command("plot", n)), detail=name))
        return items

    def action_command(self) -> None:
        def chosen(item: LaunchItem | None) -> None:
            if item is not None:
                item.action()

        self.push_screen(LauncherScreen(self.launcher_items(), self.run_command), chosen)
        if self.experiments is None:
            self._load_experiments()

    @work(group="experiments")
    async def _load_experiments(self) -> None:
        self.experiments = []
        try:
            data = await self.client.call_json("list_experiments") or {}
        except McpError:
            return
        self.experiments = [experiment_name(e) for e in data.get("experiments") or []]
        if isinstance(self.screen, LauncherScreen):
            self.screen.set_items(self.launcher_items())

    def run_command(self, text: str) -> None:
        parsed = parse(text)
        command = parsed.command
        if command is None:
            self.say(f"Not a command: {parsed.word}. :help lists them.", "red")
            return
        name, args, rest = command.name, parsed.args, parsed.rest
        if name == "quit":
            self.run_worker(self.action_quit())
        elif name == "help":
            self.action_help()
        elif name == "shutdown":
            self.action_stop_daemon()
        elif name == "tab":
            target = next((t for t in TAB_NAMES if args and t.startswith(args[0].lower())), None)
            if target:
                self.action_tab(target)
            else:
                self.say("Tabs: " + ", ".join(TAB_NAMES) + ".", "yellow")
        elif name == "bell":
            self.bell_on = not args or args[0] != "off"
            self.say(f"Bell {'on' if self.bell_on else 'off'}.", timeout=2)
        elif name == "refresh":
            self.refresh_runs()
            self.say("Reloading runs.", "grey50", timeout=2)
        elif name == "launch":
            self.open_tool("launch_experiment", launch_values(args) if args else None, run=bool(args))
        elif name == "call":
            if not args:
                self.action_tab("tools")
                return
            tool = args[0]
            if not any(t["name"] == tool for t in self.tools):
                self.say(f"No tool called {tool}.", "red")
                return
            payload = rest[len(tool):].strip()
            if not payload:
                self.open_tool(tool)
                return
            try:
                values = form_values(payload)
            except ValueError as error:
                self.say(f"{tool}: {error}", "red")
                return
            self.open_tool(tool, values, run=True)
        else:
            self.action_tab("runs")
            self.base.query_one(RunsView).command(name, rest)

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    def action_stop_daemon(self) -> None:
        if not self.candidate or self.candidate.kind != "daemon":
            self.say("Q stops the daemon; this server belongs to a ThetaIDE window (close the window to stop it).",
                     "yellow")
            return

        def answered(yes: bool | None) -> None:
            if yes:
                self._stop_and_quit()

        self.push_screen(ConfirmScreen("Stop the ThetaIDE daemon and quit?", "Runs keep training."), answered)

    @work(exclusive=True, group="stop")
    async def _stop_and_quit(self) -> None:
        self.say("Stopping the daemon…", "yellow", timeout=30)
        stopped, message = await launcher.stop_daemon(self.candidate, self.client)
        if stopped:
            self.exit(message=message)
        else:
            self.say(message, "red")

    async def action_quit(self) -> None:
        self.workers.cancel_all()
        if self.client:
            await self.client.close()
            self.client = None
        self.exit()
