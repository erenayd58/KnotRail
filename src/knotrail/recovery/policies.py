"""Policies compared on equal budgets.

* ``latent``: optimal for the latent-mode model (the proposed controller), given its parameters.
* ``projection``: optimal for the history-independent projection (strong simple baseline).
* ``fixed_<a>``: accept at the first acceptance, otherwise repeat ``a`` until the budget is
  spent, then abstain (the note's fixed policies).
* ``escalate_k``: retry with the same method after the first ``k`` rejections, then diversify;
  accept at the first acceptance.
* ``tuned_rule``: the best fixed or escalation rule chosen *on the assumed model* (it gets the
  same information as the latent controller), then run on the truth.
"""

from __future__ import annotations

from knotrail.recovery.pomdp import History, Loss, Model, Policy, Vec, evaluate, optimal_policy


def fixed(action: str, cost: int) -> Policy:
    def choose(b: Vec, k: int, h: History) -> str:
        if h[-1][1] == 0:
            return "accept"
        return action if k >= cost else "abstain"

    return choose


def escalate(k_same: int, costs: dict[str, int]) -> Policy:
    def choose(b: Vec, k: int, h: History) -> str:
        if h[-1][1] == 0:
            return "accept"
        rejections = sum(1 for _, y in h if y == 1)
        a = "same" if rejections <= k_same else "diverse"
        if costs[a] > k:
            a = "same" if costs["same"] <= k else "check" if costs["check"] <= k else "abstain"
        return a

    return choose


def rule_family(model: Model) -> dict[str, Policy]:
    out = {f"fixed_{a}": fixed(a, model.cost[a]) for a in model.actions}
    for k in (0, 1, 2):
        out[f"escalate_{k}"] = escalate(k, dict(model.cost))
    return out


def tuned_rule(assumed: Model, loss: Loss, budget: int) -> tuple[str, Policy]:
    """Pick the rule with the lowest loss *under the assumed model*."""
    best = min(
        rule_family(assumed).items(),
        key=lambda kv: evaluate(assumed, assumed, kv[1], loss, budget).loss,
    )
    return best


def standard_policies(
    latent: Model, proj: Model, loss: Loss, budget: int
) -> tuple[dict[str, tuple[Model, Policy]], str]:
    """Policy name -> (model whose belief the policy tracks, policy); and the tuned rule's name."""
    out: dict[str, tuple[Model, Policy]] = {
        "latent": (latent, optimal_policy(latent, loss, budget)),
        "projection": (proj, optimal_policy(proj, loss, budget)),
    }
    for name, pol in rule_family(latent).items():
        out[name] = (latent, pol)
    tuned_name, pol = tuned_rule(latent, loss, budget)
    out["tuned_rule"] = (latent, pol)
    return out, tuned_name
