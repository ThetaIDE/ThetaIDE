"""Load and save desktop run records without blocking the window."""
from copy import deepcopy

from PyQt6.QtCore import pyqtSignal

from .local_backend import LocalBackend


class RunHistoryLoader(LocalBackend):
    loaded = pyqtSignal(list, list)
    saves_finished = pyqtSignal()

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self._started = False
        self._save_requests = {}
        self._saving = set()
        self._metric_reads = {}

    def start(self):
        if not self._started:
            self._started = True
            self._submit(self.store.load_summaries, callback=self._received)

    def _received(self, data, error):
        if error:
            self.loaded.emit([], [f"Could not load run history: {error}"])
        else:
            self.loaded.emit(*data)

    def save_run(self, run, done):
        run_id = run["id"]
        # Metric points are appended or replaced by the GUI. Existing points are immutable.
        snapshot = deepcopy({key: value for key, value in run.items() if key != "metrics"})
        points = run["metrics"]
        ticket = self.store.reserve_save(run_id)
        if run["status"] == "running" and not run["simulated"]:
            request = self.store.checkpoint_live, (snapshot, points, len(points), ticket), done
        else:
            snapshot["metrics"] = list(points)
            request = self.store.save_snapshot, (snapshot, ticket), done
        self._save_requests[run_id] = request
        if run_id not in self._saving:
            self._save_next(run_id)

    def _save_next(self, run_id):
        request = self._save_requests.pop(run_id, None)
        if request is None:
            self._saving.discard(run_id)
            return
        save, args, done = request
        self._saving.add(run_id)
        self._submit(save, *args,
                     callback=lambda _data, error: self._saved(run_id, done, error))

    def _saved(self, run_id, done, error):
        self._save_next(run_id)
        done(error)
        if not self.saving:
            self.saves_finished.emit()

    def load_metrics(self, run, done):
        from .model import load_run_metrics
        key = run["id"], run["_metrics_deferred"]
        if key in self._metric_reads:
            self._metric_reads[key] = done
            return
        self._metric_reads[key] = done
        snapshot = {"id": key[0], "_metrics_deferred": key[1]}
        self._submit(load_run_metrics, snapshot,
                     callback=lambda data, error: self._metric_reads.pop(key)(data, error))

    @property
    def saving(self):
        return bool(self._saving)

    def shutdown(self):
        self._alive = False  # A late worker may finish, but cannot mutate a closing window.
