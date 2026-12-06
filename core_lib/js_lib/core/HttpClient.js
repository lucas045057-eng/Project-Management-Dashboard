"use strict";

const { Impit } = require("impit");
const { HttpsProxyAgent } = require("https-proxy-agent");
const { SocksProxyAgent } = require("socks-proxy-agent");
const axios = require("axios");
const { createLogger } = require("./Logger");

const log = createLogger();

const sleepMs = (ms) => new Promise((r) => setTimeout(r, ms));

const TRANSIENT_PATTERNS = ["UnexpectedEof", "close_notify", "connection closed", "Connection reset", "ECONNRESET", "ECONNREFUSED", "ETIMEDOUT", "socket hang up", "SendRequest", "timed out", "timeout"];

// 出口 IP 探测端点：一个不通换下一个，避免把「探测端点不可达」误判成「出口不通」
const IP_ENDPOINTS = [
  { name: "ipify", url: "https://api.ipify.org?format=json", pick: (d) => d?.ip },
  { name: "ip-api", url: "http://ip-api.com/json/?fields=query", pick: (d) => d?.query },
  { name: "ipwho", url: "https://ipwho.is/", pick: (d) => (d?.success === false ? null : d?.ip) },
];

// 把网络异常翻译成人能看懂的原因，别让日志只剩一句「无法检测出口 IP」
function describeNetError(error) {
  const code = String(error?.code || "");
  const msg = String(error?.message || error);
  const both = `${code} ${msg}`;
  if (/ended before receiving CONNECT/i.test(both)) return "代理网关直接关了连接（额度用尽 / 被限速 / 被风控）";
  if (/socket disconnected|ECONNRESET|EPIPE|UnexpectedEof|close_notify/i.test(both)) return "TLS 握手被掐断（这条出口不通）";
  if (/ECONNREFUSED/i.test(both)) return "代理拒绝连接（认证失败或端口不对）";
  if (/ETIMEDOUT|timeout/i.test(both)) return "探测超时";
  if (/407/.test(both)) return "代理要求认证（407）";
  if (/ENOTFOUND|EAI_AGAIN/i.test(both)) return "DNS 解析失败";
  if (/certificate|self signed|SSL/i.test(both)) return "TLS 证书错误";
  return both.trim().slice(0, 120);
}

function normalizeError(json, status, text) {
  const err = json?.error ?? json?.detail ?? json?.message;
  if (err && typeof err === "object") return err.message || err.detail || err.code || JSON.stringify(err);
  if (err) return String(err);
  if (text && /cloudflare|cf-ray|challenge/i.test(text)) return `被 Cloudflare 拦截（HTTP ${status}）`;
  return `HTTP ${status}`;
}

const RETRY_AFTER_MIN_MS = 200;
const RETRY_AFTER_MAX_MS = 120000;

function clampRetryAfterMs(ms) {
  if (!Number.isFinite(ms) || ms <= 0) return null;
  return Math.max(RETRY_AFTER_MIN_MS, Math.min(RETRY_AFTER_MAX_MS, Math.round(ms)));
}

function readHeaderCaseInsensitive(headers, name) {
  if (!headers) return null;
  if (typeof headers.get === "function") {
    const v = headers.get(name);
    if (v !== null && v !== undefined && String(v).trim() !== "") return String(v).trim();
  }
  if (typeof headers === "object") {
    const target = String(name).toLowerCase();
    for (const [k, v] of Object.entries(headers)) {
      if (String(k).toLowerCase() === target && v !== null && v !== undefined && String(v).trim() !== "") {
        return String(v).trim();
      }
    }
  }
  return null;
}

/**
 * 精确解析服务端限速等待时长（毫秒）。
 * 支持：retry-after-ms、retry-after（秒或 HTTP-Date）、x-ratelimit-reset-after、
 * x-ratelimit-reset、SDK 错误对象中的 retryAfterMs / retryAfter（含 bigint）。
 * 返回值钳位在 [200, 120000] ms，无效时返回 null。
 */
