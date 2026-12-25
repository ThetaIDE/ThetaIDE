"""A checkout is application code only; a new workspace starts from the template."""

import json
import subprocess
from pathlib import Path

import pytest

from src.app.workspace import LAYOUT_VERSION, NotAWorkspace, WorkspacePaths, read_identity, workspace_layout
from src.app.workspace_setup import init


def test_checkout_tracks_no_workspace():
    root = Path(__file__).resolve().parents[1]
    listed = subprocess.run(["git", "ls-files", "-z", "--", "src/usr", workspace_layout("identity")],
                            cwd=root, check=True, capture_output=True)
    assert [path for path in listed.stdout.split(b"\0") if path] == []


def test_init_creates_the_experiments_and_components_folders(tmp_path):
    root = init(tmp_path / "project")
    identity = json.loads((root / workspace_layout("identity")).read_text())
    assert identity["layout"] == LAYOUT_VERSION and identity["id"]
    paths = WorkspacePaths(root)
    assert paths.experiments == root / "experiments" and paths.components == root / "components"
    assert paths.workflows == root / "experiments/workflows"
    assert paths.profiles == root / "overrides/configs" and paths.resource("rules") == root / "overrides/resources/rules"
    assert [paths.datasets, paths.results, paths.discussion] == [root / "data" / name for name in ("datasets", "results", "discussion")]
    assert {path.name for path in root.iterdir()} == {
        ".gitignore", ".thetaide", "AGENTS.md", "CLAUDE.md", "THETA.md", "experiments", "components",
    }
    assert not any(paths.experiments.iterdir()) and not any(paths.components.iterdir())
    ignored = (root / ".gitignore").read_text().splitlines()
    assert "/data/results/" in ignored and "/data/datasets/" in ignored and f"!/{workspace_layout('identity')}" in ignored
    assert WorkspacePaths.is_workspace(root)
    guide = (root / "THETA.md").read_text()
    assert "theta validate" in guide and "`experiments/`" in guide and "`components/`" in guide
    assert all("THETA.md" in (root / name).read_text() for name in ("AGENTS.md", "CLAUDE.md"))


def test_upgrade_refreshes_guidance_and_preserves_existing_agent_files(tmp_path, monkeypatch):
    from src.app import workspace_guidance

    root = init(tmp_path / "project")
    agents = root / "AGENTS.md"
    claude = root / "CLAUDE.md"
    agents.write_bytes(b"My local instructions.\r\n")
    claude.write_text("My other local instructions.\n")
    version = "1.2.3"
    monkeypatch.setattr(workspace_guidance, "_application_version", lambda _: (version, False))
    workspace_guidance.write_guidance(WorkspacePaths(root))
    guide = root / "THETA.md"
    assert guide.read_text().startswith("<!-- ThetaIDE 1.2.3 -->\n")
    guide_mtime = guide.stat().st_mtime_ns
    workspace_guidance.write_guidance(WorkspacePaths(root))
    assert guide.stat().st_mtime_ns == guide_mtime
    assert agents.read_bytes() == b"My local instructions.\r\n"
    assert claude.read_text() == "My other local instructions.\n"


def test_init_refuses_a_folder_with_files(tmp_path):
    folder = tmp_path / "existing"
    folder.mkdir()
    (folder / "notes.txt").write_text("mine")
    with pytest.raises(ValueError, match="new or empty folder"):
        init(folder)


@pytest.mark.parametrize("identity", [{"id": "abc"}, {"id": "abc", "layout": 3}, {"id": "abc", "layout": 4, "extra": 1}])
def test_identity_of_another_layout_is_not_a_workspace(tmp_path, identity):
    root = tmp_path / "other"
    (root / ".thetaide").mkdir(parents=True)
    (root / workspace_layout("identity")).write_text(json.dumps(identity))
    with pytest.raises(NotAWorkspace):
        read_identity(root)


def test_installed_packages_live_in_the_application_store(tmp_path, monkeypatch):
    monkeypatch.delenv("THETA_STORE")
    paths = WorkspacePaths(tmp_path, application=tmp_path / "app")
    assert paths.installed_components == tmp_path / "app/src/plugins/components/installed"
    assert not paths.installed_components.is_relative_to(paths.components)
    monkeypatch.setenv("THETA_STORE", str(tmp_path / "store"))
    assert WorkspacePaths(tmp_path).installed_app == tmp_path / "store/app/installed"
