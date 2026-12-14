# Verifier coverage: KnotRail code vs the final research package

`uv run knotrail coverage` → [`results/verifier_coverage/`](../../results/verifier_coverage/)
(`coverage.json`, `coverage_table.md`). The code is `src/knotrail/eval/coverage.py`, and its
properties are tested in `tests/unit/test_coverage.py`. The reference is
`docs/research/nihai_paket/sim/fault_catalog_check.py` and its `fault_catalog_results.json`
(seed 7, 20,000 samples per kind).

Both are **offline simulations over synthetic tables**: no LLM and no real KAP filings.

## How the KnotRail numbers are produced

- 10 synthetic universes (seeds 20261214–20261223), 300 companies.
- For every fault type, every row where the type is defined is corrupted once in the 2025
  column. Magnitudes are random: ×1000 or ÷1000 for scale, ±2–15 % for deviation and for
  persistent faults.
- The agent is assumed to copy the corrupted cell faithfully. The fact record is checked
  with `knotrail.verifier.rules.check`.
- R1's re-read returns the clean table when the fault fires on the first read only. It
  returns the corrupted table when the fault fires on every read.
- **harmful** means the recorded value differs from the truth by more than 0.5, or the unit
  label is wrong.
- **any flag** means a reject or an R4 warning.

## Results

In the R1–R5 columns, R1–R3 and R5 count a failed rule and R4 counts a warning.

| variant | n | R1 | R2 | R3 | R4 | R5 | reject | any flag | harmful | harmful, not flagged | reference: caught | reference: harmful, not caught |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| clean (false alarm) | 10769 | 0 | 0 | 0 | 0.028 | 0 | 0 | 0.028 | 0 | 0 | 0.061 (false alarm) | – |
| scale | 10769 | 1 | 0 | 1 | 1.000 | 0 | 1 | 1 | 1 | 0 | 1.000 | 0 |
| unit_label | 10769 | 1 | 1 | 0 | 0.028 | 0 | 1 | 1 | 1 | 0 | 1.000 | 0 |
| period_shift | 10769 | 1 | 0 | 1 | 0 | 0 | 1 | 1 | 1 | 0 | 1.000 | 0 |
| sign | 10769 | 1 | 0 | 1 | 0.993 | 0 | 1 | 1 | 1 | 0 | 1.000 | 0 |
| plausible_deviation | 10769 | 1 | 0 | 1 | 0.029 | 0 | 1 | 1 | 1 | 0 | 1.000 | 0 |
| similar_label (first read) | 3600 | 1 | 0 | 1 | 0.199 | 0 | 1 | 1 | 1 | 0 | 0.276 | 0.713 |
| similar_label (every read) | 3600 | 0 | 0 | 1 | 0.199 | 0 | 1 | 1 | 1 | 0 | 0.276 | 0.713 |
| sibling_shift (first read) | 2400 | 1 | 0 | 0.125 | 0.004 | 0 | 1 | 1 | 1 | 0 | 0.096 | 0.904 |
| sibling_shift (every read) | 2400 | 0 | 0 | 0.125 | 0.003 | 0 | 0.125 | 0.128 | 1 | **0.872** | 0.096 | 0.904 |
| stale_restatement | 622 | 0 | 0 | 0 | 0.116 | 1 | 1 | 1 | 0.550 | 0 | 1.000 | 0 |
| persistent_silent (totals not adjusted) | 10769 | 0 | 0 | 1 | 0.029 | 0 | 1 | 1 | 1 | 0 | 0.366 | 0.620 |
| persistent_silent (identity-preserving) | 10769 | 0 | 0 | 0 | 0.030 | 0 | 0 | 0.030 | 0.944 | **0.915** | 0.366 | 0.620 |

## Where the two agree

- **Full catch.** Both catch every scale, unit-label, period-shift, sign, plausible-deviation
  and stale-filing fault. Which rule fires differs; see below.
- **Persistent faults that keep the totals consistent are a blind spot for both.** In
  KnotRail, 87 % of persistent sibling shifts and 92 % of identity-preserving persistent
  faults are harmful and not flagged. The reference reports 90 % (sibling shift) and 62 %
  (persistent tool fault) harmful and not caught.

## Where they differ, and why

1. **Unit of verification.** The reference checks a set of 14 records at once: any flag on
   any record counts. KnotRail checks the single corrupted fact. Its counts are per record.
2. **R3 is stronger in KnotRail, but only because of the synthetic data.** Every row of
   KnotRail's synthetic statements takes part in an exact accounting identity, so changing one
   cell breaks an identity (R3 = 1 for scale, sign, deviation, period shift). The reference
   checks one balance-sheet identity plus inequality bounds on a subset of items (R3 0.33–0.60).
   Real filings round, omit lines and use "other" rows. **The 100 % R3 rates are a property of
   the synthetic domain, not an estimate for KAP data.** Coverage must be measured again on
   frozen KAP tables.
3. **R1 re-reads the source through the same tool.** In the reference, R1 compares against
   the true source unless the record is from a stale filing or a persistently wrong tool, or
   is derived from note rows. In KnotRail, R1 fires only when the re-read differs, so for
   first-read faults it catches everything. For every-read faults it catches nothing
   (R1 = 0 in all every-read rows).
4. **Similar label.** In the reference the agent also *cites* the wrong row, so value and
   citation agree, R1 is silent and only R3/R4 can help (27.6 % caught). KnotRail injects the
   similar row's value into the requested row, which breaks an identity. A wrong citation is
   not simulated here, so KnotRail's 100 % is an upper bound for this fault family, not
   comparable evidence.
5. **Sibling shift.** In the reference the record is derived (summed from note rows), so R1
   does not apply. The every-read variant is the closer analogue, and there the two agree.
   KnotRail flags 12.8 %, the reference catches 9.6 %. KnotRail's R3 fires on the 12.5 % of
   samples where the two siblings are not inside one identity (`opex` → `finance_net`).
6. **Persistent tool fault.** The reference adjusts the value but not the totals. That sits
   between KnotRail's two variants: totals not adjusted (R3 catches everything) and totals
   recomputed (nothing catches it).
7. **False alarms.** R4 warns on 2.8 % of clean facts, against 6.1 % in the reference. The two
   models generate year-on-year changes differently (the reference has explicit jumps) and
   use different thresholds (KnotRail: a factor above 3 or below 1/3, or a sign change).

## Consequences for the experiments

- The harness's synthetic domain is easier for the verifier than real data. Any scripted or
  live result on synthetic tasks overstates detection for the fault types in point 2.
- The implicit C3 condition (`eval/oracle.py`, `preserve_identities=False`) is caught by R3
  every time on synthetic tables. That fits its purpose: C3 tests recovery from a fault that
  is detected but recurs on every re-read, not detection. On real data, though, detection
  would be less certain. The identity-preserving variant is undetectable by R1–R5. It is a
  different question (silent persistent faults) and is not part of C3.
- The reference table is the more conservative number for planning, for similar label,
  sibling shift and persistent faults.
