#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Auto-Factory 共创仓库 CI 安全防泄露与跨平台规范守门员 (scripts/ci_security_audit.py)
====================================================================================
零外部依赖（仅用 Python 标准库），供本地自检与 GitHub Actions PR 门禁共同调用：
1. 禁止提交敏感/运行态文件（mac_connection.json、真实 config/data、_dev/、hub/data/、私钥/Token 等）；
2. 正则扫描全仓文本，拦截真实私钥、助记词、GitHub Token、X Cookie、邮箱账密、代理账密与个人路径；
3. 强制检查跨平台换行符（.sh/.command/.plist.template 必须纯 LF；根目录 .bat 必须纯 ASCII + CRLF）；
4. 校验所有 Markdown 内部相对链接零断链。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parent.parent

SKIP_WALK_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    "venv",
    "node_modules",
    ".runtime",
    "logs",
    "dist_群发包",
    "dist_releases",
}

FORBIDDEN_EXACT_FILENAMES = {
    "mac_connection.json",
    "live_clash_ports.json",
    "port_map.json",
    "oauth_state.json",
    "mcp_secrets.json",
    "hub.db",
    "wallets.txt",
    "privatekeys.txt",
    "mnemonic.txt",
    "seed.txt",
    "x_cookies.txt",
    "emails.txt",
    "proxy.json",
    "solver.json",
    "mail.json",
    "social.json",
    "config.json",
    ".env",
}

FORBIDDEN_SUFFIXES = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".token",
    ".har",
    ".pcap",
    ".afpkg",
    ".db",
    ".sqlite",
    ".log",
)

TEXT_SCAN_EXTS = {
    ".py",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".json",
    ".yaml",
    ".yml",
    ".md",
    ".txt",
    ".csv",
    ".bat",
    ".sh",
    ".command",
    ".ps1",
    ".html",
    ".css",
    ".toml",
}

SAFE_HEX64 = {
    "fffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141",
    "918abd58fb16306b30ef3886514cfaebffecb4de43e82b6f8ec4795c43cfd800",
    "99c172c095340ace980631f9123544c6bebd4839f3437e463533422d8be2d631",
    "fac7959dbfe72f052e5a0c3c8d6530f202b02fd8f9f5ca3580ec8deb7797479e",
    "ac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80",
    "0" * 64,
    "1" * 64,
    "2" * 64,
    "a" * 64,
    "f" * 64,
    "a1" * 32,
}

HEX64_RE = re.compile(r"\b(?:0x)?([0-9a-fA-F]{64})\b")
GH_TOKEN_RE = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")
AUTH_COOKIE_RE = re.compile(r"\b(?:auth_token|ct0)\s*=\s*([A-Za-z0-9_-]{20,})")
EMAIL_PASS_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}----[^\s]{4,}")
MNEMONIC_LINE_RE = re.compile(
    r"\b(?:mnemonic|seed(?:\s*phrase)?|助记词)\b\s*[:=]\s*['\"]?([a-z]+(?:\s+[a-z]+){11,23})['\"]?",
    re.IGNORECASE,
)
PROXY_CREDS_RE = re.compile(r"https?://[^/\s:@]+:[^/\s:@]{4,}@[^/\s]+", re.IGNORECASE)
PERSONAL_WIN_PATH_RE = re.compile(
    r"[A-Za-z]:(?:\\\\|/)Users(?:\\\\|/)(?!example|user|your_name|alice|bob|runner|administrator)[A-Za-z0-9._-]+(?:\\\\|/)(?:Desktop|Documents|\.ssh)",
    re.IGNORECASE,
)
MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")

PLACEHOLDER_WORDS = (
    "example",
    "示例",
    "在此填入",
    "请填",
    "your_",
    "your-",
    "changeme",
    "xxx",
    "123456",
    "dummy",
    "placeholder",
    "user:pass@host",
    "username:password@host",
)
DUMMY_PROXY_HOSTS = ("host:", "host/", "proxy_host", "your_host", "example", "localhost", "127.0.0.1")


