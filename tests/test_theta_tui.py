"""The Textual TUI (frontend/tui): its logic, and the app driven by Textual's Pilot against a fake server."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

pytest.importorskip("textual")
pytest.importorskip("httpx")

from frontend.tui.activity import to_rows  # noqa: E402
from frontend.tui.chart import Line, render_chart, smooth  # noqa: E402
from frontend.tui.client import McpClient  # noqa: E402
from frontend.tui.commands import launch_values, parse  # noqa: E402
from frontend.tui.discovery import Candidate, candidates  # noqa: E402
from frontend.tui.fmt import compact_number, elapsed, fit, format_value, sparkline  # noqa: E402
from frontend.tui.runs import list_all, matches, seed_progress, seed_text, status_changes  # noqa: E402
from frontend.tui.schema import build_arguments, fields_of, is_mutating  # noqa: E402
from frontend.tui.series import combine_seeds, describe, primary_metric, sections  # noqa: E402
from frontend.tui.views.runs import read_logs  # noqa: E402
from tests.tui_fake_server import FakeServer  # noqa: E402

# ── Logic ────────────────────────────────────────────────────


def test_compact_and_format():
    assert compact_number(1234.5678) == "1235"
    assert compact_number(0.00001) == "1.00e-05"
    assert compact_number(None) == ""
    assert format_value(None) == "—"
    assert format_value(3.14159, ".2f") == "3.14"
    assert fit("a  b\nc", 4) == "a b…"
    assert fit("ab", 4) == "ab  "


def test_sparkline_and_smooth():
    assert sparkline([0, 1, 2, 3], 4) == "▁▃▆█"
    assert sparkline([1, float("nan"), 1], 3) == "▄ ▄"
    assert smooth([1.0, 1.0], 0.9) == pytest.approx([1.0, 1.0])


def test_elapsed():
    from datetime import datetime
    now = datetime(2026, 11, 16, 12, 0, 0)
    assert elapsed("2026-11-16T11:59:30", now) == "30 s"
    assert elapsed("2026-11-16T10:55:00", now) == "1 h 05 min"
    assert elapsed("", now) == ""


def test_chart_draws_braille_with_labels():
    chart = render_chart([Line([0, 1, 2], [0.0, 1.0, 4.0])], 30, 8)
    assert not chart.empty
    assert len(chart.rows) == 6
    assert any("⠀" < ch <= "⣿" for row in chart.rows for ch in row.plain)
    assert chart.y_labels[0].strip() == "4"
    assert chart.x_labels.startswith("0")
    empty = render_chart([Line([0], [float("nan")])], 20, 4, label_width=0, bare=True)
    assert empty.empty and len(empty.rows) == 4


def test_combine_seeds_averages_and_renames():
    run = {"run_id": "r", "available": ["ppo · seed 1: eval/reward", "ppo · seed 2: eval/reward", "time/total"],
           "metrics": {
               "ppo · seed 1: eval/reward": {"step": [0, 10], "mean": [1.0, 3.0], "count": 2, "nonfinite": 0,
                                             "last": 3.0, "last_step": 10},
               "ppo · seed 2: eval/reward": {"step": [0, 10], "mean": [3.0, 5.0], "count": 2, "nonfinite": 0,
                                             "last": 5.0, "last_step": 10},
               "time/total": {"step": [0], "mean": [1.0], "count": 1, "nonfinite": 0}}}
    out = combine_seeds(run)
    assert out["available"] == ["eval/reward", "time/total"]
    reward = out["metrics"]["eval/reward"]
    assert reward["mean"] == [2.0, 4.0] and reward["min"] == [1.0, 3.0] and reward["max"] == [3.0, 5.0]
    assert reward["seeds"] == 2 and reward["last"] == 4.0 and reward["std"] == pytest.approx(2 ** 0.5)


def test_catalog_names_and_sections():
    assert describe("eval/reward").label == "Episode reward"
    assert describe("sac: eval/reward").label == "sac: Episode reward"
    assert [g for g, _ in sections(["losses/x", "eval/reward", "foo"])] == ["eval", "losses", "other"]
    assert primary_metric(["losses/total_loss", "eval/reward"]) == "eval/reward"


def test_run_helpers():
    run = {"id": "abc", "status": "running", "seeds": [1, 2, 3], "seeds_done": 1, "method": "ppo"}
    assert seed_text(run) == "1,2,3" and seed_text(run, 3) == "×3"
    assert seed_progress(run) == "seed 2/3"
    assert matches(run, "PPO") and not matches(run, "sac")
    assert status_changes(None, [run]) == []
    assert status_changes({"abc": "queued"}, [run]) == [("abc", "queued", "running")]


def test_schema_fields_parse_typed_values(tmp_path: Path):
    from tests.tui_fake_server import LAUNCH

    fields = fields_of(LAUNCH["inputSchema"])
    assert [(f.name, f.type, f.required) for f in fields] == [
        ("path", "string", True), ("seeds", "array", False), ("dry_run", "boolean", False)]
    assert "default false" in fields[2].hint and is_mutating(LAUNCH)
    args, errors = build_arguments(fields, {"path": "a.yaml", "seeds": "1, 2", "dry_run": "yes"})
    assert args == {"path": "a.yaml", "seeds": [1, 2], "dry_run": True} and not errors
    args, errors = build_arguments(fields, {"seeds": "1,x", "dry_run": "maybe"})
    assert errors == {"path": "is required", "seeds": 'item "x" must be a whole number', "dry_run": "must be yes or no"}
    assert build_arguments(fields, {"path": "a", "seeds": "[3]"})[0] == {"path": "a", "seeds": [3]}
    content = tmp_path / "c.txt"
    content.write_text("hello")
    assert build_arguments(fields, {"path": f"@file:{content}"})[0] == {"path": "hello"}
    assert "could not read" in build_arguments(fields, {"path": "@file:/nonexistent/x"})[1]["path"]


def test_read_logs_recovers_a_cut_reply():
    cut = '{"lines": 9, "tail": "one\\ntwo \\u00e9… [truncated 40 chars]'
    logs = read_logs(cut)
    assert logs["tail"] == "one\ntwo é" and logs["lines"] == 9 and logs["cut"]
    assert read_logs({"tail": "x"}) == {"tail": "x"}


def test_activity_rows_merge_calls_and_approvals():
    rows = to_rows([
        {"seq": 1, "time": 1, "kind": "call_started", "client": "A", "call": 7, "tool": "list_runs"},
        {"seq": 2, "time": 2, "kind": "approval_requested", "client": "A", "approval": "x", "title": "T"},
        {"seq": 3, "time": 3, "kind": "call_finished", "client": "A", "call": 7, "duration_ms": 5},
        {"seq": 4, "time": 4, "kind": "approval_decided", "approval": "x", "outcome": "approved"},
    ])
    assert [r.kind for r in rows] == ["call", "approval"]
    assert rows[0].finished == 3 and rows[0].duration_ms == 5
    assert rows[1].outcome == "approved"


def test_discovery_prefers_the_daemon(tmp_path: Path):
    servers = tmp_path / "servers"
    servers.mkdir()
    workspace = tmp_path / "ws"
    workspace.mkdir()
    for name, kind in (("w", "window"), ("d", "daemon")):
        (servers / f"{name}.json").write_text(json.dumps({
            "workspace": str(workspace), "url": f"http://127.0.0.1:1/{name}", "token": name, "pid": 1, "kind": kind,
            "approver_token": "secret" if kind == "daemon" else None}))
    (servers / "broken.json").write_text("{")
    (tmp_path / "mcp_token").write_text("x" * 40)
    found = candidates(workspace, env={"THETA_MCP_URL": "http://e/mcp", "THETA_MCP_TOKEN": "t"}, folder=tmp_path,
                       alive=lambda pid: True)
    assert [c.source for c in found] == ["environment", "running ThetaIDE", "running ThetaIDE", "fixed address"]
    assert found[1].kind == "daemon" and found[1].approver_token == "secret"
    assert candidates(tmp_path / "other", env={}, folder=tmp_path, alive=lambda pid: True)[0].source == "fixed address"


def test_list_all_follows_pages():
    server = FakeServer(runs=[{"id": f"r{i}", "status": "completed"} for i in range(250)])

    async def go():
        client = McpClient(Candidate("http://fake/mcp", "t"), transport=server.transport)
        try:
            return await list_all(client)
        finally:
            await client.close()

    runs, total, partial = asyncio.run(go())
    assert total == 250 and len(runs) == 250 and not partial
    assert [c[1]["offset"] for c in server.calls] == [0, 100, 200]


# ── The app ──────────────────────────────────────────────────


def make_app(server: FakeServer, kind: str = "window"):
    from frontend.tui.app import ThetaApp

    candidate = Candidate("http://fake/mcp", "t", "approver" if kind == "daemon" else None,
                          source="running ThetaIDE", workspace="/ws", pid=None, kind=kind)
    app = ThetaApp(Path("/ws"), bell=False, find=lambda **_: [candidate],
                   make_client=lambda c: McpClient(c, transport=server.transport))
    app.animation_level = "none"  # Pilot waits for animations (the tab underline) after each key
    return app


async def settle(pilot, until, tries: int = 60):
    for _ in range(tries):
        await pilot.pause(0.05)
        if until():
            return
    raise AssertionError("the app never got there")


def test_app_shows_runs_and_monitor():
    from frontend.tui.views.monitor import MetricBox, MonitorView
    from frontend.tui.views.runs import RunsView

    server = FakeServer()
    server.add_call("launch_experiment")

    async def go():
        app = make_app(server)
        async with app.run_test(size=(160, 50)) as pilot:
            await settle(pilot, lambda: app.phase == "online" and app.runs)
            runs = app.query_one(RunsView)
            assert runs.table.row_count == 2
            assert runs.current_id == "run-b"
            await pilot.press("p")  # plot pane
            await settle(pilot, lambda: runs.metric == "eval/reward")
            await pilot.press("2")
            monitor = app.query_one(MonitorView)
            await settle(pilot, lambda: len(app.query(MetricBox)) == 3)
            assert monitor.focused_metric == "eval/reward"
            await pilot.press("l")  # the three charts share one row at this width
            assert monitor.focused_metric != "eval/reward"
            await pilot.press("enter")
            assert app.query_one("#tabs").active == "runs"
            await pilot.press("4")
            await settle(pilot, lambda: app.query_one("#activity-table").row_count == 1)
            await pilot.press("q")

    asyncio.run(go())


def test_filter_typing_does_not_trigger_keys():
    from frontend.tui.views.runs import RunsView

    server = FakeServer()

    async def go():
        app = make_app(server)
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot, lambda: app.runs)
            await pilot.press("slash", "d", "q", "n")
            runs = app.query_one(RunsView)
            assert runs.filter_text == "dqn" and app.is_running
            assert runs.table.row_count == 1
            await pilot.press("escape")
            assert runs.table.row_count == 2

    asyncio.run(go())


def test_daemon_approvals_and_stop():
    server = FakeServer(approver=True)
    server.add_approval("a1")
    server.add_approval("a2")

    async def go():
        from frontend.tui.views.dialogs import ApprovalScreen, ConfirmScreen

        app = make_app(server, kind="daemon")
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot, lambda: isinstance(app.screen, ApprovalScreen))
            await pilot.press("x")  # nothing happens until y or n
            assert isinstance(app.screen, ApprovalScreen)
            await pilot.press("y")
            await settle(pilot, lambda: server.decisions == [("a1", True)])
            await settle(pilot, lambda: isinstance(app.screen, ApprovalScreen) and app.approval_open == "a2")
            await pilot.press("n")
            await settle(pilot, lambda: server.decisions == [("a1", True), ("a2", False)])
            await settle(pilot, lambda: not isinstance(app.screen, ApprovalScreen))
            await pilot.press("Q")
            assert isinstance(app.screen, ConfirmScreen)
            await pilot.press("y")
            await settle(pilot, lambda: not app.is_running)
        assert server.shutdowns == 1

    asyncio.run(go())


def test_tools_form_calls_a_tool():
    from frontend.tui.views.tools import ToolsView

    server = FakeServer()

    async def go():
        app = make_app(server)
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot, lambda: app.runs)
            await pilot.press("n")  # Runs: launch opens the form
            tools = app.query_one(ToolsView)
            await settle(pilot, lambda: tools.mode == "form" and app.focused is not None)
            assert app.query_one("#tabs").active == "tools"
            await pilot.press("enter")  # path is required
            await settle(pilot, lambda: tools.mode == "form")
            assert server.calls == [c for c in server.calls if c[0] != "launch_experiment"]
            await pilot.press(*"exp.yaml", "tab", *"1,2")
            assert app.query_one("#tabs").active == "tools"  # Tab moved to the next field
            await pilot.press("enter")
            await settle(pilot, lambda: tools.mode == "result")
            assert ("launch_experiment", {"path": "exp.yaml", "seeds": [1, 2]}) in server.calls
            await pilot.press("r")
            await settle(pilot, lambda: sum(c[0] == "launch_experiment" for c in server.calls) == 2)
            await pilot.press("h")
            assert tools.mode == "list"
            await pilot.press("q")

    asyncio.run(go())


def test_configs_read_validate_and_launch():
    from frontend.tui.views.configs import ConfigsView, experiment_name, ordered_files
    from frontend.tui.views.tools import ToolsView

    assert experiment_name("experiments/cartpole.yml") == "cartpole"
    assert ordered_files({"method": ["m.yaml"], "experiment": ["e.yaml"]}) == ["e.yaml", "m.yaml"]
    server = FakeServer()

    async def go():
        app = make_app(server)
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot, lambda: app.runs)
            await pilot.press("5")
            configs = app.query_one(ConfigsView)
            await settle(pilot, lambda: configs.files is not None and configs.shown == ("file", configs.current))
            assert configs.files[0] == "experiment/cartpole.yaml"
            await settle(pilot, lambda: ("read_file", {"path": "experiment/cartpole.yaml"}) in server.calls)
            await pilot.press("v")
            await settle(pilot, lambda: ("validate_experiment", {"path": "cartpole"}) in server.calls)
            await pilot.press("j", "j")  # method/ppo.yaml: not an experiment
            await pilot.press("v")
            assert sum(c[0] == "validate_experiment" for c in server.calls) == 1
            await pilot.press("k", "k", "L")
            tools = app.query_one(ToolsView)
            await settle(pilot, lambda: tools.mode == "form")
            assert tools.values["launch_experiment"]["path"] == "cartpole"
            assert app.query_one("#field-0").value == "cartpole"
            await pilot.press("escape", "escape", "q")

    asyncio.run(go())


def test_command_parsing():
    assert parse(":lau exp seeds=1,2").command.name == "launch"
    assert parse("f ppo").command.name == "filter" and parse("f ppo").rest == "ppo"
    assert parse("s").command is None  # show, stop, shutdown: ambiguous
    assert launch_values(["cartpole", "label=a", "seeds=1,2", "lr=3"]) == {
        "path": "cartpole", "label": "a", "seeds": "[1, 2]", "overrides": '["lr=3"]'}


def test_launcher_finds_things_by_letters_and_runs_typed_commands():
    """`:` opens a rofi-style launcher: letters in order find tabs, runs, tools and commands; a command typed with
    its arguments runs as typed, as vi's ":" line did; what was opened last comes first next time."""
    from frontend.tui.views import launcher as launcher_module
    from frontend.tui.views.launcher import LauncherScreen, Results
    from frontend.tui.views.runs import RunsView
    from frontend.tui.views.tools import ToolsView

    launcher_module.RECENT.clear()
    launcher_module.TYPED.clear()
    server = FakeServer()

    def top(app) -> str:
        results = app.screen.query_one(Results)
        return app.screen.rows[results.get_option_at_index(results.highlighted).id][0].title

    async def go():
        app = make_app(server)
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot, lambda: app.runs)
            runs = app.query_one(RunsView)
            await pilot.press("colon")
            assert isinstance(app.screen, LauncherScreen)
            await pilot.press(*"mntr")  # letters in order
            assert top(app) == "Monitor"
            await pilot.press("enter")
            assert not isinstance(app.screen, LauncherScreen)
            assert app.query_one("#tabs").active == "monitor"

            await pilot.press("colon", *"run-a")  # a run by its id
            assert top(app).startswith("run-a")
            await pilot.press("enter")
            assert app.query_one("#tabs").active == "runs" and runs.current_id == "run-a"

            await pilot.press("colon", *"cmp")
            assert top(app) == "Compare the marked runs"
            await pilot.press(*["backspace"] * 3)  # everything again
            results = app.screen.query_one(Results)
            for key, at in (("ctrl+n", 1), ("tab", 2), ("down", 3), ("ctrl+j", 4), ("ctrl+k", 3), ("ctrl+p", 2),
                            ("shift+tab", 1), ("up", 0), ("up", results.option_count - 1)):  # wraps round
                await pilot.press(key)
                assert results.highlighted == at, key
            await pilot.press("escape")
            assert not isinstance(app.screen, LauncherScreen)

            # Typed commands, as before
            await pilot.press("colon", *"f dqn", "enter")
            assert runs.table.row_count == 1
            await pilot.press("colon", *"filter", "enter")
            assert runs.table.row_count == 2
            await pilot.press("colon", *"tab mon", "enter")
            assert app.query_one("#tabs").active == "monitor"
            await pilot.press("colon", *"launch cartpole seeds=3")
            assert top(app) == ":launch cartpole seeds=3"
            await pilot.press("enter")
            tools = app.query_one(ToolsView)
            await settle(pilot, lambda: tools.mode == "result")
            assert ("launch_experiment", {"path": "cartpole", "seeds": [3]}) in server.calls

            # Nothing typed: the most recent first, the typed command among them
            await pilot.press("colon")
            assert top(app) == ":launch cartpole seeds=3"
            await pilot.press("colon")  # inside, ":" is typed: a leading ":" reads as before
            assert top(app) == ":launch cartpole seeds=3"
            await pilot.press("ctrl+space")  # Ctrl+Space opens it and closes it again, as in the window
            assert not isinstance(app.screen, LauncherScreen)
            await pilot.press("ctrl+space")
            assert isinstance(app.screen, LauncherScreen)
            await pilot.press("escape")
            await pilot.press("colon", *"nonsense")
            assert app.screen.query_one(Results).option_count == 0
            await pilot.press("escape", "colon", *"q", "enter")
            await settle(pilot, lambda: not app.is_running)

    asyncio.run(go())


