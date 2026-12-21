import json
import random

import pytest

from src.app.pipeline.result_paths import SAVED_RUN_NAME, owns_run_folder, training_result_version
from src.app.pipeline.workflow.artifacts import launch_runs, run_artifacts
from src.app.pipeline.workflow.document import WorkflowGraph
from src.app.pipeline.workflow.executor import (
    Lineage,
    Plan,
    _check_input,
    binding_override,
    figure_sources,
    node_launches,
    param_overrides,
    seed_bindings_override,
    select_runs,
    workflow_stamp,
)
from src.app.pipeline.workflow.ports import MethodPorts, common
from src.app.workspace import WorkspacePaths
from src.app.workspace import workspace_layout

STAMP = "20261129-180000_abcdef12"
T = "theta.transitions/v1"


def graph(**extra):
    document = {"nodes": {
        "online": {"experiment": "G/Online"},
        "offline": {"experiment": "G/Offline", "overrides": ["eval_episodes=2"]},
        "compare": {"plot": "convergence"}},
        "connections": [{"from": "online.dataset", "to": "offline.dataset_path"},
                        {"from": ["online.metrics", "offline.metrics"], "to": "compare.sources"}]}
    document.update(extra)
    return WorkflowGraph.from_dict(document)


def test_one_workflow_run_is_one_stamp_folder_holding_its_nodes():
    launches = node_launches(graph(), "Workflows Dev/Online vs Offline", STAMP)
    assert set(launches) == {"online", "offline"}
    assert launches["online"][-2:] == ['++group="Workflows Dev"',
                                       f'++experiment_id="Online vs Offline/{STAMP}/online"']
    assert launches["offline"][-1] == f'++experiment_id="Online vs Offline/{STAMP}/offline"'


def test_a_workflow_node_owns_its_folder_like_a_saved_experiment_run():
    node = f"Online vs Offline/{STAMP}/online"
    assert owns_run_folder(node) and owns_run_folder(f"Online/{STAMP}")
    assert not owns_run_folder("Online vs Offline/online") and not owns_run_folder("Online")
    # Seeds save inside it exactly as in a saved experiment run, and nothing stamps it again.
    ordinary = training_result_version({"experiment_id": f"Online/{STAMP}", "seed": 3})
    assert ordinary and training_result_version({"experiment_id": node, "seed": 3}) == ordinary


def test_an_unstamped_workflow_reuses_its_node_folders():
    launches = node_launches(graph(timestamp=False), "Workflows Dev/W", None)
    assert launches["online"][-1] == '++experiment_id="W/online"'


def test_workflow_params_override_the_experiment_and_node_overrides_override_them():
    launches = node_launches(graph(params={"eval_episodes": 5, "env": {"num_envs": 2}}), "G/W", STAMP)
    assert launches["online"][:3] == ["G/Online", "eval_episodes=5", "env.num_envs=2"]
    # Hydra applies later overrides last: the experiment, then the workflow, then the node.
    assert launches["offline"][:4] == ["G/Offline", "eval_episodes=5", "env.num_envs=2", "eval_episodes=2"]


def test_param_values_are_hydra_literals():
    assert param_overrides({"a": "x y", "b": None, "c": [1, 2], "d": True, "e": 1e-4}, "w") == [
        'a="x y"', "b=null", "c=[1, 2]", "d=true", "e=0.0001"]


@pytest.mark.parametrize("params,overrides", [({"timestamp_experiment": False}, []), ({"group": "x"}, []),
                                              ({}, ["++experiment_id=x"]), ({}, ["group=x"])])
def test_the_workflow_owns_result_identity(params, overrides):
    g = graph(params=params)
    g.nodes["offline"].overrides = overrides
    with pytest.raises(ValueError, match="set by the workflow itself"):
        node_launches(g, "G/W", STAMP)


def test_the_stamp_is_a_saved_run_name():
    assert SAVED_RUN_NAME.fullmatch(workflow_stamp())


# ── The document ─────────────────────────────────────────────────────────────