def _is_example_name(name: str) -> bool:
    low = name.lower()
    return any(k in low for k in ("example", "示例", "_template")) or low == ".gitkeep"


def _has_placeholder(text: str) -> bool:
    low = text.lower()
    return any(w in low for w in PLACEHOLDER_WORDS)


def _is_proxy_placeholder(url_match: str) -> bool:
    if _has_placeholder(url_match):
        return True
    if "://" not in url_match or "@" not in url_match:
        return False
    after = url_match.split("://", 1)[1]
    creds, _, host = after.rpartition("@")
    if ":" not in creds:
        return False
    user, pwd = creds.split(":", 1)
    if ("{" in pwd and "}" in pwd) or ("<" in pwd and ">" in pwd) or ("${" in pwd):
        return True
    if user.strip().lower() in {"user", "user1", "username", "test", "demo", "proxyuser", "acc"}:
        return True
    if pwd.strip().lower() in {"pass", "pass1", "pwd", "password", "testpass", "demo", "secret", "1234", "123456"}:
        return True
    host_l = host.strip().strip("`'\",;)]}").lower()
    return any(host_l.startswith(h) for h in DUMMY_PROXY_HOSTS)


def collect_target_files(root: Path) -> list[Path]:
    """若为 Git 仓库则优先扫描 Git 已追踪 + 未忽略的新文件；否则递归遍历目录。"""
    if (root / ".git").exists():
        try:
            res = subprocess.run(
                ["git", "-c", "core.quotePath=false", "ls-files", "-co", "--exclude-standard"],
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            if res.returncode == 0:
                files: list[Path] = []
                for line in res.stdout.splitlines():
                    rel = line.strip()
                    if not rel:
                        continue
                    p = root / Path(*PurePosixPath(rel).parts)
                    if p.is_file():
                        files.append(p)
                return sorted(set(files))
        except Exception:
            pass

    out: list[Path] = []
    for cur_root, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_WALK_DIRS)
        for f in sorted(files):
            p = Path(cur_root) / f
            if p.is_file():
                out.append(p)
    return out


