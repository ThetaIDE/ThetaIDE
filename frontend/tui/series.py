"""Metric curves from the server, and how the Monitor names, groups and combines them.

Names and formats come from frontend/results/metrics_catalog.py, so the TUI reads like the window's Training
Monitor (the Ink TUI kept a copy of it).
"""
from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass
from typing import Any

from frontend.results import metrics_catalog as catalog

from .client import McpClient, McpError

ALL_LIMIT = 96
CHUNK = 6
_ORDER = {name: i for i, name in enumerate(catalog._KNOWN)}  # noqa: SLF001 - the catalog's own order
_SEED_NAME = re.compile(r"^(.+?) · seed (\S+): (.+)$")


# ── Names ────────────────────────────────────────────────────

def base_name(name: str) -> str:
    """A run with several seeds names its metrics "<method> · seed <n>: <metric>": the metric part."""
    at = name.find(": ")
    return name[at + 2:] if at >= 0 else name


def describe(name: str) -> catalog.MetricInfo:
    base = base_name(name)
    info = catalog.describe(base)
    if base == name:
        return info
    prefix = name[: len(name) - len(base) - 2]
    return catalog.MetricInfo(name, f"{prefix}: {info.label}", info.fmt, info.higher_is_better, info.description)


def sections(names: list[str]) -> list[tuple[str, list[str]]]:
    """Metrics grouped into the window's sections, in its order; described metrics first within each."""
    groups: dict[str, list[str]] = {}
    for name in names:
        groups.setdefault(catalog.metric_group(base_name(name)), []).append(name)
    return [(group, sorted(groups[group], key=lambda n: (_ORDER.get(base_name(n), len(_ORDER)), n)))
            for group in sorted(groups, key=catalog.group_sort_key)]


REWARD_PATTERNS = (r"(^|/)(episode_)?(reward|return)s?(_mean)?$", r"[_.](reward|return)s?(_mean)?$", r"reward|return")
ACCURACY_PATTERNS = (r"accuracy|acc$",)


def primary_metric(names: list[str]) -> str | None:
    """The metric a dashboard shows first: a reward or return (an evaluation's before training's), else accuracy
    (likewise), else a loss, else the first."""
    ordered = sorted(names)
    evals = [n for n in ordered if re.match(r"eval", base_name(n), re.IGNORECASE)]
    for pool, patterns in ((evals, REWARD_PATTERNS), (ordered, REWARD_PATTERNS), (evals, ACCURACY_PATTERNS),
                           (ordered, ACCURACY_PATTERNS), (ordered, (r"loss",))):
        for pattern in patterns:
            for name in pool:
                if re.search(pattern, base_name(name), re.IGNORECASE):
                    return name
    return ordered[0] if ordered else None


def seed_name(name: str) -> tuple[str, str, str] | None:
    """"ppo · seed 2: eval/reward" -> ("ppo", "2", "eval/reward")."""
    match = _SEED_NAME.match(name)
    return (match.group(1), match.group(2), match.group(3)) if match else None


def names_of(run: dict) -> list[str]:
    return list(run.get("available") or run.get("metrics", {}).keys())


def metric_names(data: list[dict] | None) -> list[str]:
    """Every metric name across runs, in a stable order."""
    return sorted({name for run in data or [] for name in names_of(run)})


def has_seeds(data: list[dict] | None) -> bool:
    return any(seed_name(n) for run in data or [] for n in names_of(run))


# ── Fetching ─────────────────────────────────────────────────

async def full_series(client: McpClient, run_ids: list[str], metrics: list[str] | None, points: int,
                      every: bool = False) -> list[dict]:
    """get_metric_series for `run_ids`; with `every`, asks again for metrics a server left out of one reply."""
    async def fetch(names: list[str] | None) -> list[dict]:
        args: dict[str, Any] = {"run_ids": run_ids, "points": max(10, min(2000, round(points)))}
        if names:
            args["metrics"] = names
        data = await client.call_json("get_metric_series", args)
        return list((data or {}).get("runs") or [])

    runs = await fetch(metrics)
    if not every or metrics:
        return runs
    missing = sorted({n for run in runs for n in run.get("available", []) if n not in run.get("metrics", {})})
    rest = missing[:ALL_LIMIT]
    for i in range(0, len(rest), CHUNK):
        for extra in await fetch(rest[i:i + CHUNK]):
            run = next((r for r in runs if r["run_id"] == extra["run_id"]), None)
            if run is not None:
                for name, values in extra.get("metrics", {}).items():
                    run["metrics"].setdefault(name, values)
    return runs


async def coarse_series(client: McpClient, run_ids: list[str], metrics: list[str] | None) -> list[dict]:
    """An older plugin has no get_metric_series: curves from get_run_metrics' dozen sampled points."""
    out = []
    for run_id in run_ids:
        args: dict[str, Any] = {"run_id": run_id}
        if metrics:
            args["metrics"] = metrics
        data = await client.call_json("get_run_metrics", args) or {}
        result = {"run_id": run_id, "available": list(data.get("available") or []), "metrics": {}}
        for summary in data.get("summaries") or []:
            points = summary.get("sampled") or []
            values = [v for _, v in points]
            result["metrics"][summary["metric"]] = {
                "step": [x for x, _ in points], "mean": values, "min": values, "max": values,
                "count": summary.get("points", len(points)), "nonfinite": summary.get("nonfinite_count", 0),
                "last": summary.get("last"), "last_step": points[-1][0] if points else None,
            }
        if not result["available"]:
            result["available"] = list(result["metrics"])
        out.append(result)
    return out


