let state = {
  mainView: "af", // 'af' (Auto-Factory default) | 'hub' (Standalone projects)
  af: null,
  afFilter: "all",
  afSearch: "",
  afDate: "",
  afLogTimer: null,
  dashboard: null,
  filter: "all",
  search: "",
  date: "",
  logPollTimer: null,
  reloginPollTimer: null,
};

function showToast(msg, ms = 3200) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.add("hidden"), ms);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  if (res.status === 401) {
    document.getElementById("lockScreen").classList.remove("hidden");
    throw new Error("需要输入面板密码");
  }
  const text = await res.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    throw new Error(data.detail || data.message || `请求失败 (${res.status})`);
  }
  return data;
}

async function submitLockLogin() {
  const pw = document.getElementById("lockPasswordInput").value;
  try {
    await api("/api/auth/login", { method: "POST", body: JSON.stringify({ password: pw }) });
    document.getElementById("lockScreen").classList.add("hidden");
    document.getElementById("lockPasswordInput").value = "";
    refreshCurrentView();
  } catch (e) {
    showToast(e.message);
  }
}

function switchMainView(view) {
  state.mainView = view;
  const isAf = view === "af";
  const isHub = view === "hub";
  document.getElementById("viewAf").classList.toggle("hidden", !isAf);
  document.getElementById("viewHub").classList.toggle("hidden", !isHub);
  document.getElementById("tabAfBtn").classList.toggle("active", isAf);
  document.getElementById("tabHubBtn").classList.toggle("active", isHub);
  refreshCurrentView();
}

function refreshCurrentView() {
  if (state.mainView === "af") {
    loadAfOverview();
  } else {
    loadDashboard();
  }
}

function closeModal(id) {
  document.getElementById(id).classList.add("hidden");
}