def audit_repository(root: Path = REPO_ROOT) -> list[str]:
    """执行全仓安全防泄露、跨平台换行符与 Markdown 断链审计，返回违规列表。"""
    root = Path(root).resolve()
    errors: list[str] = []
    files = collect_target_files(root)

    for p in files:
        rel = p.relative_to(root).as_posix()
        parts = PurePosixPath(rel).parts
        parts_low = [x.lower() for x in parts]
        name_low = parts_low[-1]

        # 1. 违禁文件名/路径检查
        if name_low.startswith("._"):
            errors.append(f"[forbidden_file] {rel}: macOS AppleDouble 隐藏文件禁止入库")
            continue
        if name_low in FORBIDDEN_EXACT_FILENAMES and not _is_example_name(name_low):
            if not (rel == "projects.yaml"):
                errors.append(f"[forbidden_file] {rel}: 敏感/运行态文件禁止入库")
                continue
        if any(name_low.endswith(suf) for suf in FORBIDDEN_SUFFIXES) and not _is_example_name(name_low):
            errors.append(f"[forbidden_suffix] {rel}: 禁止提交密钥/抓包/数据库/日志文件")
            continue
        if len(parts_low) >= 2 and parts_low[0] == "hub" and parts_low[1] == "data":
            errors.append(f"[forbidden_dir] {rel}: hub/data 运行态数据库与日志禁止入库")
            continue
        if "_dev" in parts_low[:-1]:
            if not (parts_low[0] == "templates" and name_low == "readme.md"):
                errors.append(f"[forbidden_dir] {rel}: _dev 抓包/调试脏区文件禁止入库")
                continue
        if len(parts_low) >= 4 and parts_low[0] == "projects" and parts_low[2] in ("config", "data"):
            if not _is_example_name(name_low):
                errors.append(f"[forbidden_user_data] {rel}: projects/*/config 与 data 仅允许提交 *.example.* 模板")
                continue

        # 2. 跨平台换行符规范检查
        raw = p.read_bytes()
        if name_low.endswith((".sh", ".command", ".plist.template")):
            if b"\r" in raw:
                errors.append(f"[line_ending] {rel}: Shell/macOS 脚本必须使用纯 LF 换行符")
        if len(parts) == 1 and name_low.endswith(".bat"):
            if not raw.isascii():
                errors.append(f"[bat_encoding] {rel}: 根目录 .bat 必须为纯 ASCII，防止中文 Windows cmd 乱码")
            if b"\r\n" not in raw or b"\n" in raw.replace(b"\r\n", b""):
                errors.append(f"[bat_crlf] {rel}: 根目录 .bat 必须使用纯 CRLF 换行符")

        # 3. 文本内容敏感信息扫描
        if p.suffix.lower() not in TEXT_SCAN_EXTS:
            continue
        text = raw.decode("utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), start=1):
            # 跳过审计脚本自身的正则定义行
            if rel in ("scripts/ci_security_audit.py", "2_打包发群里.py"):
                continue

            if GH_TOKEN_RE.search(line) and not _has_placeholder(line):
                errors.append(f"[gh_token] {rel}:{lineno} -> 疑似 GitHub Token 明文")

            m_ck = AUTH_COOKIE_RE.search(line)
            if m_ck and not _has_placeholder(m_ck.group(1)):
                errors.append(f"[auth_cookie] {rel}:{lineno} -> 疑似真实登录态 Cookie")

            if EMAIL_PASS_RE.search(line) and not _has_placeholder(line):
                errors.append(f"[email_password] {rel}:{lineno} -> 疑似邮箱明文密码行")

            m_mn = MNEMONIC_LINE_RE.search(line)
            if m_mn and not _has_placeholder(m_mn.group(1)):
                words = set(m_mn.group(1).lower().split())
                if not words.issubset({"test", "junk", "abandon", "about", "word"}):
                    errors.append(f"[mnemonic] {rel}:{lineno} -> 疑似助记词明文")

            for m_px in PROXY_CREDS_RE.finditer(line):
                if not _is_proxy_placeholder(m_px.group(0)):
                    errors.append(f"[proxy_creds] {rel}:{lineno} -> 疑似包含真实代理账密")

            if PERSONAL_WIN_PATH_RE.search(line) and not _has_placeholder(line):
                errors.append(f"[personal_path] {rel}:{lineno} -> 疑似包含个人电脑绝对路径")

            for m_hex in HEX64_RE.finditer(line):
                val = m_hex.group(1).lower()
                if val in SAFE_HEX64 or "000000" in val:
                    continue
                low_ln = line.lower()
                if any(k in low_ln for k in ("sha256", "hash", "digest", "example", "checksum", "commit")):
                    continue
                errors.append(f"[hex64_secret] {rel}:{lineno} -> 疑似 64 位十六进制密钥/私钥")

        # 4. Markdown 内部相对链接检查
        if p.suffix.lower() == ".md":
            for m_lk in MD_LINK_RE.finditer(text):
                target = m_lk.group(1).strip()
                if not target or target.startswith(("http://", "https://", "mailto:", "file://", "#")):
                    continue
                resolved = (p.parent / target).resolve()
                if not resolved.exists():
                    errors.append(f"[broken_link] {rel} -> 相对链接目标不存在: {target}")

    return errors


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass

    errors = audit_repository(REPO_ROOT)
    if errors:
        print(f"🚨 CI 安全与规范审计未通过（共发现 {len(errors)} 处问题）：")
        for err in errors:
            print(f"   ❌ {err}")
        return 1
    print("✅ CI 安全防泄露、换行符规范与 Markdown 断链审计全部通过（0 告警）！")
    return 0


if __name__ == "__main__":
    sys.exit(main())
