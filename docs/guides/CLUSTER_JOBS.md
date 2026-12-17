# Cluster jobs

Theta submits one experiment per Slurm allocation. Slurm support, including the cluster setup panel, is the `slurm` scheduler component; install a compatible version of **Slurm scheduler** first. See the [scheduler installation instructions](../reference/SCHEDULER_CONTRACT.md#installing-a-scheduler). Without it, no cluster settings or commands appear and saved cluster recipes report the missing scheduler. Bundle upload, submission, sync, and cleanup are explicit operations. Closing the desktop does not cancel a submitted job. OpenSSH owns authentication; Theta does not store passwords or silently retry ambiguous submissions.

Each cluster is a site package you author in the workspace, under `src/usr/sites/SITE`; the Slurm component ships no site profiles. Create one with `run_pipeline.py site configure SITE --scheduler slurm --host ALIAS --remote-root PATH`, then edit its profiles (`site/SITE/_defaults.yaml` and variants such as `site/SITE/cpu.yaml`). The examples below use a site named `cluster` with a CPU variant `cluster/cpu`. GPU qualification, automatic requeue, and full training-checkpoint resume are separate work.

Set `resources.partition`, `resources.gpus`, and any other allocation defaults in each profile. For example, set `gpus: 0` in a CPU profile and `gpus: 1` in a GPU profile, using the partition names your administrator provides. If a profile used `compute_resources` for CPU defaults, move those values into the CPU variant's `resources` mapping.

## Storage and setup

Keep the control workspace, compact immutable bundle archives, and Python environment in home. `connection.remote_root` is this durable control checkout, for example `/home/USER/ThetaIDE`. Helpers resolve its interpreter to an absolute path. Do not configure `/scratch` as the remote project directory or create the environment under `/work`.

If the training interpreter is available only on compute nodes, set `connection.control_python` in the site profile to a Python executable that runs on the login node. It can be an absolute path or relative to `connection.remote_root`. Sync, status, and other login helpers use this interpreter. Interactive allocation steps use `connection.python`. If `control_python` is omitted, the login helpers also use `connection.python`.

A site's versioned `execution` policy resolves `{user}`, `{uid}`, `{project_id}`, and `{control_root}` through an allowlist. No shell expansion is used:

An example policy on a cluster with home, `/work` and job-local `/scratch` storage:

| Root | Purpose |
| --- | --- |
| home control workspace | the activated bundle, interpreter, bundle archive store, submission receipts, scheduler stdout/stderr |
| `/work/{user}/thetaide/{project_id}` | declared inputs and immutable published objects/manifests |
| unique `theta-EXECUTION-…` directory under job-local `/scratch` | extracted bundle, provider state, cwd, datasets, all training outputs, exclusively owned live SQLite |

Scratch must exist, be writable, and be local storage. Missing/network scratch fails explicitly. There is no NFS execution or database fallback. Several allocations can share a node, each with its own scratch tree/database.

On the cluster, provision the home environment first (commands below are examples to execute yourself):

```bash
mkdir -p /home/USER/ThetaIDE
python3 -m venv /home/USER/ThetaIDE/venv
```

Locally, configure the site component, check transport, and upload an experiment's bundle:

```bash
venv/bin/python run_pipeline.py site configure cluster/cpu --scheduler slurm \
  --host ALIAS --remote-root /home/USER/ThetaIDE \
  --python /home/USER/ThetaIDE/venv/bin/python3
venv/bin/python run_pipeline.py site check cluster/cpu
venv/bin/python run_pipeline.py site push cluster/cpu GROUP/EXPERIMENT
```

Both ends need rsync 3 or newer. The login node needs Slurm accounting through `sacct` so Theta can confirm that jobs have ended. Authenticate/MFA in a separate terminal first; transfers use SSH BatchMode. Edit SSH aliases in the site component's `ssh_config`. No operation edits home SSH configuration.

Sync, upload, and remote checks allow 60 seconds to establish each SSH connection. For a slower login host, set `connection.ssh_connect_timeout_seconds: 120` (a positive integer) in the site's `_defaults.yaml`. This setting also applies to rsync's SSH transport; it controls connection setup, not the duration of a download. A connection timeout can also indicate an unreachable host or a required VPN; increasing it does not resolve those network problems.

### Sync transport and login-node load

For compute-published results, sync reads the committed manifest, skips verified objects already cached locally, and downloads all missing objects in one sequential rsync batch per remote storage root. A typical pull has a work-storage batch and, when needed, a small home-control batch for scheduler log previews. It does not start one rsync or remote Python helper per object. An unchanged pull starts no rsync.

On macOS and Linux, each sync uses a private temporary SSH control socket so indexing, downloads, lease renewal, and release can reuse one authenticated connection. The connection closes after cleanup on success or failure, with a 60-second idle expiry as a fallback. Windows keeps separate SSH connections while retaining batched downloads. The socket is scoped to the sync, without editing home SSH settings or sharing another terminal's master connection.

The download lease lasts 15 minutes and is renewed at five-minute intervals while rsync is running, rather than for every object. Each rsync batch retains the existing one-hour transfer limit. Cancellation or renewal failure terminates the transfer child; sync then attempts lease release. Completed objects from failed batches are checksum-verified and cached on the client, while rsync partial files remain available for retry. Objects are verified before local result reconstruction; corrupt or incomplete data is not installed as a result.

Compute jobs continue to own publication hashing, bundling, and database exports. The login node serves published objects and lightweight control operations; the client verifies hashes and reconstructs results. Use metrics sync during training and full results sync when needed to reduce transferred bytes.

On macOS, `/usr/bin/rsync` may be Apple's openrsync (rsync 2.6.9 compatibility), which does not support the protected-argument upload flags. Install modern rsync with `brew install rsync`, then set `connection.rsync_executable` in the site component to its absolute path: typically `/opt/homebrew/bin/rsync` on Apple Silicon or `/usr/local/bin/rsync` on Intel. Check the installed location with `brew --prefix rsync`; its executable is under `bin/rsync`. Pinning the absolute path avoids differences between terminal and desktop-app PATHs. Keep `remote_rsync` separate: it names the executable on the cluster.

Run performs the local version check before staging or connecting for upload. Transfer failures include rsync's captured error output, rather than only a generic exit status. After setting the path, use `site check SITE` to verify both ends before retrying Run.


Install dependencies in the cluster's home environment after upload:

```bash
cd /home/USER/ThetaIDE
venv/bin/python -m pip install -r .thetaide/requirements.txt
venv/bin/python -m pip check
```

`.thetaide/requirements.txt` comes with the pushed bundle and lists the application's Python requirements and those of the providers that experiment selects (a tuner's only when it tunes). Settings → Terminal → Cluster sites generates this setup for a chosen experiment; inspect it before running. Setup generation itself makes no connection. Environments are never copied from the desktop. Submission checks the running interpreter against the bundle's requirements and names any that are missing.

