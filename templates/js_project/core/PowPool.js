const os = require("os");
const { Worker, isMainThread, parentPort } = require("worker_threads");
const { argon2 } = require("./Argon2");

const nonceHex = (n) => n.toString(16).padStart(16, "0");

if (!isMainThread && parentPort) {
  parentPort.on("message", ({ id, salt, start, count, p, mask }) => {
    try {
      const saltBuf = Buffer.from(salt, "hex");
      const found = [];
      for (let n = start; n < start + count; n++) {
        const hash = argon2({ password: Buffer.from(nonceHex(n), "hex"), salt: saltBuf, type: p.t, version: p.v, passes: p.i, memory: p.m, parallelism: p.p, tagLength: p.l }).toString("hex");
        if (!mask || hash.substring(0, mask.length) <= mask) found.push({ nonce: n, hash });
      }
      parentPort.postMessage({ id, found, count });
    } catch (e) {
      parentPort.postMessage({ id, error: e.message });
    }
  });
}

class PowPool {
  constructor(size) {
    this.size = Math.max(1, size);
    this.workers = [];
    this.idle = [];
    this.queue = [];
    this.pending = new Map();
    this.counter = 1;
    for (let i = 0; i < this.size; i++) this.#spawn();
  }

  #spawn() {
    const w = new Worker(__filename);
    w.unref();
    w.on("message", (msg) => {
      const job = this.pending.get(msg.id);
      this.pending.delete(msg.id);
      this.idle.push(w);
      this.#drain();
      if (!job) return;
      msg.error ? job.reject(new Error(msg.error)) : job.resolve(msg);
    });
    w.on("error", (e) => {
      for (const [id, job] of this.pending) {
        if (job.worker === w) {
          this.pending.delete(id);
          job.reject(e);
        }
      }
      this.workers = this.workers.filter((x) => x !== w);
      this.idle = this.idle.filter((x) => x !== w);
      this.#spawn();
    });
    this.workers.push(w);
    this.idle.push(w);
    this.#drain();
  }

  #drain() {
    while (this.idle.length && this.queue.length) {
      const w = this.idle.shift();
      const job = this.queue.shift();
      job.worker = w;
      this.pending.set(job.msg.id, job);
      w.postMessage(job.msg);
    }
  }

  run(msg) {
    return new Promise((resolve, reject) => {
      this.queue.push({ msg: { ...msg, id: this.counter++ }, resolve, reject });
      this.#drain();
    });
  }

  mine(saltHex, start, count, params, mask) {
    return this.run({ salt: saltHex, start, count, p: params, mask });
  }

  async hash(saltHex, nonce, params) {
    const res = await this.run({ salt: saltHex, start: nonce, count: 1, p: params, mask: null });
    return res.found[0].hash;
  }
}

class NativePool {
  constructor(lib, size) {
    this.lib = lib;
    this.size = size;
    this.native = true;
  }

