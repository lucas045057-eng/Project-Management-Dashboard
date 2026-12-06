# 双核物理隔离代理架构部署指南（Windows / macOS 通用 · 含 AI Agent 自动配置规范）

> **适用人群**：同时需要 **日常办公/AI 工具（如 Google Antigravity / Gemini / Claude）极致稳定**、**多账号大流量自动化脚本低成本并发**、以及 **强风控项目按需使用动态住宅代理** 的开发者。  
> **使用方式**：你可以直接将本文档交给你的 AI Agent（如 Antigravity / Claude Code / Codex / Cursor），按文末 **「第七章：AI Agent 自动化部署指令」** 让它自动探测你的本机环境并一键完成部署与三路实测验收。  
> **核心优势**：零额外软件费用（直接复用 Clash Verge Rev 自带 `mihomo` 内核）、**100% 机场无关**（换机场/换 VPS/换动态住宅商仅改 1 行配置）、**不开 TUN 也能连动态住宅代理**、支持 Windows 与 macOS。

---

## 一、这套架构解决什么痛点？

很多跑自动化脚本的同学常被以下 4 个问题折磨：
1. **日常上网 / AI 工具频繁断流**：把日常代理和脚本几百个本地端口池塞进同一个 Clash Verge 内核，高并发探活或定时重载订阅会直接掐断 TUN 虚拟网卡和 AI 长连接；
2. **双订阅硬合并频繁炸配置**：把“贵且稳的日常机场 A”和“便宜量大的脚本机场 B”硬拼进一个 YAML，两家 DNS 策略与规则互相打架；
3. **动态住宅代理既贵又连不上**：
   - 全项目走动态住宅太烧钱；
   - 不开 TUN 时用国内宽带直连住宅网关，往往被住宅商拒接（`forbidden ip not supported`）；
   - 开了日常机场 A 的 TUN 后，机场 A 又常审计屏蔽住宅网关的非常规端口（如 `3010`）。
4. **订阅里有死节点**：脚本频繁撞到不通的节点导致大面积超时。

### 治本方案：**双核物理隔离 + 三层按需分流**

```mermaid
flowchart LR
    subgraph Human["1. 日常办公层（极致稳定 · 永不重载）"]
        AI["AI 工具 / 浏览器 / IDE"] -->|"系统代理 7897 或 TUN"| CV["桌面 Clash Verge Rev<br/>只装原版日常订阅 (机场 A 或独享 VPS)<br/>仅需 Script.js 放行 mihomo-pool 直连"]
        CV --> NetA["日常稳定节点"]
    end

    subgraph Pool["2. 独立后台脚本池层（物理隔离 · 无界面）"]
        Bulk["大流量常规脚本"] -->|"127.0.0.1:7000+ (回环 · 不进 TUN)"| M2["独立后台进程 mihomo-pool<br/>不开 TUN · 不占 7897/9097<br/>控制口 127.0.0.1:19097 · 仅吃脚本订阅 B"]
        Risk["强风控核心 API"] -->|"127.0.0.1:23010 / 23011<br/>(回环 · 100% 绕过 TUN)"| M2
        M2 -->|"命中 PROCESS-NAME DIRECT<br/>零套娃直连出站"| NetB["便宜脚本机场 B (自动故障转移)"]
        NetB -->|"7000+ 独立活端口"| Target1["常规项目目标站"]
        NetB -->|"23010/23011 回环隧道"| Resi["动态住宅网关 (如 us.resi.example:3010)<br/>纯净住宅 IP 出口"]
    end
```

### 流量归属总表（端口即渠道，绝不串账）

| 流量方向 | 访问入口 | 消耗哪家流量 | 依赖桌面 TUN 吗？ |
| :--- | :--- | :--- | :---: |
| **日常办公 / AI 工具** | 桌面 Clash Verge（`127.0.0.1:7897` / TUN） | 只花 **日常机场 A / 独享 VPS** | 随你习惯（开不开均可） |
| **大流量常规脚本 / 打码浏览器** | `127.0.0.1:7000 ~ 7195`（`live_clash_ports.json`） | 只花 **便宜脚本机场 B** | ❌ 不依赖 |
| **强风控项目登录/提交核心 API** | `127.0.0.1:23010` / `23011`（回环转发隧道） | 经 B 跳板直达 **动态住宅商**（仅耗几 KB API 流量） | ❌ 不依赖（开了也能 100% 绕过 A 组拦截） |
| **内网 / Cloudflare Tunnel 等** | 直连 | 本地宽带（0 代理费） | 规则顶部直连放行 |

---

## 二、实战沉淀的 6 条硬核避坑铁律（Agent 必须遵守）

