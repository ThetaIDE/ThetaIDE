# Cluster storage and sync

How a cluster run stores, publishes and syncs its results. For the steps to run and sync a job, see [Cluster jobs](../guides/CLUSTER_JOBS.md). The scheduler interface and bundle format are in the [scheduler contract](SCHEDULER_CONTRACT.md).

## Storage roots

A site's versioned `execution` policy resolves `{user}`, `{uid}`, `{project_id}`, and `{control_root}` through an allowlist. No shell expansion is used.

An example policy on a cluster with home, `/work` and job-local `/scratch` storage:

| Root | Purpose |
| --- | --- |
| home control workspace | the activated bundle, interpreter, bundle archive store, submission receipts, scheduler stdout/stderr |
| `/work/{user}/thetaide/{project_id}` | declared inputs and immutable published objects/manifests |
| unique `theta-EXECUTION-…` directory under job-local `/scratch` | extracted bundle, provider state, cwd, datasets, all training outputs, exclusively owned live SQLite |

Scratch must exist, be writable, and be local storage. Missing/network scratch fails explicitly. There is no NFS execution or database fallback. Several allocations can share a node, each with its own scratch tree/database.

New work uploads/publications get current mtimes, while bundle archive/input metadata retains original timestamps. Do not touch older results to defeat a work filesystem's age-based purge. Scientific results need independent durable backups.

## Bundle uploads

`site push SITE EXPERIMENT [OVERRIDES…]` composes the experiment locally and uploads its bundle (`theta.bundle/v1`, described in `.thetaide/bundle.json`): the application without the desktop, the packages the experiment selects with their declared component dependencies, the workspace configuration outside `experiment/` plus the experiment files it reads, authored rules, and the workspace identity. Results, datasets, other experiments and unselected packages stay home. The experiment must run on `SITE`. Before uploading, the bundle must compose the experiment on its own.

Push compares bundle files by checksum and reuses matching files from the activated workspace and the latest available staging upload. A retry can reuse the staged files even if the previous launch failed before activation. A parameter-only YAML edit transfers that YAML and updated bundle metadata. Activation verifies every file against the manifest, removes files the previous bundle had and this one does not, and retains one immutable archive per bundle digest under `.thetaide/bundles/` while a job may still start from it. The remote workspace holds the most recently activated bundle. Shared-workspace submissions build their own bundle at submission; scratch execution pins the pushed archive, so later pushes cannot change queued or running jobs. Continuation requires the parent's bundle digest.

Every site profile with the same `connection.remote_root` shares that one active bundle. Activation and submission therefore take turns under `.thetaide/site-launch.lock`:

- A launch holds the lock from activating its own upload until its jobs are submitted. On a site with `interactive_allocation`, that lasts until the run ends.
- `site push` waits up to 10 minutes for a launch that is submitting, then fails without changing the active bundle.
- The `command` that `site push` returns takes the lock, activates that push's upload again and submits it, so it runs what was pushed even if another push came later. It needs the `flock` command on the cluster, and it must not run inside another `flock` on the same file. It works for 7 days, until a sync may delete the upload.

Each launch also submits all its jobs from the bundle that was active when it started. If you type `run_pipeline.py EXPERIMENT` on the cluster yourself, nothing holds the lock; a push that lands meanwhile stops the submission with an error that names the jobs already submitted.

## Submission shells

Set `auto_submit: true` in the site profile to skip the paste. `site launch SITE --experiment EXPERIMENT` run without a local terminal (from a script or agent) also requires `auto_submit: true`. A scheduler component may then connect without a remote pseudo-terminal. The submission shell also runs detached under `setsid`, with its output in `.thetaide/site-launch/submit-*.log`, which the client follows. Run appends the launch command to `submission_shell`, so the shell runs it and ends once the job is submitted. On Slurm, prefer an `sbatch` submission shell. The launch script then runs as a short batch job that Slurm releases when the script ends, and the job appends its output to the submission log the client follows. An `sbatch` shell requires `auto_submit: true`. Avoid `srun` or `salloc … srun` here: each owns its allocation from the login node. If that process is killed, the allocation can stay held until the cluster's interactive limit. Bound the shell with `timeout`; killing `sbatch --wait` leaves the batch job to finish under its own `--time`.

## Publication from the allocation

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

## Sync transport

For compute-published results, sync reads the committed manifest, skips verified objects already cached locally, and downloads all missing objects in one sequential rsync batch per remote storage root. A typical pull has a work-storage batch and, when needed, a small home-control batch for scheduler log previews. It does not start one rsync or remote Python helper per object. An unchanged pull starts no rsync.

On macOS and Linux, each sync uses a private temporary SSH control socket so indexing, downloads, lease renewal, and release can reuse one authenticated connection. The connection closes after cleanup on success or failure, with a 60-second idle expiry as a fallback. Windows keeps separate SSH connections while retaining batched downloads. The socket is scoped to the sync, without editing home SSH settings or sharing another terminal's master connection.

The download lease lasts 15 minutes and is renewed at five-minute intervals while rsync is running, rather than for every object. Each rsync batch retains the existing one-hour transfer limit. Cancellation or renewal failure terminates the transfer child; sync then attempts lease release. Completed objects from failed batches are checksum-verified and cached on the client, while rsync partial files remain available for retry. Objects are verified before local result reconstruction; corrupt or incomplete data is not installed as a result.

