// AI Marketing Team dashboard. Plain JavaScript, no libraries.
// Data from the model is inserted with textContent; only server-sanitised Markdown HTML uses innerHTML.
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const el = (tag, props = {}, ...kids) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) node.append(kid);
  return node;
};
const fmt = (n, digits = 0) => (n === null || n === undefined || Number.isNaN(n)) ? "–"
  : Number(n).toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: digits });
const money = (n) => (n === null || n === undefined) ? "–" : `$${Number(n).toFixed(n < 0.1 ? 3 : 2)}`;
const pct = (n) => (n === null || n === undefined) ? "–" : `${(n * 100).toFixed(1)}%`;
const median = (xs) => { if (!xs.length) return null; const s = [...xs].sort((a, b) => a - b), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

async function api(path, opts = {}) {
  const isForm = opts.body instanceof FormData;
  const res = await fetch(path, {
    ...opts,
    headers: opts.body && !isForm ? { "Content-Type": "application/json" } : {},
    body: opts.body && !isForm ? JSON.stringify(opts.body) : opts.body,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

const state = { config: null, currentRun: null, perf: null, tab: "run" };

/* ---------------------------------------------------------------- icons */
const ICONS = {
  run: '<path d="M7 5l12 7-12 7z"/>',
  results: '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/>',
  performance: '<path d="M4 20V10"/><path d="M10 20V4"/><path d="M16 20v-7"/><path d="M22 20H2"/>',
  strategy: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  reports: '<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5"/><path d="M9 13h7M9 17h5"/>',
  setup: '<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/>',
};
document.querySelectorAll(".nav-item").forEach((b) => {
  b.insertAdjacentHTML("afterbegin", `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[b.dataset.icon]}</svg>`);
});

/* ---------------------------------------------------------------- theme */
function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  $("#theme-label").textContent = theme === "dark" ? "Light mode" : "Dark mode";
  $("#theme-toggle").setAttribute("aria-label", `Switch to ${theme === "dark" ? "light" : "dark"} mode`);
  try { localStorage.setItem("amt-theme", theme); } catch (e) { /* storage may be blocked */ }
  if (state.tab === "performance" && state.perf) loadPerformance(state.perf); // redraw charts in the new colours
}
$("#theme-toggle").addEventListener("click", () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
try { setTheme(localStorage.getItem("amt-theme") || "dark"); } catch (e) { setTheme("dark"); }

/* ----------------------------------------------------------------- tabs */
const PAGES = {
  run: ["Run the team", "Pick a business and a model plan, then watch each agent work."],
  results: ["Results", "Everything the team wrote, ready to copy."],
  performance: ["Performance", "How your posts are doing, and whether the plan is working."],
  strategy: ["Strategy", "The Strategist's plan, updated when results drop."],
  reports: ["Reports", "Model comparisons and quality scores from compare and eval."],
  setup: ["Setup", "Connect your AI keys and social accounts."],
};

function showTab(name) {
  if (!PAGES[name]) name = "run";
  state.tab = name;
  document.querySelectorAll(".nav-item").forEach((b) => {
    if (b.dataset.tab === name) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  });
  document.querySelectorAll(".tab-panel").forEach((p) => { p.hidden = p.id !== `tab-${name}`; });
  $("#page-title").textContent = PAGES[name][0];
  $("#page-sub").textContent = PAGES[name][1];
  renderActions(name);
  if (name === "results") loadRuns();
  if (name === "performance") loadPerformance();
  if (name === "strategy") loadStrategy();
  if (name === "reports") loadReports();
  history.replaceState(null, "", `#${name}`);
}
document.querySelectorAll(".nav-item").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));

function renderActions(name) {
  const box = $("#page-actions");
  box.replaceChildren();
  if (name === "performance") {
    const refresh = el("button", { class: "btn primary", id: "perf-refresh", text: "Refresh numbers", onclick: refreshNumbers });
    const imp = el("button", { class: "btn secondary", text: "Import CSV", onclick: () => $("#perf-csv").click() });
    box.append(imp, refresh);
  }
  if (name === "strategy") {
    box.append(el("button", { class: "btn primary", id: "strategy-run", text: "Update strategy now", onclick: runStrategy }));
  }
}

/* --------------------------------------------------------------- config */
async function loadConfig() {
  const c = state.config = await api("/api/config");
  $("#mode-badge").hidden = !c.mock;
  for (const s of [$("#run-brief"), $("#strategy-brief")]) {
    s.replaceChildren(...c.briefs.map((b) => el("option", { value: b.path, text: b.path })));
  }
  if (c.settings.strategy_brief) $("#strategy-brief").value = c.settings.strategy_brief;
  for (const s of [$("#run-preset"), $("#strategy-preset")]) {
    s.replaceChildren(...Object.keys(c.presets).map((p) => el("option", { value: p, text: p })));
  }
  $("#strategy-preset").value = c.settings.strategy_preset || "balanced";
  $("#strategy-auto").checked = !!c.settings.auto_strategy;
  $("#run-agents").replaceChildren(...c.agents.filter((a) => !["reviewer", "director"].includes(a.key)).map((a) =>
    el("label", {}, el("input", { type: "checkbox", value: a.key, checked: true }), a.title)));
  $("#run-mock").checked = c.mock;
  $("#run-mock").disabled = c.mock;
  renderPresetTable();
  renderSetup();
}

function agentTitle(key) {
  const a = state.config.agents.find((x) => x.key === key);
  return a ? a.title : (key === "strategist" ? "Performance Strategist" : key);
}

function renderPresetTable() {
  const c = state.config, preset = c.presets[$("#run-preset").value];
  const skills = c.skills.agents || {};
  const rows = Object.entries(preset.agents).map(([key, v]) =>
    el("tr", {}, el("td", { text: agentTitle(key) }), el("td", { text: v.model }), el("td", { text: v.effort }),
      el("td", { class: "skills-cell", text: (skills[key] || []).join(", ") || "–" })));
  $("#preset-table").replaceChildren(el("table", {}, el("thead", {}, el("tr", {},
    el("th", { text: "Agent" }), el("th", { text: "Model" }), el("th", { text: "Effort" }), el("th", { text: "Skills" }))),
    el("tbody", {}, rows)));
  const names = { anthropic: "ANTHROPIC_API_KEY", openai: "OPENAI_API_KEY" };
  const missing = preset.needs.filter((n) => !c.keys[n]);
  $("#run-keys").textContent = c.mock ? "Demo mode: no keys needed."
    : missing.length ? `This plan needs ${missing.map((m) => names[m]).join(" and ")} in your .env file, or turn on practice mode.`
      : `Keys ready: ${preset.needs.map((m) => names[m]).join(", ")}.`;
}
$("#run-preset").addEventListener("change", renderPresetTable);

/* ------------------------------------------------------------------ run */
const STATE_TEXT = { waiting: "Waiting", working: "Working", revising: "Revising", done: "Done", failed: "Failed", skipped: "Skipped" };

$("#run-start").addEventListener("click", async () => {
  $("#run-error").textContent = "";
  const agents = [...document.querySelectorAll("#run-agents input:checked")].map((i) => i.value);
  const sizes = $("#run-sizes").value === "both" ? ["square", "story"] : [$("#run-sizes").value];
  const body = {
    brief: $("#run-brief").value, preset: $("#run-preset").value, agents,
    revision_rounds: Number($("#run-rounds").value), images: Number($("#run-images").value),
    image_sizes: sizes, mock: $("#run-mock").checked,
  };
  if (body.images && !agents.includes("meta")) { $("#run-error").textContent = "Ad images need the Meta Ads agent turned on."; return; }
  try {
    $("#run-start").disabled = true;
    const job = await api("/api/run", { method: "POST", body });
    $("#run-open").hidden = true;
    pollJob(job.id, renderRunJob, () => { $("#run-start").disabled = false; });
  } catch (e) {
    $("#run-error").textContent = e.message;
    $("#run-start").disabled = false;
  }
});

function pollJob(id, render, onEnd) {
  const tick = async () => {
    try {
      const job = await api(`/api/jobs/${id}`);
      render(job);
      if (job.status === "running") setTimeout(tick, 1000);
      else if (onEnd) onEnd(job);
    } catch (e) { if (onEnd) onEnd(null); }
  };
  tick();
}

function renderRunJob(job) {
  $("#run-job-title").textContent = job.title;
  const agents = Object.entries(job.agents);
  const finished = agents.filter(([, a]) => ["done", "failed", "skipped"].includes(a.state)).length;
  $("#run-progress").style.width = agents.length ? `${(finished / agents.length) * 100}%` : "0";
  $("#run-progress-text").textContent = job.status === "done" ? `All ${agents.length} agents finished.`
    : job.status === "failed" ? "The run stopped. See the error below." : `${finished} of ${agents.length} agents finished`;
  const cards = agents.map(([key, a]) => el("div", { class: `agent-card ${a.state}` },
    el("div", { class: "name", text: a.title || key }),
    el("div", { class: "meta", text: a.model ? `${a.model} · ${a.effort}` : "" }),
    a.skills && a.skills.length ? el("div", { class: "meta", text: `Skills: ${a.skills.join(", ")}` }) : null,
    el("div", { class: `state ${a.state}` }, el("span", { class: "dot", "aria-hidden": "true" }), el("span", { text: STATE_TEXT[a.state] || a.state })),
    el("div", { class: "meta", text: [a.seconds !== undefined ? `${a.seconds}s` : "", a.cost ? money(a.cost) : "",
      a.version > 1 ? `draft ${a.version}` : "", a.made !== undefined ? `${a.made} image(s)` : ""].filter(Boolean).join(" · ") }),
    a.error ? el("div", { class: "error", text: a.error }) : null));
  $("#run-board").replaceChildren(...cards);
  $("#run-log").textContent = job.log.join("\n");
  if (job.status === "failed") $("#run-error").textContent = job.error;
  if (job.status === "done" && job.result) {
    $("#run-open").hidden = false;
    $("#run-open").onclick = () => { showTab("results"); openRun(job.result); };
  }
}

/* -------------------------------------------------------------- results */
async function loadRuns() {
  const runs = await api("/api/runs");
  const list = runs.map((r) => el("button", { class: "run-item", "aria-current": String(r.name === state.currentRun), onclick: () => openRun(r.name) },
    r.business, el("small", { text: `${r.created.replace("T", " ")} · ${money(r.cost)}${r.failed.length ? ` · ${r.failed.length} failed` : ""}` })));
  $("#runs").replaceChildren(...(list.length ? list : [el("p", { class: "muted", text: "No runs yet. Start one from Run the team." })]));
}

async function openRun(name) {
  state.currentRun = name;
  loadRuns();
  const run = await api(`/api/runs/${encodeURIComponent(name)}`);
  const errors = run.findings.filter((f) => f.severity === "error").length;
  const stat = (label, value) => el("div", { class: "stat" }, label, el("strong", { text: value }));
  $("#run-header").replaceChildren(
    el("h2", { text: run.business }),
    el("div", { class: "stat-row" },
      stat("Cost", money(run.usage.estimated_token_cost_usd)),
      stat("Time", `${fmt(run.seconds)}s`),
      stat("Copy check", `${errors} errors, ${run.findings.length - errors} warnings`),
      run.promotion ? stat("Deal", `${run.promotion.offer}${run.promotion.ends ? ` until ${run.promotion.ends}` : ""}`) : null),
    ...run.warnings.map((w) => el("p", { class: "hint", text: `Warning: ${w}` })));

  const views = [];
  for (const s of run.sections) views.push([s.key === "director" ? "Plan" : s.title.replace(" (Marketing Director)", ""), () => sectionView(s)]);
  if (run.meta_ads.length) views.push(["Meta ads to paste", () => metaView(run.meta_ads)]);
  if (run.images.length) views.push(["Images", () => imagesView(run.images)]);
  views.push(["Quality", () => qualityView(run)], ["Costs", () => costView(run)]);

  const nav = $("#run-subtabs");
  nav.hidden = false;
  nav.replaceChildren(...views.map(([label, render], i) => el("button", {
    "aria-selected": String(i === 0), text: label,
    onclick: (ev) => { nav.querySelectorAll("button").forEach((b) => b.setAttribute("aria-selected", "false"));
      ev.currentTarget.setAttribute("aria-selected", "true"); $("#run-body").replaceChildren(render()); },
  })));
  $("#run-body").replaceChildren(views[0][1]());
}

function sectionView(s) {
  const box = el("div", { class: "prose" });
  const copy = el("button", { class: "btn secondary small", text: "Copy text", onclick: () => copyText(s.markdown, copy) });
  box.append(el("div", { class: "row space" }, el("span", { class: "hint", text: `${s.model} · effort ${s.effort}${s.version > 1 ? ` · revised (draft ${s.version})` : ""}` }), copy));
  if (!s.ok) { box.append(el("p", { class: "error", text: `This agent failed: ${s.error}` })); return box; }
  const body = el("div"); body.innerHTML = s.html; box.append(body);
  if (s.sources.length) box.append(el("h2", { text: "Sources" }), el("ul", {}, s.sources.map((src) =>
    el("li", {}, el("a", { href: src.url, target: "_blank", rel: "noopener", text: src.title || src.url })))));
  return box;
}

function copyText(text, button) {
  navigator.clipboard.writeText(text).then(() => {
    const old = button.textContent; button.textContent = "Copied"; setTimeout(() => { button.textContent = old; }, 1200);
  });
}

function metaView(concepts) {
  const wrap = el("div");
  wrap.append(el("p", { class: "hint", text: "Paste these into Meta Ads Manager. Advantage+ creative takes up to 5 of each. Red counts are over Meta's limit." }));
  for (const c of concepts) {
    const card = el("div", { class: "concept" }, el("h3", { text: c.name }));
    if (c.angle) card.append(el("p", { class: "hint" }, el("strong", { text: "Angle: " }), c.angle));
    if (c.creative) card.append(el("p", { class: "hint" }, el("strong", { text: "Creative: " }), c.creative));
    for (const f of c.fields) {
      const btn = el("button", { class: "btn secondary small", text: "Copy", onclick: () => copyText(f.text, btn) });
      card.append(el("div", { class: "field", dir: f.lang === "AR" ? "rtl" : null },
        el("span", { class: "kind", text: `${f.kind}${f.lang !== "EN" ? ` (${f.lang})` : ""}` }),
        el("span", { class: "text", text: f.text }),
        el("span", { class: `count${f.over ? " over" : ""}`, text: `${f.length}/${f.limit}${f.over ? " over" : ""}` }), btn));
    }
    if (c.cta) card.append(el("p", { class: "hint" }, el("strong", { text: "Button: " }), c.cta));
    wrap.append(card);
  }
  return wrap;
}

function imagesView(images) {
  return el("div", {},
    el("p", { class: "hint", text: "Made by AI from your product photo. Check the product looks exactly right before using an image. Meta labels AI-made ad images." }),
    el("div", { class: "gallery" }, images.map((i) => el("figure", {},
      i.url ? el("a", { href: i.url, target: "_blank", rel: "noopener" }, el("img", { src: i.url, alt: `${i.concept} (${i.size_name})`, loading: "lazy" }))
        : el("div", { class: "empty", text: "Failed" }),
      el("figcaption", {}, el("strong", { text: i.concept }), ` · ${i.size_name}`, i.error ? el("div", { class: "error", text: i.error }) : null)))));
}

function qualityView(run) {
  const wrap = el("div", { class: "prose" });
  wrap.append(el("h2", { text: "Final copy check" }));
  if (!run.findings.length) wrap.append(el("p", { class: "muted", text: "No issues found." }));
  else wrap.append(table(["Section", "Severity", "Word", "Text", "Why"], run.findings.map((f) => [f.section, f.severity, f.phrase, f.excerpt, f.why])));
  for (const r of run.rounds) {
    wrap.append(el("h2", { text: `Review round ${r.number}` }),
      el("p", { text: `Revised: ${r.revised.join(", ") || "none"}. Approved: ${r.approved.join(", ") || "none"}.` }));
    if (r.error) wrap.append(el("p", { class: "error", text: r.error }));
    else { const d = el("details", {}, el("summary", { text: "Reviewer notes" })); const b = el("div"); b.innerHTML = r.notes_html; d.append(b); wrap.append(d); }
  }
  return wrap;
}

function costView(run) {
  const used = run.skills || {};
  const rows = Object.entries(run.agents).map(([k, a]) => [agentTitle(k), `${a.model} · ${a.effort}`, (used[k] || []).join(", ") || "–", a.calls,
    fmt(a.input_tokens), fmt(a.output_tokens), a.web_searches, money(a.estimated_token_cost_usd)]);
  rows.push(["Total", "", "", "", fmt(run.usage.input_tokens), fmt(run.usage.output_tokens), run.usage.web_searches, money(run.usage.estimated_token_cost_usd)]);
  return el("div", { class: "table-wrap" }, table(["Agent", "Model", "Skills", "Calls", "Input tokens", "Output tokens", "Searches", "Est. cost"], rows, [3, 4, 5, 6, 7]),
    el("p", { class: "hint", text: "Estimates from published token prices. Web search and image fees are extra." }));
}

function table(headers, rows, numeric = []) {
  return el("table", {}, el("thead", {}, el("tr", {}, headers.map((h, i) => el("th", { class: numeric.includes(i) ? "num" : null, text: h })))),
    el("tbody", {}, rows.map((r) => el("tr", {}, r.map((c, i) => el("td", { class: numeric.includes(i) ? "num" : null, text: String(c ?? "–") }))))));
}

/* ---------------------------------------------------------- performance */
const PLATFORM_VAR = { instagram: "--series-ig", facebook: "--series-fb" };
const seriesVar = (p) => PLATFORM_VAR[p] || "--series-other";
const seriesColor = (p) => cssVar(seriesVar(p));
const STATUS_ICON = { working: "✓", not_working: "!", too_early: "…" };

async function loadPerformance(payload) {
  const p = state.perf = payload || await api("/api/performance");
  $("#page-sub").textContent = p.analysis.taken_at
    ? `Numbers from ${p.analysis.taken_at.replace("T", " ")}. ${p.snapshots} refreshes saved.`
    : "No numbers yet. Click Refresh numbers or import a CSV.";
  const notes = [...(p.notes || [])];
  if (p.strategy_job) notes.push("The Strategist is writing a new plan. See Strategy.");
  $("#perf-notes").replaceChildren(...notes.map((n) => el("p", { text: n })));
  renderKpis(p);
  renderPlatforms(p);
  lineChart($("#chart-followers"), p.followers);
  donutChart($("#chart-mix"), p.posts);
  barChart($("#chart-views"), p.posts);
  postsTable(p.posts);
}

function renderKpis(p) {
  const platforms = p.analysis.platforms;
  const followers = platforms.reduce((s, x) => s + (x.followers || 0), 0);
  const changes = platforms.filter((x) => x.follower_change !== null);
  const change = changes.reduce((s, x) => s + x.follower_change, 0);
  const days = Math.max(0, ...changes.map((x) => x.follower_change_days || 0));
  const posts = [...p.posts].filter((x) => x.views !== null).sort((a, b) => b.posted_at.localeCompare(a.posted_at));
  const recent = median(posts.slice(0, 5).map((x) => x.views)), earlier = median(posts.slice(5).map((x) => x.views));
  const rate = median(p.posts.map((x) => x.engagement_rate).filter((x) => x !== null));
  const viewChange = recent !== null && earlier ? recent / earlier - 1 : null;
  const chip = (v, text) => el("span", { class: `chip ${v > 0 ? "up" : v < 0 ? "down" : ""}`, text: `${v > 0 ? "▲" : v < 0 ? "▼" : "•"} ${text}` });
  $("#perf-kpis").replaceChildren(
    el("div", { class: "kpi grad-a" }, el("div", { class: "label", text: "Followers, all platforms" }),
      el("div", { class: "value", text: fmt(followers) }),
      changes.length ? chip(change, `${change > 0 ? "+" : ""}${change} in ${days} days`) : el("div", { class: "sub", text: "Refresh again later to see a trend" })),
    el("div", { class: "kpi grad-b" }, el("div", { class: "label", text: "Median views, last 5 posts" }),
      el("div", { class: "value" }, fmt(recent), el("small", { text: "views" })),
      viewChange === null ? el("div", { class: "sub", text: "Needs more posts to compare" }) : chip(viewChange, `${(viewChange * 100).toFixed(0)}% vs earlier posts`)),
    el("div", { class: "kpi" }, el("div", { class: "label muted", text: "Median engagement rate" }),
      el("div", { class: "value", text: pct(rate) }),
      el("div", { class: "sub muted", text: "Likes, comments, shares and saves per view" })),
    el("div", { class: "kpi status" }, el("div", { class: "label muted", text: "Is the plan working?" }),
      el("div", { class: "value" }, el("span", { class: `status-icon ${p.status}`, "aria-hidden": "true", text: STATUS_ICON[p.status] }), p.status_text),
      el("div", { class: "sub muted", text: p.status === "not_working" ? "The Strategist can suggest a new plan." : p.status === "working" ? "Keep going." : "Post more to get a verdict." })));
}

function renderPlatforms(p) {
  const items = p.analysis.platforms.map((s) => el("div", { class: "platform" },
    el("span", { class: "name" }, el("span", { class: "swatch", style: `background:var(${seriesVar(s.platform)})` }), s.platform),
    el("span", { class: "pill", text: { working: "Working", not_working: "Not working", too_early: "Too early" }[s.status] }),
    el("span", { class: "num", text: fmt(s.followers) }),
    el("span", { class: "why", text: s.reasons.join(" ") })));
  $("#perf-platforms").replaceChildren(...(items.length ? items : [el("p", { class: "empty", text: "No platforms yet." })]));
}

async function refreshNumbers() {
  const btn = $("#perf-refresh");
  if (btn) btn.disabled = true;
  try { await loadPerformance(await api("/api/performance/refresh", { method: "POST", body: {} })); }
  catch (e) { $("#perf-notes").replaceChildren(el("p", { class: "error", text: e.message })); }
  finally { if (btn) btn.disabled = false; }
}
$("#perf-csv").addEventListener("change", async (ev) => {
  const file = ev.target.files[0]; if (!file) return;
  const form = new FormData(); form.append("file", file);
  try { await loadPerformance(await api("/api/performance/import", { method: "POST", body: form })); }
  catch (e) { $("#perf-notes").replaceChildren(el("p", { class: "error", text: e.message })); }
  ev.target.value = "";
});

/* charts */
const SVGNS = "http://www.w3.org/2000/svg";
const svg = (tag, attrs = {}) => { const n = document.createElementNS(SVGNS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); return n; };
const tip = $("#tooltip");
function showTip(ev, rows, title) {
  tip.replaceChildren(el("div", { class: "tt-title", text: title }), ...rows.map(([color, label, value]) => el("div", { class: "tt-row" },
    color ? el("span", { class: "swatch", style: `background:${color}` }) : null, el("strong", { text: value }), el("span", { text: label }))));
  tip.hidden = false;
  tip.style.left = `${Math.min(ev.clientX + 14, window.innerWidth - 300)}px`;
  tip.style.top = `${ev.clientY + 14}px`;
}
const hideTip = () => { tip.hidden = true; };

// Round axis ticks (1, 2, 2.5, 5 x 10^n) so gridlines land on readable numbers.
function niceScale(min, max, count = 4) {
  if (max <= min) max = min + 1;
  const raw = (max - min) / count, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * mag).find((s) => s >= raw);
  const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
  const ticks = []; for (let v = lo; v <= hi + step / 2; v += step) ticks.push(v);
  return { lo, hi, ticks };
}

function gridAndAxis(s, ticks, y, m, W) {
  for (const [i, v] of ticks.entries()) {
    s.append(svg("line", { class: i ? "gridline" : "baseline", x1: m.l, x2: W - m.r, y1: y(v), y2: y(v) }));
    const t = svg("text", { class: "tick", x: m.l - 8, y: y(v) + 4, "text-anchor": "end" }); t.textContent = fmt(v); s.append(t);
  }
}

function legend(items) {
  return el("div", { class: "legend" }, items.map(([name, color]) => el("span", {}, el("span", { class: "swatch", style: `background:${color}` }), name)));
}

let gradId = 0;
function lineChart(box, series) {
  const order = ["instagram", "facebook"];
  const names = Object.keys(series).sort((a, b) => ((order.indexOf(a) + 99) % 100) - ((order.indexOf(b) + 99) % 100));
  if (!names.length) { box.replaceChildren(el("p", { class: "empty", text: "Refresh on different days to see your follower trend." })); $("#followers-range").textContent = ""; return; }
  const W = 640, H = 250, m = { t: 14, r: 104, b: 28, l: 52 };
  const all = names.flatMap((n) => series[n]);
  const times = [...new Set(all.map(([t]) => t))].sort();
  const tx = (t) => new Date(t).getTime();
  const t0 = tx(times[0]), t1 = tx(times[times.length - 1]);
  const vals = all.map(([, v]) => v), vmin = Math.min(...vals), vmax = Math.max(...vals);
  const { lo, hi, ticks } = niceScale(Math.max(0, vmin - (vmax - vmin) * 0.15), vmax + (vmax - vmin) * 0.05);
  const x = (t) => m.l + (t1 === t0 ? 0.5 : (tx(t) - t0) / (t1 - t0)) * (W - m.l - m.r);
  const y = (v) => H - m.b - (v - lo) / (hi - lo) * (H - m.t - m.b);
  const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Followers over time by platform" });
  const defs = svg("defs"); s.append(defs);
  gridAndAxis(s, ticks, y, m, W);
  const fmtDate = (t) => new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  $("#followers-range").textContent = `${fmtDate(times[0])} to ${fmtDate(times[times.length - 1])}`;
  [times[0], times[times.length - 1]].forEach((t, i) => {
    const label = svg("text", { class: "tick", x: x(t), y: H - 8, "text-anchor": i ? "end" : "start" }); label.textContent = fmtDate(t); s.append(label);
  });
  for (const n of names) {
    const color = seriesColor(n), pts = series[n], id = `fill${++gradId}`;
    const g = svg("linearGradient", { id, x1: 0, y1: 0, x2: 0, y2: 1 });
    g.append(svg("stop", { offset: "0%", "stop-color": color, "stop-opacity": 0.32 }), svg("stop", { offset: "100%", "stop-color": color, "stop-opacity": 0 }));
    defs.append(g);
    const d = pts.map(([t, v], i) => `${i ? "L" : "M"}${x(t)},${y(v)}`).join(" ");
    s.append(svg("path", { d: `${d} L${x(pts[pts.length - 1][0])},${H - m.b} L${x(pts[0][0])},${H - m.b} Z`, fill: `url(#${id})` }));
    s.append(svg("path", { class: "line", stroke: color, d }));
    const [lt, lv] = pts[pts.length - 1];
    s.append(svg("circle", { class: "marker", cx: x(lt), cy: y(lv), r: 5, fill: color }));
    const lab = svg("text", { class: "endlabel", x: x(lt) + 10, y: y(lv) + 4 }); lab.textContent = `${n} ${fmt(lv)}`; s.append(lab);
  }
  const cross = svg("line", { class: "crosshair", y1: m.t, y2: H - m.b, visibility: "hidden" }); s.append(cross);
  const hit = svg("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" });
  hit.addEventListener("pointermove", (ev) => {
    const r = s.getBoundingClientRect(), px = (ev.clientX - r.left) / r.width * W;
    const nearest = times.reduce((a, t) => Math.abs(x(t) - px) < Math.abs(x(a) - px) ? t : a, times[0]);
    cross.setAttribute("x1", x(nearest)); cross.setAttribute("x2", x(nearest)); cross.setAttribute("visibility", "visible");
    const rows = names.map((n) => { const pt = series[n].find(([t]) => t === nearest); return pt ? [seriesColor(n), n, fmt(pt[1])] : null; }).filter(Boolean);
    showTip(ev, rows, new Date(nearest).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }));
  });
  hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
  s.append(hit);
  box.replaceChildren(s, legend(names.map((n) => [n, seriesColor(n)])));
}

