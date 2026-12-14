# Workflows plan

Status: in progress (2026-11-29). Steps 0–2 and 4–7 are implemented, and step 3 except skip-unchanged, resume and pairing several upstream runs: `run_pipeline.py workflow "Workflows Dev/Online vs Offline"` (or Run in the Workflows panel) trains DQN online, trains CQL offline on that run's dataset, and writes a combined Discussion figure from the one workflow run. The reference is [Workflows](../../reference/WORKFLOWS.md). d3rlpy 2.2's `accepts` declaration and SB3 2.4 are installed locally, not published.

A workflow composes experiments from the Experiments panel and passes information between them automatically. Nodes are experiments. Connections carry artifacts (datasets, checkpoints, metrics, recorded parameters) from one experiment's runs into another experiment's configuration, optionally through middleware (selection, transforms, cluster sync). The workflow layer is agnostic to components: it never names a component, algorithm or paradigm.

The first target is the online → offline comparison: an online agent trains, its training experience becomes the dataset of an offline experiment, and both experiments' evaluation curves are compared by the amount of the same data each has seen.

## Current state

- `src/app/pipeline/workflow/`: `document.py` (the strict schema), `ports.py` (ports derived from `execution_features`), `artifacts.py` (the artifact query) and `executor.py` (preflight, bindings, lineage, plot nodes, the `workflow` command). The port enum, templates, presets, the `workflow=` host-experiment group and the `cfg.workflow` special cases are gone.
- `frontend/workflows/`: the panel lists `config/workflow/<group>/<name>.yaml`, draws derived ports, edits the workflow box and plot-node figure parameters, and queues Run. Still hidden by default.
- Connections carry settings declared by a schema (`runs: paired | random | best`, with `metric` and `mode` for `best`), each edited in its own box in the parameters column.
- Not yet: skip-unchanged, resume, middleware, scheduler (cluster) runs, and per-node status in the panel.

What already exists elsewhere and fits:

- `RunResult.artifacts`: runners report outputs (`path`, `kind`, `format`), and workers persist them in `execution.json`.
- `from_study`: a working one-off link that reuses a past study's `best_params.yaml`.
- Compatibility requirements: components declare what they accept (`requires` on `dataset_path`, `data_module`, …) and what they provide (`provides` contracts).
- Launch snapshots: a nested launch keeps the outer snapshot, and seeds are drawn once per launch.
- Discussion figures: they accept data sources from several experiments, with `transitions` as the x-axis.

Gaps found on the way:

