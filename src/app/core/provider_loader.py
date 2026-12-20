"""Package-relative loading and stable native checkpoint namespaces."""
from __future__ import annotations

import hashlib
import importlib
import importlib.abc
import importlib.util
import logging
import sys
import types
from pathlib import Path
from typing import Any

from src.app.workspace import WorkspacePaths

_LOADED: dict[tuple, Any] = {}  # (workspace, package root, version, file) -> module
_OWNED: dict[str, tuple] = {}   # module name -> (workspace, package root)
_CONTEXT: dict[str, WorkspacePaths] = {}  # module name -> WorkspacePaths it was loaded for
_ACTIVE_WORKSPACE = None


def _namespace(name, directory):
    if name not in sys.modules:
        module = types.ModuleType(name)
        module.__path__ = [str(directory)]
        module.__package__ = name
        sys.modules[name] = module
    return sys.modules[name]


def module_prefix(package, paths):
    if package.origin == "bundled":
        source = package.root
        inputs = paths.launch_inputs_snapshot()
        if inputs is not None:
            source = next(Path(record["source"]) for record in inputs["packages"]
                          if Path(record["manifest"]).parent == package.root)
        return ".".join(source.relative_to(paths.application).parts)
    identity = hashlib.sha256((paths.identity + "\0" + package.id).encode()).hexdigest()[:24]
    return "src.plugins._workspace.p_" + identity


def load_module(package, relative="__init__.py", *, paths=None, fresh=False):
    paths = paths or WorkspacePaths.for_process()
    if package.entrypoint is not None: return package.entrypoint.load()
    source = package.resource(relative)
    if source.is_dir(): source = source / "__init__.py"
    if not source.is_file(): raise ImportError(f"Provider {package.id}: missing entry point {source}")
    prefix = module_prefix(package, paths)
    if package.origin == "bundled" and paths.launch_inputs_snapshot() is None:
        suffix = source.relative_to(package.root).with_suffix("").parts
        if suffix[-1] == "__init__": suffix = suffix[:-1]
        name = ".".join((prefix, *suffix))
        return importlib.import_module(name)
    importlib.import_module("src.plugins")
    _namespace("src.plugins._workspace", package.root.parent)
    root_init = package.root / "__init__.py"
    if source != root_init and root_init.is_file() and prefix not in sys.modules:
        load_module(package, "__init__.py", paths=paths)
    else:
        _namespace(prefix, package.root)
    suffix = source.relative_to(package.root).with_suffix("").parts
    if suffix[-1] == "__init__": suffix = suffix[:-1]
    name = ".".join((prefix, *suffix))
    key = (str(paths.root), package.id, str(package.root), package.version, str(source))
    if fresh:
        _LOADED.pop(key, None)
        sys.modules.pop(name, None)
    if key in _LOADED: return _LOADED[key]
    if name in sys.modules and getattr(sys.modules[name], "__file__", None) == str(source):
        module = sys.modules[name]
    else:
        # Construct package-relative namespaces for nested source directories.
        parent = prefix
        directory = package.root
        for part in suffix[:-1]:
            parent += "." + part
            directory /= part
            init = directory / "__init__.py"
            if init.is_file() and parent not in sys.modules:
                load_module(package, init.relative_to(package.root).as_posix(), paths=paths)
            else:
                _namespace(parent, directory)
        spec = importlib.util.spec_from_file_location(name, source,
            submodule_search_locations=[str(source.parent)] if source.name == "__init__.py" else None)
        if spec is None or spec.loader is None: raise ImportError(str(source))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        _CONTEXT[name] = paths  # module-level provider_export calls resolve in this workspace
        try:
            # Compile directly so an equal-size update within one timestamp tick cannot reuse pyc.
            exec(compile(source.read_bytes(), str(source), "exec"), module.__dict__)
        except BaseException:
            sys.modules.pop(name, None)
            _CONTEXT.pop(name, None)
            raise
    _LOADED[key] = module
    _OWNED[name] = (str(paths.root), str(package.root))
    _CONTEXT[name] = paths
    return module


def load_capability(package, capability, *, paths=None):
    from src.app.core.contributions import ensure_enabled
    ensure_enabled(package, capability, paths=paths)
    if package.entrypoint is not None: return package.entrypoint.load()
    entry, _, attr = capability.entry_point.partition(":")
    if capability.kind == "objective":
        from src.app.objectives.api import load_objective
        return load_objective(capability.id, workspace=(paths or WorkspacePaths.for_process()).root)
    if not entry.endswith(".py"): raise ValueError(f"Executable entry point must name a Python file: {entry}")
    module = load_module(package, entry, paths=paths)
    value = module
    for part in attr.split(".") if attr else ():
        value = getattr(value, part)
    return value


