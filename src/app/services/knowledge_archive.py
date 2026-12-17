"""Archive workspace items and restore moved files to their original paths."""
import json
import os
import re
import shutil
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp


@dataclass(frozen=True)
class ArchiveMove:
    name: str
    sources: tuple[Path, ...]


def move_entry(source, *related):
    source = Path(source)
    return ArchiveMove(source.stem if related else source.name, (source, *map(Path, related)))


def copy_entry(source):
    source = Path(source)

    def copy_to(target):
        if source.is_symlink():
            raise ValueError(f"Cannot archive a symbolic link: {source}")
        if source.is_dir():
            if target.is_relative_to(source.resolve()):
                raise ValueError("Cannot archive a folder that contains the archive.")

            def check_links(folder, names):
                for name in names:
                    path = Path(folder) / name
                    if path.is_symlink():
                        raise ValueError(f"Cannot archive a symbolic link: {path}")
                return ()

            shutil.copytree(source, target, ignore=check_links)
        else:
            shutil.copy2(source, target)

    return source.name, copy_to


def save_entries(directory, entries):
    """Stage each entry before publishing it, keeping previous entries with the same name."""
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    saved, errors = [], []
    for entry in entries:
        moving = isinstance(entry, ArchiveMove)
        label, write = (entry.name, None) if moving else entry
        name = Path(re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", label).strip(" .") or "Item")
        stem = name.stem.encode("utf-8")[:170].decode("utf-8", errors="ignore")
        suffix = name.suffix.encode("utf-8")[:40].decode("utf-8", errors="ignore")
        try:
            with TemporaryDirectory(prefix=".pending-", dir=directory) as temp:
                staged = Path(temp) / f"{stem}{suffix}"
                if moving:
                    saved.append(_archive_move(entry.sources, staged, directory))
                else:
                    write(staged)
                    saved.append(_publish(staged, directory))
        except Exception as exc:
            errors.append(f"{label}: {exc or type(exc).__name__}")
    return saved, errors


def _origin_record(item):
    key = sha256(item.name.encode("utf-8")).hexdigest()
    return item.parent / ".origins" / f"{key}.json"


def _revision(path):
    info = path.lstat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _snapshot(path):
    revisions = {path: _revision(path)}
    if path.is_dir() and not path.is_symlink():
        revisions.update((child, _revision(child)) for child in path.rglob("*"))
    return revisions


def _archive_move(sources, staged, directory):
    sources = tuple(path.parent.resolve() / path.name for path in sources)
    if any(path.is_relative_to(directory) or directory.is_relative_to(path) for path in sources):
        raise ValueError("Cannot move the Archive or one of its containing folders into itself.")
    bundled = len(sources) > 1
    if bundled:
        staged.mkdir()
    snapshots = [_snapshot(source) for source in sources]
    for source in sources:
        _, write = copy_entry(source)
        write(staged / source.name if bundled else staged)

    def publish(target):
        record = _origin_record(target)
        record.parent.mkdir(exist_ok=True)
        record.write_text(json.dumps([str(path) for path in sources]), encoding="utf-8")
        published = False
        try:
            if any(_snapshot(source) != snapshot for source, snapshot in zip(sources, snapshots)):
                raise OSError("An item changed while it was being archived. Try again.")
            # Publish the complete archive before moving the originals aside. The archive
            # remains recoverable even if the process stops during source cleanup.
            staged.rename(target)
            published = True
            _remove_sources(sources)
        except OSError:
            if not published or all(path.exists() for path in sources):
                if published:
                    target.rename(staged)
                record.unlink(missing_ok=True)
            raise
        return target

    return _publish(staged, directory, publish=publish)


def _remove_sources(sources):
    """Move the originals aside on their own filesystem before discarding them."""
    held = []
    try:
        for source in sources:
            holding = Path(mkdtemp(prefix=".theta-archive-", dir=source.parent))
            try:
                source.rename(holding / source.name)
            except OSError:
                holding.rmdir()
                raise
            held.append((source, holding))
    except OSError:
        for source, holding in reversed(held):
            (holding / source.name).rename(source)
            holding.rmdir()
        raise
    for _, holding in held:
        shutil.rmtree(holding, ignore_errors=True)


def original_paths(item):
    """Return recorded source paths, or an empty tuple for legacy copies and exports."""
    try:
        values = json.loads(_origin_record(Path(item)).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ()
    if not isinstance(values, list) or not values or any(
        not isinstance(path, str) or not Path(path).is_absolute() or ".." in Path(path).parts for path in values
    ):
        raise ValueError("The archive entry has an invalid original location.")
    return tuple(Path(path) for path in values)


def forget_origin(item):
    _origin_record(Path(item)).unlink(missing_ok=True)


def restore_entry(item, *, folder=None):
    """Restore a moved item, or send an untracked archive copy to a chosen folder."""
    item = Path(item)
    with _reserve(item):
        return _restore_entry(item, folder)


def trash_entry(item, move_to_trash):
    """Use the platform Trash for an entry, then discard its recorded original locations."""
    item = Path(item)
    with _reserve(item):
        if not move_to_trash(item):
            raise OSError(f"Could not move {item} to the system Trash.")
        forget_origin(item)


def _restore_entry(item, folder):
    targets = original_paths(item) if folder is None else (Path(folder).resolve() / item.name,)
    if not targets:
        raise ValueError("Choose a destination for this archive entry.")
    if any(target.is_relative_to(item.parent) or target.parent.resolve() != target.parent for target in targets):
        raise ValueError("Choose a location outside the Archive with no symbolic links in its path.")
    for target in targets:
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"An item already exists at {target}")
    restored = []
    try:
        for target in targets:
            source = item / target.name if len(targets) > 1 else item
            _restore_path(source, target)
            restored.append(target)
        _remove_sources((item,))
    except (OSError, ValueError):
        _remove_sources(restored)
        raise
    forget_origin(item)
    return tuple(restored)


def _restore_path(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".theta-restore-", dir=target.parent) as temp:
        staged = Path(temp) / "item"
        _, write = copy_entry(source)
        write(staged)
        if staged.is_dir():
            target.mkdir()  # Fail if another process has already created the destination.
            try:
                shutil.copytree(staged, target, dirs_exist_ok=True, copy_function=os.link)
                shutil.copystat(staged, target)
            except OSError:
                shutil.rmtree(target)
                raise
        else:
            os.link(staged, target)


def _publish(staged, directory, *, publish=None):
    name = Path(staged.name)
    count = 1
    while True:
        target = directory / (name.name if count == 1 else f"{name.stem} ({count}){name.suffix}")
        try:
            with _reserve(target):
                if not target.exists() and not target.is_symlink():
                    if publish is not None:
                        return publish(target)
                    forget_origin(target)
                    return staged.rename(target)
        except _EntryBusy:
            count += 1
            continue
        count += 1


class _EntryBusy(OSError):
    pass


@contextmanager
def _reserve(item):
    key = sha256(item.name.casefold().encode("utf-8")).hexdigest()
    reservation = item.parent / f".reserve-{key}"
    try:
        reservation.touch(exist_ok=False)
    except FileExistsError as exc:
        raise _EntryBusy(f"Another operation is using {item.name}.") from exc
    try:
        yield
    finally:
        reservation.unlink()
