"""Source-aware configuration selection without importing provider code.

Native payload mappings are the authority for package profile ownership. User
overrides are whole profiles; their selected provider still owns the schema.
"""
from __future__ import annotations

import base64
import json
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from src.app.core.provider_catalog import DuplicateProvider, get_catalog, owner_selected
from src.app.core.provider_discovery import current_snapshot
from src.app.pipeline.exceptions import ConfigurationError
from src.app.workspace import EXPERIMENT_GROUP, WORKFLOW_GROUP, WorkspacePaths

# Group defaults: one file per experiment folder, at any depth. An experiment gets the group defaults
# of its own folder and of every folder above it, nearest last (so nearest wins), before its own
# defaults list and values. They apply once, for the experiment being composed: an experiment it
# inherits from contributes its own file only, so a parent never re-applies a farther folder's values
# over a nearer one's. A group defaults file itself gets those of the folders above it.
GROUP_DEFAULTS = "_base.yaml"
# Hydra's starting config. Only the core's copy is read: a workspace or package cannot replace it.
CORE_CONFIG = "config.yaml"
# Internal config paths the composer reads them through (see `experiment_config`).
_GROUP_DEFAULTS_PATH = "_theta_group_defaults"
_PARENT_PATH = "_theta_parent"


def core_choice(paths, group) -> str | None:
    """The option of a config group that the core config selects by default, as in ``site: local/default``."""
    import yaml
    data = yaml.safe_load((paths.framework_config / CORE_CONFIG).read_text(encoding="utf-8")) or {}
    for entry in data.get("defaults") or []:
        if isinstance(entry, dict):
            for key, value in entry.items():
                if str(key).removeprefix("optional ").strip() == group:
                    return value
    return None


def is_group_defaults(selector) -> bool:
    """Whether a config selector (``experiment/.../_base[.yaml]``) is a folder's group defaults."""
    path = Path(str(selector))
    return path.parts[:1] == ("experiment",) and path.name in (GROUP_DEFAULTS, Path(GROUP_DEFAULTS).stem)


def group_defaults_candidates(selector):
    """Where group defaults for the experiment file ``selector`` (``experiment/...``) can be, farthest
    folder first, whether or not they exist."""
    path = Path(str(selector))
    folders = [*reversed(path.parent.parents), path.parent][1:]  # experiment/ and every folder below it
    if path.stem == Path(GROUP_DEFAULTS).stem:
        folders = folders[:-1]
    return [(directory / GROUP_DEFAULTS).as_posix() for directory in folders]


def group_defaults_chain(resolver, selector):
    """The group defaults that apply to the experiment file ``selector``, farthest folder first."""
    return [candidate for candidate in group_defaults_candidates(selector) if resolver.resolve(candidate) is not None]


def internal_config(config_path):
    """The experiment-tree selector an internal composer path reads, or None for any other path."""
    head, _, rest = str(config_path).rstrip("/").partition("/")
    if head in (_GROUP_DEFAULTS_PATH, _PARENT_PATH):
        return "experiment/" + rest if rest else "experiment"
    return None


def experiment_config(resolver, config_path, config):
    """An experiment file's config as the composer reads it: what it inherits from read through the
    internal parent path and, for the file being composed (read as ``experiment/...``), its group
    defaults first. Naming a group defaults file or another underscore file in a defaults list is
    refused: group defaults apply on their own."""
    from omegaconf import OmegaConf
    head = str(config_path).partition("/")[0]
    selector = internal_config(config_path) or str(config_path)
    if head == _GROUP_DEFAULTS_PATH:
        return config
    defaults = list(config.get("defaults") or []) if hasattr(config, "get") else []
    entries = []
    for entry in defaults:
        if isinstance(entry, str) and entry.startswith("/experiment/"):
            target = entry[len("/experiment/"):]
            if Path(target.partition("@")[0]).name.startswith("_"):
                raise ValueError(f"{selector}: remove {entry!r} from defaults. A folder's {GROUP_DEFAULTS} applies "
                                 "to the experiments below it on its own, and other underscore files are not read.")
            if resolver.resolve("experiment/" + target.partition("@")[0]) is not None:  # else Hydra reports it
                entry = f"/{_PARENT_PATH}/{target}"
        entries.append(entry)
    chain = []
    name = Path(selector).name.removesuffix(".yaml")
    if head == "experiment" and (not name.startswith("_") or is_group_defaults(selector)):
        chain = [f"/{_GROUP_DEFAULTS_PATH}/" + found[len("experiment/"):].removesuffix(".yaml")
                 for found in group_defaults_chain(resolver, selector)]
    if chain and "_self_" not in entries:
        entries.append("_self_")
    if not chain and entries == defaults:
        return config
    config = OmegaConf.create(OmegaConf.to_container(config, resolve=False))
    config.defaults = [*chain, *entries]
    return config


