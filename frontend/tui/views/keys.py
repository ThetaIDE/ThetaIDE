"""Keyboard building blocks shared by the views: every pane the TUI shows can be reached and read without a mouse."""
from __future__ import annotations

from textual.binding import Binding
from textual.containers import VerticalScroll

# The motions every list and text pane understands (gg is the app's chord: it scrolls the focused pane home).
SCROLL_KEYS = [
    Binding("j,down", "scroll_down", "down", show=False),
    Binding("k,up", "scroll_up", "up", show=False),
    Binding("ctrl+d", "half_page(1)", "half page down", show=False),
    Binding("ctrl+u", "half_page(-1)", "half page up", show=False),
    Binding("ctrl+f,pagedown,space", "page_down", "page down", show=False),
    Binding("ctrl+b,pageup", "page_up", "page up", show=False),
    Binding("G,end", "scroll_end", "end", show=False),
    Binding("home", "scroll_home", "top", show=False),
]


class VimScroll(VerticalScroll):
    """A text pane that takes the focus and scrolls with vi's keys. The focused one shows a bar on its left."""

    BINDINGS = SCROLL_KEYS
    DEFAULT_CSS = """
    VimScroll { border-left: blank; }
    VimScroll:focus { border-left: outer $accent; }
    """

    def action_half_page(self, direction: int) -> None:
        self.scroll_relative(y=direction * max(1, self.scrollable_content_region.height // 2), animate=False)

    def action_scroll_down(self) -> None:
        self.scroll_relative(y=1, animate=False)

    def action_scroll_up(self) -> None:
        self.scroll_relative(y=-1, animate=False)

    def action_scroll_end(self) -> None:
        self.scroll_end(animate=False)

    def action_scroll_home(self) -> None:
        self.scroll_home(animate=False)


class StepsBack:
    """A detail pane that Esc, h or ← leave for the list it belongs to (the widget matching `back_to`)."""

    back_to: str | None = None
    BACK_KEYS = [Binding("escape,h,left", "leave", "back")]

    def action_leave(self) -> None:
        if self.back_to:
            self.screen.query_one(self.back_to).focus()


class DetailScroll(StepsBack, VimScroll):
    BINDINGS = StepsBack.BACK_KEYS

    def __init__(self, *children, back_to: str | None = None, **kwargs):
        super().__init__(*children, **kwargs)
        self.back_to = back_to
