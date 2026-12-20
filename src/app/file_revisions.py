"""Content revisions for filesystem inputs, with optional per-caller memoization."""
import os
from collections.abc import Iterable
from pathlib import Path

FileMemo = dict[Path, tuple[tuple[int, int, int, int, int], int]]


def file_revision(paths: Iterable[Path], memo: FileMemo | None = None) -> int:
    """Hash the paths and contents, reusing a hash while the file's identity and metadata match."""
    if os.name == "nt":
        # Python's Windows stat does not provide a reliable metadata change time.
        memo = None
    entries = []
    current = {}
    for path in sorted(set(paths)):
        try:
            if memo is None:
                content = hash(path.read_bytes())
            else:
                stat = path.stat()
                stamp = stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
                previous = memo.get(path)
                content = previous[1] if previous and previous[0] == stamp else hash(path.read_bytes())
                current[path] = stamp, content
        except OSError:
            continue
        entries.append((path, content))
    if memo is not None:
        memo.clear()
        memo.update(current)
    return hash(tuple(entries))
