// Detail view of one recorded run: a step-through player over the event log, the rail map,
// an inspector, and the controller, context, hidden-channel, event-log and score tabs.

import {
  $, $$, esc, fmt, pct, api, describe, isMajor, kindBadge, kindBanner, outcomeChip, statusChip,
  RECORD_STATUS, showTip, hideTip, toast, cached, invalidate,
} from "./core.js";
import { mountRailMap } from "./railmap.js";

const MINOR = new Set(["turn_committed", "notes_updated", "counter", "counter_reset"]);

export function turnsOf(events) {
  let turn = 0;
  return events.map((e) => { if (e.type === "llm_call") turn += 1; return Number.isInteger(e.data?.turn) ? e.data.turn : turn; });
}

export function runKind(run) {
  return run.type === "pilot" ? run.analysis?.backend_kind : run.manifest?.model_kind || "unknown";
}

function headerHTML(run, { compact }) {
  const spec = run.spec || {}, s = run.score || {}, man = run.manifest || {};
  const kind = runKind(run);
  return `
    <div class="run-head">
      <div style="min-width:0">
        <div class="eyebrow">${kindBadge(kind)} <span>${esc(run.group)} run</span></div>
        ${compact ? `<h3 class="mono" style="word-break:break-all">${esc(spec.run_id || run.path)}</h3>` : `<h1>${esc(spec.run_id || run.path)}</h1>`}
        <div class="chips">
          <span class="tag">${esc(man.harness_label)}</span><span class="tag">${esc(spec.condition)}</span>
          ${["C1", "fault"].includes(spec.condition) ? `<span class="tag">${esc(spec.fault_type)}</span>` : ""}
          <span class="tag">${esc(spec.structure)} · depth ${esc(spec.depth)}</span><span class="tag">family ${esc(spec.family_index)} · rep ${esc(spec.rep)}</span>
          ${run.chain_ok ? statusChip("good", "hash chain verified") : statusChip("critical", "hash chain BROKEN")}
        </div>
      </div>
      <div class="row">
        ${outcomeChip(s.outcome || "unfinished")}
        <button class="btn sm" data-act="replay" title="Re-run this run from its recorded responses (free; labelled REPLAY)">Replay from log</button>
        <a class="btn sm" href="/api/run?path=${encodeURIComponent(run.path)}" download="${esc((spec.run_id || "run") + ".json")}">Download events</a>
        ${compact ? `<a class="btn sm" href="#/executions/${encodeURIComponent(run.path)}">Open in Executions</a>` : ""}
      </div>
    </div>
    ${compact ? "" : kindBanner(kind)}
    <div data-slot="replay"></div>`;
}

function metricsHTML(run, calls) {
  const s = run.score || {};
  const tiles = [
    ["Decision accuracy", pct(s.decision_accuracy, 0), `${s.n_decisions ?? "–"} selections`],
    ["Cell accuracy", pct(s.cell_accuracy, 0), `${s.n_cells ?? "–"} cells`],
    ["Faults fired", fmt(s.faults_fired), "hidden channel"],
    ["Rejected records", fmt(s.rejections), s.shadow_rejections ? `shadow verifier: ${s.shadow_rejections}` : "by verifier R1–R6"],
    ["Controller decisions", fmt(s.controller_transitions), "rules T1–T12"],
    ["Invalidation vs oracle", s.invalidation ? (s.invalidation.matches_oracle ? "exact" : "differs") : "–", s.invalidation ? `${s.invalidation.n} records` : "no alarm"],
    ["Agent calls", fmt(s.llm_calls ?? calls.length), `${fmt(s.prompt_tokens)} prompt tokens`],
    ["Cost (USD)", fmt(s.cost_usd ?? 0, 4), runKind(run) === "live" ? "ledger" : "no paid call"],
  ];
  return `<div class="metrics">${tiles.map(([k, v, sub]) => `<div class="metric"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${esc(sub)}</div></div>`).join("")}</div>`;
}

