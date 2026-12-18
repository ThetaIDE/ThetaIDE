"""A clean checkout provides the editor and loader, not installed research content."""

import subprocess
from pathlib import Path
from src.app.workspace import workspace_layout


def test_checkout_tracks_nothing_from_the_user_workspace():
    """src/usr holds private research, sites and data; only its empty folders ship."""
    root = Path(__file__).resolve().parents[1]
    listed = subprocess.run(["git", "ls-files", "-z", "--", workspace_layout("research")], cwd=root, check=True, capture_output=True)
    tracked = {path.decode() for path in listed.stdout.split(b"\0") if path}
    assert {path for path in tracked if not path.endswith("/.gitkeep")} == set()
    assert {f"{workspace_layout('config')}/{kind}/.gitkeep" for kind in ("agent", "env", "model", "experiment")} <= tracked
