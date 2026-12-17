from pathlib import Path
from typing import Any, cast

import yaml
from src.app.workspace import WorkspacePaths


def normalize_agent_name(agent_config: str) -> str:
    """Convert hierarchical agent config paths and dataset IDs to filesystem-safe and Hydra-safe names.
    e.g. 'offline_custom/human_variant' -> 'offline_custom_human_variant'
         'ex132(w)' -> 'ex132_w'
    This must match agent.name as set in the Hydra overrides."""
    return agent_config.replace("/", "_").replace("(", "_").replace(")", "").replace("__", "_").rstrip("_")


def method_result_dir(method_name: str, settings) -> str:
    """The folder a method's results use inside its experiment folder."""
    return str(settings.get("name") or normalize_agent_name(method_name)).replace("/", "_")


def site_method_dir(cfg, *, paths=None) -> str | None:
    """The method folder a one-job-per-method launch's job owns in the launch's shared result folder.

    None for any other run, which owns its whole result folder.
    """
    name = cfg.get("theta_site_method")
    if name is None:
        return None
    return method_result_dir(name, parse_methods_dict(cfg, paths=paths)[name])


def parse_method_list(val):
    """Parse a method list from Hydra config.
    Hydra/YAML returns a Python list for `[a, b]` syntax but a string for `"a, b"` syntax.
    This function handles both forms."""
    if not val:
        return []
    if isinstance(val, (list, tuple)):
        return list(val)
    if hasattr(val, "__iter__") and not isinstance(val, str):
        return list(val)
    return [item.strip() for item in str(val).split(",") if item.strip()]


def _config_to_dict(cfg: Any) -> dict[str, Any]:
    """Resolve a DictConfig into a plain dict (OmegaConf types its result as a broad union)."""
    from omegaconf import OmegaConf

    return cast(dict[str, Any], OmegaConf.to_container(cfg, resolve=True))


_RESERVED_METHOD_KEYS = {
    "params",
    "_params_",
    "defaults",
    "_defaults_",
    "shared",
    "_shared_",
    "common",
    "_common_",
    "common_params",
}


_KNOWN_ALGORITHMS: set[str] = set()
_KNOWN_MODELS: set[str] = set()


def _declared_selectors(kind, group, paths=None):
    from src.app.core.provider_catalog import get_catalog
    catalog = get_catalog(paths)
    values = {selector for p in catalog.packages for c in p.capabilities if c.kind==kind for selector in (c.id,*c.aliases)}
    prefix=group+'/'
    values.update(dest.removeprefix(prefix).rsplit('.',1)[0] for p in catalog.packages
                  for dest in p.manifest.get('payload',{}).get('configs',{}) if dest.startswith(prefix))
    return values


def get_known_algorithms(paths=None) -> set[str]:
    return _declared_selectors('algorithm','agent', paths)


def get_known_models(paths=None) -> set[str]:
    return _declared_selectors('model','model', paths)


_MODEL_KEYS = {
    "architecture",
    "hidden_sizes",
    "activation",
}


def recorded_best_params(reference: str, method_name: str, group: str | None = None, *, paths=None) -> dict:
    """The winning parameters a previous experiment recorded in the workspace results.

    ``reference`` names an experiment's results, ``<group>/<experiment>`` or, within the
    current group, ``<experiment>``; it may end with the method. The parameters are the
    ``best_params.yaml`` a tuning run records in that method's checkpoint folder.
    """
    from src.app.workspace import WorkspacePaths
    paths = paths or WorkspacePaths.for_process()
    root = paths.results / "checkpoints"
    prefixes = [reference] + ([f"{group}/{reference}"] if group and "/" not in reference else [])
    candidates = [root / prefix / method / "best_params.yaml"
                  for prefix in prefixes for method in dict.fromkeys((method_name, normalize_agent_name(method_name)))]
    candidates += [root / prefix / "best_params.yaml" for prefix in prefixes]
    for candidate in candidates:
        if candidate.resolve().is_relative_to(root.resolve()) and candidate.is_file():
            data = yaml.safe_load(candidate.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"Method {method_name!r}: {candidate} does not hold a parameter mapping")
            return data
    raise ValueError(f"Method {method_name!r}: from_study {reference!r} names no recorded parameters "
                     f"(looked for best_params.yaml under {root})")


