"""Spending ledger with atomic pre-call reservations.

Before every paid call the client reserves the call's worst-case cost (prompt-token upper
bound x input price + max completion tokens x output price). The reservation is taken inside
a ``BEGIN IMMEDIATE`` transaction, so concurrent workers sharing one ledger file cannot jointly
reserve more than the cap. Actual spending stays within it only if no billed amount exceeds its
reservation, which depends on the price, the token estimate and the provider's ``max_tokens``.
After the call the reservation is settled with the billed amount reported by the provider;
when no billed amount is available it stays at the reserved (worst-case) value, because a
failed request may still be billable.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


class BudgetExceeded(RuntimeError):
    pass


@dataclass(frozen=True)
class Price:
    input_per_mtok: float
    output_per_mtok: float

    def worst_case(self, prompt_tokens: int, max_completion_tokens: int) -> float:
        return (
            prompt_tokens * self.input_per_mtok + max_completion_tokens * self.output_per_mtok
        ) / 1e6

    def cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        return (
            prompt_tokens * self.input_per_mtok + completion_tokens * self.output_per_mtok
        ) / 1e6


SPENT_SQL = (
    "SELECT COALESCE(SUM(CASE WHEN status = 'settled' THEN actual ELSE reserved END), 0) "
    "FROM reservations"
)
INSERT_SQL = (
    "INSERT INTO reservations (created, purpose, reserved, status) VALUES (?, ?, ?, 'open')"
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS reservations (
    id INTEGER PRIMARY KEY,
    created REAL NOT NULL,
    purpose TEXT NOT NULL,
    reserved REAL NOT NULL,
    actual REAL,
    status TEXT NOT NULL  -- open | settled | unknown
);
"""


class Ledger:
    def __init__(self, path: str | Path, cap_usd: float) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.cap = float(cap_usd)
        self._conn = sqlite3.connect(str(self.path), isolation_level=None, timeout=30)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.executescript(SCHEMA)

    def committed(self) -> float:
        row = self._conn.execute(SPENT_SQL).fetchone()
        return float(row[0])

    def reserve(self, amount: float, purpose: str) -> int:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            spent = float(self._conn.execute(SPENT_SQL).fetchone()[0])
            if spent + amount > self.cap + 1e-12:
                raise BudgetExceeded(
                    f"reserving ${amount:.6f} would exceed the cap ${self.cap:.4f} "
                    f"(committed or reserved: ${spent:.6f})"
                )
            cur = self._conn.execute(INSERT_SQL, (time.time(), purpose, amount))
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def settle(self, reservation_id: int, actual: float | None) -> None:
        if actual is None:
            self._conn.execute(
                "UPDATE reservations SET status = 'unknown' WHERE id = ?", (reservation_id,)
            )
        else:
            self._conn.execute(
                "UPDATE reservations SET status = 'settled', actual = ? WHERE id = ?",
                (actual, reservation_id),
            )

    def summary(self) -> dict[str, float]:
        rows = self._conn.execute(
            "SELECT status, COUNT(*), COALESCE(SUM(reserved), 0), COALESCE(SUM(actual), 0) "
            "FROM reservations GROUP BY status"
        ).fetchall()
        out: dict[str, float] = {"cap_usd": self.cap, "committed_usd": self.committed()}
        for status, n, reserved, actual in rows:
            out[f"{status}_calls"] = n
            out[f"{status}_reserved_usd"] = reserved
            out[f"{status}_actual_usd"] = actual
        return out

    def close(self) -> None:
        self._conn.close()
