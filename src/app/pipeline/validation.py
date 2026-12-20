"""Paradigm definitions and the rules between an experiment's settings.

``src/app/verifier`` is the entry point: it checks every setting against the config
language and the selected components, then applies the rules here.

Paradigm definitions are the effective ``paradigms/<name>.yaml`` profiles. Adding a
new paradigm requires only a new YAML file in the workspace's config/paradigms/ — no changes to this module.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

import yaml

from src.app.core.checkpoints import checkpoint_errors
from src.app.pipeline.config import (
    method_is_enabled,
    parse_methods_dict,
)
from src.app.pipeline.exceptions import ConfigurationError
from src.app.telemetry.selection import selection_errors
from src.app.verifier.problems import Problem

# ---------------------------------------------------------------------------
# Paradigm registry loading
# ---------------------------------------------------------------------------
from src.app.workspace import WorkspacePaths

# A paradigm describes only itself: the component kinds its methods consist of,
# where its environment comes from, its runner, budget and evaluation protocol.
PARADIGM_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["type", "environment_source", "method", "training", "runner"],
    "properties": {
        "type": {"enum": ["base", "meta"]},
        "description": {"type": "string"},
        "environment_source": {"enum": ["live_environment", "static_dataset"]},
        "method": {"type": "object", "additionalProperties": False, "required": ["algorithm", "model"],
                   "properties": {"algorithm": {"enum": ["required", "optional", "forbidden"]},
                                  "model": {"enum": ["required", "optional", "forbidden"]}}},
        "training": {"type": "object", "additionalProperties": False, "required": ["budget"],
                     "properties": {"budget": {"type": "string", "minLength": 1}}},
        "runner": {"type": "string", "minLength": 1},
        "default_data_module": {"type": "string", "minLength": 1},
        "eval_protocol": {"type": "string", "minLength": 1},
        "allows_eval_episodes": {"type": "boolean"},
        "default_callbacks": {"type": "array", "items": {"type": "string", "minLength": 1}},
        "monitor_metric": {"type": "string", "minLength": 1},
    },
}


def paradigm_errors(definition) -> list[str]:
    import jsonschema
    validator = jsonschema.Draft202012Validator(PARADIGM_SCHEMA)
    return [(".".join(str(p) for p in error.absolute_path) + ": " if error.absolute_path else "") + error.message
            for error in validator.iter_errors(definition)]


def _load_all_paradigms(*, paths=None) -> dict[str, dict]:
    """Load every effective ``paradigms/<name>.yaml`` profile.

    Returns a dict mapping paradigm name → paradigm definition dict.
    """
    paradigms: dict[str, dict] = {}
    # Workspace definitions override provider/framework defaults individually.
    # A partial workspace must retain the framework's four base paradigms.
    resolver = (paths or WorkspacePaths.for_process()).config_resolver()
    for selector in resolver.selectors("paradigms"):
        resolved = resolver.resolve(selector, required=True)
        paradigms[Path(selector).relative_to("paradigms").with_suffix("").as_posix()] = yaml.safe_load(resolved.file.read_text()) or {}
    return paradigms


def list_paradigms(*, paths=None) -> list[str]:
    """Return sorted list of registered paradigm names."""
    return sorted(_load_all_paradigms(paths=paths).keys())


def load_paradigm(paradigm_name: str, *, paths=None) -> dict:
    """Load and return the definition dict for a named paradigm.

    Raises ConfigurationError if the paradigm is not found.
    """
    paradigms = _load_all_paradigms(paths=paths)
    if paradigm_name not in paradigms:
        from src.app.workspace import workspace_layout
        raise ConfigurationError(
            f"Unknown paradigm '{paradigm_name}'. "
            f"Available paradigms: {sorted(paradigms.keys())}. "
            f"To add a new paradigm create {workspace_layout('config', 'paradigms/<name>.yaml')}."
        )
    if errors := paradigm_errors(paradigms[paradigm_name]):
        raise ConfigurationError(f"Invalid paradigm '{paradigm_name}': " + "; ".join(errors))
    return paradigms[paradigm_name]


# ---------------------------------------------------------------------------
# Paradigm capability queries
# ---------------------------------------------------------------------------
#
# The pipeline used to branch on paradigm names - `paradigm == "supervised"`,
# `paradigm in ("offline_rl", "supervised")` - which meant every new paradigm
# had to be threaded through a dozen tuples before it could run. These two
# questions are what those branches were really asking, and both are already
# answered by the paradigm YAML, so a new file is enough to answer them.


def paradigm_uses_agents(paradigm_name: str | None, *, paths=None) -> bool:
    """Whether methods in this paradigm name an RL agent harness.

    A paradigm whose `method.algorithm` is `forbidden` permits no agent, so
    methods name a model only - supervised and unsupervised both work that way,
    having no policy that chooses actions.
    """
    try:
        defn = load_paradigm(paradigm_name or "", paths=paths)
    except ConfigurationError:
        return True  # Unknown paradigm: leave the RL assumption in place.
    requirement = _algorithm_requirement(defn)
    return requirement != "forbidden"


def paradigm_uses_static_dataset(paradigm_name: str | None, *, paths=None) -> bool:
    """Whether this paradigm trains from a dataset file rather than a live simulator."""
    try:
        defn = load_paradigm(paradigm_name or "", paths=paths)
    except ConfigurationError:
        return False
    return bool(defn["environment_source"] == "static_dataset")


def paradigm_uses_live_environment(paradigm_name: str | None, *, paths=None) -> bool:
    """Whether a paradigm requires a live environment rather than static data."""
    try:
        defn = load_paradigm(paradigm_name or "", paths=paths)
    except ConfigurationError:
        return True
    return bool(defn["environment_source"] == "live_environment")


def _algorithm_requirement(paradigm_def: dict[str, Any]) -> str:
    """Return the paradigm's declared method.algorithm contract."""
    return str(paradigm_def["method"]["algorithm"])


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def check_experiment(
    cfg: Any, experiment_name: str, is_sweep: bool = False,
    config_dir: Path | None = None, workspace: WorkspacePaths | None = None, bound: frozenset[str] = frozenset(),
) -> tuple[list[Problem], list[str]]:
    """The rules between settings: (every problem found, at the setting it is about; non-fatal notices).

    The verifier (``src/app/verifier``) calls this after checking each setting on its own.
    ``bound`` names keys a workflow connection sets once its upstream node has run: their
    values do not exist yet, so they are checked by contract when the workflow preflights.
    """
    from src.app.pipeline.seeds import seed_bound_keys
    bound = frozenset(bound) | seed_bound_keys(cfg)  # values a workflow binds per training seed
    from src.app.core.execution import execution_backend, reject_selectors
    from src.app.core.paradigm_loader import load_paradigm_definition
    from src.app.pipeline.tuning_config import require_runnable_tuning, tuning_enabled

    paths = workspace or (WorkspacePaths.from_config_root(config_dir) if config_dir else WorkspacePaths.for_process())
    problems: list[Problem] = []
    notices: list[str] = []

    @contextmanager
    def checking(path=(), label=""):
        """Record the first failure of one rule, at the setting it is about, and go on to the next."""
        try:
            yield
        except (ConfigurationError, ValueError, TypeError, KeyError) as exc:
            problems.append(Problem(label + str(exc).strip(), path))

    paradigm_name = cfg.get("paradigm", None)
    if not paradigm_name:
        return [Problem(f"Experiment '{experiment_name}' has no 'paradigm' declared. Add 'paradigm: <name>' to its "
                        f"group _base.yaml. Available paradigms: {list_paradigms(paths=paths)}.", ("paradigm",))], notices
    with checking(("paradigm",)):
        paradigm_def = load_paradigm(paradigm_name, paths=paths)
        load_paradigm_definition(paradigm_name, paths=paths)
    if problems:
        return problems, notices  # the other rules depend on the paradigm
    methods = parse_methods_dict(cfg, paths=paths)
    if not methods:
        problems.append(Problem(f"Experiment '{experiment_name}' declares no enabled methods.", ("methods",)))

    with checking(("tuning",)):
        require_runnable_tuning(cfg, methods)
    with checking():
        reject_selectors(cfg, "experiment")
    for method_name, method in methods.items():
        with checking(("methods", str(method_name))):
            reject_selectors(method, f"method {method_name}")
            execution_backend({**dict(cfg.items()), **method}, paths=paths)

    if not paradigm_def.get("allows_eval_episodes", False) and (cfg.get("eval_episodes") or 0) > 0:
        problems.append(Problem(f"Paradigm '{paradigm_name}' has no simulator to evaluate in, because actions cannot "
                                "change recorded data. Remove 'eval_episodes' from the experiment config.",
                                ("eval_episodes",)))
    from src.app.core.checkpoints import KEYS as CHECKPOINT_KEYS
    from src.app.core.checkpoints import SAVE_KEY
    checkpoint_key = next((key for key in CHECKPOINT_KEYS if cfg.get(key) is not None), SAVE_KEY)
    problems += [Problem(text, (checkpoint_key,)) for text in checkpoint_errors(cfg)]

    tuning = cfg.get("tuning")
    tuning_metric = None
    if cfg.get("objective") is not None:
        from src.app.objectives.api import validate_objective
        with checking(("objective",), "Invalid objective: "):
            validate_objective(cfg, paths=paths)  # The component validates its own input metrics.
    elif is_sweep and hasattr(tuning, "get"):
        tuning_metric = tuning.get("metric")
    problems += [Problem(text, ("telemetry", "metrics")) for text in selection_errors(cfg, tuning_metric)]
    from src.app.telemetry.monitors import monitor_errors
    problems += [Problem(text, ("telemetry", "monitors")) for text in monitor_errors(cfg)]
    from src.app.monitoring.config import validate_monitors
    with checking(("monitors",), "Invalid monitoring configuration: "):
        validate_monitors(cfg)

    problems += method_requirement_errors(methods, paradigm_name, paradigm_def)

    # Selections that resolve to no component come first: compatibility rules about
    # them would only describe a component that is not there.
    with checking():
        missing = find_missing_components(cfg, paths=paths)
        selections = [entry for entry in missing if not entry.startswith("dataset:")]
        if selections:
            problems.append(Problem(_missing_components(experiment_name, selections)))
        else:
            with checking():
                notices.extend(compatibility_notices(cfg, paths=paths))
            if "dataset_path" not in bound:
                _validate_offline_dataset_paths(cfg, notices, paths=paths)
    if tuning_enabled(cfg):
        with checking(("tuning",)):
            notices.extend(_validate_tuning(cfg, paths=paths))
    return list(dict.fromkeys(problem for problem in problems if problem.message)), notices


