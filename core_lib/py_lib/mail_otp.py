# -*- coding: utf-8 -*-
"""
邮箱验证码接收底座 (lib/mail_otp.py)
============================================================
吸收自 Alphio v13 实战经验：
1. 宽容解析 `config/emails.txt`（支持 `----`、标签式、竖线/逗号/空格等多种格式）；
2. 小水滴 / 不急点双通道降级：有 `web_auth` 优先走网页列表 + HeiEmail，失败或未配自动回退 `api.bujidian.com/getMailInfo`；
3. 休眠邮箱自动唤醒：轮询超时且开启 `wake_on_timeout` 时调 `rouseMailbox` 唤醒再查；
4. 新鲜度快照防旧码：发码前记录已有 6 位码，轮询剥离 HTML/CSS/JS 提取新到达的验证码；
5. 全程 `mask_email()` 脱敏打印。
"""
from __future__ import annotations

import html
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

import httpx

BUJIDIAN_MAIL_URL = "https://api.bujidian.com/getMailInfo"
BUJIDIAN_WEB_SEARCH_URL = "https://web.bujidian.net/searchMailboxList"
HEIEMAIL_MAIL_URL_TEMPLATE = "https://api{node}.heiemail.com/getMailListOne"
BUJIDIAN_ROUSE_URL = "https://api.heiemail.com/rouseMailbox"

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

MAILBOX_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
MAILBOX_LABEL_RE = re.compile(
    r"(?i)(?<![\w\-:])(邮箱地址|邮箱|email|account|账号|用户名|username|user|"
    r"邮箱密码|密码|password|pass|pwd|client[_\s-]?id|客户端id|授权码|auth[_\s-]?code|authcode)\s*[:：=]"
)

DEFAULT_CODE_PATTERNS = (
    r"(?:with\s+the\s+code\s+below|code\s+below)\s*[:：-]?\s*(?<!\d)(\d{6})(?!\d)",
    r"verify\s+your\s+email\s+address.{0,180}?(?<!\d)(\d{6})(?!\d)",
    r"verification\s+code(?:\s+is|:|：)?\s*(?<!\d)(\d{6})(?!\d)",
    r"verify\s+code(?:\s+is|:|：)?\s*(?<!\d)(\d{6})(?!\d)",
    r"one[- ]time\s+(?:password|code|passcode)(?:\s+is|:|：)?\s*(?<!\d)(\d{6})(?!\d)",
    r"验证码.{0,60}?(?<!\d)(\d{6})(?!\d)",
)


@dataclass(frozen=True)
class Mailbox:
    email: str
    mail_password: str
    client_id: str = ""
    auth_code: str = ""


def mask_email(email: str) -> str:
    """脱敏打印邮箱地址（如 ab***@domain.com）。"""
    s = str(email or "").strip()
    if "@" not in s:
        return s
    left, domain = s.split("@", 1)
    if len(left) <= 2:
        masked = left[0] + "***" if left else "***"
    else:
        masked = left[:2] + "***" + left[-1]
    return f"{masked}@{domain}"


def _clean_val(value: str) -> str:
    return str(value or "").strip().strip('"').strip("'")


def _label_name(label: str) -> str:
    norm = re.sub(r"[\s_-]+", "", str(label or "").lower())
    if norm in ("邮箱地址", "邮箱", "email", "account", "账号", "用户名", "username", "user"):
        return "email"
    if norm in ("邮箱密码", "密码", "password", "pass", "pwd"):
        return "password"
    if norm in ("clientid", "客户端id"):
        return "client_id"
    return "auth_code"


