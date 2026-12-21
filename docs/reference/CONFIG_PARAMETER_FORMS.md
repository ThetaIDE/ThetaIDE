# Configuration parameter forms

These rules apply to every configuration box: experiment, group default, component, plugin, workflow, connection and discussion figure. Build them from the shared controls in `frontend/config_panel/`; don't create a separate implementation or style for one box. Exact widths, padding and hover geometry live in those controls and their tests, not here.

Some boxes keep their own overall layout and still use the shared controls inside it: Methods and **Add figure** (cards), Figures and Tables (two-column cards), and Recorded Metrics (toggle picker).

## Controls

- Booleans use the shared `ToggleSlider`, never a checkbox.
- Numbers use the shared `SpinBox`, `DoubleSpinBox` or `integer_field`, without arrow buttons. `integer_field` also handles values above Qt's 32-bit range. Never clamp a loaded value or convert it through floating point.
- An invalid edit leaves the stored YAML unchanged. The document asks the verifier (`setting_problem`) and shows its message on the field; a control's schema chooses only the control, never whether a value is valid.
- Descriptions use `ExpandingTextEdit`, fill their row and keep typed line breaks.
- A list of strings with known choices uses `ChoiceListEditor`; every change writes the whole list.
- The seed parameter has no Random action.

## Structure

- Put the **+** for top-level parameters immediately beside the box title. Put a **+** beside any parameter that has children; it adds only that parameter's children. Scalar selectors can own children too.
- Every optional configured parameter has an **×** that appears when its own row is hovered. Required fields never have one. Take `required` from the component's JSON Schema; specialized editors declare theirs.
- Render children in `IndentedHierarchyBlock`, as spanning rows below the parent, with the same indentation at every depth.
- Caption every parameter, including one that only holds others, with `ParameterLabel`, so a typography theme styles every key alike. Value editors enter rows through `configure_editor`, which marks them for the theme's value style.
- Revealing a hover action must not move or resize the fields around it.
- Align labels and editors within a form. Labels stay on one line and show their whole text. Two-column layouts collapse to one column when they no longer fit.
- Experiment, sweep, variability and component boxes lay out their parameters in two columns. A description spans the box above them.
- In a two-column layout, each editor sits at the right edge of its column, children included. Every row in the box reserves room for the widest set of row actions, so editors share one right edge whether or not their row has a **+** or **×**.
- A focused text editor whose value doesn't fit grows to the left, up to its label, until the whole value shows. It returns to its usual width when focus leaves.
- Experiment and group-default boxes put Paradigm, Environment and Site below the description, above the runtime settings. Site always shows; an absent selector inherits without writing an override.
- Runtime toggles wrap as complete groups in a `FlowLayout`.
- The Destinations box (`sections/sinks.py`, added from **Add Overrides → Destinations**) edits `telemetry.sinks`. Its `+` lists the installed telemetry sinks and adds an instance named after the sink (`<sink>_2` for a second one), filled with the defaults its `parameter_schema` declares. Each instance row shows the capability `label`, an on switch for `enabled` and a `×` that deletes an own instance or turns an inherited one off. Its settings render with the shared controls, typed by the sink's `parameter_schema` when it declares one. The form names no sink.

## Values and overrides

- A value the file sets is always shown, as a dedicated control or a generic row, even when its section would otherwise hide it.
- Take inherited values from `ConfigViewer.inheritance`, which the launch composer produces, and name the file each comes from. The Inherited Settings box (`sections/inherited.py`) lists all of them, so a setting without its own control is still visible.
- Never judge a config in the panel. Show the problems the [verifier](CONFIG_LANGUAGE.md) reports (`sections/problems.py`), and take the settings a menu offers from its language and the component's declaration.
- Keep inherited defaults distinct from explicit overrides. Rendering an inherited value never writes an override or marks the document dirty.
- Opening a file never changes it, and saving changes only what the user edited. Keep settings that repeat a default, comments and formatting. Edit methods that share a YAML anchor separately.
- Adding an override keeps its selector's component identity. Removing one never silently changes another parameter.
- A structural change refreshes dependent controls at once and keeps the scroll position. An ordinary scalar edit keeps the existing editors.
- Parse YAML only in explicit raw-value dialogs. Text such as `"false"` stays text.

## Reordering

