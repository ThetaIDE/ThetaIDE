"""Theta method bootstrap and package-resource execution with leases and verification."""
from __future__ import annotations

import json
import os
import runpy
import sys
from pathlib import Path

from src.app.components.transactions import provider_lease
from src.app.core.provider_catalog import content_hash, file_hash, get_catalog, provider_hash
from src.app.core.provider_loader import resolve_resource
from src.app.workspace import WorkspacePaths


def _effective_profiles(paths, package):
    """Hash of each declared selector's effective profile: a user override or the package file."""
    resolver = paths.config_resolver()
    result = {}
    for selector in (package.manifest.get("payload") or {}).get("configs", {}):
        resolved = resolver.resolve(selector)
        result[selector] = file_hash(resolved.file) if resolved is not None else None
    return result


def provider_snapshot(paths=None):
    paths = paths or WorkspacePaths.for_process()
    return {"workspace": str(paths.root), "providers": [
        {"id": p.id, "version": p.version, "origin": p.origin, "hash": provider_hash(p) if p.origin != "python_distribution" else None,
         "distribution":p.manifest.get("distribution"),
         "parent": p.manifest.get("parent"), "configs": _effective_profiles(paths, p)}
        for p in get_catalog(paths).packages],
        "overrides": get_catalog(paths).overrides,
        "workspace_resources": _workspace_resources(paths)}


def _workspace_resources(paths):
    """Digests of the workspace resource directories packages declare."""
    from src.app.core.workspace_resources import workspace_directories
    from src.app.workspace import workspace_layout
    return {workspace_layout("resources", directory.name, file.relative_to(directory).as_posix()): file_hash(file)
            for directory in workspace_directories(paths) for file in directory.rglob('*')
            if file.is_file() and '__pycache__' not in file.parts}


def verify_snapshot(snapshot, paths=None):
    paths = paths or WorkspacePaths.for_process()
    current = {p.id: p for p in get_catalog(paths).packages}
    for record in snapshot.get("providers", []):
        package = current.get(record["id"])
        if package is None or package.version != record["version"] or (record.get("hash") is not None and provider_hash(package) != record["hash"]):
            raise RuntimeError(f"Provider {record['id']} differs from launch snapshot; synchronize provider versions/resources before running")
        current_profiles = _effective_profiles(paths, package)
        for relative, digest in record.get('configs', {}).items():
            if current_profiles.get(relative) != digest:
                raise RuntimeError(f'Provider config {relative} differs from launch snapshot')
    if get_catalog(paths).overrides != snapshot.get('overrides', get_catalog(paths).overrides):
        raise RuntimeError('Provider override selection differs from launch snapshot')
    if _workspace_resources(paths) != snapshot['workspace_resources']:
        raise RuntimeError('Workspace resources differ from launch snapshot')


def run(script, args=(), run_name="__main__"):
    paths = WorkspacePaths.for_process()
    os.environ.update(paths.process_environment())
    script = resolve_resource(script, paths).resolve()
    with provider_lease(paths):
        snapshot = os.environ.get("THETA_PROVIDER_SNAPSHOT")
        if snapshot: verify_snapshot(json.loads(Path(snapshot).read_text()), paths)
        sys.argv = [str(script), *args]
        os.chdir(paths.root)
        owners = [p for p in get_catalog(paths).packages if p.origin != 'python_distribution' and script.resolve().is_relative_to(p.root)]
        if not owners:
            return runpy.run_path(str(script), run_name=run_name)
        import importlib
        import types

        from src.app.core.provider_loader import module_prefix
        owner = max(owners, key=lambda p: len(p.root.parts))
        relative = script.relative_to(owner.root).with_suffix('')
        parent = '.'.join((module_prefix(owner, paths), *relative.parts[:-1]))
        importlib.import_module(parent)
        module = types.ModuleType(run_name)
        module.__dict__.update(__file__=str(script), __package__=parent)
        previous = sys.modules.get(run_name)
        sys.modules[run_name] = module
        try:
            exec(compile(script.read_bytes(), str(script), 'exec'), module.__dict__)
            return module.__dict__
        finally:
            if previous is None: sys.modules.pop(run_name, None)
            else: sys.modules[run_name] = previous


def _interrupt_on_terminate(signum, frame):
    raise KeyboardInterrupt


def main():
    if len(sys.argv) < 2: raise SystemExit("Usage: python -m src.app.pipeline.provider_worker SCRIPT [ARGS...]")
    # Cancellation sends SIGTERM. Unwind like Ctrl-C so owners such as a tuning
    # sweeper close their open trials; the default action would exit without cleanup.
    import signal
    signal.signal(signal.SIGTERM, _interrupt_on_terminate)
    from src.app.services.resource_budget import configure_worker_threads
    from src.app.services.worker_priority import research_activity
    configure_worker_threads()
    with research_activity():
        from src.app.core.provider_loader import APPLICATION_BOOTSTRAPS
        if sys.argv[1] not in APPLICATION_BOOTSTRAPS:
            raise ValueError("Training workers accept only Theta-owned bootstraps; select a registered paradigm runner")
        run(sys.argv[1], sys.argv[2:])




