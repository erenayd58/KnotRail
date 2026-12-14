"""Parametrised recovery models: latent persistence and verifier blindness, and extensions.

Base model (the research note of 2026-12-14): hidden state s = (z, v, e) with
z in {transient, persistent} error tendency, v in {normal, blind} verifier mode, both fixed
within an episode, and e in {correct, wrong} for the current candidate. Actions: ``check``
(re-verify, cost 1), ``same`` (retry with the same method, cost 2), ``diverse`` (change the
context/method, cost 3), plus terminal accept/abstain.

Extensions added here, both reducing to the base model at zero:

* ``coupling``: correlation (phi coefficient) between persistence z and verifier blindness v.
  Plausible when the same convincing-but-wrong source fools generator and verifier alike.
* ``sigma``: per-candidate verdict locking. With probability ``sigma`` the verifier's verdict on
  a *given candidate* is fixed (re-checking repeats it), otherwise each check is a fresh draw.
  The marginal per-check rates are unchanged; only the dependence of repeated checks on the
  same output changes (the sigma of the 13 December note). The base model assumes sigma = 0.

``projection`` builds the strong history-independent baseline of the note: one error mode,
transition and verifier rates matched to the population averages of the latent model.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, replace

import numpy as np

from knotrail.recovery.pomdp import Model

COST = {"check": 1, "same": 2, "diverse": 3}


@dataclass(frozen=True)
class Params:
    pi: float = 0.35  # P(z = persistent)
    blind: float = 0.25  # P(v = blind)
    q: tuple[float, float] = (0.25, 0.85)  # P(anchor wrong | z)
    r: tuple[float, float] = (0.95, 0.55)  # P(reject | wrong, v)  (sensitivity)
    f: tuple[float, float] = (0.08, 0.16)  # P(reject | correct, v) (false rejection)
    same: tuple[float, float] = (0.25, 0.90)  # P(still wrong | wrong, same retry, z)
    diverse: tuple[float, float] = (0.20, 0.35)  # P(still wrong | wrong, diversified, z)
    damage_same: float = 0.08  # P(new candidate wrong | current correct, same)
    damage_diverse: float = 0.15
    coupling: float = 0.0
    sigma: float = 0.0

    def with_(self, **kw: object) -> Params:
        return replace(self, **kw)  # type: ignore[arg-type]


def note_parameters(null: bool = False) -> Params:
    """Exactly the parameters of the 14 December note's ``analysis.py``."""
    if null:
        return Params(
            q=(0.25, 0.25), r=(0.85, 0.85), f=(0.10, 0.10), same=(0.30, 0.30), diverse=(0.25, 0.25)
        )
    return Params()


def _joint_zv(p: Params) -> dict[tuple[int, int], float]:
    pz, pv = p.pi, p.blind
    cov = p.coupling * np.sqrt(pz * (1 - pz) * pv * (1 - pv))
    p11 = pz * pv + cov
    p11 = float(np.clip(p11, max(0.0, pz + pv - 1), min(pz, pv)))
    return {(1, 1): p11, (1, 0): pz - p11, (0, 1): pv - p11, (0, 0): 1 - pz - pv + p11}


def build(p: Params, name: str = "latent") -> Model:
    zv = _joint_zv(p)
    locked = p.sigma > 0
    w_values = (0, 1, 2) if locked else (0,)  # 0 free, 1 locked accept, 2 locked reject
    states = tuple(
        (z, v, e, w) if locked else (z, v, e)
        for z, v, e in itertools.product(range(2), range(2), range(2))
        for w in w_values
    )

    def rej_rate(v: int, e: int) -> float:
        return p.r[v] if e else p.f[v]

    def w_dist(v: int, e: int) -> dict[int, float]:
        if not locked:
            return {0: 1.0}
        pr = rej_rate(v, e)
        return {0: 1 - p.sigma, 1: p.sigma * (1 - pr), 2: p.sigma * pr}

    def reject_prob(s: tuple[int, ...]) -> float:
        v, e = s[1], s[2]
        w = s[3] if locked else 0
        return rej_rate(v, e) if w == 0 else (0.0 if w == 1 else 1.0)

    idx = {s: i for i, s in enumerate(states)}
    prior = np.zeros(len(states))
    for s in states:
        z, v, e = s[:3]
        pe = p.q[z] if e else 1 - p.q[z]
        pw = w_dist(v, e)[s[-1]] if locked else 1.0
        prior[idx[s]] = zv[(z, v)] * pe * pw
    reject_vec = np.array([reject_prob(s) for s in states])
    trans = {}
    for a in COST:
        m = np.zeros((len(states), len(states)))
        for s in states:
            z, v, e = s[:3]
            if a == "check":
                m[idx[s], idx[s]] = 1.0
                continue
            stay = (
                (p.same if a == "same" else p.diverse)[z]
                if e
                else (p.damage_same if a == "same" else p.damage_diverse)
            )
            for e2, pe in ((1, stay), (0, 1 - stay)):
                for w2, pw in w_dist(v, e2).items():
                    t = (z, v, e2, w2) if locked else (z, v, e2)
                    m[idx[s], idx[t]] += pe * pw
        trans[a] = m
    wrong = np.array([float(s[2]) for s in states])
    return Model(
        states=states,
        prior=prior,
        wrong=wrong,
        reject=dict.fromkeys(COST, reject_vec),
        trans=trans,
        cost=dict(COST),
        initial_reject=reject_vec,
        name=name,
        meta={"params": p},
    )


def projection(p: Params) -> Params:
    """History-independent projection (the note's strong baseline), ``analysis.iid_projection``.

    One error mode and one verifier mode. The anchor error rate, the one-step wrong-to-wrong
    rates among initially wrong candidates and the verifier rates are matched to population
    averages of ``p``. Verdict locking (sigma) is kept: it is not a latent *mode*.
    """
    zv = _joint_zv(p)
    pz = {z: zv[(z, 0)] + zv[(z, 1)] for z in (0, 1)}
    pv = {v: zv[(0, v)] + zv[(1, v)] for v in (0, 1)}
    q = pz[0] * p.q[0] + pz[1] * p.q[1]
    same = (pz[0] * p.q[0] * p.same[0] + pz[1] * p.q[1] * p.same[1]) / q
    div = (pz[0] * p.q[0] * p.diverse[0] + pz[1] * p.q[1] * p.diverse[1]) / q
    r = pv[0] * p.r[0] + pv[1] * p.r[1]
    f = pv[0] * p.f[0] + pv[1] * p.f[1]
    return Params(
        pi=p.pi,
        blind=p.blind,
        q=(q, q),
        r=(r, r),
        f=(f, f),
        same=(same, same),
        diverse=(div, div),
        damage_same=p.damage_same,
        damage_diverse=p.damage_diverse,
        coupling=0.0,
        sigma=p.sigma,
    )
