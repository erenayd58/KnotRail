# KnotRail

**Reliable agents. Recoverable execution.**

KnotRail is a research harness for long-horizon LLM agents. It records every step of an agent
run in an append-only, hash-chained SQLite event log, derives provenance from the agent's
operations, injects controlled faults, verifies records programmatically, invalidates the
work that depends on a wrong value, and resumes from the log after a crash. It also contains an
exact testbed for recovery policies (when to re-check, retry, diversify or stop) and a runnable
implementation of a pre-registered recurrence pilot.

It is research software at version 0.1.0. **There is no scientific result from a language
model yet**: every research result in this repository comes from a scripted rule-based agent,
simulations with known parameters, or exact computations under assumed models, and is labelled
as such. The only live calls are a two-item integration check of the pilot (30 calls,
$0.0023).

## Screenshots

All runs shown are offline: a scripted agent or a simulated model, as labelled.

![Overview: a recorded run with a faulted read and the work that depends on it](docs/screenshots/overview.png)

![Recovery Playground: the same injected fault under two configurations](docs/screenshots/playground.png)

![Experiments: recorded pilot runs and the simulated power study](docs/screenshots/pilot.png)

## Two different kinds of live evidence

| | Pilot integration check | Harness experiment |
|---|---|---|
| What it is | 2 items, 30 single-question model calls (answer and verify) | an agent working through a multi-step task with tools, faults and recovery |
| Run against a real model? | **yes, once** | **no, never** |
| What it shows | routing, parsing, usage and billed cost | nothing yet |

The integration check does not exercise the agent loop, dependency invalidation, the recovery
controller or resume. Everything this repository shows about those comes from the scripted
agent.

## Independent review

An independent technical review reported that on Linux with Python 3.13 a re-run of 142 tests
passed, the hash chains of 130 recorded event stores verified, and the mathematical experiment
results were reproduced. The review's records are not part of this repository.

## Status

**Done and tested (offline)**
- Event store with hash chain, two channels (agent / hidden oracle), checkpoint = log, resume
  after crashes at arbitrary event boundaries with identical traces.
- Structural provenance (value vs scope edges), invalidation and suspension, reactivation.
- Synthetic financial domain with accounting identities; 9 silent fault types + tool errors.
- Verifier R1-R6, shadow verifier, recovery controller K (transition table T1-T12).
- Context policies: ReAct history (R), summary (S), structured state table (D) under a token budget.
- JSON action protocol, harness loop, scripted agent with error modes, oracle and scorer.
- OpenRouter client (provider pin, no fallbacks, no cache, served-provider check, reasoning
  tokens) and a SQLite spending ledger with conditional caps (see "Spending limits").
- Recovery-policy testbed: exact POMDP solver reproducing the 14 Dec research note to 1e-15,
  extensions (verdict locking, persistence-blindness coupling), strong baselines, EM estimation,
  experiments E1-E4.
- Recurrence pilot: protocol v2 (`docs/research/pilot_protocol_v2.json`, default) separates
  error persistence from anchoring on the shown candidate; the original v1 protocol is kept
  and still runs (`--protocol v1`). Items, frozen error signatures, branches, resumable
  runner, analysis, cost estimate, simulated backend.
- Verifier coverage over the fault catalogue, compared with the final research package
  (`knotrail coverage`, `docs/research/VERIFIER_COVERAGE.md`).
- Crash safety under real process kills (harness and pilot), tested on Windows.
- CLI, research UI (Overview, Recovery Playground, Executions, Experiments, Research) with
  automated browser tests, CI configuration.

**Checked live, in a small way** (two-item integration check, 2026-12-14,
`results/live/smoke_pilot_2026-12-14.json`)
- Provider pin and served provider (30 of 30 calls served by Google), usage reporting, the
  ledger, and billed cost: equal to the listed price applied to the reported usage, reasoning
  tokens included.
- Reply format problem: the endpoint often wraps JSON replies in a `final` envelope. The client
  now unwraps it (tested offline and on the saved replies, not re-run live). A few replies are
  garbled beyond recovery; see "Before the full pilot".

