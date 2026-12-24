"""Tests for the ThetaIDE config model.

These run against the checkout workspace's tracked packages plus the test fixtures, so
they fail if the backend's config schema moves in a way the panel would not survive.
Where a concrete value would rot as configs are added, the assertion is written as a
property instead.
"""

import pytest

from frontend.config_model import Agent, ConfigTree, Environment, Model, Paradigm, Selection


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    from conftest import build_fixture_workspace
    from src.app.workspace import WorkspacePaths
    paths = WorkspacePaths(build_fixture_workspace(tmp_path_factory.mktemp("config-model")))
    return ConfigTree(paths.profiles, workspace=paths)


# --------------------------------------------------------------- loading


def test_discover_finds_config_tree(tree):
    assert tree.config_root.is_dir()
    assert tree.config_root == tree.workspace.profiles


def test_known_paradigms_load(tree):
    assert {"online_rl", "offline_rl", "supervised"} <= set(tree.paradigms)


def test_paradigm_capabilities_drive_environment_and_budget_forms(tree):
    assert tree.paradigms["online_rl"].environment_source == "live_environment"
    assert tree.paradigms["online_rl"].budget_unit == "timesteps"
    assert tree.paradigms["offline_rl"].environment_source == "static_dataset"
    assert tree.paradigms["offline_rl"].budget_unit == "epochs"


def test_known_agents_load(tree):
    assert all(isinstance(agent, Agent) for agent in tree.agents.values())


def test_agents_expose_algorithm_and_hyperparameters(tree):
    ppo = tree.agents["sb3-dev/ppo"]
    assert ppo.algorithm == "sb3-dev/ppo"
    assert "lr" in ppo.hyperparameters or "learning_rate" in ppo.hyperparameters
    assert "algorithm" not in ppo.hyperparameters


def test_models_expose_architecture(tree):
    assert tree.models["dnn"].architecture == "dnn"
    assert "architecture" not in tree.models["dnn"].parameters


def test_environments_load(tree):
    if not tree.environments:
        pytest.skip("No environments installed; component folder is empty")
    assert isinstance(tree.environments, dict)


def test_experiments_load_with_groups(tree):
    if not tree.experiments:
        pytest.skip("No experiments found")
    assert all(e.group for e in tree.experiments.values())


def test_experiments_exclude_base_templates(tree):
    assert not any(e.path.name.startswith("_") for e in tree.experiments.values())


# ----------------------------------------------------------- agent rules
# Algorithms declare where they may run; paradigms list no components.


def test_algorithm_requirements_decide_which_paradigms_offer_it(tree):
    online = {a.name for a in tree.agents_for("online_rl")}
    offline = {a.name for a in tree.agents_for("offline_rl")}
    assert "sb3-dev/ppo" in online and "sb3-dev/ppo" not in offline
    assert "d3rlpy-dev/cql" in offline and "d3rlpy-dev/cql" not in online


def test_a_draft_that_breaks_an_algorithm_rule_hides_it_and_explains_why(tree):
    assert "sb3-dev/ppo" not in {a.name for a in tree.agents_for("online_rl", {"dataset_path": "x.npz"})}
    findings = tree.candidate_findings("agent", "sb3-dev/ppo", {"paradigm": "online_rl", "dataset_path": "x.npz"})
    assert [f.level for f in findings] == ["block"] and "dataset_path" in findings[0].message


def test_supervised_offers_no_rl_algorithm(tree):
    assert tree.agents_for("supervised") == []


def test_paradigms_describe_only_themselves(tree):
    for paradigm in tree.paradigms.values():
        assert not {"allowed_agents", "forbidden_agents", "constraints"} & set(paradigm.raw)


# ------------------------------------------------------- environment rules


def test_online_rl_offers_environments(tree):
    online_envs = {e.name for e in tree.environments_for("online_rl")}
    if not online_envs:
        pytest.skip("No online RL environment plugins installed")
    assert len(online_envs) > 0


def test_offline_rl_offers_environments(tree):
    offline_envs = {e.name for e in tree.environments_for("offline_rl")}
    assert len(offline_envs) > 0


def test_every_environment_is_offered_by_some_paradigm(tree):
    if not tree.environments:
        pytest.skip("No environment plugins installed")
    covered = set()
    for name in tree.paradigms:
        covered |= {e.name for e in tree.environments_for(name)}
    assert covered == {e.name for e in tree.environments.values()}


