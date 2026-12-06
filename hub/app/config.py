from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("HUB_DATA_DIR", str(BASE_DIR / "data"))).resolve()
LOGS_DIR = DATA_DIR / "logs"
DB_PATH = DATA_DIR / "hub.db"
PROJECTS_DIR = Path(
    os.environ.get("HUB_PROJECTS_DIR", str(BASE_DIR / "projects"))
).resolve()

HOST = os.environ.get("HUB_HOST", "127.0.0.1")
PORT = int(os.environ.get("HUB_PORT", "8765"))

DEFAULT_AUTH_EXPIRED_EXIT_CODE = 41
DEFAULT_AUTH_EXPIRED_PATTERN = (
    r"\[AUTH_EXPIRED\]|登录已过期|登录过期|cookie已失效|cookie过期|token已过期|token失效"
)


def ensure_directories() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(DATA_DIR, 0o700)
    except OSError:
        pass
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)


def local_now() -> datetime:
    return datetime.now().astimezone()


def local_now_iso() -> str:
    return local_now().isoformat(timespec="seconds")


def local_today_str() -> str:
    return local_now().strftime("%Y-%m-%d")


def build_runtime_path() -> str:
    """Ensure ~/.local/bin and Homebrew/Python paths are available across macOS, Linux, and Windows."""
    home = Path.home()
    if os.name == "nt":
        extra = [
            str(home / ".local" / "bin"),
        ]
        current = os.environ.get("PATH", "")
    else:
        extra = [
            str(home / ".local" / "bin"),
            "/opt/homebrew/bin",
            "/opt/homebrew/sbin",
            "/usr/local/bin",
            "/Library/Frameworks/Python.framework/Versions/Current/bin",
        ]
        current = os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
    parts = [p for p in extra if p] + [p for p in current.split(os.pathsep) if p]
    seen: set[str] = set()
    ordered: list[str] = []
    for p in parts:
        if p and p not in seen:
            seen.add(p)
            ordered.append(p)
    return os.pathsep.join(ordered)


def resolve_project_path(raw_path: str) -> Path:
    """Resolve a workdir relative to PROJECTS_DIR unless absolute or ~-prefixed."""
    expanded = os.path.expanduser(raw_path.strip())
    path = Path(expanded)
    if path.is_absolute():
        return path.resolve()
    return (PROJECTS_DIR / path).resolve()


def resolve_safe_subpath(workdir: Path, rel_path: str) -> Path:
    """Resolve a file path strictly inside workdir to prevent path traversal."""
    cleaned = rel_path.strip()
    if not cleaned:
        raise ValueError("文件路径不能为空")
    target = (workdir / cleaned).resolve()
    workdir_resolved = workdir.resolve()
    if target != workdir_resolved and workdir_resolved not in target.parents:
        raise ValueError(f"路径必须位于项目目录内: {rel_path}")
    return target
