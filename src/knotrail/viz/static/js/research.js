// Research: the method and the claims, with figures drawn from results/recovery and the
// controller specification. Every figure names its evidence kind and source file.

import { esc, fmt, kindBadge, statusChip, cached, showTip, hideTip } from "./core.js";

const SECTIONS = [["question", "Question"], ["provenance", "Provenance"], ["controller", "Controller K"], ["model", "Recovery model"], ["findings", "Findings"], ["learning", "Learning"], ["limits", "Limits"]];

export async function renderResearch(main, rest) {
  const r = await cached("/api/research");
  const rec = r.recovery;
  main.innerHTML = `<div class="page"><div class="page-head"><div><div class="eyebrow">Research</div><h1>Method and claims</h1><p class="lede">What KnotRail contributes, how each mechanism is defined, and what the exact computations do — and do not — show. Numbers are read from <code>results/recovery/recovery_results.json</code> and the controller's specification.</p></div></div>
  <div class="doc"><nav class="toc" aria-label="Sections">${SECTIONS.map(([k, l]) => `<a href="#/research/${k}" data-sec="${k}">${l}</a>`).join("")}</nav>
  <div class="prose-wrap" style="min-width:0">
    <section id="sec-question"><h2>The question</h2><div class="prose">
      <p>An agent that works through many dependent steps can accept a wrong value early and build on it for the rest of the run. Two things are needed to recover: knowing <b>which</b> later results rest on the wrong value, and deciding <b>what to do</b> after a failure is detected — check again, retry, change method, or stop.</p>
      <div class="claim"><div class="n">1</div><div><h3>Dependency-aware invalidation</h3><p>Provenance is derived structurally from the agent's operations, so a late alarm invalidates the work recorded as dependent — checked against an independent oracle in every C1 run.</p></div></div>
      <div class="claim"><div class="n">2</div><div><h3>An explicit recovery controller</h3><p>Typed failures map to actions through a transition table (T1–T12) that is unit-tested row by row and shared fairly across configurations.</p></div></div>
      <div class="claim"><div class="n">3</div><div><h3>When to retry: an exact testbed</h3><p>A finite-budget POMDP of re-checking, retrying and diversifying, solved exactly, tests whether an adaptive latent-state controller beats a strong simple baseline. Mostly, it does not.</p></div></div>
      <p class="small faint">No claim here rests on a language model: the only live calls were a two-item integration check. Claims 1–2 rest on scripted runs; claim 3 on exact computation under assumed models.</p></div></section>

    <section id="sec-provenance"><h2>Structural provenance and invalidation</h2><div class="prose">
      <p>The agent never declares dependencies. A <code>read</code> creates an observation; a <code>metric</code> records facts with <b>value</b> edges to the observation and is computed by the harness from them; a <code>select</code> ranks metrics, and the next stage's records get <b>scope</b> edges to the selection that admitted their company.</p>
      <p>When a record is declared wrong, <b>invalidated</b> = everything reachable over value edges (plus the cited source observations on an alarm); <b>suspended</b> = everything else reachable — work that exists only because a selection admitted it. If the re-made selection admits the same company again, suspended records are <b>reactivated</b> and re-wired instead of recomputed.</p>
      <p>The log is the checkpoint: every event is hash-chained, a turn commits in two transactions (the paid response first), and a crashed run resumes with an identical trace.</p>
      <p><a class="btn sm" href="#/playground">See it happen in the Playground →</a></p></div></section>

    <section id="sec-controller"><h2>Recovery controller K</h2><div class="prose"><p>K is a pure function from a typed trigger and the per-key state to a new state and actions. Without K the same triggers reach the agent as plain messages; infrastructure retries are identical in every configuration, so K is not credited for plain retrying.</p></div>
      <figure class="fig"><div class="eyebrow">${kindBadge("scripted")} <span>specification: controller/machine.py · counts: recorded runs</span></div><div class="chart" data-slot="kdiagram"></div>
        <figcaption><b>States and transitions.</b> “any state” stands for the rules that apply from every state. Hover a rule for its trigger and action; the counts are how often it fired in recorded runs, by evidence kind.</figcaption></figure>
      <div class="table-wrap"><table><thead><tr><th>Rule</th><th>Trigger</th><th>State change</th><th>Action</th><th class="r">Fired (scripted)</th></tr></thead><tbody>
      ${r.transitions.map((t) => `<tr><td><b>${esc(t.rule)}</b></td><td class="small">${esc(t.trigger)}</td><td class="mono small nowrap">${esc(t.change)}</td><td class="small muted">${esc(t.action)}</td><td class="r">${fmt(r.controller_usage.scripted?.[t.rule] || 0)}</td></tr>`).join("")}
      </tbody></table></div></section>

    ${rec ? recoverySections(rec) : `<section id="sec-model"><h2>Recovery model</h2><p class="muted">No recovery results file. Run <code>uv run knotrail recovery</code>.</p></section>`}

    <section id="sec-limits"><h2>Limits</h2><div class="prose"><ul>
      <li>The latent controller is optimal by construction under its own model; comparisons with true parameters favour it. Only the misspecification and learning experiments are honest tests, and both cut its advantage.</li>
      <li>The loss weights (10, 2, 0.1) decide which policy wins; they are not derived from a task.</li>
      <li>z and v are binary and fixed within an episode; real persistence is likely graded and item-specific. The modelled verifier sees no content: its errors are noise, never systematic as a model verifier's would be.</li>
      <li>Harness results come from a scripted agent and a synthetic financial domain. They show that the mechanics work; they say nothing about how a language model behaves.</li>
      <li>The recurrence pilot is implemented and simulated but has not been run against a model at full size (only a two-item integration check).</li></ul>
      <p class="small faint">Full discussion: <code>docs/METHODS_AND_LIMITATIONS.md</code>.</p></div></section>
  </div></div></div>`;

  drawControllerDiagram(main.querySelector('[data-slot="kdiagram"]'), r);
  if (rec) { drawGrid(main, rec); drawE4(main, rec); }
  const toc = main.querySelectorAll(".toc a");
  const update = (rr) => {
    const sec = SECTIONS.some(([k]) => k === rr[0]) ? rr[0] : null;
    toc.forEach((a) => a.classList.toggle("on", a.dataset.sec === (sec || "question")));
    if (sec) { const t = main.querySelector("#sec-" + sec); if (t) t.scrollIntoView({ behavior: "smooth", block: "start" }); }
  };
  const obs = new IntersectionObserver((ents) => { for (const e of ents) if (e.isIntersecting) toc.forEach((a) => a.classList.toggle("on", "sec-" + a.dataset.sec === e.target.id)); }, { rootMargin: "-30% 0px -60% 0px" });
  main.querySelectorAll(".doc section").forEach((s) => obs.observe(s));
  requestAnimationFrame(() => update(rest));
  return { update };
}