def deep_merge(base: dict, override: dict) -> dict:
    """Deep merge two dictionaries, with override taking precedence."""
    if not isinstance(base, dict):
        base = {}
    if not isinstance(override, dict):
        return base
    result = dict(base)
    for k, v in override.items():
        if k == "data_module" and k in result:
            from src.app.core.data_loaders import merge_loader_selection
            result[k] = merge_loader_selection(result[k], v)
        elif k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = deep_merge(result[k], v)
        else:
            result[k] = v
    return result


def find_group_method_config(method_name: str, group: str | None = None, *, paths=None) -> dict:
    """Find and load a group-level method config YAML file.

    Location:
        the effective experiment/<group>/methods/<method_name>.yaml profile
    """
    if not group or group == "ungrouped":
        return {}

    clean_name = normalize_agent_name(method_name)
    paths = paths or WorkspacePaths.for_process()
    candidates = [
        paths.resolve_config(f"experiment/{group}/methods/{clean_name}.yaml"),
    ]
    if method_name != clean_name:
        candidates.append(paths.resolve_config(f"experiment/{group}/methods/{method_name}.yaml"))

    for path in candidates:
        if path.is_file():
            try:
                with open(path, encoding="utf-8") as f:
                    data = yaml.safe_load(f)
                    if isinstance(data, dict):
                        return data
            except Exception as e:
                import logging

                logging.getLogger("theta.pipeline").warning("Failed to load method YAML %s: %s", path, e)
    return {}


def _extract_name_and_subparams(
    val,
    name_keys=("name", "algorithm", "type", "algo", "architecture", "base"),
    known_names=None,
    paths=None,
):
    """Extract string identifier and subparameters from a string or dict value.

    Supports:
      1. String value: 'package/algorithm' -> ('package/algorithm', {})
      2. Dict with explicit name key: {'name': 'package/algorithm', 'lr': 3e-4} -> ('package/algorithm', {'lr': 3e-4})
      3. Dict with algorithm/model as key: {'my_model': {...}} -> ('my_model', {...})
      4. Nested module dict: {'custom_module': {'setting': 0.03}} -> ('custom_module', {...})
    """
    if isinstance(val, dict):
        for nk in name_keys:
            if nk in val and val[nk] is not None:
                ident = str(val[nk])
                subparams = {k: v for k, v in val.items() if k not in name_keys}
                return ident, subparams

        all_known = get_known_algorithms(paths) | get_known_models(paths)
        if known_names:
            all_known.update(known_names)

        matching_keys = [k for k in val if k in all_known]
        if len(matching_keys) == 1:
            k = matching_keys[0]
            sub = val[k]
            subparams = dict(sub) if isinstance(sub, dict) else ({} if sub is None else {"value": sub})
            for sib_k, sib_v in val.items():
                if sib_k != k:
                    subparams[sib_k] = sib_v
            return k, subparams

        if len(val) == 1:
            k = next(iter(val))
            sub = val[k]
            if isinstance(sub, dict):
                return k, dict(sub)
            elif sub is None:
                return k, {}

        return None, dict(val)

    elif isinstance(val, str):
        return val, {}

    return None, {}