- Resolved: no component wrote an experience dataset, the pickle format had no terminal/truncation distinction or ordering, and d3rlpy ran no environment evaluation. See [experience datasets](../../reference/EXECUTION_CONTRACT.md#experience-datasets) and [environment evaluation](../../reference/EXECUTION_CONTRACT.md#environment-evaluation).
- Resolved: `resolve_dataset_for_method` reads only the experiment's `dataset_path`, which a connection binds. The method-level `dataset_path`, the environment's `dataset_name` and the named search under `src/usr/datasets` are removed.

## Design

### Nodes are experiments

A node references an experiment selector (`Workflows Dev/Online`). Its outputs and inputs are derived, not authored:

- **Outputs**: the artifacts the experiment's runs record (`kind`, `format`/contract), plus their metrics and recorded parameters. Before a run exists, they are predicted from the selected components' manifests (for example `execution_features.checkpoint_formats`).
- **Inputs**: configuration keys whose acceptance the selected components declare through compatibility requirements (`dataset_path`, and later a checkpoint-initialization key).

The fixed port enum, templates and presets are removed. A node box shows whatever the experiment's components declare, so new components become wireable without workflow changes.

### Connections

A connection reads `from` an upstream node's outputs and writes `to` one downstream configuration key:

```yaml
nodes:
  online:  {experiment: Workflows Dev/Online}
  offline: {experiment: Workflows Dev/Offline}
  compare: {plot: Online vs Offline}
connections:
  - from: online.dataset
    to: offline.dataset_path
    runs: paired         # paired | random | best
  - from: [online.metrics, offline.metrics]
    to: compare.sources
```

Before anything runs, preflight composes every node and checks each connection's contract against the target component's declared acceptance. A mismatch fails the workflow launch, not stage 3 after stage 1 trained for an hour.

### Which runs a connection carries

An experiment produces methods × trials × seeds, so a connection carries a family of artifacts:

- `paired` (default): one downstream run per upstream run, matched by seed: the downstream node's seeds are the upstream runs' seeds, each replicate bound to its own run's artifact.
- `random`: one upstream run, drawn once per launch and recorded.
- `best`: the upstream run with the best final value of a metric (`metric`, `mode`).

Method selection (`online.DQN.dataset`) narrows a family to one method.

### Middleware

Middleware are core-owned steps on a connection, keyed by contract or location, never by component:

- selection (above);
- transforms on standard contracts, such as merging the datasets of several runs into one;
- site sync, when the upstream and downstream sites differ (later; local first).

A format conversion is allowed only when an installed component declares the converter. Core holds no conversion table.

### Execution

`run_pipeline.py workflow "Workflows Dev/Online vs Offline"` (and the GUI queue) starts one job. One snapshot and one seed plan cover every node. Nodes run as nested launches in dependency order. After a node finishes, the engine reads its runs' `execution.json` artifacts and binds the next node's keys as launch overrides. A workflow run record lists each node's runs and the artifacts that fed them (lineage). Rerunning skips a node whose experiment, inputs and snapshot digests are unchanged and whose outputs exist. A failed node stops its dependents; independent branches continue.

One click of Run is one folder. Results save below the workflow, not below each experiment: a run of `Workflows Dev/Online vs Offline` saves its nodes to `Workflows Dev/Online vs Offline/<stamp>/online` and `…/<stamp>/offline`. The workflow's `timestamp` (default true) decides stamping, and the experiments' own `timestamp_experiment` does not apply. A node of a stamped workflow run owns its folder as a saved experiment run does (`owns_run_folder` in `result_paths.py`), so its seeds save inside it and nothing stamps it again. Without a stamp, a rerun reuses `<workflow>/<node>`, as an unstamped experiment does. Results shows a node run as `Online vs Offline › <stamp> › online`; a workflow-run row that opens the whole run is panel work (step 7).

Configuration precedence, highest first:

1. the node's own overrides;
2. the workflow's `params`, applied to every experiment node;
3. the experiment;
4. its group defaults (`_base.yaml`);
5. the framework defaults.

Workflow params are plain overrides, so a key that a node's configuration lacks is rejected when the node composes. The workflow owns result identity: `group`, `experiment_id`, `experiment_name` and `timestamp_experiment` are rejected in params and node overrides. Connection bindings will join as the highest layer, and a binding that also appears in params is a preflight error. Preflight composes and validates every node before the first one runs.

### Node types

There are two node types. An **experiment node** runs an experiment, takes inputs and passes outputs. A **plot node** takes the results of any experiment nodes and builds combined Discussion figures. The plotting stage of a single launch only sees its own experiment, so cross-experiment figures belong to the plot node. The workflow sets the figure's data sources to the runs it produced, and the existing plot components draw it (convergence over `transitions`).

### Comparing by experience

Each experiment sets its own evaluation cadence. An online run evaluates after every `eval_freq_steps` transitions. An offline run with `eval_freq_steps` trains a fresh learner on the first `k` transitions the online run experienced and evaluates it at `transitions = k`. Points line up where the cadences coincide; otherwise both curves still share the x-axis.

### Feedback

Not in scope. A later bounded repeat node may unroll into the same DAG; general cycles stay rejected.

## Where components cooperate

The engine is component-agnostic. Producing and consuming artifacts cannot be: only a component knows its own training loop. Agnosticism rests on generic contracts that any component implements once:

1. **Artifact records.** Outputs are reported in `RunResult.artifacts` with a contract name. Checkpoints and datasets are.
2. **`theta.transitions/v1`** (done). The dataset lives in the producing run's `dataset/` folder, so the run implies its address. An algorithm declares `execution_features.dataset_formats`, and `save_dataset` with any other algorithm fails before fitting.
3. **Environment evaluation** (done). The experiment defines the evaluation, and a backend passes `act(obs)` to core's `EnvironmentEvaluator`, which uses the online adapters' seed rule.

## Steps

0. **Done.** Group `Workflows Dev` with `Online` (sb3/dqn on CartPole, 50k transitions, evaluated every 2k) and `Offline` (d3rlpy/cql, d3rlpy/vector). `Online` passes `component validate-experiment`. `Offline` is refused for lack of a dataset, which is the input the workflow will bind.
1. **Done. Artifact query (core).** Read run artifacts from execution records: `(method, trial, seed, kind, contract, path)` per run of an experiment launch.
2. **Done. Workflow document and preflight (core).** New schema (nodes, connections, selection, middleware), derived ports, contract checks, and removal of the enum, templates, presets, the `workflow=` host-experiment group and the `cfg.workflow` special cases.
3. **Local engine (core).** Done: nested node launches in dependency order, the result layout and stamp, params precedence, preflight, binding, the lineage record and stopping at a failed node. Still to do: pairing several upstream runs, skip-unchanged and resume.
4. **Done. Transition dataset contract (core).** `theta.transitions/v1`, `TransitionWriter`, a strict `DatasetReader` with `prefix(n)`, SDK 3.6.
5. **Done. Component support.** SB3 2.4 writes datasets, and d3rlpy 2.2 evaluates through `EnvironmentEvaluator` with per-prefix learners. Both are built from `theta-plugins-v3` and installed locally; Hub publication is a separate release.
6. **Done. Plot node.** Combined Discussion figures over the runs of any experiment nodes.
7. **Done except per-node status. Workflows panel.** Experiment-picker nodes, derived ports, the workflow parameter box (`frontend/workflows/params.py`), Run through the queue, and the workflow run as one row in Results.
8. **Later.** Site-sync middleware between differing sites, checkpoint-initialization inputs, world-model workflows.

## Decisions

- Two node types: experiment nodes and plot nodes.
- "The same data seen": an offline evaluation at `k` uses a learner trained on the first `k` online transitions; each experiment sets its own cadence.
- Connections default to `runs: paired`, matched by seed. Each connection has its own settings box in the Workflows panel, titled with its `id` or `from ⇒ to`; plot connections get one too, ready for settings.
- Workflows live in `src/usr/config/workflow/<group>/<name>.yaml` and launch with `run_pipeline.py workflow <group>/<name>` and from the GUI queue.
- One workflow run is one stamp folder holding its nodes: `<group>/<workflow>/<stamp>/<node>`. Stamps are never shared across workflow runs or compared across experiments.
- Workflow params take precedence over the experiments and their group defaults.
