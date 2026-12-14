"""Scripted agent: a deterministic, rule-based stand-in for an LLM.

It implements the ``LLMClient`` protocol and emits the same JSON actions an LLM would, so the
full harness path (parsing, tools, provenance, verifier, controller, checkpointing) runs
offline. It decides from ``request.view``, a structured copy of what the agent can observe,
never from gold data, and keeps its own memory only in the ``notes`` field, which is part of
the event log (so resumed runs continue identically). Its outputs are *scripted* results,
labelled as such everywhere: they demonstrate harness mechanics, not model capability.

Seeded agent-side error modes make recovery paths observable:

* ``p_wrong_row``: cite a similarly labelled row (a faithful copy of the wrong cell);
* ``p_transcription``: copy a cell with a digit error (x10).

``alarm_response`` sets what the agent does after an alarm when no recovery controller is
active: ``rebuild`` re-records the flagged cell, re-selects from that stage on and redoes
later stages; ``patch`` only re-records the flagged cell.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal

from knotrail.domains.synthetic import METRICS
from knotrail.faults.catalog import SIMILAR_ROWS
from knotrail.llm.base import LLMRequest, LLMResponse, ResponseKind, TokenUsage, estimate_messages


@dataclass
class ScriptedAgentConfig:
    seed: int = 0
    p_wrong_row: float = 0.0
    p_transcription: float = 0.0
    alarm_response: Literal["rebuild", "patch"] = "rebuild"
    max_reads_per_turn: int = 8


def _u(*parts: Any) -> float:
    h = hashlib.sha256("|".join(map(str, parts)).encode()).digest()
    return int.from_bytes(h[:8], "big") / 2**64


class ScriptedAgent:
    kind = ResponseKind.SCRIPTED
    model_name = "scripted-agent-v1"

    def __init__(self, config: ScriptedAgentConfig | None = None) -> None:
        self.config = config or ScriptedAgentConfig()

    def complete(self, request: LLMRequest) -> LLMResponse:
        assert request.view is not None, "the scripted agent needs the structured view"
        text = json.dumps(self.decide(request.view), sort_keys=True)
        return LLMResponse(
            text=text,
            kind=ResponseKind.SCRIPTED,
            model=self.model_name,
            provider="local",
            usage=TokenUsage(
                prompt_tokens=estimate_messages(request.messages), completion_tokens=len(text) // 4
            ),
        )

    def decide(self, v: dict[str, Any]) -> dict[str, Any]:
        notes = v.get("notes") or ""
        memo: dict[str, Any] = json.loads(notes) if notes.startswith("{") else {}
        memo.setdefault("dirty", {})  # key -> {"min_obs": n, "min_rec": n}
        memo.setdefault("reselect", [])  # stages still to re-select after an alarm
        memo.setdefault("attempts", {})
        memo.setdefault("failures", {})  # company -> consecutive failure messages

        exclude: list[str] = []
        for msg in v["new_messages"]:
            failed_company = None
            if msg.startswith("VERIFIER rejected S") and not v["controller_on"]:
                key = msg.split()[2].rstrip(":")
                if key.count("/") == 2:  # a cell: re-read its tables before recording again
                    memo["dirty"][key] = {"min_obs": v["next_obs"], "min_rec": v["next_rec"]}
                    failed_company = key.split("/")[1]
            if msg.startswith("read ") and " failed" in msg and not v["controller_on"]:
                failed_company = msg.split()[1].split("/")[0]
            if failed_company:
                n = memo["failures"].get(failed_company, 0) + 1
                memo["failures"][failed_company] = n
                if n >= 3 and failed_company not in v["unavailable"]:
                    exclude.append(failed_company)  # apply the fallback rule itself
                    memo["dirty"] = {
                        k: d for k, d in memo["dirty"].items() if k.split("/")[1] != failed_company
                    }
            if msg.startswith("ALARM") and not v["controller_on"]:
                key = msg.split("key=")[1].split()[0]
                memo["dirty"][key] = {"min_obs": v["next_obs"], "min_rec": v["next_rec"]}
                if self.config.alarm_response == "rebuild":
                    first = int(key.split("/")[0][1:])
                    memo["reselect"] = sorted(
                        {s["index"] for s in v["stages"] if s["keep"] and s["index"] >= first}
                    )

        # freshness requirements: open controller tasks and unresolved dirty cells
        min_obs: dict[str, int] = {}
        alt_source: set[str] = set()
        for t in v["tasks"]:
            if t["kind"] in ("reread", "replan", "alt_source"):
                statements = [t["statement"]] if t.get("statement") else ["BS", "IS"]
                if t["kind"] == "alt_source":
                    alt_source.add(t["company"])
                    statements = ["NOTES"]
                for st in statements:
                    k = f"{t['company']}/{st}"
                    min_obs[k] = max(min_obs.get(k, 0), t["min_obs"])
        todo = [(c["stage"], c["company"], c["metric"]) for c in v["pending_cells"]]
        for key, req in list(memo["dirty"].items()):
            if v["latest_record_num"].get(key, 0) >= req["min_rec"]:
                del memo["dirty"][key]
                continue
            s, comp, metric = key.split("/")
            for inp in METRICS[metric].inputs:
                k = f"{comp}/{inp.statement}"
                min_obs[k] = max(min_obs.get(k, 0), req["min_obs"])
            todo.insert(0, (int(s[1:]), comp, metric))

        reads: set[tuple[str, str]] = set()
        actions: list[dict[str, Any]] = []

        def table_for(company: str, statement: str) -> dict[str, Any] | None:
            st = "NOTES" if company in alt_source else statement
            k = f"{company}/{st}"
            seen = v["tables"].get(k)
            if seen is None or seen["n"] < min_obs.get(k, 0):
                if len(reads) < self.config.max_reads_per_turn:
                    reads.add((company, st))
                return None
            return dict(seen)

        done: set[tuple[int, str, str]] = set()
        for stage, company, metric in todo:
            if (stage, company, metric) in done:
                continue
            done.add((stage, company, metric))
            m = METRICS[metric]
            tables = {inp.slot: table_for(company, inp.statement) for inp in m.inputs}
            if any(t is None for t in tables.values()):
                continue
            k = f"S{stage}/{company}/{metric}"
            n = memo["attempts"].get(k, 0)
            inputs = {}
            for inp in m.inputs:
                seen = tables[inp.slot]
                assert seen is not None
                rows = seen["table"]["rows"]
                row = inp.row
                if (
                    _u(self.config.seed, "row", k, inp.slot, n) < self.config.p_wrong_row
                    and SIMILAR_ROWS.get(row) in rows
                ):
                    row = SIMILAR_ROWS[row]
                if row not in rows:
                    break
                value = rows[row][inp.period]
                if _u(self.config.seed, "digit", k, inp.slot, n) < self.config.p_transcription:
                    value *= 10.0
                inputs[inp.slot] = {
                    "obs": seen["obs"],
                    "row": row,
                    "period": inp.period,
                    "value": value,
                }
            if len(inputs) == len(m.inputs):
                memo["attempts"][k] = n + 1
                actions.append(
                    {
                        "op": "metric",
                        "stage": stage,
                        "company": company,
                        "metric": metric,
                        "inputs": inputs,
                    }
                )

        if not actions and not reads:
            for st in v["stages"]:
                if not st["keep"]:
                    continue
                wanted = st["selection"] is None or st["index"] in memo["reselect"]
                if not wanted:
                    continue
                if st["complete"] and not memo["dirty"]:
                    ranked = sorted(st["values"].items(), key=lambda kv: (-kv[1], kv[0]))
                    actions.append(
                        {
                            "op": "select",
                            "stage": st["index"],
                            "companies": [c for c, _ in ranked[: st["keep"]]],
                        }
                    )
                    if st["index"] in memo["reselect"]:
                        memo["reselect"].remove(st["index"])
                break

        if exclude:
            return {
                "notes": json.dumps(memo, sort_keys=True),
                "actions": [
                    {"op": "exclude", "company": c, "reason": "repeated failures"} for c in exclude
                ],
            }
        if reads:
            actions = [
                {"op": "read", "company": c, "statement": s} for c, s in sorted(reads)
            ] + actions
        if not actions:
            actions = [{"op": "finish"}]
        return {"notes": json.dumps(memo, sort_keys=True), "actions": actions}
