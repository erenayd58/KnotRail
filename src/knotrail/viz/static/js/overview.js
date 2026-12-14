// Overview: what KnotRail is, how it works, and where the evidence stands — all counts and
// findings come from /api/overview (recorded runs and results files).

import { esc, fmt, api, kindBadge, cached } from "./core.js";
import { buildModel, layout, drawRailMap } from "./railmap.js";

const STEPS = [
  ["Record", "Every agent step is appended to a hash-chained SQLite event log. The log is the checkpoint.", "#/executions", "See a trace"],
  ["Derive provenance", "Dependencies come from the agent's own operations (read, metric, select) — never self-declared.", "#/research/provenance", "The rule"],
  ["Verify", "A programmatic verifier (R1–R6) re-reads and checks every record against identities and units.", "#/experiments/coverage", "Coverage"],
  ["Control", "Recovery controller K maps typed failures to actions through an explicit table T1–T12.", "#/research/controller", "The table"],
  ["Invalidate", "A wrong value invalidates its recorded value-descendants; scope-dependants are suspended and can be reactivated.", "#/playground", "Try it"],
  ["Resume", "After a crash the run continues from the log and reuses every reply already committed to it. A reply still in flight can be lost and billed again.", "#/research/provenance", "How"],
];

export async function renderOverview(main) {
  const o = await cached("/api/overview");
  const f = o.findings || {};
  const n = (k) => o.by_kind[k] || 0;
  const rec = f.recovery, inv = f.invalidation, cov = f.coverage;
  main.innerHTML = `<div class="page">
    <section class="hero">
      <div>
        <div class="eyebrow">Research harness · v${esc(o.version)}</div>
        <h1>Reliable agents.<br>Recoverable execution.</h1>
        <p class="lede">Long-horizon agents make silent mistakes, and every later step builds on them. KnotRail records each step of an agent run, works out which results depend on which observations, and when a value turns out to be wrong it <b>invalidates the work recorded as built on it</b> and recovers — then asks, with exact computations, <b>when</b> it pays to re-check, retry, diversify or stop.</p>
        <div class="cta"><button class="btn primary" data-act="tour">Start the guided demo</button><a class="btn" href="#/playground">Open the Recovery Playground</a></div>
      </div>
      <div class="hero-side">
        <div class="eyebrow">In one sentence</div>
        <p>When a value an agent relied on turns out to be wrong, KnotRail follows the recorded dependencies to decide which later work to throw away — and which to keep.</p>
        <dl class="hero-facts"><dt>Event log</dt><dd>append-only, sha256 hash chain</dd><dt>Provenance</dt><dd>derived from operations, value vs scope edges</dd><dt>Verifier</dt><dd>rules R1–R6, re-reads every record</dd><dt>Controller</dt><dd>transition table T1–T12</dd><dt>Policy testbed</dt><dd>finite-budget POMDP, solved exactly</dd></dl>
      </div>
    </section>
    <figure class="hero-figure" data-slot="hero">${o.showcase ? `<div class="loading">Loading a recorded run…</div>` : `<p class="muted">No finished C1 run with the full stack (D+V+K) is recorded yet. Run one in the <a href="#/playground">Playground</a>.</p>`}</figure>

    <div class="section-title"><h2>Where the evidence stands</h2><span class="small muted">Counted from ${fmt(o.runs)} recorded event stores and ${o.results.length} results files. Kinds are never mixed.</span></div>
    <div class="evidence-strip">
      ${[["scripted", n("scripted"), "runs of the rule-based stand-in agent: harness mechanics, not model behaviour"],
         ["simulated", n("simulated"), "runs with a known-parameter model: pipeline and power checks"],
         ["replay", n("replay"), "runs re-executed from recorded responses: regression evidence"],
         ["live", o.live_runs, o.live_runs ? "runs against a real model" : "No live run in this runs directory. The only live calls so far are a two-item integration check; no scientific live result exists."],
         ["exact", rec ? rec.grid_scenarios : 0, rec ? `recovery scenarios solved exactly; the 14 Dec note reproduced to ${rec.reference_max_abs_difference.toExponential(1)}` : "no recovery results file found"]]
        .map(([k, v, t]) => `<div class="cell">${kindBadge(k)}<div class="n num">${fmt(v)}</div><p>${esc(t)}</p></div>`).join("")}
    </div>

    <div class="section-title"><h2>How it works</h2><a class="small" href="#/research">Read the method →</a></div>
    <div class="pipeline">${STEPS.map(([h, p, href, l]) => `<div class="step"><h3>${h}</h3><p>${p}</p><a href="${href}">${l} →</a></div>`).join("")}</div>

    <div class="section-title"><h2>What the recorded evidence says</h2><span class="small muted">Each statement links to the data behind it.</span></div>
    <div class="grid g3">
      ${inv && inv.of ? `<div class="card"><div class="finding"><div class="eyebrow">${kindBadge("scripted")}</div><div class="big num">${inv.matches} / ${inv.of}</div><p class="muted small">scripted runs with an alarm in which the harness invalidated <b>exactly</b> the set of records the oracle derives independently (no record missing, none extra).</p><a class="small" href="#/experiments/harness">Comparison table →</a></div></div>` : ""}
      ${rec ? `<div class="card"><div class="finding"><div class="eyebrow">${kindBadge("exact")}</div><div class="big num">${rec.scenarios_with_gain} / ${rec.grid_scenarios}</div><p class="muted small">scenarios where the latent-mode controller beats the strong history-independent baseline (max gain ${fmt(rec.max_gain, 3)} loss units). In <b>${rec.gain_with_more_false_acceptance}</b> of them it pays with <b>more false acceptances</b>.</p><a class="small" href="#/research/findings">The finding →</a></div></div>` : ""}
      ${cov ? `<div class="card"><div class="finding"><div class="eyebrow">${kindBadge("simulated")}</div><div class="big num">${Object.keys(cov.variants_with_misses).length} / ${cov.variants}</div><p class="muted small">fault variants that the programmatic verifier can miss while the value is harmful (e.g. ${esc(Object.keys(cov.variants_with_misses).slice(0, 2).join(", ") || "none")}). False-alarm rate on clean tables: ${fmt(cov.false_alarm_rate, 3)}.</p><a class="small" href="#/experiments/coverage">Coverage table →</a></div></div>` : ""}
    </div>

    <div class="section-title"><h2>Workspaces</h2></div>
    <div class="ws-cards">
      <a class="ws-card" href="#/playground"><h3>Playground <span>→</span></h3><p>Pick a task, inject a fault, run recovery configurations side by side, and explore when a controller should re-check, retry or stop.</p></a>
      <a class="ws-card" href="#/executions"><h3>Executions <span>→</span></h3><p>Step through any recorded run: the event log, the rail map of provenance, verifier verdicts and controller decisions.</p></a>
      <a class="ws-card" href="#/experiments"><h3>Experiments <span>→</span></h3><p>Aggregated results by evidence kind: the scripted comparison grid, the simulated pilot, verifier coverage, live readiness.</p></a>
      <a class="ws-card" href="#/research"><h3>Research <span>→</span></h3><p>The method and the claims: provenance rule, controller table, the exact recovery-policy model and its findings and limits.</p></a>
    </div>
  </div>`;
  main.querySelector('[data-act="tour"]').addEventListener("click", () => import("./tour.js").then((m) => m.startTour()));
  if (o.showcase) drawHero(main.querySelector('[data-slot="hero"]'), o.showcase).catch((e) => { main.querySelector('[data-slot="hero"]').innerHTML = `<p class="error small">${esc(e.message)}</p>`; });
  return {};
}

