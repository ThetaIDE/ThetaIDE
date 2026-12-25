"""Compact display labels; queue and telemetry identifiers retain study identity."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from zlib import crc32

from .averages import average_name, method_of

PALETTE = ("#b8bb26", "#83a598", "#fabd2f", "#d3869b", "#8ec07c", "#fe8019",
           "#fb4934", "#689d6a", "#458588", "#d79921", "#b16286", "#98971a")


@dataclass(frozen=True)
class RunLegendLabel:
    path: tuple[str, ...]
    tooltip: str
    seed: int | None = None
    average: bool = False  # it stands for the seeds of its path
    averaged: bool = False  # such an average is listed too, and stands for it


def method_colors(methods: Iterable[str], chosen: Mapping[str, str]) -> dict[str, str]:
    """method -> color: the one its recipe gives it, else one that follows from its name alone.

    So a method looks the same in every run. Only where two names lead to the same color does one of them move on
    to the next that is free."""
    colors = {method: chosen[method] for method in methods if method in chosen}
    for method in sorted(set(methods) - colors.keys()):
        start = crc32(method.encode()) % len(PALETTE)
        order = PALETTE[start:] + PALETTE[:start]
        colors[method] = next((color for color in order if color not in colors.values()), order[0])
    return colors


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
                                      averaged=average_name(method_of(name)) in averages)
    for name, method in averages.items():
        path = next(label.path[:-1] for label in labels.values() if method_of(label.tooltip) == method)
        seeds = sum(method_of(each) == method for each in sources)
        labels[name] = RunLegendLabel(path, f"{method}: average of {seeds} seeds, ±1 standard deviation", average=True)
    return {name: labels[name] for name in names}
