"""In-app job manager: run_pipeline.py as a QProcess, with output, metrics and status delivered as signals.

Most tests run a fake run_pipeline.py from a temporary project folder: it prints, writes a metrics row,
then waits for a release file so the test decides when each job finishes. Two slow tests train for real.
"""

import os
import json
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from frontend.job_manager import JobManager  # noqa: E402
from frontend.model import Config  # noqa: E402
from frontend.telemetry_reader import Follower  # noqa: E402

BASE_EXPERIMENT = "thetaide/cartpole_ppo_reference"
from src.app.workspace import WorkspacePaths  # noqa: E402
from src.app.services.config_service import LaunchError  # noqa: E402
from src.app.services.job_store import JobStore  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture(autouse=True)
def isolated_job_config(fixture_workspace, monkeypatch):
    monkeypatch.chdir(fixture_workspace)


FAKE_PIPELINE = '''
import os, sys, time
from pathlib import Path
exp_id = next(a.split("=", 1)[1].strip("'") for a in sys.argv[1:] if a.startswith("++experiment_id="))
version = Path(os.environ["FAKE_LOGS"]) / "thetaide" / exp_id / "ppo" / "version_0"
version.mkdir(parents=True, exist_ok=True)
print("started " + exp_id, flush=True)
(version / "metrics.csv").write_text("eval/reward,transitions\\n10.0,512\\n", encoding="utf-8")
print("Evaluation at 512", flush=True)
release = Path(os.environ["FAKE_CONTROL"]) / exp_id
while not release.exists():
    time.sleep(0.05)
code = release.read_text().strip()
print("done", flush=True)
sys.exit(int(code or 0))
'''


