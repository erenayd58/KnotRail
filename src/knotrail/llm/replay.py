"""Replay of recorded responses for deterministic regression tests.

A replayed response is valid only for the identical request (same fingerprint) at the same
position in the same run. Replay cannot invent responses for histories that never happened,
and replayed runs are labelled ``replay``: they are regression evidence, not independent
experimental samples.
"""

from __future__ import annotations

from knotrail.llm.base import LLMRequest, LLMResponse, ResponseKind, TokenUsage
from knotrail.store.events import EventStore


class ReplayMismatch(RuntimeError):
    pass


class ReplayClient:
    kind = ResponseKind.REPLAY

    def __init__(self, recorded: EventStore) -> None:
        self._calls = [e.data for e in recorded.agent_events() if e.type == "llm_call"]
        self._i = 0
        self.model_name = self._calls[0]["model"] if self._calls else "replay"

    def complete(self, request: LLMRequest) -> LLMResponse:
        if self._i >= len(self._calls):
            raise ReplayMismatch("the replayed run asks for more calls than were recorded")
        rec = self._calls[self._i]
        if rec["request_hash"] != request.fingerprint():
            raise ReplayMismatch(
                f"request {self._i} differs from the recorded request; "
                "replay is only valid for identical requests"
            )
        self._i += 1
        return LLMResponse(
            text=rec["response_text"],
            kind=ResponseKind.REPLAY,
            model=rec["model"],
            provider=rec.get("provider"),
            usage=TokenUsage(**rec["usage"]),
            cost_usd=0.0,
        )
