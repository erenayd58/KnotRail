// The rail map: a run's provenance drawn as one rail per company.
// Columns are stages; a stage's metric for a company sits on that company's rail; the
// selection ("gate") after each stage admits some rails into the next stage. Facts are folded
// into the metric they feed. Everything is replayed from the event log up to a chosen event.

import { esc, fmt, RECORD_STATUS, showTip, hideTip } from "./core.js";

const PRIORITY = { active: 0, proposed: 1, suspended: 2, invalidated: 3, rejected: 4, superseded: 5 };

/** Fold events up to ``seq`` into a provenance model. */
export function buildModel(events, seq = Infinity) {
  const m = {
    task: null, obs: new Map(), recs: new Map(), faulted: new Map(), touches: new Map(),
    invalidatedSources: new Set(), lastSeq: 0,
  };
  const pending = new Map(); // pair -> fault waiting for its read
  const touch = (id, s) => { if (!m.touches.has(id)) m.touches.set(id, []); m.touches.get(id).push(s); };
  for (const e of events) {
    if (e.seq > seq) break;
    m.lastSeq = e.seq;
    const d = e.data || {};
    switch (e.type) {
      case "run_started": m.task = d.task; break;
      case "fault_injected": pending.set(d.pair, { ...d, seq: e.seq }); break;
      case "tool_read": {
        if (!d.obs_id) break;
        const pair = `${d.company}/${d.statement}`;
        const o = { id: d.obs_id, kind: "observation", company: d.company, statement: d.statement, doc: d.table?.document_id, seq: e.seq, status: "active" };
        if (pending.has(pair)) { o.fault = pending.get(pair); pending.delete(pair); m.faulted.set(o.id, o.fault); }
        m.obs.set(o.id, o); touch(o.id, e.seq); break;
      }
      case "record_proposed": {
        const r = d.record;
        m.recs.set(r.record_id, { ...r, seq: e.seq, verdicts: [], status: r.status || "proposed" });
        touch(r.record_id, e.seq); break;
      }
      case "verdict": { const id = d.verdict?.record_id; if (m.recs.has(id)) { m.recs.get(id).verdicts.push({ seq: e.seq, ...d.verdict }); touch(id, e.seq); } break; }
      case "record_status": { const r = m.recs.get(d.record_id); if (r) { r.status = d.status; r.reason = d.reason; touch(r.record_id, e.seq); } break; }
      case "record_flagged": { const r = m.recs.get(d.record_id); if (r) { r.flags = [...(r.flags || []), d.flag]; touch(r.record_id, e.seq); } break; }
      case "invalidation":
        for (const id of d.invalidated || []) { const r = m.recs.get(id); if (r) { r.status = "invalidated"; r.reason = `invalidated from ${d.root} (${d.reason})`; touch(id, e.seq); } }
        for (const id of d.suspended || []) { const r = m.recs.get(id); if (r) { r.status = "suspended"; r.reason = `suspended: admitted by an invalidated selection (${d.reason})`; touch(id, e.seq); } }
        for (const id of d.sources || []) { const o = m.obs.get(id); if (o) { o.status = "invalidated"; touch(id, e.seq); } m.invalidatedSources.add(id); }
        break;
      case "reactivated":
        for (const [id, parent] of Object.entries(d.rewired || {})) {
          const r = m.recs.get(id); if (!r) continue;
          r.status = "active"; r.reason = `reactivated under ${parent}`;
          r.deps = (r.deps || []).map((dp) => (dp.kind === "scope" ? { parent, kind: "scope" } : dp));
          touch(id, e.seq);
        }
        break;
      default: break;
    }
  }
  // edges and closures
  m.children = new Map();
  for (const r of m.recs.values()) for (const dp of r.deps || []) {
    if (!m.children.has(dp.parent)) m.children.set(dp.parent, []);
    m.children.get(dp.parent).push({ id: r.record_id, kind: dp.kind });
  }
  m.contaminated = descendants(m, [...m.faulted.keys()], true);
  return m;
}

export function descendants(m, roots, valueOnly = false) {
  const out = new Set(roots), stack = [...roots];
  while (stack.length) {
    const id = stack.pop();
    for (const c of m.children.get(id) || []) if ((!valueOnly || c.kind === "value") && !out.has(c.id)) { out.add(c.id); stack.push(c.id); }
  }
  return out;
}
export function ancestors(m, id) {
  const out = new Set([id]), stack = [id];
  while (stack.length) {
    const r = m.recs.get(stack.pop());
    for (const dp of r?.deps || []) if (!out.has(dp.parent)) { out.add(dp.parent); stack.push(dp.parent); }
  }
  return out;
}

