"""Recovery-policy research model: reproduction, reductions and estimation sanity."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from knotrail.recovery import experiments as X
from knotrail.recovery.estimation import fit_latent, fit_projection, fit_selected, sample_episodes
from knotrail.recovery.models import build, note_parameters, projection
from knotrail.recovery.policies import fixed, standard_policies
from knotrail.recovery.pomdp import Loss, evaluate, optimal_policy

REFERENCE = Path(__file__).parents[2] / "docs/research/hesaplamalar/results.json"
LOSS = Loss()


@pytest.mark.skipif(not REFERENCE.exists(), reason="research note results not present")
def test_reproduces_research_note_exactly() -> None:
    ours = X.e1_reproduce_note()
    check = X.compare_with_reference(ours, REFERENCE)
    assert check["max_abs_difference"] < 1e-9
    assert ours["summary"]["scenarios_with_gain"] == 6


def test_latent_policy_is_optimal_under_its_own_model() -> None:
    m = build(note_parameters())
    pols, _ = standard_policies(m, build(projection(note_parameters())), LOSS, 6)
    losses = {n: evaluate(m, mod, pol, LOSS, 6).loss for n, (mod, pol) in pols.items()}
    assert all(losses["latent"] <= v + 1e-12 for v in losses.values())


def test_extensions_reduce_to_base_model() -> None:
    p = note_parameters()
    base = build(p)
    tiny = build(p.with_(sigma=1e-12))  # 24-state representation, numerically sigma = 0
    pol_b, pol_t = optimal_policy(base, LOSS, 6), optimal_policy(tiny, LOSS, 6)
    a, b = evaluate(base, base, pol_b, LOSS, 6), evaluate(tiny, tiny, pol_t, LOSS, 6)
    assert a.loss == pytest.approx(b.loss, abs=1e-9)
    assert build(p.with_(coupling=0.0)).prior == pytest.approx(base.prior)


def test_full_verdict_locking_makes_rechecking_useless() -> None:
    m = build(note_parameters().with_(sigma=1.0))
    b = m.start_belief()
    after = b @ m.trans["check"]
    # every state that produced the anchor rejection is locked-reject: a re-check rejects surely
    assert float(after @ m.reject["check"]) == pytest.approx(1.0)


def test_models_are_stochastic() -> None:
    for p in (note_parameters(), note_parameters().with_(sigma=0.5, coupling=0.6)):
        m = build(p)
        assert m.prior.sum() == pytest.approx(1.0)
        for t in m.trans.values():
            assert t.sum(axis=1) == pytest.approx(np.ones(len(m.states)))


def test_fixed_policy_spends_budget_then_abstains() -> None:
    m = build(note_parameters())
    out = evaluate(m, m, fixed("diverse", 3), LOSS, 6)
    assert out.cost_units <= 6 and out.first_action == "diverse"
    assert out.correct + out.wrong + out.abstain == pytest.approx(1.0)


@pytest.mark.slow
def test_em_recovers_parameters_on_large_samples() -> None:
    truth = note_parameters()
    data = sample_episodes(build(truth), 3000, 4, np.random.default_rng(1))
    fit, _ = fit_latent(data, np.random.default_rng(2))
    assert fit.q[1] == pytest.approx(truth.q[1], abs=0.1)
    assert fit.same[1] == pytest.approx(truth.same[1], abs=0.1)
    assert fit.r[0] == pytest.approx(truth.r[0], abs=0.05)
    proj = fit_projection(data, truth)
    assert proj.q[0] == pytest.approx(projection(truth).q[0], abs=0.05)


def test_e4_is_deterministic() -> None:
    a = X.e4_learning(sizes=(30,), seeds=2)
    b = X.e4_learning(sizes=(30,), seeds=2)
    assert a == b


def test_strong_shrinkage_collapses_the_modes_to_the_pooled_fit() -> None:
    truth = note_parameters()
    data = sample_episodes(build(truth), 60, 4, np.random.default_rng(3))
    shrunk, _ = fit_latent(data, np.random.default_rng(4), prior_strength=1e6)
    pooled = fit_projection(data, truth)
    for name in ("q", "r", "f", "same", "diverse"):
        a, b = getattr(shrunk, name), getattr(pooled, name)
        assert a[0] == pytest.approx(b[0], abs=1e-3), name
        assert a[1] == pytest.approx(b[1], abs=1e-3), name


def test_bic_selection_keeps_the_projection_when_there_are_no_modes() -> None:
    truth = note_parameters(null=True)
    data = sample_episodes(build(truth), 400, 4, np.random.default_rng(5))
    _, which = fit_selected(data, np.random.default_rng(6), truth)
    assert which == "projection"


def test_components_classification() -> None:
    base = {"correct": 0.8, "wrong": 0.05, "abstain": 0.15, "cost": 4.0}
    assert X.classify(base, base) == "identical"
    better = {"correct": 0.82, "wrong": 0.05, "abstain": 0.13, "cost": 4.0}
    assert X.classify(better, base) == "dominates"
    assert X.classify(base, better) == "dominated"
    trade = {"correct": 0.85, "wrong": 0.06, "abstain": 0.09, "cost": 4.0}
    assert X.classify(trade, base) == "more_wrong_tradeoff"
