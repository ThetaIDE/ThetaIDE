"""Fetches run listings, manifests, metrics and artifact files for the Results panel, and caches them."""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal

from .data import Manifest, MetricTable, Source

FILE_CACHE_SIZE = 40  # artifact previews kept in memory


class ResultsLoader(QObject):
    """Reads results/ for the Results panel through the window's LocalBackend.

    `backend` runs src/app/services.catalog on its background thread and calls back with (data, error):
    list_runs(cb), run_manifest(group, experiment_id, cb), run_metrics(group, experiment_id, agent, cb,
    version=, since=) and run_file(group, experiment_id, path, cb).
    """

    runs_listed = pyqtSignal(list)  # catalog.list_runs items
    manifest_loaded = pyqtSignal(object)  # Manifest
    manifest_failed = pyqtSignal(str, str)  # run key, error
    table_loaded = pyqtSignal(object)  # Source whose MetricTable is now in self.tables
    file_loaded = pyqtSignal(str, str)  # run key, artifact path now in self.files
    file_failed = pyqtSignal(str, str, str)  # run key, artifact path, error
    file_renamed = pyqtSignal(str, str, str)  # run key, old path, new path
    file_deleted = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self.manifests: dict[str, Manifest] = {}
        self.tables: dict[Source, MetricTable] = {}
        self.table_versions: dict[Source, str | None] = {}  # version folder each table was read from
        self.files: dict[tuple[str, str], bytes] = {}
        self._pending: set = set()
        self._generation = 0
        self._run_revisions = {}

    def _current(self, callback):
        """Ignore replies to requests from before the most recent refresh."""
        generation = self._generation

        def received(*args):
            if generation == self._generation:
                callback(*args)

        return received

    def _for_run(self, run_key, callback):
        revision = self._run_revisions.get(run_key, 0)

        def received(*args):
            if revision == self._run_revisions.get(run_key, 0):
                callback(*args)

        return self._current(received)

    def invalidate_run(self, run_key):
        self._run_revisions[run_key] = self._run_revisions.get(run_key, 0) + 1
        self.manifests.pop(run_key, None)
        self._pending.discard(("manifest", run_key))
        for source in set(self.tables) | {item for item in self._pending if isinstance(item, Source)}:
            if source.run_key == run_key:
                self.tables.pop(source, None)
                self.table_versions.pop(source, None)
                self._pending.discard(source)
        for key in set(self.files) | {item for item in self._pending if isinstance(item, tuple)}:
            if key[0] == run_key:
                self.files.pop(key, None)
                self._pending.discard(key)

    def list_runs(self):
        if "runs" not in self._pending:
            self._pending.add("runs")
            self.backend.list_runs(self._current(self._runs_received), completed_only=False)

    def _runs_received(self, data, error):
        self._pending.discard("runs")
        if error:
            self.failed.emit(error)
            return
        self.runs_listed.emit((data or {}).get("runs") or [])

    def load_manifest(self, group: str, experiment_id: str):
        key = f"{group}/{experiment_id}"
        if key in self.manifests or ("manifest", key) in self._pending:
            return
        self._pending.add(("manifest", key))
        self.backend.run_manifest(group, experiment_id, self._for_run(key, lambda data, error: self._manifest_received(key, data, error)),
                                  completed_only=False)

    def _manifest_received(self, key, data, error):
        self._pending.discard(("manifest", key))
        if error:
            self.failed.emit(f"{key}: {error}")
            self.manifest_failed.emit(key, str(error))
            return
        manifest = Manifest.from_api(data)
        self.manifests[key] = manifest
        self.manifest_loaded.emit(manifest)

    def load_table(self, source: Source):
        """Fetch a source's metrics unless cached or already on the way; table_loaded fires when ready."""
        if source in self.tables:
            self.table_loaded.emit(source)
            return
        if source in self._pending:
            return
        self._pending.add(source)
        if callable(read := getattr(self.backend, "results_table", None)):
            read(source, self._for_run(source.run_key, lambda data, error: self._prepared_table_received(source, data, error)))
            return
        self._fetch_metrics(source, 0, self._for_run(source.run_key, lambda data, error: self._table_received(source, data, error)))

    def _fetch_metrics(self, source: Source, since: int, callback):
        self.backend.run_metrics(source.group, source.experiment_id, source.agent, callback,
                                 version=source.version or None, since=since, completed_only=True)

    def _table_received(self, source, data, error):
        table = None if error else (MetricTable.from_rows(data.get("metrics") or [], data.get("columns")),
                                    data.get("version"))
        self._prepared_table_received(source, table, error)

    def _prepared_table_received(self, source, data, error):
        self._pending.discard(source)
        if error:
            self.failed.emit(f"{source.label}: {error}")
            return
        self.tables[source], self.table_versions[source] = data
        self.table_loaded.emit(source)

    def load_file(self, run_key: str, path: str):
        """Fetch one artifact's bytes (`path` as its manifest lists it); file_loaded fires when ready."""
        key = (run_key, path)
        if key in self.files:
            self.file_loaded.emit(run_key, path)
            return
        if key in self._pending:
            return
        self._pending.add(key)
        group, experiment_id = run_key.split("/", 1)
        self.backend.run_file(group, experiment_id, path,
                              self._for_run(run_key, lambda data, error: self._file_received(key, data, error)))

    def _file_received(self, key, data, error):
        self._pending.discard(key)
        if error:
            self.file_failed.emit(*key, str(error))
            self.failed.emit(f"{key[1]}: {error}")
            return
        self.files[key] = data
        while len(self.files) > FILE_CACHE_SIZE:  # keep memory bounded: drop the oldest preview
            self.files.pop(next(iter(self.files)))
        self.file_loaded.emit(*key)

    def rename_file(self, run_key: str, path: str, new_name: str, callback):
        """Rename on the backend, then reload the manifest so every browser sees the change."""
        group, experiment_id = run_key.split("/", 1)

        def received(new_path, error):
            if error:
                callback(error)
                return
            self.files.pop((run_key, path), None)
            self.files.pop((run_key, new_path), None)
            self.manifests.pop(run_key, None)
            self.file_renamed.emit(run_key, path, new_path)
            self.load_manifest(group, experiment_id)
            callback(None)

        self.backend.rename_run_file(group, experiment_id, path, new_name, received)

    def delete_file(self, run_key: str, path: str, callback):
        group, experiment_id = run_key.split("/", 1)

        def received(_, error):
            if not error:
                self.file_deleted.emit()
            callback(error)

        self.backend.delete_run_file(group, experiment_id, path, received)

    def clear(self):
        """Forget cached data, so the next requests re-read results/ (e.g. after Refresh)."""
        self._generation += 1
        self._run_revisions.clear()
        self._pending.clear()
        self.manifests.clear()
        self.tables.clear()
        self.table_versions.clear()
        self.files.clear()