def test_figures_pane_and_png_plot(monkeypatch, tmp_path):
    from frontend.tui.views import runs as runs_module
    from frontend.tui.views.runs import FigureList, RunsView

    opened = []
    monkeypatch.setattr(runs_module, "open_file", opened.append)
    monkeypatch.setattr(runs_module, "save_images", lambda content, label: [tmp_path / "plot.png"])
    server = FakeServer()

    async def go():
        app = make_app(server)
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot, lambda: app.runs)
            await pilot.press("f")
            figures = app.query_one(FigureList)
            await settle(pilot, lambda: figures.option_count == 1)
            await pilot.press("enter")  # into the figures
            assert app.focused is figures
            await pilot.press("enter")
            assert opened == [Path("/ws/results/figs/reward.png")]
            await pilot.press("escape")
            assert app.focused is app.query_one(RunsView).table
            await pilot.press("P")
            await settle(pilot, lambda: len(opened) == 2)
            assert ("plot_metrics", {"run_ids": ["run-b"]}) in server.calls
            await pilot.press("O")
            assert opened[-1] == tmp_path / "plot.png" and len(opened) == 3

    asyncio.run(go())


def test_every_pane_is_reachable_by_keyboard():
    """Step into each detail pane with Enter or l, use it with keys only, and step back with Esc or h."""
    from frontend.tui.views.configs import ConfigsView
    from frontend.tui.views.keys import DetailScroll
    from frontend.tui.views.runs import MetricsTable, Plot, RunsView

    server = FakeServer()
    server.add_call("get_run_logs")

    async def go():
        app = make_app(server)
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot, lambda: app.runs)
            runs = app.query_one(RunsView)
            metrics = app.query_one(MetricsTable)
            await settle(pilot, lambda: metrics.row_count == 3)
            await pilot.press("enter")  # into the metrics
            assert app.focused is metrics
            await pilot.press("j", "enter")  # plot the second metric (by section, as the Monitor: eval, train, losses)
            plot = app.query_one(Plot)
            assert app.focused is plot and runs.pane == "plot"
            await settle(pilot, lambda: runs.metric == "train/reward")
            await pilot.press("j")  # the plot chooses the next metric, in the table's order
            await settle(pilot, lambda: runs.metric == "losses/total_loss")
            await pilot.press("e", "b")
            assert runs.split_seeds and not runs.band
            await pilot.press("escape")
            assert app.focused is runs.table
            await pilot.press("o", "l")  # the output pane scrolls with the keyboard
            assert isinstance(app.focused, DetailScroll) and app.focused.id == "runs-detail"
            await pilot.press("h")
            assert app.focused is runs.table

            await pilot.press("4")
            await settle(pilot, lambda: app.query_one("#activity-table").row_count == 1)
            await pilot.press("enter")
            assert app.focused.id == "activity-detail"
            await pilot.press("escape")
            assert app.focused.id == "activity-table"

            await pilot.press("5")
            configs = app.query_one(ConfigsView)
            await settle(pilot, lambda: configs.files is not None)
            await pilot.press("l")
            assert app.focused.id == "configs-file"
            await pilot.press("h")
            assert app.focused.id == "configs-list"

            await pilot.press("question_mark")
            from frontend.tui.views.dialogs import HelpScreen
            assert isinstance(app.screen, HelpScreen)
            await pilot.press("j", "G", "escape")
            assert not isinstance(app.screen, HelpScreen)

    asyncio.run(go())


