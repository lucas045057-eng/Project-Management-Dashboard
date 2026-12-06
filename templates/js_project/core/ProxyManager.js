const { HttpsProxyAgent } = require("https-proxy-agent");
const { SocksProxyAgent } = require("socks-proxy-agent");
const { execSync } = require("child_process");
const crypto = require("crypto");
const http = require("http");
const https = require("https");
const net = require("net");
const fs = require("fs");
const path = require("path");
let settings = {};
try {
  settings = require("../config/config.js");
} catch {
  settings = {};
}
const { createLogger } = require("./Logger");

const log = createLogger();
const DATA_DIR = path.join(__dirname, "../data");
// 启动探活判定为坏的端口记在这里，下次启动直接跳过（带过期时间，不会永久拉黑）
const BLACKLIST_FILE = path.join(DATA_DIR, "local_pool_blacklist.json");

const DEFAULT_SESSION_MIN = 10000000;
const DEFAULT_SESSION_MAX = 99999999;

// 三种代理模式（对齐 joincare 的 ProxyRuntime）：
//   direct     —— 直连，不用代理
//   local_pool —— 本地端口池（127.0.0.1:7000~7095），按账号轮询，坏节点冷却
//   dynamic    —— 远程动态住宅代理 + 粘性会话，换 session = 换出口 IP
const MODES = ["direct", "local_pool", "dynamic"];

// 动态代理模板行里的 {session}/{session_id}/{sid} 换成会话号，
// {sticky} 换成 DYNAMIC_PROXY_STICKY_MINUTES。
// 例：http://user-region-Rand-sid-{session}-t-{sticky}:pass@host:3010
function hasTemplate(line) {
  return /\{(session|session_id|sid|sticky)\}/i.test(String(line || ""));
}

function expandTemplate(line, sessionId) {
  if (!hasTemplate(line)) return line;
  return String(line)
    .replace(/\{(session|session_id|sid)\}/gi, String(sessionId ?? ""))
    .replace(/\{sticky\}/gi, String(settings.DYNAMIC_PROXY_STICKY_MINUTES ?? 30));
}

function readLines(filePath) {
  if (!fs.existsSync(filePath)) return [];
  return fs
    .readFileSync(filePath, "utf8")
    .replace(/\r/g, "")
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("#"));
}

function looksLikeProxyLine(s) {
  const t = s.trim();
  if (/^(https?|socks4|socks5h?|socks):\/\//i.test(t)) return true;
  if (t.includes("@") && (t.match(/:/g) || []).length >= 2) return true;
  const parts = t.split(":");
  return parts.length >= 2 && /^\d+$/.test(parts[1]);
}

function normalizeProxy(proxy) {
  if (!proxy) return null;
  const s = String(proxy).trim();
  const schemes = ["http://", "https://", "socks4://", "socks5://", "socks5h://"];
  if (schemes.some((scheme) => s.toLowerCase().startsWith(scheme))) return s;
  if (s.includes("@")) return `http://${s}`;

  const parts = s.split(":");
  if (parts.length === 2) return `http://${s}`;
  if (parts.length >= 4 && /^\d+$/.test(parts[1])) {
    const [ip, port, user] = parts;
    const pass = parts.slice(3).join(":");
    return `http://${encodeURIComponent(user)}:${encodeURIComponent(pass)}@${ip}:${port}`;
  }
  return `http://${s}`;
}

function withScheme(value) {
  const v = String(value || "").trim();
  if (!v) return null;
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(v)) return v;
  return `http://${v}`;
}

function createProxyAgent(proxyUrl) {
  if (!proxyUrl) return null;
  const lower = String(proxyUrl).toLowerCase();
  if (lower.startsWith("socks4://") || lower.startsWith("socks5://") || lower.startsWith("socks5h://")) {
    return new SocksProxyAgent(proxyUrl);
  }
  return new HttpsProxyAgent(proxyUrl);
}

// 端口写法：7000-7195 / 7000,7001 / 混合 "7000-7010,7100"
function parsePorts(spec) {
  const out = new Set();
  for (const part of String(spec || "").split(/[,;\s]+/)) {
    const s = part.trim();
    if (!s) continue;
    const m = s.match(/^(\d+)\s*-\s*(\d+)$/);
    if (m) {
      const a = Number(m[1]);
      const b = Number(m[2]);
      const lo = Math.min(a, b);
      const hi = Math.max(a, b);
      for (let p = lo; p <= hi && p <= 65535; p += 1) out.add(p);
      continue;
    }
    if (/^\d+$/.test(s)) {
      const p = Number(s);
      if (p > 0 && p <= 65535) out.add(p);
    }
  }
  return [...out];
}

