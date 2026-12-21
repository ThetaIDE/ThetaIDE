"""Sinks: where a run's telemetry records go. Any object with start/write/finish is one.

The host's own, by name:
    csv     metrics.csv through ContractLogger (metrics records only), the file the Results browser reads
    stream  events.jsonl: every record, one JSON object per line, appended as it happens (the live feed)
    memory  a list in memory, for tests and in-process consumers

Every other destination is a package's `telemetry_sink` capability. An experiment turns one on as a
named instance under `telemetry.sinks`; `package_sinks` builds them for a run:

    telemetry:
      sinks:
        wandb: {project: offline-rl}        # instance `wandb` of the sink `wandb`
        shared: {component: wandb, enabled: false}

The capability's entry point is `create_sink(settings, context)`: `settings` are the instance's keys
other than `component` and `enabled`, passed through as given, and `context` is a `SinkContext`.
"""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

from .records import encode

STREAM_FILE = "events.jsonl"


@runtime_checkable
class Sink(Protocol):
    """A destination for telemetry records. `version_dir` is the run's results/logs/.../version_N folder."""

    def start(self, rec: dict[str, Any]) -> None: ...

    def write(self, rec: dict[str, Any]) -> None: ...

    def finish(self, rec: dict[str, Any]) -> None: ...


SinkFactory = Callable[[Path], Sink]


class StreamSink:
    """Appends every record to <version_dir>/events.jsonl, flushed line by line so readers see it at once."""

    live = True  # receives telemetry.monitors filtering; archival sinks do not

    def __init__(self, version_dir: Path):
        self.path = Path(version_dir) / STREAM_FILE
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(self.path, "a", encoding="utf-8", newline="\n")
        self._interval = float(os.environ.get('THETA_STREAM_FLUSH_SECONDS', '0'))
        self._last_flush = time.monotonic()
        self._buffered = 0

    def _append(self, rec):
        if self._file is None:
            return
        line = encode(rec) + "\n"
        self._file.write(line)
        self._buffered += len(line.encode())
        if rec.get('type') in ('start', 'finish', 'event', 'artifact') or self._buffered >= 65536 or time.monotonic() - self._last_flush >= self._interval:
            self._file.flush()
            self._last_flush, self._buffered = time.monotonic(), 0

    def start(self, rec):
        self._append(rec)

    def write(self, rec):
        self._append(rec)

    def finish(self, rec):
        self._append(rec)
        if self._file is not None:
            self._file.close()
            self._file = None


class CsvSink:
    """Writes metrics records to <version_dir>/metrics.csv exactly as ContractLogger always has."""

    records_system = False

    def __init__(self, version_dir: Path):
        from src.app.core.contract_logger import ContractLogger

        version_dir = Path(version_dir)
        self.logger = ContractLogger(log_dir=version_dir.parent, version=version_dir.name)

    def start(self, rec):
        pass

    def write(self, rec):
        if rec.get("type") != "metrics":
            return
        metrics = dict(rec.get("data") or {})
        transitions = metrics.pop("transitions", None)
        epoch = metrics.pop("epoch", None)
        self.logger.log(metrics, step=rec.get("step"), transitions=transitions, epoch=epoch)

    def finish(self, rec):
        self.logger.close()


class MemorySink:
    """Keeps every record in `records`."""

    def __init__(self, version_dir: Path | None = None):
        self.version_dir = version_dir
        self.records: list[dict[str, Any]] = []
        self.finished = False

    def start(self, rec):
        self.records.append(rec)

    def write(self, rec):
        self.records.append(rec)

    def finish(self, rec):
        self.records.append(rec)
        self.finished = True


SINKS: dict[str, SinkFactory] = {"csv": CsvSink, "stream": StreamSink, "memory": MemorySink}
DEFAULT_SINKS = ("csv", "stream")
SINK_KIND = "telemetry_sink"
INSTANCE_KEYS = ("component", "enabled")
"""The keys of a `telemetry.sinks` instance that the host reads; every other key is the sink's."""


def resolve_sink(spec: str | Sink, version_dir: Path) -> Sink:
    """One of the host's sinks by name, or a ready-made sink object."""
    if not isinstance(spec, str):
        return spec
    factory = SINKS.get(spec)
    if factory is None:
        raise ValueError(
            f"Unknown telemetry sink {spec!r}: the host's sinks are {', '.join(sorted(SINKS))}. "
            "Packages add destinations under telemetry.sinks."
        )
    return factory(Path(version_dir))


@dataclass(frozen=True)
class SinkContext:
    """What every package sink is told about its run, the same in every runner."""

    instance: str
    """The instance's name under `telemetry.sinks`."""
    version_dir: Path
    """The run's results/logs/<group>/<experiment_id>/<method>/version_N folder."""
    results_dir: Path
    """The workspace's results folder, for sinks that declare a results category of their own."""
    group: str
    experiment_id: str
    method: str
    seed: int | None
    trial: dict[str, Any] | None
    """``{"study": name, "number": n}`` when the run is a sweep trial."""
    config: dict[str, Any]
    """The run's resolved configuration."""


def sink_instances(config: Any) -> list[tuple[str, str, dict[str, Any]]]:
    """``(instance, sink ID, settings)`` for each `telemetry.sinks` instance that is not disabled."""
    section = config.get("telemetry") if hasattr(config, "get") else None
    instances = section.get("sinks") if hasattr(section, "get") else None
    if not hasattr(instances, "items"):
        return []
    result = []
    for name, value in instances.items():
        settings = dict(value.items()) if hasattr(value, "items") else {}
        enabled = settings.pop("enabled", True)
        component = settings.pop("component", None) or str(name)
        if enabled is not False:
            result.append((str(name), str(component), settings))
    return result


def package_sinks(config: dict[str, Any] | None, version_dir: Path, meta: dict[str, Any]) -> list[Sink]:
    """The package sinks a run's configuration turns on.

    An instance whose sink no installed package provides is an error. A sink that fails to start is
    reported and left out, as a sink that fails later is: a destination never stops training.
    """
    instances = sink_instances(config or {})
    if not instances:
        return []
    from src.app.core.provider_catalog import get_catalog
    from src.app.core.provider_loader import load_capability

    catalog = get_catalog()
    tuning = config.get("theta_tuning") if hasattr(config.get("theta_tuning"), "get") else {}
    trial = ({"study": str(tuning["study_name"]), "number": int(tuning["trial_number"])}
             if tuning.get("study_name") and tuning.get("trial_number") is not None else None)
    seed = config.get("seed")
    sinks = []
    for instance, component, settings in instances:
        selected = catalog.resolve(SINK_KIND, component)
        if selected is None:
            raise ValueError(f"telemetry.sinks.{instance}: no installed package provides the sink {component!r}")
        context = SinkContext(
            instance=instance, version_dir=Path(version_dir), results_dir=catalog.paths.results,
            group=str(meta.get("group", "")), experiment_id=str(meta.get("experiment_id", "")),
            method=str(meta.get("agent", "")), seed=seed if isinstance(seed, int) else None, trial=trial,
            config=config,
        )
        try:
            sinks.append(load_capability(*selected, paths=catalog.paths)(settings, context))
        except Exception as exc:
            print(f"[telemetry] sink {instance!r} did not start: {exc!r}", file=sys.stderr)
    return sinks
