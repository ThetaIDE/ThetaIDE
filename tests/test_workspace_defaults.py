"""A checkout is application code only; a new workspace starts from the template."""

import json
import subprocess
from pathlib import Path

import pytest

from src.app.workspace import LAYOUT_VERSION, NotAWorkspace, WorkspacePaths, read_identity, workspace_layout
from src.app.workspace_setup import PREVIOUS_RESEARCH, apply_import, init, plan_import


def test_checkout_tracks_no_workspace():
    root = Path(__file__).resolve().parents[1]
    listed = subprocess.run(["git", "ls-files", "-z", "--", "src/usr", workspace_layout("identity")],
                            cwd=root, check=True, capture_output=True)
    assert [path for path in listed.stdout.split(b"\0") if path] == []


def test_init_creates_the_flat_layout(tmp_path):
    root = init(tmp_path / "project")
    identity = json.loads((root / workspace_layout("identity")).read_text())
    assert identity["layout"] == LAYOUT_VERSION and identity["id"]
    paths = WorkspacePaths(root)
    assert paths.config == root / "config" and paths.results == root / "results"
    assert paths.user("model") == root / "models" and paths.datasets.is_dir()
    assert (root / "config/experiment/.gitkeep").is_file()
    ignored = (root / ".gitignore").read_text().splitlines()
    assert "/results/" in ignored and f"!/{workspace_layout('identity')}" in ignored
    assert WorkspacePaths.is_workspace(root)
    assert "theta validate" in (root / "THETA.md").read_text()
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


def test_import_previews_then_moves_research_with_its_originals(tmp_path):
    source, target = tmp_path / "previous", tmp_path / "workspace"
    research = source / PREVIOUS_RESEARCH
    old_prefix = PREVIOUS_RESEARCH.as_posix()
    config = workspace_layout("config", "experiment", "demo.yaml")
    result = workspace_layout("results", "record.json")
    collection = workspace_layout("state", "components", "collection.json")
    original_config = f"dataset_path: {old_prefix}/datasets/data.npz\r\n"
    original_record = f'{{"path": "{old_prefix}/results/run"}}'
    (research / config).parent.mkdir(parents=True)
    (research / config).write_bytes(original_config.encode())
    (research / result).parent.mkdir()
    (research / result).write_text(original_record)
    (source / collection).parent.mkdir(parents=True)
    (source / collection).write_text(json.dumps({"path": str((source / collection).parent / "package")}))
    (source / workspace_layout("identity")).write_text(json.dumps({"id": "previous-id"}))

    plan = plan_import(source, target)
    assert not target.exists()
    assert plan.rewrites == [(config, 1)]
    assert plan.stale == [(result, 1)]
    assert (research / config).is_file()

    assert apply_import(plan) == target
    assert read_identity(target) == {"id": "previous-id", "layout": LAYOUT_VERSION}
    assert not (research / config).exists()
    assert (target / config).read_bytes() == b"dataset_path: datasets/data.npz\r\n"
    assert (target / plan.backup / PREVIOUS_RESEARCH / config).read_bytes() == original_config.encode()
    assert (target / result).read_text() == original_record
    assert (target / result).samefile(target / plan.backup / PREVIOUS_RESEARCH / result)
    assert json.loads((target / collection).read_text()) == {"path": str((target / collection).parent / "package")}


def test_import_restores_original_files_if_publication_fails(tmp_path, monkeypatch):
    source, target = tmp_path / "previous", tmp_path / "workspace"
    research = source / PREVIOUS_RESEARCH
    config = research / workspace_layout("config", "demo.yaml")
    config.parent.mkdir(parents=True)
    original = f"dataset_path: {PREVIOUS_RESEARCH.as_posix()}/datasets/data.npz\n"
    config.write_text(original)
    plan = plan_import(source, target)
    rename = Path.rename

    def fail_to_publish(path, destination):
        if destination == target:
            raise OSError("failed to publish workspace")
        return rename(path, destination)

    monkeypatch.setattr(Path, "rename", fail_to_publish)
    with pytest.raises(OSError, match="failed to publish workspace"):
        apply_import(plan)
    assert not target.exists()
    assert config.read_text() == original


@pytest.mark.parametrize("identity", [{"id": "abc"}, {"id": "abc", "layout": 1}, {"id": "abc", "layout": 2, "extra": 1}])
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
    assert not paths.installed_components.is_relative_to(paths.root / "config")
    monkeypatch.setenv("THETA_STORE", str(tmp_path / "store"))
    assert WorkspacePaths(tmp_path).installed_app == tmp_path / "store/app/installed"
