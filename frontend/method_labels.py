"""Compact display labels; queue and telemetry identifiers retain study identity."""

from collections import defaultdict
from dataclasses import dataclass

from .averages import average_name, method_of


@dataclass(frozen=True)
class RunLegendLabel:
    path: tuple[str, ...]
    tooltip: str
    seed: int | None = None
    row: str = "Run"  # what its row is called when others are listed below the same path
    extra: bool = False  # switched off until asked for: something else listed stands for it


def parent_trial_label(name: str) -> str:
    """Map a seed source to its trial without collapsing distinct seed feeds."""
    return str(name).split(" · seed ", 1)[0] if " · trial " in str(name) else str(name)


def monitor_method_label(name: str) -> str:
    prefix, separator, trial = str(name).rpartition(" · trial ")
    if separator:
        method = prefix.rsplit(" · ", 1)[0]
        return f"{method} / Trial {trial.replace(' · seed ', ' / Seed ')}"
    return str(name)


def live_legend_labels(names):
    """Describe live sources, and averages of them, by method, study, trial and seed."""
    averages = {average_name(method_of(name)): method_of(name) for name in names if method_of(name) != name}
    averages = {name: method for name, method in averages.items() if name in names}
    sources = {}
    studies = defaultdict(set)
    for name in names:
        if name in averages:
            continue
        parent, has_seed, seed = name.rpartition(" · seed ")
        parent = parent if has_seed else name
        method, has_trial, trial = parent.rpartition(" · trial ")
        study = ""
        if has_trial:
            method_name, separator, study_name = method.rpartition(" · ")
            if separator:
                method, study = method_name, study_name
                studies[method].add(study)
        else:
            method = parent
        parts = tuple(part for part in method.split("/") if part) or (method,)
        sources[name] = (method, parts, study, f"Trial {trial}" if has_trial else "", seed if has_seed else "")
    labels = {}
    for name, (method, parts, study, trial, seed) in sources.items():
        levels = (study if len(studies[method]) > 1 else "", trial, f"Seed {seed}" if seed else "")
        labels[name] = RunLegendLabel(parts + tuple(part for part in levels if part), name,
                                      int(seed) if seed.removeprefix("-").isdecimal() else None,
                                      extra=average_name(method_of(name)) in averages)
    for name, method in averages.items():
        path = next(label.path[:-1] for label in labels.values() if method_of(label.tooltip) == method)
        seeds = sum(method_of(each) == method for each in sources)
        labels[name] = RunLegendLabel(path, f"{method}: average of {seeds} seeds, ±1 standard deviation", row="Average")
    return {name: labels[name] for name in names}
