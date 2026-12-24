"""What exists on disk: environments, experiments, finished and running runs, their metrics, plots and artifacts.

Paths come from the caller (the Results panel), so every group, experiment and agent name is checked to be a
safe relative path, and run files are only read from inside that run's own results folders.
"""

from __future__ import annotations

import copy
import csv
import fnmatch
import io
import json
import math
import os
import shutil
import statistics
import tempfile
import threading
import zipfile
from collections import OrderedDict
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from src.app.core.agent_registry import list_registered_agents
from src.app.pipeline.result_paths import (
    COMPACT_RUN_NAME,
    FIGURE_SPEC_SUFFIX,
    SAVED_RUN_NAME,
    SEED_NAME,
    TRIAL_NAME,
    check_result_path,
    is_run_dir,
    is_seed_version,
    iter_result_versions,
    iter_run_dirs,
    nested_run_names,
    result_experiment_id,
    result_version,
    result_version_order,
)

from .file_activity import stat_activity
from .metrics import latest_version_file, read_metrics_table


def _workspace(workspace=None):
    """The explicit workspace, or the process workspace when omitted."""
    from src.app.workspace import WorkspacePaths
    if workspace is not None:
        return workspace if isinstance(workspace, WorkspacePaths) else WorkspacePaths(workspace)
    return WorkspacePaths.for_process()


def _logs_dir(workspace=None):
    return _workspace(workspace).results / "logs"


def _config_resolver(workspace=None):
    from src.app.workspace import WorkspacePaths
    paths = workspace or WorkspacePaths.for_process()
    return paths.config_resolver()


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def list_environments(*, workspace=None) -> list[dict[str, Any]]:
    envs = []
    resolver = _config_resolver(workspace)
    for selector in resolver.selectors("env"):
        f = resolver.resolve(selector, required=True).file
        if Path(selector).name.startswith("_") or "/_" in selector:
            continue
        try:
            rel_name = Path(selector).relative_to("env").with_suffix("").as_posix()
            envs.append({"name": rel_name, "stem": f.stem, "config": yaml.safe_load(f.read_text(encoding="utf-8"))})
        except (OSError, yaml.YAMLError):
            pass
    return envs


def list_methods() -> dict[str, Any]:
    return {"registered_agents": list_registered_agents(), "method_styles": {}}


def list_experiments(*, workspace=None) -> list[dict[str, Any]]:
    """Experiment configs, skipping internal _base / template files."""
    resolver = _config_resolver(workspace)
    exps = []
    for selector in resolver.selectors("experiment"):
        f = resolver.resolve(selector, required=True).file
        if f.name.startswith("_") or f.parent.name == "methods" or "/methods/" in f.as_posix():
            continue
        rel_path = Path(selector).relative_to("experiment")
        try:
            exps.append(
                {
                    "path": rel_path.as_posix(),
                    "name": rel_path.with_suffix("").as_posix(),
                    "config": yaml.safe_load(f.read_text(encoding="utf-8")),
                }
            )
        except (OSError, yaml.YAMLError):
            pass
    return exps


# agent_summary results by agent folder, valid while the files they were read from are unchanged.
_CATALOG_CACHE_LOCK = threading.RLock()
_SUMMARY_CACHE: dict[Path, tuple[tuple, dict[str, Any] | None]] = {}
# Per-run files, keyed by path and reused until their stamp changes (see _cached_by_stamp)
_CONFIG_SUMMARY_CACHE: dict[Path, tuple[tuple, dict[str, Any]]] = {}
_RUN_METADATA_CACHE: dict[Path, tuple[tuple, dict[str, Any]]] = {}

# The caches above are also kept on disk between sessions: without them, the first list_runs of a session
# parses every metrics.csv (~9 s for 900 agents). Every entry keeps the stamp it was read at and is only
# reused while the file still matches it, as in memory, so a run that changed while the app was closed is
# read again. The file is a convenience: if it can't be read or written, listing works as before.
_PERSISTED_CACHES = {"agents": _SUMMARY_CACHE, "configs": _CONFIG_SUMMARY_CACHE, "metadata": _RUN_METADATA_CACHE}
_PERSISTED_FORMAT = 3
_persisted_loaded_for: Path | None = None  # the logs folder whose cache file has been read this session
_cache_dirty = False  # an entry was computed since the cache file was last written


def _summary_cache_file(*, workspace=None) -> Path:
    logs_dir = _logs_dir(workspace)
    return logs_dir.parent / ".cache" / "catalog-summaries.json"


def _as_tuples(value):
    """JSON turns the stamps' tuples into lists; turn them back so stamps compare equal."""
    return tuple(_as_tuples(v) for v in value) if isinstance(value, list) else value


def _load_persisted_summaries(*, workspace=None) -> None:
    logs_dir = _logs_dir(workspace)
    global _persisted_loaded_for
    if _persisted_loaded_for == logs_dir:
        return
    _persisted_loaded_for = logs_dir
    try:
        data = json.loads(_summary_cache_file(workspace=workspace).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(data, dict) or data.get("format") != _PERSISTED_FORMAT or data.get("logs_dir") != str(logs_dir):
        return
    for name, cache in _PERSISTED_CACHES.items():
        entries = data.get(name)
        if not isinstance(entries, dict):
            continue
        for key, entry in entries.items():
            if isinstance(entry, list) and len(entry) == 2:
                cache.setdefault(Path(key), (_as_tuples(entry[0]), entry[1]))  # this session's entries win


def _save_persisted_summaries(seen: dict[str, set[Path]], *, workspace=None) -> None:
    """Keep only entries for paths this listing saw (runs deleted since drop out), and write the file
    if anything changed. Written to a temporary file and renamed, so a reader never sees half of it."""
    logs_dir = _logs_dir(workspace)
    global _cache_dirty
    pruned = False
    for name, cache in _PERSISTED_CACHES.items():
        for key in [k for k in cache if k.is_relative_to(logs_dir) and k not in seen[name]]:
            del cache[key]
            pruned = True
    if not (_cache_dirty or pruned):
        return
    data: dict[str, Any] = {"format": _PERSISTED_FORMAT, "logs_dir": str(logs_dir)}
    for name, cache in _PERSISTED_CACHES.items():
        entries = {}
        for key, (stamp, value) in cache.items():
            if not key.is_relative_to(logs_dir):
                continue
            try:
                json.dumps(value, allow_nan=True)  # values JSON can't hold (a YAML date) stay in memory only
            except (TypeError, ValueError):
                continue
            entries[str(key)] = [stamp, value]
        data[name] = entries
    target = _summary_cache_file(workspace=workspace)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(data), encoding="utf-8")
        os.replace(temporary, target)
        _cache_dirty = False
    except OSError:
        pass  # e.g. a read-only results folder: the next session reads the files again


