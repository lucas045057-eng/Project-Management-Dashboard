const fs = require("fs");
const net = require("net");
const path = require("path");
const crypto = require("crypto");
const { StringDecoder } = require("string_decoder");
const { spawn, spawnSync } = require("child_process");

const DIR = path.join(__dirname, "..", "pow-server");
const IS_WIN = process.platform === "win32";
const VENV_PY = path.join(DIR, ".venv", IS_WIN ? "Scripts/python.exe" : "bin/python");
const MARKER = path.join(DIR, ".venv", ".installed");

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.once("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

function systemPython() {
  for (const cmd of IS_WIN ? ["python", "py"] : ["python3", "python"]) {
    const r = spawnSync(cmd, ["--version"], { encoding: "utf8" });
    if (r.status === 0) return cmd;
  }
  return null;
}

function ensureEnv(log) {
  const reqs = fs.readFileSync(path.join(DIR, "requirements.txt"), "utf8");
  const digest = crypto.createHash("sha1").update(reqs).digest("hex");
  if (fs.existsSync(VENV_PY) && fs.existsSync(MARKER) && fs.readFileSync(MARKER, "utf8").trim() === digest) return true;

  if (!fs.existsSync(VENV_PY)) {
    const py = systemPython();
    if (!py) {
      log("没有找到 Python 3。POW_MODE=gpu 需要安装 Python 3.10 或更高版本");
      return false;
    }
    log("正在创建 GPU 挖矿的 Python 环境（仅第一次）...");
    if (spawnSync(py, ["-m", "venv", ".venv"], { cwd: DIR, stdio: "inherit" }).status !== 0) return false;
  }
  log("正在安装 GPU 挖矿依赖（仅第一次，可能要几分钟）...");
  spawnSync(VENV_PY, ["-m", "pip", "install", "-q", "--upgrade", "pip"], { cwd: DIR, stdio: "inherit" });
  if (spawnSync(VENV_PY, ["-m", "pip", "install", "-q", "-r", "requirements.txt"], { cwd: DIR, stdio: "inherit" }).status !== 0) return false;
  fs.writeFileSync(MARKER, digest);
  return true;
}

async function waitReady(url, token, child, timeoutMs) {
  const until = Date.now() + timeoutMs;
  while (Date.now() < until) {
    if (child.exitCode !== null) return null;
    try {
      const res = await fetch(`${url}/info`, { headers: { authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(3000) });
      if (res.ok) return res.json();
    } catch {}
    await new Promise((r) => setTimeout(r, 1000));
  }
  return null;
}

async function startLocalGpu({ device = 0, port = 0, log = console.log } = {}) {
  if (!ensureEnv(log)) return null;
  const usePort = port || (await freePort());
  const token = crypto.randomBytes(16).toString("hex");
  const url = `http://127.0.0.1:${usePort}`;
  const child = spawn(VENV_PY, ["server.py", "--host", "127.0.0.1", "--port", String(usePort), "--token", token, "--engine", "gpu", "--device", String(device)], {
    cwd: DIR,
    stdio: ["ignore", "pipe", "pipe"],
    // pow-server 的 print 里有中文。不指定编码时 Windows 下按 GBK 输出，
    // Node 再按 UTF-8 解码就成了乱码。
    env: { ...process.env, PYTHONIOENCODING: "utf-8" },
  });
  // 用 StringDecoder 拼接，避免一个多字节汉字被拆到两个 chunk 里解码失败
  const decoder = new StringDecoder("utf8");
  let pending = "";
  const relay = (buf) => {
    pending += decoder.write(buf);
    const lines = pending.split(/\r?\n/);
    pending = lines.pop();
    for (const line of lines) {
      if (line.trim() && !/UserWarning|warnings\.warn|CUDA path could not be detected/.test(line)) log(`[GPU] ${line.trim()}`);
    }
  };
  child.stdout.on("data", relay);
  child.stderr.on("data", relay);
  const stop = () => {
    if (child.exitCode === null) child.kill();
  };
  process.on("exit", stop);
  for (const sig of ["SIGINT", "SIGTERM"]) process.once(sig, () => process.exit(0));

  const info = await waitReady(url, token, child, 180000);
  if (!info) {
    stop();
    return null;
  }
  return { url, token, info, child };
}

module.exports = { startLocalGpu };
