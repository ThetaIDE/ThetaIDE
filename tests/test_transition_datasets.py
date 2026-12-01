import json

import numpy as np
import pytest

from src.app.transition_datasets import (TRANSITIONS_CONTRACT, TransitionReader, TransitionWriter, dataset_dir,
                                   read_manifest)

ENV = {"env_id": "CartPole-v1"}
PRODUCER = {"experiment": "group/online", "method": "DQN", "seed": 3}


def writer(directory, num_envs=1, chunk_size=100):
    return TransitionWriter(directory, num_envs=num_envs, environment=ENV, producer=PRODUCER, chunk_size=chunk_size)


def step(w, value, terminated=False, truncated=False):
    """One vector step whose observation encodes ``value`` per environment."""
    n = w.num_envs
    obs = np.array([[value + env, 0.0] for env in range(n)], dtype=np.float32)
    w.add(obs, np.arange(n), np.ones(n), obs + 0.5, np.full(n, terminated), np.full(n, truncated))


def test_dataset_address_is_the_run_artifact_directory(tmp_path):
    assert dataset_dir(tmp_path / "seed_1") == tmp_path / "seed_1" / "dataset"


def test_round_trip_keeps_order_episode_ends_and_manifest(tmp_path):
    w = writer(tmp_path / "dataset", chunk_size=3)
    for t in range(4):
        step(w, t, terminated=t == 1)
    record = w.close()
    assert record == {"path": str(tmp_path / "dataset"), "kind": "dataset", "format": TRANSITIONS_CONTRACT,
                      "transitions": 4}
    manifest = read_manifest(tmp_path / "dataset")
    assert manifest["episodes"] == 2 and manifest["environment"] == ENV and manifest["producer"] == PRODUCER
    assert manifest["observation"] == {"shape": [2], "dtype": "float32"}
    reader = TransitionReader(tmp_path / "dataset")
    assert len(reader) == 4
    assert reader.timesteps.tolist() == [0, 1, 2, 3]
    assert reader.terminals.tolist() == [False, True, False, False]
    # The episode still running when recording stopped ends in a truncation.
    assert reader.timeouts.tolist() == [False, False, False, True]
    assert reader.dones.tolist() == [0.0, 1.0, 0.0, 1.0]
    assert reader.obs[:, 0].tolist() == [0.0, 1.0, 2.0, 3.0]
    assert reader.environment == ENV


def test_vector_environments_store_each_episode_contiguously(tmp_path):
    w = writer(tmp_path / "dataset", num_envs=2)
    step(w, 0)
    step(w, 10, terminated=True)
    step(w, 20)
    w.close()
    reader = TransitionReader(tmp_path / "dataset")
    # Both episodes ending at step 2 come first, then the two cut episodes; timestep is the producer's order.
    assert reader.timesteps.tolist() == [0, 2, 1, 3, 4, 5]
    assert reader.dones.tolist() == [0.0, 1.0, 0.0, 1.0, 1.0, 1.0]


def test_prefix_keeps_what_the_producer_had_experienced(tmp_path):
    w = writer(tmp_path / "dataset")
    for t in range(6):
        step(w, t, terminated=t == 2)
    w.close()
    reader = TransitionReader(tmp_path / "dataset")
    first = reader.prefix(4)
    assert first.timesteps.tolist() == [0, 1, 2, 3]
    assert first.terminals.tolist() == [False, False, True, False]
    assert first.timeouts.tolist() == [False, False, False, True]  # the second episode is cut at step 4
    assert len(reader) == 6 and reader.timeouts.tolist()[3] is False
    assert len(reader.prefix(100)) == 6
    with pytest.raises(ValueError, match="positive integer"):
        reader.prefix(0)


def test_terminal_takes_precedence_over_truncation(tmp_path):
    w = writer(tmp_path / "dataset")
    step(w, 0, terminated=True, truncated=True)
    w.close()
    reader = TransitionReader(tmp_path / "dataset")
    assert reader.terminals.tolist() == [True] and reader.timeouts.tolist() == [False]


def test_incomplete_or_foreign_directories_are_rejected(tmp_path):
    w = writer(tmp_path / "dataset", chunk_size=1)
    step(w, 0, terminated=True)
    assert list((tmp_path / "dataset").glob("*.npz"))
    with pytest.raises(FileNotFoundError, match="manifest.json is missing"):
        TransitionReader(tmp_path / "dataset")
    w.close()
    manifest = tmp_path / "dataset" / "manifest.json"
    data = json.loads(manifest.read_text())
    manifest.write_text(json.dumps({**data, "contract": "other/v1"}))
    with pytest.raises(ValueError, match="is not theta.transitions/v1"):
        TransitionReader(tmp_path / "dataset")
    manifest.write_text(json.dumps({**data, "transitions": 5}))
    with pytest.raises(ValueError, match="the manifest records 5"):
        TransitionReader(tmp_path / "dataset")


def test_writer_refuses_bad_shapes_reuse_and_empty_datasets(tmp_path):
    w = writer(tmp_path / "dataset", num_envs=2)
    with pytest.raises(ValueError, match="leading dimension of 2"):
        w.add(np.zeros((1, 2)), [0], [1.0], np.zeros((1, 2)), [False], [False])
    with pytest.raises(ValueError, match="no transitions"):
        w.close()
    done = writer(tmp_path / "done")
    step(done, 0)
    done.close()
    with pytest.raises(FileExistsError):
        writer(tmp_path / "done")
    with pytest.raises(ValueError, match="env_id"):
        TransitionWriter(tmp_path / "other", num_envs=1, environment={}, producer={})


def test_split_keeps_whole_episodes(tmp_path):
    w = writer(tmp_path / "dataset")
    for t in range(9):
        step(w, t, terminated=t % 3 == 2)
    w.close()
    train, val = TransitionReader(tmp_path / "dataset").split(val_ratio=0.34, seed=0)
    assert len(train) == 6 and len(val) == 3
    assert val.dones.tolist()[-1] == 1.0 and val.timesteps.tolist()[1] == val.timesteps.tolist()[0] + 1


def test_rl_data_module_dataloaders(tmp_path):
    from omegaconf import OmegaConf

    from src.app.data.rl_data_module import RLDataModule

    online_cfg = OmegaConf.create({"paradigm": "online_rl", "agent": {"batch_size": 16}})
    dm_online = RLDataModule(online_cfg)
    dm_online.setup()
    assert dm_online.train_dataloader() is not None
    assert dm_online.val_dataloader() is None

    w = writer(tmp_path / "offline_ds")
    for t in range(5):
        step(w, t)
    w.close()
    offline_cfg = OmegaConf.create({"paradigm": "offline_rl", "dataset_path": str(tmp_path / "offline_ds"),
                                    "val_split": 0.0, "seed": 42, "env": {"name": "cartpole"},
                                    "agent": {"batch_size": 2}})
    dm_offline = RLDataModule(offline_cfg)
    dm_offline.setup()
    assert dm_offline.train_dataloader() is not None
    assert dm_offline.val_dataloader() is None
