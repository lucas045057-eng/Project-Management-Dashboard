"""Seed one sample demo project if database is currently empty."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import database


def main() -> None:
    database.init_db()
    existing = database.list_projects(include_archived=True)
    if existing:
        print(f"数据库已有 {len(existing)} 个项目，跳过示例初始化。")
        return

    database.create_project(
        {
            "name": "示例：接口巡检与登录过期演练",
            "description": "演示纯接口脚本如何上报登录过期（退出码41），以及如何通过手机面板更新 Cookie 或扫码恢复。熟悉后可直接删除。",
            "category": "示例",
            "mode": "manual",
            "cron_expr": "0 9 * * *",
            "enabled": True,
            "workdir": "demo_api_checker",
            "command": "uv run main.py",
            "timeout_seconds": 120,
            "auth_expired_exit_code": 41,
            "secrets": {"COOKIE": "EXPIRED"},
            "relogin_command": "uv run relogin.py",
            "qr_image_path": "login_qr.svg",
        }
    )
    print("✅ 已创建演示项目：示例：接口巡检与登录过期演练")


if __name__ == "__main__":
    main()