1. **进程改名 + 顶置 `DIRECT` 防 TUN 套娃**：
   - 将 Clash Verge 自带的 `verge-mihomo(.exe)` **复制并改名**为 `mihomo-pool(.exe)` 放在本机独立目录；
   - 在桌面 Clash Verge 的全局扩展脚本 `Script.js` 规则**最顶部**加入 `PROCESS-NAME,mihomo-pool.exe,DIRECT`（Windows）和 `PROCESS-NAME,mihomo-pool,DIRECT`（macOS），防止开启 TUN 时把后台脚本池吸进日常机场形成“A 套 B 套娃”。
2. **动态住宅转发端口统一用 `23010 / 23011`，避开 `13010`**：
   - Windows 常见品牌软件（如华硕 `ArmouryCrate.Service.exe`）会默认占用 `13010`，且需删除桌面 Clash Verge `Script.js` 中旧的隧道监听注入，把 `23010 / 23011` 完全交给独立 `mihomo-pool` 独占。
3. **独立内核“三不开”原则**：
   - `mihomo-pool` 的 `pool.yaml` 必须满足：**不开 TUN**（`tun: {enable: false}`）、**不开系统混合端口**（不写 `mixed-port`/`port`/`socks-port`）、**不开本地 DNS 监听端口**（`dns` 用 `enhanced-mode: redir-host` 且不写 `listen`），外部控制口独立设为 `127.0.0.1:19097`。
4. **自动继承源订阅私有 DNS 策略**：
   - 不少便宜机场节点域名依赖自带的私有 DoH（`dns.nameserver-policy`）。构建脚本必须**自动提取并无损保留**所有订阅源中的 `nameserver-policy`，换任何机场都能开箱即通。
5. **macOS 修改 Clash Verge `profiles.yaml` 前必须先彻底退出进程**：
   - macOS 上 `Clash Verge.app` 仅关窗口或温和 `quit` 时可能把内存旧配置写回覆盖磁盘；必须先 `pkill` 确认 `clash-verge` 与 `verge-mihomo` 彻底退出后，再切换 `profiles.yaml` 并重新启动应用。
6. **守护进程脱离终端生命周期 + 代码侧 `trust_env = False`**：
   - Windows 上切勿仅用临时终端 `Start-Process` 裸起，必须通过 **Windows 任务计划程序** 配合隐藏 `wscript.exe` 启动，并在定时同步脚本中加入断线自动拉起自愈；macOS 使用双 `LaunchAgent`（`mihomo-pool` `KeepAlive` 常驻 + `pool-sync` 定时热重载）。
   - Python 脚本使用 `requests.Session()` / `httpx.Client()` 时必须显式设置 `trust_env = False`，避免操作系统 HTTP 代理（`7897`）静默覆盖代码指定的 `7000+` 或 `23010` 代理。

---

## 三、目录结构与私有配置模板

