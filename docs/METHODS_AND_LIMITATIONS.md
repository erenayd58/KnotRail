# Methods, findings and limitations

This document records how the research parts of KnotRail work, what the offline computations
found, where the source documents disagree, and what none of this shows. **No finding below comes from
a language model** (the only live calls are a two-item integration check, see the
[implementation report](IMPLEMENTATION_REPORT.md), section 9). Every number below is either an exact computation under an
assumed model, a simulation with known parameters, or a run of the scripted (rule-based) agent.

## 1. Source documents and how conflicts were resolved

The documents marked private are not part of this repository.

| Document | Date | Role here |
|---|---|---|
| research proposal (private) | before 13 Dec | the research proposal: deep/flat twins, components R/S/D, V, K, C, A, conditions C0-C4, H1-H3. Still in force (the 14 Dec note says so explicitly). |
| implementation plan (private) | first session | the implementation plan; its architecture (event sourcing, structural provenance, oracle isolation, offline-first) is kept |
| research-direction review (private) | 13 Dec | research-direction review: candidate directions, adaptive recovery under correlated verification |
| second review (private) + `research/hesaplamalar/` | 14 Dec | most recent: the 8-state model, the 27-scenario grid, `pilot_protocol.json`. Followed where documents conflict. |

Contradictions found and the decision taken:

1. **"D" means two things.** In the proposal "D" is the state-table context policy; in the pilot
   protocol it is the *diverse* branch. Code uses `state` for the context policy and
   `fresh/same/diverse` for branches; contrasts keep the protocol's names `S-F`, `S-D`.
2. **Replay for policy comparison.** The 13 Dec note suggests recording once and replaying to
   compare policies; the 14 Dec note restricts replay to identical requests and recorded
   histories. The later rule is implemented: `ReplayClient` refuses any request whose fingerprint
   differs, and replayed runs are labelled `replay`, never counted as independent samples.
3. **Action set.** The 13 Dec note lists rollback and human escalation; the 14 Dec model has only
   check / same / diverse / accept / abstain. The recovery testbed uses the 14 Dec set; the
   harness controller K keeps its own table (re-read, alternative source, unavailable,
   invalidate), which is a different, task-level action set.
4. **Model parameter vs endpoint.** The model's persistence parameter is P(still wrong after a
   retry); the pilot's primary endpoint is recurrence of *the same semantic error signature*.
   These are different quantities (a retry can be wrong in a new way). The pilot reports both:
   signature recurrence and the error rate per branch.
5. **Independence of verifier checks.** The 14 Dec model treats repeated checks of the same
   candidate as independent given (verifier mode, correctness); the 13 Dec note raises
   correlated verdicts (σ). Both are now in the testbed (σ extension), and the pilot measures the
   within-candidate correlation of its two verifier queries.
6. **KAP.** The proposal's domain is KAP filings; the mission forbids depending on KAP data. Only
   the synthetic domain is implemented; the core does not depend on any domain.
7. **sim/ scripts.** Of the proposal's simulation scripts only the fault-catalogue check and
   its results are included (`research/nihai_paket/sim/`), as the reference for verifier
   coverage. They were not re-run or ported (see §6).

## 2. Recovery-policy testbed (exact computation)

**Model (14 Dec note).** Hidden state s = (z, v, e): persistent error tendency z, blind verifier
mode v (both fixed in an episode) and correctness e of the current candidate. After a first
rejection the controller has budget B = 6 and actions check (cost 1), same (2), diverse (3),
accept (loss L = 10 if wrong) and abstain (A = 2), with η = 0.1 per budget unit. `solve` runs the
exact Bellman recursion over reachable beliefs; `evaluate` runs any policy against a true model
while the policy tracks its own belief, enumerating every observation branch, so all outputs are
exact expectations.

**Reproduction.** `knotrail recovery` reproduces the note's `results.json` to 8.9e-16 (all
policy results, both misspecification shifts, all 27 grid rows, first actions included).

