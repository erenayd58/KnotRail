"""No context policy ever exceeds the per-call budget, for arbitrary histories and states."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from knotrail.context.policies import POLICIES, render_state_table
from knotrail.core.types import Record, RecordKind, RecordStatus
from knotrail.domains.synthetic import generate_universe
from knotrail.eval.taskgen import generate_family
from knotrail.llm.base import estimate_messages
from knotrail.store.state import HistoryItem, RunState

UNIVERSE = generate_universe(20261214)
TASK = generate_family(UNIVERSE, 0, 6, seed=7).deep


@st.composite
def states(draw: st.DrawFn) -> RunState:
    s = RunState()
    s.task = TASK
    for i in range(draw(st.integers(0, 120))):
        role = draw(st.sampled_from(["assistant", "tool", "harness"]))
        size = draw(st.integers(1, 3000))
        s.history.append(HistoryItem(turn=i // 3, role=role, text="x" * size))
    for i in range(draw(st.integers(0, 150))):
        s.records[f"R{i + 1}"] = Record(
            record_id=f"R{i + 1}",
            kind=RecordKind.METRIC,
            key=f"S1/C{i:02d}/roe",
            value=float(i),
            status=RecordStatus.ACTIVE,
        )
    s.notes = "n" * draw(st.integers(0, 4000))
    return s


@settings(max_examples=150, deadline=None)
@given(states(), st.sampled_from(sorted(POLICIES)), st.integers(3000, 12000))
def test_policies_respect_the_budget(state: RunState, policy: str, budget: int) -> None:
    messages = POLICIES[policy](state, budget)
    assert estimate_messages(messages) <= budget
    assert messages[0].role == "system"


def test_state_table_shows_pending_work() -> None:
    s = RunState()
    s.task = TASK
    text = render_state_table(s)
    assert "Pending work" in text and "stage 1" in text
