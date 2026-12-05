"""Run a resolved configuration through the shared variance executor, then score it."""
from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

import hydra
from hydra.core.hydra_config import HydraConfig
from omegaconf import OmegaConf, open_dict

from src.app.pipeline.variability import make_plan, run_execution
from src.app.pipeline.result_paths import owns_run_folder, trial_result_version
from src.app.services.cancellation import TrainingCancelled
from src.app.workspace import WorkspacePaths


def execute_resolved(cfg, run, on_start, on_wait):
    """The same resource admission/cancellation path as ordinary training."""
    from src.app.pipeline.datasets import run_experiment
    root = WorkspacePaths.for_process().root
    directory = root / run["logs"] / run["agent"] / run["version"]
    directory.mkdir(parents=True, exist_ok=True)
    full = OmegaConf.create(OmegaConf.to_container(cfg, resolve=True))
    with open_dict(full):
        full.objective = None
        full.theta_tuning = None
        full.theta_execution = None
        full.theta_objective_runner = None
        full.variability = None
        full.hydra = OmegaConf.create(OmegaConf.to_container(HydraConfig.get(), resolve=False))
        full.hydra.mode = "RUN"
        full.hydra.sweep.dir = str(directory.resolve())
        full.hydra.sweep.subdir = "."
        full.hydra.job.chdir = False
    config_path, result_path = directory / "sample.yaml", directory / "sample_result.json"
    OmegaConf.save(full, config_path)
    targets = [f"replicate:{run['run_id']}", f"method:{run['method']}"]
    targets.extend(json.loads(os.environ.get("THETA_CANCEL_TARGETS", "[]")))
    runtime = cfg.get("theta_tuning") or {}
    if runtime.get("log_version"):
        targets.append(f"trial:{runtime['log_version']}")
    task_config = OmegaConf.to_container(cfg, resolve=True)
    from src.app.core.provider_loader import resolve_resource
    from src.app.pipeline.engine import DEFAULT_ENGINE_SCRIPT
    script = DEFAULT_ENGINE_SCRIPT
    run_experiment(["src.app.pipeline.task_worker", str(resolve_resource(script)),
                    str(config_path.resolve()), str(result_path.resolve())],
                   script_entrypoint="-m", python_executable=sys.executable,
                   task_config=task_config, output_log=str(root / run["output_log"]),
                   cancel_targets=targets, on_start=on_start, on_wait=on_wait, resource_ticket=run.get("resource_ticket"))
    result = json.loads(result_path.read_text(encoding="utf-8"))
    if "error" in result:
        raise RuntimeError(result["error"])