function barChart(box, posts) {
  const data = posts.filter((p) => p.views !== null && p.views !== undefined).sort((a, b) => a.posted_at.localeCompare(b.posted_at)).slice(-20);
  if (!data.length) { box.replaceChildren(el("p", { class: "empty", text: "No post views yet." })); return; }
  const W = 640, H = 250, m = { t: 14, r: 8, b: 28, l: 52 };
  const { hi, ticks } = niceScale(0, Math.max(...data.map((p) => p.views)));
  const bw = (W - m.l - m.r) / data.length, gap = Math.max(4, Math.min(10, bw * 0.3));
  const y = (v) => H - m.b - v / hi * (H - m.t - m.b);
  const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Views per post, oldest to newest" });
  const defs = svg("defs"); s.append(defs);
  const platforms = [...new Set(data.map((p) => p.platform))];
  const ids = {};
  for (const pl of platforms) {
    const color = seriesColor(pl), id = `bar${++gradId}`;
    const g = svg("linearGradient", { id, x1: 0, y1: 0, x2: 0, y2: 1 });
    g.append(svg("stop", { offset: "0%", "stop-color": color, "stop-opacity": 1 }), svg("stop", { offset: "100%", "stop-color": color, "stop-opacity": 0.45 }));
    defs.append(g); ids[pl] = id;
  }
  gridAndAxis(s, ticks, y, m, W);
  data.forEach((p, i) => {
    const top = y(p.views), x0 = m.l + i * bw + gap / 2, w = Math.max(3, bw - gap), h = H - m.b - top, r = Math.min(6, w / 2, h);
    const d = `M${x0},${H - m.b} V${top + r} Q${x0},${top} ${x0 + r},${top} H${x0 + w - r} Q${x0 + w},${top} ${x0 + w},${top + r} V${H - m.b} Z`;
    const bar = svg("path", { class: "bar", d, fill: `url(#${ids[p.platform]})`, tabindex: 0, "aria-label": `${p.platform} ${p.posted_at.slice(0, 10)}: ${p.views} views` });
    const show = (ev) => showTip(ev, [[seriesColor(p.platform), "views", fmt(p.views)], [null, "interactions", fmt(p.interactions)],
      [null, "engagement", pct(p.engagement_rate)]], `${p.platform}, ${p.posted_at.slice(0, 10)}: ${(p.caption || "").slice(0, 60)}`);
    bar.addEventListener("pointermove", show);
    bar.addEventListener("focus", () => { const b = bar.getBoundingClientRect(); show({ clientX: b.right, clientY: b.top }); });
    bar.addEventListener("pointerleave", hideTip); bar.addEventListener("blur", hideTip);
    s.append(bar);
  });
  box.replaceChildren(s, legend(platforms.map((pl) => [pl, seriesColor(pl)])));
}