// ------------------------------------------------------------------ controller diagram

function drawControllerDiagram(host, r) {
  const P = { ANY: [20, 175], OK: [250, 20], REREAD: [250, 100], RECOMPUTE: [250, 180], INVALIDATED: [250, 260], STOPPED: [250, 340], ALT_SOURCE: [520, 100], ACCEPTED_WARNED: [520, 20], UNAVAILABLE: [790, 180] };
  const NW = 150, NH = 40;
  const edges = new Map();
  for (const t of r.transitions) {
    const [a, b] = t.change.split("->").map((x) => x.trim());
    const from = a === "*" ? "ANY" : a;
    const key = `${from}>${b}`;
    if (!edges.has(key)) edges.set(key, { from, to: b, rules: [] });
    edges.get(key).rules.push(t);
  }
  const uses = r.controller_usage;
  let out = `<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="var(--ink-2)"/></marker></defs>`;
  for (const e of edges.values()) {
    const [x1, y1] = P[e.from], [x2, y2] = P[e.to];
    const sx = x1 + NW, sy = y1 + NH / 2, tx = x2, ty = y2 + NH / 2;
    let d;
    if (e.from === "ANY" && e.to === "UNAVAILABLE") d = `M${x1 + NW / 2},${y1 + NH} C${x1 + NW / 2},440 ${x2 + NW / 2},440 ${x2 + NW / 2},${y2 + NH}`;
    else if (e.from === "ALT_SOURCE" && e.to === "UNAVAILABLE") d = `M${sx},${sy} C${(sx + tx) / 2},${sy} ${(sx + tx) / 2},${ty} ${tx},${ty}`;
    else d = `M${sx},${sy} C${(sx + tx) / 2},${sy} ${(sx + tx) / 2},${ty} ${tx},${ty}`;
    const fired = e.rules.reduce((a, t) => a + (uses.scripted?.[t.rule] || 0), 0);
    const lbl = e.rules.map((t) => t.rule).join(" · ");
    const mid = e.from === "ANY" && e.to === "UNAVAILABLE" ? [(x1 + x2 + NW) / 2, 432] : [(sx + tx) / 2, (sy + ty) / 2];
    out += `<g class="kedge" data-key="${esc(e.from + ">" + e.to)}" style="cursor:help"><path d="${d}" fill="none" stroke="var(--ink-2)" stroke-width="${1.2 + Math.min(3, Math.log10(1 + fired))}" marker-end="url(#arr)" opacity=".8"/>
      <rect x="${mid[0] - 4 - lbl.length * 3.4}" y="${mid[1] - 10}" width="${8 + lbl.length * 6.8}" height="18" rx="4" fill="var(--surface)" stroke="var(--line)"/><text x="${mid[0]}" y="${mid[1] + 3}" text-anchor="middle" font-family="var(--mono)" font-size="11" fill="var(--ink)">${esc(lbl)}</text></g>`;
  }
  for (const [k, [x, y]] of Object.entries(P)) {
    const any = k === "ANY";
    out += `<g><rect x="${x}" y="${y}" width="${NW}" height="${NH}" rx="${any ? 20 : 8}" fill="${any ? "var(--surface-2)" : k === "OK" ? "var(--good-wash)" : k === "UNAVAILABLE" || k === "STOPPED" ? "var(--warning-wash)" : k === "INVALIDATED" ? "var(--serious-wash)" : "var(--surface)"}" stroke="${any ? "var(--line-strong)" : "var(--ink)"}" ${any ? 'stroke-dasharray="4 3"' : ""}/>
      <text x="${x + NW / 2}" y="${y + 25}" text-anchor="middle" font-family="${any ? "var(--sans)" : "var(--mono)"}" font-size="12.5" font-weight="600" fill="var(--ink)">${any ? "any state" : esc(k)}</text></g>`;
  }
  host.innerHTML = `<div style="overflow-x:auto"><svg viewBox="0 0 960 460" style="min-width:720px" role="img" aria-label="Controller state diagram">${out}</svg></div>`;
  host.querySelectorAll(".kedge").forEach((g) => {
    const e = edges.get(g.dataset.key);
    g.addEventListener("mousemove", (ev) => showTip(ev, e.rules.map((t) => `<div class="t-h">${esc(t.rule)} · ${esc(t.change)}</div>${esc(t.trigger)}<br><span style="color:var(--ink-2)">${esc(t.action)}</span><br>fired: ${Object.entries(uses).map(([k, c]) => `${esc(k)} ${c[t.rule] || 0}`).join(", ") || "0"}`).join("<hr style='border:0;border-top:1px solid var(--line)'>")));
    g.addEventListener("mouseleave", hideTip);
  });
}

