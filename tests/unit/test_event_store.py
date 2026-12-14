from __future__ import annotations

from pathlib import Path

import pytest

from knotrail.store.events import EventStore, NewEvent, SimulatedCrash


def test_append_is_hash_chained_and_verifiable(tmp_path: Path) -> None:
    with EventStore(tmp_path / "r.sqlite") as s:
        s.append([NewEvent("a", {"x": 1}), NewEvent("b", {"y": [1, 2]}, "hidden")])
        s.append([NewEvent("c", {})])
        assert s.length == 3
        assert s.verify_chain()
        assert [e.type for e in s.agent_events()] == ["a", "c"]
        assert [e.type for e in s.hidden_events()] == ["b"]


def test_tampering_breaks_the_chain(tmp_path: Path) -> None:
    p = tmp_path / "r.sqlite"
    with EventStore(p) as s:
        s.append([NewEvent("a", {"x": 1}), NewEvent("b", {"x": 2})])
    import sqlite3

    con = sqlite3.connect(p)
    con.execute("UPDATE events SET data = '{\"x\":9}' WHERE seq = 1")
    con.commit()
    con.close()
    with EventStore(p) as s:
        assert not s.verify_chain()


def test_simulated_crash_commits_nothing_of_the_batch(tmp_path: Path) -> None:
    p = tmp_path / "r.sqlite"
    with EventStore(p, crash_after=2) as s:
        s.append([NewEvent("a", {})])
        with pytest.raises(SimulatedCrash):
            s.append([NewEvent("b", {}), NewEvent("c", {})])
        assert s.length == 1
    with EventStore(p) as s:  # reopen: the durable prefix is intact and extendable
        assert [e.type for e in s.all_events()] == ["a"]
        s.append([NewEvent("b", {})])
        assert s.verify_chain()


def test_content_hash_ignores_wall_clock(tmp_path: Path) -> None:
    hashes = []
    for name in ("a", "b"):
        with EventStore(tmp_path / f"{name}.sqlite") as s:
            s.append([NewEvent("x", {"v": 1}), NewEvent("resumed", {}), NewEvent("y", {"v": 2})])
            hashes.append(s.content_hash(exclude_types=("resumed",)))
    assert hashes[0] == hashes[1]
