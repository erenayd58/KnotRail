"""Projections folded from the agent-visible event stream, and the provenance graph.

``RunState.apply`` is the only way state changes. ``RunState.fold(events)`` therefore gives
the same state after a resume as an uninterrupted run that reached the same event prefix.

Provenance is structural: dependency edges are created by the harness from tool arguments
(a metric's facts, a selection's metric records, the selection that admitted a company to a
stage), never from agent declarations. Two edge kinds are distinguished:

* ``value`` edges: the child's value was computed from the parent;
* ``scope`` edges: the child exists only because a selection admitted its company.

Invalidating a record marks value-descendants ``invalidated`` and scope-descendants
``suspended``. A suspended record is reactivated when its value parents are active again and
a new selection re-admits its company, which avoids redoing work that a corrected upstream
decision did not actually change.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from knotrail.core.types import (
    Dependency,
    EdgeKind,
    Record,
    RecordKind,
    RecordStatus,
    Structure,
    Table,
    TaskSpec,
)
from knotrail.store.events import Event

LIVE = {RecordStatus.ACTIVE}


@dataclass
class HistoryItem:
    turn: int
    role: str  # "assistant" | "tool" | "harness"
    text: str
    obs_id: str | None = None


@dataclass
class Usage:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    est_prompt_tokens_max: int = 0


@dataclass
class RunState:
    task: TaskSpec | None = None
    config: dict[str, Any] = field(default_factory=dict)
    records: dict[str, Record] = field(default_factory=dict)
    children: dict[str, list[tuple[str, EdgeKind]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    observations: dict[str, Table] = field(default_factory=dict)
    obs_source: dict[str, str] = field(default_factory=dict)
    reads: dict[str, int] = field(default_factory=lambda: defaultdict(int))  # "C01/BS" -> reads
    read_attempts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    history: list[HistoryItem] = field(default_factory=list)
    notes: str = ""
    controller: dict[str, Any] = field(default_factory=dict)  # pair/key -> controller state
    tasks: dict[str, dict[str, Any]] = field(default_factory=dict)  # open controller tasks
    unavailable: set[str] = field(default_factory=set)  # companies excluded by the fallback rule
    turn: int = 0
    committed_turn: int = 0
    usage: Usage = field(default_factory=Usage)
    finished: bool = False
    finish_reason: str | None = None
    finish_requests: int = 0
    alarms: int = 0
    parse_errors: int = 0
    counters: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    pending_llm: dict[str, Any] | None = None  # llm_call whose turn is not committed yet
    next_obs: int = 1
    next_rec: int = 1

    # ------------------------------------------------------------------ fold

    @classmethod
    def fold(cls, events: list[Event]) -> RunState:
        state = cls()
        for ev in events:
            if ev.channel == "agent":
                state.apply(ev.type, ev.data)
        return state

    def apply(self, typ: str, d: dict[str, Any]) -> None:
        if typ == "run_started":
            self.task = TaskSpec.model_validate(d["task"])
            self.config = d["config"]
        elif typ == "llm_call":
            self.turn = d["turn"]
            u = self.usage
            u.calls += 1
            u.prompt_tokens += d["usage"].get("prompt_tokens", 0)
            u.completion_tokens += d["usage"].get("completion_tokens", 0)
            u.reasoning_tokens += d["usage"].get("reasoning_tokens", 0)
            u.cost_usd += d.get("cost_usd", 0.0)
            u.est_prompt_tokens_max = max(u.est_prompt_tokens_max, d.get("est_prompt_tokens", 0))
            self.pending_llm = d
            self.history.append(HistoryItem(d["turn"], "assistant", d["response_text"]))
        elif typ == "turn_committed":
            self.committed_turn = d["turn"]
            self.pending_llm = None
        elif typ == "parse_error":
            self.parse_errors += 1
        elif typ == "tool_read":
            key = f"{d['company']}/{d['statement']}"
            self.read_attempts[key] += 1
            if d.get("table") is not None:
                obs_id = d["obs_id"]
                self.observations[obs_id] = Table.model_validate(d["table"])
                self.obs_source[obs_id] = d.get("source", "agent")
                self.reads[key] += 1
                self.next_obs = max(self.next_obs, int(obs_id[1:]) + 1)
            if d.get("visible_to_agent", True):
                self.history.append(HistoryItem(d["turn"], "tool", d["text"], d.get("obs_id")))
        elif typ == "record_proposed":
            rec = Record.model_validate(d["record"])
            self.records[rec.record_id] = rec
            for dep in rec.deps:
                self.children[dep.parent].append((rec.record_id, dep.kind))
            self.next_rec = max(self.next_rec, int(rec.record_id[1:]) + 1)
        elif typ == "record_status":
            self._set_status(d["record_id"], RecordStatus(d["status"]))
        elif typ == "record_flagged":
            r = self.records[d["record_id"]]
            self.records[r.record_id] = r.model_copy(update={"flags": (*r.flags, d["flag"])})
        elif typ == "invalidation":
            for rid in d["invalidated"]:
                self._set_status(rid, RecordStatus.INVALIDATED)
            for rid in d["suspended"]:
                self._set_status(rid, RecordStatus.SUSPENDED)
        elif typ == "reactivated":
            for rid, new_parent in d["rewired"].items():
                r = self.records[rid]
                deps = tuple(
                    Dependency(parent=new_parent, kind=EdgeKind.SCOPE)
                    if dp.kind is EdgeKind.SCOPE
                    else dp
                    for dp in r.deps
                )
                self.records[rid] = r.model_copy(
                    update={"deps": deps, "status": RecordStatus.ACTIVE}
                )
                self.children[new_parent].append((rid, EdgeKind.SCOPE))
        elif typ == "controller":
            self.controller[d["key"]] = d["to"]
            self.counters["controller_transitions"] += 1
        elif typ == "task_added":
            self.tasks[d["task"]["task_id"]] = d["task"]
        elif typ == "task_done":
            self.tasks.pop(d["task_id"], None)
        elif typ == "unavailable":
            self.unavailable.add(d["company"])
        elif typ == "message":
            self.history.append(HistoryItem(d["turn"], "harness", d["text"]))
        elif typ == "notes_updated":
            self.notes = d["text"]
        elif typ == "alarm":
            self.alarms += 1
        elif typ == "finish_requested":
            self.finish_requests += 1
        elif typ == "counter":
            self.counters[d["name"]] += d.get("inc", 1)
        elif typ == "counter_reset":
            self.counters[d["name"]] = 0
        elif typ == "run_finished":
            self.finished = True
            self.finish_reason = d["reason"]
        elif typ in ("resumed", "verdict", "budget_check"):
            pass
        else:
            raise ValueError(f"unknown event type {typ!r}")

    def _set_status(self, rid: str, status: RecordStatus) -> None:
        r = self.records[rid]
        self.records[rid] = r.model_copy(update={"status": status})

    # ------------------------------------------------------------------ queries

    def active(self, kind: RecordKind | None = None) -> list[Record]:
        return [
            r
            for r in self.records.values()
            if r.status in LIVE and (kind is None or r.kind is kind)
        ]

    def active_by_key(self, key: str) -> Record | None:
        found = [r for r in self.records.values() if r.key == key and r.status in LIVE]
        return found[-1] if found else None

    def active_selection(self, stage: int) -> Record | None:
        return self.active_by_key(f"S{stage}/selection")

    def stage_companies(self, stage: int) -> tuple[str, ...] | None:
        """Companies the agent must cover at ``stage`` given the current state."""
        assert self.task is not None
        spec = self.task.stages[stage - 1]
        if spec.given_companies is not None:
            base = spec.given_companies
        else:
            sel = self.active_selection(stage - 1)
            if sel is None:
                return None
            base = tuple(sel.payload["companies"])
        return tuple(c for c in base if c not in self.unavailable)

    def pending_work(self) -> list[str]:
        """Human-readable list of missing cells and decisions, in task order."""
        assert self.task is not None
        out: list[str] = []
        for spec in self.task.stages:
            comps = self.stage_companies(spec.index)
            if comps is None:
                out.append(f"stage {spec.index}: waiting for the stage {spec.index - 1} selection")
                break
            for c in comps:
                if self.active_by_key(f"S{spec.index}/{c}/{spec.metric}") is None:
                    out.append(f"stage {spec.index}: {spec.metric} for {c}")
            if spec.keep and self.active_selection(spec.index) is None:
                out.append(f"stage {spec.index}: select top {spec.keep} by {spec.metric}")
        return out

    def pending_cells(self) -> list[dict[str, Any]]:
        assert self.task is not None
        out: list[dict[str, Any]] = []
        for spec in self.task.stages:
            comps = self.stage_companies(spec.index)
            if comps is None:
                break
            for c in comps:
                if self.active_by_key(f"S{spec.index}/{c}/{spec.metric}") is None:
                    out.append({"stage": spec.index, "company": c, "metric": spec.metric})
        return out

    def stage_view(self) -> list[dict[str, Any]]:
        assert self.task is not None
        out = []
        for spec in self.task.stages:
            comps = self.stage_companies(spec.index)
            values: dict[str, float] = {}
            for c in comps or ():
                r = self.active_by_key(f"S{spec.index}/{c}/{spec.metric}")
                if r is not None and r.value is not None:
                    values[c] = r.value
            sel = self.active_selection(spec.index)
            out.append(
                {
                    "index": spec.index,
                    "keep": spec.keep,
                    "metric": spec.metric,
                    "complete": comps is not None and len(values) == len(comps),
                    "selection": sel.payload["companies"] if sel else None,
                    "values": values,
                }
            )
        return out

    def descendants(self, root: str) -> tuple[list[str], list[str]]:
        """Split everything downstream of ``root`` into (invalidate, suspend).

        A record is invalidated if some path of *value* edges connects it to the root (its
        value was computed from the wrong record); it is suspended if it is reachable only
        through at least one scope edge (its existence depended on a decision that is now
        open). The split is a property of the graph, independent of traversal order.
        Records already rejected, superseded or invalidated are not traversed.
        """
        dead = (RecordStatus.REJECTED, RecordStatus.SUPERSEDED, RecordStatus.INVALIDATED)

        def reach(value_only: bool) -> set[str]:
            out: set[str] = set()
            stack = [root]
            while stack:
                node = stack.pop()
                for child, kind in self.children.get(node, []):
                    if child in out or child == root or self.records[child].status in dead:
                        continue
                    if value_only and kind is not EdgeKind.VALUE:
                        continue
                    out.add(child)
                    stack.append(child)
            return out

        invalid = reach(True)
        suspend = reach(False) - invalid
        return sorted(invalid, key=_rid), sorted(suspend, key=_rid)

    def reactivation_candidates(self, stage: int, selection: Record) -> dict[str, str]:
        """Suspended stage ``stage+1`` work (and below) that the new selection re-admits."""
        assert self.task is not None
        out: dict[str, str] = {}
        admitted = set(selection.payload["companies"])
        for r in sorted(self.records.values(), key=lambda x: _rid(x.record_id)):
            if r.status is not RecordStatus.SUSPENDED or r.stage != stage + 1:
                continue
            if r.kind is RecordKind.METRIC and r.company in admitted:
                value_parents = [dp.parent for dp in r.deps if dp.kind is EdgeKind.VALUE]
                if all(self.records[p].status in LIVE for p in value_parents):
                    out[r.record_id] = selection.record_id
        return out

    def is_deep(self) -> bool:
        return self.task is not None and self.task.structure is Structure.DEEP


def _rid(record_id: str) -> int:
    return int(record_id[1:])
