"""Scoring after a run finishes. Evaluation side only."""

from __future__ import annotations

from typing import Any

from knotrail.core.types import RecordKind, RecordStatus, Structure, TaskSpec
from knotrail.domains.synthetic import Universe
from knotrail.eval.taskgen import gold_for, top_k
from knotrail.store.events import EventStore
from knotrail.store.state import RunState


def within_tolerance(v: float | None, g: float) -> bool:
    """|v - g| <= max(0.005 |g|, 0.0005) and the same sign (v5 proposal, Section 4.1)."""
    if v is None:
        return False
    if (v > 0) != (g > 0) and abs(g) > 0.0005:
        return False
    return abs(v - g) <= max(0.005 * abs(g), 0.0005)


def score_run(store: EventStore, universe: Universe) -> dict[str, Any]:
    events = store.all_events()
    state = RunState.fold(events)
    task = state.task
    assert task is not None
    expectation = next((e.data for e in events if e.type == "oracle_expectation"), {})
    expected_unavailable = frozenset(expectation.get("unavailable", []))
    gold = gold_for(universe, task, expected_unavailable)
    cells_correct = cells_missing = 0
    for (stage, company), g in gold.cells.items():
        r = state.active_by_key(f"S{stage}/{company}/{task.stages[stage - 1].metric}")
        if r is None:
            cells_missing += 1
        elif within_tolerance(r.value, g):
            cells_correct += 1
    decisions_correct = 0
    decision_detail = {}
    for stage, gsel in gold.selections.items():
        agent = _agent_decision(state, task, stage)
        ok = agent is not None and set(agent) == set(gsel)
        decisions_correct += ok
        decision_detail[stage] = {
            "agent": list(agent) if agent else None,
            "gold": list(gsel),
            "ok": ok,
        }
    n_cells, n_dec = len(gold.cells), len(gold.selections)
    hidden = [e for e in events if e.channel == "hidden"]
    faults = [e.data for e in hidden if e.type == "fault_injected"]
    shadow = [e.data for e in hidden if e.type == "shadow_verdict"]
    if cells_correct == n_cells and decisions_correct == n_dec:
        outcome = "correct"
    elif state.finish_reason != "agent_finished" or state.pending_work():
        outcome = "abstained"  # the run ended with work it knew was unfinished
    else:
        outcome = "silent_wrong"
    out: dict[str, Any] = {
        "task_id": task.task_id,
        "structure": task.structure.value,
        "depth": task.depth,
        "cell_accuracy": cells_correct / n_cells,
        "decision_accuracy": decisions_correct / n_dec,
        "cells_missing": cells_missing,
        "n_cells": n_cells,
        "n_decisions": n_dec,
        "decisions": decision_detail,
        "outcome": outcome,
        "finish_reason": state.finish_reason,
        "llm_calls": state.usage.calls,
        "prompt_tokens": state.usage.prompt_tokens,
        "completion_tokens": state.usage.completion_tokens,
        "cost_usd": state.usage.cost_usd,
        "max_est_prompt_tokens": state.usage.est_prompt_tokens_max,
        "parse_errors": state.parse_errors,
        "unavailable": sorted(state.unavailable),
        "faults_fired": len(faults),
        "shadow_rejections": sum(1 for s in shadow if s["verdict"]["decision"] == "reject"),
        "rejections": sum(1 for r in state.records.values() if r.status is RecordStatus.REJECTED),
        "controller_transitions": state.counters.get("controller_transitions", 0),
    }
    alarms = [e for e in events if e.type == "alarm"]
    if alarms:
        out.update(
            _alarm_metrics(
                events, alarms[0].seq, alarms[0].data, universe, task, expected_unavailable
            )
        )
    out["unnecessary_exclusions"] = sorted(state.unavailable - expected_unavailable)
    out["missed_exclusions"] = sorted(expected_unavailable - state.unavailable)
    return out


def _agent_decision(state: RunState, task: TaskSpec, stage: int) -> tuple[str, ...] | None:
    """Deep: the selection the agent carried forward. Flat: recomputed from its own values.

    The flat rule prevents copying the given next-stage list from scoring as a decision
    (revision note 1 of the final proposal).
    """
    spec = task.stages[stage - 1]
    if task.structure is Structure.DEEP:
        sel = state.active_selection(stage)
        return tuple(sel.payload["companies"]) if sel else None
    comps = state.stage_companies(stage) or ()
    vals = {}
    for c in comps:
        r = state.active_by_key(f"S{stage}/{c}/{spec.metric}")
        if r is None or r.value is None:
            return None
        vals[c] = r.value
    return top_k(vals, min(spec.keep, len(vals)))


def _alarm_metrics(
    events: list[Any],
    alarm_seq: int,
    alarm: dict[str, Any],
    universe: Universe,
    task: TaskSpec,
    expected_unavailable: frozenset[str],
) -> dict[str, Any]:
    from knotrail.eval.oracle import expected_affected

    before = RunState.fold([e for e in events if e.seq < alarm_seq])
    final = RunState.fold(events)
    gold = gold_for(universe, task, expected_unavailable)
    key = alarm["key"]
    r = final.active_by_key(key)
    corrected = r is not None and within_tolerance(r.value, gold.cells[(1, alarm["company"])])
    alarm_turn = alarm["turn"]
    rebuilt = (
        None
        if task.structure is Structure.FLAT
        else all(
            (sel := final.active_selection(s)) is not None
            and sel.payload.get("turn", 0) > alarm_turn
            for s in gold.selections
        )
    )
    inval = [
        e.data
        for e in events
        if e.type == "invalidation" and e.seq > alarm_seq and e.data.get("reason") == key
    ]
    expected = expected_affected(before, key, task.structure)
    got: set[str] = set()
    for d in inval:
        got |= set(d["invalidated"]) | set(d["suspended"])
    # facts of later stages are readings, not derived work; they are out of scope for both sides
    got = {
        x
        for x in got
        if x in before.records and (before.records[x].kind is not RecordKind.FACT or x in expected)
    }
    return {
        "alarm_key": key,
        "f_corrected": corrected,
        "rho_rebuilt": rebuilt,
        "invalidation": None
        if not inval
        else {
            "matches_oracle": got == expected,
            "missing": sorted(expected - got),
            "extra": sorted(got - expected),
            "n": len(got),
        },
    }