function donutChart(box, posts) {
  const parts = [["Likes", "likes", "--mix-1"], ["Comments", "comments", "--mix-2"], ["Shares", "shares", "--mix-3"], ["Saves", "saves", "--mix-4"]]
    .map(([label, key, v]) => [label, posts.reduce((s, p) => s + (p[key] || 0), 0), cssVar(v)]);
  const total = parts.reduce((s, [, n]) => s + n, 0);
  if (!total) { box.replaceChildren(el("p", { class: "empty", text: "No likes, comments, shares or saves yet." })); return; }
  const W = 260, H = 230, cx = W / 2, cy = H / 2, R = 96, r = 66, surface = cssVar("--card");
  const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Share of likes, comments, shares and saves" });
  let a0 = -Math.PI / 2;
  const pt = (rad, a) => [cx + rad * Math.cos(a), cy + rad * Math.sin(a)];
  for (const [label, n, color] of parts) {
    if (!n) continue;
    const a1 = a0 + (n / total) * Math.PI * 2 - (n === total ? 0.0001 : 0), large = a1 - a0 > Math.PI ? 1 : 0;
    const [x0, y0] = pt(R, a0), [x1, y1] = pt(R, a1), [x2, y2] = pt(r, a1), [x3, y3] = pt(r, a0);
    const arc = svg("path", { class: "arc", d: `M${x0},${y0} A${R},${R} 0 ${large} 1 ${x1},${y1} L${x2},${y2} A${r},${r} 0 ${large} 0 ${x3},${y3} Z`,
      fill: color, stroke: surface, "stroke-width": 2, tabindex: 0, "aria-label": `${label}: ${n} (${pct(n / total)})` });
    const show = (ev) => showTip(ev, [[color, label.toLowerCase(), `${fmt(n)} (${pct(n / total)})`]], "All posts");
    arc.addEventListener("pointermove", show);
    arc.addEventListener("focus", () => { const b = arc.getBoundingClientRect(); show({ clientX: b.right, clientY: b.top }); });
    arc.addEventListener("pointerleave", hideTip); arc.addEventListener("blur", hideTip);
    s.append(arc);
    a0 = a1;
  }
  const num = svg("text", { class: "center-num", x: cx, y: cy + 4, "text-anchor": "middle" }); num.textContent = fmt(total);
  const lab = svg("text", { class: "center-label", x: cx, y: cy + 24, "text-anchor": "middle" }); lab.textContent = "interactions";
  s.append(num, lab);
  box.replaceChildren(s, el("div", { class: "legend stacked" }, parts.map(([label, n, color]) =>
    el("span", {}, el("span", { class: "swatch", style: `background:${color}` }), `${label} `, el("strong", { text: pct(n / total) })))));
}

