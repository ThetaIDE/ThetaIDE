# Workflows

A workflow runs experiments from the Experiments panel as nodes and passes artifacts between them. It never names a component: what a node can produce and accept comes from its components' declarations. The design and remaining steps are in the [workflows plan](../plans/development/WORKFLOWS_PLAN.md).

```bash
python run_pipeline.py workflow "Examples/Online vs Offline"
```

## The document

A workflow is `config/workflow/<group>/<name>.yaml`; its path is its identity.

```yaml
description: DQN trains online; CQL learns offline from its experience.
timestamp: true                 # one stamp folder per run (default)
params:                         # applied to every experiment node
  eval_episodes: 10
  eval_freq_steps: 5000
nodes:
  online:  {experiment: Examples/Online}
  offline: {experiment: Examples/Offline, overrides: ["methods.CQL.agent.n_steps=5000"]}
  compare:
    label: Online vs Offline    # the figure's name
    plot: convergence
    params: {metric: eval/reward, x_quantity: transitions}
connections:
  - {id: experience, from: online.dataset, to: offline.dataset_path, runs: paired}
  - {from: [online.metrics, offline.metrics], to: compare.sources}
```

- An **experiment node** has `experiment` and optional `overrides` (Hydra `key=value`).
- A **plot node** has `plot` (a plot component that builds [Discussion figures](FIGURE_CONTRACT.md)) and its `params`, checked against the component's schema.
- Both take an optional `label` and the diagram position `pos: [x, y]` in the original horizontal coordinates. The editor displays the first axis down the canvas and the second across it. Inputs are at the top of each node and outputs are at the bottom.
- A connection's `from` is `node.port`, or `node.method.port` to narrow it to one method. Its `to` is `node.<configuration key>` for an experiment node, or the plot component's data-source parameter (`sources`) for a plot node, which takes a list of `metrics` ports.
- A connection defines what transfers between its nodes. It takes an optional `id`, its name (letters, digits, `_` or `-`, unique in the workflow); without one it is named `from ⇒ to`. Its other keys are settings, declared once as a schema (`document.connection_schema`) that parsing and the Workflows panel's box for the connection both use:

| Setting | Values | Meaning |
|---|---|---|
| `runs` | `paired` (default), `random`, `best` | Which upstream runs an experiment input carries. |
| `metric` | a metric name | With `runs: best`, the metric whose final logged value ranks the upstream runs. Required then, refused otherwise. |
| `mode` | `max` (default), `min` | With `runs: best`, which end of the ranking wins. |

  A connection into a plot node has no settings yet.

Parsing rejects unknown keys and settings, invalid setting values, missing nodes, malformed endpoints, a key connected twice, self-reads and cycles. It does not drop or repair anything.

## Ports

Ports are derived when the workflow is checked, from each enabled method's algorithm [`execution_features`](EXECUTION_CONTRACT.md#provider-execution-features-and-resource-hints):

| Port | Present when | Formats |
|---|---|---|
| `metrics` output | always | — |
| `checkpoint` output | `checkpoint_formats` is declared | `checkpoint_formats` |
| `dataset` output | the experiment sets `save_dataset` and `dataset_formats` is declared | `dataset_formats` |
| input `<key>` | `accepts` declares the key | `accepts[<key>]` |

A node offers a port only when every method has it, with the formats they share.

## Configuration precedence

Highest first:

1. connection bindings;
2. the node's `overrides`;
3. the workflow's `params`;
4. the experiment;
5. its group defaults (the `_base.yaml` of its folder and of the folders above it; see [the config language](CONFIG_LANGUAGE.md#where-an-experiments-settings-come-from));
6. the framework defaults.

Params and overrides are plain overrides, so a key a node's configuration lacks is rejected when it composes. The workflow owns result identity: `group`, `experiment_id`, `experiment_name` and `timestamp_experiment` are rejected in params and overrides. A key that a connection binds and that params or overrides also set is a preflight error. A `paired` connection also owns its target's seeds, so `seed`, `variability.training_seeds` and `variability.training_runs` in its params or overrides are errors too; it replaces any the experiment sets.

## Preflight

Before the first node runs, every experiment node is composed and validated. A connection is checked by contract, because its upstream outputs do not exist yet: the upstream's predicted output formats must meet the formats the target accepts at that key. A bound key's value is not checked for existence (`validate_composed(..., bound=...)`). A plot node's component must provide the figure contract and its params must satisfy the component's schema.

## Running

Nodes run in dependency order as nested `run_pipeline.py` launches. After a node finishes, the engine reads its runs' execution records (`checkpoints/<group>/<result>/<method>/<version>/execution.json`, through `src.app.pipeline.workflow.artifacts.launch_runs`). It binds each dependent's connected key to the selected run's artifact, given as a workspace-relative path, as the last override. A failed node, or a node with no completed run, stops the workflow.

One workflow run is one folder per results root, `<group>/<name>/<stamp>/`, holding a folder per node (`<node>/<method>/<version>`) and the run's combined results at its top: `logs/…/workflow.json` and `plots/…/<plot label>.vl.json`. With `timestamp: false` a rerun reuses `<name>/<node>`.

`run_pipeline.py workflow <group>/<name> --stamp <stamp>` runs under a given stamp. The GUI queue uses it: the Workflows panel's Run saves the document to `config/workflow/<group>/<name>.yaml` and queues one job, whose launch check (`config_service.prepare_workflow_launch`) preflights every node and claims the run's folder. Node launches inside the job share its resource ticket.

Each connection into an experiment node binds by its `runs` setting:

- `paired`: the downstream node trains once per completed upstream run, as one launch with a repeated-seed panel whose seeds are the upstream runs' seeds (`variability.training_seeds`). Each replicate gets its own run's artifact through `theta_seed_bindings` (`{seed: {key: value}}`, applied by the replicate and treated as bound by validation), so `offline/CQL/seed_N` trains on `online/DQN/seed_N`'s dataset. Upstream runs must each have their own seed; narrow the source to one method when several methods share seeds. Several paired inputs of one node must come from runs with the same seeds.
- `random`: one upstream run, drawn with the recorded selection seed, bound for every downstream run.
- `best`: the upstream run whose final `metric` is best by `mode`, bound for every downstream run. A run that never logged the metric is an error.

Each binding is recorded in the lineage with the connection's name, and its seed when paired.

In Results, a workflow run's stamp folder is one row: selecting it selects every node's runs together, its Files list adds the run's own top-level files (`workflow.json` and the plot nodes' figures, drawn in the preview), and Add figure targets the whole run. In Discussion the stamp folder is a run, so its plot nodes' figures appear under it.

## Lineage

`logs/<group>/<name>/<stamp>/workflow.json` is rewritten after each change. It holds:

- the workflow, stamp, status, start and finish times, and the run-selection seed;
- the document as it ran;
- each node's experiment, result ID, launch arguments, status and runs, with run IDs and artifacts;
- each binding: the upstream node, run, artifact kind, format and path, and the target node and key.

## Plot nodes

A plot node writes an ordinary Discussion figure, `data/discussion/<group>/<name>/<stamp>/<label>.yaml`. Its `sources` hold one entry per method of each connected node from this run, such as `{target: "Workflows Dev/Online vs Offline/<stamp>/online", method: DQN}`. The engine builds the figure's spec once, so a figure that cannot draw fails the node, and saves it as `data/results/plots/<group>/<name>/<stamp>/<label>.vl.json`, the workflow run's combined result beside its node folders: the Vega-Lite spec with its data. The pipeline draws nothing; the desktop draws the spec when it is opened, in the Results preview or as the Discussion figure.