def parse_mailbox_line(
    line: str,
    *,
    fallback_client_id: str = "",
    fallback_auth_code: str = "",
) -> Optional[Mailbox]:
    """解析单行邮箱记录，兼容 `email----pwd----cid----auth`、标签格式和常见分隔符。"""
    text = str(line or "").strip()
    if not text or text.startswith("#") or "示例" in text or "在此填入" in text:
        return None

    # 1. 标签格式（如 邮箱: xxx 密码: yyy）
    matches = list(MAILBOX_LABEL_RE.finditer(text))
    if matches:
        fields: dict[str, str] = {}
        for idx, match in enumerate(matches):
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            val = _clean_val(text[match.end() : end].strip(" \t|,;；，"))
            key = _label_name(match.group(1))
            if key not in fields or val:
                fields[key] = val
        email_m = MAILBOX_EMAIL_RE.search(fields.get("email", ""))
        email_val = email_m.group(0) if email_m else _clean_val(fields.get("email", ""))
        if email_val and "@" in email_val:
            return Mailbox(
                email=email_val,
                mail_password=_clean_val(fields.get("password", "")),
                client_id=_clean_val(fields.get("client_id", "")) or fallback_client_id,
                auth_code=_clean_val(fields.get("auth_code", "")) or fallback_auth_code,
            )

    # 2. 分隔符格式（---- / | / 制表符 / 逗号 / 分号 / 空格）
    if "----" in text:
        parts = [p.strip() for p in text.split("----") if p.strip()]
    else:
        parts = [p.strip() for p in re.split(r"[\t|,;；]+|\s{2,}|\s+", text) if p.strip()]

    email_idx = next((i for i, p in enumerate(parts) if MAILBOX_EMAIL_RE.search(p)), None)
    if email_idx is None:
        return None
    email_m = MAILBOX_EMAIL_RE.search(parts[email_idx])
    email_val = email_m.group(0) if email_m else parts[email_idx]
    after = parts[email_idx + 1 :]
    before = parts[:email_idx]
    if after:
        pwd = after[0]
        extras = after[1:]
    elif before:
        pwd = before[-1]
        extras = before[:-1]
    else:
        return None

    cid = _clean_val(extras[0]) if len(extras) >= 1 else _clean_val(fallback_client_id)
    acode = _clean_val(extras[1]) if len(extras) >= 2 else _clean_val(fallback_auth_code)
    return Mailbox(email=email_val, mail_password=_clean_val(pwd), client_id=cid, auth_code=acode)


def load_mailboxes(path: str | Path, mail_cfg: Optional[dict[str, Any]] = None) -> list[Mailbox]:
    p = Path(path)
    if not p.is_file():
        return []
    bcfg = (mail_cfg or {}).get("bujidian") or {}
    fb_cid = str(bcfg.get("client_id") or "").strip()
    fb_auth = str(bcfg.get("auth_code") or "").strip()
    out: list[Mailbox] = []
    for raw_line in p.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        box = parse_mailbox_line(raw_line, fallback_client_id=fb_cid, fallback_auth_code=fb_auth)
        if box is not None:
            out.append(box)
    return out


def visible_mail_text(body: object) -> str:
    """剥离 HTML <style>/<script>/标签与注释，还原纯文本。"""
    raw = str(body or "")
    cleaned = re.sub(r"(?is)<(style|script)\b[^>]*>.*?</\1>", " ", raw)
    cleaned = re.sub(r"(?s)<!--.*?-->", " ", cleaned)
    text = html.unescape(re.sub(r"<[^>]+>", " ", cleaned))
    return re.sub(r"\s+", " ", text).strip()


def extract_mail_contents(body: object) -> list[str]:
    """收集接口返回结构中的全部候选邮件正文内容。"""
    out: list[str] = []

    def _add(val: object, *, allow_message: bool = False) -> None:
        if isinstance(val, str):
            t = val.strip()
            if not t:
                return
            if allow_message:
                low = t.lower()
                if not any(m in low for m in ("verify", "code", "验证码", "<html", "<!doctype")):
                    return
            if t not in out:
                out.append(t)
        elif isinstance(val, (list, dict)):
            _walk(val)

    def _walk(node: object) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item)
            return
        if not isinstance(node, dict):
            return
        for k in ("content", "html", "text", "body"):
            if k in node:
                _add(node.get(k))
        for k in ("data", "list", "items", "mails", "messages", "mail_list", "mailList"):
            if k in node:
                _add(node.get(k))
        if "message" in node:
            mv = node.get("message")
            _add(mv, allow_message=not isinstance(mv, (dict, list)))

    if isinstance(body, str):
        if body.strip():
            out.append(body.strip())
    elif isinstance(body, (dict, list)):
        _walk(body)
    return out


def extract_verification_codes(body: object, extra_patterns: tuple[str, ...] | list[str] = ()) -> list[str]:
    """从邮件正文（HTML 或文本）中提取 6 位数字验证码列表。"""
    text = visible_mail_text(body)
    found: list[str] = []
    for pat in tuple(extra_patterns or ()) + DEFAULT_CODE_PATTERNS:
        for m in re.finditer(pat, text, flags=re.I):
            code = m.group(1) if m.lastindex else m.group(0)
            if code and code not in found:
                found.append(code)
    if found:
        return found
    candidates = re.findall(r"(?<!\d)(\d{6})(?!\d)", text)
    unique = list(dict.fromkeys(candidates))
    return unique if len(unique) == 1 else []


