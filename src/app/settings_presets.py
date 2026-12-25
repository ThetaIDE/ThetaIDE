"""Settings presets: the shareable part of settings.toml as one text file.

A preset is a TOML file whose ``[preset]`` table names it and whose other tables are
settings.toml sections, spelled exactly as settings.toml spells them. Only the
settings in ``PRESET_GROUPS`` travel: machine and workspace state, such as the
backend URL, the terminal's shell and startup command or remembered file paths,
stays on each machine. Applying a preset replaces the keys it carries and keeps
every other setting. Theta Hub lists presets in their own feed, apart from
components and plugins.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomllib

from .user_settings import toml_key, toml_text, toml_value, user_settings_path, user_themes_path

PRESET_FORMAT = 1
PRESET_MAX_BYTES = 256 * 1024
PRESET_REGISTRY_URL = "https://raw.githubusercontent.com/ThetaIDE/ThetaHub/main/dist/presets.json"
_HEADER_KEYS = {"format", "name", "description", "author", "themes"}


@dataclass(frozen=True)
class PresetGroup:
    """Settings that travel together. ``sections`` maps a section to its keys, or None for all of them."""
    id: str
    title: str
    description: str
    sections: dict[str, frozenset[str] | None]
    exported_by_default: bool = True


PRESET_GROUPS = (
    PresetGroup("appearance", "Appearance",
                "Theme and its colors, typography, zoom and display options", {"appearance": None}),
    PresetGroup("layout", "Sidebar layout",
                "Panel order, shown panels, panel icons, bins and the panel Theta opens on", {"sidebar": None}),
    PresetGroup("plugins", "Plugins",
                "Which app plugins are on. Plugins you don't have install from Theta Hub.",
                {"plugins": frozenset({"enabled"})}),
    PresetGroup("hotkeys", "Hotkeys", "The action key, pane shortcuts and menu shortcuts",
                {"hotkeys": None, "shortcuts": None}),
    PresetGroup("editor", "Editor", "Default editor, line wrapping and delete confirmations",
                {"editor": None, "components": None}),
    PresetGroup("terminal", "Terminal",
                "The shell list and the Python environment. Never the shell, start folder or startup command.",
                {"terminal": frozenset({"activate_venv", "show_frame"})}),
    PresetGroup("panels", "Panel preferences",
                "Results tabs, hidden plots, file tree buttons and run notifications",
                {"results": None, "filetree": None, "notifications": None}),
    PresetGroup("training", "Training resources",
                "CPU and memory targets and parallel workers. They suit one machine, so exports leave them out "
                "unless you choose them.", {"training": None}, exported_by_default=False),
)
GROUPS = {group.id: group for group in PRESET_GROUPS}
SECTION_GROUPS = {section: group for group in PRESET_GROUPS for section in group.sections}
DEFAULT_EXPORT_GROUPS = tuple(group.id for group in PRESET_GROUPS if group.exported_by_default)


class PresetError(ValueError):
    """A preset that cannot be applied, with every problem found."""

    def __init__(self, problems: list[str]):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


@dataclass(frozen=True)
class SettingsPreset:
    name: str
    description: str = ""
    author: str = ""
    settings: dict[str, dict[str, Any]] = field(default_factory=dict)
    themes: tuple[dict, ...] = ()

    @property
    def groups(self) -> tuple[PresetGroup, ...]:
        """The groups this preset carries, in display order."""
        return tuple(group for group in PRESET_GROUPS if any(section in self.settings for section in group.sections))

    @property
    def plugins(self) -> list[str] | None:
        """App plugins the preset turns on; every other installed plugin is turned off. None leaves plugins alone."""
        enabled = self.settings.get("plugins", {}).get("enabled")
        return list(enabled) if enabled is not None else None

    def updates(self, groups=None) -> dict[tuple[str, str], Any]:
        """``(section, key) -> value`` for the chosen groups, all by default.

        Plugins are not among them: Theta turns plugins on and off itself, installing missing ones first.
        """
        chosen = {group.id for group in self.groups} if groups is None else set(groups)
        return {(section, key): copy.deepcopy(value)
                for section, values in self.settings.items()
                if section != "plugins" and SECTION_GROUPS[section].id in chosen
                for key, value in values.items()}

    def changes(self, current: dict, groups=None) -> dict[str, list[str]]:
        """``group id -> ["section.key", ...]`` for the settings that differ from ``current``."""
        changed: dict[str, list[str]] = {}
        for (section, key), value in self.updates(groups).items():
            values = current.get(section)
            if not isinstance(values, dict) or values.get(key) != value:
                changed.setdefault(SECTION_GROUPS[section].id, []).append(f"{section}.{key}")
        return changed


def export_preset(settings: dict, *, name: str, description: str = "", author: str = "",
                  groups=DEFAULT_EXPORT_GROUPS, custom_themes: dict[str, dict] | None = None) -> SettingsPreset:
    """A preset of ``settings`` (parsed settings.toml) for the chosen groups.

    When the chosen theme is one of ``custom_themes`` (name -> theme), its colors travel with the preset.
    """
    unknown = [group for group in groups if group not in GROUPS]
    if unknown:
        raise PresetError([f"Unknown preset group {group!r}; choose from {', '.join(GROUPS)}" for group in unknown])
    carried: dict[str, dict] = {}
    for group in PRESET_GROUPS:
        if group.id not in groups:
            continue
        for section, keys in group.sections.items():
            values = settings.get(section)
            if isinstance(values, dict):
                kept = {key: copy.deepcopy(value) for key, value in values.items() if keys is None or key in keys}
                if kept:
                    carried[section] = kept
    theme = carried.get("appearance", {}).get("theme")
    themes = (copy.deepcopy(custom_themes[theme]),) if custom_themes and theme in custom_themes else ()
    preset = SettingsPreset(name=name.strip(), description=description.strip(), author=author.strip(),
                            settings=carried, themes=themes)
    return parse_preset(preset_text(preset))  # what is exported must also apply


def preset_text(preset: SettingsPreset) -> str:
    lines = ["# Theta settings preset. Apply it in Theta from Settings > Presets, or share it on Theta Hub.",
             "# The tables after [preset] are settings.toml sections; applying the preset replaces those keys",
             "# and keeps all your other settings.", "", "[preset]", f"format = {PRESET_FORMAT}",
             f"name = {toml_value(preset.name)}"]
    lines += [f"{key} = {toml_value(value)}" for key, value in
              (("description", preset.description), ("author", preset.author)) if value]
    for theme in preset.themes:
        lines += ["", "[[preset.themes]]", f"name = {toml_value(theme['name'])}", "", "[preset.themes.colors]"]
        lines += [f"{toml_key(role)} = {toml_value(color)}" for role, color in theme["colors"].items()]
    return "\n".join(lines) + "\n\n" + (toml_text(preset.settings) if preset.settings else "")


def _text_problem(header, key, *, minimum, maximum, required=False):
    value = header.get(key, "")
    if not isinstance(value, str):
        return f"[preset] {key} must be text"
    value = value.strip()
    if ((required or value) and not minimum <= len(value) <= maximum) or any(ord(c) < 32 for c in value):
        return f"[preset] {key} must be {minimum}-{maximum} printable characters"
    return None


def parse_preset(text: str) -> SettingsPreset:
    """Validate a preset file's text. Raises :class:`PresetError` listing every problem."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise PresetError([f"Not valid TOML: {exc}"]) from None
    header = data.pop("preset", None)
    if not isinstance(header, dict):
        raise PresetError(["A preset begins with a [preset] table that names it"])
    problems = [f"[preset] has no key {key!r}" for key in sorted(set(header) - _HEADER_KEYS)]
    if header.get("format") != PRESET_FORMAT:
        problems.append(f"[preset] format must be {PRESET_FORMAT}; this Theta reads format {PRESET_FORMAT} presets")
    problems += [problem for problem in (
        _text_problem(header, "name", minimum=2, maximum=60, required=True),
        _text_problem(header, "description", minimum=0, maximum=250),
        _text_problem(header, "author", minimum=0, maximum=60)) if problem]

    themes = header.get("themes", [])
    if not isinstance(themes, list) or not all(
            isinstance(theme, dict) and set(theme) == {"name", "colors"} and isinstance(theme["name"], str)
            and isinstance(theme["colors"], dict) and all(isinstance(c, str) for c in theme["colors"].values())
            for theme in themes):
        problems.append("Each [[preset.themes]] needs only a name and a [preset.themes.colors] table of colors")
        themes = []

    for section, values in data.items():
        group = SECTION_GROUPS.get(section)
        if group is None:
            problems.append(f"[{section}] is not a setting a preset can carry")
        elif not isinstance(values, dict):
            problems.append(f"{section} must be a [{section}] table")
        elif group.sections[section] is not None:
            problems += [f"{section}.{key} stays on each machine; a preset cannot carry it"
                         for key in sorted(set(values) - group.sections[section])]
    enabled = data.get("plugins", {}).get("enabled", []) if isinstance(data.get("plugins"), dict) else []
    if not isinstance(enabled, list) or not all(isinstance(pid, str) and pid for pid in enabled):
        problems.append("plugins.enabled must be a list of plugin IDs")
    if not data:
        problems.append("The preset carries no settings")
    if problems:
        raise PresetError(problems)
    return SettingsPreset(name=header["name"].strip(), description=header.get("description", "").strip(),
                          author=header.get("author", "").strip(), settings=data, themes=tuple(themes))


