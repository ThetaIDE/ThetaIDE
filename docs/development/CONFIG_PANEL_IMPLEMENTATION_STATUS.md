# Config panel implementation and extension guide

Date: 2026-11-13. Implements the shared document/presentation/section migration from the [seven-stage plan](../archive/plans/CONFIG_PANEL_REFACTOR_PLAN.md), informed by the [audit](../reports/CONFIG_PANEL_AUDIT_20261113.md). The [verification record](../reports/CONFIG_PANEL_VERIFICATION_20261113.md) covers the migration itself.

## Ownership

| Module under `frontend/config_panel/` | Owns |
| --- | --- |
| `document.py` | Qt-independent explicit/effective reads, missing sentinel, typed set/add/remove results, validation, notification and the text to save. |
| `bindings.py` | Tuple storage identity, schema/action capabilities, component identity promotion, and legacy/named/keyed method storage paths. |
| `domain.py` | Hydra selections and structural domain actions, using the existing configuration services. |
| `catalogs.py` | Config-tree injection/cache and catalog read helpers. |
| `controls.py` | Cards, headers, `ParameterRow`, `ParameterForm`, labels, hierarchy containers, hover/focus actions and specialized method-card controls. |
| `editors.py` | Schema/type editor selection, exact integers, round-trip floats and validated drafts. |
| `rendering.py` | `ParameterNode` and the shared row/group tree renderer, including explicit subtree membership. |
| `layout.py` | Responsive regions and physical row slots. |
| `sections/` | Experiment/Group Defaults, Methods, shared-method and model-schema adapters, components, sweep, variability, monitors/metrics and leftover configuration. |

`ConfigViewer` hosts document selection, dirty/autosave state, section refresh, code/resource actions and display-order persistence. Its forwarding methods and import re-exports preserve existing callers; sections do not import the viewer module. Domain adapters receive the host explicitly rather than inheriting a viewer class. Structural domain actions retain their existing component/inheritance semantics; ordinary typed writes share the document adapter.

The former `_cap_form_fields`, `_size_method_card_fields`, `ConfigBox.standardize_parameters`, inferred `ColumnRows`/`GridRows`/`ListRows`, compact model-option renderer and shared-method widget recursion have been removed. The raw `QFormLayout` reorder adapter remains a compatibility boundary; migrated parameter subtrees declare identity and child membership through `add_parameter` / `add_children` or `ParameterNode`.

## Frozen behavior and deliberate changes

- Context dragging retains cross-column movement. Logical sibling order assigns mutable row slots. Resizing and expansion do not use content height to choose a new order. Context and runtime are separate reorder scopes.
- Row-action hover bounds stay within the owning column, including its label. Active sweep containers fit their contents (and still wrap when constrained), keeping the removal action beside the sweep rather than stretching it toward the method-card edge. Follow-up geometry/hover regressions verify both range and list sweeps at normal/wide widths; the form suite passes 115 tests.
- Regions collapse to one column when their measured row minimums, including actions and indentation, cannot fit twice. Wide placement counts every row in a nested child form. Site occupies the slot below Paradigm beside Environment children in the default order.
- Each nesting container contributes one indent. Group headers are outside their child containers. Ordinary label columns start at 180 px and compact columns at 120 px, expanding from measured text up to 240 px; editors use 220/140 px. Overflow reveals have padded backgrounds, and edit-action wrappers are transparent with pencil slots allocated only while visible. Method forms declare their specialized editor width. Labels remain on one line, clip at the field, and reveal above it only while the label is hovered. The reveal is mouse-transparent and never changes editor geometry. Configure-sweep buttons collapse their width while hidden; ordinary remove actions retain their reserved space.
- Layer stacks, tags, hierarchical rulesets, Description, sweep ranges/lists, method cards, Figures and Tables and Recorded Metrics retain their specialized controls/compositions. Ordinary children formerly compacted into model option rows now receive individual rows.
- Text emitted by a typed editor stays text, including `"123"`, `"false"`, `"null"` and empty strings. Raw-value dialogs retain their explicit YAML parser. Number/list drafts commit after validation; invalid drafts do not dirty or autosave the document. Loaded invalid values remain available for correction.
- Integer controls preserve arbitrary Python integers and loaded out-of-domain values; UI-only maxima were removed. Float fallback uses round-trip scientific notation. Provider-declared bounds remain validation rules. Expanding a consecutive seed count into an explicit list is limited to 100000 entries; larger scalar run counts remain representable.
- Reads do not create inherited overrides. Explicit null masks inherited children. Promoting a scalar component to a dictionary retains its identity. Required fields have no removal capability; inherited fields without explicit overrides have no ordinary remove action.
- Read-only document operations reject edits and persistence. Failed autosave retains dirty data and now prevents switching to another file. Ordinary scalar edits and display dragging preserve live editors.
- The core owns inheritance. `inherited_config()` (`src/app/pipeline/inheritance.py`) composes a file's parents and selected profiles with the launch composer and returns their values, the config file that set each one, and the profiles the parents select. `ConfigViewer.inheritance` asks for it; no code in `frontend/` may read a parent config to work out a value. Results are cached until a file they came from changes.
- Show only values some config sets. Do not fill a missing setting with a default written in the panel.
- Opening a file never changes it. Saving writes the file's own text with the edits in it (`src/app/components/yaml_edit.py`): unchanged entries keep their bytes, including comments and quoting. Do not add load or save cleanup that judges a value redundant; only composition knows what a file inherits. `_drop_emptied_blocks` removes only blocks the session's own edits emptied. A file that cannot be parsed is shown as an error and never written.
- To check that a change leaves every launch as it was, run `python scripts/config_baseline.py record FILE` before it and `compare FILE` after it. Both compose each workspace experiment with the launch composer and run nothing.
- Stable region/path display-order scopes migrate identifiable legacy caption keys. Old preference entries and absent optional positions are retained. Ambiguous old scopes are not overwritten. Presentation changes do not dirty YAML.