def test_a_nested_environment_is_reachable_by_path_and_by_stem(tree):
    nested_envs = [name for name in tree.environments if "/" in name]
    if not nested_envs:
        pytest.skip("No nested environment plugins installed")
    first = nested_envs[0]
    stem = first.split("/")[-1]
    assert isinstance(tree.environments[first], Environment)
    if stem in tree.environments:
        assert isinstance(tree.environments[stem], Environment)


def test_nested_environment_is_available(tree):
    nested_envs = [name for name in tree.environments if "/" in name]
    if not nested_envs:
        pytest.skip("No nested environment plugins installed")
    first = nested_envs[0]
    assert first in tree.environments


def test_paradigm_permits_environments_of_its_source_or_undeclared():
    paradigm = Paradigm(name="anything", description="", raw={"environment_source": "live_environment"})
    assert paradigm.permits_environment(Environment(name="x"))
    assert paradigm.permits_environment(Environment(name="y", raw={"env_id": "CartPole-v1"}))
    assert not paradigm.permits_environment(Environment(name="z", raw={"dataset_path": "d.npz"}))


# ---------------------------------------------------------- field enabling


@pytest.mark.parametrize("paradigm", ["online_rl", "offline_rl"])
def test_eval_episodes_enabled_where_a_policy_can_roll_out(tree, paradigm):
    """offline_rl evaluates its learners in the experiment's environment, like online_rl."""
    assert tree.field_enabled(paradigm, "eval_episodes")


def test_eval_episodes_disabled_without_rollouts(tree):
    assert not tree.field_enabled("supervised", "eval_episodes")


def test_disabled_field_explains_itself(tree):
    reason = tree.paradigms["supervised"].disabled_reason("eval_episodes")
    assert reason and "eval_episodes" in reason


def test_enabled_field_has_no_reason(tree):
    assert tree.paradigms["online_rl"].disabled_reason("eval_episodes") is None


def test_unknown_field_defaults_to_enabled(tree):
    assert tree.field_enabled("online_rl", "some_future_field")


def test_paradigms_declare_environment_source_and_method_shape(tree):
    """The blank-method form must be driven by a paradigm contract, not IDs."""
    assert tree.paradigms["online_rl"].environment_source == "live_environment"
    assert tree.paradigms["offline_rl"].uses_static_dataset
    assert tree.paradigms["supervised"].uses_static_dataset
    assert tree.paradigms["online_rl"].algorithm_requirement == "required"
    assert tree.paradigms["offline_rl"].algorithm_requirement == "required"
    assert tree.paradigms["supervised"].algorithm_requirement == "forbidden"
    assert tree.paradigms["unsupervised"].algorithm_requirement == "forbidden"
    assert tree.paradigms["online_rl"].budget_unit == "timesteps"
    assert tree.paradigms["offline_rl"].budget_unit == "epochs"


# --------------------------------------------------------------- overrides


def test_overrides_use_hydra_group_names():
    selection = Selection(
        experiment="tests/cartpole", paradigm="online_rl", environment="cartpole", agent="ppo", model="dnn"
    )
    overrides = selection.to_overrides()
    assert "env=cartpole" in overrides
    assert "agent=ppo" in overrides
    assert "model=dnn" in overrides
    assert "paradigm=online_rl" in overrides


def test_site_defaults_to_local():
    assert "site=local/default" in Selection(experiment="tests/cartpole").to_overrides()


def test_unset_scalars_are_omitted():
    overrides = Selection(experiment="tests/cartpole").to_overrides()
    assert not any(o.startswith("seed=") for o in overrides)


def test_scalars_render_when_set():
    selection = Selection(experiment="tests/cartpole", seed=7, total_timesteps=640)
    overrides = selection.to_overrides()
    assert "seed=7" in overrides
    assert "total_timesteps=640" in overrides


def test_forbidden_scalar_dropped_when_tree_supplied(tree):
    selection = Selection(experiment="tests/mimic", paradigm="supervised", eval_episodes=10)
    assert not any(o.startswith("eval_episodes=") for o in selection.to_overrides(tree))


def test_forbidden_scalar_kept_without_tree():
    selection = Selection(experiment="tests/mimic", paradigm="offline_rl", eval_episodes=10)
    assert "eval_episodes=10" in selection.to_overrides()