GROUP_KINDS = {"agent": "algorithm", "model": "model", "env": "env", "data": "datamodule",
               "eval": "evaluator", "plot": "plotter", "site": "site", "tuner": "tuner"}
_COMPOSITION_SOURCE = ContextVar("theta_composition_source", default=None)
_RECORDING = ContextVar("theta_config_recording", default=None)


def shared_resolver(paths, config_root=None):
    """The resolver for a workspace. One discovery read shares it: building one maps every package profile,
    and Hydra alone rebuilds its sources several times per composition."""
    snapshot = current_snapshot()
    if snapshot is None:
        return ConfigResolver(paths, config_root=config_root)
    key = ("config_resolver", paths, str(config_root or paths.profiles))
    if key not in snapshot.values:
        snapshot.values[key] = ConfigResolver(paths, config_root=config_root)
    return snapshot.values[key]


@contextmanager
def configuration_context(paths, config_root=None):
    """Compose with the workspace's configs. Every composition (launch, worker, preview) enters it."""
    if paths.launch_config_snapshot() is None:
        # Browsing still works; only composing an experiment stops.
        if (paths.profiles / CORE_CONFIG).is_file():
            raise ConfigurationError(f"{paths.profiles / CORE_CONFIG} is Theta's own config; "
                                     f"move your defaults to {paths.relative(paths.experiments)}/{GROUP_DEFAULTS} and delete it.")
        for group, folder in ((EXPERIMENT_GROUP, paths.experiments), (WORKFLOW_GROUP, paths.workflows)):
            if (paths.profiles / group).exists():
                raise ConfigurationError(f"{paths.profiles / group} is not read: config group {group} lives in "
                                         f"{paths.relative(folder)}/. Move its contents there.")
    resolver = shared_resolver(paths, config_root)
    resolver.validate()
    token = _COMPOSITION_SOURCE.set(resolver.search_uri())
    try:
        yield resolver
    finally:
        _COMPOSITION_SOURCE.reset(token)


def composition_source():
    return _COMPOSITION_SOURCE.get()


@contextmanager
def recording():
    """Collect every configuration file resolved in this context, through Hydra or directly."""
    resolved = []
    token = _RECORDING.set(resolved)
    try:
        yield resolved
    finally:
        _RECORDING.reset(token)


def selector_path(relative):
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError("Config selector must be relative")
    if path.suffix not in (".yaml", ".yml"):
        path = Path(str(path) + ".yaml")
    return path


@contextmanager
def experiment_overlay(experiment: str, text: str):
    """A temporary config root containing just the experiment being previewed."""
    relative = selector_path(f"experiment/{experiment}.yaml")
    with tempfile.TemporaryDirectory(prefix="theta-config-preview-") as directory:
        root = Path(directory).resolve()
        file = root / relative
        file.parent.mkdir(parents=True)
        file.write_text(text, encoding="utf-8")
        yield root


@dataclass(frozen=True)
class ResolvedConfig:
    selector: str
    file: Path
    origin: str
    package: object | None = None
    overridden: bool = False

    @property
    def schema(self):
        if self.package is None:
            return {}
        schema = self.package.manifest.get("parameter_schema") or {}
        return schema.get("x-theta-config-schemas", {}).get(self.selector, schema)


