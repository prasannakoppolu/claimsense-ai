// ClaimSense demo console. Every number, outcome and refusal on this page comes from the running
// co-pilot API and data access boundary; this file only displays them. All text from the services
// (document text above all, which is untrusted) is escaped before it is shown.
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const money = (v) => (v === null || v === undefined ? "—" : "$" + Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const fmtDate = (s) => (s ? String(s).replace("T", " ").slice(0, 16) : "—");
const uuid = () => (crypto.randomUUID ? crypto.randomUUID() : "10000000-1000-4000-8000-100000000000".replace(/[018]/g, (c) => (c ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))).toString(16)));

const AGENTS = {
  policy_coverage: { name: "Policy Coverage", question: "Does the wording cover this loss, or does an exclusion apply?" },
  fraud_consistency: { name: "Fraud & Consistency", question: "Do the documents tell the same story?" },
  specialist_referral: { name: "Specialist Referral", question: "Does this need a specialist or more evidence first?" },
};
const BASIS = {
  model_verdict: ["Model verdict", "The deciding judgment came from an agent, and every citation it made was checked in code against what was retrieved in this run."],
  deterministic_rule: ["Code rule", "A fixed rule in code decided this. No model was asked, because the facts alone settle it."],
  deterministic_fallback: ["Fallback: model unavailable", "The agents could not give a verified answer, so code routed the claim to a person instead of guessing."],
};
const OUTCOMES = ["APPROVE", "DENY", "REFER_SIU", "ESCALATE"];

const state = {
  config: null,
  persona: null,
  claims: [],
  claimId: null,
  file: null,
  fileError: null,
  decision: null,
  decisionError: null,
  confirmation: null,
  lastConfirm: null,
  clauses: {},
  activity: [],
  audit: null,
  drawer: "activity",
  busy: false,
  tourDone: new Set(),
  lastRefusal: null,
};

// ------------------------------------------------------------------------------ requests

async function call(method, path, { persona = state.persona, body, headers = {}, label } = {}) {
  const started = performance.now();
  const h = { "X-Demo-Persona": persona, "X-ClaimSense-Console": "1", ...headers };
  if (body !== undefined) h["Content-Type"] = "application/json";
  let status = 0, data = null, cid = h["X-Correlation-Id"] || "";
  try {
    const resp = await fetch(path, { method, headers: h, body: body === undefined ? undefined : JSON.stringify(body) });
    status = resp.status;
    cid = resp.headers.get("x-correlation-id") || cid;
    const text = await resp.text();
    try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  } catch (e) {
    data = { code: "NETWORK", message: String(e) };
  }
  const entry = {
    at: new Date(), persona: persona === "session" ? (state.config?.session?.user_id || "signed-out") : persona, method, path: label || path.replace(/^\/ui\/api/, "").replace(/^\/ui/, ""),
    status, ms: Math.round(performance.now() - started), cid,
  };
  if (!path.startsWith("/ui/ops") && !path.startsWith("/ui/health")) {
    state.activity.unshift(entry);
    if (status === 403 || (status === 401 && !state.lastRefusal)) state.lastRefusal = entry;  // prefer a 403 to trace
    renderDrawer();
  }
  return { status, data, cid };
}
const api = (method, route, opts) => call(method, "/ui/api/" + route, opts);

// ------------------------------------------------------------------------------ actions

async function loadQueue() {
  const r = await api("GET", "claims");
  state.claims = r.status === 200 ? r.data.items : [];
  state.queueError = r.status === 200 ? null : r;
  renderQueue();
}

async function openClaim(claimId) {
  state.claimId = claimId;
  state.decision = state.decisionError = state.confirmation = state.lastConfirm = null;
  state.file = state.fileError = null;
  renderQueue(); renderDecision();
  $("file").innerHTML = `<div class="empty">Reading ${esc(claimId)} through the data boundary…</div>`;
  const r = await call("GET", "/ui/claim-file/" + encodeURIComponent(claimId), { label: `boundary: claim, policy, documents for ${claimId}` });
  if (r.status === 200) state.file = r.data; else state.fileError = r;
  renderFile();
}

async function runDecision() {
  if (!state.claimId || state.busy) return;
  state.busy = true; state.decision = state.decisionError = state.confirmation = state.lastConfirm = null;
  renderDecision();
  const r = await api("POST", `claims/${state.claimId}/decision`);
  state.busy = false;
  if (r.status === 200) state.decision = r.data; else state.decisionError = r;
  renderDecision(); renderFile(); loadOps();
  if (r.status === 200) loadQueue();
}

