"""System tray: closing the window while training hides ThetaIDE to the tray, so runs keep going."""

import sys
import tempfile
import time
from pathlib import Path

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon  # noqa: E402

QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
app = QApplication.instance() or QApplication(sys.argv[:1])

from frontend.app import Window  # noqa: E402
from frontend.tray import BADGE_COLORS, TrayController  # noqa: E402

RUNNING = {"job_id": "j1", "experiment_id": "cartpole_long", "status": "running"}


@pytest.fixture
def window(monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    quits = []
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: quits.append(True)))
    temp = tempfile.TemporaryDirectory()
    win = Window(Path(temp.name) / "runs")
    win.tray = TrayController(win)
    messages = []
    win.tray.icon.showMessage = lambda title, body, *args: messages.append((title, body))
    shutdowns = []
    real_shutdown = win.jobs.shutdown
    win.jobs.shutdown = lambda: (shutdowns.append(True), real_shutdown())
    win.show()
    app.processEvents()
    win.test_quits, win.test_messages, win.test_shutdowns = quits, messages, shutdowns
    yield win
    # Teardown runs before monkeypatch is undone: make the jobs idle so closing doesn't ask
    win.jobs.is_busy = lambda: False
    win.jobs.active_jobs = lambda: []
    win.tray = None
    win._quitting = True
    win.close()
    temp.cleanup()


def training(win, monkeypatch, busy=True):
    monkeypatch.setattr(win.jobs, "is_busy", lambda: busy)
    monkeypatch.setattr(win.jobs, "active_jobs", lambda: [dict(RUNNING)] if busy else [])


def test_clicking_the_tray_icon_reopens_the_window(window, monkeypatch):
    training(window, monkeypatch)
    window.settings_manager.set("sidebar", "reopen_panel", "terminal")
    window.tabs.setCurrentWidget(window.config_panel)
    window.tray.hide_to_tray()
    window.tray._on_activated(QSystemTrayIcon.ActivationReason.Trigger)
    assert window.isVisible()
    assert window.tabs.currentWidget() is window.terminal_panel


def test_show_from_tray_keeps_the_current_panel_when_set_to_last(window):
    window.settings_manager.set("sidebar", "reopen_panel", "last")
    window.tabs.setCurrentWidget(window.results_panel)
    window.showMinimized()
    window.tray.show_action.trigger()
    assert not window.isMinimized()
    assert window.tabs.currentWidget() is window.results_panel


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS reopen events use AppKit")
def test_macos_reopen_request_uses_the_live_workspace_preference(window, monkeypatch):
    from types import SimpleNamespace

    AppKit = pytest.importorskip("AppKit")
    from frontend.app import install_macos_reopen_delegate

    delegates = []
    native_app = SimpleNamespace(setDelegate_=delegates.append)
    monkeypatch.setattr(AppKit, "NSApplication", SimpleNamespace(sharedApplication=lambda: native_app))
    monkeypatch.setenv("QT_QPA_PLATFORM", "cocoa")
    delegate = install_macos_reopen_delegate()
    assert delegates == [delegate]
    delegate.reopen_window = window.show_window

    window.settings_manager.set("sidebar", "restart_panel", "results")
    window.settings_manager.set("sidebar", "reopen_panel", "terminal")
    window.tabs.setCurrentWidget(window.config_panel)
    assert delegate.applicationShouldHandleReopen_hasVisibleWindows_(None, True)
    app.processEvents()
    assert window.tabs.currentWidget() is window.terminal_panel


