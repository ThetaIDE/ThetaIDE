"""A validation does its discovery once, and the validation process reloads providers only when they change."""
import io
import json
import os
from pathlib import Path

BASE_EXPERIMENT = "thetaide/cartpole_ppo_reference"
from src.app.workspace import WorkspacePaths


def test_provider_fingerprint_follows_provider_sources_not_config_yaml(tmp_path, monkeypatch):
    from src.app.services.config_service import inputs_fingerprint, provider_fingerprint

    paths = WorkspacePaths(tmp_path, application=tmp_path / "application")
    source = paths.components / "example.py"
    source.parent.mkdir(parents=True)
    source.write_text("value = 1\n")
    profile = paths.profiles / "model/example.yaml"
    profile.parent.mkdir(parents=True)
    profile.write_text("hidden: 8\n")
    provider_memo, config_memo = {}, {}
    reads = []
    read_bytes = Path.read_bytes

    def counted(file):
        reads.append(file)
        return read_bytes(file)

    monkeypatch.setattr(Path, "read_bytes", counted)
    providers = provider_fingerprint(paths, memo=provider_memo)
    inputs = inputs_fingerprint(paths, providers=providers, memo=config_memo)
    assert reads == [source, profile]
    reads.clear()
    before = profile.stat()
    profile.write_text("hidden: 9\n")
    os.utime(profile, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert provider_fingerprint(paths, memo=provider_memo) == providers
    assert inputs_fingerprint(paths, providers=providers, memo=config_memo) != inputs
    assert reads == ([source, profile] if os.name == "nt" else [profile])
    source.write_text("value = 2\n")
    assert provider_fingerprint(paths, memo=provider_memo) != providers
    profile.unlink()
    inputs_fingerprint(paths, providers=providers, memo=config_memo)
    assert profile not in config_memo


def test_fingerprint_checks_contents_when_stat_cannot_track_changes(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from src.app import file_revisions

    source = tmp_path / "config.yaml"
    source.write_text("seed: 1\n")
    before = file_revisions.file_revision([source])
    source.write_text("seed: 2\n")
    stat = source.stat()
    stamp = stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
    memo = {source: (stamp, hash(b"seed: 1\n"))}  # Simulate a stat result that cannot distinguish the edit.
    monkeypatch.setattr(file_revisions, "os", SimpleNamespace(name="nt"))
    assert file_revisions.file_revision([source], memo) != before


def test_one_check_scans_the_workspace_for_components_once(fixture_workspace, monkeypatch):
    from src.app import workspace as workspace_module
    from src.app.services import config_service

    paths = WorkspacePaths(fixture_workspace)
    config_service.compose_report.uncached(BASE_EXPERIMENT, [], None, workspace=paths)  # import providers first
    scans = []
    original = workspace_module._package_manifests

    def counting(root):
        if root.is_dir():
            scans.append(root)
        return original(root)

    monkeypatch.setattr(workspace_module, "_package_manifests", counting)
    report = config_service.compose_report.uncached(BASE_EXPERIMENT, [], None, workspace=paths)
    assert report["valid"], report["errors"]
    roots = [root for root in paths.component_roots if root.is_dir()]
    assert 0 < len(scans) <= len(roots), f"{len(scans)} manifest scans for {len(roots)} component roots"

    scans.clear()
    config_service.prepare_launch(BASE_EXPERIMENT, ["++experiment_id='reuse_probe'"], workspace=paths)
    assert 0 < len(scans) <= len(roots)


def test_worker_reloads_providers_only_when_their_inputs_change(tmp_path, monkeypatch):
    import src.app.core.provider_loader as provider_loader
    import src.app.services as services
    from frontend import validation_worker
    from src.app.services import config_service

    fingerprints = iter([1, 1, 1, 2, 2])
    events = []
    monkeypatch.setattr(services, "configure_workspace", lambda paths: None)
    monkeypatch.setattr(WorkspacePaths, "for_process", classmethod(lambda cls: WorkspacePaths(tmp_path)))
    monkeypatch.setattr(config_service, "provider_fingerprint", lambda paths, *, memo: next(fingerprints))
    monkeypatch.setattr(provider_loader, "invalidate", lambda paths: events.append("reload"))
    monkeypatch.setattr(config_service, "clear_compose_cache", lambda: events.append("clear"))
    revisions = []
    def compose(*args, workspace, input_revision):
        revisions.append(input_revision)
        events.append("compose")
        return {"valid": True}

    monkeypatch.setattr(config_service, "inputs_fingerprint", lambda paths, *, providers, memo: providers)
    monkeypatch.setattr(config_service, "compose_report", compose)

    def launch(experiment, overrides, *, overwrite, active_jobs, workspace):
        events.append("launch")
        raise config_service.LaunchError("taken", conflict=True)

    monkeypatch.setattr(config_service, "prepare_launch", launch)
    requests = [("compose", ["g/e", [], None]), ("compose", ["g/e", [], "draft"]), ("launch", ["g/e", [], False, []]),
                ("compose", ["g/e", [], None]), ("compose", ["g/e", [], None])]
    replies = [tmp_path / f"{index}.json" for index in range(len(requests))]
    lines = "".join(json.dumps({"operation": op, "args": args, "reply": str(reply)}) + "\n"
                    for (op, args), reply in zip(requests, replies))
    monkeypatch.setattr("sys.stdin", io.StringIO(lines))

    validation_worker.main()

    assert events == ["reload", "clear", "compose", "compose", "launch", "reload", "clear", "compose", "compose"]
    assert revisions == [1, 1, 2, 2]
    assert json.loads(replies[2].read_text()) == {"data": None, "error": "taken", "launch_conflict": True}
