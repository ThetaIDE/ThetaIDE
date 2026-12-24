# Component authoring guide

How to write, package and share a component: a model, algorithm, environment, data module, evaluator, plotter,
monitor, tuner, scheduler or app plugin.

## 1. How a component works

- A component is a package with a `.theta_component.json` manifest. Each **capability** in the manifest names its
  kind, its ID and an `entry_point` such as `model.py:MyModel`. The
  [package format](../reference/PLUGIN_STORAGE.md) defines the manifest.
- Theta discovers packages by reading manifests. It loads the code only when an experiment selects the capability.
- Package code imports host functionality only from the [Theta SDK](../reference/SDK.md) (`src.app.api`). The
  installer and exporter reject packages that import other `src.app` or `frontend` modules. Protocols are
  structural: implement the methods without importing the protocol class.

**File → Scaffold New Component Plugin…** (Ctrl+Shift+P) generates a working starting point.

---

## 2. Component kinds

### Tuning components

A tuner is a `tuner` capability. An experiment selects one with `tuning.component`; there is no default. The
`tuning` block holds only `component`, `metric`, `direction` and `options`, and a tuner's own settings live under
`tuning.options.<component>`, so switching tuners preserves them.

The entry point is a no-argument factory. Its object declares `api_version = 1` and implements the `Tuner` protocol
in `src/app/pipeline/tuners.py`:

- `settings()` returns the editor's field descriptions: `key`, `label`, `type` (`int`, `float`, `text`, `choice` or
  `bool`), `default` and, where they apply, `min`, `max` or `choices`. `when: {other_key: value}` shows a field only
  when another setting has that value.
- `validate_config` and `validate_dimension` reject unsupported settings and search spaces.
- `compile` turns the base overrides and method context into a job. `job_entrypoint` must keep the Theta-owned
  method bootstrap.
- `study_name`, `storage`, `prepare` and `finalize` manage the study.

