# Test and validation report

Run on 2026-12-14, Windows 11, Python 3.13.2 via uv 0.11 (the package targets Python ≥ 3.12;
CI is configured for 3.12 on Ubuntu and Windows but has **not run yet**, because nothing has been
pushed). Network access is disabled inside pytest by `pytest-socket`.

## Commands and results

| Command | Result |
|---|---|
| `uv run pytest -m "not live"` | **163 passed** in 219 s (0 failed, 0 skipped), including the 4 `slow` tests and the 13 `browser` tests (system Chrome) |
| `uv run ruff check src tests` | all checks passed |
| `uv run ruff format --check src tests` | clean |
| `uv run mypy src` (strict) | no issues in 55 source files |
| `uv run lint-imports` | 2 contracts kept, 0 broken |

There are no `live` tests: no test makes a paid or network call.

An independent technical review later reported 142 tests passing on Linux with Python 3.13,
130 event-store hash chains verifying and the mathematical results reproducing. Those runs were
not made here.

## What the tests cover

Counts are collected test items (parametrised cases counted separately).

| File | Tests | What is checked |
|---|---|---|
| unit/test_synthetic_and_faults.py | 22 | accounting identities hold; generation is deterministic; deep/flat twins have the same cells and decisions; no gold data in task specs; each fault type changes the table as specified; identity-preserving faults keep identities; persistence modes |
| unit/test_event_store.py | 4 | hash chain; tampering detected; a crash inside a transaction leaves nothing; content hash |
| unit/test_verifier.py | 13 | clean data: no rejections, few R4 warnings; each fault type triggers its expected rules; blind spots; R5 stale document; R1 transcription; R6 |
| unit/test_controller.py | 14 | every transition row T1-T12 and table coverage |
| unit/test_live_client_offline.py | 9 | paid-call gates; provider pin and `allow_fallbacks: false` in the payload; served-provider mismatch is an error; retries keep possibly billed reservations; the cap blocks before sending; 8 threads × 20 reservations never exceed the cap; price arithmetic; the `final` reply envelope is unwrapped. All through `httpx.MockTransport`. |
| unit/test_recovery.py | 11 | exact reproduction of the 14 Dec `results.json`; the latent policy is optimal under its own model; extensions reduce to the base model; σ = 1 makes re-checks uninformative; stochastic matrices; EM recovers parameters on 3,000 episodes; E4 determinism; MAP-EM with a very strong prior equals the pooled fit; BIC keeps the projection when there are no modes; component classification (dominates / dominated / trade-off) |
| unit/test_coverage.py | 1 | verifier coverage table: no clean rejections, < 8 % clean warnings; every first-read fault rejected; R1 silent on every-read faults; the two documented blind spots stay blind |
| property/test_provenance.py | 2 | on random DAGs (hypothesis): invalidated = value-only closure; suspended = reachable − value closure |
| property/test_context_budget.py | 2 | context builders never exceed the budget |
| integration/test_runs.py | 26 | clean runs for 6 configurations × deep/flat; identical traces for identical specs; alarm invalidation equals the oracle's independent set (depth 3/6 × 3 families × deep/flat); patching agent fails deep without K and passes with K; replay reproduces a run; resume after a crash at 12 random points × 4 conditions gives an identical trace hash and call count; hidden events never reach the agent |
| integration/test_pilot.py | 14 | protocol cost ceiling reproduced; all prompts within caps; balanced deterministic items; signatures name the mistake (row, period, scale, company, percent); strict parsing; canary keys never reach a request; S and D differ only in method/rendering; resume after a kill gives the same analysis with no duplicate calls; resume with another backend refused; failures counted as missing, not replaced (v2 keys); v1 runs still analysed as v1; a budget stop during phase A leaves the branch plan unwritten and the resumed run matches an uninterrupted one; simulation labelled; the analysis detects a planted effect and not a null; (slow) the v2 gate separates difficulty, systematic persistence and anchoring-only worlds |
| integration/test_process_kill.py | 2 | (slow) a real child process is killed with `Popen.kill()` at 10/30/50/70/90 % of a D+V+K C1 depth-6 run and at 20/50/80 % of a 40-item simulated pilot; each resume finishes with the reference trace hash and LLM-call count (harness) or the reference analysis with no duplicate call ids (pilot) |
| unit/test_explain.py | 16 | decision-tree totals equal `pomdp.evaluate` on 6 scenarios; the latent and projection controllers choose the option with the lowest expected loss; the 14 Dec note example (loss 0.9602…); mode identifiability; invalid scenarios refused |
| integration/test_viz.py | 14 | demo and playground runs recorded, listed, loadable and excluded from comparisons; a playground batch uses the same task and fault for every configuration; bad settings refused (7 cases); replay from the UI is identical and labelled replay; run-path and static-path traversal refused; overview counts, live = 0, evidence kinds, T1-T12 |
| browser/test_ui.py | 13 | (Playwright, headless Chrome) every workspace at 1440, 1024 and 390 px wide in light and dark: no script errors, no horizontal overflow; evidence-kind counts; a playground batch run from the form; the policy lab tree and node inspector; executions filter, run tabs and replay; theme and the evidence-kinds dialog; the guided demo end to end; every internal link resolves |

## What is validated only by running it by hand

- `knotrail ui`: besides the browser tests, screenshots of every workspace at the three widths
  and both themes were inspected by eye against the local bench, pilot, playground and replay
  runs. Browser tests skip when no Chromium-based browser is installed (CI installs none yet).
- CLI commands `run`, `bench`, `recovery`, `coverage`, `pilot estimate|simulate|power` (v1 and v2), `live preflight`
  (without `--fetch-metadata`), and the refusal of `pilot run` / `run --live` without the paid
  switches.

## Not validated

- Model behaviour. The real API, price and served provider were checked only by the two-item
  integration check (`results/live/smoke_pilot_2026-12-14.json`, outside the test suite).
- `knotrail live preflight --fetch-metadata` is not covered by a test, because it uses the
  network. It was run by hand once, on 2026-12-14; the output is in
  `results/live/preflight_2026-12-14.json`.
- CI on GitHub (not pushed).
- Python 3.12 specifically (local runs used 3.13).
- Process kills on Linux, and power loss (OS crash). The kill tests ran on Windows only.
- The `final`-envelope fix against the live endpoint, and `knotrail run --live`.
