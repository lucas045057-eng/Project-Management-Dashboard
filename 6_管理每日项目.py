#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工具 6：每日项目管理与 UTC 排期调整中心 (6_管理每日项目.py)
============================================================
提供交互式中文管理菜单，底层统一调用 `factory_lib.projects_config`（严格校验与原子落盘）。

支持 CLI 快捷命令与中文交互菜单：
  python 6_管理每日项目.py --list                 # 查看所有项目（含 UTC 与北京时间对比）
  python 6_管理每日项目.py --enable <id>          # 启用指定项目
  python 6_管理每日项目.py --disable <id>         # 暂停/削减指定项目
  python 6_管理每日项目.py --time <id> <HH:MM>    # 修改项目每日 UTC 运行时间
  python 6_管理每日项目.py --remove <id>          # 归档并停用指定项目
  python 6_管理每日项目.py                        # 进入交互式中文管理菜单
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

FACTORY_DIR = Path(__file__).resolve().parent
PROJECTS_YAML = FACTORY_DIR / "projects.yaml"
PROJECTS_DIR = FACTORY_DIR / "projects"

if str(FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR))

from factory_lib.projects_config import (  # noqa: E402
    add_task,
    archive_task,
    is_valid_hh_mm,
    load_projects_config,
    save_projects_config,
    set_task_enabled,
    update_task_time,
    utc_to_shanghai_hm,
)


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def print_projects(cfg: dict[str, Any]) -> None:
    tasks = cfg.get("tasks", [])
    report_utc = cfg.get("daily_report_utc", "12:00")
    print("=" * 82)
    print(
        f" 📋 Auto-Factory 每日项目排期清单 (共 {len(tasks)} 个 | "
        f"日报: {report_utc} UTC / 北京 {utc_to_shanghai_hm(report_utc)})"
    )
    print("=" * 82)
    if not tasks:
        print("  (当前还没有登记任何项目。可运行 `1_新建项目.py` 新建，或把已有项目放进 `projects/` 后在此登记)")
        print("=" * 82)
        return

    for idx, t in enumerate(tasks, start=1):
        if t.get("archived"):
            en = "📦 归档"
        elif t.get("enabled", True):
            en = "🟢 启用"
        else:
            en = "⚪ 暂停"
        utime = str(t.get("utc_time", "02:00"))
        bj = utc_to_shanghai_hm(utime)
        print(
            f" {idx:>2}. [{en}] {t['id']:<20} | {t.get('type', 'python'):<6} | "
            f"UTC {utime} (北京时间 {bj}) | {t.get('name', '')}"
        )
        print(f"     入口: {t.get('entry', '')}   参数: {t.get('args', '')}")
    print("=" * 82)


def find_task(cfg: dict[str, Any], ident: str) -> Optional[dict[str, Any]]:
    tasks = cfg.get("tasks", [])
    if ident.isdigit():
        idx = int(ident) - 1
        if 0 <= idx < len(tasks):
            return tasks[idx]
    for t in tasks:
        if t.get("id") == ident:
            return t
    return None


def detect_unregistered_projects(cfg: dict[str, Any]) -> list[dict[str, str]]:
    if not PROJECTS_DIR.exists():
        return []
    registered = {t.get("id") for t in cfg.get("tasks", [])}
    found: list[dict[str, str]] = []
    for p in sorted(PROJECTS_DIR.iterdir()):
        if not p.is_dir() or p.name in registered or p.name.startswith("."):
            continue
        if (p / "main.py").exists():
            found.append({"id": p.name, "type": "python", "entry": f"projects/{p.name}/main.py", "args": "--auto --range all"})
        elif (p / "index.js").exists():
            found.append({"id": p.name, "type": "node", "entry": f"projects/{p.name}/index.js", "args": "--once --range all"})
        else:
            py_files = sorted(p.glob("*.py"))
            if py_files:
                found.append({"id": p.name, "type": "python", "entry": f"projects/{p.name}/{py_files[0].name}", "args": "--auto --range all"})
    return found


def ask_sync_to_mac() -> bool:
    ans = input("\n🔄 是否立即将最新配置部署到旁边的 Mac？(y=立即部署 / 回车=稍后): ").strip().lower()
    if ans in ("y", "yes"):
        res = subprocess.run([sys.executable, str(FACTORY_DIR / "4_同步到Mac.py")])
        return res.returncode == 0
    return False


