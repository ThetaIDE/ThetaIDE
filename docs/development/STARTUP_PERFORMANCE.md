# Startup performance and lifecycle

The desktop restores the active experiment before showing the window. Saved
background config tabs retain their identities and load forms on selection.
The Components default form, Settings categories, terminal shells, and text editor
renderer initialize when opened. Commands and editor-service registration remain
available immediately; opening a file or an explicit SSH/upload shell initializes
the required view directly.

After the window is shown, the backend establishes a config revision on a worker
thread. Subsequent polls refresh component choices only when relevant files
change. Ordinary experiment recipes are excluded from this revision, while group
defaults and component profiles are included.

## Measuring a developer launch

From the checkout root on macOS:

```bash
THETAIDE_DIRECT=1 THETAIDE_STARTUP_TRACE=/tmp/theta-startup.jsonl venv/bin/python -m frontend
```

On Windows/Linux, set `THETAIDE_STARTUP_TRACE` in the shell and run the normal
`python -m frontend` command. Tracing is optional, appends JSON lines, and cannot
prevent startup if its destination is unavailable. Each launch/reload gets a new
`startup_id`; the PID can remain the same when the developer reload uses `exec`.
Elapsed times are milliseconds from that interpreter's frontend entry point.

| Milestone | Meaning |
| --- | --- |
| `process_entry`, `app_import_start`, `imports_complete` | Frontend entry/import boundaries |
| `phase` | Constructor progress and its current message |
| `window_construct_start`, `window_constructed` | Synchronous window construction |
| `window_shown`, `first_paint` | Native show events and the first main-window paint |
| `active_editor_first_paint` | First paint with the restored Experiment pane visible; does not establish responsiveness |
| `runner_ready`, `runner_unavailable` | Detached runner connection transitions |
| `history_ready` | Run summaries loaded, with record/error counts |
| `deferred_services_ready` | Both history and runner readiness are available |
| `validation_requested`, `validation_ready` | Current configuration request/result; result includes `valid` |
| `terminal_renderer_ready`, `editor_renderer_ready` | Deferred web surfaces completed their bridge handshake |

Compare the same workspace, saved tabs, active pane, plugins, and cache state.
Record process-to-first-paint, post-show event-loop latency, and validation-ready
time separately. First paint alone does not establish that the app accepts input. Include first
activation of deferred views in manual QA. A headless constructor time excludes
native application setup, painting, and renderer readiness. Current measurements
and the original diagnosis are in the [startup report](../reports/STARTUP_PERFORMANCE_20261112.md).

## Validation and cancellation

The production window uses `LocalBackend(isolate_validation=True)`. A private
interpreter starts on the first validation request, remains warm, and handles
composition, explicit pipeline checks and the launch check serially. It receives
JSON arguments and returns JSON reports through files in a private temporary
directory. Before each request it fingerprints provider inputs (authored Python and
manifests in the workspace, every package manifest, provider selection and
enablement); only when that changes does it re-import provider modules and clear
its compose cache, so source edits and installs/removals remain visible while
config edits never pay for a reload. The worker passes that same provider revision
to the compose cache and reuses content hashes for files whose identity, change
time, modification time, and size still match. Results are cached on the full inputs
fingerprint, including every effective config file, so switching back to an experiment
or undoing an edit can reuse its report. Training dependencies stay in that interpreter.
On Windows, the worker still hashes file contents for each request because Python
does not provide a reliable metadata change time there.

A draft previews one temporary experiment file. The config resolver still reads
the workspace, group defaults, and provider profiles from their usual locations.
The GUI uses the returned problem paths and missing-component selectors to show
diagnostics and update the launch controls.

Each check is one discovery read: `compose_experiment`, `validate_composed`,
`method_plans`, the cached services and `prepare_launch` run inside
`provider_discovery_snapshot()`, so manifests, the provider catalog and config
resolvers are built once per check rather than once per lookup.

Run and Queue send `prepare_launch` to the validation interpreter and hand its plan
to the runner; the GUI thread never composes. Saving a draft that was just checked
does not check it again. `run_pipeline.py` still validates before training, since a
queued job can start long after it was checked.

Validation has its own work queue. Run catalog/file operations keep their
separate queue and can complete while validation runs. Editing cancels pending
composition work immediately; superseded queued calls skip execution and late
results cannot enable Run. A validation already executing can finish, and the
latest requested configuration follows it. Run waits for matching successful
validation and runner readiness. Worker failure/timeout produces an ordinary
validation error; the next request can start a replacement worker.

Closing the desktop shuts down its validation interpreter and drops late
callbacks. The detached training runner and its jobs continue independently.
`LocalBackend` retains its default in-process mode for headless adapters/tests
that intentionally share runtime state; the desktop opts into isolation.

