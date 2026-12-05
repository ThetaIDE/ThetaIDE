"""Experiment identities and discovery within the results directory tree."""

import re
from datetime import datetime
from pathlib import Path, PurePosixPath


def result_identity(experiment: str, group=None, experiment_id=None) -> tuple[str, str]:
    """Keep recipe subdirectories below its top-level group, including renamed runs."""
    recipe = Path(experiment).with_suffix("") if experiment.endswith(".yaml") else Path(experiment)
    parts = recipe.parts
    group = str(group or "ungrouped")
    if group == "ungrouped" and len(parts) > 1:
        group = parts[0]
    name = str(experiment_id or "default_exp")
    if name == "default_exp":
        name = recipe.name
    # A qualified ID is already relative to the group. This makes repeated
    # composition and the resolved overrides passed to providers idempotent.
    if "/" not in name and len(parts) > 2:
        name = (Path(*parts[1:-1]) / name).as_posix()
    check_result_path(name)
    check_result_path(group, nested=False)
    return group, name


def check_result_path(value: str, *, nested: bool = True) -> None:
    """Allow relative subdirectories without allowing traversal or absolute paths."""
    if (not value or any(c in value for c in "\\\x00:")
            or any(part in ("", ".", "..") for part in value.split("/"))
            or (not nested and "/" in value)):
        raise ValueError(f"Invalid result path: {value!r}")


def is_run_dir(directory: Path) -> bool:
    """A run folder holds its saved config, runtime record or launch logs, or agents with versions."""
    children = list(directory.iterdir())
    return (any(path.is_file() and (path.name in {"config.yaml", "experiment.yaml", "runtime.json"}
                                    or path.name.endswith((".combined.log", ".stderr.log"))) for path in children)
            # A version folder (trial or seed) is never an agent, so a method is not a run.
            or any(path.is_dir() and not path.is_symlink() and result_version((path.name,)) is None and
                   (next(iter_result_versions(path), None) is not None or (path / "metrics.csv").is_file())
                   for path in children))


def iter_run_dirs(root: Path, branch: Path | None = None):
    """Find run roots at any depth, excluding their agent/version artifacts."""
    start = root if branch is None else branch
    if not start.is_dir() or start.is_symlink():
        return

    def visit(directory, depth):
        dirs = sorted(path for path in directory.iterdir() if path.is_dir() and not path.is_symlink())
        is_run = depth >= 2 and is_run_dir(directory)
        if is_run:
            yield directory
        nested = nested_run_names(directory) if is_run else None
        for path in dirs:
            # Agent directories belong to the current run; nested saved runs
            # are siblings of those agents and must still be discovered.
            if nested is not None and path.name not in nested:
                continue
            yield from visit(path, depth + 1)

    yield from visit(start, len(start.relative_to(root).parts))


# A figure saved as a Vega-Lite spec with its data (a workflow plot node's result); the desktop draws it.
FIGURE_SPEC_SUFFIX = ".vl.json"
EXPERIMENT_STAMP_FORMAT = "%H%M-%m%d"
LEGACY_EXPERIMENT_STAMP_FORMAT = "%Y%m%d-%H%M%S"
_COMPACT_STAMP = r"(?:[01][0-9]|2[0-3])[0-5][0-9]-(?:0[1-9]|1[0-2])(?:0[1-9]|[12][0-9]|3[01])"
_STAMP_SUFFIX = r"(?:-\d+|_[0-9a-f]{8})?"
COMPACT_RUN_NAME = re.compile(rf"(?P<stamp>{_COMPACT_STAMP})(?P<suffix>{_STAMP_SUFFIX})")
SAVED_RUN_NAME = re.compile(rf"(?:(?:\d{{8}}-\d{{6}}|{_COMPACT_STAMP}){_STAMP_SUFFIX}|[0-9a-f]{{32}})$")
# Cluster executions published as `<experiment>__<execution id>` beside their experiment. Sites keep
# that name and every sync rewrites it locally, so the folders cannot be nested on disk.
SIBLING_EXECUTION_NAME = re.compile(r"(?P<experiment>.+)__(?P<execution>[0-9a-f]{32})")
TRIAL_NAME = re.compile(r"trial_(\d+)")
SEED_NAME = re.compile(r"seed_(\d+)")
LEGACY_TRIAL_VERSION = re.compile(r"version_sweep_.+?_trial_(\d+)(?:_.*)?")


def trial_result_version(number: int, seed: int | None = None) -> str:
    if seed is None:
        return f"trial_{number}"
    return f"trial_{number}/seed_{seed}"


def seed_result_version(seed: int, trial_number: int | None = None) -> str:
    """A replicate's folder: inside its tuning trial, or directly below the method without one."""
    return f"seed_{seed}" if trial_number is None else trial_result_version(int(trial_number), int(seed))


def is_seed_version(version) -> bool:
    """A saved run's replicate folder: `seed_N`, or `trial_N/seed_N` inside a tuning trial."""
    return bool(version) and result_version(str(version).split("/")) == version and \
        SEED_NAME.fullmatch(str(version).rpartition("/")[2]) is not None


