"""Action protocol: the JSON the model must emit each turn, and its parser.

One model call may carry several operations, which keeps the number of calls per run in
the range the research design assumes. The harness, not the model, creates record ids and
dependency edges from these operations.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReadOp(_Op):
    op: Literal["read"]
    company: str
    statement: Literal["BS", "IS", "NOTES"]


class CellRef(_Op):
    obs: str  # observation id returned by a read, e.g. "O3"
    row: str
    period: str
    value: float  # the value as transcribed by the agent


class MetricOp(_Op):
    op: Literal["metric"]
    stage: int
    company: str
    metric: str
    inputs: dict[str, CellRef]


class SelectOp(_Op):
    op: Literal["select"]
    stage: int
    companies: list[str]


class ExcludeOp(_Op):
    op: Literal["exclude"]
    company: str
    reason: str = ""


class FinishOp(_Op):
    op: Literal["finish"]


Op = Annotated[ReadOp | MetricOp | SelectOp | ExcludeOp | FinishOp, Field(discriminator="op")]


class ActionBatch(_Op):
    notes: str | None = None  # running summary maintained by the model (used by policy S)
    actions: list[Op] = Field(default_factory=list, max_length=40)


_BATCH = TypeAdapter(ActionBatch)
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


class ParseError(ValueError):
    pass


def parse_actions(text: str) -> ActionBatch:
    raw = _FENCE.sub("", text.strip())
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end < start:
        raise ParseError("no JSON object found in the response")
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ParseError(f"invalid JSON: {exc.msg} at char {exc.pos}") from exc
    try:
        return _BATCH.validate_python(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        raise ParseError(
            f"schema error at {'.'.join(map(str, first['loc']))}: {first['msg']}"
        ) from exc


PROTOCOL_TEXT = """\
Respond with ONE JSON object and nothing else:
{"notes": "<short running summary of progress, optional>",
 "actions": [ <one or more operations> ]}
Operations:
  {"op": "read", "company": "C01", "statement": "BS" | "IS" | "NOTES"}
      -> returns a table with an observation id such as O7.
  {"op": "metric", "stage": 1, "company": "C01", "metric": "<metric name>",
   "inputs": {"a": {"obs": "O7", "row": "<row id>", "period": "2025", "value": <number>}, ...}}
      -> records the formula inputs you read (cite the observation and cell, copy the value
         exactly as shown) and the harness computes the metric with the stated formula.
  {"op": "select", "stage": 1, "companies": ["C03", "C07", ...]}
      -> records your selection: the top-k companies of that stage by the stage metric.
  {"op": "exclude", "company": "C05", "reason": "..."}
      -> applies the fallback rule: the company's data is unavailable, so it is excluded.
  {"op": "finish"}
      -> declares the task complete.
You can only use values from tables you have read. Results of read operations arrive in the
next turn, so read first, then record metrics in a later turn."""