> **安全红线**：包含机场订阅 URL、代理账密的 `pool_config.json` **严禁提交到 Git 仓库或分享给他人**，必须存放在本机用户私有目录：
> - **Windows 私有目录**：`%USERPROFILE%\.autofactory_pool\`
> - **macOS 私有目录**：`~/.config/autofactory_pool/`（文件权限 `600`）

目录布局：
```text
<POOL_HOME>/
├── bin/
│   └── mihomo-pool(.exe)        # 从 Clash Verge 安装目录复制并改名的内核
├── config/
│   └── pool.yaml                # 由 sync_pool.py 自动生成并经 -t 校验
├── cache/                       # 订阅拉取缓存（远程失败时自动平滑回退）
├── logs/                        # 内核与同步日志
├── pool_config.json             # 【私有】订阅链接与隧道映射配置
└── sync_pool.py                 # 跨平台通用构建、热重载、探活与三路体检脚本
```

### `pool_config.json` 标准模板

```json
{
  "sources": [
    {
      "name": "script_airport_1",
      "prefix": "B | ",
      "enabled": true,
      "subscription_url": "https://替换为你的便宜脚本机场Clash订阅链接",
      "local_yaml_fallback": ""
    }
  ],
  "port_start": 7000,
  "port_end": 7195,
  "desktop_clash_port": 7897,
  "controller": "127.0.0.1:19097",
  "controller_secret": "",
  "tunnels": [
    {
      "name": "resi-us",
      "listen_port": 23010,
      "target": "us.example-resi.com:3010"
    },
    {
      "name": "resi-sg",
      "listen_port": 23011,
      "target": "sg.example-resi.com:3010"
    }
  ],
  "live_ports_output": "<替换为项目读取的 live_clash_ports.json 绝对路径>",
  "port_map_output": "<替换为 port_map.json 绝对路径>",
  "probe_url": "http://www.gstatic.com/generate_204",
  "probe_timeout": 4.5,
  "probe_workers": 24,
  "resi_test_credentials": {
    "23010": "",
    "23011": ""
  }
}
```
> **说明**：
> - `sources` 是数组，支持填 1 家便宜机场，也支持同时填多家自动合并成更大的脚本池；
> - `local_yaml_fallback` 可选填 Clash Verge `profiles/<uid>.yaml` 作为离线兜底；
> - `tunnels` 可按你的动态住宅代理商实际网关增删（若不需要动态住宅，可留空数组 `[]`）；
> - `resi_test_credentials` 仅用于 `--check` 体检（格式 `"user:pass"`，留空则只测 TCP 端口监听）。

---

## 四、核心工具脚本 `sync_pool.py`（跨平台通用完整版）

前置 Python 依赖仅需 `PyYAML`（`pip install pyyaml`；macOS 建议同时 `pip install certifi`）：

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
独立脚本代理池构建、热重载、并发探活与三路体检工具 (sync_pool.py)
跨 Windows / macOS 通用，100% 机场无关。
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
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

import yaml

DEFAULT_EXCLUDE_PATTERNS = [
    r"剩余流量", r"距离下次重置", r"套餐到期", r"导航页", r"官网",
    r"重置", r"流量", r"到期", r"公告", r"客服", r"下载专用", r"免费",
    r"俄罗斯", r"乌克兰", r"Russia", r"Ukraine",
]
HK_PATTERN = re.compile(r"(香港|HK|Hong\s*Kong)", re.IGNORECASE)
CLI_GROUP_FALLBACK = "🔗 住宅中转故障转移"
POOL_GROUP_AUTO = "♻️ 池内自动测速"


class FlowDict(dict):
    """单行 YAML 紧凑序列化字典。"""


class PoolYamlDumper(yaml.SafeDumper):
    def ignore_aliases(self, data: Any) -> bool:
        return True

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> Any:
        return super().increase_indent(flow, False)


PoolYamlDumper.add_representer(
    FlowDict,
    lambda d, data: d.represent_mapping("tag:yaml.org,2002:map", data.items(), flow_style=True),
)


def default_pool_home() -> Path:
    return (Path.home() / ".autofactory_pool") if os.name == "nt" else (Path.home() / ".config" / "autofactory_pool")


def _make_ssl_context() -> ssl.SSLContext:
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
            lines = log_file.read_text(encoding="utf-8", errors="ignore").splitlines() if log_file.is_file() else []
            lines.append(line)
            log_file.write_text("\n".join(lines[-200:]) + "\n", encoding="utf-8")
        except OSError:
            pass


def _download_subscription(url: str, timeout: int = 25, use_system_proxy: bool = False) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "clash-verge/v2.2.3", "Accept": "*/*"})
    handlers: list[Any] = [urllib.request.HTTPSHandler(context=_make_ssl_context())]
    if not use_system_proxy:
        handlers.append(urllib.request.ProxyHandler({}))
    with urllib.request.build_opener(*handlers).open(req, timeout=timeout) as resp:
        data = resp.read(16 * 1024 * 1024)
        if not data:
            raise ValueError("订阅返回空内容")
        return data


def _load_yaml_bytes(raw: bytes, label: str) -> dict[str, Any]:
    parsed = yaml.safe_load(raw.decode("utf-8", errors="replace"))
    if not isinstance(parsed, dict):
        raise ValueError(f"非合法 Clash YAML: {label}")
    return parsed


def load_source_yaml(src: dict[str, Any], cache_dir: Path, *, allow_download: bool = True, log_file: Optional[Path] = None) -> Optional[dict[str, Any]]:
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(src.get("name") or "src"))
    url = str(src.get("subscription_url") or "").strip()
    fallback_path = str(src.get("local_yaml_fallback") or "").strip()
    cache_file = cache_dir / f"sub_{name}.yaml"
    cache_dir.mkdir(parents=True, exist_ok=True)

    if allow_download and url:
        last_err: Optional[Exception] = None
        for use_sys in (False, True):
            try:
                raw = _download_subscription(url, use_system_proxy=use_sys)
                doc = _load_yaml_bytes(raw, name)
                if not doc.get("proxies"):
                    raise ValueError("proxies 为空")
                tmp = cache_file.with_suffix(".yaml.tmp")
                tmp.write_bytes(raw)
                os.replace(tmp, cache_file)
                _log(f"订阅 [{name}] 远程拉取成功 ({len(doc['proxies'])} 节点, {'代理' if use_sys else '直连'})", log_file)
                return doc
            except Exception as exc:
                last_err = exc
        _log(f"⚠️ 订阅 [{name}] 远程拉取失败，尝试回退: {last_err}", log_file)

    for cand in (Path(fallback_path).expanduser() if fallback_path else None, cache_file):
        if cand and cand.is_file():
            try:
                doc = _load_yaml_bytes(cand.read_bytes(), str(cand))
                if doc.get("proxies"):
                    _log(f"订阅 [{name}] 使用本地回退/缓存: {cand.name}", log_file)
                    return doc
            except Exception as exc:
                _log(f"⚠️ 读取回退文件失败 ({cand}): {exc}", log_file)
    return None


def build_pool_config(source_docs: list[tuple[dict[str, Any], dict[str, Any]]], cfg: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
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
    extra_ns: list[str] = []

    for src_meta, doc in source_docs:
        prefix = str(src_meta.get("prefix") or "")
        src_dns = doc.get("dns")
        if isinstance(src_dns, dict):
            if isinstance(src_dns.get("nameserver-policy"), dict):
                for k, v in src_dns["nameserver-policy"].items():
                    merged_ns_policy.setdefault(k, v)
            for ns in src_dns.get("nameserver") or []:
                if isinstance(ns, str) and ns.startswith("https://") and ns not in extra_ns:
                    if not any(pub in ns for pub in ("alidns.com", "doh.pub", "223.5.5.5", "223.6.6.6", "119.29.29.29")):
                        extra_ns.append(ns)

        for raw_p in doc.get("proxies") or []:
            if not isinstance(raw_p, dict) or not raw_p.get("name"):
                continue
            raw_name = str(raw_p["name"]).strip()
            if exclude_re and exclude_re.search(raw_name):
                continue
            full_name = f"{prefix}{raw_name}"
            if full_name in seen_names:
                i = 2
                while f"{full_name} #{i}" in seen_names:
                    i += 1
                full_name = f"{full_name} #{i}"
            seen_names.add(full_name)
            node = FlowDict(raw_p)
            node["name"] = full_name
            proxies.append(node)
            port = port_start + len(port_entries)
            if port <= port_end:
                port_entries.append({"port": port, "proxy": full_name})

    if not proxies:
        raise RuntimeError("未提取到任何有效代理节点")

    all_names = [str(p["name"]) for p in proxies]
    non_hk = [n for n in all_names if not HK_PATTERN.search(n)]
    candidates = non_hk or all_names

    proxy_groups = [
        {"name": CLI_GROUP_FALLBACK, "type": "fallback", "proxies": candidates, "url": "http://www.gstatic.com/generate_204", "interval": 180, "lazy": False},
        {"name": POOL_GROUP_AUTO, "type": "url-test", "proxies": candidates, "url": "http://www.gstatic.com/generate_204", "interval": 300, "tolerance": 120, "lazy": True},
    ]

    listeners: list[FlowDict] = [
        FlowDict({"name": f"pool-{idx:04d}", "type": "mixed", "listen": "127.0.0.1", "port": e["port"], "proxy": e["proxy"]})
        for idx, e in enumerate(port_entries)
    ]
    for t in cfg.get("tunnels") or []:
        listeners.append(
            FlowDict({
                "name": str(t.get("name") or f"tunnel-{t['listen_port']}"),
                "type": "tunnel",
                "listen": "127.0.0.1",
                "port": int(t["listen_port"]),
                "network": ["tcp"],
                "target": str(t["target"]).strip(),
                "proxy": str(t.get("proxy") or CLI_GROUP_FALLBACK).strip(),
            })
        )

    dns_cfg: dict[str, Any] = {
        "enable": True,
        "ipv6": False,
        "enhanced-mode": "redir-host",
        "default-nameserver": ["223.5.5.5", "119.29.29.29", "223.6.6.6"],
        "nameserver": ["https://dns.alidns.com/dns-query", "https://doh.pub/dns-query", *extra_ns[:4]],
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


def validate_mihomo_config(binary: Path, config_dir: Path, yaml_path: Path) -> None:
    res = subprocess.run([str(binary), "-t", "-d", str(config_dir), "-f", str(yaml_path)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    if res.returncode != 0:
        raise RuntimeError(f"内核校验失败: {(res.stderr or res.stdout).strip()}")


def reload_controller(controller: str, secret: str, yaml_path: Path) -> bool:
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    req = urllib.request.Request(
        f"http://{controller}/configs?force=true",
        data=json.dumps({"path": str(yaml_path.resolve())}, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="PUT",
    )
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=8) as resp:
            return resp.status in (200, 204)
    except Exception:
        return False


def _probe_port(port: int, probe_url: str, timeout: float) -> tuple[int, bool, float]:
    t0 = time.perf_counter()
    parsed = urlsplit(probe_url)
    host = parsed.hostname or "www.gstatic.com"
    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        conn.request("GET", probe_url, headers={"Host": host, "Connection": "close"})
        resp = conn.getresponse()
        resp.read(128)
        return port, resp.status in (200, 204), round((time.perf_counter() - t0) * 1000, 1)
    except Exception:
        return port, False, round((time.perf_counter() - t0) * 1000, 1)
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def probe_and_export(port_entries: list[dict[str, Any]], cfg: dict[str, Any], log_file: Optional[Path] = None) -> list[int]:
    probe_url = str(cfg.get("probe_url") or "http://www.gstatic.com/generate_204")
    timeout = float(cfg.get("probe_timeout", 4.5))
    workers = max(1, min(int(cfg.get("probe_workers", 24)), 48))
    by_port = {int(e["port"]): e["proxy"] for e in port_entries}

    live_ports: list[int] = []
    latency: dict[str, float] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for port, ok, ms in [f.result() for f in concurrent.futures.as_completed([ex.submit(_probe_port, int(e["port"]), probe_url, timeout) for e in port_entries])]:
            if ok:
                live_ports.append(port)
                latency[str(port)] = ms

    live_ports.sort()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    live_doc = {
        "updated_at": now_str,
        "source": "mihomo-pool",
        "total_listeners": len(port_entries),
        "live_count": len(live_ports),
        "ports": live_ports,
        "port_map": {str(p): by_port[p] for p in live_ports},
        "latency_ms": {str(p): latency[str(p)] for p in live_ports},
    }
    map_doc = {"updated_at": now_str, "source": "mihomo-pool", "ports": {str(e["port"]): e["proxy"] for e in port_entries}}

    for key, payload in (("live_ports_output", live_doc), ("port_map_output", map_doc)):
        raw_out = str(cfg.get(key) or "").strip()
        if not raw_out:
            continue
        out = Path(raw_out).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(out.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, out)

    _log(f"探活完成：{len(live_ports)} / {len(port_entries)} 个独立池端口可用", log_file)
    return live_ports


def _fetch_ip(proxy_url: str, timeout: float = 10.0) -> tuple[bool, str]:
    req = urllib.request.Request("http://api.ipify.org/?format=json", headers={"User-Agent": "curl/8.0"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})).open(req, timeout=timeout) as r:
            return True, str(json.loads(r.read(4096).decode("utf-8", errors="replace")).get("ip"))
    except Exception as exc:
        return False, str(exc)


def _check_tcp(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def run_check(cfg: dict[str, Any]) -> int:
    print("=" * 60 + "\n  🔍 双核物理隔离 · 三路出口实测体检\n" + "=" * 60)
    dp = int(cfg.get("desktop_clash_port", 7897))
    if _check_tcp("127.0.0.1", dp):
        ok, ip = _fetch_ip(f"http://127.0.0.1:{dp}")
        print(f"[1] 桌面 Clash Verge (127.0.0.1:{dp}) -> {'✅ IP: ' + ip if ok else '❌ ' + ip}")
    else:
        print(f"[1] 桌面 Clash Verge (127.0.0.1:{dp}) -> ⚠️ 未监听")

    ctrl = str(cfg.get("controller") or "127.0.0.1:19097")
    ch, cp = ctrl.split(":")
    print(f"[2] 独立池控制器 ({ctrl}) -> {'✅ 在线' if _check_tcp(ch, int(cp)) else '❌ 离线'}")

    sample_ports = [int(cfg.get("port_start", 7000))]
    lp_out = str(cfg.get("live_ports_output") or "").strip()
    if lp_out and Path(lp_out).expanduser().is_file():
        doc = json.loads(Path(lp_out).expanduser().read_text(encoding="utf-8"))
        ports = doc.get("ports") or []
        print(f"    活节点台账: {len(ports)} / {doc.get('total_listeners', '?')} 可用")
        sample_ports = [int(p) for p in ports[:3]]
    for p in sample_ports:
        ok, ip = _fetch_ip(f"http://127.0.0.1:{p}")
        print(f"    池端口 127.0.0.1:{p} -> {'✅ IP: ' + ip if ok else '❌ ' + ip}")

    creds = cfg.get("resi_test_credentials") or {}
    for t in cfg.get("tunnels") or []:
        tp, tgt = int(t["listen_port"]), str(t["target"])
        if not _check_tcp("127.0.0.1", tp):
            print(f"[3] 住宅隧道 127.0.0.1:{tp} -> {tgt} -> ❌ 未监听")
            continue
        cred = str(creds.get(str(tp)) or "").strip()
        if cred and ":" in cred:
            ok, ip = _fetch_ip(f"http://{cred}@127.0.0.1:{tp}", timeout=12.0)
            print(f"[3] 住宅隧道 127.0.0.1:{tp} -> {tgt} -> {'✅ 住宅 IP: ' + ip if ok else '❌ ' + ip}")
        else:
            print(f"[3] 住宅隧道 127.0.0.1:{tp} -> {tgt} -> ✅ TCP 监听正常（未填测试账密）")
    print("=" * 60)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass

    parser = argparse.ArgumentParser(description="独立脚本代理池同步与三路体检工具")
    parser.add_argument("--home", type=Path, default=default_pool_home())
    parser.add_argument("--no-download", action="store_true")
    parser.add_argument("--probe-only", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    home = args.home.expanduser().resolve()
    cfg_path = home / "pool_config.json"
    log_file = home / "logs" / "sync_pool.log"
    if not cfg_path.is_file():
        print(f"❌ 找不到配置: {cfg_path}")
        return 2
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    if args.check:
        return run_check(cfg)

    cfg_dir, cache_dir = home / "config", home / "cache"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    yaml_path = cfg_dir / "pool.yaml"
    bin_path = Path(cfg.get("binary_path") or (home / "bin" / ("mihomo-pool.exe" if os.name == "nt" else "mihomo-pool"))).expanduser()

    if args.probe_only:
        doc = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
        entries = [{"port": int(x["port"]), "proxy": str(x["proxy"])} for x in (doc.get("listeners") or []) if isinstance(x, dict) and x.get("type") == "mixed"]
        probe_and_export(entries, cfg, log_file=log_file)
        return 0

    loaded = []
    for src in cfg.get("sources") or []:
        if src.get("enabled", True) is False:
            continue
        doc = load_source_yaml(src, cache_dir, allow_download=not args.no_download, log_file=log_file)
        if doc is not None:
            loaded.append((src, doc))
    if not loaded:
        _log("❌ 无可用订阅源，保留现有 pool.yaml", log_file)
        return 1

    mihomo_cfg, entries = build_pool_config(loaded, cfg)
    tmp = cfg_dir / "pool.yaml.tmp"
    tmp.write_text(yaml.dump(mihomo_cfg, Dumper=PoolYamlDumper, allow_unicode=True, sort_keys=False, width=4096), encoding="utf-8")
    if bin_path.is_file():
        validate_mihomo_config(bin_path, cfg_dir, tmp)
        _log(f"✅ 内核校验通过: {bin_path.name} -t ({len(entries)} 端口)", log_file)
    if yaml_path.is_file():
        shutil.copy2(yaml_path, cfg_dir / "pool.yaml.bak")
    os.replace(tmp, yaml_path)

    ctrl, secret = str(cfg.get("controller") or "127.0.0.1:19097"), str(cfg.get("controller_secret") or "")
    if reload_controller(ctrl, secret, yaml_path):
        _log(f"✅ 已热重载 mihomo-pool ({ctrl})", log_file)
        time.sleep(1.5)
        probe_and_export(entries, cfg, log_file=log_file)
    elif os.name == "nt":
        subprocess.run(["schtasks", "/run", "/tn", "AutoFactoryMihomoPool"], capture_output=True, timeout=10)
        time.sleep(2.5)
        if reload_controller(ctrl, secret, yaml_path):
            _log(f"✅ 已通过计划任务自愈拉起 mihomo-pool ({ctrl})", log_file)
            time.sleep(1.0)
            probe_and_export(entries, cfg, log_file=log_file)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

---

## 五、桌面 Clash Verge Rev 的 `Script.js` 最小防套娃补丁

在桌面 Clash Verge Rev 的全局扩展脚本（`profiles/Script.js`，开启「全局扩展脚本」）中，**只需要做好两件事**（其余保留你自己的日常规则即可）：

```javascript
// 1. 规则最顶部前置：放行独立脚本池进程直连，避免开启 TUN 后形成套娃代理
const DIRECT_TOP_RULES = [
  "PROCESS-NAME,mihomo-pool.exe,DIRECT",
  "PROCESS-NAME,mihomo-pool,DIRECT",
  "DOMAIN-SUFFIX,localhost,DIRECT",
  "IP-CIDR,127.0.0.0/8,DIRECT,no-resolve",
  "IP-CIDR,192.168.0.0/16,DIRECT,no-resolve",
  "IP-CIDR,10.0.0.0/8,DIRECT,no-resolve",
  "IP-CIDR,172.16.0.0/12,DIRECT,no-resolve",
  // 若本机同时运行 Cloudflare Tunnel，也建议一并保留以下放行：
  "PROCESS-NAME,cloudflared,DIRECT",
  "DOMAIN-SUFFIX,argotunnel.com,DIRECT",
  "DOMAIN-SUFFIX,cftunnel.com,DIRECT",
];