### Clusters that allow only scheduler commands on the login node

Some clusters (ARC, for one) allow nothing but `salloc` and `sbatch` on the login node: no transfers, helpers or status commands. On such a site, point `connection.host` at an SSH alias for a compute node you hold, and keep the login node as a relay only. The alias's `ProxyCommand` runs `ssh -W <node>:22 <login>`, so the stream passes through the login node encrypted and every Theta command, rsync and `sbatch` runs on the node. The compute node needs the scheduler's client commands (`sbatch`, `sacct`, `squeue`) and the site's Python. Borrow the node for each operation and give it back afterwards: request it with `salloc --no-shell`, record its node where the alias reads it, run the launch or sync, then `scancel` it from the node. ARC's site does this with `src/usr/sites/arc/bin/arc-node run -- <command>` (and `shell` for an interactive session, `show`, `release`) and the `arc-node` alias in its `ssh_config`. A running recorded allocation, such as an interactive session's, is reused and left held. The batch submission job stays a separate `sbatch` job, so releasing the borrowed node never interrupts a submission. Desktop Run and Sync buttons do not borrow a node themselves; use the command line for such a site.

The local sync ledger (`.thetaide/site_transfers.json`) keys files by `host:remote_root:path`. If you change a site's `connection.host`, rewrite the old host prefix in the ledger once, or sync will refuse to overwrite the files it already fetched ("Local output collision").

