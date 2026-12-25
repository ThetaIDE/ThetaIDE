"""Which job logs are old enough to go. Run records and results are never among them."""
from __future__ import annotations

import time
from pathlib import Path

from src.app.services.resource_budget import load_training_settings

DEFAULT_DAYS = 30
# Folders beside the logs that hold one entry per job: a cluster submission's record, and the
# cancel requests of a job's trials.
PER_JOB_FOLDERS = ("site-launch", "cancellations")


def log_days(settings_path) -> int:
    """``training.job_log_days``: days a finished job's output is kept. 0 keeps it forever."""
    value = load_training_settings(settings_path).get("job_log_days", DEFAULT_DAYS)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else DEFAULT_DAYS


def expired(jobs_dir, days, unfinished, *, now=None) -> list[Path]:
    """The logs and per-job folders of jobs not in ``unfinished`` that nothing wrote to for ``days`` days."""
    jobs_dir = Path(jobs_dir)
    if not days or not jobs_dir.is_dir():
        return []
    cutoff = (time.time() if now is None else now) - days * 24 * 3600
    unfinished = set(unfinished)
    candidates = [(path.name.split(".")[0], path) for path in jobs_dir.glob("*.log")]
    candidates += [(path.name, path) for folder in PER_JOB_FOLDERS for path in (jobs_dir / folder).glob("*")]
    result = []
    for job_id, path in candidates:
        try:
            written = max(item.stat().st_mtime for item in (path, *(path.rglob("*") if path.is_dir() else ())))
        except OSError:
            continue  # it is being written or removed now
        if job_id not in unfinished and written < cutoff:
            result.append(path)
    return sorted(result)
