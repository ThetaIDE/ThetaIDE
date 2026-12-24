"""Plot viewer: it draws the metrics CSV or image opened from disk."""

import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PyQt6.QtWidgets")
app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])

from PyQt6.QtGui import QPixmap  # noqa: E402

from frontend.plots import PlotViewer  # noqa: E402


@pytest.fixture
def viewer():
    viewer = PlotViewer()
    yield viewer
    viewer.deleteLater()


def drawn(viewer):
    return {name: points for name, points, _ in viewer.canvas.series}


def items(box):
    return [box.itemText(i) for i in range(box.count())]


def test_nothing_is_drawn_before_a_file_is_opened(viewer):
    assert drawn(viewer) == {}
    assert "Open a metrics CSV" in viewer.canvas.empty_text


def test_an_opened_csv_is_drawn_and_offers_its_columns_as_axes(viewer, tmp_path):
    path = tmp_path / "metrics.csv"
    path.write_text("step,reward,loss\n1,5,0.5\n2,6,0.25\n", encoding="utf-8")
    viewer.open_path(path)
    assert set(items(viewer.xaxis)) == set(items(viewer.yaxis)) == {"step", "reward", "loss"}
    viewer.xaxis.setCurrentText("step")
    viewer.yaxis.setCurrentText("loss")
    assert drawn(viewer) == {"metrics.csv": [(1.0, 0.5), (2.0, 0.25)]}
    assert "2 points" in viewer.caption.text()


def test_an_image_replaces_the_curves_until_a_csv_is_opened(viewer, tmp_path):
    image, table = tmp_path / "figure.png", tmp_path / "metrics.csv"
    pixmap = QPixmap(40, 30)
    pixmap.fill()
    assert pixmap.save(str(image))
    table.write_text("step,reward\n1,5\n2,6\n", encoding="utf-8")
    viewer.open_path(image)
    assert viewer.current_canvas() is viewer.image and "40 × 30" in viewer.caption.text()
    viewer.open_path(table)
    assert viewer.current_canvas() is viewer.canvas and list(drawn(viewer)) == ["metrics.csv"]


def test_a_long_legend_still_paints(viewer):
    series = [(f"run_with_a_long_name_{i}", [(1, i), (2, i + 1)], "#83a598") for i in range(12)]
    viewer.canvas.set_data(series, "step", "reward")
    viewer.resize(700, 500)
    assert len(viewer.canvas.series) == 12
    assert not viewer.canvas.grab().isNull()