def result_version(parts) -> str | None:
    """Recognize the version prefix of a path relative to a method directory."""
    if not parts:
        return None
    if TRIAL_NAME.fullmatch(parts[0]):
        return "/".join(parts[:2]) if len(parts) > 1 and SEED_NAME.fullmatch(parts[1]) else parts[0]
    return parts[0] if parts[0].startswith("version_") or SEED_NAME.fullmatch(parts[0]) else None


def iter_result_versions(method_dir: Path):
    """Yield legacy versions, untuned seed directories, and tuning trials with their seeds."""
    for path in method_dir.glob("version_*"):
        if path.is_dir() and not path.is_symlink():
            yield path
    for seed in method_dir.glob("seed_*"):
        if seed.is_dir() and not seed.is_symlink() and SEED_NAME.fullmatch(seed.name):
            yield seed
    for trial in method_dir.glob("trial_*"):
        if trial.is_dir() and not trial.is_symlink() and TRIAL_NAME.fullmatch(trial.name):
            yield trial
            for seed in trial.glob("seed_*"):
                if seed.is_dir() and not seed.is_symlink() and SEED_NAME.fullmatch(seed.name):
                    yield seed


def result_version_order(version: str) -> tuple:
    """Sort trials and seeds numerically while preserving legacy numeric versions."""
    trial, _, seed = version.partition("/")
    if match := SEED_NAME.fullmatch(trial):
        return 2, -1, int(match[1]), version
    if match := TRIAL_NAME.fullmatch(trial):
        return 2, int(match[1]), int(seed[5:]) if SEED_NAME.fullmatch(seed) else -1, version
    if match := LEGACY_TRIAL_VERSION.fullmatch(version):
        return 0, int(match[1]), -1, version
    suffix = version.removeprefix("version_")
    return (1, int(suffix), -1, version) if suffix.isdigit() else (0, -1, -1, version)


def training_result_version(cfg) -> str | None:
    """A stamped training run saves each seed below its method, or inside its tuning trial."""
    if version := cfg.get("variability_version"):
        version = str(version)
        check_result_path(version)
        return version
    identity = str(cfg.get("experiment_id", ""))
    if not owns_run_folder(identity):
        return None
    runtime = cfg.get("theta_tuning") or {}
    agent = cfg.get("agent") or cfg.get("model") or {}
    seed = agent.get("seed", cfg.get("seed"))
    if seed is None:
        return None
    return seed_result_version(int(seed), runtime.get("trial_number"))


def result_experiment_id(run_id: str) -> str:
    """The recipe identity of a run: a saved run's enclosing experiment folder."""
    path = PurePosixPath(run_id)
    if SAVED_RUN_NAME.fullmatch(path.name) and path.parent != PurePosixPath("."):
        return path.parent.as_posix()
    if sibling := SIBLING_EXECUTION_NAME.fullmatch(path.name):
        return (path.parent / sibling["experiment"]).as_posix()
    return path.as_posix()


def owns_run_folder(run_id: str) -> bool:
    """A launch that already owns a unique folder: a saved experiment run (`exp/<stamp>`), or a node of a
    stamped workflow run (`workflow/<stamp>/<node>`). Its seeds save inside it, and nothing stamps it again."""
    parts = PurePosixPath(run_id).parts
    return (result_experiment_id(run_id) != run_id
            or any(SAVED_RUN_NAME.fullmatch(part) for part in parts[1:-1]))


def saved_run_label(run_id: str) -> str:
    """A saved run's own name within its experiment: its timestamp or execution ID."""
    name = PurePosixPath(run_id).name
    sibling = SIBLING_EXECUTION_NAME.fullmatch(name)
    return sibling["execution"] if sibling else name


def format_run_path(run_id: str) -> str:
    """Format compact stamps and number additional launches from one in result labels."""
    parts = run_id.split("/")
    for index, part in enumerate(parts):
        match = COMPACT_RUN_NAME.fullmatch(part)
        if match is None:
            continue
        try:
            # A fixed leap year also accepts February 29 in a yearless stamp.
            stamp = datetime.strptime("2000" + match["stamp"], "%Y" + EXPERIMENT_STAMP_FORMAT)
        except ValueError:
            continue
        suffix = match["suffix"]
        if suffix.startswith("-") and (launch_number := int(suffix[1:])) > 1:
            suffix = f" ({launch_number - 1})"
        parts[index] = f"{stamp:%H:%M %b}, {stamp.day}{suffix}"
    return "/".join(parts)


def saved_run_id(experiment_id: str, suffix: str) -> str:
    """Place unique saved executions inside the experiment folder."""
    experiment = PurePosixPath(result_experiment_id(experiment_id))
    return (experiment / suffix.lstrip("_")).as_posix()


def nested_run_names(log_dir: Path) -> set[str]:
    """Saved runs directly below a run written to the experiment folder itself, excluding its agents."""
    if not log_dir.is_dir():
        return set()
    return {child.name for child in log_dir.iterdir()
            if child.is_dir() and not child.is_symlink() and is_run_dir(child)}
