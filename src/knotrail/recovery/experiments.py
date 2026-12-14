"""Offline recovery-policy experiments. Exact model computations, not LLM results.

E1  reproduce the 14 December note (analysis.py): scenario table, misspecification, 27-grid.
E2  stronger baselines on the same grid: does the latent controller beat the *best* simple
    policy (history-independent optimum, tuned escalation/fixed rules), not only fixed retry?
E3  extensions: verifier verdict locking (sigma) and persistence-blindness coupling. What do
    they do to the value of re-checking and to the latent controller's advantage, and what
    does ignoring them cost?
E4  learning: parameters estimated from N randomised calibration episodes (EM for the latent
    model, pooled MLE for the projection); policies evaluated exactly on the true model.

All results carry their parameters, seeds and code version. Every number is an exact
expectation under an assumed model (E1-E3) or an average over simulated datasets (E4).
"""

from __future__ import annotations

import itertools
import json
import platform
import subprocess
import time
from pathlib import Path
from typing import Any

import numpy as np

from knotrail import __version__
from knotrail.recovery.estimation import (
    fit_latent,
    fit_projection,
    fit_selected,
    sample_episodes,
)
from knotrail.recovery.models import Params, build, note_parameters, projection
from knotrail.recovery.policies import fixed, rule_family, standard_policies, tuned_rule
from knotrail.recovery.pomdp import Loss, evaluate, optimal_policy

BUDGET = 6
LOSS = Loss(wrong=10.0, abstain=2.0, unit=0.10)
GRID = list(itertools.product([0.15, 0.35, 0.60], [0.10, 0.25, 0.45], [0.60, 0.80, 0.95]))
SIMPLE = (
    "projection",
    "tuned_rule",
    "fixed_same",
    "fixed_diverse",
    "fixed_check",
    "escalate_0",
    "escalate_1",
    "escalate_2",
)


def grid_params(pi: float, blind: float, rho: float) -> Params:
    p = note_parameters()
    return p.with_(pi=pi, blind=blind, same=(p.same[0], rho))


def compare(truth: Params, assumed: Params | None = None, loss: Loss = LOSS) -> dict[str, Any]:
    """All standard policies on one truth (policies built from ``assumed``, default truth)."""
    t = build(truth)
    a = build(assumed or truth)
    proj = build(projection(assumed or truth))
    pols, tuned_name = standard_policies(a, proj, loss, BUDGET)
    res = {
        name: evaluate(t, model, pol, loss, BUDGET).as_dict() for name, (model, pol) in pols.items()
    }
    best_simple = min(SIMPLE, key=lambda n: float(res[n]["loss"]))
    return {
        "policies": res,
        "tuned_rule_choice": tuned_name,
        "best_simple": best_simple,
        "gain_vs_projection": float(res["projection"]["loss"]) - float(res["latent"]["loss"]),
        "gain_vs_best_simple": float(res[best_simple]["loss"]) - float(res["latent"]["loss"]),
    }


# --------------------------------------------------------------------------- E1


