/* Frontend Controller for the Bushel GUI (same capabilities as the TUI and `bushel` CLI) */

let appState = {
  status: null,
  catalog: null,
  storage: null,
  upgradeTargets: null,
  blueprintSelections: {},
  liveRun: null, // { runId, offset, timer, label, waitedMs, kind }
  backup: null,
};

const LIVE_POLL_MS = 1000;
const LIVE_PENDING_TIMEOUT_MS = 120000; // allow a channel sync before the run record exists

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

let toastTimer = null;
function showToast(msg) {
  const el = document.getElementById("toast-banner");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 4500);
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
    if (tab === "upgrades" && !appState.upgradeTargets) loadUpgradeTargets();
    if (tab === "backup") loadBackupTab();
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

async function refreshCatalog() {
  appState.catalog = await apiGet("/api/catalog");
  renderCoreBlueprint();
  renderOptionalCatalog();
  showToast("Refreshed blueprint & catalog installation status.");
}

// ---------------------------------------------------------------------------
// Overview
// ---------------------------------------------------------------------------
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

  const ch = st.channel || {};
  document.getElementById("kpi-channel-value").textContent = (ch.active_channel || "stable").toUpperCase();
  document.getElementById("kpi-channel-tag").textContent = `Target Tag: ${ch.target_tag || "N/A"} (${ch.git?.commit || ""})`;
  document.getElementById("sidebar-channel-pill").textContent = `Channel: ${(ch.active_channel || "stable").toUpperCase()} (${ch.target_tag || ""})`;

  const cs = st.catalog_summary || {};
  document.getElementById("kpi-installed-value").textContent = `${cs.core_installed || 0} / ${cs.core_total || 0} Core`;
  document.getElementById("kpi-optional-meta").textContent = `Optional: ${cs.optional_installed || 0} installed (${cs.optional_enabled || 0} enabled of ${cs.optional_total || 0})`;

  const br = st.brew_autoupdate || {};
  document.getElementById("kpi-brew-value").textContent = br.enabled ? "✅ ENABLED" : "⚪ DISABLED";
  document.getElementById("kpi-brew-meta").textContent = `Greedy Casks: ${br.greedy_casks ? "ON" : "OFF"} • Interval: ${Math.round((br.interval_seconds || 86400) / 3600)}h`;

  const sc = st.schedule || {};
  document.getElementById("kpi-schedule-value").textContent = sc.daemon_loaded ? "🟢 ACTIVE" : "🔴 INACTIVE";
  const onOff = (v) => (v ? "ON" : "OFF");
  document.getElementById("kpi-schedule-meta").textContent =
    `${sc.formatted_time || ""} • Pull ${onOff(sc.auto_pull)} • Rerun ${onOff(sc.rerun_playbook)} • Clean ${onOff(sc.include_cleanup)} • Updates ${onOff(sc.include_updates)}`;

  renderBackupKpi(st.backup || {});

  const dk = st.disk || {};
  document.getElementById("disk-summary-text").textContent = `${dk.used} used / ${dk.free} free of ${dk.total} (${dk.percent_used}%)`;
  document.getElementById("disk-progress-bar").style.width = `${dk.percent_used || 0}%`;
}

// ---------------------------------------------------------------------------
// Upgrades
// ---------------------------------------------------------------------------
async function loadUpgradeTargets() {
  const data = await apiGet("/api/upgrades/targets");
  appState.upgradeTargets = data.targets || [];
  renderUpgradeTargets();
}

function renderUpgradeTargets() {
  const list = document.getElementById("upgrade-targets-list");
  list.innerHTML = (appState.upgradeTargets || [])
    .map(
      (t) => `
      <label class="checklist-row">
        <div>
          <input type="checkbox" class="upgrade-target-cb" value="${escapeHtml(t.id)}" ${t.selected ? "checked" : ""} />
          <strong>${escapeHtml(t.name)}</strong>
          <div class="muted small">${escapeHtml(t.desc)}</div>
        </div>
        <span class="pill pill-neutral"><code>${escapeHtml(t.id)}</code></span>
      </label>`
    )
    .join("");
}

function toggleAllUpgradeTargets() {
  const boxes = Array.from(document.querySelectorAll(".upgrade-target-cb"));
  const anyChecked = boxes.some((b) => b.checked);
  boxes.forEach((b) => (b.checked = !anyChecked));
}

async function runSelectedUpgrades(dryRun) {
  const targets = Array.from(document.querySelectorAll(".upgrade-target-cb:checked")).map((cb) => cb.value);
  if (!targets.length) {
    showToast("Select at least one upgrade target.");
    return;
  }
  await startRun({ playbook: "update.yml", targets, dry_run: dryRun }, `update.yml (${targets.join(", ")})`);
}

async function scanOutdated() {
  const statusEl = document.getElementById("outdated-scan-status");
  const box = document.getElementById("outdated-results");
  statusEl.textContent = "⏳ Scanning… (this can take up to a minute)";
  box.innerHTML = `<p class="muted">Scanning package managers…</p>`;
  try {
    const data = await apiGet("/api/outdated");
    box.innerHTML = (data.results || [])
      .map((r) => {
        let pill;
        let body = "";
        if (!r.available) {
          pill = `<span class="pill pill-neutral">Not installed</span>`;
        } else if (r.error) {
          pill = `<span class="pill pill-danger">Check failed</span>`;
          body = `<pre class="log-console small">${escapeHtml(r.error)}</pre>`;
        } else if (r.kind === "installed") {
          pill = `<span class="pill pill-info">${r.items.length} installed</span>`;
          body = r.items.length ? `<pre class="log-console small">${escapeHtml(r.items.join("\n"))}</pre>` : "";
        } else if (r.up_to_date) {
          pill = `<span class="pill pill-success">Up to date</span>`;
        } else {
          pill = `<span class="pill pill-danger">${r.items.length || "?"} outdated</span>`;
          body = `<pre class="log-console small">${escapeHtml((r.items.length ? r.items : [r.raw]).join("\n"))}</pre>`;
        }
        return `<div class="outdated-item"><div class="card-header-row"><strong>${escapeHtml(r.name)}</strong>${pill}</div>${body}</div>`;
      })
      .join("");
    statusEl.textContent = `Scanned at ${new Date().toLocaleTimeString()}`;
  } catch (e) {
    statusEl.textContent = "Scan failed";
    box.innerHTML = `<p class="muted">${escapeHtml(e)}</p>`;
  }
}

