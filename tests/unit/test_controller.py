"""Every row of the controller transition table (T1-T12)."""

from __future__ import annotations

import pytest

from knotrail.controller.machine import (
    TRANSITIONS,
    KState,
    Trigger,
    TriggerKind,
    decide,
)


def _t(kind: TriggerKind, **kw: object) -> Trigger:
    return Trigger(
        kind,
        kw.pop("key", "S1/C01/roe"),
        company="C01",
        statement="IS",
        record_id="R9",  # type: ignore[arg-type]
        **kw,
    )  # type: ignore[arg-type]


CASES = [
    (
        "T1",
        _t(TriggerKind.TOOL_ERROR, key="C01/IS", consecutive=1),
        KState.OK,
        {},
        KState.OK,
        ["task"],
    ),
    (
        "T2",
        _t(TriggerKind.TOOL_ERROR, key="C01/IS", consecutive=3),
        KState.OK,
        {},
        KState.UNAVAILABLE,
        ["unavailable", "task"],
    ),
    ("T3", _t(TriggerKind.REJECT_SOURCE, consecutive=1), KState.OK, {}, KState.REREAD, ["task"]),
    (
        "T4",
        _t(TriggerKind.REJECT_SOURCE, consecutive=3),
        KState.REREAD,
        {},
        KState.UNAVAILABLE,
        ["unavailable", "task"],
    ),
    ("T5", _t(TriggerKind.REJECT_IDENTITY), KState.OK, {}, KState.REREAD, ["task"]),
    (
        "T6",
        _t(TriggerKind.REJECT_IDENTITY, consecutive=2),
        KState.REREAD,
        {},
        KState.ALT_SOURCE,
        ["task"],
    ),
    (
        "T7",
        _t(TriggerKind.REJECT_IDENTITY, source="notes"),
        KState.ALT_SOURCE,
        {},
        KState.UNAVAILABLE,
        ["unavailable", "task"],
    ),
    ("T8", _t(TriggerKind.WARN), KState.OK, {"warned_before": False}, KState.REREAD, ["task"]),
    (
        "T9",
        _t(TriggerKind.WARN),
        KState.REREAD,
        {"warned_before": True},
        KState.ACCEPTED_WARNED,
        ["accept_flagged"],
    ),
    ("T10", _t(TriggerKind.REJECT_DERIVED), KState.OK, {}, KState.RECOMPUTE, ["task"]),
    ("T11", _t(TriggerKind.ALARM), KState.OK, {}, KState.INVALIDATED, ["invalidate", "task"]),
    ("T12", _t(TriggerKind.BUDGET), KState.REREAD, {}, KState.STOPPED, ["stop"]),
]


@pytest.mark.parametrize(
    ("rule", "trigger", "current", "kw", "to", "actions"), CASES, ids=[c[0] for c in CASES]
)
def test_transition_rows(
    rule: str,
    trigger: Trigger,
    current: KState,
    kw: dict[str, bool],
    to: KState,
    actions: list[str],
) -> None:
    d = decide(trigger, current, **kw)
    assert d.rule == rule
    assert d.from_state is current and d.to_state is to
    assert [a.kind for a in d.actions] == actions


def test_every_specified_row_is_tested() -> None:
    assert {r[0] for r in TRANSITIONS} == {c[0] for c in CASES}


def test_alarm_carries_the_record_to_invalidate() -> None:
    d = decide(_t(TriggerKind.ALARM), KState.OK)
    assert d.actions[0].record_id == "R9"
