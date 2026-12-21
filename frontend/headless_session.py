"""A workspace session without a window, for the ThetaIDE daemon.

The Theta MCP Server plugin drives the IDE through a window-shaped object: its run list, the selected experiment
and its validation, the job runner, the Hub client. `HeadlessSession` offers the same surface from the services
the window itself uses: the run store (.thetaide/runs), the detached job runner, the private validation
interpreter and the Hub client. Runs it queues are recorded exactly as the window records them (frontend.launching),
so the desktop shows them when it opens, and the desktop's runs show up here.

It needs a running Qt event loop (QCoreApplication is enough): the job runner client and validation deliver their
results through it. Everything here runs on that loop's thread.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .launching import (
    composed_facts,
    config_from_experiment,
    config_with_facts,
    data_dirs,
    launch_group,
    next_experiment_id,
    plan_queue,
    queued_run,
    record_variant,
)
from .model import Store

# How often runs written by a desktop (or another process) are picked up.
RELOAD_SECONDS = 5
# Runner job statuses as the run list names them.
JOB_STATUS = {"pending": "starting"}
PENDING_RUN = ("queued", "starting", "running")


class _ComposeTimer:
    """The window's debounce timer, as the MCP bridge reads it: active while validation is pending."""

    def __init__(self) -> None:
        self.pending = False

    def isActive(self) -> bool:  # noqa: N802 (Qt's name)
        return self.pending


