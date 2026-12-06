"use strict";
/**
 * 无私钥账号钥匙串与分离台账体系 (core/accountStore.js)
 * - config/wallets.txt 只读，config/invite.txt 只追加
 * - data/accounts.csv / data/daily/daily_tasks_YYYY-MM-DD.csv / data/invites/invites_YYYY-MM.csv 严禁含私钥
 */

const fs = require("fs");
const path = require("path");

const FORBIDDEN_SECRET_COLS = new Set(["privatekey", "mnemonic", "seed", "secret", "password"]);

function utcToday(tzMode = "UTC") {
  if (String(tzMode || "").toLowerCase() === "beijing") {
    return new Date(Date.now() + 8 * 3600 * 1000).toISOString().slice(0, 10);
  }
  return new Date().toISOString().slice(0, 10);
}

function utcNowStr() {
  return new Date().toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

function maskWalletSummary(addr) {
  const s = String(addr || "").trim();
  return s.length >= 12 ? `${s.slice(0, 6)}..${s.slice(-4)}` : s;
}

function parseAccountRange(spec, total) {
  if (total <= 0) return [];
  const s = String(spec || "").trim().toLowerCase();
  if (!s || s === "all" || s === "全部" || s === "*") {
    return Array.from({ length: total }, (_, i) => i);
  }
  const set = new Set();
  for (const rawPart of s.split(",")) {
    const p = rawPart.trim();
    if (!p) continue;
    if (p.includes("-")) {
      const [aStr, bStr] = p.split("-", 2);
      let start = /^\d+$/.test(aStr.trim()) ? parseInt(aStr.trim(), 10) : 1;
      let end = /^\d+$/.test(bStr.trim()) ? parseInt(bStr.trim(), 10) : total;
      if (start > end) [start, end] = [end, start];
      for (let i = Math.max(1, start); i <= Math.min(total, end); i++) set.add(i - 1);
    } else if (/^\d+$/.test(p)) {
      const v = parseInt(p, 10);
      if (v >= 1 && v <= total) set.add(v - 1);
    }
  }
  return Array.from(set).sort((a, b) => a - b);
}

function tryDeriveAddress(rawKey) {
  let s = String(rawKey || "").trim().replace(/^['"]|['"]$/g, "");
  if (!s || s.includes("在此填入") || s.includes("示例") || s.includes("你的")) return null;
  if (!s.includes(" ") && !s.startsWith("0x") && /^[0-9a-fA-F]{64}$/.test(s)) {
    s = "0x" + s;
  }
  try {
    const { Wallet } = require("ethers");
    const w = s.includes(" ") ? Wallet.fromPhrase(s) : new Wallet(s);
    return { privateKey: w.privateKey, address: w.address };
  } catch {
    if (/^0x[0-9a-fA-F]{64}$/.test(s)) {
      return { privateKey: s, address: `WALLET_${s.slice(2, 8).toUpperCase()}` };
    }
  }
  return null;
}

function loadMainWallets(walletsTxt) {
  if (!walletsTxt || !fs.existsSync(walletsTxt)) return [];
  const rawLines = fs.readFileSync(walletsTxt, "utf8").replace(/^\uFEFF/, "").split(/\r?\n/);
  const out = [];
  for (const raw of rawLines) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const derived = tryDeriveAddress(line);
    if (!derived) continue;
    out.push({
      index: out.length + 1,
      address: derived.address,
      privateKey: derived.privateKey,
    });
  }
  return out;
}

function appendInviteWallet(inviteTxt, privateKey = null) {
  let pk = privateKey;
  let addr = "";
  if (!pk) {
    const { Wallet } = require("ethers");
    const w = Wallet.createRandom();
    pk = w.privateKey;
    addr = w.address;
  } else {
    const derived = tryDeriveAddress(pk);
    if (!derived) throw new Error("无效的拉新小号私钥");
    pk = derived.privateKey;
    addr = derived.address;
  }
  fs.mkdirSync(path.dirname(inviteTxt), { recursive: true });
  const fd = fs.openSync(inviteTxt, "a", 0o600);
  try {
    fs.writeSync(fd, pk + "\n", null, "utf8");
    fs.fsyncSync(fd);
  } finally {
    fs.closeSync(fd);
  }
  return { privateKey: pk, address: addr };
}

function parseCsvLine(line) {
  const out = [];
  let cur = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (inQuotes) {
      if (ch === '"' && line[i + 1] === '"') {
        cur += '"';
        i++;
      } else if (ch === '"') {
        inQuotes = false;
      } else {
        cur += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === ",") {
      out.push(cur);
      cur = "";
    } else {
      cur += ch;
    }
  }
  out.push(cur);
  return out;
}

function formatCsvCell(val) {
  const s = String(val ?? "");
  if (s.includes(",") || s.includes('"') || s.includes("\n")) {
    return '"' + s.replace(/"/g, '""') + '"';
  }
  return s;
}

// 台账严禁存储私钥：列名过滤是第一道防线（FORBIDDEN_SECRET_COLS），
// 第二道防线：自由文本列若整格恰好是 64 位十六进制（带不带 0x）自动掩码，防误把私钥写入 LastError 等列。
const PRIVATE_KEY_CELL = /^(?:0x)?[0-9a-fA-F]{64}$/;

function scrubSecretCell(colName, val) {
  const col = String(colName || "").toLowerCase();
  if (col.includes("tx") || col.includes("hash")) return val;
  const s = String(val ?? "");
  return PRIVATE_KEY_CELL.test(s.trim()) ? "[REDACTED:64hex]" : s;
}

function atomicWriteCsv(csvPath, columns, rows) {
  fs.mkdirSync(path.dirname(csvPath), { recursive: true });
  const safeCols = columns.filter((c) => !FORBIDDEN_SECRET_COLS.has(String(c).toLowerCase()));
  const lines = [safeCols.map(formatCsvCell).join(",")];
  for (const r of rows) {
    lines.push(safeCols.map((c) => formatCsvCell(scrubSecretCell(c, r[c] ?? ""))).join(","));
  }
  const tmp = csvPath + `.${process.pid}.tmp`;
  fs.writeFileSync(tmp, "\uFEFF" + lines.join("\n") + "\n", "utf8");
  fs.renameSync(tmp, csvPath);
}

function readCsvObjects(csvPath) {
  if (!fs.existsSync(csvPath)) return { headers: [], rows: [] };
  let text = fs.readFileSync(csvPath, "utf8");
  if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
  const rawLines = text.split(/\r?\n/).filter((l) => l.trim().length > 0);
  if (rawLines.length === 0) return { headers: [], rows: [] };
  const headers = parseCsvLine(rawLines[0]).map((h) => h.trim());
  const rows = [];
  for (let i = 1; i < rawLines.length; i++) {
    const vals = parseCsvLine(rawLines[i]);
    const obj = {};
    for (let j = 0; j < headers.length; j++) {
      const k = headers[j];
      if (!k || FORBIDDEN_SECRET_COLS.has(k.toLowerCase())) continue;
      obj[k] = (vals[j] ?? "").trim();
    }
    rows.push(obj);
  }
  return { headers, rows };
}

class AccountLedgerStore {
  constructor(csvPath, extraColumns = []) {
    this.csvPath = csvPath;
    this.columns = [
      "Index",
      "WalletAddress",
      "Status",
      "Points",
      "InviteCode",
      "InviteCount",
      "InviteTodayDate",
      "InviteTodayCount",
      "InviteDailyHistory",
      "CooldownUntilUTC",
      "SkipReason",
      "LastRunUTC",
      "LastError",
    ];
    for (const c of extraColumns) {
      if (c && !FORBIDDEN_SECRET_COLS.has(c.toLowerCase()) && !this.columns.includes(c)) {
        this.columns.push(c);
      }
    }
  }

  syncWithWallets(walletEntries) {
    const { rows: existing } = readCsvObjects(this.csvPath);
    const byAddr = new Map();
    for (const r of existing) {
      const addr = (r.WalletAddress || "").toLowerCase();
      if (addr && !byAddr.has(addr)) byAddr.set(addr, r);
    }
    const synced = walletEntries.map((e) => {
      const prev = byAddr.get(e.address.toLowerCase()) || {};
      const row = {};
      for (const col of this.columns) row[col] = prev[col] ?? "";
      row.Index = String(e.index);
      row.WalletAddress = e.address;
      return row;
    });
    this.save(synced);
    return synced;
  }

  save(rows) {
    atomicWriteCsv(this.csvPath, this.columns, rows);
  }
}

class DailyTaskLedger {
  constructor(dailyDir, dateStr = null, tzMode = "UTC") {
    this.dailyDir = dailyDir;
    fs.mkdirSync(this.dailyDir, { recursive: true });
    this.dateStr = dateStr || utcToday(tzMode);
    this.csvPath = path.join(this.dailyDir, `daily_tasks_${this.dateStr}.csv`);
    this.columns = ["序号", "钱包摘要", "状态", "积分", "失败原因", "更新时间"];
    this.rowsMap = new Map();
    const { rows } = readCsvObjects(this.csvPath);
    for (const r of rows) {
      const n = parseInt(r["序号"], 10);
      if (!Number.isNaN(n)) this.rowsMap.set(n, r);
    }
  }

  syncAccounts(accounts) {
    for (const acc of accounts) {
      const idx = parseInt(acc.Index, 10);
      if (Number.isNaN(idx)) continue;
      const summary = maskWalletSummary(acc.WalletAddress);
      if (!this.rowsMap.has(idx)) {
        this.rowsMap.set(idx, {
          序号: String(idx),
          钱包摘要: summary,
          状态: "待跑",
          积分: acc.Points || "",
          失败原因: "",
          更新时间: "",
        });
      }
    }
    this._flush();
  }

  updateStatus(index1Based, status, { points = null, error = "", walletAddress = "" } = {}) {
    const idx = Number(index1Based);
    const cur = this.rowsMap.get(idx) || {
      序号: String(idx),
      钱包摘要: maskWalletSummary(walletAddress),
      状态: status,
      积分: "",
      失败原因: "",
      更新时间: "",
    };
    cur["状态"] = String(status);
    if (points !== null && points !== undefined && String(points).trim() !== "") {
      cur["积分"] = String(points);
    }
    cur["失败原因"] = String(error || "").slice(0, 200);
    cur["更新时间"] = utcNowStr();
    this.rowsMap.set(idx, cur);
    this._flush();
  }

  _flush() {
    const keys = Array.from(this.rowsMap.keys()).sort((a, b) => a - b);
    atomicWriteCsv(
      this.csvPath,
      this.columns,
      keys.map((k) => this.rowsMap.get(k))
    );
  }
}

module.exports = {
  utcToday,
  utcNowStr,
  parseAccountRange,
  loadMainWallets,
  appendInviteWallet,
  AccountLedgerStore,
  DailyTaskLedger,
};
