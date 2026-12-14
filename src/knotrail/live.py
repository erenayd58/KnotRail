"""Construction of live (paid) model clients from ``configs/models.yaml``.

Paid calls need three things: ``KNOTRAIL_ALLOW_PAID=yes``, ``OPENROUTER_API_KEY`` and an explicit
``allow_paid=True`` from the CLI flags. The ledger caps reservations at the value passed by the
caller (the CLI passes ``--cap``), counted over everything recorded in the same ledger file.
``KNOTRAIL_GLOBAL_CAP_USD`` applies only when no cap is passed.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

from knotrail.llm.ledger import Ledger, Price
from knotrail.llm.openrouter import OpenRouterClient, OpenRouterConfig

DEFAULT_MODELS = Path(__file__).resolve().parents[2] / "configs" / "models.yaml"


def load_model_config(
    name: str = "gpt-oss-120b-vertex", path: str | Path | None = None
) -> OpenRouterConfig:
    data = yaml.safe_load(Path(path or DEFAULT_MODELS).read_text(encoding="utf-8"))[name]
    price = Price(**data.pop("price"))
    return OpenRouterConfig(
        price=price,
        provider_slugs=tuple(data.pop("provider_slugs")),
        accepted_provider_names=tuple(data.pop("accepted_provider_names")),
        **data,
    )


def open_ledger(cap_usd: float | None = None) -> Ledger:
    cap = (
        cap_usd if cap_usd is not None else float(os.environ.get("KNOTRAIL_GLOBAL_CAP_USD", "4.0"))
    )
    return Ledger(os.environ.get("KNOTRAIL_LEDGER", "ledger/ledger.sqlite"), cap)


def build_openrouter_client(options: dict[str, Any], *, allow_paid: bool) -> OpenRouterClient:
    cfg = load_model_config(options.get("name", "gpt-oss-120b-vertex"), options.get("config_path"))
    return OpenRouterClient(cfg, open_ledger(options.get("cap_usd")), allow_paid=allow_paid)
