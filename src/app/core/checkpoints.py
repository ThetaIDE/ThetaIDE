"""Periodic checkpoints during training, set by the experiment with one of two keys:

    checkpoint_every_steps: 25000   # save each time training passes another 25,000 transitions
    num_checkpoints: 10             # or: this many, spread evenly over total_timesteps

The last checkpoint of either schedule falls at total_timesteps, so the trained model is always among them.
Neither key set: no periodic checkpoints (best_model and the final save still happen as before).

    save_models: false              # save no trained models at all: no best, final or periodic checkpoints

save_models defaults to true. Turning it off is for experiments read only through their metrics, such as
tuning sweeps and held-out comparisons, and the periodic keys cannot be set with it. Runners need not know:
each reports its model files in RunResult.artifacts (kind "checkpoint"), and the worker deletes them once
the run returns (discard_models). Role "training_state" stays, because a tuner can continue from it.
Only transition-counted training (online RL) takes them; epoch-based paradigms use eval_every_n_epochs.
The Lightning callback that saves them is PeriodicCheckpointCallback in callbacks.py: this module stays
free of Lightning and torch because the GUI imports it (through validation) at startup.
"""

from __future__ import annotations

import math
import shutil
from pathlib import Path
from typing import Any

SAVE_KEY = "save_models"
EVERY_KEY = "checkpoint_every_steps"
COUNT_KEY = "num_checkpoints"
KEYS = (EVERY_KEY, COUNT_KEY)
TRANSITION_PARADIGMS = ("online_rl",)


def _get(cfg: Any, key: str) -> Any:
    return cfg.get(key, None) if hasattr(cfg, "get") else getattr(cfg, key, None)


def checkpoint_errors(cfg: Any) -> list[str]:
    """What is wrong with the experiment's checkpoint keys, if anything."""
    save = _get(cfg, SAVE_KEY)
    if save is not None and not isinstance(save, bool):
        return [f"'{SAVE_KEY}' must be true or false (got {save!r})."]
    set_keys = [key for key in KEYS if _get(cfg, key) is not None]
    if save is False and set_keys:
        return [f"'{set_keys[0]}' asks for checkpoints, but '{SAVE_KEY}' is false."]
    if not set_keys:
        return []
    if len(set_keys) == 2:
        return [f"Set either '{EVERY_KEY}' or '{COUNT_KEY}', not both."]
    key = set_keys[0]
    value = _get(cfg, key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return [f"'{key}' must be a whole number of at least 1 (got {value!r})."]
    paradigm = _get(cfg, "paradigm")
    if paradigm not in TRANSITION_PARADIGMS:
        return [
            f"'{key}' counts transitions, which paradigm '{paradigm}' does not train by. "
            f"Use 'eval_every_n_epochs' to checkpoint by epoch instead."
        ]
    return []


def checkpoint_interval(cfg: Any) -> int | None:
    """Transitions between periodic checkpoints, or None when the experiment asks for none."""
    every, count = _get(cfg, EVERY_KEY), _get(cfg, COUNT_KEY)
    if every:
        return int(every)
    if count:
        total = int(_get(cfg, "total_timesteps") or 0)
        return max(1, math.ceil(total / int(count))) if total else None
    return None


class CheckpointSchedule:
    """Says when a checkpoint is due as the transition count grows."""

    def __init__(self, interval: int, total: int | None):
        self.interval, self.total = interval, total
        self.next = self._capped(interval)

    def _capped(self, target: int) -> int:
        return min(target, self.total) if self.total else target

    def due(self, transitions: int) -> bool:
        """True once per crossed threshold (several crossed at once still give one checkpoint)."""
        if transitions < self.next:
            return False
        reached_total = bool(self.total) and transitions >= self.total
        self.next = math.inf if reached_total else self._capped((transitions // self.interval + 1) * self.interval)
        return True


def checkpoint_name(transitions: int) -> str:
    return f"step_{transitions:09d}"


def saves_models(cfg: Any) -> bool:
    """Whether the runner should save trained models (best, final and periodic checkpoints)."""
    return _get(cfg, SAVE_KEY) is not False


def discard_models(artifacts: list[dict], directory: Path) -> list[dict]:
    """Delete the model checkpoints a run reported inside its artifact directory; return the other artifacts.

    A reported file is deleted. A reported folder below the directory is deleted whole; when the run reports
    the artifact directory itself (Lightning does), only its .ckpt files go, so the run's records stay.
    """
    root = Path(directory).resolve()
    kept = []
    for artifact in artifacts:
        if artifact.get("kind") != "checkpoint" or artifact.get("role") == "training_state":
            kept.append(artifact)
            continue
        path = Path(artifact["path"]).resolve()
        if path != root and root not in path.parents:
            raise ValueError(f"Checkpoint {path} lies outside the run's artifact directory {root}")
        if path == root:
            for checkpoint in root.rglob("*.ckpt"):
                checkpoint.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    return kept
