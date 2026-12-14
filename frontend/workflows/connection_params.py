"""A connection's settings box: what transfers between two nodes, edited in the parameters column.

Each connection has one box, titled with its name (its ``id``, or ``source ⇒ target``); click the
title to name it. The rows come from the connection's settings schema
(``document.connection_schema``), so the box and the document's check share one definition. The
box is the Discussion tab's ``ParametersBox`` over a document that keeps its values in the
connection.
"""

from __future__ import annotations

import copy
from pathlib import Path

from PyQt6.QtCore import pyqtSignal

from frontend.discussion.model import FigureDoc, _validation_error
from frontend.discussion.params import ParametersBox
from src.app.pipeline.workflow.document import Connection, WorkflowGraph, connection_schema


class ConnectionDoc(FigureDoc):
    """A FigureDoc whose explicit values are ``connection.settings``; saving writes them back."""

    def __init__(self, graph: WorkflowGraph, connection: Connection, *, paths):
        super().__init__(Path("connection.yaml"), "", connection.settings, paths=paths)
        self.graph, self.connection = graph, connection
        if error := _validation_error(self.schema(), self.params):
            raise ValueError(f"Connection '{connection.title}': {error}")

    @property
    def name(self) -> str:
        return self.connection.title

    @property
    def experiment(self) -> str:
        return ""

    def schema(self) -> dict:
        return copy.deepcopy(connection_schema(self.graph, self.connection))

    def save(self) -> None:
        self.connection.settings = copy.deepcopy(self.params)


class ConnectionParametersBox(ParametersBox):
    """``changed`` follows every saved edit of the connection's settings."""

    changed = pyqtSignal()
    RENAME_TIP = "Click to name this connection (its id in the workflow file)"
    RENAME_ACCESSIBLE = "Connection name"

    def __init__(self, graph: WorkflowGraph, connection: Connection, *, paths, parent=None):
        super().__init__(ConnectionDoc(graph, connection, paths=paths), parent=parent)
        self.connection = connection
        self.setProperty("workflowConnection", True)
        self.live_changed.connect(lambda *_: self.changed.emit())
        self.regenerate_needed.connect(self.changed.emit)

    def make_title_renamable(self):
        super().make_title_renamable()
        self.title_label.setWordWrap(True)

    def rename_value(self) -> str:
        return self.connection.id or ""
