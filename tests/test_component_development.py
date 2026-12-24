"""Terminal development works with the same services and with GUI imports forbidden."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from src.app.components.configuration import ConfigurationFiles
from src.app.components.development import ComponentDevelopment
from src.app.components.installer import HubInstaller
from src.app.workspace import WorkspacePaths
from src.app.workspace import workspace_layout
from workspace_helpers import workspace

REPOSITORY = Path(__file__).resolve().parents[1]
HEADLESS = '''import importlib.abc, runpy, sys
class NoGui(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in ('frontend', 'PyQt6', 'PySide6'):
            raise RuntimeError('GUI import forbidden: ' + fullname)
sys.meta_path.insert(0, NoGui())
script = sys.argv[1]
sys.argv = sys.argv[1:]
runpy.run_path(script, run_name='__main__')
'''


def cli(root, *arguments):
    process = subprocess.run([sys.executable, "-c", HEADLESS, str(REPOSITORY / "run_pipeline.py"),
                              "component", "--root", str(root), *arguments],
                             cwd=root, capture_output=True, text=True,
                             env={**os.environ, "MPLCONFIGDIR": str(root / ".test-cache/matplotlib"),
                                  "XDG_CACHE_HOME": str(root / ".test-cache")})
    try:
        data = json.loads(process.stdout if process.returncode == 0 else process.stderr.splitlines()[-1])
    except ValueError:
        pytest.fail(f"Command failed ({process.returncode}):\n{process.stdout}\n{process.stderr}")
    return process, data


@pytest.fixture
def installed_model(tmp_path):
    root = workspace(tmp_path / "research checkout with spaces")
    source = WorkspacePaths(root).installed_components / "original"
    source.mkdir(parents=True)
    (source / "__init__.py").write_text("from .model import Example\n")
    (source / "model.py").write_text('''from src.app.api.models import register_model
@register_model('original')
class Example:
    def __init__(self, **kwargs): pass
    def forward(self): return 11
''')
    profile = source / "configs/model/original/default.yaml"
    profile.parent.mkdir(parents=True)
    profile.write_text("# @package model\narchitecture: original\nwidth: 16\n")
    meta = {"id": "original", "kind": "model", "name": "Original", "version": "1.0.0",
            "storage_version":3,"api_version":1,"origin":"hub",
            "capabilities":[{"id":"original","kind":"model","entry_point":"model.py:Example"}],
            "payload":{"implementations":["__init__.py","model.py"],"resources":[],"configs":{"model/original/default.yaml":"configs/model/original/default.yaml"}},
            "config_path": "model/original/default.yaml",
            "config_paths": ["model/original/default.yaml"],
            "parameter_schema": {"type": "object",
                                 "properties": {"width": {"type": "integer", "minimum": 1}}}}
    (source / ".theta_component.json").write_text(json.dumps(meta))
    HubInstaller(root, root / ".thetaide").protect_installed_components()
    return root, source, profile


def run_model(root, component):
    code = f"from src.app.core.model_registry import build_model; print(build_model({component!r}).forward())"
    return subprocess.check_output([sys.executable,'-c',code],cwd=REPOSITORY,text=True,env={**os.environ,'THETA_WORKSPACE':str(root)}).strip()


def test_terminal_copy_edit_configure_validate_and_fresh_execution(installed_model):
    root, source, profile = installed_model
    baseline = {p: p.read_bytes() for p in (source / "model.py", source / ".theta_component.json", profile)}
    process, info = cli(root, "inspect", "original")
    assert process.returncode == 0, info
    assert info["origin"] == "hub" and info["read_only"]
    process, result = cli(root, "copy", "original", "my_model", "--name", "My model")
    assert process.returncode == 0, result
    implementation = root / workspace_layout("components", "my_model/model.py")
    implementation.write_text(implementation.read_text().replace("return 11", "return 29"))
    process, result = cli(root, "config", "set", "model/my_model/default", "width=32")
    assert process.returncode == 0, result
    process, result = cli(root, "config", "validate", "model/my_model/default")
    assert process.returncode == 0, result
    assert result["components"][0]["id"] == "my_model"
    assert result["components"][0]["source"] == str(implementation.parent)
    assert run_model(root, "original") == "11"
    assert run_model(root, "my_model") == "29"
    assert all(p.read_bytes() == contents for p, contents in baseline.items())
    # Subsequent processes inspect the active implementation, not a stale retained snapshot.
    _, updated = cli(root, "inspect", "my_model")
    assert updated["origin"] == "user" and not updated["read_only"]
    assert updated["parent"]["id"] == "original"
    assert updated["source_digest"] != info["source_digest"]


def test_shared_config_copy_protection_conflicts_and_schema(installed_model):
    root, source, profile = installed_model
    configs = ConfigurationFiles(WorkspacePaths(root))
    with pytest.raises(PermissionError, match="read-only"):
        configs.configure(profile, ["width=99"])
    process, error = cli(root, "config", "set", "model/original/default", "width=99")
    assert process.returncode == 2 and error["type"] == "PermissionError"
    copy = configs.copy(profile, "model/custom/default")
    configs.configure(copy, ["width=33"])
    assert copy.read_text().startswith("# @package model")
    assert yaml.safe_load(copy.read_text())["architecture"] == "original"
    with pytest.raises(FileExistsError):
        configs.copy(profile, copy)
    with pytest.raises(ValueError, match="must be YAML files inside"):
        configs.copy(profile, "../../outside")
    (root / workspace_layout("profiles", "escape")).symlink_to(root.parent, target_is_directory=True)
    with pytest.raises(ValueError, match="must be YAML files inside"):
        configs.copy(profile, "escape/outside")
    configs.configure(copy, ["width=0"])
    process, error = cli(root, "config", "validate", "model/custom/default")
    assert process.returncode == 2 and error["type"] == "ValidationError"
    assert (source / ".theta_component.json").stat().st_mode & 0o222 == 0


def test_ambiguous_native_identity_fails_without_writes(installed_model):
    root,source,_=installed_model
    other=root/workspace_layout('components', 'other');other.mkdir(parents=True)
    (other/'env.py').write_text('class Env: pass\n')
    manifest=other/'.theta_component.json'
    meta={'id':'original','name':'Collision','kind':'env','version':'1.0.0','storage_version':3,'api_version':1,
          'capabilities':[{'id':'other','kind':'env','entry_point':'env.py:Env'}],
          'payload':{'implementations':['env.py'],'resources':[],'configs':{}}}
    manifest.write_text(json.dumps(meta))
    with pytest.raises(ValueError,match='Ambiguous'):ComponentDevelopment(root).copy('original','fork')
    assert not (root/workspace_layout('components', 'fork')).exists()
    meta['id']='other';manifest.write_text(json.dumps(meta))
    result=ComponentDevelopment(root).copy('other','fork')
    assert result==root/workspace_layout('components', 'fork/.theta_component.json')
    assert result.is_file()


def test_context_does_not_write_into_hub_payload(installed_model):
    root, source, _ = installed_model
    process, result = cli(root, "context", "original")
    assert process.returncode == 0, result
    context = Path(result["context"])
    assert context.is_relative_to(root / ".thetaide/archive/components/context")
    assert "Hub originals are read-only" in context.read_text()
    assert not (source / "COMPONENT_CONTEXT.md").exists()


def test_config_copy_failure_leaves_no_partial_file(installed_model, monkeypatch):
    root, _, profile = installed_model
    configs = ConfigurationFiles(WorkspacePaths(root))
    target = root / workspace_layout("profiles", "model/broken/default.yaml")
    def failed_publish(*args):
        raise OSError("simulated disk failure")
    monkeypatch.setattr(os, "link", failed_publish)
    with pytest.raises(OSError, match="simulated"):
        configs.copy(profile, target)
    assert not target.exists()
    assert list(target.parent.iterdir()) == []


def test_nonmodel_profile_uses_its_declared_validation_schema(installed_model):
    root, _, _ = installed_model
    source = root / workspace_layout("components", "example")
    source.mkdir(parents=True)
    profile = root / workspace_layout("profiles", "data/example/default.yaml")
    profile.parent.mkdir(parents=True)
    profile.write_text("batch_size: 0\n")
    (source / ".theta_component.json").write_text(json.dumps({
        "id": "example", "name": "Example", "kind": "datamodule", "version": "1.0.0",
        "storage_version":3,"api_version":1,"capabilities":[],
        "payload":{"implementations":[],"resources":[],"configs":{"data/example/default.yaml":"default.yaml"}},
        "config_path": "data/example/default.yaml",
        "parameter_schema": {"type": "object",
                             "properties": {"batch_size": {"type": "integer", "minimum": 1}}},
    }))
    (source/"default.yaml").write_bytes(profile.read_bytes())
    process, error = cli(root, "config", "validate", "data/example/default")
    assert process.returncode == 2 and error["type"] == "ValidationError"


def test_path_policy(tmp_path):
    paths = WorkspacePaths(tmp_path)
    assert paths.profiles == tmp_path / workspace_layout("profiles")
    assert paths.experiments == tmp_path / workspace_layout("experiments")
    assert paths.config_file("experiment/g/run") == tmp_path / workspace_layout("experiments", "g/run.yaml")
    assert paths.config_file(workspace_layout("profiles", "model/a.yaml")) == paths.config_file("model/a")


def test_experiment_preflight_reports_effective_method_source(installed_model, fixture_workspace):
    root, _, _ = installed_model
    # The fixture workspace's tracked sb3-dev and gym_classic_control_dev packages provide the
    # recipe's algorithm and environment.
    shutil.copytree(fixture_workspace, root, dirs_exist_ok=True)
    process, copied = cli(root, "copy", "original", "my_model")
    assert process.returncode == 0, copied
    arguments = ("validate-experiment", "thetaide/cartpole_ppo_reference", "++methods.ppo.model=my_model/default")
    process, result = cli(root, *arguments, "++methods.ppo.model_params.width=48")
    assert process.returncode == 0, result
    model = next(c for c in result["resolved_components"] if c["kind"] == "model")
    assert model["components"][0]["id"] == "my_model"
    assert model["effective_parameters"]["width"] == 48
    # An invalid constructor parameter is checked after method override composition.
    process, error = cli(root, *arguments, "++methods.ppo.model_params.width=0")
    assert process.returncode == 2, error
    assert "minimum" in error["error"]
    # A second component name would be ignored, so it is an error.
    process, error = cli(root, *arguments, "++methods.ppo.model_params.architecture=original")
    assert process.returncode == 2 and "names more than one component" in error["error"]