class ConfigResolver:
    def __init__(self, paths: WorkspacePaths, *, config_root=None):
        self.paths = paths
        # A config root other than the workspace's own (a preview overlay, a detached copy) is laid out
        # by selector and is read first.
        self.config_root = Path(config_root) if config_root else paths.profiles
        overlay = (("", self.config_root),) if self.config_root != paths.profiles else ()
        self.user_trees = (*overlay, *paths.config_trees)
        self.catalog = get_catalog(paths)
        self.profiles = {}
        self._selectors = None
        for package in self.catalog.packages:
            for selector, source in package.manifest.get("payload", {}).get("configs", {}).items():
                self.profiles.setdefault(selector, []).append((package, package.resource(source)))

    def owner(self, relative):
        relative = selector_path(relative).as_posix()
        candidates = self.profiles.get(relative, [])
        group, _, name = relative.rpartition("/")
        kind = GROUP_KINDS.get(group.split("/", 1)[0])
        # Capability selection also selects profile/schema ownership. This is
        # deliberately the same catalog and override mechanism as execution.
        selected = self.catalog.resolve(kind, relative.split("/", 1)[1].rsplit(".", 1)[0]) if kind else None
        # Named site variants inherit their site's explicit provider ownership.
        if selected is None and kind == "site" and "/" in relative.split("/", 1)[1]:
            selected = self.catalog.resolve(kind, relative.split("/")[1])
        override = self.catalog.overrides.get("profile:" + relative)
        if selected:
            claimed = bool(candidates)
            candidates = [(p, file) for p, file in candidates if p is selected[0]]
            if override and not owner_selected(selected[0], override):
                raise DuplicateProvider(f"Profile {relative} ownership conflicts with selected {kind} provider {selected[0].id}")
            if not candidates:
                if claimed:
                    raise DuplicateProvider(f"Profile {relative} is not supplied by selected {kind} provider {selected[0].id}")
                return selected[0], None
        elif override:
            candidates = [(p, file) for p, file in candidates if owner_selected(p, override)]
            if not candidates:
                raise DuplicateProvider(f"Selected profile owner for {relative} is not installed or does not provide it")
        if len(candidates) > 1:
            raise DuplicateProvider(f"Ambiguous config profile {relative}: " + ", ".join(f"{p.id}@{p.root}" for p, _ in candidates))
        return candidates[0] if candidates else (None, None)

    def resolve(self, relative, *, required=False):
        result = self._resolve(relative, required=required)
        recorded = _RECORDING.get()
        if recorded is not None and result is not None:
            recorded.append(result)
        return result

    def _resolve(self, relative, *, required=False):
        relative = selector_path(relative).as_posix()
        if relative == CORE_CONFIG:
            return ResolvedConfig(relative, self.paths.framework_config / relative, "framework")
        package, source = self.owner(relative)
        for user in self._user_files(relative):
            if user.is_file():
                return ResolvedConfig(relative, user, "workspace", package, source is not None)
        if source is not None and source.is_file():
            return ResolvedConfig(relative, source, package.origin, package)
        fallback = self.paths.framework_config / relative
        if fallback.is_file():
            return ResolvedConfig(relative, fallback, "framework", package)
        if required:
            raise FileNotFoundError(f"Configuration profile {relative!r} is unavailable; install/select its provider or create a user override")
        return None

    def _user_files(self, relative):
        """Where the workspace's own copy of selector ``relative`` can be, first found wins."""
        for prefix, root in self.user_trees:
            if relative.startswith(prefix):
                file = root / relative[len(prefix):]
                if self._listed_under(prefix, root, file):
                    yield file

    def _listed_under(self, prefix, root, file):
        """Whether ``file`` belongs to the config folder ``root``. Of the live workspace, workflows are not
        experiments although their folder is among them, and the overrides hold neither group."""
        if prefix == EXPERIMENT_GROUP + "/":
            return not file.is_relative_to(self.paths.workflows)
        if not prefix and root == self.paths.profiles and self.paths.launch_config_snapshot() is None:
            return file.relative_to(root).parts[0] not in (EXPERIMENT_GROUP, WORKFLOW_GROUP)
        return True

    def _user_selectors(self):
        """Selectors of the workspace's own config files."""
        for prefix, root in self.user_trees:
            if not root.is_dir():
                continue
            for file in root.rglob("*"):
                if file.is_file() and file.suffix in (".yaml", ".yml"):
                    if self._listed_under(prefix, root, file):
                        yield prefix + file.relative_to(root).as_posix()

    def resolve_file(self, file):
        """Find the effective selector for a file using config roots and declared sources."""
        file = Path(file).resolve()
        candidates = {
            selector for selector, sources in self.profiles.items()
            if any(source == file for _, source in sources)
        }
        if file.suffix in (".yaml", ".yml"):
            for prefix, root in (*self.user_trees, ("", self.paths.framework_config)):
                root = root.resolve()
                if file.is_relative_to(root):
                    candidates.add(prefix + file.relative_to(root).as_posix())

        for selector in sorted(candidates):
            resolved = self.resolve(selector)
            if resolved is not None and resolved.file.resolve() == file:
                return resolved
        return None

    def invalidate_selectors(self):
        """Re-scan profile files on the next listing, after config files were added or removed."""
        self._selectors = None

    def selectors(self, group=""):
        prefix = group.rstrip("/") + "/" if group else ""
        if self._selectors is None:
            values = set(self.profiles)
            values.update(self._user_selectors())
            root = self.paths.framework_config
            if root.is_dir():
                values.update(file.relative_to(root).as_posix() for file in root.rglob("*")
                              if file.is_file() and file.suffix in (".yaml", ".yml"))
            self._selectors = sorted(values)
        return [name for name in self._selectors if name.startswith(prefix)]

    def validate(self):
        for relative in self.profiles:
            self.owner(relative)

    def search_uri(self):
        context = {"root": str(self.paths.root), "application": str(self.paths.application), "data_dir": str(self.paths.data_dir)}
        if self.config_root != self.paths.profiles:
            context["config_root"] = str(self.config_root)
        return "theta://" + base64.urlsafe_b64encode(json.dumps(context).encode()).decode().rstrip("=")


def resolver_from_uri(value):
    context = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    config_root = context.pop("config_root", None)
    return shared_resolver(WorkspacePaths(**context), config_root)


def register_results_resolver():
    """`${theta_results:}` is the results directory of the process's workspace (Hydra run and sweep dirs)."""
    from omegaconf import OmegaConf
    if not OmegaConf.has_resolver("theta_results"):
        OmegaConf.register_new_resolver("theta_results", lambda: str(WorkspacePaths.for_process().results))