## Runner connection

`JobManager` construction starts/connects the detached runner and writes a
snapshot request without waiting for a reply. Its Qt timer completes the
handshake asynchronously. `ready`, `readiness_error`, and `readiness_changed`
expose pending, available, and unavailable states. Actions before readiness fail
immediately with a connection message. Reconciliation never marks saved jobs
interrupted while readiness is unknown.

A missing, stale, or invalid snapshot retains the last valid jobs/queue while
reconnecting. Once the handshake succeeds, saved jobs reconcile and telemetry
can replay. Loading history after an early telemetry poll resets feeds only for
those restored records, preserving new jobs created in the current session.
Desktop queue actions await acknowledgments asynchronously, including the
Settings controls and the tray's Stop All sequence.
The current runner writes a small heartbeat every second and keeps 16 revisions
of changed jobs, queue status, and telemetry sources. The desktop decodes updates
on a worker and fetches a full snapshot on startup, reconnect, or a gap beyond
the retained revisions. Older runners and desktops can still exchange full
snapshots through the compatibility protocol.

Results watches directory changes and files for selected or recently cached runs.
It batches notifications and refreshes only the affected run or newly changed
branch. Watch counts are bounded. Periodic scans catch missed notifications and
cover paths beyond the watch budget.

## Saved run summaries

`record.json` remains the finalized export. During training the desktop appends
metrics to a journal and atomically publishes the committed byte count and run
summary. Recovery reads only committed bytes. A final save writes the existing
JSON and CSV exports. Each full save also attempts an
atomic `summary.json` cache containing metadata, latest metric values, progress,
best reward, and a bounded sparkline. Its source stamp includes size, modification
time, change time, and inode. External/atomic record changes invalidate it;
missing or malformed caches rebuild from the record.

Run summaries load after the first paint on a background worker. An older
installation migrates records there on its first launch. Warm launches read the
small summaries. Full metrics materialize on run selection or plotting.
Persistence hydrates a deferred history before saving notes/metadata, and fresh
metric replies clear the old deferred reference before persistence. Missing
backing records cannot be overwritten with an empty deferred metric list.
Summary-cache write failures do not invalidate the authoritative record.

## Verification

`tests/test_startup_services.py` covers summary migration/invalidation and save
safety, coalescing and independent queues, worker isolation/lifetime, runner
readiness/timeout/recovery, and lazy renderer lifecycle. The fresh-process window
guards are in `tests/test_startup_performance.py`; existing tab, provider,
parameter-form, Settings, layout, and shutdown tests cover integration.

Native WebEngine checks require a working desktop. Validate terminal readiness,
exactly one initial shell, editor file opening, clean shutdown, and absence of
training imports in the UI process. Use copied application state for repeatable
manual measurements and leave the live runner/database alone.

## Reproducing a reported startup freeze

Use the user's normal launcher and full runner state. The macOS bundle handoff
passes these diagnostic flags into the GUI process:

```bash
venv/bin/python -m frontend --startup-diagnostics /tmp/theta-startup-profile
```

This writes per-PID main-thread profiles, sampled Python stacks, and event-loop
heartbeat events. For a low-overhead verification after identifying the cause:

```bash
venv/bin/python -m frontend --startup-diagnostics /tmp/theta-startup-latency --startup-latency-only
```

Heartbeat gaps show post-paint stalls; events also record whether the window is
enabled and whether a modal widget is active. Profiles change absolute timings,
so compare responsiveness using the latency-only mode. An empty runner fixture
cannot reproduce startup replay costs: include a snapshot with many completed
jobs in regression coverage. Desktop startup skips archive streaming entirely;
live catch-up reads bounded batches and drains final tails across UI turns.

## Measuring warm navigation

Open two panes, experiment tabs, or Discussion figures before timing. Alternate
100 times at 10 switches per second. Compare switch-handler duration, time from
input to the destination becoming visible, and the worst heartbeat gap. Aim for
8 ms p95 in the handler, 33 ms p95 to visible content, and heartbeat gaps below
50 ms. Run the same checks with several active sweep sources, long saved histories,
a delayed runner acknowledgment, and a LaTeX build in progress. Time cold opens
separately.

Switches reuse loaded config forms and Discussion displays. Config choice freshness
comes from a background revision check and run history writes are serialized and
coalesced per run. Discussion keeps up to four Vega views in one WebEngine page
and checks figure inputs after navigation settles. A warm figure switch should
emit no plotter build or Vega embed. Regression tests for those paths live in
`tests/test_startup_performance.py`, `tests/test_startup_services.py`, and
`tests/test_discussion_panel.py`.
