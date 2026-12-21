"""Group defaults: one _base.yaml per experiment folder, at any depth, applied without being named."""
import pytest

from src.app.pipeline.compose import compose_experiment
from src.app.workspace import WorkspacePaths

GLOBAL = "# @package _global_\n"


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    paths = WorkspacePaths(tmp_path)
    write(paths, "env/demo.yaml", "name: Demo-v0\n")
    write(paths, "env/other.yaml", "name: Other-v0\n")
    write(paths, "experiment/_base.yaml", GLOBAL + "root_value: 1\n")
    write(paths, "experiment/A/_base.yaml", GLOBAL + "defaults:\n  - override /env: demo\na: 1\nb: 1\nc: 1\n")
    write(paths, "experiment/A/B/_base.yaml", GLOBAL + "b: 2\n")
    return paths


def write(paths, name, text):
    path = paths.config_location(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def composed(paths, name):
    return compose_experiment(name, workspace=paths).cfg


def test_every_folder_up_the_tree_applies_and_the_nearest_wins(paths):
    write(paths, "experiment/A/B/X.yaml", GLOBAL + "c: 3\n")
    cfg = composed(paths, "A/B/X")
    assert (cfg.root_value, cfg.a, cfg.b, cfg.c) == (1, 1, 2, 3)
    assert cfg.env.name == "Demo-v0"


def test_a_parent_beats_group_defaults_and_never_reapplies_its_own(paths):
    write(paths, "experiment/A/P.yaml", GLOBAL + "a: 5\n")
    write(paths, "experiment/A/B/X.yaml", GLOBAL + "defaults:\n  - /experiment/A/P\n  - _self_\nc: 3\n")
    cfg = composed(paths, "A/B/X")
    # P is in A, so on its own it would get b=1 from A/_base; X's nearer B/_base keeps b=2.
    assert (cfg.a, cfg.b, cfg.c) == (5, 2, 3)


def test_a_nearer_folder_can_select_another_profile(paths):
    write(paths, "experiment/A/B/_base.yaml", GLOBAL + "defaults:\n  - override /env: other\nb: 2\n")
    write(paths, "experiment/A/B/X.yaml", GLOBAL + "c: 3\n")
    assert composed(paths, "A/B/X").env.name == "Other-v0"


def test_naming_group_defaults_or_another_underscore_file_is_refused(paths):
    write(paths, "experiment/A/B/X.yaml", GLOBAL + "defaults:\n  - /experiment/A/_base\n  - _self_\n")
    with pytest.raises(Exception, match="applies to the experiments below it on its own"):
        composed(paths, "A/B/X")
    write(paths, "experiment/A/_protocol.yaml", GLOBAL + "a: 9\n")
    write(paths, "experiment/A/B/X.yaml", GLOBAL + "defaults:\n  - /experiment/A/_protocol\n  - _self_\n")
    with pytest.raises(Exception, match="other underscore files are not read"):
        composed(paths, "A/B/X")


def test_a_nested_folder_shows_its_group_defaults_and_new_experiments_inherit_them(paths):
    from frontend.config_model import ConfigTree, experiment_yaml, is_group_defaults_path
    assert is_group_defaults_path("experiment/A/B/_base.yaml") and is_group_defaults_path("experiment/_base.yaml")
    assert not is_group_defaults_path("experiment/A/_protocol.yaml")
    group = ConfigTree(paths.profiles, workspace=paths).group("A/B")
    assert group.has_base
    write(paths, "experiment/A/B/new.yaml", experiment_yaml("new", None))
    assert composed(paths, "A/B/new").b == 2