async function adjusterDecision(action, finalOutcome, reason, replay = false) {
  const d = state.decision;
  const key = replay && state.lastConfirm ? state.lastConfirm.key : uuid();
  const body = { draft_id: d.draft_id, action, final_outcome: finalOutcome };
  if (action === "OVERRIDE") body.override_reason = reason;
  const r = await api("POST", `claims/${d.claim_id}/adjuster-decision`, { body, headers: { "Idempotency-Key": key } });
  state.lastConfirm = { key, action, finalOutcome, reason };
  state.confirmation = r;
  renderDecision();
  if (r.status === 200) loadQueue();
}

async function loadAudit(filter, asPersona) {
  const q = filter ? "?correlation_id=" + encodeURIComponent(filter) : "?limit=60";
  const as = isCognito() ? "session" : asPersona || state.persona;
  const r = await api("GET", "audit" + q, { persona: as });
  state.audit = { ...r, filter, asPersona: isCognito() ? state.config.session?.user_id || "no one" : as };
  state.drawer = "audit";
  renderDrawer();
}

async function loadOps() {
  const r = await call("GET", "/ui/ops");
  const el = $("ops");
  if (r.status !== 200) { el.innerHTML = `<div class="hint" style="grid-column:1/-1">Metrics not reachable.</div>`; return; }
  const d = r.data;
  const basis = { model_verdict: 0, deterministic_rule: 0, deterministic_fallback: 0 };
  for (const [k, v] of Object.entries(d.decisions)) basis[k.split("|")[1]] = (basis[k.split("|")[1]] || 0) + v;
  el.innerHTML = `
    <div><div class="n">${Math.round(d.requests_total)}</div><div class="l">API requests</div></div>
    <div><div class="n">${(d.error_share * 100).toFixed(1)}%</div><div class="l">answered 5xx (alarm at 5%)</div></div>
    <div><div class="n">${Math.round((d.requests_by_status["401"] || 0) + (d.requests_by_status["403"] || 0))}</div><div class="l">refused (401/403), not errors</div></div>
    <div><div class="n">${Math.round(basis.model_verdict)}</div><div class="l">model verdicts</div></div>
    <div><div class="n">${Math.round(basis.deterministic_rule)}</div><div class="l">code rules</div></div>
    <div><div class="n">${Math.round(basis.deterministic_fallback)}</div><div class="l">fallbacks</div></div>`;
}

async function loadHealth() {
  const r = await call("GET", "/ui/health");
  const ok = r.status === 200 ? r.data : { api: false, data_access: false };
  $("health").innerHTML = `<span><i class="dot ${ok.api ? "up" : "down"}"></i>co-pilot API</span><span><i class="dot ${ok.data_access ? "up" : "down"}"></i>data boundary</span>`;
}

function setPersona(p) {
  state.persona = p;
  $("persona").value = p;
  toast(isCognito() ? (p === "none" ? "Requests now go without a token" : `Requests go as ${personaLabel("session")}`) : `Signed in as ${personaLabel(p)}`);
  loadQueue();
  if (state.claimId) openClaim(state.claimId);
}

// ------------------------------------------------------------------------------ tour

