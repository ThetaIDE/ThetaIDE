"""Component and Plugin Scaffolding Service for Theta-IDE.

Automates the generation of boilerplate code, runtime protocol stubs,
base configuration profiles, and .theta_component.json manifests for:
  - Models
  - RL Algorithms & Agents
  - Environments, Groundings & Simulators
  - DataModules & Trajectory Samplers
  - Evaluators, Safety & Verification Hooks
  - Telemetry sinks and desktop panels, in a package folder of their own (``new_package``)
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.app.workspace import WorkspacePaths, workspace_layout

log = logging.getLogger(__name__)


@dataclass
class ScaffoldOptions:
    """Options for generating a new component plugin scaffold."""

    name: str
    kind: str  # "model", "agent", "env", "datamodule", "evaluator"
    author: str = ""
    version: str = "0.1.0"
    description: str = ""
    paradigms: list[str] = field(default_factory=list)  # Supported paradigms (e.g. ['online_rl'])
    output_dir: Path | None = None


@dataclass
class ScaffoldResult:
    """Result of component scaffolding operation."""

    success: bool
    component_id: str
    target_dir: Path
    created_files: list[Path] = field(default_factory=list)
    error: str | None = None


# Kinds whose code lives only in a package folder, which may sit outside the workspace (see
# `theta component link`). Scaffolding one into an existing package adds its capability there.
PACKAGE_KINDS = ("telemetry_sink", "plugin")
SCAFFOLD_SDK = ">=3.8,<4"


def _class_name(name):
    return "".join(part.capitalize() for part in name.split("_")) or "Component"


SINK_TEMPLATE = '''"""{title}: a Theta telemetry sink.

Theta calls ``create_sink`` once per run for each ``telemetry.sinks`` instance that names this sink,
and passes the instance's settings (every key but ``component`` and ``enabled``) unchanged.
"""
from __future__ import annotations

from src.app.api.telemetry import SinkContext


def create_sink(settings: dict, context: SinkContext):
    return {cls}Sink(dict(settings), context)


class {cls}Sink:
    def __init__(self, settings: dict, context: SinkContext):
        self.settings = settings
        self.context = context  # group, experiment_id, method, seed, trial, config, version_dir

    def start(self, rec: dict) -> None:
        """The run's start record. Open connections and files here."""

    def write(self, rec: dict) -> None:
        """Every record after start. ``rec["type"]`` is metrics, system, event, artifact or config."""
        if rec.get("type") == "metrics":
            step, values = rec.get("step"), rec.get("data") or {{}}
            # Send ``values`` (metric name -> number) at ``step``.

    def finish(self, rec: dict) -> None:
        """The finish record: ``status`` and ``summary``. Flush and close here."""
'''

PANEL_TEMPLATE = '''"""{title}: a Theta desktop panel."""
from __future__ import annotations

from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from src.app.api.desktop import Plugin, PluginContext


class {cls}Plugin(Plugin):
    def activate(self, context: PluginContext) -> None:
        self.panel = QWidget()
        layout = QVBoxLayout(self.panel)
        layout.addWidget(QLabel("{title}"))
        layout.addStretch(1)
        context.add_sidebar_tab(tab_id="{id}", widget=self.panel, title="{title}")

    def deactivate(self) -> None:
        """Theta removes the tab; release anything else the panel holds."""