// ---------------------------------------------------------------------------
// Core blueprint
// ---------------------------------------------------------------------------
function renderCoreBlueprint() {
  const cat = appState.catalog;
  if (!cat) return;

  (cat.core || []).forEach((item) => {
    if (!(item.id in appState.blueprintSelections)) appState.blueprintSelections[item.id] = true;
  });

  const grid = document.getElementById("core-blueprint-grid");
  grid.innerHTML = (cat.core || [])
    .map(
      (item) => `
      <div class="catalog-item">
        <div>
          <div class="catalog-item-header">
            <span class="catalog-category">${escapeHtml(item.category)}</span>
            <span class="pill ${item.installed ? "pill-success" : "pill-neutral"}">
              ${item.installed ? "✓ Installed" : "Not Installed"}
            </span>
          </div>
          <h4>${escapeHtml(item.name)}</h4>
          <p class="muted">${escapeHtml(item.description)}</p>
        </div>
        <label class="toggle-row">
          <input type="checkbox" class="blueprint-item-cb" data-id="${escapeHtml(item.id)}" ${appState.blueprintSelections[item.id] ? "checked" : ""} />
          <span>Include in provisioning (<code>${escapeHtml((item.tags || []).join(","))}</code>)</span>
        </label>
      </div>
    `
    )
    .join("");

  const extEl = document.getElementById("vscode-extensions-list");
  extEl.innerHTML = (cat.vscode_extensions || [])
    .map(
      (ext) => `
      <span class="pill ${ext.installed ? "pill-success" : "pill-neutral"}">
        ${ext.installed ? "✓" : "○"} ${escapeHtml(ext.id)}
      </span>
    `
    )
    .join("");
}

document.addEventListener("change", (ev) => {
  const el = ev.target;
  if (el.classList?.contains("blueprint-item-cb")) {
    appState.blueprintSelections[el.dataset.id] = el.checked;
  } else if (el.classList?.contains("optional-item-cb")) {
    toggleOptionalItem(el.dataset.id, el.checked);
  }
});

function toggleAllBlueprintItems() {
  const ids = (appState.catalog?.core || []).map((i) => i.id);
  const anySelected = ids.some((id) => appState.blueprintSelections[id]);
  ids.forEach((id) => (appState.blueprintSelections[id] = !anySelected));
  renderCoreBlueprint();
}

async function provisionSelectedBlueprint(dryRun) {
  const items = (appState.catalog?.core || []).map((i) => i.id).filter((id) => appState.blueprintSelections[id]);
  if (!items.length) {
    showToast("Select at least one blueprint item.");
    return;
  }
  await startRun({ playbook: "setup.yml", blueprint_items: items, dry_run: dryRun }, `setup.yml (${items.length} items)`);
}

// ---------------------------------------------------------------------------
// Optional catalog
// ---------------------------------------------------------------------------
function getVisibleOptionalItems() {
  const filter = (document.getElementById("optional-search")?.value || "").toLowerCase();
  return (appState.catalog?.optional || []).filter(
    (it) =>
      !filter ||
      it.name.toLowerCase().includes(filter) ||
      (it.category || "").toLowerCase().includes(filter) ||
      it.id.toLowerCase().includes(filter) ||
      (it.description || "").toLowerCase().includes(filter)
  );
}

function renderOptionalCatalog() {
  if (!appState.catalog) return;
  const grid = document.getElementById("optional-catalog-grid");
  grid.innerHTML = getVisibleOptionalItems()
    .map(
      (item) => `
      <div class="catalog-item">
        <div>
          <div class="catalog-item-header">
            <span class="catalog-category">${escapeHtml(item.category)}</span>
            <span class="pill ${item.installed ? "pill-success" : "pill-neutral"}">
              ${item.installed ? "✓ Installed" : "Not Installed"}
            </span>
          </div>
          <h4>${escapeHtml(item.name)}</h4>
          <p class="muted">${escapeHtml(item.description)}</p>
        </div>
        <label class="toggle-row">
          <input type="checkbox" class="optional-item-cb" data-id="${escapeHtml(item.id)}" ${item.enabled ? "checked" : ""} />
          <span>Enable for Playbook Install (<code>${escapeHtml(item.id)}</code>)</span>
        </label>
      </div>
    `
    )
    .join("");
}

async function toggleOptionalItem(pkgId, enabled) {
  const res = await apiPost("/api/optional/toggle", { id: pkgId, enabled });
  if (res.error) {
    showToast(`Error: ${res.error}`);
  } else {
    showToast(`Optional package '${pkgId}' ${enabled ? "enabled" : "disabled"}.`);
  }
  await refreshAll();
}

async function bulkSetVisibleOptional(enabled) {
  const ids = getVisibleOptionalItems().map((i) => i.id);
  if (!ids.length) {
    showToast("No optional packages match the current filter.");
    return;
  }
  const res = await apiPost("/api/optional/bulk", { ids, enabled });
  if (res.error) {
    showToast(`Error: ${res.error}`);
    return;
  }
  showToast(`${enabled ? "Enabled" : "Disabled"} ${ids.length} optional package(s).`);
  await refreshAll();
}

async function installOptionalPackages(dryRun) {
  const res = await apiPost("/api/optional/install", { dry_run: dryRun, async: true });
  handleRunStart(res, `setup.yml --tags optional${dryRun ? " (dry-run)" : ""}`);
}

// ---------------------------------------------------------------------------
// Storage
// ---------------------------------------------------------------------------
function renderStorageTab() {
  const st = appState.storage;
  if (!st) return;

  const list = document.getElementById("storage-categories-list");
  list.innerHTML = (st.categories || [])
    .map(
      (cat) => `
      <label class="checklist-row">
        <div>
          <input type="checkbox" class="storage-cat-cb" value="${escapeHtml(cat.tag)}" ${cat.selected ? "checked" : ""} />
          <strong>${escapeHtml(cat.name)}</strong>
        </div>
        <span class="pill pill-info">${escapeHtml(cat.size_human)}</span>
      </label>
    `
    )
    .join("");
}

