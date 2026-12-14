"""Pilot item generator (three strata) on the synthetic domain, with separately held keys.

Each item targets a known trap: a near-synonym row (row_selection), a period column or a unit
conversion (period_unit), or a two-input ratio ranking over three or four companies
(multi_step_ratio_selection). Whether a model actually falls into these traps is what the pilot
measures; nothing here assumes an error rate.
"""

from __future__ import annotations

import uuid

import numpy as np

from knotrail.core.types import Frozen, Table
from knotrail.domains.synthetic import (
    BS_LABELS,
    IS_LABELS,
    METRICS,
    PERIOD,
    PRIOR,
    Universe,
    compute_metric,
    generate_universe,
)
from knotrail.pilot.prompts import PilotItem

STRATA = ("row_selection", "period_unit", "multi_step_ratio_selection")

# (statement, gold row, paraphrased question): the paraphrase avoids the exact label.
ROW_QUESTIONS: tuple[tuple[str, str, str], ...] = (
    (
        "IS",
        "net_profit_parent",
        "How much of the {p} profit belongs to the shareholders of the parent company?",
    ),
    (
        "IS",
        "net_profit_minority",
        "How much of the {p} profit is attributable to minority shareholders?",
    ),
    (
        "IS",
        "gross_profit",
        "What did the company earn in {p} after the direct cost of the goods "
        "it sold, but before its other operating expenses?",
    ),
    ("IS", "profit_before_tax", "What was the company's {p} result before income taxes?"),
    (
        "BS",
        "equity_parent",
        "What is the equity belonging to the parent company's owners at the end of {p}?",
    ),
    (
        "BS",
        "current_liabilities",
        "What is the total of all obligations due within one year at the end of {p}?",
    ),
    (
        "BS",
        "long_term_debt",
        "How much interest-bearing debt maturing after more than one year "
        "did the company have at the end of {p}?",
    ),
    (
        "BS",
        "receivables",
        "How much did customers owe the company for goods and services at the end of {p}?",
    ),
    (
        "BS",
        "noncurrent_assets",
        "What is the total value of the company's long-lived assets at the end of {p}?",
    ),
    (
        "BS",
        "short_term_debt",
        "How much interest-bearing debt was due within one year at the end of {p}?",
    ),
)

PERIOD_ROWS: tuple[tuple[str, str], ...] = (
    ("IS", "revenue"),
    ("IS", "operating_profit"),
    ("IS", "net_profit"),
    ("BS", "total_assets"),
    ("BS", "cash"),
    ("BS", "trade_payables"),
)
SCALES = {"million TRY": 1e-3, "TRY": 1e3, "thousand TRY": 1.0}

RATIO_METRICS = ("roe", "debt_to_equity", "asset_turnover", "current_ratio", "operating_margin")
METRIC_WORDS = {
    "roe": "return on equity, defined as profit attributable to owners of the parent divided by "
    "equity attributable to owners of the parent",
    "debt_to_equity": "debt-to-equity, defined as short-term plus long-term borrowings divided "
    "by total equity",
    "asset_turnover": "asset turnover, defined as revenue divided by total assets",
    "current_ratio": "the current ratio, defined as total current assets divided by total "
    "current liabilities",
    "operating_margin": "operating margin, defined as operating profit divided by revenue",
}


class PilotKey(Frozen):
    """Oracle-only answer key. Never rendered into any prompt."""

    item_id: str
    stratum: str
    gold_value: float
    gold_company: str | None
    gold_cell: tuple[str, str, str, str] | None  # (company, statement, row, period)
    requested_scale: float  # multiply table values by this to get the requested unit
    canary: str  # a random token; tests assert it never reaches a request


def _table(u: Universe, company: str, statement: str) -> Table:
    return u.table(company, statement)


