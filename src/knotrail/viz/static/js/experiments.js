// Experiments: aggregated results, grouped by evidence kind so kinds never mix.

import { esc, fmt, pct, ago, kindBadge, kindBanner, statusChip, outcomeChip, cached, segmented, bindSegmented, showTip, hideTip } from "./core.js";

const TABS = [["harness", "Harness comparison"], ["pilot", "Recurrence pilot"], ["coverage", "Verifier coverage"], ["live", "Live readiness"]];
const CONFIG_ORDER = ["R", "S+V", "D", "D+V", "D+K", "D+V+K"];
const COND_ORDER = ["C0", "C1", "C3_explicit", "C3_implicit"];
const OUT_COLORS = [["correct", "var(--good)"], ["silent_wrong", "var(--critical)"], ["abstained", "var(--warning)"]];
const filt = { structure: "all", depth: "all" };

export async function renderExperiments(main, rest) {
  const data = await cached("/api/experiments");
  main.innerHTML = `<div class="page">
    <div class="page-head"><div><div class="eyebrow">Experiments</div><h1>Aggregated results</h1><p class="lede">Results computed over many runs or written by experiment commands. Each block names its evidence kind and the file or folder it was read from. Individual traces live in <a href="#/executions">Executions</a>.</p></div></div>
    <div class="tabs" role="tablist">${TABS.map(([k, l]) => `<a href="#/experiments/${k}" data-tab="${k}" role="tab">${l}</a>`).join("")}</div>
    <div data-slot="tab"></div></div>`;
  const update = (r) => {
    const tab = TABS.some(([k]) => k === r[0]) ? r[0] : "harness";
    main.querySelectorAll("[data-tab]").forEach((a) => { a.classList.toggle("on", a.dataset.tab === tab); a.setAttribute("aria-selected", String(a.dataset.tab === tab)); });
    const el = main.querySelector('[data-slot="tab"]');
    ({ harness: drawHarness, pilot: drawPilot, coverage: drawCoverage, live: drawLive })[tab](el, data);
  };
  update(rest);
  return { update };
}

// ------------------------------------------------------------------ harness grid

function drawHarness(el, data) {
  const kinds = [...new Set(data.harness.map((r) => r.model_kind))];
  if (!kinds.length) {
    el.innerHTML = `<div class="card"><p class="muted">No finished harness runs outside the ad hoc folders. Run <code>uv run knotrail bench</code> to record the scripted comparison grid.</p></div>`;
    return;
  }
  el.innerHTML = `<div class="row" style="margin-bottom:14px"><span class="small muted">Structure</span>${segmented("structure", [["all", "all"], ["deep", "deep"], ["flat", "flat"]], filt.structure)}<span class="small muted" style="margin-left:10px">Stages</span>${segmented("depth", [["all", "all"], ["3", "3"], ["6", "6"]], filt.depth)}</div><div data-slot="grids"></div>`;
  bindSegmented(el, (name, v) => { filt[name] = v; draw(); });
  const draw = () => {
    const rows = data.harness.filter((r) => (filt.structure === "all" || r.structure === filt.structure) && (filt.depth === "all" || String(r.depth) === filt.depth));
    el.querySelector('[data-slot="grids"]').innerHTML = kinds.map((k) => gridFor(k, rows.filter((r) => r.model_kind === k), data)).join("");
    el.querySelectorAll(".cellbar").forEach((c) => {
      c.addEventListener("mousemove", (e) => showTip(e, c.dataset.tip));
      c.addEventListener("mouseleave", hideTip);
    });
    el.querySelectorAll("th button.sort").forEach((b) => b.addEventListener("click", () => { sortKey = sortKey === b.dataset.k ? "-" + b.dataset.k : b.dataset.k; draw(); }));
  };
  draw();
}

