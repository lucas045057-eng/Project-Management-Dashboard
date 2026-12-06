#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Auto-Factory 统一总控启动台 (launcher.py)
============================================================
将全部常用工具归集到一个中文交互菜单中，支持：
  - 双击 `一键启动控制台.bat` 进入交互总控台
  - `python launcher.py --list`       打印全部功能清单与说明
  - `python launcher.py --run <编号>`  直接执行指定编号功能
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

FACTORY_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class CommandItem:
    key: str
    group: str
    title: str
    desc: str
    script_pattern: str
    extra_args: tuple[str, ...] = ()


MENU_ITEMS: tuple[CommandItem, ...] = (
    # ---- Mac 同步与远程运维 ----
    CommandItem(
        key="1",
        group="Mac 同步与运维",
        title="同步项目到 Mac",
        desc="支持单选/多选/全量原子同步，未选中项目在 Mac 保持原样",
        script_pattern="mac_deploy.py",
        extra_args=("deploy", "--select"),
    ),
    CommandItem(
        key="2",
        group="Mac 同步与运维",
        title="查看 Mac 状态",
        desc="查看 Mac 当前运行版本、守护进程状态与今日运行看板",
        script_pattern="5_*.py",
    ),
    CommandItem(
        key="3",
        group="Mac 同步与运维",
        title="手动启动 Mac 项目",
        desc="不等定时排期，远程在 Mac 立即执行指定项目",
        script_pattern="7_*.py",
    ),
    CommandItem(
        key="4",
        group="Mac 同步与运维",
        title="打开 Web 管理面板",
        desc="启动本机可视化网页控制台，集中查看排期与运行日志",
        script_pattern="panel_server.py",
    ),
    # ---- 项目管理与开发 ----
    CommandItem(
        key="5",
        group="项目管理与开发",
        title="管理每日项目排期",
        desc="新增、暂停/恢复、归档项目，调整每日 UTC 执行时间",
        script_pattern="6_*.py",
    ),
    CommandItem(
        key="6",
        group="项目管理与开发",
        title="新建项目",
        desc="按 Auto-Factory V2 标准模板创建新项目并登记排期",
        script_pattern="1_*.py",
    ),
    CommandItem(
        key="7",
        group="项目管理与开发",
        title="打包脱敏版发群里",
        desc="自动剔除私钥、代理与运行数据，生成可分享的干净压缩包",
        script_pattern="2_*.py",
    ),
    # ---- 环境与凭据配置 ----
    CommandItem(
        key="8",
        group="环境与凭据配置",
        title="配置全局默认参数",
        desc="统一设置代理、本地打码、接码邮箱等跨项目默认配置",
        script_pattern="8_*.py",
    ),
    CommandItem(
        key="9",
        group="环境与凭据配置",
        title="启动手机/本地跨平台中控台",
        desc="启动 hub (127.0.0.1:8765)，支持单机控制与手机 5G 远程运维",
        script_pattern="hub/app/main.py",
    ),
    CommandItem(
        key="0",
        group="环境与凭据配置",
        title="首次配对 Mac 免密登录",
        desc="首次部署时配置 Windows -> Mac 的 SSH 免密连接并测试连通性",
        script_pattern="0_*.py",
    ),
)


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def _resolve_script(item: CommandItem) -> Optional[Path]:
    """根据文件名或通配模式在根目录定位目标 Python 脚本。"""
    direct = FACTORY_DIR / item.script_pattern
    if direct.is_file():
        return direct
    matches = sorted(FACTORY_DIR.glob(item.script_pattern))
    return matches[0] if matches else None


def _pad_cn(text: str, width: int) -> str:
    """按东亚终端显示宽度右侧补齐空格，避免中英文混排错位。"""
    vis = sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)
    return text + " " * max(0, width - vis)


def print_menu() -> None:
    """打印分组清晰的中文总控菜单。"""
    print()
    print("=" * 78)
    print("  🚀 Auto-Factory 统一总控启动台")
    print("=" * 78)
    last_group = ""
    for item in MENU_ITEMS:
        if item.group != last_group:
            if last_group:
                print("-" * 78)
            print(f"  【{item.group}】")
            last_group = item.group
        print(f"    [{item.key}] {_pad_cn(item.title, 22)} — {item.desc}")
    print("-" * 78)
    print("    [q] 退出总控台")
    print("=" * 78)


def run_item(item: CommandItem, passthrough_args: Sequence[str] = ()) -> int:
    """执行指定菜单项对应的 Python 工具脚本。"""
    if item.script_pattern == "hub/app/main.py":
        hub_dir = FACTORY_DIR / "hub"
        venv_py = (
            hub_dir / ".venv" / "Scripts" / "python.exe"
            if os.name == "nt"
            else hub_dir / ".venv" / "bin" / "python"
        )
        py_exec = str(venv_py) if venv_py.is_file() else sys.executable
        cmd = [py_exec, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8765", *passthrough_args]
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", AUTO_FACTORY_ROOT=str(FACTORY_DIR))
        print(f"\n▶ 正在启动 [{item.key}] {item.title} (http://127.0.0.1:8765) ...\n")
        try:
            return subprocess.run(cmd, cwd=str(hub_dir), env=env).returncode
        except KeyboardInterrupt:
            print("\n⚠️ 已停止中控台，返回总控菜单。")
            return 130

    target = _resolve_script(item)
    if target is None:
        print(f"❌ 找不到脚本: {item.script_pattern}")
        return 1

    cmd = [sys.executable, str(target), *item.extra_args, *passthrough_args]
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    print(f"\n▶ 正在启动 [{item.key}] {item.title} ({target.name}) ...\n")
    try:
        res = subprocess.run(cmd, cwd=str(FACTORY_DIR), env=env)
        return res.returncode
    except KeyboardInterrupt:
        print("\n⚠️ 已中断当前工具，返回总控菜单。")
        return 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Auto-Factory 统一总控启动台")
    parser.add_argument("--list", action="store_true", help="仅列出全部命令及使用说明后退出")
    parser.add_argument("--run", type=str, default="", help="直接执行指定编号（如 --run 1）")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_utf8()
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)

    item_map = {item.key: item for item in MENU_ITEMS}

    if args.list:
        print_menu()
        return 0

    if args.run:
        key = args.run.strip().lower()
        if key not in item_map:
            print(f"❌ 未知编号: {args.run}（可用: {', '.join(item_map.keys())}）")
            return 2
        return run_item(item_map[key], extra)

    while True:
        print_menu()
        try:
            choice = input("请选择功能编号 (输入 q 退出): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n已退出总控台。")
            return 0

        if choice in ("q", "quit", "exit"):
            print("已退出总控台。")
            return 0

        item = item_map.get(choice)
        if item is None:
            print("❌ 无效编号，请输入 0~9 或 q。")
            continue

        rc = run_item(item)
        print(f"\n--- [{item.key}] {item.title} 结束（退出码 {rc}）---")
        try:
            input("按回车键返回总控菜单...")
        except (EOFError, KeyboardInterrupt):
            print("\n已退出总控台。")
            return 0


if __name__ == "__main__":
    sys.exit(main())