function gcd(a, b) {
  let x = Math.abs(Math.trunc(a));
  let y = Math.abs(Math.trunc(b));
  while (y !== 0) {
    const t = x % y;
    x = y;
    y = t;
  }
  return x;
}

/**
 * 为本地端口池故障切换计算黄金比例互质大步长：
 * - 小池（<=6）步长为 1；
 * - 大池按 ~0.381966 附近找与 len 互质的步长，一步跳出连续坏机场端口段（如连续 21 个 BGP 坏端口），
 *   同时保证遍历全池不重复、不遗漏。
 */
function chooseFallbackStride(len) {
  const n = Math.max(0, Math.trunc(Number(len) || 0));
  if (n <= 6) return 1;
  const target = Math.max(2, Math.round(n * 0.381966));
  for (let delta = 0; delta < n; delta += 1) {
    for (const candidate of [target + delta, target - delta]) {
      if (candidate >= 2 && candidate < n && gcd(candidate, n) === 1) return candidate;
    }
  }
  return 1;
}

/**
 * 可选读取 Clash 同步脚本产出的 live_clash_ports.json。
 * 文件不存在或损坏时返回 null，由调用方自动回退到 LOCAL_POOL_PORTS 宽范围探活。
 */
function loadLivePortsFile(explicitPath = "") {
  const candidates = [];
  if (explicitPath && String(explicitPath).trim()) {
    candidates.push(path.resolve(String(explicitPath).trim()));
  }
  const envPorts = String(process.env.LOCAL_POOL_PORTS_FILE || "").trim();
  if (envPorts) {
    candidates.push(path.resolve(envPorts));
  }
  const sharedDir = String(process.env.AUTO_FACTORY_SHARED_DIR || "").trim();
  if (sharedDir) {
    candidates.push(path.resolve(sharedDir, "live_clash_ports.json"));
    // AUTO_FACTORY_SHARED_DIR 在 Mac 调度器下常指向 shared/projects/<id>，向上两级即 shared/
    candidates.push(path.resolve(sharedDir, "..", "..", "live_clash_ports.json"));
  }
  for (const fp of candidates) {
    if (!fs.existsSync(fp)) continue;
    try {
      const data = JSON.parse(fs.readFileSync(fp, "utf8"));
      const rawPorts = Array.isArray(data) ? data : data?.ports;
      const ports = Array.isArray(rawPorts)
        ? rawPorts.map(Number).filter((p) => Number.isInteger(p) && p > 0 && p <= 65535)
        : parsePorts(rawPorts);
      if (ports.length) return { ports: [...new Set(ports)], sourcePath: fp };
    } catch {}
  }
  return null;
}

function probeTcp(host, port, timeoutMs) {
  return new Promise((resolve) => {
    const sock = net.connect({ host, port });
    let done = false;
    const finish = (ok) => {
      if (done) return;
      done = true;
      sock.destroy();
      resolve(ok);
    };
    sock.setTimeout(timeoutMs);
    sock.once("connect", () => finish(true));
    sock.once("timeout", () => finish(false));
    sock.once("error", () => finish(false));
  });
}

async function probePorts(host, ports, timeoutMs, concurrency = 32) {
  const healthy = [];
  const dead = [];
  let cursor = 0;
  const runners = Array.from({ length: Math.min(Math.max(1, concurrency), ports.length) }, async () => {
    while (cursor < ports.length) {
      const port = ports[cursor];
      cursor += 1;
      const ok = await probeTcp(host, port, timeoutMs);
      (ok ? healthy : dead).push(port);
    }
  });
  await Promise.all(runners);
  healthy.sort((a, b) => a - b);
  dead.sort((a, b) => a - b);
  return { healthy, dead };
}

