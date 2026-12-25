"""The telemetry reader: a process of its own that reads runs' telemetry for one desktop.

Decoding a run's records holds Python's interpreter lock, on whichever thread it happens, so in the desktop's
process it would stop the window from answering. Here it cannot. The reader keeps every run's whole history and
sends the desktop what changed: a run's state, its new events, and the curves on screen, thinned for drawing.

The desktop says what it wants as one `Wanted`, and says it again whenever that changes; the reader works out the
difference. Messages both ways are pickles behind an eight-byte length, over this process's stdin and stdout.
`telemetry_store.py` is the desktop's side. The reader ends when its stdin closes, so it cannot outlive the desktop.
"""

from __future__ import annotations

import os
import pickle
import queue
import struct
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.app.services.metrics import AgentFeed

from .averages import average
from .live_run import EVENTS_KEPT, LiveRun
from .run_health import judged_metric, share_done, warning

POLL_SECONDS = 0.4  # how often followed files are checked for more
DISCOVER_SECONDS = 5.0  # how often the run on screen is searched for new trials and seeds
DISCOVER_OTHERS_SECONDS = 30.0  # and the other active runs
JUDGE_SECONDS = 20.0  # how often a run that logs more is checked for signs of trouble
TURN_SECONDS = 0.15  # read this long before sending what is new and listening again
READ_BYTES = 2 * 1024 * 1024  # read from one run before the others get their turn
LENGTH = struct.Struct("<Q")

Key = tuple[str, str]  # (owner: a job's or a run's id, label of the process within it)
Curve = tuple[str, str]  # (metric, axis)


@dataclass(frozen=True)
class Source:
    """One training process's telemetry: its method's folder and version folder (None: the newest)."""

    directory: str
    version: str | None = None
    budget: float | None = None  # transitions (or steps) it will train for, if known
    ended: bool = False  # it no longer trains, says whoever started it


@dataclass
class Monitored:
    """A run the monitor can show: an active one, whose tuning studies the reader looks up, or a finished one
    the active ones are compared with.

    The processes of a run this desktop's job runner owns are followed as `Wanted.sources`. Those of any other
    run (synced from a cluster, started elsewhere) are found by the reader."""

    owner: str
    logs_dir: str
    backend: dict[str, Any]
    remote: dict[str, Any]
    owned: bool  # by this desktop's job runner
    started: Any = None
    finished: bool = False


@dataclass
class Wanted:
    """Everything the desktop wants to be told about."""

    sources: dict[Key, Source] = field(default_factory=dict)
    curves: dict[Key, frozenset[Curve]] = field(default_factory=dict)
    monitored: tuple[Monitored, ...] = ()  # every active run, and those they are compared with
    shown: str | None = None  # the owner on screen: read before the others
    averages: dict[Key, tuple[str, ...]] = field(default_factory=dict)  # an average's key -> the labels it is of


# ── Messages ─────────────────────────────────────────────────────────────────


def frame(message) -> bytes:
    data = pickle.dumps(message, protocol=pickle.HIGHEST_PROTOCOL)
    return LENGTH.pack(len(data)) + data


class Frames:
    """Messages put back together from the chunks a pipe delivers."""

    def __init__(self):
        self._buffer = bytearray()

    def feed(self, chunk: bytes) -> Iterator[Any]:
        self._buffer += chunk
        start = 0
        while len(self._buffer) - start >= LENGTH.size:
            (size,) = LENGTH.unpack_from(self._buffer, start)
            end = start + LENGTH.size + size
            if len(self._buffer) < end:
                break
            yield pickle.loads(memoryview(self._buffer)[start + LENGTH.size:end])
            start = end
        del self._buffer[:start]


# ── Reading ──────────────────────────────────────────────────────────────────


def _written_at(version_dir: Path | None) -> float:
    """When the run last wrote anything: the time of records that carry none (CSV rows)."""
    times = []
    for name in ("events.jsonl", "metrics.csv") if version_dir is not None else ():
        try:
            times.append((version_dir / name).stat().st_mtime)
        except OSError:
            pass
    return max(times, default=time.time())