def load_model_base_config(model_name: str, config_dir=None, *, paths=None) -> dict:
    """Load the base YAML configuration for a model architecture from its effective
    model/<model_name>.yaml profile or from the providing package's manifest.
    """
    if not model_name:
        return {}
    import json
    from pathlib import Path

    import yaml

    from src.app.workspace import WorkspacePaths
    paths = paths or (WorkspacePaths.for_process() if config_dir is None else WorkspacePaths.from_config_root(Path(config_dir).parent))
    from src.app.config_resolution import ConfigResolver
    resolver = ConfigResolver(paths, config_root=Path(config_dir).parent if config_dir else None)
    resolved = resolver.resolve(f"model/{model_name}.yaml")
    if resolved is None:
        matches = [selector for selector in resolver.selectors("model") if Path(selector).stem == model_name]
        if len(matches) > 1:
            raise ValueError(f"Ambiguous model profile {model_name}: {matches}")
        if matches:
            resolved = resolver.resolve(matches[0])
    target = resolved.file if resolved else paths.config / "model" / f"{model_name}.yaml"

    if target.exists():
        try:
            with open(target) as f:
                data = yaml.safe_load(f)
            if isinstance(data, dict):
                return dict(data)
        except Exception:
            pass

    from src.app.core.provider_catalog import get_catalog
    catalog = get_catalog(paths)
    selected = catalog.resolve("model", model_name) or catalog.resolve("model", model_name.rsplit("/", 1)[-1])
    if selected:
        package, cap = selected
        meta = package.manifest
        config = meta.get("config_path")
        if config:
            active = paths.config_file(config)
            packaged = package.root / meta.get("payload", {}).get("configs", {}).get(config, config)
            source = active if active.is_file() else packaged
            if source.is_file():
                data = yaml.safe_load(source.read_text())
                if isinstance(data, dict): return data
        if isinstance(meta.get("parameters"), dict): return dict(meta["parameters"])

    return {}


def method_is_enabled(method_cfg: Any) -> bool:
    """Whether a configured method participates in execution and preflight checks."""
    try:
        return method_cfg.get("enabled", True) is not False
    except Exception:
        return True


def select_site_method(cfg, name: str) -> None:
    """Keep shared settings and limit a scheduler child configuration to one method."""
    from omegaconf import open_dict
    from src.app.pipeline.exceptions import ConfigurationError

    methods = cfg.get("methods")
    if not hasattr(methods, "keys") or name in _RESERVED_METHOD_KEYS or name not in methods:
        raise ConfigurationError(f"Unknown scheduler method {name!r}.")
    with open_dict(methods):
        for key in list(methods):
            if key != name and key not in _RESERVED_METHOD_KEYS:
                del methods[key]


