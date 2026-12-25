"""What one training run has reported so far, and what can be worked out from it.

`LiveRun` is fed telemetry records (src/app/telemetry/records.py). It keeps every metric's history in columns,
bounded histories of system samples and events, the artifacts and the config, and derives what a monitor shows:
training speed, whether the run has gone quiet, its newest problem, and "new best" events.

It lives in the telemetry reader's process (telemetry_reader.py). The desktop holds a `MirroredRun` of it: the
same state, and only the thinned curves its charts asked for. No Qt: plain data.
"""

from __future__ import annotations

import math
import time
from array import array
from collections import deque
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from typing import Any

import numpy as np

from src.app.telemetry.records import metrics_row

from .results.metrics_catalog import describe

SYSTEM_SAMPLES_KEPT = 1800  # an hour at the default 2 s sampling interval
EVENTS_KEPT = 500
RATE_WINDOW_SECONDS = 60.0  # training speed is measured over the last minute
STALL_SECONDS = 120.0  # no record for this long while running: the run has gone quiet
BEST_PREFIXES = ("eval/", "val/")  # metrics whose new bests are announced (losses improve too often)
PROGRESS_KEYS = ("transitions", "step")  # what "how far along" is measured in, in order of preference
COUNTERS = ("transitions", "step", "epoch")  # a row's position, never a metric of its own
CURVE_POINTS = 1200  # a drawn curve keeps the lowest and highest value of half this many stretches
NAN = float("nan")

Points = list[tuple[float, float]]


