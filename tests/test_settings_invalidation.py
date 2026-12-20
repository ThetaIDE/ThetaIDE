"""Regression coverage for settings cascades without starting runner/WebEngine."""
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication, QWidget

from frontend.config_viewer import ConfigViewer
from frontend.hotkeys import HotkeyManager
from frontend.settings import SettingsManager, _parse_toml_file, _write_toml_file
from frontend.settings_view import SettingsView


@pytest.fixture
def settings(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    manager = SettingsManager(tmp_path / "settings")
    yield manager
    manager.deleteLater()
    app.processEvents()


def test_preferences_are_shared_and_editor_sessions_are_local(settings, tmp_path):
    from PyQt6.QtTest import QTest
    other = SettingsManager(tmp_path / "second")
    observed = []
    other.changed.connect(lambda: observed.append(other.theme))
    try:
        assert settings.settings_path == other.settings_path
        assert settings.session_path != other.session_path
        # A previously saved workspace file still supplies its editor session.
        _write_toml_file(other.session_path, {
            "appearance": {"theme": "Paper"}, "session": {"active_pane": "results"},
        })
        other._on_file_changed(str(other.session_path))
        settings.persist_key("session", "active_pane", "config")
        settings.set("appearance", "theme", "Nord")
        for _ in range(50):
            if other.theme == "Nord":
                break
            QTest.qWait(20)
        assert observed[-1] == "Nord"
        assert settings.get("session", "active_pane") == "config"
        assert other.get("session", "active_pane") == "results"
        assert "session" not in _parse_toml_file(settings.settings_path)
    finally:
        other.deleteLater()


def test_custom_themes_are_visible_and_updates_are_serialized(settings):
    from PyQt6.QtTest import QTest
    from frontend.theme import BUILTINS, ThemeManager
    from src.app.user_settings import user_themes_path

    first = ThemeManager(user_themes_path())
    second = ThemeManager(user_themes_path())
    try:
        first.commit({"name": "First", "colors": BUILTINS["Nord"]["colors"]})
        second.commit({"name": "Second", "colors": BUILTINS["Paper"]["colors"]})
        assert first.select_by_name("Second")
        assert second.select_by_name("First")
        assert {"First", "Second"} <= first.themes().keys()
        colors = dict(BUILTINS["Paper"]["colors"], accent="#123456")
        first.commit({"name": "First", "colors": colors})
        for _ in range(75):
            if second.active["colors"]["accent"] == "#123456":
                break
            QTest.qWait(20)
        assert second.active["colors"]["accent"] == "#123456"
    finally:
        first.deleteLater()
        second.deleteLater()


def test_developer_reload_preference_persists_and_footer_button_invokes_reload(settings):
    from frontend.app import Window
    from frontend.settings_controls import SettingsSection

    reload_action = Mock()
    host = SimpleNamespace(settings_manager=settings, reload_frontend=lambda: reload_action())
    view = SimpleNamespace(window=host)
    card = SettingsSection("Layout")
    SettingsView._add_developer_settings(view, card.add_subsection("Developer"))
    hidden_button = Window._make_reload_button(host)
    assert not settings.show_reload_button
    assert hidden_button.isHidden()
    view.reload_button_toggle.setChecked(True)
    assert settings.show_reload_button
    assert _parse_toml_file(settings.settings_path)["appearance"]["show_reload_button"] is True
    visible_button = Window._make_reload_button(host)
    assert not visible_button.isHidden()
    visible_button.click()
    reload_action.assert_called_once_with()
    view.reload_button_toggle.setChecked(False)
    assert not settings.show_reload_button
    card.deleteLater()
    hidden_button.deleteLater()
    visible_button.deleteLater()


def test_batch_persists_once_and_notifies_complete_state(settings, monkeypatch):
    import frontend.settings as module
    writer = Mock(wraps=_write_toml_file)
    monkeypatch.setattr(module, "_write_toml_file", writer)
    observed = []
    settings.changed.connect(lambda: observed.append(settings.section("hotkeys")))
    updates = {("hotkeys", "bindings"): {"config": "Action + T"},
               ("hotkeys", "panes"): ["none"] * 10}
    settings.set_many(updates)
    settings.set_many(updates)
    settings.set("hotkeys", "bindings", {"config": "Action + T"})
    assert writer.call_count == len(observed) == 1
    assert observed[0]["panes"] == ["none"] * 10
    assert _parse_toml_file(settings.settings_path)["hotkeys"] == observed[0]
    # Watcher notifications for our own atomic write must be harmless.
    settings._on_file_changed(str(settings.settings_path))
    assert len(observed) == 1


def test_failed_commit_does_not_publish(settings, monkeypatch):
    import frontend.settings as module
    previous = settings.action_key
    signal = Mock()
    settings.changed.connect(signal)
    monkeypatch.setattr(module, "_write_toml_file", Mock(side_effect=OSError("disk full")))
    with pytest.raises(OSError):
        settings.set("hotkeys", "action_key", "alt")
    assert settings.action_key == previous
    signal.assert_not_called()


def test_unrelated_settings_preserve_multiple_forms(settings, monkeypatch):
    viewers = [ConfigViewer(settings_manager=settings) for _ in range(3)]
    renders = []
    for viewer in viewers:
        viewer.raw_data = {"description": "unsaved edit"}
        viewer.is_dirty = True
        render = Mock()
        monkeypatch.setattr(viewer, "_render_boxes", render)
        renders.append(render)
    # Also retain a per-tab view override across unrelated global settings.
    viewers[0]._on_view_mode_toggled(True)
    renders[0].reset_mock()
    settings.set("notifications", "enabled", False)
    settings.set("hotkeys", "action_key", "alt")
    assert viewers[0].view_mode == "resolved"
    for viewer, render in zip(viewers, renders):
        render.assert_not_called()
        assert viewer.is_dirty and viewer.raw_data["description"] == "unsaved edit"
    settings.show_method_agent_defaults = True
    for render in renders:
        assert render.call_count == 1
    # External atomic replacement also updates relevant preferences once.
    data = _parse_toml_file(settings.settings_path)
    data["appearance"]["show_resolved_defaults"] = True
    _write_toml_file(settings.settings_path, data)
    settings._on_file_changed(str(settings.settings_path))
    for viewer, render in zip(viewers, renders):
        assert render.call_count == 2
        assert viewer.view_mode == "resolved" and viewer.chk_view_mode.isChecked()
        viewer.deleteLater()


def test_rebinding_and_clearing_pane_hotkeys(settings):
    window = QWidget()
    manager = HotkeyManager(window, settings)
    handler = SimpleNamespace(window=SimpleNamespace(settings_manager=settings))
    observed = Mock()
    settings.changed.connect(observed)
    try:
        assert manager.get_pane_id_by_index(2) == "config"
        SettingsView._on_pane_hotkey_changed(handler, "config", "Action + T")
        assert observed.call_count == 1
        assert manager.get_pane_id_by_index(2) is None
        switch = Mock()
        manager.switch_to_pane = switch
        manager._leader_active = True
        manager.eventFilter(window, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_T,
                                             Qt.KeyboardModifier.NoModifier, "t"))
        switch.assert_called_once_with("config")
        SettingsView._on_pane_hotkey_changed(handler, "config", "")
        assert "config" not in settings.hotkey_bindings
        assert manager.get_pane_id_by_index(2) is None
        SettingsView._on_pane_hotkey_changed(handler, "config", "Action + 4")
        assert manager.get_pane_id_by_index(4) == "results"  # first conflicting target
        assert settings.hotkey_bindings["results"] == "Action + 4"
    finally:
        manager.cleanup()
        window.deleteLater()
