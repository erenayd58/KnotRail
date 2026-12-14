# Implementation report

Session of 2026-12-14. Scope: the "Final Research and Implementation Mission" (priorities A-E).
No push or publication was made. The only paid calls are the two-item integration check of
section 9 ($0.0023). Research results below are labelled by kind (scripted, simulated, exact
model computation); none is evidence about a language model. Sections 1-8 describe the state
before that check; section 9 supersedes their statements about live calls and test counts.

## 1. What was built

| Mission item | State | Where |
|---|---|---|
| A. Infrastructure: typed modular package, uv lock, configs, tests, CI, CLI, Apache-2.0, CITATION.cff, English code/docs | done (CI written, not yet run on GitHub) | `pyproject.toml`, `.github/workflows/ci.yml`, `src/knotrail/cli.py` |
| B. Harness: LLM client, ReAct baseline, structured state, context management, SQLite event log, automatic provenance, programmatic verification, fault injection, dependency-based invalidation, recovery/replanning, checkpoint/resume, token/cost tracking, reliable traces | done offline; the LLM client is tested only with mocked HTTP | `store/`, `agent/`, `context/`, `verifier/`, `controller/`, `faults/`, `llm/`, `runner/` |
| C. Research algorithm: experiment infrastructure for a controller aware of recurring errors and correlated verifier decisions; fair comparison with fixed, diversified and strong simple policies | done (exact computation) | `recovery/`, `results/recovery/` |
| D. Pilot per `pilot_protocol.json` with oracle isolation, no caching, separated backends | implemented; run only against a simulated model | `pilot/`, `eval/pilot/`, `results/pilot_simulation/` |
| E. Observation UI on real execution records, with demo runs | done; browser-tested (Playwright) | `viz/`, `recovery/explain.py` |
| Docs: README, architecture, methods and limitations, test report, this report | done | `README.md`, `docs/` |

Commits (oldest first): repository initialisation; offline agent harness core; recovery-policy
research model and experiments; recurrence pilot; CLI, live-client tests and CI; observation UI;
documentation.

## 2. Architecture decisions

The plan's core is kept: event sourcing (the log is the checkpoint), structural provenance,
oracle isolation enforced by import contracts and a hidden event channel, and offline-first
development. Changes from the plan and their reasons are listed at the end of
[ARCHITECTURE.md](ARCHITECTURE.md); the main ones are no response cache (independent repeats
must be fresh, and the log already stores every paid response), fewer dependencies (argparse,
no tokenizer, no dataframe library), and no KAP pack.

Fairness was designed in rather than checked afterwards: every configuration can exclude a
company itself, gets the same alarm text, and shares the same infrastructure retries; the
tuned-rule baseline is chosen on the controller's own assumed model; and analysis code refuses to
mix scripted, simulated, replayed and live responses.

## 3. Research findings (offline; details in METHODS_AND_LIMITATIONS.md)

1. The 14 Dec note's computation is reproduced exactly (max difference 8.9e-16).
2. Against the strong history-independent baseline the latent-state controller gains in 6 of 27
   scenarios (max 0.078 loss units) and, in every one of them, accepts more wrong answers.
   Fixed and escalation rules are never the best simple policy; the projection is.
3. Correlated verifier verdicts (σ) matter more than latent error modes in this model family: a
   controller that ignores σ = 0.9 loses up to 0.127 loss units; the latent controller's gain
   over the best simple policy at σ = 0.9 is zero.
4. When parameters must be estimated, the latent controller is worse than the projection with
   25-100 calibration episodes and needs roughly 400-1,600 four-step episodes to show its
   oracle advantage.
5. The v1 pilot gate cannot detect pure persistence: in a simulated world with persistent
   errors and helpful diversification it returned "inconclusive" in 20 of 20 runs, because S−F
   measures anchoring on the shown candidate. Protocol v2 (section 8) fixes this.

Taken together: the hypothesis that a latent-state recovery controller beats strong simple
policies is not supported by the offline evidence; it remains a question for the pilot and, if
justified, a calibration study. These are model results, not LLM results.

## 4. Test results

114 tests pass offline in about 25 s; ruff, ruff format, mypy (strict) and two import contracts
are clean. Details and gaps: [TEST_REPORT.md](TEST_REPORT.md).

## 5. Remaining problems and risks

- **Never run live.** Provider slug, prices, served provider, reasoning-token billing,
  `response_format` support on the pinned provider and gpt-oss JSON reliability are unknown.
- **Pilot difficulty.** The protocol needs ≥ 40 wrong anchors of 120; the synthetic items may be
  too easy for gpt-oss-120b. Only a smoke run can tell.
- **Pilot endpoint:** resolved by protocol v2 in simulation (section 8); the generic rejection
  is still truthful by construction.
- **Scripted evidence only for K.** The scripted agent and K were written together; bench runs
  show mechanics, not benefit.
- **Missing parts of the proposal:** KAP data, subagents (A), C2/C4, native tool calls,
  tokenizer calibration.
- CI has not run; Python 3.12 not tested locally (3.13 was used).

## 6. How to run

See [README.md](../README.md). In short:

```sh
uv sync
uv run pytest
uv run knotrail run --config D+V+K --condition C1 --depth 6
uv run knotrail recovery
uv run knotrail pilot estimate
uv run knotrail ui
```

Paid runs require `KNOTRAIL_ALLOW_PAID=yes`, `--live` and `--i-understand-this-costs-money`,
print a worst-case cost first and stop at the ledger cap. They need your explicit approval.

## 7. Suggested next steps

