"""Desktop client of the detached training and queue runner.

The runner owns QProcesses and writes logs/status while no desktop is connected.
The desktop rebuilds telemetry from durable files and tails them while open.
"""
from __future__ import annotations
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from frontend.runner_manager import JobManager as RunnerManager, ACTIVE_STATUSES, FINAL_STATUSES
from src.app.workspace import WorkspacePaths
from src.app.services.config_service import LaunchError, prepare_launch
from frontend.job_runner import StatePublisher, write_json


class JobManager(RunnerManager):
    readiness_changed = pyqtSignal(bool, str)
    job_tail_drained = pyqtSignal(str)

    def __init__(self, store_path=None, python=None, project_root=None, logs_dir=None,
                 parent=None, settings_path=None, enabled_plugins_provider=None, defer_telemetry=False,
                 async_snapshots=False):
        QObject.__init__(self, parent)
        paths = WorkspacePaths(project_root) if project_root else WorkspacePaths.for_process()
        self.project_root = paths.root
        self.results_root = paths.results
        self.logs_dir = Path(logs_dir or paths.results / 'logs').resolve()
        store_path = Path(store_path or paths.jobs / 'jobs.db').resolve()
        self.store_path = store_path
        self.jobs_dir = store_path.parent
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.ipc_dir = self.jobs_dir / 'runner'
        self.ipc_dir.mkdir(mode=0o700, exist_ok=True)
        self.enabled_plugins_provider = enabled_plugins_provider
        self.jobs = {}
        self.queue_order = []
        self.queue_running = False
        self.max_parallel = None
        self._feeds = {}
        self._streamed_hardware = set()
        self._logs = {}
        self._log_offsets = {}
        self._last_hardware = {}
        self._finished_scanned = set()
        self._following_jobs = set()
        self._active_sources = {}
        self._runner_sources = {}
        self._telemetry_pending = {}
        self._source_offsets = {}
        self._telemetry_read_limits = {"max_records": 64, "max_bytes": 256 * 1024}
        self._streaming_enabled = not defer_telemetry
        self._poll_cursor = 0
        self._queue = {"running": False, "active": [], "queued": [], "finished": []}
        self._snapshot_updated = 0.0
        self._snapshot_stamp = None
        self._snapshot_owner = None
        self._snapshot_revision = None
        self._snapshot_delta = False
        self._snapshot_pending = None
        self._snapshot_reader = None
        if async_snapshots:
            from .local_backend import LocalBackend
            self._snapshot_reader = LocalBackend(self, workspace=paths)
        self._closed = False
        self._command = None
        self._command_reading = None
        self._command_timer = QTimer(self)
        self._command_timer.setInterval(50)
        self._command_timer.timeout.connect(self._poll_command)
        self.ready = False
        self.readiness_error = "Connecting to training runner…"
        self._heartbeat = self.ipc_dir / (uuid.uuid4().hex + ".client")
        self._heartbeat.write_text("3")
        self._runner_config = {'store_path': str(store_path), 'python': python,
                               'project_root': str(self.project_root), 'logs_dir': str(self.logs_dir),
                               'settings_path': str(settings_path) if settings_path else None,
                               'ipc_dir': str(self.ipc_dir)}
        self._ensure_runner()
        self._request_readiness()
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._poll)
        self.timer.start()

    def _ensure_runner(self):
        # A unique config avoids concurrent desktop startups overwriting each other's file.
        config_path = self.ipc_dir / (uuid.uuid4().hex + '.config')
        write_json(config_path, self._runner_config)
        env = os.environ.copy()
        # Runs execute experiment and Hub component code: they get no access to an MCP server's tools.
        for name in ('THETA_MCP_URL', 'THETA_MCP_TOKEN'):
            env.pop(name, None)
        source_root = str(Path(__file__).resolve().parent.parent)
        env['PYTHONPATH'] = source_root + os.pathsep + env.get('PYTHONPATH', '')
        options = {'start_new_session': True} if os.name != 'nt' else {
            'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS}
        with open(self.ipc_dir / 'runner.log', 'ab') as output:
            try:
                subprocess.Popen([sys.executable, '-m', 'frontend.job_runner', str(config_path)],
                                 cwd=source_root, env=env, stdin=subprocess.DEVNULL,
                                 stdout=output, stderr=output, **options)
            except OSError as exc:
                self.readiness_error = f"Could not start training runner: {exc}"

    def _send_request(self, method, *args, **kwargs):
        path = self.ipc_dir / (uuid.uuid4().hex + '.request')
        data = {'method': method, 'args': args, 'kwargs': kwargs}
        if self.enabled_plugins_provider is not None:
            data['plugins'] = self.enabled_plugins_provider()
        write_json(path, data)
        return path

    def _request_readiness(self):
        self._snapshot_pending = None
        self._readiness_request = self._send_request("snapshot", delta=True)
        self._readiness_deadline = time.monotonic() + 30

    def _set_readiness(self, ready, error=""):
        changed = self.ready != ready or self.readiness_error != error
        self.ready, self.readiness_error = ready, error
        self.timer.setInterval(1000 if ready else 50)
        if changed:
            from .startup import mark
            mark("runner_ready" if ready else "runner_unavailable")
            self.readiness_changed.emit(ready, error)

    def _rpc(self, method, *args, **kwargs):
        if not self.ready:
            raise LaunchError(self.readiness_error or "Training runner is connecting")
        path = self._send_request(method, *args, **kwargs)
        reply = path.with_suffix('.reply')
        deadline = time.monotonic() + 30
        while not reply.exists():
            if time.monotonic() > deadline:
                raise LaunchError('Training runner did not respond; see ' + str(self.ipc_dir / 'runner.log'))
            time.sleep(.02)
        result = json.loads(reply.read_text())
        reply.unlink(missing_ok=True)
        if 'error' in result:
            raise LaunchError(result['error'], conflict=result.get('conflict', False))
        return result['result']

    def submit_command(self, method, *args, done, delayed=None, **kwargs):
        """Send a desktop mutation and deliver its acknowledgment on the Qt thread."""
        if self._command is not None:
            done(None, "A queue command is still awaiting confirmation.")
            return
        if not self.ready:
            done(None, self.readiness_error or "Training runner is connecting.")
            return
        try:
            path = self._send_request(method, *args, **kwargs)
        except (OSError, ValueError, TypeError) as exc:
            done(None, str(exc))
            return
        def complete(result, error):
            if method == "launch" and isinstance(result, dict) and result.get("job_id"):
                self._following_jobs.add(result["job_id"])
            done(result, error)

        self._command = (path, time.monotonic() + 30, complete, delayed)
        self._command_timer.start()

    def _poll_command(self):
        if self._command is None:
            return
        path, deadline, done, delayed = self._command
        reply = path.with_suffix(".reply")
        reader = getattr(self, "_snapshot_reader", None)
        if reader is not None:
            if self._command_reading == path:
                return
            if reply.is_file():
                self._command_reading = path

                def received(response, error):
                    self._command_reading = None
                    if self._command is not None and self._command[0] == path:
                        if error:
                            response = {"error": f"Could not read the queue action confirmation: {error}"}
                        self._complete_command(reply, done, response)

                reader.prepare_view(lambda: json.loads(reply.read_text()), received)
                return
        try:
            if reader is not None:
                raise FileNotFoundError(reply)
            response = json.loads(reply.read_text())
        except FileNotFoundError:
            if time.monotonic() >= deadline and delayed is not None:
                self._command = (path, deadline, done, None)
                delayed("The runner has not confirmed the queue action yet. Waiting for its reply.")
            # The runner deletes the request only after publishing its reply. If
            # both are gone, a late reply may have expired while the app slept.
            if time.monotonic() < deadline or path.exists() or reply.exists():
                return
            response = {"error": "Queue action confirmation expired. Check the current queue state."}
        except (OSError, ValueError) as exc:
            response = {"error": f"Could not read the queue action confirmation: {exc}"}
        self._complete_command(reply, done, response)

    def _complete_command(self, reply, done, response):
        if not isinstance(response, dict) or not ({"result", "error"} & response.keys()):
            response = {"error": "The runner returned an invalid queue action confirmation."}
        self._command_timer.stop()
        self._command = None
        try:
            reply.unlink(missing_ok=True)
        except OSError:
            pass
        done(response.get("result"), response.get("error"))

    def _refresh(self, emit=True, cached=False):
        if cached:
            path = self.ipc_dir / "state.json"
            stat = path.stat()
            stamp = stat.st_ino, stat.st_mtime_ns, stat.st_size
            if stamp == getattr(self, "_snapshot_stamp", None):
                if time.time() - self._snapshot_updated > 5:
                    raise LaunchError("Training runner is unavailable")
                return
            data = json.loads(path.read_text())
            if time.time() - data.get("updated", 0) > 5:
                raise LaunchError("Training runner is unavailable")
            if data["updated"] <= self._snapshot_updated:
                self._snapshot_stamp = stamp
                return
            if getattr(self, "_command", None) is not None:
                self._poll_command()
            self._apply_snapshot(data, emit)
            self._snapshot_updated = data["updated"]
            self._snapshot_stamp = stamp
            return
        else:
            requested_at = time.time()
            if getattr(self, "_snapshot_delta", False):
                data = self._rpc("snapshot", delta=True)
                self._snapshot_pending = None  # An older worker read may still be in progress.
                self._set_snapshot_protocol(data)
            else:
                data = self._rpc("snapshot")
            self._snapshot_updated = requested_at
        self._apply_snapshot(data, emit)

    def _apply_snapshot(self, data, emit=True):
        # Validate completely before replacing the last known-good state.
        jobs = {job["job_id"]: job for job in data["jobs"]}
        queue = dict(data["queue"])
        if not isinstance(queue.get("running"), bool) or not all(
            isinstance(queue.get(key), list) for key in ("active", "queued", "finished")
        ):
            raise ValueError("Invalid runner queue snapshot")
        queue_order = [job["job_id"] for job in queue["queued"]]
        max_parallel = data["max_parallel"]
        sources = data.get("sources", {})
        if not isinstance(sources, dict):
            raise ValueError("Invalid runner telemetry sources")
        if queue.get('hierarchy_version', 0) < 2:
            queue["active"] = [item for job in jobs.values() if job.get('status') in ACTIVE_STATUSES
                               for item in self._execution_queue_items(self.public(job))]
        old, previous_queue = self.jobs, self._queue
        self.jobs, self._queue = jobs, queue
        self._runner_sources = sources
        self._following_jobs.intersection_update(jobs)
        self._following_jobs.update(job_id for job_id, job in jobs.items() if job.get("status") in ACTIVE_STATUSES)
        self._telemetry_pending = {key: value for key, value in self._telemetry_pending.items() if key in jobs}
        if hasattr(self, "_source_offsets"):
            self._source_offsets = {key: value for key, value in self._source_offsets.items() if key in jobs}
        self.queue_order = queue_order
        self.queue_running = queue["running"]
        self.max_parallel = max_parallel
        if emit:
            for key, job in self.jobs.items():
                if (self._snapshot_reader is not None and key not in old
                        and job.get("status") in FINAL_STATUSES and key not in self._following_jobs):
                    continue  # Reconnect reconciles the archive in bulk.
                if old.get(key) != job:
                    self.job_changed.emit(self.public(job))
            if previous_queue != self._queue:
                self.queue_changed.emit(self._queue)

    def _lose_snapshot(self, error):
        if self.ready:
            self._request_readiness()
        self._set_readiness(False, str(error))

    def _read_snapshot(self, path, received):
        self._read_runner_state(lambda: json.loads(path.read_text()), received)

    def _read_runner_state(self, read, received):
        if self._snapshot_pending is not None:
            return
        pending = self._snapshot_pending = object()

        def complete(data, error):
            if self._closed or pending is not self._snapshot_pending:
                return
            self._snapshot_pending = None
            try:
                if error:
                    raise LaunchError(error)
                received(data)
            except (LaunchError, OSError, ValueError, KeyError, TypeError) as exc:
                self._lose_snapshot(exc)

        if self._snapshot_reader is None:
            try:
                data = read()
            except (OSError, ValueError) as exc:
                complete(None, str(exc))
            else:
                complete(data, None)
        else:
            self._snapshot_reader.prepare_view(read, complete)

    def _ready_reply(self, reply, response):
        reply.unlink(missing_ok=True)
        if "error" in response:
            raise LaunchError(response["error"])
        data = response["result"]
        self._apply_snapshot(data)
        self._set_snapshot_protocol(data)
        self._snapshot_stamp = None
        self._snapshot_updated = data.get("updated", time.time())
        self._set_readiness(True)

    def _set_snapshot_protocol(self, data):
        self._snapshot_owner = data.get("snapshot_owner")
        self._snapshot_revision = data.get("snapshot_revision")
        self._snapshot_delta = self._snapshot_revision is not None

    def _read_deltas(self, owner, first, last):
        if last - first >= StatePublisher.HISTORY or last < first:
            raise LaunchError("Refreshing runner state after missing updates")
        changed, removed, state = {}, set(), {}
        for revision in range(first, last + 1):
            delta = json.loads(StatePublisher.delta_path(self.ipc_dir, revision).read_text())
            if delta["owner"] != owner or delta["revision"] != revision:
                raise LaunchError("Refreshing runner state after missing updates")
            for job_id in delta["removed"]:
                removed.add(job_id)
                changed.pop(job_id, None)
            for job in delta["jobs"]:
                job_id = job["job_id"]
                removed.discard(job_id)
                changed[job_id] = job
            state.update(delta["state"])
        return changed, removed, state

    def _apply_deltas(self, update, revision):
        changed, removed, state = update
        queue = state.get("queue", self._queue)
        sources = state.get("sources", self._runner_sources)
        if not isinstance(queue.get("running"), bool) or not all(
            isinstance(queue.get(key), list) for key in ("active", "queued", "finished")
        ) or not isinstance(sources, dict):
            raise ValueError("Invalid runner queue update")
        order = [job["job_id"] for job in queue["queued"]]
        previous_queue = self._queue

        for key in removed:
            self.jobs.pop(key, None)
            self._following_jobs.discard(key)
            self._finished_scanned.discard(key)
            self._telemetry_pending.pop(key, None)
            self._source_offsets.pop(key, None)
        old = {key: self.jobs.get(key) for key in changed}
        self.jobs.update(changed)
        self._following_jobs.update(key for key, job in changed.items() if job.get("status") in ACTIVE_STATUSES)
        self._queue = queue
        self._runner_sources = sources
        self.queue_order = order
        self.queue_running = queue["running"]
        self.max_parallel = state.get("max_parallel", self.max_parallel)
        self._snapshot_revision = revision
        for key, job in changed.items():
            if old[key] != job:
                self.job_changed.emit(self.public(job))
        if previous_queue != queue:
            self.queue_changed.emit(queue)

    def _refresh_published(self):
        if self._snapshot_owner:
            heartbeat = json.loads((self.ipc_dir / "heartbeat.json").read_text())
            if heartbeat["owner"] != self._snapshot_owner or time.time() - heartbeat["updated"] > 5:
                raise LaunchError("Training runner is unavailable")
            if heartbeat["revision"] == self._snapshot_revision:
                return
            if self._snapshot_delta:
                first, last = self._snapshot_revision + 1, heartbeat["revision"]
                self._read_runner_state(lambda: self._read_deltas(heartbeat["owner"], first, last),
                                        lambda update: self._apply_deltas(update, last))
                return

            def received(data):
                if data["owner"] != heartbeat["owner"] or data["revision"] < heartbeat["revision"]:
                    raise LaunchError("Training runner state changed during reconnect")
                if data["updated"] > self._snapshot_updated:
                    self._apply_snapshot(data["snapshot"])
                    self._snapshot_updated = data["updated"]
                self._snapshot_revision = data["revision"]

            self._read_snapshot(self.ipc_dir / "state-v2.json", received)
            return
        if self._snapshot_reader is None:
            self._refresh(cached=True)
            return
        path = self.ipc_dir / "state.json"
        stat = path.stat()
        if time.time() - stat.st_mtime > 5:
            raise LaunchError("Training runner is unavailable")
        stamp = stat.st_ino, stat.st_mtime_ns, stat.st_size
        if stamp != self._snapshot_stamp:
            def received(data):
                if time.time() - data["updated"] > 5:
                    raise LaunchError("Training runner is unavailable")
                if data["updated"] > self._snapshot_updated:
                    self._apply_snapshot(data)
                    self._snapshot_updated = data["updated"]
                self._snapshot_stamp = stamp

            self._read_snapshot(path, received)

    def _poll(self):
        if self._closed:
            return
        try:
            self._heartbeat.touch()
            if not self.ready:
                reply = self._readiness_request.with_suffix(".reply")
                if reply.is_file():
                    self._read_snapshot(reply, lambda response: self._ready_reply(reply, response))
                    return  # state.json may be published just after this reply.
                elif time.monotonic() >= self._readiness_deadline:
                    self._readiness_request.unlink(missing_ok=True)
                    self._set_readiness(False, "Training runner did not respond; see " + str(self.ipc_dir / "runner.log"))
                    self._request_readiness()
                    self._ensure_runner()  # Owner lock makes retries safe while a live runner is busy.
                if not self.ready:
                    return
            self._refresh_published()
        except (LaunchError, OSError, ValueError, KeyError, TypeError) as exc:
            # Retain jobs while reconnecting; an unavailable runner must never
            # cause the desktop to mark its jobs interrupted.
            self._lose_snapshot(exc)
            return
        if not self.ready or not self._streaming_enabled:
            return
        deadline = time.monotonic() + .025
        items = [(key, self.jobs[key]) for key in sorted(self._following_jobs)
                 if key in self.jobs and key not in self._finished_scanned]
        if items:
            cursor = self._poll_cursor % len(items)
            items = items[cursor:] + items[:cursor]
        try:
            for job_id, job in items:
                self._poll_cursor += 1
                # Archives belong to Results. Only follow jobs observed live by
                # this desktop, including their final tail after completion.
                if job.get('started') and (job.get('status') in ACTIVE_STATUSES or
                        (job_id in self._following_jobs and job_id not in self._finished_scanned)):
                    self._scan_metrics(job_id, deadline)
                    self._sample_hardware(job_id)
                    path = self.jobs_dir / f'{job_id}.log'
                    offset = self._log_offsets.get(job_id, 0)
                    try:
                        with path.open('rb') as stream:
                            stream.seek(offset)
                            from src.app.services.metrics import _read_batch
                            raw, log_pending = _read_batch(stream, max_bytes=64 * 1024)
                            self._telemetry_pending[job_id] = self._telemetry_pending.get(job_id, False) or log_pending
                        end = raw.rfind(b'\n') + 1
                        self._log_offsets[job_id] = offset + end
                        lines = raw[:end].decode('utf-8', errors='replace').splitlines()
                        if lines:
                            self._logs[job_id] = (self._logs.get(job_id, []) + lines)[-20000:]
                            self.job_output.emit(job_id, lines)
                    except OSError:
                        pass
                    if job.get("status") in FINAL_STATUSES and not self._telemetry_pending.get(job_id):
                        self._finished_scanned.add(job_id)
                        self._following_jobs.discard(job_id)
                        self.job_tail_drained.emit(job_id)
                if time.monotonic() >= deadline:
                    break
            self.timer.setInterval(50 if any(self._telemetry_pending.values()) or len(items) > 0 and time.monotonic() >= deadline else 1000)
        except (LaunchError, OSError, ValueError, KeyError, TypeError):
            # A bad telemetry/log file does not mean the queue owner disconnected.
            self.timer.setInterval(1000)
            return

    def _scan_metrics(self, job_id, deadline=None):
        # A first read replaces persisted desktop history rather than appending duplicates.
        job = self.jobs[job_id]
        published = self._runner_sources.get(job_id)
        sources = (self._run_sources(job) if published is None else
                   [(label, Path(path), agent, version, status) for label, path, agent, version, status in published])
        self._active_sources[job_id] = {label for label, *_path, status in sources if status == "running"}
        sources = [source for source in sources if source[4] not in ("queued", "pending")]
        offsets = getattr(self, "_source_offsets", None)
        signature = tuple(sources)
        previous, reset_offset, read_offset = (
            offsets.pop(job_id, (None, 0, 0)) if offsets is not None else (None, 0, 0))
        if previous != signature:
            reset_offset = read_offset = 0
        for index in range(reset_offset, len(sources)):
            label = sources[index][0]
            if (job_id, label) not in self._feeds:
                self.job_records.emit(job_id, label, [], True)
                self.job_metrics.emit(job_id, label, [], True)
                if offsets is not None and deadline is not None and time.monotonic() >= deadline:
                    offsets[job_id] = signature, index + 1, read_offset
                    self._telemetry_pending[job_id] = True
                    return
        for index in range(read_offset, len(sources)):
            super()._scan_metrics(job_id, sources[index:index + 1])
            if (offsets is not None and deadline is not None and time.monotonic() >= deadline
                    and index + 1 < len(sources)):
                offsets[job_id] = signature, len(sources), index + 1
                break
        self._telemetry_pending[job_id] = (offsets is not None and job_id in offsets) or any(
            getattr(self._feeds.get((job_id, source[0])), "pending", False) for source in sources)

    def active_source_labels(self, job_id):
        return self._active_sources.get(job_id, ())

    def start_streaming(self):
        self._streaming_enabled = True

    def launch_claims(self):
        """Queued and running jobs' results folders, as the launch check needs them (plain data, safe to
        send to a process)."""
        return [{key: job.get(key) for key in ('job_id', 'status', 'group', 'experiment_id')}
                for job in self.jobs.values() if job.get('status') in ('queued', *ACTIVE_STATUSES)]

    def launch(self, experiment, overrides=None, queue=False, overwrite=False, plan=None):
        """Start or queue a run. The desktop passes the `plan` its validation process prepared, so the
        GUI thread never composes; without one it is prepared here (headless callers and tests)."""
        self._refresh()
        if plan is None:
            plan = prepare_launch(experiment, overrides, overwrite=overwrite, active_jobs=self.launch_claims())
        result = self._rpc('launch', experiment, overrides, queue=queue, overwrite=overwrite, _plan=plan)
        # A short job can finish before the next snapshot. Its final output
        # still belongs to this client even if it was never observed running.
        self._following_jobs.add(result['job_id'])
        self._refresh()
        return result

    def cancel(self, job_id, target=""):
        if job_id not in self.jobs:
            raise KeyError(job_id)
        result = self._rpc('cancel', job_id, target)
        self._refresh()
        return result

    def move(self, job_id, position):
        result = self._rpc('move', job_id, position)
        self._refresh()
        return result

    def start_queue(self):
        result = self._rpc('start_queue')
        self._refresh()
        return result

    def pause_queue(self):
        result = self._rpc('pause_queue')
        self._refresh()
        return result

    def set_max_parallel(self, count):
        self._rpc('set_max_parallel', count)
        self._refresh()

    def queue_state(self):
        return self._queue

    def replay_history(self, job_ids):
        """Replay telemetry that arrived before saved desktop records were loaded."""
        for job_id in job_ids:
            if not job_id:
                continue
            self._finished_scanned.discard(job_id)
            for key in list(self._feeds):
                if key[0] == job_id:
                    self._feeds.pop(key, None)
            self._log_offsets.pop(job_id, None)
            self._logs.pop(job_id, None)

    def focus_replicate(self, job_id, replicate_label):
        self._scan_metrics(job_id)

    def shutdown(self):
        """Disconnect the desktop; the runner and its queue keep running."""
        self._closed = True
        if self._snapshot_reader is not None:
            self._snapshot_reader.shutdown()
        self._command_timer.stop()
        self._command = None
        self.timer.stop()
        self._heartbeat.unlink(missing_ok=True)
        self._readiness_request.unlink(missing_ok=True)
        self._readiness_request.with_suffix(".reply").unlink(missing_ok=True)