let sortKey = "";
function gridFor(kind, rows, data) {
  const configs = CONFIG_ORDER.filter((c) => rows.some((r) => r.label === c));
  const conds = COND_ORDER.filter((c) => rows.some((r) => r.condition === c));
  const agg = (cfg, cond) => {
    const rs = rows.filter((r) => r.label === cfg && r.condition === cond);
    const n = rs.reduce((a, r) => a + r.n, 0);
    const out = {}; for (const r of rs) for (const [o, c] of Object.entries(r.outcomes)) out[o] = (out[o] || 0) + c;
    const acc = n ? rs.reduce((a, r) => a + r.decision_accuracy * r.n, 0) / n : null;
    const inv = rs.reduce((a, r) => a + r.invalidation_matches, 0), invOf = rs.reduce((a, r) => a + r.with_invalidation, 0);
    return { n, out, acc, inv, invOf, rej: n ? rs.reduce((a, r) => a + r.rejections * r.n, 0) / n : 0, ctl: n ? rs.reduce((a, r) => a + r.controller_transitions * r.n, 0) / n : 0 };
  };
  const meta = kind === "scripted" && data.bench_meta ? ` Agent settings: alarm response <b>${esc(data.bench_meta.scripted.alarm_response)}</b>, wrong-row rate ${esc(data.bench_meta.scripted.p_wrong_row)}.` : "";
  const sorted = [...rows].sort((a, b) => { if (!sortKey) return 0; const k = sortKey.replace("-", ""), s = sortKey.startsWith("-") ? -1 : 1; return (a[k] > b[k] ? 1 : a[k] < b[k] ? -1 : 0) * s; });
  const th = (k, l, r = "") => `<th class="${r}"><button class="sort" data-k="${k}">${l}${sortKey.replace("-", "") === k ? (sortKey.startsWith("-") ? " ↓" : " ↑") : ""}</button></th>`;
  return `<div class="card"><div class="card-head"><div><div class="eyebrow">${kindBadge(kind)} <span>${esc(kind === "scripted" ? "runs/bench" : kind)} · ${rows.reduce((a, r) => a + r.n, 0)} runs</span></div><h2>Outcome by configuration and condition</h2>
      <p>Each cell pools the matching runs (all task families, structures and depths in the filter). Bars show how the runs ended; the number is the mean decision accuracy.${meta}</p></div></div>
    <div class="legend" style="margin-bottom:10px">${OUT_COLORS.map(([o, c]) => `<span><span class="sw" style="background:${c}"></span>${{ correct: "correct", silent_wrong: "silent wrong", abstained: "abstained" }[o]}</span>`).join("")}</div>
    <div class="table-wrap"><table><thead><tr><th>Configuration</th>${conds.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>
    ${configs.map((cfg) => `<tr><td class="mono"><b>${esc(cfg)}</b></td>${conds.map((cond) => { const a = agg(cfg, cond); if (!a.n) return "<td class='faint'>–</td>"; const tip = `<div class='t-h'>${esc(cfg)} · ${esc(cond)}</div>${a.n} runs: ${Object.entries(a.out).map(([o, c]) => `${esc(o)} ${c}`).join(", ")}<br>mean decision accuracy ${fmt(a.acc, 3)}<br>mean rejected records ${fmt(a.rej, 1)} · controller decisions ${fmt(a.ctl, 1)}${a.invOf ? `<br>invalidation matched the oracle in ${a.inv} of ${a.invOf}` : ""}`;
      return `<td><div class="cellbar" data-tip="${esc(tip)}" style="cursor:default"><div class="row" style="gap:8px;flex-wrap:nowrap"><div class="stackbar" style="width:110px;height:12px;flex:none">${OUT_COLORS.filter(([o]) => a.out[o]).map(([o, c]) => `<span style="width:${100 * a.out[o] / a.n}%;background:${c}"></span>`).join("")}</div><b class="num">${a.acc.toFixed(2)}</b></div><div class="xs faint">${a.out.correct || 0}/${a.n} correct${a.invOf ? ` · inval. ${a.inv}/${a.invOf}` : ""}</div></div></td>`; }).join("")}</tr>`).join("")}
    </tbody></table></div>
    <details style="margin-top:14px"><summary class="small" style="cursor:pointer">All ${rows.length} groups (sortable)</summary><div class="table-wrap" style="margin-top:10px;max-height:480px;overflow:auto"><table><thead><tr>${th("label", "Config")}${th("condition", "Condition")}${th("structure", "Structure")}${th("depth", "Depth", "r")}${th("n", "n", "r")}${th("decision_accuracy", "Decision acc.", "r")}<th>Outcomes</th>${th("rejections", "Rejected records", "r")}${th("controller_transitions", "K decisions", "r")}${th("llm_calls", "Calls", "r")}${th("prompt_tokens", "Prompt tokens", "r")}${th("cost_usd", "Cost", "r")}</tr></thead><tbody>
    ${sorted.map((r) => `<tr><td class="mono">${esc(r.label)}</td><td>${esc(r.condition)}</td><td>${esc(r.structure)}</td><td class="r">${r.depth}</td><td class="r">${r.n}</td><td class="r">${fmt(r.decision_accuracy, 2)}</td><td class="small">${Object.entries(r.outcomes).map(([o, c]) => `${esc(o)} ${c}`).join(", ")}</td><td class="r">${fmt(r.rejections, 1)}</td><td class="r">${fmt(r.controller_transitions, 1)}</td><td class="r">${fmt(r.llm_calls, 1)}</td><td class="r">${fmt(r.prompt_tokens, 0)}</td><td class="r">${fmt(r.cost_usd, 4)}</td></tr>`).join("")}
    </tbody></table></div></details>
    <p class="xs faint" style="margin-top:12px">${esc(kind === "scripted" ? "A deterministic rule-based agent: these numbers show how the harness mechanics interact with the injected faults. They are not evidence about any language model." : "")}</p></div>`;
}