def read_preset(path) -> SettingsPreset:
    path = Path(path)
    if path.stat().st_size > PRESET_MAX_BYTES:
        raise PresetError([f"{path.name} is larger than a preset can be ({PRESET_MAX_BYTES // 1024} KiB)"])
    return parse_preset(path.read_text(encoding="utf-8"))


def custom_themes(path=None) -> dict[str, dict]:
    """The user's custom themes by name, as the theme builder saves them; none when the file is unreadable."""
    try:
        data = json.loads(Path(path or user_themes_path()).read_text(encoding="utf-8"))
        return {theme["name"]: theme for theme in data["themes"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


# ---------------------------------------------------------------------------
# Theta Hub
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HubPreset:
    """A preset listed on Theta Hub: its current release is a preset file pinned by SHA-256."""
    id: str
    name: str
    version: str
    description: str
    author: str
    url: str
    sha256: str
    tags: tuple[str, ...] = ()


def parse_preset_index(data) -> list[HubPreset]:
    """Listings from the Hub's presets feed; an entry without a usable current release is skipped."""
    presets = []
    for entry in data.get("presets", []) if isinstance(data, dict) else []:
        try:
            release = entry["releases"][entry["version"]]
            author = entry.get("author", "")
            presets.append(HubPreset(
                id=entry["id"], name=entry["name"], version=entry["version"], description=entry.get("description", ""),
                author=author.get("name", "") if isinstance(author, dict) else str(author),
                url=release["url"], sha256=release["sha256"], tags=tuple(entry.get("tags", ()))))
        except (KeyError, TypeError, AttributeError):
            continue
    return sorted(presets, key=lambda preset: preset.name.casefold())


def fetch_preset_index(cache_file: Path, url: str = PRESET_REGISTRY_URL) -> tuple[list[HubPreset], str]:
    """The Hub's presets, and a notice when they come from the cached copy or could not be loaded."""
    try:
        if url.startswith("file://"):
            body = Path(url[7:]).read_text(encoding="utf-8")
        else:
            request = urllib.request.Request(url, headers={"User-Agent": "ThetaIDE-HubClient/1.0",
                                                           "Cache-Control": "no-cache"})
            with urllib.request.urlopen(request, timeout=8) as response:
                body = response.read().decode("utf-8")
        presets = parse_preset_index(json.loads(body))
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(body, encoding="utf-8")
        return presets, ""
    except Exception as exc:  # the network, the feed or the cache: fall back to the cached copy
        error = str(getattr(exc, "reason", None) or exc)
    try:
        return parse_preset_index(json.loads(cache_file.read_text(encoding="utf-8"))), \
            f"Offline ({error}): showing the cached presets"
    except (OSError, ValueError):
        return [], f"Could not load presets from Theta Hub ({error})"


def download_preset(listing: HubPreset) -> SettingsPreset:
    """Fetch a Hub preset's file and check it against the SHA-256 its listing pins."""
    if len(listing.sha256) != 64:
        raise PresetError([f"{listing.name} names no SHA-256 for its file"])
    if listing.url.startswith("file://"):
        content = Path(listing.url[7:]).read_bytes()
    elif listing.url.startswith("https://"):
        request = urllib.request.Request(listing.url, headers={"User-Agent": "ThetaIDE-HubClient/1.0"})
        with urllib.request.urlopen(request, timeout=20) as response:
            content = response.read(PRESET_MAX_BYTES + 1)
    else:
        raise PresetError([f"{listing.name}'s file must be served over https"])
    if len(content) > PRESET_MAX_BYTES:
        raise PresetError([f"{listing.name} is larger than a preset can be"])
    if hashlib.sha256(content).hexdigest() != listing.sha256.lower():
        raise PresetError([f"{listing.name}'s file does not match the SHA-256 Theta Hub lists for it"])
    return parse_preset(content.decode("utf-8"))


# ---------------------------------------------------------------------------
# theta preset
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="theta preset", description="Export or check a settings preset.")
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="Write your settings as a preset file")
    export.add_argument("path", type=Path, help="The preset file to write, such as my-setup.toml")
    export.add_argument("--name", required=True, help="The preset's name, 2-60 characters")
    export.add_argument("--description", default="")
    export.add_argument("--author", default="")
    export.add_argument("--group", action="append", choices=list(GROUPS), dest="groups",
                        help=f"A group to include; repeat it. Default: {', '.join(DEFAULT_EXPORT_GROUPS)}")
    check = commands.add_parser("check", help="Check a preset file and report what it carries as JSON")
    check.add_argument("path", type=Path)
    args = parser.parse_args(argv)

    if args.command == "export":
        try:
            with user_settings_path().open("rb") as handle:
                settings = tomllib.load(handle)
            preset = export_preset(settings, name=args.name, description=args.description, author=args.author,
                                   groups=tuple(args.groups or DEFAULT_EXPORT_GROUPS), custom_themes=custom_themes())
            args.path.write_text(preset_text(preset), encoding="utf-8")
        except (OSError, tomllib.TOMLDecodeError, PresetError) as exc:
            print(f"theta preset export: {exc}", file=sys.stderr)
            return 1
        print(f"Wrote {args.path} ({', '.join(group.title for group in preset.groups)})")
        return 0

    try:
        preset = read_preset(args.path)
    except PresetError as exc:
        print(json.dumps({"valid": False, "problems": exc.problems}, indent=2))
        return 1
    except (OSError, UnicodeDecodeError) as exc:
        print(json.dumps({"valid": False, "problems": [str(exc)]}, indent=2))
        return 1
    print(json.dumps({"valid": True, "name": preset.name, "groups": [group.id for group in preset.groups],
                      "plugins": preset.plugins, "themes": [theme["name"] for theme in preset.themes],
                      "problems": []}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
