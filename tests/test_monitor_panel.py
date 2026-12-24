"""Training monitor panel (frontend/monitor): extracted from the main window, metric-agnostic."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytest.importorskip("PyQt6")

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtCore import QObject, QPoint, Qt, pyqtSignal  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
app = QApplication.instance() or QApplication(sys.argv[:1])

from frontend.app import Window  # noqa: E402
from frontend.model import disk_run  # noqa: E402
from frontend.monitor import MonitorPanel  # noqa: E402
from monitor_host import charted, logged, monitor_host  # noqa: E402


def settle(monitor):
    """Let the charts in view be found and redrawn, one at a time."""
    for _ in range(3):
        app.processEvents()
    while monitor.charts_view._viewport_timer.isActive() or monitor.charts_view._redrawing.isActive():
        app.processEvents()


def sb3_run():
    run = disk_run({
        "group": "sb3", "experiment_id": "cartpole_sb3_ppo", "metadata": {},
        "config": {"env": "cartpole", "seed": 1, "total_timesteps": 4000, "methods": {"ppo": {"agent": "sb3/ppo"}}},
        "agents": [{"name": "ppo", "started": "2026-10-08T10:00:00+00:00", "finished": "2026-10-08T10:02:00+00:00",
                    "training_time_seconds": 120.0, "timesteps": 4000, "best_reward": 80.0, "latest_reward": 80.0}],
        "finished": True,
    })
    return run


def test_monitor_breadcrumb_does_not_repeat_the_group_in_stamped_names():
    from frontend.monitor.panel import run_display_name
    assert run_display_name({"backend": {"group": "cartpole", "experiment_id": "cartpole/cartpole_stamp"}}) == "stamp"
    assert run_display_name({"backend": {"group": "g", "experiment_id": "experiment/20261115-120000"}}) == "experiment/20261115-120000"


def test_config_preview_is_nonmodal_and_follows_selected_run(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "config.yaml").write_text("method: ppo\n")
    (second / "config.yaml").write_text("method: dqn\n")
    host = monitor_host({"id": "first", "status": "running"}, run_folder=lambda run: tmp_path / run["id"])
    monitor = MonitorPanel(host)
    monitor.resize(900, 700)
    monitor.show()
    assert monitor.status_strip.badge.isHidden()
    assert monitor.run_caption.isHidden()
    QTest.mouseClick(monitor.yaml_button, Qt.MouseButton.LeftButton)
    assert monitor.yaml_overlay.isVisible()
    assert monitor.yaml_viewer.toPlainText().endswith("method: ppo\n")
    assert "Saved experiment configuration" in monitor.yaml_viewer.toPlainText()
    host.selected = {"id": "second", "status": "running"}
    host.runs = [host.selected]
    monitor.runs_changed()
    monitor.refresh_live()
    assert monitor.yaml_viewer.toPlainText().endswith("method: dqn\n")
    QTest.mouseClick(monitor, Qt.MouseButton.LeftButton)
    assert not monitor.yaml_overlay.isVisible()
    assert not monitor.yaml_button.isChecked()
    monitor.close()


def test_config_preview_follows_streaming_run_trial_and_seed(tmp_path):
    import yaml
    from frontend.live_run import LiveRun

    (tmp_path / "config.yaml").write_text("model: wrong-experiment-file\n")
    active = {"id": "active", "status": "running"}
    first, second = LiveRun(), LiveRun()
    for live, seed in ((first, 11), (second, 22)):
        live.add([{"type": "start", "run": {"pid": seed, "host": "worker", "version": f"seed_{seed}"},
                   "config": {"seed": seed, "agent": {"policy": "MlpPolicy"},
                              "model": {"name": "blendrl-dev"}}}])
    first_name = "BlendRL · study · trial 20 · seed 0"
    second_name = "BlendRL · study · trial 20 · seed 1"
    lives = {first_name: first, second_name: second}
    host = monitor_host({"id": "old", "status": "completed"}, lives, runs=[active], run_folder=lambda run: tmp_path)
    monitor = MonitorPanel(host)
    monitor.show()
    monitor.show_run_yaml()
    assert yaml.safe_load(monitor.yaml_viewer.toPlainText()) == first.config
    assert first_name in monitor.yaml_viewer.toPlainText()
    monitor.focus_agent(second_name)
    text = monitor.yaml_viewer.toPlainText()
    assert yaml.safe_load(text) == second.config
    assert second_name in text and "Pid: 22" in text
    second.add([{"type": "event", "kind": "model", "data": {
        "policy_class": "theta.ThetaActorCriticPolicy", "model_class": "blendrl.BlenderActorCritic",
        "model_components": ["symbolic.NSFReasoner", "neural.DNNModel"]}}])
    monitor.refresh_live()
    text = monitor.yaml_viewer.toPlainText()
    assert "Runtime policy_class: theta.ThetaActorCriticPolicy" in text
    assert "Runtime model_class: blendrl.BlenderActorCritic" in text
    assert "symbolic.NSFReasoner" in text
    assert yaml.safe_load(text) == second.config
    monitor.close()


def test_config_preview_does_not_replace_missing_process_config_with_experiment(tmp_path):
    (tmp_path / "config.yaml").write_text("model: misleading-parent-config\n")
    host = monitor_host({"id": "active", "status": "running"}, {"worker": logged({"step": 1, "loss": 1})},
                        run_folder=lambda run: tmp_path)
    monitor = MonitorPanel(host)
    monitor.show_run_yaml()
    text = monitor.yaml_viewer.toPlainText()
    assert "not been reported by this process" in text
    assert "misleading-parent-config" not in text
    monitor.close()


def test_config_preview_uses_process_from_focused_sweep(tuner_monitor_workspace):
    import yaml
    from frontend.live_run import LiveRun

    first, second = LiveRun(), LiveRun()
    first.add([{"type": "start", "config": {"model": "first"}}])
    second.add([{"type": "start", "config": {"model": "second"}}])
    lives = {"A · study-a · trial 1": first, "B · study-b · trial 2": second}
    paths, config = tuner_monitor_workspace
    studies = [("A", {"study": "study-a", "trials": [{"id": 1, "state": "running"}]}),
               ("B", {"study": "study-b", "trials": [{"id": 2, "state": "running"}]})]
    host = monitor_host({"id": "active", "status": "running", "config": config}, lives, studies, workspace_paths=paths)
    monitor = MonitorPanel(host)
    monitor.refresh_live()
    assert monitor.focus.source == "A · study-a · trial 1"
    monitor.focus_sweep("B:study-b")
    assert monitor.views.currentWidget() is monitor.sweep_view
    monitor.show_run_yaml()
    assert yaml.safe_load(monitor.yaml_viewer.toPlainText()) == second.config
    monitor.close()


def test_queue_preview_uses_process_cards_for_each_method():
    from frontend.live_run import LiveRun

    class Jobs(QObject):
        queue_changed = pyqtSignal(dict)

        def queue_state(self):
            return {"active": [{"job_id": "one", "experiment_id": "experiment", "status": "running",
                                "agents": ["ppo", "dqn"], "run_in_parallel": False}],
                    "queued": [{"job_id": "two", "status": "queued", "agents": ["sac"]}]}

    opened = []
    jobs = Jobs()
    live = LiveRun(budget=100)

    def reach(step, t):
        live.add([{"type": "metrics", "t": t, "step": step, "data": {}}, {"type": "metrics", "t": t, "step": step,
                                                                         "data": {"loss": 1.0}}])

    reach(0, 100.0)
    reach(40, 120.0)
    host = monitor_host(None, {"ppo": live}, jobs=jobs, run_for_job=lambda job_id: {"description": "My run"},
                        open_job=lambda job_id, method: opened.append((job_id, method)))
    monitor = MonitorPanel(host)
    monitor.resize(1000, 700)
    monitor.show()
    QTest.mouseClick(monitor.queue_button, Qt.MouseButton.LeftButton)
    assert list(monitor.queue_preview.cards) == ["one:ppo", "one:dqn", "two:experiment", "two:sac"]
    assert monitor.queue_preview.cards["one:ppo"].description.text() == "My run"
    assert monitor.queue_preview.cards["two:sac"].elapsed.text() == "Waiting"
    assert monitor.queue_preview.cards["one:ppo"].progress_fraction == 0.4
    assert monitor.queue_preview.cards["one:ppo"].speed.text() == "Speed: 2 steps/s"
    assert monitor.queue_preview.cards["one:ppo"].eta.text() == "Time left: 30s"
    assert monitor.queue_preview.cards["one:dqn"].speed.text() == "Speed: —"
    assert monitor.queue_overlay.width() == monitor.content.width() * 2 // 3
    assert monitor.queue_preview.cards["one:dqn"].progress_fraction is None
    assert monitor.queue_overlay.height() < monitor.content.height()
    reach(75, 137.5)
    monitor.queue_preview._update_times()
    assert monitor.queue_preview.cards["one:ppo"].progress_fraction == 0.75
    jobs.queue_changed.emit({})
    assert list(monitor.queue_preview.cards) == ["one:ppo", "one:dqn", "two:experiment", "two:sac"]
    QTest.mouseClick(monitor.queue_preview.cards["one:dqn"], Qt.MouseButton.LeftButton)
    assert opened == [("one", "dqn")]
    assert not monitor.queue_overlay.isVisible()
    QTest.mouseClick(monitor.queue_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(monitor, Qt.MouseButton.LeftButton)
    assert not monitor.queue_overlay.isVisible()
    monitor.close()


def test_queue_and_config_buttons_dismiss_open_menu_without_reopening():
    class Jobs(QObject):
        queue_changed = pyqtSignal(dict)

        def queue_state(self):
            return {"active": [], "queued": []}

    host = monitor_host(None, jobs=Jobs(), run_for_job=lambda _: None)
    monitor = MonitorPanel(host)
    monitor.resize(1000, 700)
    monitor.show()
    for opener, closer, overlay in ((monitor.queue_button, monitor.queue_button, monitor.queue_overlay),
                                    (monitor.queue_button, monitor.yaml_button, monitor.queue_overlay),
                                    (monitor.yaml_button, monitor.yaml_button, monitor.yaml_overlay),
                                    (monitor.yaml_button, monitor.queue_button, monitor.yaml_overlay)):
        QTest.mouseClick(opener, Qt.MouseButton.LeftButton)
        assert overlay.isVisible()
        QTest.mouseClick(closer, Qt.MouseButton.LeftButton)
        assert not monitor.queue_overlay.isVisible()
        assert not monitor.yaml_overlay.isVisible()
        assert not monitor.queue_button.isChecked()
        assert not monitor.yaml_button.isChecked()
    monitor.close()


def test_queue_card_receives_click_dispatched_through_window():
    class Jobs(QObject):
        queue_changed = pyqtSignal(dict)

        def queue_state(self):
            return {"active": [{"job_id": "job", "status": "running", "agents": ["ppo"]}]}

    opened = []
    host = monitor_host(None, jobs=Jobs(), run_for_job=lambda _: None, open_job=lambda *args: opened.append(args))
    monitor = MonitorPanel(host)
    monitor.resize(1000, 700)
    monitor.show()
    app.processEvents()
    button_position = monitor.queue_button.mapTo(monitor, monitor.queue_button.rect().center())
    QTest.mouseClick(monitor.windowHandle(), Qt.MouseButton.LeftButton, pos=button_position)
    app.processEvents()
    assert monitor.queue_overlay.isVisible()
    card = monitor.queue_preview.cards["job:ppo"]
    position = card.mapTo(monitor, card.rect().center())
    QTest.mouseClick(monitor.windowHandle(), Qt.MouseButton.LeftButton, pos=position)
    assert opened == [("job", "ppo")]
    assert not monitor.queue_overlay.isVisible()
    QTest.mouseClick(monitor.windowHandle(), Qt.MouseButton.LeftButton, pos=button_position)
    assert monitor.queue_overlay.isVisible()
    QTest.mouseClick(monitor.windowHandle(), Qt.MouseButton.LeftButton, pos=monitor.rect().topLeft())
    assert not monitor.queue_overlay.isVisible()
    assert not monitor.queue_button.isChecked()
    monitor.close()


class TestMonitorPanel(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.window = Window(Path(self.temp_dir.name))

    def tearDown(self):
        self.window.close()
        self.temp_dir.cleanup()

    def test_window_exposes_the_panel_widgets_under_their_old_names(self):
        monitor = self.window.monitor
        self.assertIsInstance(monitor, MonitorPanel)
        self.assertIs(self.window.monitor_panel, monitor)
        for name in MonitorPanel.EXPOSED:
            self.assertIs(getattr(self.window, name), getattr(monitor, name), name)

    def test_runner_metrics_use_generic_catalog_labels(self):
        run = sb3_run()
        self.window.runs.insert(0, run)
        self.window.refresh_runs()
        self.window.select_run(run)
        monitor = self.window.monitor
        self.assertIsNone(monitor.charts_view.grid.header)
        self.assertNotIn("eval", monitor.charts_view.grid.collapsed)


def test_monitor_header_and_legend_follow_run_and_method_colors(monkeypatch):
    from frontend.method_labels import method_colors
    from frontend.theme import BUILTINS, theme_color

    monkeypatch.setattr(app, "theta_theme", BUILTINS["Nord"], raising=False)
    run = sb3_run()
    run["status"] = "running"
    run["backend"]["agents"] = ["ppo", "dqn"]
    dqn = logged({"step": 1, "eval/reward": 42.0})
    host = monitor_host(run, {"dqn": dqn}, queue_running=False, jobs=Mock(store_path="jobs.db"))
    monitor = MonitorPanel(host)
    monitor.resize(960, 700)
    monitor.show()
    monitor.render()
    monitor.refresh_live()
    settle(monitor)
    assert monitor.run_title.text() == "sb3 / cartpole_sb3_ppo"
    legend = monitor.method_legend
    color = method_colors(["dqn"], {})["dqn"]
    assert list(legend.chips()) == ["dqn"]
    swatch = legend.chips()["dqn"].icon().pixmap(10, 10).toImage()
    assert swatch.pixelColor(swatch.rect().center()).name() == theme_color(color)
    assert monitor.charts_view._series_colors["dqn"] == color
    reward = monitor.charts_view.grid.cards["eval/reward"].chart
    assert reward.series[0][0] == "dqn"
    assert theme_color(reward.series[0][2]) == theme_color(color)
    assert not monitor.charts_view.grid.lead_hidden
    host.lives["ppo · study · trial 1"] = dqn
    host.lives["ppo · study · trial 2"] = logged({"step": 1, "eval/reward": 10.0})
    monitor.focus_agent("ppo · study · trial 2")
    assert list(legend.chips()) == ["Trial 2"]
    assert list(monitor.view.shown) == ["ppo · study · trial 2"]
    monitor.focus_agent("dqn")
    assert monitor.charts_view._series_colors["dqn"] == color
    monitor.close()


def test_the_legend_draws_a_few_seeds_and_remembers_what_was_switched_for_each_run():
    run = sb3_run()
    run["status"] = "running"
    ppo = [f"group/experiment/ppo · seed {i}" for i in range(20)]
    dqn = "group/experiment/dqn · seed 0"
    lives = {name: logged({"step": 1, "eval/reward": 42.0}) for name in [ppo[0], *ppo[10:], *ppo[1:10], dqn]}
    for live in lives.values():
        live.add([{"type": "system", "t": 10, "data": {"cpu_percent": 20}}])
    host = monitor_host(run)
    host.monitored = load = Mock(side_effect=lambda run: ([], dict(lives), False))
    monitor = MonitorPanel(host)
    monitor.resize(960, 700)
    monitor.show()
    monitor.average_button.click()  # every run by itself
    app.processEvents()
    assert monitor.method_title.isHidden() and monitor.seed_title.isHidden()  # the legend has them
    legend = monitor.method_legend
    chips = legend.chips()
    assert {name: chip.text() for name, chip in chips.items()} == {"ppo": "ppo  5/20", "dqn": "dqn"}
    assert charted(monitor) == set(ppo[:5]) | {dqn}
    menu = chips["ppo"].menu()
    menu.aboutToShow.emit()
    rows = {row.text(): row for row in menu.actions()}
    assert [text for text, row in rows.items() if row.isChecked()] == [f"Seed {i}" for i in range(5)]

    load.reset_mock()
    rows["Seed 0"].trigger()
    rows["Seed 10"].trigger()
    app.processEvents()
    chosen = set(ppo[1:5]) | {ppo[10]}
    assert charted(monitor) == chosen | {dqn}
    system = monitor.system_view.grid.cards["system/cpu_percent"].chart
    assert {name for name, _, _ in system.series} == chosen | {dqn}
    QTest.mouseClick(chips["ppo"], Qt.MouseButton.LeftButton, pos=QPoint(12, chips["ppo"].height() // 2))
    assert charted(monitor) == {dqn} and not chips["ppo"].isChecked()
    chips["ppo"].click()  # on again as it was
    assert charted(monitor) == chosen | {dqn}
    load.assert_not_called()

    late = "group/experiment/ppo · seed 21"
    lives[late] = lives[ppo[0]]
    monitor.refresh_live()
    assert charted(monitor) == chosen | {dqn} and chips["ppo"].text() == "ppo  5/21"
    chips["dqn"].click()
    monitor.average_button.click()
    assert charted(monitor) == {f"{ppo[0].rpartition(' · seed')[0]} · average"}  # dqn stays off
    monitor.average_button.click()
    assert charted(monitor) == chosen
    host.selected = dict(run, id="different-experiment")
    monitor.refresh_live()
    assert charted(monitor) == set(ppo[:5]) | {dqn}
    host.selected = run
    monitor.refresh_live()
    assert charted(monitor) == chosen
    monitor.close()


def test_only_the_first_few_curves_are_drawn_until_more_are_switched_on():
    from frontend.monitor.legend import CURVES_SHOWN, first_shown

    def first(methods, seeds):
        return first_shown([[f"{m}/{s}" for s in range(seeds)] for m in range(methods)])

    assert len(first(1, 20)) == 5 and len(first(2, 8)) == 10
    assert first(5, 8) == {f"{m}/{s}" for m in range(5) for s in range(2)}
    assert len(first(30, 3)) == CURVES_SHOWN


def test_methods_without_room_on_the_legends_line_are_in_its_last_menu():
    run = sb3_run()
    run["status"] = "running"
    names = [f"a_long_method_name_{i}" for i in range(14)]
    monitor = MonitorPanel(monitor_host(run, {name: logged({"step": 1, "eval/reward": 1.0}) for name in names}))
    monitor.resize(700, 700)
    monitor.show()
    monitor.refresh_live()
    app.processEvents()
    legend = monitor.method_legend
    inside = [name for name, chip in legend.chips().items() if chip.isVisible()]
    assert 0 < len(inside) < len(names) and legend._more.isVisible()
    assert legend._more.geometry().right() <= legend.width()
    legend._more.menu().aboutToShow.emit()
    rows = legend._more.menu().actions()
    assert inside + [row.text() for row in rows] == names
    assert charted(monitor) == set(names[:12])
    rows[-1].trigger()
    assert charted(monitor) == {*names[:12], names[-1]}
    monitor.close()


def test_method_and_trial_dropdowns_route_multiple_sweeps(tuner_monitor_workspace):
    from frontend.live_run import LiveRun

    study = {"study": "search", "trials": [{"id": 1, "state": "running"},
                                             {"id": 2, "state": "complete"}]}
    other = {"study": "other", "trials": [{"id": 0, "state": "running", "execution_started": 1}]}
    active = "ppo · search · trial 1"
    completed = "ppo · search · trial 2"
    lives = {name: LiveRun() for name in (active, completed)}
    lives[active].add([{"type": "start"}])
    host = monitor_host(sb3_run(), lives, [("ppo", study), ("dqn", other)])
    host.selected["status"] = "running"
    host.workspace_paths, host.selected['config'] = tuner_monitor_workspace
    monitor = MonitorPanel(host)
    monitor.refresh_live()
    method_menu = monitor.method_button.menu()
    method_menu.popup(monitor.mapToGlobal(monitor.rect().center()))
    app.processEvents()
    actions = {action.text(): action for action in method_menu.actions()}
    monitor.refresh_live()
    assert method_menu.isVisible()
    assert method_menu.actions() == list(actions.values())
    method_menu.hide()
    assert set(actions) == {"ppo", "dqn"}
    assert monitor.method_button.text() == "ppo"
    assert monitor.trial_button.text() == "Trial 1"
    assert [a.text() for a in monitor.trial_button.menu().actions()] == ["Sweep", "Trial 1"]
    legend = monitor.method_legend
    assert list(legend.chips()) == ["Trial 1"]
    actions["dqn"].trigger()
    assert monitor.views.currentWidget() is monitor.sweep_view
    assert monitor.sweep_view.selector.currentData() == ("dqn", "other")
    actions = {action.text(): action for action in monitor.method_button.menu().actions()}
    actions["ppo"].trigger()
    assert monitor.method_button.text() == "ppo"
    assert monitor.trial_button.text() == "Sweep"
    trials = {a.text(): a for a in monitor.trial_button.menu().actions()}
    assert "Trial 2" not in trials
    trials["Trial 1"].trigger()
    assert monitor.views.currentWidget() is monitor.overview_page
    assert monitor.focus.source == active
    study["trials"][0]["state"] = "pruned"
    monitor.refresh_live()
    assert "Trial 1" not in [action.text() for action in monitor.trial_button.menu().actions()]
    assert not legend.chips()
    assert legend.isHidden()
    study["trials"][0]["state"] = "running"
    lives[active].finish = {"status": "failed"}
    monitor.refresh_live()
    assert "Trial 1" not in [action.text() for action in monitor.trial_button.menu().actions()]
    assert not legend.chips()
    assert active in lives  # history remains available from the sweep dashboard
    lives[active].finish = None
    monitor.refresh_live()
    assert list(legend.chips()) == ["Trial 1"]
    host.selected["status"] = "cancelled"
    monitor.refresh_live()
    assert list(legend.chips()) == ["Trial 1"]  # what was on screen when it stopped stays
    assert monitor.ended_run() is host.selected
    monitor.close()


def test_a_study_picked_in_the_dashboard_stays_picked(tuner_monitor_workspace):
    """The dashboard's own picker is one more way to change the monitor's one selection."""
    def study(name, trials=1):
        return {"study": name, "trials": [{"id": i, "state": "running", "execution_started": 1} for i in range(trials)]}

    host = monitor_host(sb3_run() | {"status": "running"}, studies=[("ppo", study("one")), ("dqn", study("two"))])
    host.workspace_paths, host.selected["config"] = tuner_monitor_workspace
    monitor = MonitorPanel(host)
    monitor.focus_sweep("ppo:one")
    picker = monitor.sweep_view.selector
    picker.setCurrentIndex(1)
    picker.activated.emit(1)  # what Qt sends when the user picks
    host.studies[1] = ("dqn", study("two", trials=2))  # its trials moved on
    monitor.refresh_live()
    assert picker.currentText() == "dqn · two" and monitor.method_button.text() == "dqn"
    assert monitor.sweep_view.table.rowCount() == 2
    monitor.close()


def test_sweep_queue_cards_keep_their_study_identity():
    from frontend.queue_panel import QueuePanel

    opened = []
    panel = QueuePanel(lambda *args: opened.append(args))
    panel.set_data({"active": [{"job_id": "job", "sweep_parent": True, "sweep_key": "ppo:search"},
                                {"job_id": "job", "sweep_parent": True, "sweep_key": "dqn:other"}]})
    QTest.mouseClick(panel.cards["job:dqn:other"], Qt.MouseButton.LeftButton)
    assert opened == [("job", "sweep:dqn:other")]
    panel.close()


@pytest.mark.parametrize("method, expected", [("ppo", "Overview"),
                                               ("ppo · search · trial 1", "Overview"),
                                               ("sweep:ppo:search", "Sweep"), ("", "Overview")])
def test_open_queue_job_switches_to_its_live_monitor(method, expected):
    run = {"id": "run"}
    monitor = SimpleNamespace(focus_agent=Mock(), focus_sweep=Mock())
    host = SimpleNamespace(run_for_job=lambda _: run, select_run=Mock(), monitor=monitor,
                           _set_monitor_active=Mock(), tabs=SimpleNamespace(setCurrentWidget=Mock()),
                           monitor_panel=object())
    Window.open_job(host, "job", method)
    host.select_run.assert_called_once_with(run)
    if expected == "Sweep":
        monitor.focus_sweep.assert_called_once_with("ppo:search")
    else:
        monitor.focus_agent.assert_called_once_with(method)
    host.tabs.setCurrentWidget.assert_called_once_with(host.monitor_panel)


def test_terminal_job_gets_a_run_record_the_monitor_opens():
    job = {"job_id": "terminal-1", "status": "running", "started": 1700000000.0,
           "request": {"source": "terminal"}, "experiment": "BlendRL/MountainCar/sweep",
           "group": "BlendRL", "experiment_id": "MountainCar/sweep", "agents": ["DNN"], "total_timesteps": 300000}
    monitor = SimpleNamespace(focus_agent=Mock(), focus_sweep=Mock())
    host = SimpleNamespace(runs=[], active_runs=[], persist=Mock(return_value=True), log=Mock(),
                           refresh_runs=Mock(), update_launch_state=Mock(), select_run=Mock(), monitor=monitor,
                           jobs=SimpleNamespace(job=lambda job_id: job if job_id == "terminal-1" else None),
                           _set_monitor_active=Mock(), tabs=SimpleNamespace(setCurrentWidget=Mock()),
                           monitor_panel=object())
    host.run_for_job = lambda job_id: Window.run_for_job(host, job_id)
    host.adopt_terminal_job = lambda job: Window.adopt_terminal_job(host, job)

    Window.on_job_changed(host, job)  # the runner announced a pipeline started from a terminal
    [run] = host.runs
    assert run["backend"]["job_id"] == "terminal-1" and run["status"] == "running" and run["origin"] == "cli"
    assert host.active_runs == [run] and run["config"]["total_timesteps"] == 300000
    Window.open_job(host, "terminal-1", "DNN")
    host.select_run.assert_called_once_with(run)
    assert len(host.runs) == 1

    desktop_job = {**job, "job_id": "desktop-1", "request": {}}
    assert Window.adopt_terminal_job(host, desktop_job) is None  # desktop launches create their own record


def test_monitor_title_selects_groups_and_running_or_queued_experiments():
    from copy import deepcopy

    first = sb3_run()
    first.update(id="first", status="running")
    second, third = deepcopy(first), deepcopy(first)
    second.update(id="second", status="queued")
    second["backend"]["experiment_id"] = "second"
    third["id"] = "third"
    third["backend"].update(group="other", experiment_id="third")
    host = monitor_host(first, runs=[first, second, third])
    monitor = MonitorPanel(host)

    def select(run):
        host.selected = run
        monitor.runs_changed()

    host.select_run = select
    monitor.runs_changed()
    def open_menu(button):
        menu = button.menu()
        menu.popup(monitor.mapToGlobal(monitor.rect().center()))
        app.processEvents()
        return menu

    assert monitor.run_title.buttons[0].text() == "sb3"
    menu = open_menu(monitor.run_title.buttons[-1])
    actions = menu.actions()
    assert len(actions) == 2
    monitor.runs_changed()
    assert menu.isVisible()
    assert menu.actions() == actions
    menu.hide()
    actions[1].trigger()
    assert host.selected is second
    assert monitor.run_title.buttons[-1].text() == "second"
    menu = open_menu(monitor.run_title.buttons[0])
    other_group = menu.actions()[1].menu()
    assert other_group is not None
    other_group.aboutToShow.emit()
    other_group.actions()[0].trigger()
    menu.hide()
    assert host.selected is third
    assert monitor.run_title.buttons[0].text() == "other"
    second["status"] = "completed"
    monitor.runs_changed()
    menu = open_menu(monitor.run_title.buttons[0])
    sb3_group = menu.actions()[0].menu()
    sb3_group.aboutToShow.emit()
    assert len(sb3_group.actions()) == 1
    sb3_group.actions()[0].trigger()
    menu.hide()
    assert host.selected is first
    monitor.close()


def test_a_split_launch_is_one_title_with_a_short_stamp_and_its_methods_to_pick():
    stamp = "415f3895" * 4
    run = sb3_run()
    run.update(id="launch", status="running")
    run["backend"].update(group="BlendRL", experiment_id=f"LunarLander/Demo Sweep/{stamp}",
                          agents=["Defer", "GateLR"])
    lives = {name: logged({"step": 1, "eval/reward": 1.0}) for name in ("Defer", "GateLR")}
    host = monitor_host(run, lives, queue_running=False, jobs=Mock(store_path="jobs.db"))
    monitor = MonitorPanel(host)
    monitor.render()
    monitor.refresh_live()
    assert [button.text() for button in monitor.run_title.buttons] == [
        "BlendRL", "LunarLander", "Demo Sweep", "415…",
    ]
    assert stamp in monitor.run_title.buttons[-1].toolTip()
    assert [action.text() for action in monitor.method_button.menu().actions()] == ["Defer", "GateLR"]
    monitor.method_button.menu().actions()[1].trigger()
    assert monitor.focus.source == "GateLR"
    assert monitor.method_title.isHidden()  # the legend says which methods there are
    monitor.show_run_yaml()
    source = monitor.yaml_source
    assert [source.itemText(i) for i in range(source.count())] == ["Defer", "GateLR"]
    assert source.currentText() == "GateLR"
    source.setCurrentIndex(0)
    source.activated.emit(0)
    assert monitor.focus.source == "Defer"
    monitor.close()


def test_play_queues_before_starting_and_opens_the_queued_monitor():
    calls = []
    job = {"job_id": "new"}
    plan = {"group": "g", "experiment_id": "new"}

    def prepare_launch(experiment, overrides, overwrite, active_jobs, callback):
        calls.append(("check", experiment, overwrite, active_jobs))
        callback(plan, None)

    host = SimpleNamespace(
        compose_valid=True,
        config=lambda: SimpleNamespace(name="new", overrides=lambda: []), current_experiment="g/new",
        unique_experiment_id=lambda name, is_recover=False: name + "/20261120-120000",
        backend=SimpleNamespace(prepare_launch=prepare_launch),
        jobs=SimpleNamespace(launch=Mock(side_effect=lambda *a, **kw: calls.append(("launch", kw)) or job),
                             launch_claims=lambda: [{"job_id": "old"}]),
        log=lambda *a: None, queued=lambda *a: calls.append(("record",)) or {"id": "new"},
        open_job=lambda *a: calls.append(("monitor",)),
        set_queue_running=lambda value: calls.append(("start", value)),
        statusBar=lambda: SimpleNamespace(showMessage=lambda *a: None),
        active_runs=[{"id": "already_running"}], launch_capacity=lambda: 1)
    host.add_to_queue = lambda **kw: Window.add_to_queue(host, **kw)
    Window.launch_training(host)
    # The launch check runs in the validation process; the runner receives its plan instead of
    # composing again on the GUI thread.
    assert calls == [("check", "g/new", False, [{"job_id": "old"}]),
                     ("launch", {"queue": True, "overwrite": False, "plan": plan}),
                     ("record",), ("monitor",), ("start", True)]


def test_a_refused_launch_check_is_reported_and_nothing_is_queued():
    reported, outcomes = [], []
    launch = Mock()
    host = SimpleNamespace(
        compose_valid=True,
        config=lambda: SimpleNamespace(name="new", overrides=lambda: []), current_experiment="g/new",
        backend=SimpleNamespace(prepare_launch=lambda *a: a[-1](None, "Results already exist for g/new")),
        jobs=SimpleNamespace(launch=launch, launch_claims=lambda: []),
        log=lambda *a: None, queued=lambda config, job, error: reported.append((job, error)),
        statusBar=lambda: SimpleNamespace(showMessage=lambda *a: None),
        unique_experiment_id=lambda name, is_recover=False: name)
    Window.queue_current(host, done=lambda run, error: outcomes.append((run, error)))
    launch.assert_not_called()
    assert reported == [(None, "Results already exist for g/new")]
    assert outcomes == [(None, "Results already exist for g/new")]


def test_agents_queue_labelled_variants_with_extra_overrides(monkeypatch):
    """A variant gets its own results folder and records its overrides; a refusal is raised when strict."""
    from src.app.services.config_service import LaunchError

    launches, persisted, outcomes = [], [], []
    def host(valid=True):
        return SimpleNamespace(
            compose_valid=valid, compose_error=None if valid else "[compose] bad key",
            config=lambda: SimpleNamespace(name="default_exp", overrides=lambda: []), current_experiment="g/cartpole",
            backend=SimpleNamespace(prepare_launch=lambda *a: a[-1]({"plan": True}, None)),
            jobs=SimpleNamespace(launch=Mock(side_effect=lambda *a, **kw: launches.append((a, kw)) or {"job_id": "j"}),
                                 launch_claims=lambda: []),
            log=lambda *a: None, queued=lambda *a: {"id": "r1"}, persist=lambda run: persisted.append(dict(run)) or True,
            open_job=lambda *a: None, set_queue_running=lambda value: None,
            statusBar=lambda: SimpleNamespace(showMessage=lambda *a: None),
            unique_experiment_id=lambda name, is_recover=False: name)

    Window.queue_current(host(), start=True, extra_overrides=["++model.use_edit=true"], label="edit on", strict=True,
                         done=lambda run, error: outcomes.append((run, error)))
    [(run, error)] = outcomes
    assert error is None
    (experiment, overrides), options = launches[0]
    assert experiment == "g/cartpole"
    assert overrides == ["++model.use_edit=true", "++experiment_id='cartpole-edit-on'"]
    assert options == {"queue": True, "overwrite": False, "plan": {"plan": True}}  # never replaces earlier results
    assert run["overrides"] == ["++model.use_edit=true"] and run["label"] == "edit on"
    assert persisted[-1]["label"] == "edit on"

    with pytest.raises(LaunchError, match="bad key"):
        Window.queue_current(host(valid=False), extra_overrides=["x=1"], label="off", strict=True)
    assert len(launches) == 1


def test_play_stays_enabled_when_training_capacity_is_full():
    from PyQt6.QtWidgets import QPushButton

    run = {"status": "running", "backend": {"experiment_id": "first"}}
    button = QPushButton()
    host = SimpleNamespace(active_runs=[run], active=run, compose_valid=True,
                           current_experiment="g/second", start_button=button, state_label=None)
    Window.update_launch_state(host)
    assert button.isEnabled()
    assert "queue" in button.toolTip()
    host.compose_valid = False
    Window.update_launch_state(host)
    assert not button.isEnabled()


@pytest.mark.parametrize("job_bucket", ["active", "queued"])
def test_queue_updates_restore_hidden_monitor_even_when_job_state_is_unchanged(job_bucket):
    from PyQt6.QtWidgets import QCheckBox, QWidget
    from frontend.sidetabs import SideTabs

    tabs = SideTabs()
    config, monitor = QWidget(), QWidget()
    tabs.addTab(config, "Config", tab_id="config")
    tabs.addTab(monitor, "Monitor", tab_id="monitor")
    slider = QCheckBox()
    host = SimpleNamespace(tabs=tabs, pane_sliders={"monitor": slider}, active_runs=[], runs=[],
                           _queue_has_active_jobs=None, queue_running=True,
                           run_for_job=lambda _: None, update_pane_sliders_state=Mock())
    host._set_monitor_active = lambda active: Window._set_monitor_active(host, active)
    data = {"running": True, "active": [], "queued": []}
    data[job_bucket] = [{"job_id": "job", "position": 0}]
    Window.on_queue_changed(host, data)
    assert tabs.is_tab_visible("monitor") and slider.isChecked()
    # Reproduce restored settings hiding the entry while its page is open.
    tabs.set_tab_visible("monitor", False)
    slider.setChecked(False)
    tabs.setCurrentWidget(monitor)
    Window.on_queue_changed(host, data)
    assert tabs.currentWidget() is monitor
    assert tabs.is_tab_visible("monitor") and slider.isChecked()
    tabs.close()


def test_loading_saved_layout_keeps_monitor_visible_during_active_work():
    from PyQt6.QtWidgets import QCheckBox, QWidget
    from frontend.sidetabs import SideTabs

    tabs = SideTabs()
    tabs.addTab(QWidget(), "Config", tab_id="config")
    tabs.addTab(QWidget(), "Monitor", tab_id="monitor")
    slider = QCheckBox()
    host = SimpleNamespace(tabs=tabs, pane_sliders={"monitor": slider}, _queue_has_active_jobs=True,
                           settings_manager=SimpleNamespace(sidebar_order=["config", "monitor"],
                                                            sidebar_visible=["config"], get=lambda *a, **kw: []),
                           update_pane_sliders_state=Mock(), log=Mock())
    Window.load_layout(host)
    assert tabs.is_tab_visible("monitor") and slider.isChecked()
    host.log.assert_not_called()
    tabs.close()


def test_all_runs_lists_every_active_run_and_a_click_goes_back_to_one():
    runs = [{"id": name, "status": "running", "backend": {"group": "g", "experiment_id": name, "agents": ["a"]}}
            for name in ("one", "two")]
    host = monitor_host(runs[0], {"a": logged({"step": 1, "loss": 1})}, runs=runs[:1])
    host.select_run = lambda run: setattr(host, "selected", run)
    panel = MonitorPanel(host)
    panel.refresh_live()
    assert panel.runs_button.isHidden()  # one run needs no list
    host.runs = runs
    panel.refresh_live()
    assert not panel.runs_button.isHidden() and panel.runs_button.text() == "All runs (2)"
    panel.runs_button.click()
    assert panel.views.currentWidget() is panel.runs_overview and panel.run_title.text() == "All runs"
    assert panel.yaml_button.isHidden() and panel.method_title.isHidden()
    assert all(field.isHidden() for field in panel.status_strip.fields.values())
    rows = panel.runs_overview
    assert [rows.topLevelItem(i).text(0) for i in range(rows.topLevelItemCount())] == ["g / one", "g / two"]
    rows.itemClicked.emit(rows.topLevelItem(1), 0)
    assert host.selected is runs[1] and panel.views.currentWidget() is panel.overview_page
    assert not panel.yaml_button.isHidden() and panel.run_title.text() != "All runs"
    panel.runs_button.click()
    host.runs = [runs[1]]  # the other one ended
    panel.refresh_live()
    assert not panel.runs_button.isChecked() and panel.views.currentWidget() is panel.overview_page
    panel.close()
