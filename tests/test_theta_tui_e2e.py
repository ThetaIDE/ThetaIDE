"""The Textual TUI's client against a real ThetaIDE daemon (python -m frontend.daemon) with the installed Theta MCP
plugin.

The daemon runs in a temporary workspace with a temporary HOME on a free port (--port 0), so it never touches the
user's agent configs, the fixed address or a running daemon. Skipped when the plugin is not installed.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("httpx")

from frontend.tui.client import McpClient  # noqa: E402
from frontend.tui.discovery import candidates  # noqa: E402
from frontend.tui.launcher import stop_daemon  # noqa: E402
from frontend.tui.runs import list_all  # noqa: E402
from frontend.tui.series import SeriesSource, combine_seeds  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "src/plugins/app/installed/theta_mcp"

pytestmark = [pytest.mark.slow, pytest.mark.skipif(not PLUGIN.exists(), reason="Theta MCP plugin not installed")]


def seed_run(paths, run_id: str, label: str, rewards: tuple[int, int]) -> None:
    """A finished two-seed PPO job, laid out as the pipeline and the IDE leave it."""
    experiment_id = f"cartpole-{label}/0000-1115"
    root = paths.root
    logs = f"{paths.results_relative}/logs/g/{experiment_id}"  # workspace-relative, as the execution manifest records it
    for i, reward in enumerate(rewards):
        version = root / logs / "ppo" / f"seed_{i + 1}"
        version.mkdir(parents=True)
        rows = [f"{s * 1000},{reward * s / 3},{1 - s / 10}" for s in range(4)]
        (version / "metrics.csv").write_text("\n".join(["step,eval/reward,losses/value_loss", *rows]) + "\n")
    execution = paths.results / "executions/g" / experiment_id / "exec1"
    execution.mkdir(parents=True)
    (execution / "manifest.json").write_text(json.dumps({"runs": [
        {"method": "ppo", "training_seed": i + 1, "status": "completed", "logs": logs, "agent": "ppo",
         "version": f"seed_{i + 1}"} for i in range(len(rewards))]}))
    record = {
        "id": run_id, "created": "2026-11-15T00:00:00+00:00", "status": "completed", "simulated": False, "notes": "",
        "label": label, "overrides": ["++variability.training_seeds=[1,2]"],
        "config": {"name": "cartpole", "env": "CartPole-v1", "method_name": "ppo", "seed": 1},
        "backend": {"group": "g", "experiment_id": experiment_id, "experiment": "g/cartpole"}, "metrics": [],
    }
    folder = paths.history / run_id
    folder.mkdir(parents=True)
    (folder / "record.json").write_text(json.dumps(record))


@pytest.fixture(scope="module")
def daemon(tmp_path_factory):
    root = tmp_path_factory.mktemp("theta-tui-e2e")
    home = root / "home"
    home.mkdir()
    # A workspace has an identity, and installed plugins live in the app's store .
    from src.app.workspace import WorkspacePaths, create_identity
    create_identity(root)
    store = root / "store"
    paths = WorkspacePaths(root, store=store)
    shutil.copytree(PLUGIN, paths.installed_app / "theta_mcp")
    seed_run(paths, "aaaa000001", "low", (40, 60))
    seed_run(paths, "bbbb000002", "high", (300, 320))
    config = home / ".config"
    env = {**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(config), "QT_QPA_PLATFORM": "offscreen",
           "THETA_STORE": str(store)}
    env.pop("THETA_MCP_URL", None)
    env.pop("THETA_MCP_TOKEN", None)
    log = open(root / "daemon.log", "wb")
    process = subprocess.Popen([sys.executable, "-m", "frontend.daemon", "--workspace", str(root), "--port", "0"],
                               cwd=REPO, env=env, stdout=log, stderr=log)
    folder = config / "thetaide"
    deadline = time.monotonic() + 90
    found = []
    while time.monotonic() < deadline and process.poll() is None:
        found = [c for c in candidates(root, env={}, folder=folder) if c.kind == "daemon"]
        if found:
            break
        time.sleep(0.2)
    if not found:
        process.kill()
        pytest.fail("The daemon did not start:\n" + (root / "daemon.log").read_text(errors="replace")[-3000:])
    yield found[0], process
    if process.poll() is None:
        process.terminate()  # this test's own daemon only
        process.wait(20)
    log.close()


def test_runs_series_and_activity(daemon):
    candidate, _ = daemon

    async def go():
        client = McpClient(candidate)
        try:
            runs, total, partial = await list_all(client)
            assert total == 2 and not partial
            low = next(r for r in runs if r["id"] == "aaaa000001")
            assert low["seeds"] == [1, 2]

            data = await SeriesSource(client).load(["aaaa000001"], 50, every=True)
            assert sorted(data[0]["metrics"]) == ["ppo · seed 1: eval/reward", "ppo · seed 1: losses/value_loss",
                                                  "ppo · seed 2: eval/reward", "ppo · seed 2: losses/value_loss"]
            reward = combine_seeds(data[0])["metrics"]["eval/reward"]
            assert reward["seeds"] == 2 and reward["last"] == pytest.approx(50)

            page = await client.activity(0, 0)
            calls = [e for e in page["events"] if e["kind"] == "call_finished" and e.get("tool") == "list_runs"]
            assert calls and calls[-1]["client"] == "ThetaIDE TUI"
            detail = await client.call_detail(calls[-1]["call"])
            assert detail is None or detail["tool"] == "list_runs"
        finally:
            await client.close()

    asyncio.run(go())


def test_app_against_the_daemon(daemon):
    pytest.importorskip("textual")
    from frontend.tui.app import ThetaApp
    from frontend.tui.views.configs import ConfigsView
    from frontend.tui.views.monitor import MetricBox
    from frontend.tui.views.runs import RunsView

    candidate, _ = daemon
    workspace = Path(candidate.workspace)

    async def go():
        app = ThetaApp(workspace, bell=False, find=lambda **_: [candidate])
        app.animation_level = "none"
        async with app.run_test(size=(140, 45)) as pilot:
            for _ in range(200):
                await pilot.pause(0.05)
                if app.runs:
                    break
            runs = app.query_one(RunsView)
            assert runs.table.row_count == 2
            await pilot.press("2")
            for _ in range(200):
                await pilot.pause(0.05)
                if app.query(MetricBox):
                    break
            # Two seeds, each logging two metrics: one chart per metric, the mean of the seeds.
            assert sorted(b.metric for b in app.query(MetricBox)) == ["eval/reward", "losses/value_loss"]
            await pilot.press("5")
            configs = app.query_one(ConfigsView)
            for _ in range(200):
                await pilot.pause(0.05)
                if configs.files is not None:
                    break
            assert configs.files is not None
            await pilot.press("q")

    asyncio.run(go())


def test_stop_daemon(daemon):
    candidate, process = daemon
    stopped, message = asyncio.run(stop_daemon(candidate))
    assert stopped, message
    assert process.wait(5) is not None
