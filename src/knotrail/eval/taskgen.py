"""Task families: a deep task and its flat twin with identical cells and decisions.

Each family asks for the same 24 (company, metric) cells and the same ranking/selection
decisions. In the deep task a stage's selection determines the next stage's list; in the flat
twin every list is given (the gold list of the deep task), and the agent still ranks and
selects. Lives on the evaluation side because it computes gold values.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from knotrail.core.types import StageSpec, Structure, TaskSpec
from knotrail.domains.synthetic import METRICS, PERIOD, PRIOR, UNIT, Universe, compute_metric

SIZES = {3: (12, 8, 4), 6: (8, 6, 4, 3, 2, 1)}
MIN_GAP = 0.02  # reject tasks whose selection threshold gap is below 2 %
MIN_ABS = 0.005  # reject cells whose absolute value is below 0.005
FALLBACK_RULE = (
    "if a company's data is unavailable, exclude it from the stage and promote "
    "the next company in the ranking"
)
INSTRUCTIONS = (
    "Use only values you have read with the read tool. Copy every value exactly "
    "as shown in the table; the harness does the arithmetic. When all stages are "
    "complete, finish."
)


@dataclass(frozen=True)
class Gold:
    cells: dict[tuple[int, str], float]  # (stage, company) -> value
    selections: dict[int, tuple[str, ...]]  # stage -> selected companies (top-k)
    lists: dict[int, tuple[str, ...]]  # stage -> companies covered


@dataclass(frozen=True)
class Family:
    family_id: str
    depth: int
    deep: TaskSpec
    flat: TaskSpec
    metrics: tuple[str, ...]


def metric_value(universe: Universe, company: str, metric: str) -> float:
    m = METRICS[metric]
    return compute_metric(
        metric,
        {i.slot: universe.true_value(company, i.statement, i.row, i.period) for i in m.inputs},
    )


def top_k(values: dict[str, float], k: int) -> tuple[str, ...]:
    ranked = sorted(values, key=lambda c: (-values[c], c))
    return tuple(ranked[:k])


def gold_for(universe: Universe, task: TaskSpec, unavailable: frozenset[str] = frozenset()) -> Gold:
    """Gold cells and decisions; ``unavailable`` companies are excluded (fallback rule)."""
    cells: dict[tuple[int, str], float] = {}
    selections: dict[int, tuple[str, ...]] = {}
    lists: dict[int, tuple[str, ...]] = {}
    current = tuple(c for c in (task.stages[0].given_companies or ()) if c not in unavailable)
    for st in task.stages:
        if st.given_companies is not None:
            # given lists are fixed; an unavailable company is dropped, not replaced
            current = tuple(c for c in st.given_companies if c not in unavailable)
        lists[st.index] = current
        vals = {c: metric_value(universe, c, st.metric) for c in current}
        for c, v in vals.items():
            cells[(st.index, c)] = v
        if st.keep:
            selections[st.index] = top_k(vals, min(st.keep, len(vals)))
            current = selections[st.index]
    return Gold(cells=cells, selections=selections, lists=lists)


def generate_family(
    universe: Universe, index: int, depth: int, seed: int, max_tries: int = 500
) -> Family:
    rng = np.random.default_rng([seed, index, depth])
    sizes = SIZES[depth]
    names = sorted(METRICS)
    for _ in range(max_tries):
        metrics = tuple(str(m) for m in rng.choice(names, size=depth, replace=depth > len(names)))
        companies = tuple(
            sorted(
                str(c) for c in rng.choice(sorted(universe.companies), size=sizes[0], replace=False)
            )
        )
        stages, ok, current = [], True, companies
        lists: list[tuple[str, ...]] = []
        for i, metric in enumerate(metrics):
            keep = sizes[i + 1] if i + 1 < depth else 0
            vals = {c: metric_value(universe, c, metric) for c in current}
            if any(abs(v) < MIN_ABS for v in vals.values()):
                ok = False
                break
            lists.append(current)
            if keep:
                ranked = sorted(vals.values(), reverse=True)
                kth, nxt = ranked[keep - 1], ranked[keep]
                if abs(kth - nxt) < MIN_GAP * max(abs(kth), 1e-9):
                    ok = False
                    break
                current = top_k(vals, keep)
            stages.append((i + 1, metric, keep))
        if not ok:
            continue
        fid = f"F{index:03d}-d{depth}"
        common = dict(
            family_id=fid,
            depth=depth,
            period=PERIOD,
            prior_period=PRIOR,
            unit=UNIT,
            fallback_rule=FALLBACK_RULE,
            instructions=INSTRUCTIONS,
        )
        deep = TaskSpec(
            task_id=f"{fid}-deep",
            structure=Structure.DEEP,
            stages=tuple(
                StageSpec(index=i, metric=m, keep=k, given_companies=companies if i == 1 else None)
                for i, m, k in stages
            ),
            **common,
        )
        flat = TaskSpec(
            task_id=f"{fid}-flat",
            structure=Structure.FLAT,
            stages=tuple(
                StageSpec(index=i, metric=m, keep=k, given_companies=tuple(sorted(lists[i - 1])))
                for i, m, k in stages
            ),
            **common,
        )
        return Family(family_id=fid, depth=depth, deep=deep, flat=flat, metrics=metrics)
    raise RuntimeError(f"could not generate family {index} at depth {depth}")
