from __future__ import annotations

import asyncio
import os
import re
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

from app import config, database, git_sync, notifier


def _tail_text(text: str, max_chars: int = 4000) -> str:
    if len(text) <= max_chars:
        return text
    return "...(早期日志已截断，请查看完整日志)...\n" + text[-max_chars:]


def _summarize_output(status: str, exit_code: int | None, output: str) -> str:
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    last_line = lines[-1] if lines else ""
    if status == "auth_expired":
        return f"🔑 登录状态已过期：{last_line[:160]}" if last_line else "🔑 登录状态已过期，请更新凭证或重新登录"
    if status == "success":
        return last_line[:180] if last_line else "执行成功"
    if status == "cancelled":
        return "任务已手动停止"
    return f"退出码 {exit_code}: {last_line[:160]}" if last_line else f"执行失败 (退出码 {exit_code})"


def detect_auth_expired(exit_code: int | None, output: str, project: dict[str, Any]) -> bool:
    expected_code = int(project.get("auth_expired_exit_code") or config.DEFAULT_AUTH_EXPIRED_EXIT_CODE)
    if exit_code is not None and exit_code == expected_code:
        return True
    if "[AUTH_EXPIRED]" in output:
        return True

    pattern = (project.get("auth_expired_pattern") or "").strip() or config.DEFAULT_AUTH_EXPIRED_PATTERN
    if exit_code not in (None, 0) and pattern:
        try:
            if re.search(pattern, output, flags=re.IGNORECASE):
                return True
        except re.error:
            pass
    return False