**Extensions** (both reduce exactly to the note's model at 0, tested):
- σ, *verdict locking*: with probability σ a candidate's verdict is fixed across re-checks;
  marginal error rates are unchanged.
- coupling: correlation between persistence z and blindness v (the same misleading source can
  fool generator and verifier).

**Baselines** (same budget, same loss): the history-independent projection (the note's strong
baseline), fixed same/diverse/check, escalation rules (retry k times, then diversify), and a
*tuned rule* chosen on the controller's own assumed model.

### Findings (results/recovery/recovery_summary.md)

A lower expected loss is not counted as success on its own. Every comparison below reports four
things separately: correct acceptance, wrong acceptance (false acceptance), abstention and
cost. The loss L = 10·wrong + 2·abstain + 0.1·cost is only one way to weigh them.

**(a) The latent controller's advantage is small, and it is bought with more false
acceptances.**

- On the 27-scenario grid, the latent controller and the history-independent projection
  choose identical policies in 21 scenarios.
- In the other 6, the latent loss is lower by at most 0.078 (median over the grid: 0). In
  **all 6**, the latent controller accepts *more* wrong answers, by +0.002 to +0.014. It
  wins by abstaining less (−0.006 to −0.085) and accepting more correct answers.
- It never dominates the projection, i.e. it is never at least as good on all four
  components and better on one.
- The projection is the best simple policy in all 27 scenarios. Fixed, escalation and tuned
  rules never beat it.
- When both controllers are re-solved under other weights for a wrong answer, the latent
  controller still never dominates. The weight only changes the direction of the trade:

  | wrong weight | grid scenarios with gain | of which with more false acceptance |
  |---|---|---|
  | 5 | 17 | 17 |
  | 50 | 21 | 1 |

  At weight 50 the latent controller has fewer false acceptances than the projection (0.006
  vs 0.010 on average) but abstains more (0.37 vs 0.30).
- Whether the latent controller is "better" is therefore a choice of weights, not a property
  of the controller.

**(b) Verifier correlation matters more than latent error modes.**

Base scenario: π = 0.6, blind = 0.45, ρ = 0.6, the grid's largest latent gain.

- **Verdict locking.** Under verdict locking σ (a repeated check returns the earlier
  verdict), re-checks become uninformative. The fixed-check policy then abstains 0.68–0.95 of
  the time at σ ≥ 0.5, instead of accepting 0.45–0.57 wrong answers at σ = 0.
- **The latent model's edge disappears.** It coincides exactly with the σ-aware projection at
  σ = 0.5 (coupling 0 or 0.5) and at σ = 0.9 (coupling 0.5 or 0.9). At σ = 0.9 with
  coupling 0, a tuned rule matches its loss.
- **The one exception.** The only case under σ > 0 where it differs is σ = 0.5 with coupling
  0.9. There it has *fewer* false acceptances (0.051 vs 0.083), more abstention (0.23 vs
  0.11), and a loss lower by 0.025.
- **Ignoring σ raises false acceptance.** The note's 8-state controller does not know about
  σ. At σ = 0.9 with coupling 0.5–0.9 it accepts 0.087–0.096 wrong answers, against
  0.045–0.051 for a controller that models σ: almost twice as many. Its abstention is lower
  (0.09–0.10 vs 0.23), and its loss is higher by 0.092–0.128 (0.047 at coupling 0).
- **Coupling.** Persistence-blindness coupling (the same source fools generator and
  verifier) raises every policy's false acceptance at σ = 0. For the latent controller it
  goes from 0.044 to 0.051–0.058.

**(c) The latent controller needs a lot of calibration data; shrinkage reduces the harm of
small samples but does not create an advantage.**

Controllers are built from N randomised calibration episodes (4 interventions each) and
evaluated exactly on the true model. Means over 20 calibration sets. Four estimators are
compared:

- latent EM (maximum likelihood);
- latent MAP-EM, which shrinks each mode's rates towards the pooled estimate with 10
  pseudo-observations;
- "latent if BIC prefers it, else projection";
- the pooled projection.

The results:

- **Plain EM is harmful with little data.** At N = 25, EM's false acceptance is 0.064 against
  the projection's 0.035 in the note scenario, and 0.068 against 0.037 when the truth has *no*
  latent structure. Its loss is 0.20–0.29 higher. Even at N = 400, EM still loses 0.037 to
  the projection when there is no latent structure.
- **MAP-EM removes most of that harm.**

  | scenario | N | wrong: MAP / EM / projection | loss: MAP / EM / projection |
  |---|---|---|---|
  | note | 25 | 0.036 / 0.064 / 0.035 | 1.215 / 1.423 / 1.222 |
  | no latent structure | 25 | 0.037 / 0.068 / 0.037 | 0.842 / 1.127 / 0.842 |

  In the maximum-gain scenario, MAP has a lower loss than the projection from N = 100
  (1.271 vs 1.276) and reaches 1.199 vs 1.236 at N = 400. EM reaches 1.207 at N = 400.
  Each of these gains again comes with *more* false acceptance than the projection (0.042 vs
  0.037 at N = 400).
- **BIC selection** never picks the latent model at N ≤ 100. It falls back to the projection
  and so is never worse than it. In the maximum-gain scenario it picks the latent model in
  half the datasets at N = 400 and in all of them at N = 1,600.
- **When the advantage is realised.** The oracle advantage (0.078) is approached only at
  N = 1,600, i.e. 6,400 interventions: EM and MAP both reach 1.188 against the projection's
  1.232. In the note's own example, the two controllers coincide once the parameters are
  known.
- **Overall.** Shrinkage makes the latent controller safe to try with little data. It does
  not make it better than the projection with little data.

**Reading.** Under the 14 Dec model's assumptions, an adaptive latent-state controller:

- is not automatically better than a strong history-independent one;
- gains only by trading false acceptance against abstention and cost;
- needs hundreds to thousands of calibration episodes, unless it is shrunk towards the
  pooled model, which then also removes most of its advantage;
- is affected less by ignoring latent modes than by ignoring verifier dependence.

These are statements about the model, not about LLMs.

### Flaws and limits of the model

- The latent controller is optimal by construction under its own model (`test_latent_policy_is_
  optimal_under_its_own_model`); any comparison with true parameters favours it. E4 and the
  shift scenarios are the only honest tests here, and both cut its advantage.
- The loss weights (10, 2, 0.1) decide which policy wins; they are not derived from any task.
- z and v are fixed within an episode and binary; real persistence is likely graded and
  item-specific.
- `damage` (a correct candidate becoming wrong after a retry) is mode-independent.
- The verifier sees no candidate content; its errors are pure noise conditional on (v, e) or a
  locked verdict, never systematic in the way a model's verifier is.
- Calibration episodes use uniformly random actions; an adaptive data-collection policy could
  reduce E4's sample needs but was not studied. The MAP prior strength (10) was fixed in
  advance, not tuned; E4 reports means over 20 datasets, so differences below about 0.01 loss
  units are within noise.

## 3. The recurrence pilot (implemented, not run at full size)

Implementation of `pilot_protocol.json` is described in `ARCHITECTURE.md`. Decisions that
operationalise wording in the protocol:

- **Eligible anchors** are anchors with an error signature; abstentions and unparseable outputs
  are counted separately and do not open branches.
- **Generic rejection.** S and D receive the same message, "An automatic check rejected this
  answer. Answer the question again." It is shown only after an oracle-wrong anchor, so the
  pilot measures recurrence *under a truthful rejection*; verifier errors are measured separately
  on the two verifier queries per candidate.
- **Diverse branch**: a fixed alternative context (per-year blocks with the unit restated on every
  block, and a locate-then-convert method), plus the same failed candidate and rejection, so
  S-D isolates the context/method change.
- **Total error not increased by diversification**: point estimate of the D error rate ≤ the
  F error rate (also reported against S).
- **Missing data**: provider failures are logged as `pilot_call_failed` and never replaced; the
  main analysis uses complete pairs; bounds re-include incomplete items with missing samples set
  to the least and most favourable values; a positive screen requires no incomplete pairs.
- **Token caps**: multi-step items use three companies when the ratio needs both statements,
  which keeps every estimated prompt under the protocol caps (largest: diverse 3,086 / 3,500,
  verifier 1,969 / 2,500).
- **Cost**: the protocol's conditional ceiling ($2.890836 for 5,148 calls at $0.09/$0.36 per
  million tokens) is reproduced by `knotrail pilot estimate`. The price is an unverified
  assumption; reasoning tokens are billed as completion tokens and are capped by the same
  `max_tokens`.