def invalidate(paths=None, package_root=None, package_id=None, *, include_bundled=False):
    """Remove only objects owned by this workspace/package, including decorator entries."""
    paths = paths or WorkspacePaths.for_process()
    prefixes = {module_prefix(p, paths) for p in __import__("src.app.core.provider_catalog", fromlist=["get_catalog"]).get_catalog(paths).packages
                if p.origin != "python_distribution" and (include_bundled or p.origin != "bundled") and (package_root is None or p.root == Path(package_root).resolve()) and (package_id is None or p.id == package_id)}
    canonical_prefix = "src.plugins._workspace.p_" + hashlib.sha256((paths.identity + "\0" + str(package_id)).encode()).hexdigest()[:24] if package_id else None
    if canonical_prefix: prefixes.add(canonical_prefix)
    prefixes.update(name for name, (ws, root) in _OWNED.items()
                    if ws == str(paths.root) and (package_root is None or root == str(Path(package_root).resolve()))
                    and (canonical_prefix is None or name == canonical_prefix or name.startswith(canonical_prefix + '.')))
    for name in list(sys.modules):
        module = sys.modules.get(name)
        identity = getattr(module, "__name__", name)
        if any(name == prefix or name.startswith(prefix + ".") or identity == prefix or identity.startswith(prefix + ".") for prefix in prefixes): sys.modules.pop(name, None)
    for modname, attr in (("src.app.core.model_registry", "MODEL_REGISTRY"), ("src.app.core.agent_registry", "AGENT_REGISTRY"),
                          ("src.app.core.datamodule_registry", "DATAMODULE_REGISTRY"), ("src.app.core.eval_registry", "EVALUATOR_REGISTRY"),
                          ("src.app.core.plotter_registry", "PLOTTER_REGISTRY"), ("src.app.core.paradigm_loader", "_COMPONENT_REGISTRY"),
                          ("src.app.core.plugin_discovery", "ENVIRONMENT_REGISTRY")):
        module = sys.modules.get(modname)
        registry = getattr(module, attr, {})
        for key, obj in list(registry.items()):
            if any(getattr(obj, "__module__", "") == prefix or getattr(obj, "__module__", "").startswith(prefix + ".") for prefix in prefixes):
                registry.pop(key, None)
        if module and hasattr(module, "_DISCOVERY_COMPLETE"): module._DISCOVERY_COMPLETE = False
        if module and hasattr(module, "_MODEL_CANDIDATES"):
            for key, values in list(module._MODEL_CANDIDATES.items()):
                remaining = [obj for obj in values if not any(getattr(obj, "__module__", "").startswith(prefix) for prefix in prefixes)]
                if remaining: module._MODEL_CANDIDATES[key] = remaining
                else: module._MODEL_CANDIDATES.pop(key, None)
    for name in [name for name in _CONTEXT if name not in sys.modules]:
        _CONTEXT.pop(name, None)
    for key in list(_LOADED):
        if key[0] == str(paths.root) and (package_root is None or key[2] == str(Path(package_root).resolve())) and (package_id is None or key[1] == package_id): _LOADED.pop(key)
    from src.app.core.provider_catalog import _CATALOGS, _entrypoint_metadata
    from src.app.core.provider_discovery import invalidate_discovery_snapshot
    invalidate_discovery_snapshot()
    _CATALOGS.clear()
    _entrypoint_metadata.cache_clear()
    discovery = sys.modules.get("src.app.core.plugin_discovery")
    if discovery:
        discovery._DISCOVERY_CACHE.clear()
        discovery._DISCOVERY_PERFORMED = False
    importlib.invalidate_caches()


def find_provider(kind, selector, paths=None):
    """Resolve declared metadata, including algorithm variants, without executing code."""
    from src.app.core.provider_catalog import get_catalog
    paths = paths or WorkspacePaths.for_process()
    catalog = get_catalog(paths)
    resolved = catalog.resolve(kind, selector)
    if resolved is None and kind == "algorithm":
        keys = [key for p in catalog.packages for c in p.capabilities if c.kind == kind for key in (c.id, *c.aliases)
                if selector == key or selector.startswith(key + "_")]
        if keys:
            resolved = catalog.resolve(kind, max(keys, key=len))
    return resolved


def resolve_provider(kind, selector, paths=None):
    global _ACTIVE_WORKSPACE
    paths = paths or WorkspacePaths.for_process()
    if _ACTIVE_WORKSPACE and _ACTIVE_WORKSPACE != paths:
        invalidate(_ACTIVE_WORKSPACE)
    _ACTIVE_WORKSPACE = paths
    install_namespace_finder()
    resolved = find_provider(kind, selector, paths)
    return load_capability(*resolved, paths=paths) if resolved else None