def e1_reproduce_note() -> dict[str, Any]:
    out: dict[str, Any] = {"policy_results": {}, "grid": []}
    for name, p in (("persistent", note_parameters()), ("homogeneous", note_parameters(True))):
        lat, prj = build(p), build(projection(p))
        res = {
            "full": evaluate(lat, lat, optimal_policy(lat, LOSS, BUDGET), LOSS, BUDGET),
            "iid": evaluate(lat, prj, optimal_policy(prj, LOSS, BUDGET), LOSS, BUDGET),
        }
        for a in ("same", "diverse", "check"):
            res[a] = evaluate(lat, lat, fixed(a, lat.cost[a]), LOSS, BUDGET)
        out["policy_results"][name] = {k: v.as_dict() for k, v in res.items()}
    for name, truth, ass in (
        ("shift_to_homogeneous", note_parameters(True), note_parameters()),
        ("shift_to_persistent", note_parameters(), note_parameters(True)),
    ):
        tm, am = build(truth), build(ass)
        out["policy_results"][name] = evaluate(
            tm, am, optimal_policy(am, LOSS, BUDGET), LOSS, BUDGET
        ).as_dict()
    for pi, blind, rho in GRID:
        p = grid_params(pi, blind, rho)
        lat, prj = build(p), build(projection(p))
        f = evaluate(lat, lat, optimal_policy(lat, LOSS, BUDGET), LOSS, BUDGET)
        i = evaluate(lat, prj, optimal_policy(prj, LOSS, BUDGET), LOSS, BUDGET)
        out["grid"].append(
            {
                "pi": pi,
                "blind": blind,
                "rho": rho,
                "full_loss": f.loss,
                "iid_loss": i.loss,
                "gain": i.loss - f.loss,
                "full_wrong": f.wrong,
                "iid_wrong": i.wrong,
                "full_first": f.first_action,
                "iid_first": i.first_action,
            }
        )
    gains = [g["gain"] for g in out["grid"]]
    out["summary"] = {
        "scenarios_with_gain": sum(g > 1e-9 for g in gains),
        "median_gain": float(np.median(gains)),
        "mean_gain": float(np.mean(gains)),
        "max_gain": float(max(gains)),
        "gain_with_more_false_acceptance": sum(
            1 for g in out["grid"] if g["gain"] > 1e-9 and g["full_wrong"] > g["iid_wrong"]
        ),
    }
    return out


def compare_with_reference(ours: dict[str, Any], reference_path: str | Path) -> dict[str, Any]:
    ref = json.loads(Path(reference_path).read_text(encoding="utf-8"))
    diff = 0.0
    fields = ("correct", "wrong", "abstain", "cost_units", "loss")
    for name, block in ref["policy_results"].items():
        mine = ours["policy_results"][name]
        if "loss" in block:
            diff = max(diff, *(abs(mine[f] - block[f]) for f in fields))
        else:
            for k, v in block.items():
                diff = max(diff, *(abs(mine[k][f] - v[f]) for f in fields))
    for a, b in zip(ours["grid"], ref["grid"], strict=True):
        diff = max(diff, abs(a["full_loss"] - b["full_loss"]), abs(a["iid_loss"] - b["iid_loss"]))
    return {"max_abs_difference": diff, "reference": str(reference_path)}


# --------------------------------------------------------------------------- E2


def e2_strong_baselines() -> dict[str, Any]:
    rows = []
    for pi, blind, rho in GRID:
        c = compare(grid_params(pi, blind, rho))
        rows.append(
            {
                "pi": pi,
                "blind": blind,
                "rho": rho,
                **{
                    k: c[k]
                    for k in (
                        "tuned_rule_choice",
                        "best_simple",
                        "gain_vs_projection",
                        "gain_vs_best_simple",
                    )
                },
                "losses": {n: c["policies"][n]["loss"] for n in c["policies"]},
                "correct": {n: c["policies"][n]["correct"] for n in c["policies"]},
                "wrong": {n: c["policies"][n]["wrong"] for n in c["policies"]},
                "abstain": {n: c["policies"][n]["abstain"] for n in c["policies"]},
                "cost": {n: c["policies"][n]["cost_units"] for n in c["policies"]},
            }
        )
    g = [r["gain_vs_best_simple"] for r in rows]
    gt = [r["losses"]["tuned_rule"] - r["losses"]["latent"] for r in rows]
    return {
        "rows": rows,
        "summary": {
            "median_gain_vs_tuned_rule": float(np.median(gt)),
            "max_gain_vs_tuned_rule": float(max(gt)),
            "scenarios_with_gain_vs_best_simple": sum(x > 1e-9 for x in g),
            "median_gain_vs_best_simple": float(np.median(g)),
            "max_gain_vs_best_simple": float(max(g)),
            "best_simple_counts": {n: sum(r["best_simple"] == n for r in rows) for n in SIMPLE},
            "components_vs_projection": components(rows, "projection"),
            "components_vs_best_simple": components(rows, None),
        },
        "loss_weight_sensitivity": loss_sensitivity(),
    }


