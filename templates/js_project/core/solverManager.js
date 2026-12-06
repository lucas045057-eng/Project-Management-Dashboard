"use strict";
/**
 * 按需拉起 + 空闲自动关闭 + 云端兜底打码管理器 (core/solverManager.js)
 */

const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawn, execFileSync } = require("child_process");
const { defaultSolverConfig, deepMergeConfig } = require("./configLoader");

function isPidAlive(pid) {
  if (!pid || Number(pid) <= 0) return false;
  try {
    process.kill(Number(pid), 0);
    return true;
  } catch (err) {
    return err && err.code === "EPERM";
  }
}

function terminateProcessTree(pid) {
  if (!pid || Number(pid) <= 0) return;
  if (process.platform === "win32") {
    try {
      execFileSync("taskkill", ["/F", "/T", "/PID", String(pid)], { stdio: "ignore" });
      return;
    } catch {}
  }
  try {
    process.kill(Number(pid), "SIGTERM");
  } catch {}
}

class SolverManager {
  constructor(solverCfg = {}, opts = {}) {
    this.cfg = deepMergeConfig(defaultSolverConfig(), solverCfg || {});
    this.enabled = Boolean(this.cfg.enabled !== false);
    this.local = this.cfg.local || {};
    this.online = this.cfg.online || {};
    this.localUrl = String(this.local.url || "http://127.0.0.1:3000").replace(/\/+$/, "");
    this.runtimeFile = opts.runtimeFile || path.join(os.tmpdir(), "autofactory_solver_runtime.json");
    this.searchRoot = path.resolve(opts.searchRoot || process.cwd());
    this.watchdogIntervalMs = Math.max(50, Number(opts.watchdogIntervalMs || 15000));
    this.leaseId = `${process.pid}_${Math.random().toString(16).slice(2, 10)}`;
    this.leaseActive = false;
    this.externalInstance = false;
    this.lastActivityTs = 0;
    this.closed = false;
    this._timer = null;

    process.once("exit", () => this.close());
  }

  _readRuntime() {
    if (!fs.existsSync(this.runtimeFile)) {
      return { pid: null, managed_by_factory: false, leases: {}, last_activity_ts: 0 };
    }
    try {
      const data = JSON.parse(fs.readFileSync(this.runtimeFile, "utf8"));
      return { pid: null, managed_by_factory: false, leases: {}, last_activity_ts: 0, ...data };
    } catch {
      return { pid: null, managed_by_factory: false, leases: {}, last_activity_ts: 0 };
    }
  }

