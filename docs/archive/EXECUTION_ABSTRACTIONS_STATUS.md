> Archived 2026-11-16. Status of the 2026-11-11 execution refactor, written for the `in/config` layout. Current contract: [execution v1](../reference/EXECUTION_CONTRACT.md).

# Execution refactor implementation status

Local development, 2026-11-11. The foundation is implemented; this does not claim completion of every gate.
Generalized workflows and production Hub publication remain deferred. This copy leaves out the research
integration that was built on the foundation.

## Implemented foundation

- One registered runner invocation for a resolved method through the common
  bootstrap, including direct launches, repeats and Optuna trial workers.
- Versioned context/result contracts, cancellation/failure finalization, provider
  snapshots/leases, backend selection and selected algorithm compatibility checks.
- Lightning assembly extracted from `train.py`; base runners no longer redispatch
  experiments. Obsolete `train_model` production methods removed. Scientific unit
  fixtures train assembled modules directly; launcher tests exercise real dispatch.
- `sb3-dev` profiles/manifests/schema/backend migrated together, including active
  materialized `in/config/agent/sb3-dev` profiles. No production selectors shadowed.
- Separate editable `d3rlpy-dev` backend, profiles, schema, native encoder provider
  and provenance. Static-data losses are explicitly training metrics.
- Strict removed-field rejection and explicit preview/apply YAML migration command.
- Backend metadata now supplies monitor discovery instead of script-path matching.
- Local smoke recipes under `Execution/` for SB3, d3rlpy, supervised and unsupervised.

## Validation evidence

Validation ran in an editable copy of the checkout, with the existing checkout's Python environment used for
execution only; no environment or installed provider was edited.

Focused command (all paths relative to the editable checkout):

```sh
python -m pytest tests/test_execution_contract.py tests/test_engine_dispatch.py \
  tests/test_slurm.py tests/test_repeated_task_config.py \
  tests/test_supervised_tabular.py tests/test_paradigm_unsupervised.py \
  tests/test_tabular_data_module.py -q --disable-warnings
```

Result: **116 passed, 15 skipped**, 15 warnings, 23.14 seconds. Optional installed
Python-entry-point fixtures account for skips. The contract tests include a real
`run_pipeline.py` sentinel invocation exactly once, missing-runner rejection,
two-seed repeats, two-trial Optuna dispatch, old-field rejection, migration preview
logic, evaluator ownership and failure/cancellation finalization.

Real local scientific smokes, all through `run_pipeline.py`:

| Recipe | Observed result |
|---|---|
| `Execution/sb3_smoke` | Completed; 32 transitions (16 requested, four training envs/native rollout rounding), greedy final reward 13, matched-seed sampled evaluation, `.zip` checkpoints and telemetry |
| `Execution/d3rlpy_smoke dataset_path=<transitions>` | Completed; four DiscreteBC updates, final training loss 0.9329935, native `.d3` bundle and telemetry |
| `Execution/supervised_smoke dataset_path=<tabular.npz>` | Completed; one epoch, validation loss 0.6788366, Lightning checkpoint and telemetry |
| `Execution/unsupervised_smoke dataset_path=<tabular.npz>` | Completed; one epoch, validation reconstruction loss 0.7866650, Lightning checkpoint and telemetry |

The tabular fixture had 64 Gaussian four-feature rows with seed 42 and binary
labels `x[:, 0] > 0`. The transition fixture had 64 Gaussian four-feature rows,
alternating integer actions, reward 1 and terminal every eighth row, seed 42.
These are wiring checks, not performance claims.

A fresh Python process reloaded SB3's saved native policy and d3rlpy's learnable
bundle and predicted actions successfully. A real SB3 worker interrupted by
SIGTERM exited nonzero with `execution.json` status `cancelled`. A two-seed SB3
repeat completed in separate version directories with separate telemetry.
Slurm command composition tests passed locally; no remote job was submitted.

The additional GUI/launch suite initially aborted inside Qt's embedded terminal
under the sandbox. After permission, the unsandboxed rerun passed **21 tests** in
3.42 seconds, including GUI shell launch and scheduling. No GUI layout changed.
Paired SB3 evaluation/telemetry checks passed **17 tests** in 3.31 seconds. A fresh
workspace with explicit editable SB3 and DNN fixture identities passed its real
training/checkpoint-reload integration test (8.68 seconds), without Hub builds.
Provider-organization tests passed **33 tests**. The expanded contract suite passed
**20 tests**. Four decorator-only mock registration tests in
`test_e2e_user_configurations.py` fail identically on the untouched checkout;
baseline recheck: four failures in 4.35 seconds. They are not execution regressions.

