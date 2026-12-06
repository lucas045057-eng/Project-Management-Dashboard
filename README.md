# 🏭 Auto-Factory — 跨平台自动化调度、双机原子同步与手机公网中控框架

一套开箱即用的跨平台自动化工程框架：**支持纯 Windows 单机、纯 macOS 单机、以及 Windows 开发 + Mac 7×24 原子执行双机联动**；内置 **UTC 定时调度器、本地 Web 管理面板、手机 5G 零端口暴露公网中控台（Cloudflare Tunnel + Zero Trust）、双核物理隔离代理池、以及 Python / Node.js V2 标准项目脚手架**。

> 🤖 **不会手敲命令也没关系**：本仓库内置专为 AI 编码助手（Google Antigravity / Claude Code / Cursor / Codex 等）编写的 [**`AI_PROMPT_GUIDE.md`**](AI_PROMPT_GUIDE.md)。直接把本仓库交给你的 AI，复制对应提示词即可让 AI 全程协助你完成部署、接入脚本与排障。

---

## ✨ 核心能力全景

```mermaid
flowchart LR
    subgraph Dev["开发与权威配置端 (Windows 或 Mac)"]
        Panel["本地 Web 总控面板 (panel_server.py :8765)"]
        CLI["统一总控菜单 (launcher.py) / V2 脚手架"]
        YAML["权威 UTC 排期表 (projects.yaml)"]
    end

    subgraph Sync["原子同步链路 (可选双机模式)"]
        SSH["Ed25519 SSH 免密 + 单包 .tar.gz + SHA-256 校验"]
    end

    subgraph Exec["7x24 执行与中控端 (Mac 或 Windows)"]
        Sched["24h UTC 调度器 (scheduler.py · 最大 5 并发 · 活跃互斥锁)"]
        Mon["只读监控与台账聚合 (mac_monitor.py :8766)"]
        Hub["跨平台手机/Web 中控台 (hub/ :8765)"]
        Pool["双核物理隔离代理池 (proxy_pool/ · 可选)"]
    end

    subgraph Mobile["外网远程访问 (零端口暴露)"]
        CF["Cloudflare Tunnel (HTTP/2) + Zero Trust 邮箱门禁"]
        Phone["手机 5G / 任意浏览器 (PWA 桌面图标)"]
    end

    Dev -->|"双机原子发布 / 1秒回滚"| Sync --> Exec
    Sched --> Mon --> Hub
    Hub -->|"--run-now / 临时参数 / 安全停止 / 热改排期"| Sched
    Hub -->|"127.0.0.1:8765"| CF --> Phone
```

### 三大设计优势
1. **代码、凭证、运行数据、抓包脏区四层物理隔离**：
   - 业务代码升级**绝不覆盖**已有的私钥、代理配置（`config/`）和历史运行进度（`data/`）；
   - 抓包 `.har` 与调试脚本归档在 `_dev/`，自动被 `.gitignore` 与打包门禁强排除，杜绝泄露。
2. **Mac 不可变原子发布与 1 秒回滚**：
   - 双机模式下通过 `releases/<id>` + `current`/`previous` 软链原子切换，切换前自动检测活跃任务避免打断在途进程，健康检查失败自动秒级回滚。
3. **手机 5G 随时管控（零公网 IP、零端口暴露、零服务器租金）**：
   - 中控台仅监听 `127.0.0.1:8765`，通过 Cloudflare Tunnel 主动出站 + Zero Trust 邮箱验证码门禁，出门在外用手机浏览器即可看每日进度条、实时日志、一键临时参数试跑、安全停止任务、在线换 Cookie 与接收多渠道推送告警（Bark / 飞书 / 企微 / 钉钉 / Telegram）。

---

## 🧭 三种部署模式选型（按你手头的设备选）

| 部署模式 | 适用人群 | 运行架构 | 推荐启动入口 |
| :--- | :--- | :--- | :--- |
| **模式 A：Windows + Mac 双机（旗舰推荐）** | 平时用 Windows 写代码，有一台 Mac mini / 旧 MacBook 7×24 挂机 | Windows 为权威开发源，SSH 一键原子同步至 Mac 执行；Mac 跑 24h 调度 + 手机公网中控 | Win：`一键启动控制台.bat`<br/>Mac：`mac_setup.sh` + `hub/scripts/install_launchagent.sh` |
| **模式 B：纯 Mac 单机** | 只有一台 Mac 电脑，开发和挂机都在 Mac 上 | Mac 本地直接运行 24h 调度 + `hub` 本地/手机中控 + 可选 Cloudflare Tunnel | 双击 `start_local_mac.command` 或配置 `LaunchAgent` 开机自启 |
| **模式 C：纯 Windows 单机** | 只有一台 Windows 电脑，平时不关机或按需开着挂机 | Windows 本地运行 `scheduler.py` + `mac_monitor.py` + `hub` + 可选 Windows `cloudflared` | 双击 `一键启动本地调度与中控.bat`（或 `python start_local_stack.py`） |

---

## ⚡ 3 分钟极速体验（先在本机跑通演示项目）

无论你是 Windows 还是 macOS，只要本机装有 **Python 3.10+**，3 条命令就能把整套面板和内置演示项目 `demo_hello` 跑起来：

