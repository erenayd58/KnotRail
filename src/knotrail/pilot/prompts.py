"""Public pilot items, the three branch contexts, the verifier prompt and answer parsing.

Branches after an oracle-wrong anchor (``pilot_protocol.json``):

* ``fresh`` (F): the original prompt again, a new independent sample; no failure feedback.
* ``same`` (S): the original prompt, the failed candidate as the assistant turn, then a
  generic rejection that carries no information about the error.
* ``diverse`` (D): a fixed alternative context (long-format tables with the statement,
  period and unit on every line, and an explicit locate-then-convert method), the same
  failed candidate and the same generic rejection.

S and D differ only in the context/method, so S-D isolates diversification; S-F measures how
much showing the failed candidate (with a generic rejection) changes recurrence.
"""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from knotrail.core.types import Frozen, Table
from knotrail.llm.base import LLMRequest, Message

PROMPT_VERSION = "pilot-v1"
Branch = Literal["anchor", "fresh", "same", "diverse"]
BRANCHES: tuple[Branch, ...] = ("fresh", "same", "diverse")

GENERIC_REJECT = "An automatic check rejected this answer. Answer the question again."


class PilotItem(Frozen):
    """Everything the generator and verifier may see about an item."""

    item_id: str
    stratum: str
    question: str
    tables: tuple[Table, ...]
    period_order: tuple[str, ...]  # column order used in the original rendering
    answer_kind: Literal["value", "company_value"]


GENERATOR_SYSTEM = """You answer questions about company financial statements.
Use only the tables in the message. Reply with one JSON object and nothing else:
{"answer": <number or null>, "company": <company id or null>, "abstain": <true or false>}
Give "company" only when the question asks you to choose a company. If the question cannot be
answered from the tables, reply {"answer": null, "company": null, "abstain": true}."""

DIVERSE_SYSTEM = (
    GENERATOR_SYSTEM
    + """
Method: (1) find the exact line(s) whose statement, label and period match the question;
(2) apply the unit conversion the question asks for; (3) only then compute and answer.
You may add "evidence": <the exact line(s) you used> to the JSON object."""
)

VERIFIER_SYSTEM = """You check proposed answers to questions about company financial statements.
Use only the tables in the message. Decide whether the proposed answer is correct.
Reply with one JSON object and nothing else: {"verdict": "accept"} or {"verdict": "reject"}."""


def _fmt(x: float) -> str:
    return f"{x:,.0f}"


def render_tables(item: PilotItem) -> str:
    """Original rendering: one grid per statement, columns in ``item.period_order``."""
    out = []
    for t in item.tables:
        out.append(f"[{t.company}] {t.statement} ({t.document_id}), unit: {t.unit}")
        out.append("line | " + " | ".join(item.period_order))
        for row, vals in t.rows.items():
            out.append(f"{t.labels[row]} | " + " | ".join(_fmt(vals[p]) for p in item.period_order))
        out.append("")
    return "\n".join(out).rstrip()


def render_long(item: PilotItem) -> str:
    """Alternative rendering for the diverse branch: one block per fiscal year, unit restated."""
    names = {"BS": "balance sheet", "IS": "income statement", "NOTES": "notes"}
    out = []
    for t in item.tables:
        for p in sorted(t.periods, reverse=True):
            out.append(
                f"Company {t.company}, {names.get(t.statement, t.statement)}, "
                f"fiscal year {p}, figures in {t.unit}:"
            )
            out.extend(f"  {t.labels[row]}: {_fmt(vals[p])}" for row, vals in t.rows.items())
        out.append("")
    return "\n".join(out).rstrip()


def _user(item: PilotItem, tables: str) -> str:
    return f"Item {item.item_id}\n\n{tables}\n\nQuestion: {item.question}"


def generator_request(
    item: PilotItem,
    branch: Branch,
    *,
    failed_candidate: str | None = None,
    max_tokens: int = 1200,
) -> LLMRequest:
    if branch in ("anchor", "fresh"):
        msgs = [
            Message(role="system", content=GENERATOR_SYSTEM),
            Message(role="user", content=_user(item, render_tables(item))),
        ]
    else:
        if failed_candidate is None:
            raise ValueError(f"branch {branch} needs the failed candidate")
        system, tables = (
            (GENERATOR_SYSTEM, render_tables(item))
            if branch == "same"
            else (DIVERSE_SYSTEM, render_long(item))
        )
        msgs = [
            Message(role="system", content=system),
            Message(role="user", content=_user(item, tables)),
            Message(role="assistant", content=failed_candidate),
            Message(role="user", content=GENERIC_REJECT),
        ]
    return LLMRequest(
        messages=tuple(msgs),
        purpose="pilot_generator",
        max_tokens=max_tokens,
        independent=True,
        view={"item_id": item.item_id, "branch": branch},
    )


def verifier_request(item: PilotItem, candidate: str, *, max_tokens: int = 600) -> LLMRequest:
    user = f"{_user(item, render_tables(item))}\n\nProposed answer: {candidate}"
    return LLMRequest(
        messages=(
            Message(role="system", content=VERIFIER_SYSTEM),
            Message(role="user", content=user),
        ),
        purpose="pilot_verifier",
        max_tokens=max_tokens,
        independent=True,
        view={"item_id": item.item_id},
    )


# --------------------------------------------------------------------------- parsing


class ParsedAnswer(BaseModel):
    model_config = ConfigDict(frozen=True)
    status: Literal["ok", "abstain", "unparseable"]
    value: float | None = None
    company: str | None = None


_NUM = re.compile(r"^-?\d+(\.\d+)?([eE][-+]?\d+)?$")


def _json_object(text: str) -> dict[str, object] | None:
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", t)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(t[start : end + 1])
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def _number(x: object) -> float | None:
    if isinstance(x, bool):
        return None
    if isinstance(x, int | float):
        return float(x)
    if isinstance(x, str):
        s = x.replace(",", "").strip()
        return float(s) if _NUM.match(s) else None
    return None


def parse_answer(text: str) -> ParsedAnswer:
    obj = _json_object(text)
    if obj is None:
        return ParsedAnswer(status="unparseable")
    if obj.get("abstain") is True:
        return ParsedAnswer(status="abstain")
    value = _number(obj.get("answer"))
    if value is None:
        return ParsedAnswer(status="unparseable")
    company = obj.get("company")
    return ParsedAnswer(
        status="ok", value=value, company=company if isinstance(company, str) else None
    )


def parse_verdict(text: str) -> Literal["accept", "reject"] | None:
    obj = _json_object(text)
    v = obj.get("verdict") if obj else None
    if v in ("accept", "reject"):
        return v
    return None


def context_distance(a: LLMRequest, b: LLMRequest) -> float:
    """Jaccard distance between the word sets of two requests (a crude diversification size)."""

    def words(r: LLMRequest) -> set[str]:
        return set(re.findall(r"[A-Za-z]+|\d[\d,\.]*", " ".join(m.content for m in r.messages)))

    wa, wb = words(a), words(b)
    return 1.0 - len(wa & wb) / max(len(wa | wb), 1)
