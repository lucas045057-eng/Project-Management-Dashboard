# -*- coding: utf-8 -*-
"""
任务独立运行时解析与活跃任务部署互斥锁 (runtime_resolver.py)
============================================================
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping


def find_node_binary() -> str:
    """探测系统可用 Node.js 可执行文件（优先 Homebrew、/usr/local、PATH 与 Windows 常见路径）。"""
    for posix_cand in (Path("/opt/homebrew/bin/node"), Path("/usr/local/bin/node")):
        try:
            if posix_cand.exists():
                return str(posix_cand)
        except OSError:
            pass

    w = shutil.which("node")
    if w:
        return w

    try:
        wb_dir = Path.home() / ".workbuddy-ai" / "binaries" / "node" / "versions"
        if wb_dir.exists():
            for sub in sorted(wb_dir.iterdir(), reverse=True):
                cand = sub / "node.exe"
                if cand.exists():
                    return str(cand)
    except OSError:
        pass

    for c in (
        Path("C:/Program Files/nodejs/node.exe"),
        Path("D:/Program Files/nodejs/node.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/nodejs/node.exe",
        Path(os.environ.get("APPDATA", "")) / "nvm/current/node.exe",
    ):
        try:
            if c.exists():
                return str(c)
        except OSError:
            pass
    return "node"


def resolve_task_command(
    factory_dir: Path,
    task: Mapping[str, Any],
    prefer_posix_layout: bool | None = None,
) -> list[str]:
    """
    为任务解析独立的运行时可执行文件与完整参数列表（cwd 将设为项目目录）。
    - Python 项目优先使用 `projects/<id>/.venv/bin/python`（或 Windows `.venv/Scripts/python.exe`）
    - Node 项目优先使用 `projects/<id>/.runtime/bin/node`
    """
    factory_dir = Path(factory_dir)
    task_id = str(task.get("id", "")).strip()
    runner_type = str(task.get("type", "python")).strip().lower()
    entry_rel = str(task.get("entry") or (f"projects/{task_id}/index.js" if runner_type in ("node", "js", "nodejs") else f"projects/{task_id}/main.py"))
    entry_name = Path(entry_rel).name
    proj_dir = (factory_dir / entry_rel).parent

    use_posix = (os.name != "nt") if prefer_posix_layout is None else bool(prefer_posix_layout)

    extra_args_raw = str(task.get("args", "") or "").strip()
    if extra_args_raw:
        parsed_args = shlex.split(extra_args_raw)
    elif runner_type in ("node", "js", "nodejs"):
        parsed_args = ["--once", "--range", "all"]
    else:
        parsed_args = ["--auto", "--range", "all"]

    if runner_type in ("node", "js", "nodejs"):
        candidates = (
            [proj_dir / ".runtime/bin/node", factory_dir / f"projects/{task_id}/.runtime/bin/node"]
            if use_posix
            else [
                proj_dir / ".runtime/bin/node.exe",
                proj_dir / ".runtime/bin/node",
                factory_dir / f"projects/{task_id}/.runtime/bin/node.exe",
            ]
        )
        runtime_bin = next((str(c) for c in candidates if c.exists()), "") or find_node_binary()
        return [runtime_bin, entry_name] + parsed_args

    py_candidates = (
        [proj_dir / ".venv/bin/python", factory_dir / f"projects/{task_id}/.venv/bin/python"]
        if use_posix
        else [
            proj_dir / ".venv/Scripts/python.exe",
            proj_dir / ".venv/bin/python",
            factory_dir / f"projects/{task_id}/.venv/Scripts/python.exe",
        ]
    )
    py_bin = next((str(c) for c in py_candidates if c.exists()), "") or (sys.executable or ("python" if os.name == "nt" else "python3"))
    return [py_bin, entry_name] + parsed_args


MAX_CONCURRENT_TASKS = 5


def _pid_alive(pid: int) -> bool:
    """跨平台检查指定 PID 当前是否存活（Windows 使用 OpenProcess，绝不调用 os.kill）。"""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.GetLastError.restype = wintypes.DWORD

        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return kernel32.GetLastError() == ERROR_ACCESS_DENIED
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return int(exit_code.value) == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)

    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _safe_lock_name(task_id: str) -> str:
    """将项目 ID 转成安全文件名，避免路径穿越。"""
    cleaned = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in str(task_id or "").strip())
    return cleaned or "unknown"


def list_active_tasks(shared_dir: Path, *, cleanup_stale: bool = False) -> list[dict[str, Any]]:
    """
    列出当前全部仍在存活的并发任务（同时兼容新目录 `active_tasks/*.json` 与旧单文件 `active_task.json`）。
    """
    sched_dir = Path(shared_dir) / "scheduler"
    tasks_dir = sched_dir / "active_tasks"
    legacy_marker = sched_dir / "active_task.json"

    found: dict[str, dict[str, Any]] = {}
    candidates: list[Path] = []
    if tasks_dir.is_dir():
        candidates.extend(sorted(tasks_dir.glob("*.json")))
    if legacy_marker.is_file():
        candidates.append(legacy_marker)

    for fp in candidates:
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            if cleanup_stale:
                try:
                    fp.unlink()
                except OSError:
                    pass
            continue
        if not isinstance(data, dict):
            continue
        try:
            pid = int(data.get("pid", 0))
        except (TypeError, ValueError):
            pid = 0
        tid = str(data.get("task_id") or "").strip()
        if pid > 0 and _pid_alive(pid):
            key = tid or f"pid:{pid}"
            if key not in found:
                found[key] = data
        elif cleanup_stale:
            try:
                fp.unlink()
            except OSError:
                pass

    return list(found.values())


def _sync_legacy_active_marker(sched_dir: Path, active_list: list[dict[str, Any]]) -> None:
    """同步维护旧版单文件 `active_task.json`，保证老工具与旧测试向后兼容。"""
    legacy_marker = sched_dir / "active_task.json"
    if active_list:
        tmp = sched_dir / f".active_task.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(active_list[0], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, legacy_marker)
    else:
        try:
            if legacy_marker.exists():
                legacy_marker.unlink()
        except OSError:
            pass


@contextmanager
def active_task(shared_dir: Path, release_id: str, task_id: str) -> Iterator[Path]:
    """
    通过临时文件 + os.replace 原子写入 `<shared_dir>/scheduler/active_tasks/<task_id>.json`
    （并同步维护兼容文件 `active_task.json`），支持最多 5 个不同项目并发运行；
    退出时仅清理本进程写入的锁文件。
    """
    shared_dir = Path(shared_dir)
    sched_dir = shared_dir / "scheduler"
    tasks_dir = sched_dir / "active_tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)

    current_pid = os.getpid()
    tid_str = str(task_id)
    task_marker = tasks_dir / f"{_safe_lock_name(tid_str)}.json"
    tmp = tasks_dir / f".{_safe_lock_name(tid_str)}.{current_pid}.tmp"

    payload = {
        "pid": current_pid,
        "release_id": str(release_id),
        "task_id": tid_str,
        "started_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, task_marker)

    # 同步写入旧版兼容锁文件（确保依赖 active_task.json 的脚本与测试正常识别）
    legacy_marker = sched_dir / "active_task.json"
    legacy_tmp = sched_dir / f".active_task.{current_pid}.tmp"
    legacy_tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(legacy_tmp, legacy_marker)

    try:
        yield task_marker
    finally:
        try:
            if task_marker.exists():
                on_disk = json.loads(task_marker.read_text(encoding="utf-8"))
                if on_disk.get("pid") == current_pid and on_disk.get("task_id") == tid_str:
                    task_marker.unlink()
        except Exception:
            pass
        try:
            # 若仍有其他存活任务则把兼容锁切向其中一个；全部空闲则清理兼容锁
            remaining = [
                t for t in list_active_tasks(shared_dir)
                if not (t.get("pid") == current_pid and t.get("task_id") == tid_str)
            ]
            _sync_legacy_active_marker(sched_dir, remaining)
        except Exception:
            pass