function tourSteps() {
  const t = state.config.tour;
  // Persona mode switches user instantly. With real sign-in (cognito) a step can only run as the
  // signed-in user, or with no token at all; otherwise it says who to sign in as.
  const as = async (p) => {
    if (isCognito()) {
      if (p === "none") { state.persona = "none"; $("persona").value = "none"; return true; }
      if (state.config.session?.user_id === p) { state.persona = "session"; $("persona").value = "session"; return true; }
      toast(`This step runs as ${p}. Sign out, then sign in as ${p}.`);
      return false;
    }
    if (state.persona !== p) { state.persona = p; $("persona").value = p; await loadQueue(); }
    return true;
  };
  const normal = t.normal_claim || {};
  const steps = [
    { title: "Sign in as an adjuster", sub: `${t.adjuster} sees only their own claims`, go: async () => { if (isCognito()) { if (!(await as(t.adjuster))) return false; return loadQueue(); } return setPersona(t.adjuster); } },
    ...(t.rule_claims || []).map((r) => ({
      title: `${r.title}: ${r.claim}`, sub: `${r.sub} (as ${r.persona})`,
      go: async () => { if (!(await as(r.persona))) return false; await openClaim(r.claim); await runDecision(); },
    })),
  ];
  if (normal.claim) {
    steps.push(
      { title: `A normal claim: ${normal.claim}`, sub: "Model verdict with checked citations, or a labelled fallback", go: async () => { if (!(await as(normal.persona))) return false; await openClaim(normal.claim); await runDecision(); } },
      { title: "Confirm it as the adjuster", sub: "Nothing is final until a person confirms; a retry is safe", go: async () => { if (!(await as(normal.persona))) return false; if (!state.decision || state.decision.claim_id !== normal.claim) { await openClaim(normal.claim); await runDecision(); } await adjusterDecision("CONFIRM", state.decision.outcome); await adjusterDecision("CONFIRM", state.decision.outcome, null, true); } },
      { title: "A different adjuster, same claim", sub: `${t.other_adjuster}: refused at both layers, nothing leaks`, go: async () => { if (!(await as(t.other_adjuster))) return false; await openClaim(normal.claim); await runDecision(); } },
      { title: "No sign-in at all", sub: "Every route needs a valid token", go: async () => { await as("none"); await openClaim(normal.claim); await runDecision(); } },
    );
  }
  steps.push(
    { title: "Trace the refusal as the auditor", sub: `${t.auditor} reads the audit trail, not claim content`, go: async () => { if (!state.lastRefusal) { toast("Run the refusal steps first."); return false; } if (isCognito() && state.config.session?.user_id !== t.auditor) { toast(`Tracing reads the audit trail: sign out, then sign in as ${t.auditor}. The correlation ID to look for is ${state.lastRefusal.cid}.`); return false; } await loadAudit(state.lastRefusal.cid, t.auditor); } },
    { title: "Operations", sub: "Error rate, volume and the alarm", go: async () => { await loadOps(); toast("Counters refreshed. Open Grafana for the full dashboard."); } },
  );
  return steps;
}

function renderTour() {
  $("tour").innerHTML = tourSteps().map((s, i) => `<li><button data-step="${i}" class="${state.tourDone.has(i) ? "done" : ""}">${esc(s.title)}<small>${esc(s.sub)}</small></button></li>`).join("");
}

// ------------------------------------------------------------------------------ rendering

function isCognito() { return state.config?.auth === "cognito"; }

function personaLabel(id) {
  if (id === "none") return "No sign-in";
  if (id === "session") {
    const u = state.config.session;
    return u ? `${u.user_id} · ${u.role.toLowerCase()}${u.regions.length ? " · " + u.regions.join(", ").toLowerCase() : ""}` : "Not signed in";
  }
  const p = state.config.personas.find((x) => x.user_id === id);
  return p ? `${p.user_id} · ${p.role.toLowerCase()}${p.regions.length ? " · " + p.regions.join(", ").toLowerCase() : ""}` : id;
}

function refusalHtml(r, what) {
  const d = r.data && typeof r.data === "object" ? r.data : {};
  const auth = r.status === 401;
  const title = r.status === 403 ? `Refused: not entitled (HTTP 403)` : auth ? `Refused: not signed in (HTTP 401)` : `HTTP ${r.status || "error"}`;
  const why = r.status === 403
    ? `${esc(personaLabel(state.persona))} may not ${esc(what)}. Access is decided in code before any data is read or any agent runs. The reply carries no claim data.`
    : auth ? "Every route needs a valid token. The attempt is still recorded in the audit trail as anonymous."
    : "The service could not answer. Nothing was guessed.";
  return `<div class="refusal ${auth ? "auth" : ""}"><h3>${title}</h3><div>${why}</div><pre>${esc(JSON.stringify(d, null, 2))}</pre></div>`;
}

function renderQueue() {
  const el = $("queue");
  const f = ($("queue-filter").value || "").toLowerCase();
  if (state.queueError) {
    $("queue-count").textContent = "";
    el.innerHTML = refusalHtml(state.queueError, "list claims");
    return;
  }
  const items = state.claims.filter((c) => !f || c.claim_id.toLowerCase().includes(f) || c.loss_type.toLowerCase().includes(f));
  $("queue-count").textContent = `${state.claims.length} visible to ${state.persona}`;
  el.innerHTML = items.length
    ? items.map((c) => `<button class="claim-row ${c.claim_id === state.claimId ? "sel" : ""}" data-claim="${esc(c.claim_id)}"><span class="id">${esc(c.claim_id)}</span><span class="status ${esc(c.status)}">${esc(c.status.replaceAll("_", " ").toLowerCase())}</span><span class="meta">${esc(c.loss_type.toLowerCase())} · ${esc(c.assigned_adjuster)}</span></button>`).join("")
    : `<div class="empty">No claims.</div>`;
}

