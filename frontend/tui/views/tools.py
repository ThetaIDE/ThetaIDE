"""Every tool the server offers: pick one, fill in its arguments, call it, read the result."""
from __future__ import annotations

import json
import time
from pathlib import Path

from rich.table import Table
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import ContentSwitcher, Input, OptionList, Static
from textual.widgets.option_list import Option
from textual.worker import Worker

from ..client import McpClient, McpError, ToolOutcome
from ..fmt import fit, open_file, pretty_result, save_images
from ..schema import MISSING, Field, build_arguments, fields_of, is_mutating
from ..widgets import LegibleHighlight
from .keys import VimScroll


def tool_prompt(tool: dict, name_width: int, plain: bool = False) -> Table:
    """A tool's row: its name, and its description wrapping in a column of its own beside it rather than back
    under the name. `plain` leaves the colours out (the highlighted row: see LegibleHighlight)."""
    row = Table.grid(expand=True)
    row.add_column(width=name_width, no_wrap=True)
    row.add_column(ratio=1)
    name_style = "bold" if plain else "bold yellow" if is_mutating(tool) else "bold cyan"
    row.add_row(Text(fit(tool["name"], name_width).rstrip(), name_style),
                Text(" ".join((tool.get("description") or "").split()), "" if plain else "dim"))
    return row


class ToolList(LegibleHighlight):
    BINDINGS = [
        Binding("j", "cursor_down", show=False),
        Binding("k", "cursor_up", show=False),
        Binding("G", "last", show=False),
        Binding("enter,l", "select", "open form"),
    ]

    def __init__(self, tools: list[dict], name_width: int, **kwargs):
        self.tools_by_name = {t["name"]: t for t in tools}
        self.name_width = name_width
        super().__init__(*(Option(tool_prompt(t, name_width), id=t["name"]) for t in tools), **kwargs)

    def plain_prompt(self, option: Option) -> Table | None:
        tool = self.tools_by_name.get(option.id or "")
        return tool_prompt(tool, self.name_width, plain=True) if tool else None


class FieldRow(Horizontal):
    DEFAULT_CSS = """
    FieldRow { height: auto; }
    FieldRow .field-name { width: 20; padding: 0 1 0 0; height: 1; }
    FieldRow Input { width: 1fr; height: 1; border: none; padding: 0 1; background: ansi_default; }
    FieldRow Input:focus { border: none; background: ansi_default; color: ansi_cyan; }
    FieldRow .field-error { width: auto; max-width: 50%; color: $error; padding: 0 0 0 1; height: auto; }
    """

    def __init__(self, field: Field, value: str, index: int):
        super().__init__()
        self.field = field
        self.value = value
        self.index = index

    def compose(self) -> ComposeResult:
        name = Text(fit(self.field.name, 19).rstrip(), "bold" if self.field.required else "")
        yield Static(name, classes="field-name")
        placeholder = "" if self.field.default is MISSING else json.dumps(self.field.default)
        yield Input(self.value, placeholder=placeholder, id=f"field-{self.index}")
        yield Static(classes="field-error")