def test_terminal_notifications_reach_the_tray_from_a_hidden_shell(window):
    window.settings_manager.set("sidebar", "reopen_panel", "config")
    panel = window.terminal_panel
    terminal = panel.new_shell(output_only=True)
    panel.new_shell(output_only=True)
    assert terminal.isHidden()

    # tmux unwraps DCS passthrough and writes the bare OSC sequence to the client.
    # Split the first sequence as a PTY read can end in the middle of a notification.
    terminal.append_output("\x1b]777;notify;Task complete;")
    terminal.append_output("Forwarded through tmux\x07\x1b]9;Build finished\x1b\\")
    deadline = time.monotonic() + 10
    while len(window.test_messages) < 2 and time.monotonic() < deadline:
        QTest.qWait(10)

    assert window.test_messages == [
        ("Task complete", "Forwarded through tmux"),
        ("Terminal", "Build finished"),
    ]
    window.hide()
    window.tray.icon.messageClicked.emit()
    assert window.isVisible()
    assert window.tabs.currentWidget() is panel
    assert panel.terminal is terminal

    # The offscreen platform has no window manager to finish activating the window.
    app.setActiveWindow(None)
    panel.new_btn.setFocus()
    app.setActiveWindow(window)
    deadline = time.monotonic() + 5
    while not terminal.web_view.hasFocus() and time.monotonic() < deadline:
        QTest.qWait(10)
    assert terminal.web_view.hasFocus()

    result = []
    terminal.web_view.page().runJavaScript("""
        (() => {
            const received = [];
            const sendInput = window.bridge.send_input;
            window.bridge.send_input = data => received.push(data);
            const input = document.activeElement;
            input.dispatchEvent(new KeyboardEvent("keydown", {
                key: "b", code: "KeyB", ctrlKey: true, bubbles: true, cancelable: true
            }));
            window.bridge.send_input = sendInput;
            return [input === term.textarea, received];
        })();
    """, result.append)
    while not result and time.monotonic() < deadline:
        QTest.qWait(10)
    assert result == [[True, ["\x02"]]]


def test_quit_while_training_yes_stops_training_and_quits(window, monkeypatch):
    training(window, monkeypatch)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    window.quit_app()
    assert window.test_shutdowns and window.test_quits


def test_tray_menu_shows_what_is_training(window, monkeypatch):
    training(window, monkeypatch)
    window.tray.refresh()
    assert window.tray.status_action.text() == "Training: cartpole_long"
    assert window.tray.stop_action.isEnabled()
    assert "cartpole_long" in window.tray.icon.toolTip()


def badge_pixel(win, size=32):
    """Colour at the centre of the badge (bottom-right quarter) of the tray icon at `size`."""
    image = win.tray.icon.icon().pixmap(size, size).toImage()
    scale = image.width() / size
    return image.pixelColor(int(size * 0.75 * scale), int(size * 0.75 * scale)).name()


def test_icon_shows_a_badge_while_training(window, monkeypatch):
    assert window.tray.indicator == "idle"
    training(window, monkeypatch)
    window.tray.refresh()
    assert window.tray.indicator == "training"
    assert badge_pixel(window) == BADGE_COLORS["training"]
    training(window, monkeypatch, busy=False)
    window.tray.refresh()
    assert window.tray.indicator == "idle"
    assert window.tray.icon.icon().cacheKey() == window.tray._icons["idle"].cacheKey()


def test_icon_shows_a_queued_badge_while_the_queue_waits(window, monkeypatch):
    training(window, monkeypatch, busy=False)
    window.jobs.queue_order = ["j2"]
    window.jobs.queue_running = False
    window.tray.refresh()
    assert window.tray.indicator == "idle"  # paused queue: nothing will start on its own
    window.jobs.queue_running = True
    window.tray.refresh()
    assert window.tray.indicator == "queued"
    assert badge_pixel(window) == BADGE_COLORS["queued"]
    window.jobs.queue_running = False
    window.jobs.queue_order = []


def runner(window, monkeypatch, jobs, errors=None):
    """Answer the window's queue commands as the training runner would; returns the commands sent."""
    sent = []

    def submit(method, *args, done, **kwargs):
        sent.append((method, *args))
        if method == "snapshot":
            done({"jobs": jobs}, None)
        else:
            done(None, (errors or {}).get((method, *args)))
    monkeypatch.setattr(window, "_submit_queue_command", submit)
    return sent


def test_stop_all_pauses_the_queue_then_cancels_every_active_job(window, monkeypatch):
    sent = runner(window, monkeypatch, [{"job_id": "j1", "status": "running"}, {"job_id": "j2", "status": "pending"},
                                        {"job_id": "j3", "status": "completed"}])
    window.tray.stop_all()
    assert sent == [("pause_queue",), ("snapshot",), ("cancel", "j1"), ("cancel", "j2")]


def test_stop_all_reports_a_cancel_the_runner_refused(window, monkeypatch):
    sent = runner(window, monkeypatch, [{"job_id": "j1", "status": "running"}, {"job_id": "j2", "status": "running"}],
                  errors={("cancel", "j1"): "already finished"})
    reported = []
    monkeypatch.setattr(window, "_queue_action_result", lambda action, error: reported.append((action, error)))
    window.tray.stop_all()
    assert sent[-2:] == [("cancel", "j1"), ("cancel", "j2")]  # a refusal does not stop the rest
    assert reported == [("Stop all", "already finished")]


