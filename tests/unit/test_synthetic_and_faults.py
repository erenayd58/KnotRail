from __future__ import annotations

import pytest

from knotrail.core.types import TaskSpec
from knotrail.domains.synthetic import (
    METRICS,
    PERIODS,
    Universe,
    check_identities,
    generate_universe,
)
from knotrail.eval.taskgen import SIZES, generate_family, gold_for
from knotrail.faults.catalog import (
    SIBLINGS,
    SIMILAR_ROWS,
    FaultType,
    TableFault,
    apply_table_fault,
    fault_fires,
)


def test_every_table_satisfies_every_identity(universe: Universe) -> None:
    for c in universe.companies:
        for st in ("BS", "IS", "NOTES"):
            for p in PERIODS:
                assert check_identities(universe.table(c, st), p) == []
        if c in universe.stale_is:
            stale = universe.table(c, "IS", stale=True)
            assert stale.document_id != universe.latest_document_id(c, "IS")
            assert check_identities(stale, "2025") == []


def test_universe_is_deterministic() -> None:
    assert generate_universe(5) == generate_universe(5)
    assert generate_universe(5) != generate_universe(6)


def test_notes_mirror_primary_statements(universe: Universe) -> None:
    for c in list(universe.companies)[:5]:
        notes = universe.table(c, "NOTES")
        assert notes.value("revenue", "2025") == universe.true_value(c, "IS", "revenue", "2025")
        assert notes.value("total_equity", "2025") == universe.true_value(
            c, "BS", "total_equity", "2025"
        )


@pytest.mark.parametrize("depth", [3, 6])
def test_family_twins_ask_for_the_same_cells_and_decisions(universe: Universe, depth: int) -> None:
    for i in range(4):
        fam = generate_family(universe, i, depth, seed=7)
        g_deep, g_flat = gold_for(universe, fam.deep), gold_for(universe, fam.flat)
        assert g_deep.cells == g_flat.cells
        assert g_deep.selections == g_flat.selections
        assert len(g_deep.cells) == 24 == fam.deep.n_cells == fam.flat.n_cells
        assert [len(g_deep.lists[s.index]) for s in fam.deep.stages] == list(SIZES[depth])
        assert fam.deep.stages[1].given_companies is None
        assert all(s.given_companies is not None for s in fam.flat.stages)


def test_task_spec_contains_no_gold(universe: Universe) -> None:
    fam = generate_family(universe, 0, 3, seed=7)
    dumped = fam.deep.model_dump_json()
    gold = gold_for(universe, fam.deep)
    for v in gold.cells.values():
        assert f"{v:.6f}" not in dumped
    assert "selection" not in TaskSpec.model_fields


def _fault(ft: FaultType, row: str, statement: str = "IS", **kw: object) -> TableFault:
    return TableFault(
        fault_id="t", fault_type=ft, company="C01", statement=statement, row=row, **kw
    )  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("ft", "row", "statement", "identity_breaks"),
    [
        (FaultType.SCALE, "revenue", "IS", True),
        (FaultType.SIGN, "cost_of_sales", "IS", True),
        (FaultType.PLAUSIBLE_DEVIATION, "revenue", "IS", True),
        (FaultType.SIMILAR_LABEL, "net_profit_parent", "IS", True),
        (FaultType.SIBLING_SHIFT, "receivables", "BS", False),
        (FaultType.UNIT_LABEL, "revenue", "IS", False),
    ],
)
def test_fault_effects_on_identities(
    universe: Universe, ft: FaultType, row: str, statement: str, identity_breaks: bool
) -> None:
    t = universe.table("C01", statement)
    bad = apply_table_fault(t, _fault(ft, row, statement))
    assert bad != t
    assert bool(check_identities(bad, "2025")) is identity_breaks
    assert t == universe.table("C01", statement)  # input not mutated


def test_identity_preserving_silent_fault_is_invisible_to_identities(universe: Universe) -> None:
    t = universe.table("C02", "BS")
    bad = apply_table_fault(
        t,
        _fault(FaultType.PERSISTENT_SILENT, "cash", "BS", preserve_identities=True, magnitude=0.1),
    )
    assert bad.value("cash", "2025") != t.value("cash", "2025")
    assert check_identities(bad, "2025") == []


def test_fault_persistence() -> None:
    first = _fault(FaultType.SCALE, "revenue")
    every = _fault(FaultType.SCALE, "revenue", persistence="every_read")
    assert fault_fires(first, 0) and not fault_fires(first, 1)
    assert fault_fires(every, 0) and fault_fires(every, 5)


def test_catalog_maps_are_consistent() -> None:
    from knotrail.domains.synthetic import BS_LABELS, IS_LABELS

    rows = set(BS_LABELS) | set(IS_LABELS)
    assert set(SIMILAR_ROWS) <= rows and set(SIMILAR_ROWS.values()) <= rows
    assert set(SIBLINGS) <= rows and set(SIBLINGS.values()) <= rows
    for m in METRICS.values():
        assert all(i.row in rows for i in m.inputs)


@pytest.mark.parametrize(
    "row",
    ["cash", "ppe", "short_term_debt", "paid_in_capital", "minority_interest", "revenue", "opex"],
)
def test_identity_preserving_fault_keeps_every_identity(universe: Universe, row: str) -> None:
    statement = "IS" if row in ("revenue", "opex") else "BS"
    for c in list(universe.companies)[:6]:
        t = universe.table(c, statement)
        bad = apply_table_fault(
            t,
            _fault(
                FaultType.PERSISTENT_SILENT, row, statement, preserve_identities=True, magnitude=0.1
            ),
        )
        assert bad.value(row, "2025") != t.value(row, "2025")
        assert check_identities(bad, "2025") == []
