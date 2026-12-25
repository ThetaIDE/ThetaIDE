# Headless plugins: the daemon host contract

`python -m frontend.daemon` runs ThetaIDE without a window. It knows nothing of what it serves. It provides a process, a workspace lock and a `HeadlessSession`, and hands them to plugins that declare a `headless` capability. The Theta MCP Server plugin is one: it serves the workspace's tools to agents and holds their changes for approval in the TUI.

## Declaring it

A plugin adds a capability of kind `headless` to its `.theta_component.json`, next to its `plugin` capability. The entry point names a Python file in the package and a factory in it:

```json
"capabilities": [
  {"id": "theta_mcp", "kind": "plugin", "entry_point": "__init__.py:ThetaMCPPlugin"},
  {"id": "theta_mcp", "kind": "headless", "entry_point": "daemon.py:HeadlessServer"}
]
```

The file must also be listed in `payload.implementations`. Discovery runs no code: the daemon reads the capability from the provider catalog and loads the module only for the plugins it serves.

## Which plugins run

By default, the daemon runs every installed plugin with a `headless` capability that is turned on. The rule is the window's plugin toggle (`plugin_enabled` in `frontend/daemon.py`): `THETA_ENABLED_PLUGINS`, then the user's `settings.toml`, then the plugin's `default_enabled`. `--plugin ID` (repeatable, by package or capability id) serves those plugins instead, whether turned on or not. The daemon holds a provider lease on them while it runs, so the Hub cannot replace a plugin in use.

## The factory

```python
class Service:
    @staticmethod
    def add_arguments(parser) -> None:          # optional
        parser.add_argument("--port", type=int)

    def __init__(self, session, workspace, data_dir, *, log, on_shutdown, options): ...
    def start(self) -> None: ...                # raise RuntimeError("why") when it cannot serve
    notes: list[str]                            # printed once it has started
    def stop(self) -> None: ...
```

- **`add_arguments(parser)`**: adds the plugin's own options to the daemon's command line, in an argument group named after the plugin. They appear in `python -m frontend.daemon --help`. Options are parsed together, so plugins must not reuse each other's or the host's names (`--workspace`, `--data-dir`, `--plugin`, `--stop`).
- **`session`**: the `HeadlessSession` (`frontend/headless_session.py`), the window-shaped surface the window's services back: runs, the selected experiment and its validation, launching, the job runner and the Hub client. It runs on the Qt thread. In the window, the same plugin gets the window's session from `PluginContext.ide_session()` (SDK 3.15), so one code path serves both.
- **`workspace`, `data_dir`**: the resolved workspace and the workspace's state folder (`<workspace>/.thetaide` by default). A plugin keeps its own files under `plugins/<its id>/` in it.
- **`log(message)`**: prints to the daemon's console.
- **`on_shutdown()`**: asks the daemon to stop. It is safe to call from any thread: it only sets a flag, which the host checks on the Qt thread.
- **`options`**: the parsed `argparse.Namespace`, with the host's options and every plugin's.
- **`start()`**: begins serving. If it raises `RuntimeError`, the daemon stops the plugins already started, prints the message and exits with status 1.
- **`stop()`**: called once, in reverse start order, when the daemon stops. A stop must not stop training: runs belong to the job runner.

## The host

- One daemon per workspace: a `QLockFile` at `.thetaide/running/daemon.lock`.
- While it runs, `.thetaide/running/daemon.json` records `pid`, `workspace`, `plugins` and `started`. `python -m frontend.daemon --stop` reads it and sends SIGTERM, without loading Qt or any plugin. A record left by a daemon that died is removed by the next `--stop`.
- Ctrl+C, SIGTERM, `--stop` and any plugin's `on_shutdown` stop it the same way.

Tests: `tests/test_daemon_host.py` (the host) and `test_the_plugin_declares_a_headless_capability_with_its_own_daemon_options` in the Theta MCP plugin's tests.
