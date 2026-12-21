"""Compact display labels; queue and telemetry identifiers retain study identity."""

from collections import defaultdict
from dataclasses import dataclass


@dataclass(frozen=True)
class RunLegendLabel:
    path: tuple[str, ...]
    tooltip: str
    seed: int | None = None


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
    """Describe live sources by method, study, trial and seed."""
    sources = {}
    studies = defaultdict(set)
    for name in names:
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
                                      int(seed) if seed.removeprefix("-").isdecimal() else None)
    return labels