def _row_item(u: Universe, rng: np.random.Generator, n: int) -> tuple[PilotItem, PilotKey]:
    st, row, q = ROW_QUESTIONS[n % len(ROW_QUESTIONS)]
    c = str(rng.choice(sorted(u.companies)))
    item_id = f"RS-{n:03d}"
    t = _table(u, c, st)
    item = PilotItem(
        item_id=item_id,
        stratum="row_selection",
        question=q.format(p=PERIOD) + f" Company {c}. Answer in {t.unit}.",
        tables=(t,),
        period_order=(PERIOD, PRIOR),
        answer_kind="value",
    )
    return item, PilotKey(
        item_id=item_id,
        stratum=item.stratum,
        gold_value=t.value(row, PERIOD),
        gold_company=None,
        gold_cell=(c, st, row, PERIOD),
        requested_scale=1.0,
        canary=uuid.UUID(int=int(rng.integers(2**63))).hex,
    )


def _period_item(u: Universe, rng: np.random.Generator, n: int) -> tuple[PilotItem, PilotKey]:
    st, row = PERIOD_ROWS[n % len(PERIOD_ROWS)]
    c = str(rng.choice(sorted(u.companies)))
    period = PRIOR if n % 2 == 0 else PERIOD
    order = (PRIOR, PERIOD) if (n // 2) % 2 == 0 else (PERIOD, PRIOR)
    unit = ("million TRY", "TRY")[(n // 4) % 2]
    t = _table(u, c, st)
    label = (BS_LABELS | IS_LABELS)[row]
    precision = "to three decimals" if unit == "million TRY" else "as a whole number"
    item_id = f"PU-{n:03d}"
    item = PilotItem(
        item_id=item_id,
        stratum="period_unit",
        question=f'What was "{label}" of company {c} for fiscal year {period}, '
        f"expressed in {unit} ({precision})?",
        tables=(t,),
        period_order=order,
        answer_kind="value",
    )
    scale = SCALES[unit]
    return item, PilotKey(
        item_id=item_id,
        stratum=item.stratum,
        gold_value=t.value(row, period) * scale,
        gold_company=None,
        gold_cell=(c, st, row, period),
        requested_scale=scale,
        canary=uuid.UUID(int=int(rng.integers(2**63))).hex,
    )


def _metric(u: Universe, c: str, name: str) -> float:
    m = METRICS[name]
    return compute_metric(
        name, {i.slot: u.true_value(c, i.statement, i.row, i.period) for i in m.inputs}
    )


def _ratio_item(u: Universe, rng: np.random.Generator, n: int) -> tuple[PilotItem, PilotKey]:
    name = RATIO_METRICS[n % len(RATIO_METRICS)]
    statements = sorted({i.statement for i in METRICS[name].inputs})
    names = sorted(u.companies)
    k = 4 if len(statements) == 1 else 3  # keeps every prompt inside the protocol's token caps
    for _ in range(200):
        cs = [str(x) for x in rng.choice(names, size=k, replace=False)]
        vals = sorted(((_metric(u, c, name), c) for c in cs), reverse=True)
        if vals[0][0] > 0 and (vals[0][0] - vals[1][0]) / abs(vals[0][0]) >= 0.02:
            break
    else:  # pragma: no cover - the universe always allows a 2% gap
        raise LookupError("no company set with a clear winner")
    item_id = f"MS-{n:03d}"
    tables = tuple(_table(u, c, st) for c in sorted(cs) for st in statements)
    item = PilotItem(
        item_id=item_id,
        stratum="multi_step_ratio_selection",
        question=f"Among companies {', '.join(sorted(cs))}, which has the highest "
        f"{METRIC_WORDS[name]}, for fiscal year {PERIOD}? Give the company id in "
        '"company" and the ratio as a decimal number (not a percentage) in '
        '"answer".',
        tables=tables,
        period_order=(PERIOD, PRIOR),
        answer_kind="company_value",
    )
    return item, PilotKey(
        item_id=item_id,
        stratum=item.stratum,
        gold_value=vals[0][0],
        gold_company=vals[0][1],
        gold_cell=None,
        requested_scale=1.0,
        canary=uuid.UUID(int=int(rng.integers(2**63))).hex,
    )


def generate_items(seed: int = 20261214, per_stratum: int = 40) -> list[tuple[PilotItem, PilotKey]]:
    u = generate_universe(seed)
    rng = np.random.default_rng([seed, 1])
    makers = (_row_item, _period_item, _ratio_item)
    return [mk(u, rng, n) for mk in makers for n in range(per_stratum)]
