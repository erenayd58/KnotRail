"""Policy lab: decision trees are exact and agree with ``evaluate``; inputs are validated."""

from __future__ import annotations

import pytest

from knotrail.recovery.explain import policy_lab, scenario_from

KEYS = ("correct", "wrong", "abstain", "cost_units", "loss")


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"policy": "projection"},
        {"policy": "fixed_check", "sigma": 0.5, "budget": 8},
        {"policy": "escalate_1", "pi": 0.6, "blind": 0.45, "rho": 0.6, "coupling": 0.5},
        {"policy": "latent", "sigma": 0.9, "coupling": 0.5, "assumption": "ignore_sigma"},
        {"policy": "tuned_rule", "loss_wrong": 50, "budget": 3},
    ],
)
def test_tree_leaves_sum_to_the_exact_evaluation(body: dict[str, object]) -> None:
    res = policy_lab(body)
    tot, out = res["tree"]["totals"], res["outcomes"][res["policy"]]
    for k in KEYS:
        assert tot[k] == pytest.approx(out[k], abs=1e-12), k
    assert tot["correct"] + tot["wrong"] + tot["abstain"] == pytest.approx(1.0, abs=1e-12)


def test_optimal_controllers_choose_the_option_with_the_lowest_expected_loss() -> None:
    def walk(n: dict[str, object]) -> None:
        opts = {k: v for k, v in n["options"].items() if v is not None}  # type: ignore[union-attr]
        assert opts[n["action"]] == pytest.approx(min(opts.values()))
        for c in n.get("children", []):  # type: ignore[union-attr]
            walk(c["node"])

    for pol in ("latent", "projection"):
        walk(policy_lab({"policy": pol, "pi": 0.6, "blind": 0.45, "rho": 0.6})["tree"]["root"])


def test_the_note_example_matches_the_reference_loss() -> None:
    # the 14 Dec note: latent and projection coincide at 0.9602291557...
    res = policy_lab({})
    assert res["outcomes"]["latent"]["loss"] == pytest.approx(0.9602291557047754, abs=1e-12)
    assert res["outcomes"]["projection"]["loss"] == pytest.approx(0.9602291557047754, abs=1e-12)
    assert res["kind"] == "exact"


def test_projection_beliefs_carry_no_mode_information() -> None:
    assert policy_lab({"policy": "projection"})["modes_identifiable"] is False
    assert policy_lab({"policy": "latent"})["modes_identifiable"] is True


@pytest.mark.parametrize(
    "body",
    [
        {"pi": 0},
        {"blind": 1.5},
        {"sigma": 1.0},
        {"budget": 9},
        {"assumption": "x"},
        {"loss_wrong": float("nan")},
        {"policy": "nope"},
    ],
)
def test_invalid_scenarios_are_refused(body: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        if "policy" in body:
            policy_lab(body)
        else:
            scenario_from(body)