function formatTime(iso) {
  if (!iso) return "--";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function formatDuration(ms) {
  if (ms === null || ms === undefined) return "--";
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function formatSec(sec) {
  if (sec === null || sec === undefined) return "--";
  const s = Math.round(Number(sec));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}分${rem}秒`;
}

function utcToBeijing(hm) {
  const m = /^(\d{2}):(\d{2})$/.exec((hm || "").trim());
  if (!m) return "格式应为 HH:MM";
  const h = Number(m[1]);
  const mm = Number(m[2]);
  if (h > 23 || mm > 59) return "时间超出范围";
  const bjH = (h + 8) % 24;
  const cross = h + 8 >= 24 ? " (次日)" : "";
  return `${String(bjH).padStart(2, "0")}:${String(mm).padStart(2, "0")}${cross}`;
}

// ============================================================
// VIEW 1: AUTO-FACTORY MOBILE CONTROL PLANE
// ============================================================

function afStatusMeta(p) {
  const st = String(p.status || "").toUpperCase();
  if (p.is_running || st === "RUNNING") return { text: "🏃 运行中", cls: "badge-running", key: "running" };
  if (st === "SUCCESS") return { text: "✅ 成功", cls: "badge-success", key: "success" };
  if (st === "FAILED" || st === "ERROR" || st === "TIMEOUT") return { text: `❌ ${st}`, cls: "badge-failed", key: "failed" };
  if (st === "STOPPED") return { text: "⏹ 已停止", cls: "", key: "stopped" };
  if (!p.enabled || p.archived) return { text: p.archived ? "📦 已归档" : "⚪ 已暂停", cls: "", key: "disabled" };
  return { text: "⏳ 待执行", cls: "", key: "pending" };
}

async function loadAfOverview() {
  const dateParam = state.afDate ? `?date=${encodeURIComponent(state.afDate)}` : "";
  try {
    const data = await api(`/api/af/overview${dateParam}`);
    state.af = data;
    renderAfOverview();
  } catch (e) {
    if (!String(e.message).includes("密码")) {
      showToast(`读取 Auto-Factory 失败：${e.message}`);
    }
  }
}

function onAfDateChange() {
  state.afDate = document.getElementById("afDateSelect").value;
  loadAfOverview();
}

function renderAfOverview() {
  const d = state.af;
  if (!d) return;
  if (!d.available) {
    document.getElementById("afServerMeta").textContent = d.error || "Auto-Factory 不可用";
    return;
  }

  const report = d.daily_report || {};
  const projects = report.projects || [];
  const activeTasks = d.active_tasks || [];
  const health = d.system_health || {};
  const schedStatus = String(d.launchd_scheduler || "");
  const schedAlive = schedStatus && !schedStatus.includes("not-loaded") && !schedStatus.startsWith("-");

  const relShort = (d.current_release || "").replace(/^releases\//, "");
  document.getElementById("afServerMeta").textContent =
    `UTC ${d.utc_hm || "--"} · 北京 ${d.shanghai_now || "--"} · 版本 ${relShort || "--"}`;

  // Populate UTC date selector
  const dateSel = document.getElementById("afDateSelect");
  const availDates = report.available_dates || [report.utc_date].filter(Boolean);
  const currentDate = state.afDate || report.utc_date || "";
  if (availDates.length > 0) {
    dateSel.innerHTML = availDates
      .map((dt) => `<option value="${escapeHtml(dt)}" ${dt === currentDate ? "selected" : ""}>${escapeHtml(dt)} UTC</option>`)
      .join("");
  }

  // Compute aggregate KPIs
  let enabledCnt = 0, runningCnt = 0, projOk = 0, projFail = 0;
  let acctOk = 0, acctTotal = 0, acctSkip = 0, acctFail = 0;
  const authWarnList = [];

  projects.forEach((p) => {
    if (p.enabled && !p.archived) enabledCnt++;
    if (p.is_running) runningCnt++;
    const st = String(p.status || "").toUpperCase();
    if (st === "SUCCESS") projOk++;
    if (st === "FAILED" || st === "ERROR" || st === "TIMEOUT") projFail++;
    acctOk += Number(p.success || 0);
    acctTotal += Number(p.total || 0);
    acctSkip += Number(p.skipped || 0);
    acctFail += Number(p.failed || 0);
    if (p.auth_warning) authWarnList.push(p);
  });

  document.getElementById("afStatEnabled").textContent = enabledCnt;
  document.getElementById("afStatRunning").textContent = runningCnt;
  document.getElementById("afStatTotalProj").textContent = projects.length;
  document.getElementById("afStatAcctOk").textContent = acctOk;
  document.getElementById("afStatAcctTotal").textContent = acctTotal;
  document.getElementById("afStatAcctSkip").textContent = acctSkip;
  document.getElementById("afStatAcctFail").textContent = acctFail;
  document.getElementById("afStatProjOk").textContent = projOk;
  document.getElementById("afStatProjFail").textContent = projFail;
  document.getElementById("afStatDate").textContent = report.utc_date || "--";
  document.getElementById("afStatAuthWarn").textContent = authWarnList.length;
  document.getElementById("afStatDisk").textContent =
    health.disk_free_gb !== undefined ? `余 ${health.disk_free_gb} GB` : "--";
  document.getElementById("afStatDaemon").textContent =
    schedAlive ? "🟢 守护调度器在线" : "⚠️ 调度器未加载";

  // Update tab label with count
  document.getElementById("tabAfBtn").textContent = `🏭 Auto-Factory（${projects.length} 个项目）`;

  // Auth warning banner
  const authBanner = document.getElementById("afAuthBanner");
  const authListEl = document.getElementById("afAuthBannerList");
  if (authWarnList.length > 0) {
    authBanner.classList.remove("hidden");
    authListEl.innerHTML = authWarnList
      .map((p) => {
        const sample = (p.auth_warning.samples || [])[0] || "检测到疑似登录过期/401日志";
        return `
        <div class="auth-banner-item">
          <div style="min-width:0;">
            <strong>${escapeHtml(p.name)}</strong> <span class="badge">${escapeHtml(p.id)}</span>
            <div class="hint" style="margin-top:3px;word-break:break-all;">${escapeHtml(sample.slice(0, 140))}</div>
          </div>
          <div style="display:flex;gap:6px;flex-shrink:0;">
            <button class="btn btn-sm" onclick="openAfLogModal('${escapeHtml(p.id)}', '${escapeHtml(p.today_log_rel)}', 'auth')">🔍 看日志</button>
            <button class="btn btn-warning btn-sm" onclick="openAfRunModal('${escapeHtml(p.id)}')">⚡ 重跑</button>
          </div>
        </div>`;
      })
      .join("");
  } else {
    authBanner.classList.add("hidden");
  }

  // Active running banner
  const runBanner = document.getElementById("afRunningBanner");
  const runListEl = document.getElementById("afRunningList");
  if (activeTasks.length > 0) {
    runBanner.classList.remove("hidden");
    document.getElementById("afConcurrencyBadge").textContent = `${activeTasks.length} / ${d.max_concurrent_tasks || 5} 并发`;
    runListEl.innerHTML = activeTasks
      .map((a) => `
      <div class="run-row" style="cursor:default;">
        <div>
          <span class="badge badge-running">🏃 运行中</span>
          <strong>${escapeHtml(a.task_id)}</strong>
          <span class="hint">PID ${escapeHtml(a.pid)} · 开始于 ${escapeHtml(a.started_at || "--")}</span>
        </div>
        <div style="display:flex;gap:6px;">
          <button class="btn btn-sm" onclick="openAfLogModal('${escapeHtml(a.task_id)}', 'projects/${escapeHtml(a.task_id)}/${escapeHtml(report.utc_date)}.log', 'all')">📜 实时日志</button>
          <button class="btn btn-danger btn-sm" onclick="stopAfTask('${escapeHtml(a.task_id)}', false)">⏹ 停止</button>
        </div>
      </div>`)
      .join("");
  } else {
    runBanner.classList.add("hidden");
  }

  // Filter projects
  const kw = state.afSearch.trim().toLowerCase();
  const filtered = projects.filter((p) => {
    const st = afStatusMeta(p);
    if (state.afFilter === "running" && !p.is_running) return false;
    if (state.afFilter === "failed" && st.key !== "failed") return false;
    if (state.afFilter === "success" && st.key !== "success") return false;
    if (state.afFilter === "pending" && st.key !== "pending") return false;
    if (state.afFilter === "disabled" && (p.enabled && !p.archived)) return false;
    if (state.afFilter === "auth" && !p.auth_warning) return false;
    if (kw) {
      const hay = `${p.id} ${p.name} ${p.type} ${p.args}`.toLowerCase();
      if (!hay.includes(kw)) return false;
    }
    return true;
  });

  const grid = document.getElementById("afProjectsGrid");
  if (filtered.length === 0) {
    grid.innerHTML = `<div class="section-card" style="grid-column:1/-1;text-align:center;color:var(--text-muted);margin-top:0;">暂无符合筛选条件的项目。</div>`;
  } else {
    grid.innerHTML = filtered.map(renderAfProjectCard).join("");
  }

  // System Logs buttons
  const sysLogs = d.system_logs || [];
  const sysEl = document.getElementById("afSystemLogsList");
  const extraFiles = [
    ...sysLogs,
    { name: "mobile_control.log", rel_path: "mobile_control.log" },
  ];
  const seen = new Set();
  const uniq = extraFiles.filter((f) => {
    const k = f.rel_path || f.name;
    if (!k || seen.has(k)) return false;
    seen.add(k);
    return true;
  });
  sysEl.innerHTML = uniq
    .map((f) => `<button class="btn btn-sm" onclick="openAfLogModal('系统日志', '${escapeHtml(f.rel_path || f.name)}', 'all')">📄 ${escapeHtml(f.name || f.rel_path)}</button>`)
    .join("");
}

function renderAfProjectCard(p) {
  const st = afStatusMeta(p);
  const total = Number(p.total || 0);
  const ok = Number(p.success || 0);
  const skip = Number(p.skipped || 0);
  const fail = Number(p.failed || 0);
  const okPct = total > 0 ? Math.min(100, (ok / total) * 100) : 0;
  const skipPct = total > 0 ? Math.min(100 - okPct, (skip / total) * 100) : 0;
  const failPct = total > 0 ? Math.min(100 - okPct - skipPct, (fail / total) * 100) : 0;

  const bjTime = p.shanghai_time || utcToBeijing(p.utc_time);
  const recentErrs = p.recent_errors || [];
  const cardBorder = p.auth_warning
    ? "status-auth_expired"
    : st.key === "failed"
    ? "status-failed"
    : "";

  return `
  <article class="project-card ${cardBorder} ${p.enabled && !p.archived ? "" : "disabled-card"}">
    <div class="card-header">
      <div class="card-title-wrap">
        <div class="card-title">${escapeHtml(p.name)}</div>
        <div class="card-badges">
          <span class="badge ${st.cls}">${st.text}</span>
          <span class="badge badge-purple">${escapeHtml(p.id)}</span>
          <span class="badge">${escapeHtml(p.type || "python")}</span>
          <span class="badge">⏰ ${escapeHtml(p.utc_time)} UTC (北京 ${escapeHtml(bjTime)})</span>
          ${p.auth_warning ? `<span class="badge badge-auth">🔑 疑似登录异常 (${p.auth_warning.count})</span>` : ""}
        </div>
      </div>
      <label class="checkbox-row" title="启用/暂停每日自动调度">
        <input type="checkbox" ${p.enabled && !p.archived ? "checked" : ""}
          onchange="toggleAfEnabled('${escapeHtml(p.id)}', this.checked)" />
      </label>
    </div>

    ${
      total > 0
        ? `
      <div class="progress-wrap">
        <div class="progress-bar">
          <div class="progress-seg-ok" style="width:${okPct.toFixed(1)}%"></div>
          <div class="progress-seg-skip" style="width:${skipPct.toFixed(1)}%"></div>
          <div class="progress-seg-fail" style="width:${failPct.toFixed(1)}%"></div>
        </div>
        <div class="progress-label">
          <span>✅ 完成 <strong>${ok}</strong> · ⏭ 跳过 ${skip} · ❌ 失败 ${fail} / 共 ${total}</span>
          <span>成功率 ${p.success_rate !== undefined && p.success_rate !== null ? p.success_rate + "%" : "--"}</span>
        </div>
      </div>`
        : `<div class="hint">当日尚无 CSV 账号台账数据（启动次数：${p.launch_count || 0} 次）</div>`
    }

    <div class="card-meta">
      <div>
        今日启动：<strong>${p.launch_count || 0}</strong> 次
        ${p.last_utc_time ? ` · 最近：${escapeHtml(p.last_utc_time)}` : ""}
        ${p.elapsed_sec ? ` · 耗时 ${formatSec(p.elapsed_sec)}` : ""}
      </div>
      <div class="code-chip">${escapeHtml(p.args || "--")}</div>
    </div>

    ${
      recentErrs.length > 0
        ? `<div class="card-summary">${recentErrs.slice(-2).map(escapeHtml).join("<br/>")}</div>`
        : ""
    }

    <div class="card-actions">
      ${
        p.is_running
          ? `
            <button class="btn btn-danger btn-sm" onclick="stopAfTask('${escapeHtml(p.id)}', false)">⏹ 停止</button>
            <button class="btn btn-danger btn-sm" onclick="stopAfTask('${escapeHtml(p.id)}', true)">💀 强杀</button>
          `
          : `
            <button class="btn btn-primary btn-sm" onclick="runAfTask('${escapeHtml(p.id)}')">▶ 立即运行</button>
            <button class="btn btn-sm" onclick="openAfRunModal('${escapeHtml(p.id)}')">⚡ 临时参数</button>
          `
      }
      <button class="btn btn-sm" onclick="openAfLogModal('${escapeHtml(p.id)}', '${escapeHtml(p.today_log_rel)}', 'all')">📜 日志</button>
      ${
        p.auth_warning
          ? `<button class="btn btn-warning btn-sm" onclick="openAfLogModal('${escapeHtml(p.id)}', '${escapeHtml(p.today_log_rel)}', 'auth')">🔑 登录异常</button>`
          : ""
      }
      <button class="btn btn-sm" onclick="openAfEditModal('${escapeHtml(p.id)}')">✏️ 排期/参数</button>
    </div>
  </article>`;
}

async function runAfTask(taskId, overrideArgs = "") {
  try {
    const res = await api(`/api/af/tasks/${encodeURIComponent(taskId)}/run`, {
      method: "POST",
      body: JSON.stringify({ override_args: overrideArgs }),
    });
    showToast(res.message || "已触发运行");
    setTimeout(loadAfOverview, 900);
  } catch (e) {
    showToast(`启动失败：${e.message}`);
  }
}

async function stopAfTask(taskId, force = false) {
  const msg = force
    ? `确定要【强制终止 (SIGKILL)】项目「${taskId}」吗？`
    : `确定要安全停止正在运行的项目「${taskId}」吗？`;
  if (!confirm(msg)) return;
  try {
    const res = await api(`/api/af/tasks/${encodeURIComponent(taskId)}/stop`, {
      method: "POST",
      body: JSON.stringify({ force }),
    });
    showToast(res.message);
    setTimeout(loadAfOverview, 800);
  } catch (e) {
    showToast(`停止失败：${e.message}`);
  }
}

async function toggleAfEnabled(taskId, enabled) {
  try {
    const res = await api(`/api/af/tasks/${encodeURIComponent(taskId)}`, {
      method: "PATCH",
      body: JSON.stringify({ enabled }),
    });
    showToast(res.message);
    loadAfOverview();
  } catch (e) {
    showToast(`更新失败：${e.message}`);
    loadAfOverview();
  }
}

async function restartAfScheduler() {
  if (!confirm("确定要重启 Mac 上的 com.autofactory.scheduler 调度守护进程吗？（不会影响正在跑的子任务以外的逻辑）")) {
    return;
  }
  try {
    const res = await api("/api/af/scheduler/restart", { method: "POST" });
    showToast(res.message);
    setTimeout(loadAfOverview, 1200);
  } catch (e) {
    showToast(`重启失败：${e.message}`);
  }
}

function openAfRunModal(taskId) {
  const p = ((state.af?.daily_report?.projects) || []).find((x) => x.id === taskId);
  if (!p) return;
  document.getElementById("afRunTaskId").value = taskId;
  document.getElementById("afRunModalTitle").textContent = `⚡ 临时参数运行：${p.name} (${taskId})`;
  document.getElementById("afRunOverrideArgs").value = p.args || "";

  const presets = [
    { label: "默认参数", val: p.args || "" },
    { label: "小范围试跑 (1-10)", val: (p.args || "--auto --action daily --range all --workers 3").replace(/--range\s+\S+/, "--range 1-10") },
    { label: "单线程稳定 (workers 1)", val: (p.args || "--auto --action daily --range all --workers 1").replace(/--workers\s+\S+/, "--workers 1") },
    { label: "社交/登录刷新 (social_refresh)", val: "--auto --action social_refresh --range all --workers 10" },
  ];
  document.getElementById("afRunPresets").innerHTML = presets
    .map(
      (pr) => `<button type="button" class="btn btn-sm" onclick="document.getElementById('afRunOverrideArgs').value='${escapeHtml(pr.val).replace(/'/g, "\\'")}'">${escapeHtml(pr.label)}</button>`
    )
    .join("");

  document.getElementById("afRunModal").classList.remove("hidden");
}