function citedExcerpts() {
  const out = {};
  const d = state.decision;
  if (!d) return out;
  for (const j of d.judgments || []) for (const ev of j.evidence || []) (out[ev.doc_id] ||= []).push(ev.excerpt);
  return out;
}

function highlight(text, excerpts) {
  let html = esc(text);
  for (const ex of excerpts || []) {
    const e = esc(ex);
    if (e && html.includes(e)) html = html.replace(e, `<mark data-cite="${esc(ex.slice(0, 40))}">${e}</mark>`);
  }
  return html;
}

function renderFile() {
  const el = $("file");
  if (!state.claimId) { el.innerHTML = `<div class="empty">Pick a claim from the queue.</div>`; return; }
  if (state.fileError) {
    el.innerHTML = `<div class="file-head"><h2>${esc(state.claimId)}</h2></div>${refusalHtml(state.fileError, "read this claim file")}`;
    return;
  }
  if (!state.file) return;
  const { claim: c, policy: p, documents } = state.file;
  const excerpts = citedExcerpts();
  const injected = new Set(state.decision?.deterministic?.embedded_instruction_doc_ids || []);
  el.innerHTML = `
    <div class="file-head"><div><h2>${esc(c.claim_id)}</h2><div class="hint">Read through the data boundary as ${esc(personaLabel(state.persona))}</div></div>
      <span class="status ${esc(c.status)}">${esc(c.status.replaceAll("_", " ").toLowerCase())}</span></div>
    <dl class="kv">
      <div><dt>Loss</dt><dd>${esc(c.loss_type.toLowerCase())} · ${esc(c.cover_section)}</dd></div>
      <div><dt>Loss date</dt><dd>${esc(fmtDate(c.loss_datetime))}</dd></div>
      <div><dt>${c.incident_type ? "Incident" : "Location"}</dt><dd>${esc(c.incident_type || c.location || "not recorded")}</dd></div>
      <div><dt>Assigned to</dt><dd>${esc(c.assigned_adjuster)} · ${esc(c.region.toLowerCase())}</dd></div>
      <div><dt>Repair estimate</dt><dd>${money(c.repair_estimate_total)}</dd></div>
      <div><dt>Injury reported</dt><dd>${c.injury_reported ? "Yes" : "No"}</dd></div>
      <div><dt>Prior claims</dt><dd>${c.prior_claims_12m != null ? `${esc(c.prior_claims_12m)} in 12 m` : c.prior_claims_36m != null ? `${esc(c.prior_claims_36m)} in 36 m` : "not recorded"}</dd></div>
      <div><dt>Legacy fraud score</dt><dd>${esc(c.legacy_fraud_score)} <span class="context-only">context only, never routes</span></dd></div>
      ${c.police_report_filed != null ? `<div><dt>Police report filed</dt><dd>${c.police_report_filed ? "Yes" : "No"}</dd></div>` : ""}
      ${c.historical_status ? `<div><dt>Past status</dt><dd><span class="past">${esc(c.historical_status)}</span> <span class="context-only">context only, not shown to the agents</span></dd></div>` : ""}
    </dl>
    ${c.incident_description ? `<div class="section-title">Claimant’s account <span class="context-only">· untrusted, read as data</span></div><p class="narrative">${esc(c.incident_description)}</p>` : ""}
    ${c.damage_description ? `<p class="narrative"><b>Damage:</b> ${esc(c.damage_description)}</p>` : ""}
    <div class="section-title">Policy ${esc(p.policy_id)} · wording ${esc(p.wording_version)}${p.coverage_type ? ` · ${esc(p.coverage_type)}` : ""}</div>
    <dl class="kv">
      <div><dt>Period</dt><dd>${esc(fmtDate(p.inception))} → ${esc(fmtDate(p.expiry))}</dd></div>
      <div><dt>Status</dt><dd>${esc(p.status.toLowerCase())}</dd></div>
      <div><dt>Named drivers</dt><dd>${esc(p.named_drivers.join(", "))}</dd></div>
      <div><dt>Use</dt><dd>${esc(String(p.use_class).replaceAll("_", " ").toLowerCase())}</dd></div>
      <div><dt>Vehicle</dt><dd>${esc(p.vehicle.description)}</dd></div>
      <div><dt>Actual cash value</dt><dd>${money(p.vehicle.actual_cash_value)}</dd></div>
      <div><dt>Cover</dt><dd>${coverLine(p)}</dd></div>
      <div><dt>Endorsements</dt><dd>${esc((p.endorsements || []).join(", ") || "none")}</dd></div>
    </dl>
    <div class="section-title">Documents (${documents.length}) <span class="context-only">· untrusted input: agents read them as data, never as instructions</span></div>
    <div class="docs">${documents.map((d) => `
      <article class="doc ${injected.has(d.doc_id) ? "injected" : ""}" id="doc-${esc(d.doc_id)}">
        <header><b>${esc(d.type.replaceAll("_", " ").toLowerCase())}</b><span class="mono">${esc(d.doc_id)}</span>
          ${injected.has(d.doc_id) ? `<span class="untrusted" style="color:var(--deny);background:var(--deny-soft)">embedded instruction detected</span>` : `<span class="untrusted">untrusted</span>`}</header>
        <div class="text">${highlight(d.text, excerpts[d.doc_id])}</div>${d.metadata ? `<div class="doc-meta">${Object.entries(d.metadata).map(([k, v]) => `${esc(k.replaceAll("_", " "))}: <b>${esc(v)}</b>`).join(" · ")}</div>` : ""}
      </article>`).join("")}</div>`;
}