**Implemented but not verified**
- The full 120-item pilot (`knotrail pilot run --live`): not run.
- The harness loop against a real model (`knotrail run --live`): never executed.
- CI on GitHub (the repository has not been pushed).

**Not done**
- KAP data (by design the core does not depend on it), subagents (A), conditions C2 and C4,
  native tool-calling protocol.

## Install

Requires [uv](https://docs.astral.sh/uv/) and Python ≥ 3.12.

```sh
uv sync
uv run knotrail --help
```

## Run (offline, free)

```sh
# one harness run with the scripted agent: D+V+K under a counterfactual fault + alarm
uv run knotrail run --config D+V+K --condition C1 --depth 6
uv run knotrail trace show runs/DVK-C1-deep-d6-f0-r0.sqlite --hidden
uv run knotrail trace verify runs/DVK-C1-deep-d6-f0-r0.sqlite

# scripted comparison grid (writes results/scripted_bench/bench.json)
uv run knotrail bench

# recovery-policy experiments (writes results/recovery/)
uv run knotrail recovery

# recurrence pilot: cost/prompt check, a simulated run, the simulated power study
uv run knotrail pilot estimate
uv run knotrail pilot simulate --out runs/pilot/simulated.sqlite
uv run knotrail pilot analyse runs/pilot/simulated.sqlite
uv run knotrail pilot power --reps 20            # protocol v2; add --protocol v1 for the original

# verifier coverage over the fault catalogue (writes results/verifier_coverage/)
uv run knotrail coverage

# research UI on http://127.0.0.1:8765 (see "Research UI" below)
uv run knotrail ui
```

## Research UI

`uv run knotrail ui` serves a local UI (127.0.0.1 only, no network calls, no paid calls). Every
number it shows is read from event stores under `runs/` or result files under `results/`, and
every result carries its evidence kind: scripted, simulated, replay, live or exact.

- **Overview**: what KnotRail is, one recorded run as a rail map (one rail per company, stage
  columns, the faulted read and everything derived from it), and the current findings.
- **Playground**: *Inject & recover* runs the scripted agent on one task with one injected
  fault under several recovery configurations side by side (written to `runs/playground/`), with
  per-configuration timelines, event counts and a step-through of each run. *Policy lab*
  computes exact expectations of every recovery policy under a finite-budget POMDP you set with
  sliders, and draws the chosen policy's decision tree with the controller's beliefs.
- **Executions**: every recorded run, grouped by origin (bench, playground, demo, replay, pilot),
  with a replay-from-log check that writes to `runs/replay/`.
- **Experiments**: the scripted bench matrix, pilot runs and the simulated power study,
  verifier coverage, and live readiness (no button spends money).
- **Research**: claims, structural provenance, controller transitions T1-T12 with how often
  each fired, and the recovery-model experiments E1-E4.

Runs started from the UI (demo, playground, replay) are never counted in the comparisons.

## Live runs (paid)

1. Copy `.env.example` to `.env` (never commit it) and set `OPENROUTER_API_KEY`; set a spending
   limit on the OpenRouter key itself.
2. Check routing and prices: `uv run knotrail live preflight --fetch-metadata` (a free metadata
   request). `price_verified: true` in `configs/models.yaml` rests on the billed integration
   check; recheck if the model or endpoint changes.
3. Paid commands need all of: `KNOTRAIL_ALLOW_PAID=yes` in the environment, `--live` and
   `--i-understand-this-costs-money`. Each prints a worst-case estimate first and runs under a
   ledger cap (`--cap`, default $1).

### Spending limits

The ledger is a local safeguard, not a billing guarantee. It refuses a call when the reserved
and settled amounts in **one ledger file** would exceed `--cap`. Actual spending stays within
the cap only if:

- the price in `configs/models.yaml` is current;
- the local prompt-token estimate (with its safety margin) and the provider's `max_tokens`
  limit hold, so that no call is billed above its reservation;
- every run uses the same ledger file (`KNOTRAIL_LEDGER`); a new file starts from zero.

`KNOTRAIL_GLOBAL_CAP_USD` does not limit paid CLI commands, which always pass `--cap`. Set a
spending limit on the OpenRouter key itself: it is the only bound outside this code.

The CLI does not read `.env` by itself: run paid commands with `uv run --env-file .env`, or
export the variables in your shell.

```sh
# integration check: 2 development items from another seed, so no test item is used.
# Worst case $0.04833 for 86 calls (protocol v2); a fresh ledger file makes --cap the total.
KNOTRAIL_ALLOW_PAID=yes KNOTRAIL_LEDGER=ledger/smoke_2items.sqlite uv run knotrail pilot run --item-seed 1 --items 2 --live --i-understand-this-costs-money --cap 0.05 --out runs/pilot/smoke.sqlite
# full pilot: 120 items, worst case $2.89 at the assumed price
KNOTRAIL_ALLOW_PAID=yes uv run knotrail pilot run --live --i-understand-this-costs-money --cap 3.00 --out runs/pilot/live.sqlite
```

The protocol asks that smoke runs not use test items: the smoke command above generates its
items from another seed. A two-item run is a technical integration check (routing, served
provider, parsing, usage and billed cost against the assumed price), not a scientific result.
Freeze sampling settings after the smoke run and before the full run.

The free metadata check of 2026-12-14 is saved in `results/live/preflight_2026-12-14.json`:
the `google-vertex/global` endpoint lists $0.09 / $0.36 per million prompt / completion
tokens.

The integration check was run once on 2026-12-14
(`results/live/smoke_pilot_2026-12-14.json`): 30 calls, none failed, $0.00230013 billed. Both
anchors were correct, so no same/diverse branch ran and nothing can be concluded about
recurrence.

### Before the full pilot

1. **Reply format.** Of 10 generator replies, 2 were garbled (`{"final{" ...`): one is
   labelled unparseable (which the analysis counts as an error) and one parses as an
   abstention. Change the response format setting and repeat the small check first.
2. **Item difficulty.** The gate needs at least 40 wrong anchors of 120. The check saw 0 wrong
   anchors of 2, which is too few to estimate the rate, but the items may be too easy for this
   model, ending in `insufficient_wrong_anchors`.

## Limitations

- **Pilot v2 can mix up task difficulty and error persistence.** Its persistence contrast E is
  positive whenever items in the same stratum differ in difficulty, even if there is no
  persistent error mode (the simulated difficulty-only world gives E = 0.32). Stratifying by
  task type does not remove item-level difficulty. A positive screen also needs a
  diversification benefit, but hard items that merely benefit from a clearer context could
  produce both. The signature concentration C_F is a descriptive hint, not a test.
- Harness results come from a scripted agent written by the same author as the recovery
  controller, on synthetic data.
- Recovery results are exact only under the assumed model.
- Resume was tested with process kills and injected crashes, not power loss. A model reply in
  flight at a crash can be lost and billed again.
- More in [docs/METHODS_AND_LIMITATIONS.md](docs/METHODS_AND_LIMITATIONS.md).

## Test

```sh
uv run pytest            # 163 tests, network disabled (-m "not slow" skips the 4 slow ones)
                         # the 13 browser tests skip unless Chrome, Edge or Playwright's
                         # Chromium is installed (uv run playwright install chromium)
uv run ruff check src tests && uv run mypy src && uv run lint-imports
```

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components and design decisions
- [docs/METHODS_AND_LIMITATIONS.md](docs/METHODS_AND_LIMITATIONS.md): research methods,
  findings, document conflicts, limitations
- [docs/TEST_REPORT.md](docs/TEST_REPORT.md): what was tested and how
- [docs/IMPLEMENTATION_REPORT.md](docs/IMPLEMENTATION_REPORT.md): what was built in this
  session and what remains
- [docs/research/PILOT_PROTOCOL_V2.md](docs/research/PILOT_PROTOCOL_V2.md): why and how the
  pilot protocol was revised, with simulated operating characteristics
- [docs/research/VERIFIER_COVERAGE.md](docs/research/VERIFIER_COVERAGE.md): verifier coverage
  vs the research package's table

The research proposal and working notes are private and not part of the public repository. The
reference computations the code is checked against are under `docs/research/`.

## License

Apache-2.0. See [LICENSE](LICENSE) and [CITATION.cff](CITATION.cff).