def select_fresh_verification_code(
    contents: list[str],
    ignored_codes: Optional[set[str]] = None,
    extra_patterns: tuple[str, ...] | list[str] = (),
) -> Optional[str]:
    ignored = {str(x) for x in (ignored_codes or set()) if x}
    for content in contents:
        for code in extract_verification_codes(content, extra_patterns=extra_patterns):
            if code not in ignored:
                return code
    return None


def extract_bujidian_auth_from_har(path: str | Path) -> str:
    """只从 HAR 的小水滴接口请求体中提取 `auth` 参数（不读 Cookie）。"""
    try:
        har = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return ""
    auth_values: list[str] = []
    entries = har.get("log", {}).get("entries", []) if isinstance(har, dict) else []
    for entry in entries if isinstance(entries, list) else []:
        req = entry.get("request", {}) if isinstance(entry, dict) else {}
        parsed = urlsplit(str(req.get("url") or ""))
        endpoint = (parsed.netloc.lower(), parsed.path)
        if endpoint not in {("api.heiemail.com", "/rouseMailbox"), ("web.bujidian.net", "/searchMailboxList")}:
            continue
        post_data = req.get("postData") or {}
        for item in post_data.get("params", []) if isinstance(post_data, dict) else []:
            if isinstance(item, dict) and str(item.get("name") or "").lower() == "auth":
                val = str(item.get("value") or "").strip()
                if val:
                    auth_values.append(val)
        text = str(post_data.get("text") or "") if isinstance(post_data, dict) else ""
        m = re.search(r'name=["\']auth["\']\s*\r?\n\r?\n([^\r\n]+)', text, flags=re.I)
        if m and m.group(1).strip():
            auth_values.append(m.group(1).strip())
        else:
            try:
                body = json.loads(text)
                if isinstance(body, dict) and str(body.get("auth") or "").strip():
                    auth_values.append(str(body["auth"]).strip())
            except Exception:
                pass
    return auth_values[-1] if auth_values else ""