def test_offline_keys_reach_the_app(monkeypatch):
    """With no server, d starts the daemon: the hidden command line must not take the start-up focus."""
    from pathlib import Path

    from frontend.tui import launcher
    from frontend.tui.app import ThetaApp

    started = []

    def fake_launch(workspace, kind, command=None):
        started.append(kind)
        return launcher.Launched(kind, 1, ["theta-daemon"], Path("/tmp/theta-daemon.log"))

    async def never(*_args, **_kwargs):
        await asyncio.sleep(60)

    monkeypatch.setattr(launcher, "launch", fake_launch)
    monkeypatch.setattr(launcher, "wait_for_server", never)

    async def go():
        app = ThetaApp(Path("/ws"), find=lambda **_: [])
        app.animation_level = "none"
        async with app.run_test(size=(100, 30)) as pilot:
            await settle(pilot, lambda: app.phase == "offline")
            assert app.focused is None
            await pilot.press("d")
            await settle(pilot, lambda: started == ["daemon"] and app.phase == "launching")
            await pilot.press("q")

    asyncio.run(go())


def test_monitor_live_refresh_does_not_relayout_or_cover_the_view(monkeypatch):
    """A live tick redraws only the charts and cards that changed: no screen layout pass, and never Textual's
    loading overlay (an attribute called `loading` on a widget is that overlay, and made the Monitor flicker)."""
    from textual.screen import Screen
    from textual.widgets import LoadingIndicator

    import frontend.tui.views.monitor as monitor_mod

    monkeypatch.setattr(monitor_mod, "LIVE_SECONDS", 0.2)
    server = FakeServer()
    layouts = []
    original = Screen._refresh_layout

    def counting(self, *args, **kwargs):
        layouts.append(1)
        return original(self, *args, **kwargs)

    async def go():
        app = make_app(server)
        async with app.run_test(size=(160, 50)) as pilot:
            await settle(pilot, lambda: app.phase == "online" and app.runs)
            await pilot.press("2")
            await settle(pilot, lambda: len(app.query(monitor_mod.MetricBox)) == 3)
            await pilot.pause(0.5)
            monkeypatch.setattr(Screen, "_refresh_layout", counting)
            fetched = sum(1 for name, _ in server.calls if name == "get_metric_series")
            await pilot.pause(1.0)
            assert sum(1 for name, _ in server.calls if name == "get_metric_series") > fetched  # it did refresh
            assert not app.query(LoadingIndicator)
            assert layouts == []
            await pilot.press("q")

    asyncio.run(go())