- Dragging a label reorders it among its siblings in the same box and nesting level. Children move with their parent. Escape, or releasing outside the list, cancels.
- The order is saved per file and sibling list in `config_viewer.parameter_orders`. It never changes YAML values or marks the document dirty.

## Component and resource pickers

- A component's required component-valued parameters use `x-theta-domain: <kind>` (for example `model`) with the containing schema's `required` list. The existing model adapter keeps their pickers visible even without an explicit override, suppresses removal, and exposes the selected model's nested parameters through the ordinary child adder. A mapping that represents a selected model declares a required nonempty `name`. Rendering an inherited selection must not write an override or dirty the document.
- A parameter with `x-theta-resource: <name>` is a picker of that [workspace resource's](COMPATIBILITY_REQUIREMENTS.md#workspace-resources) entries, in nested directory menus through the shared `HierarchicalComboBox` (including parameter-add dialogs). Selections store the full entry ID (`cartpole/anticipatory_v1`). A value that is not an entry, such as a bare name the package resolves itself, stays as written and visible. An `open-in-editor` action on it opens the selected entry, or the user's directory for that resource when nothing matches. Core does not interpret entries.
- Component pickers (agent, model, environment, data module, and `x-theta-domain` references) apply [compatibility requirements](COMPATIBILITY_REQUIREMENTS.md) against the current draft: omit candidates with block findings, and mark candidates with warn findings through `controls.mark_candidates` (warning icon and tooltip). Show the findings of a current selection inline with `controls.compatibility_status`. An existing selection stays visible even when it is incompatible. Forms never run preflight hooks.

## Sweeps

- Sweep mode follows the presence of `tuning` in the composed experiment, including group defaults imported through Hydra. Do not render a separate `sweep` or `tuning.enabled` control. An explicit `tuning: null` masks inherited tuning; removing the sweep component creates that mask when needed. Box visibility and objective-only scoring do not determine sweep mode.
- A swept parameter shows its sweep type under its label, range bounds inline as `(lower, upper)`, and list entries that wrap with a trailing **+**. Keep the underlying unswept value.
- Bounds use the shared numeric controls, including scientific notation and exact large integers.

### Tuner availability

Tuner control availability follows [extension contributions/readiness v1](EXTENSION_CONTRIBUTIONS.md).
Offer a new tuning block only when an enabled compatible provider contributes setup;
enable parameter sweep editors only for the selected ready provider. Keep unavailable
saved search spaces in their usual range/list layout, with disabled controls and
an actionable provider diagnostic. Keep their type subtitles, bounds, steps and
list entries visible, including targets without an ordinary parameter row; never
replace these with raw mapping text because a provider is unavailable. Disable
floating actions explicitly, since they leave the disabled row's widget tree.
Availability never deletes or deactivates the saved `tuning` block. New blocks record
an explicit provider and its required defaults in namespaced options. Providers own
`required_when` field requirements; generic host controls must
not branch on a particular tuner ID. Readiness-changing edits refresh dependent
controls, and floating actions are detached when their owning rows are destroyed.
For a saved mapping with a missing, blank or malformed `tuning.component`, retain
the mapping and show **Select a tuner** with a diagnostic. Never fill the selector
merely because one provider is available. Preserve saved options and range values;
keep ranges read-only until an explicit valid selection enables them. Selecting a
provider refreshes method range controls as well as the tuner settings box.

## Where the code lives

| Module in `frontend/config_panel/` | Owns |
| --- | --- |
| `controls.py` | Box headers, rows, forms, indentation and sizing |
| `rendering.py` | Recursive presentation from `ParameterNode` and `render_nodes`. Declare parent/child membership here, not through adjacent Qt items |
| `editors.py`, `document.py`, `bindings.py`, `domain.py` | Typed edits, validation, explicit and inherited values |
| `layout.py` | Responsive regions and row slots |
| `sections/` | Section composition and specialized editors |

Import from these modules, not through `config_viewer.py`. `frontend/parameter_reorder.py` owns dragging. The [extension guide](../development/CONFIG_PANEL_IMPLEMENTATION_STATUS.md) has the section inventory and the recipe for adding a parameter or section.

When you add or change a box, update the cross-box tests in `tests/test_parameter_forms.py`: placement, nesting, required and optional removal, hover stability, and add, edit and delete behavior.
