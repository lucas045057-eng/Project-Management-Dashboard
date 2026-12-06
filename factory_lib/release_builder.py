# -*- coding: utf-8 -*-
"""
Mac 不可变私有发布包与 SHA-256 清单构建器 (release_builder.py)
============================================================
构建结构：
  <output_dir>/<release_id>/
    ├── stage/           # 纯净代码发布内容（可选含 _secrets/）
    ├── release.tar.gz   # 确定性 POSIX 顺序压缩包
    └── manifest.json    # schema_version, release_id, created_utc, files, projects, secrets
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import tarfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Sequence

from .projects_config import load_projects_config, validate_projects_config

CONTROL_FILES = (
    "scheduler.py",
    "projects.yaml",
    "mac_setup.sh",
    "README.md",
    "PROJECT_STATUS.md",
    "requirements.txt",
)

STAGE_DIRS = (
    "factory_lib",
    "mac",
    "core_lib",
    "templates",
    "projects",
)

EXCLUDE_DIR_NAMES = {
    ".git",
    "logs",
    "_logs_archive",
    "dist_群发包",
    "__pycache__",
    ".venv",
    "venv",
    ".runtime",
    "runtime",
    ".pytest_cache",
    "node_modules",
    "_fx",
    "_dev",
    "sessions_qms",
    "qms_fingerprints_data",
    "account_logs",
    "account_states",
    "vault_整合遗产库",
    "_secrets",
    "incoming",
    "releases",
    "shared",
    "deploy.lock",
    "config_defaults",
    "sessions",
    "daily",
    "invites",
}

EXCLUDE_SECRET_FILES = {
    "wallets.txt",
    "invite.txt",
    "gas.txt",
    "gas_cold.txt",
    "emails.txt",
    "x_cookies.txt",
    "skip.txt",
    "privatekeys.txt",
    "keys.txt",
    "mnemonic.txt",
    "seed.txt",
    ".env",
    "代理.json",
    "代理.txt",
    "动态代理.txt",
    "proxy.txt",
    "proxies.txt",
    "proxy.json",
    "solver.json",
    "mail.json",
    "social.json",
    "credentials.txt",
    "token.txt",
    "cookies.txt",
    "discord_tokens.txt",
    "oauth_state.json",
    "mcp_secrets.json",
}

EXCLUDE_SUFFIXES = (
    ".har",
    ".pcap",
    ".pyc",
    ".pyo",
    ".log",
    ".bak",
    ".tmp",
    ".db",
    ".db-shm",
    ".db-wal",
    ".sqlite",
    ".xlsx",
    ".zip",
    ".afpkg",
    ".tar.gz",
    ".key",
    ".pem",
)


@dataclass(frozen=True)
class BuiltRelease:
    release_id: str
    root: Path
    manifest_path: Path
    archive_path: Path


def _is_excluded_rel(rel_posix: str) -> bool:
    parts = PurePosixPath(rel_posix).parts
    if any(p in EXCLUDE_DIR_NAMES or p.lower() in EXCLUDE_DIR_NAMES for p in parts[:-1]):
        return True
    name_lower = parts[-1].lower()
    if name_lower in EXCLUDE_SECRET_FILES:
        return True
    if any(name_lower.endswith(suf) for suf in EXCLUDE_SUFFIXES):
        return True
    if ".bak-" in name_lower or name_lower.startswith("~$"):
        return True
    if name_lower.endswith(".csv"):
        if not any(k in name_lower for k in (".示例.csv", ".example.csv", "_template.csv", "答案库.csv")):
            return True
    if "config" in [p.lower() for p in parts[:-1]]:
        if not any(k in name_lower for k in ("example", "示例", "_template")):
            return True
    if "data" in [p.lower() for p in parts[:-1]]:
        if "example" not in name_lower and "示例" not in name_lower:
            return True
    return False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _assert_safe_source_file(src_file: Path, factory_root: Path) -> None:
    if src_file.is_symlink():
        raise ValueError(f"拒绝打包符号链接文件: {src_file}")
    resolved = src_file.resolve()
    try:
        resolved.relative_to(factory_root)
    except ValueError as exc:
        raise ValueError(f"文件路径越界，拒绝打包: {src_file}") from exc


def list_available_projects(factory_dir: Path) -> list[str]:
    """列出 projects/ 目录下所有可用于发布的真实项目目录名（按名称排序）。"""
    projects_root = Path(factory_dir).resolve() / "projects"
    if not projects_root.is_dir():
        return []
    names: list[str] = []
    for item in sorted(projects_root.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_dir() or item.is_symlink():
            continue
        if item.name in EXCLUDE_DIR_NAMES or item.name.startswith("."):
            continue
        names.append(item.name)
    return names


def normalize_only_projects(factory_dir: Path, only_projects: Sequence[str] = ()) -> list[str]:
    """规范化并校验 --only 项目名列表，返回去重保序的有效项目目录名。"""
    raw_items: list[str] = []
    for entry in only_projects or ():
        for part in str(entry).replace("，", ",").split(","):
            name = part.strip()
            if name:
                raw_items.append(name)
    if not raw_items:
        return []

    available = list_available_projects(factory_dir)
    avail_map = {n.lower(): n for n in available}
    selected: list[str] = []
    seen: set[str] = set()
    missing: list[str] = []
    for item in raw_items:
        if item.lower() in avail_map:
            canonical = avail_map[item.lower()]
            if canonical not in seen:
                seen.add(canonical)
                selected.append(canonical)
        else:
            missing.append(item)
    if missing:
        raise ValueError(
            f"指定的项目不存在于 projects/ 目录: {', '.join(missing)}（可选: {', '.join(available) or '无'}）"
        )
    return selected


def _collect_code_files(factory_dir: Path, only_projects: Sequence[str] | None = None) -> list[tuple[str, Path]]:
    factory_root = factory_dir.resolve()
    selected_set = set(only_projects) if only_projects is not None else None
    collected: list[tuple[str, Path]] = []

    for fname in CONTROL_FILES:
        cand = factory_dir / fname
        if cand.exists() and cand.is_file():
            _assert_safe_source_file(cand, factory_root)
            collected.append((fname, cand))

    for dname in STAGE_DIRS:
        base_dir = factory_dir / dname
        if not base_dir.exists():
            continue
        if base_dir.is_symlink():
            raise ValueError(f"拒绝打包符号链接目录: {base_dir}")
        for cur_root, dirs, files in os.walk(base_dir):
            cur_path = Path(cur_root)
            safe_dirs: list[str] = []
            for d in sorted(dirs):
                if d in EXCLUDE_DIR_NAMES or d.lower() in EXCLUDE_DIR_NAMES:
                    continue
                if dname == "projects" and cur_path == base_dir and selected_set is not None:
                    if d not in selected_set:
                        continue
                d_path = cur_path / d
                if d_path.is_symlink():
                    raise ValueError(f"拒绝打包符号链接目录: {d_path}")
                safe_dirs.append(d)
            dirs[:] = safe_dirs

            for f in sorted(files):
                fpath = cur_path / f
                rel_posix = fpath.relative_to(factory_dir).as_posix()
                if _is_excluded_rel(rel_posix):
                    continue
                _assert_safe_source_file(fpath, factory_root)
                collected.append((rel_posix, fpath))

    collected.sort(key=lambda item: item[0])
    return collected


def compute_local_code_fingerprints(
    factory_dir: Path,
    *,
    only_projects: Sequence[str] | None = None,
) -> dict[str, str]:
    """
    计算本地工作区所有纳入 Mac 发布的源码文件 SHA-256 指纹映射 `{rel_posix: sha256}`。
    与 `build_private_release()` 使用完全一致的白名单与排除规则（不碰私钥/data/logs/_dev）。
    - `only_projects=None`：扫描全部 `projects/` 目录；
    - `only_projects=[...]`：仅扫描指定项目目录（传空列表 `[]` 则不扫描任何项目，仅扫基础控制层）。
    """
    factory_root = Path(factory_dir).resolve()
    filter_list: list[str] | None = None
    if only_projects is not None:
        avail = {n.lower(): n for n in list_available_projects(factory_root)}
        filter_list = []
        for item in only_projects:
            key = str(item or "").strip().lower()
            if key in avail and avail[key] not in filter_list:
                filter_list.append(avail[key])
    items = _collect_code_files(factory_root, only_projects=filter_list)
    return {rel_posix: _sha256_file(src_path) for rel_posix, src_path in items}


def diff_code_fingerprints(
    local_map: dict[str, str],
    remote_map: dict[str, str] | None,
    *,
    registered_projects: Sequence[str] | None = None,
    preserved_project_files: dict[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """
    比对本地与 Mac 当前生效版本的「核心运行代码」指纹，彻底过滤非运行期噪音：
    - 忽略：文档 (`*.md` / `docs/`)、离线测试 (`test/` / `tests/` / `run_tests.py` / `*.test.js`)、
      桌面启动脚本 (`启动_Win.bat` / `启动_Mac.command`)、元信息 (`.autofactory_project`)、
      依赖锁与系统产物 (`package-lock.json` / `.DS_Store`)、Mac 软链 (`config/` / `data/`)，
      以及仅在 Windows 本地运行的 `core_lib/`、`templates/`、`factory_lib/{release_builder,mac_control}.py`。
    - 项目内分级：
      * `new` / `modified`：核心业务代码（入口/`app/`/`tools/`/`ui/`/`assets/`/依赖声明/项目自声明保留文件）有变动 → 进入 `changed_projects` 强提醒；
      * `base_only`：仅通用底座目录 (`core/`/`lib/`/`utils/`) 微调且业务代码 0 改动 → 进入 `base_only_projects`，不打扰顶部提醒；
      * `synced`：完全一致。
    """
    if remote_map is None:
        return {
            "available": False,
            "in_sync": False,
            "changed_projects": [],
            "base_only_projects": [],
            "projects": {},
            "core": {"changed": False, "changed_count": 0, "sample_files": []},
            "error": "Mac 尚未初始化或无法读取当前版本代码指纹",
        }

    # 1) 非 Mac 运行期文件与构建副产物，一律不计入同步差异
    ignored_exact_names = {
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        ".ds_store",
        "thumbs.db",
        ".autofactory_project",
        "启动_win.bat",
        "启动_mac.command",
        "run_tests.py",
        "mac_setup.sh",
    }
    ignored_proj_dirs = {
        "config",
        "data",
        "runtime",
        ".runtime",
        "cache",
        "tmp",
        "temp",
        "screenshots",
        "browser",
        "test",
        "tests",
        "__tests__",
        "docs",
    }
    # 根目录仅 Windows 本地开发/打包/控制面板使用的路径，Mac 7x24 运行不依赖它们
    win_only_root_dirs = {"core_lib", "templates"}
    win_only_root_files = {
        "projects.yaml",
        "requirements.txt",
        "factory_lib/release_builder.py",
        "factory_lib/mac_control.py",
    }

    def _is_non_runtime_file(rel_posix: str, is_project: bool, sub_parts: tuple[str, ...]) -> bool:
        fname = sub_parts[-1].lower()
        if fname in ignored_exact_names:
            return True
        if fname.endswith((".md", ".test.js", ".spec.js", ".test.mjs", ".test.cjs")):
            return True
        if fname.startswith("test_") and fname.endswith(".py"):
            return True
        if fname.endswith("_test.py"):
            return True
        if is_project:
            if any(p.lower() in ignored_proj_dirs for p in sub_parts[:-1]):
                return True
        else:
            if rel_posix in win_only_root_files:
                return True
            if len(sub_parts) >= 2 and sub_parts[0].lower() in win_only_root_dirs:
                return True
        return False

    def _split_by_scope(fmap: dict[str, str]) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
        proj_files: dict[str, dict[str, str]] = {}
        core_files: dict[str, str] = {}
        for rel, digest in fmap.items():
            parts = PurePosixPath(rel).parts
            if not parts:
                continue
            if len(parts) >= 3 and parts[0] == "projects":
                pid = parts[1]
                sub_parts = parts[2:]
                if _is_non_runtime_file(rel, True, sub_parts):
                    continue
                sub_rel = "/".join(sub_parts)
                proj_files.setdefault(pid, {})[sub_rel] = digest
            else:
                if _is_non_runtime_file(rel, False, parts):
                    continue
                core_files[rel] = digest
        return proj_files, core_files

    loc_projs, loc_core = _split_by_scope(local_map)
    rem_projs, rem_core = _split_by_scope(remote_map)

    preserved_map: dict[str, set[str]] = {}
    for pid_k, items_v in (preserved_project_files or {}).items():
        preserved_map[str(pid_k).strip()] = {
            str(x).replace("\\", "/").strip("/") for x in (items_v or ()) if str(x).strip()
        }

    base_dirs = {"core", "lib", "utils"}

    def _is_base_only_path(pid: str, sub_rel: str) -> bool:
        if sub_rel in preserved_map.get(pid, set()):
            return False
        parts = PurePosixPath(sub_rel).parts
        return len(parts) >= 2 and parts[0].lower() in base_dirs

    if registered_projects is not None:
        all_pids = sorted({str(p).strip() for p in registered_projects if str(p).strip()})
    else:
        all_pids = sorted(loc_projs.keys())
    projects_report: dict[str, dict[str, Any]] = {}
    changed_projects: list[str] = []
    base_only_projects: list[str] = []

    for pid in all_pids:
        lf = loc_projs.get(pid, {})
        rf = rem_projs.get(pid, {})
        if not lf and not rf:
            projects_report[pid] = {
                "status": "synced",
                "changed_count": 0,
                "sample_files": [],
                "base_changed_count": 0,
                "base_sample_files": [],
                "local_files": 0,
                "remote_files": 0,
            }
            continue
        if lf and not rf:
            changed_files = sorted(lf.keys())
            changed_projects.append(pid)
            projects_report[pid] = {
                "status": "new",
                "changed_count": len(changed_files),
                "sample_files": changed_files[:6],
                "base_changed_count": 0,
                "base_sample_files": [],
                "local_files": len(lf),
                "remote_files": 0,
            }
            continue

        core_diffs: list[str] = []
        base_diffs: list[str] = []
        for sub_rel in sorted(set(lf.keys()) | set(rf.keys())):
            if lf.get(sub_rel) != rf.get(sub_rel):
                if _is_base_only_path(pid, sub_rel):
                    base_diffs.append(sub_rel)
                else:
                    core_diffs.append(sub_rel)

        if core_diffs:
            changed_projects.append(pid)
            projects_report[pid] = {
                "status": "modified",
                "changed_count": len(core_diffs),
                "sample_files": core_diffs[:6],
                "base_changed_count": len(base_diffs),
                "base_sample_files": base_diffs[:6],
                "local_files": len(lf),
                "remote_files": len(rf),
            }
        elif base_diffs:
            base_only_projects.append(pid)
            projects_report[pid] = {
                "status": "base_only",
                "changed_count": 0,
                "sample_files": [],
                "base_changed_count": len(base_diffs),
                "base_sample_files": base_diffs[:6],
                "local_files": len(lf),
                "remote_files": len(rf),
            }
        else:
            projects_report[pid] = {
                "status": "synced",
                "changed_count": 0,
                "sample_files": [],
                "base_changed_count": 0,
                "base_sample_files": [],
                "local_files": len(lf),
                "remote_files": len(rf),
            }

    core_diffs_root = [
        rel for rel in sorted(set(loc_core.keys()) | set(rem_core.keys()))
        if loc_core.get(rel) != rem_core.get(rel)
    ]
    core_report = {
        "changed": bool(core_diffs_root),
        "changed_count": len(core_diffs_root),
        "sample_files": core_diffs_root[:6],
    }

    return {
        "available": True,
        "in_sync": (len(changed_projects) == 0 and not core_report["changed"]),
        "changed_projects": changed_projects,
        "base_only_projects": base_only_projects,
        "projects": projects_report,
        "core": core_report,
    }


def discover_project_secret_files(factory_dir: Path, only_projects: Sequence[str] = ()) -> list[str]:
    """
    自动扫描 projects/<proj>/config/ 下的真实配置文件（打包为单个 .tar.gz 极速传输，免去 SMB 逐个复制小文件）。
    """
    factory_root = Path(factory_dir).resolve()
    projects_root = factory_root / "projects"
    if not projects_root.is_dir():
        return []
    target_names = normalize_only_projects(factory_root, only_projects) if only_projects else list_available_projects(factory_root)
    discovered: list[str] = []
    for proj_name in target_names:
        cfg_dir = projects_root / proj_name / "config"
        if not cfg_dir.is_dir() or cfg_dir.is_symlink():
            continue
        for cur_root, dirs, files in os.walk(cfg_dir):
            dirs[:] = [d for d in sorted(dirs) if d not in EXCLUDE_DIR_NAMES and not (Path(cur_root) / d).is_symlink()]
            for f in sorted(files):
                fpath = Path(cur_root) / f
                if fpath.is_symlink():
                    continue
                name_lower = f.lower()
                if any(name_lower.endswith(suf) for suf in EXCLUDE_SUFFIXES):
                    continue
                if any(k in name_lower for k in ("example", "示例", "_template")):
                    continue
                discovered.append(fpath.relative_to(factory_root).as_posix())
    return discovered


def build_private_release(
    factory_dir: Path,
    output_dir: Path,
    include_secrets: bool = False,
    secret_allowlist: Sequence[str] = (),
    release_id: str | None = None,
    only_projects: Sequence[str] = (),
) -> BuiltRelease:
    """
    构建不可变私有发布包：
    - 校验 projects.yaml；
    - 支持全量构建（默认）或按 only_projects 仅打包指定项目；
    - 仅收集白名单源码与模板，严格剔除一切运行时垃圾和未显式授权的敏感文件；
    - 生成确定性 release.tar.gz 与包含全量 SHA-256 校验值的 manifest.json。
    """
    factory_dir = Path(factory_dir).resolve()
    output_dir = Path(output_dir).resolve()

    cfg = load_projects_config(factory_dir / "projects.yaml")
    errors = validate_projects_config(cfg, factory_dir)
    if errors:
        raise ValueError("发布中止，projects.yaml 校验失败: " + "; ".join(errors))

    selected_projects = normalize_only_projects(factory_dir, only_projects)
    deploy_mode = "partial" if selected_projects else "full"

    rid = release_id or datetime.now(timezone.utc).strftime("rel-%Y%m%d-%H%M%S")
    rel_root = output_dir / rid
    if rel_root.exists():
        shutil.rmtree(rel_root)
    rel_root.mkdir(parents=True, exist_ok=True)
    stage_root = rel_root / "stage"
    stage_root.mkdir(parents=True, exist_ok=True)

    code_items = _collect_code_files(
        factory_dir,
        only_projects=selected_projects if selected_projects else None,
    )
    file_entries: list[dict[str, Any]] = []
    archive_items: list[tuple[str, Path]] = []

    for rel_posix, src_path in code_items:
        dst_path = stage_root / Path(*PurePosixPath(rel_posix).parts)
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dst_path)
        file_entries.append({
            "path": rel_posix,
            "size": dst_path.stat().st_size,
            "sha256": _sha256_file(dst_path),
        })
        archive_items.append((rel_posix, dst_path))

    included_secrets: list[dict[str, Any]] = []
    if include_secrets and secret_allowlist:
        selected_set = set(selected_projects)
        for raw_rel in sorted({str(x).strip().replace("\\", "/") for x in secret_allowlist if str(x).strip()}):
            posix = PurePosixPath(raw_rel)
            if posix.is_absolute() or ".." in posix.parts or ":" in raw_rel:
                raise ValueError(f"secret_allowlist 含非法路径: {raw_rel}")
            # 部分项目同步时，仅同步本次选中项目的敏感文件，绝不误传未选中项目的配置/私钥
            if selected_set and len(posix.parts) >= 2 and posix.parts[0] == "projects":
                if posix.parts[1] not in selected_set:
                    continue
            src_secret = factory_dir / Path(*posix.parts)
            if not src_secret.exists() or not src_secret.is_file():
                # 缺失的敏感文件绝不生成远端删除指令
                continue
            _assert_safe_source_file(src_secret, factory_dir)
            secret_rel_posix = f"_secrets/{posix.as_posix()}"
            dst_secret = rel_root / Path(*PurePosixPath(secret_rel_posix).parts)
            dst_secret.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_secret, dst_secret)
            included_secrets.append({
                "path": posix.as_posix(),
                "archive_path": secret_rel_posix,
                "size": dst_secret.stat().st_size,
                "sha256": _sha256_file(dst_secret),
            })
            archive_items.append((secret_rel_posix, dst_secret))

    archive_items.sort(key=lambda item: item[0])
    archive_path = rel_root / "release.tar.gz"
    with open(archive_path, "wb") as raw_f:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_f, mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode="w") as tf:
                for arc_posix, disk_path in archive_items:
                    ti = tf.gettarinfo(str(disk_path), arcname=arc_posix)
                    ti.uid = 0
                    ti.gid = 0
                    ti.uname = ""
                    ti.gname = ""
                    ti.mtime = 0
                    if arc_posix.endswith((".sh", ".command")):
                        ti.mode = 0o755
                    else:
                        ti.mode = 0o644
                    with open(disk_path, "rb") as src_f:
                        tf.addfile(ti, src_f)

    manifest = {
        "schema_version": 1,
        "release_id": rid,
        "deploy_mode": deploy_mode,
        "selected_projects": selected_projects,
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "archive": {
            "filename": archive_path.name,
            "size": archive_path.stat().st_size,
            "sha256": _sha256_file(archive_path),
        },
        "files": file_entries,
        "projects": [
            {
                "id": t["id"],
                "type": t["type"],
                "entry": t["entry"],
                "enabled": t["enabled"],
                "archived": t.get("archived", False),
            }
            for t in cfg.get("tasks", [])
        ],
        "secrets": {
            "enabled": bool(include_secrets),
            "included": included_secrets,
            "delete": [],
        },
    }

    manifest_path = rel_root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return BuiltRelease(
        release_id=rid,
        root=rel_root,
        manifest_path=manifest_path,
        archive_path=archive_path,
    )