function parseRetryAfterMs(headersOrValue, nowMs = Date.now()) {
  if (headersOrValue === null || headersOrValue === undefined) return null;

  if (typeof headersOrValue === "bigint") {
    const sec = Number(headersOrValue);
    return clampRetryAfterMs(sec * 1000);
  }
  if (typeof headersOrValue === "number") {
    return clampRetryAfterMs(headersOrValue * 1000);
  }
  if (typeof headersOrValue === "string") {
    const raw = headersOrValue.trim();
    if (!raw) return null;
    if (/^\d+(?:\.\d+)?$/.test(raw)) {
      return clampRetryAfterMs(Number(raw) * 1000);
    }
    const parsedDate = Date.parse(raw);
    if (Number.isFinite(parsedDate)) {
      return clampRetryAfterMs(parsedDate - nowMs);
    }
    return null;
  }

  if (typeof headersOrValue === "object") {
    // 1) SDK / 错误对象直出毫秒字段
    if (headersOrValue.retryAfterMs !== undefined && headersOrValue.retryAfterMs !== null) {
      const ms = typeof headersOrValue.retryAfterMs === "bigint"
        ? Number(headersOrValue.retryAfterMs)
        : Number(headersOrValue.retryAfterMs);
      const clamped = clampRetryAfterMs(ms);
      if (clamped !== null) return clamped;
    }
    if (headersOrValue.retryAfter !== undefined && headersOrValue.retryAfter !== null) {
      const parsed = parseRetryAfterMs(headersOrValue.retryAfter, nowMs);
      if (parsed !== null) return parsed;
    }
    if (headersOrValue.headers && headersOrValue.headers !== headersOrValue) {
      const nested = parseRetryAfterMs(headersOrValue.headers, nowMs);
      if (nested !== null) return nested;
    }

    // 2) HTTP 响应头（优先精确毫秒头）
    const raMs = readHeaderCaseInsensitive(headersOrValue, "retry-after-ms");
    if (raMs !== null && /^\d+(?:\.\d+)?$/.test(raMs)) {
      const clamped = clampRetryAfterMs(Number(raMs));
      if (clamped !== null) return clamped;
    }

    const ra = readHeaderCaseInsensitive(headersOrValue, "retry-after");
    if (ra !== null) {
      const parsed = parseRetryAfterMs(ra, nowMs);
      if (parsed !== null) return parsed;
    }

    const resetAfter = readHeaderCaseInsensitive(headersOrValue, "x-ratelimit-reset-after");
    if (resetAfter !== null && /^\d+(?:\.\d+)?$/.test(resetAfter)) {
      const clamped = clampRetryAfterMs(Number(resetAfter) * 1000);
      if (clamped !== null) return clamped;
    }

    const resetAt = readHeaderCaseInsensitive(headersOrValue, "x-ratelimit-reset");
    if (resetAt !== null && /^\d+(?:\.\d+)?$/.test(resetAt)) {
      const num = Number(resetAt);
      if (num > 1e12) return clampRetryAfterMs(num - nowMs);
      if (num > 1e9) return clampRetryAfterMs(num * 1000 - nowMs);
      return clampRetryAfterMs(num * 1000);
    }
  }
  return null;
}

function backoffMs(attempt, retryAfter) {
  const exactMs = parseRetryAfterMs(retryAfter);
  if (exactMs !== null) {
    return exactMs + Math.round(150 + Math.random() * 250);
  }
  const base = Math.min(60000, 3000 * 2 ** (attempt - 1));
  return base * (0.7 + Math.random() * 0.6);
}

class HttpClient {
  constructor({ headers = {}, bodyHeaders = {}, proxy = null, useProxy = false, timeout = 60000, browser = "chrome142", onRateLimit = null, rateLimitRotates = 0 } = {}) {
    this.headers = headers;
    this.bodyHeaders = bodyHeaders;
    this.proxy = proxy;
    this.useProxy = useProxy;
    this.timeout = timeout;
    this.browser = browser;
    // 429（IP 被限速）时回调：返回新的代理 URL 表示已换出口，返回 null 表示换不了。
    // 对齐 joincare 的 local_pool.rotate_on_429 —— 同一条 IP 上退避重试是白等。
    this.onRateLimit = onRateLimit;
    this.rateLimitRotates = Math.max(0, Number(rateLimitRotates) || 0);
    this.impit = this.#createImpit();
  }

