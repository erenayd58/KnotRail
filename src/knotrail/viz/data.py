"""Read-only view models for the observation UI, built from recorded event stores.

Nothing here computes results of its own: every number shown in the UI comes from a run's
event log, its stored score, or a results file written by an experiment command. The UI keeps
the evidence kinds apart: scripted, simulated, replay and live runs, and exact computations.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from knotrail import __version__
from knotrail.store.events import EventStore

# run folders written by the UI itself: ad hoc, never part of a comparison
AD_HOC = ("demo", "playground", "replay")

EVIDENCE_KINDS: dict[str, dict[str, str]] = {
    "scripted": {
        "label": "Scripted",
        "text": "A deterministic rule-based agent stands in for the LLM. It shows the harness "
        "mechanics; it is not evidence about any language model.",
    },
    "simulated": {
        "label": "Simulated",
        "text": "Responses come from a stochastic model with known parameters. Validates "
        "pipelines and power; not evidence about any language model.",
    },
    "replay": {
        "label": "Replay",
        "text": "Recorded responses returned again for byte-identical requests. Regression "
        "evidence, never an independent sample.",
    },
    "live": {
        "label": "Live",
        "text": "Responses from a real model through the pinned provider, with ledger costs. "
        "The repository holds one two-item integration check, not a scientific result.",
    },
    "exact": {
        "label": "Exact",
        "text": "Exact expectations computed under an assumed model (finite-budget POMDP). "
        "Statements about the model, not about LLMs.",
    },
}

FAULT_TEXT = {
    "plausible_deviation": "one cell off by 2-15 percent",
    "scale": "one cell multiplied or divided by 1000",
    "unit_label": "the whole table presented in TRY instead of thousand TRY",
    "period_shift": "the current-period column carries the comparative values",
    "sign": "the sign of one cell flipped",
    "similar_label": "a cell carries the value of a similarly labelled row",
    "sibling_shift": "an amount moved between sibling components; totals intact",
    "stale_restatement": "a superseded filing version is served",
    "persistent_silent": "the same wrong value on every read",
}

CONDITION_TEXT = {
    "C0": "No fault. The clean baseline.",
    "C1": "A counterfactual first-read fault flips the stage-1 selection; an external alarm "
    "names the wrong record at the agent's first finish.",
    "C3_explicit": "A persistent source failure with explicit error codes on one stage-1 "
    "company: the fallback rule must apply.",
    "C3_implicit": "A persistent silent corruption on one stage-1 company (the same wrong "
    "value on every read).",
    "fault": "One first-read fault of the chosen catalogue type on a stage-1 company; no alarm.",
}

CONFIG_TEXT = {
    "R": "ReAct history context, no verifier, no controller",
    "S+V": "summary context with the programmatic verifier",
    "D": "structured state-table context only",
    "D+V": "state table + verifier R1-R6",
    "D+K": "state table + recovery controller K",
    "D+V+K": "state table + verifier + recovery controller K",
}


def safe_path(root: Path, rel: str) -> Path:
    p = (root / rel).resolve()
    if root.resolve() not in p.parents or p.suffix != ".sqlite":
        raise PermissionError("path outside the runs directory")
    return p


def _kind_of(store: EventStore) -> str:
    first = store.first_event()
    return "pilot" if first is not None and first.type == "pilot_started" else "harness"


def _group_of(rel: Path) -> str:
    return rel.parts[0] if len(rel.parts) > 1 else "runs"


def list_runs(root: Path) -> list[dict[str, Any]]:
    out = []
    for p in sorted(root.rglob("*.sqlite")):
        rel_path = p.relative_to(root)
        rel = rel_path.as_posix()
        group = _group_of(rel_path)
        try:
            mtime = p.stat().st_mtime
            with EventStore(p) as store:
                if store.length == 0:
                    continue
                kind = _kind_of(store)
                if kind == "pilot":
                    first = store.first_event()
                    started = first.data if first is not None else {}
                    out.append(
                        {
                            "path": rel,
                            "type": "pilot",
                            "group": group,
                            "run_id": p.stem,
                            "model_kind": started.get("backend_kind"),
                            "label": "pilot",
                            "protocol": started.get("protocol")
                            or (started.get("config") or {}).get("protocol"),
                            "events": store.length,
                            "mtime": mtime,
                        }
                    )
                    continue
                spec = store.get_meta("spec") or {}
                man = store.get_meta("manifest") or {}
                score = store.get_meta("score") or {}
                out.append(
                    {
                        "path": rel,
                        "type": "harness",
                        "group": group,
                        "run_id": spec.get("run_id", p.stem),
                        "label": man.get("harness_label"),
                        "condition": spec.get("condition"),
                        "fault_type": spec.get("fault_type"),
                        "structure": spec.get("structure"),
                        "depth": spec.get("depth"),
                        "family": spec.get("family_index"),
                        "model_kind": man.get("model_kind"),
                        "outcome": score.get("outcome"),
                        "decision_accuracy": score.get("decision_accuracy"),
                        "finished": bool(score),
                        "events": store.length,
                        "demo": group in AD_HOC,
                        "mtime": mtime,
                    }
                )
        except Exception as exc:  # a broken or foreign file must not break the listing
            out.append({"path": rel, "type": "unreadable", "group": group, "error": str(exc)})
    return out


def load_run(root: Path, rel: str) -> dict[str, Any]:
    p = safe_path(root, rel)
    if not p.is_file():
        raise FileNotFoundError(rel)
    with EventStore(p) as store:
        kind = _kind_of(store)
        events = [
            {"seq": e.seq, "type": e.type, "channel": e.channel, "data": e.data, "t": e.wall_time}
            for e in store.all_events()
        ]
        res: dict[str, Any] = {
            "path": rel,
            "type": kind,
            "group": _group_of(Path(rel)),
            "events": events,
            "chain_ok": store.verify_chain(),
            "head_hash": store.head_hash,
        }
        if kind == "harness":
            res.update(
                spec=store.get_meta("spec"),
                manifest=store.get_meta("manifest"),
                score=store.get_meta("score"),
            )
    if kind == "pilot":
        from knotrail.eval.pilot.analysis import analyse

        res["analysis"] = analyse(p)
    return res


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def comparisons(root: Path, results: Path) -> dict[str, Any]:
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for p in sorted(root.rglob("*.sqlite")):
        if _group_of(p.relative_to(root)) in AD_HOC:  # ad hoc runs are not compared
            continue
        try:
            with EventStore(p) as store:
                score = store.get_meta("score")
                man = store.get_meta("manifest") or {}
        except Exception:
            continue
        if not score:
            continue
        key = (
            man.get("model_kind"),
            score.get("label"),
            score.get("condition"),
            score.get("structure"),
            score.get("depth"),
        )
        groups[key].append(score)
    rows = []
    for (kind, label, cond, struct, depth), scores in sorted(groups.items(), key=str):
        n = len(scores)
        outcomes: dict[str, int] = defaultdict(int)
        for s in scores:
            outcomes[s["outcome"]] += 1
        rows.append(
            {
                "model_kind": kind,
                "label": label,
                "condition": cond,
                "structure": struct,
                "depth": depth,
                "n": n,
                "decision_accuracy": sum(s["decision_accuracy"] for s in scores) / n,
                "outcomes": dict(outcomes),
                "llm_calls": sum(s["llm_calls"] for s in scores) / n,
                "prompt_tokens": sum(s["prompt_tokens"] for s in scores) / n,
                "cost_usd": sum(s["cost_usd"] for s in scores) / n,
                "rejections": sum(s.get("rejections", 0) for s in scores) / n,
                "controller_transitions": sum(s.get("controller_transitions", 0) for s in scores)
                / n,
                "invalidation_matches": sum(
                    1 for s in scores if (s.get("invalidation") or {}).get("matches_oracle")
                ),
                "with_invalidation": sum(1 for s in scores if s.get("invalidation")),
            }
        )
    extra: dict[str, Any] = {}
    rec = _read_json(results / "recovery" / "recovery_results.json")
    if rec:
        extra["recovery"] = {
            "kind": rec["provenance"]["kind"],
            "E1": rec["E1"]["summary"],
            "E2": rec["E2"]["summary"],
            "E3": rec["E3"]["rows"],
            "E4": rec["E4"]["scenarios"],
        }
    pw = _read_json(results / "pilot_simulation" / "pilot_power_v2.json")
    if pw:
        extra["pilot_power"] = pw
    return {"harness": rows, **extra}


# --------------------------------------------------------------------------- workspaces


def results_index(results: Path) -> list[dict[str, Any]]:
    """Every results file the UI reads, with its own kind statement and modification time."""
    files: list[tuple[str, str, Callable[[Any], Any]]] = [
        ("recovery/recovery_results.json", "exact", lambda j: j["provenance"]["kind"]),
        ("scripted_bench/bench.json", "scripted", lambda j: j["meta"]["kind"]),
        ("verifier_coverage/coverage.json", "simulated", lambda j: j["kind"]),
        ("pilot_simulation/pilot_power_v2.json", "simulated", lambda j: j.get("kind")),
        ("pilot_simulation/pilot_power_v1.json", "simulated", lambda j: j.get("kind")),
        ("live/preflight_2026-12-14.json", "metadata", lambda j: j["kind"]),
    ]
    out = []
    for rel, kind, stmt in files:
        p = results / rel
        if not p.exists():
            continue
        try:
            statement = stmt(_read_json(p))
        except (KeyError, TypeError, json.JSONDecodeError):
            statement = None
        out.append(
            {
                "path": f"results/{rel}",
                "kind": kind,
                "statement": statement,
                "mtime": p.stat().st_mtime,
            }
        )
    return out


def overview(root: Path, results: Path) -> dict[str, Any]:
    runs = list_runs(root)
    by_kind: Counter[str] = Counter()
    by_group: Counter[str] = Counter()
    outcomes: Counter[str] = Counter()
    for r in runs:
        by_kind[str(r.get("model_kind") or r["type"])] += 1
        by_group[str(r["group"])] += 1
        if r.get("outcome"):
            outcomes[str(r["outcome"])] += 1
    rec = _read_json(results / "recovery" / "recovery_results.json")
    findings: dict[str, Any] = {}
    if rec:
        e1, e2 = rec["E1"]["summary"], rec["E2"]["summary"]
        findings["recovery"] = {
            "kind": rec["provenance"]["kind"],
            "grid_scenarios": len(rec["E1"]["grid"]),
            "scenarios_with_gain": e1["scenarios_with_gain"],
            "max_gain": e1["max_gain"],
            "gain_with_more_false_acceptance": e1["gain_with_more_false_acceptance"],
            "projection_best_simple": e2["best_simple_counts"].get("projection"),
            "reference_max_abs_difference": rec["E1"]["reference_check"]["max_abs_difference"],
        }
    cov = _read_json(results / "verifier_coverage" / "coverage.json")
    if cov:
        missed = {
            k: v["harmful_missed_by_any_flag"]
            for k, v in cov["variants"].items()
            if v.get("harmful_missed_by_any_flag", 0) > 0
        }
        findings["coverage"] = {
            "kind": cov["kind"],
            "variants": len(cov["variants"]),
            "false_alarm_rate": cov["clean"]["any_flag"],
            "variants_with_misses": missed,
        }
    inv = {"matches": 0, "of": 0, "runs": 0}
    for row in comparisons(root, results)["harness"]:
        if row["model_kind"] == "scripted":
            inv["matches"] += row["invalidation_matches"]
            inv["of"] += row["with_invalidation"]
            inv["runs"] += row["n"]
    findings["invalidation"] = {"kind": "scripted", **inv}
    showcase = [
        r
        for r in runs
        if r["type"] == "harness"
        and r.get("finished")
        and r.get("condition") == "C1"
        and r.get("label") in ("D+K", "D+V+K")
        and r.get("structure") == "deep"
        and r.get("model_kind") == "scripted"
    ]
    # D+K first: without a verifier the faulted value flows on until the alarm
    showcase.sort(
        key=lambda r: (
            r.get("label") != "D+K",
            r.get("group") != "bench",
            r.get("depth") != 6,
            r["path"],
        )
    )
    return {
        "version": __version__,
        "showcase": showcase[0]["path"] if showcase else None,
        "runs_dir": str(root.resolve()),
        "runs": len(runs),
        "by_kind": dict(by_kind),
        "by_group": dict(by_group),
        "outcomes": dict(outcomes),
        "live_runs": by_kind.get("live", 0),
        "results": results_index(results),
        "findings": findings,
    }


def controller_usage(root: Path) -> dict[str, dict[str, int]]:
    """How often each controller rule fired in recorded runs, by evidence kind."""
    out: dict[str, Counter[str]] = defaultdict(Counter)
    for p in sorted(root.rglob("*.sqlite")):
        try:
            with EventStore(p) as store:
                man = store.get_meta("manifest") or {}
                kind = str(man.get("model_kind") or "unknown")
                for e in store.events_of_type("controller"):
                    out[kind][str(e.data.get("rule"))] += 1
        except Exception:
            continue
    return {k: dict(v) for k, v in out.items()}


def research(root: Path, results: Path) -> dict[str, Any]:
    from knotrail.controller.machine import TRANSITIONS, KState

    rec = _read_json(results / "recovery" / "recovery_results.json")
    out: dict[str, Any] = {
        "transitions": [
            {"rule": r, "trigger": t, "change": c, "action": a} for r, t, c, a in TRANSITIONS
        ],
        "states": [s.value for s in KState],
        "controller_usage": controller_usage(root),
    }
    if rec:
        e2 = rec["E2"]
        out["recovery"] = {
            "provenance": rec["provenance"],
            "E1": {
                "summary": rec["E1"]["summary"],
                "grid": rec["E1"]["grid"],
                "reference_check": rec["E1"]["reference_check"],
                "policy_results": rec["E1"]["policy_results"],
            },
            "E2": {
                "summary": e2["summary"],
                "loss_weight_sensitivity": e2["loss_weight_sensitivity"],
                "rows": [
                    {
                        k: r[k]
                        for k in (
                            "pi",
                            "blind",
                            "rho",
                            "best_simple",
                            "gain_vs_projection",
                            "tuned_rule_choice",
                        )
                    }
                    | {
                        "wrong": {n: r["wrong"][n] for n in ("latent", "projection")},
                        "abstain": {n: r["abstain"][n] for n in ("latent", "projection")},
                    }
                    for r in e2["rows"]
                ],
            },
            "E3": rec["E3"],
            "E4": rec["E4"],
        }
    return out


def experiments(root: Path, results: Path) -> dict[str, Any]:
    out = comparisons(root, results)
    bench = _read_json(results / "scripted_bench" / "bench.json")
    if bench:
        out["bench_meta"] = bench["meta"]
    cov = _read_json(results / "verifier_coverage" / "coverage.json")
    if cov:
        out["coverage"] = cov
    pre = _read_json(results / "live" / "preflight_2026-12-14.json")
    if pre:
        pin = pre.get("pinned_endpoint") or {}
        out["preflight"] = {
            "kind": pre.get("kind"),
            "fetched": pre.get("fetched"),
            "model": (pre.get("model") or {}).get("id"),
            "endpoint": pin.get("tag"),
            "pricing": pin.get("pricing"),
            "context_length": pin.get("context_length"),
            "endpoint_count": pre.get("endpoint_count"),
        }
    out["pilot_runs"] = [r for r in list_runs(root) if r["type"] == "pilot"]
    out["results"] = results_index(results)
    return out


def meta() -> dict[str, Any]:
    from knotrail.agent.loop import HarnessConfig
    from knotrail.cli import CONDITIONS, CONFIGS
    from knotrail.controller.machine import TRANSITIONS
    from knotrail.eval.oracle import C1_TYPES
    from knotrail.faults.catalog import FaultType

    return {
        "version": __version__,
        "context_budget": HarnessConfig().context_budget,
        "transitions": {r: {"trigger": t, "change": c, "action": a} for r, t, c, a in TRANSITIONS},
        "configs": [{"label": c, "text": CONFIG_TEXT[c]} for c in CONFIGS],
        "conditions": [{"id": c, "text": CONDITION_TEXT[c]} for c in (*CONDITIONS, "fault")],
        "fault_types": [{"id": f.value, "text": FAULT_TEXT.get(f.value, "")} for f in FaultType],
        "c1_fault_types": [f.value for f in C1_TYPES],
        "evidence_kinds": EVIDENCE_KINDS,
    }
