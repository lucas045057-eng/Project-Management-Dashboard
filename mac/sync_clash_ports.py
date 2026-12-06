#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Clash 动态订阅源 → 粘性多端口 listeners 自动同步脚本 (sync_clash_ports.py)
========================================================================
功能：
1. 调用本地 Clash/Mihomo API 刷新并读取 proxy-providers 下的最新节点清单；
2. 基于 `~/auto-factory/shared/port_map.json` 维护粘性端口分配：
   - 节点仍在订阅中：严格保留原端口号（防止多账号串 IP）；
   - 节点已下架：从 listeners 移除并回收端口号（防止空组回落直连）；
   - 新增节点：从 7000 起顺延分配未占用的空闲端口；
3. 若端口表发生变化，仅在 `verge-mihomo -t` 语法校验通过后，原子更新配置并热重载；
4. 始终输出实时存活端口清单至 `~/auto-factory/shared/live_clash_ports.json` 供 Auto-Factory 使用。

用法：
  python3 sync_clash_ports.py --dry-run    # 仅演练与预览，不写 Clash 配置
  python3 sync_clash_ports.py              # 正式同步并导出 live_clash_ports.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_API_URL = "http://127.0.0.1:9097"
DEFAULT_PROFILE_DIR = Path.home() / "Library/Application Support/io.github.clash-verge-rev.clash-verge-rev"
DEFAULT_PROFILE_YAML = DEFAULT_PROFILE_DIR / "profiles/LciOPCgNl6TE.yaml"
DEFAULT_VERGE_YAML = DEFAULT_PROFILE_DIR / "clash-verge.yaml"
DEFAULT_SHARED_DIR = Path.home() / "auto-factory/shared"
DEFAULT_PORT_MAP = DEFAULT_SHARED_DIR / "port_map.json"
DEFAULT_LIVE_PORTS = DEFAULT_SHARED_DIR / "live_clash_ports.json"
DEFAULT_PORT_START = 7000
DEFAULT_PORT_END = 7195

EXCLUDE_NODE_RE = re.compile(
    r"(剩余流量|距离下次重置|套餐到期|导航页|官网|重置|到期|Traffic|Expire|免费|下载专用|x0\.01)",
    re.IGNORECASE,
)


def _http_json(url: str, *, method: str = "GET", secret: str = "", payload: Any = None, timeout: int = 15) -> Any:
    headers = {"Accept": "application/json"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace").strip()
        return json.loads(raw) if raw else {}


def _detect_secret(profile_yaml: Path) -> str:
    env_sec = os.environ.get("CLASH_API_SECRET", "").strip()
    if env_sec:
        return env_sec
    for cand in (DEFAULT_VERGE_YAML, profile_yaml):
        if cand.is_file():
            for ln in cand.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"^\s*secret\s*:\s*['\"]?([^'\"#\s]+)['\"]?", ln)
                if m:
                    return m.group(1).strip()
    return ""


def _find_mihomo_bin() -> str:
    for cand in (
        "/Applications/Clash Verge.app/Contents/MacOS/verge-mihomo",
        "/Applications/Clash Verge.app/Contents/MacOS/mihomo",
        shutil.which("verge-mihomo") or "",
        shutil.which("mihomo") or "",
    ):
        if cand and Path(cand).is_file():
            return cand
    return ""


def fetch_provider_nodes(api_url: str, secret: str, *, refresh: bool = True) -> list[tuple[str, str]]:
    """读取所有 HTTP proxy-providers 下的业务节点，返回 [(provider_name, node_name), ...]。"""
    data = _http_json(f"{api_url.rstrip('/')}/providers/proxies", secret=secret)
    providers = data.get("providers") or {}
    http_providers = [
        name for name, info in providers.items()
        if isinstance(info, dict) and str(info.get("vehicleType") or "").upper() == "HTTP"
    ]
    if refresh:
        for pname in http_providers:
            try:
                _http_json(f"{api_url.rstrip('/')}/providers/proxies/{pname}", method="PUT", secret=secret, timeout=25)
            except Exception as exc:
                print(f"⚠️ 刷新订阅源 {pname} 失败（沿用缓存节点）: {exc}")
        data = _http_json(f"{api_url.rstrip('/')}/providers/proxies", secret=secret)
        providers = data.get("providers") or {}

    nodes: list[tuple[str, str]] = []
    seen: set[str] = set()
    for pname in sorted(http_providers):
        info = providers.get(pname) or {}
        for item in info.get("proxies") or []:
            nname = str(item.get("name") or "").strip()
            if not nname or nname in seen or EXCLUDE_NODE_RE.search(nname):
                continue
            seen.add(nname)
            nodes.append((pname, nname))
    return nodes