def discover_kind(kind, paths=None):
    """Metadata discovery is lazy; selected providers load through resolve_provider."""
    from src.app.core.provider_catalog import get_catalog
    return [(p, c) for p in get_catalog(paths).packages for c in p.capabilities if c.kind == kind]


# Theta-owned worker bootstraps; they ship with the application, never with a workspace.
APPLICATION_BOOTSTRAPS = frozenset({"src/app/train.py", "src/app/pipeline/repeated_task.py"})


def resolve_resource(value, paths=None) -> Path:
    """Resolve an application bootstrap, an explicit package URI or a workspace input path."""
    from src.app.core.provider_catalog import get_catalog
    paths = paths or WorkspacePaths.for_process()
    value = str(value).replace("\\", "/")
    if value in APPLICATION_BOOTSTRAPS:
        return Path(paths.application / value)
    if value.startswith("package://"):
        package_id, _, relative = value[10:].partition("/")
        package = get_catalog(paths).package(package_id)
        if package is None: raise FileNotFoundError(f"Package {package_id!r} is not installed")
        candidate = package.resource(relative)
    else:
        candidate = Path(value)
        if not candidate.is_absolute(): candidate = paths.root / candidate
    return Path(candidate)


def _declared_dependencies(manifest):
    for value in (manifest.get("dependencies") or {}).get("components", []) or []:
        if isinstance(value, str): yield value, ""
        elif isinstance(value, dict) and isinstance(value.get("id"), str): yield value["id"], value.get("version") or ""


def module_owner(module_name, paths=None):
    """The catalog package whose package-relative module tree contains `module_name`, if any."""
    from src.app.core.provider_catalog import get_catalog
    paths = paths or WorkspacePaths.for_process()
    if not isinstance(module_name, str): return None
    for package in get_catalog(paths).packages:
        if package.entrypoint is not None: continue
        try: prefix = module_prefix(package, paths)
        except ValueError: continue
        if module_name == prefix or module_name.startswith(prefix + "."):
            return package
    return None


_CONFIGURED = object()  # requester marker: the configuration, not package code, chose the export


def _caller_paths(caller):
    """Provider code resolves packages in the workspace that loaded it."""
    parts = caller.split(".") if isinstance(caller, str) else []
    loaded = next((_CONTEXT[".".join(parts[:i])] for i in range(len(parts), 0, -1)
                   if ".".join(parts[:i]) in _CONTEXT), None)
    return loaded or WorkspacePaths.for_process()


class SelectedCapability:
    """A provider capability a configuration selected; `load()` imports its entry point."""

    def __init__(self, package, capability, paths):
        self._package, self._capability, self._paths = package, capability, paths
        self.package_id, self.id, self.kind = package.id, capability.id, capability.kind
        self.package_version = package.version
        self.metadata = dict(capability.metadata)

    @property
    def package_sha256(self):
        """Digest of the providing package's executable payload and stable metadata."""
        from src.app.core.provider_catalog import provider_hash
        return provider_hash(self._package)

    def load(self):
        return load_capability(self._package, self._capability, paths=self._paths)

    def __repr__(self):
        return f"SelectedCapability({self.kind}:{self.id} from {self.package_id})"


def selected_capability(kind, selector, *, paths=None):
    """The capability that provides `selector` for `kind` in the workspace, or None.

    This is the resolution the host uses for configured selectors, including explicit owner
    overrides; ambiguous selectors raise DuplicateProvider.
    """
    from src.app.core.provider_catalog import get_catalog
    if paths is None:
        paths = _caller_paths(sys._getframe(1).f_globals.get("__name__"))
    resolved = get_catalog(paths).resolve(kind, str(selector))
    return SelectedCapability(*resolved, paths) if resolved else None


def configured_export(reference, *, paths=None):
    """Load the declared export a configuration value names as `export://<package>/<name>`.

    The configuration's author selected the package, so the calling package need not declare
    it as a dependency. Missing packages and undeclared names raise ImportError.
    """
    package_id, _, name = str(reference).removeprefix("export://").partition("/")
    if not str(reference).startswith("export://") or not package_id or not name:
        raise ValueError(f"A configured export must be written 'export://<package>/<name>', not {reference!r}")
    if paths is None:
        paths = _caller_paths(sys._getframe(1).f_globals.get("__name__"))
    return provider_export(package_id, name, paths=paths, requester=_CONFIGURED)


