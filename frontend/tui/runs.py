"""The workspace's runs, as list_runs reports them."""
from __future__ import annotations

from typing import Any

from .client import McpClient, McpError
from .fmt import is_pending

# list_runs returns at most this many a call (fewer when they would not fit in one reply).
PAGE = 100
# Enough for any workspace; a bound so a server that ignores offset cannot keep us paging.
MAX_PAGES = 200


def seed_text(run: dict, width: int = 5) -> str:
    """"1", "1,2,3", or "×5" when the list would not fit `width`."""
    seeds = run.get("seeds") or []
    if seeds:
        joined = ",".join(str(s) for s in seeds)
        return joined if len(joined) <= width else f"×{len(seeds)}"
    seed = run.get("seed")
    return "" if seed is None else str(seed)


def seed_progress(run: dict) -> str:
    """"seed 2/3" while a multi-seed job trains (the seed in progress), else ""."""
    seeds = run.get("seeds") or []
    done = run.get("seeds_done")
    if len(seeds) < 2 or done is None or not is_pending(run):
        return ""
    return f"seed {min(len(seeds), done + 1)}/{len(seeds)}"


def matches(run: dict, needle: str) -> bool:
    if not needle:
        return True
    needle = needle.lower()
    fields = [run.get(k) for k in ("id", "experiment", "label", "method", "environment", "status", "group")]
    fields.append(seed_text(run, 99))
    return any(v is not None and needle in str(v).lower() for v in fields)


async def _page(client: McpClient, offset: int) -> tuple[dict[str, Any], int]:
    """One page. An older plugin cuts a long reply mid-JSON: ask for fewer runs until one parses."""
    limit = PAGE
    while True:
        outcome = await client.call_tool("list_runs", {"limit": limit, "offset": offset})
        if outcome.is_error:
            raise McpError(outcome.text)
        page = outcome.json()
        if isinstance(page, dict):
            return page, limit
        if limit <= 5:
            raise McpError(f"list_runs did not return JSON: {outcome.text[:200]}")
        limit //= 2


async def list_all(client: McpClient) -> tuple[list[dict], int, bool]:
    """Every run, newest first, following next_offset: (runs, total, partial)."""
    runs: list[dict] = []
    seen: set[str] = set()
    total = 0
    offset = 0
    for _ in range(MAX_PAGES):
        page, limit = await _page(client, offset)
        got = page.get("runs") or []
        total = page.get("total", len(got))
        # A run started while paging shifts the rest by one: skip what an earlier page already had.
        for run in got:
            if run.get("id") not in seen:
                seen.add(run.get("id"))
                runs.append(run)
        # An older plugin ignores offset (it would return this page forever): keep what came.
        if "offset" not in page:
            break
        following = page.get("next_offset")
        if following is None and len(got) >= limit:
            following = offset + len(got)
        if following is None or not got or len(runs) >= total:
            break
        offset = following
    return runs, total, len(runs) < total


def status_changes(before: dict[str, str] | None, runs: list[dict]) -> list[tuple[str, str, str]]:
    """(id, from, to) for each run whose status changed since `before` (None: nothing known yet)."""
    if before is None:
        return []
    return [(r["id"], before[r["id"]], r["status"]) for r in runs
            if r.get("status") and r.get("id") in before and before[r["id"]] != r["status"]]
