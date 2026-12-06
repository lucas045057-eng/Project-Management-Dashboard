#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
[项目名称] 自动化入口 (Auto-Factory V2 标准分层模板)
============================================================
写新项目时主要只需编辑：
  - app/api.py       (接口层：抓包到的 HTTP / 链上接口)
  - app/workflow.py  (流程层：日常 / 查询 / 拉新编排)
支持模式：
  - 人工交互：python main.py (或双击 启动_Win.bat / 启动_Mac.command)
  - 自动调度：python main.py --auto --action daily --range all
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from lib import (
    AccountLedgerStore,
    DailyTaskLedger,
    ProjectPaths,
    ProxyRuntime,
    SafeLogger,
    SolverManager,
    WalletKeyRing,
    configure_console_utf8,
    load_project_configs,
)
from app.workflow import ProjectRunner
from ui.menu import run_interactive_menu

configure_console_utf8()

PROJECT_DIR = Path(__file__).resolve().parent
PROJECT_NAME = PROJECT_DIR.name

# 供 Web 面板与 CLI 自动识别的标准动作清单
SUPPORTED_ACTIONS: list[str] = ["daily", "query", "invite", "force", "preflight"]


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=f"{PROJECT_NAME} 自动化脚本 (Auto-Factory V2)")
    p.add_argument("--auto", action="store_true", help="无人值守模式（跳过交互询问，供 Mac 调度器使用）")
    p.add_argument(
        "--action",
        type=str,
        default="daily",
        choices=SUPPORTED_ACTIONS,
        help="执行模式：" + " / ".join(SUPPORTED_ACTIONS),
    )
    p.add_argument("--range", type=str, default="all", help="账号范围，如 1-50 或 1,3,10-20")
    p.add_argument("--workers", type=int, default=0, help="覆盖 config.json 中的并发线程数 (0=沿用配置)")
    p.add_argument("--force", action="store_true", help="忽略今日已完成标记强制重跑")
    return p


def main() -> int:
    args = build_arg_parser().parse_args()
    paths = ProjectPaths(PROJECT_DIR, project_id=PROJECT_NAME)
    paths.ensure_dirs()

    configs = load_project_configs(paths)
    logger = SafeLogger(paths.storage_root, prefix="run", logs_dir=paths.logs_dir)
    proxy_rt = ProxyRuntime(paths.root, config_dict=configs["proxy"], paths=paths, logger=logger)
    solver = SolverManager(
        configs["solver"],
        runtime_file=paths.solver_runtime_file,
        search_root=paths.root,
        logger=logger,
    )

    wallet_entries = WalletKeyRing.load_main_wallets(paths.wallets_file)
    ledger_store = AccountLedgerStore(paths.accounts_csv)
    accounts = ledger_store.sync_with_wallets(wallet_entries)

    runner = ProjectRunner(
        project_name=PROJECT_NAME,
        paths=paths,
        configs=configs,
        wallet_entries=wallet_entries,
        accounts=accounts,
        ledger_store=ledger_store,
        proxy_rt=proxy_rt,
        solver=solver,
        logger=logger,
    )

    try:
        if args.auto or not sys.stdin.isatty():
            action = "force" if (args.force and args.action == "daily") else args.action
            return runner.run_auto(action=action, range_spec=args.range, workers=args.workers)
        return run_interactive_menu(runner)
    finally:
        solver.close()


if __name__ == "__main__":
    sys.exit(main())