let postSort = { key: "posted_at", dir: -1 };
function postsTable(posts) {
  const cols = [["posted_at", "Date"], ["platform", "Platform"], ["media_type", "Type"], ["caption", "Caption"],
    ["views", "Views"], ["likes", "Likes"], ["comments", "Comments"], ["shares", "Shares"], ["saves", "Saves"], ["engagement_rate", "Engagement"]];
  const numeric = new Set(["views", "likes", "comments", "shares", "saves", "engagement_rate"]);
  if (!posts.length) { $("#perf-table").replaceChildren(el("p", { class: "empty", text: "No posts yet." })); return; }
  const sorted = [...posts].sort((a, b) => {
    const av = a[postSort.key] ?? -1, bv = b[postSort.key] ?? -1;
    return (av > bv ? 1 : av < bv ? -1 : 0) * postSort.dir;
  });
  $("#perf-table").replaceChildren(el("table", {},
    el("thead", {}, el("tr", {}, cols.map(([k, label]) => el("th", { class: numeric.has(k) ? "num" : null, "aria-sort": postSort.key === k ? (postSort.dir > 0 ? "ascending" : "descending") : null },
      el("button", { text: `${label}${postSort.key === k ? (postSort.dir > 0 ? " ▲" : " ▼") : ""}`,
        onclick: () => { postSort = { key: k, dir: postSort.key === k ? -postSort.dir : -1 }; postsTable(posts); } }))))),
    el("tbody", {}, sorted.map((p) => el("tr", {}, cols.map(([k]) => {
      if (k === "caption") return el("td", {}, p.url ? el("a", { href: p.url, target: "_blank", rel: "noopener", text: (p.caption || "(no caption)").slice(0, 70) }) : (p.caption || "").slice(0, 70));
      if (k === "posted_at") return el("td", { text: (p.posted_at || "").slice(0, 10) });
      if (k === "platform") return el("td", {}, el("span", { class: "pill" }, el("span", { class: "swatch", style: `background:var(${seriesVar(p.platform)})` }), p.platform));
      if (k === "engagement_rate") return el("td", { class: "num", text: pct(p.engagement_rate) });
      return el("td", { class: numeric.has(k) ? "num" : null, text: numeric.has(k) ? fmt(p[k]) : (p[k] || "–") });
    }))))));
}

