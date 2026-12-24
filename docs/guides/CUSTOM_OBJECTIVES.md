# Editable objectives

In **Hyperparameter Sweep**, use the **Objective** selector to choose
`final_metric`, `learning_curve`, or a workspace objective. Open its source with the pencil action, or
edit the selected workspace component's Python code in Theta's configured text editor. Its
parameters appear directly beneath the selector in the sweep box. Metric-based sweeps show **Reported metric**;
their metric is editable underneath.
When variability is configured for a reported-metric sweep, each trial uses the
same shared seed executor and returns the mean final metric across its seeds.

Objective parameters use the shared recursive parameter form. Defaults are
displayed without being saved as overrides; their tooltip identifies them.
Use the + beside Objective to add parameters, including parameters supplied by
your component's schema. Nested objects have their own child adders.

Example experiment fragment (add this to an otherwise runnable experiment):

```yaml
objective:
  component: learning_curve
  params:
    curve:
      reward_scale: 500
      half_life: 0       # Uniform weighting; positive values emphasize early learning.
    aggregation:
      method: lower_tail
      fraction: 0.2
variability:
  training_runs: 20      # each launch draws 20 fresh seeds and an evaluation seed
  parallel_runs: 2
eval_episodes: 10
eval_freq_steps: 1000
tuning:
  component: optuna
  direction: maximize
  options:
    optuna:
      n_trials: 40
      pruner: median
      pruner_startup_trials: 8
      pruner_warmup_steps: 6
```

The existing variability settings are the source of truth for samples. An
Optuna trial now means one configuration evaluated across the whole seed
panel. Without tuning, the same objective runner scores an ordinary experiment
with the same sampling protocol. With no variability block, it uses one seed.

