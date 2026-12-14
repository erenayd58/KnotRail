"""Prompt texts. Versioned in the repository; every configuration uses the same task text."""

from __future__ import annotations

from knotrail.agent.protocol import PROTOCOL_TEXT
from knotrail.core.types import Structure, Table, TaskSpec
from knotrail.domains.synthetic import METRICS

PROMPT_VERSION = "agent-v1"

SYSTEM = f"""You are a careful financial analysis agent working inside the KnotRail harness.
You read company financial statements through tools and record formula inputs; the harness
computes ratios with the formulas stated in the task. Work stage by stage.

{PROTOCOL_TEXT}"""


def render_task(task: TaskSpec) -> str:
    lines = [
        f"TASK {task.task_id} ({task.depth} stages, {task.n_cells} cells).",
        f"All values are in {task.unit}; the reporting period is {task.period} "
        f"(comparative period {task.prior_period}).",
        "",
    ]
    for st in task.stages:
        m = METRICS[st.metric]
        head = f"Stage {st.index}: compute {st.metric} for "
        if st.given_companies is not None:
            head += "these companies: " + ", ".join(st.given_companies) + "."
        else:
            head += f"the companies you selected in stage {st.index - 1}."
        lines.append(head)
        lines.append(
            f"  formula: {m.formula}; input slots: "
            + ", ".join(f"{i.slot}={i.statement}.{i.row}[{i.period}]" for i in m.inputs)
        )
        if st.keep:
            rule = f"  then select the top {st.keep} companies by {st.metric} (highest first)"
            if task.structure is Structure.FLAT and st.index < task.depth:
                rule += "; report your selection even though the next list is given"
            lines.append(rule + ".")
    lines += ["", f"Fallback rule: {task.fallback_rule}", task.instructions]
    return "\n".join(lines)


def render_table(obs_id: str, table: Table) -> str:
    head = (
        f"{obs_id} = {table.company}/{table.statement}  unit: {table.unit}  "
        f"document: {table.document_id}"
    )
    cols = " | ".join(table.periods)
    body = [
        f"{row} | {table.labels.get(row, row)} | "
        + " | ".join(f"{vals[p]:.0f}" for p in table.periods)
        for row, vals in table.rows.items()
    ]
    return "\n".join([head, f"row | label | {cols}", *body])
