"""Workflow executor: runs a workflow's nodes in dependency order and passes their artifacts on.

Workflows live in ``config/workflow/<group>/<name>.yaml`` (``document.py``). Each experiment node
runs its experiment as a nested ``run_pipeline.py`` launch. Configuration precedence, highest
first: connection bindings, the node's overrides, the workflow's params, the experiment, its group
defaults, the framework defaults. A binding that is also set in params or node overrides is a
preflight error. One workflow run saves to one folder, ``<group>/<name>/<stamp>/<node>``, and
records its lineage in ``workflow.json`` there. A plot node writes a Discussion figure of the
runs connected to it into that run's Discussion folder.
"""

from __future__ import annotations

import json
import logging
import os
import random
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.app.pipeline.workflow.artifacts import LaunchRun, launch_runs, workspace_relative
from src.app.pipeline.workflow.document import Connection, ExperimentNode, PlotNode, WorkflowGraph
from src.app.pipeline.workflow.ports import METRICS, common, method_ports
from src.app.workspace import WorkspacePaths

log = logging.getLogger(__name__)

# The workflow owns where its nodes save and whether they are stamped.
IDENTITY_KEYS = frozenset({"group", "experiment_id", "experiment_name", "timestamp_experiment"})
LINEAGE_FILE = "workflow.json"


def workflow_file(workflow_id: str, paths: WorkspacePaths | None = None) -> Path:
    from src.app.pipeline.result_paths import check_result_path
    check_result_path(workflow_id)
    paths = paths or WorkspacePaths.for_process()
    return paths.config_location(f"workflow/{workflow_id}.yaml")


def load_workflow(workflow_id: str, paths=None) -> WorkflowGraph:
    """The workflow saved as the workspace profile ``workflow/<workflow_id>.yaml`` (for example ``Group/Name``)."""
    paths = paths or WorkspacePaths.for_process()
    path = workflow_file(workflow_id, paths)
    if not path.is_file():
        root = paths.config_location("workflow")
        available = sorted(p.relative_to(root).with_suffix("").as_posix() for p in root.rglob("*.yaml"))
        raise FileNotFoundError(f"Workflow '{workflow_id}' not found at {path}. Available: {available}")
    return WorkflowGraph.load_yaml(path)


def _override_key(arg: str) -> str:
    return arg.split("=", 1)[0].lstrip("+~")


