#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工具 4：Windows 开发机 -> Mac 24h 原子部署兼容入口 (4_同步到Mac.py)
============================================================
内部委托给 `mac_deploy.py`，支持不可变发布、SHA-256 校验、活跃任务保护与失败自动回滚。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

FACTORY_DIR = Path(__file__).resolve().parent
if str(FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR))

import mac_deploy  # noqa: E402


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="原子部署更新到 Mac（支持按项目单选/多选同步）")
    parser.add_argument("--dry-run", action="store_true", help="仅预演打包清单，不连接网络")
    parser.add_argument("--sync-secrets", action="store_true", help="按 allowlist 同步授权账号/配置到 Mac shared/")
    parser.add_argument("--wait-seconds", type=int, default=30, help="若 Mac 有运行中任务等待秒数")
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        help="仅同步指定项目（逗号分隔或多次传入，如 --only DOW 或 --only DOW,vibe_testnet）",
    )
    parser.add_argument("--select", action="store_true", help="交互式选择要同步的项目")
    args = parser.parse_args(argv)

    sub = ["dry-run"] if args.dry_run else ["deploy", "--wait-seconds", str(args.wait_seconds)]
    if args.sync_secrets:
        sub.append("--sync-secrets")
    for item in args.only:
        sub.extend(["--only", item])
    if args.select:
        sub.append("--select")
    return mac_deploy.main(sub)


if __name__ == "__main__":
    sys.exit(main())
