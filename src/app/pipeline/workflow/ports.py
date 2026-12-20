"""An experiment node's ports, derived from what its selected components declare.

Outputs are predicted before any run exists from each method's algorithm
``execution_features``: ``metrics`` always, ``checkpoint`` when it declares
``checkpoint_formats``, and ``dataset`` when the experiment saves one and it declares
``dataset_formats``. Inputs are the configuration keys its ``accepts`` declares, with the
formats it reads there. The workflow never names a component.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, cast

METRICS = "metrics"


@dataclass(frozen=True)
class MethodPorts:
    outputs: dict[str, tuple[str, ...]]
    inputs: dict[str, tuple[str, ...]]


def method_ports(cfg, *, paths) -> dict[str, MethodPorts]:
    """Each enabled method's ports in a composed experiment."""
    from src.app.core.execution import algorithm_selection
    from src.app.core.execution_features import selected_features
    from src.app.pipeline.config import parse_methods_dict

    ports = {}
    for name, method in parse_methods_dict(cfg, paths=paths).items():
        effective = dict(cfg.items())
        effective.update(method)
        _, selected = algorithm_selection(effective, paths=paths)
        features = selected_features(selected)
        outputs: dict[str, tuple[str, ...]] = {METRICS: ()}
        if features.checkpoint_formats:
            outputs["checkpoint"] = features.checkpoint_formats
        if cfg.get("save_dataset") and features.dataset_formats:
            outputs["dataset"] = features.dataset_formats
        ports[name] = MethodPorts(outputs, dict(features.accepts))
    return ports


def common(mappings: list[dict[str, tuple[str, ...]]]) -> dict[str, tuple[str, ...]]:
    """Ports every method has, with the formats they all share (metrics carry no format)."""
    if not mappings:
        return {}
    keys = set(mappings[0]).intersection(*mappings[1:])
    result = {}
    for key in sorted(keys):
        formats = [f for f in mappings[0][key] if all(f in m[key] for m in mappings[1:])]
        if formats or key == METRICS:
            result[key] = tuple(formats)
    return result


@dataclass(frozen=True)
class NodePorts:
    """A node's ports as the diagram shows them, or why they could not be derived."""

    outputs: dict[str, tuple[str, ...]]
    inputs: dict[str, tuple[str, ...]]
    error: str | None = None
    # An experiment node's scalar settings (dotted keys, two levels), with their composed values.
    settings: dict = field(default_factory=dict)


def node_ports(graph, node_id: str, *, paths) -> NodePorts:
    """Derive one node's ports as the workflow would: an experiment node composed with the workflow's
    params and its overrides, or a plot node's data-source parameters."""
    from src.app.pipeline.workflow.document import ExperimentNode
    node = graph.nodes[node_id]
    try:
        if isinstance(node, ExperimentNode):
            from src.app.pipeline.compose import compose_experiment
            from src.app.pipeline.workflow.executor import param_overrides
            args = [*param_overrides(graph.params, "Workflow params"), *node.overrides]
            cfg = compose_experiment(node.experiment, args, workspace=paths).cfg
            ports = method_ports(cfg, paths=paths)
            return NodePorts(common([p.outputs for p in ports.values()]), common([p.inputs for p in ports.values()]),
                             settings=scalar_settings(cfg))
        from src.app.core.provider_catalog import get_catalog
        found = get_catalog(paths).resolve("plotter", node.plot)
        if found is None:
            return NodePorts({}, {}, f"No installed plot component provides {node.plot!r}")
        properties = (found[1].metadata.get("parameter_schema") or {}).get("properties") or {}
        return NodePorts({}, {key: (METRICS,) for key, prop in properties.items() if prop.get("x-theta-sources")})
    except Exception as exc:  # shown on the node; the workflow's preflight reports it in full
        return NodePorts({}, {}, str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__)


def can_connect(source_port: str, source_formats, target_is_plot: bool, target_formats) -> bool:
    """Whether an output port may feed an input: metrics feed plots; artifacts feed keys that read their format."""
    if target_is_plot:
        return source_port == METRICS
    return source_port != METRICS and any(f in target_formats for f in source_formats)


_NOT_SETTINGS = {"hydra", "methods", "site", "defaults"}


def scalar_settings(cfg) -> dict:
    """The composed experiment's scalar settings, top-level and one level down, as dotted keys."""
    from omegaconf import OmegaConf
    data = cast(dict[str, Any], OmegaConf.to_container(cfg, resolve=False))
    settings: dict[str, Any] = {}
    for key, value in data.items():
        if key in _NOT_SETTINGS or key.startswith("theta_"):
            continue
        if isinstance(value, dict):
            settings.update({f"{key}.{child}": leaf for child, leaf in value.items()
                             if isinstance(leaf, (bool, int, float, str)) or leaf is None})
        elif isinstance(value, (bool, int, float, str)) or value is None:
            settings[key] = value
    return dict(sorted(settings.items()))
