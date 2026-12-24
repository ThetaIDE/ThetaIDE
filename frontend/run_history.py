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
        ticket = self.store.reserve_save(run_id)
        self._save_requests[run_id] = deepcopy(run), ticket, done
        if run_id not in self._saving:
            self._save_next(run_id)

    def _save_next(self, run_id):
        request = self._save_requests.pop(run_id, None)
        if request is None:
            self._saving.discard(run_id)
            return
        snapshot, ticket, done = request
        self._saving.add(run_id)
        self._submit(self.store.save_snapshot, snapshot, ticket,
                     callback=lambda _data, error: self._saved(run_id, done, error))

    def _saved(self, run_id, done, error):
        self._save_next(run_id)
        done(error)
        if not self.saving:
            self.saves_finished.emit()

    @property
    def saving(self):
        return bool(self._saving)

    def shutdown(self):
        self._alive = False  # A late worker may finish, but cannot mutate a closing window.