/** The node a fact folds into: the metric that consumes it (or itself). */
function displayId(m, id) {
  const r = m.recs.get(id);
  if (r && r.kind === "fact") {
    const users = (m.children.get(id) || []).map((c) => m.recs.get(c.id)).filter((x) => x && x.kind === "metric");
    if (users.length) return users.sort((a, b) => (PRIORITY[a.status] ?? 9) - (PRIORITY[b.status] ?? 9))[0].record_id;
  }
  return id;
}

// ------------------------------------------------------------------ layout

const G = { label: 70, src: 170, cell: 136, gate: 44, row: 38, head: 62, pill: 120, pillH: 26 };

export function layout(m, { showDead = false } = {}) {
  const stages = m.task?.stages || [];
  const S = Math.max(stages.length, ...[...m.recs.values()].map((r) => r.stage || 0), 1);
  const companies = new Set(stages[0]?.given_companies || []);
  for (const r of m.recs.values()) if (r.company) companies.add(r.company);
  for (const o of m.obs.values()) companies.add(o.company);
  const rows = [...companies].sort();
  const rowY = new Map(rows.map((c, i) => [c, G.head + i * G.row + G.row / 2]));
  const stageX = (s) => G.label + G.src + (s - 1) * (G.cell + G.gate);
  const gateX = (s) => stageX(s) + G.cell + G.gate / 2;
  const cells = new Map(); // `${s}|${c}` -> {primary, all}
  const sels = new Map(); // stage -> [selection records]
  for (const r of m.recs.values()) {
    if (r.kind === "metric") {
      const k = `${r.stage}|${r.company}`;
      if (!cells.has(k)) cells.set(k, []);
      cells.get(k).push(r);
    } else if (r.kind === "selection") {
      if (!sels.has(r.stage)) sels.set(r.stage, []);
      sels.get(r.stage).push(r);
    }
  }
  const cellList = [];
  for (const [k, list] of cells) {
    list.sort((a, b) => (PRIORITY[a.status] ?? 9) - (PRIORITY[b.status] ?? 9) || b.seq - a.seq);
    const [s, c] = k.split("|");
    const primary = list[0];
    if (!showDead && ["rejected", "superseded"].includes(primary.status)) continue;
    cellList.push({ stage: +s, company: c, primary, all: list, x: stageX(+s) + 8, y: rowY.get(c) });
  }
  const gates = [];
  for (const [s, list] of sels) {
    list.sort((a, b) => (PRIORITY[a.status] ?? 9) - (PRIORITY[b.status] ?? 9) || b.seq - a.seq);
    const sel = list[0];
    const fed = cellList.filter((c) => c.stage === s).map((c) => rowY.get(c.company));
    const admitted = new Set(sel.payload?.companies || []);
    for (const c of admitted) if (rowY.has(c)) fed.push(rowY.get(c));
    if (!fed.length) continue;
    gates.push({ stage: s, sel, all: list, admitted, x: gateX(s), y0: Math.min(...fed) - 14, y1: Math.max(...fed) + 14 });
  }
  const obsByRow = new Map();
  for (const o of m.obs.values()) { if (!obsByRow.has(o.company)) obsByRow.set(o.company, []); obsByRow.get(o.company).push(o); }
  const width = stageX(S) + G.cell + G.gate + 24;
  const height = G.head + rows.length * G.row + 20;
  return { G, S, stages, rows, rowY, stageX, gateX, cells: cellList, gates, obsByRow, width, height };
}

// ------------------------------------------------------------------ drawing

function pillFill(status) {
  return { invalidated: "var(--serious-wash)", suspended: "var(--warning-wash)", rejected: "var(--critical-wash)" }[status] || "var(--surface)";
}

