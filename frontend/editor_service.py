"""Host-level file routing shared by editor plugins and future UI actions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QObject, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QWidget


@dataclass(frozen=True)
class EditorProvider:
    name: str
    open_file: Callable
    open_folder: Callable | None
    prepare_copy: Callable | None
    actions: tuple[QWidget, Callable] | None


class EditorService(QObject):
    providersChanged = pyqtSignal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self._providers: dict[str, EditorProvider] = {}

    def register(self, provider_id: str, name: str, open_file: Callable, open_folder: Callable | None = None,
                 prepare_copy: Callable | None = None, *, actions: tuple[QWidget, Callable] | None = None) -> None:
        if provider_id == "system" or provider_id in self._providers:
            raise ValueError(f"Editor provider already registered: {provider_id}")
        self._providers[provider_id] = EditorProvider(name, open_file, open_folder, prepare_copy, actions)
        self.providersChanged.emit()

    def unregister(self, provider_id: str) -> None:
        self._providers.pop(provider_id, None)
        self.providersChanged.emit()

    def providers(self) -> list[tuple[str, str]]:
        return [("system", "System editor"), *[(key, provider.name) for key, provider in self._providers.items()]]

    def perform_action(self, panel: QWidget, action: str) -> bool:
        """Dispatch a menu action to the active editor, independently of the file-opening default."""
        for provider in self._providers.values():
            if provider.actions is not None:
                editor, callback = provider.actions
                if editor is panel:
                    callback(action)
                    return True
        return False

    @property
    def default_editor(self) -> str:
        return self.settings.default_text_editor

    def open_file(self, path, line: int | None = None, column: int | None = None) -> bool:
        """Open a local file; line and column are one-based when supported."""
        path = Path(path).expanduser().resolve()
        provider = self._providers.get(self.default_editor)
        if provider is not None:
            # A provider failure must not silently send the file to another application.
            return bool(provider.open_file(path, line=line, column=column))
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def prepare_component_copy(self) -> bool:
        return all(provider.prepare_copy() for provider in self._providers.values() if provider.prepare_copy is not None)

    def open_folder(self, root, initial_file=None, owned_paths=()) -> bool:
        root = Path(root).resolve()
        provider = self._providers.get(self.default_editor)
        if provider is not None:
            if provider.open_folder is not None:
                return bool(provider.open_folder(root, initial_file=initial_file, owned_paths=owned_paths))
            return self.open_file(initial_file or root / "COMPONENT_CONTEXT.md")
        from .component_actions import open_in_editor
        return open_in_editor(root)
