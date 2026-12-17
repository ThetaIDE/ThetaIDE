# Documentation

Start with [installation](guides/INSTALL.md), [component development](guides/COMPONENT_DEVELOPMENT.md), or the [contributor guide](../CONTRIBUTING.md). The IDE also has built-in help under **F1 → Documentation**.

Documentation is organized by purpose and shared by human contributors and coding agents. Current guidance lives in `guides/`, `reference/`, and `development/`; proposals and historical notes are kept separately.

## Guides

- [Install and launch ThetaIDE](guides/INSTALL.md) — setup, local state, and the developer reload button.
- [Develop components from the GUI or terminal](guides/COMPONENT_DEVELOPMENT.md)
- [Create editable objectives](guides/CUSTOM_OBJECTIVES.md)
- [Use mechanistic monitors](guides/MECHANISTIC_MONITORS.md)
- [Run THEMES/AL experiments](guides/THEMES_AL.md)
- [Run Lunar Lander BlendRL experiments](guides/LUNARLANDER_BLENDRL.md) — local Box2D provider, rule controls, environment-count pilot, boundary-refined 8/16/32-env DNN → BlendRL → feature tuning and held-out ablations.
- [Configure local training resources](guides/TRAINING_RESOURCES.md)
- [Run local PPO tuning examples](guides/LOCAL_RL_TUNING.md) — DEHB budgets, scripted PPO schedule replay, and synchronous PBT.
- [Run and sync cluster jobs](guides/CLUSTER_JOBS.md)
- [Create figures and write discussions](guides/DISCUSSION.md) — figures, discussion text, and LaTeX reports and presentations with a live PDF preview and Discussion figures included by name.
- [Open artifacts with Theta links](guides/THETA_LINKS.md) — link to plots, documents, and run artifacts from chat.
- [Ask the AI Assistant about runs](guides/AI_ASSISTANT.md)
- [Watch runs and agents from the ThetaIDE TUI](guides/THETA_TUI.md) — `theta-tui`, the terminal dashboard in `frontend/tui/`.

## Reference

- [Theta SDK](reference/SDK.md) — SDK 3.6: the supported `src.app.api` import surface for components and app plugins, the `PluginContext` host facade, SDK version checks and boundary enforcement.
- [Discussion figure contract](reference/FIGURE_CONTRACT.md) — Vega-Lite plot components, live parameters, regeneration and storage.
- [Layer ownership and configuration provenance](reference/LAYER_BOUNDARIES.md) — active architecture contract, source-aware resolution, the exception register and inventory command.
- [Method execution contract v1](reference/EXECUTION_CONTRACT.md) — provider features, experience datasets (`save_dataset`), environment evaluation for offline learners, resource hints and tuner objective/pruning compatibility.
- [Compatibility requirements](reference/COMPATIBILITY_REQUIREMENTS.md) — capability `requires`/`provides`/`preflight`, component references, workspace resources and run logger result categories; how validation, forms and the run record use the findings.
- [Extension contributions and readiness v1](reference/EXTENSION_CONTRIBUTIONS.md) — metadata-only discovery, enablement, lifecycle cleanup and tuner controls/monitor availability.
- [Scheduler component contract](reference/SCHEDULER_CONTRACT.md) — explicit `site.scheduler` selection, runtime methods, receipt ownership and installing the optional Slurm component.
- [Portable tuner execution contract v1](reference/TUNER_EXECUTION_CONTRACT.md) — explicit provider selection, launch bindings, state snapshots, continuation, dependency pins, headless summaries and receipts.
- [What a launch fixes at start](reference/LAUNCHES.md) — the config snapshot every trial composes from, seeds drawn once per launch, and reproducing a run.
- [Workflows](reference/WORKFLOWS.md) — the workflow document, derived ports, contract preflight, bindings, the one-folder run layout, lineage (`workflow.json`) and plot nodes.
- [Saved result layout](reference/RESULT_STORAGE.md) — experiment folders, saved runs, and recorded tuning parameters.
- [Pipeline and component service API](reference/API.md)
- [Provider packages, storage, and ownership](reference/PLUGIN_STORAGE.md) — package format v3, profile resolution and declared cross-package exports.
- [Data loader ownership and selection](reference/DATA_LOADER_CONTRACT.md) — including `theta.transitions/v1` transition datasets and their run-implied address.
- [Headless plugins: the daemon host contract](reference/HEADLESS_PLUGINS.md) — how a plugin runs in `python -m frontend.daemon` without a window.
- [Experiment monitor contract](reference/MONITOR_CONTRACT.md) — declarations, hover descriptions, nested chart sections, and stream selection.
- [Configuration parameter form conventions](reference/CONFIG_PARAMETER_FORMS.md)
- [Experiment config tabs and panes](reference/CONFIG_TABS.md) — Obsidian-style opening rules, pins, side-by-side panes and the saved layout.
- [Filetree sorting and actions](reference/FILETREE_ACTIONS.md)
- [Third-party libraries and licenses](reference/THIRD_PARTY_LIBRARIES.md)

