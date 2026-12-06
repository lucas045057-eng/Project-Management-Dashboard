# -*- coding: utf-8 -*-
"""
Mac SSH 连接配置校验、参数数组构造与 Ed25519 密钥管理
============================================================
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Optional

_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")
_USER_RE = re.compile(r"^[a-z_][a-z0-9_.-]{0,63}$")
_ROOT_DIR_RE = re.compile(r"^~/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")


@dataclass(frozen=True)
class MacConnection:
    host: str
    user: str
    port: int
    root_dir: str
    sync_secret_files: bool = False
    secret_allowlist: tuple[str, ...] = ()


def _normalize_allowlist(raw_list: Any) -> tuple[str, ...]:
    if not raw_list:
        return ()
    if not isinstance(raw_list, (list, tuple)):
        raise ValueError("secret_allowlist 必须是路径列表")
    cleaned: list[str] = []
    for item in raw_list:
        norm = str(item or "").strip().replace("\\", "/")
        if not norm or norm.startswith("/") or ":" in norm:
            raise ValueError(f"secret_allowlist 包含非法绝对路径: {item!r}")
        p = PurePosixPath(norm)
        if p.is_absolute() or ".." in p.parts or "." in p.parts:
            raise ValueError(f"secret_allowlist 包含路径穿越片段: {item!r}")
        cleaned.append(p.as_posix())
    return tuple(dict.fromkeys(cleaned))


def load_mac_connection(path: Path) -> MacConnection:
    """加载并严格校验 mac_connection.json（兼容旧键名 mac_repo_dir）。"""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"未找到 Mac 连接配置文件: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("mac_connection.json 根节点必须是 JSON 对象")

    host = str(data.get("mac_host") or data.get("host") or "").strip()
    user = str(data.get("mac_user") or data.get("user") or "").strip()
    raw_port = data.get("mac_port", data.get("port", 22))
    root_dir = str(data.get("root_dir") or data.get("mac_repo_dir") or "~/auto-factory").strip()
    sync_secrets = bool(data.get("sync_secret_files", False))
    allowlist = _normalize_allowlist(data.get("secret_allowlist", ()))

    if not host or not _HOST_RE.fullmatch(host):
        raise ValueError(f"非法 Mac 主机名或 IP (host): {host!r}")
    if not user or not _USER_RE.fullmatch(user):
        raise ValueError(f"非法 Mac 用户名 (user): {user!r}")
    if isinstance(raw_port, bool) or not isinstance(raw_port, int) or not (1 <= raw_port <= 65535):
        raise ValueError(f"非法 SSH 端口号 (port): {raw_port!r}")
    if not _ROOT_DIR_RE.fullmatch(root_dir) or ".." in PurePosixPath(root_dir).parts:
        raise ValueError(f"非法远程 root_dir '{root_dir}'，仅允许形如 ~/auto-factory 的安全路径且禁止空格与 shell 元字符")

    return MacConnection(
        host=host,
        user=user,
        port=raw_port,
        root_dir=root_dir,
        sync_secret_files=sync_secrets,
        secret_allowlist=allowlist,
    )


def ssh_base_args(conn: MacConnection, batch_mode: bool = True) -> list[str]:
    """返回不含 shell 拼接的 SSH 命令参数数组。"""
    args = [
        "ssh",
        "-p",
        str(conn.port),
        "-o",
        "ConnectTimeout=10",
        "-o",
        "StrictHostKeyChecking=accept-new",
    ]
    if batch_mode:
        args.extend(["-o", "BatchMode=yes"])
    args.append(f"{conn.user}@{conn.host}")
    return args


def ensure_ed25519_key(ssh_dir: Path, runner: Optional[Callable[..., Any]] = None) -> Path:
    """确保 Ed25519 密钥对存在；仅在缺失时调用 ssh-keygen。"""
    ssh_dir = Path(ssh_dir)
    ssh_dir.mkdir(parents=True, exist_ok=True)
    key_path = ssh_dir / "id_ed25519"
    pub_path = ssh_dir / "id_ed25519.pub"
    if key_path.exists() and pub_path.exists():
        return key_path

    exec_fn = runner or subprocess.run
    cmd = ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key_path)]
    res = exec_fn(cmd, check=True)
    if getattr(res, "returncode", 0) != 0:
        raise RuntimeError("生成 Ed25519 SSH 密钥失败")
    return key_path
