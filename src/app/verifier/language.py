"""The language of experiment configs: every setting the core defines, and its type.

This is the only list of core settings. An experiment may also use what its selected
components declare (``components.py``); anything else is an error. To add a setting, add
it here and read it in the core. To give a component a setting of its own, declare it in
the component's manifest.
"""
from __future__ import annotations

from src.app.core.execution import REMOVED_SELECTORS
from src.app.pipeline.result_paths import EXPERIMENT_STAMP_FORMAT, LEGACY_EXPERIMENT_STAMP_FORMAT

MAX_SEED = 2**32 - 1


def _setting(kind, description="", **rules):
    return {"type": kind, "description": description, **rules}


def _block(description="", *, nullable=True, **properties):
    """A mapping that takes exactly these settings."""
    return {"type": ["object", "null"] if nullable else "object", "description": description,
            "additionalProperties": False, "properties": properties}


def flag(description=""):
    return _setting("boolean", description)


def text(description="", **rules):
    return _setting(["string", "null"], description, **rules)


def count(description="", minimum=0):
    return _setting(["integer", "null"], description, minimum=minimum)


def number(description="", **rules):
    return _setting(["number", "null"], description, **rules)


def items(description="", **item):
    return _setting(["array", "null"], description, **({"items": item} if item else {}))


# Naming components. A selection is a component's name, or a mapping whose `name` is the
# component and whose other keys are its settings; `params` may hold them too. A profile
# names the implementation it runs with its kind's identity key, else with its own `name`.
# Nothing else names a component.
SELECTOR = "name"
IDENTITY = {"algorithm": "algorithm", "model": "architecture", "datamodule": "data_module"}
COMPONENT_KEYS = frozenset({SELECTOR, *IDENTITY.values()})
"""The keys that name a component, in a selection or a profile. They are never settings."""
PARAMS = "params"


def selection_name(value) -> str:
    """The component a selection names, or ''."""
    if isinstance(value, str):
        return value
    name = value.get(SELECTOR) if hasattr(value, "get") else None
    return name if isinstance(name, str) else ""


def profile_identity(kind, profile) -> str:
    """The implementation a profile of this kind runs, or ''."""
    if not hasattr(profile, "get"):
        return ""
    for key in (IDENTITY.get(kind), SELECTOR):
        if key and isinstance(profile.get(key), str) and profile.get(key):
            return profile[key]
    return ""


def settings_of(value) -> dict:
    """A selection's settings: its keys but those that name components, with `params` merged in."""
    if not hasattr(value, "items"):
        return {}
    from src.app.pipeline.config import deep_merge
    settings = {key: item for key, item in value.items() if key not in COMPONENT_KEYS and key != PARAMS}
    params = value.get(PARAMS)
    return deep_merge(settings, dict(params.items())) if hasattr(params, "items") else settings


# The component's own declaration checks a selection's settings.
SELECTION = {"type": ["string", "object", "null"]}
OPEN = {"type": ["object", "null"]}

# A telemetry sink instance: the host reads `component` and `enabled`; the sink owns every other key.
SINK_INSTANCE = {"type": ["object", "null"], "properties": {"component": text(), "enabled": flag()}}

RESOURCES = _block(
    "Hardware this experiment asks a scheduler for, over the site's own values.",
    partition=text(), account=text(), qos=text(), cores=count(minimum=1), memory={"type": ["string", "integer", "null"]},
    time={"type": ["string", "integer", "null"]}, gpus=count(), nodes=count(minimum=1), ntasks=count(minimum=1),
    gpu_type=text(), gres=text(), no_gres=_setting(["boolean", "null"]))