export function renderHarnessRun(host, run, { compact = false, meta = null, startSeq = null } = {}) {
  const events = run.events;
  const turns = turnsOf(events);
  const calls = events.filter((e) => e.type === "llm_call");
  const lastSeq = events.length ? events[events.length - 1].seq : 1;
  const majorIdx = events.map((e, i) => (isMajor(e) ? i : -1)).filter((i) => i >= 0);
  const hidden = events.filter((e) => e.channel === "hidden");
  const ctrl = events.filter((e) => e.type === "controller");
  const tabs = [["story", "Story"], ["controller", `Controller <span class="count">${ctrl.length}</span>`], ["context", "Context"], ["hidden", `Hidden channel <span class="count">${hidden.length}</span>`], ["log", `Event log <span class="count">${events.length}</span>`], ["score", "Score"]];
  host.innerHTML = `${headerHTML(run, { compact })}${metricsHTML(run, calls)}
    <div class="tabs" role="tablist" style="margin-top:18px">${tabs.map(([k, l], i) => `<button role="tab" data-tab="${k}" class="${i ? "" : "on"}">${l}</button>`).join("")}</div>
    <div data-pane="story"></div><div data-pane="controller" hidden></div><div data-pane="context" hidden></div><div data-pane="hidden" hidden></div><div data-pane="log" hidden></div><div data-pane="score" hidden></div>`;
  const pane = (k) => host.querySelector(`[data-pane="${k}"]`);
  const drawn = new Set();
  const draw = {
    story: () => drawStory(pane("story"), run, { events, turns, lastSeq, majorIdx, startSeq }),
    controller: () => drawController(pane("controller"), run, ctrl, meta),
    context: () => drawContext(pane("context"), run, calls, meta),
    hidden: () => drawHidden(pane("hidden"), hidden),
    log: () => drawLog(pane("log"), events, turns),
    score: () => drawScore(pane("score"), run),
  };
  host.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => {
    host.querySelectorAll("[data-tab]").forEach((x) => x.classList.toggle("on", x === b));
    host.querySelectorAll("[data-pane]").forEach((p) => (p.hidden = p.dataset.pane !== b.dataset.tab));
    if (!drawn.has(b.dataset.tab)) { drawn.add(b.dataset.tab); draw[b.dataset.tab](); }
  }));
  drawn.add("story"); draw.story();
  bindReplay(host, run);
}

function bindReplay(host, run) {
  const btn = host.querySelector('[data-act="replay"]');
  if (!btn) return;
  btn.addEventListener("click", async () => {
    btn.disabled = true; btn.textContent = "Replaying…";
    const slot = host.querySelector('[data-slot="replay"]');
    try {
      const r = await api("/api/replay", { path: run.path });
      invalidate("/api/runs"); invalidate("/api/overview");
      slot.innerHTML = `<div class="banner">${kindBadge("replay")}<div>Replayed from this run's recorded responses: outcome <b>${esc(r.replay.outcome)}</b>, decision accuracy ${fmt(r.replay.decision_accuracy)}, ${fmt(r.replay.llm_calls)} calls — ${r.identical ? statusChip("good", "identical to the original") : statusChip("critical", "differs from the original")}. ${esc(r.note)} <a href="#/executions/${encodeURIComponent(r.path)}">Open the replay run</a></div></div>`;
      toast("Replay finished");
    } catch (e) { slot.innerHTML = `<div class="banner error">${esc(e.message)}</div>`; }
    finally { btn.disabled = false; btn.textContent = "Replay from log"; }
  });
}

// ------------------------------------------------------------------ story: player + map + inspector

