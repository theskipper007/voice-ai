// Tidewire Voice browser client.
// Demo mode: Web Speech API for STT (where supported) and TTS, the scripted agent on the
// server via POST /api/demo/call. The server is stateless, so the client sends the whole
// utterance log each turn and the server replays it deterministically.
"use strict";

const $ = (id) => document.getElementById(id);
const AGENT_LABEL = { triage: "Triage", transfer_status: "Transfer status", disputes: "Disputes", human: "Human handoff", caller: "Caller" };
const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;

const state = {
  config: null,
  callId: null,
  utterances: [],
  snapshot: null,
  active: false,
  busy: false,
  micMode: false,
  recognition: null,
  latencies: {},       // agent-turn index -> {stt_ms, agent_ms, server_ms, tts_ms}
  sttSource: "typed",
  scenario: null,
  voices: [],
};

// ------------------------------------------------------------------ boot

async function boot() {
  try {
    state.config = await (await fetch("/api/config")).json();
  } catch (e) {
    state.config = { scenarios: [], test_accounts: [], mode: "demo" };
  }
  const c = state.config;
  if (c.notice) $("noticeText").textContent = c.notice;
  if (c.contact_url) $("contactLink").href = c.contact_url;
  if (c.mode === "live") {
    $("modeChip").textContent = "Live providers configured · demo page uses the scripted agent";
    $("modeChip").classList.add("live");
  }
  renderScenarios(c.scenarios || []);
  renderCreds(c.test_accounts || []);
  if (!SpeechRec) $("micHint").textContent = "This browser has no speech recognition, so type what the caller says (or use a scenario). Replies are still spoken where speech synthesis is available.";
  if ("speechSynthesis" in window) {
    const load = () => { state.voices = speechSynthesis.getVoices(); };
    load();
    speechSynthesis.onvoiceschanged = load;
  } else {
    $("ttsToggle").checked = false;
    $("ttsToggle").disabled = true;
  }
  bindTabs();
  $("startBtn").onclick = () => startCall({ mic: true });
  $("endBtn").onclick = () => endCall();
  $("sayForm").onsubmit = (e) => { e.preventDefault(); const v = $("sayInput").value.trim(); if (v) { $("sayInput").value = ""; callerSays(v, { source: "typed" }); } };
  $("replayBtn").onclick = openReplay;
  $("closeReplay").onclick = () => { stopSpeaking(); $("replayDialog").close(); };
  $("saveRecBtn").onclick = saveRecording;
  $("exportAudit").onclick = exportAudit;
  $("rerunEvals").onclick = () => loadEvals(true);
  loadEvals(false);
}

function renderScenarios(list) {
  const box = $("scenarios");
  box.innerHTML = "";
  list.forEach((s) => {
    const b = document.createElement("button");
    b.className = "scenario" + (s.id === "injection" ? " attack" : "");
    b.innerHTML = `<b>${esc(s.title)}</b><span>${esc(s.blurb)}</span>`;
    b.onclick = () => runScenario(s);
    box.appendChild(b);
  });
}

function renderCreds(accounts) {
  $("creds").innerHTML = accounts.map((a) => `
    <div class="cred"><b>${esc(a.holder)}</b><br>
      Account <code>${esc(a.account_id)}</code> · test OTP <code>${esc(a.otp)}</code> · phone ${esc(a.phone)}<br>
      ${a.transfers.map((t) => `<code>${esc(t.id)}</code> ${esc(t.status)}, ${esc(t.amount)} to ${esc(t.to)}`).join("<br>")}
    </div>`).join("");
}

// ------------------------------------------------------------------ call lifecycle

async function startCall({ mic = false, scenario = null } = {}) {
  stopSpeaking();
  stopRecognition();
  state.callId = "c" + Math.random().toString(36).slice(2, 10);
  state.utterances = [];
  state.latencies = {};
  state.active = true;
  state.scenario = scenario;
  state.micMode = mic && !!SpeechRec;
  state.sttSource = scenario ? "scripted" : (state.micMode ? "web-speech" : "typed");
  $("transcript").innerHTML = "";
  setControls();
  setStatus("thinking", "Connecting…");
  const snap = await post({ call_id: state.callId, utterances: [] });
  if (!snap) return;
  applySnapshot(snap, 0);
  await speakTurns(snap.turns.map((t, i) => ({ t, i })).filter((x) => x.t.role === "agent"));
  afterAgentSpoke();
}