'''


class PluginScaffolder:
    """Scaffolds new component plugins adhering to Theta-IDE protocols."""

    def __init__(self, workspace_root: Path | None = None):
        self.paths = (workspace_root if isinstance(workspace_root, WorkspacePaths) else
                      WorkspacePaths(workspace_root) if workspace_root is not None else WorkspacePaths.for_process())
        self.workspace_root = self.paths.root

    def scaffold(self, options: ScaffoldOptions) -> ScaffoldResult:
        """Generate the full scaffolding files for the requested component kind."""
        clean_name = options.name.strip().lower().replace(" ", "_").replace("-", "_")
        if not clean_name:
            return ScaffoldResult(
                success=False,
                component_id="",
                target_dir=Path("."),
                error="Component name cannot be empty.",
            )

        valid_kinds = {"site", "model", "agent", "algorithm", "env", "datamodule", "evaluator", "plotter", "plot", "monitor",
                       *PACKAGE_KINDS}
        if options.kind not in valid_kinds:
            return ScaffoldResult(
                success=False,
                component_id=clean_name,
                target_dir=Path("."),
                error=f"Invalid component kind '{options.kind}'. Must be one of {valid_kinds}",
            )

        try:
            if options.kind in PACKAGE_KINDS:
                return self._scaffold_into_package(clean_name, options)
            if options.kind == "site":
                return self._scaffold_site(clean_name, options)
            if options.kind == "monitor":
                return self._scaffold_monitor(clean_name, options)
            if options.kind == "model":
                return self._scaffold_model(clean_name, options)
            elif options.kind in ("agent", "algorithm"):
                return self._scaffold_agent(clean_name, options)
            elif options.kind == "env":
                return self._scaffold_env(clean_name, options)
            elif options.kind == "datamodule":
                return self._scaffold_datamodule(clean_name, options)
            elif options.kind == "evaluator":
                return self._scaffold_evaluator(clean_name, options)
            elif options.kind in ("plotter", "plot"):
                return self._scaffold_plotter(clean_name, options)
            else:
                return ScaffoldResult(
                    success=False,
                    component_id=clean_name,
                    target_dir=Path("."),
                    error=f"Unsupported kind {options.kind}",
                )
        except Exception as exc:
            log.exception("Failed to scaffold component %s", clean_name)
            return ScaffoldResult(
                success=False,
                component_id=clean_name,
                target_dir=Path("."),
                error=str(exc),
            )

    def _native_metadata(self, meta, target_dir, code_file, class_name, cfg_file):
        import shutil

        from src.app.core.provider_catalog import kind_name
        relative = 'configs/' + cfg_file.relative_to(self.paths.config).as_posix()
        packaged = target_dir / relative
        packaged.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cfg_file, packaged)
        kind = kind_name(meta['kind'])
        meta.pop('target_path', None)
        meta.update(storage_version=3, api_version=1,
                    capabilities=[{'id':meta['id'], 'kind':kind, 'entry_point':code_file.name+':'+class_name}],
                    config_paths=[meta['config_path']],
                    payload={'implementations':[code_file.name, '__init__.py'], 'resources':[],
                             'configs':{meta['config_path']:relative}})
        if kind == 'env': meta['capabilities'][0]['resource_root'] = '.'
        # The paradigm option becomes the component's one compatibility declaration.
        paradigms = meta.pop('paradigms', None)
        if paradigms:
            meta['capabilities'][0]['requires'] = [{'level': 'block', 'config': 'paradigm', 'in': list(paradigms)}]

    def _scaffold_model(self, name: str, opts: ScaffoldOptions) -> ScaffoldResult:
        target_dir = opts.output_dir or (self.paths.user("model") / name)
        target_dir.mkdir(parents=True, exist_ok=True)
        created: list[Path] = []

        class_name = "".join(part.capitalize() for part in name.split("_")) + "Model"
        desc = opts.description or f"Custom {name} model architecture for Theta-IDE."

        # 1. Python model implementation
        code_file = target_dir / f"{name}_model.py"
        code_content = f'''"""Custom {class_name} neural architecture."""
from typing import Any
import torch
import torch.nn as nn

from src.app.api.models import register_model


@register_model("{name}")
class {class_name}(nn.Module):
    """Custom neural network architecture."""

    def __init__(
        self,
        obs_dim: int = 4,
        n_actions: int = 2,
        hidden_sizes: list[int] = None,
        device: str = "cpu",
        **kwargs: Any,
    ):
        super().__init__()
        self.device = torch.device(device) if isinstance(device, str) else device
        self.obs_dim = obs_dim
        self.n_actions = n_actions
        hidden_sizes = hidden_sizes or [64, 64]

        layers = []
        prev = obs_dim
        for h in hidden_sizes:
            layers.append(nn.Linear(prev, h))
            layers.append(nn.ReLU())
            prev = h
        layers.append(nn.Linear(prev, n_actions))
        self.net = nn.Sequential(*layers)

    def forward(self, obs: torch.Tensor, **kwargs: Any) -> torch.Tensor:
        """Forward pass through the network."""
        return self.net(obs.float().reshape(obs.shape[0], -1))
