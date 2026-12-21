"""Dataset resolution and experiment execution utilities.

Provides functions for finding datasets, running experiments, and triggering plots.
"""

import functools
import logging
import os
import shutil
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

from src.app.pipeline.runtime import get_python_executable
from src.app.workspace import WorkspacePaths

logger = logging.getLogger(__name__)


def fast_purge_dir(path: Path):
    """Instantly remove a directory on network storage (NFS) via atomic rename + background purge."""
    if not path.exists():
        return
    trash_path = path.parent / f".trash_{path.name}_{uuid.uuid4().hex[:8]}"
    try:
        path.rename(trash_path)
        threading.Thread(target=shutil.rmtree, args=(trash_path, True), daemon=True).start()
    except OSError as e:
        logger.debug("Fast purge rename failed for %s (%s), falling back to synchronous rmtree", path, e)
        shutil.rmtree(path, ignore_errors=True)
    except Exception as e:
        logger.debug("Unexpected error in fast_purge_dir for %s (%s), falling back to rmtree", path, e)
        shutil.rmtree(path, ignore_errors=True)


def resolve_dataset_for_method(method_name: str, method_cfg: dict, cfg: Any, *, paths=None) -> Path:
    """The experiment's dataset: its ``dataset_path``, the one place a dataset is configured and the key a
    workflow connection binds. ``package://`` names a component resource; a relative path is anchored to
    the workspace."""
    from src.app.workspace import WorkspacePaths
    paths = paths or WorkspacePaths.for_process()
    explicit_ds = cfg.get("dataset_path") if hasattr(cfg, "get") else None
    if explicit_ds and str(explicit_ds).startswith("package://"):
        from src.app.core.provider_loader import resolve_resource
        return resolve_resource(str(explicit_ds), paths=paths)
    if explicit_ds:
        path = Path(explicit_ds).expanduser()
        if not path.is_absolute():
            path = paths.root / path
        path = path.resolve()
        if path.exists():
            return path
        hint = ''
        supplied = Path(explicit_ds).expanduser()
        if not supplied.is_absolute() and (Path('/') / supplied).exists():
            hint = " This looks like an absolute path missing its leading '/'."
        raise FileNotFoundError(f"Dataset file or directory does not exist: {path}. Check dataset_path.{hint}")

    raise FileNotFoundError(f"Method '{method_name}' has no dataset: set the experiment's dataset_path, "
                            "or connect one in a workflow.")


def run_experiment(
    overrides, site_cfg=None, script_entrypoint: str | None = None, python_executable: str | None = None,
    output_log: str | Path | None = None, cancel_targets=(), on_start=None, on_wait=None,
    task_config=None, coordinator=False, resource_ticket=None, paths=None,
):
    """Run target training script as a subprocess with the given Hydra overrides."""
    from src.app.pipeline.runtime import get_subprocess_env

    paths = paths or WorkspacePaths.for_process()
    env = get_subprocess_env(site_cfg, paths=paths)
    import json
    env["THETA_CANCEL_TARGETS"] = json.dumps(cancel_targets)
    from src.app.services.cancellation import TrainingCancelled, requested
    if requested(cancel_targets, env.get("THETA_CANCEL_DIR")):
        raise TrainingCancelled()

    venv_python = python_executable or get_python_executable(site_cfg, paths=paths)
    target_script = script_entrypoint or "src/app/train.py"
    cmd = ([venv_python, "-u", "-m"] + list(overrides) if target_script == "-m" else
           [venv_python, "-u", "-m", "src.app.pipeline.provider_worker", str(target_script)] + list(overrides))
    print(f"Running: {' '.join(cmd)}")
    if env.get('THETA_RESOURCE_POOL') and not coordinator and not any(arg in ('-m', '--multirun') for arg in overrides):
        import json

        from omegaconf import OmegaConf

        from src.app.services.resource_budget import ResourcePool, uses_accelerator, workload_estimate
        pool = ResourcePool(env['THETA_RESOURCE_POOL'], env.get('THETAIDE_SETTINGS_FILE'))
        inherited = json.loads(env.get('THETA_RESOURCE_SPEC', '{}'))
        nested = [arg.lstrip('+') for arg in overrides if '=' in arg and
                  arg.lstrip('+').startswith(('model.', 'agent.'))]
        if task_config is None:
            task_config = OmegaConf.to_container(OmegaConf.from_dotlist(nested), resolve=False)
            task_config['entrypoint'] = str(target_script)
            for name in ('agent', 'model'):
                group = next((arg.split('=', 1)[1] for arg in overrides if arg.lstrip('+').startswith(name + '=')), None)
                if group:
                    task_config.setdefault(name, {})['name'] = group
        resource_paths = WorkspacePaths(Path(env["THETA_WORKSPACE"])) if env.get("THETA_WORKSPACE") else WorkspacePaths.for_process()
        spec = workload_estimate(task_config, paths=resource_paths)
        # Keep dataset/architecture hints discovered by the experiment preflight.
        spec['memory'] = max(spec['memory'], inherited.get('memory', 0))
        spec['minimum_memory'] = max(spec['minimum_memory'], inherited.get('minimum_memory', 0))
        def check_cancel():
            if requested(cancel_targets, env.get('THETA_CANCEL_DIR')):
                raise TrainingCancelled()
        with pool.slot(spec, accelerator=uses_accelerator(task_config, paths=resource_paths), check_cancel=check_cancel,
                       ticket=resource_ticket, **({'on_wait': on_wait} if on_wait else {})) as token:
            def started(pid):
                pool.attach(token, pid)
                if on_start:
                    on_start(pid)
            return _execute_training(cmd, env, output_log, on_start=started)
    if resource_ticket:
        env['THETA_RESOURCE_QUEUE_PARENT'] = resource_ticket
    return _execute_training(cmd, env, output_log, on_start=on_start)


