"""The settings a component accepts: what its manifest declares plus what its default profile sets.

A package that declares no schema is described by its default profile alone, so a setting
in neither is unknown. Component references (``x-theta-domain``) are checked against the
component they select.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from src.app.config_resolution import GROUP_KINDS
from src.app.core.provider_discovery import discovery_cached
from src.app.core.requirements import resolve
from src.app.verifier.language import COMPONENT_KEYS, selection_name, settings_of

from .problems import Problem, schema_errors

GROUPS = {kind: group for group, kind in GROUP_KINDS.items()}


@dataclass(frozen=True)
class Component:
    kind: str
    name: str
    package: str
    schema: dict
    """Closed: an object with declared settings takes no others."""
    values: dict
    """The effective profile: the defaults a selection's settings apply to."""
    experiment_settings: dict
    """Experiment-level settings the component reads, by name."""
    misdeclared: frozenset
    """(path, rule) where the package's own defaults break its schema: its error, not the experiment's."""


def infer(value) -> dict:
    """The type a default value implies; a setting can always be null."""
    if isinstance(value, bool):
        return {"type": ["boolean", "null"]}
    if isinstance(value, (int, float)):
        return {"type": ["number", "null"]}
    if isinstance(value, str):
        return {} if "${" in value else {"type": ["string", "null"]}
    if isinstance(value, (list, tuple)):
        return {"type": ["array", "null"]}
    if isinstance(value, dict) and value:
        return {"type": ["object", "null"], "properties": {str(k): infer(v) for k, v in value.items()}}
    return {}


def described_by(schema: dict, defaults: Any) -> dict:
    """`schema` plus the settings only `defaults` shows, closed to any other setting."""
    schema = dict(schema)
    if "x-theta-domain" in schema:
        schema.pop("properties", None)  # the selected component describes these
        return schema
    properties = dict(schema.get("properties") or {})
    if isinstance(defaults, dict):
        for key, value in defaults.items():
            properties.setdefault(str(key), infer(value))
    if properties:
        schema["properties"] = {key: described_by(node, defaults.get(key) if isinstance(defaults, dict) else None)
                                if isinstance(node, dict) else node for key, node in properties.items()}
        schema.setdefault("additionalProperties", False)
    return schema


def load_profile(path) -> dict:
    """A profile's own values, read as Hydra reads them."""
    from omegaconf import OmegaConf
    values = OmegaConf.to_container(OmegaConf.load(path), resolve=False)
    if not isinstance(values, dict):
        return {}
    values.pop("defaults", None)
    return values


def _default_profile(package, group):
    """The package's default profile of this group, as its manifest names it."""
    manifest = package.manifest
    names = [manifest.get("config_path"), *(manifest.get("config_paths") or [])]
    selector = next((n for n in names if isinstance(n, str) and n.startswith(f"{group}/")), None)
    source = (manifest.get("payload") or {}).get("configs", {}).get(selector) if selector else None
    return Path(package.root) / source if source else None


@discovery_cached
def component(kind: str, name: str, paths) -> Component | None:
    """The component a selection names, or None when nothing installed provides it."""
    group = GROUPS.get(kind, kind)
    resolver = paths.config_resolver()
    selector = f"{group}/{name}.yaml"
    owner, packaged = resolver.owner(selector)
    profile = resolver.resolve(selector)
    values = load_profile(profile.file) if profile else {}
    found = resolve(kind, name, values, paths)
    if profile is None and found is None:
        return None
    package, capability = found or (owner, None)
    metadata = capability.metadata if capability else {}
    declared = metadata.get("parameter_schema")
    if not isinstance(declared, dict):
        declared = (package.manifest.get("parameter_schema") or {}) if package else {}
    declared = (declared.get("x-theta-config-schemas") or {}).get(selector, declared)
    declared = {k: v for k, v in declared.items() if k != "x-theta-config-schemas"}
    Draft202012Validator.check_schema(declared)
    if packaged is None and profile is None and package is not None:
        packaged = _default_profile(package, group)  # a capability named directly, without a profile
    defaults = load_profile(packaged) if packaged is not None and packaged.is_file() else values
    schema = described_by({"type": "object", **declared}, defaults)
    for key in COMPONENT_KEYS:
        schema.setdefault("properties", {}).setdefault(key, {})
    schema.setdefault("additionalProperties", False)
    misdeclared = frozenset((path, rule) for path, rule, _ in schema_errors(defaults, schema) if rule != "required")
    return Component(kind, name, package.id if package else "", schema, values,
                     dict(metadata.get("experiment_settings") or {}), misdeclared)


