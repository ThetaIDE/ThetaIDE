"""Detached queue owner. Requests and replies are atomic files in a private workspace directory."""
from __future__ import annotations
import json
import logging
import sys
import time
import uuid
from copy import deepcopy
from pathlib import Path
from PyQt6.QtCore import QCoreApplication, QLockFile, QTimer
from frontend.runner_manager import JobManager


def write_json(path, value):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value), encoding='utf-8')
    temporary.replace(path)


class StatePublisher:
    """Publish a payload only when its contents change. Heartbeats stay small."""

    HISTORY = 16

    def __init__(self, directory):
        self.directory = directory
        self.jobs = {}
        self.state = {}
        self.revision = 0
        self._legacy_revision = None
        self.owner = uuid.uuid4().hex

    @classmethod
    def delta_path(cls, directory, revision):
        return directory / f"delta-{revision % cls.HISTORY}.json"

    def publish(self, snapshot=None, *, compatibility=True):
        if snapshot is not None:
            jobs = {job["job_id"]: job for job in snapshot["jobs"]}
            removed = self.jobs.keys() - jobs.keys()
            changed = {key: deepcopy(job) for key, job in jobs.items() if self.jobs.get(key) != job}
            state = {key: deepcopy(value) for key, value in snapshot.items()
                     if key not in ("updated", "jobs") and (key not in self.state or self.state[key] != value)}
            if changed or removed or state:
                revision = self.revision + 1
                if self.revision:
                    write_json(self.delta_path(self.directory, revision),
                               {"owner": self.owner, "revision": revision,
                                "jobs": list(changed.values()), "removed": sorted(removed), "state": state})
                for key in removed:
                    self.jobs.pop(key)
                self.jobs.update(changed)
                self.state.update(state)
                self.revision = revision
        if compatibility and self.revision != self._legacy_revision:
            write_json(self.directory / "state-v2.json",
                       {"owner": self.owner, "revision": self.revision, "updated": time.time(),
                        "snapshot": {**self.state, "jobs": list(self.jobs.values())}})
            self._legacy_revision = self.revision
        write_json(self.directory / "heartbeat.json",
                   {"owner": self.owner, "revision": self.revision, "updated": time.time()})


class RunnerLifecycle:
    """Check shutdown independently of queue/IPC failures and limit error output."""

    def __init__(self, directory, manager, app):
        self.directory = directory
        self.manager = manager
        self.app = app
        self.last_request = time.monotonic()
        self.last_error = float('-inf')

    def should_stop(self):
        # Temporary test/preview workspaces can be removed before the idle grace
        # period expires. Never keep writing to their now-unlinked log files.
        if not self.directory.is_dir():
            return True
        connected = False
        for path in self.directory.glob('*.client'):
            try:
                connected = connected or time.time() - path.stat().st_mtime < 60
            except FileNotFoundError:
                pass
        return (not self.manager.is_busy() and not connected
                and time.monotonic() - self.last_request > 60)

    def update(self, tick):
        try:
            # A failed snapshot or resource update must not bypass idle shutdown.
            if self.should_stop():
                self.app.quit()
                return
            tick()
        except Exception:
            now = time.monotonic()
            if now - self.last_error >= 60:
                self.last_error = now
                logging.exception('Runner update failed')


def main():
    config_path = Path(sys.argv[1])
    config = json.loads(config_path.read_text())
    config_path.unlink(missing_ok=True)
    directory = Path(config.pop('ipc_dir'))
    app = QCoreApplication(sys.argv[:1])
    lock = QLockFile(str(directory / 'owner.lock'))
    if not lock.tryLock(0):
        return
    manager = JobManager(**config)
    allowed = {'site_launch', 'launch', 'cancel', 'move', 'start_queue', 'pause_queue', 'set_max_parallel'}
    lifecycle = RunnerLifecycle(directory, manager, app)
    publisher = StatePublisher(directory)
    last_snapshot = [0.0]
    dirty = True
    previous_live = None

    def mark_dirty(*_):
        nonlocal dirty
        dirty = True

    manager.job_changed.connect(mark_dirty)
    manager.queue_changed.connect(mark_dirty)

    def snapshot():
        queue = manager.queue_state()
        relevant = {job["job_id"] for job in (*queue["active"], *queue["finished"])}
        manager._observed_sources = {job_id: sources for job_id, sources in manager._observed_sources.items()
                                     if job_id in relevant}
        return {'jobs': list(manager.jobs.values()), 'queue': queue, 'max_parallel': manager.max_parallel,
                'sources': {job_id: [(label, str(path), agent, version, status)
                                     for label, path, agent, version, status in sources]
                            for job_id, sources in manager._observed_sources.items()},
                'updated': time.time()}

    def tick():
        nonlocal dirty, previous_live
        for request in sorted(directory.glob('*.request'), key=lambda path: (path.stat().st_mtime_ns, path.name)):
            lifecycle.last_request = time.monotonic()
            try:
                data = json.loads(request.read_text())
                method = data['method']
                if method == 'snapshot':
                    result = snapshot()
                    result["snapshot_owner"] = publisher.owner
                    if data.get("kwargs", {}).get("delta"):
                        publisher.publish({key: value for key, value in result.items() if key != "snapshot_owner"},
                                          compatibility=False)
                        result["snapshot_revision"] = publisher.revision
                elif method in allowed:
                    plugins = data.get('plugins')
                    if plugins is not None:
                        manager.enabled_plugins_provider = lambda p=plugins: p
                    kwargs = data.get('kwargs', {})
                    if method == 'site_launch' or (method == 'launch' and kwargs.get('queue')):
                        kwargs['_request_id'] = request.stem
                    result = getattr(manager, method)(*data.get('args', []), **kwargs)
                else:
                    raise ValueError('Unknown runner command')
                reply = {'result': result}
            except Exception as exc:
                reply = {'error': str(exc), 'conflict': getattr(exc, 'conflict', False)}
            write_json(request.with_suffix('.reply'), reply)
            request.unlink(missing_ok=True)
        manager.resource_tick()
        if time.monotonic() - last_snapshot[0] >= 1:
            last_snapshot[0] = time.monotonic()
            # Reconcile files even when filesystem notifications were coalesced.
            manager._on_path_changed('')
            # Pipelines started from a terminal join the jobs this desktop follows.
            manager.adopt_terminal_runs()
            live = (len(manager.jobs), manager.queue_running, manager.max_parallel, manager.waiting_reason,
                    {key: tuple(sources) for key, sources in manager._observed_sources.items()})
            state = snapshot() if dirty or live != previous_live else None
            clients = set()
            for client in directory.glob("*.client"):
                try:
                    if time.time() - client.stat().st_mtime < 60:
                        clients.add(client.read_text())
                except FileNotFoundError:
                    continue
            publisher.publish(state, compatibility="2" in clients)
            previous_live = (len(manager.jobs), manager.queue_running, manager.max_parallel, manager.waiting_reason,
                             {key: tuple(sources) for key, sources in manager._observed_sources.items()})
            dirty = False
            if clients - {"2", "3"} or not (directory / "state.json").exists():
                write_json(directory / "state.json", state if state is not None else snapshot())
        # Remove replies left behind by a client that exited during a request.
        for reply in directory.glob('*.reply'):
            try:
                if time.time() - reply.stat().st_mtime > 120:
                    reply.unlink(missing_ok=True)
            except FileNotFoundError:
                pass
    def safe_tick():
        lifecycle.update(tick)

    timer = QTimer()
    timer.timeout.connect(safe_tick)
    timer.start(100)
    app.exec()


if __name__ == '__main__':
    main()
