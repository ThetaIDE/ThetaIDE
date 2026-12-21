import pytest

from src.app.pipeline.exceptions import ConfigurationError
from src.app.pipeline.validation import _validate_tuning as _validate_in_workspace
from src.app.workspace import WorkspacePaths
from component_fixtures import install_fixture
from src.app.workspace import workspace_layout
from workspace_helpers import workspace_paths

_WORKSPACE = None


@pytest.fixture(scope="module", autouse=True)
def tuner_workspace(tmp_path_factory):
    """A workspace with the test tuner and an SB3 PPO agent profile."""
    global _WORKSPACE
    root = tmp_path_factory.mktemp("sweep-preflight")
    paths = workspace_paths(root / "workspace")
    install_fixture(paths, "search-tuner", root / "archives")
    agent = paths.root / workspace_layout("profiles", "agent/sb3/ppo.yaml")
    agent.parent.mkdir(parents=True)
    agent.write_text("learning_rate: 0.0003\n")
    _WORKSPACE = paths
    yield paths
    _WORKSPACE = None


def _validate_tuning(cfg, paths=None):
    return _validate_in_workspace(cfg, paths=paths or _WORKSPACE)


def config():
    return {"tuning": {"component": "search", "metric": "eval/reward", "direction": "maximize"}, "methods": {
        "one": {"agent": "ppo", "model": "dnn", "tune": {
            "agent.lr": {"type": "float", "low": 0.01, "high": 0.1}}},
        "disabled": {"enabled": False, "agent": "ppo", "model": "dnn"},
    }}


def test_valid_sweep():
    _validate_tuning(config())


def test_missing_dimension_names_method():
    cfg = config()
    cfg["methods"]["two"] = {"agent": "ppo", "model": "dnn"}
    with pytest.raises(ConfigurationError, match="two"):
        _validate_tuning(cfg)


def test_invalid_bounds_fail_preflight():
    cfg = config()
    cfg["methods"]["one"]["tune"]["agent.lr"]["low"] = 1
    with pytest.raises(ConfigurationError, match="one.*bounds"):
        _validate_tuning(cfg)


@pytest.mark.parametrize("value", [float("nan"), [1, 2], {"width": 2}])
def test_invalid_choice_values_fail_preflight(value):
    cfg = config()
    cfg["methods"]["one"]["tune"]["agent.lr"] = {"type": "choice", "values": [0.1, value]}
    with pytest.raises(ConfigurationError, match="finite scalar"):
        _validate_tuning(cfg)


def test_sb3_pruning_is_accepted_before_launch():
    cfg = config()
    cfg["methods"]["one"]["entrypoint"] = workspace_layout("components", "sb3-suite/sb3_runner.py")
    cfg["tuning"]["options"] = {"search": {"pruner": "median"}}
    _validate_tuning(cfg)


def test_single_seed_trials_are_flagged():
    (notice,) = _validate_tuning(config())
    assert "one training seed" in notice and "variability.training_runs" in notice
    cfg = config()
    cfg["variability"] = {"training_runs": 1}
    assert _validate_tuning(cfg) == [notice]


@pytest.mark.parametrize("variability", [{"training_runs": 4}, {"training_seeds": [11, 70000]}])
def test_multi_seed_trials_pass_without_notice(variability):
    cfg = config()
    cfg["variability"] = variability
    assert _validate_tuning(cfg) == []