function drawStory(el, run, { events, turns, lastSeq, majorIdx, startSeq }) {
  el.innerHTML = `
    <div class="player-bar" role="group" aria-label="Event player">
      <button class="btn sm icon" data-p="start" title="First event" aria-label="First event">⏮</button>
      <button class="btn sm icon" data-p="prev" title="Previous key event" aria-label="Previous key event">◀</button>
      <button class="btn sm" data-p="play" style="min-width:76px">▶ Play</button>
      <button class="btn sm icon" data-p="next" title="Next key event" aria-label="Next key event">▶</button>
      <button class="btn sm icon" data-p="end" title="Last event" aria-label="Last event">⏭</button>
      <input type="range" min="1" max="${lastSeq}" value="${startSeq || lastSeq}" aria-label="Event position">
      <span class="pos"></span>
      <select data-p="speed" style="width:auto" aria-label="Playback speed"><option value="260">1×</option><option value="90" selected>3×</option><option value="25">10×</option></select>
    </div>
    <div class="now" aria-live="polite"></div>
    <div data-slot="map"></div>
    <div class="player" style="margin-top:14px">
      <div style="min-width:0"><h4>Key events</h4><div class="story" data-slot="story"></div>
        <p class="xs faint" style="margin-top:8px">Faults, rejections, controller decisions, alarms, invalidations and recoveries. Click one to move the map to that moment.</p></div>
      <div style="min-width:0"><h4>Inspector</h4><div class="inspector" data-slot="inspector"></div></div>
    </div>`;
  const slider = el.querySelector('input[type="range"]');
  const now = el.querySelector(".now");
  const pos = el.querySelector(".pos");
  const storyEl = el.querySelector('[data-slot="story"]');
  const insp = el.querySelector('[data-slot="inspector"]');
  const map = mountRailMap(el.querySelector('[data-slot="map"]'), events, { onSelect: (id, m) => inspect(insp, m, id, seek) });
  storyEl.innerHTML = majorIdx.map((i) => {
    const e = events[i], d = describe(e);
    return `<button data-seq="${e.seq}"><span class="seq">#${e.seq}</span><span class="cat ${d.cat}"></span><span>${d.text}</span></button>`;
  }).join("") || `<p class="faint small" style="padding:12px">No key events in this run.</p>`;
  storyEl.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => seek(+b.dataset.seq)));
  inspect(insp, map.model, null, seek);

  let timer = null;
  function seek(seq) {
    seq = Math.max(1, Math.min(lastSeq, seq));
    slider.value = seq;
    const idx = events.findIndex((e) => e.seq === seq);
    const e = events[idx];
    const d = e ? describe(e) : { cat: "system", text: "" };
    now.innerHTML = `<span class="seq">#${seq} · turn ${turns[idx] ?? 0}</span><span class="cat ${d.cat}"></span><div>${d.text}${e?.channel === "hidden" ? ' <span class="tag plain" style="background:var(--hidden-wash);color:var(--hidden-ink)">hidden channel</span>' : ""}</div>`;
    pos.textContent = `${seq} / ${lastSeq}`;
    map.update(seq);
    storyEl.querySelectorAll("button").forEach((b) => { const s = +b.dataset.seq; b.classList.toggle("on", s === seq); b.classList.toggle("future", s > seq); });
    const on = storyEl.querySelector("button.on"); if (on) on.scrollIntoView({ block: "nearest" });
  }
  function stop() { clearInterval(timer); timer = null; el.querySelector('[data-p="play"]').textContent = "▶ Play"; }
  function play() {
    if (+slider.value >= lastSeq) seek(1);
    el.querySelector('[data-p="play"]').textContent = "❚❚ Pause";
    const step = () => {
      let i = events.findIndex((e) => e.seq === +slider.value) + 1;
      while (i < events.length && MINOR.has(events[i].type)) i++;
      if (i >= events.length) { seek(lastSeq); return stop(); }
      seek(events[i].seq);
    };
    timer = setInterval(step, +el.querySelector('[data-p="speed"]').value);
  }
  const jump = (dir) => {
    const cur = +slider.value;
    const seqs = majorIdx.map((i) => events[i].seq);
    const t = dir > 0 ? seqs.find((s) => s > cur) : [...seqs].reverse().find((s) => s < cur);
    seek(t ?? (dir > 0 ? lastSeq : 1));
  };
  el.querySelector('[data-p="play"]').addEventListener("click", () => (timer ? stop() : play()));
  el.querySelector('[data-p="start"]').addEventListener("click", () => { stop(); seek(1); });
  el.querySelector('[data-p="end"]').addEventListener("click", () => { stop(); seek(lastSeq); });
  el.querySelector('[data-p="prev"]').addEventListener("click", () => { stop(); jump(-1); });
  el.querySelector('[data-p="next"]').addEventListener("click", () => { stop(); jump(1); });
  el.querySelector('[data-p="speed"]').addEventListener("change", () => { if (timer) { stop(); play(); } });
  slider.addEventListener("input", () => { stop(); seek(+slider.value); });
  seek(startSeq || lastSeq);
  el._seek = seek;
  el._map = map;
}

