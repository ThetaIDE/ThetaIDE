"""What an experiment file inherits is composed by the launch composer, never worked out by the panel."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
import yaml
from omegaconf import OmegaConf

from src.app.pipeline.compose import compose_experiment
from src.app.pipeline.config import deep_merge
from src.app.pipeline.inheritance import inherited_config, leaves
from src.app.workspace import WorkspacePaths

BASE = """# @package _global_
defaults:
  - override /env: demo
paradigm: online_rl
total_timesteps: 5000
objective: {component: learning_curve, params: {budget: "${total_timesteps}"}}
methods:
  params: {gamma: 0.9}
  Inherited: {agent: demo/agent, model: demo/model, lr: 0.5}
"""
NESTED = """# @package _global_
total_timesteps: 7000
save_models: false
"""
TRIAL = """# @package _global_
defaults: [_self_]
description: a trial
total_timesteps: 9000
env: {num_envs: 4}
methods:
  Inherited: {lr: 0.1}
"""
REL = "experiment/group/nested/trial.yaml"


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    paths = WorkspacePaths(tmp_path)
    files = {"env/demo.yaml": "name: Demo-v0\nnum_envs: 1\nhorizon: 200\n", "env/other.yaml": "name: Other-v0\n",
             "paradigms/online_rl.yaml": "training: {budget: timesteps}\n",
             "experiment/group/_base.yaml": BASE, "experiment/group/nested/_base.yaml": NESTED, REL: TRIAL}
    for name, text in files.items():
        path = paths.config_location(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return paths


def test_nested_parents_and_profiles_reach_the_file_with_their_sources(paths):
    found = inherited_config(REL, ["_self_"], workspace=paths)
    assert found.error == ""
    assert found.values["paradigm"] == "online_rl"
    assert found.values["total_timesteps"] == 7000 and found.values["save_models"] is False
    assert found.values["env"] == {"name": "Demo-v0", "num_envs": 1, "horizon": 200}
    assert found.selections["env"] == "demo"
    assert found.sources["total_timesteps",] == "experiment/group/nested/_base.yaml"
    assert found.sources["paradigm",] == "experiment/group/_base.yaml"
    assert found.sources["env", "horizon"] == "env/demo.yaml"
    assert "experiment_id" not in found.values and "hydra" not in found.values


def test_the_files_own_settings_over_what_it_inherits_are_the_launch(paths):
    own = yaml.safe_load(TRIAL)
    found = inherited_config(REL, own.pop("defaults"), workspace=paths)
    launch = OmegaConf.to_container(compose_experiment("group/nested/trial", workspace=paths).cfg, resolve=False)
    for key in ("hydra", "experiment_name", "experiment_id", "group"):
        launch.pop(key)
    assert deep_merge(found.values, own) == launch
    # A reference shows what it means in this file, not in the parent that wrote it.
    assert found.resolved(own)["objective"]["params"]["budget"] == 9000
    assert found.values["objective"]["params"]["budget"] == "${total_timesteps}"


def test_a_files_own_selection_does_not_hide_what_its_parents_select(paths):
    found = inherited_config(REL, [{"override /env": "other"}], workspace=paths)
    assert found.selections["env"] == "demo" and found.values["env"] == {"name": "Other-v0"}


def test_an_unusable_selection_keeps_everything_else(paths):
    found = inherited_config(REL, [{"override /site": "nowhere"}], workspace=paths)
    assert "site/nowhere" in found.error and "theta://" not in found.error
    assert found.values["total_timesteps"] == 7000 and found.selections["env"] == "demo"
    missing = inherited_config(REL, ["/experiment/gone/parent"], workspace=paths)
    assert "experiment/gone/parent" in missing.error and missing.values == {}


def test_naming_group_defaults_is_reported_not_composed(paths):
    found = inherited_config(REL, ["/experiment/group/_base", "_self_"], workspace=paths)
    assert "applies to the experiments below it on its own" in found.error


def test_a_group_defaults_file_inherits_from_the_folders_above_it(paths):
    found = inherited_config("experiment/group/nested/_base.yaml", [], workspace=paths)
    assert found.values["paradigm"] == "online_rl" and found.values["total_timesteps"] == 5000
    assert found.sources["paradigm",] == "experiment/group/_base.yaml"


def test_adding_group_defaults_to_a_folder_reaches_its_experiments(paths):
    first = inherited_config(REL, ["_self_"], workspace=paths)
    assert "description" not in first.values
    (paths.experiments / "_base.yaml").write_text("# @package _global_\ndescription: everything\n")
    assert inherited_config(REL, ["_self_"], workspace=paths).values["description"] == "everything"


def test_results_follow_edits_to_a_parent(paths):
    defaults = ["_self_"]
    first = inherited_config(REL, defaults, workspace=paths)
    assert inherited_config(REL, defaults, workspace=paths) is first
    (paths.experiments / "group/_base.yaml").write_text(BASE.replace("online_rl", "offline_rl"))
    assert inherited_config(REL, defaults, workspace=paths).values["paradigm"] == "offline_rl"


def test_leaves_keep_empty_mappings():
    assert dict(leaves({"a": {"b": 1, "c": {}}, "d": []})) == {("a", "b"): 1, ("a", "c"): {}, ("d",): []}


@pytest.fixture
def viewer(paths):
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication
    from frontend.config_panel.catalogs import invalidate_config_tree
    from frontend.config_viewer import ConfigViewer
    app = QApplication.instance() or QApplication([])
    invalidate_config_tree()
    widget = ConfigViewer(workspace=paths)
    widget.load_file(paths.config_location(REL), REL)
    yield widget
    widget.close()
    app.processEvents()
    invalidate_config_tree()


def listed(widget):
    from PyQt6.QtWidgets import QLabel
    return {row.property("inheritedPath"): row.text() for row in widget.findChildren(QLabel) if row.property("inheritedPath")}


def test_panel_lists_every_inherited_setting_and_changes_nothing(viewer, paths):
    from PyQt6.QtWidgets import QLabel, QToolButton
    assert listed(viewer) == {}  # collapsed until opened
    viewer.findChild(QToolButton, "inheritedSettingsToggle").click()
    rows = listed(viewer)
    assert rows["env.horizon"] == "200" and rows["methods.Inherited.agent"] == "demo/agent"
    assert rows["objective.params.budget"] == "9000" and rows["save_models"] == "false"
    # What the file sets itself is not inherited.
    assert not {"total_timesteps", "env.num_envs", "methods.Inherited.lr"} & rows.keys()
    assert "experiment/group/nested/_base.yaml" in {text.text() for text in viewer.findChildren(QLabel)}
    assert viewer.raw_data == yaml.safe_load(TRIAL) and not viewer.is_dirty


def test_panel_fields_show_launched_values_and_where_they_come_from(viewer):
    from frontend.config_panel.controls import ParameterLabel
    viewer.raw_data.pop("total_timesteps")
    viewer.view_mode = "resolved"
    viewer._render_boxes()
    assert viewer.spin_timesteps.value() == 7000
    caption = next(c for c in viewer.findChildren(ParameterLabel) if c.property("parameterIdentity") == '["total_timesteps"]')
    assert caption.toolTip() == "Inherited from experiment/group/nested/_base.yaml"
    # A setting that nothing sets is absent, not shown with a made-up value.
    assert not any(c.property("parameterIdentity") == '["seed"]' for c in viewer.findChildren(ParameterLabel))


def test_overriding_an_inherited_setting_writes_only_that_setting(viewer, paths):
    from PyQt6.QtWidgets import QToolButton
    viewer.findChild(QToolButton, "inheritedSettingsToggle").click()
    next(b for b in viewer.findChildren(QToolButton) if b.toolTip() == "Set env.horizon in this file").click()
    assert "env.horizon" not in listed(viewer)
    assert viewer.save_to_disk()
    assert (paths.config_location(REL)).read_text() == TRIAL.replace("{num_envs: 4}", "{num_envs: 4, horizon: 200}")


def test_panel_reports_a_parent_it_cannot_compose(viewer):
    from PyQt6.QtWidgets import QLabel
    viewer.raw_data["defaults"] = ["/experiment/gone/parent"]
    viewer._render_boxes()
    assert "experiment/gone/parent" in viewer.findChild(QLabel, "inheritanceError").text()
    assert viewer.raw_data["total_timesteps"] == 9000


def test_a_method_keeps_its_inherited_components(viewer):
    from PyQt6.QtWidgets import QComboBox, QLineEdit
    agent = viewer.findChild(QComboBox, "methodAgent_Inherited") or viewer.findChild(QLineEdit, "methodAgent_Inherited")
    assert (agent.currentText() if isinstance(agent, QComboBox) else agent.text()) == "demo/agent"
    # Overriding one of its agent's settings still leaves the agent inherited.
    viewer.raw_data["methods"]["Inherited"] = {"agent": {"clip": 2}}
    viewer._render_boxes()
    agent = [w for kind in (QComboBox, QLineEdit) for w in viewer.findChildren(kind, "methodAgent_Inherited")][-1]
    assert (agent.currentText() if isinstance(agent, QComboBox) else agent.text()) == "demo/agent"
    viewer.raw_data["methods"]["Inherited"] = {"lr": 0.1}
    assert viewer._effective_method("Inherited")["lr"] == 0.1 and viewer._effective_method("Inherited")["gamma"] == 0.9


def test_the_panel_lists_the_verifiers_problems_and_marks_their_fields(paths):
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # noqa: F841
    from frontend.config_panel.controls import ParameterLabel
    from frontend.config_viewer import ConfigViewer
    viewer = ConfigViewer(workspace=paths)
    viewer.auto_save = False
    viewer.load_file(paths.config_location(REL), REL)
    problem = {"stage": "validation", "message": "total_timesteps: must be at least 1.", "problem": "must be at least 1.",
               "path": ["total_timesteps"], "source": ""}
    in_parent = {"stage": "validation", "message": "x", "problem": "unknown setting.", "source": "experiment/group/_base.yaml",
                 "path": ["methods", "Inherited", "agent", "typo"]}
    marked = lambda: [c.text() for c in viewer.container.findChildren(ParameterLabel) if c.property("problem")]

    viewer.set_problems([problem, in_parent])
    text = viewer.problems_label.text()
    assert "total_timesteps: must be at least 1." in text
    assert "agent.typo in Inherited: unknown setting. Set in experiment/group/_base.yaml." in text
    assert marked() == ["Total Timesteps"]
    viewer._render_boxes()
    assert marked() == ["Total Timesteps"]  # a redraw keeps the marks
    assert not viewer.is_dirty and viewer.save_to_disk()  # problems never prevent saving

    viewer.set_problems([])
    assert marked() == [] and viewer.problems_label.isHidden()
