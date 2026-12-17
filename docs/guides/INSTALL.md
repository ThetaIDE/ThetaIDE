# Installing ThetaIDE

This guide sets up the training pipeline and the desktop IDE in one virtual environment, then checks that
both work. For a tour of the IDE once it is running, press **F1** inside it.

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
| `gui` | The desktop IDE: PyQt6, PyQt6-WebEngine, psutil, pywinpty (Windows), and `arxiv` and `truststore` for the arXiv panel |
| `dev` | pytest (with coverage and timeouts), ruff, mypy, pre-commit, and the Optuna test dependencies |
| `optuna` | Optuna hyperparameter tuning and the Hydra Optuna adapter |
| `video` | pygame, vidmaker and OpenCV for rendering and recording |
| `tensorboard` | TensorBoard for the optional built-in viewer plugin |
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

From the repository root, with the environment active:

```bash
# macOS: automatically creates and opens the local app bundle
venv/bin/python -m frontend

# Windows/Linux:
python -m frontend
```

Installing the package also adds two commands: `theta-ide` opens the desktop, and `theta` is
`run_pipeline.py` (experiments, `theta component …` and `theta site …`). Neither needs the repository as its
working directory.

### Installed, with a separate workspace

A workspace is the directory that holds your research (`src/usr`: configuration, authored packages, datasets
and results) and its `.thetaide/` state. In a source checkout the checkout is its own workspace. An installed
application (`pip install "theta-ide[gui]"` from a built wheel) is never a workspace; the commands use the
working directory, or the directory `THETA_WORKSPACE` names:

```bash
mkdir ~/research && cd ~/research
theta component install sb3-suite-2.0.0.zip   # Hub archives, dependencies first
theta mygroup/myexperiment
theta-ide --workspace ~/research
```

`scripts/verify_installed_distribution.py` builds this case end to end; see its docstring.

There is no server to start first. The status bar shows **Pipeline ready** once the training pipeline has
loaded. On macOS, the command automatically launches the local app bundle so the Dock and Mission Control
associate the window with ThetaIDE instead of the Python interpreter.

Startup restores the active experiment first. Other saved config tabs load their
forms when selected. You can edit while the active experiment validates; Run stays
disabled until that experiment passes validation and the local runner connects.
Saved run summaries load in the background. Settings categories and the terminal
and text editor web views initialize when opened.

ThetaIDE stores local IDE state under `.thetaide/` by default: settings in `.thetaide/settings.toml`,
run records and the job queue under `.thetaide/runs/`, Hub cache in `.thetaide/cache/hub/`, and retained
component packages/context under `.thetaide/components/`. Active component source, YAMLs, datasets, and
experiment results also live elsewhere in the checkout; `.thetaide/` alone is not a complete research backup.
See [Component development](COMPONENT_DEVELOPMENT.md) for the storage map.

The existing `--data-dir` option selects application data paths; it does not migrate existing research files
or establish an independent research-workspace lifecycle. User-global preferences live in
`~/.config/thetaide/settings.toml`.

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

1. Open the **Components** tab and click the globe button at the top to open the Hub.
2. Install **ThetaIDE Basics**. It brings Stable-Baselines3, d3rlpy, Gymnasium classic control, Atari and the
   basic network models.

Managed components install into `src/plugins/components/installed` and app extensions into `src/plugins/app/installed`; their profiles stay in the package. `src/usr` holds authored implementations, your configurations and profile overrides (`src/usr/config`) and datasets (`src/usr/datasets`). See [provider storage](../reference/PLUGIN_STORAGE.md). The
README's [Run your first experiment](../../README.md#run-your-first-experiment) section continues from here.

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

**F1 does not open the documentation.** Your desktop or window manager has claimed F1 (tiling window managers
and some laptops' media keys do). Rebind it in **Settings → Hotkeys**, or use **Help → Documentation**.

**`pip` warns that gymnasium has no extra `accept-rom-license`.** This is harmless: Gymnasium 1.x ships the
Atari ROMs without it.

**The status bar shows "Unexpected error".** A desktop action failed, and the IDE kept running. Training
runs in a separate runner, so jobs are unaffected. The full traceback is in `.thetaide/logs/desktop-errors.log`
in your workspace; include it when you report the problem. If the IDE itself stops without a message, look
in `.thetaide/logs/desktop-faults.log`.
