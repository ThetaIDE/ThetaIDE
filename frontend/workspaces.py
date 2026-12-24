"""Workspace selection before startup and opening another desktop process."""
from pathlib import Path

from PyQt6.QtCore import QLockFile, QProcess, QProcessEnvironment, QSettings
from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import QFileDialog, QMessageBox

from src.app.pipeline.launch_inputs import INPUTS_SNAPSHOT_ENV
from src.app.workspace import CONFIG_SNAPSHOT_ENV, NotAWorkspace, WorkspacePaths, read_identity
from src.app.workspace_setup import init

from .terminal_reloader import build_reload_command


def _recent_settings():
    return QSettings("ThetaIDE", "ThetaIDE")


def desktop_lock(root):
    path = WorkspacePaths(root).running("desktop.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(path))
    lock.setStaleLockTime(0)  # Qt still detects a dead owner. An open editor may stay idle indefinitely.
    return lock


def _saved_workspaces():
    settings = _recent_settings()
    settings.sync()
    saved = settings.value("workspaces/recent", [], type=list)
    return [Path(path) for path in saved if isinstance(path, str)]


def recent_workspaces():
    return [path for path in _saved_workspaces() if WorkspacePaths.is_workspace(path)]


def last_workspace():
    saved = _saved_workspaces()
    return saved[0] if saved and WorkspacePaths.is_workspace(saved[0]) else None


def remember_workspace(root):
    root = Path(root).resolve()
    recent = [root, *(path for path in recent_workspaces() if path != root)]
    settings = _recent_settings()
    settings.setValue("workspaces/recent", [str(path) for path in recent[:10]])
    settings.sync()


def choose_workspace(parent, *, create=False):
    title = "Choose an Empty Folder for the New Workspace" if create else "Open Workspace"
    selected = QFileDialog.getExistingDirectory(parent, title, str(Path.home()))
    if not selected:
        return None
    root = Path(selected).resolve()
    try:
        if create:
            return init(root)
        try:
            read_identity(root)
        except NotAWorkspace:
            if any(root.iterdir()):
                raise
            answer = QMessageBox.question(
                parent, "Create Workspace",
                "This folder is empty. Create a Theta workspace here?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            return init(root) if answer == QMessageBox.StandardButton.Yes else None
        return root
    except (OSError, ValueError) as exc:
        QMessageBox.warning(parent, title, str(exc))
        return None


def open_in_new_process(window, root):
    try:
        read_identity(root)
        if root == window.workspace_paths.root:
            return
        lock = desktop_lock(root)
        if not lock.tryLock():
            window.statusBar().showMessage(f"Workspace is already open or unavailable: {root}", 5000)
            return
        lock.unlock()  # The new process takes ownership before building its window.
        command = build_reload_command(argv=["theta-ide", "--workspace", str(root)])
        process = QProcess()
        process.setProgram(command[0])
        process.setArguments(command[1:])
        process.setWorkingDirectory(str(root))
        env = QProcessEnvironment.systemEnvironment()
        for name in ("THETA_WORKSPACE", "THETA_DATA_DIR", "THETAIDE_APP_BUNDLE", CONFIG_SNAPSHOT_ENV, INPUTS_SNAPSHOT_ENV):
            env.remove(name)
        process.setProcessEnvironment(env)
        started, _ = process.startDetached()
        if not started:
            raise OSError(f"Could not start ThetaIDE for {root}.")
    except (OSError, ValueError) as exc:
        QMessageBox.warning(window, "Open Workspace", str(exc))


def add_workspace_actions(window, menu, open_workspace, current=None):
    def pick(create=False):
        if root := choose_workspace(window, create=create):
            open_workspace(root)

    menu.addAction("New Workspace…", lambda: pick(create=True))
    action = menu.addAction("Open Workspace…", pick)
    action.setShortcuts(QKeySequence.StandardKey.Open)
    recent = menu.addMenu("Open Recent")

    def refresh_recent():
        recent.clear()
        for root in recent_workspaces():
            if root != current:
                recent.addAction(str(root).replace("&", "&&"), lambda _, path=root: open_workspace(path))
        if not recent.actions():
            recent.addAction("No recent workspaces").setEnabled(False)

    menu.aboutToShow.connect(refresh_recent)
    return action
