"""Transition datasets, contract ``theta.transitions/v1``.

A dataset is a directory of ``.npz`` chunks with a ``manifest.json`` written last;
a directory without the manifest is incomplete and is never read. A run's dataset
lives at ``dataset_dir(<run artifact directory>)``, so the run that produced it
implies its address.

Each episode is stored contiguously. ``timestep`` is the producer's transition index
(the online run's transition count when the step happened), so ``timestep < n`` selects
exactly what the producer had experienced after ``n`` transitions. ``terminated`` marks
an environment terminal; ``truncated`` marks a time limit or an episode the producer
stopped recording (the end of training).
"""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

import numpy as np

TRANSITIONS_CONTRACT = "theta.transitions/v1"
DATASET_DIR = "dataset"
MANIFEST = "manifest.json"
FIELDS = ("obs", "action", "reward", "next_obs", "terminated", "truncated", "timestep")


def dataset_dir(artifacts) -> Path:
    """Where a run's transition dataset lives, given the run's artifact directory."""
    return Path(artifacts) / DATASET_DIR


class TransitionWriter:
    """Records the transitions of ``num_envs`` parallel environments, one ``add`` per vector step."""

    def __init__(self, directory, *, num_envs: int, environment: dict, producer: dict, chunk_size: int = 100_000):
        if type(num_envs) is not int or num_envs < 1:
            raise ValueError("TransitionWriter needs a positive integer num_envs")
        if not isinstance(environment, dict) or not environment.get("env_id"):
            raise ValueError("TransitionWriter needs environment['env_id']")
        if type(chunk_size) is not int or chunk_size < 1:
            raise ValueError("TransitionWriter needs a positive integer chunk_size")
        self.directory = Path(directory)
        if self.directory.exists() and any(self.directory.iterdir()):
            raise FileExistsError(f"Dataset directory {self.directory} is not empty")
        self.directory.mkdir(parents=True, exist_ok=True)
        self.num_envs, self.environment, self.producer, self.chunk_size = num_envs, dict(environment), dict(producer), chunk_size
        self.steps = 0
        self.transitions = 0
        self.episodes = 0
        self.chunks: list[str] = []
        self._open = [[] for _ in range(num_envs)]
        self._pending: list[dict] = []
        self._pending_count = 0
        self._spaces = None
        self._closed = False

    def add(self, obs, action, reward, next_obs, terminated, truncated):
        """One vector step: every argument has a leading dimension of ``num_envs``.

        ``next_obs`` is the observation that followed the action, before any automatic reset.
        """
        if self._closed:
            raise RuntimeError("TransitionWriter is closed")
        arrays = [np.asarray(value) for value in (obs, action, reward, next_obs, terminated, truncated)]
        if any(len(value) != self.num_envs for value in arrays):
            raise ValueError(f"Every field needs a leading dimension of {self.num_envs} environments")
        obs, action, reward, next_obs, terminated, truncated = arrays
        if self._spaces is None:
            self._spaces = {"observation": {"shape": list(obs.shape[1:]), "dtype": str(obs.dtype)},
                            "action": {"shape": list(action.shape[1:]), "dtype": str(action.dtype)}}
        for env in range(self.num_envs):
            row = {"obs": obs[env], "action": action[env], "reward": float(reward[env]), "next_obs": next_obs[env],
                   "terminated": bool(terminated[env]), "truncated": bool(truncated[env]) and not bool(terminated[env]),
                   "timestep": self.steps + env}
            self._open[env].append(row)
            if row["terminated"] or row["truncated"]:
                self._finish(env)
        self.steps += self.num_envs

    def _finish(self, env):
        episode, self._open[env] = self._open[env], []
        if not episode:
            return
        self._pending.extend(episode)
        self._pending_count += len(episode)
        self.episodes += 1
        if self._pending_count >= self.chunk_size:
            self._write_chunk()

    def _write_chunk(self):
        if not self._pending:
            return
        name = f"chunk_{len(self.chunks):05d}.npz"
        columns = {field: np.stack([row[field] for row in self._pending]) for field in FIELDS}
        columns["reward"] = columns["reward"].astype(np.float32)
        columns["timestep"] = columns["timestep"].astype(np.int64)
        temporary = self.directory / (name + ".tmp")
        with temporary.open("wb") as stream:
            np.savez(stream, **columns)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.directory / name)
        self.chunks.append(name)
        self.transitions += len(self._pending)
        self._pending, self._pending_count = [], 0

    def close(self) -> dict:
        """Store episodes still in progress as truncated, write the manifest and return the artifact record."""
        if self._closed:
            raise RuntimeError("TransitionWriter is closed")
        for env, episode in enumerate(self._open):
            if episode:
                episode[-1]["truncated"] = True
                self._finish(env)
        self._write_chunk()
        self._closed = True
        if not self.transitions:
            raise ValueError("TransitionWriter recorded no transitions")
        manifest = {"contract": TRANSITIONS_CONTRACT, "transitions": self.transitions, "episodes": self.episodes,
                    "chunks": self.chunks, "environment": self.environment, **self._spaces,
                    "producer": self.producer,
                    "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
        temporary = self.directory / (MANIFEST + ".tmp")
        temporary.write_text(json.dumps(manifest, indent=2, allow_nan=False), encoding="utf-8")
        os.replace(temporary, self.directory / MANIFEST)
        return {"path": str(self.directory), "kind": "dataset", "format": TRANSITIONS_CONTRACT,
                "transitions": self.transitions}


def read_manifest(directory) -> dict:
    """A complete dataset's manifest; anything else is an error naming the directory."""
    path = Path(directory).expanduser() / MANIFEST
    if not path.is_file():
        raise FileNotFoundError(f"{Path(directory)} is not a {TRANSITIONS_CONTRACT} dataset: {MANIFEST} is missing")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("contract") != TRANSITIONS_CONTRACT:
        raise ValueError(f"{path}: contract {manifest.get('contract')!r} is not {TRANSITIONS_CONTRACT}")
    return manifest


class TransitionReader:
    """Reads one or more ``theta.transitions/v1`` datasets into tensors.

    ``dones`` is every episode end (terminal or truncation); ``terminals`` and ``timeouts``
    separate them. ``prefix(n)`` keeps what the producer had experienced after ``n`` transitions.
    """

    def __init__(self, dataset_dirs, device="cpu"):
        import torch

        directories = [dataset_dirs] if isinstance(dataset_dirs, (str, Path)) else list(dataset_dirs)
        if not directories:
            raise ValueError("TransitionReader needs at least one dataset directory")
        self.manifests = [read_manifest(directory) for directory in directories]
        environments = {json.dumps(manifest["environment"], sort_keys=True) for manifest in self.manifests}
        if len(environments) != 1:
            raise ValueError("TransitionReader cannot combine datasets recorded in different environments")
        self.environment = self.manifests[0]["environment"]
        self.files = []
        columns = {field: [] for field in FIELDS}
        for directory, manifest in zip(directories, self.manifests):
            count = 0
            for name in manifest["chunks"]:
                path = Path(directory).expanduser() / name
                self.files.append(path)
                with np.load(path) as chunk:
                    for field in FIELDS:
                        columns[field].append(chunk[field])
                    count += len(chunk["timestep"])
            if count != manifest["transitions"]:
                raise ValueError(f"{directory}: chunks hold {count} transitions; the manifest records {manifest['transitions']}")
        arrays = {field: np.concatenate(values) for field, values in columns.items()}
        self._from_arrays(arrays, torch)
        self.device = device

    def _from_arrays(self, arrays, torch):
        self._arrays = arrays
        self.obs = torch.from_numpy(arrays["obs"])
        self.actions = torch.from_numpy(arrays["action"])
        self.rewards = torch.from_numpy(arrays["reward"])
        self.next_obs = torch.from_numpy(arrays["next_obs"])
        self.terminals = torch.from_numpy(arrays["terminated"])
        self.timeouts = torch.from_numpy(arrays["truncated"])
        self.dones = (self.terminals | self.timeouts).to(torch.float32)
        self.timesteps = torch.from_numpy(arrays["timestep"])
        self.limit = len(self.obs)

    def _subset(self, indices, arrays):
        import torch

        reader = TransitionReader.__new__(TransitionReader)
        reader.manifests, reader.environment, reader.files = self.manifests, self.environment, self.files
        reader._device = "cpu"
        reader._from_arrays({field: value[indices] for field, value in arrays.items()}, torch)
        return reader

    def prefix(self, transitions: int) -> TransitionReader:
        """The transitions the producer had experienced after ``transitions`` steps.

        An episode cut by the prefix ends in a truncation.
        """
        if type(transitions) is not int or transitions < 1:
            raise ValueError("prefix needs a positive integer transition count")
        keep = self._arrays["timestep"] < transitions
        if not keep.any():
            raise ValueError(f"The dataset holds no transitions before timestep {transitions}")
        arrays = {field: value.copy() for field, value in self._arrays.items()}
        ends = arrays["terminated"] | arrays["truncated"]
        # Episodes are contiguous, so a kept transition whose successor is dropped mid-episode was cut.
        cut = keep & ~ends & ~np.append(keep[1:], False)
        arrays["truncated"] = arrays["truncated"] | cut
        return self._subset(np.flatnonzero(keep), arrays)

    @property
    def device(self):
        return getattr(self, "_device", "cpu")

    @device.setter
    def device(self, dev):
        import torch

        self._device = dev
        # Vector datasets (obs.ndim <= 2) preload onto the accelerator.
        if self.obs.numel() > 0 and self.obs.ndim <= 2 and str(dev) != "cpu":
            self.obs = self.obs.to(dev, dtype=torch.float32)
            self.actions = self.actions.to(dev, dtype=torch.long)
            self.rewards = self.rewards.to(dev, dtype=torch.float32)
            self.next_obs = self.next_obs.to(dev, dtype=torch.float32)
            self.dones = self.dones.to(dev, dtype=torch.float32)

    def to(self, device):
        self.device = device
        return self

    def set_limit(self, limit):
        """Expose at most ``limit`` transitions."""
        self.limit = min(limit, len(self.obs))

    def _batch(self, idxs, device):
        import torch

        return {
            "obs": self.obs[idxs].to(device, dtype=torch.float32, non_blocking=True),
            "action": self.actions[idxs].to(device, dtype=torch.long, non_blocking=True),
            "reward": self.rewards[idxs].to(device, dtype=torch.float32, non_blocking=True),
            "next_obs": self.next_obs[idxs].to(device, dtype=torch.float32, non_blocking=True),
            "done": self.dones[idxs].to(device, dtype=torch.float32, non_blocking=True),
        }

    def sample(self, batch_size, last=False):
        """Sample a batch of transitions."""
        import torch

        target_device = self.obs.device if self.obs.is_cuda else "cpu"
        if last:
            idxs = torch.arange(max(0, self.limit - batch_size), self.limit, device=target_device)
        else:
            idxs = torch.randint(0, self.limit, (batch_size,), device=target_device)
        return self._batch(idxs, self.device)

    def get_batch(self, idxs, device=None):
        """Get a specific batch of transitions by indices."""
        import torch

        idxs = idxs if isinstance(idxs, torch.Tensor) else torch.tensor(idxs, dtype=torch.long)
        return self._batch(idxs.to(self.obs.device if self.obs.is_cuda else "cpu"), device or self.device)

    def split(self, val_ratio=0.1, seed=42):
        """Split into (train, validation) readers by whole episodes."""
        n_total = len(self.obs)
        if n_total <= 1 or val_ratio <= 0.0 or val_ratio >= 1.0:
            return self, None
        ends = np.flatnonzero(self._arrays["terminated"] | self._arrays["truncated"])
        if len(ends) < 2:
            raise ValueError("Cannot split the dataset by episode: it holds fewer than two episodes.")
        starts = np.concatenate([[0], ends[:-1] + 1])
        episodes = [np.arange(start, end + 1) for start, end in zip(starts, ends)]
        rng = np.random.default_rng(seed)
        validation = set(rng.permutation(len(episodes))[:max(1, int(round(len(episodes) * val_ratio)))].tolist())
        train = np.concatenate([e for i, e in enumerate(episodes) if i not in validation])
        val = np.concatenate([e for i, e in enumerate(episodes) if i in validation])
        return self._subset(train, self._arrays), self._subset(val, self._arrays)

    def __len__(self):
        return len(self.obs)
