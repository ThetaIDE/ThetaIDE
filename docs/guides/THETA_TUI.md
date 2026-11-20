# ThetaIDE TUI

`tui/` is a terminal dashboard for the **Theta MCP Server** plugin. It talks to the same MCP server that Claude Code, Codex and other agents use, so you can:

- browse and filter runs, with each run's metrics, live output and config;
- plot any metric for up to 8 runs at once in the terminal, with smoothing, a log axis and a min/max band;
- monitor what is training: progress, headline curves, and an alert when a run finishes or fails;
- compare, plot, launch, wait for and stop runs;
- call **every** tool the server offers, through a form built from the tool's schema;
- watch a live feed of every agent's tool calls: who called what, with which arguments, and how it went.

It has no LLM of its own. Run your agent in a ThetaIDE terminal, or anywhere that can reach the server, and watch it from the TUI.

## The Textual port

`frontend/tui/` is a Python port of this TUI, built on [Textual](https://textual.textualize.io/). It runs from ThetaIDE's own virtualenv, so it needs no Node.js. It reads the daemon's announcement files and stops the daemon in the same way as the Python code, and it uses the window's metric catalog (`frontend/results/metrics_catalog.py`) directly rather than keeping a copy. It draws like the Ink TUI: the terminal's own colors and background (an ANSI theme, no painted surfaces), one header line with the tabs on the left and the server on the right, and no animations: switching tabs swaps the view in one frame.

It redraws only what changed. A Monitor poll that brings new points repaints just the charts and cards whose values moved, without laying the screen out again (about 6 kB at 200×60, where it was a 42 kB full redraw); the clock repaints one card only when its text changes. A poll that brings nothing new writes nothing.

```bash
.venv/bin/pip install -e ".[tui]"     # textual and httpx
.venv/bin/python -m frontend.tui      # same options as theta-tui: --workspace, --url/--token, --launch, --launch-window, --no-bell; plus --light/--dark and --charset
.venv/bin/python -m frontend.tui call list_runs '{"limit": 5}'
.venv/bin/python -m frontend.tui stop
```

All five tabs are ported: **Runs** (filter, marks, the metrics, plot, output, config and figures panes, compare, wait, stop, PNG plots with `P`), **Monitor** (run strip, cards, the sectioned grid of live charts, overlay, seeds as their mean or one chart each, the bell), **Tools** (a form built from each tool's schema, with the same field syntax as below), **Activity** (the feed and each call's detail) and **Configs** (read, validate, launch, edit in `$EDITOR`), plus the daemon's approval prompt, the `:` launcher, and `gg` `G` `gt` `gT`. `?` lists the keys.

Everything works from the keyboard. There is no key footer, so the bottom line stays free for messages: `?` lists the keys for every tab. The focused pane shows a bar on its left. Every list and text pane takes vi's motions: `j` `k`, `gg` `G`, Ctrl-d Ctrl-u, Ctrl-f Ctrl-b (or PgDn PgUp, Space). Enter or `l` steps into a row or the pane beside a list, and Esc, `h` or ← steps back. In Runs, Enter steps from the list into the selected pane. The metrics table lists a run's metrics by the Monitor's sections (eval, train, losses…), one row per metric: for a multi-seed run the mean ± std of the seeds' last values, the lowest and highest any seed reached, and the points per seed × seeds. It is built from the same curves as the plot, so no metric or seed is left out. Enter or `p` plots the metric under the cursor. The plot pane lists the run's metrics beside the chart, by section, with the plotted one marked. In the plot, `j` `k` choose the metric in the table's order and `b` toggles the min/max band; `h` steps into the list, where `j` `k` plot each metric as you move and `l` or Enter steps back into the plot. In both, `e` shows a multi-seed run as each seed or as their mean. Output, config, compare results, call details, tool results, the approval diff and the key list all scroll with these keys.

It differs from the Ink TUI in a few keys. From the run list, `[` `]` choose the plotted metric, `L` toggles the log axis and `s` steps through smoothing levels (Ink: `y`, `s`/`S`). There is no `--full-redraw` flag, because Textual redraws only what changed. Its Monitor keeps its fetch state out of Textual's `loading` reactive, which would cover the whole view with a spinner on each poll; `tests/test_theta_tui.py` checks that a live refresh neither does that nor lays the screen out.

Light terminals and fonts without braille (`frontend/tui/look.py`). The views color text with the terminal's ANSI names, chosen for a dark background. On a light background the TUI uses Textual's light ANSI theme and adds a line filter that swaps the foreground colors that would not read there (yellow, cyan, green, white and the bright variants) for darker 256-color ones, everywhere at once. Text on its own background, such as the cursor, is left alone. The background is taken from `--light`/`--dark`, then `THETA_TUI_BACKGROUND=light|dark`, then by asking the terminal (OSC 11, followed by a DA1 query so that no late reply arrives as keypresses), then `COLORFGBG`; with no answer it is dark. Charts are drawn in braille unless `--charset blocks` (quadrant blocks, 2×2 per cell) or `--charset ascii` is chosen, or `THETA_TUI_CHARSET`. In xterm, whose default font has no braille, the default is `blocks`. With `ascii`, sparklines use `_.-=^`.

Tests: `tests/test_theta_tui.py` covers the logic and drives the app with Textual's Pilot against an in-memory server (`tests/tui_fake_server.py`). `tests/test_theta_tui_e2e.py` (marked `slow`) runs the client against a real daemon in a temporary workspace and `HOME`, as `tui/test/e2e.test.ts` does, and is skipped when the Theta MCP plugin is not installed.

## Requirements

- Node.js 22 or newer.
- ThetaIDE with the **Theta MCP Server** plugin from the Component Hub. The activity feed and workspace discovery need a version of the plugin that serves `/mcp/activity`. Older versions still work for runs and tools.

## Build and run

```bash
cd tui
npm install
npm run build
node dist/cli.js            # or: npm link, then theta-tui
```

`npm run dev` runs it from source, `npm test` runs its tests, and `npm run bench` times a busy Monitor redraw, `npm run bench:runs` the Runs tab with many runs, (30 charts at 200×60: CPU and bytes written per frame; add `-- --incremental` for the TUI's own setting). `test/e2e.test.ts` starts a real daemon (`.venv/bin/python -m frontend.daemon`) with the installed Theta MCP plugin. It runs in a temporary workspace with a temporary `HOME` on a free port, so it never touches your configs or a running daemon. It checks multi-seed runs, `compare_runs`, the activity feed's call detail and stopping the daemon. It is skipped when `.venv` or the plugin is missing.

## Drawing

The TUI is built on [Ink](https://github.com/vadimdemedes/ink) (React for the terminal). Ink turns the whole screen into text on every update, so the TUI keeps updates rare and small:

- it runs React's production build (`NODE_ENV=development` keeps the development build, which checks more but costs about as much again);
- it writes only the lines that changed: a Monitor tick sends a few hundred bytes instead of the whole screen (about 20 kB at 200×60). `--full-redraw` rewrites the whole screen each time, in case a terminal shows leftovers;
- the Monitor redraws for its clock only when the elapsed time's text changes (each second for the first minute, then each minute), and its charts redraw only when their curves, size or focus change.

A full Monitor at 200×60 costs Ink about 50–60 ms per draw. It draws when curves refresh (every 5 s while a run trains) and on key presses.

## Finding the server

The TUI tries, in order:

1. `--url` and `--token`;
2. `THETA_MCP_URL` and `THETA_MCP_TOKEN`, which ThetaIDE sets in the terminals it opens;
3. the private file a running server writes for its workspace: `~/.config/thetaide/servers/<id>.json` (mode 600, removed when the server stops);
4. the fixed address (**Settings → Theta MCP Server → Keep the same address**): port 47321, with the token in `~/.config/thetaide/mcp_token`.

`--workspace` chooses the workspace. By default the TUI picks it the same way ThetaIDE does from the current directory.

If no server is running, press **d** (or start the TUI with `--launch`) to start the **ThetaIDE daemon**: ThetaIDE without its window. Press **w** (or use `--launch-window`) to start the window with its server on instead.

## The daemon

```bash
.venv/bin/python -m frontend.daemon --workspace <dir> [--plugin theta_mcp] [--port 0] [--agent claude] ...
```

The daemon loads the workspace, the run store, the job runner and the validation worker in a background process, and hands them to the installed plugins that run without a window ([the host contract](../reference/HEADLESS_PLUGINS.md)). The Theta MCP Server is one: it serves the same MCP tools as the window, and `--port` and `--agent` are its options. Validation stays warm, so `validate_experiment` and launches are faster after the first call. Without `--port`, it uses the fixed address and writes agent configs as **Settings → Theta MCP Server** does. With `--port 0`, it picks a free port and prints how to connect instead. The MCP server announces itself in `~/.config/thetaide/servers/` with `kind: "daemon"`, and the daemon records its process in `<workspace>/.thetaide/daemon.json`. It keeps running after the TUI quits. To stop it:

- press `Q` in the TUI (it asks first, then stops the daemon and quits);
- run `theta-tui stop`, or `.venv/bin/python -m frontend.daemon --stop`, from anywhere (add `--workspace` for another workspace);
- press Ctrl+C in the terminal it runs in.

Runs that are already going keep running in the detached job runner.

When the TUI starts the daemon, the daemon's output goes to `thetaide-daemon.log` in the system temp folder. The TUI runs it with `.venv/bin/python` from this checkout. `--ide-command` or `THETA_IDE_COMMAND` changes how the window is started.

Only one server serves a workspace at a time. A window opened while the daemon runs leaves its own server off and says so.

## Approvals

Tools that change the workspace or start compute (writing configs, launching or stopping runs, installing components) need your approval, whoever calls them.

- **Window:** ThetaIDE shows its approval dialog, as for any agent. The TUI shows these tools in yellow and waits while you decide.
- **Daemon:** the TUI asks. A prompt takes over the screen with the change (diffs colored, ↑↓ PgUp PgDn to scroll). Press `y` to approve or `n`/Esc to reject. The header shows how many requests are waiting. Decisions need the separate approver token in the daemon's announcement file, which agents never get. A request nobody answers within 15 minutes is rejected, and so is every waiting request when the daemon stops. The activity feed records each request and its outcome. If no TUI is open when a request arrives, the daemon prints it and sends a desktop notification (`notify-send` on Linux, `osascript` on macOS), so a launch doesn't wait unseen.

A launch's prompt shows what will run. The pipeline has already validated the experiment with its overrides and seeds; an invalid launch comes back to the agent as an error without asking you. The prompt then lists the variant, each override, the resolved settings (paradigm, environment, timesteps), each method's effective settings, and the pipeline's notices.

## Layout

Keys are vi-like. The screen shows only the tabs, the views and one status line: `?` lists every key, and Tab in the help switches to the commands.

## The launcher

`:` or Ctrl+Space opens a rofi-style launcher, like the desktop window's (Ctrl+Space there). Type to find a tab, one of the Runs panes, a command, a run (by id, label, experiment, method or environment), an experiment to launch, a tool or a metric to plot. Letters in order are enough (`mntr` finds Monitor, `cmp` "Compare the marked runs"), every word must match, and the matched letters are marked. Each row shows its key, if it has one, and what it is. ↑ ↓, Tab and Shift+Tab, Ctrl+N/P or Ctrl+J/K move, Enter opens, and Esc or Ctrl+Space closes. With nothing typed, the tabs come first, in their order; once you have opened something, the most recent come first. The matching is the desktop launcher's own (`frontend/launch_match.py`).

The commands below also run as typed, with their arguments, as vi's `:` line did: a line that names a command and has what it needs is offered first, so `launch cartpole seeds=1,2` then Enter launches. A leading `:` is fine, a unique prefix is enough (`lau` is `launch`), and a command you ran comes back at the top of the empty launcher.

| Command | Does |
| --- | --- |
| `:launch <experiment> [label=…] [seeds=1,2] [key=value…]` | launch an experiment (asks for approval); other `key=value` pairs are Hydra overrides |
| `:call <tool> [json]` | call any tool with JSON arguments; without them, open the tool's form |
| `:open <run>` | select a run by id, id prefix or label |
| `:plot [metric]` | plot the marked runs (or the selected one); part of a metric's name is enough |
| `:show metrics\|plot\|output\|config` | show a pane of the selected run |
| `:filter [text]` | filter the runs; no text clears the filter |
| `:compare`, `:wait`, `:stop [run]` | compare the marked runs, wait for them, stop a run |
| `:refresh`, `:tab <name>`, `:bell on\|off` | reload runs, switch tabs, turn the bell on or off |
| `:shutdown`, `:quit`, `:help` | stop the daemon and quit, quit the TUI, show the commands |

## Keys


| Where | Keys |
| --- | --- |
| everywhere | `Q` stops the daemon and quits (asks first); `1`-`5`, `gt` `gT` or Tab switch tabs (Runs, Monitor, Tools, Activity, Configs); `j` `k` move, `gg` `G` go to the first and last, Ctrl-d Ctrl-u move half a page, Ctrl-f Ctrl-b a page; Enter or `l` steps in, Esc or `h` steps back; `?` help; `q` quits (Ctrl-C while typing); offline, `d` starts the daemon and `w` the window |
| approval prompt | `y` approves, `n` or Esc rejects, `j` `k` PgUp PgDn scroll |
| Runs | The list shows each run's id with its label, if any, and for a queued or running run how long since it started, after its status; it takes only the rows it needs, up to 40% of the height. `/` filters (by id, experiment, label, method, environment or status); `R` shows only queued and running runs (again shows all); `z` lets the list grow to 70%; Space or `v` marks a run and moves on, `V` marks all shown, `u` unmarks; `m` `p` `o` `i` `f` show metrics, plot, output, config and figures; `c` compares the marked runs; `P` renders a PNG with `plot_metrics` and `O` opens it again; `n` launches, `w` waits for, `S` stops (after asking), `r` refreshes |
| Plot | `j` `k` choose the metric, `s` `S` more or less smoothing, `y` linear or symmetric-log y, `b` the min/max band, `e` a run's seeds as their mean or one line each |
| Metrics, output, figures | metrics: Enter plots the metric under the cursor; output: `G` goes to the end and follows new lines; figures: Enter opens the image in your image viewer (`xdg-open`, `open`) |
| Monitor | `h` `j` `k` `l` move between charts, `[` `]` switch runs, `a` overlays all runs, `e` shows a run's seeds as their mean or one chart each, Enter opens the chart as a plot in Runs, `b` turns the bell on or off |
| Tools | Enter opens the form, Tab or ↑↓ move between fields, Enter calls, Esc goes back; on a result, `e` edits, `r` runs again, `o` opens a returned image, `h` goes back to the list |
| Activity | Enter shows a call's whole arguments and result (the server keeps the last 100 calls), `a` shows or hides the TUI's own calls, `f` follows new calls |
| Configs | the workspace's config files (`in/config`), experiments first; `/` filters, Enter reads the file, `v` validates an experiment as the pipeline would, `L` opens the launch form for it, `e` edits the file in `$VISUAL` or `$EDITOR` (the TUI redraws when the editor exits) |

## Plots and monitoring

The plot shows one metric for the marked runs (up to 8), or for the selected run if none is marked. Curves are drawn in braille, so each character holds 2×4 dots. The server buckets each curve to about the chart's width with the plugin's `get_metric_series` tool. Each bucket keeps its mean, min and max, so a spike or NaN that the mean would hide still shows in the band. NaN and inf leave gaps and are counted in the legend. Smoothing is an exponential moving average, debiased like TensorBoard's. With an older plugin that lacks `get_metric_series`, the TUI falls back to `get_run_metrics`' dozen points and says so.

The Runs list holds every run in the workspace, newest first. `list_runs` returns at most 100 a call, and fewer when they would not fit in one reply (about 40 typical runs), so the TUI pages through the rest with `offset` and `next_offset`. With an older plugin that lacks `offset` it shows the newest runs that fit and says so. `npm run bench:runs` times this against a real daemon holding 100 to 3000 runs: a full refresh of 3000 runs takes about 0.3 s, and drawing the list does not depend on how many runs there are. The status line shows the cursor's place (`37/250 runs`) and how many runs are hidden above and below the list (`↑30 ↓210`).

While a run trains, its plot and metrics refresh every 5 s and its output every 3 s. Output follows new lines until you scroll up; `G` follows again. The run list refreshes every 5 s while anything is queued or running, and every 30 s otherwise.

The Monitor tab is the window's Training Monitor in the terminal. A strip at the top lists active runs, then the latest finished ones; `[` `]` switch between them. Cards show the run's status and elapsed time, its last step, its headline reward (an evaluation reward when it logs one, else the training reward), and its loss (plus a NaN/inf count when there are any). Below them is one boxed live chart per metric, in the window's sections (eval, train, losses, diagnostics, val, test, time). Every section has the same number of charts per row: as many as fit about 46 columns each, up to four. The sections flow on, so a short section shares its row with the start of the next instead of leaving the row half empty; a section's name heads the row where it starts. Each box shows the metric's label and last value as the window formats them, the curve with its min/max band, and its range, seeds and last step. A spread (± std) has the value's own precision. `h` `j` `k` `l` move between boxes, `Enter` opens the focused one as a full plot in Runs, and `a` overlays every run in the strip on each chart, in its own color. A run launched with several seeds trains them one after another. The Runs list shows its seeds and, while it trains, which one it is on (`running 2/3`), as does the status card. Its charts show each metric once: the mean across seeds, with a band from the lowest seed to the highest, and the value as mean ± std. `e` splits it into one chart (Monitor) or one line (Plot) per seed.

`:compare` (or `c`) lays out `compare_runs` as tables: the runs and their seeds, the config keys that differ, then each metric's final value per run as mean ± std (n) across seeds. A run is starred as better only when it leads every other by more than two combined standard deviations; otherwise the row says inconclusive. Metrics with no clear direction (entropy, KL) get no verdict.

When a run finishes, fails or stops, every tab shows a banner and the terminal bell rings; turn the bell off with `b` or `--no-bell`.

Form fields take text. Lists take comma-separated items or a JSON list, objects take JSON, and a text field given `@file:<path>` gets that file's contents.

## Scripting

`theta-tui call <tool> '<json arguments>'` calls one tool and prints its result. It exits with status 1 if the call fails.

```bash
theta-tui call list_runs '{"limit": 5}'
```

## The activity feed

`GET /mcp/activity?since=<seq>&wait=<seconds>` on the MCP server returns `{epoch, events, next, missed}`. It needs the same bearer token as `/mcp`. Events are `session_started`, `session_ended`, `approval_requested`, `approval_decided` (approved, rejected or expired), `call_started` (client, tool, arguments, whether it is mutating) and `call_finished` (error flag, duration, result preview, image count). Long strings in arguments and results are cut to 300 characters. The server keeps the latest 500 events, and a new `epoch` means it restarted.

## The approvals endpoint

Only the daemon serves it. `GET /mcp/approvals?version=<n>&wait=<seconds>` returns `{version, pending}` once the list differs from `version`. `POST /mcp/approvals` with `{"id": ..., "approve": true|false}` decides one request. Both need the approver token, not the MCP token.
