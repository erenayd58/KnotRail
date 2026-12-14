"""OpenRouter client with provider pinning, served-provider checks and hard spending caps.

Paid calls require *both* ``KNOTRAIL_ALLOW_PAID=yes`` in the environment and an explicit
``allow_paid=True`` from the caller (the CLI sets it only with
``--live --i-understand-this-costs-money``). There is no response cache: every call is a fresh
sample, as the pilot protocol requires for independent repetitions.

Its tests use ``httpx.MockTransport``. It has been run against the real API once, in a two-item
integration check of the pilot (30 calls); the harness loop has not been run live.
"""

from __future__ import annotations

import json
import os
import random
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from knotrail.llm.base import (
    LLMRequest,
    LLMResponse,
    ProviderError,
    ResponseKind,
    TokenUsage,
    estimate_messages,
)
from knotrail.llm.ledger import Ledger, Price

API_URL = "https://openrouter.ai/api/v1/chat/completions"


class PaidCallsDisabled(RuntimeError):
    pass


class ProviderMismatch(ProviderError):
    """The response was served by a provider other than the pinned one."""


@dataclass
class OpenRouterConfig:
    model: str = "openai/gpt-oss-120b"
    provider_slugs: tuple[str, ...] = ("google-vertex",)
    accepted_provider_names: tuple[str, ...] = ("google-vertex", "google vertex", "google")
    price: Price = field(default_factory=lambda: Price(0.09, 0.36))
    price_verified: bool = False
    temperature: float | None = 1.0
    reasoning_effort: str | None = "low"
    max_retries: int = 2
    timeout_s: float = 120.0
    prompt_safety_factor: float = 1.25  # applied to the local prompt-token estimate


def unwrap_envelope(text: str) -> str:
    """Remove the ``final`` wrapper the pinned endpoint sometimes puts around a reply.

    Two shapes: ``{"final": <reply>}`` and ``{"name": "final", "content": <reply>}``.

    Seen with ``response_format: json_object`` in the live integration check of 2026-12-14
    (results/live/smoke_pilot_2026-12-14.json). Anything else, including garbled replies, is
    returned unchanged.
    """
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return text
    if not isinstance(obj, dict):
        return text
    if set(obj) == {"final"}:
        inner = obj["final"]
    elif set(obj) == {"name", "content"} and obj["name"] == "final":
        inner = obj["content"]
    else:
        return text
    if isinstance(inner, str):
        return inner
    return json.dumps(inner) if isinstance(inner, dict) else text


class OpenRouterClient:
    kind = ResponseKind.LIVE

    def __init__(
        self,
        config: OpenRouterConfig,
        ledger: Ledger,
        *,
        allow_paid: bool,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Any = time.sleep,
    ) -> None:
        if not allow_paid or os.environ.get("KNOTRAIL_ALLOW_PAID") != "yes":
            raise PaidCallsDisabled(
                "Paid calls are disabled. Set KNOTRAIL_ALLOW_PAID=yes and pass "
                "--live --i-understand-this-costs-money to enable them."
            )
        key = api_key or os.environ.get("OPENROUTER_API_KEY")
        if not key:
            raise PaidCallsDisabled("OPENROUTER_API_KEY is not set")
        self.config = config
        self.model_name = config.model
        self.ledger = ledger
        self._sleep = sleep
        self._http = httpx.Client(
            transport=transport,
            timeout=config.timeout_s,
            headers={
                "Authorization": f"Bearer {key}",
                "X-Title": "KnotRail research harness",
            },
        )

    def payload(self, request: LLMRequest) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": [m.model_dump() for m in request.messages],
            "max_tokens": request.max_tokens,
            "provider": {
                "only": list(self.config.provider_slugs),
                "allow_fallbacks": False,
                "require_parameters": True,
            },
            "usage": {"include": True},
        }
        temperature = (
            request.temperature if request.temperature is not None else self.config.temperature
        )
        if temperature is not None:
            body["temperature"] = temperature
        effort = request.reasoning_effort or self.config.reasoning_effort
        if effort:
            body["reasoning"] = {"effort": effort}
        if request.json_mode:
            body["response_format"] = {"type": "json_object"}
        return body

    def worst_case_cost(self, request: LLMRequest) -> float:
        prompt = int(estimate_messages(request.messages) * self.config.prompt_safety_factor) + 64
        return self.config.price.worst_case(prompt, request.max_tokens)

    def complete(self, request: LLMRequest) -> LLMResponse:
        body = self.payload(request)
        last_error: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            reservation = self.ledger.reserve(self.worst_case_cost(request), request.purpose)
            started = time.monotonic()
            try:
                resp = self._http.post(API_URL, json=body)
            except httpx.HTTPError as exc:  # network failure: possibly billed, keep reservation
                self.ledger.settle(reservation, None)
                last_error = exc
                self._backoff(attempt)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                self.ledger.settle(reservation, None)
                last_error = ProviderError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                self._backoff(attempt)
                continue
            if resp.status_code != 200:
                self.ledger.settle(reservation, None)
                raise ProviderError(f"HTTP {resp.status_code}: {resp.text[:500]}")
            data = resp.json()
            parsed = self.parse(data, latency=time.monotonic() - started)
            self.ledger.settle(
                reservation, parsed.cost_usd if "cost" in data.get("usage", {}) else None
            )
            self._check_provider(parsed)
            return parsed
        raise ProviderError(f"gave up after {self.config.max_retries + 1} attempts: {last_error}")

    def parse(self, data: dict[str, Any], latency: float | None = None) -> LLMResponse:
        if "error" in data:
            raise ProviderError(str(data["error"]))
        choice = data["choices"][0]
        usage = data.get("usage", {})
        details = usage.get("completion_tokens_details") or {}
        tok = TokenUsage(
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            reasoning_tokens=int(details.get("reasoning_tokens", 0) or 0),
        )
        billed = usage.get("cost")
        cost = (
            float(billed)
            if billed is not None
            else self.config.price.cost(tok.prompt_tokens, tok.completion_tokens)
        )
        return LLMResponse(
            text=unwrap_envelope(choice["message"].get("content") or ""),
            kind=ResponseKind.LIVE,
            model=data.get("model", self.config.model),
            provider=data.get("provider"),
            usage=tok,
            cost_usd=cost,
            finish_reason=choice.get("finish_reason"),
            response_id=data.get("id"),
            latency_s=latency,
        )

    def _check_provider(self, response: LLMResponse) -> None:
        served = (response.provider or "").strip().lower()
        if served not in self.config.accepted_provider_names:
            raise ProviderMismatch(
                f"served by {response.provider!r}, pinned {self.config.provider_slugs}"
            )

    def _backoff(self, attempt: int) -> None:
        self._sleep(min(30.0, 2.0**attempt + random.random()))

    def close(self) -> None:
        self._http.close()