TRAINER = _block(
    "Training device and Lightning trainer arguments.",
    accelerator=text("cpu, gpu, mps or auto."), devices={"type": ["integer", "string", "array", "null"]},
    num_nodes=count(minimum=1), strategy=text(), precision={"type": ["string", "integer", "null"]},
    max_epochs=count(), min_epochs=count(), max_steps=_setting(["integer", "null"]), min_steps=count(),
    max_time={"type": ["string", "object", "null"]},
    limit_train_batches=number(), limit_val_batches=number(), limit_test_batches=number(),
    overfit_batches=number(), val_check_interval=number(), check_val_every_n_epoch=count(minimum=1),
    num_sanity_val_steps=_setting(["integer", "null"]), log_every_n_steps=count(),
    enable_progress_bar=flag(), enable_checkpointing=flag(), enable_model_summary=flag(),
    accumulate_grad_batches=count(minimum=1), gradient_clip_val=number(), gradient_clip_algorithm=text(),
    deterministic={"type": ["boolean", "string", "null"]}, benchmark=_setting(["boolean", "null"]),
    inference_mode=flag(), use_distributed_sampler=flag(), profiler=text(), detect_anomaly=flag(),
    barebones=flag(), sync_batchnorm=flag(), reload_dataloaders_every_n_epochs=count(), fast_dev_run={"type": ["boolean", "integer"]})

# Settings of an environment that the core or several components read. An environment
# package declares any other.
ENV = {
    "name": text("The environment component."), "env_id": text(), "factory": text(),
    "num_envs": count(minimum=1), "num_steps": count(minimum=1), "eval_n_envs": count(minimum=1),
    "gamma": number(minimum=0, maximum=1), "gae_lambda": number(minimum=0, maximum=1),
    "monitor_metric": text("The metric that ranks checkpoints."), "default_plots": items(type="string"),
    "action_meanings": items("The name of each action, in order."), "observation_names": items(type="string"),
    "symbolic_name": text(), "preprocess_on_load": flag(), "preprocess_script": text(),
}

# Settings of a site that the core reads. The site's profile and its scheduler define the others.
SITE = {
    "name": text(), "scheduler": text(), "python_executable": text(), "venv_dir": text(),
    "threads_per_worker": count(minimum=1), "module_loads": items(), "extra_pythonpath": items(),
    "extra_env_vars": OPEN, "dataset_search_dirs": items(), "resources": RESOURCES,
    "execution": OPEN, "shortcuts": OPEN, "connection": OPEN,
}

CHECKPOINT = {"anyOf": [{"enum": [False, None]}, _block(
    "How Lightning checkpoints are chosen.", nullable=False,
    monitor=text(), mode={"enum": ["min", "max", None]}, save_top_k=_setting("integer"), save_last=flag(),
    filename=text(), every_n_epochs=count(minimum=1))]}

