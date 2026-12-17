# Rule trust: effect checks, world models and guideline fallback

Status: P and E1 done on four rulesets (2026-12-04); E1 on the new incomplete-coverage ruleset (`over_pad`) is
configured, not launched. See [Progress](#progress). The rest is proposed.

This plan follows the LunarLander imperfect-rules study
(`src/usr/discussion/BlendRL/LunarLander/Writeup.tex`) and the [BlendRL Bets plan](BLENDRL_BETS_PLAN.md).

## Starting point

- Vanilla BlendRL's MLP gate stays nearly flat. It learns 17–370× slower than the experts, which adapt
  around it. Under a mixture, a confidently wrong rule therefore keeps a fixed share of the policy, and
  flawed rules end at the rule-free DNN level.
- ProductDefer combines a weighted product of the experts with deferral, which scales the logic gate
  weight by the rules' own confidence. On held-out seeds it ends 20–37 above vanilla BlendRL on every
  ruleset. With incorrect rules (228.8) it ends level with vanilla BlendRL with correct rules (229.2).
- Confidence says how sure a rule is, not whether it is right. A confidently wrong rule (the
  `swapped_rotation` set) is only silenced, never corrected.
- LunarLander has no division of labour: both experts converge to the same behaviour. It is a test bed
  for mechanisms, not the final setting.

## Rulesets

LunarLander rulesets, in `gym_box2d` 0.3.0 (`resources/rules/lunarlander/`):

- **Correct** (`full_controller`): Gymnasium's complete heuristic.
- **Incomplete** (`over_pad`): the complete heuristic with incomplete coverage. Every clause also requires
  `over_pad` (|x| ≤ 0.2, the pad's edges), so the rules are correct over the pad and silent off it. About 75%
  of the heuristic's visited states and 60% of a random policy's are over the pad; executed alone, with noop
  off the pad, the rules return 63 (full heuristic 234, 50 matched episodes).
- **Overgeneral** (`attitude_descent`): the heuristic with its horizontal targets dropped. Its rules fire in
  every state, with an action that is wrong away from the centre (raw return 36). It was called incomplete
  until 2026-12-04; incomplete now means incomplete coverage.
- **Incorrect** (`swapped_rotation`): the attitude corrections swapped.
- **Conflicting** (`conflicting_rotation`).

Results before 2026-12-04 outside `Rule Trust/P Rerun and E1` (the Ruleset experiments, the P Tuning Sweep
methods `ProductDeferIncomplete` and `DeferringIncomplete`, and `Writeup.tex`) still call `attitude_descent`
incomplete.

## Decisions

Decided in discussion on 2026-12-03:

- **Value-based routing with imagined returns is shelved** until the related work is read: Q-filter
  (Nair et al. 2018), probabilistic policy reuse (Fernández & Veloso 2006), Jump-Start RL
  (Uchendu et al. 2023), SPIBB (Laroche et al. 2019) and residual policy learning
  (Silver et al. 2018; Johannink et al. 2019).
- **No real clinical data.** Offline work uses simulators, where policies are evaluated by running them,
  so no off-policy evaluation is needed. EHR data comes later.
- **A richer toy environment is needed before EHR.** LunarLander stays the development environment.
- **The knowledge an effect check adds is intent, not action.** Effect predicates say what a rule's
  action should achieve (for example, the lander becomes less tilted). They are written once per
  environment and held fixed across every rule corruption, so the experiment asks whether knowing the
  goal repairs wrong knowledge of the action.
- **Out of scope:** predicate invention from the gap between symbolic and neural predictions.

## Methods

Existing methods, in `blendrl_bets` 0.5.0:

- **BlendRL**: a mixture of the neural and logic experts with a learned MLP gate.
- **ProductDefer**: a weighted geometric product of the experts. The logic gate weight is multiplied by
  the logic confidence and renormalized, with no no-op filler.
- **Deferring BlendRL**: ProductDefer with margin confidence (the best action's lead over the runner-up)
  and deferral phased in over the first third of training.
- **DNN**: PPO without rules.

New methods:

- **Confidence blender**: BlendRL's own logic blender with the rule
  `logic_agent :- rule_fires_clearly`. The predicate's valuation is the logic expert's confidence.
  It expresses deferral in BlendRL's blender language.
- **Value check (VC-k)**: before trusting the logic action `a_L`, look ahead k steps and bootstrap with
  the PPO critic: `Q̂_k(s, a_L) = Σ_{t<k} γ^t r_t + γ^k V(s_k)`, taking `a_L` first and the blended
  policy after it. The check is `t_V = σ((Q̂_k(s, a_L) − V(s)) / τ)`, the advantage of the rule's
  action. The deferred gate weight becomes `c · t_V`. It needs no extra knowledge and no Q-learning.
  The horizon k extends the check past the first next state.
- **Effect check (EC)**: each rule action has an intended-effect predicate on the next state, such as
  `rotate_* → attitude error decreases` or `fire_main → descent speed decreases`. The check
  `t_E` is the effect predicate's valuation on the state reached after `a_L`. It uses the same soft
  predicate machinery as the rules. When `t_E` is low, the run logs which other action satisfies the
  effect: that is a proposed correction of the rule's action.
- **VC+EC**: the gate weight is `c · t_V · t_E`.
- **World model sources** for the checks:
  - **Oracle**: the true simulator, saving and restoring its state. It gives the ceiling.
  - **MLP ensemble**: a dynamics and reward model on the state vector, pretrained from saved datasets.
  - **JEPA-P**: a joint-embedding predictive model. It predicts the next latent from the latent and
    action, trained against a target encoder, and some latent dimensions read out the rule predicates,
    which grounds the latent and resists collapse.
- **Offline methods**:
  - **CQL**: discrete CQL (d3rlpy), with no rules.
  - **Rules**: the logic expert alone, with the guideline policy.
  - **Guideline fallback (GF)**: act with CQL where the state is in distribution and with the rules
    where it is out of distribution. GF-hard switches at a threshold. GF-soft is a ProductDefer-style
    blend whose neural weight is the in-distribution score.
  - **Out-of-distribution scores**: MLP-ensemble disagreement, JEPA-P prediction error, and the
    k-nearest-neighbour distance to the dataset as a simple control.

## Experiments

Every experiment follows the existing protocol, unless it says otherwise:

- 16 training seeds drawn at launch and held out from every tuning seed.
- DNN in the same launch.
- Early return (10k–50k) and late return (last quarter).
- Welch tests with Holm correction within each family.
- One method per ARC Turin node.
- Results go into Discussion figures under the experiment's path.

### P. Baselines refresh

- **What it does:** tune ProductDefer's and Deferring BlendRL's own gate, floor and smoothing settings
  (one drawn seed per trial), then rerun them with vanilla BlendRL and DNN on fresh seeds, on all four
  LunarLander rulesets.
- **Analysis, no new runs:** on the saved ProductDefer models, compare the neural expert's logits
  where the logic expert is active and where it abstains. If they are corrections in the first case
  and a full policy in the second, ProductDefer is behaving as residual policy learning.
- **What we learn:** the margins after tuning, and the baseline every later experiment compares with.

### E1. Deferral as a logic blender

- **Environment:** LunarLander, all five rulesets.
- **Methods:** BlendRL (MLP blender), ProductDefer, and the Confidence blender, under both mixture and
  product.
- **What we learn:** whether BlendRL's own logic blender, given one rule about rule confidence, matches
  ProductDefer. If it does, deferral is a readable blender rule in the paper's language rather than a
  new mechanism. It also reconnects the result to the paper's System 1 / System 2 routing.

#### P and E1 as run (2026-12-04)

- **Tuning.** `BlendRL/LunarLander/Rule Trust/P Tuning Sweep`: eight Optuna studies (ProductDefer and
  Deferring BlendRL × four rulesets), one ARC Turin node each, 48 trials, each scored on the same 4 drawn
  training seeds (seed-mean objective), 4 concurrent trials, TPE with 12 startup trials, multivariate and
  constant liar, the Gate Fixes Sweep objective and median pruning. Both search `blender_lr` (1e-5–1e-2, log),
  `combination.smoothing` (0.01–0.5, log) and `logic_confidence_floor` (0–0.25). Deferring BlendRL also
  searches `defer_ramp_fraction` (0–0.6), its own setting, which had been fixed at 0.33 untuned.
- **Confidence blender (blendrl_bets 0.7.0, `blender: confidence`).** The blender program is
  `logic_agent :- rule_fires_clearly` (weight w_L, body valued by the logic confidence c) and
  `neural_agent :- true` (weight w_N). As in BlendRL's logic blender, the gate is the softmax of the logits of
  the two valuations, so for small values it is w_L·c / (w_L·c + w_N): deferral with no state-dependent gate.
  Both clause weights start at 0.5 and learn at `blender_lr`. It runs with `logic_abstention: evidence`, so
  the confidence acts only through the blender.
- **E1 reading.** "Under both mixture and product" applies to the Confidence blender: BlendRL (mixture),
  ProductDefer (product), Confidence blender with mixture and with product.
- **Held-out runs.** P's rerun and E1 share one launch per ruleset, so their methods share the drawn seeds:
  BlendRL, ProductDefer (tuned), Deferring BlendRL (tuned), Confidence blender (mixture, product) and DNN,
  16 seeds, one Turin node per method. The Confidence blender takes the tuned ProductDefer floor, smoothing
  and gate learning rate of its ruleset and is not tuned itself; a loss to ProductDefer is therefore not
  conclusive, while a match is.
- **Incomplete rules (`over_pad`).** `P Rerun and E1/Incomplete Rules` runs the same six methods. `over_pad` was
  not tuned: every method takes its Correct Rules settings, since where the rules fire they are the full
  controller. The run that was launched as Incomplete Rules used `attitude_descent` and is now
  `P Rerun and E1/Overgeneral Rules` (results, config and figures renamed).

### E1b. Learned global trust (optional, while E2's infrastructure is built)

- **Question:** can a trust level learned from returns keep the early gain of correct rules and drop wrong
  ones fast? Deferring BlendRL's ramp does this on a fixed schedule, which is why it is best early on correct
  and conflicting rules and worst on incorrect ones.
- **Method:** the product Confidence blender with its clause weights actually learning. Under
  `blender: confidence`, `blender_lr` trains only the two clause weights, so no code change is needed: start
  trust high (`confidence_blender.logic_weight` above `neural_weight`) and let `blender_lr` be large enough to
  move them.
- **Tuning:** `blender_lr` (1e-4–1e-1, log) and the initial logic weight (0.5–0.95), P's protocol (48 trials,
  4 shared seeds), on correct and incorrect rules only: one study each, about 2 hours.
- **Held-out run:** all five rulesets beside Deferring BlendRL and DNN.
- **What we learn:** whether the early-learning gap on incorrect rules closes without a world model. A
  state-independent weight cannot fix a rule that is right in some states and wrong in others, so the ceiling
  is a global trust level, not per-state correction.

### E2. Oracle effect checks

- **Environments:**
  - LunarLander with all five rulesets.
  - MountainCar with `monitoring_default`. Its correct actions pay off later (reversing to build
    momentum), so it stresses one-step checks.
- **Methods:** Deferring BlendRL, then Deferring BlendRL with VC-1, VC-5, EC, and VC-5+EC, all using the
  oracle simulator, written as conjunctions in the blender clause
  (`logic_agent :- rule_fires_clearly, effect_holds, value_ok`).
- **Primary measure: early return (10k–50k).** The effect check needs no training (its predicates are fixed),
  so it can separate right rules from wrong ones from the first step. The value check needs a trained critic
  and cannot help early. Targets: keep Deferring BlendRL's early gain on correct rules (181) and do not fall
  below DNN early on incorrect rules (22).
- **Other measures:** late return, the logic weight and its spread across states, and coverage.
  For the incorrect rules, also the share of failed checks whose proposed correction is the true
  action (the swap).
- **What we learn:**
  - The ceiling of checking rules against outcomes.
  - Whether intent knowledge (EC) repairs wrong action knowledge beyond what reward-only knowledge
    (VC) does.
  - How far past the next state a check must look on MountainCar.
  - Whether failed checks point to the right corrections.

  If the oracle does not clearly beat Deferring BlendRL, learned world models are not pursued for this
  purpose.

### E3. Learned world models

- **Depends on:** E2 showing headroom.
- **Environments:**
  - LunarLander.
  - LunarLander with distractors: the observation gets extra noise dimensions that the rules ignore,
    so JEPA-P has irrelevant detail to discard, as EHR data will.
- **Methods:** E2's best check, with the oracle replaced by the MLP ensemble and by JEPA-P.
- **Baselines:** Deferring BlendRL, and PPO with the same world model doing the same lookahead and no rules,
  so that a gain from the model is not credited to the routing.
- **Pretraining data:** datasets recorded by DNN and random-policy runs (`save_dataset`). Their
  transitions are counted in every sample-efficiency comparison.
- **What we learn:**
  - How much of the oracle's gain survives model error.
  - Whether JEPA-P beats a reconstruction-free MLP ensemble once there are distractors.
  - Which pretraining data the checks need.

### E4. Offline guideline fallback on LunarLander

- **Setup:** a workflow trains a producer agent online, records its dataset, cuts a coverage hole into
  it, and trains the offline methods on what remains. The hole drops one region of the state space,
  for example large horizontal drift. Evaluation in the simulator visits the hole.
- **Rulesets:** correct and incorrect.
- **Methods:** CQL, Rules, GF-hard and GF-soft. Each GF method runs with each out-of-distribution
  score.
- **Measures:** return overall, and split by whether the episode entered the hole. Also the agreement
  between each out-of-distribution score and true hole membership.
- **What we learn:**
  - Whether falling back to the rules out of distribution beats CQL there without losing return in
    distribution.
  - Which out-of-distribution signal works.
  - What wrong guidelines cost out of distribution. There the world model and Q-values are as
    unreliable as the policy, so nothing can rescue a wrong rule, and the experiment should measure
    that cost rather than hide it.

### E5. A clinical toy environment

- **Environment:** a reimplementation of the sepsis simulator of Oberst & Sontag (2019).
  - State: heart rate, systolic blood pressure, oxygen saturation, glucose and a diabetes indicator.
  - Actions: eight combinations of antibiotics, vasopressors and ventilation.
  - Reward: a terminal discharge or death.
- **Additions:**
  - Guideline rulesets (correct, incomplete-coverage, overgeneral and incorrect) written as NSFR clauses.
  - A distractor-labs variant.
  - A clinician-like behaviour policy (the guidelines plus noise) whose datasets have coverage gaps.
- **Methods:**
  - E4's offline methods.
  - E3's world-model comparison on the distractor variant.
  - An online run of BlendRL against ProductDefer, to check that the online findings transfer.
- **What we learn:** whether the results hold with delayed outcomes, sparse terminal rewards and
  discrete treatments. The simulator gives ground-truth policy values, so no off-policy evaluation is
  needed. This step bridges to EHR data.

## Progress

- 2026-12-04: blendrl_bets 0.7.0 adds the Confidence blender (tests pass; the component's tests no longer need
  a theta-plugins checkout). P tuning sweep launched on ARC.
- 2026-12-04: the first P sweep (one seed per trial, 16 concurrent trials) finished but is discarded: its
  selection fit one seed, and 16-wide TPE batches left two rounds of guided search. Theta now warns when a
  sweep scores trials on one seed, and Optuna 1.4.0 uses constant liar for concurrent TPE trials. P relaunched
  with 4 concurrent trials × 4 shared seeds (study prefix `rule_trust_p2_20261204`).
- 2026-12-04: P (4-seed) finished, 1 h 35 m–1 h 56 m per study, 23–31 of 48 trials pruned. The best trials put
  `blender_lr` near 1e-5–8e-5 and smoothing near 0.01–0.09, often at the bottom of their ranges, so the optimum
  may lie below them. Their settings fill the four `P Rerun and E1` configs. Incomplete and Correct launched
  (two rulesets at a time, 12 Turin nodes); Incorrect and Conflicting follow.
- 2026-12-04: P rerun and E1 finished on four rulesets (16 held-out seeds, ~10 min per method).
  Figures: Discussion `BlendRL/LunarLander/Rule Trust/P Rerun and E1`. The Confidence blender's clause
  weights stayed near their 0.5 start (w_L 0.50–0.55, w_N 0.47–0.51): at ProductDefer's tuned gate learning
  rate (1e-5–8e-5) they barely train, so E1 tested a nearly fixed gate c/(c+1), not learned trust. With
  product combination it matched ProductDefer on every ruleset; with mixture it was lower on correct rules
  (paired −14, 95% CI −27 to −1). Deferring BlendRL beat ProductDefer on conflicting rules (paired +16,
  CI 3 to 30).
- 2026-12-04, E1 reading: E1 is a match, not a loss. The product Confidence blender has no state-dependent gate and
  still matches ProductDefer, so ProductDefer's gain comes from confidence scaling and the product, not its MLP
  gate, and deferral is one readable blender clause. The mixture variant is dropped from later experiments.
  Deferring BlendRL is the strongest method (best late return on three rulesets) and replaces ProductDefer as
  the base for E2.
- 2026-12-04, early learning (mean return over 10k–50k): with correct rules every rule method starts well above
  DNN (25), Deferring BlendRL most (181). With incorrect rules none does (DNN 22, Deferring BlendRL 11, the
  lowest): early on, confidence cannot tell right rules from wrong ones, and Deferring BlendRL's ramp trusts
  wrong rules fully at the start. With overgeneral rules deferral gives up most of BlendRL's early gain
  (ProductDefer 49, BlendRL 74).
- 2026-12-04: the Incomplete Rules ruleset was redefined as incomplete coverage (`over_pad`, gym_box2d 0.3.0,
  tested); the E1 run on `attitude_descent` was renamed Overgeneral Rules. `P Rerun and E1/Incomplete Rules` is
  configured and smoke-tested locally, not launched.

## Order

1. P and E1 run first; E1 is cheap. E1 on `over_pad` (Incomplete Rules) follows: six methods, one Turin
   node each, about 15 minutes.
2. E1b runs on idle compute while LunarLander state restore is built.
3. Building LunarLander state restore gates E2. E3 follows E2.
4. E4 can start once the offline pieces exist. It first uses the k-nearest-neighbour and ensemble
   scores, and JEPA-P is added after E3.
5. E5 starts after the E4 pipeline works end to end.

**Rough cost:** one 150k-transition LunarLander run took about 13 minutes on one Turin core in the gate
sweep. Oracle lookahead with k = 5, only where the logic expert is active (coverage about 0.5),
multiplies environment steps by roughly 3–4, so about 1 hour for 16 concurrent seeds on a node. E2 on
LunarLander is 20 method × ruleset cells, two waves under the 10-node limit, about 2–3 hours. Wall
times are projected again before each launch.

## Infrastructure to build

Component changes go into local dev copies.

For E2 (oracle checks), in build order:

1. **Shadow-env oracle (gym_box2d 0.4.0).** Each training and evaluation environment gets a shadow copy
   with the same seed (same terrain). A check copies the real environment's state into the shadow (lander
   and leg bodies, velocities, leg contacts, `np_random`, shaping and game-over state) and steps the shadow;
   the real environment is never restored, so training trajectories stay exact. Measured 2026-12-04 over
   20 episodes against the true trajectory: in flight the shadow matches to a median of 1e-7 (p99 5e-5 at
   one step, 2e-6 at five); with a leg in contact the median is 2e-4 and p99 0.1, because Box2D's joint and
   contact warm-start impulses cannot be copied. Restoring into the real environment instead drifted every
   step and compounded. The fixture test asserts the flight tolerance and reports contact error; exact
   restore is not required. MountainCar sets its state directly.
2. **Effect predicates, one file per environment** (`rules/lunarlander/effects.py`), keyed by intent
   predicate rather than by action, so every LunarLander ruleset shares them: `rotate_left`/`rotate_right`
   → attitude error falls, `main_needed` → hover error falls, `attitude_settled` → attitude stays settled.
   The same file for `mountaincar/monitoring_default`.
3. **Checks as observation features (sb3_dev).** PPO recomputes action probabilities from stored
   observations at update time, when no simulator is at hand, so the checks must be stored with the
   transition. A wrapper in sb3_dev's environment factory steps the shadow once per action, evaluates every
   intent's effect predicate on each outcome, and appends the intent × action matrix (4 × 4 on LunarLander)
   to the observation. Training and evaluation environments both get it.
4. **Clause-level checks (blendrl_bets 0.8.0).** Each clause's evidence is scaled by the check of its own
   intent and head action, so a failed check lowers the logic confidence and deferral hands the state to the
   neural expert. The expert and symbolic-state inputs read only the native features; the check columns go
   to the logic expert alone. Logged: check pass rate, logic weight, and for a failed check the action that
   satisfies the intent (on `swapped_rotation`, how often it is the true swap).
5. **Value check (VC-k), second.** It needs the critic and the blended policy inside the lookahead, so the
   wrapper calls back into the model during rollouts and stores `Q̂_k(s, a_L) − V(s)` as a feature. It cannot
   help early (an untrained critic), so EC is built and run first.
6. **E2 configs and figures**: early return (10k–50k) as the headline figure, then late return, check pass
   rate and correction accuracy per ruleset.

Later experiments:

- **blendrl_bets**: a world-model source interface (oracle and learned) behind the same check features.
- **A new world-model component**: an MLP ensemble and JEPA-P, trained from `theta.transitions/v1`
  datasets.
- **d3rlpy_dev**:
  - The guideline-fallback policy around discrete CQL.
  - The out-of-distribution scorers.
  - A standalone rule policy (the logic-only actor).
- **Workflows**: middleware that cuts a coverage hole from a transition dataset.
- **A sepsis simulator environment component** with its rulesets and behaviour policy.

## Risks

- **Restore fidelity.** Box2D warm-start impulses cannot be copied, so shadow checks are approximate once a
  leg touches the ground (p99 error 0.1). Effect predicates use margins wider than that error.
- **Myopic checks.** An effect that pays off later fails a short check. MountainCar measures this
  directly.
- **Out-of-distribution blindness.** Where fallback triggers, the world model and Q-values are least
  reliable, so wrong guidelines cannot be caught there.
- **Novelty.** The work overlaps with residual policy learning, Q-filter and SPIBB. The reading list
  under Decisions comes before any write-up.
- **A small clinical simulator.** The sepsis simulator's state space is small. Only the distractor
  variant tests representation learning.

## References

- Assran et al. 2023, I-JEPA.
- Delfosse et al. 2023, NUDGE.
- Hinton 2002, products of experts.
- Komorowski et al. 2018, the AI Clinician.
- LeCun 2022, JEPA.
- Oberst & Sontag 2019, counterfactual off-policy evaluation and the sepsis simulator.
- The works listed under Decisions.
