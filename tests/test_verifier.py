"""The config language: what an experiment may say, and how the verifier reports the rest."""
import json
from pathlib import Path

import pytest
from omegaconf import OmegaConf

from src.app.pipeline.compose import compose_experiment, validate_composed
from src.app.pipeline.exceptions import ConfigurationError
from src.app.verifier import verify
from src.app.verifier.language import EXPERIMENT, is_launcher_key
from src.app.workspace import WorkspacePaths


def package(paths, kind, name, profile, *, schema=None, capability=None, requires=None):
    """A user component with one profile, and a parameter schema when it declares one."""
    root = paths.user("package") / name
    group = {"algorithm": "agent"}.get(kind, kind)
    (root / f"configs/{group}/{name}").mkdir(parents=True)
    (root / "provider.py").write_text("raise RuntimeError('the verifier must not import components')\n")
    selector = f"{group}/{name}/base.yaml"
    (root / f"configs/{selector}").write_text(profile)
    manifest = {
        "id": name, "name": name, "version": "1.0.0", "kind": kind, "storage_version": 3, "api_version": 1,
        "capabilities": [{"id": f"{name}/base", "kind": kind, "entry_point": "provider.py:Provider", **(capability or {})}],
        "payload": {"implementations": ["provider.py"], "resources": [], "configs": {selector: f"configs/{selector}"}},
    }
    if schema is not None:
        manifest["parameter_schema"] = {"type": "object", "properties": schema}
    (root / ".theta_component.json").write_text(json.dumps(manifest))


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    paths = WorkspacePaths(tmp_path)
    package(paths, "algorithm", "learner", "name: learner/base\nlearning_rate: 0.1\n",
            schema={"learning_rate": {"type": "number"}, "clip": {"type": "number", "minimum": 0}},
            capability={"execution_contract": 1, "backend": "external",
                        "experiment_settings": {"audit": {"type": "object", "additionalProperties": False,
                                                          "properties": {"folds": {"type": "integer"}}}}})
    package(paths, "model", "net", "name: net/base\nwidth: 8\nlayers:\n  depth: 2\n")
    return paths


def problems(paths, text, *, name="probe", overrides=()):
    """(dotted path, message, source) of everything the verifier reports against a setting."""
    write(paths, name, text)
    report = verify(compose_experiment(name, list(overrides), workspace=paths))
    return [(".".join(p.path), p.message, p.source) for p in report.problems if p.path]


def write(paths, name, text):
    file = paths.config / f"experiment/{name}.yaml"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("# @package _global_\n" + text)


METHOD = "methods:\n  a:\n    agent: {name: learner/base%s}\n    model: {name: net/base%s}\n"


def method(agent="", model=""):
    return METHOD % (agent and ", " + agent, model and ", " + model)


def test_declared_settings_are_accepted(paths):
    text = ("paradigm: online_rl\nseed: 3\ntotal_timesteps: 10\nvars: {width: 16}\n"
            + method("learning_rate: 0.2, clip: 1", "width: '${vars.width}', layers: {depth: 3}"))
    assert problems(paths, text) == []


@pytest.mark.parametrize("text, path, message", [
    ("total_timestep: 10\n", "total_timestep", "Did you mean total_timesteps?"),
    ("seed: many\n", "seed", "whole number"),
    ("tuning: {n_trials: 5}\n", "tuning.n_trials", "unknown setting"),
    ("trainer: {accelerater: cpu}\n", "trainer.accelerater", "unknown setting"),
    (method("cilp: 1"), "methods.a.agent.cilp", "learner/base does not declare it"),
    (method("clip: -1"), "methods.a.agent.clip", "minimum"),
    (method(model="hieght: 3"), "methods.a.model.hieght", "net/base does not declare it"),
    (method(model="architecture: other/base"), "methods.a.model", "names more than one component"),
    (method(model="layers: {dept: 3}"), "methods.a.model.layers.dept", "unknown setting"),
])
def test_each_fault_names_its_setting(paths, text, path, message):
    found = problems(paths, "paradigm: online_rl\n" + text)
    assert [p for p, _, _ in found] == [path]
    assert message in found[0][1]