// 并发上限版 map（Node 没有内置，pool 里的端口动辄上百个，不能一次性全发）
async function mapLimit(items, limit, fn) {
  const out = new Array(items.length);
  let cursor = 0;
  const runners = Array.from({ length: Math.min(Math.max(1, limit), items.length) }, async () => {
    while (cursor < items.length) {
      const i = cursor;
      cursor += 1;
      out[i] = await fn(items[i], i);
    }
  });
  await Promise.all(runners);
  return out;
}

function parseProxyEndpoint(proxyUrl) {
  const u = new URL(String(proxyUrl));
  const port = Number(u.port) || (u.protocol === "https:" ? 443 : 80);
  return { host: u.hostname, port };
}

// 隧道探活：只让本地代理建一次 CONNECT，然后立刻断开。
// 判的是「端口开着，但节点其实已经死了」——TCP 探活看不出来的那一类。
// 流量只有几百字节，比真发一次请求便宜得多。
function probeTunnel(proxyUrl, targetHost, targetPort, timeoutMs) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (ok, detail) => {
      if (settled) return;
      settled = true;
      resolve({ ok, detail });
    };
    let req;
    try {
      const { host, port } = parseProxyEndpoint(proxyUrl);
      req = http.request({
        host,
        port,
        method: "CONNECT",
        path: `${targetHost}:${targetPort}`,
        headers: { host: `${targetHost}:${targetPort}`, "proxy-connection": "keep-alive" },
        timeout: timeoutMs,
      });
    } catch (error) {
      finish(false, error.code || error.message);
      return;
    }
    req.on("connect", (res, socket) => {
      try {
        socket.destroy();
      } catch {}
      const code = res.statusCode;
      // 200 才是隧道建起来了；407 = 代理要认证，502/504 = 上游节点挂了
      finish(code >= 200 && code < 300, code === 200 ? "ok" : `CONNECT ${code}`);
    });
    req.on("timeout", () => {
      req.destroy();
      finish(false, "timeout");
    });
    req.on("error", (error) => finish(false, error.code || error.message));
    req.end();
  });
}

// 严格探活：真走代理发一次 GET，拿到响应头就断开（不读 body）
function probeHttp(proxyUrl, url, timeoutMs) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (ok, detail) => {
      if (settled) return;
      settled = true;
      resolve({ ok, detail });
    };
    let req;
    try {
      const target = new URL(url);
      const lib = target.protocol === "https:" ? https : http;
      req = lib.request(
        target,
        {
          method: "GET",
          agent: createProxyAgent(proxyUrl),
          timeout: timeoutMs,
          headers: { "user-agent": "AutoFactory-probe", accept: "*/*" },
        },
        (res) => {
          // 有响应就说明隧道和 TLS 都通了；4xx/5xx 是目标站点的事，不是节点的事
          finish(true, `HTTP ${res.statusCode}`);
          res.destroy();
        },
      );
    } catch (error) {
      finish(false, error.code || error.message);
      return;
    }
    req.on("timeout", () => {
      req.destroy();
      finish(false, "timeout");
    });
    req.on("error", (error) => finish(false, error.code || error.message));
    req.end();
  });
}

// 日志里不打印密码
function maskProxy(url) {
  if (!url) return "(直连)";
  return String(url).replace(/\/\/([^:@/]+):([^@]+)@/, "//$1:***@");
}

class ProxyManager {
  constructor() {
    this.requestedMode = "auto";
    this.resolved = "none";
    this.staticProxies = [];
    this.dynamicProxies = [];
    this.dynamicTemplate = null;
    this.systemProxy = null;

    this.poolHost = "127.0.0.1";
    this.poolNodes = [];
    this.poolDead = [];
    this.poolCursor = 0;
    this.poolCooldown = new Map();
    // 启动探活拉黑的端口：port -> 过期时间戳（0 表示只在本次运行内有效）
    this.poolBlacklist = new Map();

    this.accountProxies = new Map();
    this.accountOrigins = new Map();
    this.accountRotate = new Map();
    this.accountSession = new Map();
    this.accountNode = new Map();
    this.accountIndex = new Map();
    this.nextIndex = 0;
  }

  resetState() {
    this.accountProxies.clear();
    this.accountOrigins.clear();
    this.accountRotate.clear();
    this.accountSession.clear();
    this.accountNode.clear();
    this.accountIndex.clear();
    this.nextIndex = 0;
    this.poolCursor = 0;
    this.poolCooldown.clear();
    this.poolBlacklist.clear();
  }

