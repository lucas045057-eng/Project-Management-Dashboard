# -*- coding: utf-8 -*-
"""
两级继承配置加载器 (lib/config_loader.py)
============================================================
加载优先级：内置纯净默认 -> 工厂全局 defaults_dir/ -> 项目 config_dir/ -> 环境变量覆盖。
硬安全规则：
1. 占位符/空字符串不覆盖上层已填真实值（但 bool False / int 0 可正常覆盖）。
2. wallets.txt / invite.txt / gas.txt / emails.txt 严禁全局继承，只读本项目 config/。
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Callable

from .paths import ProjectPaths

NEVER_INHERIT_FILES = {
    "wallets.txt",
    "accounts.txt",
    "sessions.json",
    "invite.txt",
    "gas.txt",
    "gas_cold.txt",
    "emails.txt",
}


def default_proxy_config(desensitized: bool = True) -> dict[str, Any]:
    """返回三模式 proxy.json 默认结构。"""
    return {
        "_说明": "三模式代理配置：mode 可选 direct / local_pool / dynamic。",
        "mode": "direct",
        "daily_timezone": "UTC",
        "rotate_tries": 5,
        "breaker_threshold": 5,
        "retry": {
            "max_retries": 3,
            "min_wait_seconds": 5,
            "max_wait_seconds": 60,
            "rate_limit_wait_seconds": 30,
            "respect_retry_after": True,
        },
        "local_pool": {
            "host": "127.0.0.1",
            "ports": "7000-7195",
            "ports_file": "",
            "assignment": "account",
            "check_ports": True,
            "connect_timeout": 0.5,
            "probe_egress": True,
            "probe_url": "http://www.gstatic.com/generate_204",
            "probe_timeout": 6.0,
            "probe_concurrency": 16,
            "rotate_on_429": True,
            "rotate_on_connect_error": True,
            "node_cooldown_seconds": 120,
            "blacklist_first_ttl": 300,
            "blacklist_ttl": 1800,
            "blacklist_floor": 8,
            "cooldown": 120,
        },
        "dynamic": {
            "scheme": "http",
            "host": "YOUR_PROXY_HOST:PORT" if desensitized else "",
            "username": "YOUR_USER-sid-{session}-t-{sticky}",
            "password": "YOUR_PASSWORD",
            "session_style": "random",
            "sticky_minutes": 30,
            "max_accounts_per_ip": 1,
        },
    }


def default_solver_config() -> dict[str, Any]:
    """返回按需拉起 + 空闲关闭 + 云端兜底的 solver.json 默认结构。"""
    return {
        "_说明": "Turnstile / CF5秒盾 打码配置：支持按需拉起与超时自动关闭。",
        "enabled": True,
        "providers": ["local", "2captcha", "yescaptcha", "capsolver"],
        "pass_proxy": True,
        "match_ua": True,
        "retries": 2,
        "timeout_seconds": 120,
        "local": {
            "url": "http://127.0.0.1:3000",
            "type": "cftoken",
            "auto_start": True,
            "on_demand": True,
            "shutdown_on_exit": True,
            "idle_shutdown_seconds": 300,
            "windows_dir": "",
            "mac_dir": "~/auto-factory/shared/cf-clearance-scraper-main",
        },
        "online": {
            "twocaptcha": {"api_key": "", "pass_proxy": True},
            "yescaptcha": {"api_key": ""},
            "capsolver": {"api_key": ""},
        },
    }


def default_project_config() -> dict[str, Any]:
    """返回通用并发/延迟/请求/邀请/链上 Gas config.json 默认结构。"""
    return {
        "_说明": "项目通用参数：并发、批处理、延迟、请求引擎(httpx/curl_cffi)、邀请与可选链上Gas。",
        "daily_timezone": "UTC",
        "skip_done_today": True,
        "concurrency": {
            "workers": 5,
            "batch_size": 0,
            "batch_pause_seconds": [0, 0],
        },
        "delay": {
            "account_start_jitter_seconds": [1, 5],
            "between_actions_seconds": [2, 6],
            "between_accounts_seconds": [3, 10],
        },
        "request": {
            "engine": "httpx",
            "timeout_seconds": 30,
            "max_retries": 3,
            "retry_wait_seconds": 3,
        },
        "invite": {
            "enabled": False,
            "mode": "main_pool",
            "fixed_invite_code": "",
            "main_range": "all",
            "daily_cap_per_main": 10,
            "total_cap_per_main": 0,
            "workers": 5,
            "auto_generate_wallet": True,
            "do_tasks": True,
            "verify_after_run": True,
        },
        "gas": {
            "enabled": False,
            "chain_id": 56,
            "rpc_urls": [
                "https://bsc-dataseed.bnbchain.org",
                "https://bsc-dataseed.defibit.io",
            ],
            "fund_enabled": False,
            "sweep_enabled": False,
            "max_eth_per_day": 1.0,
        },
        "project": {
            "domain": "",
            "base_url": "",
            "frontend_url": "",
            "turnstile_sitekey": "",
        },
    }


def default_social_config() -> dict[str, Any]:
    """返回多开 Chrome 与 X/Google 账号对接 social.json 默认结构。"""
    return {
        "_说明": "多开浏览器(CDP)与 X/Google 账号对接配置。",
        "chrome_profiles": {
            "windows_root": "",
            "base_cdp_port": 9222,
            "index_offset": 0,
            "clone_temp_profile": True,
            "headless": True,
        },
        "twitter": {
            "mode": "cookie_http",
            "use_global_cookies": True,
            "cookies_file": "x_cookies.txt",
            "swap_x_twitter_host": True,
        },
        "google": {
            "mode": "windows_cdp_only",
        },
    }


def default_mail_config() -> dict[str, Any]:
    """返回邮箱验证码接收 mail.json 默认结构。"""
    return {
        "_说明": "邮箱验证码接收配置（支持小水滴网页/旧接口双通道与休眠唤醒）。",
        "enabled": False,
        "provider": "bujidian",
        "emails_file": "emails.txt",
        "bujidian": {
            "web_auth": "",
            "server_node": "4",
            "client_id": "",
            "auth_code": "",
            "sender": "",
            "fetch_num": 5,
            "wake_on_timeout": True,
            "wake_wait_seconds": 3,
        },
        "wait_seconds": 30,
        "poll_interval_seconds": 6,
        "code_patterns": [],
    }


def is_placeholder_value(val: Any) -> bool:
    """判断字符串配置值是否为空或占位符（bool 与 int/float 永不视为占位符）。"""
    if isinstance(val, bool) or isinstance(val, (int, float)):
        return False
    if val is None:
        return True
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return True
        upper = s.upper()
        if upper.startswith("YOUR_") or upper in ("CHANGEME", "NONE", "NULL"):
            return True
        if s.lower() in ("example.com", "https://api.example.com", "https://app.example.com"):
            return True
        if any(mark in s for mark in ("在此填入", "示例", "请填")):
            return True
    return False


def deep_merge_config(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """
    递归深度合并配置：
    - 字典类型逐层合并；
    - 子级为占位符或空字符串且上级已有真值时，保留上级真值（保护全局默认）；
    - bool False / 数值 0 允许正常覆盖上级。
    """
    result = copy.deepcopy(base)
    if not isinstance(override, dict):
        return result

    for k, ov_val in override.items():
        if k in result and isinstance(result[k], dict) and isinstance(ov_val, dict):
            result[k] = deep_merge_config(result[k], ov_val)
            continue

        if k in result:
            base_val = result[k]
            if isinstance(ov_val, list) and not ov_val and isinstance(base_val, list) and base_val:
                continue
            if is_placeholder_value(ov_val) and not is_placeholder_value(base_val):
                continue

        result[k] = copy.deepcopy(ov_val)
    return result


def _read_json_dict(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_merged_json(
    filename: str,
    default_factory: Callable[[], dict[str, Any]],
    paths: ProjectPaths,
    *,
    inherit_global: bool = True,
) -> dict[str, Any]:
    """按 Built-in -> Global defaults -> Project config -> Env 顺序合并 JSON 配置。"""
    if filename.lower() in NEVER_INHERIT_FILES:
        raise ValueError(f"安全限制：敏感资产文件 '{filename}' 禁止作为配置继承")

    merged = default_factory()

    if inherit_global and paths.defaults_dir is not None:
        global_data = _read_json_dict(paths.defaults_dir / filename)
        if global_data:
            merged = deep_merge_config(merged, global_data)

    proj_file = paths.config_dir / filename
    if not proj_file.is_file() and (paths.root / filename).is_file():
        proj_file = paths.root / filename
    proj_data = _read_json_dict(proj_file)
    if proj_data:
        merged = deep_merge_config(merged, proj_data)

    # 环境变量运行时注入（防止模板代码硬编码个人路径）
    if filename == "solver.json":
        env_solver = os.environ.get("AUTO_FACTORY_LOCAL_SOLVER_DIR", "").strip()
        if env_solver:
            local_sec = merged.setdefault("local", {})
            if os.name == "nt":
                local_sec["windows_dir"] = env_solver
            else:
                local_sec["mac_dir"] = env_solver
    elif filename == "social.json":
        env_profiles = os.environ.get("AUTO_FACTORY_CHROME_PROFILES_DIR", "").strip()
        if env_profiles:
            merged.setdefault("chrome_profiles", {})["windows_root"] = env_profiles

    return merged


def load_project_configs(paths: ProjectPaths) -> dict[str, dict[str, Any]]:
    """一次性加载当前项目的全部标准化配置字典。"""
    return {
        "proxy": load_merged_json("proxy.json", default_proxy_config, paths, inherit_global=True),
        "solver": load_merged_json("solver.json", default_solver_config, paths, inherit_global=True),
        "config": load_merged_json("config.json", default_project_config, paths, inherit_global=True),
        "social": load_merged_json("social.json", default_social_config, paths, inherit_global=True),
        "mail": load_merged_json("mail.json", default_mail_config, paths, inherit_global=True),
    }


def write_example_configs(config_dir: str | Path) -> None:
    """在指定目录写入全部脱敏示例文件（*.example.json / *.example.txt）。"""
    cdir = Path(config_dir)
    cdir.mkdir(parents=True, exist_ok=True)

    json_examples = {
        "proxy.example.json": default_proxy_config(desensitized=True),
        "solver.example.json": default_solver_config(),
        "config.example.json": default_project_config(),
        "social.example.json": default_social_config(),
        "mail.example.json": default_mail_config(),
    }
    for fname, payload in json_examples.items():
        (cdir / fname).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    (cdir / "wallets.example.txt").write_text(
        "# 每行填入一个主号 EVM 私钥（或 12/24 词助记词），地址自动派生，绝不写入 CSV。\n"
        "# 示例占位符：\n"
        "0x在此填入你的64位主号私钥\n",
        encoding="utf-8",
    )
    (cdir / "emails.example.txt").write_text(
        "# 每行填入一个接码邮箱（支持 邮箱----密码----client_id----auth_code 或标签格式）。\n"
        "example@domain.com----在此填入邮箱密码\n",
        encoding="utf-8",
    )
    (cdir / "x_cookies.example.txt").write_text(
        "# 按账号/目录编号 1..N 严格对齐；项目未放此文件时可继承全局 defaults/x_cookies.txt。\n"
        "auth_token=在此填入; ct0=在此填入\n",
        encoding="utf-8",
    )
