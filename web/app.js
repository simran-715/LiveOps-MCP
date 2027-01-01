const state = {
  view: "command",
  overview: null,
  services: [],
  incidents: [],
  changes: [],
  selectedServiceId: null,
  selectedIncidentId: null,
};

const TITLES = {
  command: ["Command center", "Live status across monitored public Statuspage v2 feeds."],
  services: ["Services", "Filter components by platform and status."],
  incidents: ["Incidents & tickets", "Recent and unresolved public incidents with update threads."],
  changes: ["Changes", "Scheduled and recently completed maintenance windows."],
  ask: ["Ask", "Natural-language operations queries via MCP host and Groq."],
};

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function statusPill(status) {
  const s = String(status || "UNKNOWN").toUpperCase();
  const cls =
    s === "HEALTHY"
      ? "pill-healthy"
      : s === "DEGRADED"
      ? "pill-degraded"
      : s === "UNHEALTHY"
      ? "pill-unhealthy"
      : s === "MAINTENANCE" || s === "SCHEDULED" || s === "IN_PROGRESS"
      ? "pill-maintenance"
      : "pill-muted";
  return `<span class="pill ${cls}">${esc(s)}</span>`;
}

function fmtTime(iso) {
  if (!iso) return "—";
  return String(iso).replace("T", " ").replace("Z", " UTC");
}

function setView(view) {
  state.view = view;
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === view);
  });
  document.querySelectorAll(".view").forEach((sec) => {
    sec.classList.toggle("active", sec.id === `view-${view}`);
  });
  const [title, sub] = TITLES[view] || TITLES.command;
  document.getElementById("view-title").textContent = title;
  document.getElementById("view-subtitle").textContent = sub;
}

async function fetchJson(url, options) {
  const res = await fetch(url, options);
  const data = await res.json();
  return { ok: res.ok, status: res.status, data };
}

async function loadAll(force = false) {
  const suffix = force ? "?refresh=true" : "";
  const [ov, svc, inc, chg] = await Promise.all([
    fetchJson(`/api/overview${suffix}`),
    fetchJson("/api/services"),
    fetchJson("/api/incidents"),
    fetchJson("/api/changes"),
  ]);

  if (ov.ok) state.overview = ov.data;
  if (svc.ok) state.services = svc.data.services || [];
  if (inc.ok) state.incidents = inc.data.incidents || [];
  if (chg.ok) state.changes = chg.data.changes || [];

  renderMeta();
  renderOverview();
  populatePlatformFilter();
  renderServices();
  renderIncidents();
  renderChanges();
}

function renderMeta() {
  const ov = state.overview;
  if (!ov) return;
  const meta = ov.meta || {};
  document.getElementById("last-refresh").textContent = fmtTime(meta.fetched_at);
  document.getElementById("sources-summary").textContent = `${meta.sources_ok ?? 0}/${(meta.sources || []).length} ok`;
  document.getElementById("cache-badge").textContent = `cache ${meta.cache_age_seconds ?? 0}s${meta.stale ? " (stale)" : ""}`;
  document.getElementById("groq-badge").textContent = ov.groq_configured ? "Groq ready" : "Groq unset";

  const banner = document.getElementById("banner");
  const failures = (meta.failures || []).filter((f) => !f.partial);
  if (failures.length) {
    banner.textContent = `Some status pages failed and were skipped: ${failures.map((f) => f.name).join(", ")}.`;
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }

  const notice = document.getElementById("ask-key-notice");
  if (!ov.groq_configured) {
    notice.textContent = ov.groq_help || "GROQ_API_KEY is required for natural-language questions. The live board does not need it.";
    notice.classList.remove("hidden");
  } else {
    notice.classList.add("hidden");
  }
}

