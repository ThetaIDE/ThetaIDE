"""Headless workspace queries and tools used by the desktop and its terminal."""
import argparse
import itertools
import json
import os
import subprocess
import sys
from pathlib import Path

from .workspace import PROJECT_ROOT, WorkspacePaths
from .workspace_guidance import refresh_guidance


def select_workspace():
    paths = WorkspacePaths.for_process()
    refresh_guidance(paths)
    return paths


def print_help():
    print("""Usage: theta <command> [arguments]
       theta <group>/<experiment> [KEY=VALUE ...]

Workspace selection: THETA_WORKSPACE, or the nearest workspace above the current folder.

  workspace init PATH          Create a workspace
  validate EXPERIMENT          Validate a recipe and its overrides
  launch EXPERIMENT            Run a recipe with Hydra overrides
  runs list [FOLDER]           List saved runs, one per line
  runs scores FOLDER           Show each method's scores averaged over its seeds
  runs show GROUP/RUN          List a run's methods and result files
  runs metrics GROUP/RUN AGENT Read rows from a method's metrics
  component                    Install, export, inspect or configure components
  site                         Configure and use a cluster site
  preset                       Export your settings as a preset, or check a preset file
  workflow GROUP/NAME          Run a saved workflow
  link KIND PATH               Create a link for a Theta viewer
  screenshot PANEL             Save a picture of a panel without opening the app
  docs path                    Print the directory containing the guides and reference
  python, test, pip            Run Python, pytest or pip in Theta's environment

Run theta COMMAND --help for details. Launch overrides include site=<profile>,
experiment_id=..., dry_run=true, plot_only=true and no_plot=false.""")


def launch_args(argv):
    parser = argparse.ArgumentParser(prog="theta launch", description="Run an experiment through the Theta pipeline.",
                                     epilog="Common overrides: site=<profile>, experiment_id=..., dry_run=true, "
                                            "no_plot=false, plot_only=true, remake=true, "
                                            "++tuning.component=<tuner>, dash=true, dash_only=true, "
                                            "one_job_per_method=true and, on a Slurm site, ++consolidate=true.")
    parser.add_argument("experiment", help="Recipe selector relative to the experiments folder, without .yaml")
    parser.add_argument("overrides", nargs="*", metavar="KEY=VALUE",
                        help="Hydra overrides such as site=<profile>, experiment_id=demo or dry_run=true")
    args = parser.parse_args(argv)
    return [args.experiment, *args.overrides]


