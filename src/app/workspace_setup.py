"""Create workspaces: ``theta workspace init PATH`` makes an empty one."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from src.app.workspace import WORKSPACE_LAYOUT, WorkspacePaths, create_identity, workspace_layout
from src.app.workspace_guidance import write_guidance

# The two kinds of authoring work start as empty folders. Other folders are created as they are used.
STARTING_DIRECTORIES = (workspace_layout("experiments"), workspace_layout("components"))
GITIGNORE = f"""\
# Run output and data stay on this machine.
/{workspace_layout("results")}/
/{workspace_layout("datasets")}/
# Theta's local state. The workspace identity and provider selection are shared.
/{WORKSPACE_LAYOUT["state"]}/*
!/{WORKSPACE_LAYOUT["identity"]}
!/{WORKSPACE_LAYOUT["state"]}/provider_overrides.json
!/{WORKSPACE_LAYOUT["state"]}/extensions.json
# Your own cluster settings: username, key, paths and sync choices.
/{workspace_layout("profiles")}/site/*/_user.yaml
__pycache__/
.DS_Store
"""


def init(path, *, workspace_id=None):
    """Create a workspace at ``path`` (a new or empty folder) and return its root."""
    root = Path(path).expanduser().resolve()
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError(f"Choose a new or empty folder for the workspace: {root}")
    for directory in STARTING_DIRECTORIES:
        (root / directory).mkdir(parents=True, exist_ok=True)
    (root / ".gitignore").write_text(GITIGNORE)
    create_identity(root, workspace_id)
    write_guidance(WorkspacePaths(root))
    return root


def main(argv=None):
    parser = argparse.ArgumentParser(prog="theta workspace", description="Create Theta workspaces.")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("init", help="Create an empty workspace in a new or empty folder")
    create.add_argument("path")
    args = parser.parse_args(argv)
    try:
        print(init(args.path))
        return 0
    except (ValueError, OSError) as exc:
        print(f"theta workspace: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
