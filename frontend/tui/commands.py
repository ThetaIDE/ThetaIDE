"""The commands the launcher (`:`) runs when typed with their arguments, and how they parse."""
from __future__ import annotations

import json
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Command:
    name: str
    help: str
    args: str = ""
    aliases: tuple[str, ...] = ()


COMMANDS = (
    Command("launch", "launch an experiment; other key=value pairs are overrides",
            "<experiment> [label=…] [seeds=1,2] [key=value…]"),
    Command("call", "call a tool; without arguments, open its form", "<tool> [json]", ("tool",)),
    Command("open", "select a run in Runs", "<run>"),
    Command("plot", "plot the marked runs, or the selected one", "[metric]"),
    Command("show", "show a pane of the selected run", "metrics|plot|output|config"),
    Command("filter", "filter the runs; no text clears it", "[text]", ("f",)),
    Command("compare", "compare the marked runs"),
    Command("wait", "wait for the marked runs, or the selected one"),
    Command("stop", "stop a run (asks first)", "[run]"),
    Command("refresh", "reload the runs", aliases=("r",)),
    Command("tab", "switch tabs", "runs|monitor|tools|activity|configs"),
    Command("bell", "ring when a run finishes or fails", "on|off"),
    Command("shutdown", "stop the ThetaIDE daemon and quit (asks)"),
    Command("help", "keys and commands", aliases=("h",)),
    Command("quit", "quit the TUI (the daemon keeps running)", aliases=("q",)),
)
TAB_NAMES = ("runs", "monitor", "tools", "activity", "configs")


@dataclass
class Parsed:
    command: Command | None
    word: str  # what was typed as the command's name
    args: list[str] = field(default_factory=list)
    rest: str = ""  # everything after the name, as typed (a JSON argument keeps its spaces)


def find_command(word: str) -> Command | None:
    w = word.lower()
    for command in COMMANDS:
        if command.name == w or w in command.aliases:
            return command
    # An unambiguous prefix works too: ":lau" is ":launch".
    prefixed = [c for c in COMMANDS if c.name.startswith(w)]
    return prefixed[0] if w and len(prefixed) == 1 else None


def parse(line: str) -> Parsed:
    text = line.strip().removeprefix(":")
    word, _, rest = text.partition(" ")
    rest = rest.strip()
    return Parsed(find_command(word), word, rest.split() if rest else [], rest)


def launch_values(args: list[str]) -> dict[str, str]:
    """:launch's words as launch_experiment's form values (text, or a JSON list)."""
    values: dict[str, str] = {}
    overrides = []
    for arg in args:
        key, eq, value = arg.partition("=")
        if not eq or not key:
            if "path" not in values:
                values["path"] = arg
            else:
                overrides.append(arg)
        elif key == "label":
            values["label"] = value
        elif key in ("seeds", "seed"):
            values["seeds"] = json.dumps([int(s) if s.lstrip("-").isdigit() else s for s in value.split(",") if s])
        else:
            overrides.append(arg)
    if overrides:
        values["overrides"] = json.dumps(overrides)
    return values


def form_values(text: str) -> dict[str, str]:
    """A JSON object as form values: text stays text, everything else is JSON."""
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("Arguments must be a JSON object.")
    return {k: v if isinstance(v, str) else json.dumps(v) for k, v in parsed.items()}
