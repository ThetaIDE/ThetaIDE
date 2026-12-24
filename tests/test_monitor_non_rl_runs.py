"""Tests for charting runs that are not reinforcement learning.

Every curve of a run is placed along one axis. A run that steps an environment logs `transitions`, and its
curves are placed by them; a supervised or unsupervised run logs none, and is placed by `step`. The axis is
chosen once per run, not per row: Lightning writes an epoch-level duplicate of each row *without* transitions,
which would otherwise double every RL curve.
"""

from __future__ import annotations

from frontend.monitor.panel import run_setup_label
from monitor_host import logged

# An RL run: evaluation rows, training rows, and Lightning's epoch duplicate.
RL_ROWS = [
    {"eval/reward": 20.0, "eval/reward_std": 8.5, "transitions": 0.0},
    {"losses/total_loss": 1.5, "losses/entropy": 0.69, "transitions": 512.0},
    {"eval/reward": 20.0, "step": 0.0},  # duplicate without transitions
    {"time/train": 0.3, "transitions": 600.0},
]

# A supervised run, as MLP component training module logs it.
SUPERVISED_ROWS = [
    {"epoch": 0.0, "step": 12.0, "train/loss": 0.60, "val/loss": 0.47},
    {"epoch": 1.0, "step": 24.0, "train/loss": 0.31, "val/loss": 0.22},
    {"epoch": 2.0, "step": 36.0, "train/loss": 0.12, "val/loss": 0.07},
]


def test_an_rl_run_is_placed_by_transitions_without_lightnings_duplicate():
    run = logged(*RL_ROWS)
    assert run.has_transitions
    assert run.points("eval/reward", "transitions") == [(0, 20.0)]
    assert run.points("losses/total_loss", "transitions") == [(512, 1.5)]
    assert run.progress() == 600


def test_a_supervised_run_is_placed_by_step():
    run = logged(*SUPERVISED_ROWS)
    assert not run.has_transitions
    assert run.points("train/loss") == [(12, 0.60), (24, 0.31), (36, 0.12)]
    assert run.points("val/loss") == [(12, 0.47), (24, 0.22), (36, 0.07)]
    assert run.progress() == 36


def test_the_counters_are_not_offered_as_metrics():
    """epoch and step place a point; charting them against themselves is noise."""
    assert list(logged(*SUPERVISED_ROWS).metrics) == ["train/loss", "val/loss"]
    assert list(logged({"transitions": 100.0, "step": 1.0, "epoch": 0.0}).metrics) == []


def test_only_paradigms_trained_on_a_fixed_dataset_are_placed_by_updates(monkeypatch):
    """Their `transitions` is the dataset size, constant while a learner trains, so it cannot place points."""
    from types import SimpleNamespace

    import frontend.config_panel.catalogs as catalogs
    from frontend.model import reads_static_dataset

    paradigms = {"offline_rl": SimpleNamespace(uses_static_dataset=True),
                 "online_rl": SimpleNamespace(uses_static_dataset=False)}
    monkeypatch.setattr(catalogs, "config_tree", lambda: SimpleNamespace(paradigms=paradigms))
    assert reads_static_dataset("offline_rl") and not reads_static_dataset("online_rl")
    assert not reads_static_dataset(None)


def _run(simulated=False, env="breast_cancer", agents=("clf",)):
    return {"simulated": simulated, "backend": {"agents": list(agents)}}, {"env": env}


def test_a_supervised_run_is_labelled_with_its_own_environment_and_method():
    """It read "CartPole-v1 / PPO" for every app-launched run, so a breast-cancer
    classifier announced itself as CartPole with PPO."""
    run, config = _run()
    assert run_setup_label(run, config) == "breast_cancer  /  CLF"


def test_an_rl_run_on_another_environment_is_labelled_correctly_too():
    """The literal mislabelled these as well, not only the agent-less paradigms."""
    run, config = _run(env="seaquest", agents=("ppo",))
    assert run_setup_label(run, config) == "seaquest  /  PPO"


def test_several_methods_are_joined():
    run, config = _run(agents=("clf", "clf_deep"))
    assert run_setup_label(run, config) == "breast_cancer  /  CLF + CLF_DEEP"


def test_the_simulated_demo_run_has_a_generic_label():
    """A simulated run has no environment or method to display."""
    run, _ = _run(simulated=True)
    assert run_setup_label(run, {}) == "Simulated run"


def test_a_run_missing_its_details_degrades_rather_than_raising():
    assert run_setup_label({"simulated": False}, {}) == "?  /  ?"


# ---------------------------------------------------------------------------
# A run is described by the experiment, not by the builder's defaults
# ---------------------------------------------------------------------------


def test_builder_config_does_not_assume_an_installed_environment():
    """A fresh IDE workspace has no environment component to use as a default."""
    from frontend.model import Config

    assert (Config().env, Config().total_timesteps) == ("", 10000)


def test_composed_facts_replace_the_defaults():
    from dataclasses import replace

    from frontend.model import Config

    class _Window:
        composed_facts = {"env": "breast_cancer", "seed": 42, "total_timesteps": 10000, "paradigm": "supervised"}
        config_for_run = __import__("frontend.app", fromlist=["Window"]).Window.config_for_run

    out = _Window.config_for_run(_Window(), Config())
    assert out.env == "breast_cancer"
    assert out == replace(Config(), env="breast_cancer", seed=42, total_timesteps=10000)


def test_a_run_launched_before_composing_keeps_its_config():
    from frontend.model import Config

    class _Window:
        config_for_run = __import__("frontend.app", fromlist=["Window"]).Window.config_for_run

    assert _Window.config_for_run(_Window(), Config()) == Config()


def test_the_paradigm_is_not_written_into_the_config():
    """Config has no paradigm field; it rides on the run record instead."""
    from frontend.model import Config

    class _Window:
        composed_facts = {"env": "breast_cancer", "paradigm": "supervised", "seed": None, "total_timesteps": None}
        config_for_run = __import__("frontend.app", fromlist=["Window"]).Window.config_for_run

    out = _Window.config_for_run(_Window(), Config())
    assert out.env == "breast_cancer"
    assert not hasattr(out, "paradigm")
    assert out.seed == Config().seed, "a missing fact must not overwrite a real value"


def test_every_environment_declares_what_it_is_judged_by():
    """The fallback should stay a safety net, not the usual path."""
    from frontend.config_model import ConfigTree

    tree = ConfigTree.discover()
    undeclared = [
        name
        for name, env in tree.environments.items()
        if "/" not in name and not env.raw.get("monitor_metric")
    ]
    assert not undeclared, f"environments with no monitor_metric: {sorted(undeclared)}"
