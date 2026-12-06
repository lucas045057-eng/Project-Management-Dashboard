# -*- coding: utf-8 -*-
"""
统一本地打码生命周期管理 + 云端兜底 + CF 5秒盾单飞缓存 (lib/solver.py)
============================================================
核心特性：
1. 按需拉起 (`on_demand=True`)：脚本启动时不预开浏览器/打码进程，遇到首次打码请求才按系统拉起；
2. 跨平台自动兼容：Windows 读取 windows_dir（优先 runtime/node.exe start.js），Mac 读取 mac_dir（自动探测 node 启动 start.js）；
3. 多任务租约共享 + 不误杀外部手动实例：通过原子 solver_runtime.json 记录托管 PID 与活跃租约；
4. 空闲超时自停 (`idle_shutdown_seconds`, 默认 300s) + 退出释放租约 (`shutdown_on_exit`)：没人用或空闲超时自动回收内存；
5. 云端顺序降级 (`local -> 2captcha -> yescaptcha -> capsolver`) + Single-Flight `cf_clearance` 共享缓存。
"""
from __future__ import annotations

import atexit
import json
import os
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from .config_loader import default_solver_config, deep_merge_config


def extract_turnstile_token(data: Any) -> Optional[str]:
    """递归提取 Turnstile / Captcha Token，过滤掉过短字符串与 cf_clearance Cookie。"""
    if isinstance(data, str):
        s = data.strip()
        if len(s) >= 40 and not s.startswith("{"):
            return s
        return None
    if isinstance(data, dict):
        for key in ("token", "turnstileToken", "turnstile_token", "cf-turnstile-response", "captcha_token", "gRecaptchaResponse", "value", "solution"):
            if key in data:
                res = extract_turnstile_token(data[key])
                if res:
                    return res
        for k, v in data.items():
            if k in ("cf_clearance", "cookies", "headers"):
                continue
            res = extract_turnstile_token(v)
            if res:
                return res
    elif isinstance(data, list):
        for item in data:
            res = extract_turnstile_token(item)
            if res:
                return res
    return None


def is_pid_alive(pid: int) -> bool:
    """跨平台准确检测 PID 是否存活（Windows 使用 OpenProcess/GetExitCodeProcess）。"""
    if not pid or int(pid) <= 0:
        return False
    pid = int(pid)
    if os.name == "nt":
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_uint32()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == 259  # STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def terminate_process_tree(pid: int) -> None:
    """跨平台终止打码进程及其子浏览器进程树。"""
    if not pid or int(pid) <= 0:
        return
    pid = int(pid)
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=10,
            )
            return
        except Exception:
            pass
    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
        return
    except Exception:
        pass
    try:
        os.kill(pid, signal.SIGTERM)
    except Exception:
        pass


class CFSharedClearanceManager:
    """全站 Cloudflare 5秒盾共享 cf_clearance 单飞管理器（TTL 缓存 + Single-Flight 锁）。"""

    def __init__(self, ttl_seconds: int = 900):
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._cookie_value: str = ""
        self._user_agent: str = ""
        self._expires_at: float = 0.0

    def get_cached(self) -> tuple[str, str]:
        with self._lock:
            if self._cookie_value and time.time() < self._expires_at:
                return self._cookie_value, self._user_agent
            return "", ""

    def invalidate(self) -> None:
        with self._lock:
            self._cookie_value = ""
            self._expires_at = 0.0

    def refresh_single_flight(
        self,
        previous_cookie: str,
        fetcher_fn: Callable[[], tuple[str, str]],
    ) -> tuple[str, str]:
        with self._lock:
            if self._cookie_value and self._cookie_value != previous_cookie and time.time() < self._expires_at:
                return self._cookie_value, self._user_agent
            new_cookie, new_ua = fetcher_fn()
            if new_cookie:
                self._cookie_value = new_cookie
                self._user_agent = new_ua
                self._expires_at = time.time() + self.ttl_seconds
            return self._cookie_value, self._user_agent


