"""Pilot analysis for protocol v1 (pilot_protocol.json) and v2 (pilot_protocol_v2.json).

v1, primary endpoint: recurrence of the anchor's frozen error signature in the fresh (F),
same (S) and diverse (D) branches after a wrong anchor; contrasts S-F and S-D, one-sided paired
t tests at alpha 0.025. Kept unchanged so that v1 runs can still be analysed.

v2 separates three things that S-F mixed together:

* difficulty: the error rate of each item under independent resampling (anchor + k fresh draws
  of the identical prompt, drawn for EVERY item before anything is known about the anchor);
* error persistence E: within strata, the fresh-draw error rate of items whose anchor was wrong
  minus that of items whose anchor was correct. Under independent, item-homogeneous errors this
  is 0 whatever the difficulty; it is positive when some items keep failing (the latent z of the
  14 Dec model). Tested with a stratified permutation test; stratified bootstrap interval.
  Semantic persistence is reported with it: the anchor's signature recurrence in fresh draws
  (R_F) and its concentration among wrong fresh draws (C_F = R_F / fresh error rate);
* anchoring A = R_S - R_F: the effect of showing the failed candidate with a generic rejection,
  two-sided, descriptive (not in the gate);
* diversification: R_S - R_D after the same generic rejection (one-sided), with the error rate
  of D not above that of S.

Missing data (both versions): provider failures are logged separately and never replaced;
tests use complete items; bounds re-include incomplete items with missing samples set to the
least and most favourable values; a positive screen requires complete data.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from scipy import stats

from knotrail.eval.pilot.runner import PilotConfig, items_for
from knotrail.pilot.prompts import context_distance, generator_request, parse_verdict
from knotrail.store.events import EventStore

NON_ERRORS = ("correct", "abstain", "unparseable")
FIELDS = ("rec", "err", "acc", "abst", "unparse", "wrongsig")


def load(path: str | Path) -> dict[str, Any]:
    with EventStore(path) as store:
        events = store.all_events()
    started = next(e.data for e in events if e.type == "pilot_started")
    calls = {
        e.data["call_id"]: e.data for e in events if e.type in ("pilot_call", "pilot_call_failed")
    }
    labels = {e.data["call_id"]: e.data for e in events if e.type == "pilot_label"}
    plan: list[str] = next(
        (e.data["eligible"] for e in events if e.type == "pilot_branch_plan"), []
    )
    return {
        "started": started,
        "calls": calls,
        "labels": labels,
        "eligible": plan,
        "finished": any(e.type == "pilot_finished" for e in events),
        "stopped": [e.data for e in events if e.type == "pilot_stopped"],
    }


def _paired(
    d: np.ndarray, rng: np.random.Generator, n_boot: int = 10_000, alternative: str = "greater"
) -> dict[str, Any]:
    n = len(d)
    if n < 2:
        return {
            "n": n,
            "mean": float(d.mean()) if n else None,
            "p": None,
            "ci95": None,
            "bootstrap_ci95": None,
            "alternative": alternative,
        }
    t = stats.ttest_1samp(d, 0.0, alternative=alternative)
    se = d.std(ddof=1) / np.sqrt(n)
    half = stats.t.ppf(0.975, n - 1) * se
    boots = rng.choice(d, size=(n_boot, n), replace=True).mean(axis=1)
    return {
        "n": n,
        "mean": float(d.mean()),
        "sd": float(d.std(ddof=1)),
        "t": float(t.statistic) if np.isfinite(t.statistic) else None,
        "p": float(t.pvalue) if np.isfinite(t.pvalue) else None,
        "alternative": alternative,
        "ci95": [float(d.mean() - half), float(d.mean() + half)],
        "bootstrap_ci95": [float(np.quantile(boots, 0.025)), float(np.quantile(boots, 0.975))],
    }


def _table(
    d: dict[str, Any], items: dict[str, list[str]], k: dict[str, int]
) -> tuple[dict[str, dict[str, dict[str, list[Any]]]], Counter[str], dict[str, Any]]:
    """Per item and branch: recurrence of the anchor signature, error, accuracy, abstention."""
    labels = d["labels"]
    anchors = {i: labels.get(f"{i}/anchor/0") for i in d["started"]["items"]}
    per: dict[str, dict[str, dict[str, list[Any]]]] = defaultdict(
        lambda: defaultdict(lambda: {f: [] for f in FIELDS})
    )
    missing: Counter[str] = Counter()
    for b, members in items.items():
        for item in members:
            sig = anchors[item]["signature"] if anchors.get(item) else None
            for s in range(k[b]):
                lab = labels.get(f"{item}/{b}/{s}")
                if lab is None:
                    missing[b] += 1
                    continue
                x = per[item][b]
                x["rec"].append(float(lab["signature"] == sig))
                x["err"].append(float(not lab["correct"] and lab["signature"] != "abstain"))
                x["acc"].append(float(lab["correct"]))
                x["abst"].append(float(lab["signature"] == "abstain"))
                x["unparse"].append(float(lab["signature"] == "unparseable"))
                if lab["signature"] not in NON_ERRORS:
                    x["wrongsig"].append(lab["signature"])
    return per, missing, anchors


def _contrast(
    per: Any,
    items: list[str],
    a: str,
    b: str,
    k: int,
    rng: np.random.Generator,
    alternative: str,
    alpha: float,
    field: str = "rec",
) -> dict[str, Any]:
    full = [i for i in items if len(per[i][a][field]) == k and len(per[i][b][field]) == k]
    diffs = np.array([np.mean(per[i][a][field]) - np.mean(per[i][b][field]) for i in full])
    res = _paired(diffs, rng, alternative=alternative)
    bounds = []
    for fill_a, fill_b in ((0.0, 1.0), (1.0, 0.0)):  # least / most favourable to a > b
        vals = []
        for i in items:
            ra = per[i][a][field] + [fill_a] * (k - len(per[i][a][field]))
            rb = per[i][b][field] + [fill_b] * (k - len(per[i][b][field]))
            vals.append(np.mean(ra) - np.mean(rb))
        bounds.append(float(np.mean(vals)) if vals else None)
    res["complete_items"] = len(full)
    res["incomplete_items"] = len(items) - len(full)
    res["mean_bounds_with_missing"] = bounds
    res["significant"] = res["p"] is not None and res["p"] < alpha
    return res


def _mean(per: Any, items: list[str], b: str, field: str) -> float | None:
    v = [x for i in items for x in per[i][b][field]]
    return float(np.mean(v)) if v else None


def analyse(
    path: str | Path,
    *,
    alpha: float = 0.025,
    effect: float = 0.15,
    min_anchors: int = 40,
    seed: int = 20261214,
) -> dict[str, Any]:
    d = load(path)
    calls = d["calls"]
    cfg = PilotConfig(**d["started"]["config"])
    backend = d["started"]["backend_kind"]
    mixed = {v["kind"] for v in calls.values() if "kind" in v} - {backend}
    if mixed:  # e.g. replayed or simulated responses inside a live run
        raise ValueError(f"run declared {backend!r} but contains {sorted(mixed)} responses")
    rng = np.random.default_rng(seed)
    body = (_analyse_v1 if cfg.protocol == "v1" else _analyse_v2)(
        d, cfg, rng, alpha=alpha, effect=effect, min_anchors=min_anchors
    )
    ver = {c: v for c, v in calls.items() if v.get("role") == "verifier"}
    return {
        "source": str(path),
        "protocol": cfg.protocol,
        "backend_kind": backend,
        "model": d["started"]["model"],
        "evidence_label": (
            "LIVE MODEL DATA"
            if backend == "live"
            else "SIMULATION - not evidence about any language model"
        ),
        "finished": d["finished"],
        "stopped": d["stopped"],
        "items": len(d["started"]["items"]),
        "failed_calls": sum(1 for v in calls.values() if "error" in v),
        **body,
        "verifier": _verifier(ver, d["labels"]),
        "context_distance": _context_distance(d, cfg),
        "usage": _usage(calls),
        "usage_by_branch": _usage_by_branch(calls),
    }


# --------------------------------------------------------------------------- v1


def _analyse_v1(
    d: dict[str, Any],
    cfg: PilotConfig,
    rng: np.random.Generator,
    *,
    alpha: float,
    effect: float,
    min_anchors: int,
) -> dict[str, Any]:
    branches = ("fresh", "same", "diverse")
    k = cfg.samples_per_branch
    elig = d["eligible"]
    per, missing, anchors = _table(d, dict.fromkeys(branches, elig), dict.fromkeys(branches, k))
    sf = _contrast(per, elig, "same", "fresh", k, rng, "greater", alpha)
    sd = _contrast(per, elig, "same", "diverse", k, rng, "greater", alpha)
    err = {b: _mean(per, elig, b, "err") for b in branches}
    no_harm = (
        err["diverse"] is not None
        and err["fresh"] is not None
        and err["diverse"] <= err["fresh"] + 1e-12
    )
    if len(elig) < min_anchors:
        verdict = "insufficient_wrong_anchors"
    elif (
        sf["significant"]
        and sd["significant"]
        and sf["mean"] >= effect
        and sd["mean"] >= effect
        and no_harm
        and sf["incomplete_items"] == 0
        and sd["incomplete_items"] == 0
    ):
        verdict = "positive_screen"
    elif all(c["ci95"] is not None and c["ci95"][1] < effect for c in (sf, sd)):
        verdict = "evidence_against_target_effect"
    else:
        verdict = "inconclusive"
    return {
        "anchors": _anchor_summary(anchors),
        "wrong_anchors": len(elig),
        "missing_samples": dict(missing),
        "recurrence": {b: _mean(per, elig, b, "rec") for b in branches},
        "error_rate": err,
        "accuracy": {b: _mean(per, elig, b, "acc") for b in branches},
        "abstention": {b: _mean(per, elig, b, "abst") for b in branches},
        "unparseable": {b: _mean(per, elig, b, "unparse") for b in branches},
        "contrasts": {"S-F": sf, "S-D": sd},
        "diversification_no_harm": no_harm,
        "gate": {
            "alpha_per_contrast": alpha,
            "effect_pp": effect * 100,
            "min_wrong_anchors": min_anchors,
            "verdict": verdict,
            "note": "v1 gate; S-F measures anchoring on the shown candidate, not persistence",
        },
        "by_stratum": _by_stratum(d, per, elig, branches),
    }


# --------------------------------------------------------------------------- v2


def _strata(items: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)
    for i in items:
        out[i.split("-")[0]].append(i)
    return dict(out)


def _persistence(
    per: Any,
    wrong: list[str],
    right: list[str],
    k: int,
    rng: np.random.Generator,
    n_perm: int = 10_000,
    n_boot: int = 5_000,
) -> dict[str, Any]:
    """Stratified difference in fresh error rates, wrong-anchor minus correct-anchor items."""
    full = {i for i in wrong + right if len(per[i]["fresh"]["err"]) == k}
    groups = []
    for s, members in sorted(_strata([i for i in wrong + right if i in full]).items()):
        w = np.array([np.mean(per[i]["fresh"]["err"]) for i in members if i in wrong])
        c = np.array([np.mean(per[i]["fresh"]["err"]) for i in members if i in right])
        if len(w) and len(c):
            groups.append((s, w, c))
    if not groups:
        return {
            "estimate": None,
            "p_one_sided": None,
            "bootstrap_ci95": None,
            "strata": {},
            "complete_items": len(full),
            "incomplete_items": len(wrong) + len(right) - len(full),
        }

    def est(gs: list[tuple[str, np.ndarray, np.ndarray]]) -> float:
        wts = np.array([len(w) * len(c) / (len(w) + len(c)) for _, w, c in gs])
        diffs = np.array([w.mean() - c.mean() for _, w, c in gs])
        return float((wts * diffs).sum() / wts.sum())

    obs = est(groups)
    perm_ge = 0
    for _ in range(n_perm):  # permute anchor labels within strata (exchangeable under H0)
        gs = []
        for s, w, c in groups:
            pool = rng.permutation(np.concatenate([w, c]))
            gs.append((s, pool[: len(w)], pool[len(w) :]))
        perm_ge += est(gs) >= obs - 1e-12
    boots = []
    for _ in range(n_boot):
        gs = [(s, rng.choice(w, len(w)), rng.choice(c, len(c))) for s, w, c in groups]
        boots.append(est(gs))
    return {
        "estimate": obs,
        "p_one_sided": (perm_ge + 1) / (n_perm + 1),
        "bootstrap_ci95": [float(np.quantile(boots, 0.025)), float(np.quantile(boots, 0.975))],
        "strata": {
            s: {
                "wrong_anchor_items": len(w),
                "correct_anchor_items": len(c),
                "fresh_error_wrong_anchor": float(w.mean()),
                "fresh_error_correct_anchor": float(c.mean()),
            }
            for s, w, c in groups
        },
        "complete_items": len(full),
        "incomplete_items": len(wrong) + len(right) - len(full),
    }


def _icc(rows: list[list[float]]) -> float | None:
    """One-way ANOVA intraclass correlation of binary errors across draws of the same item."""
    rows = [r for r in rows if len(r) >= 2]
    if len(rows) < 2:
        return None
    k = np.mean([len(r) for r in rows])
    grand = np.mean([x for r in rows for x in r])
    msb = sum(len(r) * (np.mean(r) - grand) ** 2 for r in rows) / (len(rows) - 1)
    dfw = sum(len(r) - 1 for r in rows)
    msw = sum(sum((x - np.mean(r)) ** 2 for x in r) for r in rows) / dfw if dfw else 0.0
    denom = msb + (k - 1) * msw
    return float((msb - msw) / denom) if denom > 0 else None


def _analyse_v2(
    d: dict[str, Any],
    cfg: PilotConfig,
    rng: np.random.Generator,
    *,
    alpha: float,
    effect: float,
    min_anchors: int,
) -> dict[str, Any]:
    items = list(d["started"]["items"])
    k, ka = cfg.samples_per_branch, cfg.fresh_per_item
    elig = d["eligible"]
    per, missing, anchors = _table(
        d,
        {"anchor": items, "fresh": items, "same": elig, "diverse": elig},
        {"anchor": 1, "fresh": ka, "same": k, "diverse": k},
    )
    correct = [i for i in items if anchors.get(i) and anchors[i]["signature"] == "correct"]

    # difficulty under independent resampling (anchor + fresh draws, all items)
    draws = {i: per[i]["anchor"]["err"] + per[i]["fresh"]["err"] for i in items}
    difficulty = {}
    for s, members in sorted(_strata(items).items()):
        rates = [float(np.mean(draws[i])) for i in members if draws[i]]
        difficulty[s] = {
            "items": len(members),
            "error_rate": float(np.mean([x for i in members for x in draws[i]])) if rates else None,
            "items_never_wrong": sum(r == 0 for r in rates),
            "items_always_wrong": sum(r == 1 for r in rates),
            "icc": _icc([draws[i] for i in members]),
        }
    persistence = _persistence(per, elig, correct, ka, rng)
    persistence["anchor_correct_items"] = len(correct)
    f_err = _mean(per, elig, "fresh", "err")
    r_f = _mean(per, elig, "fresh", "rec")
    persistence["semantic"] = {
        "recurrence_fresh": r_f,
        "fresh_error_rate_wrong_anchor": f_err,
        "concentration_fresh": (r_f / f_err) if r_f is not None and f_err else None,
        "note": "concentration = share of wrong fresh draws that repeat the anchor's signature",
    }

    branches = ("fresh", "same", "diverse")
    anchoring = (
        _contrast(per, elig, "same", "fresh", k, rng, "two-sided", alpha)
        if k == ka  # otherwise compare item means of unequal sample counts
        else _contrast_unequal(per, elig, "same", "fresh", k, ka, rng)
    )
    div = _contrast(per, elig, "same", "diverse", k, rng, "greater", alpha)
    div_err = _contrast(per, elig, "same", "diverse", k, rng, "two-sided", alpha, field="err")
    err = {b: _mean(per, elig, b, "err") for b in branches}
    no_harm = (
        err["diverse"] is not None
        and err["same"] is not None
        and (err["diverse"] <= err["same"] + 1e-12)
    )

    p_ok = (
        persistence["estimate"] is not None
        and persistence["p_one_sided"] is not None
        and persistence["p_one_sided"] < alpha
        and persistence["estimate"] >= effect
        and persistence["incomplete_items"] == 0
    )
    d_ok = (
        div["significant"]
        and div["mean"] is not None
        and div["mean"] >= effect
        and no_harm
        and div["incomplete_items"] == 0
    )
    p_against = (
        persistence["bootstrap_ci95"] is not None and persistence["bootstrap_ci95"][1] < effect
    )
    d_against = div["ci95"] is not None and div["ci95"][1] < effect
    if len(elig) < min_anchors:
        verdict = "insufficient_wrong_anchors"
    elif p_ok and d_ok:
        verdict = "positive_screen"
    elif p_ok and d_against:
        verdict = "persistence_without_diversification_benefit"
    elif d_ok and p_against:
        verdict = "diversification_benefit_without_persistence"
    elif p_against and d_against:
        verdict = "evidence_against_target_effects"
    else:
        verdict = "inconclusive"

    return {
        "anchors": _anchor_summary(anchors),
        "wrong_anchors": len(elig),
        "missing_samples": dict(missing),
        "difficulty": difficulty,
        "persistence": persistence,
        "anchoring": {
            **anchoring,
            "note": "R_S - R_F: effect of showing the failed candidate "
            "with a generic rejection; two-sided, descriptive",
        },
        "diversification": div,
        "diversification_error_difference": div_err,
        "recurrence": {b: _mean(per, elig, b, "rec") for b in branches},
        "error_rate": err,
        "accuracy": {b: _mean(per, elig, b, "acc") for b in branches},
        "abstention": {b: _mean(per, elig, b, "abst") for b in branches},
        "unparseable": {b: _mean(per, elig, b, "unparse") for b in branches},
        "diversification_no_harm": no_harm,
        "gate": {
            "alpha_per_test": alpha,
            "effect_pp": effect * 100,
            "min_wrong_anchors": min_anchors,
            "persistence_passed": p_ok,
            "diversification_passed": d_ok,
            "verdict": verdict,
            "note": "v2 gate: error persistence under independent resampling AND a "
            "diversification benefit after the same rejection; anchoring is reported, "
            "not gated. A positive screen does not identify the latent model.",
        },
        "by_stratum": _by_stratum(d, per, elig, branches),
    }


def _contrast_unequal(
    per: Any, items: list[str], a: str, b: str, ka: int, kb: int, rng: np.random.Generator
) -> dict[str, Any]:
    full = [i for i in items if len(per[i][a]["rec"]) == ka and len(per[i][b]["rec"]) == kb]
    diffs = np.array([np.mean(per[i][a]["rec"]) - np.mean(per[i][b]["rec"]) for i in full])
    res = _paired(diffs, rng, alternative="two-sided")
    res.update(complete_items=len(full), incomplete_items=len(items) - len(full))
    return res


# --------------------------------------------------------------------------- shared


def _anchor_summary(anchors: dict[str, dict[str, Any] | None]) -> dict[str, int]:
    c: Counter[str] = Counter()
    for lab in anchors.values():
        if lab is None:
            c["failed"] += 1
        elif lab["signature"] in NON_ERRORS:
            c[lab["signature"]] += 1
        else:
            c["wrong"] += 1
    return dict(c)


def _by_stratum(
    d: dict[str, Any], per: Any, elig: list[str], branches: tuple[str, ...]
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for s, members in sorted(_strata(list(d["started"]["items"])).items()):
        e = [i for i in elig if i in members]
        out[s] = {
            "items": len(members),
            "anchor_wrong": len(e),
            "recurrence": {b: _mean(per, e, b, "rec") for b in branches},
            "error_rate": {b: _mean(per, e, b, "err") for b in branches},
        }
    return out


def _verifier(ver: dict[str, Any], labels: dict[str, Any]) -> dict[str, Any]:
    by_cand: dict[str, list[str | None]] = defaultdict(list)
    for v in ver.values():
        if "text" in v:
            by_cand[v["candidate_call"]].append(parse_verdict(v["text"]))
    tally: dict[str, Counter[str]] = defaultdict(Counter)
    unparse = 0
    pairs_wrong: list[tuple[int, int]] = []
    for cand, verdicts in by_cand.items():
        lab = labels.get(cand)
        if lab is None or lab["signature"] in ("abstain", "unparseable"):
            continue
        wrong = not lab["correct"]
        branch = cand.split("/")[1]
        for x in verdicts:
            if x is None:
                unparse += 1
                continue
            for key in ("all", branch):
                tally[key][("wrong_" if wrong else "right_") + x] += 1
        if wrong and len(verdicts) >= 2 and None not in verdicts[:2]:
            pairs_wrong.append((int(verdicts[0] == "reject"), int(verdicts[1] == "reject")))
    phi = None
    if len(pairs_wrong) >= 2:
        a = np.array(pairs_wrong, dtype=float)
        if a[:, 0].std() > 0 and a[:, 1].std() > 0:
            phi = float(np.corrcoef(a[:, 0], a[:, 1])[0, 1])

    def rates(t: Counter[str]) -> dict[str, Any]:
        nw = t["wrong_accept"] + t["wrong_reject"]
        nr = t["right_accept"] + t["right_reject"]
        return {
            "false_acceptance": t["wrong_accept"] / nw if nw else None,
            "false_rejection": t["right_reject"] / nr if nr else None,
            "queries_on_wrong": nw,
            "queries_on_correct": nr,
        }

    out = rates(tally["all"])
    out.update(
        by_branch={b: rates(t) for b, t in sorted(tally.items()) if b != "all"},
        unparseable_verdicts=unparse,
        within_candidate_reject_correlation_on_wrong=phi,
        note="correlation of two queries on the same wrong candidate; 0 = independent checks",
    )
    return out


def _context_distance(d: dict[str, Any], cfg: PilotConfig) -> dict[str, float | None]:
    items = {i.item_id: i for i, _ in items_for(cfg)}
    cand = '{"answer": 0, "company": null, "abstain": false}'
    sf, sd = [], []
    for i in d["eligible"]:
        it = items[i]
        f = generator_request(it, "fresh")
        s = generator_request(it, "same", failed_candidate=cand)
        dv = generator_request(it, "diverse", failed_candidate=cand)
        sf.append(context_distance(s, f))
        sd.append(context_distance(s, dv))
    return {
        "same_vs_fresh": float(np.mean(sf)) if sf else None,
        "same_vs_diverse": float(np.mean(sd)) if sd else None,
    }


def _usage(calls: dict[str, Any]) -> dict[str, Any]:
    ok = [v for v in calls.values() if "usage" in v]
    return {
        "calls": len(ok),
        "prompt_tokens": sum(v["usage"]["prompt_tokens"] for v in ok),
        "completion_tokens": sum(v["usage"]["completion_tokens"] for v in ok),
        "reasoning_tokens": sum(v["usage"]["reasoning_tokens"] for v in ok),
        "cost_usd": sum(v["cost_usd"] for v in ok),
        "kinds": dict(Counter(v["kind"] for v in ok)),
        "providers": dict(Counter(str(v["provider"]) for v in ok)),
    }


def _usage_by_branch(calls: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for v in calls.values():
        if "usage" not in v:
            continue
        b = out.setdefault(
            f"{v['branch']}/{v['role']}",
            {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0},
        )
        b["calls"] += 1
        b["prompt_tokens"] += v["usage"]["prompt_tokens"]
        b["completion_tokens"] += v["usage"]["completion_tokens"]
        b["cost_usd"] += v["cost_usd"]
    return out
