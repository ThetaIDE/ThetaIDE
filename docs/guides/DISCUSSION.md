# Discussion

To add a figure, select an experiment in **Results** and click the square **+** above its tree. This opens **Discussion** with the **Add figure** picker for that experiment. Select a saved run in Results to create a figure scoped to that run's metrics.

The picker shows a card for each installed plot component that satisfies the selected target's compatibility requirements. Each card shows the component's package, version, parameter count and any warnings. Click a card or press Enter on it to create the figure and open its parameters. **×** or Escape cancels. The picker reads the saved run config for run-level figures. Use Results to sync the config if it is missing.

The Discussion tree shows only branches that contain figures or documents. Experiment-level figures appear directly under the experiment, and run-level figures appear under the saved run. Select a figure to reopen its chart and discussion. [LaTeX reports and presentations](#reports-and-presentations) appear beside figures, under a group or folder, or at the top level.

The page is laid out like the Experiment tab, with a title naming the selected experiment or run, the figure's parameter box on the left, and the **Figure** and **Discussion** cards on the right. Single-click a figure or LaTeX document in the tree to show it in the current tab. Double-click to open it in a new tab. The strip appears when two or more tabs are open. Drag tabs to reorder them and click **×** to close one. Theta saves pending text when you switch tabs.

## Figure types

The bundled `standard_figures` package provides:

- **Learning curve** (`convergence`): a metric's mean per method over training, with an uncertainty band (`sem`, `ci95` or `std`) and optional faint per-run traces.
- **Final performance**: each run's final, best or lowest score per method, as bars with a bootstrap interval, box plots or strip plots, aggregated by mean, median or IQM.
- **Performance profile**: the fraction of each method's runs scoring above each threshold.
- **Run variability**: one panel per method with every run and the mean.
- **Training losses**: one panel per logged loss.
- **Sweep scatter** and **Sweep parallel coordinates**: a sweep's trials against its parameters. They are offered only for targets with a parameter sweep.
- **Metric table**: final metrics per method with their spread, the best method in bold.

## Parameters

Parameters use the shared configuration controls, grouped into **Data**, **Axes** and **Style**. Click a group's arrow to collapse it; collapsed groups stay collapsed for every figure of that type. Unset values display the component's defaults; editing creates an explicit override. Remove an optional override with the row's **×** to restore its default. The **+** beside the box title adds optional fields without defaults. Invalid drafts leave the saved file unchanged.

`metric` offers the metrics the selected target's runs logged, and `methods` offers its methods: pick entries with **+**, remove them with their **×**, or leave the list empty to include every method. Fields such as `title`, `x_label`, `y_min` and `y_max` show **Auto** while unset; clear one to return to the automatic value.

For a standard metric figure, click **+** beside **Data sources** to browse workspace results by group and experiment. Choose an entire result, all runs of one method, or an individual seed or log version. Add as many sources as you need. To include the figure's own experiment or run alongside others, select it in the same menu. Clearing the source list returns to the figure's own data.

The metric picker offers metrics logged by any of the selected sources. For each metric the figure uses the selected logs that contain values for it. Method labels include the source result so the same method from different experiments stays distinct.

Live parameters (titles, labels, axis ranges, line width and opacity) update the chart immediately. Other parameters rebuild it in the background after a short pause. Reopening an unchanged figure draws at once from memory; new or changed runs are picked up automatically.

## Reference

Above the parameters, the **Reference** box lists the papers behind the figure: those of the target's algorithms, models, environments, data modules and tuner, and of the plot component itself. Each paper shows its title, authors, venue, year, DOI, links and abstract, and the components it covers. Several papers fold to their titles: click a title's arrow to show its fields. Its buttons open the PDF, open the paper's page and copy BibTeX. The button beside the box title copies the BibTeX of every paper. The box is absent when no component declares a paper. Components declare them in their manifest; see [References](../reference/REFERENCES.md).

## The figure

Hover a line or point for its values. Drag to pan and scroll to zoom. Click a legend entry to highlight that method; shift-click adds more. Double-click the chart to reset zooming and highlighting. The Figure card's header has three tools:

- **Regenerate** rebuilds the figure, bypassing the in-memory copy.
- **Reset view** undoes zooming, panning and legend highlighting.
- **Copy image** puts a PNG of the chart on the clipboard at twice screen resolution.

Component errors appear in the chart pane.

## Managing figures

Right-click a figure in the tree to **Rename…**, **Duplicate** or **Delete…** it. **F2** renames the selected figure and **Delete** (or Backspace) deletes it after confirmation; clicking the parameter box title also renames. Names use letters, digits, spaces, `_` and `-`. Press Enter to apply a rename or Escape to cancel; a name already in use stays in the field with the reason. The discussion text always moves, copies and deletes with its figure. A duplicate is named `<name>_copy`.

Select a folder and click the trash icon, or right-click it and choose **Delete…**, to delete all figures and discussion text in that branch. Deleted figures, text and documents move to the system Trash. This includes figures hidden by search or inside collapsed folders. Experiment recipes and run results stay on disk.

## Reports and presentations

Write papers, reports and slide decks in LaTeX next to your figures, with Discussion figures included by name.

### Creating a document

Click the new-document button in the Discussion tree's toolbar, or right-click any group, folder, experiment or saved run, and choose **New report** (an `article`) or **New presentation** (a 16:9 `beamer` deck). The toolbar button creates the document at the selected node, or at the top level when nothing is selected. Use top-level documents for write-ups that span groups. A new document at an experiment or run starts with one figure (or slide) for each figure already there. Repeats are named `report_2`, `presentation_2` and so on.

Right-click a document to **Rename…**, **Duplicate** or **Delete…** it, as for figures. **F2** and clicking the Source box title also rename it.

### Editing and compiling

Selecting a document shows its **Source** and PDF **Preview** side by side for writing. Use the layout button in the Preview toolbar to put the full-width PDF above the source for reading. Click again to return to the side-by-side layout. Drag the divider to resize either pane.

- The source saves after about half a second without typing, and immediately when switching selection or closing the app.
- **Recompile** (the play button), **⌘S** or **⌘↵** saves and compiles. While a compile runs, the button stops it. Nothing compiles on its own; opening a document shows its last PDF.
- The Preview header shows when the PDF was compiled, its page count and the engine. Its tools zoom out, zoom in, fit the page width, open the PDF fullscreen and **Save the PDF as…**. Press Esc or click **Exit fullscreen** to return to the editor. Reloading keeps your zoom and scroll position.
- **Show build diagnostics** in the Preview toolbar opens the build's problems and raw log. Click an error or warning to jump to its line, including in another LaTeX source file. The gutter and line background mark problem lines. If a compile fails but an earlier PDF exists, the preview keeps it.

### Including figures

A Discussion figure is available to LaTeX as a PDF with the figure's name, relative to the document:

```latex
\includegraphics[width=\linewidth]{convergence}                         % beside the document
\includegraphics[width=\linewidth]{20261116-120000/convergence}         % a saved run's figure
\includegraphics[width=\linewidth]{../other_experiment/final_performance}
```

The **+** beside the Source title lists every figure as the document names it, its own folder's first, and inserts an `\includegraphics` line at the cursor.

On Recompile, Theta exports each figure the document (or a file it `\input`s or `\include`s) names in `\includegraphics` as a vector PDF. It uses the figure's current parameters, live values included, and Vega's light print colors rather than the app theme. A single-view figure gets a 480 × 270 px plot area, and its axes, titles and legend are added around it rather than squeezed in, so nothing is cut off. Legends above or below the plot wrap into columns, and category labels on the x axis are slanted when they would overlap. Faceted figures keep their own panel sizes. A figure is exported again only when its parameters, plot component version or data change. Figure errors appear in build diagnostics at the `\includegraphics` line, and the stale export is removed so LaTeX cannot use an outdated figure. Figures named only inside your own macros are not detected; name them in `\includegraphics` directly.

### Engines and requirements

Compiling needs a TeX distribution: [MacTeX](https://tug.org/mactex/) on macOS, TeX Live on Linux, or MiKTeX on Windows. Theta looks on `PATH` and in the usual install locations, such as `/Library/TeX/texbin` and `/usr/local/texlive/<year>/bin/*`, so an app opened from the Finder also finds it. Each compile runs `latexmk`, which runs the engine and reruns it, and BibTeX or Biber, as needed. Without `latexmk`, it runs the engine twice.

The engine is pdflatex. Choose another with a magic comment in the first lines:

```latex
% !TEX program = xelatex
```

`xelatex` and `lualatex` are supported.

### Build files

Documents compile in `.thetaide/cache/discussion/`, a mirror of `discussion` made of symlinks. Exported figures and build products (`.aux`, `.log`, the PDF) stay there, so the discussion tree holds only your sources. Other files you keep in the discussion tree, such as images, `.bib` files, style files and `\input` sections, are available to LaTeX at their usual relative paths. A file named like a figure's export (`convergence.pdf` beside `convergence.yaml`) is replaced by the export.

## Discussion text

Discussion text saves after about half a second without typing, and immediately when switching selection or closing the app. It has no Markdown preview.

## Files

For experiment `group/subdir/example`, files live in:

```text
data/discussion/group/subdir/example/convergence.yaml
data/discussion/group/subdir/example/convergence.md
```

A stamped run adds its identity below the experiment, for example:

```text
data/discussion/group/subdir/example/20261116-120000/convergence.yaml
data/discussion/group/subdir/example/20261116-120000/convergence.md
```

Selecting this run before adding a figure scopes the chart to that run. Selecting another run and adding the same plotter creates a separate figure and discussion.

The YAML has exactly two keys:

```yaml
plotter: convergence
params:
  metric: eval/reward
  line_width: 3
```

Only explicit parameter values are stored. Figure specs are generated when opened and never saved. Discussion text uses the matching `.md` file, created on the first nonempty edit. Adding the same plotter again produces names such as `convergence_2`.

Documents are plain `.tex` files in the same folders, or directly in `data/discussion/` for top-level documents:

```text
data/discussion/summary.tex
data/discussion/group/subdir/example/report.tex
```

A document cannot share a name with a figure in the same folder.

For component authors, see the [figure contract](../reference/FIGURE_CONTRACT.md).
