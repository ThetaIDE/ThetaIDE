from pathlib import Path

import gymnasium as gym
import numpy as np
import torch
from omegaconf import OmegaConf

from src.usr.algorithms.cup.learner import build_learner, multitask_obs
from src.usr.algorithms.cup.runner import UpdateMetrics


def test_cup_updates_the_continuous_actor_with_cached_source_outputs():
    setup = OmegaConf.load(Path(__file__).parent / "fixtures" / "cup_metaworld" / "learner.yaml")
    obs = gym.spaces.Box(-1, 1, shape=(39,))
    act = gym.spaces.Box(-1, 1, shape=(4,))
    device = torch.device("cpu")

    with torch.random.fork_rng(devices=[]):
        torch.manual_seed(100)
        learner = build_learner(setup.agent, setup.model, obs, act, device)
        from mtrl.replay_buffer import ReplayBuffer

        replay = ReplayBuffer(obs.shape, (1,), act.shape, 8, 8, device, num_experts=3)
        rng = np.random.default_rng(64)
        observations = rng.uniform(-1, 1, (8, *obs.shape)).astype(np.float32)
        for observation in observations:
            replay.add(observation, np.zeros(4), 1.0, observation, False, task_obs=0,
                       expert_mean=np.ones((3, 4)), expert_var=np.zeros((3, 4)))
        before = learner.select_action(multitask_obs(observations), modes=["eval"])
        metrics = UpdateMetrics()
        metrics.enabled = True
        learner.update(replay, metrics, step=1, use_expert=True, buffer_index_to_sample=np.arange(8))
        after = learner.select_action(multitask_obs(observations), modes=["eval"])

    assert after.shape == (8, 4)
    assert np.isfinite(after).all()
    assert all(act.contains(row) for row in after)
    assert not np.array_equal(before, after)
    assert torch.isfinite(metrics.values["train/expert_kl"])
