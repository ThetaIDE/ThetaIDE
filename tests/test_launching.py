"""The launch decisions shared by the desktop window and the headless daemon."""
from datetime import datetime

from frontend.launching import (
    composed_facts,
    launch_group,
    config_from_experiment,
    config_with_facts,
    next_experiment_id,
    plan_queue,
    queued_run,
    record_variant,
)
from frontend.model import Config


def no_unique(name, is_recover=False):
    raise AssertionError("an untimestamped, unlabelled launch keeps its result id")


def test_a_plain_launch_writes_to_its_result_id_and_may_replace_it():
    plan = plan_queue("g/cartpole", "cartpole", base_overrides=["seed=3", "++experiment_id='old'"], unique_id=no_unique)
    assert plan.experiment_id == "cartpole"
    assert plan.overrides == ["seed=3", "++experiment_id='cartpole'"]
    assert plan.overwrite is True and plan.extra == [] and plan.label == ""
    assert plan.command == "python run_pipeline.py g/cartpole seed=3 ++experiment_id='cartpole'"


def test_a_labelled_variant_gets_its_own_folder_and_never_overwrites():
    seen = []
    plan = plan_queue("g/cartpole", "cartpole", extra_overrides=["++model.use_edit=true"], label=" edit on! ",
                      unique_id=lambda name, is_recover=False: seen.append(name) or name)
    assert seen == ["cartpole-edit-on"]
    assert plan.overrides == ["++model.use_edit=true", "++experiment_id='cartpole-edit-on'"]
    assert plan.overwrite is False and plan.label == "edit on!"
    run = {"id": "r"}
    assert record_variant(run, plan.extra, plan.label) and run == {"id": "r", "overrides": ["++model.use_edit=true"], "label": "edit on!"}
    assert not record_variant({}, [], "")


def test_timestamped_ids_are_unique_within_a_stamp_and_on_disk(tmp_path):
    now = datetime(2026, 11, 15, 12, 0, 0)
    (tmp_path / "g" / "cartpole" / "1200-1115").mkdir(parents=True)  # already on disk
    issued: set = set()
    first = next_experiment_id("cartpole", group="g", issued=issued, logs_dir=tmp_path, now=now)
    second = next_experiment_id("cartpole", group="g", issued=issued, logs_dir=tmp_path, now=now)
    assert (first, second) == ("cartpole/1200-1115-2", "cartpole/1200-1115-3")
    legacy = next_experiment_id("cartpole", group="g", issued=issued, logs_dir=tmp_path, now=now,
                                stamp_format="%Y%m%d-%H%M%S")
    assert legacy == "cartpole/20261115-120000"  # an experiment's experiment_stamp_format is honoured
    assert next_experiment_id("keep/me", group="g", issued=issued, logs_dir=tmp_path, is_recover=True) == "keep/me"


def test_run_records_use_what_the_composed_experiment_declares():
    raw = {"experiment_id": "exp", "seed": 7, "methods": {"ppo": {"agent": "ppo", "lr": 0.001}}}
    config = config_from_experiment(raw, "fallback")
    assert (config.name, config.method_name, config.agent, config.seed, config.lr) == ("exp", "ppo", "ppo", 7, 0.001)
    assert config_from_experiment(None) == Config()
    assert config_from_experiment({"seed": 1}, "stem").name == "stem"

    facts = composed_facts({"env": {"name": "CartPole-v1"}, "seed": 9, "total_timesteps": 500, "paradigm": "online_rl"})
    assert facts == {"env": "CartPole-v1", "seed": 9, "total_timesteps": 500, "paradigm": "online_rl"}
    assert composed_facts(None) == {}
    with_facts = config_with_facts(config, facts)
    assert (with_facts.env, with_facts.seed, with_facts.total_timesteps) == ("CartPole-v1", 9, 500)

    job = {"job_id": "j1", "group": "g", "experiment_id": "exp", "position": 2, "unrelated": True}
    run = queued_run(with_facts, job, description="try", paradigm="online_rl")
    assert run["status"] == "queued" and run["simulated"] is False and run["queue_position"] == 2
    assert run["backend"]["job_id"] == "j1" and "unrelated" not in run["backend"]
    assert run["description"] == "try" and run["paradigm"] == "online_rl"


def test_a_resumed_study_keeps_its_folder_and_the_group_follows_the_composed_config():
    resume = {"tuning": {"component": "optuna", "options": {"optuna": {"study_mode": "resume"}}}}
    plan = plan_queue("g/x", "x", timestamp=True, composed=resume, unique_id=lambda name, **_: f"{name}/stamped")
    assert plan.experiment_id == "x"  # the study keeps writing to its folder
    stamped = plan_queue("g/x", "x", timestamp=True, composed={}, unique_id=lambda name, **_: f"{name}/stamped")
    assert stamped.experiment_id == "x/stamped"
    assert launch_group({"group": "sweeps"}, "g/x") == "sweeps"
    assert launch_group({}, "g/x") == "g" and launch_group(None, None) is None
