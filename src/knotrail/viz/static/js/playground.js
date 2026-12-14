// Recovery Playground.
//  * Inject & recover: one task, one injected fault, several harness configurations run side by
//    side (SCRIPTED agent; offline, free). Each run is recorded and can be stepped through.
//  * Policy lab: exact recovery-policy computations (finite-budget POMDP), with the decision
//    tree of a policy and the controller's belief and option values at every node.

import {
  $, esc, fmt, pct, api, ago, kindBadge, kindBanner, outcomeChip, statusChip, describe, showTip, hideTip, toast,
  segmented, bindSegmented, segValue, debounce, cached, invalidate,
} from "./core.js";
import { renderHarnessRun, turnsOf, metaP } from "./runview.js";

const DEFAULTS = { family: 0, structure: "deep", depth: 6, condition: "C1", fault_type: "plausible_deviation", rep: 0, alarm_response: "patch", p_wrong_row: 0, configs: ["D", "D+V", "D+K", "D+V+K"] };
const state = { mode: "harness", settings: { ...DEFAULTS }, batch: null, runs: null, lane: null, policy: null };

export async function renderPlayground(main, rest) {
  main.innerHTML = `<div class="page">
    <div class="page-head"><div><div class="eyebrow">Recovery Playground</div><h1>Break a run on purpose. Watch it recover.</h1>
      <p class="lede">Inject a fault into a multi-stage task, run recovery configurations side by side, and follow the error as it spreads and gets contained. Then ask the research question underneath: when should a controller re-check, retry, diversify or stop?</p></div></div>
    <div class="tabs" role="tablist"><a href="#/playground" data-mode="harness" role="tab">Inject &amp; recover <span class="count">harness</span></a><a href="#/playground/policy" data-mode="policy" role="tab">Policy lab <span class="count">exact model</span></a></div>
    <div data-slot="mode"></div></div>`;
  const update = async (r) => {
    state.mode = r[0] === "policy" ? "policy" : "harness";
    main.querySelectorAll("[data-mode]").forEach((a) => { a.classList.toggle("on", a.dataset.mode === state.mode); a.setAttribute("aria-selected", String(a.dataset.mode === state.mode)); });
    const slot = main.querySelector('[data-slot="mode"]');
    if (state.mode === "policy") await renderPolicyLab(slot); else await renderHarnessLab(slot);
  };
  await update(rest);
  return { update };
}

// =================================================================== inject & recover