function inspect(el, m, id, seek) {
  if (!id) {
    const nFault = m.faulted.size, nCont = [...m.contaminated].filter((x) => m.recs.has(x)).length;
    el.innerHTML = `<p class="small muted" style="margin:0">Click a source, a metric or a selection gate to see its lineage, verifier verdicts and every event that touched it.
      ${nFault ? ` At this moment <b>${nFault}</b> read${nFault > 1 ? "s were" : " was"} faulted and <b>${nCont}</b> records derive from ${nFault > 1 ? "them" : "it"}; tick <i>trace the fault</i> to highlight them.` : " No fault has fired up to this moment."}</p>`;
    return;
  }
  const o = m.obs.get(id), r = m.recs.get(id);
  const touches = (m.touches.get(id) || []).slice(-12);
  const touchHTML = touches.length ? `<div class="row xs" style="margin-top:8px">Events: ${touches.map((s) => `<button class="tag" data-seek="${s}">#${s}</button>`).join("")}</div>` : "";
  if (o) {
    const f = m.faulted.get(id);
    el.innerHTML = `<h4>Observation ${esc(o.id)}</h4><dl><dt>Table</dt><dd>${esc(o.company)}/${esc(o.statement)}</dd><dt>Document</dt><dd class="mono">${esc(o.doc || "–")}</dd><dt>Status</dt><dd>${esc(o.status)}</dd>
      ${f ? `<dt>Fault</dt><dd>${statusChip("critical", f.kind)} row <span class="mono">${esc(f.row)}</span> ${esc(f.period || "")} (hidden channel; the agent never sees it)</dd>` : ""}
      <dt>Feeds</dt><dd>${(m.children.get(id) || []).length} facts</dd></dl>${touchHTML}`;
  } else if (r) {
    const st = RECORD_STATUS[r.status] || RECORD_STATUS.proposed;
    const facts = (r.deps || []).map((d) => ({ d, rec: m.recs.get(d.parent) }));
    const lastV = r.verdicts[r.verdicts.length - 1];
    el.innerHTML = `<h4>${esc(r.kind)} ${esc(r.record_id)}</h4>
      <dl><dt>Key</dt><dd class="mono">${esc(r.key)}</dd><dt>Status</dt><dd>${statusChip(st[1], r.status)}${m.contaminated.has(id) ? " " + statusChip("critical", "derived from a faulted read") : ""}</dd>
      ${r.value !== null && r.value !== undefined ? `<dt>Value</dt><dd class="mono">${fmt(r.value, 6)}</dd>` : ""}
      ${r.payload?.companies ? `<dt>Admits</dt><dd class="mono">${esc(r.payload.companies.join(", "))}</dd>` : ""}
      ${r.reason ? `<dt>Reason</dt><dd>${esc(r.reason)}</dd>` : ""}
      ${lastV ? `<dt>Verifier</dt><dd><div class="rules">${Object.entries(lastV.rules || {}).map(([k, s]) => `<span class="rule ${s === "ok" ? "ok" : s === "skip" ? "" : s === "warn" ? "warn" : "fail"}" title="${esc(k)}: ${esc(s)}">${esc(k)}</span>`).join("")}</div>${(lastV.reasons || []).length ? `<div class="xs muted" style="margin-top:4px">${esc(lastV.reasons.join("; "))}</div>` : ""}</dd>` : ""}
      <dt>Depends on</dt><dd>${facts.map(({ d, rec }) => `<button class="tag" data-focus="${esc(d.parent)}" title="${d.kind} edge">${esc(d.parent)}${rec?.kind === "fact" ? ` ${esc(rec.payload?.row)}=${fmt(rec.value, 0)}` : ""}${d.kind === "scope" ? " (scope)" : ""}</button>`).join(" ") || "–"}</dd>
      <dt>Used by</dt><dd>${(m.children.get(id) || []).length} records</dd></dl>${touchHTML}`;
  }
  el.querySelectorAll("[data-seek]").forEach((b) => b.addEventListener("click", () => seek(+b.dataset.seek)));
  el.querySelectorAll("[data-focus]").forEach((b) => b.addEventListener("click", () => {
    const pid = b.dataset.focus;
    const rec = m.recs.get(pid);
    const target = rec?.kind === "fact" ? (rec.deps || [])[0]?.parent : pid;
    if (target) inspect(el, m, target, seek);
  }));
}

// ------------------------------------------------------------------ other tabs