def classify(lat: dict[str, float], base: dict[str, float]) -> str:
    """Compare two outcome vectors component by component, not through the loss."""
    eps = 1e-9
    d = {k: lat[k] - base[k] for k in ("correct", "wrong", "abstain", "cost")}
    if all(abs(v) < eps for v in d.values()):
        return "identical"
    no_worse = d["correct"] > -eps and d["wrong"] < eps and d["abstain"] < eps and d["cost"] < eps
    no_better = (
        d["correct"] < eps and d["wrong"] > -eps and d["abstain"] > -eps and d["cost"] > -eps
    )
    if no_worse:
        return "dominates"
    if no_better:
        return "dominated"
    return "more_wrong_tradeoff" if d["wrong"] > eps else "other_tradeoff"


def components(rows: list[dict[str, Any]], against: str | None) -> dict[str, Any]:
    """Per-component differences latent - baseline (baseline = best simple if None)."""
    out: dict[str, Any] = {"classes": {}, "where_loss_lower": []}
    for r in rows:
        b = against or r["best_simple"]
        lat = {k: r[k]["latent"] for k in ("correct", "wrong", "abstain", "cost")}
        base = {k: r[k][b] for k in ("correct", "wrong", "abstain", "cost")}
        cls = classify(lat, base)
        out["classes"][cls] = out["classes"].get(cls, 0) + 1
        if r["losses"][b] - r["losses"]["latent"] > 1e-9:
            out["where_loss_lower"].append(
                {
                    "pi": r["pi"],
                    "blind": r["blind"],
                    "rho": r["rho"],
                    "baseline": b,
                    "class": cls,
                    **{f"d_{k}": lat[k] - base[k] for k in lat},
                    "d_loss": r["losses"]["latent"] - r["losses"][b],
                }
            )
    return out


def loss_sensitivity(weights: tuple[float, ...] = (5.0, 10.0, 25.0, 50.0)) -> list[dict[str, Any]]:
    """Re-solve both controllers when a false acceptance costs more (abstention fixed at 2)."""
    out = []
    for w in weights:
        loss = Loss(wrong=w, abstain=LOSS.abstain, unit=LOSS.unit)
        rows = []
        for pi, blind, rho in GRID:
            t = build(grid_params(pi, blind, rho))
            pj = build(projection(grid_params(pi, blind, rho)))
            lat = evaluate(t, t, optimal_policy(t, loss, BUDGET), loss, BUDGET).as_dict()
            prj = evaluate(t, pj, optimal_policy(pj, loss, BUDGET), loss, BUDGET).as_dict()
            rows.append((lat, prj))
        gains = [float(p["loss"]) - float(la["loss"]) for la, p in rows]
        keys = ("correct", "wrong", "abstain", "cost_units")
        out.append(
            {
                "wrong_weight": w,
                "scenarios_with_gain": sum(g > 1e-9 for g in gains),
                "max_gain": max(gains),
                "gain_with_more_wrong": sum(
                    g > 1e-9 and float(la["wrong"]) > float(p["wrong"]) + 1e-9
                    for g, (la, p) in zip(gains, rows, strict=True)
                ),
                "classes": _count(classify(_c(la), _c(p)) for la, p in rows),
                "mean_latent": {k: float(np.mean([float(la[k]) for la, _ in rows])) for k in keys},
                "mean_projection": {
                    k: float(np.mean([float(p[k]) for _, p in rows])) for k in keys
                },
            }
        )
    return out


def _c(o: dict[str, Any]) -> dict[str, float]:
    return {
        "correct": float(o["correct"]),
        "wrong": float(o["wrong"]),
        "abstain": float(o["abstain"]),
        "cost": float(o["cost_units"]),
    }