export function drawRailMap(svg, m, L, opts = {}) {
  const { focus = null, traceFault = false, zoom = 1 } = opts;
  const { G: g, rows, rowY, stageX, gateX } = L;
  let focusSet = null;
  if (focus) {
    focusSet = new Set([...ancestors(m, focus), ...descendants(m, [focus])]);
  } else if (traceFault && m.faulted.size) {
    focusSet = new Set([...m.contaminated]);
  }
  const inFocus = (id) => !focusSet || focusSet.has(id);
  const dimOf = (ids) => (focusSet && !ids.some((id) => focusSet.has(id)) ? "rm-dim" : "");
  const parts = [];

  // stage headers
  parts.push(`<text x="${g.label}" y="24" font-weight="600" font-size="12.5" fill="var(--ink)">Sources</text><text x="${g.label}" y="41" font-size="11" fill="var(--ink-3)">observations per company</text>`);
  for (let s = 1; s <= L.S; s++) {
    const st = L.stages.find((x) => x.index === s) || {};
    parts.push(`<text x="${stageX(s) + 8}" y="24" font-weight="600" font-size="12.5" fill="var(--ink)">Stage ${s}</text>
      <text x="${stageX(s) + 8}" y="41" font-size="11" fill="var(--ink-3)">${esc(st.metric || "")}${st.keep ? ` · keep ${st.keep}` : ""}</text>`);
  }
  // rails
  for (const c of rows) {
    const y = rowY.get(c);
    const mine = L.cells.filter((x) => x.company === c);
    const last = Math.max(0, ...mine.map((x) => x.stage));
    const x1 = last ? stageX(last) + 8 : g.label + g.src - 10;
    parts.push(`<text x="${g.label - 12}" y="${y + 4}" text-anchor="end" font-size="12" font-family="var(--mono)" fill="var(--ink-2)">${esc(c)}</text>`);
    parts.push(`<line x1="${g.label}" x2="${x1}" y1="${y}" y2="${y}" stroke="var(--line-strong)" stroke-width="1.5" class="${focusSet ? "rm-dim" : ""}"/>`);
  }
  // gates
  for (const gt of L.gates) {
    const st = RECORD_STATUS[gt.sel.status] || RECORD_STATUS.proposed;
    const cont = m.contaminated.has(gt.sel.record_id);
    const dim = dimOf([gt.sel.record_id]);
    parts.push(`<g class="rm-node ${dim}" data-id="${esc(gt.sel.record_id)}" data-kind="gate">
      <rect x="${gt.x - 7}" y="${gt.y0}" width="14" height="${gt.y1 - gt.y0}" rx="7" fill="var(--surface-2)" stroke="${gt.sel.status === "active" ? "var(--ink)" : st[0]}" stroke-width="${gt.sel.status === "active" ? 1.5 : 2.2}" ${cont ? 'stroke-dasharray="4 3"' : ""}/>
      ${rows.filter((c) => L.cells.some((x) => x.stage === gt.stage && x.company === c) || gt.admitted.has(c)).map((c) => {
        const y = rowY.get(c), on = gt.admitted.has(c);
        return on ? `<circle cx="${gt.x}" cy="${y}" r="5.5" fill="var(--ink)" stroke="var(--surface)" stroke-width="2"/>` : `<circle cx="${gt.x}" cy="${y}" r="4" fill="var(--surface)" stroke="var(--ink-3)" stroke-width="1.5"/>`;
      }).join("")}
      <rect x="${gt.x - 12}" y="${gt.y0}" width="24" height="${gt.y1 - gt.y0}" fill="transparent"/></g>`);
  }
  // rail segments between pills and gates (admitted rails continue to the next stage)
  for (const cell of L.cells) {
    const y = cell.y, gate = L.gates.find((x) => x.stage === cell.stage);
    if (gate) parts.push(`<line x1="${cell.x + g.pill}" x2="${gate.x - 7}" y1="${y}" y2="${y}" stroke="var(--line-strong)" stroke-width="1.5" class="${dimOf([cell.primary.record_id])}"/>`);
    const prev = L.gates.find((x) => x.stage === cell.stage - 1);
    if (prev && prev.admitted.has(cell.company)) parts.push(`<line x1="${prev.x + 7}" x2="${cell.x}" y1="${y}" y2="${y}" stroke="var(--ink)" stroke-width="1.5" class="${dimOf([cell.primary.record_id])}"/>`);
  }
  const obsPos = new Map();
  for (const [c, list] of L.obsByRow) list.forEach((o, i) => obsPos.set(o.id, { x: g.label + 6 + Math.min(i, 5) * 32, y: rowY.get(c) }));
  // lineage edges for the focused set
  if (focusSet) {
    const pos = (id) => {
      const o = m.obs.get(id);
      if (o) { const p = obsPos.get(id); return p ? { x: p.x + 12, y: p.y } : null; }
      const r = m.recs.get(id);
      if (!r) return null;
      if (r.kind === "selection") { const gt = L.gates.find((x) => x.stage === r.stage); return gt ? { x: gt.x, y: (gt.y0 + gt.y1) / 2, gate: gt } : null; }
      const cell = L.cells.find((x) => x.stage === r.stage && x.company === r.company);
      return cell ? { x: cell.x, y: cell.y, cell } : null;
    };
    const seen = new Set();
    for (const id of focusSet) {
      const r = m.recs.get(id); if (!r) continue;
      for (const dp of r.deps || []) {
        if (!focusSet.has(dp.parent)) continue;
        const a = pos(displayId(m, dp.parent)), b = pos(displayId(m, id));
        if (!a || !b) continue;
        let ax = a.x, ay = a.y, bx = b.x, by = b.y;
        if (a.cell) ax = a.x + g.pill;
        if (a.gate) ay = b.y; // a gate feeds the row it admits
        if (b.gate) { by = a.y; bx = b.x - 7; }
        const key = `${ax},${ay},${bx},${by}`;
        if (seen.has(key) || (ax === bx && ay === by)) continue;
        seen.add(key);
        const lift = Math.min(40, 8 + Math.abs(bx - ax) / 14);
        const d = ay === by ? `M${ax},${ay} C${ax + 30},${ay - lift} ${bx - 30},${by - lift} ${bx},${by}` : `M${ax},${ay} C${(ax + bx) / 2},${ay} ${(ax + bx) / 2},${by} ${bx},${by}`;
        parts.push(`<path d="${d}" fill="none" stroke="var(--accent)" stroke-width="1.6" ${dp.kind === "scope" ? 'stroke-dasharray="4 3"' : ""} opacity=".9"/>`);
      }
    }
  }
  // observations
  for (const [c, list] of L.obsByRow) {
    const y = rowY.get(c);
    list.slice(0, 5).forEach((o, i) => {
      const x = g.label + 6 + i * 32;
      const fault = m.faulted.has(o.id), inval = o.status === "invalidated";
      parts.push(`<g class="rm-node ${dimOf([o.id])}" data-id="${esc(o.id)}" data-kind="obs">
        <rect class="pill" x="${x}" y="${y - 10}" width="28" height="20" rx="4" fill="${inval ? "var(--serious-wash)" : fault ? "var(--critical-wash)" : "var(--surface-2)"}" stroke="${fault ? "var(--critical)" : inval ? "var(--serious)" : "var(--line-strong)"}" stroke-width="${fault ? 2 : 1}"/>
        <text x="${x + 14}" y="${y + 4}" text-anchor="middle" font-size="10.5" font-family="var(--mono)" fill="var(--ink)">${esc(o.statement)}</text>
        ${fault ? `<path d="M${x + 24} ${y - 15} l-4 6 h3 l-2 5 5 -7 h-3 l2 -4z" fill="var(--critical)" stroke="var(--surface)" stroke-width=".8"/>` : ""}</g>`);
    });
    if (list.length > 5) parts.push(`<text x="${g.label + 6 + 5 * 32}" y="${y + 4}" font-size="11" fill="var(--ink-3)">+${list.length - 5}</text>`);
  }
  // metric pills
  for (const cell of L.cells) {
    const r = cell.primary, st = RECORD_STATUS[r.status] || RECORD_STATUS.proposed;
    const cont = m.contaminated.has(r.record_id);
    const extra = cell.all.length - 1;
    const dim = dimOf(cell.all.map((x) => x.record_id).concat(factsOf(m, r)));
    parts.push(`<g class="rm-node ${dim}" data-id="${esc(r.record_id)}" data-kind="metric">
      <rect class="pill" x="${cell.x}" y="${cell.y - g.pillH / 2}" width="${g.pill}" height="${g.pillH}" rx="6" fill="${pillFill(r.status)}" stroke="${cont ? "var(--critical)" : r.record_id === focus ? "var(--accent)" : "var(--line-strong)"}" stroke-width="${cont || r.record_id === focus ? 2 : 1}" ${cont ? 'stroke-dasharray="4 3"' : ""}/>
      <rect x="${cell.x}" y="${cell.y - g.pillH / 2}" width="5" height="${g.pillH}" rx="2" fill="${st[0]}"/>
      <text x="${cell.x + 12}" y="${cell.y + 4}" font-size="12" font-family="var(--mono)" fill="var(--ink)">${esc(r.value === null || r.value === undefined ? "–" : fmt(r.value, 3))}</text>
      <text x="${cell.x + g.pill - 6}" y="${cell.y + 4}" font-size="10.5" text-anchor="end" fill="var(--ink-3)">${esc(r.record_id)}${extra ? ` +${extra}` : ""}</text></g>`);
  }
  const W = L.width, H = L.height;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("width", Math.round(W * zoom));
  svg.setAttribute("height", Math.round(H * zoom));
  svg.innerHTML = parts.join("");
}

