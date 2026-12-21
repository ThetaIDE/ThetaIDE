"""Mark a test folder as a workspace (its ``.thetaide/workspace.json``)."""
from pathlib import Path

from src.app.workspace import WorkspacePaths, create_identity, workspace_layout


def workspace(root):
    """``root`` as a workspace: creates the folder and its identity unless it already has one."""
    root = Path(root)
    if not (root / workspace_layout("identity")).is_file():
        create_identity(root)
    return root


def workspace_paths(root, **kwargs):
    return WorkspacePaths(workspace(root), **kwargs)
