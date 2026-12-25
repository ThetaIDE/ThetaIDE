# Cluster jobs

Run experiments on a Slurm cluster from the desktop or the terminal. [Cluster storage and sync](../reference/CLUSTER_STORAGE.md) explains what happens underneath.

Install **Slurm scheduler** from the Hub first ([instructions](../reference/SCHEDULER_CONTRACT.md#installing-a-scheduler)); without it no cluster settings appear. Upload, submission and sync happen only when you ask for them, and closing the desktop does not cancel a submitted job. OpenSSH owns authentication; Theta never stores passwords.

## Set up a site

Settings are in layers, each shared with a different audience:

| Layer | Where | Share it with |
| --- | --- | --- |
| Scheduler | the Slurm package from the Hub | anyone |
| Cluster: address, partitions, storage, login rules | a site package, `site/SITE/_defaults.yaml` | people who use that cluster |
| You: username, key, folder, mail, account, sync choices | `overrides/configs/site/SITE/_user.yaml` | nobody |
| Job: partition, cores, time, datasets | the experiment | anyone |

If someone shared a package for your cluster, install it and add your access. Otherwise the first command creates one under `components/SITE`:

```bash
theta component install arc-site-3.0.0.zip                       # a shared package, or:
theta site configure cluster --scheduler slurm --host ADDRESS --remote-root /home/USER/ThetaIDE

theta site configure cluster --user USER --identity-file ~/.ssh/KEY --remote-root /home/USER/ThetaIDE
```

Then check the connection and upload an experiment's bundle:

```bash
theta site check cluster/cpu
theta site push cluster/cpu GROUP/EXPERIMENT
```

`site push` prints the `command` that submits what it uploaded. Run it on the cluster within 7 days ([bundle uploads](../reference/CLUSTER_STORAGE.md#bundle-uploads)).

On the cluster, create the environment in home storage, then install what the pushed bundle lists. Settings → Terminal → Cluster sites generates this setup for a chosen experiment.

```bash
mkdir -p /home/USER/ThetaIDE && cd /home/USER/ThetaIDE && python3 -m venv venv
venv/bin/python -m pip install -r .thetaide/requirements.txt   # after the first push
```

**Requirements.** Both ends need rsync 3 or newer, and the login node needs `sacct`. Transfers use SSH BatchMode, so authenticate in a separate terminal first. macOS ships an rsync that is too old: `brew install rsync` and set `connection.rsync_executable` to its absolute path (`/opt/homebrew/bin/rsync` on Apple Silicon).

**Your settings.** `_user.yaml` lists what you can set and wins over the cluster's defaults, so any site setting can go there. The package ships the file blank; `theta site configure` or `theta component config override site/SITE/_user` creates your copy. Export a package with `theta component export SITE-site --out FILE.zip`: your copy stays out, and the export stops if your username, key, folder, mail address or account appears in any of the package's files.

**Profiles.** Variants such as `site/SITE/cpu.yaml` build on the defaults; one profile is enough. An experiment can change `resources` (partition, cores, time) and, under `site`, settings such as `threads_per_worker`, `extra_env_vars` and `execution.inputs`. The rest of `connection`, `submission_shell` and `auto_submit` always come from the profile.

| Setting | Use |
| --- | --- |
| `resources.partition`, `resources.gpus`, `resources.time` | Allocation defaults. Set `time` for long runs: omitting it inherits the partition's default |
| `connection.user`, `connection.identity_file` | Your username and private key. Unset, your SSH config decides |
| `connection.remote_root` | The remote workspace. Keep it in home storage, not scratch or work. After a workspace layout change, use a new directory |
| `connection.python`, `site.venv_dir` | The Python that submits, and the environment the job uses. Set both to change environments |
| `connection.control_python` | A Python for the login node, when `connection.python` exists only on compute nodes |
| `connection.ssh_connect_timeout_seconds` | Time allowed to connect (default 60) |
| `connection.remote_rsync` | The rsync executable on the cluster |

SSH aliases of the cluster go in the site package's `ssh_config`, without usernames or keys; Theta never edits your own.

### Clusters that allow only scheduler commands on the login node

Point `connection.host` at an SSH alias for a compute node you hold, whose `ProxyCommand` runs `ssh -W <node>:22 <login>`. That node needs `sbatch`, `sacct`, `squeue` and the site's Python. For each launch or sync, request a node with `salloc --no-shell`, record it where the alias reads it, run the command, then `scancel` it; a script in the site package can wrap this. The submission job is separate, so releasing the node never interrupts it. The desktop's Run and Sync do not borrow a node: use the command line.

If you change a site's `connection.host`, replace the old host prefix in `.thetaide/logs/clusters/transfers.json` (keys are `host:remote_root:path`), or sync reports "Local output collision".

### Datasets

Datasets are not uploaded unless the site's policy declares them:

```yaml
execution:
  inputs:
    - source: data/datasets/pilot.csv
      target: data/datasets/pilot.csv
```

Sources are relative to the workspace, targets must be below `data/datasets/`, and links are rejected. Every push and launch uploads them; a missing source stops the push. `site push SITE EXPERIMENT --include-datasets` uploads every dataset instead.

## Launch

**Run** saves the experiment, opens a shell in the Terminal pane and uploads. Then, depending on the site:

| Site | What Run does |
| --- | --- |
| Default | Opens an SSH session in the remote project. Paste the copied command to submit |
| `submission_shell` | Starts that remote shell first, such as `[salloc, "-n", "1", "--time=00:15:00"]`. Paste the command at its prompt |
| `auto_submit: true` with an `sbatch` submission shell | Submits through the desktop queue, with nothing to paste |
| `interactive_allocation` | Runs the job inside an allocation your local helper opens. Keep the terminal open for the whole run |

Closing the shell or pressing Escape cancels an upload. It never cancels a job Slurm has accepted.

To submit by hand from the remote workspace, add `dry_run=true` to check first:

```bash
venv/bin/python run_pipeline.py GROUP/EXPERIMENT site=cluster/cpu
```

The receipt prints the execution ID and job ID. Raw flags and inherited `SBATCH_*` variables cannot override resources; the error names the variables to unset.

For `auto_submit`, bound the submission job with `timeout`. Avoid `srun` and `salloc … srun`, whose allocation can stay held if the process is killed ([details](../reference/CLUSTER_STORAGE.md#submission-shells)):

```yaml
submission_shell: [timeout, --foreground, --signal=HUP, 15m, sbatch, --wait, --job-name=theta-submit, --nodes=1, --ntasks=1, --cpus-per-task=16, --time=00:15:00]
```

For `interactive_allocation`, set `command` to your helper's argument list. It receives one shell-quoted string of allocation flags and an `srun` command, which it must pass to `salloc`. An optional `prepare` command runs locally first. The site needs a scratch execution policy.

### Detached batch launches

A site with `auto_submit: true` and an `sbatch` submission shell also accepts launches with the desktop closed:

```bash
theta site launch cluster/cpu --experiment GROUP/EXPERIMENT --detach
theta site status cluster/cpu --ticket TICKET
```

The first command returns a ticket with its local log and status paths. Repeat `--experiment` to queue several in order, and `--override KEY=VALUE` for Hydra overrides. Waiting launches with the same site and submission settings share one upload and one submission job. The ticket's card in the Monitor queue shows the outcome.

## Submission and concurrency

An allocation runs **one trial and one training seed at a time**: Optuna `n_jobs > 1` and `variability.parallel_runs > 1` are rejected. Seeds run in turn with `parallel_runs: 1`.

**One job per method** (`one_job_per_method: true`) submits one allocation per enabled method. The jobs still form one launch, with one result folder, one Monitor run and one sync. Plots are made after syncing. To continue a study, select its single method.

Slurm does not support `plot_only` (plot synced results locally with `wipe=false`), workflows, remote dashboards, automatic requeue or `recover=true`.

Serial workers use one thread by default, whatever the allocation's cores; set `site.threads_per_worker` to change it. When a job ends early, unfinished seeds and trials are finalized before the export.

## Sync

Sync is manual and skips unchanged files. It reports the last published cluster data.

| Control | Pulls |
| --- | --- |
| **Sync** in Monitor | Everything new from every site with a queued or running job, plus the displayed run's site |
| Sync icon in the Experiment tree | All results of the selected experiment |
| Sync icon in the Results tree | The selected run |

```bash
theta site sync cluster/cpu --mode results --experiment GROUP/EXPERIMENT
theta site sync cluster/cpu --mode metrics --execution EXECUTION_ID
theta site status cluster/cpu
```

Without `--mode` and `--diagnostics`, `site sync` uses your `sync.mode` and `sync.diagnostics`. Scope a sync with `--execution`, `--experiment` or `--launch`. `metrics` mode pulls scalars, status and logs; add `--diagnostics` for monitor arrays. The desktop always pulls full results. Close the sync log to cancel a transfer. Launches and syncs of one project wait for each other.

A run whose job ended but whose publication failed appears in Results as **incomplete results**. Python errors are in `data/results/sites/<execution_id>/pipeline.err`, in Slurm's stderr, and under Results → Files. If the scheduler's status is unknown, sync again.

## Continue a study

Add trials to an exported study whose execution has ended, from the remote workspace:

```bash
venv/bin/python run_pipeline.py GROUP/EXPERIMENT site=cluster/cpu \
  ++study_continuation.execution_id=PRIOR_EXECUTION_ID \
  ++study_continuation.export_sha256=EXPORTED_DATABASE_SHA256 \
  ++study_continuation.study_name=EXACT_STUDY_NAME \
  tuning.options.optuna.n_trials=3
```

Take the hash from the `category: database` entry of the prior publication manifest. Keep the same recipe, packages, objective and search space; submission settings, time and trial count may change. Continue the latest attempt, not an earlier one.

Finished trials keep their history, and trials that were running are marked failed. Samplers restart from their configured seed. This continues the study, not the training of an interrupted model.

## Cleanup

After each successful full sync, Theta removes from the cluster every ended run that is completely downloaded and verified here. Set `sync.clean: false` in your settings to keep them; you then free the space yourself with `site clean`. Theta always keeps failed tuning runs, runs synced only with `--mode metrics`, and runs on a site without an execution policy. A removed run cannot be continued on the cluster. Every sync also frees staged inputs and code that only ended jobs used.

Two execution policy limits protect the shared quota: `max_published_bytes` caps what one execution publishes, and `max_work_bytes` (default 10 GB) refuses a launch while the work root holds more. If a launch is refused, sync and launch again.

```bash
theta site clean cluster/cpu EXECUTION_ID --preview   # then without --preview
```

Run these on the cluster. `maintenance` lists candidates until you add `--apply`:

```bash
venv/bin/python run_pipeline.py site inventory
venv/bin/python run_pipeline.py site maintenance
```

A site without an execution policy runs in the shared workspace. Its live SQLite study cannot be synced from the login node: export it on its compute node, or sync after its processes close.