'''
        code_file.write_text(code_content, encoding="utf-8")
        created.append(code_file)

        # 2. __init__.py
        init_file = target_dir / "__init__.py"
        init_content = f'''"""Package initialization for {name}."""
from . import {name}_model  # noqa: F401
'''
        init_file.write_text(init_content, encoding="utf-8")
        created.append(init_file)

        # 3. Editable base config in the workspace config tree, model/<name>.yaml
        paradigms = opts.paradigms or ["online_rl", "offline_rl", "supervised"]
        cfg_file = self.paths.config / "model" / f"{name}.yaml"
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        cfg_yaml = f"""# Default configuration for {name}
type: {name}
hidden_sizes: [64, 64]
"""
        cfg_file.write_text(cfg_yaml, encoding="utf-8")
        created.append(cfg_file)

        # 4. Manifest .theta_component.json & plugin.json
        meta = {
            "id": name,
            "name": class_name,
            "kind": "model",
            "version": opts.version,
            "description": desc,
            **({"author": {"name": opts.author}} if opts.author else {}),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "target_path": workspace_layout("model", name),
            "config_path": f"model/{name}.yaml",
            "compatibility": {"theta": ">=2.0.0"},
            "paradigms": paradigms,
        }
        meta["parameter_schema"] = {
            "type": "object",
            "properties": {
                "hidden_sizes": {"type": "array", "items": {"type": "integer"}, "default": [64, 64]},
            },
        }
        meta_file = target_dir / ".theta_component.json"
        self._native_metadata(meta, target_dir, code_file, class_name, cfg_file)
        meta_file.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        created.append(meta_file)


        # 5. pyproject.toml for standard entry points
        pyproject_file = target_dir / "pyproject.toml"
        pyproject_content = '[tool.theta]\nformat = "native-archive"\nmanifest = ".theta_component.json"\n'
        pyproject_file.write_text(pyproject_content, encoding="utf-8")
        created.append(pyproject_file)

        return ScaffoldResult(success=True, component_id=name, target_dir=target_dir, created_files=created)

    def _scaffold_agent(self, name: str, opts: ScaffoldOptions) -> ScaffoldResult:
        target_dir = opts.output_dir or (self.paths.user("algorithm") / name)
        target_dir.mkdir(parents=True, exist_ok=True)
        created: list[Path] = []

        class_name = "".join(part.capitalize() for part in name.split("_")) + "Agent"
        desc = opts.description or f"Custom {name} algorithm component for Theta-IDE."

        paradigms = opts.paradigms or ["online_rl"]

        # 1. Python agent implementation
        code_file = target_dir / f"{name}_agent.py"
        code_content = f'''"""Custom {class_name} algorithm component."""
from typing import Any, Dict, List
import lightning as L
import torch
import torch.optim as optim

from src.app.api.agents import register_agent
from src.app.api.models import build_model


@register_agent("{name}")
class {class_name}(L.LightningModule):
    """Pluggable algorithm component extending PyTorch Lightning."""


    def __init__(self, cfg: Any, env: Any = None, **kwargs: Any):
        super().__init__()
        self.save_hyperparameters(ignore=["env"])
        self.cfg = cfg
        self.env = env
        self.lr = float(getattr(cfg, "lr", 0.0003))

        # Model is decoupled and instantiated dynamically via build_model
        model_spec = getattr(cfg, "model", None)
        if not model_spec:
            raise ValueError("This algorithm requires a model component; set model in its agent profile.")
        self.model = build_model(model_spec, env=env)

    def training_step(self, batch: Any, batch_idx: int) -> torch.Tensor:
        obs, action, reward, next_obs, done = batch[:5]
        q_pred = self.model(obs)
        loss = torch.nn.functional.mse_loss(q_pred, reward)

        # Collect optional auxiliary losses from the model
        if hasattr(self.model, "compute_auxiliary_losses"):
            aux_losses = self.model.compute_auxiliary_losses(batch, q_pred)
            for k, v in aux_losses.items():
                loss = loss + v
                self.log(f"train/{{k}}", v)

        self.log("train/loss", loss)
        return loss

    def configure_optimizers(self):
        # Query custom optimizer parameter groups if model provides them
        if hasattr(self.model, "configure_optimizer_groups"):
            groups = self.model.configure_optimizer_groups(base_lr=self.lr)
            return optim.Adam(groups)
        return optim.Adam(self.parameters(), lr=self.lr)