class HeadlessSession(QObject):
    """The window's surface for the MCP bridge, backed by services. See the module docstring."""

    log_message = pyqtSignal(str)

    def __init__(self, workspace: Path, data_dir: Path | None = None, *, jobs: Any = None, backend: Any = None,
                 hub_client: Any = None, configure: bool = True, parent: QObject | None = None):
        super().__init__(parent)
        from src.app.services import configure_workspace
        from src.app.workspace import WorkspacePaths

        ide_data, runs_dir = data_dirs(Path(workspace), data_dir)
        self.workspace_paths = WorkspacePaths(Path(workspace), ide_data)
        if configure:  # point the services (results, configs) at this workspace, as the window does
            os.environ.update(self.workspace_paths.process_environment())
            configure_workspace(self.workspace_paths)
        self.data_dir = ide_data
        self.store = Store(runs_dir)

        settings = None
        if jobs is None or hub_client is None:
            from .settings import SettingsManager
            settings = SettingsManager(ide_data)
        if jobs is None:
            from .job_manager import JobManager
            jobs = JobManager(
                project_root=self.workspace_paths.root,
                logs_dir=self.workspace_paths.results / "logs",
                store_path=runs_dir / "jobs" / "jobs.db",
                settings_path=settings.settings_path,  # the user's settings.toml, as the window passes
                defer_telemetry=True,  # the daemon reads metrics from disk when asked; it never streams them
                parent=self,
            )
        self.jobs = jobs
        if backend is None:
            from .local_backend import LocalBackend
            backend = LocalBackend(self, isolate_validation=True, workspace=self.workspace_paths)
        self.backend = backend
        if hub_client is None:
            try:
                from .hub import HubClient
                hub_client = HubClient(workspace_dir=self.workspace_paths.root, data_dir=ide_data, settings_manager=settings)
            except Exception as exc:  # the Hub tools report it; everything else works
                self.log(f"Component Hub unavailable: {exc}")
        self.hub_client = hub_client

        # The window's attributes the bridge reads. Nothing is "selected" until an agent selects it.
        self.runs: list[dict] = []
        self.selected = None
        self.current_experiment: str | None = None
        self.experiment_data: dict = {}
        self.compose_valid = False
        self.compose_error: str | None = None
        self.composed_config: dict | None = None
        self.composed_facts: dict = {}
        self.compose_timer = _ComposeTimer()
        self.compose_serial = 0
        self.issued_ids: set[str] = set()
        # Not available without a window: the bridge reports that clearly.
        self.config_tree = None
        self.editor_service = None

        self.reload_runs()
        if hasattr(self.jobs, "job_changed"):
            self.jobs.job_changed.connect(self.on_job_changed)
        if hasattr(self.jobs, "readiness_changed"):
            self.jobs.readiness_changed.connect(lambda ready, _error: ready and self.reconcile())
        self._reload = QTimer(self)
        self._reload.setInterval(RELOAD_SECONDS * 1000)
        self._reload.timeout.connect(self.reload_runs)
        self._reload.start()

    # ── Runs ─────────────────────────────────────────────────────────────────

    @property
    def active_runs(self) -> list[dict]:
        return [run for run in self.runs if run.get("status") in ("starting", "running")]

    def log(self, message: str) -> None:
        self.log_message.emit(str(message))

    def reload_runs(self) -> None:
        """Pick up runs recorded since the last look (by a desktop, say), keeping the records already held."""
        loaded, errors = self.store.load_summaries()
        held = {run["id"]: run for run in self.runs}
        for run in loaded:
            mine = held.get(run["id"])
            if mine is None:
                held[run["id"]] = run
            elif run.get("status") != mine.get("status") and mine.get("status") in PENDING_RUN:
                mine["status"] = run["status"]  # another process saw it finish first
        self.runs = sorted(held.values(), key=lambda r: r.get("created", ""), reverse=True)
        for error in errors:
            self.log(error)
        self.reconcile()

    def run_for_job(self, job_id: str) -> dict | None:
        return next((r for r in self.runs if not r.get("simulated") and (r.get("backend") or {}).get("job_id") == job_id), None)

    def on_job_changed(self, job: dict) -> None:
        run = self.run_for_job(job.get("job_id", ""))
        if run is None:
            return
        status = JOB_STATUS.get(job.get("status"), job.get("status"))
        if status and run.get("status") != status:
            run["status"] = status
            self.persist(run)

    def reconcile(self) -> None:
        """Bring unfinished runs up to date with the runner (when it is connected)."""
        if not getattr(self.jobs, "ready", False):
            return
        for run in self.runs:
            if run.get("simulated") or run.get("status") not in PENDING_RUN:
                continue
            job = self.jobs.jobs.get((run.get("backend") or {}).get("job_id", "")) if hasattr(self.jobs, "jobs") else None
            status = JOB_STATUS.get(job["status"], job["status"]) if job else "interrupted"
            if run.get("status") != status:
                run["status"] = status
                self.persist(run)

    def persist(self, run: dict) -> bool:
        run.pop("transient", None)
        try:
            self.store.save(run)
            return True
        except OSError as exc:
            self.log(f"Could not save run {run.get('id')}: {exc}")
            return False

    def run_folder(self, run: dict | None) -> Path | None:
        backend = (run or {}).get("backend") or {}
        if not (backend.get("group") and backend.get("experiment_id")):
            return None
        return Path(self.jobs.logs_dir) / backend["group"] / backend["experiment_id"]

    def log_lines_for_run(self, run: dict | None) -> tuple[list[str], str]:
        if not run or run.get("simulated"):
            return [], "Simulated demo runs have no pipeline output."
        job_id = (run.get("backend") or {}).get("job_id")
        if not job_id:
            return [], "This run was started outside ThetaIDE (command line or Slurm): its output was not captured."
        lines = self.jobs.log_lines(job_id) if hasattr(self.jobs, "log_lines") else []
        if lines:
            return lines, ""
        path = Path(self.jobs.jobs_dir) / f"{job_id}.log"
        try:
            return path.read_text(encoding="utf-8", errors="replace").splitlines(), ""
        except OSError:
            return [], f"No output was saved for this run ({path.name} is missing)."

    # ── The selected experiment and its validation ──────────────────────────

    def on_config_file_selected(self, file_path: Path, rel_path: str) -> None:
        """Select an experiment (the bridge's select_experiment) and validate it, as the window does when a config
        file is selected in its tree."""
        rel = Path(rel_path).as_posix()
        if not rel.startswith("experiment/") or Path(rel).name.startswith("_"):
            self.current_experiment = None
            return
        self.current_experiment = Path(rel).relative_to("experiment").with_suffix("").as_posix()
        try:
            data = yaml.safe_load(Path(file_path).read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            data = None
        self.experiment_data = data if isinstance(data, dict) else {}
        self.request_compose()

    def request_compose(self) -> None:
        name = self.current_experiment
        if not name:
            return
        self.compose_serial += 1
        serial = self.compose_serial
        self.compose_valid, self.compose_error = False, None
        self.composed_config, self.composed_facts = None, {}
        self.compose_timer.pending = True
        self.backend.compose(name, [], lambda data, error: self.compose_finished(serial, data, error))

    def compose_finished(self, serial: int, data: Any, error: str | None) -> None:
        if serial != self.compose_serial:
            return  # another experiment was selected meanwhile
        self.compose_timer.pending = False
        if error or not isinstance(data, dict):
            self.compose_valid, self.compose_error = False, str(error or "Invalid pipeline response")
            return
        self.compose_valid = bool(data.get("valid"))
        self.composed_config = data.get("config") if isinstance(data.get("config"), dict) else None
        self.composed_facts = composed_facts(self.composed_config)
        messages = [f"[{e.get('stage')}] {e.get('message')}" for e in data.get("errors") or []]
        self.compose_error = None if self.compose_valid else (
            messages[0].splitlines()[0] if messages else "Configuration validation failed")

    def check_missing_components(self) -> list[str]:
        """Components the last validation could not find (the window also inspects its open form)."""
        error = self.compose_error or ""
        missing = [f"{kind}: {name}" for kind, name in re.findall(r"Could not find '(agent|model|env|paradigms)/([^']+)'", error)]
        for match in re.findall(r"missing component[s]?: ([^.]+)", error, re.IGNORECASE):
            missing += [item.strip() for item in match.split(",") if item.strip()]
        return list(dict.fromkeys(missing))

    # ── Queueing ─────────────────────────────────────────────────────────────

    def unique_experiment_id(self, name: str, is_recover: bool = False) -> str:
        return next_experiment_id(name, group=launch_group(self.composed_config, self.current_experiment),
                                  issued=self.issued_ids, logs_dir=Path(self.jobs.logs_dir),
                                  is_recover=is_recover)

    def queue_current(self, *, start: bool = False, extra_overrides=(), label: str = "", strict: bool = False,
                      done=None):
        """Queue the selected experiment like the window's Queue button, and return its run record.

        A refusal raises LaunchError when `strict`, and returns None otherwise (after logging it). The launch is
        checked here rather than in a validation process, so the outcome is known on return; `done(run, error)`,
        the window's callback, is also called with it."""
        run = self._queue_current(start=start, extra_overrides=extra_overrides, label=label, strict=strict)
        if done is not None and run is not None:
            done(run, None)
        return run

    def _queue_current(self, *, start: bool, extra_overrides, label: str, strict: bool):
        from src.app.services.config_service import LaunchError

        def refuse(message: str):
            if strict:
                raise LaunchError(message)
            self.log(message)
            return None

        if ((self.composed_config or {}).get("site") or {}).get("scheduler") == "slurm":
            return refuse("Slurm experiments are launched from the desktop's Run button, not queued.")
        if not self.current_experiment:
            return refuse("No experiment is selected.")
        missing = self.check_missing_components()
        if missing:
            return refuse(f"Cannot queue: missing component ({', '.join(missing)}).")
        if not self.compose_valid:
            return refuse(f"Fix config errors before queueing{': ' + self.compose_error if self.compose_error else '.'}")

        data = self.experiment_data
        config = config_from_experiment(data, Path(self.current_experiment).name)
        plan = plan_queue(self.current_experiment, config.name, extra_overrides=extra_overrides, label=label,
                          timestamp=bool(data.get("timestamp_experiment")), is_recover=bool(data.get("recover")),
                          composed=self.composed_config, unique_id=self.unique_experiment_id)
        self.log(f"Queuing {plan.experiment_id}:\n  {plan.command}")
        try:
            job = self.jobs.launch(plan.experiment, plan.overrides, queue=True, overwrite=plan.overwrite)
        except LaunchError as exc:
            if strict:
                raise
            return refuse(str(exc))
        run = queued_run(config_with_facts(config, self.composed_facts), job,
                         description=str(data.get("description") or "").strip(),
                         paradigm=self.composed_facts.get("paradigm"))
        record_variant(run, plan.extra, plan.label)
        if not self.persist(run):
            return refuse("The run was queued but its record could not be saved.")
        self.runs.insert(0, run)
        if start:
            try:
                self.jobs.start_queue()
            except LaunchError as exc:
                self.log(f"Could not start the queue: {exc}")
        return run

    # ── Shutdown ─────────────────────────────────────────────────────────────

    def shutdown(self) -> None:
        """Disconnect from the runner (which keeps training) and stop validation."""
        self._reload.stop()
        for part in (self.jobs, self.backend):
            stop = getattr(part, "shutdown", None)
            if callable(stop):
                try:
                    stop()
                except Exception:
                    pass
