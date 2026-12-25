"""The desktop's one store of live telemetry: what every followed run has reported.

Views read `runs(owner)` and `monitored(owner)`, and redraw on `changed`. Reading and decoding happen in the telemetry
reader's process (telemetry_reader.py); this side only takes in the small updates it sends.
"""

from __future__ import annotations

import os
import sys
from time import monotonic, time

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, pyqtSignal

from .live_run import AverageRun, MirroredRun, RunState
from .telemetry_reader import Frames, Monitored, Source, Wanted, frame

RESTART_MS = (500, 2000, 10000, 60000)  # waits before restarting a reader that keeps failing
STEADY_SECONDS = 60.0  # a reader that ran this long was not failing at the start


class TelemetryStore(QObject):
    changed = pyqtSignal(str)  # owner: some of its runs, or its studies, changed
    reported = pyqtSignal(str, str, list)  # owner, label, the events that process just reported
    failed = pyqtSignal(str)  # the reader ended, and why

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self._paths = paths
        self._followed: dict[str, dict[str, Source]] = {}  # owner -> label -> source
        self._found: dict[str, dict[str, MirroredRun]] = {}  # owner -> processes the reader found for an active run
        self._runs: dict[str, dict[str, MirroredRun]] = {}
        self._watched: dict[str, Monitored] = {}  # owner -> every active run
        self._shown: str | None = None  # the owner on screen
        self._averages: dict[str, dict[str, AverageRun]] = {}  # owner -> name -> the seeds of a method as one
        self._waiting: dict[str, int] = {}  # owner -> how many of its processes have not started
        self._studies: dict[str, list] = {}  # owner -> its tuning studies, once the reader has looked
        self._process: QProcess | None = None
        self._frames = Frames()
        self._failures = 0
        self._started_at = 0.0
        self._reported_until = 0.0  # events up to then were reported before the reader started over
        self._closed = False
        self._telling = QTimer(self)  # many changes in one go are told once
        self._telling.setSingleShot(True)
        self._telling.setInterval(0)
        self._telling.timeout.connect(self._tell)

    # ── What to follow ───────────────────────────────────────────────────────

    def follow(self, owner: str, sources: dict[str, Source]):
        """Follow exactly these processes of `owner`, by label. Those no longer named are let go."""
        if sources == self._followed.get(owner, {}):
            return
        known = self._runs.get(owner, {})
        if sources:
            self._followed[owner] = dict(sources)
            self._runs[owner] = {label: known.get(label) or self._new_run(source.budget)
                                 for label, source in sources.items()}
        else:
            self._followed.pop(owner, None)
            self._runs.pop(owner, None)
        self._telling.start()
        self.changed.emit(owner)

    def runs(self, owner: str | None) -> dict[str, MirroredRun]:
        """label -> run, for every followed process of a job."""
        return self._runs.get(owner, {})

    def report_again(self, owners):
        """Repeat the events of these jobs: what they reported before their records were loaded went unheard."""
        for owner in owners:
            for label, run in self.runs(owner).items():
                if run.events:
                    self.reported.emit(owner, label, list(run.events))

    def watch(self, runs: list[Monitored], shown: str | None):
        """Look these active runs up and follow them, so that any can be shown at once; `shown` is on screen."""
        watched = {run.owner: run for run in runs}
        for owner, run in watched.items():
            if owner in self._watched and run.owned != self._watched[owner].owned:
                self._studies.pop(owner, None)  # its job ended: its processes are looked up anew
        if watched != self._watched or shown != self._shown:
            self._watched, self._shown = watched, shown
            self._telling.start()

    def monitored(self, owner: str) -> tuple[list, dict[str, MirroredRun], bool]:
        """(tuning studies, processes, whether they are still being looked up) of an active run."""
        run = self._watched[owner]
        found = self.runs(run.backend.get("job_id")) if run.owned else self._found.get(owner, {})
        return self._studies.get(owner, []), found, owner not in self._studies

    def waiting(self, owner: str) -> int:
        """How many processes of an active run, not owned by this desktop's job runner, have not started."""
        return self._waiting.get(owner, 0)

    def averages(self, owner: str, groups: dict[str, dict[str, RunState]]) -> dict[str, AverageRun]:
        """name -> one run standing for these seeds of an active run (label -> run, by name)."""
        run = self._watched[owner]
        key = run.backend.get("job_id") if run.owned else owner
        known = self._averages.get(key, {})
        averages = {name: known.get(name) or AverageRun(self._telling.start) for name in groups}
        if {name: tuple(each.members) for name, each in known.items()} != {
                name: tuple(members) for name, members in groups.items()}:
            self._telling.start()
        for name, each in averages.items():
            each.follow(groups[name])
        self._averages[key] = averages
        return averages

    @property
    def loading(self) -> bool:
        """Whether something asked for has not arrived: a run's processes, what one logged, or a curve on screen."""
        return (self._telling.isActive() or bool(self._watched.keys() - self._studies.keys())
                or any(not run.read or any(metric in run.metrics and run.points(metric, axis) is None
                                           for metric, axis in run.shown) for _, run in self._every_run()))

    def _new_run(self, budget=None) -> MirroredRun:
        return MirroredRun(budget, on_shown=self._telling.start)

    def _every_run(self):
        for owner, runs in self._runs.items():
            for label, run in runs.items():
                yield (owner, label), run
        for runs_of in (self._found, self._averages):
            for owner, runs in runs_of.items():
                for label, run in runs.items():
                    yield (owner, label), run

    # ── The reader ───────────────────────────────────────────────────────────

    def _tell(self):
        """Send the reader everything wanted now, starting it when there is something to read."""
        if self._closed:
            return
        # Forgotten only here, as the reader is told: both sides then know the same about every run.
        for known in (self._found, self._studies, self._waiting):
            for owner in known.keys() - self._watched.keys():
                del known[owner]
        for owner in self._averages.keys() - self._watched.keys() - self._followed.keys():
            del self._averages[owner]
        curves = {key: run.shown for key, run in self._every_run() if run.shown}
        wanted = Wanted({(owner, label): source for owner, sources in self._followed.items()
                         for label, source in sources.items()}, curves, tuple(self._watched.values()), self._shown,
                        {(owner, name): tuple(each.members) for owner, averages in self._averages.items()
                         for name, each in averages.items()})
        if self._process is None:
            if not wanted.sources and not wanted.monitored:
                return
            self._start()
        self._process.write(frame(wanted))

    def _start(self):
        process = QProcess(self)
        environment = QProcessEnvironment.systemEnvironment()
        for name, value in self._paths.process_environment().items():
            environment.insert(name, str(value))
        source = str(self._paths.application)
        environment.insert("PYTHONPATH", os.pathsep.join(filter(None, (source, environment.value("PYTHONPATH")))))
        process.setProcessEnvironment(environment)
        process.setWorkingDirectory(str(self._paths.root))
        process.readyReadStandardOutput.connect(self._received)
        process.finished.connect(lambda *_: self._ended(process))
        process.errorOccurred.connect(lambda error: self._ended(process)
                                      if error == QProcess.ProcessError.FailedToStart else None)
        self._frames = Frames()
        self._process = process
        self._started_at = monotonic()
        process.start(sys.executable, ["-m", "frontend.telemetry_reader"])

    def _ended(self, process):
        if self._closed or process is not self._process:
            return
        detail = bytes(process.readAllStandardError()).decode("utf-8", errors="replace").strip()
        self._process = None
        self._reported_until = time()
        process.deleteLater()
        if monotonic() - self._started_at > STEADY_SECONDS:
            self._failures = 0
        wait = RESTART_MS[min(self._failures, len(RESTART_MS) - 1)]
        self._failures += 1
        self.failed.emit(detail[-2000:] or process.errorString())
        # A new reader is told everything again, and sends each run again from the start.
        QTimer.singleShot(wait, self._tell)

    def _received(self):
        changed = {}
        for message in self._frames.feed(bytes(self._process.readAllStandardOutput())):
            if "updates" in message:
                for (owner, label), update in message["updates"]:
                    if (run := self._find(owner, label)) is not None:
                        run.apply(update)
                        changed[owner] = None
                    if events := [event for event in update["events"] if (event.get("t") or 0) >= self._reported_until]:
                        self.reported.emit(owner, label, events)
            elif "averages" in message:
                for (owner, name), curves in message["averages"]:
                    if (each := self._averages.get(owner, {}).get(name)) is not None:
                        each.apply(curves)
                        changed[owner] = None
            elif (owner := message["owner"]) in self._watched:
                self._studies[owner], self._waiting[owner] = message["studies"], message["waiting"]
                known = self._found.get(owner, {})
                self._found[owner] = {label: known.get(label) or self._new_run() for label in message["labels"]}
                changed[owner] = None
        for owner in changed:
            self.changed.emit(owner)

    def _find(self, owner, label) -> MirroredRun | None:
        return self._runs.get(owner, {}).get(label) or self._found.get(owner, {}).get(label)

    def shutdown(self):
        self._closed = True
        self._telling.stop()
        if self._process is not None:
            self._process.kill()  # it only reads
            self._process.waitForFinished(1000)
