"""Append-only, hash-chained event log in SQLite.

The event log is the single source of truth for a run: the state table, plan, controller
state, trace and cost are all projections folded from it. Every ``append`` is one SQLite
transaction with ``synchronous=FULL`` in WAL mode, so a process killed at any point leaves
a consistent prefix that ``resume`` can continue from. That prefix *is* the checkpoint.

Events on the ``hidden`` channel (fault injections, oracle targets) are excluded from the
agent-side fold by construction: ``agent_events()`` never returns them.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

Channel = Literal["agent", "hidden"]
GENESIS = "0" * 64


def canonical(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass(frozen=True)
class Event:
    seq: int
    type: str
    data: dict[str, Any]
    channel: Channel = "agent"
    hash: str = ""
    wall_time: float | None = None  # informational only; excluded from the hash


@dataclass(frozen=True)
class NewEvent:
    type: str
    data: dict[str, Any]
    channel: Channel = "agent"


class SimulatedCrash(RuntimeError):
    """Raised by the store to emulate a process dying before a transaction commits."""


SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY,
    type TEXT NOT NULL,
    channel TEXT NOT NULL,
    data TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL,
    wall_time REAL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class EventStore:
    def __init__(
        self, path: str | Path, *, crash_after: int | None = None, wall_clock: bool = True
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.executescript(SCHEMA)
        self._crash_after = crash_after
        self._wall_clock = wall_clock
        row = self._conn.execute(
            "SELECT seq, hash FROM events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        self._last_seq: int = int(row[0]) if row else 0
        self._last_hash: str = str(row[1]) if row else GENESIS

    # ------------------------------------------------------------------ writing

    def append(self, events: Sequence[NewEvent]) -> list[Event]:
        """Append events atomically. Either all are durable or none are."""
        if not events:
            return []
        if self._crash_after is not None and self._last_seq + len(events) > self._crash_after:
            raise SimulatedCrash(f"simulated crash before committing seq {self._last_seq + 1}")
        import time

        out: list[Event] = []
        seq, prev = self._last_seq, self._last_hash
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            for ev in events:
                seq += 1
                body = canonical(ev.data)
                h = hashlib.sha256(
                    f"{prev}|{seq}|{ev.type}|{ev.channel}|{body}".encode()
                ).hexdigest()
                wt = time.time() if self._wall_clock else None
                self._conn.execute(
                    "INSERT INTO events (seq, type, channel, data, prev_hash, hash, wall_time) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (seq, ev.type, ev.channel, body, prev, h, wt),
                )
                out.append(Event(seq, ev.type, json.loads(body), ev.channel, h, wt))
                prev = h
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._last_seq, self._last_hash = seq, prev
        return out

    def set_meta(self, key: str, value: Any) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, canonical(value))
        )

    def get_meta(self, key: str) -> Any:
        row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    # ------------------------------------------------------------------ reading

    def _iter(self, where: str = "", args: tuple[Any, ...] = ()) -> Iterator[Event]:
        q = f"SELECT seq, type, channel, data, hash, wall_time FROM events {where} ORDER BY seq"
        for seq, typ, ch, data, h, wt in self._conn.execute(q, args):
            yield Event(seq, typ, json.loads(data), ch, h, wt)

    def all_events(self) -> list[Event]:
        return list(self._iter())

    def agent_events(self) -> list[Event]:
        return list(self._iter("WHERE channel = 'agent'"))

    def hidden_events(self) -> list[Event]:
        return list(self._iter("WHERE channel = 'hidden'"))

    def first_event(self) -> Event | None:
        return next(self._iter("WHERE seq = 1"), None)

    def events_of_type(self, *types: str) -> list[Event]:
        if not types:
            return []
        marks = ",".join("?" * len(types))
        return list(self._iter(f"WHERE type IN ({marks})", tuple(types)))

    @property
    def head_hash(self) -> str:
        return self._last_hash

    @property
    def length(self) -> int:
        return self._last_seq

    def verify_chain(self) -> bool:
        prev = GENESIS
        for ev in self._iter():
            body = canonical(ev.data)
            h = hashlib.sha256(
                f"{prev}|{ev.seq}|{ev.type}|{ev.channel}|{body}".encode()
            ).hexdigest()
            if h != ev.hash:
                return False
            prev = h
        return True

    def content_hash(self, exclude_types: Sequence[str] = ()) -> str:
        """Hash over event types and payloads only (stable across resumes if excluded)."""
        hasher = hashlib.sha256()
        for ev in self._iter():
            if ev.type in exclude_types:
                continue
            hasher.update(f"{ev.type}|{ev.channel}|{canonical(ev.data)}\n".encode())
        return hasher.hexdigest()

    def export_jsonl(self, path: str | Path) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            for ev in self._iter():
                fh.write(
                    canonical(
                        {
                            "seq": ev.seq,
                            "type": ev.type,
                            "channel": ev.channel,
                            "data": ev.data,
                            "hash": ev.hash,
                        }
                    )
                    + "\n"
                )

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> EventStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
