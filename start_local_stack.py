#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Auto-Factory 单机一键启动器 (Windows / macOS / Linux 通用)
============================================================
适合只有一台 Windows 或一台 Mac 电脑的用户，一条命令同时启动：
  1. 24h UTC 自动化定时调度器 (scheduler.py)
  2. 本地只读监控与每日台账服务 (mac_monitor.py :8766)
  3. 跨平台 Web / 手机中控台 (hub :8765)

常用参数：
  python start_local_stack.py               # 同时启动三件套并打开浏览器
  python start_local_stack.py --no-browser  # 后台/无头启动，不自动弹浏览器
  python start_local_stack.py --check       # 仅检查环境依赖，不启动服务
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

FACTORY_DIR = Path(__file__).resolve().parent
HUB_DIR = FACTORY_DIR / "hub"


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def _resolve_hub_python() -> str:
    cands = (
        [HUB_DIR / ".venv" / "Scripts" / "python.exe"]
        if os.name == "nt"
        else [HUB_DIR / ".venv" / "bin" / "python"]
    )
    for c in cands:
        if c.is_file():
            return str(c)
    return sys.executable


def _has_module(py_bin: str, mod: str) -> bool:
    res = subprocess.run(
        [py_bin, "-c", f"import {mod}"],
        capture_output=True,
        timeout=5,
    )
    return res.returncode == 0


def _terminate_proc(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=5)
        else:
            proc.terminate()
            proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser(description="Auto-Factory 单机三件套一键启动器")
    parser.add_argument("--host", default="127.0.0.1", help="中控监听地址（默认 127.0.0.1）")
    parser.add_argument("--hub-port", type=int, default=8765, help="手机/Web 中控端口（默认 8765）")
    parser.add_argument("--monitor-port", type=int, default=8766, help="只读监控端口（默认 8766）")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    parser.add_argument("--check", action="store_true", help="仅检查 Python 与依赖是否就绪")
    args = parser.parse_args(argv)

    root_py = sys.executable
    hub_py = _resolve_hub_python()

    missing_root = [m for m in ("yaml", "httpx") if not _has_module(root_py, m)]
    missing_hub = [m for m in ("fastapi", "uvicorn", "apscheduler") if not _has_module(hub_py, m)]

    print("=" * 68)
    print("  🚀 Auto-Factory 跨平台单机中控与 24h 调度启动台")
    print(f"  工作目录 : {FACTORY_DIR}")
    print(f"  工厂解释器: {root_py}")
    print(f"  中控解释器: {hub_py}")
    print("=" * 68)

    if missing_root:
        print(f"❌ 缺少工厂核心依赖: {', '.join(missing_root)}")
        print("   请执行: pip install -r requirements.txt")
        return 1
    if missing_hub:
        print(f"⚠️ 缺少手机中控 (hub) 依赖: {', '.join(missing_hub)}")
        print("   请执行: pip install -r hub/requirements.txt")
        if args.check:
            return 1

    if args.check:
        print("✅ 全部核心与中控依赖均已就绪！")
        return 0

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["AUTO_FACTORY_ROOT"] = str(FACTORY_DIR)
    env["AUTO_FACTORY_MONITOR_URL"] = f"http://127.0.0.1:{args.monitor_port}"
    env["HUB_HOST"] = args.host
    env["HUB_PORT"] = str(args.hub_port)

    procs: list[tuple[str, subprocess.Popen[bytes]]] = []
    try:
        print("[1/3] 启动 24h UTC 自动化定时调度器 (scheduler.py)...")
        procs.append(
            (
                "scheduler",
                subprocess.Popen([root_py, str(FACTORY_DIR / "scheduler.py")], cwd=str(FACTORY_DIR), env=env),
            )
        )

        print(f"[2/3] 启动只读监控与台账接口 (http://127.0.0.1:{args.monitor_port})...")
        procs.append(
            (
                "monitor",
                subprocess.Popen(
                    [
                        root_py,
                        str(FACTORY_DIR / "mac_monitor.py"),
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(args.monitor_port),
                        "--root",
                        str(FACTORY_DIR),
                    ],
                    cwd=str(FACTORY_DIR),
                    env=env,
                ),
            )
        )

        if not missing_hub:
            print(f"[3/3] 启动跨平台 Web / 手机中控台 (http://{args.host}:{args.hub_port})...")
            procs.append(
                (
                    "hub",
                    subprocess.Popen(
                        [hub_py, "-m", "uvicorn", "app.main:app", "--host", args.host, "--port", str(args.hub_port)],
                        cwd=str(HUB_DIR),
                        env=env,
                    ),
                )
            )
        else:
            print(f"[3/3] 未安装 hub 依赖，回退启动零依赖本地面板 (http://{args.host}:{args.hub_port})...")
            procs.append(
                (
                    "panel",
                    subprocess.Popen(
                        [root_py, str(FACTORY_DIR / "panel_server.py"), "--host", args.host, "--port", str(args.hub_port), "--no-browser"],
                        cwd=str(FACTORY_DIR),
                        env=env,
                    ),
                )
            )

        time.sleep(2.0)
        url = f"http://{args.host}:{args.hub_port}"
        print(f"\n✅ 全部服务已启动！访问地址：{url}")
        print("   按 Ctrl+C 可一键安全关闭所有后台服务。\n")
        if not args.no_browser:
            webbrowser.open(url)

        while True:
            for name, p in procs:
                rc = p.poll()
                if rc is not None:
                    print(f"⚠️ 子服务 [{name}] 已退出 (退出码 {rc})，正在收尾关闭其余服务...")
                    return rc
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\n⏹️ 收到停止信号，正在安全关闭全部服务...")
        return 0
    finally:
        for _, p in reversed(procs):
            _terminate_proc(p)


if __name__ == "__main__":
    sys.exit(main())
