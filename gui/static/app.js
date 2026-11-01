/* Frontend Controller for macOS Blueprint Setup & Maintenance GUI */

let appState = {
  status: null,
  catalog: null,
  storage: null,
};

function showToast(msg) {
  const el = document.getElementById("toast-banner");
  el.textContent = msg;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 4500);
}

// Tab switching
document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    const tab = btn.getAttribute("data-tab");
    document.getElementById(`tab-${tab}`).classList.add("active");
    if (tab === "logs") loadLogsTab();
  });
});

async function apiGet(path) {
  const res = await fetch(path);
  return res.json();
}

async function apiPost(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  return res.json();
}

async function refreshAll() {
  const [status, catalog, storage] = await Promise.all([
    apiGet("/api/status"),
    apiGet("/api/catalog"),
    apiGet("/api/storage"),
  ]);
  appState.status = status;
  appState.catalog = catalog;
  appState.storage = storage;

  renderOverview();
  renderCoreBlueprint();
  renderOptionalCatalog();
  renderStorageTab();
  renderAutomationTab();
}

function renderOverview() {
  const st = appState.status;
  if (!st) return;

  const lr = st.last_run || {};
  const badgeEl = document.getElementById("kpi-last-run-badge");
  const metaEl = document.getElementById("kpi-last-run-meta");
  const sideRun = document.getElementById("sidebar-lastrun-pill");

  if (lr.status === "running") {
    badgeEl.textContent = "🔄 RUNNING";
    sideRun.textContent = "Last Run: RUNNING";
    sideRun.className = "pill pill-info";
  } else if (lr.success === true) {
    badgeEl.textContent = "✅ SUCCESS";
    sideRun.textContent = "Last Run: SUCCESS";
    sideRun.className = "pill pill-success";
  } else if (lr.success === false) {
    badgeEl.textContent = "❌ FAILED";
    sideRun.textContent = "Last Run: FAILED";
    sideRun.className = "pill pill-danger";
  } else {
    badgeEl.textContent = "⚪ NEVER RUN";
    sideRun.textContent = "Last Run: NEVER";
    sideRun.className = "pill pill-neutral";
  }
  metaEl.textContent = lr.playbook
    ? `${lr.playbook} • ${lr.duration_seconds || 0}s • ${lr.completed_at || lr.started_at || ""}`
    : "No playbook runs recorded yet";

  // Channel
  const ch = st.channel || {};
  document.getElementById("kpi-channel-value").textContent = (ch.active_channel || "stable").toUpperCase();
  document.getElementById("kpi-channel-tag").textContent = `Target Tag: ${ch.target_tag || "N/A"} (${ch.git?.commit || ""})`;
  document.getElementById("sidebar-channel-pill").textContent = `Channel: ${(ch.active_channel || "stable").toUpperCase()} (${ch.target_tag || ""})`;

  // Installed summary
  const cs = st.catalog_summary || {};
  document.getElementById("kpi-installed-value").textContent = `${cs.core_installed || 0} / ${cs.core_total || 0} Core`;
  document.getElementById("kpi-optional-meta").textContent = `Optional: ${cs.optional_installed || 0} installed (${cs.optional_enabled || 0} enabled)`;

  // Brew auto-update
  const br = st.brew_autoupdate || {};
  document.getElementById("kpi-brew-value").textContent = br.enabled ? "✅ ENABLED" : "⚪ DISABLED";
  document.getElementById("kpi-brew-meta").textContent = `Greedy Casks: ${br.greedy_casks ? "ON" : "OFF"} • Interval: ${Math.round((br.interval_seconds || 86400) / 3600)}h`;

  // Disk
  const dk = st.disk || {};
  document.getElementById("disk-summary-text").textContent = `${dk.used} used / ${dk.free} free of ${dk.total} (${dk.percent_used}%)`;
  document.getElementById("disk-progress-bar").style.width = `${dk.percent_used || 0}%`;
}

