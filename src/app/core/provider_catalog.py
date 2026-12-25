"""Headless package inventory and capability resolution; discovery executes no code.

Package IDs are case-sensitive ASCII storage identifiers. Capability selectors are
case-insensitive, may contain slash-separated namespaces, and are qualified by kind.
Python module names and config profile selectors are separate manifest fields.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.metadata import entry_points


@lru_cache(maxsize=1)
def _entrypoint_metadata():
    return entry_points()
from pathlib import Path
from typing import Any

from src.app.workspace import WORKSPACE_LAYOUT, WorkspacePaths

KINDS = {"method": "algorithm", "agent": "algorithm", "data": "datamodule", "eval": "evaluator",
         "plot": "plotter", "environment": "env"}
GROUPS = {"model": "theta.models", "algorithm": "theta.agents", "env": "theta.environments",
          "datamodule": "theta.datamodules", "evaluator": "theta.evaluators", "plotter": "theta.plotters",
          "monitor": "theta.monitors", "tuner": "theta.tuners", "scheduler": "theta.schedulers", "telemetry_sink": "theta.telemetry_sinks", "component": "theta.components",
          "plugin": "theta.plugins"}


def kind_name(kind): return KINDS.get(kind, kind)


def file_hash(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def content_hash(root):
    digest = hashlib.sha256()
    for path in sorted(Path(root).rglob("*")):
        if path.is_file() and not any(p in ("__pycache__", ".git", "node_modules") for p in path.parts):
            digest.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


@dataclass
class Capability:
    id: str
    kind: str
    entry_point: str
    aliases: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


@dataclass
class Package:
    id: str
    root: Path
    origin: str
    version: str
    manifest: dict
    capabilities: list[Capability] = field(default_factory=list)
    entrypoint: Any = None

    @property
    def writable(self): return self.origin == "user"
    @property
    def managed(self): return self.origin in ("hub", "local_archive")

    def resource(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise ValueError(f"Resource escapes package {self.id}: {relative}")
        return path

    def record(self, hashes=False):
        result = {"id": self.id, "version": self.version, "origin": self.origin, "root": str(self.root),
                  "writable": self.writable, "aliases": self.manifest.get("aliases", []),
                  "capabilities": [vars(c) for c in self.capabilities],
                  "configs": self.manifest.get("config_paths", []), "dependencies": self.manifest.get("dependencies", {}),
                  "source": self.manifest.get("installed_from")}
        if hashes: result["hashes"] = {p.relative_to(self.root).as_posix(): file_hash(p) for p in self.root.rglob("*")
                                      if p.is_file() and not any(v in p.parts for v in ("__pycache__","node_modules",".git"))}
        return result


def owner_selected(package, selection):
    package_id = selection.get('package') if isinstance(selection,dict) else selection
    origin = selection.get('origin') if isinstance(selection,dict) else None
    return package.id == package_id and (origin is None or package.origin == origin)


class DuplicateProvider(ValueError): pass


class ProviderCatalog:
    def __init__(self, paths=None, app_roots=(), *, manifests=None):
        self.paths = paths if isinstance(paths, WorkspacePaths) else WorkspacePaths(paths) if paths else WorkspacePaths.for_process()
        inventory = self.paths.application / "src/plugins/inventory.json"
        self.distribution_inventory = json.loads(inventory.read_text()).get("packages", []) if inventory.is_file() else []
        self.extra_app_roots = tuple(Path(p) for p in app_roots)
        self.packages: list[Package] = []
        self.diagnostics: list[str] = []
        self.unreadable: dict[Path, str] = {}  # package folders that cannot be used, and why
        overrides = self.paths.data_dir / "provider_overrides.json"
        inputs = self.paths.launch_inputs_snapshot()
        self.overrides = inputs["overrides"] if inputs is not None else json.loads(overrides.read_text()) if overrides.is_file() else {}
        self._discover(manifests)

    def _origin(self, root, meta):
        inputs = self.paths.launch_inputs_snapshot()
        if inputs is not None:
            for record in inputs["packages"]:
                if root == Path(record["manifest"]).parent.resolve():
                    return record["origin"]
        if any(root.is_relative_to(p.resolve()) for p in self.paths.bundled_roots):
            return "bundled" if any(root == (self.paths.application / item["root"]).resolve() and meta.get("id") == item["id"]
                                    for item in self.distribution_inventory) else "unknown"
        if any(root.is_relative_to(p.resolve()) for p in self.paths.managed_roots):
            return meta.get("origin") if meta.get("origin") in ("hub", "local_archive") else "local_archive"
        if (root.is_relative_to(self.paths.root) or any(root.is_relative_to(p.resolve()) for p in self.extra_app_roots)
                or root in {p.resolve() for p in self.paths.linked_packages}): return "user"
        return "unknown"

    def _discover(self, manifests=None):
        if manifests is None:
            manifests = list(self.paths.manifests())
            manifests.extend(p for root in self.extra_app_roots if root.is_dir() for p in root.rglob(".theta_component.json"))
        if self.paths.launch_inputs_snapshot() is None:
            self.diagnostics.extend(_unreachable_packages(self.paths))
        seen = set()
        for path in sorted(set(manifests)):
            root = path.parent.resolve()
            if root in seen: continue
            seen.add(root)
            try:
                meta = json.loads(path.read_text())
                from src.app.components.archive import validate_native_package
                validate_native_package(meta, root)
                meta.setdefault("config_paths", list(meta["payload"]["configs"]))
                package = Package(meta["id"], root, self._origin(root, meta), meta["version"], meta)
                self._capabilities(package)
                self.packages.append(package)
            except Exception as exc:  # one broken package must not hide the others
                reason = f"{path.name} is not valid JSON ({exc})" if isinstance(exc, json.JSONDecodeError) else str(exc)
                self.unreadable[root] = reason
                self.diagnostics.append(f"{path}: {reason}")
        for kind, group in GROUPS.items():
            for ep in _entrypoint_metadata().select(group=group):
                dist = getattr(ep, "dist", None)
                meta = {"distribution": getattr(dist, "name", None), "entry_point": ep.value}
                self.packages.append(Package(f"python:{meta['distribution']}:{ep.name}", Path("."), "python_distribution",
                    getattr(dist, "version", "0.0.0"), meta, [Capability(ep.name, kind, ep.value)], ep))
        for key in {p.id for p in self.packages}:
            owners = [p for p in self.packages if p.id == key]
            if len(owners) > 1:
                self.diagnostics.append(f"Duplicate package {key}: " + ", ".join(str(p.root) for p in owners))
        for key in {(c.kind, selector.lower()) for p in self.packages for c in p.capabilities for selector in (c.id, *c.aliases)}:
            owners = self.candidates(*key)
            if len(owners) > 1 and f"{key[0]}:{key[1]}" not in self.overrides:
                self.diagnostics.append(f"Duplicate capability {key[0]}:{key[1]}: " + ", ".join(f"{p.id}@{p.root}" for p, _ in owners))

    def _capabilities(self, package):
        meta = package.manifest
        for item in meta.get("capabilities", []):
            package.capabilities.append(Capability(item["id"], kind_name(item["kind"]), item["entry_point"], item.get("aliases", []), item))
        for cap in package.capabilities:
            if cap.kind == "plugin" and (package.root / "plugin.json").is_file():
                cap.metadata = {**cap.metadata, **json.loads((package.root / "plugin.json").read_text())}

    def candidates(self, kind, selector):
        key = selector.strip().lower()
        return [(p, c) for p in self.packages for c in p.capabilities if c.kind == kind_name(kind)
                and key in [c.id.lower(), *(a.lower() for a in c.aliases)]]

    def resolve(self, kind, selector):
        owners = self.candidates(kind, selector)
        override = self.overrides.get(f"{kind_name(kind)}:{selector.lower()}")
        if override:
            owners = [(p, c) for p, c in owners if owner_selected(p, override)]
        if len(owners) > 1: raise DuplicateProvider(f"Ambiguous {kind}:{selector}: " + ", ".join(f"{p.id}@{p.root}" for p, c in owners))
        return owners[0] if owners else None

    def package(self, package_id):
        owners = [p for p in self.packages if package_id in (p.id, *p.manifest.get("aliases", []))]
        if len(owners) > 1: raise DuplicateProvider(f"Duplicate package/alias {package_id}: " + ", ".join(str(p.root) for p in owners))
        return owners[0] if owners else None

    def load(self, kind, selector):
        resolved = self.resolve(kind, selector)
        if not resolved: return None
        from src.app.core.provider_loader import load_capability
        return load_capability(*resolved, paths=self.paths)

    def inventory(self, hashes=True):
        resolver = self.paths.config_resolver()
        active_configs = []
        for package in self.packages:
            for selector in package.manifest.get("payload", {}).get("configs", {}):
                try:
                    resolved = resolver.resolve(selector)
                except DuplicateProvider:
                    resolved = None
                path = resolved.file if resolved is not None else package.resource(package.manifest["payload"]["configs"][selector])
                active_configs.append({"owner": package.id, "selector": selector, "path": str(path), "exists": path.is_file(),
                    "origin": resolved.origin if resolved is not None else None,
                    "hash": file_hash(path) if hashes and path.is_file() else None})
        return {"active_configs": active_configs,"storage_version": 3, "workspace": str(self.paths.root), "application": str(self.paths.application),
                "state": str(self.paths.data_dir), "packages": [p.record(hashes) for p in self.packages],
                "diagnostics": self.diagnostics}

def _unreachable_packages(paths):
    """Package folders discovery cannot use: a linked folder that lost its manifest, and a symlinked
    package folder in the workspace, which discovery does not follow."""
    import os
    for root in paths.linked_packages:
        if not (root / ".theta_component.json").is_file():
            yield f"{root}: linked package has no .theta_component.json; restore it or run `theta component unlink {root}`"
    for base in paths.authored_component_roots:
        for directory, names, _ in os.walk(base):
            names[:] = [n for n in names if n not in ("__pycache__", ".git", "node_modules")]
            for name in names:
                link = Path(directory) / name
                if link.is_symlink() and (link / ".theta_component.json").is_file():
                    yield (f"{link}: symlinked package folders are not discovered; remove the link and run "
                           f"`theta component link {link.resolve()}`")


_CATALOGS: dict[Any, Any] = {}


def get_catalog(paths=None, app_roots=()):
    """Cache metadata by workspace plus filesystem generation, never imported provider objects."""
    from src.app.core.provider_discovery import current_snapshot
    paths = paths if isinstance(paths, WorkspacePaths) else WorkspacePaths(paths) if paths else WorkspacePaths.for_process()
    extra = tuple(Path(p) for p in app_roots)
    key = (paths, extra)
    snapshot = current_snapshot()
    if snapshot is not None and key in snapshot.catalogs:
        return snapshot.catalogs[key]
    manifests = list(paths.manifests())
    manifests.extend(p for root in extra if root.is_dir() for p in root.rglob(".theta_component.json"))
    files = [*manifests, *(p.parent / "plugin.json" for p in manifests),
             paths.application / "src/plugins/inventory.json", paths.data_dir / "provider_overrides.json",
             paths.root / WORKSPACE_LAYOUT["links"]]
    stamp = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in sorted(set(files)) if p.is_file())
    cached = _CATALOGS.get(key)
    if cached is None or cached[0] != stamp:
        cached = _CATALOGS[key] = (stamp, ProviderCatalog(paths, extra, manifests=manifests))
    if snapshot is not None:
        snapshot.catalogs[key] = cached[1]
    return cached[1]


def provider_hash(package):
    """Hash executable payload and stable metadata, excluding machine-local install records."""
    volatile = {'target_dir','origin','installed_from','sha256','source_hashes','asset_hashes',
                'installed_files','retained_edits','authoring_hash','releases'}
    def stable(value):
        if isinstance(value,dict): return {k:stable(v) for k,v in value.items() if k not in volatile}
        if isinstance(value,list): return [stable(v) for v in value]
        return value
    # The papers a manifest cites change nothing a run executes.
    manifest={k:v for k,v in package.manifest.items() if k!='references'}
    digest=hashlib.sha256(json.dumps(stable(manifest),sort_keys=True).encode())
    for file in sorted(package.root.rglob('*')):
        if not file.is_file() or file.name=='.theta_component.json' or any(p in ('__pycache__','.git','node_modules') for p in file.parts):continue
        digest.update(file.relative_to(package.root).as_posix().encode()+b'\0'+file.read_bytes()+b'\0')
    return digest.hexdigest()
