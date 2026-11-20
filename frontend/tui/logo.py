"""ThetaIDE's icon (frontend/icons/theta_bracket_icon.svg) as terminal art, the way fastfetch draws a logo.

Line art: the icon's rounded tile as a one-pixel outline around its bracket theta, on a 20 x 20 grid kept here
as text ('#' drawn, '.' left transparent). Everything is drawn in the terminal's own text colour, so the logo
follows light and dark themes. Kept in step with tui/src/ui/Logo.tsx. Each terminal row draws two grid rows with
half blocks, so pixels come out about square.
"""
from __future__ import annotations

from rich.text import Text

PIXELS = (
    "..################..",
    ".#................#.",
    "#..................#",
    "#..................#",
    "#...####....####...#",
    "#...####....####...#",
    "#...###......###...#",
    "#...###......###...#",
    "#...###......###...#",
    "#...###.####.###...#",
    "#...###.####.###...#",
    "#...###......###...#",
    "#...###......###...#",
    "#...###......###...#",
    "#...####....####...#",
    "#...####....####...#",
    "#..................#",
    "#..................#",
    ".#................#.",
    "..################..",
)
WIDTH = len(PIXELS[0])
# (top pixel drawn, bottom pixel drawn) -> the half block that shows them
BLOCKS = {(True, True): "█", (True, False): "▀", (False, True): "▄", (False, False): " "}


def logo_lines() -> list[str]:
    """The icon's terminal rows: WIDTH characters each, half as many rows as PIXELS."""
    return [
        "".join(BLOCKS[top == "#", bottom == "#"] for top, bottom in zip(PIXELS[row], PIXELS[row + 1]))
        for row in range(0, len(PIXELS), 2)
    ]


def logo() -> Text:
    """The icon, unstyled: it takes the terminal's text colour."""
    return Text("\n".join(logo_lines()), no_wrap=True, overflow="crop")
