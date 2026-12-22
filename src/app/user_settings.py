"""Locations for user-wide Theta preferences and custom themes, and the TOML they are written in."""

import os
import re
from pathlib import Path
from typing import Any


def user_config_dir() -> Path:
    config_home = os.environ.get("XDG_CONFIG_HOME")
    return (Path(config_home) if config_home and Path(config_home).is_absolute()
            else Path.home() / ".config") / "thetaide"


def user_settings_path() -> Path:
    return user_config_dir() / "settings.toml"


def user_themes_path() -> Path:
    return user_config_dir() / ".appearance.json"


def toml_text(data: dict) -> str:
    """Serialise settings, tables of up to two levels with inline tables below, as TOML."""
    lines: list[str] = []
    for section, value in data.items():
        if not isinstance(value, dict):
            lines.append(f"{toml_key(section)} = {toml_value(value)}")
            continue
        scalars = {k: v for k, v in value.items() if not isinstance(v, dict)}
        subtables = {k: v for k, v in value.items() if isinstance(v, dict)}
        if scalars or not subtables:
            lines.append(f"\n[{toml_key(section)}]")
            lines.extend(f"{toml_key(k)} = {toml_value(v)}" for k, v in scalars.items())
        for sub, table in subtables.items():
            lines.append(f"\n[{toml_key(section)}.{toml_key(sub)}]")
            lines.extend(f"{toml_key(k)} = {toml_value(v)}" for k, v in table.items())
    return "\n".join(lines).lstrip("\n") + "\n"


def toml_value(v: Any) -> str:
    """Convert a Python value to its TOML literal representation."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, str):
        escaped = v.replace("\\", "\\\\").replace('"', '\\"')
        for char, code in (("\n", "\\n"), ("\r", "\\r"), ("\t", "\\t")):
            escaped = escaped.replace(char, code)
        return '"' + escaped + '"'
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(i) for i in v) + "]"
    if isinstance(v, dict):
        # Inline table, e.g. a sidebar bin: { name = "Training", members = ["monitor"], expanded = true }
        items = ", ".join(f"{toml_key(k)} = {toml_value(val)}" for k, val in v.items())
        return "{ " + items + " }" if items else "{}"
    return repr(v)  # fallback


def toml_key(key: Any) -> str:
    key = str(key)
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else toml_value(key)