async function submitAfOverrideRun() {
  const taskId = document.getElementById("afRunTaskId").value;
  const overrideArgs = document.getElementById("afRunOverrideArgs").value.trim();
  closeModal("afRunModal");
  await runAfTask(taskId, overrideArgs);
}

function updateAfBeijingHint() {
  const hm = document.getElementById("afEditUtcTime").value;
  document.getElementById("afEditBeijingHint").textContent = `对应北京时间：${utcToBeijing(hm)}`;
}

function openAfEditModal(taskId) {
  const p = ((state.af?.daily_report?.projects) || []).find((x) => x.id === taskId);
  if (!p) return;
  document.getElementById("afEditId").value = p.id;
  document.getElementById("afEditModalTitle").textContent = `✏️ 编辑排期与参数：${p.id}`;
  document.getElementById("afEditName").value = p.name || "";
  document.getElementById("afEditUtcTime").value = p.utc_time || "02:00";
  document.getElementById("afEditTimeout").value = p.timeout_minutes || 180;
  document.getElementById("afEditRetry").value = p.retry ?? 0;
  document.getElementById("afEditEnabled").checked = Boolean(p.enabled && !p.archived);
  document.getElementById("afEditArchived").checked = Boolean(p.archived);
  document.getElementById("afEditArgs").value = p.args || "";
  updateAfBeijingHint();
  document.getElementById("afEditModal").classList.remove("hidden");
}

