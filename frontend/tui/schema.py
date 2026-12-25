"""Forms for any tool, from its JSON Schema: one text field per argument, parsed back into typed values.

Every field is typed as text. Lists take comma-separated items (or a JSON list), objects take JSON, and a string
field can read a file with `@file:<path>` (for write_file's content, say).
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FILE_PREFIX = "@file:"
TYPES = ("integer", "number", "boolean", "array", "object")
MISSING = object()


@dataclass
class Field:
    name: str
    type: str  # string | integer | number | boolean | array | object
    description: str = ""
    required: bool = False
    item_type: str | None = None
    choices: list[str] | None = None
    default: Any = MISSING

    @property
    def hint(self) -> str:
        """What to show next to a field: its type and whether it is needed."""
        kind = f"list of {self.item_type or 'string'}" if self.type == "array" else self.type
        parts = [kind, "required" if self.required else "optional"]
        if self.choices:
            parts.append("one of " + ", ".join(self.choices))
        if self.default is not MISSING:
            parts.append(f"default {json.dumps(self.default)}")
        return " · ".join(parts)

    @property
    def help(self) -> str:
        if self.type == "array":
            return "Separate items with commas, or write a JSON list."
        if self.type == "object":
            return "Write a JSON object."
        if self.type == "string":
            return f"{FILE_PREFIX}<path> uses a file's contents."
        return ""


def type_of(schema: dict | None) -> str:
    raw = (schema or {}).get("type")
    if isinstance(raw, list):
        raw = next((t for t in raw if t != "null"), None)
    return raw if raw in TYPES else "string"


def fields_of(schema: dict | None) -> list[Field]:
    schema = schema or {}
    required = set(schema.get("required") or [])
    fields = []
    for name, prop in (schema.get("properties") or {}).items():
        prop = prop or {}
        kind = type_of(prop)
        choices = prop.get("enum") or ((prop.get("items") or {}).get("enum") if kind == "array" else None)
        fields.append(Field(name, kind, prop.get("description") or "", name in required,
                            type_of(prop.get("items")) if kind == "array" else None,
                            [str(c) for c in choices] if choices else None, prop.get("default", MISSING)))
    return fields


class FieldError(ValueError):
    pass


def _scalar(kind: str, raw: str, choices: list[str] | None) -> Any:
    text = raw.strip()
    if choices and text not in choices:
        raise FieldError("must be one of " + ", ".join(choices))
    if kind == "integer":
        if not re.fullmatch(r"-?\d+", text):
            raise FieldError("must be a whole number")
        return int(text)
    if kind == "number":
        try:
            value = float(text)
        except ValueError:
            raise FieldError("must be a number") from None
        if value != value or value in (float("inf"), float("-inf")):
            raise FieldError("must be a number")
        return value
    if kind == "boolean":
        if re.fullmatch(r"y|yes|true|1|on", text, re.I):
            return True
        if re.fullmatch(r"n|no|false|0|off", text, re.I):
            return False
        raise FieldError("must be yes or no")
    if kind == "object":
        try:
            value = json.loads(text)
        except ValueError:
            value = None
        if not isinstance(value, dict):
            raise FieldError("must be a JSON object")
        return value
    return raw


def parse_field(field: Field, raw: str, read_file: Callable[[str], str] | None = None) -> Any:
    """A field's text as its value; MISSING means "leave the argument out". Raises FieldError."""
    if raw.strip() == "":
        if field.required:
            raise FieldError("is required")
        return MISSING
    if field.type == "string" and raw.startswith(FILE_PREFIX):
        path = raw[len(FILE_PREFIX):].strip()
        try:
            return (read_file or (lambda p: Path(p).expanduser().read_text(encoding="utf-8")))(path)
        except OSError as error:
            raise FieldError(f"could not read {path}: {error.strerror or error}") from None
    if field.type != "array":
        return _scalar(field.type, raw, field.choices)
    text = raw.strip()
    if text.startswith("["):
        try:
            items = json.loads(text)
        except ValueError:
            raise FieldError("is not a valid JSON list") from None
        if not isinstance(items, list):
            raise FieldError("must be a list")
    else:
        items = [item.strip() for item in text.split(",") if item.strip()]
    values = []
    for item in items:
        if not isinstance(item, str):
            values.append(item)
            continue
        try:
            values.append(_scalar(field.item_type or "string", item, field.choices))
        except FieldError as error:
            raise FieldError(f"item {json.dumps(item)} {error}") from None
    return values


def build_arguments(fields: list[Field], raws: dict[str, str],
                    read_file: Callable[[str], str] | None = None) -> tuple[dict[str, Any], dict[str, str]]:
    """The arguments for a tool call, and the errors (by field) that keep it from being made."""
    args: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for field in fields:
        try:
            value = parse_field(field, raws.get(field.name, ""), read_file)
        except FieldError as error:
            errors[field.name] = str(error)
            continue
        if value is not MISSING:
            args[field.name] = value
    return args, errors


def is_mutating(tool: dict) -> bool:
    """Tools that change the workspace or start compute: they ask for approval."""
    hints = tool.get("annotations") or {}
    return hints.get("readOnlyHint") is False or bool(hints.get("destructiveHint"))