function renderCoreBlueprint() {
  const cat = appState.catalog;
  if (!cat) return;

  const grid = document.getElementById("core-blueprint-grid");
  grid.innerHTML = (cat.core || [])
    .map(
      (item) => `
      <div class="catalog-item">
        <div>
          <div class="catalog-item-header">
            <span class="catalog-category">${item.category}</span>
            <span class="pill ${item.installed ? "pill-success" : "pill-neutral"}">
              ${item.installed ? "✓ Installed" : "Not Installed"}
            </span>
          </div>
          <h4>${item.name}</h4>
          <p class="muted">${item.description}</p>
        </div>
      </div>
    `
    )
    .join("");

  const extEl = document.getElementById("vscode-extensions-list");
  extEl.innerHTML = (cat.vscode_extensions || [])
    .map(
      (ext) => `
      <span class="pill ${ext.installed ? "pill-success" : "pill-neutral"}">
        ${ext.installed ? "✓" : "○"} ${ext.id}
      </span>
    `
    )
    .join("");
}

function renderOptionalCatalog() {
  const cat = appState.catalog;
  if (!cat) return;

  const filter = (document.getElementById("optional-search")?.value || "").toLowerCase();
  const grid = document.getElementById("optional-catalog-grid");

  const items = (cat.optional || []).filter(
    (it) =>
      !filter ||
      it.name.toLowerCase().includes(filter) ||
      it.category.toLowerCase().includes(filter) ||
      it.id.toLowerCase().includes(filter)
  );

  grid.innerHTML = items
    .map(
      (item) => `
      <div class="catalog-item">
        <div>
          <div class="catalog-item-header">
            <span class="catalog-category">${item.category}</span>
            <span class="pill ${item.installed ? "pill-success" : "pill-neutral"}">
              ${item.installed ? "✓ Installed" : "Not Installed"}
            </span>
          </div>
          <h4>${item.name}</h4>
          <p class="muted">${item.description}</p>
        </div>
        <label class="toggle-row">
          <input type="checkbox" ${item.enabled ? "checked" : ""} onchange="toggleOptionalItem('${item.id}', this.checked)" />
          <span>Enable for Playbook Install (<code>${item.id}</code>)</span>
        </label>
      </div>
    `
    )
    .join("");
}

async function toggleOptionalItem(pkgId, enabled) {
  await apiPost("/api/optional/toggle", { id: pkgId, enabled });
  showToast(`Optional package '${pkgId}' ${enabled ? "enabled" : "disabled"}.`);
  await refreshAll();
}

async function installOptionalPackages(dryRun) {
  showToast("Starting optional package installation...");
  await apiPost("/api/optional/install", { dry_run: dryRun, async: true });
  setTimeout(refreshAll, 1500);
}

function renderStorageTab() {
  const st = appState.storage;
  if (!st) return;

  const list = document.getElementById("storage-categories-list");
  list.innerHTML = (st.categories || [])
    .map(
      (cat) => `
      <label class="checklist-row">
        <div>
          <input type="checkbox" class="storage-cat-cb" value="${cat.tag}" ${cat.selected ? "checked" : ""} />
          <strong>${cat.name}</strong>
        </div>
        <span class="pill pill-info">${cat.size_human}</span>
      </label>
    `
    )
    .join("");
}

async function runSelectedCleanup(dryRun) {
  const checked = Array.from(document.querySelectorAll(".storage-cat-cb:checked")).map((cb) => cb.value);
  if (!checked.length) {
    showToast("Please select at least one storage category.");
    return;
  }
  checked.push("report");
  await triggerPlaybook("cleanup.yml", checked, dryRun);
}

function renderAutomationTab() {
  const st = appState.status;
  if (!st) return;

  const ch = st.channel || {};
  document.getElementById("channel-select").value = ch.active_channel || "stable";
  const channelsMap = ch.available_channels || {};
  document.getElementById("channel-details-box").innerHTML = Object.entries(channelsMap)
    .map(
      ([name, info]) =>
        `<div><strong>${name.toUpperCase()}</strong> &rarr; Tag: <code>${info.tag}</code> — ${info.description || ""}</div>`
    )
    .join("");

  const br = st.brew_autoupdate || {};
  document.getElementById("brew-enabled-toggle").checked = !!br.enabled;
  document.getElementById("brew-greedy-toggle").checked = !!br.greedy_casks;
  document.getElementById("brew-prune-toggle").checked = !!br.cleanup_prune_all;
  document.getElementById("brew-interval-input").value = br.interval_seconds || 86400;

  const sc = st.schedule || {};
  const h = String(sc.hour ?? 9).padStart(2, "0");
  const m = String(sc.minute ?? 0).padStart(2, "0");
  document.getElementById("schedule-time-input").value = `${h}:${m}`;
  document.getElementById("schedule-daemon-status").textContent = sc.daemon_loaded
    ? `🟢 LaunchAgent Active (${sc.formatted_time})`
    : "🔴 LaunchAgent Inactive / Unloaded";
  document.getElementById("sched-autopull-toggle").checked = !!sc.auto_pull;
  document.getElementById("sched-rerun-toggle").checked = !!sc.rerun_playbook;
  document.getElementById("sched-cleanup-toggle").checked = !!sc.include_cleanup;
  document.getElementById("sched-updates-toggle").checked = !!sc.include_updates;
}

