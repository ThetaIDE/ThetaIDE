"""Receive desktop URL events and dispatch links to Theta viewers."""
from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtWidgets import QDialog, QInputDialog, QVBoxLayout

from src.app.artifact_links import SCHEME, ViewerLink
from .startup import mark


class LinkEvents(QObject):
    def __init__(self, app):
        super().__init__(app)
        self._pending = []
        self._open = None
        app.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.FileOpen and event.url().scheme() == SCHEME:
            mark("viewer_link_received")
            value = bytes(event.url().toEncoded()).decode("ascii")
            if self._open is None:
                self._pending.append(value)
            else:
                self._open(value)
            return True
        return super().eventFilter(watched, event)

    def connect(self, open_link):
        self._open = open_link
        for value in self._pending:
            open_link(value)
        self._pending.clear()


def prompt_for_link(window):
    value, accepted = QInputDialog.getText(window, "Open Theta Link", "Theta link")
    if accepted and value.strip():
        open_link(window, value.strip())


def open_link(window, value):
    window.show()
    if window.isMinimized():
        window.showNormal()
    window.raise_()
    window.activateWindow()
    try:
        link = ViewerLink.parse(value)
        _open_target(window, link)
        mark("viewer_link_dispatched", kind=link.kind)
    except (KeyError, OSError, ValueError, RuntimeError) as exc:
        window.statusBar().showMessage(f"Could not open Theta link. {exc}", 10000)


def _open_target(window, link):
    paths = window.workspace_paths
    if link.kind == "artifact":
        link.check_workspace(paths)
        window.tabs.setCurrentWidget(window.results_panel)
        window.results_panel.open_artifact(link.run, link.path)
        return

    path = link.resolve_file(paths)
    if link.kind == "doc":
        panel = window.knowledge_panel
        window.tabs.setCurrentWidget(panel)
        panel.open_project_docs()
        if panel.docs_view is None:
            raise ValueError("Project Docs is unavailable in this workspace.")
        panel.docs_view.select(path)
    elif link.kind == "plot":
        _open_plot(window, path)
    else:
        panel = window.discussion_panel
        window.tabs.setCurrentWidget(panel)
        panel.tree.populate(select=path)
        if path != (panel.tree.selected_figure() if link.kind == "figure" else panel.tree.selected_document()):
            raise ValueError("The linked item is unavailable in Discussion.")


def _open_plot(window, path):
    import csv

    from .plots import PlotViewer

    viewer = PlotViewer(workspace=window.workspace_paths)
    try:
        viewer.open_path(path)
    except csv.Error as exc:
        raise ValueError(str(exc)) from exc
    dialog = QDialog(window)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle(path.name)
    dialog.resize(900, 600)
    QVBoxLayout(dialog).addWidget(viewer)
    dialog.show()
