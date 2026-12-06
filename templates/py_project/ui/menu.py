# -*- coding: utf-8 -*-
"""交互式控制台菜单 (ui/menu.py)。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lib import RuntimeControl, utc_today
from ui.console import print_menu

if TYPE_CHECKING:
    from app.workflow import ProjectRunner


def _ask(prompt: str, default: str = "") -> str:
    try:
        val = input(prompt).strip()
        return val or default
    except (EOFError, KeyboardInterrupt):
        return default


def run_interactive_menu(runner: ProjectRunner) -> int:
    while True:
        print_menu(
            project_name=runner.project_name,
            domain=runner.domain,
            items=[
                ("1", "日常模式：按 UTC 日切自动跳过今日已完成账号"),
                ("2", "查询模式：刷新积分与主号邀请码（不签到、不发交易）"),
                ("3", "拉新模式：生成小号写入 config/invite.txt 并执行邀请任务"),
                ("4", "强制重跑：忽略今日已完成状态全量执行"),
                ("5", "环境体检：检查钱包数 / 代理出口 / 本地打码 / 接码邮箱 / X登录态"),
                ("q", "退出"),
            ],
            daily_tz=runner.tz_mode,
            today_str=utc_today(runner.tz_mode),
        )
        choice = _ask("请选择操作 (回车=1): ", "1").lower()
        if choice in ("q", "quit", "exit"):
            return 0
        if choice == "5":
            runner.run_preflight()
            continue
        if choice == "3":
            raw_cnt = _ask("本次生成多少个邀请小号 (回车=1): ", "1")
            cnt = int(raw_cnt) if raw_cnt.isdigit() else 1
            rt = RuntimeControl(logger=runner.logger)
            rt.start_hotkey_listener(auto_mode=False)
            try:
                runner.run_invite(count=cnt, runtime_ctrl=rt)
            finally:
                rt.stop()
            continue

        total = len(runner.accounts)
        range_spec = _ask(f"账号范围 (如 1-50 或 1,3,10-20，回车=全部 {total} 个): ", "all")
        default_w = int((runner.cfg.get("concurrency") or {}).get("workers") or 5)
        raw_w = _ask(f"并发线程数 (回车={default_w}): ", str(default_w))
        workers = int(raw_w) if raw_w.isdigit() else default_w

        rt = RuntimeControl(logger=runner.logger, on_stop_callback=lambda: runner.ledger_store.save(runner.accounts))
        rt.start_hotkey_listener(auto_mode=False)
        runner.logger.info("已开启热键监控（运行中可按 P暂停 / R继续 / Q安全保存退出）")
        try:
            runner.run_daily(
                range_spec=range_spec,
                workers=workers,
                force=(choice == "4"),
                query_only=(choice == "2"),
                runtime_ctrl=rt,
            )
        finally:
            rt.stop()