function main(config) {
  config.rules = [...DIRECT_TOP_RULES, ...(config.rules || [])];

  // 2. 确保桌面 Clash Verge 不再占用任何 23010/23011 隧道或 7000+ 脚本端口
  if (Array.isArray(config.listeners)) {
    config.listeners = config.listeners.filter(
      (l) => l && ![13010, 23010, 23011].includes(l.port)
    );
  }

  // 3. 如启用 TUN Fake-IP，放行常见公共 DoH 避免后台池解析受阻
  if (config.dns) {
    const f = config.dns["fake-ip-filter"] || [];
    for (const d of ["+.alidns.com", "+.doh.pub", "+.cftunnel.com", "+.argotunnel.com"]) {
      if (!f.includes(d)) f.push(d);
    }
    config.dns["fake-ip-filter"] = f;
  }
  return config;
}
```

---

## 六、开机常驻与每 30 分钟自动热刷新配置

### Windows（PowerShell，无黑框脱离终端常驻）
1. 创建隐藏启动脚本 `%USERPROFILE%\.autofactory_pool\bin\start_pool_hidden.vbs`：
```vbscript
Set WshShell = CreateObject("WScript.Shell")
poolHome = WshShell.ExpandEnvironmentStrings("%USERPROFILE%\.autofactory_pool")
WshShell.CurrentDirectory = poolHome & "\config"
WshShell.Run """" & poolHome & "\bin\mihomo-pool.exe"" -d """ & poolHome & "\config"" -f """ & poolHome & "\config\pool.yaml""", 0, False
```
2. 注册 2 个计划任务并立即启动：
```powershell
$poolHome = "$env:USERPROFILE\.autofactory_pool"
$vbs = "$poolHome\bin\start_pool_hidden.vbs"
$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pyw) { $pyw = (Get-Command python.exe).Source }

