"use strict";
/**
 * 统一控制台 UI 风格模块 (core/uiConsole.js)
 * 对齐 JoinCare 极简工程风格：青色圆角运行信息卡片、平铺菜单、品红汇总框，无冗余装饰图案。
 * 内置群友端轻量运行期版本自检提醒（仅当存在 .autofactory/updater_config.json 时激活）。
 */

const fs = require("fs");
const path = require("path");
const http = require("http");
const https = require("https");

const BOX_WIDTH = 61;
const ANSI_RE = /\x1b\[[0-9;]*m/g;
const UPDATE_CHECK_COOLDOWN_MS = 600 * 1000;
let lastUpdateCheckAt = 0;
let cachedUpdateNotice = null;

const STYLE = {
  done: "\x1b[1;92m",
  err: "\x1b[1;91m",
  norm: "\x1b[36m",
  warn: "\x1b[93m",
  bold: "\x1b[1m",
  cyan: "\x1b[36m",
  magenta: "\x1b[95m",
  yellow: "\x1b[93m",
  green: "\x1b[92m",
  red: "\x1b[91m",
  gray: "\x1b[90m",
};

function isColorEnabled() {
  if (process.env.NO_COLOR) return false;
  return Boolean(process.stdout && process.stdout.isTTY);
}

function paint(text, kind = "norm") {
  const s = String(text ?? "");
  if (!isColorEnabled() || !STYLE[kind]) return s;
  return `${STYLE[kind]}${s}\x1b[0m`;
}

function isWideCodePoint(cp) {
  return (
    (cp >= 0x1100 && cp <= 0x115f) ||
    (cp >= 0x2e80 && cp <= 0xa4cf) ||
    (cp >= 0xac00 && cp <= 0xd7a3) ||
    (cp >= 0xf900 && cp <= 0xfaff) ||
    (cp >= 0xfe10 && cp <= 0xfe6f) ||
    (cp >= 0xff00 && cp <= 0xff60) ||
    (cp >= 0xffe0 && cp <= 0xffe6) ||
    (cp >= 0x1f300 && cp <= 0x1faff) ||
    (cp >= 0x2600 && cp <= 0x27bf)
  );
}

function dispWidth(text) {
  let w = 0;
  for (const ch of String(text ?? "")) {
    const cp = ch.codePointAt(0) || 0;
    if (cp === 0 || (cp >= 0x200b && cp <= 0x200d) || cp === 0xfe0f) continue;
    w += isWideCodePoint(cp) ? 2 : 1;
  }
  return w;
}

function visibleWidth(text) {
  return dispWidth(String(text ?? "").replace(ANSI_RE, ""));
}

function boxTop(color = "cyan") {
  return paint("╭" + "─".repeat(BOX_WIDTH) + "╮", color);
}

function boxMid(color = "cyan") {
  return paint("├" + "─".repeat(BOX_WIDTH) + "┤", color);
}

function boxBottom(color = "cyan") {
  return paint("╰" + "─".repeat(BOX_WIDTH) + "╯", color);
}

function boxLine(content = "", color = "cyan") {
  const inner = BOX_WIDTH - 2;
  const gap = Math.max(0, inner - visibleWidth(content));
  return `${paint("│", color)} ${content}${" ".repeat(gap)} ${paint("│", color)}`;
}

function clipVisible(text, maxCols) {
  const s = String(text ?? "").replace(/\s+/g, " ").trim();
  if (visibleWidth(s) <= maxCols) return s;
  let out = "";
  let used = 0;
  for (const ch of s) {
    const w = dispWidth(ch);
    if (used + w + 1 > maxCols) break;
    out += ch;
    used += w;
  }
  return `${out}…`;
}

function parseSemver(ver) {
  const m = String(ver || "").trim().match(/^v?(\d+)\.(\d+)\.(\d+)$/i);
  if (!m) return null;
  return [Number(m[1]), Number(m[2]), Number(m[3])];
}

function isRemoteNewer(currentVer, remoteVer) {
  const cur = parseSemver(currentVer);
  const rem = parseSemver(remoteVer);
  if (!cur || !rem) return false;
  for (let i = 0; i < 3; i++) {
    if (rem[i] !== cur[i]) return rem[i] > cur[i];
  }
  return false;
}

function findUpdaterInstallDir(baseDir = null) {
  const cands = baseDir ? [path.resolve(baseDir)] : [path.resolve(__dirname, ".."), process.cwd()];
  for (const dir of cands) {
    if (fs.existsSync(path.join(dir, ".autofactory", "updater_config.json"))) return dir;
  }
  return null;
}

function printUpdateNoticeBox(currentVer, latestVer, notes = "") {
  const cleanNotes = clipVisible(notes || "建议尽快升级以获取最新修复", 42);
  console.log(boxTop("yellow"));
  console.log(boxLine(paint(`🔔 发现新版本 v${latestVer}（当前本地 v${currentVer}）！`, "warn"), "yellow"));
  console.log(boxMid("yellow"));
  console.log(boxLine(`${paint("📝 更新说明", "yellow")} : ${cleanNotes}`, "yellow"));
  console.log(boxLine(`${paint("👉 升级方式", "yellow")} : 关闭后双击「启动_Win.bat」自动热更新`, "yellow"));
  console.log(boxLine(`${paint("🛡️ 数据保护", "yellow")} : 钱包 config/ 与台账 data/ 绝不覆盖`, "yellow"));
  console.log(boxBottom("yellow"));
  console.log("");
}

function fetchLatestJsonAsync(urlStr, timeoutMs = 3000, redirects = 3) {
  return new Promise((resolve) => {
    try {
      const target = new URL(urlStr);
      const lib = target.protocol === "https:" ? https : http;
      const req = lib.get(
        target,
        { timeout: timeoutMs, headers: { "user-agent": "AutoFactory-UpdateCheck/1.0" } },
        (res) => {
          if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location && redirects > 0) {
            res.resume();
            const nextUrl = new URL(res.headers.location, target).toString();
            fetchLatestJsonAsync(nextUrl, timeoutMs, redirects - 1).then(resolve);
            return;
          }
          if (res.statusCode !== 200) {
            res.resume();
            resolve(null);
            return;
          }
          let body = "";
          res.setEncoding("utf8");
          res.on("data", (chunk) => {
            if (body.length < 65536) body += chunk;
          });
          res.on("end", () => {
            try {
              const parsed = JSON.parse(body);
              resolve(parsed && typeof parsed === "object" ? parsed : null);
            } catch {
              resolve(null);
            }
          });
          res.on("error", () => resolve(null));
        }
      );
      req.on("timeout", () => {
        req.destroy();
        resolve(null);
      });
      req.on("error", () => resolve(null));
      // 绝不阻塞短命 CLI 进程正常退出
      req.on("socket", (sock) => {
        try {
          sock.unref?.();
        } catch {}
      });
    } catch {
      resolve(null);
    }
  });
}

