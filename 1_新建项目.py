#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工具 1：一键新建 V2 标准化项目 (1_新建项目.py)
============================================================
功能：
1. 输入项目名称与语言类型 (py / js)；
2. 自动从 templates/ 复制 V2 标准 6 层项目骨架（main + app + ui + lib + tools + config/data/assets）；
3. 注入 core_lib/ 最新通用底座，并在 config/ 生成全套脱敏示例 (*.example.*)、在 data/ 生成无私钥 accounts.example.csv；
4. 可选自动将新项目登记到 projects.yaml（事务保护，校验失败自动回滚清理目录）。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

FACTORY_DIR = Path(__file__).resolve().parent
CORE_PY_DIR = FACTORY_DIR / "core_lib" / "py_lib"
CORE_JS_DIR = FACTORY_DIR / "core_lib" / "js_lib"
TPL_PY_DIR = FACTORY_DIR / "templates" / "py_project"
TPL_JS_DIR = FACTORY_DIR / "templates" / "js_project"
PROJECTS_DIR = FACTORY_DIR / "projects"
PROJECTS_YAML = FACTORY_DIR / "projects.yaml"

if str(FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR))

from factory_lib.projects_config import (  # noqa: E402
    add_task,
    get_task,
    load_projects_config,
    save_projects_config,
)


def _ensure_core_py_on_path() -> None:
    core_parent = str(CORE_PY_DIR.parent)
    if core_parent not in sys.path:
        sys.path.insert(0, core_parent)


def create_example_csv(path: Path) -> None:
    """生成无私钥标准账户台账示例 CSV（严禁含 PrivateKey / Mnemonic 列）。"""
    _ensure_core_py_on_path()
    from py_lib.storage_account import AccountLedgerStore

    path.parent.mkdir(parents=True, exist_ok=True)
    cols = AccountLedgerStore.DEFAULT_COLUMNS
    sample = [
        "1",
        "0x示例地址_运行自动从config_wallets_txt派生",
        "",
        "0",
        "",
        "0",
        "",
        "0",
        "",
        "",
        "",
        "",
        "",
    ]
    path.write_text(",".join(cols) + "\n" + ",".join(sample) + "\n", encoding="utf-8-sig")


def create_default_proxy_file(path: Path) -> None:
    """写入脱敏 proxy.example.json。"""
    _ensure_core_py_on_path()
    from py_lib.config_loader import default_proxy_config

    path.parent.mkdir(parents=True, exist_ok=True)
    cfg = default_proxy_config(desensitized=True)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def register_in_projects_yaml(proj_name: str, lang: str, utc_time: str = "02:00") -> None:
    cfg = load_projects_config(PROJECTS_YAML)
    if get_task(cfg, proj_name) is not None:
        return
    is_js = lang.lower() in ("js", "node", "nodejs")
    runner_type = "node" if is_js else "python"
    entry_file = f"projects/{proj_name}/index.js" if is_js else f"projects/{proj_name}/main.py"
    default_args = "--once --action daily --range all" if is_js else "--auto --action daily --range all"
    add_task(
        cfg,
        {
            "id": proj_name,
            "name": f"{proj_name} 每日自动任务",
            "enabled": True,
            "archived": False,
            "type": runner_type,
            "entry": entry_file,
            "args": default_args,
            "utc_time": utc_time,
            "timeout_minutes": 60,
            "retry": 1,
        },
    )
    save_projects_config(PROJECTS_YAML, cfg, factory_dir=FACTORY_DIR)


def _ignore_pycache(_dir: str, names: list[str]) -> list[str]:
    return [n for n in names if n in ("__pycache__", "node_modules", ".venv") or n.endswith(".pyc")]


