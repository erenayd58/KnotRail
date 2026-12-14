// Executions: every recorded event store, filterable by evidence kind, origin and outcome,
// and the detail view of one run.

import { $, esc, fmt, api, ago, kindBadge, outcomeChip, OUTCOME, KIND_LABEL, cached, invalidate } from "./core.js";
import { renderHarnessRun, renderPilotRun, metaP } from "./runview.js";

const GROUP_LABEL = { playground: "Playground", demo: "Demo", bench: "Scripted bench", pilot: "Pilot", replay: "Replay", runs: "Top level" };
const st = { kind: "", group: "", outcome: "", q: "", collapsed: false, runs: [] };

export async function renderExecutions(main, rest) {
  invalidate("/api/runs");
  st.runs = await cached("/api/runs");
  main.innerHTML = `<div class="exec ${st.collapsed ? "collapsed" : ""}" data-slot="exec">
    <aside class="runlist" aria-label="Recorded runs">
      <div class="filters">
        <div class="row"><h3 style="margin:0">Recorded runs</h3><span class="spacer"></span><button class="btn ghost sm" data-act="refresh" title="Reload the list">Refresh</button></div>
        <input type="search" placeholder="Search run id, config, fault…" data-f="q" value="${esc(st.q)}" aria-label="Search runs">
        <div class="row" data-f="kind"></div>
        <div class="row"><select data-f="group" aria-label="Origin"></select><select data-f="outcome" aria-label="Outcome"></select></div>
      </div>
      <div class="items" data-slot="items"></div>
    </aside>
    <div class="exec-main"><div class="page" data-slot="detail"></div></div>
  </div>`;
  const exec = main.querySelector('[data-slot="exec"]');
  const f = (k) => main.querySelector(`[data-f="${k}"]`);
  const kinds = count(st.runs, (r) => r.model_kind || r.type);
  f("kind").innerHTML = [["", "All", st.runs.length], ...Object.entries(kinds).map(([k, n]) => [k, KIND_LABEL[k] || k, n])]
    .map(([k, l, n]) => `<button class="chipbtn ${st.kind === k ? "on" : ""}" data-k="${esc(k)}">${esc(l)}<span class="c">${n}</span></button>`).join("");
  const groups = count(st.runs, (r) => r.group);
  f("group").innerHTML = `<option value="">All origins</option>` + Object.entries(groups).map(([g, n]) => `<option value="${esc(g)}" ${st.group === g ? "selected" : ""}>${esc(GROUP_LABEL[g] || g)} (${n})</option>`).join("");
  const outs = count(st.runs.filter((r) => r.type === "harness"), (r) => r.outcome || "unfinished");
  f("outcome").innerHTML = `<option value="">All outcomes</option>` + Object.entries(outs).map(([o, n]) => `<option value="${esc(o)}" ${st.outcome === o ? "selected" : ""}>${esc(OUTCOME[o]?.[1] || o)} (${n})</option>`).join("");
  f("kind").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { st.kind = b.dataset.k; f("kind").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); drawList(); }));
  f("group").addEventListener("change", () => { st.group = f("group").value; drawList(); });
  f("outcome").addEventListener("change", () => { st.outcome = f("outcome").value; drawList(); });
  f("q").addEventListener("input", () => { st.q = f("q").value; drawList(); });
  main.querySelector('[data-act="refresh"]').addEventListener("click", () => { invalidate("/api/runs"); renderExecutions(main, rest); });

  let selected = rest[0] || null;
  function drawList() {
    const q = st.q.toLowerCase();
    const rows = st.runs.filter((r) => (!st.kind || (r.model_kind || r.type) === st.kind) && (!st.group || r.group === st.group) && (!st.outcome || (r.outcome || "unfinished") === st.outcome)
      && (!q || [r.run_id, r.path, r.label, r.condition, r.fault_type, r.outcome].join(" ").toLowerCase().includes(q)));
    const byGroup = new Map();
    for (const r of rows) { if (!byGroup.has(r.group)) byGroup.set(r.group, []); byGroup.get(r.group).push(r); }
    const order = ["playground", "demo", "replay", "pilot", "bench", "runs"];
    const gs = [...byGroup.keys()].sort((a, b) => (order.indexOf(a) + 99) % 99 - (order.indexOf(b) + 99) % 99);
    main.querySelector('[data-slot="items"]').innerHTML = gs.map((g) => {
      const list = byGroup.get(g).sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
      return `<div class="grp"><span>${esc(GROUP_LABEL[g] || g)}</span><span>${list.length}</span></div>` + list.slice(0, 300).map((r) => `
        <button class="runitem ${selected === r.path ? "on" : ""}" data-path="${esc(r.path)}">
          <div class="id">${esc(r.run_id || r.path)}</div>
          <div class="meta">${kindBadge(r.model_kind || "unknown")}${r.label ? `<span class="tag">${esc(r.label)}</span>` : ""}${r.condition ? `<span>${esc(r.condition)}</span>` : ""}
            ${r.type === "harness" ? `<span class="dot" style="background:${dotColor(r.outcome)}" title="${esc(r.outcome || "unfinished")}"></span><span>${esc(OUTCOME[r.outcome]?.[1] || "unfinished")}</span>` : ""}${r.type === "unreadable" ? `<span class="error">unreadable</span>` : ""}</div>
        </button>`).join("");
    }).join("") || `<p class="faint small" style="padding:16px">No runs match these filters.</p>`;
    main.querySelectorAll(".runitem").forEach((b) => b.addEventListener("click", () => { location.hash = "#/executions/" + encodeURIComponent(b.dataset.path); }));
  }

  async function show(path) {
    selected = path;
    main.querySelectorAll(".runitem").forEach((b) => b.classList.toggle("on", b.dataset.path === path));
    const det = main.querySelector('[data-slot="detail"]');
    if (!path) { drawIndex(det); return; }
    det.innerHTML = `<div class="row" style="margin-bottom:8px"><button class="btn ghost sm" data-act="collapse">${st.collapsed ? "Show run list" : "Hide run list"}</button><a class="btn ghost sm" href="#/executions">All runs</a></div><div data-slot="run"><div class="loading">Loading ${esc(path)}…</div></div>`;
    det.querySelector('[data-act="collapse"]').addEventListener("click", (e) => { st.collapsed = !st.collapsed; exec.classList.toggle("collapsed", st.collapsed); e.target.textContent = st.collapsed ? "Show run list" : "Hide run list"; });
    try {
      const [run, meta] = await Promise.all([api("/api/run?path=" + encodeURIComponent(path)), metaP()]);
      if (selected !== path) return;
      const host = det.querySelector('[data-slot="run"]');
      if (run.type === "pilot") renderPilotRun(host, run); else renderHarnessRun(host, run, { meta });
    } catch (e) { det.querySelector('[data-slot="run"]').innerHTML = `<div class="card"><p class="error">${esc(e.message)}</p></div>`; }
  }

  function drawIndex(det) {
    const recent = [...st.runs].filter((r) => r.type !== "unreadable").sort((a, b) => (b.mtime || 0) - (a.mtime || 0)).slice(0, 12);
    det.innerHTML = `<div class="page-head"><div><div class="eyebrow">Executions</div><h1>Recorded runs</h1><p class="lede">Each run is one append-only, hash-chained event log. Open one to replay it step by step: the rail map shows how a faulted read propagates, what the verifier rejected, what the controller decided and what was invalidated.</p></div></div>
      <div class="card"><div class="card-head"><div><h3>Most recent</h3><p>Runs started from the Playground appear here too. Experiment folders (bench, pilot) are aggregated in <a href="#/experiments">Experiments</a>.</p></div></div>
      <div class="table-wrap"><table><thead><tr><th>Run</th><th>Kind</th><th>Config</th><th>Condition</th><th>Shape</th><th>Outcome</th><th class="r">Events</th><th>Modified</th></tr></thead><tbody>
      ${recent.map((r) => `<tr class="click" data-path="${esc(r.path)}"><td class="mono">${esc(r.run_id)}</td><td>${kindBadge(r.model_kind || "unknown")}</td><td>${esc(r.label || "")}</td><td>${esc(r.condition || "")}${r.fault_type && ["C1", "fault"].includes(r.condition) ? ` <span class="faint xs">${esc(r.fault_type)}</span>` : ""}</td><td>${r.structure ? esc(r.structure) + " · d" + esc(r.depth) : ""}</td><td>${r.type === "harness" ? outcomeChip(r.outcome || "unfinished") : ""}</td><td class="r">${fmt(r.events)}</td><td class="nowrap">${esc(ago(r.mtime))}</td></tr>`).join("")}
      </tbody></table></div></div>`;
    det.querySelectorAll("tr.click").forEach((tr) => tr.addEventListener("click", () => { location.hash = "#/executions/" + encodeURIComponent(tr.dataset.path); }));
  }

  drawList();
  await show(selected);
  return { update: async (r) => { await show(r[0] || null); } };
}

function count(xs, key) { const out = {}; for (const x of xs) { const k = key(x) || "unknown"; out[k] = (out[k] || 0) + 1; } return out; }
function dotColor(o) { return { correct: "var(--good)", silent_wrong: "var(--critical)", abstained: "var(--warning)" }[o] || "var(--neutral)"; }
