# KnotRail architecture

KnotRail is a research harness for long-horizon LLM agents. It is small on purpose: one Python
package, SQLite files, no services. This document describes what exists in the repository and
why it is built this way. For what has and has not been verified, see
[TEST_REPORT.md](TEST_REPORT.md) and [IMPLEMENTATION_REPORT.md](IMPLEMENTATION_REPORT.md).

## Layout

```
src/knotrail/
  core/types.py        frozen pydantic records: Table, TaskSpec, Record, Dependency, Verdict
  domains/synthetic.py synthetic financial statements that satisfy accounting identities
  faults/catalog.py    9 silent table faults + tool errors; pure functions, seeded
  store/events.py      append-only SQLite event store (WAL, synchronous=FULL, sha256 hash chain)
  store/state.py       RunState: the projection folded from events; provenance queries
  verifier/rules.py    programmatic verifier R1-R6 (pure functions)
  controller/machine.py recovery controller K: a transition table T1-T12 (pure)
  context/policies.py  context builders: react (R), summary (S), state table (D)
  agent/               JSON action protocol, prompts, harness loop, scripted stand-in agent
  llm/                 LLM request/response types, OpenRouter client, spending ledger, replay
  runner/run.py        RunSpec -> event store; resume; scoring hook
  eval/                ORACLE SIDE: task generator, fault design (C1/C3), scorer, pilot keys
  pilot/               model-facing side of the recurrence pilot (public items, prompts, parsing)
  recovery/            exact finite-budget POMDP testbed for retry/diversify/verify/stop policies
  viz/                 local observation UI (stdlib HTTP server + static JS/SVG)
  cli.py               the `knotrail` command
```

Two import-linter contracts are checked in CI:

1. `core, store, faults, context, verifier, controller, agent, llm, pilot` must not import
   `knotrail.eval` (the oracle, gold answers, answer keys, fault designs).
2. `knotrail.recovery` (pure mathematics) must not import the harness (`store, agent, llm,
   runner`).

## Event sourcing: the log is the checkpoint

Every run writes one SQLite file. The `events` table is append-only; each row stores
`sha256(prev_hash | seq | type | channel | canonical_json(data))`, so any edit breaks
`verify_chain()`. All state the agent sees (state table, open tasks, controller state, notes,
counters) is a projection, `RunState.apply(event)`, folded from the log. There is no separate
checkpoint format and no mutable state table to drift out of sync with the trace.

Events live on two channels:

- `agent`: everything the agent may legitimately know (its own reads, records, verifier
  messages, controller tasks).
- `hidden`: fault injections, oracle expectations, shadow-verifier verdicts, pilot answer
  labels. Context builders read only agent-channel projections; a test asserts hidden data never
  reaches a prompt.

**Turn atomicity.** A turn is committed in two transactions: first the `llm_call` event (so a committed
response is not requested again; one that arrives just before a crash can still be lost), then all the turn's effects ending with `turn_committed`. On resume a
pending `llm_call` without its `turn_committed` is re-processed from the stored response; the
model is not called again. Integration tests crash the store at random event boundaries (12
points × 4 conditions) and check that the resumed trace hash and call count equal an
uninterrupted run's.

## Structural provenance and dependency-aware invalidation

The agent never declares dependencies. The harness derives them from the operations:

- `read` creates an observation `O<n>` (with the document id it came from);
- `metric` names table cells of observations; each recorded fact gets a VALUE edge to its
  observation, and the harness computes the metric from the facts (VALUE edges);
- `select` ranks metric records; the selection has VALUE edges to them, and next-stage records
  get SCOPE edges to the selection that admitted their company.

When a record is declared wrong (verifier reject, or an external alarm):

- **invalidated** = the closure over VALUE edges only (everything whose value was computed
  from it), plus, on an alarm, the closure of the cited source observations;
- **suspended** = everything reachable minus the invalidated set (work that exists only because a
  selection admitted it). If the re-made selection admits the same company again, suspended
  records are reactivated and re-wired instead of recomputed.

Property tests generate random DAGs and check both sets against an independent definition, and
the C1 integration tests compare the harness's invalidated set with the oracle's payload-based
expected set.

## Verifier and controller

`verifier/rules.py` checks a proposed record against only what the agent observed plus a
re-read through the same tool: R1 transcription and re-read, R2 unit/period, R3 accounting
identities, R4 implausible change (warning), R5 latest document version, R6 recomputation and
selection consistency. When V is off, a hidden **shadow verifier** (R1 transcription only)
records what V would have caught, for analysis only.

`controller/machine.py` is a pure function `decide(trigger, state) -> Decision` over the table
T1-T12 (tool error → retry, reject → REREAD → ALT_SOURCE (notes table) → UNAVAILABLE, warnings,
derived-record rejection, alarm → INVALIDATED with a replan task, budget). Infrastructure
retries (2) are shared by every configuration, so K is not credited for plain retrying.

Fairness rules built into the loop: every configuration has the `exclude` operation, so an agent
without K can apply the task's fallback rule itself; the alarm text is the same with and without
K; K adds only invalidation and the replan task.

## LLM access and cost control

`llm/base.py` defines `LLMRequest` (with an `independent` flag and a fingerprint) and
`LLMResponse` (with `kind`: scripted, simulated, replay or live). Every stored call carries its
kind, and analyses refuse to mix kinds.

