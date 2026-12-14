"""Recovery Playground back end: real runs and exact computations started from the UI.

* ``run_batch``: one task, one injected fault, several harness configurations. Every run is a
  normal SCRIPTED run (a deterministic rule-based agent stands in for the LLM; no network, no
  cost) written to ``<runs>/playground/<batch>/`` with a ``batch.json`` describing the request.
* ``replay_run``: re-runs a recorded harness run from its own recorded responses (REPLAY).
* ``policy_lab`` (in ``knotrail.recovery.explain``): exact recovery-policy computations.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from knotrail.viz.data import safe_path

LOCK = threading.Lock()
MAX_FAMILY = 9
SCORE_KEYS = (
    "outcome",
    "decision_accuracy",
    "cell_accuracy",
    "llm_calls",
    "prompt_tokens",
    "rejections",
    "faults_fired",
    "controller_transitions",
    "invalidation",
    "f_corrected",
    "rho_rebuilt",
    "unavailable",
    "finish_reason",
    "cost_usd",
)


def _slug(label: str) -> str:
    return label.replace("+", "")


def batch_settings(body: dict[str, Any]) -> dict[str, Any]:
    from knotrail.cli import CONDITIONS, CONFIGS
    from knotrail.faults.catalog import FaultType

    configs = body.get("configs", ["D", "D+V+K"])
    if not isinstance(configs, list) or not configs or len(configs) > len(CONFIGS):
        raise ValueError("choose between one and six configurations")
    configs = [str(c) for c in configs]
    if any(c not in CONFIGS for c in configs) or len(set(configs)) != len(configs):
        raise ValueError(f"configurations must be distinct values of {CONFIGS}")
    cond = str(body.get("condition", "C1"))
    if cond not in (*CONDITIONS, "fault"):
        raise ValueError("unknown condition")
    depth = int(body.get("depth", 6))
    structure = str(body.get("structure", "deep"))
    if depth not in (3, 6) or structure not in ("deep", "flat"):
        raise ValueError("depth must be 3 or 6, structure deep or flat")
    family = int(body.get("family", 0))
    rep = int(body.get("rep", 0))
    if not 0 <= family <= MAX_FAMILY or not 0 <= rep <= 50:
        raise ValueError(f"family must be 0-{MAX_FAMILY} and repetition 0-50")
    fault = FaultType(str(body.get("fault_type", "plausible_deviation"))).value
    p_wrong = float(body.get("p_wrong_row", 0.0))
    if not 0.0 <= p_wrong <= 0.5:
        raise ValueError("wrong-row rate must lie in [0, 0.5]")
    return {
        "configs": configs,
        "condition": cond,
        "fault_type": fault,
        "structure": structure,
        "depth": depth,
        "family": family,
        "rep": rep,
        "p_wrong_row": p_wrong,
        "alarm_response": "patch" if body.get("alarm_response", "patch") == "patch" else "rebuild",
    }


def run_batch(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    from knotrail.cli import harness_of
    from knotrail.faults.catalog import FaultType
    from knotrail.runner.run import ModelSpec, RunSpec, run

    s = batch_settings(body)
    batch = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
    out_dir = root / "playground" / batch
    results = []
    with LOCK:
        for label in s["configs"]:
            spec = RunSpec(
                run_id=f"pg-{batch}-{_slug(label)}",
                family_index=s["family"],
                depth=s["depth"],
                structure=s["structure"],
                harness=harness_of(label),
                condition=s["condition"],
                fault_type=FaultType(s["fault_type"]),
                rep=s["rep"],
                model=ModelSpec(
                    scripted={
                        "seed": s["rep"],
                        "p_wrong_row": s["p_wrong_row"],
                        "alarm_response": s["alarm_response"],
                    }
                ),
            )
            t0 = time.perf_counter()
            try:
                score = run(spec, out_dir)
            except LookupError as exc:  # e.g. no single-cell fault flips this family's selection
                raise ValueError(str(exc)) from exc
            results.append(
                {
                    "config": label,
                    "path": f"playground/{batch}/{spec.run_id}.sqlite",
                    "seconds": time.perf_counter() - t0,
                    "score": {k: score.get(k) for k in SCORE_KEYS},
                }
            )
        record = {
            "batch": batch,
            "created": time.time(),
            "kind": "scripted",
            "settings": s,
            "runs": results,
        }
        (out_dir / "batch.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


def list_batches(root: Path, limit: int = 20) -> list[dict[str, Any]]:
    out = []
    for p in sorted((root / "playground").glob("*/batch.json"), reverse=True)[:limit]:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def replay_run(root: Path, rel: str) -> dict[str, Any]:
    """Re-run a finished harness run from its recorded responses and compare the outcome."""
    from knotrail.runner.run import ModelSpec, RunSpec, load_score, run
    from knotrail.store.events import EventStore

    src = safe_path(root, rel)
    if not src.is_file():
        raise FileNotFoundError(rel)
    with EventStore(src) as store:
        raw = store.get_meta("spec")
        if not raw:
            raise ValueError("only harness runs can be replayed")
        spec = RunSpec.model_validate(raw)
    # the replay client never calls a model: every response comes from the recorded log
    run_id = f"{spec.run_id}-replay-{secrets.token_hex(2)}"
    spec = spec.model_copy(
        update={"run_id": run_id, "model": ModelSpec(backend="replay", replay_from=str(src))}
    )
    with LOCK:
        new = run(spec, root / "replay")
    old = load_score(src) or {}
    keys = ("outcome", "decision_accuracy", "cell_accuracy", "llm_calls")
    return {
        "path": f"replay/{run_id}.sqlite",
        "original": {k: old.get(k) for k in keys},
        "replay": {k: new.get(k) for k in keys},
        "identical": all(old.get(k) == new.get(k) for k in keys),
        "note": "Replayed responses are regression evidence, not independent samples.",
    }