def _count(xs: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


# --------------------------------------------------------------------------- E3


def e3_extensions(
    sigmas: tuple[float, ...] = (0.0, 0.5, 0.9), couplings: tuple[float, ...] = (0.0, 0.5, 0.9)
) -> dict[str, Any]:
    rows = []
    base = grid_params(0.60, 0.45, 0.60)  # the grid scenario with the largest latent gain
    for sigma, coupling in itertools.product(sigmas, couplings):
        truth = base.with_(sigma=sigma, coupling=coupling)
        c = compare(truth)
        t = build(truth)
        # the 8-state controller of the note, unaware of sigma and coupling
        naive = base.with_(sigma=0.0, coupling=0.0)
        nm = build(naive)
        naive_out = evaluate(t, nm, optimal_policy(nm, LOSS, BUDGET), LOSS, BUDGET).as_dict()
        rows.append(
            {
                "sigma": sigma,
                "coupling": coupling,
                "best_simple": c["best_simple"],
                "gain_vs_best_simple": c["gain_vs_best_simple"],
                "gain_vs_projection": c["gain_vs_projection"],
                "latent": c["policies"]["latent"],
                "projection": c["policies"]["projection"],
                "fixed_check": c["policies"]["fixed_check"],
                "tuned_rule": c["policies"]["tuned_rule"],
                "note_controller_unaware": naive_out,
                "cost_of_ignoring_extensions": float(naive_out["loss"])
                - float(c["policies"]["latent"]["loss"]),
            }
        )
    return {"base": base.__dict__ | {"q": base.q}, "rows": rows}


# --------------------------------------------------------------------------- E4


ESTIMATORS = ("latent_em", "latent_map", "latent_if_bic", "projection_fit", "tuned_rule_fit")
MAP_STRENGTH = 10.0  # pseudo-observations per rate, centred on the pooled estimate


def e4_learning(
    sizes: tuple[int, ...] = (25, 100, 400, 1600),
    seeds: int = 20,
    episode_length: int = 4,
    scenarios: dict[str, Params] | None = None,
    seed: int = 20261214,
) -> dict[str, Any]:
    """Controllers built from N calibration episodes, evaluated exactly on the true model.

    Estimators: latent EM (MLE), latent MAP-EM shrunk towards the pooled estimate,
    latent-if-BIC-prefers-it-else-projection, pooled projection, and the tuned rule on the
    projection. Correct, wrong, abstain and cost are reported next to the loss.
    """
    scenarios = scenarios or {
        "note_example": note_parameters(),
        "max_grid_gain": grid_params(0.60, 0.45, 0.60),
        "no_latent_structure": note_parameters(null=True),
    }
    out: dict[str, Any] = {
        "sizes": list(sizes),
        "seeds": seeds,
        "episode_length": episode_length,
        "map_strength": MAP_STRENGTH,
        "scenarios": {},
    }
    keys = ("correct", "wrong", "abstain", "cost_units", "loss")
    for si, (sname, truth) in enumerate(scenarios.items()):
        t = build(truth)
        lat_oracle = evaluate(t, t, optimal_policy(t, LOSS, BUDGET), LOSS, BUDGET)
        pj = build(projection(truth))
        proj_oracle = evaluate(t, pj, optimal_policy(pj, LOSS, BUDGET), LOSS, BUDGET)
        per_n = []
        for n in sizes:
            vals: dict[str, list[dict[str, Any]]] = {e: [] for e in ESTIMATORS}
            chose_latent = 0
            for s in range(seeds):
                rng = np.random.default_rng([seed, si, n, s])
                data = sample_episodes(t, n, episode_length, rng)
                fits = {
                    "latent_em": fit_latent(data, rng)[0],
                    "latent_map": fit_latent(data, rng, prior_strength=MAP_STRENGTH)[0],
                    "projection_fit": fit_projection(data, truth),
                }
                sel, which = fit_selected(data, rng, truth)
                fits["latent_if_bic"] = sel
                chose_latent += which == "latent"
                for name, params in fits.items():
                    m = build(params)
                    o = evaluate(t, m, optimal_policy(m, LOSS, BUDGET), LOSS, BUDGET)
                    vals[name].append(o.as_dict())
                pm = build(fits["projection_fit"])
                _, rule = tuned_rule(pm, LOSS, BUDGET)
                vals["tuned_rule_fit"].append(evaluate(t, pm, rule, LOSS, BUDGET).as_dict())
            loss = {e: np.array([float(v["loss"]) for v in vals[e]]) for e in ESTIMATORS}
            diff = loss["projection_fit"] - loss["latent_em"]
            per_n.append(
                {
                    "n_episodes": n,
                    **{
                        e: {
                            k: {
                                "mean": float(np.mean([float(v[k]) for v in vals[e]])),
                                "sd": float(np.std([float(v[k]) for v in vals[e]], ddof=1)),
                            }
                            for k in keys
                        }
                        for e in ESTIMATORS
                    },
                    "bic_chose_latent": chose_latent / seeds,
                    "paired_gain_latent_vs_projection": {
                        "mean": float(diff.mean()),
                        "sd": float(diff.std(ddof=1)),
                        "share_positive": float((diff > 1e-9).mean()),
                    },
                    "paired_gain_map_vs_projection": {
                        "mean": float((loss["projection_fit"] - loss["latent_map"]).mean()),
                        "share_positive": float(
                            (loss["projection_fit"] - loss["latent_map"] > 1e-9).mean()
                        ),
                    },
                }
            )
        out["scenarios"][sname] = {
            "params": truth.__dict__,
            "latent_oracle": lat_oracle.as_dict(),
            "projection_oracle": proj_oracle.as_dict(),
            "latent_oracle_loss": lat_oracle.loss,
            "projection_oracle_loss": proj_oracle.loss,
            "by_size": per_n,
        }
    return out


# --------------------------------------------------------------------------- driver


def provenance() -> dict[str, Any]:
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True, timeout=5
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        sha = None
    return {
        "knotrail_version": __version__,
        "git_sha": sha,
        "python": platform.python_version(),
        "numpy": np.__version__,
        "budget": BUDGET,
        "loss": LOSS.__dict__,
        "kind": "exact model computation (E1-E3) and simulated estimation (E4); no LLM calls",
        "created_unix": int(time.time()),
    }


def run_all(
    out_dir: str | Path, *, quick: bool = False, reference: str | Path | None = None
) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {"provenance": provenance()}
    results["E1"] = e1_reproduce_note()
    if reference and Path(reference).exists():
        results["E1"]["reference_check"] = compare_with_reference(results["E1"], reference)
    results["E2"] = e2_strong_baselines()
    results["E3"] = e3_extensions((0.0, 0.9), (0.0, 0.9)) if quick else e3_extensions()
    results["E4"] = e4_learning(sizes=(50, 400), seeds=4) if quick else e4_learning()
    (out / "recovery_results.json").write_text(
        json.dumps(results, indent=2, default=str), encoding="utf-8"
    )
    (out / "recovery_summary.md").write_text(summary_markdown(results), encoding="utf-8")
    return results


def summary_markdown(r: dict[str, Any]) -> str:
    e1, e2, e3, e4 = r["E1"], r["E2"], r["E3"], r["E4"]
    lines = [
        "# Recovery-policy experiments (offline)",
        "",
        "> Exact expectations under assumed models (E1-E3) and averages over simulated",
        "> calibration datasets (E4). **These are not LLM results.**",
        "",
        f"Provenance: `{json.dumps(r['provenance'])}`",
        "",
        "## E1 Reproduction of the 14 December note",
        "",
    ]
    if "reference_check" in e1:
        lines.append(
            f"Max absolute difference from the note's results.json: "
            f"{e1['reference_check']['max_abs_difference']:.2e}."
        )
    s = e1["summary"]
    lines += [
        f"Latent vs history-independent optimum on the 27-scenario grid: gain in "
        f"{s['scenarios_with_gain']} scenarios, median {s['median_gain']:.3f}, mean "
        f"{s['mean_gain']:.4f}, max {s['max_gain']:.3f} loss units; in "
        f"{s['gain_with_more_false_acceptance']} of those the latent policy accepts more wrong "
        "answers.",
        "",
        "| policy | correct | wrong | abstain | cost | loss |",
        "|---|---|---|---|---|---|",
    ]
    for k, v in e1["policy_results"]["persistent"].items():
        lines.append(
            f"| {k} | {v['correct']:.4f} | {v['wrong']:.4f} | {v['abstain']:.4f} | "
            f"{v['cost_units']:.3f} | {v['loss']:.4f} |"
        )
    s2 = e2["summary"]
    lines += [
        "",
        "## E2 Against the best simple policy",
        "",
        f"Latent controller better than the best simple policy in "
        f"{s2['scenarios_with_gain_vs_best_simple']}/27 scenarios; median gain "
        f"{s2['median_gain_vs_best_simple']:.4f}, max {s2['max_gain_vs_best_simple']:.4f}.",
        f"Best simple policy per scenario: {s2['best_simple_counts']}.",
        "",
        "Component comparison (latent minus baseline; *dominates* = no worse in correct, wrong, "
        "abstain and cost, better in one):",
        f"vs projection {s2['components_vs_projection']['classes']}; "
        f"vs best simple {s2['components_vs_best_simple']['classes']}.",
        "",
        "Scenarios where the latent loss is lower than the projection's:",
        "",
        "| pi | blind | rho | class | d correct | d wrong | d abstain | d cost | d loss |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for w in s2["components_vs_projection"]["where_loss_lower"]:
        lines.append(
            f"| {w['pi']} | {w['blind']} | {w['rho']} | {w['class']} | {w['d_correct']:+.4f} | "
            f"{w['d_wrong']:+.4f} | {w['d_abstain']:+.4f} | {w['d_cost']:+.3f} | "
            f"{w['d_loss']:+.4f} |"
        )
    lines += [
        "",
        "Loss-weight sensitivity (both controllers re-solved; abstention weight 2, cost 0.1):",
        "",
        "| wrong weight | scenarios with gain | of which more wrong | max gain | classes "
        "| latent wrong / abstain | projection wrong / abstain |",
        "|---|---|---|---|---|---|---|",
    ]
    for w in e2["loss_weight_sensitivity"]:
        ml, mp = w["mean_latent"], w["mean_projection"]
        lines.append(
            f"| {w['wrong_weight']:g} | {w['scenarios_with_gain']} | {w['gain_with_more_wrong']} | "
            f"{w['max_gain']:.4f} | {w['classes']} | {ml['wrong']:.4f} / {ml['abstain']:.4f} | "
            f"{mp['wrong']:.4f} / {mp['abstain']:.4f} |"
        )
    lines += [
        "",
        "## E3 Verifier verdict locking (sigma) and persistence-blindness coupling",
        "",
        "Base scenario pi=0.60, blind=0.45, rho=0.60. Each cell: correct / wrong / abstain / "
        "cost (loss).",
        "",
        "| sigma | coupling | latent | projection | fixed_check | note controller (unaware) "
        "| best simple |",
        "|---|---|---|---|---|---|---|",
    ]

    def cell(o: dict[str, Any]) -> str:
        return (
            f"{float(o['correct']):.3f} / {float(o['wrong']):.3f} / {float(o['abstain']):.3f} / "
            f"{float(o['cost_units']):.2f} ({float(o['loss']):.3f})"
        )

    for row in e3["rows"]:
        lines.append(
            f"| {row['sigma']} | {row['coupling']} | {cell(row['latent'])} | "
            f"{cell(row['projection'])} | {cell(row['fixed_check'])} | "
            f"{cell(row['note_controller_unaware'])} | {row['best_simple']} |"
        )
    lines += ["", "## E4 Learning the parameters from calibration episodes", ""]
    lines.append(
        f"Means over {e4['seeds']} simulated calibration sets per size; each cell: correct / "
        f"wrong / abstain / cost (loss). MAP strength {e4['map_strength']:g}."
    )
    lines.append("")
    for name, sc in e4["scenarios"].items():
        lines += [
            f"**{name}** — oracle latent {cell(sc['latent_oracle'])}; oracle projection "
            f"{cell(sc['projection_oracle'])}",
            "",
            "| episodes | latent EM | latent MAP | latent if BIC | projection | tuned rule "
            "| BIC chose latent | EM gain vs projection (mean, share > 0) |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for b in sc["by_size"]:
            g = b["paired_gain_latent_vs_projection"]

            def mcell(e: dict[str, Any]) -> str:
                return cell({k: e[k]["mean"] for k in e})

            lines.append(
                f"| {b['n_episodes']} | {mcell(b['latent_em'])} | {mcell(b['latent_map'])} | "
                f"{mcell(b['latent_if_bic'])} | {mcell(b['projection_fit'])} | "
                f"{mcell(b['tuned_rule_fit'])} | {b['bic_chose_latent']:.2f} | "
                f"{g['mean']:+.4f}, {g['share_positive']:.2f} |"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


__all__ = [
    "compare",
    "e1_reproduce_note",
    "e2_strong_baselines",
    "e3_extensions",
    "e4_learning",
    "rule_family",
    "run_all",
]
