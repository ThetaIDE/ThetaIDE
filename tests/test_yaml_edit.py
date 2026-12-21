"""Edited configs keep every line the edit did not touch, and always load as the edited data."""
import copy
import random

import pytest
import yaml

from src.app.components.yaml_edit import edit_yaml, load_yaml, same_data

TEXT = """\
# @package _global_
# what this file is for
defaults:
- /experiment/group/parent
- override /env: demo/env   # the task
- _self_

total_timesteps: 2650000
resources:
  time: '24:00:00'  # ~140k samples/h

# The compared methods.
methods:
  # the reference
  PPO:
    agent: {name: demo/ppo, lr: 3e-4}
    sizes: [256, 256]  # both layers
  Ours:
    agent: demo/ppo

    # why this differs
    clip: 0.10
    notes: |
      first line
      second line
env: ${variants.${variant}.env}
last:
"""


def edited(change, text=TEXT):
    data = load_yaml(text)
    change(data)
    result = edit_yaml(text, data)
    assert same_data(yaml.safe_load(result), data)
    return result


def test_unchanged_data_returns_the_same_text():
    assert edit_yaml(TEXT, load_yaml(TEXT)) == TEXT
    assert edit_yaml("", {}) == "" and edit_yaml("# only a note\n", {}) == "# only a note\n"


@pytest.mark.parametrize("change,before,after", [
    (lambda d: d.update(total_timesteps=5), "total_timesteps: 2650000", "total_timesteps: 5"),
    (lambda d: d["resources"].update(time="12:00:00"), "'24:00:00'  # ~", "'12:00:00'  # ~"),
    (lambda d: d["methods"]["PPO"].update(sizes=[64]), "[256, 256]  # both", "[64]  # both"),
    (lambda d: d["methods"]["Ours"].update(clip=0.2), "clip: 0.10", "clip: 0.2"),
    (lambda d: d["defaults"][1].update({"override /env": "other"}), "demo/env   #", "other   #"),
    (lambda d: d.update(last=3), "last:\n", "last: 3\n"),
    (lambda d: d["methods"]["Ours"].pop("clip"), "    # why this differs\n    clip: 0.10\n", ""),
    (lambda d: d["defaults"].append({"override /site": "x"}), "- _self_\n", "- _self_\n- override /site: x\n"),
    (lambda d: d["defaults"].pop(1), "- override /env: demo/env   # the task\n", ""),
    (lambda d: d["methods"]["Ours"].update(notes="one"), "notes: |\n      first line\n      second line", "notes: one"),
    (lambda d: d["methods"]["PPO"]["agent"].update(clip=1), "{name: demo/ppo, lr: 3e-4}", "{name: demo/ppo, lr: 3e-4, clip: 1}"),
    (lambda d: d["resources"].update(cores=4), "samples/h\n", "samples/h\n  cores: 4\n"),
])
def test_an_edit_changes_only_its_own_lines(change, before, after):
    assert TEXT.count(before) == 1
    assert edited(change) == TEXT.replace(before, after)


def test_renaming_and_reordering_methods_carries_their_text():
    def rename(data):
        data["methods"] = {"PPO": data["methods"]["PPO"], "Renamed": data["methods"]["Ours"]}
    assert edited(rename) == TEXT.replace("  Ours:", "  Renamed:")

    def swap(data):
        data["methods"] = dict(reversed(data["methods"].items()))
    result = edited(swap)
    assert result.index("  Ours:") < result.index("  PPO:")
    assert "# why this differs\n    clip: 0.10\n" in result and "# both layers" in result


ANCHORED = """\
methods:
  A:
    agent: &shared
      name: demo/cql   # discrete
      lr: 0.1
    model: &net {size: 8}
  B:
    agent:
      <<: *shared
      steps: 5
    model: *net
"""


def test_entries_sharing_an_anchor_are_edited_separately():
    data = load_yaml(ANCHORED)
    data["methods"]["B"]["model"]["size"] = 16
    assert data["methods"]["A"]["model"]["size"] == 8
    assert edit_yaml(ANCHORED, data) == ANCHORED.replace("model: *net", "model:\n      size: 16")

    result = edited(lambda d: d["methods"]["B"]["agent"].update(lr=0.2), ANCHORED)
    assert "<<: *shared" in result and yaml.safe_load(result)["methods"]["A"]["agent"]["lr"] == 0.1


def test_editing_the_anchored_entry_leaves_the_others_as_they_were():
    result = edited(lambda d: d["methods"]["A"]["agent"].update(lr=0.9), ANCHORED)
    assert "# discrete" in result and "model: *net" in result
    assert yaml.safe_load(result)["methods"]["B"]["agent"] == {"name": "demo/cql", "lr": 0.1, "steps": 5}


@pytest.mark.parametrize("text", [TEXT, ANCHORED, "a: {b: [1, {c: 2}]}\nd:\n  - - 1\n    - 2\n", "x: &a 1\ny: *a\n"])
def test_any_edit_loads_as_the_edited_data(text):
    rng = random.Random(0)
    values = [0, False, None, 1e-5, "on", "24:00:00", "a: b", "one\ntwo", "", [], {}, [1, "x"], {"a": {"b": [{"c": 2}]}}, "# x"]

    def mappings(value):
        if isinstance(value, dict):
            yield value
        for child in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
            yield from mappings(child)

    for _ in range(400):
        data = load_yaml(text)
        for _ in range(rng.randint(1, 3)):
            target = rng.choice([m for m in mappings(data) if m] or [data])
            key = rng.choice(list(target) or ["first"])
            action = rng.randrange(4)
            if action == 0:
                target.pop(key, None)
            elif action == 1:
                target[key] = copy.deepcopy(rng.choice(values))
            elif action == 2:
                target[f"new{rng.randrange(5)}"] = copy.deepcopy(rng.choice(values))
            else:
                items = list(target.items())
                rng.shuffle(items)
                target.clear()
                target.update(items)
        assert same_data(yaml.safe_load(edit_yaml(text, data)) or {}, data)
