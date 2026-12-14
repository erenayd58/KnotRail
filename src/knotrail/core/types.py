"""Domain-agnostic typed records shared by every KnotRail component.

All models are frozen pydantic models so that they can be hashed, serialised into the
event log, and compared in tests. Nothing in this module knows about gold answers.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --------------------------------------------------------------------------- tables


class Table(Frozen):
    """One financial statement of one company as returned by the read tool."""

    company: str
    statement: str  # "BS" balance sheet, "IS" income statement, "NOTES" footnote table
    unit: str  # e.g. "thousand TRY"
    document_id: str  # identifies the filing version the values came from
    periods: tuple[str, ...]
    rows: dict[str, dict[str, float]]  # row id -> period -> value
    labels: dict[str, str]  # row id -> human label

    def value(self, row: str, period: str) -> float:
        return self.rows[row][period]


# --------------------------------------------------------------------------- tasks


class Structure(StrEnum):
    DEEP = "deep"  # a stage's selection determines the next stage's company list
    FLAT = "flat"  # the lists are given; the agent still ranks and selects


class StageSpec(Frozen):
    index: int  # 1-based
    metric: str
    keep: int  # how many companies advance (0 for the last stage)
    given_companies: tuple[str, ...] | None  # stage-1 list, or every list in a flat twin


class TaskSpec(Frozen):
    """Everything the agent is allowed to know about a task. Contains no gold values."""

    task_id: str
    family_id: str
    structure: Structure
    depth: int
    stages: tuple[StageSpec, ...]
    period: str
    prior_period: str
    unit: str
    fallback_rule: str
    instructions: str

    @property
    def n_cells(self) -> int:
        total = 0
        size = len(self.stages[0].given_companies or ())
        for stage in self.stages:
            total += size if stage.given_companies is None else len(stage.given_companies)
            size = stage.keep
        return total


# --------------------------------------------------------------------------- records


class RecordKind(StrEnum):
    OBSERVATION = "observation"
    FACT = "fact"
    METRIC = "metric"
    SELECTION = "selection"


class RecordStatus(StrEnum):
    PROPOSED = "proposed"  # written by the agent, not yet verified
    ACTIVE = "active"  # accepted into the state table
    REJECTED = "rejected"  # refused by the verifier, never entered the state table
    INVALIDATED = "invalidated"  # a value ancestor was declared wrong
    SUSPENDED = "suspended"  # its scope (the selection that admitted it) was invalidated
    SUPERSEDED = "superseded"  # replaced by a newer record for the same key


class EdgeKind(StrEnum):
    VALUE = "value"  # the record's value was computed from the parent
    SCOPE = "scope"  # the record exists only because the parent selection admitted it


class Dependency(Frozen):
    parent: str
    kind: EdgeKind


class Record(Frozen):
    record_id: str
    kind: RecordKind
    stage: int | None = None
    company: str | None = None
    key: str  # logical slot, e.g. "S2/C08/roe" or "fact/C08/IS/revenue/2025"
    value: float | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    deps: tuple[Dependency, ...] = ()
    status: RecordStatus = RecordStatus.PROPOSED
    flags: tuple[str, ...] = ()


# --------------------------------------------------------------------------- verdicts


class RuleOutcome(StrEnum):
    OK = "ok"
    FAIL = "fail"
    WARN = "warn"
    SKIP = "skip"


class Verdict(Frozen):
    record_id: str
    rules: dict[str, RuleOutcome]
    decision: Literal["accept", "reject", "warn"]
    reasons: tuple[str, ...] = ()

    @property
    def failed_rules(self) -> tuple[str, ...]:
        return tuple(r for r, o in self.rules.items() if o is RuleOutcome.FAIL)
