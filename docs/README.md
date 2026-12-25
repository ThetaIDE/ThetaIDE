# Documentation

Start with [installation](guides/INSTALL.md), [component development](guides/COMPONENT_DEVELOPMENT.md), or the [contributor guide](../CONTRIBUTING.md). The IDE also has built-in help under **Help → Documentation**.

## Guides

- [Install and launch ThetaIDE](guides/INSTALL.md) — setup, local state, and the developer reload button.
- [Run your first experiment](guides/FIRST_EXPERIMENT.md) — the CartPole walkthrough, also in the built-in help.
- [Command-line workflows](guides/COMMAND_LINE.md) — workspaces, validation, launches, plotting, and sweeps.
- [Develop components from the GUI or terminal](guides/COMPONENT_DEVELOPMENT.md)
- [Create editable objectives](guides/CUSTOM_OBJECTIVES.md)
- [Use mechanistic monitors](guides/MECHANISTIC_MONITORS.md)
- [Configure local training resources](guides/TRAINING_RESOURCES.md)
- [Run local PPO tuning examples](guides/LOCAL_RL_TUNING.md) — DEHB budgets, scripted PPO schedule replay, and synchronous PBT.
- [Run and sync cluster jobs](guides/CLUSTER_JOBS.md)
- [Create figures and write discussions](guides/DISCUSSION.md) — figures, discussion text, and LaTeX reports and presentations with a live PDF preview and Discussion figures included by name.
- [Open artifacts with Theta links](guides/THETA_LINKS.md) — link to plots, documents, and run artifacts from chat.
- [Use the built-in text editor](guides/TEXT_EDITOR.md)
- [Ask the AI Assistant about runs](guides/AI_ASSISTANT.md)
- [Watch runs and agents from the ThetaIDE TUI](guides/THETA_TUI.md) — `theta-tui`, the terminal dashboard in `frontend/tui/`.
- [Share and apply settings presets](guides/SETTINGS_PRESETS.md) — your setup as one text file: export it, apply one from a file or Theta Hub, undo it, and publish yours.

## Reference

- [Theta SDK](reference/SDK.md) — SDK 3.15: the supported `src.app.api` import surface for components and app plugins, the `PluginContext` host facade, SDK version checks and boundary enforcement.
- [References](reference/REFERENCES.md) — the papers a component is tied to: the manifest field, where Theta shows them, and reading them from a plugin.
- [Discussion figure contract](reference/FIGURE_CONTRACT.md) — Vega-Lite plot components, live parameters, regeneration and storage.
- [Layer ownership and configuration provenance](reference/LAYER_BOUNDARIES.md) — active architecture contract, source-aware resolution, the exception register and inventory command.
- [Method execution contract v1](reference/EXECUTION_CONTRACT.md) — provider features, experience datasets (`save_dataset`), environment evaluation for offline learners, resource hints and tuner objective/pruning compatibility.
- [Compatibility requirements](reference/COMPATIBILITY_REQUIREMENTS.md) — capability `requires`/`provides`/`preflight`, component references, workspace resources and telemetry sink result categories; how validation, forms and the run record use the findings.
- [Extension contributions and readiness v1](reference/EXTENSION_CONTRIBUTIONS.md) — metadata-only discovery, enablement, lifecycle cleanup and tuner controls/monitor availability.
- [Scheduler component contract](reference/SCHEDULER_CONTRACT.md) — explicit `site.scheduler` selection, runtime methods, receipt ownership and installing the optional Slurm component.
- [Cluster storage and sync](reference/CLUSTER_STORAGE.md) — storage roots, publication from the allocation, sync transport and budgets.
- [Portable tuner execution contract v1](reference/TUNER_EXECUTION_CONTRACT.md) — explicit provider selection, launch bindings, state snapshots, continuation, dependency pins, headless summaries and receipts.
- [What a launch fixes at start](reference/LAUNCHES.md) — the config snapshot every trial composes from, seeds drawn once per launch, and reproducing a run.
- [Workflows](reference/WORKFLOWS.md) — the workflow document, derived ports, contract preflight, bindings, the one-folder run layout, lineage (`workflow.json`) and plot nodes.
- [Saved result layout](reference/RESULT_STORAGE.md) — experiment folders, saved runs, and recorded tuning parameters.
- [Pipeline and component service API](reference/API.md)
- [Provider packages, storage, and ownership](reference/PLUGIN_STORAGE.md) — package format v3, profile resolution and declared cross-package exports.
- [Data loader ownership and selection](reference/DATA_LOADER_CONTRACT.md) — including `theta.transitions/v1` transition datasets and their run-implied address.
- [Headless plugins: the daemon host contract](reference/HEADLESS_PLUGINS.md) — how a plugin runs in `python -m frontend.daemon` without a window.
- [Experiment monitor contract](reference/MONITOR_CONTRACT.md) — declarations, hover descriptions, nested chart sections, and stream selection.
- [The config language and its verifier](reference/CONFIG_LANGUAGE.md) — every setting an experiment may use, where components declare theirs, and how problems are reported.
- [Configuration parameter form conventions](reference/CONFIG_PARAMETER_FORMS.md)
- [Experiment config tabs and panes](reference/CONFIG_TABS.md) — Obsidian-style opening rules, pins, side-by-side panes and the saved layout.
- [Filetree sorting and actions](reference/FILETREE_ACTIONS.md)
- [Third-party libraries and licenses](reference/THIRD_PARTY_LIBRARIES.md)

## Development

- [Config panel implementation and extension guide](development/CONFIG_PANEL_IMPLEMENTATION_STATUS.md) — shared document, rows, regions, section adapters and the recipe for adding one.
- [Measure startup and understand deferred services](development/STARTUP_PERFORMANCE.md)
- [Terminal engine](development/TERMINAL_ENGINE.md) — Ghostty's libghostty-vt in the embedded terminal: why it replaced xterm.js, the owned terminal source and WASM build, what the page adds (keys, mouse, OSC 52, focus reports, synchronized output), and the tmux replay test.
- [Author component plugins](development/COMPONENT_PLUGIN_GUIDE.md)
- [Run native provider integration checks](development/PLUGIN_NATIVE_INTEGRATION.md)
- [Release components to Theta Hub](development/THETA_HUB_RELEASE_WORKFLOW.md)
- [Local variability implementation status](development/VARIABILITY_IMPLEMENTATION_STATUS.md)

## Plans

Proposals and remaining work. Delete a plan once it is done; Git keeps it.

- [Workflows plan](plans/development/WORKFLOWS_PLAN.md)
- [Discussion figures enhancement plan](plans/development/DISCUSSION_FIGURES_ENHANCEMENT_PLAN.md)
- [Mechanistic monitoring roadmap](plans/development/MECHANISTIC_MONITORS_ROADMAP.md)
- [Workspaces and a downloadable app](plans/development/WORKSPACES_AND_DISTRIBUTION_PLAN.md)
- [Workspace organization](plans/development/WORKSPACE_ORGANIZATION_PLAN.md)
- [Sweep dashboard gaps against Optuna's](plans/development/OPTUNA_DASHBOARD_GAPS.md)

## Adding documentation

Everything in `docs/` ships publicly, describes Theta as it is now for any user, and uses neutral examples. Notes about your own research, data and clusters go in your workspace's `docs/`, or in the `docs/` folder of the component they describe.

Put a page in the matching folder and link it here. Extend an existing page before adding one, say each thing once, and leave out history, test counts and dated status: those belong in commit messages.
