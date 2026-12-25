"""Rich documentation data and articles covering Theta-IDE, a general-purpose ML, DL, and RL experimentation platform."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from markdown import markdown


@dataclass
class DocArticle:
    id: str
    title: str
    category: str
    summary: str
    html_content: str
    keywords: List[str]


FIRST_RUN = "first_experiment"
GUIDES_URL = "https://github.com/ThetaIDE/ThetaIDE/blob/main/docs/guides/"
INSTALL_GUIDE_URL = GUIDES_URL + "INSTALL.md"


def _guides_folder() -> Path:
    """Theta's own ``docs/guides``. Finding it by import could return the current folder's ``docs`` instead."""
    return Path(__file__).resolve().parents[5] / "docs" / "guides"


def _guide_article(filename, article_id, category, summary, keywords, links) -> DocArticle:
    guide = (_guides_folder() / filename).read_text(encoding="utf-8")
    title, _, body = guide.partition("\n")
    rendered = markdown(body, extensions=["fenced_code"])
    for repository_link, help_link in links.items():
        rendered = rendered.replace(f'href="{repository_link}"', f'href="{help_link}"')
    return DocArticle(
        id=article_id,
        title=title.removeprefix("# "),
        category=category,
        summary=summary,
        html_content=rendered.replace("<h2>", "<h3>").replace("</h2>", "</h3>"),
        keywords=keywords,
    )


ARTICLES: List[DocArticle] = [
    _guide_article(
        "FIRST_EXPERIMENT.md", FIRST_RUN, "Getting Started",
        "Train a CartPole example and find its results.",
        ["first run", "quickstart", "validation suite", "workspace"],
        {
            "INSTALL.md": INSTALL_GUIDE_URL,
            "INSTALL.md#4-install-components": "ide://component_hub",
            "../reference/CONFIG_TABS.md": "ide://config",
            "../reference/MONITOR_CONTRACT.md": "ide://monitor",
            "../reference/RESULT_STORAGE.md": "ide://results",
        },
    ),
    DocArticle(
        id="overview",
        title="Welcome & Architecture Overview",
        category="Getting Started",
        summary="High-level architecture of Theta-IDE, the execution pipeline, and general-purpose ML/DL/RL experimentation.",
        keywords=["overview", "architecture", "intro", "welcome", "reinforcement learning", "deep learning", "machine learning"],
        html_content="""
<h2>Welcome to Theta-IDE</h2>
<p><b>Theta-IDE</b> is a general-purpose development environment and experimentation platform for <b>Reinforcement Learning (RL)</b>, <b>Deep Learning (DL)</b>, <b>Machine Learning (ML)</b>, and <b>modular algorithm benchmarking</b>.</p>

<table class="callout" width="100%" border="1" cellpadding="12" cellspacing="0">
  <tr><td><p><b>Core Philosophy:</b> Unify the entire research experimentation lifecycle into a single, cohesive workflow &mdash; from visual Hydra configuration composition and real-time training telemetry, to Slurm cluster job orchestration, interactive visualization analysis, and an extensible Component Hub.</p></td></tr>
</table>

