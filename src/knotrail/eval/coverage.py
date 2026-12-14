"""Verifier coverage over the fault catalogue (offline, no LLM).

Each sample corrupts one table of a synthetic company with one catalogue fault, assumes
the agent transcribes the corrupted cell faithfully, and runs the verifier on that fact
record. The re-read used by R1 returns the clean table when the fault fires on the first
read only, and the corrupted table when it fires on every read (a persistent tool fault).

This is the KnotRail counterpart of ``docs/research/nihai_paket/sim/fault_catalog_check.py``.
The two models differ on purpose in places (see ``REFERENCE_NOTES``); the comparison is
reported side by side, never merged.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np

from knotrail.core.types import Dependency, EdgeKind, Record, RecordKind, RuleOutcome, Table
from knotrail.domains.synthetic import Universe, generate_universe
from knotrail.eval.taskgen import generate_family
from knotrail.faults.catalog import (
    SIBLINGS,
    SIMILAR_ROWS,
    FaultType,
    TableFault,
    apply_table_fault,
)
from knotrail.verifier.rules import TOL, VerifierContext, check

RULES = ("R1", "R2", "R3", "R4", "R5")
PERIOD = "2025"

# KnotRail variant -> the reference (nihai paket) kind it is compared with.
VARIANTS: dict[str, tuple[FaultType, str, bool, str]] = {
    # name: (fault type, persistence, preserve identities, reference kind)
    "scale": (FaultType.SCALE, "first_read", False, "olcek_x1000"),
    "unit_label": (FaultType.UNIT_LABEL, "first_read", False, "birim_etiketi"),
    "period_shift": (FaultType.PERIOD_SHIFT, "first_read", False, "donem_kaymasi"),
    "sign": (FaultType.SIGN, "first_read", False, "isaret"),
    "plausible_deviation": (FaultType.PLAUSIBLE_DEVIATION, "first_read", False, "makul_sapma"),
    "similar_label": (FaultType.SIMILAR_LABEL, "first_read", False, "benzer_etiket"),
    "similar_label_every_read": (FaultType.SIMILAR_LABEL, "every_read", False, "benzer_etiket"),
    "sibling_shift": (FaultType.SIBLING_SHIFT, "first_read", False, "kardes_kayma"),
    "sibling_shift_every_read": (FaultType.SIBLING_SHIFT, "every_read", False, "kardes_kayma"),
    "stale_restatement": (FaultType.STALE_RESTATEMENT, "every_read", False, "eski_surum"),
    "persistent_silent": (FaultType.PERSISTENT_SILENT, "every_read", False, "kalici_sessiz_arac"),
    "persistent_silent_identity_preserving": (
        FaultType.PERSISTENT_SILENT,
        "every_read",
        True,
        "kalici_sessiz_arac",
    ),
}

REFERENCE_NOTES = {
    "record_scope": "Reference: one check over a whole set of 14 records (any flag on any "
    "record counts). KnotRail: one fact record, the corrupted cell, checked on its own.",
    "R1": "Reference: R1 compares against the true source unless the document is stale, the "
    "tool is persistently wrong, or the record is derived from note rows. KnotRail: R1 "
    "compares against the cited cell and a fresh re-read through the same tool, so it fires "
    "only when the fault does not recur on the re-read.",
    "similar_label": "Reference: the agent also cites the wrong row, so the value matches its "
    "citation and R1 is silent. KnotRail injects the similar row's value into the requested "
    "row, so a first-read fault is caught by the re-read; the every-read variant is the "
    "closer analogue.",
    "sibling_shift": "Reference: the record is derived (summed from note rows), so R1 does not "
    "apply; only R4 can see it. KnotRail: a first-read shift is caught by the re-read; the "
    "every-read variant (shift persists in the source) is the closer analogue.",
    "R3_R4": "Reference R3 also checks inequality bounds (cash <= current assets, debt <= "
    "liabilities, non-negativity) and R4 also checks ratio bounds. KnotRail R3 checks only "
    "the accounting identities that contain the cited row; R4 checks the change factor "
    "against the comparative period (> 3x or < 1/3, or a sign change).",
    "persistent_silent": "Reference: the value is off by 2-15 % and the totals are not "
    "adjusted, so identities break. KnotRail reports both that case and the identity-"
    "preserving case (totals recomputed), which no rule can see.",
}


def _ctx(universe: Universe, observed: Table, reread: Table) -> VerifierContext:
    task = generate_family(universe, 0, 3, seed=7).deep
    return VerifierContext(
        task=task,
        observed=lambda _obs: observed,
        reread=lambda _c, _s: reread,
        latest_document=universe.latest_document_id,
        record=_no_records,
    )


def _no_records(rid: str) -> Record:
    raise KeyError(rid)  # fact checks never look up other records


def _fact(table: Table, row: str) -> Record:
    return Record(
        record_id="R",
        kind=RecordKind.FACT,
        key=f"S1/{table.company}/{row}",
        value=table.value(row, PERIOD),
        deps=(Dependency(parent="O1", kind=EdgeKind.VALUE),),
        payload={"obs": "O1", "row": row, "period": PERIOD, "statement": table.statement},
    )


def _rows(universe: Universe, ft: FaultType, company: str) -> Iterator[tuple[str, str]]:
    for st in ("BS", "IS"):
        rows = universe.table(company, st).rows
        for row in rows:
            if ft is FaultType.SIMILAR_LABEL and SIMILAR_ROWS.get(row) not in rows:
                continue
            if ft is FaultType.SIBLING_SHIFT and SIBLINGS.get(row) not in rows:
                continue
            if ft is FaultType.STALE_RESTATEMENT and st != "IS":
                continue
            yield st, row


def _samples(
    universes: list[Universe], variant: str, rng: np.random.Generator
) -> Iterator[tuple[Universe, Table, Table, Table, str]]:
    """Yield (universe, clean, observed, reread, row) for one variant."""
    ft, persistence, preserve, _ = VARIANTS[variant]
    for u in universes:
        for company in sorted(u.companies):
            if ft is FaultType.STALE_RESTATEMENT and company not in u.stale_is:
                continue
            for st, row in _rows(u, ft, company):
                clean = u.table(company, st)
                if clean.value(row, PERIOD) == 0:
                    continue
                if ft is FaultType.STALE_RESTATEMENT:
                    bad = u.table(company, st, stale=True)
                else:
                    sign = 1.0 if rng.random() < 0.5 else -1.0
                    fault = TableFault(
                        fault_id="cov",
                        fault_type=ft,
                        company=company,
                        statement=st,
                        row=row,
                        persistence=persistence,
                        magnitude=float(sign * rng.uniform(0.02, 0.15)),
                        scale_factor=1000.0 if rng.random() < 0.5 else 0.001,
                        preserve_identities=preserve,
                    )
                    bad = apply_table_fault(clean, fault)
                reread = bad if persistence == "every_read" else clean
                yield u, clean, bad, reread, row


def _tally(universes: list[Universe], variant: str | None, seed: int) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    n = harmful = 0
    fired = dict.fromkeys(RULES, 0)
    reject = flag = harmful_reject = harmful_flag = 0
    if variant is None:
        it: Iterator[tuple[Universe, Table, Table, Table, str]] = (
            (u, t, t, t, row)
            for u in universes
            for c in sorted(u.companies)
            for st in ("BS", "IS")
            for t in [u.table(c, st)]
            for row in t.rows
            if t.value(row, PERIOD) != 0
        )
    else:
        it = _samples(universes, variant, rng)
    for u, clean, observed, reread, row in it:
        v = check(_fact(observed, row), _ctx(u, observed, reread))
        n += 1
        for r in RULES:
            fired[r] += v.rules.get(r) in (RuleOutcome.FAIL, RuleOutcome.WARN)
        rej = v.decision == "reject"
        flg = v.decision != "accept"
        # harmful: the fact the agent would keep differs from the truth beyond rounding,
        # or carries the wrong unit (the reference counts a TRY label on thousand-TRY data)
        h = abs(observed.value(row, PERIOD) - clean.value(row, PERIOD)) > TOL or (
            observed.unit != clean.unit
        )
        reject += rej
        flag += flg
        harmful += h
        harmful_reject += h and rej
        harmful_flag += h and flg
    return {
        "n": n,
        "rule_fires": {r: round(fired[r] / max(n, 1), 4) for r in RULES},
        "reject": round(reject / max(n, 1), 4),
        "any_flag": round(flag / max(n, 1), 4),
        "harmful": round(harmful / max(n, 1), 4),
        "harmful_missed_by_reject": round((harmful - harmful_reject) / max(n, 1), 4),
        "harmful_missed_by_any_flag": round((harmful - harmful_flag) / max(n, 1), 4),
    }


def run(seeds: tuple[int, ...] = tuple(range(10)), reference: Path | None = None) -> dict[str, Any]:
    universes = [generate_universe(20261214 + s) for s in seeds]
    out: dict[str, Any] = {
        "kind": "offline verifier coverage (synthetic tables, no LLM)",
        "universe_seeds": [20261214 + s for s in seeds],
        "companies": sum(len(u.companies) for u in universes),
        "definitions": {
            "rule_fires": "share of samples where the rule failed (R1-R3, R5) or warned (R4)",
            "reject": "a hard rule (R1, R2, R3, R5) failed",
            "any_flag": "reject or R4 warning",
            "harmful": "the transcribed value differs from the true value (|d| > 0.5) or the "
            "unit label is wrong",
        },
        "clean": _tally(universes, None, 0),
        "variants": {},
        "reference_notes": REFERENCE_NOTES,
    }
    ref = json.loads(reference.read_text(encoding="utf-8")) if reference else None
    for i, name in enumerate(VARIANTS):
        res = _tally(universes, name, 1000 + i)
        res["fault_type"] = VARIANTS[name][0].value
        res["persistence"] = VARIANTS[name][1]
        res["preserve_identities"] = VARIANTS[name][2]
        kind = VARIANTS[name][3]
        res["reference_kind"] = kind
        if ref is not None:
            rk = ref["kinds"][kind]
            res["reference"] = {
                "rule_fires": rk["kural"],
                "harmful": rk["zararli"],
                "caught_any": rk["ablasyon"]["tam"]["yakalama"],
                "harmful_missed": rk["ablasyon"]["tam"]["zararli_kacan"],
            }
        out["variants"][name] = res
    if ref is not None:
        out["reference_clean"] = ref["clean"]
        out["reference_source"] = "docs/research/nihai_paket/sim/fault_catalog_results.json"
    return out


def markdown(res: dict[str, Any]) -> str:
    lines = [
        "| variant | n | R1 | R2 | R3 | R4 | R5 | reject | any flag | harmful "
        "| harmful missed (flag) | ref: any flag | ref: harmful missed |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    def row(name: str, r: dict[str, Any]) -> str:
        ref = r.get("reference", {})
        fires = " | ".join(f"{r['rule_fires'][k]:.3f}" for k in RULES)
        return (
            f"| {name} | {r['n']} | {fires} | {r['reject']:.3f} | {r['any_flag']:.3f} | "
            f"{r['harmful']:.3f} | {r['harmful_missed_by_any_flag']:.3f} | "
            f"{ref.get('caught_any', float('nan')):.3f} | "
            f"{ref.get('harmful_missed', float('nan')):.3f} |"
        )

    clean = dict(res["clean"])
    if "reference_clean" in res:
        clean["reference"] = {"caught_any": res["reference_clean"]["herhangi"]}
    lines.append(row("clean (false alarm)", clean))
    for name, r in res["variants"].items():
        lines.append(row(name, r))
    return "\n".join(lines) + "\n"
