"""Configurable terminal shell: shell detection and parsing, venv activation, and the Settings page."""
import os
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    from frontend.app import Window
    from frontend.terminal.pty_session import (
        HAS_PTY,
        available_shells,
        parse_shell_command,
        venv_environment,
    )
    HAS_PYQT6 = True
except ImportError:
    HAS_PYQT6 = False
    HAS_PTY = False


def quoted_executable() -> str:
    """The interpreter path as a single shell word.

    Quoting is not Windows-specific: on POSIX, shlex splits an unquoted path
    containing a space into two words, so a checkout under something like
    "Application Support" makes the parser report it cannot find the program.
    Double quotes are understood on both platforms.
    """
    return f'"{sys.executable}"'

@unittest.skipIf(not HAS_PYQT6, "PyQt6 not installed in current environment")
class TestShellHelpers(unittest.TestCase):
    def test_empty_setting_means_auto_detect(self):
        self.assertIsNone(parse_shell_command(""))
        self.assertIsNone(parse_shell_command("   "))

    def test_unknown_program_falls_back(self):
        self.assertIsNone(parse_shell_command("no-such-shell-xyz --flag"))

    def test_absolute_path_with_arguments(self):
        self.assertEqual(parse_shell_command(f"{quoted_executable()} -i"), [sys.executable, "-i"])

    def test_detected_shells_round_trip_through_the_parser(self):
        shells = available_shells()
        self.assertTrue(shells, "no shell detected on this machine")
        for name, command in shells:
            argv = parse_shell_command(command)
            self.assertIsNotNone(argv, f"{name}: {command}")
            self.assertTrue(Path(argv[0]).is_file(), f"{name}: {argv[0]}")

    def test_venv_environment_puts_the_venv_first_on_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv = Path(tmp) / "venv"
            bin_dir = venv / ("Scripts" if sys.platform == "win32" else "bin")
            bin_dir.mkdir(parents=True)
            env = venv_environment(venv)
            self.assertEqual(env["VIRTUAL_ENV"], str(venv))
            self.assertTrue(env["PATH"].startswith(str(bin_dir) + os.pathsep))

    def test_missing_venv_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(venv_environment(Path(tmp) / "absent"), {})


