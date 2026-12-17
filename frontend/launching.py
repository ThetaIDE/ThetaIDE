"""Queueing an experiment: the decisions shared by the desktop window and the headless daemon.

Nothing here touches widgets. The window keeps its own checks and messages (unsaved edits, the status bar, the
Training Monitor); both it and the daemon's session decide result folders, command-line overrides and run
records through these functions, so a run queued either way looks the same in the run list and on disk.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

from .model import Config, new_run

# The fields of a runner job that a run record keeps.
BACKEND_FIELDS = ("job_id", "experiment", "group", "experiment_id", "agents", "total_timesteps", "effective_timesteps")


def data_dirs(workspace: Path, data_dir: Path | None = None) -> tuple[Path, Path]:
    """(the IDE's data folder, the run store) for a workspace, as `python -m frontend` picks them. Here rather than
    in the headless session so `python -m frontend.daemon --stop` finds the daemon without loading Qt."""
    from src.app.workspace import WorkspacePaths
    state = Path(data_dir) if data_dir else WorkspacePaths(workspace).data_dir
    runs = state / "runs" if state.name == ".thetaide" else state
    ide_data = runs.parent if runs.name == "runs" and runs.parent.name == ".thetaide" else runs
    return ide_data, runs


def config_from_experiment(data: dict | None, fallback_name: str = "default_experiment") -> Config:
    """The run-list record of an experiment, from its YAML as loaded (Config() when there is none)."""
    if not data:
        return Config()
    exp_id = data.get("experiment_id") or fallback_name
    seed = int(data.get("seed") if data.get("seed") is not None else 42)
    steps = int(data.get("total_timesteps") or 10000)
    methods = data.get("methods", {})
    method_name, method = next(iter(methods.items()), ("method", {})) if isinstance(methods, dict) else ("method", {})
    method = method if isinstance(method, dict) else {}
    lr = float(method.get("lr") or 0.0003)
    batch = int(method.get("batch_size") or 64)
    gamma = float(method.get("gamma") or 0.99)
    return Config(name=str(exp_id), method_name=str(method_name), agent=str(method.get("agent") or ""),
                  model=str(method.get("model") or ""), seed=seed, total_timesteps=steps, lr=lr,
                  batch_size=batch, gamma=gamma)


def composed_facts(composed: dict | None) -> dict:
    """What a validated experiment actually declares, for its run record ({} without a composed config)."""
    if not isinstance(composed, dict):
        return {}
    env = composed.get("env")
    return {
        "env": env.get("name") if isinstance(env, dict) else env,
        "seed": composed.get("seed"),
        "total_timesteps": composed.get("total_timesteps"),
        "paradigm": composed.get("paradigm"),
    }


def config_with_facts(config: Config, facts: dict | None) -> Config:
    """`config` with the composed experiment's facts (the paradigm is recorded on the run instead)."""
    known = {key: value for key, value in (facts or {}).items() if key != "paradigm" and value is not None}
    return replace(config, **known) if known else config


def launch_group(composed: dict | None, experiment: str | None) -> str | None:
    """The results group a launch writes under: the composed config's `group`, else the experiment's folder."""
    return (composed or {}).get("group") or (experiment or "").split("/")[0] or None


def stamp_format(composed: dict | None) -> str:
    """The strftime format of a timestamped launch's folder (the experiment may choose its own)."""
    from src.app.pipeline.result_paths import EXPERIMENT_STAMP_FORMAT
    return (composed or {}).get("experiment_stamp_format", EXPERIMENT_STAMP_FORMAT)


def resumes_study(composed: dict | None) -> bool:
    """True when the experiment's tuner resumes its study, which must keep writing to the same folder."""
    tuning = (composed or {}).get("tuning") or {}
    options = (tuning.get("options") or {}).get(tuning.get("component")) or {}
    return options.get("study_mode") == "resume"


def next_experiment_id(name: str, *, group: str | None, issued: set, logs_dir: Path,
                       is_recover: bool = False, now: datetime | None = None, stamp_format: str | None = None) -> str:
    """<name>/<stamp>, with a counter for launches that share a stamp. Recovery keeps `name` as it is."""
    if is_recover:
        return name
    from src.app.pipeline.result_paths import EXPERIMENT_STAMP_FORMAT, saved_run_id
    base = saved_run_id(name, (now or datetime.now()).strftime(stamp_format or EXPERIMENT_STAMP_FORMAT))
    experiment_id, n = base, 2
    while experiment_id in issued or (group and (Path(logs_dir) / group / experiment_id).exists()):
        experiment_id, n = f"{base}-{n}", n + 1
    issued.add(experiment_id)
    return experiment_id


def label_slug(label: str) -> str:
    """A variant label as a folder-name suffix: 'edit on' -> 'edit-on'."""
    return "".join(c if c.isalnum() or c in "-_." else "-" for c in label).strip("-.") or "variant"


@dataclass(frozen=True)
class QueuePlan:
    """What to hand the runner for one queued experiment."""

    experiment: str
    experiment_id: str
    overrides: list[str]
    overwrite: bool
    extra: list[str]
    label: str

    @property
    def command(self) -> str:
        return f"python run_pipeline.py {self.experiment} {' '.join(self.overrides)}"


def plan_queue(experiment: str, config_name: str, *, base_overrides: Iterable[str] = (),
               extra_overrides: Iterable[Any] = (), label: str = "", timestamp: bool = False,
               is_recover: bool = False, composed: dict | None = None, unique_id: Callable[..., str]) -> QueuePlan:
    """The results folder and command line for queueing `experiment`.

    A labelled variant gets its own folder (<result id>-<label>) so variants never overwrite each other or earlier
    results; with timestamping each launch gets a new folder; otherwise the run writes to its result id.
    A tuner resuming its study (`composed`'s tuning options) keeps its folder, so it is never timestamped.
    `unique_id(name, is_recover=False)` makes a folder name unique (the window's or the session's)."""
    timestamp = timestamp and not resumes_study(composed)
    from src.app.pipeline.result_paths import result_identity
    _, result_id = result_identity(experiment, experiment_id=config_name)
    label = str(label or "").strip()
    if label:
        experiment_id = unique_id(f"{result_id}-{label_slug(label)}")
    else:
        experiment_id = unique_id(result_id, is_recover=is_recover) if timestamp else result_id
    extra = [str(o) for o in extra_overrides or ()]
    overrides = [o for o in [*base_overrides, *extra] if not o.startswith("++experiment_id=")]
    overrides.append(f"++experiment_id='{experiment_id}'")
    return QueuePlan(experiment, experiment_id, overrides, overwrite=not (timestamp or label), extra=extra, label=label)


def queued_run(config: Config, job: dict, *, description: str = "", paradigm: str | None = None) -> dict:
    """The run record of a job the runner accepted into its queue."""
    run = new_run(config, simulated=False)
    run["description"] = description
    run["paradigm"] = paradigm
    run.update(status="queued", log_since=0, metrics_since=0, metrics_byte=0, queue_position=job.get("position"),
               backend={key: job.get(key) for key in BACKEND_FIELDS})
    return run


def record_variant(run: dict, extra: list[str], label: str) -> bool:
    """Note a variant's overrides and label on its run record. True when there was anything to note."""
    if not (extra or label):
        return False
    run["overrides"] = list(extra)
    run["label"] = label or None
    return True
