# Project agent guidance

Theta-IDE is a general-purpose research IDE and experiment pipeline. The core owns configuration, orchestration, the interface and component discovery. Algorithms, models, environments, datasets and runners belong in components.

- **No branches on a component.** Core code never tests for a particular plugin, algorithm, model or environment. Add a generic interface, or declare it in the component's manifest.
- **SDK only.** Components import from `src.app.api`, never from other `src.app` modules, `frontend` or another package's files. Installs and exports reject the rest. See [the SDK](docs/reference/SDK.md).
- **No legacy support.** Change formats and names cleanly, without aliases, fallbacks or migration code.
- **One home per setting.** Reject unknown keys; don't add fallback chains.
- **Where to edit components.** Author in a workspace, a folder outside this checkout (`theta workspace init PATH`). Change Hub packages in the sibling `theta-plugins` repository. Never edit `src/plugins/components/installed`. See [the component guide](docs/guides/COMPONENT_DEVELOPMENT.md#where-to-make-a-change).
- **Tests.** `python scripts/run_tests.py` runs the test files for the code you changed, in parallel, one file per pytest process; name files to run only those. Use it instead of a shell loop. A run of many files takes minutes, so start it in the background rather than sleeping until it ends. Tests read only `tests/fixtures`, never the user's workspace. See [running tests](CONTRIBUTING.md#running-tests).
- **No one-off scripts** in the repository. Run experiments with `python run_pipeline.py <experiment>`. `scripts/` holds only tools for maintaining Theta; scripts that analyze the user's research go in their workspace's `scripts/`.
- **One config language.** `src/app/verifier` alone decides whether an experiment is valid. Add a core setting to `src/app/verifier/language.py` and read it in the core; a component declares its settings in its manifest. The GUI shows the verifier's problems and never judges a config itself. See [the config language](docs/reference/CONFIG_LANGUAGE.md).
- **Look at interface changes.** `python run_pipeline.py screenshot PANEL -o FILE.png` pictures a panel of this checkout without opening the app; `--help` lists its options. Use it instead of writing a window script.
- **Config UI** changes follow [the shared form conventions](docs/reference/CONFIG_PARAMETER_FORMS.md).
- **Hub releases** follow [the release workflow](docs/development/THETA_HUB_RELEASE_WORKFLOW.md).
- **Nothing personal in Git.** The user's research lives in their workspace, outside this checkout; the checkout is never a workspace. Keep personal research, data, usernames, hosts and paths out of code, tests and `docs/`.
- **Documentation** about Theta goes in the matching folder under `docs/` and is linked from [the index](docs/README.md). Documentation about the user's research, data or clusters goes in the workspace's `docs/`, or in the component's own `docs/` folder. Change the in-app help in `src/plugins/app/bundled/documentation/content.py` when users would notice the change.
