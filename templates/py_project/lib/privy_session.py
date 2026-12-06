# -*- coding: utf-8 -*-
"""
Privy / OAuth 会话轮换仓库与 JWT 工具 (lib/privy_session.py)
============================================================
为采用 Privy（Google/X OAuth + refresh_token 续期）或类似轮换令牌认证的项目提供
统一、线程安全的持久化底座：
1. 未过期 JWT 缓存复用（提前 margin_seconds 刷新），减少重复登录与打码；
2. 每次续期轮换返回的最新 refresh_token 原子回写至 config/sessions.json
   （位于四道防泄露门禁内，绝不落盘到 data/accounts.csv）；
3. 为每个账号持久化稳定的 privy-ca-id 设备标识。
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


def _utc_iso_ms() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def decode_jwt_payload(token: str) -> dict[str, Any]:
    """无验签解析 JWT payload（仅用于读取 exp/iat/sub 等元数据）。"""
    raw = str(token or "").strip()
    parts = raw.split(".")
    if len(parts) < 2:
        return {}
    try:
        pad = "=" * (-len(parts[1]) % 4)
        decoded = base64.urlsafe_b64decode(parts[1] + pad)
        data = json.loads(decoded.decode("utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def is_jwt_fresh(token: str, margin_seconds: int = 180) -> bool:
    """判断 JWT 是否仍在有效期内（默认提前 180 秒视为临期需刷新）。"""
    payload = decode_jwt_payload(token)
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)):
        return False
    return float(exp) > (time.time() + max(0, int(margin_seconds)))


def clean_refresh_token(raw: str) -> str:
    """清理从浏览器 Cookie / LocalStorage 复制过来的 refresh_token 前缀与引号。"""
    val = str(raw or "").strip().strip('"').strip("'")
    if ";" in val:
        val = val.split(";", 1)[0].strip()
    for prefix in (
        "privy-refresh-token=",
        "privy:refresh_token=",
        "privy_refresh_token=",
        "refresh_token=",
        "privy:",
    ):
        if val.lower().startswith(prefix):
            val = val[len(prefix):].strip()
            break
    return val.strip('"').strip("'")


class PrivySessionVault:
    """
    线程安全的 Privy / OAuth 敏感会话仓库（默认落盘至 config/sessions.json）。

    采用 `.tmp + os.replace` 原子写盘，多线程并发续期不会损坏文件。
    """

    def __init__(self, vault_path: str | Path):
        self.vault_path = Path(vault_path)
        self._lock = threading.RLock()
        self._data: dict[str, dict[str, Any]] = {}
        self._load()

    def _read_disk_dict(self) -> dict[str, dict[str, Any]]:
        if not self.vault_path.is_file():
            return {}
        try:
            raw = json.loads(self.vault_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _load(self) -> None:
        with self._lock:
            self._data = self._read_disk_dict()

    def _save(self, changed_key: Optional[str] = None) -> None:
        with self._lock:
            self.vault_path.parent.mkdir(parents=True, exist_ok=True)
            # 写盘前合并磁盘最新内容，避免多进程并发只覆盖自己未改动的账号记录
            disk = self._read_disk_dict()
            if changed_key is not None and changed_key in self._data:
                disk[changed_key] = self._data[changed_key]
                self._data = disk
            else:
                disk.update(self._data)
                self._data = disk
            tmp = self.vault_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.vault_path)

    def get(self, account_id: str) -> dict[str, Any]:
        """读取指定账号的会话记录副本（不存在则返回空字典）。"""
        key = str(account_id or "").strip().lower()
        with self._lock:
            return dict(self._data.get(key) or {})

    def get_or_create_ca_id(self, account_id: str) -> str:
        """获取或生成账号专属的持久化 privy-ca-id。"""
        key = str(account_id or "").strip().lower()
        with self._lock:
            rec = self._data.get(key)
            if isinstance(rec, dict) and rec.get("ca_id"):
                return str(rec["ca_id"])
            ca_id = str(uuid.uuid4())
            self._data.setdefault(key, {})["ca_id"] = ca_id
            self._save(changed_key=key)
            return ca_id

    def update(
        self,
        account_id: str,
        *,
        refresh_token: Optional[str] = None,
        access_token: Optional[str] = None,
        identity_token: Optional[str] = None,
        user_id: Optional[str] = None,
        ca_id: Optional[str] = None,
        extra: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """更新并原子持久化最新轮换的 token 集合。"""
        key = str(account_id or "").strip().lower()
        with self._lock:
            rec = dict(self._data.get(key) or {})
            if refresh_token:
                rec["refresh_token"] = str(refresh_token).strip()
            if access_token:
                rec["access_token"] = str(access_token).strip()
                payload = decode_jwt_payload(access_token)
                if payload.get("exp"):
                    rec["access_exp"] = int(payload["exp"])
            if identity_token:
                rec["identity_token"] = str(identity_token).strip()
            if user_id:
                rec["user_id"] = str(user_id).strip()
            if ca_id:
                rec["ca_id"] = str(ca_id).strip()
            elif not rec.get("ca_id"):
                rec["ca_id"] = str(uuid.uuid4())
            if isinstance(extra, dict):
                for ek, ev in extra.items():
                    if ev is not None:
                        rec[str(ek)] = ev
            rec["updated_at"] = _utc_iso_ms()
            self._data[key] = rec
            self._save(changed_key=key)
            return dict(rec)
