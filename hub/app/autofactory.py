from __future__ import annotations

import ctypes
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app import config


def _detect_default_factory_root() -> Path:
    """自动探测 Auto-Factory 根目录：优先环境变量 -> hub 同级父目录 -> ~/auto-factory。"""
    env_val = os.environ.get("AUTO_FACTORY_ROOT", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    sibling_root = config.BASE_DIR.parent
    if (sibling_root / "scheduler.py").is_file() or (sibling_root / "projects.yaml").is_file():
        return sibling_root.resolve()
    return (Path.home() / "auto-factory").resolve()


AUTO_FACTORY_ROOT = _detect_default_factory_root()
MONITOR_BASE_URL = os.environ.get("AUTO_FACTORY_MONITOR_URL", "http://127.0.0.1:8766").rstrip("/")

AUTH_HINT_RE = re.compile(
    r"(\[AUTH_EXPIRED\]|登录已过期|登录过期|登录失效|重新登录|cookie.{0,12}(失效|过期|invalid|expired)|"
    r"token.{0,12}(失效|过期|invalid|expired)|session.{0,12}(expired|invalid)|"
    r"\b401\b.{0,24}(unauthoriz|token|auth|login|session)|unauthorized|not logged in|please login)",
    re.IGNORECASE,
)


def _current_dir(root: Path = AUTO_FACTORY_ROOT) -> Path:
    cur = root / "current"
    if cur.exists():
        return cur.resolve()
    return root.resolve()


def _shared_dir(root: Path = AUTO_FACTORY_ROOT) -> Path:
    shared = root / "shared"
    return shared.resolve() if shared.is_dir() else (root / "logs").resolve()


def _logs_dir(root: Path = AUTO_FACTORY_ROOT) -> Path:
    shared = root / "shared"
    if shared.is_dir():
        return (shared / "logs").resolve()
    return (root / "logs").resolve()


def _state_file_path(root: Path = AUTO_FACTORY_ROOT) -> Path:
    shared = root / "shared"
    if shared.is_dir():
        return (shared / "scheduler" / "scheduler_daily_state.json").resolve()
    return (root / "logs" / "scheduler_daily_state.json").resolve()


def _projects_yaml_path(root: Path = AUTO_FACTORY_ROOT) -> Path:
    cur = root / "current" / "projects.yaml"
    if cur.is_file():
        return cur
    return root / "projects.yaml"


def _load_module_from_path(name: str, file_path: Path):
    spec = importlib.util.spec_from_file_location(name, file_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载模块: {file_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_projects_config_mod(root: Path = AUTO_FACTORY_ROOT):
    for cand in (
        _current_dir(root) / "factory_lib" / "projects_config.py",
        root / "factory_lib" / "projects_config.py",
    ):
        if cand.is_file():
            return _load_module_from_path("af_projects_config", cand)
    raise FileNotFoundError(f"未找到 projects_config.py (root={root})")


def _load_mac_monitor_mod(root: Path = AUTO_FACTORY_ROOT):
    for cand in (
        root / "bin" / "mac_monitor.py",
        _current_dir(root) / "mac_monitor.py",
        root / "mac_monitor.py",
    ):
        if cand.is_file():
            return _load_module_from_path("af_mac_monitor", cand)
    raise FileNotFoundError(f"未找到 mac_monitor.py (root={root})")


def _resolve_scheduler_python(root: Path = AUTO_FACTORY_ROOT) -> str:
    cur = _current_dir(root)
    if os.name == "nt":
        for cand in (
            cur / ".scheduler-venv" / "Scripts" / "python.exe",
            cur / ".venv" / "Scripts" / "python.exe",
        ):
            if cand.is_file():
                return str(cand)
        return sys.executable or "python"
    for cand in (
        cur / ".scheduler-venv" / "bin" / "python",
        Path("/opt/homebrew/bin/python3"),
        Path("/Library/Frameworks/Python.framework/Versions/3.13/bin/python3"),
        Path("/usr/local/bin/python3"),
    ):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return sys.executable or "python3"


def _resolve_release_id(root: Path = AUTO_FACTORY_ROOT) -> str:
    cur_link = root / "current"
    if cur_link.is_symlink():
        return Path(os.readlink(cur_link)).name
    return "local"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.GetLastError.restype = wintypes.DWORD
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return kernel32.GetLastError() == 5
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return int(code.value) == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _pid_command(pid: int) -> str:
    if os.name == "nt":
        try:
            out = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine",
                ],
                capture_output=True,
                text=True,
                timeout=3,
            ).stdout.strip()
            return out
        except Exception:
            return ""
    try:
        out = subprocess.run(
            ["ps", "-o", "command=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout.strip()
        return out
    except Exception:
        return ""


def _child_pids(pid: int) -> list[int]:
    if os.name == "nt":
        return []
    try:
        out = subprocess.run(
            ["pgrep", "-P", str(pid)],
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout
        return [int(x) for x in out.split() if x.strip().isdigit()]
    except Exception:
        return []


def _list_active_locks(root: Path = AUTO_FACTORY_ROOT) -> list[dict[str, Any]]:
    sched_dir = _shared_dir(root) / "scheduler"
    cands: list[Path] = []
    if (sched_dir / "active_tasks").is_dir():
        cands.extend(sorted((sched_dir / "active_tasks").glob("*.json")))
    if (sched_dir / "active_task.json").is_file():
        cands.append(sched_dir / "active_task.json")

    active: dict[str, dict[str, Any]] = {}
    for fp in cands:
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        pid = int(data.get("pid") or 0)
        tid = str(data.get("task_id") or "").strip()
        if pid > 0 and _pid_alive(pid):
            item = dict(data)
            item["_lock_file"] = str(fp)
            key = tid or f"pid:{pid}"
            if key not in active:
                active[key] = item
    return list(active.values())


def _scan_auth_warnings(root: Path, task_ids: list[str], utc_date: str) -> dict[str, dict[str, Any]]:
    """Scan last 48KB of each task's daily log for login/cookie/token expiration hints."""
    logs_dir = _logs_dir(root)
    warnings: dict[str, dict[str, Any]] = {}
    for tid in task_ids:
        log_file = logs_dir / "projects" / tid / f"{utc_date}.log"
        if not log_file.is_file():
            continue
        try:
            size = log_file.stat().st_size
            read_bytes = min(size, 48 * 1024)
            with log_file.open("rb") as fh:
                if size > read_bytes:
                    fh.seek(size - read_bytes)
                chunk = fh.read(read_bytes).decode("utf-8", errors="replace")
        except OSError:
            continue

        matched = [ln.strip() for ln in chunk.splitlines() if AUTH_HINT_RE.search(ln)]
        if matched:
            warnings[tid] = {
                "count": len(matched),
                "samples": matched[-3:],
            }
    return warnings


async def get_overview(
    date: str | None = None,
    root: Path = AUTO_FACTORY_ROOT,
) -> dict[str, Any]:
    """Fetch Auto-Factory overview (prefer live 8766 monitor, fallback to local module) + enrich with auth warnings."""
    if not root.is_dir():
        return {"available": False, "error": f"未找到 Auto-Factory 目录: {root}"}

    data: dict[str, Any] | None = None
    if root == AUTO_FACTORY_ROOT:
        try:
            params = {"date": date} if date else {}
            async with httpx.AsyncClient(timeout=4.0) as client:
                resp = await client.get(f"{MONITOR_BASE_URL}/api/overview", params=params)
                if resp.is_success:
                    data = resp.json()
        except Exception:
            data = None

    if data is None:
        mon = _load_mac_monitor_mod(root)
        data = mon.collect_local_overview(root, report_date=date)

    # Enrich with writable control metadata + active locks + auth warnings
    report = data.get("daily_report") or {}
    utc_date = str(report.get("utc_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    cfg_tasks = (data.get("config") or {}).get("tasks") or []
    cfg_by_id = {str(t.get("id")): t for t in cfg_tasks if t.get("id")}
    active_locks = _list_active_locks(root)
    active_by_id = {
        str(a.get("task_id")): {k: v for k, v in a.items() if k != "_lock_file"}
        for a in active_locks
        if a.get("task_id")
    }

    task_ids = [str(p.get("id")) for p in (report.get("projects") or []) if p.get("id")]
    auth_warnings = _scan_auth_warnings(root, task_ids, utc_date)

    enriched_projects: list[dict[str, Any]] = []
    for proj in report.get("projects") or []:
        tid = str(proj.get("id") or "")
        cfg_item = cfg_by_id.get(tid, {})
        item = dict(proj)
        item["type"] = cfg_item.get("type", "python")
        item["entry"] = cfg_item.get("entry", "")
        item["args"] = cfg_item.get("args", "")
        item["timeout_minutes"] = cfg_item.get("timeout_minutes", 60)
        item["retry"] = cfg_item.get("retry", 0)
        item["shanghai_time"] = cfg_item.get("shanghai_time", "")
        item["is_running"] = tid in active_by_id or item.get("status") == "RUNNING"
        item["active_lock"] = active_by_id.get(tid)
        item["auth_warning"] = auth_warnings.get(tid)
        item["today_log_rel"] = f"projects/{tid}/{utc_date}.log"
        enriched_projects.append(item)

    data["available"] = True
    data["readonly"] = False
    data["control_enabled"] = True
    data["active_tasks"] = [{k: v for k, v in a.items() if k != "_lock_file"} for a in active_locks]
    data["auth_warning_count"] = len(auth_warnings)
    if isinstance(data.get("daily_report"), dict):
        data["daily_report"]["projects"] = enriched_projects
    return data


async def read_log_tail(
    rel_path: str,
    lines: int = 150,
    level: str = "all",
    query: str = "",
    root: Path = AUTO_FACTORY_ROOT,
) -> dict[str, Any]:
    """Strictly read logs inside shared/logs only (reusing mac_monitor path guard)."""
    auth_only = level == "auth"
    effective_level = "all" if auth_only else level

    mon = _load_mac_monitor_mod(root)
    result = mon.read_local_log_tail(
        root,
        rel_path,
        lines=500 if auth_only else lines,
        level=effective_level,
        query=query,
    )
    if auth_only and result.get("content"):
        matched = [ln for ln in result["content"].splitlines() if AUTH_HINT_RE.search(ln)]
        result["content"] = "\n".join(matched[-lines:])
        result["level"] = "auth"
    return result


def run_task_now(
    task_id: str,
    override_args: str = "",
    root: Path = AUTO_FACTORY_ROOT,
) -> dict[str, Any]:
    """Trigger `scheduler.py --run-now <task_id>` respecting Auto-Factory concurrency & lock rules."""
    tid = task_id.strip()
    if not tid or "/" in tid or "\\" in tid or ".." in tid:
        raise ValueError("无效的项目 ID")

    cur_dir = _current_dir(root)
    sched_py = cur_dir / "scheduler.py"
    if not sched_py.is_file():
        raise FileNotFoundError(f"未找到调度器脚本: {sched_py}")

    pc = _load_projects_config_mod(root)
    cfg = pc.load_projects_config(_projects_yaml_path(root))
    task_map = {str(t.get("id")): t for t in cfg.get("tasks", [])}
    if tid not in task_map:
        raise ValueError(f"未在 projects.yaml 中找到项目: {tid}")

    active = _list_active_locks(root)
    for item in active:
        if str(item.get("task_id")) == tid:
            return {
                "ok": False,
                "already_running": True,
                "message": f"项目 `{tid}` 正在运行中 (PID {item.get('pid')})，已阻止重复启动。",
            }
    if len(active) >= 5:
        running = ", ".join(str(x.get("task_id")) for x in active)
        return {
            "ok": False,
            "message": f"并发任务已达上限 ({len(active)}/5: {running})，请等任一任务完成或停止后再试。",
        }

    py_bin = _resolve_scheduler_python(root)
    cmd = [py_bin, str(sched_py), "--run-now", tid]
    clean_override = (override_args or "").strip()
    if clean_override:
        cmd.extend(["--override-args", clean_override])

    env = os.environ.copy()
    env["PATH"] = config.build_runtime_path()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if (root / "shared").is_dir():
        env["AUTO_FACTORY_SHARED_DIR"] = str((root / "shared").resolve())
    else:
        env.pop("AUTO_FACTORY_SHARED_DIR", None)
    env["AUTO_FACTORY_RELEASE_ID"] = _resolve_release_id(root)

    # Ensure SSL_CERT_FILE is set cleanly for macOS Python 3.13
    if not env.get("SSL_CERT_FILE") or not Path(env["SSL_CERT_FILE"]).is_file():
        try:
            ca_cand = subprocess.run(
                [py_bin, "-c", "import certifi; print(certifi.where())"],
                capture_output=True,
                text=True,
                timeout=3,
            ).stdout.strip()
            if ca_cand and Path(ca_cand).is_file():
                env["SSL_CERT_FILE"] = ca_cand
                env.setdefault("REQUESTS_CA_BUNDLE", ca_cand)
        except Exception:
            pass

    control_log = _logs_dir(root) / "mobile_control.log"
    control_log.parent.mkdir(parents=True, exist_ok=True)
    log_fh = control_log.open("ab")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    log_fh.write(
        f"\n[{stamp}] [MOBILE_RUN] task={tid} override={clean_override!r}\n".encode("utf-8")
    )
    log_fh.flush()

    popen_kwargs: dict[str, Any] = {
        "cwd": str(cur_dir),
        "env": env,
        "stdout": log_fh,
        "stderr": subprocess.STDOUT,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **popen_kwargs)
    log_fh.close()
    return {
        "ok": True,
        "task_id": tid,
        "pid": proc.pid,
        "override_args": clean_override,
        "message": f"已触发运行 `{tid}` (PID {proc.pid})"
        + (f"，临时参数：{clean_override}" if clean_override else ""),
    }


def stop_running_task(
    task_id: str,
    force: bool = False,
    root: Path = AUTO_FACTORY_ROOT,
) -> dict[str, Any]:
    """Safely stop a running Auto-Factory task by verifying its lock PID & killing its child tree."""
    tid = task_id.strip()
    active = _list_active_locks(root)
    target = next((a for a in active if str(a.get("task_id")) == tid), None)
    if not target:
        return {"ok": False, "stopped": False, "message": f"项目 `{tid}` 当前未在运行。"}

    pid = int(target.get("pid") or 0)
    cmd_line = _pid_command(pid)
    # Guard against PID reuse: must be an auto-factory / scheduler / project process
    safe_markers = ("auto-factory", "scheduler.py", tid, "main.py", "index.js")
    if cmd_line and not any(m in cmd_line for m in safe_markers):
        return {
            "ok": False,
            "stopped": False,
            "message": f"安全校验拒绝终止 PID {pid}（进程命令不匹配 Auto-Factory）。",
        }

    killed_pids: list[int] = []
    if os.name == "nt":
        tk_cmd = ["taskkill", "/PID", str(pid), "/T"]
        if force:
            tk_cmd.append("/F")
        subprocess.run(tk_cmd, capture_output=True, timeout=5)
        killed_pids.append(pid)
    else:
        sig = signal.SIGKILL if force else signal.SIGTERM
        # Kill child worker processes first, then the scheduler wrapper process
        for cpid in _child_pids(pid):
            try:
                os.kill(cpid, sig)
                killed_pids.append(cpid)
            except OSError:
                pass

        try:
            os.kill(pid, sig)
            killed_pids.append(pid)
        except OSError:
            pass

    # Wait briefly to verify exit
    deadline = time.monotonic() + (2.0 if force else 4.0)
    while time.monotonic() < deadline and _pid_alive(pid):
        time.sleep(0.25)

    still_alive = _pid_alive(pid)
    if not still_alive:
        lock_file = Path(str(target.get("_lock_file") or ""))
        if lock_file.is_file():
            try:
                lock_file.unlink()
            except OSError:
                pass
        _mark_state_stopped(root, tid, force=force)

    return {
        "ok": not still_alive,
        "stopped": not still_alive,
        "still_alive": still_alive,
        "killed_pids": killed_pids,
        "message": (
            f"已{'强制终止' if force else '安全停止'}项目 `{tid}`"
            if not still_alive
            else f"已发送停止信号给 `{tid}` (PID {pid})，进程仍在收尾中；如卡死可再点「强制终止」。"
        ),
    }


def _mark_state_stopped(root: Path, task_id: str, force: bool = False) -> None:
    state_file = _state_file_path(root)
    if not state_file.is_file():
        return
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
        runs = state.get("runs")
        if isinstance(runs, dict) and isinstance(runs.get(task_id), dict):
            now_str = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
            runs[task_id]["status"] = "STOPPED"
            runs[task_id]["error"] = "手机端手动强制终止" if force else "手机端手动停止"
            runs[task_id]["utc_time"] = now_str
            hist = runs[task_id].get("launch_history")
            if isinstance(hist, list) and hist:
                hist[-1]["status"] = "STOPPED"
                hist[-1]["finished_utc"] = now_str
            tmp = state_file.parent / f".{state_file.name}.{os.getpid()}.tmp"
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, state_file)
    except Exception:
        pass


def update_task_config(
    task_id: str,
    updates: dict[str, Any],
    root: Path = AUTO_FACTORY_ROOT,
) -> dict[str, Any]:
    """Atomically update a task inside current/projects.yaml (preserving webhook_url & validating schema)."""
    tid = task_id.strip()
    yaml_path = _projects_yaml_path(root)
    cur_dir = _current_dir(root)
    pc = _load_projects_config_mod(root)
    cfg = pc.load_projects_config(yaml_path)

    found = None
    for t in cfg.get("tasks", []):
        if str(t.get("id")) == tid:
            found = t
            break
    if found is None:
        raise ValueError(f"项目不存在: {tid}")

    allowed = {"name", "enabled", "archived", "utc_time", "args", "timeout_minutes", "retry"}
    for k, v in updates.items():
        if k not in allowed or v is None:
            continue
        if k == "archived":
            found["archived"] = bool(v)
            if found["archived"]:
                found["enabled"] = False
        elif k == "enabled":
            found["enabled"] = bool(v)
            if found["enabled"]:
                found["archived"] = False
        elif k in {"timeout_minutes", "retry"}:
            found[k] = int(v)
        else:
            found[k] = str(v).strip()

    pc.save_projects_config(yaml_path, cfg, factory_dir=cur_dir)

    sanitized = dict(found)
    sanitized["shanghai_time"] = pc.utc_to_shanghai_hm(sanitized["utc_time"])
    return {
        "ok": True,
        "task": sanitized,
        "message": f"已保存 `{tid}` 配置，调度器将在 20 秒内自动热生效。",
    }


def reset_today_run_state(task_id: str, root: Path = AUTO_FACTORY_ROOT) -> dict[str, Any]:
    """Remove today's run marker from scheduler_daily_state.json so the scheduler can re-run it if needed."""
    tid = task_id.strip()
    state_file = _state_file_path(root)
    if not state_file.is_file():
        return {"ok": True, "message": "今日尚无运行状态文件"}
    state = json.loads(state_file.read_text(encoding="utf-8"))
    runs = state.get("runs")
    if isinstance(runs, dict) and tid in runs:
        runs.pop(tid, None)
        tmp = state_file.parent / f".{state_file.name}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, state_file)
        return {"ok": True, "message": f"已清除 `{tid}` 今日运行标记"}
    return {"ok": True, "message": f"`{tid}` 今日尚未记录运行"}


def restart_scheduler_daemon() -> dict[str, Any]:
    """Restart macOS LaunchAgent com.autofactory.scheduler cleanly."""
    if sys.platform != "darwin":
        return {"ok": False, "message": "仅支持在 macOS 上重启 LaunchAgent"}
    uid = os.getuid()
    res = subprocess.run(
        ["launchctl", "kickstart", "-k", f"gui/{uid}/com.autofactory.scheduler"],
        capture_output=True,
        text=True,
        timeout=5,
    )
    if res.returncode != 0:
        return {"ok": False, "message": f"重启失败：{res.stderr.strip() or res.stdout.strip()}"}
    return {"ok": True, "message": "已重启 com.autofactory.scheduler 守护进程"}
