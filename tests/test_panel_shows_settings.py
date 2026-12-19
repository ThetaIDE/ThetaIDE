"""The config panel shows every core setting an experiment sets, whatever its paradigm.

A setting the panel did not draw would still reach the launch: the panel would no longer be
a faithful view of the config, and a verifier problem with that setting would mark nothing.
"""
import sys

import pytest
import yaml
from PyQt6.QtWidgets import QApplication, QWidget

from conftest import base_workspace
from frontend.config_viewer import ConfigViewer
from src.app.verifier import language
from src.app.workspace import WorkspacePaths

app = QApplication.instance() or QApplication(sys.argv[:1])


def example(node):
    """A value of a scalar setting's type; None for blocks and selections."""
    types = node.get("type")
    types = types if isinstance(types, list) else [types]
    if "enum" in node:
        return node["enum"][0]
    for kind, value in (("boolean", True), ("integer", max(3, node.get("minimum", 0))), ("number", 0.5),
                        ("string", "custom")):
        if kind in types:
            return value
    return None


@pytest.mark.parametrize("paradigm", ["online_rl", "supervised"])
def test_every_scalar_setting_an_experiment_sets_is_shown(tmp_path, paradigm):
    data = {"paradigm": paradigm}
    for key, node in language.EXPERIMENT.items():
        value = example(node) if isinstance(node, dict) else None
        if value is not None and key not in data:
            data[key] = value
    path = tmp_path / "every.yaml"
    path.write_text("# @package _global_\n" + yaml.safe_dump(data), encoding="utf-8")
    viewer = ConfigViewer(workspace=WorkspacePaths(base_workspace()))
    viewer.auto_save = False
    viewer.view_mode = "overrides"
    viewer.load_file(path, "experiment/lens/every.yaml")

    shown = {key for key, widget in viewer.field_widgets.items() if widget.isVisibleTo(viewer)}
    shown |= {w.property("parameterPath") for w in viewer.findChildren(QWidget) if w.property("parameterPath")}
    hidden = [key for key in data if key not in shown and not any(str(p).startswith(key + ".") for p in shown)]
    assert hidden == []


def test_an_edit_the_verifier_rejects_leaves_the_file_unchanged(tmp_path):
    path = tmp_path / "edit.yaml"
    path.write_text("# @package _global_\nparadigm: online_rl\nseed: 3\n", encoding="utf-8")
    viewer = ConfigViewer(workspace=WorkspacePaths(base_workspace()))
    viewer.auto_save = False
    viewer.load_file(path, "experiment/lens/edit.yaml")

    refused = viewer._on_field_edited("total_timesteps", -5)
    assert "minimum" in refused.error and "total_timesteps" not in viewer.raw_data
    assert viewer._on_field_edited("total_timesteps", 500).error is None
    assert viewer.raw_data["total_timesteps"] == 500


def test_a_method_setting_is_checked_against_its_component(tmp_path):
    path = tmp_path / "method.yaml"
    path.write_text("# @package _global_\nparadigm: online_rl\nmethods:\n  m:\n    agent: {name: sb3-dev/ppo}\n"
                    "    model: basics/dnn\n", encoding="utf-8")
    viewer = ConfigViewer(workspace=WorkspacePaths(base_workspace()))
    viewer.auto_save = False
    viewer.load_file(path, "experiment/lens/method.yaml")

    refused = viewer.document.set(("methods", "m", "agent", "n_steps"), "many")
    assert "whole number" in refused.error and "n_steps" not in viewer.raw_data["methods"]["m"]["agent"]
    assert viewer.document.set(("methods", "m", "agent", "n_steps"), 64).error is None
    assert viewer.raw_data["methods"]["m"]["agent"]["n_steps"] == 64
