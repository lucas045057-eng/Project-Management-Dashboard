"use strict";
/**
 * 兼容旧入口的极简横幅模块 (core/banner.js -> uiConsole.js)
 */
const { printBanner } = require("./uiConsole");

function displayBanner(opts = {}) {
  printBanner({
    projectName: opts.projectName || "Auto-Factory",
    domain: opts.domain || "example.com",
    modeLabel: opts.modeLabel || "自动化任务",
    accountSource: opts.accountSource || "config/wallets.txt",
    accountCount: opts.accountCount || 0,
    proxyMode: opts.proxyMode || "direct",
    dailyTz: opts.dailyTz || "UTC",
    todayStr: opts.todayStr || "",
  });
}

module.exports = { displayBanner };