def pump(predicate, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met")


def settle(seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


class Harness:
    """A JobManager running the fake pipeline, with the signals it emitted recorded."""

    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path / "project"
        self.root.mkdir()
        (self.root / "run_pipeline.py").write_text(FAKE_PIPELINE, encoding="utf-8")
        # The real runner resolves its launcher from the installed application,
        # independently of the research workspace. Patch that application in
        # the test runner subprocess so these tests execute their fake pipeline.
        popen = subprocess.Popen

        def start_runner(args, **kwargs):
            if args[1:3] == ["-m", "frontend.job_runner"]:
                bootstrap = (
                    "from pathlib import Path; import src.app.workspace as workspace; "
                    f"workspace.PROJECT_ROOT = Path({str(self.root)!r}); "
                    "from frontend.job_runner import main; main()"
                )
                args = [args[0], "-c", bootstrap, *args[3:]]
            return popen(args, **kwargs)

        monkeypatch.setattr(subprocess, "Popen", start_runner)
        self.logs = tmp_path / "logs"
        self.control = tmp_path / "control"
        self.control.mkdir()
        monkeypatch.setenv("FAKE_LOGS", str(self.logs))
        monkeypatch.setenv("FAKE_CONTROL", str(self.control))
        # Allow tiny test scripts on a busy machine.
        settings = tmp_path / 'settings.toml'
        settings.write_text('[training]\nmemory_percent = 95\ncpu_percent=100\n')
        self.manager = JobManager(store_path=tmp_path / "jobs" / "jobs.db", project_root=self.root,
                                  logs_dir=self.logs, settings_path=settings)
        pump(lambda: self.manager.ready or self.manager.readiness_error != "Connecting to training runner…", 30)
        assert self.manager.ready, self.manager.readiness_error
        self.started, self.output, self.followed, self.statuses = [], {}, {}, {}
        self.manager.job_changed.connect(self._changed)
        self.manager.job_output.connect(lambda job_id, lines: self.output.setdefault(job_id, []).extend(lines))
        self.manager.sources_changed.connect(self._sources_changed)

    def _changed(self, job):
        if job["status"] == "running" and job["experiment_id"] not in self.started:
            self.started.append(job["experiment_id"])
        self.statuses[job["job_id"]] = job["status"]

    def _sources_changed(self, job_id, sources):
        for label, source in sources.items():
            self.followed.setdefault(job_id, {}).setdefault(label, Follower(source))

    def read(self, job):
        """What the only process of `job` has reported so far, once it has reported anything."""
        for follower in self.followed.get(job["job_id"], {}).values():
            follower.read()
            return follower.run if follower.run.has_data else None

    def launch(self, name, queue=False):
        # The workspace fixture supplies these profiles; the test no longer
        # relies on locally installed component configs being present.
        config = Config(name=name, method_name="ppo", agent="sb3-dev/ppo", model="dnn")
        return self.manager.launch(BASE_EXPERIMENT, config.overrides(), queue=queue)

    def release(self, job, code=0):
        (self.control / job["experiment_id"]).write_text(str(code), encoding="utf-8")

    def status(self, job):
        return self.manager.job(job["job_id"])["status"]

    def close(self):
        for job in self.manager.active_jobs():
            self.release(job)
        self.manager.shutdown()


@pytest.fixture
def jobs(tmp_path, monkeypatch):
    harness = Harness(tmp_path, monkeypatch)
    yield harness
    harness.close()


def tag():
    return uuid.uuid4().hex[:6]


def test_delayed_desktop_command_acknowledges_once(tmp_path, monkeypatch):
    from PyQt6.QtCore import QObject, QTimer
    from frontend.job_runner import write_json

    manager = JobManager.__new__(JobManager)
    QObject.__init__(manager)
    manager._command = None
    manager._command_timer = QTimer(manager)
    manager.ready = True
    path = tmp_path / "move.request"
    path.touch()
    monkeypatch.setattr(manager, "_send_request", lambda *args: path)
    outcomes, delays = [], []
    done = lambda result, error: outcomes.append((result, error))
    manager.submit_command("move", "job", 0, done=done, delayed=delays.append)
    assert outcomes == []
    _, deadline, _, _ = manager._command
    monkeypatch.setattr(time, "monotonic", lambda: deadline + 1)
    manager._poll_command()
    manager._poll_command()
    assert len(delays) == 1 and not outcomes
    manager.submit_command("move", "job", 1, done=done)
    assert "awaiting confirmation" in outcomes.pop()[1]

    write_json(path.with_suffix(".reply"), {"result": 0})
    path.unlink()
    manager._poll_command()
    manager._poll_command()
    assert outcomes == [(0, None)]


def test_tray_stop_all_uses_the_existing_detached_runner_commands():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from frontend.tray import TrayController

    commands = []
    window = SimpleNamespace(
        _submit_queue_command=lambda method, *args, done: commands.append((method, args, done)),
        _queue_action_result=Mock(),
    )
    TrayController.stop_all(SimpleNamespace(window=window))
    assert [command[:2] for command in commands] == [("pause_queue", ())]
    commands[-1][2]({}, None)
    assert commands[-1][:2] == ("snapshot", ())
    commands[-1][2]({"jobs": [
        {"status": "completed", "job_id": "done"},
        {"status": "running", "job_id": "first"},
        {"status": "running", "job_id": "second"},
    ]}, None)
    assert commands[-1][:2] == ("cancel", ("first",))
    commands[-1][2](None, "First cancel failed")
    assert commands[-1][:2] == ("cancel", ("second",))
    commands[-1][2]({}, None)
    window._queue_action_result.assert_called_once_with("Stop all", "First cancel failed")


def test_runner_recovers_legacy_queued_job_and_replays_launch_receipt(tmp_path):
    from frontend.runner_manager import JobManager as Runner

    db = tmp_path / "jobs.db"
    JobStore(db).save_job({"job_id": "request-id", "experiment_id": "exp", "status": "queued"})
    runner = Runner(store_path=db, project_root=tmp_path)
    assert runner.queue_order == ["request-id"]
    receipt = runner.launch("unused", queue=True, _request_id="request-id")
    assert receipt["job_id"] == "request-id" and receipt["position"] == 0
    assert runner.queue_order == ["request-id"]


def test_desktop_queue_command_launches_with_the_prepared_plan(jobs):
    """The desktop queues through submit_command with the plan its validation process prepared."""
    from src.app.services.config_service import prepare_launch

    overrides = Config(name=f"planned_{tag()}", method_name="ppo", agent="sb3-dev/ppo", model="dnn").overrides()
    plan = prepare_launch(BASE_EXPERIMENT, overrides, active_jobs=jobs.manager.launch_claims())
    results = []
    jobs.manager.submit_command("launch", BASE_EXPERIMENT, overrides, queue=True, overwrite=False, plan=plan,
                                done=lambda result, error: results.append((result, error)))
    pump(lambda: results)
    [(result, error)] = results
    assert error is None and result["status"] == "queued"
    assert result["experiment_id"] == plan["experiment_id"]


def test_desktop_cancel_acknowledges_and_the_runner_publishes_the_new_queue(jobs):
    job = jobs.launch(f"async_cancel_{tag()}", queue=True)
    results = []
    jobs.manager.submit_command("cancel", job["job_id"], done=lambda result, error: results.append((result, error)))
    assert not results
    pump(lambda: results)
    [(result, error)] = results
    assert error is None and result["status"] == "cancelled"
    pump(lambda: not jobs.manager.queue_state()["queued"])


def test_cached_snapshot_cannot_replace_a_newer_rpc_snapshot(tmp_path, monkeypatch):
    from PyQt6.QtCore import QObject

    manager = JobManager.__new__(JobManager)
    QObject.__init__(manager)
    manager.ipc_dir = tmp_path
    manager._snapshot_updated = 0.0
    applied = []
    monkeypatch.setattr(manager, "_rpc", lambda method: {"jobs": ["new"]})
    monkeypatch.setattr(manager, "_apply_snapshot", lambda data, emit: applied.append(data))
    now = time.time()
    (tmp_path / "state.json").write_text(json.dumps({"updated": now - 1, "jobs": []}))
    manager._refresh()
    manager._refresh(cached=True)
    assert applied == [{"jobs": ["new"]}]
    (tmp_path / "state.json").write_text(json.dumps({"updated": time.time() + 1, "jobs": ["new", "next"]}))
    manager._refresh(cached=True)
    assert applied[-1]["jobs"] == ["new", "next"]


# ── one job ──────────────────────────────────────────────────────────────────

def test_launch_streams_output_and_metrics_then_completes(jobs):
    job = jobs.launch(f"stream_{tag()}")
    assert (job["group"], job["agents"]) == ("thetaide", ["ppo"])
    pump(lambda: any("Evaluation at" in line for line in jobs.output.get(job["job_id"], [])))
    pump(lambda: jobs.read(job))
    assert jobs.read(job).points("eval/reward", "transitions") == [(512, 10.0)]
    assert jobs.status(job) == "running"
    jobs.release(job)
    pump(lambda: jobs.status(job) == "completed")
    final = jobs.manager.job(job["job_id"])
    assert final["returncode"] == 0 and final["finished"]
    assert "done" in jobs.output[job["job_id"]]


def test_output_is_also_written_to_the_job_log_file(jobs):
    job = jobs.launch(f"logfile_{tag()}")
    jobs.release(job)
    pump(lambda: jobs.status(job) == "completed")
    log = (jobs.manager.jobs_dir / f"{job['job_id']}.log").read_text(encoding="utf-8")
    assert "Evaluation at 512" in log


STREAM_PIPELINE = '''
import json, os, sys, time
from pathlib import Path
exp_id = next(a.split("=", 1)[1].strip("'") for a in sys.argv[1:] if a.startswith("++experiment_id="))
version = Path(os.environ["FAKE_LOGS"]) / "thetaide" / exp_id / "ppo" / "version_0"
version.mkdir(parents=True, exist_ok=True)
records = [
    {"v": 1, "t": time.time(), "type": "start", "run": {}, "config": {}},
    {"v": 1, "t": time.time(), "type": "metrics", "step": 1, "data": {"eval/reward": 10.0, "transitions": 512}},
    {"v": 1, "t": time.time(), "type": "system", "data": {"cpu_percent": 150.0, "rss_mb": 300.0, "children": 2}},
    {"v": 1, "t": time.time(), "type": "event", "kind": "checkpoint", "level": "info", "message": "saved", "data": {}},
]
with open(version / "events.jsonl", "w", encoding="utf-8") as f:
    f.write("".join(json.dumps(r) + "\\n" for r in records))
print("streamed", flush=True)
release = Path(os.environ["FAKE_CONTROL"]) / exp_id
while not release.exists():
    time.sleep(0.05)
sys.exit(0)
'''


def test_a_running_process_can_be_followed_until_the_job_ends(jobs):
    (jobs.root / "run_pipeline.py").write_text(STREAM_PIPELINE, encoding="utf-8")
    changes = []
    jobs.manager.sources_changed.connect(lambda job_id, sources: changes.append((job_id, list(sources))))
    job = jobs.launch(f"streamed_{tag()}")
    pump(lambda: jobs.read(job) and jobs.read(job).events)
    run = jobs.read(job)
    assert run.points("eval/reward", "transitions") == [(512, 10.0)] and run.start
    assert run.budget == job["effective_timesteps"]
    assert run.system[-1][1] == {"cpu_percent": 150.0, "rss_mb": 300.0, "children": 2}
    assert [event["message"] for event in run.events] == ["saved"]
    jobs.release(job)
    pump(lambda: jobs.status(job) == "completed")
    pump(lambda: changes[-1] == (job["job_id"], []))


def test_nonzero_exit_marks_the_job_failed(jobs):
    job = jobs.launch(f"fails_{tag()}")
    jobs.release(job, code=3)
    pump(lambda: jobs.status(job) == "failed")
    assert jobs.manager.job(job["job_id"])["returncode"] == 3


def test_cancel_stops_a_running_job(jobs):
    job = jobs.launch(f"stopme_{tag()}")
    pump(lambda: jobs.status(job) == "running" and jobs.output.get(job["job_id"]))
    pid = jobs.manager.job(job["job_id"])["pid"]
    assert jobs.manager.cancel(job["job_id"])["status"] == "cancelled"
    pump(lambda: jobs.manager.job(job["job_id"]).get("finished"))
    assert jobs.status(job) == "cancelled"
    if os.name == "nt":
        listing = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True)
        assert str(pid) not in listing.stdout


def test_launch_rejects_an_invalid_config(jobs):
    with pytest.raises(LaunchError) as error:
        jobs.manager.launch(BASE_EXPERIMENT, Config(method_name="ppo", agent="d3rlpy-dev/cql", model="dnn").overrides())
    assert "Incompatible selection" in str(error.value) and "requires paradigm" in str(error.value)
    assert not error.value.conflict


def test_launch_refuses_to_overwrite_existing_results(jobs):
    experiment_id = f"pytest_existing_{tag()}"
    log_dir = WorkspacePaths.for_process().results / "logs" / "thetaide" / experiment_id
    log_dir.mkdir(parents=True)
    try:
        (log_dir / "config.yaml").write_text("previous run", encoding="utf-8")
        with pytest.raises(LaunchError) as error:
            jobs.launch(experiment_id)
        assert error.value.conflict
        assert (log_dir / "config.yaml").exists()
    finally:
        shutil.rmtree(log_dir, ignore_errors=True)


def test_jobs_left_running_by_a_previous_session_are_marked_interrupted(tmp_path):
    store = JobStore(tmp_path / "jobs.db")
    store.save_job({"job_id": "old", "status": "running", "pid": 999999, "group": "thetaide", "experiment_id": "x"})
    manager = JobManager(store_path=tmp_path / "jobs.db")
    try:
        pump(lambda: manager.ready)
        assert manager.job("old")["status"] in ("failed", "interrupted")
        assert not manager.is_busy()
    finally:
        manager.shutdown()


# ── queue ────────────────────────────────────────────────────────────────────

def test_queue_admits_jobs_in_order_with_moves_and_removals(jobs):
    t = tag()
    a, b, c = (jobs.launch(f"{n}_{t}", queue=True) for n in "abc")
    assert all(job["status"] == "queued" for job in (a, b, c))
    snapshot = jobs.manager.queue_state()
    assert not snapshot['active']
    assert [j['experiment_id'] for j in snapshot['queued']] == [f'{n}_{t}' for n in 'abc']

    with pytest.raises(LaunchError) as clash:  # same experiment ID as a queued job would overwrite its results
        jobs.launch(f"c_{t}", queue=True)
    assert clash.value.conflict

    assert jobs.manager.move(c["job_id"], 1) == 1
    assert jobs.manager.cancel(b["job_id"])["status"] == "cancelled"
    assert [j["experiment_id"] for j in jobs.manager.queue_state()["queued"]] == [f"a_{t}", f"c_{t}"]
    assert jobs.manager.start_queue()['running']
    pump(lambda: jobs.started == [f"a_{t}", f"c_{t}"])
    jobs.release(a)
    jobs.release(c)
    pump(lambda: not jobs.manager.queue_state()["active"])

    final = {j["experiment_id"]: j["status"] for j in jobs.manager.queue_state()["finished"]}
    assert final == {f"a_{t}": "completed", f"c_{t}": "completed", f"b_{t}": "cancelled"}
    assert jobs.started == [f"a_{t}", f"c_{t}"]  # the removed job never ran


def test_queued_job_runs_alongside_direct_job_when_resources_fit(jobs):
    t = tag()
    direct = jobs.launch(f"direct_{t}")
    pump(lambda: jobs.started == [f"direct_{t}"])
    queued = jobs.launch(f"queued_{t}", queue=True)
    jobs.manager.start_queue()
    pump(lambda: jobs.started == [f"direct_{t}", f"queued_{t}"])
    jobs.release(direct)
    jobs.release(queued)


def test_only_queued_jobs_can_be_moved(jobs):
    job = jobs.launch(f"solo_{tag()}", queue=True)
    jobs.manager.start_queue()
    pump(lambda: jobs.manager.queue_state()["active"])
    with pytest.raises(LaunchError):
        jobs.manager.move(job["job_id"], 0)
    jobs.release(job)


def test_queue_waits_for_start_pauses_on_request_and_pauses_itself_when_drained(jobs):
    t = tag()
    first, second = (jobs.launch(f"{n}_{t}", queue=True) for n in ("first", "second"))
    assert first["queue_running"] is False
    settle()
    assert jobs.started == [] and jobs.manager.queue_state()["running"] is False  # adding does not start

    jobs.manager.start_queue()
    pump(lambda: jobs.started == [f"first_{t}"])
    assert jobs.manager.pause_queue()["running"] is False
    jobs.release(first)
    pump(lambda: not jobs.manager.queue_state()["active"])
    settle()
    assert jobs.started == [f"first_{t}"]  # paused: the current job finished, the next did not start

    jobs.manager.start_queue()
    pump(lambda: jobs.started == [f"first_{t}", f"second_{t}"])
    jobs.release(second)
    pump(lambda: jobs.manager.queue_state()["running"] is False)  # drained, so it paused itself

    late = jobs.launch(f"late_{t}", queue=True)
    settle()
    assert jobs.started == [f"first_{t}", f"second_{t}"]  # a job added after draining waits for Start
    assert jobs.manager.start_queue()["running"]
    pump(lambda: jobs.started[-1] == f"late_{t}")
    jobs.release(late)


def test_starting_an_empty_queue_leaves_it_paused(jobs):
    assert jobs.manager.start_queue() == {"running": False, "queued": 0}


def test_queue_changes_are_signalled(jobs):
    seen = []
    jobs.manager.queue_changed.connect(seen.append)
    job = jobs.launch(f"signal_{tag()}", queue=True)
    assert seen and seen[-1]["queued"][0]["job_id"] == job["job_id"]


# ── real training (slow) ─────────────────────────────────────────────────────

@pytest.fixture
def experiment_ids(project_root):
    """Unique experiment IDs whose real results are removed after the test."""
    created = []

    def make(prefix="pytest_job"):
        experiment_id = f"{prefix}_{uuid.uuid4().hex[:8]}"
        created.append(experiment_id)
        return experiment_id

    yield make
    for experiment_id in created:
        for kind in ("logs", "checkpoints", "plots", "tensorboard"):
            shutil.rmtree(WorkspacePaths.for_process().results / kind / "thetaide" / experiment_id, ignore_errors=True)


def real_overrides(experiment_id, total_timesteps):
    return Config(name=experiment_id, total_timesteps=total_timesteps).overrides() + ["no_plot=true"]


def _has_real_training_plugins():
    from src.app.workspace import WorkspacePaths
    resolver = WorkspacePaths.for_process().config_resolver()
    return resolver.resolve("env/cartpole.yaml") is not None and any(
        resolver.resolve(selector) is not None for selector in ("agent/ppo.yaml", "agent/sb3/ppo.yaml"))


@pytest.mark.slow
@pytest.mark.skipif(
    os.environ.get("THETA_RUN_REAL_TRAINING_TESTS") != "1",
    reason="real training is an opt-in integration test; CI uses deterministic fake-pipeline coverage",
)
def test_real_training_streams_logs_and_metrics_until_completed(tmp_path, experiment_ids):
    if not _has_real_training_plugins():
        pytest.skip("Real training tests require cartpole and ppo component plugins installed")
    manager = JobManager(store_path=tmp_path / "jobs.db")
    output, followers = [], []
    manager.job_output.connect(lambda job_id, lines: output.extend(lines))
    manager.sources_changed.connect(lambda job_id, sources: followers.extend(map(Follower, sources.values())))
    experiment_id = experiment_ids()
    job = manager.launch(BASE_EXPERIMENT, real_overrides(experiment_id, 3000))
    assert (job["group"], job["experiment_id"], job["agents"]) == ("thetaide", experiment_id, ["ppo"])
    assert job["effective_timesteps"] == 3000

    pump(lambda: manager.job(job["job_id"])["status"] not in ("pending", "running"), timeout=240)
    final = manager.job(job["job_id"])
    assert final["status"] == "completed", "\n".join(output[-40:])
    assert any("Evaluation at" in line for line in output)

    follower = followers[0]
    follower.read()
    while follower.behind:
        follower.read()
    run = follower.run
    assert run.points("eval/reward", "transitions")[-1][0] >= 3000
    assert run.points("losses/total_loss", "transitions")
    assert run.progress() >= job["effective_timesteps"]
    # The live stream: started, sampled its own resource use, and finished with the run.
    assert run.start and run.system and run.finish["status"] == "completed"


@pytest.mark.slow
@pytest.mark.skipif(
    os.environ.get("THETA_RUN_REAL_TRAINING_TESTS") != "1",
    reason="real training is an opt-in integration test; CI uses deterministic fake-pipeline coverage",
)
def test_real_cancel_stops_pipeline_and_training_subprocesses(tmp_path, experiment_ids):
    if not _has_real_training_plugins():
        pytest.skip("Real training tests require cartpole and ppo component plugins installed")
    manager = JobManager(store_path=tmp_path / "jobs.db")
    output, followers = [], []
    manager.job_output.connect(lambda job_id, lines: output.extend(lines))
    manager.sources_changed.connect(lambda job_id, sources: followers.extend(map(Follower, sources.values())))
    experiment_id = experiment_ids()
    job = manager.launch(BASE_EXPERIMENT, real_overrides(experiment_id, 2000000))
    # Wait for the first metrics (from the live stream, which can arrive before Lightning flushes metrics.csv)
    def reported():
        for follower in followers:
            follower.read()
        return any(follower.run.metrics for follower in followers)

    pump(reported, timeout=240)

    assert manager.cancel(job["job_id"])["status"] == "cancelled"
    pump(lambda: manager.job(job["job_id"]).get("finished"), timeout=30)
    assert manager.job(job["job_id"])["status"] == "cancelled"

    # train.py is a grandchild of the job; if it survived, its telemetry stream would keep growing
    # (its system sampler alone appends a record every two seconds).
    stream = next((WorkspacePaths.for_process().results / "logs" / "thetaide" / experiment_id / "ppo").glob("version_*/events.jsonl"))
    size = stream.stat().st_size
    time.sleep(4)
    assert stream.stat().st_size == size
    pid = manager.job(job["job_id"])["pid"]
    if os.name == "nt":
        listing = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True)
        assert str(pid) not in listing.stdout
    assert Path(stream).exists()