## Evaluator and checkpoint ownership

| Backend | Actual evaluator invocation sites | Checkpoint/log owner |
|---|---|---|
| Lightning | Module `validation_step`; `ConfiguredEvaluatorCallback` validation hooks or one `evaluate` at fit end; configured online environment callback | Backend saves native `.ckpt` in context directory; CSV/telemetry use method/trial/replicate identity |
| SB3 dev | Native `ThetaMetricsCallback._evaluate` at start, configured transitions, final update; greedy/sampled modes preserve training RNG | Native `.zip` in context directory; telemetry run owns log version |
| d3rlpy dev | Native fitter produces one epoch's training metrics; no held-out evaluator or simulator score claimed | Native `.d3` in context directory; telemetry owns version |

Registered RL paradigm eval protocols remain documented no-op placeholders and
are not invoked as additional scorers. Explicit evaluator providers are currently
supported by Lightning; other backends reject that unsupported selection.

## Remaining gates

- Alternate-interpreter gate closed locally: the venv coordinator launched the
  actual worker under a different interpreter, with its own Python
  environment. The selected sentinel runner ran exactly once and completed.
  Scientific Lightning parity across those environments is not claimed.
- Characterize a migrated first-party Lightning RL provider with an actual local
  RL smoke. No such editable provider is present in this checkout; existing old
  algorithm providers require their own explicit execution-contract migration.
- d3rlpy tuning/promotion of native `.d3` bundles and additional metric/pruning
  integration are not implemented. Reject that unsupported execution choice.
- Broaden negative/duplicate-evaluation coverage across all migrated backend paths;
  runner substitution, old-selected/unselected behavior and native fresh-workspace
  SB3 checkpoint reload are now checked.
- Exact SB3/d3rlpy training resume is intentionally rejected. Lightning requires
  explicit `resume_from`; cross-backend/model/preprocessing identity validation
  needs further characterization before claiming a general resume guarantee.

## Production source migration / release handoff

No production-source package, protected installed payload, retained snapshot,
registry/feed or archive was modified or published.

| Editable development identity | Production source / profiles | Required later source changes |
|---|---|---|
| `sb3-dev/*` | `theta-plugins/methods/sb3`; `sb3/*`; parent sb3-suite 1.1.1 | Port `sb3_runner.py:execute`, manifest capability `execution_contract`/`backend`/`entry_point`, schemas and profiles; remove owned script entrypoint declarations; update release docs |
| `d3rlpy-dev/*`, `d3rlpy-dev/vector` | `theta-plugins/methods/d3rlpy`; `d3rlpy/*`; parent d3rlpy-suite 1.0.3 | Port the new importable fitter/encoder, storage-v2 capability declarations and profiles; document static training metrics, native bundles and unsupported exact resume |
| App-owned base runners / Lightning adapter | Theta app source | Review `core/execution.py`, `core/lightning_execution.py`, `interfaces.py`, `paradigm_loader.py`, `lightning_builder.py`, paradigm implementations, pipeline engine/worker/commands/composition/repeat/trial code and monitor discovery |
| Historical first-party recipes | Explicitly selected editable configs only | Preview migration; author registered adapters for unknown scripts; resolve conflicts manually; choose dev IDs explicitly |

After local gates pass, prepare reviewed patches against canonical production
sources. Package versioning, builds, archives, registry/feed updates, upload and
Hub deployment are a separate authorized release task under the production
release workflow. None is a prerequisite for this local iteration.

Final staged regression run: **67 passed** in 26.81 seconds across execution, native
provider contracts, SB3 paired evaluation/telemetry/reload, engine rejection and
Slurm composition tests. All edits remain in app source, tests, documentation and
local editable providers/configs. Active materialized smoke recipes under
`in/config/experiment/Execution` are workspace-local and Git-ignored; SB3/d3rlpy
recipes also live in their versioned editable provider payloads.

The patch was applied to the moved checkout. Its focused execution/SB3 reload/
selector/Slurm verification passed **37 tests** in 23.12 seconds. Source comparison
against the tested staging tree also checks the preflight validation and bootstrap
files, preventing a partial runtime handoff. `git diff --check` passed.