### Finding about the v1 protocol, and protocol v2 (simulation, results/pilot_simulation)

Under v1, S−F compares a branch that *shows* the failed candidate with one that does not. It
therefore measures anchoring on the shown candidate, not persistence of the error, and it
ignores item difficulty. On five simulated worlds (20 pilots each), the v1 gate passes a world
with **no** persistence in 11 of 20 runs (`anchoring_only`). It never passes the world it is
meant to find: systematic persistence that diversification fixes (20 of 20 inconclusive).

Protocol v2 (`docs/research/pilot_protocol_v2.json`, rationale and numbers in
[`research/PILOT_PROTOCOL_V2.md`](research/PILOT_PROTOCOL_V2.md)) keeps v1 unchanged and adds
the following:

- Four independent fresh draws for **every** item, taken before any branch is planned.
- **E**: the stratified difference in fresh error rate between wrong-anchor and
  correct-anchor items. It is 0 under item-constant independent errors at any difficulty.
- Semantic recurrence and concentration in the independent draws.
- Anchoring **A = R_S − R_F**, reported but not gated.
- A gate that requires both E and the diversification contrast. Its verdicts name which of
  the two effects is present.

The worst-case budget is unchanged: 5,148 calls, $2.890836.

| world | v1 verdicts | v2 verdicts |
|---|---|---|
| null | 16 against, 4 inconclusive | 15 against, 5 inconclusive |
| difficulty, scattered errors | 20 against | 20 persistence without D benefit |
| systematic persistence | 20 inconclusive | 20 positive |
| anchoring only | 11 positive, 9 inconclusive | 18 D benefit without persistence, 2 inconclusive |
| persistence + anchoring | 20 positive | 20 positive |

