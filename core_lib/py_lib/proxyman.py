# -*- coding: utf-8 -*-
"""
终极三模式代理管理器与网络健康滑动窗口监控 (lib/proxyman.py)
============================================================
融合来源：
- Elysium (lib/proxyman.py)：两段式启动探活（TCP 0.5s + 真 HTTPS 出口探测）、
  跨进程分级坏端口黑名单（首次失败 5 分钟 / 连续失败 30 分钟 / 保底 8 端口 / >80% 失败防误杀）、
  连续 N 个账号出口全挂自动熔断 (breaker_threshold)。
- JoinCare / 4D / DOW：代理.json 配置结构、{session}/{sid}/{sticky} 粘性会话模板、
  时间戳+随机 hex 唯一会话号生成（500 账号 500 唯一出口）、worker_capacity 并发自动收敛。
- 通用Web3母版 (core/network_health.py)：滑动窗口网络异常监控与自动冷却。
"""
from __future__ import annotations

import collections
import json
import math
import os
import random
import secrets
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Optional

import httpx


from .config_loader import default_proxy_config


def choose_fallback_stride(length: int) -> int:
    """按黄金比例选择与端口池长度互质的跨段步长，一步跳出连续坏段（如同一机房连续 BGP 故障）。"""
    n = int(length or 0)
    if n <= 2:
        return 1
    stride = max(2, int(round(n * 0.61803398875)))
    if stride >= n:
        stride = n - 1
    while stride > 1 and math.gcd(stride, n) != 1:
        stride -= 1
    return max(1, stride)


def create_default_proxy_json(desensitized: bool = True) -> dict:
    """生成标准的 proxy.json 配置模板（支持直连 / 本地端口池 / 动态住宅代理三模式）。"""
    return default_proxy_config(desensitized=desensitized)


