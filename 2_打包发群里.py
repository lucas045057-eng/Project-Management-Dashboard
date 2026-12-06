#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工具 2：一键自动脱敏并打包发群里 (2_打包发群里.py)
============================================================
核心流程：
1. 选择 projects/ 下的任意项目（或传入外部项目目录路径）；
2. 在临时构建区拷贝纯净源码与模板，硬编码排除所有隐私文件：
   - 真实账号表 (*.csv，但保留 *.示例.csv / *.example.csv / _template.csv / 答案库.csv)
   - 私钥与配置目录 (config/ 下除 *.example.* / *.示例.* 外全部排除；wallets.txt / invite.txt / gas.txt / emails.txt / x_cookies.txt 等全部排除)
   - 抓包文件 (*.har) / 运行日志 (logs/ / *.log) / 缓存状态 (data/ 下除示例外全部排除)
   - 放行非敏感公开素材目录 `assets/`（如题库、话术、合约 ABI）
3. 自动为 V2 标准项目补齐 config/*.example.* 与 data/accounts.example.csv（旧项目兼容补 代理.json + accounts.示例.csv）；
4. 执行【双重正则安全红线扫描】+【最终 Zip 压缩包二次复核】：
   - 扫描 64 位疑似私钥、个人电脑路径、真实 auth_token=/ct0=、真实邮箱账密行、JSON 中非占位符敏感凭证；
   - 命中任何红线立即阻断打包、自动销毁产物并指出文件名与行号！
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

FACTORY_DIR = Path(__file__).resolve().parent
PROJECTS_DIR = FACTORY_DIR / "projects"
DIST_DIR = FACTORY_DIR / "dist_群发包"

# 允许出现在代码中的公开密码学常量或测试假私钥特征
SAFE_HEX64_PATTERNS = {
    "fffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141",  # secp256k1 N
    "918abd58fb16306b30ef3886514cfaebffecb4de43e82b6f8ec4795c43cfd800",  # FLOP Testnet 公开创世区块哈希
    "99c172c095340ace980631f9123544c6bebd4839f3437e463533422d8be2d631",  # FLOP Devnet 公开创世区块哈希
    "fac7959dbfe72f052e5a0c3c8d6530f202b02fd8f9f5ca3580ec8deb7797479e",  # Substrate 官方公开 Dev 助记词标准向量
    "0" * 64,
    "1" * 64,
    "2" * 64,
    "a" * 64,
    "f" * 64,
    "a1" * 32,
}

HEX64_RE = re.compile(r"\b(?:0x)?([0-9a-fA-F]{64})\b")
PERSONAL_PATH_RE = re.compile(
    r"([A-Za-z]:(?:\\\\|/)Users(?:\\\\|/)(?!example|user|your_name|alice|bob)[A-Za-z0-9._-]+(?:\\\\|/)(?:Desktop|Documents|\.ssh))",
    re.IGNORECASE,
)
AUTH_COOKIE_RE = re.compile(r"\b(?:auth_token|ct0)\s*=\s*([A-Za-z0-9_-]{20,})")
EMAIL_PASS_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}----[^\s]{4,}")

SENSITIVE_JSON_KEYS = {
    "api_key",
    "web_auth",
    "password",
    "twocaptcha_key",
    "yescaptcha_key",
    "capsolver_key",
    "auth_code",
}

EXCLUDE_DIRS = {
    "__pycache__",
    ".git",
    ".venv",
    "venv",
    ".pytest_cache",
    "node_modules",
    "logs",
    "_logs_archive",
    "_fx",
    "_dev",
    "sessions_qms",
    "qms_fingerprints_data",
    "account_logs",
    "account_states",
    "config_defaults",
    "sessions",
    "daily",
    "invites",
    "creative",
}

EXCLUDE_FILES_EXACT = {
    "wallets.txt",
    "invite.txt",
    "gas.txt",
    "gas_cold.txt",
    "emails.txt",
    "x_cookies.txt",
    "skip.txt",
    "privatekeys.txt",
    "keys.txt",
    "mnemonic.txt",
    "seed.txt",
    ".env",
    "代理.txt",
    "动态代理.txt",
    "proxy.txt",
    "proxies.txt",
    "proxy.json",
    "solver.json",
    "mail.json",
    "social.json",
    "credentials.txt",
    "token.txt",
    "cookies.txt",
    "discord_tokens.txt",
}

TEXT_AUDIT_EXTS = {
    ".py",
    ".js",
    ".mjs",
    ".json",
    ".yaml",
    ".yml",
    ".md",
    ".txt",
    ".csv",
    ".bat",
    ".sh",
    ".command",
    ".example",
}


def _is_example_name(name_lower: str) -> bool:
    return any(k in name_lower for k in ("example", "示例", "_template"))


def should_exclude_file(file_path: Path) -> bool:
    name_lower = file_path.name.lower()
    if name_lower in EXCLUDE_FILES_EXACT:
        return True
    if name_lower.endswith((".har", ".log", ".bak", ".tmp", ".pyc", ".db", ".db-shm", ".db-wal", ".sqlite", ".xlsx", ".zip", ".key", ".pem")):
        return True
    if ".bak-" in name_lower or name_lower.startswith("~$"):
        return True
    # CSV 过滤规则：只放行 .示例.csv / .example.csv / _template.csv / 答案库.csv
    if name_lower.endswith(".csv"):
        if any(k in name_lower for k in (".示例.csv", ".example.csv", "_template.csv", "答案库.csv")):
            return False
        return True
    parent_lowers = [p.lower() for p in file_path.parts[:-1]]
    # _dev/ 抓包资料与临时测试产物目录一律排除（永不进入群发包）
    if "_dev" in parent_lowers:
        return True
    # config/ 目录下除示例/模板文件外一律排除（排除所有真实钱包/代理/打码/业务配置）
    if "config" in parent_lowers and not _is_example_name(name_lower):
        return True
    # data/ 目录下除示例/模板文件外一律排除
    if "data" in parent_lowers and not _is_example_name(name_lower):
        return True
    return False


def is_suspicious_hex64(hex_str: str) -> bool:
    h = hex_str.lower()
    if h in SAFE_HEX64_PATTERNS:
        return False
    # 如果只由 1~3 种字符重复组成（如测试假 key），放行
    if len(set(h)) <= 3:
        return False
    return True


def _is_placeholder_secret(value: str) -> bool:
    s = value.strip()
    if not s:
        return True
    upper = s.upper()
    if upper.startswith("YOUR_") or upper in ("CHANGEME", "NONE", "NULL"):
        return True
    if any(k in s for k in ("在此填入", "示例", "请填", "xxx", "123456")):
        return True
    return False


def _audit_json_secrets(obj: Any, rel_label: str, path_prefix: str = "") -> list[str]:
    findings: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_path = f"{path_prefix}.{k}" if path_prefix else str(k)
            if str(k).lower() in SENSITIVE_JSON_KEYS and isinstance(v, str):
                if not _is_placeholder_secret(v):
                    findings.append(f"[JSON敏感凭证残留] {rel_label}:{key_path} 非空且非占位符")
            else:
                findings.extend(_audit_json_secrets(v, rel_label, key_path))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            findings.extend(_audit_json_secrets(item, rel_label, f"{path_prefix}[{idx}]"))
    return findings


def _audit_text_content(content: str, rel_label: str) -> list[str]:
    findings: list[str] = []
    for lineno, line in enumerate(content.splitlines(), start=1):
        m_path = PERSONAL_PATH_RE.search(line)
        if m_path:
            findings.append(f"[个人路径残留] {rel_label}:{lineno} -> 命中 '{m_path.group(0)}'")

        for m_ck in AUTH_COOKIE_RE.finditer(line):
            val = m_ck.group(1)
            if not _is_placeholder_secret(val):
                findings.append(f"[疑似X登录态Cookie] {rel_label}:{lineno} -> {val[:4]}...{val[-4:]}")

        m_mail = EMAIL_PASS_RE.search(line)
        if m_mail and not _is_placeholder_secret(line) and "example@" not in line.lower():
            findings.append(f"[疑似邮箱账密行] {rel_label}:{lineno}")

        line_lower = line.lower()
        if not any(tag in line_lower for tag in ("sha256", "keccak", "bytecode", "topic", "code_hash", "digest")):
            for m_hex in HEX64_RE.finditer(line):
                hex_val = m_hex.group(1)
                if is_suspicious_hex64(hex_val):
                    findings.append(f"[疑似64位私钥/哈希] {rel_label}:{lineno} -> {hex_val[:8]}...{hex_val[-6:]}")

    if rel_label.lower().endswith(".json"):
        try:
            parsed = json.loads(content)
            findings.extend(_audit_json_secrets(parsed, rel_label))
        except Exception:
            pass

    return findings


def security_audit_directory(build_dir: Path) -> list[str]:
    """扫描构建目录中的所有文本文件，确保不含真实私钥、Cookie、邮箱账密、JSON 凭证或个人电脑路径。"""
    findings: list[str] = []
    for root, _, files in os.walk(build_dir):
        for fname in files:
            fpath = Path(root) / fname
            if fpath.suffix.lower() not in TEXT_AUDIT_EXTS:
                continue
            rel = fpath.relative_to(build_dir).as_posix()
            try:
                content = fpath.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            findings.extend(_audit_text_content(content, rel))
    return findings


def verify_zip_package(zip_path: Path) -> list[str]:
    """生成压缩包后强制执行二次扫描：发现任何被禁文件或敏感字符串即报错。"""
    findings: list[str] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            posix = PurePosixPath(info.filename)
            # 去掉外层 <proj_name>/ 再做排除规则校验
            inner_parts = posix.parts[1:] if len(posix.parts) > 1 else posix.parts
            if should_exclude_file(Path(*inner_parts)):
                findings.append(f"[Zip含禁止文件] {info.filename}")
                continue
            if posix.suffix.lower() in TEXT_AUDIT_EXTS:
                try:
                    raw = zf.read(info.filename).decode("utf-8", errors="ignore")
                    findings.extend(_audit_text_content(raw, info.filename))
                except Exception:
                    pass
    return findings


def _is_v2_project(project_path: Path, stage_dir: Path) -> bool:
    return (
        (project_path / ".autofactory_project").exists()
        or (stage_dir / ".autofactory_project").exists()
        or (project_path / "config").is_dir()
        or (stage_dir / "app").is_dir()
    )


def _ensure_v2_stage_examples(stage_dir: Path) -> None:
    """为 V2 标准项目在打包产物里补齐 config/*.example.* 与 data/accounts.example.csv。"""
    sys.path.insert(0, str(FACTORY_DIR / "core_lib"))
    from py_lib.config_loader import write_example_configs
    from py_lib.storage_account import AccountLedgerStore

    write_example_configs(stage_dir / "config")
    data_example = stage_dir / "data" / "accounts.example.csv"
    data_example.parent.mkdir(parents=True, exist_ok=True)
    if not data_example.exists():
        cols = AccountLedgerStore.DEFAULT_COLUMNS
        data_example.write_text(",".join(cols) + "\n", encoding="utf-8-sig")


def package_project(project_path: Path) -> Path:
    if not project_path.exists():
        raise FileNotFoundError(f"找不到项目目录: {project_path}")

    proj_name = project_path.name
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=f"pack_{proj_name}_") as tmp_root:
        stage_dir = Path(tmp_root) / proj_name
        stage_dir.mkdir(parents=True, exist_ok=True)

        # 1. 复制过滤后的纯净文件
        for root, dirs, files in os.walk(project_path):
            dirs[:] = [
                d
                for d in dirs
                if d not in EXCLUDE_DIRS and d.lower() not in EXCLUDE_DIRS and not d.endswith("-脱敏分享版")
            ]
            rel_root = Path(root).relative_to(project_path)
            for f in files:
                src_file = Path(root) / f
                if should_exclude_file(src_file.relative_to(project_path)):
                    continue
                dst_file = stage_dir / rel_root / f
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst_file)

        # 2. 按项目版本补齐脱敏配置示例（V2 放 config/*.example.*；V1 放根目录脱敏 代理.json）
        if _is_v2_project(project_path, stage_dir):
            _ensure_v2_stage_examples(stage_dir)
        else:
            if (project_path / "代理.json").exists() or (stage_dir / "main.py").exists():
                sys.path.insert(0, str(FACTORY_DIR / "core_lib"))
                from py_lib.proxyman import create_default_proxy_json
                clean_proxy = create_default_proxy_json(desensitized=True)
                (stage_dir / "代理.json").write_text(
                    json.dumps(clean_proxy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )

            example_csvs = list(stage_dir.glob("*.示例.csv")) + list(stage_dir.glob("*.example.csv"))
            if not example_csvs and (stage_dir / "main.py").exists():
                sys.path.insert(0, str(FACTORY_DIR))
                from importlib import import_module
                new_proj_mod = import_module("1_新建项目")
                new_proj_mod.create_example_csv(stage_dir / "accounts.示例.csv")

        # 3. 执行双重正则安全红线审计
        findings = security_audit_directory(stage_dir)
        if findings:
            print("\n🚨 【安全审计拦截】检测到待打包文件中存在疑似未脱敏内容：")
            for item in findings:
                print(f"   ❌ {item}")
            raise RuntimeError("打包已自动中止！请先清理上述敏感内容后再打包。")

        # 4. 生成 .zip 压缩包并执行产物二次复核
        date_tag = datetime.now().strftime("%Y%m%d")
        zip_path = DIST_DIR / f"{proj_name}_脱敏版_{date_tag}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, _, files in os.walk(stage_dir):
                for f in sorted(files):
                    full_p = Path(root) / f
                    arcname = full_p.relative_to(Path(tmp_root))
                    zf.write(full_p, arcname.as_posix())

        zip_findings = verify_zip_package(zip_path)
        if zip_findings:
            zip_path.unlink(missing_ok=True)
            print("\n🚨 【Zip 产物复核拦截】发现遗留敏感内容，已删除压缩包：")
            for item in zip_findings:
                print(f"   ❌ {item}")
            raise RuntimeError("Zip 产物复核失败，已销毁产物。")

        return zip_path


def main() -> None:
    parser = argparse.ArgumentParser(description="一键脱敏打包项目发群里")
    parser.add_argument("project", nargs="?", help="项目名称（位于 projects/ 下）或任意项目文件夹的完整路径")
    args = parser.parse_args()

    print("=" * 64)
    print(" 📦 Auto-Factory 一键自动脱敏打包器 (含私钥/凭证/路径三重复核)")
    print("=" * 64)

    target_arg = (args.project or "").strip()
    if not target_arg:
        projs = sorted([p for p in PROJECTS_DIR.iterdir() if p.is_dir()]) if PROJECTS_DIR.exists() else []
        if projs:
            print("当前 projects/ 下的项目列表：")
            for idx, p in enumerate(projs, start=1):
                print(f"  {idx} - {p.name}")
        target_arg = input("\n请输入要打包的项目名称、序号或外部文件夹路径: ").strip()
        if target_arg.isdigit() and projs:
            idx = int(target_arg) - 1
            if 0 <= idx < len(projs):
                target_path = projs[idx]
            else:
                print("❌ 序号超出范围！")
                return
        else:
            target_path = PROJECTS_DIR / target_arg if (PROJECTS_DIR / target_arg).exists() else Path(target_arg)
    else:
        target_path = PROJECTS_DIR / target_arg if (PROJECTS_DIR / target_arg).exists() else Path(target_arg)

    zip_file = package_project(target_path.resolve())
    print("\n✅ 安全审计与 Zip 产物复核全部通过（0 私钥/Cookie/凭证/个人路径残留）！")
    print(f"🎉 群发纯净包已生成: {zip_file}")
    print("👉 群友直接解压覆盖即可更新代码，绝不会冲掉群友自己的 config/ 与 data/！")


if __name__ == "__main__":
    main()
