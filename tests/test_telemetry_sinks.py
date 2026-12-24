"""Telemetry sinks: packages send a run's records anywhere, in every runner; the core names no sink."""
import json

import pytest

from src.app import telemetry
from src.app.services import catalog
from src.app.workspace import WorkspacePaths
from workspace_helpers import discard

RECORDER = '''import json

def create_sink(settings, context):
    return Recorder(settings, context)

class Recorder:
    def __init__(self, settings, context):
        self.file = context.version_dir / f"{context.instance}.jsonl"
        self.header = {"settings": settings, "instance": context.instance, "group": context.group,
                       "experiment_id": context.experiment_id, "method": context.method, "seed": context.seed,
                       "trial": context.trial, "results_dir": str(context.results_dir)}
        self.types = []

    def start(self, rec):
        self.types.append(rec["type"])

    def write(self, rec):
        self.types.append(rec["type"])

    def finish(self, rec):
        self.types.append(rec["type"])
        self.file.write_text(json.dumps({**self.header, "types": self.types}))
'''


def sink_package(paths, name="recorder", source=RECORDER, results=None):
    root = paths.components / name
    root.mkdir(parents=True)
    (root / "sink.py").write_text(source)
    capability = {"id": name, "kind": "telemetry_sink", "entry_point": "sink.py:create_sink", "label": "Record"}
    if results:
        capability["results"] = results
    (root / ".theta_component.json").write_text(json.dumps({
        "id": name, "name": name, "kind": "package", "version": "1.0.0", "storage_version": 3,
        "api_version": 1, "capabilities": [capability],
        "payload": {"implementations": ["sink.py"], "resources": [], "configs": {}}}))


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    paths = WorkspacePaths(tmp_path)
    sink_package(paths)
    return paths


def recorded(version_dir, instance):
    return json.loads((version_dir / f"{instance}.jsonl").read_text())


def config(sinks, **extra):
    return {"group": "g", "experiment_id": "e", "seed": 7, "telemetry": {"sinks": sinks}, **extra}


def test_an_instance_gets_its_settings_the_run_and_every_record(paths):
    version_dir = paths.results / "logs/g/e/ppo/version_0"
    run = telemetry.init("g", "e", "ppo", version_dir=version_dir, system_interval=0,
                         config=config({"recorder": {"project": "p", "tags": ["a"]}}))
    run.log({"eval/reward": 1.0}, step=1)
    run.finish()
    seen = recorded(version_dir, "recorder")
    assert seen["settings"] == {"project": "p", "tags": ["a"]}  # passed through as given
    assert (seen["instance"], seen["group"], seen["experiment_id"], seen["method"], seen["seed"]) == (
        "recorder", "g", "e", "ppo", 7)
    assert seen["trial"] is None and seen["results_dir"] == str(paths.results)
    assert seen["types"] == ["start", "metrics", "finish"]
    assert (version_dir / "metrics.csv").is_file() and (version_dir / "events.jsonl").is_file()  # host records stay


def test_instances_name_their_sink_and_a_disabled_one_is_skipped(paths):
    version_dir = paths.results / "logs/g/e/ppo/version_0"
    sinks = {"first": {"component": "recorder", "enabled": True}, "second": {"component": "recorder"},
             "off": {"component": "recorder", "enabled": False}}
    telemetry.init("g", "e", "ppo", version_dir=version_dir, system_interval=0, config=config(sinks)).finish()
    assert recorded(version_dir, "first")["settings"] == {} and recorded(version_dir, "second")["settings"] == {}
    assert not (version_dir / "off.jsonl").exists()


def test_a_sweep_trial_is_named_in_the_context(paths):
    version_dir = paths.results / "logs/g/e/ppo/version_0"
    tuning = {"study_name": "study", "trial_number": 3}
    telemetry.init("g", "e", "ppo", version_dir=version_dir, system_interval=0,
                   config=config({"recorder": {}}, theta_tuning=tuning)).finish()
    assert recorded(version_dir, "recorder")["trial"] == {"study": "study", "number": 3}