  _writeRuntime(data) {
    fs.mkdirSync(path.dirname(this.runtimeFile), { recursive: true });
    const tmp = `${this.runtimeFile}.${process.pid}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(data, null, 2), "utf8");
    fs.renameSync(tmp, this.runtimeFile);
  }

  _pruneDeadLeases(state) {
    const alive = {};
    for (const [k, info] of Object.entries(state.leases || {})) {
      const pid = Number(info?.pid || 0);
      if (pid === process.pid || isPidAlive(pid)) alive[k] = info;
    }
    state.leases = alive;
    return state;
  }

  touchActivity() {
    const now = Date.now() / 1000;
    this.lastActivityTs = now;
    const state = this._pruneDeadLeases(this._readRuntime());
    if (this.leaseActive) state.leases[this.leaseId] = { pid: process.pid, ts: now };
    state.last_activity_ts = Math.max(Number(state.last_activity_ts || 0), now);
    this._writeRuntime(state);
  }

  async isLocalReady() {
    try {
      const res = await fetch(`${this.localUrl}/`, { signal: AbortSignal.timeout(2500) });
      return res.status < 500;
    } catch {
      return false;
    }
  }

  _resolveSolverDir() {
    const cands = [];
    if (process.env.AUTO_FACTORY_LOCAL_SOLVER_DIR) {
      cands.push(process.env.AUTO_FACTORY_LOCAL_SOLVER_DIR);
    }
    if (process.platform === "win32" && this.local.windows_dir) {
      cands.push(this.local.windows_dir);
    } else if (process.platform !== "win32" && this.local.mac_dir) {
      cands.push(this.local.mac_dir.replace(/^~(?=$|[\\/])/, os.homedir()));
    }
    let cur = this.searchRoot;
    for (let i = 0; i < 5; i++) {
      cands.push(path.join(cur, "cf本地打码", "cf-clearance-scraper-main"));
      cands.push(path.join(cur, "cf-clearance-scraper-main"));
      cands.push(path.join(cur, "shared", "cf-clearance-scraper-main"));
      const parent = path.dirname(cur);
      if (!parent || parent === cur) break;
      cur = parent;
    }
    return cands.find((c) => c && fs.existsSync(c) && fs.statSync(c).isDirectory()) || null;
  }

  _startWatchdog() {
    if (this._timer) return;
    const idleSec = Number(this.local.idle_shutdown_seconds ?? 300);
    if (idleSec <= 0) return;
    this._timer = setInterval(() => {
      if (this.closed) return;
      const state = this._pruneDeadLeases(this._readRuntime());
      if (!state.managed_by_factory || !state.pid) {
        this._writeRuntime(state);
        return;
      }
      const last = Math.max(Number(state.last_activity_ts || 0), this.lastActivityTs);
      if (last > 0 && Date.now() / 1000 - last >= idleSec) {
        const pid = Number(state.pid);
        state.pid = null;
        state.managed_by_factory = false;
        delete state.leases[this.leaseId];
        this.leaseActive = false;
        this._writeRuntime(state);
        terminateProcessTree(pid);
      }
    }, this.watchdogIntervalMs);
    if (typeof this._timer.unref === "function") this._timer.unref();
  }

  async ensureLocalRunning(waitMs = 60000) {
    if (await this.isLocalReady()) {
      const state = this._pruneDeadLeases(this._readRuntime());
      if (state.managed_by_factory && state.pid && isPidAlive(state.pid)) {
        this.leaseActive = true;
        state.leases[this.leaseId] = { pid: process.pid, ts: Date.now() / 1000 };
        state.last_activity_ts = Date.now() / 1000;
        this._writeRuntime(state);
        this._startWatchdog();
      } else {
        this.externalInstance = true;
      }
      this.lastActivityTs = Date.now() / 1000;
      return true;
    }
    if (!this.local.auto_start) return false;
    const solverDir = this._resolveSolverDir();
    if (!solverDir) return false;
    const entry = fs.existsSync(path.join(solverDir, "start.js")) ? "start.js" : "index.js";
    if (!fs.existsSync(path.join(solverDir, entry))) return false;
    const rtNode = path.join(solverDir, "runtime", "node.exe");
    let cmd = process.execPath;
    if (process.platform === "win32" && fs.existsSync(rtNode)) {
      cmd = rtNode;
    } else if (process.platform !== "win32") {
      for (const cand of ["/opt/homebrew/bin/node", "/usr/local/bin/node", process.execPath]) {
        if (cand && fs.existsSync(cand)) {
          cmd = cand;
          break;
        }
      }
    }

    const nodeArgs = entry === "start.js" ? ["--max-old-space-size=4096", "--expose-gc", entry] : [entry];
    const portMatch = this.localUrl.match(/:(\d+)/);
    const port = portMatch ? portMatch[1] : "3000";
    const extraPath = process.platform === "win32"
      ? path.dirname(cmd)
      : `${path.dirname(cmd)}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin`;
    const spawnEnv = {
      ...process.env,
      PATH: process.env.PATH ? `${extraPath}${path.delimiter}${process.env.PATH}` : extraPath,
      PORT: port,
      NODE_ENV: process.env.NODE_ENV || "production",
      OPEN_MONITOR: "false",
      CORS_ALLOWED_ORIGINS: "local",
      TURNSTILE_UA:
        process.env.TURNSTILE_UA ||
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
      TURNSTILE_LANG: process.env.TURNSTILE_LANG || "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
      TURNSTILE_VIEWPORT_WIDTH: process.env.TURNSTILE_VIEWPORT_WIDTH || "1920",
      TURNSTILE_VIEWPORT_HEIGHT: process.env.TURNSTILE_VIEWPORT_HEIGHT || "1080",
      TURNSTILE_DEVICE_SCALE: process.env.TURNSTILE_DEVICE_SCALE || "1",
    };

    const proc = spawn(cmd, nodeArgs, {
      cwd: solverDir,
      detached: true,
      stdio: "ignore",
      env: spawnEnv,
    });
    proc.unref();

    const now = Date.now() / 1000;
    this.leaseActive = true;
    this.externalInstance = false;
    this.lastActivityTs = now;
    const state = this._pruneDeadLeases(this._readRuntime());
    state.pid = proc.pid;
    state.managed_by_factory = true;
    state.last_activity_ts = now;
    state.leases[this.leaseId] = { pid: process.pid, ts: now };
    this._writeRuntime(state);

    const deadline = Date.now() + waitMs;
    while (Date.now() < deadline) {
      if (await this.isLocalReady()) {
        this.touchActivity();
        this._startWatchdog();
        return true;
      }
      await new Promise((r) => setTimeout(r, 500));
    }
    return false;
  }

  async solveTurnstile({ websiteUrl, websiteKey, action = "", userAgent = "", proxyUrl = null }) {
    if (!this.enabled) return null;
    if (await this.ensureLocalRunning()) {
      this.touchActivity();
      const payload = {
        type: this.local.type || "cftoken",
        websiteUrl,
        websiteKey,
      };
      if (action) payload.action = action;
      if (this.cfg.match_ua !== false && userAgent) payload.userAgent = userAgent;
      if (this.cfg.pass_proxy !== false && proxyUrl) payload.proxy = proxyUrl;
      try {
        const res = await fetch(this.localUrl, {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(payload),
          signal: AbortSignal.timeout((this.cfg.timeout_seconds || 120) * 1000),
        });
        this.touchActivity();
        if (res.ok) {
          const data = await res.json();
          const tok = data?.token || data?.turnstileToken || data?.solution?.token;
          if (typeof tok === "string" && tok.length >= 40) return tok;
        }
      } catch {}
    }
    return null;
  }

  close() {
    if (this.closed) return;
    this.closed = true;
    if (this._timer) {
      clearInterval(this._timer);
      this._timer = null;
    }
    if (this.externalInstance || this.local.shutdown_on_exit === false) return;
    try {
      const state = this._pruneDeadLeases(this._readRuntime());
      delete state.leases[this.leaseId];
      this.leaseActive = false;
      if (Object.keys(state.leases).length === 0 && state.managed_by_factory && state.pid) {
        const pid = Number(state.pid);
        state.pid = null;
        state.managed_by_factory = false;
        this._writeRuntime(state);
        terminateProcessTree(pid);
      } else {
        this._writeRuntime(state);
      }
    } catch {}
  }
}

module.exports = { SolverManager };