Compute jobs continue to own publication hashing, bundling, and database exports. The login node serves published objects and lightweight control operations; the client verifies hashes and reconstructs results. Use metrics sync during training and full results sync when needed to reduce transferred bytes.

## Sync listings

A sync's listing grows with new work, not with history. Each sync tells the cluster which executions this machine already holds in full: those cleaned from the cluster, and those whose sealed final publication a sync has downloaded and verified (`results_synced_at` in the local receipt). The cluster answers each of those with a one-line stub instead of its record and file list. Each managed execution's file list appears once, in its publication manifest, and the client picks the files its mode wants from it. The listing travels gzip-compressed. The snapshot files a listing copies on the cluster sit flat in one folder, and scratch writes skip forced flushes, because both are slow on a shared filesystem. The workspace's `.thetaide/logs/clusters/syncs.json` keeps each execution once, under the site profile it was submitted through, with its publication state but not its file list. Profiles that share a remote checkout share its executions, so a sync through one refreshes them all.

The listing protocol changes with the cluster's Theta code. When a sync reports that the code on a site predates it, push or launch an experiment there to update the code, then sync again.

For managed execution, login helpers read manifests and precomputed hashes. They never walk scratch, hash checkpoints, or back up live SQLite. Missing immutable objects download into resumable local staging, are checksum-verified, and reconstruct the normal `data/results/…` layout atomically. A second unchanged sync transfers zero payload. Local monitor HTML is generated after newly retrieved complete snapshots; collection no longer reloads all historical arrays to regenerate HTML each time.

An open desktop follows these terminal syncs. Every pull ends by recording itself in `.thetaide/logs/clusters/syncs.json`, and the desktop watches that file with filesystem notifications, not a timer. When another process records a sync, the desktop reloads its runs as its own Sync controls do: Results refresh, and Monitor appears while a synced remote job is still queued or running. Each recorded sync reloads the runs once, whether the notification or a control's own completion arrives first.

## Local cleanup

Downloaded objects wait in `.thetaide/logs/clusters/downloads/`, named by checksum and shared by every site profile, until the results are built from them. After a sync has saved and verified every file, Theta deletes the objects no later sync needs. It keeps only those of a running execution's append-only files (`.csv`, `.jsonl`, logs), so the next sync downloads just what was appended. A sync that stops half way deletes nothing, and the next one resumes from what it has. The same step removes temporary files a killed sync left more than a week ago, and drops finished executions from the transfer ledger. The record of a cluster submission is cleared with [the job's logs](../guides/INSTALL.md#installed-with-a-separate-workspace).

## Diagnostic budgets

Scratch telemetry flushes on a five-second/size boundary and lifecycle events; resource sampling defaults to ten seconds. The default diagnostic policy limits measured storage across all methods/trials/seeds to 128 MiB/1,024 files, with an 8 MiB snapshot cap, per-run shares across planned methods/trials/seeds, and a quarter reserved for final observations. Probe/state files count too. Skipped coverage and reasons are explicit; optional exhaustion does not change objectives/checkpoints. `diagnostic_strict: true` makes unavailable required diagnostics fail. These limits are provisional until representative cluster measurement; exhaustive sampling and full model-state recovery are not promised.

## Automatic cleanup

After each successful sync, unless the site's `sync.clean` is `false`, Theta removes from the cluster every terminated managed execution whose sealed final publication is fully downloaded and verified on this machine. It sends one checksum of each final manifest, and the cluster rechecks termination, the manifest, continuation pins and transfer leases before deleting. A refused execution stays on the cluster; the console names the reason, and the next sync tries again. A failed run without a study is removed the same way once the files of the unsealed publication its job left are all downloaded and verified: that publication never changes again. A failed tuning run keeps its publication, because a study continuation reads it. A sync's download lease names the executions whose published files its listing offered, and the objects of those files, and pins only those: running jobs keep collecting their other stale objects during a transfer, and a lease left by an interrupted sync (a dropped VPN) holds back cleanup of its executions only until it expires 15 minutes after its last renewal. The next listing removes expired leases. Each listing also deletes the objects that terminated executions' publications no longer reference, which a job that died before collecting its own leaves behind. A metrics sync downloads no checkpoints, so it cleans nothing. Runs without an execution policy are never cleaned automatically: their shared-workspace tree can still receive post-run outputs. A cleaned execution can no longer be the parent of a cluster study continuation; continue from its downloaded export instead.

Every sync, of metrics or results and whatever `sync.clean` says, also frees what only ended jobs used, whether or not they published anything (a job cancelled in the queue never does):

- the staged inputs of jobs the scheduler reports as ended, and an hour later the stored datasets no other job links;
- bundle archives that are neither the active bundle nor used by a queued or running job. An archive goes at the first sync after the one that saw its last job end;
- expired uploads and transfer leases.

This runs under the same project lock as activation and submission. Active transfer leases renew during retrieval. Unclassified uploads/workspaces/sync copies are inventory-only and are never moved/deleted automatically.