def test_the_document_round_trips():
    g = graph(timestamp=False, params={"eval_episodes": 5}, description="d")
    again = WorkflowGraph.from_dict(g.to_dict())
    assert again.to_dict() == g.to_dict()
    assert (again.timestamp, again.params, again.description) == (False, {"eval_episodes": 5}, "d")
    assert [str(c.target) for c in again.connections] == ["offline.dataset_path", "compare.sources"]
    assert graph().levels() == [["online"], ["offline"], ["compare"]]


@pytest.mark.parametrize("change,message", [
    ({"timestamp": "yes"}, "timestamp"),
    ({"params": ["eval_episodes=5"]}, "params"),
    ({"strings": []}, "Unknown workflow keys: strings"),
    ({"nodes": {"a": {"experiment": "G/A", "experiment_ref": "G/A"}}}, "unknown keys experiment_ref"),
    ({"nodes": {"a": {"label": "no kind"}}}, "exactly one of 'experiment' or 'plot'"),
    ({"nodes": {"a.b": {"experiment": "G/A"}}}, "ids use letters"),
    ({"connections": [{"from": "ghost.dataset", "to": "offline.dataset_path"}]}, "no node 'ghost'"),
    ({"connections": [{"from": "online", "to": "offline.dataset_path"}]}, "node.port"),
    ({"connections": [{"from": "online.dataset", "to": "offline"}]}, "must be node.key"),
    ({"connections": [{"from": "online.dataset", "to": "offline.dataset_path", "runs": "all"}]}, "'all' is not one of"),
    ({"connections": [{"from": "online.dataset", "to": "offline.dataset_path", "runs": "best"}]}, "best needs a metric"),
    ({"connections": [{"from": "online.dataset", "to": "offline.dataset_path", "mode": "min"}]},
     "mode only applies with runs: best"),
    ({"connections": [{"from": "online.dataset", "to": "offline.dataset_path", "colour": 1}]}, "unknown settings colour"),
    ({"connections": [{"from": "online.metrics", "to": "compare.sources", "runs": "random"}]}, "no settings yet"),
    ({"connections": [{"id": "1st", "from": "online.dataset", "to": "offline.dataset_path"}]}, "'id' must start"),
    ({"connections": [{"id": "x", "from": "online.dataset", "to": "offline.dataset_path"},
                      {"id": "x", "from": "online.metrics", "to": "compare.sources"}]}, "id 'x' is already used"),
    ({"connections": [{"from": "compare.metrics", "to": "offline.dataset_path"}]}, "only experiment nodes have outputs"),
    ({"connections": [{"from": "online.dataset", "to": "compare.sources"}]}, "reads metrics outputs"),
    ({"connections": [{"from": "online.dataset", "to": "online.dataset_path"}]}, "its own outputs"),
    ({"connections": [{"from": "online.dataset", "to": "offline.dataset_path"},
                      {"from": "online.checkpoint", "to": "offline.dataset_path"}]}, "already connected"),
    ({"connections": [{"from": "online.dataset", "to": "offline.dataset_path"},
                      {"from": "offline.dataset", "to": "online.dataset_path"}]}, "cycle"),
])
def test_invalid_documents_are_rejected_not_repaired(change, message):
    with pytest.raises(ValueError, match=message):
        graph(**change)


# ── Ports and contract checks ────────────────────────────────────────────────


def ports(save_dataset=True, accepts=(T,)):
    online = {"metrics": (), "checkpoint": ("sb3.zip",), **({"dataset": (T,)} if save_dataset else {})}
    return {"online": {"DQN": MethodPorts(online, {})},
            "offline": {"CQL": MethodPorts({"metrics": (), "checkpoint": ("d3rlpy.d3",)},
                                           {"dataset_path": tuple(accepts)})}}


def check(g, p, param_keys=()):
    plan = Plan({})
    return _check_input(0, g.connections[0], g.nodes["offline"], g, p, set(param_keys), plan), plan


