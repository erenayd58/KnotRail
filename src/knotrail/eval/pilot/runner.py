"""Pilot runner: anchors, oracle-gated branches, verifier queries; resumable, append-only.

Every model call is an independent request (``independent=True``): nothing is served from a
cache or a replay store. Calls are executed in a seeded shuffled order. The runner holds the
answer keys (it is on the oracle side), but requests are built only by
``knotrail.pilot.prompts`` from public items and earlier model outputs.

Events (one SQLite event store per pilot run):
  agent channel  pilot_started, pilot_call, pilot_call_failed, pilot_finished
  hidden channel pilot_keys, pilot_label, pilot_branch_plan
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from knotrail.eval.pilot.items import PilotKey, generate_items
from knotrail.eval.pilot.signature import SIGNATURE_VERSION, label
from knotrail.llm.base import LLMClient, LLMRequest, ProviderError, estimate_messages
from knotrail.llm.ledger import BudgetExceeded, Price
from knotrail.pilot.prompts import (
    BRANCHES,
    PROMPT_VERSION,
    Branch,
    PilotItem,
    generator_request,
    parse_answer,
    verifier_request,
)
from knotrail.store.events import EventStore, NewEvent

PROTOCOL_IDS = {
    "v1": "knotrail-pilot-2026-12-14",  # docs/research/hesaplamalar/pilot_protocol.json
    "v2": "knotrail-pilot-v2-2026-12-14",  # docs/research/pilot_protocol_v2.json
}


@dataclass(frozen=True)
class PilotConfig:
    seed: int = 20261214
    per_stratum: int = 40
    samples_per_branch: int = 4
    verifier_queries: int = 2
    gen_prompt_cap: int = 3500
    gen_completion_cap: int = 1200
    ver_prompt_cap: int = 2500
    ver_completion_cap: int = 600
    infra_retry_share: float = 0.10  # protocol: 468 retry calls on 4680 planned
    limit_items: int | None = None  # take the first N items of the shuffled order (smoke runs)
    # v1: fresh/same/diverse only after a wrong anchor.
    # v2: anchor + `fresh_per_item` independent fresh samples for EVERY item (difficulty and
    #     error persistence), then same/diverse after a wrong anchor.
    protocol: str = "v2"
    fresh_per_item: int = 4

    def branches_after_wrong_anchor(self) -> tuple[Branch, ...]:
        return BRANCHES if self.protocol == "v1" else ("same", "diverse")


def items_for(cfg: PilotConfig) -> list[tuple[PilotItem, PilotKey]]:
    items = generate_items(cfg.seed, cfg.per_stratum)
    order = np.random.default_rng([cfg.seed, 2]).permutation(len(items))
    chosen = [items[i] for i in order]
    return chosen[: cfg.limit_items] if cfg.limit_items else chosen


# --------------------------------------------------------------------------- cost


def worst_case_cost(cfg: PilotConfig, price: Price, n_items: int | None = None) -> dict[str, Any]:
    """Protocol worst case: every anchor wrong, every call at its token caps."""
    n = n_items if n_items is not None else (cfg.limit_items or 3 * cfg.per_stratum)
    unconditional = 0 if cfg.protocol == "v1" else cfg.fresh_per_item
    gen = n * (1 + unconditional + len(cfg.branches_after_wrong_anchor()) * cfg.samples_per_branch)
    ver = gen * cfg.verifier_queries
    retries = round((gen + ver) * cfg.infra_retry_share)
    g = price.worst_case(cfg.gen_prompt_cap, cfg.gen_completion_cap)
    v = price.worst_case(cfg.ver_prompt_cap, cfg.ver_completion_cap)
    return {
        "items": n,
        "generator_calls": gen,
        "verifier_calls": ver,
        "retry_calls": retries,
        "total_calls": gen + ver + retries,
        "worst_case_usd": gen * g + ver * v + retries * g,
        "price": asdict(price),
        "protocol": cfg.protocol,
        "note": "price per token is an unverified assumption unless configs/models.yaml says "
        "price_verified: true; reasoning tokens are billed as completion tokens",
    }


def prompt_budget_check(cfg: PilotConfig) -> dict[str, Any]:
    """Largest estimated prompt per call type, with a 300-character failed candidate."""
    cand = '{"answer": 1234567.0, "company": null, "abstain": false}' + " " * 245
    worst: dict[str, int] = {}
    for item, _ in items_for(cfg):
        reqs: dict[str, LLMRequest] = {
            "anchor": generator_request(item, "anchor"),
            "same": generator_request(item, "same", failed_candidate=cand),
            "diverse": generator_request(item, "diverse", failed_candidate=cand),
            "verifier": verifier_request(item, cand),
        }
        for k, r in reqs.items():
            worst[k] = max(worst.get(k, 0), estimate_messages(r.messages))
    caps = {
        "anchor": cfg.gen_prompt_cap,
        "same": cfg.gen_prompt_cap,
        "diverse": cfg.gen_prompt_cap,
        "verifier": cfg.ver_prompt_cap,
    }
    return {
        "max_estimated_prompt_tokens": worst,
        "caps": caps,
        "within_caps": all(worst[k] <= caps[k] for k in worst),
    }


# --------------------------------------------------------------------------- run


class PilotRunner:
    def __init__(
        self,
        store_path: str | Path,
        client: LLMClient,
        cfg: PilotConfig,
        *,
        on_call: Callable[[str], None] | None = None,
    ) -> None:
        self.store = EventStore(store_path)
        self.client = client
        self.cfg = cfg
        self.on_call = on_call
        self.items = {i.item_id: (i, k) for i, k in items_for(cfg)}
        self.done: dict[str, dict[str, Any]] = {}
        self.stopped: str | None = None
        for ev in self.store.all_events():
            if ev.type in ("pilot_call", "pilot_call_failed"):
                self.done[ev.data["call_id"]] = ev.data

    # -- one call -----------------------------------------------------------------

    def _call(
        self, call_id: str, request: LLMRequest, meta: dict[str, Any]
    ) -> dict[str, Any] | None:
        if call_id in self.done:
            d = self.done[call_id]
            return d if "text" in d else None
        if self.stopped:
            return None
        req = request.model_copy(update={"view": {**(request.view or {}), "call_id": call_id}})
        if self.on_call:
            self.on_call(call_id)
        base = {
            "call_id": call_id,
            **meta,
            "fingerprint": req.fingerprint(),
            "purpose": req.purpose,
            "independent": req.independent,
        }
        try:
            resp = self.client.complete(req)
        except ProviderError as exc:
            data = {**base, "error": f"{type(exc).__name__}: {exc}"}
            self.store.append([NewEvent("pilot_call_failed", data)])
            self.done[call_id] = data
            return None
        except BudgetExceeded as exc:  # hard cap reached: stop before sending anything else
            self.stopped = "budget"
            self.store.append([NewEvent("pilot_stopped", {"reason": str(exc), "at": call_id})])
            return None
        data = {
            **base,
            "text": resp.text,
            "kind": resp.kind.value,
            "model": resp.model,
            "provider": resp.provider,
            "usage": resp.usage.model_dump(),
            "cost_usd": resp.cost_usd,
            "finish_reason": resp.finish_reason,
            "response_id": resp.response_id,
        }
        events = [NewEvent("pilot_call", data)]
        item, key = self.items[meta["item_id"]]
        if meta["role"] == "generator":
            lab = label(item, key, parse_answer(resp.text))
            events.append(
                NewEvent("pilot_label", {"call_id": call_id, **lab.model_dump()}, channel="hidden")
            )
        self.store.append(events)  # the response and its label are durable together
        self.done[call_id] = data
        return data

    def _candidate(self, item: PilotItem, cid: str, req: LLMRequest, meta: dict[str, Any]) -> None:
        out = self._call(cid, req, {**meta, "role": "generator"})
        if out is None:
            return
        for j in range(self.cfg.verifier_queries):
            vreq = verifier_request(item, out["text"], max_tokens=self.cfg.ver_completion_cap)
            self._call(
                f"{cid}/v{j}", vreq, {**meta, "role": "verifier", "query": j, "candidate_call": cid}
            )

    # -- phases -------------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        if self.store.length == 0:
            self.store.append(
                [
                    NewEvent(
                        "pilot_started",
                        {
                            "protocol": PROTOCOL_IDS[self.cfg.protocol],
                            "prompt_version": PROMPT_VERSION,
                            "signature_version": SIGNATURE_VERSION,
                            "config": asdict(self.cfg),
                            "backend_kind": self.client.kind.value,
                            "model": self.client.model_name,
                            "items": list(self.items),
                        },
                    ),
                    NewEvent(
                        "pilot_keys",
                        {k: key.model_dump() for k, (_, key) in self.items.items()},
                        channel="hidden",
                    ),
                ]
            )
        else:
            started = self.store.all_events()[0].data
            if started["backend_kind"] != self.client.kind.value:
                raise ValueError("resume with a different backend kind is not allowed")
        cap = self.cfg.gen_completion_cap
        # phase A: anchors (v1), or anchors plus unconditional fresh samples (v2), shuffled
        k_a = 0 if self.cfg.protocol == "v1" else self.cfg.fresh_per_item
        phase_a = [(i, "anchor", 0) for i in self.items] + [
            (i, "fresh", s) for i in self.items for s in range(k_a)
        ]
        order_a = (
            range(len(phase_a))
            if self.cfg.protocol == "v1"
            else np.random.default_rng([self.cfg.seed, 4]).permutation(len(phase_a))
        )
        for j in order_a:
            item_id, branch, s = phase_a[j]
            item, _ = self.items[item_id]
            self._candidate(
                item,
                f"{item_id}/{branch}/{s}",
                generator_request(item, "anchor", max_tokens=cap),
                {"item_id": item_id, "branch": branch, "sample": s},
            )
        if self.stopped:  # never fix the branch plan on an incomplete phase A
            return {"calls": len(self.done), "eligible": None, "stopped": self.stopped}
        labels = {
            e.data["call_id"]: e.data for e in self.store.hidden_events() if e.type == "pilot_label"
        }
        eligible = [
            i
            for i in self.items
            if labels.get(f"{i}/anchor/0", {}).get("signature")
            not in (None, "correct", "abstain", "unparseable")
        ]
        if not any(e.type == "pilot_branch_plan" for e in self.store.hidden_events()):
            self.store.append(
                [NewEvent("pilot_branch_plan", {"eligible": eligible}, channel="hidden")]
            )
        jobs = [
            (i, b, s)
            for i in eligible
            for b in self.cfg.branches_after_wrong_anchor()
            for s in range(self.cfg.samples_per_branch)
        ]
        order = np.random.default_rng([self.cfg.seed, 3]).permutation(len(jobs))
        for j in order:
            item_id, branch, s = jobs[j]
            item, _ = self.items[item_id]
            anchor = self.done[f"{item_id}/anchor/0"]["text"]
            b: Branch = branch
            req = generator_request(
                item, b, failed_candidate=None if b == "fresh" else anchor, max_tokens=cap
            )
            self._candidate(
                item, f"{item_id}/{b}/{s}", req, {"item_id": item_id, "branch": b, "sample": s}
            )
        if self.stopped:
            return {"calls": len(self.done), "eligible": len(eligible), "stopped": self.stopped}
        if not any(e.type == "pilot_finished" for e in self.store.agent_events()):
            self.store.append([NewEvent("pilot_finished", {"calls": len(self.done)})])
        return {"calls": len(self.done), "eligible": len(eligible)}

    def close(self) -> None:
        self.store.close()
