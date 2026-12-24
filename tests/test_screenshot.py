"""`theta screenshot`: a picture of the real window that leaves settings, jobs and the workspace alone."""
import os
from pathlib import Path

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
pytest.importorskip("PyQt6")

import frontend.app  # noqa: E402, F401  (Qt's web engine sets its own variable when first imported)
from frontend import runner_client, screenshot  # noqa: E402
from src.app.user_settings import user_settings_path  # noqa: E402


def test_command_saves_the_panel_and_changes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(runner_client, "start_runner", lambda config: pytest.fail("a screenshot started the job runner"))
    settings = user_settings_path()
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text('[appearance]\ntheme = "Nord"\n')
    environment, output = dict(os.environ), tmp_path / "settings.png"
    assert screenshot.main(["settings", "--size", "1200x800", "--theme", "paper", "-o", str(output)]) == 0
    from PyQt6.QtGui import QImage
    image = QImage(str(output))
    assert (image.width(), image.height()) == (1200, 800)
    assert capsys.readouterr().out.strip() == str(output)
    assert settings.read_text() == '[appearance]\ntheme = "Nord"\n'
    assert dict(os.environ) == environment


def test_unknown_names_list_the_ones_that_exist(tmp_path, capsys):
    with screenshot.preview() as window:
        for call, expected in (
            (lambda: screenshot.open_panel(window, "nope"), "config"),
            (lambda: screenshot.open_panel(window, "results", "no/run"), "theta runs list"),
            (lambda: screenshot.open_panel(window, "monitor", "anything"), "config, results and settings"),
            (lambda: screenshot.show_tab(window, "nope"), "Tabs:"),
        ):
            with pytest.raises(ValueError, match=expected):
                call()
        screenshot.open_panel(window, "results")
        screenshot.show_tab(window, "files")


def test_jobs_cannot_start_from_a_preview():
    from src.app.services.config_service import LaunchError
    with screenshot.preview() as window, pytest.raises(LaunchError, match="Jobs are off"):
        window.jobs.start_queue()
    assert not Path(window.workspace_paths.data_dir).exists()
