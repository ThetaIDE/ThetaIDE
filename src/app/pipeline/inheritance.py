"""What an experiment file inherits, composed by the same Hydra session that launches it.

The interface shows a file's own settings over these values. It never works out inheritance itself:
parents can be nested, and the selected environment and site profiles contribute settings too.
"""
from __future__ import annotations

import tempfile
import threading
from collections import OrderedDict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from src.app.config_resolution import recording
from src.app.core.provider_discovery import provider_discovery_snapshot
from src.app.workspace import WorkspacePaths

# These name the file being composed; they are not settings it inherits.
_IDENTITY = ("hydra", "experiment_name", "experiment_id", "group")


@dataclass(frozen=True)
class Inheritance:
    values: dict[str, Any] = field(default_factory=dict)
    """Settings from the file's parents and selected profiles, with ``${...}`` references unresolved."""
    sources: dict[tuple[str, ...], str] = field(default_factory=dict)
    """The config file that set each value, such as ``experiment/<group>/_base.yaml``."""
    selections: dict[str, str] = field(default_factory=dict)
    """The profile of each config group, such as ``env``, when the file does not select one itself."""
    error: str = ""
    """Why part of it could not be composed, such as a selected component that is not installed."""

    def resolved(self, own: Mapping[str, Any]) -> dict[str, Any]:
        """The values with references resolved as they are when the file holds ``own`` settings."""
        references = [path for path, value in leaves(self.values) if isinstance(value, str) and "${" in value]
        if not references:
            return self.values
        from omegaconf import OmegaConf
        from omegaconf.errors import OmegaConfBaseException

        from src.app.pipeline.config import deep_merge
        composed = OmegaConf.create(deep_merge(self.values, {k: v for k, v in own.items() if k != "defaults"}))
        changes: dict[str, Any] = {}
        for path in references:
            node: Any = composed
            try:
                for key in path:
                    node = node[key]
            except (OmegaConfBaseException, KeyError, TypeError):
                continue  # it refers to something only a launch provides
            target = changes
            for key in path[:-1]:
                target = target.setdefault(key, {})
            target[path[-1]] = OmegaConf.to_container(node) if OmegaConf.is_config(node) else node
        return deep_merge(self.values, changes)


_CACHE: OrderedDict[tuple, tuple[tuple, Inheritance]] = OrderedDict()
_CACHE_SIZE = 64
_CACHE_LOCK = threading.Lock()


def inherited_config(relative: str | Path, defaults: Any, *, workspace: WorkspacePaths) -> Inheritance:
    """What ``experiment/<name>.yaml`` inherits with this ``defaults`` list. Never raises; see ``error``.

    Results are cached until a file they were composed from changes, and shared: do not change them.
    """
    selector = Path(relative).with_suffix("").as_posix().removeprefix("experiment/")
    key = (workspace, selector, repr(defaults))
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached and cached[0] == _stamps(path for path, _ in cached[0]):
            _CACHE.move_to_end(key)
            return cached[1]
    files: set[Path] = set()
    with provider_discovery_snapshot():
        result = _inherit(selector, defaults, workspace, files)
    if not result.error:  # installing what was missing changes none of the files read
        with _CACHE_LOCK:
            _CACHE[key] = (_stamps(files), result)
            while len(_CACHE) > _CACHE_SIZE:
                _CACHE.popitem(last=False)
    return result


def leaves(value: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], Any]]:
    """``(path, value)`` for everything in a mapping that is not itself a mapping with entries."""
    if isinstance(value, Mapping) and value:
        for key, child in value.items():
            yield from leaves(child, (*path, key))
    elif path:
        yield path, value


def _stamps(files) -> tuple:
    def stamp(path):
        try:
            found = path.stat()
        except OSError:
            return None
        return found.st_mtime_ns, found.st_size
    return tuple((path, stamp(path)) for path in sorted(files))