  // ---------- 坏端口黑名单（跨进程保留） ----------
  // 只记「启动探活判定为坏」的端口，带过期时间；host 变了（换了本地代理工具）就整份作废。
  loadBlacklist() {
    const map = new Map();
    try {
      const raw = JSON.parse(fs.readFileSync(BLACKLIST_FILE, "utf8"));
      if (raw && raw.host && raw.host !== this.poolHost) return map;
      const now = Date.now();
      for (const [port, expire] of Object.entries((raw && raw.ports) || {})) {
        const p = Number(port);
        const exp = Number(expire);
        if (p > 0 && exp > now) map.set(p, exp);
      }
    } catch {}
    return map;
  }

  saveBlacklist() {
    try {
      fs.mkdirSync(DATA_DIR, { recursive: true });
      const ports = {};
      for (const [port, expire] of this.poolBlacklist) ports[port] = expire;
      fs.writeFileSync(BLACKLIST_FILE, JSON.stringify({ host: this.poolHost, updatedAt: new Date().toISOString(), ports }, null, 2), "utf8");
    } catch (error) {
      log.warn(`黑名单写入失败（不影响运行）：${error.message}`);
    }
  }

  detectSystemProxy() {
    const envKeys = ["HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"];
    for (const key of envKeys) {
      const value = process.env[key];
      if (value && String(value).trim()) return withScheme(value.trim());
    }

    if (process.platform === "win32") {
      try {
        const enableOut = execSync('reg query "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyEnable', {
          encoding: "utf8",
          stdio: ["pipe", "pipe", "pipe"],
        });
        if (!/ProxyEnable\s+REG_DWORD\s+0x1\b/i.test(enableOut)) return null;

        const serverOut = execSync('reg query "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyServer', {
          encoding: "utf8",
          stdio: ["pipe", "pipe", "pipe"],
        });
        const matched = serverOut.match(/ProxyServer\s+REG_SZ\s+(\S+)/i);
        if (!matched) return null;
        let server = matched[1].trim();
        const httpsPart = server.match(/(?:https|http)=([^;]+)/i);
        if (httpsPart) server = httpsPart[1];
        return withScheme(server);
      } catch {
        return null;
      }
    }
    return null;
  }

  loadList(filePath) {
    return readLines(filePath).filter(looksLikeProxyLine).map(normalizeProxy).filter(Boolean);
  }

  unique(list) {
    const seen = new Set();
    const out = [];
    for (const item of list) {
      if (!seen.has(item)) {
        seen.add(item);
        out.push(item);
      }
    }
    return out;
  }

  // 显式模式（PROXY_MODE）优先；留空或写 auto 时退回旧的自动探测逻辑。
  async init() {
    this.resetState();
    this.requestedMode = String(settings.PROXY_MODE || "").trim().toLowerCase();
    if (!MODES.includes(this.requestedMode)) this.requestedMode = "auto";

    if (this.requestedMode === "direct") {
      this.resolved = "direct";
      log.info("网络模式: 直连（direct，所有请求不走代理）");
      return this.resolved;
    }

    if (this.requestedMode === "local_pool") {
      await this.initLocalPool();
      return this.resolved;
    }

    if (this.requestedMode === "dynamic") {
      this.initDynamic();
      return this.resolved;
    }

    this.initAuto();
    return this.resolved;
  }

  // ---------- 模式一：直连 ----------
  // 不需要额外准备，pickProxy 会返回 null。

