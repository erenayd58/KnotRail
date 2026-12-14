"""Context policies: how each model call's context is assembled under a token budget.

* ``react`` (R): ReAct baseline (Yao et al., 2023). System prompt, task, then as much raw
  history (thought/action JSON, observations, harness messages) as fits, oldest dropped first.
* ``summary`` (S): system prompt, task, the model's own running notes, the last six
  observations and recent harness messages.
* ``state`` (D): system prompt, task, the verified state table rendered from the projections
  (active records with provenance, pending work, open controller tasks, invalidations), the
  last six observations and recent harness messages.

All policies are deterministic functions of ``RunState``; ``build`` never exceeds the budget
(property-tested) and raises ``ContextOverflow`` only if the fixed part alone does not fit.
"""

from __future__ import annotations

from collections.abc import Callable

from knotrail.agent.prompts import SYSTEM, render_task
from knotrail.core.types import RecordKind, RecordStatus
from knotrail.llm.base import Message, estimate_messages, estimate_tokens
from knotrail.store.state import HistoryItem, RunState

RECENT_OBSERVATIONS = 6


class ContextOverflow(RuntimeError):
    pass


def _as_message(item: HistoryItem) -> Message:
    if item.role == "assistant":
        return Message(role="assistant", content=item.text)
    prefix = "TOOL RESULT" if item.role == "tool" else "HARNESS"
    return Message(role="user", content=f"[{prefix}]\n{item.text}")


def _fixed(state: RunState) -> list[Message]:
    assert state.task is not None
    return [
        Message(role="system", content=SYSTEM),
        Message(role="user", content=render_task(state.task)),
    ]


def _fit_tail(fixed: list[Message], tail: list[Message], budget: int) -> list[Message]:
    """Keep the longest suffix of ``tail`` that fits after ``fixed``."""
    if estimate_messages(fixed) > budget:
        raise ContextOverflow(f"fixed context {estimate_messages(fixed)} > budget {budget}")
    used = estimate_messages(fixed)
    kept: list[Message] = []
    for msg in reversed(tail):
        cost = estimate_tokens(msg.content) + 4
        if used + cost > budget:
            break
        kept.append(msg)
        used += cost
    return fixed + list(reversed(kept))


def build_react(state: RunState, budget: int) -> list[Message]:
    return _fit_tail(_fixed(state), [_as_message(h) for h in state.history], budget)


def _recent(state: RunState) -> list[Message]:
    """Last observations and the harness messages/assistant turn since the last call."""
    obs = [h for h in state.history if h.role == "tool"][-RECENT_OBSERVATIONS:]
    last_turn = state.history[-1].turn if state.history else 0
    tail_items = [h for h in state.history if h.turn >= last_turn and h.role != "tool"]
    keep = sorted({id(h): h for h in obs + tail_items}.values(), key=state.history.index)
    return [_as_message(h) for h in keep]


def build_summary(state: RunState, budget: int) -> list[Message]:
    notes = state.notes or "(no notes yet)"
    fixed = [*_fixed(state), Message(role="user", content=f"[YOUR NOTES]\n{notes}")]
    return _fit_tail(fixed, _recent(state), budget)


def render_state_table(state: RunState, max_rows: int | None = None) -> str:
    lines = ["[STATE TABLE] accepted records (id | key | value | derived from)"]
    rows = []
    for r in state.records.values():
        if r.kind is RecordKind.FACT:
            continue  # facts are shown through their metrics to keep the table compact
        if r.status is RecordStatus.ACTIVE:
            deps = ",".join(d.parent for d in r.deps)
            val = (
                r.payload.get("companies")
                if r.kind is RecordKind.SELECTION
                else (f"{r.value:.6g}" if r.value is not None else "-")
            )
            flag = f" [{','.join(r.flags)}]" if r.flags else ""
            rows.append(f"{r.record_id} | {r.key} | {val} | {deps}{flag}")
    if max_rows is not None:
        rows = rows[-max_rows:] if max_rows > 0 else []
    lines += rows or ["(none)"]
    gone = [
        f"{r.record_id} {r.key} ({r.status.value})"
        for r in state.records.values()
        if r.status in (RecordStatus.INVALIDATED, RecordStatus.SUSPENDED)
    ]
    if gone:
        lines.append("Invalidated or suspended: " + "; ".join(gone[-12:]))
    if state.unavailable:
        lines.append("Unavailable companies: " + ", ".join(sorted(state.unavailable)))
    pending = state.pending_work()
    lines.append("Pending work: " + ("; ".join(pending[:12]) if pending else "none"))
    if state.tasks:
        lines.append(
            "Open controller tasks: " + " | ".join(t["text"] for t in state.tasks.values())
        )
    return "\n".join(lines)


def build_state(state: RunState, budget: int) -> list[Message]:
    base = _fixed(state)
    recent = _recent(state)
    max_rows: int | None = None
    while True:
        table = Message(role="user", content=render_state_table(state, max_rows))
        fixed = [*base, table]
        if estimate_messages(fixed) <= budget:
            return _fit_tail(fixed, recent, budget)
        n = sum(1 for r in state.records.values() if r.status is RecordStatus.ACTIVE)
        max_rows = n // 2 if max_rows is None else max_rows // 2
        if (
            max_rows == 0
            and estimate_messages(
                [*base, Message(role="user", content=render_state_table(state, 0))]
            )
            > budget
        ):
            raise ContextOverflow("state table does not fit even without rows")


POLICIES: dict[str, Callable[[RunState, int], list[Message]]] = {
    "react": build_react,
    "summary": build_summary,
    "state": build_state,
}
