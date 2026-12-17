# Data loader ownership and selection

An environment describes the task and data source. Experiments bind a training data module to methods in the **Data Loaders** box. A package may supply a model and a loader as separate capabilities; ownership of a loader does not make it responsible for constructing the model.

`data_module` provides training batches, splits and sampling through the Lightning data-module interface.

## Configuration

```yaml
data_module:
  name: replay_buffer
  params:
    num_workers: 4

methods:
  baseline:
    agent: d3rlpy/cql
  tabular:
    agent: my_package/apprenticeship
    data_module: my_package/csv_trajectories
```

Selections name a registered provider or an installed `data/` profile. Each method inherits the experiment selection unless it overrides it. Parameters merge for the same selector; a different selector replaces the previous selection and its parameters, including when selecting another profile of the same implementation. Training modules retain the paradigm fallback. Environments do not select loaders. CLI provider selections replace inherited provider settings; apply parameter edits after the provider selection.

Dataset identity, split membership and run seeds remain shared experiment settings. Each run creates its own data module instance.

## Declarations and compatibility

A data module is a `datamodule` capability. Algorithms and models state which data modules they accept with [compatibility requirements](COMPATIBILITY_REQUIREMENTS.md): a `kind: datamodule` rule with `capability` or `contract`, or a `config: data_module` rule (for example `present: false` for an algorithm that trains only from the live environment). Data modules state the contracts they satisfy in `provides`. The Data Loaders box appears when any method sets a data module and lists only candidates without block findings.

Components a model consumes, such as BlendRL's symbolic state builder, are [component-reference parameters](COMPATIBILITY_REQUIREMENTS.md#component-references) of that model (`model.symbolic_state`), not experiment slots. The model loads its selection with `load_selected`.

## Transition datasets

Offline RL methods read `theta.transitions/v1` datasets through `dataset_path`. An online
run writes one in its own `dataset/` folder with `save_dataset: true` (see
[experience datasets](EXECUTION_CONTRACT.md#experience-datasets)); the producing run implies
the address, so there is no separate save location. The experiment's `dataset_path` is the one
place a dataset is configured: a workspace-relative or absolute path, or a `package://` resource. Environments
name no dataset. A [workflow](WORKFLOWS.md) connection binds it to an upstream run's dataset.

A dataset is a folder of `.npz` chunks and a `manifest.json` written last. Each transition has
`obs`, `action`, `reward`, `next_obs` (before any automatic reset), `terminated`, `truncated` and
`timestep`, the producer's transition index. Episodes are stored contiguously; an episode still
running when recording stopped ends in a truncation. The manifest records the contract, the
environment (`env_id`), observation and action shape and dtype, the producing run, chunk names and
the transition and episode counts.

`src.app.api.data.TransitionReader(path)` reads one or more datasets recorded in the same environment
and rejects a missing or foreign manifest and a chunk count that disagrees with it. It exposes
`obs`, `actions`, `rewards`, `next_obs`, `dones` (every episode end), `terminals`, `timeouts`,
`timesteps` and `environment`. `prefix(n)` keeps the transitions with `timestep < n`, what the producer
had experienced after `n` transitions, and truncates the episodes it cuts.

## Numerical trajectory providers

A numerical apprenticeship runner consumes a trajectory contract from a training
provider through `load(path, patients, seed)` and `prepare(data, seed)`, rather
than requesting Lightning batches. The loader owns source schema validation,
visit grouping, ordering, action/feature selection, splits, lagging and fitted
preprocessing. The runner receives the resulting arrays and fitted state and
passes them to the numerical models; it contains no dataset-specific parsing.

A clinical or educational loader should keep outcome and intervention flags out of policy features, preserve the source
row indices and timestamps, and split by person when the data identifies repeat visits.
