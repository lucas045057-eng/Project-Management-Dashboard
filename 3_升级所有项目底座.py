#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工具 3：一键热升级标准化项目的通用底座 (3_升级所有项目底座.py)
============================================================
使用场景：
当更新了 `core_lib/py_lib/` 或 `core_lib/js_lib/` 时，运行本脚本将最新底座同步至：
1. `templates/py_project/lib` 与 `templates/js_project/core & utils`（含脱敏 *.example.* 刷新）；
2. `projects/` 下所有带标准底座标记（`.autofactory_project` / `lib/config_loader.py` / `lib/runtime.py` / `core/configLoader.js`）的项目。
⚠️ 安全守卫：
   - 自动跳过外部迁入的独立项目（如 `vibe_testnet`），绝不覆盖自定义库！
   - 绝不触碰任何项目的 `app/`、`main.py`、`index.js`、`config/` 或 `data/`！
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

FACTORY_DIR = Path(__file__).resolve().parent
CORE_PY_DIR = FACTORY_DIR / "core_lib" / "py_lib"
CORE_JS_DIR = FACTORY_DIR / "core_lib" / "js_lib"
TPL_PY_DIR = FACTORY_DIR / "templates" / "py_project"
TPL_PY_LIB = TPL_PY_DIR / "lib"
TPL_JS_DIR = FACTORY_DIR / "templates" / "js_project"
PROJECTS_DIR = FACTORY_DIR / "projects"


def _load_project_base_policy(proj: Path) -> tuple[set[str], bool]:
    """
    读取 `.autofactory_project` 中的底座保护策略：
    - `preserve_base_files`: 跳过覆盖的相对路径集合（如项目定制版 `utils/captcha.js`）
    - `sync_only_existing_base`: 仅同步项目原本已存在的底座文件，不塞入多余模块
    """
    meta_file = proj / ".autofactory_project"
    if not meta_file.is_file():
        return set(), False
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            return set(), False
        raw_preserve = meta.get("preserve_base_files") or []
        preserve = {str(x).replace("\\", "/").strip("/") for x in raw_preserve if str(x).strip()}
        only_existing = bool(meta.get("sync_only_existing_base", False))
        return preserve, only_existing
    except Exception:
        return set(), False


def sync_py_lib(
    dst_lib: Path,
    *,
    preserve_files: set[str] | None = None,
    only_existing: bool = False,
) -> None:
    preserve = preserve_files or set()
    dst_lib.mkdir(parents=True, exist_ok=True)
    for src_file in CORE_PY_DIR.glob("*.py"):
        rel = f"lib/{src_file.name}"
        dst_file = dst_lib / src_file.name
        if rel in preserve or src_file.name in preserve:
            continue
        if only_existing and not dst_file.exists():
            continue
        shutil.copy2(src_file, dst_file)


def sync_js_lib(
    proj_dir: Path,
    *,
    preserve_files: set[str] | None = None,
    only_existing: bool = False,
) -> None:
    preserve = preserve_files or set()
    for sub in ("core", "utils"):
        src_sub = CORE_JS_DIR / sub
        dst_sub = proj_dir / sub
        if src_sub.exists():
            dst_sub.mkdir(parents=True, exist_ok=True)
            for src_file in src_sub.glob("*.js"):
                rel = f"{sub}/{src_file.name}"
                dst_file = dst_sub / src_file.name
                if rel in preserve or src_file.name in preserve:
                    continue
                if only_existing and not dst_file.exists():
                    continue
                shutil.copy2(src_file, dst_file)


def sync_template_examples() -> None:
    core_parent = str(CORE_PY_DIR.parent)
    if core_parent not in sys.path:
        sys.path.insert(0, core_parent)
    from py_lib.config_loader import write_example_configs
    from py_lib.storage_account import AccountLedgerStore

    for tpl_dir in (TPL_PY_DIR, TPL_JS_DIR):
        if tpl_dir.is_dir():
            write_example_configs(tpl_dir / "config")
            data_dir = tpl_dir / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            (data_dir / "accounts.example.csv").write_text(
                ",".join(AccountLedgerStore.DEFAULT_COLUMNS) + "\n",
                encoding="utf-8-sig",
            )


def _is_standard_py_project(proj: Path) -> bool:
    if (proj / ".autofactory_project").is_file():
        try:
            meta = json.loads((proj / ".autofactory_project").read_text(encoding="utf-8"))
            if str(meta.get("lang") or "").lower() == "py":
                return True
        except Exception:
            pass
    return (proj / "lib" / "config_loader.py").is_file() or (proj / "lib" / "runtime.py").is_file()


def _is_standard_js_project(proj: Path) -> bool:
    if (proj / ".autofactory_project").is_file():
        try:
            meta = json.loads((proj / ".autofactory_project").read_text(encoding="utf-8"))
            if str(meta.get("lang") or "").lower() == "js":
                return True
        except Exception:
            pass
    return (proj / "core" / "configLoader.js").is_file()


def upgrade_all(
    *,
    projects_dir: Path = PROJECTS_DIR,
    tpl_py_lib: Path = TPL_PY_LIB,
    tpl_js_dir: Path = TPL_JS_DIR,
) -> tuple[int, int]:
    # 1. 先同步到模板目录与示例配置
    sync_py_lib(tpl_py_lib)
    sync_js_lib(tpl_js_dir)
    if tpl_py_lib == TPL_PY_LIB and tpl_js_dir == TPL_JS_DIR:
        sync_template_examples()

    py_count = 0
    js_count = 0

    # 2. 遍历 projects/ 下所有现有标准项目进行底座热升级（跳过外部定制项目）
    if projects_dir.exists():
        for proj in sorted(projects_dir.iterdir()):
            if not proj.is_dir():
                continue
            if _is_standard_py_project(proj):
                preserve, only_existing = _load_project_base_policy(proj)
                sync_py_lib(proj / "lib", preserve_files=preserve, only_existing=only_existing)
                py_count += 1
                print(f"  ✅ [Python 标准底座已升级] {proj.name}/lib/")
            elif _is_standard_js_project(proj):
                preserve, only_existing = _load_project_base_policy(proj)
                sync_js_lib(proj, preserve_files=preserve, only_existing=only_existing)
                js_count += 1
                print(f"  ✅ [Node.js 标准底座已升级] {proj.name}/core & utils/")
            else:
                print(f"  ⏭️ [跳过非标准底座项目] {proj.name}（保留其独立自定义结构）")

    return py_count, js_count


def main() -> None:
    print("=" * 64)
    print(" 🔄 Auto-Factory 一键升级所有标准项目的通用底座 (core_lib -> projects)")
    print("=" * 64)
    py_n, js_n = upgrade_all()
    print("-" * 64)
    print(f"🎉 升级完成！已同步模板库，无损升级 {py_n} 个 Python 项目、{js_n} 个 Node.js 项目。")
    print("💡 外部定制项目（如 vibe_testnet）与各项目的 app/、config/、data/ 均完好无损。")


if __name__ == "__main__":
    main()