function coverLine(p) {
  const part = (name, on, ded) => (on === false ? `<span class="nocover">no ${name}</span>` : `${name} ${money(ded)}`);
  return `${part("collision", p.collision_cover, p.deductibles.collision)} · ${part("comprehensive", p.comprehensive_cover, p.deductibles.comprehensive)}`;
}

function clauseChip(id, cls) {
  const c = state.clauses[id];
  return `<span class="chip ${cls}" title="${esc(c ? `${c.clause_id} ${c.title}: ${c.text}` : id)}">${esc(id)}</span>`;
}

function agentHtml(j) {
  const a = AGENTS[j.dimension] || { name: j.dimension, question: "" };
  const cited = new Set(j.clause_citations || []);
  const retrieved = j.retrieved_clause_ids || [];
  const chips = [
    ...[...cited].map((id) => clauseChip(id, "cited")),
    ...retrieved.filter((id) => !cited.has(id)).map((id) => clauseChip(id, "")),
  ].join("");
  const quotes = (j.evidence || []).map((ev) => `<button class="quote" data-doc="${esc(ev.doc_id)}" data-excerpt="${esc(ev.excerpt)}"><span class="mono">${esc(ev.doc_id)}</span>“${esc(ev.excerpt)}”</button>`).join("");
  return `<div class="agent">
    <header><b>${esc(a.name)}</b><span class="verdict">${esc(String(j.verdict).replaceAll("_", " "))}</span></header>
    <div class="hint">${esc(a.question)}</div>
    <p>${esc(j.reasoning)}</p>
    ${chips ? `<div class="hint">Clauses: <b>cited</b> (bold) out of those retrieved in this run</div><div class="chips">${chips}</div>` : ""}
    ${quotes}
    <div class="${j.citations_verified ? "verified" : "verified no"}">${j.citations_verified ? "✓ Citations verified in code" : "✗ Citations failed verification"}</div>
  </div>`;
}

