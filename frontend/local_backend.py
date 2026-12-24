"""Config composition and the run catalog, called in-process instead of over HTTP.

Catalog/file calls run serially on a background thread. The desktop isolates
validation in a private interpreter with a separate serial queue; the default
in-process mode retains one shared queue for Hydra. Callbacks receive (data,
error) on the GUI thread.
"""
from __future__ import annotations

from typing import Any, Callable
import time
from functools import partial

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

from src.app.services import catalog, config_service
from .trash import move_to_trash

Callback = Callable[[Any, "str | None"], None]


class _Relay(QObject):
    """Carries a worker's result back to the GUI thread (signals are queued across threads)."""

    done = pyqtSignal(object, object)


class _Call(QRunnable):
    def __init__(self, fn, args, relay, current=None):
        super().__init__()
        self.fn, self.args, self.relay = fn, args, relay
        self.current = current

    def run(self):
        try:
            data, error = (self.fn(*self.args), None) if self.current is None or self.current() else (None, None)
        except Exception as exc:  # reported to the caller, like an HTTP error used to be
            data, error = None, str(exc).strip() or type(exc).__name__
        try:
            self.relay.done.emit(data, error)
        except RuntimeError:
            pass


class LocalBackend(QObject):
    def __init__(self, parent=None, *, isolate_validation=False, workspace=None):
        super().__init__(parent)
        from src.app.workspace import WorkspacePaths
        self.paths = workspace or WorkspacePaths.for_process()
        self._validator = None
        if isolate_validation:
            from .validation_process import ValidationProcess
            self._validator = ValidationProcess(workspace=self.paths)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._history_pool = QThreadPool(self)
        self._history_pool.setMaxThreadCount(1)
        self._view_pool = QThreadPool(self)
        self._view_pool.setMaxThreadCount(1)
        from .live_run import LiveRunCache
        self._monitor_cache = LiveRunCache(snapshots=True)
        self._validation_pool = QThreadPool(self) if isolate_validation else None
        if self._validation_pool is not None:
            self._validation_pool.setMaxThreadCount(1)
        self._relays: set[_Relay] = set()
        self._compose_generation = 0
        self._config_scan = {}
        self._run_list_requests = {}
        self._run_inventory = None
        # A call can still be running when the window that asked for it is closed. Its result must then
        # be dropped: calling back into deleted widgets raises inside a slot, and PyQt aborts on that.
        self._alive = True
        self.destroyed.connect(self._mark_destroyed)

    def _mark_destroyed(self, *_):
        self.shutdown()

    def shutdown(self):
        self._alive = False
        self.cancel_compose()
        if self._validator is not None:
            self._validator.shutdown()

    def _submit(self, fn, *args, callback: Callback, current=None, pool=None):
        relay = _Relay()
        self._relays.add(relay)

        def deliver(data, error, relay=relay):
            self._relays.discard(relay)
            if not self._alive or (current is not None and not current()):
                return
            try:
                callback(data, error)
            except RuntimeError as exc:  # the caller's widgets were deleted while the call ran
                if "has been deleted" not in str(exc):
                    raise

        relay.done.connect(deliver)
        (self.pool if pool is None else pool).start(_Call(fn, args, relay, current))

    def config_schema(self, callback: Callback):
        if self._validator is not None:
            self._submit(self._validator.call, "schema", callback=callback, pool=self._validation_pool)
        else:
            self._submit(partial(config_service.config_schema, workspace=self.paths), callback=callback)

    def compose(self, experiment: str, overrides: list[str], callback: Callback, draft_yaml: str | None = None):
        self.cancel_compose()
        generation = self._compose_generation
        fn = partial(config_service.compose_report, workspace=self.paths) if self._validator is None else lambda *args: self._validator.call("compose", *args)
        self._submit(fn, experiment, list(overrides), draft_yaml, callback=callback,
                     current=lambda: self._alive and generation == self._compose_generation, pool=self._validation_pool)

    def prepare_launch(self, experiment: str, overrides: list[str], overwrite: bool, active_jobs: list[dict],
                       callback: Callback):
        """The launch check (config_service.prepare_launch), off the GUI thread; the callback gets the plan."""
        if self._validator is not None:
            fn = lambda *args: self._validator.call("launch", *args)
        else:
            fn = lambda experiment, overrides, overwrite, active_jobs: config_service.prepare_launch(
                experiment, overrides, overwrite=overwrite, active_jobs=active_jobs, workspace=self.paths)
        self._submit(fn, experiment, list(overrides), overwrite, list(active_jobs),
                     callback=callback, pool=self._validation_pool)

    def cancel_compose(self):
        """Discard queued and late validation results; never interrupt Hydra mid-call."""
        self._compose_generation += 1

    def list_runs(self, callback: Callback, *, completed_only=False):
        waiting = self._run_list_requests.setdefault(completed_only, [])
        waiting.append(callback)
        if len(waiting) > 1:
            return

        def received(data, error):
            if not completed_only and data is not None:
                self._run_inventory = {(item["group"], item["experiment_id"]): item for item in data["runs"]}
            for reply in self._run_list_requests.pop(completed_only, []):
                reply(data, error)

        self._submit(lambda: {"runs": catalog.list_runs(completed_only=completed_only, workspace=self.paths)},
                     callback=received)

    def refresh_run_listing(self, targets, callback: Callback, *, branches=()):
        if self._run_inventory is None:
            self.list_runs(callback)
            return
        targets = frozenset(targets)
        branches = tuple(branches)

        def received(entries, error):
            if error:
                callback(None, error)
                return
            replaced = set(targets)
            if branches:
                for key in self._run_inventory:
                    relative = "/".join(key)
                    if any(not branch or relative == branch or relative.startswith(branch + "/") for branch in branches):
                        replaced.add(key)
            updated = {(item["group"], item["experiment_id"]): item for item in entries}
            removed = (replaced - updated.keys()) & self._run_inventory.keys()
            for key in removed:
                self._run_inventory.pop(key)
            self._run_inventory.update(updated)
            callback({"runs": list(self._run_inventory.values()), "updated_runs": entries,
                      "removed_runs": removed}, None)

        def read():
            if branches:
                return catalog.list_runs(workspace=self.paths, targets=targets, branches=branches)
            return catalog.list_runs(workspace=self.paths, targets=targets)

        self._submit(read, callback=received)

    def config_revision(self, root, callback: Callback):
        from .config_model import config_fingerprint
        self._submit(lambda: config_fingerprint(root, workspace=self.paths, memo=self._config_scan,
                                                include_recipes=False), callback=callback)

    def prepare_view(self, prepare, callback: Callback, *, current=None):
        self._submit(prepare, callback=callback, current=current, pool=self._view_pool)

    def results_table(self, source, callback: Callback):
        from .results.data import MetricTable

        def read():
            data = catalog.run_metrics(source.group, source.experiment_id, source.agent,
                                       source.version or None, 0, True, workspace=self.paths)
            return MetricTable.from_rows(data.get("metrics") or [], data.get("columns")), data.get("version")

        self._submit(read, callback=callback)

    def monitor_history(self, logs_dir, run, job, callback: Callback):
        from .live_run import load_monitor_history
        self._submit(load_monitor_history, self._monitor_cache, self.paths, logs_dir, run, job,
                     callback=callback, pool=self._history_pool)

    def archive_run(self, group: str, experiment_id: str, destination: str, callback: Callback):
        self._submit(partial(catalog.archive_run, workspace=self.paths), group, experiment_id, destination, callback=callback)

    def save_to_knowledge_archive(self, directory, entries, callback: Callback):
        from src.app.services.knowledge_archive import save_entries

        self._submit(save_entries, directory, entries, callback=callback)

    def restore_from_knowledge_archive(self, item, folder, callback: Callback):
        from src.app.services.knowledge_archive import restore_entry

        self._submit(partial(restore_entry, folder=folder), item, callback=callback)

    def delete_run(self, group: str, experiment_id: str, callback: Callback):
        self._submit(partial(catalog.delete_run, workspace=self.paths), group, experiment_id, move_to_trash, callback=callback)

    def rename_results(self, kind: str, group: str, experiment_id: str, new_name: str, callback: Callback):
        from src.app.services.result_rename import rename_results
        self._submit(partial(rename_results, workspace=self.paths), kind, group, experiment_id, new_name, callback=callback)

    def archive_group(self, group: str, destination: str, callback: Callback):
        self._submit(partial(catalog.archive_group, workspace=self.paths), group, destination, callback=callback)

    def delete_group(self, group: str, callback: Callback):
        self._submit(partial(catalog.delete_group, workspace=self.paths), group, move_to_trash, callback=callback)

    def run_metrics(self, group: str, experiment_id: str, agent: str, callback: Callback,
                    version: str | None = None, since: int = 0, *, completed_only=False):
        self._submit(partial(catalog.run_metrics, workspace=self.paths), group, experiment_id, agent, version, since, completed_only, callback=callback)

    def run_manifest(self, group: str, experiment_id: str, callback: Callback, *, completed_only=False):
        """Every artifact a run produced (catalog.run_manifest)."""
        self._submit(partial(catalog.run_manifest, workspace=self.paths), group, experiment_id, completed_only, callback=callback)

    def run_file(self, group: str, experiment_id: str, path: str, callback: Callback):
        """One artifact's bytes, by the path its manifest lists (catalog.read_run_file)."""
        self._submit(partial(catalog.read_run_file, workspace=self.paths), group, experiment_id, path, callback=callback)

    def rename_run_file(self, group: str, experiment_id: str, path: str, new_name: str, callback: Callback):
        self._submit(partial(catalog.rename_run_file, workspace=self.paths), group, experiment_id, path, new_name, callback=callback)

    def delete_run_file(self, group: str, experiment_id: str, path: str, callback: Callback):
        self._submit(partial(catalog.delete_run_file, workspace=self.paths), group, experiment_id, path, move_to_trash, callback=callback)

    def wait(self, msecs: int = 30000) -> bool:
        """Block until queued calls finish (tests and shutdown)."""
        started = time.monotonic()
        for pool in (self.pool, self._history_pool, self._view_pool, self._validation_pool):
            if pool is not None:
                remaining = -1 if msecs < 0 else max(0, msecs - int((time.monotonic() - started) * 1000))
                if not pool.waitForDone(remaining):
                    return False
        return True