async function saveAfTaskConfig() {
  const taskId = document.getElementById("afEditId").value;
  const payload = {
    name: document.getElementById("afEditName").value.trim(),
    utc_time: document.getElementById("afEditUtcTime").value.trim(),
    timeout_minutes: Number(document.getElementById("afEditTimeout").value) || 180,
    retry: Number(document.getElementById("afEditRetry").value) || 0,
    enabled: document.getElementById("afEditEnabled").checked,
    archived: document.getElementById("afEditArchived").checked,
    args: document.getElementById("afEditArgs").value.trim(),
  };
  try {
    const res = await api(`/api/af/tasks/${encodeURIComponent(taskId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
    showToast(res.message);
    closeModal("afEditModal");
    loadAfOverview();
  } catch (e) {
    showToast(`保存失败：${e.message}`);
  }
}

async function resetAfTodayState() {
  const taskId = document.getElementById("afEditId").value;
  if (!confirm(`确定清除「${taskId}」今天的已跑记录吗？\n清除后如果当前 UTC 时间已超过排期，调度器将在 20 秒内重新触发它。`)) {
    return;
  }
  try {
    const res = await api(`/api/af/tasks/${encodeURIComponent(taskId)}/reset-today`, { method: "POST" });
    showToast(res.message);
    closeModal("afEditModal");
    loadAfOverview();
  } catch (e) {
    showToast(e.message);
  }
}

async function openAfLogModal(label, defaultRelPath, defaultLevel = "all") {
  clearInterval(state.afLogTimer);
  document.getElementById("afLogModalTitle").textContent = `📜 日志：${label}`;
  document.getElementById("afLogLevel").value = defaultLevel;
  document.getElementById("afLogQuery").value = "";

  // Populate selectable log files (this project's logs + system logs)
  const projLogsMap = state.af?.project_logs || {};
  const projFiles = projLogsMap[label] || [];
  const allOptions = [];
  if (defaultRelPath) {
    allOptions.push({ name: defaultRelPath, rel_path: defaultRelPath });
  }
  projFiles.forEach((f) => {
    const rp = f.rel_path || f.name;
    if (rp && !allOptions.some((o) => o.rel_path === rp)) {
      allOptions.push({ name: rp, rel_path: rp });
    }
  });
  (state.af?.system_logs || []).forEach((f) => {
    const rp = f.rel_path || f.name;
    if (rp && !allOptions.some((o) => o.rel_path === rp)) {
      allOptions.push({ name: `系统/${f.name || rp}`, rel_path: rp });
    }
  });

  const sel = document.getElementById("afLogFileSelect");
  sel.innerHTML = allOptions
    .map((o) => `<option value="${escapeHtml(o.rel_path)}">${escapeHtml(o.name)}</option>`)
    .join("");
  if (defaultRelPath) sel.value = defaultRelPath;

  document.getElementById("afLogModal").classList.remove("hidden");
  await refreshAfLog();

  // Auto-refresh log every 3s while modal is open
  state.afLogTimer = setInterval(() => {
    if (!document.getElementById("afLogModal").classList.contains("hidden")) {
      refreshAfLog(true);
    }
  }, 3000);
}

async function refreshAfLog(silent = false) {
  const relPath = document.getElementById("afLogFileSelect").value;
  if (!relPath) return;
  const level = document.getElementById("afLogLevel").value;
  const lines = document.getElementById("afLogLines").value;
  const q = document.getElementById("afLogQuery").value.trim();

  try {
    const res = await api(
      `/api/af/logs/tail?path=${encodeURIComponent(relPath)}&lines=${lines}&level=${encodeURIComponent(level)}&q=${encodeURIComponent(q)}`
    );
    document.getElementById("afLogMeta").textContent = res.exists
      ? `文件：${res.rel_path} · 大小：${(res.size_bytes / 1024).toFixed(1)} KB · 级别：${res.level}`
      : `日志文件尚未生成：${res.rel_path}`;
    const box = document.getElementById("afLogBox");
    const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    box.textContent = res.content || "(无匹配日志输出)";
    if (!silent || nearBottom) {
      box.scrollTop = box.scrollHeight;
    }
  } catch (e) {
    if (!silent) showToast(`读取日志失败：${e.message}`);
  }
}

function closeAfLogModal() {
  clearInterval(state.afLogTimer);
  closeModal("afLogModal");
}

function copyAfLog() {
  navigator.clipboard.writeText(document.getElementById("afLogBox").textContent).then(() => showToast("日志已复制"));
}

// ============================================================
// VIEW 2: STANDALONE EXTENSION HUB
// ============================================================

function statusMeta(status, isRunning) {
  if (isRunning || status === "running") return { text: "🟢 运行中", cls: "badge-running" };
  if (status === "auth_expired") return { text: "🔑 登录过期", cls: "badge-auth" };
  if (status === "success") return { text: "✅ 正常", cls: "badge-success" };
  if (status === "failed") return { text: "❌ 失败", cls: "badge-failed" };
  if (status === "stopped" || status === "cancelled") return { text: "⏹ 已停止", cls: "" };
  return { text: "⏳ 待机", cls: "" };
}

function modeMeta(p) {
  if (p.mode === "daemon") return "♾️ 24h常驻";
  if (p.mode === "manual") return "👆 手动";
  return `⏰ ${p.cron_expr}`;
}

async function loadDashboard() {
  const includeArchived = state.filter === "archived";
  const dateParam = state.date ? `date=${encodeURIComponent(state.date)}&` : "";
  try {
    const data = await api(`/api/dashboard?${dateParam}include_archived=${includeArchived}`);
    state.dashboard = data;
    if (!state.date) {
      state.date = data.date;
      document.getElementById("datePicker").value = data.date;
    }
    renderDashboard();
  } catch (e) {
    if (!String(e.message).includes("密码")) {
      showToast(`加载失败：${e.message}`);
    }
  }
}

function renderDashboard() {
  const d = state.dashboard;
  if (!d) return;

  document.getElementById("serverMeta").textContent =
    `Mac 时间 ${formatTime(d.server_time)} · 扩展项目目录 ${d.projects_dir}`;
  document.getElementById("statEnabled").textContent = d.summary.enabled_projects;
  document.getElementById("statRunning").textContent = d.summary.running_now;
  document.getElementById("statTotal").textContent = d.summary.total_projects;
  document.getElementById("statDayRuns").textContent = d.summary.day_total_runs;
  document.getElementById("statDateLabel").textContent = d.date;
  document.getElementById("statDaySuccess").textContent = d.summary.day_success_runs;
  document.getElementById("statAuthExpired").textContent = d.summary.auth_expired_count;
  document.getElementById("statFailed").textContent = d.summary.failed_count;

  const banner = document.getElementById("authExpiredBanner");
  const expiredList = document.getElementById("authExpiredList");
  if (d.auth_expired_projects && d.auth_expired_projects.length > 0) {
    banner.classList.remove("hidden");
    expiredList.innerHTML = d.auth_expired_projects
      .map(
        (p) => `
      <div class="auth-banner-item">
        <div>
          <strong>${escapeHtml(p.name)}</strong>
          <div class="hint">${escapeHtml(p.last_summary || "登录状态已过期")}</div>
        </div>
        <button class="btn btn-warning btn-sm" onclick="openAuthModal(${p.id})">🔑 更新凭证 / 重登</button>
      </div>`
      )
      .join("");
  } else {
    banner.classList.add("hidden");
    expiredList.innerHTML = "";
  }

  const kw = state.search.trim().toLowerCase();
  const filtered = d.projects.filter((p) => {
    if (state.filter === "archived") {
      if (!p.archived) return false;
    } else if (p.archived) {
      return false;
    }
    if (state.filter === "auth_expired" && p.last_status !== "auth_expired") return false;
    if (state.filter === "failed" && p.last_status !== "failed") return false;
    if (state.filter === "running" && !p.is_running) return false;
    if (state.filter === "cron" && p.mode !== "cron") return false;
    if (state.filter === "daemon" && p.mode !== "daemon") return false;
    if (kw) {
      const hay = `${p.name} ${p.category} ${p.description} ${p.workdir}`.toLowerCase();
      if (!hay.includes(kw)) return false;
    }
    return true;
  });

  const grid = document.getElementById("projectsGrid");
  if (filtered.length === 0) {
    grid.innerHTML = `<div class="section-card" style="grid-column:1/-1;text-align:center;color:var(--text-muted);margin-top:0;">暂无符合条件的独立扩展项目，点击右上角「➕ 新增项目」即可快速添加。</div>`;
  } else {
    grid.innerHTML = filtered.map(renderProjectCard).join("");
  }

  const runsEl = document.getElementById("recentRunsList");
  if (!d.recent_runs || d.recent_runs.length === 0) {
    runsEl.innerHTML = `<div class="hint">该日期暂无执行记录。</div>`;
  } else {
    runsEl.innerHTML = d.recent_runs
      .map((r) => {
        const st = statusMeta(r.status, r.status === "running");
        return `
        <div class="run-row" onclick="openLogModal(${r.project_id}, ${r.id})">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span class="badge ${st.cls}">${st.text}</span>
            <strong>${escapeHtml(r.project_name)}</strong>
            <span class="hint">[${escapeHtml(r.trigger_type)}] ${escapeHtml(r.summary || "")}</span>
          </div>
          <div class="hint">${formatTime(r.started_at)} · ${formatDuration(r.duration_ms)}</div>
        </div>`;
      })
      .join("");
  }
}

function renderProjectCard(p) {
  const st = statusMeta(p.last_status, p.is_running);
  const ts = p.today_stats || { total_runs: 0, success_runs: 0, failed_runs: 0, auth_expired_runs: 0 };
  const hasGit = Boolean(p.git_repo_url);
  const isExpired = p.last_status === "auth_expired";

  return `
  <article class="project-card status-${escapeHtml(p.last_status)} ${p.enabled ? "" : "disabled-card"}">
    <div class="card-header">
      <div class="card-title-wrap">
        <div class="card-title">${escapeHtml(p.name)}</div>
        <div class="card-badges">
          <span class="badge ${st.cls}">${st.text}</span>
          <span class="badge badge-purple">${escapeHtml(p.category || "默认")}</span>
          <span class="badge">${escapeHtml(modeMeta(p))}</span>
          ${!p.enabled ? '<span class="badge">⏸ 已暂停</span>' : ""}
          ${p.archived ? '<span class="badge">📦 已归档</span>' : ""}
        </div>
      </div>
      <label class="checkbox-row" title="启用/暂停调度">
        <input type="checkbox" ${p.enabled ? "checked" : ""} onchange="toggleProjectEnabled(${p.id}, this.checked)" />
      </label>
    </div>

    ${p.description ? `<div class="hint">${escapeHtml(p.description)}</div>` : ""}

    <div class="card-meta">
      <div>当日运行：<strong>${ts.total_runs}</strong> 次（✅ ${ts.success_runs} / ❌ ${ts.failed_runs} / 🔑 ${ts.auth_expired_runs}）</div>
      <div>
        最近运行：${formatTime(p.last_run_at)} (${formatDuration(p.last_duration_ms)})
        ${p.next_run_at ? ` · 下次：${formatTime(p.next_run_at)}` : ""}
      </div>
      <div>
        目录：<code>${escapeHtml(p.workdir)}</code> ${p.workdir_exists ? "" : '<span style="color:#fca5a5;">(目录不存在)</span>'}
        ${p.last_sync_status ? ` · Git: ${escapeHtml(p.last_sync_status)}` : ""}
      </div>
    </div>

    ${p.last_summary ? `<div class="card-summary">${escapeHtml(p.last_summary)}</div>` : ""}

    <div class="card-actions">
      ${
        p.is_running
          ? `<button class="btn btn-danger btn-sm" onclick="stopProject(${p.id})">⏹ 停止</button>`
          : `<button class="btn btn-primary btn-sm" onclick="runProject(${p.id})">▶ ${p.mode === "daemon" ? "启动" : "运行"}</button>`
      }
      <button class="btn ${isExpired ? "btn-warning" : ""} btn-sm" onclick="openAuthModal(${p.id})">🔑 凭证/重登</button>
      <button class="btn btn-sm" onclick="openLogModal(${p.id})">📜 日志</button>
      ${hasGit ? `<button class="btn btn-sm" onclick="syncProject(${p.id})">🔄 同步Git</button>` : ""}
      <button class="btn btn-sm" onclick="openProjectModal(${p.id})">✏️ 编辑</button>
      <button class="btn btn-sm" onclick="toggleArchive(${p.id}, ${!p.archived})">${p.archived ? "♻️ 恢复" : "📦 归档"}</button>
      <button class="btn btn-danger btn-sm" onclick="deleteProject(${p.id}, '${escapeHtml(p.name)}')">🗑</button>
    </div>
  </article>`;
}

async function runProject(id) {
  try {
    const res = await api(`/api/projects/${id}/run`, { method: "POST" });
    showToast(res.message || "已启动");
    setTimeout(loadDashboard, 500);
  } catch (e) {
    showToast(e.message);
  }
}

async function stopProject(id) {
  try {
    const res = await api(`/api/projects/${id}/stop`, { method: "POST" });
    showToast(res.message || "已停止");
    loadDashboard();
  } catch (e) {
    showToast(e.message);
  }
}

async function toggleProjectEnabled(id, enabled) {
  try {
    await api(`/api/projects/${id}`, { method: "PUT", body: JSON.stringify({ enabled }) });
    showToast(enabled ? "已启用调度" : "已暂停调度");
    loadDashboard();
  } catch (e) {
    showToast(e.message);
    loadDashboard();
  }
}

async function toggleArchive(id, archived) {
  try {
    await api(`/api/projects/${id}`, {
      method: "PUT",
      body: JSON.stringify({ archived, enabled: archived ? false : true }),
    });
    showToast(archived ? "已归档暂停" : "已从归档恢复");
    loadDashboard();
  } catch (e) {
    showToast(e.message);
  }
}

async function deleteProject(id, name) {
  if (!confirm(`确定删除独立项目「${name}」吗？\n\n会停止调度并删除运行记录，但会保留硬盘上的源代码目录。`)) {
    return;
  }
  try {
    const res = await api(`/api/projects/${id}`, { method: "DELETE" });
    showToast(res.message);
    loadDashboard();
  } catch (e) {
    showToast(e.message);
  }
}

async function syncProject(id) {
  showToast("正在拉取最新 Git 代码...");
  try {
    const res = await api(`/api/projects/${id}/sync`, { method: "POST" });
    showToast(`${res.ok ? "✅" : "❌"} ${res.message}`);
    loadDashboard();
  } catch (e) {
    showToast(`同步失败：${e.message}`);
  }
}

async function syncAllGit() {
  const btn = document.getElementById("btnSyncAll");
  btn.disabled = true;
  showToast("正在同步全部 Git 项目...");
  try {
    const res = await api("/api/projects/sync-all", { method: "POST" });
    const updated = (res.results || []).filter((r) => r.changed).length;
    showToast(`同步完成：共检查 ${res.count} 个仓库，更新了 ${updated} 个`);
    loadDashboard();
  } catch (e) {
    showToast(`同步失败：${e.message}`);
  } finally {
    btn.disabled = false;
  }
}

function toggleCronField() {
  const mode = document.getElementById("pmMode").value;
  document.getElementById("pmCronWrap").classList.toggle("hidden", mode !== "cron");
}

function setCron(expr) {
  document.getElementById("pmCron").value = expr;
}

async function openProjectModal(projectId = null) {
  document.getElementById("pmId").value = projectId || "";
  if (!projectId) {
    document.getElementById("projectModalTitle").textContent = "➕ 新增独立自动化项目";
    document.getElementById("pmName").value = "";
    document.getElementById("pmCategory").value = "默认";
    document.getElementById("pmDescription").value = "";
    document.getElementById("pmMode").value = "cron";
    document.getElementById("pmCron").value = "0 9 * * *";
    document.getElementById("pmWorkdir").value = "";
    document.getElementById("pmCommand").value = "uv run main.py";
    document.getElementById("pmTimeout").value = "600";
    document.getElementById("pmGitUrl").value = "";
    document.getElementById("pmGitBranch").value = "main";
    document.getElementById("pmGitRoot").value = "";
    document.getElementById("pmPostSync").value = "";
    document.getElementById("pmAutoSync").checked = false;
    document.getElementById("pmAuthCode").value = "41";
    document.getElementById("pmAuthPattern").value = "";
    document.getElementById("pmReloginCmd").value = "";
    document.getElementById("pmQrPath").value = "";
    document.getElementById("pmEnabled").checked = true;
  } else {
    const p = await api(`/api/projects/${projectId}`);
    document.getElementById("projectModalTitle").textContent = `✏️ 编辑项目：${p.name}`;
    document.getElementById("pmName").value = p.name;
    document.getElementById("pmCategory").value = p.category || "默认";
    document.getElementById("pmDescription").value = p.description || "";
    document.getElementById("pmMode").value = p.mode;
    document.getElementById("pmCron").value = p.cron_expr || "0 9 * * *";
    document.getElementById("pmWorkdir").value = p.workdir;
    document.getElementById("pmCommand").value = p.command;
    document.getElementById("pmTimeout").value = p.timeout_seconds;
    document.getElementById("pmGitUrl").value = p.git_repo_url || "";
    document.getElementById("pmGitBranch").value = p.git_branch || "main";
    document.getElementById("pmGitRoot").value = p.git_root || "";
    document.getElementById("pmPostSync").value = p.post_sync_command || "";
    document.getElementById("pmAutoSync").checked = Boolean(p.auto_sync_before_run);
    document.getElementById("pmAuthCode").value = p.auth_expired_exit_code || 41;
    document.getElementById("pmAuthPattern").value = p.auth_expired_pattern || "";
    document.getElementById("pmReloginCmd").value = p.relogin_command || "";
    document.getElementById("pmQrPath").value = p.qr_image_path || "";
    document.getElementById("pmEnabled").checked = Boolean(p.enabled);
  }
  toggleCronField();
  document.getElementById("projectModal").classList.remove("hidden");
}

async function saveProject() {
  const id = document.getElementById("pmId").value;
  const payload = {
    name: document.getElementById("pmName").value.trim(),
    category: document.getElementById("pmCategory").value.trim() || "默认",
    description: document.getElementById("pmDescription").value.trim(),
    mode: document.getElementById("pmMode").value,
    cron_expr: document.getElementById("pmCron").value.trim(),
    workdir: document.getElementById("pmWorkdir").value.trim(),
    command: document.getElementById("pmCommand").value.trim(),
    timeout_seconds: Number(document.getElementById("pmTimeout").value) || 600,
    git_repo_url: document.getElementById("pmGitUrl").value.trim(),
    git_branch: document.getElementById("pmGitBranch").value.trim() || "main",
    git_root: document.getElementById("pmGitRoot").value.trim(),
    post_sync_command: document.getElementById("pmPostSync").value.trim(),
    auto_sync_before_run: document.getElementById("pmAutoSync").checked,
    auth_expired_exit_code: Number(document.getElementById("pmAuthCode").value) || 41,
    auth_expired_pattern: document.getElementById("pmAuthPattern").value.trim(),
    relogin_command: document.getElementById("pmReloginCmd").value.trim(),
    qr_image_path: document.getElementById("pmQrPath").value.trim(),
    enabled: document.getElementById("pmEnabled").checked,
  };
  if (!payload.name || !payload.workdir || !payload.command) {
    showToast("请填写项目名称、项目目录和启动命令");
    return;
  }
  try {
    if (id) {
      await api(`/api/projects/${id}`, { method: "PUT", body: JSON.stringify(payload) });
      showToast("项目配置已更新");
    } else {
      await api("/api/projects", { method: "POST", body: JSON.stringify(payload) });
      showToast("已新增项目并加入调度");
    }
    closeModal("projectModal");
    loadDashboard();
  } catch (e) {
    showToast(`保存失败：${e.message}`);
  }
}

function addSecretRow(key = "", val = "") {
  const container = document.getElementById("secretsContainer");
  const row = document.createElement("div");
  row.className = "secret-row";
  row.innerHTML = `
    <input class="sec-key" placeholder="变量名（如 COOKIE）" value="${escapeHtml(key)}"
      style="background:#1e293b;border:1px solid #263248;border-radius:8px;padding:8px 10px;color:#fff;font-size:13px;" />
    <input class="sec-val" placeholder="粘贴 Cookie / Token 值" value="${escapeHtml(val)}"
      style="background:#1e293b;border:1px solid #263248;border-radius:8px;padding:8px 10px;color:#fff;font-size:13px;" />
    <button type="button" class="btn btn-danger btn-sm" onclick="this.parentElement.remove()">删</button>`;
  container.appendChild(row);
}

function switchAuthTab(tab) {
  const isCookie = tab === "cookie";
  document.getElementById("authTabCookie").classList.toggle("hidden", !isCookie);
  document.getElementById("authTabQr").classList.toggle("hidden", isCookie);
  document.getElementById("authCookieFooter").classList.toggle("hidden", !isCookie);
  document.getElementById("authTabCookieBtn").classList.toggle("active", isCookie);
  document.getElementById("authTabQrBtn").classList.toggle("active", !isCookie);
  if (!isCookie) refreshQrPreview();
}

async function openAuthModal(projectId) {
  try {
    const p = await api(`/api/projects/${projectId}?reveal_secrets=1`);
    document.getElementById("amProjectId").value = p.id;
    document.getElementById("authModalTitle").textContent = `🔑 凭证与重登：${p.name}`;

    const container = document.getElementById("secretsContainer");
    container.innerHTML = "";
    const entries = Object.entries(p.secrets || {});
    if (entries.length === 0) addSecretRow("COOKIE", "");
    else entries.forEach(([k, v]) => addSecretRow(k, v));

    document.getElementById("amFilePath").value = p.auth_file_path || "";
    document.getElementById("amFileContent").value = p.auth_file_content || "";

    const reloginBtn = document.getElementById("btnTriggerRelogin");
    const reloginInfo = document.getElementById("amReloginInfo");
    if (p.relogin_command) {
      reloginBtn.disabled = false;
      reloginInfo.textContent = `重登命令：${p.relogin_command}` + (p.qr_image_path ? ` · 二维码路径：${p.qr_image_path}` : "");
    } else {
      reloginBtn.disabled = true;
      reloginInfo.textContent = "该项目尚未配置重登脚本（relogin_command），可直接使用左侧标签页粘贴新 Cookie/Token。";
    }
    document.getElementById("reloginLogBox").textContent = "点击上方「运行重登脚本」开始...";
    document.getElementById("qrPreviewWrap").classList.add("hidden");

    switchAuthTab("cookie");
    document.getElementById("authModal").classList.remove("hidden");
  } catch (e) {
    showToast(e.message);
  }
}

function closeAuthModal() {
  clearInterval(state.reloginPollTimer);
  closeModal("authModal");
}

async function saveAuth(rerunAfterSave) {
  const projectId = document.getElementById("amProjectId").value;
  const secrets = {};
  document.querySelectorAll("#secretsContainer .secret-row").forEach((row) => {
    const k = row.querySelector(".sec-key").value.trim();
    const v = row.querySelector(".sec-val").value;
    if (k) secrets[k] = v;
  });
  const payload = {
    secrets,
    auth_file_path: document.getElementById("amFilePath").value.trim(),
    auth_file_content: document.getElementById("amFileContent").value,
    rerun_after_save: rerunAfterSave,
  };
  try {
    const res = await api(`/api/projects/${projectId}/auth`, { method: "PUT", body: JSON.stringify(payload) });
    showToast(res.message);
    closeAuthModal();
    setTimeout(loadDashboard, 600);
  } catch (e) {
    showToast(`保存失败：${e.message}`);
  }
}

async function triggerRelogin() {
  const projectId = document.getElementById("amProjectId").value;
  try {
    const res = await api(`/api/projects/${projectId}/relogin`, { method: "POST" });
    showToast(res.message);
    clearInterval(state.reloginPollTimer);
    setTimeout(refreshQrPreview, 700);
    state.reloginPollTimer = setInterval(refreshQrPreview, 2000);
  } catch (e) {
    showToast(e.message);
  }
}

async function refreshQrPreview() {
  const projectId = document.getElementById("amProjectId").value;
  if (!projectId) return;
  try {
    const p = await api(`/api/projects/${projectId}`);
    const qrWrap = document.getElementById("qrPreviewWrap");
    if (p.qr_available) {
      document.getElementById("qrPreviewImg").src = `/api/projects/${projectId}/qr?t=${Date.now()}`;
      qrWrap.classList.remove("hidden");
    }
    const runs = await api(`/api/runs?project_id=${projectId}&limit=5`);
    const reloginRun = runs.find((r) => r.trigger_type === "relogin") || runs[0];
    if (reloginRun) {
      const logRes = await api(`/api/runs/${reloginRun.id}/log`);
      document.getElementById("reloginLogBox").textContent = logRes.log || "(暂无输出)";
      if (reloginRun.status !== "running") {
        clearInterval(state.reloginPollTimer);
        loadDashboard();
      }
    }
  } catch {
    // ignore transient poll errors
  }
}

async function openLogModal(projectId, selectedRunId = null) {
  try {
    const runs = await api(`/api/runs?project_id=${projectId}&limit=25`);
    const select = document.getElementById("logRunSelect");
    document.getElementById("logModalTitle").textContent = runs[0] ? `📜 运行日志：${runs[0].project_name}` : "📜 运行日志";
    if (runs.length === 0) {
      select.innerHTML = `<option value="">暂无运行记录</option>`;
      document.getElementById("logRunMeta").textContent = "";
      document.getElementById("logContentBox").textContent = "该项目还没有运行过。";
    } else {
      select.innerHTML = runs
        .map((r) => {
          const st = statusMeta(r.status, r.status === "running").text;
          return `<option value="${r.id}">${st} #${r.id} · ${formatTime(r.started_at)} · [${r.trigger_type}] · ${formatDuration(r.duration_ms)}</option>`;
        })
        .join("");
      if (selectedRunId) select.value = String(selectedRunId);
      await loadSelectedRunLog();
    }
    document.getElementById("logModal").classList.remove("hidden");
  } catch (e) {
    showToast(e.message);
  }
}

