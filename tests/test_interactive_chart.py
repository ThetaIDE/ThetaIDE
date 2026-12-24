import os
import unittest
import pytest

pytest.importorskip("PyQt6")

from PyQt6.QtCore import Qt, QPointF, QEvent
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication

# Headless platform setup for offscreen testing
os.environ["QT_QPA_PLATFORM"] = "offscreen"
QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
app = QApplication.instance() or QApplication([])

from frontend.charts.chart import Chart


class TestInteractiveChart(unittest.TestCase):
    def setUp(self):
        self.chart = Chart("reward", "Episode reward")
        self.chart.resize(400, 300)
        self.series_data = [
            ("ppo", [{"step": 0, "reward": 10.0}, {"step": 500, "reward": 25.0}, {"step": 1000, "reward": 45.0}], "primary")
        ]
        self.chart.set_series(self.series_data, xmax=1000)

    def test_mouse_tracking_enabled(self):
        self.assertTrue(self.chart.hasMouseTracking())
        self.assertIsNone(self.chart.hover_point)
        self.assertIsNone(self.chart.custom_x_range)

    def test_box_zoom_and_double_click_reset(self):
        # Press at (100, 100)
        press_ev = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(100, 100),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self.chart.mousePressEvent(press_ev)
        self.assertIsNotNone(self.chart.zoom_start)

        # Release at (260, 100)
        release_ev = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            QPointF(260, 100),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self.chart.mouseReleaseEvent(release_ev)
        self.assertIsNone(self.chart.zoom_start)
        self.assertIsNotNone(self.chart.custom_x_range)
        xlo, xhi = self.chart.custom_x_range
        self.assertTrue(0 <= xlo < xhi <= 1000)

        # Double click to reset
        dbl_ev = QMouseEvent(
            QEvent.Type.MouseButtonDblClick,
            QPointF(200, 100),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self.chart.mouseDoubleClickEvent(dbl_ev)
        self.assertIsNone(self.chart.custom_x_range)

    def test_single_point_render(self):
        """Ensure Chart renders cleanly with a single data point without crashing or errors."""
        from PyQt6.QtGui import QPixmap
        self.chart.set_series([("single", [{"step": 0, "reward": 31.5}], "primary")], xmax=640)
        pixmap = QPixmap(self.chart.size())
        pixmap.fill(Qt.GlobalColor.transparent)
        self.chart.render(pixmap)
        self.assertFalse(pixmap.isNull())

    def test_hovering_reuses_the_plot_picture_until_the_data_changes(self):
        self.chart.grab()
        layer = self.chart._layer
        self.chart.hover_point = (100, 100, 500, 25.0, "ppo", "primary")
        self.chart.grab()
        self.assertIs(self.chart._layer, layer)
        self.chart.set_series(self.series_data, xmax=2000)
        self.chart.grab()
        self.assertIsNot(self.chart._layer, layer)
        layer = self.chart._layer
        self.chart.show_future = True  # set directly by the live charts
        self.chart.grab()
        self.assertIsNot(self.chart._layer, layer)

    def many(self, count=20, value=0.0):
        """`count` curves; the same objects each time, as the monitor passes them."""
        return [(f"run {i}", [{"step": x, "reward": value + (x * (i + 1)) % 7} for x in range(0, 1000, 10)], "#83a598")
                for i in range(count)]

    def test_switching_a_curve_off_draws_only_its_group_again_and_looks_the_same(self):
        chart = self.chart
        chart.hold_y = True
        everything = self.many()
        chart.roster = tuple(name for name, _, _ in everything)
        chart.set_series(everything, xmax=1000)
        chart.grab()
        before, drawn = dict(chart._groups), []
        paint = chart._paint_curve
        chart._paint_curve = lambda painter, axes, name, *rest: (drawn.append(name), paint(painter, axes, name, *rest))
        fewer = everything[:7] + everything[8:]
        chart.set_series(fewer, xmax=1000)
        kept = chart.grab().toImage()
        self.assertEqual(drawn, ["run 6", "run 8", "run 9", "run 10", "run 11"])
        self.assertIs(chart._groups[0], before[0])
        chart.forget_pictures()
        self.assertEqual(chart.grab().toImage(), kept)  # as if every curve had been drawn again

    def test_a_patient_chart_draws_its_curves_over_several_turns(self):
        from frontend.charts.chart import Allowance
        chart = self.chart
        chart.patient = True
        chart.resize(500, 300)
        chart.show()
        everything = self.many()
        try:
            Allowance._until = 0.0  # this turn's time is up
            chart.set_series(everything, xmax=1000)
            chart.repaint()
            self.assertEqual(chart._groups, {})
            Allowance._next_turn()
            for _ in range(200):
                app.processEvents()
                if len(chart._groups) == 4:
                    break
            self.assertEqual(len(chart._groups), 4)
        finally:
            Allowance._until = None
            chart.hide()

    def test_switching_an_outlier_off_fits_a_held_axis_to_the_rest(self):
        chart = self.chart
        chart.hold_y, chart.zero_based = True, False
        near, far = self.many(3), self.many(1, value=1000.0)
        chart.set_series([*near, ("far", far[0][1], "#ffffff")])
        self.assertGreater(chart._y_extent()[1], 900)
        chart.set_series(near)
        self.assertLess(chart._y_extent()[1], 50)

    def test_runs_of_a_stroke_cover_every_point_and_join(self):
        from frontend.charts.strokes import RUN, runs
        for count in (2, RUN, RUN + 1, RUN + 2, 5 * RUN + 3):
            points = [QPointF(i, i % 3) for i in range(count)]
            pieces = list(runs(points))
            self.assertEqual([p for i, piece in enumerate(pieces) for p in piece[bool(i):]], points)
            self.assertTrue(all(a[-1] == b[0] for a, b in zip(pieces, pieces[1:])))


if __name__ == "__main__":
    unittest.main()
