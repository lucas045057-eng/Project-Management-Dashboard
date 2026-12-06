#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Auto-Factory 独立脚本代理池构建、热重载与三路体检工具 (proxy_pool/sync_pool.py)
================================================================================
核心目标（双核物理隔离 · 100% 机场无关）：
1. 独立后台 mihomo-pool 进程专供脚本使用（不开 TUN、不改系统代理、不占 7897/9097），
   彻底与桌面 Clash Verge Rev（日常上网 / Google Antigravity）物理隔离；
2. 订阅来源完全配置化（位于本机私有 pool_config.json，支持随时替换任意机场 URL 或多机场拼池）；
3. 自动过滤提示/无效节点，为每个节点映射独立本地端口（默认 7000+），并创建免 TUN 的
   动态住宅代理回环转发隧道（127.0.0.1:13010 / 13011 -> 经脚本池故障转移组直达住宅网关）；
4. 自动保留所有源订阅中的 dns.nameserver-policy（兼容带私有 DoH 的机场）；
5. 写入前强制调用 `mihomo-pool -t` 校验，校验通过后通过 127.0.0.1:19097 热重载，
   再并发探活导出仅含活节点的 live_clash_ports.json。

常用命令：
  python sync_pool.py                  # 拉取订阅 -> 校验 -> 热重载 -> 探活导出 live_clash_ports.json
  python sync_pool.py --no-download    # 仅使用本地缓存/回退 YAML 重建与探活
  python sync_pool.py --probe-only     # 仅探活当前监听端口并刷新 live_clash_ports.json
  python sync_pool.py --check          # 三路实测体检（桌面 Clash / 独立脚本池 / 13010 住宅出口）