def parse_methods_dict(cfg, *, paths=None) -> dict[str, dict]:
    """Parse and normalize the structured methods: dict from Hydra config.

    Supports hierarchical parameter specification:
      1. Tier 2: Universal Experiment Method Parameters:
         - Top-level shared scalars/dicts in `methods.params` (e.g. epochs, gamma).
         - Hierarchically grouped agent-specific overrides (`params.agent.<component>`).
         - Hierarchically grouped model-specific overrides (`params.model.<component>`).
         - Direct algorithm/architecture blocks (`params.<component>`).
      2. Tier 3: Method-Level Declarations & Specific Overrides:
         - Declared inside `methods.<method_name>`.
         - Individual method configurations override shared parameters.
      3. Nested model parameters:
         - Preserved as declared for the model component to interpret or compose.

    Returns:
        dict[str, dict]: Normalized method_name -> method_config mapping.
    """
    from omegaconf import DictConfig, OmegaConf

    raw_methods = getattr(cfg, "methods", None) if not isinstance(cfg, dict) else cfg.get("methods")
    if raw_methods is None and hasattr(cfg, "get"):
        raw_methods = cfg.get("methods", None)

    if not raw_methods:
        return {}

    if isinstance(raw_methods, DictConfig):
        raw_methods_dict = _config_to_dict(raw_methods)
    elif hasattr(raw_methods, "items"):
        raw_methods_dict = dict(raw_methods)
    else:
        return {}

    # 1. Extract shared params from top-level config (e.g. cfg.params)
    top_params: dict[str, Any] = {}
    for top_key in ("params", "shared_params", "common_params"):
        val = getattr(cfg, top_key, None) if not isinstance(cfg, dict) else cfg.get(top_key)
        if val is None and hasattr(cfg, "get"):
            val = cfg.get(top_key, None)
        if val:
            if isinstance(val, DictConfig):
                val_dict = _config_to_dict(val)
            elif hasattr(val, "items"):
                val_dict = dict(val)
            else:
                val_dict = {}
            top_params = deep_merge(top_params, val_dict)

    # 2. Extract shared params from within methods dict (e.g. methods.params)
    method_level_params: dict[str, Any] = {}
    for res_key in _RESERVED_METHOD_KEYS:
        if res_key in raw_methods_dict:
            res_val = raw_methods_dict[res_key]
            if isinstance(res_val, DictConfig):
                res_dict = _config_to_dict(res_val)
            elif isinstance(res_val, dict):
                res_dict = dict(res_val)
            else:
                res_dict = {}
            method_level_params = deep_merge(method_level_params, res_dict)

    shared_params = deep_merge(top_params, method_level_params)

    # Parse shared agent and model blocks
    shared_agent = shared_params.get("agent", {})
    shared_model = shared_params.get("model", {})

    # Extract shared tuning search space
    shared_tune: dict[str, Any] = {}
    if isinstance(shared_params.get("tune"), dict):
        shared_tune = deep_merge(shared_tune, shared_params["tune"])

    # Extract universal global parameters (excluding agent, model, tune, and standalone algo/arch blocks)
    universal_global = {}
    known_algos = get_known_algorithms(paths) if paths is not None else get_known_algorithms()
    known_models = get_known_models(paths) if paths is not None else get_known_models()
    for k, v in shared_params.items():
        if k in ("agent", "model", "tune"):
            continue
        if k in known_algos or k in known_models:
            continue
        universal_global[k] = v

    # Extract default agent and model from shared params if present
    default_agent_algo, default_agent_sub = None, {}
    if isinstance(shared_agent, str):
        default_agent_algo = shared_agent
    elif isinstance(shared_agent, dict):
        if any(nk in shared_agent for nk in ("name", "algorithm", "type", "algo")):
            default_agent_algo, default_agent_sub = _extract_name_and_subparams(shared_agent, paths=paths)
        else:
            known_in_agent = [k for k in shared_agent if k in known_algos]
            if len(known_in_agent) == 1:
                default_agent_algo = known_in_agent[0]

    default_model_arch, default_model_sub = None, {}
    if isinstance(shared_model, str):
        default_model_arch = shared_model
    elif isinstance(shared_model, dict):
        if any(nk in shared_model for nk in ("name", "architecture", "type", "base")):
            default_model_arch, default_model_sub = _extract_name_and_subparams(shared_model, paths=paths)

    # Infer group for group-level method loading
    group = getattr(cfg, "group", None) if not isinstance(cfg, dict) else cfg.get("group")
    if not group or group == "ungrouped":
        exp_name = getattr(cfg, "experiment_name", None) if not isinstance(cfg, dict) else cfg.get("experiment_name")
        if exp_name and "/" in str(exp_name):
            group = str(exp_name).split("/")[0]
        else:
            exp_id = getattr(cfg, "experiment_id", None) if not isinstance(cfg, dict) else cfg.get("experiment_id")
            if exp_id and "/" in str(exp_id):
                group = str(exp_id).split("/")[0]
            else:
                env_cfg = getattr(cfg, "env", None) if not isinstance(cfg, dict) else cfg.get("env")
                if isinstance(env_cfg, dict) and env_cfg.get("name"):
                    group = env_cfg.get("name")
                elif hasattr(env_cfg, "name"):
                    group = getattr(env_cfg, "name")

    # 3. Build resolved method configurations
    result = {}
    for method_name, method_cfg in raw_methods_dict.items():
        if method_name in _RESERVED_METHOD_KEYS:
            continue

        if isinstance(method_cfg, DictConfig):
            m_dict = _config_to_dict(method_cfg)
        elif isinstance(method_cfg, dict):
            m_dict = dict(method_cfg)
        else:
            m_dict = {}

        # Look up reusable group method definition if available (supporting explicit base/template or method_name)
        base_name = m_dict.get("base") or m_dict.get("template") or method_name
        base_group_method = (find_group_method_config(base_name, group=group, paths=paths) if paths is not None
                             else find_group_method_config(base_name, group=group))
        if base_group_method:
            m_dict = deep_merge(base_group_method, m_dict)

        if not method_is_enabled(m_dict):
            continue
        # `enabled` is IDE metadata and must not be forwarded as a training parameter.
        m_dict.pop("enabled", None)

        # Resolve method's agent algo and subparams
        raw_m_agent = m_dict.get("agent", default_agent_algo)
        m_agent_algo, m_agent_sub = _extract_name_and_subparams(raw_m_agent, paths=paths)
        if not m_agent_algo and default_agent_algo:
            m_agent_algo = default_agent_algo

        # Resolve method's model arch and subparams
        raw_m_model = m_dict.get("model", default_model_arch)
        m_model_arch, m_model_sub = _extract_name_and_subparams(raw_m_model, paths=paths)
        if not m_model_arch and default_model_arch:
            m_model_arch = default_model_arch

        # Tier 2: Universal global parameters
        resolved_mcfg = dict(universal_global)
        if default_agent_algo and m_agent_algo != default_agent_algo:
            for key in ("lr", "learning_rate"):
                resolved_mcfg.pop(key, None)

        # Tier 2: Algorithm-specific overrides from params.agent.<algo> or params.<algo>
        agent_params = dict(default_agent_sub) if m_agent_algo == default_agent_algo else {}
        if m_agent_algo:
            if (
                isinstance(shared_agent, dict)
                and m_agent_algo in shared_agent
                and isinstance(shared_agent[m_agent_algo], dict)
            ):
                agent_params = deep_merge(agent_params, shared_agent[m_agent_algo])
            if m_agent_algo in shared_params and isinstance(shared_params[m_agent_algo], dict):
                agent_params = deep_merge(agent_params, shared_params[m_agent_algo])

        # Tier 2: Model-specific overrides from params.model.<arch> or params.<arch>
        model_params = dict(default_model_sub) if m_model_arch == default_model_arch else {}
        if m_model_arch:
            if (
                isinstance(shared_model, dict)
                and m_model_arch in shared_model
                and isinstance(shared_model[m_model_arch], dict)
            ):
                model_params = deep_merge(model_params, shared_model[m_model_arch])
            if m_model_arch in shared_params and isinstance(shared_params[m_model_arch], dict):
                model_params = deep_merge(model_params, shared_params[m_model_arch])

        # Tier 3: Apply method-level overrides
        agent_params = deep_merge(agent_params, m_agent_sub)
        model_params = deep_merge(model_params, m_model_sub)

        # Inherit the parameters an earlier experiment recorded in the results.
        study_ref = m_dict.get("from_study")
        if study_ref:
            resolved_mcfg["from_study"] = study_ref
            tuned_params = recorded_best_params(str(study_ref), method_name, group=group, paths=paths)
            print(f"  [Loaded Tuned Params] {method_name} from '{study_ref}': {tuned_params}")
            for pk, pv in tuned_params.items():
                if pk.startswith("agent."):
                    agent_params[pk[len("agent.") :]] = pv
                elif pk.startswith("model."):
                    model_params[pk[len("model.") :]] = pv
                elif pk in _MODEL_KEYS:
                    model_params[pk] = pv
                else:
                    agent_params[pk] = pv

        # Shared ranges follow the same component and parameter inheritance as
        # shared values. Component-qualified targets are stored by the editor
        # and reduced to Hydra paths only for the matching component.
        inherited_tune = {}
        for target, dimension in shared_tune.items():
            if not isinstance(target, str):
                continue
            parts = target.split(".")
            kind = parts[0] if len(parts) > 1 else "agent"
            path = parts[1:] if len(parts) > 1 else parts
            component_qualified = False
            if kind in ("agent", "model") and len(path) > 1:
                component = m_agent_algo if kind == "agent" else m_model_arch
                shared_components = shared_agent if kind == "agent" else shared_model
                if isinstance(shared_components, dict) and path[0] in shared_components:
                    if path[0] != component:
                        continue
                    component_qualified = True
                    path = path[1:]
                    target = kind + "." + ".".join(path)
            if kind == "agent" and not component_qualified and default_agent_algo and m_agent_algo != default_agent_algo:
                continue
            if kind == "model" and not component_qualified and default_model_arch and m_model_arch != default_model_arch:
                continue
            explicit = m_agent_sub if kind == "agent" else m_model_sub if kind == "model" else m_dict
            value = explicit
            for part in path:
                if not isinstance(value, dict) or part not in value:
                    value = None
                    break
                value = value[part]
            if kind != "config" and (value is not None or (len(path) == 1 and path[0] in m_dict)):
                continue
            inherited_tune[target] = dimension

        raw_tune = m_dict.get("tune") or {}
        combined_tune = dict(inherited_tune)
        if isinstance(raw_tune, dict):
            # A method's range replaces the shared dimension as a whole.
            combined_tune.update(raw_tune)
        if combined_tune:
            resolved_mcfg["tune"] = combined_tune

        if not isinstance(m_dict, dict):
            m_dict = {}

        # Copy non-agent, non-model keys from m_dict (deep-merging if both are dicts)
        for k, v in m_dict.items():
            if k in ("agent", "model", "tune", "from_study"):
                continue
            if k in agent_params:
                agent_params[k] = (
                    deep_merge(agent_params[k], v) if isinstance(agent_params[k], dict) and isinstance(v, dict) else v
                )
            if k in model_params:
                model_params[k] = (
                    deep_merge(model_params[k], v) if isinstance(model_params[k], dict) and isinstance(v, dict) else v
                )

            if k in resolved_mcfg and isinstance(resolved_mcfg[k], dict) and isinstance(v, dict):
                resolved_mcfg[k] = deep_merge(resolved_mcfg[k], v)
            else:
                resolved_mcfg[k] = v

        # Set resolved agent
        if isinstance(raw_m_agent, dict):
            resolved_agent_dict = dict(agent_params)
            resolved_agent_dict["name"] = m_agent_algo
            resolved_mcfg["agent"] = resolved_agent_dict
        else:
            resolved_mcfg["agent"] = m_agent_algo
            for ak, av in agent_params.items():
                if ak not in resolved_mcfg:
                    resolved_mcfg[ak] = av
        if agent_params:
            resolved_mcfg["agent_params"] = agent_params

        # Set resolved model
        if isinstance(raw_m_model, dict):
            resolved_model_dict = dict(model_params)
            resolved_model_dict["name"] = m_model_arch
            resolved_mcfg["model"] = resolved_model_dict
        else:
            resolved_mcfg["model"] = m_model_arch
            for mk, mv in model_params.items():
                if mk in resolved_mcfg and isinstance(resolved_mcfg[mk], dict) and isinstance(mv, dict):
                    resolved_mcfg[mk] = deep_merge(resolved_mcfg[mk], mv)
                else:
                    resolved_mcfg[mk] = mv
        if model_params:
            resolved_mcfg["model_params"] = model_params

        result[str(method_name)] = resolved_mcfg

    return result


def resolve_experiment_config_name(exp_input: str, *, paths=None, config_dir=None) -> str:
    """Resolve an experiment name (e.g. 'group_run' or 'group/run')
    to its experiment selector relative to the experiment config group."""
    paths = paths or WorkspacePaths.for_process()
    from src.app.config_resolution import ConfigResolver
    resolver = ConfigResolver(paths, config_root=config_dir)
    clean_input = exp_input[:-5] if exp_input.endswith(".yaml") else exp_input
    if resolver.resolve(f"experiment/{clean_input}.yaml"):
        return clean_input

    # Search recursively in group subdirectories
    matches = [Path(name).relative_to("experiment") for name in resolver.selectors("experiment")
               if name.endswith("/" + clean_input + ".yaml")]
    if not matches:
        raise ValueError(f"Experiment config '{clean_input}.yaml' not found in workspace {paths.root}")
    if len(matches) > 1:
        raise ValueError(
            f"Ambiguous experiment name '{clean_input}'. Found multiple matches: {[str(m) for m in matches]}. Please specify the exact group/experiment path."
        )

    return matches[0].with_suffix("").as_posix()
