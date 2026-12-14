"""Browser tests of the KnotRail UI (Playwright).

They start the real server on a free local port over a temporary runs directory (filled with
scripted runs, offline and free) and the repository's results files, then drive the UI in a
headless browser. Skipped when Playwright or a browser is not available.

Set ``KNOTRAIL_SCREENSHOTS=<folder>`` to save a screenshot of every page at every viewport.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

playwright_api = pytest.importorskip("playwright.sync_api")

from knotrail.viz.playground import run_batch  # noqa: E402
from knotrail.viz.server import make_server, start_demo  # noqa: E402

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

REPO = Path(__file__).resolve().parents[2]
VIEWPORTS = {"phone": (390, 844), "tablet": (820, 1180), "desktop": (1440, 900)}
PAGES = (
    "overview",
    "playground",
    "playground/policy",
    "executions",
    "experiments",
    "experiments/pilot",
    "experiments/coverage",
    "experiments/live",
    "research",
)


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    runs = tmp_path_factory.mktemp("runs")
    start_demo(runs, {"config": "D+V+K", "condition": "C1", "depth": 3})
    run_batch(runs, {"configs": ["D", "D+K"], "condition": "C1", "depth": 6})
    httpd = make_server(runs, port=0, results_dir=REPO / "results")
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with playwright_api.sync_playwright() as p:
        b = None
        for kw in ({}, {"channel": "chrome"}, {"channel": "msedge"}):
            try:
                b = p.chromium.launch(**kw)
                break
            except Exception:
                continue
        if b is None:
            pytest.skip("no Chromium, Chrome or Edge available to Playwright")
        yield b
        b.close()


class Page:
    """A page plus the console errors it produced."""

    def __init__(self, browser: Any, base: str, size: tuple[int, int], scheme: str = "light"):
        self.ctx = browser.new_context(
            viewport={"width": size[0], "height": size[1]}, color_scheme=scheme
        )
        self.page = self.ctx.new_page()
        self.page.set_default_timeout(20000)
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(f"pageerror: {e}"))
        self.page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        self.base = base

    def go(self, route: str) -> Any:
        self.page.goto(f"{self.base}/#/{route}")
        self.page.wait_for_selector("#main .page, #main .exec")
        self.page.wait_for_load_state("networkidle")
        return self.page

    def close(self) -> None:
        self.ctx.close()


@pytest.fixture
def page(browser: Any, server: str) -> Iterator[Page]:
    p = Page(browser, server, VIEWPORTS["desktop"])
    yield p
    assert not p.errors, p.errors
    p.close()


def _shot(pg: Any, name: str) -> None:
    out = os.environ.get("KNOTRAIL_SCREENSHOTS")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(Path(out) / f"{name}.png"), full_page=True)


@pytest.mark.parametrize("vp", list(VIEWPORTS))
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_page_renders_without_errors_or_overflow(
    browser: Any, server: str, vp: str, scheme: str
) -> None:
    p = Page(browser, server, VIEWPORTS[vp], scheme)
    try:
        for route in PAGES:
            pg = p.go(route)
            pg.wait_for_timeout(300)
            assert pg.locator("#main").inner_text().strip(), route
            assert "Something went wrong" not in pg.locator("#main").inner_text(), route
            overflow = pg.evaluate(
                "document.documentElement.scrollWidth - document.documentElement.clientWidth"
            )
            assert overflow <= 1, f"{route} overflows horizontally by {overflow}px at {vp}"
            if scheme == "light" or vp == "desktop":
                _shot(pg, f"{route.replace('/', '_')}-{vp}-{scheme}")
        assert not p.errors, p.errors
    finally:
        p.close()


def test_every_number_on_the_overview_names_its_evidence_kind(page: Page) -> None:
    pg = page.go("overview")
    strip = pg.locator(".evidence-strip .cell")
    assert strip.count() == 5
    kinds = [strip.nth(i).locator(".ev").inner_text().strip().lower() for i in range(5)]
    assert kinds == ["scripted", "simulated", "replay", "live", "exact"]
    assert strip.nth(3).locator(".n").inner_text().strip() == "0"  # no live run exists
    pg.wait_for_selector('[data-slot="hero"] svg .rm-node')


def test_playground_runs_real_scripted_runs_and_shows_their_recorded_outcomes(page: Page) -> None:
    pg = page.go("playground")
    form = pg.locator('[data-slot="form"]')
    form.locator('input[name="condition"][value="C1"]').check()
    for cfg in ("R", "S+V", "D", "D+V", "D+K", "D+V+K"):
        box = form.locator(f'input[name="configs"][value="{cfg}"]')
        box.set_checked(cfg in ("D", "D+V+K"))
    btn = form.locator('[data-act="run"]')
    assert btn.inner_text() == "Run 2 scripted runs"
    with pg.expect_response("**/api/playground/run") as resp:
        btn.click()
    batch = resp.value.json()
    pg.wait_for_selector(f"text=batch {batch['batch']}")
    pg.wait_for_function("document.querySelectorAll('.ocard').length === 2")
    pg.wait_for_selector('[data-slot="swim"] svg .smark')
    cards = pg.locator(".ocard")
    for i, r in enumerate(batch["runs"]):
        assert cards.nth(i).locator(".cfg").inner_text() == r["config"]
        label = {"correct": "Correct", "silent_wrong": "Silent wrong", "abstained": "Abstained"}
        assert label[r["score"]["outcome"]] in cards.nth(i).inner_text()
    # the inspector steps through the selected run
    pg.wait_for_selector('[data-slot="inspect"] .railmap svg .rm-node')
    pos = pg.locator('[data-slot="inspect"] .pos')
    before = pos.inner_text()
    pg.locator('[data-slot="inspect"] [data-p="start"]').click()
    assert pos.inner_text() != before and pos.inner_text().startswith("1 /")
    pg.locator('[data-slot="inspect"] [data-p="next"]').click()
    assert not pos.inner_text().startswith("1 /")
    # clicking a timeline mark selects that lane
    pg.locator('[data-slot="swim"] .smark').first.click()
    pg.wait_for_selector(".ocard.on")
    _shot(pg.locator("body").page, "playground-after-run")


def test_policy_lab_recomputes_exactly_and_explains_the_decision(page: Page) -> None:
    pg = page.go("playground/policy")
    pg.wait_for_selector(".policy-table tbody tr")
    assert pg.locator(".policy-table tbody tr").count() == 9
    assert "EXACT" in pg.locator(".banner").first.inner_text().upper()
    with pg.expect_response("**/api/playground/policy") as resp:
        pg.locator('[data-preset="maxgain"]').click()
    res = resp.value.json()
    pg.wait_for_timeout(200)
    best_row = pg.locator(".policy-table tbody tr").first
    best = min(res["outcomes"], key=lambda n: res["outcomes"][n]["loss"])
    assert best_row.get_attribute("data-pol") == best
    # pick the projection: the tree and title follow
    with pg.expect_response("**/api/playground/policy"):
        pg.locator('tr[data-pol="projection"]').click()
    pg.wait_for_selector("text=Decision tree: History-independent optimum")
    nodes = pg.locator('[data-slot="tree"] .tnode')
    assert nodes.count() >= 3
    nid = nodes.nth(1).get_attribute("data-id")
    nodes.nth(1).click()
    text = pg.locator('[data-slot="node"]').inner_text()
    assert f"node {nid}" in text.lower() and "History:" in text
    # a slider change triggers a new exact computation
    with pg.expect_response("**/api/playground/policy") as resp2:
        pg.locator('input[name="sigma"]').fill("0.5")
    assert resp2.value.json()["truth"]["sigma"] == pytest.approx(0.5)


def test_executions_filters_opens_a_run_and_replays_it(page: Page) -> None:
    pg = page.go("executions")
    items = pg.locator(".runitem")
    n = items.count()
    assert n >= 3
    pg.locator('[data-f="q"]').fill("D+K")
    assert 0 < items.count() < n
    pg.locator('[data-f="q"]').fill("")
    items.first.click()
    pg.wait_for_selector(".railmap svg .rm-node")
    assert "hash chain verified" in pg.locator(".run-head").inner_text()
    pg.locator('.railmap .rm-node[data-kind="metric"]').first.click()
    assert "Key" in pg.locator('[data-slot="inspector"]').inner_text()
    for tab in ("controller", "context", "hidden", "log", "score"):
        pg.locator(f'[data-tab="{tab}"]').click()
        assert pg.locator(f'[data-pane="{tab}"]').inner_text().strip()
    pg.locator('[data-act="replay"]').click()
    pg.wait_for_selector("text=identical to the original")


def test_theme_toggle_and_evidence_dialog(page: Page) -> None:
    pg = page.go("overview")
    pg.locator("#theme-btn").click()
    first = pg.evaluate("document.documentElement.dataset.theme")
    pg.locator("#theme-btn").click()
    assert pg.evaluate("document.documentElement.dataset.theme") != first
    pg.locator("#evidence-btn").click()
    assert pg.locator("#evidence-dialog .ev-def").count() == 5
    pg.locator("#evidence-dialog button").click()


def test_guided_demo_runs_end_to_end(page: Page) -> None:
    pg = page.go("overview")
    pg.locator("#tour-btn").click()
    tour = pg.locator("#tour")
    for _ in range(12):
        pg.wait_for_timeout(400)
        assert not tour.locator('[data-slot="msg"]').inner_text().strip()
        act = tour.locator('[data-t="act"]')
        if act.count():
            act.click()
            pg.wait_for_function("!document.querySelector('#tour [data-t=\"act\"]')", timeout=30000)
            continue
        nxt = tour.locator('[data-t="next"]')
        if nxt.inner_text() == "Finish":
            nxt.click()
            break
        nxt.click()
    assert tour.is_hidden()


def test_internal_links_point_at_known_workspaces(page: Page) -> None:
    known = {"overview", "playground", "executions", "experiments", "research"}
    for route in PAGES:
        pg = page.go(route)
        hrefs = pg.eval_on_selector_all(
            "a[href^='#/']", "els => els.map(e => e.getAttribute('href'))"
        )
        for h in hrefs:
            assert h.split("/")[1] in known, (route, h)
