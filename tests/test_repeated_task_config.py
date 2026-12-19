"""The sweep worker must compose configs owned by workspace components."""
import os
from pathlib import Path
import subprocess
import sys

import pytest
from omegaconf import OmegaConf
from src.app.workspace import workspace_layout


@pytest.mark.parametrize("explicit_searchpath", [False, True])
def test_worker_composes_component_site_config(tmp_path, explicit_searchpath):
    from component_fixtures import cluster_site
    root = Path(__file__).resolve().parents[1]
    from src.app.workspace import create_identity
    workspace = tmp_path / "workspace"
    create_identity(workspace)
    cluster_site(workspace)
    config = workspace / workspace_layout("config")
    config.mkdir(parents=True)
    (config / "config.yaml").write_text("defaults:\n  - site: cluster/cpu\n  - _self_\n")
    command = [sys.executable, "-m", "src.app.pipeline.provider_worker",
               "src/app/pipeline/repeated_task.py"]
    if explicit_searchpath:
        from src.app.workspace import WorkspacePaths
        roots = [p.as_uri() for p in WorkspacePaths(workspace).config_roots() if p.is_dir()]
        command.append("hydra.searchpath=[" + ",".join(roots) + "]")
    command.extend(["--cfg", "job"])
    environment = {**os.environ, "THETA_WORKSPACE": str(workspace),
                   "THETA_DATA_DIR": str(tmp_path / "data")}
    environment.pop("THETA_PROVIDER_SNAPSHOT", None)
    result = subprocess.run(command, cwd=root, env=environment, capture_output=True,
                            text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    cfg = OmegaConf.create(result.stdout)
    assert cfg.site.scheduler == "batch"
    assert cfg.site.resources.partition == "cpu"


def test_multirun_flag_before_overrides_launches_trials(tmp_path):
    from component_fixtures import cluster_site
    root = Path(__file__).resolve().parents[1]
    from src.app.workspace import create_identity
    workspace = tmp_path / "workspace"
    create_identity(workspace)
    cluster_site(workspace)
    config = workspace / workspace_layout("config")
    config.mkdir(parents=True)
    (config / "config.yaml").write_text(
        "defaults:\n  - site: cluster/cpu\n  - _self_\nprobe: 0\n")
    # Exercise Hydra's real parser, sweeper and launcher without starting training.
    script = (
        "import sys; from src.app.pipeline import repeated_task as worker; "
        "worker.run_objective = lambda cfg: print('TRIAL_PROBE', cfg.probe); "
        "sys.argv = ['repeated_task.py', *sys.argv[1:]]; worker.launch()"
    )
    command = [sys.executable, "-c", script, "--multirun", "probe=1,2", "hydra/sweeper=basic",
               "hydra.sweep.dir=" + (tmp_path / "sweep").as_posix()]
    environment = {**os.environ, "THETA_WORKSPACE": str(workspace),
                   "THETA_DATA_DIR": str(tmp_path / "data")}
    result = subprocess.run(command, cwd=root, env=environment, capture_output=True,
                            text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert "TRIAL_PROBE 1" in result.stdout
    assert "TRIAL_PROBE 2" in result.stdout


@pytest.mark.parametrize("status", ["failed", "pending"])
def test_failed_replicates_never_become_objective_scores(tmp_path, monkeypatch, status):
    import json
    from src.app.pipeline import repeated_task
    from src.app.objectives import evaluation
    from src.app.pipeline import trial_pruning
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    path = tmp_path / "execution.json"
    path.write_text(json.dumps({"runs": [{"status": "completed"}, {"status": status}]}))
    monkeypatch.setattr(repeated_task, "make_plan", lambda *a, **k: {})
    monkeypatch.setattr(repeated_task, "run_execution", lambda *a, **k: path)
    monkeypatch.setattr(trial_pruning, "progress_pruning", lambda *a, **k: None)
    def score(*a, **k):
        pytest.fail("An incomplete trial must never reach the scoring component")
    monkeypatch.setattr(evaluation, "score_execution", score)
    cfg = OmegaConf.create({"group": "G", "experiment_id": "E", "seed": 1,
                            "paradigm": "online_rl", "agent": {"name": "toy"}})
    with pytest.raises(RuntimeError, match="Cannot score trial: 1"):
        repeated_task.run_objective(cfg)