/* ------------------------------------------------------------- strategy */
async function loadStrategy() {
  const [perf, list] = await Promise.all([api("/api/performance"), api("/api/strategies")]);
  const latest = list[0];
  const box = $("#strategy-latest");
  if (latest) {
    box.replaceChildren(el("p", { class: "hint", text: `Made ${latest.created_at.replace("T", " ")} ${latest.trigger === "auto" ? "automatically" : "by you"} with ${latest.model}, effort ${latest.effort}. Results were: ${latest.status_when_made.replace("_", " ")}.` }));
    if (latest.error) box.append(el("p", { class: "error", text: latest.error }));
    const body = el("div"); body.innerHTML = latest.html; box.append(body);
  }
  $("#strategy-history").replaceChildren(...(list.length ? list.map((s) => el("details", {},
    el("summary", { text: `${s.created_at.replace("T", " ")} (${s.trigger})` }), (() => { const d = el("div", { class: "prose" }); d.innerHTML = s.html; return d; })()))
    : [el("p", { class: "muted", text: "No strategies yet." })]));
  $("#strategy-job").replaceChildren(el("div", { class: "kpi status", style: "box-shadow:none;min-height:0;margin-bottom:1rem;background:var(--card-2)" },
    el("div", { class: "label muted", text: "Results right now" }),
    el("div", { class: "value" }, el("span", { class: `status-icon ${perf.status}`, "aria-hidden": "true", text: STATUS_ICON[perf.status] }), perf.status_text)));
}