## Section inventory

| Composition | Storage and dependencies | Special capabilities |
| --- | --- | --- |
| Experiment / Group Defaults | `description`, `paradigm`, Hydra environment/site `defaults`, `env`, `resources`, `trainer`, runtime/budget keys and unknown scalars; group/config/paradigm inheritance | Same context/runtime composition; site always visible without writing an override; paradigm constraints; static dataset source; checkpoint mode; wrapping runtime flags. |
| Methods | `methods.<name>`, `methods.params`, named/keyed/legacy-flat algorithm and model parameters, `tune`; group method defaults and component schemas | Create/rename/duplicate/card drag, enable control, algorithm/model selectors, component-owned schema actions; requiredness from the active schema. |
| Data Loaders / Evaluators | `data_module`, `symbolic_state_loader`, per-method loader roles, `evaluator`, component `params`; pipeline input contracts and provider metadata | Required loader bindings, inherited selection, dependency/status information, child adders and open actions. |
| Sweep / Objective | `tuning`, `tuning.options.<provider>`, `objective.component/params`, method tuning dimensions | Activation from composed tuning; null inheritance masks; provider `when` dependencies and local refresh; unswept values retained. |
| Variability | `variability`, `eval_episodes`, inherited seeds/evaluation defaults | Explicit seed lists versus consecutive runs, evaluation seeds, parallel limits. |
| Monitors / Recorded Metrics | `monitors`, `telemetry.monitors`, `telemetry.metrics`; provider stream catalogs | Group expansion/toggles, provider settings, nested output streams and the specialized metric picker. |
| Figures and Tables | `plots`, `plot_overrides`, inherited plot selections | Specialized cards with shared parameter rows, explicit selection/masks and per-plot defaults. |
| Components / Other Sections | Component profile/schema properties and unknown mappings/lists | Shared recursive nodes, schema-required controls and preserved unknown keys. |

## Adding an ordinary parameter or section

1. Resolve the actual tuple storage path, schema owner/path, explicit/effective value and requiredness in a binding or domain adapter. Use `MISSING` for absence; do not treat null/false/zero/empty as absence.
2. Use `value_editor` (or the host's schema/domain editor hook) and typed binding/document callbacks. A string editor must never call the raw YAML parser. Rich editors are explicit hooks.
3. Create `ParameterNode(identity, title, row=ParameterRow(editor, ...), children=...)` and call `render_nodes`, or declare an individual row with `ParameterForm.add_parameter`. Use `add_children(identity, block)` when a domain selector's children are constructed separately. Do not infer a parent by looking at the previous Qt row.
4. Give a sibling form a storage-based `parameterContext`. Use `two_column_form(..., identity=...)` for a region; declare membership in logical order. Reuse the shared density/nesting/action policy. Never add a descendant geometry repair pass.
5. Request the smallest refresh required by the edit result/domain dependency. Provider sweep settings already refresh locally; structural section changes retain the viewport and cancel an active drag safely. Keep ordinary scalar commits in place.
6. Extend `tests/test_parameter_forms.py` for the real add/edit/remove path, geometry, requiredness, hover/focus and reordering. Core coverage uses fixture schemas rather than installed plugins.