'''
        code_file.write_text(code_content, encoding="utf-8")
        created.append(code_file)

        # 2. __init__.py
        init_file = target_dir / "__init__.py"
        init_file.write_text(f"from . import {name}_agent  # noqa: F401\n", encoding="utf-8")
        created.append(init_file)

        # 3. Editable base config in the workspace config tree, agent/<name>.yaml
        cfg_file = self.paths.config / "agent" / f"{name}.yaml"
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        cfg_yaml = f"""# Default algorithm hyperparameters for {name}
algorithm: {name}
agent: {name}
lr: 0.0003
batch_size: 64
gamma: 0.99
epochs: 10
"""
        cfg_file.write_text(cfg_yaml, encoding="utf-8")
        created.append(cfg_file)

        # 4. Manifest .theta_component.json & plugin.json
        meta = {
            "id": name,
            "name": class_name,
            "kind": "algorithm",
            "version": opts.version,
            "description": desc,
            **({"author": {"name": opts.author}} if opts.author else {}),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "target_path": workspace_layout("algorithm", name),
            "config_path": f"agent/{name}.yaml",
            "compatibility": {"theta": ">=2.0.0"},
            "paradigms": paradigms,
        }
        meta_file = target_dir / ".theta_component.json"
        self._native_metadata(meta, target_dir, code_file, class_name, cfg_file)
        meta_file.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        created.append(meta_file)


        # 5. pyproject.toml
        pyproject_file = target_dir / "pyproject.toml"
        pyproject_content = '[tool.theta]\nformat = "native-archive"\nmanifest = ".theta_component.json"\n'
        pyproject_file.write_text(pyproject_content, encoding="utf-8")
        created.append(pyproject_file)

        return ScaffoldResult(success=True, component_id=name, target_dir=target_dir, created_files=created)

    def _scaffold_env(self, name: str, opts: ScaffoldOptions) -> ScaffoldResult:
        target_dir = opts.output_dir or (self.paths.user("env") / name)
        target_dir.mkdir(parents=True, exist_ok=True)
        created: list[Path] = []

        class_name = "".join(part.capitalize() for part in name.split("_")) + "EnvironmentPlugin"
        desc = opts.description or f"Custom {name} simulator & grounding environment for Theta-IDE."

        paradigms = opts.paradigms or ["online_rl"]

        # 1. Environment implementation
        env_file = target_dir / "env.py"
        env_content = f'''"""Custom environment definition for {name}."""
from typing import Any, Callable, List, Optional
import gymnasium as gym
from gymnasium import spaces
import numpy as np


class {name.capitalize()}GymEnv(gym.Env):
    """Underlying Gymnasium environment."""

    def __init__(self, **kwargs: Any):
        super().__init__()
        self.observation_space = spaces.Box(low=-1.0, high=1.0, shape=(4,), dtype=np.float32)
        self.action_space = spaces.Discrete(2)

    def reset(self, seed: Optional[int] = None, options: Optional[dict] = None):
        super().reset(seed=seed)
        return np.zeros((4,), dtype=np.float32), {{}}

    def step(self, action: int):
        obs = np.random.uniform(-0.1, 0.1, size=(4,)).astype(np.float32)
        reward = 1.0
        done = False
        return obs, reward, done, False, {{}}


class {class_name}:
    """Environment plugin contract implementation."""


    @classmethod
    def make_env(cls, env_id: str = "{name}", **kwargs: Any) -> gym.Env:
        return {name.capitalize()}GymEnv(**kwargs)

    @classmethod
    def get_default_wrappers(cls) -> List[Callable[[Any], Any]]:
        return []

    @classmethod
    def get_reward_shaping_hook(cls) -> Optional[Callable]:
        return None

    @classmethod
    def get_logic_valuation_hook(cls) -> Optional[Callable]:
        return None
