# Command-Line Workflows

The desktop and terminal use the same experiment pipeline. In a new shell, activate
the virtual environment from the [installation guide](INSTALL.md#2-install) before
running `theta --help` or `theta launch --help`.

On macOS and Linux, use **Theta → Install 'theta' Command…** to run `theta` from any
folder without activating the environment. The app links the command into
`~/.local/bin`. Include that directory in your shell's `PATH`.

## Workspaces

Theta finds the workspace containing your current directory. Set `THETA_WORKSPACE`
to use another workspace. `theta python`, `theta test`, and `theta pip` use Theta's
Python environment.

```bash
theta workspace init PATH
theta docs path
```

The workspace's `THETA.md` describes its layout and commands.
The [installation guide](INSTALL.md) covers launch and workspace setup.

## Running Experiments

Pass a recipe selector such as `<group>/<experiment>` to `theta launch`. It matches
the YAML path under the workspace's `experiments/` with the file extension removed. Include
any intervening subfolders. The [first experiment guide](FIRST_EXPERIMENT.md) shows
how to install the packages for this example.

```bash
theta launch theta_validation/success/online_smoke total_timesteps=2000 seed=1
theta runs list
theta runs scores theta_validation/success
```

A launch validates the recipe first and stops with any problems it finds. Use `theta validate` to check a recipe
without launching it. `theta runs scores` shows each method's last and best `eval/reward`, averaged over its seeds,
for every run in a folder. Add `--metric COLUMN` for another column of `metrics.csv`.

Command-line runs with the same result ID replace that run's artifacts. Pass
`experiment_id=<new name>` to keep a separate result. Repeated-seed runs get their
own stamped folder. In the IDE, enable **Timestamp experiment** for separate launches.

## Plotting and sweeps

Choose plotters in **Figures and Tables** or in the recipe's `plots` block. Use
`theta launch <group>/<experiment> plot_only=true` to regenerate the configured
figures and tables for saved results.

For a sweep, install a tuner component, select it in the recipe's `tuning` block,
and declare each method's search ranges under `tune`. Launch the recipe with
`theta launch`. If the selected tuner supplies a dashboard, use `dash=true` at
launch or `dash_only=true` for a saved sweep. The [local tuning guide](LOCAL_RL_TUNING.md)
has runnable examples.

## Components and cluster jobs

Use `theta component --help` for inspection, configuration, export, and installation.
The [component development guide](COMPONENT_DEVELOPMENT.md) walks through an editable
workspace copy. Use the [cluster jobs guide](CLUSTER_JOBS.md) to configure a site,
submit a job, and sync its results.

## Screenshots

`theta screenshot PANEL -o FILE.png` saves a picture of a panel, showing the current workspace, without opening the
app. Your settings, session and jobs are left alone.

```bash
theta screenshot config --open <group>/<experiment>
theta screenshot results --open <group>/<run> --tab Files --theme "Theta Light"
```

For a state the options cannot reach, such as an open dialog, use `preview()` and `settle()` from
`frontend.screenshot` in a script run with `theta python`.

## Settings presets

`theta preset export PATH --name NAME` writes your settings as a preset file that anyone can apply from
**Settings → Workspaces**. Repeat `--group` to choose what it carries; the default leaves out the training resources,
which suit one machine. `theta preset check FILE` reports, as JSON, whether a file is a preset Theta can apply and
what it carries. See [settings presets](SETTINGS_PRESETS.md).
