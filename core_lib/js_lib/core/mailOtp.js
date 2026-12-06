"use strict";
/**
 * 邮箱验证码接收底座 (core/mailOtp.js)
 * 吸收 Alphio v13 小水滴/HeiEmail 双通道与休眠邮箱唤醒、新鲜度快照提取。
 */

const fs = require("fs");

const BUJIDIAN_MAIL_URL = "https://api.bujidian.com/getMailInfo";
const BUJIDIAN_WEB_SEARCH_URL = "https://web.bujidian.net/searchMailboxList";
const BUJIDIAN_ROUSE_URL = "https://api.heiemail.com/rouseMailbox";

function maskEmail(email) {
  const s = String(email || "").trim();
  if (!s.includes("@")) return s;
  const [left, dom] = s.split("@", 2);
  const masked = left.length <= 2 ? (left[0] || "*") + "***" : `${left.slice(0, 2)}***${left.slice(-1)}`;
  return `${masked}@${dom}`;
}

function parseMailboxLine(line, { fallbackClientId = "", fallbackAuthCode = "" } = {}) {
  const text = String(line || "").trim();
  if (!text || text.startsWith("#") || text.includes("示例") || text.includes("在此填入")) return null;
  const parts = text.includes("----")
    ? text.split("----").map((p) => p.trim()).filter(Boolean)
    : text.split(/[\t|,;；\s]+/).map((p) => p.trim()).filter(Boolean);
  const emailIdx = parts.findIndex((p) => /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/.test(p));
  if (emailIdx < 0) return null;
  const email = parts[emailIdx];
  const after = parts.slice(emailIdx + 1);
  const pwd = after[0] || parts[emailIdx - 1] || "";
  return {
    email,
    mailPassword: pwd,
    clientId: after[1] || fallbackClientId,
    authCode: after[2] || fallbackAuthCode,
  };
}

function loadMailboxes(filePath, mailCfg = {}) {
  if (!filePath || !fs.existsSync(filePath)) return [];
  const b = mailCfg.bujidian || {};
  const lines = fs.readFileSync(filePath, "utf8").replace(/^\uFEFF/, "").split(/\r?\n/);
  return lines
    .map((ln) => parseMailboxLine(ln, { fallbackClientId: b.client_id || "", fallbackAuthCode: b.auth_code || "" }))
    .filter(Boolean);
}

function extractVerificationCodes(body, extraPatterns = []) {
  const visible = String(body || "")
    .replace(/<(style|script)\b[^>]*>[\s\S]*?<\/\1>/gi, " ")
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/\s+/g, " ")
    .trim();

  const patterns = [
    ...extraPatterns,
    /(?:with\s+the\s+code\s+below|code\s+below)\s*[:：-]?\s*(?<!\d)(\d{6})(?!\d)/gi,
    /verify\s+your\s+email\s+address.{0,180}?(?<!\d)(\d{6})(?!\d)/gi,
    /verification\s+code(?:\s+is|:|：)?\s*(?<!\d)(\d{6})(?!\d)/gi,
    /验证码.{0,60}?(?<!\d)(\d{6})(?!\d)/gi,
  ];
  const found = [];
  for (const rawPat of patterns) {
    const re = typeof rawPat === "string" ? new RegExp(rawPat, "gi") : rawPat;
    for (const m of visible.matchAll(re)) {
      const code = m[1] || m[0];
      if (code && !found.includes(code)) found.push(code);
    }
  }
  if (found.length > 0) return found;
  const uniq = Array.from(new Set(Array.from(visible.matchAll(/(?<!\d)(\d{6})(?!\d)/g), (m) => m[1])));
  return uniq.length === 1 ? uniq : [];
}

function selectFreshVerificationCode(contents, ignoredCodes = new Set(), extraPatterns = []) {
  for (const content of contents) {
    for (const code of extractVerificationCodes(content, extraPatterns)) {
      if (!ignoredCodes.has(code)) return code;
    }
  }
  return null;
}

class BujidianMailClient {
  constructor(mailCfg = {}) {
    const b = mailCfg.bujidian || {};
    this.webAuth = String(b.web_auth || "").trim();
    this.serverNode = String(b.server_node || "4").trim() || "4";
    this.sender = String(b.sender || "").trim();
    this.fetchNum = Math.max(1, Number(b.fetch_num || 5));
    this.wakeOnTimeout = b.wake_on_timeout !== false;
    this.wakeWaitMs = Math.max(0, Number(b.wake_wait_seconds || 3) * 1000);
    this.waitMs = Math.max(1000, Number(mailCfg.wait_seconds || 30) * 1000);
    this.pollIntervalMs = Math.max(500, Number(mailCfg.poll_interval_seconds || 6) * 1000);
    this.extraPatterns = mailCfg.code_patterns || [];
  }

