"""A plot node's figure parameters, edited in the Discussion figure box.

The box is the Discussion tab's ``ParametersBox`` over a document that keeps its values in the
plot node instead of a figure file. The component's data-source parameter is left out: the
workflow fills it from the node's connections when it writes the figure.
"""

from __future__ import annotations

import copy
from pathlib import Path

from PyQt6.QtCore import pyqtSignal

from frontend.discussion.model import FIGURE_SOURCES, FigureDoc, _validation_error
from frontend.discussion.params import ParametersBox
from src.app.pipeline.workflow.document import PlotNode


class PlotNodeDoc(FigureDoc):
    """A FigureDoc whose explicit values live in ``node.params``; saving writes them back to the node."""

    def __init__(self, node: PlotNode, *, paths):
        super().__init__(Path(f"{node.label or node.id}.yaml"), node.plot, node.params, paths=paths)
        self.node = node
        error = _validation_error(self.schema(), self.params)
        if error:
            raise ValueError(f"Plot node '{node.id}': {error}")

    @property
    def name(self) -> str:
        return self.node.label or self.node.id

    @property
    def experiment(self) -> str:
        return ""  # no figure target yet: the workflow run that writes it owns the figure

    def schema(self) -> dict:
        schema = copy.deepcopy(super().schema())
        properties = schema.get("properties") or {}
        for key in [key for key, prop in properties.items() if prop.get(FIGURE_SOURCES)]:
            del properties[key]
        schema["required"] = [key for key in schema.get("required") or () if key in properties]
        return schema

    def save(self) -> None:
        self.node.params = copy.deepcopy(self.params)


class PlotParametersBox(ParametersBox):
    """``changed`` follows every saved edit of the node's parameters."""

    changed = pyqtSignal()

    def __init__(self, node: PlotNode, *, paths, parent=None):
        super().__init__(PlotNodeDoc(node, paths=paths), parent=parent)
        self.live_changed.connect(lambda *_: self.changed.emit())
        self.regenerate_needed.connect(self.changed.emit)
