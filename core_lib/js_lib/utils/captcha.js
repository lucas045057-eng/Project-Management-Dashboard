const axios = require("axios");
const settings = require("../config/config.js");

function proxyFields(proxyUrl) {
  if (!proxyUrl) return null;
  const raw = String(proxyUrl).trim();
  const withScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(raw) ? raw : `http://${raw}`;
  let parsed;
  try {
    parsed = new URL(withScheme);
  } catch {
    return null;
  }
  const scheme = parsed.protocol.replace(":", "").toLowerCase();
  const proxyType = scheme.startsWith("socks5") ? "socks5" : scheme.startsWith("socks4") ? "socks4" : "http";
  const proxyPort = Number(parsed.port);
  if (!parsed.hostname || !proxyPort) return null;
  const fields = { proxyType, proxyAddress: parsed.hostname, proxyPort };
  if (parsed.username) fields.proxyLogin = decodeURIComponent(parsed.username);
  if (parsed.password) fields.proxyPassword = decodeURIComponent(parsed.password);
  return fields;
}

const PROVIDERS = {
  capsolver: {
    url: "https://api.capsolver.com",
    task: (p) => ({
      type: p.proxy ? "AntiTurnstileTask" : "AntiTurnstileTaskProxyLess",
      websiteURL: p.pageUrl,
      websiteKey: p.siteKey,
      ...(p.action ? { metadata: { action: p.action } } : {}),
      ...(p.proxy || {}),
    }),
    poll: 3000,
  },
  "2captcha": {
    url: "https://api.2captcha.com",
    task: (p) => ({
      type: p.proxy ? "TurnstileTask" : "TurnstileTaskProxyless",
      websiteURL: p.pageUrl,
      websiteKey: p.siteKey,
      ...(p.userAgent ? { userAgent: p.userAgent } : {}),
      ...(p.action ? { action: p.action } : {}),
      ...(p.proxy || {}),
    }),
    poll: 5000,
  },
  anticaptcha: {
    url: "https://api.anti-captcha.com",
    task: (p) => ({
      type: p.proxy ? "TurnstileTask" : "TurnstileTaskProxyless",
      websiteURL: p.pageUrl,
      websiteKey: p.siteKey,
      ...(p.action ? { action: p.action } : {}),
      ...(p.proxy || {}),
    }),
    poll: 5000,
  },
  capmonster: {
    url: "https://api.capmonster.cloud",
    task: (p) => ({
      type: "TurnstileTask",
      websiteURL: p.pageUrl,
      websiteKey: p.siteKey,
      ...(p.userAgent ? { userAgent: p.userAgent } : {}),
      ...(p.proxy || {}),
    }),
    poll: 3000,
  },
  solvercf: {
    url: "https://solvercf.com/token/extension",
    task: (p) => ({ type: settings.CAPTCHA_SOLVERCF_TASK, websiteUrl: p.pageUrl, websiteKey: p.siteKey, ...(p.userAgent ? { userAgent: p.userAgent } : {}) }),
    poll: 2000,
  },
  custom: {
    url: () => settings.CAPTCHA_CUSTOM_URL,
    task: (p) => ({ type: settings.CAPTCHA_CUSTOM_TASK, websiteURL: p.pageUrl, websiteKey: p.siteKey, ...(p.proxy || {}) }),
    poll: 3000,
  },
  // 本地打码：POST 一次直接返回 token（不是 createTask/getTaskResult 两段式）。
  // 账号代理会一并交给本地服务，让解题浏览器和业务请求走同一个出口 IP。
  localsolver: {
    sync: true,
    solve: (p) => solveLocal(p),
  },
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const cleanUrl = (u) => String(u).replace(/\/+$/, "");

function tokenOf(solution) {
  return solution?.token || solution?.gRecaptchaResponse || solution?.cf_turnstile_response || null;
}

// 本地打码返回结构各家不一，这里递归找 Turnstile token。
// 强键名（captcha_id / turnstileToken …）放宽长度；弱键名（token / response）要求更像 Turnstile。
const STRONG_TOKEN_KEYS = new Set(["captcha_id", "captchaId", "turnstileToken", "turnstile_token", "cf-turnstile-response", "cf_turnstile_response"]);
const WEAK_TOKEN_KEYS = new Set(["token", "response", "gRecaptchaResponse"]);
const TOKEN_RE = /^[\w.\-]+$/;

function extractLocalToken(data) {
  const seen = new Set();
  const walk = (node, depth) => {
    if (node == null || depth > 6) return null;
    if (Array.isArray(node)) {
      for (const item of node) {
        const found = walk(item, depth + 1);
        if (found) return found;
      }
      return null;
    }
    if (typeof node !== "object") return null;
    if (seen.has(node)) return null;
    seen.add(node);

    for (const [key, value] of Object.entries(node)) {
      if (typeof value !== "string") continue;
      const s = value.trim();
      if (s.length < 60 || !TOKEN_RE.test(s)) continue;
      if (STRONG_TOKEN_KEYS.has(key)) return s;
      if (WEAK_TOKEN_KEYS.has(key) && s.length >= 100 && s.includes(".")) return s;
    }
    for (const key of ["data", "result", "solution", "response"]) {
      if (key in node) {
        const found = walk(node[key], depth + 1);
        if (found) return found;
      }
    }
    for (const value of Object.values(node)) {
      if (value && typeof value === "object") {
        const found = walk(value, depth + 1);
        if (found) return found;
      }
    }
    return null;
  };
  return walk(data, 0);
}

async function solveLocal(params) {
  const base = cleanUrl(settings.CAPTCHA_LOCAL_URL);
  if (!base) throw new Error("没有配置本地打码地址（.env 的 CAPTCHA_LOCAL_URL）");
  const payload = {
    type: settings.CAPTCHA_LOCAL_TYPE || "cftoken",
    websiteUrl: params.pageUrl,
    websiteKey: params.siteKey,
  };
  if (params.userAgent) payload.userAgent = params.userAgent;
  if (params.proxyUrl) payload.proxy = params.proxyUrl;
  if (params.action) payload.action = params.action;

  const timeout = Math.max(10, settings.CAPTCHA_LOCAL_TIMEOUT) * 1000;
  // proxy:false —— 本地服务必须直连，不能被系统代理环境变量劫持
  const res = await axios.post(`${base}/`, payload, { timeout, proxy: false, validateStatus: () => true });
  const body = res.data;
  if (res.status !== 200) throw new Error(`本地打码 HTTP ${res.status}: ${JSON.stringify(body).slice(0, 200)}`);
  const token = extractLocalToken(body);
  if (token) return token;
  throw new Error(`本地打码没有返回 Turnstile token: ${JSON.stringify(body).slice(0, 300)}`);
}

const ALIASES = { anti: "anticaptcha", "anti-captcha": "anticaptcha", twocaptcha: "2captcha", capmonstercloud: "capmonster" };

function providerKeys() {
  const types = settings.TYPE_CAPTCHA;
  const keys = settings.API_KEY_CAPTCHA;
  const out = new Map();
  types.forEach((raw, i) => {
    const name = ALIASES[raw] || raw.replace(/[^a-z0-9]/g, "");
    if (!PROVIDERS[name] || out.has(name)) return;
    const key = keys[i];
    // 本地打码不需要密钥，填了 TYPE_CAPTCHA=localsolver 就直接启用
    if (name === "localsolver") {
      out.set(name, key || "");
      return;
    }
    if (key && (name !== "custom" || settings.CAPTCHA_CUSTOM_URL)) out.set(name, key);
  });
  return out;
}

async function solveWith(name, params, signal) {
  const def = PROVIDERS[name];
  if (def.sync) return def.solve(params, signal);
  const base = cleanUrl(typeof def.url === "function" ? def.url() : def.url);
  const clientKey = providerKeys().get(name);
  const deadline = Date.now() + settings.CAPTCHA_TIMEOUT * 1000;

  const created = await axios.post(`${base}/createTask`, { clientKey, task: def.task(params) }, { timeout: 30000 });
  if (created.data?.errorId) throw new Error(`${created.data.errorCode || ""} ${created.data.errorDescription || ""}`.trim());
  const instant = tokenOf(created.data?.solution);
  if (instant) return instant;
  const taskId = created.data?.taskId;
  if (!taskId) throw new Error(`没有任务编号：${JSON.stringify(created.data).slice(0, 200)}`);

  while (Date.now() < deadline) {
    if (signal?.aborted) throw new Error("已取消");
    await sleep(def.poll);
    const res = await axios.post(`${base}/getTaskResult`, { clientKey, taskId }, { timeout: 20000 }).catch((e) => ({ data: { status: "processing", _err: e.message } }));
    if (res.data?.errorId) throw new Error(`${res.data.errorCode || ""} ${res.data.errorDescription || ""}`.trim());
    if (res.data?.status === "failed" || res.data?.status === "expired") throw new Error(`任务${res.data.status === "expired" ? "已过期" : "失败"}`);
    if (res.data?.status === "ready" || res.data?.status === "success") {
      const token = tokenOf(res.data.solution);
      if (!token) throw new Error("令牌为空");
      const ua = res.data.solution?.userAgent;
      if (settings.ENABLE_DEBUG && ua && params.userAgent && ua !== params.userAgent) params.log?.(`验证码 ${name} 返回的令牌对应了另一个浏览器标识`, "warning");
      return token;
    }
  }
  throw new Error("超时");
}

function configuredProviders() {
  return [...providerKeys().keys()];
}

async function solveFallback(providers, params, log) {
  const errors = [];
  for (const name of providers) {
    try {
      return { token: await solveWith(name, params), provider: name };
    } catch (e) {
      errors.push(`${name}: ${e.message}`);
      log?.(`验证码 ${name} 失败：${e.message}`, "warning");
    }
  }
  throw new Error(errors.join(" | "));
}

async function solveRace(providers, params, log) {
  const ctrl = { aborted: false };
  try {
    return await Promise.any(
      providers.map((name) =>
        solveWith(name, params, ctrl).then(
          (token) => ({ token, provider: name }),
          (e) => {
            log?.(`验证码 ${name} 失败：${e.message}`, "warning");
            throw e;
          },
        ),
      ),
    );
  } catch (e) {
    throw new Error((e.errors || [e]).map((x) => x.message).join(" | "));
  } finally {
    ctrl.aborted = true;
  }
}

async function solveTurnstile(params) {
  if (!params.siteKey) throw new Error("缺少 Turnstile 站点密钥");
  const proxy = proxyFields(params.proxy);
  // proxyUrl 保留原始代理串：本地打码要用它把解题浏览器钉在同一个出口 IP
  const task = { ...params, proxy, proxyUrl: params.proxy ? String(params.proxy).trim() : null };
  const providers = configuredProviders();
  if (!providers.length) throw new Error("没有配置验证码服务，请在 .env 填写 TYPE_CAPTCHA 和 API_KEY_CAPTCHA");

  let lastError;
  for (let attempt = 1; attempt <= Math.max(1, settings.CAPTCHA_RETRIES); attempt++) {
    try {
      return settings.CAPTCHA_MODE === "race" && providers.length > 1 ? await solveRace(providers, task, task.log) : await solveFallback(providers, task, task.log);
    } catch (e) {
      lastError = e;
      if (attempt < settings.CAPTCHA_RETRIES) await sleep(3000 + Math.random() * 4000);
    }
  }
  throw lastError;
}

module.exports = { solveTurnstile, configuredProviders, PROVIDERS };
