"""Keeps the cluster runs that are still going up to date, without anyone pressing Sync.

One run at a time is pulled, its metrics and state alone, the one on screen most often. A pull holds the lock
that launches need, so it never waits for that lock and there is always a pause between two pulls. Nothing is
removed from the cluster: only a Sync someone asked for does that.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .model import remote_run_is_active

SHOWN_SECONDS = 60.0  # between two pulls of the run on screen; its job publishes metrics as often
OTHERS_SECONDS = 300.0
PAUSE_SECONDS = 15.0  # between any two pulls
LONGEST_WAIT_SECONDS = 1800.0  # before trying a site again that keeps failing


@dataclass
class Pull:
    """One launch (or a single execution) on a site, and the runs here that it brings up to date."""

    site: str
    scope: dict[str, str]
    runs: set[tuple[str, str]] = field(default_factory=set)  # (group, experiment)

    @property
    def key(self):
        return self.site, *self.scope.values()


def pulls(runs) -> list[Pull]:
    """What to pull to bring those of these runs that are still going up to date, in their order."""
    found: dict[tuple, Pull] = {}
    for run in runs:
        remote = run.get("remote") or {}
        # A scheduler that could not be asked last time says nothing about the job: ask again.
        if not remote.get("site") or not remote.get("execution_id") or not remote_run_is_active(
                {**run, "remote": {**remote, "status_error": None}}):
            continue
        # A launch split one job per method is pulled whole.
        scope = {"launch": remote["launch"]["id"]} if remote.get("members") else {"execution_id": remote["execution_id"]}
        pull = Pull(remote["site"], scope)
        pull = found.setdefault(pull.key, pull)
        backend = run.get("backend") or {}
        pull.runs.add((backend.get("group"), backend.get("experiment_id")))
    return list(found.values())


class ClusterUpdates(QObject):
    updated = pyqtSignal(object)  # (group, experiment) of each run just brought up to date
    status_changed = pyqtSignal(str, str)  # what to say about it, and the details
    _pulled = pyqtSignal(object, object, object)  # from the thread: the pull, the error, the sync record's stamp

    def __init__(self, paths, runs, records, enabled=lambda: True, parent=None):
        """`runs()` are the runs, the one on screen first; `records` a SiteSyncRecords."""
        super().__init__(parent)
        self._root, self._runs, self._records, self._enabled = paths.root, runs, records, enabled
        self._pulled_at: dict[tuple, float] = {}
        self._failures: dict[str, int] = {}  # site -> how often in a row
        self._retry_at: dict[str, float] = {}
        self._free_at = 0.0
        self._cancel: threading.Event | None = None  # of the pull under way
        self._pulled.connect(self._finished)
        self._timer = QTimer(self)
        self._timer.setInterval(5000)
        self._timer.timeout.connect(self.check)

    def start(self):
        self._timer.start()

    def check(self):
        """Start the pull that is due, if any."""
        if self._cancel is None and self._enabled() and time.monotonic() >= self._free_at:
            pull = self._due(time.monotonic())
            if pull is not None:
                self._cancel = threading.Event()
                self._records.hold()
                # A daemon: closing the window does not wait for the network.
                threading.Thread(target=self._run, args=(pull, self._cancel), daemon=True).start()

    def _due(self, now) -> Pull | None:
        waiting = pulls(self._runs())
        self._pulled_at = {pull.key: self._pulled_at[pull.key] for pull in waiting if pull.key in self._pulled_at}
        for i, pull in enumerate(waiting):
            # What was never pulled by this window is due at once, except that a site that fails is left alone.
            since = now - self._pulled_at.get(pull.key, float("-inf"))
            if since >= (SHOWN_SECONDS if i == 0 else OTHERS_SECONDS) and now >= self._retry_at.get(pull.site, 0.0):
                return pull
        return None

    def _run(self, pull: Pull, cancel: threading.Event):
        from src.app.sites import transfer

        error = None
        try:
            transfer.sync(self._root, pull.site, "metrics", **pull.scope, cancel_event=cancel, cleanup=False)
        except Exception as exc:  # a site that cannot be reached, now or at all
            error = exc
        if not cancel.is_set():
            self._pulled.emit(pull, error, self._records.stamp())

    def _finished(self, pull: Pull, error, stamp):
        from src.app.sites.storage import TransferBusy

        now = time.monotonic()
        self._cancel, self._free_at = None, now + PAUSE_SECONDS
        self._records.release(stamp)
        if isinstance(error, TransferBusy):
            return  # a launch or a Sync is under way: its turn comes again after the pause
        if error is not None:
            self._failures[pull.site] = failures = self._failures.get(pull.site, 0) + 1
            wait = min(SHOWN_SECONDS * 2 ** failures, LONGEST_WAIT_SECONDS)
            self._retry_at[pull.site] = now + wait
            at = datetime.fromtimestamp(time.time() + wait).strftime("%H:%M")
            self.status_changed.emit(f"No updates from {pull.site}; trying again at {at}",
                                     str(error) or type(error).__name__)
            return
        self._failures.pop(pull.site, None)
        self._pulled_at[pull.key] = now
        self.status_changed.emit(f"Updated {datetime.now():%H:%M}",
                                 "Metrics and state of the runs on the cluster are downloaded while they train.")
        self.updated.emit(pull.runs)

    def shutdown(self):
        self._timer.stop()
        if self._cancel is not None:
            self._cancel.set()
