"use strict";
/**
 * 标准化项目路径解析器 (core/paths.js)
 * 统一感知 Windows 本地与 Mac 持久目录 (AUTO_FACTORY_SHARED_DIR)。
 */

const fs = require("fs");
const os = require("os");
const path = require("path");

class ProjectPaths {
  constructor(projectDir, projectId = null) {
    this.root = path.resolve(projectDir);
    this.projectId = String(projectId || path.basename(this.root)).trim();

    const storageEnv = String(process.env.AUTO_FACTORY_STORAGE_ROOT || "").trim();
    const sharedEnv = String(process.env.AUTO_FACTORY_SHARED_DIR || "").trim();
    this.sharedDir = sharedEnv ? path.resolve(sharedEnv) : null;
    if (storageEnv) {
      this.storageRoot = path.resolve(storageEnv);
    } else if (this.sharedDir) {
      this.storageRoot = path.join(this.sharedDir, "projects", this.projectId);
    } else {
      this.storageRoot = this.root;
    }

    this.defaultsDir = this._resolveDefaultsDir();

    this.configDir = path.join(this.storageRoot, "config");
    this.dataDir = path.join(this.storageRoot, "data");
    this.dailyDir = path.join(this.dataDir, "daily");
    this.invitesDir = path.join(this.dataDir, "invites");
    this.sessionsDir = path.join(this.dataDir, "sessions");
    this.logsDir = path.join(this.storageRoot, "logs");

    this.assetsDir = path.join(this.root, "assets");

    this.walletsFile = path.join(this.configDir, "wallets.txt");
    this.inviteFile = path.join(this.configDir, "invite.txt");
    this.gasFile = path.join(this.configDir, "gas.txt");
    this.emailsFile = path.join(this.configDir, "emails.txt");
    this.skipFile = path.join(this.configDir, "skip.txt");

    this.proxyJson = path.join(this.configDir, "proxy.json");
    this.solverJson = path.join(this.configDir, "solver.json");
    this.configJson = path.join(this.configDir, "config.json");
    this.socialJson = path.join(this.configDir, "social.json");
    this.mailJson = path.join(this.configDir, "mail.json");
    this.xCookiesFile = path.join(this.configDir, "x_cookies.txt");

    this.accountsCsv = path.join(this.dataDir, "accounts.csv");
  }

  _resolveDefaultsDir() {
    const envDir = String(process.env.AUTO_FACTORY_DEFAULTS_DIR || "").trim();
    if (envDir) return path.resolve(envDir);
    if (this.sharedDir) return path.join(this.sharedDir, "defaults");
    let cur = this.root;
    for (let i = 0; i < 5; i++) {
      const cand = path.join(cur, "config_defaults");
      if (fs.existsSync(cand) && fs.statSync(cand).isDirectory()) {
        return path.resolve(cand);
      }
      const parent = path.dirname(cur);
      if (!parent || parent === cur) break;
      cur = parent;
    }
    return null;
  }

  get globalXCookiesFile() {
    return this.defaultsDir ? path.join(this.defaultsDir, "x_cookies.txt") : null;
  }

  get solverRuntimeFile() {
    if (this.sharedDir) {
      return path.join(this.sharedDir, "scheduler", "solver_runtime.json");
    }
    return path.join(os.tmpdir(), "autofactory_solver_runtime.json");
  }

  ensureDirs() {
    for (const dir of [
      this.configDir,
      this.dataDir,
      this.dailyDir,
      this.invitesDir,
      this.sessionsDir,
      this.assetsDir,
      this.logsDir,
    ]) {
      fs.mkdirSync(dir, { recursive: true });
    }
  }
}

module.exports = { ProjectPaths };
