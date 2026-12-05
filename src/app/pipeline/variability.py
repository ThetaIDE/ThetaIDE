"""Planning and records for opt-in repeated training executions.

Repetition is independent of the runner's evaluation capabilities. A planned
replicate has one attempt; retries and resume are not yet implemented.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from omegaconf import OmegaConf, open_dict

from src.app.pipeline.engine import resolve_engine, runner_supports_episode_outcomes
from src.app.pipeline.exceptions import ConfigurationError
from src.app.pipeline.config import method_result_dir, normalize_agent_name
from src.app.pipeline.result_paths import (
    EXPERIMENT_STAMP_FORMAT, is_seed_version, owns_run_folder, saved_run_id, seed_result_version,
)
from src.app.workspace import WorkspacePaths


def _executions(paths, group, experiment_id):
    return (paths or WorkspacePaths.for_process()).results / "executions" / str(group) / str(experiment_id)


VARIABILITY_KEYS = frozenset({"training_runs", "training_seeds", "evaluation_seed", "parallel_runs"})


def make_plan(cfg, context):
    variability = cfg.get("variability")
    if variability is None:
        return None
    if not hasattr(variability, "get"):
        raise ConfigurationError("variability must be a mapping")
    unknown = sorted(set(variability) - VARIABILITY_KEYS)
    if unknown:
        raise ConfigurationError(f"Unknown variability settings {unknown}; expected {sorted(VARIABILITY_KEYS)}. "
                                 "Seeds are drawn per launch; list training_seeds only to reproduce a run.")
    count = variability.get("training_runs")
    if count is not None and (isinstance(count, bool) or not isinstance(count, int) or count < 1):
        raise ConfigurationError("variability.training_runs must be a positive integer")
    seeds = variability.get("training_seeds")
    if seeds is None:
        # Launches draw open seeds (src/app/pipeline/seeds.py) before planning.
        raise ConfigurationError("variability.training_seeds is unset; the launch draws them from training_runs")
    if not isinstance(seeds, (list, tuple)) and not OmegaConf.is_list(seeds):
        raise ConfigurationError("variability.training_seeds must be a nonempty list of unique integer seeds")
    seeds = list(seeds)
    if not seeds or any(isinstance(s, bool) or not isinstance(s, int) or not 0 <= s <= 2**32 - 1 for s in seeds) or len(set(seeds)) != len(seeds):
        raise ConfigurationError("variability.training_seeds must contain unique integers between 0 and 4294967295")
    if count is not None and count != len(seeds):
        raise ConfigurationError(f"variability.training_runs is {count} but training_seeds lists {len(seeds)} seeds")
    parallel = variability.get("parallel_runs", 1)
    if isinstance(parallel, bool) or not isinstance(parallel, int) or parallel < 1:
        raise ConfigurationError("variability.parallel_runs must be a positive integer")
    evaluation_seed = variability.get("evaluation_seed")
    if evaluation_seed is not None and (isinstance(evaluation_seed, bool) or not isinstance(evaluation_seed, int) or not 0 <= evaluation_seed <= 2**32 - 1):
        raise ConfigurationError("variability.evaluation_seed must be an integer between 0 and 4294967295")
    episodes = cfg.get("eval_episodes", 0)
    if not context.get("is_interactive", True):
        raise ConfigurationError("variability is not yet supported for scheduler-site launches")
    if cfg.get("recover"):
        raise ConfigurationError("variability cannot yet be combined with recovery")
    capabilities = method_capabilities(cfg, context["methods"])
    for name, capability in capabilities.items():
        if evaluation_seed is not None and not capability["evaluation_seed_control"]:
            raise ConfigurationError(f"Method {name!r} does not support the requested variability.evaluation_seed; omit it to use the runner's existing evaluation protocol")
    from src.app.pipeline.seeds import DRAWN_KEY
    return {"training_seeds": seeds, "evaluation_seed": evaluation_seed, "parallel_runs": parallel,
            "eval_episodes": episodes, "capabilities": capabilities,
            "drawn_seeds": list(cfg.get(DRAWN_KEY) or [])}


def method_capabilities(cfg, methods):
    """Each method's runner and whether it records evaluation episodes under a controlled seed."""
    from src.app.telemetry.selection import selection_from_config
    episodes = cfg.get("eval_episodes", 0)
    selection = selection_from_config(cfg)
    if (cfg.get("paradigm") == "online_rl" and isinstance(episodes, int) and episodes > 0
            and selection.keeps_section("eval") and not selection.keeps("eval/reward")):
        raise ConfigurationError("variability evaluation requires telemetry.metrics to include eval/reward")
    capabilities = {}
    for name, method in methods.items():
        script = resolve_engine(method, cfg)[0]
        runner_supports_eval = runner_supports_episode_outcomes({**dict(cfg.items()), **method})
        episode_events = (runner_supports_eval and cfg.get("paradigm") == "online_rl"
                          and isinstance(episodes, int) and not isinstance(episodes, bool) and episodes > 0
                          and selection.keeps("eval/reward"))
        capabilities[name] = {"runner": script, "episode_events": episode_events,
                              "evaluation_seed_control": episode_events,
                              "training_seed": "passed to runner; component support varies"}
    return capabilities