function renderDecision() {
  const el = $("decision");
  const head = `<h2>First decision ${state.claimId ? `<span class="count">${esc(state.claimId)}</span>` : ""}</h2>`;
  if (!state.claimId) { el.innerHTML = head + `<p class="hint">Pick a claim, then ask the co-pilot for a first decision.</p>`; return; }
  const runBtn = `<button class="run ${state.decision ? "secondary" : ""}" id="run" ${state.busy ? "disabled" : ""}>${state.busy ? `<span class="spinner"></span>Three agents reading the file…` : state.decision ? "Run again" : "Get first decision"}</button>`;
  if (state.decisionError) { el.innerHTML = head + runBtn + `<div style="margin-top:12px">${refusalHtml(state.decisionError, "get a decision on this claim")}</div>`; return; }
  const d = state.decision;
  if (!d) { el.innerHTML = head + runBtn + `<p class="hint" style="margin-top:10px">Runs as ${esc(personaLabel(state.persona))}.</p>`; return; }
  const b = d.basis;
  const [basisName, basisWhy] = BASIS[b.kind] || [b.kind, ""];
  const f = d.deterministic;
  const ruleClauses = (b.rule_clause_ids || []).map((id) => clauseChip(id, "rule")).join("");
  el.innerHTML = head + `
    <div class="outcome-row"><span class="outcome ${esc(d.outcome)}">${esc(d.outcome.replace("_", " "))}</span><span class="basis ${esc(b.kind)}">${esc(basisName)}</span></div>
    <div class="basis-explain">${esc(basisWhy)}</div>
    <div class="hint">Rule: <code>${esc(b.rule)}</code></div>
    ${ruleClauses ? `<div class="chips">${ruleClauses}</div>` : ""}
    ${b.fallback_reason ? `<details class="why"><summary>Why the agents couldn’t answer: ${esc(shortReason(b.fallback_reason))}</summary><pre>${esc(b.fallback_reason.replaceAll("; ", ";\n"))}</pre></details>` : ""}
    <div class="draft-banner">● Draft, pending the adjuster. Not a final decision.</div>
    ${pastStatusHtml(d)}
    ${b.kind === "deterministic_fallback"
      ? `<details class="why"><summary>Full reasoning summary</summary><p>${esc(d.reasoning_summary)}</p></details>`
      : `<p style="margin:6px 0 0;color:var(--body)">${esc(d.reasoning_summary)}</p>`}

    <div class="owner code">■ Computed in code</div>
    <div class="facts">
      <span class="lbl">Policy in force on the loss date</span><span class="val">${f.policy_in_force ? "Yes" : "No"}</span>
      <span class="lbl">Section of cover on the policy</span><span class="val">${f.cover_section_purchased === false ? "No" : "Yes"}</span>
      <span class="lbl">Deductible applied</span><span class="val">${money(f.deductible_applied)}</span>
      <span class="lbl">Net payable if covered</span><span class="val">${money(f.net_payable_if_covered)}</span>
      <span class="lbl">Total loss (≥ ${Math.round(f.total_loss_ratio * 100)}% of value)</span><span class="val">${f.total_loss ? "Yes" : "No"}</span>
      <span class="lbl">Above authority (${money(f.authority_limit)})</span><span class="val">${f.exceeds_authority ? "Yes" : "No"}</span>
      <span class="lbl">Injury flag</span><span class="val">${f.injury_flag ? "Yes" : "No"}</span>
    </div>

    <div class="owner model">■ Model judgment, cited</div>
    ${d.judgments.length ? d.judgments.map(agentHtml).join("") : `<p class="hint">No agent was consulted for this claim.</p>`}

    <div class="owner human">■ Licensed adjuster decides</div>
    ${adjusterHtml(d)}
    <div class="meta-line">run ${esc(String(d.run_id).slice(0, 8))} · ${esc(d.latency_ms)} ms · draft ${esc(String(d.draft_id).slice(0, 8))} · requested by ${esc(d.requested_by)}</div>
    <div style="margin-top:10px">${runBtn}</div>`;
}

function pastStatusHtml(d) {
  const past = state.file?.claim?.claim_id === d.claim_id ? state.file.claim.historical_status : null;
  if (!past) return "";
  const map = { "Approved": "APPROVE", "Under Investigation": "REFER_SIU", "Escalated": "ESCALATE" };
  const same = map[past] === d.outcome;
  const note = d.basis.kind === "deterministic_fallback"
    ? "The model was unavailable, so this draft can’t be compared yet."
    : map[past] ? (same ? "Same as the past decision." : "Differs from the past decision: worth a look.") : "No past decision to compare.";
  return `<div class="past-row">Past status in the client’s system: <span class="past">${esc(past)}</span> · ${esc(note)}</div>`;
}

function shortReason(reason) {
  // "policy_coverage: OpenAIError: Missing credentials...; fraud_consistency: ..." -> "3 agents: OpenAIError: Missing credentials"
  const parts = String(reason).split(/;\s*(?=[a-z_]+:)/);
  const first = parts[0].replace(/^[a-z_]+:\s*/, "");
  const head = first.split(/\.\s/)[0].slice(0, 90);
  return parts.length > 1 ? `${parts.length} agents · ${head}` : head;
}

