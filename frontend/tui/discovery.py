"""Finding a ThetaIDE MCP server, most specific first:

1. --url and --token given on the command line;
2. THETA_MCP_URL / THETA_MCP_TOKEN, which ThetaIDE exports to the terminals it opens;
3. the file a running server writes for its workspace (<config>/thetaide/servers/<id>.json, private);
4. the fixed address (Settings → "Keep the same address"): port 47321 and the token in <config>/thetaide/mcp_token.

The files mirror plugins/theta_mcp/project_config.py, which is an installed plugin and may be missing, so this
module reads them itself.
"""
from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .client import Endpoint

FIXED_PORT = 47321
UNREACHABLE_URL = "http://127.0.0.1:9/mcp"
REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Candidate(Endpoint):
    source: str = "command line"  # "command line" | "environment" | "running ThetaIDE" | "fixed address"
    workspace: str | None = None
    pid: int | None = None
    # What serves it: the daemon (approvals happen here) or a window (they happen in its dialogs).
    kind: str | None = None


def config_dir(env: Mapping[str, str] | None = None, platform: str = sys.platform, home: Path | None = None) -> Path:
    env = os.environ if env is None else env
    home = home or Path.home()
    if platform == "win32":
        base = env.get("APPDATA") or str(home / "AppData" / "Roaming")
    else:
        base = env.get("XDG_CONFIG_HOME") or str(home / ".config")
    return Path(base) / "thetaide"


def is_workspace(folder: Path) -> bool:
    from src.app.workspace import WorkspacePaths
    return WorkspacePaths.is_workspace(folder)


def last_window_workspace() -> Path | None:
    """The workspace the ThetaIDE window opened last (its recent-workspaces list), if Qt is installed."""
    try:
        from PyQt6.QtCore import QSettings
    except ImportError:
        return None
    settings = QSettings("ThetaIDE", "ThetaIDE")
    saved = [Path(p) for p in settings.value("workspaces/recent", [], type=list) or [] if isinstance(p, str)]
    return saved[0] if saved and is_workspace(saved[0]) else None


def default_workspace(env: Mapping[str, str] | None = None, cwd: Path | None = None,
                      last: Callable[[], Path | None] = last_window_workspace) -> Path:
    """The workspace ThetaIDE would open from here: THETA_WORKSPACE, else the workspace at or above this folder
    (as WorkspacePaths.for_process decides), else the one the window opened last, else this folder."""
    env = os.environ if env is None else env
    cwd = (cwd or Path.cwd()).resolve()
    if env.get("THETA_WORKSPACE"):
        return Path(env["THETA_WORKSPACE"]).resolve()
    for folder in (cwd, *cwd.parents):
        if is_workspace(folder):
            return folder
    return last() or cwd


def is_alive(pid: object) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if hasattr(os, "WNOHANG"):  # POSIX
        # A daemon this process started (--launch, d) stays a zombie after it exits until reaped.
        try:
            if os.waitpid(pid, os.WNOHANG)[0] == pid:
                return False
        except ChildProcessError:
            pass  # not our child
        except OSError:
            pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # alive, owned by someone else
    except OSError:
        return False
    return True


def running_servers(folder: Path | None = None, alive: Callable[[object], bool] = is_alive) -> list[dict]:
    """Servers announced by running ThetaIDE processes (stale files from crashed ones are skipped)."""
    folder = (folder or config_dir()) / "servers"
    try:
        paths = sorted(folder.glob("*.json"))
    except OSError:
        return []
    servers = []
    for path in paths:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # half-written or foreign
        if (isinstance(record, dict) and isinstance(record.get("url"), str) and isinstance(record.get("token"), str)
                and isinstance(record.get("workspace"), str) and alive(record.get("pid"))):
            servers.append(record)
    return servers


def _canonical(path: str | Path) -> str:
    try:
        return str(Path(path).resolve())
    except OSError:
        return str(Path(path).absolute())


def candidates(workspace: str | Path | None = None, url: str | None = None, token: str | None = None,
               env: Mapping[str, str] | None = None, folder: Path | None = None,
               alive: Callable[[object], bool] = is_alive) -> list[Candidate]:
    """Every server worth trying, best first."""
    env = os.environ if env is None else env
    # `env` only says which THETA_MCP_* variables to trust; the config folder always follows this process.
    folder = folder or config_dir()
    found: list[Candidate] = []

    def add(candidate: Candidate) -> None:
        if not any(c.url == candidate.url and c.token == candidate.token for c in found):
            found.append(candidate)

    if url and token:
        add(Candidate(url, token, source="command line"))
    if env.get("THETA_MCP_URL") and env.get("THETA_MCP_TOKEN") and env["THETA_MCP_URL"] != UNREACHABLE_URL:
        add(Candidate(env["THETA_MCP_URL"], env["THETA_MCP_TOKEN"], source="environment"))

    servers = running_servers(folder, alive)
    if workspace is not None:
        wanted = _canonical(workspace)
        servers = [s for s in servers if _canonical(s["workspace"]) == wanted]
    # The daemon first: it is the one that keeps serving while windows come and go.
    for server in sorted(servers, key=lambda s: s.get("kind") != "daemon"):
        add(Candidate(server["url"], server["token"], server.get("approver_token"), source="running ThetaIDE",
                      workspace=server["workspace"], pid=server.get("pid"),
                      kind="daemon" if server.get("kind") == "daemon" else "window"))

    try:
        fixed = (folder / "mcp_token").read_text(encoding="utf-8").strip()
    except OSError:
        fixed = ""
    if len(fixed) >= 32:
        add(Candidate(f"http://127.0.0.1:{FIXED_PORT}/mcp", fixed, source="fixed address"))
    return found