### Bundles

`site push SITE EXPERIMENT [OVERRIDES…]` composes the experiment locally and uploads its bundle (`theta.bundle/v1`, described in `.thetaide/bundle.json`): the application without the desktop, the packages the experiment selects with their declared component dependencies, the workspace configuration outside `experiment/` plus the experiment files it reads, authored rules, and the workspace identity. Results, datasets, other experiments and unselected packages stay home. The experiment must run on `SITE`. Before uploading, the bundle must compose the experiment on its own.

Push compares bundle files by checksum and reuses matching files from the activated workspace and the latest available staging upload. A retry can reuse the staged files even if the previous launch failed before activation. A parameter-only YAML edit transfers that YAML and updated bundle metadata. Activation verifies every file against the manifest, removes files the previous bundle had and this one does not, and retains one immutable archive per bundle digest under `.thetaide/bundles/`. The remote workspace holds the most recently activated bundle; submit the experiment that bundle was built for. Shared-workspace submissions build their own bundle at submission; scratch execution pins the pushed archive, so later pushes cannot change queued or running jobs. Continuation requires the parent's bundle digest.

Datasets are excluded by default. Declare only required input copies in the site's policy, for example:

```yaml
execution:
  inputs:
    - source: src/usr/datasets/pilot.csv
      target: src/usr/datasets/pilot.csv
```

Sources are control-project-relative, links/traversal are rejected, and targets must be below `src/usr/datasets/`. Every push and launch uploads the declared input sources to control storage (a missing source stops the push), and the bundle check accepts a dataset the experiment reads from a declared input target. `site push SITE EXPERIMENT --include-datasets` uploads every dataset instead. Submission stages only declared inputs to work, then the allocation copies them to scratch. Input byte/file/free-space limits apply. Relative runtime paths resolve from scratch. Large shared read-only dataset mappings are not qualified in this pilot; declare bounded copies or defer the experiment.

New work uploads/publications get current mtimes, while bundle archive/input metadata retains original timestamps. Do not touch older results to defeat `/work`'s documented 75-day mtime purge. Scientific results need independent durable backups.

## Submission and concurrency

In the desktop, **Run switches to the Terminal pane and creates a new shell** in its existing shell list. That shell shows snapshot preparation, live rsync progress and verification. With a standard batch site it then opens an interactive SSH session. Upload errors remain visible in the shell and stop the launch. Existing shells stay available in the list.

Use **Close shell**, or press Escape in the launch shell, to terminate that shell's upload/SSH process and close its connection. After the launch ends, Enter does not rerun it. Switching panes or selecting another shell keeps the session running. Closing the main window also closes its terminal sessions. A late startup callback cannot reopen a closed shell. Jobs already accepted by Slurm continue independently.

The experiment is saved before upload. Once SSH is ready in the configured remote project root, paste the copied command and press Enter:

```bash
venv/bin/python3 run_pipeline.py GROUP/EXPERIMENT
```

The saved experiment supplies the site and parameters. The clipboard command has no `cd`, redundant `site=` override, or chained installation/preflight commands. Experiment validation still runs inside the pipeline. An interpreter configured outside the project keeps its absolute path. Run submits automatically only when the site sets `auto_submit: true` (below); using Close shell during upload ends the local handoff, while closing it after a confirmed Slurm job ID does not cancel that job.

A batch site can set `submission_shell` to a remote argument list, such as `[salloc, "-n", "1", "--time=00:15:00"]` on a cluster configured to open an interactive compute shell. Play starts that shell in the configured remote project directory. Paste the copied command at its prompt to submit the separate batch job.

