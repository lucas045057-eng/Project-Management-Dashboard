# -*- coding: utf-8 -*-
"""
运行控制、UTC日切、递归脱敏日志与 --auto 无人值守汇总底座
============================================================
融合能力：
1. UTC 0点日切标准 (来自 JC / 4D / DOW)：防止北京时间 00:00~08:00 与服务端差一天。
2. P/R/Q 热键运行控制与可中断休眠 (来自 脚本模版/runtime_control.py)，支持 Windows/Mac 跨平台。
3. 递归敏感信息自动脱敏日志 + 线程账号上下文 + logs/ 自动轮转落盘 (来自 KieDex + Web3母版 + QMS Tee)。
4. 标准 [AUTO_SUMMARY] 输出：供 Mac 端 24 小时调度器抓取每日执行报告。
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable, Optional


def configure_console_utf8() -> None:
    """强制配置 Windows / Mac 终端输出编码为 UTF-8，避免中文与 Emoji 乱码。"""
    os.system("")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


# =========================================================
# 1. UTC 日切与时间工具
# =========================================================
def utc_now() -> datetime:
    """获取当前标准 UTC 时间对象。"""
    return datetime.now(timezone.utc)


def utc_today(tz_mode: str = "UTC") -> str:
    """
    获取当前重置时区的日期字符串 (YYYY-MM-DD)。
    默认严格按 UTC 0点重置；若个别项目按北京时间重置，可传 tz_mode='beijing'。
    """
    if str(tz_mode).strip().lower() in ("beijing", "bj", "utc+8", "cn"):
        tz = timezone(timedelta(hours=8))
        return datetime.now(tz).strftime("%Y-%m-%d")
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def utc_now_str() -> str:
    """获取当前 UTC 时间戳字符串 (YYYY-MM-DD HH:MM:SS UTC)。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def is_done_today(status_val: str, tz_mode: str = "UTC") -> bool:
    """判断 CSV 中的 Status 字段是否已完成今日任务（如 DONE_2026-11-18）。"""
    today = utc_today(tz_mode)
    s = str(status_val or "").strip().upper()
    return s == f"DONE_{today}" or s == f"SUCCESS_{today}"


def make_done_status(prefix: str = "DONE", tz_mode: str = "UTC") -> str:
    """生成带今日日期的状态标记，例如 DONE_2026-11-18。"""
    return f"{prefix.upper()}_{utc_today(tz_mode)}"


# =========================================================
# 2. 递归敏感信息脱敏工具 (移植自 KieDex logger.js + DOW 复核规则)
# =========================================================
_HEX64_RE = re.compile(r"\b(0x)?([0-9a-fA-F]{64})\b")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_PROXY_AUTH_RE = re.compile(r"((?:http|https|socks5)://[^:\s/]+:)([^@\s]+)(@)")


def sanitize_text(text: Any) -> str:
    """自动遮蔽文本中的 64 位私钥、Bearer Token 与代理密码，防止日志泄露隐私。"""
    s = str(text)
    s = _BEARER_RE.sub(r"\1[REDACTED_TOKEN]", s)
    s = _PROXY_AUTH_RE.sub(r"\1***\3", s)

    def _mask_hex(match: re.Match) -> str:
        prefix = match.group(1) or ""
        body = match.group(2)
        # 放行全 0、全 1 或测试假哈希
        if len(set(body.lower())) <= 2:
            return match.group(0)
        return f"{prefix}{body[:4]}...{body[-4:]}[MASKED_KEY]"

    return _HEX64_RE.sub(_mask_hex, s)


# =========================================================
# 3. 线程安全日志器 (控制台彩色 + logs/ 自动归档最近20份)
# =========================================================
class SafeLogger:
    """支持线程本地账号标签、自动脱敏与文件落盘的统一日志器。"""

    COLORS = {
        "INFO": "\033[36m",     # 青色
        "OK": "\033[32m",       # 绿色
        "WARN": "\033[33m",     # 黄色
        "ERR": "\033[31m",      # 红色
        "STEP": "\033[35m",     # 紫色
        "RESET": "\033[0m",
        "GRAY": "\033[90m",
    }
    _ANSI_RE = re.compile(r"\033\[[0-9;]*m")

    def __init__(
        self,
        project_dir: str | Path,
        prefix: str = "run",
        keep_files: int = 20,
        logs_dir: Optional[str | Path] = None,
    ):
        self.project_dir = Path(project_dir)
        self.logs_dir = Path(logs_dir) if logs_dir else (self.project_dir / "logs")
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._local = threading.local()
        self._use_color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")

        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.log_file = self.logs_dir / f"{prefix}-{ts}.log"
        self._cleanup_old_logs(prefix, keep_files)

    def _cleanup_old_logs(self, prefix: str, keep_files: int) -> None:
        try:
            files = sorted(self.logs_dir.glob(f"{prefix}-*.log"), key=lambda p: p.stat().st_mtime)
            for old in files[:-keep_files]:
                try:
                    old.unlink()
                except OSError:
                    pass
        except OSError:
            pass

    def set_account_context(self, label: str) -> None:
        """为当前工作线程绑定账号进度标签，如 '[  12/500 0xAb12..89Ef]'。"""
        self._local.account_label = label

    def clear_account_context(self) -> None:
        self._local.account_label = ""

    def log(self, message: Any, level: str = "INFO") -> None:
        level = level.upper()
        now_local = datetime.now().strftime("%H:%M:%S")
        acct = getattr(self._local, "account_label", "")
        acct_part = f" {acct}" if acct else ""
        clean_msg = sanitize_text(message)

        icon_map = {"INFO": "ℹ️", "OK": "✅", "WARN": "⚠️", "ERR": "❌", "STEP": "🔹"}
        icon = icon_map.get(level, "•")

        plain_line = f"[{now_local}] {icon}{acct_part} {clean_msg}"
        with self._lock:
            if self._use_color:
                c = self.COLORS.get(level, "")
                r = self.COLORS["RESET"]
                g = self.COLORS["GRAY"]
                print(f"{g}[{now_local}]{r} {c}{icon}{acct_part} {clean_msg}{r}", flush=True)
            else:
                print(plain_line, flush=True)

            try:
                with open(self.log_file, "a", encoding="utf-8") as f:
                    f.write(self._ANSI_RE.sub("", plain_line) + "\n")
            except OSError:
                pass

    def info(self, msg: Any) -> None:
        self.log(msg, "INFO")

    def ok(self, msg: Any) -> None:
        self.log(msg, "OK")

    def warn(self, msg: Any) -> None:
        self.log(msg, "WARN")

    def error(self, msg: Any) -> None:
        self.log(msg, "ERR")

    def mark_exit(self, code: int = 0) -> None:
        """在日志末尾记录进程正常退出标记（对齐 QMS Tee.js，区分正常退出与被强杀）。"""
        try:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(f"# 进程退出 code={code} time={utc_now_str()}\n")
        except OSError:
            pass


