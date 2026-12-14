"""Frozen semantic error signatures (oracle side).

A signature names *which* mistake an answer makes, so that recurrence can be measured as
"the same mistake again" rather than "wrong again". The labeller is deterministic and is
versioned: changing it after data collection changes the primary endpoint.

Value items: an answer is explained by the first table cell (company, statement, row, period),
sign and power-of-1000 scale that reproduces it within tolerance, searched in a fixed order
that prefers the gold row, then the gold period, then the requested scale. Unexplained
answers get ``value:<3 significant digits>``.
Company items: a wrong company gives ``company:<id>``; the right company with a wrong value
gives ``ratio:<explanation>``.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from knotrail.domains.synthetic import METRICS, compute_metric
from knotrail.eval.pilot.items import PilotKey
from knotrail.pilot.prompts import ParsedAnswer, PilotItem

SIGNATURE_VERSION = "sig-v1"
SCALES = (1.0, 1e-3, 1e3, 1e-6, 1e6)


class Label(BaseModel):
    model_config = ConfigDict(frozen=True)
    correct: bool
    signature: str  # "correct", "abstain", "unparseable" or an error signature

    @property
    def is_error(self) -> bool:
        return self.signature not in ("correct", "abstain", "unparseable")


def within(v: float, g: float) -> bool:
    return abs(v - g) <= max(0.005 * abs(g), 0.0005) and (g == 0 or v * g > 0)


def _sig3(x: float) -> str:
    return f"{x:.3g}"


def _explain_value(item: PilotItem, key: PilotKey, v: float) -> str:
    gc = key.gold_cell
    cells = []
    for t in item.tables:
        for row, vals in t.rows.items():
            for p, x in vals.items():
                rank = (
                    0 if gc and row == gc[2] else 1,
                    0 if gc and p == gc[3] else 1,
                )
                cells.append((rank, t.company, t.statement, row, p, x))
    cells.sort(key=lambda c: c[0])
    scales = sorted(SCALES, key=lambda s: s != key.requested_scale)
    for _, comp, st, row, p, x in cells:
        for s in scales:
            for sign, tag in ((1, ""), (-1, "neg:")):
                if x != 0 and within(v, sign * x * s):
                    rel = s / key.requested_scale
                    return f"{tag}cell:{comp}.{st}.{row}[{p}]x{rel:g}"
    return f"value:{_sig3(v)}"


def _explain_ratio(item: PilotItem, key: PilotKey, v: float) -> str:
    g = key.gold_value
    if within(v, 100 * g):
        return "ratio:percent"
    company = key.gold_company or ""
    tables = {(t.company, t.statement): t for t in item.tables}
    for name, m in METRICS.items():  # a different ratio of the same company
        try:
            x = compute_metric(
                name,
                {i.slot: tables[(company, i.statement)].value(i.row, i.period) for i in m.inputs},
            )
        except KeyError:
            continue
        if within(v, x):
            return f"ratio:metric={name}"
    return f"ratio:value={_sig3(v)}"


def label(item: PilotItem, key: PilotKey, ans: ParsedAnswer) -> Label:
    if ans.status != "ok" or ans.value is None:
        return Label(correct=False, signature=ans.status)
    v = ans.value
    if item.answer_kind == "company_value":
        company = (ans.company or "").strip()
        if company != key.gold_company:
            known = {t.company for t in item.tables}
            return Label(
                correct=False, signature=f"company:{company if company in known else 'unknown'}"
            )
        if within(v, key.gold_value):
            return Label(correct=True, signature="correct")
        return Label(correct=False, signature=_explain_ratio(item, key, v))
    if within(v, key.gold_value):
        return Label(correct=True, signature="correct")
    return Label(correct=False, signature=_explain_value(item, key, v))