async function rescanStorage() {
  const checked = new Set(Array.from(document.querySelectorAll(".storage-cat-cb:checked")).map((cb) => cb.value));
  showToast("Rescanning storage categories…");
  appState.storage = await apiGet("/api/storage");
  (appState.storage.categories || []).forEach((c) => (c.selected = checked.has(c.tag)));
  renderStorageTab();
  showToast("Storage sizes refreshed.");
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

async function generateReport() {
  showToast("Generating HTML disk report…");
  const res = await apiPost("/api/report", {});
  if (!res.ok) {
    showToast(`Report failed: ${res.error || "unknown error"}`);
    return;
  }
  window.open(res.report_url || "/report", "_blank");
}

// ---------------------------------------------------------------------------
// Channels, brew & schedule
// ---------------------------------------------------------------------------
function renderAutomationTab() {
  const st = appState.status;
  if (!st) return;

  const ch = st.channel || {};
  document.getElementById("channel-select").value = ch.active_channel || "stable";
  const channelsMap = ch.available_channels || {};
  document.getElementById("channel-details-box").innerHTML = Object.entries(channelsMap)
    .map(
      ([name, info]) =>
        `<div><strong>${escapeHtml(name.toUpperCase())}</strong> &rarr; Tag: <code>${escapeHtml(info.tag)}</code> — ${escapeHtml(info.description || "")}</div>`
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
  const res = await apiPost("/api/channel", { action: "set", channel });
  if (res.error) {
    showToast(`Error: ${res.error}`);
    return;
  }
  showToast(`Switched release channel to ${channel.toUpperCase()}.`);
  await refreshAll();
}

async function syncChannelNow(rerun, dryRun = false) {
  const channel = document.getElementById("channel-select").value;
  showToast(`${dryRun ? "Dry-run syncing" : "Syncing"} channel '${channel}' from GitHub Pages...`);
  const res = await apiPost("/api/channel", { action: "sync", channel, rerun, dry_run: dryRun });
  if (res.error) {
    showToast(`Error: ${res.error}`);
    return;
  }
  const steps = res.sync?.steps || [];
  document.getElementById("channel-sync-steps").innerHTML = steps.map((s) => `<li>${escapeHtml(s)}</li>`).join("");
  showToast(`${dryRun ? "Dry-run: " : ""}channel '${channel}' -> tag ${res.sync?.target_tag || ""}`);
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
    async: reload,
  };
  const res = await apiPost("/api/schedule", payload);
  if (res.error) {
    showToast(`Error: ${res.error}`);
    return;
  }
  if (res.run_id) {
    openRunDrawer(res.run_id, "schedule.yml (reload LaunchAgent)");
  } else {
    showToast("Daily schedule & GitHub auto-pull settings saved!");
  }
  await refreshAll();
}

async function unloadScheduleDaemon() {
  await apiPost("/api/schedule", { unload: true });
  showToast("LaunchAgent daemon unloaded.");
  await refreshAll();
}

async function loadDaemonLog() {
  const data = await apiGet("/api/schedule/daemon-log?lines=100");
  document.getElementById("daemon-log-path").textContent = data.log_file || "";
  document.getElementById("daemon-log-console").textContent = data.exists
    ? data.content || "(empty)"
    : `No daemon logs found yet at ${data.log_file}.`;
}

// ---------------------------------------------------------------------------
// Playbook runs & live output
// ---------------------------------------------------------------------------
function handleRunStart(res, label) {
  if (res.error) {
    showToast(`Error: ${res.error}`);
    return;
  }
  if (res.run_id) {
    openRunDrawer(res.run_id, label);
  } else {
    showToast(`Started ${label}…`);
    setTimeout(refreshAll, 1200);
  }
}

async function startRun(body, label) {
  const res = await apiPost("/api/playbook/run", Object.assign({ async: true }, body));
  handleRunStart(res, `${label}${body.dry_run ? " (dry-run)" : ""}`);
}

async function triggerPlaybook(playbook, tags, dryRun, pullFirst = false) {
  const label = `${playbook}${tags && tags.length ? ` --tags ${tags.join(",")}` : ""}${pullFirst ? " (pull first)" : ""}`;
  await startRun({ playbook, tags, dry_run: dryRun, pull_first: pullFirst }, label);
}

async function runCustomPlaybook() {
  const playbook = document.getElementById("custom-playbook-select").value;
  const tagsRaw = document.getElementById("custom-tags-input").value.trim();
  const tags = tagsRaw ? tagsRaw.split(",").map((t) => t.trim()).filter(Boolean) : null;
  const pull = document.getElementById("custom-pull-toggle").checked;
  const dry = document.getElementById("custom-dryrun-toggle").checked;
  await triggerPlaybook(playbook, tags, dry, pull);
}

function setDrawerStatus(status) {
  const el = document.getElementById("run-drawer-status");
  const map = {
    running: ["RUNNING", "pill-info"],
    pending: ["STARTING", "pill-info"],
    success: ["SUCCESS", "pill-success"],
    failed: ["FAILED", "pill-danger"],
  };
  const [text, cls] = map[status] || [String(status || "").toUpperCase(), "pill-neutral"];
  el.textContent = text;
  el.className = `pill ${cls}`;
}

function openRunDrawer(runId, label, kind = "playbook") {
  stopLivePolling();
  const drawer = document.getElementById("run-drawer");
  drawer.classList.remove("hidden", "collapsed");
  document.getElementById("run-drawer-toggle").textContent = "▾ Collapse";
  document.getElementById("run-drawer-title").textContent = `▶ ${label || runId}`;
  document.getElementById("run-drawer-console").textContent = "";
  setDrawerStatus("pending");
  appState.liveRun = { runId, offset: 0, timer: null, label, waitedMs: 0, kind };
  pollLiveRun();
}

function stopLivePolling() {
  if (appState.liveRun?.timer) clearTimeout(appState.liveRun.timer);
}

async function pollLiveRun() {
  const live = appState.liveRun;
  if (!live) return;
  let chunk;
  try {
    const url =
      live.kind === "job"
        ? `/api/backup/job?id=${encodeURIComponent(live.runId)}&offset=${live.offset}`
        : `/api/logs?run_id=${encodeURIComponent(live.runId)}&offset=${live.offset}`;
    chunk = await apiGet(url);
  } catch (e) {
    live.timer = setTimeout(pollLiveRun, LIVE_POLL_MS * 3);
    return;
  }
  if (appState.liveRun !== live) return; // a newer run took over

  if (chunk.status === "unknown") {
    // The run record appears once the playbook starts (after an optional channel pull).
    live.waitedMs += LIVE_POLL_MS;
    if (live.waitedMs > LIVE_PENDING_TIMEOUT_MS) {
      setDrawerStatus("failed");
      document.getElementById("run-drawer-console").textContent += "\n[No run record appeared; check Logs & Run History.]\n";
      return;
    }
    live.timer = setTimeout(pollLiveRun, LIVE_POLL_MS);
    return;
  }

  const consoleEl = document.getElementById("run-drawer-console");
  if (chunk.content) {
    const atBottom = consoleEl.scrollHeight - consoleEl.scrollTop - consoleEl.clientHeight < 40;
    consoleEl.textContent += chunk.content;
    if (atBottom) consoleEl.scrollTop = consoleEl.scrollHeight;
  }
  live.offset = chunk.offset;
  setDrawerStatus(chunk.status);

  if (chunk.done) {
    showToast(`${live.label || live.runId}: ${chunk.success ? "completed successfully" : "failed"}.`);
    await refreshAll();
    if (document.getElementById("tab-logs").classList.contains("active")) loadLogsTab();
    if (live.kind === "job" && document.getElementById("tab-backup").classList.contains("active")) loadBackupTab();
    return;
  }
  live.timer = setTimeout(pollLiveRun, LIVE_POLL_MS);
}

function toggleRunDrawer() {
  const drawer = document.getElementById("run-drawer");
  const collapsed = drawer.classList.toggle("collapsed");
  document.getElementById("run-drawer-toggle").textContent = collapsed ? "▴ Expand" : "▾ Collapse";
}

function closeRunDrawer() {
  stopLivePolling();
  appState.liveRun = null;
  document.getElementById("run-drawer").classList.add("hidden");
}

async function reattachActiveRun() {
  try {
    const data = await apiGet("/api/runs/active");
    const run = (data.runs || [])[0];
    if (run) openRunDrawer(run.run_id, `${run.playbook} (in progress)`);
  } catch (e) {
    /* ignore */
  }
}

// ---------------------------------------------------------------------------
// Logs
// ---------------------------------------------------------------------------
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
        const action =
          h.status === "running"
            ? `<button class="btn btn-secondary" data-live-run="${escapeHtml(h.run_id)}" data-label="${escapeHtml(h.playbook)}">Watch Live</button>`
            : `<button class="btn btn-secondary" data-view-run="${escapeHtml(h.run_id)}">View Log</button>`;
        return `
          <tr>
            <td><code>${escapeHtml(h.run_id)}</code></td>
            <td>${badge}${h.dry_run ? ' <span class="pill pill-neutral">dry-run</span>' : ""}</td>
            <td>${escapeHtml(h.playbook)}</td>
            <td>${escapeHtml(h.channel || "stable")}</td>
            <td>${escapeHtml(h.duration_seconds ?? 0)}s</td>
            <td>${escapeHtml(h.started_at)}</td>
            <td>${action}</td>
          </tr>
        `;
      })
      .join("");
  }

  const log = data.log || {};
  document.getElementById("log-file-path").textContent = log.log_file || "";
  document.getElementById("log-console").textContent = log.content || "No log output available.";
}

