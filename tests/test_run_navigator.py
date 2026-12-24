import os
import sys
import tempfile
import unittest
from pathlib import Path
import pytest

pytest.importorskip("PyQt6")

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
app = QApplication.instance() or QApplication(sys.argv[:1])

from frontend.app import Window
from frontend.model import Config, new_run


class TestRunNavigator(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        self.window = Window(self.data_dir)
        initial = new_run(Config(name="initial_run", env="test_env"))
        initial["metrics"] = [
            {"step": 0, "reward": 10.0, "entropy": 0.69},
            {"step": 100, "reward": 50.0, "entropy": 0.50},
        ]
        self.window.runs.append(initial)
        self.window.refresh_runs()
        self.window.select_run(initial)

    def tearDown(self):
        self.window.close()
        self.temp_dir.cleanup()

    def test_the_run_title_says_where_the_run_is_stored(self):
        """Hovering the run's name tells where its records are kept."""
        self.window.render_run()
        self.assertIn("jobs.db", self.window.run_title.toolTip())


if __name__ == "__main__":
    unittest.main()
