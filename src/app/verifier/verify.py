"""Check a composed experiment and report every problem found."""
from __future__ import annotations

import dataclasses

from omegaconf import OmegaConf
from omegaconf.errors import OmegaConfBaseException

from src.app.core.provider_discovery import provider_discovery_snapshot
from src.app.core.requirements import selection_name

from . import language
from .components import NAME_KEYS, SELECTORS, component, component_problems, described_by, infer, load_profile, loader_problems, setting_schema, uses_core_runner
from .problems import Problem, Report, schema_errors


def verify(composed, *, resuming: bool = False, bound: frozenset[str] = frozenset()) -> Report:
    """Everything wrong with a composed experiment (``compose_experiment``), and its notices.

    ``bound`` names keys a workflow connection sets after its upstream node runs.
    """
    from src.app.pipeline.compose import composition_workspace
    from src.app.pipeline.validation import check_experiment, check_launch

    paths = composition_workspace(composed.config_dir, composed.workspace)
    report = Report()
    with provider_discovery_snapshot():
        report.add(language_problems(composed, paths, report.notices))
        # The cross-setting checks read values, so they need settings of the right type.
        if all("unknown setting" in p.message for p in report.problems):
            problems, notices = check_experiment(
                composed.cfg, composed.experiment, is_sweep=composed.is_sweep, config_dir=composed.config_dir,
                workspace=paths, bound=frozenset(bound))
            report.add(Problem(text) for text in problems)
            report.notices += notices
        if report.valid:
            problems, notices = check_launch(composed, resuming=resuming)
            report.add(Problem(text) for text in problems)
            report.notices += notices
        if report.problems:
            report.problems = with_sources(report.problems, composed, paths)
    return report


def with_sources(problems, composed, paths):
    """Name the config file that sets each faulty value, when it is not the experiment's own."""
    from src.app.pipeline.inheritance import inherited_config
    selector = f"experiment/{composed.experiment}.yaml"
    found = paths.config_resolver().resolve(selector)
    if found is None or composed.config_dir not in (None, paths.config):
        return problems
    own = load_profile(found.file)
    defaults = (OmegaConf.to_container(OmegaConf.load(found.file), resolve=False) or {}).get("defaults") or []
    inherited = inherited_config(selector, defaults, workspace=paths)

    def source(path):
        node = own
        for part in path:
            if not isinstance(node, dict) or part not in node:
                break
            node = node[part]
        else:
            return ""
        return next((file for key, file in inherited.sources.items() if tuple(map(str, key))[:len(path)] == path), "")

    return [dataclasses.replace(p, source=source(p.path)) if p.path else p for p in problems]


def language_problems(composed, paths, notices) -> list[Problem]:
    cfg = composed.cfg
    raw = OmegaConf.to_container(cfg, resolve=False)
    choices = ((raw.pop("hydra", None) or {}).get("runtime") or {}).get("choices") or {}
    config, problems = {}, []
    for key in raw:
        try:
            value = cfg[key]
            config[key] = OmegaConf.to_container(value, resolve=True) if OmegaConf.is_config(value) else value
        except OmegaConfBaseException as exc:
            problems.append(Problem(str(exc).splitlines()[0] + ".", (str(key),)))
    given = {arg.lstrip("+~").split("=", 1)[0].split(".", 1)[0] for arg in composed.launch_args}
    config = {key: value for key, value in config.items() if not (language.is_launcher_key(key) and key in given)}

    methods, failed = _methods(cfg, config, paths)
    problems += failed
    properties = {**language.EXPERIMENT, **_component_settings(config, methods, paths)}
    for path, rule, message in schema_errors(config, language.object_schema(properties)):
        if rule == "unknown" and len(path) == 1:
            message = _misplaced(path[0], message, paths)
        problems.append(Problem(message, path))
    problems += _profile_problems(config, choices, paths)
    for name, method in methods.items():
        problems += _method_problems(name, method, config, paths, notices)
    evaluator = config.get("evaluator")
    if selection_name(evaluator):
        problems += component_problems("evaluator", selection_name(evaluator), _settings(evaluator, "enabled", "frequency"),
                                       ("evaluator",), paths, notices)
    return problems


def _misplaced(key, message, paths):
    """Say where a setting belongs, or which component it needs."""
    if key in language.MISPLACED:
        return "unknown setting. " + language.MISPLACED[key]
    from src.app.core.provider_catalog import get_catalog
    owners = sorted({c.id for p in get_catalog(paths).packages for c in p.capabilities
                     if key in (c.metadata.get("experiment_settings") or {})})
    return f"unknown setting. It needs one of these selected: {', '.join(owners)}." if owners else message


def _methods(cfg, config, paths):
    """The enabled methods with shared settings merged in, or why they cannot be read."""
    from src.app.pipeline.config import parse_methods_dict
    block = config.get("methods")
    if not isinstance(block, dict):
        return {}, []  # the language reports the wrong type
    wrong = [Problem("must be a mapping of settings.", ("methods", str(name)))
             for name, value in block.items() if value is not None and not isinstance(value, dict)]
    if wrong:
        return {}, wrong
    try:
        return parse_methods_dict(cfg, paths=paths), []
    except (ValueError, OmegaConfBaseException) as exc:
        return {}, [Problem(str(exc), ("methods",))]


def _settings(selection, *excluded):
    """A selection's settings without its name."""
    from src.app.pipeline.config import deep_merge
    if not isinstance(selection, dict):
        return {}
    given = {k: v for k, v in selection.items() if k not in NAME_KEYS and k not in excluded}
    return deep_merge(given, selection.get("params") or {})


