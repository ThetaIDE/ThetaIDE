"""Line charts drawn in text. In braille each terminal cell is 2×4 dots, so curves get twice the columns and four
times the rows; for fonts without braille (look.LOOK.charset) a cell is 2×2: quadrant blocks, or plain ASCII."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from rich.style import Style
from rich.text import Text

from .fmt import compact_number
from .look import LOOK

# Braille dots by (row 0-3, column 0-1) of a cell.
DOTS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))
# 2×2 cells, by their bits: (row 0, col 0) 1, (row 0, col 1) 2, (row 1, col 0) 4, (row 1, col 1) 8.
QUADRANTS = " ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█"
# Plain ASCII keeps the two rows apart (' top, . bottom, : both) and lets the columns merge.
ASCII = "".join(" " if not b else ":" if b & 3 and b & 12 else "'" if b & 3 else "." for b in range(16))
RUN_COLORS = ("cyan", "magenta", "yellow", "green", "blue", "red", "white", "grey50")


@dataclass
class Line:
    """One curve: points at `steps`, and optionally a min/max band around it (None: no value there)."""
    steps: list
    values: list
    color: str = "cyan"
    low: list | None = None
    high: list | None = None


@dataclass
class Chart:
    rows: list[Text]
    y_labels: list[str] = field(default_factory=list)  # one per row (blank for most), label_width wide
    x_labels: str = ""  # plot_width wide, under the plot
    label_width: int = 0
    plot_width: int = 0
    empty: bool = True


def symlog(v: float) -> float:
    return math.copysign(math.log10(1 + abs(v)), v)


def unsymlog(y: float) -> float:
    return math.copysign(10 ** abs(y) - 1, y)


def smooth(values: list, weight: float) -> list:
    """TensorBoard's smoothing: an exponential moving average, debiased so the curve starts where the data does."""
    if weight <= 0:
        return values
    last, count, out = 0.0, 0, []
    for v in values:
        if v is None or not math.isfinite(v):
            out.append(v)
            continue
        last = last * weight + (1 - weight) * v
        count += 1
        out.append(last / (1 - weight ** count))
    return out


def _ok(v: object) -> bool:
    return v is not None and math.isfinite(v)


