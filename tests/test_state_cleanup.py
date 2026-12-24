"""What Theta clears from a workspace's state folder: old job logs and downloaded cluster objects."""
import os
import time

import pytest
from workspace_helpers import workspace_paths

from src.app.services.job_logs import expired, log_days
from src.app.sites import transfer
from src.app.sites.storage import clusters, ledger_path, results_root, write_json

DAY = 24 * 3600


def _written(path, days_ago, text="output"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    stamp = time.time() - days_ago * DAY
    os.utime(path, (stamp, stamp))
    if path.parent.name not in ("jobs", "site-launch"):
        os.utime(path.parent, (stamp, stamp))
    return path


def test_only_old_logs_of_finished_jobs_expire(tmp_path):
    jobs = tmp_path / "jobs"
    old = [_written(jobs / name, 40) for name in ("done.log", "done.stdout.log", "done.stderr.log")]
    _written(jobs / "site-launch/done/status.json", 40)
    _written(jobs / "running.log", 40)
    _written(jobs / "site-launch/running/status.json", 40)
    _written(jobs / "recent.log", 3)
    _written(jobs / "jobs.db", 40)
    assert expired(jobs, 30, {"running"}) == sorted([*old, jobs / "site-launch/done"])
    assert expired(jobs, 50, {"running"}) == []
    assert expired(jobs, 0, {"running"}) == []  # forever


@pytest.mark.parametrize(("text", "days"), [("", 30), ("[training]\njob_log_days = 7\n", 7),
                                             ("[training]\njob_log_days = 0\n", 0),
                                             ("[training]\njob_log_days = -4\n", 30),
                                             ('[training]\njob_log_days = "week"\n', 30)])
def test_job_log_days_come_from_the_settings_file(tmp_path, text, days):
    settings = tmp_path / "settings.toml"
    settings.write_text(text)
    assert log_days(settings) == days


def test_the_runner_sends_old_logs_to_the_trash_as_one_folder(tmp_path, monkeypatch):
    from frontend import trash
    from frontend.runner_manager import JobManager
    paths = workspace_paths(tmp_path)
    settings = tmp_path / "settings.toml"
    settings.write_text("[training]\njob_log_days = 7\n")
    manager = JobManager(project_root=paths.root, settings_path=settings)
    manager.jobs["running"] = {"job_id": "running", "status": "submitted"}
    old, busy = _written(paths.jobs / "done.log", 8), _written(paths.jobs / "running.log", 8)
    sent = []

    def record(path):
        from pathlib import Path
        sent.append(sorted(item.name for item in Path(path).rglob("*.log")))
        Path(path).rename(tmp_path / "trashed")
        return True

    monkeypatch.setattr(trash, "_system_trash", record)
    manager.trash_old_logs()
    assert sent == [["done.log"]] and not old.exists() and busy.exists()
    manager.trash_old_logs()
    assert len(sent) == 1  # nothing left to clear


def test_files_stay_where_they_were_when_the_trash_refuses_them(tmp_path, monkeypatch):
    from frontend import trash
    monkeypatch.setattr(trash, "_system_trash", lambda path: False)
    first, second = _written(tmp_path / "a/one.log", 1), _written(tmp_path / "b/two.log", 1)
    with pytest.raises(OSError, match="system Trash"):
        trash.move_together_to_trash([first, second], tmp_path / "old logs")
    assert first.read_text() == second.read_text() == "output"
    assert not (tmp_path / "old logs").exists()


def test_downloads_stay_only_for_files_that_may_still_grow(tmp_path):
    root = workspace_paths(tmp_path).root
    running, finished, unused = "a" * 64, "b" * 64, "c" * 64
    for execution, state in (("1" * 32, "running"), ("2" * 32, "failed")):
        write_json(results_root(root) / "sites" / execution / "submission.json",
                   {"execution_id": execution, "scheduler_state": state})
    write_json(ledger_path(root), {
        "h:/r:one.csv": {"execution_id": "1" * 32, "chunks": [{"sha256": running}]},
        "h:/r:two.csv": {"execution_id": "2" * 32, "chunks": [{"sha256": finished}]},
        "h:/r:three.pt": {"execution_id": "1" * 32}})
    downloads = clusters(root, transfer.DOWNLOADS)
    for name in (running, finished, unused):
        _written(downloads / name, 0)
    killed, fresh = _written(clusters(root, "syncs.json.x1y2"), 9), _written(clusters(root, "transfers.json.z3"), 0)
    transfer.prune_downloads(root)
    assert [path.name for path in downloads.iterdir()] == [running]
    assert not killed.exists() and fresh.exists() and ledger_path(root).exists()


def test_an_execution_is_recorded_once_under_the_profile_that_submitted_it():
    def record(name, site):
        return {"execution_id": name, "site": site, "experiment": name}

    state = {"arc/cpu": {"last_sync": "2"}, "arc/gpu": {"last_sync": "1", "checkout": "arc:/w", "executions": [
        record("gone", "arc/gpu"), record("one", "arc/gpu")]},
        "other": {"checkout": "other:/w", "executions": [record("kept", "other")]}}
    everything = {"execution_id": None, "experiment": None, "launch": None}
    transfer._record_executions(state, "arc/cpu", "arc:/w", [record("one", "arc/gpu"), record("two", "arc/cpu")], everything)
    names = {site: [item["execution_id"] for item in entry["executions"]] for site, entry in state.items()}
    assert names == {"arc/cpu": ["two"], "arc/gpu": ["one"], "other": ["kept"]}
    assert state["arc/gpu"]["last_sync"] == "2"
    transfer._record_executions(state, "arc/cpu", "arc:/w", [record("three", "arc/cpu")],
                                {**everything, "experiment": "three"})
    assert [item["execution_id"] for item in state["arc/cpu"]["executions"]] == ["two", "three"]
    assert [item["execution_id"] for item in state["arc/gpu"]["executions"]] == ["one"]