def execute_method(cfg):
    """The single assembly/finalization boundary shared by direct and trial jobs."""
    import uuid
    from dataclasses import asdict

    from omegaconf import OmegaConf

    from src.app.core.execution import RunContext, RunResult, execution_backend
    from src.app.core.paradigm_loader import load_paradigm_definition
    from src.app.services.cancellation import TrainingCancelled, requested

    paths = WorkspacePaths.for_process()
    from src.app.pipeline.seeds import settle_worker_seed
    settle_worker_seed(cfg, paths)
    execution_backend(cfg, paths=paths)
    definition = load_paradigm_definition(cfg.get("paradigm"))
    run_id = uuid.uuid4().hex
    agent = cfg.get("agent") or cfg.get("model") or {}
    name = str(agent.get("name") or "run").replace("/", "_")
    # Each normal execution owns an isolated directory, as do repeats and trials.
    from src.app.pipeline.result_paths import is_seed_version, training_result_version
    from src.app.pipeline.trial_artifacts import trial_checkpoint_dir_from_config
    from src.app.telemetry.run import _worker_log_version
    method_root = paths.results / "checkpoints" / str(cfg.get("group", "default_group")) / str(cfg.get("experiment_id", "default_exp")) / name
    version = training_result_version(cfg)
    directory = (method_root / version if version else
                 trial_checkpoint_dir_from_config(method_root, cfg) or method_root / run_id)
    directory.mkdir(parents=True, exist_ok=True)
    targets = json.loads(os.environ.get("THETA_CANCEL_TARGETS", "[]"))
    seed = int(agent.get("seed", cfg.seed))
    context = RunContext(run_id, paths, seed, directory,
                         checkpoint=cfg.get("resume_from"),
                         cancelled=lambda: requested(targets, os.environ.get("THETA_CANCEL_DIR")))
    status = {"contract_version": 1, "run_id": run_id, "status": "running", "runner": definition.raw["runner"],
              "pid": os.getpid(), "python": sys.executable, "effective_config": OmegaConf.to_container(cfg, resolve=True), "providers": provider_snapshot(paths)}
    status_path = directory / "execution.json"
    def save():
        temporary = status_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(status, indent=2, default=str))
        temporary.replace(status_path)
    save()
    import signal
    def cancelled_signal(signum, frame):
        raise TrainingCancelled()
    previous_signals = {}
    for signum in (signal.SIGTERM, signal.SIGINT):
        previous_signals[signum] = signal.signal(signum, cancelled_signal)
    log_identity = (str(cfg.get("group", "default_group")), str(cfg.get("experiment_id", "default_exp")), name)
    if is_seed_version(version):
        (paths.results / "logs" / Path(*log_identity) / version).mkdir(parents=True, exist_ok=True)
    token = _worker_log_version.set((*log_identity, version) if version else None)
    try:
        with provider_lease(paths):
            snapshot = os.environ.get("THETA_PROVIDER_SNAPSHOT")
            if snapshot:
                verify_snapshot(json.loads(Path(snapshot).read_text()), paths)
            context.check_cancelled()
            result = definition.runner_cls().run(cfg, context)
            if not isinstance(result, RunResult):
                raise TypeError(f"Runner {definition.raw['runner']} must return RunResult v1")
            if result.status == "cancelled":
                raise TrainingCancelled()
            from src.app.core.checkpoints import discard_models, saves_models
            if not saves_models(cfg):
                result.artifacts = discard_models(result.artifacts, directory)
            if version and "/" in version and cfg.get("theta_tuning"):
                # A trial-level hard link lets older tuners promote the winner after scratch stage-out.
                trial_dir = trial_checkpoint_dir_from_config(method_root, cfg)
                if trial_dir is not None:
                    for checkpoint in ("best_model.ckpt", "best_model.zip"):
                        if (directory / checkpoint).is_file():
                            trial_dir.mkdir(parents=True, exist_ok=True)
                            alias = trial_dir / checkpoint
                            try:
                                os.link(directory / checkpoint, alias)
                            except FileExistsError:
                                pass
            status.update(status=result.status, result=asdict(result), metadata=context.metadata)
            return result
    except (TrainingCancelled, KeyboardInterrupt):
        context.metadata['status'] = 'cancelled'
        status['status'] = 'cancelled'
        raise
    except BaseException as exc:
        status.update(status='failed', error=f'{type(exc).__name__}: {exc}')
        raise
    finally:
        try:
            context.close()
        except BaseException as exc:
            status.update(status='failed', cleanup_error=f'{type(exc).__name__}: {exc}')
            raise
        finally:
            _worker_log_version.reset(token)
            status["metadata"] = context.metadata
            for signum, previous in previous_signals.items():
                signal.signal(signum, previous)
            save()


if __name__ == "__main__": main()
