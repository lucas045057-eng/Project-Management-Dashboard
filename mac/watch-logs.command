#!/usr/bin/env bash
# ============================================================
# Auto-Factory Mac 桌面实时日志监控窗口 (.command 双击直接运行)
# ============================================================
export LANG=en_US.UTF-8
export LC_ALL=en_US.UTF-8

ROOT="$HOME/auto-factory"
LOGS_DIR="$ROOT/shared/logs"
LOCK_FILE="$ROOT/shared/scheduler/active_task.json"
UTC_DAY="$(date -u '+%Y-%m-%d')"

DRY_RUN=0
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
    esac
done

PY_BIN="/Library/Frameworks/Python.framework/Versions/3.13/bin/python3"
[ -x "$PY_BIN" ] || PY_BIN="/opt/homebrew/bin/python3"
[ -x "$PY_BIN" ] || PY_BIN="/usr/local/bin/python3"
[ -x "$PY_BIN" ] || PY_BIN="$(command -v python3 2>/dev/null || true)"

mkdir -p "$LOGS_DIR"

PROBE_RESULT="$("$PY_BIN" - "$LOCK_FILE" "$LOGS_DIR" "$UTC_DAY" <<'PYEOF'
import json, os, sys
from pathlib import Path

lock_file = Path(sys.argv[1])
logs_dir = Path(sys.argv[2])
utc_day = sys.argv[3]

state = "IDLE"
task_id = ""
pid_str = ""

if lock_file.exists():
    try:
        data = json.loads(lock_file.read_text(encoding="utf-8"))
        pid = int(data.get("pid", 0))
        tid = str(data.get("task_id", "")).strip()
        if pid > 0 and tid:
            try:
                os.kill(pid, 0)
                alive = True
            except PermissionError:
                alive = True
            except OSError:
                alive = False
            if alive:
                state = "RUNNING"
                task_id = tid
                pid_str = str(pid)
    except Exception:
        pass

target = None
if state == "RUNNING":
    cands = [
        logs_dir / "projects" / task_id / f"{utc_day}.log",
        logs_dir / f"task_{task_id}_{utc_day}.log",
    ]
    for c in cands:
        if c.is_file():
            target = c
            break
    if target is None:
        pool = []
        pdir = logs_dir / "projects" / task_id
        if pdir.is_dir():
            pool.extend(pdir.glob("*.log"))
        pool.extend(logs_dir.glob(f"task_{task_id}_*.log"))
        pool = [p for p in pool if p.is_file()]
        if pool:
            pool.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            target = pool[0]
        else:
            target = logs_dir / "mac_daemon.out.log"
else:
    pool = [p for p in logs_dir.glob("task_*.log") if p.is_file()]
    proj_logs_root = logs_dir / "projects"
    if proj_logs_root.is_dir():
        pool.extend(p for p in proj_logs_root.glob("*/*.log") if p.is_file())
    if pool:
        pool.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        target = pool[0]
    else:
        target = logs_dir / "mac_daemon.out.log"

print(f"{state}	{task_id}	{pid_str}	{target}")
PYEOF
)"

IFS=$'	' read -r RUN_STATE TASK_ID TASK_PID TARGET_LOG <<< "$PROBE_RESULT"

echo "=================================================================="
echo " 📋 Auto-Factory Mac 实时任务日志监控"
echo "=================================================================="
if [ "$RUN_STATE" = "RUNNING" ]; then
    echo " 🟢 当前运行中任务 : $TASK_ID (PID: $TASK_PID)"
else
    echo " ⚪ 当前运行状态   : 空闲（展示最近一次任务日志或守护输出）"
fi
echo " 📄 监控日志文件   : $TARGET_LOG"
echo " 💡 提示: 本窗口仅查看实时日志，随时按 Ctrl+C 或关闭窗口都不会中断后台任务！"
echo "=================================================================="
echo ""

if [ "$DRY_RUN" = "1" ]; then
    exit 0
fi

exec tail -n 50 -F "$TARGET_LOG"
