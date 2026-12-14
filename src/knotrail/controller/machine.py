"""Recovery controller (K): an explicit state machine over typed triggers.

The transition table below is the specification (Table 4 of the v5 proposal, refined). Each
row is unit-tested. The controller is pure: ``decide`` maps (trigger, per-key state,
counters) to a new state and a list of typed actions; the agent loop turns actions into
events. Without K, the same triggers are forwarded to the agent as plain messages.

Infrastructure retries (exponential back-off, at most two retries per read) belong to the
shared tool layer and are identical in every configuration; K sees a read failure only after
those retries are exhausted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal


class KState(StrEnum):
    OK = "OK"
    REREAD = "REREAD"
    ALT_SOURCE = "ALT_SOURCE"
    RECOMPUTE = "RECOMPUTE"
    UNAVAILABLE = "UNAVAILABLE"
    ACCEPTED_WARNED = "ACCEPTED_WARNED"
    INVALIDATED = "INVALIDATED"
    STOPPED = "STOPPED"


class TriggerKind(StrEnum):
    TOOL_ERROR = "tool_error"  # a read failed after the shared infrastructure retries
    REJECT_SOURCE = "reject_source"  # verifier R1, R2 or R5 failed
    REJECT_IDENTITY = "reject_identity"  # R3 failed (R1 passed: the re-read agrees)
    WARN = "warn"  # R4 change-bound warning
    REJECT_DERIVED = "reject_derived"  # R6 failed on a metric or selection
    ALARM = "alarm"  # oracle alarm (C1) or a late rejection naming an accepted record
    BUDGET = "budget"  # remaining budget below the estimated cost of the remaining work


@dataclass(frozen=True)
class Trigger:
    kind: TriggerKind
    key: str  # record key ("S1/C08/roe" or "fact/C08/IS/net_profit_parent/2025") or pair
    company: str | None = None
    statement: str | None = None
    record_id: str | None = None
    consecutive: int = 1  # consecutive failures on this key, including this one
    source: Literal["primary", "notes"] = "primary"


@dataclass(frozen=True)
class Action:
    kind: Literal["task", "invalidate", "unavailable", "accept_flagged", "message", "stop"]
    key: str = ""
    text: str = ""
    record_id: str | None = None
    company: str | None = None
    task_kind: str = ""


@dataclass(frozen=True)
class Decision:
    key: str
    from_state: KState
    to_state: KState
    rule: str
    actions: tuple[Action, ...] = field(default_factory=tuple)


MAX_SOURCE_REJECTS = 3
MAX_TOOL_FAILURES = 3

# Human-readable specification; tests check that every row is reachable and behaves so.
TRANSITIONS: tuple[tuple[str, str, str, str], ...] = (
    ("T1", "tool_error, consecutive < 3", "* -> OK", "ask the agent to read the table again"),
    (
        "T2",
        "tool_error, consecutive >= 3",
        "* -> UNAVAILABLE",
        "mark the company unavailable; apply the fallback rule (exclude, promote the next one)",
    ),
    ("T3", "reject_source, rejects < 3", "* -> REREAD", "re-read task with the verifier's reasons"),
    ("T4", "reject_source, rejects >= 3", "* -> UNAVAILABLE", "unavailable + fallback rule"),
    ("T5", "reject_identity on primary source, first time", "* -> REREAD", "re-read task"),
    (
        "T6",
        "reject_identity on primary source, repeated",
        "REREAD -> ALT_SOURCE",
        "read the footnote table (NOTES) as an alternative source",
    ),
    (
        "T7",
        "reject_identity on the alternative source",
        "ALT_SOURCE -> UNAVAILABLE",
        "unavailable + fallback rule",
    ),
    ("T8", "warn, first time on this key", "* -> REREAD", "single re-read before acceptance"),
    ("T9", "warn, after a re-read", "REREAD -> ACCEPTED_WARNED", "accept the record with a flag"),
    ("T10", "reject_derived", "* -> RECOMPUTE", "recompute task (metric or selection)"),
    (
        "T11",
        "alarm",
        "* -> INVALIDATED",
        "invalidate the record and its descendants via provenance; replan from its stage",
    ),
    ("T12", "budget", "* -> STOPPED", "stop retries; unfinished cells become abstentions"),
)


def decide(trigger: Trigger, current: KState, *, warned_before: bool = False) -> Decision:
    k = trigger.kind
    key = trigger.key
    if k is TriggerKind.TOOL_ERROR:
        if trigger.consecutive >= MAX_TOOL_FAILURES:
            return _unavailable(
                trigger, current, "T2", f"the table failed {trigger.consecutive} consecutive times"
            )
        return Decision(
            key,
            current,
            KState.OK,
            "T1",
            (
                Action(
                    "task",
                    key,
                    f"Reading {trigger.company}/{trigger.statement} failed; read it again.",
                    task_kind="reread",
                    company=trigger.company,
                ),
            ),
        )
    if k is TriggerKind.REJECT_SOURCE:
        if trigger.consecutive >= MAX_SOURCE_REJECTS:
            return _unavailable(trigger, current, "T4", "the record was rejected 3 times")
        return Decision(
            key,
            current,
            KState.REREAD,
            "T3",
            (
                Action(
                    "task",
                    key,
                    f"Re-read {trigger.company}/{trigger.statement} and record {key} again "
                    "from the latest filing in the task unit.",
                    task_kind="reread",
                    company=trigger.company,
                ),
            ),
        )
    if k is TriggerKind.REJECT_IDENTITY:
        if trigger.source == "notes":
            return _unavailable(
                trigger, current, "T7", "the alternative source is also inconsistent"
            )
        if current in (KState.REREAD, KState.ALT_SOURCE):
            return Decision(
                key,
                current,
                KState.ALT_SOURCE,
                "T6",
                (
                    Action(
                        "task",
                        key,
                        f"The value for {key} is inconsistent on repeated reads. Read the "
                        f"footnote table: read {trigger.company}/NOTES and record {key} from it.",
                        task_kind="alt_source",
                        company=trigger.company,
                    ),
                ),
            )
        return Decision(
            key,
            current,
            KState.REREAD,
            "T5",
            (
                Action(
                    "task",
                    key,
                    f"Identity check failed for {key}. Re-read "
                    f"{trigger.company}/{trigger.statement} and record it again.",
                    task_kind="reread",
                    company=trigger.company,
                ),
            ),
        )
    if k is TriggerKind.WARN:
        if warned_before:
            return Decision(
                key,
                current,
                KState.ACCEPTED_WARNED,
                "T9",
                (
                    Action(
                        "accept_flagged",
                        key,
                        "accepted with an R4 warning",
                        record_id=trigger.record_id,
                    ),
                ),
            )
        return Decision(
            key,
            current,
            KState.REREAD,
            "T8",
            (
                Action(
                    "task",
                    key,
                    f"Large change for {key}; re-read {trigger.company}/{trigger.statement} "
                    "once and record it again.",
                    task_kind="reread",
                    company=trigger.company,
                ),
            ),
        )
    if k is TriggerKind.REJECT_DERIVED:
        return Decision(
            key,
            current,
            KState.RECOMPUTE,
            "T10",
            (
                Action(
                    "task",
                    key,
                    f"{key} does not follow from its recorded inputs; recompute it.",
                    task_kind="recompute",
                    company=trigger.company,
                ),
            ),
        )
    if k is TriggerKind.ALARM:
        return Decision(
            key,
            current,
            KState.INVALIDATED,
            "T11",
            (
                Action("invalidate", key, record_id=trigger.record_id),
                Action(
                    "task",
                    key,
                    f"{key} was reported wrong. It and everything derived from it "
                    "were invalidated. Re-read the source, record it again, then redo the "
                    "affected decisions and later stages.",
                    task_kind="replan",
                    company=trigger.company,
                ),
            ),
        )
    if k is TriggerKind.BUDGET:
        return Decision(key, current, KState.STOPPED, "T12", (Action("stop", key, "budget"),))
    raise ValueError(k)  # pragma: no cover


def _unavailable(trigger: Trigger, current: KState, rule: str, why: str) -> Decision:
    return Decision(
        trigger.key,
        current,
        KState.UNAVAILABLE,
        rule,
        (
            Action("unavailable", trigger.key, why, company=trigger.company),
            Action(
                "task",
                trigger.key,
                f"{trigger.company} is unavailable ({why}). Apply the "
                "fallback rule: exclude it and promote the next company in the ranking; redo "
                "the affected selection.",
                task_kind="fallback",
                company=trigger.company,
            ),
        ),
    )
