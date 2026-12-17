"""Episodic evaluation in the experiment's environment, for any policy given as ``act(obs) -> action``.

The experiment defines the evaluation: ``env.env_id`` and ``eval_episodes``. A backend that
cannot evaluate in a simulator itself (an offline learner) passes its policy here. Seeds follow
the online RL adapters' rule, so an online and an offline run evaluate on the same episode starts
at the same event index: the base is the launch's evaluation seed, else the experiment's
``variability.evaluation_seed``, else 10000000; event ``i`` resets with ``(base + i) mod (2^32 - 1)``.
"""
from __future__ import annotations

import json
import time


def evaluation_seed_base(cfg) -> int:
    base = cfg.get("variability_evaluation_seed")
    if base is None:
        base = (cfg.get("variability") or {}).get("evaluation_seed")
    return 10000000 if base is None else int(base)


class EnvironmentEvaluator:
    """Runs ``eval_episodes`` episodes per call and logs ``eval/reward`` to the telemetry run."""

    def __init__(self, cfg, run, *, method: str, run_id: str):
        env_id = (cfg.get("env") or {}).get("env_id")
        if not env_id:
            raise ValueError("Environment evaluation needs the experiment's env.env_id")
        episodes = cfg.get("eval_episodes")
        if isinstance(episodes, bool) or not isinstance(episodes, int) or episodes < 1:
            raise ValueError("Environment evaluation needs a positive integer eval_episodes")
        self.env_id, self.episodes, self.run = str(env_id), episodes, run
        self.method, self.run_id = method, run_id
        self.base = evaluation_seed_base(cfg)
        self.index = 0
        self.env = None

    def evaluate(self, act, *, step: int, transitions: int, deterministic: bool = True) -> float:
        import gymnasium as gym
        import numpy as np

        from src.app.monitoring.api import preserve_rng

        if self.env is None:
            self.env = gym.make(self.env_id)
        seed = (self.base + self.index) % (2**32 - 1)
        rewards, lengths = [], []
        started = time.monotonic()
        with preserve_rng(), self.run.phase("testing", "Testing policy", episodes=self.episodes,
                                            environments=1, transitions=int(transitions)):
            observation, _ = self.env.reset(seed=seed)
            for episode in range(self.episodes):
                if episode:
                    observation, _ = self.env.reset()
                total, length, done = 0.0, 0, False
                while not done:
                    observation, reward, terminated, truncated, _ = self.env.step(act(observation))
                    total, length, done = total + float(reward), length + 1, terminated or truncated
                rewards.append(total)
                lengths.append(length)
        reward, spread = float(np.mean(rewards)), float(np.std(rewards))
        self.run.log({"eval/reward": reward, "eval/reward_std": spread}, step=int(step), transitions=int(transitions))
        event = {"schema_version": 1, "run_id": self.run_id, "method": self.method, "event_index": self.index,
                 "training_step": int(transitions), "checkpoint": "in-memory policy", "metric": "eval/reward",
                 "evaluation_mode": "greedy" if deterministic else "sampled", "episode_count": len(rewards),
                 "evaluation_seed": seed, "seed_policy": "(base plus event index) modulo (2^32 minus 1)",
                 "deterministic_actions": deterministic, "episode_outcomes": rewards, "episode_lengths": lengths,
                 "rollout_seconds": round(time.monotonic() - started, 6)}
        with (self.run.version_dir / "evaluation_events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, allow_nan=False) + "\n")
        print(f"[Evaluation] transitions={transitions}: reward={reward:.1f} over {self.episodes} episodes", flush=True)
        self.index += 1
        return reward

    def close(self):
        if self.env is not None:
            self.env.close()
            self.env = None