Set `auto_submit: true` in the site profile to skip the paste. `site launch SITE --experiment EXPERIMENT` run without a local terminal (from a script or agent) also requires `auto_submit: true`; on the `slurm-seed-pilot` scheduler it then connects without a remote pseudo-terminal and drops `--pty` from `submission_shell`, because a pseudo-terminal with no input ends the `srun` step before submission. The submission shell also runs detached under `setsid`, with its output in `.thetaide/site-launch/submit-*.log`, which the client follows. Run appends the launch command to `submission_shell`, so the shell runs it and ends once the job is submitted. On Slurm, prefer an `sbatch` submission shell. The launch script then runs as a short batch job that Slurm releases when the script ends, and the job appends its output to the submission log the client follows. An `sbatch` shell requires `auto_submit: true`. Avoid `srun` or `salloc … srun` here: each owns its allocation from the login node. If that process is killed (ARC has killed launch shells about 30 seconds in, while the compute step kept running), the allocation stays held for the cluster's interactive limit (six hours on ARC). Bound the shell with `timeout`; killing `sbatch --wait` leaves the batch job to finish under its own `--time`:

```yaml
submission_shell: [timeout, --foreground, --signal=HUP, 15m, sbatch, --wait, --job-name=theta-submit, --nodes=1, --ntasks=1, --cpus-per-task=16, --time=00:15:00]
```

From the cluster control checkout:

```bash
venv/bin/python run_pipeline.py GROUP/EXPERIMENT site=cluster/cpu dry_run=true
venv/bin/python run_pipeline.py GROUP/EXPERIMENT site=cluster/cpu
```

The receipt prints the execution ID and job ID. Each attempt gets fresh execution/result identities. Resources come from the selected site profile. Use an explicit experiment walltime for longer runs after checking the partition's limits with `scontrol show partition PARTITION`. Resource directives, GRES, and managed behavior cannot be overridden through raw flags or inherited `SBATCH_*` variables. Unset conflicting submission variables explicitly; the error lists their names.

Slurm admits **one active trial and one active training seed per allocation**. Requests for Optuna `n_jobs > 1` or `variability.parallel_runs > 1` fail clearly. Local parallel trials retain the workstation resource pool and remain supported. Within-allocation parallel admission/contention is not qualified. A two-seed experiment can run its seeds serially with `parallel_runs: 1`.

The workspace `slurm-seed-pilot` scheduler lifts these limits for CPU training (`trainer.accelerator: cpu`) on a scratch batch job. Set `site.threads_per_worker` explicitly. `variability.parallel_runs` may be any count up to the training seeds, with `threads_per_worker × parallel_runs` within `resources.cores`. Optuna `n_jobs` may exceed one. The allocation then creates a private admission pool under its scratch `.thetaide/`, sized to `cores ÷ threads_per_worker` workers, and concurrent trials and their seeds draw from it the way local parallel trials share a workstation. CUDA training on this scheduler still allows one trial and at most two seed workers, on the ARC 4060 Ti partition.

Enable **One job per method** in the Experiment box (`one_job_per_method: true`) to submit one independent batch allocation per enabled method. Each keeps the experiment's resource request and runs its own trials and seeds. The batch scheduler decides when allocations run. The jobs still form one launch: they write into one result folder (one stamp) with a folder per method, the Monitor shows them as one run whose methods you pick from the title, and **Sync** pulls them together. Plots are made after syncing, since each job sees only its own method. For an existing study continuation, select its single method.

`plot_only` on Slurm is rejected before plotting starts. Plot synced prior results locally with their original result identity and `wipe=false`. Workflow DAGs, remote dashboards, automatic requeue, and `recover=true` are unsupported.

### Interactive Slurm allocations

