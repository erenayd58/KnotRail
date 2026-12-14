"""Learning recovery-model parameters from calibration episodes.

Calibration episodes follow the note's second stage: after the anchor candidate, a short
sequence of *randomised* interventions (check / same / diverse, independent of observations),
with oracle labels for every candidate and the verifier's verdicts. Two estimators:

* ``fit_projection``: history-independent maximum likelihood (pooled frequencies);
* ``fit_latent``: EM for the latent-mode model, with episode-constant (z, v) as the latent
  variable, closed-form M-steps and several restarts. Labels are aligned so that z = 1 is the
  more error-prone mode and v = 1 the less sensitive verifier mode. With ``prior_strength``
  m > 0 it is MAP-EM: every per-mode rate gets a Beta prior worth m pseudo-observations
  centred on the pooled (projection) estimate, so with little data the modes are shrunk
  towards each other and the controller falls back towards the history-independent one;
* ``fit_selected``: fits both models and keeps the latent one only if BIC prefers it.

``sample_episodes`` draws data from any ``Model`` (including the sigma extension), so the
estimators can also be studied under misspecification.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import numpy as np

from knotrail.recovery.models import Params
from knotrail.recovery.pomdp import Model

ACTIONS = ("check", "same", "diverse")


@dataclass(frozen=True)
class Episode:
    e0: int
    y0: int
    steps: tuple[tuple[str, int, int], ...]  # (action, e after action, verdict 1=reject)


def sample_episodes(model: Model, n: int, length: int, rng: np.random.Generator) -> list[Episode]:
    k = len(model.states)
    out = []
    for _ in range(n):
        s = int(rng.choice(k, p=model.prior))
        e0 = int(model.wrong[s])
        y0 = int(rng.random() < model.initial_reject[s])
        steps = []
        for _ in range(length):
            a = ACTIONS[int(rng.integers(3))]
            s = int(rng.choice(k, p=model.trans[a][s]))
            steps.append((a, int(model.wrong[s]), int(rng.random() < model.reject[a][s])))
        out.append(Episode(e0, y0, tuple(steps)))
    return out


def _clip(x: float) -> float:
    return float(np.clip(x, 1e-4, 1 - 1e-4))


def fit_projection(data: list[Episode], base: Params) -> Params:
    """Pooled maximum likelihood of the single-mode model."""
    e0 = np.mean([ep.e0 for ep in data])
    c = {(a, prev): [0, 0] for a in ("same", "diverse") for prev in (0, 1)}
    ver = {0: [0, 0], 1: [0, 0]}  # e -> [rejects, total]
    for ep in data:
        ver[ep.e0][0] += ep.y0
        ver[ep.e0][1] += 1
        prev = ep.e0
        for a, e, y in ep.steps:
            if a != "check":
                c[(a, prev)][0] += e
                c[(a, prev)][1] += 1
            ver[e][0] += y
            ver[e][1] += 1
            prev = e

    def rate(x: list[int], default: float) -> float:
        return _clip(x[0] / x[1]) if x[1] else default

    q = _clip(float(e0))
    same, div = rate(c[("same", 1)], 0.5), rate(c[("diverse", 1)], 0.5)
    r, f = rate(ver[1], 0.8), rate(ver[0], 0.1)
    return Params(
        pi=base.pi,
        blind=base.blind,
        q=(q, q),
        r=(r, r),
        f=(f, f),
        same=(same, same),
        diverse=(div, div),
        damage_same=rate(c[("same", 0)], 0.1),
        damage_diverse=rate(c[("diverse", 0)], 0.1),
        coupling=0.0,
        sigma=0.0,
    )


ZV = tuple(itertools.product((0, 1), (0, 1)))


# Sufficient statistics per episode (columns):
#  0 e0  | 1 same w->w | 2 same w->c | 3 div w->w | 4 div w->c
#  5 wrong&reject | 6 wrong&accept | 7 correct&reject | 8 correct&accept
#  9 same c->w | 10 same c->c | 11 div c->w | 12 div c->c   (damage, mode independent)


def _stats(data: list[Episode]) -> np.ndarray:
    out = np.zeros((len(data), 13))
    for n, ep in enumerate(data):
        row = out[n]
        row[0] = ep.e0
        row[5 if ep.e0 else 7] += ep.y0
        row[6 if ep.e0 else 8] += 1 - ep.y0
        prev = ep.e0
        for a, e, y in ep.steps:
            if a != "check":
                base = 1 if a == "same" else 3
                if prev:
                    row[base if e else base + 1] += 1
                else:
                    dbase = 9 if a == "same" else 11
                    row[dbase if e else dbase + 1] += 1
            row[5 if e else 7] += y
            row[6 if e else 8] += 1 - y
            prev = e
    return out


def _loglik_matrix(x: np.ndarray, p: dict[str, np.ndarray]) -> np.ndarray:
    """(episodes x 4) log-likelihood for (z, v) in ZV order, damage terms omitted (constant)."""
    lq, l1q = np.log(p["q"]), np.log(1 - p["q"])
    zpart = (
        x[:, [0]] * lq
        + (1 - x[:, [0]]) * l1q
        + x[:, [1]] * np.log(p["same"])
        + x[:, [2]] * np.log(1 - p["same"])
        + x[:, [3]] * np.log(p["diverse"])
        + x[:, [4]] * np.log(1 - p["diverse"])
    )
    vpart = (
        x[:, [5]] * np.log(p["r"])
        + x[:, [6]] * np.log(1 - p["r"])
        + x[:, [7]] * np.log(p["f"])
        + x[:, [8]] * np.log(1 - p["f"])
    )
    return np.stack([zpart[:, z] + vpart[:, v] for z, v in ZV], axis=1)


def _pooled(x: np.ndarray) -> dict[str, float]:
    def r(num: float, den: float, default: float) -> float:
        return _clip(num / den) if den > 0 else default

    return {
        "q": r(x[:, 0].sum(), len(x), 0.5),
        "same": r(x[:, 1].sum(), x[:, 1:3].sum(), 0.5),
        "diverse": r(x[:, 3].sum(), x[:, 3:5].sum(), 0.5),
        "r": r(x[:, 5].sum(), x[:, 5:7].sum(), 0.8),
        "f": r(x[:, 7].sum(), x[:, 7:9].sum(), 0.1),
    }


def loglik_projection(data: list[Episode]) -> float:
    """Log-likelihood of the pooled single-mode fit (damage terms omitted, as in EM)."""
    x = _stats(data)
    p = {k: np.full(2, v) for k, v in _pooled(x).items()}
    return float(_loglik_matrix(x, p)[:, 0].sum())


def fit_latent(
    data: list[Episode],
    rng: np.random.Generator,
    restarts: int = 4,
    iters: int = 500,
    tol: float = 1e-9,
    prior_strength: float = 0.0,
) -> tuple[Params, float]:
    x = _stats(data)
    strength = float(prior_strength)
    pool = _pooled(x)
    dmg = {
        "same": x[:, 9].sum() / max(x[:, 9:11].sum(), 1),
        "diverse": x[:, 11].sum() / max(x[:, 11:13].sum(), 1),
    }
    best: tuple[Params, float] | None = None
    for _ in range(restarts):
        p = {
            "q": np.sort(rng.uniform(0.1, 0.9, 2)),
            "r": np.sort(rng.uniform(0.4, 0.99, 2))[::-1],
            "f": rng.uniform(0.02, 0.3, 2),
            "same": np.sort(rng.uniform(0.1, 0.95, 2)),
            "diverse": np.sort(rng.uniform(0.1, 0.8, 2)),
            "joint": np.full(4, 0.25),
        }
        prev_ll = -np.inf
        ll = prev_ll
        for _ in range(iters):
            log_w = _loglik_matrix(x, p) + np.log(p["joint"])
            m = log_w.max(axis=1, keepdims=True)
            w = np.exp(log_w - m)
            tot = w.sum(axis=1, keepdims=True)
            ll = float((np.log(tot) + m).sum())
            g = w / tot
            gz = np.stack([g[:, 0] + g[:, 1], g[:, 2] + g[:, 3]], axis=1)
            gv = np.stack([g[:, 0] + g[:, 2], g[:, 1] + g[:, 3]], axis=1)

            def ratio(num: np.ndarray, den: np.ndarray, key: str) -> np.ndarray:
                num, den = num + strength * pool[key], den + strength  # Beta prior; 0 = MLE
                return np.asarray(np.clip(num / np.maximum(den, 1e-12), 1e-4, 1 - 1e-4))

            p = {
                "q": ratio(gz.T @ x[:, 0], gz.sum(axis=0), "q"),
                "same": ratio(gz.T @ x[:, 1], gz.T @ (x[:, 1] + x[:, 2]), "same"),
                "diverse": ratio(gz.T @ x[:, 3], gz.T @ (x[:, 3] + x[:, 4]), "diverse"),
                "r": ratio(gv.T @ x[:, 5], gv.T @ (x[:, 5] + x[:, 6]), "r"),
                "f": ratio(gv.T @ x[:, 7], gv.T @ (x[:, 7] + x[:, 8]), "f"),
                "joint": np.clip(g.mean(axis=0), 1e-6, 1),
            }
            if ll - prev_ll < tol:
                break
            prev_ll = ll
        p["damage_same"] = np.array(np.clip(dmg["same"], 1e-4, 1 - 1e-4))
        p["damage_diverse"] = np.array(np.clip(dmg["diverse"], 1e-4, 1 - 1e-4))
        if best is None or ll > best[1]:
            best = (_to_params(p), ll)
    assert best is not None
    return best


# free parameters: latent = 2 x (q, same, diverse, r, f) + 3 for the (z, v) joint;
# projection = 5. Damage rates are shared by both and left out of both.
K_LATENT, K_PROJECTION = 13, 5


def fit_selected(data: list[Episode], rng: np.random.Generator, base: Params) -> tuple[Params, str]:
    """Latent EM fit if BIC prefers it over the pooled single-mode fit, else the projection."""
    lp, ll_lat = fit_latent(data, rng)
    ll_proj = loglik_projection(data)
    n = len(data)
    bic_lat = -2 * ll_lat + K_LATENT * np.log(n)
    bic_proj = -2 * ll_proj + K_PROJECTION * np.log(n)
    if bic_lat < bic_proj:
        return lp, "latent"
    return fit_projection(data, base), "projection"


def _to_params(p: dict[str, np.ndarray]) -> Params:
    joint = {zv: float(p["joint"][i]) for i, zv in enumerate(ZV)}
    q, r, f, same, div = (p[k].copy() for k in ("q", "r", "f", "same", "diverse"))
    if q[1] < q[0]:  # align labels: z = 1 is the more error-prone mode
        q, same, div = q[::-1], same[::-1], div[::-1]
        joint = {(1 - z, v): w for (z, v), w in joint.items()}
    if r[1] > r[0]:  # v = 1 is the less sensitive verifier mode
        r, f = r[::-1], f[::-1]
        joint = {(z, 1 - v): w for (z, v), w in joint.items()}
    pz = joint[(1, 0)] + joint[(1, 1)]
    pv = joint[(0, 1)] + joint[(1, 1)]
    denom = np.sqrt(max(pz * (1 - pz) * pv * (1 - pv), 1e-12))
    coupling = float(np.clip((joint[(1, 1)] - pz * pv) / denom, -1, 1))
    return Params(
        pi=float(pz),
        blind=float(pv),
        q=(float(q[0]), float(q[1])),
        r=(float(r[0]), float(r[1])),
        f=(float(f[0]), float(f[1])),
        same=(float(same[0]), float(same[1])),
        diverse=(float(div[0]), float(div[1])),
        damage_same=float(p["damage_same"]),
        damage_diverse=float(p["damage_diverse"]),
        coupling=coupling,
        sigma=0.0,
    )