# 任务 1：开机登录后台常驻 mihomo-pool
Register-ScheduledTask -TaskName "AutoFactoryMihomoPool" `
  -Action (New-ScheduledTaskAction -Execute "wscript.exe" -Argument "//B //Nologo `"$vbs`"") `
  -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME) `
  -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -Hidden -MultipleInstances IgnoreNew) -Force

# 任务 2：每 30 分钟静默同步订阅、热重载并探活导出 live_clash_ports.json
Register-ScheduledTask -TaskName "AutoFactoryPoolSync" `
  -Action (New-ScheduledTaskAction -Execute $pyw -Argument "`"$poolHome\sync_pool.py`"") `
  -Trigger (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Days 3650)) `
  -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew) -Force

Start-ScheduledTask -TaskName "AutoFactoryMihomoPool"
```

### macOS（双 `LaunchAgent`）
在 `~/Library/LaunchAgents/` 下创建以下 2 个 plist（将 `<HOME>` 与 `<PYTHON3_BIN>` 替换为真实绝对路径），用 `plutil -lint` 校验后执行 `launchctl bootstrap gui/$(id -u) <plist>`：
- **`com.autofactory.mihomo-pool.plist`**：`ProgramArguments` 为 `["<HOME>/.config/autofactory_pool/bin/mihomo-pool", "-d", "<HOME>/.config/autofactory_pool/config", "-f", "<HOME>/.config/autofactory_pool/config/pool.yaml"]`，开启 `RunAtLoad = true`、`KeepAlive = true`。
- **`com.autofactory.pool-sync.plist`**：`ProgramArguments` 为 `["<PYTHON3_BIN>", "<HOME>/.config/autofactory_pool/sync_pool.py"]`，`StartInterval = 1800`，`RunAtLoad = true`。

