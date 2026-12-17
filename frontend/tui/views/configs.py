"""The workspace's config files: read one, validate an experiment as the pipeline would, launch it, or edit it."""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path

from rich.syntax import Syntax
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from ..client import McpClient, McpError
from ..fmt import pretty_result
from ..look import LOOK
from ..widgets import LegibleHighlight
from .keys import DetailScroll

# list_configs names the workspace's configs relative to its config folder, and read_file takes those names as
# they are (a path that starts with a config group is inside the config folder).


def config_dir(workspace: Path) -> Path:
    """The workspace's config folder on this machine, as ThetaIDE resolves it."""
    try:
        from src.app.workspace import WorkspacePaths
        return Path(WorkspacePaths(workspace).config)
    except Exception:  # the TUI running outside a ThetaIDE checkout
        return workspace / "src/usr/config"


def is_experiment(path: str) -> bool:
    return bool(re.match(r"experiments?/", path)) and not re.search(r"(^|/)_", path)


def experiment_name(path: str) -> str:
    """"experiment/cartpole.yaml" -> "cartpole", as launch_experiment and validate_experiment take it."""
    return re.sub(r"\.ya?ml$", "", re.sub(r"^experiments?/", "", path))


def ordered_files(groups: dict[str, list[str]]) -> list[str]:
    """list_configs' groups as one list, experiments first: they are what gets launched."""
    order = sorted(groups, key=lambda g: (0 if re.fullmatch(r"experiments?", g) else 1, g))
    return [path for group in order for path in groups[group]]


class FileList(LegibleHighlight):
    BINDINGS = [
        Binding("j", "cursor_down", show=False),
        Binding("k", "cursor_up", show=False),
        Binding("G", "last", show=False),
        Binding("enter,l", "select", "read"),
    ]