  // ---------- 模式二：本地端口池 ----------
  async initLocalPool() {
    this.poolHost = settings.LOCAL_POOL_HOST || "127.0.0.1";
    const liveFile = loadLivePortsFile(settings.LOCAL_POOL_PORTS_FILE || "");
    const ports = liveFile ? liveFile.ports : parsePorts(settings.LOCAL_POOL_PORTS || "7000-7195");
    if (liveFile) {
      log.info(`local_pool 读取动态存活端口表 ${liveFile.sourcePath}（${ports.length} 个端口）`);
    }
    if (!ports.length) {
      log.error(`local_pool 没解析出端口（LOCAL_POOL_PORTS="${settings.LOCAL_POOL_PORTS}"），已回退直连`);
      this.resolved = "direct";
      return;
    }

    const now = Date.now();
    const ttlHours = Math.max(0, Number(settings.LOCAL_POOL_BLACKLIST_TTL) || 0);
    this.poolBlacklist = this.loadBlacklist();

    // 上一轮探活拉黑的端口先剔掉，连 TCP 都不用探
    const blocked = ports.filter((p) => (this.poolBlacklist.get(p) || 0) > now);
    const candidates = ports.filter((p) => !blocked.includes(p));
    if (blocked.length) {
      const longest = Math.max(...blocked.map((p) => this.poolBlacklist.get(p) - now)) / 3600000;
      log.info(`local_pool 跳过上次拉黑的 ${blocked.length} 个端口（${blocked.slice(0, 12).join(",")}${blocked.length > 12 ? " …" : ""}，最长 ${longest.toFixed(1)} 小时后自动解禁）`);
    }
    if (!candidates.length) {
      log.warn("local_pool 所有端口都在黑名单里，本轮无视黑名单重新探活");
      candidates.push(...ports);
      this.poolBlacklist.clear();
    }

    // 第一层：TCP 通不通（端口没开 / 进程没起，立刻能判定）
    const tcpTimeout = Math.max(100, Math.round((Number(settings.LOCAL_POOL_CONNECT_TIMEOUT) || 0.5) * 1000));
    let tcpOk = candidates;
    let tcpDead = [];
    if (settings.LOCAL_POOL_CHECK_PORTS) {
      log.info(`local_pool 探测 ${this.poolHost} 的 ${candidates.length} 个端口 …`);
      const res = await probePorts(this.poolHost, candidates, tcpTimeout);
      tcpOk = res.healthy;
      tcpDead = res.dead;
    }

    // 第二层：端口开着，但节点可能已经死了（TCP 能连上、CONNECT 被上游拒）。
    // 这一层才是「坏端口」的主要来源，也是本次新增的部分。
    const mode = String(settings.LOCAL_POOL_PROBE_MODE || "tunnel").toLowerCase();
    let deepOk = tcpOk;
    let deepBad = [];
    if (mode !== "off" && tcpOk.length) {
      const probeTimeout = Math.max(500, Math.round((Number(settings.LOCAL_POOL_PROBE_TIMEOUT) || 6) * 1000));
      const conc = Math.max(1, Number(settings.LOCAL_POOL_PROBE_CONCURRENCY) || 16);
      let fallbackHost = "www.gstatic.com";
      let fallbackPort = 443;
      if (settings.FAUCET_URL) {
        try {
          const faucet = new URL(settings.FAUCET_URL);
          fallbackHost = faucet.hostname || fallbackHost;
          fallbackPort = Number(faucet.port) || (faucet.protocol === "http:" ? 80 : 443);
        } catch {}
      }
      const targetHost = settings.LOCAL_POOL_PROBE_TARGET || fallbackHost;
      const targetPort = Number(settings.LOCAL_POOL_PROBE_TARGET ? 443 : fallbackPort) || 443;
      const probeUrl =
        settings.LOCAL_POOL_PROBE_URL ||
        (settings.FAUCET_URL
          ? `${settings.FAUCET_URL}/api/getFaucetConfig?cliver=${encodeURIComponent(settings.FAUCET_CLIENT_VERSION || "")}`
          : "http://www.gstatic.com/generate_204");
      const label = mode === "http" ? probeUrl : `${targetHost}:${targetPort}`;
      log.info(`local_pool 节点探活 ${tcpOk.length} 个（${mode} → ${label}，并发 ${conc}，超时 ${probeTimeout / 1000}s）…`);

      const results = await mapLimit(tcpOk, conc, async (port) => {
        const proxyUrl = `http://${this.poolHost}:${port}`;
        const r = mode === "http" ? await probeHttp(proxyUrl, probeUrl, probeTimeout) : await probeTunnel(proxyUrl, targetHost, targetPort, probeTimeout);
        return { port, ...r };
      });
      deepOk = results.filter((r) => r.ok).map((r) => r.port).sort((a, b) => a - b);
      deepBad = results.filter((r) => !r.ok);

      // 全军覆没多半是探测目标不可达（目标被墙 / 域名解析不了），不是节点全坏。
      // 这时候不能拉黑，否则一次误判就把整池子废了。
      if (!deepOk.length && tcpOk.length) {
        log.warn(`节点探活全部失败（${deepBad[0]?.detail || "-"}），判断为探测目标不可达，本次不做拉黑，退回只用 TCP 通的端口`);
        deepOk = tcpOk;
        deepBad = [];
      }
    }

    // 拉黑：TCP 不通 + 隧道不通。ttl=0 时只在本进程内有效（不落盘跨启动）。
    const expire = ttlHours > 0 ? now + ttlHours * 3600000 : 0;
    for (const port of [...tcpDead, ...deepBad.map((d) => d.port)]) this.poolBlacklist.set(port, expire);
    this.poolDead = [...new Set([...tcpDead, ...deepBad.map((d) => d.port)])].sort((a, b) => a - b);
    this.saveBlacklist();

    if (deepBad.length) {
      const detail = deepBad
        .slice(0, 10)
        .map((d) => `${d.port}(${d.detail})`)
        .join(" ");
      log.warn(`local_pool 节点不通 ${deepBad.length} 个：${detail}${deepBad.length > 10 ? " …" : ""}`);
    }
    if (tcpDead.length) {
      log.warn(`local_pool 端口未监听 ${tcpDead.length} 个：${tcpDead.slice(0, 12).join(",")}${tcpDead.length > 12 ? " …" : ""}`);
    }

    this.poolNodes = deepOk.map((p) => `http://${this.poolHost}:${p}`);
    if (!this.poolNodes.length) {
      log.error("local_pool 没有任何可用端口（本地代理工具没开？），已回退直连");
      this.resolved = "direct";
      return;
    }

    this.resolved = "local_pool";
    log.success(`local_pool 可用节点 ${this.poolNodes.length}/${ports.length}（拉黑 ${this.poolDead.length} 个）`);
    const ttlText = ttlHours > 0 ? `，拉黑 ${ttlHours}h 后自动解禁` : "，拉黑仅本次运行有效";
    log.info(`网络模式: 本地代理池（${this.poolHost}，按账号轮询，坏节点冷却 ${settings.LOCAL_POOL_COOLDOWN}s${ttlText}）`);
  }

