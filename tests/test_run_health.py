"""A run is called unhealthy for what stays wrong, never for one odd value or for having learned its task."""
import json
import random

import pytest

from frontend.live_run import LiveRun
from frontend.monitor.live_view import latest_problem
from frontend.run_health import share_done, warning
from frontend.telemetry_reader import Follower, Source


def judged(done=0.4, **metrics):
    run = LiveRun()
    for name, values in metrics.items():
        name = name.replace("__", "/")
        run.add([{"type": "metrics", "step": i, "data": {name: value}} for i, value in enumerate(values)], False)
    return warning(run.metrics, "eval/reward", done)


def noisy(level, scatter, count, seed=0):
    chance = random.Random(seed)
    return [level + chance.gauss(0, scatter) for _ in range(count)]


@pytest.mark.parametrize("metrics, said", [
    ({"train__loss": [0.1 * 1.1 ** i for i in range(150)]}, "train/loss is exploding"),
    ({"losses__entropy_loss": [-1.4] * 20 + [-0.001] * 40}, "exploration has collapsed"),
    ({"eval__reward": [0.0] * 12}, "has not improved since training began"),
    ({"eval__reward": [10, 200, 400, 480, 490, 480] + [10] * 14}, "fell from"),
])
def test_what_stays_wrong_is_said(metrics, said):
    assert said in judged(**metrics)


@pytest.mark.parametrize("metrics, done", [
    ({"train__loss": [1.0] * 60 + [5000.0] + [1.0] * 20}, 0.4),  # one spike
    ({"train__loss": [1e-6] * 40 + [1e-2] * 40}, 0.4),  # many times what it was, and still small
    ({"train__loss": [500.0] * 5 + [2.0] * 75}, 0.4),
    ({"losses__entropy_loss": [-1.4] * 20 + [-0.001] * 40}, 0.9),  # settled on what to do, late
    ({"losses__entropy_loss": [-1.4] * 20 + [-0.001] * 40}, None),
    ({"eval__reward": [10, 200, 400] + [500] * 20}, 0.9),  # solved, so it cannot improve
    ({"eval__reward": [0, 60, 100] + noisy(100, 30, 27)}, 0.9),
    ({"eval__reward": [0.0] * 9}, 0.9),  # too few to judge by
    ({"eval__reward": [0.0] * 12}, 0.1),
])
def test_what_is_normal_is_not(metrics, done):
    assert judged(done, **metrics) is None


def test_the_reader_tells_the_desktop_until_the_run_ends(tmp_path):
    folder = tmp_path / "version_0"
    folder.mkdir()
    records = [{"v": 1, "type": "start", "run": {}, "config": {"total_timesteps": 40}}]
    records += [{"v": 1, "type": "metrics", "step": i, "data": {"eval/reward": 0.0}} for i in range(21)]
    stream = folder / "events.jsonl"
    stream.write_text("".join(json.dumps(record) + "\n" for record in records))
    follower = Follower(Source(str(tmp_path)))
    follower.read()
    follower.judge()
    assert share_done(follower.run) == 0.5
    said = follower.update(frozenset())["state"]["warning"]
    assert latest_problem({"a": follower.run}) == ("a", {"level": "warning", "message": said})
    with open(stream, "a") as file:
        file.write(json.dumps({"v": 1, "type": "finish", "status": "completed"}) + "\n")
    follower.read()
    follower.judge()
    assert follower.update(frozenset())["state"]["warning"] is None


def test_what_training_reported_comes_before_what_its_curves_suggest():
    run, other = LiveRun(), LiveRun()
    run.warning = "looks wrong"
    other.add([{"type": "event", "t": 1.0, "level": "warning", "message": "loss is nan"}], False)
    assert latest_problem({"a": run, "b": other})[1]["message"] == "loss is nan"
