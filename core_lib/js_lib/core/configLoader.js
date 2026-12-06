"use strict";
/**
 * 两级继承配置加载器 (core/configLoader.js)
 * Built-in 默认 -> 全局 defaultsDir -> 项目 configDir -> 环境变量注入。
 * 严禁继承 wallets.txt / invite.txt / gas.txt / emails.txt。
 */

const fs = require("fs");
const path = require("path");

const NEVER_INHERIT_FILES = new Set([
  "wallets.txt",
  "invite.txt",
  "gas.txt",
  "gas_cold.txt",
  "emails.txt",
]);

function defaultProxyConfig(desensitized = true) {
  return {
    _说明: "三模式代理配置：mode 可选 direct / local_pool / dynamic。",
    mode: "direct",
    daily_timezone: "UTC",
    rotate_tries: 5,
    breaker_threshold: 5,
    retry: {
      max_retries: 3,
      min_wait_seconds: 5,
      max_wait_seconds: 60,
      rate_limit_wait_seconds: 30,
      respect_retry_after: true,
    },
    local_pool: {
      host: "127.0.0.1",
      ports: "7000-7195",
      ports_file: "",
      assignment: "account",
      check_ports: true,
      connect_timeout: 0.5,
      probe_egress: true,
      probe_url: "http://www.gstatic.com/generate_204",
      probe_timeout: 6.0,
      probe_concurrency: 16,
      rotate_on_429: true,
      rotate_on_connect_error: true,
      node_cooldown_seconds: 120,
      blacklist_first_ttl: 300,
      blacklist_ttl: 1800,
      blacklist_floor: 8,
      cooldown: 120,
    },
    dynamic: {
      scheme: "http",
      host: desensitized ? "YOUR_PROXY_HOST:PORT" : "",
      username: "YOUR_USER-sid-{session}-t-{sticky}",
      password: "YOUR_PASSWORD",
      session_style: "random",
      sticky_minutes: 30,
      max_accounts_per_ip: 1,
    },
  };
}

function defaultSolverConfig() {
  return {
    _说明: "Turnstile / CF5秒盾 打码配置：支持按需拉起与超时自动关闭。",
    enabled: true,
    providers: ["local", "2captcha", "yescaptcha", "capsolver"],
    pass_proxy: true,
    match_ua: true,
    retries: 2,
    timeout_seconds: 120,
    local: {
      url: "http://127.0.0.1:3000",
      type: "cftoken",
      auto_start: true,
      on_demand: true,
      shutdown_on_exit: true,
      idle_shutdown_seconds: 300,
      windows_dir: "",
      mac_dir: "~/auto-factory/shared/cf-clearance-scraper-main",
    },
    online: {
      twocaptcha: { api_key: "", pass_proxy: true },
      yescaptcha: { api_key: "" },
      capsolver: { api_key: "" },
    },
  };
}

function defaultProjectConfig() {
  return {
    _说明: "项目通用参数：并发、批处理、延迟、请求、邀请与可选链上Gas。",
    daily_timezone: "UTC",
    skip_done_today: true,
    concurrency: { workers: 5, batch_size: 0, batch_pause_seconds: [0, 0] },
    delay: {
      account_start_jitter_seconds: [1, 5],
      between_actions_seconds: [2, 6],
      between_accounts_seconds: [3, 10],
    },
    request: { engine: "fetch", timeout_seconds: 30, max_retries: 3, retry_wait_seconds: 3 },
    invite: {
      enabled: false,
      mode: "main_pool",
      fixed_invite_code: "",
      main_range: "all",
      daily_cap_per_main: 10,
      total_cap_per_main: 0,
      workers: 5,
      auto_generate_wallet: true,
      do_tasks: true,
      verify_after_run: true,
    },
    gas: {
      enabled: false,
      chain_id: 56,
      rpc_urls: ["https://bsc-dataseed.bnbchain.org", "https://bsc-dataseed.defibit.io"],
      fund_enabled: false,
      sweep_enabled: false,
      max_eth_per_day: 1.0,
    },
    project: {
      domain: "example.com",
      base_url: "https://api.example.com",
      frontend_url: "https://app.example.com",
      turnstile_sitekey: "",
    },
  };
}

function defaultSocialConfig() {
  return {
    _说明: "多开浏览器(CDP)与 X/Google 账号对接配置。",
    chrome_profiles: {
      windows_root: "",
      base_cdp_port: 9222,
      index_offset: 0,
      clone_temp_profile: true,
      headless: true,
    },
    twitter: {
      mode: "cookie_http",
      use_global_cookies: true,
      cookies_file: "x_cookies.txt",
      swap_x_twitter_host: true,
    },
    google: { mode: "windows_cdp_only" },
  };
}

function defaultMailConfig() {
  return {
    _说明: "邮箱验证码接收配置（支持小水滴网页/旧接口双通道与休眠唤醒）。",
    enabled: false,
    provider: "bujidian",
    emails_file: "emails.txt",
    bujidian: {
      web_auth: "",
      server_node: "4",
      client_id: "",
      auth_code: "",
      sender: "",
      fetch_num: 5,
      wake_on_timeout: true,
      wake_wait_seconds: 3,
    },
    wait_seconds: 30,
    poll_interval_seconds: 6,
    code_patterns: [],
  };
}