def scheduler_settings(site, paths) -> dict:
    """The experiment-level settings the scheduler of `site` (a site's config) declares, by key."""
    name = site.get("scheduler") if isinstance(site, dict) else None
    found = component("scheduler", name, paths) if isinstance(name, str) and name else None
    return dict(found.experiment_settings) if found else {}


def uses_core_runner(agent: str, paths) -> bool:
    """Whether the core's Lightning runner trains this algorithm, or a method without one."""
    if not agent:
        return True
    found = component("algorithm", agent, paths)
    owner = resolve("algorithm", agent, found.values if found else {}, paths)
    return owner is not None and owner[1].metadata.get("backend") == "lightning"


def component_problems(kind, name, settings, path, paths, notices=None) -> list[Problem]:
    """What is wrong with the `settings` a config gives the component it selects at `path`."""
    from src.app.pipeline.config import deep_merge
    try:
        selected = component(kind, name, paths)
    except SchemaError as exc:
        return [Problem(f"component {name} declares an invalid parameter schema: {exc.message}.", path)]
    if selected is None:
        return []  # reported as a missing component
    effective = deep_merge(copy.deepcopy(selected.values), settings or {})
    problems = []
    for where, rule, message in schema_errors(effective, selected.schema):
        if (where, rule) in selected.misdeclared:
            if notices is not None:
                notice = f"Component {selected.package or name} declares '{'.'.join(where)}' wrongly: its own default breaks its schema."
                if notice not in notices:
                    notices.append(notice)
            continue
        if rule == "unknown":
            message = message.replace("unknown setting.", f"unknown setting. {selected.name} does not declare it.", 1)
        problems.append(Problem(message, (*path, *where)))
    for key, kind_below in references(selected.schema):
        value, chosen = effective.get(key), (settings or {}).get(key)
        below = selection_name(value)
        if isinstance(value, dict) and not below:
            message = f"names no {kind_below}: give it a 'name'."
            if isinstance(chosen, dict):
                problems.append(Problem(message, (*path, key)))
            elif notices is not None:
                notice = f"Component {selected.package or name} declares '{key}' wrongly: its default {message}"
                if notice not in notices:
                    notices.append(notice)
            continue
        if below != selection_name(selected.values.get(key)):
            value = chosen  # another component: the default one's settings do not apply to it
        if below and isinstance(value, dict):
            problems += component_problems(kind_below, below, settings_of(value), (*path, key), paths, notices)
    return problems


def references(schema):
    """(setting, component kind) of each setting that selects another component."""
    from src.app.core.provider_catalog import kind_name
    for key, node in (schema.get("properties") or {}).items():
        if isinstance(node, dict) and isinstance(node.get("x-theta-domain"), str):
            yield key, kind_name(node["x-theta-domain"])


def setting_schema(kind, name, where, settings, paths) -> tuple[dict | None, bool]:
    """(the schema of one setting, whether the component misdeclares it); None when it is unknown."""
    from src.app.pipeline.config import deep_merge
    selected = component(kind, name, paths)
    if selected is None:
        return {}, False
    node, effective = selected.schema, deep_merge(copy.deepcopy(selected.values), settings or {})
    for index, part in enumerate(where):
        if "x-theta-domain" in node:
            from src.app.core.provider_catalog import kind_name
            below = selection_name(effective)
            given = effective if isinstance(effective, dict) else {}
            return setting_schema(kind_name(node["x-theta-domain"]), below, where[index:], given, paths) if below else ({}, False)
        effective = effective.get(part) if isinstance(effective, dict) else None
        if part.isdigit() and "properties" not in node:
            node = node.get("items") or {}
        elif part in (node.get("properties") or {}):
            node = node["properties"][part]
        else:
            return (None if node.get("additionalProperties") is False else {}), False
        node = node if isinstance(node, dict) else {}
    return node, any(path == tuple(where) for path, _ in selected.misdeclared)


def loader_problems(config, method, paths, *, path=("data_module",), notices=None) -> list[Problem]:
    """The selected data module is installed and takes the settings it is given."""
    from src.app.core.data_loaders import SLOT, loader_selection
    from src.app.core.provider_catalog import get_catalog
    from src.app.core.provider_metadata import BUILTIN_SELECTORS
    selected, _ = loader_selection(config, SLOT, method, paths=paths)
    if selected is None or selected["name"] in BUILTIN_SELECTORS["datamodule"]:
        return []
    value = method.get(SLOT) if method is not None and SLOT in method else config.get(SLOT)
    name = next((n for n in (selection_name(value), selected["name"]) if n and component("datamodule", n, paths)), None)
    if name is None or get_catalog(paths).resolve("datamodule", selected["name"]) is None:
        return [Problem(f"Unknown {SLOT} provider '{selected['name']}'.", path)]
    return component_problems("datamodule", name, selected["params"], path, paths, notices)
