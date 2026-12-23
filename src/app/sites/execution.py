"""Scheduler-neutral receipts, ownership and finalization; the selected scheduler component executes jobs."""
from __future__ import annotations

import contextvars
import re
import subprocess  # noqa: F401  (API-1 tests and adapters patch execution.subprocess)
from pathlib import Path

from .storage import digest, read_json, results_relative, results_root, safe_path, write_json

TERMINAL = {'completed', 'failed', 'cancelled', 'timeout', 'out_of_memory', 'node_fail', 'preempted', 'boot_fail', 'deadline', 'revoked'}


def launch_method(record):
    """(method, folder) a one-job-per-method launch's job owns in the launch's result folder, or None.

    Jobs of one launch share its result folder: each owns only its method's folders and seed
    manifests. The launch's recipe and configuration in that folder are written at submission.
    """
    launch = record.get('launch') or {}
    return (launch['method'], launch['method_dir']) if launch.get('method') is not None else None


def _owned_manifests(directory, record):
    """Seed manifests below `directory` that belong to this execution."""
    method = launch_method(record)
    for path in sorted(directory.glob('*/manifest.json')):
        if method is not None:
            runs = read_json(path).get('runs') or []
            if not runs or any(run.get('method') != method[0] for run in runs):
                continue
        yield path


def close_unfinished_runs(runtime, record, status, *, paths=None):
    """Called only after allocation-owned producers have stopped, before publication."""
    directory = safe_path(runtime, results_relative(runtime, 'executions/' + record['group'] + '/' + record['result_experiment_id']))
    for path in _owned_manifests(directory, record):
        manifest = read_json(path)
        for run in manifest.get('runs', []):
            if run.get('status') in ('queued', 'pending', 'running'):
                run.update(status=status, error='Allocation ended before this seed completed')
        write_json(path, manifest)
    if record['config'].get('tuning') is not None:
        from src.app.pipeline.tuner_execution import record_config
        from src.app.pipeline.tuners import get_tuner
        from src.app.workspace import WorkspacePaths
        hook = getattr(get_tuner(record_config(record), paths=paths or WorkspacePaths(runtime)), 'finalize_interrupted', None)
        if callable(hook):
            hook(Path(runtime), record)


def receipt_path(root, execution_id):
    if not re.fullmatch(r'[a-f0-9]{32}', execution_id): raise ValueError('Invalid execution ID')
    return results_root(root) / 'sites' / execution_id / 'submission.json'


def is_submission_file(root, record, path):
    """Schedulers can mark files alongside the receipt for incremental artifact sync."""
    return (path.parent == receipt_path(root, record['execution_id']).parent
            and path.name in (record.get('submission_files') or ()))


def _regular_output(path):
    if path.name.endswith(('-wal', '-shm', '-journal')): return False
    try: return path.is_file() and not path.is_symlink()
    except FileNotFoundError: return False


def owned_files(root, record):
    """Select only output trees owned by this UUID, including nested seed executions."""
    root = Path(root)
    prefix = record['result_experiment_id']
    method = launch_method(record)
    for category in ('logs', 'checkpoints', 'plots', 'datasets', 'executions'):
        parent = safe_path(root, results_relative(root, f'{category}/{record["group"]}'))
        if not parent.is_dir(): continue
        if method is not None:
            folder = parent / prefix
            directories = ([path.parent for path in _owned_manifests(folder, record)] if category == 'executions'
                           else [folder / method[1]])
            for directory in directories:
                if directory.is_dir() and not directory.is_symlink():
                    for path in directory.rglob('*'):
                        if _regular_output(path):
                            yield safe_path(root, path.relative_to(root).as_posix())
            continue
        # Preserve recipe subdirectories and allow variability's stamped suffix.
        parent = parent / str(Path(prefix).parent)
        if not parent.is_dir(): continue
        for directory in parent.iterdir():
            if directory.name != Path(prefix).name and not directory.name.startswith(Path(prefix).name + '_'): continue
            if directory.is_dir() and not directory.is_symlink():
                for path in directory.rglob('*'):
                    if _regular_output(path):
                        yield safe_path(root, path.relative_to(root).as_posix())
    from src.app.pipeline.tuner_execution import record_plan
    plan = record_plan(record)
    for artifact in plan.artifacts if plan else ():
        path = safe_path(results_root(root), artifact.path)
        if _regular_output(path):
            yield path
    directory = receipt_path(root, record['execution_id']).parent
    for path in directory.iterdir():
        if _regular_output(path) and path.suffix != '.lock' and path.name not in ('submission.json', 'artifacts.json'):
            yield path


def finalize(root, execution_id):
    path = receipt_path(root, execution_id)
    record = read_json(path)
    if record.get('state') not in TERMINAL or record.get('scheduler_state') not in TERMINAL:
        raise ValueError('Finalization requires confirmed scheduler termination')
    if record.get('execution_policy'):
        publication = read_json(results_root(record['execution_policy']['work_root']) / 'sites' / execution_id / 'publication.json')
        if not publication.get('sealed'):
            raise ValueError('Payload is unsealed; explicit scheduled repair is required')
        write_json(path.parent / 'artifacts.json', {'execution_id': execution_id, 'files': publication['files']})
        record.update(artifacts_finalized=True)
        write_json(path, record)
        return record
    artifacts = []
    for item in sorted(set(owned_files(root, record))):
        artifacts.append({'path': item.relative_to(root).as_posix(), 'size': item.stat().st_size,
                          'sha256': digest(item)})
    write_json(path.parent / 'artifacts.json', {'execution_id': execution_id, 'files': artifacts})
    record.update(artifacts_finalized=True)
    write_json(path, record)
    return record


