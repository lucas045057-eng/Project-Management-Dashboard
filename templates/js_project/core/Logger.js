const PROJECT_NAME = "QMS";

function ansi(text, open) {
  return `\x1b[${open}m${text}\x1b[0m`;
}

function rgb(text, r, g, b, { bg = false, bold = false } = {}) {
  const paint = bg ? `48;2;${r};${g};${b}` : `38;2;${r};${g};${b}`;
  return ansi(text, bold ? `1;${paint}` : paint);
}

function formatTime() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

function shortIdentity(value) {
  if (!value) return "-";
  const s = String(value);
  if (/^0x[a-fA-F0-9]{8,}$/i.test(s)) return `${s.slice(0, 6)}…${s.slice(-4)}`;
  if (s.includes("@")) {
    const name = s.split("@")[0];
    return `${name.slice(0, 2)}***@***`;
  }
  if (s.length >= 12) return `${s.slice(0, 4)}…${s.slice(-4)}`;
  return s;
}

function hostWithoutPort(value) {
  const s = String(value || "").trim();
  if (!s) return "";
  if (s.startsWith("[")) {
    const end = s.indexOf("]");
    return end > 0 ? s.slice(1, end) : s;
  }
  if (/^\d{1,3}(?:\.\d{1,3}){3}:\d+$/.test(s)) return s.split(":")[0];
  if (/^\d{1,3}(?:\.\d{1,3}){3}$/.test(s)) return s;
  const idx = s.lastIndexOf(":");
  if (idx > 0 && /^\d+$/.test(s.slice(idx + 1))) return s.slice(0, idx);
  return s;
}

function joinHostAndIp(hostPort, realIp) {
  if (!realIp) return hostPort;
  const host = hostWithoutPort(hostPort);
  if (!host || host === realIp || hostPort === realIp) return hostPort;
  return `${hostPort}-${realIp}`;
}

function extractPlainHost(proxy, realIp) {
  if (!proxy) return realIp ? `直连-${realIp}` : "直连";
  const trimmed = String(proxy).trim();
  if (/直连|系统代理|VPS|VPN|静态代理|动态代理/i.test(trimmed) && !trimmed.includes("://") && !trimmed.includes("@")) {
    return joinHostAndIp(trimmed, realIp);
  }
  try {
    if (/^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed)) {
      const u = new URL(trimmed);
      const hp = `${u.hostname}:${u.port || ""}`.replace(/:$/, "");
      return joinHostAndIp(hp, realIp);
    }
  } catch {
    // 不是标准地址时，继续按文本解析
  }
  const authMatch = trimmed.match(/^([^:]+):(\d+):([^:]+):(.+)$/);
  if (authMatch) return joinHostAndIp(`${authMatch[1]}:${authMatch[2]}`, realIp);
  if (trimmed.includes("@")) return joinHostAndIp(trimmed.split("@").pop(), realIp);
  return joinHostAndIp(trimmed, realIp);
}

function sanitize(msg) {
  let s = String(msg ?? "");
  s = s.replace(/\/\/([^/\s@]+)@/g, "//");
  s = s.replace(/0x[a-fA-F0-9]{64}\b/gi, (m, offset, str) => (str.slice(Math.max(0, offset - 4), offset).includes("/tx/") ? m : "[已隐藏]"));
  s = s.replace(/0x[a-fA-F0-9]{40}\b/gi, (addr) => shortIdentity(addr));
  s = s.replace(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi, (mail) => shortIdentity(mail));
  return s;
}

function friendlyError(msg) {
  const s = sanitize(msg);
  if (!s) return "未知错误";
  if (/[\u4e00-\u9fff]/.test(s)) return s.length > 220 ? `${s.slice(0, 180)}...` : s;
  if (s.includes("ECONNRESET")) return "连接被重置，请检查代理或网络。";
  if (s.includes("ECONNREFUSED")) return "连接被拒绝，请检查网络或代理。";
  if (s.includes("ETIMEDOUT") || /timeout/i.test(s)) return "连接超时。";
  if (s.includes("429") || /rate[- ]?limit/i.test(s)) return "请求被限流，请稍后重试。";
  if (s.includes("401")) return "认证失败。";
  if (s.includes("403")) return "访问被拒绝，可能是代理或风控拦截。";
  if (s.includes("407")) return "代理需要认证。";
  if (/insufficient funds/i.test(s)) return "余额不足，无法支付金额或矿工费。";
  if (/nonce too low|already known/i.test(s)) return "交易序号冲突，请稍后重试。";
  if (/revert/i.test(s)) return "交易被回滚。";
  return s.length > 200 ? `${s.slice(0, 150)}...` : s;
}