// ------------------------------------------------------------------ recovery sections

function recoverySections(rec) {
  const e1 = rec.E1.summary, e2 = rec.E2.summary, prov = rec.provenance;
  const sens = rec.E2.loss_weight_sensitivity;
  const e3 = rec.E3.rows;
  return `
    <section id="sec-model"><h2>The recovery model</h2><div class="prose">
      <p>After a candidate answer is rejected once, the controller has a budget of ${prov.budget} units and five actions: <b>check</b> again (cost 1), <b>retry the same way</b> (2), <b>diversify</b> context and method (3), <b>accept</b>, or <b>abstain</b>. The hidden state is (z, v, e): a persistent error tendency z, a blind verifier mode v — both fixed within an episode — and whether the current candidate is wrong. Two extensions, both reducing to the 14 Dec note's model at zero: <b>verdict locking σ</b> (a re-check repeats the earlier verdict) and <b>persistence–blindness coupling</b>.</p>
      <p>The Bellman recursion is solved exactly over reachable beliefs; any policy is evaluated exactly against a true model while tracking its own (possibly wrong) belief. Expected loss = ${prov.loss.wrong}·wrong + ${prov.loss.abstain}·abstain + ${prov.loss.unit}·cost, but every comparison reports the four components separately.</p>
      <p class="small">${kindBadge("exact")} The note's results are reproduced to <b>${rec.E1.reference_check.max_abs_difference.toExponential(1)}</b>. <a href="#/playground/policy">Explore any scenario in the Policy lab →</a></p></div></section>

    <section id="sec-findings"><h2>Findings</h2>
      <div class="prose"><h3>(a) The latent controller's advantage is small, and bought with false acceptances</h3>
      <p>On the 27-scenario grid the latent controller and the history-independent optimum choose identical policies in ${e2.components_vs_projection?.classes?.identical ?? "–"} scenarios. In the other ${e1.scenarios_with_gain}, the latent loss is lower by at most ${fmt(e1.max_gain, 3)} — and in <b>all ${e1.gain_with_more_false_acceptance}</b> it accepts more wrong answers. The projection is the best simple policy in ${e2.best_simple_counts.projection} of 27 scenarios.</p></div>
      <figure class="fig"><div class="eyebrow">${kindBadge("exact")} <span>E1/E2 · results/recovery/recovery_results.json</span></div>
        <div class="chart" data-slot="grid-gain"></div><div class="chart" data-slot="grid-wrong" style="margin-top:6px"></div>
        <figcaption><b>Top:</b> loss reduction of the latent controller over the history-independent optimum in each grid scenario (π, blind, ρ). <b>Bottom:</b> the change in false acceptance in the same scenarios. Every gain comes with more wrong answers accepted.</figcaption></figure>
      <div class="table-wrap"><table><thead><tr><th>Weight of a wrong answer</th><th class="r">Scenarios with gain</th><th class="r">of which with more false acceptance</th><th class="r">Max gain</th><th class="r">Mean wrong: latent / projection</th><th class="r">Mean abstain: latent / projection</th></tr></thead><tbody>
      ${sens.map((s) => `<tr><td>${fmt(s.wrong_weight)}</td><td class="r">${s.scenarios_with_gain}</td><td class="r">${s.gain_with_more_wrong}</td><td class="r">${fmt(s.max_gain, 3)}</td><td class="r">${fmt(s.mean_latent.wrong, 3)} / ${fmt(s.mean_projection.wrong, 3)}</td><td class="r">${fmt(s.mean_latent.abstain, 3)} / ${fmt(s.mean_projection.abstain, 3)}</td></tr>`).join("")}
      </tbody></table></div>
      <p class="small muted" style="margin-top:8px">Re-solving under other weights changes only the direction of the trade, never produces dominance: whether the latent controller is “better” is a choice of weights.</p>

      <div class="prose" style="margin-top:28px"><h3>(b) Verifier correlation matters more than latent error modes</h3>
      <p>Under verdict locking a re-check becomes uninformative. A controller that ignores σ — the note's 8-state controller — accepts almost twice as many wrong answers as one that models it.</p></div>
      <figure class="fig"><div class="eyebrow">${kindBadge("exact")} <span>E3 · base scenario π = ${rec.E3.base.pi}, blind = ${rec.E3.base.blind}</span></div>
        <div class="table-wrap"><table><thead><tr><th>σ</th><th>coupling</th><th style="min-width:200px">False acceptance</th><th class="r">latent</th><th class="r">projection</th><th class="r">σ-unaware</th><th class="r">fixed check</th><th class="r">Cost of ignoring σ</th></tr></thead><tbody>
        ${e3.map((row) => { const vals = [["latent", "var(--s1)"], ["projection", "var(--s2)"], ["note_controller_unaware", "var(--s3)"]]; const mx = 0.25; return `<tr><td>${fmt(row.sigma)}</td><td>${fmt(row.coupling)}</td><td>${vals.map(([k, c]) => `<div style="height:5px;margin:2px 0;width:${Math.min(100, 100 * (row[k]?.wrong || 0) / mx)}%;background:${c};border-radius:0 3px 3px 0" title="${esc(k)} ${fmt(row[k]?.wrong, 3)}"></div>`).join("")}</td><td class="r">${fmt(row.latent.wrong, 3)}</td><td class="r">${fmt(row.projection.wrong, 3)}</td><td class="r">${fmt(row.note_controller_unaware?.wrong, 3)}</td><td class="r">${fmt(row.fixed_check.wrong, 3)}</td><td class="r">${fmt(row.cost_of_ignoring_extensions, 3)}</td></tr>`; }).join("")}
        </tbody></table></div>
        <div class="legend" style="margin-top:8px"><span><span class="sw" style="background:var(--s1)"></span>latent (models σ)</span><span><span class="sw" style="background:var(--s2)"></span>projection</span><span><span class="sw" style="background:var(--s3)"></span>σ-unaware 8-state controller</span></div>
        <figcaption>False acceptance per policy (bars scaled to 0.25). “Cost of ignoring σ” is the expected-loss difference between the σ-unaware controller and the one that models σ.</figcaption></figure>
    </section>

    <section id="sec-learning"><h2>Learning the parameters</h2><div class="prose">
      <p>Controllers built from N randomised calibration episodes (${rec.E4.episode_length} interventions each), evaluated exactly on the true model; means over ${rec.E4.seeds} calibration sets. Plain EM is harmful with little data; MAP shrinkage (strength ${rec.E4.map_strength}) removes most of that harm but does not create an advantage. The oracle advantage is approached only at N = 1,600.</p></div>
      <figure class="fig"><div class="eyebrow">${kindBadge("simulated")} <span>E4 · simulated calibration data, exact evaluation</span></div>
        <div class="legend" data-slot="e4-legend" style="margin-bottom:8px"></div><div class="small-multiples" data-slot="e4"></div>
        <figcaption>Mean expected loss against the number of calibration episodes (log scale). Dashed lines: the latent and projection controllers with the true parameters. Lower is better.</figcaption></figure>
    </section>`;
}

