# The config language and its verifier

An experiment is valid when the verifier (`src/app/verifier`) finds no problem in its composed config. `run_pipeline.py`, the launch button, workflows and the config panel all ask this one verifier. None of them has rules of its own.

## What an experiment may say

| Settings | Where they are defined |
| --- | --- |
| Core settings: budget, seeds, evaluation, saving, tuning, site, resources | `src/app/verifier/language.py`, the only list |
| `methods.<name>.agent`, `.model`, `env`, `evaluator`, `data_module`, and `site` settings | The selected component's `parameter_schema`, together with its default profile |
| Extra experiment-level settings a component reads | `experiment_settings` on that component's capability |
| Values the file refers to with `${vars.name}` | The experiment's own `vars` block, which nothing else reads |

Core settings for the training loop (`lr`, `batch_size`, `epochs`, `eval_every_n_epochs`, `weight_decay`) belong to a method only when its algorithm uses the core runner. Any other method setting belongs to the selected algorithm or model.

Anything else is an error: an unknown key, a value of the wrong type (a whole-number setting takes `3`, not `3.0`), a sweep over a setting that does not exist, or a setting in the wrong place. After checking each setting, the verifier applies the rules between them, such as a paradigm that needs a dataset and [compatibility requirements](COMPATIBILITY_REQUIREMENTS.md). It then composes each method the way its training process will.

The verifier reports every problem at once, with the setting's path and, when a parent file sets it, that file. A rule between settings names the setting it is about, for example `checkpoint_every_steps` when both checkpoint settings are set. Compatibility warnings and similar findings are notices and never block a run.

Saving is never blocked, so an unfinished experiment can be kept. An invalid experiment cannot run. The config panel asks `setting_problem` before it writes an edit and refuses a value the verifier would reject, such as a negative budget or a string where a component declares a number.

## Naming a component

The language defines naming in `language.py` (`selection_name`, `profile_identity`, `settings_of`):

- **A selection** is a name (`model: basics/dnn`) or a mapping whose `name` is the component. The mapping's other keys, plus an optional `params` mapping, are settings of that component.
- **A profile** names its implementation with its kind's identity key (`algorithm`, `architecture` or `data_module`), or else with `name`.
- No other key names a component. `type`, `class` and `algo` are ordinary settings and must be declared like any other. A mapping without a `name` names nothing, so the verifier reports it.

```yaml
model:
  name: blendrl_bets/blendrl_bets
  symbolic:
    name: nsfr          # a component-valued setting is a selection too
    ruleset: default
```

## Adding a setting

- **To the core:** add it to `language.py` and read it in the core.
- **To a component:** declare it in the component's `parameter_schema`, or give it a default in the profile. Without a schema, the default profile is the declaration, and each default's type is the setting's type.
- **To the experiment, for one component:** declare it on the capability. It is valid only in experiments that select the component.

```json
{"id": "my_learner/offline", "kind": "algorithm", "entry_point": "learner.py:Learner",
 "experiment_settings": {
   "dataset_sizes": {"type": "array", "items": {"type": "integer", "minimum": 1}}
 }}
```

A package that declares `experiment_settings` needs `"sdk": ">=3.7,<4"`.

A schema whose own default profile breaks it is the component's mistake. The verifier skips that declaration and says so in a notice, so the experiment is not blamed.

Settings hardcoded inside a component's code cannot be detected. Put them in the profile so experiments can show and change them.