def test_a_connection_is_checked_by_contract_before_anything_runs():
    issue, plan = check(graph(), ports())
    assert issue is None and plan.formats == {0: (T,)}


@pytest.mark.parametrize("p,message", [
    (ports(save_dataset=False), "produces no 'dataset'"),
    (ports(accepts=("other/v1",)), f"writes {T}, but 'offline' reads other/v1"),
])
def test_a_contract_mismatch_fails_the_launch(p, message):
    issue, _ = check(graph(), p)
    assert message in issue


def test_a_target_key_its_components_do_not_accept_fails():
    g = graph(connections=[{"from": "online.dataset", "to": "offline.data_path"}])
    issue, _ = check(g, ports())
    assert "accept no 'data_path'; they accept dataset_path" in issue


def test_a_binding_also_set_by_params_or_overrides_fails():
    issue, _ = check(graph(), ports(), param_keys={"dataset_path"})
    assert "also set in the workflow's params" in issue
    g = graph()
    g.nodes["offline"].overrides = ["++dataset_path=x"]
    issue, _ = check(g, ports())
    assert "also set in node 'offline' overrides" in issue


def test_a_paired_connection_owns_its_targets_seeds():
    issue, _ = check(graph(), ports(), param_keys={"seed"})
    assert "runs: paired sets node 'offline's seeds" in issue and "seed is also set" in issue
    g = graph()
    g.nodes["offline"].overrides = ["++variability.training_runs=3"]
    assert "variability.training_runs" in check(g, ports())[0]
    g = graph(connections=[{"from": "online.dataset", "to": "offline.dataset_path", "runs": "random"}])
    assert check(g, ports(), param_keys={"seed"})[0] is None


def test_method_narrowing_reads_one_methods_ports():
    g = graph(connections=[{"from": "online.PPO.dataset", "to": "offline.dataset_path"}])
    issue, _ = check(g, ports())
    assert "has no method 'PPO'" in issue


def test_every_method_must_have_a_port_for_the_node_to_offer_it():
    a = {"metrics": (), "dataset": (T, "x")}
    assert common([a, {"metrics": (), "dataset": (T,)}]) == {"metrics": (), "dataset": (T,)}
    assert common([a, {"metrics": ()}]) == {"metrics": ()}


# ── Artifacts, binding and lineage ───────────────────────────────────────────


def write_run(paths, experiment_id, method, version, *, status="completed", artifacts=()):
    folder = paths.results / "checkpoints" / "G" / experiment_id / method / version
    folder.mkdir(parents=True)
    (folder / "execution.json").write_text(json.dumps({
        "run_id": f"{method}-{version}", "status": status,
        "result": {"status": status, "artifacts": [dict(a, path=str(folder / a["path"])) for a in artifacts]}}))
    return folder


DATASET = {"kind": "dataset", "format": T, "path": "dataset", "transitions": 10}


def test_the_artifact_query_reads_execution_records(tmp_path):
    paths = WorkspacePaths(tmp_path)
    write_run(paths, f"W/{STAMP}/online", "DQN", "trial_0/seed_7", artifacts=[DATASET])
    write_run(paths, f"W/{STAMP}/online", "DQN", "seed_3", status="failed", artifacts=[DATASET])
    runs = launch_runs(paths, "G", f"W/{STAMP}/online")
    assert [(r.method, r.version, r.trial, r.seed, r.status) for r in runs] == [
        ("DQN", "seed_3", None, 3, "failed"), ("DQN", "trial_0/seed_7", 0, 7, "completed")]
    (artifact,) = run_artifacts(paths, "G", f"W/{STAMP}/online")
    assert (artifact.method, artifact.trial, artifact.seed, artifact.kind, artifact.format) == ("DQN", 0, 7, "dataset", T)
    assert artifact.path.name == "dataset"
    assert launch_runs(paths, "G", "W/missing") == []


def test_a_malformed_execution_record_cannot_feed_a_node(tmp_path):
    paths = WorkspacePaths(tmp_path)
    folder = write_run(paths, "W/online", "DQN", "seed_1")
    (folder / "execution.json").write_text("{}")
    with pytest.raises(ValueError, match="Unreadable execution record"):
        launch_runs(paths, "G", "W/online")


