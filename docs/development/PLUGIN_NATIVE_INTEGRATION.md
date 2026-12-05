# Native provider integration checks

Provider verification covers the full source-package workflow: validate declarations,
build archives, install into a disposable workspace, execute selected providers,
and exercise editable copies, export, update and uninstall. Maintained source
packages live in the sibling `theta-plugins` repository. The public package and
ownership contract is documented in [PLUGIN_STORAGE.md](../reference/PLUGIN_STORAGE.md).

## Repeatable checks

Use the source revision and IDE branch that match the release you are testing. The package
builder validates the complete source inventory, even when `--only` selects a subset to build.
From the parent directory containing the two repositories:

```sh
cd theta-plugins
../Theta-IDE/venv/bin/python scripts/package_plugins.py --validate-only
../Theta-IDE/venv/bin/python scripts/package_plugins.py --output /tmp/theta-native-dist
../Theta-IDE/venv/bin/python -m pytest tests/test_native_integration.py -q --disable-warnings
```

The integration suite builds and installs every actual archive, then tests lazy
headless listing, all declared imports, resource/rules resolution, workspace
config precedence, independent editable copies, edit/export/reinstall/update,
transaction failure recovery, uninstall/archive/restore, every scaffolding kind,
experiment dependency exports, all four real paradigm workers, checkpoints,
a real Optuna trial/checkpoint promotion, native two-seed objective and replicate
workers, Slurm command construction and Obsidian activation.
Dependencies come from the existing IDE environment; tests do not download them.

The IDE regression command (from `Theta-IDE`) is:

```sh
for file in tests/test_native_contract.py tests/test_sdk_boundary.py \
  tests/test_component_exporter.py tests/test_component_development.py \
  tests/test_provider_app_plugins.py tests/test_scheduler_components.py \
  tests/test_tuner_components.py tests/test_validation.py; do
  QT_QPA_PLATFORM=offscreen venv/bin/python -m pytest -q -p no:cacheprovider "$file" || break
done
```

These are targeted integration checks. They do not replace the complete desktop
and scientific test suite. Run tests against disposable workspaces; preserve the
checkout's installed packages, authored implementations and active configs.

## Deliberately retained contracts and limits

Maintained packages use package format v3 and import host functionality through
`src.app.api`. Package-qualified checkpoint targets resolve through their installed
package in the selected workspace. Use the [SDK reference](../reference/SDK.md) and
[provider storage contract](../reference/PLUGIN_STORAGE.md) when checking imports,
archive layout, and checkpoint ownership.

Full MIMIC experiments require external clinical data/checkpoints. Atari,
MuJoCo/robotics and DOOM require their own runtime assets/services; headless class
loading does not exercise their complete simulations. Interactive DOOM and
Antigravity browser services and remote Slurm submission were not executed. Short
training runs prove installation/execution/checkpoint paths, not convergence or
scientific result equivalence. GUI tests require a compatible Qt environment. Optional provider tests require
the matching native packages; isolated integration tests install their fixtures
into disposable workspaces.

No dependency solver or environment manager was added. Filesystem transactions
do not undo pip side effects. External editors may bypass runtime leases.
Historical pre-native installed copies in this checkout are intentionally not
made discoverable by automatic fallback; rebuild/install maintained native
archives into the workspace where they are wanted. The local artifact builder
never performs that installation automatically.