'''
        env_content += f'''

from src.app.api.environments import VectorizedBaseEnv, ActionCount
import torch

class VectorizedEnv(VectorizedBaseEnv):
    def __init__(self, name="{name}", n_envs=1, mode="ppo", **kwargs):
        super().__init__()
        self.mode = mode
        self.name = name
        self.venv = gym.vector.SyncVectorEnv([lambda: {name.capitalize()}GymEnv() for _ in range(n_envs)])
        self.observation_space = self.venv.single_observation_space
        self.n_actions = ActionCount(self.venv.single_action_space.n)
    def reset(self, seed=None):
        obs, _ = self.venv.reset(seed=seed)
        return torch.as_tensor(obs)
    def step(self, actions, **kwargs):
        if torch.is_tensor(actions): actions = actions.detach().cpu().numpy()
        obs, rewards, terminations, truncations, info = self.venv.step(actions)
        return torch.as_tensor(obs), rewards, terminations, truncations, info
'''
        env_file.write_text(env_content, encoding="utf-8")
        created.append(env_file)

        # 2. __init__.py
        init_file = target_dir / "__init__.py"
        init_file.write_text(
            f"from .env import {class_name}, {name.capitalize()}GymEnv  # noqa: F401\n", encoding="utf-8"
        )
        created.append(init_file)

        # 3. Editable base config in the workspace config tree, env/<name>.yaml
        cfg_file = self.paths.config / "env" / f"{name}.yaml"
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        cfg_yaml = f"""# @package _global_
env:
  name: {name}
  monitor_metric: "eval/reward"
  preprocess_on_load: false
  num_envs: 1
  default_plots:
    - convergence
    - losses
"""
        cfg_file.write_text(cfg_yaml, encoding="utf-8")
        created.append(cfg_file)

        # 4. Manifest
        meta_file = target_dir / ".theta_component.json"
        meta = {
            "id": name,
            "name": class_name,
            "kind": "env",
            "version": opts.version,
            "description": desc,
            **({"author": {"name": opts.author}} if opts.author else {}),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "target_path": workspace_layout("env", name),
            "config_path": f"env/{name}.yaml",
            "compatibility": {"theta": ">=2.0.0"},
            "paradigms": paradigms,
        }
        self._native_metadata(meta, target_dir, env_file, "VectorizedEnv", cfg_file)
        meta_file.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        created.append(meta_file)


        return ScaffoldResult(success=True, component_id=name, target_dir=target_dir, created_files=created)

    def _scaffold_datamodule(self, name: str, opts: ScaffoldOptions) -> ScaffoldResult:
        target_dir = opts.output_dir or (self.paths.user("datamodule") / name)
        target_dir.mkdir(parents=True, exist_ok=True)
        created: list[Path] = []

        class_name = "".join(part.capitalize() for part in name.split("_")) + "DataModule"
        desc = opts.description or f"Custom {name} DataModule for Theta-IDE."
        paradigms = opts.paradigms or ["offline_rl", "supervised"]

        code_file = target_dir / f"{name}_data_module.py"
        code_content = f'''"""Custom DataModule with trajectory window sampling."""
from typing import Any, List
import lightning as L
import torch
from torch.utils.data import DataLoader, Dataset

from src.app.api.agents import register_component


class {name.capitalize()}Dataset(Dataset):
    def __init__(self, size: int = 100):
        self.data = torch.randn(size, 4)

    def __len__(self):
        return len(self.data)

    def __getitem__(self, idx):
        return self.data[idx]


@register_component("{class_name}")
class {class_name}(L.LightningDataModule):
    """Custom data module providing training batches and trajectory window sampling."""


    def __init__(self, batch_size: int = 64, **kwargs: Any):
        super().__init__()
        self.batch_size = batch_size
        self.dataset = None

    def setup(self, stage: str = None) -> None:
        self.dataset = {name.capitalize()}Dataset()

    def train_dataloader(self) -> DataLoader:
        return DataLoader(self.dataset, batch_size=self.batch_size, shuffle=True)

    def val_dataloader(self) -> DataLoader:
        return DataLoader(self.dataset, batch_size=self.batch_size, shuffle=False)

    def sample_trajectory_window(
        self, batch_size: int, context_len: int
    ) -> dict[str, torch.Tensor]:
        return {{"obs": torch.randn(batch_size, context_len, 4)}}
