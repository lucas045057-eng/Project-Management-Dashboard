# -*- coding: utf-8 -*-
"""
统一 HTTP 客户端、设备指纹一致性与登录态缓存层 (lib/http_client.py)
============================================================
1. 每账号永久绑定稳定设备指纹 (UA + Chrome 主版本对齐 GREASE sec-ch-ua + 语言/平台)；
2. data/sessions/<wallet>.json 会话缓存（支持 JWT / Cookie / TTL / 遇 401 失效重登）；
3. UnifiedHttpClient：通过 `request.engine` 配置自由切换 `httpx` 或 `curl_cffi`（TLS 指纹仿真）。
"""
from __future__ import annotations

import json
import os
import platform as _platform
import random
import re
import sys
import threading
import time
from collections.abc import Mapping
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Optional

import httpx

_GREASE_CHARS = [" ", "(", ":", "-", ".", "/", ")", ";", "=", "?", "_"]
_GREASE_VERSIONS = ["8", "99", "24"]
_GREASE_ORDERS = (
    (0, 1, 2),
    (0, 2, 1),
    (1, 0, 2),
    (1, 2, 0),
    (2, 0, 1),
    (2, 1, 0),
)

_FP_POOL = (
    {
        "userAgent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "os": "Windows",
        "chromeMajor": 131,
        "language": "en-US,en;q=0.9",
    },
    {
        "userAgent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
        "os": "Windows",
        "chromeMajor": 130,
        "language": "en-US,en;q=0.9",
    },
    {
        "userAgent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "os": "macOS",
        "chromeMajor": 131,
        "language": "en-US,en;q=0.9",
    },
)


def extract_chrome_major(ua: str) -> int:
    m = re.search(r"Chrome/(\d+)", str(ua or ""))
    return int(m.group(1)) if m else 131


def detect_platform_from_ua(ua: str) -> str:
    s = str(ua or "")
    if re.search(r"Macintosh|Mac OS X", s, re.I):
        return "macOS"
    if re.search(r"Linux", s, re.I):
        return "Linux"
    return "Windows"


def build_sec_ch_ua(major: int) -> str:
    """严格对齐 Chrome 主版本号生成 GREASE `sec-ch-ua` 请求头。"""
    v = int(major)
    brands = [
        f'"Not{_GREASE_CHARS[v % 11]}A{_GREASE_CHARS[(v + 1) % 11]}Brand";v="{_GREASE_VERSIONS[v % 3]}"',
        f'"Chromium";v="{v}"',
        f'"Google Chrome";v="{v}"',
    ]
    order = _GREASE_ORDERS[v % 6]
    out = ["", "", ""]
    out[order[0]] = brands[0]
    out[order[1]] = brands[1]
    out[order[2]] = brands[2]
    return ", ".join(out)


_RETRY_AFTER_MIN_MS = 200
_RETRY_AFTER_MAX_MS = 120000


def _clamp_retry_after_ms(ms: float) -> Optional[int]:
    if ms <= 0:
        return None
    return max(_RETRY_AFTER_MIN_MS, min(_RETRY_AFTER_MAX_MS, int(round(ms))))


def parse_retry_after_ms(headers_or_value: Any, now_ts: Optional[float] = None) -> Optional[int]:
    """
    精确解析服务端限速等待时长（毫秒），钳位在 [200, 120000] ms。
    支持：
    - 响应头 Mapping：retry-after-ms / retry-after（秒或 HTTP-Date）/ x-ratelimit-reset-after / x-ratelimit-reset；
    - 直接传入数值（秒）或字符串（秒或 RFC 7231 HTTP-Date）。
    """
    if headers_or_value is None:
        return None
    now = float(time.time() if now_ts is None else now_ts)

    if isinstance(headers_or_value, (int, float)) and not isinstance(headers_or_value, bool):
        return _clamp_retry_after_ms(float(headers_or_value) * 1000.0)

    if isinstance(headers_or_value, str):
        raw = headers_or_value.strip()
        if not raw:
            return None
        try:
            sec = float(raw)
            return _clamp_retry_after_ms(sec * 1000.0)
        except ValueError:
            pass
        try:
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return _clamp_retry_after_ms((dt.timestamp() - now) * 1000.0)
        except Exception:
            return None

    if isinstance(headers_or_value, Mapping) or hasattr(headers_or_value, "items"):
        lower_map: dict[str, str] = {}
        try:
            for k, v in headers_or_value.items():
                if v is not None and str(v).strip():
                    lower_map[str(k).lower()] = str(v).strip()
        except Exception:
            return None

        ra_ms = lower_map.get("retry-after-ms")
        if ra_ms:
            try:
                return _clamp_retry_after_ms(float(ra_ms))
            except ValueError:
                pass

        ra = lower_map.get("retry-after")
        if ra:
            parsed = parse_retry_after_ms(ra, now_ts=now)
            if parsed is not None:
                return parsed

        reset_after = lower_map.get("x-ratelimit-reset-after")
        if reset_after:
            try:
                return _clamp_retry_after_ms(float(reset_after) * 1000.0)
            except ValueError:
                pass

        reset_at = lower_map.get("x-ratelimit-reset")
        if reset_at:
            try:
                val = float(reset_at)
                if val > 1e12:
                    return _clamp_retry_after_ms(val - now * 1000.0)
                if val > 1e9:
                    return _clamp_retry_after_ms((val - now) * 1000.0)
                return _clamp_retry_after_ms(val * 1000.0)
            except ValueError:
                pass
    return None