function paintMark(level) {
  if (level === "success") return "\x1b[1;97;48;2;46;125;50m ✓ \x1b[0m";
  if (level === "warn" || level === "warning") return "\x1b[1;97;48;2;255;143;0m ⚠ \x1b[0m";
  if (level === "error") return "\x1b[1;97;48;2;198;40;40m ✗ \x1b[0m";
  if (level === "debug") return "\x1b[1;97;48;2;69;90;100m · \x1b[0m";
  return "\x1b[1;97;48;2;21;101;192m ▸ \x1b[0m";
}

class Logger {
  constructor({
    prefix = PROJECT_NAME,
    accountIndex = 0,
    totalAccounts = 0,
    address = "",
    getProxyIP = () => null,
    useProxy = false,
    networkLabel = "",
    proxyUrl = null,
    realIp = null,
  } = {}) {
    this.prefix = prefix;
    this.accountIndex = accountIndex;
    this.totalAccounts = totalAccounts;
    this.address = address;
    this.getProxyIP = getProxyIP;
    this.useProxy = useProxy;
    this.networkLabel = networkLabel || (useProxy ? "代理" : "直连");
    this.proxyUrl = proxyUrl;
    this.realIp = realIp;
  }

  setNetwork({ label, proxyUrl, realIp } = {}) {
    if (label) this.networkLabel = label;
    if (proxyUrl !== undefined) this.proxyUrl = proxyUrl;
    if (realIp !== undefined) this.realIp = realIp;
  }

  formatPrefix() {
    const time = ansi(`[${formatTime()}]`, "90");
    const proj = `\x1b[1;97;48;2;2;136;209m ${this.prefix || PROJECT_NAME} \x1b[0m`;
    const hasAcc = Number(this.totalAccounts) > 0;
    const acc = hasAcc
      ? `\x1b[1;38;2;178;223;219;48;2;0;96;100m ${this.accountIndex + 1}/${this.totalAccounts} \x1b[0m`
      : `\x1b[1;97;48;2;0;96;100m 系统 \x1b[0m`;
    const wal = hasAcc ? rgb(`[${shortIdentity(this.address)}]`, 255, 213, 79, { bold: true }) : "";
    const ip = this.realIp || (typeof this.getProxyIP === "function" ? this.getProxyIP() : null);
    const isDynamic = /动态代理/i.test(String(this.networkLabel || ""));
    const netText = isDynamic && ip ? ip : extractPlainHost(this.proxyUrl || this.networkLabel || "直连", ip);
    const net = rgb(`[${netText}]`, 77, 208, 225, { bold: true });
    return hasAcc ? `${time} ${proj} ${acc} ${wal}${net}` : `${time} ${proj} ${acc}`;
  }

  print(level, message) {
    const key = level === "warning" ? "warn" : level;
    const text = key === "error" || key === "warn" ? friendlyError(message) : sanitize(message);
    const colored =
      key === "success" ? ansi(text, "1;32") : key === "warn" ? ansi(text, "1;33") : key === "error" ? ansi(text, "1;31") : key === "debug" ? ansi(text, "90") : ansi(text, "1;37");
    console.log(`${this.formatPrefix()} ${paintMark(key)} ${colored}`);
  }

  log(msg, type = "info") {
    this.print(type, msg);
  }

  info(message) {
    this.print("info", message);
  }

  success(message) {
    this.print("success", message);
  }

  warn(message) {
    this.print("warn", message);
  }

  error(message) {
    this.print("error", message);
  }

  separator() {
    console.log(rgb("━".repeat(72), 2, 136, 209));
  }
}

function createLogger(opts = {}) {
  return new Logger(opts);
}

module.exports = Logger;
module.exports.createLogger = createLogger;
module.exports.shortIdentity = shortIdentity;