def connection(**settings):
    return graph(connections=[{"from": "online.dataset", "to": "offline.dataset_path", **settings}]).connections[0]


def test_a_connection_is_named_by_its_id_or_its_endpoints_and_keeps_its_settings():
    named = graph(connections=[{"id": "experience", "from": "online.dataset", "to": "offline.dataset_path",
                                "runs": "best", "metric": "eval/reward", "mode": "min"}]).connections[0]
    assert (named.title, named.runs, named.metric, named.mode) == ("experience", "best", "eval/reward", "min")
    assert named.to_dict() == {"id": "experience", "from": "online.dataset", "to": "offline.dataset_path",
                               "runs": "best", "metric": "eval/reward", "mode": "min"}
    plain = connection()
    assert (plain.title, plain.runs, plain.to_dict()) == (
        "online.dataset ⇒ offline.dataset_path", "paired", {"from": "online.dataset", "to": "offline.dataset_path"})


def test_a_connection_carries_the_one_matching_artifact(tmp_path):
    paths = WorkspacePaths(tmp_path)
    write_run(paths, "W/online", "DQN", "seed_1", artifacts=[DATASET, {"kind": "checkpoint", "format": "sb3.zip",
                                                                       "path": "best.zip"}])
    ((run, artifact),) = select_runs(connection(), launch_runs(paths, "G", "W/online"), (T,), random.Random(0))
    assert (run.seed, artifact.kind) == (1, "dataset")
    override = binding_override("dataset_path", artifact.path, paths)
    assert override == f'dataset_path="{paths.results.relative_to(tmp_path).as_posix()}/checkpoints/G/W/online/DQN/seed_1/dataset"'


def test_several_upstream_runs_are_paired_picked_at_random_or_ranked(tmp_path):
    paths = WorkspacePaths(tmp_path)
    for seed in (1, 2, 3):
        write_run(paths, "W/online", "DQN", f"seed_{seed}", artifacts=[DATASET])
    runs = launch_runs(paths, "G", "W/online")
    assert [run.seed for run, _ in select_runs(connection(), runs, (T,), random.Random(0))] == [1, 2, 3]
    ((run, _),) = select_runs(connection(runs="random"), runs, (T,), random.Random(0))
    assert run.seed in (1, 2, 3)
    final = {1: 5.0, 2: 9.0, 3: 7.0}
    best = connection(runs="best", metric="eval/reward")
    assert select_runs(best, runs, (T,), random.Random(0), score=lambda r: final[r.seed])[0][0].seed == 2
    lowest = connection(runs="best", metric="eval/reward", mode="min")
    assert select_runs(lowest, runs, (T,), random.Random(0), score=lambda r: final[r.seed])[0][0].seed == 1
    with pytest.raises(RuntimeError, match="never logged"):
        select_runs(best, runs, (T,), random.Random(0), score=lambda r: None if r.seed == 3 else 1.0)


def test_pairing_needs_one_upstream_run_per_seed(tmp_path):
    paths = WorkspacePaths(tmp_path)
    for method in ("DQN", "PPO"):
        write_run(paths, "W/online", method, "seed_1", artifacts=[DATASET])
    with pytest.raises(RuntimeError, match="do not each have their own seed"):
        select_runs(connection(), launch_runs(paths, "G", "W/online"), (T,), random.Random(0))


def test_the_final_metric_is_the_last_logged_value(tmp_path):
    from src.app.pipeline.workflow.executor import final_metric
    paths = WorkspacePaths(tmp_path)
    write_run(paths, "W/online", "DQN", "seed_1", artifacts=[DATASET])
    (run,) = launch_runs(paths, "G", "W/online")
    log = paths.results / "logs" / "G" / "W/online/DQN/seed_1"
    log.mkdir(parents=True)
    (log / "metrics.csv").write_text("step,eval/reward,loss\n0,1,\n5,4,0.2\n9,,0.1\n")
    assert final_metric(paths, "G", "W/online", run, "eval/reward") == 4.0
    assert final_metric(paths, "G", "W/online", run, "missing") is None


