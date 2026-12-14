"""Model-client protocol and request/response types.

Every response carries a ``kind`` so that scripted, simulated, replayed and live outputs can
never be confused downstream: analysis code refuses non-live data unless explicitly allowed.
"""

from __future__ import annotations

import hashlib
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from knotrail.store.events import canonical


class ResponseKind(StrEnum):
    SCRIPTED = "scripted"  # deterministic rule-based stand-in for an LLM (offline tests, demo)
    SIMULATED = "simulated"  # stochastic model with known parameters (pipeline validation)
    REPLAY = "replay"  # a recorded live response returned again for the identical request
    LIVE = "live"  # a fresh, paid call to a real model


class Message(BaseModel):
    model_config = ConfigDict(frozen=True)
    role: str
    content: str


class LLMRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    messages: tuple[Message, ...]
    purpose: str = "agent"  # agent | pilot_generator | pilot_verifier
    max_tokens: int = 1200
    temperature: float | None = None
    reasoning_effort: str | None = None
    json_mode: bool = True
    # Independent samples must never be served from any cache or replay store.
    independent: bool = True
    # Agent-visible structured view for scripted policies (never contains gold data).
    view: dict[str, Any] | None = Field(default=None, exclude=True)

    def fingerprint(self) -> str:
        body = {
            "messages": [m.model_dump() for m in self.messages],
            "purpose": self.purpose,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "reasoning_effort": self.reasoning_effort,
            "json_mode": self.json_mode,
        }
        return hashlib.sha256(canonical(body).encode()).hexdigest()


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0


class LLMResponse(BaseModel):
    text: str
    kind: ResponseKind
    model: str
    provider: str | None = None
    usage: TokenUsage = Field(default_factory=TokenUsage)
    cost_usd: float = 0.0
    finish_reason: str | None = None
    response_id: str | None = None
    latency_s: float | None = None


class LLMClient(Protocol):
    kind: ResponseKind
    model_name: str

    def complete(self, request: LLMRequest) -> LLMResponse: ...


class ProviderError(RuntimeError):
    """Infrastructure failure after retries (counted as an infra error, not an agent error)."""


def estimate_tokens(text: str) -> int:
    """Conservative token estimate (about 3.2 characters per token, rounded up).

    Used only to keep contexts inside the per-call budget. Live calls also log the provider's
    reported prompt tokens, so the estimate's error is measured rather than assumed.
    """
    return -(-len(text.encode("utf-8")) * 10 // 32)


def estimate_messages(messages: tuple[Message, ...] | list[Message]) -> int:
    return sum(estimate_tokens(m.content) + 4 for m in messages) + 2
