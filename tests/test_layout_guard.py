"""Tracked source describes only the current workspace layout."""
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Both the path form (in/envs) and the module form (in.envs) of the retired roots.
RETIRED_PATHS = re.compile(r"(?<![\w.])in[/.](config|datasets|envs|inputs)\b")
# Tests may build rejected layouts, and documentation records history (its current
# guides are swept by hand). Results are run outputs, not source.
EXEMPT = ("tests/", "docs/", "src/usr/results/")


def tracked_text_files():
    try:
        listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("the layout guard needs a Git checkout")
    for name in filter(None, listed.decode().split("\0")):
        path = ROOT / name
        if name.startswith(EXEMPT) or not path.is_file() or path.is_symlink():
            continue
        try:
            yield name, path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # binary payloads carry no paths worth guarding


def test_tracked_source_never_mentions_retired_workspace_paths():
    offenders = [f"{name}:{number}: {line.strip()[:120]}"
                 for name, text in tracked_text_files()
                 for number, line in enumerate(text.splitlines(), start=1)
                 if RETIRED_PATHS.search(line)]
    assert not offenders, "use the workspace's config/ or datasets/:\n" + "\n".join(offenders)


# A results path spelled as a literal: "results/...", Path("results"), root / "results", or a
# SQLite URL under it. `WorkspacePaths.results` is the one definition.
RESULTS_LITERAL = re.compile(r"""["']results/|/\s*["']results["']|Path\(\s*["']results|sqlite:///results""")
RESULTS_OWNER = "src/app/workspace.py"


def test_results_paths_come_only_from_the_workspace():
    offenders = [f"{name}:{number}: {line.strip()[:120]}"
                 for name, text in tracked_text_files()
                 if name.endswith((".py", ".yaml", ".yml")) and name != RESULTS_OWNER
                 for number, line in enumerate(text.splitlines(), start=1)
                 if RESULTS_LITERAL.search(line)]
    assert not offenders, "derive results paths from WorkspacePaths.results:\n" + "\n".join(offenders)


# The repository root used as a workspace (ROOT / workspace_layout(...), WorkspacePaths(PROJECT_ROOT)):
# the checkout is never a workspace, and the developer's research is not the tests' to read.
CHECKOUT_WORKSPACE = re.compile(r"""(\b(ROOT|REPO|PROJECT_ROOT|project_root)|parents\[1\]|parent\.parent)\s*/\s*workspace_layout\(|WorkspacePaths\(\s*(PROJECT_ROOT|ROOT|REPO)\s*\)""")
# Lint over tracked repository files, not a workspace read.
REPOSITORY_LINT = ("tests/test_sdk_boundary.py", "tests/test_workspace_defaults.py", "tests/test_layout_guard.py")


def test_tests_never_read_the_checkout_workspace():
    """Tests run in workspaces built from tests/fixtures, never in the checkout."""
    tests = ROOT / "tests"
    offenders = [f"{path.relative_to(ROOT)}:{number}: {line.strip()[:120]}"
                 for path in sorted(tests.rglob("*.py")) if "fixtures" not in path.relative_to(tests).parts
                 and str(path.relative_to(ROOT)) not in REPOSITORY_LINT
                 for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
                 if CHECKOUT_WORKSPACE.search(line)]
    assert not offenders, "build the workspace from tests/fixtures instead:\n" + "\n".join(offenders)


# Code outside workspace.py asks WorkspacePaths (or workspace_layout) for workspace paths.
LAYOUT_OWNER = "src/app/workspace.py"
CORE = ("src/app/", "src/plugins/app/", "src/plugins/components/bundled/", "frontend/", "hydra_plugins/", "run_pipeline.py")
# The built-in documentation describes the layout to users in prose.
LAYOUT_PROSE = ("src/plugins/app/bundled/documentation/",)


def test_workspace_paths_are_spelled_out_only_by_the_layout():
    from src.app.workspace import WORKSPACE_LAYOUT
    literal = re.compile("|".join(re.escape(value) for value in WORKSPACE_LAYOUT.values() if "/" in value))
    offenders = [f"{name}:{number}: {line.strip()[:120]}"
                 for name, text in tracked_text_files()
                 if name.endswith(".py") and name.startswith(CORE) and name != LAYOUT_OWNER and not name.startswith(LAYOUT_PROSE)
                 for number, line in enumerate(text.splitlines(), start=1)
                 if literal.search(line)]
    assert not offenders, "ask WorkspacePaths for workspace paths:\n" + "\n".join(offenders)