def build_chrome_ua_override(
    raw_ua: str = "",
    *,
    language: str = "en-US",
    arch: Optional[str] = None,
) -> dict[str, Any]:
    """
    构造无头 Chrome 首包前 CDP User-Agent 覆写载荷（含完整 userAgentMetadata），
    彻底清除 HeadlessChrome 特征并保持 GREASE Client Hints 与主版本一致。
    """
    if sys.platform == "darwin":
        default_ua = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
    elif sys.platform.startswith("linux"):
        default_ua = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
    else:
        default_ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"

    clean_ua = re.sub(r"HeadlessChrome/", "Chrome/", str(raw_ua or default_ua), flags=re.I)
    clean_ua = re.sub(r"\bHeadless\b", "", clean_ua, flags=re.I)
    clean_ua = re.sub(r"\s{2,}", " ", clean_ua).strip() or default_ua

    m = re.search(r"Chrome/(\d+(?:\.\d+){0,3})", clean_ua)
    full_version = m.group(1) if m else "135.0.0.0"
    major_num = int(full_version.split(".")[0]) if full_version.split(".")[0].isdigit() else 135
    major = str(major_num)

    plat = detect_platform_from_ua(clean_ua)
    nav_platform = "MacIntel" if plat == "macOS" else ("Linux x86_64" if plat == "Linux" else "Win32")
    plat_version = "14.6.1" if plat == "macOS" else ("6.6.0" if plat == "Linux" else "15.0.0")
    machine = _platform.machine().lower()
    resolved_arch = arch or ("arm" if (plat == "macOS" and ("arm" in machine or "aarch64" in machine)) else "x86")

    grease_brand = f"Not{_GREASE_CHARS[major_num % 11]}A{_GREASE_CHARS[(major_num + 1) % 11]}Brand"
    grease_ver = _GREASE_VERSIONS[major_num % 3]
    base_brands = [
        {"brand": grease_brand, "version": grease_ver},
        {"brand": "Chromium", "version": major},
        {"brand": "Google Chrome", "version": major},
    ]
    base_full_brands = [
        {"brand": grease_brand, "version": f"{grease_ver}.0.0.0"},
        {"brand": "Chromium", "version": full_version},
        {"brand": "Google Chrome", "version": full_version},
    ]
    order = _GREASE_ORDERS[major_num % 6]
    brands = [base_brands[idx] for idx in order]
    full_version_list = [base_full_brands[idx] for idx in order]

    lang = str(language or "en-US").strip() or "en-US"
    short_lang = lang.split(",")[0].strip().split("-")[0] or "en"
    accept_language = lang if "," in lang else f"{lang},{short_lang};q=0.9"

    return {
        "userAgent": clean_ua,
        "acceptLanguage": accept_language,
        "platform": nav_platform,
        "userAgentMetadata": {
            "brands": brands,
            "fullVersionList": full_version_list,
            "fullVersion": full_version,
            "platform": plat,
            "platformVersion": plat_version,
            "architecture": resolved_arch,
            "model": "",
            "mobile": False,
            "bitness": "64",
            "wow64": False,
        },
    }