def test_failed_run_saves_separate_logs_in_results(jobs, monkeypatch):
    monkeypatch.setattr("frontend.job_manager.prepare_launch", lambda experiment, overrides, **kwargs: {
        "experiment": experiment, "group": "thetaide", "experiment_id": "early_failure",
        "agents": ["ppo"], "total_timesteps": 1, "effective_timesteps": 1, "run_in_parallel": False,
    })
    pipeline = jobs.root / "run_pipeline.py"
    pipeline.write_text("import sys\nprint('output text', flush=True)\nprint('error text', file=sys.stderr, flush=True)\nsys.exit(2)\n", encoding="utf-8")
    job = jobs.launch(f"failure_{tag()}")
    pump(lambda: jobs.status(job) == "failed")
    run_dir = jobs.logs / job["group"] / job["experiment_id"]
    assert (run_dir / f"{job['job_id']}.stdout.log").read_text() == "output text\n"
    assert (run_dir / f"{job['job_id']}.stderr.log").read_text() == "error text\n"
    pump(lambda: {"output text", "error text"} <= set(jobs.output.get(job["job_id"], [])))


def test_detached_runner_continues_queue_and_is_followed_again_after_reconnect(jobs):
    first = jobs.launch(f'detached_a_{tag()}', queue=True)
    second = jobs.launch(f'detached_b_{tag()}', queue=True)
    jobs.manager.start_queue()
    pump(lambda: jobs.output.get(first['job_id']))
    old = jobs.manager
    old.shutdown()
    jobs.release(first)
    # No Qt event processing: the desktop client is disconnected.
    deadline = time.time() + 20
    while time.time() < deadline:
        record = JobStore(old.jobs_dir / 'jobs.db').get_job(second['job_id'])
        if record['status'] == 'running':
            break
        time.sleep(.05)
    else:
        pytest.fail('The detached queue did not start its next job')
    manager = JobManager(store_path=old.jobs_dir / 'jobs.db', project_root=jobs.root, logs_dir=jobs.logs)
    jobs.manager = manager
    jobs.followed.clear()
    manager.sources_changed.connect(jobs._sources_changed)
    pump(lambda: jobs.read(second))
    assert manager.job(first['job_id'])['status'] == 'completed'
    assert jobs.read(second).points('eval/reward', 'transitions') == [(512, 10.0)]
    jobs.release(second)
    pump(lambda: manager.job(second['job_id'])['status'] == 'completed')


