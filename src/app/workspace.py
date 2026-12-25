"""Authoritative storage policy. Distribution code and workspace content are separate."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
STORAGE_VERSION = 3
# The workspace layout: the only place workspace-relative paths are spelled out.
# Every other module asks WorkspacePaths (or ``workspace_layout``) for a path.
# A workspace is any folder whose ``.thetaide/workspace.json`` names this layout version.
LAYOUT_VERSION = 5
WORKSPACE_LAYOUT = {
    # Experiment recipes and group defaults: the files of config group ``experiment``.
    "experiments": "experiments",
    # Workflows chain experiments, so config group ``workflow`` is a folder beside the experiment groups.
    "workflows": "experiments/workflows",
    # Authored packages, one folder each, whatever their kind. A package keeps its configs, rules and
    # other resources with its code.
    "components": "components",
    # What the user changes about packages they did not author, and about the app: their versions of
    # config files (every group but ``experiment`` and ``workflow``)...
    "profiles": "overrides/configs",
    # ...and their entries for the resources such packages declare in ``workspace_resources``.
    "resources": "overrides/resources",
    # What the app's panels show: inputs, run output, and the discussion of it.
    "datasets": "data/datasets",
    "results": "data/results",
    "discussion": "data/discussion",
    "docs": "docs",
    "scripts": "scripts",
    "state": ".thetaide",
    "identity": ".thetaide/workspace.json",
    # Package folders outside the workspace that `theta component link` registered. Their paths are
    # this machine's, so the file stays local state.
    "links": ".thetaide/linked_packages.json",
}
# Theta's own files, relative to the state folder. Small settings files sit at its top; everything
# else belongs to one of these folders.
STATE_LAYOUT = {
    # Kept until the user removes it: what they archived in the app, packages Theta replaced that held
    # their edits, retained component packages, and backups made before a large change.
    "archived_items": "archive/items",
    "retained_packages": "archive/retained_packages",
    "collection": "archive/components",
    "backups": "archive/backups",
    # What happened: the app's errors, past runs with their jobs, and cluster syncs.
    "app_logs": "logs/app",
    "history": "logs/history",
    "jobs": "logs/history/jobs",
    "clusters": "logs/clusters",
    # What plugins save.
    "plugins": "plugins",
    # Rebuilt when missing, so it can be deleted at any time.
    "cache": "cache",
    # Locks, leases and working copies of processes that are running now.
    "running": "running",
}
# The config groups whose workspace files live in ``experiments/`` rather than ``overrides/configs/``.
EXPERIMENT_GROUP = "experiment"
WORKFLOW_GROUP = "workflow"
# Installed packages belong to the application, not to a workspace: they live in its store,
# ``src/plugins`` of the application unless THETA_STORE names another (a release build's
# per-user store, a test's temporary one). Paths below are relative to the store.
STORE_ENV = "THETA_STORE"
STORE_LAYOUT = {
    "installed_components": "components/installed",
    "installed_app": "app/installed",
}
APPLICATION_STORE = "src/plugins"
CONFIG_SNAPSHOT_ENV = "THETA_CONFIG_SNAPSHOT"
"""Set for a launch's processes: they compose from the config tree as it was at launch."""


def workspace_layout(name, *tail):
    """A workspace-relative POSIX path: a ``WORKSPACE_LAYOUT`` entry followed by ``tail``."""
    base = WORKSPACE_LAYOUT[name]
    return "/".join(part for part in (base, *(str(part).strip("/") for part in tail)) if part)


class NotAWorkspace(ValueError):
    """The folder has no ``.thetaide/workspace.json`` of the current layout."""


def _package_manifests(root):
    """The package manifests under ``root``. A package's own folders are not searched: discovery runs
    before nearly every operation, and packages can hold thousands of files."""
    import json
    if any(part in ("__pycache__", ".git", "node_modules") for part in Path(root).parts):
        return
    for directory, names, files in os.walk(root):
        if ".theta_component.json" in files:
            manifest = Path(directory, ".theta_component.json")
            yield manifest
            try:
                if json.loads(manifest.read_text()).get("storage_version") == STORAGE_VERSION:
                    names.clear()
            except (ValueError, OSError, AttributeError): pass
        names[:] = [name for name in names if name not in ("__pycache__", ".git", "node_modules")]


