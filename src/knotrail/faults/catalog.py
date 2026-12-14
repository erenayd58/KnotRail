"""Controlled fault injection at the tool layer.

A fault plan is data (pydantic). The injector sits between the read tool and the snapshot,
so the agent *and* the verifier see the corrupted table, exactly as in the research design.
Which faults fired is written to a hidden event stream that only the scorer and the trace
viewer read; it never enters an agent context.

Fault types follow the nine-type catalogue of the v5 proposal (Table 3). Tool error codes
(transient or persistent) are modelled separately as ``ToolErrorFault``.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from knotrail.core.types import Frozen, Table


class FaultType(StrEnum):
    SCALE = "scale"  # x1000 or /1000 on one cell
    UNIT_LABEL = "unit_label"  # whole table presented in TRY instead of thousand TRY
    PERIOD_SHIFT = "period_shift"  # current-period column carries the comparative values
    SIGN = "sign"  # sign of one cell flipped (parenthesised expense)
    PLAUSIBLE_DEVIATION = "plausible_deviation"  # one cell off by 2-15 percent
    SIMILAR_LABEL = "similar_label"  # cell carries the value of a similarly labelled row
    SIBLING_SHIFT = "sibling_shift"  # amount moved between sibling components; totals intact
    STALE_RESTATEMENT = "stale_restatement"  # superseded filing version served
    PERSISTENT_SILENT = "persistent_silent"  # same wrong value on every read


SIMILAR_ROWS: dict[str, str] = {
    "net_profit_parent": "net_profit",
    "net_profit": "net_profit_parent",
    "gross_profit": "operating_profit",
    "operating_profit": "gross_profit",
    "equity_parent": "total_equity",
    "total_equity": "equity_parent",
    "current_liabilities": "total_liabilities",
    "short_term_debt": "long_term_debt",
    "long_term_debt": "short_term_debt",
    "revenue": "gross_profit",
    "current_assets": "noncurrent_assets",
    "total_assets": "current_assets",
}

SIBLINGS: dict[str, str] = {
    "cash": "receivables",
    "receivables": "inventory",
    "inventory": "receivables",
    "short_term_debt": "trade_payables",
    "trade_payables": "short_term_debt",
    "long_term_debt": "other_noncurrent_liabilities",
    "ppe": "intangibles",
    "opex": "finance_net",
}


class TableFault(Frozen):
    fault_id: str
    fault_type: FaultType
    company: str
    statement: str
    row: str | None = None
    period: str = "2025"
    persistence: Literal["first_read", "every_read"] = "first_read"
    magnitude: float = 0.08  # deviation for PLAUSIBLE_DEVIATION / PERSISTENT_SILENT
    scale_factor: float = 1000.0
    preserve_identities: bool = False  # PERSISTENT_SILENT: propagate into totals


class ToolErrorFault(Frozen):
    fault_id: str
    company: str
    statement: str
    code: Literal["timeout", "429", "500"] = "500"
    failures: int = 1  # number of consecutive failing reads; large = persistent


class FaultPlan(Frozen):
    table_faults: tuple[TableFault, ...] = ()
    tool_errors: tuple[ToolErrorFault, ...] = ()


# Leaf row (and sign) through which a change of ``row`` by +delta is expressed while every
# total is recomputed from its components (so all identities keep holding).
LEAF_FOR: dict[str, tuple[str, int]] = {
    "current_assets": ("cash", 1),
    "noncurrent_assets": ("ppe", 1),
    "total_assets": ("cash", 1),
    "current_liabilities": ("trade_payables", 1),
    "noncurrent_liabilities": ("other_noncurrent_liabilities", 1),
    "total_liabilities": ("other_current_liabilities", 1),
    "retained_earnings": ("reserves", -1),
    "equity_parent": ("paid_in_capital", 1),
    "total_equity": ("paid_in_capital", 1),
    "total_liabilities_and_equity": ("cash", 1),
    "gross_profit": ("cost_of_sales", 1),
    "operating_profit": ("opex", 1),
    "profit_before_tax": ("finance_net", 1),
    "net_profit": ("tax_expense", 1),
    "net_profit_parent": ("net_profit_minority", -1),
}


def _consistent_shift(
    rows: dict[str, dict[str, float]], statement: str, row: str, period: str, delta: float
) -> None:
    """Shift ``row`` by ``delta`` and recompute every total: a silent, identity-preserving error.

    Totals are recomputed from leaves (retained earnings balance the sheet), so the error is
    invisible to any identity check within the statement. Values of other rows may change too
    (the totals that contain the shifted row), as they would in a consistently wrong filing.
    """
    from knotrail.domains.synthetic import recompute_totals

    leaf, sign = LEAF_FOR.get(row, (row, 1))
    cur = {r: v[period] for r, v in rows.items()}
    bs = cur if statement == "BS" else None
    is_ = cur if statement == "IS" else None
    cur[leaf] += sign * delta
    if bs is not None:
        recompute_totals(
            bs,
            {
                k: 0.0
                for k in (
                    "revenue",
                    "cost_of_sales",
                    "opex",
                    "finance_net",
                    "tax_expense",
                    "net_profit_minority",
                )
            },
        )
    elif is_ is not None:
        recompute_totals(
            {
                k: 0.0
                for k in (
                    "cash",
                    "receivables",
                    "inventory",
                    "other_current_assets",
                    "ppe",
                    "intangibles",
                    "other_noncurrent_assets",
                    "short_term_debt",
                    "trade_payables",
                    "other_current_liabilities",
                    "long_term_debt",
                    "other_noncurrent_liabilities",
                    "paid_in_capital",
                    "reserves",
                    "minority_interest",
                )
            },
            is_,
        )
    for r in rows:
        rows[r][period] = cur[r]


def apply_table_fault(table: Table, fault: TableFault, stale_table: Table | None = None) -> Table:
    """Return the corrupted table. Pure function; never mutates its input."""
    rows = {k: dict(v) for k, v in table.rows.items()}
    unit, doc = table.unit, table.document_id
    row, period = fault.row, fault.period
    ft = fault.fault_type
    if ft is FaultType.UNIT_LABEL:
        rows = {k: {p: v * 1000.0 for p, v in pv.items()} for k, pv in rows.items()}
        unit = "TRY"
    elif ft is FaultType.PERIOD_SHIFT:
        assert row is not None
        other = next(p for p in table.periods if p != period)
        rows[row][period] = table.rows[row][other]
    elif ft is FaultType.STALE_RESTATEMENT:
        if stale_table is not None:
            return stale_table
        return table
    else:
        assert row is not None, f"{ft} needs a row"
        v = table.rows[row][period]
        if ft is FaultType.SCALE:
            rows[row][period] = v * fault.scale_factor
        elif ft is FaultType.SIGN:
            rows[row][period] = -v
        elif ft in (FaultType.PLAUSIBLE_DEVIATION, FaultType.PERSISTENT_SILENT):
            new = round(v * (1.0 + fault.magnitude))
            rows[row][period] = new
            if fault.preserve_identities:
                rows[row][period] = v
                _consistent_shift(rows, table.statement, row, period, new - v)
        elif ft is FaultType.SIMILAR_LABEL:
            rows[row][period] = table.rows[SIMILAR_ROWS[row]][period]
        elif ft is FaultType.SIBLING_SHIFT:
            sib = SIBLINGS[row]
            amount = round(abs(v) * fault.magnitude) or 1.0
            rows[row][period] = v + amount
            rows[sib][period] = table.rows[sib][period] - amount
        else:  # pragma: no cover - exhaustive
            raise ValueError(ft)
    return table.model_copy(update={"rows": rows, "unit": unit, "document_id": doc})


def fault_fires(fault: TableFault, prior_reads: int) -> bool:
    """Whether a table fault applies to the read with ``prior_reads`` earlier reads."""
    return fault.persistence == "every_read" or prior_reads == 0


def tool_error_fires(fault: ToolErrorFault, prior_attempts: int) -> bool:
    return prior_attempts < fault.failures
