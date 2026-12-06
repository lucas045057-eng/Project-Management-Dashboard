#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工具 7：手动在 Mac 立即启动指定项目（补跑今日任务）(7_手动启动Mac项目.py)
====================================================================
功能特性：
1. 启动前自动比对 Windows 本地与 Mac 当前版本的 `projects.yaml`，配置不一致时提醒先同步；
2. 自动探测 Mac 上是否已有运行中的任务 (`active_task.json`)，防止并发撞车或 nonce 冲突；
3. 支持推荐的「Mac 后台安全脱钩运行」(nohup)，关闭 Windows 终端窗口也不会中断 Mac 任务；
4. 支持 `--list` 查看项目列表，支持 `--run <项目ID> [--wait]` 非交互式调用。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

FACTORY_DIR = Path(__file__).resolve().parent
PROJECTS_YAML = FACTORY_DIR / "projects.yaml"
MAC_CONN_FILE = FACTORY_DIR / "mac_connection.json"

if str(FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR))

from factory_lib.mac_connection import MacConnection, load_mac_connection, ssh_base_args  # noqa: E402
from factory_lib.projects_config import load_projects_config, utc_to_shanghai_hm  # noqa: E402
import mac_deploy  # noqa: E402


def _configure_utf8() -> None:
    """确保 Windows 控制台以 UTF-8 编码输出中文，避免乱码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def _load_status_module() -> Any:
    """按路径加载 5_查看Mac状态.py，复用其安全的远程执行函数。"""
    mod_path = FACTORY_DIR / "5_查看Mac状态.py"
    spec = importlib.util.spec_from_file_location("auto_factory_mac_status", mod_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载模块: {mod_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def configs_in_sync(local_text: str, remote_text: str) -> bool:
    """标准化换行符与首尾空白后，判断本地与远端 projects.yaml 内容是否一致。"""
    norm_local = str(local_text or "").replace("\r\n", "\n").strip()
    norm_remote = str(remote_text or "").replace("\r\n", "\n").strip()
    return norm_local == norm_remote


def resolve_task_selection(tasks: Sequence[Mapping[str, Any]], selection: str) -> Optional[dict[str, Any]]:
    """支持按 1-based 序号或精确项目 ID 匹配任务。"""
    sel = str(selection or "").strip()
    if not sel:
        return None
    if sel.isdigit():
        idx = int(sel) - 1
        if 0 <= idx < len(tasks):
            return dict(tasks[idx])
    for task in tasks:
        if str(task.get("id", "")).strip() == sel:
            return dict(task)
    return None


def _status_badge(task: Mapping[str, Any]) -> str:
    if task.get("archived"):
        return "📦 归档"
    if task.get("enabled", True):
        return "🟢 启用"
    return "⚪ 暂停"


def print_selectable_tasks(cfg: Mapping[str, Any]) -> None:
    """打印可手动启动的项目清单（含参数与 UTC/北京时间）。"""
    tasks = cfg.get("tasks", [])
    print("=" * 84)
    print(f" 🚀 手动启动 Mac 项目（补跑今日任务）| 当前共登记 {len(tasks)} 个项目")
    print("=" * 84)
    if not tasks:
        print("  (当前还没有登记任何项目，请先通过 `一键新建项目.bat` 或 `一键管理项目.bat` 添加项目)")
        print("=" * 84)
        return

    for idx, t in enumerate(tasks, start=1):
        utime = str(t.get("utc_time", "02:00"))
        bj = utc_to_shanghai_hm(utime)
        print(
            f" {idx:>2}. [{_status_badge(t)}] {t['id']:<18} | {t.get('name', ''):<16} | "
            f"UTC {utime} (北京 {bj})"
        )
        print(f"     类型: {t.get('type', 'python')} | 入口: {t.get('entry', '')} | 参数: {t.get('args', '')}")
    print("=" * 84)


def _probe_remote_mac_state(conn: MacConnection) -> dict[str, Any]:
    """一次 SSH 探针拉取 Mac 活跃任务锁与 current/projects.yaml 原文。"""
    root = conn.root_dir
    probe_py = "\n".join([
        "import json, os, sys",
        "from pathlib import Path",
        "root = Path(sys.argv[1]).expanduser()",
        "shared = root / 'shared' if (root / 'current').exists() else root / 'logs'",
        "sched = shared / 'scheduler'",
        "cands = list(sorted((sched / 'active_tasks').glob('*.json'))) if (sched / 'active_tasks').is_dir() else []",
        "if (sched / 'active_task.json').is_file(): cands.append(sched / 'active_task.json')",
        "found = {}",
        "for fp in cands:",
        "    try:",
        "        data = json.loads(fp.read_text(encoding='utf-8'))",
        "        pid = int(data.get('pid', 0))",
        "        tid = str(data.get('task_id', '')).strip()",
        "        if pid > 0:",
        "            try:",
        "                os.kill(pid, 0)",
        "            except PermissionError:",
        "                pass",
        "            except OSError:",
        "                continue",
        "            key = tid or f'pid:{pid}'",
        "            if key not in found:",
        "                found[key] = data",
        "    except Exception:",
        "        continue",
        "active_list = list(found.values())",
        "cur_yaml = root / 'current' / 'projects.yaml'",
        "yaml_text = cur_yaml.read_text(encoding='utf-8') if cur_yaml.exists() else None",
        "print(json.dumps({'active_task': active_list[0] if active_list else None, 'active_tasks': active_list, 'remote_yaml': yaml_text, 'has_current': (root / 'current').exists()}, ensure_ascii=False))",
    ])
    cmd = (
        'PY_BIN="/Library/Frameworks/Python.framework/Versions/3.13/bin/python3"; '
        '[ -x "$PY_BIN" ] || PY_BIN="/opt/homebrew/bin/python3"; '
        '[ -x "$PY_BIN" ] || PY_BIN="/usr/local/bin/python3"; '
        '[ -x "$PY_BIN" ] || PY_BIN="$(command -v python3)"; '
        f'"$PY_BIN" -c {shlex.quote(probe_py)} {shlex.quote(root)}'
    )
    res = subprocess.run(
        ssh_base_args(conn, batch_mode=True) + [cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout or f"exit={res.returncode}").strip())
    return json.loads(res.stdout.strip() or "{}")


def interactive_launch() -> int:
    """中文交互向导：检查同步与运行锁 -> 选择项目 -> 安全触发 Mac 运行。"""
    cfg = load_projects_config(PROJECTS_YAML)
    tasks = cfg.get("tasks", [])
    if not tasks:
        print_selectable_tasks(cfg)
        return 0

    conn = load_mac_connection(MAC_CONN_FILE)
    print(f"📡 正在连接 Mac ({conn.user}@{conn.host}) 检查当前状态与配置版本...")
    try:
        remote_state = _probe_remote_mac_state(conn)
    except subprocess.TimeoutExpired:
        print("❌ 连接 Mac 超时！请确认 Mac 未休眠且处于同一局域网。")
        return 1
    except Exception as exc:
        print(f"❌ 无法读取 Mac 状态: {exc}")
        return 1

    local_yaml_text = PROJECTS_YAML.read_text(encoding="utf-8") if PROJECTS_YAML.exists() else ""
    remote_yaml_text = remote_state.get("remote_yaml")

    if remote_yaml_text is None:
        ans = input(
            "\n⚠️ Mac 上尚未找到 `current/projects.yaml`，是否先执行一次一键同步？"
            "(y=先同步到 Mac / 回车=跳过): "
        ).strip().lower()
        if ans in ("y", "yes"):
            rc = mac_deploy.main(["deploy"])
            if rc != 0:
                print("❌ 同步失败，已中止启动。")
                return rc
    elif not configs_in_sync(local_yaml_text, remote_yaml_text):
        ans = input(
            "\n⚠️ 检测到本地配置与 Mac 当前版本不一致，是否先同步到 Mac 再启动？"
            "(y=先同步再启动 / 回车=直接用 Mac 现有版本): "
        ).strip().lower()
        if ans in ("y", "yes"):
            rc = mac_deploy.main(["deploy"])
            if rc != 0:
                print("❌ 同步失败，已中止启动。")
                return rc

    active_list = remote_state.get("active_tasks") or ([remote_state["active_task"]] if remote_state.get("active_task") else [])
    if active_list:
        summary = ", ".join(f"{a.get('task_id')}(PID {a.get('pid')})" for a in active_list)
        if len(active_list) >= 5:
            print(f"\n⚠️ Mac 当前同时运行任务已达上限 ({len(active_list)}/5): {summary}，请先停止其中一个再启动。")
        else:
            print(f"\nℹ️ Mac 当前正在运行 ({len(active_list)}/5): {summary}（支持最多 5 个不同项目并发运行）")

    print()
    print_selectable_tasks(cfg)

    selected: Optional[dict[str, Any]] = None
    while selected is None:
        raw_sel = input("\n请输入要手动启动的项目 序号 或 ID (输入 q 取消退出): ").strip()
        if raw_sel.lower() in ("q", "quit", "exit"):
            print("已取消。")
            return 0
        selected = resolve_task_selection(tasks, raw_sel)
        if selected is None:
            print("❌ 未找到对应的序号或项目 ID，请重新输入。")

    tid = str(selected["id"])
    print(f"\n📌 已选择项目: `{tid}` ({selected.get('name', '')}) | 参数: {selected.get('args', '')}")
    if selected.get("archived") or not selected.get("enabled", True):
        print("ℹ️ 提示：该项目当前处于暂停或归档状态，但手工补跑依然允许单独执行。")

    mode = input(
        "\n启动方式：回车=Mac后台安全运行(推荐，关窗不中断) / w=前台看着跑 / n=取消 > "
    ).strip().lower()
    if mode in ("n", "no"):
        print("已取消。")
        return 0

    status_mod = _load_status_module()
    return status_mod.run_remote_project(conn, tid, background=(mode != "w"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="手动在 Mac 立即启动指定项目（补跑今日任务）")
    parser.add_argument("--list", action="store_true", help="非交互列出本地配置中的可启动项目")
    parser.add_argument("--run", type=str, metavar="PROJECT_ID", help="非交互立即在 Mac 启动指定项目 ID")
    parser.add_argument("--wait", action="store_true", help="配合 --run 使用，在前台等待运行结束并实时输出")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list:
        cfg = load_projects_config(PROJECTS_YAML)
        print_selectable_tasks(cfg)
        return 0

    if args.run:
        conn = load_mac_connection(MAC_CONN_FILE)
        status_mod = _load_status_module()
        return status_mod.run_remote_project(conn, args.run, background=not args.wait)

    return interactive_launch()


if __name__ == "__main__":
    sys.exit(main())