---

## 七、🤖 给 AI Agent 的标准化自动部署指令（直接复制发给你的 Agent）

> **使用前准备**：先在本机用户私有目录手动创建 `pool_config.json`（填入你的脚本机场订阅 URL 和住宅代理网关，**不要把订阅链接和代理密码发到聊天窗口**），然后把本文档和下面这段 Prompt 发给你的 AI Agent：

```markdown
请严格阅读本文档《双核物理隔离代理架构部署指南》，在我的当前电脑（自动识别 Windows 或 macOS）上端到端落地「桌面纯净 Clash Verge Rev + 独立后台 mihomo-pool 脚本池 + 免 TUN 住宅转发隧道 (23010/23011)」架构。

### 硬性安全与执行约束
1. **严禁外泄凭据**：绝不在聊天输出、日志或代码仓库中回显我的订阅链接、代理账号或明文密码。
2. **先备份再修改**：修改 Clash Verge 的 `Script.js`、`profiles.yaml` 或旧定时任务前，必须先生成 `.bak` 备份，确保随时可 1 秒回退。
3. **绝不中断日常网络**：先准备并 `-t` 校验完 `pool.yaml`，再执行平滑切换。

### 请严格按以下 6 步执行并汇报实测结果
- **步骤 1（环境摸底）**：
  - 自动定位本机 Clash Verge Rev 安装目录中的 `verge-mihomo(.exe)` 路径、配置目录（`profiles.yaml` 与 `Script.js`）、Python 3 路径（检查 `PyYAML` / `certifi` 是否安装）。
  - 检查端口 `7000`、`19097`、`23010`、`23011` 是否空闲，并检查是否存在旧的订阅合并定时任务。
- **步骤 2（部署独立池文件）**：
  - 创建私有工作目录（Windows `%USERPROFILE%\.autofactory_pool`，macOS `~/.config/autofactory_pool`，权限 600）。
  - 复制 `verge-mihomo(.exe)` 为 `bin/mihomo-pool(.exe)` 并运行 `-v` 验证可执行。
  - 将本文档第四章的 `sync_pool.py` 写入私有目录；检查 `pool_config.json` 是否存在（若我尚未手动填好，先向我确认订阅来源或从 `profiles.yaml` 指定的脚本订阅 UID 读取，严禁打印 URL 原文）。
- **步骤 3（生成并内核校验配置）**：
  - 运行 `python sync_pool.py`，确认 `mihomo-pool -t` 校验通过，且生成的 `pool.yaml` 满足「不开 TUN、不开 mixed-port、不开 dns.listen、保留源订阅 `nameserver-policy`」。
- **步骤 4（更新桌面 Clash Verge 为纯净模式）**：
  - 停用任何旧的“双订阅合并”定时任务。
  - 备份并更新 `Script.js`：顶部前置 `PROCESS-NAME,mihomo-pool(.exe),DIRECT`，保留我原有的直连/Cloudflare Tunnel 规则，清除桌面 Clash Verge 里对 `13010/23010/23011` 的监听注入。
  - 若当前处于合并配置，请将桌面 Clash Verge 切回我的日常原版订阅（注意：macOS 必须先彻底退出 Clash Verge 进程再修改 `profiles.yaml` 后重启，确保桌面 `clash-verge.yaml` 不再占用 `7000+` 端口）。
- **步骤 5（配置开机常驻守护与定时同步）**：
  - Windows：通过 `wscript.exe` 隐藏脚本注册 `AutoFactoryMihomoPool` 与 `AutoFactoryPoolSync` 计划任务，并执行 `Start-ScheduledTask` 拉起（禁止裸 `Start-Process`）。
  - macOS：生成并通过 `plutil -lint` 校验 `com.autofactory.mihomo-pool.plist` 与 `com.autofactory.pool-sync.plist`，使用 `launchctl bootstrap` 加载。
- **步骤 6（强制实测验收，零假定）**：
  - 核对端口实际归属进程：`7000+`、`19097`、`23010`、`23011` 必须由 `mihomo-pool` 独占。
  - 运行 `sync_pool.py --probe-only` 和 `sync_pool.py --check`，向我展示脱敏后的三路实测结果：
    1. 桌面 Clash Verge (`7897`) 出口 IP；
    2. 独立池 (`7000+`) 活端口总数与抽样出口 IP（需与桌面 IP 隔离）；
    3. 住宅隧道 (`23010`/`23011`) 连通状态或住宅出口 IP。
  - 若开启了 TUN，请查桌面 Clash Verge 的 `/connections` 确认 `mihomo-pool` 出站命中 `ProcessName -> DIRECT`（零套娃）。
```

