"""Refresh work scales with new telemetry, without losing chart state changes."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
app = QApplication.instance() or QApplication([])

from frontend.live_run import LiveRun
from frontend.monitor.live_view import ChartsView, SystemView
from monitor_host import log, logged, monitor_host


def settle(view):
    """Let the charts in view be found and redrawn, one at a time."""
    for _ in range(3):
        app.processEvents()
    while view._viewport_timer.isActive() or view._redrawing.isActive():
        app.processEvents()


def drawn(view, metric):
    """[(series, [(step, value), …]), …] as the chart of `metric` draws them."""
    return [(name, [(point["step"], point[metric]) for point in points])
            for name, points, _ in view.grid.cards[metric].chart.series]


def test_offscreen_charts_catch_up_when_scrolled_into_view():
    from frontend.monitor.workspace import MonitorWorkspace, embed_grid

    view = ChartsView()
    embed_grid(view)
    scroll = MonitorWorkspace(view)
    view.use_scroll_viewport(scroll)
    scroll.resize(640, 380)
    scroll.show()
    live = logged({"step": 1, **{f"custom/{i:02d}": i for i in range(24)}})
    view.show_lives({"agent": live})
    settle(view)
    chart = view.grid.charts()["custom/23"]
    assert not chart.series
    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
    settle(view)
    assert chart.series[0][1][-1]["custom/23"] == 23
    series = chart.series
    view.show_lives({"agent": live})
    settle(view)
    assert chart.series is series
    scroll.close()


def test_nested_monitor_groups_preserve_independent_collapse_states():
    from frontend.results.plot_grid import PlotGrid

    grid = PlotGrid()
    grid.configure(collapsible=True)
    metrics = ["blend/train/entropy", "blend/train/logic_1/weight_mean",
               "blend/eval/logic_1/weight_mean", "eval/reward"]
    grid.show_metrics(metrics)
    train = grid.cards[metrics[1]]
    evaluation = grid.cards[metrics[2]]
    grid.toggle_group("blend/train/logic_1")
    assert grid.grid.indexOf(train) == -1
    assert grid.grid.indexOf(evaluation) >= 0
    grid.toggle_group("blend")
    assert grid.grid.indexOf(evaluation) == -1
    grid.show_metrics(metrics + ["blend/eval/logic_2/weight_mean"])
    grid.toggle_group("blend")
    assert grid.grid.indexOf(train) == -1
    assert grid.grid.indexOf(evaluation) >= 0
    grid.toggle_group("blend/train/logic_1")
    assert grid.grid.indexOf(train) >= 0
    assert len(grid.cards) == len(metrics) + 1
    grid.close()


def test_charts_explain_metrics_in_the_words_of_the_components_that_log_them():
    run = logged({"step": 1, "custom/value": 2, "custom/other": 3, "unknown/value": 4, "eval/reward": 5})
    run.descriptions = [("custom/", "Namespace help"), ("custom/value", "Original meaning"),
                        ("eval/reward", "Mean episode reward")]
    view = ChartsView()
    view.show_lives({"a": run})
    assert "Original meaning" in view.grid.cards["custom/value"].chart.toolTip()  # the exact name wins
    assert "Namespace help" in view.grid.cards["custom/other"].chart.toolTip()
    assert "not provided" in view.grid.cards["unknown/value"].chart.toolTip()
    assert "Mean episode reward" in view.grid.cards["eval/reward"].chart.toolTip()
    run.descriptions = [("custom/value", "Updated meaning")]
    view.show_lives({"a": run})
    assert "Updated meaning" in view.grid.cards["custom/value"].chart.toolTip()
    view.close()


def test_a_chart_is_redrawn_only_when_its_curve_or_its_look_changes(monkeypatch):
    run = logged({"step": 2, "loss": 3}, {"step": 1, "loss": 4})
    view = ChartsView()
    view.show_lives({"a": run}, {"a": "#ffffff"}, True)
    chart = view.grid.cards["loss"].chart
    assert drawn(view, "loss") == [("a", [(1, 4), (2, 3)])]
    redrawn = []
    original = chart.set_series
    monkeypatch.setattr(chart, "set_series", lambda *args: (redrawn.append(args), original(*args)))
    run.add([{"type": "system", "data": {"cpu_percent": 50}}])
    view.show_lives({"a": run}, {"a": "#ffffff"}, True)
    assert not redrawn  # a resource sample changes no curve
    view.show_lives({"a": run}, {"a": "#000000"}, False)
    assert len(redrawn) == 1 and chart.series[0][2] == "#000000" and not chart.hold_y
    view._hide("loss")
    assert "loss" not in view.grid.charts()
    view._show_all()
    assert "loss" in view.grid.charts()
    log(run, {"step": 3, "loss": 2, "new_metric": 1})
    view.show_lives({"a": run})
    assert drawn(view, "loss") == [("a", [(1, 4), (2, 3), (3, 2)])]
    assert "new_metric" in view.grid.charts()
    run.clear()
    log(run, {"transitions": 10, "loss": 9})
    view.show_lives({"a": run})
    assert view.axis_name == "environment steps"
    assert drawn(view, "loss") == [("a", [(10, 9)])]
    view.show_lives({"a": logged({"step": 4, "loss": 8})})  # another run under the same name, as long
    assert drawn(view, "loss") == [("a", [(4, 8)])]
    view.show_lives({})
    assert not view.grid.charts()
    view.close()


def test_system_refresh_does_not_relayout_unchanged_metrics(monkeypatch):
    view = SystemView()
    run = LiveRun()
    run.system.append((10, {"cpu_percent": 20}))
    view.show_lives({"a": run, "empty": LiveRun()})
    layouts = []
    original = view.grid.set_metrics
    monkeypatch.setattr(view.grid, "set_metrics", lambda *args: (layouts.append(args), original(*args)))
    run.system.append((11, {"cpu_percent": 40}))
    view.show_lives({"a": run})
    assert not layouts
    assert view.grid.cards["system/cpu_percent"].chart.series[0][1][-1]["system/cpu_percent"] == 40
    run.system.append((12, {"rss_mb": 200}))
    view.show_lives({"a": run})
    assert len(layouts) == 1
    view.close()


def test_latest_problem_preserves_timestamp_and_tie_order():
    from frontend.monitor.live_view import latest_problem

    def reported(*events):
        live = LiveRun()
        live.add([{"type": "event", "level": level, "t": t} for level, t in events])
        return live

    first, second = reported(("error", 20), ("warning", 1)), reported(("info", 30), ("warning", 20))
    assert first.problem["t"] == 20  # an older warning that arrives later does not replace it
    assert latest_problem({"a": first, "b": second}) == ("b", second.events[-1])
    assert latest_problem({"a": first, "b": reported(("info", 30))}) == ("a", first.events[0])
    assert latest_problem({}) is None


def test_sparse_append_reuses_other_metric_and_handles_axis_changes():
    run = logged({'step': 2, 'loss': 3, 'accuracy': .5})
    view = ChartsView()
    view.show_lives({'a': run})
    unchanged = view.grid.cards['accuracy'].chart.series
    log(run, {'step': 1, 'loss': 4}, {'step': 2, 'loss': 2})
    view.show_lives({'a': run})
    assert view.grid.cards['accuracy'].chart.series is unchanged
    assert drawn(view, 'loss') == [('a', [(1, 4), (2, 3), (2, 2)])]
    log(run, {'transitions': 10, 'loss': 1})
    view.show_lives({'a': run})
    assert view.axis_name == 'environment steps'
    assert drawn(view, 'loss') == [('a', [(10, 1)])]
    other = logged({'step': 1, 'accuracy': .8})
    view.show_lives({'a': run, 'b': other})
    view.show_lives({'b': other})
    assert view.axis_name == 'logged step'
    assert set(view.grid.charts()) == {'accuracy'}
    assert drawn(view, 'accuracy') == [('b', [(1, .8)])]
    view.close()


def test_transitions_logged_late_do_not_mix_two_axes_in_one_curve():
    """The rows before the first `transitions` were placed by step, beside later ones placed by transitions."""
    run = logged({'step': 10, 'transitions': 4000, 'loss': 1}, {'step': 10, 'accuracy': .5},
                 {'step': 20, 'transitions': 8000, 'loss': 2})
    view = ChartsView()
    view.show_lives({'a': run})
    assert drawn(view, 'loss') == [('a', [(4000, 1), (8000, 2)])]
    log(run, {'step': 10, 'loss': 7})  # Lightning's repeat of a row, without its transitions
    view.show_lives({'a': run})
    assert drawn(view, 'loss') == [('a', [(4000, 1), (8000, 2)])]
    view.close()


def test_thinning_before_conversion_preserves_extrema_and_latest():
    from frontend.results.data import chart_points, thin, thin_xy
    points = [(i, float((i * 13) % 37)) for i in range(10001)]
    assert chart_points(thin_xy(points), 'loss') == thin(chart_points(points, 'loss'), 'loss')
    assert thin_xy(points)[-1] == points[-1]


def test_hidden_monitor_defers_scheduled_updates(monkeypatch):
    from frontend.monitor.panel import MonitorPanel
    panel = MonitorPanel(monitor_host(None))
    calls = []
    monkeypatch.setattr(panel, 'refresh_live', lambda: calls.append(True))
    panel.live_changed()
    assert not panel._refresh_timer.isActive()
    panel.show()
    assert panel._refresh_timer.isActive()
    panel.hide()
    panel._refresh_if_visible()
    assert calls == []
    panel.show()
    panel._refresh_if_visible()
    assert calls == [True]
    panel.close()


def test_a_late_value_is_placed_where_it_belongs_in_a_thinned_curve():
    from frontend.live_run import CURVE_POINTS

    run = logged(*({'step': i, 'loss': float(i % 17)} for i in range(2200)))
    assert len(run.points('loss')) <= CURVE_POINTS + 3
    log(run, {'step': 3, 'loss': -100.})
    view = ChartsView()
    view.show_lives({'a': run})
    [(_, points)] = drawn(view, 'loss')
    assert (3, -100.) in points and points == sorted(points, key=lambda point: point[0])
    view.close()


def test_a_run_is_thinned_as_saved_results_are():
    from frontend.live_run import CURVE_POINTS
    from frontend.results.data import thin_xy

    for count in (1200, 1201, 5000, 10001):
        points = [(float(i), float((i * 13) % 37)) for i in range(count)]
        run = logged(*({'step': x, 'loss': y} for x, y in points))
        assert run.points('loss') == thin_xy(points, CURVE_POINTS)
