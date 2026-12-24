"""A monitor follows the current launch and drops completed training data."""
from types import SimpleNamespace

from PyQt6.QtWidgets import QApplication

from frontend.app import Window
from frontend.live_run import LiveRun
from frontend.model import Config, new_run
from frontend.monitor.panel import MonitorPanel
from monitor_host import charted, logged, monitor_host


def test_a_jobs_live_processes_are_those_that_reported_and_have_not_finished():
    active, finished, silent = logged({"step": 1, "loss": 1}), logged({"step": 1, "loss": 1}), LiveRun()
    finished.add([{"type": "finish", "status": "completed"}])
    host = SimpleNamespace(telemetry=SimpleNamespace(
        runs=lambda job_id: dict(active=active, finished=finished, silent=silent)))
    assert Window.job_lives(host, "j") == {"active": active}


def test_silent_processes_never_enter_monitor_legend_or_dropdown():
    app = QApplication.instance() or QApplication([])
    active = LiveRun()
    active.add([{"type": "start"}])
    run = new_run(Config(), simulated=False)
    run["backend"] = {"job_id": "j", "group": "g", "experiment_id": "e"}
    monitor = MonitorPanel(monitor_host(run, dict(active=active, silent=LiveRun())))
    monitor.refresh_live()
    assert [action.text() for action in monitor.method_button.menu().actions()] == ["active"]
    assert monitor.method_legend.names() == ("active",)
    monitor.close()
    assert app is not None


def test_a_finished_method_stays_beside_the_others_until_the_parent_finishes():
    app = QApplication.instance() or QApplication([])
    run = new_run(Config(), simulated=False)
    run["backend"] = dict(group="g", experiment_id="e", agents=["a", "b"])
    lives = {name: logged({"step": 1, "eval/reward": 2}) for name in ("a", "b")}
    monitor = MonitorPanel(monitor_host(run, lives))
    monitor.refresh_live()
    assert charted(monitor) == {"a", "b"}
    lives["a"].finish = {"status": "completed"}
    monitor.refresh_live()
    assert charted(monitor) == {"a", "b"}
    monitor.average_button.click()
    assert charted(monitor) == {"b"}  # every run that trains, and only those
    assert [a.text() for a in monitor.method_button.menu().actions()] == ["b"]
    run["status"] = "completed"
    monitor.refresh_live()
    assert charted(monitor) == {"a", "b"}  # it stays to be looked at, whole
    assert not monitor.status_strip.badge.isHidden() and monitor.status_strip.badge.text().lower() == "finished"
    assert monitor.active_runs() == [] and monitor.ended_run() is run
    other = dict(new_run(Config(), simulated=False), id="other", status="running",
                 backend=dict(group="g", experiment_id="next", agents=["c"]))
    monitor.host.runs.append(other)
    monitor.host.selected = other
    monitor.host.lives = {"c": logged({"step": 1, "eval/reward": 2})}
    monitor.refresh_live()
    assert charted(monitor) == {"c"} and monitor.ended_run() is None
    monitor.close()
    assert app is not None


def test_a_run_that_had_ended_before_is_not_brought_up():
    app = QApplication.instance() or QApplication([])
    run = dict(new_run(Config(), simulated=False), status="completed", backend=dict(group="g", experiment_id="e"))
    monitor = MonitorPanel(monitor_host(run, {"a": logged({"step": 1, "eval/reward": 2})}))
    monitor.refresh_live()
    assert charted(monitor) == set() and monitor.ended_run() is None
    monitor.close()
    assert app is not None


def test_the_legend_opens_a_method_to_its_seeds_and_a_finished_run_is_drawn_behind():
    app = QApplication.instance() or QApplication([])
    run = new_run(Config(), simulated=False)
    run["backend"] = dict(group="g", experiment_id="now")
    earlier = dict(new_run(Config(), simulated=False), id="earlier", status="completed")
    earlier["backend"] = dict(group="g", experiment_id="before")
    elsewhere = dict(earlier, id="elsewhere", backend=dict(group="other", experiment_id="x"))
    lives = {f"{method} · seed {i}": logged({"step": 1, "eval/reward": i}) for method in "ab" for i in range(2)}
    host = monitor_host(run, lives, finished={"a · seed 0": logged({"step": 1, "eval/reward": 9})})
    host.runs += [earlier, elsewhere]
    monitor = MonitorPanel(host)
    monitor.refresh_live()
    assert charted(monitor) == {"a · average", "b · average"}
    monitor.method_legend.switch_curve("a · seed 1", True)
    assert charted(monitor) == {"a · average", "a · seed 1", "b · average"}
    assert len(list(monitor._pin_choices())) == 1  # the one of the same group
    next(iter(monitor._pin_choices())).activate()
    assert list(monitor.charts_view._behind) == ["a"]
    monitor.average_button.click()
    assert charted(monitor) == set(lives)
    list(monitor._pin_choices())[0].activate()
    assert not monitor.charts_view._behind
    monitor.close()
    assert app is not None


def test_live_sweep_dashboard_keeps_completed_trials_in_results(tuner_monitor_workspace):
    app = QApplication.instance() or QApplication([])
    run = new_run(Config(), simulated=False)
    study = {"study": "s", "stop_reason": "running", "best_trial_id": 0, "trials": [
        {"id": 0, "state": "complete", "value": 3},
        {"id": 1, "state": "running", "execution_started": 1}]}
    host = monitor_host(run, studies=[("m", study)])
    host.workspace_paths, run['config'] = tuner_monitor_workspace
    monitor = MonitorPanel(host)
    monitor.focus_sweep("m:s")
    assert [t["id"] for _, s in monitor.sweep_view.studies for t in s["trials"]] == [0, 1]
    assert "Best 3" in monitor.sweep_view.summary.text()
    study["trials"][1].pop("execution_started")
    monitor.refresh_live()
    assert monitor.views.currentWidget() is monitor.overview_page
    assert monitor.method_button.isHidden()
    study["trials"][1]["execution_started"] = 1
    study["stop_reason"] = "trial_limit"
    monitor.refresh_live()
    assert monitor.views.currentWidget() is monitor.overview_page
    assert monitor.method_button.isHidden()
    monitor.close()
    assert app is not None