  // ---------- 模式三：动态住宅代理 ----------
  initDynamic() {
    const host = String(settings.DYNAMIC_PROXY_HOST || "").trim();
    const user = String(settings.DYNAMIC_PROXY_USERNAME || "").trim();
    const pass = String(settings.DYNAMIC_PROXY_PASSWORD || "").trim();

    if (host && user) {
      const scheme = String(settings.DYNAMIC_PROXY_SCHEME || "http").trim() || "http";
      const auth = pass ? `${user}:${encodeURIComponent(pass)}` : user;
      this.dynamicTemplate = `${scheme}://${auth}@${host}`;
      log.success(`动态代理: ${scheme}://${user.replace(/\{[^}]+\}/g, "*")}${pass ? ":***" : ""}@${host}`);
    } else {
      this.dynamicProxies = this.unique(this.loadList(path.join(DATA_DIR, "dynamic_proxy.txt")));
      if (this.dynamicProxies.length) {
        log.success(`动态代理: ${this.dynamicProxies.length} 条（来自 data/dynamic_proxy.txt）`);
      } else {
        log.error("dynamic 模式没有配置：请在 .env 填 DYNAMIC_PROXY_HOST / DYNAMIC_PROXY_USERNAME，或写 data/dynamic_proxy.txt");
        this.resolved = "direct";
        return;
      }
    }

    const tpl = this.dynamicTemplate || this.dynamicProxies[0] || "";
    if (hasTemplate(tpl)) {
      log.info(`代理模板: 每账号独立会话，粘性 ${settings.DYNAMIC_PROXY_STICKY_MINUTES} 分钟，失败自动换会话号`);
    }
    this.resolved = "dynamic";
    log.info("网络模式: 动态住宅代理（dynamic）");
  }