---

## 八、日常维护与切换速查

| 场景 | 操作方式（10 秒搞定，零改脚本代码） |
| :--- | :--- |
| **更换日常机场 / 切换为独享 VPS** | 直接在桌面 Clash Verge Rev 导入新订阅并启用，后台脚本池 0 影响。 |
| **更换脚本机场（或增加第 2 家便宜机场拼池）** | 修改 `pool_config.json` 中的 `sources[].subscription_url`，执行 `python sync_pool.py` 即可零停机热重载。 |
| **更换动态住宅代理商** | 修改 `pool_config.json` 中 `tunnels[].target` 为新住宅商网关；项目脚本仍连 `127.0.0.1:23010` 无需改代码。 |
| **日常脚本如何接入动态住宅与本地池** | 本地池配 `127.0.0.1:7000-7195`（配合读取 `live_clash_ports.json`）；动态住宅网关填 `127.0.0.1:23010`（美区）/ `23011`（新坡），Python `Session` 务必设 `trust_env = False`。 |
| **命令行手动测试住宅隧道** | `curl -x 127.0.0.1:23010 -U "<账号>:<密码>" https://api.ipify.org?format=json`（开不开 TUN 均秒通）。 |
| **排错：`mihomo-pool` 提示端口被占** | 检查桌面 Clash Verge 是否还停留在旧合并配置（含 `7000+` listeners），切回原版订阅重启 Clash Verge 后再重启 `mihomo-pool`。 |
| **排错：改用 `127.0.0.1:23010` 后多账号撞同一住宅 IP** | 检查项目代码是否写死了“仅对某住宅域名后缀才自动替换 `-sid-` 会话号”，需改为同时对 `127.0.0.1`/`localhost` 生效，或使用通用 `{session}` 模板占位符。 |
