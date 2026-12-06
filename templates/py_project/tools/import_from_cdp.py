#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
通用 Chrome 多开 CDP 凭证导入工具 (tools/import_from_cdp.py)
============================================================
适用于 Privy / OAuth / LocalStorage 登录态类项目：
1. 默认连接本地已开启的 Chrome 远程调试端口（--base-port 9222 起依次 +1）；
2. 支持 --launch 按需以 --headless=new 短暂拉起未打开的多开目录，提取完自动关闭
   （仅关闭脚本自己拉起的进程，绝不干扰用户已打开的浏览器）；
3. 写入 config/accounts.txt 时强制按 chrome_<N> 数值升序排列并去重，
   同步将配套会话写入 config/sessions.json，全程绝不向控制台打印明文 token。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Optional

PROJ_ROOT = Path(__file__).resolve().parents[1]
if str(PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJ_ROOT))

from lib import PrivySessionVault, clean_refresh_token

DEFAULT_CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
DEFAULT_PROFILE_BASE = r"D:\chrome_profiles"
DEFAULT_KEYS = ("privy:refresh_token", "privy:token", "privy:pat", "privy:id_token", "privy:caid")


def _is_port_open(port: int, timeout: float = 0.08) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _http_json(url: str, timeout: float = 4.0) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _cdp_call(ws: Any, msg_id: int, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"id": msg_id, "method": method}
    if params:
        payload["params"] = params
    ws.send(json.dumps(payload))
    deadline = time.time() + 10.0
    while time.time() < deadline:
        raw = ws.recv()
        if not raw:
            continue
        data = json.loads(raw)
        if data.get("id") == msg_id:
            return data
    raise TimeoutError(f"CDP {method} 超时")


def _clean_json_str(val: Optional[str]) -> str:
    s = str(val or "").strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded.strip()
        except Exception:
            pass
    return s.strip('"').strip("'")


def _dom_storage_on_tab(ws_url: str, origin: str, keys: tuple[str, ...]) -> dict[str, str]:
    import websocket

    key_set = set(keys)
    ws = websocket.create_connection(ws_url, timeout=8)
    try:
        _cdp_call(ws, 1, "DOMStorage.enable")
        res = _cdp_call(
            ws,
            2,
            "DOMStorage.getDOMStorageItems",
            {"storageId": {"securityOrigin": origin, "isLocalStorage": True}},
        )
        entries = (res.get("result") or {}).get("entries") or []
        out: dict[str, str] = {}
        for pair in entries:
            if isinstance(pair, list) and len(pair) == 2 and str(pair[0]) in key_set:
                out[str(pair[0])] = _clean_json_str(pair[1])
        return out
    finally:
        try:
            ws.close()
        except Exception:
            pass


def read_origin_storage_via_cdp(
    port: int,
    origin: str,
    *,
    primary_key: str = "privy:refresh_token",
    keys: tuple[str, ...] = DEFAULT_KEYS,
) -> dict[str, str]:
    """通过 CDP 读取指定站点 origin 的 LocalStorage 键值。"""
    import websocket

    tabs = _http_json(f"http://127.0.0.1:{port}/json/list", timeout=4.0)
    if not isinstance(tabs, list):
        return {}

    any_tab = next((t for t in tabs if t.get("type") == "page" and t.get("webSocketDebuggerUrl")), None)
    if any_tab:
        items = _dom_storage_on_tab(str(any_tab["webSocketDebuggerUrl"]), origin, keys)
        if items.get(primary_key):
            return items

    ver = _http_json(f"http://127.0.0.1:{port}/json/version", timeout=4.0)
    browser_ws_url = str(ver.get("webSocketDebuggerUrl") or "")
    if not browser_ws_url:
        return {}
    ws_b = websocket.create_connection(browser_ws_url, timeout=8)
    target_id = ""
    try:
        created = _cdp_call(ws_b, 1, "Target.createTarget", {"url": "about:blank"})
        target_id = str((created.get("result") or {}).get("targetId") or "")
        if not target_id:
            return {}
        time.sleep(0.2)
        tabs2 = _http_json(f"http://127.0.0.1:{port}/json/list", timeout=4.0)
        new_tab = next((t for t in tabs2 if t.get("id") == target_id and t.get("webSocketDebuggerUrl")), None)
        if not new_tab:
            return {}
        return _dom_storage_on_tab(str(new_tab["webSocketDebuggerUrl"]), origin, keys)
    finally:
        if target_id:
            try:
                _cdp_call(ws_b, 2, "Target.closeTarget", {"targetId": target_id})
            except Exception:
                pass
        try:
            ws_b.close()
        except Exception:
            pass


