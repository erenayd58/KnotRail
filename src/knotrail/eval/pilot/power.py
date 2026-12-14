"""Operating characteristics of the pilot analysis on SIMULATED worlds with known parameters.

Answers: if the world behaved like this, which verdict would the frozen analysis return, and
how often? Every number here is about the analysis pipeline, not about any model.
"""

from __future__ import annotations

import tempfile
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import numpy as np

from knotrail.eval.pilot.analysis import analyse
from knotrail.eval.pilot.runner import PilotConfig, PilotRunner, items_for
from knotrail.eval.pilot.simulate import SimParams, SimulatedPilotModel

FLAT = {"anchor": 0.8, "fresh": 0.8, "same": 0.8, "diverse": 0.8}

SCENARIOS: dict[str, SimParams] = {
    # item-homogeneous errors, rejection feedback changes nothing: nothing should pass
    "null_homogeneous": SimParams(
        pi=0.0,
        q=(0.45, 0.45),
        stay={"same": (0.45, 0.45), "diverse": (0.45, 0.45)},
        attractor=FLAT,
    ),
    # hard items keep failing, but with scattered mistakes; diversification does not help
    "difficulty_scattered_errors": SimParams(
        stay={"same": (0.25, 0.85), "diverse": (0.25, 0.85)},
        attractor={"anchor": 0.1, "fresh": 0.1, "same": 0.1, "diverse": 0.1},
    ),
    # the defaults: persistent items with a systematic mistake; diversification helps
    "systematic_persistence": SimParams(),
    # no item-level persistence; showing the candidate makes the model copy it; D avoids it
    "anchoring_only": SimParams(
        pi=0.0,
        q=(0.45, 0.45),
        stay={"same": (0.9, 0.9), "diverse": (0.45, 0.45)},
        attractor={"anchor": 0.8, "fresh": 0.8, "same": 0.98, "diverse": 0.8},
    ),
    # persistence plus strong anchoring on the shown candidate
    "persistence_and_anchoring": SimParams(
        stay={"same": (0.6, 0.95), "diverse": (0.2, 0.35)},
        attractor={"anchor": 0.8, "fresh": 0.6, "same": 0.98, "diverse": 0.4},
    ),
}


def _summary(a: dict[str, Any]) -> dict[str, Any]:
    if a["protocol"] == "v1":
        return {"S-F": a["contrasts"]["S-F"]["mean"], "S-D": a["contrasts"]["S-D"]["mean"]}
    return {
        "persistence_E": a["persistence"]["estimate"],
        "anchoring_A": a["anchoring"]["mean"],
        "diversification_S-D": a["diversification"]["mean"],
        "recurrence_fresh": a["recurrence"]["fresh"],
        "concentration_fresh": a["persistence"]["semantic"]["concentration_fresh"],
    }


def power_study(
    reps: int = 20,
    cfg: PilotConfig | None = None,
    scenarios: dict[str, SimParams] | None = None,
    seed: int = 7,
) -> dict[str, Any]:
    cfg = cfg or PilotConfig()
    scenarios = scenarios or SCENARIOS
    items = {i.item_id: (i, k) for i, k in items_for(cfg)}
    out: dict[str, Any] = {"reps": reps, "config": asdict(cfg), "scenarios": {}}
    with tempfile.TemporaryDirectory() as tmp:
        for name, params in scenarios.items():
            verdicts: Counter[str] = Counter()
            stats: dict[str, list[float]] = {}
            wrong = []
            for r in range(reps):
                path = Path(tmp) / f"{name}-{r}.sqlite"
                model = SimulatedPilotModel(items, params, seed=seed * 1000 + r)
                runner = PilotRunner(path, model, replace(cfg))
                runner.run()
                runner.close()
                a = analyse(path)
                verdicts[a["gate"]["verdict"]] += 1
                for k, v in _summary(a).items():
                    if v is not None:
                        stats.setdefault(k, []).append(v)
                wrong.append(a["wrong_anchors"])
            out["scenarios"][name] = {
                "params": asdict(params),
                "verdicts": dict(verdicts),
                "means": {k: float(np.mean(v)) for k, v in stats.items()},
                "mean_wrong_anchors": float(np.mean(wrong)),
            }
    return out
