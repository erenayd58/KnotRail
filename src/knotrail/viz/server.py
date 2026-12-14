"""Local KnotRail UI: a stdlib HTTP server over recorded event stores and results files.

Binds to 127.0.0.1 by default. GET endpoints are read-only. The POST endpoints start only
offline, free work: SCRIPTED harness runs (a deterministic rule-based agent stands in for the
LLM), REPLAY runs from recorded responses, and exact recovery-policy computations. Nothing here
can make a network call or a paid model call.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from knotrail.viz.data import (
    comparisons,
    experiments,
    list_runs,
    load_run,
    meta,
    overview,
    research,
)

STATIC = files("knotrail.viz") / "static"
TYPES = {
    ".html": "text/html",
    ".js": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".json": "application/json",
}
DEMO_LOCK = threading.Lock()
MAX_BODY = 64 * 1024


def start_demo(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    from knotrail.cli import CONDITIONS, CONFIGS, harness_of
    from knotrail.faults.catalog import FaultType
    from knotrail.runner.run import ModelSpec, RunSpec, run

    label = str(body.get("config", "D+V+K"))
    cond = str(body.get("condition", "C1"))
    if label not in CONFIGS or cond not in (*CONDITIONS, "fault"):
        raise ValueError("unknown configuration or condition")
    depth = int(body.get("depth", 3))
    structure = str(body.get("structure", "deep"))
    if depth not in (3, 6) or structure not in ("deep", "flat"):
        raise ValueError("depth must be 3 or 6, structure deep or flat")
    fault = FaultType(str(body.get("fault_type", "plausible_deviation")))
    scripted = {
        "seed": int(body.get("rep", 0)),
        "p_wrong_row": min(max(float(body.get("p_wrong_row", 0.0)), 0.0), 0.5),
        "alarm_response": "patch" if body.get("alarm_response") == "patch" else "rebuild",
    }
    run_id = f"demo-{label.replace('+', '')}-{cond}-{structure}-d{depth}-{int(time.time())}"
    spec = RunSpec(
        run_id=run_id,
        family_index=int(body.get("family", 0)),
        depth=depth,
        structure=structure,
        harness=harness_of(label),
        condition=cond,
        fault_type=fault,
        rep=int(body.get("rep", 0)),
        model=ModelSpec(scripted=scripted),
    )
    with DEMO_LOCK:
        score = run(spec, root / "demo")
    return {"path": f"demo/{run_id}.sqlite", "outcome": score["outcome"]}


def static_file(name: str) -> tuple[bytes, str] | None:
    """A file under ``static/``; any path that could leave the folder is refused."""
    parts = [p for p in name.split("/") if p]
    if not parts or any(p in (".", "..") or "\\" in p or ":" in p for p in parts):
        return None
    f = STATIC
    for p in parts:
        f = f / p
    if not f.is_file():
        return None
    return f.read_bytes(), TYPES.get(Path(parts[-1]).suffix, "text/plain")


def make_handler(root: Path, results: Path) -> type[BaseHTTPRequestHandler]:
    from knotrail.recovery.explain import policy_lab
    from knotrail.viz.playground import list_batches, replay_run, run_batch

    get_routes: dict[str, Callable[[dict[str, list[str]]], Any]] = {
        "/api/meta": lambda q: meta(),
        "/api/overview": lambda q: overview(root, results),
        "/api/runs": lambda q: list_runs(root),
        "/api/run": lambda q: load_run(root, q["path"][0]),
        "/api/compare": lambda q: comparisons(root, results),
        "/api/experiments": lambda q: experiments(root, results),
        "/api/research": lambda q: research(root, results),
        "/api/playground/batches": lambda q: list_batches(root),
    }
    post_routes: dict[str, Callable[[dict[str, Any]], Any]] = {
        "/api/demo": lambda b: start_demo(root, b),
        "/api/playground/run": lambda b: run_batch(root, b),
        "/api/playground/policy": policy_lab,
        "/api/replay": lambda b: replay_run(root, str(b.get("path", ""))),
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:  # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj: Any, code: int = 200) -> None:
            self._send(code, json.dumps(obj, default=str).encode(), "application/json")

        def do_GET(self) -> None:
            url = urlparse(self.path)
            q = parse_qs(url.query)
            try:
                if url.path in get_routes:
                    return self._json(get_routes[url.path](q))
                if url.path.startswith("/api/"):
                    return self._json({"error": "unknown endpoint"}, HTTPStatus.NOT_FOUND)
                name = "index.html" if url.path in ("/", "") else url.path.lstrip("/")
                found = static_file(name)
                if found is None:
                    return self._send(404, b"not found", "text/plain")
                self._send(200, found[0], found[1])
            except PermissionError as exc:
                self._json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
            except (KeyError, FileNotFoundError) as exc:
                self._json({"error": f"not found: {exc}"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if path not in post_routes:
                return self._json({"error": "unknown endpoint"}, HTTPStatus.NOT_FOUND)
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if n > MAX_BODY:
                    raise ValueError("request body too large")
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("expected a JSON object")
                self._json(post_routes[path](body))
            except PermissionError as exc:
                self._json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
            except FileNotFoundError as exc:
                self._json({"error": f"not found: {exc}"}, HTTPStatus.NOT_FOUND)
            except (ValueError, KeyError, TypeError) as exc:
                self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    return Handler


def make_server(
    runs_dir: str | Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    results_dir: str | Path = "results",
) -> ThreadingHTTPServer:
    root = Path(runs_dir)
    root.mkdir(parents=True, exist_ok=True)
    return ThreadingHTTPServer((host, port), make_handler(root, Path(results_dir)))


def serve(
    runs_dir: str | Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    results_dir: str | Path = "results",
) -> None:
    httpd = make_server(runs_dir, host, port, results_dir)
    print(
        f"KnotRail UI on http://{host}:{httpd.server_address[1]}  "
        f"(runs: {Path(runs_dir).resolve()})",
        flush=True,
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
