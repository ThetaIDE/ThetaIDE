"""The daemon's window-less session: runs, selection and validation, and queueing like the window."""
import re
from pathlib import Path

import pytest
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication

from frontend.app import Window  # before the QApplication: it loads Qt WebEngine
from frontend.headless_session import HeadlessSession
from frontend.model import Config, Store, new_run
from src.app.services.config_service import LaunchError

app = QApplication.instance() or QApplication([])


class FakeJobs(QObject):
    job_changed = pyqtSignal(dict)
    readiness_changed = pyqtSignal(bool, str)

    def __init__(self, root: Path):
        super().__init__()
        self.ready = True
        self.jobs: dict = {}
        self.logs_dir = root / "results" / "logs"
        self.jobs_dir = root / "jobs"
        self.jobs_dir.mkdir(parents=True)
        self.launched: list = []
        self.started = 0
        self.refuse = None

    def launch(self, experiment, overrides, queue=False, overwrite=False):
        if self.refuse:
            raise LaunchError(self.refuse)
        job_id = f"j{len(self.launched) + 1}"
        experiment_id = overrides[-1].split("=", 1)[1].strip("'")
        job = {"job_id": job_id, "experiment": experiment, "group": experiment.split("/")[0],
               "experiment_id": experiment_id, "status": "queued", "position": 0}
        self.launched.append((experiment, list(overrides), overwrite))
        self.jobs[job_id] = job
        return job

    def start_queue(self):
        self.started += 1

    def log_lines(self, job_id):
        return []


class FakeBackend:
    def __init__(self):
        self.reply = {"valid": True, "config": {"env": {"name": "CartPole-v1"}, "seed": 3, "paradigm": "online_rl"},
                      "errors": []}
        self.pending = []

    def compose(self, name, overrides, callback):
        self.pending.append((name, callback))

    def finish(self):
        for _name, callback in self.pending:
            callback(self.reply, None)
        self.pending.clear()


@pytest.fixture
def session(tmp_path):
    from src.app.workspace import WorkspacePaths
    workspace = tmp_path / "ws"
    experiment = WorkspacePaths(workspace).config_location("experiment/g/cartpole.yaml")
    experiment.parent.mkdir(parents=True)
    experiment.write_text(
        "experiment_id: cartpole\ndescription: try it\nmethods:\n  ppo:\n    agent: ppo\n", encoding="utf-8")
    jobs, backend = FakeJobs(tmp_path), FakeBackend()
    s = HeadlessSession(workspace, tmp_path / ".thetaide", jobs=jobs, backend=backend, hub_client=object(), configure=False)
    s.test_backend = backend
    yield s
    s.shutdown()


def select(session):
    selector = "experiment/g/cartpole.yaml"
    session.on_config_file_selected(session.workspace_paths.config_location(selector), selector)


def test_runs_live_where_the_desktop_keeps_them(tmp_path):
    from src.app.workspace import WorkspacePaths
    for data_dir in (None, tmp_path / "custom"):
        s = HeadlessSession(tmp_path, data_dir, jobs=FakeJobs(tmp_path / str(data_dir and "b" or "a")),
                            backend=FakeBackend(), hub_client=object(), configure=False)
        assert s.store.root == WorkspacePaths(tmp_path, data_dir).history
        s.shutdown()


def test_a_runs_output_comes_from_its_log_once_the_runner_forgot_it(session):
    run = {"backend": {"job_id": "j9"}}
    assert session.log_lines_for_run(run) == ([], "No output was saved for this run (j9.log is missing).")
    (session.jobs.jobs_dir / "j9.log").write_text("epoch 1\nepoch 2\n", encoding="utf-8")
    assert session.log_lines_for_run(run) == (["epoch 1", "epoch 2"], "")
    assert "outside ThetaIDE" in session.log_lines_for_run({"backend": {}})[1]


def test_selecting_an_experiment_validates_it_like_the_window(session):
    select(session)
    assert session.current_experiment == "g/cartpole"
    assert session.compose_timer.isActive() and not session.compose_valid  # pending, as the bridge waits for
    session.test_backend.finish()
    assert not session.compose_timer.isActive() and session.compose_valid and session.compose_error is None
    assert session.composed_facts["env"] == "CartPole-v1"

    session.test_backend.reply = {"valid": False, "errors": [{"stage": "compose", "message": "Could not find 'model/big'"}]}
    select(session)
    session.test_backend.finish()
    assert not session.compose_valid and session.compose_error.startswith("[compose]")
    assert session.check_missing_components() == ["model: big"]


def test_queueing_records_the_run_where_the_desktop_reads_it(session):
    with pytest.raises(LaunchError, match="No experiment"):
        session.queue_current(strict=True)
    select(session)
    with pytest.raises(LaunchError, match="Fix config errors"):
        session.queue_current(strict=True)  # validation has not finished
    session.test_backend.finish()

    run = session.queue_current(start=True, extra_overrides=["++model.use_edit=true"], label="edit on", strict=True)
    experiment, overrides, overwrite = session.jobs.launched[0]
    assert experiment == "g/cartpole" and overwrite is False
    assert overrides[0] == "++model.use_edit=true"
    # A variant gets its own folder, with a new timestamped run inside it on every launch (as in the window).
    assert re.fullmatch(r"\+\+experiment_id='cartpole-edit-on/\d{4}-\d{4}'", overrides[1])
    assert session.jobs.started == 1
    assert run["status"] == "queued" and run["label"] == "edit on" and run["description"] == "try it"
    assert run["config"]["env"] == "CartPole-v1" and run["paradigm"] == "online_rl"
    assert session.runs[0] is run

    stored, _errors = session.store.load()
    assert [r["id"] for r in stored] == [run["id"]]  # the desktop's run list shows it

    session.jobs.refuse = "Training runner is connecting"
    assert session.queue_current() is None
    with pytest.raises(LaunchError, match="connecting"):
        session.queue_current(strict=True)


def test_run_statuses_follow_the_runner_and_runs_from_the_desktop_appear(session):
    select(session)
    session.test_backend.finish()
    run = session.queue_current(strict=True)
    job = dict(session.jobs.jobs[run["backend"]["job_id"]], status="pending")
    session.jobs.job_changed.emit(job)
    assert run["status"] == "starting" and run in session.active_runs
    session.jobs.job_changed.emit(dict(job, status="completed"))
    assert run["status"] == "completed" and session.store.load()[0][0]["status"] == "completed"

    desktop = new_run(Config(name="from-desktop"), simulated=False)
    desktop.update(status="completed", backend={})
    Store(session.store.root).save(desktop)
    session.reload_runs()
    assert desktop["id"] in [r["id"] for r in session.runs]


def test_unfinished_runs_whose_job_is_gone_are_interrupted(session):
    run = new_run(Config(name="lost"), simulated=False)
    run.update(status="running", backend={"job_id": "missing"})
    session.store.save(run)
    session.reload_runs()
    assert next(r for r in session.runs if r["id"] == run["id"])["status"] == "interrupted"


def test_the_window_offers_what_plugins_call_on_either_session():
    """A plugin gets the window from ide_session() or this session from the daemon, and calls the same methods."""
    for name in ("on_config_file_selected", "queue_current", "log_lines_for_run", "run_folder"):
        assert callable(getattr(Window, name, None)) and callable(getattr(HeadlessSession, name, None)), name
