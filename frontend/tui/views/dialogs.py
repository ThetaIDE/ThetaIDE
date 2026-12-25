"""Screens that take over the keyboard: approvals, confirmations and the key list."""
from __future__ import annotations

from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Static

from ..fmt import clock
from .keys import VimScroll


def diff_style(line: str, is_diff: bool) -> str:
    if not is_diff:
        return ""
    if line.startswith(("+++", "---")):
        return "bold"
    if line.startswith("+"):
        return "green"
    if line.startswith("-"):
        return "red"
    if line.startswith("@@"):
        return "cyan"
    return "dim"


class ApprovalScreen(ModalScreen[bool]):
    """An agent's change waiting for the user: what it is, the exact change, and y / n. Other keys do nothing."""

    BINDINGS = [
        Binding("y", "decide(True)", "approve"),
        Binding("n,escape", "decide(False)", "reject"),
    ]
    DEFAULT_CSS = """
    ApprovalScreen { align: center middle; }
    ApprovalScreen > Vertical { width: 100%; height: 100%; border: double $warning; padding: 0 1; background: $surface; }
    ApprovalScreen #approval-title { height: auto; }
    ApprovalScreen #approval-summary { height: auto; margin-bottom: 1; }
    ApprovalScreen #approval-preview { height: 1fr; }
    ApprovalScreen #approval-keys { height: 1; }
    """

    def __init__(self, approval: dict, waiting: int):
        super().__init__()
        self.approval = approval
        self.waiting = waiting

    def compose(self) -> ComposeResult:
        a = self.approval
        more = f" · {self.waiting - 1} more waiting" if self.waiting > 1 else ""
        title = Text.assemble((a.get("title") or "Approval", "bold yellow"),
                              (f"  {a.get('client', '?')} · {a.get('tool', '?')} · asked at "
                               f"{clock(a.get('time') or 0)}{more}", "dim"))
        preview = Text()
        for line in (a.get("preview") or "(nothing more to show)").splitlines():
            preview.append(line + "\n", diff_style(line, bool(a.get("is_diff"))))
        with Vertical():
            yield Static(title, id="approval-title")
            yield Static(a.get("summary") or "", id="approval-summary")
            with VimScroll(id="approval-preview"):
                yield Static(preview)
            yield Static(Text.assemble(("y", "bold green"), " approve   ", ("n", "bold red"), " reject   ",
                                       ("j k ↑↓ Ctrl-d Ctrl-u Space G scroll the change", "dim")), id="approval-keys")

    def on_mount(self) -> None:
        self.query_one("#approval-preview").focus()

    def action_decide(self, approve: bool) -> None:
        self.dismiss(approve)



class ConfirmScreen(ModalScreen[bool]):
    BINDINGS = [Binding("y", "answer(True)", "yes"), Binding("n,escape", "answer(False)", "no")]
    DEFAULT_CSS = """
    ConfirmScreen { align: center middle; }
    ConfirmScreen > Static { width: auto; max-width: 80%; height: auto; border: round $warning; padding: 1 2;
                             background: $surface; }
    """

    def __init__(self, question: str, detail: str = ""):
        super().__init__()
        self.question = question
        self.detail = detail

    def compose(self) -> ComposeResult:
        yield Static(Text.assemble((self.question, "bold yellow"), f"\n{self.detail}\n" if self.detail else "\n",
                                   ("y", "bold green"), " yes   ", ("n", "bold red"), " no"))

    def action_answer(self, yes: bool) -> None:
        self.dismiss(yes)


