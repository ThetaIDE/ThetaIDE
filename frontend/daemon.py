"""The ThetaIDE daemon: ThetaIDE without a window, serving what its plugins add.

    python -m frontend.daemon [--workspace DIR] [--plugin ID ...] [plugin options]
    python -m frontend.daemon --stop [--workspace DIR]

It runs a HeadlessSession (runs, validation, the detached job runner: the services the window uses) and hands it to
every installed plugin that declares a `headless` capability and is turned on, or to those named with --plugin.
The Theta MCP Server plugin is one: it serves the workspace's tools to agents, whose changes wait for approval in
ThetaIDE's TUI (theta-tui). The host knows nothing of what a plugin serves; the contract is in
docs/reference/HEADLESS_PLUGINS.md.

Training belongs to the job runner, so stopping the daemon never stops a run. One daemon serves a workspace at a
time. Stop it with Ctrl+C, `--stop`, SIGTERM, or whatever a plugin offers (theta-tui's Q asks the MCP server).
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

STOP_WAIT_SECONDS = 20
HEADLESS = "headless"  # the capability kind a plugin declares to run in the daemon
RECORD = "daemon.json"  # in the IDE's data folder while a daemon runs: its process and what it serves


def record_path(workspace: Path, data_dir: Path | None = None) -> Path:
    from .launching import data_dirs

    return data_dirs(workspace, data_dir)[0] / RECORD


def stop_running(workspace: Path, data_dir: Path | None = None, *, wait: float = STOP_WAIT_SECONDS) -> tuple[bool, str]:
    """Ask the daemon serving `workspace` to stop (SIGTERM, which it handles like Ctrl+C) and wait for it to exit.
    Reads the daemon's own record, so it needs neither its plugins nor Qt. Returns (stopped, what happened)."""
    path = record_path(workspace.resolve(), data_dir)
    try:
        pid = int(json.loads(path.read_text(encoding="utf-8"))["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return False, f"No ThetaIDE daemon is running for {workspace}."
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        path.unlink(missing_ok=True)  # left behind by a daemon that died
        return True, f"The daemon (process {pid}) had already exited."
    except PermissionError:
        return False, f"Not allowed to stop process {pid}."
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True, f"Stopped the ThetaIDE daemon (process {pid}). Runs keep training."
        time.sleep(0.2)
    return False, f"The daemon (process {pid}) is still stopping after {wait:.0f} s."


def plugin_enabled(plugin_id: str) -> bool:
    """The window's plugin toggle: THETA_ENABLED_PLUGINS (set for child runs), then the user's settings.toml
    ([plugins] enabled/disabled), then the plugin's default_enabled."""
    env_state = os.environ.get("THETA_ENABLED_PLUGINS")
    if env_state is not None:
        try:
            enabled = json.loads(env_state)
        except (TypeError, json.JSONDecodeError):
            enabled = []
        return isinstance(enabled, list) and plugin_id in enabled
    import tomllib

    from src.app.user_settings import user_settings_path
    try:
        with user_settings_path().open("rb") as settings_file:
            plugins = tomllib.load(settings_file).get("plugins", {})
    except (OSError, tomllib.TOMLDecodeError):
        plugins = {}
    plugins = plugins if isinstance(plugins, dict) else {}
    if plugin_id in plugins.get("disabled", []):
        return False
    if plugin_id in plugins.get("enabled", []):
        return True
    from src.app.core.provider_catalog import get_catalog
    selected = get_catalog().resolve("plugin", plugin_id)
    return bool(selected and selected[1].metadata.get("default_enabled", False))


def headless_capabilities(catalog) -> list[tuple[Any, Any]]:
    """(package, capability) for every installed plugin that can run in the daemon."""
    return [(p, c) for p in catalog.packages for c in p.capabilities if c.kind == HEADLESS]


def choose(found: list[tuple[Any, Any]], wanted: list[str] | None,
           enabled: Callable[[str], bool]) -> list[tuple[Any, Any]]:
    """The plugins to serve: those named (by package or capability id), else every one that is turned on."""
    if wanted:
        chosen = []
        for name in wanted:
            match = [(p, c) for p, c in found if name in (p.id, c.id)]
            if not match:
                have = ", ".join(sorted({p.id for p, _ in found})) or "none"
                raise RuntimeError(f"No installed plugin called {name!r} runs without a window (those that do: {have}).")
            chosen += [m for m in match if m not in chosen]
        return chosen
    chosen = [(p, c) for p, c in found if enabled(p.id)]
    if not chosen:
        if found:
            off = ", ".join(sorted({p.id for p, _ in found}))
            raise RuntimeError(f"The plugins that run without a window are turned off ({off}). Turn one on in "
                               "ThetaIDE's settings, or name it with --plugin.")
        raise RuntimeError("No installed plugin runs without a window. Install one from the Component Hub, such as "
                           "the Theta MCP Server.")
    return chosen


def default_workspace() -> Path:
    """The process's workspace (THETA_WORKSPACE, else the workspace at or above the current folder)."""
    from src.app.workspace import NotAWorkspace, WorkspacePaths
    try:
        return WorkspacePaths.for_process().root
    except NotAWorkspace as exc:
        raise RuntimeError(f"{exc} Or name one with --workspace.") from None


def host_parser(add_help: bool = True) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m frontend.daemon", description=__doc__.split("\n\n")[0],
                                     add_help=add_help)
    parser.add_argument("--workspace", type=Path,
                        help="the workspace to serve (default: THETA_WORKSPACE, else the one at or above this folder)")
    parser.add_argument("--data-dir", type=Path, help="the IDE's data folder (default: <workspace>/.thetaide)")
    parser.add_argument("--plugin", action="append", dest="plugins", metavar="ID",
                        help="serve this plugin (repeatable; default: every installed one that is turned on)")
    parser.add_argument("--stop", action="store_true", help="stop the daemon serving the workspace, then exit")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    first, _rest = host_parser(add_help=False).parse_known_args(argv)
    if first.workspace is None:
        try:
            first.workspace = default_workspace()
        except RuntimeError as exc:
            if "-h" in argv or "--help" in argv:
                host_parser().parse_args(argv)  # the host's options only: plugins come with a workspace
            print(f"ThetaIDE daemon: {exc}", file=sys.stderr)
            return 1
    if first.stop:
        stopped, message = stop_running(first.workspace, first.data_dir)
        print(message, file=sys.stdout if stopped else sys.stderr)
        return 0 if stopped else 1

    from src.app.components.transactions import provider_lease
    from src.app.core.provider_catalog import get_catalog
    from src.app.core.provider_loader import load_capability
    from src.app.workspace import WorkspacePaths

    from .launching import data_dirs

    workspace = first.workspace.resolve()
    paths = WorkspacePaths(workspace, data_dirs(workspace, first.data_dir)[0])
    # Point this process at the workspace now, as the session will: the plugin catalog and the plugins' on/off
    # settings are read for the process's workspace.
    os.environ.update(paths.process_environment())
    try:
        chosen = choose(headless_capabilities(get_catalog(paths)), first.plugins, plugin_enabled)
    except RuntimeError as exc:
        if "-h" in argv or "--help" in argv:
            host_parser().parse_args(argv)
        print(f"ThetaIDE daemon: {exc}", file=sys.stderr)
        return 1
    # A lease keeps the Hub from replacing a plugin while the daemon runs its code.
    lease = provider_lease(paths, [p.id for p, _ in chosen],
                           purpose="used by the ThetaIDE daemon; stop the daemon before replacing it")
    lease.__enter__()
    try:
        factories = [(p, load_capability(p, c, paths=paths)) for p, c in chosen]
        parser = host_parser()
        for package, factory in factories:  # each plugin's own options, under its name in --help
            if hasattr(factory, "add_arguments"):
                factory.add_arguments(parser.add_argument_group(package.manifest.get("name") or package.id))
        options = parser.parse_args(argv)
        return serve(workspace, options, factories)
    finally:
        lease.__exit__(None, None, None)


def serve(workspace: Path, options: argparse.Namespace, factories: list[tuple[Any, Any]]) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # nothing is ever shown
    from PyQt6.QtCore import QCoreApplication, QLockFile, QTimer

    from .headless_session import HeadlessSession
    from .launching import data_dirs

    ide_data, _runs = data_dirs(workspace, options.data_dir)
    ide_data.mkdir(parents=True, exist_ok=True)
    app = QCoreApplication(sys.argv[:1])
    app.setApplicationName("ThetaIDE daemon")
    lock = QLockFile(str(ide_data / "daemon.lock"))
    if not lock.tryLock(0):
        print(f"A ThetaIDE daemon already runs for {workspace}.", file=sys.stderr)
        return 1

    def log(message: str) -> None:
        print(message, flush=True)

    session = HeadlessSession(workspace, options.data_dir)
    session.log_message.connect(log)
    asked_to_stop = threading.Event()  # a plugin may be asked to stop from its own thread: only flag it
    services: list[tuple[Any, Any]] = []
    try:
        for package, factory in factories:
            service = factory(session, workspace, ide_data, log=log, on_shutdown=asked_to_stop.set, options=options)
            service.start()
            services.append((package, service))
    except RuntimeError as exc:
        print(f"ThetaIDE daemon: {exc}", file=sys.stderr)
        for _package, service in reversed(services):
            service.stop()
        session.shutdown()
        lock.unlock()
        return 1

    record = ide_data / RECORD
    record.write_text(json.dumps({
        "pid": os.getpid(), "workspace": str(workspace), "plugins": [p.id for p, _ in services],
        "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }), encoding="utf-8")
    log(f"ThetaIDE daemon serving {workspace}")
    for package, service in services:
        log(f"  {package.manifest.get('name') or package.id}:")
        for note in getattr(service, "notes", []):
            log(f"    {note}")
    log("  Ctrl+C or `python -m frontend.daemon --stop` stops the daemon; runs keep training.")

    stopping = False

    def stop(*_args) -> None:
        nonlocal stopping
        if stopping:
            return
        stopping = True
        log("Stopping the ThetaIDE daemon…")
        for _package, service in reversed(services):
            service.stop()
        session.shutdown()
        record.unlink(missing_ok=True)
        app.quit()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    # Python handles signals between bytecodes: give it a chance while Qt waits for events.
    # The heartbeat also notices a stop a plugin was asked for, and stops on the Qt thread.
    heartbeat = QTimer()
    heartbeat.timeout.connect(lambda: stop() if asked_to_stop.is_set() else None)
    heartbeat.start(250)
    app.aboutToQuit.connect(stop)
    code = app.exec()
    lock.unlock()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