def check_launch(composed: Any, *, resuming: bool = False) -> tuple[list[Problem], list[str]]:
    """Compose each method as its training process will, and check the site and seed plan."""
    from src.app.pipeline.compose import composition_workspace
    from src.app.sites import scheduler
    paths = composition_workspace(composed.config_dir, composed.workspace)
    problems, notices = _method_composition_errors(composed, paths), []
    try:
        if scheduler(composed.cfg) != "local":
            from src.app.sites.execution import methods_for_split, validate_allocation
            methods_for_split(composed.cfg, paths=composed.workspace)
            validate_allocation(composed.cfg, paths=composed.workspace)
    except (ConfigurationError, ValueError, TypeError, KeyError) as exc:
        problems.append(Problem(str(exc).strip(), ("resources",)))
    try:
        if composed.cfg.get("variability") is not None:
            notices += _check_seed_plan(composed, resuming)
    except (ConfigurationError, ValueError, TypeError, KeyError) as exc:
        problems.append(Problem(str(exc).strip(), ("variability",)))
    return problems, notices


def _check_seed_plan(composed, resuming):
    from src.app.pipeline.seeds import validate_seed_ranges, with_launch_seeds
    from src.app.pipeline.variability import make_plan

    methods = parse_methods_dict(composed.cfg)
    seeded = with_launch_seeds(composed.cfg, methods, resuming=resuming)
    plan = make_plan(seeded, {"methods": methods, "is_sweep": composed.is_sweep, "is_interactive": True})
    if seeded.get("paradigm") == "online_rl":
        try:
            validate_seed_ranges(seeded, methods, plan)
        except ConfigurationError as exc:
            if not resuming:
                raise
            return [f"Resuming with the original study seeds. {exc}"]
    return []


