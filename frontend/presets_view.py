"""Settings > Presets: share your setup as a preset file, apply one from a file or Theta Hub, and undo it.

A preset carries the settings in ``src.app.settings_presets.PRESET_GROUPS``. Applying one saves a copy
of settings.toml first, turns plugins on and off (installing missing ones from the Hub), then writes
the preset's settings in one commit.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.app.settings_presets import (
    DEFAULT_EXPORT_GROUPS,
    PRESET_GROUPS,
    PRESET_REGISTRY_URL,
    HubPreset,
    PresetError,
    SettingsPreset,
    download_preset,
    export_preset,
    fetch_preset_index,
    preset_text,
    read_preset,
)
from src.app.user_settings import user_config_dir

from .settings_controls import SettingsSection, settings_page, settings_rule
from .widgets import label

PRESET_SUBMISSION_URL = "https://github.com/ThetaIDE/ThetaHub#share-a-settings-preset"


def _plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def _names(manager, plugin_ids):
    return ", ".join(manager.manifests[pid].name if pid in manager.manifests else pid for pid in plugin_ids)


def plugin_plan(manager, enabled):
    """(turn on, install from the Hub, turn off) for a preset that enables exactly ``enabled``."""
    installed = manager.manifests
    turn_on = [pid for pid in enabled if pid in installed and pid not in manager.instances]
    install = [pid for pid in enabled if pid not in installed]
    turn_off = [pid for pid in installed
                if pid not in enabled and (pid in manager.instances or manager.is_plugin_enabled(pid))]
    return turn_on, install, turn_off


def sync_plugins(window, enabled) -> list[str]:
    """Turn installed plugins on or off to match ``enabled``; return the IDs that are not installed."""
    manager = window.plugin_manager
    turn_on, install, turn_off = plugin_plan(manager, enabled)
    for pid in turn_off:
        window.on_plugin_slider_toggled(pid, False)
    for pid in turn_on:
        window.on_plugin_slider_toggled(pid, True)
    if turn_on or turn_off:
        window.refresh_plugins_ui()
    return install


def reapply_layout(window, sidebar: dict):
    """Plugin changes save the live sidebar; put the chosen order, panels and bins back."""
    if sidebar:
        window.settings_manager.set_many({("sidebar", key): value for key, value in sidebar.items()})
        window.load_layout()


class PluginInstaller(QObject):
    """Install the Hub packages that add the given plugins, one at a time, then turn each plugin on."""

    finished = pyqtSignal(list, list)  # (installed plugin IDs, problems)

    def __init__(self, window, plugin_ids, parent=None):
        super().__init__(parent or window)
        self.window, self.client = window, window.hub_client
        self.pending = list(plugin_ids)
        self.queue: list[tuple[str, object]] = []
        self.installed: list[str] = []
        self.problems: list[str] = []
        self.current = None

    def start(self):
        """Use the listing the Hub already loaded; otherwise load it (or wait for the fetch under way) first."""
        if self.client.index_loaded and not self.client.fetching:
            self._resolve()
            return
        self.client.indexLoaded.connect(self._index_loaded)
        self.client.fetchFailed.connect(self._fetch_failed)
        if not self.client.fetching:
            self.client.fetch_index_async()

    def _index_loaded(self, _components):
        # A cached listing arrives first; wait for the fetch unless the cache already lists every plugin.
        if self.client.fetching and not all(self.client.package_for_plugin(pid) for pid in self.pending):
            return
        self._resolve()

    def _fetch_failed(self, message):
        if not self.client.fetching:
            self._resolve(message)

    def _resolve(self, fetch_error=""):
        for signal, slot in ((self.client.indexLoaded, self._index_loaded), (self.client.fetchFailed, self._fetch_failed)):
            try:
                signal.disconnect(slot)
            except TypeError:
                pass
        for pid in self.pending:
            package = self.client.package_for_plugin(pid)
            if package is None:
                self.problems.append(f"{pid} is not on Theta Hub" + (f" ({fetch_error})" if fetch_error else ""))
            else:
                self.queue.append((pid, package))
        self.client.installFinished.connect(self._install_finished)
        self._next()

    def _next(self):
        if not self.queue:
            self.client.installFinished.disconnect(self._install_finished)
            self.finished.emit(self.installed, self.problems)
            return
        self.current = self.queue.pop(0)
        pid, package = self.current
        self.window.log(f"[presets] Installing {package.name} from Theta Hub for the {pid} plugin…")
        self.client.install_async(package)

    def _install_finished(self, component_id, success, message):
        if self.current is None or component_id != self.current[1].id:
            return
        pid, package = self.current
        self.current = None
        if not success:
            self.problems.append(f"Could not install {package.name}: {message}")
        elif pid not in self.window.plugin_manager.manifests:
            self.problems.append(f"{package.name} installed, but it adds no plugin {pid}")
        else:
            self.window.on_plugin_slider_toggled(pid, True)
            self.window.refresh_plugins_ui()
            self.installed.append(pid)
        self._next()


def apply_preset(window, preset: SettingsPreset, groups) -> tuple[Path, PluginInstaller | None, list[str]]:
    """Back up settings.toml, then apply the chosen groups. Returns the backup, any plugin installs
    still running (already started) and problems found on the way."""
    settings = window.settings_manager
    backup = settings.backup_before_preset()
    problems = []
    if "appearance" in groups:
        for theme in preset.themes:
            try:
                window.theme_manager.commit(theme)
            except ValueError as exc:
                problems.append(f"The theme {theme['name']!r} was not added: {exc}")
    missing = sync_plugins(window, preset.plugins) if "plugins" in groups and preset.plugins is not None else []
    settings.set_many(preset.updates(groups))
    sidebar = preset.settings.get("sidebar", {}) if "layout" in groups else {}
    reapply_layout(window, sidebar)
    installer = None
    if missing:
        installer = PluginInstaller(window, missing)
        installer.finished.connect(lambda *_: reapply_layout(window, sidebar))
        installer.start()
    return backup, installer, problems


def restore_settings(window, backup: Path):
    """Undo a preset: put back the settings it replaced and the plugins that were on."""
    settings = window.settings_manager
    settings.restore_backup(backup)
    sidebar = settings.section("sidebar")
    enabled = settings.plugins_enabled
    sync_plugins(window, [pid for pid in enabled if pid in window.plugin_manager.manifests])
    reapply_layout(window, {key: sidebar[key] for key in ("order", "visible", "bins") if key in sidebar})


# ---------------------------------------------------------------------------
# Dialogs
# ---------------------------------------------------------------------------

class ExportPresetDialog(QDialog):
    """Name the preset, choose what it carries, and save it as a .toml file."""

    def __init__(self, window, parent=None):
        super().__init__(parent or window)
        self.window = window
        self.saved_path: Path | None = None
        self.setWindowTitle("Export settings preset")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        layout.addWidget(label("Export your setup", "cardTitle"))
        layout.addWidget(label("Anyone can apply this file to set Theta up the way you have it. Your backend, "
                               "shell, startup command and remembered file paths stay on this machine.",
                               "muted", wrap=True))

        self.name = QLineEdit()
        self.name.setPlaceholderText("My setup")
        self.name.setMaxLength(60)
        self.author = QLineEdit()
        self.author.setPlaceholderText("Optional")
        self.author.setMaxLength(60)
        self.description = QLineEdit()
        self.description.setPlaceholderText("What makes this setup worth trying (optional)")
        self.description.setMaxLength(250)
        for title, editor in (("Name", self.name), ("Author", self.author), ("Description", self.description)):
            layout.addWidget(label(title, "eyebrow"))
            layout.addWidget(editor)

        layout.addWidget(label("Include", "eyebrow"))
        self.group_boxes: dict[str, QCheckBox] = {}
        for group in PRESET_GROUPS:
            box = QCheckBox(group.title)
            box.setChecked(group.id in DEFAULT_EXPORT_GROUPS)
            box.setToolTip(group.description)
            self.group_boxes[group.id] = box
            layout.addWidget(box)
            hint = label(group.description, "muted", wrap=True)
            hint.setContentsMargins(24, 0, 0, 4)
            layout.addWidget(hint)

        self.error = label("", "configError", wrap=True)
        self.error.hide()
        layout.addWidget(self.error)
        buttons = QHBoxLayout()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.save_button = QPushButton("Save preset…")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._save)
        buttons.addWidget(cancel)
        buttons.addStretch()
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)

    def groups(self):
        return tuple(gid for gid, box in self.group_boxes.items() if box.isChecked())

    def build(self) -> SettingsPreset:
        settings = self.window.settings_manager
        current = {section: settings.section(section) for group in PRESET_GROUPS for section in group.sections}
        return export_preset(current, name=self.name.text() or "", description=self.description.text(),
                             author=self.author.text(), groups=self.groups(),
                             custom_themes=dict(getattr(self.window.theme_manager, "custom", {})))

    def _save(self):
        try:
            preset = self.build()
        except PresetError as exc:
            self.error.setText("\n".join(exc.problems))
            self.error.show()
            return
        slug = re.sub(r"[^a-z0-9]+", "-", preset.name.lower()).strip("-") or "theta-preset"
        path, _ = QFileDialog.getSaveFileName(self, "Save settings preset", str(Path.home() / f"{slug}.toml"),
                                              "Theta settings presets (*.toml)")
        if not path:
            return
        path = Path(path) if path.endswith(".toml") else Path(path + ".toml")
        try:
            path.write_text(preset_text(preset), encoding="utf-8")
        except OSError as exc:
            self.error.setText(f"Could not save {path.name}: {exc}")
            self.error.show()
            return
        self.saved_path = path
        self.accept()


class ApplyPresetDialog(QDialog):
    """What a preset changes, group by group, before anything is written."""

    def __init__(self, window, preset: SettingsPreset, parent=None):
        super().__init__(parent or window)
        self.preset = preset
        self.setWindowTitle(f"Apply {preset.name}")
        self.setMinimumWidth(500)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(10)
        layout.addWidget(label(preset.name, "cardTitle", wrap=True))
        if preset.author:
            layout.addWidget(label(f"by {preset.author}", "muted"))
        if preset.description:
            layout.addWidget(label(preset.description, wrap=True))

        settings = window.settings_manager
        current = {section: settings.section(section) for group in preset.groups for section in group.sections}
        changes = preset.changes(current)
        layout.addWidget(label("Choose what to apply", "eyebrow"))
        self.group_boxes: dict[str, QCheckBox] = {}
        for group in preset.groups:
            box = QCheckBox(group.title)
            box.setChecked(True)
            self.group_boxes[group.id] = box
            layout.addWidget(box)
            if group.id == "plugins":
                detail = self._plugin_detail(window)
            else:
                count = len(changes.get(group.id, []))
                detail = f"Changes {_plural(count, 'setting')}" if count else "Already matches your settings"
                if group.id == "appearance" and preset.themes:
                    detail += f". Adds the theme {', '.join(theme['name'] for theme in preset.themes)}"
            hint = label(detail, "muted", wrap=True)
            hint.setContentsMargins(24, 0, 0, 4)
            layout.addWidget(hint)

        layout.addWidget(label("Theta saves a copy of your settings first. Restore previous settings, in "
                               "Settings → Workspaces, undoes the preset.", "muted", wrap=True))
        buttons = QHBoxLayout()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.apply_button = QPushButton("Apply preset")
        self.apply_button.setDefault(True)
        self.apply_button.clicked.connect(self.accept)
        for box in self.group_boxes.values():
            box.toggled.connect(lambda _: self.apply_button.setEnabled(bool(self.groups())))
        buttons.addWidget(cancel)
        buttons.addStretch()
        buttons.addWidget(self.apply_button)
        layout.addLayout(buttons)

    def _plugin_detail(self, window):
        manager = window.plugin_manager
        turn_on, install, turn_off = plugin_plan(manager, self.preset.plugins or [])
        parts = [f"Turns on {_names(manager, turn_on)}" if turn_on else "",
                 f"Installs {', '.join(install)} from Theta Hub" if install else "",
                 f"Turns off {_names(manager, turn_off)}" if turn_off else ""]
        return ". ".join(part for part in parts if part) or "Your plugins already match"

    def groups(self):
        return tuple(gid for gid, box in self.group_boxes.items() if box.isChecked())


# ---------------------------------------------------------------------------
# The preset sections of Settings → Workspaces
# ---------------------------------------------------------------------------

class _Fetched(QObject):
    """Carries a background result to the GUI thread; dropped if the sections are gone."""
    done = pyqtSignal(object, object)


class PresetSections(QWidget):
    """Share, Apply and Theta Hub boxes, shown below the workspace data in Settings → Workspaces."""

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window = window
        self.registry_url = PRESET_REGISTRY_URL
        self.listings: list[HubPreset] = []
        self.installer: PluginInstaller | None = None
        self._loaded = False
        self._fetched = _Fetched(self)
        self._fetched.done.connect(self._on_fetched, Qt.ConnectionType.QueuedConnection)
        page = settings_page()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(page)

        share = SettingsSection("Share your setup", "Save your settings as one preset file that anyone can "
                                "apply. Settings that belong to this machine stay here.")
        share.add_action("Export preset…", self.export_preset)
        share.add_action("Publish on Theta Hub…", self.open_submission_guide,
                         "How to list a preset file on Theta Hub")
        page.layout().addWidget(share)

        apply = SettingsSection("Apply a preset", "See what a preset changes before Theta applies it.")
        apply.add_action("Apply preset file…", self.apply_preset_file)
        self.restore_button = QPushButton("Restore previous settings")
        self.restore_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.restore_button.clicked.connect(self.restore_previous)
        apply.layout.addWidget(self.restore_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.restore_hint = label("", "muted", wrap=True)
        apply.add_widget(self.restore_hint)
        page.layout().addWidget(apply)

        self.hub = SettingsSection("Theta Hub presets", "Setups other people share. Presets have their own "
                                   "list on the Hub, apart from components and plugins.")
        refresh = QPushButton("Refresh")
        refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh.clicked.connect(self.refresh_hub)
        self.hub.layout.addWidget(refresh, 0, Qt.AlignmentFlag.AlignLeft)
        self.hub_status = label("", "muted", wrap=True)
        self.hub.add_widget(self.hub_status)
        self.hub_rows = QVBoxLayout()
        self.hub_rows.setSpacing(8)
        self.hub.add_layout(self.hub_rows)
        page.layout().addWidget(self.hub)
        self.sync_restore()

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_restore()
        if not self._loaded:
            self._loaded = True
            self.refresh_hub()

    # ── Share ────────────────────────────────────────────────────────────

    def export_preset(self):
        dialog = ExportPresetDialog(self.window, self)
        if dialog.exec() and dialog.saved_path:
            self.window.statusBar().showMessage(f"Saved the preset {dialog.saved_path.name}", 6000)
            self.window.log(f"[presets] Exported {dialog.saved_path}")

    def open_submission_guide(self):
        QDesktopServices.openUrl(QUrl(PRESET_SUBMISSION_URL))

    # ── Apply ────────────────────────────────────────────────────────────

    def apply_preset_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Apply settings preset", str(Path.home()),
                                              "Theta settings presets (*.toml)")
        if not path:
            return
        try:
            preset = read_preset(path)
        except (PresetError, OSError, UnicodeDecodeError) as exc:
            problems = exc.problems if isinstance(exc, PresetError) else [str(exc)]
            QMessageBox.warning(self, "Apply preset", f"{Path(path).name} is not a preset Theta can apply:\n\n"
                                + "\n".join(f"• {problem}" for problem in problems))
            return
        self.confirm_and_apply(preset)

    def confirm_and_apply(self, preset: SettingsPreset):
        if self.installer is not None:
            QMessageBox.information(self, "Apply preset", "Wait for the last preset to finish installing plugins.")
            return
        dialog = ApplyPresetDialog(self.window, preset, self)
        if not dialog.exec():
            return
        _backup, installer, problems = apply_preset(self.window, preset, dialog.groups())
        self.sync_restore()
        if installer is not None:
            self.installer = installer
            installer.finished.connect(lambda installed, issues: self._installs_finished(preset, installed, issues))
            self.window.statusBar().showMessage(f"Applied {preset.name}; installing its plugins…", 6000)
        else:
            self.window.statusBar().showMessage(f"Applied the preset {preset.name}", 6000)
        if problems:
            QMessageBox.warning(self, "Apply preset", "\n".join(problems))

    def _installs_finished(self, preset, installed, problems):
        self.installer = None
        self.sync_restore()
        if installed:
            self.window.log(f"[presets] Installed {', '.join(installed)} for {preset.name}")
        if problems:
            QMessageBox.warning(self, "Apply preset", f"{preset.name} is applied, but not all of its plugins "
                                "could be installed:\n\n" + "\n".join(f"• {problem}" for problem in problems))
        else:
            self.window.statusBar().showMessage(f"Applied the preset {preset.name}", 6000)

    def sync_restore(self):
        backups = self.window.settings_manager.preset_backups()
        self.restore_button.setEnabled(bool(backups) and self.installer is None)
        if backups:
            stamp = backups[0].stem.removeprefix("settings.before-preset-")
            when = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]} {stamp[9:11]}:{stamp[11:13]}"
            self.restore_hint.setText(f"Puts back your settings as they were before the preset you applied "
                                      f"at {when}.")
        else:
            self.restore_hint.setText("After you apply a preset, this puts your earlier settings back.")

    def restore_previous(self):
        backups = self.window.settings_manager.preset_backups()
        if not backups:
            return
        try:
            restore_settings(self.window, backups[0])
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Restore previous settings", f"Could not restore {backups[0].name}: {exc}")
            return
        self.sync_restore()
        self.window.statusBar().showMessage("Restored your settings from before the preset", 6000)

    # ── Theta Hub ────────────────────────────────────────────────────────

    def _cache_file(self):
        client = getattr(self.window, "hub_client", None)
        return (client.cache_dir if client is not None else user_config_dir() / "cache") / "presets.json"

    def refresh_hub(self):
        self.hub_status.setText("Loading presets from Theta Hub…")
        cache, url, fetched = self._cache_file(), self.registry_url, self._fetched

        def worker():
            result = fetch_preset_index(cache, url)
            try:
                fetched.done.emit("index", result)
            except RuntimeError:
                pass  # Settings closed first

        threading.Thread(target=worker, daemon=True).start()

    def _download(self, listing: HubPreset, button: QPushButton):
        button.setEnabled(False)
        button.setText("Downloading…")
        fetched = self._fetched

        def worker():
            try:
                result = (listing, button, download_preset(listing), None)
            except Exception as exc:
                problems = exc.problems if isinstance(exc, PresetError) else [str(getattr(exc, "reason", None) or exc)]
                result = (listing, button, None, problems)
            try:
                fetched.done.emit("preset", result)
            except RuntimeError:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _on_fetched(self, kind, result):
        if kind == "index":
            self.listings, notice = result
            self._show_listings(notice)
            return
        listing, button, preset, problems = result
        try:
            button.setEnabled(True)
            button.setText("Apply")
        except RuntimeError:
            pass  # the list was rebuilt meanwhile
        if problems:
            QMessageBox.warning(self, "Apply preset", f"Could not download {listing.name}:\n\n"
                                + "\n".join(f"• {problem}" for problem in problems))
            return
        self.confirm_and_apply(preset)

    def _show_listings(self, notice):
        while self.hub_rows.count():
            item = self.hub_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not self.listings:
            self.hub_status.setText(notice or "No presets are on Theta Hub yet. Publish yours to be the first.")
            return
        self.hub_status.setText(notice or f"{_plural(len(self.listings), 'preset')} on Theta Hub")
        for index, listing in enumerate(self.listings):
            if index:
                self.hub_rows.addWidget(settings_rule())
            self.hub_rows.addWidget(self._listing_row(listing))

    def _listing_row(self, listing: HubPreset):
        row = QWidget()
        row.setObjectName("presetListing")
        row.setStyleSheet("QWidget#presetListing { background: transparent; }")
        row.setAccessibleName(listing.name)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 4, 0, 4)
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(label(listing.name, "hubCardTitle", wrap=True))
        meta = " · ".join(part for part in (f"by {listing.author}" if listing.author else "", f"v{listing.version}")
                          if part)
        text.addWidget(label(meta, "muted"))
        if listing.description:
            text.addWidget(label(listing.description, wrap=True))
        layout.addLayout(text, 1)
        button = QPushButton("Apply")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAccessibleName(f"Apply {listing.name}")
        button.clicked.connect(lambda _, l=listing, b=button: self._download(l, b))
        layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        return row