function isPlaceholderValue(val) {
  if (typeof val === "boolean" || typeof val === "number") return false;
  if (val === null || val === undefined) return true;
  if (typeof val === "string") {
    const s = val.trim();
    if (!s) return true;
    const upper = s.toUpperCase();
    if (upper.startsWith("YOUR_") || upper === "CHANGEME" || upper === "NONE" || upper === "NULL") {
      return true;
    }
    if (s.includes("在此填入") || s.includes("示例") || s.includes("请填")) {
      return true;
    }
  }
  return false;
}

function isPlainObject(v) {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

function deepMergeConfig(base, override) {
  const out = JSON.parse(JSON.stringify(base));
  if (!isPlainObject(override)) return out;
  for (const [k, ovVal] of Object.entries(override)) {
    if (k in out && isPlainObject(out[k]) && isPlainObject(ovVal)) {
      out[k] = deepMergeConfig(out[k], ovVal);
      continue;
    }
    if (k in out) {
      const baseVal = out[k];
      if (Array.isArray(ovVal) && ovVal.length === 0 && Array.isArray(baseVal) && baseVal.length > 0) {
        continue;
      }
      if (isPlaceholderValue(ovVal) && !isPlaceholderValue(baseVal)) {
        continue;
      }
    }
    out[k] = JSON.parse(JSON.stringify(ovVal));
  }
  return out;
}

function readJsonDict(filePath) {
  if (!filePath || !fs.existsSync(filePath)) return {};
  try {
    let raw = fs.readFileSync(filePath, "utf8");
    if (raw.charCodeAt(0) === 0xfeff) raw = raw.slice(1);
    const parsed = JSON.parse(raw);
    return isPlainObject(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

function loadMergedJson(filename, defaultFactory, paths, inheritGlobal = true) {
  if (NEVER_INHERIT_FILES.has(String(filename).toLowerCase())) {
    throw new Error(`安全限制：敏感资产文件 ${filename} 禁止继承`);
  }
  let merged = defaultFactory();
  if (inheritGlobal && paths.defaultsDir) {
    const globalData = readJsonDict(path.join(paths.defaultsDir, filename));
    if (Object.keys(globalData).length > 0) {
      merged = deepMergeConfig(merged, globalData);
    }
  }
  let projFile = path.join(paths.configDir, filename);
  if (!fs.existsSync(projFile) && fs.existsSync(path.join(paths.root, filename))) {
    projFile = path.join(paths.root, filename);
  }
  const projData = readJsonDict(projFile);
  if (Object.keys(projData).length > 0) {
    merged = deepMergeConfig(merged, projData);
  }

  if (filename === "solver.json") {
    const envSolver = String(process.env.AUTO_FACTORY_LOCAL_SOLVER_DIR || "").trim();
    if (envSolver) {
      merged.local = merged.local || {};
      if (process.platform === "win32") merged.local.windows_dir = envSolver;
      else merged.local.mac_dir = envSolver;
    }
  } else if (filename === "social.json") {
    const envProfiles = String(process.env.AUTO_FACTORY_CHROME_PROFILES_DIR || "").trim();
    if (envProfiles) {
      merged.chrome_profiles = merged.chrome_profiles || {};
      merged.chrome_profiles.windows_root = envProfiles;
    }
  }
  return merged;
}

function loadProjectConfigs(paths) {
  return {
    proxy: loadMergedJson("proxy.json", defaultProxyConfig, paths, true),
    solver: loadMergedJson("solver.json", defaultSolverConfig, paths, true),
    config: loadMergedJson("config.json", defaultProjectConfig, paths, true),
    social: loadMergedJson("social.json", defaultSocialConfig, paths, true),
    mail: loadMergedJson("mail.json", defaultMailConfig, paths, true),
  };
}

function writeExampleConfigs(configDir) {
  fs.mkdirSync(configDir, { recursive: true });
  const examples = {
    "proxy.example.json": defaultProxyConfig(true),
    "solver.example.json": defaultSolverConfig(),
    "config.example.json": defaultProjectConfig(),
    "social.example.json": defaultSocialConfig(),
    "mail.example.json": defaultMailConfig(),
  };
  for (const [name, payload] of Object.entries(examples)) {
    fs.writeFileSync(path.join(configDir, name), JSON.stringify(payload, null, 2) + "\n", "utf8");
  }
  fs.writeFileSync(
    path.join(configDir, "wallets.example.txt"),
    "# 每行填入一个主号 EVM 私钥（绝不写入 CSV）\n0x在此填入你的64位主号私钥\n",
    "utf8"
  );
  fs.writeFileSync(
    path.join(configDir, "emails.example.txt"),
    "# 每行填入一个接码邮箱（邮箱----密码）\nexample@domain.com----在此填入邮箱密码\n",
    "utf8"
  );
  fs.writeFileSync(
    path.join(configDir, "x_cookies.example.txt"),
    "# 按 1..N 编号对齐；未配置时可继承全局 defaults/x_cookies.txt\nauth_token=在此填入; ct0=在此填入\n",
    "utf8"
  );
}

module.exports = {
  defaultProxyConfig,
  defaultSolverConfig,
  defaultProjectConfig,
  defaultSocialConfig,
  defaultMailConfig,
  isPlaceholderValue,
  deepMergeConfig,
  loadMergedJson,
  loadProjectConfigs,
  writeExampleConfigs,
};