def _execute_training(cmd, env, output_log, on_start=None):
    import json

    from src.app.services.cancellation import TrainingCancelled, requested
    from src.app.services.processes import kill_process_tree
    targets = json.loads(env.get("THETA_CANCEL_TARGETS", "[]"))
    stopped = threading.Event()
    cancelled = threading.Event()

    def watch():
        while not stopped.wait(.2):
            if requested(targets, env.get("THETA_CANCEL_DIR")):
                cancelled.set()
                kill_process_tree(process.pid)
                return

    if requested(targets, env.get("THETA_CANCEL_DIR")):
        raise TrainingCancelled()
    # A watcher also handles silent workers whose output pipe is blocked.
    if output_log is None:
        process = subprocess.Popen(cmd, env=env, cwd=env.get("THETA_WORKSPACE"))
        if on_start:
            on_start(process.pid)
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            code = process.wait()
        finally:
            stopped.set()
            watcher.join()
        if cancelled.is_set():
            raise TrainingCancelled()
        if code:
            raise subprocess.CalledProcessError(code, cmd)
        return
    # Preserve live console output while retaining a per-run copy for the
    # execution manifest and later debugging.
    output_path = Path(output_log)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    from src.app.services.process_output import ProcessOutput
    with output_path.open("w", encoding="utf-8", errors="replace") as log_file, output_path.with_suffix('.err').open('w', encoding='utf-8', errors='replace') as errors:
        process = subprocess.Popen(
            cmd, env=env, cwd=env.get("THETA_WORKSPACE"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        capture = ProcessOutput(process, log_file, errors, stdout=sys.stdout, stderr=sys.stderr)
        if on_start:
            on_start(process.pid)
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            return_code = process.wait()
        except BaseException:
            kill_process_tree(process.pid)
            process.wait()
            raise
        finally:
            stopped.set()
            watcher.join()
            capture.finish()
    if cancelled.is_set():
        raise TrainingCancelled()
    if return_code:
        raise subprocess.CalledProcessError(return_code, cmd)


def run_plotting(experiment, style=None, base_experiment=None, site_cfg=None, wipe=False, use_cache=False, *, paths=None):
    """Run the plot manager (`python -m src.app.core.plotting.manager`) for the given experiment."""
    from src.app.pipeline.runtime import get_subprocess_env

    paths = paths or WorkspacePaths.for_process()
    env = get_subprocess_env(site_cfg, paths=paths)
    env.update(paths.process_environment())

    venv_python = get_python_executable(site_cfg, paths=paths)
    cmd = [venv_python, "-m", "src.app.core.plotting.manager", str(experiment)]
    if base_experiment and str(base_experiment) != str(experiment):
        cmd.extend(["--experiment", str(base_experiment)])
    if style:
        cmd.extend(["--style", str(style)])
    if wipe:
        cmd.append("--wipe")
    if use_cache:
        cmd.append("--use-cache")

    print(f"\n=== Auto-Generating Modular Plots for experiment: {experiment} ===")
    subprocess.run(cmd, check=True, env=env, cwd=paths.root)