def _component_settings(config, methods, paths):
    """Experiment-level settings that the selected components declare."""
    selections = [("env", config.get("env")), ("evaluator", config.get("evaluator"))]
    for method in methods.values():
        selections += [("algorithm", method.get("agent")), ("model", method.get("model"))]
    result = {}
    for kind, value in selections:
        name = selection_name(value)
        found = component(kind, name, paths) if name else None
        result.update(found.experiment_settings if found else {})
    return result


def _profile_problems(config, choices, paths):
    """Settings of the environment and site that neither the core nor the selected profile knows."""
    from src.app.pipeline.inheritance import inherited_config
    selected = {group: choices[group] for group in ("env", "site") if choices.get(group)}
    profiles = inherited_config("experiment/__profiles__.yaml",
                                [{f"override /{group}": name} for group, name in selected.items()], workspace=paths).values
    problems = []
    for group, core in (("env", language.ENV), ("site", language.SITE)):
        value = config.get(group)
        if not isinstance(value, dict):
            continue
        declared = {}
        if group == "env":
            # The profile Hydra selected, unless the experiment sets an env of another component.
            name = str(choices.get("env") or "")
            if selection_name(value) and selection_name((profiles.get("env") or {})) != selection_name(value):
                name, profiles = selection_name(value), {**profiles, "env": {}}
            found = component("env", name, paths) if name else None
            declared = dict(found.schema["properties"]) if found else {}
        elif group == "site":
            found = component("scheduler", str(value.get("scheduler") or ""), paths) if value.get("scheduler") else None
            declared = dict(found.schema["properties"]) if found else {}
        profile = profiles.get(group) if isinstance(profiles.get(group), dict) else {}
        properties = {**{k: v for k, v in declared.items() if v}, **core}
        for key, default in profile.items():
            properties[key] = described_by(properties.get(key, infer(default)), default)
        problems += [Problem(message, (group, *path))
                     for path, _, message in schema_errors(value, language.object_schema(properties))]
    return problems


def _method_problems(name, method, config, paths, notices):
    here = ("methods", str(name))
    problems, chosen = [], {}
    for key, kind in (("agent", "algorithm"), ("model", "model")):
        selected = selection_name(method.get(key))
        if not selected:
            continue  # the paradigm's requirements report a missing selection
        settings = method.get(key + "_params") or {}
        # Only one name takes effect, so a second one would be ignored.
        given = config["methods"].get(name) or {}
        blocks = [block for block in (given.get(key), given.get(key + "_params")) if isinstance(block, dict)]
        names = {block[k] for block in blocks for k in SELECTORS if isinstance(block.get(k), str)} | {selected}
        if len(names) > 1:
            problems.append(Problem(f"names more than one component: {', '.join(sorted(names))}.", (*here, key)))
        chosen[key] = (kind, selected, settings)
        problems += component_problems(kind, selected, settings, (*here, key), paths, notices)

    own = {key: value for key, value in method.items() if key in language.METHOD}
    problems += [Problem(message, (*here, *path))
                 for path, _, message in schema_errors(own, language.object_schema(language.METHOD))]
    nested = {key for _, _, settings in chosen.values() for key in settings}
    core_runner = uses_core_runner(selection_name(method.get("agent")), paths)
    for key, value in method.items():
        if key in own or key in nested or key in ("agent_params", "model_params"):
            continue
        if core_runner and key in language.TRAINING:
            node, misdeclared = language.TRAINING[key], False
        else:
            found = [setting_schema(kind, selected, (key,), settings, paths) for kind, selected, settings in
                     (chosen[k] for k in ("model", "agent") if k in chosen)]
            node, misdeclared = next((f for f in found if f[0] is not None), (None, False))
        if node is None:
            owners = " or ".join(selected for _, selected, _ in chosen.values()) or "a component"
            problems.append(Problem(f"unknown setting. {owners} does not declare it.", (*here, str(key))))
        elif not misdeclared:
            problems += [Problem(message, (*here, str(key), *path)) for path, _, message in schema_errors(value, node)]
    slot = (*here, "data_module") if "data_module" in method else ("data_module",)
    problems += loader_problems(config, method, paths, path=slot, notices=notices)
    return problems + _sweep_problems(method, chosen, here, paths)


def _sweep_problems(method, chosen, here, paths):
    """Each search range names a declared setting, and its values suit that setting."""
    problems = []
    for target, dimension in (method.get("tune") or {}).items():
        path = (*here, "tune", str(target))
        key, _, rest = str(target).partition(".")
        if key not in chosen or not rest:
            continue  # experiment-level targets are the tuner's to check
        kind, selected, settings = chosen[key]
        node, misdeclared = setting_schema(kind, selected, tuple(rest.split(".")), settings, paths)
        if node is None:
            hint = ""
            if target == "agent.lr" and setting_schema(kind, selected, ("learning_rate",), settings, paths)[0] is not None:
                hint = " Did you mean agent.learning_rate?"
            problems.append(Problem(f"unknown search target. {selected} does not declare it.{hint}", path))
            continue
        if misdeclared or not isinstance(dimension, dict):
            continue
        values = dimension.get("values") if dimension.get("type") == "choice" else [dimension.get("low"), dimension.get("high")]
        for value in values if isinstance(values, (list, tuple)) else ():
            problems += [Problem(message, path) for _, _, message in schema_errors(value, node)][:1]
    return problems
