"""A SIMULATED pilot model with known parameters, to validate the pipeline and the analysis.

This is not a language model and its outputs are not evidence about any language model. It
holds the answer keys (it plays the world, not the agent) and produces answers whose error
process is set by ``SimParams``: a per-item latent persistence mode, one attractor mistake per
item, branch-specific probabilities of staying wrong and of repeating the attractor, and a
verifier with per-item blindness and per-candidate verdict locking. Every response is tagged
``ResponseKind.SIMULATED``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

import numpy as np

from knotrail.eval.pilot.items import PilotKey
from knotrail.eval.pilot.signature import label
from knotrail.llm.base import LLMRequest, LLMResponse, ResponseKind, TokenUsage, estimate_messages
from knotrail.pilot.prompts import PilotItem, parse_answer


@dataclass(frozen=True)
class SimParams:
    pi: float = 0.35  # P(item is in the persistent mode)
    q: tuple[float, float] = (0.25, 0.85)  # P(anchor or fresh sample wrong | mode)
    stay: dict[str, tuple[float, float]] = field(
        default_factory=lambda: {"same": (0.25, 0.90), "diverse": (0.20, 0.35)}
    )  # P(still wrong | mode) after a generic rejection
    attractor: dict[str, float] = field(
        default_factory=lambda: {"anchor": 0.8, "fresh": 0.8, "same": 0.9, "diverse": 0.5}
    )  # P(a wrong answer repeats the item's attractor mistake)
    abstain: float = 0.02
    unparseable: float = 0.01
    blind: float = 0.25  # P(verifier blind on this item)
    r: tuple[float, float] = (0.95, 0.55)  # P(reject | wrong, verifier mode)
    f: tuple[float, float] = (0.08, 0.16)  # P(reject | correct, verifier mode)
    sigma: float = 0.5  # P(a candidate's verdict is locked across verifier queries)


def _u(*parts: object) -> float:
    h = hashlib.sha256("|".join(map(str, parts)).encode()).digest()
    return int.from_bytes(h[:8], "big") / 2.0**64


class SimulatedPilotModel:
    kind = ResponseKind.SIMULATED
    model_name = "simulated-pilot-v1"

    def __init__(
        self, items: dict[str, tuple[PilotItem, PilotKey]], params: SimParams, seed: int
    ) -> None:
        self.items = items
        self.p = params
        self.seed = seed

    def _mode(self, item_id: str) -> int:
        return int(_u(self.seed, "mode", item_id) < self.p.pi)

    def _answer(self, item: PilotItem, key: PilotKey, kind: str, rng: np.random.Generator) -> str:
        if kind == "correct":
            v, c = key.gold_value, key.gold_company
        else:
            v, c = self._wrong(item, key, kind == "attractor", rng)
        return json.dumps({"answer": round(v, 6), "company": c, "abstain": False})

    def _wrong(
        self, item: PilotItem, key: PilotKey, attractor: bool, rng: np.random.Generator
    ) -> tuple[float, str | None]:
        if key.gold_company is not None:  # pick another company, fixed if attractor
            others = sorted({t.company for t in item.tables} - {key.gold_company})
            i = (
                int(_u(self.seed, "attr", key.item_id) * len(others))
                if attractor
                else int(rng.integers(len(others)))
            )
            return key.gold_value * 0.9, others[i]
        assert key.gold_cell is not None
        t = item.tables[0]
        if attractor:
            kind = int(_u(self.seed, "attr", key.item_id) * 3)
            _, _, row, period = key.gold_cell
            if kind == 0:  # neighbouring row
                rows = list(t.rows)
                j = rows.index(row)
                other = rows[j + 1] if j + 1 < len(rows) else rows[j - 1]
                return t.value(other, period) * key.requested_scale, None
            if kind == 1:  # other period
                other_p = next(p for p in t.periods if p != period)
                return t.value(row, other_p) * key.requested_scale, None
            return t.value(row, period) * key.requested_scale * 1000.0, None  # unit slip
        rows = list(t.rows)
        r = rows[int(rng.integers(len(rows)))]
        return t.value(r, t.periods[int(rng.integers(len(t.periods)))]) * 1.37, None

    def complete(self, request: LLMRequest) -> LLMResponse:
        view = request.view or {}
        item_id, call_id = str(view["item_id"]), str(view["call_id"])
        item, key = self.items[item_id]
        rng = np.random.default_rng(int(_u(self.seed, "call", call_id) * 2**63))
        z = self._mode(item_id)
        p = self.p
        if request.purpose == "pilot_verifier":
            cand = request.messages[-1].content.rsplit("Proposed answer: ", 1)[-1]
            wrong = not label(item, key, parse_answer(cand)).correct
            v = int(_u(self.seed, "blind", item_id) < p.blind)
            rate = p.r[v] if wrong else p.f[v]
            if _u(self.seed, "lock", item_id, cand) < p.sigma:  # locked verdict for this candidate
                reject = _u(self.seed, "locked", item_id, cand) < rate
            else:
                reject = rng.random() < rate
            text = json.dumps({"verdict": "reject" if reject else "accept"})
        else:
            branch = str(view["branch"])
            x = rng.random()
            if x < p.unparseable:
                text = "I think the answer is in the table."
            elif x < p.unparseable + p.abstain:
                text = json.dumps({"answer": None, "company": None, "abstain": True})
            else:
                p_wrong = p.q[z] if branch in ("anchor", "fresh") else p.stay[branch][z]
                if rng.random() < p_wrong:
                    kind = "attractor" if rng.random() < p.attractor[branch] else "other"
                else:
                    kind = "correct"
                text = self._answer(item, key, kind, rng)
        prompt = estimate_messages(request.messages)
        return LLMResponse(
            text=text,
            kind=ResponseKind.SIMULATED,
            model=self.model_name,
            provider="simulation",
            usage=TokenUsage(prompt_tokens=prompt, completion_tokens=len(text) // 3),
        )
