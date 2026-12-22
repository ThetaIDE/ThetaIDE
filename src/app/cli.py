"""Headless workspace queries and tools used by the desktop and its terminal."""
import argparse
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
  runs list                    List saved runs
  runs show GROUP/RUN          List a run's methods and result files
  runs metrics GROUP/RUN AGENT Read rows from a method's metrics
  component                    Install, export, inspect or configure components
  site                         Configure and use a cluster site
  preset                       Export your settings as a preset, or check a preset file
  workflow GROUP/NAME          Run a saved workflow
  link KIND PATH               Create a link for a Theta viewer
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

    from .pipeline.compose import compose_experiment, validate_composed
    from .pipeline.exceptions import ConfigurationError

    paths = select_workspace()
    try:
        composed = compose_experiment(args.experiment, args.overrides, workspace=paths)
        result = {"experiment": composed.experiment, "valid": True, "notices": validate_composed(composed)}
    except (ConfigurationError, HydraException, ValueError, OSError, RuntimeError) as exc:
        print(f"theta validate: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


def runs(argv):
    parser = argparse.ArgumentParser(prog="theta runs", description="Inspect workspace results as JSON.")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="List saved runs and their status")
    listing.add_argument("--group", help="Only runs under this experiment group")
    listing.add_argument("--completed", action="store_true", help="Only finalized results")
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
        targets, branches = (None, ()) if args.group is None else ((), (args.group,))
        if args.group is not None:
            check_result_path(args.group, nested=False)
        result = catalog.list_runs(args.completed, workspace=paths, targets=targets, branches=branches)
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
