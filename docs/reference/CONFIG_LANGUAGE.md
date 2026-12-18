# The config language and its verifier

An experiment is valid when the verifier (`src/app/verifier`) finds no problem in its composed config. `run_pipeline.py`, the launch button, workflows and the config panel all ask this one verifier. None of them has rules of its own.

## What an experiment may say

| Settings | Where they are defined |
| --- | --- |
| Core settings: budget, seeds, evaluation, saving, tuning, site, resources | `src/app/verifier/language.py`, the only list |
| `methods.<name>.agent`, `.model`, `env`, `evaluator`, `data_module`, and `site` settings | The selected component's `parameter_schema`, together with its default profile |
| Extra experiment-level settings a component reads | `experiment_settings` on that component's capability |
| Values the file refers to with `${vars.name}` | The experiment's own `vars` block, which nothing else reads |

Anything else is an error: an unknown key, a value of the wrong type, a sweep over a setting that does not exist, or a setting in the wrong place. After checking each setting, the verifier applies the rules between them, such as a paradigm that needs a dataset and [compatibility requirements](COMPATIBILITY_REQUIREMENTS.md). It then composes each method the way its training process will.

The verifier reports every problem at once, with the setting's path and, when a parent file sets it, that file. Compatibility warnings and similar findings are notices and never block a run.

Saving is never blocked, so an unfinished experiment can be kept. An invalid experiment cannot run.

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