def render_chart(lines: list[Line], width: int, height: int, *, log_y: bool = False, band: bool = False,
                 label_width: int = 9, bare: bool = False) -> Chart:
    """Draw `lines` in `width` × `height` cells. `bare` leaves out the x axis rows; label_width=0 the y labels."""
    plot_width = max(4, width - (label_width + 1 if label_width else 0))
    plot_rows = max(1, height - (0 if bare else 2))
    ty = symlog if log_y else (lambda v: v)

    x0 = y0 = math.inf
    x1 = y1 = -math.inf
    for line in lines:
        series = [line.values] + ([line.low or [], line.high or []] if band else [])
        for i, s in enumerate(line.steps):
            if not _ok(s):
                continue
            ys = [ty(seq[i]) for seq in series if i < len(seq) and _ok(seq[i])]
            if ys:
                y0, y1 = min(y0, *ys), max(y1, *ys)
                x0, x1 = min(x0, s), max(x1, s)
    empty = not math.isfinite(y0)
    if empty:
        x0, x1, y0, y1 = 0.0, 1.0, 0.0, 1.0
    if x0 == x1:
        x0, x1 = x0 - 1, x1 + 1
    if y0 == y1:
        pad = abs(y0) * 0.1 or 1
        y0, y1 = y0 - pad, y1 + pad

    braille = LOOK.charset == "braille"
    cell_rows = 4 if braille else 2
    glyphs = QUADRANTS if LOOK.charset == "blocks" else ASCII
    W, H = plot_width * 2, plot_rows * cell_rows
    bits = [0] * (plot_width * plot_rows)
    colors: list[str | None] = [None] * len(bits)
    faint = [False] * len(bits)

    def px(s: float) -> int:
        return round((s - x0) / (x1 - x0) * (W - 1))

    def py(v: float) -> int:
        return round((1 - (ty(v) - y0) / (y1 - y0)) * (H - 1))

    def dot(x: int, y: int, color: str, dim: bool) -> None:
        if 0 <= x < W and 0 <= y < H:
            cell = (y // cell_rows) * plot_width + (x >> 1)
            bits[cell] |= DOTS[y & 3][x & 1] if braille else 1 << ((y & 1) * 2 + (x & 1))
            if not dim or colors[cell] is None or faint[cell]:
                colors[cell] = color
                faint[cell] = dim

    def segment(ax: int, ay: int, bx: int, by: int, color: str, dim: bool) -> None:
        # Bresenham: every dot between two points, so steep curves stay connected.
        dx, dy = abs(bx - ax), -abs(by - ay)
        sx, sy = (1 if ax < bx else -1), (1 if ay < by else -1)
        err = dx + dy
        while True:
            dot(ax, ay, color, dim)
            if ax == bx and ay == by:
                return
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                ax += sx
            if e2 <= dx:
                err += dx
                ay += sy

    if band:
        for line in lines:
            for i, s in enumerate(line.steps):
                lo = line.low[i] if line.low and i < len(line.low) else None
                hi = line.high[i] if line.high and i < len(line.high) else None
                if _ok(s) and _ok(lo) and _ok(hi):
                    segment(px(s), py(lo), px(s), py(hi), line.color, True)
    for line in lines:
        previous = None
        for s, v in zip(line.steps, line.values):
            if not _ok(s) or not _ok(v):
                previous = None  # a gap: NaN, inf or nothing logged
                continue
            point = (px(s), py(v))
            if previous:
                segment(*previous, *point, line.color, False)
            else:
                dot(*point, line.color, False)
            previous = point

    rows = []
    for r in range(plot_rows):
        text = Text(no_wrap=True, overflow="crop")
        run, style = "", None
        for c in range(plot_width):
            i = r * plot_width + c
            ch = " " if not bits[i] else chr(0x2800 + bits[i]) if braille else glyphs[bits[i]]
            cell_style = style if ch == " " else Style(color=colors[i], dim=faint[i])
            if cell_style != style and run:
                text.append(run, style)
                run = ""
            run += ch
            style = cell_style
        text.append(run, style)
        rows.append(text)

    def label(y: float) -> str:
        return compact_number(unsymlog(y) if log_y else y)

    y_labels = []
    for r in range(plot_rows):
        at = y1 if r == 0 else y0 if r == plot_rows - 1 else (y0 + y1) / 2 if r == (plot_rows - 1) // 2 else None
        y_labels.append(("" if at is None or empty else label(at))[:label_width].rjust(label_width))

    axis = [" "] * plot_width
    if not empty:
        def place(text: str, start: int) -> None:
            start = max(0, min(plot_width - len(text), start))
            for k, ch in enumerate(text[: plot_width - start]):
                axis[start + k] = ch
        mid = compact_number((x0 + x1) / 2)
        place(compact_number(x0), 0)
        place(mid, plot_width // 2 - len(mid) // 2)
        right = compact_number(x1)
        place(right, plot_width - len(right))
    return Chart(rows, y_labels, "".join(axis), label_width, plot_width, empty)


def chart_text(chart: Chart) -> Text:
    """The whole chart, labels and axes included, as one Text."""
    out = Text(no_wrap=True, overflow="crop")
    last = len(chart.rows) - 1
    for r, row in enumerate(chart.rows):
        if chart.label_width:
            out.append(chart.y_labels[r] + ("┤" if r in (0, last) else "│"), "dim")
        out.append_text(row)
        out.append("\n")
    pad = " " * chart.label_width
    out.append(f"{pad}└{'─' * chart.plot_width}\n", "dim")
    out.append(f"{pad} {chart.x_labels}", "dim")
    return out
