"""Evaluation protocol of the editable SB3 provider used by BlendRL experiments."""
from src.app.core.execution import RunContext
from src.app.core.provider_catalog import ProviderCatalog
from src.app.core.provider_loader import load_module
from src.app.workspace import WorkspacePaths

import copy
import csv
import json
import random
from pathlib import Path
from types import SimpleNamespace

import gymnasium as gym
import numpy as np
import pytest
import torch
from hydra.core.hydra_config import HydraConfig
from omegaconf import OmegaConf
from stable_baselines3 import DQN, PPO
from stable_baselines3.common.monitor import Monitor
from stable_baselines3.common.vec_env import DummyVecEnv


# Loaded the way the worker loads it, so the runner's package-relative imports resolve.
manifest = Path(__file__).resolve().parents[1] / "src/usr/algorithms/sb3_dev/.theta_component.json"
runner = load_module(ProviderCatalog(manifests=[manifest]).package("sb3_dev"), "sb3_runner.py")


@pytest.mark.parametrize("algorithm", ["ppo", "dqn"])
@pytest.mark.parametrize("env_count", [1, 2])
def test_sampled_rollouts_reproduce_and_preserve_training_state(algorithm, env_count):
    resets = []

    class RecordReset(gym.Wrapper):
        def reset(self, **kwargs):
            obs, info = super().reset(**kwargs)
            resets.append(obs.copy())
            return obs, info

    env = DummyVecEnv([lambda: Monitor(RecordReset(gym.make("CartPole-v1", max_episode_steps=16)))] * env_count)
    if algorithm == "ppo":
        model = PPO("MlpPolicy", env, n_steps=8, batch_size=4, seed=73, device="cpu")
    else:
        model = DQN("MlpPolicy", env, buffer_size=32, learning_starts=100, seed=73, device="cpu")
        model.exploration_rate = .5
    model.policy.train()
    next(model.policy.children()).eval()  # preserve mixed module modes too
    modes = [module.training for module in model.policy.modules()]
    action_space = model.action_space
    action_rng = copy.deepcopy(action_space.np_random.bit_generator.state)
    python_state, numpy_state, torch_state = random.getstate(), np.random.get_state(), torch.get_rng_state()
    weights = {key: value.clone() for key, value in model.policy.state_dict().items()}
    try:
        results = runner.evaluate_sampled_policy(model, env, episodes=3, seed=100)
        assert all(len(values) == 3 for values in results)
        reset_count = len(resets)
        assert reset_count >= 3 + env_count
        assert [module.training for module in model.policy.modules()] == modes
        assert model.action_space is action_space
        assert model.action_space.np_random.bit_generator.state == action_rng
        assert random.getstate() == python_state
        after_numpy = np.random.get_state()
        assert numpy_state[0] == after_numpy[0] and numpy_state[2:] == after_numpy[2:]
        np.testing.assert_array_equal(numpy_state[1], after_numpy[1])
        assert torch.equal(torch.get_rng_state(), torch_state)
        for key, value in model.policy.state_dict().items():
            torch.testing.assert_close(value, weights[key], rtol=0, atol=0)
        assert runner.evaluate_sampled_policy(model, env, episodes=3, seed=100) == results
        np.testing.assert_array_equal(resets[:reset_count], resets[reset_count:])
    finally:
        env.close()


def test_failed_evaluation_also_restores_rng_and_policy_mode(monkeypatch):
    env = DummyVecEnv([lambda: Monitor(gym.make("CartPole-v1"))])
    model = PPO("MlpPolicy", env, n_steps=8, batch_size=4, seed=73, device="cpu")
    model.policy.train()
    state = torch.get_rng_state()

    def fail(*args, **kwargs):
        model.policy.eval()
        torch.rand(17)
        raise RuntimeError("evaluation failed")

    monkeypatch.setattr("stable_baselines3.common.evaluation.evaluate_policy", fail)
    try:
        with pytest.raises(RuntimeError, match="evaluation failed"):
            runner.evaluate_sampled_policy(model, env, episodes=1, seed=100)
        assert model.policy.training
        assert torch.equal(torch.get_rng_state(), state)
    finally:
        env.close()