function renderOverview() {
  const ov = state.overview;
  if (!ov) return;
  const s = ov.summary;
  const counts = s.status_counts || {};

  document.getElementById("stats-grid").innerHTML = `
    <div class="stat-card"><div class="stat-label">Monitored components</div><div class="stat-value">${s.total_services}</div></div>
    <div class="stat-card"><div class="stat-label">Degraded / Unhealthy</div><div class="stat-value accent">${(counts.DEGRADED || 0) + (counts.UNHEALTHY || 0)}</div></div>
    <div class="stat-card"><div class="stat-label">Active incidents</div><div class="stat-value">${s.active_incidents}</div></div>
    <div class="stat-card"><div class="stat-label">Upcoming maintenance</div><div class="stat-value">${s.upcoming_maintenance}</div></div>
  `;

  const total = Math.max(1, s.total_services);
  const segs = [
    ["HEALTHY", counts.HEALTHY || 0, "var(--ok)"],
    ["DEGRADED", counts.DEGRADED || 0, "var(--warn)"],
    ["UNHEALTHY", counts.UNHEALTHY || 0, "var(--bad)"],
    ["MAINTENANCE", counts.MAINTENANCE || 0, "var(--maint)"],
    ["UNKNOWN", counts.UNKNOWN || 0, "var(--unknown)"],
  ];
  document.getElementById("status-mix-label").textContent = `${s.total_services} total`;
  document.getElementById("mix-bar").innerHTML = segs
    .filter(([, n]) => n > 0)
    .map(([, n, color]) => `<div class="mix-seg" style="width:${(n / total) * 100}%;background:${color}"></div>`)
    .join("");
  document.getElementById("mix-legend").innerHTML = segs
    .map(([label, n, color]) => `<span><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${color};margin-right:6px"></span>${label}: ${n}</span>`)
    .join("");

  const incEl = document.getElementById("overview-incidents");
  if (!ov.active_incidents.length) {
    incEl.innerHTML = `<div class="empty-state">No active public incidents reported right now.</div>`;
  } else {
    incEl.innerHTML = ov.active_incidents
      .map(
        (i) => `
      <div class="row-card" data-open-incident="${esc(i.incident_id)}">
        <div class="row-top">
          <div class="row-title">${esc(i.title)}</div>
          ${statusPill(i.impact)}
        </div>
        <div class="row-meta">
          <span class="mono">${esc(i.incident_id)}</span>
          <span>${esc(i.platform)}</span>
          <span>${esc(i.status)}</span>
        </div>
      </div>`
      )
      .join("");
  }

  const chgEl = document.getElementById("overview-changes");
  if (!ov.upcoming_changes.length) {
    chgEl.innerHTML = `<div class="empty-state">No scheduled maintenance windows right now.</div>`;
  } else {
    chgEl.innerHTML = ov.upcoming_changes
      .map(
        (c) => `
      <div class="row-card">
        <div class="row-top">
          <div class="row-title">${esc(c.summary)}</div>
          ${statusPill(c.status)}
        </div>
        <div class="row-meta">
          <span class="mono">${esc(c.change_id)}</span>
          <span>${esc(c.platform)}</span>
          <span>${fmtTime(c.scheduled_for)}</span>
        </div>
      </div>`
      )
      .join("");
  }

  const srcEl = document.getElementById("sources-grid");
  srcEl.innerHTML = (ov.platforms || [])
    .map(
      (p) => `
    <div class="source-card">
      <div class="row-top">
        <strong>${esc(p.name)}</strong>
        ${statusPill(p.status)}
      </div>
      <div class="row-meta">
        <span>${p.components} components</span>
        <span>${p.healthy} healthy</span>
      </div>
      <a href="${esc(p.base_url)}" target="_blank" rel="noreferrer">${esc(p.base_url)}</a>
    </div>`
    )
    .join("");
}

function populatePlatformFilter() {
  const select = document.getElementById("filter-platform");
  const current = select.value;
  const platforms = [...new Set(state.services.map((s) => s.platform))].sort();
  select.innerHTML = `<option value="all">All platforms</option>` +
    platforms.map((p) => `<option value="${esc(p)}">${esc(p)}</option>`).join("");
  if (platforms.includes(current)) select.value = current;
}