def test_highlighted_option_drops_its_colours_so_it_reads_on_the_cursor():
    """A light cursor under a cyan name or dimmed description was unreadable: the highlighted option shows its
    prompt without colours (bold kept), and an option gets its colours back when the cursor moves on."""
    from rich.style import Style
    from rich.text import Text
    from textual.app import App
    from textual.widgets.option_list import Option

    from frontend.tui.widgets import LegibleHighlight as ToolList

    def prompt(name):
        return Text.assemble((name, "bold cyan"), (" does a thing", "dim"))

    def parsed(style):
        return Style.parse(style) if isinstance(style, str) else style

    def colors(text):
        styles = [parsed(text.style), *(parsed(span.style) for span in text.spans)]
        return [s for s in styles if s.color or s.dim]

    class Host(App):
        def compose(self):
            yield ToolList(*(Option(prompt(n), id=n) for n in ("alpha", "beta", "gamma")))

    async def go():
        app = Host()
        async with app.run_test() as pilot:
            options = app.query_one(ToolList)
            options.focus()
            options.highlighted = 0
            await pilot.pause()
            assert not colors(options.get_option("alpha").prompt)
            assert any(parsed(span.style).bold for span in options.get_option("alpha").prompt.spans)
            assert colors(options.get_option("beta").prompt)
            await pilot.press("down")
            assert colors(options.get_option("alpha").prompt)  # restored once the cursor moved on
            assert not colors(options.get_option("beta").prompt)

    asyncio.run(go())


