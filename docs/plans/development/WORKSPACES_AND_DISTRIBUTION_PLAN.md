# Workspaces and a downloadable app

Status: steps 0–5 are implemented and verified on branch `workspaces`. Steps 6–7 are deferred. The counts in [Current state](#current-state) describe the starting point.

Theta should ship as a downloadable app. Its users keep their research in **workspaces**: ordinary folders, picked in Finder, that hold their components, configs, datasets, results and discussion. The app is a wrapper around those folders, and a user can have several. Coding agents (Claude Code, Codex, …) run **in the workspace**, not in the app's source, and use Theta through a command-line interface and guidance that Theta writes into the workspace.

## Goals

- A workspace is any folder the user picks or creates. Nothing in it depends on where the app is installed.
- The app's code is read-only to users and their agents. Once Theta ships as a signed bundle, it has to be.
- An agent started in a workspace can find out what Theta offers and drive it (validate, launch, inspect results, make links) without reading the app's source.
- Developers of Theta itself keep an editable checkout and use it against a separate workspace.

Not goals here: Windows/Linux installers (the design should not rule them out), a hosted service, and syncing workspaces between machines.

## Current state

Verified 2026-12-17 at `d713902`; recounted 2026-12-18 at `eb9a2ba`. The design still fits the code.

What already fits:

- `WorkspacePaths` (`src/app/workspace.py`) separates `application` (the code) from `root` (the workspace). Per-workspace state lives in `<root>/.thetaide/`, and `.thetaide/workspace.json` gives a workspace a stable `id`.
- `THETA_WORKSPACE` / `THETA_DATA_DIR` select the workspace for every process (`process_environment()`). The GUI sets them at startup (`frontend/app.py`), so the embedded terminal and its agents inherit them.
- `theta-ide --workspace PATH`, `theta link --workspace PATH`, and the `thetaide://` link scheme exist. The macOS bundle registration for links is in `frontend/__main__.py`.
- The wheel builds and installs. Phase 6 of the layer-boundary work trained SB3 from an external workspace with both the installed `theta` CLI and the desktop job manager ([evidence](../../reports/LAYER_BOUNDARY_PHASE6_DISTRIBUTION_20261116.json)).
- User components are found by scanning folders, not imported as `src.usr.*`. Only a few workspace tests use `src.usr.` imports.
- `theta component context` already generates per-component development context under `.thetaide/components/context/`.
- App-wide user settings already live outside the workspace (`~/.config/thetaide/settings.toml`); workspace settings have their own path (`workspace_settings_path`).

What ties a workspace to the repository layout:

- `WorkspacePaths.research` is `root / "src/usr"`, so a workspace must *contain* `src/usr`. `installed_components` and `installed_app` are `root / "src/plugins/…/installed"`, which puts framework layout inside the workspace. Seven more references to those installed paths sit in `workspace.py` and the built-in documentation.
- 139 hardcoded `src/usr` strings in 37 files under `src/app`, `src/plugins` and `frontend`. The ones that matter most: `sites/` (`bundle.py`, `transfer.py` `DATASET_ROOT`, `policy.py`, `catalog.py`, `detached.py`, `submission_batch.py`), `services/plugin_scaffolder.py`, the registries in `core/`, `components/` (`configuration.py`, `archive.py`, `__main__.py`), and the config tree and model code in `frontend/`. Some are only messages or docstrings.
- 395 references in 84 test files, through the fixtures `tests/fixtures/base_usr`, `workspace_usr` and `workspace_config`.
- `WorkspacePaths.for_process()` looks at the current directory only, and treats a source checkout as its own workspace (`src/usr` present).
- The built-in documentation (`src/plugins/app/bundled/documentation/content.py`) describes the `src/usr` layout and says to run commands from the repository root.
- `docs/` is not package data, so an installed app has no reference docs on disk for an agent to read.
- Component pip dependencies install into `sys.executable`'s environment (`src/app/components/dependencies.py`). Inside a signed app bundle that environment cannot change.
- There is no workspace picker. One process serves one workspace, set once through `os.environ`.

Recount before starting:

```sh
grep -rn 'src/usr' src/app src/plugins/app src/plugins/components/bundled frontend run_pipeline.py --include='*.py' | grep -v __pycache__ | wc -l
grep -rln 'src/usr' tests --include='*.py' | wc -l
```

## Design

### Workspace layout

A workspace folder holds what `src/usr` holds today, at its top level:

```
my-project/
  THETA.md            generated agent guidance (see below)
  AGENTS.md           created once if absent; points to THETA.md
  config/
  algorithms/  models/  environments/  data/  eval/  objectives/  monitors/  tuners/  plotters/  sites/  app_plugins/  packages/  experiments/
  datasets/  results/  discussion/  docs/
  .thetaide/
    workspace.json    id and layout version
    components/       retained packages and generated component context
    runs/  archive/  …  local state, as today
```

- One constant in `WorkspacePaths` defines the layout. Everything else asks `WorkspacePaths` for paths. Code outside `workspace.py` never spells out a workspace-relative path, and messages show paths relative to the workspace root.
- `workspace.json` gains `layout: 2`. A folder without it is not a workspace. There is no fallback for the `src/usr` layout.
- The source checkout is never a workspace. Its `src/usr/.gitkeep` scaffolding becomes a workspace template shipped with the app.
- App-installed packages are shared through the application store. Local development components can live in a single workspace's component folders or be shared by installing a package into the app store.
- A workspace can be a Git repository. The template's `.gitignore` excludes `results/`, `datasets/` and local state in `.thetaide/`. It includes the workspace identity, provider overrides and extension settings.

### Opening workspaces

- **File → New Workspace…** (folder picker, then the template), **Open Workspace…** (any folder with `.thetaide/workspace.json`), and **Open Recent**. Recent workspaces are kept in the app-wide settings.
- One workspace per process. Opening another workspace starts a new app process with `--workspace`. That keeps the single `os.environ` workspace that every service and child process relies on, at the cost of one Python process per open workspace.
- The app reopens the last workspace. With no available workspace, it shows an empty IDE window with the shortcut for opening or creating one.
- The embedded terminal's default start folder is the workspace root.
- The settings split stays as it is: theme, Hub account and recent workspaces are app-wide; everything about the research is per workspace.

### How agents use Theta

An agent runs with the workspace as its working directory. It reaches the app in four ways, built in this order.

1. **The `theta` CLI.** This is the main interface. The command:
   - finds its workspace from `THETA_WORKSPACE`, otherwise by walking up from the current directory to `.thetaide/workspace.json`;
   - covers what agents need, each with clear `--help`: validate and launch an experiment, list and inspect runs and metrics, components (`theta component …`), sites, links, workflows;
   - adds `theta python`, `theta test` and `theta pip` so code runs in Theta's managed environment (see [Python environment](#python-environment)), never in whatever `python` is on PATH;
   - gets onto PATH through **Theta → Install 'theta' Command** (a symlink in `/usr/local/bin` or `~/.local/bin`), like VS Code's `code`. The embedded terminal has it on PATH already.
2. **Generated guidance.** Theta writes `THETA.md` at the workspace root on creation and again whenever the app version changes. It is stamped with that version and holds the folder layout, the main `theta` commands, the rules agents must follow (launch through the queue or `theta`, never edit a config while its launch runs, …), and paths to the reference docs that ship inside the app (`theta docs path`). Theta never rewrites `AGENTS.md` or `CLAUDE.md`. It creates them once, if absent, with a line pointing to `THETA.md`, and they then belong to the user.
3. **A CLI ↔ GUI channel.** A local socket in `.thetaide/` lets `theta` ask a running GUI for the same workspace to open a file, refresh, or put a launch in the GUI queue. Without a GUI, commands run headless as today. `thetaide://` links already cover opening files.
4. **An MCP server (optional).** `theta mcp` would expose typed tools over the same services: validate, launch, run status, metrics, links. Build it only if the CLI proves awkward for agents, because each operation then has two interfaces to keep in step.

### Developing Theta itself

- A checkout runs as the app (`theta-ide`, `python -m frontend`) against a workspace somewhere else. Nothing changes for the code under development.
- In a development install, `THETA.md` also names the checkout as editable app source and points to its `AGENTS.md`. In a release install, it says the app is read-only.
- Workspace-specific notes, research tests and data stay in the workspace, as they do in `src/usr` now.

### Python environment

A signed app bundle cannot take `pip install`s, so the code and the environment that components need come apart:

- The app ships a Python interpreter and Theta's own packages.
- Component dependencies (torch, gymnasium, d3rlpy, …) go into a managed virtual environment layered on the app's packages, created with uv. `dependencies.py` installs into it, workers start from it, and `theta python` / `theta test` use it.
- Whether there is one such environment per workspace or one per user is an [open decision](#open-decisions).

### Cluster sites

Bundles, transfers and remote detection use `src/usr/...` paths on the remote side as well (`DATASET_ROOT`, the `policy.py` input check, `bundle.py` exclusions, `submission_batch.py`). They change together with the local layout and get a bumped remote layout version, so a remote root in the old layout is refused with a clear error. Remote roots keep the workspace's `id`, as they do now.

## Steps

Each step ends with the focused tests passing (run per file) and the GUI checked by hand where noted.

0. **Wait for the cleanup to settle.** Recount the references and update [Current state](#current-state).
1. **One source of paths, same layout.** Route every hardcoded `src/usr` and `src/plugins/*/installed` path through `WorkspacePaths`, with the layout still `src/usr`. Messages and docstrings say "the workspace's `config/`" and so on. Tests build workspaces through one fixture helper instead of literal paths. Behavior does not change. *Done when* the recount finds `src/usr` only in the layout constant.
2. **Switch the layout.** `research` becomes `root`, installed packages resolve from the shared application store, and `workspace.json` gets `layout: 2`. The checkout stops being a workspace. Add `theta workspace init PATH` and the template, update the site layout, and update the built-in documentation and `docs/`. Moving an existing `src/usr` into a new workspace uses a separate `theta workspace import` with a dry run. For a user's own folders, show the dry run and act only on a direct yes. Do this step when no cluster launches are running.
3. **Workspace UI.** Add the empty IDE window, New / Open / Open Recent, last-workspace restore, one process per workspace, and workspace-root terminals. Check by hand on macOS with two workspaces open at once.
4. **CLI for agents.** Add walk-up discovery, `theta python` / `test` / `pip`, `theta docs path`, the run/metrics query commands agents need, and Install 'theta' Command.
5. **Agent guidance.** Generate `THETA.md` (version-stamped, rewritten on upgrade) and the one-time `AGENTS.md` / `CLAUDE.md`. Ship `docs/guides` and `docs/reference` as package data. *Done when* an agent started in a fresh workspace, with no checkout on disk, can create an experiment, validate it, launch it and link its result plot using only `THETA.md` and `theta --help`.
6. **Package the app.** Bundle the interpreter and the managed environment, code-sign and notarize, and add an update channel. Tooling choice (Briefcase, PyInstaller, or a python-build-standalone interpreter with uv) is decided at this step.
7. **CLI ↔ GUI channel**, then MCP if step 5's check shows a need.

Steps 1–5 need no packaging and can be built and tested from the checkout. Step 1 is safe on its own and is worth doing even if the rest waits.

The workspace tests cover import preview and recovery, discovery from nested folders, desktop process isolation, and guidance upgrades. The macOS check opened two temporary workspaces. An isolated wheel installation created a workspace, validated and trained a CartPole recipe, read its metrics, and generated a plot link. The installed desktop also launched the recipe through its job runner.

## Tradeoffs

- **Agent in the workspace vs. in the checkout.** In the workspace, agents only see user code and the public interface, and their mistakes can't reach the framework. But they can't fix framework bugs, which suits users but not Theta's own developers; the development mode above covers that. Keeping agents in the checkout doesn't survive packaging, because the app's code is inside a read-only bundle.
- **CLI vs. MCP.** A CLI works with every agent and with people, and it already exists. MCP gives typed calls and structured results but only works in clients that support it, and it is a second interface to keep current.
- **Flat workspace vs. `src/usr` inside it.** A flat folder is what a user expects and is easy to put under git. Keeping `src/usr` avoids moving files, but the name only makes sense inside this repository.
- **Process per workspace vs. one process for many.** Separate processes keep the environment-variable model that every service and child relies on, with a little more memory per window. One process for many would mean removing every reliance on process-wide workspace state.
- **Environment per workspace vs. per user.** Per workspace is reproducible and isolates conflicting component versions, at the cost of disk (uv's cache hard-links shared wheels, which reduces it). Per user is smaller and faster to set up, but one workspace's install can break another.
- **Isolation is convention, not a sandbox.** An agent with a shell can still reach anything on the machine. What protects the app is the read-only bundle and the guidance file.

## Open decisions

These are for the user to decide before the step that needs them:

- **Python environment (step 6):** one per workspace (recommended) or one per user.
- **Whether MCP is built at all (step 7).**