class ToolsView(Vertical):
    BINDINGS = [
        Binding("escape", "back", "back"),
        Binding("enter", "submit", "call", show=False),
        Binding("down", "field(1)", "next field", show=False),
        Binding("up", "field(-1)", "previous field", show=False),
        Binding("e", "edit", "edit"),
        Binding("h,left", "to_list", "tools", show=False),
        Binding("r", "rerun", "run again"),
        Binding("o", "open_image", "open image"),
    ]
    DEFAULT_CSS = """
    ToolsView #tools-switcher { height: 1fr; }
    ToolsView #tools-list { height: 1fr; border: none; }
    ToolsView #tools-list-note { height: 1; color: $text-muted; }
    ToolsView .tool-header { height: auto; margin-bottom: 1; }
    ToolsView #form-fields { height: auto; max-height: 70%; }
    ToolsView #form-hint { height: auto; margin-top: 1; color: $text-muted; }
    ToolsView #result-status { height: auto; }
    ToolsView #result-scroll { height: 1fr; }
    """

    def __init__(self, client: McpClient, tools: list[dict], **kwargs):
        super().__init__(**kwargs)
        self.client = client
        self.tools = sorted(tools, key=lambda t: t.get("name", ""))
        self.tool: dict | None = None
        self.fields: list[Field] = []
        self.values: dict[str, dict[str, str]] = {}
        self.mode = "list"  # list | form | running | result
        self.images: list[Path] = []
        self.call_worker: Worker | None = None

    def compose(self) -> ComposeResult:
        with ContentSwitcher(initial="tools-list-pane", id="tools-switcher"):
            with Vertical(id="tools-list-pane"):
                width = min(28, max((len(t["name"]) for t in self.tools), default=10) + 2)
                yield ToolList(self.tools, width, id="tools-list")
                yield Static(Text.assemble(("yellow", "yellow"), ": asks for approval   Enter: open the form"),
                             id="tools-list-note")
            with Vertical(id="tools-form"):
                yield Static(classes="tool-header", id="form-header")
                yield VerticalScroll(id="form-fields", can_focus=False)
                yield Static(id="form-hint")
            with Vertical(id="tools-result"):
                yield Static(classes="tool-header", id="result-header")
                yield Static(id="result-status")
                with VimScroll(id="result-scroll"):
                    yield Static(id="result-text")

    @property
    def list(self) -> ToolList:
        return self.query_one(ToolList)

    def focus_default(self) -> None:
        if self.mode == "form":
            self._focus_field(0)
        elif self.mode == "result":
            self.query_one("#result-scroll").focus()
        else:
            self.list.focus()

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        allowed = {
            "back": ("form", "running", "result"),
            "field": ("form",),
            "submit": ("form",),
            "edit": ("result",),
            "to_list": ("result",),
            "rerun": ("result",),
            "open_image": ("result",),
        }
        if action in allowed:
            return self.mode in allowed[action]
        return True

    def _set_mode(self, mode: str) -> None:
        self.mode = mode
        pane = {"list": "tools-list-pane", "form": "tools-form", "running": "tools-result",
                "result": "tools-result"}[mode]
        self.query_one("#tools-switcher", ContentSwitcher).current = pane
        self.refresh_bindings()

    # ── Opening a tool ───────────────────────────────────────

    @on(OptionList.OptionSelected, "#tools-list")
    def _selected(self, event: OptionList.OptionSelected) -> None:
        self.open_tool(event.option.id)

    def open_tool(self, name: str, values: dict[str, str] | None = None, run: bool = False) -> bool:
        """Show a tool's form (with `values` filled in), or call it at once with `run`."""
        tool = next((t for t in self.tools if t["name"] == name), None)
        if tool is None:
            return False
        self.tool = tool
        self.fields = fields_of(tool.get("inputSchema"))
        if values:
            self.values.setdefault(name, {}).update(values)
        index = next(i for i, t in enumerate(self.tools) if t["name"] == name)
        self.list.highlighted = index
        self._header("#form-header")
        self._build_form()
        if run:
            self.call_after_refresh(self.call)  # once the form's rows exist, to show any errors in them
        else:
            self._set_mode("form")
            self.call_after_refresh(self._focus_field, 0)
        return True

    def _header(self, selector: str) -> None:
        tool = self.tool or {}
        text = Text.assemble((tool.get("name", ""), "bold yellow" if is_mutating(tool) else "bold cyan"))
        if is_mutating(tool):
            text.append(" · asks for approval", "yellow")
        text.append("\n" + (tool.get("description") or ""), "dim")
        self.query_one(selector, Static).update(text)

    def _build_form(self) -> None:
        box = self.query_one("#form-fields", VerticalScroll)
        box.remove_children()
        mine = self.values.get(self.tool["name"], {})
        # Without fields the box itself takes the keyboard, so Enter still calls.
        box.can_focus = not self.fields
        if not self.fields:
            box.mount(Static(Text("No arguments. Enter calls the tool, Esc goes back.", "dim")))
            self.query_one("#form-hint", Static).update("")
            return
        box.mount_all([FieldRow(f, mine.get(f.name, ""), i) for i, f in enumerate(self.fields)])

    def _inputs(self) -> list[Input]:
        return list(self.query("#form-fields Input"))

    def _focus_field(self, index: int) -> None:
        inputs = self._inputs()
        if inputs:
            inputs[max(0, min(index, len(inputs) - 1))].focus()
        else:
            self.query_one("#form-fields").focus()

    @on(Input.Changed, "#form-fields Input")
    def _changed(self, event: Input.Changed) -> None:
        row = event.input.parent
        if isinstance(row, FieldRow) and self.tool:
            self.values.setdefault(self.tool["name"], {})[row.field.name] = event.value

    def on_descendant_focus(self, event) -> None:
        row = event.widget.parent if isinstance(event.widget, Input) else None
        if isinstance(row, FieldRow):
            f = row.field
            hint = Text.assemble((f"{f.name}: ", "bold"), f.hint)
            if f.description:
                hint.append("\n" + f.description)
            if f.help:
                hint.append("\n" + f.help)
            hint.append("\nTab or ↑↓ move between fields · Enter calls · Esc goes back")
            self.query_one("#form-hint", Static).update(hint)

    @on(Input.Submitted, "#form-fields Input")
    def _submitted(self) -> None:
        self.call()

    def action_field(self, by: int) -> None:
        inputs = self._inputs()
        focused = self.app.focused
        at = inputs.index(focused) if focused in inputs else 0
        self._focus_field(at + by)

    # ── Calling ──────────────────────────────────────────────

    def call(self) -> None:
        if not self.tool:
            return
        args, errors = build_arguments(self.fields, self.values.get(self.tool["name"], {}))
        for row in self.query(FieldRow):
            for error in row.query(".field-error"):
                error.update(errors.get(row.field.name, ""))
        if errors:
            self._set_mode("form")
            first = next(i for i, f in enumerate(self.fields) if f.name in errors)
            self.call_after_refresh(self._focus_field, first)
            return
        self._header("#result-header")
        self.query_one("#result-text", Static).update("")
        status = Text(f"Calling {self.tool['name']}…", "yellow")
        if is_mutating(self.tool):
            status.append("\nApprove or reject it in ThetaIDE (the daemon asks here).", "")
        status.append("\nEsc stops waiting (ThetaIDE may still finish the call).", "dim")
        self.query_one("#result-status", Static).update(status)
        self._set_mode("running")
        self.query_one("#result-scroll").focus()
        self.call_worker = self._call(self.tool, args)

    @work(exclusive=True, group="tool-call")
    async def _call(self, tool: dict, args: dict) -> None:
        started = time.monotonic()
        error, outcome = "", None
        try:
            outcome = await self.client.call_tool(tool["name"], args)
        except McpError as failure:
            error = str(failure)
        self._show_result(outcome, error, time.monotonic() - started)

    def _show_result(self, outcome: ToolOutcome | None, error: str, seconds: float) -> None:
        self.images = save_images(outcome.content, self.tool["name"]) if outcome else []
        failed = bool(error) or bool(outcome and outcome.is_error)
        status = Text(f"{'✗ Failed' if failed else '✓ Done'} in {seconds:.1f} s", "red" if failed else "green")
        if self.images:
            status.append(f" · image saved to {', '.join(map(str, self.images))} (o opens it)", "")
        status.append("   r runs again · e edits · h tools", "dim")
        self.query_one("#result-status", Static).update(status)
        text = error or pretty_result(outcome.text if outcome else "")
        self.query_one("#result-text", Static).update(Text(text, "red" if failed else ""))
        self._set_mode("result")

    # ── Keys ─────────────────────────────────────────────────

    def action_back(self) -> None:
        if self.mode == "running":
            if self.call_worker:
                self.call_worker.cancel()
            self._set_mode("form")
            self.call_after_refresh(self._focus_field, 0)
        elif self.mode == "result":
            self.action_edit()
        else:
            self._set_mode("list")
            self.list.focus()

    def action_edit(self) -> None:
        self._set_mode("form")
        self.call_after_refresh(self._focus_field, 0)

    def action_to_list(self) -> None:
        self._set_mode("list")
        self.list.focus()

    def action_submit(self) -> None:
        self.call()

    def action_rerun(self) -> None:
        self.call()

    def action_open_image(self) -> None:
        if self.images:
            open_file(self.images[0])