/**
 * 群友端轻量运行期版本自检提醒（非阻塞、3 秒超时、Mac 与开发机 0 开销静默跳过）。
 */
function checkUpdateNotice({ baseDir = null, force = false, fetcher = null, timeoutMs = 3000 } = {}) {
  if (process.env.AUTO_FACTORY_SKIP_UPDATE_CHECK === "1") return Promise.resolve(null);
  const installDir = findUpdaterInstallDir(baseDir);
  if (!installDir) return Promise.resolve(null);

  const now = Date.now();
  const envChecked = (Number(process.env.AUTO_FACTORY_UPDATER_CHECKED_AT) || 0) * 1000;
  const lastChecked = Math.max(lastUpdateCheckAt, envChecked);

  if (!force && now - lastChecked < UPDATE_CHECK_COOLDOWN_MS) {
    if (cachedUpdateNotice) {
      printUpdateNoticeBox(cachedUpdateNotice.currentVer, cachedUpdateNotice.latestVer, cachedUpdateNotice.notes);
      return Promise.resolve(cachedUpdateNotice);
    }
    return Promise.resolve(null);
  }

  let cfg;
  let currentVer = "0.0.0";
  try {
    cfg = JSON.parse(fs.readFileSync(path.join(installDir, ".autofactory", "updater_config.json"), "utf8"));
    const stPath = path.join(installDir, ".autofactory", "install_state.json");
    if (fs.existsSync(stPath)) {
      const st = JSON.parse(fs.readFileSync(stPath, "utf8"));
      currentVer = String(st?.version || "0.0.0").trim();
    }
  } catch {
    return Promise.resolve(null);
  }

  const latestUrl = String(cfg?.latest_url || "").trim();
  const expectedProject = String(cfg?.project_id || "").trim();
  if (!latestUrl) return Promise.resolve(null);

  lastUpdateCheckAt = now;
  const doFetch = fetcher || fetchLatestJsonAsync;
  return Promise.resolve(doFetch(latestUrl, timeoutMs))
    .then((manifest) => {
      if (!manifest || typeof manifest !== "object") return null;
      if (expectedProject && manifest.project_id && String(manifest.project_id).trim() !== expectedProject) return null;
      const latestVer = String(manifest.version || "").trim();
      const notes = String(manifest.notes || "").trim();
      if (isRemoteNewer(currentVer, latestVer)) {
        cachedUpdateNotice = { currentVer, latestVer, notes };
        printUpdateNoticeBox(currentVer, latestVer, notes);
        return cachedUpdateNotice;
      }
      cachedUpdateNotice = null;
      return null;
    })
    .catch(() => null);
}