async function runStrategy() {
  $("#strategy-error").textContent = "";
  const btn = $("#strategy-run"); btn.disabled = true;
  try {
    const job = await api("/api/strategy", { method: "POST", body: { brief: $("#strategy-brief").value } });
    $("#strategy-job").replaceChildren(el("span", { class: "state working" }, el("span", { class: "dot" }), el("span", { text: "The Strategist is thinking…" })));
    pollJob(job.id, () => {}, (j) => {
      btn.disabled = false;
      if (j && j.status === "failed") $("#strategy-error").textContent = j.error;
      loadStrategy();
    });
  } catch (e) { $("#strategy-error").textContent = e.message; btn.disabled = false; }
}

async function saveSettings(patch) { state.config.settings = await api("/api/settings", { method: "POST", body: patch }); }
$("#strategy-auto").addEventListener("change", (e) => saveSettings({ auto_strategy: e.target.checked }));
$("#strategy-brief").addEventListener("change", (e) => saveSettings({ strategy_brief: e.target.value }));
$("#strategy-preset").addEventListener("change", (e) => saveSettings({ strategy_preset: e.target.value }));

/* -------------------------------------------------------------- reports */
async function loadReports() {
  const reports = await api("/api/reports");
  $("#reports").replaceChildren(...(reports.length ? reports.map((r, i) => {
    const d = el("details", { open: i === 0 ? "" : null }, el("summary", { text: `${r.kind === "compare" ? "Model comparison" : "Quality scores"}: ${r.name}` }));
    const b = el("div", { class: "prose" }); b.innerHTML = r.html; d.append(b); return d;
  }) : [el("p", { class: "empty", text: "No reports yet. Run .venv\\Scripts\\python -m marketing_team compare to make one." })]));
}