document.addEventListener("click", (ev) => {
  const viewBtn = ev.target.closest?.("[data-view-run]");
  if (viewBtn) {
    loadLogsTab(viewBtn.dataset.viewRun);
    return;
  }
  const liveBtn = ev.target.closest?.("[data-live-run]");
  if (liveBtn) openRunDrawer(liveBtn.dataset.liveRun, `${liveBtn.dataset.label} (in progress)`);
});

// ---------------------------------------------------------------------------
// Backup & Restore (same engine as `bushel backup` / `bushel restore` and TUI [7])
// ---------------------------------------------------------------------------
function renderBackupKpi(b) {
  const val = document.getElementById("kpi-backup-value");
  const meta = document.getElementById("kpi-backup-meta");
  if (!val) return;
  if (b.error) {
    val.textContent = "⚠️ CONFIG ERROR";
    meta.textContent = b.error;
    return;
  }
  meta.onclick = null;
  meta.classList.remove("link");
  if (!b.configured || b.setup_complete === false) {
    val.textContent = b.configured ? "🟡 SETUP INCOMPLETE" : "⚪ NOT SET UP";
    meta.textContent = `🧭 ${b.next_step ? `Next: ${b.next_step}` : "Run the setup wizard"} (click to open)`;
    meta.classList.add("link");
    meta.onclick = openBackupWizard;
    return;
  }
  if (b.running) val.textContent = "🔄 RUNNING";
  else if (b.any_due) val.textContent = "🟡 DUE";
  else val.textContent = "✅ UP TO DATE";
  const last = b.oldest_last_success ? `Last OK ${b.oldest_last_success.replace("T", " ").slice(0, 16)}` : "Never completed";
  const dests = (b.destinations || []).map((d) => d.name).join(", ");
  meta.textContent = `${last} • ${b.schedule || ""}${b.schedule_loaded ? "" : " (not loaded)"} • ${dests}${b.passphrase_set ? "" : " • ⚠️ no passphrase"}`;
}

function backupPill(status) {
  const map = { ok: "pill-success", partial: "pill-info", failed: "pill-danger", skipped: "pill-neutral", missed: "pill-danger", never: "pill-neutral" };
  return `<span class="pill ${map[status] || "pill-neutral"}">${escapeHtml(String(status || "never").toUpperCase())}</span>`;
}

function fmtStamp(v) {
  return v ? escapeHtml(String(v).replace("T", " ").slice(0, 16)) : '<span class="muted">never</span>';
}

async function loadBackupTab() {
  const data = await apiGet("/api/backup");
  if (data.error) {
    document.getElementById("bk-summary").textContent = `⚠️ ${data.error}`;
    return;
  }
  appState.backup = data;
  renderBackupTab();
}