async function loadSelectedRunLog() {
  clearInterval(state.logPollTimer);
  const runId = document.getElementById("logRunSelect").value;
  if (!runId) return;
  const fetchOnce = async () => {
    const res = await api(`/api/runs/${runId}/log`);
    const r = res.run;
    document.getElementById("logRunMeta").textContent =
      `状态：${statusMeta(r.status, r.status === "running").text} · 退出码：${r.exit_code ?? "--"} · 耗时：${formatDuration(r.duration_ms)} · 摘要：${r.summary || "--"}`;
    document.getElementById("logContentBox").textContent = res.log || "(无输出)";
    if (r.status !== "running") clearInterval(state.logPollTimer);
  };
  await fetchOnce();
  state.logPollTimer = setInterval(fetchOnce, 2000);
}

function closeLogModal() {
  clearInterval(state.logPollTimer);
  closeModal("logModal");
}

function copyCurrentLog() {
  navigator.clipboard.writeText(document.getElementById("logContentBox").textContent).then(() => showToast("日志已复制"));
}

// Settings Modal
async function openSettingsModal() {
  try {
    const s = await api("/api/settings");
    document.getElementById("stPanelUrl").value = s.panel_url || "";
    document.getElementById("stPanelPassword").value = s.panel_password || "";
    document.getElementById("stAutoGitMins").value = s.auto_git_sync_minutes || "0";
    document.getElementById("stDailyTime").value = s.daily_report_time || "21:00";
    document.getElementById("stRetention").value = s.log_retention_days || "14";
    document.getElementById("stDailyEnabled").checked = s.daily_report_enabled === "true";
    document.getElementById("stNotifyAuth").checked = s.notify_on_auth_expired === "true";
    document.getElementById("stNotifyFail").checked = s.notify_on_failure === "true";
    document.getElementById("stBark").value = s.bark_url || "";
    document.getElementById("stFeishu").value = s.feishu_webhook || "";
    document.getElementById("stWecom").value = s.wecom_webhook || "";
    document.getElementById("stDingtalk").value = s.dingtalk_webhook || "";
    document.getElementById("stTgToken").value = s.telegram_bot_token || "";
    document.getElementById("stTgChat").value = s.telegram_chat_id || "";
    document.getElementById("stCustom").value = s.custom_webhook || "";
    document.getElementById("settingsModal").classList.remove("hidden");
  } catch (e) {
    showToast(e.message);
  }
}

