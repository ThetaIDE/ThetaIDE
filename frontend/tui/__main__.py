"""theta-tui: a terminal dashboard for ThetaIDE's MCP server.

    python -m frontend.tui [options]
    python -m frontend.tui call <tool> [json-arguments]   call one tool and print its result
    python -m frontend.tui stop                           stop the daemon serving the workspace (runs keep training)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from .client import McpClient, McpError
from .discovery import candidates, default_workspace
from .launcher import stop_daemon

EPILOG = """\
Inside, ? lists every key.

The server is found from --url/--token, THETA_MCP_URL/THETA_MCP_TOKEN (set in ThetaIDE's terminals), the file a
running ThetaIDE writes for its workspace, or the fixed address (Settings → "Keep the same address")."""


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="theta-tui", description="A terminal dashboard for ThetaIDE's MCP server.",
                                epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", nargs="?", choices=["call", "stop"], help="call a tool, or stop the daemon")
    p.add_argument("args", nargs="*", help="call: <tool> [json-arguments]")
    p.add_argument("--workspace", type=Path, help="the ThetaIDE workspace (default: as ThetaIDE picks it from here)")
    p.add_argument("--url", help="the server's address, e.g. http://127.0.0.1:47321/mcp")
    p.add_argument("--token", help="the server's token (with --url)")
    p.add_argument("--launch", action="store_true", help="start the ThetaIDE daemon if no server is running")
    p.add_argument("--launch-window", action="store_true", help="start the ThetaIDE window with its server instead")
    p.add_argument("--ide-command", help="how to start the window (default: THETA_IDE_COMMAND, else this "
                                         "checkout's python -m frontend)")
    p.add_argument("--no-bell", action="store_true", help="don't ring the bell when a run finishes or fails")
    background = p.add_mutually_exclusive_group()
    background.add_argument("--light", action="store_const", const=True, dest="light",
                            help="colours for a light terminal background (default: THETA_TUI_BACKGROUND, else "
                                 "asked of the terminal)")
    background.add_argument("--dark", action="store_const", const=False, dest="light",
                            help="colours for a dark terminal background")
    p.add_argument("--charset", choices=["braille", "blocks", "ascii"],
                   help="how charts are drawn: braille, or blocks / ascii for fonts without braille (default: "
                        "THETA_TUI_CHARSET, else blocks in xterm and braille elsewhere)")
    return p


async def call(workspace: Path, url: str | None, token: str | None, tool: str, arguments: dict) -> int:
    """Scriptable: theta-tui call list_runs '{"limit": 5}'."""
    last = "No ThetaIDE MCP server found. Start one in ThetaIDE, or run theta-tui --launch."
    for candidate in candidates(workspace, url, token):
        client = McpClient(candidate)
        try:
            outcome = await client.call_tool(tool, arguments)
        except McpError as error:
            last = str(error)
            continue
        finally:
            await client.close()
        print(outcome.text)
        return 1 if outcome.is_error else 0
    print(last, file=sys.stderr)
    return 1


async def stop(workspace: Path) -> int:
    daemon = next((c for c in candidates(workspace) if c.kind == "daemon"), None)
    if daemon is None:
        print(f"No ThetaIDE daemon is running for {workspace}.", file=sys.stderr)
        return 1
    stopped, message = await stop_daemon(daemon)
    print(message, file=sys.stderr if not stopped else sys.stdout)
    return 0 if stopped else 1


def main(argv: list[str] | None = None) -> int:
    options = parser().parse_args(argv)
    workspace = options.workspace.resolve() if options.workspace else default_workspace()
    if options.command == "call":
        if not options.args:
            print("Usage: theta-tui call <tool> [json-arguments]", file=sys.stderr)
            return 2
        try:
            arguments = json.loads(options.args[1]) if len(options.args) > 1 else {}
        except ValueError as error:
            print(f"The arguments are not JSON: {error}", file=sys.stderr)
            return 2
        return asyncio.run(call(workspace, options.url, options.token, options.args[0], arguments))
    if options.command == "stop":
        return asyncio.run(stop(workspace))
    if not sys.stdin.isatty():
        print("theta-tui needs an interactive terminal. Use `theta-tui call <tool>` from scripts.", file=sys.stderr)
        return 2

    from .app import ThetaApp  # Textual loads only for the interactive dashboard
    from .look import configure

    configure(light=options.light, charset=options.charset)  # before the app: it asks the terminal directly
    app = ThetaApp(workspace, options.url, options.token,
                   launch="window" if options.launch_window else "daemon" if options.launch else None,
                   ide_command=options.ide_command, bell=not options.no_bell)
    message = app.run()
    if message:
        print(message, file=sys.stderr)
    return app.return_code or 0


if __name__ == "__main__":
    sys.exit(main())