For a site that already has a local allocation helper, add `interactive_allocation` to its private site profile. Set `command` to the helper's local argv prefix. The Slurm component appends one shell-quoted argument string containing the allocation flags and an `srun` command. The helper must pass that string to `salloc` as command-line text. An optional `prepare` argv runs locally first, for example to make the network available for the upload. Keep personal site settings in an ignored workspace override under `src/usr/config/site/`.

**Run** prepares the connection, stages the upload through the login node, then calls the helper. On the compute node, `srun` verifies and activates that upload with the configured Python before starting Theta. Theta checks the Slurm allocation and bundle identity before preparing the receipt, scratch runtime and result publication. Keep the terminal connected through the run because closing the shell can end an interactive allocation. The site requires a scratch execution policy.

## Allocation-owned publication

The allocation runs with the home interpreter and scratch cwd/workspace/output roots. SQLite defaults and SQLite tuning URLs resolve to one `optuna/EXECUTION/study.sqlite` in that scratch workspace's results directory. Workers/callbacks use the same resolved storage. Explicit external backends remain external; errors do not redirect to SQLite. Put credentials in environment references, never literal captured URLs.

Consistent SQLite backups run on the owning compute node. Published copies are closed, integrity-checked, standalone DELETE-mode databases; live DB/WAL/SHM files are never copied or opened by a login helper.

Publication controls are independent of desktop sync and model checkpoint creation:

| Output | Default policy |
| --- | --- |
| changed scalar metrics/status/log prefixes | 60 seconds |
| study database | trial completion requests, coalesced to at least 30 seconds; 300-second fallback during a long trial |
| committed checkpoints | priority after producer close/commit |
| committed monitor arrays | queued once, small files bundled, bounded chunks |
| final payload | close producers, drain remaining exports, seal manifest |

These are configurable engineering defaults. Five minutes is not a cluster restriction or a whole-results copy timer. `execution.publisher_slots` (default 4) bounds simultaneous exports across a project's allocations. A publisher tries the slots without blocking and skips its turn when all are taken; time spent waiting for a slot does not count toward `max_lag_seconds`. A single blocking lock on a network filesystem let ten one-job-per-method allocations starve two of them past the lag limit. 8 MiB objects and 32 MiB turns bound bulk work before priority is reconsidered. Admission stops on excessive lag/backlog or runtime storage usage. Cadence targets may slip under I/O pressure.

The batch uses `exec` to make the Python supervisor own the batch PID, and requests a TERM signal 120 seconds before timeout. Catchable stops forward to producers, allow bounded shutdown, and attempt final publication. SIGKILL/node loss can lose unpublished scratch state. Receipts expose `publication_state`, `publication_error`, and `last_durable` positions for database, metrics, and checkpoints separately. A database export does not restore the running model.

Payload sealing happens before scheduler termination. Final cleanup additionally requires confirmed scheduler termination. Scheduler state, training outcome, publication state, and local transfer errors are distinct. An unsealed payload remains inspectable/syncable but cannot receive a fabricated complete manifest. Expensive repair must run in an explicit CPU allocation; no automatic repair/requeue is provided.

## Sync and diagnostic budgets

Monitor’s Queue includes local work and remote executions last confirmed queued or running by the scheduler. Remote cards show their site, Slurm job ID, and last-sync time; clicking opens that experiment in Monitor. Remote cards use locally synced telemetry and cannot cancel through the local job manager. A later sync updates or removes completed allocations from this queue.

In Monitor, **Sync** is a direct button that pulls, once per click, everything not yet downloaded from every site with a queued or running remote job, plus the displayed run’s site: all of those sites’ executions, with metrics, logs, diagnostics, plots, and checkpoints. Unchanged files are skipped. Sites are pulled one after another; a site that fails is reported and the others still sync. Each pull reads one published snapshot. A sealed publication manifest (or finalized legacy artifacts) moves the run into Results. Confirmed terminal allocations also leave Monitor even if publication failed; Results exposes their downloaded metrics and logs with an **incomplete results** label. Publication completeness and cleanup eligibility remain separate from job termination. Later publications can be pulled manually from the experiment tree, even after Monitor closes.

