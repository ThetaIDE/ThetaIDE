# Experiment config tabs and panes

The Experiment pane follows Obsidian's tab model. `ConfigWorkspace` in `frontend/config_panes.py` holds one or more `ConfigPane`s (tab groups) in nested splitters. Each tab is an independent `ConfigViewer`. There are no preview tabs: no click or edit makes a tab permanent, and only the user pins one.

## Opening

`ConfigWorkspace.open_file(path, rel_path, target)` takes one of these targets:

| Target | Tree gesture | Result |
| --- | --- | --- |
| `OPEN_HERE` | Single-click, **Open** | If the file is open, focus its tab (the active pane's first). Otherwise show it in the active tab. If that tab is pinned, or holds edits that could not be saved, open a new tab after it instead. |
| `OPEN_TAB` | Double-click, Option-click, middle-click, **Open in New Tab** | Focus the file's tab in the active pane, else open a new tab after the current one. The file may then be open in two panes. |
| `OPEN_SPLIT` | Option-Shift-click, **Open to the Right** | Open it in a new pane to the right of the active pane. |

Cmd/Ctrl-click and Shift-click stay with the tree's multi-selection. The tree emits `file_selected` for `OPEN_HERE` and `file_open_requested(path, rel, target)` for the other two. Before an active tab's content is replaced, its pending auto-save is written.

## Tabs and panes

Each pane shows its tab bar when it contains two or more tabs.

- **Active pane:** the pane last clicked or focused. Tree clicks open there. Inactive panes dim their current tab through the `activePane` tab bar property.
- **Tab menu:** Pin/Unpin, Close, Close Others (keeps pinned tabs), Split Right, Split Down. Double-clicking a tab toggles its pin. Middle-clicking a tab closes it.
- **Splitting:** a split shows the tab's file in a new pane. When a viewer of a file saves, the file's other clean tabs reload.
- **Moving:** dragging a tab vertically out of its bar starts a drag, and dropping it on another pane's tab bar or body moves it. A pane closes with its last tab, and splitters left with one child fold away.
- **Shortcuts:** **File → Close tab** (`Ctrl+W`) and **File → Split tab right** (`Ctrl+\`, Cmd on macOS) act on the active pane. Their shortcuts are menu actions that can be changed under Settings → Hotkeys. `Ctrl+Tab` / `Ctrl+Shift+Tab` cycle tabs within the active pane.

`current_tab_changed(rel, viewer)` fires only when the active pane's tab, or the file it shows, changes.

## Session

`Window.save_session` stores `ConfigWorkspace.layout_state()` as `[session.config_layout]`:

```toml
[session.config_layout]
root = { split = "horizontal", sizes = [508, 507], children = [
  { tabs = [{ path = "experiment/g/a.yaml", pinned = true }, { path = "experiment/g/b.yaml", pinned = false }], current = 1 },
  { tabs = [{ path = "experiment/g/c.yaml", pinned = false }], current = 0 } ] }
active = 0
```

A node is either a split (`split`, `sizes`, `children`) or a pane (`tabs`, `current`). `active` is the active pane's position in left-to-right, top-to-bottom order. `restore_layout` rebuilds the layout exactly, including pins. It drops missing files, empty panes and one-child splits. Only each pane's visible tab is loaded; the rest load when first shown. The earlier `open_configs` / `active_config` keys are no longer read.

## Component overrides

Open a group default or individual experiment in the **Experiment** panel and use the **Data Loaders**, **Evaluators**, and **Figures and Tables** boxes to choose components. Add **Figures and Tables** from **Add Overrides** to enable plotting; without a selection, the pipeline skips plotting. Use the plus beside the title to add an installed plotter, then edit its parameters in its card or use the card's plus to add parameters. Selecting a component fills its first level of parameters from the installed profile; you can edit those defaults or add custom parameters. Inherited selectors show the resolved component name. Individual recipes inherit group values until they add an override. The same fields can be written directly in an experiment YAML:

```yaml
data_module:
  name: tabular_data
  params:
    batch_size: 32
evaluator:
  name: my_evaluator
  params:
    threshold: 0.8
plot_overrides:
  losses:
    smoothing_window: 7
```

`data_module` and `evaluator` also accept a registered name as a string. `plots` selects figures as a list or mapping; `plot_overrides` adjusts a figure's parameters without changing that selection. Evaluators can implement Lightning's `Callback`, the `evaluate(model, data_source, cfg)` protocol, or the evaluation hook methods `on_eval_start`, `evaluate_step`, and `on_eval_end`. Evaluator parameters can include `enabled: false`; `frequency: 2` runs evaluation hooks every second validation epoch.

Plots and reports are generated at the end of a run when plotting is enabled. To regenerate them for a stamped save, pass the run's full path relative to `data/results/logs/` and the recipe name. See the [saved result layout](RESULT_STORAGE.md).

```bash
python -m src.app.core.plotting.manager '<group>/<experiment>/<run>' --experiment '<group>/<experiment>'
```
