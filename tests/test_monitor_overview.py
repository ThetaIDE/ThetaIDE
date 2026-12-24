"""One row for each run: how far it is, how long it has left, how it scores and what is wrong."""
import time

import os
import sys

import pytest

pytest.importorskip("PyQt6")
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
app = QApplication.instance() or QApplication(sys.argv[:1])

from frontend.live_run import LiveRun  # noqa: E402
from frontend.monitor.overview import RunsOverview, summarize  # noqa: E402


def process(reached, budget=100, score=None, ended=False, **state):
    run = LiveRun(budget=budget)
    run.add([{"type": "start", "run": {}, "config": {}},
             {"type": "metrics", "step": reached, "data": {"eval/reward": score or 0.0}}], False, now=time.time())
    run.ended = ended
    for name, value in state.items():
        setattr(run, name, value)
    return run


def test_progress_counts_what_is_done_and_what_has_not_started():
    seeds = {f"a · seed {i}": process(100, ended=True) for i in range(3)}
    row = summarize(seeds, waiting=17)
    assert row.fraction == 3 / 20 and row.state == "3 done  ·  17 waiting"
    row = summarize({**seeds, "a · seed 3": process(50)})
    assert row.fraction == 3.5 / 4 and row.state == "1 training  ·  3 done"


def test_progress_is_unknown_without_a_length_or_past_it():
    assert summarize({"a": process(50, budget=None)}).fraction is None
    assert summarize({"a": process(150)}).fraction is None
    assert summarize({"a": process(50, budget=None, config={"total_timesteps": 200})}).fraction == 0.25


def test_a_tuning_run_counts_its_trials():
    study = {"requested_trials": 10, "initial_trials": 1, "trials": [
        {"state": state} for state in ("complete", "complete", "pruned", "running")]}
    row = summarize({"a · s · trial 3": process(10)}, studies=[("a", study)])
    assert row.fraction == 0.2 and row.state == "1 training  ·  7 waiting"


def test_time_left_is_the_slowest_process_and_a_minimum_while_others_wait(monkeypatch):
    monkeypatch.setattr(LiveRun, "rate", lambda self: 1.0)
    processes = {"a": process(40), "b": process(70)}
    assert summarize(processes).left == "1m 00s"
    assert summarize(processes, waiting=1).left == "over 1m 00s"


def test_the_score_is_the_best_methods_average_over_its_seeds():
    row = summarize({"a · seed 0": process(1, score=10), "a · seed 1": process(1, score=30), "b": process(1, score=15)})
    assert row.score.startswith("a  20") and row.scores.index("a: 20") < row.scores.index("b: 15")


def test_silence_is_a_problem_only_where_news_would_arrive_by_itself():
    quiet = {"a": process(10, last_update=time.time() - 1e5)}
    assert summarize(quiet).problem == "a: no new data"
    assert summarize(quiet, synced=True).problem == ""
    warned = process(10)
    warned.add([{"type": "event", "t": 1.0, "level": "warning", "message": "looks wrong"}])
    assert summarize({"a": warned}, synced=True).problem == "a: looks wrong"


def test_a_run_that_reported_nothing_says_only_its_status():
    row = summarize({"a": LiveRun()}, status="queued")
    assert (row.state, row.fraction, row.left, row.score, row.problem) == ("Queued", None, "—", "—", "")


def test_rows_are_kept_as_they_change_and_a_click_opens_the_run():
    view, opened = RunsOverview(), []
    view.opened.connect(opened.append)
    view.show_runs([("1", "one", "This computer", summarize({"a": process(10)})),
                    ("2", "two", "cluster", summarize({"a": process(20)}))])
    row = view.topLevelItem(1)
    view.show_runs([("1", "one", "This computer", summarize({"a": process(10)})),
                    ("2", "two", "cluster", summarize({"a": process(30)}))])
    assert view.topLevelItem(1) is row and row.text(3) == "30%"
    view.itemClicked.emit(row, 0)
    assert opened == ["2"]