async function renderHarnessLab(el) {
  const meta = await metaP();
  const s = state.settings;
  const condText = Object.fromEntries(meta.conditions.map((c) => [c.id, c.text]));
  el.innerHTML = `<div class="split">
    <form class="panel" data-slot="form" aria-label="Playground settings" onsubmit="return false">
      <section class="stack-sm"><h4>1 · Task</h4>
        <div class="field-row"><label class="field">Task family<select name="family">${Array.from({ length: 10 }, (_, i) => `<option ${i === s.family ? "selected" : ""}>${i}</option>`).join("")}</select></label>
        <label class="field">Repetition<input type="number" name="rep" min="0" max="50" value="${s.rep}"></label></div>
        <div class="field-row"><div class="field">Structure ${segmented("structure", [["deep", "deep"], ["flat", "flat"]], s.structure)}</div><div class="field">Stages ${segmented("depth", [["3", "3"], ["6", "6"]], s.depth)}</div></div>
        <p class="xs faint" style="margin:0">A family asks for 24 company metrics over several stages; <i>deep</i> stages depend on the previous selection, <i>flat</i> twins do not.</p></section>
      <section class="stack-sm"><h4>2 · Fault to inject</h4>
        <div class="cond-list">${meta.conditions.map((c) => `<label class="cond ${c.id === s.condition ? "on" : ""}"><input type="radio" name="condition" value="${esc(c.id)}" ${c.id === s.condition ? "checked" : ""}><b>${esc(c.id)}</b><span>${esc(c.text)}</span></label>`).join("")}</div>
        <label class="field" data-slot="ftype">Fault type<select name="fault_type">${meta.fault_types.map((f) => `<option value="${esc(f.id)}" ${f.id === s.fault_type ? "selected" : ""}>${esc(f.id)} — ${esc(f.text)}</option>`).join("")}</select><span class="hint" data-slot="fhint"></span></label></section>
      <section class="stack-sm"><h4>3 · Agent behaviour</h4>
        <div class="field">After an alarm the agent… ${segmented("alarm_response", [["patch", "patches the value"], ["rebuild", "rebuilds"]], s.alarm_response)}</div>
        <div class="slider-row"><label for="pw">Wrong-row rate</label><output data-out="p_wrong_row">${s.p_wrong_row}</output><input id="pw" type="range" name="p_wrong_row" min="0" max="0.5" step="0.05" value="${s.p_wrong_row}"><span class="hint">How often the scripted agent copies a neighbouring row by mistake.</span></div></section>
      <section class="stack-sm"><h4>4 · Recovery configurations to compare</h4>
        ${meta.configs.map((c) => `<label class="check ${s.configs.includes(c.label) ? "on" : ""}"><input type="checkbox" name="configs" value="${esc(c.label)}" ${s.configs.includes(c.label) ? "checked" : ""}><span><b>${esc(c.label)}</b><span class="d">${esc(c.text)}</span></span></label>`).join("")}</section>
      <footer><button class="btn primary" data-act="run" type="button">Run</button><p class="xs faint" style="margin:8px 0 0;text-align:center">${kindBadge("scripted")} offline · no network · no cost</p></footer>
    </form>
    <div data-slot="results" style="min-width:0"></div></div>`;
  const form = el.querySelector("form");
  const runBtn = el.querySelector('[data-act="run"]');
  const syncForm = () => {
    const cond = form.querySelector('input[name="condition"]:checked').value;
    form.querySelectorAll(".cond").forEach((c) => c.classList.toggle("on", c.querySelector("input").checked));
    form.querySelectorAll(".check").forEach((c) => c.classList.toggle("on", c.querySelector("input").checked));
    const ft = form.querySelector('select[name="fault_type"]');
    const uses = ["C1", "fault"].includes(cond);
    ft.disabled = !uses;
    el.querySelector('[data-slot="ftype"]').style.opacity = uses ? 1 : 0.5;
    el.querySelector('[data-slot="fhint"]').textContent = !uses ? `Not used by ${cond}: ${condText[cond]}`
      : cond === "C1" && !meta.c1_fault_types.includes(ft.value) ? `C1 needs a fault that flips the stage-1 selection; the oracle falls back to the next of ${meta.c1_fault_types.join(", ")} and records it.` : "";
    const n = form.querySelectorAll('input[name="configs"]:checked').length;
    form.querySelector('[data-out="p_wrong_row"]').textContent = form.querySelector('[name="p_wrong_row"]').value;
    runBtn.textContent = n ? `Run ${n} scripted run${n > 1 ? "s" : ""}` : "Choose a configuration";
    runBtn.disabled = !n;
    Object.assign(s, readForm());
  };
  const readForm = () => ({
    family: +form.family.value, rep: +form.rep.value, structure: segValue(form, "structure"), depth: +segValue(form, "depth"),
    condition: form.querySelector('input[name="condition"]:checked').value, fault_type: form.fault_type.value,
    alarm_response: segValue(form, "alarm_response"), p_wrong_row: +form.p_wrong_row.value,
    configs: [...form.querySelectorAll('input[name="configs"]:checked')].map((x) => x.value),
  });
  form.addEventListener("input", syncForm);
  form.addEventListener("change", syncForm);
  bindSegmented(form, syncForm);
  syncForm();
  runBtn.addEventListener("click", async () => {
    runBtn.disabled = true; const label = runBtn.textContent; runBtn.textContent = "Running…";
    try {
      const batch = await api("/api/playground/run", readForm());
      invalidate("/api/runs"); invalidate("/api/overview"); invalidate("/api/playground/batches"); invalidate("/api/research");
      state.batch = batch; state.runs = null; state.lane = null;
      await showBatch(el.querySelector('[data-slot="results"]'), batch);
      toast(`${batch.runs.length} scripted run${batch.runs.length > 1 ? "s" : ""} recorded`);
    } catch (e) { el.querySelector('[data-slot="results"]').insertAdjacentHTML("afterbegin", `<div class="banner error">${esc(e.message)}</div>`); }
    finally { runBtn.textContent = label; runBtn.disabled = false; }
  });
  const results = el.querySelector('[data-slot="results"]');
  if (state.batch) return showBatch(results, state.batch);
  const batches = await cached("/api/playground/batches");
  if (batches.length) { state.batch = batches[0]; return showBatch(results, batches[0]); }
  results.innerHTML = `<div class="card"><h2>Nothing run yet</h2><p class="muted">Choose a task and a fault on the left and press <b>Run</b>. Each configuration runs the same task with the same injected fault, so differences come from the recovery machinery alone:</p>
    <ul class="muted small"><li><b>D</b> has no verifier and no controller: a faulted read can flow silently into later stages.</li><li><b>+V</b> adds the programmatic verifier; <b>+K</b> adds the recovery controller, which turns failures into re-reads, alternative sources, exclusions or invalidations.</li><li>Every run is recorded like any other run and can be stepped through event by event.</li></ul>
    <p class="small faint">The agent is a deterministic rule-based stand-in: this shows the harness mechanics, not the behaviour of a language model.</p></div>`;
}

