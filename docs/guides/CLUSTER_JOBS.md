# Cluster jobs

Run experiments on a Slurm cluster from the desktop or the terminal: set up a site, launch, sync the results back, and continue or clean up old runs. [Cluster storage and sync](../reference/CLUSTER_STORAGE.md) explains what happens underneath.

Slurm support is the `slurm` scheduler component. Install **Slurm scheduler** from the Hub first ([instructions](../reference/SCHEDULER_CONTRACT.md#installing-a-scheduler)); without it no cluster settings appear. Upload, submission and sync happen only when you ask for them. A full sync then removes runs from the cluster that it has completely downloaded and verified ([cleanup](#cleanup)). Closing the desktop does not cancel a submitted job. OpenSSH owns authentication, and Theta never stores passwords.

## Set up a site

Each cluster is a site package you author in the workspace, under `components/SITE`; the Slurm component ships no site profiles. Create one with `run_pipeline.py site configure SITE --scheduler slurm --host ALIAS --remote-root PATH`, then edit its profiles (`site/SITE/_defaults.yaml` and variants such as `site/SITE/cpu.yaml`). The examples below use a site named `cluster` with a CPU variant `cluster/cpu`.

Set `resources.partition`, `resources.gpus`, and any other allocation defaults in each profile. For example, set `gpus: 0` in a CPU profile and `gpus: 1` in a GPU profile, using the partition names your administrator provides.

A cluster needs only one profile. An experiment changes what its own job needs without another one: `resources` (partition, cores, time), and under `site` settings such as `threads_per_worker`, `extra_env_vars` and `execution.inputs`. To run in another Python environment, set both `site.venv_dir`, which the job uses, and `site.connection.python`, which submits it. The rest of `connection`, `submission_shell` and `auto_submit` always come from the profile.

Keep the remote workspace and its Python environment in home storage. `connection.remote_root` is that workspace, for example `/home/USER/ThetaIDE`. Helpers resolve its interpreter to an absolute path. Do not configure `/scratch` as the remote project directory or create the environment under `/work`. A remote root keeps the workspace layout it was created with (`layout` in its `.thetaide/workspace.json`); a push or launch refuses a remote root in another layout, so point `connection.remote_root` at a new directory after a layout change.

If the training interpreter is available only on compute nodes, set `connection.control_python` in the site profile to a Python executable that runs on the login node. It can be an absolute path or relative to `connection.remote_root`. Sync, status, and other login helpers use this interpreter. Interactive allocation steps use `connection.python`. If `control_python` is omitted, the login helpers also use `connection.python`.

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

`site push` prints a `command` that submits what it uploaded, even if someone pushes again first. Run it on the cluster within 7 days. See [bundle uploads](../reference/CLUSTER_STORAGE.md#bundle-uploads).

Both ends need rsync 3 or newer. The login node needs Slurm accounting through `sacct` so Theta can confirm that jobs have ended. Authenticate/MFA in a separate terminal first; transfers use SSH BatchMode. Edit SSH aliases in the site component's `ssh_config`. No operation edits home SSH configuration.

Sync, upload, and remote checks allow 60 seconds to establish each SSH connection. For a slower login host, set `connection.ssh_connect_timeout_seconds: 120` (a positive integer) in the site's `_defaults.yaml`. This setting also applies to rsync's SSH transport; it controls connection setup, not the duration of a download. A connection timeout can also indicate an unreachable host or a required VPN; increasing it does not resolve those network problems.

On macOS, `/usr/bin/rsync` may be Apple's openrsync (rsync 2.6.9 compatibility), which does not support the protected-argument upload flags. Install modern rsync with `brew install rsync`, then set `connection.rsync_executable` in the site component to its absolute path: typically `/opt/homebrew/bin/rsync` on Apple Silicon or `/usr/local/bin/rsync` on Intel. Check the installed location with `brew --prefix rsync`; its executable is under `bin/rsync`. Pinning the absolute path avoids differences between terminal and desktop-app PATHs. Keep `remote_rsync` separate: it names the executable on the cluster.

Install dependencies in the cluster's home environment after upload:

```bash
cd /home/USER/ThetaIDE
venv/bin/python -m pip install -r .thetaide/requirements.txt
venv/bin/python -m pip check
```

`.thetaide/requirements.txt` comes with the pushed bundle and lists the application's Python requirements and those of the providers that experiment selects (a tuner's only when it tunes). Settings → Terminal → Cluster sites generates this setup for a chosen experiment; inspect it before running. Setup generation itself makes no connection. Environments are never copied from the desktop. Submission checks the running interpreter against the bundle's requirements and names any that are missing.

### Clusters that allow only scheduler commands on the login node

Some clusters allow nothing but `salloc` and `sbatch` on the login node: no transfers, helpers or status commands. On such a site, point `connection.host` at an SSH alias for a compute node you hold, and keep the login node as a relay only. The alias's `ProxyCommand` runs `ssh -W <node>:22 <login>`, so the stream passes through the login node encrypted and every Theta command, rsync and `sbatch` runs on the node. The compute node needs the scheduler's client commands (`sbatch`, `sacct`, `squeue`) and the site's Python. Borrow the node for each operation and give it back afterwards: request it with `salloc --no-shell`, record its node where the alias reads it, run the launch or sync, then `scancel` it from the node. A small script in the site package can wrap those steps. The batch submission job stays a separate `sbatch` job, so releasing the borrowed node never interrupts a submission. Desktop Run and Sync buttons do not borrow a node themselves; use the command line for such a site.

The local sync ledger (`.thetaide/logs/clusters/transfers.json`) keys files by `host:remote_root:path`. If you change a site's `connection.host`, rewrite the old host prefix in the ledger once, or sync will refuse to overwrite the files it already fetched ("Local output collision").

### Datasets

Datasets are excluded by default. Declare only required input copies in the site's policy, for example:

```yaml
execution:
  inputs:
    - source: data/datasets/pilot.csv
      target: data/datasets/pilot.csv
```

Sources are control-project-relative, links/traversal are rejected, and targets must be below `data/datasets/`. Every push and launch uploads the declared input sources to control storage (a missing source stops the push), and the bundle check accepts a dataset the experiment reads from a declared input target. `site push SITE EXPERIMENT --include-datasets` uploads every dataset instead. Submission stages only declared inputs to work, then the allocation copies them to scratch. Input byte/file/free-space limits apply. Relative runtime paths resolve from scratch.

## Launch

In the desktop, **Run switches to the Terminal pane and creates a new shell** in its existing shell list. That shell shows snapshot preparation, live rsync progress and verification. With a standard batch site it then opens an interactive SSH session. Upload errors remain visible in the shell and stop the launch. Existing shells stay available in the list.

Use **Close shell**, or press Escape in the launch shell, to terminate that shell's upload/SSH process and close its connection. After the launch ends, Enter does not rerun it. Switching panes or selecting another shell keeps the session running. Closing the main window also closes its terminal sessions. A late startup callback cannot reopen a closed shell. Jobs already accepted by Slurm continue independently.

The experiment is saved before upload. Once SSH is ready in the configured remote project root, paste the copied command and press Enter:

```bash
venv/bin/python3 run_pipeline.py GROUP/EXPERIMENT
```

The saved experiment supplies the site and parameters. Run submits automatically only when the site sets `auto_submit: true` (below); using Close shell during upload ends the local handoff, while closing it after a confirmed Slurm job ID does not cancel that job.

To submit by hand, run from the remote workspace:

```bash
venv/bin/python run_pipeline.py GROUP/EXPERIMENT site=cluster/cpu dry_run=true
venv/bin/python run_pipeline.py GROUP/EXPERIMENT site=cluster/cpu
```

The receipt prints the execution ID and job ID. Each attempt gets fresh execution/result identities. Resources come from the selected site profile. Use an explicit experiment walltime for longer runs after checking the partition's limits with `scontrol show partition PARTITION`. Resource directives, GRES, and managed behavior cannot be overridden through raw flags or inherited `SBATCH_*` variables. Unset conflicting submission variables explicitly; the error lists their names.

### Submission shells

A batch site can set `submission_shell` to a remote argument list, such as `[salloc, "-n", "1", "--time=00:15:00"]` on a cluster configured to open an interactive compute shell. Play starts that shell in the configured remote project directory. Paste the copied command at its prompt to submit the separate batch job.

Set `auto_submit: true` in the site profile to skip the paste. Use an `sbatch` submission shell with it: the launch script then runs as a short batch job that Slurm releases when the script ends. Bound it with `timeout`:

```yaml
submission_shell: [timeout, --foreground, --signal=HUP, 15m, sbatch, --wait, --job-name=theta-submit, --nodes=1, --ntasks=1, --cpus-per-task=16, --time=00:15:00]
```

Avoid `srun` or `salloc … srun` here. If that process is killed, its allocation can stay held until the cluster's interactive limit. [Submission shells](../reference/CLUSTER_STORAGE.md#submission-shells) has the details.

### Detached batch launches

For a site with `auto_submit: true` and an `sbatch` submission shell, Run submits through the desktop queue. Queue adds a launch for the next queue start. The same runner accepts a CLI launch with the IDE closed.

```bash
venv/bin/python run_pipeline.py site launch cluster/cpu --experiment group/experiment --detach
venv/bin/python run_pipeline.py site status cluster/cpu --ticket TICKET
```

The first command returns the ticket and its local log and status paths once the runner saves the configuration. Repeat `--experiment` to queue several experiments together in the order given. Repeat `--override key=value` to supply Hydra overrides. Consecutive waiting launches for the same site and submission settings share an upload and one submission allocation. The remote project keeps reusable file contents by SHA-256. Each ticket retains its own manifest, including when two snapshots contain different versions of the same recipe.

An accepted ticket shows the outer Slurm job ID. The batch script processes its tickets in queue order and writes a receipt and log for each. Site Status or Sync retrieves the submission outcome and confirmed training job IDs. The Monitor queue shows the result on the ticket's card. Select the card to open its log. Training progress continues through the usual site sync.

### Interactive Slurm allocations

For a site that already has a local allocation helper, add `interactive_allocation` to its private site profile. Set `command` to the helper's local argv prefix. The Slurm component appends one shell-quoted argument string containing the allocation flags and an `srun` command. The helper must pass that string to `salloc` as command-line text. An optional `prepare` argv runs locally first, for example to make the network available for the upload. Keep personal site settings in an ignored workspace override under `config/site/`.

**Run** prepares the connection, stages the upload through the login node, then calls the helper. On the compute node, `srun` verifies and activates that upload with the configured Python before starting Theta. Theta checks the Slurm allocation and bundle identity before preparing the receipt, scratch runtime and result publication. Keep the terminal connected through the run because closing the shell can end an interactive allocation. The site requires a scratch execution policy.

## Submission and concurrency

Slurm admits **one active trial and one active training seed per allocation**. Requests for Optuna `n_jobs > 1` or `variability.parallel_runs > 1` fail clearly. Local parallel trials retain the workstation resource pool and remain supported. Within-allocation parallel admission/contention is not qualified. A two-seed experiment can run its seeds serially with `parallel_runs: 1`.

Enable **One job per method** in the Experiment box (`one_job_per_method: true`) to submit one independent batch allocation per enabled method. Each keeps the experiment's resource request and runs its own trials and seeds. The batch scheduler decides when allocations run. The jobs still form one launch: they write into one result folder (one stamp) with a folder per method, the Monitor shows them as one run whose methods you pick from the title, and **Sync** pulls them together. Plots are made after syncing, since each job sees only its own method. For an existing study continuation, select its single method.

`plot_only` on Slurm is rejected before plotting starts. Plot synced prior results locally with their original result identity and `wipe=false`. Workflow DAGs, remote dashboards, automatic requeue, and `recover=true` are unsupported.

### Worker threads and walltime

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

## Sync

In Monitor, **Sync** is a direct button that pulls, once per click, everything not yet downloaded from every site with a queued or running remote job, plus the displayed run’s site: all of those sites’ executions, with metrics, logs, diagnostics, plots, and checkpoints. Unchanged files are skipped. Sites are pulled one after another; a site that fails is reported and the others still sync. Each pull reads one published snapshot. A sealed publication manifest (or finalized legacy artifacts) moves the run into Results. Confirmed terminal allocations also leave Monitor even if publication failed; Results exposes their downloaded metrics and logs with an **incomplete results** label. Publication completeness and cleanup eligibility remain separate from job termination. Later publications can be pulled manually from the experiment tree, even after Monitor closes.

In the Experiment panel, selecting an experiment with a non-local site shows a square **Sync** icon in the file tree toolbar (hover to see the site name). Click it to pull all published results, including monitor diagnostics, for the selected experiment on that site. This is the only sync control in the experiment tree. The Results run tree has the same icon: it shows only when the single selected run ran on a site other than local, and pulls that run’s execution. The run list and Results refresh after transfer; synced running or queued remote jobs also make the Monitor visible. Sync is manual and reflects the last published cluster data. Launches and syncs share one project lock: a launch upload or manual sync waits for another running sync, and on the cluster, activation and submission wait for a sync that is indexing results.

The Experiment and Results tree Sync icons open a named log in the Terminal pane, showing SSH/rsync commands, transfer output, and a `Saved <local path> (<bytes> bytes)` line after each verified result is placed locally. Completion reports files saved, unchanged files, downloaded bytes, and the local destination. When experiment sync finishes, its terminal log closes automatically and returns to the Experiment panel, unless you navigated elsewhere during transfer. Monitor Sync streams to Console and keeps you in your current view. Close the sync log to cancel a running transfer. Errors are reported in a dialog, and output remains available in Console. An unchanged sync explicitly reports no new files. Internal manifests and captured experiment configurations are omitted from console output. Scheduler errors remain visible; unknown scheduler status does not finalize a publication or count as confirmed active work. Sync again to resolve scheduler uncertainty. No sync fabricates a seal or repairs missing scratch outputs.

Monitor’s Queue includes local work and remote executions last confirmed queued or running by the scheduler. Remote cards show their site, Slurm job ID, and last-sync time; clicking opens that experiment in Monitor. Remote cards use locally synced telemetry and cannot cancel through the local job manager. A later sync updates or removes completed allocations from this queue.

From a terminal:

```bash
venv/bin/python run_pipeline.py site sync cluster/cpu --mode metrics --execution EXECUTION_ID
venv/bin/python run_pipeline.py site sync cluster/cpu --mode metrics --diagnostics --execution EXECUTION_ID
venv/bin/python run_pipeline.py site sync cluster/cpu --mode results --execution EXECUTION_ID
venv/bin/python run_pipeline.py site sync cluster/cpu --mode results --experiment GROUP/EXPERIMENT
venv/bin/python run_pipeline.py site sync cluster/cpu --mode results --launch LAUNCH_ID
venv/bin/python run_pipeline.py site status cluster/cpu
```

The CLI metrics mode defaults to scalars/status/logs; add `--diagnostics` for monitor arrays. Monitor Sync and the file-tree icon always request full results. Results retrieves every owned published artifact. The cluster applies the `--execution`, `--experiment` and `--launch` filters, so a scoped sync never lists unrelated history. Scheduler queries are batched and briefly cached; known terminal states are not queried again.

Cluster Python stderr is retained in `data/results/sites/<execution_id>/pipeline.err` and in Slurm stderr; `pipeline.log` remains the combined stdout/stderr history. Nested training workers also retain a sibling `.err` file and forward stderr separately, preserving original dependency tracebacks. Error files are published with other metrics/logs and preview as text in Results → Files. Opening a failed run selects a nonempty Python error log, scheduler error preview, or legacy combined pipeline log without requiring a local job ID. Final publication failures are also written to Slurm stderr so they remain diagnosable when payload publication cannot finish.

## Continue a study

Continue a selected exported study explicitly, using a confirmed terminal prior execution:

```bash
venv/bin/python run_pipeline.py GROUP/EXPERIMENT site=cluster/cpu \
  ++study_continuation.execution_id=PRIOR_EXECUTION_ID \
  ++study_continuation.export_sha256=EXPORTED_DATABASE_SHA256 \
  ++study_continuation.study_name=EXACT_STUDY_NAME \
  tuning.options.optuna.n_trials=3
```

Run this in the remote workspace. Select the hash from the prior publication manifest's `category: database` entry, not an unverified live database. This adds new trials to the exported history. The same source/provider identity, runtime dependency versions, objective, and search-space configuration are required; submission/time/trial-count settings may change. Keep the same recipe and supply changes as overrides. One lineage owner is allowed; continue its latest attempt instead of branching. Unknown prior allocations block continuation.

Restore verifies chunks and database integrity on compute, preserves completed/pruned/failed history, marks exported RUNNING trials failed with interruption provenance, and assigns new trial/output identities. Prior checkpoint dependencies remain pinned. Samplers restart from their configured seed; the next suggestions need not match an uninterrupted run. This is **study continuation**, not training model/optimizer/RNG resume. Complex seed-panel checkpoint references still need live qualification before use.

## Cleanup

After each successful full sync, Theta removes from the cluster every ended run whose results are completely downloaded and verified on this machine. The cluster rechecks before deleting; a run it refuses stays there, and the console says why. These runs are never removed automatically: a failed tuning run, because a continuation may need it; anything you synced only with `--mode metrics`; and runs on a site without an execution policy. A cleaned run can no longer be the parent of a cluster study continuation, so continue from its downloaded export instead.

Every sync also frees the staged inputs and code archives that only ended jobs used, including jobs cancelled before they started.

All executions publish into one work root, so they share its quota. Two execution policy limits keep it in bounds. `max_published_bytes` caps one execution's published objects (the job stops publishing when it is reached), and `max_work_bytes` (default 10 GB) refuses to stage a new execution while the work root holds more, measured at most once a minute. When a launch is refused, sync results so the cluster removes finished runs, then launch again.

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

Sites without an execution policy run in the shared workspace and do not get the scratch publication guarantees. A live SQLite study from such a run cannot be synced from the login node: export it on its owning compute node, or sync after its processes close.
