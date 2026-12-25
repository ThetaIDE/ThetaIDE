"""What the monitor shows, worked out from the runs, the tuning studies and what the user picked. No Qt.

`Focus` is everything the user can pick within a run. `monitor_view` turns it, with the newest data, into the one
description the panel draws: the curves, their colors, and the method, trial and seed menus.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from .. import averages
from ..live_run import RunState
from ..method_labels import PALETTE, method_colors, parent_trial_label


@dataclass(frozen=True)
class Focus:
    """The user's pick within one run: a training process (by label), or a tuning study's dashboard."""

    run_id: str | None = None
    source: str | None = None
    study: str | None = None  # study_key()


@dataclass(frozen=True)
class Choice:
    """One row of a selection menu."""

    text: str
    selected: bool
    focus: Focus


@dataclass
class MonitorView:
    focus: Focus = Focus()  # the pick, once anything that no longer exists is dropped
    lives: dict[str, RunState] = field(default_factory=dict)  # every process training now
    shown: dict[str, RunState] = field(default_factory=dict)  # those the legend lists
    averages: dict[str, dict[str, RunState]] = field(default_factory=dict)  # name -> the seeds it is the average of
    on_top: str | None = None  # the curve drawn over the others: the picked process, or the average it is in
    colors: dict[str, str] = field(default_factory=dict)
    studies: list = field(default_factory=list)  # (method, study) of every study still running
    dashboard: str | None = None  # the study whose dashboard is open
    method: str = ""
    trial: str = ""
    seed: str = ""
    methods: list[Choice] = field(default_factory=list)
    trials: list[Choice] = field(default_factory=list)
    seeds: list[Choice] = field(default_factory=list)


def study_key(method: str, study: dict) -> str:
    return f"{method}:{study['study']}"


def trial_name(method: str, study: dict, trial: dict) -> str:
    """The label a trial's process is followed under (its seeds add " · seed N")."""
    return f"{method} · {study['study']} · trial {trial['id']}"