function renderServices() {
  const platform = document.getElementById("filter-platform").value;
  const status = document.getElementById("filter-status").value;
  const rows = state.services.filter((s) => {
    if (platform !== "all" && s.platform !== platform) return false;
    if (status !== "all" && s.status !== status) return false;
    return true;
  });
  document.getElementById("services-count").textContent = `${rows.length} components`;
  const grid = document.getElementById("services-grid");
  if (!rows.length) {
    grid.innerHTML = `<div class="empty-state">No components match the current filters.</div>`;
    return;
  }
  grid.innerHTML = rows
    .map(
      (s) => `
    <div class="row-card ${s.service_id === state.selectedServiceId ? "selected" : ""}" data-service-id="${esc(s.service_id)}">
      <div class="row-top">
        <div class="row-title">${esc(s.component_name)}</div>
        ${statusPill(s.status)}
      </div>
      <div class="row-meta">
        <span>${esc(s.platform)}</span>
        <span class="mono">${esc(s.service_id)}</span>
      </div>
    </div>`
    )
    .join("");
}

function renderServiceDetail(serviceId) {
  state.selectedServiceId = serviceId;
  const svc = state.services.find((s) => s.service_id === serviceId);
  const pane = document.getElementById("service-detail");
  if (!svc) {
    pane.innerHTML = `<div class="empty-state">Select a component to inspect its status details.</div>`;
    return;
  }
  pane.innerHTML = `
    <div class="row-top">
      <strong>${esc(svc.service_name)}</strong>
      ${statusPill(svc.status)}
    </div>
    <div class="row-meta" style="margin-top:8px">
      <span class="mono">${esc(svc.service_id)}</span>
      <span>Raw: ${esc(svc.status_raw)}</span>
    </div>
    <p class="small muted" style="margin-top:10px">${esc(svc.description || "No component description published.")}</p>
    <div class="row-meta">
      <span>Updated: ${fmtTime(svc.updated_at)}</span>
    </div>
    <p class="small" style="margin-top:10px"><a href="${esc(svc.source_url)}" target="_blank" rel="noreferrer" style="color:var(--accent)">Open source status page ↗</a></p>
  `;
  renderServices();
}

function renderIncidents() {
  const activeOnly = document.getElementById("incidents-active-only").checked;
  const rows = activeOnly ? state.incidents.filter((i) => i.active) : state.incidents;
  document.getElementById("incidents-count").textContent = `${rows.length} incidents`;
  const list = document.getElementById("incidents-list");
  if (!rows.length) {
    list.innerHTML = `<div class="empty-state">No incidents match the current filter.</div>`;
    return;
  }
  list.innerHTML = rows
    .map(
      (i) => `
    <div class="row-card ${i.incident_id === state.selectedIncidentId ? "selected" : ""}" data-incident-id="${esc(i.incident_id)}">
      <div class="row-top">
        <div class="row-title">${esc(i.title)}</div>
        ${statusPill(i.active ? "DEGRADED" : "HEALTHY")}
      </div>
      <div class="row-meta">
        <span class="mono">${esc(i.incident_id)}</span>
        <span>${esc(i.platform)}</span>
        <span>impact: ${esc(i.impact)}</span>
        <span>${esc(i.status)}</span>
      </div>
    </div>`
    )
    .join("");
}

function renderIncidentDetail(incidentId) {
  state.selectedIncidentId = incidentId;
  const inc = state.incidents.find((i) => i.incident_id === incidentId);
  const pane = document.getElementById("incident-detail");
  if (!inc) {
    pane.innerHTML = `<div class="empty-state">Select an incident to view its public update thread.</div>`;
    return;
  }
  const updates = (inc.updates || [])
    .map(
      (u) => `
    <div class="update-item">
      <div class="row-meta"><strong style="color:var(--text)">${esc(u.status || "update")}</strong><span>${fmtTime(u.created_at)}</span></div>
      <div class="small" style="margin-top:4px">${esc(u.body)}</div>
    </div>`
    )
    .join("");
  pane.innerHTML = `
    <div class="row-top">
      <strong>${esc(inc.title)}</strong>
      ${statusPill(inc.impact)}
    </div>
    <div class="row-meta" style="margin-top:8px">
      <span class="mono">${esc(inc.incident_id)}</span>
      <span>${esc(inc.platform)}</span>
      <span>${esc(inc.status)}</span>
    </div>
    <div style="margin-top:12px">
      <div class="meta-label">Public update thread</div>
      ${updates || `<div class="empty-state">No public updates published.</div>`}
    </div>
  `;
  renderIncidents();
}

