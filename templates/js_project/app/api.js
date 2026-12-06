"use strict";
/**
 * 接口层 (app/api.js)
 * 将抓包还原出的 HTTP 登录、状态查询、签到、领取与邀请提交接口写在这里。
 */

class ProjectAPI {
  constructor({ projectCfg = {}, userAgent = "" } = {}) {
    const proj = projectCfg.project || {};
    const req = projectCfg.request || {};
    this.baseUrl = String(proj.base_url || "https://api.example.com").replace(/\/+$/, "");
    this.frontendUrl = String(proj.frontend_url || "https://app.example.com").replace(/\/+$/, "");
    this.turnstileSitekey = String(proj.turnstile_sitekey || "").trim();
    this.timeoutMs = Math.max(5000, Number(req.timeout_seconds || 30) * 1000);
    this.userAgent =
      userAgent ||
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";
  }

  async fetchState(walletAddress) {
    // TODO: 替换为真实状态查询接口
    return { wallet: walletAddress, checkedIn: false, points: 0, inviteCode: "" };
  }

  async executeCheckin(walletAddress, privateKey, { turnstileToken = "" } = {}) {
    // TODO: 替换为真实签到/任务接口
    return { ok: true, pointsDelta: 0 };
  }
}

module.exports = { ProjectAPI };
