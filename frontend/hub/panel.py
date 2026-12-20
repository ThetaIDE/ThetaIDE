"""Sidebar panel for the Component Hub: experiment components from the shared registry."""

from collections.abc import Callable
from pathlib import Path

from PyQt6.QtWidgets import QVBoxLayout, QWidget

from .client import HubClient
from .dialog import HubView


class ComponentHubPanel(QWidget):
    def __init__(
        self,
        client: HubClient,
        begin_deep_copy_component: Callable[[Path], None],
        parent=None,
    ):
        super().__init__(parent)
        self.client = client
        self.begin_deep_copy_component = begin_deep_copy_component
        self.hub_view: HubView | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

    def showEvent(self, event):
        super().showEvent(event)
        if self.hub_view is None:
            self.hub_view = HubView(self.client, audience="components", parent=self)
            self.layout().addWidget(self.hub_view)