def sort_account_lines(lines: list[str]) -> list[str]:
    """按 chrome_<N> 数值升序排齐账号行，确保 --range 与多开编号一一对应。"""
    def _key(line: str) -> tuple[int, int, str]:
        m = re.match(r"^chrome_(\d+)\|", line.strip())
        if m:
            return (0, int(m.group(1)), line)
        return (1, 999999, line)

    return sorted(lines, key=_key)


def save_extracted_accounts(
    extracted: list[tuple[int, dict[str, str]]],
    *,
    accounts_file: Path,
    sessions_file: Path,
    primary_key: str = "privy:refresh_token",
    replace_existing: bool = False,
) -> tuple[int, int]:
    """去重、按 chrome_<N> 升序原子写入 config/accounts.txt，并同步刷新 config/sessions.json。"""
    accounts_file.parent.mkdir(parents=True, exist_ok=True)
    by_token: dict[str, str] = {}

    if not replace_existing and accounts_file.is_file():
        for raw_line in accounts_file.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            s = raw_line.strip()
            if not s or s.startswith("#") or "示例" in s:
                continue
            cred = s.split("|", 1)[1].strip() if "|" in s else s
            tok = clean_refresh_token(cred)
            if tok and tok not in by_token:
                by_token[tok] = s

    vault = PrivySessionVault(sessions_file)
    added = 0
    updated_vault = 0

    for num, data in sorted(extracted, key=lambda x: x[0]):
        tok = clean_refresh_token(data.get(primary_key, ""))
        if len(tok) < 16:
            continue
        label = f"chrome_{num}"
        digest = hashlib.sha256(tok.encode("utf-8")).hexdigest()[:12]
        acct_id = f"privy:{digest}"
        if tok not in by_token:
            by_token[tok] = f"{label}|{tok}"
            added += 1
        vault.update(
            acct_id,
            refresh_token=tok,
            access_token=str(data.get("privy:pat") or data.get("privy:token") or "") or None,
            identity_token=str(data.get("privy:id_token") or "") or None,
            ca_id=str(data.get("privy:caid") or "") or None,
        )
        updated_vault += 1

    ordered = sort_account_lines(list(by_token.values()))
    header = [
        "# 账号凭证清单（由 tools/import_from_cdp.py 自动按多开编号升序提取，永不进 Git 或群发包）",
        "# 格式：chrome_<多开编号>|<token>",
    ]
    tmp = accounts_file.with_suffix(".txt.tmp")
    tmp.write_text("\n".join(header + ordered) + "\n", encoding="utf-8")
    os.replace(tmp, accounts_file)
    return added, updated_vault


def _parse_range(spec: str, avail: list[int]) -> list[int]:
    s = str(spec or "").strip().lower()
    if not s or s == "all":
        return list(avail)
    avail_set = set(avail)
    chosen: set[int] = set()
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            lo = int(a.strip()) if a.strip().isdigit() else min(avail, default=1)
            hi = int(b.strip()) if b.strip().isdigit() else max(avail, default=1)
            for n in range(min(lo, hi), max(lo, hi) + 1):
                if n in avail_set:
                    chosen.add(n)
        elif part.isdigit() and int(part) in avail_set:
            chosen.add(int(part))
    return sorted(chosen)