'''
        code_file.write_text(code_content, encoding="utf-8")
        created.append(code_file)

        init_file = target_dir / "__init__.py"
        init_file.write_text(f"from . import {name}_data_module  # noqa: F401\n", encoding="utf-8")
        created.append(init_file)

        # 3. Editable base config in the workspace config tree, data/<name>.yaml
        cfg_file = self.paths.config / "data" / f"{name}.yaml"
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        cfg_yaml = f"""# Default configuration for {name}
data_module: {name}
batch_size: 64
num_workers: 0
"""
        cfg_file.write_text(cfg_yaml, encoding="utf-8")
        created.append(cfg_file)

        meta_file = target_dir / ".theta_component.json"
        meta = {
            "id": name,
            "name": class_name,
            "kind": "datamodule",
            "version": opts.version,
            "description": desc,
            **({"author": {"name": opts.author}} if opts.author else {}),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "target_path": workspace_layout("datamodule", name),
            "config_path": f"data/{name}.yaml",
            "compatibility": {"theta": ">=2.0.0"},
            "paradigms": paradigms,
        }
        self._native_metadata(meta, target_dir, code_file, class_name, cfg_file)
        meta_file.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        created.append(meta_file)


        return ScaffoldResult(success=True, component_id=name, target_dir=target_dir, created_files=created)

    def _scaffold_evaluator(self, name: str, opts: ScaffoldOptions) -> ScaffoldResult:
        target_dir = opts.output_dir or (self.paths.user("evaluator") / name)
        target_dir.mkdir(parents=True, exist_ok=True)
        created: list[Path] = []

        class_name = "".join(part.capitalize() for part in name.split("_")) + "Evaluator"
        desc = opts.description or f"Custom {name} evaluation & verification hook for Theta-IDE."
        paradigms = opts.paradigms or ["online_rl", "offline_rl", "supervised"]

        code_file = target_dir / f"{name}_evaluator.py"
        code_content = f'''"""Custom evaluation hook."""
from typing import Any, Dict, List
from src.app.api.evaluation import register_evaluator


@register_evaluator("{name}")
class {class_name}:
    """Evaluates agent safety, verification bounds, or saliency attributions."""


    def __init__(self, **kwargs: Any):
        self.step_metrics: list[float] = []

    def on_eval_start(self, agent: Any, env: Any, stage: str = "val") -> None:
        self.step_metrics.clear()

    def evaluate_step(self, agent: Any, batch_or_transition: Any) -> Dict[str, float]:
        metric_val = 1.0
        self.step_metrics.append(metric_val)
        return {{"eval/{name}": metric_val}}

    def on_eval_end(self) -> Dict[str, float]:
        mean_val = sum(self.step_metrics) / max(len(self.step_metrics), 1)
        return {{"eval/{name}_mean": mean_val}}
'''
        code_file.write_text(code_content, encoding="utf-8")
        created.append(code_file)

        init_file = target_dir / "__init__.py"
        init_file.write_text(f"from . import {name}_evaluator  # noqa: F401\n", encoding="utf-8")
        created.append(init_file)

        # 3. Editable base config in the workspace config tree, eval/<name>.yaml
        cfg_file = self.paths.config / "eval" / f"{name}.yaml"
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        cfg_yaml = f"""# Default configuration for {name}
evaluator: {name}
enabled: true
frequency: 1
"""
        cfg_file.write_text(cfg_yaml, encoding="utf-8")
        created.append(cfg_file)

        meta_file = target_dir / ".theta_component.json"
        meta = {
            "id": name,
            "name": class_name,
            "kind": "evaluator",
            "version": opts.version,
            "description": desc,
            **({"author": {"name": opts.author}} if opts.author else {}),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "target_path": workspace_layout("evaluator", name),
            "config_path": f"eval/{name}.yaml",
            "compatibility": {"theta": ">=2.0.0"},
            "paradigms": paradigms,
        }
        self._native_metadata(meta, target_dir, code_file, class_name, cfg_file)
        meta_file.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        created.append(meta_file)


        return ScaffoldResult(success=True, component_id=name, target_dir=target_dir, created_files=created)

    def _scaffold_plotter(self, name: str, opts: ScaffoldOptions) -> ScaffoldResult:
        target_dir = opts.output_dir or (self.paths.user("plotter") / name)
        target_dir.mkdir(parents=True, exist_ok=True)
        created: list[Path] = []

        class_name = "".join(part.capitalize() for part in name.split("_")) + "Plotter"
        desc = opts.description or f"Custom {name} experiment plotter & visualization component for Theta-IDE."
        paradigms = opts.paradigms or ["online_rl", "offline_rl", "supervised"]

        code_file = target_dir / f"{name}_plotter.py"
        code_content = f'''"""Custom plotter component; its capability's entry point names the class."""
