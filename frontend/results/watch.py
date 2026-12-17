"""Debounced filesystem notifications for the shared Results inventory."""
from collections import deque
import os
from pathlib import Path

from PyQt6.QtCore import QFileSystemWatcher, QObject, QTimer, pyqtSignal

from src.app.services.catalog import RESULT_ROOTS
from src.app.pipeline.result_paths import check_result_path, is_run_dir


def _children(path):
    try:
        with os.scandir(path) as entries:
            return {entry.name for entry in entries
                    if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=False)}
    except OSError:
        return set()


class ResultWatch(QObject):
    changed = pyqtSignal(object, object)  # run identities and newly added/removed branches
    STRUCTURE_LIMIT = 320
    DETAIL_LIMIT = 128

    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self.root = backend.paths.results / "logs"
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(self._changed)
        self.watcher.fileChanged.connect(self._changed)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(180)
        self.timer.timeout.connect(self._flush)
        self._known = frozenset()
        self._detail_keys = ()
        self._structure = {}
        self._details = {}
        self._pending = {}
        self._planning = False
        self._replan = False
        self._structure_dirty = True
        self._reading = False
        self.degraded = False
        self._plan()

    def configure(self, known, details):
        known = frozenset(known)
        details = tuple(dict.fromkeys(details))[:16]
        if known != self._known or set(details) != set(self._detail_keys):
            self._structure_dirty |= known != self._known
            self._known, self._detail_keys = known, details
            self._plan()

    def _plan(self):
        if self._planning:
            self._replan = True
            return
        self._planning = True
        known, keys, root = self._known, self._detail_keys, self.root
        scan_structure, self._structure_dirty = self._structure_dirty, False
        previous = self._structure
        structure_limited = getattr(self, "_structure_limited", False)

        def run_path(category, key):
            try:
                check_result_path(key[0], nested=False)
                check_result_path(key[1])
            except ValueError:
                return None
            return root.parent / category / key[0] / key[1]

        def prepare_structure():
            folders = {root}
            runs = {path for key in known if (path := run_path("logs", key)) is not None}
            for path in runs:
                folders.add(path)
                folders.update(parent for parent in path.parents if parent.is_relative_to(root))
            anchor = root
            while not anchor.is_dir() and anchor != anchor.parent:
                anchor = anchor.parent
            structure = {anchor: _children(anchor)}
            pending = deque(sorted(folders, key=lambda item: (len(item.parts), item)))
            visited = set()
            while pending and len(structure) < self.STRUCTURE_LIMIT:
                path = pending.popleft()
                if path in visited:
                    continue
                visited.add(path)
                if path.is_dir() and not path.is_symlink():
                    children = structure[path] = _children(path)
                    if path not in runs:
                        pending.extend(path / child for child in sorted(children) if path / child not in folders)
            return structure, bool(pending)

        def prepare():
            structure, limited = prepare_structure() if scan_structure else (previous, structure_limited)
            details = {}
            for key in keys:
                for category in RESULT_ROOTS:
                    run = run_path(category, key)
                    if run is None or run.is_symlink():
                        continue
                    for directory, dirs, files in os.walk(run):
                        dirs[:] = sorted(item for item in dirs if not item.startswith("."))
                        path = Path(directory)
                        details[path] = key
                        for name in sorted(files):
                            if not name.startswith(".") and not name.endswith((".jsonl", ".log", ".tmp")):
                                details[path / name] = key
                            if len(details) >= self.DETAIL_LIMIT:
                                break
                        if len(details) >= self.DETAIL_LIMIT:
                                return structure, details, limited, True
            return structure, details, limited, False

        def prepared(data, error):
            self._planning = False
            if not error:
                self._structure, self._details, self._structure_limited, detail_limited = data
                self.degraded = self._structure_limited or detail_limited
                wanted = set(map(str, self._structure.keys() | self._details.keys()))
                watched = set(self.watcher.files()) | set(self.watcher.directories())
                if watched - wanted:
                    self.watcher.removePaths(sorted(watched - wanted))
                if wanted - watched:
                    self.degraded |= bool(self.watcher.addPaths(sorted(wanted - watched)))
            else:
                self.degraded = True
                self._structure_dirty = True
            if self._replan:
                self._replan = False
                self._plan()

        self.backend.prepare_view(prepare, prepared)

    def _changed(self, path):
        path = Path(path)
        self._pending.setdefault(path, (self._structure.get(path), self._details.get(path)))
        if not self.timer.isActive() and not self._reading:
            self.timer.start()

    def _flush(self):
        paths, self._pending = self._pending, {}
        if not paths:
            return
        root, known = self.root, self._known
        self._reading = True

        def identify():
            targets, branches = set(), set()
            for path, (children, detail) in paths.items():
                if detail is not None:
                    targets.add(detail)
                if children is None:
                    continue
                if not path.is_relative_to(root):
                    if root.is_dir():
                        branches.add("")
                    continue
                relative = path.relative_to(root).parts
                key = (relative[0], "/".join(relative[1:])) if len(relative) >= 2 else None
                if key is not None:
                    targets.add(key)  # This could be the first config file in a newly created run.
                try:
                    run_folder = key in known or (key is not None and path.is_dir() and is_run_dir(path))
                except OSError:
                    run_folder = key in known
                if run_folder:
                    # Method folders belong to this run. Branch scanning applies the
                    # catalog's nested-run rules when a saved run is created beside them.
                    if _children(path) != children:
                        branches.add("/".join(relative))
                else:
                    branches.update("/".join((*relative, child)) for child in _children(path) ^ children)
            return targets, branches

        def identified(data, error):
            self._reading = False
            if error:
                self.degraded = True
            elif any(data):
                self.changed.emit(*data)
            if any(children is not None for children, _ in paths.values()):
                self._structure_dirty = True
            # Atomic replacement can remove a watched file. Rebuild details
            # only when a directory changed or a watch needs to be restored.
            files = set(self.watcher.files())
            if self._structure_dirty or any(str(path) not in files for path in paths):
                self._plan()
            if self._pending:
                self.timer.start()

        self.backend.prepare_view(identify, identified)
