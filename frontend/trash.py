"""Deleting what a person might want back: it goes to the system Trash, which Theta never empties."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QFile


def _system_trash(path: str) -> bool:
    return QFile.moveToTrash(path)[0]


def move_to_trash(path) -> None:
    """Move a file, folder or link to the system Trash. Raises OSError when it can't, and leaves it in place."""
    if not _system_trash(str(path)):
        raise OSError(f"Could not move {path} to the system Trash.")


def move_together_to_trash(paths, folder) -> None:
    """Move several items to the system Trash inside one new ``folder``, so they are one entry there."""
    paths, folder = [Path(path) for path in paths], Path(folder)
    if not paths:
        return
    folder.mkdir()
    moved = []
    try:
        for path in paths:
            target = folder / path.parent.name / path.name
            target.parent.mkdir(exist_ok=True)
            path.rename(target)
            moved.append((path, target))
        move_to_trash(folder)
    except OSError:
        for path, target in reversed(moved):
            target.rename(path)
            if not any(target.parent.iterdir()):
                target.parent.rmdir()
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
        raise
