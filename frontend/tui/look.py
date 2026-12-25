"""How the TUI looks in this terminal: colours that read on its background, and glyphs its font has.

The views colour text with the terminal's ANSI names (yellow, cyan, ...), picked for a dark background. On a light
one several of them are unreadable (xterm's yellow is #cdcd00 on white), so there the app adds DarkerOnLight, a
line filter that swaps those foreground colours for darker 256-colour ones as the screen is drawn: every view,
style and chart at once, with no colour names to keep in step.

Charts are drawn in braille (2 x 4 dots per cell) by default. Some fonts have no braille (xterm's default fixed
font among them): `blocks` draws them with quadrant blocks (2 x 2) and `ascii` with plain characters.

Chosen once at startup (configure), from flags, then the environment, then by asking the terminal.
"""
from __future__ import annotations

import os
import re
import select
import sys
import time
from dataclasses import dataclass
from functools import lru_cache

from rich.color import Color, ColorType
from rich.segment import Segment
from rich.style import Style
from textual.filter import LineFilter

CHARSETS = ("braille", "blocks", "ascii")


@dataclass
class Look:
    light: bool = False  # the terminal's background is light
    charset: str = "braille"  # how charts draw: one of CHARSETS


LOOK = Look()


def configure(light: bool | None = None, charset: str | None = None) -> Look:
    """Settle the look for this run: explicit choices win, then THETA_TUI_BACKGROUND / THETA_TUI_CHARSET, then
    detection. Call before the app starts (the background query needs the terminal to itself)."""
    LOOK.light = light if light is not None else detect_light()
    LOOK.charset = charset or detect_charset()
    return LOOK


def detect_charset(environ: dict | None = None) -> str:
    env = os.environ if environ is None else environ
    chosen = (env.get("THETA_TUI_CHARSET") or "").strip().lower()
    if chosen in CHARSETS:
        return chosen
    return "blocks" if env.get("XTERM_VERSION") else "braille"  # xterm's default font has no braille


def detect_light(environ: dict | None = None, query=None) -> bool:
    env = os.environ if environ is None else environ
    chosen = (env.get("THETA_TUI_BACKGROUND") or "").strip().lower()
    if chosen in ("light", "dark"):
        return chosen == "light"
    rgb = (query or query_background)()
    if rgb is not None:
        return luminance(rgb) > 0.5
    return colorfgbg_light(env.get("COLORFGBG", ""))


def luminance(rgb: tuple[float, float, float]) -> float:
    r, g, b = rgb
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def colorfgbg_light(value: str) -> bool:
    """COLORFGBG ('15;0', set by rxvt, Konsole, ...): its last field is the background's ANSI number."""
    try:
        background = int(value.split(";")[-1])
    except ValueError:
        return False
    return background in (7, 15) or 9 <= background <= 14


def parse_background_reply(reply: bytes) -> tuple[float, float, float] | None:
    """The terminal's answer to OSC 11, e.g. b'\\x1b]11;rgb:ffff/ffff/ffff\\x07', as 0-1 floats."""
    match = re.search(rb"\]11;rgba?:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})", reply)
    if not match:
        return None
    return tuple(int(part, 16) / (16 ** len(part) - 1) for part in match.groups())  # type: ignore[return-value]


def query_background(timeout: float = 0.5) -> tuple[float, float, float] | None:
    """Ask the terminal for its background colour (OSC 11), then for its attributes (DA1), which every terminal
    answers: once that answer is in, any OSC 11 answer is too, so nothing arrives later as stray keypresses."""
    if sys.platform == "win32" or not sys.stdin.isatty():
        return None
    import termios
    import tty

    try:
        fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
    except OSError:
        return None
    reply = b""
    try:
        saved = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            os.write(fd, b"\x1b]11;?\x1b\\\x1b[c")
            deadline = time.monotonic() + timeout
            while not re.search(rb"\x1b\[\?[0-9;]*c", reply):
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([fd], [], [], left)[0]:
                    break
                reply += os.read(fd, 256)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
    except (OSError, termios.error):
        return None
    finally:
        os.close(fd)
    return parse_background_reply(reply)


# ANSI foreground colour number -> a darker 256-colour stand-in that reads on a light background. Blue, red and
# magenta already read on white, but their bright variants and the rest are swapped; white becomes the default.
DARKER = {
    2: 28, 3: 130, 6: 30, 7: None,  # green #008700, yellow -> #af5f00, cyan -> #008787, white -> default text
    9: 160, 10: 28, 11: 130, 12: 25, 13: 127, 14: 30, 15: None,
}


@lru_cache(maxsize=1024)
def _darker(style: Style) -> Style:
    color = style.color
    if color is None or color.type not in (ColorType.STANDARD, ColorType.EIGHT_BIT) or color.number not in DARKER:
        return style
    if style.bgcolor is not None and not style.bgcolor.is_default:
        return style  # text on its own background (a cursor, a selection) was chosen to read there
    number = DARKER[color.number]
    return style + Style(color=Color.default() if number is None else Color.from_ansi(number))


class DarkerOnLight(LineFilter):
    """On a light background, swap foreground colours that would not read there for darker ones."""

    def apply(self, segments: list[Segment], background) -> list[Segment]:
        return [
            Segment(text, _darker(style), control) if style is not None and not control else Segment(text, style, control)
            for text, style, control in segments
        ]
