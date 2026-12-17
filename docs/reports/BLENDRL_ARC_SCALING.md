# BlendRL ARC scaling measurements

The two pulled ARC Smoke jobs each completed one Optuna trial, one seed, and 2,048 LunarLander training transitions. Both requested four CPUs and zero GPUs. The latest run logged 67 SB3 steps per second at the final rollout and delivered 12.56 transitions per second over the full Slurm allocation.

| Slurm job | Site | Final SB3 SPS | SB3 training time | Slurm elapsed | Allocation SPS | Worker CPU cores in sampled training windows | Peak sampled worker RSS |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 344930 | `arc/default` | 74 | 31.61 s | 160 s | 12.80 | 3.97 over 20.0 s | 1,043 MiB |
| 344944 | `arc/batch` | 67 | 34.80 s | 163 s | 12.56 | 3.98 over 30.1 s | 901 MiB |

- The seed's `metrics.csv` records SB3's cumulative `time/fps` and integer `time/time_elapsed` at each rollout dump. The final dump precedes the last PPO update. Dividing actual transitions by `runtime.json`'s `training_time_seconds` gives 64.80 and 58.85 SPS, including the final update and evaluations.
- The seed's `events.jsonl` contains three and four system samples, respectively, at roughly 10-second intervals. Process CPU is measured in units of 100% per busy core. Worker RSS and host CPU and memory are also sampled. The worker CPU figures in the table use full intervals after training began and include any evaluations within those intervals. The pipeline log records each greedy and sampled evaluation together. These totaled 5.11 s and 6.60 s, respectively.
- The site `submission.json` contains Slurm elapsed time. For job 344944, Theta's recorded job start was about 103 seconds before the training stage began, followed by roughly 32 seconds in that stage and 21 seconds from the final worker telemetry record to Theta's job end. Startup and finalization warrant measurement alongside the training loop. Whole-allocation CPU efficiency needs Slurm CPU-time accounting, which the pulled receipts do not contain.
- The BlendRL SB3 policy adapter selects CPU. Both jobs requested zero GPUs, and the older run's CUDA allocator readings were zero. Theta's GPU memory fields measure PyTorch allocations. GPU engine utilization would require separate instrumentation for a future GPU workload.

## ARC pilot

