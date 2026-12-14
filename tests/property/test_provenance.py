"""Provenance closure equals a brute-force reachability computation on random DAGs."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from knotrail.core.types import Dependency, EdgeKind, Record, RecordKind, RecordStatus
from knotrail.store.state import RunState


@st.composite
def dags(draw: st.DrawFn) -> list[list[tuple[int, str]]]:
    n = draw(st.integers(2, 40))
    parents: list[list[tuple[int, str]]] = [[]]
    for i in range(1, n):
        k = draw(st.integers(0, min(3, i)))
        ps = draw(st.lists(st.integers(0, i - 1), min_size=k, max_size=k, unique=True))
        parents.append([(p, draw(st.sampled_from(["value", "scope"]))) for p in ps])
    return parents


def build(parents: list[list[tuple[int, str]]]) -> RunState:
    s = RunState()
    for i, ps in enumerate(parents):
        rec = Record(
            record_id=f"R{i + 1}",
            kind=RecordKind.METRIC,
            key=f"k{i}",
            deps=tuple(Dependency(parent=f"R{p + 1}", kind=EdgeKind(kind)) for p, kind in ps),
            status=RecordStatus.ACTIVE,
        )
        s.apply("record_proposed", {"record": rec.model_dump(mode="json")})
        s.apply("record_status", {"record_id": rec.record_id, "status": "active"})
    return s


def brute(parents: list[list[tuple[int, str]]], root: int) -> tuple[set[int], set[int]]:
    """(nodes reachable by value edges only, nodes reachable by any edges), root excluded."""
    n = len(parents)
    children: dict[int, list[tuple[int, str]]] = {i: [] for i in range(n)}
    for i, ps in enumerate(parents):
        for p, k in ps:
            children[p].append((i, k))
    value_only: set[int] = set()
    stack = [root]
    while stack:
        x = stack.pop()
        for c, k in children[x]:
            if k == "value" and c not in value_only:
                value_only.add(c)
                stack.append(c)
    reach: set[int] = set()
    stack = [root]
    while stack:
        x = stack.pop()
        for c, _ in children[x]:
            if c not in reach:
                reach.add(c)
                stack.append(c)
    reach.discard(root)
    value_only.discard(root)
    return value_only, reach


@settings(max_examples=300, deadline=None)
@given(dags(), st.data())
def test_descendants_cover_exactly_the_reachable_set(
    parents: list[list[tuple[int, str]]], data: st.DataObject
) -> None:
    root = data.draw(st.integers(0, len(parents) - 1))
    s = build(parents)
    invalid, suspended = s.descendants(f"R{root + 1}")
    got = {int(x[1:]) - 1 for x in invalid + suspended}
    _, reach = brute(parents, root)
    assert got == reach
    assert not set(invalid) & set(suspended)
    value_only, _ = brute(parents, root)
    assert {int(x[1:]) - 1 for x in invalid} == value_only
    assert {int(x[1:]) - 1 for x in suspended} == reach - value_only


@settings(max_examples=100, deadline=None)
@given(dags())
def test_fold_is_deterministic(parents: list[list[tuple[int, str]]]) -> None:
    assert build(parents).records == build(parents).records