class BujidianMailClient:
    """小水滴 / HeiEmail 双通道接码客户端（含唤醒休眠与新鲜度快照）。"""

    def __init__(self, mail_cfg: Optional[dict[str, Any]] = None, logger: Any = None):
        cfg = dict(mail_cfg or {})
        bcfg = dict(cfg.get("bujidian") or {})
        self.web_auth = str(bcfg.get("web_auth") or "").strip()
        self.server_node = str(bcfg.get("server_node") or "4").strip() or "4"
        self.sender = str(bcfg.get("sender") or "").strip()
        self.fetch_num = max(1, int(bcfg.get("fetch_num") or 5))
        self.wake_on_timeout = bool(bcfg.get("wake_on_timeout", True))
        self.wake_wait_seconds = max(0.0, float(bcfg.get("wake_wait_seconds", 3)))
        self.wait_seconds = max(1.0, float(cfg.get("wait_seconds", 30)))
        self.poll_interval_seconds = max(0.5, float(cfg.get("poll_interval_seconds", 6)))
        self.extra_patterns = list(cfg.get("code_patterns") or [])
        self.logger = logger

    def _headers(self) -> dict[str, str]:
        return {
            "accept": "application/json, text/plain, */*",
            "origin": "https://web.bujidian.net",
            "referer": "https://web.bujidian.net/",
            "user-agent": DEFAULT_UA,
        }

    def _find_mailbox_id(self, client: httpx.Client, email: str) -> str:
        resp = client.post(
            BUJIDIAN_WEB_SEARCH_URL,
            json={"keyword": email, "auth": self.web_auth, "page": 1},
            headers={**self._headers(), "content-type": "application/json;charset=UTF-8"},
        )
        body = resp.json()
        entries = body.get("body", []) if isinstance(body, dict) else []
        target = email.lower()
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or entry.get("email") or "").strip().lower()
            packed = str(entry.get("mailbox") or "").strip().lower()
            if name == target or packed.startswith(target + "----"):
                return str(entry.get("id") or "").strip()
        return ""

    def fetch_mail(self, mailbox: Mailbox, *, proxy_url: Optional[str] = None) -> tuple[bool, list[str], str]:
        """拉取候选邮件正文列表。返回 (是否成功, 正文列表, 错误信息)。"""
        proxy = (proxy_url or "").strip() or None
        web_err = ""
        with httpx.Client(proxy=proxy, timeout=25.0, trust_env=False) as client:
            if self.web_auth:
                try:
                    mid = self._find_mailbox_id(client, mailbox.email)
                    if mid:
                        url = HEIEMAIL_MAIL_URL_TEMPLATE.format(node=self.server_node)
                        resp = client.post(
                            url,
                            data={
                                "auth": self.web_auth,
                                "id": mid,
                                "num": str(self.fetch_num),
                                "type": "1",
                            },
                            headers=self._headers(),
                        )
                        contents = extract_mail_contents(resp.json())
                        if contents:
                            return True, contents, ""
                        web_err = "网页接口返回暂无邮件内容"
                    else:
                        web_err = "网页列表未找到邮箱ID"
                except Exception as exc:
                    web_err = f"网页接口异常: {exc}"

            # 兜底旧版 getMailInfo 接口
            try:
                params: dict[str, str] = {"name": mailbox.email, "pwd": mailbox.mail_password}
                if self.sender:
                    params["sender"] = self.sender
                resp = client.get(BUJIDIAN_MAIL_URL, params=params, headers={"accept": "application/json", "user-agent": DEFAULT_UA})
                contents = extract_mail_contents(resp.json())
                if contents:
                    return True, contents, ""
                old_err = "旧接口暂无邮件"
            except Exception as exc:
                old_err = f"旧接口异常: {exc}"

        return False, [], (f"{web_err}; {old_err}" if web_err else old_err)

    def wake_mailbox(self, mailbox: Mailbox, *, proxy_url: Optional[str] = None) -> tuple[bool, str]:
        """唤醒休眠中的小水滴邮箱。"""
        if not self.web_auth:
            return False, "未配置 web_auth，无法执行休眠邮箱唤醒"
        proxy = (proxy_url or "").strip() or None
        try:
            with httpx.Client(proxy=proxy, timeout=25.0, trust_env=False) as client:
                mid = self._find_mailbox_id(client, mailbox.email)
                if not mid:
                    return False, "未找到邮箱 ID"
                resp = client.post(
                    BUJIDIAN_ROUSE_URL,
                    data={"auth": self.web_auth, "id": mid},
                    headers=self._headers(),
                )
                body = resp.json()
                if isinstance(body, dict) and str(body.get("status")) == "10000":
                    return True, "邮箱唤醒成功"
                return False, str(body.get("message") if isinstance(body, dict) else body)[:150]
        except Exception as exc:
            return False, f"唤醒请求异常: {exc}"

    def snapshot_codes(self, mailbox: Mailbox, *, proxy_url: Optional[str] = None) -> set[str]:
        """在发验证码之前拍快照，避免拿到旧验证码。"""
        ok, contents, _ = self.fetch_mail(mailbox, proxy_url=proxy_url)
        if not ok:
            return set()
        seen: set[str] = set()
        for content in contents:
            seen.update(extract_verification_codes(content, extra_patterns=self.extra_patterns))
        return seen

    def wait_for_fresh_code(
        self,
        mailbox: Mailbox,
        *,
        ignored_codes: Optional[set[str]] = None,
        proxy_url: Optional[str] = None,
        on_wake_resend: Optional[Callable[[], None]] = None,
    ) -> Optional[str]:
        """轮询等待新验证码；超时后自动唤醒休眠邮箱并重查一轮。"""
        ignored = set(ignored_codes or set())
        deadline = time.monotonic() + self.wait_seconds

        def _poll_once() -> Optional[str]:
            ok, contents, _ = self.fetch_mail(mailbox, proxy_url=proxy_url)
            if not ok:
                return None
            return select_fresh_verification_code(contents, ignored, extra_patterns=self.extra_patterns)

        while time.monotonic() < deadline:
            code = _poll_once()
            if code:
                return code
            time.sleep(min(self.poll_interval_seconds, max(0.0, deadline - time.monotonic())))

        if self.wake_on_timeout and self.web_auth:
            woke, msg = self.wake_mailbox(mailbox, proxy_url=proxy_url)
            if self.logger:
                self.logger.info(f"[{mask_email(mailbox.email)}] 接码超时尝试唤醒邮箱: {msg}")
            if woke:
                if self.wake_wait_seconds > 0:
                    time.sleep(self.wake_wait_seconds)
                if on_wake_resend is not None:
                    on_wake_resend()
                extra_deadline = time.monotonic() + min(self.wait_seconds, 20.0)
                while time.monotonic() < extra_deadline:
                    code = _poll_once()
                    if code:
                        return code
                    time.sleep(min(self.poll_interval_seconds, max(0.0, extra_deadline - time.monotonic())))
        return None