def test_light_background_is_detected_from_flags_env_terminal_reply_then_colorfgbg():
    from frontend.tui.look import colorfgbg_light, detect_charset, detect_light, parse_background_reply

    white, black = (lambda: (1.0, 1.0, 1.0)), (lambda: (0.0, 0.0, 0.0))
    assert detect_light({"THETA_TUI_BACKGROUND": "light"}, query=black) is True  # the variable wins
    assert detect_light({"THETA_TUI_BACKGROUND": "dark"}, query=white) is False
    assert detect_light({}, query=white) is True  # then the terminal's own answer
    assert detect_light({"COLORFGBG": "0;15"}, query=lambda: None) is True  # then COLORFGBG
    assert detect_light({"COLORFGBG": "15;0"}, query=lambda: None) is False
    assert detect_light({}, query=lambda: None) is False  # dark when nothing says otherwise
    assert colorfgbg_light("0;default;15") and not colorfgbg_light("garbage")
    assert parse_background_reply(b"\x1b]11;rgb:ffff/ffff/ffff\x07\x1b[?64;1c") == (1.0, 1.0, 1.0)
    assert parse_background_reply(b"\x1b]11;rgb:00/00/00\x1b\\") == (0.0, 0.0, 0.0)
    assert parse_background_reply(b"\x1b[?1;2c") is None  # a terminal that only answered DA1
    assert detect_charset({"XTERM_VERSION": "XTerm(398)"}) == "blocks"
    assert detect_charset({"XTERM_VERSION": "XTerm(398)", "THETA_TUI_CHARSET": "braille"}) == "braille"
    assert detect_charset({}) == "braille"