Cluster Python stderr is retained in `src/usr/results/sites/<execution_id>/pipeline.err` and in Slurm stderr; `pipeline.log` remains the combined stdout/stderr history. Nested training workers also retain a sibling `.err` file and forward stderr separately, preserving original dependency tracebacks. Error files are published with other metrics/logs and preview as text in Results → Files. Opening a failed run selects a nonempty Python error log, scheduler error preview, or legacy combined pipeline log without requiring a local job ID. Final publication failures are also written to Slurm stderr so they remain diagnosable when payload publication cannot finish. These changes apply to newly uploaded/submitted code; existing snapshots retain their original files.

**Run uploads project code to the cluster and opens the submission terminal. Monitor Sync and the experiment and Results tree sync icons download published data to your machine.** These sync controls offer only pull actions. Run does not download results, and pulling monitor/results data does not upload project code or launch experiments.

The Experiment and Results tree Sync icons open a named log in the Terminal pane, showing SSH/rsync commands, transfer output, and a `Saved <local path> (<bytes> bytes)` line after each verified result is placed locally. Completion reports files saved, unchanged files, downloaded bytes, and the local destination. When experiment sync finishes, its terminal log closes automatically and returns to the Experiment panel, unless you navigated elsewhere during transfer. Monitor Sync streams to Console and keeps you in your current view. Close the sync log to cancel a running transfer. Errors are reported in a dialog, and output remains available in Console. An unchanged sync explicitly reports no new files. Internal manifests and captured experiment configurations are omitted from console output. Scheduler errors remain visible; unknown scheduler status does not finalize a publication or count as confirmed active work. Sync again to resolve scheduler uncertainty. No sync fabricates a seal or repairs missing scratch outputs.

In the Experiment panel, selecting an experiment with a non-local site shows a square **Sync** icon in the file tree toolbar (hover to see the site name). Click it to pull all published results, including monitor diagnostics, for the selected experiment on that site. This is the only sync control in the experiment tree. The Results run tree has the same icon: it shows only when the single selected run ran on a site other than local, and pulls that run’s execution. The run list and Results refresh after transfer; synced running or queued remote jobs also make the Monitor visible. Sync is manual and reflects the last published cluster data. Launches and syncs share one project lock: a launch upload or manual sync waits for another running sync, and on the cluster, activation and submission wait for a sync that is indexing results.

Locally:

```bash
venv/bin/python run_pipeline.py site sync cluster/cpu --mode metrics --execution EXECUTION_ID
venv/bin/python run_pipeline.py site sync cluster/cpu --mode metrics --diagnostics --execution EXECUTION_ID
venv/bin/python run_pipeline.py site sync cluster/cpu --mode results --execution EXECUTION_ID
venv/bin/python run_pipeline.py site sync cluster/cpu --mode results --experiment GROUP/EXPERIMENT
venv/bin/python run_pipeline.py site sync cluster/cpu --mode results --launch LAUNCH_ID
venv/bin/python run_pipeline.py site status cluster/cpu
```

An open desktop follows these terminal syncs. Every pull ends by recording itself in `.thetaide/site_sync.json`, and the desktop watches that file with filesystem notifications, not a timer. When another process records a sync, the desktop reloads its runs as its own Sync controls do: Results refresh, and Monitor appears while a synced remote job is still queued or running. Each recorded sync reloads the runs once, whether the notification or a control's own completion arrives first.

The CLI metrics mode defaults to scalars/status/logs; add `--diagnostics` for monitor arrays. Monitor Sync and the file-tree icon always request full results. Results retrieves every owned published artifact. The cluster applies the `--execution`, `--experiment` and `--launch` filters, so a scoped sync never lists unrelated history. Scheduler queries are batched and briefly cached; known terminal states are not queried again.