def _parse_ports_spec(spec: Any) -> list[int]:
    """解析端口配置，支持 [7000, 7001] 或 '7000-7095,7100'。"""
    if isinstance(spec, list):
        return sorted({int(p) for p in spec if str(p).isdigit()})
    ports: set[int] = set()
    for part in str(spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            if a.strip().isdigit() and b.strip().isdigit():
                lo, hi = int(a.strip()), int(b.strip())
                if lo > hi:
                    lo, hi = hi, lo
                ports.update(range(lo, hi + 1))
        elif part.isdigit():
            ports.add(int(part))
    return sorted(ports)


class ProxyRuntime:
    """
    三模式代理运行时管理器：
    - direct: 本机直连
    - local_pool: 本地端口池（TCP + HTTPS 两段探活 + 跨进程黑名单 + 坏端口冷却）
    - dynamic: 远程住宅粘性代理（每账号独立会话号 + 跨进程会话持久化 + 失败自动换出口）
    """

    def __init__(
        self,
        project_dir: str | Path,
        config_filename: str = "代理.json",
        logger: Any = None,
        *,
        config_dict: Optional[dict[str, Any]] = None,
        paths: Any = None,
    ):
        self.project_dir = Path(project_dir)
        self.paths = paths
        self._explicit_cfg = config_dict
        if paths is not None and getattr(paths, "proxy_json", None) is not None:
            self.config_path = Path(paths.proxy_json)
            self.data_dir = Path(paths.data_dir)
        else:
            cand_v2 = self.project_dir / "config" / "proxy.json"
            self.config_path = cand_v2 if cand_v2.exists() else (self.project_dir / config_filename)
            self.data_dir = self.project_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.blacklist_file = self.data_dir / "proxy_blacklist.json"
        self.sessions_file = self.data_dir / "proxy_sessions.json"
        self.logger = logger
        self._lock = threading.RLock()

        self.cfg = dict(config_dict) if isinstance(config_dict, dict) else self._load_or_init_config()
        self.mode = str(self.cfg.get("mode", "direct")).strip().lower()
        self.rotate_tries = int(self.cfg.get("rotate_tries", 5))
        self.breaker_threshold = int(self.cfg.get("breaker_threshold", 5))

        # 熔断状态：连续多少个账号出口完全不可用
        self._consecutive_account_failures = 0
        self._circuit_broken = False

        # local_pool 状态（懒加载探活，避免进菜单即阻塞）
        self._all_ports: list[int] = []
        self._healthy_ports: list[int] = []
        self._pool_initialized = False
        self._ports_file_mtime: float = 0.0
        self._ports_file_checked_at: float = 0.0
        self._cooldown_until: dict[int, float] = {}
        self._account_port_map: dict[int, int] = {}

        # dynamic 状态
        self._sessions: dict[str, dict[str, Any]] = self._load_sessions()

    def _read_ports_file(self) -> Optional[tuple[list[int], float]]:
        """可选读取 Clash 同步脚本产出的 live_clash_ports.json（支持显式路径与 Mac 共享目录自动探测）。"""
        lp = self.cfg.get("local_pool", {}) or {}
        candidates: list[Path] = []
        raw_path = str(lp.get("ports_file") or "").strip()
        if raw_path:
            candidates.append(Path(raw_path).expanduser())
        elif lp.get("auto_detect_ports_file", True):
            env_ports = str(os.environ.get("LOCAL_POOL_PORTS_FILE") or "").strip()
            if env_ports:
                candidates.append(Path(env_ports).expanduser())
            shared_dir = str(os.environ.get("AUTO_FACTORY_SHARED_DIR") or "").strip()
            if shared_dir:
                p_shared = Path(shared_dir).expanduser()
                candidates.append(p_shared / "live_clash_ports.json")
                # AUTO_FACTORY_SHARED_DIR 通常指向 shared/projects/<id>，向上两级即 shared/
                candidates.append(p_shared.parent.parent / "live_clash_ports.json")

        for p in candidates:
            if not p.is_file():
                continue
            try:
                mtime = p.stat().st_mtime
                data = json.loads(p.read_text(encoding="utf-8"))
                raw_ports = data.get("ports") if isinstance(data, dict) else data
                ports = _parse_ports_spec(raw_ports)
                if ports:
                    return (ports, mtime)
            except Exception:
                continue
        return None

    def _ensure_pool_initialized(self) -> None:
        if self.mode != "local_pool":
            return
        with self._lock:
            if not self._pool_initialized:
                self._init_local_pool()
                self._pool_initialized = True
                self._ports_file_checked_at = time.time()
                return
            # 若配置了 ports_file，每 60 秒检查一次 mtime 变化以实现常驻热刷新
            now = time.time()
            if now - self._ports_file_checked_at >= 60.0:
                self._ports_file_checked_at = now
                loaded = self._read_ports_file()
                if loaded and loaded[1] > self._ports_file_mtime:
                    ports, mtime = loaded
                    self._ports_file_mtime = mtime
                    self._all_ports = list(ports)
                    self._healthy_ports = list(ports)
                    if self.logger:
                        self.logger.info(f"local_pool 已从 ports_file 热刷新端口池：{len(ports)} 个端口")

    def _load_or_init_config(self) -> dict:
        if not self.config_path.exists():
            default_cfg = create_default_proxy_json(desensitized=True)
            try:
                with open(self.config_path, "w", encoding="utf-8") as f:
                    json.dump(default_cfg, f, ensure_ascii=False, indent=2)
            except OSError:
                pass
            return default_cfg
        try:
            with open(self.config_path, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:
            return create_default_proxy_json(desensitized=True)

    # ---------------------------------------------------------
    # local_pool 两段探活与分级黑名单 (移植自 Elysium)
    # ---------------------------------------------------------
    def _load_blacklist(self) -> dict[str, dict]:
        if not self.blacklist_file.exists():
            return {}
        try:
            with open(self.blacklist_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            now = time.time()
            return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("until", 0) > now}
        except Exception:
            return {}

    def _save_blacklist(self, bl: dict[str, dict]) -> None:
        tmp = self.blacklist_file.with_suffix(".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(bl, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.blacklist_file)
        except OSError:
            pass

    def _init_local_pool(self) -> None:
        lp = self.cfg.get("local_pool", {}) or {}
        host = str(lp.get("host", "127.0.0.1")).strip()
        loaded = self._read_ports_file()
        if loaded:
            self._all_ports, self._ports_file_mtime = loaded
        else:
            self._all_ports = _parse_ports_spec(lp.get("ports", "7000-7195"))
        if not self._all_ports:
            self._all_ports = list(range(7000, 7196))

        bl = self._load_blacklist()
        # 如果全部端口都在黑名单里，触发自愈清空黑名单
        candidates = [p for p in self._all_ports if str(p) not in bl]
        if not candidates:
            bl = {}
            self._save_blacklist(bl)
            candidates = list(self._all_ports)

        if not lp.get("check_ports", True):
            self._healthy_ports = candidates
            return

        # 第一段：TCP 探活 (0.5s)
        conn_timeout = float(lp.get("connect_timeout", 0.5))
        tcp_ok: list[int] = []

        def _probe_tcp(port: int) -> Optional[int]:
            try:
                with socket.create_connection((host, port), timeout=conn_timeout):
                    return port
            except OSError:
                return None

        with ThreadPoolExecutor(max_workers=min(48, max(1, len(candidates)))) as ex:
            for res in ex.map(_probe_tcp, candidates):
                if res is not None:
                    tcp_ok.append(res)
        tcp_ok.sort()

        if not tcp_ok or not lp.get("probe_egress", True):
            self._healthy_ports = tcp_ok
            return

        # 第二段：真 HTTPS 出口探活（防端口监听但上游 TLS 已死）
        probe_url = str(lp.get("probe_url", "http://www.gstatic.com/generate_204"))
        probe_timeout = float(lp.get("probe_timeout", 6.0))
        probe_conc = int(lp.get("probe_concurrency", 16))
        first_ttl = int(lp.get("blacklist_first_ttl", 300))
        second_ttl = int(lp.get("blacklist_ttl", 1800))
        floor = int(lp.get("blacklist_floor", 8))

        egress_ok: list[int] = []
        egress_bad: list[int] = []

        def _probe_https(port: int) -> tuple[int, bool]:
            proxy_url = f"http://{host}:{port}"
            try:
                with httpx.Client(proxy=proxy_url, timeout=probe_timeout, trust_env=False) as client:
                    r = client.get(probe_url)
                    return port, (r.status_code in (200, 204))
            except Exception:
                return port, False

        with ThreadPoolExecutor(max_workers=min(probe_conc, max(1, len(tcp_ok)))) as ex:
            for port, ok in ex.map(_probe_https, tcp_ok):
                if ok:
                    egress_ok.append(port)
                else:
                    egress_bad.append(port)

        # 安全阀：如果探活失败率 > 80%，说明探活目标域名本身不可达，不拉黑任何端口
        if len(tcp_ok) > 0 and (len(egress_bad) / len(tcp_ok)) > 0.8:
            if self.logger:
                self.logger.warn(f"local_pool 出口探活失败率过高 ({len(egress_bad)}/{len(tcp_ok)})，疑似探测源不可达，保留全部 TCP 端口")
            self._healthy_ports = sorted(tcp_ok)
            return

        # 写入分级黑名单（遵守 floor 保底数量）
        now = time.time()
        remaining_count = len(egress_ok)
        for bad_port in egress_bad:
            if remaining_count < floor:
                egress_ok.append(bad_port)
                remaining_count += 1
                continue
            key = str(bad_port)
            prev_fails = int(bl.get(key, {}).get("fails", 0)) + 1
            ttl = first_ttl if prev_fails == 1 else second_ttl
            bl[key] = {"until": now + ttl, "fails": prev_fails, "updated": int(now)}

        self._save_blacklist(bl)
        self._healthy_ports = sorted(egress_ok)
        if self.logger:
            self.logger.info(f"local_pool 探活完成：健康端口 {len(self._healthy_ports)}/{len(self._all_ports)} 个")

    # ---------------------------------------------------------
    # dynamic 粘性会话管理 (移植自 JC / QMS / Elysium)
    # ---------------------------------------------------------
    def _load_sessions(self) -> dict[str, dict[str, Any]]:
        if not self.sessions_file.exists():
            return {}
        try:
            with open(self.sessions_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            now = time.time()
            return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("exp", 0) > now}
        except Exception:
            return {}

    def _save_sessions(self) -> None:
        tmp = self.sessions_file.with_suffix(".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._sessions, f, ensure_ascii=False)
            os.replace(tmp, self.sessions_file)
        except OSError:
            pass

    def _new_session_id(self, style: str = "random") -> str:
        """生成全局唯一会话号：毫秒时间戳后 8 位 + 4 字节随机 hex，500 账号零碰撞。"""
        if str(style).lower() == "numeric":
            return str(random.randint(10000000, 99999999))
        ts_part = str(int(time.time() * 1000))[-8:]
        return f"{ts_part}{secrets.token_hex(4)}"

    def _get_or_create_session(self, account_index: int, force_new: bool = False) -> str:
        dyn = self.cfg.get("dynamic", {}) or {}
        sticky_min = int(dyn.get("sticky_minutes", 120))
        style = str(dyn.get("session_style", "random"))
        key = str(account_index)
        now = time.time()
        with self._lock:
            entry = self._sessions.get(key)
            if not force_new and entry and entry.get("exp", 0) > now:
                return str(entry["sid"])
            sid = self._new_session_id(style)
            self._sessions[key] = {"sid": sid, "exp": now + sticky_min * 60}
            self._save_sessions()
            return sid

    # ---------------------------------------------------------
    # 对外统一接口：获取代理 / 换出口 / 并发容量 / 熔断判定
    # ---------------------------------------------------------
    def get_proxy_url(self, account_index: int = 1) -> Optional[str]:
        """根据当前模式返回指定账号的代理 URL（direct 返回 None）。"""
        if self.mode == "direct":
            return None

        if self.mode == "local_pool":
            self._ensure_pool_initialized()
            lp = self.cfg.get("local_pool", {}) or {}
            host = str(lp.get("host", "127.0.0.1")).strip()
            with self._lock:
                now = time.time()
                avail = [p for p in self._healthy_ports if self._cooldown_until.get(p, 0) <= now]
                if not avail:
                    avail = list(self._healthy_ports) or list(self._all_ports)
                if not avail:
                    return None
                port = self._account_port_map.get(account_index)
                if port not in avail:
                    port = avail[(max(1, account_index) - 1) % len(avail)]
                    self._account_port_map[account_index] = port
                return f"http://{host}:{port}"

        if self.mode == "dynamic":
            dyn = self.cfg.get("dynamic", {}) or {}
            host = str(dyn.get("host", "")).strip()
            if not host or "YOUR_PROXY_HOST" in host:
                return None
            scheme = str(dyn.get("scheme", "http")).strip() or "http"
            user_tpl = str(dyn.get("username", "")).strip()
            pwd = str(dyn.get("password", "")).strip()
            sticky = str(dyn.get("sticky_minutes", 120))
            sid = self._get_or_create_session(account_index, force_new=False)
            user = (
                user_tpl.replace("{session}", sid)
                .replace("{session_id}", sid)
                .replace("{sid}", sid)
                .replace("{sticky}", sticky)
            )
            return f"{scheme}://{user}:{pwd}@{host}"

        return None

    def rotate(self, account_index: int = 1) -> Optional[str]:
        """当账号遇到 429 / SSL EOF / 连接超时时调用，立刻为该账号跨段切换新出口。"""
        if self.mode == "local_pool":
            self._ensure_pool_initialized()
            lp = self.cfg.get("local_pool", {}) or {}
            cooldown = float(lp.get("node_cooldown_seconds", lp.get("cooldown", 120)))
            with self._lock:
                old_port = self._account_port_map.pop(account_index, None)
                if old_port is not None:
                    self._cooldown_until[old_port] = time.time() + cooldown
                now = time.time()
                pool = list(self._healthy_ports)
                if pool:
                    n = len(pool)
                    stride = choose_fallback_stride(n)
                    start_idx = pool.index(old_port) if old_port in pool else ((max(1, account_index) - 1) % n)
                    chosen: Optional[int] = None
                    for step in range(1, n + 1):
                        cand = pool[(start_idx + step * stride) % n]
                        if cand != old_port and self._cooldown_until.get(cand, 0) <= now:
                            chosen = cand
                            break
                    if chosen is None and n > 1:
                        cand = pool[(start_idx + stride) % n]
                        chosen = cand if cand != old_port else pool[(start_idx + 1) % n]
                    elif chosen is None:
                        chosen = pool[0]
                    self._account_port_map[account_index] = chosen
            return self.get_proxy_url(account_index)

        if self.mode == "dynamic":
            self._get_or_create_session(account_index, force_new=True)
            return self.get_proxy_url(account_index)

        return None

    def worker_capacity(self, requested_workers: int) -> int:
        """在 local_pool 模式下将并发线程数收敛到健康节点数以内，防止多账号挤同一端口。"""
        if self.mode == "local_pool":
            self._ensure_pool_initialized()
            if self._healthy_ports:
                return max(1, min(int(requested_workers), len(self._healthy_ports)))
        return max(1, int(requested_workers))

    def record_account_connectivity(self, ok: bool) -> bool:
        """
        记录账号出口连通性，用于触发代理整体熔断（连续 N 个账号全部换出口失败则熔断）。
        返回 True 表示触发了熔断。
        """
        with self._lock:
            if ok:
                self._consecutive_account_failures = 0
                return False
            self._consecutive_account_failures += 1
            if self._consecutive_account_failures >= self.breaker_threshold:
                self._circuit_broken = True
            return self._circuit_broken

    @property
    def is_circuit_broken(self) -> bool:
        return self._circuit_broken

    def describe(self) -> str:
        if self.mode == "direct":
            return "direct (本机直连)"
        if self.mode == "local_pool":
            if not self._pool_initialized:
                lp = self.cfg.get("local_pool", {}) or {}
                return f"local_pool ({lp.get('host', '127.0.0.1')}:{lp.get('ports', '7000-7195')}, 按需探活)"
            return f"local_pool (健康节点 {len(self._healthy_ports)}/{len(self._all_ports)})"
        if self.mode == "dynamic":
            dyn = self.cfg.get("dynamic", {}) or {}
            return f"dynamic ({dyn.get('host', '未配置')}, sticky={dyn.get('sticky_minutes', 120)}m)"
        return self.mode


# =========================================================
# 滑动窗口网络健康监控器 (来自 脚本模版/network_health.py)
# =========================================================
class NetworkHealthMonitor:
    """统计最近 window_size 次请求的网络错误率，超过阈值时自动触发全局冷却或告警回调。"""

    def __init__(
        self,
        window_size: int = 20,
        error_rate_threshold: float = 0.6,
        cooldown_seconds: float = 15.0,
        on_unhealthy_callback: Optional[Callable[[], None]] = None,
    ):
        self.window_size = max(5, window_size)
        self.error_rate_threshold = error_rate_threshold
        self.cooldown_seconds = cooldown_seconds
        self.on_unhealthy_callback = on_unhealthy_callback
        self._window: collections.deque[bool] = collections.deque(maxlen=self.window_size)
        self._lock = threading.Lock()
        self._last_cooldown_ts = 0.0

    def record(self, success: bool) -> bool:
        """记录一次请求成功(True)或网络异常(False)。若触发健康告警返回 True。"""
        trigger = False
        with self._lock:
            self._window.append(bool(success))
            if len(self._window) >= self.window_size:
                failures = sum(1 for x in self._window if not x)
                rate = failures / len(self._window)
                now = time.time()
                if rate >= self.error_rate_threshold and (now - self._last_cooldown_ts) > self.cooldown_seconds:
                    self._last_cooldown_ts = now
                    self._window.clear()
                    trigger = True
        if trigger and self.on_unhealthy_callback:
            try:
                self.on_unhealthy_callback()
            except Exception:
                pass
        return trigger
