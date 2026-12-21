"""Destinations: the telemetry sinks an experiment turns on, one row per `telemetry.sinks` instance."""

from ...widgets import ToggleSlider
from ..controls import (
    ConfigBox,
    IndentedHierarchyBlock,
    ParameterForm,
    _collapsible_parameter_label,
    _make_param_adder_button,
    _make_subtle_tool_button,
    _parameter_header,
    _parameter_row,
)
from ..layout import _two_column_parameter_layout


def _render_sinks_box(self, data, resolved):
    """Each instance's on switch, its settings (the sink's own) and its removal; `+` adds an installed sink."""
    from src.app.pipeline.config import deep_merge
    from src.app.telemetry.sinks import INSTANCE_KEYS

    effective = deep_merge(resolved, data)
    instances = (effective.get("telemetry") or {}).get("sinks")
    if not isinstance(instances, dict):
        return
    installed = self._installed_sinks()
    box = ConfigBox(section="sinks")
    box.setProperty("parameterColumns", 2)
    remove = _make_subtle_tool_button("trash", "Remove destinations", size=24, icon_size=14)
    remove.clicked.connect(lambda: self.remove_block("sinks"))
    add = _make_param_adder_button(
        "Add destination", sorted(installed), self._add_sink_instance, allow_custom=False, parent_widget=self
    )
    add.setEnabled(bool(installed))
    box.set_header("Destinations", add=add, remove=remove)
    body = box.add_parameter_body()
    form = ParameterForm()
    expanded = getattr(self, "_sink_expanded", {})
    self._sink_expanded = expanded
    for name, value in instances.items():
        instance = value if isinstance(value, dict) else {}
        component = instance.get("component") or name
        capability = installed.get(component)
        title = (capability.metadata.get("label") if capability else None) or component
        if name != component:
            title = f"{title} · {name}"
        if capability is None:
            title += " (not installed)"
        path = ("telemetry", "sinks", name)
        toggle = ToggleSlider(checked=instance.get("enabled", True) is not False)
        toggle.setAccessibleName("Send records to " + name)
        toggle.toggled.connect(lambda checked, where=path: self.document.set(where + ("enabled",), checked))
        self.field_widgets[".".join(path + ("enabled",))] = toggle
        delete = _make_subtle_tool_button("close", "Remove destination " + name, size=20, icon_size=12)
        delete.clicked.connect(lambda _, key=name: self._remove_sink_instance(key))
        children = IndentedHierarchyBlock()
        caption = _collapsible_parameter_label(
            title, children, expanded=expanded.get(name, True),
            on_toggled=lambda checked, key=name: expanded.__setitem__(key, checked),
        )
        form.add_parameter(path, caption, _parameter_row(toggle, remove=delete), children=children)
        settings = {key: item for key, item in instance.items() if key not in INSTANCE_KEYS}
        header = _parameter_header("Settings", heading=False, add=self._dict_parameter_adder(path, instance))
        block = None
        if settings:
            block = IndentedHierarchyBlock(level=2)
            self._render_generic_dict_contents(block, settings, path, level=3)
        group = children.form_layout.add_parameter(path + ("settings",), None, header, children=block)
        group.caption = header.caption
    body.layout().addLayout(_two_column_parameter_layout(form))
    self.boxes_layout.addWidget(box)