@pytest.mark.parametrize("parallel_eval", [False, True])
@pytest.mark.parametrize("repeated,evaluation_seed,experiment_id", [
    (False, None, "e"), (True, 1234, "e"), (True, 0, "path/dir/e"), (False, None, "path/dir/e"),
])
def test_runner_records_sampled_evaluation_and_selects_its_best_checkpoint(
    own_workspace, tmp_path, monkeypatch, repeated, evaluation_seed, experiment_id, parallel_eval,
):
    calls = []

    def evaluate(model, env, **kwargs):
        assert kwargs["deterministic"] is False
        calls.append((model._n_updates, tuple(env._seeds), kwargs["n_eval_episodes"]))
        rewards = [10., 30.] if model._n_updates == 0 else [200., 300.]
        return rewards, [1, 1]

    monkeypatch.setattr("stable_baselines3.common.evaluation.evaluate_policy", evaluate)
    monkeypatch.setattr(HydraConfig, "get", staticmethod(lambda: SimpleNamespace(mode=SimpleNamespace(name="RUN"))))
    monkeypatch.chdir(tmp_path)
    cfg = OmegaConf.create({
        "group": "g", "experiment_id": experiment_id, "total_timesteps": 16, "seed": 73,
        "eval_freq_steps": 8, "eval_episodes": 2, "parallel_eval": parallel_eval,
        "agent": {"name": "ppo", "algorithm": "PPO", "n_steps": 8, "batch_size": 4, "n_epochs": 1},
        "model": {"sb3_native_policy": True}, "env": {"env_id": "CartPole-v1"},
        "telemetry": {"system_interval": 0},
        "variability": {"evaluation_seed": None},
    })
    if repeated:
        cfg.update({"variability_run_id": "run-1", "variability_method": "ppo",
                    "variability_version": "version_0", "variability_evaluation_seed": evaluation_seed})
    runner.execute(cfg, RunContext(
        'test', WorkspacePaths.for_process(),
        int(cfg.get('seed', 42)), tmp_path / 'src/usr/results/checkpoints' / cfg.group / cfg.experiment_id /
        cfg.agent.name / str(cfg.get('variability_version') or '')))
    base = evaluation_seed if repeated else 73 + 2**15
    envs = 2 if parallel_eval else 1
    assert calls == [(updates, tuple(range(base + index * envs, base + (index + 1) * envs)), 2)
                     for index, updates in enumerate((0, 0, 2))]
    directory = tmp_path / "src/usr/results/logs/g" / experiment_id / "ppo/version_0"
    rows = list(csv.DictReader((directory / "metrics.csv").open()))
    evaluations = [row for row in rows if row.get("eval/sampled_reward")]
    assert "eval/greedy_reward" not in rows[0]
    assert [float(row["step"]) for row in evaluations] == [0, 8, 16]
    assert [float(row["eval/sampled_reward"]) for row in evaluations] == [20, 20, 250]
    assert all(row["eval/reward"] == row["eval/sampled_reward"] for row in evaluations)
    assert float(evaluations[-1]["eval/sampled_reward_std"]) == 50
    events = [json.loads(line) for line in (directory / "evaluation_events.jsonl").read_text().splitlines()]
    assert [(event["training_step"], event["evaluation_mode"]) for event in events] == [
        (step, "sampled") for step in (0, 8, 16)]
    assert events[-1]["episode_outcomes"] == [200, 300]
    assert events[-1]["deterministic_actions"] is False
    assert all(event["evaluation_envs"] == envs for event in events)
    assert events[-1]["episode_lengths"] == [1, 1]
    assert all(event["metric"] == "eval/reward" and event["metric_aliases"] == ["eval/sampled_reward"]
               for event in events)
    from src.app.objectives.api import RunResult
    trial = RunResult(seed=73, status="completed", events=events)
    assert trial.curve("eval/reward") == trial.curve("eval/sampled_reward") == [(0, 20), (8, 20), (16, 250)]
    if repeated:
        assert all(event["run_id"] == "run-1" for event in events)
    root = tmp_path / "src/usr/results/checkpoints/g" / experiment_id / "ppo"
    if repeated:
        root /= "version_0"
    assert PPO.load(root / "best_model.zip")._n_updates == 2
    assert PPO.load(root / "latest_model.zip")._n_updates == 2
    runtime = json.loads((directory / "runtime.json").read_text())
    assert runtime["evaluation_protocol"]["primary_mode"] == "sampled"
    timing = runtime["timing"]
    assert timing["evaluation_seconds"] > 0
    assert timing["rollout_seconds"] > 0
    assert 0 < timing["simulator_seconds"] <= timing["rollout_seconds"]
    assert timing["update_seconds"] > 0
    assert timing["monitor_seconds"] == 0
    assert 0 < timing["evaluation_only_seconds"] <= timing["evaluation_seconds"]
    assert timing["training_seconds"] + timing["evaluation_seconds"] == pytest.approx(
        runtime["training_time_seconds"], abs=0.001
    )
    assert sum(timing[key] for key in ("setup_seconds", "training_seconds", "evaluation_seconds",
                                     "finalization_seconds")) == pytest.approx(timing["worker_seconds"], abs=0.001)