class ConfigsView(Vertical):
    BINDINGS = [
        Binding("slash", "filter", "filter"),
        Binding("escape", "back", "back", show=False),
        Binding("l,right", "into_file", "read", show=False),
        Binding("h,left", "back", "list", show=False),
        Binding("r", "reload", "reload"),
        Binding("e", "edit", "edit"),
        Binding("v", "validate", "validate"),
        Binding("L", "launch", "launch"),
    ]
    DEFAULT_CSS = """
    ConfigsView #configs-status { height: 1; color: $text-muted; }
    ConfigsView #configs-filter { display: none; height: 1; border: none; padding: 0 1; }
    ConfigsView #configs-filter.open { display: block; }
    ConfigsView #configs-body { height: 1fr; }
    ConfigsView #configs-list { width: 36%; max-width: 48; min-width: 24; height: 1fr; border: none; }
    ConfigsView #configs-file { width: 1fr; height: 1fr; border: round $panel-lighten-2; padding: 0 1; }
    ConfigsView #configs-file:focus { border: round $accent; }
    """

    def __init__(self, client: McpClient, workspace: Path, **kwargs):
        super().__init__(**kwargs)
        self.client = client
        self.workspace = workspace
        self.files: list[str] | None = None
        self.filter_text = ""
        self.shown: tuple[str, str] | None = None  # (kind, path): "file" or "validation"

    def compose(self) -> ComposeResult:
        yield Static("Loading…", id="configs-status")
        yield Input(placeholder="filter files (Esc clears)", id="configs-filter")
        with Horizontal(id="configs-body"):
            yield FileList(id="configs-list")
            with DetailScroll(id="configs-file", back_to="#configs-list"):
                yield Static(id="configs-text")

    @property
    def list(self) -> FileList:
        return self.query_one(FileList)

    def focus_default(self) -> None:
        if self.files is None:
            self.load()
        self.list.focus()

    # ── Loading ──────────────────────────────────────────────

    @work(exclusive=True, group="configs-list")
    async def load(self) -> None:
        try:
            groups = await self.client.call_json("list_configs") or {}
        except McpError as error:
            self._status(str(error), "red")
            return
        self.files = ordered_files(groups)
        self._fill()

    def _fill(self) -> None:
        current = self.current
        visible = [f for f in self.files or [] if self.filter_text.lower() in f.lower()]
        options = self.list
        options.clear_options()
        options.add_options([Option(Text(f, "" if is_experiment(f) else "dim"), id=f) for f in visible])
        if visible:
            options.highlighted = visible.index(current) if current in visible else 0
        total = len(self.files or [])
        self._status(f"{len(visible)} of {total} match /{self.filter_text}" if self.filter_text
                     else f"{total} config files")

    @property
    def current(self) -> str | None:
        options = self.list
        if options.highlighted is None or options.option_count == 0:
            return None
        return options.get_option_at_index(options.highlighted).id

    def _status(self, text: str, style: str = "") -> None:
        self.query_one("#configs-status", Static).update(Text(text, style))

    def _show(self, title: str, body, error: bool = False) -> None:
        panel = self.query_one("#configs-file", DetailScroll)
        panel.border_title = title
        self.query_one("#configs-text", Static).update(Text(body, "red") if error and isinstance(body, str) else body)
        panel.scroll_home(animate=False)

    @on(OptionList.OptionHighlighted, "#configs-list")
    def _highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.read(event.option.id)

    @on(OptionList.OptionSelected, "#configs-list")
    def _selected(self) -> None:
        self.action_into_file()

    @work(exclusive=True, group="configs-read")
    async def read(self, path: str) -> None:
        self.shown = ("file", path)
        self._show(path, Text("Loading…", "dim"))
        try:
            outcome = await self.client.call_tool("read_file", {"path": path})
        except McpError as error:
            self._show(path, str(error), error=True)
            return
        if outcome.is_error:
            self._show(path, outcome.text, error=True)
        else:
            self._show(path, Syntax(outcome.text, "yaml", theme="ansi_light" if LOOK.light else "ansi_dark", word_wrap=True, background_color="default"))

    @work(exclusive=True, group="configs-read")
    async def validate(self, path: str) -> None:
        name = experiment_name(path)
        self.shown = ("validation", path)
        self._show(f"validate {name}", Text("Validating as the pipeline would…", "dim"))
        try:
            outcome = await self.client.call_tool("validate_experiment", {"path": name})
        except McpError as error:
            self._show(f"validate {name}", str(error), error=True)
            return
        self._show(f"validate {name}", pretty_result(outcome.text), error=outcome.is_error)

    # ── Keys ─────────────────────────────────────────────────

    def action_filter(self) -> None:
        box = self.query_one("#configs-filter", Input)
        box.add_class("open")
        box.focus()

    @on(Input.Changed, "#configs-filter")
    def _filter_changed(self, event: Input.Changed) -> None:
        self.filter_text = event.value
        self._fill()

    @on(Input.Submitted, "#configs-filter")
    def _filter_done(self) -> None:
        self.list.focus()

    def action_back(self) -> None:
        box = self.query_one("#configs-filter", Input)
        if self.app.focused is box or (self.filter_text and self.app.focused is self.list):
            box.value = ""
            box.remove_class("open")
            self.filter_text = ""
            self._fill()
        self.list.focus()

    def action_into_file(self) -> None:
        if self.current:
            self.query_one("#configs-file").focus()

    def action_reload(self) -> None:
        self.load()

    def _experiment(self) -> str | None:
        path = self.current
        if path and not is_experiment(path):
            self.app.say("Only experiment files (experiment/…) can be validated or launched.", "yellow")
            return None
        return path

    def action_validate(self) -> None:
        if path := self._experiment():
            self.validate(path)

    def action_launch(self) -> None:
        if path := self._experiment():
            self.app.open_tool("launch_experiment", {"path": experiment_name(path)})

    def action_edit(self) -> None:
        path = self.current
        if not path:
            return
        folder = config_dir(self.workspace)
        file = folder / path
        if not file.exists():
            self.app.say(f"Cannot find {path} on this machine under {folder}.", "red")
            return
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
        # The editor takes the terminal until it exits; Textual redraws after.
        try:
            with self.app.suspend():
                result = subprocess.run([*shlex.split(editor), str(file)])
        except OSError as error:
            self.app.say(f"{editor}: {error}", "red")
            return
        self.app.say(f"Edited {path}." if result.returncode == 0 else f"{editor} exited with {result.returncode}.",
                     timeout=4)
        self.read(path)
