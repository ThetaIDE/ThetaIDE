# NeSy offline RL: model-free and model-based learning with rules, and a regulator between them

Status: in progress (started 2026-12-08). M1 (world-model feasibility) is done; M2 was withdrawn; M3 (MiniGrid DoorKey) is
built; M4 (incomplete guidelines with d3rlpy) ran on 2026-12-08. See [Progress](#progress).

## Direction

Neuro-symbolic offline RL that learns model-free (MF) and model-based (MB) from a fixed dataset, uses rules as prior
knowledge, and regulates between the three per state. The claims to demonstrate are gains in data efficiency (small
datasets), transfer (dynamics shift), robustness to coverage holes, and interpretability (which controller acted
where, and why). The online rule-trust work ([Rule trust plan](RULE_TRUST_PLAN.md), P–E2) supplied the pieces: rule
checks against a world model, the effect predicates, the world-model ensemble and the LunarLander rulesets.

Decided 2026-12-08: E3 as written (learned world models online) is not run; LunarLander moves offline; plain MiniGrid
(no language) is the second environment. BabyAI was ruled out: its language instructions and sample hunger work
against a small-data testbed.

## Milestones

1. **M1. World-model feasibility (LunarLander).** Can a world model fitted offline carry rule checks and model-based
   learning, by dataset size and with coverage holes and dynamics shift? No RL; local.
2. **M2. E4 offline (LunarLander).** CQL, MOPO-style MB, Rules, SPIBB with a rule baseline, and a regulator, across
   dataset size, a coverage hole and dynamics shift, with correct and incorrect rules. Turin.
3. **M3. MiniGrid.** Object-level, fully observed MiniGrid (DoorKey, KeyCorridor, MultiRoom; Dynamic-Obstacles) as the
   second environment, with rulesets and effect intents, and datasets.
4. **M4. Incomplete guidelines (LunarLander).** DNN and BlendRL actors trained offline against a CQL critic, with
   rulesets made incomplete by deleting clauses, across dataset size. Turin.

## M1. World-model feasibility (done 2026-12-08)

- **Tool:** `blendrl_bets/world_model_feasibility.py` (blendrl_bets 0.9.0). The pool is the four PPO runs of
  `Rule Trust/E2 World Model Data` (606k transitions). Whole episodes are drawn to 1k, 5k, 10k, 25k, 50k, 100k, 200k
  and 400k transitions, under three conditions: full coverage, a lateral hole (|x| > 0.3 removed) and a tilt hole
  (|angle| > 0.3 removed). Each condition has two fit seeds, and every fit takes 12k steps (the E2 model took 20k).
  Ground truth: about 12.7k test states (half from the heuristic with 30% random actions, half from a random policy),
  each with all four actions stepped in a shadow simulator. There are also shifted test sets with gravity −6 and with
  wind (power 15, turbulence 1.5). The run took 16 minutes locally on 6 workers.
- **Result:** `results/logs/BlendRL/LunarLander/Offline/M1 World Model Feasibility/1755-1208`.
- **Figures:** Discussion `BlendRL/LunarLander/Offline/M1 World Model Feasibility`, 19 figures, each one score
  against dataset size (log x) for the three conditions.
- **Readings:**
  - **In-distribution dynamics saturate early.** One-step error (relative to predicting no change) is 0.69 at 1k
    transitions, 0.29 at 5k and 0.20 at 400k. Five-step rollouts are usable from 5k (0.47) but diverge at 1k, so
    model-based learning below about 5k transitions needs halting on disagreement.
  - **Effect checks survive small data.** In distribution, the model's check verdicts agree with the simulator's
    97% of the time at 5k. The model catches 96% of the simulator's failures and wrongly fails 2–3% of its passes.
    The intents are coarse (a direction of change), so moderate model error rarely flips a verdict. In the lateral
    region, agreement is 78–88% below 10k and 93–97% above 25k.
  - **Hole regions are hard even when covered.** With full coverage, error in the lateral and tilt regions is 4–5×
    the in-distribution error, because they are rare and fast-moving. Removing the region raises it a further
    10–45% at large sizes. The model extrapolates into the hole better than expected.
  - **Disagreement detects holes, not gravity.** The AUROC of hole-region states against in-distribution states is
    0.85 with full coverage and 0.90 (lateral) to 0.95 (tilt) when the region was removed. Wind gives 0.70. Gravity
    −6 gives about 0.53: the error rises only from 0.20 to 0.25, and check agreement stays at 0.98, so this shift
    is mild and invisible to the model. Wind raises error 2.8×.
  - **Reward is the weak part.** Mean absolute reward error is about 1.3 reward units at 400k and 2.2 at 5k
    (shaping and contact terms). Model-based values inherit it.
- **Consequences for M2:**
  - MB and model-based support signals are viable from about 5k transitions.
  - Disagreement is a sound OOD signal for coverage holes (SPIBB support, regulator).
  - Gravity −6 tests robustness, not detection. Wind is the shift that is partly detectable.

## M2. E4 offline (withdrawn 2026-12-08)

M2 ran on `nesy_offline`, a standalone package with its own CQL, MOPO, rule executor, SPIBB and a confidence
regulator. It bypassed Theta's model/algorithm split: BlendRL never entered it, and its CQL was not a standard one.
The component, its experiments, results and figures were deleted on 2026-12-08. Offline work now trains Theta models
(DNN, BlendRL) with d3rlpy's learners through `d3rlpy_dev` (see M4).

## M3. MiniGrid DoorKey (built 2026-12-08)

- **Component:** `minigrid_env` 0.1.0 (`src/usr/environments/minigrid_env`, `minigrid==3.3.0` installed without
  its `pygame-ce` dependency, which would overwrite pygame). It covers DoorKey 5×5, 6×6, 8×8 and 16×16, fully
  observed as 19 object-level features in grid units, with no image and no mission string:
  - the agent's cell and facing;
  - the key, door and goal cells, the door's open and locked state, and whether the agent carries the key;
  - what is in front of the agent;
  - the grid size.

  The same features describe every size, which makes size transfer a plain evaluation shift (`{size: 8}`).
  Environment profiles name the wrapper as `observation_wrapper: export://minigrid_env/object_state`. sb3_dev
  0.4.0 applies it.
- **Rulesets** (`rules` resource `doorkey/*`, raw execution over 40 episodes):
  - `correct`, a key → door → goal navigator routed through the doorway: success 1.00 at every size (return 0.96
    at 5×5, 0.99 at 16×16).
  - `swapped_turns`, the turn clauses swapped (incorrect): success 0.
  - `key_only`, silent once the key is held (incomplete coverage): success 0.
- **Effect intents** (`export://minigrid_env/doorkey_effects`): turns face the waypoint, forward approaches it,
  pickup takes the key, toggle opens the door.
- **Data:** `BlendRL/MiniGrid/DoorKey/Data`, PPO with `save_dataset`, 4 seeds × 150k transitions, untuned defaults,
  run locally. PPO solves 5×5 from the object state in 30–90k transitions and settles at 0.96. The pool
  `src/usr/datasets/doorkey/ppo_replay_4x150k_5x5` holds 606k transitions in 37,892 episodes; 33% of its states
  come after the door opens. Figure: Discussion `BlendRL/MiniGrid/DoorKey/Data/PPO Data Curves`.
- **Not yet:** KeyCorridor, MultiRoom and Dynamic-Obstacles need a slot-based encoding for several doors, rooms
  or moving obstacles.

## Progress

- 2026-12-08: plan started. M1 run and figures done. The learning-curve figure gained a log x axis
  (`x_scale`, standard_figures). `gym_box2d` 0.5.0 allows `offline_rl`. The offline pool is
  `src/usr/datasets/lunarlander/ppo_replay_4x150k`, and the ARC profile `arc/turin-offline` stages it.
- 2026-12-08: M2 and M3 built and smoke-tested (all eight methods on LunarLander and on DoorKey).
  - DoorKey pool `src/usr/datasets/doorkey/ppo_replay_4x150k_5x5`; `arc/turin-offline` stages it too.
  - Site launches of offline experiments needed two application fixes (tests in `test_bundles`,
    `test_site_incremental_push`; `docs/guides/CLUSTER_JOBS.md`):
    - The bundle check accepts a dataset the site declares in `execution.inputs`.
    - Push uploads those declared sources. `--include-datasets` would upload every dataset, and refuses because
      of the `mimic` symlink.
  - LunarLander E4 Offline Full Coverage and Lateral Hole launched on ARC Turin (submit jobs 361323 and
    361339; 16 single-method jobs under the 10-job cap).
  - DoorKey waits for `minigrid` in ARC's batch environment, installed without its `pygame-ce` dependency.
- 2026-12-08: all 16 E4 Offline LunarLander jobs completed (1–31 minutes each); results synced, 10 figures built and
  M2 results written up.
- 2026-12-08: M2 withdrawn and `nesy_offline` deleted with its experiments, results and figures (see M2).
  `d3rlpy_dev` 0.1.0 (local copy of d3rlpy-suite 2.2.0) trains any Theta model with `get_q_values` as the CQL
  critic and reads datasets with `TransitionReader` (2.2.0's `DatasetReader` finds no `theta.transitions/v1`
  chunks). BlendRL as a CQL critic routes the gate off the rules: its Q-values add the rules' truth scores, which
  lie in [0, 1] and cannot fit returns. After 20k updates with correct rules (one seed) the gate's weight on the
  rules was 3e-6 and the rules changed no action. M4 therefore trains BlendRL as the actor.
- 2026-12-08: M4 `BlendRL/LunarLander/Offline/M4 Guidelines` ran on ARC Turin (11 single-method jobs, 16 seeds, about
  20 minutes each; d3rlpy 2.8.1 installed in ARC's batch environment). `d3rlpy_dev/cql_awr` trains a d3rlpy CQL critic,
  then a Theta actor by advantage-weighted likelihood of the dataset's actions. Data: nested random-episode subsets
  (5k, 25k, 100k) of the LunarLander PPO pool. Rulesets `lunarlander/without_main`, `without_rotation`, `main_only`
  (gym_box2d 0.6.0) delete clauses from `full_controller`; blendrl_bets 0.10.0 reports the gate's weight where the
  rules fire and where they are silent. Result: the gate's weight on the rules ends at most 0.01 for every ruleset,
  size and abstention mode, so every BlendRL actor is its neural expert and returns match DNN-CQLAWR within the
  confidence intervals. The dataset's actions come from PPO, not from the rules, and the actor's likelihood objective
  routes away from rules that disagree with them. Mean return falls with size for every method, BC included; the draws
  have the same make-up at every size, and greedy policies' rare fly-away episodes (return about −600) dominate the
  mean. Figures: Discussion `BlendRL/LunarLander/Offline/M4 Guidelines`.