def monitor_view(focus: Focus, run_id: str, studies: list, lives: Mapping[str, RunState], *,
                 pending: bool = False, averaged: bool = False, ended: bool = False) -> MonitorView:
    """The monitor of run `run_id`. While its studies are `pending`, a pick not found yet is kept.

    `averaged` compares methods: the seeds of each are averaged, those that are done included, and a method that
    finished stays beside the ones still training. Of a run that has `ended`, every process is shown."""
    if focus.run_id != run_id:
        focus = Focus(run_id)
    studies = [(method, study) for method, study in studies if study.get("stop_reason", "running") == "running"]
    trials = {trial_name(method, study, trial): (method, study, trial)
              for method, study in studies for trial in study.get("trials", [])}

    def training(name):
        found = trials.get(parent_trial_label(name))
        return found is None or found[2].get("state") == "running"

    reported = {name: live for name, live in lives.items() if live.has_data and " · trial " not in name}
    lives = {name: live for name, live in lives.items()
             if live.has_data and (ended or not live.is_finished()) and training(name)}
    seeds_of: dict[str, list[str]] = {}
    for name in lives:
        seeds_of.setdefault(parent_trial_label(name), []).append(name)
    # A tuner may call a sampled trial that waits for resources "running". Only a started worker, or its
    # telemetry, admits it here.
    running = {name: found for name, found in trials.items() if found[2].get("state") == "running"
               and (found[2].get("execution_started") or name in seeds_of)}
    active = list(dict.fromkeys(study_key(method, study) for method, study, _ in running.values()))
    studies = [(method, study) for method, study in studies if study_key(method, study) in active]

    dashboard = focus.study if focus.study in active else None
    source = focus.source if focus.source in lives or pending and focus.source else next(iter(lives), None)
    focus = Focus(run_id, source, dashboard or (focus.study if pending else None))
    view = MonitorView(focus, lives, studies=studies, dashboard=dashboard,
                       on_top=source)
    if source is not None and " · trial " in source:
        view.shown = {source: lives[source]} if source in lives else {}
    elif averaged and lives:
        view.shown = reported
        groups = by_method(reported)
        view.averages = {averages.average_name(group): seeds for group, seeds in groups.items() if len(seeds) > 1}
        if source and averages.average_name(averages.method_of(source)) in view.averages:
            view.on_top = averages.average_name(averages.method_of(source))
    else:
        view.shown = dict(lives)

    def method_of(name):
        parent = parent_trial_label(name).split(" · seed ", 1)[0]
        return trials[parent][0] if parent in trials else parent

    view.colors = _colors(reported | lives, method_of, by_seed=not averaged)
    view.colors |= {name: view.colors[next(iter(seeds))] for name, seeds in view.averages.items()}
    order = [name for group, seeds in by_method(reported | lives).items()
             for name in (averages.average_name(group), *seeds)]
    view.colors = {name: view.colors[name] for name in order if name in view.colors}

    studies_of: dict[str, list[dict]] = {}
    for method, study in studies:
        studies_of.setdefault(method, []).append(study)
    sources_of: dict[str, list[str]] = {}
    for name in lives:
        sources_of.setdefault(method_of(name), []).append(name)
    names = list(dict.fromkeys([*sources_of, *studies_of]))
    if dashboard is not None:
        chosen = next(method for method, study in studies if study_key(method, study) == dashboard)
    else:
        chosen = method_of(source) if source else ""
        if chosen not in names:
            chosen = names[0] if names else ""
    view.method = chosen.rsplit("/", 1)[-1]
    for name in names:
        if name in studies_of:  # a tuned method opens on its dashboard
            pick = Focus(run_id, source, study_key(name, studies_of[name][0]))
        else:
            pick = Focus(run_id, source if source in sources_of[name] else sources_of[name][0])
        view.methods.append(Choice(name, name == chosen, pick))

    seeds = sources_of.get(chosen, [])
    if chosen in studies_of:
        several = len(studies_of[chosen]) > 1
        seeds, view.trial = [], "Sweep"
        for study in studies_of[chosen]:
            key = study_key(chosen, study)
            text = f"Sweep · {study['study']}" if several else "Sweep"
            view.trials.append(Choice(text, key == dashboard, Focus(run_id, source, key)))
            if key == dashboard:
                view.trial = text
            for trial in study.get("trials", []):
                name = trial_name(chosen, study, trial)
                if name not in running or name not in seeds_of:
                    continue
                text = f"Trial {trial['id']}" + (f" · {study['study']}" if several else "")
                selected = dashboard is None and name == parent_trial_label(source or "")
                view.trials.append(Choice(text, selected, Focus(run_id, source if selected else seeds_of[name][0])))
                if selected:
                    seeds, view.trial = seeds_of[name], text
    for name in seeds:
        seed = name.partition(" · seed ")[2]
        if seed:
            view.seeds.append(Choice(f"Seed {seed}", name == source, Focus(run_id, name)))
            if name == source:
                view.seed = f"Seed {seed}"
    return view


def _colors(runs: Mapping[str, RunState], method_of, by_seed: bool) -> dict[str, str]:
    """A color for each process: its method's, or one of its own where there is a single method and no average."""
    methods = {name: method_of(name).rsplit("/", 1)[-1] for name in runs}
    if by_seed and len(runs) > 1 and len(set(methods.values())) == 1:
        return {name: PALETTE[i % len(PALETTE)] for i, name in enumerate(runs)}
    recipe = {method: entry for run in runs.values() for method, entry in (run.config.get("methods") or {}).items()
              if isinstance(entry, Mapping)}
    chosen = {method: color for method, entry in recipe.items()
              if (color := entry.get("color") or (entry.get("style") or {}).get("color"))}
    # With every method of the recipe, not only those that have reported: a late one changes no color.
    colors = method_colors([*recipe, *methods.values()], chosen)
    return {name: colors[method] for name, method in methods.items()}


def by_method(runs: Mapping[str, RunState]) -> dict[str, dict[str, RunState]]:
    """method -> its seeds, among these processes."""
    groups: dict[str, dict[str, RunState]] = {}
    for name, run in runs.items():
        groups.setdefault(averages.method_of(name), {})[name] = run
    return groups