## Development

- [Layer boundary implementation status](development/LAYER_BOUNDARY_IMPLEMENTATION_STATUS.md) — November 2026 closeout, repository revisions and verification.
- [Layer boundary handoff prompt](development/LAYER_BOUNDARY_HANDOFF.md) — historical handoff for the November 2026 refactor.
- [Config panel implementation and extension guide](development/CONFIG_PANEL_IMPLEMENTATION_STATUS.md) — shared document, rows, regions, section adapters, verification and remaining integration gates.
- [Measure startup and understand deferred services](development/STARTUP_PERFORMANCE.md)
- [Terminal engine](development/TERMINAL_ENGINE.md) — Ghostty's libghostty-vt in the embedded terminal: why it replaced xterm.js, the owned terminal source and WASM build, what the page adds (keys, mouse, OSC 52, focus reports, synchronized output), and the tmux replay test.
- [Author component plugins](development/COMPONENT_PLUGIN_GUIDE.md)
- [Run native provider integration checks](development/PLUGIN_NATIVE_INTEGRATION.md)
- [Release components to Theta Hub](development/THETA_HUB_RELEASE_WORKFLOW.md)
- [Local variability implementation status](development/VARIABILITY_IMPLEMENTATION_STATUS.md)
- [NCShare CPU implementation status and live validation commands](development/SLURM_NCSHARE_IMPLEMENTATION_STATUS.md)

## Plans