```bash
# 1. 安装核心与中控依赖
pip install -r requirements.txt
pip install -r hub/requirements.txt

# 2. 跑一次内置零依赖演示项目（3 秒验证台账与摘要）
python scheduler.py --run-now demo_hello

# 3. 一键启动单机调度器 + 只读监控 (:8766) + Web/手机中控台 (:8765)
python start_local_stack.py
```

浏览器会自动打开 **`http://127.0.0.1:8765`**，你会立即看到 `demo_hello` 的今日完成进度条（`3/3`）、实时日志与操作按钮！

---

## 📂 核心目录地图

```text
auto-factory/
├── README.md                     # 本总览说明
├── DEPLOY_GUIDE.md               # 手把手完整部署手册（Win单机 / Mac单机 / Win↔Mac双机 / 手机公网中控）
├── OPERATIONS_GUIDE.md           # 部署完成后的日常操作、项目接入与排障手册
├── AI_PROMPT_GUIDE.md            # 发给 AI 直接用的自动化部署 / 改造 / 排障提示词包
├── AGENTS.md                     # 通用工程规范（AI 编码助手自动读取遵守）
│
├── projects.yaml                 # 权威 UTC 定时排期表（内置 demo_hello 演示项）
├── mac_connection.example.json   # 双机连接配置模板（复制为 mac_connection.json 使用）
├── start_local_stack.py          # 跨平台单机三件套一键启动器（调度 + 监控 + 中控）
├── 一键启动本地调度与中控.bat     # Windows 单机双击启动入口
├── start_local_mac.command       # macOS 单机双击启动入口
├── 一键启动控制台.bat             # Windows 双机/项目管理中文交互总控台入口
│
├── launcher.py                   # 统一中文交互菜单 (0~9 快捷工具)
├── scheduler.py                  # 24h UTC 无人值守总控调度器（支持 Python & Node.js）
├── panel_server.py               # Windows 本地全功能 Web 管理面板服务端 (:8765)
├── mac_monitor.py                # 跨平台只读监控与每日台账服务端 (:8766)
├── mac_deploy.py                 # Windows -> Mac 不可变原子发布 / 增量同步 / 1秒回滚引擎
├── mac_setup.sh                  # Mac 端 24h 防休眠 + LaunchAgent 初始化脚本
├── manage_projects.py            # projects.yaml CLI 管理工具
├── 0_首次配对Mac.py ~ 8_全局默认配置.py  # 编号快捷运维脚本
│
├── factory_lib/                  # 工厂核心库（配置校验、SSH、发布构建、运行时锁、每日台账）
├── mac/                          # Mac 原子激活脚本 (activate_release.sh) 与 LaunchAgent 模板
├── web/                          # 本地 Web 总控面板 (panel.html) 与只读监控页 (monitor.html)
├── hub/                          # 跨平台手机 5G 公网中控台（FastAPI + SQLite + PWA + CF Tunnel 脚本）
├── proxy_pool/                   # 双核物理隔离代理池（mihomo-pool 独立脚本池与部署指南）
├── core_lib/                     # Python / Node.js 可统一热升级的通用底座
├── templates/                    # Auto-Factory V2 标准项目脚手架（py_project / js_project）
├── config_defaults_example/      # 跨项目全局默认配置模板
├── projects/                     # 业务项目目录（内置 demo_hello 演示项目）
├── docs/                         # 专题参考手册（Mac 原子部署细则 / Clash 代理池说明）
└── tests/                        # 离线自动化回归单元测试套件
```

---

## 📖 文档导航

- 🚀 **首次搭建必看**：[**DEPLOY_GUIDE.md** — 全平台完整部署手册](DEPLOY_GUIDE.md)
- 🛠️ **部署完怎么用**：[**OPERATIONS_GUIDE.md** — 日常操作、接入新项目与排障速查](OPERATIONS_GUIDE.md)
- 🤖 **发给 AI 帮你做**：[**AI_PROMPT_GUIDE.md** — AI 助手接管与提示词大全](AI_PROMPT_GUIDE.md)
- 🤝 **一起共创提 PR**：[**CONTRIBUTING.md** — 群内共创流程、CI 防泄露规范与 AI 提 PR 指南](CONTRIBUTING.md)
- 📱 **手机中控台详情**：[**hub/README.md** — 手机 5G 远程中控说明](hub/README.md)
- 🌐 **双核隔离代理池**：[**proxy_pool/双核物理隔离代理架构部署指南（含AI_Agent自动配置规范）.md**](proxy_pool/双核物理隔离代理架构部署指南（含AI_Agent自动配置规范）.md)
- 🧱 **开发标准 V2 脚本**：[**templates/README.md** — V2 模板开发与目录规范](templates/README.md)
- 🍎 **Mac 原子发布深潜**：[**docs/mac-deployment-runbook.md** — Mac 原子发布与运维细则](docs/mac-deployment-runbook.md)

---

## 🔒 安全提醒

1. **绝不要把以下个人敏感文件推送到任何公开 Git 仓库**（`.gitignore` 已默认屏蔽，但手动操作时仍须留意）：
   - `mac_connection.json`（你的局域网 IP 与 Mac 用户名）
   - `projects/*/config/` 下的真实私钥、助记词、代理账密、Cookie、邮箱密码
   - `projects/*/data/` 下的真实账号台账
   - `hub/data/`（中控数据库与运行日志）与 `~/.config/cloudflared/*.token`
2. 分享单个业务脚本给群友时，请务必使用 `python 2_打包发群里.py`，它内置了脱敏白名单与多重私钥/Cookie 防泄露扫描。