async function showBatch(el, batch) {
  const s = batch.settings;
  const batches = await cached("/api/playground/batches").catch(() => []);
  el.innerHTML = `<div class="card"><div class="card-head"><div><div class="eyebrow">${kindBadge("scripted")} <span>batch ${esc(batch.batch)} · ${esc(ago(batch.created))}</span></div>
      <h2>${esc(s.condition)}${["C1", "fault"].includes(s.condition) ? ` · ${esc(s.fault_type)}` : ""} on family ${s.family}, ${esc(s.structure)} ${s.depth}-stage</h2>
      <p>Same task, same injected fault, same scripted agent (alarm response: ${esc(s.alarm_response)}, wrong-row rate ${s.p_wrong_row}). Only the recovery configuration differs.</p></div>
      ${batches.length > 1 ? `<label class="field" style="min-width:220px">Earlier batches<select data-act="batch">${batches.map((b) => `<option value="${esc(b.batch)}" ${b.batch === batch.batch ? "selected" : ""}>${esc(b.batch)} · ${esc(b.settings.condition)} · ${b.runs.length} runs</option>`).join("")}</select></label>` : ""}</div>
    <div class="outcome-cards" data-slot="cards"></div></div>
    <div class="card"><div class="card-head"><div><h3>Recovery timelines</h3><p>One lane per configuration along agent turns. Hover a mark for the recorded event; click it to inspect that moment below.</p></div></div>
      <div class="legend" style="margin-bottom:8px">${LEGEND.map(([k, l]) => `<span>${markSVG(k, 7, 7, 12)}${l}</span>`).join("")}</div>
      <div class="swim" data-slot="swim"><div class="loading">Loading the recorded runs…</div></div></div>
    <div class="card"><div class="card-head"><div><h3>What each configuration did</h3><p>Counted from each run's event log.</p></div></div><div data-slot="counts"></div></div>
    <div class="card" data-slot="inspect"></div>`;
  const sel = el.querySelector('[data-act="batch"]');
  if (sel) sel.addEventListener("change", () => { const b = batches.find((x) => x.batch === sel.value); state.batch = b; state.runs = null; state.lane = null; showBatch(el, b); });
  const meta = await metaP();
  const cfgText = Object.fromEntries(meta.configs.map((c) => [c.label, c.text]));
  const cards = el.querySelector('[data-slot="cards"]');
  cards.innerHTML = batch.runs.map((r) => {
    const sc = r.score;
    return `<button class="ocard" data-cfg="${esc(r.config)}"><div class="row"><span class="cfg">${esc(r.config)}</span><span class="spacer"></span>${outcomeChip(sc.outcome)}</div>
      <div class="desc">${esc(cfgText[r.config] || "")}</div>
      <dl><dt>Decision accuracy</dt><dd>${pct(sc.decision_accuracy, 0)}</dd><dt>Cell accuracy</dt><dd>${pct(sc.cell_accuracy, 0)}</dd><dt>Rejected records</dt><dd>${fmt(sc.rejections)}</dd><dt>Controller decisions</dt><dd>${fmt(sc.controller_transitions)}</dd>
      <dt>Invalidation vs oracle</dt><dd>${sc.invalidation ? (sc.invalidation.matches_oracle ? "exact" : "differs") : "–"}</dd><dt>Agent calls</dt><dd>${fmt(sc.llm_calls)}</dd></dl></button>`;
  }).join("");
  cards.querySelectorAll(".ocard").forEach((b) => b.addEventListener("click", () => selectLane(el, b.dataset.cfg)));
  if (!state.runs) state.runs = await Promise.all(batch.runs.map((r) => api("/api/run?path=" + encodeURIComponent(r.path))));
  drawSwim(el, batch, state.runs);
  drawCounts(el.querySelector('[data-slot="counts"]'), batch, state.runs);
  selectLane(el, state.lane || pickLane(batch));
}

function pickLane(batch) {
  const k = batch.runs.find((r) => r.config.includes("K") && r.score.controller_transitions);
  return (k || batch.runs[batch.runs.length - 1]).config;
}

async function selectLane(el, cfg, seq = null) {
  state.lane = cfg;
  el.querySelectorAll(".ocard").forEach((b) => b.classList.toggle("on", b.dataset.cfg === cfg));
  el.querySelectorAll(".lane-label").forEach((t) => t.setAttribute("font-weight", t.dataset.cfg === cfg ? "700" : "400"));
  const i = state.batch.runs.findIndex((r) => r.config === cfg);
  const run = state.runs?.[i];
  const host = el.querySelector('[data-slot="inspect"]');
  if (!run) return;
  if (host.dataset.cfg === cfg && seq !== null) { const story = host.querySelector('[data-pane="story"]'); if (story?._seek) { story._seek(seq); story.scrollIntoView({ behavior: "smooth", block: "start" }); } return; }
  host.dataset.cfg = cfg;
  host.innerHTML = `<div class="card-head"><div><h3>Inside ${esc(cfg)}: propagation and recovery</h3><p>Step through the recorded run. The rail map replays provenance up to the current event: the faulted read, the records derived from it, the verifier's rejections, the controller's tasks, invalidation and reactivation.</p></div></div><div data-slot="run"></div>`;
  const meta = await metaP();
  const firstFault = run.events.find((e) => e.type === "invalidation") || run.events.find((e) => e.type === "fault_injected");
  renderHarnessRun(host.querySelector('[data-slot="run"]'), run, { compact: true, meta, startSeq: seq ?? (firstFault ? firstFault.seq : null) });
  if (seq !== null) host.scrollIntoView({ behavior: "smooth", block: "start" });
}

// ------------------------------------------------------------------ swimlanes

const LEGEND = [["fault", "fault injected (hidden)"], ["reject", "verifier rejection"], ["controller", "controller decision"], ["alarm", "alarm"], ["invalidation", "invalidation"], ["reactivated", "reactivation"], ["unavailable", "unavailable / fallback"], ["finish", "run finished"]];

function markOf(e) {
  if (e.type === "fault_injected") return "fault";
  if (e.type === "verdict" && e.data?.verdict?.decision === "reject") return "reject";
  if (e.type === "controller") return "controller";
  if (e.type === "alarm") return "alarm";
  if (e.type === "invalidation") return "invalidation";
  if (e.type === "reactivated") return "reactivated";
  if (e.type === "unavailable") return "unavailable";
  if (e.type === "run_finished") return "finish";
  return null;
}