function renderChanges() {
  document.getElementById("changes-count").textContent = `${state.changes.length} windows`;
  const el = document.getElementById("changes-timeline");
  if (!state.changes.length) {
    el.innerHTML = `<div class="empty-state">No scheduled or recent maintenance windows published.</div>`;
    return;
  }
  el.innerHTML = state.changes
    .map(
      (c) => `
    <div class="timeline-item">
      <div class="row-top">
        <strong>${esc(c.summary)}</strong>
        ${statusPill(c.status)}
      </div>
      <div class="row-meta">
        <span class="mono">${esc(c.change_id)}</span>
        <span>${esc(c.service_name)}</span>
        <span>impact: ${esc(c.impact)}</span>
        <span>start: ${fmtTime(c.scheduled_for)}</span>
      </div>
      ${c.latest_update ? `<div class="small muted" style="margin-top:6px">${esc(c.latest_update)}</div>` : ""}
    </div>`
    )
    .join("");
}

function renderAskResult(payload) {
  const el = document.getElementById("ask-result");
  el.classList.remove("hidden");
  if (!payload.ok) {
    const err = payload.error || {};
    el.innerHTML = `
      <div class="panel">
        <div class="panel-header"><h2>Ask unavailable</h2><span class="mono muted">${esc(err.code || "error")}</span></div>
        <div class="notice">${esc(err.message || "Unable to complete the query.")}</div>
      </div>
    `;
    return;
  }
  el.innerHTML = `
    <div class="panel">
      <div class="panel-header"><h2>Operations summary</h2><span class="mono muted">ok</span></div>
      <p>${esc(payload.operations_summary || "No summary returned.")}</p>
      <div class="row-meta">
        <span>Servers: ${esc((payload.servers_used || []).join(", ") || "none")}</span>
        <span>Tools: ${esc((payload.tools_used || []).join(", ") || "none")}</span>
      </div>
      <h3 class="meta-label" style="margin-top:14px">Possible change correlation</h3>
      <p class="small">${esc(payload.possible_change_correlation || "None identified.")}</p>
      <h3 class="meta-label" style="margin-top:14px">Recommended next actions</h3>
      <ul class="small">${(payload.recommended_next_actions || []).map((a) => `<li>${esc(a)}</li>`).join("") || "<li>None</li>"}</ul>
      <h3 class="meta-label" style="margin-top:14px">Evidence</h3>
      <pre class="mono">${esc(JSON.stringify(payload.evidence || {}, null, 2))}</pre>
    </div>
  `;
}

document.addEventListener("click", (e) => {
  const nav = e.target.closest(".nav-item");
  if (nav) setView(nav.dataset.view);

  const jump = e.target.closest("[data-jump]");
  if (jump) setView(jump.dataset.jump);

  const svc = e.target.closest("[data-service-id]");
  if (svc) renderServiceDetail(svc.dataset.serviceId);

  const inc = e.target.closest("[data-incident-id]");
  if (inc) renderIncidentDetail(inc.dataset.incidentId);

  const openInc = e.target.closest("[data-open-incident]");
  if (openInc) {
    setView("incidents");
    renderIncidentDetail(openInc.dataset.openIncident);
  }
});

document.getElementById("filter-platform").addEventListener("change", renderServices);
document.getElementById("filter-status").addEventListener("change", renderServices);
document.getElementById("incidents-active-only").addEventListener("change", renderIncidents);
document.getElementById("refresh-btn").addEventListener("click", () => loadAll(true));

document.getElementById("ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = document.getElementById("ask-input");
  const btn = document.getElementById("ask-submit");
  btn.disabled = true;
  btn.textContent = "Running…";
  try {
    const { data } = await fetchJson("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: input.value }),
    });
    renderAskResult(data);
  } catch (err) {
    renderAskResult({
      ok: false,
      error: { code: "network_error", message: String(err) },
    });
  } finally {
    btn.disabled = false;
    btn.textContent = "Run query";
  }
});

loadAll();
setInterval(() => loadAll(false), 60000);
