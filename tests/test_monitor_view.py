"""What the monitor shows is one function of the data and the user's pick."""
from frontend.live_run import LiveRun
from frontend.monitor.selection import PALETTE, Focus, monitor_view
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
    assert view.focus == Focus("run", "a") and list(view.shown) == ["b", "a"]  # the last drawn is on top
    assert view.colors == {"a": PALETTE[0], "b": PALETTE[1]}
    view = monitor_view(view.methods[1].focus, "run", [], lives)
    assert list(view.shown) == ["a", "b"] and picks(view.methods) == ["b"] and view.method == "b"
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