function markSVG(kind, x, y, s = 14) {
  const h = s / 2;
  switch (kind) {
    case "fault": return `<svg width="${s}" height="${s}" style="vertical-align:-2px;margin-right:6px"><path d="M${h + 1} 0 L${s} ${s} H1 Z" fill="var(--critical)"/></svg>`;
    case "reject": return `<svg width="${s}" height="${s}" style="vertical-align:-2px;margin-right:6px"><path d="M2 2 L${s - 2} ${s - 2} M${s - 2} 2 L2 ${s - 2}" stroke="var(--s7)" stroke-width="2.4" stroke-linecap="round"/></svg>`;
    case "controller": return `<svg width="${s}" height="${s}" style="vertical-align:-2px;margin-right:6px"><path d="M${h} 0 L${s} ${h} L${h} ${s} L0 ${h} Z" fill="var(--s1)"/></svg>`;
    case "alarm": return `<svg width="${s}" height="${s}" style="vertical-align:-2px;margin-right:6px"><circle cx="${h}" cy="${h}" r="${h - 1}" fill="var(--surface)" stroke="var(--critical)" stroke-width="2.2"/></svg>`;
    case "invalidation": return `<svg width="${s}" height="${s}" style="vertical-align:-2px;margin-right:6px"><path d="M0 1 H${s} L${h} ${s} Z" fill="var(--serious)"/></svg>`;
    case "reactivated": return `<svg width="${s}" height="${s}" style="vertical-align:-2px;margin-right:6px"><circle cx="${h}" cy="${h}" r="${h - 1}" fill="var(--good)"/></svg>`;
    case "unavailable": return `<svg width="${s}" height="${s}" style="vertical-align:-2px;margin-right:6px"><rect x="1" y="1" width="${s - 2}" height="${s - 2}" rx="2" fill="var(--warning)"/></svg>`;
    case "finish": return `<svg width="${s}" height="${s}" style="vertical-align:-2px;margin-right:6px"><rect x="${h - 1.5}" y="0" width="3" height="${s}" fill="var(--ink)"/></svg>`;
    default: return "";
  }
}
function markShape(kind, x, y) {
  switch (kind) {
    case "fault": return `<path d="M${x} ${y - 8} L${x + 7} ${y + 6} H${x - 7} Z" fill="var(--critical)" stroke="var(--surface)" stroke-width="1.5"/>`;
    case "reject": return `<path d="M${x - 5} ${y - 5} L${x + 5} ${y + 5} M${x + 5} ${y - 5} L${x - 5} ${y + 5}" stroke="var(--s7)" stroke-width="2.4" stroke-linecap="round"/>`;
    case "controller": return `<path d="M${x} ${y - 7} L${x + 7} ${y} L${x} ${y + 7} L${x - 7} ${y} Z" fill="var(--s1)" stroke="var(--surface)" stroke-width="1.5"/>`;
    case "alarm": return `<circle cx="${x}" cy="${y}" r="7" fill="var(--surface)" stroke="var(--critical)" stroke-width="2.4"/><text x="${x}" y="${y + 4}" text-anchor="middle" font-size="10" font-weight="700" fill="var(--critical-ink)">!</text>`;
    case "invalidation": return `<path d="M${x - 8} ${y - 7} H${x + 8} L${x} ${y + 8} Z" fill="var(--serious)" stroke="var(--surface)" stroke-width="1.5"/>`;
    case "reactivated": return `<circle cx="${x}" cy="${y}" r="7" fill="var(--good)" stroke="var(--surface)" stroke-width="2"/>`;
    case "unavailable": return `<rect x="${x - 6}" y="${y - 6}" width="12" height="12" rx="2" fill="var(--warning)" stroke="var(--surface)" stroke-width="1.5"/>`;
    case "finish": return `<rect x="${x - 1.5}" y="${y - 12}" width="3" height="24" fill="var(--ink)"/>`;
    default: return "";
  }
}

function drawSwim(el, batch, runs) {
  const host = el.querySelector('[data-slot="swim"]');
  const lanes = runs.map((run, i) => {
    const turns = turnsOf(run.events);
    const marks = run.events.map((e, j) => ({ e, turn: turns[j], kind: markOf(e) })).filter((m) => m.kind);
    return { cfg: batch.runs[i].config, run, marks, maxTurn: Math.max(1, ...turns), outcome: batch.runs[i].score.outcome };
  });
  const maxTurn = Math.max(...lanes.map((l) => l.maxTurn));
  const W = Math.max(680, host.clientWidth || 900), pl = 84, pr = 108, laneH = 56, top = 28;
  const H = top + lanes.length * laneH + 10;
  const x = (t) => pl + (W - pl - pr) * (t / maxTurn);
  let out = "";
  const step = maxTurn > 40 ? 10 : maxTurn > 16 ? 5 : 2;
  for (let t = 0; t <= maxTurn; t += step) out += `<line x1="${x(t)}" x2="${x(t)}" y1="${top - 6}" y2="${H - 6}" stroke="var(--grid)"/><text x="${x(t)}" y="${top - 12}" text-anchor="middle" font-size="11" fill="var(--ink-3)">${t === 0 ? "turn 0" : t}</text>`;
  lanes.forEach((ln, i) => {
    const y = top + i * laneH + laneH / 2;
    out += `<text class="lane-label" data-cfg="${esc(ln.cfg)}" x="${pl - 14}" y="${y + 4}" text-anchor="end" font-family="var(--mono)" font-size="13" fill="var(--ink)">${esc(ln.cfg)}</text>`;
    out += `<line x1="${x(0)}" x2="${x(ln.maxTurn)}" y1="${y}" y2="${y}" stroke="var(--line-strong)" stroke-width="2"/>`;
    // jitter marks that share a turn so each stays visible
    const slot = new Map();
    ln.marks.forEach((m, k) => {
      const key = m.turn; const n = slot.get(key) || 0; slot.set(key, n + 1);
      const dx = (n % 4) * 9 - 4, dy = n >= 4 ? 12 : 0;
      out += `<g class="smark" data-lane="${i}" data-k="${k}" style="cursor:pointer">${markShape(m.kind, x(m.turn) + dx, y + dy - (n >= 4 ? 6 : 0))}<rect x="${x(m.turn) + dx - 9}" y="${y - 12}" width="18" height="24" fill="transparent"/></g>`;
    });
    const [lvl, txt] = { correct: ["good", "correct"], silent_wrong: ["critical", "silent wrong"], abstained: ["warning", "abstained"] }[ln.outcome] || ["neutral", ln.outcome || "unfinished"];
    out += `<text x="${W - pr + 14}" y="${y + 4}" font-size="12.5" font-weight="600" fill="var(--${lvl === "neutral" ? "ink-2" : lvl + "-ink"})">${esc(txt)}</text>`;
  });
  host.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Recovery timelines per configuration">${out}</svg>`;
  host.querySelectorAll(".smark").forEach((g) => {
    const ln = lanes[+g.dataset.lane], m = ln.marks[+g.dataset.k];
    g.addEventListener("mousemove", (ev) => showTip(ev, `<div class="t-h">${esc(ln.cfg)} · turn ${m.turn} · #${m.e.seq}</div>${describe(m.e).text}`));
    g.addEventListener("mouseleave", hideTip);
    g.addEventListener("click", () => { hideTip(); selectLane(el, ln.cfg, m.e.seq); });
  });
}