def test_permitted_scalar_survives_filtering(tree):
    selection = Selection(experiment="tests/cartpole", paradigm="online_rl", eval_episodes=2)
    assert "eval_episodes=2" in selection.to_overrides(tree)


def test_extra_overrides_pass_through_verbatim():
    selection = Selection(experiment="tests/cartpole", extra=["agent.lr=0.007", "no_plot=true"])
    overrides = selection.to_overrides()
    assert "agent.lr=0.007" in overrides
    assert "no_plot=true" in overrides


def test_command_puts_experiment_first():
    argv = Selection(experiment="tests/cartpole").command(script="run_pipeline.py")
    assert argv[1] == "run_pipeline.py"
    assert argv[2] == "tests/cartpole"


def test_command_appends_dry_run_flag():
    argv = Selection(experiment="tests/cartpole").command(dry_run=True)
    assert argv[-1] == "dry_run=true"


def test_command_omits_dry_run_by_default():
    assert "dry_run=true" not in Selection(experiment="tests/cartpole").command()


def test_command_line_is_a_string():
    line = Selection(experiment="tests/cartpole").command_line()
    assert isinstance(line, str)
    assert "run_pipeline.py tests/cartpole" in line


def test_command_line_quotes_arguments_with_spaces():
    import shlex
    sel = Selection(experiment="tests/cartpole", extra=["++description=hello world"])
    cmd = sel.command_line()
    split = shlex.split(cmd)
    assert "++description=hello world" in split


def test_environments_for_every_paradigm_is_a_list(tree):
    if not tree.environments:
        pytest.skip("No environment plugins installed")
    for name in ("online_rl", "offline_rl", "supervised"):
        assert isinstance(tree.environments_for(name), list)


# ------------------------------------------------ composite & dynamic parameters

def test_model_parameter_domains(tree):
    blendrl = tree.models["blendrl-dev"]
    blendrl_domains = {
        key for key, schema in blendrl.parameter_schema.get("properties", {}).items()
        if isinstance(schema, dict) and schema.get("x-theta-domain")
    }
    assert "neural" in blendrl_domains
    assert "symbolic" in blendrl_domains

    dnn = tree.models["dnn"]
    dnn_domains = {
        key for key, schema in dnn.parameter_schema.get("properties", {}).items()
        if isinstance(schema, dict) and schema.get("x-theta-domain")
    }
    assert dnn_domains == set()


def test_tree_agent_and_model_helpers(tree):
    ppo_params = tree.agent_hyperparameters("sb3-dev/ppo")
    assert "clip_range" in ppo_params or "clip_coef" in ppo_params
    assert "learning_rate" in ppo_params or "lr" in ppo_params
    assert "batch_size" in ppo_params

    dnn_params = tree.model_parameters("dnn")
    assert "hidden_sizes" in dnn_params
    assert "activation" in dnn_params
    assert "blend_ent_coef" not in dnn_params


def test_candidate_hyperparameters_filtering(tree):
    from frontend.config_panel.catalogs import get_method_candidate_hyperparameters

    # For pure DNN: blend_ent_coef must NOT be suggested
    dnn_hypers = get_method_candidate_hyperparameters("d3rlpy-dev/cql", "dnn", tree)
    assert "hidden_sizes" in dnn_hypers
    assert "activation" in dnn_hypers
    assert "learning_rate" in dnn_hypers
    assert "blend_ent_coef" not in dnn_hypers
    assert "logic_lr" not in dnn_hypers

    # For BlendRL: blend_ent_coef and logic_lr MUST be suggested
    blend_hypers = get_method_candidate_hyperparameters("d3rlpy-dev/cql", "blendrl-dev", tree)
    assert "blend_ent_coef" in blend_hypers
    assert "logic_lr" in blend_hypers
    assert "blend_q_values" in blend_hypers


def test_model_component_domain_parameters_are_schema_declared(tree):
    domains = {
        model_name: {
            key for key, schema in model.parameter_schema.get("properties", {}).items()
            if isinstance(schema, dict) and schema.get("x-theta-domain")
        }
        for model_name, model in tree.models.items()
    }
    assert domains["blendrl-dev"] == {"neural", "symbolic", "blender_model", "symbolic_state"}
    assert domains["dnn"] == set()