def interactive_menu() -> int:
    changed = False
    while True:
        cfg = load_projects_config(PROJECTS_YAML)
        print()
        print_projects(cfg)
        print(" 操作菜单：")
        print("  1 - 启用某个项目（恢复每天定时运行）")
        print("  2 - 暂停/削减某个项目（设为 enabled: false，不删代码）")
        print("  3 - 修改某个项目的每日 UTC 运行时间")
        print("  4 - 登记一个已放入 projects/ 目录的新项目")
        print("  5 - 归档某个项目（停用并标记 archived: true，不删文件夹）")
        print("  6 - 修改每日汇总日报时间 / Webhook 推送地址")
        print("  7 - 手动立即在 Mac 启动某个项目（补跑今日任务）")
        print("  s - 立即同步部署到 Mac")
        print("  q - 退出")

        choice = input("\n请选择操作 (1-7 / s / q): ").strip().lower()
        if choice in ("q", "quit", "exit"):
            if changed:
                ask_sync_to_mac()
            return 0

        if choice == "s":
            subprocess.run([sys.executable, str(FACTORY_DIR / "4_同步到Mac.py")])
            changed = False
            continue

        if choice in ("1", "2"):
            ident = input("请输入要操作项目的 序号 或 ID: ").strip()
            t = find_task(cfg, ident)
            if not t:
                print("❌ 未找到该项目！")
                continue
            enable_flag = choice == "1"
            try:
                set_task_enabled(cfg, t["id"], enable_flag)
                save_projects_config(PROJECTS_YAML, cfg, factory_dir=FACTORY_DIR)
            except ValueError as exc:
                print(f"❌ 保存失败: {exc}")
                continue
            changed = True
            print(f"✅ 已将 `{t['id']}` 设置为 {'🟢 启用' if enable_flag else '⚪ 暂停'}！")

        elif choice == "3":
            ident = input("请输入要改时间的项目 序号 或 ID: ").strip()
            t = find_task(cfg, ident)
            if not t:
                print("❌ 未找到该项目！")
                continue
            new_hm = input(f"请输入新的每日 UTC 时间 (如 01:30，当前为 {t.get('utc_time', '02:00')}): ").strip()
            try:
                update_task_time(cfg, t["id"], new_hm)
                save_projects_config(PROJECTS_YAML, cfg, factory_dir=FACTORY_DIR)
            except ValueError as exc:
                print(f"❌ 时间格式错误或校验失败: {exc}")
                continue
            changed = True
            print(f"✅ 已将 `{t['id']}` 排期调整为每天 {new_hm} UTC (北京时间 {utc_to_shanghai_hm(new_hm)})！")

        elif choice == "4":
            candidates = detect_unregistered_projects(cfg)
            if candidates:
                print("\n发现 `projects/` 下尚未登记的项目：")
                for idx, c in enumerate(candidates, start=1):
                    print(f"  {idx} - {c['id']} ({c['type']}: {c['entry']})")
                sel = input("\n输入序号直接登记，或直接输入新项目 ID: ").strip()
                if sel.isdigit() and 1 <= int(sel) <= len(candidates):
                    item = candidates[int(sel) - 1]
                else:
                    item = {"id": sel, "type": "python", "entry": f"projects/{sel}/main.py", "args": "--auto --range all"}
            else:
                pid = input("未扫描到待登记目录。请手动输入项目目录名 (位于 projects/ 下): ").strip()
                if not pid:
                    continue
                ptype = input("语言类型 (python / node，回车=python): ").strip().lower() or "python"
                default_entry = f"projects/{pid}/index.js" if ptype == "node" else f"projects/{pid}/main.py"
                default_args = "--once --range all" if ptype == "node" else "--auto --range all"
                item = {"id": pid, "type": ptype, "entry": default_entry, "args": default_args}

            name = input(f"项目中文显示名 (回车={item['id']} 每日自动任务): ").strip() or f"{item['id']} 每日自动任务"
            utime_in = input("每日运行 UTC 时间 (严格 HH:MM，回车=02:00): ").strip() or "02:00"
            try:
                add_task(cfg, {
                    "id": item["id"],
                    "name": name,
                    "type": item["type"],
                    "entry": item["entry"],
                    "args": item["args"],
                    "utc_time": utime_in,
                })
                save_projects_config(PROJECTS_YAML, cfg, factory_dir=FACTORY_DIR)
            except ValueError as exc:
                print(f"❌ 登记失败: {exc}")
                continue
            changed = True
            print(f"✅ 已将 `{item['id']}` 登记到每日 UTC 排期表！")

        elif choice == "5":
            ident = input("请输入要归档项目的 序号 或 ID (停用并保留源码文件): ").strip()
            t = find_task(cfg, ident)
            if not t:
                print("❌ 未找到该项目！")
                continue
            confirm = input(f"⚠️ 确认归档 `{t['id']}`？(输入 yes 确认): ").strip()
            if confirm == "yes":
                try:
                    archive_task(cfg, t["id"])
                    save_projects_config(PROJECTS_YAML, cfg, factory_dir=FACTORY_DIR)
                except ValueError as exc:
                    print(f"❌ 归档失败: {exc}")
                    continue
                changed = True
                print(f"✅ 已归档 `{t['id']}`。")

        elif choice == "6":
            rep_in = input(f"每日汇总日报 UTC 时间 (当前 {cfg.get('daily_report_utc', '12:00')}，回车不变): ").strip()
            if rep_in:
                if not is_valid_hh_mm(rep_in):
                    print("❌ 时间格式必须为 HH:MM (00:00~23:59)")
                    continue
                cfg["daily_report_utc"] = rep_in
            hook_in = input(f"Webhook 推送地址 (当前 '{cfg.get('webhook_url', '')}'，输入 clear 清空，回车不变): ").strip()
            if hook_in == "clear":
                cfg["webhook_url"] = ""
            elif hook_in:
                cfg["webhook_url"] = hook_in
            try:
                save_projects_config(PROJECTS_YAML, cfg, factory_dir=FACTORY_DIR)
            except ValueError as exc:
                print(f"❌ 保存失败: {exc}")
                continue
            changed = True
            print("✅ 全局日报配置已更新！")

        elif choice == "7":
            if changed:
                if ask_sync_to_mac():
                    changed = False
            subprocess.run([sys.executable, str(FACTORY_DIR / "7_手动启动Mac项目.py")])