def validate(argv):
    parser = argparse.ArgumentParser(prog="theta validate", description="Compose and validate an experiment without training.")
    parser.add_argument("experiment", help="Recipe selector relative to the experiments folder, without .yaml")
    parser.add_argument("overrides", nargs="*", metavar="KEY=VALUE", help="Hydra config overrides")
    args = parser.parse_args(argv)
    from hydra.errors import HydraException

    from .core.provider_discovery import provider_discovery_snapshot
    from .pipeline.compose import compose_experiment, validate_composed
    from .pipeline.exceptions import ConfigurationError

    paths = select_workspace()
    try:
        with provider_discovery_snapshot():
            composed = compose_experiment(args.experiment, args.overrides, workspace=paths)
            result = {"experiment": composed.experiment, "valid": True, "notices": validate_composed(composed)}
    except (ConfigurationError, HydraException, ValueError, OSError, RuntimeError) as exc:
        print(f"theta validate: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


def _table(rows):
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    return "\n".join("  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip() for row in rows)


def _run_lines(runs):
    """One line per run, oldest first: when it started, whether it finished, its GROUP/RUN and its methods."""
    rows = []
    for run in runs:
        started = min(filter(None, [run.get("started"), *(agent["started"] for agent in run["agents"])]), default="")
        status = "incomplete" if run.get("incomplete_results") else "finished" if run["finished"] else "unfinished"
        methods = ", ".join(agent["name"] for agent in run["agents"])
        rows.append((started[:16], status, f"{run['group']}/{run['experiment_id']}  {methods}"))
    return _table(sorted(rows)) if rows else "No saved runs."


def _score_lines(scores):
    """A table of scores for each run, and the metrics a run did log when it lacks the one asked for."""
    def number(value):
        return "-" if value is None else f"{value:.4g}" if abs(value) < 1000 else f"{value:.0f}"

    lines, listed = [], set()
    for run, entries in itertools.groupby(scores, key=lambda entry: entry["run"]):
        entries = list(entries)
        rows = [("method", "metric", "seeds", "last", "sd", "best", "sd", "step")]
        rows += [(" ".join(filter(None, (entry["method"], entry.get("trial")))), entry["metric"], str(entry["seeds"]),
                  *(number(entry[key]) for key in ("last", "last_sd", "best", "best_sd")), str(entry["step"] or "-"))
                 for entry in entries if entry["seeds"]]
        lines += [run, *(["  " + line for line in _table(rows).splitlines()] if len(rows) > 1 else [])]
        for metric in dict.fromkeys(entry["metric"] for entry in entries if not entry["seeds"]):
            missing = [entry for entry in entries if entry["metric"] == metric and not entry["seeds"]]
            columns = ", ".join(sorted({name for entry in missing for name in entry["columns"]}))
            lines.append(f"  No {metric} from {', '.join(dict.fromkeys(entry['method'] for entry in missing))}, which logged "
                         + ("the same metrics as above" if columns in listed else f"these: {columns}"))
            listed.add(columns)
    return "\n".join(lines) or "No metrics saved there."


def runs(argv):
    parser = argparse.ArgumentParser(prog="theta runs", description="Inspect workspace results.")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="List saved runs and their status, one per line")
    listing.add_argument("folder", nargs="?", help="Only runs in this group or in a folder below it, such as GROUP/FOLDER")
    listing.add_argument("--completed", action="store_true", help="Only finalized results")
    listing.add_argument("--json", action="store_true", help="Print every detail of each run as JSON")
    scores = commands.add_parser("scores", help="Show each method's scores averaged over its seeds")
    scores.add_argument("folder", metavar="GROUP[/FOLDER][/RUN]", help="A run, or a folder whose runs to show")
    scores.add_argument("--metric", action="append", help="A metrics.csv column; repeat it for several (default: eval/reward)")
    scores.add_argument("--json", action="store_true", help="Print the scores unrounded as JSON")
    show = commands.add_parser("show", help="Show a run manifest with methods and artifacts")
    show.add_argument("run", metavar="GROUP/RUN")
    metrics = commands.add_parser("metrics", help="Read metrics for one method and result version")
    metrics.add_argument("run", metavar="GROUP/RUN")
    metrics.add_argument("agent", help="Method directory listed in the run manifest")
    metrics.add_argument("--version", help="Result version, such as seed_42 or trial_0/seed_42")
    metrics.add_argument("--since", type=int, default=0, help="Number of rows already read")
    args = parser.parse_args(argv)

    from .pipeline.result_paths import check_result_path
    from .services import catalog

    paths = select_workspace()
    if args.command == "list":
        targets, branches = (None, ()) if args.folder is None else ((), (args.folder,))
        result = catalog.list_runs(args.completed, workspace=paths, targets=targets, branches=branches)
        if not args.json:
            print(_run_lines(result))
            return 0
    elif args.command == "scores":
        result = catalog.method_scores(args.folder, args.metric or ["eval/reward"], workspace=paths)
        if not args.json:
            print(_score_lines(result))
            return 0
    else:
        group, _, run = args.run.partition("/")
        check_result_path(group, nested=False)
        check_result_path(run)
        if args.command == "show":
            result = catalog.run_manifest(group, run, workspace=paths)
        else:
            result = catalog.run_metrics(group, run, args.agent, args.version, args.since, workspace=paths)
    print(json.dumps(result, indent=2, default=str))
    return 0


def docs(argv):
    parser = argparse.ArgumentParser(prog="theta docs", description="Find the documentation that ships with Theta.")
    commands = parser.add_subparsers(required=True)
    commands.add_parser("path", help="Print the root of the guides and reference documents")
    parser.parse_args(argv)
    root = PROJECT_ROOT / "docs"
    if not (root / "reference").is_dir() or not (root / "guides").is_dir():
        raise FileNotFoundError(f"Theta documentation is missing from {root}")
    print(root)
    return 0


def python_tool(tool, argv):
    module = {"test": "pytest", "pip": "pip"}.get(tool)
    command = [sys.executable] + (["-m", module] if module else []) + argv
    env = {**os.environ, **select_workspace().process_environment()}
    if os.name != "nt":
        os.execve(sys.executable, command, env)
    return subprocess.call(command, env=env)


def installed_command():
    """The console entry point installed alongside this interpreter."""
    return Path(sys.executable).parent / ("theta.exe" if os.name == "nt" else "theta")


def install_command(directory):
    source = installed_command()
    if not source.is_file():
        raise FileNotFoundError("Install the Theta package into this Python environment to add its command.")
    target = Path(directory) / "theta"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target == source or (target.is_symlink() and target.resolve() == source.resolve()):
        return target
    target.symlink_to(source)
    return target
