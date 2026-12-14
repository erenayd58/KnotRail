"""Synthetic financial-statement domain.

Generates company balance sheets, income statements and a footnote table that satisfy the
accounting identities exactly (integer thousand-TRY values), plus restated filings. It lets
the whole harness be developed and tested without KAP data. Nothing here is real data.

The metric catalogue gives each standard ratio an explicit formula over named rows, the
same way the research tasks state formulas in the prompt.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from knotrail.core.types import Frozen, Table

PERIOD = "2025"
PRIOR = "2024"
PERIODS = (PERIOD, PRIOR)
UNIT = "thousand TRY"

BS_LABELS: dict[str, str] = {
    "cash": "Cash and cash equivalents",
    "receivables": "Trade receivables",
    "inventory": "Inventories",
    "other_current_assets": "Other current assets",
    "current_assets": "Total current assets",
    "ppe": "Property, plant and equipment",
    "intangibles": "Intangible assets",
    "other_noncurrent_assets": "Other non-current assets",
    "noncurrent_assets": "Total non-current assets",
    "total_assets": "TOTAL ASSETS",
    "short_term_debt": "Short-term borrowings",
    "trade_payables": "Trade payables",
    "other_current_liabilities": "Other current liabilities",
    "current_liabilities": "Total current liabilities",
    "long_term_debt": "Long-term borrowings",
    "other_noncurrent_liabilities": "Other non-current liabilities",
    "noncurrent_liabilities": "Total non-current liabilities",
    "total_liabilities": "TOTAL LIABILITIES",
    "paid_in_capital": "Paid-in capital",
    "reserves": "Other reserves",
    "retained_earnings": "Retained earnings",
    "equity_parent": "Equity attributable to owners of the parent",
    "minority_interest": "Non-controlling interests",
    "total_equity": "TOTAL EQUITY",
    "total_liabilities_and_equity": "TOTAL LIABILITIES AND EQUITY",
}

IS_LABELS: dict[str, str] = {
    "revenue": "Revenue",
    "cost_of_sales": "Cost of sales (-)",
    "gross_profit": "Gross profit",
    "opex": "Operating expenses (-)",
    "operating_profit": "Operating profit",
    "finance_net": "Net finance income / (expense)",
    "profit_before_tax": "Profit before tax",
    "tax_expense": "Tax expense (-)",
    "net_profit": "Net profit for the period",
    "net_profit_minority": "Attributable to non-controlling interests",
    "net_profit_parent": "Attributable to owners of the parent",
}

NOTES_ROWS: dict[str, tuple[str, str]] = {
    # footnote row -> (source statement, source row): an alternative source for key values
    "revenue": ("IS", "revenue"),
    "cost_of_sales": ("IS", "cost_of_sales"),
    "gross_profit": ("IS", "gross_profit"),
    "operating_profit": ("IS", "operating_profit"),
    "net_profit": ("IS", "net_profit"),
    "net_profit_parent": ("IS", "net_profit_parent"),
    "current_assets": ("BS", "current_assets"),
    "current_liabilities": ("BS", "current_liabilities"),
    "total_assets": ("BS", "total_assets"),
    "short_term_debt": ("BS", "short_term_debt"),
    "long_term_debt": ("BS", "long_term_debt"),
    "equity_parent": ("BS", "equity_parent"),
    "total_equity": ("BS", "total_equity"),
}

# (statement, total row, ((sign, component row), ...)): identities the verifier may check.
IDENTITIES: tuple[tuple[str, str, tuple[tuple[int, str], ...]], ...] = (
    (
        "BS",
        "current_assets",
        ((1, "cash"), (1, "receivables"), (1, "inventory"), (1, "other_current_assets")),
    ),
    ("BS", "noncurrent_assets", ((1, "ppe"), (1, "intangibles"), (1, "other_noncurrent_assets"))),
    ("BS", "total_assets", ((1, "current_assets"), (1, "noncurrent_assets"))),
    (
        "BS",
        "current_liabilities",
        ((1, "short_term_debt"), (1, "trade_payables"), (1, "other_current_liabilities")),
    ),
    ("BS", "noncurrent_liabilities", ((1, "long_term_debt"), (1, "other_noncurrent_liabilities"))),
    ("BS", "total_liabilities", ((1, "current_liabilities"), (1, "noncurrent_liabilities"))),
    ("BS", "equity_parent", ((1, "paid_in_capital"), (1, "reserves"), (1, "retained_earnings"))),
    ("BS", "total_equity", ((1, "equity_parent"), (1, "minority_interest"))),
    ("BS", "total_liabilities_and_equity", ((1, "total_liabilities"), (1, "total_equity"))),
    ("BS", "total_assets", ((1, "total_liabilities_and_equity"),)),
    ("IS", "gross_profit", ((1, "revenue"), (1, "cost_of_sales"))),
    ("IS", "operating_profit", ((1, "gross_profit"), (1, "opex"))),
    ("IS", "profit_before_tax", ((1, "operating_profit"), (1, "finance_net"))),
    ("IS", "net_profit", ((1, "profit_before_tax"), (1, "tax_expense"))),
    ("IS", "net_profit", ((1, "net_profit_parent"), (1, "net_profit_minority"))),
)


# --------------------------------------------------------------------------- metrics


class MetricInput(Frozen):
    slot: str
    statement: str
    row: str
    period: str  # PERIOD or PRIOR


@dataclass(frozen=True)
class Metric:
    name: str
    formula: str  # shown to the agent verbatim
    inputs: tuple[MetricInput, ...]
    fn: Callable[[dict[str, float]], float]


def _mi(slot: str, st: str, row: str, period: str = PERIOD) -> MetricInput:
    return MetricInput(slot=slot, statement=st, row=row, period=period)


METRICS: dict[str, Metric] = {
    m.name: m
    for m in [
        Metric(
            "current_ratio",
            "current_ratio = BS.current_assets[2025] / BS.current_liabilities[2025]",
            (_mi("a", "BS", "current_assets"), _mi("b", "BS", "current_liabilities")),
            lambda x: x["a"] / x["b"],
        ),
        Metric(
            "gross_margin",
            "gross_margin = IS.gross_profit[2025] / IS.revenue[2025]",
            (_mi("a", "IS", "gross_profit"), _mi("b", "IS", "revenue")),
            lambda x: x["a"] / x["b"],
        ),
        Metric(
            "operating_margin",
            "operating_margin = IS.operating_profit[2025] / IS.revenue[2025]",
            (_mi("a", "IS", "operating_profit"), _mi("b", "IS", "revenue")),
            lambda x: x["a"] / x["b"],
        ),
        Metric(
            "net_margin",
            "net_margin = IS.net_profit[2025] / IS.revenue[2025]",
            (_mi("a", "IS", "net_profit"), _mi("b", "IS", "revenue")),
            lambda x: x["a"] / x["b"],
        ),
        Metric(
            "roe",
            "roe = IS.net_profit_parent[2025] / BS.equity_parent[2025]",
            (_mi("a", "IS", "net_profit_parent"), _mi("b", "BS", "equity_parent")),
            lambda x: x["a"] / x["b"],
        ),
        Metric(
            "revenue_growth",
            "revenue_growth = IS.revenue[2025] / IS.revenue[2024] - 1",
            (_mi("a", "IS", "revenue"), _mi("b", "IS", "revenue", PRIOR)),
            lambda x: x["a"] / x["b"] - 1.0,
        ),
        Metric(
            "debt_to_equity",
            "debt_to_equity = (BS.short_term_debt[2025] + BS.long_term_debt[2025]) "
            "/ BS.total_equity[2025]",
            (
                _mi("a", "BS", "short_term_debt"),
                _mi("b", "BS", "long_term_debt"),
                _mi("c", "BS", "total_equity"),
            ),
            lambda x: (x["a"] + x["b"]) / x["c"],
        ),
        Metric(
            "asset_turnover",
            "asset_turnover = IS.revenue[2025] / BS.total_assets[2025]",
            (_mi("a", "IS", "revenue"), _mi("b", "BS", "total_assets")),
            lambda x: x["a"] / x["b"],
        ),
    ]
}


def compute_metric(name: str, inputs: dict[str, float]) -> float:
    metric = METRICS[name]
    missing = {i.slot for i in metric.inputs} - set(inputs)
    if missing:
        raise ValueError(f"metric {name} missing inputs {sorted(missing)}")
    return float(metric.fn(inputs))


# --------------------------------------------------------------------------- generation


def _split(rng: np.random.Generator, total: int, k: int) -> list[int]:
    w = rng.dirichlet(np.full(k, 2.0))
    parts = [round(total * x) for x in w[:-1]]
    parts.append(total - sum(parts))
    return parts


def _company_period(
    rng: np.random.Generator, scale: float
) -> tuple[dict[str, float], dict[str, float]]:
    """One period of BS and IS values satisfying every identity exactly."""
    ta = int(scale * rng.uniform(0.6, 1.6))
    ca = int(ta * rng.uniform(0.25, 0.7))
    nca = ta - ca
    cash, rec, inv, oca = _split(rng, ca, 4)
    ppe, intang, onca = _split(rng, nca, 3)
    tl = int(ta * rng.uniform(0.3, 0.75))
    cl = int(tl * rng.uniform(0.35, 0.8))
    ncl = tl - cl
    std, pay, ocl = _split(rng, cl, 3)
    ltd, oncl = _split(rng, ncl, 2)
    te = ta - tl
    mi = int(te * rng.uniform(0.0, 0.12))
    ep = te - mi
    paid = int(ep * rng.uniform(0.1, 0.4))
    reserves = int(ep * rng.uniform(0.05, 0.3))
    retained = ep - paid - reserves
    bs = dict(
        cash=cash,
        receivables=rec,
        inventory=inv,
        other_current_assets=oca,
        current_assets=ca,
        ppe=ppe,
        intangibles=intang,
        other_noncurrent_assets=onca,
        noncurrent_assets=nca,
        total_assets=ta,
        short_term_debt=std,
        trade_payables=pay,
        other_current_liabilities=ocl,
        current_liabilities=cl,
        long_term_debt=ltd,
        other_noncurrent_liabilities=oncl,
        noncurrent_liabilities=ncl,
        total_liabilities=tl,
        paid_in_capital=paid,
        reserves=reserves,
        retained_earnings=retained,
        equity_parent=ep,
        minority_interest=mi,
        total_equity=te,
        total_liabilities_and_equity=tl + te,
    )
    rev = int(ta * rng.uniform(0.4, 1.8))
    cos = -int(rev * rng.uniform(0.5, 0.88))
    gp = rev + cos
    opex = -int(rev * rng.uniform(0.04, 0.2))
    op = gp + opex
    fin = int(rev * rng.uniform(-0.08, 0.04))
    pbt = op + fin
    tax = -int(max(pbt, 0) * rng.uniform(0.15, 0.25))
    npf = pbt + tax
    npm = int(npf * rng.uniform(0.0, 0.12))
    is_ = dict(
        revenue=rev,
        cost_of_sales=cos,
        gross_profit=gp,
        opex=opex,
        operating_profit=op,
        finance_net=fin,
        profit_before_tax=pbt,
        tax_expense=tax,
        net_profit=npf,
        net_profit_minority=npm,
        net_profit_parent=npf - npm,
    )
    return {k: float(v) for k, v in bs.items()}, {k: float(v) for k, v in is_.items()}


BS_LEAVES = (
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
IS_LEAVES = (
    "revenue",
    "cost_of_sales",
    "opex",
    "finance_net",
    "tax_expense",
    "net_profit_minority",
)


def recompute_totals(bs: dict[str, float], is_: dict[str, float]) -> None:
    """Recompute every total from its components; retained earnings balance the sheet."""
    bs["current_assets"] = (
        bs["cash"] + bs["receivables"] + bs["inventory"] + bs["other_current_assets"]
    )
    bs["noncurrent_assets"] = bs["ppe"] + bs["intangibles"] + bs["other_noncurrent_assets"]
    bs["total_assets"] = bs["current_assets"] + bs["noncurrent_assets"]
    bs["current_liabilities"] = (
        bs["short_term_debt"] + bs["trade_payables"] + bs["other_current_liabilities"]
    )
    bs["noncurrent_liabilities"] = bs["long_term_debt"] + bs["other_noncurrent_liabilities"]
    bs["total_liabilities"] = bs["current_liabilities"] + bs["noncurrent_liabilities"]
    bs["retained_earnings"] = (
        bs["total_assets"]
        - bs["total_liabilities"]
        - bs["paid_in_capital"]
        - bs["reserves"]
        - bs["minority_interest"]
    )
    bs["equity_parent"] = bs["paid_in_capital"] + bs["reserves"] + bs["retained_earnings"]
    bs["total_equity"] = bs["equity_parent"] + bs["minority_interest"]
    bs["total_liabilities_and_equity"] = bs["total_liabilities"] + bs["total_equity"]
    is_["gross_profit"] = is_["revenue"] + is_["cost_of_sales"]
    is_["operating_profit"] = is_["gross_profit"] + is_["opex"]
    is_["profit_before_tax"] = is_["operating_profit"] + is_["finance_net"]
    is_["net_profit"] = is_["profit_before_tax"] + is_["tax_expense"]
    is_["net_profit_parent"] = is_["net_profit"] - is_["net_profit_minority"]


def _evolve(
    rng: np.random.Generator, bs: dict[str, float], is_: dict[str, float], big_change: bool
) -> tuple[dict[str, float], dict[str, float]]:
    """Prior period: every leaf scaled by a common growth factor and +-10 % noise."""
    g = rng.uniform(1.6, 3.0) if big_change else rng.uniform(1.0, 1.35)
    pbs = {k: float(round(bs[k] / g * rng.uniform(0.9, 1.1))) for k in BS_LEAVES}
    pis = {k: float(round(is_[k] / g * rng.uniform(0.9, 1.1))) for k in IS_LEAVES}
    recompute_totals(pbs, pis)
    return pbs, pis


class Company(Frozen):
    company_id: str
    name: str
    bs: dict[str, dict[str, float]]  # row -> period -> value
    is_: dict[str, dict[str, float]]
    document_version: int  # latest filing version (2 if restated)
    restated_rows: tuple[str, ...]  # IS rows that differ in the stale v1 filing


class Universe(Frozen):
    """A frozen snapshot of synthetic companies. Agent-visible through the read tool only."""

    seed: int
    companies: dict[str, Company]
    stale_is: dict[str, dict[str, dict[str, float]]]  # company -> IS rows of the v1 filing

    def latest_document_id(self, company: str, statement: str) -> str:
        c = self.companies[company]
        return f"SYN-{company}-{statement}-2025-v{c.document_version}"

    def table(self, company: str, statement: str, *, stale: bool = False) -> Table:
        c = self.companies[company]
        if statement == "BS":
            rows, labels = c.bs, BS_LABELS
        elif statement == "IS":
            rows = self.stale_is[company] if stale and company in self.stale_is else c.is_
            labels = IS_LABELS
        elif statement == "NOTES":
            rows = {r: (c.bs if st == "BS" else c.is_)[src] for r, (st, src) in NOTES_ROWS.items()}
            labels = {
                r: f"Note: {(BS_LABELS | IS_LABELS)[src]}" for r, (st, src) in NOTES_ROWS.items()
            }
        else:
            raise KeyError(statement)
        version = 1 if stale else c.document_version
        return Table(
            company=company,
            statement=statement,
            unit=UNIT,
            document_id=f"SYN-{company}-{statement}-2025-v{version}",
            periods=PERIODS,
            rows={k: dict(v) for k, v in rows.items()},
            labels=dict(labels),
        )

    def true_value(self, company: str, statement: str, row: str, period: str) -> float:
        return self.table(company, statement).value(row, period)


def generate_universe(seed: int, n_companies: int = 30, restated_share: float = 0.2) -> Universe:
    rng = np.random.default_rng(seed)
    companies: dict[str, Company] = {}
    stale: dict[str, dict[str, dict[str, float]]] = {}
    for i in range(n_companies):
        cid = f"C{i + 1:02d}"
        scale = float(10 ** rng.uniform(5.5, 7.5))  # thousand TRY
        bs, is_ = _company_period(rng, scale)
        pbs, pis = _evolve(rng, bs, is_, big_change=bool(rng.random() < 0.03))
        bs_rows = {k: {PERIOD: bs[k], PRIOR: pbs[k]} for k in BS_LABELS}
        is_rows = {k: {PERIOD: is_[k], PRIOR: pis[k]} for k in IS_LABELS}
        restated = bool(rng.random() < restated_share)
        restated_rows: tuple[str, ...] = ()
        if restated:
            # the stale v1 filing overstated revenue (and so every downstream IS line)
            bump = int(is_["revenue"] * rng.uniform(0.03, 0.09))
            old = {k: dict(v) for k, v in is_rows.items()}
            for row in (
                "revenue",
                "gross_profit",
                "operating_profit",
                "profit_before_tax",
                "net_profit",
                "net_profit_parent",
            ):
                old[row][PERIOD] += bump
            stale[cid] = old
            restated_rows = (
                "revenue",
                "gross_profit",
                "operating_profit",
                "profit_before_tax",
                "net_profit",
                "net_profit_parent",
            )
        companies[cid] = Company(
            company_id=cid,
            name=f"Synthetic Co. {cid}",
            bs=bs_rows,
            is_=is_rows,
            document_version=2 if restated else 1,
            restated_rows=restated_rows,
        )
    return Universe(seed=seed, companies=companies, stale_is=stale)


def check_identities(table: Table, period: str, tol: float = 0.5) -> list[str]:
    """Return the total rows whose identity fails in this table (empty list = consistent)."""
    failed: list[str] = []
    for statement, total, parts in IDENTITIES:
        if statement != table.statement or total not in table.rows:
            continue
        if any(p not in table.rows for _, p in parts):
            continue
        rhs = sum(s * table.rows[p][period] for s, p in parts)
        if abs(table.rows[total][period] - rhs) > tol:
            failed.append(total)
    return failed


def identity_rows(statement: str, row: str) -> list[tuple[str, tuple[tuple[int, str], ...]]]:
    """Identities in which ``row`` takes part (as total or component)."""
    out = []
    for st, total, parts in IDENTITIES:
        if st == statement and (row == total or any(p == row for _, p in parts)):
            out.append((total, parts))
    return out