`llm/openrouter.py`:
- provider pin `{"only": [...], "allow_fallbacks": false, "require_parameters": true}`;
- `usage: {include: true}`; reasoning tokens parsed separately; the served provider is checked
  against an allow-list on every response;
- no response cache;
- paid calls only if the caller passes `allow_paid=True` **and** `KNOTRAIL_ALLOW_PAID=yes`;
- every attempt first reserves its worst case (prompt estimate × 1.25 + max completion tokens
  at the configured price) in `llm/ledger.py`, a SQLite ledger using `BEGIN IMMEDIATE`, so
  concurrent processes cannot overspend the cap. Failed attempts that may have been billed keep
  their reservation.

Prices in `configs/models.yaml` are marked `price_verified: true`: billed cost matched them in
the two-item integration check. `knotrail live preflight
--fetch-metadata` makes a free metadata request to compare the listing.

`llm/replay.py` returns recorded responses only for byte-identical requests at the same
position and labels them `replay`. Replay is regression evidence, never an independent sample.

## The recurrence pilot (eval/pilot + pilot)

Implements `docs/research/hesaplamalar/pilot_protocol.json`:

- `eval/pilot/items.py`: 120 items (row selection, period/unit, multi-step ratio selection)
  from the synthetic domain; answer keys (`PilotKey`, with a random canary) are oracle-only.
- `pilot/prompts.py`: public items, the anchor/fresh prompt, the `same` branch (failed candidate +
  generic rejection), the `diverse` branch (a fixed alternative rendering and method + the same
  candidate and rejection), the verifier prompt, strict parsers.
- `eval/pilot/signature.py`: frozen error signatures (`sig-v1`): which cell, period, sign and
  scale reproduce a wrong answer; which company or ratio variant a wrong selection used.
- `eval/pilot/runner.py`: anchors first, then oracle-gated branches in a seeded shuffled order;
  two verifier queries per candidate; every call independent; resumable from its event store.
- `eval/pilot/analysis.py`: the protocol's paired one-sided tests, t and bootstrap intervals,
  missing-data bounds, gate verdict, verifier false acceptance and within-candidate correlation.
- `eval/pilot/simulate.py`: a simulated model with known parameters to validate the pipeline.

## Recovery-policy testbed (recovery/)

A finite-budget POMDP (`pomdp.py`) with exact Bellman recursion over reachable beliefs and exact
policy evaluation by enumerating observation branches; parametrised models (`models.py`) with
latent persistence z, verifier blindness v and two extensions (verdict locking σ, z-v coupling);
policies (`policies.py`); EM estimation from randomised calibration episodes
(`estimation.py`); experiments E1-E4 (`experiments.py`). See
[METHODS_AND_LIMITATIONS.md](METHODS_AND_LIMITATIONS.md).

## Observation UI (viz/)

`knotrail ui` (`server.py`, stdlib `ThreadingHTTPServer`, 127.0.0.1) serves `viz/static`
(plain ES modules, CSS and SVG; no build step, no third-party front-end code) and a JSON API:

| Endpoint | Source |
|---|---|
| `GET /api/meta` | configurations, conditions, fault types, evidence kinds, transition table |
| `GET /api/overview` | run counts by evidence kind and origin, findings read from `results/`, a showcase run |
| `GET /api/runs`, `/api/run?path=` | event stores under `runs/` (all events, spec, manifest, score, hash-chain check) |
| `GET /api/compare`, `/api/experiments` | bench comparisons, pilot runs, result files with their kinds |
| `GET /api/research` | controller transitions fired across recorded runs, recovery E1-E4 |
| `POST /api/demo` | one scripted run → `runs/demo/` |
| `POST /api/playground/run` | one task + one fault under several configurations → `runs/playground/<batch>/` (`playground.py`) |
| `POST /api/playground/policy` | exact policy outcomes and the full decision tree (`recovery/explain.py`) |
| `POST /api/replay` | replays a run from its log → `runs/replay/` and reports whether the outcome is identical |

Runs written by the UI (demo, playground, replay) are listed and inspectable but excluded from
every comparison. `recovery/explain.py` enumerates the same branches as `pomdp.evaluate`, and a
unit test checks that its totals equal `evaluate` exactly. The front end derives rail maps,
timelines and counts from recorded events; the only numbers it does not read from a file or an
event store are the exact policy-lab values, which come from the solver above and are labelled
EXACT. Static paths are confined to `viz/static`; run paths to the runs directory.

## Decisions that differ from the first plan (a private planning document)

| Plan | Now | Why |
|---|---|---|
| LLM response cache for resume | no cache; resume reuses the response stored in the log | independent repeats must never be served from a cache (pilot protocol); the log already holds every paid response |
| typer + rich CLI | argparse | fewer dependencies; the CLI is thin |
| tiktoken for budgets | a conservative character estimator (3.2 chars/token) + provider usage logging | no tokenizer download; estimate error is measured on live calls, not assumed |
| polars / pyarrow / statsmodels | numpy + scipy only | nothing needed them yet |
| KAP domain pack | not implemented; synthetic domain only | data access was the main schedule risk and the mission forbids depending on KAP |
| subagents (A), C4 arms, ActionProtocol with native tool calls | not implemented | priority order of the mission; JSON actions only |
| UI as a later static report | local research UI with five workspaces, a recovery playground and browser tests | requested in the mission (E) and in the UI redesign |
