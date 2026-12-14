# Pilot protocol v2: separating error persistence from anchoring

Status: **proposed, not executed.** Machine-readable form:
[`pilot_protocol_v2.json`](pilot_protocol_v2.json). The original protocol
([`hesaplamalar/pilot_protocol.json`](hesaplamalar/pilot_protocol.json), v1) is kept
unchanged; `knotrail pilot run --protocol v1` still runs it and old event stores are still
analysed as v1.

All numbers on this page come from the **simulated** pilot pipeline
(`SimulatedPilotModel`). They describe how the analysis behaves under assumed worlds. They are
not evidence about gpt-oss-120b or any other model.

## Why v1's gate is not enough

v1 draws one anchor per item. For items whose anchor is wrong it draws four samples in each of
three branches: *fresh* (same prompt, no feedback), *same* (failed candidate shown, generic
rejection) and *diverse* (fixed alternative method, generic rejection). The gate asks whether
the anchor's error signature recurs more in *same* than in *fresh* (S−F), and less in
*diverse* than in *same* (S−D).

S−F compares a branch that **shows the wrong candidate** with one that does not. A positive
S−F therefore measures *anchoring on the shown candidate*. It does not measure whether the
model's error *persists* when the item is sampled again independently, which is what a latent
"persistent mode" means. Two further problems:

1. **Difficulty.** Items with a wrong anchor are, on average, harder. Their fresh error rate
   is higher even when every draw is independent, so any error-rate contrast that conditions
   on a wrong anchor mixes persistence with difficulty.
2. **Semantic recurrence.** A hard item can fail in different ways each time (scattered
   errors) or in the same way (a systematic mistake). Only the second is a reusable error
   mode. v1 measures recurrence only after the anchor has been shown.

## Known limitation: difficulty and persistence are not fully separated

E is zero only when the error rate is the same for all items in a stratum. Items of one task
type can still differ in difficulty, and that alone makes E positive (`difficulty_scattered_errors`
in the simulation: E = 0.32 with no shared error mode). So E measures "some items keep failing",
not "a persistent error mode exists". The gate's second condition (diversification benefit) does
not close this gap: if a clearer context also helps merely hard items, difficulty alone can give
a positive screen. The simulated worlds do not include that case. C_F is descriptive only.
Separating the two needs matched difficulty or repeated-intervention data.

## What v2 changes

| | v1 | v2 |
|---|---|---|
| draws on every item | 1 anchor | 1 anchor + 4 fresh, independent, in one seeded shuffled order |
| branches after a wrong anchor | fresh, same, diverse (4 each) | same, diverse (4 each); *fresh* = the item's 4 phase-A draws |
| persistence | not measured | **E**: stratified difference in fresh error rate, wrong-anchor vs correct-anchor items |
| semantic recurrence | after the shown candidate only | **R_F** and concentration **C_F = R_F / fresh error rate** in independent draws |
| anchoring | S−F (gated) | **A = R_S − R_F**, two-sided, reported, not gated |
| diversification | S−D | S−D (gated), with an error no-harm condition |
| difficulty | not reported | per stratum: error rate, items never/always wrong, ICC of errors across draws |
| worst-case calls / cost | 5,148 / $2.890836 | 5,148 / $2.890836 (same budget) |

**E** is zero, in expectation, when errors are independent across draws with an item-constant
error rate, whatever that rate is. Under item heterogeneity (some items harder than others)
it is positive. E therefore detects *persistence of error* (difficulty included). It does not
detect a *systematic* error mode on its own: that is the job of R_F and C_F, which ask whether
the independent fresh errors repeat the anchor's frozen signature.

Weights `n_w n_c / (n_w + n_c)` per stratum (wrong- and correct-anchor counts) give the
minimum-variance combination of the stratum differences. The test is a stratified permutation
of the anchor labels (10,000 permutations, one-sided α = 0.025), with a stratified item
bootstrap interval (5,000 resamples).

## Gate

