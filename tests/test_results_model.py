"""Command-line run records (frontend/model.py)."""
from frontend.model import Config, disk_run, disk_run_id


def entry(**overrides):
    """One GET /api/runs item."""
    data = {
        "group": "sweeps", "experiment_id": "cli_run", "metadata": {}, "finished": True,
        "config": {"env": "cartpole", "seed": 7, "total_timesteps": 10000,
                   "methods": {"ppo": {"agent": "ppo", "model": "dnn", "lr": 0.001, "batch_size": 128, "gamma": 0.95}}},
        "agents": [{"name": "ppo", "started": "2026-10-01T10:00:00+00:00", "finished": "2026-10-01T10:01:15+00:00",
                    "training_time_seconds": 75.0, "timesteps": 10240, "best_reward": 120.0, "latest_reward": 110.0}],
    }
    data.update(overrides)
    return data


def test_disk_run_record():
    run = disk_run(entry())
    assert run["id"] == "cli-sweeps-cli_run" and run["origin"] == "cli" and run["transient"]
    assert run["status"] == "completed" and run["metrics"] == [] and not run["simulated"]
    assert run["config"] == {"name": "cli_run", "env": "cartpole", "method_name": "ppo", "agent": "ppo", "model": "dnn",
                             "seed": 7, "total_timesteps": 10000}
    assert Config(**run["config"])  # loadable by the run store and the experiment builder
    assert run["backend"] == {"group": "sweeps", "experiment_id": "cli_run", "agents": ["ppo"], "total_timesteps": 10000}
    assert run["builder_compatible"]


def test_disk_run_unfinished_unusual_and_unsafe_names():
    run = disk_run(entry(finished=False, experiment_id="a b/c:d",
                         config={"env": "minigrid", "seed": "${oc.env:SEED}", "methods": {}}))
    assert run["status"] == "incomplete"
    assert run["id"] == "cli-sweeps-a_b_c_d"  # usable as a folder name
    assert run["config"]["seed"] == Config().seed  # unresolved interpolation falls back to the default
    assert not run["builder_compatible"]
    assert disk_run_id("g", "x") == "cli-g-x"
