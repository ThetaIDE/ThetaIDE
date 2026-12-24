"""Whether a run that trains is going wrong, judged from what it has logged.

Each check looks for something that stays wrong, not for one odd value, and says nothing until there is enough to
judge by. Values that are not numbers are reported by training itself, as an event.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple

import numpy as np

from .live_run import RunState
from .results.metrics_catalog import describe

EXPLODED = 100  # times its earlier size, and still about the largest it has been
LARGE = 10  # a loss below this has not exploded, however small it began
COLLAPSED = 0.02  # of the entropy it began with
FALLEN = 0.5  # of what the score had gained
SCATTER = 4  # a fall is this many times what chance alone moves the averages compared
JUDGED_FROM = 0.25  # of training: scores say little before it


class Finding(NamedTuple):
    kind: str  # the same for as long as it is the same trouble, though its numbers change
    message: str


def _name(metric: str) -> str:
    return metric.rsplit("/", 1)[-1]


def _exploding(metric, history):
    if "loss" not in _name(metric) and not metric.startswith("losses/") or len(history.values) < 20:
        return None
    sizes = np.abs(np.array(history.values))
    recent = np.median(sizes[-max(5, len(sizes) // 20):])
    before = np.percentile(sizes[:len(sizes) // 2], 90)
    if recent >= LARGE and recent >= EXPLODED * before and recent >= sizes.max() / 10:
        return f"{metric} is exploding: {before:.3g} earlier, {recent:.3g} now"
    return None


def _collapsed(metric, history, done):
    """Exploration that is gone early. Late in training, settling on one action is what a policy should do."""
    if _name(metric) not in ("entropy_loss", "entropy") or not metric.startswith(("losses/", "train/")):
        return None
    if len(history.values) < 20 or done is None or done > 0.5:
        return None
    sizes = np.abs(np.array(history.values))
    began, recent = np.median(sizes[:5]), sizes[-max(5, len(sizes) // 20):].max()
    if began > 0.05 and recent < COLLAPSED * began:
        return f"exploration has collapsed: {metric} is {recent:.2g}, from {began:.2g}, at {done:.0%} of training"
    return None


def _not_improving(metric, history, done):
    scores = np.array(history.values)
    if len(scores) < 10 or done is not None and done < JUDGED_FROM:
        return None
    window = max(3, len(scores) // 10)
    level = np.convolve(scores, np.ones(window) / window, "valid")
    first, best, now = level[0], level.max(), level[-1]
    if best <= first:
        return f"{metric} has not improved since training began: {first:.4g} then, {now:.4g} now"
    chance = np.std(np.diff(scores)) / np.sqrt(window)  # of the difference between two windows
    fall = best - now
    if (level.argmax() < len(level) / 2 and fall > SCATTER * chance
            and fall > FALLEN * (best - level[:level.argmax() + 1].min())):
        return f"{metric} fell from {best:.4g} to {now:.4g} and has not recovered"
    return None


def judged_metric(runs: Mapping[str, RunState]) -> str | None:
    """The metric these runs are judged by: the one their configuration names, or their evaluation score."""
    logged = dict.fromkeys(metric for run in runs.values() for metric in run.metrics)
    for run in runs.values():
        for named in (run.config.get("monitor_metric"), (run.config.get("tuning") or {}).get("metric")):
            if named in logged:
                return named
    scores = [metric for metric in logged if describe(metric).higher_is_better]
    for group in ("eval/", "val/", "train/"):
        found = [metric for metric in scores if metric.startswith(group)]
        if found:
            return next((metric for metric in found if metric == f"{group}reward"), found[0])
    return None


def training_length(run: RunState) -> float | None:
    """How long a run trains for, if it is still within that: some count their budget in other units."""
    length = run.budget or (run.config or {}).get("total_timesteps")
    return length if length and (run.progress() or 0) <= length else None


def share_done(run: RunState) -> float | None:
    """How much of its training is behind a run, from 0 to 1."""
    if run.is_finished():
        return 1.0
    length = training_length(run)
    return (run.progress() or 0) / length if length else None


def warning(metrics: dict, judged: str | None, done: float | None) -> Finding | None:
    """What looks wrong, or None. `metrics` maps names to histories; `done` is the share of training behind it."""
    for metric, history in metrics.items():
        if found := _exploding(metric, history) or _collapsed(metric, history, done):
            return Finding(metric, found)
    if judged in metrics and (found := _not_improving(judged, metrics[judged], done)):
        return Finding(judged, found)
    return None
