#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工具 5：远程查看与控制 Mac 24h 守护调度器 (5_查看Mac状态.py)
============================================================
无需走去旁边敲 Mac 键盘，在 Windows 一键完成：
1. 默认无参数：拉取 Mac 原子发布状态、守护进程存活、今日运行看板、以及 `shared/logs` 日志；
2. `--run <项目ID>`：立即在 Mac 的 `current` 版本中试跑指定项目的 `--auto` 任务；
3. `--restart`：远程平滑重启 Mac 上的 `com.autofactory.scheduler` 后台守护；
4. `--rollback`：一键将 Mac 原子回滚到上一个版本 (`previous`)；
5. `--pull-report`：把 Mac 上最新的 `今日运行看板_YYYY-MM-DD.md` 拉回 Windows 本地 `logs/` 目录。
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

FACTORY_DIR = Path(__file__).resolve().parent
MAC_CONN_FILE = FACTORY_DIR / "mac_connection.json"
LOCAL_LOGS_DIR = FACTORY_DIR / "logs"
SAFE_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")

if str(FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR))

from factory_lib.mac_connection import MacConnection, load_mac_connection, ssh_base_args  # noqa: E402
import mac_deploy  # noqa: E402


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def run_ssh(conn: MacConnection, remote_cmd: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    extra: dict[str, Any] = {}
    if os.name == "nt":
        extra["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        ssh_base_args(conn, batch_mode=True) + [remote_cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        **extra,
    )


def _remote_root_prelude(root: str) -> str:
    """生成将远程根目录（支持 ~ 与 ~/...）安全展开为 $HOME 绝对路径的 shell 片段。"""
    return (
        f"ROOT={shlex.quote(root)}; "
        'case "$ROOT" in "~") ROOT="$HOME" ;; "~/"*) ROOT="$HOME/${ROOT#??}" ;; esac'
    )


def show_full_status(conn: MacConnection) -> int:
    root = conn.root_dir
    utc_today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    script = f"""
export LANG=en_US.UTF-8
export LC_ALL=en_US.UTF-8
{_remote_root_prelude(root)}
if [ -x "$ROOT/bin/activate_release.sh" ]; then
    "$ROOT/bin/activate_release.sh" status
else
    echo "=== [1] Mac 守护进程与系统信息 ==="
    echo "Mac 当前时间 (UTC): $(date -u '+%Y-%m-%d %H:%M:%S UTC') | 本地: $(date '+%Y-%m-%d %H:%M:%S')"
    launchctl list | grep com.autofactory.scheduler || echo "未加载 com.autofactory.scheduler"
fi

ACTIVE_LOCK="$ROOT/shared/scheduler/active_task.json"
if [ -f "$ACTIVE_LOCK" ]; then
    CUR_TID="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("task_id", ""))' "$ACTIVE_LOCK" 2>/dev/null || true)"
    if [ -n "$CUR_TID" ]; then
        echo ""
        echo "=== 当前运行中任务实时日志 ($CUR_TID, 最近 20 行) ==="
        UTC_TODAY_STR="$(date -u '+%Y-%m-%d')"
        CUR_TASK_LOG="$ROOT/shared/logs/projects/${{CUR_TID}}/${{UTC_TODAY_STR}}.log"
        [ -s "$CUR_TASK_LOG" ] || CUR_TASK_LOG="$ROOT/shared/logs/task_${{CUR_TID}}_${{UTC_TODAY_STR}}.log"
        if [ -s "$CUR_TASK_LOG" ]; then
            tail -n 20 "$CUR_TASK_LOG"
        else
            echo "(任务刚启动，暂无日志输出)"
        fi
    fi
fi

echo ""
echo "=== mac_daemon.out.log (最近 20 行) ==="
OUT_LOG="$ROOT/shared/logs/mac_daemon.out.log"
[ -f "$OUT_LOG" ] || OUT_LOG="$ROOT/logs/mac_daemon.out.log"
if [ -s "$OUT_LOG" ]; then
    tail -n 20 "$OUT_LOG"
else
    echo "(暂无标准输出记录)"
fi

echo ""
echo "=== mac_daemon.err.log (最近 20 行) ==="
ERR_LOG="$ROOT/shared/logs/mac_daemon.err.log"
[ -f "$ERR_LOG" ] || ERR_LOG="$ROOT/logs/mac_daemon.err.log"
if [ -s "$ERR_LOG" ]; then
    tail -n 20 "$ERR_LOG"
else
    echo "(无任何错误输出 ✅)"
fi
"""
    print(f"📡 正在连接 Mac ({conn.user}@{conn.host}) 获取运行状态...\n")
    try:
        res = run_ssh(conn, script, timeout=20)
    except subprocess.TimeoutExpired:
        print("❌ 连接 Mac 超时！请确认 Mac 未休眠且处于同一局域网。")
        return 1
    if res.stdout:
        print(res.stdout.rstrip())
    if res.returncode != 0 and res.stderr:
        print(f"\n⚠️ SSH 错误: {res.stderr.strip()}")
    return res.returncode


SAFE_OVERRIDE_ARGS_RE = re.compile(r"^[A-Za-z0-9._,\-=\s]+$")


def validate_override_args(override_args: str) -> str:
    """校验单次运行覆盖参数，严禁包含任何 shell 元字符。"""
    cleaned = str(override_args or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) > 200 or not SAFE_OVERRIDE_ARGS_RE.fullmatch(cleaned):
        raise ValueError("运行覆盖参数仅允许字母、数字、空格、横杠、逗号、等号与点号。")
    return cleaned


def build_remote_run_command(
    root: str,
    project_id: str,
    background: bool = True,
    override_args: str = "",
) -> str:
    """构造在 Mac 端防撞车、支持最多 5 并发及单次覆盖参数的 bash 命令。"""
    safe_id = str(project_id or "").strip()
    if not safe_id or not SAFE_PROJECT_ID_RE.match(safe_id):
        raise ValueError(f"非法项目 ID '{project_id}'，仅允许字母、数字、点、下划线与横杠。")
    safe_override = validate_override_args(override_args)
    override_flag = f" --override-args {shlex.quote(safe_override)}" if safe_override else ""

    lock_py = "\n".join([
        "import json, os, sys",
        "from pathlib import Path",
        "sched_dir = Path(sys.argv[1])",
        "target_id = sys.argv[2]",
        "max_conc = int(sys.argv[3])",
        "found = {}",
        "cands = []",
        "tdir = sched_dir / 'active_tasks'",
        "if tdir.is_dir():",
        "    cands.extend(sorted(tdir.glob('*.json')))",
        "legacy = sched_dir / 'active_task.json'",
        "if legacy.is_file():",
        "    cands.append(legacy)",
        "for fp in cands:",
        "    try:",
        "        data = json.loads(fp.read_text(encoding='utf-8'))",
        "        pid = int(data.get('pid', 0))",
        "        tid = str(data.get('task_id', '')).strip()",
        "    except Exception:",
        "        continue",
        "    if pid <= 0:",
        "        continue",
        "    try:",
        "        os.kill(pid, 0)",
        "    except PermissionError:",
        "        pass",
        "    except OSError:",
        "        continue",
        "    key = tid or f'pid:{pid}'",
        "    if key not in found:",
        "        found[key] = {'task_id': tid, 'pid': pid}",
        "if target_id in found:",
        "    print(f'⚠️ 项目 `{target_id}` 已在 Mac 运行中 (pid={found[target_id][\"pid\"]})，已阻止同一项目重复启动！')",
        "    sys.exit(3)",
        "if len(found) >= max_conc:",
        "    ids = ', '.join(sorted(found.keys()))",
        "    print(f'⚠️ Mac 当前同时运行任务已达上限 ({len(found)}/{max_conc}: {ids})，请先等待或停止其中一个任务！')",
        "    sys.exit(3)",
        "sys.exit(0)",
    ])

    exists_py = "\n".join([
        "import sys",
        "from pathlib import Path",
        "sys.path.insert(0, sys.argv[1])",
        "from factory_lib.projects_config import load_projects_config",
        "cfg = load_projects_config(Path(sys.argv[1]) / 'projects.yaml')",
        "ids = {str(t.get('id', '')).strip() for t in cfg.get('tasks', [])}",
        "sys.exit(0 if sys.argv[2] in ids else 1)",
    ])

    parts = [
        _remote_root_prelude(root),
        f'SAFE_ID={shlex.quote(safe_id)}',
        'if [ -d "$ROOT/current" ]; then WORK="$ROOT/current"; REL="$(basename "$(readlink "$ROOT/current")")"; SHARED="$ROOT/shared"; '
        'else WORK="$ROOT"; REL="legacy"; SHARED="$ROOT/logs"; fi',
        'cd "$WORK" || exit 1',
        'PY_BIN="$WORK/.scheduler-venv/bin/python"',
        '[ -x "$PY_BIN" ] || PY_BIN="/opt/homebrew/bin/python3"',
        '[ -x "$PY_BIN" ] || PY_BIN="/Library/Frameworks/Python.framework/Versions/3.13/bin/python3"',
        '[ -x "$PY_BIN" ] || PY_BIN="/usr/local/bin/python3"',
        '[ -x "$PY_BIN" ] || PY_BIN="$(command -v python3)"',
        (
            f'if [ -d "$SHARED/scheduler" ]; then '
            f'"$PY_BIN" -c {shlex.quote(lock_py)} "$SHARED/scheduler" "$SAFE_ID" 5; '
            f'LOCK_RC=$?; [ "$LOCK_RC" -eq 3 ] && exit 3; fi'
        ),
        (
            f'if [ ! -d "$WORK/projects/$SAFE_ID" ] && ! "$PY_BIN" -c {shlex.quote(exists_py)} "$WORK" "$SAFE_ID" 2>/dev/null; then '
            f'echo "❌ Mac 当前版本未找到项目 \'$SAFE_ID\'，请先执行 一键同步到Mac.bat"; exit 4; fi'
        ),
    ]

    if background:
        parts.extend([
            'mkdir -p "$SHARED/logs"',
            'UTC_DAY="$(date -u \'+%Y-%m-%d\')"',
            'STAMP="$(date -u \'+%Y%m%d_%H%M%S\')"',
            'MANUAL_LOG="$SHARED/logs/manual_${SAFE_ID}_${STAMP}.log"',
            'TASK_LOG="$SHARED/logs/projects/${SAFE_ID}/${UTC_DAY}.log"',
            'LEGACY_TASK_LOG="$SHARED/logs/task_${SAFE_ID}_${UTC_DAY}.log"',
            f'nohup env AUTO_FACTORY_SHARED_DIR="$SHARED" AUTO_FACTORY_RELEASE_ID="$REL" PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 "$PY_BIN" "$WORK/scheduler.py" --run-now "$SAFE_ID"{override_flag} > "$MANUAL_LOG" 2>&1 < /dev/null &',
            'BG_PID=$!',
            'sleep 2',
            '[ -s "$TASK_LOG" ] || { [ -s "$LEGACY_TASK_LOG" ] && TASK_LOG="$LEGACY_TASK_LOG"; }',
            'echo "STARTED_PID=$BG_PID"',
            'echo "MANUAL_LOG=$MANUAL_LOG"',
            'echo "TASK_LOG=$TASK_LOG"',
            'if kill -0 "$BG_PID" 2>/dev/null; then echo "PROCESS_STATE=running"; else echo "PROCESS_STATE=exited"; fi',
            'if [ -s "$MANUAL_LOG" ]; then echo "=== MANUAL_LOG_TAIL ==="; tail -n 15 "$MANUAL_LOG"; fi',
            'if [ -s "$TASK_LOG" ]; then echo "=== TASK_LOG_TAIL ==="; tail -n 15 "$TASK_LOG"; fi',
        ])
    else:
        parts.append(
            f'AUTO_FACTORY_SHARED_DIR="$SHARED" AUTO_FACTORY_RELEASE_ID="$REL" PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 "$PY_BIN" "$WORK/scheduler.py" --run-now "$SAFE_ID"{override_flag}'
        )
    return "; ".join(parts)


def run_remote_project(conn: MacConnection, project_id: str, background: bool = True) -> int:
    """在 Mac 端触发执行指定项目，支持默认后台脱钩启动与 --wait 前台实时跟踪。"""
    try:
        cmd = build_remote_run_command(conn.root_dir, project_id, background=background)
    except ValueError as exc:
        print(f"❌ {exc}")
        return 2

    mode_desc = "后台安全运行" if background else "前台实时跟踪"
    print(f"🚀 正在命令 Mac 立即执行项目 `{project_id}` ({mode_desc})...\n")

    if not background:
        try:
            proc = subprocess.run(ssh_base_args(conn, batch_mode=True) + [cmd])
            return proc.returncode
        except KeyboardInterrupt:
            print("\n⚠️ 已中断本地跟踪终端（注意：若远端任务仍在运行，请用 一键看Mac状态.bat 检查状态）。")
            return 130

    try:
        res = run_ssh(conn, cmd, timeout=30)
    except subprocess.TimeoutExpired:
        print("❌ 连接 Mac 启动任务超时！请确认 Mac 未休眠且处于同一局域网。")
        return 1

    stdout_text = res.stdout or ""
    stderr_text = res.stderr or ""
    if res.returncode in (3, 4):
        if stdout_text.strip():
            print(stdout_text.strip())
        if stderr_text.strip():
            print(stderr_text.strip())
        return res.returncode
    if res.returncode != 0:
        print(f"❌ 远程启动失败 (exit={res.returncode}):")
        if stdout_text.strip():
            print(stdout_text.strip())
        if stderr_text.strip():
            print(stderr_text.strip())
        return res.returncode

    meta: dict[str, str] = {}
    tail_lines: list[str] = []
    in_tail = False
    for line in stdout_text.splitlines():
        if line.startswith("=== ") and line.endswith(" ==="):
            in_tail = True
            tail_lines.append(line)
            continue
        if in_tail:
            tail_lines.append(line)
        elif "=" in line:
            k, v = line.split("=", 1)
            meta[k.strip()] = v.strip()

    pid = meta.get("STARTED_PID", "-")
    task_log = meta.get("TASK_LOG", "-")
    manual_log = meta.get("MANUAL_LOG", "-")
    proc_state = meta.get("PROCESS_STATE", "unknown")

    if proc_state == "running":
        print(f"✅ 已在 Mac 后台成功启动项目 `{project_id}`！(PID: {pid})")
        print(f"📄 实时任务日志 : {task_log}")
        print(f"📄 调度器输出   : {manual_log}")
        print("\n💡 现在可以放心关闭本窗口，Mac 会在后台持续运行；随时双击 `一键看Mac状态.bat` 查看最新进度与实时日志。")
    else:
        print(f"ℹ️ Mac 启动命令已执行 (PID: {pid}, 状态: {proc_state})。")
        print(f"📄 实时任务日志 : {task_log}")
        print(f"📄 调度器输出   : {manual_log}")
        print("\n💡 该任务已在短时间内结束，请检查下方输出或双击 `一键看Mac状态.bat` 查看今日运行看板。")

    if tail_lines:
        print("\n--- 启动后首 2 秒日志快照 ---")
        print("\n".join(tail_lines))
    return 0


def restart_remote_daemon(conn: MacConnection) -> int:
    cmd = (
        'PLIST="$HOME/Library/LaunchAgents/com.autofactory.scheduler.plist"; '
        'if [ ! -f "$PLIST" ]; then echo "❌ 未找到 plist: $PLIST"; exit 1; fi; '
        'UID_NUM="$(id -u)"; '
        'launchctl bootout "gui/${UID_NUM}" "$PLIST" 2>/dev/null || launchctl unload "$PLIST" 2>/dev/null || true; '
        'launchctl bootstrap "gui/${UID_NUM}" "$PLIST" 2>/dev/null || launchctl load "$PLIST"; '
        'sleep 1; '
        'launchctl list | grep com.autofactory.scheduler || true'
    )
    print("🔄 正在重启 Mac 端守护进程 com.autofactory.scheduler...\n")
    res = run_ssh(conn, cmd, timeout=20)
    if res.stdout:
        print(res.stdout.rstrip())
    if res.stderr:
        print(res.stderr.rstrip())
    if res.returncode == 0:
        print("\n✅ 守护进程已平滑重启！")
    return res.returncode


def pull_remote_report(conn: MacConnection) -> int:
    root = conn.root_dir
    utc_today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    LOCAL_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    local_file = LOCAL_LOGS_DIR / f"Mac看板_{utc_today}.md"
    cmd = (
        f"{_remote_root_prelude(root)}; "
        f'if [ -f "$ROOT/shared/logs/今日运行看板_{utc_today}.md" ]; then '
        f'cat "$ROOT/shared/logs/今日运行看板_{utc_today}.md"; '
        f'else cat "$ROOT/logs/今日运行看板_{utc_today}.md"; fi'
    )
    res = run_ssh(conn, cmd, timeout=15)
    if res.returncode != 0 or not res.stdout.strip():
        print(f"⚠️ Mac 上暂未找到今日看板 ({utc_today})：{res.stderr.strip()}")
        return 1
    local_file.write_text(res.stdout, encoding="utf-8")
    print(f"✅ 已拉取今日看板到本地: {local_file}\n")
    print(res.stdout.rstrip())
    return 0


def main() -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser(description="远程查看与管理 Mac 24h 调度器状态")
    parser.add_argument("--run", type=str, metavar="PROJECT_ID", help="立即在 Mac 上启动指定项目 ID（默认后台脱钩运行）")
    parser.add_argument("--wait", action="store_true", help="配合 --run 使用，在前台实时等待任务结束")
    parser.add_argument("--restart", action="store_true", help="远程重启 Mac 上的 com.autofactory.scheduler 守护")
    parser.add_argument("--rollback", action="store_true", help="将 Mac 原子回滚到上一个发布版本")
    parser.add_argument("--pull-report", action="store_true", help="拉取 Mac 今日运行看板到本地 logs/ 目录")
    args = parser.parse_args()

    if args.rollback:
        return mac_deploy.main(["rollback"])

    conn = load_mac_connection(MAC_CONN_FILE)
    if args.run:
        return run_remote_project(conn, args.run, background=not args.wait)
    if args.restart:
        return restart_remote_daemon(conn)
    if args.pull_report:
        return pull_remote_report(conn)
    return show_full_status(conn)


if __name__ == "__main__":
    sys.exit(main())