async function drawHero(fig, path) {
  const run = await api("/api/run?path=" + encodeURIComponent(path));
  const inv = run.events.find((e) => e.type === "invalidation");
  const seq = inv ? inv.seq : run.events[run.events.length - 1].seq;
  const m = buildModel(run.events, seq);
  const L = layout(m);
  fig.innerHTML = `<div class="row" style="justify-content:space-between;margin-bottom:8px"><div><div class="eyebrow">${kindBadge("scripted")} <span>Figure 1 · recorded run, event #${seq}</span></div><h3 style="margin:0">A faulted read, contained</h3></div><a class="btn sm" href="#/executions/${encodeURIComponent(path)}">Step through this run →</a></div><div class="railmap" style="border:0;max-height:none"><svg role="img" aria-label="Rail map of a recorded run at the moment of invalidation"></svg></div>
    <figcaption data-slot="cap"></figcaption>`;
  const cont = [...m.contaminated].filter((id) => m.recs.has(id));
  const covered = inv ? cont.filter((id) => inv.data.invalidated.includes(id) || inv.data.suspended.includes(id)).length : 0;
  fig.querySelector('[data-slot="cap"]').innerHTML = `Run <a href="#/executions/${encodeURIComponent(path)}">${esc(run.spec.run_id)}</a> (${esc(run.manifest.harness_label)}, ${esc(run.spec.condition)} ${esc(run.spec.fault_type)}) at the moment of the alarm. One rail per company, one column per stage; a gate is the selection that admits companies to the next stage. Highlighted: the ${cont.length} records derived from the faulted read (red). ${inv ? `The harness invalidated ${inv.data.invalidated.length} records and suspended ${inv.data.suspended.length} that the wrong selection had admitted; ${covered} of the ${cont.length} highlighted records are among them.` : ""}`;
  const wrap = fig.querySelector(".railmap");
  drawRailMap(fig.querySelector("svg"), m, L, { traceFault: true, zoom: Math.max(0.8, Math.min(1.1, (wrap.clientWidth - 4) / L.width)) });
}