function factsOf(m, r) { return (r.deps || []).filter((d) => m.recs.get(d.parent)?.kind === "fact").map((d) => d.parent); }

export function nodeTip(m, id) {
  const o = m.obs.get(id);
  if (o) {
    const f = m.faulted.get(id);
    return `<div class="t-h">${esc(o.id)} · observation</div>${esc(o.company)}/${esc(o.statement)} · ${esc(o.doc || "")}<br>status <b>${esc(o.status)}</b>${f ? `<br><b style="color:var(--critical-ink)">faulted read</b>: ${esc(f.kind)} in row ${esc(f.row)}` : ""}`;
  }
  const r = m.recs.get(id);
  if (!r) return esc(id);
  const facts = factsOf(m, r).map((fid) => m.recs.get(fid));
  return `<div class="t-h">${esc(r.record_id)} · ${esc(r.kind)} · ${esc(r.status)}</div><span class="mono">${esc(r.key)}</span>
    ${r.value !== null && r.value !== undefined ? `<br>value ${fmt(r.value, 6)}` : ""}
    ${r.payload?.companies ? `<br>admits ${esc(r.payload.companies.join(", "))}` : ""}
    ${facts.length ? `<br>${facts.length} facts: ${facts.map((f) => `${esc(f.payload?.row)}=${fmt(f.value, 0)}`).join(", ")}` : ""}
    ${m.contaminated.has(id) ? `<br><b style="color:var(--critical-ink)">derived from the faulted read</b>` : ""}
    ${r.reason ? `<br><span style="color:var(--ink-2)">${esc(r.reason.slice(0, 220))}</span>` : ""}`;
}