function drawController(el, run, ctrl, meta) {
  const T = meta?.transitions || {};
  const hasK = (run.manifest?.harness_label || "").includes("K");
  if (!ctrl.length) {
    el.innerHTML = `<div class="card"><p class="muted" style="margin:0">No controller decisions in this run${hasK ? "" : " — this configuration has no recovery controller K; failures reach the agent only as plain messages"}.</p></div>`;
    return;
  }
  const byKey = new Map();
  for (const e of ctrl) { const k = e.data.key; if (!byKey.has(k)) byKey.set(k, []); byKey.get(k).push(e); }
  el.innerHTML = `<div class="card"><div class="card-head"><div><h3>Controller K, decision by decision</h3><p>Each row is one transition of the explicit state machine. The rule text is the specification the controller implements (unit-tested row by row).</p></div></div>
    <div class="table-wrap"><table><thead><tr><th>Event</th><th>Turn</th><th>Key</th><th>Rule</th><th>State change</th><th>Specification</th><th>Actions</th></tr></thead><tbody>
    ${ctrl.map((e) => `<tr><td class="mono">#${e.seq}</td><td>${esc(e.data.turn)}</td><td class="mono">${esc(e.data.key)}</td><td><b>${esc(e.data.rule)}</b></td><td class="nowrap">${esc(e.data.from)} → <b>${esc(e.data.to)}</b></td><td class="small muted">${esc(T[e.data.rule]?.trigger || "")}: ${esc(T[e.data.rule]?.action || "")}</td><td class="small">${esc((e.data.actions || []).join(", "))}</td></tr>`).join("")}
    </tbody></table></div>
    <h4 style="margin-top:18px">State paths per key</h4>
    ${[...byKey].map(([k, list]) => `<div class="row small" style="margin:6px 0"><span class="mono" style="min-width:240px">${esc(k)}</span><span class="tag">${esc(list[0].data.from)}</span>${list.map((e) => `<span class="faint">${esc(e.data.rule)} →</span><span class="tag">${esc(e.data.to)}</span>`).join("")}</div>`).join("")}</div>`;
}

function drawContext(el, run, calls, meta) {
  const budget = run.spec?.harness?.context_budget || meta?.context_budget || 10000;
  el.innerHTML = `<div class="card"><div class="card-head"><div><h3>Context size per agent call</h3><p>Estimated prompt tokens of each call (conservative local estimator); the dashed line is the context budget of ${fmt(budget)} tokens. Hover a bar for the reported usage.</p></div>${kindBadge(runKind(run))}</div><div class="chart" data-slot="ctx"></div></div>`;
  const host = el.querySelector('[data-slot="ctx"]');
  const w = Math.max(320, host.clientWidth || 800), h = 240, pl = 48, pr = 70, pb = 28, pt = 12;
  const max = Math.max(budget, ...calls.map((c) => c.data.est_prompt_tokens || 0)) * 1.08;
  const n = Math.max(calls.length, 1);
  const band = (w - pl - pr) / n, bw = Math.min(24, Math.max(2, band - 2));
  const y = (val) => pt + (h - pt - pb) * (1 - val / max);
  const step = max > 20000 ? 10000 : max > 8000 ? 4000 : 2000;
  let out = "";
  for (let t = 0; t <= max; t += step) out += `<line class="gridline" x1="${pl}" x2="${w - pr}" y1="${y(t)}" y2="${y(t)}"/><text x="${pl - 8}" y="${y(t) + 4}" text-anchor="end">${t >= 1000 ? t / 1000 + "K" : t}</text>`;
  out += calls.map((c, i) => { const x = pl + i * band + (band - bw) / 2, val = c.data.est_prompt_tokens || 0, top = y(val), r = Math.min(4, bw / 2);
    return `<path class="cbar" data-i="${i}" d="M${x},${y(0)} V${top + r} Q${x},${top} ${x + r},${top} H${x + bw - r} Q${x + bw},${top} ${x + bw},${top + r} V${y(0)} Z" fill="var(--s1)"/>`; }).join("");
  out += `<line class="axis" x1="${pl}" x2="${w - pr}" y1="${y(0)}" y2="${y(0)}"/>`;
  out += `<line class="ref" x1="${pl}" x2="${w - pr}" y1="${y(budget)}" y2="${y(budget)}"/><text x="${w - pr + 6}" y="${y(budget) + 4}">budget ${fmt(budget)}</text>`;
  out += `<text x="${pl}" y="${h - 6}">call 1</text><text x="${w - pr}" y="${h - 6}" text-anchor="end">call ${calls.length}</text>`;
  host.innerHTML = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="Context size per call">${out}</svg>`;
  host.querySelectorAll(".cbar").forEach((b) => {
    const c = calls[+b.dataset.i].data;
    b.addEventListener("mousemove", (e) => showTip(e, `<div class="t-h">Call ${+b.dataset.i + 1} · ${esc(c.kind)}</div>estimated prompt ${fmt(c.est_prompt_tokens)} tokens<br>reported prompt ${fmt(c.usage?.prompt_tokens)} · completion ${fmt(c.usage?.completion_tokens)}<br>cost $${fmt(c.cost_usd ?? 0, 6)}`));
    b.addEventListener("mouseleave", hideTip);
  });
}