def test_completion_while_disconnected_preserves_exit_code_and_output(jobs):
    job = jobs.launch(f'offline_failure_{tag()}')
    pump(lambda: jobs.output.get(job['job_id']))
    old = jobs.manager
    old.shutdown()
    jobs.release(job, code=7)
    deadline = time.time() + 20
    store = JobStore(old.jobs_dir / 'jobs.db')
    while time.time() < deadline and store.get_job(job['job_id'])['status'] == 'running':
        time.sleep(.05)
    manager = JobManager(store_path=old.jobs_dir / 'jobs.db', project_root=jobs.root, logs_dir=jobs.logs)
    jobs.manager = manager
    pump(lambda: manager.ready)
    assert manager.job(job['job_id'])['returncode'] == 7
    assert manager.job(job['job_id'])['status'] == 'failed'
    # Reconnecting preserves durable output without replaying finished archives
    # on the GUI thread (the Results panel reads those on demand).
    assert 'done' in (manager.jobs_dir / f"{job['job_id']}.log").read_text()


def test_cancel_after_reconnect_stops_the_original_process(jobs):
    job = jobs.launch(f'reconnected_cancel_{tag()}')
    pump(lambda: jobs.output.get(job['job_id']))
    old = jobs.manager
    old.shutdown()
    manager = JobManager(store_path=old.jobs_dir / 'jobs.db', project_root=jobs.root, logs_dir=jobs.logs)
    jobs.manager = manager
    pump(lambda: manager.ready)
    assert manager.job(job['job_id'])['pid'] == job['pid']
    assert manager.cancel(job['job_id'])['status'] == 'cancelled'
    pump(lambda: manager.job(job['job_id']).get('finished'))