function drawCounts(host, batch, runs) {
  const rows = [
    ["Faults fired (hidden)", (ev) => ev.filter((e) => e.type === "fault_injected").length],
    ["Verifier reject verdicts", (ev) => ev.filter((e) => e.type === "verdict" && e.data.verdict?.decision === "reject").length],
    ["Records rejected", (ev) => ev.filter((e) => e.type === "record_status" && e.data.status === "rejected").length],
    ["Re-read tasks", (ev) => ev.filter((e) => e.type === "task_added" && e.data.task?.kind === "reread").length],
    ["Alternative-source tasks", (ev) => ev.filter((e) => e.type === "task_added" && e.data.task?.kind === "alt_source").length],
    ["Controller decisions", (ev) => ev.filter((e) => e.type === "controller").length],
    ["Alarms", (ev) => ev.filter((e) => e.type === "alarm").length],
    ["Records invalidated", (ev) => ev.filter((e) => e.type === "invalidation").reduce((a, e) => a + (e.data.invalidated?.length || 0), 0)],
    ["Records suspended", (ev) => ev.filter((e) => e.type === "invalidation").reduce((a, e) => a + (e.data.suspended?.length || 0), 0)],
    ["Records reactivated", (ev) => ev.filter((e) => e.type === "reactivated").reduce((a, e) => a + Object.keys(e.data.rewired || {}).length, 0)],
    ["Companies marked unavailable", (ev) => ev.filter((e) => e.type === "unavailable").length],
    ["Agent calls", (ev) => ev.filter((e) => e.type === "llm_call").length],
    ["Events in the log", (ev) => ev.length],
  ];
  host.innerHTML = `<div class="table-wrap"><table><thead><tr><th></th>${batch.runs.map((r) => `<th class="r mono">${esc(r.config)}</th>`).join("")}</tr></thead><tbody>
    ${rows.map(([name, fn]) => { const vals = runs.map((r) => fn(r.events)); const mx = Math.max(...vals); return `<tr><td>${name}</td>${vals.map((v) => `<td class="r ${v === mx && mx > 0 && new Set(vals).size > 1 ? "" : "faint"}" style="${v === mx && mx > 0 && new Set(vals).size > 1 ? "font-weight:600" : ""}">${fmt(v)}</td>`).join("")}</tr>`; }).join("")}
    <tr><td><b>Outcome</b></td>${batch.runs.map((r) => `<td class="r">${outcomeChip(r.score.outcome)}</td>`).join("")}</tr></tbody></table></div>`;
}

// =================================================================== policy lab

const POLICY_INFO = {
  latent: ["Latent-mode controller", "proposed: tracks persistence z and verifier blindness v"],
  projection: ["History-independent optimum", "strong baseline: one error mode, matched rates"],
  tuned_rule: ["Tuned rule", "best fixed or escalation rule under the assumed model"],
  fixed_check: ["Always re-check", "check again until accepted or out of budget"],
  fixed_same: ["Always retry (same method)", "same context, same method"],
  fixed_diverse: ["Always diversify", "change context and method"],
  escalate_0: ["Escalate at once", "diversify from the first rejection"],
  escalate_1: ["Escalate after 1", "retry once, then diversify"],
  escalate_2: ["Escalate after 2", "retry twice, then diversify"],
};
const PRESETS = {
  note: ["Note example (14 Dec)", { pi: 0.35, blind: 0.25, rho: 0.9, sigma: 0, coupling: 0, assumption: "truth" }],
  maxgain: ["Largest grid gain", { pi: 0.6, blind: 0.45, rho: 0.6, sigma: 0, coupling: 0, assumption: "truth" }],
  locking: ["Verdict locking σ = 0.9", { pi: 0.6, blind: 0.45, rho: 0.6, sigma: 0.9, coupling: 0.5, assumption: "truth" }],
  unaware: ["Controller ignores σ", { pi: 0.6, blind: 0.45, rho: 0.6, sigma: 0.9, coupling: 0.5, assumption: "ignore_sigma" }],
};
const SLIDERS = [
  ["pi", "π · P(persistent error mode)", 0.01, 0.99, 0.01, "How often an episode has a persistent error tendency z."],
  ["blind", "P(blind verifier mode)", 0.01, 0.99, 0.01, "How often the verifier is in its weak mode v (misses more errors)."],
  ["rho", "ρ · persistence of a same-method retry", 0, 1, 0.01, "P(still wrong after retrying the same way | persistent mode)."],
  ["sigma", "σ · verdict locking", 0, 0.99, 0.01, "P(the verifier repeats its earlier verdict on the same candidate)."],
  ["coupling", "persistence–blindness coupling", 0, 0.95, 0.05, "Correlation between z and v: the same source fools generator and verifier."],
];
const LOSSES = [["loss_wrong", "Loss of accepting a wrong answer", 0.5, 50, 0.5], ["loss_abstain", "Loss of abstaining", 0, 10, 0.1], ["loss_unit", "Loss per budget unit", 0, 1, 0.01]];
const lab = { pi: 0.35, blind: 0.25, rho: 0.9, sigma: 0, coupling: 0, loss_wrong: 10, loss_abstain: 2, loss_unit: 0.1, budget: 6, assumption: "truth", policy: "latent", node: 1 };

