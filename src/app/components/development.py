"""Inspection and development operations without Qt or importing component code."""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

from src.app.core.provider_discovery import provider_discovery_snapshot
from src.app.workspace import WorkspacePaths

from .configuration import ConfigurationFiles
from .installer import HubInstaller


class ComponentDevelopment:
    def __init__(self, workspace=None):
        self.paths = workspace if isinstance(workspace, WorkspacePaths) else WorkspacePaths(workspace) if workspace else WorkspacePaths.for_process()
        self.installer = HubInstaller(self.paths.root, self.paths.data_dir)
        self.configs = ConfigurationFiles(self.paths)

    def _records(self):
        from src.app.core.provider_catalog import get_catalog
        return [(p.root / ".theta_component.json", {**p.manifest, "origin": p.origin, "writable": p.writable})
                for p in get_catalog(self.paths).packages if p.origin != "python_distribution"]

    def _resolve(self, reference):
        reference = str(reference)
        candidates = []
        for manifest, data in self._records():
            if reference == data["id"]:
                candidates.append((manifest, data))
        if not candidates:
            path = Path(reference).expanduser()
            if not path.is_absolute():
                path = self.paths.root / path
            path = path.resolve()
            for manifest, data in self._records():
                configs = [*data.get("config_paths", []), *data.get("user_config_paths", [])]
                if data.get("config_path"):
                    configs.append(data["config_path"])
                files = {self.paths.config_location(p).resolve() for p in configs}
                files |= {(self.paths.root / p).resolve() for p in data.get("installed_files", [])}
                if path == manifest.parent or manifest.parent in path.parents or path in files:
                    candidates.append((manifest, data))
        if len(candidates) != 1:
            detail = ", ".join(str(manifest) for manifest, _ in candidates)
            raise ValueError(f"{'Ambiguous' if candidates else 'Unknown'} component {reference!r}" + (f": {detail}" if detail else ""))
        return candidates[0]

    # ── authoring a package in a folder of its own ──────────────────────────

    @staticmethod
    def _package_folder(folder):
        root = Path(folder).expanduser().resolve()
        manifest = root / ".theta_component.json"
        if not manifest.is_file():
            raise ValueError(f"{root} has no .theta_component.json; create one with `theta component new`")
        return root, json.loads(manifest.read_text())

    def new(self, kind, name, folder=None, *, author="", description=""):
        """Scaffold a component; a package kind (telemetry_sink, plugin) may go in any folder."""
        from src.app.services.plugin_scaffolder import PluginScaffolder, ScaffoldOptions
        options = ScaffoldOptions(name=name, kind=kind, author=author, description=description,
                                  output_dir=Path(folder) if folder else None)
        result = PluginScaffolder(self.paths).scaffold(options)
        if not result.success:
            raise ValueError(result.error)
        return {"id": result.component_id, "folder": str(result.target_dir),
                "files": [str(path) for path in result.created_files]}

    def _write_links(self, folders):
        from src.app.workspace import WORKSPACE_LAYOUT
        path = self.paths.root / WORKSPACE_LAYOUT["links"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"packages": [str(folder) for folder in folders]}, indent=2) + "\n")

    def link(self, folder):
        """Use a package folder outside the workspace as an authored package, read live from where it is."""
        from src.app.components.archive import validate_native_package
        from src.app.core.provider_catalog import get_catalog
        root, meta = self._package_folder(folder)
        if root.is_relative_to(self.paths.root):
            raise ValueError(f"{root} is inside the workspace, which finds its packages without a link")
        validate_native_package(meta, root)
        linked = list(self.paths.linked_packages)
        if root in linked:
            return {"id": meta["id"], "linked": str(root)}
        existing = get_catalog(self.paths).package(meta["id"])
        if existing is not None:
            raise ValueError(f"Package {meta['id']!r} already comes from {existing.root} ({existing.origin}); "
                             "uninstall it or give this package another ID")
        self._write_links([*linked, root])
        return {"id": meta["id"], "linked": str(root)}

    def unlink(self, reference):
        """Stop using a linked folder, named by its path or its package ID. The folder is left as it is."""
        from src.app.core.provider_catalog import get_catalog
        linked = list(self.paths.linked_packages)
        path = Path(reference).expanduser().resolve()
        package = get_catalog(self.paths).package(str(reference))
        matches = [folder for folder in linked if folder == path or (package is not None and folder == package.root)]
        if not matches:
            raise ValueError(f"No linked package {reference!r}; linked: {', '.join(map(str, linked)) or 'none'}")
        self._write_links([folder for folder in linked if folder not in matches])
        return {"unlinked": [str(folder) for folder in matches]}

    @classmethod
    def check(cls, folder):
        """The installer's checks on a package folder or archive, without installing it. Needs no workspace."""
        import tempfile

        from src.app.components.archive import extract
        source = Path(folder).expanduser()
        if source.is_file():
            with tempfile.TemporaryDirectory(prefix="theta-check-") as temporary:
                result = cls.check(extract(source, Path(temporary)))
            return {**result, "folder": str(source.resolve())}
        return cls._check_folder(source)

    @classmethod
    def _check_folder(cls, folder):
        from src.app.components.archive import validate_native_package
        from src.app.components.sdk_boundary import package_errors, undeclared_imports
        from src.app.distribution import application_project
        root, meta = cls._package_folder(folder)
        problems = []
        try:
            validate_native_package(meta, root)
        except (ValueError, TypeError, OSError) as exc:
            problems.append(str(exc))
        else:
            problems += package_errors(meta, root)
            problems += undeclared_imports(meta, root, application_project(extras=("gui",))[1])
        return {"id": meta.get("id"), "version": meta.get("version"), "folder": str(root),
                "capabilities": [f"{c.get('kind')}:{c.get('id')}" for c in meta.get("capabilities", [])],
                "problems": problems}

    @provider_discovery_snapshot()
    def list(self):
        ids = sorted({data["id"] for _, data in self._records()})
        return [self.inspect(component_id) for component_id in ids]

    @provider_discovery_snapshot()
    def inspect(self, reference):
        manifest, meta = self._resolve(reference)
        configs = list(meta.get("payload", {}).get("configs", {}))
        profiles = []
        for selector in configs:
            resolved = self.paths.config_resolver().resolve(selector, required=True)
            profiles.append({"path": str(resolved.file), "selector": str(Path(selector).with_suffix("")),
                             "exists": resolved.file.is_file(), "read_only": self.installer.is_installed_file(resolved.file),
                             "origin": resolved.origin, "overridden": resolved.overridden})
        registrations = []
        digest = hashlib.sha256()
        for source in sorted(manifest.parent.rglob("*.py")):
            if "__pycache__" in source.parts:
                continue
            raw = source.read_bytes()
            digest.update(source.relative_to(manifest.parent).as_posix().encode() + b"\0" + raw + b"\0")
            tree = ast.parse(raw, filename=str(source))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id.startswith("register_"):
                    registrations.append({"file": str(source), "line": node.lineno, "call": ast.unparse(node),
                                          "function": node.func.id,
                                          "names": [arg.value for arg in node.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)]})
        return {"id": meta["id"], "name": meta.get("name", meta["id"]), "kind": meta.get("kind"),
                "version": meta.get("version"), "source": str(manifest.parent), "manifest": str(manifest),
                "origin": meta.get("origin", "user"),
                "read_only": self.installer.is_installed_file(manifest), "profiles": profiles,
                "registrations": registrations, "source_digest": digest.hexdigest(),
                "dependencies": meta.get("dependencies", {}), "parent": meta.get("parent"),
                "copy_supported": True, "writable": meta.get("writable", False)}

    def copy(self, reference, new_id, name=None):
        from src.app.services.local_components import LocalComponents

        manifest, meta = self._resolve(reference)
        info = self.inspect(reference)
        from src.app.components.forking import fork_package
        return fork_package(self.paths, meta["id"], new_id, name)

    @provider_discovery_snapshot()
    def validate_profile(self, path, *, effective_data=None):
        """Validate YAML/schema and report the exact source for a model selector.

        This is static preflight. It deliberately does not import or execute a
        developer's Python implementation to inspect it.
        """
        path, _, data = self.configs.read(path)
        if effective_data is not None:
            data = effective_data
        result = {"path": str(path), "validation": "static", "components": []}
        selector_key = next((key for key in self.paths.config_resolver().selectors()
                             if self.paths.resolve_config(key) == path), None)
        if selector_key is None:
            raise ValueError(f"Not an effective workspace profile: {path}")
        if selector_key.split("/", 1)[0] == "model":
            selector = data.get("architecture") or data.get("name") or data.get("type")
            if not isinstance(selector, str):
                raise ValueError(f"Model profile needs an architecture, name, or type selector: {path}")
            from src.app.core.provider_catalog import get_catalog
            selected = get_catalog(self.paths).resolve('model', selector)
            if selected is None: raise ValueError(f"No declared model provider for {selector!r}")
            package, capability = selected
            candidates = [(self.inspect(package.id), package.manifest)]
            info, meta = candidates[0]
            schema = self.paths.config_resolver().resolve(selector_key, required=True).schema
            if not schema:
                declared = meta.get("parameter_schema") or {}
                schema = declared.get("x-theta-config-schemas", {}).get(selector_key, declared)
            from jsonschema import Draft202012Validator
            Draft202012Validator.check_schema(schema)
            Draft202012Validator(schema).validate(data)
            result["components"].append({**info, "selector": selector})
        else:
            # The selector's owner validates both its own file and a user override of it.
            resolved = self.paths.config_resolver().resolve(selector_key, required=True)
            if resolved.package is not None:
                from jsonschema import Draft202012Validator
                schema = resolved.schema or {}
                Draft202012Validator.check_schema(schema)
                Draft202012Validator(schema).validate(data)
                result["components"].append(self.inspect(resolved.package.id))
        return result

    @provider_discovery_snapshot()
    def validate_experiment(self, experiment, overrides=()):
        from src.app.pipeline.compose import compose_experiment, effective_config, method_plans, validate_composed

        composed = compose_experiment(experiment, list(overrides), workspace=self.paths)
        notices = validate_composed(composed)
        resolved = []
        for name, plan in method_plans(composed).items():
            # Inspect the same method-level overrides training receives, so an
            # explicit runtime selector override cannot be misreported as the
            # original profile's implementation.
            launch_overrides = [arg for arg in plan["train_overrides"] if not arg.startswith("+experiment=")]
            actual = compose_experiment(composed.experiment, launch_overrides, workspace=self.paths)
            effective = effective_config(actual.cfg)
            choices = actual.cfg.get("hydra", {}).get("runtime", {}).get("choices", {})
            for kind in ("model", "agent", "env", "data", "eval", "plot"):
                selected = choices.get(kind) or plan["settings"].get(kind)
                if isinstance(selected, dict):
                    selected = selected.get("base") or selected.get("name") or selected.get("architecture")
                if not isinstance(selected, str) or not selected:
                    continue
                profile = self.paths.resolve_config(f"{kind}/{selected}.yaml")
                if not profile.is_file():
                    continue
                item = {"method": name, "kind": kind, "profile": str(profile)}
                if kind == "model":
                    item.update(self.validate_profile(profile, effective_data=effective.get("model")))
                    item["effective_parameters"] = effective.get("model")
                else:
                    owner = self.installer.find_component_for_path(profile)
                    item["components"] = [self.inspect(owner["id"])] if owner else []
                resolved.append(item)
        return {"experiment": composed.experiment, "validation": "configuration preflight; no training executed",
                "notices": notices, "resolved_components": resolved,
                "config": effective_config(composed.cfg)}
