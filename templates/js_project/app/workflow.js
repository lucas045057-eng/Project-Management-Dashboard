"use strict";
/**
 * 运行流程层 (app/workflow.js)
 */

const {
  DailyTaskLedger,
  appendInviteWallet,
  parseAccountRange,
  utcNowStr,
  utcToday,
} = require("../core/accountStore");
const { loadMailboxes } = require("../core/mailOtp");
const { ProjectAPI } = require("./api");
const { paint, printBanner, printProgress, printSummary } = require("../ui/console");

class ProjectRunner {
  constructor({ projectName, paths, configs, walletEntries, accounts, ledgerStore, solver }) {
    this.projectName = projectName;
    this.paths = paths;
    this.configs = configs;
    this.cfg = configs.config;
    this.proxyCfg = configs.proxy;
    this.solverCfg = configs.solver;
    this.mailCfg = configs.mail;
    this.walletEntries = walletEntries;
    this.keyByAddr = new Map(walletEntries.map((e) => [e.address.toLowerCase(), e.privateKey]));
    this.accounts = accounts;
    this.ledgerStore = ledgerStore;
    this.solver = solver;
    this.tzMode = String(this.cfg.daily_timezone || this.proxyCfg.daily_timezone || "UTC");
    this.domain = String(this.cfg.project?.domain || "example.com");
  }

  printModeBanner(modeLabel) {
    printBanner({
      projectName: this.projectName,
      domain: this.domain,
      modeLabel,
      accountSource: "config/wallets.txt",
      accountCount: this.accounts.length,
      proxyMode: String(this.proxyCfg.mode || "direct"),
      dailyTz: this.tzMode,
      todayStr: utcToday(this.tzMode),
    });
  }

  _emitAutoSummary(total, success, skipped, failed, elapsedSec) {
    const payload = {
      project: this.projectName,
      utc_date: utcToday("UTC"),
      utc_time: utcNowStr(),
      total,
      success,
      skipped,
      failed,
      elapsed_sec: Number(elapsedSec.toFixed(2)),
    };
    console.log(`[AUTO_SUMMARY] ${JSON.stringify(payload)}`);
  }

  async runPreflight() {
    this.printModeBanner("开跑前环境与配置自检 (preflight)");
    const mailboxes = loadMailboxes(this.paths.emailsFile, this.mailCfg);
    const localReady = await this.solver.isLocalReady();
    console.log(`  ${paint("📁 默认配置", "cyan")} : ${this.paths.defaultsDir || "仅项目本地"}`);
    console.log(`  ${paint("🔑 主号私钥", "cyan")} : ${this.walletEntries.length} 个 (config/wallets.txt)`);
    console.log(`  ${paint("🌐 代理模式", "cyan")} : ${this.proxyCfg.mode || "direct"}`);
    console.log(`  ${paint("🛡️ 本地打码", "cyan")} : ${localReady ? "已在线" : "未启动（运行时按需拉起）"}`);
    console.log(`  ${paint("📧 接码邮箱", "cyan")} : ${mailboxes.length} 个`);
    return 0;
  }