def create_project(name: str, lang: str = "py", utc_time: str = "02:00", register_yaml: bool = True) -> Path:
    _ensure_core_py_on_path()
    from py_lib.config_loader import write_example_configs

    lang = "js" if lang.lower() in ("js", "node", "nodejs") else "py"
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    target_dir = PROJECTS_DIR / name
    if target_dir.exists():
        raise FileExistsError(f"项目目录已存在: {target_dir}")

    created_dir = False
    try:
        if lang == "py":
            shutil.copytree(TPL_PY_DIR, target_dir, ignore=_ignore_pycache)
            created_dir = True
            lib_dst = target_dir / "lib"
            if lib_dst.exists():
                shutil.rmtree(lib_dst)
            shutil.copytree(CORE_PY_DIR, lib_dst, ignore=_ignore_pycache)
            main_py = target_dir / "main.py"
            if main_py.exists():
                main_py.write_text(main_py.read_text(encoding="utf-8").replace("[项目名称]", name), encoding="utf-8")
        else:
            shutil.copytree(TPL_JS_DIR, target_dir, ignore=_ignore_pycache)
            created_dir = True
            for sub in ("core", "utils"):
                src_sub = CORE_JS_DIR / sub
                dst_sub = target_dir / sub
                if src_sub.exists():
                    dst_sub.mkdir(parents=True, exist_ok=True)
                    for item in src_sub.glob("*"):
                        if item.is_file():
                            shutil.copy2(item, dst_sub / item.name)
            idx_js = target_dir / "index.js"
            if idx_js.exists():
                idx_js.write_text(idx_js.read_text(encoding="utf-8").replace("[项目名称]", name), encoding="utf-8")

        # 统一生成 V2 配置示例（config/*.example.*）与无私钥台账示例（data/accounts.example.csv）
        write_example_configs(target_dir / "config")
        create_example_csv(target_dir / "data" / "accounts.example.csv")
        (target_dir / "assets").mkdir(parents=True, exist_ok=True)
        (target_dir / "test").mkdir(parents=True, exist_ok=True)
        (target_dir / "_dev" / "captures").mkdir(parents=True, exist_ok=True)
        (target_dir / "_dev" / "test_files").mkdir(parents=True, exist_ok=True)

        # 确保启动脚本在 Mac 保持纯 LF
        cmd_mac = target_dir / "启动_Mac.command"
        if cmd_mac.is_file():
            cmd_mac.write_bytes(cmd_mac.read_bytes().replace(b"\r\n", b"\n"))

        # 生成 V2 使用说明 README.md
        cli_auto = f"python main.py --auto --action daily --range all" if lang == "py" else "node index.js --once --action daily --range all"
        cli_preflight = "python tools/preflight.py" if lang == "py" else "node tools/preflight.js"
        readme = target_dir / "README.md"
        readme.write_text(
            f"# {name} 自动化项目说明 (Auto-Factory V2)\n\n"
            f"## 1. 标准目录结构\n"
            f"- `app/api.*`: 抓包接口层（主要改这里）\n"
            f"- `app/workflow.*`: 业务流程编排层（日常 / 查询 / 拉新）\n"
            f"- `config/`: 放入真实 `wallets.txt`、`proxy.json`、`solver.json`、`config.json`、`mail.json`、`social.json`（永不进 Git 或群发包；未填字段自动继承工厂全局默认）\n"
            f"- `data/`: 自动生成无私钥的 `accounts.csv`、`daily/daily_tasks_YYYY-MM-DD.csv` 与按月分片的 `invites/invites_YYYY-MM.csv`\n"
            f"- `assets/`: 放置题库、ABI 等非敏感公共素材\n"
            f"- `test/`: 正式离线单元测试代码（完全离线，临时输出写系统临时目录）\n"
            f"- `_dev/captures/`: 抓包与接口逆向资料（`.har`/curl/原始响应/分析笔记，全链路排除、永不上传 Mac 或进群发包）\n"
            f"- `_dev/test_files/`: 开发联调临时测试脚本与调试产物（探针脚本/响应转储/调试截图，全链路排除）\n\n"
            f"## 2. 快速命令\n"
            f"```bash\n"
            f"{cli_preflight}   # 开跑前环境自检\n"
            f"{cli_auto}       # 无人值守执行（Mac 定时调度入口）\n"
            f"```\n",
            encoding="utf-8",
        )

        if register_yaml:
            register_in_projects_yaml(name, lang, utc_time)
    except Exception:
        if created_dir and target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        raise

    return target_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="一键新建 V2 标准化自动化项目")
    parser.add_argument("--name", type=str, help="新项目名称，如 monad_daily")
    parser.add_argument("--lang", type=str, choices=["py", "js"], help="语言类型: py 或 js")
    parser.add_argument("--utc", type=str, default="02:00", help="每日在 Mac 上运行的 UTC 时间 (默认 02:00)")
    args = parser.parse_args()

    print("=" * 60)
    print(" 🛠️  Auto-Factory V2 一键新建标准项目")
    print("=" * 60)

    name = (args.name or "").strip()
    if not name:
        name = input("请输入新项目名称 (例如 monad_checkin): ").strip()
    if not name:
        print("❌ 项目名称不能为空！")
        return

    lang = (args.lang or "").strip().lower()
    if not lang:
        lang = input("请选择语言模板 [py = Python标准模板 / js = Node.js模板] (回车=py): ").strip().lower() or "py"

    utc_time = args.utc
    if not args.name:
        u_in = input("请输入该项目在 Mac 上每日自动运行的 UTC 时间 (如 01:30，回车=02:00): ").strip()
        if u_in:
            utc_time = u_in

    target = create_project(name, lang, utc_time=utc_time, register_yaml=True)
    print(f"\n✅ V2 标准项目创建成功！位置: {target}")
    print(f"✅ 已注入最新通用底座并生成脱敏 config/*.example.*，登记到 projects.yaml (UTC {utc_time})")
    print(f"👉 下一步：编辑 {target}/app/api.* 与 app/workflow.*，本地测试通过后即可同步 Mac 或打包发群！")


if __name__ == "__main__":
    main()
