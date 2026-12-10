"""Filesystem timestamps and a bottom-up activity index for directory trees."""

import os
from datetime import datetime
from pathlib import Path

UNKNOWN = float("-inf")
NO_ACTIVITY = (UNKNOWN, UNKNOWN)


def timestamp(value):
    """Normalize a numeric or ISO timestamp, leaving missing dates last."""
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return UNKNOWN


def stat_activity(info):
    modified = info.st_mtime
    created = getattr(info, "st_birthtime", info.st_ctime if os.name == "nt" else modified)
    return created, max(created, modified)


def path_activity(path):
    try:
        return stat_activity(path.stat())
    except OSError:
        return NO_ACTIVITY


def latest(first, second):
    return max(first[0], second[0]), max(first[1], second[1])


def directory_activity(root, include, cache):
    """Scan each uncached directory once, without following directory symlinks."""
    if root in cache:
        return cache[root]
    pending = [(root, path_activity(root))]
    scanned = []
    while pending:
        folder, activity = pending.pop()
        children = []
        scanned.append((folder, children))
        try:
            if folder == root and root.is_symlink():
                cache[folder] = activity
                continue
            with os.scandir(folder) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                        if not include(path, is_dir):
                            continue
                        dates = cache.get(path)
                        if dates is None:
                            dates = stat_activity(entry.stat())
                            if is_dir:
                                pending.append((path, dates))
                                children.append(path)
                                continue
                            cache[path] = dates
                        activity = latest(activity, dates)
                    except OSError:
                        continue
        except OSError:
            pass
        cache[folder] = activity

    for folder, children in reversed(scanned):
        for child in children:
            cache[folder] = latest(cache[folder], cache[child])
    return cache[root]


def invalidate_activity(cache, paths, *, descendants=True):
    """Invalidate changed paths, their ancestors, and any cached descendants."""
    paths = set(paths)
    for path in paths:
        for parent in (path, *path.parents):
            cache.pop(parent, None)
    if descendants and paths:
        for cached in list(cache):
            if any(parent in paths for parent in cached.parents):
                del cache[cached]
