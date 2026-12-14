"""Programmatic verifier: rules R1-R6 as pure functions over agent-observable data.

The verifier sees exactly what the agent could see: tables returned by the read tool (after
fault injection), the snapshot manifest's latest document ids, and the task specification.
It never sees gold values; ``knotrail.eval`` is unreachable from here (import-linter
contract). It only *detects*; deciding what to do is the recovery controller's job.

R1 re-read the cited cell        R2 period and unit labels        R3 accounting identities
R4 change bounds (warn only)     R5 latest document version       R6 recompute from inputs
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from knotrail.core.types import Record, RecordKind, RuleOutcome, TaskSpec, Verdict
from knotrail.domains.synthetic import compute_metric, identity_rows

TOL = 0.5  # values are integers in thousand TRY; anything beyond rounding is a mismatch
HARD_RULES = ("R1", "R2", "R3", "R5", "R6")


@dataclass
class VerifierContext:
    task: TaskSpec
    observed: Callable[[str], object]  # obs_id -> Table
    reread: Callable[[str, str], object | None] | None  # (company, statement) -> Table | None
    latest_document: Callable[[str, str], str]
    record: Callable[[str], Record]


def check_fact(rec: Record, ctx: VerifierContext) -> Verdict:
    from knotrail.core.types import Table

    p = rec.payload
    table = ctx.observed(p["obs"])
    assert isinstance(table, Table)
    row, period, value = p["row"], p["period"], rec.value
    rules: dict[str, RuleOutcome] = {}
    reasons: list[str] = []

    # R1: the transcribed value must equal the cited cell, both in the table the agent saw
    # and in a fresh re-read through the tool (which catches faults on the first read only)
    cited = table.rows.get(row, {}).get(period)
    if cited is None or value is None or abs(cited - value) > TOL:
        rules["R1"] = RuleOutcome.FAIL
        reasons.append(f"R1: recorded value {value} does not match the cited cell {row}[{period}]")
    elif ctx.reread is None:
        rules["R1"] = RuleOutcome.SKIP
    else:
        fresh = ctx.reread(table.company, table.statement)
        if not isinstance(fresh, Table) or row not in fresh.rows:
            rules["R1"] = RuleOutcome.SKIP
        elif value is None or abs(fresh.rows[row][period] - value) > TOL:
            rules["R1"] = RuleOutcome.FAIL
            reasons.append(
                f"R1: re-read of {row}[{period}] gives {fresh.rows[row][period]:.0f}, "
                f"recorded {value}"
            )
        else:
            rules["R1"] = RuleOutcome.OK

    # R2: unit label of the source table and period label of the cited column
    if table.unit != ctx.task.unit:
        rules["R2"] = RuleOutcome.FAIL
        reasons.append(f"R2: source unit is '{table.unit}', task requires '{ctx.task.unit}'")
    elif period not in (ctx.task.period, ctx.task.prior_period) or period not in table.periods:
        rules["R2"] = RuleOutcome.FAIL
        reasons.append(f"R2: period '{period}' is not a reporting period of this task")
    else:
        rules["R2"] = RuleOutcome.OK

    # R3: identities that involve the cited row must hold in the observed table
    if row not in table.rows:
        rules["R3"] = RuleOutcome.FAIL
        reasons.append(f"R3: row '{row}' does not exist in {table.statement}")
    else:
        broken = []
        for total, parts in identity_rows(table.statement, row):
            if total not in table.rows or any(q not in table.rows for _, q in parts):
                continue
            rhs = sum(s * table.rows[q][period] for s, q in parts)
            if abs(table.rows[total][period] - rhs) > TOL:
                broken.append(total)
        rules["R3"] = RuleOutcome.FAIL if broken else RuleOutcome.OK
        if broken:
            reasons.append(f"R3: identity check failed around {row} ({', '.join(broken)})")

    # R4: implausible change against the comparative period -> warning, triggers a re-read
    if row in table.rows and len(table.periods) > 1 and value is not None:
        other = next(q for q in table.periods if q != period)
        prev = table.rows[row][other]
        if prev != 0 and value != 0:
            ratio = value / prev
            rules["R4"] = (
                RuleOutcome.WARN if (ratio <= 0 or ratio > 3.0 or ratio < 1 / 3) else RuleOutcome.OK
            )
            if rules["R4"] is RuleOutcome.WARN:
                reasons.append(f"R4: {row} changes by a factor of {ratio:.2f} between periods")
        else:
            rules["R4"] = RuleOutcome.SKIP
    else:
        rules["R4"] = RuleOutcome.SKIP

    # R5: the source must be the latest filing in the snapshot manifest
    latest = ctx.latest_document(table.company, table.statement)
    rules["R5"] = RuleOutcome.OK if table.document_id == latest else RuleOutcome.FAIL
    if rules["R5"] is RuleOutcome.FAIL:
        reasons.append(f"R5: source document {table.document_id} is superseded by {latest}")

    rules["R6"] = RuleOutcome.SKIP
    return _decide(rec.record_id, rules, reasons)


def check_metric(rec: Record, ctx: VerifierContext) -> Verdict:
    inputs: dict[str, float] = {}
    rules: dict[str, RuleOutcome] = {r: RuleOutcome.SKIP for r in ("R1", "R2", "R3", "R4", "R5")}
    reasons: list[str] = []
    for slot, fid in rec.payload["inputs"].items():
        fact = ctx.record(fid)
        if fact.value is None:
            reasons.append(f"R6: input {slot} has no value")
            continue
        inputs[slot] = fact.value
    try:
        recomputed = compute_metric(rec.payload["metric"], inputs)
        ok = rec.value is not None and abs(recomputed - rec.value) <= 1e-9 * max(
            1.0, abs(recomputed)
        )
    except (ValueError, ZeroDivisionError):
        ok = False
    rules["R6"] = RuleOutcome.OK if ok else RuleOutcome.FAIL
    if not ok:
        reasons.append("R6: metric does not recompute from its recorded inputs")
    return _decide(rec.record_id, rules, reasons)


def check_selection(rec: Record, ctx: VerifierContext) -> Verdict:
    """R6 for decisions: the selection must follow the agent's own recorded values."""
    rules: dict[str, RuleOutcome] = {r: RuleOutcome.SKIP for r in ("R1", "R2", "R3", "R4", "R5")}
    values = {ctx.record(m).company: ctx.record(m).value for m in rec.payload["basis"]}
    keep = rec.payload["keep"]
    ranked = sorted(
        (c for c, v in values.items() if v is not None), key=lambda c: (-float(values[c] or 0.0), c)
    )
    expected = set(ranked[:keep])
    ok = set(rec.payload["companies"]) == expected and len(values) >= keep
    rules["R6"] = RuleOutcome.OK if ok else RuleOutcome.FAIL
    reasons = [] if ok else [f"R6: selection does not match the top {keep} of the recorded values"]
    return _decide(rec.record_id, rules, reasons)


def check(rec: Record, ctx: VerifierContext) -> Verdict:
    if rec.kind is RecordKind.FACT:
        return check_fact(rec, ctx)
    if rec.kind is RecordKind.METRIC:
        return check_metric(rec, ctx)
    if rec.kind is RecordKind.SELECTION:
        return check_selection(rec, ctx)
    raise ValueError(rec.kind)


def _decide(rid: str, rules: dict[str, RuleOutcome], reasons: list[str]) -> Verdict:
    decision: Literal["accept", "reject", "warn"]
    if any(rules.get(r) is RuleOutcome.FAIL for r in HARD_RULES):
        decision = "reject"
    elif rules.get("R4") is RuleOutcome.WARN:
        decision = "warn"
    else:
        decision = "accept"
    return Verdict(
        record_id=rid,
        rules=rules,
        decision=decision,
        reasons=tuple(reasons),
    )
