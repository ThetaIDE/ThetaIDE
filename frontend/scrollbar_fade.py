"""Hide scroll bars until the user scrolls, then fade them out when the scrolling stops.

The app stylesheet turns off Qt's own transient scroll bars, so each bar gets an opacity effect.
"""
from PyQt6 import sip
from PyQt6.QtCore import QEasingCurve, QEvent, QObject, QPropertyAnimation, QTimer
from PyQt6.QtWidgets import QGraphicsOpacityEffect, QScrollBar

HOLD_MS = 500  # How long a bar stays after the last scroll before it fades.
FADE_OUT_MS = 180


class ScrollBarFade(QObject):
    """Shows and hides one scroll bar."""

    def __init__(self, bar: QScrollBar):
        super().__init__(bar)
        self.effect = QGraphicsOpacityEffect(bar)
        self.effect.setOpacity(0.0)
        bar.setGraphicsEffect(self.effect)
        self.animation = QPropertyAnimation(self.effect, b"opacity", self)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.hold = QTimer(self)
        self.hold.setSingleShot(True)
        self.hold.setInterval(HOLD_MS)
        self.hold.timeout.connect(self.fade_out)
        bar.actionTriggered.connect(self.scrolled)  # User scrolling only, not scrolling done by code.

    def scrolled(self, *_):
        self.animation.stop()
        self.effect.setOpacity(1.0)
        self.hold.start()

    def fade_out(self):
        self.animation.setDuration(FADE_OUT_MS)
        self.animation.setStartValue(self.effect.opacity())
        self.animation.setEndValue(0.0)
        self.animation.start()


class ScrollBarFader(QObject):
    """Application event filter that gives every scroll bar a ScrollBarFade."""

    def __init__(self, parent=None):
        super().__init__(parent)
        # Hold each fade here: a Python QObject only its C++ parent knows about can lose its
        # wrapper to garbage collection, and its signal connections with it.
        self.fades: dict[int, ScrollBarFade] = {}

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Polish and isinstance(obj, QScrollBar):
            key = sip.unwrapinstance(obj)
            if key not in self.fades:
                self.fades[key] = ScrollBarFade(obj)
                obj.destroyed.connect(lambda _=None, key=key: self.fades.pop(key, None))
        return False


def install(app):
    """Install the fader on the application; keep the returned object alive with the app."""
    fader = ScrollBarFader(app)
    app.installEventFilter(fader)
    return fader
