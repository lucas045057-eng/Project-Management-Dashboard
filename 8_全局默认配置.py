#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工具 8：全局默认配置管理与 Mac 安全同步 (8_全局默认配置.py)
============================================================
功能：
1. init     : 在 config_defaults/ 初始化本机全局默认配置（永不覆盖已有文件、永不进 Git）；
2. status   : 脱敏检查各配置文件是否就绪（不打印密码、API Key、Cookie 明文）；
3. sync-mac : 将非占位符全局配置安全加密上传至 Mac ~/auto-factory/shared/defaults/ (chmod 600)。
严格白名单：绝不同步或全局继承 wallets.txt / invite.txt / gas.txt / emails.txt。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

FACTORY_DIR = Path(__file__).resolve().parent
DEFAULTS_DIR = FACTORY_DIR / "config_defaults"
EXAMPLES_DIR = FACTORY_DIR / "config_defaults_example"
CONN_PATH = FACTORY_DIR / "mac_connection.json"

SYNC_ALLOWLIST = (
    "proxy.json",
    "solver.json",
    "config.json",
    "social.json",
    "mail.json",
    "x_cookies.txt",
)

if str(FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR))
if str(FACTORY_DIR / "core_lib") not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR / "core_lib"))

from factory_lib.mac_connection import load_mac_connection, ssh_base_args  # noqa: E402
from py_lib.config_loader import is_placeholder_value  # noqa: E402


def _mask_secret(val: Any) -> str:
    s = str(val or "").strip()
    if is_placeholder_value(s):
        return "<未填/占位>"
    return f"<已设置:{len(s)}字符>"


def _detect_local_paths() -> tuple[str, str]:
    """在本地运行时按常见位置温和探测本地打码与多开目录（不写入源码）。"""
    win_solver = ""
    chrome_root = ""
    desktop = Path.home() / "Desktop"
    for p in desktop.glob("*/cf*/*scraper*"):
        if p.is_dir():
            win_solver = str(p)
            break
    drive_d = Path("D:/")
    if drive_d.is_dir():
        for p in drive_d.iterdir():
            if p.is_dir() and (p / "1").is_dir() and (p / "2").is_dir():
                if (p / "1" / "Local State").is_file() or (p / "1" / "Default").is_dir():
                    chrome_root = str(p)
                    break
    return win_solver, chrome_root


def init_defaults(interactive: bool = True) -> Path:
    DEFAULTS_DIR.mkdir(parents=True, exist_ok=True)
    win_solver, chrome_root = _detect_local_paths()

    mapping = {
        "proxy.example.json": "proxy.json",
        "solver.example.json": "solver.json",
        "config.example.json": "config.json",
        "social.example.json": "social.json",
        "mail.example.json": "mail.json",
        "x_cookies.example.txt": "x_cookies.txt",
    }

    created: list[str] = []
    skipped: list[str] = []
    for ex_name, real_name in mapping.items():
        dst = DEFAULTS_DIR / real_name
        if dst.exists():
            skipped.append(real_name)
            continue
        src = EXAMPLES_DIR / ex_name
        if not src.is_file():
            continue
        content = src.read_text(encoding="utf-8")
        if real_name == "solver.json" and win_solver:
            try:
                data = json.loads(content)
                data.setdefault("local", {})["windows_dir"] = win_solver
                content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
            except Exception:
                pass
        elif real_name == "social.json" and chrome_root:
            try:
                data = json.loads(content)
                data.setdefault("chrome_profiles", {})["windows_root"] = chrome_root
                content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
            except Exception:
                pass
        dst.write_text(content, encoding="utf-8")
        created.append(real_name)

    print(f"📁 全局默认配置目录: {DEFAULTS_DIR}")
    if created:
        print(f"  ✅ 新生成: {', '.join(created)}")
    if skipped:
        print(f"  ⏭️ 已存在（保留未覆盖）: {', '.join(skipped)}")

    if interactive:
        print("\n👉 提示：你可以直接编辑 config_defaults/ 中的 proxy.json、solver.json、mail.json、social.json。")
        print("   编辑好后运行 `python 8_全局默认配置.py sync-mac` 即可加密同步至 Mac。")
    return DEFAULTS_DIR


