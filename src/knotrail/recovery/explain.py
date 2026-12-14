"""Explain recovery policies: exact outcomes, decision trees and the controller's reasoning.

Used by the Recovery Playground. Nothing here is estimated: the tree enumerates every
observation branch of a policy under the true model (as ``pomdp.evaluate`` does), and its leaf
totals equal ``evaluate``'s exact expectations (tested). For the two optimal controllers
(``latent`` and ``projection``) each node also carries the expected loss of every option under
the controller's own model, which is what the controller minimises.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

import numpy as np

from knotrail.recovery.models import Params, build, projection
from knotrail.recovery.policies import standard_policies
from knotrail.recovery.pomdp import TERMINAL, History, Loss, Model, Policy, Vec, condition, solve

ASSUMPTIONS = {
    "truth": "the controller's model equals the true model",
    "ignore_sigma": "the controller assumes independent re-checks (sigma = 0)",
    "ignore_coupling": "the controller assumes persistence and blindness are independent",
}
MAX_BUDGET = 8


def marginals(model: Model, b: Vec) -> dict[str, float]:
    """Belief marginals: P(current candidate wrong), P(persistent mode), P(blind verifier)."""
    st = model.states
    out = {
        "wrong": float(sum(b[i] for i, s in enumerate(st) if s[2] == 1)),
        "persistent": float(sum(b[i] for i, s in enumerate(st) if s[0] == 1)),
        "blind": float(sum(b[i] for i, s in enumerate(st) if s[1] == 1)),
    }
    if st and len(st[0]) == 4:
        out["locked"] = float(sum(b[i] for i, s in enumerate(st) if s[3] != 0))
    return out


def modes_identifiable(p: Params) -> bool:
    """False for a history-independent model, whose z and v marginals carry no information."""
    pairs = (p.q, p.r, p.f, p.same, p.diverse)
    return any(a != b for a, b in pairs)


def option_values(model: Model, loss: Loss, value: Any, b: Vec, k: int) -> dict[str, float | None]:
    """Expected loss of each option at belief ``b`` with budget ``k`` under ``model``."""
    vals: dict[str, float | None] = {
        "accept": loss.wrong * float(b @ model.wrong),
        "abstain": loss.abstain,
    }
    for a in model.actions:
        c = model.cost[a]
        if c > k:
            vals[a] = None
            continue
        pred = b @ model.trans[a]
        total = loss.unit * c
        for lik in (model.reject[a], 1.0 - model.reject[a]):
            p, post = condition(pred, lik)
            if p > 0:
                total += p * value(post, k - c)[0]
        vals[a] = total
    return vals


def policy_tree(
    truth: Model,
    assumed: Model,
    policy: Policy,
    loss: Loss,
    budget: int,
    *,
    explain_with: Model | None = None,
) -> dict[str, Any]:
    """The full decision tree of ``policy`` under ``truth`` while it tracks ``assumed``.

    Each node: the action, the budget left, the probability of reaching the node under the
    truth, belief marginals under both models and, if ``explain_with`` is given, the expected
    loss of each option under that model. Leaves carry their contribution to the outcome.
    """
    value = solve(explain_with, loss, budget) if explain_with is not None else None
    counter = [0]

    def visit(b: Vec, ba: Vec, k: int, hist: History, reach: float, depth: int) -> dict[str, Any]:
        counter[0] += 1
        a = policy(ba, k, hist)
        node: dict[str, Any] = {
            "id": counter[0],
            "depth": depth,
            "budget": k,
            "reach": reach,
            "action": a,
            "belief": marginals(assumed, ba),
            "truth": marginals(truth, b),
        }
        if explain_with is not None and value is not None:
            node["options"] = option_values(explain_with, loss, value, ba, k)
        if a == "accept":
            pw = float(b @ truth.wrong)
            node["result"] = {"correct": reach * (1 - pw), "wrong": reach * pw, "abstain": 0.0}
            return node
        if a == "abstain":
            node["result"] = {"correct": 0.0, "wrong": 0.0, "abstain": reach}
            return node
        c = truth.cost[a]
        node["cost"] = c
        pred, preda = b @ truth.trans[a], ba @ assumed.trans[a]
        children = []
        for y in (1, 0):
            lik = truth.reject[a] if y else 1.0 - truth.reject[a]
            lika = assumed.reject[a] if y else 1.0 - assumed.reject[a]
            p, post = condition(pred, lik)
            if p > 0:
                _, posta = condition(preda, lika)
                child = visit(post, posta, k - c, (*hist, (a, y)), reach * p, depth + 1)
                children.append({"obs": "reject" if y else "accept", "p": p, "node": child})
        node["children"] = children
        return node

    root = visit(truth.start_belief(), assumed.start_belief(), budget, (("init", 1),), 1.0, 0)
    totals = {"correct": 0.0, "wrong": 0.0, "abstain": 0.0, "cost_units": 0.0}

    def add(n: dict[str, Any]) -> None:
        if "result" in n:
            for key in ("correct", "wrong", "abstain"):
                totals[key] += n["result"][key]
            return
        totals["cost_units"] += n["reach"] * n["cost"]
        for ch in n["children"]:
            add(ch["node"])

    add(root)
    totals["loss"] = (
        loss.wrong * totals["wrong"]
        + loss.abstain * totals["abstain"]
        + loss.unit * totals["cost_units"]
    )
    return {"root": root, "nodes": counter[0], "totals": totals}


def _clip(x: Any, lo: float, hi: float, name: str) -> float:
    v = float(x)
    if not np.isfinite(v) or v < lo or v > hi:
        raise ValueError(f"{name} must lie in [{lo}, {hi}]")
    return v


def scenario_from(body: dict[str, Any]) -> tuple[Params, Params, Loss, int, str]:
    """Validate a playground request: (truth, assumed, loss, budget, assumption)."""
    base = Params()
    pi = _clip(body.get("pi", base.pi), 0.01, 0.99, "pi")
    blind = _clip(body.get("blind", base.blind), 0.01, 0.99, "blind")
    rho = _clip(body.get("rho", base.same[1]), 0.0, 1.0, "rho")
    sigma = _clip(body.get("sigma", 0.0), 0.0, 0.99, "sigma")
    coupling = _clip(body.get("coupling", 0.0), 0.0, 0.95, "coupling")
    loss = Loss(
        wrong=_clip(body.get("loss_wrong", 10.0), 0.5, 100.0, "loss_wrong"),
        abstain=_clip(body.get("loss_abstain", 2.0), 0.0, 50.0, "loss_abstain"),
        unit=_clip(body.get("loss_unit", 0.1), 0.0, 2.0, "loss_unit"),
    )
    budget = int(_clip(body.get("budget", 6), 1, MAX_BUDGET, "budget"))
    assumption = str(body.get("assumption", "truth"))
    if assumption not in ASSUMPTIONS:
        raise ValueError(f"assumption must be one of {sorted(ASSUMPTIONS)}")
    truth = base.with_(pi=pi, blind=blind, same=(base.same[0], rho), sigma=sigma, coupling=coupling)
    assumed = truth
    if assumption == "ignore_sigma":
        assumed = truth.with_(sigma=0.0)
    elif assumption == "ignore_coupling":
        assumed = truth.with_(coupling=0.0)
    return truth, assumed, loss, budget, assumption


def _params_json(p: Params) -> dict[str, Any]:
    return {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(p).items()}


def policy_lab(body: dict[str, Any]) -> dict[str, Any]:
    """Every standard policy evaluated exactly on one scenario, plus one policy's tree."""
    truth_p, assumed_p, loss, budget, assumption = scenario_from(body)
    t = build(truth_p)
    a = build(assumed_p)
    proj_p = projection(assumed_p)
    proj = build(proj_p, name="projection")
    pols, tuned_name = standard_policies(a, proj, loss, budget)
    from knotrail.recovery.pomdp import evaluate

    outcomes = {
        name: evaluate(t, model, pol, loss, budget).as_dict() for name, (model, pol) in pols.items()
    }
    selected = str(body.get("policy", "latent"))
    if selected not in pols:
        raise ValueError(f"policy must be one of {sorted(pols)}")
    model, pol = pols[selected]
    explain = model if selected in ("latent", "projection") else None
    tree = policy_tree(t, model, pol, loss, budget, explain_with=explain)
    return {
        "kind": "exact",
        "kind_note": "Exact expectations under an assumed model (finite-budget POMDP). "
        "Not LLM results.",
        "truth": _params_json(truth_p),
        "assumed": _params_json(assumed_p),
        "assumption": assumption,
        "assumption_text": ASSUMPTIONS[assumption],
        "loss": asdict(loss),
        "budget": budget,
        "costs": dict(t.cost),
        "p_first_reject": t.p_first_reject(),
        "outcomes": outcomes,
        "tuned_rule_choice": tuned_name,
        "policy": selected,
        "policy_tracks": "projection" if selected == "projection" else "latent",
        "modes_identifiable": modes_identifiable(proj_p if selected == "projection" else assumed_p),
        "tree": tree,
        "terminal": list(TERMINAL),
    }