def run_execution(cfg, context, plan, *, dispatch=None, parent=None, raise_on_failure=True, on_manifest=None):
    """Execute a seed panel through one lifecycle for experiments and resolved trials.

    A resolved-task dispatcher receives (config, run, on_start, on_wait). It
    launches the worker; this executor owns identity, status and cancellation.
    ``on_manifest(path)`` runs once the manifest exists, before any seed starts.
    """
    from src.app.pipeline.local_runner import _run_methods_sequential, _setup_output_dirs, run_plotting_phase

    # Run records hold workspace-relative paths, so a workspace can move.
    paths = context.get("workspace") or WorkspacePaths.for_process()
    context = {**context, "workspace": paths}
    execution_id = uuid.uuid4().hex
    identity = str(cfg.experiment_id)
    # IDE and cluster launches already own a unique folder. Keep seed output
    # there so cluster publication includes every replicate.
    result_experiment_id = identity
    if not (parent or owns_run_folder(identity)):
        stamp = datetime.now().strftime(cfg.get("experiment_stamp_format", EXPERIMENT_STAMP_FORMAT))
        result_experiment_id = saved_run_id(identity, f"{stamp}_{execution_id[:8]}")
    relative_root = Path(paths.results_relative) / "executions" / str(cfg.group) / str(cfg.experiment_id) / execution_id
    root = paths.root / relative_root
    root.mkdir(parents=True, exist_ok=False)
    runs = []
    relative_logs = Path(paths.results_relative) / "logs" / str(cfg.group) / result_experiment_id
    logs_root = paths.root / relative_logs
    for method in context["methods"]:
        for version_index, seed in enumerate(plan["training_seeds"]):
            run_id = uuid.uuid4().hex
            if owns_run_folder(result_experiment_id):
                version = seed_result_version(seed, (parent or {}).get("trial_number"))
            elif parent:
                version = f"{parent['log_version']}_sample_{execution_id[:10]}_seed_{version_index}"
            else:
                version = f"version_{version_index}"
            agent = method_result_dir(method, context["methods"][method])
            runs.append({"run_id": run_id, "method": method, "training_seed": seed,
                         "status": "queued", "experiment_id": result_experiment_id,
                         "version": version, "agent": agent,
                         "output_log": str(relative_logs / agent / version / "worker.log"
                                           if is_seed_version(version) else relative_root / "runs" / f"{run_id}.log"),
                         "logs": str(relative_logs),
                         "event_path": str(relative_logs / agent / version / "evaluation_events.jsonl"),
                         "checkpoints": str(Path(paths.results_relative) / "checkpoints" / str(cfg.group) / result_experiment_id / agent / version)})
    if OmegaConf.is_config(cfg):
        from src.app.pipeline.compose import effective_config
        config = effective_config(cfg)
    else:
        config = dict(cfg)
    from src.app.core.requirements import warnings_record
    # A run records the compatibility warnings it ran with, so results show off-label use.
    manifest = {"schema_version": 1, "execution_id": execution_id, "group": str(cfg.group),
                "experiment_id": str(cfg.experiment_id), "result_experiment_id": result_experiment_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "owner_pid": int(os.environ.get("THETA_PIPELINE_PID", os.getpid())),
                "parent": parent, "config": config, "plan": plan, "runs": runs,
                "compatibility_warnings": warnings_record(cfg, paths=paths)}
    path = root / "manifest.json"
    lock = threading.Lock()

    def save():
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(manifest, indent=2, default=str) + "\n")
        temporary.replace(path)

    from src.app.pipeline.experiment_snapshot import save_experiment_snapshot, save_run_config
    run_cfg_base = OmegaConf.create(config)
    run_cfg_base.experiment_id = result_experiment_id
    # Prepare the unique result experiment once. Workers then prepare only their
    # own agent/version subtree, so parallel setup cannot erase sibling output.
    if dispatch is None:
        _setup_output_dirs(run_cfg_base, paths=paths)
        save_experiment_snapshot(run_cfg_base, context)
        save_run_config(run_cfg_base, paths=paths)

    resource_pool = None
    tickets = {}
    if os.environ.get('THETA_RESOURCE_POOL'):
        from src.app.services.resource_budget import ResourcePool
        resource_pool = ResourcePool(os.environ['THETA_RESOURCE_POOL'], os.environ.get('THETAIDE_SETTINGS_FILE'))

    def execute(run):
        from src.app.services.cancellation import requested, TrainingCancelled
        targets = [f"replicate:{run['run_id']}", f"method:{normalize_agent_name(run['method'])}"]
        if parent and parent.get("kind") == "trial":
            targets.append(f"trial:{parent['log_version']}")
        with lock:
            if requested(targets):
                run["status"] = "cancelled"
                save()
                return
            run["status"] = "pending"
            save()

        def worker_started(pid):
            with lock:
                run.update(status="running", worker_pid=pid,
                           execution_started=datetime.now(timezone.utc).isoformat())
                run.pop("waiting_reason", None)
                save()
            print(f"[Training] {run['method']} · seed {run['training_seed']} started (PID {pid}).", flush=True)

        def worker_waiting(reason=""):
            with lock:
                run.update(status="pending", worker_pid=None, execution_started=None)
                run["waiting_reason"] = reason
                save()

        overrides = [arg for arg in context.get("sanitized_extra_args", [])
                     if arg.split("=", 1)[0].lstrip("+") not in {
                         "experiment_id", "seed", "agent.seed", "variability_run_id",
                         "variability_method", "variability_version", "variability_evaluation_seed",
                     }]
        overrides.extend([f"++experiment_id={run['experiment_id']}", f"++seed={run['training_seed']}",
                          f"++variability_run_id={run['run_id']}", f"++variability_method={run['method']}",
                          f"++variability_version={run['version']}"])
        if context["methods"][run["method"]].get("agent"):
            overrides.append(f"++agent.seed={run['training_seed']}")
        from src.app.pipeline.seeds import bind_seed, seed_bindings
        bound = seed_bindings(cfg, run["training_seed"])  # a workflow's paired connections
        overrides.extend(f"++{key}={json.dumps(value)}" for key, value in bound.items())
        if plan["evaluation_seed"] is not None:
            overrides.append(f"++variability_evaluation_seed={plan['evaluation_seed']}")
        try:
            started = time.monotonic()
            if dispatch is not None:
                child = OmegaConf.create(config)
                with open_dict(child):
                    child.experiment_id = result_experiment_id
                    child.seed = run["training_seed"]
                    if child.get("agent") is not None:
                        child.agent.seed = run["training_seed"]
                    child.variability_run_id = run["run_id"]
                    child.variability_method = run["agent"]
                    child.variability_version = run["version"]
                    child.variability_evaluation_seed = plan["evaluation_seed"]
                    child.theta_variability_sample = True
                    for key, value in bound.items():
                        OmegaConf.update(child, key, value, force_add=True)
                dispatch(child, dict(run, resource_ticket=tickets.get(run['run_id'])), worker_started, worker_waiting)
            else:
                _run_methods_sequential(bind_seed(cfg, run["training_seed"]),
                                        {**context, "methods": {run["method"]: context["methods"][run["method"]]},
                                         "sanitized_extra_args": overrides,
                                         "output_log": str(paths.root / run["output_log"]),
                                         "propagate_cancellation": True,
                                         "on_worker_start": worker_started,
                                         "on_worker_wait": worker_waiting,
                                         "resource_ticket": tickets.get(run["run_id"])})
        except TrainingCancelled:
            with lock:
                run.update(status="cancelled", elapsed_seconds=time.monotonic() - started)
                save()
        except (Exception, SystemExit) as exc:
            output_path = paths.root / run["output_log"]
            output_tail = ""
            if output_path.is_file():
                try:
                    output_tail = output_path.read_text(encoding="utf-8", errors="replace")[-12000:]
                except OSError:
                    pass
            error = str(exc)
            if output_tail:
                error = f"{error}\n\nReplicate output (tail):\n{output_tail}"
            with lock:
                run.update(status="failed", error=error, elapsed_seconds=time.monotonic() - started)
                save()
        else:
            with lock:
                run["status"] = "cancelled" if requested(targets) else "completed"
                run["elapsed_seconds"] = time.monotonic() - started
                save()
        print(f"[Training] {run['method']} · seed {run['training_seed']}: {run['status']}.", flush=True)

    save()
    if parent:
        # A portable link lets existing trial consumers discover the same seed
        # manifest that ordinary repeated experiments expose.
        # An untuned objective in a saved run has no version folder: its score sits on the method.
        result_version = parent.get("result_version", parent["log_version"])
        link = logs_root / parent["method"] / (result_version or "") / "execution.json"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.write_text(json.dumps({"manifest": os.path.relpath(path, link.parent)}) + "\n", encoding="utf-8")
    print(f"Execution manifest: {path}")
    if on_manifest is not None:
        on_manifest(path)
    workers = plan['parallel_runs']
    if os.environ.get('THETA_IN_ALLOCATION') == '1':
        # Only the scheduler can grant a larger in-allocation worker budget.
        workers = min(workers, max(1, int(os.environ.get('THETA_ALLOCATION_SEED_WORKERS', '1'))))
    if os.environ.get('THETA_RESOURCE_POOL'):
        from src.app.services.resource_budget import orchestration_workers
        workers = min(workers, orchestration_workers(len(runs)))
        tickets = dict(zip((run['run_id'] for run in runs), resource_pool.enqueue(
            min(workers, len(runs)), parent=os.environ.get('THETA_RESOURCE_QUEUE_PARENT'))))
    def execute_queued(run):
        # Only ready seeds reserve FIFO positions; undispatched seeds must not
        # block other experiments while waiting for this executor's slots.
        if resource_pool and run['run_id'] not in tickets:
            tickets[run['run_id']] = resource_pool.enqueue()[0]
        try:
            return execute(run)
        finally:
            if resource_pool:
                resource_pool.dequeue(tickets[run['run_id']])

    try:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="theta-replicate") as pool:
            futures = [pool.submit(execute_queued, run) for run in runs]
            for future in as_completed(futures):
                future.result()
    finally:
        if resource_pool:
            for ticket in tickets.values():
                resource_pool.dequeue(ticket)
    # Plotting is still a pipeline phase. Run it once against the shared result
    # experiment after all per-version metrics are available.
    if dispatch is None:
        run_plotting_phase(run_cfg_base, context)
    if raise_on_failure and any(run["status"] != "completed" for run in runs):
        raise RuntimeError(f"One or more replicates failed; see {path}")
    return path