  // ---------- 兼容：旧的自动探测（PROXY_MODE 留空时） ----------
  initAuto() {
    this.staticProxies = this.unique(this.loadList(path.join(DATA_DIR, "proxy.txt")));
    this.dynamicProxies = this.unique(this.loadList(path.join(DATA_DIR, "dynamic_proxy.txt")));
    this.systemProxy = this.detectSystemProxy();

    if (this.staticProxies.length && this.dynamicProxies.length) this.resolved = "mixed";
    else if (this.staticProxies.length) this.resolved = "static";
    else if (this.dynamicProxies.length) this.resolved = "dynamic";
    else if (this.systemProxy) this.resolved = "system";
    else this.resolved = "none";

    if (this.staticProxies.length) log.success(`静态 IP: ${this.staticProxies.length} 条`);
    if (this.dynamicProxies.length) log.success(`动态 IP: ${this.dynamicProxies.length} 条`);
    const templateCount = [...this.staticProxies, ...this.dynamicProxies].filter(hasTemplate).length;
    if (templateCount) log.info(`代理模板: ${templateCount} 条（每账号独立会话，粘性 ${settings.DYNAMIC_PROXY_STICKY_MINUTES} 分钟）`);
    if (this.resolved === "system") log.success("系统代理: 已启用");

    const labels = {
      mixed: "自动（静态 IP 优先，不够用动态 IP）",
      static: "静态 IP",
      dynamic: "动态 IP",
      system: "系统代理",
      none: "直连（适用于 VPS 和 VPN TUN）",
    };
    log.info(`网络模式: ${labels[this.resolved] || this.resolved}`);
  }

  registerAccount(address) {
    if (!this.accountIndex.has(address)) {
      this.accountIndex.set(address, this.nextIndex);
      this.nextIndex += 1;
    }
    return this.accountIndex.get(address);
  }

  // 会话号：对齐 joincare 的 ProxyRuntime._new_session()
  //   random  —— 毫秒时间戳后 8 位 + 4 字节随机 hex，每次都不一样，跨账号不会撞
  //   numeric —— 在 DYNAMIC_PROXY_SESSION_MIN~MAX 里随机取纯数字（个别代理只收数字）
  // 必须保证「每次新会话都不同」：rotate() 就是靠换会话号换出口 IP，
  // 撞了就会拿到同一个坏 IP，换了等于没换。
  newSessionId() {
    const style = String(settings.DYNAMIC_PROXY_SESSION_STYLE || "random").trim().toLowerCase();
    if (style === "numeric") {
      const min = Number(settings.DYNAMIC_PROXY_SESSION_MIN) || DEFAULT_SESSION_MIN;
      const max = Number(settings.DYNAMIC_PROXY_SESSION_MAX) || DEFAULT_SESSION_MAX;
      const span = Math.max(1, max - min + 1);
      return String(min + crypto.randomInt(span));
    }
    const stamp = String(Date.now() % 100000000).padStart(8, "0");
    return stamp + crypto.randomBytes(4).toString("hex");
  }

  // 一个账号固定一个会话号（= 固定出口 IP），rotate 时丢掉重新生成
  sessionFor(address) {
    if (!this.accountSession.has(address)) {
      this.accountSession.set(address, this.newSessionId());
    }
    return this.accountSession.get(address);
  }

  // local_pool：一个账号固定绑一个节点，失败后按黄金比例跨段跳选健康节点（避开连续坏机场端口段）
  acquireNode(address, previousNode = null) {
    if (this.accountNode.has(address)) return this.accountNode.get(address);
    if (!this.poolNodes.length) return null;
    const now = Date.now();
    const total = this.poolNodes.length;
    if (previousNode) {
      const start = Math.max(0, this.poolNodes.indexOf(previousNode));
      const stride = chooseFallbackStride(total);
      for (let step = 1; step <= total; step += 1) {
        const candidate = this.poolNodes[(start + step * stride) % total];
        if ((this.poolCooldown.get(candidate) || 0) <= now && candidate !== previousNode) {
          this.accountNode.set(address, candidate);
          return candidate;
        }
      }
    }
    const healthy = this.poolNodes.filter((n) => (this.poolCooldown.get(n) || 0) <= now);
    const list = healthy.length ? healthy : this.poolNodes;
    const node = list[this.poolCursor % list.length];
    this.poolCursor += 1;
    this.accountNode.set(address, node);
    return node;
  }

