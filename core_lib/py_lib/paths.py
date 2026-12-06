# -*- coding: utf-8 -*-
"""
标准化项目路径解析器 (lib/paths.py)
============================================================
统一感知 Windows 本地开发与 Mac 24h 持久化运行环境 (AUTO_FACTORY_SHARED_DIR)，
实现「代码/公共素材 (`root`, `assets/`)」与「敏感配置/状态台账 (`config/`, `data/`)」分离。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Optional


class ProjectPaths:
    """单项目标准化路径对象（Py 底座统一入口）。"""

    def __init__(self, project_dir: str | Path, project_id: Optional[str] = None):
        self.root: Path = Path(project_dir).resolve()
        self.project_id: str = (project_id or self.root.name).strip()

        shared_env = os.environ.get("AUTO_FACTORY_SHARED_DIR", "").strip()
        self.shared_dir: Optional[Path] = Path(shared_env).resolve() if shared_env else None
        self.storage_root: Path = (
            (self.shared_dir / "projects" / self.project_id) if self.shared_dir else self.root
        )

        self.defaults_dir: Optional[Path] = self._resolve_defaults_dir()

        # 业务持久目录（Mac 上自动穿透至 shared/projects/<id>/...）
        self.config_dir: Path = self.storage_root / "config"
        self.data_dir: Path = self.storage_root / "data"
        self.daily_dir: Path = self.data_dir / "daily"
        self.invites_dir: Path = self.data_dir / "invites"
        self.sessions_dir: Path = self.data_dir / "sessions"
        self.logs_dir: Path = self.storage_root / "logs"

        # 公共只读素材目录（跟随代码同步）
        self.assets_dir: Path = self.root / "assets"

        # 敏感密钥文件（严禁跨项目继承）
        self.wallets_file: Path = self.config_dir / "wallets.txt"
        self.accounts_file: Path = self.config_dir / "accounts.txt"
        self.sessions_vault_file: Path = self.config_dir / "sessions.json"
        self.invite_file: Path = self.config_dir / "invite.txt"
        self.gas_file: Path = self.config_dir / "gas.txt"
        self.emails_file: Path = self.config_dir / "emails.txt"
        self.skip_file: Path = self.config_dir / "skip.txt"

        # 结构化 JSON 配置文件（支持全局默认 + 项目覆盖两级继承）
        self.proxy_json: Path = self.config_dir / "proxy.json"
        self.solver_json: Path = self.config_dir / "solver.json"
        self.config_json: Path = self.config_dir / "config.json"
        self.social_json: Path = self.config_dir / "social.json"
        self.mail_json: Path = self.config_dir / "mail.json"
        self.x_cookies_file: Path = self.config_dir / "x_cookies.txt"

        # 纯公开状态 CSV（严禁含私钥）
        self.accounts_csv: Path = self.data_dir / "accounts.csv"

    def _resolve_defaults_dir(self) -> Optional[Path]:
        env_dir = os.environ.get("AUTO_FACTORY_DEFAULTS_DIR", "").strip()
        if env_dir:
            return Path(env_dir).resolve()
        if self.shared_dir is not None:
            return self.shared_dir / "defaults"
        for cur in [self.root] + list(self.root.parents)[:4]:
            cand = cur / "config_defaults"
            if cand.is_dir():
                return cand.resolve()
        return None

    @property
    def global_x_cookies_file(self) -> Optional[Path]:
        if self.defaults_dir is None:
            return None
        return self.defaults_dir / "x_cookies.txt"

    @property
    def solver_runtime_file(self) -> Path:
        """多任务共享打码器租约文件位置。"""
        if self.shared_dir is not None:
            return self.shared_dir / "scheduler" / "solver_runtime.json"
        return Path(tempfile.gettempdir()) / "autofactory_solver_runtime.json"

    def ensure_dirs(self) -> None:
        """按需创建标准持久化与素材目录（不强行覆盖已有文件）。"""
        for d in (
            self.config_dir,
            self.data_dir,
            self.daily_dir,
            self.invites_dir,
            self.sessions_dir,
            self.assets_dir,
            self.logs_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
