"""The agent loop: context -> model -> actions -> tools -> verifier -> controller -> events.

Crash consistency: the model response is committed on its own (``llm_call``) before any of
its operations run, so a committed response is not requested again. (A response that arrives
just before a crash, before that commit, is lost.) The turn's operations are computed
against an in-memory copy of the state and committed as one transaction ending in
``turn_committed``. On resume, a committed ``llm_call`` without ``turn_committed`` is processed
from the logged text, without a new model call; tool reads are deterministic functions of the
event prefix, so the re-processed turn produces identical events.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from knotrail.agent.prompts import render_table
from knotrail.agent.protocol import (
    ExcludeOp,
    MetricOp,
    ParseError,
    ReadOp,
    SelectOp,
    parse_actions,
)
from knotrail.context.policies import POLICIES
from knotrail.controller.machine import Action, KState, Trigger, TriggerKind, decide
from knotrail.core.types import (
    Dependency,
    EdgeKind,
    Record,
    RecordKind,
    RecordStatus,
    Table,
    Verdict,
)
from knotrail.domains.synthetic import METRICS, Universe, compute_metric
from knotrail.faults.catalog import FaultPlan, apply_table_fault, fault_fires, tool_error_fires
from knotrail.llm.base import LLMClient, LLMRequest, LLMResponse, estimate_messages
from knotrail.store.events import EventStore, NewEvent
from knotrail.store.state import RunState
from knotrail.verifier.rules import VerifierContext, check

AlarmSource = Callable[[RunState], dict[str, Any] | None]

ALARM_TEMPLATE = (
    "ALARM key={key} : the accepted record for stage {stage}, company {company}, "
    "metric {metric} is wrong."
)


@dataclass
class HarnessConfig:
    context: Literal["react", "summary", "state"] = "state"
    verifier: bool = True
    controller: bool = True
    shadow_verifier: bool = True
    context_budget: int = 10_000
    max_calls: int = 240
    max_prompt_tokens: int = 2_400_000
    max_completion_tokens: int = 240_000
    max_tokens_per_call: int = 1200
    infra_retries: int = 2
    alarm_template: str = ALARM_TEMPLATE

    def label(self) -> str:
        ctx = {"react": "R", "summary": "S", "state": "D"}[self.context]
        return ctx + ("+V" if self.verifier else "") + ("+K" if self.controller else "")


@dataclass
class Harness:
    store: EventStore
    universe: Universe
    config: HarnessConfig
    llm: LLMClient
    fault_plan: FaultPlan = field(default_factory=FaultPlan)
    alarm_source: AlarmSource | None = None

    def __post_init__(self) -> None:
        self.state = RunState.fold(self.store.agent_events())
        self._staged: list[NewEvent] = []
        self._turn_rereads: dict[str, Table | None] = {}

    # ------------------------------------------------------------------ event plumbing

    def _emit(
        self, typ: str, data: dict[str, Any], channel: Literal["agent", "hidden"] = "agent"
    ) -> None:
        self._staged.append(NewEvent(typ, data, channel))
        if channel == "agent":
            self.state.apply(typ, data)

    def _commit(self) -> None:
        staged, self._staged = self._staged, []
        self.store.append(staged)

    def _discard(self) -> None:
        self._staged = []
        self.state = RunState.fold(self.store.agent_events())

    # ------------------------------------------------------------------ public API

    def start(self, task_json: dict[str, Any], manifest: dict[str, Any]) -> None:
        if self.state.task is not None:
            return
        self._emit("run_started", {"task": task_json, "config": manifest})
        self._commit()

    def run(self) -> RunState:
        if self.state.pending_llm is not None:  # resume inside a turn
            self._emit("resumed", {"at_turn": self.state.pending_llm["turn"]})
            self._process_turn(
                self.state.pending_llm["turn"], self.state.pending_llm["response_text"]
            )
        while not self.state.finished:
            if self._budget_exhausted():
                self._emit("run_finished", {"reason": "budget_limit"})
                self._commit()
                break
            self._step()
        return self.state

    # ------------------------------------------------------------------ one turn

    def _budget_exhausted(self) -> bool:
        u, c = self.state.usage, self.config
        return (
            u.calls >= c.max_calls
            or u.prompt_tokens >= c.max_prompt_tokens
            or u.completion_tokens >= c.max_completion_tokens
        )

    def _step(self) -> None:
        turn = self.state.turn + 1
        messages = POLICIES[self.config.context](self.state, self.config.context_budget)
        request = LLMRequest(
            messages=tuple(messages),
            purpose="agent",
            max_tokens=self.config.max_tokens_per_call,
            view=self.view(turn),
        )
        response: LLMResponse = self.llm.complete(request)
        self._emit(
            "llm_call",
            {
                "turn": turn,
                "request_hash": request.fingerprint(),
                "est_prompt_tokens": estimate_messages(messages),
                "n_messages": len(messages),
                "response_text": response.text,
                "kind": response.kind.value,
                "model": response.model,
                "provider": response.provider,
                "usage": response.usage.model_dump(),
                "cost_usd": response.cost_usd,
                "finish_reason": response.finish_reason,
                "context_policy": self.config.context,
            },
        )
        self._commit()  # the paid response is durable before anything else happens
        self._process_turn(turn, response.text)

    def _process_turn(self, turn: int, text: str) -> None:
        self._turn_rereads = {}
        try:
            try:
                batch = parse_actions(text)
            except ParseError as exc:
                self._emit("parse_error", {"turn": turn, "error": str(exc)})
                self._message(
                    turn,
                    f"Your last response could not be parsed: {exc}. "
                    "Reply with one JSON object as specified.",
                )
            else:
                if batch.notes is not None:
                    self._emit("notes_updated", {"turn": turn, "text": batch.notes})
                for op in batch.actions:
                    if isinstance(op, ReadOp):
                        self._read(turn, op.company, op.statement, source="agent")
                    elif isinstance(op, MetricOp):
                        self._metric(turn, op)
                    elif isinstance(op, SelectOp):
                        self._select(turn, op)
                    elif isinstance(op, ExcludeOp):
                        self._exclude(turn, op)
                    else:
                        self._finish(turn)
                        break
                self._close_tasks()
            self._emit("turn_committed", {"turn": turn})
            self._commit()
        except BaseException:
            self._discard()
            raise

    # ------------------------------------------------------------------ tools

    def _read(self, turn: int, company: str, statement: str, *, source: str) -> Table | None:
        """Read through the fault injector, with the shared infrastructure retry policy."""
        pair = f"{company}/{statement}"
        visible = source == "agent"
        if company not in self.universe.companies or statement not in ("BS", "IS", "NOTES"):
            self._emit(
                "tool_read",
                {
                    "turn": turn,
                    "company": company,
                    "statement": statement,
                    "obs_id": None,
                    "table": None,
                    "source": source,
                    "visible_to_agent": visible,
                    "error": "unknown_table",
                    "text": f"read {pair}: no such table",
                },
            )
            return None
        for attempt in range(self.config.infra_retries + 1):
            prior = self.state.read_attempts[pair] - self.state.reads[pair]  # failed attempts
            err = next(
                (
                    f
                    for f in self.fault_plan.tool_errors
                    if f.company == company
                    and f.statement == statement
                    and tool_error_fires(f, prior)
                ),
                None,
            )
            if err is None:
                break
            self._emit(
                "fault_injected",
                {
                    "turn": turn,
                    "fault_id": err.fault_id,
                    "kind": "tool_error",
                    "pair": pair,
                    "code": err.code,
                },
                "hidden",
            )
            self._emit(
                "tool_read",
                {
                    "turn": turn,
                    "company": company,
                    "statement": statement,
                    "obs_id": None,
                    "table": None,
                    "source": source,
                    "visible_to_agent": False,
                    "error": err.code,
                    "attempt": attempt,
                    "text": f"read {pair} failed: {err.code}",
                },
            )
            self._emit("counter", {"name": f"fail/{pair}"})
        else:
            assert err is not None
            text = (
                f"read {pair} failed after {self.config.infra_retries} retries (error {err.code})"
            )
            if visible:
                self._message(turn, text)
            self._on_tool_error(turn, company, statement)
            return None
        if self.state.counters.get(f"fail/{pair}"):
            self._emit("counter_reset", {"name": f"fail/{pair}"})
        prior_reads = self.state.reads[pair]
        table = self.universe.table(company, statement)
        for fault in self.fault_plan.table_faults:
            if (
                fault.company == company
                and fault.statement == statement
                and fault_fires(fault, prior_reads)
            ):
                stale = (
                    self.universe.table(company, statement, stale=True)
                    if fault.fault_type.value == "stale_restatement"
                    else None
                )
                table = apply_table_fault(table, fault, stale)
                self._emit(
                    "fault_injected",
                    {
                        "turn": turn,
                        "fault_id": fault.fault_id,
                        "kind": fault.fault_type.value,
                        "pair": pair,
                        "row": fault.row,
                        "period": fault.period,
                        "read_index": prior_reads,
                        "source": source,
                    },
                    "hidden",
                )
        obs_id = f"O{self.state.next_obs}"
        self._emit(
            "tool_read",
            {
                "turn": turn,
                "company": company,
                "statement": statement,
                "obs_id": obs_id,
                "table": table.model_dump(),
                "source": source,
                "visible_to_agent": visible,
                "text": render_table(obs_id, table),
            },
        )
        return table

    # ------------------------------------------------------------------ records

    def _new_record(self, **kw: Any) -> Record:
        rec = Record(record_id=f"R{self.state.next_rec}", **kw)
        self._emit("record_proposed", {"record": rec.model_dump(mode="json")})
        return rec

    def _scope_dep(self, stage: int) -> list[Dependency]:
        if self.state.is_deep() and stage > 1:
            prev = self.state.active_selection(stage - 1)
            if prev is not None:
                return [Dependency(parent=prev.record_id, kind=EdgeKind.SCOPE)]
        return []

    def _metric(self, turn: int, op: MetricOp) -> None:
        task = self.state.task
        assert task is not None
        err = None
        if not 1 <= op.stage <= task.depth:
            err = f"stage {op.stage} does not exist"
        elif op.metric != task.stages[op.stage - 1].metric:
            err = f"stage {op.stage} requires {task.stages[op.stage - 1].metric}, not {op.metric}"
        else:
            comps = self.state.stage_companies(op.stage)
            if comps is None:
                err = (
                    f"stage {op.stage} has no company list yet (select stage {op.stage - 1} first)"
                )
            elif op.company not in comps:
                err = f"{op.company} is not in the stage {op.stage} list {list(comps)}"
        metric = METRICS.get(op.metric)
        if err is None and metric is not None:
            slots = {i.slot for i in metric.inputs}
            if set(op.inputs) != slots:
                err = f"{op.metric} needs input slots {sorted(slots)}"
            for slot, cell in op.inputs.items():
                if err is None and cell.obs not in self.state.observations:
                    err = f"input {slot} cites unknown observation {cell.obs}"
        if err is not None:
            self._message(turn, f"metric rejected by the tool: {err}")
            return
        assert metric is not None
        key = f"S{op.stage}/{op.company}/{op.metric}"
        facts: list[Record] = []
        for slot in sorted(op.inputs):
            cell = op.inputs[slot]
            table = self.state.observations[cell.obs]
            facts.append(
                self._new_record(
                    kind=RecordKind.FACT,
                    stage=op.stage,
                    company=op.company,
                    key=f"{key}/{slot}",
                    value=cell.value,
                    deps=(Dependency(parent=cell.obs, kind=EdgeKind.VALUE),),
                    payload={
                        "obs": cell.obs,
                        "statement": table.statement,
                        "row": cell.row,
                        "period": cell.period,
                        "slot": slot,
                        "turn": turn,
                    },
                )
            )
        try:
            value: float | None = compute_metric(
                op.metric, {f.payload["slot"]: f.value or 0.0 for f in facts}
            )
        except ZeroDivisionError:
            value = None
        rec = self._new_record(
            kind=RecordKind.METRIC,
            stage=op.stage,
            company=op.company,
            key=key,
            value=value,
            deps=tuple(Dependency(parent=f.record_id, kind=EdgeKind.VALUE) for f in facts)
            + tuple(self._scope_dep(op.stage)),
            payload={
                "metric": op.metric,
                "inputs": {f.payload["slot"]: f.record_id for f in facts},
                "turn": turn,
            },
        )
        self._verify_and_settle(turn, key, facts, rec)

    def _select(self, turn: int, op: SelectOp) -> None:
        task = self.state.task
        assert task is not None
        err = None
        spec = task.stages[op.stage - 1] if 1 <= op.stage <= task.depth else None
        comps = self.state.stage_companies(op.stage) if spec else None
        if spec is None or not spec.keep:
            err = f"stage {op.stage} has no selection decision"
        elif comps is None:
            err = f"stage {op.stage} has no company list yet"
        elif len(op.companies) != min(spec.keep, len(comps)) or len(set(op.companies)) != len(
            op.companies
        ):
            err = f"select exactly {min(spec.keep, len(comps))} distinct companies"
        elif not set(op.companies) <= set(comps):
            err = f"selection must come from the stage list {list(comps)}"
        basis: list[Record] = []
        if err is None:
            assert spec is not None and comps is not None
            for c in comps:
                r = self.state.active_by_key(f"S{op.stage}/{c}/{spec.metric}")
                if r is None:
                    err = f"record {spec.metric} for {c} before selecting stage {op.stage}"
                    break
                basis.append(r)
        if err is not None:
            self._message(turn, f"selection rejected by the tool: {err}")
            return
        assert spec is not None
        rec = self._new_record(
            kind=RecordKind.SELECTION,
            stage=op.stage,
            key=f"S{op.stage}/selection",
            deps=tuple(Dependency(parent=b.record_id, kind=EdgeKind.VALUE) for b in basis)
            + tuple(self._scope_dep(op.stage)),
            payload={
                "companies": list(op.companies),
                "keep": min(spec.keep, len(basis)),
                "basis": [b.record_id for b in basis],
                "turn": turn,
            },
        )
        self._verify_and_settle(turn, rec.key, [], rec)

    def _exclude(self, turn: int, op: ExcludeOp) -> None:
        """The agent applies the fallback rule itself (available in every configuration)."""
        task = self.state.task
        assert task is not None
        if op.company not in (task.stages[0].given_companies or ()) and not any(
            op.company in (s.given_companies or ()) for s in task.stages
        ):
            known = {c for r in self.state.records.values() for c in [r.company] if c}
            if op.company not in known:
                self._message(turn, f"exclude rejected by the tool: unknown company {op.company}")
                return
        self._emit(
            "unavailable", {"turn": turn, "company": op.company, "reason": op.reason, "by": "agent"}
        )
        for spec in task.stages:
            sel = self.state.active_selection(spec.index)
            if sel is not None and op.company in sel.payload["companies"]:
                self._emit(
                    "record_status",
                    {
                        "record_id": sel.record_id,
                        "status": "superseded",
                        "reason": f"{op.company} excluded",
                    },
                )

    # ------------------------------------------------------------------ verification

    def _verifier_ctx(self, turn: int, live: bool) -> VerifierContext:
        assert self.state.task is not None

        def reread(company: str, statement: str) -> Table | None:
            pair = f"{company}/{statement}"
            if pair not in self._turn_rereads:
                self._turn_rereads[pair] = self._read(turn, company, statement, source="verifier")
            return self._turn_rereads[pair]

        return VerifierContext(
            task=self.state.task,
            observed=self.state.observations.__getitem__,
            reread=reread if live else None,
            latest_document=self.universe.latest_document_id,
            record=self.state.records.__getitem__,
        )

    def _verify_and_settle(self, turn: int, key: str, facts: list[Record], rec: Record) -> None:
        verdicts: list[Verdict] = []
        if self.config.verifier:
            ctx = self._verifier_ctx(turn, live=True)
            verdicts = [check(f, ctx) for f in facts] + [check(rec, ctx)]
            for v in verdicts:
                self._emit(
                    "verdict", {"turn": turn, "key": key, "verdict": v.model_dump(mode="json")}
                )
        elif self.config.shadow_verifier:
            ctx = self._verifier_ctx(turn, live=False)
            for f in [*facts, rec]:
                v = check(f, ctx)
                self._emit(
                    "shadow_verdict",
                    {"turn": turn, "key": key, "verdict": v.model_dump(mode="json")},
                    "hidden",
                )
        all_records = [*facts, rec]
        rejected = [v for v in verdicts if v.decision == "reject"]
        warned = [v for v in verdicts if v.decision == "warn"]
        if rejected:
            reasons = [r for v in rejected for r in v.reasons]
            for r in all_records:
                self._emit(
                    "record_status",
                    {"record_id": r.record_id, "status": "rejected", "reason": "; ".join(reasons)},
                )
            self._emit("counter", {"name": f"rej/{key}"})
            self._on_reject(turn, key, rec, rejected)
            return
        if warned:
            if self.config.controller:
                seen = self.state.counters.get(f"warn/{key}", 0) > 0
                self._emit("counter", {"name": f"warn/{key}"})
                d = decide(
                    Trigger(
                        TriggerKind.WARN,
                        key,
                        company=rec.company,
                        statement=facts[0].payload["statement"] if facts else None,
                        record_id=rec.record_id,
                    ),
                    self._kstate(key),
                    warned_before=seen,
                )
                self._apply_decision(turn, d)
                if d.to_state is not KState.ACCEPTED_WARNED:
                    for r in all_records:
                        self._emit(
                            "record_status",
                            {
                                "record_id": r.record_id,
                                "status": "rejected",
                                "reason": "R4 warning: re-read requested",
                            },
                        )
                    return
            self._emit("record_flagged", {"record_id": rec.record_id, "flag": "R4"})
        self._accept(turn, all_records, rec)

    def _accept(self, turn: int, records: list[Record], rec: Record) -> None:
        old = self.state.active_by_key(rec.key)
        for r in records:
            prev = self.state.active_by_key(r.key)
            if prev is not None and prev.record_id != r.record_id:
                self._emit(
                    "record_status",
                    {
                        "record_id": prev.record_id,
                        "status": "superseded",
                        "reason": f"replaced by {r.record_id}",
                    },
                )
            self._emit(
                "record_status", {"record_id": r.record_id, "status": "active", "reason": ""}
            )
        if rec.kind is RecordKind.SELECTION and self.config.controller:
            stage = rec.stage or 0
            if old is not None:  # a re-selection: work scoped by the old list is re-examined
                inv, sus = self.state.descendants(old.record_id)
                scoped = [
                    x for x in inv + sus if self.state.records[x].status is RecordStatus.ACTIVE
                ]
                if scoped:
                    self._emit(
                        "invalidation",
                        {
                            "turn": turn,
                            "root": old.record_id,
                            "invalidated": [],
                            "suspended": scoped,
                            "reason": "re-selection",
                        },
                    )
            rewired = self.state.reactivation_candidates(stage, rec)
            if rewired:
                self._emit(
                    "reactivated", {"turn": turn, "selection": rec.record_id, "rewired": rewired}
                )

    # ------------------------------------------------------------------ controller hooks

    def _kstate(self, key: str) -> KState:
        return KState(self.state.controller.get(key, "OK"))

    def _apply_decision(self, turn: int, d: Any) -> None:
        self._emit(
            "controller",
            {
                "turn": turn,
                "key": d.key,
                "from": d.from_state.value,
                "to": d.to_state.value,
                "rule": d.rule,
                "actions": [a.kind for a in d.actions],
            },
        )
        for a in d.actions:
            self._apply_action(turn, a)

    def _apply_action(self, turn: int, a: Action) -> None:
        if a.kind == "task":
            if a.task_kind == "fallback":
                self._message(turn, a.text)
                return
            statement = None
            parts = a.key.split("/")
            if len(parts) == 2:  # tool-error pair "C01/BS"
                statement = parts[1]
            self._emit(
                "task_added",
                {
                    "turn": turn,
                    "task": {
                        "task_id": f"T{turn}-{a.key}",
                        "kind": a.task_kind,
                        "key": a.key,
                        "company": a.company,
                        "statement": statement,
                        "text": a.text,
                        "min_obs": self.state.next_obs,
                        "min_rec": self.state.next_rec,
                    },
                },
            )
            self._message(turn, f"CONTROLLER: {a.text}")
        elif a.kind == "invalidate":
            self._invalidate(turn, a.record_id, reason=a.key, include_sources=True)
        elif a.kind == "unavailable":
            assert a.company is not None
            self._emit("unavailable", {"turn": turn, "company": a.company, "reason": a.text})
            for spec in self.state.task.stages if self.state.task else ():
                sel = self.state.active_selection(spec.index)
                if sel is not None and a.company in sel.payload["companies"]:
                    self._invalidate(turn, sel.record_id, reason=f"{a.company} unavailable")
        elif a.kind == "accept_flagged":
            pass  # acceptance happens in _verify_and_settle
        elif a.kind == "stop":
            self._emit("run_finished", {"reason": "controller_budget_stop"})

    def _invalidate(
        self, turn: int, record_id: str | None, reason: str, include_sources: bool = False
    ) -> None:
        """Invalidate a record and its provenance closure.

        With ``include_sources`` (alarms), the observations its facts cite are treated as
        suspect too, so every other record computed from the same read is invalidated: the
        alarm names a record, but the error entered through a source.
        """
        if record_id is None or record_id not in self.state.records:
            return
        rec = self.state.records[record_id]
        facts = [
            d.parent
            for d in rec.deps
            if d.kind is EdgeKind.VALUE
            and d.parent in self.state.records
            and self.state.records[d.parent].kind is RecordKind.FACT
        ]
        roots = [record_id, *facts]
        sources = (
            sorted(
                {
                    d.parent
                    for f in facts
                    for d in self.state.records[f].deps
                    if d.parent in self.state.observations
                }
            )
            if include_sources
            else []
        )
        invalid: set[str] = set(roots)
        suspended: set[str] = set()
        for root in roots + sources:
            i, s = self.state.descendants(root)
            invalid |= set(i)
            suspended |= set(s)
        self._emit(
            "invalidation",
            {
                "turn": turn,
                "root": record_id,
                "sources": sources,
                "reason": reason,
                "invalidated": sorted(invalid, key=lambda x: int(x[1:])),
                "suspended": sorted(suspended - invalid, key=lambda x: int(x[1:])),
            },
        )

    def _on_reject(self, turn: int, key: str, rec: Record, rejected: list[Verdict]) -> None:
        failed = {r for v in rejected for r in v.failed_rules}
        reasons = "; ".join(r for v in rejected for r in v.reasons)
        if not self.config.controller:
            self._message(turn, f"VERIFIER rejected {key}: {reasons}")
            return
        facts = [
            self.state.records[d.parent]
            for d in rec.deps
            if d.kind is EdgeKind.VALUE
            and d.parent in self.state.records
            and self.state.records[d.parent].kind is RecordKind.FACT
        ]
        statement = facts[0].payload["statement"] if facts else None
        n = self.state.counters.get(f"rej/{key}", 1)
        if failed & {"R1", "R2", "R5"}:
            kind = TriggerKind.REJECT_SOURCE
        elif "R3" in failed:
            kind = TriggerKind.REJECT_IDENTITY
        else:
            kind = TriggerKind.REJECT_DERIVED
        source: Literal["primary", "notes"] = "notes" if statement == "NOTES" else "primary"
        if source == "notes" and kind is TriggerKind.REJECT_SOURCE:
            statement = "NOTES"
        d = decide(
            Trigger(
                kind,
                key,
                company=rec.company,
                statement=statement,
                record_id=rec.record_id,
                consecutive=n,
                source=source,
            ),
            self._kstate(key),
        )
        self._message(turn, f"VERIFIER rejected {key}: {reasons}")
        self._apply_decision(turn, d)

    def _on_tool_error(self, turn: int, company: str, statement: str) -> None:
        if not self.config.controller:
            return
        pair = f"{company}/{statement}"
        n = self.state.counters.get(f"fail/{pair}", 0)
        d = decide(
            Trigger(
                TriggerKind.TOOL_ERROR, pair, company=company, statement=statement, consecutive=n
            ),
            self._kstate(pair),
        )
        self._apply_decision(turn, d)

    def _close_tasks(self) -> None:
        for tid, t in list(self.state.tasks.items()):
            key = t["key"]
            if len(key.split("/")) == 2:  # tool-error pair: closed by a later successful read
                done = any(
                    int(o[1:]) >= t["min_obs"]
                    for o, tb in self.state.observations.items()
                    if f"{tb.company}/{tb.statement}" == key
                )
            else:
                rec = self.state.active_by_key(key)
                done = rec is not None and int(rec.record_id[1:]) >= t["min_rec"]
            if t["company"] in self.state.unavailable:
                done = True
            if done:
                self._emit("task_done", {"task_id": tid})

    # ------------------------------------------------------------------ finishing and alarms

    def _finish(self, turn: int) -> None:
        self._emit("finish_requested", {"turn": turn})
        alarm = self.alarm_source(self.state) if self.alarm_source else None
        if alarm is None:
            self._emit("run_finished", {"reason": "agent_finished"})
            return
        text = self.config.alarm_template.format(**alarm)
        self._emit("alarm", {"turn": turn, **alarm, "text": text})
        self._message(turn, text)
        if self.config.controller:
            rec = self.state.active_by_key(alarm["key"])
            d = decide(
                Trigger(
                    TriggerKind.ALARM,
                    alarm["key"],
                    company=alarm.get("company"),
                    record_id=rec.record_id if rec else None,
                ),
                self._kstate(alarm["key"]),
            )
            self._apply_decision(turn, d)

    def _message(self, turn: int, text: str) -> None:
        self._emit("message", {"turn": turn, "text": text})

    # ------------------------------------------------------------------ scripted-agent view

    def view(self, turn: int) -> dict[str, Any]:
        """Structured, agent-visible state for scripted policies (no hidden events, no gold)."""
        s = self.state
        tables: dict[str, Any] = {}
        for obs_id, table in s.observations.items():
            if s.obs_source.get(obs_id) != "agent":
                continue
            k = f"{table.company}/{table.statement}"
            n = int(obs_id[1:])
            if k not in tables or tables[k]["n"] < n:
                tables[k] = {
                    "obs": obs_id,
                    "n": n,
                    "table": {"rows": table.rows, "unit": table.unit},
                }
        latest_rec: dict[str, int] = {}
        for r in s.records.values():
            if r.status is RecordStatus.ACTIVE:
                latest_rec[r.key] = max(latest_rec.get(r.key, 0), int(r.record_id[1:]))
        return {
            "turn": turn,
            "notes": s.notes,
            "controller_on": self.config.controller,
            "new_messages": [h.text for h in s.history if h.role == "harness" and h.turn == s.turn],
            "next_obs": s.next_obs,
            "next_rec": s.next_rec,
            "tables": tables,
            "tasks": list(s.tasks.values()),
            "pending_cells": s.pending_cells(),
            "stages": s.stage_view(),
            "latest_record_num": latest_rec,
            "unavailable": sorted(s.unavailable),
        }