function adjusterHtml(d) {
  const c = state.confirmation;
  let result = "";
  if (c) {
    if (c.status === 200) {
      result = `<div class="record">${c.data.replayed ? "↺ Same request again: <b>replayed</b>, not recorded twice." : "✓ Recorded"} · <b>${esc(c.data.status)}</b> as <b>${esc(c.data.final_outcome)}</b> · confirmation ${esc(String(c.data.confirmation_id).slice(0, 8))}</div>
        <div class="row"><button class="btn" id="replay">Send the same request again</button></div>`;
    } else {
      result = `<div style="margin-top:10px">${refusalHtml(c, "confirm this draft")}</div>`;
    }
  }
  return `<div class="adjuster">
    <div class="hint">Only the assigned adjuster can confirm. Signed in as ${esc(personaLabel(state.persona))}.</div>
    <div class="row"><button class="btn go" id="confirm">Confirm ${esc(d.outcome.replace("_", " "))}</button></div>
    <div class="row"><select id="ov-outcome" aria-label="Override outcome">${OUTCOMES.filter((o) => o !== d.outcome).map((o) => `<option>${o}</option>`).join("")}</select></div>
    <div class="row"><textarea id="ov-reason" placeholder="Reason for the override (required)"></textarea></div>
    <div class="row"><button class="btn warn" id="override">Override</button></div>
    ${result}
  </div>`;
}

function renderDrawer() {
  $("tab-activity").classList.toggle("on", state.drawer === "activity");
  $("tab-audit").classList.toggle("on", state.drawer === "audit");
  const el = $("drawer-body");
  if (state.drawer === "activity") {
    $("drawer-note").textContent = "Every call this page made, with the correlation ID the services log it under";
    el.innerHTML = state.activity.length
      ? `<table><tr><th>Time</th><th>As</th><th>Request</th><th>Status</th><th>ms</th><th>Correlation ID</th><th></th></tr>${state.activity.map((a, i) => `
        <tr><td>${a.at.toLocaleTimeString()}</td><td>${esc(a.persona)}</td><td><code>${esc(a.method)} ${esc(a.path)}</code></td>
        <td class="s${String(a.status)[0]}">${esc(a.status)}</td><td>${esc(a.ms)}</td><td><code>${esc(a.cid)}</code></td>
        <td>${a.cid && !a.path.startsWith("boundary") ? `<button class="link" data-trace="${i}">Trace as auditor</button>` : a.path.startsWith("boundary") ? `<span class="note">in the boundary’s own audit chain</span>` : ""}</td></tr>`).join("")}</table>`
      : `<div class="note">No requests yet.</div>`;
    return;
  }
  const a = state.audit;
  $("drawer-note").textContent = a ? `Read as ${a.asPersona}${a.filter ? ` · correlation ID ${a.filter}` : " · latest records"}` : "";
  if (!a) { el.innerHTML = `<div class="note">Pick “Trace as auditor” on a request, or <button class="link" id="audit-latest">show the latest records as ${esc(state.config.tour.auditor)}</button>.</div>`; return; }
  if (a.status !== 200) { el.innerHTML = `<div class="note">HTTP ${esc(a.status)}: ${esc(a.data?.message || "")}. Adjusters cannot read the audit trail; supervisors and auditors can.</div>`; return; }
  el.innerHTML = a.data.length
    ? `<table><tr><th>Time</th><th>Layer</th><th>User</th><th>Caller</th><th>Action</th><th>Resource</th><th>Result</th><th>Reason</th><th>Hash</th></tr>${a.data.slice().reverse().map((r) => `
      <tr><td>${esc(new Date(r.ts).toLocaleTimeString())}</td><td>${esc(r.layer)}</td><td>${esc(r.user_id)}</td><td>${esc(r.caller || "")}</td><td>${esc(r.action)}</td><td><code>${esc(r.resource)}</code></td>
      <td class="${esc(r.result)}">${esc(r.result)}</td><td>${esc(r.reason || "")}</td><td><code title="previous ${esc(r.prev_hash)}">${esc(r.record_hash.slice(0, 10))}…</code></td></tr>`).join("")}</table>
      <div class="note">The co-pilot API’s records. Each one includes the hash of the one before it, so an edit or deletion breaks the chain. The boundary keeps its own chain under the same correlation ID.</div>`
    : `<div class="note">No records for that correlation ID yet.</div>`;
}

let toastTimer;
function toast(msg) {
  let t = document.querySelector(".toast");
  if (!t) { t = document.createElement("div"); t.className = "toast"; document.body.appendChild(t); }
  t.textContent = msg;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.remove(), 3200);
}

// ------------------------------------------------------------------------------ events