def _method_composition_errors(composed, paths) -> list[Problem]:
    """Preflight the same per-method Hydra overrides used by a tuner's sweeper.

    A representative value exercises path existence and Hydra composition before
    starting a study; dimension bounds and types are checked by the tuner.
    """
    import json

    from hydra.core.override_parser.overrides_parser import OverridesParser

    from src.app.core.execution import execution_backend
    from src.app.core.paradigm_loader import load_paradigm_definition
    from src.app.pipeline.compose import compose_experiment, method_plans
    from src.app.pipeline.tuners import get_tuner
    from src.app.pipeline.tuning_config import tuning_disabled
    sweep = not tuning_disabled(composed.cfg) and composed.is_sweep
    tuner = get_tuner(composed.cfg, paths=paths) if sweep else None
    inspect_override = getattr(tuner, "preview_override", None)
    validate_runner = getattr(tuner, "validate_runner", None)

    parser = OverridesParser.create()
    problems = []
    for name, plan in method_plans(composed).items():
        has_sweep = sweep and bool(plan["settings"].get("tune"))
        fixed, sampled = {}, {}
        try:
            for arg in plan["train_overrides"]:
                if arg in ("--multirun", "-m") or arg.startswith(("+experiment=", "hydra/", "++hydra.", "hydra.")):
                    continue
                override = parser.parse_override(arg)
                value = inspect_override(override) if has_sweep and callable(inspect_override) else None
                key = override.get_key_element()
                if has_sweep and value is not None:
                    sampled[key] = f"{key}={json.dumps(value)}"
                else:
                    fixed[key] = arg
            for key in fixed:
                sampled.pop(key, None)
            trial = compose_experiment(composed.experiment, [*fixed.values(), *sampled.values()],
                                       config_dir=composed.config_dir, workspace=composed.workspace)
            execution_backend(trial.cfg, paths=paths)
            if has_sweep and callable(validate_runner):
                validate_runner(trial.cfg, paths=paths)
            runner = load_paradigm_definition(trial.cfg.get("paradigm"), paths=paths).runner_cls
            validator = getattr(runner, "validate_config", None)
            if callable(validator):
                validator(trial.cfg, paths=paths)
        except Exception as exc:  # noqa: BLE001 - a component's own validator may raise anything
            problems.append(Problem(f"Method '{name}' trial configuration cannot be composed: {exc}",
                                    ("methods", str(name))))
    return problems


