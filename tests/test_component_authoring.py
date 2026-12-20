"""Authoring a package in a folder of its own: new, check, link, unlink and export."""
from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from workspace_helpers import workspace_paths

from src.app.components.development import ComponentDevelopment
from src.app.core.provider_catalog import get_catalog
from src.app.core.provider_loader import load_capability
from src.app.services.component_exporter import ComponentExporter, ComponentExportOptions

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def authored(tmp_path):
    """A workspace, and a sink package scaffolded in a folder outside it."""
    paths = workspace_paths(tmp_path / "ws")
    service = ComponentDevelopment(paths)
    folder = tmp_path / "repo" / "relay"
    service.new("telemetry_sink", "relay", folder, author="A. Author")
    return service, folder


def test_a_scaffolded_sink_and_panel_share_a_package_and_pass_check(authored):
    service, folder = authored
    service.new("plugin", "relay", folder)
    manifest = json.loads((folder / ".theta_component.json").read_text())
    assert manifest["kind"] == "package" and manifest["author"] == {"name": "A. Author"}
    assert [(c["kind"], c["entry_point"]) for c in manifest["capabilities"]] == [
        ("telemetry_sink", "sink.py:create_sink"), ("plugin", "panel.py:RelayPlugin")]
    assert ComponentDevelopment.check(folder)["problems"] == []
    with pytest.raises(ValueError, match="already declares"):
        service.new("telemetry_sink", "relay", folder)


def test_check_reports_what_the_installer_refuses(authored):
    _, folder = authored
    (folder / "sink.py").write_text("from src.app.telemetry.run import Run\nimport not_a_real_library\n")
    problems = ComponentDevelopment.check(folder)["problems"]
    assert any("src.app.telemetry.run" in problem for problem in problems)
    assert any("not_a_real_library" in problem for problem in problems)


def test_check_reads_an_archive_as_the_installer_would(authored, tmp_path):
    from zipfile import ZipFile
    _, folder = authored
    archive = tmp_path / "relay.zip"
    with ZipFile(archive, "w") as zf:
        for path in folder.rglob("*"):
            if path.is_file():
                zf.write(path, Path("relay") / path.relative_to(folder))
    result = ComponentDevelopment.check(archive)
    assert result["id"] == "relay" and result["problems"] == [] and result["folder"] == str(archive.resolve())
    (folder / "sink.py").write_text("import not_a_real_library\n")
    with ZipFile(archive, "w") as zf:
        for path in folder.rglob("*"):
            if path.is_file():
                zf.write(path, Path("relay") / path.relative_to(folder))
    assert any("not_a_real_library" in problem for problem in ComponentDevelopment.check(archive)["problems"])


def test_a_linked_folder_is_an_authored_package_read_live(authored):
    service, folder = authored
    assert get_catalog(service.paths).package("relay") is None
    service.link(folder)
    package = get_catalog(service.paths).package("relay")
    assert package.root == folder.resolve() and package.origin == "user" and package.writable
    sink = load_capability(*get_catalog(service.paths).resolve("telemetry_sink", "relay"), paths=service.paths)
    assert sink.__name__ == "create_sink"
    assert service.link(folder) == {"id": "relay", "linked": str(folder.resolve())}  # linking twice changes nothing
    service.unlink("relay")
    assert get_catalog(service.paths).package("relay") is None and folder.is_dir()
    with pytest.raises(ValueError, match="No linked package"):
        service.unlink(str(folder))


def test_link_refuses_workspace_folders_and_taken_ids(authored, tmp_path):
    service, folder = authored
    inside = service.paths.root / "packages" / "inner"
    service.new("telemetry_sink", "inner", inside)
    with pytest.raises(ValueError, match="inside the workspace"):
        service.link(inside)
    twin = tmp_path / "repo" / "twin"
    service.new("telemetry_sink", "inner", twin)
    with pytest.raises(ValueError, match="already comes from"):
        service.link(twin)


def test_discovery_reports_folders_it_cannot_use(authored, tmp_path):
    service, folder = authored
    service.link(folder)
    (folder / ".theta_component.json").unlink()
    other = tmp_path / "repo" / "other"
    service.new("telemetry_sink", "other", other)
    (service.paths.root / "packages").mkdir(exist_ok=True)
    (service.paths.root / "packages" / "other").symlink_to(other, target_is_directory=True)
    diagnostics = get_catalog(service.paths).diagnostics
    assert any("linked package has no .theta_component.json" in d for d in diagnostics)
    assert any("symlinked package folders are not discovered" in d and "theta component link" in d for d in diagnostics)


def test_export_keeps_the_declared_version_and_author_and_a_release_bumps_the_source(authored, tmp_path):
    service, folder = authored
    exporter = ComponentExporter(service.paths)
    kept = exporter.export(str(folder), ComponentExportOptions(output_path=tmp_path / "kept.zip"))
    assert kept.success, kept.error
    archived = json.loads(zipfile.ZipFile(kept.export_path).read(".theta_component.json"))
    assert archived["version"] == "0.1.0" and archived["author"] == {"name": "A. Author"}

    service.link(folder)
    bumped = exporter.export("relay", ComponentExportOptions(output_path=tmp_path / "bumped.zip", version="0.2.0"))
    assert bumped.success, bumped.error
    assert json.loads(zipfile.ZipFile(bumped.export_path).read(".theta_component.json"))["version"] == "0.2.0"
    assert json.loads((folder / ".theta_component.json").read_text())["version"] == "0.2.0"


def test_the_cli_checks_and_scaffolds_without_a_workspace(tmp_path):
    def theta(*args):
        return subprocess.run([sys.executable, "-m", "src.app.components", *args], cwd=ROOT, capture_output=True,
                              text=True, timeout=120, env={"PATH": "", "HOME": str(tmp_path), "THETA_STORE": str(tmp_path / "store")})

    folder = tmp_path / "bare" / "relay"
    created = theta("new", "telemetry_sink", "relay", "--path", str(folder))
    assert created.returncode == 0, created.stderr
    checked = theta("check", str(folder))
    assert checked.returncode == 0 and json.loads(checked.stdout)["problems"] == []
    (folder / "sink.py").write_text("import not_a_real_library\n")
    assert theta("check", str(folder)).returncode == 1


def test_a_sink_and_panel_package_installs_from_its_archive(authored, tmp_path):
    from src.app.components.archive import component_from_archive
    service, folder = authored
    service.new("plugin", "relay", folder)
    exported = ComponentExporter(service.paths).export(str(folder), ComponentExportOptions(output_path=tmp_path / "relay.zip"))
    assert exported.success, exported.error
    component = component_from_archive(exported.export_path)
    service.installer.install(component, install_dependencies=False)
    package = get_catalog(service.paths).package("relay")
    assert package.origin == "local_archive"
    assert {(c.kind, c.id) for c in package.capabilities} == {("telemetry_sink", "relay"), ("plugin", "relay")}
    assert next(c for c in package.capabilities if c.kind == "plugin").metadata["name"] == "Relay"
