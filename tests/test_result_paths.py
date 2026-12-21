"""Nested experiment recipes keep their hierarchy across launches and result readers."""

import json

import pytest
from omegaconf import OmegaConf

from src.app.pipeline.compose import compose_experiment, method_plans
from src.app.pipeline.result_paths import check_result_path
from src.app.workspace import workspace_layout


@pytest.fixture(autouse=True)
def isolate_provider_snapshot(monkeypatch):
    # Saving a launch config exports this path for workers. Do not leave a
    # temporary test workspace's snapshot in the environment of later tests.
    monkeypatch.setenv("THETA_PROVIDER_SNAPSHOT", "")


@pytest.mark.parametrize("override,expected", [
    (None, "path/dir/run"),
    ("renamed", "path/dir/renamed"),
    ("path/dir/renamed", "path/dir/renamed"),
])
def test_nested_recipe_identity_reaches_every_provider(fixture_workspace, monkeypatch, override, expected):
    from hydra.core.override_parser.overrides_parser import OverridesParser

    monkeypatch.chdir(fixture_workspace)
    root = fixture_workspace / workspace_layout("profiles")
    recipe = fixture_workspace / workspace_layout("experiments", "thetaide/path/dir/run.yaml")
    recipe.parent.mkdir(parents=True)
    recipe.write_text("# @package _global_\ndefaults:\n  - _self_\n")
    overrides = [f"++experiment_id={override}"] if override else []
    composed = compose_experiment("thetaide/path/dir/run", overrides)
    assert (composed.cfg.group, composed.cfg.experiment_id) == ("thetaide", expected)
    parser = OverridesParser.create()
    for plan in method_plans(composed).values():
        identity = {item.key_or_group: item.value() for item in parser.parse_overrides(plan["train_overrides"])
                    if item.key_or_group in ("group", "experiment_id")}
        assert identity == {"group": "thetaide", "experiment_id": expected}
    # Resolved overrides must remain stable when preflight composes them again.
    again = compose_experiment(composed.experiment, composed.launch_args)
    assert (again.cfg.group, again.cfg.experiment_id) == ("thetaide", expected)


def test_nested_results_can_be_discovered_read_and_plotted(tmp_path, monkeypatch):
    from frontend.figures.model import available_experiments
    from src.app.core.plotting.base import BasePlotter
    from src.app import telemetry
    from src.app.pipeline.experiment_snapshot import save_experiment_snapshot, save_run_config
    from src.app.pipeline.local_runner import _setup_output_dirs
    from src.app.services import catalog, executions

    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    logs = tmp_path / workspace_layout("results", "logs")
    cfg = OmegaConf.create({"group": "group", "experiment_id": "path/dir/run", "seed": 73,
                            "plotting": {"enabled": True}, "plots": ["losses"]})
    _setup_output_dirs(cfg)
    save_experiment_snapshot(cfg, {"experiment_yaml": b"seed: 73\n"})
    save_run_config(cfg)
    with telemetry.init(cfg.group, cfg.experiment_id, "ppo", system_interval=0) as run:
        run.log({"eval/reward": 42}, step=1, transitions=1)
    (entry,) = catalog.list_runs()
    assert (entry["group"], entry["experiment_id"]) == ("group", "path/dir/run")
    assert entry["agents"][0]["best_reward"] == 42
    assert catalog.run_metrics("group", "path/dir/run", "ppo")["total_rows"] == 1
    assert catalog.run_manifest("group", "path/dir/run")["agents"] == {"ppo": ["version_0"]}
    assert available_experiments(logs) == [("group", "path/dir/run")]
    from src.app.workspace import WorkspacePaths
    plotter = BasePlotter("test", paths=WorkspacePaths(tmp_path))
    assert plotter.get_experiment_config("group/path/dir/run")["seed"] == 73
    assert "ppo" in plotter.load_metrics("group", "group/path/dir/run")
    assert plotter.get_effective_config("group/path/dir/run")[2] == tmp_path / workspace_layout("results", "plots/group/path/dir/run")
    manifest = tmp_path / workspace_layout("results", "executions/group/path/dir/run/execution/manifest.json")
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"runs": [{"status": "completed", "experiment_id": cfg.experiment_id,
                                             "agent": "ppo", "version": "version_0", "training_seed": 73}]}))
    assert executions.list_executions(completed_only=True) == [str(manifest)]
    details = catalog.run_manifest("group", "path/dir/run")["version_details"]
    assert details["ppo"]["version_0"] == {"seed": 73, "status": "completed"}


@pytest.mark.parametrize("path", ["../run", "dir/../run", "/run", "dir//run", "dir/./run", "dir\\run", "C:/run"])
def test_nested_result_paths_reject_traversal(path):
    with pytest.raises(ValueError):
        check_result_path(path)




def test_manifest_lists_every_method_past_the_artifact_cap(tmp_path, monkeypatch):
    from src.app.services import catalog

    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(catalog, "MANIFEST_LIMIT", 5)
    run = tmp_path / workspace_layout("results", "logs/group/sweep")
    for method in ("Alpha", "Beta", "Gamma"):
        for seed in range(3):
            version = run / method / f"version_sweep_abc_trial_0_def_sample_123_seed_{seed}"
            version.mkdir(parents=True)
            (version / "metrics.csv").write_text("step,eval/reward\n1,1\n")
            (version / "events.jsonl").write_text("{}\n")
    manifest = catalog.run_manifest("group", "sweep")
    assert manifest["truncated"] and len(manifest["artifacts"]) == 5
    # Methods past the cap, alphabetically last, still list all their seeds.
    assert {method: len(versions) for method, versions in manifest["agents"].items()} == {
        "Alpha": 3, "Beta": 3, "Gamma": 3}