def test_a_sink_no_package_provides_is_an_error(paths):
    with pytest.raises(ValueError, match="no installed package provides the sink 'missing'"):
        telemetry.init("g", "e", "ppo", version_dir=paths.results / "v", system_interval=0,
                       config=config({"missing": {}}))


def test_a_sink_that_fails_never_stops_training(paths, capsys):
    sink_package(paths, "broken", "def create_sink(settings, context):\n    raise RuntimeError('no key')\n")
    sink_package(paths, "flaky", "class S:\n    def start(self, rec): raise RuntimeError('offline')\n"
                                 "    def write(self, rec): pass\n    def finish(self, rec): pass\n"
                                 "def create_sink(settings, context):\n    return S()\n")
    version_dir = paths.results / "logs/g/e/ppo/version_0"
    run = telemetry.init("g", "e", "ppo", version_dir=version_dir, system_interval=0,
                         config=config({"broken": {}, "flaky": {}, "recorder": {}}))
    run.log({"eval/reward": 1.0}, step=1)
    run.finish()
    assert recorded(version_dir, "recorder")["types"] == ["start", "metrics", "finish"]
    err = capsys.readouterr().err
    assert "sink 'broken' did not start" in err and "stopped after an error" in err


def test_lightning_runs_reach_the_same_sinks(paths):
    pytest.importorskip("lightning")
    from omegaconf import OmegaConf

    from src.app.core.lightning_builder import setup_loggers

    cfg = OmegaConf.create({**config({"recorder": {"project": "p"}}), "agent": {"name": "ppo"}})
    bridge = setup_loggers(cfg, str(paths.results))[-1]
    bridge.log_metrics({"eval/reward": 1.0}, step=1)
    bridge.run.finish()
    version_dir = paths.results / "logs/g/e/ppo/version_0"
    assert recorded(version_dir, "recorder")["settings"] == {"project": "p"}
    assert recorded(version_dir, "recorder")["method"] == "ppo"


def test_the_host_sinks_are_the_only_named_ones(tmp_path):
    with pytest.raises(ValueError, match="Unknown telemetry sink 'my_package.sinks:Sink'"):
        telemetry.init("g", "e", "ppo", version_dir=tmp_path / "v", sinks=["my_package.sinks:Sink"])


def results_run(paths):
    results = paths.results
    (results / "logs/g/e/agent/version_0").mkdir(parents=True)
    (results / "logs/g/e/agent/version_0/metrics.csv").write_text("step,loss\n0,1\n")
    (results / "traces/g/e/agent/version_0").mkdir(parents=True)
    (results / "traces/g/e/agent/version_0/run.trace").write_text("t")
    (results / "traces/g/e/agent/version_0/notes.txt").write_text("n")


def test_a_declared_results_category_joins_the_run_and_names_its_files(paths):
    sink_package(paths, "tracer", results={"category": "traces", "patterns": ["*.trace"]})
    results_run(paths)
    assert catalog.result_categories(workspace=paths)["traces"] == ("*.trace",)
    assert "traces" in catalog.result_roots(workspace=paths)
    kinds = {a["path"]: a["kind"] for a in catalog.run_manifest("g", "e", workspace=paths)["artifacts"]}
    assert kinds["traces/g/e/agent/version_0/run.trace"] == "traces"
    assert kinds["traces/g/e/agent/version_0/notes.txt"] == "report"
    catalog.delete_run("g", "e", discard, workspace=paths)
    assert not (paths.results / "traces/g/e").exists()


def test_an_undeclared_folder_is_not_part_of_a_run(paths):
    results_run(paths)
    assert "traces" not in catalog.result_categories(workspace=paths)
    artifacts = catalog.run_manifest("g", "e", workspace=paths)["artifacts"]
    assert all(a["root"] != "traces" for a in artifacts)