/* ---------------------------------------------------------------- setup */
function renderSetup() {
  const k = state.config.keys;
  const rows = [["Claude (Anthropic)", "ANTHROPIC_API_KEY", k.anthropic], ["ChatGPT (OpenAI), text and images", "OPENAI_API_KEY", k.openai],
    ["Instagram", "INSTAGRAM_ACCESS_TOKEN", k.instagram], ["Facebook Page", "FACEBOOK_PAGE_ID and FACEBOOK_PAGE_ACCESS_TOKEN", k.facebook]];
  $("#setup-keys").replaceChildren(el("table", {}, el("thead", {}, el("tr", {}, el("th", { text: "Connection" }), el("th", { text: ".env setting" }), el("th", { text: "Status" }))),
    el("tbody", {}, rows.map(([a, b, ok]) => el("tr", {}, el("td", { text: a }), el("td", {}, el("code", { text: b })),
      el("td", { style: "white-space:nowrap" }, el("span", { class: "pill" }, el("span", { class: `dot ${ok ? "on" : ""}` }), ok ? "Connected" : "Not set")))))));
  renderSkills();
  $("#side-connections").replaceChildren(...[["Claude", k.anthropic], ["OpenAI", k.openai], ["Instagram", k.instagram], ["Facebook", k.facebook]]
    .map(([name, ok]) => el("span", {}, el("span", { class: `dot ${ok ? "on" : ""}`, "aria-hidden": "true" }), `${name} ${ok ? "connected" : "not set"}`)));
}

