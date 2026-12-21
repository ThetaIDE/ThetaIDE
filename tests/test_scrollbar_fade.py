import os

import pytest

pytest.importorskip("PyQt6")
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6 import sip
from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QAbstractSlider, QApplication, QPlainTextEdit

from frontend import scrollbar_fade
from frontend.scrollbar_fade import FADE_OUT_MS, HOLD_MS, ScrollBarFade

app = QApplication.instance() or QApplication([])
_fader = scrollbar_fade.install(app)


def wait(ms):
    from PyQt6.QtTest import QTest
    QTest.qWait(ms)


@pytest.fixture
def bar():
    editor = QPlainTextEdit("\n".join(map(str, range(400))))
    editor.resize(300, 200)
    editor.show()
    app.processEvents()
    yield editor.verticalScrollBar()
    editor.close()
    editor.deleteLater()


def fade(bar):
    return _fader.fades[sip.unwrapinstance(bar)]


def opacity(bar):
    return fade(bar).effect.opacity()


def test_bar_starts_hidden_and_ignores_scrolling_by_code(bar):
    assert opacity(bar) == 0.0
    bar.setValue(bar.maximum() // 2)
    wait(50)
    assert opacity(bar) == 0.0


def test_user_scroll_shows_the_bar_at_once_then_it_fades(bar):
    bar.triggerAction(QAbstractSlider.SliderAction.SliderSingleStepAdd)
    assert opacity(bar) == 1.0  # No fade in.
    wait(HOLD_MS + FADE_OUT_MS + 100)
    assert opacity(bar) == 0.0


def test_hovering_does_not_show_the_bar(bar):
    QApplication.sendEvent(bar, QEvent(QEvent.Type.Enter))
    wait(50)
    assert opacity(bar) == 0.0


def test_restyling_does_not_stack_faders(bar):
    bar.setStyleSheet("QScrollBar { width: 9px; }")
    app.processEvents()
    assert len(bar.findChildren(ScrollBarFade)) == 1
    assert bar.findChild(ScrollBarFade) is fade(bar)
