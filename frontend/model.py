"""Portable run records. This module does not import the training backend."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import random
import re
from threading import Lock
from uuid import uuid4

from src.app.workspace import workspace_layout

METHOD = "method"
SUMMARY_VERSION = 2


@dataclass
class Config:
    name: str = "experiment"
    env: str = ""
    method_name: str = METHOD
    agent: str = ""
    model: str = ""
    seed: int = 42
    total_timesteps: int = 10000

    def overrides(self):
        """Hydra overrides for this run's settings, exactly as typed after `run_pipeline.py <experiment>`."""
        method = f"++methods.{self.method_name}"
        overrides = [f"++experiment_id='{self.name}'", f"seed={self.seed}", f"total_timesteps={self.total_timesteps}"]
        if self.agent:
            overrides.append(f"{method}.agent={self.agent}")
        if self.model:
            overrides.append(f"{method}.model={self.model}")
        return overrides

    def command(self, experiment):
        return " ".join(["python", "run_pipeline.py", experiment, *self.overrides()])

    def recipe_yaml(self):
        """A standalone experiment recipe with these settings. Saved under experiment/thetaide/, it gets that
        folder's group defaults (_base.yaml) like every experiment there."""
        return (
            "# @package _global_\n"
            f"# Exported from ThetaIDE. Save under {workspace_layout('experiments', 'thetaide')}/ and run:\n"
            "#   python run_pipeline.py thetaide/<file name without .yaml>\n"
            f"experiment_id: {json.dumps(self.name)}\n"
            f"seed: {self.seed}\ntotal_timesteps: {self.total_timesteps}\n\n"
            f"methods:\n  {self.method_name}:\n"
            + (f"    agent: {self.agent}\n" if self.agent else "")
            + (f"    model: {self.model}\n" if self.model else "")
        )


def sample(config, index):
    rng = random.Random(config.seed * 101 + index)
    progress = index / 60
    reward = max(0, 1 - math.exp(-3.6 * progress) + rng.uniform(-0.04, 0.04))
    return {"step": round(config.total_timesteps * progress),
            "reward": round(reward, 2),
            "loss": round(0.8 * math.exp(-4 * progress) + rng.uniform(0.015, 0.055), 4)}


def new_run(config, simulated=True):
    return {"id": uuid4().hex[:10], "created": datetime.now(timezone.utc).isoformat(),
            "config": asdict(config), "status": "running", "simulated": simulated,
            "metrics": [], "notes": ""}


# Statuses of a backend training job that is still in progress, and those that are final.
LIVE_STATUSES = ("starting", "running")
FINAL_STATUSES = ("completed", "failed", "cancelled", "error", "interrupted")


# The metrics of a simulated run's points, and the metrics.csv columns a trained run logs them under.
METRIC_COLUMNS = {
    "reward": "eval/reward",
    "reward_std": "eval/reward_std",
    "loss": "losses/total_loss",
    "policy_loss": "losses/policy_loss",
    "value_loss": "losses/value_loss",
    "entropy": "losses/entropy",
    "approx_kl": "losses/approx_kl",
}


def reads_static_dataset(paradigm) -> bool:
    """Whether a paradigm trains on a fixed dataset rather than stepping an environment.

    Such a run logs `transitions` as the size of the dataset a learner trained on, constant while that
    learner trains, so its points are placed by training updates (`step`) instead.
    """
    if not paradigm:
        return False
    from .config_panel.catalogs import config_tree

    tree = config_tree()
    rules = tree.paradigms.get(paradigm) if tree is not None else None
    return bool(rules is not None and rules.uses_static_dataset)


def disk_run_id(group, experiment_id):
    """Record ID for a results/logs folder; safe as a run-store folder name."""
    return "cli-" + re.sub(r"[^A-Za-z0-9_-]", "_", f"{group}-{experiment_id}")


def _value(value, kind, fallback):
    try:
        return fallback if value is None else kind(value)
    except (TypeError, ValueError):
        return fallback  # e.g. an unresolved ${...} interpolation in a saved config


