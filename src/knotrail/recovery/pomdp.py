"""Exact finite-budget control of a small partially observed recovery problem.

A model has hidden states, a prior, and intervention actions. Each action has a cost, a
transition matrix over hidden states, and a probability that the verifier *rejects* in each
post-transition state. Terminal actions are ``accept`` (loss ``L`` if the current candidate is
wrong) and ``abstain`` (loss ``A``). The controller starts after the first rejection.

``solve`` computes the Bellman recursion

    V(b, k) = min{ L P_b(wrong), A,
                   min_{a: c(a) <= k} [ eta c(a) + sum_y P(y | b, a) V(b'_y, k - c(a)) ] }

exactly over the finite tree of reachable beliefs (as in the research note's analysis.py,
whose numbers the tests reproduce). ``evaluate`` runs any policy against a *true* model while
the policy tracks its belief under its *assumed* model, enumerating every observation branch,
so the reported metrics are exact expectations, not Monte Carlo estimates.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cache

import numpy as np
from numpy.typing import NDArray

Vec = NDArray[np.float64]
History = tuple[tuple[str, int], ...]  # (action, observation 1=reject 0=accept)
Policy = Callable[[Vec, int, History], str]

TERMINAL = ("accept", "abstain")


@dataclass(frozen=True)
class Loss:
    wrong: float = 10.0  # L: accepting a wrong candidate
    abstain: float = 2.0  # A: stopping without an answer
    unit: float = 0.10  # eta: penalty per budget unit


@dataclass
class Model:
    states: tuple[tuple[int, ...], ...]
    prior: Vec
    wrong: Vec  # 1.0 where the current candidate is wrong
    reject: Mapping[str, Vec]  # action -> P(reject | post-transition state)
    trans: Mapping[str, NDArray[np.float64]]  # action -> row-stochastic matrix
    cost: Mapping[str, int]
    initial_reject: Vec  # P(reject | state) for the anchor candidate's first check
    name: str = "model"
    meta: dict[str, object] = field(default_factory=dict)

    @property
    def actions(self) -> tuple[str, ...]:
        return tuple(self.cost)

    def start_belief(self) -> Vec:
        """Belief after the anchor candidate was rejected once."""
        b = self.prior * self.initial_reject
        return np.asarray(b / b.sum(), dtype=np.float64)

    def p_first_reject(self) -> float:
        return float((self.prior * self.initial_reject).sum())


def condition(b: Vec, likelihood: Vec) -> tuple[float, Vec]:
    w = b * likelihood
    p = float(w.sum())
    return p, (w / p if p > 0 else w)


def solve(model: Model, loss: Loss, budget: int) -> Callable[[Vec, int], tuple[float, str]]:
    """Return the optimal value/action function for ``model`` (memoised on the belief)."""

    @cache
    def v(bt: tuple[float, ...], k: int) -> tuple[float, str]:
        b = np.asarray(bt)
        vals = {"accept": loss.wrong * float(b @ model.wrong), "abstain": loss.abstain}
        for a in model.actions:
            c = model.cost[a]
            if c > k:
                continue
            pred = b @ model.trans[a]
            total = loss.unit * c
            for lik in (model.reject[a], 1.0 - model.reject[a]):
                p, post = condition(pred, lik)
                if p > 0:
                    total += p * v(_key(post), k - c)[0]
            vals[a] = total
        best = min(vals, key=vals.__getitem__)  # ties: accept, abstain, then action order
        return vals[best], best

    def value(b: Vec, k: int) -> tuple[float, str]:
        return v(_key(b), k)

    return value


def _key(b: Vec) -> tuple[float, ...]:
    return tuple(np.round(b, 12).tolist())


def optimal_policy(model: Model, loss: Loss, budget: int) -> Policy:
    value = solve(model, loss, budget)
    return lambda b, k, h: value(b, k)[1]


@dataclass(frozen=True)
class Outcome:
    correct: float
    wrong: float
    abstain: float
    cost_units: float
    loss: float
    first_action: str

    def as_dict(self) -> dict[str, float | str]:
        return {
            "correct": self.correct,
            "wrong": self.wrong,
            "abstain": self.abstain,
            "cost_units": self.cost_units,
            "loss": self.loss,
            "first": self.first_action,
        }


def evaluate(truth: Model, assumed: Model, policy: Policy, loss: Loss, budget: int) -> Outcome:
    """Exact expected outcome of ``policy`` (acting on its ``assumed`` belief) under ``truth``."""
    if truth.actions != assumed.actions:
        raise ValueError("truth and assumed model must share the action set")

    def visit(b: Vec, ba: Vec, k: int, hist: History) -> Vec:
        a = policy(ba, k, hist)
        if a == "accept":
            pw = float(b @ truth.wrong)
            return np.array([1.0 - pw, pw, 0.0, 0.0])
        if a == "abstain":
            return np.array([0.0, 0.0, 1.0, 0.0])
        c = truth.cost[a]
        if c > k:
            raise ValueError(f"policy chose {a} with budget {k}")
        out = np.array([0.0, 0.0, 0.0, float(c)])
        pred, preda = b @ truth.trans[a], ba @ assumed.trans[a]
        for y in (1, 0):
            lik = truth.reject[a] if y else 1.0 - truth.reject[a]
            lika = assumed.reject[a] if y else 1.0 - assumed.reject[a]
            p, post = condition(pred, lik)
            if p > 0:
                _, posta = condition(preda, lika)
                out = out + p * visit(post, posta, k - c, (*hist, (a, y)))
        return out

    start_hist: History = (("init", 1),)
    b0, ba0 = truth.start_belief(), assumed.start_belief()
    r = visit(b0, ba0, budget, start_hist)
    if abs(r[:3].sum() - 1.0) > 1e-9:
        raise AssertionError("outcome probabilities do not sum to one")
    total = loss.wrong * r[1] + loss.abstain * r[2] + loss.unit * r[3]
    return Outcome(
        float(r[0]),
        float(r[1]),
        float(r[2]),
        float(r[3]),
        float(total),
        policy(ba0, budget, start_hist),
    )
