"""Authoritative storage policy. Distribution code and workspace content are separate."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
STORAGE_VERSION = 3
# The workspace layout: the only place workspace-relative paths are spelled out.
# Every other module asks WorkspacePaths (or ``workspace_layout``) for a path.
WORKSPACE_LAYOUT = {
    "research": "src/usr",
    "config": "src/usr/config",
    "datasets": "src/usr/datasets",
    "results": "src/usr/results",
    "discussion": "src/usr/discussion",
    "installed_components": "src/plugins/components/installed",
    "installed_app": "src/plugins/app/installed",
    "state": ".thetaide",
}
# Authoring destinations only, inside the research folder. Never use these as installer destinations.
COMPONENT_DIRECTORIES = {
    "model": "models", "algorithm": "algorithms",
    "method": "algorithms", "agent": "algorithms",
    "datamodule": "data", "data": "data",
    "evaluator": "eval", "eval": "eval",
    "env": "environments", "environment": "environments",
    "plotter": "plotters", "plot": "plotters",
    "objective": "objectives",
    "site": "sites",
    "monitor": "monitors", "tuner": "tuners", "plugin": "app_plugins",
    "experiment": "experiments", "suite": "packages", "package": "packages",
}
CONFIG_SNAPSHOT_ENV = "THETA_CONFIG_SNAPSHOT"
"""Set for a launch's processes: they compose from the config tree as it was at launch."""
# Research directories with a fixed purpose; a package's workspace resource cannot claim one.
RESERVED_RESEARCH_DIRECTORIES = frozenset({"config", "datasets", "results", "discussion", *COMPONENT_DIRECTORIES.values()})


def workspace_layout(name, *tail):
    """A workspace-relative POSIX path: a ``WORKSPACE_LAYOUT`` entry, a component kind's
    authoring folder, or a resource name inside the research folder, followed by ``tail``."""
    if name in WORKSPACE_LAYOUT: base = WORKSPACE_LAYOUT[name]
    elif name in COMPONENT_DIRECTORIES: base = f"{WORKSPACE_LAYOUT['research']}/{COMPONENT_DIRECTORIES[name]}"
    else: base = f"{WORKSPACE_LAYOUT['research']}/{name}"
    return "/".join((base, *(str(part).strip("/") for part in tail if str(part).strip("/"))))


