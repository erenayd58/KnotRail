"""Recurrence pilot: cost, prompt caps, labelling, oracle isolation, resume and analysis.

All runs here use the SIMULATED pilot model; no result in this file is about a language model.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from knotrail.eval.pilot.analysis import analyse, load
from knotrail.eval.pilot.items import PilotKey, generate_items
from knotrail.eval.pilot.runner import (
    PilotConfig,
    PilotRunner,
    items_for,
    prompt_budget_check,
    worst_case_cost,
)
from knotrail.eval.pilot.signature import label
from knotrail.eval.pilot.simulate import SimParams, SimulatedPilotModel
from knotrail.llm.base import LLMRequest, LLMResponse, ProviderError, ResponseKind
from knotrail.llm.ledger import Price
from knotrail.pilot.prompts import PilotItem, generator_request, parse_answer, parse_verdict

SMALL = PilotConfig(limit_items=15)


def _model(cfg: PilotConfig, seed: int = 1, params: SimParams | None = None) -> SimulatedPilotModel:
    return SimulatedPilotModel(
        {i.item_id: (i, k) for i, k in items_for(cfg)}, params or SimParams(), seed
    )


class Recording:
    """Wraps a client; records every request and can fail or stop on chosen calls."""

    def __init__(
        self,
        inner: SimulatedPilotModel,
        fail: set[str] = frozenset(),
        stop_after: int | None = None,
    ) -> None:
        self.inner, self.fail, self.stop_after = inner, set(fail), stop_after
        self.kind, self.model_name = inner.kind, inner.model_name
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        if self.stop_after is not None and len(self.requests) >= self.stop_after:
            raise KeyboardInterrupt("simulated kill")
        self.requests.append(request)
        if (request.view or {}).get("call_id") in self.fail:
            raise ProviderError("simulated provider outage")
        return self.inner.complete(request)


def test_protocol_cost_ceiling_is_reproduced() -> None:
    est = worst_case_cost(PilotConfig(), Price(0.09, 0.36))
    assert est["total_calls"] == 5148
    assert est["worst_case_usd"] == pytest.approx(2.890836, abs=1e-9)


def test_every_prompt_fits_the_protocol_caps() -> None:
    assert prompt_budget_check(PilotConfig())["within_caps"]


def test_items_are_deterministic_and_balanced() -> None:
    a, b = generate_items(), generate_items()
    assert [i for i, _ in a] == [i for i, _ in b]
    strata = [i.stratum for i, _ in a]
    assert {s: strata.count(s) for s in set(strata)} == {
        "row_selection": 40,
        "period_unit": 40,
        "multi_step_ratio_selection": 40,
    }


def _first(stratum: str) -> tuple[PilotItem, PilotKey]:
    return next((i, k) for i, k in generate_items() if i.stratum == stratum)


def test_signatures_name_the_mistake() -> None:
    item, key = _first("period_unit")
    assert key.gold_cell is not None
    c, st, row, period = key.gold_cell
    t = item.tables[0]
    other = next(p for p in t.periods if p != period)
    ok = parse_answer(json.dumps({"answer": key.gold_value}))
    assert label(item, key, ok).signature == "correct"
    wrong_period = t.value(row, other) * key.requested_scale
    sig = label(item, key, parse_answer(json.dumps({"answer": wrong_period})))
    assert sig.signature == f"cell:{c}.{st}.{row}[{other}]x1"
    unscaled = t.value(row, period)
    sig = label(item, key, parse_answer(json.dumps({"answer": unscaled})))
    assert sig.signature.startswith(f"cell:{c}.{st}.{row}[{period}]x") and not sig.correct
    assert label(item, key, parse_answer("no json")).signature == "unparseable"
    assert label(item, key, parse_answer('{"abstain": true}')).signature == "abstain"

    item, key = _first("multi_step_ratio_selection")
    other_c = next(t.company for t in item.tables if t.company != key.gold_company)
    sig = label(item, key, parse_answer(json.dumps({"answer": 1.0, "company": other_c})))
    assert sig.signature == f"company:{other_c}"
    pct = 100 * key.gold_value
    sig = label(item, key, parse_answer(json.dumps({"answer": pct, "company": key.gold_company})))
    assert sig.signature == "ratio:percent"


def test_parsing_is_strict() -> None:
    assert parse_answer('```json\n{"answer": "1,234.5"}\n```').value == 1234.5
    assert parse_answer('{"answer": true}').status == "unparseable"
    assert parse_verdict('{"verdict": "accept"}') == "accept"
    assert parse_verdict('{"verdict": "maybe"}') is None


def test_oracle_never_reaches_a_request(tmp_path: Path) -> None:
    client = Recording(_model(SMALL))
    PilotRunner(tmp_path / "p.sqlite", client, SMALL).run()
    keys = {k.item_id: k for _, k in items_for(SMALL)}
    blob = "\n".join(m.content for r in client.requests for m in r.messages)
    for k in keys.values():
        assert k.canary not in blob
    assert "gold" not in blob.lower() and "oracle" not in blob.lower()
    assert all(r.independent for r in client.requests)
    # generator requests depend on the public item and the anchor text only
    item = items_for(SMALL)[0][0]
    assert generator_request(item, "fresh").messages == generator_request(item, "anchor").messages


def test_branch_contexts_differ_only_where_intended() -> None:
    item = items_for(SMALL)[0][0]
    cand = '{"answer": 1, "company": null, "abstain": false}'
    s = generator_request(item, "same", failed_candidate=cand).messages
    d = generator_request(item, "diverse", failed_candidate=cand).messages
    assert s[2:] == d[2:]  # same failed candidate and the same generic rejection
    assert s[0] != d[0] and s[1] != d[1]  # different method and table rendering


def test_resume_after_kill_gives_the_same_record(tmp_path: Path) -> None:
    ref = tmp_path / "ref.sqlite"
    PilotRunner(ref, _model(SMALL), SMALL).run()
    path = tmp_path / "killed.sqlite"
    with pytest.raises(KeyboardInterrupt):
        PilotRunner(path, Recording(_model(SMALL), stop_after=37), SMALL).run()
    second = Recording(_model(SMALL))
    PilotRunner(path, second, SMALL).run()
    a, b = analyse(ref), analyse(path)
    for k in (
        "recurrence",
        "error_rate",
        "persistence",
        "anchoring",
        "diversification",
        "difficulty",
        "verifier",
        "usage",
    ):
        assert a[k] == b[k]
    ids = [r.view["call_id"] for r in second.requests]  # type: ignore[index]
    assert len(ids) == len(set(ids)) and b["usage"]["calls"] == a["usage"]["calls"]


def test_resume_refuses_a_different_backend(tmp_path: Path) -> None:
    path = tmp_path / "p.sqlite"
    PilotRunner(path, _model(PilotConfig(limit_items=2)), PilotConfig(limit_items=2)).run()

    class Fake(Recording):
        pass

    fake = Fake(_model(PilotConfig(limit_items=2)))
    fake.kind = ResponseKind.LIVE
    with pytest.raises(ValueError):
        PilotRunner(path, fake, PilotConfig(limit_items=2)).run()


def test_failures_are_missing_not_replaced(tmp_path: Path) -> None:
    path = tmp_path / "p.sqlite"
    clean = tmp_path / "clean.sqlite"
    PilotRunner(clean, _model(SMALL), SMALL).run()
    first = load(clean)["eligible"][0]
    client = Recording(_model(SMALL), fail={f"{first}/same/0", f"{first}/fresh/1"})
    PilotRunner(path, client, SMALL).run()
    a = analyse(path)
    assert a["failed_calls"] == 2
    assert a["missing_samples"] == {"same": 1, "fresh": 1}
    assert a["anchoring"]["incomplete_items"] == 1
    assert a["diversification"]["incomplete_items"] == 1
    assert a["persistence"]["incomplete_items"] == 1
    lo, hi = a["diversification"]["mean_bounds_with_missing"]
    assert lo <= hi
    assert not a["gate"]["persistence_passed"] and not a["gate"]["diversification_passed"]


def test_protocol_v1_runs_are_still_analysed_as_v1(tmp_path: Path) -> None:
    cfg = PilotConfig(limit_items=15, protocol="v1")
    path = tmp_path / "v1.sqlite"
    PilotRunner(path, _model(cfg), cfg).run()
    a = analyse(path)
    assert a["protocol"] == "v1" and set(a["contrasts"]) == {"S-F", "S-D"}
    assert worst_case_cost(PilotConfig(protocol="v1"), Price(0.09, 0.36))["total_calls"] == 5148


def test_budget_stop_keeps_the_plan_open_and_resumes(tmp_path: Path) -> None:
    from knotrail.llm.ledger import BudgetExceeded

    class Capped(Recording):
        def complete(self, request: LLMRequest) -> LLMResponse:
            if len(self.requests) >= 20:
                raise BudgetExceeded("cap")
            return super().complete(request)

    path = tmp_path / "p.sqlite"
    out = PilotRunner(path, Capped(_model(SMALL)), SMALL).run()
    assert out["stopped"] == "budget" and out["eligible"] is None  # stopped inside phase A
    assert load(path)["eligible"] == [] and not load(path)["finished"]
    PilotRunner(path, _model(SMALL), SMALL).run()
    ref = tmp_path / "ref.sqlite"
    PilotRunner(ref, _model(SMALL), SMALL).run()
    assert analyse(path)["persistence"] == analyse(ref)["persistence"]


def test_simulation_is_labelled_as_such(tmp_path: Path) -> None:
    path = tmp_path / "p.sqlite"
    PilotRunner(path, _model(SMALL), SMALL).run()
    a = analyse(path)
    assert a["backend_kind"] == "simulated"
    assert a["evidence_label"].startswith("SIMULATION")
    assert a["usage"]["kinds"] == {"simulated": a["usage"]["calls"]}


@pytest.mark.slow
def test_v2_gate_separates_persistence_from_anchoring() -> None:
    from knotrail.eval.pilot.power import SCENARIOS, power_study

    names = (
        "null_homogeneous",
        "difficulty_scattered_errors",
        "systematic_persistence",
        "anchoring_only",
    )
    res = power_study(reps=2, scenarios={k: SCENARIOS[k] for k in names})["scenarios"]
    assert res["null_homogeneous"]["verdicts"].get("positive_screen", 0) == 0
    assert res["difficulty_scattered_errors"]["verdicts"] == {
        "persistence_without_diversification_benefit": 2
    }
    assert res["systematic_persistence"]["verdicts"] == {"positive_screen": 2}
    assert res["anchoring_only"]["verdicts"] == {"diversification_benefit_without_persistence": 2}
    assert res["anchoring_only"]["means"]["anchoring_A"] > 0.3
    assert abs(res["null_homogeneous"]["means"]["persistence_E"]) < 0.1
