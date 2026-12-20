"""System tray icon: closing the window while training hides ThetaIDE to the tray so runs keep going.

Training runs are children of the app (QProcess), so they only survive the window closing if the app
itself keeps running. The tray keeps it running, shows what is training, notifies when runs finish, and
offers Show / Stop all training / Quit.
"""
from __future__ import annotations

import logging
import sys
from uuid import uuid4

from PyQt6.QtCore import QEvent, QObject, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .app_icon import app_icon

# Badge in the icon's bottom-right corner: green while a run is training, blue while the queue waits to start
# the next job. No badge when idle.
BADGE_COLORS = {"training": "#2ea043", "queued": "#3b82f6"}
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64)
logger = logging.getLogger(__name__)


class _MacNotifications:
    """Notification Center bindings exported by the bundled macOS executable."""

    def __init__(self, open_notification):
        import ctypes

        native = ctypes.CDLL(None)
        callback_type = ctypes.CFUNCTYPE(None, ctypes.c_char_p)
        native.theta_notifications_set_callback.argtypes = [callback_type]
        native.theta_notifications_set_callback.restype = None
        self._send = native.theta_notifications_send
        self._send.argtypes = [ctypes.c_char_p] * 3
        self._send.restype = None
        self.close = native.theta_notifications_clear
        self.close.argtypes = []
        self.close.restype = None
        self._callback = callback_type(lambda key: open_notification(int(key.rsplit(b"-", 1)[1]) or None))
        native.theta_notifications_set_callback(self._callback)

    def send(self, title: str, body: str, shell_number: int | None):
        key = f"{uuid4().hex}-{shell_number or 0}"
        self._send(key.encode(), title.encode(), body.encode())


def badged_icon(base: QIcon, color: str) -> QIcon:
    """`base` with a status dot in the bottom-right corner, at every tray size.

    A transparent gap is cut around the dot rather than drawing a rim, so the dot stays round and separate
    from the logo's rounded corner at 16 px and reads on light and dark taskbars alike. The dot is sized and
    placed in whole pixels so small sizes stay crisp.
    """
    icon = QIcon()
    for size in ICON_SIZES:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        base.paint(painter, QRect(0, 0, size, size))
        diameter = 2 * round(size * 0.22)  # even, so the centre falls on a pixel boundary
        gap = max(1, round(size / 16))
        dot = QRectF(size - diameter, size - diameter, diameter, diameter)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.setBrush(QColor(0, 0, 0))
        painter.drawEllipse(dot.adjusted(-gap, -gap, gap, gap))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setBrush(QColor(color))
        painter.drawEllipse(dot)
        painter.end()
        icon.addPixmap(pixmap)
    return icon