def test_paired_seed_bindings_are_one_hydra_override_that_replicates_apply():
    from hydra.core.override_parser.overrides_parser import OverridesParser
    from omegaconf import OmegaConf
    from src.app.pipeline.seeds import bind_seed, seed_bindings, seed_bound_keys
    override = seed_bindings_override({7: {"dataset_path": "r/a b/seed_7/dataset"}, 3: {"dataset_path": "r/seed_3"}})
    (parsed,) = OverridesParser.create().parse_overrides([override])
    cfg = OmegaConf.create({"dataset_path": None, "theta_seed_bindings": parsed.value()})
    assert seed_bindings(cfg, 7) == {"dataset_path": "r/a b/seed_7/dataset"} and seed_bindings(cfg, 1) == {}
    assert seed_bound_keys(cfg) == {"dataset_path"}
    assert bind_seed(cfg, 3).dataset_path == "r/seed_3" and cfg.dataset_path is None


def test_no_recorded_artifact_is_a_clear_error(tmp_path):
    paths = WorkspacePaths(tmp_path)
    write_run(paths, "W/online", "DQN", "seed_1")
    with pytest.raises(RuntimeError, match="recorded a dataset"):
        select_runs(connection(), launch_runs(paths, "G", "W/online"), (T,), random.Random(0))


def test_lineage_records_nodes_runs_and_bindings(tmp_path):
    paths = WorkspacePaths(tmp_path)
    g = graph()
    launches = node_launches(g, "G/W", STAMP)
    lineage = Lineage(paths, "G/W", STAMP, g, launches, 5)
    assert lineage.path == paths.results / "logs" / "G" / f"W/{STAMP}" / "workflow.json"
    write_run(paths, f"W/{STAMP}/online", "DQN", "seed_1", artifacts=[DATASET])
    runs = launch_runs(paths, "G", f"W/{STAMP}/online")
    lineage.node("online", status="completed", runs=[r.record(paths) for r in runs])
    lineage.bind(g.connections[0], runs[0], runs[0].artifacts[0], seed=1)
    lineage.finish("completed")
    record = json.loads(lineage.path.read_text())
    assert record["status"] == "completed" and record["selection_seed"] == 5
    assert record["nodes"]["online"]["result"] == f"G/W/{STAMP}/online"
    assert record["nodes"]["online"]["runs"][0]["artifacts"][0]["path"].endswith("DQN/seed_1/dataset")
    assert record["nodes"]["compare"] == {"kind": "plot", "plot": "convergence", "status": "pending", "figure": None}
    (binding,) = record["bindings"]
    assert binding["from"]["run_id"] == "DQN-seed_1"
    assert binding["to"] == {"node": "offline", "key": "dataset_path", "seed": 1}
    assert binding["connection"] == "online.dataset ⇒ offline.dataset_path" and binding["runs"] == "paired"


def test_a_plot_node_plots_each_method_of_this_runs_nodes(tmp_path):
    paths = WorkspacePaths(tmp_path)
    write_run(paths, f"W/{STAMP}/online", "DQN", "seed_1")
    write_run(paths, f"W/{STAMP}/offline", "CQL", "seed_2")
    write_run(paths, f"W/{STAMP}/offline", "BC", "seed_2", status="failed")
    g = graph()
    runs = {nid: launch_runs(paths, "G", f"W/{STAMP}/{nid}") for nid in ("online", "offline")}
    results = {nid: f"G/W/{STAMP}/{nid}" for nid in runs}
    assert figure_sources(g, g.nodes["compare"], "sources", runs, results) == [
        {"target": f"G/W/{STAMP}/online", "method": "DQN"}, {"target": f"G/W/{STAMP}/offline", "method": "CQL"}]


# ── A whole workflow run, with node launches stubbed ─────────────────────────


