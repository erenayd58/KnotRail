"""Verifier rules on clean data and on every catalogue fault type."""

from __future__ import annotations

import pytest

from knotrail.core.types import Dependency, EdgeKind, Record, RecordKind, RuleOutcome, Table
from knotrail.domains.synthetic import Universe
from knotrail.eval.taskgen import generate_family
from knotrail.faults.catalog import FaultType, TableFault, apply_table_fault
from knotrail.verifier.rules import VerifierContext, check


def _ctx(
    universe: Universe,
    observed: dict[str, Table],
    reread: Table | None,
    records: dict[str, Record] | None = None,
) -> VerifierContext:
    task = generate_family(universe, 0, 3, seed=7).deep
    return VerifierContext(
        task=task,
        observed=observed.__getitem__,
        reread=(lambda c, s: reread),
        latest_document=universe.latest_document_id,
        record=(records or {}).__getitem__,
    )


def _fact(table: Table, row: str, value: float | None = None, period: str = "2025") -> Record:
    return Record(
        record_id="R1",
        kind=RecordKind.FACT,
        key="S1/C01/x/a",
        value=table.value(row, period) if value is None else value,
        deps=(Dependency(parent="O1", kind=EdgeKind.VALUE),),
        payload={"obs": "O1", "row": row, "period": period, "statement": table.statement},
    )


def test_clean_facts_are_accepted_or_warned_never_rejected(universe: Universe) -> None:
    rejected = warned = total = 0
    for c in universe.companies:
        for st in ("BS", "IS"):
            t = universe.table(c, st)
            for row in t.rows:
                v = check(_fact(t, row), _ctx(universe, {"O1": t}, t))
                total += 1
                rejected += v.decision == "reject"
                warned += v.decision == "warn"
    assert rejected == 0
    assert warned / total < 0.08  # R4 false alarms on large genuine changes (measured ~3.5 %)


@pytest.mark.parametrize(
    ("ft", "row", "statement", "persistent", "expected_rules"),
    [
        (FaultType.SCALE, "revenue", "IS", False, {"R1", "R3"}),
        (FaultType.UNIT_LABEL, "revenue", "IS", False, {"R1", "R2"}),
        (FaultType.PERIOD_SHIFT, "revenue", "IS", False, {"R1", "R3"}),
        (FaultType.SIGN, "cost_of_sales", "IS", False, {"R1", "R3"}),
        (FaultType.PLAUSIBLE_DEVIATION, "revenue", "IS", False, {"R1", "R3"}),
        (FaultType.SIMILAR_LABEL, "net_profit_parent", "IS", False, {"R1", "R3"}),
        (FaultType.SIBLING_SHIFT, "receivables", "BS", False, {"R1"}),
        (FaultType.PERSISTENT_SILENT, "revenue", "IS", True, {"R3"}),
    ],
)
def test_first_read_faults_are_caught_by_the_expected_rules(
    universe: Universe,
    ft: FaultType,
    row: str,
    statement: str,
    persistent: bool,
    expected_rules: set[str],
) -> None:
    clean = universe.table("C03", statement)
    fault = TableFault(
        fault_id="f",
        fault_type=ft,
        company="C03",
        statement=statement,
        row=row,
        persistence="every_read" if persistent else "first_read",
    )
    bad = apply_table_fault(clean, fault)
    reread = bad if persistent else clean
    v = check(_fact(bad, row), _ctx(universe, {"O1": bad}, reread))
    assert v.decision == "reject"
    assert set(v.failed_rules) == expected_rules


def test_identity_preserving_persistent_fault_is_a_blind_spot(universe: Universe) -> None:
    clean = universe.table("C04", "IS")
    bad = apply_table_fault(
        clean,
        TableFault(
            fault_id="f",
            fault_type=FaultType.PERSISTENT_SILENT,
            company="C04",
            statement="IS",
            row="revenue",
            persistence="every_read",
            preserve_identities=True,
            magnitude=0.1,
        ),
    )
    v = check(_fact(bad, "revenue"), _ctx(universe, {"O1": bad}, bad))
    assert v.decision in ("accept", "warn")  # the verifier cannot see it: documented blind spot


def test_stale_filing_is_rejected_by_r5(universe: Universe) -> None:
    company = next(iter(universe.stale_is))
    stale = universe.table(company, "IS", stale=True)
    v = check(_fact(stale, "revenue"), _ctx(universe, {"O1": stale}, stale))
    assert v.failed_rules == ("R5",)


def test_transcription_error_is_caught_by_r1(universe: Universe) -> None:
    t = universe.table("C05", "BS")
    v = check(
        _fact(t, "current_assets", value=t.value("current_assets", "2025") * 10),
        _ctx(universe, {"O1": t}, t),
    )
    assert v.rules["R1"] is RuleOutcome.FAIL


def test_r6_recomputes_metrics_and_selections(universe: Universe) -> None:
    t = universe.table("C05", "BS")
    fa = _fact(t, "current_assets").model_copy(update={"record_id": "R1"})
    fb = _fact(t, "current_liabilities").model_copy(update={"record_id": "R2"})
    m = Record(
        record_id="R3",
        kind=RecordKind.METRIC,
        company="C05",
        key="S1/C05/current_ratio",
        value=fa.value / fb.value,  # type: ignore[operator]
        payload={"metric": "current_ratio", "inputs": {"a": "R1", "b": "R2"}},
    )
    recs = {"R1": fa, "R2": fb, "R3": m}
    assert check(m, _ctx(universe, {"O1": t}, t, recs)).decision == "accept"
    wrong = m.model_copy(update={"value": 1.0})
    assert check(wrong, _ctx(universe, {"O1": t}, t, recs)).failed_rules == ("R6",)
    m2 = m.model_copy(update={"record_id": "R4", "company": "C06", "value": 0.5})
    recs["R4"] = m2
    sel = Record(
        record_id="R5",
        kind=RecordKind.SELECTION,
        key="S1/selection",
        payload={"companies": ["C05"], "keep": 1, "basis": ["R3", "R4"]},
    )
    better = "C05" if (m.value or 0) > 0.5 else "C06"
    ok = sel.model_copy(update={"payload": {**sel.payload, "companies": [better]}})
    assert check(ok, _ctx(universe, {}, None, recs)).decision == "accept"
    worse = "C06" if better == "C05" else "C05"
    bad = sel.model_copy(update={"payload": {**sel.payload, "companies": [worse]}})
    assert check(bad, _ctx(universe, {}, None, recs)).failed_rules == ("R6",)