def test_runner_evaluates_one_episode_per_environment_and_profiles_updates(own_workspace, tmp_path, monkeypatch):
    calls = []

    def evaluate(model, env, **kwargs):
        calls.append((env.num_envs, kwargs["n_eval_episodes"]))
        return [1.0] * kwargs["n_eval_episodes"], [1] * kwargs["n_eval_episodes"]

    monkeypatch.setattr("stable_baselines3.common.evaluation.evaluate_policy", evaluate)
    monkeypatch.setattr(HydraConfig, "get", staticmethod(lambda: SimpleNamespace(mode=SimpleNamespace(name="RUN"))))
    monkeypatch.chdir(tmp_path)
    cfg = OmegaConf.create({
        "group": "g", "experiment_id": "e", "total_timesteps": 24, "seed": 5,
        "eval_freq_steps": 24, "eval_episodes": 11, "parallel_eval": True,
        "agent": {"name": "ppo", "algorithm": "PPO", "n_steps": 8, "batch_size": 4, "n_epochs": 1,
                  "profile_updates": 2},
        "model": {"sb3_native_policy": True}, "env": {"env_id": "CartPole-v1"},
        "telemetry": {"system_interval": 0}, "variability": {"evaluation_seed": None},
    })
    runner.execute(cfg, RunContext('test', WorkspacePaths.for_process(), 5,
                                   tmp_path / 'src/usr/results/checkpoints/g/e/ppo'))
    # More episodes than the former eight-environment cap still finish in one wave.
    assert calls and all(call == (11, 11) for call in calls)
    directory = tmp_path / "src/usr/results/logs/g/e/ppo/version_0"
    runtime = json.loads((directory / "runtime.json").read_text())
    assert runtime["evaluation_protocol"]["evaluation_envs"] == 11
    profile = runtime["update_profile"]
    assert profile["profiled_updates"] == 2  # updates 2 and 3 of 3; the first is warm-up
    assert profile["operator_calls"] > 0 and profile["wall_ms"] > 0
    assert profile["host_syncs"] == profile["kernel_launches"] == 0  # CPU run
    table = (directory / "update_profile.txt").read_text()
    assert table.startswith("event") and "aten::" in table


def test_sac_constructs_the_model_profiles_policy_export(own_workspace, tmp_path, monkeypatch):
    from stable_baselines3.sac.policies import SACPolicy
    from src.app.api import packages

    seen = []

    class CustomPolicy(SACPolicy):
        def __init__(self, *args, theta_config, **kwargs):
            super().__init__(*args, **kwargs)
            seen.append(theta_config["model"]["width"])

    workspace = WorkspacePaths.for_process()

    def get_export(reference, *, paths):
        assert reference == "export://test_model/sac"
        assert paths is workspace
        return CustomPolicy

    monkeypatch.setattr(packages, "configured_export", get_export)
    monkeypatch.setattr(HydraConfig, "get", staticmethod(
        lambda: SimpleNamespace(mode=SimpleNamespace(name="RUN"))
    ))
    monkeypatch.chdir(tmp_path)
    cfg = OmegaConf.create({
        "group": "g", "experiment_id": "sac", "total_timesteps": 2, "seed": 73,
        "eval_freq_steps": 2, "eval_episodes": 1,
        "agent": {"name": "sac", "algorithm": "SAC", "learning_starts": 100, "buffer_size": 10},
        "model": {"sb3_sac_policy": "export://test_model/sac", "width": 32},
        "env": {"env_id": "Pendulum-v1"},
        "telemetry": {"system_interval": 0},
    })
    context = RunContext("test", workspace, 73, tmp_path / "checkpoints")
    try:
        runner.execute(cfg, context)
    finally:
        context.close()
    assert seen == [32]


@pytest.mark.parametrize("value", [-1, 1.5, True])
def test_runner_rejects_invalid_update_profile_counts(own_workspace, tmp_path, monkeypatch, value):
    monkeypatch.setattr(HydraConfig, "get", staticmethod(lambda: SimpleNamespace(mode=SimpleNamespace(name="RUN"))))
    monkeypatch.chdir(tmp_path)
    cfg = OmegaConf.create({
        "group": "g", "experiment_id": "e", "total_timesteps": 8, "seed": 5, "eval_episodes": 1,
        "agent": {"name": "ppo", "algorithm": "PPO", "n_steps": 8, "batch_size": 4, "n_epochs": 1,
                  "profile_updates": value},
        "model": {"sb3_native_policy": True}, "env": {"env_id": "CartPole-v1"},
        "telemetry": {"system_interval": 0}, "variability": {"evaluation_seed": None},
    })
    with pytest.raises(ValueError, match="profile_updates"):
        runner.execute(cfg, RunContext('test', WorkspacePaths.for_process(), 5,
                                       tmp_path / 'src/usr/results/checkpoints/g/e/ppo'))


def test_metrics_reach_live_monitor_and_have_explicit_labels(tmp_path):
    from frontend.model import available_metrics, metric_points_from_api
    from frontend.monitor.panel import headline_metric
    from frontend.results.metrics_catalog import describe
    from src.app.telemetry.run import Run

    with Run(tmp_path, ["csv", "stream"], system_interval=0) as run:
        run.log({"eval/reward": 500., "eval/greedy_reward": 500., "eval/sampled_reward": 20.}, step=0)
    records = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    rows = [{**record["data"], "step": record["step"]} for record in records if record["type"] == "metrics"]
    current = {"metrics": metric_points_from_api(rows)}
    assert {"eval/greedy_reward", "eval/sampled_reward"} <= available_metrics(current)
    key, info = headline_metric(current, {})
    assert key == "reward" and info.label == "Greedy evaluation reward"
    assert describe("eval/sampled_reward").label == "Sampled evaluation reward"