def test_run_workflow_binds_records_lineage_and_writes_the_figure(tmp_path, monkeypatch):
    from src.app.pipeline.workflow import executor
    paths = WorkspacePaths(tmp_path)
    workflow = paths.profiles / "workflow" / "G" / "W.yaml"
    graph(nodes={"online": {"experiment": "G/Online"}, "offline": {"experiment": "G/Offline"},
                 "compare": {"plot": "convergence", "label": "Curves", "params": {"x_quantity": "transitions"}}}
          ).save_yaml(workflow)
    monkeypatch.setattr(executor, "preflight", lambda g, launches, paths: (
        Plan(launches, formats={0: (T,)}, figures={"compare": executor._plot_capability(g.nodes["compare"], g, paths)}), []))
    launched = {}

    def run_node(node_id, args, context):
        launched[node_id] = args
        experiment_id = json.loads(next(a for a in args if a.startswith("++experiment_id=")).split("=", 1)[1])
        method = "DQN" if node_id == "online" else "CQL"
        write_run(paths, experiment_id, method, "seed_1", artifacts=[DATASET] if node_id == "online" else [])
        log = paths.results / "logs" / "G" / experiment_id / method / "seed_1"
        log.mkdir(parents=True)
        (log / "metrics.csv").write_text("step,transitions,eval/reward\n0,0,1\n5,5,2\n")
    monkeypatch.setattr(executor, "_run_experiment_node", run_node)

    lineage_path = executor.run_workflow("G/W", {"is_interactive": True}, paths=paths, stamp=STAMP)
    record = json.loads(lineage_path.read_text())
    assert record["status"] == "completed" and [n["status"] for n in record["nodes"].values()] == ["completed"] * 3
    # Paired by default: the offline launch trains the upstream run's seed, bound to that run's dataset.
    dataset = f"{paths.results.relative_to(tmp_path).as_posix()}/checkpoints/G/W/{STAMP}/online/DQN/seed_1/dataset"
    assert launched["offline"][-3:] == ["++variability.training_seeds=[1]", "++variability.training_runs=1",
                                        f'++theta_seed_bindings={{1:{{dataset_path:"{dataset}"}}}}']
    assert "dataset_path" not in " ".join(launched["online"])
    assert record["bindings"][0]["from"]["path"] == dataset
    figure = paths.discussion / "G" / "W" / STAMP / "Curves.yaml"
    assert record["nodes"]["compare"]["figure"].endswith(f"G/W/{STAMP}/Curves.yaml")
    spec = json.loads((paths.results / "plots" / "G" / "W" / STAMP / "Curves.vl.json").read_text())
    assert "vega-lite" in spec["$schema"] and spec["data"]["values"]
    import yaml
    assert yaml.safe_load(figure.read_text())["params"]["sources"] == [
        {"target": f"G/W/{STAMP}/online", "method": "DQN"}, {"target": f"G/W/{STAMP}/offline", "method": "CQL"}]


def test_a_failed_node_stops_the_workflow_and_is_recorded(tmp_path, monkeypatch):
    from src.app.pipeline.workflow import executor
    paths = WorkspacePaths(tmp_path)
    graph().save_yaml(paths.profiles / "workflow" / "G" / "W.yaml")
    monkeypatch.setattr(executor, "preflight", lambda g, launches, paths: (Plan(launches, formats={0: (T,)}), []))

    def fail(node_id, args, context):
        raise RuntimeError(f"Node '{node_id}' exited with code 1; its dependents did not run")
    monkeypatch.setattr(executor, "_run_experiment_node", fail)
    with pytest.raises(RuntimeError, match="exited with code 1"):
        executor.run_workflow("G/W", {}, paths=paths, stamp=STAMP)
    record = json.loads((paths.results / "logs" / "G" / "W" / STAMP / "workflow.json").read_text())
    assert record["status"] == "failed"
    assert {k: n["status"] for k, n in record["nodes"].items()} == {
        "online": "failed", "offline": "pending", "compare": "pending"}