def _inherit(selector, defaults, workspace, files) -> Inheritance:
    entries = list(defaults) if isinstance(defaults, list) else []
    parents = [entry for entry in entries if not _is_selection(entry)]
    if len(parents) == len(entries):
        return _compose_available(selector, parents, workspace, files)
    unselected = _compose_available(selector, parents, workspace, files, choices_only=True)
    result = _compose_available(selector, entries, workspace, files)
    if not result.values:  # the file's own selections are unusable: show what its parents give it
        result = replace(_compose_available(selector, parents, workspace, files), error=result.error)
    return replace(result, selections=unselected.selections, error=result.error or unselected.error)


def _is_selection(entry) -> bool:
    return isinstance(entry, dict) and any(str(key).startswith("override ") for key in entry)


def _compose_available(selector, defaults, workspace, files, *, choices_only=False) -> Inheritance:
    """Compose, leaving out each selected profile that is not available. Reports the first one."""
    from hydra.errors import MissingConfigException

    missing: dict[str, str] = {}
    error = ""
    while True:
        try:
            values, sources, choices = _compose(selector, defaults, workspace, files, [f"{g}=null" for g in missing],
                                                choices_only=choices_only)
            return Inheritance(values, sources, {**choices, **missing}, error)
        except MissingConfigException as exc:
            error = error or _reason(exc)
            group, _, name = (exc.missing_cfg_file or "").partition("/")
            if not name or group in missing or group == "experiment":
                return Inheritance(error=error)
            missing[group] = name
        except Exception as exc:
            return Inheritance(selections=missing, error=error or _reason(exc))


def _reason(exc) -> str:
    """Hydra's message without the list of search paths, which are internal here."""
    return str(exc).split("Config search path", 1)[0].strip() or type(exc).__name__


def _compose(selector, defaults, workspace, files, overrides, *, choices_only):
    import yaml
    from hydra import compose
    from hydra._internal.config_repository import CachingConfigRepository
    from hydra.core.global_hydra import GlobalHydra
    from hydra.types import RunMode
    from omegaconf import OmegaConf

    from src.app.config_resolution import group_defaults_candidates, internal_config
    from src.app.pipeline.compose import hydra_session

    cfg, loaded = None, []
    # A folder holding only this file, searched before the workspace's configs.
    with tempfile.TemporaryDirectory(prefix="theta-inherit-") as directory:
        root = Path(directory).resolve()
        draft = root / "experiment" / f"{selector}.yaml"
        draft.parent.mkdir(parents=True)
        draft.write_text("# @package _global_\n" + (yaml.safe_dump({"defaults": defaults}) if defaults else ""),
                         encoding="utf-8")
        overrides = [f"+experiment={selector}", *overrides]
        with recording() as resolved, hydra_session(workspace, root, overrides) as overrides:
            try:
                loader = GlobalHydra.instance().config_loader()
                order = loader.compute_defaults_list("config", overrides, RunMode.RUN)
                if not choices_only:
                    cfg = compose(config_name="config", overrides=overrides, return_hydra_config=True)
                    repository = CachingConfigRepository(loader.repository)
                    loaded = [(f"{internal_config(entry.config_path) or entry.config_path}.yaml",
                               loader._load_single_config(entry, repository).config) for entry in order.defaults]
            finally:
                files.update(item.file for item in resolved if root not in item.file.parents)
                # Group defaults added later to one of the file's folders change what it inherits.
                files.update(workspace.config / candidate for candidate in group_defaults_candidates(f"experiment/{selector}"))

    choices = {group: name for group, name in order.overrides.known_choices.items()
               if isinstance(name, str) and not group.startswith("hydra") and group != "experiment"}
    values = OmegaConf.to_container(cfg, resolve=False) if cfg is not None else {}
    sources = {}
    for name, config in loaded:  # in merge order, so the last file to set a value is its source
        for path, _ in leaves(OmegaConf.to_container(config, resolve=False)):
            sources[path] = name
    for name in _IDENTITY:
        values.pop(name, None)
    return values, {path: name for path, name in sources.items() if path[0] not in _IDENTITY}, choices