  _collectContents(obj, out = []) {
    if (typeof obj === "string") {
      if (obj.trim() && !out.includes(obj.trim())) out.push(obj.trim());
    } else if (Array.isArray(obj)) {
      for (const item of obj) this._collectContents(item, out);
    } else if (obj && typeof obj === "object") {
      for (const k of ["content", "html", "text", "body", "data", "list", "items", "mails", "messages", "mail_list", "mailList"]) {
        if (k in obj) this._collectContents(obj[k], out);
      }
    }
    return out;
  }

  async _findMailboxId(email) {
    const res = await fetch(BUJIDIAN_WEB_SEARCH_URL, {
      method: "POST",
      headers: { "content-type": "application/json;charset=UTF-8", origin: "https://web.bujidian.net" },
      body: JSON.stringify({ keyword: email, auth: this.webAuth, page: 1 }),
      signal: AbortSignal.timeout(20000),
    });
    const body = await res.json();
    const target = email.toLowerCase();
    for (const entry of body?.body || []) {
      const name = String(entry?.name || entry?.email || "").toLowerCase();
      const packed = String(entry?.mailbox || "").toLowerCase();
      if (name === target || packed.startsWith(target + "----")) return String(entry.id || "");
    }
    return "";
  }

  async fetchMail(mailbox) {
    if (this.webAuth) {
      try {
        const mid = await this._findMailboxId(mailbox.email);
        if (mid) {
          const url = `https://api${this.serverNode}.heiemail.com/getMailListOne`;
          const form = new URLSearchParams({ auth: this.webAuth, id: mid, num: String(this.fetchNum), type: "1" });
          const res = await fetch(url, { method: "POST", body: form, signal: AbortSignal.timeout(20000) });
          const contents = this._collectContents(await res.json());
          if (contents.length > 0) return { ok: true, contents };
        }
      } catch {}
    }
    try {
      const qs = new URLSearchParams({ name: mailbox.email, pwd: mailbox.mailPassword });
      if (this.sender) qs.set("sender", this.sender);
      const res = await fetch(`${BUJIDIAN_MAIL_URL}?${qs}`, { signal: AbortSignal.timeout(20000) });
      const contents = this._collectContents(await res.json());
      if (contents.length > 0) return { ok: true, contents };
    } catch {}
    return { ok: false, contents: [] };
  }

  async wakeMailbox(mailbox) {
    if (!this.webAuth) return false;
    try {
      const mid = await this._findMailboxId(mailbox.email);
      if (!mid) return false;
      const form = new URLSearchParams({ auth: this.webAuth, id: mid });
      const res = await fetch(BUJIDIAN_ROUSE_URL, { method: "POST", body: form, signal: AbortSignal.timeout(20000) });
      const body = await res.json();
      return String(body?.status) === "10000";
    } catch {
      return false;
    }
  }

  async waitForFreshCode(mailbox, ignoredCodes = new Set(), onWakeResend = null) {
    const deadline = Date.now() + this.waitMs;
    const pollOnce = async () => {
      const r = await this.fetchMail(mailbox);
      return r.ok ? selectFreshVerificationCode(r.contents, ignoredCodes, this.extraPatterns) : null;
    };
    while (Date.now() < deadline) {
      const code = await pollOnce();
      if (code) return code;
      await new Promise((r) => setTimeout(r, Math.min(this.pollIntervalMs, Math.max(100, deadline - Date.now()))));
    }
    if (this.wakeOnTimeout && this.webAuth && (await this.wakeMailbox(mailbox))) {
      if (this.wakeWaitMs > 0) await new Promise((r) => setTimeout(r, this.wakeWaitMs));
      if (typeof onWakeResend === "function") await onWakeResend();
      const extraDeadline = Date.now() + Math.min(this.waitMs, 20000);
      while (Date.now() < extraDeadline) {
        const code = await pollOnce();
        if (code) return code;
        await new Promise((r) => setTimeout(r, this.pollIntervalMs));
      }
    }
    return null;
  }
}

module.exports = {
  maskEmail,
  parseMailboxLine,
  loadMailboxes,
  extractVerificationCodes,
  selectFreshVerificationCode,
  BujidianMailClient,
};