@dataclass(frozen=True)
class WorkspacePaths:
    root: Path
    data_dir: Path | None = None
    application: Path = PROJECT_ROOT
    store: Path | None = None

    def __post_init__(self):
        object.__setattr__(self, "root", Path(self.root).expanduser().resolve())
        object.__setattr__(self, "application", Path(self.application).expanduser().resolve())
        selected = os.environ.get("THETA_WORKSPACE")
        inherited_state = os.environ.get("THETA_DATA_DIR") if selected and Path(selected).expanduser().resolve() == self.root else None
        state = self.data_dir if self.data_dir is not None else inherited_state
        object.__setattr__(self, "data_dir", Path(state).expanduser().resolve() if state is not None else self.root / WORKSPACE_LAYOUT["state"])
        store = self.store if self.store is not None else os.environ.get(STORE_ENV) or self.application / APPLICATION_STORE
        object.__setattr__(self, "store", Path(store).expanduser().resolve())

    @property
    def profiles(self):
        """The root of the user's versions of config files: every group but ``experiment`` and ``workflow``.
        Inside a launch it is the snapshot taken when the launch started, which holds those two groups too."""
        frozen = self.launch_config_snapshot()
        return frozen if frozen is not None else self.root / WORKSPACE_LAYOUT["profiles"]

    @property
    def experiments(self):
        """The workspace's experiment recipes and group defaults: config group ``experiment``."""
        frozen = self.launch_config_snapshot()
        return frozen / EXPERIMENT_GROUP if frozen is not None else self.root / WORKSPACE_LAYOUT["experiments"]

    @property
    def workflows(self):
        """The workspace's workflows: config group ``workflow``. The folder is never an experiment group."""
        frozen = self.launch_config_snapshot()
        return frozen / WORKFLOW_GROUP if frozen is not None else self.root / WORKSPACE_LAYOUT["workflows"]

    @property
    def config_trees(self):
        """Where the workspace's own config files live, as (selector prefix, folder) pairs: a selector
        ``experiment/a/b`` is ``experiments/a/b.yaml``, ``workflow/a/b`` is ``experiments/workflows/a/b.yaml``
        and any other selector a file under ``overrides/configs``. A file belongs to the first folder that holds it."""
        return ((WORKFLOW_GROUP + "/", self.workflows), (EXPERIMENT_GROUP + "/", self.experiments), ("", self.profiles))

    def config_location(self, selector) -> Path:
        """The workspace file for config ``selector`` (``group/name[.yaml]``), whether or not it exists."""
        selector = Path(str(selector)).as_posix()
        for prefix, folder in self.config_trees:
            if f"{selector}/" == prefix:
                return folder
            if selector.startswith(prefix):
                return folder / selector[len(prefix):]
        raise AssertionError("the last tree takes every selector")

    def config_selector(self, file):
        """The selector of a workspace config file or folder (``experiment/...`` or ``group/...``), or None."""
        file = Path(file).resolve()
        for prefix, folder in self.config_trees:
            folder = folder.resolve()
            if file.is_relative_to(folder):
                return (prefix + file.relative_to(folder).as_posix()).removesuffix("/.") if prefix or file != folder else None
        return None

    def launch_config_snapshot(self):
        """The config snapshot of the launch this process belongs to, if any (src/app/pipeline/launch_config.py)."""
        frozen, selected = os.environ.get(CONFIG_SNAPSHOT_ENV), os.environ.get("THETA_WORKSPACE")
        if frozen and selected and Path(selected).expanduser().resolve() == self.root:
            return Path(frozen)
        return None

    def launch_inputs_snapshot(self):
        """Provider/resource inventory captured by this process's enclosing launch."""
        from src.app.pipeline.launch_inputs import INPUTS_SNAPSHOT_ENV, read_inputs
        frozen, selected = os.environ.get(INPUTS_SNAPSHOT_ENV), os.environ.get("THETA_WORKSPACE")
        if frozen and selected and Path(selected).expanduser().resolve() == self.root:
            inputs = read_inputs(frozen)
            if Path(inputs["workspace"]).resolve() != self.root:
                raise ValueError("Launch inputs belong to another workspace")
            return inputs
        return None
    @property
    def framework_defaults(self): return self.framework_config

    def provider_config(self, package): return package.root / "configs"

    def config_resolver(self):
        from src.app.config_resolution import shared_resolver
        return shared_resolver(self)

    def config_searchpath(self):
        resolver = self.config_resolver()
        resolver.validate()
        return [resolver.search_uri()]
    @cached_property
    def identity(self):
        """The workspace id, read once: it never changes, and a moved workspace keeps owning its loaded modules."""
        return read_identity(self.root)["id"]

    @property
    def framework_config(self):
        inputs = self.launch_inputs_snapshot()
        return Path(inputs["framework_config"]) if inputs is not None and "framework_config" in inputs else self.application / "src/app/config_defaults"

    def config_roots(self):
        """Folders laid out by selector (``group/name.yaml``): the user's versions, each package's
        ``configs`` and the core's defaults. The workspace's experiments and workflows are in ``experiments``."""
        from src.app.core.provider_catalog import get_catalog
        roots = [self.profiles]
        for package in get_catalog(self).packages:
            root = package.root / "configs"
            if root.is_dir(): roots.append(root)
        roots.append(self.framework_config)
        return tuple(dict.fromkeys(roots))

    def config_folders(self):
        """Every folder that holds config files: ``experiments`` and the selector-layout roots."""
        return tuple(dict.fromkeys((self.experiments, *self.config_roots())))

    def resolve_config(self, relative):
        relative = Path(relative)
        if relative.is_absolute() or ".." in relative.parts: raise ValueError("Config selector must be relative")
        resolved = self.config_resolver().resolve(relative)
        if resolved is not None: return resolved.file
        return self.config_location(relative)

    @property
    def datasets(self): return self.root / WORKSPACE_LAYOUT["datasets"]
    @property
    def resources(self): return self.root / WORKSPACE_LAYOUT["resources"]
    def resource(self, name):
        """The workspace directory of a resource packages declare in ``workspace_resources``."""
        import re
        if not re.fullmatch(r"[a-z][a-z0-9_]*", str(name)):
            raise ValueError(f"Invalid workspace resource name: {name!r}")
        inputs = self.launch_inputs_snapshot()
        if inputs is not None:
            # An undeclared/new resource is absent from this launch, even if it
            # has since appeared in the editable workspace.
            return Path(inputs["resources"].get(name, str(self.profiles.parent / "resources" / name)))
        return self.resources / name
    @property
    def results(self): return self.root / WORKSPACE_LAYOUT["results"]
    @property
    def discussion(self): return self.root / WORKSPACE_LAYOUT["discussion"]
    @property
    def knowledge_archive(self): return self.state("archived_items")
    def state(self, name, *tail) -> Path:
        """A path in the state folder: a ``STATE_LAYOUT`` entry followed by ``tail``."""
        return self.data_dir.joinpath(STATE_LAYOUT[name], *tail)
    def running(self, *tail) -> Path:
        """Locks, leases and working copies. Always in the workspace, even when the state folder is
        elsewhere: every process that uses this workspace has to see the same ones."""
        return self.root.joinpath(WORKSPACE_LAYOUT["state"], STATE_LAYOUT["running"], *tail)
    @property
    def results_relative(self):
        """The results root as a workspace-relative POSIX path, the prefix of portable result paths."""
        return self.results.relative_to(self.root).as_posix()
    @property
    def collection(self): return self.state("collection")
    @property
    def history(self):
        """The desktop's run records, one folder per run."""
        return self.state("history")
    @property
    def jobs(self):
        """The training runner's job store, logs and terminal-run announcements."""
        return self.state("jobs")
    @property
    def bundled_components(self): return self.application / "src/plugins/components/bundled"
    @property
    def installed_components(self): return self.store / STORE_LAYOUT["installed_components"]
    @property
    def bundled_app(self): return self.application / "src/plugins/app/bundled"
    @property
    def installed_app(self): return self.store / STORE_LAYOUT["installed_app"]
    @property
    def components(self):
        """Authored packages, one folder each. Never an installer destination."""
        return self.root / WORKSPACE_LAYOUT["components"]
    @property
    def managed_roots(self): return (self.installed_components, self.installed_app)
    @property
    def bundled_roots(self): return (self.bundled_components, self.bundled_app)
    @property
    def component_roots(self):
        return tuple(dict.fromkeys((*self.bundled_roots, *self.managed_roots, *self.authored_component_roots)))
    @property
    def authored_component_roots(self):
        return (self.components,)
    @property
    def app_roots(self):
        """Roots that hold only desktop extensions. Authored ones live in ``components`` with every other package."""
        return (self.bundled_app, self.installed_app)

    @property
    def linked_packages(self):
        """Authored package folders outside the workspace, as `theta component link` recorded them."""
        import json
        path = self.root / WORKSPACE_LAYOUT["links"]
        return tuple(Path(p) for p in json.loads(path.read_text())["packages"]) if path.is_file() else ()

    @property
    def unauthored(self):
        """Workspace folders that hold run output, data or local state rather than authored files."""
        return (self.results, self.datasets, self.root / WORKSPACE_LAYOUT["state"], self.data_dir)

    def relative(self, path):
        """``path`` as a workspace-relative POSIX string, for messages and portable records."""
        return Path(path).resolve().relative_to(self.root).as_posix()

    def installation(self, package_id, kind):
        import re
        if not re.fullmatch(r"[A-Za-z0-9_-]+", package_id):
            raise ValueError(f"Invalid package ID: {package_id!r}")
        root = self.installed_app if kind == "plugin" else self.installed_components
        target = root / package_id
        self.require_managed(target)
        return target

    def require_managed(self, path):
        for managed in self.managed_roots:
            if managed.resolve() != managed.absolute():
                raise ValueError(f"Managed roots cannot use symbolic links: {managed}")
        path = Path(path).resolve()
        if not any(path.is_relative_to(root.resolve()) and path != root.resolve() for root in self.managed_roots):
            raise ValueError(f"Lifecycle destination is outside managed installed roots: {path}. Use a new package ID or an editable user copy.")
        # A symlinked managed root must never turn into a source-tree write.
        protected = (self.experiments, self.profiles, self.components, self.resources, self.application / "src/app", self.application / "frontend", *self.bundled_roots)
        if any(path.is_relative_to(p.resolve()) for p in protected):
            raise ValueError(f"Protected source destination: {path}")
        return path

    def manifests(self):
        import json
        inputs = self.launch_inputs_snapshot()
        if inputs is not None:
            return [Path(record["manifest"]) for record in inputs["packages"]]
        from src.app.core.provider_discovery import current_snapshot
        snapshot = current_snapshot()
        if snapshot is not None and self in snapshot.manifests:
            return list(snapshot.manifests[self])
        candidates = sorted({p.resolve() for root in self.component_roots for p in _package_manifests(root)},
                            key=lambda p: (len(p.parts), str(p)))
        candidates += [(root / ".theta_component.json").resolve() for root in self.linked_packages
                       if (root / ".theta_component.json").is_file()]
        result, package_roots = [], []
        for path in candidates:
            if any(path.is_relative_to(root) for root in package_roots): continue
            result.append(path)
            try:
                if json.loads(path.read_text()).get("storage_version") == STORAGE_VERSION:
                    package_roots.append(path.parent)
            except (ValueError, OSError, AttributeError): pass
        result = sorted(result)
        if snapshot is not None:
            snapshot.manifests[self] = tuple(result)
        return result

    def config_file(self, value: str | Path) -> Path:
        """A workspace config file from a selector (``experiment/a/b``, ``site/arc/turin``) or a path
        to a YAML file in ``experiments/`` or ``overrides/configs/``."""
        path = Path(value).expanduser()
        if not path.is_absolute():
            relative = path.as_posix()
            for name in ("experiments", "profiles"):
                prefix = WORKSPACE_LAYOUT[name] + "/"
                if relative.startswith(prefix):
                    path = self.root / relative
                    break
            else:
                path = self.config_location(relative)
        if not path.suffix: path = path.with_suffix(".yaml")
        path = path.resolve()
        if self.config_selector(path) is None or path.suffix not in (".yaml", ".yml"):
            raise ValueError(f"Configuration paths must be YAML files inside {WORKSPACE_LAYOUT['experiments']}/ "
                             f"or {WORKSPACE_LAYOUT['profiles']}/.")
        return path

    def process_environment(self):
        return {"THETA_WORKSPACE": str(self.root), "THETA_DATA_DIR": str(self.data_dir), STORE_ENV: str(self.store)}

    @classmethod
    def from_config_root(cls, config_root) -> WorkspacePaths:
        root = Path(config_root).resolve()
        frozen, selected = os.environ.get(CONFIG_SNAPSHOT_ENV), os.environ.get("THETA_WORKSPACE")
        if frozen and selected and root == Path(frozen).resolve():
            return cls(Path(selected))
        if selected:
            paths = cls(Path(selected))
            inputs = paths.launch_inputs_snapshot()
            if inputs is not None and "framework_config" in inputs and root == Path(inputs["framework_config"]).resolve():
                return paths
        prefix = Path(WORKSPACE_LAYOUT["profiles"]).parts
        if root.parts[-len(prefix):] == prefix and cls.is_workspace(root.parents[len(prefix) - 1]):
            return cls(root.parents[len(prefix) - 1])
        if root.parts[-3:] == ("src", "app", "config_defaults"):
            return cls(root.parents[2], application=root.parents[2])
        raise ValueError(f"Not a workspace config root: {root}")

    @classmethod
    def for_process(cls) -> WorkspacePaths:
        if os.environ.get("THETA_WORKSPACE"):
            paths = cls(Path(os.environ["THETA_WORKSPACE"]), os.environ.get("THETA_DATA_DIR"))
            _ = paths.identity
            return paths
        # A composed Hydra job carries the coordinator's explicit launch workspace.
        # Inspect already-loaded Hydra state without importing it during headless listings.
        import sys
        hydra = sys.modules.get("hydra.core.hydra_config")
        if hydra is not None:
            try:
                if hydra.HydraConfig.initialized():
                    current = Path(hydra.HydraConfig.get().runtime.cwd)
                    if cls.is_workspace(current):
                        return cls(current)
            except (AttributeError, ValueError, TypeError): pass
        current = Path.cwd()
        for root in (current, *current.parents):
            if (root / WORKSPACE_LAYOUT["identity"]).exists():
                paths = cls(root)
                _ = paths.identity
                return paths
        raise NotAWorkspace(f"No Theta workspace at or above {current}. "
                            "Create one with `theta workspace init PATH` or set THETA_WORKSPACE.")

    @staticmethod
    def is_workspace(path):
        try:
            read_identity(path)
        except NotAWorkspace:
            return False
        return True


