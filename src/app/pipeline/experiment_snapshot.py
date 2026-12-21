"""Keep the experiment recipe used for each launch alongside its results.

A one-job-per-method cluster launch shares one result folder between its jobs. The launch's own
recipe and configuration are written there once, at submission (save_launch_snapshot); each job
then adds only its method folder, so jobs never overwrite each other's files.
"""

from time import time_ns

from src.app.workspace import WorkspacePaths


def _result_folder(cfg, paths):
    return paths.results / "logs" / cfg.group / cfg.experiment_id


def save_experiment_snapshot(cfg, context):
    recipe = context.get("experiment_yaml")
    if recipe is None:
        return
    paths = context.get("workspace") or WorkspacePaths.for_process()
    directory = _result_folder(cfg, paths)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "experiment.yaml"
    if target.exists():
        if cfg.get("theta_site_method") is not None:
            return  # the launch's recipe, saved at submission
        target = directory / f"experiment_{time_ns()}.yaml"
    target.write_bytes(recipe)


def _config_snapshot(cfg):
    from omegaconf import OmegaConf
    from omegaconf.errors import InterpolationResolutionError

    # Hydra's internal configuration is launcher metadata, not part of the
    # experiment. In particular, it may contain job-only interpolations.
    snapshot = {}
    for key, value in cfg.items_ex(resolve=False):
        if key == "hydra":
            continue
        try:
            if OmegaConf.is_config(value):
                snapshot[key] = OmegaConf.to_container(value, resolve=True, enum_to_str=True)
            elif OmegaConf.is_missing(cfg, key):
                snapshot[key] = value
            else:
                snapshot[key] = cfg[key]
        except InterpolationResolutionError:
            # Preserve an application section if it needs runtime-only values.
            snapshot[key] = (OmegaConf.to_container(value, resolve=False, enum_to_str=True)
                             if OmegaConf.is_config(value) else value)
    return OmegaConf.to_yaml(OmegaConf.create(snapshot), resolve=False)


def _write_config(directory, cfg):
    target = directory / "config.yaml"
    temporary = directory / "config.yaml.tmp"
    temporary.write_text(_config_snapshot(cfg), encoding="utf-8")
    temporary.replace(target)


def save_run_config(cfg, *, paths=None):
    """Save the composed launch configuration before any training begins."""
    from src.app.pipeline.config import site_method_dir

    paths = paths or WorkspacePaths.for_process()
    directory = _result_folder(cfg, paths)
    directory.mkdir(parents=True, exist_ok=True)
    method = site_method_dir(cfg, paths=paths)
    if method is None or not (directory / "config.yaml").exists():
        # A launch's job keeps the launch's configuration when submission saved it there.
        _write_config(directory, cfg)

    from src.app.components.transactions import write_json
    from src.app.pipeline.provider_worker import provider_snapshot
    if method is not None:
        # Each job of a shared launch folder records the providers it ran with, in its method folder.
        (directory / method).mkdir(parents=True, exist_ok=True)
        providers = directory / method / "providers.json"
    else:
        providers = directory / "providers.json"
        if providers.exists(): providers = directory / f"providers_{time_ns()}.json"
    write_json(providers, provider_snapshot(paths))
    import os
    os.environ["THETA_PROVIDER_SNAPSHOT"] = str(providers.resolve())


def save_launch_snapshot(cfg, recipe: bytes, result_experiment_id: str, *, paths):
    """Write a one-job-per-method launch's recipe and full configuration into its shared result folder.

    `cfg` is the launch's configuration with every method; the jobs each run one of them.
    Returns the files written, relative to the workspace root.
    """
    from omegaconf import open_dict

    launch = cfg.copy()
    with open_dict(launch):
        launch.experiment_id = result_experiment_id
    directory = _result_folder(launch, paths)
    directory.mkdir(parents=True, exist_ok=True)
    _write_config(directory, launch)
    (directory / "experiment.yaml").write_bytes(recipe)
    return [(directory / name).relative_to(paths.root).as_posix() for name in ("config.yaml", "experiment.yaml")]