A sync's listing grows with new work, not with history. Each sync tells the cluster which executions this machine already holds in full: those cleaned from the cluster, and those whose sealed final publication a sync has downloaded and verified (`results_synced_at` in the local receipt). The cluster answers each of those with a one-line stub instead of its record and file list. Each managed execution's file list appears once, in its publication manifest, and the client picks the files its mode wants from it. The listing travels gzip-compressed. The snapshot files a listing copies on the cluster sit flat in one folder, and scratch writes skip forced flushes, because both are slow on a shared filesystem. `.thetaide/site_sync.json` keeps each execution's publication state without its file list.

The listing protocol changes with the cluster's Theta code. When a sync reports that the code on a site predates it, push or launch an experiment there to update the code, then sync again.

For managed execution, login helpers read manifests and precomputed hashes. They never walk scratch, hash checkpoints, or back up live SQLite. Missing immutable objects download into resumable local staging, are checksum-verified, and reconstruct the normal `src/usr/results/…` layout atomically. A second unchanged sync transfers zero payload. Local monitor HTML is generated after newly retrieved complete snapshots; collection no longer reloads all historical arrays to regenerate HTML each time.

Scratch telemetry flushes on a five-second/size boundary and lifecycle events; resource sampling defaults to ten seconds. The default diagnostic policy limits measured storage across all methods/trials/seeds to 128 MiB/1,024 files, with an 8 MiB snapshot cap, per-run shares across planned methods/trials/seeds, and a quarter reserved for final observations. Probe/state files count too. Skipped coverage and reasons are explicit; optional exhaustion does not change objectives/checkpoints. `diagnostic_strict: true` makes unavailable required diagnostics fail. These limits are provisional until representative cluster measurement; exhaustive sampling and full model-state recovery are not promised.

## Continuation and cleanup

Continue a selected exported study explicitly, using a confirmed terminal prior execution:

```bash
venv/bin/python run_pipeline.py GROUP/EXPERIMENT site=cluster/cpu \
  ++study_continuation.execution_id=PRIOR_EXECUTION_ID \
  ++study_continuation.export_sha256=EXPORTED_DATABASE_SHA256 \
  ++study_continuation.study_name=EXACT_STUDY_NAME \
  tuning.options.optuna.n_trials=3
```

Run this in the cluster control checkout. Select the hash from the prior publication manifest's `category: database` entry, not an unverified live database. This adds new trials to the exported history. The same source/provider identity, runtime dependency versions, objective, and search-space configuration are required; submission/time/trial-count settings may change. Keep the same recipe and supply changes as overrides. One lineage owner is allowed; continue its latest attempt instead of branching. Unknown prior allocations block continuation.

Restore verifies chunks and database integrity on compute, preserves completed/pruned/failed history, marks exported RUNNING trials failed with interruption provenance, and assigns new trial/output identities. Prior checkpoint dependencies remain pinned. Samplers restart from their configured seed; the next suggestions need not match an uninterrupted run. This is **study continuation**, not training model/optimizer/RNG resume. Complex seed-panel checkpoint references still need live qualification before use.

After each successful sync, Theta removes from the cluster every terminated managed execution whose sealed final publication is fully downloaded and verified on this machine. It sends one checksum of each final manifest, and the cluster rechecks termination, the manifest, continuation pins and transfer leases before deleting. A refused execution stays on the cluster; the console names the reason, and the next sync tries again. A failed run without a study is removed the same way once the files of the unsealed publication its job left are all downloaded and verified: that publication never changes again. A failed tuning run keeps its publication, because a study continuation reads it. A sync's download lease names the executions whose published files its listing offered, and the objects of those files, and pins only those: running jobs keep collecting their other stale objects during a transfer, and a lease left by an interrupted sync (a dropped VPN) holds back cleanup of its executions only until it expires 15 minutes after its last renewal. The next listing removes expired leases. Each listing also deletes the objects that terminated executions' publications no longer reference, which a job that died before collecting its own leaves behind. A metrics sync downloads no checkpoints, so it cleans nothing. Runs without an execution policy are never cleaned automatically: their shared-workspace tree can still receive post-run outputs. A cleaned execution can no longer be the parent of a cluster study continuation; continue from its downloaded export instead.

