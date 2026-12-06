from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from app import config, database

_repo_locks: dict[str, asyncio.Lock] = {}


def _get_repo_lock(repo_dir: Path) -> asyncio.Lock:
    key = str(repo_dir.resolve())
    if key not in _repo_locks:
        _repo_locks[key] = asyncio.Lock()
    return _repo_locks[key]


async def _exec(cmd: list[str] | str, cwd: Path, shell: bool = False, timeout: int = 300) -> tuple[int, str]:
    env = os.environ.copy()
    env["PATH"] = config.build_runtime_path()
    env["GIT_TERMINAL_PROMPT"] = "0"

    if shell:
        assert isinstance(cmd, str)
        proc = await asyncio.create_subprocess_shell(
            cmd,
            cwd=str(cwd),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    else:
        assert isinstance(cmd, list)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )

    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, f"命令超时（>{timeout}s）"

    output = stdout.decode("utf-8", errors="replace").strip() if stdout else ""
    return proc.returncode or 0, output


async def sync_project_git(project_id: int) -> dict[str, Any]:
    project = database.get_project(project_id, include_secret_values=False)
    if not project:
        raise ValueError(f"项目不存在: {project_id}")

    workdir = config.resolve_project_path(project["workdir"])
    git_root = (
        config.resolve_project_path(project["git_root"])
        if project.get("git_root")
        else workdir
    )
    repo_url = (project.get("git_repo_url") or "").strip()
    branch = (project.get("git_branch") or "main").strip() or "main"

    if not repo_url and not (git_root / ".git").exists():
        return {
            "ok": False,
            "changed": False,
            "message": "该项目未配置 Git 仓库地址，且目录不是 Git 仓库",
            "output": "",
        }

    lock = _get_repo_lock(git_root)
    logs: list[str] = []
    changed = False

    async with lock:
        if not (git_root / ".git").exists():
            if git_root.exists() and any(git_root.iterdir()):
                msg = f"目标目录 {git_root} 已存在且非空，无法自动 git clone"
                database.update_project(
                    project_id,
                    {"last_sync_at": config.local_now_iso(), "last_sync_status": f"失败: {msg}"},
                )
                return {"ok": False, "changed": False, "message": msg, "output": msg}

            git_root.parent.mkdir(parents=True, exist_ok=True)
            code, out = await _exec(
                ["git", "clone", "--branch", branch, "--single-branch", repo_url, str(git_root)],
                cwd=git_root.parent,
            )
            logs.append(f"$ git clone -b {branch} {repo_url}\n{out}")
            if code != 0:
                database.update_project(
                    project_id,
                    {"last_sync_at": config.local_now_iso(), "last_sync_status": "clone 失败"},
                )
                return {"ok": False, "changed": False, "message": "git clone 失败", "output": "\n".join(logs)}
            changed = True
        else:
            _, before_sha = await _exec(["git", "rev-parse", "HEAD"], cwd=git_root)
            code, out = await _exec(["git", "fetch", "origin", branch], cwd=git_root)
            logs.append(f"$ git fetch origin {branch}\n{out}")
            if code != 0:
                database.update_project(
                    project_id,
                    {"last_sync_at": config.local_now_iso(), "last_sync_status": "fetch 失败"},
                )
                return {"ok": False, "changed": False, "message": "git fetch 失败", "output": "\n".join(logs)}

            code, out = await _exec(["git", "pull", "--ff-only", "origin", branch], cwd=git_root)
            logs.append(f"$ git pull --ff-only origin {branch}\n{out}")
            if code != 0:
                database.update_project(
                    project_id,
                    {"last_sync_at": config.local_now_iso(), "last_sync_status": "pull 冲突或失败"},
                )
                return {
                    "ok": False,
                    "changed": False,
                    "message": "git pull 失败（可能 Mac 本地有未提交改动）",
                    "output": "\n".join(logs),
                }
            _, after_sha = await _exec(["git", "rev-parse", "HEAD"], cwd=git_root)
            changed = before_sha != after_sha

        post_cmd = (project.get("post_sync_command") or "").strip()
        if post_cmd and workdir.exists():
            code, out = await _exec(post_cmd, cwd=workdir, shell=True, timeout=600)
            logs.append(f"$ {post_cmd}\n{out}")
            if code != 0:
                database.update_project(
                    project_id,
                    {"last_sync_at": config.local_now_iso(), "last_sync_status": "依赖更新失败"},
                )
                return {
                    "ok": False,
                    "changed": changed,
                    "message": f"同步后命令失败 (exit {code})",
                    "output": "\n".join(logs),
                }

    status_msg = "已更新最新代码" if changed else "已是最新代码"
    database.update_project(
        project_id,
        {"last_sync_at": config.local_now_iso(), "last_sync_status": status_msg},
    )
    return {
        "ok": True,
        "changed": changed,
        "message": status_msg,
        "output": "\n\n".join(logs),
    }


async def sync_all_git_projects() -> list[dict[str, Any]]:
    projects = database.list_projects(include_archived=False)
    results: list[dict[str, Any]] = []
    for p in projects:
        workdir = config.resolve_project_path(p["workdir"])
        git_root = config.resolve_project_path(p["git_root"]) if p.get("git_root") else workdir
        if p.get("git_repo_url") or (git_root / ".git").exists():
            res = await sync_project_git(p["id"])
            results.append({"project_id": p["id"], "name": p["name"], **res})
    return results
