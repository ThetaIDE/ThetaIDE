"""What a rofi-style launcher lists and how typing ranks it: no Qt here, so the desktop launcher
(frontend/launcher.py) and the TUI's (frontend/tui/views/launcher.py) match the same way."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

CATEGORY_ORDER = ("Panel", "Plugin", "Settings", "Command")


@dataclass
class LaunchItem:
    key: str  # unique and stable, e.g. "pane:monitor", "plugin:arxiv_papers", "settings:hotkeys"
    title: str
    category: str  # one of CATEGORY_ORDER
    action: Callable[[], None]
    detail: str = ""
    icon: str | None = None  # an SVG name in frontend/icons, or a path
    keywords: tuple[str, ...] = field(default_factory=tuple)
    shortcut: str = ""


# ── matching ─────────────────────────────────────────────────────────────────

def fuzzy_match(query: str, text: str):
    """(score, matched positions) if every letter of `query` appears in `text` in order, else None.

    Contiguous runs, matches at the start of the text or of a word, and short texts score higher, so
    "mon" ranks "Monitor" above "Command monitor" and "tb" finds "TensorBoard".
    """
    query, lower = query.lower(), text.lower()
    if not query:
        return 0, []
    start = lower.find(query)
    if start >= 0:  # a plain substring beats any scattered match
        at_word = start == 0 or not lower[start - 1].isalnum()
        score = 1000 + (300 if start == 0 else 150 if at_word else 0) - len(text)
        return score, list(range(start, start + len(query)))
    positions, i = [], 0
    for ch in query:
        i = lower.find(ch, i)
        if i < 0:
            return None
        positions.append(i)
        i += 1
    score = 500 - len(text)
    for n, pos in enumerate(positions):
        if pos == 0 or not lower[pos - 1].isalnum() or (text[pos].isupper() and pos > 0 and text[pos - 1].islower()):
            score += 40  # start of a word, or a capital inside one (TensorBoard)
        if n and pos == positions[n - 1] + 1:
            score += 25  # continues the previous match
        elif n:
            score -= min(20, pos - positions[n - 1])  # gap
    return score, positions


def match_item(query: str, item: LaunchItem):
    """(score, positions in the title) for every word of the query, or None if one doesn't match.

    Each word may match the title, a keyword, the category or the detail; title matches count most.
    """
    total, title_positions = 0, set()
    for word in query.split():
        best = None
        title_hit = fuzzy_match(word, item.title)
        if title_hit:
            best = title_hit[0] + 200
            title_positions.update(title_hit[1])  # highlighted even when an alias scores higher ("tb")
        for extra, weight in [(k, 100) for k in item.keywords] + [(item.category, 0)]:
            hit = fuzzy_match(word, extra) if extra else None
            if hit and (best is None or hit[0] + weight > best):
                best = hit[0] + weight
        # The description only counts as a plain substring: scattered letters across a sentence are noise.
        if best is None and item.detail and word.lower() in item.detail.lower():
            best = 300
        if best is None:
            return None
        total += best
    return total, sorted(title_positions)


def rank(items, query: str, recent=(), categories=CATEGORY_ORDER):
    """Items matching `query`, best first, each as (item, title positions to highlight).

    With an empty query: recently opened items first (most recent first), then by category and title.
    """
    recent_index = {key: i for i, key in enumerate(recent)}
    category_index = {c: i for i, c in enumerate(categories)}
    if not query.strip():
        ordered = sorted(items, key=lambda it: (recent_index.get(it.key, len(recent_index)),
                                                category_index.get(it.category, 9), it.title.lower()))
        return [(it, []) for it in ordered]
    scored = []
    for it in items:
        hit = match_item(query, it)
        if hit is not None:
            bonus = 30 if it.key in recent_index else 0
            scored.append((-(hit[0] + bonus), category_index.get(it.category, 9), it.title.lower(), it, hit[1]))
    scored.sort(key=lambda row: row[:3])
    return [(row[3], row[4]) for row in scored]
