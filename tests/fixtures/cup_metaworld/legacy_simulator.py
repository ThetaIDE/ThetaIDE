import numpy as np
from gymnasium.spaces import Box


class Simulator:
    max_path_length = 500
    action_space = Box(-1.0, 1.0, shape=(4,), dtype=np.float32)
    observation_space = Box(-2.0, 2.0, shape=(39,), dtype=np.float32)

    def __init__(self):
        self._prev_obs = np.zeros(18)
        self._goal = np.zeros(3)
        self.closed = False

    def _observation(self, frame):
        obs = np.concatenate((frame, self._prev_obs, self._goal))
        self._prev_obs = frame
        return obs

    def reset(self):
        self._goal = np.random.uniform(-1, 1, 3)
        return self._observation(np.zeros(18))

    def step(self, action):
        obs = self._observation(np.tile(action[0], 18))
        return obs, 3.0, False, {"success": bool(action[0] == 1.0)}

    def close(self):
        self.closed = True
