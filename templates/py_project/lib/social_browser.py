# -*- coding: utf-8 -*-
"""
多开 Chrome CDP 提取与 X (Twitter) 纯 HTTP OAuth2 助手 (lib/social_browser.py)
============================================================
融合 SakuraFields (CDP Storage.getCookies 绕过 Chrome 127+ v20 加密)、
Ryfinite (xbind.py 纯 HTTP 4 步 OAuth2 + x.com/twitter.com 主机互切) 与
vibe (按编号 <profiles_root>/N <-> 9222+N-1 临时克隆 Profile 不锁主窗口)。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx

from .paths import ProjectPaths

CHROME_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def is_placeholder_cookie(line: str) -> bool:
    s = str(line or "").strip()
    if not s or s.startswith("#"):
        return True
    if any(mark in s for mark in ("在此填入", "your_token", "示例", "请填", "changeme")):
        return True
    kv = parse_cookie_header(s)
    at = kv.get("auth_token", "")
    ct = kv.get("ct0", "")
    return len(at) < 8 or len(ct) < 8


def parse_cookie_header(header: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in str(header or "").split(";"):
        p = part.strip()
        if "=" not in p:
            continue
        k, v = p.split("=", 1)
        k = k.strip()
        if k:
            out[k] = v.strip()
    return out


class _MinimalCdpWebSocket:
    """零第三方依赖的 RFC 6455 极简同步 WebSocket CDP 客户端（用于 Storage.getCookies）。"""

    def __init__(self, ws_url: str, timeout: float = 15.0):
        parsed = urlsplit(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 9222
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP WebSocket 握手被提前关闭")
            buf += chunk
        header_raw, self._leftover = buf.split(b"\r\n\r\n", 1)
        if b"101" not in header_raw.splitlines()[0]:
            raise RuntimeError(f"CDP WebSocket 握手失败: {header_raw.decode('utf-8', 'ignore')}")
        self._msg_id = 0

    def _recv_exact(self, n: int) -> bytes:
        out = bytearray()
        if self._leftover:
            take = min(n, len(self._leftover))
            out.extend(self._leftover[:take])
            self._leftover = self._leftover[take:]
        while len(out) < n:
            chunk = self._sock.recv(n - len(out))
            if not chunk:
                raise RuntimeError("CDP WebSocket 连接已断开")
            out.extend(chunk)
        return bytes(out)

    def _send_frame(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask_key = os.urandom(4)
        header = bytearray([0x81])
        ln = len(payload)
        if ln < 126:
            header.append(0x80 | ln)
        elif ln < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", ln))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", ln))
        header.extend(mask_key)
        masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_frame(self) -> tuple[int, bytes]:
        b1, b2 = self._recv_exact(2)
        opcode = b1 & 0x0F
        ln = b2 & 0x7F
        if ln == 126:
            ln = struct.unpack("!H", self._recv_exact(2))[0]
        elif ln == 127:
            ln = struct.unpack("!Q", self._recv_exact(8))[0]
        if b2 & 0x80:
            mask = self._recv_exact(4)
            data = self._recv_exact(ln)
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        else:
            data = self._recv_exact(ln)
        return opcode, data

    def call(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        self._msg_id += 1
        req_id = self._msg_id
        self._send_frame(json.dumps({"id": req_id, "method": method, "params": params or {}}))
        while True:
            opcode, data = self._recv_frame()
            if opcode == 0x8:
                raise RuntimeError("CDP 服务端主动关闭连接")
            if opcode == 0x9:
                # 简单回应 pong
                continue
            if opcode != 0x1:
                continue
            msg = json.loads(data.decode("utf-8", "replace"))
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} 报错: {msg['error']}")
                return msg.get("result") or {}

    def close(self) -> None:
        try:
            self._sock.close()
        except Exception:
            pass


def find_chrome_binary() -> str:
    custom = os.environ.get("CHROME_PATH", "").strip()
    if custom and Path(custom).is_file():
        return custom
    local_app = os.environ.get("LOCALAPPDATA", "")
    extra = [str(Path(local_app) / r"Google\Chrome\Application\chrome.exe")] if local_app else []
    for cand in list(CHROME_CANDIDATES) + extra:
        if cand and Path(cand).is_file():
            return cand
    for name in ("google-chrome", "chromium", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return ""


class ChromeProfileRegistry:
    """本机多开 Chrome 资料目录与 CDP 端口映射注册表 (`index N <-> root/N <-> base_port+N-1`)。"""

    def __init__(self, social_cfg: Optional[dict[str, Any]] = None):
        cp = (social_cfg or {}).get("chrome_profiles") or {}
        raw_root = str(cp.get("windows_root") or os.environ.get("AUTO_FACTORY_CHROME_PROFILES_DIR", "") or "").strip()
        self.windows_root: Optional[Path] = Path(raw_root) if raw_root else None
        self.base_cdp_port: int = int(cp.get("base_cdp_port", 9222))
        self.index_offset: int = int(cp.get("index_offset", 0))
        self.clone_temp_profile: bool = bool(cp.get("clone_temp_profile", True))
        self.headless: bool = bool(cp.get("headless", True))

    def profile_dir(self, index_1based: int) -> Optional[Path]:
        if self.windows_root is None:
            return None
        folder_num = int(index_1based) + self.index_offset
        return self.windows_root / str(folder_num)

    def cdp_port(self, index_1based: int) -> int:
        return self.base_cdp_port + int(index_1based) - 1

    def list_profile_indices(self) -> list[int]:
        if self.windows_root is None or not self.windows_root.is_dir():
            return []
        nums = [
            int(p.name) - self.index_offset
            for p in self.windows_root.iterdir()
            if p.is_dir() and p.name.isdigit()
        ]
        return sorted(n for n in nums if n >= 1)

    def is_cdp_alive(self, port: int, timeout: float = 1.5) -> bool:
        try:
            with httpx.Client(timeout=timeout, trust_env=False) as c:
                r = c.get(f"http://127.0.0.1:{port}/json/version")
                return r.status_code == 200
        except Exception:
            return False

    def _get_browser_ws_url(self, port: int) -> str:
        with httpx.Client(timeout=3.0, trust_env=False) as c:
            ver = c.get(f"http://127.0.0.1:{port}/json/version").json()
            ws = str(ver.get("webSocketDebuggerUrl") or "")
            if ws:
                return ws
            tabs = c.get(f"http://127.0.0.1:{port}/json").json()
            if tabs and isinstance(tabs, list):
                return str(tabs[0].get("webSocketDebuggerUrl") or "")
        raise RuntimeError(f"端口 {port} 未返回 CDP WebSocket 地址")

    def _read_cookies_from_port(self, port: int, domains: tuple[str, ...]) -> list[dict[str, Any]]:
        ws_url = self._get_browser_ws_url(port)
        cdp = _MinimalCdpWebSocket(ws_url)
        try:
            res = cdp.call("Storage.getCookies")
            cookies = res.get("cookies") or []
            if not domains:
                return cookies
            dom_lowers = tuple(d.lower().lstrip(".") for d in domains)
            return [
                ck for ck in cookies
                if any(dl in str(ck.get("domain") or "").lower() for dl in dom_lowers)
            ]
        finally:
            cdp.close()

    def _find_free_port(self, preferred: int) -> int:
        for p in range(preferred, preferred + 50):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.bind(("127.0.0.1", p))
                    return p
                except OSError:
                    continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])

    def extract_cookies_via_cdp(
        self,
        index_1based: int,
        *,
        domains: tuple[str, ...] = ("x.com", "twitter.com"),
        launch_if_closed: bool = True,
        headless: Optional[bool] = None,
        clone_temp: Optional[bool] = None,
    ) -> list[dict[str, Any]]:
        """优先直连已开 CDP 端口提取 Cookie；若未开且允许启动则短暂拉起提取后关闭。"""
        port = self.cdp_port(index_1based)
        if self.is_cdp_alive(port):
            return self._read_cookies_from_port(port, domains)

        if not launch_if_closed:
            return []
        src_dir = self.profile_dir(index_1based)
        if src_dir is None or not src_dir.is_dir():
            return []
        chrome = find_chrome_binary()
        if not chrome:
            raise RuntimeError("本机未找到 Chrome / Edge 可执行文件，无法通过 CDP 拉起窗口")

        use_clone = self.clone_temp_profile if clone_temp is None else clone_temp
        use_headless = self.headless if headless is None else headless
        tmp_dir_obj: Optional[tempfile.TemporaryDirectory[str]] = None
        proc: Optional[subprocess.Popen[Any]] = None

        try:
            if use_clone:
                tmp_dir_obj = tempfile.TemporaryDirectory(prefix=f"af_cdp_{index_1based}_")
                udd = Path(tmp_dir_obj.name)
                # 只复制必要状态（Local State + Default/Profile Cookies/Network），提速且不锁原目录
                for item_name in ("Local State", "First Run"):
                    sp = src_dir / item_name
                    if sp.is_file():
                        shutil.copy2(sp, udd / item_name)
                for sub in src_dir.iterdir():
                    if sub.is_dir() and (sub.name == "Default" or sub.name.startswith("Profile ")):
                        dst_sub = udd / sub.name
                        dst_sub.mkdir(parents=True, exist_ok=True)
                        for rel_ck in ("Network/Cookies", "Cookies", "Preferences"):
                            src_ck = sub / rel_ck
                            if src_ck.is_file():
                                (dst_sub / rel_ck).parent.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(src_ck, dst_sub / rel_ck)
            else:
                udd = src_dir

            launch_port = self._find_free_port(port)
            args = [
                chrome,
                f"--remote-debugging-port={launch_port}",
                f"--user-data-dir={udd}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-networking",
            ]
            if use_headless:
                args.append("--headless=new")
            args.append("about:blank")

            proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deadline = time.time() + 18.0
            while time.time() < deadline:
                if proc.poll() is not None:
                    break
                if self.is_cdp_alive(launch_port, timeout=1.0):
                    return self._read_cookies_from_port(launch_port, domains)
                time.sleep(0.4)
            return []
        finally:
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=4)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            if tmp_dir_obj is not None:
                try:
                    tmp_dir_obj.cleanup()
                except Exception:
                    pass


class XCookieStore:
    """按 1-based 行号管理 X (Twitter) Cookie，支持项目 config/ 与全局 defaults/ 回退。"""

    def __init__(self, paths: ProjectPaths, social_cfg: Optional[dict[str, Any]] = None):
        self.paths = paths
        tw = (social_cfg or {}).get("twitter") or {}
        self.cookies_filename = str(tw.get("cookies_file") or "x_cookies.txt")
        self.use_global = bool(tw.get("use_global_cookies", True))

    def resolve_file(self) -> Optional[Path]:
        proj_f = self.paths.config_dir / self.cookies_filename
        if proj_f.is_file():
            return proj_f
        if self.use_global and self.paths.defaults_dir is not None:
            glob_f = self.paths.defaults_dir / self.cookies_filename
            if glob_f.is_file():
                return glob_f
        return None

    def load_aligned(self) -> dict[int, str]:
        """返回 {1based_index: 完整 Cookie 请求头}，占位符行跳过但绝不改变行号。"""
        fpath = self.resolve_file()
        if fpath is None:
            return {}
        out: dict[int, str] = {}
        raw_lines = fpath.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        idx = 0
        for raw in raw_lines:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            idx += 1
            if not is_placeholder_cookie(line):
                out[idx] = line
        return out

    def get_cookie_for(self, index_1based: int) -> Optional[str]:
        return self.load_aligned().get(int(index_1based))


class XOAuthHttpClient:
    """纯 HTTP 方式执行 X (Twitter) OAuth2 授权（支持 x.com <-> twitter.com 互切重试）。"""

    X_WEB_BEARER = (
        "AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs"
        "%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
    )
    CHALLENGE_RE = re.compile(r"arkose|captcha|confirm_your_identity|/account/access", re.I)

    def __init__(
        self,
        cookie_header: str,
        *,
        proxy_url: Optional[str] = None,
        user_agent: str = DEFAULT_UA,
        swap_host: bool = True,
    ):
        self.cookies = parse_cookie_header(cookie_header)
        if not self.cookies.get("auth_token") or not self.cookies.get("ct0"):
            raise ValueError("X Cookie 缺少 auth_token 或 ct0")
        self.proxy_url = (proxy_url or "").strip() or None
        self.user_agent = user_agent or DEFAULT_UA
        self.swap_host = bool(swap_host)

    @staticmethod
    def swap_x_twitter_host(url: str) -> str:
        return re.sub(
            r"(^https?://(?:[^/]*\.)?)(x|twitter)\.com",
            lambda m: m.group(1) + ("twitter.com" if m.group(2) == "x" else "x.com"),
            url,
            flags=re.I,
        )

    def _request_with_retry(self, client: httpx.Client, method: str, url: str, tries: int = 3, **kwargs: Any) -> httpx.Response:
        current = url
        last_exc: Optional[Exception] = None
        for attempt in range(tries):
            try:
                return client.request(method, current, **kwargs)
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt == tries - 1:
                    raise
                if self.swap_host:
                    current = self.swap_x_twitter_host(current)
                time.sleep(1.5 * (attempt + 1))
        assert last_exc is not None
        raise last_exc

    def approve_oauth2(self, authorize_url: str) -> str:
        """
        传入 OAuth2 授权页 URL，纯 HTTP 提取 authCode 并提交授权，返回最终回调 `redirect_uri`。
        如触发风控挑战页面将抛出 RuntimeError。
        """
        loc = authorize_url.replace("https://twitter.com/", "https://x.com/", 1)
        headers = {
            "user-agent": self.user_agent,
            "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        with httpx.Client(
            proxy=self.proxy_url,
            cookies=self.cookies,
            headers=headers,
            timeout=30.0,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            r1 = self._request_with_retry(client, "GET", loc)
            if r1.status_code in (401, 403):
                raise RuntimeError("X Cookie 已失效 (HTTP 401/403)")
            if self.CHALLENGE_RE.search(r1.text):
                raise RuntimeError("X 账号触发安全检查或验证码，请在对应多开窗口人工过检")
            m = re.search(r'authCode["\']?\s*[:=]\s*["\']([^"\']+)["\']', r1.text) or re.search(
                r'auth_code["\']?\s*[:=]\s*["\']([^"\']+)["\']', r1.text
            )
            if not m:
                raise RuntimeError(f"未能从授权页提取 authCode (HTTP {r1.status_code})")
            auth_code = m.group(1)
            r2 = self._request_with_retry(
                client,
                "POST",
                "https://api.x.com/2/oauth2/authorize",
                tries=2,
                data={"approval": "true", "code": auth_code, "consent_flow": "web_consent"},
                headers={
                    "authorization": f"Bearer {self.X_WEB_BEARER}",
                    "x-csrf-token": self.cookies["ct0"],
                    "x-twitter-auth-type": "OAuth2Session",
                    "x-twitter-active-user": "yes",
                    "x-twitter-client-language": "zh-cn",
                    "referer": "https://x.com/",
                    "origin": "https://x.com",
                },
            )
            data = r2.json()
            redirect_uri = str(data.get("redirect_uri") or "")
            if not redirect_uri:
                raise RuntimeError(f"X 授权提交失败: {data}")
            return redirect_uri