| verdict | condition |
|---|---|
| `positive_screen` | E passes (p < 0.025, estimate ≥ 15 pp, complete data) **and** D passes (p < 0.025, mean ≥ 15 pp, no error harm, complete pairs) |
| `persistence_without_diversification_benefit` | E passes, D's upper 95 % bound < 15 pp |
| `diversification_benefit_without_persistence` | D passes, E's upper bootstrap bound < 15 pp |
| `evidence_against_target_effects` | both upper bounds < 15 pp |
| `inconclusive` | otherwise |
| `insufficient_wrong_anchors` | fewer than 40 wrong anchors |

A positive screen does not identify the latent-state model. It justifies the next stage:
randomised sequential interventions for calibration, on held-out task families.

Accuracy, error rate, abstention, unparseable outputs, verifier false acceptance and false
rejection per branch, and tokens and cost per branch and role are reported **separately** and
never folded into one score.

## Missing data and budget stops

Provider and parse failures are logged and never replaced. Tests use complete items; the
bounds are recomputed with the missing samples set to their least and most favourable values,
and a positive screen requires complete data. If the hard spending cap stops the run during
phase A, the branch plan is not written: it is only written once all anchors are known, so a
resumed run plans the same branches it would have planned without the stop
(`tests/integration/test_pilot.py::test_budget_stop_keeps_the_plan_open_and_resumes`).

## Simulated operating characteristics

`knotrail pilot power --reps 20 --protocol v2` → `results/pilot_simulation/pilot_power_v2.json`.
120 items, 20 simulated pilots per world.

| world | what is true | v2 verdicts (20 runs) | mean E | mean C_F | mean A | mean S−D |
|---|---|---|---|---|---|---|
| null_homogeneous | item-constant errors, feedback changes nothing | 15 evidence against, 5 inconclusive | −0.001 | 0.655 | 0.004 | 0.004 |
| difficulty_scattered_errors | hard items, different mistake each time | 20 persistence without D benefit | 0.318 | 0.160 | 0.003 | −0.006 |
| systematic_persistence | hard items repeat one mistake; diversification helps | 20 positive | 0.319 | 0.673 | 0.068 | 0.365 |
| anchoring_only | no persistence; the model copies the shown candidate | 18 D benefit without persistence, 2 inconclusive | −0.001 | 0.655 | 0.401 | 0.402 |
| persistence_and_anchoring | both | 20 positive | 0.319 | 0.673 | 0.218 | 0.536 |

Mean wrong anchors per run: 51.7–53.1 of 120.

The same five worlds under the **v1** gate (20 runs each,
`results/pilot_simulation/pilot_power_v1_on_v2_worlds.json`):

| world | v1 verdicts | mean S−F | mean S−D |
|---|---|---|---|
| null_homogeneous | 16 evidence against, 4 inconclusive | 0.004 | 0.004 |
| difficulty_scattered_errors | 20 evidence against | 0.003 | −0.006 |
| systematic_persistence | **20 inconclusive** | 0.068 | 0.365 |
| anchoring_only | **11 positive**, 9 inconclusive | 0.401 | 0.402 |
| persistence_and_anchoring | 20 positive | 0.304 | 0.536 |

Under v1, a world with **no** error persistence passes the screen in 11 of 20 runs, and the
world the screen is meant to find (systematic persistence that diversification fixes) never
passes. v1 also reports "evidence against" for the difficulty world. That is correct for S−F,
but it hides the fact that errors there persist strongly across independent draws.

What this shows, and what it does not:

- v2 separates the worlds the user asked to separate: anchoring without persistence no longer
  passes as persistence, and difficulty alone (E > 0 with scattered errors) does not produce
  a positive screen because diversification does not help there.
- The positive screen still needs *both* E and D. It does not by itself prove that the
  persistence is a systematic error mode. The concentration C_F is reported for that: 0.67 in
  `systematic_persistence` against 0.16 in `difficulty_scattered_errors`.
- C_F alone is not a persistence measure. In the null and anchoring-only worlds, an item's
  wrong answers share one typical signature (C_F ≈ 0.66) although errors do not persist
  (E ≈ 0). E says *whether* errors persist across independent draws, and C_F says whether
  they are *the same* error. That is why both are reported and neither is used alone.
- These operating characteristics hold for the simulator's assumptions (independent draws
  given the item, the chosen effect sizes). Real model outputs may violate them, for example
  through provider-side caching of identical prompts (the pinned endpoint reports
  `supports_implicit_caching: false`, and the client sends no cache keys).