async function renderPolicyLab(el) {
  el.innerHTML = `<div class="split">
    <form class="panel" onsubmit="return false" aria-label="Policy lab settings">
      <section class="stack-sm"><h4>Scenarios</h4><div class="row">${Object.entries(PRESETS).map(([k, [l]]) => `<button type="button" class="chipbtn" data-preset="${k}">${esc(l)}</button>`).join("")}</div></section>
      <section class="stack-sm"><h4>The true world</h4>${SLIDERS.map(([k, l, a, b, st, hint]) => sliderHTML(k, l, a, b, st, hint)).join("")}</section>
      <section class="stack-sm"><h4>What the controller assumes</h4>
        <select name="assumption"><option value="truth">The true model</option><option value="ignore_sigma">Independent re-checks (σ = 0)</option><option value="ignore_coupling">No persistence–blindness coupling</option></select>
        <p class="xs faint" style="margin:0">Policies are built on the assumed model and evaluated on the true one.</p></section>
      <section class="stack-sm"><h4>Budget and loss</h4>
        <div class="slider-row"><label for="budget">Budget after the first rejection</label><output data-out="budget"></output><input id="budget" type="range" name="budget" min="1" max="8" step="1"><span class="hint">Costs: check 1, same-method retry 2, diversified retry 3.</span></div>
        ${LOSSES.map(([k, l, a, b, st]) => sliderHTML(k, l, a, b, st, "")).join("")}</section>
    </form>
    <div style="min-width:0" data-slot="lab"><div class="loading">Computing…</div></div></div>`;
  const form = el.querySelector("form");
  const setForm = () => {
    for (const k of [...SLIDERS.map((s) => s[0]), ...LOSSES.map((s) => s[0]), "budget"]) { form[k].value = lab[k]; form.querySelector(`[data-out="${k}"]`).textContent = lab[k]; }
    form.assumption.value = lab.assumption;
  };
  setForm();
  const recompute = debounce(() => compute(el), 140);
  form.addEventListener("input", (e) => {
    const t = e.target; if (!t.name) return;
    lab[t.name] = t.name === "assumption" ? t.value : +t.value;
    const o = form.querySelector(`[data-out="${t.name}"]`); if (o) o.textContent = t.value;
    recompute();
  });
  form.querySelectorAll("[data-preset]").forEach((b) => b.addEventListener("click", () => { Object.assign(lab, PRESETS[b.dataset.preset][1]); setForm(); compute(el); }));
  await compute(el);
}

function sliderHTML(k, l, a, b, st, hint) {
  return `<div class="slider-row"><label for="sl-${k}">${l}</label><output data-out="${k}"></output><input id="sl-${k}" type="range" name="${k}" min="${a}" max="${b}" step="${st}">${hint ? `<span class="hint">${hint}</span>` : ""}</div>`;
}

let reqId = 0;
async function compute(el) {
  const id = ++reqId;
  const host = el.querySelector('[data-slot="lab"]');
  try {
    const res = await api("/api/playground/policy", { ...lab });
    if (id !== reqId) return;
    state.policy = res;
    const nodes = flatten(res.tree.root);
    if (!nodes.some((n) => n.id === lab.node)) lab.node = 1;
    drawLab(host, res);
  } catch (e) { host.innerHTML = `<div class="card"><p class="error">${esc(e.message)}</p></div>`; }
}

function flatten(root) { const out = []; const go = (n, parent, obs, p) => { out.push({ ...n, parent, obs, p }); for (const c of n.children || []) go(c.node, n.id, c.obs, c.p); }; go(root, null, null, 1); return out; }

