# Installing ThetaIDE

This guide sets up the training pipeline and the desktop IDE in one virtual environment, then checks that
both work. For a tour of the IDE once it is running, open **Help → Documentation**.

## Quick start

You need **Python 3.11–3.13** and **Git**.

1. **Install.**

   ```bash
   git clone https://github.com/ThetaIDE/ThetaIDE.git Theta-IDE
   cd Theta-IDE
   python3.11 -m venv venv
   source venv/bin/activate            # Windows: .\venv\Scripts\Activate.ps1
   pip install -e ".[gui]"
   ```

2. **Launch** with `theta-ide`. Choose **File → Open Workspace…** and pick an empty folder for your
   research; Theta turns it into a workspace for your experiments, results and notes.
3. **Add components.** Click the globe in the sidebar to open the **Component Hub** and install
   **ThetaIDE Basics**: Stable-Baselines3, d3rlpy, Gymnasium environments and standard networks.
4. **Run your first experiment.** Open **Help → Documentation** and follow
   *Run your first experiment*.

The sections below cover each step in detail, other platforms, CPU-only PyTorch and troubleshooting.

---

## 1. Requirements

- **Python 3.11–3.13.** CI uses 3.11. The runtime imports `tomllib` from the standard library, which was introduced in 3.11.
  Hydra 1.3 fails on Python 3.14 with `ValueError: badly formed help string` when training starts.