def _file_stamp(path: Path | None) -> tuple:
    if path is None:
        return (None,)
    try:
        stat = path.stat()
    except OSError:
        return (str(path), None)
    return (str(path), stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns, stat.st_ino)


def agent_summary(agent_dir: Path) -> dict[str, Any] | None:
    """Timing and reward summary for one agent of a run, or None if it never logged anything.

    Cached until the newest runtime.json or metrics.csv changes, so listing many runs stays cheap.
    """
    runtime_file = latest_version_file(agent_dir, "runtime.json")
    metrics_file = latest_version_file(agent_dir, "metrics.csv")
    # No .resolve(): the paths come from the workspace logs folder, already absolute, and resolving three paths per agent
    # (an lstat for every path segment) was most of a repeated list_runs
    key = agent_dir
    stamp = (_file_stamp(runtime_file), _file_stamp(metrics_file))
    cached = _SUMMARY_CACHE.get(key)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    summary = _read_agent_summary(agent_dir, runtime_file, metrics_file)
    _SUMMARY_CACHE[key] = (stamp, summary)
    _mark_cache_dirty()
    return summary


def _mark_cache_dirty() -> None:
    global _cache_dirty
    _cache_dirty = True


def runtime_started(runtime: dict[str, Any]) -> str | None:
    """When a version started, as Lightning (start_time_iso) or the metrics contract (timestamp) records it."""
    return runtime.get("start_time_iso") or runtime.get("timestamp")


def runtime_finished(runtime: dict[str, Any]) -> str | None:
    """When a version finished, as Lightning (end_time_iso) or the metrics contract (completed_at) records it."""
    return runtime.get("end_time_iso") or runtime.get("completed_at")


