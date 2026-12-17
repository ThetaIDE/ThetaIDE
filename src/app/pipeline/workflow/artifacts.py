"""What a finished launch produced: its runs and the artifacts each run recorded.

Workers persist every run's ``RunResult`` in ``execution.json`` beside its checkpoints, at
``checkpoints/<group>/<experiment_id>/<method>/<version>``, where the version is ``seed_N``
or ``trial_N/seed_N``. Reading those records is the only way a workflow learns a node's
outputs; nothing is inferred from file names.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from src.app.pipeline.result_paths import (
    SEED_NAME,
    TRIAL_NAME,
    check_result_path,
    iter_result_versions,
    result_version_order,
)


@dataclass(frozen=True)
class RunArtifact:
    """One output a run recorded: its ``kind`` (dataset, checkpoint), ``format`` and absolute ``path``."""

    method: str
    trial: int | None
    seed: int | None
    kind: str
    format: str
    path: Path
    run_id: str
    version: str


@dataclass(frozen=True)
class LaunchRun:
    """One run of a launch, from its execution record."""

    run_id: str
    method: str
    version: str
    trial: int | None
    seed: int | None
    status: str
    artifacts: tuple[RunArtifact, ...]

    def record(self, paths) -> dict:
        """The run as lineage stores it, with workspace-relative artifact paths."""
        return {"run_id": self.run_id, "method": self.method, "version": self.version, "status": self.status,
                "artifacts": [{"kind": a.kind, "format": a.format, "path": workspace_relative(a.path, paths)}
                              for a in self.artifacts]}


def workspace_relative(path: Path, paths) -> str:
    try:
        return Path(path).resolve().relative_to(paths.root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _version_numbers(version: str) -> tuple[int | None, int | None]:
    trial = seed = None
    for part in version.split("/"):
        if match := TRIAL_NAME.fullmatch(part):
            trial = int(match[1])
        elif match := SEED_NAME.fullmatch(part):
            seed = int(match[1])
    return trial, seed


def launch_runs(paths, group: str, experiment_id: str) -> list[LaunchRun]:
    """Every run of the launch saved as ``group/experiment_id``, by method then trial and seed.

    Raises ValueError for a malformed execution record: a launch whose outputs cannot be read
    must not feed a downstream node.
    """
    check_result_path(group, nested=False)
    check_result_path(experiment_id)
    root = paths.results / "checkpoints" / group / experiment_id
    if not root.is_dir():
        return []
    runs = []
    for method_dir in sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink()):
        versions = sorted((v.relative_to(method_dir).as_posix() for v in iter_result_versions(method_dir)),
                          key=result_version_order)
        for version in versions:
            record_path = method_dir / version / "execution.json"
            if not record_path.is_file():
                continue
            runs.append(_read_run(record_path, method_dir.name, version))
    return runs


def _read_run(record_path: Path, method: str, version: str) -> LaunchRun:
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        result = record.get("result") or {}
        trial, seed = _version_numbers(version)
        artifacts = tuple(
            RunArtifact(method, trial, seed, str(item["kind"]), str(item["format"]), Path(item["path"]),
                        str(record["run_id"]), version)
            for item in result.get("artifacts") or ())
        return LaunchRun(str(record["run_id"]), method, version, trial, seed, str(record["status"]), artifacts)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Unreadable execution record {record_path}: {exc}") from exc


def run_artifacts(paths, group: str, experiment_id: str) -> list[RunArtifact]:
    """Every artifact the launch's completed runs recorded."""
    return [artifact for run in launch_runs(paths, group, experiment_id) if run.status == "completed"
            for artifact in run.artifacts]
