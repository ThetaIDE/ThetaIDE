import gymnasium as gym
import numpy as np
import pytest
from minigrid.core.actions import Actions

from src.usr.environments.h_ppo_doorkey.doorkey import PaperDoorKey


@pytest.mark.parametrize("size", [8, 16])
@pytest.mark.parametrize("keys", [1, 2, 4])
def test_reset_and_action_interface(size, keys):
    env_id = (f"MiniGrid-DoorKey-{size}x{size}-v0" if keys == 1 else
              f"Theta-HPPO-DoorKey-{size}x{size}-{keys}Keys-v0")
    env = PaperDoorKey(gym.make(env_id))
    try:
        obs, _ = env.reset(seed=11)
        assert env.observation_space.contains(obs)
        assert env.action_space.n == 5
        assert env.actions[4] == Actions.toggle
        assert env.unwrapped.max_steps == 10 * size**2
        raw = env.unwrapped
        colors = {cell.color for cell in raw.grid.grid if cell is not None and cell.type == "key"}
        door = next(cell for cell in raw.grid.grid if cell is not None and cell.type == "door")
        assert len(colors) == keys and door.color in colors and door.is_locked
        np.testing.assert_array_equal(obs, env.reset(seed=11)[0])
        facing = raw.agent_dir
        obs, reward, terminated, truncated, _ = env.step(0)
        assert raw.agent_dir == (facing - 1) % 4
        assert env.observation_space.contains(obs)
        assert reward == 0 and not terminated and not truncated
    finally:
        env.close()


@pytest.mark.parametrize("size", [8, 16])
@pytest.mark.parametrize("keys", [2, 4])
def test_multikey_layout_has_a_route_without_moving_a_distractor(size, keys):
    env = gym.make(f"Theta-HPPO-DoorKey-{size}x{size}-{keys}Keys-v0")
    try:
        raw = env.unwrapped
        for seed in range(50):
            env.reset(seed=seed)
            door = next(obj for obj in raw.grid.grid if getattr(obj, "type", None) == "door")
            key = next(obj for obj in raw.grid.grid
                       if getattr(obj, "type", None) == "key" and obj.color == door.color)
            goal = next(obj for obj in raw.grid.grid if getattr(obj, "type", None) == "goal")
            start = (*raw.agent_pos, 0)
            seen = {start}
            queue = [start]
            for x, y, stage in queue:
                neighbors = [(x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)]
                for position in neighbors:
                    obj = raw.grid.get(*position)
                    if obj is None or obj is goal or (obj is key and stage >= 1) or (obj is door and stage == 2):
                        next_state = (*position, stage)
                    elif obj is key and stage == 0:
                        next_state = (x, y, 1)
                    elif obj is door and stage == 1:
                        next_state = (x, y, 2)
                    else:
                        continue
                    if next_state not in seen:
                        seen.add(next_state)
                        queue.append(next_state)
            assert (*goal.init_pos, 2) in seen, (size, keys, seed)
    finally:
        env.close()


def test_pickup_rule_uses_matching_door_color_without_changing_image():
    from minigrid.core.constants import OBJECT_TO_IDX
    from minigrid.core.world_object import Key

    env = PaperDoorKey(gym.make("MiniGrid-DoorKey-16x16-v0"))
    try:
        env.reset(seed=10)
        raw = env.unwrapped
        raw.agent_pos = (2, 5)
        raw.agent_dir = 2  # Facing the western boundary, away from the door.
        raw.grid.set(1, 5, Key(env.door.color))
        image = raw.gen_obs()["image"]
        assert not (image[..., 0] == OBJECT_TO_IDX["door"]).any()
        obs = env._observation(image)
        np.testing.assert_array_equal(obs[:147], image.ravel())
        np.testing.assert_array_equal(obs[147:], [0, 0, 0, 1, 0])
        raw.grid.set(1, 5, Key("blue"))
        np.testing.assert_array_equal(env._observation(raw.gen_obs()["image"])[147:], np.zeros(5))
        env.step(3)
        raw.step_count = raw.max_steps - 1
        _, reward, _, truncated, info = env.step(0)
        assert truncated and reward == 0
        assert info["hppo_outcome"] == {
            "wrong_key": True, "matching_key": False, "unlocked_door": False, "reached_goal": False
        }
    finally:
        env.close()


def test_unlock_and_visible_goal_are_grounded_across_the_doorway():
    from minigrid.core.constants import OBJECT_TO_IDX
    from minigrid.core.world_object import Key

    env = PaperDoorKey(gym.make("MiniGrid-DoorKey-16x16-v0"))
    try:
        env.reset(seed=10)
        raw = env.unwrapped
        door_x, door_y = env.door.cur_pos
        raw.agent_pos = (door_x - 1, door_y)
        raw.agent_dir = 0
        raw.carrying = Key("blue")
        np.testing.assert_array_equal(env._observation(raw.gen_obs()["image"])[147:], np.zeros(5))
        raw.carrying = Key(env.door.color)
        assert env._observation(raw.gen_obs()["image"])[-1] == 1
        env.step(4)
        assert env.door.is_open
        raw.agent_pos = (raw.width - 3, raw.height - 2)
        raw.agent_dir = 0
        image = raw.gen_obs()["image"]
        assert not (image[..., 0] == OBJECT_TO_IDX["door"]).any()
        np.testing.assert_array_equal(env._observation(image)[147:], [0, 0, 1, 0, 0])
        _, reward, terminated, _, info = env.step(2)
        assert terminated and reward > 0
        assert info["hppo_outcome"] == {
            "wrong_key": False, "matching_key": True, "unlocked_door": True, "reached_goal": True
        }
    finally:
        env.close()
