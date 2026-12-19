"""Create workspaces and import research from a folder in the previous layout.

``theta workspace init PATH`` creates an empty workspace. ``theta workspace import SOURCE
TARGET`` moves the research of a folder that keeps it in ``src/usr`` (and its ``.thetaide``
state) into a new workspace. Import is a dry run unless ``--apply`` is given: it lists every
move, every config file it would rewrite and every file that still names the old paths.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from src.app.workspace import (
    COMPONENT_DIRECTORIES,
    LAYOUT_VERSION,
    WORKSPACE_LAYOUT,
    WorkspacePaths,
    create_identity,
    workspace_layout,
)
from src.app.workspace_guidance import write_guidance

# Folders every new workspace starts with; empty ones keep a .gitkeep so Git records them.
TEMPLATE_DIRECTORIES = tuple(dict.fromkeys((
    *(workspace_layout(name) for name in ("config", "datasets", "results", "discussion", "docs")),
    *(workspace_layout("config", group) for group in ("agent", "data", "env", "eval", "experiment", "model")),
    *(workspace_layout(kind) for kind in COMPONENT_DIRECTORIES),
)))
GITIGNORE = f"""\
# Run output and data stay on this machine.
/{workspace_layout("results")}/
/{workspace_layout("datasets")}/
# Theta's local state. The workspace identity and provider selection are shared.
/{WORKSPACE_LAYOUT["state"]}/*
!/{WORKSPACE_LAYOUT["identity"]}
!/{WORKSPACE_LAYOUT["state"]}/provider_overrides.json
!/{WORKSPACE_LAYOUT["state"]}/extensions.json
__pycache__/
.DS_Store
"""


def init(path, *, workspace_id=None):
    """Create a workspace at ``path`` (a new or empty folder) and return its root."""
    root = Path(path).expanduser().resolve()
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError(f"Choose a new or empty folder for the workspace: {root}")
    for relative in TEMPLATE_DIRECTORIES:
        (root / relative).mkdir(parents=True, exist_ok=True)
        if relative not in (workspace_layout("results"), workspace_layout("datasets")):
            (root / relative / ".gitkeep").touch()
    (root / ".gitignore").write_text(GITIGNORE)
    create_identity(root, workspace_id)
    write_guidance(WorkspacePaths(root))
    return root


# The previous layout, named only here: research under src/usr, state in .thetaide.
PREVIOUS_RESEARCH = Path("src/usr")
PREVIOUS_STATE = Path(".thetaide")
# Application state that stays with the application, not the workspace.
APPLICATION_STATE = ("ThetaIDE.app",)
REWRITTEN_SUFFIXES = (".yaml", ".yml")
REPORTED_SUFFIXES = (".py", ".yaml", ".yml", ".json", ".toml", ".md", ".tex", ".sh", ".cfg", ".txt")
REPORT_LIMIT_BYTES = 2_000_000


@dataclass
class ImportPlan:
    source: Path
    target: Path
    moves: list = field(default_factory=list)        # (source path, target path, files, bytes)
    rewrites: list = field(default_factory=list)     # (target-relative path, occurrences)
    collection: Path | None = None                   # collection.json whose package paths move
    stale: list = field(default_factory=list)        # (target-relative path, occurrences), left as is
    conflicts: list = field(default_factory=list)
    workspace_id: str = ""
    same_filesystem: bool = True
    backup: Path = field(default_factory=lambda: Path(workspace_layout("state", "import-backup"))
                       / datetime.now().strftime("%Y%m%dT%H%M%S"))

    @property
    def files(self): return sum(item[2] for item in self.moves)

    @property
    def bytes(self): return sum(item[3] for item in self.moves)


def _measure(path):
    if path.is_symlink() or path.is_file(): return 1, path.lstat().st_size
    files = size = 0
    for current, children, names in os.walk(path):
        for name in names:
            files += 1
            size += Path(current, name).lstat().st_size
        files += sum(1 for child in children if Path(current, child).is_symlink())
    return files, size


def _text_files(root):
    for current, children, names in os.walk(root):
        children[:] = [c for c in children if c not in ("__pycache__", ".git", "node_modules")]
        for name in names:
            path = Path(current, name)
            if path.suffix in REPORTED_SUFFIXES and not path.is_symlink():
                try:
                    if path.stat().st_size <= REPORT_LIMIT_BYTES: yield path
                except OSError: continue


def _occupied(path):
    return path.exists() and (not path.is_dir() or any(path.iterdir()))


def plan_import(source, target):
    """Everything an import would do, without touching a file."""
    source, target = Path(source).expanduser().resolve(), Path(target).expanduser().resolve()
    research, state = source / PREVIOUS_RESEARCH, source / PREVIOUS_STATE
    if not research.is_dir():
        raise ValueError(f"No {PREVIOUS_RESEARCH} to import in {source}")
    identity = state / "workspace.json"
    previous = json.loads(identity.read_text()) if identity.is_file() else {}
    plan = ImportPlan(source, target, workspace_id=previous.get("id", ""))
    if _occupied(target):
        plan.conflicts.append(f"{target} exists and is not empty")
    if target.is_relative_to(source) and target != source:
        plan.conflicts.append(f"{target} is inside the folder being imported")
    probe = target if target.exists() else next(p for p in target.parents if p.exists())
    plan.same_filesystem = probe.stat().st_dev == research.stat().st_dev
    names = set()
    for child in sorted(research.iterdir()):
        if child.name == ".gitkeep": continue
        plan.moves.append((child, target / child.name, *_measure(child)))
        names.add(child.name)
    if state.is_dir():
        for child in sorted(state.iterdir()):
            if child.name in APPLICATION_STATE or child.name == "workspace.json": continue
            plan.moves.append((child, target / WORKSPACE_LAYOUT["state"] / child.name, *_measure(child)))
    for clash in sorted(names & {WORKSPACE_LAYOUT["state"], ".gitignore", ".git"}):
        plan.conflicts.append(f"{research / clash} would replace the workspace's own {clash}")
    collection = state / "components" / "collection.json"
    if collection.is_file(): plan.collection = collection
    old = PREVIOUS_RESEARCH.as_posix() + "/"
    for path in _text_files(research):
        try: text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError): continue
        count = text.count(old)
        if not count: continue
        relative = path.relative_to(research)
        rewritable = (path.suffix in REWRITTEN_SUFFIXES and relative.parts[0] in
                      (workspace_layout("config"), workspace_layout("site")))
        (plan.rewrites if rewritable else plan.stale).append((relative.as_posix(), count))
    return plan


def describe(plan):
    lines = [f"Import {plan.source / PREVIOUS_RESEARCH} into the workspace {plan.target}",
             f"  workspace id: {plan.workspace_id or '(new)'}; layout {LAYOUT_VERSION}",
             f"  {'moves' if plan.same_filesystem else 'copies'} {len(plan.moves)} entries, "
             f"{plan.files} files, {plan.bytes / 1e9:.2f} GB"
             + ("" if plan.same_filesystem else " (another file system: the source stays as it is)")]
    if plan.same_filesystem:
        lines.append(f"  backup: hard links of every moved file in {plan.target / plan.backup}")
    lines.append("Moves:")
    lines += [f"  {s.relative_to(plan.source)} -> {t.relative_to(plan.target)}  ({n} files, {b / 1e6:.1f} MB)"
              for s, t, n, b in plan.moves]
    if plan.collection:
        lines.append(f"Updates the component collection's package paths ({WORKSPACE_LAYOUT['state']}/components/collection.json)")
    if plan.rewrites:
        lines.append(f"Rewrites {PREVIOUS_RESEARCH.as_posix()}/ out of {len(plan.rewrites)} config files:")
        lines += [f"  {path}  ({count})" for path, count in plan.rewrites]
    recorded = (workspace_layout("results"), workspace_layout("datasets"))
    authored = [(path, count) for path, count in plan.stale if path.split("/")[0] not in recorded]
    if authored:
        lines.append(f"Leaves {len(authored)} authored files that still name {PREVIOUS_RESEARCH.as_posix()} (edit by hand):")
        lines += [f"  {path}  ({count})" for path, count in authored]
    for folder in recorded:
        count = sum(1 for path, _ in plan.stale if path.split("/")[0] == folder)
        if count:
            lines.append(f"Leaves {count} files in {folder}/ as written: run records keep the paths they were made with.")
    if plan.conflicts:
        lines.append("Conflicts (nothing will move):")
        lines += [f"  {item}" for item in plan.conflicts]
    return "\n".join(lines)


def _link_tree(source, destination):
    """A hard-link copy of ``source``: bytes stay shared, so it costs no space."""
    if source.is_symlink():
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(os.readlink(source), destination)
    elif source.is_file():
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.link(source, destination)
    else:
        shutil.copytree(source, destination, symlinks=True, copy_function=os.link)


def _write_rewrite(path, text):
    """Rewrite through a new file, so a hard-linked backup keeps the original bytes."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(text.encode("utf-8"))
            stream.close()
            shutil.copymode(path, temporary)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def apply_import(plan):
    if plan.conflicts:
        raise ValueError("Import has conflicts:\n" + "\n".join(plan.conflicts))
    target = plan.target
    if _occupied(target):
        raise ValueError(f"{target} exists and is not empty")
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{target.name}-import-", dir=target.parent))
    moved = []
    try:
        _prepare_import(plan, stage)
        if plan.same_filesystem:
            for source, _, _, _ in plan.moves:
                backup = stage / plan.backup / source.relative_to(plan.source)
                backup.parent.mkdir(parents=True, exist_ok=True)
                source.rename(backup)
                moved.append((source, backup))
        if target.exists():
            target.rmdir()  # Fails if another process populated the destination.
        stage.rename(target)
    except BaseException:
        try:
            for source, backup in reversed(moved):
                backup.rename(source)
        except OSError as exc:
            raise RuntimeError(f"Import could not restore the source. Recovery files are in {stage}") from exc
        shutil.rmtree(stage)
        raise
    return target


def _prepare_import(plan, stage):
    # Prepare the complete workspace before moving anything out of the source.
    # Same-disk files share bytes with the originals, which become the backup.
    for source, destination, _, _ in plan.moves:
        staged = stage / destination.relative_to(plan.target)
        staged.parent.mkdir(parents=True, exist_ok=True)
        if plan.same_filesystem:
            _link_tree(source, staged)
        elif source.is_dir() and not source.is_symlink():
            shutil.copytree(source, staged, symlinks=True)
        else:
            shutil.copy2(source, staged, follow_symlinks=False)
    for relative in TEMPLATE_DIRECTORIES:
        (stage / relative).mkdir(parents=True, exist_ok=True)
    (stage / ".gitignore").write_text(GITIGNORE)
    create_identity(stage, plan.workspace_id or None)
    research = (plan.source / PREVIOUS_RESEARCH).as_posix() + "/"
    old_relative = PREVIOUS_RESEARCH.as_posix() + "/"
    for relative, _ in plan.rewrites:
        path = stage / relative
        text = path.read_bytes().decode("utf-8")
        _write_rewrite(path, text.replace(research, "").replace(old_relative, ""))
    if plan.collection:
        collection = stage / workspace_layout("state", "components", "collection.json")
        text = collection.read_bytes().decode("utf-8")
        _write_rewrite(collection, text.replace(str(plan.source / PREVIOUS_STATE), str(plan.target / WORKSPACE_LAYOUT["state"])))
    write_guidance(WorkspacePaths(stage))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="theta workspace", description="Create and import Theta workspaces.")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("init", help="Create an empty workspace in a new or empty folder")
    create.add_argument("path")
    imported = commands.add_parser("import", help="Move research kept in SOURCE/src/usr into a new workspace (dry run unless --apply)")
    imported.add_argument("source")
    imported.add_argument("target")
    imported.add_argument("--apply", action="store_true", help="Move the files; without it, only print the plan")
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            print(init(args.path))
            return 0
        plan = plan_import(args.source, args.target)
        print(describe(plan))
        if args.apply:
            print(f"Imported into {apply_import(plan)}")
        elif not plan.conflicts:
            print("Dry run: nothing moved. Run again with --apply to import.")
        return 1 if plan.conflicts else 0
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"theta workspace: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
