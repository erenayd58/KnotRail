"""OpenRouter client and spending ledger, exercised offline through httpx.MockTransport.

No test here reaches the network (pytest-socket blocks it). These tests show that the payload
pins the provider, that gates and caps hold, and that responses are parsed; they say nothing
about the real API's behaviour, prices or the served provider.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest

from knotrail.llm.base import LLMRequest, Message, ProviderError
from knotrail.llm.ledger import BudgetExceeded, Ledger, Price
from knotrail.llm.openrouter import (
    OpenRouterClient,
    OpenRouterConfig,
    PaidCallsDisabled,
    ProviderMismatch,
    unwrap_envelope,
)

REQ = LLMRequest(messages=(Message(role="user", content="hello"),), max_tokens=100)


def ok_body(provider: str = "Google Vertex", cost: float | None = 0.00001) -> dict[str, Any]:
    usage: dict[str, Any] = {
        "prompt_tokens": 10,
        "completion_tokens": 20,
        "completion_tokens_details": {"reasoning_tokens": 15},
    }
    if cost is not None:
        usage["cost"] = cost
    return {
        "id": "gen-1",
        "model": "openai/gpt-oss-120b",
        "provider": provider,
        "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
        "usage": usage,
    }


def make(
    tmp_path: Path, handler: Any, cap: float = 1.0, monkeypatch: Any = None
) -> OpenRouterClient:
    monkeypatch.setenv("KNOTRAIL_ALLOW_PAID", "yes")
    return OpenRouterClient(
        OpenRouterConfig(),
        Ledger(tmp_path / "l.sqlite", cap),
        allow_paid=True,
        api_key="test-key",
        transport=httpx.MockTransport(handler),
        sleep=lambda s: None,
    )


def test_gates_refuse_without_both_switches(tmp_path: Path, monkeypatch: Any) -> None:
    led = Ledger(tmp_path / "l.sqlite", 1.0)
    monkeypatch.delenv("KNOTRAIL_ALLOW_PAID", raising=False)
    with pytest.raises(PaidCallsDisabled):
        OpenRouterClient(OpenRouterConfig(), led, allow_paid=True, api_key="k")
    monkeypatch.setenv("KNOTRAIL_ALLOW_PAID", "yes")
    with pytest.raises(PaidCallsDisabled):
        OpenRouterClient(OpenRouterConfig(), led, allow_paid=False, api_key="k")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(PaidCallsDisabled):
        OpenRouterClient(OpenRouterConfig(), led, allow_paid=True)


def test_payload_pins_provider_and_disables_fallbacks(tmp_path: Path, monkeypatch: Any) -> None:
    seen: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        return httpx.Response(200, json=ok_body())

    c = make(tmp_path, handler, monkeypatch=monkeypatch)
    resp = c.complete(REQ)
    body = seen[0]
    assert body["provider"] == {
        "only": ["google-vertex"],
        "allow_fallbacks": False,
        "require_parameters": True,
    }
    assert body["usage"] == {"include": True}
    assert body["max_tokens"] == 100 and body["response_format"] == {"type": "json_object"}
    assert resp.kind.value == "live" and resp.usage.reasoning_tokens == 15
    assert resp.cost_usd == pytest.approx(0.00001)
    assert c.ledger.summary()["settled_calls"] == 1


def test_wrong_served_provider_is_an_error(tmp_path: Path, monkeypatch: Any) -> None:
    c = make(
        tmp_path,
        lambda r: httpx.Response(200, json=ok_body(provider="SomeOther")),
        monkeypatch=monkeypatch,
    )
    with pytest.raises(ProviderMismatch):
        c.complete(REQ)


def test_retries_keep_unknown_reservations(tmp_path: Path, monkeypatch: Any) -> None:
    calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return (
            httpx.Response(503, text="busy")
            if calls["n"] < 3
            else httpx.Response(200, json=ok_body())
        )

    c = make(tmp_path, handler, monkeypatch=monkeypatch)
    c.complete(REQ)
    s = c.ledger.summary()
    assert calls["n"] == 3 and s["unknown_calls"] == 2 and s["settled_calls"] == 1
    # failed attempts may have been billed: their worst-case reservations are never released
    assert s["committed_usd"] > 0


def test_persistent_failure_raises_provider_error(tmp_path: Path, monkeypatch: Any) -> None:
    c = make(tmp_path, lambda r: httpx.Response(500, text="down"), monkeypatch=monkeypatch)
    with pytest.raises(ProviderError):
        c.complete(REQ)


def test_cap_blocks_before_the_request_is_sent(tmp_path: Path, monkeypatch: Any) -> None:
    sent = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        sent["n"] += 1
        return httpx.Response(200, json=ok_body())

    c = make(tmp_path, handler, cap=1e-9, monkeypatch=monkeypatch)
    with pytest.raises(BudgetExceeded):
        c.complete(REQ)
    assert sent["n"] == 0


def test_ledger_is_safe_under_concurrent_reservations(tmp_path: Path) -> None:
    path = tmp_path / "l.sqlite"
    Ledger(path, 1.0).close()
    granted, refused = [], []

    def worker() -> None:
        led = Ledger(path, 1.0)
        for _ in range(20):
            try:
                granted.append(led.reserve(0.01, "t"))
            except BudgetExceeded:
                refused.append(1)
        led.close()

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(granted) == 100 and len(refused) == 60
    assert Ledger(path, 1.0).committed() == pytest.approx(1.0)


def test_price_arithmetic() -> None:
    p = Price(0.09, 0.36)
    assert p.worst_case(3500, 1200) == pytest.approx(0.000747)
    assert p.cost(1_000_000, 0) == pytest.approx(0.09)


def test_final_envelope_from_the_pinned_endpoint_is_unwrapped() -> None:
    answer = '{"answer": 5, "company": null, "abstain": false}'
    assert unwrap_envelope(json.dumps({"final": answer})) == answer
    assert unwrap_envelope(json.dumps({"final": {"verdict": "accept"}})) == '{"verdict": "accept"}'
    named = json.dumps({"name": "final", "content": answer})
    assert unwrap_envelope(named) == answer
    for text in (answer, "no json", '{"final": "x", "other": 1}', '{"final": 3}'):
        assert unwrap_envelope(text) == text