def test_darker_on_light_swaps_unreadable_foregrounds_but_not_text_on_its_own_background():
    from rich.color import Color
    from rich.segment import Segment
    from rich.style import Style

    from frontend.tui.look import DarkerOnLight

    out = DarkerOnLight().apply([
        Segment("warn", Style.parse("bold yellow")),
        Segment("cursor", Style.parse("bright_white on blue")),
        Segment("plain", Style.parse("blue")),
        Segment("gray", Style.parse("grey50")),
        Segment("none", None),
    ], None)
    assert out[0].style.color == Color.from_ansi(130) and out[0].style.bold
    assert out[1].style == Style.parse("bright_white on blue")  # chosen to read on its own background
    assert out[2].style == Style.parse("blue")  # already reads on white
    assert out[3].style == Style.parse("grey50")
    assert out[4].style is None


def test_charts_draw_in_blocks_or_ascii_for_fonts_without_braille(monkeypatch):
    from frontend.tui.chart import ASCII, QUADRANTS, Line, render_chart
    from frontend.tui.fmt import sparkline
    from frontend.tui.look import LOOK

    line = Line(list(range(50)), [i * i for i in range(50)])
    for charset, allowed in (("blocks", set(QUADRANTS)), ("ascii", set(ASCII)), ("braille", None)):
        monkeypatch.setattr(LOOK, "charset", charset)
        chart = render_chart([line], 30, 8, bare=True, label_width=0)
        drawn = {ch for row in chart.rows for ch in row.plain} - {" "}
        assert drawn, charset
        if allowed is None:
            assert all(0x2800 <= ord(ch) <= 0x28FF for ch in drawn)
        else:
            assert drawn <= allowed and not any(0x2800 <= ord(ch) <= 0x28FF for ch in drawn)
    monkeypatch.setattr(LOOK, "charset", "ascii")
    assert set(sparkline([1, 2, 3, 4, 5], 5)) <= set("_.-=^")


