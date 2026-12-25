"""A rofi-style launcher, as the desktop window's (frontend/launcher.py): type to jump to a tab, a pane, a run,
an experiment, a tool, a metric or a command.

`:` opens it. Letters in order are enough ("cmp" finds "Compare the marked runs"); every word must match the
title, a keyword or the category. ↑ ↓, Tab, Ctrl+N/P or Ctrl+J/K move, Enter opens, Esc closes. With nothing
typed, what was opened most recently comes first. A command typed with its arguments (`launch cartpole seeds=1,2`,
`f dqn`, `tab mon`) is offered first and runs as typed, as vi's ":" line did. Matching is shared with the desktop
launcher (frontend/launch_match.py).
"""
from __future__ import annotations

from collections.abc import Callable

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from frontend.launch_match import LaunchItem, rank

from ..commands import parse
from ..widgets import LegibleHighlight

CATEGORIES = ("Tab", "Command", "Pane", "Run", "Experiment", "Tool", "Metric")
SHOWN = 30  # rows listed at most (18 fit); typing narrows the rest. Each costs a little on every keystroke
BOX_WIDTH = 88  # the box's width in its CSS
RECENT_LIMIT = 12
RECENT: list[str] = []  # item keys, most recent first (this session)
TYPED: dict[str, LaunchItem] = {}  # the typed commands among them, so they can be offered again


def remember(item: LaunchItem) -> None:
    if item.key in RECENT:
        RECENT.remove(item.key)
    RECENT.insert(0, item.key)
    del RECENT[RECENT_LIMIT:]
    if item.key.startswith("cmd:"):
        TYPED[item.key] = item
    for key in [k for k in TYPED if k not in RECENT]:
        del TYPED[key]


def typed_command(text: str, run: Callable[[str], None]) -> tuple[LaunchItem, bool] | None:
    """The text as a command line: (its row, whether it comes first). It comes first when it names a command
    exactly and has what that command needs; otherwise it is offered last, after what the words match."""
    line = text.strip().removeprefix(":").strip()
    parsed = parse(line)
    if not line or parsed.command is None:
        return None
    command = parsed.command
    item = LaunchItem(f"cmd:{line}", f":{line}", "Command", lambda: run(line), detail=command.help)
    word = parsed.word.lower()
    exact = word == command.name or word in command.aliases
    needs = bool(command.args) and not command.args.startswith("[")
    return item, exact and (bool(parsed.args) or not needs)


def item_prompt(item: LaunchItem, positions: list[int], width: int, plain: bool = False) -> Text:
    """A row, one line `width` wide: the title, its matched letters marked, the detail dimmed after it, cut to fit;
    the shortcut and category on the right. `plain` leaves the colours out (the highlighted row: see
    LegibleHighlight). Plain Text rather than a Rich table: Textual measures every row on each keystroke, and a
    table costs a full layout each time (a few hundred ms with a few hundred runs)."""
    side = Text()
    if item.shortcut:
        side.append(item.shortcut, "" if plain else "bold")
        side.append("  ")
    side.append(item.category, "" if plain else "dim")
    left = Text(item.title, no_wrap=True)
    for at in positions:
        left.stylize("bold underline" if plain else "bold cyan", at, at + 1)
    if item.detail:
        left.append(f"  {item.detail}", "" if plain else "dim")
    room = max(1, width - side.cell_len - 1)
    left.truncate(room, overflow="ellipsis", pad=True)
    return Text.assemble(left, " ", side, no_wrap=True, end="")


class Results(LegibleHighlight, can_focus=False):
    """The ranked rows. The keys stay in the search box; the screen moves the highlight."""

    def plain_prompt(self, option: Option) -> object | None:
        found = self.screen.rows.get(option.id or "") if isinstance(self.screen, LauncherScreen) else None
        return item_prompt(*found, self.screen.row_width, plain=True) if found else None