def metric_descriptions(config: dict) -> list[tuple[str, str]]:
    """What the components of a run say about the metrics they log."""
    from src.app.telemetry.monitors import available_monitors

    try:
        return [(spec.name, spec.description) for spec in available_monitors(config, errors=[]) if spec.description]
    except (ValueError, KeyError, OSError) as exc:
        print(f"Cannot load metric descriptions: {exc}", file=sys.stderr)
        return []


class Follower:
    """One process's telemetry, read as it grows, and what the desktop has been told of it."""

    def __init__(self, source: Source):
        self.source = source
        self.feed = AgentFeed(Path(source.directory), version=source.version)
        self.run = LiveRun(budget=source.budget)
        self._start_over()
        self.told(source)

    def told(self, source: Source):
        """The desktop knows more about the process than it writes itself."""
        self.run.budget, self.run.ended = source.budget, source.ended

    def _start_over(self):
        self._reset = True
        self._described: dict = {}  # the configuration its metrics were described for
        self._state: dict[str, Any] = {}
        self._metrics = self._system = self._artifacts = 0
        self._curves: dict[Curve, int] = {}
        self._events: list[dict] = []
        self._judged = 0  # how many values it had logged when its health was last judged
        self._judge_at = 0.0
        self._said: set[str] = set()

    @property
    def behind(self) -> bool:
        """Whether more was already written than has been read."""
        return self.feed.pending

    def read(self):
        records, reset = self.feed.read(max_bytes=READ_BYTES)
        if reset:
            self._start_over()
        if records or reset:
            ended = self.run.ended
            self._events += self.run.add(records, reset, now=_written_at(self.feed.version_dir))
            self.run.ended = ended
            del self._events[:-EVENTS_KEPT]

    def describe(self) -> bool:
        """Look up what the run's metrics mean, once for each configuration. True when it did."""
        if self.run.config == self._described:
            return False
        self._described = self.run.config
        self.run.descriptions = metric_descriptions(self.run.config)
        return True

    def judge(self):
        """Look for signs that the run is going wrong, now and then. Each is reported once, as an event of the run."""
        run, now = self.run, time.monotonic()
        if not run.is_finished() and not self.behind and now >= self._judge_at:
            logged = sum(len(history.values) for history in run.metrics.values())
            if logged != self._judged:
                self._judged, self._judge_at = logged, now + JUDGE_SECONDS
                found = warning(run.metrics, judged_metric({"": run}), share_done(run))
                if found and found.kind not in self._said:
                    self._said.add(found.kind)
                    self._events += run.add([{"type": "event", "t": time.time(), "kind": "health", "level": "warning",
                                              "message": found.message}], now=run.last_update)

    def keep_curves(self, wanted: frozenset[Curve]):
        """The desktop drops curves it stops showing: they have to be sent again if it shows them again."""
        self._curves = {curve: size for curve, size in self._curves.items() if curve in wanted}

    def update(self, wanted: frozenset[Curve]) -> dict[str, Any] | None:
        """What changed since the last update, for MirroredRun.apply; None when nothing did."""
        run = self.run
        state = {name: getattr(run, name) for name in (
            "budget", "has_transitions", "problem", "runtime", "start", "finish", "ended", "config", "descriptions",
            "last_update", "stage", "reached")}
        state["rate"] = run.rate()
        state["latest"] = {metric: history.values[-1] for metric, history in run.metrics.items()}
        curves = {}
        for metric, axis in wanted:
            history = run.metrics.get(metric)
            if history is not None and self._curves.get((metric, axis)) != len(history.values):
                curves[metric, axis] = history.points(axis)
                self._curves[metric, axis] = len(history.values)
        new_samples = min(run.system_count - self._system, len(run.system))
        update = {
            "reset": self._reset,
            "state": {name: value for name, value in state.items()
                      if name not in self._state or self._state[name] != value},
            "metrics": list(run.metrics)[self._metrics:],
            "system": list(run.system)[len(run.system) - new_samples:],
            "artifacts": run.artifacts[self._artifacts:],
            "events": self._events,
            "curves": curves,
        }
        if not any(update.values()):
            return None
        self._reset, self._state, self._events = False, state, []
        self._metrics, self._system, self._artifacts = len(run.metrics), run.system_count, len(run.artifacts)
        return update