function drawLab(host, res) {
  const names = Object.keys(res.outcomes).sort((a, b) => res.outcomes[a].loss - res.outcomes[b].loss);
  const best = res.outcomes[names[0]].loss;
  const lat = res.outcomes.latent, prj = res.outcomes.projection;
  const gain = prj.loss - lat.loss;
  const tradeoff = Math.abs(gain) < 1e-9 ? "The latent controller and the history-independent optimum act identically here."
    : gain > 0 ? `The latent controller's expected loss is lower by ${fmt(gain, 4)}; it accepts ${lat.wrong > prj.wrong ? "<b>more</b>" : "fewer"} wrong answers (${fmt(lat.wrong, 3)} vs ${fmt(prj.wrong, 3)}) and abstains ${lat.abstain < prj.abstain ? "less" : "more"} (${fmt(lat.abstain, 3)} vs ${fmt(prj.abstain, 3)}).`
    : `The history-independent optimum does better here by ${fmt(-gain, 4)} (the latent controller's model is misspecified).`;
  host.innerHTML = `${kindBanner("exact", res.kind_note + ` The controller assumes: ${res.assumption_text}.`)}
    <div class="card"><div class="card-head"><div><h3>Every policy on this scenario</h3><p>After a first rejection (probability ${fmt(res.p_first_reject, 3)} under this model), each policy spends at most ${res.budget} budget units. Components are reported separately; expected loss = ${fmt(res.loss.wrong)}·wrong + ${fmt(res.loss.abstain)}·abstain + ${fmt(res.loss.unit)}·cost. Click a policy to see its decision tree.</p></div></div>
      <div class="legend" style="margin-bottom:10px"><span><span class="sw" style="background:var(--good)"></span>correct accepted</span><span><span class="sw" style="background:var(--critical)"></span>wrong accepted (false acceptance)</span><span><span class="sw" style="background:var(--neutral)"></span>abstained</span></div>
      <div class="table-wrap"><table class="policy-table"><thead><tr><th>Policy</th><th style="min-width:180px">Outcome mix</th><th class="r">Wrong</th><th class="r">Abstain</th><th class="r">Cost</th><th class="r">Expected loss</th><th>First action</th></tr></thead><tbody>
      ${names.map((n) => { const o = res.outcomes[n], [t, sub] = POLICY_INFO[n] || [n, ""]; return `<tr class="click ${n === res.policy ? "on" : ""}" data-pol="${n}">
        <td><div class="pname">${esc(t)}${o.loss - best < 1e-9 ? '<span class="best">lowest loss</span>' : ""}<small>${esc(n === "tuned_rule" ? `${sub} (→ ${res.tuned_rule_choice})` : sub)}</small></div></td>
        <td><div class="stackbar" title="correct ${fmt(o.correct, 3)} · wrong ${fmt(o.wrong, 3)} · abstain ${fmt(o.abstain, 3)}">${[["correct", "var(--good)"], ["wrong", "var(--critical)"], ["abstain", "var(--neutral)"]].filter(([k]) => o[k] > 0.0005).map(([k, c]) => `<span style="width:${100 * o[k]}%;background:${c}"></span>`).join("")}</div></td>
        <td class="r">${fmt(o.wrong, 3)}</td><td class="r">${fmt(o.abstain, 3)}</td><td class="r">${fmt(o.cost_units, 2)}</td><td class="r"><b>${fmt(o.loss, 4)}</b></td><td><span class="tag">${esc(o.first)}</span></td></tr>`; }).join("")}
      </tbody></table></div>
      <p class="small" style="margin:12px 0 0"><b>Reading.</b> ${tradeoff}</p></div>
    <div class="card"><div class="card-head"><div><h3>Decision tree: ${esc((POLICY_INFO[res.policy] || [res.policy])[0])}</h3><p>Every branch the policy can take, with probabilities under the true model. Edges: ✕ the verifier rejects, ✓ it accepts, with the branch probability; line and box weight follow the probability of reaching a node. Click a node to see what the controller believes there${["latent", "projection"].includes(res.policy) ? " and the expected loss of each option it weighed" : ""}.</p></div><span class="tag plain">${res.tree.nodes} nodes · exact</span></div>
      <div class="grid" style="grid-template-columns:minmax(0,1fr) 300px;align-items:start" data-slot="treegrid"><div><div class="tree-wrap" data-slot="tree"></div><p class="small muted" data-slot="treehint" hidden style="margin:6px 0 0">The tree is wider than the panel: scroll sideways to see the deeper branches.</p></div><div class="inspector" data-slot="node"></div></div></div>`;
  host.querySelectorAll("tr[data-pol]").forEach((tr) => tr.addEventListener("click", () => { lab.policy = tr.dataset.pol; lab.node = 1; compute(host.closest(".split")); }));
  drawTree(host, res);
  fitTree(host);
}

// Keep the node panel beside the tree only while the whole tree still fits; else stack it below.
function fitTree(host) {
  const grid = host.querySelector('[data-slot="treegrid"]'), tree = host.querySelector('[data-slot="tree"]');
  grid.style.gridTemplateColumns = innerWidth < 1100 ? "minmax(0,1fr)" : "minmax(0,1fr) 300px";
  if (tree.scrollWidth > tree.clientWidth + 2) grid.style.gridTemplateColumns = "minmax(0,1fr)";
  host.querySelector('[data-slot="treehint"]').hidden = tree.scrollWidth <= tree.clientWidth + 2;
}

