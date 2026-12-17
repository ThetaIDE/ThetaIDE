import runpy
from pathlib import Path

import gymnasium as gym
import numpy as np
import pytest

from src.usr.environments.metaworld_env.environment import CUPMetaWorld


Simulator = runpy.run_path(
    str(Path(__file__).parent / "fixtures" / "cup_metaworld" / "legacy_simulator.py")
)["Simulator"]


def test_seed_establishes_reproducible_observations_without_changing_global_numpy_state():
    first, second = CUPMetaWorld(Simulator()), CUPMetaWorld(Simulator())
    global_state = np.random.get_state()
    seeded, info = first.reset(seed=428)
    assert info == {}
    assert first.observation_space.contains(seeded)
    assert seeded.shape == (39,)
    assert first.action_space.shape == (4,)
    assert first.action_space.dtype == np.float32
    np.testing.assert_array_equal(first.action_space.low, [-1.0] * 4)
    np.testing.assert_array_equal(first.action_space.high, [1.0] * 4)
    np.testing.assert_array_equal(seeded, second.reset(seed=428)[0])
    np.testing.assert_array_equal(first.action_space.sample(), second.action_space.sample())
    first.step(np.ones(4, dtype=np.float32))
    second.step(np.ones(4, dtype=np.float32))
    next_observation, _ = first.reset()
    assert not np.array_equal(seeded[-3:], next_observation[-3:])
    np.testing.assert_array_equal(next_observation, second.reset()[0])
    np.testing.assert_array_equal(seeded, first.reset(seed=428)[0])
    assert not np.array_equal(seeded[-3:], second.reset(seed=429)[0][-3:])
    final_state = np.random.get_state()
    assert global_state[0] == final_state[0]
    np.testing.assert_array_equal(global_state[1], final_state[1])
    assert global_state[2:] == final_state[2:]


def test_horizon_is_a_truncation_and_success_does_not_end_the_episode():
    simulator = Simulator()
    env = CUPMetaWorld(simulator)
    with pytest.raises(gym.error.ResetNeeded):
        env.step(np.zeros(4, dtype=np.float32))
    env.reset(seed=0)
    for step in range(500):
        obs, reward, terminated, truncated, info = env.step(np.array([2, 0, 0, 0], dtype=np.float32))
        assert env.observation_space.contains(obs)
        assert reward == 3.0
        assert info["success"]
        assert not terminated
        assert truncated == (step == 499)
    with pytest.raises(gym.error.ResetNeeded):
        env.step(np.zeros(4, dtype=np.float32))
    env.close()
    assert simulator.closed