def _flat(prefix, value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _flat(f"{prefix}.{key}", child)
    else:
        yield prefix, value


def param_overrides(params: dict, owner: str) -> list[str]:
    """Hydra overrides for workflow params; nested mappings become dotted keys.

    Plain ``key=value`` overrides, so a key no node's configuration has is rejected when it composes.
    """
    args = []
    for top, value in params.items():
        for key, leaf in _flat(str(top), value):
            if key.split(".")[0] in IDENTITY_KEYS:
                raise ValueError(f"{owner}: '{key}' is set by the workflow itself")
            args.append(f"{key}={json.dumps(leaf)}")
    return args


def workflow_stamp() -> str:
    """One saved-run name for a whole workflow run, in the experiments' stamp format."""
    import uuid
    return f"{datetime.now():%Y%m%d-%H%M%S}_{uuid.uuid4().hex[:8]}"


def run_folder(workflow_id: str, stamp: str | None) -> tuple[str, str]:
    """The workflow run's ``(group, result id)``: ``<name>/<stamp>``, or ``<name>`` without a stamp."""
    from src.app.pipeline.result_paths import result_identity
    group, name = result_identity(workflow_id)
    return group, f"{name}/{stamp}" if stamp else name


def node_launches(graph: WorkflowGraph, workflow_id: str, stamp: str | None) -> dict[str, list[str]]:
    """Each experiment node's ``run_pipeline.py`` arguments, in configuration precedence order.

    Later overrides win: the experiment (over its group defaults and the framework defaults), then the
    workflow's params, then the node's own overrides, then the workflow's result identity. Bindings are
    added after the node's inputs finish (``bind``).
    """
    group, folder = run_folder(workflow_id, stamp)
    shared = param_overrides(graph.params, f"Workflow '{workflow_id}' params")
    launches = {}
    for node in graph.experiment_nodes().values():
        for arg in node.overrides:
            if _override_key(arg) in IDENTITY_KEYS:
                raise ValueError(f"Node '{node.id}': '{_override_key(arg)}' is set by the workflow itself")
        launches[node.id] = [node.experiment, *shared, *node.overrides,
                             f"++group={json.dumps(group)}", f"++experiment_id={json.dumps(f'{folder}/{node.id}')}"]
    return launches


# ── Preflight ────────────────────────────────────────────────────────────────


@dataclass
class Plan:
    """What preflight learned: each experiment node's composed methods and each connection's formats."""

    launches: dict[str, list[str]]
    methods: dict[str, list[str]] = field(default_factory=dict)
    formats: dict[int, tuple[str, ...]] = field(default_factory=dict)
    figures: dict[str, Any] = field(default_factory=dict)
    composed: dict[str, Any] = field(default_factory=dict)


def _node_ports(ports, source_method=None):
    selected = [ports[source_method]] if source_method else list(ports.values())
    return common([p.outputs for p in selected]), common([p.inputs for p in selected])


def preflight(graph: WorkflowGraph, launches: dict[str, list[str]], *, paths=None) -> tuple[Plan, list[str]]:
    """Compose and check every node before any runs.

    A connection is checked by contract, since its upstream outputs do not exist yet: the upstream
    components' predicted output formats must meet the formats the target's components accept.
    """
    from src.app.pipeline.compose import compose_experiment, validate_composed
    paths = paths or WorkspacePaths.for_process()
    plan, issues = Plan(launches), []
    param_keys = {key for top, value in graph.params.items() for key, _ in _flat(str(top), value)}
    composed, ports = {}, {}
    for node_id, (experiment, *args) in launches.items():
        try:
            composed[node_id] = plan.composed[node_id] = compose_experiment(experiment, args, workspace=paths)
            ports[node_id] = method_ports(composed[node_id].cfg, paths=paths)
            plan.methods[node_id] = list(ports[node_id])
        except Exception as exc:
            issues.append(f"Node '{node_id}' ({experiment}): {exc}")

    bound: dict[str, set[str]] = {nid: set() for nid in launches}
    for index, connection in enumerate(graph.connections):
        target = graph.nodes[connection.target.node]
        if isinstance(target, ExperimentNode):
            issue = _check_input(index, connection, target, graph, ports, param_keys, plan)
            if issue:
                issues.append(issue)
            bound[target.id].add(connection.target.key)
        else:
            for source in connection.sources:
                if source.method and source.node in ports and source.method not in ports[source.node]:
                    issues.append(f"Connection '{source}': node '{source.node}' has no method '{source.method}'; "
                                  f"its methods are {', '.join(ports[source.node])}")

    for node_id, cfg in composed.items():
        try:
            validate_composed(cfg, bound=frozenset(bound[node_id]))
        except Exception as exc:
            issues.append(f"Node '{node_id}' ({launches[node_id][0]}): {exc}")

    for node in graph.plot_nodes().values():
        try:
            plan.figures[node.id] = _plot_capability(node, graph, paths)
        except ValueError as exc:
            issues.append(f"Node '{node.id}': {exc}")
    return plan, issues


def _check_input(index, connection: Connection, target: ExperimentNode, graph, ports, param_keys, plan) -> str | None:
    (source,), key = connection.sources, connection.target.key
    where = f"Connection '{source}' → '{connection.target}'"
    if key in param_keys:
        return f"{where}: '{key}' is bound by this connection and also set in the workflow's params"
    if key in {_override_key(arg) for arg in target.overrides}:
        return f"{where}: '{key}' is bound by this connection and also set in node '{target.id}' overrides"
    if connection.runs == "paired":
        owned = {_override_key(arg) for arg in target.overrides} | set(param_keys)
        if clash := sorted(owned & PAIRED_KEYS):
            return (f"{where}: runs: paired sets node '{target.id}'s seeds from its upstream runs, but "
                    f"{', '.join(clash)} is also set in the workflow's params or the node's overrides")
    if source.node not in ports or target.id not in ports:
        return None  # The node's composition error is already reported.
    if source.method and source.method not in ports[source.node]:
        return f"{where}: node '{source.node}' has no method '{source.method}'"
    outputs, _ = _node_ports(ports[source.node], source.method)
    _, inputs = _node_ports(ports[target.id])
    if source.port == METRICS or source.port not in outputs:
        return (f"{where}: '{source.node}' produces no '{source.port}' for an input; its components predict "
                f"{', '.join(sorted(set(outputs) - {METRICS})) or 'no artifacts'}")
    if key not in inputs:
        return (f"{where}: the components of '{target.id}' accept no '{key}'; they accept "
                f"{', '.join(sorted(inputs)) or 'no workflow inputs'}")
    formats = tuple(f for f in outputs[source.port] if f in inputs[key])
    if not formats:
        return (f"{where}: '{source.node}' writes {', '.join(outputs[source.port])}, but '{target.id}' reads "
                f"{', '.join(inputs[key])} at '{key}'")
    plan.formats[index] = formats
    return None


def _plot_capability(node: PlotNode, graph: WorkflowGraph, paths):
    """The plot node's figure capability, with its params checked against the component's schema."""
    import jsonschema

    from src.app.core.plotting.figures import FIGURE_CONTRACT
    from src.app.core.provider_catalog import get_catalog
    found = get_catalog(paths).resolve("plotter", node.plot)
    if found is None:
        raise ValueError(f"no installed plot component provides {node.plot!r}")
    package, capability = found
    if FIGURE_CONTRACT not in (capability.metadata.get("provides") or []):
        raise ValueError(f"plot component {capability.id!r} does not build Discussion figures ({FIGURE_CONTRACT})")
    schema = capability.metadata.get("parameter_schema") or {}
    properties = schema.get("properties") or {}
    sources_keys = [key for key, prop in properties.items() if prop.get("x-theta-sources")]
    inputs = graph.inputs(node.id)
    if not inputs:
        raise ValueError("connect the experiment nodes whose runs it plots")
    for connection in inputs:
        if connection.target.key not in sources_keys:
            raise ValueError(f"'{connection.target}' is not a data-source list of {capability.id!r}; "
                             f"connect to {', '.join(f'{node.id}.{k}' for k in sources_keys) or 'nothing'}")
        if connection.target.key in node.params:
            raise ValueError(f"'{connection.target.key}' is set by its connection; remove it from params")
    if unknown := sorted(set(node.params) - set(properties)):
        raise ValueError(f"unknown {capability.id!r} parameters: {', '.join(unknown)}")
    merged = {key: prop["default"] for key, prop in properties.items() if "default" in prop}
    merged.update(node.params)
    try:
        jsonschema.validate(merged, {**schema, "additionalProperties": False})
    except jsonschema.ValidationError as exc:
        raise ValueError(f"params: {exc.message}") from exc
    figure_name(node)
    return package, capability


FIGURE_NAME_CHARACTERS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _-")


def figure_name(node: PlotNode) -> str:
    """A plot node's figure is named by its label, else its id."""
    name = (node.label or node.id).strip()
    if not name or set(name) - FIGURE_NAME_CHARACTERS:
        raise ValueError(f"figure name {name!r} may use only letters, digits, spaces, '_' and '-'")
    return name


# ── Binding ──────────────────────────────────────────────────────────────────


# Keys a paired connection sets on its target node: one training seed per upstream run.
PAIRED_KEYS = frozenset({"seed", "variability.training_seeds", "variability.training_runs"})


def final_metric(paths, group: str, experiment_id: str, run: LaunchRun, metric: str) -> float | None:
    """The last logged value of ``metric`` in a run's metrics.csv, or None."""
    import csv
    path = paths.results / "logs" / group / experiment_id / run.method / run.version / "metrics.csv"
    value = None
    try:
        with path.open(newline="", encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                try:
                    value = float(row.get(metric) or "")
                except ValueError:
                    continue
    except OSError:
        return None
    return value


def select_runs(connection: Connection, runs: list[LaunchRun], formats, rng: random.Random, *,
                score=None) -> list[tuple[LaunchRun, Any]]:
    """The upstream runs and artifacts a connection carries into its target, by its ``runs`` setting.

    ``paired`` carries every completed run (one downstream replicate each, matched by seed), ``random``
    one at random, and ``best`` the one whose ``score(run)`` (its final ``metric``) is best by ``mode``.
    """
    (source,) = connection.sources
    candidates = [(run, artifact) for run in runs if run.status == "completed"
                  if source.method is None or run.method == source.method
                  for artifact in run.artifacts if artifact.kind == source.port and artifact.format in formats]
    where = f"Connection '{source}' → '{connection.target}'"
    if not candidates:
        recorded = sorted({f"{a.kind} ({a.format})" for run in runs for a in run.artifacts})
        raise RuntimeError(f"{where}: no completed run of '{source.node}' recorded a {source.port} in "
                           f"{', '.join(formats)}; recorded: {', '.join(recorded) or 'nothing'}")
    if connection.runs == "random":
        return [rng.choice(candidates)]
    if connection.runs == "best":
        scored = [(score(run), run, artifact) for run, artifact in candidates]
        missing = [run.version for value, run, _ in scored if value is None]
        if missing:
            raise RuntimeError(f"{where}: runs: best ranks by '{connection.metric}', which "
                               f"{', '.join(missing)} of '{source.node}' never logged")
        pick = (max if connection.mode == "max" else min)(scored, key=lambda item: item[0])
        return [(pick[1], pick[2])]
    seeds = [run.seed for run, _ in candidates]
    if None in seeds or len(set(seeds)) != len(seeds):
        raise RuntimeError(f"{where}: runs: paired matches downstream seeds to upstream runs, but the runs of "
                           f"'{source.node}' ({', '.join(run.version for run, _ in candidates)}) do not each have "
                           "their own seed; narrow the source to one method, or use runs: random or best")
    return candidates


def seed_bindings_override(bindings: dict[int, dict[str, str]]) -> str:
    """``++theta_seed_bindings={seed: {key: "value"}, ...}`` as a Hydra override."""
    from src.app.pipeline.seeds import SEED_BINDINGS_KEY
    entries = ",".join(f"{seed}:{{" + ",".join(f"{key}:{json.dumps(value)}" for key, value in values.items()) + "}"
                       for seed, values in sorted(bindings.items()))
    return f"++{SEED_BINDINGS_KEY}={{{entries}}}"


def bind_inputs(graph: WorkflowGraph, node_id: str, node_runs, plan, rng, lineage, *, paths, group, folder) -> list[str]:
    """The overrides that give node ``node_id`` its connected inputs, each recorded in the lineage.

    A ``random`` or ``best`` connection binds one artifact for every run of the node. ``paired``
    connections make the node's training seeds the upstream runs' seeds, each replicate bound to its
    own run's artifact; several paired inputs must come from runs with the same seeds.
    """
    args: list[str] = []
    paired: dict[Any, dict[str, str]] = {}
    paired_seeds = None
    for index, connection in enumerate(graph.connections):
        if connection.target.node != node_id:
            continue
        source = connection.sources[0]

        def score(run, c=connection, s=source):
            return final_metric(paths, group, f"{folder}/{s.node}", run, c.metric)
        selected = select_runs(connection, node_runs[source.node], plan.formats[index], rng, score=score)
        key = connection.target.key
        if connection.runs != "paired":
            run, artifact = selected[0]
            override = binding_override(key, artifact.path, paths)
            lineage.bind(connection, run, artifact, override=override)
            args.append(override)
            continue
        seeds = {run.seed for run, _ in selected}
        if paired_seeds is not None and seeds != paired_seeds:
            raise RuntimeError(f"Node '{node_id}': its paired inputs come from runs with different seeds")
        paired_seeds = seeds
        for run, artifact in selected:
            paired.setdefault(run.seed, {})[key] = workspace_relative(artifact.path, paths)
            lineage.bind(connection, run, artifact, seed=run.seed)
    if paired:
        ordered = sorted(paired)
        args += [f"++variability.training_seeds={json.dumps(ordered)}", f"++variability.training_runs={len(ordered)}",
                 seed_bindings_override(paired)]
    return args


def binding_override(key: str, path: Path, paths) -> str:
    return f"{key}={json.dumps(workspace_relative(path, paths))}"


# ── Lineage ──────────────────────────────────────────────────────────────────


class Lineage:
    """The workflow run record, ``workflow.json`` in the run's log folder, rewritten after every change."""

    def __init__(self, paths, workflow_id: str, stamp: str | None, graph: WorkflowGraph, launches, selection_seed):
        group, folder = run_folder(workflow_id, stamp)
        self.paths, self.group, self.folder = paths, group, folder
        self.path = paths.results / "logs" / group / folder / LINEAGE_FILE
        self.record = {
            "workflow": workflow_id, "stamp": stamp, "status": "running", "started": _now(), "finished": None,
            "selection_seed": selection_seed, "document": graph.to_dict(),
            "nodes": {nid: ({"kind": "experiment", "experiment": node.experiment, "result": f"{group}/{folder}/{nid}",
                             "args": launches[nid][1:], "status": "pending", "runs": []}
                            if isinstance(node, ExperimentNode) else
                            {"kind": "plot", "plot": node.plot, "status": "pending", "figure": None})
                      for nid, node in graph.nodes.items()},
            "bindings": [],
        }
        self.save()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(self.record, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.path)

    def node(self, node_id, **values):
        self.record["nodes"][node_id].update(values)
        self.save()

    def bind(self, connection: Connection, run: LaunchRun, artifact, *, override: str | None = None,
             seed: int | None = None):
        """One artifact carried into its target: by an override for every run, or into the run of ``seed``."""
        self.record["bindings"].append({
            "connection": connection.title,
            "from": {"node": connection.sources[0].node, "run_id": run.run_id, "method": run.method,
                     "version": run.version, "kind": artifact.kind, "format": artifact.format,
                     "path": workspace_relative(artifact.path, self.paths)},
            "to": {"node": connection.target.node, "key": connection.target.key,
                   **({"seed": seed} if seed is not None else {})},
            "runs": connection.runs, **({"override": override} if override else {})})
        self.save()

    def finish(self, status):
        self.record.update(status=status, finished=_now())
        self.save()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ── Plot nodes ───────────────────────────────────────────────────────────────


def figure_sources(graph: WorkflowGraph, node: PlotNode, key: str, node_runs: dict[str, list[LaunchRun]],
                   results: dict[str, str]) -> list[dict]:
    """One data source per method of each connected node, from the runs this workflow run produced."""
    sources: list[dict] = []
    for connection in graph.inputs(node.id):
        if connection.target.key != key:
            continue
        for source in connection.sources:
            methods = [source.method] if source.method else list(
                dict.fromkeys(run.method for run in node_runs[source.node] if run.status == "completed"))
            sources.extend({"target": results[source.node], "method": method} for method in methods)
    return sources


def write_figure(paths, graph: WorkflowGraph, node: PlotNode, capability, run_target: str,
                 node_runs: dict[str, list[LaunchRun]], results: dict[str, str]) -> Path:
    """Write the plot node's figure into the workflow run's Discussion folder, and its built spec into the run.

    The figure is an ordinary Discussion figure: ``{plotter, params}`` with ``sources`` naming this run's
    node results. Building its spec here surfaces a figure that cannot draw as a failed node.
    """
    import yaml

    from src.app.core.plotting.figures import LIVE, build_figure_spec
    from src.app.pipeline.result_paths import FIGURE_SPEC_SUFFIX
    package, cap = capability
    properties = (cap.metadata.get("parameter_schema") or {}).get("properties") or {}
    params = dict(node.params)
    for key in {c.target.key for c in graph.inputs(node.id)}:
        params[key] = figure_sources(graph, node, key, node_runs, results)
        if not params[key]:
            raise RuntimeError(f"Node '{node.id}': no completed runs to plot")
    path = paths.discussion / run_target / f"{figure_name(node)}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"plotter": node.plot, "params": params}, sort_keys=False, allow_unicode=True),
                    encoding="utf-8")
    merged = {key: prop["default"] for key, prop in properties.items() if "default" in prop}
    merged.update(params)
    live = [key for key, prop in properties.items() if prop.get(LIVE) is True]
    spec = build_figure_spec(package, cap, run_target, merged, live, paths=paths)
    figure_result(spec, paths.results / "plots" / run_target / f"{figure_name(node)}{FIGURE_SPEC_SUFFIX}")
    return Path(path)


def figure_result(spec: dict, out: Path) -> Path:
    """The combined result: the figure as a Vega-Lite spec with its data, in the workflow run's top folder.

    Nothing is drawn here; the desktop draws the spec when it is opened (Results, Discussion)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(spec), encoding="utf-8")
    tmp.replace(out)
    return out


# ── Running ──────────────────────────────────────────────────────────────────


def main(argv: list[str]) -> int:
    """``theta workflow <group>/<name> [--stamp <stamp>]``: run a saved workflow from config/workflow."""
    stamp = None
    if len(argv) == 3 and argv[1] == "--stamp":
        argv, stamp = argv[:1], argv[2]
    if len(argv) != 1 or argv[0] in ("-h", "--help"):
        print("Usage: python run_pipeline.py workflow <group>/<name> [--stamp <stamp>]")
        print("Runs the workspace's config/workflow/<group>/<name>.yaml (for example 'Examples/Online vs Offline');")
        print("its nodes save below the workflow's results folder, one stamp folder per run. --stamp names that")
        print("folder (the queue chooses it when the job is created).")
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    try:
        run_workflow(argv[0], {"is_interactive": True}, stamp=stamp)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"Error: {exc}")
        return 1
    return 0


def run_issues(graph: WorkflowGraph) -> list[str]:
    """Why ``graph`` cannot run before anything composes, or []."""
    if not graph.experiment_nodes():
        return ["Add an experiment node before running the workflow."]
    return []


def run_stamp(graph: WorkflowGraph, stamp: str | None) -> str | None:
    """The run's stamp: the one given (by the queue), a new one, or None for an unstamped workflow."""
    from src.app.pipeline.result_paths import SAVED_RUN_NAME
    if not graph.timestamp:
        if stamp is not None:
            raise ValueError("This workflow is not stamped (timestamp: false); it takes no --stamp")
        return None
    if stamp is not None and not SAVED_RUN_NAME.fullmatch(stamp):
        raise ValueError(f"Invalid stamp {stamp!r}; expected the format of {workflow_stamp()!r}")
    return stamp or workflow_stamp()


def run_workflow(workflow_id: str, context: dict, *, paths=None, stamp: str | None = None) -> Path:
    """Run a workflow's nodes in dependency order; a failed node stops the workflow. Returns the lineage file."""
    paths = paths or WorkspacePaths.for_process()
    graph = load_workflow(workflow_id, paths)
    issues = run_issues(graph)
    stamp = run_stamp(graph, stamp)
    launches = node_launches(graph, workflow_id, stamp)
    if not issues:
        plan, issues = preflight(graph, launches, paths=paths)
    if issues:
        raise ValueError(f"Workflow '{workflow_id}' cannot run:\n  " + "\n  ".join(issues))

    group, folder = run_folder(workflow_id, stamp)
    results = {nid: f"{group}/{folder}/{nid}" for nid in launches}
    selection_seed = random.SystemRandom().randrange(2**32)
    rng = random.Random(selection_seed)
    lineage = Lineage(paths, workflow_id, stamp, graph, launches, selection_seed)
    levels = graph.levels()
    print(f"\n{'=' * 60}\n  WORKFLOW: {workflow_id}" + (f" ({stamp})" if stamp else ""))
    if graph.description:
        print(f"  {graph.description}")
    print(f"  Execution order: {levels}\n  Lineage: {lineage.path}\n{'=' * 60}\n", flush=True)

    node_runs: dict[str, list[LaunchRun]] = {}
    try:
        for level, node_ids in enumerate(levels):
            print(f"--- Workflow level {level}: {node_ids} ---", flush=True)
            for node_id in node_ids:
                node = graph.nodes[node_id]
                lineage.node(node_id, status="running", started=_now())
                if isinstance(node, ExperimentNode):
                    args = [*launches[node_id], *bind_inputs(graph, node_id, node_runs, plan, rng, lineage,
                                                             paths=paths, group=group, folder=folder)]
                    lineage.node(node_id, args=args[1:])
                    print(f"  [{node_id}] {node.experiment}", flush=True)
                    _run_experiment_node(node_id, args, context)
                    node_runs[node_id] = launch_runs(paths, group, f"{folder}/{node_id}")
                    lineage.node(node_id, runs=[run.record(paths) for run in node_runs[node_id]])
                    if not any(run.status == "completed" for run in node_runs[node_id]):
                        raise RuntimeError(f"Node '{node_id}' finished without a completed run")
                    lineage.node(node_id, status="completed", finished=_now())
                else:
                    figure = write_figure(paths, graph, node, plan.figures[node_id], f"{group}/{folder}",
                                          node_runs, results)
                    lineage.node(node_id, status="completed", finished=_now(),
                                 figure=workspace_relative(figure, paths))
                    print(f"  [{node_id}] Discussion figure: {figure}", flush=True)
    except BaseException as exc:
        failed = next((nid for nid, n in lineage.record["nodes"].items() if n["status"] == "running"), None)
        if failed:
            lineage.node(failed, status="failed", error=str(exc), finished=_now())
        lineage.finish("failed")
        raise
    lineage.finish("completed")
    print(f"\nWorkflow '{workflow_id}' complete. Lineage: {lineage.path}")
    return Path(lineage.path)


def _run_experiment_node(node_id: str, args: list[str], context: dict) -> None:
    """Run one experiment node as a nested ``run_pipeline.py`` launch."""
    import subprocess
    import sys

    if not context.get("is_interactive", True):
        raise RuntimeError(f"Node '{node_id}': running workflow nodes on a scheduler is not available yet")
    # The child inherits this process's workspace; the launcher comes from the application.
    launcher = WorkspacePaths.for_process().application / "run_pipeline.py"
    cmd = [sys.executable, "-u", str(launcher), *args]
    print(f"    CMD: {' '.join(cmd)}", flush=True)
    result = subprocess.run(cmd)
    if result.returncode != 0:
        raise RuntimeError(f"Node '{node_id}' exited with code {result.returncode}; its dependents did not run")
