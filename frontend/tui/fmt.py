"""Small text helpers shared by the views."""
from __future__ import annotations

import base64
import json
import math
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

BLOCKS = "▁▂▃▄▅▆▇█"
ASCII_LEVELS = "_.-=^"  # sparklines when the charset is ascii (look.LOOK.charset)
PENDING = frozenset({"queued", "starting", "running"})

STATUS_COLORS = {
    "running": "cyan", "starting": "cyan", "queued": "blue",
    "completed": "green", "done": "green", "finished": "green",
    "failed": "red", "error": "red", "stopped": "yellow", "cancelled": "yellow",
}


def is_pending(run: dict | None) -> bool:
    return bool(run) and run.get("status") in PENDING


def status_color(status: object) -> str:
    return STATUS_COLORS.get(status, "grey50") if isinstance(status, str) else "grey50"


def finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def compact_number(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return str(value)
    if not math.isfinite(value):
        return str(value)
    magnitude = abs(value)
    if magnitude != 0 and (magnitude >= 1e5 or magnitude < 1e-3):
        return f"{value:.2e}"
    return f"{float(f'{value:.4g}'):g}"


def format_value(value: object, fmt: str = ".4g") -> str:
    """A value in a Python format spec, as the window shows it; "—" when missing."""
    if value is None:
        return "—"
    if not finite(value):
        return str(value)
    try:
        if fmt.endswith("f") and abs(value) >= 1e7:
            return f"{value:.2e}"
        return format(value, fmt)
    except (ValueError, TypeError):
        return compact_number(value)


def fit(text: str, width: int) -> str:
    """`text` on one line, exactly `width` wide: padded, or cut with an ellipsis."""
    if width <= 0:
        return ""
    flat = " ".join(str(text).split())
    return flat.ljust(width) if len(flat) <= width else flat[: max(0, width - 1)] + "…"


def with_spread(data: dict | None, fmt: str) -> str:
    """The last value, or across seeds their mean ± std, the std to the value's precision: 171.1 ± 0.0,
    0.8299 ± 0.0012, 1.2e+05 ± 3.4e+03."""
    value = format_value((data or {}).get("last"), fmt)
    std = (data or {}).get("std")
    if std is None:
        return value
    if not finite(std) or "e" in value.lower() or not finite((data or {}).get("last")):
        return f"{value} ± {format_value(std, fmt)}"
    decimals = len(value.partition(".")[2])
    return f"{value} ± {std:.{decimals}f}"


def sparkline(values: list[float], width: int) -> str:
    """A one-line chart of `values`, `width` characters wide (non-finite values become gaps)."""
    if not values or width <= 0:
        return ""
    n = min(width, len(values))
    picked = [values[i if len(values) <= width else round(i * (len(values) - 1) / (width - 1 or 1))] for i in range(n)]
    good = [v for v in picked if finite(v)]
    if not good:
        return " " * n
    from .look import LOOK

    levels = ASCII_LEVELS if LOOK.charset == "ascii" else BLOCKS
    low, high = min(good), max(good)
    out = []
    for v in picked:
        if not finite(v):
            out.append(" ")
        else:
            level = (len(levels) - 1) // 2 if high == low else round((v - low) / (high - low) * (len(levels) - 1))
            out.append(levels[level])
    return "".join(out)


def parse_time(value: object) -> datetime | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed


def clock(seconds: float) -> str:
    return datetime.fromtimestamp(seconds).strftime("%H:%M:%S")


def short_time(value: object, now: datetime | None = None) -> str:
    """An ISO time (or epoch seconds) as a short local time: "14:03", or "Nov 15 14:03" on another day."""
    when = parse_time(value)
    if when is None:
        return str(value)[:16] if isinstance(value, str) else ""
    now = now or datetime.now()
    if when.date() == now.date():
        return when.strftime("%H:%M")
    return f"{when.strftime('%b')} {when.day} {when.strftime('%H:%M')}"


def elapsed(started: object, now: datetime | None = None) -> str:
    """"3 min", "1 h 05 min" since an ISO time."""
    when = parse_time(started)
    if when is None:
        return ""
    s = max(0, round(((now or datetime.now()) - when).total_seconds()))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    h = s // 3600
    if h < 48:
        return f"{h} h {(s % 3600) // 60:02d} min"
    return f"{h // 24} d"


def duration(ms: float | None) -> str:
    if ms is None:
        return ""
    if ms < 1000:
        return f"{ms:.0f} ms"
    if ms < 60_000:
        return f"{ms / 1000:.1f} s"
    return f"{int(ms // 60_000)} min {round((ms % 60_000) / 1000)} s"


def inline_args(args: dict[str, Any] | None) -> str:
    """Arguments in one line: `run_id=abc, seeds=[1,2]`."""
    if not args:
        return ""
    return ", ".join(f"{k}={v if isinstance(v, str) else json.dumps(v, separators=(',', ':'))}" for k, v in args.items())


def pretty_result(text: str) -> str:
    """Indented JSON when it is JSON, else as sent."""
    trimmed = text.strip()
    if trimmed.startswith(("{", "[")):
        try:
            return json.dumps(json.loads(trimmed), indent=2)
        except ValueError:
            pass  # truncated JSON: show it as it came
    return text


def save_images(content: list[dict], label: str, folder: Path | None = None) -> list[Path]:
    """Write a result's images to files (the terminal cannot show them) and return their paths."""
    images = [c for c in content if c.get("type") == "image" and c.get("data")]
    if not images:
        return []
    folder = folder or Path(tempfile.gettempdir()) / "thetaide-tui"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    paths = []
    for index, image in enumerate(images, 1):
        extension = (image.get("mimeType") or "image/png").split("/")[-1].replace("jpeg", "jpg")
        path = folder / f"{label}-{stamp}-{index}.{extension}"
        path.write_bytes(base64.b64decode(image["data"]))
        paths.append(path)
    return paths


def open_file(path: Path) -> None:
    """Open a file with the desktop's default program."""
    if sys.platform == "darwin":
        command = ["open", str(path)]
    elif sys.platform == "win32":
        command = ["cmd", "/c", "start", "", str(path)]
    else:
        command = ["xdg-open", str(path)]
    try:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError:
        pass
