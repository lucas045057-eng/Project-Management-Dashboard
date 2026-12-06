# -*- coding: utf-8 -*-
"""
本地打码兼容封装层 (lib/captcha.py)
============================================================
保持与旧模板 `CaptchaSolver` 完全兼容，内部已委托给 `lib/solver.py` 的 `SolverManager`
（按需拉起 + 空闲自动关闭 + 多任务共享租约 + 云端兜底）。
"""
from __future__ import annotations

from typing import Optional

from .solver import (
    CFSharedClearanceManager,
    SolverManager,
    extract_turnstile_token as _extract_turnstile_token,
)


class CaptchaSolver(SolverManager):
    """兼容旧签名的打码包装器，同时具备按需拉起与超时自停能力。"""

    def ensure_local_solver_running(self, search_from: Optional[str] = None, wait_seconds: int = 90) -> bool:
        if search_from:
            from pathlib import Path
            self.search_root = Path(search_from).resolve()
        return self.ensure_local_running(wait_seconds=wait_seconds)


__all__ = [
    "CaptchaSolver",
    "CFSharedClearanceManager",
    "SolverManager",
    "_extract_turnstile_token",
]