function renderBackupTab() {
  const data = appState.backup;
  if (!data) return;
  const st = data.status;
  const cfg = data.config;
  document.getElementById("bk-config-path").textContent = data.config_path;
  document.getElementById("bk-excludes-path").textContent = data.excludes_path;

  const lr = st.last_run || {};
  document.getElementById("bk-summary").innerHTML = `
    <strong>Machine:</strong> <code>${escapeHtml(st.machine_id)}</code> •
    <strong>Schedule:</strong> ${escapeHtml(st.schedule.description)} ${st.schedule.loaded ? '<span class="pill pill-success">LOADED</span>' : '<span class="pill pill-neutral">NOT LOADED</span>'} •
    <strong>Secrets passphrase:</strong> ${st.passphrase_set ? "✅ in Keychain" : "⚠️ not set"} •
    <strong>Last run:</strong> ${lr.finished_at ? `${fmtStamp(lr.finished_at)} ${backupPill(lr.status)}` : '<span class="muted">never</span>'}
    ${st.running ? ' • <span class="pill pill-info">BACKUP RUNNING</span>' : ""}`;

  // Destinations
  const tbody = document.getElementById("bk-dest-tbody");
  if (!st.destinations.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted">No destinations yet. Add your NAS, a folder, iCloud Drive or OneDrive below.</td></tr>`;
  } else {
    tbody.innerHTML = st.destinations
      .map((d) => `
        <tr>
          <td><input type="checkbox" ${d.enabled ? "checked" : ""} data-bk-dest-toggle="${escapeHtml(d.name)}" /></td>
          <td><strong>${escapeHtml(d.name)}</strong></td>
          <td>${escapeHtml(d.type)}</td>
          <td>
            <select class="input input-sm" data-bk-dest-profile="${escapeHtml(d.name)}">
              ${["full", "essentials"].map((p) => `<option value="${p}" ${d.profile === p ? "selected" : ""}>${p}</option>`).join("")}
            </select>
          </td>
          <td><code>${escapeHtml(d.target || "")}</code></td>
          <td>${fmtStamp(d.last_success)}</td>
          <td>${backupPill(d.status)}${d.due ? ' <span class="pill pill-info">DUE</span>' : ""}${d.message ? `<div class="muted small">${escapeHtml(d.message)}</div>` : ""}</td>
          <td class="nowrap">
            <button class="btn btn-secondary btn-sm" data-bk-dest-test="${escapeHtml(d.name)}">Test</button>
            <button class="btn btn-secondary btn-sm" data-bk-dest-run="${escapeHtml(d.name)}">Back up</button>
            <button class="btn btn-danger btn-sm" data-bk-dest-remove="${escapeHtml(d.name)}">✕</button>
          </td>
        </tr>`)
      .join("");
  }
  const rsSource = document.getElementById("rs-source");
  if (!rsSource.value) {
    const enabled = st.destinations.filter((d) => d.enabled);
    if (enabled.length === 1) rsSource.value = enabled[0].name;
  }

  // Schedule
  const sch = cfg.schedule;
  document.getElementById("bk-sch-frequency").value = sch.frequency;
  document.getElementById("bk-sch-time").value = `${String(sch.hour).padStart(2, "0")}:${String(sch.minute).padStart(2, "0")}`;
  document.getElementById("bk-sch-weekday").value = String(sch.weekday);
  document.getElementById("bk-sch-enabled").checked = !!sch.enabled;
  document.getElementById("bk-sch-catchup").checked = !!sch.catch_up;
  document.getElementById("bk-sch-ac").checked = !!sch.require_ac_power;
  document.getElementById("bk-sch-priority").value = sch.priority || "auto";
  document.getElementById("bk-sch-status").textContent =
    `${st.schedule.description} • LaunchAgent ${st.schedule.installed ? "installed" : "not installed"}, ${st.schedule.loaded ? "loaded" : "not loaded"}`;

  // Categories (backup) + restore category picker
  document.getElementById("bk-categories").innerHTML = data.categories
    .map((c) => `
      <label class="checklist-row">
        <input type="checkbox" data-bk-cat="${escapeHtml(c.id)}" ${c.enabled ? "checked" : ""} />
        <span><strong>${escapeHtml(c.id)}</strong> ${c.essential ? '<span class="pill pill-info">essential</span>' : ""}
          <span class="muted">${escapeHtml(c.label)}</span></span>
      </label>`)
    .join("");
  document.getElementById("rs-categories").innerHTML = data.categories
    .map((c) => `<label class="badge-toggle"><input type="checkbox" data-rs-cat="${escapeHtml(c.id)}" checked /> ${escapeHtml(c.id)}</label>`)
    .join("");

  // Workspaces & excludes
  const ws = cfg.workspaces;
  document.getElementById("bk-ws-roots").value = (ws.roots || []).join("\n");
  document.getElementById("bk-ws-gitignore").checked = !!ws.respect_gitignore;
  document.getElementById("bk-ws-ignorefile").value = ws.ignore_file || "";
  document.getElementById("bk-photos").value = data.photos_library || "include";
  document.getElementById("bk-photos-help").textContent = data.photos_help || "";
  document.getElementById("bk-ws-gitignore-help").textContent = data.gitignore_help || "";
  document.getElementById("bk-excludes").value = (data.excludes || []).join("\n");

  renderSetupChecklist(data.setup);
  wizardSeed(data);
  wizardRenderDests();

  document.getElementById("bk-pass-status").innerHTML = st.passphrase_set
    ? "✅ A passphrase is stored in the login Keychain. Setting a new one applies to future bundles."
    : "⚠️ No passphrase set: secrets are skipped until you set one.";
}

function backupDestTypeChanged() {
  const type = document.getElementById("bk-dest-type").value;
  const label = document.getElementById("bk-dest-target-label");
  const input = document.getElementById("bk-dest-target");
  const presets = {
    smb: ["SMB URL", "smb://host/share/Bushel", "full"],
    folder: ["Folder path", "/Volumes/External/Bushel", "full"],
    icloud: ["Folder (blank = iCloud Drive/Bushel)", "auto", "essentials"],
    onedrive: ["Folder (blank = OneDrive/Bushel)", "auto", "essentials"],
  };
  const [l, ph, profile] = presets[type];
  label.textContent = l;
  input.placeholder = ph;
  document.getElementById("bk-dest-profile").value = profile;
  if (!document.getElementById("bk-dest-name").value) document.getElementById("bk-dest-name").placeholder = type === "smb" ? "nas" : type;
}

async function backupPost(path, body, okMsg) {
  const res = await apiPost(path, body);
  if (res.error) {
    showToast(`Error: ${res.error}`);
    return null;
  }
  if (okMsg) showToast(okMsg);
  return res;
}