# Provider-neutral execution entry points. Every receipt names its scheduler
# component; a receipt without one is refused.
def validate_allocation(cfg, *, paths=None):
    from .scheduler_api import get_scheduler
    return get_scheduler(cfg=cfg, paths=paths).validate_allocation(cfg, paths=paths)


def methods_for_split(cfg, *, paths, scheduler=None):
    if not cfg.get("one_job_per_method"):
        return ()
    from src.app.pipeline.config import parse_methods_dict
    from src.app.pipeline.exceptions import ConfigurationError

    names = tuple(parse_methods_dict(cfg, paths=paths))
    if len(names) <= 1:
        return ()
    if cfg.get("study_continuation"):
        raise ConfigurationError("Select a single method when continuing a study.")
    if scheduler is None:
        from .scheduler_api import get_scheduler
        scheduler = get_scheduler(cfg=cfg, paths=paths)
    validate = getattr(scheduler, 'validate_method_split', None)
    if callable(validate):
        validate(cfg)
    return names


def launch_files(root, record):
    """The launch's own files in its shared result folder: written at submission, owned by no single job."""
    if launch_method(record) is None:
        return []
    directory = safe_path(root, results_relative(root, f'logs/{record["group"]}/{record["result_experiment_id"]}'))
    return [path for path in (directory / 'config.yaml', directory / 'experiment.yaml') if _regular_output(path)]


# The digest of the bundle a launch started with, while that launch submits its jobs.
_LAUNCHED_BUNDLE = contextvars.ContextVar('launched_bundle')


def current_bundle(root):
    """The manifest of the active bundle. While a launch submits, it must be the bundle that launch started with."""
    from . import bundle
    manifest = bundle.current(root)
    active = manifest.get('bundle_sha256')
    if _LAUNCHED_BUNDLE.get(active) != active:
        raise ValueError('Another push replaced the uploaded bundle during this launch. Launch again.')
    return manifest


def submit(root, experiment, overrides, cfg, *, bundle_sha256=None):
    """Submit a launch, whose every job comes from one bundle: `bundle_sha256`, or the one active now."""
    launched = bundle_sha256 or current_bundle(root).get('bundle_sha256')
    token = _LAUNCHED_BUNDLE.set(launched)
    try:
        return _submit(root, experiment, overrides, cfg)
    finally:
        _LAUNCHED_BUNDLE.reset(token)


def _submit(root, experiment, overrides, cfg):
    """Submit a launch's jobs. Its result folder is named by one launch id, shared by every job it splits into.

    The scheduler receives ``launch``: ``{'id'}``, plus ``method``, ``method_dir`` and ``methods``
    for one job of a launch split one job per method. It names the result folder by ``launch['id']``
    and keeps ``launch`` in the receipt.
    """
    import json
    import os
    import uuid

    from src.app.pipeline.config import method_result_dir, parse_methods_dict, select_site_method
    from src.app.pipeline.experiment_snapshot import save_launch_snapshot
    from src.app.pipeline.result_paths import saved_run_id
    from src.app.workspace import WorkspacePaths

    from .scheduler_api import get_scheduler

    paths = WorkspacePaths(root)
    scheduler = get_scheduler(cfg=cfg, paths=paths)
    ticket = os.environ.pop("THETA_SUBMISSION_TICKET", None)
    launch_id = uuid.UUID(ticket).hex if ticket else uuid.uuid4().hex
    names = methods_for_split(cfg, paths=paths, scheduler=scheduler)
    # Checked here too: a scheduler that builds its own bundles never asks for the active one.
    if not names:
        current_bundle(root)
        return scheduler.submit(root, experiment, overrides, cfg, launch={'id': launch_id})
    methods = parse_methods_dict(cfg, paths=paths)
    recipe = paths.resolve_config(f"experiment/{experiment}.yaml").read_bytes()
    save_launch_snapshot(cfg, recipe, saved_run_id(str(cfg.experiment_id), launch_id), paths=paths)
    records = []
    for name in names:
        child = cfg.copy()
        select_site_method(child, name)
        child_args = [*overrides, f"++theta_site_method={json.dumps(name, ensure_ascii=False)}"]
        launch = {'id': launch_id, 'method': name, 'method_dir': method_result_dir(name, methods[name]),
                  'methods': list(names)}
        try:
            current_bundle(root)
            records.append(scheduler.submit(root, experiment, child_args, child, launch=launch))
        except Exception as exc:
            submitted = ", ".join(str(record.get("job_id") or record["execution_id"]) for record in records)
            message = f"Submission stopped at method {name!r}. Submitted jobs: {submitted or 'none confirmed'}."
            raise ValueError(f"{message} {exc}") from exc
    return records


def run(root, execution_id):
    from src.app.workspace import WorkspacePaths

    from .scheduler_api import get_scheduler
    record = read_json(receipt_path(root, execution_id))
    return get_scheduler(record=record, paths=WorkspacePaths(root)).run(root, execution_id)


def refresh_status(root, record):
    from src.app.workspace import WorkspacePaths

    from .scheduler_api import get_scheduler
    return get_scheduler(record=record, paths=WorkspacePaths(root)).refresh_status(root, record)


def refresh_many(root, records, *, minimum_seconds=10):
    from src.app.workspace import WorkspacePaths

    from .scheduler_api import get_scheduler, scheduler_selector
    groups = {}
    for record in records:
        groups.setdefault(scheduler_selector(record=record), []).append(record)
    for group in groups.values():
        get_scheduler(record=group[0], paths=WorkspacePaths(root)).refresh_many(root, group, minimum_seconds=minimum_seconds)
    return records


def cancel(root, record):
    from src.app.workspace import WorkspacePaths

    from .scheduler_api import get_scheduler
    return get_scheduler(record=record, paths=WorkspacePaths(root)).cancel(root, record)

