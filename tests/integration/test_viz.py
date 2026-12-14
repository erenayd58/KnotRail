"""Observation UI data layer: listing, loading, path safety, demo runs and comparisons."""

from __future__ import annotations

from pathlib import Path

import pytest

from knotrail.viz.data import comparisons, list_runs, load_run, safe_path
from knotrail.viz.server import start_demo


def test_demo_run_is_recorded_listed_and_loadable(tmp_path: Path) -> None:
    out = start_demo(tmp_path, {"config": "D+V+K", "condition": "C1", "depth": 3})
    runs = list_runs(tmp_path)
    assert [r["path"] for r in runs] == [out["path"]]
    assert runs[0]["model_kind"] == "scripted" and runs[0]["demo"]
    run = load_run(tmp_path, out["path"])
    assert run["chain_ok"] and run["score"]["outcome"] == out["outcome"]
    assert any(e["channel"] == "hidden" for e in run["events"])
    assert comparisons(tmp_path, tmp_path / "results")["harness"] == []  # demos excluded


def test_demo_rejects_unknown_settings(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        start_demo(tmp_path, {"config": "X"})
    with pytest.raises(ValueError):
        start_demo(tmp_path, {"depth": 4})


def test_paths_cannot_escape_the_runs_directory(tmp_path: Path) -> None:
    (tmp_path / "runs").mkdir()
    with pytest.raises(PermissionError):
        safe_path(tmp_path / "runs", "../x.sqlite")
    with pytest.raises(PermissionError):
        safe_path(tmp_path / "runs", "a.txt")


def test_playground_batch_runs_each_configuration_on_the_same_fault(tmp_path: Path) -> None:
    from knotrail.viz.playground import list_batches, run_batch

    rec = run_batch(tmp_path, {"configs": ["D", "D+V+K"], "condition": "C1", "depth": 6})
    assert rec["kind"] == "scripted" and [r["config"] for r in rec["runs"]] == ["D", "D+V+K"]
    runs = {r["path"]: r for r in list_runs(tmp_path)}
    for r in rec["runs"]:
        run = load_run(tmp_path, r["path"])
        assert run["chain_ok"] and run["score"]["outcome"] == r["score"]["outcome"]
        assert runs[r["path"]]["group"] == "playground" and runs[r["path"]]["demo"]
        faults = [e["data"] for e in run["events"] if e["type"] == "fault_injected"]
        assert len(faults) == 1
    f0, f1 = (
        [
            e["data"]["pair"]
            for e in load_run(tmp_path, r["path"])["events"]
            if e["type"] == "fault_injected"
        ]
        for r in rec["runs"]
    )
    assert f0 == f1  # the same fault in every configuration
    assert list_batches(tmp_path)[0]["batch"] == rec["batch"]
    assert comparisons(tmp_path, tmp_path / "results")["harness"] == []  # ad hoc


@pytest.mark.parametrize(
    "body",
    [
        {"configs": []},
        {"configs": ["D", "D"]},
        {"configs": ["X"]},
        {"family": 99},
        {"condition": "C9"},
        {"p_wrong_row": 0.9},
        {"fault_type": "nope"},
    ],
)
def test_playground_rejects_bad_requests(tmp_path: Path, body: dict[str, object]) -> None:
    from knotrail.viz.playground import run_batch

    with pytest.raises(ValueError):
        run_batch(tmp_path, body)


def test_replay_reproduces_a_recorded_run_and_is_labelled_replay(tmp_path: Path) -> None:
    from knotrail.viz.playground import replay_run

    out = start_demo(tmp_path, {"config": "D+V+K", "condition": "C1", "depth": 3})
    res = replay_run(tmp_path, out["path"])
    assert res["identical"]
    replayed = load_run(tmp_path, res["path"])
    assert replayed["manifest"]["model_kind"] == "replay"
    with pytest.raises(PermissionError):
        replay_run(tmp_path, "../elsewhere.sqlite")


def test_static_files_cannot_escape_the_static_folder() -> None:
    from knotrail.viz.server import static_file

    assert static_file("index.html") is not None
    assert static_file("js/app.js") is not None
    for bad in ("../server.py", "js/../../server.py", "..", "C:/Windows/win.ini", "js\\app.js"):
        assert static_file(bad) is None, bad


def test_overview_counts_kinds_and_never_reports_a_live_run(tmp_path: Path) -> None:
    from knotrail.viz.data import meta, overview, research

    start_demo(tmp_path, {"config": "D+K", "condition": "C1", "depth": 3})
    o = overview(tmp_path, Path("results"))
    assert o["by_kind"] == {"scripted": 1} and o["live_runs"] == 0
    assert set(meta()["evidence_kinds"]) == {"scripted", "simulated", "replay", "live", "exact"}
    r = research(tmp_path, Path("results"))
    assert [t["rule"] for t in r["transitions"]] == [f"T{i}" for i in range(1, 13)]