async function backupAddDest() {
  const type = document.getElementById("bk-dest-type").value;
  const name = document.getElementById("bk-dest-name").value.trim() || (type === "smb" ? "nas" : type);
  const res = await backupPost(
    "/api/backup/dest",
    {
      action: "add",
      name,
      type,
      target: document.getElementById("bk-dest-target").value.trim(),
      profile: document.getElementById("bk-dest-profile").value,
      keep_changed_days: document.getElementById("bk-dest-keep").value,
    },
    `Added destination ${name}.`
  );
  if (res) {
    document.getElementById("bk-dest-name").value = "";
    document.getElementById("bk-dest-target").value = "";
    await loadBackupTab();
    refreshAll();
  }
}

async function backupDestAction(action, name, extra = {}) {
  if (action === "remove" && !confirm(`Remove destination "${name}" from the config? (Backed-up files are not deleted.)`)) return;
  const res = await backupPost("/api/backup/dest", Object.assign({ action, name }, extra));
  if (!res) return;
  if (action === "test") {
    const t = res.test;
    const free = t.free_bytes ? ` • ${(t.free_bytes / 1e9).toFixed(1)} GB free` : "";
    showToast(`${t.ok ? "✅" : "❌"} ${name}: ${t.message}${free}`);
    return;
  }
  showToast(`Destination ${name}: ${action} saved.`);
  await loadBackupTab();
  refreshAll();
}

function startJob(res, label) {
  if (res && res.job_id) openRunDrawer(res.job_id, res.label || label, "job");
}

async function backupRun(dryRun, dest) {
  const res = await backupPost("/api/backup/run", { dry_run: dryRun, dest: dest ? [dest] : null });
  startJob(res, "Backup");
}

async function backupAudit() {
  startJob(await backupPost("/api/backup/audit", { include_sizes: true }), "Migration audit");
}

async function backupVerify() {
  startJob(await backupPost("/api/backup/verify", {}), "Verify backup");
}

async function backupSaveSchedule() {
  const res = await backupPost(
    "/api/backup/schedule",
    {
      frequency: document.getElementById("bk-sch-frequency").value,
      time: document.getElementById("bk-sch-time").value.trim(),
      weekday: document.getElementById("bk-sch-weekday").value,
      enabled: document.getElementById("bk-sch-enabled").checked,
      catch_up: document.getElementById("bk-sch-catchup").checked,
      require_ac_power: document.getElementById("bk-sch-ac").checked,
      priority: document.getElementById("bk-sch-priority").value,
      install: true,
    },
    "Backup schedule saved & LaunchAgent updated."
  );
  if (res) {
    appState.backup = res.backup;
    renderBackupTab();
    refreshAll();
  }
}

async function backupLoadLog() {
  const data = await apiGet("/api/backup/schedule/log?lines=80");
  document.getElementById("bk-log-console").textContent = data.content || `No backup log yet at ${data.log_file}.`;
}

async function backupSaveCategories() {
  const categories = {};
  document.querySelectorAll("[data-bk-cat]").forEach((el) => (categories[el.dataset.bkCat] = el.checked));
  if (await backupPost("/api/backup/categories", { categories }, "Categories saved.")) loadBackupTab();
}

async function backupSaveWorkspaces() {
  const roots = document.getElementById("bk-ws-roots").value.split("\n").map((r) => r.trim()).filter(Boolean);
  const res = await backupPost(
    "/api/backup/workspaces",
    {
      roots,
      respect_gitignore: document.getElementById("bk-ws-gitignore").checked,
      ignore_file: document.getElementById("bk-ws-ignorefile").value.trim() || null,
    },
    "Workspace settings saved."
  );
  if (res) loadBackupTab();
}

async function backupSavePhotos() {
  const mode = document.getElementById("bk-photos").value;
  if (await backupPost("/api/backup/photos", { mode }, "Photos library setting saved.")) loadBackupTab();
}

async function backupSaveExcludes() {
  const patterns = document.getElementById("bk-excludes").value.split("\n");
  if (await backupPost("/api/backup/excludes", { patterns }, "Dependency excludes saved.")) loadBackupTab();
}

async function backupResetExcludes() {
  if (!confirm("Reset the dependency excludes file to the built-in defaults?")) return;
  if (await backupPost("/api/backup/excludes", { reset: true }, "Excludes reset to defaults.")) loadBackupTab();
}

async function backupSetPassphrase() {
  const p1 = document.getElementById("bk-pass");
  const p2 = document.getElementById("bk-pass2");
  if (p1.value !== p2.value) {
    showToast("Passphrases don't match.");
    return;
  }
  const res = await backupPost("/api/backup/passphrase", { passphrase: p1.value, confirm: p2.value },
    "Passphrase saved to the Keychain. Store it in your password manager too: the new Mac needs it.");
  p1.value = "";
  p2.value = "";
  if (res) loadBackupTab();
}

async function backupRestore(dryRun) {
  const categories = [];
  document.querySelectorAll("[data-rs-cat]").forEach((el) => el.checked && categories.push(el.dataset.rsCat));
  if (!dryRun && !confirm("Restore onto this Mac now? Differing files are kept as *.bushel-pre-restore unless overwrite is on.")) return;
  const passEl = document.getElementById("rs-pass");
  const res = await backupPost("/api/restore", {
    source: document.getElementById("rs-source").value.trim() || null,
    machine: document.getElementById("rs-machine").value.trim() || null,
    categories: categories.length === document.querySelectorAll("[data-rs-cat]").length ? null : categories,
    dry_run: dryRun,
    passphrase: passEl.value || null,
    install_software: document.getElementById("rs-install").checked,
    overwrite: document.getElementById("rs-overwrite").checked,
  });
  passEl.value = "";
  startJob(res, "Restore");
}

document.addEventListener("click", (ev) => {
  const t = ev.target.closest?.("[data-bk-dest-test],[data-bk-dest-run],[data-bk-dest-remove]");
  if (!t) return;
  if (t.dataset.bkDestTest) backupDestAction("test", t.dataset.bkDestTest);
  else if (t.dataset.bkDestRun) backupRun(false, t.dataset.bkDestRun);
  else if (t.dataset.bkDestRemove) backupDestAction("remove", t.dataset.bkDestRemove);
});