"""
from __future__ import annotations

import argparse
import concurrent.futures
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

import yaml

# 默认排除的非业务/提示/受限节点关键词
DEFAULT_EXCLUDE_PATTERNS = [
    r"剩余流量",
    r"距离下次重置",
    r"套餐到期",
    r"导航页",
    r"官网",
    r"重置",
    r"流量",
    r"到期",
    r"公告",
    r"客服",
    r"下载专用",
    r"免费",
    r"俄罗斯",
    r"乌克兰",
    r"Russia",
    r"Ukraine",
]

HK_PATTERN = re.compile(r"(香港|HK|Hong\s*Kong)", re.IGNORECASE)
CLI_GROUP_FALLBACK = "🔗 CLI 故障转移"
POOL_GROUP_AUTO = "♻️ 池内自动测速"


class FlowDict(dict):
    """将单个节点或 listener 字典序列化为紧凑单行 YAML。"""


class PoolYamlDumper(yaml.SafeDumper):
    """自定义 YAML Dumper：禁用锚点并修正缩进。"""

    def ignore_aliases(self, data: Any) -> bool:
        return True

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> Any:
        return super().increase_indent(flow, False)


PoolYamlDumper.add_representer(
    FlowDict,
    lambda dumper, data: dumper.represent_mapping("tag:yaml.org,2002:map", data.items(), flow_style=True),
)


def default_pool_home() -> Path:
    """返回本机独立代理池的私有工作目录（绝不位于 Git 仓库内）。"""
    if os.name == "nt":
        return Path.home() / ".autofactory_pool"
    return Path.home() / ".config" / "autofactory_pool"


def _make_ssl_context() -> ssl.SSLContext:
    """优先使用 certifi 根证书，兼容 macOS Python 3.13 环境。"""
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _log(msg: str, log_file: Optional[Path] = None) -> None:
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    if log_file is not None:
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            lines: list[str] = []
            if log_file.is_file():
                lines = log_file.read_text(encoding="utf-8", errors="ignore").splitlines()
            lines.append(line)
            log_file.write_text("\n".join(lines[-200:]) + "\n", encoding="utf-8")
        except OSError:
            pass


def _download_subscription(url: str, timeout: int = 25, use_system_proxy: bool = False) -> bytes:
    """拉取远程 Clash YAML 订阅内容。"""
    headers = {
        "User-Agent": "clash-verge/v2.2.3",
        "Accept": "*/*",
    }
    req = urllib.request.Request(url, headers=headers, method="GET")
    handlers: list[Any] = [urllib.request.HTTPSHandler(context=_make_ssl_context())]
    if not use_system_proxy:
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    with opener.open(req, timeout=timeout) as resp:
        data = resp.read(16 * 1024 * 1024)
        if not data:
            raise ValueError("订阅返回空内容")
        return data


def _load_yaml_bytes(raw: bytes, label: str) -> dict[str, Any]:
    parsed = yaml.safe_load(raw.decode("utf-8", errors="replace"))
    if not isinstance(parsed, dict):
        raise ValueError(f"订阅内容不是合法 Clash YAML 字典: {label}")
    return parsed


def load_source_yaml(
    src: dict[str, Any],
    cache_dir: Path,
    *,
    allow_download: bool = True,
    log_file: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """按优先级加载单个订阅源：远程拉取（失败自动回退）-> 本地回退文件 -> 历史缓存。"""
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(src.get("name") or "src"))
    url = str(src.get("subscription_url") or "").strip()
    fallback_path = str(src.get("local_yaml_fallback") or "").strip()
    cache_file = cache_dir / f"sub_{name}.yaml"
    cache_dir.mkdir(parents=True, exist_ok=True)

    # 1. 尝试远程拉取（先直连，直连失败若允许再试系统代理）
    if allow_download and url:
        last_err: Optional[Exception] = None
        for use_sys_proxy in (False, True):
            try:
                raw = _download_subscription(url, timeout=25, use_system_proxy=use_sys_proxy)
                doc = _load_yaml_bytes(raw, name)
                if not doc.get("proxies"):
                    raise ValueError("订阅内 proxies 列表为空")
                tmp = cache_file.with_suffix(".yaml.tmp")
                tmp.write_bytes(raw)
                os.replace(tmp, cache_file)
                _log(
                    f"订阅 [{name}] 远程拉取成功 ({len(doc.get('proxies') or [])} 个原始节点, "
                    f"{'系统代理' if use_sys_proxy else '直连'})",
                    log_file,
                )
                return doc
            except Exception as exc:
                last_err = exc
        _log(f"⚠️ 订阅 [{name}] 远程拉取失败，尝试回退本地文件: {last_err}", log_file)

    # 2. 回退到指定本地 YAML（如 Clash Verge 已缓存文件）
    if fallback_path:
        fp = Path(fallback_path).expanduser()
        if fp.is_file():
            try:
                doc = _load_yaml_bytes(fp.read_bytes(), str(fp))
                if doc.get("proxies"):
                    _log(f"订阅 [{name}] 使用本地文件: {fp.name} ({len(doc['proxies'])} 个原始节点)", log_file)
                    return doc
            except Exception as exc:
                _log(f"⚠️ 订阅 [{name}] 本地文件解析失败 ({fp}): {exc}", log_file)

    # 3. 回退到上一次成功缓存
    if cache_file.is_file():
        try:
            doc = _load_yaml_bytes(cache_file.read_bytes(), str(cache_file))
            if doc.get("proxies"):
                _log(f"订阅 [{name}] 使用历史缓存: {cache_file.name}", log_file)
                return doc
        except Exception as exc:
            _log(f"⚠️ 订阅 [{name}] 历史缓存损坏: {exc}", log_file)

    _log(f"❌ 订阅 [{name}] 无任何可用数据", log_file)
    return None


def build_pool_config(
    source_docs: list[tuple[dict[str, Any], dict[str, Any]]],
    cfg: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """根据多个源订阅与配置构建纯净无 TUN 的 mihomo-pool.yaml 字典。

    返回值: (mihomo_config_dict, port_entries)
      其中 port_entries 每项包含 {"port": int, "proxy": str, "server": str, "source": str}
    """
    raw_excludes = cfg.get("exclude_patterns") or DEFAULT_EXCLUDE_PATTERNS
    exclude_re = re.compile("|".join(f"(?:{p})" for p in raw_excludes), re.IGNORECASE) if raw_excludes else None

    port_start = int(cfg.get("port_start", 7000))
    port_end = int(cfg.get("port_end", 7195))
    controller = str(cfg.get("controller") or "127.0.0.1:19097").strip()
    secret = str(cfg.get("controller_secret") or "").strip()

    proxies: list[FlowDict] = []
    port_entries: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    merged_ns_policy: dict[str, Any] = {}
    extra_nameservers: list[str] = []

    for src_meta, doc in source_docs:
        prefix = str(src_meta.get("prefix") or "")
        src_name = str(src_meta.get("name") or "pool")

        # 无损保留源订阅中的私有 DNS 策略（仅保留域名/通配符条目，剔除依赖外部 rule-providers 的 rule-set:/geosite: 避免 mihomo -t 失败）
        src_dns = doc.get("dns")
        if isinstance(src_dns, dict):
            ns_pol = src_dns.get("nameserver-policy")
            if isinstance(ns_pol, dict):
                for k, v in ns_pol.items():
                    k_low = str(k).lower()
                    if "rule-set:" in k_low or "geosite:" in k_low:
                        continue
                    if k not in merged_ns_policy:
                        merged_ns_policy[k] = v
            # 若源订阅在 nameserver 里声明了私有 DoH（非公共 DoH），也作为兜底保留在末尾
            for ns in src_dns.get("nameserver") or []:
                if isinstance(ns, str) and ns.startswith("https://") and ns not in extra_nameservers:
                    if not any(pub in ns for pub in ("alidns.com", "doh.pub", "223.5.5.5", "223.6.6.6", "119.29.29.29")):
                        extra_nameservers.append(ns)

        for raw_p in doc.get("proxies") or []:
            if not isinstance(raw_p, dict) or not raw_p.get("name"):
                continue
            raw_name = str(raw_p["name"]).strip()
            if exclude_re and exclude_re.search(raw_name):
                continue

            full_name = f"{prefix}{raw_name}"
            if full_name in seen_names:
                idx = 2
                while f"{full_name} #{idx}" in seen_names:
                    idx += 1
                full_name = f"{full_name} #{idx}"
            seen_names.add(full_name)

            node = FlowDict(raw_p)
            node["name"] = full_name
            proxies.append(node)

            port = port_start + len(port_entries)
            if port <= port_end:
                port_entries.append(
                    {
                        "port": port,
                        "proxy": full_name,
                        "server": str(raw_p.get("server") or ""),
                        "source": src_name,
                    }
                )

    if not proxies:
        raise RuntimeError("未提取到任何有效代理节点，拒绝写入空配置")

    all_node_names = [str(p["name"]) for p in proxies]
    non_hk_names = [n for n in all_node_names if not HK_PATTERN.search(n)]
    cli_candidates = non_hk_names if non_hk_names else all_node_names

    proxy_groups = [
        {
            "name": CLI_GROUP_FALLBACK,
            "type": "fallback",
            "proxies": cli_candidates,
            "url": "http://www.gstatic.com/generate_204",
            "interval": 180,
            "lazy": False,
        },
        {
            "name": POOL_GROUP_AUTO,
            "type": "url-test",
            "proxies": cli_candidates,
            "url": "http://www.gstatic.com/generate_204",
            "interval": 300,
            "tolerance": 120,
            "lazy": True,
        },
    ]

    listeners: list[FlowDict] = []
    for idx, entry in enumerate(port_entries):
        listeners.append(
            FlowDict(
                {
                    "name": f"pool-{idx:04d}",
                    "type": "mixed",
                    "listen": "127.0.0.1",
                    "port": entry["port"],
                    "proxy": entry["proxy"],
                }
            )
        )

    # 添加免 TUN 的本地回环隧道转发（如 127.0.0.1:23010 -> us.example-resi.com:3010）
    for t in cfg.get("tunnels") or []:
        t_port = int(t["listen_port"])
        t_target = str(t["target"]).strip()
        t_name = str(t.get("name") or f"tunnel-{t_port}").strip()
        t_proxy = str(t.get("proxy") or CLI_GROUP_FALLBACK).strip()
        listeners.append(
            FlowDict(
                {
                    "name": t_name,
                    "type": "tunnel",
                    "listen": "127.0.0.1",
                    "port": t_port,
                    "network": ["tcp"],
                    "target": t_target,
                    "proxy": t_proxy,
                }
            )
        )

    # 纯内部 DNS 解析配置：绝不监听任何本地端口，绝不开 fake-ip / TUN
    dns_cfg: dict[str, Any] = {
        "enable": True,
        "ipv6": False,
        "enhanced-mode": "redir-host",
        "default-nameserver": ["223.5.5.5", "119.29.29.29", "223.6.6.6"],
        "nameserver": [
            "https://dns.alidns.com/dns-query",
            "https://doh.pub/dns-query",
            *extra_nameservers[:4],
        ],
    }
    if merged_ns_policy:
        dns_cfg["nameserver-policy"] = merged_ns_policy

    mihomo_cfg: dict[str, Any] = {
        "mode": "rule",
        "allow-lan": False,
        "bind-address": "127.0.0.1",
        "log-level": "warning",
        "ipv6": False,
        "unified-delay": True,
        "tcp-concurrent": True,
        "external-controller": controller,
        "tun": {"enable": False},
        "dns": dns_cfg,
        "listeners": listeners,
        "proxies": proxies,
        "proxy-groups": proxy_groups,
        "rules": ["MATCH,DIRECT"],
    }
    if secret:
        mihomo_cfg["secret"] = secret

    return mihomo_cfg, port_entries


def _no_window_subprocess_kwargs() -> dict[str, Any]:
    """在 Windows 下隐藏子进程控制台窗口，防止 pythonw 定时任务闪现黑框。"""
    if os.name == "nt":
        flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if flag:
            return {"creationflags": flag}
    return {}


def validate_mihomo_config(binary: Path, config_dir: Path, yaml_path: Path) -> None:
    """调用 `mihomo-pool -t` 做内核级配置合法性校验。"""
    res = subprocess.run(
        [str(binary), "-t", "-d", str(config_dir), "-f", str(yaml_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        **_no_window_subprocess_kwargs(),
    )
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()
        raise RuntimeError(f"mihomo-pool 配置校验失败 (rc={res.returncode}): {detail}")


def reload_mihomo_controller(controller: str, secret: str, yaml_path: Path) -> bool:
    """通过 mihomo REST API 热重载配置，避免重启进程造成端口短暂中断。"""
    url = f"http://{controller}/configs?force=true"
    payload = json.dumps({"path": str(yaml_path.resolve())}, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    req = urllib.request.Request(url, data=payload, headers=headers, method="PUT")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=8) as resp:
            return resp.status in (200, 204)
    except Exception:
        return False


def _probe_single_port(port: int, probe_url: str, timeout: float) -> tuple[int, bool, float]:
    """对单个本地 mixed 端口进行 HTTP 代理端到端探活（返回 200/204 视为可用）。"""
    t0 = time.perf_counter()
    parsed = urlsplit(probe_url)
    host = parsed.hostname or "www.gstatic.com"
    target_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        if parsed.scheme == "https":
            conn.set_tunnel(host, target_port)
            # 对 HTTPConnection 走 plain HTTP 更轻快；这里直接发代理绝对 URI
            conn.request("GET", f"http://{host}{path}", headers={"Host": host, "Connection": "close"})
        else:
            conn.request("GET", probe_url, headers={"Host": host, "Connection": "close"})
        resp = conn.getresponse()
        resp.read(128)
        ok = resp.status in (200, 204)
        return port, ok, round((time.perf_counter() - t0) * 1000, 1)
    except Exception:
        return port, False, round((time.perf_counter() - t0) * 1000, 1)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def probe_and_export_ports(
    port_entries: list[dict[str, Any]],
    cfg: dict[str, Any],
    log_file: Optional[Path] = None,
) -> tuple[list[int], dict[str, Any]]:
    """并发探活全部端口，仅导出真实连通的活端口到 live_clash_ports.json 与 port_map.json。"""
    probe_url = str(cfg.get("probe_url") or "http://www.gstatic.com/generate_204")
    probe_timeout = float(cfg.get("probe_timeout", 4.5))
    probe_workers = max(1, min(int(cfg.get("probe_workers", 24)), 48))

    live_ports: list[int] = []
    live_map: dict[str, str] = {}
    latency_ms: dict[str, float] = {}
    entry_by_port = {int(e["port"]): e for e in port_entries}

    with concurrent.futures.ThreadPoolExecutor(max_workers=probe_workers) as pool:
        futs = [pool.submit(_probe_single_port, int(e["port"]), probe_url, probe_timeout) for e in port_entries]
        for fut in concurrent.futures.as_completed(futs):
            port, ok, ms = fut.result()
            if ok:
                live_ports.append(port)
                live_map[str(port)] = entry_by_port[port]["proxy"]
                latency_ms[str(port)] = ms

    live_ports.sort()
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    live_payload = {
        "updated_at": now_iso,
        "source": "mihomo-pool",
        "total_listeners": len(port_entries),
        "live_count": len(live_ports),
        "ports": live_ports,
        "port_map": {str(p): live_map[str(p)] for p in live_ports},
        "latency_ms": {str(p): latency_ms[str(p)] for p in live_ports},
    }

    # 原子写入 live_clash_ports.json（避免脚本并发读取半截 JSON）
    for out_key, payload in (
        ("live_ports_output", live_payload),
        (
            "port_map_output",
            {
                "updated_at": now_iso,
                "source": "mihomo-pool",
                "ports": {str(e["port"]): e["proxy"] for e in port_entries},
            },
        ),
    ):
        out_raw = str(cfg.get(out_key) or "").strip()
        if not out_raw:
            continue
        out_path = Path(out_raw).expanduser()
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = out_path.with_suffix(out_path.suffix + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, out_path)
        except OSError as exc:
            _log(f"⚠️ 写入 {out_path} 失败: {exc}", log_file)

    _log(f"探活完成：{len(live_ports)} / {len(port_entries)} 个独立池端口可用", log_file)
    return live_ports, live_payload


def _fetch_ip_via_proxy(proxy_url: str, timeout: float = 8.0) -> tuple[bool, str]:
    """通过指定 HTTP 代理查询公网出口 IP（绕开系统环境变量代理）。"""
    req = urllib.request.Request("http://api.ipify.org/?format=json", headers={"User-Agent": "curl/8.0"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read(4096).decode("utf-8", errors="replace"))
            return True, str(data.get("ip") or data)
    except Exception as exc:
        return False, str(exc)


def _check_tcp(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def run_three_way_check(cfg: dict[str, Any], pool_home: Path) -> int:
    """三路隔离体检：桌面 Clash (A组) / 独立脚本池 (7000+) / 动态住宅回环隧道 (13010/13011)。"""
    print("=" * 64)
    print("  🔍 Auto-Factory 双核物理隔离 · 三路出口实测体检")
    print("=" * 64)

    # 1. 桌面 Clash Verge (7897)
    desk_port = int(cfg.get("desktop_clash_port", 7897))
    if _check_tcp("127.0.0.1", desk_port):
        ok, info = _fetch_ip_via_proxy(f"http://127.0.0.1:{desk_port}", timeout=8.0)
        print(f"[1] 桌面 Clash Verge (127.0.0.1:{desk_port}) -> {'✅ IP: ' + info if ok else '❌ 失败: ' + info}")
    else:
        print(f"[1] 桌面 Clash Verge (127.0.0.1:{desk_port}) -> ⚠️ 端口未监听")

    # 2. 独立后台脚本池 mihomo-pool
    ctrl = str(cfg.get("controller") or "127.0.0.1:19097")
    c_host, c_port = ctrl.split(":")
    ctrl_ok = _check_tcp(c_host, int(c_port))
    print(f"[2] 独立池控制器 ({ctrl}) -> {'✅ 在线' if ctrl_ok else '❌ 离线'}")

    live_path_raw = str(cfg.get("live_ports_output") or "").strip()
    sample_ports: list[int] = []
    if live_path_raw and Path(live_path_raw).expanduser().is_file():
        live_doc = json.loads(Path(live_path_raw).expanduser().read_text(encoding="utf-8"))
        ports = live_doc.get("ports") or []
        print(f"    活节点台账 ({Path(live_path_raw).name}): {len(ports)} / {live_doc.get('total_listeners', '?')} 可用")
        sample_ports = [int(p) for p in ports[:3]]
    else:
        sample_ports = [int(cfg.get("port_start", 7000))]

    for p in sample_ports:
        ok, info = _fetch_ip_via_proxy(f"http://127.0.0.1:{p}", timeout=8.0)
        print(f"    池端口 127.0.0.1:{p} -> {'✅ IP: ' + info if ok else '❌ 失败: ' + info}")

    # 3. 免 TUN 住宅代理转发隧道（23010 / 23011）
    tunnels = cfg.get("tunnels") or []
    repo_root = Path(__file__).resolve().parent.parent
    resi_proxy_candidates: list[Path] = []
    env_resi_cfg = os.environ.get("RESI_PROXY_JSON", "").strip()
    if env_resi_cfg:
        resi_proxy_candidates.append(Path(env_resi_cfg).expanduser())
    if (repo_root / "projects").is_dir():
        resi_proxy_candidates.extend(sorted((repo_root / "projects").glob("*/config/proxy.json")))
    shared_projects = Path.home() / "auto-factory" / "shared" / "projects"
    if shared_projects.is_dir():
        resi_proxy_candidates.extend(sorted(shared_projects.glob("*/config/proxy.json")))
    creds_by_port: dict[int, tuple[str, str]] = {}
    for cand in resi_proxy_candidates:
        if cand.is_file():
            try:
                sp = json.loads(cand.read_text(encoding="utf-8"))
                for key, default_port in (("verify_endpoint", 23010), ("endpoint", 23011)):
                    raw_ep = str(sp.get(key) or "")
                    parts = raw_ep.split(":")
                    if len(parts) >= 4:
                        ep_port = int(parts[1]) if parts[0] == "127.0.0.1" else default_port
                        creds_by_port[ep_port] = (parts[2], ":".join(parts[3:]))
                break
            except Exception:
                pass

    for t in tunnels:
        t_port = int(t["listen_port"])
        t_target = str(t["target"])
        tcp_ok = _check_tcp("127.0.0.1", t_port)
        if not tcp_ok:
            print(f"[3] 住宅隧道 127.0.0.1:{t_port} -> {t_target} -> ❌ 端口未监听")
            continue
        if t_port in creds_by_port:
            u, pw = creds_by_port[t_port]
            ok, info = _fetch_ip_via_proxy(f"http://{u}:{pw}@127.0.0.1:{t_port}", timeout=12.0)
            print(f"[3] 住宅隧道 127.0.0.1:{t_port} -> {t_target} -> {'✅ 住宅出口 IP: ' + info if ok else '❌ 认证/连通失败: ' + info}")
        else:
            print(f"[3] 住宅隧道 127.0.0.1:{t_port} -> {t_target} -> ✅ TCP 监听正常（未提供测试账密）")

    print("=" * 64)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass

    parser = argparse.ArgumentParser(description="Auto-Factory 独立 mihomo-pool 同步与体检工具")
    parser.add_argument("--home", type=Path, default=default_pool_home(), help="独立池私有目录")
    parser.add_argument("--config", type=Path, default=None, help="pool_config.json 路径")
    parser.add_argument("--no-download", action="store_true", help="跳过远程下载，仅用本地缓存重建")
    parser.add_argument("--probe-only", action="store_true", help="仅对现有配置执行端口探活")
    parser.add_argument("--check", action="store_true", help="执行三路出口体检")
    args = parser.parse_args(argv)

    pool_home = args.home.expanduser().resolve()
    cfg_path = (args.config.expanduser().resolve() if args.config else (pool_home / "pool_config.json"))
    log_file = pool_home / "logs" / "sync_pool.log"

    if not cfg_path.is_file():
        print(f"❌ 找不到配置文件: {cfg_path}")
        return 2

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    if args.check:
        return run_three_way_check(cfg, pool_home)

    config_dir = pool_home / "config"
    cache_dir = pool_home / "cache"
    config_dir.mkdir(parents=True, exist_ok=True)
    yaml_path = config_dir / "pool.yaml"

    binary_name = "mihomo-pool.exe" if os.name == "nt" else "mihomo-pool"
    binary_path = Path(cfg.get("binary_path") or (pool_home / "bin" / binary_name)).expanduser()

    if args.probe_only:
        if not yaml_path.is_file():
            _log(f"❌ 找不到现有配置 {yaml_path}，请先执行完整同步", log_file)
            return 2
        doc = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
        port_entries = [
            {"port": int(x["port"]), "proxy": str(x["proxy"]), "server": "", "source": "existing"}
            for x in (doc.get("listeners") or [])
            if isinstance(x, dict) and x.get("type") == "mixed" and "port" in x
        ]
        probe_and_export_ports(port_entries, cfg, log_file=log_file)
        return 0

    sources = cfg.get("sources") or []
    loaded: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for src in sources:
        if src.get("enabled", True) is False:
            continue
        doc = load_source_yaml(src, cache_dir, allow_download=not args.no_download, log_file=log_file)
        if doc is not None:
            loaded.append((src, doc))

    if not loaded:
        _log("❌ 没有任何订阅源可用，保留现有 pool.yaml 不变", log_file)
        return 1

    mihomo_cfg, port_entries = build_pool_config(loaded, cfg)
    tmp_yaml = config_dir / "pool.yaml.tmp"
    yaml_text = yaml.dump(
        mihomo_cfg,
        Dumper=PoolYamlDumper,
        allow_unicode=True,
        sort_keys=False,
        width=4096,
    )
    tmp_yaml.write_text(yaml_text, encoding="utf-8")

    # 严格内核校验后再原子替换
    if binary_path.is_file():
        validate_mihomo_config(binary_path, config_dir, tmp_yaml)
        _log(f"✅ 内核校验通过: {binary_path.name} -t ({len(port_entries)} 个池端口)", log_file)
    else:
        _log(f"⚠️ 未找到内核文件 {binary_path}，跳过 -t 校验", log_file)

    if yaml_path.is_file():
        shutil.copy2(yaml_path, config_dir / "pool.yaml.bak")
    os.replace(tmp_yaml, yaml_path)

    # 尝试热重载正在运行的 mihomo-pool；Windows 下若离线则尝试通过计划任务自愈拉起
    ctrl = str(cfg.get("controller") or "127.0.0.1:19097")
    secret = str(cfg.get("controller_secret") or "")
    if reload_mihomo_controller(ctrl, secret, yaml_path):
        _log(f"✅ 已通过 {ctrl} 热重载 mihomo-pool 配置（零停机）", log_file)
        time.sleep(1.5)
        probe_and_export_ports(port_entries, cfg, log_file=log_file)
    else:
        if os.name == "nt":
            try:
                subprocess.run(
                    ["schtasks", "/run", "/tn", "AutoFactoryMihomoPool"],
                    capture_output=True,
                    timeout=10,
                    **_no_window_subprocess_kwargs(),
                )
                time.sleep(2.5)
                if reload_mihomo_controller(ctrl, secret, yaml_path):
                    _log(f"✅ 已通过计划任务自愈拉起并加载 mihomo-pool ({ctrl})", log_file)
                    time.sleep(1.0)
                    probe_and_export_ports(port_entries, cfg, log_file=log_file)
                    return 0
            except Exception:
                pass
        _log(f"ℹ️ mihomo-pool 控制器 ({ctrl}) 尚未启动，已生成 {yaml_path} 等待守护进程拉起", log_file)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