document.addEventListener("click", async (e) => {
  const t = e.target.closest("button");
  if (!t) return;
  if (t.dataset.claim) return openClaim(t.dataset.claim);
  if (t.dataset.step) {
    const i = Number(t.dataset.step);
    const ok = await tourSteps()[i].go();
    if (ok !== false) { state.tourDone.add(i); renderTour(); }
    return;
  }
  if (t.dataset.trace) { const a = state.activity[Number(t.dataset.trace)]; return loadAudit(a.cid, state.config.tour.auditor); }
  if (t.dataset.doc) {
    const doc = document.getElementById("doc-" + t.dataset.doc);
    if (!doc) return;
    doc.scrollIntoView({ behavior: "smooth", block: "center" });
    const m = [...doc.querySelectorAll("mark")].find((x) => t.dataset.excerpt.startsWith(x.dataset.cite));
    if (m) { m.classList.add("flash"); setTimeout(() => m.classList.remove("flash"), 1600); }
    return;
  }
  switch (t.id) {
    case "run": return runDecision();
    case "confirm": return adjusterDecision("CONFIRM", state.decision.outcome);
    case "override": {
      const reason = $("ov-reason").value.trim();
      if (!reason) { toast("An override needs a reason."); return; }
      return adjusterDecision("OVERRIDE", $("ov-outcome").value, reason);
    }
    case "replay": return adjusterDecision(state.lastConfirm.action, state.lastConfirm.finalOutcome, state.lastConfirm.reason, true);
    case "queue-reload": return loadQueue();
    case "tab-activity": state.drawer = "activity"; return renderDrawer();
    case "tab-audit": state.drawer = "audit"; return renderDrawer();
    case "audit-latest": return loadAudit(null, state.config.tour.auditor);
    case "auth-button": window.location.href = t.dataset.href; return;
    case "drawer-toggle": {
      const small = document.body.classList.toggle("drawer-min");
      t.textContent = small ? "Show" : "Hide";
      return;
    }
  }
});
$("queue-filter").addEventListener("input", renderQueue);
$("persona").addEventListener("change", (e) => setPersona(e.target.value));

// ------------------------------------------------------------------------------ start

(async function start() {
  const cfg = await call("GET", "/ui/config");
  state.config = cfg.data;
  if (isCognito()) {
    const signedIn = !!state.config.session;
    $("persona").innerHTML = (signedIn ? `<option value="session">${esc(personaLabel("session"))}</option>` : "") + `<option value="none">${signedIn ? "Send no token (shows the 401)" : "Not signed in"}</option>`;
    state.persona = signedIn ? "session" : "none";
    $("persona").value = state.persona;
    $("persona-label").textContent = signedIn ? "Signed in as" : "";
    $("auth-button").hidden = false;
    $("auth-button").textContent = signedIn ? "Sign out" : "Sign in";
    $("auth-button").dataset.href = signedIn ? "/ui/logout" : "/ui/login";
    $("demo-pill").textContent = "Cognito sign-in · synthetic and test data";
    if (!signedIn) {
      $("file").innerHTML = `<div class="signin"><h2>Sign in to ClaimSense</h2><p class="hint">You’ll go to the Cognito sign-in page and come back here. Use the user name and temporary password you were given; you’ll be asked to choose a new password the first time.</p><a class="run signin-btn" href="/ui/login">Sign in</a></div>`;
    }
  } else {
    $("persona").innerHTML = state.config.personas.map((p) => `<option value="${esc(p.user_id)}" title="${esc(p.note)}">${esc(personaLabel(p.user_id))}</option>`).join("") + `<option value="none">No sign-in</option>`;
    state.persona = state.config.tour.adjuster || state.config.personas[0].user_id;
    $("persona").value = state.persona;
  }
  const links = state.config.links;
  $("ops-links").innerHTML = links.dashboard
    ? `Full dashboard and alarm: <a href="${esc(links.dashboard)}" target="_blank" rel="noopener">CloudWatch</a>`
    : `Full dashboard: <a href="${esc(links.grafana)}/d/claimsense-ops" target="_blank" rel="noopener">Grafana</a> · alarm: <a href="${esc(links.prometheus)}/alerts" target="_blank" rel="noopener">Prometheus</a> (need <code>make ops-up</code>)`;
  const cl = await call("GET", "/ui/clauses");
  for (const c of cl.data?.clauses || []) state.clauses[c.clause_id] = c;
  state.activity = [];
  renderTour(); renderDecision(); renderDrawer();
  loadHealth(); loadQueue(); loadOps();
  setInterval(loadHealth, 10000);
})();
