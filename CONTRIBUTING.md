# Contributing to ThetaIDE

Thanks for helping out. This guide covers setting up a development environment, the checks your change has to
pass, and where to start for the most common kinds of contribution.

## Set up

Follow [INSTALL.md](docs/guides/INSTALL.md), cloning your fork instead of the main repository, then install the git hooks:

```bash
git clone https://github.com/<your-username>/Theta-IDE.git
cd Theta-IDE
python3.11 -m venv venv                   # CI uses Python 3.11
source venv/bin/activate
pip install -e ".[dev,gui,tui]"
pre-commit install
```

Hub components are optional for core development. Install a component only when working on an integration that
requires it.

## Workflow

1. **Branch from `main`** with a descriptive name, such as `feat/results-export` or `fix/queue-shortcut`.
2. **Add or update tests** in `tests/` for what you change.
3. **Run the checks below** before you push.
4. **Open a pull request against `main`.** CI runs lint, type and test checks on every pull request,
   and they must pass before merge.

## Checks

CI runs lint and type checks, and the whole test suite, one file per process. Locally, run:

```bash
# Lint
ruff check src/ run_pipeline.py

# Type check
mypy src/app/pipeline/ src/app/core/agent_registry.py src/app/core/provider_catalog.py \
  src/app/core/provider_loader.py --ignore-missing-imports --follow-imports=silent

# Tests for what you changed
python scripts/run_tests.py
```

The pre-commit hooks run ruff (with `--fix`) and mypy on the files in each commit. The code keeps its compact
style (short statements share a line), so don't run `ruff format`: it would rewrite most files.

### Running tests

```bash
pytest tests/test_launcher.py                  # one file
pytest tests/test_launcher.py -k name          # matching tests in it
pytest tests/test_launcher.py -m "not slow"    # skip tests that train for real
```

Run one file per pytest process. GUI tests share Qt and registry state within a process, so a run over many files can
fail where each file passes alone. `scripts/run_tests.py` does this for you, several files at a time:

```bash
python scripts/run_tests.py                          # tests for the files changed since the last commit
python scripts/run_tests.py --since main             # ... since your branch left main
python scripts/run_tests.py src/app/workspace.py     # tests that import this module
python scripts/run_tests.py tests/test_launcher.py tests/test_plugin_system.py
python scripts/run_tests.py --failed                 # files that failed the last time they ran
python scripts/run_tests.py --all                    # the whole suite
```

It starts with the files that failed last time, then the slowest, and prints only failures, with the path of each
file's full log. It picks tests by the modules they import, so a change that reaches a test only through other
modules needs `--all`. Runs from every checkout share one limit on how many files run at once, which
follows the machine's cores and available memory; `THETA_TEST_JOBS=N` overrides it. `--root PATH` tests another
checkout. Arguments after `--` go to pytest, for example `-- -m "not slow"`.

Tests must be hermetic: read only `tests/fixtures` and temporary folders, never your workspace, installed components or
sibling checkouts. When a change alters a convention, update the fixture with it.

GUI tests need a display. On a headless machine, set `QT_QPA_PLATFORM=offscreen`. Optional integration tests
may require Hub components or datasets; use the test's reported skip/failure reason. Core development uses
isolated fixtures rather than a fixed set of private researcher files.

## Where things live

```
run_pipeline.py          # Command-line entry point
frontend/                # The desktop IDE (PyQt6)
  plugins/               # Generic Qt plugin infrastructure
  hub/                   # Theta Hub GUI client
src/app/                 # Framework
  components/            # Headless installer, development operations, config I/O and CLI
  workspace.py           # Shared workspace paths
  pipeline/              # Config composition, validation and orchestration
  core/                  # Interfaces, registries (agents, plotters, ...), factories, callbacks
  services/              # Run catalog, metrics and job store used by the IDE
  data/                  # Offline replay data modules
src/plugins/             # Bundled and managed research providers and app plugins
scripts/                 # Tools for maintaining Theta: the test runner, packaging checks and benchmarks
tests/                   # pytest suite
```

Managed packages under `src/plugins/{components,app}/installed/` are gitignored. Your research lives in a separate
workspace folder (`theta workspace init PATH`), never in the checkout. Put
the tests and docs of your own components in their `tests/` and `docs/` folders. Component authors develop native packages separately and install built archives for verification.

## Common contributions

### A new algorithm, model or environment

Components are packaged and installed through the Theta Hub. The
[Component Plugin Authoring Guide](docs/development/COMPONENT_PLUGIN_GUIDE.md) covers the protocols each kind implements
(section 2.2 for algorithms) and how to export one as a Hub package. In the IDE, **File → Scaffold New Component
Plugin…** (Ctrl+Shift+P) generates a starting point.

### A new plotter

Plotters are declared as capabilities in native package manifests. Bundled examples live under
`src/plugins/components/bundled/standard_figures/`:

1. Subclass `BasePlotter` from `src.app.api.plotting`. The constructor takes the host's workspace and passes it on:
   `def __init__(self, *, paths): super().__init__("my_plot", paths=paths)`.
2. Implement `run(self, exp_id, cli_overrides=None)`. Call `self.get_effective_config(exp_id, cli_overrides)`
   to get the merged settings, the experiment's group and the output folder.
3. Declare the default settings as the package profile `plot/<library>/my_plot.yaml`. Research plotters and their defaults
   are supplied by components; do not assume a particular losses/convergence package is installed.
4. Experiments request the plotter by name under their `plots:` section, which can also override its settings.

### An IDE feature or plugin

The IDE lives in `frontend/`. Self-contained features (a new sidebar tab, for example) work best as plugins:
see `src/plugins/app/bundled/` for working examples, and the **Authoring Guide: All Component & Plugin Types**
article in the built-in documentation (**Help → Documentation**).

If your change affects what users see or do, update the built-in documentation in
`src/plugins/app/bundled/documentation/content.py` in the same pull request.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/), with a scope where it helps:

- `feat(results): export the comparison table as CSV`
- `fix(hotkeys): stop two menu actions sharing Ctrl+Shift+R`
- `docs: rewrite the install guide`
- `test(queue): cover pausing an empty queue`
- `chore: bump PyQt6`

## Code style

- Formatter and linter: [Ruff](https://github.com/astral-sh/ruff), configured in `pyproject.toml`, with
  120-character lines.
- Type checker: [mypy](https://mypy-lang.org/), configured in `pyproject.toml`.
- Keep code compatible with Python 3.11, the version exercised in CI.

Provider implementations belong in `src/plugins/{components,app}/bundled`; managed local payloads belong in the matching `installed` roots, and authored code stays in the workspace. Follow [the storage contract](docs/reference/PLUGIN_STORAGE.md) for package manifests, exports, headless discovery and lifecycle operations. See [provider integration checks](docs/development/PLUGIN_NATIVE_INTEGRATION.md) for targeted verification.