def build_browser_headers(
    fingerprint: dict[str, Any],
    site_url: str = "",
    extra_headers: Optional[dict[str, str]] = None,
) -> dict[str, str]:
    ua = str(fingerprint.get("userAgent") or _FP_POOL[0]["userAgent"])
    major = int(fingerprint.get("chromeMajor") or extract_chrome_major(ua))
    platform = str(fingerprint.get("os") or detect_platform_from_ua(ua))
    lang = str(fingerprint.get("language") or "en-US,en;q=0.9")

    headers = {
        "user-agent": ua,
        "accept": "application/json, text/plain, */*",
        "accept-language": lang,
        "sec-ch-ua": build_sec_ch_ua(major),
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": f'"{platform}"',
    }
    if site_url:
        base = site_url.rstrip("/")
        headers["origin"] = base
        headers["referer"] = f"{base}/"
    if extra_headers:
        headers.update(extra_headers)
    return headers


class FingerprintStore:
    """按钱包地址持久化稳定浏览器指纹（绝不保存代理 IP 或 SID）。"""

    def __init__(self, data_dir: str | Path):
        self.file_path = Path(data_dir) / "device_fingerprints.json"
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, Any]] = self._load()

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self.file_path.is_file():
            return {}
        try:
            raw = json.loads(self.file_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def get_fingerprint(self, account_key: str) -> dict[str, Any]:
        key = str(account_key or "").strip().lower()
        with self._lock:
            item = self._data.get(key)
            if not isinstance(item, dict) or not item.get("userAgent"):
                chosen = dict(random.choice(_FP_POOL))
                self._data[key] = chosen
                tmp = self.file_path.with_suffix(".tmp")
                try:
                    tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
                    os.replace(tmp, self.file_path)
                except OSError:
                    pass
                return dict(chosen)
            return dict(item)


class SessionStore:
    """按地址保存 SIWE / JWT / Cookie 会话缓存，支持 TTL 与遇 401 失效重登。"""

    def __init__(self, sessions_dir: str | Path):
        self.sessions_dir = Path(sessions_dir)
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _path_for(self, wallet_address: str) -> Path:
        safe = re.sub(r"[^a-zA-Z0-9_.-]", "_", str(wallet_address or "").strip().lower())
        return self.sessions_dir / f"{safe}.json"

    def get(self, wallet_address: str) -> Optional[dict[str, Any]]:
        path = self._path_for(wallet_address)
        with self._lock:
            if not path.is_file():
                return None
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    return None
                exp = float(data.get("expires_at") or 0.0)
                if exp > 0 and time.time() >= exp:
                    return None
                return data
            except Exception:
                return None

    def set(
        self,
        wallet_address: str,
        payload: dict[str, Any],
        *,
        ttl_seconds: float = 0.0,
    ) -> None:
        path = self._path_for(wallet_address)
        record = dict(payload)
        record["updated_at"] = int(time.time())
        if ttl_seconds > 0 and "expires_at" not in record:
            record["expires_at"] = time.time() + float(ttl_seconds)
        with self._lock:
            tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)

    def invalidate(self, wallet_address: str) -> None:
        path = self._path_for(wallet_address)
        with self._lock:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


class UnifiedHttpClient:
    """统一 HTTP 客户端包装：按配置选择 `httpx` 或 `curl_cffi` (TLS 浏览器指纹仿真)。"""

    def __init__(
        self,
        *,
        engine: str = "httpx",
        proxy_url: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
        timeout: float = 30.0,
    ):
        self.engine = str(engine or "httpx").strip().lower()
        self.proxy_url = proxy_url or None
        self.headers = dict(headers or {})
        self.timeout = float(timeout)

        if self.engine == "curl_cffi":
            try:
                from curl_cffi import requests as cc_requests  # type: ignore
            except ImportError as exc:
                raise RuntimeError(
                    "已配置 request.engine='curl_cffi' 但尚未安装依赖，请执行: pip install curl_cffi"
                ) from exc
            proxies = {"http": self.proxy_url, "https": self.proxy_url} if self.proxy_url else None
            self._client: Any = cc_requests.Session(impersonate="chrome", proxies=proxies, timeout=self.timeout)
            if self.headers:
                self._client.headers.update(self.headers)
        elif self.engine == "httpx":
            self._client = httpx.Client(
                proxy=self.proxy_url,
                timeout=self.timeout,
                headers=self.headers,
                trust_env=False,
            )
        else:
            raise ValueError(f"不支持的 HTTP 引擎: {engine!r}（仅支持 'httpx' 或 'curl_cffi'）")

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        return self._client.request(method, url, **kwargs)

    def get(self, url: str, **kwargs: Any) -> Any:
        return self._client.get(url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Any:
        return self._client.post(url, **kwargs)

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass

    def __enter__(self) -> UnifiedHttpClient:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()