def remote_run_is_active(run):
    remote = run.get('remote') or {}
    from src.app.sites.result_state import results_available
    if not remote or results_available(remote):
        return False
    if remote.get('status_error'):
        return False
    state = remote.get('scheduler_state', remote.get('state', run.get('status')))
    return state in ('prepared', 'submitting', 'queued', 'pending', 'configuring',
                     'running', 'completing', 'suspended', 'requeued', 'requeue_hold')


def _remote_status(entry):
    from src.app.sites.execution import TERMINAL
    from src.app.sites.result_state import results_complete

    remote = entry['remote']
    value = remote.get('state', 'unknown')
    if results_complete(remote):
        if value not in TERMINAL:
            value = remote.get('scheduler_state')
        if value not in TERMINAL:
            return 'completed'
    elif value not in ('completed', 'failed', 'cancelled', 'submission_failed'):
        if remote.get('status_error'):
            value = 'unknown'
        elif 'scheduler_state' in remote:
            value = remote['scheduler_state']
    if value in ('configuring', 'requeued', 'requeue_hold'): value = 'pending'
    if value in ('completing', 'suspended'): value = 'running'
    if value in ('pending', 'prepared', 'submitting'): return 'queued'
    if value in ('timeout', 'out_of_memory', 'node_fail', 'preempted', 'boot_fail',
                 'submission_failed', 'deadline', 'revoked'): return 'failed'
    if value in ('completed', 'failed', 'cancelled', 'running'): return value
    return 'incomplete'


def disk_run(entry):
    """Run record for a results/logs folder that no app record links to, such as a command-line run.

    `entry` is one item of catalog.list_runs(). The record is `transient`: it is rebuilt from each listing
    and only written to the run store once something of the user's (such as notes) is attached.
    """
    cfg = entry.get("config") or {}
    methods = cfg.get("methods") or {}
    default = Config()
    method_name, method = next(iter(methods.items()), (METHOD, {}))
    if not isinstance(method, dict):
        method = {}
    config = Config(name=entry["experiment_id"], env=_value(cfg.get("env"), str, default.env),
                    method_name=str(method_name), agent=str(method.get("agent") or ""),
                    model=str(method.get("model") or ""),
                    seed=_value(cfg.get("seed"), int, default.seed),
                    total_timesteps=_value(cfg.get("total_timesteps"), int, default.total_timesteps))
    agents = entry.get("agents") or []
    return {
        "id": disk_run_id(entry["group"], entry["experiment_id"]),
        "created": (agents[0].get("started") if agents else None) or "",
        "config": asdict(config), "status": _remote_status(entry) if entry.get('remote') else ("completed" if entry.get("finished") else "incomplete"),
        **({'remote': entry['remote']} if entry.get('remote') else {}),
        "simulated": False, "metrics": [], "notes": "", "origin": "cli", "transient": True,
        "paradigm": cfg.get("paradigm"),
        "builder_compatible": len(methods) == 1,
        "backend": {"group": entry["group"], "experiment_id": entry["experiment_id"],
                    "agents": [agent["name"] for agent in agents], "total_timesteps": cfg.get("total_timesteps")},
    }


def load_run_metrics(run):
    """The metrics saved with a run, read from its record when only its summary was loaded."""
    path = run.get("_metrics_deferred")
    if path:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
        if record.get("id") != run["id"] or not isinstance(record.get("metrics"), list):
            raise ValueError("Invalid run metric history")
        run["metrics"] = record["metrics"]
        run.pop("_metrics_deferred", None)
    return run["metrics"]


