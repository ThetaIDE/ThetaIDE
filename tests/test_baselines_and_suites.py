"""Unit tests for standard benchmark suites, gym_classic_control, and suite meta-packages."""
from pathlib import Path
import tempfile
from zipfile import ZipFile

import pytest
from omegaconf import OmegaConf

from src.app.pipeline.engine import resolve_engine
from src.app.core.env_vectorized import VectorizedBaseEnv
from src.app.components.installer import HubInstaller
from src.app.components.models import AuthorInfo, HubComponent, ReleaseInfo
from component_fixtures import LocalHub
from src.app.workspace import workspace_layout
from workspace_helpers import workspace


def test_benchmark_engine_resolution():
    """Runner selection is data driven by each method profile's entrypoint."""
    for path in (
        workspace_layout("algorithms", "sb3-suite/sb3_runner.py"),
        workspace_layout("algorithms", "d3rlpy-suite/d3rlpy_runner.py"),
    ):
        from src.app.pipeline.exceptions import ConfigurationError
        with pytest.raises(ConfigurationError, match="Removed execution fields"):
            resolve_engine({"entrypoint": path})


def test_gym_classic_control_environments(tmp_path):
    """The released gym_classic_control environments instantiate and step cleanly."""
    from src.app.core.provider_catalog import get_catalog
    from src.app.core.provider_loader import load_module
    installer = HubInstaller(workspace_dir=workspace(tmp_path / "workspace"), data_dir=tmp_path / "data")
    LocalHub().install(installer, "gym_classic_control")
    package = get_catalog(installer.paths).package("gym_classic_control")
    VectorizedEnv = load_module(package, "env_vectorized.py", paths=installer.paths).VectorizedEnv

    # CartPole
    cp_env = VectorizedEnv(name="cartpole", n_envs=2)
    obs = cp_env.reset()
    assert obs.shape == (2, 4)
    assert int(cp_env.n_actions) == 2
    step_res = cp_env.step([0, 1])
    assert step_res[0].shape == (2, 4)
    cp_env.close()

    # MountainCar
    mc_env = VectorizedEnv(name="mountaincar", n_envs=1)
    obs = mc_env.reset()
    assert obs.shape == (1, 2)
    assert int(mc_env.n_actions) == 3
    mc_env.close()


def test_suite_installation_and_modular_uninstallation(tmp_path):
    """A suite installs independently owned packages whose profiles resolve from the packages."""
    from src.app.core.provider_catalog import get_catalog
    installer = HubInstaller(workspace_dir=workspace(tmp_path / "workspace"), data_dir=tmp_path / "data")
    hub = LocalHub()
    suite = hub.install(installer, "basic_suite")
    paths = installer.paths
    children = ("thetalib", "dnn", "nature_cnn", "dueling_resnet", "sb3-suite", "d3rlpy-suite", "atari-env", "gym_classic_control")
    catalog = get_catalog(paths)
    for package_id in ("basic_suite", *children):
        package = catalog.package(package_id)
        assert package is not None and package.managed, package_id
        assert package.root == paths.installation(package_id, package.manifest["kind"])

    # Profiles resolve from their owning package; installation writes no workspace configuration.
    resolver = paths.config_resolver()
    for selector, owner in (("model/basics/dnn.yaml", "dnn"), ("model/basics/nature_cnn.yaml", "nature_cnn"),
                            ("agent/sb3/ppo.yaml", "sb3-suite"), ("agent/d3rlpy/cql.yaml", "d3rlpy-suite"),
                            ("env/gym_classic_control/cartpole.yaml", "gym_classic_control")):
        assert resolver.resolve(selector).package.id == owner, selector
    assert not paths.config.exists() or not any(paths.config.rglob("*.yaml"))

    # A package another installed package requires cannot be removed first.
    with pytest.raises(ValueError, match="dnn is required by basic_suite"):
        installer.uninstall(hub.component("dnn"))

    # Uninstalling the suite leaves its independently owned dependencies installed.
    assert installer.uninstall(suite)
    catalog = get_catalog(paths)
    assert catalog.package("basic_suite") is None
    assert all(catalog.package(package_id) is not None for package_id in children)


