"""Small durable JSON records. Credentials are owned by OpenSSH, never by Theta."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path


def results_root(root):
    """The results directory of the workspace at `root`."""
    from src.app.workspace import WorkspacePaths
    return WorkspacePaths(root).results


def results_relative(root, tail=''):
    """A workspace-relative POSIX path under the results directory of the workspace at `root`."""
    from src.app.workspace import WorkspacePaths
    prefix = WorkspacePaths(root).results_relative
    return prefix + '/' + tail if tail else prefix


def clusters(root, *tail):
    """Where the workspace at `root` keeps what its syncs record and download."""
    from src.app.workspace import WorkspacePaths
    return WorkspacePaths(root).state('clusters', *tail)


def syncs_path(root):
    """Each site's last sync and the executions submitted through it, for display."""
    return clusters(root, 'syncs.json')


def ledger_path(root):
    """The transfer ledger: what each synced file was when it was saved here."""
    return clusters(root, 'transfers.json')


def running(root, name):
    """A lock of the workspace at `root`."""
    from src.app.workspace import WorkspacePaths
    return WorkspacePaths(root).running(name)


def write_json(path, value, *, durable=True):
    """Replace `path` atomically. `durable=False` skips the forced flush: for scratch files
    that a crash may lose, since a flush is slow on a cluster's shared filesystem."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=path.name + '.', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w') as stream:
            json.dump(value, stream, indent=2)
            stream.write('\n')
            stream.flush()
            if durable: os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name): os.unlink(name)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return {} if default is None else default


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def workspace_id(root):
    from src.app.workspace import read_identity
    return read_identity(root)['id']


def safe_path(root, relative):
    """Do not follow destination symlinks or accept paths outside the project."""
    if (not isinstance(relative, str) or not relative or '\\' in relative or '\x00' in relative
            or '\n' in relative or '\r' in relative or Path(relative).is_absolute()
            or any(part in ('', '.', '..') for part in relative.split('/'))):
        raise ValueError(f'Invalid project-relative path: {relative!r}')
    root = Path(root).resolve()
    path = root / relative
    if any(parent.is_symlink() for parent in (path, *path.parents) if parent != root and parent.is_relative_to(root)):
        raise ValueError(f'Symlinks cannot be transferred: {relative}')
    if not path.resolve().is_relative_to(root):
        raise ValueError('Path escapes project')
    return path


@contextmanager
def transfer_lock(root, *, waiting=None, timeout=None):
    """An OS lock releases automatically after a crash; the file is intentionally retained.

    A busy lock raises, unless `waiting` is given (called once, then the caller blocks until the
    other transfer releases the lock) or `timeout` seconds (the caller retries until then).
    """
    import fcntl
    import time
    path = running(root, 'site-transfer.lock')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as stream:
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if waiting is not None:
                    waiting()
                    fcntl.flock(stream, fcntl.LOCK_EX)
                    break
                if deadline is None or time.monotonic() >= deadline:
                    raise RuntimeError('Another project transfer is in progress') from exc
                time.sleep(0.5)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


@contextmanager
def record_lock(path):
    """Serialize receipt updates from the submitter, batch worker and status helper."""
    import fcntl
    lock = Path(path).with_suffix('.lock')
    with lock.open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)