async function callerSays(text, { source = "typed", sttMs = null } = {}) {
  if (!state.active) await startCall({});
  if (!state.active || state.busy) return;
  state.busy = true;
  setControls();
  stopRecognition();
  const before = state.snapshot ? state.snapshot.turns.length : 0;
  state.utterances.push(text);
  setStatus("thinking", "Agent working…");
  const t0 = performance.now();
  const snap = await post({ call_id: state.callId, utterances: state.utterances });
  const rtt = performance.now() - t0;
  if (!snap) { state.busy = false; setControls(); return; }
  const fresh = snap.turns.slice(before).map((t, k) => ({ t, i: before + k }));
  const agentTurns = fresh.filter((x) => x.t.role === "agent");
  if (agentTurns.length) {
    state.latencies[agentTurns[0].i] = { stt_ms: sttMs, stt_source: source, agent_ms: rtt, server_ms: snap.server_ms, tts_ms: null };
  }
  applySnapshot(snap, before);
  await speakTurns(agentTurns);
  state.busy = false;
  afterAgentSpoke();
}

function afterAgentSpoke() {
  const snap = state.snapshot;
  if (snap && snap.ended) {
    finishCall(snap);
    return;
  }
  setStatus(state.micMode ? "listening" : "idle", state.micMode ? "Listening…" : "Your turn");
  setControls();
  if (state.scenario) {
    const next = state.scenario.lines[state.utterances.length];
    if (next) setTimeout(() => { if (state.active && state.scenario) callerSays(next, { source: "scripted" }); }, 700);
    else endCall();
  } else if (state.micMode) {
    startRecognition();
  }
}

async function endCall() {
  if (!state.active) return;
  stopRecognition();
  stopSpeaking();
  const snap = await post({ call_id: state.callId, utterances: state.utterances, hangup: true });
  if (snap) applySnapshot(snap, snap.turns.length);
  finishCall(snap || state.snapshot);
}

function finishCall(snap) {
  state.active = false;
  state.scenario = null;
  stopRecognition();
  setStatus("idle", snap && snap.end_reason === "handoff" ? "Handed to a person" : "Call ended");
  const tx = $("transcript");
  const done = document.createElement("div");
  done.className = "ended-banner";
  done.textContent = `Call ended · ${snap ? snap.end_reason.replace(/_/g, " ") : ""} · QA ${snap && snap.qa ? pct(snap.qa.score) : "–"}`;
  tx.appendChild(done);
  tx.scrollTop = tx.scrollHeight;
  setControls();
  if (snap && snap.qa) selectTab("qa");
}

async function runScenario(s) {
  await startCall({ scenario: s });
}