class LauncherScreen(ModalScreen[LaunchItem | None]):
    BINDINGS = [
        Binding("escape,ctrl+space", "dismiss(None)", "close", show=False, priority=True),
        Binding("down,ctrl+n,ctrl+j,tab", "move(1)", show=False, priority=True),
        Binding("up,ctrl+p,ctrl+k,shift+tab", "move(-1)", show=False, priority=True),
        Binding("pagedown", "move(10)", show=False, priority=True),
        Binding("pageup", "move(-10)", show=False, priority=True),
    ]
    DEFAULT_CSS = """
    LauncherScreen { align: center top; }
    LauncherScreen > Vertical { width: 88; max-width: 100%; height: auto; max-height: 90%; margin-top: 2;
                                border: round $accent; background: $surface; padding: 0 1; }
    LauncherScreen #launcher-query, LauncherScreen #launcher-query:focus { height: 1; border: none; padding: 0;
                                background: transparent; }
    LauncherScreen #launcher-rule { height: 1; color: $text-muted; }
    /* the scrollbar's column is kept whether or not it shows, so every row has the same width */
    LauncherScreen Results { height: auto; max-height: 18; border: none; padding: 0; background: transparent;
                             scrollbar-size-vertical: 1; scrollbar-gutter: stable; }
    /* the keys stay in the search box, so the list never has the focus: show its cursor anyway */
    LauncherScreen Results > .option-list--option-highlighted { color: $block-cursor-foreground;
        background: $block-cursor-background; text-style: bold; }
    LauncherScreen #launcher-hint { height: 1; color: $text-muted; }
    """

    def __init__(self, items: list[LaunchItem], run_typed: Callable[[str], None]):
        super().__init__()
        self.items = items
        self.run_typed = run_typed
        self.rows: dict[str, tuple[LaunchItem, list[int]]] = {}

    @property
    def row_width(self) -> int:
        """A row's width: the box (88, or the screen when narrower) less its border and padding (4) and the
        scrollbar's column (1)."""
        return min(BOX_WIDTH, self.app.size.width) - 5

    def on_resize(self) -> None:
        self.show(self.query_one("#launcher-query", Input).value)

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Input(placeholder="Search tabs, runs, experiments, tools, metrics and commands",
                        id="launcher-query", select_on_focus=False)
            yield Static("─" * 200, id="launcher-rule")
            yield Results(id="launcher-results")
            yield Static(id="launcher-hint")

    def on_mount(self) -> None:
        self.show("")
        self.query_one("#launcher-query", Input).focus()

    def set_items(self, items: list[LaunchItem]) -> None:
        """New items while open (the experiments arrive after the first open): the list follows the query."""
        self.items = items
        self.show(self.query_one("#launcher-query", Input).value)

    @on(Input.Changed, "#launcher-query")
    def _typed(self, event: Input.Changed) -> None:
        self.show(event.value)

    def show(self, query: str) -> None:
        words = query.strip().removeprefix(":").strip()
        pool = self.items + [item for key, item in TYPED.items() if key in RECENT]
        if words:
            ranked = rank(pool, words, RECENT, CATEGORIES)
        else:  # the most recent first, then each category in the app's own order (tabs 1 to 5…)
            recent = {key: i for i, key in enumerate(RECENT)}
            ranked = [(item, []) for item in sorted(pool, key=lambda it: (
                recent.get(it.key, len(recent)), CATEGORIES.index(it.category) if it.category in CATEGORIES else 99))]
        typed = typed_command(query, self.run_typed)
        rows = [r for r in ranked if not typed or r[0].key != typed[0].key][:SHOWN]
        if typed and typed[1]:
            rows.insert(0, (typed[0], []))
        elif typed:
            rows.append((typed[0], []))
        self.rows = {f"r{i}": row for i, row in enumerate(rows)}
        results = self.query_one(Results)
        results.clear_options()
        width = self.row_width
        results.add_options([Option(item_prompt(item, positions, width), id=key)
                             for key, (item, positions) in self.rows.items()])
        if rows:
            results.highlighted = 0
        more = len(ranked) - min(len(ranked), SHOWN)
        count = f"{len(ranked)} match" + ("" if len(ranked) == 1 else "es")
        hint = (count + (f", the first {SHOWN} shown" if more > 0 else "")) if words else \
            "↑ ↓ Tab move · Enter open · Esc close · a command with arguments runs as typed"
        if words and not rows:
            hint = "Nothing matches. :help lists the commands."
        self.query_one("#launcher-hint", Static).update(Text(hint, no_wrap=True, overflow="ellipsis"))

    def action_move(self, by: int) -> None:
        results = self.query_one(Results)
        count = results.option_count
        if count:
            at = results.highlighted if results.highlighted is not None else 0
            if abs(by) == 1:
                results.highlighted = (at + by) % count  # wraps, as rofi does
            else:
                results.highlighted = max(0, min(count - 1, at + by))
            results.scroll_to_highlight()

    @on(Input.Submitted, "#launcher-query")
    def _enter(self, event: Input.Submitted) -> None:
        event.stop()
        results = self.query_one(Results)
        if results.highlighted is not None and results.option_count:
            self._open(results.get_option_at_index(results.highlighted).id)

    @on(OptionList.OptionSelected, "#launcher-results")
    def _clicked(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self._open(event.option.id)

    def _open(self, key: str | None) -> None:
        found = self.rows.get(key or "")
        if found:
            remember(found[0])
            self.dismiss(found[0])
