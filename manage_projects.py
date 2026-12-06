#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Auto-Factory Windows 端权威项目管理 CLI (manage_projects.py)
============================================================
提供结构化命令管理 `projects.yaml`（增、暂停、恢复、归档/移除、状态看板、立即试跑）：
  python manage_projects.py status
  python manage_projects.py add --id demo --type python --entry projects/demo/main.py --utc-time 01:30
  python manage_projects.py pause demo
  python manage_projects.py resume demo
  python manage_projects.py remove demo --yes
  python manage_projects.py run-now demo
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

FACTORY_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = FACTORY_DIR / "projects.yaml"

if str(FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR))

from factory_lib.projects_config import (  # noqa: E402
    add_task,
    archive_task,
    get_task,
    load_projects_config,
    remove_task,
    save_projects_config,
    set_task_enabled,
    utc_to_shanghai_hm,
)


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def _cmd_add(args: argparse.Namespace, config_path: Path, factory_dir: Path) -> int:
    cfg = load_projects_config(config_path)
    task_dict: dict[str, Any] = {
        "id": args.id,
        "name": args.name or f"{args.id} 每日自动任务",
        "type": args.type,
        "entry": args.entry or (f"projects/{args.id}/index.js" if args.type == "node" else f"projects/{args.id}/main.py"),
        "utc_time": args.utc_time,
        "timeout_minutes": args.timeout_minutes,
        "retry": args.retry,
    }
    if args.args is not None:
        task_dict["args"] = args.args

    try:
        add_task(cfg, task_dict)
        save_projects_config(config_path, cfg, factory_dir=factory_dir)
    except ValueError as exc:
        print(f"❌ 添加项目失败: {exc}")
        return 2

    print(f"✅ 已添加项目 `{args.id}`，每日运行时间: {args.utc_time} UTC (北京时间 {utc_to_shanghai_hm(args.utc_time)})")
    return 0


def _cmd_toggle(args: argparse.Namespace, config_path: Path, factory_dir: Path, enabled: bool) -> int:
    cfg = load_projects_config(config_path)
    try:
        set_task_enabled(cfg, args.id, enabled)
        save_projects_config(config_path, cfg, factory_dir=factory_dir)
    except ValueError as exc:
        print(f"❌ 操作失败: {exc}")
        return 2

    state_label = "已恢复启用" if enabled else "已暂停"
    print(f"✅ 项目 `{args.id}` {state_label}。")
    return 0


def _cmd_remove(args: argparse.Namespace, config_path: Path, factory_dir: Path) -> int:
    cfg = load_projects_config(config_path)
    if get_task(cfg, args.id) is None:
        print(f"❌ 操作失败: 未找到项目 id: '{args.id}'")
        return 2

    if not args.yes:
        if not sys.stdin.isatty():
            print("❌ 非交互模式下执行 remove 必须显式传入 --yes 确认。")
            return 2
        action_desc = "从排期表永久移除（不删源码文件夹）" if args.purge else "归档并停用"
        ans = input(f"⚠️ 确认{action_desc}项目 `{args.id}`？(输入 yes 确认): ").strip().lower()
        if ans != "yes":
            print("已取消。")
            return 2

    try:
        if args.purge:
            remove_task(cfg, args.id)
            msg = f"✅ 已从排期表移除 `{args.id}`（源码与数据文件保留在 projects/ 下未删除）。"
        else:
            archive_task(cfg, args.id)
            msg = f"✅ 已归档并停用 `{args.id}`（archived=true, enabled=false，历史文件完整保留）。"
        save_projects_config(config_path, cfg, factory_dir=factory_dir)
    except ValueError as exc:
        print(f"❌ 操作失败: {exc}")
        return 2

    print(msg)
    return 0


def _cmd_status(config_path: Path) -> int:
    try:
        cfg = load_projects_config(config_path)
    except ValueError as exc:
        print(f"❌ 读取配置失败: {exc}")
        return 2

    tasks = cfg.get("tasks", [])
    report_utc = cfg.get("daily_report_utc", "12:00")
    print("=" * 88)
    print(
        f" 📋 Auto-Factory 排期总表 | 权威配置: {config_path} | 日报: {report_utc} UTC "
        f"(Asia/Shanghai {utc_to_shanghai_hm(report_utc)})"
    )
    print("=" * 88)
    if not tasks:
        print("  (当前未登记任何项目)")
        print("=" * 88)
        return 0

    print(f"{'ID':<20} {'状态':<10} {'类型':<8} {'UTC':<8} {'Asia/Shanghai':<16} {'入口路径'}")
    print("-" * 88)
    for t in tasks:
        if t.get("archived"):
            st = "📦 已归档"
        elif t.get("enabled", True):
            st = "🟢 启用"
        else:
            st = "⚪ 暂停"
        utime = str(t.get("utc_time", ""))
        bj = utc_to_shanghai_hm(utime)
        print(f"{t['id']:<20} {st:<10} {t['type']:<8} {utime:<8} {bj:<16} {t['entry']}")
    print("=" * 88)
    return 0


def _cmd_run_now(args: argparse.Namespace) -> int:
    scheduler_py = FACTORY_DIR / "scheduler.py"
    res = subprocess.run([sys.executable, str(scheduler_py), "--run-now", args.id])
    return res.returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Auto-Factory 权威项目管理 CLI")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="projects.yaml 路径")
    parser.add_argument("--factory-dir", type=Path, default=None, help="Auto-Factory 根目录（默认取 config 所在目录）")

    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add", help="添加项目到每日 UTC 排期")
    p_add.add_argument("--id", required=True, help="项目唯一 ID")
    p_add.add_argument("--name", default="", help="项目中文名称")
    p_add.add_argument("--type", required=True, choices=["python", "node"], help="运行类型")
    p_add.add_argument("--entry", default="", help="入口相对路径（必须位于 projects/ 下）")
    p_add.add_argument("--utc-time", required=True, help="每日运行 UTC 时间 (HH:MM)")
    p_add.add_argument("--args", default=None, help="运行参数")
    p_add.add_argument("--timeout-minutes", type=int, default=60, help="超时分钟数")
    p_add.add_argument("--retry", type=int, default=1, help="失败重试次数")

    p_pause = sub.add_parser("pause", help="暂停项目")
    p_pause.add_argument("id", help="项目 ID")

    p_resume = sub.add_parser("resume", help="恢复启用项目")
    p_resume.add_argument("id", help="项目 ID")

    p_remove = sub.add_parser("remove", help="归档（或 --purge 移除）项目")
    p_remove.add_argument("id", help="项目 ID")
    p_remove.add_argument("--yes", action="store_true", help="跳过确认")
    p_remove.add_argument("--purge", action="store_true", help="从排期列表移出条目（仍保留硬盘源码）")

    sub.add_parser("status", help="查看排期与 UTC/北京时间对照")

    p_run = sub.add_parser("run-now", help="立即本地执行一次指定项目")
    p_run.add_argument("id", help="项目 ID")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    config_path = Path(args.config).resolve()
    factory_dir = Path(args.factory_dir).resolve() if args.factory_dir else config_path.parent

    if args.command == "add":
        return _cmd_add(args, config_path, factory_dir)
    if args.command == "pause":
        return _cmd_toggle(args, config_path, factory_dir, enabled=False)
    if args.command == "resume":
        return _cmd_toggle(args, config_path, factory_dir, enabled=True)
    if args.command == "remove":
        return _cmd_remove(args, config_path, factory_dir)
    if args.command == "status":
        return _cmd_status(config_path)
    if args.command == "run-now":
        return _cmd_run_now(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
