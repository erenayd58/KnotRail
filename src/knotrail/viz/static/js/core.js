// Shared helpers. The UI derives views from recorded events and results files; it computes
// no results of its own. Every number shown names the kind of evidence it comes from.

export const $ = (s, el = document) => el.querySelector(s);
export const $$ = (s, el = document) => [...el.querySelectorAll(s)];

export const esc = (x) =>
  String(x ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

export function fmt(x, d = 2) {
  if (x === null || x === undefined || (typeof x === "number" && Number.isNaN(x))) return "–";
  if (typeof x === "boolean") return x ? "yes" : "no";
  if (typeof x !== "number") return esc(x);
  if (Number.isInteger(x)) return x.toLocaleString("en-US");
  return x.toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: Math.min(d, 2) });
}
export const pct = (x, d = 1) => (x === null || x === undefined ? "–" : (100 * x).toFixed(d) + "%");
export const compact = (x) => (x >= 1e6 ? (x / 1e6).toFixed(1) + "M" : x >= 1e4 ? (x / 1e3).toFixed(1) + "K" : fmt(x, 0));

export async function api(url, body) {
  const opts = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const r = await fetch(url, opts);
  let j;
  try { j = await r.json(); } catch (e) { throw new Error(`${r.status} ${r.statusText}`); }
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}

// cached GETs that do not change while the page is open
const cache = new Map();
export function cached(url) {
  if (!cache.has(url)) cache.set(url, api(url).catch((e) => { cache.delete(url); throw e; }));
  return cache.get(url);
}
export function invalidate(prefix) { for (const k of [...cache.keys()]) if (k.startsWith(prefix)) cache.delete(k); }

// ------------------------------------------------------------------ evidence kinds

export const KIND_LABEL = { scripted: "Scripted", simulated: "Simulated", replay: "Replay", live: "Live", exact: "Exact", metadata: "Metadata" };
export function kindBadge(kind, extra = "") {
  const k = KIND_LABEL[kind] ? kind : "unknown";
  return `<span class="ev ${k} ${extra}" title="${esc(KIND_TEXT[k] || "Unknown evidence kind")}">${esc(KIND_LABEL[k] || kind || "unknown")}</span>`;
}
export let KIND_TEXT = {};
export function setKindText(defs) { KIND_TEXT = Object.fromEntries(Object.entries(defs).map(([k, v]) => [k, v.text])); KIND_TEXT.metadata = "A free metadata request (no completion, no cost)."; }
export function kindBanner(kind, text) {
  return `<div class="banner">${kindBadge(kind)}<div>${esc(text || KIND_TEXT[kind] || "")}</div></div>`;
}

// ------------------------------------------------------------------ status

const ICON = {
  good: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  critical: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
  warning: '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="M8 2.5a5.5 5.5 0 0 1 0 11z" fill="currentColor"/></svg>',
  serious: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2l6.5 11.5h-13z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><path d="M8 6.5v3.2M8 11.6v.4" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  neutral: '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="2.5" fill="currentColor"/></svg>',
};
export const OUTCOME = {
  correct: ["good", "Correct"],
  silent_wrong: ["critical", "Silent wrong"],
  abstained: ["warning", "Abstained"],
  unfinished: ["neutral", "Unfinished"],
};
export function statusChip(level, text) { return `<span class="status ${level}">${ICON[level] || ""}${esc(text)}</span>`; }
export function outcomeChip(outcome) {
  const [lvl, txt] = OUTCOME[outcome] || ["neutral", outcome || "unfinished"];
  return statusChip(lvl, txt);
}
export const RECORD_STATUS = {
  active: ["var(--good)", "good", "active"],
  proposed: ["var(--neutral)", "neutral", "proposed"],
  rejected: ["var(--critical)", "critical", "rejected"],
  invalidated: ["var(--serious)", "serious", "invalidated"],
  suspended: ["var(--warning)", "warning", "suspended"],
  superseded: ["var(--line-strong)", "neutral", "superseded"],
};

// ------------------------------------------------------------------ tooltip & toast