- **Git.**
- **Optional: a TeX distribution** (MacTeX, TeX Live or MiKTeX) to compile LaTeX reports and presentations in
  the Discussion tab. See [Reports and presentations](DISCUSSION.md#reports-and-presentations).
- **Disk space for the environment:** about 7 GB with the default CUDA build of PyTorch on Linux, or about 2 GB
  with the [CPU-only build](#cpu-only-pytorch).
- **On a minimal or headless Linux system**, the Qt libraries PyQt6 needs at import time. On Ubuntu 24.04:

  ```bash
  sudo apt-get install libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3 libnss3 libxcomposite1 \
      libxdamage1 libxrandr2 libxtst6 libxkbfile1 libgbm1 libasound2t64
  ```

  Desktop Linux installs usually have these already.

---

## 2. Install

### With venv and pip

```bash
git clone https://github.com/ThetaIDE/ThetaIDE.git Theta-IDE
cd Theta-IDE
python3.11 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev,gui]"
```

On Windows (PowerShell):

```powershell
py -3.12 -m venv venv
.\venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -e ".[dev,gui]"
```

### With uv

[uv](https://docs.astral.sh/uv/) can also download a supported Python for you, which helps when your system
Python is 3.14:

```bash
git clone https://github.com/ThetaIDE/ThetaIDE.git Theta-IDE
cd Theta-IDE
uv venv --python 3.12 venv
source venv/bin/activate
uv pip install -e ".[dev,gui]"
```

### Extras

| Extra | Adds |
|---|---|
| `gui` | The desktop IDE: PyQt6, PyQt6-WebEngine, PyQt6-Pdf, psutil and pywinpty (Windows) |
| `dev` | pytest (with coverage and timeouts), ruff, mypy, pre-commit, and the Optuna test dependencies |
| `optuna` | Optuna hyperparameter tuning and the Hydra Optuna adapter |
| `tui` | The [terminal dashboard](THETA_TUI.md), `theta-tui`: Textual and httpx |
| `video` | pygame, vidmaker and OpenCV for rendering and recording |
| `all` | All of the above |

The IDE composes and validates configurations in-process, then launches training in child processes.
The pipeline and the `gui` extra use the same environment. There is no separate frontend environment or
server. Atari-specific dependencies are provided by the relevant Hub components, not a project `atari` extra.

### CPU-only PyTorch

On Linux, pip installs the CUDA build of PyTorch by default. Without an NVIDIA GPU,
install the CPU build instead:

```bash
pip install -e ".[dev,gui]" --extra-index-url https://download.pytorch.org/whl/cpu
```

With uv, also pass `--index-strategy unsafe-best-match`.

---

## 3. Launch the IDE

Run `theta-ide` from the active environment. ThetaIDE reopens the last workspace when it is available. From an empty IDE window, use **File → Open Workspace…** or press **Command‑O** on macOS or **Ctrl‑O** on Windows and Linux. Pick a Theta workspace to open it, or pick an empty folder and confirm creation.

```bash
theta-ide
```

To open another workspace while working, use **File → New Workspace…**, **Open Workspace…**, or **Open Recent**. Each workspace opens in its own desktop process. The embedded terminal starts at the workspace root by default.

Press **Action + ;** to return to the last active pane. The default Action key is **Ctrl+B**.
In **Settings → Hotkeys → Pane shortcuts**, you can rebind **Previous pane** and turn on
**Repeat shortcut to return to previous pane**. With the option on, pressing the active pane's
shortcut again returns to the pane you last used. The repeat option is off by default.

Press **Action + ?** to point each shortcut at its button or panel on the current screen for a moment.
In the Terminal, Action goes to the shell. Press **Command+Control+B** (**Meta+Ctrl+B** on Windows and Linux) instead to
use the same shortcuts there, or choose another key under **Settings → Hotkeys → Terminal action key**.

Installing the package also adds three commands: `theta-ide` opens the desktop, `theta` is
`run_pipeline.py` (experiments, `theta component …` and `theta site …`), and `theta-tui` opens the
[terminal dashboard](THETA_TUI.md), which needs the `tui` extra and the **Theta MCP Server** plugin. None needs
the repository as its working directory.

On macOS and Linux, **Theta → Install 'theta' Command…** links the app's command into `~/.local/bin`. Add
that folder to your shell's `PATH` if needed. The embedded terminal uses the app's virtual environment by
default. Use `theta python`, `theta test` and `theta pip` to run Python, pytest and pip in that environment.

Theta writes `THETA.md` when it creates a workspace and refreshes the guide on the first use of a newer
version. Put your own agent instructions in `AGENTS.md` or `CLAUDE.md`. Use `theta docs path` to find the
guides and reference files included with the app.

### Installed, with a separate workspace

A workspace is any folder that holds your research (experiments, authored packages, datasets and results),
plus its `.thetaide/` state; `.thetaide/workspace.json` marks it. Create one with
`theta workspace init PATH`. Neither a source checkout nor an installed application (`pip install
"theta-ide[gui]"` from a built wheel) is a workspace. The command uses `THETA_WORKSPACE` if set and otherwise
finds a workspace by walking up from the working directory.

A workspace separates the two kinds of authoring work:

| Folder | Holds |
| --- | --- |
| `experiments/` | Experiment recipes and their folders' `_base.yaml` group defaults. `experiments/workflows/` holds workflows, which chain them |
| `components/` | Authored packages, one folder each whatever their kind, with their `configs/` profiles, rules and other assets |
| `overrides/configs/` | Your versions of config files that come with the app or an installed package |
| `overrides/resources/` | Entries you add for packages you did not write, such as `rules/` |
| `data/` | What the panels show: `data/datasets/`, `data/results/` and `data/discussion/` |
| `docs/`, `scripts/` | Notes and research scripts |

`theta workspace init` creates `experiments/` and `components/`. Theta creates the other folders when
you first save something there.

```bash
theta workspace init ~/research
cd ~/research
theta component install sb3-suite-2.0.0.zip   # Hub archives, dependencies first
theta mygroup/myexperiment
theta-ide --workspace ~/research
```

`scripts/verify_installed_distribution.py` builds this case end to end; see its docstring.

There is no server to start first. The status bar shows **Pipeline ready** once the training pipeline has
loaded. On macOS, a source checkout builds and opens its local app bundle with the Xcode Command Line
Tools (`xcode-select --install`). Allow notifications when macOS asks so the app can post under
**ThetaIDE** in Notification Center.

Startup restores the active experiment first. Other saved config tabs load their
forms when selected. You can edit while the active experiment validates; Run stays
disabled until that experiment passes validation and the local runner connects.
Saved run summaries load in the background. Settings categories and the terminal
and text editor web views initialize when opened.

ThetaIDE keeps its own files for a workspace in the workspace's `.thetaide/`. Small settings files, such as the
editor session in `settings.toml`, sit at its top. Everything else is in one of these folders:

| Folder | Holds |
| --- | --- |
| `archive/` | What stays until you remove it: `items/` (the Knowledge Base Archive), `components/` (retained packages and generated context), `retained_packages/` (installed packages you had edited, saved when Theta replaced them) and `backups/` |
| `logs/app/` | Desktop errors |
| `logs/history/` | Run records, and `jobs/` with the job database and job logs |
| `logs/clusters/` | Sync records, the sync queue and downloads in progress |
| `plugins/` | What app plugins save |
| `cache/` | Copies Theta rebuilds. You can delete it at any time |
| `running/` | Locks and working copies of what is running now |

Theta clears some of this itself. When a job starts, the logs of jobs that finished more than 30 days ago move to
the system Trash; change the number under **Settings → Training Pipeline → Job logs** (`training.job_log_days`, 0 keeps them
forever). A failed run also keeps its logs with its results. Each successful cluster sync
[deletes the downloads it no longer needs](../reference/CLUSTER_STORAGE.md#local-cleanup). Theta never empties the Trash.

Active component source, experiments, profiles, datasets and results live in the workspace. A full backup includes
those folders and `.thetaide/`.
See [Component development](COMPONENT_DEVELOPMENT.md) for the storage map.

The existing `--data-dir` option selects application data paths; it does not migrate existing research files
or establish an independent research-workspace lifecycle. IDE preferences and the selected theme are shared in `~/.config/thetaide/settings.toml`. Custom themes are also stored in `~/.config/thetaide/`.

In **Settings → Appearance → Typography**, choose a typography theme. It sets the
fonts, sizes and weights of all text in the app, and is saved as
`appearance.typography_theme`:

- **Theta** (`theta`) uses the platform's own fonts at Theta's standard sizes.
- **Editorial** (`editorial`) sets light [Source Serif 4](https://github.com/adobe-fonts/source-serif)
  headlines, tree group headings, documentation and metric values over
  [DM Sans](https://github.com/googlefonts/dm-fonts) interface text. Parameter names are readable
  and set in a quieter color; hover a renamed parameter to see its YAML key. Parameter values are set
  in [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) on underlined fields.
- **Terminal** (`terminal`) sets everything in [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono),
  with [VT323](https://github.com/phoikoi/VT323) for titles, headings, tree group headings and metric
  values, and shows parameters by their YAML keys.

Every explorer tree follows the typography theme: the **Explorer trees** text style sets its rows,
and **Tree group headings** its group folders.

Under **Customize theme**, select a **Text style** to change its **Font family**
and **Font size**. Sizes are relative to 100% display scale. Each typography theme
keeps its own changes, under `[appearance.typography.<theme>]`. **Reset theme**
restores the theme's choices for every text style.

For frontend development, enable **Settings → Appearance → Developer → Show Reload
button in footer** (`appearance.show_reload_button = true`). The **Reload** button
at the bottom right restarts the frontend with the same launch arguments to load
Python and UI code changes. It saves the session and pending configuration
autosaves and reconnects to background training. Unsaved editor prompts can cancel
the reload. You can also press **Ctrl+R** in the terminal that launched ThetaIDE.
See [Startup performance](../development/STARTUP_PERFORMANCE.md) for optional
launch/reload timings and the deferred-service lifecycle.

---

## 4. Install components

A fresh clone supplies the framework and built-in app support. Install research algorithms, models and
environments from the Theta Hub:

1. Open **Component Hub** with the globe in the sidebar or the globe button in **Components**.
2. Install **ThetaIDE Basics**. It brings Stable-Baselines3, d3rlpy, Gymnasium classic control, Atari and the
   basic network models.

Click the magnifying glass to search or use the kind tabs to narrow the results. The layout icon switches between
one column and a grid of up to three columns. To manage packages you already installed, turn on **Show installed components**
in the filter menu.

Managed components install into the application's `src/plugins/components/installed` and app extensions into `src/plugins/app/installed`, shared by every workspace; their profiles stay in the package. The workspace holds authored implementations, your experiments (`experiments/`), your versions of installed settings (`overrides/`) and datasets (`data/datasets/`). See [provider storage](../reference/PLUGIN_STORAGE.md). The
[Run your first experiment](FIRST_EXPERIMENT.md) guide continues from here.

Hub-installed files are read-only; make an independent model copy to change its implementation, or copy
its YAML profile to configure shared code. Both GUI and terminal workflows are described in
[Component development](COMPONENT_DEVELOPMENT.md). Uninstall and updates remain available through the Hub.

---

## 5. Verify the install

Core development tests use isolated fixtures; optional integration/training tests may require installed
components and datasets. Run:

```bash
pytest tests/ -m "not slow"
```

The GUI tests need a display. On a headless machine, run them with `QT_QPA_PLATFORM=offscreen`. Tests marked
`slow` may train for real; leave out `-m "not slow"` to include them. Skip conditions and dependencies vary by
test. Use the reported skip/failure reason when diagnosing a result rather than assuming a fixed failure count.

---

## 6. Troubleshooting

**The status bar shows "Pipeline unavailable".** The IDE is not running from the environment the pipeline
is installed in. Activate it, reinstall with `pip install -e ".[dev,gui]"`, and start the IDE again.

**Training fails with `ValueError: badly formed help string`.** You are on Python 3.14. Recreate the
environment with Python 3.11–3.13.

**A run fails because an agent, model or environment is missing.** Install it from the Hub (step 4). The
experiment's recipe names what it needs under `methods:`.

**A shortcut does nothing.** Your desktop or window manager may have claimed it (tiling window managers and some
laptops' media keys do). Rebind it in **Settings → Hotkeys**, or use the menu.

**`pip` warns that gymnasium has no extra `accept-rom-license`.** This is harmless: Gymnasium 1.x ships the
Atari ROMs without it.

**The status bar shows "Unexpected error".** A desktop action failed, and the IDE kept running. Training
runs in a separate runner, so jobs are unaffected. The full traceback is in `.thetaide/logs/app/desktop-errors.log`
in your workspace, beside the warnings of training runs; include it when you report the problem. If the IDE itself stops without a message, look
in `.thetaide/logs/app/desktop-faults.log`.
