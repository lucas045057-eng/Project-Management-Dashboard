#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
首次绑定 Windows 与 Mac 免密登录并执行初次原子部署 (0_首次配对Mac.py)
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

FACTORY_DIR = Path(__file__).resolve().parent
MAC_CONN_FILE = FACTORY_DIR / "mac_connection.json"

if str(FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR))

from factory_lib.mac_connection import (  # noqa: E402
    ensure_ed25519_key,
    load_mac_connection,
    ssh_base_args,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="首次配对 Windows 与 Mac 免密登录")
    parser.add_argument("--dry-run", action="store_true", help="仅打印将要执行的配对步骤，不连接网络")
    args = parser.parse_args(argv)

    if not MAC_CONN_FILE.is_file():
        print("=" * 64)
        print(" ⚠️ 尚未检测到 mac_connection.json！")
        print("=" * 64)
        print(" 请先将根目录的 mac_connection.example.json 复制为 mac_connection.json，")
        print(" 并填入你的 Mac 局域网 IP (mac_host) 与 Mac 用户名 (mac_user)。")
        print(" 详细步骤请参考：DEPLOY_GUIDE.md")
        return 1

    conn = load_mac_connection(MAC_CONN_FILE)
    target = f"{conn.user}@{conn.host}"
    ssh_dir = Path.home() / ".ssh"

    print("=" * 64)
    print(f" 🍎 首次配对 Windows 与 Mac ({target}:{conn.port} -> {conn.root_dir})")
    print("=" * 64)

    if args.dry_run:
        print(f"[DRY-RUN] 1. 检查或生成本地 Ed25519 密钥对: {ssh_dir / 'id_ed25519'}")
        print(f"[DRY-RUN] 2. 通过 SSH 仅安装公钥到 {target}:~/.ssh/authorized_keys")
        print(f"[DRY-RUN] 3. 免密预检命令: {' '.join(ssh_base_args(conn, batch_mode=True) + ['true'])}")
        print("[DRY-RUN] 4. 触发首次部署: python 4_同步到Mac.py")
        return 0

    key_path = ensure_ed25519_key(ssh_dir)
    pub_key_path = key_path.with_suffix(".pub")
    pub_key = pub_key_path.read_text(encoding="utf-8").strip()

    print("\n👉 稍后如果提示 `Password:`，请直接输入你旁边 Mac 电脑的【开机锁屏密码】")
    print("   （注意：输入密码时屏幕上不会显示星号，盲打输完直接按回车即可！）\n")

    remote_cmd = (
        f"mkdir -p ~/.ssh && chmod 700 ~/.ssh && "
        f"printf '%s\\n' '{pub_key}' >> ~/.ssh/authorized_keys && "
        f"sort -u ~/.ssh/authorized_keys -o ~/.ssh/authorized_keys && "
        f"chmod 600 ~/.ssh/authorized_keys && "
        f"echo '✅ Mac 端免密证书写入成功！'"
    )

    ret = subprocess.run(ssh_base_args(conn, batch_mode=False) + [remote_cmd]).returncode
    if ret != 0:
        print("\n❌ 配对未成功，请检查输入的 Mac 锁屏密码是否正确。")
        return ret

    # 免密连通性预检
    check = subprocess.run(ssh_base_args(conn, batch_mode=True) + ["true"])
    if check.returncode != 0:
        print("\n❌ 免密登录验证失败。")
        return check.returncode

    print("\n" + "=" * 64)
    print(" ⚡ 免密通道已验证通过！正在将 Auto-Factory 首次原子部署到你的 Mac...")
    print("=" * 64)
    return subprocess.run([sys.executable, str(FACTORY_DIR / "4_同步到Mac.py")]).returncode


if __name__ == "__main__":
    sys.exit(main())