All executions publish into one work root, so the site's quota is shared: on ARC, 40 GB of `/home` with the site venv (about 6 GB). Two execution policy limits keep it in bounds. `max_published_bytes` caps one execution's published objects (3 GB on ARC; the job stops publishing when it is reached), and `max_work_bytes` (default 10 GB) refuses to stage a new execution while the work root holds more, measured at most once a minute. When a launch is refused, sync results so the cluster removes finished runs, then launch again.

Clean one execution explicitly:

```bash
venv/bin/python run_pipeline.py site clean cluster/cpu EXECUTION_ID --preview
venv/bin/python run_pipeline.py site clean cluster/cpu EXECUTION_ID
```

Cleanup requires a full reverified local manifest, confirmed termination, no continuation pin, and no transfer lease. A run without an execution policy also waits until no other job is active or unknown, since its outputs sit in the shared project tree; a managed execution's publication is its own. It removes that execution's published objects, staged inputs, and reclaimable workspace; compact receipts/manifests/source identity remain. An interrupted deletion is retryable. Back up scientific results independently first.

On the cluster, inventory unclassified data and preview managed temporary collection:

```bash
venv/bin/python run_pipeline.py site inventory
venv/bin/python run_pipeline.py site maintenance
# After reviewing its candidates:
venv/bin/python run_pipeline.py site maintenance --apply
```

Expired managed uploads/transfers are reclaimed at bounded sync maintenance points. Source GC uses ownership and surviving receipt references under the same project mutation lock as submission. Active transfer leases renew during retrieval. Unclassified uploads/workspaces/sync copies are inventory-only and are never moved/deleted automatically.

Sites without an execution policy run in the shared workspace and do not get the scratch publication guarantees. A live SQLite study from such a run cannot be synced from the login node: export it on its owning compute node, or sync after its processes close.

### Worker threads and shutdown diagnostics

Allocation cores and worker threads are separate: serial cluster workers default to one
thread, bounded by the allocation. Set `site.threads_per_worker` explicitly when a
workload benefits from more threads. The supervisor logs the chosen count and deadline;
the SB3 development runner logs evaluation durations and progress every 30 seconds.

Set `resources.time` on long sweeps explicitly. Omitting it inherits the partition
default, which can be short on shared partitions. Sync preserves the raw
accounting state, cancellation attribution when supplied, reason, elapsed time and time
limit. A SIGTERM near `SLURM_JOB_END_TIME` is reported as a likely pre-timeout warning;
other SIGTERMs remain unattributed unless accounting supplies the cause. After producers
stop, unfinished seed records and tuning trials are finalized before the final export.

### Detached batch launches

For a site with `auto_submit: true` and an `sbatch` submission shell, Run submits through the desktop queue. Queue adds a launch for the next queue start. The same runner accepts a CLI launch with the IDE closed.

```bash
venv/bin/python run_pipeline.py site launch cluster/cpu --experiment group/experiment --detach
venv/bin/python run_pipeline.py site status cluster/cpu --ticket TICKET
```

The first command returns the ticket and its local log and status paths once the runner saves the configuration. Repeat `--experiment` to queue several experiments together in the order given. Repeat `--override key=value` to supply Hydra overrides. Consecutive waiting launches for the same site and submission settings share an upload and one submission allocation. The remote project keeps reusable file contents by SHA-256. Each ticket retains its own manifest, including when two snapshots contain different versions of the same recipe.

An accepted ticket shows the outer Slurm job ID. The batch script processes its tickets in queue order and writes a receipt and log for each. Site Status or Sync retrieves the submission outcome and confirmed training job IDs. The Monitor queue shows the result on the ticket's card. Select the card to open its log. Training progress continues through the usual site sync.
