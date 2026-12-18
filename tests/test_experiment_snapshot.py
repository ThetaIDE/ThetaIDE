from omegaconf import OmegaConf

from src.app.pipeline.experiment_snapshot import save_experiment_snapshot
from src.app.workspace import workspace_layout


def test_snapshots_preserve_original_recipe_across_recoveries(tmp_path, monkeypatch):
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    cfg = OmegaConf.create({"group": "group", "experiment_id": "run"})
    save_experiment_snapshot(cfg, {"experiment_yaml": b"seed: 1\n"})
    save_experiment_snapshot(cfg, {"experiment_yaml": b"seed: 2\n"})
    directory = tmp_path / workspace_layout("results", "logs/group/run")
    assert (directory / "experiment.yaml").read_bytes() == b"seed: 1\n"
    assert [p.read_bytes() for p in directory.glob("experiment_*.yaml")] == [b"seed: 2\n"]


def test_run_snapshot_handles_hydra_runtime_interpolation(tmp_path, monkeypatch):
    import yaml
    from omegaconf import OmegaConf
    from src.app.pipeline.experiment_snapshot import save_run_config

    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    cfg = OmegaConf.create({
        "group": "group", "experiment_id": "run", "seed": 42,
        "env": {"seed": "${seed}"},
        "tuning": {"n_trials": 10},
        "hydra": {"job": {"num": "???"}, "sweep": {"subdir": "${hydra.job.num}"}},
    })
    save_run_config(cfg)
    saved = yaml.safe_load((tmp_path / workspace_layout("results", "logs/group/run/config.yaml")).read_text())
    assert saved["env"]["seed"] == 42
    assert saved["tuning"] == {"n_trials": 10}
    assert "hydra" not in saved
    assert cfg.hydra.job._get_node("num")._is_missing()


def test_run_snapshot_with_actual_composed_hydra_config(tmp_path, monkeypatch):
    import yaml
    from hydra import compose, initialize_config_dir
    from hydra.core.global_hydra import GlobalHydra
    from src.app.workspace import WorkspacePaths
    from src.app.pipeline.experiment_snapshot import save_run_config

    GlobalHydra.instance().clear()
    try:
        with initialize_config_dir(version_base=None, config_dir=str(WorkspacePaths(tmp_path, application=WorkspacePaths().application).framework_config)):
            cfg = compose(config_name="config", return_hydra_config=True)
    finally:
        GlobalHydra.instance().clear()
    cfg.group = "group"
    cfg.experiment_id = "run"
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    save_run_config(cfg)
    saved = yaml.safe_load((tmp_path / workspace_layout("results", "logs/group/run/config.yaml")).read_text())
    assert "hydra" not in saved
    assert saved["group"] == "group"


def test_local_launch_reaches_methods_with_hydra_runtime_placeholder(tmp_path, monkeypatch):
    from omegaconf import OmegaConf
    from src.app.pipeline import local_runner

    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    cfg = OmegaConf.create({"group": "group", "experiment_id": "run", "no_plot": True,
                            "hydra": {"job": {"num": "???"},
                                      "sweep": {"subdir": "${hydra.job.num}"}}})
    calls = []
    monkeypatch.setattr(local_runner, "_setup_output_dirs", lambda cfg, **kwargs: None)
    monkeypatch.setattr(local_runner, "run_methods", lambda cfg, context: calls.append("methods"))
    local_runner.run_local_training(cfg, {})
    assert calls == ["methods"]
    assert (tmp_path / workspace_layout("results", "logs/group/run/config.yaml")).is_file()


def test_a_launch_job_keeps_the_launch_snapshot_and_writes_only_its_method(tmp_path, monkeypatch):
    """A job of a launch split one job per method shares the launch's folder with the other jobs."""
    import json
    from src.app.pipeline import local_runner
    from src.app.pipeline.experiment_snapshot import save_launch_snapshot, save_run_config
    from src.app.workspace import WorkspacePaths

    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("THETA_PROVIDER_SNAPSHOT", raising=False)
    paths = WorkspacePaths(tmp_path)
    launch = OmegaConf.create({"group": "group", "experiment_id": "run",
                               "methods": {"first": {"model": "dnn"}, "second": {"model": "dnn"}}})
    save_launch_snapshot(launch, b"recipe\n", "run/" + "a" * 32, paths=paths)
    folder = paths.results / "logs/group/run" / ("a" * 32)
    launch_config = (folder / "config.yaml").read_text()
    sibling = folder / "second" / "version_0"
    sibling.mkdir(parents=True)
    job = OmegaConf.create({"group": "group", "experiment_id": "run/" + "a" * 32, "theta_site_method": "first",
                            "methods": {"first": {"model": "dnn"}}})
    local_runner._setup_output_dirs(job, paths=paths)
    save_experiment_snapshot(job, {"experiment_yaml": b"other\n", "workspace": paths})
    save_run_config(job, paths=paths)
    assert (folder / "config.yaml").read_text() == launch_config
    assert (folder / "experiment.yaml").read_bytes() == b"recipe\n"
    assert not list(folder.glob("experiment_*.yaml")) and not list(folder.glob("providers*.json"))
    assert json.loads((folder / "first/providers.json").read_text()) is not None
    assert sibling.is_dir()  # the other job's method folder is left alone
