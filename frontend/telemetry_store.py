"""The desktop's one store of live telemetry: what every followed run has reported.

Views read `runs(owner)` and `monitored(...)`, and redraw on `changed`. Reading and decoding happen in the telemetry
reader's process (telemetry_reader.py); this side only takes in the small updates it sends.
"""

from __future__ import annotations

import os
import sys
from time import monotonic

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, pyqtSignal

from .live_run import MirroredRun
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
        self._found: dict[str, MirroredRun] = {}  # processes the reader found for the monitored run
        self._runs: dict[str, dict[str, MirroredRun]] = {}
        self._monitored: Monitored | None = None
        self._studies: list | None = None  # of the monitored run; None until the reader has looked
        self._process: QProcess | None = None
        self._frames = Frames()
        self._failures = 0
        self._started_at = 0.0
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

    def monitored(self, run: Monitored | None) -> tuple[list, dict[str, MirroredRun], bool]:
        """(tuning studies, processes, whether they are still being looked up) of the run being shown."""
        if run != self._monitored:
            if run is None or self._monitored is None or run.owner != self._monitored.owner:
                self._found, self._studies = {}, None
            self._monitored = run
            self._telling.start()
        if run is None:
            return [], {}, False
        found = self.runs(run.backend.get("job_id")) if run.owned else self._found
        return self._studies or [], found, self._studies is None

    def _new_run(self, budget=None) -> MirroredRun:
        return MirroredRun(budget, on_shown=self._telling.start)

    def _every_run(self):
        for owner, runs in self._runs.items():
            for label, run in runs.items():
                yield (owner, label), run
        if self._monitored is not None:
            for label, run in self._found.items():
                yield (self._monitored.owner, label), run

    # ── The reader ───────────────────────────────────────────────────────────

    def _tell(self):
        """Send the reader everything wanted now, starting it when there is something to read."""
        if self._closed:
            return
        curves = {}
        for key, run in self._every_run():
            run.drop_hidden_curves()
            if run.shown:
                curves[key] = run.shown
        wanted = Wanted({(owner, label): source for owner, sources in self._followed.items()
                         for label, source in sources.items()}, curves, self._monitored)
        if self._process is None:
            if not wanted.sources and wanted.monitored is None:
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
                    if update["events"]:
                        self.reported.emit(owner, label, update["events"])
            elif self._monitored is not None and message["owner"] == self._monitored.owner:
                self._studies = message["studies"]
                self._found = {label: self._found.get(label) or self._new_run() for label in message["labels"]}
                changed[message["owner"]] = None
        for owner in changed:
            self.changed.emit(owner)

    def _find(self, owner, label) -> MirroredRun | None:
        run = self._runs.get(owner, {}).get(label)
        if run is None and self._monitored is not None and owner == self._monitored.owner:
            run = self._found.get(label)
        return run

    def shutdown(self):
        self._closed = True
        self._telling.stop()
        if self._process is not None:
            self._process.kill()  # it only reads
            self._process.waitForFinished(1000)
