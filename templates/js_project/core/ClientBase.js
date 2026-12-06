const Logger = require("./Logger");
const SessionManager = require("./SessionManager");
const HttpClient = require("./HttpClient");
const settings = require("../config/config.js");
const { buildHeaders, buildClientHints } = require("./AntiDetect");
const { upgradeFingerprint, applyGeo } = require("./Fingerprint");

class ClientBase {
  constructor({
    accountIndex = 0,
    proxy = null,
    useProxy = false,
    sessionFile = "session_fingerprints.json",
    baseHeaders = {},
    siteUrl = null,
    logPrefix = "QMS",
    deviceCategory = null,
    sendClientHints = false,
    address = "",
    totalAccounts = 0,
    networkLabel = "",
    onRateLimit = null,
  } = {}) {
    this.accountIndex = accountIndex;
    this.totalAccounts = totalAccounts;
    this.proxy = proxy;
    this.useProxy = useProxy;
    this.onRateLimit = onRateLimit;
    this.networkLabel = networkLabel || (useProxy ? "代理" : "直连");
    this.proxyIP = null;
    this.sessionId = null;
    this.fingerprint = null;
    this.baseHeaders = baseHeaders;
    this.siteUrl = siteUrl;
    this.headers = {};
    this.bodyHeaders = {};
    this.deviceCategory = deviceCategory;
    this.sendClientHints = sendClientHints;

    this.sessions = new SessionManager(sessionFile);
    this.logger = new Logger({
      prefix: logPrefix,
      accountIndex,
      totalAccounts,
      useProxy,
      address,
      networkLabel: this.networkLabel,
      proxyUrl: proxy,
      getProxyIP: () => this.proxyIP,
    });
    this.http = null;
  }

  log(msg, type) {
    this.logger.log(msg, type);
  }

  setSession(sessionId, options = {}) {
    this.sessionId = String(sessionId);
    this.fingerprint = this.sessions.getOrCreate(this.sessionId, {
      deviceCategory: this.deviceCategory,
      ...options,
    });
    if (upgradeFingerprint(this.fingerprint)) this.sessions.set(this.sessionId, this.fingerprint);
    this.#applyFingerprint();
    return this.fingerprint;
  }

  async syncGeo() {
    if (!this.http || this.fingerprint?.geoLocked) return null;
    const geo = await this.http.lookupGeo();
    if (geo?.ip) {
      this.proxyIP = geo.ip;
      this.logger.setNetwork({ label: this.networkLabel, proxyUrl: this.proxy, realIp: geo.ip });
    }
    if (applyGeo(this.fingerprint, geo)) {
      this.sessions.set(this.sessionId, this.fingerprint);
      this.#applyFingerprint();
    }
    return geo;
  }

  #applyFingerprint() {
    const { common, body } = buildHeaders(this.fingerprint, { siteUrl: this.siteUrl, baseHeaders: this.baseHeaders });
    this.headers = this.sendClientHints ? { ...common, ...buildClientHints(this.fingerprint) } : common;
    this.bodyHeaders = body;

    if (this.http) {
      this.http.setHeaders(this.headers, this.bodyHeaders);
      this.http.setBrowser(this.fingerprint.impitBrowser);
    } else {
      this.http = new HttpClient({
        headers: this.headers,
        bodyHeaders: this.bodyHeaders,
        proxy: this.proxy,
        useProxy: this.useProxy,
        browser: this.fingerprint.impitBrowser,
        onRateLimit: this.onRateLimit,
        rateLimitRotates: settings.RATE_LIMIT_ROTATE_TRIES,
      });
    }
  }

  setExtraHeaders(extra = {}) {
    const clean = Object.fromEntries(Object.entries(extra).filter(([, v]) => v != null));
    this.headers = { ...this.headers, ...clean };
    if (this.http) this.http.setHeaders(this.headers);
  }

  async checkProxyIP(timeout) {
    if (!this.http) throw new Error("HTTP 客户端尚未初始化，请先调用 setSession()");
    if (this.useProxy && this.proxy) {
      this.proxyIP = await this.http.checkProxyIP(timeout);
    } else {
      this.proxyIP = await this.http.lookupExitIp(timeout);
    }
    this.logger.setNetwork({ label: this.networkLabel, proxyUrl: this.proxy, realIp: this.proxyIP });
    return this.proxyIP;
  }

  // 换一个代理出口。impit 实例把 proxyUrl 绑死在构造时，所以必须整体重建 HTTP 客户端。
  applyProxy(proxyUrl) {
    this.proxy = proxyUrl || null;
    this.useProxy = Boolean(proxyUrl);
    this.proxyIP = null;
    this.http = null;
    this.#applyFingerprint();
    this.logger.setNetwork({ label: this.networkLabel, proxyUrl: this.proxy, realIp: null });
    return this.proxy;
  }

  async makeRequest(url, method, data = {}, options = {}) {
    if (!this.http) {
      throw new Error("HTTP 客户端尚未初始化，请先调用 setSession()");
    }
    return this.http.request(url, method, data, options);
  }
}

module.exports = ClientBase;