class TrayController(QObject):
    _native_notification_clicked = pyqtSignal(object)

    def __init__(self, window, parent=None):
        super().__init__(parent or window)
        self.window = window
        base = app_icon()
        self._icons = {"idle": base, **{state: badged_icon(base, color) for state, color in BADGE_COLORS.items()}}
        self.indicator = "idle"
        self.icon = QSystemTrayIcon(base, self)
        self.icon.activated.connect(self._on_activated)
        self.icon.messageClicked.connect(self._on_message_clicked)
        self._message_shell = None
        self._notification_terminal = None
        self._mac_notifications = None
        window.installEventFilter(self)
        if sys.platform == "darwin" and QApplication.platformName() == "cocoa":
            try:
                # Let Qt process the AppKit callback and activation as separate events.
                self._native_notification_clicked.connect(self._open_notification, Qt.ConnectionType.QueuedConnection)
                self._mac_notifications = _MacNotifications(self._native_notification_clicked.emit)
            except AttributeError:
                logger.debug("Native notifications require the ThetaIDE app bundle")

        self.menu = QMenu()
        self.show_action = QAction("Show ThetaIDE", self.menu)
        self.show_action.triggered.connect(self.show_window)
        self.menu.addAction(self.show_action)
        self.menu.addSeparator()
        self.status_action = QAction("No training running", self.menu)
        self.status_action.setEnabled(False)
        self.menu.addAction(self.status_action)
        self.stop_action = QAction("Stop all training", self.menu)
        self.stop_action.triggered.connect(self.stop_all)
        self.menu.addAction(self.stop_action)
        self.menu.addSeparator()
        quit_action = QAction("Quit ThetaIDE", self.menu)
        quit_action.triggered.connect(self.window.quit_app)
        self.menu.addAction(quit_action)
        self.icon.setContextMenu(self.menu)

        window.jobs.job_changed.connect(self._on_job_changed)
        window.jobs.queue_changed.connect(lambda _state: self.refresh())
        window.terminal_panel.notification_requested.connect(self._notify_terminal)
        self.refresh()
        if self.available():
            self.icon.show()

    @staticmethod
    def available() -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    def keeps_running(self) -> bool:
        """Closing the window should hide it here: something is training, or the queue will start more."""
        jobs = self.window.jobs
        return self.available() and (jobs.is_busy() or (jobs.queue_running and bool(jobs.queue_order)))

    # ── Window ───────────────────────────────────────────────────────────────

    def hide_to_tray(self):
        self.window.hide()
        running = self._running_names()
        what = ", ".join(running) if running else "the job queue"
        self.notify("ThetaIDE is still training",
                    f"{what} keeps running in the background. Click the notification to reopen ThetaIDE.")

    def show_window(self):
        if self.window.isMinimized():
            self.window.setWindowState(self.window.windowState() & ~Qt.WindowState.WindowMinimized)
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def _notify_terminal(self, shell_number: int, title: str, body: str):
        self.notify(title, body, shell_number=shell_number)

    def notify(self, title: str, body: str, warning: bool = False, *, shell_number: int | None = None):
        """Show a desktop notification linked to this window and, when given, its shell."""
        if self._mac_notifications is not None:
            self._mac_notifications.send(title, body, shell_number)
            return
        if not self.available():
            return
        self._message_shell = shell_number
        icon = (QSystemTrayIcon.MessageIcon.Warning if warning
                else QSystemTrayIcon.MessageIcon.Information)
        if shell_number is not None:
            icon = self._icons["idle"]
        self.icon.showMessage(title, body, icon, 8000)

    def _on_message_clicked(self):
        shell_number = self._message_shell
        self._message_shell = None
        self._open_notification(shell_number)

    def _open_notification(self, shell_number: int | None):
        self.show_window()
        panel = self.window.terminal_panel
        if shell_number is not None and self.window.switch_to_pane("terminal"):
            for index, shell in enumerate(panel.terminals):
                if shell.shell_number == shell_number:
                    panel.set_current_shell(index)
                    break
        self._notification_terminal = panel.terminal if panel.isVisible() else None
        if self._notification_terminal is not None:
            QTimer.singleShot(0, self._restore_notification_focus)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.WindowActivate and self._notification_terminal is not None:
            QTimer.singleShot(0, self._restore_notification_focus)
        return super().eventFilter(watched, event)

    def _restore_notification_focus(self):
        terminal = self._notification_terminal
        if terminal is None or not self.window.isActiveWindow():
            return
        self._notification_terminal = None
        panel = self.window.terminal_panel
        if panel.isVisible() and panel.terminal is terminal:
            terminal.focus_terminal()

    def _on_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def stop_all(self):
        from .job_manager import ACTIVE_STATUSES

        submit = self.window._submit_queue_command
        pending = []
        failures = []

        def cancel_next(_result=None, error=None):
            if error:
                failures.append(error)
            if pending:
                submit("cancel", pending.pop(), done=cancel_next)
            elif failures:
                self.window._queue_action_result("Stop all", "; ".join(failures))

        def received(snapshot, error):
            if not error:
                pending.extend(job["job_id"] for job in reversed(snapshot["jobs"])
                               if job["status"] in ACTIVE_STATUSES)
            cancel_next(error=error)

        def paused(_result, error):
            if error:
                cancel_next(error=error)
            else:
                submit("snapshot", done=received)

        submit("pause_queue", done=paused)

    # ── Status ───────────────────────────────────────────────────────────────

    def _running_names(self) -> list[str]:
        return [job["experiment_id"] for job in self.window.jobs.active_jobs()]

    def refresh(self):
        jobs = self.window.jobs
        running = self._running_names()
        queued = len(jobs.queue_order)
        if running:
            status = f"Training: {', '.join(running)}"
        elif queued:
            status = f"{queued} queued" + ("" if jobs.queue_running else " (queue paused)")
        else:
            status = "No training running"
        if running and queued:
            status += f" · {queued} queued"
        self.status_action.setText(status)
        self.stop_action.setEnabled(bool(running) or (jobs.queue_running and bool(queued)))
        self.icon.setToolTip(f"ThetaIDE · {status}")
        indicator = "training" if running else ("queued" if jobs.queue_running and queued else "idle")
        if indicator != self.indicator:
            self.indicator = indicator
            self.icon.setIcon(self._icons[indicator])

    def _on_job_changed(self, job):
        self.refresh()

    def remove(self):
        """Take the icon out of the tray (the app is quitting)."""
        if self._mac_notifications is not None:
            self._mac_notifications.close()
        self.icon.hide()
