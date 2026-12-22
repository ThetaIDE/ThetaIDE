"""The shortcut overlay: what it points at, how it opens, and that keys keep working while it is up."""
import os
import sys

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
pytest.importorskip("PyQt6")

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
app = QApplication.instance() or QApplication(sys.argv[:1])

from frontend.app import Window
from frontend.hotkeys import get_ctrl_modifier

SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture
def window(tmp_path):
    data = tmp_path / "data" / "runs"
    data.mkdir(parents=True)
    window = Window(data)
    window.resize(1280, 860)
    window.show()
    window.activateWindow()
    window.hotkey_manager.switch_to_pane("config")
    window.setFocus()
    app.processEvents()
    yield window
    window.close()


def press(window, key, modifiers=Qt.KeyboardModifier.NoModifier):
    QTest.keyClick(window, key, modifiers)
    app.processEvents()


def open_hints(window):
    press(window, Qt.Key.Key_B, get_ctrl_modifier())
    press(window, Qt.Key.Key_Question, SHIFT)
    assert window.hotkey_manager._key_hints is not None
    return window.hotkey_manager._key_hints


def is_open(window):
    return window.hotkey_manager._key_hints is not None


def test_badges_point_at_the_controls_on_screen(window):
    overlay = open_hints(window)
    assert overlay.isVisible()
    pointed = {hint.title: hint for hint, *_ in overlay.badges}
    assert pointed["Settings"].widget is window.tabs.settings_button
    assert pointed["Settings"].keys[-1] == "0"
    assert pointed["Launch training"].widget is window.btn_launch
    assert pointed["Launch training"].keys == ("F5",)
    listed = {hint.title for hint, _ in overlay.rows}
    assert {"Next tab", "Quit", "Previous pane"} <= listed
    assert not listed & set(pointed)


def test_badges_do_not_overlap_and_stay_inside_the_window(window):
    window.tabs.set_tab_visible("monitor", True)
    for size in ((1280, 860), (1000, 720)):
        window.resize(*size)
        app.processEvents()
        overlay = open_hints(window)
        rects = [badge for _, _, badge in overlay.badges] + [overlay.card]
        assert all(overlay.rect().contains(rect) for rect in rects)
        assert not any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])
        press(window, Qt.Key.Key_Escape)


def test_only_the_current_screen_is_pointed_at(window):
    window.hotkey_manager.switch_to_pane("console")
    overlay = open_hints(window)
    assert "Launch training" not in {hint.title for hint, *_ in overlay.badges}
    assert "Launch training" in {hint.title for hint, _ in overlay.rows}
    assert "Next tab" not in {hint.title for hint, _ in overlay.rows}


def test_rebinding_changes_the_hint(window):
    window.settings_manager.set("shortcuts", "launch_training", "F6")
    window.settings_manager.set("hotkeys", "bindings", {"components": "Action + C"})
    hints = {hint.title: hint.keys for hint in open_hints(window).hints}
    assert hints["Launch training"] == ("F6",)
    assert hints["Components"][-1] == "C"
    assert "Settings" not in hints


@pytest.mark.parametrize("first", [False, True], ids=["second key alone", "whole shortcut"])
def test_a_pane_shortcut_works_while_the_overlay_is_up(window, first):
    open_hints(window)
    if first:
        press(window, Qt.Key.Key_B, get_ctrl_modifier())
        assert not is_open(window)
    press(window, Qt.Key.Key_1)
    assert not is_open(window)
    assert window.tabs.currentWidget() is window.components_panel


def test_a_menu_shortcut_works_while_the_overlay_is_up(window):
    fired = []
    window.menu_actions["reset_zoom"].triggered.connect(lambda: fired.append(True))
    open_hints(window)
    press(window, Qt.Key.Key_0, Qt.KeyboardModifier.ControlModifier)
    assert fired == [True]
    assert not is_open(window)
    assert window.tabs.currentWidget() is window.config_panel


def test_escape_question_mark_click_and_timeout_close_it(window):
    open_hints(window)
    press(window, Qt.Key.Key_Escape)
    assert not is_open(window)

    open_hints(window)
    press(window, Qt.Key.Key_Question, SHIFT)
    assert not is_open(window)

    QTest.mouseClick(open_hints(window), Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    assert not is_open(window)

    overlay = open_hints(window)
    assert overlay.timer.isActive()
    overlay.timer.timeout.emit()
    assert not is_open(window)
    assert not window.hotkey_manager._leader_active


def test_it_fades_out_by_itself_within_three_seconds(window):
    overlay = open_hints(window)
    gone = []
    overlay.destroyed.connect(lambda: gone.append(True))
    assert overlay.timer.interval() + overlay.fade.duration() <= 3000
    overlay.timer.timeout.emit()
    assert overlay.isVisible() and not is_open(window)  # still fading, but no longer taking keys or clicks
    assert overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    QTest.qWait(overlay.fade.duration() + 100)
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert gone


def test_the_menu_shortcut_opens_it_over_the_terminal(window):
    window.tabs.setCurrentWidget(window.terminal_panel)
    press(window, Qt.Key.Key_F1, SHIFT)
    assert is_open(window)
    press(window, Qt.Key.Key_F1, SHIFT)
    assert not is_open(window)
    press(window, Qt.Key.Key_F1, SHIFT)
    press(window, Qt.Key.Key_1)
    assert window.tabs.currentWidget() is window.components_panel


def test_question_mark_types_normally_when_the_action_key_is_not_pressed(window):
    press(window, Qt.Key.Key_Question, SHIFT)
    assert not is_open(window)


def test_an_auto_hidden_sidebar_comes_out_to_be_pointed_at(window):
    window.tabs.set_auto_hide(True)
    overlay = open_hints(window)
    assert window.tabs.bar.isVisible()
    assert window.tabs.settings_button in {hint.widget for hint, *_ in overlay.badges}