from pathlib import Path
from typing import Any, Dict, List, Optional

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from src.app.api.plotting import BasePlotter, clean_label, get_style_info, moving_average


class {class_name}(BasePlotter):
    """Custom visualization and performance diagnostic plotter."""


    def __init__(self):
        super().__init__("{name}")

    def run(self, exp_id: str, cli_overrides: Optional[Dict[str, Any]] = None) -> None:
        cfg, group, output_dir = self.get_effective_config(exp_id, cli_overrides)
        metrics = cfg.get("metrics", ["eval/reward", "train/reward", "train/length"])
        self.plot_metric_series(exp_id, group, output_dir, metrics, cfg)
'''
        code_file.write_text(code_content, encoding="utf-8")
        created.append(code_file)

        init_file = target_dir / "__init__.py"
        init_file.write_text(f"from . import {name}_plotter  # noqa: F401\n", encoding="utf-8")
        created.append(init_file)

        # Editable default configuration in the workspace config tree, plot/<name>.yaml
        config_dir = self.paths.config / "plot"
        config_dir.mkdir(parents=True, exist_ok=True)
        config_file = config_dir / f"{name}.yaml"
        config_content = f"""# Default configuration profile for {name} plotter component
metrics:
  - "eval/reward"
  - "train/reward"
  - "train/length"
smoothing_window: 10
dpi: 300
format: "png"
output_dir: null
"""
        config_file.write_text(config_content, encoding="utf-8")
        created.append(config_file)

        meta_file = target_dir / ".theta_component.json"
        meta = {
            "id": name,
            "name": class_name,
            "kind": "plotter",
            "version": opts.version,
            "description": desc,
            **({"author": {"name": opts.author}} if opts.author else {}),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "target_path": workspace_layout("plotter", name),
            "config_path": f"plot/{name}.yaml",
            "compatibility": {"theta": ">=2.0.0"},
            "paradigms": paradigms,
        }
        self._native_metadata(meta, target_dir, code_file, class_name, config_file)
        meta_file.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        created.append(meta_file)


        return ScaffoldResult(success=True, component_id=name, target_dir=target_dir, created_files=created)


    def _scaffold_monitor(self, name, opts):
        target = opts.output_dir or self.paths.user("monitor") / name
        target.mkdir(parents=True, exist_ok=True)
        source = target / "monitor.py"
        source.write_text('from src.app.api.monitoring import Result\n\nclass Monitor:\n    def collect(self, context):\n        return Result({"samples": float(len(context.probes.observations))})\n')
        (target / "__init__.py").write_text("")
        profile = self.paths.config / "monitor" / (name + ".yaml")
        profile.parent.mkdir(parents=True, exist_ok=True)
        profile.write_text("component: " + name + "\nparams: {}\n")
        meta = {"id": name, "name": opts.name, "kind": "monitor", "version": opts.version,
                "description": opts.description or "Custom experiment diagnostic monitor", **({"author": {"name": opts.author}} if opts.author else {}),
                "config_path": "monitor/" + name + ".yaml"}
        self._native_metadata(meta, target, source, "Monitor", profile)
        cap = meta["capabilities"][0]
        cap["hooks"] = ["probe_forward.v1", "post_update.v1"]
        catalog = target / "catalog.py"
        catalog.write_text('def describe(config, context):\n    return [{"name": "interp/" + config["instance"] + "/samples", "requires": ["probe_forward.v1", "post_update.v1"]}]\n')
        meta["payload"]["implementations"].append("catalog.py")
        cap["monitoring"] = {"catalog": "catalog.py:describe"}
        manifest = target / ".theta_component.json"
        manifest.write_text(json.dumps(meta, indent=2) + "\n")
        return ScaffoldResult(True, name, target, [source, catalog, manifest, profile])


    def _scaffold_into_package(self, name, opts):
        """Create ``<packages>/<name>`` (or ``opts.output_dir``), or add the capability to the package there."""
        target = Path(opts.output_dir).expanduser().resolve() if opts.output_dir else self.paths.user("package") / name
        manifest_path = target / ".theta_component.json"
        title = opts.name.strip() if opts.name.strip() and opts.name.strip() != name else name.replace("_", " ").title()
        if manifest_path.is_file():
            meta = json.loads(manifest_path.read_text())
        else:
            if target.exists() and any(target.iterdir()):
                raise ValueError(f"{target} exists and holds no package manifest")
            meta = {"id": name, "name": title, "kind": "package", "version": opts.version,
                    "description": opts.description or f"{title} for Theta", **({"author": {"name": opts.author}} if opts.author else {}),
                    "storage_version": 3, "api_version": 1, "compatibility": {"sdk": SCAFFOLD_SDK},
                    "capabilities": [], "payload": {"implementations": [], "resources": [], "configs": {}},
                    "config_paths": []}
        capability_id = name
        if any(c.get("kind") == opts.kind and c.get("id") == capability_id for c in meta["capabilities"]):
            raise ValueError(f"{meta['id']} already declares a {opts.kind} capability {capability_id!r}")
        cls = _class_name(capability_id)
        if opts.kind == "telemetry_sink":
            source, code = target / "sink.py", SINK_TEMPLATE.format(title=title, cls=cls)
            capability = {"id": capability_id, "kind": "telemetry_sink", "entry_point": "sink.py:create_sink",
                          "label": f"Log to {title}"}
        else:
            source, code = target / "panel.py", PANEL_TEMPLATE.format(title=title, cls=cls, id=capability_id)
            capability = {"id": capability_id, "kind": "plugin", "entry_point": f"panel.py:{cls}Plugin"}
        if source.exists():
            raise ValueError(f"{source} exists; scaffold into another package or remove it")
        target.mkdir(parents=True, exist_ok=True)
        created = []
        init = target / "__init__.py"
        if not init.exists():
            init.write_text(f'"""{meta["name"]}."""\n')
            created.append(init)
        source.write_text(code)
        created.append(source)
        meta["capabilities"].append(capability)
        implementations = meta["payload"]["implementations"]
        implementations.extend(f for f in ("__init__.py", source.name) if f not in implementations)
        if opts.kind == "plugin":
            # The panel's desktop metadata; its SDK range repeats the manifest's.
            panel = target / "plugin.json"
            if panel.exists():
                raise ValueError(f"{panel} exists: a package holds one panel")
            panel.write_text(json.dumps({"id": capability_id, "name": title, "description": meta["description"],
                                         **({"author": opts.author} if opts.author else {}), "default_enabled": True,
                                         "sdk": meta.get("compatibility", {}).get("sdk", SCAFFOLD_SDK)}, indent=2) + "\n")
            created.append(panel)
        manifest_path.write_text(json.dumps(meta, indent=2) + "\n")
        created.append(manifest_path)
        return ScaffoldResult(True, meta["id"], target, created)

    def _scaffold_site(self, name, opts):
        from src.app.sites.catalog import create
        target = opts.output_dir or self.paths.user('site') / name
        if target.exists(): raise ValueError(f'Site component already exists: {target}')
        if opts.output_dir: raise ValueError(f'Site components must live in {workspace_layout("site")}')
        component = create(self.workspace_root, name)
        return ScaffoldResult(True, name, component, [p for p in component.rglob('*') if p.is_file()])
