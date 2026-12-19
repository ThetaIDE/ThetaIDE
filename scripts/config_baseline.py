"""Record what every experiment in a workspace launches with, and compare it later.

    python scripts/config_baseline.py record BASELINE.json.gz [--workspace PATH]
    python scripts/config_baseline.py compare BASELINE.json.gz [--workspace PATH]

A record holds each experiment's composed config, the settings and overrides each method trains with,
and its validation result, all from the composer that launches use. Nothing is launched, and only
BASELINE is written. ``compare`` exits with 1 when any experiment differs.
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.app.services.config_service import compose_report  # noqa: E402
from src.app.workspace import WorkspacePaths  # noqa: E402

MISSING = "<absent>"


def experiments(paths: WorkspacePaths) -> list[str]:
    """Runnable experiment selectors; files starting with ``_`` are shared parents."""
    root = paths.config / "experiment"
    return sorted(path.relative_to(root).with_suffix("").as_posix() for path in root.rglob("*.yaml")
                  if not path.name.startswith("_") and "methods" not in path.relative_to(root).parts)


def snapshot(paths: WorkspacePaths) -> dict:
    result = {}
    for name in experiments(paths):
        with contextlib.redirect_stdout(io.StringIO()):  # validation also prints its notices
            report = compose_report(name, workspace=paths)
        record = {key: report.get(key) for key in ("valid", "config", "methods", "notices", "errors")}
        result[name] = json.loads(json.dumps(record, default=str))
    return result


def flatten(value, prefix=""):
    if isinstance(value, dict) and value:
        return {path: leaf for key, child in value.items()
                for path, leaf in flatten(child, f"{prefix}.{key}" if prefix else str(key)).items()}
    return {prefix: value}


def differences(before: dict, after: dict) -> dict[str, dict[str, tuple]]:
    changed = {}
    for name in sorted(before.keys() | after.keys()):
        if name not in before or name not in after:
            changed[name] = {"experiment": (name in before, name in after)}
            continue
        old, new = flatten(before[name]), flatten(after[name])
        fields = {key: (old.get(key, MISSING), new.get(key, MISSING)) for key in sorted(old.keys() | new.keys())
                  if old.get(key, MISSING) != new.get(key, MISSING)}
        if fields:
            changed[name] = fields
    return changed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("record", "compare"))
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--workspace", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    current = snapshot(WorkspacePaths(args.workspace))
    if args.action == "record":
        if args.baseline.exists():
            parser.error(f"{args.baseline} exists; choose another name")
        args.baseline.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(args.baseline, "wt", encoding="utf-8") as stream:
            json.dump(current, stream)
        print(f"Recorded {len(current)} experiments ({sum(r['valid'] for r in current.values())} valid)")
        return 0
    with gzip.open(args.baseline, "rt", encoding="utf-8") as stream:
        changed = differences(json.load(stream), current)
    for name, fields in changed.items():
        print(name)
        for key, (old, new) in list(fields.items())[:20]:
            print(f"  {key}: {old!r} -> {new!r}")
        if len(fields) > 20:
            print(f"  ... {len(fields) - 20} more")
    print(f"{len(changed)} of {len(current)} experiments differ")
    return int(bool(changed))


if __name__ == "__main__":
    raise SystemExit(main())