class Store:
    """The desktop's run records. What a training run measured stays in its results folder, not here."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._write_lock = Lock()
        self._latest_save = {}

    def save(self, run):
        ticket = self.reserve_save(run["id"])
        self.save_snapshot(run, ticket)

    def reserve_save(self, run_id):
        ticket = object()
        self._latest_save[run_id] = ticket
        return ticket

    def save_snapshot(self, run, ticket):
        with self._write_lock:
            if self._latest_save.get(run["id"]) is ticket:
                self._save_run(run)

    def _save_run(self, run):
        load_run_metrics(run)  # Never overwrite a deferred history with an empty list.
        record = {key: value for key, value in run.items() if key != "_metrics_deferred"}
        folder = self.root / run["id"]
        folder.mkdir(exist_ok=True)
        temporary = folder / "record.tmp"
        temporary.write_text(json.dumps(record, indent=2), encoding="utf-8")
        temporary.replace(folder / "record.json")
        try:
            self._save_summary(folder / "record.json", record)
        except OSError:
            pass  # The authoritative record remains usable without this derived cache.
        (folder / "config.yaml").write_text(Config(**run["config"]).recipe_yaml(), encoding="utf-8")
        if not run["metrics"]:
            return
        columns = ["step"] + [key for key in METRIC_COLUMNS if any(key in m for m in run["metrics"])]
        cell = lambda value: "" if value is None else value
        rows = [",".join(columns)] + [",".join(str(cell(m.get(key))) for key in columns) for m in run["metrics"]]
        temporary_csv = folder / f"metrics-{uuid4().hex}.tmp"
        try:
            temporary_csv.write_text("\n".join(rows) + "\n", encoding="utf-8")
            temporary_csv.replace(folder / "metrics.csv")
        finally:
            temporary_csv.unlink(missing_ok=True)

    def _save_summary(self, path, run, stamp=None):
        stamp = stamp or self._stamp(path)
        summary = {key: value for key, value in run.items() if key not in ("metrics", "_metrics_deferred")}
        summary["metrics"] = []
        payload = {"version": SUMMARY_VERSION, "stamp": stamp, "run": summary}
        temporary = path.with_name(f"summary-{uuid4().hex}.tmp")
        try:
            temporary.write_text(json.dumps(payload), encoding="utf-8")
            temporary.replace(path.with_name("summary.json"))
        finally:
            temporary.unlink(missing_ok=True)
        return summary

    @staticmethod
    def _stamp(path):
        stat = path.stat()
        return [stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns, stat.st_ino]

    def _cached_summary(self, path, stamp):
        try:
            cached = json.loads(path.with_name("summary.json").read_text(encoding="utf-8"))
            if not isinstance(cached, dict) or cached.get("version") != SUMMARY_VERSION or cached.get("stamp") != stamp:
                return None
            run = cached["run"]
            if not isinstance(run, dict) or run.get("id") != path.parent.name or run.get("metrics") != []:
                return None
            Config(**run["config"])
            for key in ("status", "notes", "created", "simulated"):
                run[key]
            return cached
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def load_summaries(self):
        return self.load(summaries_only=True)

    def load(self, *, summaries_only=False):
        runs, errors = [], []
        for path in self.root.glob("*/record.json"):
            try:
                stamp = self._stamp(path)
                cached = self._cached_summary(path, stamp) if summaries_only else None
                run = cached["run"] if cached else json.loads(path.read_text(encoding="utf-8"))
                Config(**run["config"])
                if run["id"] != path.parent.name or not isinstance(run["metrics"], list):
                    raise ValueError("Invalid run record")
                for key in ("status", "notes", "created", "simulated"):
                    run[key]
                if summaries_only:
                    if not cached:
                        try:
                            summary = self._save_summary(path, run, stamp)
                        except OSError:
                            summary = {key: value for key, value in run.items() if key != "metrics"}
                            summary["metrics"] = []
                        run = summary
                    run["_metrics_deferred"] = str(path)
                if run["status"] == "running" and run["simulated"]:
                    run["status"] = "interrupted"  # live runs are reconnected to the backend instead
                runs.append(run)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                errors.append(f"Could not load {path}: {exc}")
        return sorted(runs, key=lambda r: r["created"], reverse=True), errors