Export a version 1 `tuning_summary.json` in each method's checkpoint directory. The monitor and the `tuning` figure
read it without opening the tuner's database. The [tuner execution contract](../reference/TUNER_EXECUTION_CONTRACT.md)
defines the summary, the remote (cluster) extension and budgeted local tuners. Pruning and objective support are
declared as [`tuning_features`](../reference/EXECUTION_CONTRACT.md#tuner-objective-and-pruning-capabilities), and the
editor's sweep controls come from [contributions](../reference/EXTENSION_CONTRIBUTIONS.md). A tuner that prunes
Lightning jobs supplies callbacks through `training_callbacks(cfg)`; an exception whose `theta_trial_status` is
`"pruned"` ends the trial as pruned.

The packages in `tests/fixtures/search_tuner` and `tests/fixtures/portable_tuner` are small working examples.

### Declaring parameters

Components declare an optional `parameter_schema` JSON Schema object in their
`.theta_component.json` manifest. The [verifier](../reference/CONFIG_LANGUAGE.md) checks
experiments against it, and the GUI builds its controls from it. A setting that is in neither
the schema nor the default profile is an error in an experiment. Runtime YAML profiles remain
the source for default values; in the manifest schema, `properties` names keys that can be added at each level,
`enum` supplies dropdown choices, and `x-theta-domain: model` supplies installed
model component choices for module-valued parameters.

```json
{
  "parameter_schema": {
    "type": "object",
    "properties": {
      "blend_mode": {"type": "string", "enum": ["gate", "threshold", "fixed"]},
      "neural": {"type": "string", "x-theta-domain": "model"},
      "optimizer": {
        "type": "object",
        "properties": {
          "name": {"type": "string", "enum": ["adam", "adamw", "sgd"]},
          "kwargs": {"type": "object", "properties": {"weight_decay": {"type": "number"}}}
        }
      }
    }
  }
}
```

The GUI uses declared properties in its add-parameter menus at the matching
nested level. Existing YAML defaults remain valid and continue to seed the editor.
For a component with several profiles, list each one in `config_paths` and use
`x-theta-config-schemas` to map each config path to its own JSON Schema. This
keeps profile-specific keys and choices attached to the profile the editor opens.
The editor reads this metadata from the installed component manifest; plugin
code is not imported to build the form.

Agent, model, environment, data-module, evaluator and plotter dropdowns also read
declarations without importing their implementations. Declare public names and
aliases in `capabilities`, and what each capability needs from the rest of an
experiment as [compatibility requirements](../reference/COMPATIBILITY_REQUIREMENTS.md)
(`requires`, `provides`, `preflight`). Pickers omit candidates with block findings
and mark candidates with warn findings; a capability without requirements is
compatible with everything. Profiles are read from the package; a workspace file
in the workspace's `overrides/configs/` takes precedence. An existing explicit selector stays visible
if its provider is missing or incompatible. Runtime still resolves and validates
the selected code.

Parameters can declare `x-theta-actions` to expose a hover/focus pencil. The IDE
owns the presentation and editor routing; the component owns all target paths.
For a static target use `{"type": "open-in-editor", "path": "notes/example.txt"}`.
For dynamic targets declare a lightweight, standalone component handler:

```json
"x-theta-actions": [{
  "type": "open-in-editor",
  "label": "Edit rules",
  "handler": {
    "path": "models/my_model/editor_actions.py",
    "function": "rules_edit_targets"
  }
}]
```

The IDE loads this file only when clicked and calls `rules_edit_targets(value=value,
context=context)`. Context contains `workspace_root`, the effective current `config`,
the full `parameter_path`, and `config_path`. The handler returns a path, a
`{"path": ..., "label": ...}` target, or a list of targets. Relative paths are
relative to the workspace. One target opens directly; multiple targets appear in
a menu. Missing files and handler failures show an error without guessing another
target. Keep handlers free of training imports. The IDE has no ruleset, environment,
model-name, or filename logic for these actions. Opening does not create an override.

### Local development

Hub-installed packages are read-only. To change one, make an independent copy with **Deep Copy** in the IDE or
`python run_pipeline.py component copy SOURCE NEW_ID`, then edit the copy in the workspace.
[Component development](../guides/COMPONENT_DEVELOPMENT.md) covers copying, configuration, validation and export.

The experiment's model profile path (for example `my_fork/default`) selects YAML; the profile's `architecture`
selects the runtime registration (`my_fork`). They are separate identities.

### 2.1 Models

#### Composing models

A composite model builds its own children with `src.app.api.models.build_model`, using child selectors from its
configuration. Declare each child selector with `x-theta-domain: model` in the manifest's parameter schema so the
form offers installed models. Tensor shapes and outputs depend on the consuming algorithm; document them.

#### Optional hooks

A hook runs only when the selected algorithm adapter calls it.

| Method | Purpose | Consumer |
| --- | --- | --- |
| `compute_auxiliary_losses(batch, output)` | Named, weighted loss terms | SB3 PPO, when the model lists `auxiliary_losses.v1` in `sb3_protocols` |
| `configure_optimizer_groups(base_lr, weight_decay, cfg=None)` | Per-module learning rates | SB3 |
| `get_monitor_specs()`, `get_monitoring_adapter(algorithm)` | Model-owned monitors | [Monitors](../guides/MECHANISTIC_MONITORS.md#author-a-monitor-or-model-adapter) |

`src.app.api.models` also exports `DynamicTopologyProtocol`, `ExtraStateProtocol` and `HasModelCallbacks`, which the
host detects. A Lightning agent you write must collect auxiliary losses and optimizer groups itself.

---

### 2.2 Algorithms

Declare the class as an `algorithm` capability (`entry_point: "agent.py:MyCustomAgent"`). The capability also declares
its `backend`, `execution_contract: 1` and the operations it supports, as described in the
[execution contract](../reference/EXECUTION_CONTRACT.md). A Lightning algorithm is a module:

```python
from src.app.api.agents import OnlineAgentBase, register_agent

@register_agent("my_algorithm", "my_algo")
class MyCustomAgent(OnlineAgentBase):
    """Custom reinforcement learning agent."""

    def training_step(self, batch, batch_idx):
        loss_dict = self.compute_algorithm_loss(batch)
        # The algorithm must explicitly collect any model auxiliary losses
        return loss_dict["loss"]

    def validation_step(self, batch, batch_idx):
        ...

    def configure_optimizers(self):
        # Queries model.configure_optimizer_groups() if implemented
        ...
```

---

### 2.3 Environments

Declare the class or factory as an `env` capability. Theta calls it with the configured environment name and the
runtime options its signature accepts, and the result must implement `reset()` and `step()`. Subclassing
`VectorizedBaseEnv` is the usual route:

```python
import gymnasium as gym
import torch
from src.app.api.environments import ActionCount, VectorizedBaseEnv

class MyEnv(VectorizedBaseEnv):
    def __init__(self, name="my_env", n_envs=1, **kwargs):
        super().__init__()
        self.name = name
        self.venv = gym.vector.SyncVectorEnv([lambda: gym.make("CartPole-v1") for _ in range(n_envs)])
        self.observation_space = self.venv.single_observation_space
        self.n_actions = ActionCount(self.venv.single_action_space.n)

    def reset(self, seed=None):
        obs, _ = self.venv.reset(seed=seed)
        return torch.as_tensor(obs)

    def step(self, actions, **kwargs):
        if torch.is_tensor(actions):
            actions = actions.detach().cpu().numpy()
        obs, rewards, terminations, truncations, info = self.venv.step(actions)
        return torch.as_tensor(obs), rewards, terminations, truncations, info
```

Apply wrappers and reward shaping inside the environment; core calls no wrapper or shaping hooks.

---

### 2.4 Data modules

Declare the class as a `datamodule` capability, with `aliases` for each selector it answers to:

```python
from src.app.api.data import BaseDataModule, register_datamodule

@register_datamodule("my_data")
class MyDataModule(BaseDataModule):
    def setup(self, stage=None, cfg=None):
        self.dataset = load_dataset(...)

    def train_dataloader(self):
        return DataLoader(self.dataset, batch_size=64, shuffle=True)
```

The [data loader contract](../reference/DATA_LOADER_CONTRACT.md) covers selection, compatibility and the
`theta.transitions/v1` dataset format.

---

### 2.5 Evaluators

Declare the class as an `evaluator` capability. Implement either the three hooks below or a whole-run
`evaluate(model, data_source, cfg)`:

```python
class SafetyVerificationEvaluator:
    def on_eval_start(self, agent, env, stage="val"):
        self.violations = self.total_steps = 0

    def evaluate_step(self, agent, batch) -> None:
        obs = batch["obs"]
        self.violations += int(not self.is_safe(obs, agent.act(obs)))
        self.total_steps += 1

    def on_eval_end(self) -> dict[str, float]:
        return {"eval/safety_violation_rate": self.violations / self.total_steps}
```

Theta logs the mapping returned by `on_eval_end()` or `evaluate()`. It ignores the return value of `evaluate_step()`,
so accumulate state there. Configured evaluators run with Lightning algorithms; the SB3 and d3rlpy adapters own their
evaluation.

---

## 3. App plugins and pip packages

**App plugins** add panels and commands to the desktop. They are discovered through `plugin.json`, import host code
from `src.app.api.desktop`, and must declare the SDK range they were written for, such as `"sdk": ">=3.0,<4"`. Theta
refuses to activate a plugin without a range it satisfies. The
[plugin context](../reference/SDK.md#app-plugin-host-facade) lists the available services.

**Pip packages** can expose capabilities through entry points instead of a manifest:

```toml
[project.entry-points."theta.models"]
my_model = "my_plugin.models:MyModel"
```

The groups are `theta.models`, `theta.agents`, `theta.environments`, `theta.datamodules`, `theta.evaluators`,
`theta.plotters`, `theta.monitors`, `theta.tuners`, `theta.schedulers`, `theta.components` and
`theta.telemetry_sinks`. An entry point carries no profiles, parameter schema, compatibility rules or execution
features, so prefer a component package for anything that needs a form or a default configuration. App plugins need
`plugin.json`; an entry point does not activate one.

---

## 4. Installing a package archive

Publish a release following [the production workflow](THETA_HUB_RELEASE_WORKFLOW.md),
then install it from the Hub in the receiving checkout. The GUI currently does not
provide an **Install Local Package** action or archive drag-and-drop import.

From a terminal, install a local archive with
`python run_pipeline.py component --root WORKSPACE install ARCHIVE.zip`. It installs into
`src/plugins/components/installed/<id>`, and its profiles resolve from there. Install the
packages it depends on first. Then run the installed recipe using its actual
`group/experiment` name.

---

## 5. Example: BlendRL

BlendRL is a composite neural-symbolic model, installed separately from the Hub. The excerpts are shortened.

### 5.1 Manifest (`.theta_component.json`)

```json
{
  "id": "blendrl",
  "name": "BlendRL",
  "kind": "model",
  "version": "1.0.0",
  "description": "BlendRL hybrid neural-symbolic policy architecture",
  "storage_version": 3, "api_version": 1,
  "capabilities": [
    {"id": "blendrl", "kind": "model", "entry_point": "model.py:BlenderActorCritic", "aliases": ["blendrl", "blender"]}
  ],
  "exports": {"symbolic_state": "symbolic_state.py:SymbolicState"},
  "payload": {
    "implementations": ["__init__.py", "model.py", "symbolic_state.py"],
    "resources": [],
    "configs": {"model/blendrl.yaml": "configs/model/blendrl.yaml"}
  },
  "dependencies": {"components": [{"id": "nsfr", "version": ">=1.0,<2"}], "pip": []}
}
```

The package installs into `src/plugins/components/installed/blendrl`. Its profile resolves as
`model/blendrl` from the package, and other packages load `symbolic_state` with
`provider_export('blendrl', 'symbolic_state')` after declaring the dependency.

### 5.2 Implementation

```python
import torch.nn as nn
from src.app.api.models import build_model, register_model

@register_model("blendrl", "blender")
class BlenderActorCritic(nn.Module):
    # __init__ builds the experts and the gate with build_model(child_config, ...).

    def configure_optimizer_groups(self, base_lr, weight_decay=0.0, cfg=None):
        return [
            {"params": self.neural.parameters(), "lr": base_lr, "weight_decay": weight_decay},
            {"params": self.symbolic.parameters(), "lr": self.logic_lr, "weight_decay": weight_decay},
        ]
```

---

## 6. Checklist

1. Scaffold or copy a package, then implement the methods for its kind (section 2).
2. Declare each capability in `.theta_component.json`, with its
   [compatibility requirements](../reference/COMPATIBILITY_REQUIREMENTS.md). Models also register with
   `@register_model` and Lightning agents with `@register_agent`.
3. Run the component's own tests and a fresh-process experiment.
4. Export with `python run_pipeline.py component export <id> --out package.zip`. Export does not publish; a Hub
   release follows [the release workflow](THETA_HUB_RELEASE_WORKFLOW.md).

## 7. Further contracts

### SB3 policies and symbolic observations

SB3's DQN adapter calls the selected model's `get_q_values(obs)`; PPO and A2C
call `get_action_probs(obs)` and `get_action_and_value(obs, action=None)`. A
missing method is reported as a compatibility error. The selected model is
saved inside the SB3 policy checkpoint, and its class is recorded in run
metadata. Implement the methods required by the algorithms you want to support.

A model that needs object-centric or symbolic input takes a builder component as a
[component-reference parameter](../reference/COMPATIBILITY_REQUIREMENTS.md#component-references),
as BlendRL does with `model.symbolic_state` (for example `blendrl/cartpole_state`). The
builder belongs to a package, so new environments need no change to the SB3 adapter.

### Parameter validation

The experiment YAML contains the configured values; component manifests describe parameters and editor controls. The pipeline, GUI preview, and launch use the same composition and validation path. The [verifier](../reference/CONFIG_LANGUAGE.md) checks every declared schema, so it must describe the resolved runtime values, including explicit `null` defaults and nested component objects where applicable.

Validation applies JSON Schema draft 2020-12 to the selected method's composed agent or model configuration. An opted-in field's sweep choices and numeric bounds are checked against the same field schema. The pipeline also composes a representative tuning trial before launching; this detects missing Hydra paths, but does not exhaustively test combinations of sweep dimensions or guarantee that training will succeed. Components without a validation schema continue to work with the shared pipeline checks.

A component's profiles resolve from its package, so an update changes them in place. An override you created under the workspace's `overrides/configs/` is a complete copy: updates and uninstall never touch it, and new defaults added by an update do not flow into it. Check the config and validation output after upgrading a component you override.