1. Put an OpenRouter key in `.env` and run the approved 2-item integration check (README,
   cap $0.05). It checks routing, the served provider, JSON reliability, token use and billed
   cost against the price. It is not a scientific result.
2. Review protocol v2 and freeze prompts, signatures and analysis with a git tag before the
   full pilot ($2.89 worst case at the listed price).
3. Only if the pilot is positive: randomised sequential interventions for calibration, then the
   E4-style comparison on held-out task families, as the 14 Dec note proposes.

## 8. Follow-up mission (same day): pilot v2, kill tests, coverage, findings, live check

| Task | State | Where |
|---|---|---|
| Separate anchoring from persistence in the pilot gate; account for difficulty, independent resampling and semantic recurrence; keep v1 | done: protocol v2 (v1 unchanged and still runnable) | `docs/research/pilot_protocol_v2.json`, [research/PILOT_PROTOCOL_V2.md](research/PILOT_PROTOCOL_V2.md), `eval/pilot/` |
| Research findings: limited advantage and false acceptance; verifier correlation; calibration need and learning with less data; components reported separately | done (exact computation and simulated estimation) | METHODS_AND_LIMITATIONS §2, `results/recovery/` |
| Free provider and price metadata check | done (2026-12-14) | `results/live/preflight_2026-12-14.json` |
| Paid 2-item integration check (≤ $0.05) | **not run**: no API key on this machine | README "Live runs" |
| Real process kill and resume | done (Windows) | `tests/integration/test_process_kill.py` |
| Verifier coverage vs the final research package | done | [research/VERIFIER_COVERAGE.md](research/VERIFIER_COVERAGE.md), `results/verifier_coverage/` |

Findings in short (details and numbers in the linked documents):

1. **Pilot v2** separates the five simulated worlds. v1 passes a world with no persistence in
   11 of 20 runs and never passes systematic persistence. v2 passes only the worlds with both
   persistence and a diversification benefit, and names the effect that is present in the
   others. The worst-case budget is the same (5,148 calls, $2.890836).
2. **(a)** The latent controller never dominates the projection on correct, wrong, abstain and
   cost together. Its 6 loss gains at the default weights all add false acceptances. Raising
   the weight of a wrong answer turns the trade around (fewer wrong answers, more
   abstention), so "better" is a choice of weights.
3. **(b)** Ignoring verdict locking almost doubles false acceptance (0.087–0.096 vs
   0.045–0.051 at σ = 0.9). The latent controller's edge over the σ-aware projection is zero
   in most σ > 0 settings.
4. **(c)** Plain EM with 25 episodes nearly doubles false acceptance compared with the
   projection, even when the truth has no latent modes. MAP-EM shrinkage towards the pooled
   estimate removes that harm, and BIC selection falls back to the projection with small
   samples. Neither yields a clear advantage below several hundred episodes. Where the latent
   controller does gain, it again accepts more wrong answers.
5. **Verifier coverage.** The code agrees with the research package where the fault is
   obvious, and both are blind to persistent faults that keep totals consistent (87–92 %
   harmful and unflagged in KnotRail). The code's 100 % identity-check rates come from the
   synthetic tables and must not be carried over to KAP data.
6. **Price metadata.** The `google-vertex/global` endpoint (provider name "Google") lists
   $0.09 / $0.36 per million prompt / completion tokens, as assumed. The 2-item v2 worst case
   is $0.04833 for 86 calls, within the $0.05 limit. `price_verified` stays false until a billed
   call has been compared.

## 9. Closing session: live integration check and final verification

| Task | Result |
|---|---|
| Paid 2-item integration check, cap $0.05 | run once: 30 calls, 0 failed, all served by Google, **$0.00230013** billed. Record: `results/live/smoke_pilot_2026-12-14.json` |
| Price | billed cost equals the listed price times reported usage (reasoning tokens inside completion tokens); `price_verified: true` |
| Critical bug: `final` envelope | 12 of 30 replies were wrapped. At run time 3 of 10 generator replies were unparseable and 10 of 20 verifier replies gave no verdict. The client now unwraps; re-parsing the saved replies leaves 1 and 1. Not re-run live |
| UI | 13 browser tests pass; overview, pilot, live, research and the live run's page load without script errors against the local runs. Text that said no model had been called was corrected |
| Tests and static checks | 163 passed (0 failed, 0 skipped); ruff, ruff format, mypy and both import contracts clean |
| Secrets | `.env` is git-ignored and was never committed; the key does not occur in any commit, tracked file, run store, ledger or log |

### Pilot v2 cost

Worst case: 120 x (1 anchor + 4 fresh + 2 x 4 branch) = 1,560 generator calls, 3,120 verifier
calls and 468 retries, 5,148 calls, **$2.890836** at the token caps. The check's replies used
far fewer tokens than the caps (at most 93 completion tokens), so actual spend should be well
below this, likely under $0.50; that is an extrapolation from 30 calls.

### Open methodological risks

1. **Garbled replies.** 2 of 10 generator replies were malformed (`{"final{" ...`). One counts
   as an error and one parses as an abstention, which distorts E, the error rates and the
   verifier endpoints. The likely cause is `response_format: json_object` on this endpoint
   (not tested). Resolve and re-check before the full pilot.
2. **Too few wrong anchors.** 40 of 120 are required (an error rate of 33 %). Two correct
   anchors cannot estimate the rate, but the synthetic items may be too easy.
3. **Anchoring vs persistence** is separated by v2 only under the simulator's assumptions. A
   positive screen does not identify the latent-state model.

The full pilot was not started.
