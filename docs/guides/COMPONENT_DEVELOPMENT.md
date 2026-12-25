# Component development from the GUI or terminal

How to create, change, check and share a package. [The authoring guide](../development/COMPONENT_PLUGIN_GUIDE.md) says what each kind of component implements, and [the package format](../reference/PLUGIN_STORAGE.md) defines the manifest.

## Where to make a change

| You want to | Edit |
| --- | --- |
| Try an idea or build research code for this workspace | A package in `components/`: a scaffold, or a copy made with `component copy` |
| Build a package to share, in a repository of its own | A [linked package folder](#build-a-package-in-your-own-repository) |
| Change a package published on the Hub | Its source in the sibling `theta-plugins` repository, then [release it](../development/THETA_HUB_RELEASE_WORKFLOW.md) |
| Change only settings | Your version under `overrides/configs/`: **Edit your version** on the component's page, or `theta component config override SELECTOR` |

Never edit `src/plugins/components/installed`: updates replace those read-only copies.

## Inspect and copy

```bash
theta component list
theta component inspect blendrl
theta component copy blendrl my_blendrl --name "My BlendRL"
```

Commands print JSON. A failure ends with a JSON error on stderr and exit status 2. `inspect` reports the package's source, profiles, dependencies and registrations without running its code.

`copy` (the GUI's **Deep Copy**) creates an independent, editable package in `components/`, with its imports, selectors and profiles renamed. Dependencies stay shared. It supports directory-based models and refuses anything it cannot rename safely.

## Configure

Use a profile path that `copy` or `inspect` reports:

```bash
theta component config show model/my_blendrl/default
theta component config set model/my_blendrl/default hidden_sizes='[128,128]'
theta component config validate model/my_blendrl/default
theta component config copy model/my_blendrl/default model/my_blendrl/wide
```

`config set` keeps only the comments at the top of the file; use an editor to keep the others. It takes no Hydra operators such as `+` or `~`. Copying a profile still shares the code; copying the component does not.

## Run

Select the profile in an experiment, or with an override. A launch validates first, and each launch loads your saved code:

```bash
theta launch benchmarks/cartpole ++methods.ppo.model=my_blendrl/default
```

`theta component validate-experiment` takes the same arguments and reports each method's effective parameters and source without training. No static check covers tensor shapes or runtime behavior, so run the component's own tests too. `component --root PATH` works on another workspace.

## Build a package in your own repository

This walkthrough builds a [telemetry sink](../reference/MONITOR_CONTRACT.md#telemetry-sinks) with a desktop panel.

1. **Scaffold.** `new` creates the folder, or adds a capability to the package already there. Declare the libraries your code imports under `dependencies.pip`, and any paper under [`references`](../reference/REFERENCES.md).

   ```bash
   theta component new telemetry_sink relay --path ~/code/theta-relay/relay
   theta component new plugin relay --path ~/code/theta-relay/relay
   ```

2. **Link** it from inside a workspace. Edits take effect at the next launch. A symlink in `components/` is not followed.

   ```bash
   theta component link ~/code/theta-relay/relay
   ```

3. **Run.** Add an instance from **Add Overrides → Destinations** or in YAML, and launch. The panel appears in **Settings → Plugins**.

   ```yaml
   telemetry:
     sinks:
       relay: {}
   ```

4. **Check** the manifest, SDK-only imports and undeclared libraries. It exits with status 1 on problems, and also takes an archive.

   ```bash
   theta component check ~/code/theta-relay/relay
   ```

5. **Export.** `--version` releases a new version and updates the manifest to match.

   ```bash
   theta component export relay --out dist/relay-0.2.0.zip --version 0.2.0
   ```

   Install an archive, after the packages it depends on, with `theta component install ARCHIVE.zip` or **File → Install Package from Archive…**. In the workspace where you author it, run `theta component unlink relay` first: a package ID has one owner.

6. **Submit to the Hub.** Host the archive on any https URL and open a pull request on the Hub with its URL and SHA-256. The Hub's CI runs `check`, and a maintainer reads the code before merging.

Exporting never publishes. `theta component uninstall ID` removes an installed package; your own components and your versions of settings stay.

## Storage map

Workspace paths are relative to the workspace, `src/` paths to the application:

| What | Location |
| --- | --- |
| Packages you author, with their profiles and assets | `components/<package>/` |
| Installed packages | `src/plugins/components/installed/<package-id>/` |
| Installed and built-in desktop plugins | `src/plugins/app/installed/<id>/`, `src/plugins/app/bundled/` |
| Recipes and group defaults; workflows | `experiments/<group>/`; `experiments/workflows/<group>/` |
| Your versions of installed settings | `overrides/configs/<group>/` |
| Rules | `resources/rules/<environment>/<ruleset>/` in a package; `overrides/resources/rules/` for ones you add to an installed package |
| Datasets; results | `data/datasets/`; `data/results/` |
| Run records and the queue; archived packages; cache | `.thetaide/logs/history/`; `.thetaide/archive/components/`; `.thetaide/cache/` |
| Your preferences and themes | `~/.config/thetaide/` |

Backing up `.thetaide/` alone misses your components, experiments, data and results.

## Logic resources

A package that needs rules ships them in `resources/rules` and [declares the folder](../reference/COMPATIBILITY_REQUIREMENTS.md#workspace-resources). Rule pickers list every ruleset by its full ID, such as `cartpole/anticipatory_v1`.

A ruleset holds `clauses.txt`, `preds.txt`, `neural_preds.txt`, `consts.txt`, `bk.txt` and optionally `blender_clauses.txt`. Its `ruleset.yaml` may set `format_version: 1` and `valuation: valuation.py` to load predicate functions from the ruleset; otherwise the environment's are used. To change an installed ruleset, copy its folder under a new name in `overrides/resources/rules/`, which updates and uninstalls never touch.