<h3>Framework Architecture</h3>
<ul>
  <li><b>Hydra Configuration Layer (the workspace's <code>experiments/</code> and <code>overrides/configs/</code>, and package profiles):</b> Declarative, three-tier hierarchical configuration defining environments, agents, models, cluster resources, and experiment recipes.</li>
  <li><b>In-process pipeline services (<code>src/app/services/</code>) &amp; job manager (<code>frontend/job_manager.py</code>):</b> The app composes and validates configs in-process. A detached runner owns training child processes and queue scheduling; the desktop reconnects to durable status, logs and metrics. There is no HTTP server to start.</li>
  <li><b>Training runtimes:</b> The built-in PyTorch Lightning driver (<code>src/app/train.py</code>) provides automated checkpointing, device acceleration (CUDA/MPS/CPU), and structured logging. Method plugins can declare their own runner entrypoint in each agent profile.</li>
  <li><b>Components from the Theta Hub:</b> A fresh clone provides the framework and generic IDE features without research algorithms, experiment recipes, trained results, or domain environments. Install the components required by an experiment from the <a href="ide://component_hub">Component Hub</a>, or create your own with the <a href="authoring_plugins">Authoring Guide</a>. Each component supplies its own dependencies and integration points.</li>
  <li><b>Plugin System:</b> Core plugins (Documentation, Text Editor) ship with the IDE and have no effect when switched off; every other plugin, TensorBoard, arXiv Papers and Zotero included, installs from the Theta Hub and uninstalls there too.</li>
</ul>

<p>Use the tree on the left to browse articles by category. The article on the right starts with its title and summary. Its sections appear below the article title in the tree. Use the toolbar to search the documentation or expand and collapse categories. Press <code>Esc</code> in the search field to close it.</p>

<p>Diagrams of how these pieces talk to each other are in <a href="architecture">System Architecture</a>.</p>

<p>Click any segment of a file or run title to browse siblings at that level. Open a folder submenu to pick an item inside it. When a run is being tuned, the Monitor title also lets you switch methods and sweep trials. In configuration titles, the group and file menus include rename commands for editable items.</p>
<h3>Key Workflows</h3>
<ol>
  <li><b>Install components:</b> Open the <a href="ide://component_hub">Component Hub</a> and install the components required by your experiment.</li>
  <li><b>Configure:</b> Create or open an experiment in the <a href="ide://config">Experiment Config</a> pane: pick a paradigm and an environment, and add methods (an algorithm and a model each). See <a href="managing_experiments">Creating Experiments</a>.</li>
  <li><b>Execute:</b> Press <code>F5</code> to train on your own machine, or submit Slurm batch jobs to an HPC cluster (see <a href="cluster_slurm">Cluster Execution</a>).</li>
  <li><b>Monitor:</b> Watch reward curves, losses and every other logged metric live in the <a href="ide://monitor">Training Monitor</a>.</li>
  <li><b>Analyze:</b> Compare runs in the <a href="ide://results">Results</a> browser; convergence plots, loss plots and Markdown reports are generated at the end of each run.</li>
</ol>
""",
    ),
    DocArticle(
        id="architecture",
        title="System Architecture",
        category="Getting Started",
        summary="How the IDE, the training pipeline and the files between them fit together.",
        keywords=["architecture", "system", "diagram", "frontend", "backend", "pipeline", "process", "telemetry",
                  "qprocess", "codebase", "structure", "how it works"],
        html_content="""
<h2>System Architecture</h2>
<p>ThetaIDE has no server. The IDE imports the pipeline's services and calls them directly, and it runs training as child processes. Click a diagram to open it full size.</p>

<h3>Processes and the files between them</h3>
<p><a href="diagram:architecture_overview"><img src="diagram:architecture_overview"></a></p>
<p><i>Training never talks to the IDE except through its stdout. Everything else crosses through files. The highlighted path is the live one: the engine appends telemetry to <code>data/results/logs</code>, the IDE's file watcher picks it up, and the Monitor redraws. Runs started from the command line land in the same folders, so Results lists them too. The Theta Hub is the only network dependency.</i></p>

<h3>What happens when you launch training</h3>
<p><a href="diagram:launch_sequence"><img src="diagram:launch_sequence"></a></p>
<p><i>The config is composed twice through the same code (<code>src/app/pipeline/compose.py</code>): once in the IDE for the form and the pre-flight check (1&ndash;2), and again inside <code>run_pipeline.py</code> (5). That is why a recipe built in the IDE runs identically from the command line. Steps 7&ndash;9 repeat for as long as the engine trains.</i></p>

<h3>Codebase map</h3>
<table width="100%" cellspacing="0" cellpadding="8">
  <tr><th>Where</th><th>What it holds</th></tr>
  <tr><td><code>frontend/</code></td><td>The PyQt6 IDE: <code>app.py</code> (the window), the panels, <code>hub/</code> and <code>plugins/</code>. <code>local_backend.py</code>, <code>job_manager.py</code> and <code>telemetry_store.py</code> are the bridge to the pipeline. <code>telemetry_reader.py</code> is a separate process that reads what runs log, so a long run never holds up the window.</td></tr>
  <tr><td><code>run_pipeline.py</code></td><td>The command-line entry point, and what the IDE launches: <code>python run_pipeline.py &lt;group&gt;/&lt;experiment&gt; [overrides]</code>.</td></tr>
  <tr><td><code>src/app/pipeline/</code></td><td>Composition, pre-flight validation, engine dispatch (<code>engine.py</code>), the local runner, and which Python runs each engine (<code>runtime.py</code>).</td></tr>
  <tr><td><code>src/app/components/</code>, <code>src/app/workspace.py</code></td><td>Shared headless component installation/development/configuration services and paths for the current layout.</td></tr>
  <tr><td><code>src/app/services/</code></td><td>What the IDE calls in-process: <code>config_service</code>, <code>catalog</code>, <code>metrics</code>, <code>job_store</code>, <code>processes</code>, the exporters and the scaffolder.</td></tr>
  <tr><td><code>src/app/telemetry/</code></td><td>One logging API for every engine: <code>run.log()</code> writes <code>metrics.csv</code> and the <code>events.jsonl</code> live feed.</td></tr>
  <tr><td><code>src/app/core/</code></td><td>Model, plotter, data-module and evaluator registries, the paradigm loader, Lightning builder, callbacks and checkpoints. The canonical agent registry lives in <code>src/app/core/agent_registry.py</code>.</td></tr>
  <tr><td><code>src/app/train.py</code>, component runner entry points</td><td>The built-in Lightning driver and runner entry points provided by installed components.</td></tr>
  <tr><td>The workspace: <code>experiments/</code>, <code>components/</code>, <code>overrides/</code></td><td>Your workspace is a folder of its own, outside the application. <code>experiments/</code> holds your recipes and group defaults; <code>components/</code> holds the packages you author, one folder each with their own profiles; <code>overrides/configs/</code> holds your versions of settings that come with the app or an installed component, and <code>overrides/resources/</code> the entries, such as rules, you add for one. Workflows are in <code>experiments/workflows/</code>. Managed packages are the application's, shared by every workspace: <code>src/plugins/components/installed</code>; bundled providers ship in <code>src/plugins/components/bundled</code>.</td></tr>
  <tr><td><code>src/app/core/plotting/</code></td><td><code>manager.py</code> runs the selected research plotters, supplied by installed components such as a figures suite.</td></tr>
  <tr><td><code>data/results/</code>, <code>.thetaide/</code></td><td>Research outputs live under the workspace's <code>data/results/</code>. Its <code>.thetaide/</code> holds Theta's own files: <code>archive/</code> (the Archive, retained packages and backups), <code>logs/</code> (app errors, run history with the job queue, cluster syncs), <code>plugins/</code>, <code>cache/</code> (safe to delete at any time) and <code>running/</code> (locks); <code>.thetaide/workspace.json</code> marks the folder as a workspace. These do not contain all active research source/configuration files.</td></tr>
</table>

<h3>Things that are easy to miss</h3>
<ul>
  <li><b>One worker thread.</b> Composition and the run catalog run on <code>LocalBackend</code>'s single background thread, because Hydra's global state is not thread-safe. Results come back to the window as callbacks.</li>
  <li><b>Files are the interface.</b> Apart from stdout, the IDE learns about a run only from <code>data/results/logs</code>.</li>
  <li><b>Two interpreters can be involved.</b> The IDE starts <code>run_pipeline.py</code> with its own Python, but <code>run_pipeline.py</code> starts each engine with <code>venv/bin/python3</code> when that exists (a site profile can name another venv with <code>venv_dir</code>). A project venv on an unsupported Python breaks training even when the IDE itself runs on a good one. On Windows a venv has no <code>bin/python3</code>, so the engine runs on the IDE's Python.</li>
  <li><b>Shared preferences:</b> themes, shortcuts, and other IDE preferences live in <code>~/.config/thetaide/</code>. Each workspace saves its own open files and editor session.</li>
</ul>
""",
    ),
    DocArticle(
        id="launching",
        title="Installing & Launching",
        category="Getting Started",
        summary="Set up the project environment, then start Theta-IDE on macOS, Linux, or Windows.",
        keywords=["install", "setup", "launch", "start", "run", "venv", "pipeline", "windows", "powershell", "gui",
                  "tui", "theta-tui", "daemon", "terminal"],
        html_content=rf"""
<h2>Installing & Launching</h2>
<p>Use the <a href="first_experiment">first experiment guide</a> to open a workspace and run the example. See the <a href="{INSTALL_GUIDE_URL}">installation guide</a> for platform setup and optional dependencies.</p>
<p>Use <code>theta-ide --workspace PATH</code> to open a workspace directly, or <code>theta workspace init PATH</code> to create one from the terminal. The embedded terminal starts in the current workspace.</p>
<p>Run <code>theta --help</code> with the install's virtual environment active. On macOS and Linux, <b>Theta → Install 'theta' Command…</b> adds a link in <code>~/.local/bin</code>. With that directory on your shell's <code>PATH</code>, you can run <code>theta</code> from any folder.</p>
<p>The active experiment opens first; other saved config tabs load their forms when selected. You can edit while the active experiment validates. <b>Run</b> stays disabled until that experiment passes validation and the local runner connects. Run summaries load in the background; Settings categories, terminal shells, and the text editor renderer initialize when opened.</p>

<h3>Launch Options</h3>
<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>Option</th>
    <th>Default</th>
    <th>Purpose</th>
  </tr>
  <tr><td><code>--data-dir &lt;path&gt;</code></td><td><code>.thetaide/</code></td><td>The folder for Theta's own files: run records, the job database, logs and caches.</td></tr>
  <tr><td><code>--install-desktop-entry</code></td><td></td><td><b>Linux only:</b> add Theta-IDE to the application menu, then exit.</td></tr>
</table>

<h3>Using Theta from a Terminal</h3>
<p><code>theta-tui</code> is a dashboard for runs, live metrics, configs and agents' tool calls that needs no window, for example over SSH. Install its extra with <code>pip install -e ".[tui]"</code> and the <b>Theta MCP Server</b> plugin from the <a href="ide://component_hub">Component Hub</a>, then run <code>theta-tui</code> in a workspace. If no ThetaIDE is serving that workspace, press <code>d</code> to start the daemon (ThetaIDE without its window) or <code>w</code> to start the window. Press <code>?</code> for the keys on each tab, and stop the daemon with <code>theta-tui stop</code>.</p>

<h3>Reloading While Developing</h3>
<p>Press <code>Ctrl+R</code> in the terminal that launched the app to restart it with your latest code.</p>
<ul>
  <li><b>macOS / Linux:</b> works repeatedly.</li>
  <li><b>Windows:</b> works once per launch. Windows can't replace a running program in place, so the reload starts a fresh copy and the terminal prompt returns; the new window no longer listens to the terminal. It also needs a real console (PowerShell, Windows Terminal, or Command Prompt), not Git Bash.</li>
</ul>

<h3>If the Pipeline Is Unavailable</h3>
<p>The status bar shows <b>Pipeline unavailable</b> when the app isn't running from the project venv. You can still browse and edit configs (the preview shows an unvalidated local draft) and run <b>Start simulated demo</b> in the Queue tab (<code>Ctrl+F5</code>). Reinstall with <code>pip install -e ".[gui]"</code> and start the app again with <code>python -m frontend</code>.</p>

<h3>Stopping</h3>
<p>Closing or quitting the desktop disconnects it from the independent training runner. Active training and a started queue continue; reopen ThetaIDE to reconnect to durable status, logs and metrics. Use the run/queue cancellation controls to stop work explicitly. Queued jobs and runner state are stored under the app data directory (by default <code>.thetaide/logs/history/jobs/</code>, including <code>jobs.db</code>). TensorBoard and other desktop-owned plugins stop with the app.</p>
<p><b>Run notifications:</b> when a run completes, fails or is stopped, a toast appears in the window's bottom-right corner (&#10003; completed, &#10007; failed, &#9632; stopped, with how long it took) and a short chime plays, brighter for completed and lower for failed. <i>View results</i> on the toast opens the run in Results. If ThetaIDE isn't in front (minimised, in the tray, or another app has focus) the toast becomes a system notification instead. Switch the toast and the sound on or off in <i>Settings &rarr; Training pipeline &rarr; Run notifications</i>; <i>Try it</i> there shows a sample.</p>
""",
    ),
    DocArticle(
        id="managing_experiments",
        title="Creating, Renaming & Deleting Experiments",
        category="Getting Started",
        summary="Create new experiments and groups, rename or delete configs, and save or export your changes.",
        keywords=["new", "create", "rename", "delete", "duplicate", "experiment", "group", "save", "export", "config tree"],
        html_content=r"""
<h2>Creating, Renaming & Deleting Experiments</h2>
<p>Experiments live in the workspace's <code>experiments/&lt;group&gt;/&lt;name&gt;.yaml</code>. Any folder can have a <code>_base.yaml</code>, its <b>group defaults</b>: settings every experiment in that folder and its subfolders inherits, such as the environment and paradigm. When folders at several levels have one, the nearest folder wins. Group defaults apply on their own; don't name them in an experiment's <code>defaults</code>. Right-click a folder and choose <b>Add Group Defaults</b> to start one. Manage them from the config tree in the <a href="ide://config">Experiment Config</a> pane.</p>

<h3>Creating an Experiment</h3>
<ol>
  <li>Choose <i>File &rarr; New experiment</i> (<code>Ctrl+N</code>), click the new-experiment button in the tree's toolbar, or right-click a group and choose <b>New Experiment in this group&hellip;</b>.</li>
  <li>Select a group or subfolder, enter the experiment name in the tree, and press Enter.</li>
  <li>To start a <b>new group</b>, click the new-group button, enter its name in the tree, and press Enter. Then configure its group defaults.</li>
  <li>Add methods in the <b>Methods</b> box: each one names an algorithm (e.g. <code>sb3/ppo</code>) and a model (e.g. <code>basics/dnn</code>).</li>
</ol>
<p>Groups can hold subfolders (<b>New Subfolder&hellip;</b>), so a group can sort its experiments further. In the Components tab, right-click a component category and choose <b>New Component in this category&hellip;</b> to add an agent, model or environment config the same way.</p>

<h3>The Tree's Toolbar</h3>
<p>Above the tree: refresh, collapse all, expand all and filter; <b>Launch</b>, <b>Export</b> and the YAML preview toggle; and new group, new subfolder, new experiment and duplicate. Drag the buttons to rearrange them; right-click the toolbar and choose <b>Reset Toolbar Layout</b> to put them back.</p>

<h3>Right-Click Menu</h3>
<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>On</th>
    <th>Actions</th>
  </tr>
  <tr><td>An experiment</td><td><b>Open</b>, <b>Open in New Tab</b>, <b>Open to the Right</b>, <b>Duplicate Experiment&hellip;</b>, <b>Rename&hellip;</b> (the <code>experiment_id</code> inside is updated to match), <b>Delete&hellip;</b></td></tr>
  <tr><td>A group</td><td><b>New Experiment in this group&hellip;</b>, <b>New Subfolder&hellip;</b>, <b>Refresh Group</b>, <b>Delete Group&hellip;</b></td></tr>
  <tr><td>A subfolder</td><td><b>New Experiment&hellip;</b>, <b>New Subfolder&hellip;</b>, <b>Rename Folder&hellip;</b>, <b>Delete Folder&hellip;</b></td></tr>
  <tr><td>Anywhere</td><td><b>Collapse All</b> / <b>Expand All</b></td></tr>
</table>

<h3>Tabs</h3>
<p>Single-click an experiment to show it in the current tab. If the experiment is already open, that tab comes to the front. If the current tab is pinned, the experiment opens beside it. The tab strip appears when a pane has two or more tabs.</p>
<ul>
  <li><b>New tab:</b> double-click, <code>Option</code>-click or middle-click an experiment, or choose <b>Open in New Tab</b>.</li>
  <li><b>Side by side:</b> <code>Option</code>-<code>Shift</code>-click an experiment, or choose <b>Open to the Right</b>. Right-click a tab for <b>Split Right</b> or <b>Split Down</b>, which show that tab's file in a new pane, or press <code>Cmd+\</code>. Drag a tab onto another pane's tabs to move it there.</li>
  <li><b>Pin:</b> double-click a tab, or right-click it and choose <b>Pin</b>. A pinned tab shows a pin and is never replaced; <b>Close Others</b> keeps it.</li>
  <li><b>Close:</b> the tab's &times;, a middle-click on the tab, or <i>File &rarr; Close tab</i> (<code>Ctrl+W</code>). A pane closes with its last tab.</li>
</ul>
<p>Clicks open files in the active pane, the one you last clicked in; its current tab is highlighted. The panes, their tabs and pins are restored on the next launch.</p>

<p>Deleted files are removed from your working tree. If the file was committed to git, you can restore it with <code>git checkout -- &lt;path&gt;</code>.</p>

<h3>Saving & Exporting</h3>
<ul>
  <li><b>Save configuration</b> (<code>Ctrl+S</code>): write your edits back to the experiment's YAML file.</li>
  <li><b>Export draft YAML&hellip;</b> (<code>Ctrl+Shift+S</code>, or <b>Export</b> in the tree's toolbar) opens the export dialog, with three formats:
    <ul>
      <li><b>Standalone Recipe YAML (.yaml)</b>: one recipe file. Save it under the workspace's <code>experiments/&lt;group&gt;/</code> and run it with <code>python run_pipeline.py &lt;group&gt;/&lt;name&gt;</code>.</li>
      <li><b>Theta Hub Component Archive (.zip)</b>: the recipe with everything it depends on, ready to publish on the Theta Hub (see <a href="authoring_plugins">Authoring Guide</a>).</li>
      <li><b>Standalone Git Repository / Directory</b>: the same files as a folder.</li>
    </ul>
  </li>
</ul>
""",
    ),
    DocArticle(
        id="ui_panels",
        title="IDE Panels & Navigation Guide",
        category="Interface",
        summary="Tour of the sidebar panels, from Components and Config to the Terminal, Console and plugin tabs.",
        keywords=["panels", "ui", "navigation", "sidebar", "tabs", "interface", "layout"],
        html_content="""
<h2>IDE Panels & Navigation</h2>
<p>Theta-IDE organizes its interface into vertical sidebar tabs. Each tab represents a specialized workstation for your experiments.</p>
<p>Some panels, such as Plots, TensorBoard and Queue, are hidden by default. Turn them on in <i>Settings &rarr; Appearance</i> (see <a href="sidebar_layout">Sidebar &amp; Layout</a>).</p>

<h3>1. Experiment Config (<code>config</code>)</h3>
<p>The primary workspace for configuring and launching experiments:</p>
<ul>
  <li><b>Config Tree:</b> Hierarchical browser over the <code>experiment/</code> config group: groups, their subfolders and experiments. Its toolbar launches, exports and creates experiments (see <a href="managing_experiments">Creating Experiments</a>).</li>
  <li><b>Experiment editor:</b> a form over the YAML. Each editor pane shows its tab bar when two or more files are open in that pane.
    <ul>
      <li><b>Experiment</b>: description, paradigm, environment and the run budget (timesteps or epochs, seed, evaluation, checkpoints). The <b>+</b> beside the heading adds any other setting.</li>
      <li><b>Problems</b> are listed above the form, each with the setting it is about, and that setting's label is coloured. Only settings that Theta or a selected component declares are accepted. You can save a file with problems, but you cannot run it. A field refuses a value the verifier would reject, such as a negative budget, and says why.</li>
      <li><b>Naming a component:</b> a selection is a name (<code>model: basics/dnn</code>) or a mapping whose <code>name</code> is the component; its other keys are that component's settings. Keys such as <code>type</code> do not name a component.</li>
      <li><b>Methods</b>: one card per method, each with its algorithm, model and their parameters, plus optional <b>Shared Parameters</b> for every method.</li>
      <li><b>Add Overrides</b> adds a <b>Data Loaders</b>, <b>Evaluators</b> or <b>Figures and Tables</b> box to choose those components and their parameters, or <b>Checkpoint Settings</b> (the metric the best checkpoint is chosen by, <code>save_top_k</code> and how often to check).</li>
      <li>Opening a folder's <code>_base.yaml</code> edits the <b>Group Defaults</b> the experiments below it inherit.</li>
      <li><b>Inherited Settings</b> lists every value the file gets from its parents and its environment and site profiles, under the config file that sets it. Expand it with the arrow; the <b>+</b> on a row sets that value in this file instead. <i>Settings &rarr; Appearance &rarr; Layout &rarr; Experiment panel defaults</i> can show every resolved default too.</li>
    </ul>
  </li>
  <li><b>Hydra YAML Preview:</b> the composed configuration with syntax highlighting and validation errors. Toggle it from the tree's toolbar.</li>
</ul>

<h3>2. Training Monitor (<code>monitor</code>)</h3>
<p>Live training metrics, diagnostics and system monitoring:</p>
<ul>
  <li>The monitor shows active training. A run that ends while you watch it stays on screen, marked with how it ended, until you pick another run. Completed runs and generated artifacts are available in <b>Results</b>.</li>
  <li><b>Title:</b> the path of the experiment; its methods and seeds are in the run legend. While a run is being tuned, the title also has the method and the sweep or trial shown. Click a part to switch. A training run that goes quiet for two minutes shows when it last reported. Timing and training speed are on each method's Queue card.</li>
  <li><b>Main overview:</b> metric charts, saved-snapshot diagnostics and system monitors share one scrolling page. Optional sections appear when that run produces their data. Sweeps remain available through the method and trial in the title.</li>
  <li><b>Run legend:</b> one line with the name and color of each method. Click a name to hide the method or bring it back. The arrow beside a name lists its seeds, to switch each on or off. At first at most 12 curves are drawn, and at most five seeds of a method: <i>2/8</i> means that two of eight seeds are shown. Methods that do not fit on the line are under its last button. Your choices are kept for each run until you close Theta. A method has the color its recipe gives it (<code>color</code>), or else one worked out from its name.</li>
  <li><b>Charts:</b> a chart for every metric the run logs, in folding sections, one curve per method, trial or seed shown. While a run trains, its charts span its whole step budget (the part not reached yet is shaded), their y-axis only grows (a dashed line marks the highest value so far), and each curve still training has its newest point marked. Hide a chart with the button in its corner, or bring them all back with <b>Show all plots</b>. Hover over a chart to read its values at that step.</li>
  <li><b>Config:</b> the configuration a training process reported. With several processes, a list above it picks which one.</li>
  <li><b>All runs:</b> with more than one run active, this button lists them all, one row each: where it trains, how many of its processes are training, done or waiting, its progress, the time left, the latest score of its best method, and any problem. Click a row to open that run. A cluster run is shown as it was at its last sync.</li>
  <li><b>Warnings:</b> the monitor also warns when a run's own numbers look wrong while it trains: a loss that has grown a hundredfold and stays there, exploration that is gone in the first half of training, or a score that has not improved since training began or fell far below its best and has not recovered. These are hints to look at the run. Nothing is stopped. Each warning also goes to the <a href="ide://console">Console</a> and, with the run's name, to <code>.thetaide/logs/app/desktop-errors.log</code> in the workspace.</li>
  <li><b>Bottom bar:</b> the newest warning or error, with <b>Open log</b>, for ten minutes after it arrives. Otherwise, what the run is waiting for (its place in the queue, the pipeline starting) or, for a cluster run, its state and how long ago it was synced.</li>
  <li><b>System:</b> CPU, memory and GPU memory of the training process (and its child processes) over time, measured inside the training process itself.</li>
</ul>

<h3>3. Job Queue (<code>queue</code>)</h3>
<p>The Queue tab shows cards for processes that are currently training. Each card shows its experiment ID, description, status and elapsed time. Click a card to open that run in the Training Monitor.</p>
<ul>
  <li>Enable <b>Run methods in parallel</b> in Experiment Inputs to give each configured method its own concurrent training process and queue card. Clicking a method card opens the Training Monitor focused on that method.</li>
  <li>Launch the selected experiment with <code>F5</code>, stop the active run with <code>Shift+F5</code>, add an experiment to the queue with <code>Ctrl+Shift+Q</code>, and start or pause the queue with <code>Ctrl+Shift+R</code>. Start a simulated demo with <code>Ctrl+F5</code>.</li>
  <li>Queued jobs are saved under the app data directory, by default <code>.thetaide/logs/history/jobs/jobs.db</code>. The detached runner owns training and resource-based queue admission; closing the desktop does not cancel jobs. Reopen to reconnect, or cancel work explicitly.</li>
</ul>

<h3>4. Embedded Terminal (<code>terminal</code>)</h3>
<p>Built-in interactive terminal running Ghostty's terminal engine (libghostty-vt):</p>
<ul>
  <li>Full shell access with support for zsh, bash, and tmux. Open another shell from <b>+ New shell</b> at the end of the shell list; its arrow chooses a shell. Each shell has its own <b>×</b> close action beside its name.</li>
  <li>Terminal precedence mode: allows tmux prefix keys and terminal hotkeys to pass through uninterrupted.</li>
  <li>Terminal programs can show ThetaIDE system notifications with OSC 9 or OSC 777, including from hidden Theta shells. On macOS, clicking a notification from the local ThetaIDE bundle brings its window forward and gives keyboard focus to the sending shell if it is still open. Allow ThetaIDE notifications when macOS asks. For programs that wrap notifications for tmux, enable tmux's <code>allow-passthrough</code> option. With the <code>on</code> setting, tmux forwards only from panes visible in tmux.</li>
  <li>On macOS, Option acts as Meta, so shortcuts such as <code>Option+.</code> and <code>Option+,</code> reach terminal programs as <code>Alt+.</code> and <code>Alt+,</code>.</li>
  <li><b>Every platform:</b> a pseudo-terminal on macOS and Linux, ConPTY on Windows (via <code>pywinpty</code>, which the <code>gui</code> extra installs there).</li>
  <li><b>Choosing the shell:</b> <i>Settings &rarr; Terminal</i>, or <code>shell</code> under <code>[terminal]</code> in <code>settings.toml</code> (e.g. <code>"pwsh -NoLogo"</code> or <code>"/bin/zsh -l"</code>). Empty picks one: PowerShell 7, then Windows PowerShell, then cmd on Windows; your login shell elsewhere. <code>cwd</code> sets the folder new shells start in. With <code>activate_venv = true</code> the project's <code>venv/</code> comes first on PATH.</li>
  <li><b>Startup command:</b> Enter a command in <i>Settings &rarr; Terminal</i>, or set <code>startup_command</code> under <code>[terminal]</code> in <code>settings.toml</code>. Each new or restarted interactive shell runs it once. For example, <code>tmux attach-session -t my-session</code> attaches to an existing tmux session.</li>
</ul>

<h3>5. Components (<code>components</code>)</h3>
<p>Manage the building blocks experiments are made of:</p>
<ul>
  <li><b>Components Tree &amp; Viewer:</b> Browse component configurations, including agent profiles, environment definitions, model architectures, data loaders, plotters, paradigms and site profiles. Hub-installed components are read-only in the IDE; make a component copy to edit its code and configurations. Components are grouped by package.</li>
  <li><b>Paradigms</b> lists learning paradigm profiles. Defaults for every experiment in the workspace, such as a default site, go in the group defaults of the top <code>experiments</code> folder (<code>experiments/_base.yaml</code>). <b>Targets</b> groups site profiles by where jobs run, and <b>Tuners</b> contains hyperparameter sweeper configs. Open saved workflows in the <b>Workflows</b> panel.</li>
  <li><b>Terminal development:</b> <code>python run_pipeline.py component --help</code> exposes shared headless inspection, model copying, configuration editing/validation, and export. Deep Copy and Copy YAML use the same services as terminal commands. Copying a model creates an independent implementation; copying YAML keeps its implementation shared. Active files remain in the existing research/configuration directories.</li>
  <li>A component's profiles stay inside its package. Uninstalling it removes them from the tree; your own copies and overrides under the workspace's <code>overrides/configs/</code> are kept.</li>
</ul>

<h3>Component Hub (<code>component_hub</code>)</h3>
<p>Open the <a href="ide://component_hub">Component Hub</a> with the globe in the sidebar or the globe button in Components. It lists experiment components: algorithms, models, environments, data loaders, tuners, suites and experiments. App plugins are in <b>Settings → Plugins → Browse plugins on the Hub</b>; both read the same registry. Choose a category from the list on the left to narrow the results. <b>Sites</b> lists site components and scheduler packages. The toolbar above the categories has icons for search, layout, sort and filter, and reloading the registry. The layout icon switches between one column and a grid of up to three columns. Installed components appear by default. Use the filter menu to hide them or show only local components. At the bottom right of each card, use the download icon to install, the trash icon to uninstall, or <b>Update</b> when a newer version is available. Icons at the bottom left open the editor, create an editable copy, open the repository or uninstall a package that has an update available. <b>Contents</b> on a suite or experiment lists the packages it includes, each installable on its own. Uninstall removes the selected managed package and keeps workspace overrides and authored component source.</p>

<h3>6. Results Browser (<code>results</code>)</h3>
<p>Every metric, value and file your runs produced: tick runs to chart every metric they logged, compare them, and open their tables, figures, reports and configs. See <a href="results_browser">Results Browser</a>.</p>

<h3>7. TensorBoard (<code>tensorboard</code>)</h3>
<p>An embedded TensorBoard dashboard for runs logged with <i>Log to TensorBoard</i>, from the TensorBoard package on the Theta Hub. See <a href="tensorboard_tab">TensorBoard Tab</a>.</p>

<h3>8. Console (<code>console</code>)</h3>
<p>Streams the pipeline's output and accepts a few quick commands. See <a href="console_pane">Console</a>.</p>

<h3>9. Discussion (<code>discussion</code>)</h3>
<p>Use the light bulb icon to open Discussion, where you can collect figures and notes about your experiments. Use the filter icon above the file tree to sort items or show and hide LaTeX documents and figures. A check mark next to a file type means it is shown.</p>
<p>When a LaTeX document is open, use the layout button in the Preview toolbar to switch between side-by-side panes for writing and a full-width PDF above the source for reading. Use <b>Show build diagnostics</b> in the same toolbar to see errors, warnings and the raw log.</p>
<p>The <b>Reference</b> box above a figure's parameters lists the papers behind it, with authors, venue, year, DOI and abstract. Several papers fold to their titles: click a title's arrow to show its fields. Its buttons open the PDF or the paper's page and copy BibTeX. A component tied to a paper shows the same box at the top of its page in <b>Components</b>, where you can edit the papers of your own components, and its Hub card has a <b>Reference</b> button.</p>

<h3>Plugin Tabs</h3>
<p>Plugins add their own tabs: <b>Documentation</b> (this tab) ships with the IDE; Hub packages such as <b>arXiv Papers</b> (see <a href="arxiv_papers">arXiv Papers</a>), <b>TensorBoard</b> (above) and <b>Zotero</b> add theirs once installed. Switch any of them on or off in <i>Settings &rarr; Plugins</i>. A plugin for reading and reference can also list its tab as a space in the <b>Knowledge Base</b>.</p>

<h3>Keep several files or articles open</h3>
<p>In <b>Components</b>, <b>Discussion</b>, <b>Project Docs</b> in Knowledge Base, and <b>Documentation</b>, single-click a tree item to show it in the current tab. Double-click it to open a new tab. Selecting an already open item focuses that tab. The strip appears when two or more tabs are open. Use <b>+</b> to open another item, drag tabs to reorder them, or click <b>×</b> to close one. The <i>Close tab</i> shortcut closes the active document in the panel you are using.</p>
""",
    ),
    DocArticle(
        id="learning_paradigms",
        title="Learning Paradigms & Constraints",
        category="Machine Learning",
        summary="The online RL, offline RL, supervised and unsupervised paradigms, and the rules each one enforces.",
        keywords=["paradigms", "online", "offline", "supervised", "unsupervised", "autoencoder", "ppo", "cql", "iql",
                  "sac", "dataset"],
        html_content="""
<h2>Learning Paradigms</h2>
<p>Theta-IDE strictly validates experiment compatibility using declared <b>paradigms</b>. Every experiment declares <code>paradigm: &lt;name&gt;</code>, which configures the training driver, callbacks, and validation rules.</p>

<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>Paradigm</th>
    <th>Allowed Agents / Models</th>
    <th>Evaluation Mechanism</th>
    <th>Key Constraints</th>
  </tr>
  <tr>
    <td><b><code>online_rl</code></b></td>
    <td>Online RL algorithms (e.g. <code>sb3/ppo</code>, <code>sb3/a2c</code>, <code>sb3/dqn</code>, <code>sb3/sac</code>)</td>
    <td>Fixed-episode live simulator rollouts via <code>EnvironmentEvaluatorCallback</code></td>
    <td>Needs an environment; budget in <code>total_timesteps</code>; can write transition datasets</td>
  </tr>
  <tr>
    <td><b><code>offline_rl</code></b></td>
    <td>Offline RL algorithms (e.g. <code>d3rlpy/cql</code>, <code>d3rlpy/iql</code>, <code>d3rlpy/bc</code>, <code>d3rlpy/td3_bc</code>)</td>
    <td>Training losses from the dataset; with an environment and <code>eval_episodes</code>, simulator evaluation every <code>eval_freq_steps</code> transitions</td>
    <td>Requires a static transition dataset (<code>dataset_path</code>); budget in epochs, or <code>n_steps</code> for d3rlpy</td>
  </tr>
  <tr>
    <td><b><code>supervised</code></b></td>
    <td>Predictive models only (default <code>mlp_classifier</code>)</td>
    <td>Classification metrics on held-out splits; early stopping and best checkpoint</td>
    <td>Algorithms forbidden; labeled static data; budget in epochs</td>
  </tr>
  <tr>
    <td><b><code>unsupervised</code></b></td>
    <td>Representation models only (default <code>dense_autoencoder</code>)</td>
    <td>Reconstruction loss (<code>val/loss</code>)</td>
    <td>Algorithms forbidden; unlabeled static data; budget in epochs</td>
  </tr>
</table>
<p>The rules live in the <code>paradigms/&lt;name&gt;.yaml</code> profiles (override one by saving a copy in the workspace's <code>overrides/configs/paradigms/</code>): what each method needs, the training budget, the default data module and callbacks, and the constraints the pre-flight check enforces before a run starts.</p>

<h3>Transition Datasets</h3>
<p>Online and offline RL exchange experience as <code>theta.transitions/v1</code> datasets. An online run writes its training experience when the experiment sets <code>save_dataset: true</code> and its algorithm declares the format; the dataset lives in the run's own <code>dataset/</code> folder beside its checkpoints, so the run implies its address. An offline method reads one through <code>dataset_path</code>.</p>
<p>A dataset is a folder of <code>.npz</code> chunks with a <code>manifest.json</code> written last. A folder without its manifest is incomplete and is never read. Each transition holds:</p>
<pre><code>obs          # observation before the action
action       # the action the environment received
reward       # scalar reward
next_obs     # observation after the action, before any automatic reset
terminated   # the environment reached a terminal state
truncated    # a time limit, or the producer stopped recording mid-episode
timestep     # the producer's transition index when the step happened</code></pre>
<p>Episodes are stored contiguously. The manifest records the environment (<code>env_id</code>), observation and action shapes, the producing run and the transition count. Selecting <code>timestep &lt; n</code> gives exactly what the producer had experienced after <code>n</code> transitions; an episode cut there ends in a truncation.</p>
""",
    ),
    DocArticle(
        id="blendrl_hybrid",
        title="BlendRL: Authoring a Composite Model Plugin",
        category="Machine Learning",
        summary="A current, code-oriented example of registering a model plugin that composes neural and symbolic child models.",
        keywords=["blendrl", "symbolic", "nsfr", "neumann", "neural", "prolog", "logic", "hybrid", "plugin", "component"],
        html_content="""
<h2>BlendRL: Authoring a Composite Model Plugin</h2>
<p>Use BlendRL as an example of a model component that owns its own composition. The model registry constructs one registered model class and passes its configuration to that class. It does not infer child-model slots from keys such as <code>neural</code> or <code>symbolic</code>. The parent plugin decides what those keys mean and builds each child itself.</p>

<table class="callout" width="100%" border="1" cellpadding="12" cellspacing="0">
  <tr><td><p><b>Status:</b> This is an authoring example, not a claim that a BlendRL implementation ships with a fresh checkout. Start with <b>File &rarr; Scaffold New Component Plugin</b> and choose <code>model</code>, or use the scaffold below as a template for your own registered components.</p></td></tr>
</table>

<h3>1. Let the parent model own composition</h3>
<p>A parent model can construct child models with <code>build_model()</code>. Each child must be registered in the model registry and return scores with a shape and meaning the parent can combine. Assign child <code>nn.Module</code>s as attributes so PyTorch includes their parameters in the parent model.</p>
<pre><code>import torch
import torch.nn as nn

from src.app.api.models import build_model, register_model


@register_model("blendrl")
class BlendRLModel(nn.Module):
    def __init__(
        self,
        obs_dim: int = 4,
        n_actions: int = 2,
        neural: dict | str = "basics/dnn",
        symbolic: dict | str = "my_logic_head",
        blend_alpha: float = 0.25,
        env=None,
        device="cpu",
        **kwargs,
    ):
        super().__init__()
        self.neural = build_model(
            neural, env=env, device=device, obs_dim=obs_dim, n_actions=n_actions
        )
        self.symbolic = build_model(
            symbolic, env=env, device=device, obs_dim=obs_dim, n_actions=n_actions
        )
        self.blend_alpha = float(blend_alpha)
        if not 0.0 &lt;= self.blend_alpha &lt;= 1.0:
            raise ValueError("blend_alpha must be between 0 and 1")

    def forward(self, obs: torch.Tensor, **kwargs) -&gt; torch.Tensor:
        neural_scores = self.neural(obs, **kwargs)
        symbolic_scores = self.symbolic(obs, **kwargs)
        if neural_scores.shape != symbolic_scores.shape:
            raise ValueError("neural and symbolic model outputs must have the same shape")
        return torch.lerp(neural_scores, symbolic_scores, self.blend_alpha)</code></pre>
<p>This example treats the child outputs as compatible scores for illustration. A real logic branch must implement the domain's grounding and reasoning, and the selected training algorithm must accept the parent's output. If it needs extra inputs, define and wire those through the relevant agent, data module, or environment component; arbitrary dataset fields are not passed to a model automatically.</p>

<h3>2. Configure the component</h3>
<p>The scaffold creates the model package, a default profile under the package's <code>configs/model/</code>, and a <code>.theta_component.json</code> manifest. Add nested child settings to the model's configuration and parameter schema:</p>
<pre><code># profile model/blendrl.yaml
architecture: blendrl
blend_alpha: 0.25
blend_function: softmax
blender:
  mode: neural
  model:
    name: basics/dnn
    hidden_sizes: [64, 64]
neural:
  name: basics/dnn
  hidden_sizes: [128, 128]
symbolic:
  name: my_logic_head
  rules: default</code></pre>
<p>Declare each child-model slot in the parent model's <code>parameter_schema</code> with <code>"x-theta-domain": "model"</code>. This makes the experiment editor show a model dropdown for the slot; after a model is selected, its declared parameters appear under the slot and can be added individually.</p>
<pre><code>"parameter_schema": {
  "type": "object",
  "properties": {
    "neural": {"type": "object", "x-theta-domain": "model"},
    "symbolic": {"type": "object", "x-theta-domain": "model"},
    "blender": {
      "type": "object",
      "required": ["mode", "model"],
      "properties": {
        "mode": {"type": "string", "enum": ["logic", "neural"]},
        "model": {"type": "object", "x-theta-domain": "model"}
      }
    },
    "blend_function": {"type": "string", "enum": ["softmax", "gumbel_softmax"]},
    "blend_alpha": {"type": "number", "default": 0.25}
  }
}</code></pre>

<h3>3. Use it from an experiment</h3>
<p>A method can select the parent model and provide its nested settings. These values reach the registered <code>BlendRLModel</code> constructor; the parent then resolves the child models:</p>
<pre><code>methods:
  dqn_blendrl:
    agent: sb3/dqn
    model:
      name: blendrl
      blend_alpha: 0.25
      neural:
        name: basics/dnn
        hidden_sizes: [128, 128]
      blender:
        mode: neural
        model:
          name: basics/dnn
          hidden_sizes: [64, 64]
      blend_function: softmax
      symbolic:
        name: my_logic_head
        rules: default</code></pre>

<h3>4. Check and package your plugin</h3>
<ol>
  <li>Confirm the package imports the module that contains <code>@register_model("blendrl")</code>; use <b>File &rarr; Reload Component Code</b> while developing.</li>
  <li>Install/register the child model components and confirm both child outputs satisfy the contract expected by the parent and chosen agent.</li>
  <li>Compose an experiment with <code>dry_run=true</code> before launching training.</li>
  <li>Include the model package, its config, manifest, dependencies, and any child components in the Theta Hub archive.</li>
</ol>
<p>The same pattern works for ensembles, multi-branch networks, and learned-plus-rule systems: the parent model defines the composition, validates its configuration, and returns the output expected by its consumer.</p>
""",
    ),
    DocArticle(
        id="hotkeys",
        title="Keyboard Shortcuts & Leader Chords",
        category="Workflow & Tools",
        summary="Complete reference for tmux-style leader key navigation and quick action hotkeys.",
        keywords=["hotkeys", "shortcuts", "leader", "tmux", "keyboard", "navigation", "launcher", "rofi", "palette"],
        html_content="""
<h2>Keyboard Shortcuts & Leader Navigation</h2>
<p>Theta-IDE features a high-efficiency <b>Leader key system</b> inspired by tmux and Vim. You can navigate between any panel instantly without taking your hands off the keyboard.</p>

<h3>The Launcher</h3>
<p>Press <code>Ctrl+Space</code> to open the launcher, a rofi-style search over every panel, plugin, settings page and menu command. Type part of a name (letters in order are enough: <code>tb</code> finds TensorBoard, <code>tr q</code> finds <i>Start or pause queue</i>), move with the arrow keys, <code>Tab</code>, <code>Ctrl+N</code>/<code>Ctrl+P</code> or <code>Ctrl+J</code>/<code>Ctrl+K</code>, and press <code>Enter</code> to open. <code>Esc</code>, a click outside or <code>Ctrl+Space</code> again closes it.</p>
<ul>
  <li>With nothing typed, what you opened most recently comes first.</li>
  <li>Opening a panel that is hidden in the sidebar shows it again. Plugins that are switched off are listed as <i>Turn on &hellip;</i>.</li>
  <li>Each row shows its shortcut, so the launcher also teaches the faster keys.</li>
  <li>Rebind it in <i>Settings &rarr; Hotkeys &rarr; Application Menu Shortcuts</i> (<code>open_launcher</code> under <code>[shortcuts]</code>).</li>
</ul>

<h3>Show Shortcuts on Screen</h3>
<p>Press <code>Action + ?</code> to see what the keyboard can reach from where you are. For a moment, a badge points each shortcut at its sidebar panel or button, and a card lists the shortcuts that have no button on the current screen.</p>
<ul>
  <li>Shortcuts work while the badges are showing. The Action key is already pressed for you, so <code>3</code> alone opens the pane on <code>Action + 3</code>.</li>
  <li><code>Esc</code>, a click or any other key closes it.</li>
  <li>In the Terminal, where <code>Action</code> goes to the shell, press the Terminal action key and then <code>?</code>, press <code>Shift+F1</code>, or choose <i>Help &rarr; Show Keyboard Shortcuts</i>.</li>
  <li>Badges show your own bindings. Rebind both shortcuts in <i>Settings &rarr; Hotkeys</i>.</li>
</ul>

<h3>The Action Key (Leader)</h3>
<p>The default is physical <code>Control+B</code>. To change it, select <b>Leader key</b> in
<i>Settings &rarr; Hotkeys</i> and press a key or combination. A modifier such as Control can
be bound by pressing and releasing it on its own. Click away to cancel recording.</p>
<p>On macOS, the Action key setting uses physical key names. <code>ctrl+b</code> means Control+B and
<code>cmd+b</code> means Command+B. The Application Menu Shortcuts fields show the keys to press on your keyboard.</p>
<p>Supports two operational modes:</p>
<ul>
  <li><b>Leader (Modal):</b> Tap the Action key, release it, and press a digit within 1.5 seconds.</li>
  <li><b>Chorded:</b> Hold the Action key and tap a digit simultaneously.</li>
</ul>
<p>After you press Action, its pane shortcut takes priority if the next key also matches an application menu shortcut.</p>
<p>To open a pane by tapping Action twice, go to <b>Settings &rarr; Hotkeys &rarr; Pane shortcuts</b>,
select the pane's shortcut field, and press your Action key once to record <code>Action + Action</code>.
The second tap must be within the leader timeout. With <b>Terminal takes precedence</b> enabled, Action presses
go to the shell while the Terminal has focus.</p>
<p>The Terminal has an action key of its own, <code>Command+Control+B</code> by default (<code>Meta+Ctrl+B</code> on Windows and Linux), which the shell never receives.
Use it there in place of Action: press it, then <code>3</code>, to open the Training Monitor. Change it in <b>Settings &rarr; Hotkeys &rarr; Terminal action key</b>.</p>
<p><code>Action + ;</code> returns to the last active pane, including panes opened from the sidebar or a menu.
Rebind it under <b>Settings &rarr; Hotkeys &rarr; Pane shortcuts &rarr; Previous pane</b>.
Enable <b>Repeat shortcut to return to previous pane</b> in the same section to go back by pressing
the current pane's shortcut again. The repeat setting is off by default.</p>

<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>Shortcut</th>
    <th>Target Pane / Action</th>
  </tr>
  <tr>
    <td><code>Action + 0</code></td>
    <td>Settings & Preferences</td>
  </tr>
  <tr>
    <td><code>Action + 1</code></td>
    <td>Components</td>
  </tr>
  <tr>
    <td><code>Action + 2</code></td>
    <td>Experiment Configuration (Editor)</td>
  </tr>
  <tr>
    <td><code>Action + 3</code></td>
    <td>Training Monitor & Curves</td>
  </tr>
  <tr>
    <td><code>Action + 4</code></td>
    <td>Results Browser</td>
  </tr>
  <tr>
    <td><code>Action + 7</code></td>
    <td>Interactive Terminal</td>
  </tr>
  <tr>
    <td><code>Action + 8</code></td>
    <td>System Console Log</td>
  </tr>
  <tr>
    <td><code>Action + ;</code></td>
    <td>Previous pane</td>
  </tr>
  <tr>
    <td><code>Action + ?</code></td>
    <td>Show the shortcuts on the current screen</td>
  </tr>
</table>
<p>Plugins bind keys for their own panels; the TensorBoard plugin uses <code>Action + 6</code>. Change a plugin's key with <code>[shortcuts] &lt;command id&gt;</code> in <code>settings.toml</code>, for example <code>tensorboard.open</code>; an empty value turns it off.</p>


<h3>Menu Shortcuts</h3>
<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>Shortcut</th>
    <th>Action</th>
  </tr>
  <tr><td><code>F1</code></td><td>Help &rarr; Documentation: open these docs</td></tr>
  <tr><td><code>Ctrl+Space</code></td><td>View &rarr; Open launcher</td></tr>
  <tr><td><code>Ctrl+N</code></td><td>File &rarr; New experiment</td></tr>
  <tr><td><code>Ctrl+Shift+P</code></td><td>File &rarr; Scaffold New Component Plugin</td></tr>
  <tr><td><code>Ctrl+Alt+R</code></td><td>File &rarr; Reload Component Code</td></tr>
  <tr><td><code>Ctrl+S</code></td><td>File &rarr; Save configuration</td></tr>
  <tr><td><code>Ctrl+Shift+S</code></td><td>File &rarr; Export draft YAML</td></tr>
  <tr><td><code>Ctrl+W</code></td><td>File &rarr; Close tab</td></tr>
  <tr><td><code>Ctrl+Q</code></td><td>File &rarr; Quit</td></tr>
  <tr><td><code>Ctrl++</code> / <code>Ctrl+-</code> / <code>Ctrl+0</code></td><td>View &rarr; Zoom In / Zoom Out / Reset Zoom</td></tr>
</table>

<h3>Training Shortcuts</h3>
<p>These work anywhere in the window; their buttons are in the <a href="ide://queue">Queue</a> tab.</p>
<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>Shortcut</th>
    <th>Action</th>
  </tr>
  <tr><td><code>F5</code></td><td>Launch now: train the open experiment</td></tr>
  <tr><td><code>Shift+F5</code></td><td>Stop the active run</td></tr>
  <tr><td><code>Ctrl+F5</code></td><td>Start simulated demo (no training environment needed)</td></tr>
  <tr><td><code>Ctrl+Shift+Q</code></td><td>Add to queue</td></tr>
  <tr><td><code>Ctrl+Shift+R</code></td><td>Start or pause queue</td></tr>
</table>

<h3>Changing Shortcuts</h3>
<ul>
  <li>Rebind menu and training shortcuts in <i>Settings &rarr; Hotkeys &rarr; Application Menu Shortcuts</i>, or under <code>[shortcuts]</code> in <code>settings.toml</code> (for example <code>launch_training = "F6"</code>). The Hotkeys page warns when two actions share a shortcut, and <b>Restore default menu shortcuts</b> undoes your changes.</li>
  <li>Change the Action key, leader timeout and digit-to-pane mapping under <code>[hotkeys]</code>.</li>
</ul>

<h3>Reloading the App (Developers)</h3>
<p><code>Ctrl+R</code> is not an in-app shortcut. Pressed in the <b>terminal that launched Theta-IDE</b>, it restarts the app with your latest code changes. See <a href="launching">Installing &amp; Launching</a>.</p>
""",
    ),
    DocArticle(
        id="config_system",
        title="3-Tier Hierarchical Configuration",
        category="Getting Started",
        summary="How Hydra configuration files are structured across Tier 1 (Defaults), Tier 2 (Universal), and Tier 3 (Methods).",
        keywords=["config", "hydra", "tier", "yaml", "methods", "params", "hyperparameters"],
        html_content=r"""
<h2>3-Tier Hierarchical Configuration</h2>
<p>Configurations in Theta-IDE use a strict 3-tier hierarchy that eliminates parameter duplication while allowing granular per-method overrides.</p>

<h3>Tier 1: Defaults & Base Profiles</h3>
<p>Provided by each installed package as the profiles <code>agent/&lt;package&gt;/&lt;algo&gt;.yaml</code> and <code>model/&lt;package&gt;/&lt;arch&gt;.yaml</code> (for example <code>agent/sb3/ppo.yaml</code> and <code>model/basics/dnn.yaml</code>). They are read from the package. To change one, open it in Components and choose <b>Edit your version</b>: Theta copies it to the workspace's <code>overrides/configs/</code> at the same path, uses your copy from then on, and keeps it when the component updates. These define the baseline algorithm and model parameters (e.g. default batch size, discount factor \(\gamma\), network layer dimensions). Experiments refer to them by that path: <code>agent: sb3/ppo</code>, <code>model: basics/dnn</code>.</p>
<p>Group defaults sit between Tier 1 and the experiment: the <code>_base.yaml</code> of each folder from <code>experiment/</code> down to the experiment's own, nearest last. They set the paradigm, environment and anything the experiments share. Next come the experiments a file names in its <code>defaults</code> (their own settings only), then the file itself.</p>

<h3>Tier 2: Universal Experiment Parameters (<code>methods.params</code>)</h3>
<p>Universal scalars and hyperparameters applied across all methods in a single experiment. The experiment editor shows them as <b>Shared Parameters</b> in the Methods box:</p>
<pre><code>methods:
  params:
    epochs: 25
    gamma: 0.99
    lr: 3e-4</code></pre>

<h3>Tier 3: Method-Level Declarations</h3>
<p>Specific methods declared for execution inherit from Tier 1 and Tier 2, specifying only their differences:</p>
<pre><code>methods:
  ppo_dnn:
    agent: sb3/ppo
    model: basics/dnn
  ppo_tuned:
    agent: sb3/ppo
    model: basics/dueling_resnet
    lr: 1e-4
  blendrl_hybrid:
    agent: sb3/ppo
    model:
      name: blendrl
      blend_alpha: 0.25
      neural:
        name: basics/dnn
        hidden_sizes: [128, 128]
      symbolic:
        name: my_logic_head
        rules: default</code></pre>

<h3>Environment Keys</h3>
<p>Environment profiles (<code>env/&lt;package&gt;/&lt;name&gt;.yaml</code>, e.g. <code>env/gym_classic_control/cartpole.yaml</code>) define operational metadata declaratively. A group's <code>_base.yaml</code> picks one with <code>- override /env: gym_classic_control/cartpole</code>.</p>
<ul>
  <li><code>monitor_metric: "eval/reward" | "val/loss"</code> &mdash; metric that ranks checkpoints (tuning uses <code>tuning.metric</code>)</li>
  <li><code>preprocess_on_load: true | false</code> &mdash; whether dataset requires offline conversion</li>
  <li>Figures and tables are selected in the experiment configuration.</li>
  <li>Simulator settings such as <code>env_id</code>, <code>num_envs</code> and <code>num_steps</code></li>
</ul>
<p>Profiles do not say which paradigms may use them. Each component declares its compatibility once, as <code>requires</code> rules in its package manifest (for example <code>{"level": "block", "config": "paradigm", "in": ["online_rl"]}</code>); forms hide blocked choices and validation reports them.</p>
""",
    ),
    DocArticle(
        id="cluster_slurm",
        title="Cluster Execution & Slurm Runner",
        category="Workflow & Tools",
        summary="How to submit jobs to HPC clusters using Slurm site profiles, resource limits, and email notifications.",
        keywords=["slurm", "cluster", "hpc", "site", "sbatch", "gpu"],
        html_content="""
<h2>Cluster & Slurm Execution</h2>
<p>Theta-IDE supports seamless transitions between local testing and cluster-scale execution via Slurm.</p>

<h3>Site Profiles (<code>site</code>)</h3>
<ul>
  <li><code>site=local/default</code> (default): Interactive local execution inside subprocesses.</li>
  <li><code>site=SITE/VARIANT</code>: a cluster package, for example <code>site=cluster/cpu</code> or <code>site=cluster/gpu</code>. Install one that someone shared, or create one with <code>theta site configure SITE --scheduler slurm --host ADDRESS --remote-root PATH</code>, then edit its profiles in Components.</li>
  <li><b>Your settings</b> (<code>_user.yaml</code>): your username, key, folder on the cluster and sync choices, set with <code>theta site configure SITE --user NAME --remote-root PATH</code>. They stay in your workspace when you export the cluster package. Set <code>sync.clean: false</code> there to keep finished runs on the cluster after a sync.</li>
</ul>
<p>Every non-local site profile names its scheduler with <code>site.scheduler</code>. Slurm submission needs the Slurm scheduler component from Components → Hub; it ships no site profiles. The Slurm scheduler reads <code>consolidate</code>: add <code>++consolidate=true</code> to put every method into one allocation.</p>

<p>Run uploads the experiment's bundle before opening the cluster terminal: the application, the packages and configuration that experiment selects, and nothing else. Results, datasets and other experiments stay on your machine. From a terminal, <code>run_pipeline.py site push SITE EXPERIMENT</code> does the same and prints a command to run on the cluster. That command submits what you pushed, even if another push came later, and works for 7 days.</p>

<h3>Configuring Cluster Resources</h3>
<p>The site's scheduler declares what an experiment may ask for; with the Slurm scheduler, specify compute requirements in your experiment YAML:</p>
<pre><code>resources:
  time: "04:00:00"   # Wall clock limit (hh:mm:ss)
  gpus: 1            # Number of GPU accelerators
  cores: 16          # CPU cores allocated
  memory: "32G"      # RAM allocation</code></pre>
<p>Priority order: command line &gt; experiment YAML &gt; group defaults &gt; the site profile's <code>resources</code> &gt; the scheduler's own defaults. A top-level <code>partition</code> is not read; use <code>resources.partition</code>.</p>

<h3>Notifications</h3>
<ul>
  <li><b>Email notifications:</b> set <code>mail_user</code> in the site profile to get mail when a job ends or fails (<code>mail_type</code> changes which events).</li>
</ul>
<p>Runs that finish on the cluster land in the same <code>data/results/</code> folders, so once they are synced back the <a href="ide://results">Results</a> browser lists them alongside local runs.</p>
""",
    ),
    DocArticle(
        id="plugins_guide",
        title="Core Plugins & Community Extensions",
        category="Extensibility",
        summary="Guide to creating and managing plugins: Core vs Community plugins, lifecycle hooks, and the Plugin Context API.",
        keywords=["plugins", "extensions", "core", "community", "lifecycle", "api", "hub"],
        html_content="""
<h2>Plugin Architecture & Extensibility</h2>
<p>Theta-IDE features a modular plugin architecture modeled on Obsidian's core/community plugin design.</p>

<h3>Core Plugins vs. Community Plugins</h3>
<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>Aspect</th>
    <th>Core Plugins (e.g. Documentation)</th>
    <th>Community Plugins</th>
  </tr>
  <tr>
    <td><b>Origin</b></td>
    <td>Shipped natively with Theta-IDE source repository (<code>src/plugins/app/bundled/</code>)</td>
    <td>Installed from Theta Hub into <code>src/plugins/app/installed/</code></td>
  </tr>
  <tr>
    <td><b>Uninstallable</b></td>
    <td><b>No</b> &mdash; core features cannot be deleted from the filesystem</td>
    <td><b>Yes</b> &mdash; can be uninstalled and removed via trash button</td>
  </tr>
  <tr>
    <td><b>System Impact</b></td>
    <td><b>Zero impact when toggled off</b> &mdash; all panes, listeners, and widgets are cleanly unmounted</td>
    <td>Zero impact when toggled off</td>
  </tr>
  <tr>
    <td><b>Settings Location</b></td>
    <td colspan="2"><i>Settings &rarr; Plugins</i></td>
  </tr>
</table>

<h3>Plugin Structure</h3>
<p>Every plugin requires a directory containing:</p>
<ol>
  <li><code>plugin.json</code>: Metadata manifest (<code>id</code>, <code>name</code>, <code>description</code>, <code>version</code>, <code>author</code>, <code>icon</code>, <code>entry_point</code>, <code>sdk</code>, <code>default_enabled</code>, and <code>core</code> for built-ins). <code>dependencies</code> lists the pip packages it needs; Theta-IDE reports any that are missing instead of failing to load.</li>
  <li><code>__init__.py</code>: Exports a class subclassing <code>Plugin</code>.</li>
</ol>
<p>Import host functionality only from the Theta SDK, <code>src.app.api</code>: <code>src.app.api.desktop</code> provides <code>Plugin</code>, <code>PluginManifest</code>, <code>PluginContext</code> and the shared widgets, and the headless modules (<code>workspace</code>, <code>config</code>, <code>execution</code>, <code>tuning</code>, <code>sites</code>, <code>errors</code>) cover everything else. Other <code>src.app</code> and <code>frontend</code> modules are private and may change. Declare the SDK range you wrote against in <code>plugin.json</code>, for example <code>"sdk": "&gt;=3.0,&lt;4"</code>; Theta refuses to activate a plugin that declares no range or one it cannot satisfy.</p>

<h3>The Plugin Context</h3>
<p><code>activate()</code> receives a <code>PluginContext</code>, the plugin's whole interface to the IDE:</p>
<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>Method</th>
    <th>Use</th>
  </tr>
  <tr><td><code>add_sidebar_tab</code> / <code>remove_sidebar_tab</code> / <code>select_sidebar_tab</code></td><td>Contribute a sidebar panel, and show it</td></tr>
  <tr><td><code>register_command</code> / <code>unregister_command</code></td><td>Add a command to the launcher (<code>Ctrl+Space</code>)</td></tr>
  <tr><td><code>contribute_to_slot</code> / <code>remove_from_slot</code></td><td>Put a button or widget into a named UI extension slot</td></tr>
  <tr><td><code>get_setting</code> / <code>set_setting</code></td><td>Read and write values kept for this plugin</td></tr>
  <tr><td><code>spawn_process</code> / <code>track_process</code></td><td>Run a child process that is stopped when the plugin is switched off or the IDE closes</td></tr>
  <tr><td><code>get_current_experiment</code>, <code>get_active_config_path</code>, <code>add_experiment_change_listener</code></td><td>Follow the experiment open in the Experiment tab</td></tr>
  <tr><td><code>open_settings</code>, <code>open_component_hub</code>, <code>log</code>, <code>show_status_message</code></td><td>Open IDE pages and report to the user</td></tr>
  <tr><td><code>workspace_paths</code>, <code>get_workspace_dir</code>, <code>get_data_dir</code></td><td>The selected workspace and the IDE's state folder (<code>.thetaide/</code> unless <code>--data-dir</code> moved it)</td></tr>
  <tr><td><code>register_editor</code> / <code>unregister_editor</code>, <code>activated_explicitly</code></td><td>Offer a text editor for host file actions; select it as default only when the user just enabled the plugin</td></tr>
  <tr><td><code>editor_preference</code> / <code>set_editor_preference</code>, <code>ui_zoom</code>, <code>add_appearance_listener</code></td><td>Follow the user's editor, zoom and theme settings</td></tr>
  <tr><td><code>config_catalog</code>, <code>notify_config_files_changed</code>, <code>is_managed_file</code></td><td>Read the parsed configuration catalog, report edited config files, and avoid editing installed package files</td></tr>
  <tr><td><code>hub_components</code>, <code>add_hub_index_listener</code></td><td>Read the Component Hub index and follow its updates</td></tr>
  <tr><td><code>parent_widget</code>, <code>tree_toolbar_store</code>, <code>mark_startup</code></td><td>Parent dialogs, persist shared tree toolbars and record startup-trace events</td></tr>
</table>
<p>Whatever a plugin registers through the context is cleaned up when it is switched off.</p>

<h3>Telemetry Sinks</h3>
<p>A run always writes <code>metrics.csv</code> and the live feed. A package sends a run's records anywhere else with a <code>telemetry_sink</code> capability; every runner delivers to it, whatever engine trains. Its entry point is <code>create_sink(settings, context)</code> and returns an object with <code>start</code>, <code>write</code> and <code>finish</code>, each receiving one telemetry record. <code>context</code> (<code>src.app.api.telemetry.SinkContext</code>) names the run: its version folder, the results folder, group, experiment, method, seed, sweep trial and resolved configuration.</p>
<pre><code>{"id": "wandb", "kind": "telemetry_sink", "entry_point": "sink.py:create_sink",
 "label": "Log to Weights &amp; Biases"}</code></pre>
<p>Turn a sink on in an experiment as a named instance under <code>telemetry.sinks</code>, for example <code>telemetry.sinks.wandb.project: offline-rl</code>. Theta reads <code>component</code> (which sink; the instance name by default) and <code>enabled</code>; every other key is passed to the sink as given. In the experiment form, <b>Add Overrides &rarr; Destinations</b> adds a box whose <b>+</b> lists the installed sinks; each instance has an on switch and its settings. A sink may declare a <code>parameter_schema</code> on its capability so the box shows its settings with their types and defaults. A sink that fails is reported once and left out; training goes on.</p>

<h3>Plugin Lifecycle Hooks</h3>
<pre><code>from src.app.api.desktop import Plugin, PluginContext, PluginManifest

class MyPlugin(Plugin):
    def activate(self, context: PluginContext) -> None:
        # Called when the plugin is enabled
        self.context = context
        self.widget = MyCustomWidget()
        context.add_sidebar_tab(
            tab_id="my_plugin",
            widget=self.widget,
            title="My Extension",
            icon_name="my_icon",
            short_label="Extension"
        )

    def deactivate(self) -> None:
        # Called when toggled off or during IDE shutdown
        # Must clean up all widgets and event listeners
        if self.context:
            self.context.remove_sidebar_tab("my_plugin")
            self.widget.deleteLater()
            self.widget = None
            self.context = None</code></pre>
""",
    ),
    DocArticle(
        id="authoring_plugins",
        title="Authoring Guide: All Component & Plugin Types",
        category="Extensibility",
        summary="Comprehensive developer guide for authoring, registering, and packaging UI Plugins, RL Methods, Models, Environments, and Experiment Recipes.",
        keywords=[
            "authoring", "developer", "plugin", "method", "model", "env", "experiment",
            "component", "hub", "packaging", "protocols", "register_agent", "register_model"
        ],
        html_content="""
<h2>Authoring Guide: All Component & Plugin Types</h2>
<p>Theta-IDE features a modular architecture where nearly every capability &mdash; from UI tabs to RL training algorithms, neural-symbolic models, and benchmark environments &mdash; can be developed, tested, and distributed as an installable component plugin via the <b>Theta Hub</b>.</p>

<h3>Local development through the GUI or terminal</h3>
<p>Hub originals are read-only. Use <b>Edit</b> to inspect them, or <b>Deep Copy</b> to create an independent editable model. Supported copies get a new runtime identity, profiles and parent provenance; shared child components stay shared. Independent copying currently supports directory-based models with safely transformable registrations/imports. <b>Copy YAML</b> creates an editable profile that continues to use shared code.</p>
<pre><code>python run_pipeline.py component inspect blendrl
python run_pipeline.py component copy blendrl my_blendrl
python run_pipeline.py component inspect my_blendrl
python run_pipeline.py component config --help</code></pre>
<p>Use profile paths returned by inspection with <code>component config show</code>, <code>set</code>, <code>copy</code> and <code>validate</code>. To check a configured experiment, use <code>component validate-experiment &lt;group&gt;/&lt;experiment&gt;</code>; it performs preflight and reports effective method model sources without starting training. Static validation is not a forward-pass or shape guarantee.</p>
<p>GUI and terminal share headless component services in <code>src/app/components/</code>. Authored code lives in the workspace; managed code lives in <code>src/plugins/components/installed</code>; your experiments live in the workspace's <code>experiments/</code> and your versions of installed settings in its <code>overrides/configs/</code>, while package profiles are read from their package. Retained packages under <code>.thetaide/archive/components/packages/</code> are snapshots; generated context is refreshed under <code>.thetaide/archive/components/context/&lt;id&gt;.md</code>. Managed uninstall leaves the workspace's <code>experiments/</code> and <code>overrides/</code> untouched and never removes authored source.</p>

<h3>A package in a repository of its own</h3>
<p>A package can live in any folder, such as its own Git repository. Scaffold it there, link it into a workspace to run it, check it as the installer would, and export an archive to release it:</p>
<pre><code>theta component new telemetry_sink relay --path ~/code/theta-relay/relay
theta component new plugin relay --path ~/code/theta-relay/relay   # adds a panel to the same package
theta component link ~/code/theta-relay/relay                     # from inside a workspace
theta component check ~/code/theta-relay/relay                    # exit status 1 on problems
theta component export relay --out dist/relay-0.1.0.zip</code></pre>
<p>Theta reads a linked package live from its folder, like a package authored in the workspace, and records the link in the workspace's <code>.thetaide/linked_packages.json</code>. <code>theta component unlink relay</code> removes the link and leaves the folder alone. Discovery does not follow a symlinked package folder; <code>theta component list</code> reports one on stderr and suggests linking it. <b>File &rarr; Scaffold New Component Plugin&hellip;</b> offers the same sink and panel scaffolds inside the workspace.</p>

<table class="callout" width="100%" border="1" cellpadding="12" cellspacing="0">
  <tr><td><p><b>Component Kinds:</b> Every Theta Hub component declares a <code>kind</code>, which decides how Theta uses it. The Hub installs every research component into <code>src/plugins/components/installed/&lt;id&gt;/</code> and every app plugin into <code>src/plugins/app/installed/&lt;id&gt;/</code>. A component's configs go in a folder named after its package, so experiments refer to them as <code>&lt;package&gt;/&lt;name&gt;</code> (e.g. <code>sb3/ppo</code>).</p></td></tr>
</table>

<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>Kind</th>
    <th>Where you author it</th>
    <th>Config profiles</th>
    <th>Registration</th>
  </tr>
  <tr>
    <td><b><code>plugin</code></b></td>
    <td><code>src/plugins/app/installed/&lt;id&gt;/</code></td>
    <td>N/A (Managed by settings)</td>
    <td><code>PluginManager</code> scans <code>plugin.json</code></td>
  </tr>
  <tr>
    <td><b><code>method</code></b> (or <code>algorithm</code>)</td>
    <td><code>algorithms/&lt;id&gt;/</code></td>
    <td><code>agent/&lt;package&gt;/</code></td>
    <td><code>@register_agent("&lt;prefix&gt;")</code> from <code>src.app.api.agents</code></td>
  </tr>
  <tr>
    <td><b><code>model</code></b></td>
    <td><code>models/&lt;id&gt;/</code></td>
    <td><code>model/&lt;package&gt;/</code></td>
    <td><code>@register_model("&lt;name&gt;")</code> from <code>src.app.api.models</code></td>
  </tr>
  <tr>
    <td><b><code>env</code></b></td>
    <td><code>environments/&lt;id&gt;/</code></td>
    <td><code>env/&lt;package&gt;/</code></td>
    <td><code>VectorizedBaseEnv.from_name()</code> factory</td>
  </tr>
  <tr>
    <td><b><code>data</code></b>, <b><code>eval</code></b></td>
    <td><code>data/&lt;id&gt;/</code>, <code>eval/&lt;id&gt;/</code></td>
    <td><code>data/&lt;package&gt;/</code>, <code>eval/</code></td>
    <td>Chosen in an experiment's <b>Data Loaders</b> and <b>Evaluators</b> boxes (<code>data_module:</code>, <code>evaluator:</code>)</td>
  </tr>
  <tr>
    <td><b><code>plot</code></b></td>
    <td><code>plotters/&lt;id&gt;/</code></td>
    <td><code>plot/&lt;package&gt;/</code></td>
    <td>A <code>BasePlotter</code> subclass declared as a <code>plotter</code> capability; requested under <code>plots:</code></td>
  </tr>
  <tr>
    <td><b><code>experiment</code></b></td>
    <td>&mdash;</td>
    <td>Its recipes under <code>experiment/</code></td>
    <td>Dispatched via <code>run_pipeline.py</code></td>
  </tr>
  <tr>
    <td><b><code>suite</code></b></td>
    <td>&mdash;</td>
    <td>&mdash;</td>
    <td>Installs a curated list of other components at once</td>
  </tr>
</table>
<p><b>File &rarr; Scaffold New Component Plugin&hellip;</b> (<code>Ctrl+Shift+P</code>) generates a working starting point for an algorithm, model, environment, data module, evaluator or plotter: its code, its default config and its Hub manifest.</p>

<hr>

<h3>1. Authoring UI / Frontend Plugins (<code>kind: "plugin"</code>)</h3>
<p>UI plugins extend the Theta-IDE graphical interface by adding custom sidebar workstation tabs, status bar telemetry, or background tools.</p>

<h4>Directory Structure</h4>
<pre><code>my_tool/
├── plugin.json       # Manifest metadata
└── __init__.py       # Plugin class entry point</code></pre>

<h4>Manifest (<code>plugin.json</code>)</h4>
<pre><code>{
  "id": "my_tool",
  "name": "My Custom Tool",
  "version": "1.0.0",
  "description": "Interactive analysis tool for reinforcement learning checkpoints.",
  "author": "Your Name",
  "default_enabled": false,
  "icon": "terminal",
  "kind": "plugin",
  "sdk": "&gt;=3.0,&lt;4",
  "entry_point": "MyToolPlugin"
}</code></pre>

<h4>Python Implementation (<code>__init__.py</code>)</h4>
<pre><code>from PyQt6.QtWidgets import QWidget, QVBoxLayout, QLabel, QPushButton
from src.app.api.desktop import Plugin, PluginContext, PluginManifest

class MyToolPlugin(Plugin):
    def activate(self, context: PluginContext) -> None:
        self.context = context

        # Build your custom PyQt6 widget
        self.widget = QWidget()
        layout = QVBoxLayout(self.widget)
        layout.addWidget(QLabel("Welcome to My Custom Tool"))

        # Mount your widget into the IDE sidebar
        context.add_sidebar_tab(
            tab_id="my_tool",
            widget=self.widget,
            title="Custom Tool",
            icon_name="terminal",
            short_label="Tool"
        )

        # Read or write persistent plugin-scoped data
        saved_counter = context.get_setting("click_count", 0)
        context.set_setting("click_count", saved_counter + 1)

    def deactivate(self) -> None:
        # Crucial: Unmount UI and delete widget when toggled off
        if self.context:
            self.context.remove_sidebar_tab("my_tool")
            self.widget.deleteLater()
            self.widget = None
            self.context = None</code></pre>

<hr>

<h3>2. Authoring RL Method Plugins (<code>kind: "method"</code>)</h3>
<p>Method plugins contribute algorithms and their configuration profiles. A plugin can use the built-in PyTorch Lightning driver or declare a separate runner entrypoint when its framework needs one.</p>

<h4>Directory Structure</h4>
<pre><code>my_method/
├── __init__.py       # REQUIRED: Exposes the agent and triggers @register_agent
├── agent.py          # PyTorch Lightning module implementation
├── configs/agent/my_method.yaml  # Default Tier 1 hyperparameters (profile agent/my_method.yaml)
└── .theta_component.json  # REQUIRED: manifest</code></pre>

<table class="callout" width="100%" border="1" cellpadding="12" cellspacing="0">
  <tr><td><p><b>Crucial Rule:</b> The directory <i>must</i> contain an <code>__init__.py</code> file. Declare package-relative entry points in the manifest. Discovery reads only the manifest; registration decorators run when an entry point loads.</p></td></tr>
</table>

<h4>Python Implementation (<code>agent.py</code>)</h4>
<pre><code>import torch
from src.app.api.agents import OfflineAgentBase, register_agent  # or OnlineAgentBase

@register_agent("my_algo", "my_algo_variant")
class MyCustomAlgorithm(OfflineAgentBase):
    def __init__(self, obs_dim, n_actions, cfg=None, **kwargs):
        super().__init__()
        self.save_hyperparameters()
        self.cql_alpha = getattr(cfg, "cql_alpha", 5.0)
        # Initialize policy, critics, and loss criteria...

    def training_step(self, batch, batch_idx):
        obs, action, reward, next_obs, done = batch
        # Compute Bellman loss and conservative penalty
        loss = self.compute_loss(obs, action, reward, next_obs, done)
        self.log("train/loss", loss, prog_bar=True)
        return loss

    def configure_optimizers(self):
        return torch.optim.Adam(self.parameters(), lr=self.hparams.get("lr", 3e-4))</code></pre>

<h4>Export in <code>__init__.py</code></h4>
<pre><code>from .agent import MyCustomAlgorithm

__all__ = ["MyCustomAlgorithm"]</code></pre>

<h4>Default Configuration (<code>my_algo.yaml</code>)</h4>
<p>Declared in the manifest's <code>payload.configs</code> as the profile <code>agent/my_algo.yaml</code>:</p>
<pre><code># @package _global_
agent:
  name: my_algo
  lr: 3e-4
  cql_alpha: 5.0
  batch_size: 256
  gamma: 0.99</code></pre>

<hr>

<h3>3. Authoring Model Architecture Plugins (<code>kind: "model"</code>)</h3>
<p>A model plugin is a registered PyTorch model. It can be a single network or a parent that constructs child models itself. The framework resolves the parent model name and passes its other configuration values to the registered constructor; nested values remain the model author's responsibility. See <a href="blendrl_hybrid">BlendRL: Authoring a Composite Model Plugin</a> for a complete composition example.</p>

<h4>Directory Structure</h4>
<pre><code>models/my_model/
├── __init__.py
├── my_model_model.py       # Defines and registers the nn.Module
├── .theta_component.json  # Hub metadata and parameter schema
├── configs/model/my_model.yaml  # profile model/my_model.yaml
└── pyproject.toml          # marks the folder as a Theta package source</code></pre>
<p><b>File &rarr; Scaffold New Component Plugin&hellip;</b> (<code>Ctrl+Shift+P</code>) generates this starting structure for a model. Its package import must load the module containing the registration decorator.</p>

<h4>Implementing a Model</h4>
<p>Register a class with <code>@register_model</code>. The model factory supplies inferred <code>obs_dim</code>, <code>n_actions</code>, <code>device</code>, and <code>env</code> when available, then forwards configured model parameters:</p>
<pre><code>import torch
import torch.nn as nn
from src.app.api.models import register_model

@register_model("my_model")
class MyModel(nn.Module):
    def __init__(self, obs_dim=4, n_actions=2, hidden_sizes=None, **kwargs):
        super().__init__()
        hidden_sizes = hidden_sizes or [64, 64]
        dims = [obs_dim, *hidden_sizes, n_actions]
        layers = []
        for i in range(len(dims) - 1):
            layers.append(nn.Linear(dims[i], dims[i + 1]))
            if i < len(dims) - 2:
                layers.append(nn.ReLU())
        self.layers = nn.Sequential(*layers)

    def forward(self, obs, **kwargs):
        return self.layers(obs.float().reshape(obs.shape[0], -1))</code></pre>
<p>Keep the constructor tolerant of framework-provided keyword arguments, and return the output shape expected by the selected training algorithm. Put defaults in the package profile <code>model/&lt;name&gt;.yaml</code>; expose editable nested parameters through <code>parameter_schema</code> in the component manifest.</p>

<h4>Optional Runtime Hooks</h4>
<p>Protocols are structural: implement the methods without importing a protocol class, and only when the selected algorithm or runner calls them. They include:</p>
<ul>
  <li><b><code>AuxiliaryLossProtocol</code></b> for named auxiliary losses.</li>
  <li><b><code>OptimizerGroupsProtocol</code></b> for custom optimizer parameter groups.</li>
  <li><b><code>DynamicTopologyProtocol</code></b> for models whose parameter topology changes during training.</li>
  <li><b><code>ExtraStateProtocol</code></b> for checkpoint state that is not part of the model weights.</li>
  <li><b><code>HasModelCallbacks</code></b> for models that provide Lightning callbacks.</li>
</ul>

<hr>

<h3>4. Authoring Environment Plugins (<code>kind: "env"</code>)</h3>
<p>Environment plugins package simulator definitions, reward shaping wrappers, and domain valuation logic.</p>

<h4>Directory Structure</h4>
<pre><code>my_custom_env/
├── __init__.py       # Registration or simulator hooks
├── env.py            # Environment wrapper or vectorization
├── reward.py         # Potential-based reward shaping functions
├── configs/env/my_custom_env.yaml  # Declared as profile env/my_custom_env.yaml
└── .theta_component.json</code></pre>

<h4>Declarative Environment Configuration</h4>
<p>Every environment declares its operational properties declaratively in its YAML:</p>
<pre><code># @package _global_
env:
  name: my_custom_env
  monitor_metric: "eval/reward" # Metric that ranks checkpoints
  preprocess_on_load: false
  obs_dim: 8
  n_actions: 4</code></pre>

<hr>

<h3>5. Authoring Experiment Recipe Plugins (<code>kind: "experiment"</code>)</h3>
<p>Experiment recipes tie environments, agents, paradigms, and cluster resources into reproducible benchmarks.</p>
<pre><code># experiments/benchmark/_base.yaml
# @package _global_
defaults:
  - override /env: gym_classic_control/cartpole
paradigm: online_rl

# experiments/benchmark/my_experiment.yaml
# @package _global_
methods:
  ppo_dnn:
    agent: sb3/ppo
    model: basics/dnn
  a2c_dnn:
    agent: sb3/a2c
    model: basics/dnn

resources:
  time: "02:00:00"
  gpus: 1
  cores: 8
  memory: "16G"

total_timesteps: 100000
eval_episodes: 20
num_checkpoints: 10              # or checkpoint_every_steps: 10000 (one or the other)</code></pre>
<p><b>Checkpoints</b> (online RL): set <code>checkpoint_every_steps</code> to save a checkpoint each time training passes another N timesteps, or <code>num_checkpoints</code> to save that many, spread evenly over <code>total_timesteps</code>. The last one always falls at the end of the run. They are saved as <code>step_&lt;timesteps&gt;.ckpt</code> (<code>.zip</code> for Stable-Baselines3) next to <code>best_model</code>. Setting both is an error. In the experiment editor, <b>+ &rarr; Checkpoints</b> adds the row; its menu switches between the two.</p>
<p><b>Recorded metrics</b>: list the metrics a run records, by name or by whole section, and the work behind the others is skipped, so the run is faster:</p>
<pre><code>telemetry:
  metrics: [eval/reward, losses/]   # a name, or a section ending in /</code></pre>
<p>Only the listed metrics reach <code>metrics.csv</code>, the live feed and TensorBoard; step, epoch and transitions are always kept. With no <code>eval/</code> entry, no evaluation episodes run (and no best-by-reward checkpoint is kept; the final model is still saved); with no <code>system/</code> entry, CPU and memory are not sampled. Leaving the list out records everything. A sweep must keep the metric it optimises. In the experiment editor, <b>+ &rarr; Recorded Metrics</b> adds a box of toggles: a section's own toggle records all of it, and the metrics under it are the ones this experiment's newest earlier run logged.</p>

<hr>

<h3>6. Packaging & Publishing to the Theta Hub</h3>

<h4>Universal Python Packaging (<code>pyproject.toml</code>)</h4>
<p>Some components can also be packaged as a standard Python package and installed via <code>pip</code>, declaring entry points:</p>
<pre><code>[project.entry-points."theta.models"]
my_model = "my_pkg.models:MyModel"

[project.entry-points."theta.agents"]
my_agent = "my_pkg.agents:MyAgent"

[project.entry-points."theta.datamodules"]
my_dm = "my_pkg.data:MyDataModule"

[project.entry-points."theta.components"]
my_component = "my_pkg.components:MyRunnerOrCallback"</code></pre>
<p>Theta lists these entry points as capabilities and loads one when an experiment selects it. An entry point carries no default config, parameter form or compatibility rules, so use a component package for anything that needs them. GUI plugins always need <code>plugin.json</code>.</p>

<h4>Manual Release Archive & Hub Registry (<code>dist/index.json</code>)</h4>
<p>The default Theta Hub feed is <code>https://raw.githubusercontent.com/ThetaIDE/ThetaHub/main/dist/index.json</code>; when it is unreachable the client shows its copy cached in <code>.thetaide/cache/hub/</code>. Check <code>DEFAULT_REGISTRY_URL</code> in <code>frontend/hub/client.py</code> and follow <code>docs/development/THETA_HUB_RELEASE_WORKFLOW.md</code> for production releases. To build an archive, export the component:</p>
<pre><code>python run_pipeline.py component export my_method --out my_method-1.0.0.zip</code></pre>
<p>Export keeps the package's declared version and author; <code>--version</code> releases a new version and updates an authored package's manifest to match. Publishing requires a versioned archive, matching registry metadata and feeds, and client verification. Exporting a ZIP does not publish it. Install an archive with <code>theta component install ARCHIVE.zip</code> or <b>File &rarr; Install Package from Archive&hellip;</b>.</p>
""",
    ),
    _guide_article(
        "COMMAND_LINE.md", "cli_workflows", "Workflow & Tools",
        "Use the terminal to manage workspaces, validate and run recipes, and inspect results.",
        ["cli", "terminal", "commands", "run_pipeline", "plot", "sweeps", "overrides"],
        {
            "INSTALL.md": INSTALL_GUIDE_URL,
            "FIRST_EXPERIMENT.md": FIRST_RUN,
            "LOCAL_RL_TUNING.md": GUIDES_URL + "LOCAL_RL_TUNING.md",
            "COMPONENT_DEVELOPMENT.md": "authoring_plugins",
            "CLUSTER_JOBS.md": "cluster_slurm",
        },
    ),
    DocArticle(
        id="results_browser",
        title="Results Browser",
        category="Interface",
        summary="Every metric, value and file your runs produced: chart, inspect, compare, summarize and export them.",
        keywords=["results", "runs", "metrics", "curves", "compare", "summary", "seeds", "versions", "export",
                  "inspector", "tables", "figures", "reports", "config", "files", "live"],
        html_content=r"""
<h2>Results Browser</h2>
<p>The <a href="ide://results">Results</a> pane (<code>Action + 4</code>) shows everything your runs produced, from every logged value to every file, whichever engine trained them and however they were launched (Theta-IDE, the command line, or Slurm). It reads <code>data/results/</code> directly; the refresh button re-reads it.</p>
<p>Drag the tabs across the top of Results to reorder them. Theta remembers the order and selects the first available tab when you open Results.</p>

<h3>Choosing Runs</h3>
<p>The tree groups saved runs by experiment. A stamped launch appears under its experiment, with methods and any recorded seeds or trial versions beneath the run. Check the rows you want to compare. Use the filter box to find runs by name.</p>

<h3>Monitors</h3>
<p>Monitors shows saved metric curves. The first five seeds by number in each method or trial are shown by default. Use the run legend switches to show or hide individual curves or groups. Use <b>Plots ▾</b> to choose visible metrics and the chart controls to adjust axes, smoothing, and aggregation or export data. Open Diagnostics for saved diagnostic snapshots.</p>
<p>Running experiments appear in the tree and their generated artifacts are refreshed while Results is visible. Their Monitors page says <b>In progress — see Monitor</b>; it does not stream live curves. The Sweeps tab appears only for runs with sweep artifacts.</p>
<h3>Files and Config</h3>
<p>Files lists the selected run's artifacts and previews supported files, including tables, images and text. Config shows the saved experiment and resolved configuration.</p>

""",
    ),
    DocArticle(
        id="tensorboard_tab",
        title="TensorBoard Tab",
        category="Interface",
        summary="View TensorBoard dashboards inside the IDE for runs launched with Log to TensorBoard.",
        keywords=["tensorboard", "logs", "dashboard", "scalars", "webengine", "browser"],
        html_content=r"""
<h2>TensorBoard Tab</h2>
<p>Add <b>Log to TensorBoard</b> from the experiment's <b>Destinations</b> box, or set <code>telemetry.sinks.tensorboard: {}</code> in YAML. Every runner's metrics then go to event files under <code>data/results/tensorboard/</code>. To view them, enable the TensorBoard core plugin in <i>Settings &rarr; Plugins</i> and open the <a href="ide://tensorboard">TensorBoard</a> tab from the View menu.</p>

<h3>How It Works</h3>
<ul>
  <li><b>Start server</b> starts a local TensorBoard server as a child process of Theta-IDE, bound to <code>127.0.0.1</code> on a free port. The status line shows <i>Starting&hellip;</i>, then <i>Running</i> and its address.</li>
  <li><b>Open in browser</b> opens the dashboard in your web browser.</li>
  <li><b>Stop server</b> shuts it down. It also stops when you switch the plugin off or quit Theta-IDE.</li>
</ul>

<h3>Requirements</h3>
<ul>
  <li>TensorBoard is an optional package: install <b>TensorBoard</b> from the Theta Hub. It needs the <code>tensorboard</code> library in the environment that trains, for its telemetry sink; if the viewer dependency is missing, the plugin reports that instead of starting.</li>
</ul>

<table class="callout" width="100%" border="1" cellpadding="12" cellspacing="0">
  <tr><td><p><b>Force-quitting Theta-IDE</b> (killing its process) can leave the TensorBoard server running; see <a href="troubleshooting">Troubleshooting &amp; FAQ</a> to stop it.</p></td></tr>
</table>
""",
    ),
    DocArticle(
        id="console_pane",
        title="Console",
        category="Interface",
        summary="The Console streams pipeline output and IDE messages, and accepts a few quick commands.",
        keywords=["console", "log", "output", "commands", "status", "help"],
        html_content=r"""
<h2>Console</h2>
<p>The <a href="ide://console">Console</a> pane is the IDE's log. It streams the training pipeline's output while a run is active, along with IDE messages such as saves, queue changes, plugin activity and the pipeline's status.</p>
<p>It is not a shell. For an interactive shell, use the <a href="ide://terminal">Terminal</a> tab.</p>

<h3>Commands</h3>
<p>Type a command into the input line at the bottom and press Enter:</p>
<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>Command</th>
    <th>What it does</th>
  </tr>
  <tr><td><code>help</code></td><td>List the available commands</td></tr>
  <tr><td><code>status</code></td><td>Show the active run (its status, experiment ID and job ID, or <i>idle</i>) and how many run records there are</td></tr>
  <tr><td><code>config</code></td><td>Print the <code>run_pipeline.py</code> command equivalent to the loaded config, to run it outside the IDE</td></tr>
  <tr><td><code>clear</code></td><td>Clear the console</td></tr>
</table>
""",
    ),
    DocArticle(
        id="arxiv_papers",
        title="arXiv Papers",
        category="Interface",
        summary="Find papers about the algorithms, models and environments in your workspace, read abstracts and cite them.",
        keywords=["arxiv", "papers", "literature", "citation", "bibtex", "abstract", "pdf", "tags", "research"],
        html_content=r"""
<h2>arXiv Papers</h2>
<p>The <a href="ide://arxiv_papers">arXiv Papers</a> tab searches <a href="https://arxiv.org">arXiv</a> for the literature behind your components. It comes from the arXiv Papers package on the Theta Hub, which is on once installed; switch it off in <i>Settings &rarr; Plugins</i> or uninstall it from the Hub.</p>

<h3>Searching</h3>
<ol>
  <li>Pick a component from the <b>Components</b> list (methods, models, environments, experiments and plugins), or pick one or more <b>Tags</b>. Use the filter box to find one.</li>
  <li>Choose <b>Match all tags</b> or <b>Match any tag</b>, and optionally type extra search words.</li>
  <li>Pick an order (<b>Relevance</b>, <b>Newest</b> or <b>Recently updated</b>) and click <b>Search arXiv</b>. The query that will be sent is shown as you build it.</li>
</ol>
<p>Tags come from the components themselves (built-in tags and the Theta Hub's), and <b>Edit tags</b> changes the tags searched for a component. Your edits are kept with the plugin's settings.</p>

<h3>Reading and Citing</h3>
<ul>
  <li>Select a result to read its abstract, authors and dates.</li>
  <li><b>Open on arXiv</b> or <b>Open PDF</b> opens it in your browser; <b>Copy BibTeX</b> copies a citation.</li>
  <li>Results are cached for a day (in <code>arxiv_cache.json</code> in the IDE's data folder), so repeating a search doesn't ask arXiv again. Searches run one at a time, which keeps within arXiv's rate limit.</li>
</ul>
<p>Needs a network connection. Thank you to arXiv for use of its open access interoperability.</p>
""",
    ),
    DocArticle(
        id="settings_guide",
        title="Settings & settings.toml",
        category="Customization",
        summary="Tour of the seven Settings pages, settings presets, and how settings.toml files store and override your preferences.",
        keywords=["settings", "preferences", "settings.toml", "toml", "backend", "storage", "workspaces", "plugins", "hotkeys", "config", "preset", "presets", "share", "export", "import"],
        html_content=r"""
<h2>Settings & settings.toml</h2>
<p>Open Settings with <code>Action + 0</code> or <i>View &rarr; Settings</i>.</p>

<h3>Settings Pages</h3>
<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>Page</th>
    <th>What you can change</th>
  </tr>
  <tr><td><b>Appearance</b></td><td>Browse Themes, adjust display scale and fonts under Typography, or change sidebar behavior, panel visibility, and experiment defaults under Layout.</td></tr>
  <tr><td><b>Plugins</b></td><td>Enable and configure bundled and community plugins. Use <b>Browse plugins on the Hub</b> below the plugin cards to find more. Experiment components (models, algorithms, environments, suites) are in the <b>Component Hub</b> sidebar panel.</td></tr>
  <tr><td><b>Hotkeys</b></td><td>Action key, terminal precedence, the <code>Action + digit</code> pane mapping, and menu shortcuts</td></tr>
  <tr><td><b>Training Pipeline</b></td><td>The Python environment that composes configs and runs training, with a <b>Check pipeline</b> button. <b>Job logs</b> sets how many days the output logs of finished jobs are kept (30 by default) before they move to the system Trash; run records and results always stay</td></tr>
  <tr><td><b>Terminal</b></td><td>The shell the Terminal tab starts, and whether the project venv comes first on PATH</td></tr>
  <tr><td><b>Text Editor</b></td><td>Default text editor for files opened inside Theta, and line wrapping. Enable the Text Editor core plugin for the built-in CodeMirror 6 Editor panel.</td></tr>
  <tr><td><b>Workspaces</b></td><td>The workspace data folder and run records, open the settings file, and settings presets: export your setup as a preset file, apply a preset from a file or from Theta Hub, and restore your settings from before the last preset</td></tr>
</table>

<p>Uninstalling a component hides its configurations. Reinstall it to restore your edits and copied profiles.</p>
<p>The editor opens at the workspace root. <code>experiments/</code> holds your recipes and group defaults, <code>components/</code> the packages you author, <code>overrides/</code> your versions of settings that come with the app or an installed component, and <code>data/</code> the datasets, results and discussion the other panels show. Theta creates a folder the first time something is saved there.</p>
<p>Use <b>Open folder</b> in the Text Editor toolbar to browse a specific folder. Its name appears above the file tree. When a component owns files outside that folder, the editor lists them under <b>Related Files</b>.</p>

<h3>Presets</h3>
<p>A settings preset is your setup as one text file: its <code>[preset]</code> table names it, and its other tables are <code>settings.toml</code> sections. It carries your theme (with its colors when the theme is a custom one), typography, sidebar layout, the plugins that are on, hotkeys, editor and panel preferences; training resources only when you choose them. Your backend, the terminal's shell, start folder and startup command, and remembered file paths stay on your machine.</p>
<ul>
  <li><b>Export preset&hellip;</b> in <i>Settings &rarr; Workspaces</i> saves your setup as a <code>.toml</code> file to share. From a terminal: <code>theta preset export my-setup.toml --name "My setup"</code>.</li>
  <li><b>Apply preset file&hellip;</b>, or <b>Apply</b> beside one of the presets listed from Theta Hub, shows what each part of the preset changes before Theta writes anything. Clear a part to keep your own settings for it. Plugins the preset uses that you don't have install from Theta Hub; installed plugins it leaves out are turned off.</li>
  <li>Theta saves a copy of <code>settings.toml</code> before applying a preset. <b>Restore previous settings</b> puts it back.</li>
  <li><b>Publish on Theta Hub&hellip;</b> opens the steps for listing your preset. Theta Hub lists presets apart from components and plugins.</li>
</ul>

<h3>Settings Files</h3>
<p><code>~/.config/thetaide/settings.toml</code> holds your shared IDE preferences. Custom themes live in the same directory. Each workspace saves its own session under <code>.thetaide/</code>.</p>
<p>Choose <i>View &rarr; Preferences: Open Settings File</i> to edit shared preferences. Saved changes apply to open ThetaIDE windows.</p>

<h3>Sections</h3>
<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>Section</th>
    <th>Keys</th>
  </tr>
  <tr><td><code>[appearance]</code></td><td><code>theme</code>, <code>zoom</code>, and the experiment panel's <code>show_resolved_defaults</code>, <code>show_method_agent_defaults</code>, <code>show_method_model_defaults</code>, <code>show_all_default_params</code></td></tr>
  <tr><td><code>[sidebar]</code></td><td><code>order</code> and <code>visible</code> pane lists, <code>bins</code>, <code>auto_hide</code>, <code>reopen_panel</code>, <code>restart_panel</code></td></tr>
  <tr><td><code>[plugins]</code></td><td><code>enabled</code> and <code>disabled</code> plugin IDs</td></tr>
  <tr><td><code>[components]</code></td><td><code>confirm_delete</code></td></tr>
  <tr><td><code>[hotkeys]</code></td><td><code>enabled</code>, <code>action_key</code>, <code>leader_timeout</code>, <code>terminal_precedence</code>, <code>terminal_action_key</code>, <code>repeat_returns_to_previous_pane</code></td></tr>
  <tr><td><code>[hotkeys.bindings]</code></td><td>Pane shortcuts, including <code>"@previous_pane" = "Action + ;"</code> and <code>"@key_hints" = "Action + ?"</code></td></tr>
  <tr><td><code>[terminal]</code></td><td><code>shell</code>, <code>cwd</code>, <code>activate_venv</code></td></tr>
  <tr><td><code>[editor]</code></td><td><code>default_text_editor</code> (<code>system</code> or <code>text_editor</code>), <code>wrap_lines</code></td></tr>
  <tr><td><code>[results]</code></td><td><code>hidden_plots</code></td></tr>
  <tr><td><code>[shortcuts]</code></td><td>Menu and training shortcut overrides, e.g. <code>launch_training = "F6"</code></td></tr>
</table>

<p>See also <a href="themes">Themes &amp; Theme Builder</a>, <a href="sidebar_layout">Sidebar &amp; Layout</a>, and <a href="hotkeys">Keyboard Shortcuts</a>.</p>
""",
    ),
    DocArticle(
        id="themes",
        title="Themes & Theme Builder",
        category="Customization",
        summary="Switch between the built-in color themes or design your own with the Theme Builder.",
        keywords=["theme", "themes", "colors", "palette", "dark", "light", "gruvbox", "catppuccin", "nord", "dracula", "theme builder"],
        html_content=r"""
<h2>Themes & Theme Builder</h2>

<h3>Switching Themes</h3>
<p>Pick a theme from <i>View &rarr; Themes</i>, or from <i>Settings &rarr; Appearance &rarr; Themes</i>. Scroll each row sideways to see more presets. The change applies immediately and is saved as <code>theme</code> under <code>[appearance]</code> in <code>settings.toml</code>.</p>

<h3>Typography Themes</h3>
<p>In <i>Settings &rarr; Appearance &rarr; Typography</i>, choose a typography theme for all text in the app. <b>Theta</b> uses your platform's fonts at the standard sizes. <b>Editorial</b> sets light serif headlines, tree group headings, documentation and metric values over a clean sans. It shows readable parameter names in a quieter color, hover one to see its YAML key, and sets parameter values in monospace on underlined fields. <b>Terminal</b> sets everything in monospace with a phosphor display face for titles, tree group headings and metrics, and shows parameters by their YAML keys.</p>

<p>The typography theme reaches every explorer tree: Experiments, Components, Workflows, Results, Discussion and the other file trees. The <b>Explorer trees</b> text style sets their rows and <b>Tree group headings</b> their group folders.</p>

<p>Under <b>Customize theme</b>, choose a <b>Text style</b> to change its <b>Font family</b> or <b>Font size</b>. Sizes are relative to 100% display scale. Each typography theme keeps its own changes. <b>Reset theme</b> restores the theme's choices for every text style.</p>

<p>The Documentation panel scrolls the title, summary, and article together. You can style titles, headings, and body text separately. Inline code and code blocks use <b>Code and logs</b>. Display scale also applies to documentation text.</p>

<h3>Built-In Themes</h3>
<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>Family</th>
    <th>Themes</th>
  </tr>
  <tr><td>Basic</td><td>Theta Light, Theta Dark</td></tr>
  <tr><td>Catppuccin</td><td>Catppuccin, Catppuccin Macchiato, Catppuccin Latte</td></tr>
  <tr><td>Gruvbox</td><td>Gruvbox Dark (default), Gruvbox Light</td></tr>
  <tr><td>Classic</td><td>Nord, Dracula, Paper</td></tr>
  <tr><td>Olympian</td><td>Light: Zeus, Hera, Athena, Apollo, Aphrodite, Demeter, Hermes. Dark: Poseidon, Hades, Artemis, Ares, Hephaestus, Dionysus, Hestia</td></tr>
</table>

<h3>Theme Builder</h3>
<p>Open <i>View &rarr; Theme builder&hellip;</i> to create your own palette:</p>
<ol>
  <li>Under <b>Start from</b>, pick the preset to base your theme on.</li>
  <li>Give it a <b>Theme name</b>.</li>
  <li>Click <b>Choose&hellip;</b> next to any color role to change it. Valid edits preview across the whole app as you make them.</li>
  <li>Click <b>Save &amp; apply</b>. Your theme then appears in the Themes menu alongside the built-in ones.</li>
</ol>
<p><b>Reset to preset</b> discards your edits, and <b>Cancel</b> restores the theme you had before opening the builder.</p>
""",
    ),
    DocArticle(
        id="sidebar_layout",
        title="Sidebar & Layout",
        category="Customization",
        summary="Show or hide panels, reorder sidebar tabs, auto-hide the sidebar, and restore the default layout.",
        keywords=["sidebar", "layout", "panels", "tabs", "hide", "show", "reorder", "auto-hide", "reset", "restore"],
        html_content=r"""
<h2>Sidebar & Layout</h2>

<p>Click an icon in the left sidebar to open its panel. A bright marker along the left edge identifies the active panel. Hover over an icon to see the panel's name.</p>

<h3>Showing and Hiding Panels</h3>
<p>To keep the sidebar short, some panels are <b>hidden by default</b>, such as Plots, TensorBoard and Queue. Turn any panel on or off with its switch in <i>Settings &rarr; Appearance &rarr; Sidebar</i>. At least one panel must stay visible, so the last switch can't be turned off.</p>
<p>A hidden panel is still reachable: choose it from the <i>View</i> menu, or press its <code>Action + digit</code> hotkey.</p>

<h3>Choosing Icons</h3>
<p>Components, Component Hub, Experiment and Documentation each come with a few icons. Click the one you want beside the panel's switch in <i>Settings &rarr; Appearance &rarr; Sidebar</i>. In <code>settings.toml</code> your choices are under <code>[sidebar.icons]</code>. A plugin can offer icons for its panel too.</p>

<h3>Reordering Tabs</h3>
<p>Drag a sidebar tab up or down to move it: drop it on the top or bottom edge of another tab. The new order is saved as <code>order</code> under <code>[sidebar]</code> in <code>settings.toml</code>.</p>

<h3>Grouping Tabs into Bins</h3>
<p>Drop a tab onto the <b>middle</b> of another tab to group the two into a <b>bin</b>, or right-click a tab and choose <b>Add to new bin</b>. Drop more tabs onto the bin's header to add them, and drag a tab out of the bin to take it out again.</p>
<ul>
  <li>Click a bin's header to collapse or expand it. Double-click it to rename it, and clear the name to show only the expand or collapse icon.</li>
  <li>Right-click the header for <b>Rename</b>, <b>Collapse</b> / <b>Expand</b> and <b>Ungroup</b>.</li>
  <li>Bins are saved as <code>bins</code> under <code>[sidebar]</code>.</li>
</ul>

<h3>Auto-Hide Sidebar</h3>
<p>Turn on <i>View &rarr; Auto-hide sidebar</i> (or the switch in <i>Settings &rarr; Appearance</i>) to give the panels the full window width. Hover over the left edge of the window to bring the sidebar back.</p>

<h3>Panel on Reopen and Restart</h3>
<p>A fresh launch restores the last panel saved for the workspace. To choose the panel shown when you bring back a running window from the macOS Dock or system tray, use <i>Settings &rarr; Appearance &rarr; Panel on reopen</i>. <i>Panel on restart</i> applies after <i>Restart ThetaIDE</i> or <i>Reload</i>. In <code>settings.toml</code> these are <code>reopen_panel</code> and <code>restart_panel</code> under <code>[sidebar]</code>; <code>"last"</code> keeps the last panel.</p>

<h3>Restoring Defaults</h3>
<table width="100%" border="1" cellpadding="9" cellspacing="0">
  <tr>
    <th>To reset</th>
    <th>Use</th>
  </tr>
  <tr><td>Tab order and visibility</td><td><i>Settings &rarr; Appearance &rarr; Sidebar &rarr; Restore default sidebar</i> (the original order, with the default panels shown)</td></tr>
  <tr><td>Pane sizes and docking</td><td><i>View &rarr; Restore default layout</i>, or <i>Settings &rarr; Appearance &rarr; Layout &rarr; Reset UI layout</i></td></tr>
</table>
""",
    ),
    DocArticle(
        id="troubleshooting",
        title="Troubleshooting & FAQ",
        category="Getting Started",
        summary="Answers to common setup, pipeline, OpenGL, and cluster connection questions.",
        keywords=["troubleshooting", "faq", "errors", "pipeline", "environment", "opengl", "debug"],
        html_content="""
<h2>Troubleshooting & FAQ</h2>

<h3>1. Status bar says "Pipeline unavailable"</h3>
<p>Theta-IDE imports the training pipeline directly, so it must run from the project venv:</p>
<ul>
  <li>Activate <code>venv/</code> and run <code>pip install -e ".[gui]"</code>, then start the app with <code>python -m frontend --workspace PATH</code>.</li>
  <li><i>Settings &rarr; Training Pipeline</i> shows which Python the app is using and has a <b>Check pipeline</b> button.</li>
  <li>Simulated demo runs (<b>Start simulated demo</b> in the Queue tab (<code>Ctrl+F5</code>)) work without the training environment.</li>
</ul>

<h3>2. A run fails because a component or environment is missing</h3>
<p>Algorithms, models and environments are supplied by components. Install from the Theta Hub the components named by the experiment:</p>
<ul>
  <li><code>references missing component(s): &hellip; Install them via the Component Hub</code>: install the listed components from the Hub.</li>
  <li>A required environment is missing: install the environment component and select its registered configuration in the experiment.</li>
  <li>Check any experiment without training with <code>python run_pipeline.py &lt;group&gt;/&lt;experiment&gt; dry_run=true</code>.</li>
</ul>

<h3>3. OpenGL / Qt Display Errors on Headless or Cluster Nodes</h3>
<p>When running tests or GUI components on a headless server, export the offscreen platform plugin:</p>
<pre><code>export QT_QPA_PLATFORM=offscreen</code></pre>

<h3>4. Where are my training results and logs stored?</h3>
<p>Each launch gets its own <code>[RUN]</code> folder inside its experiment (a sweep adds <code>trial_[N]/</code> above the seed):</p>
<ul>
  <li><b>Metrics & Logs:</b> <code>data/results/logs/[GROUP]/[EXP_ID]/[RUN]/[METHOD]/seed_[SEED]/</code></li>
  <li><b>Checkpoints:</b> <code>data/results/checkpoints/[GROUP]/[EXP_ID]/[RUN]/[METHOD]/seed_[SEED]/</code></li>
  <li><b>Transition datasets:</b> the <code>dataset/</code> folder beside the run's checkpoints</li>
  <li><b>Plots & Reports:</b> <code>data/results/plots/[GROUP]/[EXP_ID]/[RUN]/</code></li>
</ul>

<h3>5. How do I reset the IDE's layout or cached settings?</h3>
<ul>
  <li><b>Sidebar tabs:</b> <i>Settings &rarr; Appearance &rarr; Sidebar &rarr; Restore default sidebar</i> restores the original tab order and shows the default panels.</li>
  <li><b>Pane sizes and docking:</b> <i>Settings &rarr; Appearance &rarr; Layout &rarr; Reset UI layout</i>, or <i>View &rarr; Restore default layout</i>.</li>
  <li><b>Everything else:</b> edit or delete <code>.thetaide/settings.toml</code>. Theta-IDE recreates it with defaults. See <a href="settings_guide">Settings &amp; settings.toml</a>.</li>
</ul>

<h3>6. Windows: <code>Activate.ps1 cannot be loaded because running scripts is disabled</code></h3>
<p>PowerShell blocks the virtual environment's activation script by default. Allow it once for your account:</p>
<pre><code>Set-ExecutionPolicy -Scope CurrentUser RemoteSigned</code></pre>

<h3>7. Windows: <code>Python was not found; run without arguments to install from the Microsoft Store</code></h3>
<p>Windows is using its Store shortcut instead of your Python install. Turn off the <code>python.exe</code> and <code>python3.exe</code> entries in <i>Settings &rarr; Apps &rarr; Advanced app settings &rarr; App execution aliases</i>, or activate the virtual environment first.</p>

<h3>8. The Terminal tab is blank or says no shell was found (Windows)</h3>
<p>The Windows terminal needs <code>pywinpty</code>, which the <code>gui</code> extra installs. Reinstall with <code>pip install -e ".[gui]"</code> in the project venv. To use a particular shell, pick it in <i>Settings &rarr; Terminal</i> or set <code>shell</code> under <code>[terminal]</code> in <code>settings.toml</code>, for example <code>shell = "pwsh -NoLogo"</code>.</p>

<h3>9. Linux: <code>libEGL.so.1: cannot open shared object file</code></h3>
<p>Qt needs system graphics libraries that minimal Linux installs and CI runners often lack. On Ubuntu 24.04:</p>
<pre><code>sudo apt-get install libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3 libnss3 libxcomposite1 \
    libxdamage1 libxrandr2 libxtst6 libxkbfile1 libgbm1 libasound2t64</code></pre>

<h3>10. TensorBoard keeps running after Theta-IDE was force-closed</h3>
<p>Quitting normally, or <b>Stop server</b> in the TensorBoard tab, shuts the server down. If Theta-IDE was killed another way, find the leftover process. It runs as <code>python -m tensorboard.main</code>:</p>
<pre><code># macOS / Linux
pkill -f tensorboard.main

# Windows PowerShell
Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
    Where-Object CommandLine -like "*tensorboard.main*" |
    ForEach-Object { Stop-Process -Id $_.ProcessId }</code></pre>
""",
    ),
]


def get_all_articles() -> List[DocArticle]:
    """Return all available documentation articles."""
    return list(ARTICLES)


def get_article_by_id(article_id: str) -> DocArticle | None:
    """Retrieve an article by its unique identifier."""
    for art in ARTICLES:
        if art.id == article_id:
            return art
    return None


def search_articles(query: str) -> List[DocArticle]:
    """Filter articles by search query against title, summary, keywords, and content."""
    query = query.strip().lower()
    if not query:
        return get_all_articles()

    results: List[DocArticle] = []
    for art in ARTICLES:
        if (
            query in art.title.lower()
            or query in art.summary.lower()
            or query in art.category.lower()
            or any(query in kw.lower() for kw in art.keywords)
            or query in art.html_content.lower()
        ):
            results.append(art)
    return results