@pytest.mark.parametrize("draft", [False, True])
def test_missing_component_run_guard(tmp_path, draft):
    """The desktop presents the verifier's finding without inspecting the recipe again."""
    from unittest.mock import MagicMock
    from frontend.app import Window
    from src.app.services.config_service import compose_report
    from src.app.workspace import WorkspacePaths

    paths = WorkspacePaths(tmp_path)
    folder = paths.config / "experiment" / "group"
    folder.mkdir(parents=True)
    (folder / "_base.yaml").write_text("# @package _global_\nparadigm: online_rl\nenv: absent/fixture\n")
    recipe = "# @package _global_\nmethods: {test: {agent: absent/agent, model: {name: absent/model}}}\n"
    (folder / "run.yaml").write_text(recipe if not draft else "# @package _global_\nseed: 1\n")
    result = compose_report("group/run", draft_yaml=recipe if draft else None, workspace=paths)
    missing = [error for error in result["errors"] if error.get("code") == "missing_component"]
    assert [(error["path"], error["component"]["selector"]) for error in missing] == [
        (["env"], "absent/fixture"),
        (["methods", "test", "agent"], "absent/agent"),
        (["methods", "test", "model"], "absent/model"),
    ]
    assert missing[0]["source"].endswith("group/_base.yaml")

    window = MagicMock(compose_serial=1, current_experiment="group/run", active_runs=[], active=None)
    window.update_launch_state.side_effect = lambda: Window.update_launch_state(window)
    Window.compose_finished(window, 1, None, result, None)

    window.config_viewer.set_problems.assert_called_once_with(result["errors"])
    window.start_button.setEnabled.assert_called_with(False)
    window.start_button.setText.assert_called_with("Missing component: absent/fixture")


def test_missing_profile_uses_hydra_diagnostic(tmp_path):
    from src.app.services.config_service import compose_report
    from src.app.workspace import WorkspacePaths

    paths = WorkspacePaths(tmp_path)
    file = paths.config / "experiment" / "recipe.yaml"
    file.parent.mkdir(parents=True)
    file.write_text("# @package _global_\ndefaults:\n  - /env: absent/profile\n")
    result = compose_report("recipe", workspace=paths)
    [error] = result["errors"]
    assert error["stage"] == "compose"
    assert error["code"] == "missing_component"
    assert error["component"] == {"kind": "env", "selector": "absent/profile"}


def test_dl_basics_suite_and_mnist_package_install_and_uninstall(tmp_path):
    """dl_basics_suite installs mlp, transformer, lstm and autoencoder; mnist installs and uninstalls on its own."""
    from src.app.core.provider_catalog import get_catalog
    installer = HubInstaller(workspace_dir=workspace(tmp_path / "workspace"), data_dir=tmp_path / "data")
    hub = LocalHub()
    suite = hub.install(installer, "dl_basics_suite")
    resolver = installer.paths.config_resolver()
    for model in ("mlp", "transformer", "lstm", "autoencoder"):
        assert get_catalog(installer.paths).package(model) is not None, model
        assert resolver.resolve(f"model/basics/{model}.yaml").package.id == model
    mnist = hub.install(installer, "mnist")
    assert installer.paths.config_resolver().resolve("env/mnist/mnist.yaml").package.id == "mnist"
    assert installer.uninstall(mnist)
    assert get_catalog(installer.paths).package("mnist") is None
    assert installer.uninstall(suite)
    assert installer.uninstall(hub.component("mlp"))
    catalog = get_catalog(installer.paths)
    assert catalog.package("mlp") is None
    assert catalog.package("transformer") is not None and catalog.package("lstm") is not None


def test_nsfr_and_neumann_packages(tmp_path):
    """nsfr and neumann install as independent packages; neumann loads NSFR helpers through declared exports."""
    from src.app.core.provider_catalog import get_catalog
    from src.app.core.provider_loader import provider_export
    installer = HubInstaller(workspace_dir=workspace(tmp_path / "workspace"), data_dir=tmp_path / "data")
    hub = LocalHub()
    for package_id in ("nsfr", "neumann"):
        hub.install(installer, package_id)
        package = get_catalog(installer.paths).package(package_id)
        assert package is not None and (package.root / f"{package_id}.py").is_file()
        assert installer.paths.config_resolver().resolve(f"model/{package_id}.yaml").package.id == package_id
    assert callable(provider_export("nsfr", "get_nsfr_model", paths=installer.paths))
    assert callable(provider_export("neumann", "get_neumann_model", paths=installer.paths))