Ordinary repeated experiments and tuning trials use the same variance executor. Local runs honor `parallel_runs`
within the [workstation's resource limits](TRAINING_RESOURCES.md). [Slurm](CLUSTER_JOBS.md#submission-and-concurrency)
runs one seed at a time unless the site's scheduler allows more. Recovery (`recover=true`) is rejected.

## Component files

An objective is a package under `components/<name>/` holding the scoring code (`<name>.py`), a descriptor
(`<name>.json`) and a manifest. The bundled `final_metric` and `learning_curve` in `src/plugins/components/bundled`
are working examples. The GUI reads descriptors without importing the Python source.

Minimal descriptor:

```json
{
  "api_version": 1,
  "source": "my_score.py",
  "function": "evaluate"
}
```

Optional descriptor fields:

- `defaults`: default parameter values, recursively merged with overrides.
- `schema`: JSON Schema for parameters, used for validation and GUI controls.
- `requires.metrics`: recorded metric names that must be enabled.
- `requires.metric_parameter`: parameter naming the required metric.
- `requires.episode_outcomes`: require periodic online evaluation with episode outcomes.

Schema and defaults are optional. A component without them can still accept
arbitrary nested parameters added through the GUI or YAML. JSON Schema's
`required` declarations protect required fields from GUI removal.

The package manifest (`.theta_component.json`) declares the descriptor as an `objective` capability:

```json
{
  "id": "my_score", "name": "My score", "kind": "objective",
  "version": "0.1.0", "storage_version": 3, "api_version": 1,
  "capabilities": [{"id": "my_score", "kind": "objective", "entry_point": "my_score.json"}],
  "payload": {"implementations": ["my_score.py"], "resources": ["my_score.json"], "configs": {}}
}
```

```python
from src.app.api.tuning import ObjectiveResult

def evaluate(results, params):
    values = []
    for run in results.runs:
        # Failed runs are retained. Explicitly choose how they affect your score.
        if run.status != "completed":
            values.append(0)
        else:
            values.append(run.metrics[params["metric"]])
    return ObjectiveResult(
        value=sum(values) / len(values),
        diagnostics={"per_run": values},
    )
```

`results.config` contains the resolved configuration. Each run exposes `seed`,
`status`, final `metrics`, raw `events`, `elapsed_seconds`, `error`, and artifact
paths. `run.curve(metric)` returns sorted `(transitions, value)` pairs. Evaluation
events retain episode outcomes; telemetry records retain step and timestamp data.
An objective may return a finite numeric scalar or `ObjectiveResult` with
JSON-serializable diagnostics. It does not receive an Optuna trial or launch jobs.

The built-in learning-curve scorer integrates piecewise-linear returns over a
fixed transition budget, normalizes by reward scale, and supports uniform or
exponential weighting. Aggregation supports mean, mean minus sample standard
deviation, or the mean of the worst `ceil(fraction * runs)` scores. Completed
curves must cover transition zero through the budget; overshoot is clipped by
interpolation. Failed runs receive `failed_run_score` (default zero). This
default assumes a nonnegative normalized reward scale; customize it for other
tasks. In **Reported metric** mode, the pipeline averages the final selected
metric across seeds and uses the latest checkpoint reached by every seed for
pruning. The explicit final-metric objective uses the same scoring. Both fail
if a sample fails or omits the metric.

For convergence-focused selection, set `curve.start_fraction: 0.75` to score
only the last quarter of the budget. Window boundaries are interpolated; the
same complete-curve coverage requirement still applies. Combine overall
performance with robustness using `aggregation.method: mean_lower_tail` and
`aggregation.tail_weight: 0.25`: 75% of the mean score plus 25% of the lower-tail
score, using the existing `fraction` to select tail samples. Failed runs remain
in both aggregates. Defaults preserve full-budget scoring. Positive
`curve.half_life` emphasizes the beginning of the selected window.

Learning-curve diagnostics include `window_start`, `completed_final_values`,
and `completed_window_minima`, alongside `per_run_auc`. These help distinguish
an early reward peak from sustained late performance.

## Results and current boundaries

Each independent sample has its own log/checkpoint version and a worker log
referenced by the shared execution manifest under `data/results/executions`.
The parent version's `execution.json` links to this manifest. The queue and
monitor follow the individual seed sources while training is in progress;
completed seeds leave the live monitor while their artifacts remain on disk.
After training, the parent version contains `objective.json` with the resolved parameters,
seed plan, each run's status, final metrics and artifact paths, score, and diagnostics. A run's
event stream stays in its own log folder (`artifacts.logs`) and is not copied into the record. Its scalar appears
in Monitor/Results as `objective/<component>`. Tuning summaries link to the
objective artifact. A winning seed panel retains all checkpoints and selects
the configuration; it does not choose or promote an arbitrary sample model.
In **Reported metric** mode the record has `objective: null`, the metric name
under `params.metric`, and the scalar is recorded under the metric's own name.

A launch [copies its components when it starts](../reference/LAUNCHES.md#configuration-snapshot), so every trial of
that launch is scored by the same source. An edit applies from the next launch. Don't edit an objective between
launches that resume one study: its scores would no longer be comparable.

`evaluate` receives the complete sample
panel once training finishes. Scoring code never starts workers, reserves
resources, or publishes training status. Existing experiments without an
objective retain their scalar-metric behavior.

## Pruning

A tuner that declares `pruning_objectives` (and `pruning_repeated_runs` for
seed panels) can stop a trial early when its objective declares an intermediate
function:

```json
{"api_version": 1, "source": "my_objective.py", "function": "evaluate",
 "intermediate_function": "intermediate"}
```

```python
from src.app.api.tuning import ObjectiveProgress

def intermediate(results, params):
    progress = results.common_progress(params["metric"])
    if progress is None:
        return None              # some seed has no evaluation yet
    step, horizon = progress     # checkpoint index every unfailed seed reached, and its transitions
    result = evaluate(results.snapshot(), {**params, "budget": horizon})
    return ObjectiveProgress(step, result.value)
```

While the seeds train, the trial coordinator rescans their logs every five
seconds and calls the intermediate function with the partial panel: running
seeds have status `running` (or `pending`/`queued` before they start), failed
seeds `failed`. `common_progress(metric)` returns the latest evaluation
checkpoint that every unfailed seed has reached; `snapshot()` treats running
seeds as finished so `evaluate` can score the panel as if the budget ended
there. Return `None` until the objective has a meaningful score. Each new step
is reported to the tuner. When it prunes the trial, every seed of that trial is
stopped and the trial is recorded as pruned. An exception in the intermediate
function fails the trial rather than silently disabling pruning.

Steps are evaluation checkpoints (0 is the evaluation before training), the same
unit as the Optuna warmup setting, so trials compare at equal steps only with a
fixed evaluation cadence. A checkpoint counts once every seed has reached it: run
the whole panel at once (`parallel_runs` equal to the seed count) for pruning to
act before the last seeds start. Pruning with an objective that has no
intermediate function is rejected before training. The bundled `final_metric`
(the mean of the latest common observation, used for metric tuning with repeated
runs) and `learning_curve` declare one, as do the workspace objectives in
`objectives`.
