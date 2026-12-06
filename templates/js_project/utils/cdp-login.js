"use strict";

const path = require("path");

function fallbackNormalizeSession(raw) {
  if (!raw) return null;
  if (typeof raw === "object") return raw;
  const text = String(raw).trim();
  if (!text) return null;
  try {
    const parsed = JSON.parse(text);
    return parsed && typeof parsed === "object" ? parsed : { token: text };
  } catch {
    return { token: text };
  }
}

class FallbackTokenStore {
  constructor() {
    this._mem = new Map();
  }
  save(id, session) {
    this._mem.set(String(id), session);
  }
  get(id) {
    return this._mem.get(String(id)) || null;
  }
}

let normalizeSession = fallbackNormalizeSession;
try {
  ({ normalizeSession } = require("./session-parser"));
} catch {
  normalizeSession = fallbackNormalizeSession;
}

let TokenStore = FallbackTokenStore;
try {
  ({ TokenStore } = require("./token-store"));
} catch {
  TokenStore = FallbackTokenStore;
}

function loadPlaywright() {
  try {
    return require("playwright");
  } catch {
    throw new Error("未安装 Playwright，请先执行 npm install");
  }
}

function pageMatchesOrigin(page, origin) {
  if (!origin) return true;
  try {
    return new URL(page.url()).origin === new URL(origin).origin;
  } catch {
    return false;
  }
}

class CdpLogin {
  constructor({
    storageKey = process.env.LOGIN_STORAGE_KEY || "",
    origin = process.env.LOGIN_ORIGIN || "",
    tokenStore = new TokenStore(process.env.TOKEN_STORE_FILE || undefined),
    playwrightFactory = loadPlaywright,
    logger = null,
    connectTimeoutMs = Number(process.env.CDP_CONNECT_TIMEOUT_MS || 5000),
    pollMs = Number(process.env.LOGIN_POLL_MS || 1000),
  } = {}) {
    this.storageKey = storageKey;
    this.origin = origin;
    this.tokenStore = tokenStore;
    this.playwrightFactory = playwrightFactory;
    this.logger = logger;
    this.connectTimeoutMs = connectTimeoutMs;
    this.pollMs = pollMs;
  }