function drawGrid(main, rec) {
  const grid = rec.E1.grid;
  const host1 = main.querySelector('[data-slot="grid-gain"]'), host2 = main.querySelector('[data-slot="grid-wrong"]');
  const W = 900, pl = 56, pr = 16;
  const bw = (W - pl - pr) / grid.length;
  const bars = (host, vals, label, color, H, showX) => {
    const raw = Math.max(...vals.map(Math.abs), 1e-9);
    const mag = 10 ** Math.floor(Math.log10(raw / 2));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s * 2 >= raw * 0.999 / 1.0 / 1) ?? 10 * mag;
    const mx = Math.max(step * 2, raw * 1.05);
    const pb = showX ? 46 : 8, pt = 22;
    const y = (v) => pt + (H - pt - pb) * (1 - v / mx);
    let out = `<text x="${pl}" y="13" font-weight="600" fill="var(--ink)">${label}</text>`;
    for (const t of [0, step, 2 * step].filter((v) => v <= mx)) out += `<line class="gridline" x1="${pl}" x2="${W - pr}" y1="${y(t)}" y2="${y(t)}"/><text x="${pl - 6}" y="${y(t) + 4}" text-anchor="end">${+t.toPrecision(3)}</text>`;
    vals.forEach((v, i) => {
      const x = pl + i * bw + bw * 0.2, w = Math.min(24, bw * 0.6), top = y(Math.max(v, 0)), h = Math.max(v > 0 ? 1.5 : 0, Math.abs(y(0) - y(v)));
      out += `<rect class="gbar" data-i="${i}" x="${x}" y="${v >= 0 ? top : y(0)}" width="${w}" height="${h}" rx="2" fill="${color}"/><rect class="gbar" data-i="${i}" x="${pl + i * bw}" y="${pt}" width="${bw}" height="${H - pt - pb}" fill="transparent"/>`;
    });
    out += `<line class="axis" x1="${pl}" x2="${W - pr}" y1="${y(0)}" y2="${y(0)}"/>`;
    if (showX) {
      grid.forEach((g, i) => { if (i % 3 === 0) out += `<text x="${pl + i * bw + 2}" y="${H - pb + 16}" font-size="10.5">π ${g.pi} · b ${g.blind}</text>`; });
      out += `<text x="${pl}" y="${H - 6}" font-size="10.5" fill="var(--ink-3)">each group of three: ρ = 0.6, 0.8, 0.95</text>`;
    }
    host.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">${out}</svg>`;
    host.querySelectorAll(".gbar").forEach((b) => {
      const g = grid[+b.dataset.i];
      b.addEventListener("mousemove", (e) => showTip(e, `<div class="t-h">π ${g.pi} · blind ${g.blind} · ρ ${g.rho}</div>loss: latent ${fmt(g.full_loss, 4)} · projection ${fmt(g.iid_loss, 4)}<br>gain ${fmt(g.gain, 4)}<br>false acceptance: latent ${fmt(g.full_wrong, 4)} · projection ${fmt(g.iid_wrong, 4)}<br>first action: ${esc(g.full_first)} / ${esc(g.iid_first)}`));
      b.addEventListener("mouseleave", hideTip);
    });
  };
  bars(host1, grid.map((g) => g.gain), "Loss reduction (latent vs projection)", "var(--s1)", 170, false);
  bars(host2, grid.map((g) => g.full_wrong - g.iid_wrong), "Extra false acceptance (latent − projection)", "var(--critical)", 170, true);
}

