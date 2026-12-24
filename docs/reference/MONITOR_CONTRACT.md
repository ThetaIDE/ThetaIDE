# Experiment monitors

Runners produce training metrics; models, evaluators and tuners can produce
additional diagnostics. `src.app.telemetry.Run` transports them to sinks. The
desktop monitor shows `events.jsonl` (or falls back to CSV for older runners);
[How the desktop reads a run](#how-the-desktop-reads-a-run) says how.

The experiment panel's **Monitors** box lists outputs declared by its selected
components, intersected with the hooks supported by each selected runner. It
does not need a previous run or import model/runner implementation code. Enabled methods are
resolved through the pipeline's shared method inheritance and runner dispatch.
For multiple methods the panel shows their union; a model output supported by
one runner is not a promise that every runner collects it.
Shared CPU, memory and GPU transport samples are not synthesized as component
monitor entries in this box. They retain their existing runtime delivery.
Installed standalone monitor providers do not appear until explicitly added to
the experiment using the `+` immediately beside the **Monitors** title. This
creates a named `monitors` instance. Expand its stream row to edit its settings
and individual outputs in the same **Monitors** box. Adding the same provider
again creates a separate instance. Settings stay editable when an instance is
disabled or incompatible, so its configuration can be corrected in place.

## Experiment configuration

```yaml
telemetry:
  monitors:
    enabled: true
    disabled: [system/, blend/train/agreement/, eval/reward_std]
```

This exclusion list removes those outputs from the experiment's active live
monitors. Exact names match one metric; a trailing `/` matches a namespace and
all its descendants. Missing settings or an empty exclusion list stream
everything, including future metrics. `['*']` removes all metric and system
streams. Lifecycle, status, errors, configuration and artifact records remain
available so a run can still be tracked and diagnosed.

The box is absent by default; add it from **Add Overrides → Monitors**. Missing
or null monitor settings stream all metrics. Its header toggle sits to the left
of the title. Setting `enabled: false` bypasses the monitor selections and
streams everything, while preserving the saved `disabled` list for re-enabling.
The body's controls retain their states and are unavailable while bypassed.

Each group is an ordinary parameter row with a toggle and indented metrics.
Its toggle is on when any nested metric is on. Toggling the group updates all
its metrics together and preserves other groups' selections.
The arrow to the left of the group label expands or collapses its metrics;
collapse state survives parameter edits without changing the experiment.
The hover `×` to the right removes that set from the box and live stream.
For a standalone monitor, `×` deletes its configured instance (or disables an
inherited instance). Re-adding it reuses the freed identity. Older saved hidden
instances are restored under their original identity when added again.
Invalid standalone providers report their own errors without hiding outputs
provided by the selected model, runner, or other valid monitors.
Removed output names are persisted in `telemetry.monitors.removed`, using the
same exact-name/prefix rules as `disabled`. Restore a removed set from the
title's `+` menu; its previous individual toggle choices are preserved.

The shared `ToggleSlider` controls add/remove exclusions. A parent namespace owns its subtree;
restore that parent before editing its children. A metric row's hover `×` removes that explicit
exclusion; the box's top-right trash action removes the box, removes its standalone
instances, and restores component streams. Deleting inherited selections writes `monitors: null` to mask the
group's settings. Group defaults and experiment overrides remain distinct.
An explicit `disabled: []` overrides inherited exclusions. Unavailable saved
exclusions remain reviewable and removable after changing components.

`telemetry.metrics` (**Recorded Metrics**) retains its existing meaning: it
selects metrics for all recording destinations and can skip work needed only
for those recordings. Normal `run.log()` values removed from the live monitor
remain in archival sinks and `run.summary`, so checkpoints, objectives, pruning
and later analysis retain their inputs. Live finish summaries are filtered too.
CSV fallback readers honor the same monitor exclusions.
Outputs excluded by Recorded Metrics appear unchecked and unavailable in the
Monitors box; stream choices cannot re-enable an output excluded from telemetry.

An eval frequency of 0 (`eval_freq_steps: 0`, shown as **Off** in the Experiment
box) turns evaluation off. `selection_from_config` then leaves the `eval/`
section out of every selection, whatever `telemetry.metrics` lists: runners that
check `keeps_section("eval")` run no evaluation episodes, and no `eval/` metric
is recorded or streamed. A sweep or objective that needs an `eval/` metric is
refused while evaluation is off.

The stream sink declares `live = True`; a package sink that wants the
live-monitor selection must do the same. Archival sinks receive the original
records. CSV declares `records_system = False`; other sinks default to
consuming resource records.
When no destination consumes system samples, the sampler is never started.
The desktop never samples a training process from outside: a run that reports no
system samples shows none.

## How the desktop reads a run

Decoding telemetry holds Python's interpreter lock, on whichever thread it
happens, so the desktop does not do it. Data flows one way:

1. The job manager says which processes train now and where they write
   (`JobManager.sources_changed`). It reads none of it.
2. The telemetry reader (`frontend/telemetry_reader.py`), a process of its own,
   follows those files. It also looks up the monitored run's tuning studies, the
   processes of a run no local runner owns, and metric descriptions. It keeps each
   run's whole history (`LiveRun`) and sends the desktop what changed.
3. The store (`frontend/telemetry_store.py`) starts the reader, restarts it if it
   ends, and applies its updates to one `MirroredRun` per process. A mirror has a
   run's whole state, but only the curves some view shows, thinned to about 1,200
   points: views ask with `run.show(view, curves)`, and `run.points()` is `None`
   until the curve arrives.
4. The panel holds what the user picked in one `Focus`. `monitor_view()`
   (`frontend/monitor/selection.py`) is a plain function from that and the newest
   data to everything on screen, and the panel draws its result.

The reader also checks each training run for signs of trouble
(`frontend/run_health.py`), at most every 20 seconds, and adds each kind of trouble
it finds to the run's events once, as a `warning` of kind `health`. The bottom bar
shows the newest warning or error for ten minutes. All of them go to the console
and to `.thetaide/logs/app/desktop-errors.log`.

A method's color comes from the recipe in the run's configuration, or else follows
from its name (`method_colors()` in `frontend/method_labels.py`); it is not stored.

"All runs" (`frontend/monitor/overview.py`) lists every active run from the same
mirrors. It reads only what is on this machine and never contacts a cluster.

So a view must not read files, decode records or keep its own copy of the
selection. Every curve of a run uses one axis: `transitions` once the run has
logged any, and otherwise `step`; rows without it are left out of the curve.

`scripts/benchmark_monitor_refresh.py` measures this end to end: how long a long
stream takes to appear, and how long the window goes without answering.

## Telemetry sinks

Every run writes the host's records, `metrics.csv` and `events.jsonl`. Any
other destination (an experiment tracker, TensorBoard event files, a database)
is a package's `telemetry_sink` capability. Every runner that records through
`telemetry.Run`, Lightning included, delivers to it, so a sink never depends on
the training engine.

```json
{"id": "wandb", "kind": "telemetry_sink", "entry_point": "sink.py:create_sink",
 "label": "Log to Weights & Biases"}
```

An experiment turns sinks on as named instances under `telemetry.sinks`:

```yaml
telemetry:
  sinks:
    wandb:                 # the instance name; it names the sink too
      project: offline-rl
    shared:
      component: wandb     # a second instance of the same sink
      enabled: false       # kept, but off
```

The host reads `component` (default: the instance name) and `enabled`
(default: true). Every other key is the sink's own setting: the verifier passes
them through unchecked, and the sink decides what they mean. The verifier
reports an enabled instance whose sink no installed package provides.

In the desktop, **Add Overrides → Destinations** adds the box that edits
`telemetry.sinks`. A sink may declare a `parameter_schema` on its capability;
the box then offers its settings with their types and defaults. The schema
only shapes the form.

The entry point is `create_sink(settings, context)` and returns an object with
`start(record)`, `write(record)` and `finish(record)` (`src.app.api.telemetry.Sink`).
`context` is a `SinkContext`: the instance name, the run's `version_dir`, the
workspace's `results_dir`, `group`, `experiment_id`, `method`, `seed`, `trial`
(`{"study", "number"}` for a sweep trial, else `None`) and the resolved
`config`. Records are described in `src/app/telemetry/records.py`. A sink that
raises while starting or writing is reported once on stderr and left out; it
never stops training. A sink that writes files of its own can declare them as
[a results category](COMPATIBILITY_REQUIREMENTS.md#telemetry-sink-results).
Packages that declare a sink need `"sdk": ">=3.8,<4"`.

## Component and runner declarations

Add `monitoring` to a native manifest **capability**, alongside `id`, `kind` and
`entry_point`. The package validator checks this contract during discovery,
installation and export. Research-specific names and collection logic belong
to components, never to engine/UI branches keyed by component names.

Runner capability:

```json
"monitoring": {
  "supports": ["scalars.v1", "system.v1", "model_observations.v1"],
  "provides": [{"name": "eval/reward", "label": "Evaluation reward"}]
}
```

Model, evaluator, tuner or nested model capability:

```json
"monitoring": {
  "provides": [{
    "name": "routing/train/entropy",
    "label": "Routing entropy",
    "description": "Entropy of the model's routing weights.",
    "requires": ["model_observations.v1"]
  }]
}
```

Each `provides` entry has a stable metric name or namespace prefix, optional
label/description, and nonempty `requires` hook list (default `scalars.v1`).
The live monitor shows `description` when hovering over a chart title. Include
what is measured, units, sampling scope, and how to interpret the value in each
component's declarations or catalog. Exact-name descriptions take precedence
over namespace-prefix descriptions; the longest matching prefix wins. Older
metrics use the shared display catalog when available, otherwise the tooltip
states that the component has not supplied a description. Descriptions are
looked up again when a run's configuration changes.

Live chart sections follow the complete metric namespace: for example,
`blend/train/logic/weight_mean` appears under **blend → train → logic**.
Each section can be collapsed independently. Folding a parent preserves child
collapse choices, and new metrics respect those choices. Counts include all
descendant plots. Collapsing only changes display; collection and recording
continue. Components should keep stable slash-separated metric names so their
hierarchy stays consistent across runs.

Every required hook must be supported by the actual runner. A custom script
override takes precedence over the selected algorithm's runner. Nested model
selectors are discovered through `parameter_schema` fields whose
`x-theta-domain` is `model`. Tuner outputs are included only when tuning is
active. A tuner that only consumes objective values should not advertise an
output that it never publishes.

For outputs whose exact names depend on configuration (such as expert indices),
declare a lightweight catalog in the capability instead of namespace stand-ins:

```json
"monitoring": {
  "catalog": "monitor_catalog.py:describe"
}
```

The standalone module must use only the standard library. Its
`describe(component_config, run_config)` function returns the same `provides`
list, with exact metric names and optional `group` labels. Include the catalog
file in `payload.implementations`. The IDE validates its imports and executes
only this file, bypassing the component's `__init__`, model, runner and ML
dependencies. Catalogs must describe outputs without allocating models, probing
training processes or mutating inputs. They must enumerate individual scalars,
including every configuration-dependent expert and pair, each with a readable
`label` and a `description`. The BlendRL copy shares its expert-name function
with its runtime summaries so the two agree: an expert is named by its type
(`logic`, `neural`) and numbered from 1 within that type only when the type
repeats (`logic_1`, `logic_2`). Per-type totals such as `logic/weight_mean` are
emitted separately only for repeated types.

Every ordinary configuration box retains the shared `ConfigBox` card identity.
Section identity lives in `configSection`; shared theme selectors also use the
`configBox` property so a custom object name cannot remove the background.

Currently defined hooks:

| Hook | Runner responsibility |
| --- | --- |
| `scalars.v1` | Deliver namespaced scalar metrics through the shared Run API. |
| `system.v1` | Deliver shared resource samples (`system/` in selection; bare keys in records). |
| `lightning_callbacks.v1` | Execute component-provided Lightning callbacks. |
| `model_observations.v1` | Call `ModelMonitoringProtocol.collect_monitoring(obs)` at train/eval observation boundaries and insert the phase after the first namespace segment. |

For example, a model returning `blend/entropy` produces
`blend/train/entropy` or `blend/eval/entropy`. Declarations use the final emitted
names. Dynamic expert names can use a prefix. Advertising a hook is a promise
that its runner implementation exists; metadata does not install callbacks or
execute collectors by itself. Undeclared older components keep streaming by
default, but do not gain speculative picker entries.

Future mechanistic-interpretability components can declare versioned hooks such
as `activations.v1`. Their outputs stay absent until a runner both implements
and advertises those hooks. Hook definitions must specify observation timing,
ownership, tensor lifetimes and sample-artifact schemas before runners claim
support; scalar transport alone does not imply access to activations.

## Optional collection work

Expensive observation diagnostics should be gated before computation:

```python
run.monitor("interp/activation_norm", lambda: {
    "interp/activation_norm": compute_activation_norm()
}, step=step)
```

`run.monitor` checks the monitor and recorded-metric selections before invoking
the collector. The collector must return only its declared name/prefix. This
API is for optional observations: removing one skips collection and its saved
samples/metrics as well. Continue using normal `run.log` for losses, objectives
and other required training inputs. A batched collector can check
`run.wants_monitor("namespace/train/")` before collecting its namespace;
removing one scalar filters delivery while remaining scalars still require
collection. Removing every declared scalar skips the batch collector. Do not
use that check to skip evaluation required by an objective.

The editable SB3 development copy gates model observation diagnostics this way
and checks recorded metrics before invoking them. Model sampling remains
controlled by `monitoring_interval` and `monitoring_max_samples`.

## Declarations in the published packages

`sb3-suite` (agent profiles `sb3/ppo`, `sb3/dqn`, `sb3/a2c`, `sb3/sac`) declares its
runner hooks, outputs and optional model-collection gating. `blendrl` declares its
routing, phase and agreement monitors and the model-owned `blendrl/reliance`. The
test suite exercises the same declarations through fixture copies in
`tests/fixtures/base_workspace`.

Run targeted checks with:

```sh
QT_QPA_PLATFORM=offscreen venv/bin/python -m pytest tests/test_monitor_selection.py tests/test_metric_selection.py tests/test_parameter_forms.py tests/test_monitor_streams.py
```

## Monitor components

Standalone and model-owned monitor providers now share a lifecycle. See
[Mechanistic monitoring](../guides/MECHANISTIC_MONITORS.md) for component configuration,
fixed probes, post-update timing, adapter capabilities, artifact schemas and
examples. The `telemetry.monitors` stream-selection contract above is unchanged.

## Rich output declarations (v1)

A `monitoring.provides` entry, including one returned by a lightweight catalog,
may declare a rich output alongside existing scalars:

```json
{
  "name": "interp/features/heatmap",
  "label": "Activation heatmaps",
  "kind": "matrix",
  "visual_schema": "theta.visual-output/v1",
  "artifact_schema": "theta.activation-matrix/v1",
  "axes": ["probe_sample", "feature"],
  "value_semantics": "Module output activation, model units",
  "requires": ["probe_forward.v1", "post_update.v1"],
  "retention": "snapshots"
}
```

Kinds are `scalar_series` (the default for every legacy declaration), `matrix`,
`distribution`, `network_graph`, and `intervention_graph`. Rich outputs require
an exact stable name, label, artifact schema, named axes, value semantics and the
version shown above. Discovery attaches the owning instance and component source;
capability intersection and catalog isolation apply exactly as for scalars.
Model-owned defaults and standalone instances use the same declarations and runtime.

Providers return `Result.visuals`, keyed by the output suffix, with array keys or
a graph payload. Matrices reference layer arrays and fixed sample/feature IDs;
distributions reference an array; network graphs reference parameter and activation
arrays; intervention graphs identify measured tests and effects. The runtime
validates declared schemas/references and saves these payloads in snapshot artifacts.
`monitor_snapshot` artifact telemetry carries declarations plus a file reference
and counters, without tensors or full graphs. The JSON file is the completion
marker: arrays are committed first and JSON is replaced atomically afterward.
The desktop loads metadata and needed arrays only for the selected visual/step.

Output names participate in both Recorded Metrics and Monitors selection. A rich
output that is excluded from either is omitted from publication/recording. A
provider with no selected outputs allocates no probes or provider; per-output
`Context.wants_output(suffix)` gates optional artifact work. Shared scalar/visual
calculations still run when another selected output needs them. Switching desktop
views, collapsing layers, playback, and following history are display operations;
they do not change collection. Change the experiment selection or disable the
instance to change collection cost. `retention: snapshots` retains every completed
selected output under the instance's bounded `max_snapshots` policy, including the
reserved final snapshot. Hiding later does not delete previously saved artifacts.
No unbounded tensor history is transported through scalar records.