  pickProxy(address) {
    if (this.accountProxies.has(address)) return this.accountProxies.get(address);

    const index = this.registerAccount(address);
    const rotate = this.accountRotate.get(address) || 0;
    let proxy = null;
    let origin = null;

    if (this.resolved === "direct") {
      proxy = null;
      origin = "direct";
    } else if (this.resolved === "local_pool") {
      proxy = this.acquireNode(address);
      origin = "local_pool";
    } else if (this.resolved === "dynamic") {
      if (this.dynamicTemplate) {
        proxy = this.dynamicTemplate;
        origin = "dynamic";
      } else if (this.dynamicProxies.length) {
        proxy = this.dynamicProxies[(index + rotate) % this.dynamicProxies.length];
        origin = "dynamic";
      }
    } else if (this.resolved === "static") {
      if (this.staticProxies.length) {
        proxy = this.staticProxies[(index + rotate) % this.staticProxies.length];
        origin = "static";
      }
    } else if (this.resolved === "mixed") {
      if (rotate === 0 && index < this.staticProxies.length) {
        proxy = this.staticProxies[index];
        origin = "static";
      } else {
        const base = Math.max(0, index - this.staticProxies.length);
        if (this.dynamicProxies.length) {
          proxy = this.dynamicProxies[(base + rotate) % this.dynamicProxies.length];
          origin = "dynamic";
        }
      }
    } else if (this.resolved === "system") {
      proxy = this.systemProxy;
      origin = "system";
    }

    if (!proxy && this.systemProxy && this.resolved !== "none" && this.resolved !== "direct") {
      proxy = this.systemProxy;
      origin = "system";
    }

    // 动态代理模板按账号展开成固定会话（同一账号全程同一个出口 IP）
    if (proxy) proxy = expandTemplate(proxy, this.sessionFor(address));

    this.accountProxies.set(address, proxy || null);
    this.accountOrigins.set(address, origin);
    return proxy || null;
  }

  // 出口不通时换一个出口：
  //   local_pool —— 把该节点拉黑冷却，换下一个健康节点
  //   dynamic    —— 会话号 +1（= 换一个新出口 IP）
  //   direct     —— 无操作
  rotateAccount(address) {
    let previousNode = null;
    if (this.resolved === "local_pool") {
      const current = this.accountNode.get(address);
      if (current) {
        previousNode = current;
        const cool = Math.max(1, Number(settings.LOCAL_POOL_COOLDOWN) || 120) * 1000;
        this.poolCooldown.set(current, Date.now() + cool);
        this.accountNode.delete(address);
      }
    }
    // dynamic：丢掉这个账号绑定的会话号，下次 pickProxy 会生成全新的 sid → 新出口 IP
    if (this.resolved === "dynamic") this.accountSession.delete(address);
    const rotate = (this.accountRotate.get(address) || 0) + 1;
    this.accountRotate.set(address, rotate);
    this.accountProxies.delete(address);
    this.accountOrigins.delete(address);
    if (this.resolved === "local_pool" && previousNode) {
      this.acquireNode(address, previousNode);
    }
    return this.pickProxy(address);
  }

  rotationsOf(address) {
    return this.accountRotate.get(address) || 0;
  }

  // local_pool 模式下并发不能超过健康节点数（否则多账号挤同一出口）
  workerCapacity(requested) {
    if (this.resolved === "local_pool" && this.poolNodes.length) {
      return Math.max(1, Math.min(requested, this.poolNodes.length));
    }
    return requested;
  }

  // 给自检脚本用的模式摘要
  summary() {
    return {
      requested: this.requestedMode,
      resolved: this.resolved,
      poolHost: this.poolHost,
      poolNodes: this.poolNodes.length,
      poolDead: this.poolDead.length,
      poolBlacklist: this.poolBlacklist.size,
      template: this.dynamicTemplate ? maskProxy(this.dynamicTemplate) : null,
    };
  }

  getOutbound(address) {
    const proxyUrl = this.pickProxy(address);
    const origin = this.accountOrigins.get(address) || null;
    const labels = {
      static: "静态代理",
      dynamic: "动态代理",
      local_pool: "本地池",
      system: "系统代理",
      direct: "直连",
    };
    const label = proxyUrl ? labels[origin] || "代理" : "直连";
    return { proxyUrl, label, agent: createProxyAgent(proxyUrl) };
  }
}

module.exports = new ProxyManager();
module.exports.createProxyAgent = createProxyAgent;
module.exports.normalizeProxy = normalizeProxy;
module.exports.parsePorts = parsePorts;
module.exports.chooseFallbackStride = chooseFallbackStride;
module.exports.loadLivePortsFile = loadLivePortsFile;
module.exports.maskProxy = maskProxy;
module.exports.hasTemplate = hasTemplate;