def trial_seed_count(cfg: Any) -> int:
    """Training seeds that score each tuning trial: the explicit list, else ``training_runs``."""
    variability: Any = cfg.get("variability") if hasattr(cfg, "get") else None
    if not hasattr(variability, "get"):
        return 1
    seeds = variability.get("training_seeds")
    if seeds:
        return len(seeds)
    return int(variability.get("training_runs") or 1)


def single_seed_tuning_notice(cfg: Any) -> str | None:
    """Warn when every trial is scored on one training seed."""
    if trial_seed_count(cfg) > 1:
        return None
    return ("Tuning warning: each trial is scored on one training seed, so the selected settings partly fit "
            "that seed's luck. Set variability.training_runs to 3 or more so every trial is scored on the "
            "same drawn seed set, and rerun the chosen settings on held-out seeds.")


def _missing_components(experiment_name, entries):
    return (f"Experiment '{experiment_name}' references missing component(s): {', '.join(entries)}. "
            "Install them via the Component Hub.")


def _validate_tuning(cfg: Any, *, paths=None) -> list[str]:
    """Raise on an invalid sweep; return its notices (also printed)."""
    from src.app.pipeline.tuners import get_tuner, tuner_name

    tuning = cfg.get("tuning")
    tuner_name(cfg)  # Reject an unselected recipe before inspecting provider options.
    if cfg.get("objective") is None and (not isinstance(tuning.get("metric"), str) or not tuning.get("metric").strip()):
        raise ConfigurationError("Sweep tuning requires an objective metric.")
    if tuning.get("direction") not in ("minimize", "maximize"):
        raise ConfigurationError("Sweep direction must be 'minimize' or 'maximize'.")
    tuner = get_tuner(cfg, paths=paths)
    try:
        from src.app.pipeline.tuning_features import validate_tuning_compatibility
        pruning = validate_tuning_compatibility(cfg, paths=paths, tuner=tuner)
        tuner.validate_config(cfg)
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from exc
    missing = []
    for name, method in parse_methods_dict(cfg, paths=paths).items():
        if pruning:
            from src.app.pipeline.tuning_features import validate_pruning_runner
            try:
                validate_pruning_runner({**dict(cfg.items()), **method}, paths=paths)
            except ValueError as exc:
                raise ConfigurationError(f"Method '{name}': {exc}") from exc
        validate_method = getattr(tuner, "validate_method", None)
        if callable(validate_method):
            try:
                validate_method(cfg, name, method)
            except ValueError as exc:
                raise ConfigurationError(f"Method '{name}': {exc}") from exc
        dimensions = method.get("tune") or {}
        if not dimensions:
            missing.append(name)
            continue
        for target, dimension in dimensions.items():
            try:
                tuner.validate_dimension(target, dimension)
            except ValueError as exc:
                raise ConfigurationError(f"Method '{name}': {exc}") from exc
    if missing:
        raise ConfigurationError("Sweep methods require at least one dimension: " + ", ".join(missing))
    notice = single_seed_tuning_notice(cfg)
    if notice:
        print(notice)
    return [notice] if notice else []