IDENTITY_KEYS = {"id", "layout"}


def read_identity(root):
    """The workspace's ``workspace.json``: its stable ``id`` and layout version."""
    import json
    import re
    path = Path(root) / WORKSPACE_LAYOUT["identity"]
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        raise NotAWorkspace(f"Not a Theta workspace: {root} (no {WORKSPACE_LAYOUT['identity']}). "
                            "Create one with `theta workspace init PATH` or open one with `--workspace PATH`.") from None
    except (OSError, ValueError) as exc:
        raise NotAWorkspace(f"Unreadable {path}: {exc}") from None
    if not isinstance(data, dict) or set(data) != IDENTITY_KEYS:
        raise NotAWorkspace(f"{path} must hold exactly {sorted(IDENTITY_KEYS)}")
    if data["layout"] != LAYOUT_VERSION:
        raise NotAWorkspace(f"{root} uses workspace layout {data['layout']!r}; this Theta reads layout {LAYOUT_VERSION}.")
    if not isinstance(data["id"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", data["id"]):
        raise NotAWorkspace(f"Invalid workspace id in {path}")
    return data


def create_identity(root, workspace_id=None):
    """Write a new ``workspace.json``; an existing one is never replaced."""
    import json
    import uuid
    path = Path(root) / WORKSPACE_LAYOUT["identity"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        json.dump({"id": workspace_id or uuid.uuid4().hex, "layout": LAYOUT_VERSION}, stream)
    return read_identity(root)