Only the 4-CPU job of this pilot reached ARC. Its two-environment, 8,192-transition workload predates the GPU rehearsal workload, so the `CPU Seed` recipes under [Next runs](#next-runs) replace these three recipes. The original pilot ran `BlendRL/scaling/ARC Scaling 1 CPU`, `ARC Scaling 2 CPU`, and `ARC Scaling 4 CPU` with the `arc/batch` workflow. Run the three jobs serially to reduce interference, then repeat in a different order if a close result needs confirmation. Each aligns its CPU request with worker threads. All three use one trial and one training run, the same PPO settings and two environments, 8,192 transitions, evaluation every 1,024 transitions, and two-second system sampling. Theta draws fresh launch, training, and evaluation seeds and assigns a fresh Optuna study name. The existing ARC profile supplies the 15-minute time limit and scheduler memory defaults.

Record the Slurm job and Theta execution ID for each run, then sync using the Results tree or this CLI command from the local checkout.

```bash
venv/bin/python run_pipeline.py site sync arc/batch --mode results --execution EXECUTION_ID
```

Use the following command on ARC to save job and step accounting for the pilot job IDs. Bring the resulting `arc-accounting.psv` file to the local checkout. The job row supplies CPU allocation and CPU time. The batch step can supply peak RSS where ARC's accounting supports it. [Slurm accounting field reference](https://slurm.schedmd.com/sacct.html#SECTION_Job-Accounting-Fields)

```bash
sacct --jobs=JOB1,JOB2,JOB4 --parsable2 \
  --format=JobIDRaw,State,ElapsedRaw,AllocCPUS,TotalCPU,MaxRSS,NodeList,AllocTRES \
  > arc-accounting.psv
```

```bash
venv/bin/python scripts/analyze_arc_scaling.py EXECUTION_1 EXECUTION_2 EXECUTION_4 \
  --sacct arc-accounting.psv > arc-scaling.csv
```

The script also runs with the synced files alone. In that case, core-seconds use requested CPUs and Slurm CPU efficiency is blank. When available, efficiency is `TotalCPU / (AllocCPUS × ElapsedRaw)`. Compare wall time for the fixed workload first, then transitions per allocated core-second to judge the resource tradeoff.

## Single GPU pilot

Select `BlendRL/scaling/ARC Scaling 1 GPU` and run it with `arc4060/default`. The site reserves all 16 schedulable CPUs on one node in `rtx4060ti16g` and sets four worker threads for comparison with the 4-CPU recipe. ARC reports no GPU GRES for this partition. The partition selects the physical GPU node, and the runner requires CUDA and uses one device. The site reuses the ARC batch Python environment. [ARC cluster hardware and partition guide](https://moss.csc.ncsu.edu/~mueller/cluster/arc/)

The GPU pilot targets 100,000 training transitions with a one-hour Slurm limit. It keeps two environments, evaluation every 1,024 transitions, and two-second system sampling. The objective budget follows the training target. PPO finishes the last 256-transition rollout, so the completed transition count can exceed the target. New launches through the editable SB3 runner evaluate sampled actions only, and sampled return selects the best checkpoint. For a direct CPU/GPU comparison, use the same training budget and the updated runner on both devices.

Sync the GPU run from the Results tree or with `site sync arc4060/default --mode results --execution EXECUTION_ID`. Compare both execution IDs with `scripts/analyze_arc_scaling.py`. New runs record separate worker setup, training, evaluation, and finalization durations in `runtime.json`. The analysis reports these alongside Slurm wall time, time outside the worker, and throughput both for training and the complete allocation. Episode lengths distinguish longer evaluation trajectories from slower evaluation steps. System samples include GPU engine utilization when the driver supplies it and PyTorch reserved memory. GPU utilization samples reflect activity across the device over short sampling windows. [PyTorch CUDA utilization](https://docs.pytorch.org/docs/stable/generated/torch.cuda.utilization.html)

Add `Submit,Start` to the accounting export above to include Slurm queue wait and submit-to-completion time. Local upload and download and the separate interactive submission shell fall outside these durations. Close the shell after submission. [Slurm accounting field reference](https://slurm.schedmd.com/sacct.html#SECTION_Job-Accounting-Fields)

## Diagnose one GPU worker

- `ARC Scaling 1 GPU` is the two-environment reference. `ARC Scaling 1 GPU Lean` repeats that configuration with the optional BlendRL observation summaries disabled. Sampled evaluation, throughput, and CPU and GPU sampling remain enabled. Compare both to measure the overhead of collection separately from training and evaluation.
- `ARC Scaling 1 GPU 8 Envs` increases the policy input batch from two to eight observations and reduces rollout steps from 128 to 32. Each PPO rollout still contains 256 transitions. Minibatches, worker threads, and evaluation cadence stay fixed. The monitoring interval is set in vector steps and was adjusted to preserve the original transition cadence. Simulator steps still run serially in `DummyVecEnv`. Shorter per-environment rollouts change the advantage-estimation horizon, so check the return curves before promoting the configuration.
- The comparison script reads the PPO rollout, update, monitor, and evaluation-only wall times from new runs. The rollout time includes its simulator time, which the script also reports separately. The original evaluation duration still includes evaluation diagnostics. These fields measure elapsed time at Python boundaries without forcing synchronization to attribute GPU kernel time.

New GPU pilot launches enable **Parallel evaluation**. The runner batches the two sampled episodes across two evaluation environments without changing the episode count. Historical pilot results used one evaluation environment. Compare runs with the same evaluation setting when measuring rollout or update improvements.

## Test two seeds on one GPU node

Run `BlendRL/scaling/GPU Sweep Rehearsal`, then `BlendRL/scaling/GPU Sweep Rehearsal 2 Seeds` from the Experiment tree. Both select `arc4060/parallel-seeds`, use one node with 16 allocated CPUs and one RTX 4060 Ti, and allow four compute threads per worker. Each Optuna trial uses 150,000 training transitions per seed, eight training environments, and 20 sampled evaluation episodes in parallel every 10,000 transitions. The first recipe runs one seed and the second runs two fresh seeds in the same trial. Optuna concurrency remains one.

The rehearsal uses the workspace Slurm pilot provider. Each launch stages its own upload. The copied command, `bash .thetaide/site-launch/<digest>.sh`, activates that upload and submits it under a lock, so several experiments can be launched at once. Queued jobs run from their pinned bundle archive. The allocation's pipeline log reports the worker count and thread budget as soon as it starts. Look for `seed_workers=2, worker_threads=4` in the two-seed job, then sync both completed executions.

```bash
venv/bin/python scripts/analyze_arc_scaling.py --seed-workers BASELINE_EXECUTION TWO_SEED_EXECUTION \
  --sacct arc-accounting.psv
```

Omit `--sacct` if you have only the synced results. Positive `worker_overlap_seconds` verifies that the two workers ran concurrently. Compare combined transitions per Slurm allocation second when available, with combined transitions per Theta second as a separate measurement. For a fixed volume of training, the throughput ratio between the two-seed and one-seed jobs estimates how much node time the added worker saves.

## Two-seed rehearsal results

Slurm job 344972 (execution `d23cb43386db4896a012e23f78e9e9ac`) ran the two-seed rehearsal. The two workers overlapped for 1,003 s, and the combined throughput was 288 transitions per Theta second. Theta's run lasted 1,041 s, of which the workers took 1,021 s.

| Per worker | Seed 1519614466 | Seed 1754206080 |
| --- | ---: | ---: |
| PPO update | 803 s | 809 s |
| Rollout (simulator) | 101 s (6 s) | 101 s (6 s) |
| Evaluation | 116 s | 91 s |
| Worker CPU / GPU utilization | 1.0 core / 96% | 1.0 core / 97% |

- The workers slowed each other down. `1 GPU 8 Envs` (execution `d9a3610a`) has the same PPO shape and ran one worker. It took 929 ms per update and 3.4 ms per vector rollout step, with 30% GPU utilization. With two workers, these became about 1,375 ms (+48%) and 5.4 ms (+59%). GPU utilization rose to 96%, more than twice 30%. The GPU appears to have spent the extra time switching between the two processes. Each worker reserved only 24 MB of GPU memory.
- An estimated 680 s for one 150,000-transition seed implies the second worker raised node throughput by about 1.3×. The estimate scales the 100,000-transition single-worker run. Run the one-seed rehearsal for a direct ratio.
- Each worker used one core, despite having four threads. The node averaged 13% CPU, or about 2 of its 16 cores.
- Every rollout of 256 transitions received 40 epochs × 4 minibatches, or 160 optimizer steps. `target_kl: 0.05` never stopped an epoch early, since the mean approx_kl was about 0.011.
- Evaluation episodes that hover until the 1,000-step limit set the length of evaluation. Evaluations used to run 20 episodes in three waves across eight environments.

## Changes after the rehearsal

- **Evaluation:** Parallel evaluation uses one environment per episode, so 20 episodes take one wave. Evaluation seeds advance by the environment count, so seeds differ from earlier runs.
- **Host syncs:** The `sb3_dev` PPO update keeps its minibatch statistics on the device and reads them back once per update. Only the `target_kl` check reads once per minibatch. BlendRL Bets applies the route mask without first testing it on the host, and its two `Categorical` distributions skip argument validation. Training results are unchanged. A check that compared the previous and current update loops, with and without KL early stopping, produced identical parameters and logged values.
- **Update profiler:** PPO's `profile_updates: N` records operator, kernel-launch, and host-sync counts per update. A local CPU profile of the rehearsal model counted about 1,100 operator calls per 64-sample minibatch in the model's forward and backward passes, before the optimizer. The LunarLander rule valuation (`corrections`) and NSFR's `softor`/`logsumexp` produced most of them. On the GPU, each operator launches its own small kernel, which explains why the device stays mostly idle.
- **CUDA MPS:** `site.cuda_mps: true` on the `slurm-seed-pilot` scheduler starts a job-private MPS daemon before two seed workers. The daemon stops before results are sealed, and its logs are published under `sites/<execution>/cuda-mps`. The job fails if the node lacks `nvidia-cuda-mps-control`. [NVIDIA MPS documentation](https://docs.nvidia.com/deploy/mps/index.html)

## NSFR and NEUMANN cost per minibatch

Both reasoners were measured on the `lunarlander/full_controller` rules with the rehearsal configuration. Each measurement is one forward and backward pass on a local CPU with one thread. Both reasoners use NSFR's `FactsConverter` and `ValuationModule`, so the cost difference comes from inference.

| Batch | NSFR ops / ms | NEUMANN ops / ms | Whole BlendRL Bets model ops / ms |
| ---: | ---: | ---: | ---: |
| 8 | 652 / 1.2 | 857 / 1.7 | 1,076 / 1.9 |
| 64 | 652 / 1.3 | 2,593 / 4.1 | 1,076 / 2.1 |
| 256 | 652 / 1.9 | 8,545 / 13.9 | 1,076 / 3.1 |
| 1,024 | 652 / 4.8 | 32,353 / 71.3 | 1,076 / 7.7 |

- NSFR's operation count does not depend on the batch size, and the whole model's count does not either. A 16-times-larger minibatch on the CPU costs about 3.7 times as long, so larger minibatches amortize the per-operation overhead. On a GPU this amortization should be at least as strong.
- NEUMANN builds a torch_geometric graph for every sample in each forward pass, so its operation count grows linearly with the batch size. NEUMANN represents programs as sparse reasoning graphs, which pays off for programs with many ground atoms. With four clauses, it is slower than NSFR at every batch size measured.
- BlendRL Bets accepts `symbolic.type: neumann`, but its hybrid actor calls `get_action_probs`, which NEUMANN does not implement. That configuration fails on its first forward pass.

## 32-environment results

`GPU 2 Seeds 32 Envs` (execution `a132d060`, job 345069) ran two seeds on one RTX 4060 Ti with the post-rehearsal runner. Each seed collected 1,024-transition rollouts (32 environments × 32 steps) and trained on 256-sample minibatches for 40 epochs. The table compares it with the earlier eight-environment, two-seed rehearsal (`d23cb433`) and the single-seed `GPU Sweep Rehearsal` (`41bda1ed`, still running at sync, first 22,500 transitions).

| Measure | 8 envs, 2 seeds | 32 envs, 2 seeds | 8 envs, 1 seed (partial) |
| --- | --- | --- | --- |
| Transitions per second, per seed (wall) | 150 | 140 | 220–250 |
| Transitions per second, node total | 300 | 280 | 220–250 |
| Update time per minibatch step | 8.6 ms (batch 64) | 32.7 ms (batch 256) | — |
| Update time per sample-epoch | 0.134 ms | 0.128 ms | — |
| Rollout time per vector step | 5.4 ms | 20.9 ms | — |
| Evaluation time per seed | 91–116 s | 209–230 s | — |
| GPU utilization | 96% | 80% | 30% |
| Objective (`return_curve`) | 0.705 | 0.753 | — |
| Second-half mean evaluation return | 176, 188 | 233, 232 | — |

- **Larger batches did not make updates cheaper per sample.** Update time grew in proportion to minibatch size, and rollout time in proportion to the number of environments. Locally, the same model's forward and backward pass is nearly flat from 64 to 256 samples (CPU 3.9 → 4.9 ms per minibatch step, Apple GPU 14.5 → 13.8 ms), with an unchanged 1,076 operators. The ARC per-sample cost is therefore not the per-operator launch overhead measured locally. `GPU Update Profile` and `GPU Update Profile 32 Envs` record device-busy time and kernel counts per update to locate it.
- **Learning improved.** Both 32-environment seeds reached higher and steadier returns than the 8-environment seeds, on the same 150,000-transition budget. A quarter as many gradient steps per transition did not cost sample efficiency here.
- **A second seed adds about 20–30% node throughput.** Two seeds together process about 300 transitions per second, compared with 220–250 for one seed alone.
- **Evaluation now takes about a fifth of each worker's time.** Twenty parallel evaluation environments wait for the slowest episode, which can hover to the 1,000-step limit, while sharing the GPU with the other worker.

## Single-seed baselines and the CUDA update profile

Three runs used the current runner on `arc4060/parallel-seeds`: `GPU Sweep Rehearsal` (8 environments, execution `41bda1ed`, job 345072), `GPU Sweep Rehearsal 32 Envs` (`2de80f12`, job 345081), and `GPU Update Profile 32 Envs` (`4f3669df`, job 345082). The 8-environment `GPU Update Profile` (`1f606514`, job 345079) reached its 20-minute limit. Each profiled update took about 46 s because `torch.profiler` post-processing dominated, so that run reported no profile. Use the 32-environment profile.

| Per seed, 150k transitions | 8 envs, 1 seed | 32 envs, 1 seed | 32 envs, 2 seeds (each) |
| --- | ---: | ---: | ---: |
| Worker time | 659 s | 355 s | ~1,075 s |
| PPO update total | 552 s | 256 s | — |
| Update time per minibatch step | 5.9 ms (batch 64) | 10.9 ms (batch 256) | 32.7 ms |
| Rollout total | 63 s | 34 s | — |
| Evaluation (320 episodes) | 43 s | 64 s | 209–230 s |
| Training SPS (excluding evaluation) | 244 | 519 | — |
| Node SPS over the Slurm allocation | 219 | 392 | ~280 |
| Worker busy cores / GPU utilization | 1.0 / 30% | 1.0 / 16% | 1.0 / 80% |
| Second-half mean evaluation return | 170 | 214 | 233, 232 |

- **One 32-environment seed is 1.9× faster than one 8-environment seed.** A fourfold minibatch costs 1.85× the time per step, so the earlier conclusion that per-sample cost was linear came from two-worker contention, not from batch size.
- **Two GPU workers lower node throughput at 32 environments.** The single seed delivers 392 SPS per allocation second. Two seeds deliver about 280 combined. Each minibatch step slows threefold (10.9 → 32.7 ms) under time-slicing.
- **The GPU worker is bound by one CPU core.** It keeps one core at 100% while the GPU is busy 16% of the time. The profile counts per update (160 minibatch steps at batch 256): 373k operator calls (2,330 per step), 126k kernel launches (786 per step), 4,168 host syncs (26 per step, from 57 `.item()`-style scalar reads per step), and 525 ms of device-busy time. Unprofiled updates take about 1.74 s. The device therefore idles about 70% of each update while Python dispatches small operators and waits on syncs.
- **Larger rollouts did not hurt learning.** Both 32-environment runs have equal or better return curves than the 8-environment runs.
- **Fifteen of 16 cores sit idle on the GPU node.**

## One CPU core beats the GPU worker

`CPU 32 Envs 1 Thread` (execution `3630e746`, job 345101) ran one CPU-only seed with one compute thread on a GPU node at the 32-environment shape for 30,720 transitions.

| 32-environment worker | CPU, 1 thread (`3630e746`) | CUDA (`2de80f12`) |
| --- | ---: | ---: |
| Training SPS, excluding evaluation | 782 | 519 |
| PPO update per 1,024-transition rollout | 1.18 s | 1.74 s |
| Rollout per 1,024 transitions | 0.13 s | 0.23 s |
| Evaluation throughput | 3,800 transitions/s | 1,750 transitions/s |
| Busy cores | 1.0 | 1.0 (plus the GPU) |
| Peak RSS | 1.0 GiB | 1.9 GiB |

The model's small operators run faster on one CPU core than through CUDA launches and host syncs. Each CUDA worker still occupies a full core. CPU workers therefore scale with the node's 16 cores, and the GPU adds nothing for this model. The MPS run was dropped. GPU work (CUDA graphs, removing host syncs) matters only if the model's operators grow.

The `slurm-seed-pilot` scheduler now admits any number of concurrent CPU seed workers when `threads_per_worker × parallel_runs` fits the allocation. CUDA stays limited to two workers on the 4060 Ti partition. `site launch` also runs without a local terminal (see [Cluster jobs](../guides/CLUSTER_JOBS.md)).

`CPU 32 Envs 4 Threads` (`d2a60743`, job 345103) trained at 678 SPS while keeping four cores busy, slower than one thread (782). Intra-op threads do not help at these tensor sizes. Use one thread per worker.

## Filling a node with CPU workers

`CPU 8 Seeds` (`c04684cd`, job 345112) and `CPU 16 Seeds` (`14c2ecb3`, job 345111) ran one trial with 8 or 16 concurrent one-thread CPU seeds on a 16-core GPU node. Each seed trained for 150,000 transitions at the 32-environment shape.

| | 1 CUDA seed (`2de80f12`) | 1 CPU seed | 8 CPU seeds | 16 CPU seeds |
| --- | ---: | ---: | ---: | ---: |
| Training SPS per worker (median) | 519 | 782 | 614 | 568 |
| Per-worker efficiency vs. alone | — | 100% | 79% | 73% |
| Node SPS over the Slurm allocation | 392 | — | 3,336 | 6,176 |
| Slurm allocation | 384 s | — | 361 s | 390 s |
| 150k-transition seeds finished | 1 | — | 8 | 16 |
| Evaluation per worker | 64 s | — | 51 s | 49 s |
| Second-half eval return, median (range) | 214 | — | 237 (196–243) | 237 (181–256) |

- **One node now finishes 16 full seeds in the time one GPU seed took.** Node throughput rises 15.8× over the single CUDA worker. Doubling from 8 to 16 workers adds 1.85× throughput, so the whole node is worth filling.
- **Contention costs about a quarter of per-worker speed at 16 workers**, likely from shared memory bandwidth and lower all-core clocks. The lost speed is far smaller than the added workers.
- **Overhead outside the workers is about 60 s per allocation:** roughly 22 s of setup before learning and the rest in finalization and publication. It amortizes over a longer study.
- **Evaluation takes about 16% of each worker** (20 episodes every 10,000 transitions, 320 episodes per seed). Fewer evaluation episodes or a longer interval would recover most of it. This trades objective noise for time and is a study-design choice.

## Parallel trials on one node

The `slurm-seed-pilot` scheduler now runs concurrent Optuna trials in a CPU allocation (see [Cluster jobs](../guides/CLUSTER_JOBS.md#submission-and-concurrency)). `CPU 4 Trials x 4 Seeds` (`a21fe2ae`, job 345114) ran eight trials of four 150k-transition seeds. All eight completed in a 20 min 44 s allocation, with objectives from 0.716 to 0.754. Workers trained at 500–545 fps each.

Only 8–9 workers ran at a time, though, rather than 16, so the trials ran in four waves instead of two. Trials that started late show 604 s from start to finish, versus about 315 s for those admitted at once. The allocation's admission pool learned about 1.7 cores per seed from process-tree CPU samples. Host CPU shows each seed actually used about one core (29.5% of 32 logical CPUs with 8–9 seeds running, 50% with 16). The pool therefore filled its 16-core CPU budget at 8–9 workers. The allocation pool now sets `fixed_worker_cpu`, which reserves exactly `threads_per_job` per worker. `tests/test_resource_budget.py` reproduces the 8-worker ceiling and the fix. Two waves of four trials should take about 11–12 minutes for the same eight trials.

The ruleset runs of 2026-11-22 confirmed the fix on ARC: every 16-core allocation ran 16 concurrent seeds.

## CPU generation matters more than the partition

ARC's `normal` partition mixes CPU generations. The ruleset experiments (one method per node, 16 one-thread seed workers, 150k transitions each) landed on five CPU types. Approximate per-seed training speed after ten minutes:

| ARC queue | CPU | Transitions per minute per seed |
| --- | --- | --- |
| `turin` | AMD EPYC 9115 | ~14k |
| `milan` | AMD EPYC 7313P | ~11k |
| `siena` (the 4060 GPU nodes) | AMD EPYC (Siena) | ~7k |
| `rome` | AMD EPYC 7302P | 5–7k |
| `skylake` | Intel Xeon Silver 4110 | ~5k |

Methods differ in cost, so these rows mix BlendRL, GPI, RouteEpisode and ValueBetsRouted; the spread between CPU types is larger than the spread between methods. On Turin a method's 40 seeds take about 30 minutes, against 80–90 on Skylake. The CPU-only site `arc/turin` therefore requests `-p turin`, and CPU-only runs stay off the GPU nodes.

## Earlier run list

Run each experiment from the Experiment tree. It is listed under `BlendRL/scaling`, and its site profile is selected in the file. Sync each run, then compare the results with `scripts/analyze_arc_scaling.py`.

| Experiment | Site | Question |
| --- | --- | --- |
| `GPU Sweep Rehearsal` | `arc4060/parallel-seeds` | Single-seed baseline with the current runner. This is the reference for every ratio below. |
| `GPU Update Profile` | `arc4060/parallel-seeds` | Operators, kernel launches, and host syncs per update on CUDA, using 20 profiled updates over 20,000 transitions. |
| `GPU Update Profile 32 Envs` | `arc4060/parallel-seeds` | The same profile at 32 environments and 256-sample minibatches. Device-busy time that grows fourfold from the 8-environment profile is per-sample cost; kernel counts that grow are per-sample launches. |
| `GPU Sweep Rehearsal 32 Envs` | `arc4060/parallel-seeds` | One 32-environment seed alone on the GPU, to separate batch-size cost from two-worker contention. |
| `GPU Sweep Rehearsal 2 Seeds` | `arc4060/parallel-seeds` | Rerun after the sync and evaluation changes. |
| `GPU Sweep Rehearsal 2 Seeds MPS` | `arc4060/parallel-seeds` | Whether MPS removes the two-worker slowdown. Look for the MPS line in `pipeline.log`. |
| `GPU 2 Seeds 16 Envs`, `GPU 2 Seeds 32 Envs` | `arc4060/parallel-seeds` | 2× and 4× larger rollouts and minibatches, with the same 32-step horizon and 40 epochs. These runs measure wall time and sample efficiency together. |
| `CPU Seed 1 Thread`, `CPU Seed 2 Threads`, `CPU Seed 4 Threads` | `arc/batch` | ARC CPU throughput per worker and per core on the rehearsal workload (20,000 transitions, CPU only). |

Larger rollouts gather more environments in each batched policy step. A 1,024-transition rollout requires a quarter as many policy updates per transition and a quarter as many vector steps. Each policy update still takes 160 minibatch steps. Compare return curves by transition to measure the cost in sample efficiency.

CPU-only workers never open a CUDA context, so they cannot cause GPU switching. Whether spare cores on the GPU node are worth filling with CPU seeds depends on the transitions per second per core measured by the `CPU Seed` runs.

