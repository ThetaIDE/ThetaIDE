"""The server's activity log as rows: one per tool call (started and finished merged), session or approval."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .client import CLIENT_INFO

OWN_CLIENT = CLIENT_INFO["title"]


@dataclass
class Row:
    kind: str  # "call" | "session" | "approval"
    seq: int
    client: str
    time: float
    tool: str = ""
    call: int | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    mutating: bool = False
    finished: float | None = None
    is_error: bool | None = None
    duration_ms: float | None = None
    preview: str = ""
    images: int = 0
    started: bool = False  # sessions: started or ended
    title: str = ""  # approvals
    approval: str = ""
    outcome: str | None = None


def to_rows(events: list[dict]) -> list[Row]:
    rows: list[Row] = []
    calls: dict[int, Row] = {}
    approvals: dict[str, Row] = {}
    for event in events:
        kind = event.get("kind")
        client = event.get("client") or "?"
        if kind in ("session_started", "session_ended"):
            rows.append(Row("session", event["seq"], client, event["time"], started=kind == "session_started"))
        elif kind in ("approval_requested", "approval_decided"):
            key = event.get("approval") or ""
            asked = approvals.get(key)
            if kind == "approval_decided" and asked:
                asked.outcome = event.get("outcome")
                continue
            row = Row("approval", event["seq"], client, event["time"], tool=event.get("tool") or "?",
                      title=event.get("title") or "Approval", approval=key,
                      outcome=event.get("outcome") if kind == "approval_decided" else None)
            approvals[key] = row
            rows.append(row)
        elif event.get("call") is not None:
            row = calls.get(event["call"])
            if row is None:
                row = Row("call", event["seq"], client, event["time"], tool=event.get("tool") or "?",
                          call=event["call"], arguments=event.get("arguments") or {},
                          mutating=bool(event.get("mutating")))
                calls[event["call"]] = row
                rows.append(row)
            if kind == "call_finished":
                row.finished = event["time"]
                row.is_error = event.get("is_error")
                row.duration_ms = event.get("duration_ms")
                row.preview = event.get("preview") or ""
                row.images = event.get("images") or 0
    return rows


def changes_runs(events: list[dict]) -> bool:
    """True when another client finished a call that may have changed runs or files."""
    return any(e.get("kind") == "call_finished" and e.get("client") != OWN_CLIENT and not e.get("is_error")
               for e in events)
