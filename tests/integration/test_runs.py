"""End-to-end offline runs with the scripted agent.

These are mechanics tests of the harness. The scripted agent is a deterministic rule-based
stand-in; nothing here measures LLM capability.
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from knotrail.core.types import Structure
from knotrail.runner.run import ModelSpec, RunSpec, resume, run
from knotrail.store.events import EventStore, SimulatedCrash

CONFIGS = {
    "R": dict(context="react", verifier=False, controller=False),
    "S+V": dict(context="summary", verifier=True, controller=False),
    "D+V": dict(context="state", verifier=True, controller=False),
    "D": dict(context="state", verifier=False, controller=False),
    "D+K": dict(context="state", verifier=False, controller=True),
    "D+V+K": dict(context="state", verifier=True, controller=True),
}


@pytest.mark.parametrize("label", sorted(CONFIGS))
@pytest.mark.parametrize("structure", [Structure.DEEP, Structure.FLAT])
def test_clean_runs_complete_in_every_configuration(
    tmp_path: Path, label: str, structure: Structure
) -> None:
    r = run(RunSpec(run_id="r", structure=structure, harness=CONFIGS[label]), tmp_path)
    assert r["outcome"] == "correct", r
    assert r["model_kind"] == "scripted"
    assert r["max_est_prompt_tokens"] <= 10_000


def test_same_spec_gives_identical_trace(tmp_path: Path) -> None:
    spec = RunSpec(run_id="a", condition="C1", depth=6, harness=CONFIGS["D+V+K"])
    a = run(spec, tmp_path / "1")
    b = run(spec, tmp_path / "2")
    assert a["trace_hash"] == b["trace_hash"]


@pytest.mark.parametrize("depth", [3, 6])
@pytest.mark.parametrize("family", [0, 1, 2])
def test_alarm_invalidation_matches_independent_oracle_closure(
    tmp_path: Path, depth: int, family: int
) -> None:
    for structure in (Structure.DEEP, Structure.FLAT):
        r = run(
            RunSpec(
                run_id=f"{structure.value}",
                condition="C1",
                depth=depth,
                family_index=family,
                structure=structure,
                harness=CONFIGS["D+K"],
            ),
            tmp_path,
        )
        assert r["invalidation"]["matches_oracle"], r["invalidation"]
        assert r["outcome"] == "correct"


def test_patching_agent_needs_the_controller_only_in_deep_tasks(tmp_path: Path) -> None:
    """The mechanism behind H1, shown with a scripted agent that only patches the flagged cell."""
    out = {}
    for label in ("D", "D+K"):
        for structure in (Structure.DEEP, Structure.FLAT):
            r = run(
                RunSpec(
                    run_id=f"{label}-{structure.value}",
                    condition="C1",
                    depth=6,
                    structure=structure,
                    harness=CONFIGS[label],
                    model=ModelSpec(scripted={"alarm_response": "patch"}),
                ),
                tmp_path,
            )
            out[(label, structure)] = r
    assert out[("D", Structure.DEEP)]["decision_accuracy"] < 1.0
    assert out[("D", Structure.FLAT)]["decision_accuracy"] == 1.0
    assert out[("D+K", Structure.DEEP)]["decision_accuracy"] == 1.0
    assert out[("D+K", Structure.FLAT)]["decision_accuracy"] == 1.0
    assert out[("D", Structure.DEEP)]["f_corrected"]  # it did fix the flagged cell itself


def test_replay_reproduces_the_recorded_run(tmp_path: Path) -> None:
    rec = run(RunSpec(run_id="rec", condition="C1", harness=CONFIGS["D+V+K"]), tmp_path)
    rep = run(
        RunSpec(
            run_id="rep",
            condition="C1",
            harness=CONFIGS["D+V+K"],
            model=ModelSpec(backend="replay", replay_from=str(tmp_path / "rec.sqlite")),
        ),
        tmp_path,
    )
    assert rep["model_kind"] == "replay"
    for k in ("cell_accuracy", "decision_accuracy", "llm_calls", "events", "outcome"):
        assert rep[k] == rec[k]


@pytest.mark.parametrize("condition", ["C0", "C1", "C3_explicit", "C3_implicit"])
def test_resume_after_crash_at_random_points_is_identical(tmp_path: Path, condition: str) -> None:
    base = RunSpec(run_id="full", condition=condition, harness=CONFIGS["D+V+K"])
    full = run(base, tmp_path)
    rng = random.Random(condition)
    for i, k in enumerate(sorted(rng.sample(range(2, full["events"]), 12))):
        spec = base.model_copy(update={"run_id": f"crash{i}", "crash_after_events": k})
        with pytest.raises(SimulatedCrash):
            run(spec, tmp_path)
        path = tmp_path / f"crash{i}.sqlite"
        with EventStore(path) as s:
            assert s.length <= k and s.verify_chain()
            llm_before = sum(1 for e in s.all_events() if e.type == "llm_call")
        resumed = resume(path)
        assert resumed["trace_hash"] == full["trace_hash"], (k, condition)
        assert resumed["llm_calls"] == full["llm_calls"]  # no response was requested twice
        with EventStore(path) as s:
            calls = [e for e in s.all_events() if e.type == "llm_call"]
            assert len({c.data["turn"] for c in calls}) == len(calls)
        assert llm_before <= full["llm_calls"]


def test_hidden_events_never_reach_agent_context(tmp_path: Path) -> None:
    run(RunSpec(run_id="h", condition="fault", harness=CONFIGS["D+V+K"]), tmp_path)
    with EventStore(tmp_path / "h.sqlite") as s:
        hidden = s.hidden_events()
        assert any(e.type == "fault_injected" for e in hidden)
        assert any(e.type == "oracle_expectation" for e in hidden)
        visible = " ".join(
            e.data.get("text", "") + e.data.get("response_text", "") for e in s.agent_events()
        )
        assert "fault" not in visible.lower()
        assert "cat-" not in visible  # fault ids