async function saveSettings() {
  const payload = {
    panel_url: document.getElementById("stPanelUrl").value.trim(),
    panel_password: document.getElementById("stPanelPassword").value.trim(),
    auto_git_sync_minutes: document.getElementById("stAutoGitMins").value,
    daily_report_time: document.getElementById("stDailyTime").value.trim() || "21:00",
    log_retention_days: document.getElementById("stRetention").value,
    daily_report_enabled: document.getElementById("stDailyEnabled").checked,
    notify_on_auth_expired: document.getElementById("stNotifyAuth").checked,
    notify_on_failure: document.getElementById("stNotifyFail").checked,
    bark_url: document.getElementById("stBark").value.trim(),
    feishu_webhook: document.getElementById("stFeishu").value.trim(),
    wecom_webhook: document.getElementById("stWecom").value.trim(),
    dingtalk_webhook: document.getElementById("stDingtalk").value.trim(),
    telegram_bot_token: document.getElementById("stTgToken").value.trim(),
    telegram_chat_id: document.getElementById("stTgChat").value.trim(),
    custom_webhook: document.getElementById("stCustom").value.trim(),
  };
  try {
    await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
    showToast("设置已保存并立即生效");
    closeModal("settingsModal");
  } catch (e) {
    showToast(`保存失败：${e.message}`);
  }
}

