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

    def test_runs_of_a_stroke_cover_every_point_and_join(self):
        from frontend.charts.strokes import RUN, runs
        for count in (2, RUN, RUN + 1, RUN + 2, 5 * RUN + 3):
            points = [QPointF(i, i % 3) for i in range(count)]
            pieces = list(runs(points))
            self.assertEqual([p for i, piece in enumerate(pieces) for p in piece[bool(i):]], points)
            self.assertTrue(all(a[-1] == b[0] for a, b in zip(pieces, pieces[1:])))


if __name__ == "__main__":
    unittest.main()