def discover(paths, monitored: Monitored) -> tuple[list, dict[str, Source], int]:
    """The monitored run's tuning studies, and when no job runner here owns it, its processes and how many wait."""
    from src.app.pipeline.execution_data import study_execution_states, synced_execution_sources
    from src.app.pipeline.tuning_monitor import local_study_summaries, study_summaries

    backend, logs_dir = monitored.backend, Path(monitored.logs_dir)
    group, experiment = backend.get("group"), backend.get("experiment_id")
    if not group or not experiment:
        return [], {}, 0
    folder = logs_dir / group / experiment
    if monitored.finished:
        _, sources, _ = synced_execution_sources(paths.root, group, experiment)
        found = {label: Source(str(directory), version, ended=True) for label, directory, version, _ in sources}
        return [], found or {agent: Source(str(folder / agent), ended=True) for agent in backend.get("agents") or []}, 0
    if monitored.owned:
        found = local_study_summaries(paths.root, group, experiment, started=monitored.started)
        return [(method, study_execution_states(summary, folder, summary.get("log_method") or method))
                for method, summary in found], {}, 0
    studies = study_summaries(paths.root, {"backend": backend, "remote": monitored.remote}, paths=paths)
    if monitored.remote:
        found, sources, waiting = synced_execution_sources(paths.root, group, experiment)
        if found:
            return studies, {label: Source(str(directory), version, ended=ended)
                             for label, directory, version, ended in sources}, waiting
    trials = {
        f"{method} · {study['study']} · trial {trial['id']}":
            Source(str(folder / (study.get("log_method") or method)), trial["log_version"])
        for method, study in studies for trial in study.get("trials", [])
        if trial.get("state") == "running" and trial.get("log_version")}
    return studies, trials or {agent: Source(str(folder / agent)) for agent in backend.get("agents") or []}, 0


