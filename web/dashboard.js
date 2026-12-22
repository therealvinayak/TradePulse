"use strict";

const $ = id => document.getElementById(id);
const names = {
  freeze: "Silent feed", disconnect: "Socket disconnect", delay: "Transport delay",
  malformed: "Malformed ticks", duplicate: "Duplicate events", reorder: "Out-of-order ticks",
  intermittent: "Intermittent feed", failed: "Persistent outage", old_ticks: "Stale replay after reconnect",
  combined: "Price jump + delay", agent_down: "Investigator timeout", healthy: "Healthy control",
  price_jump: "Price jump only", slow_feed: "Slow subscription",
};
const labels = {
  DETECTED: "Detected", RECOVERING: "Recovery started", VERIFYING: "Verifying",
  INVESTIGATING: "Investigating", FALLBACK: "Rules fallback", COOLDOWN: "Cooldown",
  ESCALATED: "Escalated", RESOLVED: "Resolved",
};
const modes = Object.fromEntries(Array.from($("mode").options, option => [option.value, option.text]));
const escapeText = value => String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
const seconds = value => value == null ? "—" : value + " s";
// Saved results from before the source clock check contain only arrival age.
const age = point => point.progress_age ?? point.age ?? 0;

function page(tab, title, meta) {
  for (const button of document.querySelectorAll("nav button")) {
    if (button.id === tab) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  $("title").textContent = title;
  $("meta").textContent = meta;
  $("controls").hidden = tab !== "lab";
}

function chart(trace, summary) {
  const peak = Math.max(10, ...trace.map(age));
  const ceiling = Math.ceil(peak / 5) * 5;
  const x = time => 35 + 555 * time / 60;
  const y = value => 222 - 198 * value / ceiling;
  const line = read => trace.map(p => x(p.t) + "," + y(read(p))).join(" ");
  const label = (a, b, text) => `<text x="${a}" y="${b}" fill="var(--muted)"
    font-size="13" text-anchor="middle">${escapeText(text)}</text>`;

  let grid = "";
  for (let step = 0; step <= 4; step++) {
    const value = ceiling * step / 4;
    grid += `<path d="M35 ${y(value)}H590" stroke="var(--line)"/>` + label(14, y(value) + 4, value);
  }
  for (let time = 0; time <= 60; time += 10) grid += label(x(time), 248, time + "s");

  const markers = trace.map(p => {
    const highlight = p.t === summary.detected || p.t === summary.resolved;
    const fill = p.t === summary.detected ? "var(--amber)" : "var(--mint)";
    const dot = highlight ? `<circle cx="${x(p.t)}" cy="${y(age(p))}" r="5" fill="${fill}"/>` : "";
    return `${dot}<rect x="${x(p.t) - 4.5}" y="15" height="210" width="9" fill="transparent">
      <title>${p.t}s · Age ${age(p)}s · Last arrival ${p.age}s ago · ${escapeText(p.state)}</title></rect>`;
  }).join("");

  const diverged = trace.some(p => age(p) !== p.age);
  const receipt = diverged ? `<polyline points="${line(p => p.age)}" fill="none"
    stroke="var(--violet)" stroke-dasharray="3 4" stroke-width="2.5"/>` : "";
  const legend = "progress_age" in trace[0] ? "Since source time advanced" : "Since last arrival";
  return `<div class="legend">
      <span>${legend}</span>
      ${diverged ? '<span class="receipt">Since last arrival</span>' : ""}
      <span class="limit">Stale at 6 s</span>
    </div>
    <svg class="chart" viewBox="0 0 610 260" role="img" aria-label="Data age over 60 simulated seconds">
      ${grid}
      <path d="M35 ${y(6)}H590" stroke="var(--amber)" stroke-dasharray="5 5" stroke-width="1.5"/>
      <polyline points="${line(age)}" fill="none" stroke="var(--mint)" stroke-width="2.6"/>
      ${receipt}${markers}
    </svg>`;
}

function timeline(events) {
  if (!events.length) return "<p>No infrastructure incident recorded.</p>";
  const items = events.map(event => {
    const warning = ["DETECTED", "ESCALATED", "FALLBACK"].includes(event.state);
    return `<li class="${warning ? "orange" : "green"}">
      <div class="row"><strong>${labels[event.state]}</strong><time>+${event.at}s</time></div>
      <p>${escapeText(event.detail)}</p>
    </li>`;
  });
  return `<ol class="timeline">${items.join("")}</ol>`;
}

function outcome(summary, trace) {
  // Only the lab knows the injected fault. Never use this label to choose an action.
  const control = ["healthy", "price_jump"].includes(summary.scenario);
  if (summary.status === "MONITORING") {
    if (!control) return ["Missed fault", "orange", "The detector missed the injected fault."];
    return ["No incident", "green", "No recovery was needed."];
  }
  if (summary.status === "ESCALATED") {
    const reason = trace.some(p => p.stale_reason === "source_time_stalled")
      ? "Messages arrived with old timestamps." : "The feed stayed silent.";
    return ["Escalated", "orange", reason + " Two attempts failed. Human review is needed."];
  }
  return ["Resolved", "green", "Three consecutive fresh updates confirmed recovery."];
}

function renderRun(result) {
  const { summary: s, trace, events, audit } = result;
  const [status, color, detail] = outcome(s, trace);
  const elapsed = s.resolved == null ? null : s.resolved - s.detected;
  const market = s.market_alert == null ? "" : `Price jump at ${s.market_alert}s. Price alerts cannot trigger recovery. `;
  const metric = (label, value, tone = "") =>
    `<div class="metric"><small>${label}</small><b class="${tone}">${value}</b></div>`;

  page("lab", "Feed reliability", `60 seconds · Seed ${s.seed}`);
  $("scenario").value = s.scenario;
  $("mode").value = s.mode;
  $("content").innerHTML = `
    <div class="metrics">
      ${metric("Outcome", status, color)}
      ${metric("Peak data age", seconds(Math.max(...trace.map(age))))}
      ${metric("Recovery actions", s.actions)}
      ${metric("Alarm to verification", seconds(elapsed))}
    </div>
    <div class="grid">
      <section class="panel">
        <div class="row"><h2>Data age</h2><small>${names[s.scenario]}</small></div>
        ${chart(trace, s)}
        <p class="note">${market}${detail}</p>
      </section>
      <section class="panel">
        <h2>Incident timeline</h2>
        ${timeline(events)}
      </section>
    </div>
    <details class="panel">
      <summary>Run evidence · ${s.invalid} invalid · ${s.late} late · ${s.duplicates} duplicate · ${s.calls} tool calls</summary>
      <pre>${escapeText(JSON.stringify({ summary: s, tools: audit }, null, 2))}</pre>
    </details>`;
}

function renderComparison({ metrics }) {
  const total = metrics.reduce((sum, row) => sum + row.runs, 0);
  page("bench", "Evaluation", total + " simulated trials");
  const rows = metrics.map(row => `<tr>
    <td>${modes[row.mode]}</td><td>${row.detected} / ${row.faults}</td>
    <td>${row.verified}</td><td>${row.escalations}</td>
    <td>${seconds(row.mean_recovery_s?.toFixed(2))}</td>
    <td>${row.actions}</td><td>${row.control_actions}</td>
  </tr>`);
  const note = metrics.some(row => row.mode === "E")
    ? "Compare B and D to isolate the model. Compare D and E to see what a ping check adds."
    : "This saved comparison uses the original three methods.";
  $("content").innerHTML = `<section class="panel">
    <h2>Incident outcomes</h2>
    <div class="table"><table class="numeric">
      <thead><tr><th>Method</th><th>Detected</th><th>Verified</th><th>Escalated</th>
        <th>Mean recovery</th><th>Actions</th><th>Control actions</th></tr></thead>
      <tbody>${rows.join("")}</tbody>
    </table></div>
    <p>${note}</p>
    <p class="note">Mean recovery runs from fault injection to verification for resolved cases only.
      Methods can resolve different faults. The investigator is scripted. Network and model inference time are excluded.</p>
  </section>`;
}

function renderHistory(records) {
  page("history", "Run history", "Latest 20 saved locally");
  if (!records.length) {
    $("content").innerHTML = '<p class="panel">Run a scenario or evaluation to save your first result.</p>';
    return;
  }
  const rows = records.map(record => {
    const s = record.summary;
    const label = s ? names[s.scenario] : "Evaluation";
    const status = s ? outcome(s, [])[0] : "Completed";
    return `<tr><td><button class="link" data-id="${record.id}">${label}</button></td>
      <td>${escapeText(record.created)} UTC</td><td>${s ? s.mode : "Comparison"}</td><td>${status}</td></tr>`;
  });
  $("content").innerHTML = `<section class="panel table"><table>
    <thead><tr><th>Experiment</th><th>Recorded</th><th>Method</th><th>Outcome</th></tr></thead>
    <tbody>${rows.join("")}</tbody></table></section>`;
}

async function api(path, body) {
  const options = body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : {};
  const response = await fetch("/api/" + path, options);
  if (!response.ok) throw Error(`Request failed (${response.status}). Check the local service.`);
  return response.json();
}

async function task(action) {
  const controls = document.querySelectorAll("button,select");
  controls.forEach(control => control.disabled = true);
  $("message").textContent = "Running locally…";
  try {
    await action();
    $("message").textContent = "";
  } catch (error) {
    $("message").textContent = error.message;
  } finally {
    controls.forEach(control => control.disabled = false);
  }
}

let lastRun;
let comparison;
$("controls").onsubmit = event => {
  event.preventDefault();
  task(async () => {
    lastRun = await api("run", { scenario: $("scenario").value, mode: $("mode").value });
    renderRun(lastRun);
  });
};
$("lab").onclick = () => task(async () => {
  lastRun ??= await api("preview");
  renderRun(lastRun);
});
$("bench").onclick = () => task(async () => {
  comparison ??= await api("benchmark", {});
  renderComparison(comparison);
});
$("history").onclick = () => task(async () => renderHistory(await api("history")));
$("content").onclick = event => {
  const id = event.target.dataset.id;
  if (!id) return;
  task(async () => {
    const result = await api("history/" + id);
    if (result.metrics) renderComparison(result);
    else renderRun(result);
  });
};

task(async () => {
  for (const key of await api("scenarios")) $("scenario").add(new Option(names[key], key));
  lastRun = await api("preview");
  renderRun(lastRun);
});