async function changeChannel(channel) {
  await apiPost("/api/channel", { action: "set", channel });
  showToast(`Switched release channel to ${channel.toUpperCase()}.`);
  await refreshAll();
}

async function syncChannelNow(rerun) {
  const channel = document.getElementById("channel-select").value;
  showToast(`Syncing channel '${channel}' from GitHub Pages...`);
  const res = await apiPost("/api/channel", { action: "sync", channel, rerun });
  showToast(`Synced channel '${channel}' -> tag ${res.sync?.target_tag || ""}`);
  await refreshAll();
}

async function saveBrewSettings(configureNativeTap) {
  const payload = {
    enabled: document.getElementById("brew-enabled-toggle").checked,
    greedy_casks: document.getElementById("brew-greedy-toggle").checked,
    cleanup_prune_all: document.getElementById("brew-prune-toggle").checked,
    interval_seconds: parseInt(document.getElementById("brew-interval-input").value || "86400", 10),
    configure_native_tap: configureNativeTap,
  };
  await apiPost("/api/brew-autoupdate", payload);
  showToast("Homebrew auto-update settings saved.");
  await refreshAll();
}

async function saveScheduleSettings(reload) {
  const payload = {
    time: document.getElementById("schedule-time-input").value,
    auto_pull: document.getElementById("sched-autopull-toggle").checked,
    rerun_playbook: document.getElementById("sched-rerun-toggle").checked,
    include_cleanup: document.getElementById("sched-cleanup-toggle").checked,
    include_updates: document.getElementById("sched-updates-toggle").checked,
    reload: reload,
  };
  const res = await apiPost("/api/schedule", payload);
  if (res.error) {
    showToast(`Error: ${res.error}`);
    return;
  }
  showToast("Daily schedule & GitHub auto-pull settings saved!");
  await refreshAll();
}

async function unloadScheduleDaemon() {
  await apiPost("/api/schedule", { unload: true });
  showToast("LaunchAgent daemon unloaded.");
  await refreshAll();
}

async function triggerPlaybook(playbook, tags, dryRun) {
  showToast(`Started ${playbook} ${dryRun ? "(Dry-Run)" : ""}...`);
  await apiPost("/api/playbook/run", {
    playbook,
    tags,
    dry_run: dryRun,
    async: true,
  });
  setTimeout(refreshAll, 1200);
}

async function loadLogsTab(runId) {
  const url = runId ? `/api/logs?run_id=${encodeURIComponent(runId)}&tail=250` : "/api/logs?tail=250";
  const data = await apiGet(url);

  const tbody = document.getElementById("run-history-tbody");
  const history = data.history || [];
  if (!history.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted">No playbook runs recorded yet.</td></tr>`;
  } else {
    tbody.innerHTML = history
      .map((h) => {
        const badge =
          h.status === "running"
            ? `<span class="pill pill-info">RUNNING</span>`
            : h.success
            ? `<span class="pill pill-success">SUCCESS</span>`
            : `<span class="pill pill-danger">FAILED</span>`;
        return `
          <tr>
            <td><code>${h.run_id || ""}</code></td>
            <td>${badge}</td>
            <td>${h.playbook || ""}</td>
            <td>${h.channel || "stable"}</td>
            <td>${h.duration_seconds ?? 0}s</td>
            <td>${h.started_at || ""}</td>
            <td><button class="btn btn-secondary" onclick="loadLogsTab('${h.run_id}')">View Log</button></td>
          </tr>
        `;
      })
      .join("");
  }

  const log = data.log || {};
  document.getElementById("log-file-path").textContent = log.log_file || "";
  document.getElementById("log-console").textContent = log.content || "No log output available.";
}

// Initial load
refreshAll();