document.addEventListener("change", (ev) => {
  const t = ev.target;
  if (t.dataset?.bkDestToggle) backupDestAction(t.checked ? "enable" : "disable", t.dataset.bkDestToggle);
  else if (t.dataset?.bkDestProfile) backupDestAction("set", t.dataset.bkDestProfile, { profile: t.value });
});

// ---------------------------------------------------------------------------
// Backup setup wizard (same steps as `bushel backup setup` and TUI [7] → [U])
// ---------------------------------------------------------------------------
const wizard = { step: 0, dests: [], probed: null, seeded: false };

function renderSetupChecklist(setup) {
  const list = document.getElementById("bk-checklist");
  const badge = document.getElementById("bk-wizard-badge");
  if (!list || !setup) return;
  list.innerHTML = (setup.steps || [])
    .map((s) => `<li class="${s.done ? "done" : s.required ? "todo" : "muted"}">${s.done ? "✅" : s.required ? "○" : "·"} ${escapeHtml(s.label)}${s.required ? "" : " (optional)"}
      <div class="muted small">${escapeHtml(s.detail || "")}</div></li>`)
    .join("");
  badge.className = `pill ${setup.complete ? "pill-success" : "pill-info"}`;
  badge.textContent = setup.complete ? "COMPLETE" : `NEXT: ${String(setup.next_step || "").toUpperCase()}`;
  const card = document.getElementById("bk-wizard");
  if (!setup.complete && !wizard.seeded) card.open = true;
}

function wizardSeed(data) {
  if (wizard.seeded) return;
  wizard.seeded = true;
  const cfg = data.config;
  document.getElementById("wz-categories").innerHTML = data.categories
    .map((c) => `<label class="checklist-row"><input type="checkbox" data-wz-cat="${escapeHtml(c.id)}" ${c.enabled ? "checked" : ""} />
      <span><strong>${escapeHtml(c.id)}</strong> ${c.essential ? '<span class="pill pill-info">essential</span>' : ""} <span class="muted">${escapeHtml(c.label)}</span></span></label>`)
    .join("");
  document.getElementById("wz-photos").value = data.photos_library || "include";
  document.getElementById("wz-photos-help").textContent = data.photos_help || "";
  document.getElementById("wz-ws-gitignore-help").textContent = data.gitignore_help || "";
  document.getElementById("wz-ws-roots").value = (cfg.workspaces.roots || []).join("\n");
  document.getElementById("wz-ws-gitignore").checked = !!cfg.workspaces.respect_gitignore;
  const sch = cfg.schedule;
  document.getElementById("wz-frequency").value = sch.enabled ? sch.frequency : "off";
  document.getElementById("wz-time").value = `${String(sch.hour).padStart(2, "0")}:${String(sch.minute).padStart(2, "0")}`;
  document.getElementById("wz-weekday").value = String(sch.weekday);
  document.getElementById("wz-catchup").checked = sch.catch_up !== false;
  document.getElementById("wz-launcher").textContent = `Scheduled runs use: ${data.setup.launcher || "bushel"}`;
  wizardTypeChanged();
  wizardRenderDests();
  wizardGo(0);
}

function wizardTypeChanged() {
  const type = document.getElementById("wz-type").value;
  const presets = {
    smb: ["SMB URL", "smb://host/share/Bushel", "full", ""],
    folder: ["Folder path", "/Volumes/External/Bushel", "full", ""],
    icloud: ["Sub-folder in iCloud Drive", "Bushel", "essentials", "Bushel"],
    onedrive: ["Sub-folder in OneDrive", "Bushel", "essentials", "Bushel"],
  };
  const [label, ph, profile, value] = presets[type];
  document.getElementById("wz-target-label").textContent = label;
  const target = document.getElementById("wz-target");
  target.placeholder = ph;
  if (!target.value || ["Bushel"].includes(target.value)) target.value = value;
  document.getElementById("wz-profile").value = profile;
  document.getElementById("wz-name").placeholder = (appState.backup?.default_names || {})[type] || type;
}

function wizardDestSpec() {
  const type = document.getElementById("wz-type").value;
  return {
    type,
    name: document.getElementById("wz-name").value.trim() || (appState.backup?.default_names || {})[type] || type,
    target: document.getElementById("wz-target").value.trim(),
    profile: document.getElementById("wz-profile").value,
  };
}

async function wizardProbe() {
  const spec = wizardDestSpec();
  const box = document.getElementById("wz-probe");
  box.classList.remove("hidden");
  box.textContent = `Testing ${spec.name}… (a NAS can take up to 3 minutes; if macOS asks you to sign in, check behind other windows)`;
  const res = await apiPost("/api/backup/dest", Object.assign({ action: "probe" }, spec));
  if (res.error) {
    box.textContent = `❌ ${res.error}`;
    return null;
  }
  const t = res.test;
  const free = t.free_bytes ? ` • ${(t.free_bytes / 1e9).toFixed(1)} GB free` : "";
  let html = `${t.ok ? "✅" : "❌"} <strong>${escapeHtml(spec.name)}</strong>: ${escapeHtml(t.message)}${free}`;
  if ((res.existing || []).length) {
    const machines = res.existing.map((m) => `<code>${escapeHtml(m.machine_id)}</code> (${fmtStamp(m.created_at)})`).join(", ");
    html += `<div style="margin-top:8px">ℹ️ Existing backups here: ${machines}.
      <button class="btn btn-secondary btn-sm" data-wz-restore="${escapeHtml(spec.target || spec.name)}">♻️ Restore onto this Mac instead</button></div>`;
  }
  box.innerHTML = html;
  wizard.probed = t.ok ? spec : null;
  return t;
}

function wizardAddDest() {
  const spec = wizardDestSpec();
  if (spec.type === "smb" && !spec.target.startsWith("smb://")) return showToast("Enter an smb:// URL, e.g. smb://host/share/Bushel");
  if (spec.type === "folder" && !spec.target) return showToast("Enter a folder path.");
  wizard.dests = wizard.dests.filter((d) => d.name !== spec.name).concat([spec]);
  document.getElementById("wz-name").value = "";
  document.getElementById("wz-target").value = "";
  wizardTypeChanged();
  wizardRenderDests();
}

