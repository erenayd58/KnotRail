"""``knotrail`` command line.

Offline by default. Paid calls need all three: ``--live``, ``--i-understand-this-costs-money``
and the environment variable ``KNOTRAIL_ALLOW_PAID=yes`` (plus ``OPENROUTER_API_KEY``). Every
paid command prints a worst-case cost first and runs under a hard ledger cap.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
from pathlib import Path
from typing import Any

from knotrail import __version__

CONFIGS = ("R", "S+V", "D", "D+V", "D+K", "D+V+K")
CONDITIONS = ("C0", "C1", "C3_explicit", "C3_implicit")


def harness_of(label: str) -> dict[str, Any]:
    ctx = {"R": "react", "S": "summary", "D": "state"}[label[0]]
    return {"context": ctx, "verifier": "+V" in label, "controller": "+K" in label}


def _print(obj: Any) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _paid_ok(args: argparse.Namespace) -> bool:
    if not (getattr(args, "live", False) and getattr(args, "i_understand_this_costs_money", False)):
        return False
    if os.environ.get("KNOTRAIL_ALLOW_PAID") != "yes":
        sys.exit("refusing paid calls: set KNOTRAIL_ALLOW_PAID=yes in the environment")
    if not os.environ.get("OPENROUTER_API_KEY"):
        sys.exit("refusing paid calls: OPENROUTER_API_KEY is not set")
    return True


# --------------------------------------------------------------------------- harness runs


def cmd_run(args: argparse.Namespace) -> None:
    from knotrail.agent.loop import HarnessConfig
    from knotrail.live import load_model_config
    from knotrail.runner.run import ModelSpec, RunSpec, run

    paid = False
    model = ModelSpec(
        backend="scripted",
        scripted={
            "seed": args.rep,
            "p_wrong_row": args.p_wrong_row,
            "alarm_response": args.alarm_response,
        },
    )
    if args.live:
        cfg = load_model_config(args.model_config)
        h = HarnessConfig(**harness_of(args.config))
        worst = cfg.price.worst_case(h.max_prompt_tokens, h.max_completion_tokens)
        print(
            f"worst case for this run (token caps x assumed price): ${worst:.4f}; "
            f"ledger cap ${args.cap:.2f}; price verified: {cfg.price_verified}"
        )
        paid = _paid_ok(args)
        if not paid:
            sys.exit("add --i-understand-this-costs-money to make paid calls")
        model = ModelSpec(backend="live", live={"name": args.model_config, "cap_usd": args.cap})
    run_id = args.run_id or (
        f"{args.config}-{args.condition}-{args.structure}-d{args.depth}-f{args.family}-r{args.rep}"
        + ("-live" if paid else "")
    ).replace("+", "")
    spec = RunSpec(
        run_id=run_id,
        family_index=args.family,
        depth=args.depth,
        structure=args.structure,
        harness=harness_of(args.config),
        condition=args.condition,
        fault_type=args.fault_type,
        rep=args.rep,
        model=model,
    )
    score = run(spec, args.runs_dir, allow_paid=paid)
    _print(
        {
            k: score[k]
            for k in (
                "run_id",
                "label",
                "condition",
                "model_kind",
                "outcome",
                "decision_accuracy",
                "cell_accuracy",
                "llm_calls",
                "prompt_tokens",
                "completion_tokens",
                "cost_usd",
                "trace_hash",
            )
        }
    )
    print(f"trace: {Path(args.runs_dir) / (run_id + '.sqlite')}")


def cmd_resume(args: argparse.Namespace) -> None:
    from knotrail.runner.run import resume

    _print(resume(args.path, allow_paid=_paid_ok(args)))


def cmd_replay(args: argparse.Namespace) -> None:
    from knotrail.runner.run import ModelSpec, RunSpec, load_score, run
    from knotrail.store.events import EventStore

    with EventStore(args.path) as store:
        spec = RunSpec.model_validate(store.get_meta("spec"))
    spec = spec.model_copy(
        update={
            "run_id": spec.run_id + "-replay",
            "model": ModelSpec(backend="replay", replay_from=str(args.path)),
        }
    )
    new = run(spec, args.runs_dir)
    old = load_score(args.path) or {}
    keys = ("outcome", "decision_accuracy", "cell_accuracy", "llm_calls")
    _print(
        {
            "original": {k: old.get(k) for k in keys},
            "replay": {k: new[k] for k in keys},
            "identical_outcome": all(old.get(k) == new[k] for k in keys),
            "note": "replayed responses are regression evidence, not independent samples",
        }
    )


def cmd_bench(args: argparse.Namespace) -> None:
    from knotrail.runner.run import ModelSpec, RunSpec, run

    rows = []
    grid = itertools.product(
        args.configs,
        args.conditions,
        args.structures,
        args.depths,
        range(args.families),
        range(args.reps),
    )
    for label, cond, struct, depth, fam, rep in grid:
        rid = f"{label}-{cond}-{struct}-d{depth}-f{fam}-r{rep}".replace("+", "")
        spec = RunSpec(
            run_id=rid,
            family_index=fam,
            depth=depth,
            structure=struct,
            harness=harness_of(label),
            condition=cond,
            rep=rep,
            model=ModelSpec(
                scripted={
                    "seed": rep,
                    "p_wrong_row": args.p_wrong_row,
                    "alarm_response": args.alarm_response,
                }
            ),
        )
        s = run(spec, args.runs_dir)
        rows.append(
            {
                k: s.get(k)
                for k in (
                    "run_id",
                    "label",
                    "condition",
                    "structure",
                    "depth",
                    "outcome",
                    "decision_accuracy",
                    "cell_accuracy",
                    "llm_calls",
                    "prompt_tokens",
                    "rejections",
                    "faults_fired",
                    "controller_transitions",
                    "f_corrected",
                    "rho_rebuilt",
                )
            }
        )
        print(f"{rid}: {s['outcome']} decision_accuracy={s['decision_accuracy']:.2f}", flush=True)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    meta = {
        "kind": "SCRIPTED rule-based agent; not LLM results",
        "scripted": {"p_wrong_row": args.p_wrong_row, "alarm_response": args.alarm_response},
    }
    (out / "bench.json").write_text(
        json.dumps({"meta": meta, "runs": rows}, indent=2), encoding="utf-8"
    )
    print(f"wrote {out / 'bench.json'}")


def cmd_trace(args: argparse.Namespace) -> None:
    from knotrail.store.events import EventStore

    with EventStore(args.path) as store:
        if args.action == "verify":
            _print(
                {
                    "chain_ok": store.verify_chain(),
                    "events": store.length,
                    "content_hash": store.content_hash(),
                }
            )
        elif args.action == "export":
            store.export_jsonl(args.out)
            print(f"wrote {args.out}")
        else:
            events = store.all_events() if args.hidden else store.agent_events()
            for e in events[: args.limit]:
                data = json.dumps(e.data, default=str)
                print(f"{e.seq:5d} {e.channel:6s} {e.type:18s} {data[:160]}")


# --------------------------------------------------------------------------- research


def cmd_recovery(args: argparse.Namespace) -> None:
    from knotrail.recovery.experiments import run_all

    ref = Path("docs/research/hesaplamalar/results.json")
    run_all(args.out, quick=args.quick, reference=ref if ref.exists() else None)
    print((Path(args.out) / "recovery_summary.md").read_text(encoding="utf-8"))


def cmd_coverage(args: argparse.Namespace) -> None:
    from knotrail.eval.coverage import markdown, run

    ref = Path("docs/research/nihai_paket/sim/fault_catalog_results.json")
    res = run(tuple(range(args.universes)), reference=ref if ref.exists() else None)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "coverage.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    table = markdown(res)
    (out / "coverage_table.md").write_text(table, encoding="utf-8")
    print(table)


def _pilot_cfg(args: argparse.Namespace) -> Any:
    from knotrail.eval.pilot.runner import PilotConfig

    return PilotConfig(limit_items=args.items, seed=args.item_seed, protocol=args.protocol)


def cmd_pilot(args: argparse.Namespace) -> None:
    from knotrail.eval.pilot.analysis import analyse
    from knotrail.eval.pilot.runner import PilotRunner, items_for, prompt_budget_check
    from knotrail.eval.pilot.runner import worst_case_cost as wc
    from knotrail.live import load_model_config

    if args.action == "estimate":
        cfg = _pilot_cfg(args)
        mc = load_model_config(args.model_config)
        _print(
            {
                "cost": wc(cfg, mc.price),
                "price_verified": mc.price_verified,
                "prompts": prompt_budget_check(cfg),
            }
        )
        return
    if args.action == "analyse":
        _print(analyse(args.path))
        return
    if args.action == "power":
        from knotrail.eval.pilot.power import power_study

        res = power_study(reps=args.reps, cfg=_pilot_cfg(args))
        out = Path(args.out or "results/pilot_simulation")
        out.mkdir(parents=True, exist_ok=True)
        res["kind"] = "SIMULATION of the pilot pipeline; not evidence about any language model"
        (out / f"pilot_power_{res['config']['protocol']}.json").write_text(
            json.dumps(res, indent=2), encoding="utf-8"
        )
        _print(
            {k: {kk: v[kk] for kk in ("verdicts", "means")} for k, v in res["scenarios"].items()}
        )
        return
    cfg = _pilot_cfg(args)
    client: Any
    if args.action == "simulate":
        from knotrail.eval.pilot.simulate import SimParams, SimulatedPilotModel

        items = {i.item_id: (i, k) for i, k in items_for(cfg)}
        client = SimulatedPilotModel(items, SimParams(), seed=args.seed)
    else:  # live
        mc = load_model_config(args.model_config)
        est = wc(cfg, mc.price)
        print(
            f"pilot worst case: ${est['worst_case_usd']:.4f} for {est['total_calls']} calls "
            f"(assumed price, verified: {mc.price_verified}); ledger cap ${args.cap:.2f}"
        )
        if est["worst_case_usd"] > args.cap:
            sys.exit("worst case exceeds --cap; lower --items or raise the cap explicitly")
        if not prompt_budget_check(cfg)["within_caps"]:
            sys.exit("some prompt exceeds the protocol's token caps")
        if not _paid_ok(args):
            sys.exit("add --live --i-understand-this-costs-money to make paid calls")
        from knotrail.live import build_openrouter_client

        client = build_openrouter_client(
            {"name": args.model_config, "cap_usd": args.cap}, allow_paid=True
        )
    out = Path(args.out or f"runs/pilot/{args.action}.sqlite")
    out.parent.mkdir(parents=True, exist_ok=True)
    runner = PilotRunner(out, client, cfg)
    try:
        _print(runner.run())
    finally:
        runner.close()
    a = analyse(out)
    _print(
        {
            k: a[k]
            for k in (
                "evidence_label",
                "protocol",
                "wrong_anchors",
                "recurrence",
                "error_rate",
                "gate",
                "usage",
                "stopped",
            )
        }
    )


def cmd_live(args: argparse.Namespace) -> None:
    from knotrail.live import load_model_config, open_ledger

    mc = load_model_config(args.model_config)
    ledger = open_ledger()
    report: dict[str, Any] = {
        "model": mc.model,
        "provider_pin": list(mc.provider_slugs),
        "price_assumed": {
            "input_per_mtok": mc.price.input_per_mtok,
            "output_per_mtok": mc.price.output_per_mtok,
        },
        "price_verified": mc.price_verified,
        "OPENROUTER_API_KEY_set": bool(os.environ.get("OPENROUTER_API_KEY")),
        "KNOTRAIL_ALLOW_PAID": os.environ.get("KNOTRAIL_ALLOW_PAID", "no"),
        "ledger": ledger.summary(),
    }
    ledger.close()
    if args.fetch_metadata:  # free metadata request; no completion is made
        import httpx

        url = f"https://openrouter.ai/api/v1/models/{mc.model}/endpoints"
        r = httpx.get(url, timeout=30)
        r.raise_for_status()
        eps = r.json().get("data", {}).get("endpoints", [])
        report["endpoints"] = [
            {
                k: e.get(k)
                for k in ("provider_name", "tag", "pricing", "context_length", "quantization")
            }
            for e in eps
        ]
    _print(report)


def cmd_ui(args: argparse.Namespace) -> None:
    from knotrail.viz.server import serve

    serve(args.runs_dir, host=args.host, port=args.port, results_dir=args.results_dir)


# --------------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="knotrail", description=__doc__.splitlines()[0])
    p.add_argument("--version", action="version", version=f"knotrail {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def paid(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--live", action="store_true", help="use the real model (paid)")
        sp.add_argument("--i-understand-this-costs-money", action="store_true")
        sp.add_argument("--cap", type=float, default=1.0, help="hard USD cap for this command")
        sp.add_argument("--model-config", default="gpt-oss-120b-vertex")

    r = sub.add_parser("run", help="run one harness task (scripted agent unless --live)")
    r.add_argument("--config", choices=CONFIGS, default="D+V+K")
    r.add_argument("--condition", choices=(*CONDITIONS, "fault"), default="C0")
    r.add_argument("--fault-type", default="plausible_deviation")
    r.add_argument("--structure", choices=("deep", "flat"), default="deep")
    r.add_argument("--depth", type=int, choices=(3, 6), default=3)
    r.add_argument("--family", type=int, default=0)
    r.add_argument("--rep", type=int, default=0)
    r.add_argument("--p-wrong-row", type=float, default=0.0)
    r.add_argument("--alarm-response", choices=("rebuild", "patch"), default="rebuild")
    r.add_argument("--runs-dir", default="runs")
    r.add_argument("--run-id")
    paid(r)
    r.set_defaults(fn=cmd_run)

    rs = sub.add_parser("resume", help="continue an interrupted run from its event log")
    rs.add_argument("path")
    paid(rs)
    rs.set_defaults(fn=cmd_resume)

    rp = sub.add_parser("replay", help="re-run a recorded run from its recorded responses")
    rp.add_argument("path")
    rp.add_argument("--runs-dir", default="runs")
    rp.set_defaults(fn=cmd_replay)

    b = sub.add_parser("bench", help="scripted comparison grid (offline; not LLM results)")
    b.add_argument("--configs", nargs="+", choices=CONFIGS, default=["D", "D+V", "D+K", "D+V+K"])
    b.add_argument("--conditions", nargs="+", choices=CONDITIONS, default=list(CONDITIONS))
    b.add_argument("--structures", nargs="+", choices=("deep", "flat"), default=["deep", "flat"])
    b.add_argument("--depths", nargs="+", type=int, choices=(3, 6), default=[3, 6])
    b.add_argument("--families", type=int, default=2)
    b.add_argument("--reps", type=int, default=1)
    b.add_argument("--p-wrong-row", type=float, default=0.0)
    b.add_argument("--alarm-response", choices=("rebuild", "patch"), default="patch")
    b.add_argument("--runs-dir", default="runs/bench")
    b.add_argument("--out", default="results/scripted_bench")
    b.set_defaults(fn=cmd_bench)

    t = sub.add_parser("trace", help="inspect a run's event log")
    t.add_argument("action", choices=("show", "verify", "export"))
    t.add_argument("path")
    t.add_argument("--hidden", action="store_true", help="include the hidden (oracle) channel")
    t.add_argument("--limit", type=int, default=200)
    t.add_argument("--out", default="trace.jsonl")
    t.set_defaults(fn=cmd_trace)

    rc = sub.add_parser("recovery", help="offline recovery-policy experiments (exact models)")
    rc.add_argument("--out", default="results/recovery")
    rc.add_argument("--quick", action="store_true")
    rc.set_defaults(fn=cmd_recovery)

    cv = sub.add_parser("coverage", help="verifier coverage over the fault catalogue (offline)")
    cv.add_argument("--out", default="results/verifier_coverage")
    cv.add_argument("--universes", type=int, default=10)
    cv.set_defaults(fn=cmd_coverage)

    pl = sub.add_parser("pilot", help="recurrence pilot (pilot_protocol.json)")
    pl.add_argument("action", choices=("estimate", "simulate", "power", "run", "analyse"))
    pl.add_argument("path", nargs="?", help="pilot event store (analyse)")
    pl.add_argument("--items", type=int, help="limit to the first N items (smoke runs)")
    pl.add_argument(
        "--protocol",
        choices=("v1", "v2"),
        default="v2",
        help="v1: pilot_protocol.json; v2: pilot_protocol_v2.json (default)",
    )
    pl.add_argument("--seed", type=int, default=1, help="simulation seed")
    pl.add_argument(
        "--item-seed",
        type=int,
        default=20261214,
        help="item generation and order seed; use another seed for smoke runs (the protocol's "
        "test items use 20261214)",
    )
    pl.add_argument("--reps", type=int, default=20)
    pl.add_argument("--out", help="event store (simulate/run) or results folder (power)")
    paid(pl)
    pl.set_defaults(fn=cmd_pilot)

    lv = sub.add_parser("live", help="live-run readiness")
    lv.add_argument("action", choices=("preflight",))
    lv.add_argument("--model-config", default="gpt-oss-120b-vertex")
    lv.add_argument(
        "--fetch-metadata",
        action="store_true",
        help="free GET of the model's OpenRouter endpoints (network, no completion)",
    )
    lv.set_defaults(fn=cmd_live)

    ui = sub.add_parser("ui", help="KnotRail UI: overview, playground, executions, research")
    ui.add_argument("--runs-dir", default="runs")
    ui.add_argument("--results-dir", default="results")
    ui.add_argument("--host", default="127.0.0.1")
    ui.add_argument("--port", type=int, default=8765)
    ui.set_defaults(fn=cmd_ui)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
