"""An in-memory Theta MCP server for the Textual TUI's tests, served through httpx.MockTransport."""
from __future__ import annotations

import asyncio
import json
import math

import httpx


def curve(n: int, scale: float = 1.0, offset: float = 0.0) -> dict:
    steps = [i * 100 for i in range(n)]
    values = [offset + scale * math.log1p(i) for i in range(n)]
    return {"step": steps, "mean": values, "min": [v - 0.5 for v in values], "max": [v + 0.5 for v in values],
            "count": n, "nonfinite": 0, "last": values[-1], "last_step": steps[-1]}


LAUNCH = {
    "name": "launch_experiment", "description": "Launch an experiment.",
    "annotations": {"readOnlyHint": False},
    "inputSchema": {"type": "object", "required": ["path"], "properties": {
        "path": {"type": "string", "description": "The experiment's config."},
        "seeds": {"type": "array", "items": {"type": "integer"}},
        "dry_run": {"type": ["boolean", "null"], "default": False},
    }},
}


class FakeServer:
    def __init__(self, runs: list[dict] | None = None, approver: bool = False):
        self.runs = runs if runs is not None else [
            {"id": "run-b", "experiment": "cartpole", "status": "running", "method": "ppo",
             "environment": "CartPole-v1", "seed": 1, "started": "2026-11-16T10:00:00"},
            {"id": "run-a", "experiment": "cartpole", "status": "completed", "method": "dqn",
             "environment": "CartPole-v1", "seeds": [1, 2], "started": "2026-11-15T09:00:00"},
        ]
        self.metrics = {
            "run-b": {"eval/reward": curve(30, 20), "losses/total_loss": curve(30, -0.1, 2), "train/reward": curve(30)},
            "run-a": {"ppo · seed 1: eval/reward": curve(20, 10), "ppo · seed 2: eval/reward": curve(25, 12)},
        }
        self.approver = approver
        self.pending: list[dict] = []
        self.approval_version = 0
        self.decisions: list[tuple[str, bool]] = []
        self.calls: list[tuple[str, dict]] = []
        self.events: list[dict] = []
        self.shutdowns = 0
        self.transport = httpx.MockTransport(self.handle)

    def add_approval(self, approval_id: str = "a1", preview: str = "--- a\n+++ b\n-old\n+new") -> None:
        self.pending.append({"id": approval_id, "time": 0, "client": "Claude Code", "tool": "write_config",
                             "title": "Write a config", "summary": "Changes in/config/x.yaml", "preview": preview,
                             "is_diff": True, "arguments": {}})
        self.approval_version += 1

    def add_call(self, tool: str, client: str = "Claude Code") -> None:
        seq = len(self.events) + 1
        call = seq
        self.events.append({"seq": seq, "time": 1_700_000_000 + seq, "kind": "call_started", "client": client,
                            "call": call, "tool": tool, "arguments": {"run_id": "run-b"}})
        self.events.append({"seq": seq + 1, "time": 1_700_000_001 + seq, "kind": "call_finished", "client": client,
                            "call": call, "tool": tool, "is_error": False, "duration_ms": 12, "preview": "{}"})

    def tool(self, name: str, args: dict) -> dict:
        self.calls.append((name, args))
        if name == "list_runs":
            offset, limit = args.get("offset", 0), args.get("limit", 100)
            page = self.runs[offset:offset + limit]
            following = offset + len(page) if offset + len(page) < len(self.runs) else None
            body = {"total": len(self.runs), "offset": offset, "next_offset": following, "runs": page}
        elif name == "get_metric_series":
            wanted = args.get("metrics")
            body = {"runs": [{"run_id": rid, "available": list(self.metrics.get(rid, {})),
                              "metrics": {k: v for k, v in self.metrics.get(rid, {}).items()
                                          if not wanted or k in wanted}} for rid in args["run_ids"]]}
        elif name == "get_run_metrics":
            data = self.metrics.get(args["run_id"], {})
            body = {"available": list(data), "summaries": [
                {"metric": k, "last": v["last"], "min": min(v["mean"]), "max": max(v["mean"]), "points": v["count"],
                 "sampled": list(zip(v["step"], v["mean"]))[::3]} for k, v in data.items()]}
        elif name == "get_run_logs":
            body = {"tail": "starting\nstep 100\nERROR something\n", "lines": 3}
        elif name == "list_configs":
            body = {"method": ["method/ppo.yaml"], "experiment": ["experiment/cartpole.yaml", "experiment/_base.yaml"]}
        elif name == "read_file":
            return {"content": [{"type": "text", "text": f"# {args['path']}\nname: cartpole\n"}], "isError": False}
        elif name == "validate_experiment":
            body = {"valid": True, "experiment": args["path"]}
        elif name == "list_figures":
            body = {"figures": [{"path": "results/figs/reward.png", "bytes": 4096, "modified": "2026-11-16 10:00"}]}
        elif name == "plot_metrics":
            return {"content": [{"type": "image", "mimeType": "image/png", "data": "iVBORw0KGgo="}], "isError": False}
        elif name == "launch_experiment":
            return {"content": [{"type": "text", "text": json.dumps({"launched": args})}], "isError": False}
        elif name == "stop_run":
            return {"content": [{"type": "text", "text": f"Stopping {args['run_id']}."}], "isError": False}
        else:
            return {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True}
        return {"content": [{"type": "text", "text": json.dumps(body)}], "isError": False}

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/mcp" and request.method == "POST":
            message = json.loads(request.content)
            method = message.get("method")
            if "id" not in message:
                return httpx.Response(202)
            if method == "initialize":
                result = {"serverInfo": {"name": "thetaide"}, "instructions": ""}
            elif method == "tools/list":
                result = {"tools": [{"name": n, "description": "", "inputSchema": {}} for n in
                                    ("list_runs", "get_metric_series", "get_run_metrics", "get_run_logs", "stop_run",
                                     "list_configs", "read_file", "validate_experiment", "list_figures", "plot_metrics")]
                          + [LAUNCH]}
            elif method == "tools/call":
                result = self.tool(message["params"]["name"], message["params"].get("arguments") or {})
            else:
                result = {}
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": result},
                                  headers={"Mcp-Session-Id": "s1"})
        if path == "/mcp" and request.method == "DELETE":
            return httpx.Response(200)
        if path == "/mcp/activity":
            since = int(request.url.params.get("since", 0))
            fresh = [e for e in self.events if e["seq"] > since]
            if not fresh:
                await asyncio.sleep(0.05)
            return httpx.Response(200, json={"epoch": "e1", "events": fresh,
                                             "next": max([since] + [e["seq"] for e in fresh]), "missed": False})
        if path == "/mcp/approvals" and self.approver:
            if request.method == "POST":
                body = json.loads(request.content)
                self.decisions.append((body["id"], body["approve"]))
                self.pending = [a for a in self.pending if a["id"] != body["id"]]
                self.approval_version += 1
                return httpx.Response(200, json={"ok": True})
            if int(request.url.params.get("version", -1)) == self.approval_version:
                await asyncio.sleep(0.05)
            return httpx.Response(200, json={"version": self.approval_version, "pending": self.pending})
        if path == "/mcp/shutdown" and self.approver:
            self.shutdowns += 1
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)
