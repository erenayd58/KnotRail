// Guided demo: a short narrative across the workspaces. Every step drives the real UI — the
// playground step starts real (scripted, offline) runs; nothing is pre-recorded for the tour.

import { $, esc } from "./core.js";

const wait = (sel, ms = 15000) => new Promise((resolve, reject) => {
  const t0 = performance.now();
  const tick = () => { const el = document.querySelector(sel); if (el) return resolve(el); if (performance.now() - t0 > ms) return reject(new Error("timed out waiting for " + sel)); requestAnimationFrame(tick); };
  tick();
});
const go = (hash) => { if (location.hash !== hash) location.hash = hash; };
const pulse = (el) => { if (!el) return; el.scrollIntoView({ behavior: "smooth", block: "start" }); el.classList.remove("pulse"); void el.offsetWidth; el.classList.add("pulse"); };

const STEPS = [
  {
    title: "The problem",
    text: "Long-horizon agents accept wrong values silently, and every later step builds on them. KnotRail records each step, derives what depends on what, and invalidates the work recorded as built on a wrong value. These six mechanisms are the whole harness.",
    run: async () => { go("#/overview"); pulse(await wait(".pipeline")); },
  },
  {
    title: "Inject a fault",
    text: "In the Playground we take a 6-stage task and inject a plausible 2–15 % deviation into one stage-1 read. The same task and fault run under four configurations: no safeguards (D), verifier (D+V), controller (D+K), both (D+V+K). Press “Run it” — four scripted runs are recorded now, offline and free.",
    action: "Run it",
    run: async () => { go("#/playground"); pulse(await wait('[data-slot="form"]')); },
    act: async () => {
      const form = await wait('[data-slot="form"]');
      form.querySelector('input[name="condition"][value="C1"]').click();
      form.fault_type.value = "plausible_deviation";
      form.querySelectorAll('input[name="configs"]').forEach((c) => { c.checked = ["D", "D+V", "D+K", "D+V+K"].includes(c.value); });
      form.querySelector('.seg[data-name="depth"] button[data-v="6"]').click();
      form.querySelector('.seg[data-name="structure"] button[data-v="deep"]').click();
      form.dispatchEvent(new Event("change"));
      const before = document.querySelector(".ocard")?.closest(".card")?.innerHTML;
      form.querySelector('[data-act="run"]').click();
      await new Promise((res) => { const t = setInterval(() => { const c = document.querySelector(".ocard")?.closest(".card"); if (c && c.innerHTML !== before && document.querySelector('[data-slot="swim"] svg')) { clearInterval(t); res(); } }, 150); setTimeout(() => { clearInterval(t); res(); }, 20000); });
      return true;
    },
  },
  {
    title: "Four outcomes from one fault",
    text: "Each lane is one configuration along agent turns. The red triangle is the hidden fault; ✕ marks verifier rejections, ◆ controller decisions, the ring the late alarm, ▼ the invalidation. Compare how each configuration ends — the outcome is on the right of each lane, and the cards above give the scores.",
    run: async () => { pulse((await wait('[data-slot="swim"] svg')).closest(".card")); },
  },
  {
    title: "Watch the error spread and get contained",
    text: "This is the rail map of the run with the full stack, at the moment the alarm arrives. One rail per company, one column per stage; dashed outlines are records derived from the faulted read. Press ▶ Play or the arrow buttons to move through the key events, and click any record for its lineage.",
    run: async () => {
      const card = document.querySelector('.ocard[data-cfg="D+V+K"]') || document.querySelector(".ocard");
      if (card) card.click();
      const insp = await wait('[data-slot="inspect"] .railmap svg');
      const trace = document.querySelector('[data-slot="inspect"] [data-opt="trace"]');
      if (trace && !trace.checked) trace.click();
      pulse(insp.closest(".card"));
    },
  },
  {
    title: "When should a controller retry?",
    text: "The research question underneath: after a rejection, re-check, retry, diversify or stop? The Policy lab solves this exactly. In the scenario with the largest gain, the latent-mode controller beats the strong history-independent baseline only by accepting more wrong answers. Move the sliders — everything recomputes exactly.",
    run: async () => {
      go("#/playground/policy");
      const b = await wait('[data-preset="maxgain"]'); b.click();
      pulse(await wait(".policy-table"));
    },
  },
  {
    title: "The decision tree",
    text: "Every branch the controller can take, with exact probabilities. Click a node: the panel shows what the controller believes there (versus the truth) and the expected loss of each option it weighed.",
    run: async () => { const t = await wait('[data-slot="tree"] svg'); pulse(t.closest(".card")); },
  },
  {
    title: "The finding, across 27 scenarios",
    text: "Over the whole grid the latent controller gains in only a few scenarios, always with more false acceptances. And ignoring verifier correlation (σ) costs more than ignoring latent error modes.",
    run: async () => { go("#/research/findings"); pulse(await wait('[data-slot="grid-gain"] svg')); },
  },
  {
    title: "Evidence is never mixed",
    text: "Every number carries its kind: scripted, simulated, replay, live or exact. The only live calls so far were a two-item integration check; live runs need explicit flags and a ledger cap, and this UI cannot start one. That's the tour — explore freely.",
    run: async () => { go("#/experiments/harness"); pulse(await wait(".cellbar")); },
  },
];

let idx = 0;
export function startTour() { idx = 0; show(); }

async function show() {
  const el = $("#tour");
  const s = STEPS[idx];
  el.hidden = false;
  el.innerHTML = `<div class="step-n">STEP ${idx + 1} OF ${STEPS.length}</div><div class="bar"><span style="width:${100 * (idx + 1) / STEPS.length}%"></span></div>
    <h3>${esc(s.title)}</h3><p>${esc(s.text)}</p><p class="xs" data-slot="msg" style="min-height:1em;margin:0 0 8px"></p>
    <div class="row"><button class="btn sm" data-t="close">Close</button><span class="spacer"></span>${idx ? `<button class="btn sm" data-t="back">Back</button>` : ""}
    ${s.act ? `<button class="btn sm primary" data-t="act">${esc(s.action)}</button>` : `<button class="btn sm primary" data-t="next">${idx === STEPS.length - 1 ? "Finish" : "Next"}</button>`}</div>`;
  el.querySelector('[data-t="close"]').addEventListener("click", () => { el.hidden = true; });
  el.querySelector('[data-t="back"]')?.addEventListener("click", () => { idx -= 1; show(); });
  el.querySelector('[data-t="next"]')?.addEventListener("click", () => { if (idx === STEPS.length - 1) { el.hidden = true; return; } idx += 1; show(); });
  el.querySelector('[data-t="act"]')?.addEventListener("click", async (e) => {
    e.target.disabled = true; e.target.textContent = "Running…";
    try { await s.act(); idx += 1; show(); } catch (err) { el.querySelector('[data-slot="msg"]').textContent = err.message; e.target.disabled = false; e.target.textContent = s.action; }
  });
  try { await s.run(); } catch (err) { el.querySelector('[data-slot="msg"]').textContent = err.message; }
}