def test_preflight_problems_stop_the_run_before_any_node(tmp_path, monkeypatch):
    from src.app.pipeline.workflow import executor
    paths = WorkspacePaths(tmp_path)
    graph().save_yaml(paths.profiles / "workflow" / "G" / "W.yaml")
    monkeypatch.setattr(executor, "preflight", lambda *a, **k: (None, ["Node 'offline': no"]))
    monkeypatch.setattr(executor, "_run_experiment_node", lambda *a: pytest.fail("ran a node"))
    with pytest.raises(ValueError, match="cannot run:\n  Node 'offline': no"):
        executor.run_workflow("G/W", {}, paths=paths)
    assert not (paths.results / "logs").exists()


def test_the_stamp_is_given_new_or_absent():
    from src.app.pipeline.workflow.executor import run_stamp
    assert run_stamp(graph(), STAMP) == STAMP
    assert SAVED_RUN_NAME.fullmatch(run_stamp(graph(), None))
    assert run_stamp(graph(timestamp=False), None) is None
    with pytest.raises(ValueError, match="takes no --stamp"):
        run_stamp(graph(timestamp=False), STAMP)
    with pytest.raises(ValueError, match="Invalid stamp"):
        run_stamp(graph(), "x")


def test_the_workflow_command(monkeypatch, capsys):
    from src.app.pipeline.workflow import executor
    calls = []
    monkeypatch.setattr(executor, "run_workflow", lambda *args, **kwargs: calls.append((args, kwargs)))
    assert executor.main(["G/W"]) == 0
    assert executor.main(["G/W", "--stamp", STAMP]) == 0
    assert [c[1]["stamp"] for c in calls] == [None, STAMP]
    assert executor.main([]) == 2 and executor.main(["G/W", "--other", "x"]) == 2

    def refuse(*_args, **_kwargs):
        raise ValueError("Workflow 'G/W' cannot run")
    monkeypatch.setattr(executor, "run_workflow", refuse)
    assert executor.main(["G/W"]) == 1
    assert "cannot run" in capsys.readouterr().out


def test_a_missing_workflow_lists_the_saved_ones(tmp_path):
    from src.app.pipeline.workflow.executor import load_workflow
    paths = WorkspacePaths(tmp_path)
    graph().save_yaml(paths.profiles / "workflow" / "G" / "W.yaml")
    with pytest.raises(FileNotFoundError, match=r"Available: \['G/W'\]"):
        load_workflow("G/Nope", paths)
    assert load_workflow("G/W", paths).to_dict() == graph().to_dict()


def test_the_queue_launch_check_describes_one_job_for_the_workflow_run(tmp_path, monkeypatch):
    from src.app.pipeline.workflow import executor
    from src.app.services import config_service
    from src.app.services.config_service import LaunchError, prepare_launch
    paths = WorkspacePaths(tmp_path)
    graph().save_yaml(paths.profiles / "workflow" / "G" / "W.yaml")
    monkeypatch.setattr(executor, "preflight", lambda g, launches, paths: (Plan(launches), []))
    plan = prepare_launch("workflow", ["G/W", "--stamp", STAMP], workspace=paths)
    assert (plan["experiment"], plan["group"], plan["experiment_id"], plan["agents"], plan["overrides"]) == (
        "G/W", "G", f"W/{STAMP}", ["online", "offline"], ["G/W", "--stamp", STAMP])
    with pytest.raises(LaunchError, match="already uses G/W"):
        prepare_launch("workflow", ["G/W", "--stamp", STAMP], workspace=paths,
                       active_jobs=[{"job_id": "j", "status": "running", "group": "G", "experiment_id": f"W/{STAMP}"}])
    monkeypatch.setattr(executor, "preflight", lambda *a, **k: (None, ["Node 'offline': no"]))
    with pytest.raises(LaunchError, match="Node 'offline': no"):
        prepare_launch("workflow", ["G/W"], workspace=paths)
    with pytest.raises(LaunchError, match="takes <group>/<name>"):
        config_service.prepare_workflow_launch([], workspace=paths)