  async readFromCdp({ port, origin = this.origin, storageKey = this.storageKey } = {}) {
    if (!port) throw new Error("读取登录会话需要 CDP 端口");
    if (!storageKey) throw new Error("读取登录会话需要 LOGIN_STORAGE_KEY");
    const { chromium } = this.playwrightFactory();
    const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`, {
      timeout: this.connectTimeoutMs,
    });
    const pages = [];
    for (const context of browser.contexts()) {
      for (const page of context.pages()) pages.push(page);
    }
    for (const page of pages) {
      if (!pageMatchesOrigin(page, origin)) continue;
      const raw = await page.evaluate(key => window.localStorage.getItem(key), storageKey);
      const session = normalizeSession(raw);
      if (session) {
        return { ...session, pageUrl: page.url(), cdpPort: Number(port) };
      }
    }
    return null;
  }

  async login({ id, port, profileDir = null, loginUrl = this.origin, timeoutMs = 180000 } = {}) {
    let session = await this.readFromCdp({ port });
    if (!session && profileDir && loginUrl) {
      session = await this.waitForManualLogin({ profileDir, loginUrl, timeoutMs });
    }
    if (!session) throw new Error("未检测到登录会话，请先在浏览器中完成登录");
    if (id) this.tokenStore.save(id, session);
    this.logger?.success?.("登录会话已读取并保存");
    return session;
  }

  async waitForManualLogin({ profileDir, loginUrl, timeoutMs }) {
    const { chromium } = this.playwrightFactory();
    const context = await chromium.launchPersistentContext(path.resolve(profileDir), {
      headless: false,
      channel: process.env.CHROME_CHANNEL || undefined,
    });
    try {
      const page = context.pages()[0] || await context.newPage();
      await page.goto(loginUrl, { waitUntil: "domcontentloaded", timeout: Number(process.env.LOGIN_NAV_TIMEOUT_MS || 30000) });
      const deadline = Date.now() + timeoutMs;
      while (Date.now() < deadline) {
        const raw = await page.evaluate(key => window.localStorage.getItem(key), this.storageKey);
        const session = normalizeSession(raw);
        if (session) return { ...session, pageUrl: page.url() };
        await new Promise(resolve => setTimeout(resolve, this.pollMs));
      }
      return null;
    } finally {
      await context.close();
    }
  }
}

const GREASE_CHARS = [" ", "(", ":", "-", ".", "/", ")", ";", "=", "?", "_"];
const GREASE_VERSIONS = ["8", "99", "24"];
const GREASE_ORDERS = [
  [0, 1, 2],
  [0, 2, 1],
  [1, 0, 2],
  [1, 2, 0],
  [2, 0, 1],
  [2, 1, 0],
];

/**
 * 根据原始 Chrome UA 构造完整 CDP User-Agent 覆写参数（含 userAgentMetadata），
 * 彻底清除 HeadlessChrome 特征，确保导航首包即携带真实桌面 Chrome Client Hints。
 */
function buildChromeUaOverride(rawUa = "", { language = "en-US", arch = null } = {}) {
  const defaultUa =
    process.platform === "darwin"
      ? "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
      : process.platform === "linux"
        ? "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
        : "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36";

  const cleanUa = String(rawUa || defaultUa)
    .replace(/HeadlessChrome\//gi, "Chrome/")
    .replace(/\bHeadless\b/gi, "")
    .replace(/\s{2,}/g, " ")
    .trim() || defaultUa;

  const verMatch = cleanUa.match(/Chrome\/(\d+(?:\.\d+){0,3})/);
  const fullVersion = verMatch ? verMatch[1] : "135.0.0.0";
  const majorNum = Number(fullVersion.split(".")[0]) || 135;
  const major = String(majorNum);

  const isMac = /Macintosh|Mac OS X/i.test(cleanUa);
  const isLinux = !isMac && /Linux/i.test(cleanUa);
  const platform = isMac ? "macOS" : isLinux ? "Linux" : "Windows";
  const navPlatform = isMac ? "MacIntel" : isLinux ? "Linux x86_64" : "Win32";
  const platformVersion = isMac ? "14.6.1" : isLinux ? "6.6.0" : "15.0.0";
  const resolvedArch = arch || (isMac && process.arch === "arm64" ? "arm" : "x86");

  const greaseBrand = `Not${GREASE_CHARS[majorNum % 11]}A${GREASE_CHARS[(majorNum + 1) % 11]}Brand`;
  const greaseVer = GREASE_VERSIONS[majorNum % 3];
  const baseBrands = [
    { brand: greaseBrand, version: greaseVer },
    { brand: "Chromium", version: major },
    { brand: "Google Chrome", version: major },
  ];
  const baseFullBrands = [
    { brand: greaseBrand, version: `${greaseVer}.0.0.0` },
    { brand: "Chromium", version: fullVersion },
    { brand: "Google Chrome", version: fullVersion },
  ];
  const order = GREASE_ORDERS[majorNum % 6];
  const brands = order.map((idx) => baseBrands[idx]);
  const fullVersionList = order.map((idx) => baseFullBrands[idx]);

  const lang = String(language || "en-US").trim() || "en-US";
  const shortLang = lang.split(",")[0].trim().split("-")[0] || "en";
  const acceptLanguage = lang.includes(",") ? lang : `${lang},${shortLang};q=0.9`;

  return {
    userAgent: cleanUa,
    acceptLanguage,
    platform: navPlatform,
    userAgentMetadata: {
      brands,
      fullVersionList,
      fullVersion,
      platform,
      platformVersion,
      architecture: resolvedArch,
      model: "",
      mobile: false,
      bitness: "64",
      wow64: false,
    },
  };
}

/**
 * 在导航首包前通过 CDP 覆写 UA 与完整 Client Hints，并清理 navigator.webdriver。
 */
async function applyStealthUaOverride(context, page, { rawUa = "", language = "en-US", arch = null } = {}) {
  let detectedUa = rawUa;
  if (!detectedUa && page && typeof page.evaluate === "function") {
    try {
      detectedUa = await page.evaluate(() => navigator.userAgent);
    } catch {
      detectedUa = "";
    }
  }
  const override = buildChromeUaOverride(detectedUa, { language, arch });

  if (context && typeof context.newCDPSession === "function" && page) {
    try {
      const cdp = await context.newCDPSession(page);
      await cdp.send("Network.enable").catch(() => {});
      await cdp.send("Network.setUserAgentOverride", override).catch(() => {});
      await cdp.send("Emulation.setUserAgentOverride", override).catch(() => {});
    } catch {
      // 某些非 Chromium 或已关闭会话忽略 CDP 覆写异常
    }
  }

  const initScript = () => {
    try {
      const proto = Object.getPrototypeOf(navigator);
      if (proto && Object.prototype.hasOwnProperty.call(proto, "webdriver")) {
        delete proto.webdriver;
      }
      Object.defineProperty(navigator, "webdriver", {
        get: () => undefined,
        configurable: true,
      });
    } catch {}
  };
  if (context && typeof context.addInitScript === "function") {
    await context.addInitScript(initScript).catch(() => {});
  } else if (page && typeof page.addInitScript === "function") {
    await page.addInitScript(initScript).catch(() => {});
  }

  return override;
}

module.exports = {
  CdpLogin,
  pageMatchesOrigin,
  buildChromeUaOverride,
  applyStealthUaOverride,
};