// ------------------------------------------------------------------ pilot

const VERDICT_COLORS = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--s5)"];
function drawPilot(el, data) {
  const pw = data.pilot_power;
  const runs = data.pilot_runs || [];
  const verdicts = pw ? [...new Set(Object.values(pw.scenarios).flatMap((s) => Object.keys(s.verdicts)))] : [];
  const meanKeys = pw ? [...new Set(Object.values(pw.scenarios).flatMap((s) => Object.keys(s.means || {})))] : [];
  el.innerHTML = `<div class="card"><div class="card-head"><div><h2>Recorded pilot runs</h2><p>The pre-registered recurrence pilot (protocol v2 by default). Each run is an event store; open one for its tests, branches and verifier statistics.</p></div></div>
    ${runs.length ? `<div class="table-wrap"><table><thead><tr><th>Run</th><th>Kind</th><th>Protocol</th><th class="r">Events</th><th>Modified</th></tr></thead><tbody>${runs.map((r) => `<tr class="click" onclick="location.hash='#/executions/${encodeURIComponent(r.path)}'"><td class="mono"><a href="#/executions/${encodeURIComponent(r.path)}">${esc(r.path)}</a></td><td>${kindBadge(r.model_kind)}</td><td>${esc(r.protocol || "")}</td><td class="r">${fmt(r.events)}</td><td>${esc(ago(r.mtime))}</td></tr>`).join("")}</tbody></table></div>`
      : `<p class="muted">No pilot run is recorded. <code>uv run knotrail pilot simulate --out runs/pilot/simulated.sqlite</code> records a simulated one (offline, free).</p>`}
    <p class="small muted" style="margin-top:10px">The full 120-item pilot has not been run; only a two-item integration check has. A live run needs an API key, <code>KNOTRAIL_ALLOW_PAID=yes</code>, <code>--live --i-understand-this-costs-money</code> and a ledger cap; this UI cannot start one.</p></div>
    ${pw ? `<div class="card"><div class="card-head"><div><div class="eyebrow">${kindBadge("simulated")} <span>results/pilot_simulation/pilot_power_v2.json</span></div><h2>What the analysis concludes in simulated worlds</h2>
      <p>${pw.reps} simulated pilots per world, analysed exactly as a real pilot would be (protocol ${esc(pw.config.protocol)}). A good protocol should reach the right verdict in each world.</p></div></div>
      <div class="legend" style="margin-bottom:10px">${verdicts.map((v, i) => `<span><span class="sw" style="background:${VERDICT_COLORS[i % 5]}"></span>${esc(v.replaceAll("_", " "))}</span>`).join("")}</div>
      <div class="table-wrap"><table><thead><tr><th>Simulated world</th><th style="min-width:220px">Verdicts over ${pw.reps} pilots</th>${meanKeys.map((k) => `<th class="r">${esc(k)}</th>`).join("")}<th class="r">Wrong anchors</th></tr></thead><tbody>
      ${Object.entries(pw.scenarios).map(([k, v]) => `<tr><td><b>${esc(k.replaceAll("_", " "))}</b></td><td><div class="stackbar" style="height:14px" title="${esc(Object.entries(v.verdicts).map(([o, n]) => `${o} ${n}`).join(", "))}">${verdicts.filter((x) => v.verdicts[x]).map((x) => `<span style="width:${100 * v.verdicts[x] / pw.reps}%;background:${VERDICT_COLORS[verdicts.indexOf(x) % 5]}"></span>`).join("")}</div><div class="xs faint" style="margin-top:3px">${esc(Object.entries(v.verdicts).map(([o, n]) => `${o.replaceAll("_", " ")} ${n}`).join(" · "))}</div></td>${meanKeys.map((m) => `<td class="r">${fmt(v.means?.[m], 3)}</td>`).join("")}<td class="r">${fmt(v.mean_wrong_anchors, 1)}</td></tr>`).join("")}
      </tbody></table></div></div>` : ""}`;
}

// ------------------------------------------------------------------ coverage