def main() -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser(description="管理每日自动化项目开关与 UTC 排期")
    parser.add_argument("--list", action="store_true", help="查看当前项目清单")
    parser.add_argument("--enable", type=str, metavar="ID", help="启用指定项目")
    parser.add_argument("--disable", type=str, metavar="ID", help="暂停/削减指定项目")
    parser.add_argument("--time", nargs=2, metavar=("ID", "HH:MM"), help="修改项目的每日 UTC 运行时间")
    parser.add_argument("--remove", type=str, metavar="ID", help="归档并停用指定项目")
    args = parser.parse_args()

    cfg = load_projects_config(PROJECTS_YAML)

    if args.list:
        print_projects(cfg)
        return 0

    try:
        if args.enable:
            t = find_task(cfg, args.enable)
            pid = t["id"] if t else args.enable
            set_task_enabled(cfg, pid, True)
            save_projects_config(PROJECTS_YAML, cfg, factory_dir=FACTORY_DIR)
            print(f"✅ 已启用 `{pid}`")
            return 0

        if args.disable:
            t = find_task(cfg, args.disable)
            pid = t["id"] if t else args.disable
            set_task_enabled(cfg, pid, False)
            save_projects_config(PROJECTS_YAML, cfg, factory_dir=FACTORY_DIR)
            print(f"✅ 已暂停 `{pid}`")
            return 0

        if args.time:
            pid_in, hm_raw = args.time
            t = find_task(cfg, pid_in)
            pid = t["id"] if t else pid_in
            update_task_time(cfg, pid, hm_raw)
            save_projects_config(PROJECTS_YAML, cfg, factory_dir=FACTORY_DIR)
            print(f"✅ 已修改 `{pid}` 排期为 {hm_raw} UTC (北京时间 {utc_to_shanghai_hm(hm_raw)})")
            return 0

        if args.remove:
            t = find_task(cfg, args.remove)
            pid = t["id"] if t else args.remove
            archive_task(cfg, pid)
            save_projects_config(PROJECTS_YAML, cfg, factory_dir=FACTORY_DIR)
            print(f"✅ 已归档 `{pid}`")
            return 0
    except ValueError as exc:
        print(f"❌ 操作失败: {exc}")
        return 2

    return interactive_menu()


if __name__ == "__main__":
    sys.exit(main())