function printBanner({
  projectName,
  domain = "example.com",
  modeLabel = "日常模式",
  accountSource = "config/wallets.txt",
  accountCount = 0,
  proxyMode = "direct",
  dailyTz = "UTC",
  todayStr = "",
}) {
  const now = new Date();
  const localStr = now.toISOString().replace("T", " ").slice(0, 19);
  const utcStr = now.toISOString().slice(11, 19);
  const day = todayStr || now.toISOString().slice(0, 10);

  console.log("");
  console.log(boxTop("cyan"));
  console.log(boxLine(`${paint(`🚀 ${projectName} 批量自动化系统`, "bold")}  ${paint(domain, "gray")}`, "cyan"));
  console.log(boxMid("cyan"));
  console.log(boxLine(`${paint("📌 运行模式", "yellow")} : ${modeLabel}`, "cyan"));
  console.log(boxLine(`${paint("📌 账号来源", "yellow")} : ${accountSource}（${accountCount} 个账号）`, "cyan"));
  console.log(boxLine(`${paint("📌 代理模式", "yellow")} : ${proxyMode}`, "cyan"));
  console.log(boxLine(`${paint("📌 当前时间", "yellow")} : ${localStr}  UTC ${utcStr}`, "cyan"));
  console.log(boxLine(`${paint("📌 每日重置", "yellow")} : ${dailyTz}  今天 = ${day}`, "cyan"));
  console.log(boxBottom("cyan"));
  console.log("");
  checkUpdateNotice();
}

function printMenu({ projectName, domain = "example.com", items = [], dailyTz = "UTC", todayStr = "" }) {
  const day = todayStr || new Date().toISOString().slice(0, 10);
  const line = paint("=".repeat(70), "gray");
  console.log("");
  console.log(line);
  console.log(paint(`${projectName} 批量自动化系统`, "bold") + paint(`   （${domain}）`, "gray"));
  console.log(line);
  for (const [k, label] of items) {
    console.log(`${paint(k, "cyan")} - ${label}`);
  }
  console.log(line);
  console.log(paint(`  每日重置时区：${dailyTz}   今天 ${day}`, "gray"));
  console.log(
    paint("  提示：", "gray") +
      paint("完成类", "done") +
      " / " +
      paint("错误类", "err") +
      " / " +
      paint("一般类", "norm") +
      "   三种颜色区分结果"
  );
  console.log("");
  checkUpdateNotice();
}

function printProgress(done, total) {
  console.log(paint(`--- 进度 ${done}/${total} ---`, "norm"));
}

function printSummary({ doneN = 0, skippedN = 0, partialN = 0, failN = 0, totalInvite = 0, totalPoints = 0 }) {
  console.log("");
  console.log(boxTop("magenta"));
  console.log(boxLine(paint("🎉 任务执行完毕", "bold"), "magenta"));
  console.log(boxMid("magenta"));
  console.log(
    boxLine(
      `${paint("✅ 完成", "done")} ${String(doneN).padEnd(5)}` +
        `${paint("⏭️ 跳过", "norm")} ${String(skippedN).padEnd(5)}` +
        `${paint("⚠️ 部分", "warn")} ${String(partialN).padEnd(5)}` +
        `${paint("❌ 失败", "err")} ${String(failN).padEnd(5)}`,
      "magenta"
    )
  );
  console.log(
    boxLine(
      `${paint("🏆 累计邀请", "cyan")} ${String(totalInvite).padEnd(8)}${paint("💰 累计分数", "cyan")} ${totalPoints}`,
      "magenta"
    )
  );
  console.log(boxBottom("magenta"));
  console.log("");
}

module.exports = {
  BOX_WIDTH,
  paint,
  dispWidth,
  visibleWidth,
  boxTop,
  boxMid,
  boxBottom,
  boxLine,
  printBanner,
  printMenu,
  printProgress,
  printSummary,
  checkUpdateNotice,
  printUpdateNoticeBox,
};
