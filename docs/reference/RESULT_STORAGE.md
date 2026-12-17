# Saved result layout

Unique saved runs live inside their experiment folder:

```text
src/usr/results/<artifact-root>/<group>/<experimentID>/<run>/...
```

`experimentID` retains recipe subdirectories. The IDE's **Timestamp experiment** option creates a timestamped run folder on every launch, with a counter for collisions. The global Theta `config.yaml` defaults `experiment_stamp_format` to `"%H%M-%m%d"` in local time. A folder named `1111-1130` appears in the IDE as **11:11 Nov, 30**. Additional launches of the same experiment in that minute appear as **11:11 Nov, 30 (1)**, **11:11 Nov, 30 (2)**, and so on. The setting also accepts the previous format, `"%Y%m%d-%H%M%S"`. Repeated-seed executions use a timestamp plus a UUID suffix. Cluster submissions use their execution UUID. A repeated-seed execution launched with an already unique IDE or cluster result ID reuses that run folder. Logs, checkpoints, plots, and other artifacts share the same result ID. Recovery keeps its selected result ID.

The Results panel groups these saves under one experiment. Only saves nested inside the experiment folder are grouped; a sibling folder such as `experiment_20261112-120000` is an experiment of its own. The exception is a cluster execution published beside its experiment as `experiment__<32-hex execution id>`: sites keep that name and every sync rewrites it locally, so the Results tree lists it as run `<execution id>` of `experiment` without moving it. Subdirectories between the group and the experiment show as folders, so `BlendRL/Cartpole/LearnFast` appears as BlendRL → Cartpole → LearnFast, with one row per save below it. The title above the tabs names the selected run.

Runs that use the configured experiment ID without a launch suffix write directly to that folder. Replacing, archiving, viewing, or deleting such a run excludes the saved runs nested inside it. Experiment renames move the enclosing folder and update execution references. Individual saved runs can also be renamed.

## Recorded parameters

A tuner that declares winner promotion writes `best_params.yaml` under `src/usr/results/checkpoints/<group>/<resultID>/<method>/`. The result ID includes the launch suffix for a stamped run. The file stores a flat mapping of overrides (`agent.<key>`, `model.<key>`, or a bare agent key). To reuse it, set `from_study` on a method to `<group>/<resultID>`. Append `/<method>` to name a different source method. An unqualified result ID without a slash can also resolve within its own group.