def show_status() -> int:
    print("=" * 64)
    print(" 📋 Auto-Factory 全局默认配置状态（脱敏查看）")
    print("=" * 64)
    print(f" 目录: {DEFAULTS_DIR} (存在={DEFAULTS_DIR.is_dir()})")
    for fname in SYNC_ALLOWLIST:
        fp = DEFAULTS_DIR / fname
        if not fp.is_file():
            print(f"  ❌ {fname:15s} : 未创建")
            continue
        if fname.endswith(".json"):
            try:
                d = json.loads(fp.read_text(encoding="utf-8-sig"))
            except Exception as exc:
                print(f"  ⚠️ {fname:15s} : JSON 解析失败 ({exc})")
                continue
            if fname == "proxy.json":
                dyn = d.get("dynamic") or {}
                print(
                    f"  ✅ {fname:15s} : mode={d.get('mode')} | "
                    f"dynamic.host={_mask_secret(dyn.get('host'))} | "
                    f"dynamic.password={_mask_secret(dyn.get('password'))}"
                )
            elif fname == "solver.json":
                loc = d.get("local") or {}
                onl = d.get("online") or {}
                print(
                    f"  ✅ {fname:15s} : on_demand={loc.get('on_demand')} | "
                    f"idle={loc.get('idle_shutdown_seconds')}s | "
                    f"win_dir={_mask_secret(loc.get('windows_dir'))} | "
                    f"2cap={_mask_secret((onl.get('twocaptcha') or {}).get('api_key'))}"
                )
            elif fname == "mail.json":
                b = d.get("bujidian") or {}
                print(
                    f"  ✅ {fname:15s} : enabled={d.get('enabled')} | "
                    f"web_auth={_mask_secret(b.get('web_auth'))}"
                )
            elif fname == "social.json":
                cp = d.get("chrome_profiles") or {}
                print(
                    f"  ✅ {fname:15s} : windows_root={_mask_secret(cp.get('windows_root'))} | "
                    f"base_port={cp.get('base_cdp_port')}"
                )
            else:
                print(f"  ✅ {fname:15s} : 已就绪 ({fp.stat().st_size} B)")
        else:
            lines = [
                ln.strip()
                for ln in fp.read_text(encoding="utf-8-sig", errors="replace").splitlines()
                if ln.strip() and not ln.strip().startswith("#") and "在此填入" not in ln
            ]
            print(f"  ✅ {fname:15s} : 有效条目 {len(lines)} 条")
    return 0


def sync_to_mac(conn_path: Path = CONN_PATH, defaults_dir: Path = DEFAULTS_DIR) -> int:
    if not defaults_dir.is_dir():
        print(f"❌ 全局默认目录不存在，请先运行 init: {defaults_dir}")
        return 1
    conn = load_mac_connection(conn_path)
    base_cmd = ssh_base_args(conn, batch_mode=True)
    root = conn.root_dir

    # 确保 Mac shared/defaults 目录为 700 权限
    mk_res = subprocess.run(
        base_cmd + [f"mkdir -p {root}/shared/defaults && chmod 700 {root}/shared/defaults"],
        capture_output=True,
        timeout=15,
    )
    if mk_res.returncode != 0:
        print(f"❌ 远端创建 defaults 目录失败: {mk_res.stderr.decode('utf-8', 'replace')}")
        return mk_res.returncode or 1

    uploaded = 0
    for fname in SYNC_ALLOWLIST:
        fp = defaults_dir / fname
        if not fp.is_file():
            continue
        payload = fp.read_bytes().replace(b"\r\n", b"\n")
        expected = hashlib.sha256(payload).hexdigest()
        remote_cmd = (
            "set -euo pipefail; umask 077; "
            f"tmp={root}/shared/defaults/.{fname}.tmp.$$; "
            "cat > \"$tmp\"; chmod 600 \"$tmp\"; "
            f"mv -f \"$tmp\" {root}/shared/defaults/{fname}; "
            f"shasum -a 256 {root}/shared/defaults/{fname} | awk '{{print $1}}'"
        )
        res = subprocess.run(base_cmd + [remote_cmd], input=payload, capture_output=True, timeout=20)
        if res.returncode != 0:
            print(f"❌ 上传 {fname} 失败: {res.stderr.decode('utf-8', 'replace')}")
            return res.returncode or 1
        remote_sha = res.stdout.decode("utf-8", "replace").strip().splitlines()[-1].strip()
        if remote_sha != expected:
            print(f"❌ 上传 {fname} 校验失败 (SHA-256 不一致)")
            return 2
        uploaded += 1
        print(f"  ✅ 已加密同步 {fname} -> Mac {root}/shared/defaults/{fname} (chmod 600)")

    if uploaded == 0:
        print("⚠️ config_defaults/ 中暂无可同步的白名单配置文件。")
    else:
        print(f"\n🎉 共安全同步 {uploaded} 份全局默认配置到 Mac（未触碰任何钱包私钥或运行中任务）。")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="Auto-Factory 全局默认配置管理与 Mac 安全同步")
    sub = parser.add_subparsers(dest="command")
    p_init = sub.add_parser("init", help="初始化 config_defaults/ 全局默认文件")
    p_init.add_argument("--non-interactive", action="store_true")
    sub.add_parser("status", help="脱敏查看全局默认配置状态")
    p_sync = sub.add_parser("sync-mac", help="加密同步非钱包全局配置至 Mac shared/defaults/")
    p_sync.add_argument("--connection", type=Path, default=CONN_PATH)

    args = parser.parse_args(argv)
    if args.command == "status":
        return show_status()
    if args.command == "sync-mac":
        return sync_to_mac(conn_path=args.connection)
    if args.command == "init":
        init_defaults(interactive=not args.non_interactive)
        return show_status()

    # 无子命令：交互式菜单
    init_defaults(interactive=True)
    show_status()
    ans = input("\n是否立即将全局默认配置加密同步到 Mac？(y/N): ").strip().lower()
    if ans in ("y", "yes"):
        return sync_to_mac()
    return 0


if __name__ == "__main__":
    sys.exit(main())
