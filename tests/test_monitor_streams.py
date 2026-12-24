"""The training runner notes where every process writes; the desktop follows the ones training now."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytest.importorskip("PyQt6")
from frontend.job_manager import JobManager as DesktopJobs
from frontend.runner_manager import JobManager as Runner
from frontend.telemetry_reader import Source


def sources(tmp_path, *states):
    return [(name, tmp_path, name, version, status) for name, version, status in states]


def test_the_runner_notes_every_process_without_reading_its_telemetry(tmp_path):
    found = sources(tmp_path, ("a", "", "running"), ("b", "", "queued"))
    runner = SimpleNamespace(jobs={"job": {"status": "running"}}, _observed_sources={}, _run_sources=lambda job: found)
    Runner._observe_sources(runner, "job")
    Runner._observe_sources(runner, "removed meanwhile")
    assert runner._observed_sources == {"job": found}


def test_the_desktop_follows_every_training_process_until_it_or_the_job_ends(tmp_path):
    job = {"status": "running", "started": 1.0, "total_timesteps": 100, "effective_timesteps": 96}
    published = {"job": sources(tmp_path, ("a", "version_3", "running"), ("b", "", "running"),
                                ("c", "", "completed"), ("d", "", "queued"))}
    manager = SimpleNamespace(jobs={"job": job}, _runner_sources=published, _live_sources={},
                              _following_jobs={"job"}, sources_changed=Mock())
    DesktopJobs._publish_sources(manager)
    following = {"a": Source(str(Path(tmp_path) / "a"), "version_3", 96), "b": Source(str(Path(tmp_path) / "b"), None, 96),
                 "c": Source(str(Path(tmp_path) / "c"), None, 96, ended=True)}  # done, and still compared with
    manager.sources_changed.emit.assert_called_once_with("job", following)
    DesktopJobs._publish_sources(manager)
    assert manager.sources_changed.emit.call_count == 1  # nothing changed
    published["job"] = sources(tmp_path, ("a", "version_3", "completed"), ("b", "", "running"),
                               ("b · s · trial 0", "", "completed"))
    DesktopJobs._publish_sources(manager)
    assert {name: each.ended for name, each in manager.sources_changed.emit.call_args.args[1].items()} == {
        "a": True, "b": False}  # a trial that is done belongs to its study
    job["status"] = "completed"  # its processes may still be listed as running
    DesktopJobs._publish_sources(manager)
    assert manager.sources_changed.emit.call_args.args == ("job", {})
    assert manager._live_sources == {}
