#!/usr/bin/env node
"use strict";
/**
 * [项目名称] Node.js 自动化入口 (Auto-Factory V2 标准分层模板)
 * 写新项目时主要只需编辑：
 *   - app/api.js       (接口层)
 *   - app/workflow.js  (流程层)
 */

const path = require("path");
const { ProjectPaths } = require("./core/paths");
const { loadProjectConfigs } = require("./core/configLoader");
const { AccountLedgerStore, loadMainWallets } = require("./core/accountStore");
const { SolverManager } = require("./core/solverManager");
const { ProjectRunner } = require("./app/workflow");
const { runInteractiveMenu } = require("./ui/menu");

const PROJECT_DIR = __dirname;
const PROJECT_NAME = path.basename(PROJECT_DIR);

function parseCliArgs(argv) {
  const args = { auto: false, once: false, action: "daily", range: "all", workers: 0, force: false };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--auto" || a === "--once") {
      args.auto = true;
      args.once = true;
    } else if (a === "--force") {
      args.force = true;
    } else if (a === "--action" && argv[i + 1]) {
      args.action = argv[++i];
    } else if (a.startsWith("--action=")) {
      args.action = a.split("=", 2)[1];
    } else if (a === "--range" && argv[i + 1]) {
      args.range = argv[++i];
    } else if (a.startsWith("--range=")) {
      args.range = a.split("=", 2)[1];
    } else if (a === "--workers" && argv[i + 1]) {
      args.workers = parseInt(argv[++i], 10) || 0;
    }
  }
  return args;
}

async function main() {
  const args = parseCliArgs(process.argv);
  const paths = new ProjectPaths(PROJECT_DIR, PROJECT_NAME);
  paths.ensureDirs();

  const configs = loadProjectConfigs(paths);
  const solver = new SolverManager(configs.solver, {
    runtimeFile: paths.solverRuntimeFile,
    searchRoot: paths.root,
  });

  const walletEntries = loadMainWallets(paths.walletsFile);
  const ledgerStore = new AccountLedgerStore(paths.accountsCsv);
  const accounts = ledgerStore.syncWithWallets(walletEntries);

  const runner = new ProjectRunner({
    projectName: PROJECT_NAME,
    paths,
    configs,
    walletEntries,
    accounts,
    ledgerStore,
    solver,
  });

  try {
    if (args.auto) {
      const action = args.force && args.action === "daily" ? "force" : args.action;
      return await runner.runAuto({ action, rangeSpec: args.range, workers: args.workers });
    }
    return await runInteractiveMenu(runner);
  } finally {
    solver.close();
  }
}

main()
  .then((code) => process.exit(code || 0))
  .catch((err) => {
    console.error(`❌ [致命错误] ${err?.message || err}`);
    process.exit(1);
  });
