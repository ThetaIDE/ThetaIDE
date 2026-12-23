"""The config language: what an experiment may say, and how the verifier reports the rest."""
import json
from pathlib import Path

import pytest
from omegaconf import OmegaConf

from src.app.pipeline.compose import compose_experiment, validate_composed
from src.app.pipeline.exceptions import ConfigurationError
from src.app.verifier.verify import verify
from src.app.verifier.language import EXPERIMENT, LAUNCH_SWITCHES, is_launcher_key
from src.app.workspace import WorkspacePaths


def package(paths, kind, name, profile, *, schema=None, capability=None, requires=None):
    """A user component with one profile, and a parameter schema when it declares one."""
    root = paths.components / name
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
    file = paths.experiments / f"{name}.yaml"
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
    ("variability: {starting_seed: 1}\n", "variability.starting_seed", "unknown setting"),
    ("variability: {training_seeds: [1, 1]}\n", "variability.training_seeds", "non-unique"),
    (method("cilp: 1"), "methods.a.agent.cilp", "learner/base does not declare it"),
    (method("clip: -1"), "methods.a.agent.clip", "minimum"),
    (method(model="hieght: 3"), "methods.a.model.hieght", "net/base does not declare it"),
    (method(model="architecture: other/base"), "methods.a.model", "names more than one component"),
    (method(model="layers: {dept: 3}"), "methods.a.model.layers.dept", "unknown setting"),
])
def test_each_fault_names_its_setting(paths, text, path, message):
    found = problems(paths, "paradigm: online_rl\n" + text + ("" if "methods:" in text else method()))
    # An unknown setting is the first problem; a rule between settings may then add its own.
    assert found[0][0] == path and message in found[0][1]
    assert [p for p, _, _ in found].count(path) == 1


def test_every_problem_is_reported_at_once(paths):
    found = problems(paths, "paradigm: online_rl\nnonsense: 1\n" + method("cilp: 1", "hieght: 3"))
    assert {p for p, _, _ in found} == {"nonsense", "methods.a.agent.cilp", "methods.a.model.hieght"}


def test_a_fault_in_a_parent_names_the_parent(paths):
    write(paths, "parent", "paradigm: online_rl\nnonsense: 1\n")
    found = problems(paths, "defaults: [/experiment/parent, _self_]\nother: 2\n" + method())
    assert {(p, source) for p, _, source in found} == {("nonsense", "experiment/parent.yaml"), ("other", "")}


def test_a_fault_in_group_defaults_names_their_file(paths):
    write(paths, "_base", "paradigm: online_rl\nnonsense: 1\n")
    found = problems(paths, "other: 2\n" + method())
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

    def targets(text):  # this workspace has no tuner, which the verifier reports at 'tuning'
        return [found for found in problems(paths, text) if found[0] != "tuning"]
    assert [p for p, _, _ in targets(sweep)] == ["methods.a.tune.agent.cilp"]
    assert targets(sweep.replace("cilp", "clip")) == []
    out_of_range = sweep.replace("cilp", "clip").replace("low: 0", "low: -1")
    assert [p for p, _, _ in targets(out_of_range)] == ["methods.a.tune.agent.clip"]
    assert "agent.learning_rate" in targets(sweep.replace("cilp", "lr"))[0][1]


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
    assert LAUNCH_SWITCHES <= set(defaults)  # so key=value needs no `+` on the command line


def test_the_site_scheduler_declares_the_allocation_an_experiment_asks_for(paths, tmp_path):
    from component_fixtures import cluster_site, install_fixture
    install_fixture(paths, "batch-scheduler", tmp_path.parent / (tmp_path.name + "-archives"))
    cluster_site(paths.root)
    on_cluster = "defaults:\n  - override /site: cluster/cpu\n"

    def allocation(text):
        found = problems(paths, text + METHOD % ("", ""))
        return {path for path, _, _ in found if path.startswith(("resources", "partition", "consolidate"))}

    assert allocation(on_cluster + "resources: {cores: 8}\nconsolidate: true\n") == set()
    assert allocation(on_cluster + "resources: {cores: 0, wings: 2}\n") == {"resources.cores", "resources.wings"}
    # The local site's scheduler reads no allocation, and the core defines none.
    assert allocation("resources: {cores: 8}\npartition: cpu\n") == {"resources", "partition"}


