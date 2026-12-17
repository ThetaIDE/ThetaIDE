"""sb3_dev's grouped worker environments and CleanRL value loss."""
import numpy as np
import pytest

pytest.importorskip("stable_baselines3")
gym = pytest.importorskip("gymnasium")


def _cartpole():
    from stable_baselines3.common.monitor import Monitor
    return Monitor(gym.make("CartPole-v1"))


def test_grouped_workers_step_like_one_dummy_vec_env():
    from stable_baselines3.common.monitor import Monitor
    from stable_baselines3.common.vec_env import DummyVecEnv
    from src.usr.algorithms.sb3_dev.grouped_vec_env import GroupedSubprocVecEnv

    count = 7
    grouped = GroupedSubprocVecEnv([_cartpole] * count, workers=3)
    reference = DummyVecEnv([_cartpole] * count)
    try:
        assert [len(part) for part in grouped.slices] == [2, 3, 2]
        assert all(grouped.env_is_wrapped(Monitor))
        for venv in (grouped, reference):
            venv.seed(11)
        np.testing.assert_array_equal(grouped.reset(), reference.reset())
        rng = np.random.default_rng(0)
        for _ in range(60):
            actions = rng.integers(2, size=count)
            a, b = grouped.step(actions), reference.step(actions)
            for x, y in zip(a[:3], b[:3]):
                np.testing.assert_array_equal(x, y)
            for info_a, info_b in zip(a[3], b[3]):
                assert set(info_a) == set(info_b)
                if "terminal_observation" in info_a:
                    np.testing.assert_array_equal(info_a["terminal_observation"], info_b["terminal_observation"])
        assert grouped.get_attr("spec", indices=[4])[0].id == "CartPole-v1"
    finally:
        grouped.close()
        reference.close()


def test_cleanrl_value_loss_needs_value_clipping():
    from src.usr.algorithms.sb3_dev.theta_sb3_policy import ThetaPPO
    with pytest.raises(ValueError, match="clip_range_vf"):
        ThetaPPO("MlpPolicy", _cartpole(), value_loss="cleanrl")
    with pytest.raises(ValueError, match="value_loss must be one of"):
        ThetaPPO("MlpPolicy", _cartpole(), value_loss="huber")


def test_closing_reaps_every_worker():
    from src.usr.algorithms.sb3_dev.grouped_vec_env import GroupedSubprocVecEnv
    venv = GroupedSubprocVecEnv([_cartpole] * 4, workers=2)
    venv.reset()
    venv.step(np.zeros(4, dtype=int))
    venv.close()
    assert all(process.exitcode == 0 for process in venv.processes)
