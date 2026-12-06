# -*- coding: utf-8 -*-
"""
统一控制台 UI 风格模块 (lib/ui_console.py)
============================================================
对齐 JoinCare 极简工程风格：
- 取消装饰图案与冗余署名框，直接呈现清晰的运行信息卡片框与平铺菜单；
- 三类别语义着色：完成类 (亮绿 ✅) / 错误类 (亮红 ❌) / 一般类 (青色 ℹ️)，加警告 (黄 ⚠️)；
- 精确中英文及全角 Emoji 宽度对齐，非 TTY 终端或后台调度时自动去除 ANSI 颜色码。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

BOX_WIDTH = 61
_ANSI_RE = re.compile(r"\033\[[0-9;]*m")
_UPDATE_CHECK_COOLDOWN_SEC = 600
_LAST_UPDATE_CHECK_AT = 0.0
_CACHED_UPDATE_NOTICE: Optional[tuple[str, str, str]] = None

_STYLE = {
    "done": "\033[1;92m",
    "err": "\033[1;91m",
    "norm": "\033[36m",
    "warn": "\033[93m",
    "bold": "\033[1m",
    "cyan": "\033[36m",
    "magenta": "\033[95m",
    "yellow": "\033[93m",
    "green": "\033[92m",
    "red": "\033[91m",
    "blue": "\033[94m",
    "gray": "\033[90m",
    "white": "\033[97m",
}

_COLOR_ENABLED = False


def enable_ansi() -> bool:
    """开启 Windows 10+ 控制台 ANSI 颜色支持；被重定向到日志文件或设置 NO_COLOR 时关闭。"""
    global _COLOR_ENABLED
    _COLOR_ENABLED = False
    if os.environ.get("NO_COLOR"):
        return False
    is_tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
    if not is_tty:
        return False
    if os.name != "nt":
        _COLOR_ENABLED = True
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        enabled = False
        for handle_id in (-11, -12):
            handle = kernel32.GetStdHandle(handle_id)
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                if kernel32.SetConsoleMode(handle, mode.value | 0x0004):
                    enabled = True
        _COLOR_ENABLED = enabled
    except Exception:
        _COLOR_ENABLED = False
    return _COLOR_ENABLED


def is_color_enabled() -> bool:
    return _COLOR_ENABLED


def paint(text: object, kind: str = "norm") -> str:
    s = str(text)
    if not _COLOR_ENABLED or not _STYLE.get(kind):
        return s
    return f"{_STYLE[kind]}{s}\033[0m"


def disp_width(text: object) -> int:
    """计算终端可见列宽（中文及全角/常见宽 Emoji 占 2 列）。"""
    width = 0
    for ch in str(text):
        code = ord(ch)
        if code == 0 or 0x200B <= code <= 0x200D or code == 0xFE0F:
            continue
        if (
            unicodedata.east_asian_width(ch) in ("W", "F")
            or 0x1F300 <= code <= 0x1FAFF
            or 0x2600 <= code <= 0x27BF
        ):
            width += 2
        else:
            width += 1
    return width


def visible_width(text: object) -> int:
    return disp_width(_ANSI_RE.sub("", str(text)))


def pad(text: object, width: int, align: str = "<") -> str:
    s = str(text)
    space = max(0, width - visible_width(s))
    if align == ">":
        return " " * space + s
    if align == "^":
        left = space // 2
        return " " * left + s + " " * (space - left)
    return s + " " * space


def box_top(color: str = "cyan") -> str:
    return paint("╭" + "─" * BOX_WIDTH + "╮", color)


def box_mid(color: str = "cyan") -> str:
    return paint("├" + "─" * BOX_WIDTH + "┤", color)


def box_bottom(color: str = "cyan") -> str:
    return paint("╰" + "─" * BOX_WIDTH + "╯", color)


def box_line(content: str = "", color: str = "cyan") -> str:
    inner_width = BOX_WIDTH - 2
    gap = max(0, inner_width - visible_width(content))
    return f"{paint('│', color)} {content}{' ' * gap} {paint('│', color)}"


def _clip_visible(text: str, max_cols: int) -> str:
    """按终端显示列宽截断文本，防止超长更新说明撑破圆角提示框。"""
    s = " ".join(str(text or "").splitlines()).strip()
    if visible_width(s) <= max_cols:
        return s
    out: list[str] = []
    used = 0
    for ch in s:
        w = disp_width(ch)
        if used + w + 1 > max_cols:
            break
        out.append(ch)
        used += w
    return "".join(out) + "…"


def _parse_semver(ver: str) -> Optional[tuple[int, int, int]]:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)$", str(ver or "").strip(), re.I)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _is_remote_newer(current_ver: str, remote_ver: str) -> bool:
    cur = _parse_semver(current_ver)
    rem = _parse_semver(remote_ver)
    if cur is None or rem is None:
        return False
    return rem > cur


def _find_updater_install_dir(base_dir: Optional[Path] = None) -> Optional[Path]:
    """定位包含 `.autofactory/updater_config.json` 的群友端安装目录；开发机/Mac 无此文件直接返回 None。"""
    candidates: list[Path] = []
    if base_dir is not None:
        candidates.append(Path(base_dir))
    else:
        candidates.append(Path(__file__).resolve().parent.parent)
        candidates.append(Path.cwd())
    for root in candidates:
        if (root / ".autofactory" / "updater_config.json").is_file():
            return root
    return None


def _default_fetch_latest_json(url: str, timeout: float = 3.0) -> Optional[dict]:
    req = urllib.request.Request(url, headers={"User-Agent": "AutoFactory-UpdateCheck/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(65536).decode("utf-8", errors="replace")
    data = json.loads(raw)
    return data if isinstance(data, dict) else None


def print_update_notice_box(current_ver: str, latest_ver: str, notes: str = "") -> None:
    """打印醒目的黄色圆角新版本提醒卡片。"""
    enable_ansi()
    clean_notes = _clip_visible(notes or "建议尽快升级以获取最新修复", 42)
    print(box_top("yellow"))
    print(
        box_line(
            paint(f"🔔 发现新版本 v{latest_ver}（当前本地 v{current_ver}）！", "warn"),
            "yellow",
        )
    )
    print(box_mid("yellow"))
    print(box_line(f"{paint('📝 更新说明', 'yellow')} : {clean_notes}", "yellow"))
    print(box_line(f"{paint('👉 升级方式', 'yellow')} : 关闭后双击「启动_Win.bat」自动热更新", "yellow"))
    print(box_line(f"{paint('🛡️ 数据保护', 'yellow')} : 钱包 config/ 与台账 data/ 绝不覆盖", "yellow"))
    print(box_bottom("yellow"))
    print()


def check_update_notice(
    base_dir: Optional[Path] = None,
    *,
    force: bool = False,
    fetcher: Optional[Callable[[str, float], Optional[dict]]] = None,
    timeout: float = 3.0,
) -> Optional[tuple[str, str, str]]:
    """
    轻量运行期版本自检提醒（仅在群友端安装目录生效，3 秒硬超时，断网静默跳过）：
    - 开发机与 Mac 生产机不存在 `.autofactory/updater_config.json`，0 网络开销直接返回 None；
    - 刚通过 `启动_Win.bat` 的 updater 检查完（10 分钟内）不重复请求；
    - 绕过 `启动_Win.bat` 直接运行或长时间挂机超过 10 分钟后，自动扫描 `latest.json`，
      发现更高版本时立刻弹出醒目黄色更新提示框。
    """
    global _LAST_UPDATE_CHECK_AT, _CACHED_UPDATE_NOTICE
    if os.environ.get("AUTO_FACTORY_SKIP_UPDATE_CHECK") == "1":
        return None

    install_dir = _find_updater_install_dir(base_dir)
    if install_dir is None:
        return None

    now = time.time()
    env_checked = 0.0
    try:
        env_checked = float(os.environ.get("AUTO_FACTORY_UPDATER_CHECKED_AT") or 0.0)
    except ValueError:
        env_checked = 0.0
    last_checked = max(_LAST_UPDATE_CHECK_AT, env_checked)

    if not force and (now - last_checked) < _UPDATE_CHECK_COOLDOWN_SEC:
        if _CACHED_UPDATE_NOTICE is not None:
            print_update_notice_box(*_CACHED_UPDATE_NOTICE)
            return _CACHED_UPDATE_NOTICE
        return None

    try:
        cfg = json.loads((install_dir / ".autofactory" / "updater_config.json").read_text(encoding="utf-8"))
        latest_url = str(cfg.get("latest_url") or "").strip()
        expected_project = str(cfg.get("project_id") or "").strip()
        if not latest_url:
            return None

        state_path = install_dir / ".autofactory" / "install_state.json"
        current_ver = "0.0.0"
        if state_path.is_file():
            st = json.loads(state_path.read_text(encoding="utf-8"))
            current_ver = str(st.get("version") or "0.0.0").strip()

        _LAST_UPDATE_CHECK_AT = now
        fetch_fn = fetcher or _default_fetch_latest_json
        manifest = fetch_fn(latest_url, float(timeout))
        if not isinstance(manifest, dict):
            return None
        if expected_project and str(manifest.get("project_id") or "").strip() not in ("", expected_project):
            return None

        remote_ver = str(manifest.get("version") or "").strip()
        notes = str(manifest.get("notes") or "").strip()
        if _is_remote_newer(current_ver, remote_ver):
            _CACHED_UPDATE_NOTICE = (current_ver, remote_ver, notes)
            print_update_notice_box(current_ver, remote_ver, notes)
            return _CACHED_UPDATE_NOTICE
        _CACHED_UPDATE_NOTICE = None
    except Exception:
        # 断网或超时静默降级，绝不影响脚本正常运行
        return None
    return None


def print_banner(
    project_name: str,
    domain: str,
    mode_label: str,
    account_source: str,
    account_count: int,
    proxy_mode: str,
    daily_tz: str,
    today_str: str,
) -> None:
    """打印运行启动卡片（青色圆角框，无装饰图案）。"""
    enable_ansi()
    now_local = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    now_utc = datetime.now(timezone.utc).strftime("%H:%M:%S")

    print()
    print(box_top("cyan"))
    print(box_line(f"{paint(f'🚀 {project_name} 批量自动化系统', 'bold')}  {paint(domain, 'gray')}", "cyan"))
    print(box_mid("cyan"))
    print(box_line(f"{paint('📌 运行模式', 'yellow')} : {mode_label}", "cyan"))
    print(box_line(f"{paint('📌 账号来源', 'yellow')} : {account_source}（{account_count} 个账号）", "cyan"))
    print(box_line(f"{paint('📌 代理模式', 'yellow')} : {proxy_mode}", "cyan"))
    print(box_line(f"{paint('📌 当前时间', 'yellow')} : {now_local}（本机）  UTC {now_utc}", "cyan"))
    print(box_line(f"{paint('📌 每日重置', 'yellow')} : {daily_tz}  今天 = {today_str}", "cyan"))
    print(box_bottom("cyan"))
    print()
    check_update_notice()


def print_menu(
    project_name: str,
    domain: str,
    items: Iterable[tuple[str, str]],
    daily_tz: str,
    today_str: str,
) -> None:
    """打印清爽平铺控制台菜单（JoinCare 风格）。"""
    enable_ansi()
    line = paint("=" * 70, "gray")
    print()
    print(line)
    print(paint(f"{project_name} 批量自动化系统", "bold") + paint(f"   （{domain}）", "gray"))
    print(line)
    for key, label in items:
        print(f"{paint(key, 'cyan')} - {label}")
    print(line)
    print(paint(f"  每日重置时区：{daily_tz}   今天 {today_str}", "gray"))
    print(
        paint("  提示：", "gray")
        + paint("完成类", "done")
        + " / "
        + paint("错误类", "err")
        + " / "
        + paint("一般类", "norm")
        + "   三种颜色区分结果"
    )
    print()
    check_update_notice()


def print_progress(done: int, total: int) -> None:
    print(paint(f"--- 进度 {done}/{total} ---", "norm"), flush=True)


def print_summary(
    done_n: int,
    partial_n: int,
    fail_n: int,
    total_invite: int = 0,
    total_points: int | float = 0,
    skipped_n: int = 0,
) -> None:
    """打印执行完毕汇总卡片（品红圆角框）。"""
    print()
    print(box_top("magenta"))
    print(box_line(paint("🎉 任务执行完毕", "bold"), "magenta"))
    print(box_mid("magenta"))
    print(
        box_line(
            f"{paint('✅ 完成', 'done')} {done_n:<5}"
            f"{paint('⏭️ 跳过', 'norm')} {skipped_n:<5}"
            f"{paint('⚠️ 部分', 'warn')} {partial_n:<5}"
            f"{paint('❌ 失败', 'err')} {fail_n:<5}",
            "magenta",
        )
    )
    print(
        box_line(
            f"{paint('🏆 累计邀请', 'cyan')} {total_invite:<8}"
            f"{paint('💰 累计分数', 'cyan')} {total_points}",
            "magenta",
        )
    )
    print(box_bottom("magenta"))
    print()
