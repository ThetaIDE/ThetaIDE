"""Theta's built-in paradigm components: declared where they are registered, and loaded only when used."""
import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from src.app.core import paradigm_loader
from src.app.core.paradigm_loader import BUILTIN_COMPONENTS, get_component, load_paradigm_definition
from src.app.workspace import WorkspacePaths

ROOT = Path(__file__).parents[1]


def test_every_registered_component_is_listed_with_its_module():
    registered = {}
    for file in (ROOT / "src/app/core/paradigm_impls/base").glob("*.py"):
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "register_component":
                registered.update({argument.value: file.stem for argument in node.args})
    assert registered == BUILTIN_COMPONENTS
    assert all(get_component(name) is not None for name in BUILTIN_COMPONENTS)


def test_loading_every_builtin_paradigm_imports_no_training_library():
    names = [file.stem for file in (ROOT / "src/app/config_defaults/paradigms").glob("*.yaml")]
    code = f"""import sys
from src.app.core.paradigm_loader import load_paradigm_definition
for name in {names!r}: assert load_paradigm_definition(name).runner_cls is not None
print(sorted({{"torch", "lightning", "sklearn", "scipy", "pandas"}} & set(sys.modules)))"""
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=dict(os.environ), capture_output=True, text=True)
    assert result.stdout.strip() == "[]", result.stdout + result.stderr


@pytest.fixture
def paradigm(tmp_path, monkeypatch):
    """Writes a paradigm that uses a data module from a package in the workspace."""
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    paths = WorkspacePaths(tmp_path)

    def write(source, data_module="mine/loader"):
        package = paths.components / "mine"
        package.mkdir(parents=True, exist_ok=True)
        (package / "loader.py").write_text(source)
        (package / ".theta_component.json").write_text(json.dumps({
            "id": "mine", "name": "Mine", "kind": "datamodule", "version": "1.0.0", "storage_version": 3, "api_version": 1,
            "payload": {"implementations": ["loader.py"], "resources": [], "configs": {}},
            "capabilities": [{"id": "mine/loader", "kind": "datamodule", "entry_point": "loader.py:Loader"}]}))
        profile = yaml.safe_load((ROOT / "src/app/config_defaults/paradigms/offline_rl.yaml").read_text())
        monkeypatch.setattr("src.app.pipeline.validation.load_paradigm",
                            lambda name, paths=None: {**profile, "default_data_module": data_module})
        return paths
    return write


def test_errors_in_a_workspace_component_surface_when_the_paradigm_loads(paradigm):
    with pytest.raises(Exception, match="broken on import"):
        load_paradigm_definition("offline_rl", paths=paradigm("raise RuntimeError('broken on import')\n"))


def test_an_unknown_component_is_reported_with_the_known_ones(paradigm):
    with pytest.raises(KeyError, match="'Nonexistent' is not registered.*OfflineRLRunner"):
        load_paradigm_definition("offline_rl", paths=paradigm("class Loader: pass\n", data_module="Nonexistent"))


def test_an_installed_packages_component_loads_when_first_used(paradigm, monkeypatch):
    paths = paradigm("raise RuntimeError('broken on import')\n")
    monkeypatch.setattr("src.app.core.provider_catalog.ProviderCatalog._origin", lambda self, root, meta: "hub")
    definition = load_paradigm_definition("offline_rl", paths=paths)
    with pytest.raises(Exception, match="broken on import"):
        definition.data_module_cls
    assert paradigm_loader.get_component(None) is None