Proposals, intended behavior and remaining work, by kind. Consult the current guides, reference and implementation status above for supported behavior. Move a plan to [`archive/plans/`](#archived-plans) once it is done.

### Research

- [BlendRL Bets plan](plans/research/BLENDRL_BETS_PLAN.md) — phases 0–3 implemented (component `blendrl_bets`, sb3-suite 2.2.0 protocols); confidence-aware blending (free signals, per-expert value bets, GPI arbitration) and module dropout as one `blendrl_bets` component, the SB3 adapter protocols it needs, and the CartPole ablation matrix.
- [Rule trust plan](plans/research/RULE_TRUST_PLAN.md) — P and E1 done; LunarLander rulesets (incomplete coverage vs overgeneral); proposed: learned global trust, value and effect checks of rules against a world model (oracle, MLP ensemble, predicate-anchored JEPA), offline guideline fallback, and a sepsis-simulator toy environment.

- [NeSy offline RL plan](plans/research/OFFLINE_NESY_PLAN.md) — in progress: offline LunarLander with model-free (CQL) and model-based (MOPO-style) learning, rules, SPIBB with a rule baseline and a per-state regulator; world-model feasibility by dataset size, coverage hole and dynamics shift; MiniGrid as the second environment.

### Development

- [Workflows plan](plans/development/WORKFLOWS_PLAN.md) — in progress: experiments as nodes, component-agnostic connections with derived ports, run selection and middleware, a local engine, and the online → offline comparison as the first target (group `Workflows Dev`).
- [Discussion figures enhancement plan](plans/development/DISCUSSION_FIGURES_ENHANCEMENT_PLAN.md) — Phases 1–4 implemented (pickers, figure management, grouped parameters, eight figure types, interaction). Reports are now LaTeX documents (see the [Discussion guide](guides/DISCUSSION.md#reports-and-presentations)), and figures export as vector PDF for them; standalone SVG/PNG/CSV export and cross-target figures remain.
- [Mechanistic monitoring roadmap](plans/development/MECHANISTIC_MONITORS_ROADMAP.md) — remaining work after the initial foundation.
- [Slurm hardening and NCShare CPU rollout](plans/development/SLURM_NCSHARE_HARDENING_PLAN.md) — implemented locally; live NCShare validation remains. Storage/publication policy, parallelism and continuation boundaries, implementation sequence, and CPU acceptance gate.

## Reports

- [PPO tuning Hub release](reports/PPO_TUNING_HUB_RELEASE_20261130.md) — five production releases, live verification, and remaining release work.

- [BlendRL ARC scaling measurements](reports/BLENDRL_ARC_SCALING.md) — CPU, GPU and two-seed timing evidence, the post-rehearsal runner changes, and the next ARC runs.

- [MountainCar PPO parameter transfer test](reports/MOUNTAINCAR_PPO_CROSS_TEST_20261119.md) — held-out 2 × 2 cross-test of the DNN and BlendRL sweep winners, with matched seeds and paired inference.

- [Launch isolation incident and correction](reports/LAUNCH_ISOLATION_INCIDENT_20261119.md) — unrelated ruleset additions invalidated MountainCar workers; private launch inputs, failed-trial propagation, affected records and recovery recipes.

- [BlendRL Bets CartPole ablations](reports/BLENDRL_BETS_CARTPOLE_ABLATIONS_20261118.md) — 12 methods × 5 seeds: ceiling at initialization, no method distinguishable from BlendRL, gate trust in the logic expert explains the gap to DNN.

- [Discussion panel verification](reports/DISCUSSION_PANEL_VERIFICATION_20261117.md) — focused tests, stamped-run isolation and pending native visual acceptance.

- [Package format v3 Hub release](reports/V3_HUB_RELEASE_20261116.md) — the published 34-package batch (SDK 3.1): commits, feeds, archive hashes, Pages deployment and what was verified before publishing.
- [Optuna 1.1.1 Hub release](reports/OPTUNA_HUB_RELEASE_20261116.md) — production feeds, archive hash, successful deployment and real Hub-card installation verification.

- [UI refinement verification](reports/UI_REFINEMENTS_VERIFICATION_20261115.json) — focused form, Monitor/Results, terminal/navigation and native BlendRL checks; visual review and known failures.

- [Phase 5c verification evidence](reports/LAYER_BOUNDARY_PHASE5C_VERIFICATION_20261115.json) — full per-file comparison against 5b, sandbox reruns, counts and remaining failure IDs.

- [Layer boundary implementation history](reports/LAYER_BOUNDARY_HISTORY_20261115.md) — dated evidence for phases 0–4 (2026-11-13 to 11-15): commits, test counts and reasoning; superseded where later decisions differ.
- [Installed layer-boundary distribution evidence](reports/LAYER_BOUNDARY_DISTRIBUTION_20261113.json) — artifact hashes, bundled inventory, dependency versions, external-workspace/worker agreement and relocated checkpoint reload.
- [Phase 6 installed distribution evidence](reports/LAYER_BOUNDARY_PHASE6_DISTRIBUTION_20261116.json) — installed `theta`/`theta-ide` entry points, SB3 installed and trained from an external workspace by the CLI and by the desktop's job manager.
- [Compatibility requirements verification](reports/COMPATIBILITY_REQUIREMENTS_VERIFICATION_20261116.json) — full per-file run after the compatibility change (no new failure IDs), package integration and the installed-distribution probe against the release.
- [Phase 7 verification](reports/LAYER_BOUNDARY_PHASE7_VERIFICATION_20261116.json) — full per-file run after phases 5d–7: totals, failure IDs, the eight UI-batch failures confirmed at `9a3870e`, and earlier IDs now passing.

- [IDE, plugin, and user layer boundary audit](reports/LAYER_BOUNDARY_AUDIT_20261113.md) — ownership gaps in `in/`, execution, desktop extensions, package APIs, distribution, and remote snapshots.

- [Configuration panel architecture audit](reports/CONFIG_PANEL_AUDIT_20261113.md) — shared-control adoption gaps, column/nesting fragility, correctness findings, and verification baseline.

- [Desktop startup regression and post-launch crash](reports/STARTUP_REGRESSION_20261114.md) — site-sync polling and per-call config resolvers on the layer-boundary branch.
- [Desktop startup investigation](reports/STARTUP_PERFORMANCE_20261112.md)
- [Monitor responsiveness investigation](reports/MONITOR_PERFORMANCE_20261112.md)
- [Frontend performance diagnosis](reports/FRONTEND_PERFORMANCE_DIAGNOSIS_20261111.md)
- [Slurm integration and NCShare operational review](reports/SLURM_NCSHARE_REVIEW_20261110.md)
- [CartPole final sweep and objective review](reports/CARTPOLE_FINAL_SWEEP_20261109.md)
- [Sweep dashboard comparison](reports/OPTUNA_DASHBOARD_GAPS.md)
- [Results browser requirements report (PDF)](reports/results_browser_must_haves_report.pdf)

## Archive

Historical context for earlier ThetaIDE, NeSyRL, and BlendRL work; commands and paths in these documents may refer to former projects.

- [Project organization and workspace separation proposal](archive/PROJECT_ORGANIZATION_PLAN.md) — superseded by the layer boundary plan.
- [Local component development status](archive/LOCAL_COMPONENT_DEVELOPMENT_STATUS.md) — the pre-v3 checkout layout.
- [Execution refactor implementation status](archive/EXECUTION_ABSTRACTIONS_STATUS.md) — the 2026-11-11 execution refactor, `in/config` layout.
- [NCShare CPU Slurm implementation handoff](archive/SLURM_NCSHARE_IMPLEMENTATION_HANDOFF.md) — the first Slurm hardening pass, before bundles.
- [Configuration integration and training monitor change log](archive/CHANGES_M0_config_integration.md)
- [Former BlendRL workflow guide](archive/WORKFLOW_GUIDE.md)
- [Multi-model training pipeline handoff](archive/handoff_multimodel_training_pipeline.md)
- [Single-model deployment and verification handoff](archive/handoff_single_model_verification.md)

### Archived plans

Completed development plans, kept for their decisions and reasoning. Each starts with a note linking to the current behavior.

- [IDE, plugin, and user layer implementation plan](archive/plans/LAYER_BOUNDARY_IMPLEMENTATION_PLAN.md) — confirmed decisions (no legacy support, generic rejection, results in `src/usr/results`), phases 0–7. [Phase 4: retire `in/`](archive/plans/LAYER_BOUNDARY_PHASE4_PLAN.md); [phase 5: results in `src/usr/results` and explicit bundles](archive/plans/LAYER_BOUNDARY_PHASE5_PLAN.md).
- [Compatibility requirements plan](archive/plans/COMPATIBILITY_REQUIREMENTS_PLAN.md) — components declare compatibility (`requires` at `block` or `warn` level, `provides`, `preflight`); paradigms describe only themselves.
- [Config panel refactor plan](archive/plans/CONFIG_PANEL_REFACTOR_PLAN.md) — shared parameter rows, explicit layout regions, typed document edits, and staged section migration.
- [UI refinements during the layer refactor](archive/plans/UI_REFINEMENTS_20261115.md) — config forms, Monitor/Results consolidation, retired panels and terminal shell controls.
- [Discussion panel plan](archive/plans/DISCUSSION_PANEL_PLAN.md) — per-experiment figures and discussion text. [Implementation prompt](archive/plans/DISCUSSION_PANEL_IMPLEMENTATION_PROMPT.md).
- [Execution abstractions, THEMES components, and the AL group](archive/plans/EXECUTION_ABSTRACTIONS_AND_THEMES_PLAN.md) — strict execution-contract migration, then THEMES/AL. [Implementation prompt](archive/plans/EXECUTION_ABSTRACTIONS_IMPLEMENTATION_PROMPT.md).
- [Hyperparameter sweep design](archive/plans/HYPERPARAMETER_SWEEPS_DESIGN.md) — the sweep box, per-parameter opt-in and the tuning contract.
- [RL tuner implementation plan](archive/plans/RL_TUNER_IMPLEMENTATION_PLAN.md) — DEHB, dynamic configuration infrastructure, and a PBT example.
- [Training and evaluation variability design](archive/plans/TRAINING_EVALUATION_VARIABILITY_DESIGN.md) — training replicates and evaluation episodes.

## Assets and placement

The [demo video](assets/demo%20video.mp4) and documentation media live in `assets/`. Reports and attachments live in `reports/`, keeping the top level of `docs/` limited to this index.

Add documentation to the matching folder and link it from this index. Put design proposals and roadmaps in `plans/research/` or `plans/development/`, move completed plans to `archive/plans/`, and move obsolete guidance to `archive/`, each with a historical-context note. Write shared documentation once; keep agent-specific instructions in the repository's `AGENTS.md` entry point. The project root retains the README, contributor guide, code of conduct, license, citation, and required tool/configuration entry points.

The native visual monitoring foundation (roadmap sections 1–3) is described in
[Mechanistic monitoring](guides/MECHANISTIC_MONITORS.md#native-diagnostics-and-network-inspection)
and the [rich output contract](reference/MONITOR_CONTRACT.md#rich-output-declarations-v1).

- [THEMES source audit and corrective implementation](guides/THEMES_SOURCE_AUDIT.md)
