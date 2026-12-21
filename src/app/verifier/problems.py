"""What the verifier reports, and how a JSON Schema error becomes a readable problem."""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft202012Validator, validators

from src.app.pipeline.exceptions import ConfigurationError


@dataclass(frozen=True)
class Problem:
    """One thing that makes a config invalid, at the setting to change."""

    message: str
    path: tuple[str, ...] = ()
    source: str = ""
    """The config file that sets it, when it is not the experiment's own file."""
    missing_component: tuple[str, str] | None = None
    """The capability kind and selector, when a referenced component is unavailable."""

    def __str__(self):
        where = ".".join(self.path)
        text = f"{where}: {self.message}" if where else self.message
        return f"{text} (set in {self.source})" if self.source else text

    def as_dict(self, stage: str) -> dict[str, Any]:
        result: dict[str, Any] = {"stage": stage, "message": str(self), "path": list(self.path),
                                  "problem": self.message, "source": self.source}
        if self.missing_component:
            kind, selector = self.missing_component
            result.update(code="missing_component", component={"kind": kind, "selector": selector})
        return result


def composition_problem(error: Exception) -> Problem:
    from hydra.errors import MissingConfigException

    from src.app.config_resolution import GROUP_KINDS

    if isinstance(error, MissingConfigException):
        group, _, selector = (error.missing_cfg_file or "").partition("/")
        if group in GROUP_KINDS and selector:
            return Problem(str(error), missing_component=(GROUP_KINDS[group], selector))
    return Problem(str(error))


@dataclass
class Report:
    problems: list[Problem] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.problems

    def add(self, problems):
        self.problems.extend(p for p in problems if p not in self.problems)

    def require(self) -> list[str]:
        """Raise unless the config is valid; return its notices."""
        if self.problems:
            raise ConfigurationError("\n".join(map(str, self.problems)))
        return self.notices


def _whole_number(checker, instance):
    """A whole number is an int as YAML reads one: ``3.0`` is a float and ``true`` a boolean."""
    return isinstance(instance, int) and not isinstance(instance, bool)


# The language's types: JSON Schema would also accept 3.0 as an integer.
Validator = validators.extend(Draft202012Validator, type_checker=Draft202012Validator.TYPE_CHECKER.redefine(
    "integer", _whole_number))


def schema_errors(value: Any, schema: dict):
    """(path, rule, message) for every way `value` breaks `schema`, one per unknown setting."""
    for error in Validator(schema).iter_errors(value):
        path = tuple(map(str, error.absolute_path))
        if error.validator == "additionalProperties" and error.schema.get("additionalProperties") is False:
            known = error.schema.get("properties", {})
            for key in error.instance:
                if key not in known:
                    yield (*path, str(key)), "unknown", unknown(key, known)
        elif error.validator == "anyOf" and error.context:
            # Report why the closest alternative failed, not that all of them did.
            nested = max(error.context, key=lambda e: len(e.absolute_path))
            if nested.validator == "additionalProperties":
                known = nested.schema.get("properties", {})
                for key in set(nested.instance) - set(known):
                    yield (*path, *map(str, nested.relative_path), str(key)), "unknown", unknown(key, known)
            else:
                yield (*path, *map(str, nested.relative_path)), nested.validator, describe(nested)
        else:
            yield path, error.validator, describe(error)


def describe(error) -> str:
    if error.validator == "type":
        kinds = error.validator_value if isinstance(error.validator_value, list) else [error.validator_value]
        names = {"object": "a mapping", "array": "a list", "integer": "a whole number", "number": "a number",
                 "string": "text", "boolean": "true or false"}
        return f"must be {' or '.join(names[k] for k in kinds if k != 'null')}; got {error.instance!r}."
    return error.message + "."


def unknown(key, known) -> str:
    close = difflib.get_close_matches(str(key), [str(k) for k in known], n=1, cutoff=0.75)
    return "unknown setting." + (f" Did you mean {close[0]}?" if close else "")