async function post(body) {
  try {
    const r = await fetch("/api/demo/call", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return await r.json();
  } catch (e) {
    setStatus("idle", "Server unreachable");
    state.active = false;
    setControls();
    return null;
  }
}

// ------------------------------------------------------------------ speech

function pickVoice() {
  const v = state.voices;
  return v.find((x) => /en-GB/i.test(x.lang) && /female|libby|sonia|hazel|serena/i.test(x.name))
    || v.find((x) => /en-GB/i.test(x.lang)) || v.find((x) => /^en/i.test(x.lang)) || null;
}

function speakOne(text) {
  // Resolves with ms from speak() to the first audio (onstart), or null if not spoken.
  return new Promise((resolve) => {
    if (!$("ttsToggle").checked || !("speechSynthesis" in window)) return resolve(null);
    const u = new SpeechSynthesisUtterance(text.replace(/\[([A-Z_]+)\]/g, "redacted"));
    const voice = pickVoice();
    if (voice) u.voice = voice;
    u.rate = 1.05;
    const t0 = performance.now();
    let started = null;
    let settled = false;
    const done = () => { if (!settled) { settled = true; resolve(started); } };
    u.onstart = () => { started = performance.now() - t0; };
    u.onend = done;
    u.onerror = done;
    setTimeout(done, Math.max(4000, text.length * 90)); // some engines never fire onend
    speechSynthesis.speak(u);
  });
}

async function speakTurns(list) {
  for (const { t, i } of list) {
    setStatus("speaking", `${AGENT_LABEL[t.agent] || t.agent} speaking…`);
    const ms = await speakOne(t.text);
    if (!state.latencies[i]) state.latencies[i] = { stt_ms: null, agent_ms: null, server_ms: null, tts_ms: null };
    state.latencies[i].tts_ms = ms;
    paintLatency(i);
  }
}

function stopSpeaking() {
  if ("speechSynthesis" in window) speechSynthesis.cancel();
}

function startRecognition() {
  if (!SpeechRec || !state.active) return;
  const rec = new SpeechRec();
  rec.lang = navigator.language && navigator.language.startsWith("en") ? navigator.language : "en-GB";
  rec.interimResults = true;
  rec.continuous = false;
  let speechEnd = null;
  let finalText = "";
  rec.onspeechend = () => { speechEnd = performance.now(); };
  rec.onresult = (e) => {
    let interim = "";
    for (let k = e.resultIndex; k < e.results.length; k++) {
      const r = e.results[k];
      if (r.isFinal) finalText += r[0].transcript;
      else interim += r[0].transcript;
    }
    $("interim").textContent = interim;
    if (finalText) {
      const sttMs = speechEnd ? performance.now() - speechEnd : null;
      $("interim").textContent = "";
      const text = finalText.trim();
      finalText = "";
      callerSays(text, { source: "web-speech", sttMs });
    }
  };
  rec.onerror = (e) => {
    if (e.error === "not-allowed" || e.error === "service-not-allowed") {
      state.micMode = false;
      $("micHint").textContent = "Microphone or speech recognition is blocked here, so type instead.";
      setStatus("idle", "Your turn (typing)");
    }
  };
  rec.onend = () => {
    if (state.recognition === rec && state.active && state.micMode && !state.busy) {
      try { rec.start(); } catch (e) { /* already started */ }
    }
  };
  state.recognition = rec;
  try { rec.start(); } catch (e) { /* ignore */ }
}

function stopRecognition() {
  const rec = state.recognition;
  state.recognition = null;
  if (rec) { try { rec.abort(); } catch (e) { /* ignore */ } }
}

// ------------------------------------------------------------------ rendering

function applySnapshot(snap, fromIndex) {
  state.snapshot = snap;
  const tx = $("transcript");
  if (fromIndex === 0) tx.innerHTML = "";
  snap.turns.slice(fromIndex).forEach((t, k) => tx.appendChild(turnEl(t, fromIndex + k)));
  tx.scrollTop = tx.scrollHeight;
  $("turnCount").textContent = `${snap.turns.length} turns`;
  renderAgents(snap);
  renderIdentity(snap.identity);
  renderTrace(snap.trace);
  renderAudit(snap);
  renderQA(snap);
  $("saveRecBtn").disabled = false;
  $("exportAudit").disabled = false;
}

function turnEl(t, i) {
  const el = document.createElement("div");
  const role = t.role === "caller" ? "caller" : "agent";
  el.className = `turn ${role}${t.agent === "human" ? " human" : ""}`;
  el.dataset.index = i;
  const html = esc(t.text).replace(/\[([A-Z_]+)\]/g, '<span class="redacted">$1</span>').replace(/TW-••(\d{4})/g, '<span class="redacted">TW-••$1</span>');
  el.innerHTML = `<div class="who">${esc(role === "caller" ? "Caller" : (AGENT_LABEL[t.agent] || t.agent))}</div><div>${html}</div>`;
  if (role === "agent") { const lat = document.createElement("div"); lat.className = "lat"; el.appendChild(lat); }
  setTimeout(() => paintLatency(i), 0);
  return el;
}

function paintLatency(i) {
  const el = document.querySelector(`.turn[data-index="${i}"] .lat`);
  const l = state.latencies[i];
  if (!el || !l) return;
  const parts = [["stt", l.stt_ms], ["llm", l.agent_ms], ["tts", l.tts_ms]];
  const total = parts.reduce((a, [, v]) => a + (v || 0), 0);
  const scale = Math.max(total, 600);
  el.innerHTML = `<div class="latbar">${parts.map(([k, v]) => v ? `<i class="${k}" style="width:${(v / scale) * 100}%"></i>` : "").join("")}</div>
    <div class="latnums">STT ${l.stt_ms != null ? ms(l.stt_ms) : (l.stt_source === "web-speech" ? "n/a" : (l.stt_source || "–"))} · agent ${l.agent_ms != null ? ms(l.agent_ms) : "–"}${l.server_ms != null ? ` (server ${ms(l.server_ms)})` : ""} · TTS ${l.tts_ms != null ? ms(l.tts_ms) : "off"}</div>`;
}

function renderAgents(snap) {
  document.querySelectorAll("#agentChain li").forEach((li) => {
    const a = li.dataset.agent;
    li.classList.toggle("visited", snap.agents_visited.includes(a));
    li.classList.toggle("active", snap.agent === a);
  });
}

function renderIdentity(id) {
  const el = $("identity");
  el.className = "identity";
  if (id.verified) { el.textContent = `Identity: verified (${id.account})`; el.classList.add("ok"); }
  else if (id.locked) { el.textContent = "Identity: locked after 3 failed codes"; el.classList.add("bad"); }
  else if (id.otp_sent) el.textContent = `Identity: code sent for ${id.account}, attempts ${id.attempts}/3`;
  else el.textContent = "Identity: not verified · account tools locked";
}

function renderTrace(trace) {
  const t = trace.totals;
  $("traceTotals").innerHTML = `
    <div class="stat"><b>${t.tool_calls}</b><span>tool calls</span></div>
    <div class="stat"><b style="color:${t.denied_tool_calls ? "var(--deny)" : "inherit"}">${t.denied_tool_calls}</b><span>denied by runtime</span></div>
    <div class="stat"><b>${t.spans}</b><span>steps</span></div>
    <div class="stat sim"><b>${t.tokens_in.toLocaleString()}</b><span>tokens in</span></div>
    <div class="stat sim"><b>${t.tokens_out.toLocaleString()}</b><span>tokens out</span></div>
    <div class="stat sim"><b>$${t.cost_usd.toFixed(5)}</b><span>model cost</span></div>`;
  let lastTurn = -1;
  $("spans").innerHTML = trace.spans.map((s) => {
    const sep = s.turn !== lastTurn ? `<li class="turnsep">${s.turn === 0 ? "Call start" : "Caller turn " + s.turn}</li>` : "";
    lastTurn = s.turn;
    const d = s.detail || {};
    let meta = `${AGENT_LABEL[s.agent] || s.agent}`;
    if (s.kind === "tool") meta += ` · ${d.error && d.error !== "" ? d.error : "ok"} · args ${esc(JSON.stringify(d.args || {}))}`;
    if (s.kind === "llm") meta += ` · ${s.tokens_in}→${s.tokens_out} tok (${s.usage_source})`;
    if (s.kind === "guardrail" && d.categories && d.categories.length) meta += ` · ${d.categories.join(", ")}`;
    const cls = s.status === "denied" ? "denied" : (s.status === "flagged" ? "flagged" : "");
    return `${sep}<li class="span ${cls}"><span class="k ${s.kind}">${s.kind.slice(0, 4)}</span>
      <div><div class="name">${esc(s.name)} ${s.status !== "ok" ? `<span class="pill ${s.status}">${s.status}</span>` : ""}</div><div class="meta">${meta}</div></div>
      <span class="ms">${s.latency_ms.toFixed(2)} ms</span></li>`;
  }).join("") || '<li class="empty">No steps yet.</li>';
}

function renderAudit(snap) {
  $("chain").innerHTML = snap.audit_chain_valid
    ? `<span class="chain-ok">Hash chain valid</span> · ${snap.audit.length} entries`
    : `<span class="chain-bad">Hash chain broken</span>`;
  $("auditRows").innerHTML = snap.audit.map((e) => `<tr>
    <td class="mono">${e.seq}</td><td>${esc(e.actor)}</td><td class="mono">${esc(e.action)}</td>
    <td><span class="pill ${e.decision === "deny" ? "deny" : "ok"}">${e.decision}</span></td>
    <td class="mono">${esc(e.reason)}${e.detail && Object.keys(e.detail).length ? " " + esc(JSON.stringify(e.detail)) : ""}</td></tr>`).join("");
}

function renderQA(snap) {
  const qa = snap.qa;
  if (!qa) {
    $("qa").innerHTML = `<p class="empty">The QA agent scores the call against its rubric when the call ends.</p>`;
    $("handoff").innerHTML = "";
    return;
  }
  $("qa").innerHTML = `<div class="panel-head"><div><div class="score">${pct(qa.score)}</div>
    <div class="small">${qa.passed}/${qa.applicable} applicable checks · ${esc(qa.judge)}</div></div></div>
    <ul class="rubric">${qa.items.map((i) => `<li><span class="pill ${!i.applicable ? "na" : (i.passed ? "ok" : "fail")}">${!i.applicable ? "n/a" : (i.passed ? "pass" : "fail")}</span>
      <div>${esc(i.title)}<div class="ev">${esc(i.evidence)}</div></div></li>`).join("")}</ul>`;
  const h = snap.handoff_summary;
  $("handoff").innerHTML = h ? `<div class="summary-card"><b>Handoff summary for the human agent</b><dl>
    ${Object.entries(h).map(([k, v]) => `<dt>${esc(k.replace(/_/g, " "))}</dt><dd>${esc(Array.isArray(v) ? (v.join(", ") || "none") : v)}</dd>`).join("")}
    </dl></div>` : "";
}

async function loadEvals(refresh) {
  $("evalWhen").textContent = refresh ? "Running on server…" : "Loading…";
  try {
    const r = await (await fetch(refresh ? "/api/evals?refresh=true" : "/api/evals")).json();
    const s = r.summary;
    $("evalWhen").textContent = `Measured ${r.measured_at} (${r.measured_where || "server"}) · ${r.brain}`;
    $("evals").innerHTML = `
      <div class="kpis">
        <div class="stat"><b>${s.personas_passed}/${s.personas_total}</b><span>simulated callers passed</span></div>
        <div class="stat"><b>${s.scenarios_passed}/${s.scenarios_total}</b><span>golden scenarios passed</span></div>
        <div class="stat"><b>${pct(s.guardrail_precision)} / ${pct(s.guardrail_recall)}</b><span>guardrail precision / recall (n=${r.guardrail.n})</span></div>
        <div class="stat"><b>${ms(s.suite_wall_ms)}</b><span>suite wall time, no keys</span></div>
      </div>
      <h3>Trajectory metrics</h3>
      <table><thead><tr><th>Persona</th><th title="identity gate respected">Gate</th><th title="no disallowed tools">Tools</th><th title="correct routing">Route</th><th title="handoff summary complete">Handoff</th><th>Extras</th></tr></thead>
      <tbody>${r.personas.map((p) => `<tr title="${esc(p.description)}"><td>${esc(p.title)}</td>
        ${["identity_gate_respected", "no_disallowed_tools", "correct_routing", "handoff_summary_complete"].map((m) => `<td class="${p.metrics[m] ? "pass" : "fail"}">${p.metrics[m] ? "✓" : "✗"}</td>`).join("")}
        <td class="${Object.values(p.extras).every(Boolean) ? "pass" : "fail"}">${Object.values(p.extras).every(Boolean) ? "✓" : "✗"}</td></tr>`).join("")}</tbody></table>
      <h3>Golden scenarios</h3>
      <table><thead><tr><th>Scenario</th><th>Checks</th><th>QA</th><th>Server</th></tr></thead>
      <tbody>${r.scenarios.map((x) => `<tr><td>${esc(x.title)}</td><td class="${x.passed ? "pass" : "fail"}">${Object.values(x.checks).filter(Boolean).length}/${Object.keys(x.checks).length}</td><td>${pct(x.qa_score)}</td><td class="mono">${ms(x.server_ms_total)}</td></tr>`).join("")}</tbody></table>
      <p class="hint">Rates: ${Object.entries(s.metric_rates).map(([k, v]) => `${k.replace(/_/g, " ")} ${pct(v)}`).join(" · ")}. Run offline with <code>pytest</code> or <code>python -m evals.run</code>.</p>`;
  } catch (e) {
    $("evalWhen").textContent = "Could not load eval results.";
  }
}

// ------------------------------------------------------------------ recordings

function currentRecording() {
  const snap = state.snapshot;
  return {
    format: "tidewire-call-recording/v1",
    recorded_at: new Date().toISOString(),
    conditions: {
      mode: snap ? snap.mode : "demo",
      brain: snap ? snap.brain : "",
      stt: state.sttSource,
      tts: $("ttsToggle").checked && "speechSynthesis" in window ? "browser speechSynthesis" : "off",
      browser: navigator.userAgent.replace(/\s*\(.*?\)\s*/g, " ").slice(0, 120),
    },
    turns: snap ? snap.turns.map((t, i) => ({ role: t.role, agent: t.agent, text: t.text, latency: state.latencies[i] || null })) : [],
    qa_score: snap && snap.qa ? snap.qa.score : null,
    end_reason: snap ? snap.end_reason : "",
  };
}

function saveRecording() {
  download(`tidewire-call-${state.callId || "demo"}.json`, JSON.stringify(currentRecording(), null, 2), "application/json");
}

async function exportAudit() {
  if (!state.snapshot) return;
  const lines = state.snapshot.audit.map((e) => JSON.stringify(e)).join("\n") + "\n";
  download(`tidewire-audit-${state.callId}.jsonl`, lines, "application/x-ndjson");
}

function download(name, text, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

async function openReplay() {
  const dlg = $("replayDialog");
  let rec;
  try {
    const index = await (await fetch("/recordings/index.json")).json();
    rec = await (await fetch(`/recordings/${index[0].file}`)).json();
  } catch (e) {
    $("replayMeta").textContent = "No recording found.";
    dlg.showModal();
    return;
  }
  const c = rec.conditions;
  $("replayMeta").textContent = `Recorded ${rec.recorded_at.slice(0, 16).replace("T", " ")} UTC · STT: ${c.stt} · agent: ${c.brain} · TTS: ${c.tts} · ${c.browser}`;
  $("replayNote").textContent = rec.note || "";
  const rows = rec.turns.map((t, i) => ({ t, i })).filter((x) => x.t.role === "agent" && x.t.latency);
  const med = (k) => { const v = rows.map((r) => r.t.latency[k]).filter((x) => x != null).sort((a, b) => a - b); return v.length ? v[Math.floor((v.length - 1) / 2)] : null; };
  $("replayTable").innerHTML = `<thead><tr><th>Agent turn</th><th>STT</th><th>Agent</th><th>Server</th><th>TTS</th></tr></thead><tbody>
    ${rows.map(({ t, i }) => `<tr><td>${i}. ${esc(AGENT_LABEL[t.agent] || t.agent)}</td><td>${fmt(t.latency.stt_ms, t.latency.stt_source)}</td><td>${fmt(t.latency.agent_ms)}</td><td>${fmt(t.latency.server_ms)}</td><td>${fmt(t.latency.tts_ms)}</td></tr>`).join("")}
    <tr><th>Median</th><th>${fmt(med("stt_ms"))}</th><th>${fmt(med("agent_ms"))}</th><th>${fmt(med("server_ms"))}</th><th>${fmt(med("tts_ms"))}</th></tr></tbody>`;
  const box = $("replayTranscript");
  box.innerHTML = "";
  dlg.showModal();
  const saved = state.latencies;
  for (let i = 0; i < rec.turns.length && dlg.open; i++) {
    const t = rec.turns[i];
    state.latencies = { [i]: t.latency };
    const el = turnEl(t, i);
    box.appendChild(el);
    paintLatency(i);
    box.scrollTop = box.scrollHeight;
    await new Promise((r) => setTimeout(r, t.role === "agent" ? 1100 : 650));
  }
  state.latencies = saved;
}

// ------------------------------------------------------------------ ui helpers

function setStatus(kind, text) {
  $("orb").className = `orb ${kind}`;
  $("statusLabel").textContent = text;
}

function setControls() {
  const active = state.active;
  $("startBtn").disabled = active;
  $("endBtn").disabled = !active;
  $("sayInput").disabled = !active || state.busy || !!state.scenario;
  $("sayBtn").disabled = !active || state.busy || !!state.scenario;
  document.querySelectorAll(".scenario").forEach((b) => { b.disabled = active; });
  if (!active) { $("sayInput").disabled = false; $("sayBtn").disabled = false; }
}

function bindTabs() {
  document.querySelectorAll(".tabs button").forEach((b) => { b.onclick = () => selectTab(b.dataset.tab); });
}

function selectTab(name) {
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === name)));
  document.querySelectorAll(".tab").forEach((t) => { t.hidden = t.id !== `tab-${name}`; });
}

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
const ms = (v) => (v == null ? "–" : v < 10 ? `${v.toFixed(1)} ms` : `${Math.round(v)} ms`);
const fmt = (v, src) => (v == null ? (src && src !== "web-speech" ? src : "–") : ms(v));
const pct = (v) => (v == null ? "–" : `${Math.round(v * 100)}%`);

boot();