def run_objective(cfg, *, execute=None):
    """Run an objective: execution is shared; the scoring component only sees results."""
    from src.app.objectives.api import validate_objective
    from src.app.objectives.evaluation import score_execution
    from src.app.pipeline.trial_artifacts import trial_log_version, trial_checkpoint_dir_from_config
    if cfg.get("objective") is not None:
        validate_objective(cfg)
    name = str(OmegaConf.select(cfg, "agent.name") or OmegaConf.select(cfg, "model.name") or "run").replace("/", "_")
    planning_cfg = OmegaConf.create(OmegaConf.to_container(cfg, resolve=True))
    if planning_cfg.get("variability") is None:
        with open_dict(planning_cfg):
            planning_cfg.variability = {"training_seeds": [int(cfg.seed)],
                                        "evaluation_seed": cfg.get("variability_evaluation_seed")}
    plan = make_plan(planning_cfg, {"methods": {name: {}}, "is_interactive": True})
    version = trial_log_version(cfg) or "version_execution_" + uuid.uuid4().hex[:12]
    runtime = cfg.get("theta_tuning") or {}
    identity = str(cfg.experiment_id)
    # A saved run keeps a tuning trial's score in its trial folder. An untuned
    # objective scores the method itself, with its seeds directly below it.
    if not owns_run_folder(identity):
        result_version = version
    elif runtime.get("trial_number") is not None:
        result_version = trial_result_version(int(runtime["trial_number"]))
    else:
        result_version = None
    parent = {"kind": "trial" if runtime.get("study_name") else "method", "method": name,
              "study": runtime.get("study_name"), "trial_number": runtime.get("trial_number"),
              "log_version": version, "result_version": result_version}
    paths = WorkspacePaths.for_process()
    logs = paths.results / "logs" / str(cfg.group) / str(cfg.experiment_id) / name
    output = logs / result_version if result_version else logs
    output.mkdir(parents=True, exist_ok=True)
    checkpoint_root = paths.results / "checkpoints" / str(cfg.group) / str(cfg.experiment_id) / name
    artifact_root = (trial_checkpoint_dir_from_config(checkpoint_root, cfg) or
                     (checkpoint_root / result_version if result_version else checkpoint_root))
    artifact_root.mkdir(parents=True, exist_ok=True)

    def dispatch(child, run, on_start, on_wait):
        if execute is None:
            execute_resolved(child, run, on_start, on_wait)
        else:
            # Test injection follows the same lifecycle without starting an OS process.
            with open_dict(child):
                child.objective = None
                child.theta_tuning = None
            directory = paths.root / run["logs"] / run["agent"] / run["version"]
            directory.mkdir(parents=True, exist_ok=True)
            on_start(os.getpid())
            execute(child, directory)

    from src.app.pipeline.objective import objective_metric
    default_metric = "eval/reward" if cfg.get("paradigm") == "online_rl" else "val/loss"
    metric = objective_metric(cfg, default_metric)
    scoring_cfg = cfg
    if cfg.get("objective") is None:
        # Repeated training is independent of custom objectives. The existing
        # reported-metric mode takes the mean final scalar across its seeds.
        scoring_cfg = OmegaConf.create(OmegaConf.to_container(cfg, resolve=True))
        with open_dict(scoring_cfg):
            scoring_cfg.objective = {"component": "final_metric", "params": {"metric": metric}}
            # The scorer is an internal adapter for metric mode. Compatibility
            # and pruning are checked against the original launch configuration.
            scoring_cfg.tuning = None
            scoring_cfg.theta_tuning = None
    from src.app.pipeline.trial_pruning import progress_pruning
    pruning = progress_pruning(cfg, scoring_cfg, version, output, paths=paths)
    try:
        path = run_execution(cfg, {"methods": {name: {}}, "workspace": paths}, plan,
                             dispatch=dispatch, parent=parent, raise_on_failure=False,
                             on_manifest=pruning.attach if pruning else None)
    finally:
        if pruning:
            pruning.stop()
    if pruning and pruning.error:
        raise pruning.error
    execution = json.loads(path.read_text(encoding="utf-8"))
    failed = [run for run in execution["runs"] if run["status"] not in ("completed", "cancelled")]
    if failed:
        raise RuntimeError(f"Cannot score trial: {len(failed)} training replicate(s) failed; see {path}")
    if (pruning and pruning.pruned) or any(run["status"] == "cancelled" for run in execution["runs"]):
        raise TrainingCancelled()
    result, result_path = score_execution(scoring_cfg, path, output, artifact_root, paths=paths)
    from src.app import telemetry
    run = telemetry.init(str(cfg.group), str(cfg.experiment_id), name, version_dir=output,
                         config=OmegaConf.to_container(cfg, resolve=True))
    run.log({metric: result.value}, step=0)
    run.artifact(result_path, kind="objective")
    run.finish()
    print(f"Score {metric}: {result.value:g} ({len(execution['runs'])} training runs)", flush=True)
    return result.value


@hydra.main(version_base=None, config_path=str(WorkspacePaths.for_process().primary_config), config_name="config")
def main(cfg):
    try:
        return run_objective(cfg)
    except TrainingCancelled:
        return {"theta_trial_status": "pruned"}


def launch():
    """Expose component configs when Hydra composes and launches sweep trials."""
    paths = WorkspacePaths.for_process()
    search = paths.config_searchpath()
    if not any(arg.lstrip('+').startswith('hydra.searchpath=') for arg in sys.argv[1:]):
        # Keep overrides together: argparse cannot resume positional arguments
        # after a flag such as --multirun splits them.
        index = next((i for i, arg in enumerate(sys.argv[1:], 1)
                      if not arg.startswith('-') and '=' in arg), len(sys.argv))
        sys.argv.insert(index, 'hydra.searchpath=[' + ','.join(search) + ']')
    from src.app.config_resolution import configuration_context
    with configuration_context(paths):
        return main()


if __name__ == "__main__":
    launch()
