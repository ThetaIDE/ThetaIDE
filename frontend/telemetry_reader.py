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
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.app.services.metrics import AgentFeed

from .live_run import EVENTS_KEPT, LiveRun

POLL_SECONDS = 0.4  # how often followed files are checked for more
DISCOVER_SECONDS = 5.0  # how often the monitored run is searched for new trials and seeds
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


@dataclass
class Monitored:
    """The run shown in the monitor, whose tuning studies the reader looks up.

    The processes of a run this desktop's job runner owns are followed as `Wanted.sources`. Those of any other
    run (synced from a cluster, started elsewhere) are found by the reader."""

    owner: str
    logs_dir: str
    backend: dict[str, Any]
    remote: dict[str, Any]
    owned: bool  # by this desktop's job runner
    started: Any = None


@dataclass
class Wanted:
    """Everything the desktop wants to be told about."""

    sources: dict[Key, Source] = field(default_factory=dict)
    curves: dict[Key, frozenset[Curve]] = field(default_factory=dict)
    monitored: Monitored | None = None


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

    def _start_over(self):
        self._reset = True
        self._described: dict = {}  # the configuration its metrics were described for
        self._state: dict[str, Any] = {}
        self._metrics = self._system = self._artifacts = 0
        self._curves: dict[Curve, int] = {}
        self._events: list[dict] = []

    @property
    def behind(self) -> bool:
        """Whether more was already written than has been read."""
        return self.feed.pending

    def read(self):
        records, reset = self.feed.read(max_bytes=READ_BYTES)
        if reset:
            self._start_over()
        if records or reset:
            self._events += self.run.add(records, reset, now=_written_at(self.feed.version_dir))
            del self._events[:-EVENTS_KEPT]

    def describe(self) -> bool:
        """Look up what the run's metrics mean, once for each configuration. True when it did."""
        if self.run.config == self._described:
            return False
        self._described = self.run.config
        self.run.descriptions = metric_descriptions(self.run.config)
        return True

    def keep_curves(self, wanted: frozenset[Curve]):
        """The desktop drops curves it stops showing: they have to be sent again if it shows them again."""
        self._curves = {curve: size for curve, size in self._curves.items() if curve in wanted}

    def update(self, wanted: frozenset[Curve]) -> dict[str, Any] | None:
        """What changed since the last update, for MirroredRun.apply; None when nothing did."""
        run = self.run
        state = {name: getattr(run, name) for name in (
            "budget", "has_transitions", "problem", "runtime", "start", "finish", "config", "descriptions", "last_update",
            "stage", "reached")}
        state["rate"] = run.rate()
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


def discover(paths, monitored: Monitored) -> tuple[list, dict[str, Source]]:
    """The monitored run's tuning studies, and its processes when no job runner here owns it."""
    from src.app.pipeline.execution_data import study_execution_states, synced_execution_sources
    from src.app.pipeline.tuning_monitor import local_study_summaries, study_summaries

    backend, logs_dir = monitored.backend, Path(monitored.logs_dir)
    group, experiment = backend.get("group"), backend.get("experiment_id")
    if not group or not experiment:
        return [], {}
    folder = logs_dir / group / experiment
    if monitored.owned:
        found = local_study_summaries(paths.root, group, experiment, started=monitored.started)
        return [(method, study_execution_states(summary, folder, summary.get("log_method") or method))
                for method, summary in found], {}
    studies = study_summaries(paths.root, {"backend": backend, "remote": monitored.remote}, paths=paths)
    if monitored.remote:
        found, sources = synced_execution_sources(paths.root, group, experiment)
        if found:
            return studies, {label: Source(str(directory), version) for label, directory, version in sources}
    trials = {
        f"{method} · {study['study']} · trial {trial['id']}":
            Source(str(folder / (study.get("log_method") or method)), trial["log_version"])
        for method, study in studies for trial in study.get("trials", [])
        if trial.get("state") == "running" and trial.get("log_version")}
    return studies, trials or {agent: Source(str(folder / agent)) for agent in backend.get("agents") or []}


class Reader:
    """Follows what the desktop wants and sends what changed."""

    def __init__(self, paths, send):
        self.paths, self.send = paths, send
        self.wanted = Wanted()
        self.followers: dict[Key, Follower] = {}
        self._discovered: dict[Key, Source] = {}
        self._studies = None  # what was last sent about the monitored run
        self._discover_at = 0.0

    @property
    def behind(self) -> bool:
        return any(follower.behind for follower in self.followers.values())

    def want(self, wanted: Wanted):
        before, self.wanted = self.wanted.monitored, wanted
        if wanted.monitored != before:
            self._studies, self._discover_at = None, 0.0
            if wanted.monitored is None or before is None or wanted.monitored.owner != before.owner:
                self._discovered = {}  # another run; the same one with a newer sync keeps what was read
        for key, follower in self.followers.items():
            follower.keep_curves(wanted.curves.get(key, frozenset()))
        self._follow()

    def _follow(self):
        sources = {**self._discovered, **self.wanted.sources}
        for key in [key for key in self.followers if key not in sources]:
            self._tell([key])  # what it wrote before it ended
            del self.followers[key]
        for key, source in sources.items():
            follower = self.followers.get(key)
            if follower is None or (follower.source.directory, follower.source.version) != (
                    source.directory, source.version):
                self.followers[key] = Follower(source)
            else:
                follower.run.budget = source.budget

    def step(self):
        """Look once at everything followed, and send what is new."""
        if self.wanted.monitored is not None and time.monotonic() >= self._discover_at:
            self._discover()
            self._discover_at = time.monotonic() + DISCOVER_SECONDS
        self._tell(list(self.followers))
        if not self.behind:  # it takes a while, and the curves do not need it
            next((True for follower in self.followers.values() if follower.describe()), None)

    def _discover(self):
        monitored = self.wanted.monitored
        try:
            studies, sources = discover(self.paths, monitored)
        except Exception:  # a study file being written, or damaged: keep what is known and look again
            traceback.print_exc()
            studies, sources = (self._studies or ([], []))[0], None
        if sources is not None:
            self._discovered = {(monitored.owner, label): source for label, source in sources.items()}
            self._follow()
        found = studies, [label for _, label in self._discovered]
        if found != self._studies:
            self._studies = found
            self.send({"owner": monitored.owner, "studies": studies, "labels": found[1]})

    def _tell(self, keys):
        updates = []
        for key in keys:
            follower = self.followers[key]
            try:
                follower.read()
                update = follower.update(self.wanted.curves.get(key, frozenset()))
            except Exception:  # one unreadable run must not stop the others
                traceback.print_exc()
                continue
            if update is not None:
                updates.append((key, update))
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
        reader.step()


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:  # the desktop closed
        os._exit(0)
