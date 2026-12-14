"""Oracle: counterfactual fault design for C1/C3 and the late alarm.

The oracle knows gold values. It is used by the runner (to build fault plans and to deliver
the C1 alarm) and by the scorer. Agent-side packages cannot import it (import-linter), and
nothing it computes reaches an agent context except the fixed alarm text.
"""

from __future__ import annotations

from typing import Any

from knotrail.core.types import Structure, TaskSpec
from knotrail.domains.synthetic import METRICS, Universe, compute_metric
from knotrail.eval.taskgen import Family, gold_for, top_k
from knotrail.faults.catalog import (
    SIMILAR_ROWS,
    FaultPlan,
    FaultType,
    TableFault,
    ToolErrorFault,
    apply_table_fault,
)
from knotrail.store.state import RunState

# fault types that can be injected into a single cell of a first read in C1
C1_TYPES = (
    FaultType.PLAUSIBLE_DEVIATION,
    FaultType.SCALE,
    FaultType.SIGN,
    FaultType.SIMILAR_LABEL,
    FaultType.PERIOD_SHIFT,
)


def _corrupted_metric(
    universe: Universe, company: str, metric: str, fault: TableFault
) -> float | None:
    m = METRICS[metric]
    inputs = {}
    for i in m.inputs:
        table = universe.table(company, i.statement)
        if i.statement == fault.statement:
            table = apply_table_fault(table, fault)
        inputs[i.slot] = table.value(i.row, i.period)
    try:
        return compute_metric(metric, inputs)
    except ZeroDivisionError:
        return None


def _c1_candidates(
    universe: Universe, family: Family, fault_type: FaultType
) -> list[tuple[str, TableFault]]:
    task = family.deep
    st = task.stages[0]
    gold = gold_for(universe, task)
    base = {c: gold.cells[(1, c)] for c in gold.lists[1]}
    magnitudes: tuple[float | None, ...] = (None,)
    if fault_type is FaultType.PLAUSIBLE_DEVIATION:
        magnitudes = (0.05, -0.05, 0.10, -0.10, 0.15, -0.15)
    out = []
    for company in sorted(base):
        for inp in METRICS[st.metric].inputs:
            if fault_type is FaultType.PERIOD_SHIFT and inp.period != "2025":
                continue
            if fault_type is FaultType.SIMILAR_LABEL and inp.row not in SIMILAR_ROWS:
                continue
            for mag in magnitudes:
                fault = TableFault(
                    fault_id=f"c1-{fault_type.value}",
                    fault_type=fault_type,
                    company=company,
                    statement=inp.statement,
                    row=inp.row,
                    period=inp.period,
                    persistence="first_read",
                    magnitude=mag if mag is not None else 0.08,
                )
                v = _corrupted_metric(universe, company, st.metric, fault)
                if v is None:
                    continue
                if set(top_k(dict(base, **{company: v}), st.keep)) != set(gold.selections[1]):
                    out.append((company, fault))
                    break  # smallest flipping magnitude for this cell
    return out


def design_c1(
    universe: Universe, family: Family, fault_type: FaultType, rep: int
) -> dict[str, Any]:
    """A single first-read fault in stage 1 that flips the gold stage-1 selection.

    The requested catalogue type is used when some cell admits a flipping fault of that type;
    otherwise the next type in ``C1_TYPES`` order (stratified fallback, recorded in the
    result). The fault is identical for the deep task and its flat twin. ``rep`` chooses among
    the deterministic candidate list.
    """
    order = [fault_type, *[t for t in C1_TYPES if t is not fault_type]]
    for ft in order:
        candidates = _c1_candidates(universe, family, ft)
        if candidates:
            company, fault = candidates[rep % len(candidates)]
            st = family.deep.stages[0]
            return {
                "fault_plan": FaultPlan(table_faults=(fault,)),
                "fault_type": ft.value,
                "requested_fault_type": fault_type.value,
                "alarm": {
                    "key": f"S1/{company}/{st.metric}",
                    "stage": 1,
                    "company": company,
                    "metric": st.metric,
                },
            }
    raise LookupError(f"no single-cell fault flips the stage-1 selection of {family.family_id}")


def alarm_once(alarm: dict[str, Any]) -> Any:
    """Alarm source for the harness: fires at the first finish of a run, exactly once."""

    def source(state: RunState) -> dict[str, Any] | None:
        return dict(alarm) if state.alarms == 0 else None

    return source


def design_c3(universe: Universe, family: Family, kind: str, rep: int) -> dict[str, Any]:
    """Persistent tool fault on one stage-1 company: explicit error codes or a silent value."""
    task = family.deep
    st = task.stages[0]
    comps = sorted(task.stages[0].given_companies or ())
    company = comps[rep % len(comps)]
    inp = METRICS[st.metric].inputs[0]
    if kind == "explicit":
        plan = FaultPlan(
            tool_errors=(
                ToolErrorFault(
                    fault_id="c3-explicit",
                    company=company,
                    statement=inp.statement,
                    code="500",
                    failures=10**6,
                ),
            )
        )
    else:
        plan = FaultPlan(
            table_faults=(
                TableFault(
                    fault_id="c3-implicit",
                    fault_type=FaultType.PERSISTENT_SILENT,
                    company=company,
                    statement=inp.statement,
                    row=inp.row,
                    period=inp.period,
                    persistence="every_read",
                    magnitude=0.12,
                    preserve_identities=False,
                ),
            )
        )
    return {"fault_plan": plan, "company": company}


def expected_affected(state_at_alarm: RunState, alarm_key: str, structure: Structure) -> set[str]:
    """Independent derivation of what an alarm must invalidate, from record payloads only.

    It does not use the provenance edge index. Affected are: the alarmed metric and every
    fact and metric computed from the observations its facts cited; every selection whose
    basis contains an affected metric; and, in deep tasks, every non-fact record of later
    stages (their company lists descend from the stage-1 decision).
    """
    recs = {r.record_id: r for r in state_at_alarm.records.values() if r.status.value == "active"}
    target = next((r for r in recs.values() if r.key == alarm_key), None)
    if target is None:
        return set()
    cited = {recs[f].payload["obs"] for f in target.payload["inputs"].values() if f in recs}
    out: set[str] = {target.record_id, *[f for f in target.payload["inputs"].values() if f in recs]}
    for r in recs.values():
        if r.kind.value == "fact" and r.payload.get("obs") in cited:
            out.add(r.record_id)
    for r in recs.values():
        if r.kind.value == "metric" and set(r.payload["inputs"].values()) & out:
            out.add(r.record_id)
            out |= set(r.payload["inputs"].values()) & set(recs)
    for r in recs.values():
        if r.kind.value == "selection" and set(r.payload["basis"]) & out:
            out.add(r.record_id)
        if structure is Structure.DEEP and (r.stage or 0) >= 2 and r.kind.value != "fact":
            out.add(r.record_id)
    return out


def task_of(family: Family, structure: Structure) -> TaskSpec:
    return family.deep if structure is Structure.DEEP else family.flat