/** Interactive rail map component. Returns {update(seq), select(id)}. */
export function mountRailMap(host, events, { onSelect, onSeek } = {}) {
  host.innerHTML = `
    <div class="map-tools">
      <div class="legend">
        ${["active", "proposed", "suspended", "invalidated", "rejected"].map((k) => `<span><span class="sw" style="background:${RECORD_STATUS[k][0]}"></span>${k}</span>`).join("")}
        <span><span class="sw ring" style="border-color:var(--critical);border-style:dashed"></span>derived from a faulted read</span>
        <span><span class="sw" style="background:var(--ink);border-radius:50%"></span>admitted by selection</span>
      </div>
      <span class="spacer"></span>
      <label class="row xs"><input type="checkbox" data-opt="trace"> trace the fault</label>
      <label class="row xs"><input type="checkbox" data-opt="dead"> show rejected versions</label>
      <div class="seg" aria-label="Zoom"><button type="button" data-z="-">−</button><button type="button" data-z="fit">Fit</button><button type="button" data-z="+">+</button></div>
    </div>
    <div class="railmap"><svg role="img" aria-label="Provenance rail map"></svg></div>`;
  const svg = host.querySelector("svg");
  const st = { seq: Infinity, focus: null, trace: false, dead: false, zoom: null, m: null, L: null };
  const wrap = host.querySelector(".railmap");
  function render() {
    st.m = buildModel(events, st.seq);
    st.L = layout(st.m, { showDead: st.dead });
    if (st.zoom === null) st.zoom = Math.max(0.85, Math.min(1.25, (wrap.clientWidth - 4) / st.L.width || 1));
    drawRailMap(svg, st.m, st.L, { focus: st.focus, traceFault: st.trace, zoom: st.zoom });
    svg.querySelectorAll(".rm-node").forEach((g) => {
      g.addEventListener("mousemove", (e) => showTip(e, nodeTip(st.m, g.dataset.id)));
      g.addEventListener("mouseleave", hideTip);
      g.addEventListener("click", () => { st.focus = st.focus === g.dataset.id ? null : g.dataset.id; render(); onSelect && onSelect(st.focus, st.m); });
    });
  }
  host.querySelectorAll("[data-opt]").forEach((cb) => cb.addEventListener("change", () => { st[cb.dataset.opt] = cb.checked; if (cb.dataset.opt === "trace" && cb.checked) st.focus = null; render(); }));
  host.querySelectorAll("[data-z]").forEach((b) => b.addEventListener("click", () => {
    const z = b.dataset.z;
    st.zoom = z === "fit" ? Math.max(0.4, Math.min(1.6, (wrap.clientWidth - 4) / st.L.width)) : Math.max(0.4, Math.min(2.2, st.zoom * (z === "+" ? 1.2 : 1 / 1.2)));
    render();
  }));
  render();
  return {
    update(seq) { st.seq = seq; render(); },
    select(id) { st.focus = id; render(); onSelect && onSelect(id, st.m); },
    traceFault(on) { st.trace = on; host.querySelector('[data-opt="trace"]').checked = on; st.focus = null; render(); },
    get model() { return st.m; },
    onSeek,
  };
}