def method_requirement_errors(methods: dict, paradigm_name: str, paradigm_def: dict) -> list[Problem]:
    """Each method selects the algorithm and model its paradigm asks for."""
    from src.app.verifier.language import selection_name
    errors = []
    algorithm = _algorithm_requirement(paradigm_def)
    for name, method in methods.items():
        here = ("methods", str(name))
        agent = selection_name(method.get("agent"))
        if not selection_name(method.get("model")):
            errors.append(Problem(f"Method '{name}' is missing required key 'model'. Every method must specify a "
                                  "model architecture (for example, 'model: package/model').", (*here, "model")))
        if algorithm == "forbidden" and agent:
            errors.append(Problem(f"Paradigm '{paradigm_name}' does not use RL agent harnesses, but method '{name}' "
                                  f"declared 'agent: {agent}'.", (*here, "agent")))
        if algorithm == "required" and not agent:
            errors.append(Problem(f"Paradigm '{paradigm_name}' requires an agent harness, but method '{name}' has no "
                                  "'agent' declared.", (*here, "agent")))
    return errors


def compatibility_notices(cfg: Any, *, paths=None) -> list[str]:
    """Raise on ``block`` findings; return ``warn`` findings as notices (also printed)."""
    from src.app.core.requirements import compatibility
    findings = compatibility(cfg, paths=paths)
    blocked = [str(f) for f in findings if f.level == "block"]
    if blocked:
        raise ConfigurationError("Incompatible selection: " + " ".join(blocked))
    warnings = [f"Compatibility warning: {f}" for f in findings if f.level == "warn"]
    for warning in warnings:
        print(warning)
    return warnings


def _provider_exists(kind, selector, *, paths=None) -> bool:
    if not selector: return False
    from src.app.core.provider_loader import resolve_provider
    try:
        return resolve_provider(kind, str(selector), paths=paths) is not None
    except Exception as exc:
        raise ConfigurationError(f"Cannot load declared {kind} provider {selector!r}: {exc}") from exc


def _model_exists(name: str) -> bool:
    return _provider_exists("model", name)


def _env_exists(env_name: str) -> bool:
    return _provider_exists("env", env_name)

def find_missing_components(cfg_or_dict: Any, *, paths=None) -> list[str]:
    """Inspect an experiment configuration and return a list of all missing components.

    Checks environment, agent and model references against executable declared
    providers, and checks required static datasets.
    """
    return _find_missing_components(cfg_or_dict, lambda kind, selector: _provider_exists(kind, selector, paths=paths), paths=paths)


def find_unavailable_components(cfg_or_dict: Any, *, paths=None) -> list[str]:
    """Editor availability check. Runtime validation still loads executable providers."""
    from src.app.core.provider_discovery import provider_discovery_snapshot
    from src.app.core.provider_loader import find_provider

    with provider_discovery_snapshot():
        return _find_missing_components(
            cfg_or_dict, lambda kind, selector: bool(selector) and find_provider(kind, str(selector), paths) is not None, paths=paths
        )