function drawTree(host, res) {
  const root = res.tree.root;
  const NW = 134, NH = 46, GX = 186, GY = 60;
  let leaf = 0;
  const pos = new Map();
  const place = (n, depth) => {
    if (!n.children || !n.children.length) { pos.set(n.id, { x: 16 + depth * GX, y: 16 + leaf * GY }); leaf += 1; return; }
    n.children.forEach((c) => place(c.node, depth + 1));
    const ys = n.children.map((c) => pos.get(c.node.id).y);
    pos.set(n.id, { x: 16 + depth * GX, y: (Math.min(...ys) + Math.max(...ys)) / 2 });
  };
  place(root, 0);
  const all = flatten(root);
  const W = 32 + Math.max(...all.map((n) => pos.get(n.id).x)) + NW, H = 32 + Math.max(...all.map((n) => pos.get(n.id).y)) + NH;
  let edges = "", nodes = "";
  const walk = (n) => {
    const a = pos.get(n.id);
    for (const c of n.children || []) {
      const b = pos.get(c.node.id);
      const x1 = a.x + NW, y1 = a.y + NH / 2, x2 = b.x, y2 = b.y + NH / 2, mx = (x1 + x2) / 2;
      edges += `<path class="tedge" d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}" stroke-width="${1 + 4 * Math.sqrt(c.node.reach)}" ${c.obs === "accept" ? 'stroke-dasharray="5 3"' : ""}/>`;
      edges += `<text class="tedge-label" x="${x2 - 4}" y="${y2 - 4}" text-anchor="end">${c.obs === "reject" ? "✕" : "✓"} ${fmt(c.p, 2)}</text>`;
      walk(c.node);
    }
  };
  walk(root);
  for (const n of all) {
    const p = pos.get(n.id);
    const sw = 1 + 3 * Math.sqrt(n.reach);
    let body;
    if (n.action === "accept") {
      const r = n.result, tot = r.correct + r.wrong || 1;
      const wc = (NW - 20) * (r.correct / tot);
      body = `<text x="${p.x + 10}" y="${p.y + 18}" font-weight="600">accept</text><text class="sub" x="${p.x + NW - 10}" y="${p.y + 18}" text-anchor="end">P ${fmt(n.reach, 3)}</text>
        <rect x="${p.x + 10}" y="${p.y + 28}" width="${Math.max(0, wc - 1)}" height="8" rx="2" fill="var(--good)"/><rect x="${p.x + 10 + wc + 1}" y="${p.y + 28}" width="${Math.max(0, NW - 20 - wc - 1)}" height="8" rx="2" fill="var(--critical)"/>`;
    } else if (n.action === "abstain") {
      body = `<text x="${p.x + 10}" y="${p.y + 18}" font-weight="600">abstain</text><text class="sub" x="${p.x + NW - 10}" y="${p.y + 18}" text-anchor="end">P ${fmt(n.reach, 3)}</text><rect x="${p.x + 10}" y="${p.y + 28}" width="${NW - 20}" height="8" rx="2" fill="var(--neutral)"/>`;
    } else {
      body = `<text x="${p.x + 10}" y="${p.y + 19}" font-weight="600">${esc(n.action)} <tspan class="sub" font-weight="400">−${n.cost}</tspan></text><text class="sub" x="${p.x + NW - 10}" y="${p.y + 19}" text-anchor="end">P ${fmt(n.reach, 3)}</text>
        <text class="sub" x="${p.x + 10}" y="${p.y + 36}">budget ${n.budget} · P(wrong) ${fmt(n.belief.wrong, 2)}</text>`;
    }
    nodes += `<g class="tnode ${n.id === lab.node ? "on" : ""}" data-id="${n.id}"><rect class="box" x="${p.x}" y="${p.y}" width="${NW}" height="${NH}" rx="8" style="stroke-width:${n.id === lab.node ? 2.4 : sw}"/>${body}</g>`;
  }
  const rootP = pos.get(root.id);
  const head = `<text x="${rootP.x}" y="${rootP.y - 6}" font-size="11" fill="var(--ink-3)">after the first rejection</text>`;
  const tree = host.querySelector('[data-slot="tree"]');
  tree.innerHTML = `<svg viewBox="0 0 ${W} ${H + 10}" width="${W}" height="${H + 10}" role="img" aria-label="Policy decision tree">${head}${edges}${nodes}</svg>`;
  tree.querySelectorAll(".tnode").forEach((g) => g.addEventListener("click", () => { lab.node = +g.dataset.id; const sx = tree.scrollLeft, sy = tree.scrollTop; drawTree(host, res); const t2 = host.querySelector('[data-slot="tree"]'); t2.scrollLeft = sx; t2.scrollTop = sy; }));
  drawNode(host, res, all.find((n) => n.id === lab.node) || all[0]);
}

function drawNode(host, res, n) {
  const el = host.querySelector('[data-slot="node"]');
  const ident = res.modes_identifiable;
  const rows = [["wrong", "P(current answer wrong)"], ["persistent", "P(persistent mode)"], ["blind", "P(blind verifier)"], ...(n.belief.locked !== undefined ? [["locked", "P(verdict locked)"]] : [])];
  const path = [];
  const all = flatten(res.tree.root);
  let cur = n; while (cur && cur.parent !== null) { path.unshift(`${all.find((x) => x.id === cur.parent).action} → ${cur.obs}`); cur = all.find((x) => x.id === cur.parent); }
  const opts = n.options ? Object.entries(n.options) : null;
  const maxOpt = opts ? Math.max(...opts.filter(([, v]) => v !== null).map(([, v]) => v)) : 1;
  el.innerHTML = `<h4>Node ${n.id}</h4>
    <p class="small muted" style="margin-bottom:8px">${path.length ? "History: " + esc(path.join(", ")) : "The first rejection has just happened."}<br>Reached with probability <b>${fmt(n.reach, 4)}</b>; budget left <b>${n.budget}</b>; action <b>${esc(n.action)}</b>.</p>
    <h4 style="margin-top:12px">Belief: controller <span style="color:var(--s1)">■</span> vs truth <span style="color:var(--s2)">■</span></h4>
    <div class="bars">${rows.map(([k, l]) => { const dis = !ident && ["persistent", "blind"].includes(k); return `<div class="bar-row"><span class="xs">${l}</span><div><div class="track" title="controller ${fmt(n.belief[k], 3)}"><div class="fill" style="width:${dis ? 0 : 100 * n.belief[k]}%"></div></div><div class="track" style="margin-top:3px" title="truth ${fmt(n.truth[k], 3)}"><div class="fill alt" style="width:${100 * n.truth[k]}%"></div></div></div><span class="v xs">${dis ? "n/a" : fmt(n.belief[k], 2)}<br><span class="faint">${fmt(n.truth[k], 2)}</span></span></div>`; }).join("")}</div>
    ${!ident ? `<p class="xs faint" style="margin-top:6px">This controller has a single error mode, so it holds no belief about z or v.</p>` : ""}
    ${opts ? `<h4 style="margin-top:14px">Expected loss of each option (controller's model)</h4><div class="bars">${opts.map(([k, v]) => `<div class="bar-row ${k === n.action ? "chosen" : ""}"><span class="xs">${esc(k)}${k === n.action ? " ✓" : ""}</span><div class="track">${v === null ? "" : `<div class="fill" style="width:${100 * v / maxOpt}%;background:${k === n.action ? "var(--ink)" : "var(--line-strong)"}"></div>`}</div><span class="v xs">${v === null ? "over budget" : fmt(v, 3)}</span></div>`).join("")}</div><p class="xs faint" style="margin-top:6px">The controller picks the option with the lowest expected loss; accept costs ${fmt(res.loss.wrong)} × P(wrong).</p>`
      : `<p class="xs faint" style="margin-top:12px">Rule-based policies do not weigh options; they follow their rule.</p>`}`;
}
