"""Terminal adapter for the same development operations used by the desktop."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.app.workspace import PROJECT_ROOT, WorkspacePaths

from .development import ComponentDevelopment

SCAFFOLD_KINDS = ("telemetry_sink", "plugin", "model", "algorithm", "env", "datamodule", "evaluator", "plotter",
                  "monitor", "site")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="theta component", description="Inspect, install, copy and configure native Theta packages.")
    parser.add_argument("--root", type=Path, help="Selected workspace root.")
    parser.add_argument("--data-dir", type=Path, help="Selected state directory.")
    commands = parser.add_subparsers(dest="command", required=True)
    inventory = commands.add_parser("inventory", help="Read-only provider/ownership inventory (never imports implementations)")
    inventory.add_argument("--out", type=Path)
    install = commands.add_parser("install", aliases=["update"], help="Install/update a local archive into managed storage")
    install.add_argument("archive", type=Path)
    install.add_argument("--no-dependencies", action="store_true")
    commands.add_parser("uninstall", help="Remove a managed package while retaining edits").add_argument("component")
    commands.add_parser("archive-authored", help="Explicitly archive a user implementation").add_argument("component")
    commands.add_parser("restore-authored", help="Explicitly restore an archived user implementation").add_argument("component")
    commands.add_parser("list", help="List installed components without importing their Python code; "
                        "packages that cannot be read are reported on stderr")
    new = commands.add_parser("new", help="Scaffold a component. telemetry_sink and plugin create a package folder "
                              "(or add to the package already there); with --path it may be anywhere")
    new.add_argument("kind", choices=SCAFFOLD_KINDS)
    new.add_argument("name")
    new.add_argument("--path", type=Path, help="Package folder for telemetry_sink and plugin (default: the workspace's packages/NAME)")
    new.add_argument("--author", default="")
    new.add_argument("--description", default="")
    commands.add_parser("link", help="Use a package folder outside the workspace as an authored package, read "
                        "live from where it is").add_argument("folder", type=Path)
    commands.add_parser("unlink", help="Stop using a linked package (its folder or package ID); the folder is "
                        "left as it is").add_argument("package")
    commands.add_parser("check", help="Run the installer's checks on a package folder or archive without installing "
                        "it; exits 1 when it finds problems").add_argument("folder", type=Path)
    extension = commands.add_parser("extension", help="Inspect or change workspace extension enablement")
    extension.add_argument("action", choices=("status", "enable", "disable"))
    extension.add_argument("kind")
    extension.add_argument("selector")
    inspect = commands.add_parser("inspect")
    inspect.add_argument("component", help="Component ID or workspace-relative source/config path")
    copy = commands.add_parser("copy", help="Create an independent editable model component")
    copy.add_argument("component")
    copy.add_argument("new_id")
    copy.add_argument("--name")
    context = commands.add_parser("context", help="Generate development context outside the installed payload")
    context.add_argument("component")
    export = commands.add_parser("export", help="Write a package's installable archive")
    export.add_argument("component", help="Package ID or package folder")
    export.add_argument("--out", type=Path, required=True)
    export.add_argument("--version", help="Release as this version; an authored package's manifest is updated to match")
    export.add_argument("--author", help="Replace the declared author in the archive")
    config = commands.add_parser("config", help="Manage user YAML and explicitly copy package defaults")
    config_commands = config.add_subparsers(dest="config_command", required=True)
    for command in ("show", "validate"):
        config_commands.add_parser(command).add_argument("path")
    config_commands.add_parser("override", help="Create an editable full profile in the workspace config tree").add_argument("selector")
    profile_copy = config_commands.add_parser("copy", help="Copy a YAML profile; implementation remains shared")
    profile_copy.add_argument("source")
    profile_copy.add_argument("destination")
    configure = config_commands.add_parser("set", help="Apply dotted KEY=YAML assignments; serializes YAML, preserving opening comments")
    configure.add_argument("path")
    configure.add_argument("assignments", nargs="+")
    validate = commands.add_parser("validate-experiment", help="Use the pipeline's composition and preflight without running training")
    validate.add_argument("experiment")
    validate.add_argument("overrides", nargs="*")
    args = parser.parse_args(argv)
    # An author's package folder needs no workspace to be checked or scaffolded into.
    if args.command == "check" or (args.command == "new" and args.path is not None and args.kind in ("telemetry_sink", "plugin")):
        try:
            if args.command == "check":
                result = ComponentDevelopment.check(args.folder)
            else:
                result = ComponentDevelopment(WorkspacePaths(Path.cwd())).new(
                    args.kind, args.name, args.path, author=args.author, description=args.description)
        except Exception as exc:
            print(json.dumps({"error": str(exc), "type": type(exc).__name__}), file=sys.stderr)
            return 2
        print(json.dumps(result, indent=2, default=str))
        return 1 if result.get("problems") else 0
    try:
        root = WorkspacePaths.for_process().root if args.root is None else args.root
        paths = WorkspacePaths(root, args.data_dir)
        _ = paths.identity
        service = ComponentDevelopment(paths)
        if args.command in ("install", "update"):
            from src.app.components.archive import component_from_archive
            component = component_from_archive(args.archive)
            service.installer.install(component, install_dependencies=not args.no_dependencies)
            result = {"id": component.id, "version": component.version, "root": str(service.installer.resolve_target_dir(component)),
                      "origin": "local_archive", "retained_edits": component.extra.get("retained_edits", [])}
        elif args.command == "uninstall":
            from src.app.components.models import HubComponent
            from src.app.core.provider_catalog import get_catalog
            package = get_catalog(service.paths).package(args.component)
            if package is None: raise ValueError(f"Unknown package {args.component!r}")
            result = {"id": package.id, "removed": service.installer.uninstall(HubComponent.from_dict(package.manifest))}
        elif args.command in ("archive-authored", "restore-authored"):
            from src.app.components.models import HubComponent
            from src.app.services.local_components import LocalComponents
            local = LocalComponents(service.paths)
            if args.command == "archive-authored":
                manifest, meta = service._resolve(args.component)
                local.archive_authored(HubComponent.from_dict(meta), service.installer)
            else:
                record = local.state()['records'].get(args.component)
                if not record or record.get('source') != 'local': raise ValueError('No retained authored implementation with that ID')
                meta = json.loads((Path(record['package']) / '.theta_component.json').read_text())
                local.restore_authored(HubComponent.from_dict(meta))
            result = {"id": args.component, "action": args.command}
        elif args.command == "extension":
            from dataclasses import asdict

            from src.app.core.contributions import ContributionRegistry
            registry = ContributionRegistry(service.paths)
            if args.action != "status":
                registry.set_enabled(args.kind, args.selector, args.action == "enable")
            result = {"kind": args.kind, "selector": args.selector,
                      **asdict(registry.status(args.kind, args.selector))}
        elif args.command == "inventory":
            from src.app.core.provider_catalog import ProviderCatalog
            result = ProviderCatalog(service.paths).inventory()
            if args.out:
                args.out.write_text(json.dumps(result, indent=2, default=str) + "\n")
                result = {"report":str(args.out)}
        elif args.command == "list":
            from src.app.core.provider_catalog import get_catalog
            for problem in get_catalog(service.paths).diagnostics:
                print(problem, file=sys.stderr)
            result = service.list()
        elif args.command == "new":
            result = service.new(args.kind, args.name, args.path, author=args.author, description=args.description)
        elif args.command == "link":
            result = service.link(args.folder)
        elif args.command == "unlink":
            result = service.unlink(args.package)
        elif args.command == "inspect":
            result = service.inspect(args.component)
        elif args.command == "copy":
            path = service.copy(args.component, args.new_id, args.name)
            result = {"config": str(path), "component": service.inspect(args.new_id)}
        elif args.command == "context":
            from src.app.services.local_components import LocalComponents
            info = service.inspect(args.component)
            primary = next((p["path"] for p in info["profiles"] if p["exists"]), info["manifest"])
            _, path = LocalComponents(service.paths).context(primary)
            result = {"context": str(path)}
        elif args.command == "export":
            from src.app.services.component_exporter import ComponentExporter, ComponentExportOptions
            exported = ComponentExporter(service.paths).export(args.component, ComponentExportOptions(
                output_path=args.out, version=args.version, author=args.author))
            if not exported.success:
                raise ValueError(exported.error)
            result = {"archive": str(exported.export_path), "id": exported.manifest["id"],
                      "version": exported.manifest["version"]}
        elif args.command == "validate-experiment":
            result = service.validate_experiment(args.experiment, args.overrides)
        elif args.config_command == "override":
            result = {"config": str(service.configs.create_override(args.selector))}
        elif args.config_command == "copy":
            result = {"config": str(service.configs.copy(args.source, args.destination))}
        elif args.config_command == "set":
            result = {"config": str(service.configs.configure(args.path, args.assignments))}
        elif args.config_command == "validate":
            result = service.validate_profile(args.path)
        else:
            path, text, data = service.configs.read(args.path)
            owner = service.installer.find_component_for_path(path)
            result = {"path": str(path), "text": text, "data": data, "component": owner.get("id") if owner else None,
                      "read_only": service.installer.is_installed_file(path)}
        print(json.dumps(result, indent=2, default=str))
        return 0
    except Exception as exc:
        print(json.dumps({"error": str(exc), "type": type(exc).__name__}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
