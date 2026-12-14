// KnotRail UI shell: hash router over five workspaces, theme, evidence dialog, guided demo.

import { $, $$, esc, cached, setKindText, kindBadge, hideTip } from "./core.js";
import { renderOverview } from "./overview.js";
import { renderPlayground } from "./playground.js";
import { renderExecutions } from "./executions.js";
import { renderExperiments } from "./experiments.js";
import { renderResearch } from "./research.js";
import { startTour } from "./tour.js";

const VIEWS = { overview: renderOverview, playground: renderPlayground, executions: renderExecutions, experiments: renderExperiments, research: renderResearch };
const TITLES = { overview: "Overview", playground: "Recovery Playground", executions: "Executions", experiments: "Experiments", research: "Research" };

export function parseHash() {
  const h = location.hash.replace(/^#\/?/, "");
  const [ws, ...rest] = h.split("/");
  return { ws: VIEWS[ws] ? ws : "overview", rest: rest.map(decodeURIComponent) };
}

let current = null;
async function route() {
  hideTip();
  const { ws, rest } = parseHash();
  $$(".workspaces a").forEach((a) => a.classList.toggle("on", a.dataset.ws === ws));
  $$(".workspaces a").forEach((a) => (a.dataset.ws === ws ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  document.title = `${TITLES[ws]} · KnotRail`;
  const main = $("#main");
  const same = current && current.ws === ws && current.handle && current.handle.update;
  try {
    if (same) { await current.handle.update(rest); return; }
    main.innerHTML = `<div class="loading">Loading…</div>`;
    const handle = await VIEWS[ws](main, rest);
    current = { ws, handle };
    if (!same) window.scrollTo(0, 0);
  } catch (e) {
    console.error(e);
    main.innerHTML = `<div class="page"><div class="card"><h2>Something went wrong</h2><p class="error">${esc(e.message)}</p><p class="muted">The server may have stopped. Start it with <code>uv run knotrail ui</code> and reload.</p></div></div>`;
  }
}

function toggleTheme() {
  const r = document.documentElement;
  const dark = r.dataset.theme ? r.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  r.dataset.theme = dark ? "light" : "dark";
  try { localStorage.setItem("knotrail-theme", r.dataset.theme); } catch (e) { /* private mode */ }
  window.dispatchEvent(new Event("themechange"));
}

async function boot() {
  const meta = await cached("/api/meta");
  setKindText(meta.evidence_kinds);
  $("#evidence-list").innerHTML = Object.entries(meta.evidence_kinds).map(([k, v]) => `<div class="ev-def"><div>${kindBadge(k, "lg")}</div><div>${esc(v.text)}</div></div>`).join("");
  $("#evidence-btn").addEventListener("click", () => $("#evidence-dialog").showModal());
  $("#theme-btn").addEventListener("click", toggleTheme);
  $("#tour-btn").addEventListener("click", () => startTour());
  window.addEventListener("hashchange", route);
  await route();
}

boot().catch((e) => { $("#main").innerHTML = `<div class="page"><div class="card"><h2>Cannot reach the KnotRail server</h2><p class="error">${esc(e.message)}</p></div></div>`; });
