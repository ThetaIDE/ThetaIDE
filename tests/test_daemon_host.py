"""The daemon as a generic host: which plugins it serves, their own options, and stopping it by its record."""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from frontend import daemon


def package(pid, kind="headless", name=None):
    capability = SimpleNamespace(id=pid, kind=kind, entry_point="daemon.py:Server")
    return SimpleNamespace(id=pid, manifest={"name": name or pid}, capabilities=[capability])


def found(*packages):
    return daemon.headless_capabilities(SimpleNamespace(packages=list(packages)))


def test_only_plugins_with_a_headless_capability_are_found():
    assert [p.id for p, _ in found(package("mcp"), package("notes", kind="plugin"))] == ["mcp"]


def test_choose_serves_the_named_plugins_else_every_one_turned_on():
    plugins = found(package("mcp"), package("web"))
    assert [p.id for p, _ in daemon.choose(plugins, None, lambda pid: pid == "web")] == ["web"]
    assert [p.id for p, _ in daemon.choose(plugins, ["mcp"], lambda pid: False)] == ["mcp"]  # named: on or off
    with pytest.raises(RuntimeError, match="'nope'.*mcp, web"):
        daemon.choose(plugins, ["nope"], lambda pid: True)
    with pytest.raises(RuntimeError, match="turned off"):
        daemon.choose(plugins, None, lambda pid: False)
    with pytest.raises(RuntimeError, match="No installed plugin runs without a window"):
        daemon.choose([], None, lambda pid: True)


def test_plugins_add_their_own_options_and_the_host_hands_them_over(tmp_path, monkeypatch):
    """The host parses its own flags, then each chosen plugin's, and serves with them; it holds a lease on the
    plugins while it runs."""
    import src.app.components.transactions as transactions
    import src.app.core.provider_catalog as provider_catalog
    import src.app.core.provider_loader as provider_loader

    class Server:
        @staticmethod
        def add_arguments(parser):
            parser.add_argument("--port", type=int)

    leased, served = [], []
    monkeypatch.setattr(provider_catalog, "get_catalog", lambda paths: SimpleNamespace(packages=[package("mcp")]))
    monkeypatch.setattr(provider_loader, "load_capability", lambda p, c, paths=None: Server)
    monkeypatch.setattr(daemon, "plugin_enabled", lambda pid: True)
    monkeypatch.setattr(transactions, "provider_lease",
                        lambda paths, ids, purpose: leased.append(ids) or contextlib.nullcontext())
    monkeypatch.setattr(daemon, "serve", lambda workspace, options, factories: served.append((options, factories)) or 0)
    # main() points the process at the workspace through the environment: give it a copy to change.
    monkeypatch.setattr(os, "environ", {k: v for k, v in os.environ.items()
                                        if k not in ("THETA_WORKSPACE", "THETA_DATA_DIR")})

    assert daemon.main(["--workspace", str(tmp_path), "--port", "0"]) == 0
    options, factories = served[0]
    assert options.port == 0 and options.workspace == tmp_path
    assert [(p.id, f) for p, f in factories] == [("mcp", Server)]
    assert leased == [["mcp"]]
    assert os.environ["THETA_WORKSPACE"] == str(tmp_path.resolve())  # pointed at the workspace before choosing
    with pytest.raises(SystemExit):
        daemon.main(["--workspace", str(tmp_path), "--bogus"])  # an option no host or plugin knows


def test_stop_reads_the_daemons_own_record(tmp_path, monkeypatch):
    data = tmp_path / ".thetaide"
    assert daemon.stop_running(tmp_path, data, wait=0) == (False, f"No ThetaIDE daemon is running for {tmp_path}.")
    data.mkdir(exist_ok=True)  # tmp_path is a workspace, so it may have its state folder already
    record = data / daemon.RECORD
    record.write_text(json.dumps({"pid": 999_999_999}))
    killed = []

    def kill(pid, sig):
        killed.append((pid, sig))
        raise ProcessLookupError

    monkeypatch.setattr(daemon.os, "kill", kill)
    stopped, message = daemon.stop_running(tmp_path, data, wait=0)
    assert stopped and "already exited" in message
    assert not record.exists()  # a dead daemon's record is cleared
    assert killed[0][0] == 999_999_999


def test_stopping_needs_no_qt():
    import subprocess
    import sys

    code = ("import sys; from frontend import daemon; from pathlib import Path; "
            "daemon.stop_running(Path('/nonexistent-ws'), Path('/nonexistent-ws/.thetaide'), wait=0); "
            "print(any(m.startswith('PyQt6') for m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=Path(__file__).parents[1])
    assert out.stdout.strip() == "False", out.stderr
