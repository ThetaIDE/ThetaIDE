# Component development from the GUI or terminal

Theta keeps authored research code in the workspace's `components/` folder, one folder per package, managed packages in the application's `src/plugins/components/installed/<package-id>`, bundled providers in `src/plugins/components/bundled`, your experiments in the workspace's `experiments/`, and your versions of installed settings in its `overrides/configs/`. Package profiles are read from their package and are not copied into the workspace. See [the native storage contract](../reference/PLUGIN_STORAGE.md) for ownership, explicit manifests and package-relative exports.

## Where to make a change

| You want to | Edit |
| --- | --- |
| Try an idea or build research code for this workspace | A package in the workspace: a scaffold, or a copy made with `component copy` |
| Build a package to share, in a repository of its own | A linked package folder: see [Build a package in your own repository](#build-a-package-in-your-own-repository) |
| Change a package published on the Hub | Its source in the sibling `theta-plugins` repository, then [release it](../development/THETA_HUB_RELEASE_WORKFLOW.md) |
| Change only settings | Your version of the file under the workspace's `overrides/configs/`: **Edit your version** on the component's page, or `theta component config override SELECTOR` |

Never edit `src/plugins/components/installed`. Those are read-only runtime copies that updates replace.

The desktop and terminal share headless component services in `src/app/components/`, the path policy in `src/app/workspace.py`, and existing services in `src/app/services/`.

## Inspect and copy

Run these commands in the Python environment used by Theta:

```bash
python run_pipeline.py component list
python run_pipeline.py component inspect blendrl
python run_pipeline.py component copy blendrl my_blendrl --name "My BlendRL"
python run_pipeline.py component inspect my_blendrl
python run_pipeline.py component context my_blendrl
```

Successful operations emit JSON on stdout. Handled operation failures end with a JSON error on stderr and return exit status 2; libraries may also emit diagnostic lines on stderr. Invalid command syntax uses normal argparse help/errors. Inspection reports installed component identity, active source, manifest, profiles/selectors, dependencies, parent provenance, a digest of Python source files, protection, and literal registration locations. It parses Python without executing component code. `list` lists installed manifests, not every remote or retained uninstalled package.

Independent copying assigns a new runtime identity, remaps supported imports/selectors/schema paths, preserves owned profiles/assets, and leaves shared dependencies as references. The copy is immediately editable in the existing active research directories. The GUI's Deep Copy calls the same operation. Copying currently supports directory-based models with safely transformable registrations/imports. Other kinds and unsupported layouts fail clearly; arbitrary Python refactoring is not attempted.

Edit the active files under `components/my_blendrl/` with an editor or coding agent. Fresh experiment processes load saved changes. Packages retained under `.thetaide/archive/components/packages/` are snapshots, not synchronized working copies. Generated context lives under `.thetaide/archive/components/context/`, outside protected Hub payloads.

## Configure

Use a profile path returned by `copy` or reported by `inspect`; names vary by package. These examples assume `model/my_blendrl/default`:

```bash
python run_pipeline.py component config show model/my_blendrl/default
python run_pipeline.py component config set model/my_blendrl/default hidden_sizes='[128,128]'
python run_pipeline.py component config validate model/my_blendrl/default
python run_pipeline.py component config copy model/my_blendrl/default model/my_blendrl/wide
```

`config set` applies dotted `KEY=YAML` assignments and serializes the mapping while retaining opening comments, including Hydra package directives. Use a text editor to retain internal formatting/comments. Hydra command-line operators such as `+` and `~` belong on experiment invocations, not on `config set` keys.

A YAML copy still references shared code; a component copy creates an independent implementation. Copy operations refuse existing destinations. CLI config paths accept selectors (`model/my_blendrl/default`, `experiment/group/run`), `experiments/...` and `overrides/configs/...` paths, or absolute YAML paths within those folders; directory and symlink escapes are rejected.

Hub originals are read-only in shared editing operations and retain filesystem protection. Your versions and component copies are editable. GUI config saves and Copy YAML call the same file/protection services. The Components panel offers package removal for managed installations and keeps authored component source and profiles in the workspace.

## Validate and run

Select the copied profile in an ordinary experiment YAML, through the GUI, or with an override:

```bash
python run_pipeline.py component validate-experiment benchmarks/cartpole \
  ++methods.ppo.model=my_blendrl/default
python run_pipeline.py benchmarks/cartpole \
  ++methods.ppo.model=my_blendrl/default dry_run=true
python run_pipeline.py benchmarks/cartpole \
  ++methods.ppo.model=my_blendrl/default
```

Replace the example experiment and method with existing ones. `validate-experiment` uses the existing pipeline composition/preflight and reports effective method model parameters and implementation sources after launch overrides. It starts no training. Experiments may set only what the component [declares](../reference/CONFIG_LANGUAGE.md). Profile validation checks YAML, static model registration/identity, and the component's JSON Schema. Static preflight does not test forward-pass shapes or arbitrary runtime behavior; use component tests and a fresh-process run as well. Dynamic registration layouts may require manual runtime verification.

For scripts/tests, `--root` selects an existing checkout layout without creating or migrating a project. Place it before the command:

```bash
python /path/to/Theta-IDE/run_pipeline.py component --root /path/to/existing-checkout inspect my_blendrl
```

`python -m src.app.components` is the equivalent headless module entry point. Existing experiment launch syntax is unchanged.

## Build a package in your own repository

A package can live in any folder, such as a Git repository of its own. You author it there, link it into a
workspace to run it, and export an archive when you release it. This walkthrough builds a telemetry sink
with a desktop panel; [the monitor contract](../reference/MONITOR_CONTRACT.md#telemetry-sinks) describes sinks.

1. **Scaffold.** `new` creates the package folder, or adds a capability to the package already there. It
   needs no workspace.

   ```bash
   theta component new telemetry_sink relay --path ~/code/theta-relay/relay
   theta component new plugin relay --path ~/code/theta-relay/relay
   ```

   The folder holds `.theta_component.json` (one `telemetry_sink` and one `plugin` capability, SDK
   `>=3.8,<4`), `sink.py`, `panel.py` and the panel's `plugin.json`. Declare the libraries the code imports
   under `dependencies.pip`.

2. **Link.** From inside a workspace, `link` records the folder in the workspace's
   `.thetaide/linked_packages.json`, which stays on this machine. Theta reads a linked package live from its
   folder, as an authored package: edits take effect at the next launch, and every launch runs a private
   copy. Discovery does not follow a symlinked package folder; it reports one and asks you to link it.

   ```bash
   theta component link ~/code/theta-relay/relay
   ```

3. **Run.** Add an instance to an experiment, from **Add Overrides → Destinations** in the desktop or in
   YAML, and launch it. The panel appears in **Settings → Plugins**.

   ```yaml
   telemetry:
     sinks:
       relay: {}
   ```

   If the component comes from a paper, list it under [`references`](../reference/REFERENCES.md) in the manifest.

4. **Check.** `check` runs the installer's checks without installing: the manifest, SDK-only imports and
   undeclared libraries. It exits with status 1 when it finds problems, so CI can run it.

   ```bash
   theta component check ~/code/theta-relay/relay
   ```

5. **Export.** `export` takes a package ID or folder and keeps the declared version and author.
   `--version` releases a new version and updates the source manifest to match.

   ```bash
   theta component export relay --out dist/relay-0.1.0.zip
   theta component export relay --out dist/relay-0.2.0.zip --version 0.2.0
   ```

   Anyone can install the archive with `theta component install relay-0.1.0.zip` or **File → Install
   Package from Archive…**. Before installing the archive into the workspace you author it in, run
   `theta component unlink relay`, since a package ID has one owner.

   `check` also takes the archive itself (`theta component check dist/relay-0.1.0.zip`), which is what
   the Hub runs on a submission.

6. **Submit to the Hub.** Host the archive on any https URL, such as a release asset of your
   repository, and open a pull request on the Hub that adds a registry entry with its URL and SHA-256.
   The Hub's CI downloads the archive, verifies the hash and runs `check` on it; a maintainer reads the
   code before merging, since a package runs with its users' permissions. The Hub's README lists the
   entry's fields. Theta refuses to install a downloaded release whose entry names no SHA-256.

## Export and lifecycle

```bash
python run_pipeline.py component export my_blendrl --out my_blendrl.zip
```

Export keeps the package's declared version and author; `--version` releases a new version and updates
an authored package's manifest to match.

Copying, editing, and exporting do not publish anything. Production publication remains a separate operation following [the release workflow](../development/THETA_HUB_RELEASE_WORKFLOW.md).

Uninstalling a Hub component removes its installed source and any obsolete saved Hub-source snapshot. Installing it again downloads the published Hub archive. Hub package source is read-only and updates replace it; edited YAML profiles are preserved separately. Make an independent component copy to develop editable source.

Private component copies retain their saved source for offline reinstall. A retained private snapshot is not an editable live source folder. From a terminal, `component install ARCHIVE.zip` installs or updates from a local archive and `component uninstall ID` removes a managed package. Browsing the Hub and Hide are GUI actions; the Hub uninstalls installed packages and never deletes your own components.

## Current storage map

Workspace paths are relative to the workspace; application paths to the application:

| What | Location |
| --- | --- |
| Authored packages of every kind (models, algorithms, environments, data modules, evaluators, plotters, objectives, monitors, tuners, sites, desktop panels) | `components/<package>/`, with the package's own profiles in its `configs/` and its auxiliary sources and assets beside them |
| Managed research packages | `src/plugins/components/installed/<package-id>/` |
| Symbolic rules and ruleset-owned predicate code | `resources/rules/<environment>/<ruleset>/` in the package that needs them; `overrides/resources/rules/...` for rules you add to an installed package |
| Experiment recipes and group defaults | `experiments/<group>/...`; the selector is the path without `.yaml` |
| Workflows | `experiments/workflows/<group>/...` |
| Your versions of config files from the application or an installed package | `overrides/configs/<group>/...`; the defaults stay in their package's `configs/`. Settings of a package you author, such as your cluster's site variants, belong in that package |
| Local datasets | `data/datasets/`, or explicitly configured data paths |
| Research outputs | `data/results/` (logs, plots, checkpoints, exports and related outputs) |
| Managed GUI plugins | `src/plugins/app/installed/<id>/`; custom data directories hold state, not new source installs |
| Built-in GUI plugins | `src/plugins/app/bundled/` |
| Retained component packages, collection state and generated context | `.thetaide/archive/components/`: `packages/`, `collection.json`, `context/` |
| Hub cache | `.thetaide/cache/hub/` |
| IDE run records and queue | `.thetaide/logs/history/` (queue DB at `jobs/jobs.db` in it) |
| The workspace's editor session | `.thetaide/settings.toml` |
| User-global preferences and custom themes | `~/.config/thetaide/settings.toml`, `.appearance.json` beside it |

Backing up `.thetaide/` alone misses research packages, authored files, configurations, datasets and results. Package storage is unified by ownership and capability metadata; update maintained source packages, build their native archives and install normally. No workspace migration is needed.

Read-only file modes and IDE write guards protect Hub originals from ordinary edits. The account owning the files can change permissions or replace them; this is not a privileged store or plugin sandbox.

## Logic resources

Rules are a [workspace resource](../reference/COMPATIBILITY_REQUIREMENTS.md#workspace-resources): a package that needs
rules ships them in its own `resources/rules` and declares the folder. Rule pickers list the complete rulesets of every
declaring package and those in `overrides/resources/rules` by their full ID, such
as `cartpole/anticipatory_v1`. The open button opens the selected ruleset's folder.

Each ruleset contains the usual `clauses.txt`, `preds.txt`, `neural_preds.txt`,
`consts.txt`, `bk.txt` and optional `blender_clauses.txt`. A `ruleset.yaml` may set
`format_version: 1` and `valuation: valuation.py`. This loads predicate functions
from a file inside the ruleset; otherwise the environment's valuation module is
used. Copy a ruleset directory under a new name to create editable user rules
without modifying a Hub-owned resource.

Author rules inside the component that uses them. To add rulesets to a package you installed, put them under
`overrides/resources/rules/`: updates replace only the package's own rules, and uninstalling never removes yours.
