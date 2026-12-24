"""What the monitor shows is one function of the data and the user's pick."""
from types import SimpleNamespace

from frontend.live_run import LiveRun
from frontend.monitor.selection import PALETTE, Focus, monitor_view
from frontend.run_health import judged_metric
from monitor_host import logged


def running():
    return logged({"step": 1, "loss": 1})


def picks(choices):
    return [choice.text for choice in choices if choice.selected]


def study(name="search", *trials, **fields):
    return {"study": name, "trials": [{"id": i, "state": state, "execution_started": 1}
                                      for i, state in enumerate(trials)], **fields}


def test_the_first_process_is_shown_over_its_siblings_until_another_is_picked():
    lives = {"a": running(), "b": running(), "silent": LiveRun()}
    view = monitor_view(Focus(), "run", [], lives)
    assert view.focus == Focus("run", "a") and list(view.shown) == ["a", "b"] and view.on_top == "a"
    assert view.colors == {"a": PALETTE[0], "b": PALETTE[1]}
    view = monitor_view(view.methods[1].focus, "run", [], lives)
    assert view.on_top == "b" and picks(view.methods) == ["b"] and view.method == "b"
    assert view.colors == {"a": PALETTE[0], "b": PALETTE[1]}  # a pick never recolors


def test_a_pick_belongs_to_its_run_and_ends_with_its_process():
    lives = {"a": running(), "b": running()}
    assert monitor_view(Focus("other", "b"), "run", [], lives).focus.source == "a"
    lives["b"].add([{"type": "finish", "status": "completed"}])
    view = monitor_view(Focus("run", "b"), "run", [], lives)
    assert view.focus.source == "a" and list(view.lives) == ["a"]
    assert monitor_view(Focus("run", "a"), "run", [], {}).shown == {}


def test_a_pick_waits_for_the_reader_to_look_the_run_up():
    pick = Focus("run", "a · search · trial 1", "a:search")
    assert monitor_view(pick, "run", [], {}, pending=True).focus == pick
    assert monitor_view(pick, "run", [], {}).focus == Focus("run")


def test_a_tuned_method_opens_on_its_dashboard_and_lists_its_running_trials():
    studies = [("a", study("search", "complete", "running", "running"))]
    lives = {"a · search · trial 1": running(), "b": running()}  # trial 2 has not reported yet
    view = monitor_view(Focus(), "run", studies, lives)
    assert view.dashboard is None and view.trial == "Trial 1" and list(view.shown) == ["a · search · trial 1"]
    assert [choice.text for choice in view.trials] == ["Sweep", "Trial 1"]
    assert [choice.text for choice in view.methods] == ["a", "b"]
    view = monitor_view(view.methods[0].focus, "run", studies, lives)
    assert view.dashboard == "a:search" and picks(view.trials) == ["Sweep"]
    view = monitor_view(view.trials[1].focus, "run", studies, lives)
    assert view.dashboard is None and view.focus.source == "a · search · trial 1"


def test_the_seeds_of_a_trial_can_be_told_apart():
    studies = [("a", study("search", "running"))]
    lives = {f"a · search · trial 0 · seed {i}": running() for i in (3, 4)}
    view = monitor_view(Focus(), "run", studies, lives)
    assert view.trial == "Trial 0" and view.seed == "Seed 3"
    view = monitor_view(view.seeds[1].focus, "run", studies, lives)
    assert view.seed == "Seed 4" and list(view.shown) == ["a · search · trial 0 · seed 4"]


def test_a_study_ends_when_it_stops_or_none_of_its_trials_run():
    pick = Focus("run", None, "a:search")
    assert monitor_view(pick, "run", [("a", study("search", "running"))], {}).dashboard == "a:search"
    for over in (study("search", "running", stop_reason="trial_limit"), study("search", "complete")):
        view = monitor_view(pick, "run", [("a", over)], {"a · search · trial 0": running()})
        assert view.dashboard is None and view.studies == []


def done(live):
    live.add([{"type": "finish", "status": "completed"}])
    return live


def test_methods_are_compared_by_the_average_of_all_their_seeds():
    lives = {"a · seed 0": done(running()), "a · seed 1": running(), "a · seed 2": LiveRun(), "b": running(),
             "c · seed 0": done(running())}
    view = monitor_view(Focus(), "run", [], lives, averaged=True)
    assert view.averages == {"a · average": {name: lives[name] for name in ("a · seed 0", "a · seed 1")}}
    assert list(view.lives) == ["a · seed 1", "b"]  # only what still trains can be picked
    assert set(view.shown) == {"a · seed 0", "a · seed 1", "b", "c · seed 0"}  # a method that is done stays
    assert view.on_top == "a · average"
    assert view.colors == {"a · average": PALETTE[0], "a · seed 0": PALETTE[0], "a · seed 1": PALETTE[0],
                           "b": PALETTE[1], "c · seed 0": PALETTE[2]}


def test_nothing_is_averaged_once_nothing_trains():
    view = monitor_view(Focus(), "run", [], {f"a · seed {i}": done(running()) for i in range(2)}, averaged=True)
    assert view.averages == {} and view.shown == {}


def test_runs_are_judged_by_the_metric_they_name_or_their_evaluation_score():
    def run(*metrics, **config):
        return SimpleNamespace(metrics=dict.fromkeys(metrics), config=config)

    logged = "train/reward", "losses/value_loss", "eval/greedy_reward", "eval/reward"
    assert judged_metric({"a": run(*logged)}) == "eval/reward"
    assert judged_metric({"a": run(*logged[:3])}) == "eval/greedy_reward"
    assert judged_metric({"a": run(*logged, monitor_metric="train/reward")}) == "train/reward"
    assert judged_metric({"a": run(*logged, monitor_metric="absent")}) == "eval/reward"
    assert judged_metric({"a": run("losses/value_loss")}) is None
