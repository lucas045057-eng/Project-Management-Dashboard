# AGENTS.md — Auto-Factory 开源通用工程规范

本文件为 Auto-Factory 工作区的核心工程契约。无论是人工开发还是 AI 编码助手（Google Antigravity / Claude Code / Cursor / Codex 等）在本仓库内协助部署、新建脚本、排障或扩展底座，均须遵守以下规范。

---

## 1. 架构边界与跨平台原则

1. **支持三种运行拓扑**：
   - **Win + Mac 双机模式**：Windows 为唯一权威开发与 `projects.yaml` 编辑源，通过 `mac_deploy.py` 不可变原子发布至 Mac `~/auto-factory/{releases,current,previous,shared}`；
   - **纯 Mac 单机模式**：直接运行 `mac_setup.sh` + `hub/scripts/install_launchagent.sh` 或 `start_local_stack.py`；
   - **纯 Windows 单机模式**：通过 `start_local_stack.py`（或 `一键启动本地调度与中控.bat`）启动调度器 + 监控 + 跨平台中控 `hub/`。
2. **目录扁平铁律**：
   - 接入调度器的业务项目一律扁平建在 `projects/<项目ID>/`；
   - 严禁在 `projects/` 下嵌套多级工作区，严禁在 `projects/` 下放置符号链接或 Junction（`release_builder.py` 遇 symlink 会直接中止打包）。
3. **固定底座与业务分层**：
   - 固定底座（Python `lib/`、Node.js `core/` & `utils/`、`.autofactory_project`）禁止在单项目内随意分叉；如需升级通用能力，统一改 `core_lib/` 后执行 `python 3_升级所有项目底座.py`。

---

## 2. V2 标准项目六大目录与防泄露红线

| 目录 | 职责 | 强制红线 |
| :--- | :--- | :--- |
| **`config/`** | 核心凭证与参数小文件（私钥、代理、`config.json`、`solver.json`） | 仅 `*.example.*` / `*.示例.*` 进 Git；真实文件绝不入库，双机模式仅经 `--sync-secrets` 走 SSH 传输 |
| **`data/`** | 账号脱敏台账（`accounts.csv`、`daily/daily_tasks_YYYY-MM-DD.csv`） | **零私钥、零助记词、零明文密码列**；运行态数据在 Mac 双机模式持久化于 `shared/` |
| **`assets/`** | 静态公开资源（图片库、素材、合约 ABI） | 严禁放敏感凭证或个人数据 |
| **`logs/`** | 程序运行日志 | 由底座 Logger 轮转，不混入 `data/` |
| **`test/`** | 正式离线单元测试 | 必须完全离线、零真实凭证；临时产物写系统临时目录，严禁污染 `config/` 与 `data/` |
| **`_dev/captures/` & `_dev/test_files/`** | 抓包资料与临时调试产物 | 受 `.gitignore`、`release_builder.py`、`2_打包发群里.py` 强制排除，永不入库、永不传上 Mac |

> **AI 绝对禁读红线**：AI 助手严禁读取、打印或外发 `projects/*/config/` 下的真实私钥/Cookie/代理账密、`.env`、`mac_connection.json`、`hub/data/` 与 Cloudflare Tunnel Token。涉及配置结构改造一律只读 `*.example.*` 脱敏模板。

---

## 3. 核心编码与运维避坑清单

1. **网络与代理**：
   - Python 所有 `requests.Session()` / `httpx.Client()` **必须显式设置 `trust_env = False`**，防止操作系统代理（如 Clash `127.0.0.1:7897`）静默覆盖代码指定的代理端口池或住宅代理；
   - 本地多端口池统一配置 `"7000-7195"`，探活同时认可 HTTP `200` 与 `204`，支持 `live_clash_ports.json` 按 `mtime` 热刷新与黄金比例跨段步长轮换；
   - 非幂等写操作（下单/领水/创建资源）遇网络超时严禁盲重放，必须先查询服务端状态复核。
2. **CLI 与调度契约**：
   - 必须保留 `--auto`（JS 兼容 `--once`）、`--action`（保留 `daily` / `query` / `force` / `preflight`，导出 `SUPPORTED_ACTIONS`）、`--range`、`--workers`、`--force`；
   - `--auto` 退出前必须输出标准单行 `[AUTO_SUMMARY] {"total": ..., "success": ..., "skipped": ..., "failed": ...}`；
   - 非 TTY 环境下自动禁用交互输入与键盘热键，严禁阻塞卡死；
   - 所有非只读执行类 action 均遵循**当日已完成账号 0 请求预跳过**并逐号实时落盘；代理全挂或鉴权异常必须显式计入 `failed`，严禁藏进 `skipped`。
3. **跨平台工程规范**：
   - 全仓库统一 UTF-8 编码；`.sh` / `.command` / `.plist.template` 必须保持纯 **LF** 换行符；Windows 根目录 `.bat` 必须保持纯 **ASCII + CRLF**（中文输出交给 Python 脚本）；
   - Python 头部使用 `from __future__ import annotations`，归档解压使用 `tarfile.extractall(..., filter="data")`；
   - Node.js 标准项目使用 CommonJS（`"use strict"`），禁止 UTF-8 BOM；
   - 任何核心改动交付前必须运行离线回归测试：`python -m unittest discover -s tests` 与 `pytest hub/tests`（若安装了 pytest）。

---

## 4. 高危操作预展原则

执行以下高危操作前，必须先展示关键 `git diff` 或完整命令，确认后再落动作：
- `mac_deploy.py deploy`（同步至 Mac，并发或日常维护一律使用 `--only <项目ID>` 增量部署）；
- 修改 `projects.yaml` 或运行 `3_升级所有项目底座.py`；
- 配置系统级 `pmset`、`LaunchAgent`、Windows 计划任务或 Cloudflare Tunnel 服务。
