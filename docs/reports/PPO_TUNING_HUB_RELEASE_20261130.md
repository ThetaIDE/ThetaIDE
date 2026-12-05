# PPO tuning Hub release

On 2026-11-30, Theta Hub published five packages built from theta-plugins `45c6a60`. Validation used ThetaIDE `c3da49b` (SDK 3.5), the public IDE revision at release time. Existing SB3 and Optuna releases remain available. [Hub release commit](https://github.com/ThetaIDE/ThetaHub/commit/3185914a330ebb0a3662ab23f208683ad3e184b4) · [Package source](https://github.com/ThetaIDE/theta-plugins/commit/45c6a60b0be9a42823545f990d43b2604a8e3828) · [IDE revision](https://github.com/ThetaIDE/ThetaIDE/commit/c3da49b6788f53a97633b6d1595e15c5177d96ba)

| Package | Version | Change |
| --- | --- | --- |
| `sb3-suite` | 2.3.0 | PPO transition budgets, scheduled parameter changes, and peer transfer |
| `optuna` | 1.3.1 | Pruning for objective and repeated-seed trials, plus sampler fixes on resume |
| `dehb` | 0.1.0 | Local differential evolution Hyperband tuner |
| `pbt` | 0.1.0 | Local population-based tuner |
| `hpo` | 0.1.0 | Three Pendulum recipes for DEHB, PPO replay, and PBT |

Install **HPO Pendulum examples** from a refreshed Components → Hub. See the [local PPO tuning guide](../guides/LOCAL_RL_TUNING.md) for prerequisites and commands.

## Verification

- The default client feed and Pages feed match the release's 37 listings. Each new public archive matched its listed size, SHA-256, ID, and version. [Default client feed](https://raw.githubusercontent.com/ThetaIDE/ThetaHub/main/dist/index.json) · [Pages feed](https://thetaide.github.io/ThetaHub/index.json) · [Pages deployment](https://github.com/ThetaIDE/ThetaHub/actions/runs/46451981711)
- A fresh client installed all five from production in a disposable workspace. SB3 and Optuna were installed at their previous published versions first, then updated. Tests used the existing Python environment.
- All three published Pendulum recipes validated and trained from the staged archives, and the CartPole first-run recipe in the README trained successfully. The focused Optuna and SB3 suite passed 21 tests. The IDE dynamic PPO suite passed 3 tests.
- Five selected native integration cases passed. The Optuna promotion case expected an unstamped checkpoint directory and failed that assertion. The actual stamped directory held the promoted checkpoint, best parameters, and a tuning summary with one finite trial objective.

## Remaining release work

- The Hub already has BlendRL 1.4.1 and Slurm 3.0.1. Public IDE `c3da49b` uses scheduler API 2. Slurm 3.0.1 requires API 3. For the API 2 host, the [scheduler instructions](../reference/SCHEDULER_CONTRACT.md#installing-a-scheduler) cover building Slurm 3.0.0 from source. Cluster execution was outside this release verification.
- The working copies contain SB3 2.4.0 and d3rlpy 2.2.0 for the SDK 3.6 transition dataset work. Those releases need a published compatible IDE and committed component sources. MNIST 1.3.0 and the MIMIC updates also remain in the component working copy. The MIMIC family was held back from the [v3 release](V3_HUB_RELEASE_20261116.md).
- Workspace research components such as `blendrl_bets` and `gym_box2d` were outside this batch. The five releases came from maintained sources already on theta-plugins `main`.
