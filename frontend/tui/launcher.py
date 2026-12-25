"""Starting a ThetaIDE server when none is running, and stopping the daemon.

The daemon is `python -m frontend.daemon`. The window gets THETA_MCP_AUTOSTART=1, which makes the Theta MCP Server
plugin start for that session only. Either one announces its server in <config>/thetaide/servers/, where we wait.
"""
from __future__ import annotations

import asyncio
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .client import McpClient
from .discovery import REPO_ROOT, Candidate, candidates, is_alive


@dataclass
class Launched:
    kind: str  # "daemon" | "window"
    pid: int | None
    command: list[str]
    log: Path


def python(root: Path = REPO_ROOT) -> str:
    """This checkout's Python (its virtualenv when there is one), else the one running the TUI."""
    venv = root / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    return str(venv) if venv.exists() else sys.executable


def daemon_command(root: Path = REPO_ROOT) -> list[str]:
    return [python(root), "-m", "frontend.daemon"]


def ide_command(env: Mapping[str, str] | None = None, root: Path = REPO_ROOT) -> list[str]:
    """How to start the window: THETA_IDE_COMMAND, else this checkout's Python."""
    env = os.environ if env is None else env
    if env.get("THETA_IDE_COMMAND"):
        return shlex.split(env["THETA_IDE_COMMAND"])
    return [python(root), "-m", "frontend"]


def launch(workspace: Path, kind: str = "daemon", command: str | None = None) -> Launched:
    base = daemon_command() if kind == "daemon" else (shlex.split(command) if command else ide_command())
    if not base:
        raise RuntimeError("No command to start ThetaIDE.")
    full = [*base, "--workspace", str(workspace)]
    log = Path(tempfile.gettempdir()) / ("thetaide-daemon.log" if kind == "daemon" else "thetaide-tui-launch.log")
    env = dict(os.environ)
    # A server from another session must not be mistaken for the new one.
    env.pop("THETA_MCP_URL", None)
    env.pop("THETA_MCP_TOKEN", None)
    if kind == "window":
        env.update(THETA_MCP_AUTOSTART="1", THETAIDE_DIRECT="1")
    with open(log, "ab") as out:
        child = subprocess.Popen(full, cwd=REPO_ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env,
                                 start_new_session=True)  # it keeps running when the TUI quits
    return Launched(kind, child.pid, full, log)


async def wait_for_server(workspace: Path, reachable: Callable[[Candidate], Awaitable[bool]],
                          timeout: float = 120.0, interval: float = 0.75) -> Candidate | None:
    """Wait until a server for `workspace` is announced and `reachable` accepts it."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for candidate in candidates(workspace, env={}):
            if candidate.source == "running ThetaIDE" and await reachable(candidate):
                return candidate
        await asyncio.sleep(interval)
    return None


async def stop_daemon(candidate: Candidate, client: McpClient | None = None, wait: float = 20.0,
                      alive: Callable[[object], bool] = is_alive) -> tuple[bool, str]:
    """Stop the daemon behind `candidate` and wait until its process is gone.

    Asks over HTTP first (POST /mcp/shutdown with the approver token); a daemon from before that endpoint gets
    SIGTERM, which it treats like Ctrl+C. Runs keep training either way: they belong to the job runner.
    """
    if candidate.kind != "daemon":
        return False, "This server belongs to a ThetaIDE window: close the window to stop it."
    own = client is None
    client = client or McpClient(candidate)
    try:
        asked = await client.shutdown()
    except Exception:  # noqa: BLE001 - it may already be going away; fall back to the signal
        asked = False
    finally:
        if own:
            await client.close()
    pid = candidate.pid
    if not asked:
        if not pid:
            return False, "The daemon offers no way to stop it from here, and its process is unknown."
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return True, f"The daemon (process {pid}) had already exited."
        except PermissionError:
            return False, f"Not allowed to stop process {pid}."
    if not pid:
        return True, "Asked the daemon to stop."
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if not alive(pid):
            return True, f"Stopped the ThetaIDE daemon (process {pid}). Runs keep training."
        await asyncio.sleep(0.2)
    return False, f"The daemon (process {pid}) is still stopping."