class SeriesSource:
    """Fetches curves, falling back to coarse ones (for good) when the server lacks get_metric_series."""

    def __init__(self, client: McpClient):
        self.client = client
        self.coarse = False

    async def load(self, run_ids: list[str], points: int, metrics: list[str] | None = None,
                   every: bool = False) -> list[dict]:
        if not run_ids:
            return []
        if not self.coarse:
            try:
                return await full_series(self.client, run_ids, metrics, points, every)
            except McpError as error:
                if "unknown tool" not in str(error).lower():
                    raise
                self.coarse = True
        return await coarse_series(self.client, run_ids, metrics)


# ── Seeds ────────────────────────────────────────────────────

def combine_seeds(run: dict) -> dict:
    """A run with several seeds logs each metric once per seed ("ppo · seed 1: eval/reward"). As the window
    shows it: one curve per metric, the mean across seeds, with a band from the lowest to the highest seed. One
    method keeps the plain metric name; several keep theirs ("sac: eval/reward")."""
    names = names_of(run)
    methods = {parts[0] for n in names if (parts := seed_name(n))}
    if not methods:
        return run

    def rename(name: str) -> str:
        parts = seed_name(name)
        if not parts:
            return name
        return f"{parts[0]}: {parts[2]}" if len(methods) > 1 else parts[2]

    metrics: dict[str, dict] = {}
    groups: dict[str, list[dict]] = {}
    for name, data in run.get("metrics", {}).items():
        if seed_name(name):
            groups.setdefault(rename(name), []).append(data)
        else:
            metrics[name] = data
    for key, seeds in groups.items():
        metrics[key] = seeds[0] if len(seeds) == 1 else _combine(seeds)
    return {**run, "available": list(dict.fromkeys(rename(n) for n in names)), "metrics": metrics}


def _good(value: object) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(value)


def _combine(seeds: list[dict]) -> dict:
    # Every seed's own steps, in order; a seed counts at a step once it has logged there or before, until its end.
    steps = sorted({s for d in seeds for s in d["step"] if s is not None})
    at = [-1] * len(seeds)
    ends = [next((s for s in reversed(d["step"]) if s is not None), -math.inf) for d in seeds]
    out: dict[str, Any] = {"step": [], "mean": [], "min": [], "max": [], "count": 0, "nonfinite": 0}
    for step in steps:
        values = []
        for i, d in enumerate(seeds):
            j = at[i]
            while j + 1 < len(d["step"]) and (d["step"][j + 1] if d["step"][j + 1] is not None else math.inf) <= step:
                j += 1
            at[i] = j
            value = d["mean"][j] if j >= 0 and step <= ends[i] else None
            if _good(value):
                values.append(value)
        out["step"].append(step)
        out["mean"].append(sum(values) / len(values) if values else None)
        out["min"].append(min(values) if values else None)
        out["max"].append(max(values) if values else None)
    lasts = [d.get("last") if _good(d.get("last")) else None for d in seeds]
    good = [v for v in lasts if v is not None]
    out["count"] = sum(d.get("count", 0) for d in seeds)
    out["nonfinite"] = sum(d.get("nonfinite", 0) for d in seeds)
    out["last"] = sum(good) / len(good) if good else None
    last_steps = [d["last_step"] for d in seeds if d.get("last_step") is not None]
    out["last_step"] = max(last_steps) if last_steps else None
    out["seeds"] = len(seeds)
    out["seed_lasts"] = lasts
    out["std"] = statistics.stdev(good) if len(good) > 1 else None
    return out


# ── The Runs metrics table ───────────────────────────────────

@dataclass
class MetricRow:
    key: str  # the series' own name (a seed's, for a seed row)
    plot: str  # the metric the plot pane shows for it
    section: str
    label: str
    data: dict
    seed: str | None = None  # a seed row: the seed


def metric_rows(run: dict, split: bool = False) -> list[MetricRow]:
    """A run's metrics as the Runs table lists them: by the Monitor's sections, one row per metric (across seeds,
    their mean); with `split`, each seed's own row under its metric."""
    combined = combine_seeds(run)
    methods = {parts[0] for n in names_of(run) if (parts := seed_name(n))}
    seeds_of: dict[str, list[tuple[str, str, dict]]] = {}
    for name, data in run.get("metrics", {}).items():
        if parts := seed_name(name):
            plot = f"{parts[0]}: {parts[2]}" if len(methods) > 1 else parts[2]
            seeds_of.setdefault(plot, []).append((name, parts[1], data))
    rows = []
    for group, names in sections(list(combined.get("metrics", {}))):
        for name in names:
            rows.append(MetricRow(name, name, group, describe(name).label, combined["metrics"][name]))
            if split and len(seeds_of.get(name, [])) > 1:
                rows += [MetricRow(raw, name, group, f"seed {seed}", data, seed)
                         for raw, seed, data in sorted(seeds_of[name], key=lambda s: _seed_order(s[1]))]
    return rows


def _seed_order(seed: str) -> tuple[int, int | str]:
    return (0, int(seed)) if seed.lstrip("-").isdigit() else (1, seed)