def test_tool_descriptions_wrap_beside_the_name_not_under_it():
    """Each row is a grid: a long description wraps in its own column, indented past the tool's name, and the
    highlighted row gets a colourless grid of its own."""
    from rich.console import Console
    from textual.app import App

    from frontend.tui.views.tools import ToolList, tool_prompt

    tools = [{"name": "list_runs", "description": "word " * 40},
             {"name": "edit_file", "description": "Replace a snippet.", "annotations": {"readOnlyHint": False}}]
    lines = Console(width=60, color_system=None).render_lines(tool_prompt(tools[0], 14), pad=False)
    text = ["".join(seg.text for seg in line) for line in lines]
    assert len(text) > 1 and text[0].startswith("list_runs")
    assert all(line.startswith(" " * 14) for line in text[1:])  # continuation lines start under the description

    class Host(App):
        def compose(self):
            yield ToolList(tools, 14)

    async def go():
        async with Host().run_test() as pilot:
            options = pilot.app.query_one(ToolList)
            options.highlighted = 1
            await pilot.pause()
            name = options.get_option("edit_file").prompt.columns[0]._cells[0]
            assert "yellow" not in str(name.style) and "cyan" not in str(name.style)
            await pilot.press("k")
            name = options.get_option("edit_file").prompt.columns[0]._cells[0]
            assert str(name.style) in ("bold yellow", "bold cyan")  # its colours are back

    asyncio.run(go())


def test_help_descriptions_wrap_in_their_own_column():
    """A description too long for the help dialog continues under the description, not under the keys."""
    from rich.console import Console

    from frontend.tui.views.dialogs import KEY_WIDTH, help_renderable

    console = Console(width=80, record=True)
    console.print(help_renderable())
    text = console.export_text()
    lines = text.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("  :  ctrl+space"))
    assert lines[at].index("the launcher") == 2 + KEY_WIDTH
    assert lines[at + 1].startswith(" " * (2 + KEY_WIDTH)) and lines[at + 1].strip()  # wrapped in its column
    assert "tab, shift+tab next" in text  # a key filling its column keeps one space
    assert not any(line.startswith("shows a bar") for line in lines)  # the intro is one paragraph
    # one key and its description per line: a second pair padded into the description reads as a hole in it
    import re

    from frontend.tui.views.dialogs import HELP
    assert not [line for line in HELP.splitlines() if line.startswith("  ") and line[2:3] != " "
                and re.search(r"\S {3,}\S", line[2 + KEY_WIDTH:])]


def test_primary_metric_prefers_an_evaluation_reward():
    names = ["train/episode_reward", "eval/mean_reward", "losses/value_loss"]
    assert primary_metric(names) == "eval/mean_reward"
    assert primary_metric(["sac: train/episode_reward", "sac: eval/mean_reward"]) == "sac: eval/mean_reward"
    assert primary_metric(["train/episode_reward", "eval/loss"]) == "train/episode_reward"  # a reward still first
    assert primary_metric(["train/accuracy", "eval/accuracy", "train/loss"]) == "eval/accuracy"


def test_metric_rows_merge_seeds_by_section_and_split_on_request():
    from frontend.tui.series import metric_rows
    from tests.tui_fake_server import curve

    run = {"run_id": "r", "metrics": {f"ppo · seed {s}: {m}": curve(10, s) for s in (1, 2, 10)
                                      for m in ("losses/value_loss", "eval/reward", "train/reward")}}
    rows = metric_rows(run)
    assert [(r.section, r.key) for r in rows] == [("eval", "eval/reward"), ("train", "train/reward"),
                                                  ("losses", "losses/value_loss")]
    assert rows[0].data["seeds"] == 3 and rows[0].data["std"] is not None
    split = metric_rows(run, split=True)
    assert [r.label for r in split[:4]] == ["Episode reward", "seed 1", "seed 2", "seed 10"]  # seeds in number order
    assert {r.plot for r in split} == {r.key for r in rows}  # a seed's row plots its metric


def test_monitor_sections_flow_on_in_one_grid():
    from frontend.tui.views.monitor import grid_layout

    groups = [("eval", ["e"]), ("train", ["t1", "t2", "t3"]), ("losses", ["l1", "l2"])]
    rows = grid_layout(groups, 3)
    assert [[(g, m, start) for g, m, start, _ in row] for row in rows] == [
        [("eval", ("e",), True), ("train", ("t1", "t2"), True)],
        [("train", ("t3",), False), ("losses", ("l1", "l2"), True)],
    ]
    assert all(sum(len(m) for _, m, _, _ in row) == 3 for row in rows)  # no row left part empty


