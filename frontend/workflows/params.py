"""The workflow's parameter box in the middle column: one ordinary ConfigBox on the shared parameter controls.

Name and Group are the workflow's identity, ``config/workflow/<group>/<name>.yaml``. Timestamp
stamps each run into its own folder. **Params** are configuration overrides for every experiment
node: its **+** offers the settings the nodes' experiments share, each edited with the shared typed
editor for its current value; × removes one.
"""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QLayout, QLineEdit

from src.app.pipeline.workflow.document import WorkflowGraph

from ..config_panel.controls import (ConfigBox, IndentedHierarchyBlock, ParameterForm, _make_param_adder_button,
                                     _make_subtle_tool_button, _parameter_header, _parameter_row)
from ..config_panel.editors import value_editor
from ..widgets import ExpandingTextEdit, ToggleSlider

# Optional workflow-level parameters: caption -> attribute. Name, Group and Timestamp are always shown.
OPTIONAL = {"Description": "description"}
NAME_CHARACTERS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _-.")


def _clear(layout: QLayout):
    while layout.count():
        item = layout.takeAt(0)
        widget, child = item.widget(), item.layout()
        if widget is not None:
            widget.hide()  # first, so a show queued by the layout cannot open it as a window
            widget.setParent(None)
            widget.deleteLater()
        elif child is not None:
            _clear(child)
            child.deleteLater()


def flat_params(params: dict) -> dict:
    """Workflow params as dotted keys, the form the box edits and saves."""
    flat = {}
    for key, value in params.items():
        if isinstance(value, dict):
            flat.update({f"{key}.{child}": leaf for child, leaf in flat_params(value).items()})
        else:
            flat[str(key)] = value
    return flat


def value_schema(value) -> dict:
    """The schema of a param's value type, so the shared editor keeps its type."""
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    return {"type": ["string", "null"]}


def identity_error(name: str, group: str) -> str | None:
    for caption, value in (("Name", name), ("Group", group)):
        if not value.strip() or set(value) - NAME_CHARACTERS or value.strip(".") != value:
            return f"{caption} uses letters, digits, spaces, '_', '-' and '.'"
    return None


class WorkflowParametersBox(ConfigBox):
    """Edits the loaded graph's workflow-level parameters in place; ``edited`` follows every change.

    ``settings`` returns the configuration keys the experiment nodes share, with their current values.
    """

    edited = pyqtSignal()

    def __init__(self, graph: WorkflowGraph | None = None, parent=None, *, settings=None):
        super().__init__(parent=parent, section="workflow")
        self.graph = graph or WorkflowGraph()
        self.name, self.group = "Untitled", "Workflows"
        self.settings = settings or (lambda: {})
        self.editors = {}
        self._added: set[str] = set()  # optional parameters added but still empty
        self.render()

    def set_graph(self, graph: WorkflowGraph, name: str = "Untitled", group: str = "Workflows"):
        self.graph, self.name, self.group = graph, name, group
        graph.params = flat_params(graph.params)
        self._added = set()
        self.render()

    @property
    def workflow_id(self) -> str:
        return f"{self.group.strip()}/{self.name.strip()}"

    def _shown(self, attribute: str) -> bool:
        return bool(getattr(self.graph, attribute)) or attribute in self._added

    def render(self):
        _clear(self.layout)
        self.editors = {}
        addable = [caption for caption, attribute in OPTIONAL.items() if not self._shown(attribute)]
        add = _make_param_adder_button("Add parameter", addable, self.add_param, parent_widget=self,
                                       allow_custom=False)
        add.setProperty("parameterPath", "")
        self.set_header("Workflow", add=add)

        form = ParameterForm()
        for key, caption in (("name", "Name"), ("group", "Group")):
            editor = QLineEdit(getattr(self, key))
            editor.setProperty("parameterPath", key)
            editor.textChanged.connect(lambda text, k=key: self._set_identity(k, text))
            form.add_parameter((key,), caption, _parameter_row(editor))
            self.editors[key] = editor

        if self._shown("description"):
            description = ExpandingTextEdit(self.graph.description)
            description.setProperty("parameterPath", "description")
            description.textChanged.connect(lambda: self._set("description", description.toPlainText().strip()))
            remove = _make_subtle_tool_button("close", "Remove 'Description'", size=20, icon_size=12)
            remove.setProperty("parameterPath", "description")
            remove.clicked.connect(lambda: self.remove_param("description"))
            form.add_parameter(("description",), "Description", _parameter_row(description, remove=remove, expand=True))
            self.editors["description"] = description

        timestamp = ToggleSlider(self.graph.timestamp)
        timestamp.setProperty("parameterPath", "timestamp")
        timestamp.setToolTip("Save each run in its own stamped folder; off reuses <workflow>/<node>")
        timestamp.toggled.connect(lambda on: self._set("timestamp", bool(on)))
        form.add_parameter(("timestamp",), "Timestamp", _parameter_row(timestamp))
        self.editors["timestamp"] = timestamp

        self._render_params(form)
        self.add_layout(form)

    def _render_params(self, form: ParameterForm):
        from src.app.pipeline.workflow.executor import IDENTITY_KEYS
        settings = {key: value for key, value in self.settings().items() if key.split(".")[0] not in IDENTITY_KEYS}
        addable = [key for key in settings if key not in self.graph.params]
        add = _make_param_adder_button("Add a setting for every experiment node", addable,
                                       lambda key: self.set_workflow_param(key, settings[key]),
                                       parent_widget=self, allow_custom=False)
        add.setProperty("parameterPath", "params")
        children = None
        if self.graph.params:
            children = IndentedHierarchyBlock(level=1)
            for key, value in self.graph.params.items():
                editor = value_editor(value, value_schema(value), lambda edited, k=key: self.set_workflow_param(k, edited))
                editor.setProperty("parameterPath", f"params.{key}")
                remove = _make_subtle_tool_button("close", f"Remove '{key}'", size=20, icon_size=12)
                remove.setProperty("parameterPath", f"params.{key}")
                remove.clicked.connect(lambda _=False, k=key: self.remove_workflow_param(k))
                children.form_layout.add_parameter(("params", key), key, _parameter_row(editor, remove=remove))
                self.editors[f"params.{key}"] = editor
        header = _parameter_header("Params", heading=False, add=add)
        group = form.add_parameter(("params",), None, header, children=children)
        group.caption = header.caption

    def _set_identity(self, key: str, text: str):
        setattr(self, key, text)
        self.edited.emit()

    def _set(self, attribute: str, value):
        setattr(self.graph, attribute, value)
        self.edited.emit()

    def set_workflow_param(self, key: str, value):
        new = key not in self.graph.params
        self.graph.params[key] = value
        self.edited.emit()
        if new:
            self.render()

    def remove_workflow_param(self, key: str):
        self.graph.params.pop(key, None)
        self.edited.emit()
        self.render()

    def add_param(self, caption: str):
        attribute = OPTIONAL[caption]
        self._added.add(attribute)
        self.render()
        self.editors[attribute].setFocus()

    def remove_param(self, attribute: str):
        self._added.discard(attribute)
        self._set(attribute, "")
        self.render()