def provider_export(package_id, name, *, paths=None, requester=None):
    """Load a dependency's declared public export (manifest `exports`).

    When called from provider code, the calling package must declare `package_id` in
    `dependencies.components`; a declared version constraint must match the installed
    version. Host code (no owning package) may load any declared export.
    """
    from src.app.core.provider_catalog import get_catalog
    caller = sys._getframe(1).f_globals.get("__name__")
    if paths is None:
        paths = _caller_paths(caller)
    if requester is _CONFIGURED:
        requester = None
    elif requester is None:
        requester = module_owner(caller, paths)
    catalog = get_catalog(paths)
    package = catalog.package(package_id)
    if requester is not None and requester.id != package_id:
        declared = dict(_declared_dependencies(requester.manifest))
        if package_id not in declared:
            raise ImportError(f"Provider {requester.id!r} uses {package_id}:{name} but does not declare "
                              f"{package_id!r} in dependencies.components")
        if package is not None and declared[package_id]:
            from packaging.specifiers import InvalidSpecifier, SpecifierSet
            try: allowed = package.version in SpecifierSet(declared[package_id])
            except InvalidSpecifier as exc:
                raise ImportError(f"Provider {requester.id!r} declares an invalid version for {package_id!r}: {exc}") from exc
            if not allowed:
                raise ImportError(f"Provider {requester.id!r} requires {package_id} {declared[package_id]}, "
                                  f"but {package.version} is installed")
    if package is None:
        raise ImportError(f"Required provider package {package_id!r} is not installed in {paths.root}")
    exports = package.manifest.get("exports") or {}
    target = exports.get(name) if isinstance(exports, dict) else None
    if not isinstance(target, str) or ":" not in target:
        available = ", ".join(sorted(exports)) if isinstance(exports, dict) and exports else "none"
        raise ImportError(f"Package {package_id!r} does not export {name!r} (declared exports: {available})")
    file, _, attribute = target.partition(":")
    value = load_module(package, file, paths=paths)
    for part in attribute.split("."):
        value = getattr(value, part)
    return value


class _NamespaceLoader(importlib.abc.Loader):
    def __init__(self, package, relative, paths): self.package, self.relative, self.paths = package, relative, paths
    def create_module(self, spec): return load_module(self.package, self.relative, paths=self.paths)
    def exec_module(self, module): pass


class _NamespaceFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "src.plugins._workspace":
            return importlib.util.spec_from_loader(fullname, loader=None, is_package=True)
        if fullname.startswith("src.plugins._workspace."):
            from src.app.core.provider_catalog import get_catalog
            paths = WorkspacePaths.for_process()
            for package in get_catalog(paths).packages:
                if package.origin in ("bundled", "python_distribution"): continue
                prefix = module_prefix(package, paths)
                if fullname == prefix or fullname.startswith(prefix + "."):
                    suffix = fullname[len(prefix):].strip(".").replace(".", "/")
                    source = package.root / suffix if suffix else package.root
                    if source.is_dir():
                        if not (source / "__init__.py").is_file():
                            return importlib.util.spec_from_loader(fullname, loader=None, is_package=True)
                        source /= "__init__.py"
                    else: source = source.with_suffix(".py")
                    if source.is_file():
                        return importlib.util.spec_from_loader(fullname, _NamespaceLoader(package, source.relative_to(package.root).as_posix(), paths), is_package=source.name == "__init__.py")
            return None
        return None


def install_namespace_finder():
    if not any(isinstance(f, _NamespaceFinder) for f in sys.meta_path): sys.meta_path.insert(0, _NamespaceFinder())


def environment_resource(environment, relative, paths=None):
    from src.app.core.provider_catalog import get_catalog
    paths = paths or WorkspacePaths.for_process()
    selected = get_catalog(paths).resolve("env", str(environment))
    if selected is None: raise FileNotFoundError(f"No declared environment provider: {environment}")
    package, cap = selected
    resource_root = cap.metadata.get("resource_root")
    if resource_root is None: raise FileNotFoundError(f"Environment {environment} has no declared resource_root")
    candidate = package.resource(str(Path(resource_root) / relative))
    if not candidate.is_file(): raise FileNotFoundError(f"Environment resource is missing: {candidate}")
    return candidate


def resource_entries(name, *, paths=None):
    """Entry ID -> directory of a workspace resource packages declare (``workspace_resources``)."""
    from src.app.core.workspace_resources import entries
    if paths is None:
        paths = _caller_paths(sys._getframe(1).f_globals.get("__name__"))
    return entries(name, paths)


def resource_entry(name, entry_id, *, paths=None):
    """The directory of one entry of a declared workspace resource."""
    from src.app.core.workspace_resources import entry
    if paths is None:
        paths = _caller_paths(sys._getframe(1).f_globals.get("__name__"))
    return entry(name, entry_id, paths)