@unittest.skipIf(not HAS_PYQT6, "PyQt6 not installed in current environment")
class TestTerminalSettings(unittest.TestCase):
    def setUp(self):
        # The window's job watcher can still be writing under jobs/ as it closes.
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.window = Window(Path(self.temp_dir.name))
        self.sm = self.window.settings_manager
        self.view = self.window.settings_view
        self.view.show_tab("terminal")

    def tearDown(self):
        self.window.close()
        self.temp_dir.cleanup()

    def test_defaults_auto_detect_shell_and_use_workspace_folder(self):
        command, cwd, env = self.window.terminal_config()
        self.assertIsNone(command)
        self.assertEqual(cwd, str(self.window.workspace_paths.root))
        self.assertTrue(self.sm.terminal_activate_venv)

    def test_settings_reach_the_terminal_config(self):
        folder = Path(self.temp_dir.name)
        self.sm.set("terminal", "shell", quoted_executable())
        self.sm.set("terminal", "cwd", str(folder))
        self.sm.set("terminal", "activate_venv", False)
        command, cwd, env = self.window.terminal_config()
        self.assertEqual(command, [sys.executable])
        self.assertEqual(Path(cwd), folder)
        self.assertEqual(env, {})

    def test_missing_start_folder_falls_back_to_workspace_folder(self):
        self.sm.set("terminal", "cwd", str(Path(self.temp_dir.name) / "gone"))
        self.assertEqual(self.window.terminal_config()[1], str(self.window.workspace_paths.root))

    def test_terminal_page_is_registered(self):
        self.assertIn("terminal", self.view.tab_buttons)
        self.assertIn("terminal", self.view.page_widgets)

    def test_shell_sidebar_toggle_hides_the_list_and_frees_its_space(self):
        panel = self.window.terminal_panel
        first = panel.new_shell(output_only=True)
        second = panel.new_shell(output_only=True)
        self.window.tabs.setCurrentWidget(panel)
        self.window.show()
        app.processEvents()
        slider = self.view.terminal_shell_sidebar_slider
        self.assertTrue(slider.isChecked())
        self.assertTrue(panel.shell_list.isVisible())
        width_with_sidebar = panel.stack.width()

        slider.click()
        app.processEvents()

        saved = tomllib.loads(self.sm.settings_path.read_text())
        self.assertFalse(saved["terminal"]["show_frame"])
        self.assertTrue(panel.shell_list.isHidden())
        self.assertEqual(panel.stack.width(), panel.width())
        self.assertGreater(panel.stack.width(), width_with_sidebar)
        self.assertEqual(panel.terminals, [first, second])
        self.assertIs(panel.terminal, second)

        self.sm.set("terminal", "show_frame", True)
        self.assertTrue(slider.isChecked())
        self.assertTrue(panel.shell_list.isVisible())
        self.assertEqual(panel.terminals, [first, second])

    def test_picking_a_detected_shell_saves_it(self):
        combo = self.view.terminal_shell_combo
        index = next(i for i in range(combo.count()) if combo.itemData(i))
        combo.setCurrentIndex(index)
        self.assertEqual(self.sm.terminal_shell, combo.itemData(index))
        self.assertFalse(self.view.terminal_shell_edit.isEnabled())

    def test_custom_command_is_saved_and_flagged_when_missing(self):
        combo = self.view.terminal_shell_combo
        combo.setCurrentIndex(combo.count() - 1)  # Custom command…
        self.assertTrue(self.view.terminal_shell_edit.isEnabled())
        self.view.terminal_shell_edit.setText("no-such-shell-xyz")
        self.view.terminal_shell_edit.editingFinished.emit()
        self.assertEqual(self.sm.terminal_shell, "no-such-shell-xyz")
        self.assertIn("not found", self.view.terminal_shell_status.text())

    def test_saved_custom_command_reloads_as_custom(self):
        self.view._load_terminal_shell("no-such-shell-xyz -x")
        combo = self.view.terminal_shell_combo
        self.assertEqual(combo.currentIndex(), combo.count() - 1)
        self.assertEqual(self.view.terminal_shell_edit.text(), "no-such-shell-xyz -x")

    def test_startup_command_saves_and_syncs_from_settings(self):
        edit = self.view.terminal_startup_command_edit
        self.assertEqual(edit.text(), "")
        edit.setText("  echo ready  ")
        edit.editingFinished.emit()
        saved = tomllib.loads(self.sm.settings_path.read_text())
        self.assertEqual(saved["terminal"]["startup_command"], "echo ready")
        self.assertEqual(edit.text(), "echo ready")

        self.sm.set("terminal", "startup_command", "")
        self.assertEqual(edit.text(), "")

    @unittest.skipIf(not HAS_PTY, "PTY not supported on current platform")
    def test_startup_command_runs_on_open_and_restart(self):
        self.sm.set("terminal", "shell", f"{quoted_executable()} -i")
        self.sm.set("terminal", "startup_command", "print('startup-' + 'ready')")
        panel = self.window.terminal_panel
        term = panel.terminal
        received = []
        term.pty.data_ready.connect(received.append)

        def wait_for(text):
            deadline = time.monotonic() + 10
            while text not in "".join(received) and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            self.assertIn(text, "".join(received))

        term._on_terminal_ready()
        wait_for("startup-ready")
        self.assertEqual("".join(received).count("startup-ready"), 1)

        received.clear()
        self.sm.set("terminal", "startup_command", "print('restart-' + 'ready')")
        with patch.object(term.pty, "write", wraps=term.pty.write) as write:
            self.view._restart_terminal()
            write.assert_called_once_with("print('restart-' + 'ready')\r")
        wait_for("restart-ready")
        self.assertNotIn("startup-ready", "".join(received))

        task = panel.new_shell(command=[sys.executable, "-i"], one_shot=True)
        with patch.object(task.pty, "write") as write:
            task._on_terminal_ready()
            write.assert_not_called()

    @unittest.skipIf(not HAS_PTY, "PTY not supported on current platform")
    def test_restart_uses_the_configured_shell_and_venv(self):
        venv = Path(self.temp_dir.name) / "venv"
        (venv / ("Scripts" if sys.platform == "win32" else "bin")).mkdir(parents=True)
        code = "import os; print('VENV=' + os.environ.get('VIRTUAL_ENV', ''))"
        term = self.window.terminal_panel.terminal
        term.configure(command=[sys.executable, "-c", code], cwd=self.temp_dir.name,
                       env=venv_environment(venv))
        received = []
        term.pty.data_ready.connect(received.append)
        term.restart_session()
        deadline = time.time() + 10
        while time.time() < deadline and f"VENV={venv}" not in "".join(received):
            app.processEvents()
            time.sleep(0.05)
        self.assertIn(f"VENV={venv}", "".join(received))
        term.pty.close()


if __name__ == "__main__":
    unittest.main()