These are operating characteristics of the analysis under the simulator's assumptions, not
evidence about any model. The pilot needs at least 40 wrong anchors out of 120 items. Whether
the synthetic items are hard enough for gpt-oss-120b is unknown until a run; the simulated
worlds assume about 45 % anchor error.

## 4. Harness experiments (scripted agent only)

`knotrail bench` runs the scripted agent (deterministic rules with optional error modes) over
configurations D, D+V, D+K, D+V+K × C0, C1, C3_explicit, C3_implicit × deep/flat × depth 3/6 ×
2 families (`results/scripted_bench/bench.json`). With the "patch" alarm response it shows the
intended mechanics, not model behaviour: under C1, D is silently wrong on deep tasks (decision
accuracy 0.4-0.5) and correct on flat ones, while D+K is correct on both; under C3_implicit,
D+V excludes a company unnecessarily (silent_wrong) and D+V+K recovers through the notes table.
The scripted agent was written by the same author as K, so these runs demonstrate that the
machinery works; they cannot show that K helps a real model.

## 5. What is not claimed

- Pilot v2 does not separate persistent error modes from within-stratum item difficulty: E is
  positive for either, and a diversification benefit for hard items could make difficulty alone
  pass the gate ([protocol v2](research/PILOT_PROTOCOL_V2.md)).
- Spending caps are conditional on the price, the token estimate, the provider's `max_tokens`
  and a single shared ledger file; they are not a billing guarantee.
- No scientific live LLM result. The two-item integration check observed cost and provider
  behaviour only.
- No novelty claim: closely related work exists (e.g. Farhab 2026, "Retry, Repeat or Quit",
  arXiv:2612.08648, cited in the 14 Dec note; recovery and resumption benchmarks listed in
  the private project plan). None of it was re-verified in this session.
- The synthetic domain is not KAP data and is easier to parse than real filings.

## 6. Known gaps

- The verifier coverage comparison ([`research/VERIFIER_COVERAGE.md`](research/VERIFIER_COVERAGE.md))
  uses synthetic tables in which every row takes part in an exact identity. That makes R3
  stronger than it can be on real filings. Coverage has to be measured again on KAP data.
- Process kills are tested with real `kill` of a child process (`tests/integration/
  test_process_kill.py`) at 5 points of a harness run and 3 points of a pilot run, on Windows
  only. A power loss (OS crash) is not tested; it relies on SQLite WAL with
  `synchronous=FULL`.
- No subagents (A), no C4 kill arms, no C2, no native tool-calling protocol, no KAP pack.
- The context-token estimator has never been compared with provider-reported usage.
