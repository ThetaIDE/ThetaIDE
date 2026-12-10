"""Save workspace archive entries without changing the original items."""
from hashlib import sha256
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory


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
    """Stage each entry before publishing it. Keep earlier copies when a name repeats."""
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    saved, errors = [], []
    for label, write in entries:
        name = Path(re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", label).strip(" .") or "Item")
        stem = name.stem.encode("utf-8")[:170].decode("utf-8", errors="ignore")
        suffix = name.suffix.encode("utf-8")[:40].decode("utf-8", errors="ignore")
        try:
            with TemporaryDirectory(prefix=".pending-", dir=directory) as temp:
                staged = Path(temp) / f"{stem}{suffix}"
                write(staged)
                saved.append(_publish(staged, directory))
        except Exception as exc:
            errors.append(f"{label}: {exc or type(exc).__name__}")
    return saved, errors


def _publish(staged, directory):
    name = Path(staged.name)
    count = 1
    while True:
        target = directory / (name.name if count == 1 else f"{name.stem} ({count}){name.suffix}")
        # Reserve the name across concurrent sessions while keeping the staged item hidden.
        key = sha256(target.name.casefold().encode("utf-8")).hexdigest()
        reservation = directory / f".reserve-{key}"
        try:
            reservation.touch(exist_ok=False)
        except FileExistsError:
            count += 1
            continue
        try:
            if not target.exists() and not target.is_symlink():
                return staged.rename(target)
        finally:
            reservation.unlink()
        count += 1