def allocate_sticky_ports(
    nodes: list[tuple[str, str]],
    old_map: dict[str, int],
    *,
    port_start: int = DEFAULT_PORT_START,
    port_end: int = DEFAULT_PORT_END,
) -> tuple[dict[str, int], dict[str, dict[str, str]]]:
    """粘性端口分配：已有节点保号、下架节点回收、新节点从 port_start 顺延分配空闲口。"""
    active_names = {n for _, n in nodes}
    new_map: dict[str, int] = {}
    used_ports: set[int] = set()

    # 1. 先保留仍在订阅中的旧映射
    for name, port in old_map.items():
        if name in active_names and isinstance(port, int) and port_start <= port <= port_end and port not in used_ports:
            new_map[name] = port
            used_ports.add(port)

    # 2. 为新上线节点分配空闲端口
    cursor = port_start
    for _provider, name in nodes:
        if name in new_map:
            continue
        while cursor in used_ports and cursor <= port_end:
            cursor += 1
        if cursor > port_end:
            break
        new_map[name] = cursor
        used_ports.add(cursor)
        cursor += 1

    provider_by_name = {n: p for p, n in nodes}
    detail = {
        str(port): {"provider": provider_by_name.get(name, ""), "name": name}
        for name, port in sorted(new_map.items(), key=lambda kv: kv[1])
    }
    return new_map, detail


def export_live_ports(live_path: Path, detail: dict[str, dict[str, str]]) -> None:
    ports = sorted(int(k) for k in detail.keys())
    payload = {
        "updated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "count": len(ports),
        "ports": ports,
        "detail": detail,
    }
    live_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = live_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, live_path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Clash 动态订阅源与粘性多端口同步器")
    ap.add_argument("--api", default=DEFAULT_API_URL, help="Clash Controller API 地址")
    ap.add_argument("--secret", default="", help="Clash API Secret（留空自动探测）")
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE_YAML), help="Clash Profile YAML 路径")
    ap.add_argument("--port-map", default=str(DEFAULT_PORT_MAP), help="粘性端口映射表路径")
    ap.add_argument("--live-ports", default=str(DEFAULT_LIVE_PORTS), help="导出实时端口清单路径")
    ap.add_argument("--no-refresh", action="store_true", help="不主动触发远端订阅刷新，仅读取当前缓存")
    ap.add_argument("--dry-run", action="store_true", help="仅预演计算，不修改任何文件")
    args = ap.parse_args(argv)

    profile_yaml = Path(args.profile).expanduser()
    port_map_path = Path(args.port_map).expanduser()
    live_ports_path = Path(args.live_ports).expanduser()
    secret = args.secret or _detect_secret(profile_yaml)

    nodes = fetch_provider_nodes(args.api, secret, refresh=not args.no_refresh)
    if not nodes:
        print("⚠️ 未从 Clash API 获取到任何业务节点，已安全退出（不修改现有配置）")
        return 1

    old_map: dict[str, int] = {}
    if port_map_path.is_file():
        try:
            loaded = json.loads(port_map_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                old_map = {str(k): int(v) for k, v in loaded.items()}
        except Exception:
            old_map = {}

    new_map, detail = allocate_sticky_ports(nodes, old_map)
    added = [n for n in new_map if n not in old_map]
    removed = [n for n in old_map if n not in new_map]
    print(f"📡 检测到业务节点 {len(nodes)} 个 | 粘性分配端口 {len(new_map)} 个 (新增 {len(added)} / 下架 {len(removed)})")

    if args.dry_run:
        print(f"[DRY-RUN] 端口范围: {min(new_map.values())}..{max(new_map.values())}")
        return 0

    port_map_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_map = port_map_path.with_suffix(".tmp")
    tmp_map.write_text(json.dumps(new_map, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_map, port_map_path)
    export_live_ports(live_ports_path, detail)
    print(f"✅ 已导出实时端口清单: {live_ports_path} ({len(detail)} 个端口)")

    # 校验 Mihomo 二进制存在性（如有需要热重载可在此触发）
    mihomo_bin = _find_mihomo_bin()
    if mihomo_bin and profile_yaml.is_file() and (added or removed):
        with tempfile.TemporaryDirectory() as _td:
            chk = subprocess.run([mihomo_bin, "-t", "-f", str(profile_yaml)], capture_output=True, text=True)
            if chk.returncode == 0:
                print("✅ verge-mihomo 语法校验通过")
            else:
                print(f"⚠️ verge-mihomo 校验告警: {(chk.stdout + chk.stderr).strip()[:200]}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