const tip = () => $("#tip");
export function showTip(ev, html) {
  const t = tip(); t.innerHTML = html; t.style.display = "block";
  const w = t.offsetWidth, hgt = t.offsetHeight;
  let x = ev.clientX + 14, y = ev.clientY + 14;
  if (x + w > innerWidth - 8) x = ev.clientX - w - 14;
  if (y + hgt > innerHeight - 8) y = ev.clientY - hgt - 14;
  t.style.left = Math.max(8, x) + "px"; t.style.top = Math.max(8, y) + "px";
}
export function hideTip() { tip().style.display = "none"; }
export function bindTips(root, sel, fn) {
  root.querySelectorAll(sel).forEach((el) => {
    el.addEventListener("mousemove", (e) => showTip(e, fn(el)));
    el.addEventListener("mouseleave", hideTip);
  });
}
let toastTimer;
export function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), 3200);
}

// ------------------------------------------------------------------ events in plain language

const MAJOR = new Set(["fault_injected", "controller", "alarm", "invalidation", "reactivated", "unavailable", "run_finished", "parse_error", "resumed", "finish_requested"]);
const short = (s, n = 140) => { s = String(s ?? ""); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
const v = (x) => (typeof x === "number" ? fmt(x, 4) : esc(x));

/** {cat, text, major} for one event. cat: fault | verify | control | propagate | recover | agent | io | system */
export function describe(e) {
  const d = e.data || {};
  switch (e.type) {
    case "run_started": return { cat: "system", text: `Run started: task <b>${esc(d.task?.task_id)}</b>, ${d.task?.stages?.length ?? "?"} stages, configuration <b>${esc(d.config?.label)}</b>.`, major: true };
    case "llm_call": return { cat: "agent", text: `Agent turn ${esc(d.turn ?? "")}: ${esc(d.kind)} response, ~${fmt(d.est_prompt_tokens)} prompt tokens (${esc(d.context_policy)} context).` };
    case "tool_read": return { cat: "io", text: `Read <b>${esc(d.company)}/${esc(d.statement)}</b> → observation <b>${esc(d.obs_id)}</b> <span class="faint">(${esc(d.table?.document_id || d.source)})</span>.` };
    case "fault_injected": return { cat: "fault", text: `<b>Fault injected</b> (hidden): ${esc(d.kind)} in ${esc(d.pair)} row <span class="mono">${esc(d.row)}</span> ${esc(d.period ?? "")}. The agent cannot see this.`, major: true };
    case "oracle_expectation": return { cat: "system", text: `Oracle expectation recorded (hidden)${d.alarm ? `: alarm will name <span class="mono">${esc(d.alarm.key)}</span>` : ""}.` };
    case "shadow_verdict": { const dec = d.verdict?.decision; return { cat: "verify", text: `Shadow verifier (hidden, analysis only) would <b>${esc(dec)}</b> ${esc(d.key || d.verdict?.record_id || "")}.` }; }
    case "record_proposed": { const r = d.record || {}; return { cat: "agent", text: `Proposed ${esc(r.kind)} <b>${esc(r.record_id)}</b> <span class="mono">${esc(r.key)}</span>${r.value !== null && r.value !== undefined ? " = " + v(r.value) : ""}.` }; }
    case "verdict": {
      const vd = d.verdict || {}; const bad = Object.entries(vd.rules || {}).filter(([, s]) => s !== "ok" && s !== "skip").map(([k, s]) => `${k} ${s}`);
      const dec = vd.decision;
      return { cat: "verify", text: `Verifier <b>${esc(dec)}</b>s <span class="mono">${esc(d.key)}</span>${bad.length ? ": " + esc(bad.join(", ")) : ""}.`, major: dec === "reject" };
    }
    case "record_status": return { cat: d.status === "rejected" ? "verify" : d.status === "active" ? "agent" : "propagate", text: `${esc(d.record_id)} → <b>${esc(d.status)}</b>${d.reason ? `: <span class="faint">${esc(short(d.reason))}</span>` : ""}.` };
    case "record_flagged": return { cat: "verify", text: `${esc(d.record_id)} accepted with flag <b>${esc(d.flag)}</b>.` };
    case "controller": return { cat: "control", text: `Controller K applies <b>${esc(d.rule)}</b> on <span class="mono">${esc(d.key)}</span>: ${esc(d.from)} → <b>${esc(d.to)}</b>${(d.actions || []).length ? ` (${esc(d.actions.join(", "))})` : ""}.`, major: true };
    case "task_added": return { cat: "control", text: `Task for the agent: ${esc(short(d.task?.text, 160))}` };
    case "task_done": return { cat: "control", text: `Task done: <span class="mono">${esc(d.task_id)}</span>.` };
    case "message": return { cat: /VERIFIER/.test(d.text) ? "verify" : "system", text: `Message to the agent: <span class="faint">${esc(short(d.text, 180))}</span>` };
    case "alarm": return { cat: "fault", text: `<b>Alarm</b>: ${esc(short(d.text, 180))}`, major: true };
    case "invalidation": return { cat: "propagate", text: `<b>Invalidation</b> from ${esc(d.root)}: ${d.invalidated?.length ?? 0} records invalidated, ${d.suspended?.length ?? 0} suspended${d.sources?.length ? `, sources ${esc(d.sources.join(", "))} discarded` : ""}.`, major: true };
    case "reactivated": return { cat: "recover", text: `<b>Reactivated</b> ${Object.keys(d.rewired || {}).length} suspended records under the new selection ${esc(d.selection)} (no recomputation).`, major: true };
    case "unavailable": return { cat: "control", text: `<b>${esc(d.company)}</b> marked unavailable; the fallback rule applies.`, major: true };
    case "parse_error": return { cat: "agent", text: `Parse error: ${esc(short(d.error))}`, major: true };
    case "finish_requested": return { cat: "agent", text: `The agent asks to finish (turn ${esc(d.turn)}).`, major: true };
    case "run_finished": return { cat: "system", text: `<b>Run finished</b>: ${esc(d.reason)}.`, major: true };
    case "resumed": return { cat: "system", text: `Resumed from the log at turn ${esc(d.at_turn)}.`, major: true };
    case "notes_updated": return { cat: "agent", text: `Agent notes updated.` };
    case "turn_committed": return { cat: "system", text: `Turn ${esc(d.turn)} committed.` };
    case "counter": return { cat: "system", text: `Counter <span class="mono">${esc(d.name)}</span> +1.` };
    case "counter_reset": return { cat: "system", text: `Counter <span class="mono">${esc(d.name)}</span> reset.` };
    default: return { cat: "system", text: `${esc(e.type)}` };
  }
}
export function isMajor(e) {
  if (MAJOR.has(e.type)) return true;
  if (e.type === "verdict") return e.data?.verdict?.decision === "reject";
  return false;
}

// ------------------------------------------------------------------ misc

export function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
export function ago(ts) {
  if (!ts) return "";
  const s = Date.now() / 1000 - ts;
  if (s < 90) return "just now";
  if (s < 3600) return Math.round(s / 60) + " min ago";
  if (s < 86400) return Math.round(s / 3600) + " h ago";
  return new Date(ts * 1000).toISOString().slice(0, 10);
}
export function segmented(name, options, value) {
  return `<div class="seg" role="radiogroup" data-name="${esc(name)}">${options.map(([v, l]) => `<button type="button" role="radio" aria-checked="${String(v) === String(value)}" class="${String(v) === String(value) ? "on" : ""}" data-v="${esc(v)}">${esc(l)}</button>`).join("")}</div>`;
}
export function bindSegmented(root, onChange) {
  root.querySelectorAll(".seg").forEach((seg) => seg.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    seg.querySelectorAll("button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-checked", String(x === b)); });
    onChange(seg.dataset.name, b.dataset.v);
  })));
}
export function segValue(root, name) { const b = root.querySelector(`.seg[data-name="${name}"] button.on`); return b ? b.dataset.v : null; }