HELP = """\
Everything works from the keyboard. The bottom line lists the keys for what has the focus; the focused pane \
shows a bar on its left. Lists and panes share vi's motions.

[b]Anywhere[/b]
  1 2 3 4 5      Runs · Monitor · Tools · Activity · Configs
  tab, shift+tab next / previous tab (also gt gT)
  :  ctrl+space  the launcher: find a tab, run, experiment, tool, metric or command (↑ ↓ Tab move, Enter opens; a command with its arguments runs as typed)
  ?              this list
  q              quit (the daemon keeps running)
  Q              stop the daemon and quit (asks first; runs keep training)

[b]Moving[/b] (lists, tables and text panes)
  j k ↑ ↓        a row or a line
  gg G           first / last
  ctrl+d ctrl+u  half a page
  ctrl+f ctrl+b  a page (also PgDn PgUp, space)
  enter, l       step in: open the row, or into the pane beside the list
  esc, h, ←      step back out

[b]Runs[/b]
  /              filter, Esc clears
  R              only queued and running runs
  space, v       mark a run
  u  V           unmark all · mark all shown
  m p o i f      metrics · plot · output · config · figures of the selected run
  enter, l       into that pane: metrics (enter plots one), plot, text, figures (enter opens one)
  in the plot    j k metric · b band · h the metric list beside it (j k plot, l back)
  e              each seed or their mean (in the metrics table and the plot)
  [ ]  L  s      previous / next metric · log axis · smoothing (from the list too)
  P  O           render the plot as a PNG and open it · open it again
  c              compare the marked runs (into the text pane)
  w              wait for the marked (or selected) runs
  S              stop the selected run (asks)
  n              launch an experiment (the Tools form)
  r              reload the runs
  z              let the list grow taller

[b]Monitor[/b]
  h j k l        move between charts
  [ ]            previous / next run
  enter          plot the run and metric in Runs
  a              overlay every watched run
  e              each seed / mean of seeds
  b              bell on a finished or failed run
  r              reload

[b]Tools[/b]
  enter, l       open a tool's form; in the form, enter calls it
  tab, ↑ ↓       move between fields
  esc            back
  r  e  h        on a result: run again · edit · back to the list
  o              open an image the tool returned

[b]Activity[/b]
  enter, l       the call's whole arguments and result (esc back)
  f              to the newest call (the feed follows from the last row)
  a              show this TUI's own calls too

[b]Configs[/b] (the workspace's config files, experiments first)
  /              filter
  enter, l       read the file (esc, h back)
  v              validate an experiment as the pipeline would
  L              launch it (the Tools form, filled in)
  e              edit in $VISUAL or $EDITOR
  r              reload the list

[b]Approvals[/b] (daemon only)
  y  n           approve · reject
  j k space G    scroll the change (also ctrl+d ctrl+u)
"""


KEY_WIDTH = 15  # the key column of HELP's indented lines


def help_renderable(text: str = HELP) -> Group:
    """HELP with each run of indented `keys  description` lines as a two-column grid, so a long description wraps
    in its own column instead of under the keys. Other lines (headings, prose) stay as they are, with markup."""
    parts: list = []
    rows: list[tuple[str, str]] = []

    def flush() -> None:
        if rows:
            grid = Table.grid(padding=(0, 1))  # the gap keeps a key that fills its column off the description
            grid.add_column(width=1 + KEY_WIDTH, no_wrap=True)
            grid.add_column(ratio=1)
            for keys, description in rows:
                grid.add_row(Text("  " + keys), Text(description))
            parts.append(grid)
            rows.clear()

    prose: list[str] = []
    for line in text.rstrip("\n").split("\n"):
        if line.startswith("  ") and line[2:3] != " ":
            if prose:
                parts.append(Text.from_markup("\n".join(prose)))
                prose = []
            rows.append((line[2:2 + KEY_WIDTH].rstrip(), line[2 + KEY_WIDTH:].strip()))
        else:
            flush()
            prose.append(line)
    flush()
    if prose:
        parts.append(Text.from_markup("\n".join(prose)))
    return Group(*parts)


class HelpScreen(ModalScreen[None]):
    BINDINGS = [Binding("escape,question_mark,q", "dismiss", "close")]
    DEFAULT_CSS = """
    HelpScreen { align: center middle; }
    HelpScreen > VimScroll { width: 84; max-width: 100%; height: 90%; border: round $accent; padding: 0 1;
                                  background: $surface; }
    """

    def compose(self) -> ComposeResult:
        with VimScroll():
            yield Static(help_renderable())