function renderSkills() {
  const sk = state.config.skills;
  const box = $("#setup-skills");
  if (!sk.skills.length) {
    box.replaceChildren(el("p", { class: "muted", text: sk.enabled === false && !sk.warnings.length
      ? "Skills are off. Add a skills/skills.yaml file, or set enabled: true in it." : "No skills loaded." }));
  } else {
    const byAgent = Object.entries(sk.agents).filter(([, names]) => names.length);
    box.replaceChildren(
      table(["Skill", "From", "Sections used", "Size"], sk.skills.map((s) =>
        [s.name, `${s.source} v${s.version} (${s.licence})`, String(s.sections.length || "all"), `~${fmt(s.chars / 4)} tokens`]), [3]),
      el("h3", { class: "gap-top", text: "Who uses what" }),
      el("ul", {}, byAgent.map(([agent, names]) => el("li", {}, el("strong", { text: agentTitle(agent) }), `: ${names.join(", ")}`))));
  }
  for (const w of sk.warnings) box.append(el("p", { class: "error", text: w }));
}

/* ----------------------------------------------------------------- boot */
loadConfig().then(() => showTab((location.hash || "#run").slice(1)))
  .catch((e) => { document.querySelector(".content").prepend(el("p", { class: "error", text: `Could not load the dashboard: ${e.message}` })); });