def mark_cancelled(group, experiment_id, owner_pid, *, paths=None):
    """Mark a terminated GUI launch's unfinished replicates, preserving completed work."""
    from src.app.services.catalog import check_path_segment, check_result_path

    try:
        check_path_segment(str(group))
        check_result_path(str(experiment_id))  # nested ids such as "MountainCar/sweep"
    except ValueError:
        return
    for path in _executions(paths, group, experiment_id).glob("*/manifest.json"):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            if manifest.get("owner_pid") != owner_pid:
                continue
            for run in manifest.get("runs", []):
                if run.get("status") in ("queued", "pending", "running"):
                    run["status"] = "cancelled"
            temporary = path.with_suffix(".cancel.tmp")
            temporary.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            temporary.replace(path)
        except (OSError, ValueError):
            continue


def finish_trial_runs(group, experiment_id, log_version, status, *, owner_pid=None, method=None, paths=None):
    """Close unfinished seed records after their owning processes have stopped."""
    if not group or not experiment_id or not (log_version or (owner_pid and method)):
        return
    for path in _executions(paths, group, experiment_id).glob("*/manifest.json"):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            parent = manifest.get("parent") or {}
            if log_version and parent.get("log_version") != log_version:
                continue
            if owner_pid and manifest.get("owner_pid") != owner_pid:
                continue
            if method and parent.get("method") != method:
                continue
            for run in manifest["runs"]:
                if run.get("status") in ("queued", "pending", "running"):
                    run["status"] = status
            temporary = path.with_suffix(".stopped.tmp")
            temporary.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            temporary.replace(path)
        except (OSError, ValueError, KeyError):
            continue