const E4_SERIES = [["latent_em", "latent EM", "var(--s1)"], ["latent_map", "latent MAP-EM", "var(--s2)"], ["latent_if_bic", "latent if BIC", "var(--s3)"], ["projection_fit", "projection (fitted)", "var(--s7)"], ["tuned_rule_fit", "tuned rule (fitted)", "var(--s5)"]];
function drawE4(main, rec) {
  main.querySelector('[data-slot="e4-legend"]').innerHTML = E4_SERIES.map(([, l, c]) => `<span><span class="sw" style="background:${c}"></span>${l}</span>`).join("") + `<span><span class="sw" style="background:none;border-top:2px dashed var(--ink-2);height:0;border-radius:0;width:16px"></span>oracle controllers</span>`;
  const host = main.querySelector('[data-slot="e4"]');
  const scen = rec.E4.scenarios;
  host.innerHTML = Object.keys(scen).map((k) => `<div class="chart" data-sc="${esc(k)}"></div>`).join("");
  for (const [k, sc] of Object.entries(scen)) {
    const el = host.querySelector(`[data-sc="${k}"]`);
    const W = 320, H = 230, pl = 44, pr = 12, pt = 26, pb = 30;
    const sizes = sc.by_size.map((b) => b.n_episodes);
    const all = sc.by_size.flatMap((b) => E4_SERIES.filter(([s]) => b[s]).map(([s]) => b[s].loss.mean)).concat([sc.latent_oracle_loss, sc.projection_oracle_loss]);
    const lo = Math.min(...all) * 0.97, hi = Math.max(...all) * 1.02;
    const lx = (n) => pl + (W - pl - pr) * (Math.log(n / sizes[0]) / Math.log(sizes[sizes.length - 1] / sizes[0]));
    const y = (v) => pt + (H - pt - pb) * (1 - (v - lo) / (hi - lo));
    let out = `<text x="${pl}" y="14" font-weight="600" fill="var(--ink)">${esc(k.replaceAll("_", " "))}</text>`;
    const ticks = 4;
    for (let i = 0; i <= ticks; i++) { const v = lo + (hi - lo) * i / ticks; out += `<line class="gridline" x1="${pl}" x2="${W - pr}" y1="${y(v)}" y2="${y(v)}"/><text x="${pl - 6}" y="${y(v) + 4}" text-anchor="end">${v.toFixed(2)}</text>`; }
    sizes.forEach((n) => (out += `<text x="${lx(n)}" y="${H - 10}" text-anchor="middle">${n.toLocaleString("en-US")}</text>`));
    out += `<line class="ref" x1="${pl}" x2="${W - pr}" y1="${y(sc.latent_oracle_loss)}" y2="${y(sc.latent_oracle_loss)}"/>`;
    if (Math.abs(sc.projection_oracle_loss - sc.latent_oracle_loss) > 1e-6) out += `<line class="ref" x1="${pl}" x2="${W - pr}" y1="${y(sc.projection_oracle_loss)}" y2="${y(sc.projection_oracle_loss)}" style="stroke-dasharray:2 3"/>`;
    for (const [s, , c] of E4_SERIES) {
      const pts = sc.by_size.filter((b) => b[s]).map((b) => [lx(b.n_episodes), y(b[s].loss.mean), b]);
      out += `<polyline points="${pts.map(([a, b]) => `${a},${b}`).join(" ")}" fill="none" stroke="${c}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
      out += pts.map(([a, b, row]) => `<circle class="e4pt" cx="${a}" cy="${b}" r="4" fill="${c}" stroke="var(--surface)" stroke-width="2" data-s="${s}" data-n="${row.n_episodes}"/>`).join("");
    }
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Learning curves ${esc(k)}">${out}</svg>`;
    el.querySelectorAll(".e4pt").forEach((p) => {
      const row = sc.by_size.find((b) => b.n_episodes === +p.dataset.n), v = row[p.dataset.s];
      p.addEventListener("mousemove", (e) => showTip(e, `<div class="t-h">${esc(E4_SERIES.find(([s]) => s === p.dataset.s)[1])} · N = ${p.dataset.n}</div>loss ${fmt(v.loss.mean, 3)} (sd ${fmt(v.loss.sd, 3)})<br>wrong ${fmt(v.wrong.mean, 3)} · abstain ${fmt(v.abstain.mean, 3)}<br>oracle: latent ${fmt(sc.latent_oracle_loss, 3)} · projection ${fmt(sc.projection_oracle_loss, 3)}`));
      p.addEventListener("mouseleave", hideTip);
    });
  }
}