  #createImpit() {
    return new Impit({
      browser: this.browser,
      proxyUrl: this.useProxy && this.proxy ? this.proxy : undefined,
      ignoreTlsErrors: true,
      timeout: this.timeout,
    });
  }

  setHeaders(headers, bodyHeaders) {
    this.headers = headers;
    if (bodyHeaders) this.bodyHeaders = bodyHeaders;
  }

  setBrowser(browser) {
    if (!browser || browser === this.browser) return;
    this.browser = browser;
    this.impit = this.#createImpit();
  }

  #proxyAgent() {
    if (!this.useProxy || !this.proxy) return null;
    return /^socks/i.test(this.proxy) ? new SocksProxyAgent(this.proxy) : new HttpsProxyAgent(this.proxy);
  }

  async lookupExitIp(timeout = 20000) {
    const agent = this.#proxyAgent();
    // proxy:false 必须显式写。axios 1.x 在 config.proxy 未设置时会自动读
    // HTTP_PROXY / HTTPS_PROXY 环境变量，并用它覆盖掉这里的 httpsAgent，
    // 于是探测请求走了系统代理（或直连），返回本机 IP ——
    // 症状就是「所有账号的出口 IP 一模一样」，而实际业务请求（impit）其实是好的。
    const opts = { timeout, proxy: false, ...(agent ? { httpsAgent: agent, httpAgent: agent } : {}) };
    const failures = [];
    for (const endpoint of IP_ENDPOINTS) {
      try {
        const response = await axios.get(endpoint.url, opts);
        const ip = endpoint.pick(response.data);
        if (ip) return String(ip);
        failures.push(`${endpoint.name}: 返回里没有 IP`);
      } catch (error) {
        failures.push(`${endpoint.name}: ${describeNetError(error)}`);
      }
    }
    this.lastExitError = failures.join(" | ");
    // 走代理时失败了就直接放弃：lookupGeo 也走同一个代理，再等一轮没有意义
    if (agent) return null;
    const geo = await this.lookupGeo();
    return geo?.ip || null;
  }

  async checkProxyIP(timeout = 20000) {
    if (!this.useProxy || !this.proxy) return this.lookupExitIp(timeout);
    this.lastExitError = null;
    const ip = await this.lookupExitIp(timeout);
    if (!ip) throw new Error(`无法检测代理出口 IP —— ${this.lastExitError || "未知原因"}`);
    return ip;
  }

  async lookupGeo() {
    try {
      const agent = this.#proxyAgent();
      const res = await axios.get("https://ipwho.is/", { proxy: false, ...(agent ? { httpsAgent: agent, httpAgent: agent } : {}), timeout: 20000 });
      if (res.data?.success === false) return null;
      return { ip: res.data?.ip, countryCode: res.data?.country_code, timezone: res.data?.timezone?.id };
    } catch {
      return null;
    }
  }

  async request(url, method, data = {}, options = {}) {
    if (!url || typeof url !== "string") throw new Error("请求地址无效");
    const m = String(method).toUpperCase();
    if (!["GET", "POST", "PUT", "DELETE", "PATCH"].includes(m)) throw new Error("不支持的请求方法");

    const { retries = 4, extraHeaders = {}, allowNetworkRetry = true } = options;
    const hasBody = m !== "GET" && m !== "DELETE";
    const merged = { ...this.headers, ...(hasBody ? this.bodyHeaders : {}), ...extraHeaders };
    const headers = Object.fromEntries(Object.entries(merged).filter(([, v]) => v !== undefined && v !== null));
    const fetchOptions = { method: m, headers, ...(hasBody ? { body: JSON.stringify(data ?? {}) } : {}) };

    let rotated = 0;
    for (let attempt = 1; attempt <= retries; attempt++) {
      try {
        const response = await this.impit.fetch(url, fetchOptions);
        const status = response.status;
        const text = await response.text();
        let json = null;
        try {
          json = text ? JSON.parse(text) : null;
        } catch {}

        // 429 优先换出口：限速通常绑在 IP 上，同一出口重试基本必然再次 429
        if (status === 429 && rotated < this.rateLimitRotates && typeof this.onRateLimit === "function") {
          let next = null;
          try {
            next = await this.onRateLimit();
          } catch (error) {
            log.warn(`429 换出口失败：${String(error?.message || error).slice(0, 100)}`);
          }
          if (next) {
            rotated += 1;
            this.proxy = next;
            this.useProxy = true;
            this.impit = this.#createImpit();
            log.warn(`HTTP 429（IP 限速），已换第 ${rotated} 个出口重试`);
            await sleepMs(800 + Math.random() * 1200);
            continue;
          }
        }

        const retryableStatus = status === 429 || (status >= 500 && allowNetworkRetry);
        if (retryableStatus && attempt < retries) {
          const wait = backoffMs(attempt, response.headers);
          log.warn(`HTTP ${status}，第 ${attempt}/${retries - 1} 次重试，${(wait / 1000).toFixed(1)} 秒后继续`);
          await sleepMs(wait);
          continue;
        }

        if (json === null && text) {
          return { success: false, status, error: normalizeError(null, status, text) || `返回的不是 JSON（HTTP ${status}）`, data: null, responseHeader: response.headers };
        }

        const ok = status < 400 && json?.success !== false;
        return {
          success: ok,
          status,
          data: json?.data ?? (ok ? json : null),
          error: ok ? null : normalizeError(json, status, text),
          raw: json,
          responseHeader: response.headers,
        };
      } catch (error) {
        const msg = error?.message || String(error);
        const transient = TRANSIENT_PATTERNS.some((p) => msg.includes(p));
        // 非幂等写操作（allowNetworkRetry=false）遇网络超时不盲重放，交由业务层先查列表对账防重复
        if (!allowNetworkRetry || attempt >= retries || !transient) {
          return { success: false, status: 0, error: msg, data: null };
        }
        const wait = backoffMs(attempt);
        log.warn(`网络异常，第 ${attempt}/${retries - 1} 次重试：${msg.slice(0, 120)}，${(wait / 1000).toFixed(1)} 秒后继续`);
        await sleepMs(wait);
      }
    }
    return { success: false, status: 0, error: "多次重试后仍然失败", data: null };
  }
}

HttpClient.parseRetryAfterMs = parseRetryAfterMs;
HttpClient.backoffMs = backoffMs;

module.exports = HttpClient;
