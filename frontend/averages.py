"""One curve for the seeds of a method: their mean, and how far apart they are.

Seeds seldom log at the same steps, so each is first read off at common places along the axis. The curve goes
only as far as half of the seeds got: beyond that it would describe whichever ones happen to be ahead.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

PLACES = 400  # along the axis, at most

# (x, mean, standard deviation across the seeds there, how many seeds that is)
AveragePoint = tuple[float, float, float, int]


def average_name(method: str) -> str:
    """What a method's average is listed as, beside its seeds."""
    return f"{method} · average"


def method_of(name: str) -> str:
    """The method (or trial) a training process is a seed of; itself when it is not one of several seeds."""
    return name.rpartition(" · seed ")[0] or name.removesuffix(" · average")


def _in_cells(x: np.ndarray, y: np.ndarray, edges: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The mean position and value of the points in each cell that has any, and which cells those are."""
    cell = np.clip(np.searchsorted(edges, x, side="right") - 1, 0, len(edges) - 2)
    count = np.bincount(cell, minlength=len(edges) - 1)
    filled = count > 0
    means = (np.bincount(cell, weights=values, minlength=len(count))[filled] / count[filled] for values in (x, y))
    return *means, np.flatnonzero(filled)


def average(curves: Sequence[tuple[np.ndarray, np.ndarray]]) -> list[AveragePoint]:
    """The average of the seeds' whole (x, y) curves, each sorted by x."""
    curves = [(x, y) for x, y in curves if len(x)]
    if not curves:
        return []
    places = np.unique(np.concatenate([x for x, _ in curves]))
    if len(places) > PLACES:
        edges = np.linspace(places[0], places[-1], PLACES + 1)
        cells = [_in_cells(x, y, edges) for x, y in curves]
        places = (edges[:-1] + edges[1:]) / 2
        places[-1] = edges[-1]  # up to the newest point, not to the middle of its cell
    else:
        cells = [(x, y, np.searchsorted(places, x)) for x, y in curves]
    values = np.full((len(cells), len(places)), np.nan)
    for row, (x, y, at) in zip(values, cells):
        x, kept = np.unique(x, return_index=True)
        within = slice(at[0], at[-1] + 1)
        row[within] = np.interp(places[within], x, y[kept])
    there = (~np.isnan(values)).sum(axis=0)
    enough = there >= math.ceil(len(curves) / 2)
    values, places, there = values[:, enough], places[enough], there[enough]
    if not len(places):
        return []
    mean = np.nanmean(values, axis=0)
    spread = np.sqrt(np.nansum((values - mean) ** 2, axis=0) / np.maximum(there - 1, 1))
    return list(zip(places.tolist(), mean.tolist(), spread.tolist(), there.tolist()))
