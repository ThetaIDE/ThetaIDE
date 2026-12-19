"""Every setting a file inherits, with the config file that sets it.

Values come from ``src.app.pipeline.inheritance``; this section only displays them.
"""

import json

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QLabel, QWidget

from src.app.pipeline.inheritance import leaves

from ...widgets import label
from ..controls import (
    ConfigBox,
    IndentedHierarchyBlock,
    ParameterForm,
    ParameterLabel,
    _make_subtle_tool_button,
    _parameter_header,
    _parameter_row,
    _reveal_remove_on_row_hover,
)
from ..document import MISSING, lookup


def in_effect(own, path):
    """Whether nothing in the file sets ``path`` or replaces what holds it."""
    for depth in range(1, len(path)):
        value = lookup(own, path[:depth])
        if value is MISSING:
            return True
        if not isinstance(value, dict):
            return False
    return lookup(own, path) is MISSING


def build(host):
    """List inherited settings by source file. The list is built when it is opened."""
    inheritance = host.inheritance
    values = {path: value for path, value in leaves(host._get_resolved_defaults()) if in_effect(host.raw_data, path)}
    if not values and not inheritance.error:
        return
    box = ConfigBox()
    box.setProperty("configSection", "inherited")
    expanded = host._inherited_expanded
    if expanded is None:
        expanded = host.view_mode == "resolved"
    toggle = _make_subtle_tool_button("bin_expanded" if expanded else "bin_collapsed", "Show or hide inherited settings",
                                      size=20, icon_size=10)
    toggle.setObjectName("inheritedSettingsToggle")
    toggle.clicked.connect(lambda: _toggle(host, not expanded))
    header = _parameter_header("Inherited Settings", leading=toggle)
    header.insertWidget(2, label(str(len(values)), "muted"))  # not in the title, which identifies the box's place
    box.add_layout(header)
    if inheritance.error:
        error = label(f"Some inherited settings could not be composed: {inheritance.error}", "configError")
        error.setObjectName("inheritanceError")
        error.setTextFormat(Qt.TextFormat.PlainText)
        error.setWordWrap(True)
        box.add_widget(error)
    if expanded and values:
        _add_rows(host, box, inheritance, values)
    host.boxes_layout.addWidget(box)


def _toggle(host, expanded):
    host._inherited_expanded = expanded
    host._render_boxes()


def _add_rows(host, box, inheritance, values):
    by_source = {}
    for path, value in values.items():
        by_source.setdefault(inheritance.sources.get(path) or "", []).append((path, value))
    form = ParameterForm()
    # The experiment's own parents first, then the profiles they select.
    for source, rows in sorted(by_source.items(), key=lambda item: not item[0].startswith("experiment/")):
        heading = label(source, "muted")
        heading.setProperty("typographyRole", "provenance")
        heading.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        block = IndentedHierarchyBlock()
        for path, value in rows:
            text = QLabel(value if isinstance(value, str) else json.dumps(value, default=str))
            text.setTextFormat(Qt.TextFormat.PlainText)
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            text.setProperty("inheritedPath", ".".join(path))
            override = None
            if not host.document.read_only:
                override = _make_subtle_tool_button("plus", f"Set {'.'.join(path)} in this file", size=20, icon_size=12)
                override.clicked.connect(lambda _, p=path, v=value: _override(host, p, v))
            row = _parameter_row(text, remove=override, expand=True)
            if override is not None:
                _reveal_remove_on_row_hover(row, override)
            caption = ParameterLabel(".".join(path))
            caption.setProperty("typographyRole", "literal")
            caption.setAccessibleDescription(caption.text())
            block.form_layout.add_parameter(("inherited", *path), caption, row)
        form.add_parameter(("inherited", source), None, heading, children=block)
    box.add_layout(form)


def _override(host, path, value):
    host.document.set(path, value)
    host._render_boxes()


def mark_sources(host):
    """Name the source file on each inherited field the other sections show."""
    inheritance = host.inheritance
    for caption in host.container.findChildren(ParameterLabel):
        identity = caption.property("parameterIdentity")
        path = tuple(json.loads(identity)) if identity else ()
        source = inheritance.sources.get(path) if path and in_effect(host.raw_data, path) else None
        if source:
            caption.setProperty("inheritedFrom", source)
            caption.setToolTip(f"Inherited from {source}")
    for flag in host.container.findChildren(QWidget):
        if flag.property("parameterBoolean"):
            path = tuple(str(flag.property("parameterPath")).split("."))
            source = inheritance.sources.get(path) if in_effect(host.raw_data, path) else None
            if source:
                flag.setProperty("inheritedFrom", source)
                flag.setToolTip(f"Inherited from {source}")