def sync_auth_file_if_configured(project: dict[str, Any]) -> Path | None:
    rel_path = (project.get("auth_file_path") or "").strip()
    content = project.get("auth_file_content") or ""
    if not rel_path or not content:
        return None
    workdir = config.resolve_project_path(project["workdir"])
    workdir.mkdir(parents=True, exist_ok=True)
    target = config.resolve_safe_subpath(workdir, rel_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target


def _build_subprocess_env(project: dict[str, Any]) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = config.build_runtime_path()
    env["PYTHONUNBUFFERED"] = "1"
    env["HUB_PROJECT_ID"] = str(project["id"])
    env["HUB_PROJECT_NAME"] = str(project["name"])
    env["HUB_AUTH_EXPIRED_EXIT_CODE"] = str(
        project.get("auth_expired_exit_code") or config.DEFAULT_AUTH_EXPIRED_EXIT_CODE
    )
    secrets = project.get("secrets") or {}
    for k, v in secrets.items():
        if k and v is not None:
            env[str(k)] = str(v)
    return env


def _spawn_kwargs() -> dict[str, Any]:
    """跨平台子进程会话隔离参数（Windows 禁止 start_new_session）。"""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _terminate_process_group(proc: asyncio.subprocess.Process, *, force: bool = False) -> None:
    if proc.returncode is not None:
        return
    if os.name == "nt":
        try:
            args = ["taskkill", "/PID", str(proc.pid), "/T"]
            if force:
                args.append("/F")
            subprocess.run(args, capture_output=True, timeout=5)
        except Exception:
            try:
                proc.kill() if force else proc.terminate()
            except ProcessLookupError:
                pass
        return
    sig = signal.SIGKILL if force else signal.SIGTERM
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        return
    except Exception:
        try:
            proc.kill() if force else proc.terminate()
        except ProcessLookupError:
            pass


class TaskRunner:
    def __init__(self) -> None:
        self._active_procs: dict[int, asyncio.subprocess.Process] = {}
        self._daemon_tasks: dict[int, asyncio.Task[None]] = {}
        self._daemon_stop_flags: dict[int, bool] = {}
        self._project_locks: dict[int, asyncio.Lock] = {}

    def _lock_for(self, project_id: int) -> asyncio.Lock:
        if project_id not in self._project_locks:
            self._project_locks[project_id] = asyncio.Lock()
        return self._project_locks[project_id]

    def is_running(self, project_id: int) -> bool:
        proc = self._active_procs.get(project_id)
        if proc and proc.returncode is None:
            return True
        task = self._daemon_tasks.get(project_id)
        return bool(task and not task.done())

    async def stop_project(self, project_id: int) -> bool:
        stopped = False
        self._daemon_stop_flags[project_id] = True
        proc = self._active_procs.get(project_id)
        if proc and proc.returncode is None:
            stopped = True
            _terminate_process_group(proc)
            try:
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                _terminate_process_group(proc, force=True)
        task = self._daemon_tasks.pop(project_id, None)
        if task and not task.done():
            stopped = True
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if stopped:
            database.update_project(project_id, {"last_status": "stopped"})
        return stopped

    async def stop_all(self) -> None:
        ids = set(self._active_procs.keys()) | set(self._daemon_tasks.keys())
        for pid in list(ids):
            await self.stop_project(pid)

    async def run_once(
        self,
        project_id: int,
        trigger_type: str = "manual",
        command_override: str | None = None,
    ) -> dict[str, Any]:
        lock = self._lock_for(project_id)
        if lock.locked():
            return {"ok": False, "message": "该项目正在运行中，请等待完成或先停止"}

        async with lock:
            project = database.get_project(project_id, include_secret_values=True)
            if not project:
                raise ValueError(f"项目不存在: {project_id}")

            # Optional auto git sync before running
            sync_note = ""
            if (
                trigger_type in {"cron", "manual"}
                and project.get("auto_sync_before_run")
                and command_override is None
            ):
                sync_res = await git_sync.sync_project_git(project_id)
                sync_note = f"[Git 同步] {sync_res['message']}\n{sync_res['output']}\n---\n"
                project = database.get_project(project_id, include_secret_values=True)
                assert project is not None

            workdir = config.resolve_project_path(project["workdir"])
            if not workdir.exists():
                return {
                    "ok": False,
                    "message": f"项目目录不存在：{workdir}（如已配置 Git 仓库，请先点同步代码）",
                }

            sync_auth_file_if_configured(project)
            cmd = (command_override or project["command"]).strip()
            timeout = int(project.get("timeout_seconds") or 600)

            config.ensure_directories()
            run_record = database.create_run(project_id, trigger_type, "")
            run_id = run_record["id"]
            log_file = config.LOGS_DIR / f"run_{run_id}.log"
            with database.get_conn() as conn:
                conn.execute("UPDATE runs SET log_path = ? WHERE id = ?", (str(log_file), run_id))
                conn.commit()

            database.update_project(
                project_id,
                {"last_status": "running", "last_run_at": run_record["started_at"]},
            )

            started_mono = time.monotonic()
            env = _build_subprocess_env(project)
            output_chunks: list[str] = []
            if sync_note:
                output_chunks.append(sync_note)

            status = "failed"
            exit_code: int | None = None

            try:
                proc = await asyncio.create_subprocess_shell(
                    cmd,
                    cwd=str(workdir),
                    env=env,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    **_spawn_kwargs(),
                )
                self._active_procs[project_id] = proc

                with log_file.open("w", encoding="utf-8") as fh:
                    if sync_note:
                        fh.write(sync_note)
                        fh.flush()

                    async def _stream_output() -> None:
                        assert proc.stdout is not None
                        while True:
                            line = await proc.stdout.readline()
                            if not line:
                                break
                            decoded = line.decode("utf-8", errors="replace")
                            output_chunks.append(decoded)
                            fh.write(decoded)
                            fh.flush()

                    try:
                        await asyncio.wait_for(_stream_output(), timeout=timeout)
                        exit_code = await asyncio.wait_for(proc.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        _terminate_process_group(proc)
                        try:
                            await asyncio.wait_for(proc.wait(), timeout=5)
                        except asyncio.TimeoutError:
                            _terminate_process_group(proc, force=True)
                        msg = f"\n[HUB] 任务执行超时（>{timeout}s），已强制终止。\n"
                        output_chunks.append(msg)
                        fh.write(msg)
                        exit_code = 124
            except Exception as exc:
                err_msg = f"[HUB] 启动任务失败：{exc}\n"
                output_chunks.append(err_msg)
                log_file.write_text("".join(output_chunks), encoding="utf-8")
                exit_code = -1
            finally:
                self._active_procs.pop(project_id, None)

            duration_ms = int((time.monotonic() - started_mono) * 1000)
            full_output = "".join(output_chunks)

            if self._daemon_stop_flags.pop(project_id, False) and exit_code in (-15, 143, -9, 137):
                status = "cancelled"
            elif trigger_type != "relogin" and detect_auth_expired(exit_code, full_output, project):
                status = "auth_expired"
            elif exit_code == 0:
                status = "success"
            else:
                status = "failed"

            summary = _summarize_output(status, exit_code, full_output)
            tail = _tail_text(full_output)

            finished = database.finish_run(
                run_id=run_id,
                status=status,
                exit_code=exit_code,
                duration_ms=duration_ms,
                summary=summary,
                log_tail=tail,
            )

            proj_updates: dict[str, Any] = {
                "last_status": status,
                "last_duration_ms": duration_ms,
                "last_summary": summary,
            }
            if trigger_type == "relogin" and status == "success":
                proj_updates["auth_updated_at"] = config.local_now_iso()
            database.update_project(project_id, proj_updates)

            # Notifications
            settings = database.get_settings()
            if status == "auth_expired" and settings.get("notify_on_auth_expired") == "true":
                await notifier.send_notification(
                    title=f"🔑 登录过期：{project['name']}",
                    body=f"{summary}\n\n请打开管理面板粘贴新 Cookie/Token，或点击触发重登。",
                    level="auth_expired",
                )
            elif status == "failed" and settings.get("notify_on_failure") == "true":
                await notifier.send_notification(
                    title=f"❌ 任务失败：{project['name']}",
                    body=f"耗时 {duration_ms / 1000:.1f}s | {summary}",
                    level="error",
                )

            return {"ok": status == "success", "run": finished}

    async def start_daemon(self, project_id: int) -> dict[str, Any]:
        project = database.get_project(project_id, include_secret_values=True)
        if not project:
            raise ValueError(f"项目不存在: {project_id}")
        if self.is_running(project_id):
            return {"ok": True, "message": "常驻进程已在运行中"}

        self._daemon_stop_flags[project_id] = False
        task = asyncio.create_task(self._daemon_loop(project_id), name=f"daemon-{project_id}")
        self._daemon_tasks[project_id] = task
        return {"ok": True, "message": "已启动 24 小时常驻进程"}

    async def _daemon_loop(self, project_id: int) -> None:
        backoff = 5
        while not self._daemon_stop_flags.get(project_id, False):
            project = database.get_project(project_id, include_secret_values=True)
            if not project or not project["enabled"] or project["archived"] or project["mode"] != "daemon":
                break

            workdir = config.resolve_project_path(project["workdir"])
            if not workdir.exists():
                database.update_project(
                    project_id,
                    {"last_status": "failed", "last_summary": f"目录不存在：{workdir}"},
                )
                break

            sync_auth_file_if_configured(project)
            run_record = database.create_run(project_id, "daemon", "")
            run_id = run_record["id"]
            log_file = config.LOGS_DIR / f"run_{run_id}.log"
            with database.get_conn() as conn:
                conn.execute("UPDATE runs SET log_path = ? WHERE id = ?", (str(log_file), run_id))
                conn.commit()

            database.update_project(
                project_id,
                {
                    "last_status": "running",
                    "last_run_at": run_record["started_at"],
                    "last_summary": "常驻进程运行中",
                },
            )

            started_mono = time.monotonic()
            env = _build_subprocess_env(project)
            recent_lines: list[str] = []
            exit_code: int | None = None

            try:
                proc = await asyncio.create_subprocess_shell(
                    project["command"],
                    cwd=str(workdir),
                    env=env,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    **_spawn_kwargs(),
                )
                self._active_procs[project_id] = proc
                with log_file.open("w", encoding="utf-8") as fh:
                    assert proc.stdout is not None
                    while True:
                        line = await proc.stdout.readline()
                        if not line:
                            break
                        decoded = line.decode("utf-8", errors="replace")
                        fh.write(decoded)
                        fh.flush()
                        recent_lines.append(decoded)
                        if len(recent_lines) > 200:
                            recent_lines = recent_lines[-200:]
                exit_code = await proc.wait()
            except asyncio.CancelledError:
                proc = self._active_procs.get(project_id)
                if proc and proc.returncode is None:
                    _terminate_process_group(proc)
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=5)
                    except asyncio.TimeoutError:
                        proc.kill()
                duration_ms = int((time.monotonic() - started_mono) * 1000)
                database.finish_run(
                    run_id, "cancelled", None, duration_ms, "常驻进程已手动停止", "".join(recent_lines)
                )
                database.update_project(project_id, {"last_status": "stopped", "last_summary": "常驻进程已停止"})
                raise
            finally:
                self._active_procs.pop(project_id, None)

            duration_ms = int((time.monotonic() - started_mono) * 1000)
            tail = _tail_text("".join(recent_lines))

            if self._daemon_stop_flags.get(project_id, False):
                database.finish_run(run_id, "cancelled", exit_code, duration_ms, "常驻进程已停止", tail)
                database.update_project(project_id, {"last_status": "stopped", "last_summary": "常驻进程已停止"})
                break

            if detect_auth_expired(exit_code, tail, project):
                summary = _summarize_output("auth_expired", exit_code, tail)
                database.finish_run(run_id, "auth_expired", exit_code, duration_ms, summary, tail)
                database.update_project(
                    project_id, {"last_status": "auth_expired", "last_summary": summary}
                )
                settings = database.get_settings()
                if settings.get("notify_on_auth_expired") == "true":
                    await notifier.send_notification(
                        title=f"🔑 常驻项目登录过期：{project['name']}",
                        body=f"{summary}\n\n已暂停自动重启，请在面板更新凭证后重新启动。",
                        level="auth_expired",
                    )
                break

            # Unexpected exit: record and restart with backoff
            summary = f"常驻进程异常退出 (code={exit_code})，{backoff}s 后自动重启"
            database.finish_run(run_id, "failed", exit_code, duration_ms, summary, tail)
            database.update_project(project_id, {"last_status": "failed", "last_summary": summary})
            if duration_ms > 60_000:
                backoff = 5
            else:
                backoff = min(backoff * 2, 60)

            await asyncio.sleep(backoff)


def cleanup_old_logs(retention_days: int = 14) -> int:
    if not config.LOGS_DIR.exists():
        return 0
    cutoff = time.time() - retention_days * 86400
    removed = 0
    for f in config.LOGS_DIR.glob("*.log"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
                removed += 1
        except OSError:
            pass
    return removed


runner = TaskRunner()
