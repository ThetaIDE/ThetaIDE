"""The workflow document: experiment nodes, plot nodes and the connections between them.

A workflow lives in ``config/workflow/<group>/<name>.yaml``; its path is its identity::

    description: DQN trains online; CQL learns offline from its experience.
    timestamp: true            # one stamp folder per run (default)
    params: {eval_episodes: 10}  # applied to every experiment node
    nodes:
      online:  {experiment: Examples/Online}
      offline: {experiment: Examples/Offline}
      compare: {plot: convergence, params: {metric: eval/reward, x_quantity: transitions}}
    connections:
      - {id: experience, from: online.dataset, to: offline.dataset_path, runs: paired}
      - {from: [online.metrics, offline.metrics], to: compare.sources}

Ports are not authored. An experiment node's outputs and inputs are derived from its
components' declarations when the workflow is checked (``ports.py``); this module checks only
the document's structure. A ``from`` endpoint is ``node.port`` or ``node.method.port``; a ``to``
endpoint is ``node.<configuration key>``. Parsing rejects anything it does not understand.

A connection defines what transfers between its nodes. Besides ``from``, ``to`` and an optional
``id`` (its name), its keys are settings declared once in ``connection_schema``: the schema the
check below and the Workflows panel's connection box both use.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

RUN_SELECTIONS = ("paired", "random", "best")
# The settings of a connection into an experiment node: which upstream runs it carries.
EXPERIMENT_CONNECTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "runs": {"type": "string", "enum": list(RUN_SELECTIONS), "default": "paired", "title": "Runs",
                 "description": "Which upstream runs feed this input. paired: the downstream node trains once per "
                                "upstream run, with the same seed. random: once, on one upstream run picked at "
                                "random. best: once, on the upstream run with the best final metric."},
        "metric": {"type": "string", "minLength": 1, "title": "Metric",
                   "description": "With runs: best, the metric whose final value ranks the upstream runs."},
        "mode": {"type": "string", "enum": ["max", "min"], "title": "Mode",
                 "description": "With runs: best, whether the highest (max, the default) or lowest value wins."},
    },
}
# A plot input reads every run of its sources; it has no settings yet.
PLOT_CONNECTION_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}}
NODE_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_DOCUMENT_KEYS = {"description", "timestamp", "params", "nodes", "connections"}
_COMMON_NODE_KEYS = {"label", "pos"}
_EXPERIMENT_KEYS = _COMMON_NODE_KEYS | {"experiment", "overrides"}
_PLOT_KEYS = _COMMON_NODE_KEYS | {"plot", "params"}
_CONNECTION_KEYS = {"id", "from", "to"}


@dataclass
class ExperimentNode:
    """Runs an experiment from the Experiments panel; ``overrides`` are its own Hydra overrides."""

    id: str
    experiment: str
    overrides: list[str] = field(default_factory=list)
    label: str = ""
    pos: tuple[float, float] = (0.0, 0.0)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"experiment": self.experiment}
        if self.overrides:
            data["overrides"] = list(self.overrides)
        return _common(self, data)


@dataclass
class PlotNode:
    """Builds one Discussion figure from the runs of the experiment nodes connected to it."""

    id: str
    plot: str
    params: dict[str, Any] = field(default_factory=dict)
    label: str = ""
    pos: tuple[float, float] = (0.0, 0.0)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"plot": self.plot}
        if self.params:
            data["params"] = dict(self.params)
        return _common(self, data)


def _common(node: Any, data: dict[str, Any]) -> dict[str, Any]:
    if node.label:
        data["label"] = node.label
    data["pos"] = [round(float(node.pos[0]), 1), round(float(node.pos[1]), 1)]
    return data


@dataclass(frozen=True)
class Source:
    """A connection's upstream endpoint: a node's output port, optionally narrowed to one method."""

    node: str
    port: str
    method: str | None = None

    def __str__(self):
        return ".".join(part for part in (self.node, self.method, self.port) if part)


@dataclass(frozen=True)
class Target:
    """A connection's downstream endpoint: a configuration key of an experiment node, or a plot's sources."""

    node: str
    key: str

    def __str__(self):
        return f"{self.node}.{self.key}"


@dataclass
class Connection:
    sources: tuple[Source, ...]
    target: Target
    id: str | None = None
    settings: dict[str, Any] = field(default_factory=dict)  # explicit values; the schema has the defaults

    @property
    def runs(self) -> str:
        return str(self.settings.get("runs", "paired"))

    @property
    def metric(self) -> str | None:
        return self.settings.get("metric")

    @property
    def mode(self) -> str:
        return str(self.settings.get("mode", "max"))

    @property
    def title(self) -> str:
        """Its name: the id, or ``sources ⇒ target``."""
        return self.id or f"{', '.join(map(str, self.sources))} ⇒ {self.target}"

    def to_dict(self) -> dict[str, Any]:
        sources = [str(s) for s in self.sources]
        data: dict[str, Any] = {"id": self.id} if self.id else {}
        data.update({"from": sources[0] if len(sources) == 1 else sources, "to": str(self.target)})
        data.update(self.settings)
        return data


def connection_schema(graph: WorkflowGraph, connection: Connection) -> dict[str, Any]:
    """The settings schema of ``connection``, by what its target node is."""
    return (PLOT_CONNECTION_SCHEMA if isinstance(graph.nodes.get(connection.target.node), PlotNode)
            else EXPERIMENT_CONNECTION_SCHEMA)


def settings_problems(schema: dict[str, Any], settings: dict[str, Any]) -> list[str]:
    """Why ``settings`` are invalid under ``schema``: unknown keys, bad values, and the ``best`` rule."""
    import jsonschema
    properties = schema.get("properties") or {}
    if unknown := sorted(set(settings) - set(properties)):
        return [f"unknown settings {', '.join(map(str, unknown))}" if properties
                else f"this connection has no settings yet (got {', '.join(map(str, unknown))})"]
    try:
        jsonschema.validate(settings, {**schema, "additionalProperties": False})
    except jsonschema.ValidationError as exc:
        where = ".".join(str(p) for p in exc.absolute_path)
        return [f"{where}: {exc.message}" if where else exc.message]
    runs = settings.get("runs", "paired")
    if runs == "best" and not settings.get("metric"):
        return ["runs: best needs a metric"]
    if runs != "best" and (extra := [key for key in ("metric", "mode") if key in settings]):
        return [f"{' and '.join(extra)} only appl{'y' if len(extra) > 1 else 'ies'} with runs: best"]
    return []


@dataclass
class WorkflowGraph:
    description: str = ""
    timestamp: bool = True
    params: dict[str, Any] = field(default_factory=dict)
    nodes: dict[str, ExperimentNode | PlotNode] = field(default_factory=dict)
    connections: list[Connection] = field(default_factory=list)

    def experiment_nodes(self) -> dict[str, ExperimentNode]:
        return {nid: n for nid, n in self.nodes.items() if isinstance(n, ExperimentNode)}

    def plot_nodes(self) -> dict[str, PlotNode]:
        return {nid: n for nid, n in self.nodes.items() if isinstance(n, PlotNode)}

    def inputs(self, node_id: str) -> list[Connection]:
        return [c for c in self.connections if c.target.node == node_id]

    def upstream(self, node_id: str) -> set[str]:
        return {s.node for c in self.inputs(node_id) for s in c.sources}

    def levels(self) -> list[list[str]]:
        """Node ids grouped by dependency depth; a node runs after every node it reads from."""
        remaining = {nid: self.upstream(nid) for nid in self.nodes}
        levels = []
        while remaining:
            ready = sorted(nid for nid, deps in remaining.items() if not deps & remaining.keys())
            if not ready:
                raise ValueError(f"Connections form a cycle among {', '.join(sorted(remaining))}")
            levels.append(ready)
            for nid in ready:
                del remaining[nid]
        return levels

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.description:
            data["description"] = self.description
        data["timestamp"] = self.timestamp
        if self.params:
            data["params"] = dict(self.params)
        data["nodes"] = {nid: n.to_dict() for nid, n in self.nodes.items()}
        data["connections"] = [c.to_dict() for c in self.connections]
        return data

    def to_yaml(self) -> str:
        return str(yaml.safe_dump(self.to_dict(), sort_keys=False, allow_unicode=True))

    def save_yaml(self, path: Path | str) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_yaml(), encoding="utf-8")

    @classmethod
    def load_yaml(cls, path: Path | str) -> WorkflowGraph:
        try:
            return cls.from_dict(yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {})
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc

    @classmethod
    def from_dict(cls, data: Any) -> WorkflowGraph:
        """Parse a document, raising ValueError that lists every structural problem."""
        problems: list[str] = []
        if not isinstance(data, dict):
            raise ValueError("A workflow must be a mapping")
        if unknown := sorted(set(data) - _DOCUMENT_KEYS):
            problems.append(f"Unknown workflow keys: {', '.join(map(str, unknown))}")
        graph = cls(description=str(data.get("description") or ""))
        graph.timestamp = data.get("timestamp", True)
        if not isinstance(graph.timestamp, bool):
            problems.append("'timestamp' must be true or false")
        params = data.get("params") or {}
        if not isinstance(params, dict):
            problems.append("'params' must be a mapping of configuration keys to values")
        else:
            graph.params = dict(params)
        nodes = data.get("nodes") or {}
        if not isinstance(nodes, dict):
            problems.append("'nodes' must map node ids to nodes")
            nodes = {}
        for node_id, spec in nodes.items():
            node = _parse_node(str(node_id), spec, problems)
            if node is not None:
                graph.nodes[node.id] = node
        connections = data.get("connections") or []
        if not isinstance(connections, list):
            problems.append("'connections' must be a list")
            connections = []
        for index, spec in enumerate(connections):
            connection = _parse_connection(index, spec, graph, problems)
            if connection is not None:
                graph.connections.append(connection)
        if not problems:
            try:
                graph.levels()
            except ValueError as exc:
                problems.append(str(exc))
        if problems:
            raise ValueError("Invalid workflow:\n  " + "\n  ".join(problems))
        return graph


def _parse_pos(spec, problems, owner):
    pos = spec.get("pos", [0.0, 0.0])
    if (not isinstance(pos, (list, tuple)) or len(pos) != 2
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in pos)):
        problems.append(f"{owner}: 'pos' must be [x, y]")
        return (0.0, 0.0)
    return (float(pos[0]), float(pos[1]))


def _parse_node(node_id, spec, problems):
    owner = f"Node '{node_id}'"
    if not NODE_ID.fullmatch(node_id):
        problems.append(f"{owner}: ids use letters, digits, '_' and '-', and start with a letter or '_'")
        return None
    if not isinstance(spec, dict):
        problems.append(f"{owner} must be a mapping")
        return None
    kinds = [key for key in ("experiment", "plot") if key in spec]
    if len(kinds) != 1:
        problems.append(f"{owner} needs exactly one of 'experiment' or 'plot'")
        return None
    allowed = _EXPERIMENT_KEYS if kinds == ["experiment"] else _PLOT_KEYS
    if unknown := sorted(set(spec) - allowed):
        problems.append(f"{owner}: unknown keys {', '.join(map(str, unknown))}")
    label = spec.get("label") or ""
    if not isinstance(label, str):
        problems.append(f"{owner}: 'label' must be text")
        label = ""
    pos = _parse_pos(spec, problems, owner)
    if kinds == ["experiment"]:
        experiment = spec["experiment"]
        if not isinstance(experiment, str) or not experiment.strip():
            problems.append(f"{owner}: 'experiment' must name an experiment, such as 'Group/Name'")
            return None
        overrides = spec.get("overrides") or []
        if not isinstance(overrides, list) or any(not isinstance(o, str) or "=" not in o for o in overrides):
            problems.append(f"{owner}: 'overrides' must be a list of key=value overrides")
            overrides = []
        return ExperimentNode(node_id, experiment.strip(), list(overrides), label, pos)
    plot = spec["plot"]
    if not isinstance(plot, str) or not plot.strip():
        problems.append(f"{owner}: 'plot' must name a plot component, such as 'convergence'")
        return None
    params = spec.get("params") or {}
    if not isinstance(params, dict):
        problems.append(f"{owner}: 'params' must be a mapping")
        params = {}
    return PlotNode(node_id, plot.strip(), dict(params), label, pos)


def _parse_source(text, graph, owner, problems) -> Source | None:
    parts = str(text).split(".") if isinstance(text, str) else []
    if len(parts) not in (2, 3) or not all(parts):
        problems.append(f"{owner}: 'from' endpoint {text!r} must be node.port or node.method.port")
        return None
    node = graph.nodes.get(parts[0])
    if node is None:
        problems.append(f"{owner}: no node '{parts[0]}'")
        return None
    if not isinstance(node, ExperimentNode):
        problems.append(f"{owner}: '{parts[0]}' is a plot node; only experiment nodes have outputs")
        return None
    return Source(parts[0], parts[-1], parts[1] if len(parts) == 3 else None)


def _parse_connection(index, spec, graph, problems) -> Connection | None:
    owner = f"Connection {index + 1}"
    if not isinstance(spec, dict):
        problems.append(f"{owner} must be a mapping with 'from' and 'to'")
        return None
    if "from" not in spec or "to" not in spec:
        problems.append(f"{owner} needs 'from' and 'to'")
        return None
    connection_id = spec.get("id")
    if connection_id is not None:
        if not isinstance(connection_id, str) or not NODE_ID.fullmatch(connection_id):
            problems.append(f"{owner}: 'id' must start with a letter or underscore and use letters, digits, _ or -")
            connection_id = None
        elif any(c.id == connection_id for c in graph.connections):
            problems.append(f"{owner}: id '{connection_id}' is already used")
        else:
            owner = f"Connection '{connection_id}'"
    raw_sources = spec["from"] if isinstance(spec["from"], list) else [spec["from"]]
    parsed = [_parse_source(text, graph, owner, problems) for text in raw_sources]
    target_text = spec["to"]
    node_id, _, key = target_text.partition(".") if isinstance(target_text, str) else ("", "", "")
    if not node_id or not key:
        problems.append(f"{owner}: 'to' endpoint {target_text!r} must be node.key")
        return None
    target_node = graph.nodes.get(node_id)
    if target_node is None:
        problems.append(f"{owner}: no node '{node_id}'")
        return None
    if None in parsed or not parsed:
        if not parsed:
            problems.append(f"{owner}: 'from' is empty")
        return None
    sources = [s for s in parsed if s is not None]
    settings = {k: v for k, v in spec.items() if k not in _CONNECTION_KEYS}
    if isinstance(target_node, PlotNode):
        schema = PLOT_CONNECTION_SCHEMA
        if any(s.port != "metrics" for s in sources):
            problems.append(f"{owner}: a plot node reads metrics outputs (node.metrics)")
    else:
        schema = EXPERIMENT_CONNECTION_SCHEMA
        if len(sources) != 1:
            problems.append(f"{owner}: an experiment input takes one 'from' endpoint")
    problems.extend(f"{owner}: {problem}" for problem in settings_problems(schema, settings))
    if any(s.node == node_id for s in sources):
        problems.append(f"{owner}: a node cannot read its own outputs")
    target = Target(node_id, key)
    if any(c.target == target for c in graph.connections):
        problems.append(f"{owner}: '{target}' is already connected")
    return Connection(tuple(s for s in sources if s), target, connection_id, settings)