  async _processOne(idx1, row, dailyLedger, { force = false, queryOnly = false } = {}) {
    const today = utcToday(this.tzMode);
    const addr = row.WalletAddress || "";
    if (row.SkipReason) {
      dailyLedger.updateStatus(idx1, "跳过", { error: row.SkipReason, walletAddress: addr });
      return "skipped";
    }
    if (row.CooldownUntilUTC && today <= row.CooldownUntilUTC.slice(0, 10)) {
      dailyLedger.updateStatus(idx1, "跳过", { error: `冷却至 ${row.CooldownUntilUTC}`, walletAddress: addr });
      return "skipped";
    }
    if (!queryOnly && !force && this.cfg.skip_done_today !== false && String(row.Status || "").startsWith(`DONE_${today}`)) {
      dailyLedger.updateStatus(idx1, "已完成", { points: row.Points, walletAddress: addr });
      return "skipped";
    }

    const pk = this.keyByAddr.get(addr.toLowerCase()) || "";
    if (!pk) {
      dailyLedger.updateStatus(idx1, "失败", { error: "缺少私钥", walletAddress: addr });
      return "failed";
    }

    dailyLedger.updateStatus(idx1, "进行中", { walletAddress: addr });
    const api = new ProjectAPI({ projectCfg: this.cfg });
    try {
      if (queryOnly) {
        const st = await api.fetchState(addr);
        if (st.points !== undefined) row.Points = String(st.points);
        if (st.inviteCode) row.InviteCode = String(st.inviteCode);
        row.LastRunUTC = utcNowStr();
        row.LastError = "";
        this.ledgerStore.save(this.accounts);
        dailyLedger.updateStatus(idx1, "已完成", { points: row.Points, walletAddress: addr });
        return "success";
      }

      const before = await api.fetchState(addr);
      if (before.checkedIn) {
        row.Status = `DONE_${today}`;
        row.LastRunUTC = utcNowStr();
        this.ledgerStore.save(this.accounts);
        dailyLedger.updateStatus(idx1, "已完成", { points: row.Points, walletAddress: addr });
        return "skipped";
      }

      let cfToken = "";
      if (api.turnstileSitekey) {
        cfToken =
          (await this.solver.solveTurnstile({
            websiteUrl: api.frontendUrl,
            websiteKey: api.turnstileSitekey,
            userAgent: api.userAgent,
          })) || "";
        if (!cfToken) throw new Error("Turnstile 打码获取失败");
      }

      await api.executeCheckin(addr, pk, { turnstileToken: cfToken });
      row.Status = `DONE_${today}`;
      row.LastError = "";
      row.LastRunUTC = utcNowStr();
      this.ledgerStore.save(this.accounts);
      dailyLedger.updateStatus(idx1, "已完成", { points: row.Points, walletAddress: addr });
      return "success";
    } catch (err) {
      const msg = String(err?.message || err).slice(0, 200);
      row.Status = `FAILED_${today}`;
      row.LastError = msg;
      row.LastRunUTC = utcNowStr();
      this.ledgerStore.save(this.accounts);
      dailyLedger.updateStatus(idx1, "失败", { error: msg, walletAddress: addr });
      return "failed";
    }
  }

  async runDaily({ rangeSpec = "all", workers = 0, force = false, queryOnly = false } = {}) {
    const label = queryOnly ? "查询模式" : force ? "强制重跑" : "日常自动任务";
    this.printModeBanner(label);

    const dailyLedger = new DailyTaskLedger(this.paths.dailyDir, null, this.tzMode);
    dailyLedger.syncAccounts(this.accounts);

    if (this.accounts.length === 0) {
      console.log(paint("⚠️ config/wallets.txt 尚未填入主号私钥！", "warn"));
      this._emitAutoSummary(0, 0, 0, 0, 0);
      return 0;
    }

    const selected = parseAccountRange(rangeSpec, this.accounts.length);
    const maxW = Math.max(1, Number(workers || this.cfg.concurrency?.workers || 5));
    const t0 = Date.now();
    let success = 0;
    let skipped = 0;
    let failed = 0;
    let cursor = 0;
    let done = 0;

    const workerLoop = async () => {
      while (cursor < selected.length) {
        const idx0 = selected[cursor++];
        const res = await this._processOne(idx0 + 1, this.accounts[idx0], dailyLedger, { force, queryOnly });
        if (res === "success") success++;
        else if (res === "skipped") skipped++;
        else failed++;
        done++;
        if (done % 10 === 0 || done === selected.length) printProgress(done, selected.length);
      }
    };

    const runners = Array.from({ length: Math.min(maxW, Math.max(1, selected.length)) }, () => workerLoop());
    await Promise.all(runners);

    const elapsed = (Date.now() - t0) / 1000;
    printSummary({ doneN: success, skippedN: skipped, partialN: 0, failN: failed });
    this._emitAutoSummary(selected.length, success, skipped, failed, elapsed);
    return failed === 0 ? 0 : 1;
  }

  async runInvite({ count = 1 } = {}) {
    this.printModeBanner("拉新邀请模式");
    let ok = 0;
    let fail = 0;
    for (let i = 0; i < Math.max(1, count); i++) {
      try {
        appendInviteWallet(this.paths.inviteFile);
        ok++;
      } catch (err) {
        fail++;
        console.error(paint(`❌ 拉新生成小号失败: ${err.message}`, "err"));
      }
    }
    this._emitAutoSummary(ok + fail, ok, 0, fail, 0);
    return fail === 0 ? 0 : 1;
  }

  async runAuto({ action = "daily", rangeSpec = "all", workers = 0 } = {}) {
    if (action === "preflight") return await this.runPreflight();
    if (action === "query") return await this.runDaily({ rangeSpec, workers, queryOnly: true });
    if (action === "force") return await this.runDaily({ rangeSpec, workers, force: true });
    if (action === "invite") return await this.runInvite({ count: 1 });
    return await this.runDaily({ rangeSpec, workers, force: false });
  }
}

module.exports = { ProjectRunner };