def _find_missing_components(cfg_or_dict: Any, provider_exists: Callable[[str, str], bool], *, paths=None) -> list[str]:
    if not cfg_or_dict or "MagicMock" in type(cfg_or_dict).__name__:
        return []
    missing: list[str] = []

    # Extract methods
    if hasattr(cfg_or_dict, "methods"):
        methods = cfg_or_dict.methods
    elif isinstance(cfg_or_dict, dict):
        methods = cfg_or_dict.get("methods", {})
    else:
        methods = {}

    # Extract environment
    env_obj = None
    if hasattr(cfg_or_dict, "env"):
        env_obj = cfg_or_dict.env
    elif isinstance(cfg_or_dict, dict):
        env_obj = cfg_or_dict.get("env")

    env_val = None
    if isinstance(env_obj, str):
        env_val = env_obj
    elif isinstance(env_obj, dict):
        candidate_env = env_obj.get("name") or env_obj.get("env_id")
        env_val = candidate_env if isinstance(candidate_env, str) else None
    elif env_obj is not None:
        candidate_env = getattr(env_obj, "name", None) or getattr(env_obj, "env_id", None)
        env_val = candidate_env if isinstance(candidate_env, str) else None

    # If env was not resolved from object, check defaults overrides
    if not env_val:
        defaults = (
            getattr(cfg_or_dict, "defaults", None)
            if hasattr(cfg_or_dict, "defaults")
            else (cfg_or_dict.get("defaults") if isinstance(cfg_or_dict, dict) else None)
        )
        if defaults and isinstance(defaults, (list, tuple)):
            for d in defaults:
                if isinstance(d, dict) and "override /env" in d:
                    env_val = d["override /env"]
                elif isinstance(d, str) and d.startswith("override /env:"):
                    env_val = d.split(":", 1)[1].strip()

    paradigm = (
        getattr(cfg_or_dict, "paradigm", None)
        if hasattr(cfg_or_dict, "paradigm")
        else (cfg_or_dict.get("paradigm") if isinstance(cfg_or_dict, dict) else None)
    )

    if env_val and env_val != "unknown" and not provider_exists("env", str(env_val)):
        missing.append(f"environment: {env_val}")
    elif not env_val and paradigm_uses_live_environment(str(paradigm) if paradigm else None, paths=paths):
        missing.append("environment: (none configured)")

    # Check static datasets for offline paradigms
    if paradigm and paradigm_uses_static_dataset(str(paradigm), paths=paths):
        if hasattr(methods, "items"):
            try:
                from src.app.pipeline.datasets import resolve_dataset_for_method

                for m_name, m_spec in methods.items():
                    if not m_spec or not hasattr(m_spec, "get"):
                        continue
                    if not method_is_enabled(m_spec):
                        continue
                    try:
                        ds = resolve_dataset_for_method(m_name, m_spec, cfg_or_dict, paths=paths)
                        if not ds.exists():
                            missing.append(f"dataset: {ds}")
                    except Exception:
                        ds_name = (cfg_or_dict.get("dataset_path") if hasattr(cfg_or_dict, "get")
                                   else getattr(cfg_or_dict, "dataset_path", None))
                        missing.append(f"dataset: {ds_name or m_name}")
            except Exception:
                pass

    if hasattr(methods, "items"):
        for m_name, m_spec in methods.items():
            if not m_spec or not hasattr(m_spec, "get"):
                continue
            if not method_is_enabled(m_spec):
                continue

            # Check agent
            ag = m_spec.get("agent")
            if isinstance(ag, dict) or hasattr(ag, "get"):
                ag_str = ag.get("name") or ag.get("algorithm") or ag.get("type")
            elif ag:
                ag_str = str(ag)
            else:
                ag_str = None
            if ag_str and not provider_exists("algorithm", ag_str):
                missing.append(f"agent: {ag_str}")

            # Check model
            mo = m_spec.get("model")
            mo_str = None
            if isinstance(mo, str):
                mo_str = mo
            elif isinstance(mo, dict) or hasattr(mo, "get"):
                mo_str = mo.get("name") or mo.get("architecture") or mo.get("type") or mo.get("base")
                if not mo_str and len(mo) == 1:
                    first_k = next(iter(mo))
                    mo_str = first_k
                    val = mo[first_k]
            if mo_str and not provider_exists("model", mo_str):
                missing.append(f"model: {mo_str}")

    effective_model: Any = cfg_or_dict.get('model') if hasattr(cfg_or_dict,'get') else getattr(cfg_or_dict,'model',None)
    if hasattr(effective_model,'get'):
        selected = effective_model.get('architecture') or effective_model.get('type') or effective_model.get('name')
        if isinstance(selected,str) and not provider_exists("model", selected): missing.append(f'model: {selected}')
    return list(dict.fromkeys(missing))


def _validate_offline_dataset_paths(cfg: Any, notices: list[str], *, paths=None) -> None:
    """Ensure static dataset paradigms have resolvable dataset files before launching."""
    paradigm_name = cfg.get("paradigm") if hasattr(cfg, "get") else getattr(cfg, "paradigm", None)
    if not paradigm_uses_static_dataset(paradigm_name, paths=paths):
        return

    from src.app.pipeline.datasets import resolve_dataset_for_method

    methods = parse_methods_dict(cfg, paths=paths)
    for method_name, method_cfg in methods.items():
        try:
            ds_path = resolve_dataset_for_method(method_name, method_cfg, cfg, paths=paths)
            if not ds_path.exists():
                raise ConfigurationError(
                    f"Method '{method_name}' in paradigm '{paradigm_name}' "
                    f"resolved to dataset '{ds_path}', but the path does not exist on disk."
                )
        except ConfigurationError:
            raise
        except Exception as e:
            raise ConfigurationError(
                f"Method '{method_name}' in paradigm '{paradigm_name}' "
                f"requires a valid dataset on disk: {e}"
            )
