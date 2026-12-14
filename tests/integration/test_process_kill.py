"""Real process kills: a separate OS process is killed hard (SIGKILL / TerminateProcess) while
it writes its event store, then the run is resumed and compared with an uninterrupted run.

Unlike the SimulatedCrash tests, nothing in the killed process cooperates with the kill; the
only guarantee relied on is SQLite's transaction atomicity with WAL and synchronous=FULL.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from knotrail.eval.pilot.analysis import analyse
from knotrail.runner.run import RunSpec, resume, run
from knotrail.store.events import EventStore

pytestmark = pytest.mark.slow


def _events(path: Path) -> int:
    if not path.exists():
        return 0
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=1)
        try:
            return int(con.execute("SELECT COUNT(*) FROM events").fetchone()[0])
        finally:
            con.close()
    except sqlite3.Error:
        return 0


def _kill_when(cmd: list[str], db: Path, threshold: int, timeout: float = 120) -> bool:
    """Start ``cmd``, kill it once ``db`` holds ``threshold`` events. True if it was killed."""
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return False  # finished before reaching the kill point
            if _events(db) >= threshold:
                proc.kill()
                proc.wait(30)
                return True
            time.sleep(0.002)
        raise TimeoutError("process neither finished nor reached the kill point")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(30)


CLI = [sys.executable, "-m", "knotrail.cli"]
# The scripted harness finishes a run in a fraction of a second, faster than the parent can
# observe it. This child pauses 15 ms after every committed transaction (test-side patch only;
# the kill itself is still a hard OS kill at an arbitrary instruction).
SLOW_CLI = [
    sys.executable,
    "-c",
    "import sys, time\n"
    "from knotrail.store import events\n"
    "orig = events.EventStore.append\n"
    "def slow(self, evs):\n"
    "    out = orig(self, evs)\n"
    "    time.sleep(0.015)\n"
    "    return out\n"
    "events.EventStore.append = slow\n"
    "from knotrail.cli import main\n"
    "main(sys.argv[1:])",
]


def test_killed_harness_process_resumes_to_the_identical_trace(tmp_path: Path) -> None:
    ref_dir, kill_dir = tmp_path / "ref", tmp_path / "kill"
    args = ["run", "--config", "D+V+K", "--condition", "C1", "--depth", "6", "--run-id", "k"]
    full = run(
        RunSpec(
            run_id="k",
            depth=6,
            condition="C1",
            harness={"context": "state", "verifier": True, "controller": True},
            model={
                "backend": "scripted",
                "scripted": {"seed": 0, "p_wrong_row": 0.0, "alarm_response": "rebuild"},
            },
        ),
        ref_dir,
    )
    killed = 0
    for i, frac in enumerate((0.1, 0.3, 0.5, 0.7, 0.9)):
        d = kill_dir / str(i)
        db = d / "k.sqlite"
        if not _kill_when([*SLOW_CLI, *args, "--runs-dir", str(d)], db, int(frac * full["events"])):
            continue
        killed += 1
        with EventStore(db) as s:
            assert s.verify_chain()
            assert s.length < full["events"]
        out = resume(db)
        assert out["trace_hash"] == full["trace_hash"], frac
        assert out["llm_calls"] == full["llm_calls"]
        with EventStore(db) as s:
            turns = [e.data["turn"] for e in s.all_events() if e.type == "llm_call"]
            assert len(turns) == len(set(turns))  # no turn was sent to the model twice
    assert killed >= 3, f"only {killed} of 5 processes were killed before finishing"


def test_killed_pilot_process_resumes_to_the_same_analysis(tmp_path: Path) -> None:
    ref, db = tmp_path / "ref.sqlite", tmp_path / "killed.sqlite"
    base = ["pilot", "simulate", "--items", "40"]
    subprocess.run([*CLI, *base, "--out", str(ref)], check=True, capture_output=True)
    total = _events(ref)
    killed = 0
    for frac in (0.2, 0.5, 0.8):
        if _kill_when([*CLI, *base, "--out", str(db)], db, int(frac * total)):
            killed += 1
            with EventStore(db) as s:
                assert s.verify_chain()
    assert killed >= 1
    subprocess.run([*CLI, *base, "--out", str(db)], check=True, capture_output=True)
    a, b = analyse(ref), analyse(db)
    for k in ("anchors", "persistence", "anchoring", "diversification", "verifier", "usage"):
        assert a[k] == b[k], k
    with EventStore(db) as s:
        ids = [e.data["call_id"] for e in s.all_events() if e.type == "pilot_call"]
    assert len(ids) == len(set(ids))  # no call was made twice
