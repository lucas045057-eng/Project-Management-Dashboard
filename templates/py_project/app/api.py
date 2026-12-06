# -*- coding: utf-8 -*-
"""
接口层 (app/api.py)
============================================================
写新项目时，将抓包还原出的 HTTP 登录、状态查询、签到、领取与邀请提交接口写在这里；
流程编排与并发调度请在 app/workflow.py 中实现。
"""
from __future__ import annotations

from typing import Any, Optional

from lib import UnifiedHttpClient, build_browser_headers


class ProjectAPI:
    """单账号业务接口客户端骨架。"""

    def __init__(
        self,
        *,
        project_cfg: dict[str, Any],
        fingerprint: dict[str, Any],
        proxy_url: Optional[str] = None,
    ):
        self.project_cfg = project_cfg
        proj = project_cfg.get("project") or {}
        req = project_cfg.get("request") or {}

        self.base_url = str(proj.get("base_url") or "https://api.example.com").rstrip("/")
        self.frontend_url = str(proj.get("frontend_url") or "https://app.example.com").rstrip("/")
        self.turnstile_sitekey = str(proj.get("turnstile_sitekey") or "").strip()

        self.headers = build_browser_headers(fingerprint, site_url=self.frontend_url)
        self.client = UnifiedHttpClient(
            engine=str(req.get("engine") or "httpx"),
            proxy_url=proxy_url,
            headers=self.headers,
            timeout=float(req.get("timeout_seconds") or 30),
        )

    def fetch_state(self, wallet_address: str, session_data: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """TODO: 替换为真实的状态查询接口（判断是否已签到/当前积分/邀请码）。"""
        return {
            "wallet": wallet_address,
            "checked_in": False,
            "points": 0,
            "invite_code": "",
        }

    def execute_checkin(
        self,
        wallet_address: str,
        private_key: str,
        *,
        turnstile_token: str = "",
        session_data: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """TODO: 替换为真实的签到/交互接口调用。"""
        return {"ok": True, "points_delta": 0}

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> ProjectAPI:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()