def _read_agent_summary(agent_dir: Path, runtime_file: Path | None, metrics_file: Path | None) -> dict[str, Any] | None:
    if runtime_file is None and metrics_file is None:
        return None
    runtime: dict[str, Any] = {}
    if runtime_file is not None:
        try:
            runtime = json.loads(runtime_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            runtime = {}
    rewards, timesteps = [], None
    if metrics_file is not None:
        try:
            with open(metrics_file, encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    # Only rows with a step count, as the GUI's charts (metric_points) use: Lightning also
                    # repeats each evaluation in an epoch row without one.
                    transitions = _float(row.get("transitions"))
                    if transitions is None:
                        continue
                    timesteps = max(timesteps or 0, round(transitions))
                    reward = _float(row.get("eval/reward"))
                    if reward is not None:
                        rewards.append(reward)
        except (OSError, csv.Error):
            pass
    return {
        "name": agent_dir.name,
        "started": runtime_started(runtime),
        "finished": runtime_finished(runtime),
        "training_time_seconds": _float(runtime.get("training_time_seconds")),
        "timesteps": timesteps,
        "best_reward": max(rewards) if rewards else None,
        "latest_reward": rewards[-1] if rewards else None,
    }


def _cached_by_stamp(cache: dict, path: Path, load):
    """load(path), reused until the file's mtime or size changes (or it appears or disappears)."""
    stamp = _file_stamp(path)
    cached = cache.get(path)
    if cached is not None and cached[0] == stamp:
        return copy.deepcopy(cached[1])
    value = load(path)
    cache[path] = (stamp, value)
    _mark_cache_dirty()
    return copy.deepcopy(value)  # callers get their own copy; the cached one must not change


def run_config_summary(run_dir: Path) -> dict[str, Any]:
    """The fields of a run's saved Hydra config (config.yaml) that the Results browser shows.

    Cached per file: listing runs re-read every run's config.yaml, and YAML parsing was about two thirds
    of a repeated list_runs."""
    return _cached_by_stamp(_CONFIG_SUMMARY_CACHE, run_dir / "config.yaml", _read_config_summary)


def _read_run_metadata(runtime_file: Path) -> dict[str, Any]:
    try:
        return json.loads(runtime_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _read_config_summary(config_file: Path) -> dict[str, Any]:
    try:
        cfg = yaml.safe_load(config_file.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    if not isinstance(cfg, dict):
        return {}
    saved_id = Path(str(cfg.get("experiment_id") or ""))
    saved_run = len(saved_id.parts) > 1 and SAVED_RUN_NAME.fullmatch(saved_id.name) is not None
    env = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}
    methods = cfg.get("methods") if isinstance(cfg.get("methods"), dict) else {}
    return {
        **({"saved_run": True} if saved_run else {}),
        "env": env.get("name"),
        "env_id": env.get("env_id"),
        "seed": cfg.get("seed"),
        "total_timesteps": cfg.get("total_timesteps"),
        "paradigm": cfg.get("paradigm"),
        "methods": {
            name: {key: settings.get(key) for key in ("agent", "model")}
            for name, settings in methods.items()
            if isinstance(settings, dict)
        },
    }


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _result_replicates(run_dir: Path, *, workspace=None):
    """Execution records identify seed versions separately from a trial's objective version."""
    logs_dir = _logs_dir(workspace)
    found = {}
    relative = run_dir.relative_to(logs_dir)
    experiment_id = Path(*relative.parts[1:]).as_posix()
    base = logs_dir.parent / "executions" / relative.parts[0]
    roots = {base / experiment_id, base / result_experiment_id(experiment_id)}
    for path in sorted(path for root in roots for path in root.glob("*/manifest.json")):
        manifest = _read_json(path)
        parent = manifest.get("parent") or {}
        for run in manifest.get("runs", []):
            if run.get("experiment_id") != experiment_id or not run.get("version"):
                continue
            agent = run.get("agent") or run.get("method")
            if not agent:
                continue
            found[(agent, run["version"])] = {
                "seed": run.get("training_seed"), "status": run.get("status"),
                **({"trial_version": parent.get("result_version", parent.get("log_version")), "study": parent.get("study"),
                    "trial_number": parent.get("trial_number")} if parent.get("kind") == "trial" else {}),
            }
    return found


def run_version_details(group: str, experiment_id: str, *, workspace=None) -> dict:
    """Read seed metadata without walking the run's artifact files."""
    check_result_path(group, nested=False)
    check_result_path(experiment_id)
    return _result_replicates(_logs_dir(workspace) / group / experiment_id, workspace=workspace)


def _remote_result_record(run_dir: Path, *, workspace=None):
    """Find the exact remote execution owning this downloaded result directory."""
    logs_dir = _logs_dir(workspace)
    relative = run_dir.relative_to(logs_dir)
    group, experiment = relative.parts[0], Path(*relative.parts[1:]).as_posix()
    for view in _remote_launches(workspace):
        if view.get('group') == group and view.get('result_experiment_id') == experiment:
            return view
    return None


def _remote_launches(workspace=None):
    """Synced site executions as remote runs: the jobs of one launch share a result folder and one view."""
    from src.app.sites.result_state import launch_view
    from src.app.sites.storage import syncs_path
    state = _read_json(syncs_path(_workspace(workspace).root))
    launches = {}
    for site, sync in state.items():
        for record in sync.get('executions', []):
            key = (site, record.get('group'), record.get('result_experiment_id'))
            launches.setdefault(key, []).append({**record, 'site': site, 'last_sync': sync.get('last_sync')})
    return [launch_view(records) for records in launches.values()]


def _result_snapshot(run_dir: Path, replicates=None, *, workspace=None):
    """Published versions and checkpoint folders; active trials never enter Results."""
    logs_dir = _logs_dir(workspace)
    from src.app.pipeline.trial_artifacts import trial_checkpoint_dir, trial_logs
    from src.app.sites.result_state import results_available
    remote = _remote_result_record(run_dir, workspace=workspace)
    remote_available = remote is not None and results_available(remote)
    if remote is not None and not remote_available:
        return {}, set(), set(), True
    versions, terminal_trials, trial_states = {}, set(), {}
    if replicates is None:
        replicates = _result_replicates(run_dir, workspace=workspace)
    checkpoint_root = logs_dir.parent / "checkpoints" / run_dir.relative_to(logs_dir)
    active_methods = set()
    for path in [*checkpoint_root.glob("*/tuning_summary.json"),
                 *checkpoint_root.glob("*/sweeps/*/tuning_summary.json")]:
        summary = _read_json(path)
        method = summary.get("log_method") or path.relative_to(checkpoint_root).parts[0]
        if summary.get("stop_reason") == "running":
            active_methods.add(method)
        for trial in summary.get("trials", []):
            terminal = trial.get("state") in ("complete", "pruned", "fail")
            if trial.get("log_version"):
                trial_states[(method, trial["log_version"])] = terminal
            agent_dir = run_dir / method
            actual = trial_logs(agent_dir, trial)
            if actual != agent_dir:
                trial_states[(method, actual.name)] = terminal
            if terminal and summary.get("study") and isinstance(trial.get("id"), int) and trial["id"] >= 0:
                directory = trial_checkpoint_dir(checkpoint_root / path.relative_to(checkpoint_root).parts[0],
                                                 summary["study"], trial["id"])
                terminal_trials.add(directory.relative_to(checkpoint_root).parts)
    complete_methods = set()
    in_progress = bool(active_methods)
    if run_dir.is_dir():
        for agent_dir in run_dir.iterdir():
            if not agent_dir.is_dir():
                continue
            all_versions = [p for p in iter_result_versions(agent_dir)
                            if not TRIAL_NAME.fullmatch(p.name) or any(child.is_file() for child in p.iterdir())]
            completed = []
            for version in all_versions:
                runtime = _read_json(version / "runtime.json")
                name = version.relative_to(agent_dir).as_posix()
                key = (agent_dir.name, name)
                terminal = trial_states.get((agent_dir.name, name.split("/", 1)[0]))
                if key in replicates:
                    terminal = replicates[key]["status"] in ("completed", "failed", "cancelled")
                if terminal is None and is_seed_version(name):
                    status = _read_json(checkpoint_root / agent_dir.name / name / "execution.json").get("status")
                    terminal = status in ("completed", "failed", "cancelled", "pruned") if status else None
                if remote_available or terminal is True or (terminal is None and not name.startswith("version_sweep_") and
                                        runtime_finished(runtime)):
                    completed.append(name)
            if completed:
                versions[agent_dir.name] = sorted(completed, key=result_version_order)
            if all_versions and len(completed) == len(all_versions) and agent_dir.name not in active_methods:
                complete_methods.add(agent_dir.name)
            elif all_versions:
                in_progress = True
    if remote_available:
        complete_methods.update(versions)
        in_progress = False
    return versions, complete_methods, terminal_trials, in_progress


def list_runs(completed_only: bool = False, *, workspace=None, targets=None, branches=()) -> list[dict[str, Any]]:
    """Every experiment folder under results/logs, however it was launched (GUI, CLI or SLURM).

    `agents` lists each agent that logged something, with its timing and reward summary;
    `finished` is true once every agent has recorded an end time, or the remote
    allocation has terminated. With `completed_only`, ongoing local experiments
    expose only finalized versions; terminated remote runs expose the downloaded
    snapshot, with `incomplete_results` distinguishing failed publication.
    """
    with _CATALOG_CACHE_LOCK:
        logs_dir = _logs_dir(workspace)
        from src.app.sites.result_state import results_available, results_complete

        runs = []
        remote_launches = _remote_launches(workspace)
        remote_by_identity = {}
        for remote in remote_launches:
            remote_by_identity.setdefault((remote.get("group"), remote.get("result_experiment_id")), remote)
        if targets is None:
            _load_persisted_summaries(workspace=workspace)
            directories = iter_run_dirs(logs_dir)
        else:
            targets = set(targets)
            directories = set()
            for branch in branches:
                if branch:
                    check_result_path(branch)
                path = logs_dir / branch
                if path.resolve().is_relative_to(logs_dir.resolve()):
                    directories.update(iter_run_dirs(logs_dir, path))
            for group, experiment in sorted(targets):
                check_result_path(group, nested=False)
                check_result_path(experiment)
                path = logs_dir / group / experiment
                if (path.is_dir() and not path.is_symlink() and path.resolve().is_relative_to(logs_dir.resolve())
                        and is_run_dir(path)):
                    directories.add(path)
            directories = sorted(directories)
        seen: dict[str, set[Path]] = {name: set() for name in _PERSISTED_CACHES}
        for run_dir in directories:
            group, experiment_id = run_dir.relative_to(logs_dir).as_posix().split("/", 1)
            metadata = _cached_by_stamp(_RUN_METADATA_CACHE, run_dir / "runtime.json", _read_run_metadata)
            agent_dirs = sorted(p for p in run_dir.iterdir() if p.is_dir())
            seen["metadata"].add(run_dir / "runtime.json")
            seen["configs"].add(run_dir / "config.yaml")
            seen["agents"].update(agent_dirs)
            remote = remote_by_identity.get((group, experiment_id))
            remote_available = remote is not None and results_available(remote)
            if completed_only:
                versions, _, _, in_progress = _result_snapshot(run_dir, workspace=workspace)
                agents = []
                for name, names in versions.items():
                    method = run_dir / name
                    metrics = next((method / version / "metrics.csv" for version in reversed(names)
                                    if (method / version / "metrics.csv").is_file()), None)
                    if metrics is None and not any(TRIAL_NAME.fullmatch(version.split("/")[0]) or is_seed_version(version)
                                                   for version in names):
                        continue
                    version = metrics.parent if metrics else method / names[-1]
                    summary = _read_agent_summary(method, version / "runtime.json", metrics)
                    summary["finished"] = summary["finished"] or True
                    agents.append(summary)
                if not agents and not remote_available:
                    continue
            else:
                agents = [summary for agent_dir in agent_dirs if (summary := agent_summary(agent_dir)) is not None]
                known = {agent["name"] for agent in agents}
                checkpoint_root = logs_dir.parent / "checkpoints" / group / experiment_id
                for method in agent_dirs:
                    if method.name in known:
                        continue
                    record = latest_version_file(checkpoint_root / method.name, "execution.json")
                    if record is None or not SEED_NAME.fullmatch(record.parent.name):
                        continue
                    status = _read_json(record).get("status")
                    summary = _read_agent_summary(method, method / "runtime.json", None)
                    summary["finished"] = status in ("completed", "failed", "cancelled", "pruned")
                    agents.append(summary)
            started = None
            if COMPACT_RUN_NAME.fullmatch(run_dir.name) and not any(
                agent.get("started") for agent in agents
            ):
                # A compact stamp has no year and sorts by time of day. Use
                # launch metadata or the folder's time for log-only runs.
                try:
                    started = runtime_started(metadata) or datetime.fromtimestamp(run_dir.stat().st_mtime).isoformat()
                except FileNotFoundError:
                    pass
            runs.append(
                {
                    "group": group,
                    "experiment_id": experiment_id,
                    "metadata": metadata,
                    **({"started": started} if started else {}),
                    "config": run_config_summary(run_dir),
                    "agents": agents,
                    **({"result_revision": str(hash(tuple(_SUMMARY_CACHE.get(path, ((),))[0]
                                                          for path in agent_dirs)))}
                       if not completed_only else {}),
                    **({"completed_versions": versions, "in_progress": in_progress} if completed_only else {}),
                    **({"has_run_logs": True} if any(run_dir.glob("*.stderr.log")) or
                       any(run_dir.glob("*.combined.log")) or remote_available else {}),
                    "finished": remote_available or (bool(agents) and all(agent["finished"] for agent in agents)),
                }
            )
        if targets is None:
            _save_persisted_summaries(seen, workspace=workspace)
        by_identity = {(entry["group"], entry["experiment_id"]): entry for entry in runs}
        for remote in remote_launches:
            identity = remote.get('result_experiment_id', '')
            key = remote.get("group"), identity
            relative = f"{key[0]}/{identity}"
            if targets is not None and key not in targets and not any(
                    not branch or relative == branch or relative.startswith(branch + "/") for branch in branches):
                continue
            if (entry := by_identity.get(key)) is not None:
                entry['remote'] = remote
                entry['incomplete_results'] = results_available(remote) and not results_complete(remote)
            elif not completed_only or results_available(remote):
                runs.append({'group': remote['group'], 'experiment_id': identity, 'config': {}, 'metadata': {},
                             'agents': [], 'finished': results_available(remote),
                             'incomplete_results': results_available(remote) and not results_complete(remote),
                             **({'has_run_logs': True, 'completed_versions': {}, 'in_progress': False}
                                if results_available(remote) else {}),
                             'remote': remote})
        return runs


def check_path_segment(part: str) -> None:
    """Reject names that could step outside results/ (e.g. '..', a slash or a drive letter)."""
    if not part or part in (".", "..") or any(c in part for c in "/\\\x00") or ":" in part:
        raise ValueError(f"Invalid path segment: {part!r}")


def run_metrics(
    group: str, experiment_id: str, agent: str, version: str | None = None, since: int = 0,
    completed_only: bool = False,
*, workspace=None) -> dict[str, Any]:
    """Every row of an agent's metrics.csv (as text), with every column the engine logged.

    `version` picks a trial/seed path or legacy version folder. `since` skips rows the caller already has,
    so a client following a run that is still training reads only new rows; `total_rows` says where to
    resume. Raises FileNotFoundError if there are no such metrics, ValueError for a bad name.
    """
    logs_dir = _logs_dir(workspace)
    check_result_path(experiment_id)
    for part in (group, agent):
        check_path_segment(part)
    agent_dir = logs_dir / group / experiment_id / agent
    versions = sorted((p.relative_to(agent_dir).as_posix() for p in iter_result_versions(agent_dir)
                       if (p / "metrics.csv").is_file()), key=result_version_order)
    name = None
    if version is not None:
        name = version if version.startswith(("version_", "trial_", "seed_")) else f"version_{version}"
        check_result_path(name)
        if result_version(name.split("/")) != name:
            raise ValueError(f"Invalid result version: {version!r}")
    if completed_only:
        published, _, _, _ = _result_snapshot(agent_dir.parent, workspace=workspace)
        versions = [name for name in versions if name in published.get(agent, [])]
        if name is None:
            name = versions[-1] if versions else None
        if name not in versions:
            raise FileNotFoundError(f"No completed metrics for {group}/{experiment_id}/{agent}")
    if name is None:
        metrics_file = latest_version_file(agent_dir, "metrics.csv")
    else:
        if name not in versions:
            raise FileNotFoundError(f"No metrics for {group}/{experiment_id}/{agent}")
        metrics_file = agent_dir / name / "metrics.csv"
    if metrics_file is None or not metrics_file.exists():
        raise FileNotFoundError(f"No metrics for {group}/{experiment_id}/{agent}")
    rows, columns, total = _metrics_rows(metrics_file, max(int(since), 0))
    return {
        "metrics": rows,
        "columns": columns,
        "total_rows": total,
        "version": metrics_file.parent.relative_to(agent_dir).as_posix(),
        "versions": versions,
        "source": str(metrics_file),
    }


def _metric_summary(path: Path, metrics) -> tuple[dict[str, dict], list[str]]:
    """The last and highest value of each of ``metrics`` in one metrics.csv, with the steps it covers, and its columns."""
    with open(path, encoding="utf-8", newline="") as stream:
        rows = csv.reader(stream)
        header = next(rows, [])
        columns = {name: index for index, name in enumerate(header)}
        position = columns.get("transitions", columns.get("step"))
        wanted = [(metric, columns[metric]) for metric in metrics if metric in columns]
        found: dict[str, dict] = {}
        for row in rows:
            for metric, index in wanted:
                value = _float(row[index]) if index < len(row) else None
                if value is None:
                    continue
                entry = found.setdefault(metric, {"last": value, "best": value, "step": None})
                entry["last"], entry["best"] = value, max(entry["best"], value)
                if position is not None and (step := _float(row[position])) is not None:
                    entry["step"] = round(step)
    return found, header


def method_scores(folder: str, metrics=("eval/reward",), *, workspace=None) -> list[dict[str, Any]]:
    """Each method's scores averaged over its seeds, for every run at or below ``folder`` (a group, a folder or a run).

    An entry covers one metric of one method, and each trial of a tuned method has its own. `last` and `best` average
    each seed's final and highest value, with the standard deviation over seeds beside them; `step` is the earliest
    final step among the seeds, so a seed that is behind shows. A metric that no seed logged has no `seeds` and lists
    the `columns` that exist. Only metrics below ``folder`` are read.
    """
    check_result_path(folder)
    logs_dir = _logs_dir(workspace)
    start = logs_dir / folder
    if not start.is_dir() or not start.resolve().is_relative_to(logs_dir.resolve()):
        raise FileNotFoundError(f"No results under {folder!r}")
    scores = []
    for run_dir in iter_run_dirs(logs_dir, start):
        saved = nested_run_names(run_dir)
        for method in sorted(p for p in run_dir.iterdir() if p.is_dir() and not p.is_symlink() and p.name not in saved):
            replicates: dict[str | None, list[Path]] = {}
            for version in sorted(iter_result_versions(method),
                                  key=lambda p: result_version_order(p.relative_to(method).as_posix())):
                trial = version.relative_to(method).parts[0]
                if (version / "metrics.csv").is_file():
                    replicates.setdefault(trial if TRIAL_NAME.fullmatch(trial) else None, []).append(version)
            for trial, versions in replicates.items():
                # A trial's own metrics.csv aggregates its seeds; count the seeds when it has them.
                versions = [v for v in versions if is_seed_version(v.relative_to(method).as_posix())] or versions[-1:]
                read = [_metric_summary(version / "metrics.csv", metrics) for version in versions]
                for metric in metrics:
                    values = [found[metric] for found, _ in read if metric in found]
                    entry = {"run": run_dir.relative_to(logs_dir).as_posix(), "method": method.name,
                             **({"trial": trial} if trial else {}), "metric": metric, "seeds": len(values)}
                    if values:
                        for key in ("last", "best"):
                            numbers = [value[key] for value in values]
                            entry[key] = statistics.fmean(numbers)
                            finite = all(map(math.isfinite, numbers))  # stdev() rejects a diverged seed's nan
                            entry[f"{key}_sd"] = statistics.stdev(numbers) if finite and len(numbers) > 1 else None
                        entry["step"] = min((v["step"] for v in values if v["step"] is not None), default=None)
                    else:
                        entry["columns"] = sorted({name for _, header in read for name in header})
                    scores.append(entry)
    return scores


class _MetricsTail:
    """Where the last read of one metrics.csv stopped, so a later read can start there."""

    __slots__ = ("inode", "header", "rows", "last_row_start", "end")

    def __init__(self, inode, header, rows, last_row_start, end):
        self.inode, self.header, self.rows, self.last_row_start, self.end = inode, header, rows, last_row_start, end


# metrics.csv path -> where its last read stopped. A run being followed is polled with since=N every few
# seconds; re-reading the whole file each time cost ~0.5 s per poll at 100k rows, and grew with the run.
_METRICS_TAILS: OrderedDict[Path, _MetricsTail] = OrderedDict()
_METRICS_TAILS_LIMIT = 64
_METRICS_TAILS_LOCK = threading.Lock()


def _parse_rows(header_text: str, body: bytes) -> list[dict[str, str]]:
    """Rows of `body` (complete CSV lines) as DictReader yields them for a file with this header."""
    text = header_text + body.decode("utf-8", errors="replace")
    return list(csv.DictReader(io.StringIO(text, newline="")))


def _metrics_rows(path: Path, since: int) -> tuple[list[dict[str, str]], list[str], int]:
    """(rows from `since` on, columns, total rows) of a metrics.csv; only complete lines count.

    A row still being written (no newline yet) is left for the next read. Reads continue from where the
    previous read of this file stopped when they can: same file (inode), same header, not shrunk, and
    `since` at or after its last row (the GUI re-fetches its last row, which may have been half-written).
    Anything else (a first load, a rewrite with new columns, a replaced file) reads the file whole.
    """
    key = path.resolve()
    try:
        stat = path.stat()
        with open(path, "rb") as f:
            header_line = f.readline()
            if not header_line.endswith(b"\n"):
                return [], [], 0  # the header itself is still being written
            header_text = header_line.decode("utf-8", errors="replace")
            header = next(csv.reader([header_text.rstrip("\r\n")]), [])
            with _METRICS_TAILS_LOCK:
                tail = _METRICS_TAILS.get(key)
            resumable = (
                tail is not None
                and tail.inode == stat.st_ino
                and tail.header == header
                and stat.st_size >= tail.end
                and tail.rows >= 1
                and since >= tail.rows - 1
            )
            if resumable:
                start, first_row = (
                    (tail.last_row_start, tail.rows - 1) if since == tail.rows - 1 else (tail.end, tail.rows)
                )
            else:
                start, first_row = len(header_line), 0
            f.seek(start)
            body = f.read()
    except OSError as exc:
        raise FileNotFoundError(f"Cannot read {path}: {exc}") from exc

    complete = body[: body.rfind(b"\n") + 1]
    rows = _parse_rows(header_text, complete)
    total = first_row + len(rows)
    if rows:
        # The byte offset where the last complete row starts, so the next read can re-serve it
        last_line = complete[:-1].rfind(b"\n") + 1
        last_row_start = start + last_line
    else:
        last_row_start = tail.last_row_start if resumable else start
    with _METRICS_TAILS_LOCK:
        _METRICS_TAILS[key] = _MetricsTail(stat.st_ino, header, total, last_row_start, start + len(complete))
        _METRICS_TAILS.move_to_end(key)
        while len(_METRICS_TAILS) > _METRICS_TAILS_LIMIT:
            _METRICS_TAILS.popitem(last=False)
    return rows[max(since - first_row, 0) :], header, total


# ── Run manifest: every artifact a run produced ───────────────────────────────

# Top-level folders of results/ that hold per-run output as <root>/<group>/<experiment_id>/...
# Telemetry sinks add the categories they declare (see result_categories).
RESULT_ROOTS = ("logs", "plots", "checkpoints", "datasets")
MANIFEST_LIMIT = 5000

_KIND_BY_SUFFIX = {
    ".csv": "table",
    ".tsv": "table",
    ".png": "figure",
    ".jpg": "figure",
    ".jpeg": "figure",
    ".svg": "figure",
    ".pdf": "figure",
    ".md": "report",
    ".txt": "report",
    ".html": "report",
    ".yaml": "config",
    ".yml": "config",
    ".json": "metadata",
    ".ckpt": "checkpoint",
    ".pt": "checkpoint",
    ".pth": "checkpoint",
    ".zip": "checkpoint",
    ".npz": "cache",
    ".npy": "cache",
    ".pkl": "cache",
    ".parquet": "cache",
    ".log": "log",
    ".err": "log",
    ".out": "log",
}


def results_dir(*, workspace=None) -> Path:
    """The workspace results folder, the parent of its logs folder."""
    logs_dir = _logs_dir(workspace)
    return logs_dir.parent


def result_categories(*, workspace=None) -> dict[str, tuple[str, ...]]:
    """Results categories installed telemetry sinks declare: category -> file name patterns they write."""
    from src.app.core.provider_catalog import get_catalog
    categories: dict[str, tuple[str, ...]] = {}
    for package in get_catalog(_workspace(workspace)).packages:
        for capability in package.capabilities:
            declared = capability.metadata.get("results") if capability.kind == "telemetry_sink" else None
            if declared:
                patterns = categories.get(declared["category"], ())
                categories[declared["category"]] = tuple(dict.fromkeys((*patterns, *declared["patterns"])))
    return categories


def result_roots(*, workspace=None) -> tuple[str, ...]:
    """Every top-level results folder holding per-run output: the core roots and declared categories."""
    return tuple(dict.fromkeys((*RESULT_ROOTS, *result_categories(workspace=workspace))))


def _artifact_kind(root: str, path: Path, categories: dict[str, tuple[str, ...]]) -> str:
    if root == "logs" and path.name == "metrics.csv":
        return "metrics"
    if path.name.endswith(FIGURE_SPEC_SUFFIX):
        return "figure"  # a Vega-Lite spec with its data, drawn by the desktop
    if any(fnmatch.fnmatch(path.name, pattern) for pattern in categories.get(root, ())):
        return root
    return _KIND_BY_SUFFIX.get(path.suffix.lower(), "other")


def _run_dirs(group: str, experiment_id: str, *, workspace=None) -> dict[str, Path]:
    """The existing results/<root>/<group>/<experiment_id> folders of one run, by root."""
    check_path_segment(group)
    check_result_path(experiment_id)
    base = results_dir(workspace=workspace)
    dirs = {root: base / root / group / experiment_id for root in result_roots(workspace=workspace)}
    return {root: path for root, path in dirs.items() if path.is_dir()}



def _mutable_run_dirs(group: str, experiment_id: str, *, workspace=None) -> dict[str, Path]:
    """Locate run folders without following links outside the results tree."""
    dirs = _run_dirs(group, experiment_id, workspace=workspace)
    base = results_dir(workspace=workspace).resolve()
    for path in dirs.values():
        ancestors = (path, *path.parents)
        linked = any(part.is_symlink() for part in ancestors if part != base and part.is_relative_to(base))
        if linked or not path.resolve().is_relative_to(base):
            raise ValueError(f"Unsafe run folder: {path}")
    if not dirs:
        raise FileNotFoundError(f"Run not found: {group}/{experiment_id}")
    return dirs


def _archive_dirs(dirs: dict[str, Path], destination: str, *, exclude=frozenset(), workspace=None) -> None:
    """Write an archive atomically, preserving paths relative to results/."""
    target = Path(destination).absolute()
    if any(target.resolve().is_relative_to(path.resolve()) for path in dirs.values()):
        raise ValueError("Archive destination cannot be inside the selected results")
    fd, temporary = tempfile.mkstemp(prefix=".theta-archive-", suffix=".zip", dir=target.parent)
    os.close(fd)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for run_dir in dirs.values():
                for path in sorted(run_dir.rglob("*")):
                    if path.relative_to(run_dir).parts[0] in exclude:
                        continue
                    if path.is_symlink():
                        raise ValueError(f"Cannot archive symbolic link: {path}")
                    if path.is_file():
                        archive.write(path, path.relative_to(results_dir(workspace=workspace)))
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def archive_run(group: str, experiment_id: str, destination: str, *, workspace=None) -> None:
    """Write a ZIP of all results folders for a run, without removing the originals."""
    logs_dir = _logs_dir(workspace)
    _archive_dirs(_mutable_run_dirs(group, experiment_id, workspace=workspace), destination,
                  exclude=nested_run_names(logs_dir / group / experiment_id), workspace=workspace)


def _mutable_group_dirs(group: str, *, workspace=None) -> dict[str, Path]:
    check_path_segment(group)
    base = results_dir(workspace=workspace)
    dirs = {root: base / root / group for root in result_roots(workspace=workspace)}
    dirs = {root: path for root, path in dirs.items() if path.is_dir()}
    if not dirs:
        raise FileNotFoundError(f"Group not found: {group}")
    for path in dirs.values():
        if (path.is_symlink() or path.parent.is_symlink()
                or not path.resolve().is_relative_to(base.resolve())):
            raise ValueError(f"Unsafe group folder: {path}")
    return dirs


def archive_group(group: str, destination: str, *, workspace=None) -> None:
    """Archive all of a group's results, including runs not shown in the tree."""
    _archive_dirs(_mutable_group_dirs(group, workspace=workspace), destination, workspace=workspace)


def delete_group(group: str, discard, *, workspace=None) -> None:
    """Remove all of a group's folders across the results roots. ``discard(path)`` removes one of them:
    the desktop moves it to the system Trash."""
    for path in _mutable_group_dirs(group, workspace=workspace).values():
        discard(path)


def delete_run(group: str, experiment_id: str, discard, *, workspace=None) -> None:
    """Remove the run's folders across the results roots, each with ``discard(path)``."""
    logs_dir = _logs_dir(workspace)
    dirs = _mutable_run_dirs(group, experiment_id, workspace=workspace)
    saved = nested_run_names(logs_dir / group / experiment_id)
    for path in dirs.values():
        if not saved:
            discard(path)
            continue
        for child in list(path.iterdir()):
            if child.name not in saved:
                discard(child)

def _readable_run_dirs(group: str, experiment_id: str, *, workspace=None):
    logs_dir = _logs_dir(workspace)
    dirs = _run_dirs(group, experiment_id, workspace=workspace)
    remote = _remote_result_record(logs_dir / group / experiment_id, workspace=workspace)
    members = (remote.get('members') or [remote]) if remote else []
    for member in members:
        execution = member.get('execution_id', '')
        check_path_segment(execution)
        directory = results_dir(workspace=workspace) / 'sites' / execution
        if directory.is_dir():
            dirs['sites' if len(members) == 1 else 'sites/' + execution] = directory
    return dirs


def run_manifest(group: str, experiment_id: str, completed_only: bool = False, *, workspace=None) -> dict[str, Any]:
    """Every file a run produced across results/{logs,plots,checkpoints,datasets} and telemetry-sink categories.

    Each artifact has a `path` relative to results/ (read it with read_run_file), a `kind` (metrics, table,
    figure, report, config, metadata, checkpoint, cache, log, other, or a telemetry sink's declared results
    category for the files it writes), and the `agent` and
    `version` folders it sits under, when it has them. `agents` maps each agent with logged metrics to its
    version folders, oldest first. Raises FileNotFoundError if the run has no folders.
    """
    logs_dir = _logs_dir(workspace)
    dirs = _readable_run_dirs(group, experiment_id, workspace=workspace)
    if not dirs:
        raise FileNotFoundError(f"Run not found: {group}/{experiment_id}")
    base = results_dir(workspace=workspace)
    run_logs = logs_dir / group / experiment_id
    replicates = _result_replicates(run_logs, workspace=workspace)
    published, complete_methods, terminal_trials, in_progress = (
        _result_snapshot(run_logs, replicates, workspace=workspace) if completed_only else ({}, set(), set(), False)
    )
    from src.app.sites.result_state import results_available, results_complete
    remote = _remote_result_record(run_logs, workspace=workspace)
    remote_available = remote is not None and results_available(remote)
    if completed_only and not published and not remote_available:
        raise FileNotFoundError(f"No completed results for {group}/{experiment_id}")
    whole_run_finished = completed_only and not in_progress

    def visible(root, parts):
        if not completed_only or remote_available:
            return True
        version = result_version(parts[1:])
        if version is not None:
            return version in published.get(parts[0], [])
        if "sweeps" in parts and any(p.startswith("trial_") for p in parts):
            return any(tuple(parts[:len(folder)]) == folder for folder in terminal_trials)
        if len(parts) == 1:
            return parts[0] == "config.yaml" or whole_run_finished
        if root == "checkpoints" and parts[-1] == "tuning_summary.json" and (
            len(parts) == 2 or (len(parts) == 4 and parts[1] == "sweeps")
        ):
            # A finished study remains available even if another study of this method
            # is active (including an older attempt left with a running snapshot).
            summary = _read_json(dirs[root].joinpath(*parts))
            trials = summary.get("trials")
            return bool(summary.get("study") and summary.get("stop_reason") != "running"
                        and isinstance(trials, list) and trials
                        and all(t.get("state") in ("complete", "pruned", "fail") for t in trials))
        return parts[0] in complete_methods

    def visit_folder(root, parts):
        if len(parts) == 2 and TRIAL_NAME.fullmatch(parts[1]):
            # A seed can be published before the trial's aggregate metrics exist.
            return (not completed_only or remote_available or
                    any(name == parts[1] or name.startswith(parts[1] + "/") for name in published.get(parts[0], [])))
        return result_version(parts[1:]) is None or visible(root, parts)

    saved = nested_run_names(run_logs)
    categories = result_categories(workspace=workspace)
    artifacts: list[dict[str, Any]] = []
    truncated = False
    # The version index covers every file; only the artifact list is capped, so a
    # large sweep still lists all of its methods, trials and seeds.
    agents: dict[str, set[str]] = {}
    for root, run_dir in dirs.items():
        # Prune active version directories before walking their files (notably telemetry-sink event files).
        for directory, children, files in os.walk(run_dir):
            relative = Path(directory).relative_to(run_dir).parts
            children[:] = sorted(name for name in children if (relative or name not in saved)
                                 and (len(relative) > 2 or visit_folder(root, (*relative, name))))
            for filename in sorted(files):
                path = Path(directory) / filename
                parts = path.relative_to(run_dir).parts
                if not visible(root, parts):
                    continue
                agent = parts[0] if len(parts) > 1 else None
                version = result_version(parts[1:-1])
                kind = _artifact_kind(root, path, categories)
                if agent and version and (kind == "metrics" or
                        root in ("logs", "checkpoints") and is_seed_version(version)):
                    agents.setdefault(agent, set()).add(version)
                if len(artifacts) >= MANIFEST_LIMIT:
                    truncated = True
                    continue
                stat = path.stat()
                artifacts.append(
                    {
                        "path": path.relative_to(base).as_posix(),
                        "root": root,
                        "kind": kind,
                        "agent": agent,
                        "version": version,
                        "size": stat.st_size,
                        "modified": stat.st_mtime,
                        "created": stat_activity(stat)[0],
                    }
                )
    return {
        "group": group,
        "experiment_id": experiment_id,
        "agents": {name: sorted(versions, key=result_version_order) for name, versions in sorted(agents.items())},
        "version_details": {agent: {version: details for (name, version), details in replicates.items()
                                    if name == agent and version in versions}
                            for agent, versions in agents.items()},
        "artifacts": artifacts,
        "truncated": truncated,
        "incomplete_results": remote_available and not results_complete(remote),
    }


def _mutable_run_file(group: str, experiment_id: str, path: str, *, workspace=None) -> Path:
    check_result_path(path)
    dirs = _mutable_run_dirs(group, experiment_id, workspace=workspace)
    base = results_dir(workspace=workspace).resolve()
    source = base / path
    run_dir = next((directory.resolve() for directory in dirs.values()
                    if source.is_relative_to(directory.resolve())), None)
    if run_dir is None:
        raise PermissionError("Path is outside this run's results")
    if any(part.is_symlink() for part in (source, *source.parents) if part.is_relative_to(base)):
        raise ValueError("Cannot modify files through symbolic links")
    if not source.is_file():
        raise FileNotFoundError(f"File not found: {path}")
    if source.relative_to(run_dir).parts[0] in nested_run_names(_logs_dir(workspace) / group / experiment_id):
        raise PermissionError("File belongs to a nested saved run")
    return source


def rename_run_file(group: str, experiment_id: str, path: str, new_name: str, *, workspace=None) -> str:
    """Rename an artifact within its current folder, returning its new results-relative path."""
    check_path_segment(new_name)
    source = _mutable_run_file(group, experiment_id, path, workspace=workspace)
    target = source.with_name(new_name)
    if target == source:
        return path
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"A file or folder named {new_name!r} already exists")
    source.rename(target)
    return (PurePosixPath(path).parent / new_name).as_posix()


def delete_run_file(group: str, experiment_id: str, path: str, discard, *, workspace=None) -> None:
    """Remove a single local artifact belonging to this run with ``discard(path)``."""
    discard(_mutable_run_file(group, experiment_id, path, workspace=workspace))


def read_run_file(group: str, experiment_id: str, path: str, *, workspace=None) -> bytes:
    """One artifact of a run, by the `path` its manifest lists (relative to results/).

    Only files inside this run's own results/<root>/<group>/<experiment_id> folders are read: anything
    else raises PermissionError. A missing file raises FileNotFoundError.
    """
    return readable_run_file(group, experiment_id, path, workspace=workspace).read_bytes()


def readable_run_file(group: str, experiment_id: str, path: str, *, workspace=None) -> Path:
    dirs = _readable_run_dirs(group, experiment_id, workspace=workspace)
    target = (results_dir(workspace=workspace).resolve() / path).resolve()
    if not any(target.is_relative_to(d.resolve()) for d in dirs.values()):
        raise PermissionError("Path is outside this run's results")
    if not target.is_file():
        raise FileNotFoundError(f"File not found: {path}")
    return target


def list_plots(group: str, experiment_id: str, *, workspace=None) -> list[str]:
    plots_dir = _workspace(workspace).results / "plots"
    plot_dir = plots_dir / group / experiment_id
    return sorted(f.name for f in plot_dir.glob("*") if f.is_file()) if plot_dir.exists() else []