def test_every_problem_is_reported_at_once(paths):
    found = problems(paths, "paradigm: online_rl\nnonsense: 1\n" + method("cilp: 1", "hieght: 3"))
    assert {p for p, _, _ in found} == {"nonsense", "methods.a.agent.cilp", "methods.a.model.hieght"}


def test_a_fault_in_a_parent_names_the_parent(paths):
    write(paths, "_base", "paradigm: online_rl\nnonsense: 1\n")
    found = problems(paths, "defaults: [/experiment/_base@_global_, _self_]\nother: 2\n" + method())
    assert {(p, source) for p, _, source in found} == {("nonsense", "experiment/_base.yaml"), ("other", "")}


def test_a_component_adds_settings_only_where_it_is_selected(paths):
    package(paths, "algorithm", "plain", "name: plain/base\n",
            capability={"execution_contract": 1, "backend": "external"})
    selected = "paradigm: online_rl\naudit: {folds: 3}\n" + method()
    assert problems(paths, selected) == []
    assert [p for p, _, _ in problems(paths, selected.replace("folds: 3", "fold: 3"))] == ["audit.fold"]
    found = problems(paths, selected.replace("learner/base", "plain/base"))
    assert found[0][0] == "audit" and "learner/base" in found[0][1]


def test_sweep_targets_are_settings(paths):
    sweep = "paradigm: online_rl\n" + method() + "    tune:\n      agent.cilp: {type: float, low: 0, high: 1}\n"
    assert [p for p, _, _ in problems(paths, sweep)] == ["methods.a.tune.agent.cilp"]
    assert problems(paths, sweep.replace("cilp", "clip")) == []
    out_of_range = sweep.replace("cilp", "clip").replace("low: 0", "low: -1")
    assert [p for p, _, _ in problems(paths, out_of_range)] == ["methods.a.tune.agent.clip"]
    assert "agent.learning_rate" in problems(paths, sweep.replace("cilp", "lr"))[0][1]


def test_a_command_line_override_is_checked_too(paths):
    found = problems(paths, "paradigm: online_rl\n" + method(), overrides=["++methods.a.agent.cilp=1"])
    assert [p for p, _, _ in found] == ["methods.a.agent.cilp"]


def test_validate_composed_raises_every_problem(paths):
    write(paths, "probe", "paradigm: online_rl\nnonsense: 1\n" + method("cilp: 1"))
    with pytest.raises(ConfigurationError) as error:
        validate_composed(compose_experiment("probe", workspace=paths))
    assert "nonsense" in str(error.value) and "methods.a.agent.cilp" in str(error.value)


def test_the_language_covers_the_framework_defaults():
    root = Path(__file__).resolve().parents[1]
    defaults = OmegaConf.load(root / "src/app/config_defaults/config.yaml")
    unknown = [key for key in defaults if key not in {*EXPERIMENT, "defaults", "hydra"} and not is_launcher_key(key)]
    assert unknown == []


def test_an_env_set_directly_is_checked_against_its_component(paths):
    root = paths.user("package") / "world"
    (root / "configs/env/world").mkdir(parents=True)
    (root / "provider.py").write_text("raise RuntimeError('not imported')\n")
    (root / "configs/env/world/small.yaml").write_text("name: world\nsize: 3\n")
    (root / ".theta_component.json").write_text(json.dumps({
        "id": "world", "name": "world", "version": "1.0.0", "kind": "env", "storage_version": 3, "api_version": 1,
        "config_path": "env/world/small.yaml",
        "capabilities": [{"id": "world", "kind": "env", "entry_point": "provider.py:World"}],
        "payload": {"implementations": ["provider.py"], "resources": [],
                    "configs": {"env/world/small.yaml": "configs/env/world/small.yaml"}}}))
    text = "paradigm: online_rl\nenv: {name: world, size: 4, sise: 1}\n" + method()
    assert [p for p, _, _ in problems(paths, text)] == ["env.sise"]


def test_the_maintained_reference_experiment_is_valid(fixture_workspace):
    """The builder's reference recipe uses only declared settings; keep it that way."""
    report = verify(compose_experiment("thetaide/cartpole_ppo_reference", workspace=WorkspacePaths(fixture_workspace)))
    assert report.problems == []