class Reader:
    """Follows what the desktop wants and sends what changed."""

    def __init__(self, paths, send):
        self.paths, self.send = paths, send
        self.wanted = Wanted()
        self.followers: dict[Key, Follower] = {}
        self._discovered: dict[str, dict[str, Source]] = {}  # owner -> label -> source
        self._studies: dict[str, tuple] = {}  # owner -> what was last sent about it
        self._discover_at: dict[str, float] = {}
        self._round: deque[Key] = deque()  # processes not looked at yet in this round
        self._averaged: dict[tuple[Key, Curve], tuple] = {}  # how long the seeds' histories were when last averaged

    @property
    def behind(self) -> bool:
        """Whether there is more to read already."""
        return bool(self._round) or any(follower.behind for follower in self.followers.values())

    def want(self, wanted: Wanted):
        before, self.wanted = {each.owner: each for each in self.wanted.monitored}, wanted
        owners = {each.owner for each in wanted.monitored}
        for known in (self._discovered, self._studies, self._discover_at):
            for owner in known.keys() - owners:
                del known[owner]
        for each in wanted.monitored:
            if each.owner in before and each.owned != before[each.owner].owned:
                self._studies.pop(each.owner, None)  # as the desktop forgot it too
            if each != before.get(each.owner):  # new, or synced since: look again, keeping what was read
                self._discover_at.pop(each.owner, None)
        for key, follower in self.followers.items():
            follower.keep_curves(wanted.curves.get(key, frozenset()))
        self._follow()
        self._round.clear()  # start again with what is on screen

    def _follow(self):
        sources = {(owner, label): source for owner, found in self._discovered.items()
                   for label, source in found.items()} | self.wanted.sources
        if gone := [key for key in self.followers if key not in sources]:
            self._send([update for key in gone for update in self._read(key)])  # what they wrote before they ended
            for key in gone:
                del self.followers[key]
        for key, source in sources.items():
            follower = self.followers.get(key)
            if follower is None or (follower.source.directory, follower.source.version) != (
                    source.directory, source.version):
                self.followers[key] = Follower(source)
            else:
                follower.told(source)

    def step(self, seconds: float = float("inf")):
        """Look at everything followed, for up to `seconds`, and send what is new. The next step goes on from there."""
        self._discover()
        if not self._round:
            on_screen = [key for key in self.followers if self.wanted.curves.get(key) or key[0] == self.wanted.shown]
            if not any(self.followers[key].behind for key in on_screen):
                on_screen += [key for key in self.followers if key not in on_screen]
            self._round.extend(on_screen)
        until, updates = time.monotonic() + seconds, []
        while self._round:
            updates += self._read(self._round.popleft())
            if time.monotonic() >= until:
                break
        self._send(updates)
        self._average()
        if not self.behind:  # it takes a while, and the curves do not need it
            next((True for follower in self.followers.values() if follower.describe()), None)

    def _discover(self):
        """Look up the studies and processes of the active run that has waited longest, if it is due."""
        now = time.monotonic()
        monitored = min(self.wanted.monitored, key=lambda each: self._discover_at.get(each.owner, 0.0), default=None)
        if monitored is None or now < self._discover_at.get(monitored.owner, 0.0):
            return
        owner = monitored.owner
        try:
            studies, sources, waiting = discover(self.paths, monitored)
        except Exception:  # a study file being written, or damaged: keep what is known and look again
            traceback.print_exc()
            (studies, _, waiting), sources = self._studies.get(owner, ([], [], 0)), None
        self._discover_at[owner] = time.monotonic() + (
            DISCOVER_SECONDS if owner == self.wanted.shown else DISCOVER_OTHERS_SECONDS)
        if sources is not None and sources != self._discovered.get(owner):
            self._discovered[owner] = sources
            self._follow()
            self._round.clear()
        found = studies, list(self._discovered.get(owner, {})), waiting
        if found != self._studies.get(owner):
            self._studies[owner] = found
            self.send({"owner": owner, "studies": studies, "labels": found[1], "waiting": waiting})

    def _average(self):
        """Send the averages on screen whose seeds logged more since, a few at a time."""
        wanted = {(key, curve) for key in self.wanted.averages for curve in self.wanted.curves.get(key, ())}
        self._averaged = {each: sizes for each, sizes in self._averaged.items() if each in wanted}
        until, curves = time.monotonic() + TURN_SECONDS, {}
        # Those never sent, then the one that has waited longest.
        for key, curve in [*(wanted - self._averaged.keys()), *self._averaged]:
            metric, axis = curve
            histories = [follower.run.metrics[metric] for label in self.wanted.averages[key]
                         if (follower := self.followers.get((key[0], label))) and metric in follower.run.metrics]
            sizes = tuple((id(history), len(history.values)) for history in histories)
            if self._averaged.get((key, curve)) == sizes:
                continue
            curves.setdefault(key, {})[curve] = average([history.curve(axis) for history in histories])
            self._averaged.pop((key, curve), None)
            self._averaged[key, curve] = sizes
            if time.monotonic() > until:
                break
        if curves:
            self.send({"averages": list(curves.items())})

    def _read(self, key) -> list:
        """Read more of one process: [(key, what is new)], or nothing."""
        follower = self.followers.get(key)
        if follower is None:
            return []
        try:
            follower.read()
            follower.judge()
            update = follower.update(self.wanted.curves.get(key, frozenset()))
        except Exception:  # one unreadable run must not stop the others
            traceback.print_exc()
            return []
        return [(key, update)] if update is not None else []

    def _send(self, updates):
        if updates:
            self.send({"updates": updates})


def _receive(stream, requests: queue.Queue):
    frames = Frames()
    while chunk := os.read(stream, 65536):
        for message in frames.feed(chunk):
            requests.put(message)
    requests.put(None)


def main():
    from src.app.services import configure_workspace
    from src.app.workspace import WorkspacePaths

    # Anything imported may print: only the messages go to the real stdout.
    messages = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)

    def send(message):
        messages.write(frame(message))
        messages.flush()

    paths = WorkspacePaths.for_process()
    configure_workspace(paths)
    requests: queue.Queue = queue.Queue()
    threading.Thread(target=_receive, args=(sys.stdin.fileno(), requests), daemon=True).start()
    reader = Reader(paths, send)
    while True:
        try:
            message = requests.get(timeout=0 if reader.behind else POLL_SECONDS)
            while True:
                if message is None:
                    return
                reader.want(message)
                message = requests.get_nowait()
        except queue.Empty:
            pass
        reader.step(TURN_SECONDS)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:  # the desktop closed
        os._exit(0)