# =========================================================
# 4. P/R/Q 热键运行控制器 (来自 脚本模版/runtime_control.py)
# =========================================================
class RuntimeControl:
    """
    支持运行期间按 P 暂停、R 恢复、Q 安全保存并退出的控制器。
    在 Mac 后台 (--auto) 或非交互终端下自动静默运行，不阻塞主线程。
    """

    def __init__(self, logger: Optional[SafeLogger] = None, on_stop_callback: Optional[Callable] = None):
        self.logger = logger
        self.on_stop_callback = on_stop_callback
        self._pause_event = threading.Event()
        self._pause_event.set()  # 默认未暂停
        self._stop_event = threading.Event()
        self._listener_thread: Optional[threading.Thread] = None

    def start_hotkey_listener(self, auto_mode: bool = False) -> None:
        """在 Windows 交互模式下启动 P/R/Q 键盘监听线程。"""
        if auto_mode or not sys.stdin.isatty():
            return
        try:
            import msvcrt  # 仅 Windows 支持非阻塞按键读取
        except ImportError:
            return

        def _loop():
            while not self._stop_event.is_set():
                try:
                    if msvcrt.kbhit():
                        ch = msvcrt.getwch().lower()
                        self.handle_key(ch)
                except Exception:
                    pass
                time.sleep(0.15)

        self._listener_thread = threading.Thread(target=_loop, daemon=True, name="HotkeyListener")
        self._listener_thread.start()

    def handle_key(self, key: str) -> str:
        k = (key or "").strip().lower()
        if k == "p" and self._pause_event.is_set():
            self._pause_event.clear()
            if self.logger:
                self.logger.warn("⏸️ 已按下 [P] 暂停新任务派发，按 [R] 继续，按 [Q] 安全保存退出...")
            return "paused"
        elif k == "r" and not self._pause_event.is_set():
            self._pause_event.set()
            if self.logger:
                self.logger.ok("▶️ 已按下 [R] 恢复执行！")
            return "resumed"
        elif k == "q":
            self._stop_event.set()
            self._pause_event.set()
            if self.logger:
                self.logger.warn("⏹️ 已按下 [Q] 触发安全停止，正在保存当前进度...")
            if self.on_stop_callback:
                try:
                    self.on_stop_callback()
                except Exception:
                    pass
            return "stopped"
        return "ignored"

    @property
    def is_stopped(self) -> bool:
        return self._stop_event.is_set()

    @property
    def is_paused(self) -> bool:
        return not self._pause_event.is_set()

    def stop(self) -> None:
        self._stop_event.set()
        self._pause_event.set()

    def wait_if_paused(self) -> bool:
        """在任务节点检查是否暂停或停止；若已停止返回 False。"""
        while not self._pause_event.is_set():
            if self._stop_event.is_set():
                return False
            time.sleep(0.2)
        return not self._stop_event.is_set()

    def interruptible_sleep(self, seconds: float) -> bool:
        """可被 Q 键或 Ctrl+C 立即打断的休眠函数。返回 True 表示正常休眠结束，False 表示被中断。"""
        end_time = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < end_time:
            if self._stop_event.is_set():
                return False
            self.wait_if_paused()
            remaining = end_time - time.monotonic()
            time.sleep(min(0.25, max(0.0, remaining)))
        return not self._stop_event.is_set()


# =========================================================
# 5. 标准无人值守汇总输出 (供 Mac scheduler.py 解析)
# =========================================================
def emit_auto_summary(
    project_name: str,
    total: int,
    success: int,
    skipped: int,
    failed: int,
    elapsed_seconds: float = 0.0,
    extra: Optional[dict] = None,
) -> dict:
    """
    在脚本结束时打印标准格式的汇总行：
    [AUTO_SUMMARY] {"project": "...", "utc_date": "...", "total": 100, "success": 98, "skipped": 2, "failed": 0, ...}
    Mac 端 scheduler.py 会自动抓取这一行生成每日运行报告。
    """
    payload = {
        "project": project_name,
        "utc_date": utc_today(),
        "utc_time": utc_now_str(),
        "total": int(total),
        "success": int(success),
        "skipped": int(skipped),
        "failed": int(failed),
        "elapsed_sec": round(float(elapsed_seconds), 2),
    }
    if extra:
        payload.update(extra)
    print(f"[AUTO_SUMMARY] {json.dumps(payload, ensure_ascii=False)}", flush=True)
    return payload