def thinned(x: np.ndarray, y: np.ndarray, limit: int = CURVE_POINTS) -> tuple[np.ndarray, np.ndarray]:
    """The lowest and highest point of each stretch, in order, and the last point: spikes and dips survive."""
    count = len(x)
    if count <= limit:
        return x, y
    size = math.ceil(count / (limit // 2))
    whole = count // size
    table = y[:whole * size].reshape(whole, size)
    starts = np.arange(whole) * size
    kept = [starts + table.argmin(axis=1), starts + table.argmax(axis=1), [count - 1]]
    if whole * size < count:
        rest = y[whole * size:]
        kept.append([whole * size + rest.argmin(), whole * size + rest.argmax()])
    index = np.unique(np.concatenate(kept).astype(np.int64))
    return x[index], y[index]


class History:
    """One metric's values with the step and transitions each was logged at (NaN where a row had none)."""

    __slots__ = ("steps", "transitions", "values", "_drawn")

    def __init__(self):
        self.steps, self.transitions, self.values = array("d"), array("d"), array("d")
        self._drawn: dict[str, tuple[int, Points]] = {}

    def add(self, step: float | None, transitions: float | None, value: float):
        self.steps.append(NAN if step is None else step)
        self.transitions.append(NAN if transitions is None else transitions)
        self.values.append(value)

    def curve(self, axis: str) -> tuple[np.ndarray, np.ndarray]:
        """Every (x, y) placed along `axis`, sorted by it."""
        x = np.array(self.transitions if axis == "transitions" else self.steps)
        y = np.array(self.values)
        placed = ~np.isnan(x)
        if not placed.all():
            x, y = x[placed], y[placed]
        if (np.diff(x) < 0).any():
            order = np.argsort(x, kind="stable")  # late reports; ties keep the order they were logged in
            x, y = x[order], y[order]
        return x, y

    def points(self, axis: str) -> Points:
        """The curve to draw along `axis`. The same list until a value is added."""
        cached = self._drawn.get(axis)
        if cached is not None and cached[0] == len(self.values):
            return cached[1]
        x, y = thinned(*self.curve(axis))
        points = list(zip(x.tolist(), y.tolist()))
        self._drawn[axis] = len(self.values), points
        return points


class RunState:
    """The state of one run that views read, however it is kept up to date."""

    read = True  # whether its telemetry has been looked at yet

    def __init__(self, budget: float | None = None, stall_seconds: float = STALL_SECONDS):
        self.budget = budget  # total transitions (or steps) the run will train for, if known
        self.stall_seconds = stall_seconds
        self.clear()

    def clear(self):
        """Forget everything known so far (the source started over)."""
        self.metrics: dict[str, Any] = {}  # by name, in the order they first appeared
        self.has_transitions = False
        self.system: deque[tuple[float, dict[str, float]]] = deque(maxlen=SYSTEM_SAMPLES_KEPT)
        self.events: deque[dict[str, Any]] = deque(maxlen=EVENTS_KEPT)  # reported, and derived here
        self.problem: dict[str, Any] | None = None  # the newest warning or error
        self.problem_at: float | None = None  # when that arrived here
        self.runtime: dict[str, Any] = {}  # the policy and model the process built, once it says
        self.artifacts: list[dict[str, Any]] = []
        self.start: dict[str, Any] | None = None
        self.finish: dict[str, Any] | None = None
        self.ended = False  # whoever started it says it no longer runs, whether or not it reported that itself
        self.config: dict[str, Any] = {}
        self.descriptions: list[tuple[str, str]] = []  # (metric, or "prefix/" of many; what it means), by its components
        self.last_update: float | None = None
        self.stage: str | None = None
        self.reached: float | None = None  # its latest transitions (or step) count

    @property
    def has_data(self) -> bool:
        """Whether the run has reported that it started, or any metric."""
        return bool(self.start or self.metrics)

    def points(self, metric: str, axis: str = "step") -> Points | None:
        """The curve of `metric` along `axis`, thinned for drawing: the same list until the metric grows.

        None when it is not known here yet; `show` asks for it."""
        raise NotImplementedError

    def show(self, view, curves: Iterable[tuple[str, str]]):
        """`view` draws these (metric, axis) curves from now on, and no others."""

    def latest(self, metric: str) -> float | None:
        """The value of `metric` logged last."""
        raise NotImplementedError

    def rate(self) -> float | None:
        """Transitions (or steps) per second over the last minute, once there are two points to compare."""
        raise NotImplementedError

    def progress(self) -> float | None:
        """How far the run got: its latest transitions (or step) count."""
        return self.reached

    def is_finished(self) -> bool:
        return self.finish is not None or self.ended

    def phase(self) -> str:
        """Where it is: pending, starting, running, testing, diagnostics, done or failed."""
        if self.finish is not None:
            return "failed" if self.finish.get("status") == "failed" else "done"
        if self.ended:
            return "done"
        if not self.has_data:
            return "pending"
        return self.stage if self.stage in ("testing", "starting", "diagnostics") else "running"

    def elapsed(self, now: float | None = None) -> float | None:
        """Seconds it has been running, or took."""
        started = ((self.start.get("run") or {}).get("started") or self.start.get("t")) if self.start else None
        if started is None:
            started = min((event["t"] for event in self.events if event.get("t")), default=None)
        if not started:
            return None
        end = (self.finish.get("t") or self.last_update) if self.finish else None
        return max(0.0, (end or (time.time() if now is None else now)) - started)

    def fraction(self) -> float | None:
        """How far through its training budget it is, from 0 to 1."""
        if self.finish is not None:
            return 1.0
        return min(1.0, self.reached / self.budget) if self.budget and self.reached is not None else None

    def stalled(self, now: float | None = None) -> bool:
        """True when a run that has reported something has said nothing for `stall_seconds`."""
        if self.is_finished() or self.last_update is None:
            return False
        return (time.time() if now is None else now) - self.last_update > self.stall_seconds


class LiveRun(RunState):
    """A run built up from its telemetry records, with the whole history of every metric."""

    def clear(self):
        super().clear()
        self.metrics: dict[str, History] = {}
        self.system_count = 0
        self.best: dict[str, float] = {}
        self._progress: deque[tuple[float, float]] = deque()  # (time, progress) within the rate window

    # ── Feeding ──────────────────────────────────────────────────────────────

    def add(self, records: list[dict[str, Any]], reset: bool = False, now: float | None = None) -> list[dict]:
        """Take in new records. Returns the events this added (reported and derived), oldest first."""
        if reset:
            self.clear()
        now = time.time() if now is None else now
        added: list[dict[str, Any]] = []
        for rec in records:
            kind = rec.get("type")
            when = rec.get("t") or now  # CSV-derived records carry no time: use when they arrived
            if kind == "metrics":
                added.extend(self._add_metrics(rec, when))
            elif kind == "system":
                self.system.append((when, dict(rec.get("data") or {})))
                self.system_count += 1
            elif kind == "event":
                if rec.get("kind") == "stage" and (rec.get("data") or {}).get("stage"):
                    stage = rec["data"]["stage"]
                    if stage != self.stage:
                        self._progress.clear()
                    self.stage = stage
                elif rec.get("kind") == "model":
                    self.runtime = dict(rec.get("data") or {})
                if rec.get("level") in ("warning", "error") and (
                        self.problem is None or (rec.get("t") or 0) >= (self.problem.get("t") or 0)):
                    self.problem, self.problem_at = rec, now
                added.append(rec)
            elif kind == "artifact":
                self.artifacts.append(rec)
            elif kind == "start":
                self.start = rec
                self.config = dict(rec.get("config") or {})
            elif kind == "config":
                self.config = {**self.config, **(rec.get("config") or {})}
            elif kind == "finish":
                self.finish = rec
        if records:
            self.last_update = now
        self.events.extend(added)
        return added

    def _add_metrics(self, rec: dict[str, Any], when: float) -> list[dict]:
        row = metrics_row(rec)
        if not row:
            return []
        step, transitions = row.get("step"), row.get("transitions")
        progress = transitions if transitions is not None else step
        if transitions is not None:
            self.has_transitions = True
        if progress is not None:
            self.reached = progress
            if self.stage in (None, "training"):
                self._progress.append((when, progress))
            while self._progress and when - self._progress[0][0] > RATE_WINDOW_SECONDS:
                self._progress.popleft()
        derived = []
        for key, value in row.items():
            if key in COUNTERS:
                continue
            history = self.metrics.get(key)
            if history is None:
                history = self.metrics[key] = History()
            history.add(step, transitions, value)
            if key.startswith(BEST_PREFIXES) and (event := self._new_best(key, value, step, when)):
                derived.append(event)
        return derived

    def _new_best(self, key, value, step, when) -> dict | None:
        previous = self.best.get(key)
        if previous is not None and value == previous:
            return None
        higher = describe(key).higher_is_better
        if higher is None or previous is not None and (value < previous if higher else value > previous):
            return None
        self.best[key] = value
        if previous is None:  # the first value is not news
            return None
        return {"type": "event", "t": when, "kind": "new_best", "level": "info", "source": "derived",
                "message": f"New best {key} {value:.4g} (was {previous:.4g})",
                "data": {"metric": key, "value": value, "previous": previous, "step": step}}

    # ── Derived numbers ──────────────────────────────────────────────────────

    def points(self, metric: str, axis: str = "step") -> Points:
        history = self.metrics.get(metric)
        return history.points(axis) if history is not None else []

    def rate(self) -> float | None:
        if self.stage not in (None, "training") or len(self._progress) < 2:
            return None
        (t0, p0), (t1, p1) = self._progress[0], self._progress[-1]
        return (p1 - p0) / (t1 - t0) if t1 > t0 and p1 >= p0 else None

    def latest(self, metric: str) -> float | None:
        history = self.metrics.get(metric)
        return history.values[-1] if history is not None else None


class MirroredRun(RunState):
    """The desktop's copy of a run the telemetry reader follows: its state, and the curves its views have shown."""

    def __init__(self, budget: float | None = None, on_shown: Callable[[], None] = lambda: None):
        self._views: dict[Any, frozenset[tuple[str, str]]] = {}
        self._on_shown = on_shown
        self.read = False
        super().__init__(budget)

    def clear(self):
        super().clear()
        self._curves: dict[tuple[str, str], Points] = {}
        self._rate: float | None = None
        self._latest: dict[str, float] = {}

    def apply(self, update: dict[str, Any]):
        """Take in one update from the reader (telemetry_reader.Follower.update)."""
        self.read = True
        known = self.problem, self.problem_at
        if update["reset"]:
            self.clear()
        if problem := update["state"].get("problem"):  # read again, it is no newer than it was
            self.problem_at = known[1] if problem == known[0] else time.time()
        for name, value in update["state"].items():
            setattr(self, f"_{name}" if name in ("rate", "latest") else name, value)
        self.metrics.update(dict.fromkeys(update["metrics"]))
        self.system.extend(update["system"])
        self.artifacts.extend(update["artifacts"])
        self.events.extend(update["events"])
        for key, points in update["curves"].items():
            if self._curves.get(key) != points:  # the same curve again keeps its list: nothing is drawn anew
                self._curves[key] = points

    @property
    def shown(self) -> frozenset[tuple[str, str]]:
        """Every curve some view draws."""
        return frozenset().union(*self._views.values())

    def show(self, view, curves):
        curves, before = frozenset(curves), self.shown
        if curves:
            self._views[view] = curves
        else:
            self._views.pop(view, None)
        if self.shown != before:
            self._on_shown()

    def points(self, metric, axis="step"):
        """As it was last sent: a curve switched off stays, to be drawn at once when it is switched on again."""
        return self._curves.get((metric, axis))

    def rate(self):
        return self._rate

    def latest(self, metric):
        return self._latest.get(metric)


class AverageRun(RunState):
    """The seeds of one method as one run: what its members say together, and their averaged curves.

    The reader averages the whole histories (averages.py); this holds the curves its views have shown."""

    def __init__(self, on_shown: Callable[[], None] = lambda: None):
        self.members: dict[str, RunState] = {}
        self._curves: dict[tuple[str, str], list] = {}
        self._views: dict[Any, frozenset[tuple[str, str]]] = {}
        self._on_shown = on_shown
        super().__init__()

    def follow(self, members: dict[str, RunState]):
        """These are its seeds now; what they report is read from them here."""
        self.members = members
        runs = list(members.values())
        self.metrics = dict.fromkeys(metric for run in runs for metric in run.metrics)
        self.has_transitions = any(run.has_transitions for run in runs)
        self.config = next((run.config for run in runs if run.config), {})
        self.descriptions = next((run.descriptions for run in runs if run.descriptions), [])
        self.start = next((run.start for run in runs if run.start), None)
        self.budget = max((run.budget for run in runs if run.budget), default=None)
        self.reached = max((run.progress() for run in runs if run.progress() is not None), default=None)
        self.ended = all(run.is_finished() for run in runs)

    shown = MirroredRun.shown
    show = MirroredRun.show
    points = MirroredRun.points

    def apply(self, curves: dict[tuple[str, str], list]):
        for key, points in curves.items():
            if self._curves.get(key) != points:
                self._curves[key] = points

    def rate(self):
        return None


def format_ago(when: str | None, now: float | None = None) -> str:
    """'2 hours ago' for an ISO time; 'never' without one."""
    if not when:
        return "never"
    try:
        then = datetime.fromisoformat(when.replace("Z", "+00:00"))
    except ValueError:
        return when
    then = then if then.tzinfo else then.replace(tzinfo=timezone.utc)
    seconds = (time.time() if now is None else now) - then.timestamp()
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = int(seconds // size)
            return f"{count} {unit}{'s' * (count > 1)} ago"
    return "just now"


def format_duration(seconds: float | None) -> str:
    """'1h 04m', '3m 12s' or '42s'; an em dash when unknown."""
    if seconds is None:
        return "—"
    seconds = max(0, int(seconds))
    if seconds >= 3600:
        return f"{seconds // 3600}h {seconds % 3600 // 60:02d}m"
    if seconds >= 60:
        return f"{seconds // 60}m {seconds % 60:02d}s"
    return f"{seconds}s"