async function sendTestNotify() {
  try {
    const res = await api("/api/notifications/test", { method: "POST" });
    const count = Object.keys(res.channels || {}).length;
    showToast(count > 0 ? `测试推送已发往 ${count} 个通道` : "请先保存至少一个推送通道再测试");
  } catch (e) {
    showToast(e.message);
  }
}

async function sendDailyReportNow() {
  try {
    const res = await api("/api/notifications/daily-report", { method: "POST" });
    alert(`${res.title}\n\n${res.body}`);
  } catch (e) {
    showToast(e.message);
  }
}

// Event listeners
document.getElementById("afFilterTabs").addEventListener("click", (e) => {
  const btn = e.target.closest(".tab-btn");
  if (!btn) return;
  document.querySelectorAll("#afFilterTabs .tab-btn").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  state.afFilter = btn.dataset.filter;
  renderAfOverview();
});

document.getElementById("afSearchInput").addEventListener("input", (e) => {
  state.afSearch = e.target.value;
  renderAfOverview();
});

document.getElementById("filterTabs").addEventListener("click", (e) => {
  const btn = e.target.closest(".tab-btn");
  if (!btn) return;
  document.querySelectorAll("#filterTabs .tab-btn").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  state.filter = btn.dataset.filter;
  loadDashboard();
});

document.getElementById("searchInput").addEventListener("input", (e) => {
  state.search = e.target.value;
  renderDashboard();
});

document.getElementById("datePicker").addEventListener("change", (e) => {
  state.date = e.target.value;
  loadDashboard();
});

document.getElementById("lockPasswordInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter") submitLockLogin();
});

// Boot into Auto-Factory Control Plane
loadAfOverview();
setInterval(() => {
  if (document.visibilityState === "visible") {
    refreshCurrentView();
  }
}, 8000);