def test_runs_metrics_table_shows_seeds_as_one_row_with_their_spread():
    from frontend.tui.views.runs import MetricsTable, RunsView
    from tests.tui_fake_server import curve

    server = FakeServer()
    server.metrics["run-b"] = {f"ppo · seed {s}: {m}": curve(20, s) for s in (1, 2, 3)
                               for m in ("eval/reward", "losses/total_loss")}

    async def go():
        app = make_app(server)
        async with app.run_test(size=(140, 40)) as pilot:
            await settle(pilot, lambda: app.runs)
            runs = app.query_one(RunsView)
            table = app.query_one(MetricsTable)
            await settle(pilot, lambda: table.row_count == 2)
            first = [str(c) for c in table.get_row_at(0)]
            assert first[:2] == ["eval", "Episode reward"] and "±" in first[2] and first[5] == "20 × 3"
            await pilot.press("enter", "j")  # into the table, onto the loss
            await pilot.press("e")  # each seed under its metric; the cursor stays on the loss
            await settle(pilot, lambda: table.row_count == 8)
            assert table.coordinate_to_cell_key((table.cursor_row, 0)).row_key.value == "losses/total_loss"
            await pilot.press("j", "enter")  # a seed's row plots its metric
            await settle(pilot, lambda: runs.pane == "plot" and runs.metric == "losses/total_loss")

    asyncio.run(go())


def test_run_cells_show_the_id_with_its_label_and_how_long_a_pending_run_has_gone():
    from frontend.tui.views.runs import run_cell, status_cell

    assert run_cell({"id": "a1b2c3", "label": "lr=3e-4"}).plain == "a1b2c3  lr=3e-4"
    assert run_cell({"id": "a1b2c3"}).plain == "a1b2c3"
    from datetime import datetime, timedelta

    started = (datetime.now() - timedelta(minutes=5)).isoformat(timespec="seconds")
    running = status_cell({"status": "running", "started": started}).plain
    assert running.startswith("running · ") and "min" in running
    assert status_cell({"status": "completed", "started": "2026-11-16T10:00:00"}).plain == "completed"


def test_spread_has_the_values_precision():
    from frontend.tui.fmt import with_spread

    assert with_spread({"last": 171.1, "std": 0.0}, ".4g") == "171.1 ± 0.0"
    assert with_spread({"last": 1.034, "std": 0.01234}, ".4g") == "1.034 ± 0.012"
    assert with_spread({"last": 137.0, "std": 0}, ".1f") == "137.0 ± 0.0"
    assert with_spread({"last": 200, "std": 3.4}, ".4g") == "200 ± 3"
    assert with_spread({"last": 123456.0, "std": 3400.0}, ".3g") == "1.23e+05 ± 3.4e+03"
    assert with_spread({"last": 5.0}, ".4g") == "5"


def test_the_plot_lists_the_metrics_beside_it_and_p_plots_the_one_under_the_cursor():
    from frontend.tui.views.runs import MetricPicker, MetricsTable, Plot, RunsView

    server = FakeServer()

    async def go():
        app = make_app(server)
        async with app.run_test(size=(140, 40)) as pilot:
            await settle(pilot, lambda: app.runs)
            runs = app.query_one(RunsView)
            table = app.query_one(MetricsTable)
            await settle(pilot, lambda: table.row_count == 3)
            await pilot.press("enter", "j", "j", "p")  # the third metric (losses), then p
            picker = app.query_one(MetricPicker)
            await settle(pilot, lambda: runs.pane == "plot" and picker.option_count > 0)
            assert runs.metric == "losses/total_loss"
            assert picker.display and app.query_one(Plot).display
            assert picker.get_option_at_index(picker.highlighted).id == "losses/total_loss"
            # sections as headings, metrics in the table's order
            assert [o.id for o in picker._options] == [None, "eval/reward", None, "train/reward", None,
                                                       "losses/total_loss"]
            plot = app.query_one(Plot)
            plot.focus()
            await pilot.press("h")  # into the list beside the plot
            assert app.focused is picker
            await pilot.press("k")  # moving in the list plots that metric
            await settle(pilot, lambda: runs.metric == "train/reward")
            await pilot.press("l")
            assert app.focused is plot
            await pilot.press("escape")
            assert app.focused is runs.table

    asyncio.run(go())


def test_the_default_workspace_is_the_one_at_or_above_here_else_the_windows_last(tmp_path, monkeypatch):
    from frontend.tui.discovery import default_workspace
    from src.app.workspace import create_identity
    inside = tmp_path / "experiments" / "g"
    inside.mkdir(parents=True)  # tmp_path is a workspace (tests/conftest.py)
    assert default_workspace(env={}, cwd=inside, last=lambda: None) == tmp_path.resolve()
    assert default_workspace(env={"THETA_WORKSPACE": str(inside)}, cwd=inside) == inside.resolve()
    elsewhere = tmp_path.parent / f"{tmp_path.name}-plain"
    elsewhere.mkdir()
    last = tmp_path.parent / f"{tmp_path.name}-last"
    create_identity(last)
    assert default_workspace(env={}, cwd=elsewhere, last=lambda: last) == last
    assert default_workspace(env={}, cwd=elsewhere, last=lambda: None) == elsewhere.resolve()