@dataclass(frozen=True)
class WorkspacePaths:
    root: Path = PROJECT_ROOT
    data_dir: Path | None = None
    application: Path = PROJECT_ROOT

    def __post_init__(self):
        object.__setattr__(self, "root", Path(self.root).expanduser().resolve())
        object.__setattr__(self, "application", Path(self.application).expanduser().resolve())
        selected = os.environ.get("THETA_WORKSPACE")
        inherited_state = os.environ.get("THETA_DATA_DIR") if selected and Path(selected).expanduser().resolve() == self.root else None
        state = self.data_dir if self.data_dir is not None else inherited_state
        object.__setattr__(self, "data_dir", Path(state).expanduser().resolve() if state is not None else self.root / WORKSPACE_LAYOUT["state"])

    @property
    def config(self):
        """The workspace config tree; inside a launch, the snapshot taken when it started."""
        frozen = self.launch_config_snapshot()
        return frozen if frozen is not None else self.root / WORKSPACE_LAYOUT["config"]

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
        from src.app.config_resolution import ConfigResolver
        from src.app.core.provider_discovery import current_snapshot
        snapshot = current_snapshot()
        if snapshot is None:
            return ConfigResolver(self)
        # One read operation shares one resolver; building it maps every package profile.
        key = ("config_resolver", self)
        if key not in snapshot.values:
            snapshot.values[key] = ConfigResolver(self)
        return snapshot.values[key]

    def config_searchpath(self):
        resolver = self.config_resolver()
        resolver.validate()
        return [resolver.search_uri()]
    @property
    def identity(self):
        import hashlib, json
        identity = self.root / WORKSPACE_LAYOUT["state"] / "workspace.json"
        return json.loads(identity.read_text())["id"] if identity.is_file() else hashlib.sha256(str(self.root).encode()).hexdigest()

    @property
    def primary_config(self):
        return self.config if (self.config / 'config.yaml').is_file() else self.framework_config

    @property
    def framework_config(self):
        inputs = self.launch_inputs_snapshot()
        return Path(inputs["framework_config"]) if inputs is not None and "framework_config" in inputs else self.application / "src/app/config_defaults"

    def config_roots(self):
        from src.app.core.provider_catalog import get_catalog
        roots = [self.config]
        for package in get_catalog(self).packages:
            root = package.root / "configs"
            if root.is_dir(): roots.append(root)
        roots.append(self.framework_config)
        return tuple(dict.fromkeys(roots))

    def resolve_config(self, relative):
        relative = Path(relative)
        if relative.is_absolute() or ".." in relative.parts: raise ValueError("Config selector must be relative")
        resolved = self.config_resolver().resolve(relative)
        if resolved is not None: return resolved.file
        return self.config / relative

    @property
    def datasets(self): return self.root / WORKSPACE_LAYOUT["datasets"]
    @property
    def research(self): return self.root / WORKSPACE_LAYOUT["research"]
    def resource(self, name):
        """The workspace directory of a resource packages declare in ``workspace_resources``."""
        import re
        if not re.fullmatch(r"[a-z][a-z0-9_]*", str(name)) or name in RESERVED_RESEARCH_DIRECTORIES:
            raise ValueError(f"Invalid workspace resource name: {name!r}")
        inputs = self.launch_inputs_snapshot()
        if inputs is not None:
            # An undeclared/new resource is absent from this launch, even if it
            # has since appeared in the editable workspace.
            return Path(inputs["resources"].get(name, str(self.config.parent / "resources" / name)))
        return self.research / name
    @property
    def results(self): return self.root / WORKSPACE_LAYOUT["results"]
    @property
    def discussion(self): return self.root / WORKSPACE_LAYOUT["discussion"]
    @property
    def knowledge_archive(self): return self.data_dir / "archive"
    @property
    def results_relative(self):
        """The results root as a workspace-relative POSIX path, the prefix of portable result paths."""
        return self.results.relative_to(self.root).as_posix()
    @property
    def collection(self): return self.data_dir / "components"
    @property
    def jobs(self):
        """The training runner's job store, logs and terminal-run announcements."""
        return self.data_dir / "runs" / "jobs"
    @property
    def bundled_components(self): return self.application / "src/plugins/components/bundled"
    @property
    def installed_components(self): return self.root / WORKSPACE_LAYOUT["installed_components"]
    @property
    def bundled_app(self): return self.application / "src/plugins/app/bundled"
    @property
    def installed_app(self): return self.root / WORKSPACE_LAYOUT["installed_app"]
    @property
    def user_app(self): return self.user("plugin")
    @property
    def managed_roots(self): return (self.installed_components, self.installed_app)
    @property
    def bundled_roots(self): return (self.bundled_components, self.bundled_app)
    @property
    def component_roots(self):
        return tuple(dict.fromkeys((*self.bundled_roots, *self.managed_roots, *(self.user(kind) for kind in COMPONENT_DIRECTORIES))))
    @property
    def app_roots(self):
        return (self.bundled_app, self.installed_app, self.user_app)

    def user(self, kind): return self.root / workspace_layout(kind)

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
        protected = (self.research, self.application / "src/app", self.application / "frontend", *self.bundled_roots)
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
        candidates = sorted({p.resolve() for root in self.component_roots if root.is_dir()
                       for p in root.rglob(".theta_component.json")
                       if not any(part in ("__pycache__", ".git", "node_modules") for part in p.parts)}, key=lambda p: (len(p.parts), str(p)))
        result, package_roots = [], []
        for path in candidates:
            if any(path.is_relative_to(root) for root in package_roots): continue
            result.append(path)
            try:
                if json.loads(path.read_text()).get("storage_version") == STORAGE_VERSION:
                    package_roots.append(path.parent)
            except (ValueError, OSError): pass
        result = sorted(result)
        if snapshot is not None:
            snapshot.manifests[self] = tuple(result)
        return result

    def config_file(self, value: str | Path) -> Path:
        path = Path(value).expanduser()
        if not path.is_absolute():
            prefix = Path(WORKSPACE_LAYOUT["config"]).parts
            path = self.config / (Path(*path.parts[len(prefix):]) if path.parts[:len(prefix)] == prefix else path)
        if not path.suffix: path = path.with_suffix(".yaml")
        path = path.resolve()
        if not path.is_relative_to(self.config.resolve()) or path.suffix not in (".yaml", ".yml"):
            raise ValueError(f"Configuration paths must be YAML files inside {WORKSPACE_LAYOUT['config']}/.")
        return path

    def process_environment(self):
        return {"THETA_WORKSPACE": str(self.root), "THETA_DATA_DIR": str(self.data_dir)}

    @classmethod
    def from_config_root(cls, config_root):
        root = Path(config_root).resolve()
        frozen, selected = os.environ.get(CONFIG_SNAPSHOT_ENV), os.environ.get("THETA_WORKSPACE")
        if frozen and selected and root == Path(frozen).resolve():
            return cls(Path(selected))
        if selected:
            paths = cls(Path(selected))
            inputs = paths.launch_inputs_snapshot()
            if inputs is not None and "framework_config" in inputs and root == Path(inputs["framework_config"]).resolve():
                return paths
        prefix = Path(WORKSPACE_LAYOUT["config"]).parts
        if root.parts[-len(prefix):] == prefix:
            return cls(root.parents[len(prefix) - 1])
        if root.parts[-3:] == ("src", "app", "config_defaults"):
            return cls(root.parents[2], application=root.parents[2])
        raise ValueError(f"Not a workspace config root: {root}")

    @classmethod
    def for_process(cls):
        if os.environ.get("THETA_WORKSPACE"):
            return cls(Path(os.environ["THETA_WORKSPACE"]), os.environ.get("THETA_DATA_DIR"))
        # A composed Hydra job carries the coordinator's explicit launch workspace.
        # Inspect already-loaded Hydra state without importing it during headless listings.
        import sys
        hydra = sys.modules.get("hydra.core.hydra_config")
        if hydra is not None:
            try:
                if hydra.HydraConfig.initialized():
                    return cls(Path(hydra.HydraConfig.get().runtime.cwd))
            except (AttributeError, ValueError, TypeError): pass
        current = Path.cwd()
        # A source checkout is also its own workspace; an installed application never is, so
        # its working directory is the workspace.
        return cls(current) if cls.is_workspace(current) or not cls.is_workspace(PROJECT_ROOT) else cls()

    @staticmethod
    def is_workspace(path):
        path = Path(path)
        return (path / WORKSPACE_LAYOUT["research"]).is_dir() or (path / WORKSPACE_LAYOUT["state"] / "workspace.json").is_file()
