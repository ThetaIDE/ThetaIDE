"""Paradigm loader: resolves paradigm YAML definitions to concrete component classes.

Components register themselves with @register_component("ClassName").
Paradigm YAML files declare runner/data_module/eval_protocol by class name string.
The loader resolves those strings to actual classes at runtime.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Type

# ---------------------------------------------------------------------------
# Component registry
# ---------------------------------------------------------------------------

_COMPONENT_REGISTRY: dict[str, Type[Any]] = {}
# Theta's own components and the module of ``paradigm_impls/base`` that registers each. Only the module of a
# component in use is imported: most of them load Torch and Lightning, which takes seconds.
BUILTIN_COMPONENTS = {
    "OnlineRLRunner": "runners", "OfflineRLRunner": "runners",
    "SupervisedRunner": "runners", "UnsupervisedRunner": "runners",
    "SimulatorDataModule": "online_rl", "EpisodicRewardEvalProtocol": "online_rl",
    "RLReplayBufferDataModule": "offline_rl", "OfflineRLEvalProtocol": "offline_rl",
    "SupervisedDataModule": "supervised", "CrossValidationDataModule": "supervised",
    "ClassificationEvalProtocol": "supervised",
    "UnsupervisedDataModule": "unsupervised", "ReconstructionEvalProtocol": "unsupervised",
    "TabularNpzDataModule": "tabular", "SupervisedNpzDataModule": "tabular",
}


def register_component(*names: str):
    """Class decorator to register a component class under one or more names.

    Usage::

        @register_component("OfflineRLRunner")
        class OfflineRLRunner(BaseParadigmRunner):
            ...
    """

    def decorator(cls):
        for name in names:
            _COMPONENT_REGISTRY[name] = cls
        return cls

    return decorator


def get_component(name: str | None, *, paths=None) -> Type[Any] | None:
    """Return a registered component class by name, or None if name is None/empty.

    Raises KeyError if name is provided but not found.
    """
    if not name:
        return None
    from src.app.core.provider_loader import resolve_provider
    for kind in ('component','datamodule','evaluator'):
        selected = resolve_provider(kind, name, paths=paths)
        if selected is not None: return selected
    if name in BUILTIN_COMPONENTS:
        importlib.import_module(f"src.app.core.paradigm_impls.base.{BUILTIN_COMPONENTS[name]}")
    if name not in _COMPONENT_REGISTRY or not _COMPONENT_REGISTRY[name].__module__.startswith("src.app."):
        raise KeyError(f"Component '{name}' is not registered. Registered components: "
                       f"{sorted({*BUILTIN_COMPONENTS, *_COMPONENT_REGISTRY})}.")
    return _COMPONENT_REGISTRY[name]


def _check_component(name: str | None, paths) -> None:
    """Raise unless component ``name`` exists. One from a package the user writes is loaded too, so errors in
    its code surface during validation; an installed package's and Theta's own load when first used."""
    if not name:
        return
    from src.app.core.provider_loader import find_provider
    found = next(filter(None, (find_provider(kind, name, paths) for kind in ("component", "datamodule", "evaluator"))), None)
    if found[0].origin == "user" if found else name not in BUILTIN_COMPONENTS:
        get_component(name, paths=paths)


# ---------------------------------------------------------------------------
# ParadigmDefinition dataclass
# ---------------------------------------------------------------------------


@dataclass
class ParadigmDefinition:
    """Paradigm definition with its runner class; the data module and evaluation classes load when first used."""

    name: str
    type: str  # 'base' or 'meta'
    description: str = ""
    runner_cls: Type[Any] | None = None
    data_module: str | None = None
    eval_protocol: str | None = None
    default_callback_names: list[str] = field(default_factory=list)
    raw: dict = field(default_factory=dict)  # full raw YAML for access to extra keys
    paths: Any = None

    @cached_property
    def data_module_cls(self) -> Type[Any] | None:
        return get_component(self.data_module, paths=self.paths)

    @cached_property
    def eval_protocol_cls(self) -> Type[Any] | None:
        return get_component(self.eval_protocol, paths=self.paths)


def load_paradigm_definition(paradigm_name: str, *, paths=None) -> ParadigmDefinition:
    """Load a paradigm YAML and resolve class names to concrete implementations.

    Args:
        paradigm_name: Name of the paradigm (e.g. 'supervised', 'offline_rl').

    Returns:
        A ParadigmDefinition whose components all exist (see ``_check_component``).

    Raises:
        ConfigurationError if the paradigm is not found.
        KeyError if a declared component class is not registered.
    """
    from src.app.pipeline.validation import load_paradigm

    raw = load_paradigm(paradigm_name, paths=paths)

    runner = get_component(raw.get("runner"), paths=paths)
    version = getattr(runner, "execution_contract", None)
    if runner is not None and not runner.__module__.startswith("src.app."):
        version = runner.__dict__.get("execution_contract")
    if runner is None or version != 1:
        raise ValueError(f"Paradigm {paradigm_name!r} requires a registered execution-contract-v1 runner; got {raw.get('runner')!r}")
    definition = ParadigmDefinition(
        name=paradigm_name,
        type=raw.get("type", "base"),
        description=raw.get("description", ""),
        runner_cls=runner,
        data_module=raw.get("data_module") or raw.get("default_data_module"),
        eval_protocol=raw.get("eval_protocol"),
        default_callback_names=raw.get("default_callbacks") or [],
        raw=raw,
        paths=paths,
    )
    _check_component(definition.data_module, paths)
    _check_component(definition.eval_protocol, paths)
    return definition