function drawHidden(el, hidden) {
  const shadow = hidden.filter((e) => e.type === "shadow_verdict");
  const rest = hidden.filter((e) => e.type !== "shadow_verdict");
  const rej = shadow.filter((e) => e.data.verdict?.decision === "reject").length;
  el.innerHTML = `<div class="banner hidden-ch"><b>Hidden channel.</b>&nbsp;Fault injections, oracle expectations and shadow-verifier verdicts are stored here. Context builders never read this channel (a test asserts it); the UI shows it for inspection only.</div>
    ${shadow.length ? `<p class="small muted">The shadow verifier (configurations without V) checked ${shadow.length} records and would have rejected ${rej}.</p>` : ""}
    <div class="table-wrap"><table><thead><tr><th>Seq</th><th>Type</th><th>What happened</th></tr></thead><tbody>
    ${rest.concat(shadow.slice(0, 200)).sort((a, b) => a.seq - b.seq).map((e) => `<tr class="hiddenrow"><td class="mono">#${e.seq}</td><td class="mono">${esc(e.type)}</td><td>${describe(e).text}<details><summary class="xs faint">data</summary><pre class="json">${esc(JSON.stringify(e.data, null, 2))}</pre></details></td></tr>`).join("") || `<tr><td colspan="3" class="faint">Nothing on the hidden channel.</td></tr>`}
    </tbody></table></div>`;
}

function drawLog(el, events, turns) {
  const types = [...new Set(events.map((e) => e.type))].sort();
  el.innerHTML = `<div class="row" style="margin-bottom:10px"><select data-f="type" style="width:auto"><option value="">All event types</option>${types.map((t) => `<option>${esc(t)}</option>`).join("")}</select>
    <label class="row small"><input type="checkbox" data-f="hidden" checked> include hidden channel</label><label class="row small"><input type="checkbox" data-f="minor"> include bookkeeping events</label>
    <input type="search" data-f="q" placeholder="Search payloads…" style="max-width:260px"><span class="spacer"></span><span class="xs faint" data-f="count"></span></div>
    <div class="grid g2" style="align-items:start"><div class="table-wrap" style="max-height:560px;overflow:auto"><table><thead><tr><th>Seq</th><th>Turn</th><th>Event</th></tr></thead><tbody data-f="rows"></tbody></table></div>
    <pre class="json" data-f="detail">Select an event to see its full payload.</pre></div>`;
  const f = (k) => el.querySelector(`[data-f="${k}"]`);
  const drawRows = () => {
    const ty = f("type").value, h = f("hidden").checked, minor = f("minor").checked, q = f("q").value.toLowerCase();
    const rows = events.map((e, i) => [e, i]).filter(([e]) => (!ty || e.type === ty) && (h || e.channel !== "hidden") && (minor || ty || !MINOR.has(e.type)) && (!q || JSON.stringify(e.data).toLowerCase().includes(q)));
    f("count").textContent = `${rows.length} of ${events.length} events`;
    f("rows").innerHTML = rows.slice(0, 800).map(([e, i]) => { const d = describe(e); return `<tr class="click ${e.channel === "hidden" ? "hiddenrow" : ""}" data-i="${i}"><td class="mono">#${e.seq}</td><td>${turns[i]}</td><td><span class="cat ${d.cat}" style="margin:0 6px 0 0;vertical-align:-1px"></span>${d.text}</td></tr>`; }).join("");
    f("rows").querySelectorAll("tr").forEach((tr) => tr.addEventListener("click", () => {
      f("rows").querySelectorAll("tr").forEach((x) => x.classList.toggle("on", x === tr));
      const e = events[+tr.dataset.i]; f("detail").textContent = JSON.stringify(e, null, 2);
    }));
  };
  ["type", "hidden", "minor"].forEach((k) => f(k).addEventListener("change", drawRows));
  f("q").addEventListener("input", drawRows);
  drawRows();
}