EXPERIMENT = {
    # What the experiment is
    "description": text("What this experiment tests."),
    "paradigm": text("The learning setup, from the paradigms profiles."),
    "experiment_id": text("The result folder's name. The file's name by default."),
    "experiment_name": text("Set by the launcher."),
    "group": text("The result folder's parent. The file's folder by default."),
    "vars": _setting(["object", "null"], "Values this file refers to with ${vars.name}. Nothing else reads them."),
    # What it selects
    "env": SELECTION, "site": OPEN, "methods": OPEN,
    "data_module": SELECTION, "evaluator": SELECTION,
    "dataset_path": text("The dataset an offline paradigm trains on."),
    # Budget, seeds and evaluation
    "seed": _setting(["integer", "null"], "Drawn per launch when unset."),
    "total_timesteps": _setting(["integer", "null"], minimum=1),
    "epochs": count(minimum=1), "eval_every_n_epochs": count(),
    "eval_episodes": count(), "eval_freq_steps": count("0 turns evaluation off."),
    "parallel_eval": flag(),
    "variability": _block("Repeated training runs.", training_runs=count(minimum=1),
                          training_seeds=_setting(["array", "null"], "Seeds to reproduce a run; launches draw them.",
                                                  items={"type": "integer", "minimum": 0, "maximum": MAX_SEED},
                                                  minItems=1, uniqueItems=True),
                          evaluation_seed=_setting(["integer", "null"], minimum=0, maximum=MAX_SEED),
                          parallel_runs=count(minimum=1)),
    # What it saves
    "save_models": _setting(["boolean", "null"]), "save_dataset": flag(),
    "checkpoint": CHECKPOINT, "checkpoint_every_steps": count(), "num_checkpoints": count(),
    "timestamp_experiment": flag(),
    "experiment_stamp_format": {"enum": [EXPERIMENT_STAMP_FORMAT, LEGACY_EXPERIMENT_STAMP_FORMAT]},
    # What it records and scores
    "telemetry": _block(
        "Recorded metrics.", metrics={"type": ["array", "string", "null"]},
        sinks=_setting(["object", "null"], "Package destinations for the run's records, by instance name.",
                       additionalProperties=SINK_INSTANCE),
        system_interval=number(minimum=0), monitors=_block(enabled=flag(), disabled=items(type="string"), removed=items(type="string"))),
    "monitors": OPEN,
    "objective": _block("The score of a run or sweep trial.", component=text(), params=OPEN),
    "tuning": _block("A hyperparameter sweep.", component=text(), metric=text(),
                     direction={"enum": ["minimize", "maximize", None]}, options=OPEN),
    "no_plot": flag(), "plots": {"type": ["object", "array", "null"]}, "plot_overrides": OPEN, "plot_style": text(),
    # How it runs
    "run_in_parallel": flag(), "one_job_per_method": flag(), "recover": flag(),
    "trainer": TRAINER, "precision": {"type": ["string", "integer", "null"]},
    "resources": RESOURCES, "partition": text(), "consolidate": _setting(["boolean", "null"]), "python": text(),
    # Launch switches, normally given on the command line
    "dry_run": flag(), "plot_only": flag(), "remake": flag(), "wipe": flag(), "use_cache": flag(),
    "dash": flag(), "dash_only": flag(),
}

# Keys the launcher and schedulers pass to the processes they start. They are not part of
# the language: a config file that sets one is in error.
LAUNCHER_PREFIXES = ("theta_", "variability_")
LAUNCHER_KEYS = frozenset({"resume", "resume_from", "study_continuation", "backend"})

METHOD = {
    "enabled": flag("false leaves the method out of the launch."),
    "name": text("The method's result folder. The method's key by default."),
    "agent": SELECTION, "model": SELECTION, "data_module": SELECTION, "monitors": OPEN,
    "tune": _setting(["object", "null"], "Search ranges by target, such as agent.gamma."),
    "from_study": text("Use the best parameters an earlier sweep recorded."),
    "base": text("The group's method profile this method extends."), "template": text(),
    "backend": text(), "python": text("The interpreter that trains this method."),
    "display_name": text(), "label": text(), "color": text(), "style": {"type": ["string", "object", "null"]},
    "marker": text(), "linestyle": text(),
}

# Training settings a method sets for the core's own (Lightning) runner, which reads them at
# the top of a run's config. Other runners take only what their algorithm and model declare.
TRAINING = {
    "lr": number(exclusiveMinimum=0), "batch_size": count(minimum=1), "epochs": count(minimum=1),
    "eval_every_n_epochs": count(), "weight_decay": number(minimum=0),
}

# Why a setting that looks plausible is not in the language, and what to write instead.
MISPLACED = {
    "experiment": "The file lacks the '# @package _global_' first line, so its settings do not reach the launch.",
    "agent": "Select the algorithm in methods.<name>.agent.",
    "model": "Select the model in methods.<name>.model.",
    "params": "Put settings shared by every method in methods.params.",
    "paradigms": "Set 'paradigm: <name>' instead of loading the paradigm's file in 'defaults'.",
    "eval_freq": "Use eval_freq_steps.",
    **{key: f"Set {key} in methods.<name>." for key in TRAINING if key not in EXPERIMENT},
    **{key: "An algorithm's component declares its own runner." for key in REMOVED_SELECTORS},
}


def object_schema(properties):
    return {"type": "object", "additionalProperties": False, "properties": properties}


def is_launcher_key(key) -> bool:
    return key in LAUNCHER_KEYS or str(key).startswith(LAUNCHER_PREFIXES)