  #hash(saltBuf, n, p) {
    return this.lib.hash(Buffer.from(nonceHex(n), "hex"), { salt: saltBuf, raw: true, type: p.t, version: p.v, timeCost: p.i, memoryCost: p.m, parallelism: p.p, hashLength: p.l }).then((b) => b.toString("hex"));
  }

  async mine(saltHex, start, count, params, mask) {
    const salt = Buffer.from(saltHex, "hex");
    const hashes = await Promise.all(Array.from({ length: count }, (_, k) => this.#hash(salt, start + k, params)));
    const found = [];
    hashes.forEach((hash, k) => {
      if (!mask || hash.substring(0, mask.length) <= mask) found.push({ nonce: start + k, hash });
    });
    return { found, count };
  }

  hash(saltHex, nonce, params) {
    return this.#hash(Buffer.from(saltHex, "hex"), nonce, params);
  }
}

class RemotePool {
  constructor(servers, token, fallback, log) {
    this.servers = servers.map((s) => {
      const o = typeof s === "string" ? { url: s } : s;
      return { url: o.url.replace(/\/+$/, ""), token: o.token ?? token, inflight: 0, downUntil: 0, fails: 0 };
    });
    this.token = token;
    this.fallback = fallback;
    this.log = log;
    this.remote = true;
    this.native = false;
    this.size = servers.length;
  }

  #pick(exclude) {
    const now = Date.now();
    const up = this.servers.filter((s) => s.downUntil <= now && !exclude.has(s));
    if (!up.length) return null;
    return up.reduce((a, b) => (b.inflight < a.inflight ? b : a));
  }

  async #post(server, path, body) {
    const res = await fetch(`${server.url}${path}`, {
      method: "POST",
      headers: { "content-type": "application/json", ...(server.token ? { authorization: `Bearer ${server.token}` } : {}) },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(60000),
    });
    const json = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(json.error || `HTTP ${res.status}`);
    return json;
  }

  async #call(path, body, local) {
    const tried = new Set();
    for (;;) {
      const s = this.#pick(tried);
      if (!s) break;
      tried.add(s);
      s.inflight++;
      try {
        const out = await this.#post(s, path, body);
        s.fails = 0;
        return out;
      } catch (e) {
        if (s.downUntil <= Date.now()) {
          s.fails++;
          s.downUntil = Date.now() + Math.min(300000, 10000 * 2 ** Math.min(5, s.fails - 1));
          this.log?.(`PoW 服务器 ${s.url} 失败：${e.message}，${Math.round((s.downUntil - Date.now()) / 1000)} 秒后再试`);
        }
      } finally {
        s.inflight--;
      }
    }
    if (!this.fallback) throw new Error("所有 PoW 服务器都不可用");
    return local();
  }

  mine(saltHex, start, count, params, mask) {
    const p = { t: params.t, v: params.v, i: params.i, m: params.m, p: params.p, l: params.l };
    return this.#call("/mine", { salt: saltHex, start, count, p, mask }, () => this.fallback.mine(saltHex, start, count, params, mask));
  }

  async hash(saltHex, nonce, params) {
    const p = { t: params.t, v: params.v, i: params.i, m: params.m, p: params.p, l: params.l };
    const out = await this.#call("/hash", { salt: saltHex, nonce, p }, async () => ({ hash: await this.fallback.hash(saltHex, nonce, params) }));
    return out.hash;
  }
}

function loadNative() {
  try {
    return require("argon2");
  } catch {
    return null;
  }
}

let shared = null;
function localPool(size) {
  const workers = size || Math.max(1, os.cpus().length - 1);
  const lib = loadNative();
  return lib ? new NativePool(lib, workers) : new PowPool(workers);
}

async function initPowPool({ mode = "cpu", workers = 0, servers = [], token = "", fallback = true, gpuDevice = 0, gpuPort = 0, log = console.log } = {}) {
  if (shared) return shared;
  let local = null;
  const lazy = {
    mine: (...a) => (local ||= localPool(workers)).mine(...a),
    hash: (...a) => (local ||= localPool(workers)).hash(...a),
  };
  const list = mode === "remote" ? [...servers] : [];
  if (mode === "gpu") {
    const { startLocalGpu } = require("./LocalGpu");
    const gpu = await startLocalGpu({ device: gpuDevice, port: gpuPort, log });
    if (gpu && gpu.info.engine === "gpu") {
      log(`挖矿模式：GPU（${gpu.info.device}）`);
      list.push({ url: gpu.url, token: gpu.token });
    } else {
      log("GPU 服务不可用，改为 CPU 挖矿");
    }
  }
  if (list.length) {
    if (mode === "remote") log(`挖矿模式：远程（${list.length} 台服务器）`);
    shared = new RemotePool(list, token, fallback ? lazy : null, (m) => log(m));
  } else {
    if (mode === "remote") log("POW_MODE=remote，但 POW_SERVERS 是空的，改为 CPU");
    shared = localPool(workers);
    log(`挖矿模式：CPU（${shared.native ? "本机 argon2" : "JS 线程"}）`);
  }
  return shared;
}

function getPowPool() {
  return shared || (shared = localPool(0));
}

module.exports = { initPowPool, getPowPool, nonceHex };