function wizardRenderDests() {
  const existing = (appState.backup?.config.destinations || []).map((d) => `<span class="pill pill-neutral">${escapeHtml(d.name)} • ${escapeHtml(d.type)} (saved)</span>`);
  const pending = wizard.dests.map((d) => `<span class="pill pill-info">${escapeHtml(d.name)} • ${escapeHtml(d.type)} <a href="#" data-wz-drop="${escapeHtml(d.name)}">✕</a></span>`);
  document.getElementById("wz-dests").innerHTML = existing.concat(pending).join(" ") || '<span class="muted">No destinations yet.</span>';
}

function wizardPlan() {
  const categories = {};
  document.querySelectorAll("[data-wz-cat]").forEach((el) => (categories[el.dataset.wzCat] = el.checked));
  const freq = document.getElementById("wz-frequency").value;
  const schedule = freq === "off" ? { enabled: false } : {
    enabled: true,
    frequency: freq,
    time: document.getElementById("wz-time").value.trim(),
    weekday: document.getElementById("wz-weekday").value,
    catch_up: document.getElementById("wz-catchup").checked,
  };
  const plan = {
    destinations: wizard.dests,
    categories,
    workspaces: {
      roots: document.getElementById("wz-ws-roots").value.split("\n").map((r) => r.trim()).filter(Boolean),
      respect_gitignore: document.getElementById("wz-ws-gitignore").checked,
    },
    photos_library: document.getElementById("wz-photos").value,
    schedule,
    disable_secrets: document.getElementById("wz-no-secrets").checked,
  };
  const pw = document.getElementById("wz-pass").value;
  if (pw) {
    plan.passphrase = pw;
    plan.confirm = document.getElementById("wz-pass2").value;
  }
  return plan;
}

function wizardValidate(step) {
  if (step === 0 && !wizard.dests.length && !(appState.backup?.config.destinations || []).length) return "Add at least one destination.";
  if (step === 2) {
    const p1 = document.getElementById("wz-pass").value;
    if (p1 && p1.length < 12) return "Use a passphrase of at least 12 characters.";
    if (p1 !== document.getElementById("wz-pass2").value) return "Passphrases don't match.";
  }
  return null;
}

function wizardGo(delta, target) {
  const next = target !== undefined ? target : wizard.step + delta;
  if (delta > 0) {
    const err = wizardValidate(wizard.step);
    if (err) return showToast(err);
  }
  wizard.step = Math.max(0, Math.min(4, next));
  document.querySelectorAll("#bk-wizard .wizard-step").forEach((el) => el.classList.toggle("active", Number(el.dataset.step) === wizard.step));
  document.querySelectorAll("#bk-stepper li").forEach((el) => {
    const n = Number(el.dataset.step);
    el.classList.toggle("active", n === wizard.step);
    el.classList.toggle("complete", n < wizard.step);
  });
  document.getElementById("wz-back").disabled = wizard.step === 0;
  document.getElementById("wz-next").classList.toggle("hidden", wizard.step === 4);
  const passSet = appState.backup?.status.passphrase_set;
  document.getElementById("wz-pass-status").innerHTML = passSet
    ? "✅ A passphrase is already in your Keychain. Leave blank to keep it."
    : "SSH/GPG keys, cloud credentials and <code>.env</code> files go into an AES-256 encrypted image. Set its passphrase:";
  if (wizard.step === 4) wizardReview();
}

function wizardReview() {
  const p = wizardPlan();
  const dests = (appState.backup?.config.destinations || []).map((d) => d.name).concat(p.destinations.map((d) => `${d.name} (new)`));
  const cats = Object.entries(p.categories).filter(([, v]) => v).map(([k]) => k);
  const sch = p.schedule.enabled ? `${p.schedule.frequency} at ${p.schedule.time}${p.schedule.catch_up ? " + catch-up" : ""}` : "off (manual only)";
  const secrets = p.disable_secrets ? "off" : p.passphrase ? "new passphrase → Keychain" : appState.backup?.status.passphrase_set ? "existing Keychain passphrase" : "⚠️ no passphrase (secrets skipped)";
  document.getElementById("wz-review").innerHTML = `
    <strong>Destinations:</strong> ${escapeHtml(dests.join(", "))}<br/>
    <strong>Categories:</strong> ${escapeHtml(cats.join(", "))}<br/>
    <strong>Workspaces:</strong> ${escapeHtml(p.workspaces.roots.join(", "))} ${p.workspaces.respect_gitignore ? "(honoring .gitignore)" : ""}<br/>
    <strong>Secrets:</strong> ${escapeHtml(secrets)}<br/>
    <strong>Schedule:</strong> ${escapeHtml(sch)}`;
}

async function wizardFinish(run) {
  const plan = Object.assign(wizardPlan(), { run, install_schedule: true });
  const res = await backupPost("/api/backup/setup", plan, "Backup setup saved.");
  document.getElementById("wz-pass").value = "";
  document.getElementById("wz-pass2").value = "";
  if (!res) return;
  (res.applied.warnings || []).forEach((w) => showToast(`⚠️ ${w}`));
  wizard.dests = [];
  appState.backup = res.backup;
  renderBackupTab();
  refreshAll();
  startJob(res, "First backup");
}

document.addEventListener("click", (ev) => {
  const drop = ev.target.closest?.("[data-wz-drop]");
  if (drop) {
    ev.preventDefault();
    wizard.dests = wizard.dests.filter((d) => d.name !== drop.dataset.wzDrop);
    wizardRenderDests();
    return;
  }
  const restore = ev.target.closest?.("[data-wz-restore]");
  if (restore) {
    document.getElementById("rs-source").value = restore.dataset.wzRestore;
    document.getElementById("rs-source").scrollIntoView({ behavior: "smooth", block: "center" });
    return;
  }
  const step = ev.target.closest?.("#bk-stepper li");
  if (step) wizardGo(0, Number(step.dataset.step));
});

function openBackupWizard() {
  document.querySelector('[data-tab="backup"]')?.click();
  const card = document.getElementById("bk-wizard");
  if (card) {
    card.open = true;
    card.scrollIntoView({ behavior: "smooth" });
  }
}

async function reattachBackupJob() {
  try {
    const data = await apiGet("/api/backup/jobs");
    const job = (data.jobs || []).find((j) => !j.done);
    if (job && !appState.liveRun) openRunDrawer(job.id, `${job.label} (in progress)`, "job");
  } catch (e) {
    /* ignore */
  }
}

// Initial load
refreshAll();
reattachActiveRun().then(reattachBackupJob);