function drawScore(el, run) {
  const s = run.score;
  if (!s) { el.innerHTML = `<div class="card"><p class="muted" style="margin:0">This run has no stored score (it did not finish).</p></div>`; return; }
  const inv = s.invalidation;
  el.innerHTML = `${inv ? `<div class="card"><div class="card-head"><div><h3>Invalidation checked against the oracle</h3><p>After the alarm, the set of records the harness invalidated is compared with the oracle's independently derived affected set.</p></div>${inv.matches_oracle ? statusChip("good", "matches the oracle") : statusChip("critical", "differs from the oracle")}</div>
      <div class="metrics"><div class="metric"><div class="k">Alarm key</div><div class="v mono" style="font-size:14px">${esc(s.alarm_key)}</div></div><div class="metric"><div class="k">Invalidated</div><div class="v">${inv.n}</div></div><div class="metric"><div class="k">Missing</div><div class="v">${(inv.missing || []).length}</div><div class="s mono">${esc((inv.missing || []).join(", "))}</div></div><div class="metric"><div class="k">Extra</div><div class="v">${(inv.extra || []).length}</div><div class="s mono">${esc((inv.extra || []).join(", "))}</div></div><div class="metric"><div class="k">Alarmed value corrected</div><div class="v">${fmt(s.f_corrected)}</div></div><div class="metric"><div class="k">Downstream rebuilt</div><div class="v">${fmt(s.rho_rebuilt)}</div></div></div></div>` : ""}
    ${s.decisions ? `<div class="card"><h3>Selections: agent vs gold</h3><div class="table-wrap"><table><thead><tr><th>Stage</th><th>Agent</th><th>Gold</th><th></th></tr></thead><tbody>${Object.entries(s.decisions).map(([k, v]) => `<tr><td>${k}</td><td class="mono">${esc((v.agent || []).join(", ") || "–")}</td><td class="mono">${esc((v.gold || []).join(", "))}</td><td>${v.ok ? statusChip("good", "match") : statusChip("critical", "differs")}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
    <div class="card"><h3>Stored score</h3><pre class="json">${esc(JSON.stringify(s, null, 2))}</pre></div>`;
}

// ------------------------------------------------------------------ pilot runs

export function renderPilotRun(host, run) {
  const a = run.analysis;
  const B = ["fresh", "same", "diverse"];
  const ci = (v) => (v ? fmt(v[0], 3) + " … " + fmt(v[1], 3) : "–");
  const testRow = (name, v, what) => (v ? `<tr><td><b>${name}</b></td><td class="small muted">${esc(what)}</td><td class="r">${fmt(v.mean ?? v.estimate, 3)}</td><td class="r">${ci(v.ci95)}</td><td class="r">${ci(v.bootstrap_ci95)}</td><td class="r">${fmt(v.p ?? v.p_one_sided, 4)}</td><td class="r">${fmt(v.n ?? v.complete_items)}</td></tr>` : "");
  const tests = a.protocol === "v1"
    ? testRow("S−F", a.contrasts["S-F"], "v1 primary (anchoring and persistence mixed)") + testRow("S−D", a.contrasts["S-D"], "v1 primary")
    : testRow("E", a.persistence, "error persistence under independent resampling") + testRow("S−D", a.diversification, "diversification after the same rejection") + testRow("S−F", a.anchoring, "anchoring on the shown candidate (descriptive)") + testRow("err S−D", a.diversification_error_difference, "error-rate difference S−D");
  const vb = a.verifier.by_branch || {};
  host.innerHTML = `
    <div class="run-head"><div><div class="eyebrow">${kindBadge(a.backend_kind)} <span>recurrence pilot · protocol ${esc(a.protocol)}</span></div><h1>${esc(run.path)}</h1>
      <div class="chips"><span class="tag">${esc(a.model)}</span><span class="tag">${a.items} items</span>${a.finished ? statusChip("good", "finished") : statusChip("warning", "unfinished")}${run.chain_ok ? statusChip("good", "hash chain verified") : statusChip("critical", "hash chain BROKEN")}</div></div>
      <a class="btn sm" href="/api/run?path=${encodeURIComponent(run.path)}" download="pilot.json">Download events</a></div>
    ${kindBanner(a.backend_kind, a.evidence_label)}
    <div class="metrics"><div class="metric"><div class="k">Wrong anchors</div><div class="v">${a.wrong_anchors}</div></div><div class="metric"><div class="k">Gate verdict</div><div class="v" style="font-size:15px">${esc(a.gate.verdict)}</div></div><div class="metric"><div class="k">Failed calls</div><div class="v">${a.failed_calls}</div></div><div class="metric"><div class="k">Calls</div><div class="v">${fmt(a.usage.calls)}</div></div><div class="metric"><div class="k">Cost (USD)</div><div class="v">${fmt(a.usage.cost_usd, 4)}</div><div class="s">${a.backend_kind === "live" ? "ledger" : "no paid call"}</div></div></div>
    <div class="card" style="margin-top:16px"><h3>Pre-registered tests</h3><div class="table-wrap"><table><thead><tr><th></th><th>Quantity</th><th class="r">Estimate</th><th class="r">95% CI</th><th class="r">Bootstrap 95%</th><th class="r">p</th><th class="r">n</th></tr></thead><tbody>${tests}</tbody></table></div><p class="small muted" style="margin-top:10px">${esc(a.gate.note)}</p></div>
    <div class="grid g2" style="margin-top:16px">
      <div class="card"><h3>Branch outcomes after a wrong anchor</h3><div class="table-wrap"><table><thead><tr><th></th>${B.map((b) => `<th class="r">${b}</th>`).join("")}</tr></thead><tbody>
        ${[["signature recurrence", a.recurrence], ["accuracy", a.accuracy], ["error rate", a.error_rate], ["abstention", a.abstention], ["unparseable", a.unparseable]].map(([n, o]) => `<tr><td>${n}</td>${B.map((b) => `<td class="r">${fmt(o?.[b], 3)}</td>`).join("")}</tr>`).join("")}
        <tr><td>verifier false acceptance</td>${B.map((b) => `<td class="r">${fmt(vb[b]?.false_acceptance, 3)}</td>`).join("")}</tr></tbody></table></div>
        <p class="xs faint" style="margin-top:8px">Accuracy, errors, abstention, verifier false acceptance and cost are reported separately; none is folded into a single score.</p></div>
      <div class="card"><h3>Verifier</h3><div class="table-wrap"><table><tbody><tr><td>false acceptance (all candidates)</td><td class="r">${fmt(a.verifier.false_acceptance, 3)}</td></tr><tr><td>false rejection</td><td class="r">${fmt(a.verifier.false_rejection, 3)}</td></tr><tr><td>queries on wrong / correct</td><td class="r">${a.verifier.queries_on_wrong} / ${a.verifier.queries_on_correct}</td></tr><tr><td>unparseable verdicts</td><td class="r">${a.verifier.unparseable_verdicts}</td></tr><tr><td>within-candidate reject correlation (wrong)</td><td class="r">${fmt(a.verifier.within_candidate_reject_correlation_on_wrong, 3)}</td></tr></tbody></table></div><p class="xs faint" style="margin-top:8px">${esc(a.verifier.note)}</p></div>
    </div>
    <div class="card" style="margin-top:16px"><h3>By stratum</h3><div class="table-wrap"><table><thead><tr><th>Stratum</th><th class="r">Items</th><th class="r">Wrong anchors</th>${B.map((b) => `<th class="r">recurrence ${b}</th>`).join("")}${B.map((b) => `<th class="r">error ${b}</th>`).join("")}</tr></thead><tbody>${Object.entries(a.by_stratum).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="r">${v.items}</td><td class="r">${v.anchor_wrong}</td>${B.map((b) => `<td class="r">${fmt(v.recurrence[b], 3)}</td>`).join("")}${B.map((b) => `<td class="r">${fmt(v.error_rate[b], 3)}</td>`).join("")}</tr>`).join("")}</tbody></table></div></div>
    <div class="card" style="margin-top:16px"><h3>Cost by branch and role</h3><div class="table-wrap"><table><thead><tr><th>Branch / role</th><th class="r">Calls</th><th class="r">Prompt</th><th class="r">Completion</th><th class="r">USD</th></tr></thead><tbody>${Object.entries(a.usage_by_branch || {}).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="r">${v.calls}</td><td class="r">${fmt(v.prompt_tokens)}</td><td class="r">${fmt(v.completion_tokens)}</td><td class="r">${fmt(v.cost_usd, 5)}</td></tr>`).join("")}</tbody></table></div></div>`;
}

export async function loadRun(path) { return api("/api/run?path=" + encodeURIComponent(path)); }
export const metaP = () => cached("/api/meta");