class SolverManager:
    """
    统一打码管理器（取代旧零散实现）：
    - 支持 `solver.json` 配置对象与旧版关键字参数；
    - 实现 `on_demand` 按需拉起、`idle_shutdown_seconds` 空闲自动关闭与 `shutdown_on_exit` 退出回收；
    - 多任务共享租约文件防止并发任务互相误杀，绝不关闭用户预先手动开启的外部打码器。
    """

    def __init__(
        self,
        solver_cfg: Optional[dict[str, Any]] = None,
        *,
        runtime_file: Optional[str | Path] = None,
        search_root: Optional[str | Path] = None,
        logger: Any = None,
        watchdog_interval_seconds: float = 15.0,
        # 兼容旧 CaptchaSolver(...) 签名
        local_url: Optional[str] = None,
        local_type: Optional[str] = None,
        local_timeout: Optional[float] = None,
        pass_proxy: Optional[bool] = None,
        auto_start_local: Optional[bool] = None,
        twocaptcha_key: str = "",
        yescaptcha_key: str = "",
        capsolver_key: str = "",
    ):
        cfg = default_solver_config()
        if isinstance(solver_cfg, dict):
            cfg = deep_merge_config(cfg, solver_cfg)

        local_cfg = cfg.setdefault("local", {})
        online_cfg = cfg.setdefault("online", {})
        if local_url is not None:
            local_cfg["url"] = local_url
        if local_type is not None:
            local_cfg["type"] = local_type
        if local_timeout is not None:
            cfg["timeout_seconds"] = local_timeout
        if pass_proxy is not None:
            cfg["pass_proxy"] = pass_proxy
        if auto_start_local is not None:
            local_cfg["auto_start"] = auto_start_local
        if twocaptcha_key:
            online_cfg.setdefault("twocaptcha", {})["api_key"] = twocaptcha_key
        if yescaptcha_key:
            online_cfg.setdefault("yescaptcha", {})["api_key"] = yescaptcha_key
        if capsolver_key:
            online_cfg.setdefault("capsolver", {})["api_key"] = capsolver_key

        self.cfg = cfg
        self.enabled = bool(cfg.get("enabled", True))
        self.providers = [str(p).strip().lower() for p in (cfg.get("providers") or ["local"]) if str(p).strip()]
        self.pass_proxy = bool(cfg.get("pass_proxy", True))
        self.match_ua = bool(cfg.get("match_ua", True))
        self.retries = max(1, int(cfg.get("retries", 2)))
        self.timeout_seconds = max(10.0, float(cfg.get("timeout_seconds", 120)))

        self.local_url = str(local_cfg.get("url") or "http://127.0.0.1:3000").rstrip("/")
        self.local_type = str(local_cfg.get("type") or "cftoken")
        self.auto_start = bool(local_cfg.get("auto_start", True))
        self.on_demand = bool(local_cfg.get("on_demand", True))
        self.shutdown_on_exit = bool(local_cfg.get("shutdown_on_exit", True))
        self.idle_shutdown_seconds = max(0.0, float(local_cfg.get("idle_shutdown_seconds", 300)))
        self.windows_dir = str(local_cfg.get("windows_dir") or "").strip()
        self.mac_dir = str(local_cfg.get("mac_dir") or "").strip()

        self.twocaptcha_key = str((online_cfg.get("twocaptcha") or {}).get("api_key") or os.environ.get("TWOCAPTCHA_KEY", "")).strip()
        self.twocaptcha_pass_proxy = bool((online_cfg.get("twocaptcha") or {}).get("pass_proxy", self.pass_proxy))
        self.yescaptcha_key = str((online_cfg.get("yescaptcha") or {}).get("api_key") or os.environ.get("YESCAPTCHA_KEY", "")).strip()
        self.capsolver_key = str((online_cfg.get("capsolver") or {}).get("api_key") or os.environ.get("CAPSOLVER_KEY", "")).strip()

        self.runtime_file = Path(runtime_file) if runtime_file else (Path(tempfile.gettempdir()) / "autofactory_solver_runtime.json")
        self.search_root = Path(search_root).resolve() if search_root else Path.cwd().resolve()
        self.logger = logger
        self.watchdog_interval_seconds = max(0.05, float(watchdog_interval_seconds))

        self.cf_clearance = CFSharedClearanceManager()
        self._lock = threading.RLock()
        self._lease_id = f"{os.getpid()}_{id(self)}_{secrets.token_hex(4)}"
        self._lease_active = False
        self._managed_proc: Optional[subprocess.Popen[Any]] = None
        self._managed_pid: Optional[int] = None
        self._external_instance = False
        self._last_activity_ts = 0.0
        self._closed = False
        self._stop_watchdog = threading.Event()
        self._watchdog_thread: Optional[threading.Thread] = None

        atexit.register(self.close)

    # ---------------------------------------------------------
    # 原子租约状态读写
    # ---------------------------------------------------------
    def _read_runtime(self) -> dict[str, Any]:
        if not self.runtime_file.is_file():
            return {"pid": None, "managed_by_factory": False, "leases": {}, "last_activity_ts": 0.0}
        try:
            data = json.loads(self.runtime_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("leases", {})
                return data
        except Exception:
            pass
        return {"pid": None, "managed_by_factory": False, "leases": {}, "last_activity_ts": 0.0}

    def _write_runtime(self, data: dict[str, Any]) -> None:
        self.runtime_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.runtime_file.with_name(f".{self.runtime_file.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.runtime_file)

    def _prune_dead_leases(self, state: dict[str, Any]) -> dict[str, Any]:
        leases = dict(state.get("leases") or {})
        alive = {}
        for lid, info in leases.items():
            try:
                pid = int((info or {}).get("pid") or 0)
            except (TypeError, ValueError):
                pid = 0
            if pid == os.getpid() or is_pid_alive(pid):
                alive[lid] = info
        state["leases"] = alive
        return state

    def touch_activity(self) -> None:
        """刷新当前打码活动时间，供多任务空闲超时看门狗参考。"""
        now = time.time()
        with self._lock:
            self._last_activity_ts = now
            state = self._prune_dead_leases(self._read_runtime())
            if self._lease_active:
                state["leases"][self._lease_id] = {"pid": os.getpid(), "ts": now}
            state["last_activity_ts"] = max(float(state.get("last_activity_ts") or 0.0), now)
            self._write_runtime(state)

    # ---------------------------------------------------------
    # 本地服务探测与跨平台拉起
    # ---------------------------------------------------------
    def is_local_ready(self) -> bool:
        try:
            with httpx.Client(timeout=2.5, trust_env=False) as client:
                r = client.get(f"{self.local_url}/")
                return r.status_code < 500
        except Exception:
            return False

    def _resolve_local_solver_dir(self) -> Optional[Path]:
        cands: list[Path] = []
        env_dir = os.environ.get("AUTO_FACTORY_LOCAL_SOLVER_DIR", "").strip()
        if env_dir:
            cands.append(Path(os.path.expanduser(env_dir)))
        if os.name == "nt" and self.windows_dir:
            cands.append(Path(os.path.expanduser(self.windows_dir)))
        elif os.name != "nt" and self.mac_dir:
            cands.append(Path(os.path.expanduser(self.mac_dir)))

        for parent in [self.search_root] + list(self.search_root.parents)[:5]:
            cands.append(parent / "cf本地打码" / "cf-clearance-scraper-main")
            cands.append(parent / "cf-clearance-scraper-main")
            cands.append(parent / "shared" / "cf-clearance-scraper-main")

        for cand in cands:
            if cand.is_dir():
                return cand.resolve()
        return None

    def _build_start_command(self, solver_dir: Path) -> Optional[list[str]]:
        entry = "start.js" if (solver_dir / "start.js").is_file() else ("index.js" if (solver_dir / "index.js").is_file() else "")
        node_flags = ["--max-old-space-size=4096", "--expose-gc"] if entry == "start.js" else []
        if os.name == "nt":
            rt_node = solver_dir / "runtime" / "node.exe"
            if rt_node.is_file() and entry:
                return [str(rt_node), *node_flags, entry]
            sys_node = shutil.which("node")
            if sys_node and entry:
                return [sys_node, *node_flags, entry]
            bat = solver_dir / "启动.bat"
            if bat.is_file():
                return ["cmd", "/c", str(bat)]
            return None

        node_bin = None
        for cand in ("/opt/homebrew/bin/node", "/usr/local/bin/node", shutil.which("node")):
            if cand and Path(cand).is_file():
                node_bin = cand
                break
        if node_bin and entry:
            return [node_bin, *node_flags, entry]
        return None

    def _spawn_local_process(self, solver_dir: Path, cmd: list[str]) -> subprocess.Popen[Any]:
        parsed = urllib.parse.urlsplit(self.local_url)
        port = str(parsed.port or 3000)
        env = os.environ.copy()
        # 确保 Mac launchd 后台或 Windows 便携 Node 环境下子进程 PATH 包含 node 所在目录
        extra_paths: list[str] = []
        if cmd and Path(cmd[0]).is_file():
            extra_paths.append(str(Path(cmd[0]).resolve().parent))
        if os.name != "nt":
            extra_paths.extend(["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
        if extra_paths:
            cur_path = env.get("PATH", "")
            env["PATH"] = os.pathsep.join(extra_paths + ([cur_path] if cur_path else []))

        env["PORT"] = port
        env.setdefault("NODE_ENV", "production")
        env.setdefault("OPEN_MONITOR", "false")
        env.setdefault("CORS_ALLOWED_ORIGINS", "local")
        # 覆盖 start.js 默认的手机 UA/视口，与桌面业务脚本 UA 保持一致防 Turnstile 低分
        env.setdefault(
            "TURNSTILE_UA",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        )
        env.setdefault("TURNSTILE_LANG", "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7")
        env.setdefault("TURNSTILE_VIEWPORT_WIDTH", "1920")
        env.setdefault("TURNSTILE_VIEWPORT_HEIGHT", "1080")
        env.setdefault("TURNSTILE_DEVICE_SCALE", "1")

        kwargs: dict[str, Any] = {
            "cwd": str(solver_dir),
            "env": env,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        return subprocess.Popen(cmd, **kwargs)

    def _ensure_watchdog_running(self) -> None:
        if self._watchdog_thread and self._watchdog_thread.is_alive():
            return
        self._stop_watchdog.clear()
        self._watchdog_thread = threading.Thread(target=self._watchdog_loop, daemon=True, name="SolverIdleWatchdog")
        self._watchdog_thread.start()

    def _watchdog_loop(self) -> None:
        while not self._stop_watchdog.is_set() and not self._closed:
            self._stop_watchdog.wait(self.watchdog_interval_seconds)
            if self._stop_watchdog.is_set() or self._closed:
                break
            if self.idle_shutdown_seconds <= 0:
                continue
            self._maybe_shutdown_if_idle()

    def _maybe_shutdown_if_idle(self) -> bool:
        with self._lock:
            state = self._prune_dead_leases(self._read_runtime())
            if not state.get("managed_by_factory") or not state.get("pid"):
                self._write_runtime(state)
                return False
            last_ts = max(float(state.get("last_activity_ts") or 0.0), self._last_activity_ts)
            if last_ts <= 0 or (time.time() - last_ts) < self.idle_shutdown_seconds:
                self._write_runtime(state)
                return False
            target_pid = int(state["pid"])
            state["pid"] = None
            state["managed_by_factory"] = False
            state.get("leases", {}).pop(self._lease_id, None)
            self._lease_active = False
            self._managed_pid = None
            self._managed_proc = None
            self._write_runtime(state)

        terminate_process_tree(target_pid)
        if self.logger:
            self.logger.info(f"本地打码服务空闲超过 {int(self.idle_shutdown_seconds)} 秒，已自动关闭释放内存")
        return True

    def ensure_local_running(self, wait_seconds: int = 90) -> bool:
        """确保本地打码可用：若外部已运行则仅登记只读复用；否则按需拉起并建租约。"""
        with self._lock:
            if self.is_local_ready():
                state = self._prune_dead_leases(self._read_runtime())
                if state.get("managed_by_factory") and state.get("pid") and is_pid_alive(int(state["pid"])):
                    self._lease_active = True
                    self._managed_pid = int(state["pid"])
                    state["leases"][self._lease_id] = {"pid": os.getpid(), "ts": time.time()}
                    state["last_activity_ts"] = time.time()
                    self._write_runtime(state)
                    self._ensure_watchdog_running()
                else:
                    self._external_instance = True
                self._last_activity_ts = time.time()
                return True

            if not self.auto_start:
                return False

            solver_dir = self._resolve_local_solver_dir()
            if solver_dir is None:
                return False
            cmd = self._build_start_command(solver_dir)
            if not cmd:
                return False

            if self.logger:
                self.logger.info(f"按需拉起本地打码服务: {solver_dir}")
            try:
                proc = self._spawn_local_process(solver_dir, cmd)
            except Exception as exc:
                if self.logger:
                    self.logger.warn(f"拉起本地打码服务失败: {exc}")
                return False

            self._managed_proc = proc
            self._managed_pid = int(proc.pid)
            self._lease_active = True
            self._external_instance = False
            now = time.time()
            self._last_activity_ts = now

            state = self._prune_dead_leases(self._read_runtime())
            state["pid"] = self._managed_pid
            state["managed_by_factory"] = True
            state["last_activity_ts"] = now
            state["leases"][self._lease_id] = {"pid": os.getpid(), "ts": now}
            self._write_runtime(state)

            deadline = time.time() + max(5, wait_seconds)
            while time.time() < deadline:
                if proc.poll() is not None:
                    break
                if self.is_local_ready():
                    self.touch_activity()
                    self._ensure_watchdog_running()
                    if self.logger:
                        self.logger.ok(f"本地打码服务已就绪 ({self.local_url})")
                    return True
                time.sleep(0.5)

            # 启动超时则回收半成品进程
            self._shutdown_managed_locked(force_kill=True)
            return False

    def _shutdown_managed_locked(self, force_kill: bool = False) -> None:
        state = self._prune_dead_leases(self._read_runtime())
        state.get("leases", {}).pop(self._lease_id, None)
        self._lease_active = False

        remaining_alive = bool(state.get("leases"))
        managed = bool(state.get("managed_by_factory"))
        target_pid = state.get("pid") or self._managed_pid

        should_stop = (not remaining_alive and managed and bool(target_pid)) or (force_kill and self._managed_proc is not None)
        if should_stop and target_pid:
            state["pid"] = None
            state["managed_by_factory"] = False
            self._write_runtime(state)
            terminate_process_tree(int(target_pid))
            self._managed_proc = None
            self._managed_pid = None
        else:
            self._write_runtime(state)

    def close(self) -> None:
        """任务退出时释放自身租约；若无其他任务使用且由工厂托管则关闭本地打码服务。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stop_watchdog.set()
            if self._external_instance:
                return
            if self.shutdown_on_exit:
                self._shutdown_managed_locked(force_kill=False)

    # ---------------------------------------------------------
    # 打码求解接口（local + 云端兜底）
    # ---------------------------------------------------------
    def solve_turnstile(
        self,
        website_url: str,
        website_key: str,
        action: str = "",
        user_agent: str = "",
        proxy_url: Optional[str] = None,
        retries: Optional[int] = None,
    ) -> Optional[str]:
        if not self.enabled:
            return None
        tries = max(1, int(retries if retries is not None else self.retries))

        for prov in self.providers:
            if prov in ("local", "localsolver"):
                tok = self._try_local_turnstile(website_url, website_key, action, user_agent, proxy_url, tries)
                if tok:
                    return tok
            elif prov == "2captcha" and self.twocaptcha_key:
                tok = self._solve_2captcha(website_url, website_key, proxy_url)
                if tok:
                    return tok
            elif prov == "yescaptcha" and self.yescaptcha_key:
                tok = self._solve_yescaptcha(website_url, website_key)
                if tok:
                    return tok
            elif prov == "capsolver" and self.capsolver_key:
                tok = self._solve_capsolver(website_url, website_key, action)
                if tok:
                    return tok
        return None

    def _try_local_turnstile(
        self,
        website_url: str,
        website_key: str,
        action: str,
        user_agent: str,
        proxy_url: Optional[str],
        tries: int,
    ) -> Optional[str]:
        for attempt in range(tries):
            if not self.ensure_local_running():
                return None
            self.touch_activity()
            payload: dict[str, Any] = {
                "type": self.local_type,
                "websiteUrl": website_url,
                "websiteKey": website_key,
            }
            if action:
                payload["action"] = action
            if self.match_ua and user_agent:
                payload["userAgent"] = user_agent
            if self.pass_proxy and proxy_url:
                payload["proxy"] = proxy_url
            try:
                with httpx.Client(timeout=min(self.timeout_seconds, 120.0), trust_env=False) as client:
                    resp = client.post(self.local_url, json=payload)
                    self.touch_activity()
                    if resp.status_code == 200:
                        body = resp.json()
                        if isinstance(body, dict) and body.get("code") not in (None, 200):
                            if self.logger and attempt == tries - 1:
                                self.logger.warn(f"本地打码返回错误: {body.get('message') or body.get('code')}")
                            continue
                        tok = extract_turnstile_token(body)
                        if tok:
                            return tok
            except Exception as exc:
                if self.logger and attempt == tries - 1:
                    self.logger.warn(f"本地打码请求异常: {exc}")
            time.sleep(0.8)
        return None

    def solve_cf_clearance(
        self,
        website_url: str,
        *,
        user_agent: str = "",
        proxy_url: Optional[str] = None,
        force_refresh: bool = False,
    ) -> tuple[str, str]:
        """Single-Flight 求解全站 Cloudflare 5秒盾 `cf_clearance` Cookie。"""
        if not self.enabled:
            return "", ""
        if not force_refresh:
            cached_ck, cached_ua = self.cf_clearance.get_cached()
            if cached_ck:
                return cached_ck, cached_ua
        else:
            self.cf_clearance.invalidate()

        prev_ck, _ = self.cf_clearance.get_cached()

        def _fetch() -> tuple[str, str]:
            if not self.ensure_local_running():
                return "", ""
            self.touch_activity()
            payload: dict[str, Any] = {
                "type": "cfclearance",
                "websiteUrl": website_url,
            }
            if self.match_ua and user_agent:
                payload["userAgent"] = user_agent
            if self.pass_proxy and proxy_url:
                payload["proxy"] = proxy_url
            try:
                with httpx.Client(timeout=min(self.timeout_seconds, 120.0), trust_env=False) as client:
                    resp = client.post(self.local_url, json=payload)
                    self.touch_activity()
                    if resp.status_code == 200:
                        data = resp.json()
                        ck = ""
                        if isinstance(data, dict):
                            ck = str(data.get("cf_clearance") or "")
                            if not ck and isinstance(data.get("cookies"), dict):
                                ck = str(data["cookies"].get("cf_clearance") or "")
                        ua_out = str((data.get("userAgent") if isinstance(data, dict) else "") or user_agent)
                        if ck:
                            return ck, ua_out
            except Exception:
                pass
            return "", ""

        return self.cf_clearance.refresh_single_flight(prev_ck, _fetch)

    def _solve_2captcha(self, website_url: str, website_key: str, proxy_url: Optional[str]) -> Optional[str]:
        data: dict[str, Any] = {
            "key": self.twocaptcha_key,
            "method": "turnstile",
            "sitekey": website_key,
            "pageurl": website_url,
            "json": 1,
        }
        if self.twocaptcha_pass_proxy and proxy_url:
            stripped = proxy_url.split("://", 1)[-1]
            data["proxyType"] = "HTTP"
            if "@" in stripped:
                auth, host = stripped.rsplit("@", 1)
                data["proxy"] = host
                if ":" in auth:
                    u, pw = auth.split(":", 1)
                    data["proxyUser"] = u
                    data["proxyPassword"] = pw
            else:
                data["proxy"] = stripped
        try:
            with httpx.Client(timeout=30.0, trust_env=False) as client:
                r = client.post("https://2captcha.com/in.php", data=data).json()
                if int(r.get("status", 0)) != 1:
                    return None
                tid = r["request"]
                deadline = time.time() + self.timeout_seconds
                while time.time() < deadline:
                    time.sleep(5.0)
                    rr = client.get(
                        "https://2captcha.com/res.php",
                        params={"key": self.twocaptcha_key, "action": "get", "id": tid, "json": 1},
                    ).json()
                    if int(rr.get("status", 0)) == 1:
                        return str(rr["request"])
                    if rr.get("request") not in ("CAPCHA_NOT_READY", "CAPTCHA_NOT_READY"):
                        return None
        except Exception:
            pass
        return None

    def _solve_yescaptcha(self, website_url: str, website_key: str) -> Optional[str]:
        try:
            task = {
                "type": "TurnstileTaskProxyless",
                "websiteURL": website_url,
                "websiteKey": website_key,
            }
            with httpx.Client(timeout=30.0, trust_env=False) as client:
                r = client.post(
                    "https://api.yescaptcha.com/createTask",
                    json={"clientKey": self.yescaptcha_key, "task": task},
                ).json()
                tid = r.get("taskId")
                if not tid:
                    return None
                deadline = time.time() + self.timeout_seconds
                while time.time() < deadline:
                    time.sleep(3.0)
                    res = client.post(
                        "https://api.yescaptcha.com/getTaskResult",
                        json={"clientKey": self.yescaptcha_key, "taskId": tid},
                    ).json()
                    if res.get("status") == "ready":
                        return extract_turnstile_token(res.get("solution", {}))
                    if res.get("errorId"):
                        return None
        except Exception:
            pass
        return None

    def _solve_capsolver(self, website_url: str, website_key: str, action: str = "") -> Optional[str]:
        try:
            task: dict[str, Any] = {
                "type": "AntiTurnstileTaskProxyLess",
                "websiteURL": website_url,
                "websiteKey": website_key,
            }
            if action:
                task["metadata"] = {"action": action}
            with httpx.Client(timeout=30.0, trust_env=False) as client:
                r = client.post(
                    "https://api.capsolver.com/createTask",
                    json={"clientKey": self.capsolver_key, "task": task},
                ).json()
                task_id = r.get("taskId")
                if not task_id:
                    return None
                deadline = time.time() + self.timeout_seconds
                while time.time() < deadline:
                    time.sleep(2.5)
                    res = client.post(
                        "https://api.capsolver.com/getTaskResult",
                        json={"clientKey": self.capsolver_key, "taskId": task_id},
                    ).json()
                    if res.get("status") == "ready":
                        return extract_turnstile_token(res.get("solution", {}))
                    if res.get("errorId"):
                        return None
        except Exception:
            pass
        return None