function drawCoverage(el, data) {
  const c = data.coverage;
  if (!c) { el.innerHTML = `<div class="card"><p class="muted">No coverage results. Run <code>uv run knotrail coverage</code>.</p></div>`; return; }
  const rules = ["R1", "R2", "R3", "R4", "R5"];
  const shade = (v) => `background:color-mix(in srgb, var(--s1) ${Math.round(8 + 50 * v)}%, var(--surface));`;
  const rows = [["clean (false alarms)", c.clean], ...Object.entries(c.variants)];
  el.innerHTML = `<div class="card"><div class="card-head"><div><div class="eyebrow">${kindBadge("simulated")} <span>results/verifier_coverage/coverage.json</span></div><h2>Which verifier rule catches which fault</h2>
    <p>${esc(c.kind)}. ${fmt(c.companies)} companies in ${c.universe_seeds.length} synthetic universes. Cells show how often each rule fired; the last columns compare with the research package's own fault table.</p></div></div>
    <div class="table-wrap"><table><thead><tr><th>Variant</th><th class="r">n</th>${rules.map((r) => `<th class="r">${r}</th>`).join("")}<th class="r">reject</th><th class="r">any flag</th><th class="r">harmful</th><th class="r">harmful missed</th><th class="r">ref: any flag</th><th class="r">ref: missed</th></tr></thead><tbody>
    ${rows.map(([k, v]) => { const missed = v.harmful_missed_by_any_flag || 0; return `<tr><td><b>${esc(k)}</b>${v.persistence ? `<div class="xs faint">${esc(v.persistence)}${v.preserve_identities ? ", identities preserved" : ""}</div>` : ""}</td><td class="r">${fmt(v.n)}</td>${rules.map((r) => `<td class="r" style="${shade(v.rule_fires[r])}">${fmt(v.rule_fires[r], 3)}</td>`).join("")}<td class="r">${fmt(v.reject, 3)}</td><td class="r">${fmt(v.any_flag, 3)}</td><td class="r">${fmt(v.harmful, 3)}</td><td class="r">${missed > 0 ? statusChip("critical", fmt(missed, 3)) : fmt(missed, 3)}</td><td class="r faint">${fmt(v.reference?.caught_any, 3)}</td><td class="r faint">${fmt(v.reference?.harmful_missed, 3)}</td></tr>`; }).join("")}
    </tbody></table></div>
    <div class="grid g2" style="margin-top:14px">${Object.entries(c.definitions).map(([k, v]) => `<p class="small muted" style="margin:0"><b>${esc(k.replaceAll("_", " "))}</b>: ${esc(v)}</p>`).join("")}</div></div>`;
}

// ------------------------------------------------------------------ live

function drawLive(el, data) {
  const p = data.preflight;
  el.innerHTML = `${kindBanner("live", "Only a two-item integration check (30 calls) has been run live, saved in results/live/smoke_pilot_2026-12-14.json. It is not a scientific result.")}
    <div class="grid g2">
      <div class="card"><h3>Pinned endpoint (free metadata check)</h3>${p ? `<div class="eyebrow">${kindBadge("metadata")} <span>results/live/preflight_2026-12-14.json · fetched ${esc(p.fetched)}</span></div>
        <div class="inspector" style="border:0;padding:0"><dl><dt>Model</dt><dd class="mono">${esc(p.model)}</dd><dt>Endpoint</dt><dd class="mono">${esc(p.endpoint)}</dd><dt>Price (prompt / completion per token)</dt><dd class="mono">${esc(p.pricing?.prompt)} / ${esc(p.pricing?.completion)}</dd><dt>Context length</dt><dd>${fmt(p.context_length)}</dd><dt>Endpoints listed</dt><dd>${fmt(p.endpoint_count)}</dd></dl></div>
        <p class="xs faint">${esc(p.kind)}</p>` : `<p class="muted">No preflight result.</p>`}</div>
      <div class="card"><h3>What a paid run requires</h3><ul class="small muted" style="padding-left:18px;margin:0">
        <li>an <code>OPENROUTER_API_KEY</code> in a local <code>.env</code> (never committed) with a spending limit on the key;</li>
        <li><code>KNOTRAIL_ALLOW_PAID=yes</code> in the environment;</li>
        <li>both <code>--live</code> and <code>--i-understand-this-costs-money</code>;</li>
        <li>a ledger cap (<code>--cap</code>); every attempt reserves an estimated worst case first. This bounds spending only if the price and token estimate hold, so also set a limit on the key.</li></ul>
        <p class="small" style="margin-top:12px">This UI deliberately has no button for paid runs. The integration check is a CLI command (worst case about $0.05) and is documented in the README; it was run once on 2026-12-14.</p></div>
    </div>`;
}