def test_a_recipe_adds_environment_variables_its_site_profile_does_not_set(paths, tmp_path):
    from component_fixtures import cluster_site, install_fixture
    install_fixture(paths, "batch-scheduler", tmp_path.parent / (tmp_path.name + "-archives"))
    cluster_site(paths.root)  # sets OMP_NUM_THREADS only

    def site_problems(text):
        found = problems(paths, "defaults:\n  - override /site: cluster/cpu\n" + text + METHOD % ("", ""))
        return [path for path, _, _ in found if path.startswith("site")]

    assert site_problems("site:\n  extra_env_vars: {A_RECIPE_VARIABLE: '1'}\n") == []
    assert site_problems("site:\n  extra_env_var: {A_RECIPE_VARIABLE: '1'}\n") == ["site.extra_env_var"]


def test_an_env_set_directly_is_checked_against_its_component(paths):
    root = paths.components / "world"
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



def composite(paths):
    """A model that selects another model in its ``child`` setting."""
    package(paths, "model", "composite", "name: composite/base\nchild: net/base\n",
            schema={"child": {"type": ["string", "object"], "x-theta-domain": "model"}})


@pytest.mark.parametrize("child, path, message", [
    ("{name: net/base, width: 4}", None, None),
    ("{name: net/base, hieght: 4}", "methods.a.model.child.hieght", "net/base does not declare it"),
    ("{width: 4}", "methods.a.model.child", "names no model"),
    ("{type: net/base, width: 4}", "methods.a.model.child", "names no model"),
])
def test_a_selection_is_named_by_name_alone(paths, child, path, message):
    composite(paths)
    text = "paradigm: online_rl\n" + method().replace("net/base", "composite/base") + f"      child: {child}\n"
    text = text.replace("model: {name: composite/base}\n      child:", "model:\n      name: composite/base\n      child:")
    found = problems(paths, text)
    assert [p for p, _, _ in found] == ([path] if path else [])
    if message:
        assert message in found[0][1]


def test_type_is_a_setting_not_a_name(paths):
    found = problems(paths, "paradigm: online_rl\n" + method(model="type: other"))
    assert [p for p, _, _ in found] == ["methods.a.model.type"]


def test_a_rule_between_settings_names_the_setting(paths):
    found = problems(paths, "paradigm: online_rl\ncheckpoint_every_steps: 5\nnum_checkpoints: 2\n" + method())
    assert ("checkpoint_every_steps", "Set either 'checkpoint_every_steps' or 'num_checkpoints', not both.") in [
        (p, m) for p, m, _ in found]


@pytest.mark.parametrize("path, value, message", [
    (("seed",), "many", "whole number"),
    (("seed",), 4, None),
    (("variability", "training_seeds"), [1, 1], "non-unique"),
    (("methods", "a", "agent", "clip"), -1, "minimum"),
    (("methods", "a", "agent", "clip"), 2, None),
    (("methods", "a", "agent", "cilp"), 2, None),  # unknown: the whole config's check reports it
])
def test_one_setting_is_checked_as_the_whole_config_would_be(paths, path, value, message):
    from src.app.verifier.verify import setting_problem
    config = {"paradigm": "online_rl", "methods": {"a": {"agent": {"name": "learner/base"}, "model": "net/base"}}}
    found = setting_problem(config, path, value, paths)
    assert (found is None) if message is None else message in found


def sink(paths, name):
    root = paths.components / name
    root.mkdir(parents=True)
    (root / "sink.py").write_text("raise RuntimeError('the verifier must not import components')\n")
    (root / ".theta_component.json").write_text(json.dumps({
        "id": name, "name": name, "kind": "package", "version": "1.0.0", "storage_version": 3, "api_version": 1,
        "capabilities": [{"id": name, "kind": "telemetry_sink", "entry_point": "sink.py:create_sink"}],
        "payload": {"implementations": ["sink.py"], "resources": [], "configs": {}}}))


def test_a_sink_owns_its_settings_and_must_be_installed(paths):
    sink(paths, "tracker")
    base = "paradigm: online_rl\ntotal_timesteps: 10\n" + method()
    sinks = ("telemetry:\n  sinks:\n    tracker: {projcet: anything, nested: {any: 1}}\n"
             "    second: {component: tracker, enabled: true}\n    off: {component: missing, enabled: false}\n")
    assert problems(paths, base + sinks) == []
    assert problems(paths, base + "telemetry:\n  sinks:\n    absent: {project: p}\n") == [
        ("telemetry.sinks.absent", "no installed package provides the sink 'absent'.", "")]
    found = problems(paths, base + "telemetry:\n  sinks: [csv, stream]\n")
    assert [path for path, _message, _source in found] == ["telemetry.sinks"]
    found = problems(paths, base + "telemetry:\n  sinks:\n    tracker: {enabled: maybe}\n")
    assert [path for path, _message, _source in found] == ["telemetry.sinks.tracker.enabled"]
    assert [p for p, _m, _s in problems(paths, base + "logging: {backends: {}}\n")] == ["logging"]
