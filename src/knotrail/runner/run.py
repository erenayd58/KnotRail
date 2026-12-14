"""Run orchestration: build a run from a typed spec, execute, resume, score.

The runner is the only place where agent-side components and the oracle meet: it builds the
fault plan and the alarm callback from the oracle, hands the harness only the task spec,
and scores after the run.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from knotrail import __version__
from knotrail.agent.loop import Harness, HarnessConfig
from knotrail.agent.prompts import PROMPT_VERSION
from knotrail.agent.scripted import ScriptedAgent, ScriptedAgentConfig
from knotrail.core.types import Structure
from knotrail.domains.synthetic import generate_universe
from knotrail.eval.oracle import alarm_once, design_c1, design_c3, task_of
from knotrail.eval.scorer import score_run
from knotrail.eval.taskgen import generate_family
from knotrail.faults.catalog import FaultPlan, FaultType
from knotrail.llm.base import LLMClient
from knotrail.store.events import EventStore, NewEvent, canonical


class ModelSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    backend: Literal["scripted", "live", "replay"] = "scripted"
    scripted: dict[str, Any] = Field(default_factory=dict)
    replay_from: str | None = None
    live: dict[str, Any] = Field(default_factory=dict)


class RunSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str
    universe_seed: int = 20261214
    task_seed: int = 7
    family_index: int = 0
    depth: Literal[3, 6] = 3
    structure: Structure = Structure.DEEP
    harness: dict[str, Any] = Field(default_factory=dict)  # HarnessConfig fields
    condition: Literal["C0", "C1", "C3_explicit", "C3_implicit", "fault"] = "C0"
    fault_type: FaultType = FaultType.PLAUSIBLE_DEVIATION  # for C1 and "fault"
    rep: int = 0
    model: ModelSpec = Field(default_factory=ModelSpec)
    crash_after_events: int | None = None  # test hook: emulate a process death

    def config_hash(self) -> str:
        body = self.model_dump(mode="json", exclude={"run_id", "crash_after_events"})
        return hashlib.sha256(canonical(body).encode()).hexdigest()[:16]


def _git_sha() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True, timeout=5
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def build_llm(spec: RunSpec, allow_paid: bool = False) -> LLMClient:
    m = spec.model
    if m.backend == "scripted":
        return ScriptedAgent(ScriptedAgentConfig(**m.scripted))
    if m.backend == "replay":
        from knotrail.llm.replay import ReplayClient

        assert m.replay_from, "replay needs replay_from"
        return ReplayClient(EventStore(m.replay_from))
    from knotrail.live import build_openrouter_client

    return build_openrouter_client(m.live, allow_paid=allow_paid)


def prepare(spec: RunSpec) -> dict[str, Any]:
    universe = generate_universe(spec.universe_seed)
    family = generate_family(universe, spec.family_index, spec.depth, spec.task_seed)
    task = task_of(family, spec.structure)
    plan, alarm, expected_unavailable = FaultPlan(), None, []
    if spec.condition == "C1":
        d = design_c1(universe, family, spec.fault_type, spec.rep)
        plan, alarm = d["fault_plan"], d["alarm"]
    elif spec.condition in ("C3_explicit", "C3_implicit"):
        d3 = design_c3(universe, family, spec.condition.split("_")[1], spec.rep)
        plan = d3["fault_plan"]
        if spec.condition == "C3_explicit":  # no source works: the fallback rule applies
            expected_unavailable = [d3["company"]]
    elif spec.condition == "fault":
        restated = tuple(
            c
            for c in (task.stages[0].given_companies or ())
            if universe.companies[c].document_version > 1
        )
        plan = catalog_fault_plan(task, spec.fault_type, spec.rep, restated)
    return {
        "universe": universe,
        "family": family,
        "task": task,
        "fault_plan": plan,
        "alarm": alarm,
        "expected_unavailable": expected_unavailable,
    }


def catalog_fault_plan(
    task: Any, fault_type: FaultType, rep: int, restated: tuple[str, ...] = ()
) -> FaultPlan:
    """One first-read fault of the given catalogue type on a stage-1 company.

    The row is a stage-1 metric input when the type applies to it; otherwise (sibling shift,
    similar label) a row of the same statement for which the type is defined.
    """
    from knotrail.domains.synthetic import METRICS
    from knotrail.faults.catalog import SIBLINGS, SIMILAR_ROWS, TableFault

    st = task.stages[0]
    comps = sorted(st.given_companies or ())
    inputs = METRICS[st.metric].inputs
    valid = {FaultType.SIBLING_SHIFT: SIBLINGS, FaultType.SIMILAR_LABEL: SIMILAR_ROWS}.get(
        fault_type
    )
    inp = next((i for i in inputs if valid is None or i.row in valid), inputs[0])
    row = inp.row
    if valid is not None and row not in valid:
        row = sorted(valid)[0]
    company = comps[rep % len(comps)]
    if fault_type is FaultType.STALE_RESTATEMENT and restated:
        company = sorted(restated)[rep % len(restated)]
    return FaultPlan(
        table_faults=(
            TableFault(
                fault_id=f"cat-{fault_type.value}",
                fault_type=fault_type,
                company=company,
                statement=inp.statement
                if valid is None or inp.row in valid
                else (
                    "BS"
                    if row
                    in (
                        "cash",
                        "receivables",
                        "inventory",
                        "short_term_debt",
                        "trade_payables",
                        "long_term_debt",
                        "ppe",
                        "current_assets",
                        "total_assets",
                        "equity_parent",
                        "total_equity",
                        "current_liabilities",
                    )
                    else "IS"
                ),
                row=row,
                period=inp.period,
                persistence="every_read"
                if fault_type is FaultType.PERSISTENT_SILENT
                else "first_read",
            ),
        )
    )


def run(spec: RunSpec, out_dir: str | Path, *, allow_paid: bool = False) -> dict[str, Any]:
    """Start (or continue) a run in ``out_dir/<run_id>.sqlite`` and score it when finished."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{spec.run_id}.sqlite"
    prep = prepare(spec)
    store = EventStore(path, crash_after=spec.crash_after_events)
    try:
        llm = build_llm(spec, allow_paid=allow_paid)
        hcfg = HarnessConfig(**spec.harness)
        harness = Harness(
            store=store,
            universe=prep["universe"],
            config=hcfg,
            llm=llm,
            fault_plan=prep["fault_plan"],
            alarm_source=alarm_once(prep["alarm"]) if prep["alarm"] else None,
        )
        if store.get_meta("spec") is None:
            store.set_meta("spec", spec.model_dump(mode="json"))
            store.set_meta(
                "manifest",
                {
                    "knotrail_version": __version__,
                    "git_sha": _git_sha(),
                    "prompt_version": PROMPT_VERSION,
                    "config_hash": spec.config_hash(),
                    "model_kind": llm.kind.value,
                    "model": llm.model_name,
                    "harness_label": hcfg.label(),
                },
            )
        if store.length == 0:  # oracle-side expectation, hidden from the agent
            store.append(
                [
                    NewEvent(
                        "oracle_expectation",
                        {
                            "unavailable": prep["expected_unavailable"],
                            "alarm": prep["alarm"],
                            "fault_plan": prep["fault_plan"].model_dump(mode="json"),
                        },
                        "hidden",
                    )
                ]
            )
        harness.start(
            prep["task"].model_dump(mode="json"),
            {
                "label": hcfg.label(),
                "condition": spec.condition,
                "model_kind": llm.kind.value,
                "config_hash": spec.config_hash(),
            },
        )
        harness.run()
        result = score_run(store, prep["universe"])
        result.update(
            {
                "run_id": spec.run_id,
                "label": hcfg.label(),
                "condition": spec.condition,
                "model_kind": llm.kind.value,
                "config_hash": spec.config_hash(),
                "trace_hash": store.content_hash(exclude_types=("resumed",)),
                "events": store.length,
            }
        )
        store.set_meta("score", result)
        return result
    finally:
        store.close()


def resume(path: str | Path, *, allow_paid: bool = False) -> dict[str, Any]:
    with EventStore(path) as store:
        spec = RunSpec.model_validate(store.get_meta("spec"))
    spec = spec.model_copy(update={"crash_after_events": None})
    return run(spec, Path(path).parent, allow_paid=allow_paid)


def load_score(path: str | Path) -> dict[str, Any] | None:
    with EventStore(path) as store:
        s = store.get_meta("score")
        return json.loads(json.dumps(s)) if s is not None else None