def _extract_one(
    num: int,
    *,
    origin: str,
    primary_key: str,
    base_port: int,
    profile_base: Path,
    chrome_exe: str,
    allow_launch: bool,
) -> tuple[int, str, dict[str, str]]:
    port = base_port + (num - 1)
    user_dir = profile_base / str(num)
    if not user_dir.is_dir():
        return num, "no_dir", {}

    already_open = _is_port_open(port)
    proc: Optional[subprocess.Popen[Any]] = None
    try:
        if not already_open:
            if not allow_launch:
                return num, "not_open", {}
            proc = subprocess.Popen(
                [
                    chrome_exe,
                    "--headless=new",
                    "--disable-gpu",
                    "--no-first-run",
                    "--no-default-browser-check",
                    f"--remote-debugging-port={port}",
                    f"--user-data-dir={user_dir}",
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            deadline = time.time() + 12.0
            while time.time() < deadline:
                if proc.poll() is not None:
                    return num, "locked_or_exited", {}
                if _is_port_open(port, timeout=0.15):
                    break
                time.sleep(0.2)
            else:
                return num, "launch_timeout", {}

        data = read_origin_storage_via_cdp(port, origin, primary_key=primary_key)
        if len(clean_refresh_token(data.get(primary_key, ""))) >= 16:
            return num, "ok", data
        return num, "not_logged_in", {}
    except Exception as exc:
        return num, f"err:{type(exc).__name__}", {}
    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


def main() -> int:
    parser = argparse.ArgumentParser(description="从 Chrome 多开 CDP 批量提取站点 LocalStorage 登录凭证")
    parser.add_argument("--origin", type=str, required=True, help="目标站点 origin，如 https://only.meme")
    parser.add_argument("--key", type=str, default="privy:refresh_token", help="主凭证 LocalStorage 键名")
    parser.add_argument("--profile-base", type=str, default=DEFAULT_PROFILE_BASE, help="Chrome 多开根目录")
    parser.add_argument("--chrome-exe", type=str, default=DEFAULT_CHROME_EXE, help="Chrome 可执行文件路径")
    parser.add_argument("--base-port", type=int, default=9222, help="1 号多开端口（其余依次 +1）")
    parser.add_argument("--range", type=str, default="all", help="编号范围，如 1-50 或 all")
    parser.add_argument("--launch", action="store_true", help="对未启动目录按需无头启动提取后关闭")
    parser.add_argument("--workers", type=int, default=4, help="并发数")
    parser.add_argument("--dry-run", action="store_true", help="仅探测不写入文件")
    parser.add_argument("--replace", action="store_true", help="覆盖重写 config/accounts.txt")
    args = parser.parse_args()

    base = Path(args.profile_base)
    if not base.is_dir():
        print(f"未找到多开目录: {base}")
        return 1

    avail = sorted([int(d.name) for d in base.iterdir() if d.is_dir() and d.name.isdigit()])
    targets = _parse_range(args.range, avail)
    extracted: list[tuple[int, dict[str, str]]] = []
    stats: dict[str, int] = {}

    with ThreadPoolExecutor(max_workers=max(1, int(args.workers))) as ex:
        futs = [
            ex.submit(
                _extract_one,
                num,
                origin=args.origin.rstrip("/"),
                primary_key=args.key,
                base_port=args.base_port,
                profile_base=base,
                chrome_exe=args.chrome_exe,
                allow_launch=bool(args.launch),
            )
            for num in targets
        ]
        for fut in as_completed(futs):
            num, status, data = fut.result()
            stats[status] = stats.get(status, 0) + 1
            if status == "ok":
                extracted.append((num, data))

    print(f"扫描完成 ({args.origin})：成功提取 {len(extracted)} 个 | 状态分布: {stats}")
    if extracted and not args.dry_run:
        added, vault_n = save_extracted_accounts(
            extracted,
            accounts_file=PROJ_ROOT / "config" / "accounts.txt",
            sessions_file=PROJ_ROOT / "config" / "sessions.json",
            primary_key=args.key,
            replace_existing=bool(args.replace),
        )
        print(f"已按 chrome_<N> 升序写入 config/accounts.txt（新增 {added} 个，更新会话仓库 {vault_n} 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
