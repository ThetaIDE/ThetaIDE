# Config panel verification, November 2026

Historical record, moved from the [config panel guide](../development/CONFIG_PANEL_IMPLEMENTATION_STATUS.md) on 2026-12-17. The failures and paths below are from the refactor and predate the current layout.

The audit baseline was reproduced before editing: **146 passed, 19 skipped** in the four named audit suites. The expanded main form/document/model/actions/constraints/variability/sweep/composite run passes **231 tests, with 20 skips**. The skips are 17 installed CartPole/BlendRL composite prerequisites, two model prerequisites and one constraint prerequisite. Deterministic model-schema fixtures now exercise nested model selectors, ordinary option rows, required controls and child identity without those plugins.

Native Qt snapshots were inspected at 450/1050/1400 px in Gruvbox Dark and Light. They confirmed single-column collapse, two-column context placement and clean load/resize state. Focused native tests at `QT_SCALE_FACTOR=1.25` passed eight drag/resize/typed-edit cases. Their two Description cases initially exposed stale ancestor layout caches; after adding shared content-height notifications and deferred parent activation, both passed on native Qt. Offscreen coverage includes keyboard gestures, focus/hover actions, mixed-height sweeps and live drag cancellation. This is targeted review, not an exhaustive manual review of every installed provider/theme combination.

Wider checks reproduce these existing failures on the unchanged `HEAD` renderer (loaded into an isolated test process):

- `test_experiment_pane.py` / `test_panel_sections.py`: ten existing catalog/UI expectation failures (provider-defined text option discovery, component hub labels/close button, window controls, and fixed-key/heading expectations).
- `test_config_compose.py`, `test_pipeline_config.py`, `test_experiment_component_overrides.py`: seven existing execution/provider/merge failures (unresolved PPO, removed entrypoint contract, deep-merge expectation, evaluator registrations and plotter registration).

A combined nine-suite run (those five suites plus `test_pipeline_config_extended.py`, `test_repeated_task_config.py`, `test_config_tabs.py`, and `test_component_gui_enhancements.py`) produced **173 passed, 31 failed** on both implementations, with the same failed test names. In this ordering, the existing fixture-root state also produces missing-experiment failures, and the enhanced-widget fixture supplies a `MockSettings` without the existing `.get` interface. The narrower results above were obtained in separate suite groups; their failure totals should not be substituted for this combined result.

Those failures are not marked as passing or hidden with new skips. No installed CartPole/BlendRL workspace is available here (`in/config/experiment` contains no experiment YAML), so representative installed-provider launch validation remains unverified. The complete seven-stage acceptance gate must be revisited in a populated workspace with the wider-suite baseline issues resolved. No Hub component release or plugin installation was performed.

Hover-action follow-up: configure-sweep and sweep-list remove actions are now detached overlays rather than expanding layout items. They extend beyond entry/card bounds on the same line, retain pointer access outside the original entry, and hide with their owner. Hover visibility no longer calls layout invalidation/activation. Narrow-width stress coverage repeats hover cycles and asserts unchanged flow geometry before clicking the floating action.
