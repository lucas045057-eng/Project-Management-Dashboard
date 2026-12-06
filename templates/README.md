# Auto‑Factory V2 项目模板开发与改造规范

本目录 `D:\auto-factory\templates` 存放 **Auto‑Factory V2 原始空白模板**（`py_project` 与 `js_project`）。
无论是从零编写新项目，还是将历史旧脚本改造为标准架构，**严禁直接修改本目录内的模板文件**；请先复制一份到目标工作区，再按本文档规范进行开发、裁剪与扩展。

---

## 一、模板目录结构与文件职责

```text
templates/
├─ py_project/                   # Python 标准模板
│  ├─ _dev/                      # 【仅限本地开发隔离区，四道门禁强制排除、永不上 Mac/群发/Git】
│  │  ├─ captures/               #   抓包与逆向资料（.har/.pcap/curl/原始响应 JSON/前端片段/分析笔记）
│  │  └─ test_files/             #   临时测试脚本与调试产物（探针脚本/响应转储/调试截图/临时报告）
│  ├─ main.py                    # 统一入口：解析 CLI 参数、组装底座、分发 --auto / 交互菜单
│  ├─ requirements.txt           # Python 依赖列表
│  ├─ 启动_Win.bat / 启动_Mac.command
│  ├─ lib/                       # 【固定底座】路径/配置/代理/台账/并发池/热键/日志/打码/接码
│  ├─ app/                       # 【业务槽位】接口层 (api.py)、流程编排 (workflow.py) 与业务子模块
│  ├─ ui/                        # 【交互层】console.py (样式封装) + menu.py (交互菜单，按项目定制)
│  ├─ config/                    # 【仅限核心凭证与参数】私钥、密码、API 密钥、代理、config.json（严禁放图片/素材）
│  ├─ data/                      # 【仅限账号保存的信息】accounts.csv 台账、每日进度、账号持久化状态/答题记录
│  ├─ assets/                    # 【静态资源与素材】图片库、发币素材 (creative/)、合约 ABI 等静态大文件
│  ├─ logs/                      # 【运行日志】由底座自动生成，不进 data/
│  ├─ test/                      # 【正式离线单元测试】可复用单元测试代码与脱敏 mock fixtures
│  └─ tools/                     # 命令行辅助工具（如 preflight.py、只读查询脚本等）
│
├─ js_project/                   # Node.js 标准模板
│  ├─ _dev/                      # 【仅限本地开发隔离区，四道门禁强制排除、永不上 Mac/群发/Git】
│  │  ├─ captures/               #   抓包与逆向资料（.har/.pcap/curl/原始响应 JSON/前端片段/分析笔记）
│  │  └─ test_files/             #   临时测试脚本与调试产物（探针脚本/响应转储/调试截图/临时报告）
│  ├─ index.js                   # 统一入口：解析 CLI 参数、组装底座、分发 --auto / 交互菜单
│  ├─ package.json               # Node 依赖与脚本配置
│  ├─ 启动_Win.bat / 启动_Mac.command
│  ├─ core/                      # 【固定底座】路径/配置/代理/台账/指纹/HTTP/日志/打码/接码
│  ├─ utils/                     # 【固定底座】通用工具函数（范围解析、打码、CDP 登录等）
│  ├─ app/                       # 【业务槽位】接口层 (api.js)、流程编排 (workflow.js) 与业务子模块
│  ├─ ui/                        # 【交互层】console.js (样式封装) + menu.js (交互菜单，按项目定制)
│  ├─ config/                    # 【仅限核心凭证与参数】私钥、密码、API 密钥、代理、config.json
│  ├─ data/                      # 【仅限账号保存的信息】accounts.csv 台账、每日进度、账号持久化状态
│  ├─ assets/                    # 【静态资源与素材】图片、合约 ABI 等
│  ├─ logs/                      # 【运行日志】
│  ├─ test/                      # 【正式离线单元测试】可复用单元测试代码与脱敏 mock fixtures
│  └─ tools/                     # 命令行辅助工具（如 preflight.js）
│
└─ README.md                     # 本规范说明
```

---

## 二、`config/` 与 `data/` 极简红线规则（必须严格遵守）

> **核心原因**：在 Mac 远端架构中，`config/` 和 `data/` 是挂载在 `shared/projects/<项目ID>/`（即 Windows 映射的 `M:` 盘）下用于持久化与跨机同步的核心目录。
> **为了保证复制与同步秒级完成，`config/` 和 `data/` 必须保持极度精简——只放最核心的私钥、密码以及账号保存的信息，严禁塞入任何海量图片素材、日志或缓存垃圾！**

### 1. `config/` 目录：只放最核心的私钥、密码与运行配置
- **允许存放的内容（仅限纯文本/JSON 小文件）**：
  - **核心私钥 / 助记词**：`wallets.txt`（或 `钱包私钥.txt`）、补水钱包 `funder_wallets.txt`、`gas.txt`、`gas_cold.txt`。
  - **账号密码 / 登录凭证 / API 密钥**：邮箱账号密码 `emails.txt`、社交凭证 `x_cookies.txt`、打码密钥 `solver.json` / `打码密钥.txt`。
  - **代理与项目主参数**：`proxy.json` / `代理列表.txt`、`config.json`（以及业务必需的轻量定义如 `guilds.json`）。
- **严禁放入 `config/` 的内容**：
  - ❌ **严禁放图片、Logo、NFT/发币素材库**（例如上千个 `.png` / `.json` 的 `creative/` 或 `素材meme/` —— 这些静态素材**必须全部移到项目代码层的 `assets/` 目录下**，随代码压缩包 `.tar.gz` 发布，绝不能污染 `config/`）。
  - ❌ **严禁保留项目用不到的多余配置文件**（如不需要邮箱接码就删掉 `mail.json`，不要留一堆无用的 `*.example.*`）。

### 2. `data/` 目录：只放账号保存的核心状态与业务记录
- **允许存放的内容（仅限账号进度、状态与业务产出数据）**：
  - **账号总台账**：`data/accounts.csv`（保存地址、积分、状态、邀请码、分层等账号核心信息，**严禁包含任何私钥/助记词/密码列**）。
  - **每日任务进度台账**：`data/daily/daily_tasks_YYYY-MM-DD.csv`（及兼容的 `daily_tasks_YYYY-MM-DD.csv`、`daily_stats_YYYY-MM-DD.json`）。
  - **账号持久化状态与业务保存信息**：
    - 账号人设/持仓/交易进度记忆（如 `roles.json`、`state.json`、`create_log.json`）；
    - 账号产出的业务记录与题库（如 `答题记录.csv`、`答案库.csv`、`待补题目.csv`、`邀请码.csv`）；
    - 账号轻量会话 Token（`data/sessions/`、`data/invites/`）。
- **严禁放入 `data/` 的内容**：
  - ❌ **严禁放私钥、助记词、明文密码**（任何含 `PrivateKey`、`Mnemonic` 的列都会被底座强制拦截）。
  - ❌ **严禁放运行日志（`logs/`）**（日志统一写入项目顶层 `logs/` 或 Mac 调度器 `shared/logs/`，不要塞进 `data/logs/`）。
  - ❌ **严禁放浏览器缓存目录（`browser/`）、网页截图（`screenshots/`）、原始大体积网页抓包（`.har`）**。
  - ❌ **严禁放静态图片或代码素材**（静态资源一律放 `assets/`）。

### 3. `_dev/` 本地开发隔离区与 `test/` 正式测试三分规范（必须严格遵守）
- **`_dev/captures/`（抓包与逆向资料专用）**：所有 `.har`、`.pcap`、Charles/Fiddler/DevTools 导出包、curl 命令记录、原始请求/响应 JSON、前端 JS 片段、接口分析笔记与截图统一归档于此；**严禁散落在项目根目录、`docs/`、`assets/` 或 `data/`**。
- **`_dev/test_files/`（开发临时测试脚本与调试产物专用）**：所有一次性接口探针脚本（如 `probe_*.py`）、单号联调转储的响应 HTML/JSON、打码/浏览器调试截图、临时回放样本与对比报告统一放这里；**严禁与 `test/`、`app/`、`tools/` 或 `data/` 混放**。
- **`test/`（正式离线单元测试专用）**：只保留可长期维护、可离线回归的单元测试代码与脱敏 mock 样本；运行期临时文件一律写系统临时目录（`tempfile` / `os.tmpdir()`），绝不写入真实 `config/`、`data/`。
- **四道门禁自动强排除**：`_dev/` 已在 `.gitignore`、Mac 原子发布（`factory_lib/release_builder.py`）、群发脱敏打包（`2_打包发群里.py`）与加密自动更新发布（`publisher/staging.py`）四处统一拉黑，确保含真实 Token/Cookie 的抓包资料与调试输出**永不入 Git、永不上 Mac、永不泄露到群发包**。

### 4. 全项目目录职责对照表

| 内容类型 | 唯一存放目录 | 规范说明 |
| :--- | :--- | :--- |
| **私钥 / 密码 / 代理 / 核心配置** | `config/` | **只放核心凭证与参数小文件**（总大小通常 < 500 KB），复制与同步秒级完成。 |
| **账号台账 / 进度 / 答题与状态记录** | `data/` | **只放账号保存的核心信息**，零私钥、零图片素材、零浏览器垃圾缓存。 |
| **图片 / 发币素材 / ABI / 静态资源** | `assets/` | 所有海量小文件或静态素材（如 `assets/creative/`、`assets/memes/`）统一放这里，随代码打包。 |
| **运行日志** | `logs/` | 由 `SafeLogger` / `Logger` 自动生成与轮转，不进 `data/`。 |
| **核心业务代码** | `app/api.*`、`app/workflow.*`、`app/<项目名>/` | `api` 封装请求；`workflow` 负责流程编排；复杂协议子模块放 `app/<项目名>/`（禁止与底座 `lib/` 重名）。 |
| **正式离线单元测试** | `test/`（与 `run_tests.py` 或 `npm test`） | 完全离线、零敏感数据，测试产物写系统临时目录（`tempfile`），**严禁污染真实的 `config/` 和 `data/`**。 |
| **抓包与接口逆向资料** | `_dev/captures/` | 存放 `.har` / curl / 原始请求响应 / 前端片段 / 逆向笔记；**四道门禁强排除，绝不外泄或上传 Mac**。 |
| **开发临时测试脚本与调试产物** | `_dev/test_files/` | 存放一次性探针脚本、单号响应转储、调试截图与临时报告；**四道门禁强排除，绝不与 `test/` 混放**。 |

---

## 三、核心改造原则：底座固定，流程与菜单按需裁剪和扩展

模板自带的默认 5 项菜单（日常 / 查询 / 拉新 / 强制重跑 / 环境体检）只是**通用示例**，不是所有项目都必须硬套这 5 项。
当某个项目**比模板多出独有流程**，或者**用不到模板里的某些流程（如拉新、接码邮箱、X 登录态）**时，严格按以下三分法处理：

### 1. 必须保持一致（不要改动）
- **底座目录**：Python 的 `lib/`、Node.js 的 `core/` 和 `utils/`（保持原版，方便多项目统一升级；若原项目也有 `lib/` 目录，迁入 `app/<项目名>/`）。
- **安全与精简边界**：`config/` 只放核心私钥密码与参数、`data/` 只放账号保存的状态信息（`accounts.csv` 零私钥落盘）、海量静态素材一律迁入 `assets/`。
- **无人值守调度接口**：`main.py --auto --action daily`（Node 为 `node index.js --auto --action daily`），以及 `--range`、`--workers`、`--force` 和标准 `--action`（`daily` / `query` / `force` / `preflight`），确保定时调度器与 Web 面板能用统一标准管理所有项目。
- **通用运行体验**：热键监控（`P` 暂停 / `R` 继续 / `Q` 安全保存退出）、代理熔断保护、退出摘要输出（`emit_auto_summary`）。
- **分批与断点续跑规范（跳过的号不占批次名额）**：凡涉及按批次（如每批 50 个号）运行且带批间休息的项目，**必须先过滤掉今日已完成的账号，再把剩余真正待跑的账号按 `batch_size` 凑满编组**；严禁按固定序号切片后才跳过（防止出现某批跳过 49 个、只跑 1 个号就白歇 10 分钟的情况），只有真正跑完一整批待跑号且后面仍有下一批时才进入批间休息。
- **本地多端口代理池（`local_pool`）与 Clash 动态端口规范**：
  - 所有走本地多端口代理池的项目，`config/proxy.json` 中的 `local_pool.ports` **统一使用宽范围字符串 `"7000-7195"`**（严禁写死窄数组如 `[7000..7065]` 或过小上限 `7077`，以自动兼容 Clash 动态订阅源增减节点）；
  - **必须开启启动探活**：默认设置 `"check_ports": true`、`"connect_timeout": 0.5`、`"probe_egress": true`、`"probe_url": "http://www.gstatic.com/generate_204"`，启动时并发过滤未监听端口，避免业务请求撞上空端口报错；
  - **探活状态码必须同时认可 `200` 与 `204`**：禁止写死 `status_code == 200`（`generate_204` 正常返回 HTTP `204`，误判会把全部健康端口标死）；
  - **端口解析与热刷新兼容**：端口解析器必须同时兼容范围字符串（`"7000-7195"`）、整数数组（`[7000, 7001]`）及可选的 `"ports_file"`（支持显式路径或自动探测 `AUTO_FACTORY_SHARED_DIR/live_clash_ports.json` 并按 `mtime` 热刷新，未配置或文件不存在时自动回退 `"7000-7195"` + TCP 探活）；
  - **跨段避雷与分包缓冲**：端口失败轮换统一使用底座 `choose_fallback_stride` / `chooseFallbackStride` 黄金比例互质步长跨段跳出连续坏段；手写 TCP/CONNECT 隧道探活必须循环缓冲直至 `\r\n\r\n`，防止响应头分包被截断误判。
- **限速精确重试与非幂等写操作防重**：
  - 限速等待优先调用底座 `parse_retry_after_ms` / `parseRetryAfterMs` 精确解析 `retry-after-ms`、`Retry-After`（秒 / HTTP-Date）、`x-ratelimit-reset-after` 与 `x-ratelimit-reset`；
  - 涉及创建订单、触发器、API Key、领取奖励等**非幂等写操作**，禁用底层超时盲重放（Node.js 传 `allowNetworkRetry: false`），超时或状态不明时先查服务端列表/状态对账复用，避免重复创建或重复领取。
- **无头浏览器伪装与隐藏功能识别**：
  - Playwright / CDP 无头模式在导航首包前统一调用底座 `applyStealthUaOverride` / `build_chrome_ua_override` 覆写 `userAgent` 与完整 `userAgentMetadata`（彻底清除 `HeadlessChrome`）并清理 `navigator.webdriver`；
  - 调用可能灰度/下线的边缘接口前，先通过页面公开导航或前端配置做只读特征识别，自动跳过网站隐藏功能，避免盲打普通用户不可访问的 API。
- **调度解耦、实时落盘、失败可见性与非 TTY 日志规范**：
  - 接入定时调度的单轮 `--action daily` 严禁被常驻 `loop` 模式的未来随机时间槽拦截跳过，并须**逐号实时落盘**每日进度；
  - 代理全挂或前置致命异常必须记入 `failed`，严禁静默塞进 `skipped` 掩盖故障；
  - 批量运行须在进入并发池前 0 请求预过滤当日已完成/冷却/跳过账号，避免白占 `batch_size` 触发批间休息；
  - 入口文件 `main.py` 必须导出顶层 `SUPPORTED_ACTIONS` 并判断 `if args.auto or not sys.stdin.isatty():`，防止非交互调用卡死；
  - 非 TTY 日志输出关闭 ANSI 颜色码时，必须保留 `[HH:MM:SS] [LEVEL] 图标 [序号/总数 0x地址]` 结构化前缀，让 Web 面板与手机中控自动着色；
  - 全站状态/题库依赖型任务先做一次公开只读版本指纹预检，大表批量查询优先内存汇聚后一次性原子落盘。
- **非私钥 / Privy / OAuth 凭证与 Chrome CDP 导出规范**：
  - 非私钥类凭证统一存于项目本地 `config/accounts.txt`，轮换令牌（如 Privy `refresh_token` + JWT 缓存）统一经底座 `PrivySessionVault` 原子写入 `config/sessions.json`（均在 `NEVER_INHERIT_FILES` 与四道门禁保护内，严禁跨项目继承或写入 `data/accounts.csv`）；
  - 多开 Chrome（`9222+`）批量导出凭证统一使用模板 `tools/import_from_cdp.py`，强制按 `chrome_<N>` 数值升序排齐写入，保证 `--range` 与多开编号一一对应。

### 2. 用不到的流程——果断做减法（裁剪）
- **裁剪菜单**：在 `ui/menu.py`（或 `ui/menu.js`）中**直接删除**项目用不到的菜单项（例如项目不需要生成小号拉新，就删掉“拉新模式”）。
- **裁剪提示文案**：在环境体检 `run_preflight` 与菜单说明中，删掉无关的“接码邮箱 / X 登录态 / 本地打码”等字样，只显示本项目真正在用的检查项。
- **裁剪配置文件与空目录**：`config/` 下只保留本项目真正需要的私钥、密码和配置文件；`data/` 下不要创建用不到的 `browser/`、`screenshots/` 等空目录。

### 3. 项目独有流程——大方做加法（扩展）
- **不要把高频功能藏起来**：如果原项目有高频使用的独立流程（例如“单独跑一次性初始化”、“交互选择邀请码池”、“查看账号状态表”、“24 项分组菜单”、“导出邀请码”、“检查/拉起打码服务”、“答题补库”等），**直接加回 `ui/menu.py`（或 `ui/menu.js`）的主菜单**，同时也可以在 `tools/` 中保留 CLI 辅助工具。
- **在 `app/workflow.py`（或 `app/workflow.js`）中明确拆分流程方法**：
  - 例如同时提供 `run_daily()`、`run_onetime()`、`run_all()`、`run_query()`，以及只读工具方法；
  - 每次执行显式传入本次 `tasks` 列表，**禁止用共享实例属性保存单次运行的任务列表**（防止先跑查询模式后污染下一次日常模式）；
  - 若业务有前置守护逻辑（如开跑前自动拉起本地打码服务），放在 `app/workflow.*` 的对应流程入口处统一触发。
- **在入口 CLI 中扩展 `--action`（确保 Web 面板自动识别）**：
  - Web 控制台会自动扫描项目入口 `main.py`（或 `index.js`）来生成「编辑项目」里的执行流程下拉列表。
  - **规范写法（三选一）**：
    1. 直接在 `add_argument("--action", ..., choices=["daily", "onetime", ...])` 中内联写出所有支持的流程；
    2. 在 `main.py` 顶层定义常量 `SUPPORTED_ACTIONS = ["daily", ...]`，再传给 `choices=[""] + SUPPORTED_ACTIONS`（推荐用于流程较多的项目）；
    3. 如需完全自定义每个流程的中文展示文案，可在项目根目录放置 `.autofactory_actions.json`（含 `auto_flag`、`workers_flag`、`supports_range` 与 `actions: [{"value": "...", "label": "..."}]`）。
  - 同时请保留标准参数 `--auto`、`--range`、`--workers`（或 `--threads`）与 `--force`，且不破坏原有的 `daily` / `query` / `force` / `preflight`。

---

## 四、创建新项目 / 改造旧项目的标准步骤

1. **复制模板到目标工作区**（不要在 `D:\auto-factory\templates` 内直接开发）：
   ```powershell
   # Python 项目
   Copy-Item -Recurse -Force "D:\auto-factory\templates\py_project" "D:\your_workspace\my_project"

   # Node.js 项目
   Copy-Item -Recurse -Force "D:\auto-factory\templates\js_project" "D:\your_workspace\my_project"
   ```
2. **清理无关示例配置**：进入新项目的 `config/`，把需要的 `*.example.*` 重命名去掉 `.example`，删除用不到的配置模板。
3. **分离静态素材、抓包调试产物与核心凭证**：
   - 将原项目中散落在根目录或 `config/` 下的图片库、发币素材（如 `creative/`、`素材meme/`）、ABI 文件全部移入 `assets/`；
   - 将抓包原始资料（`.har`、curl、接口响应、分析笔记）全部归入 `_dev/captures/`，临时调试脚本与运行转储归入 `_dev/test_files/`；
   - 确保 `config/` 下**只有**私钥、密码、代理与参数配置文件；
   - 确保 `data/` 下**只有** `accounts.csv`、每日进度 CSV/JSON 与账号保存的状态文件（删除 `data/browser`、`data/screenshots`、`data/logs` 等非核心目录）。
4. **编写或迁入业务代码**：
   - 将接口请求写入 `app/api.py`（或 `app/api.js`）；
   - 将复杂协议模块拆到 `app/<项目名>/`；
   - 在 `app/workflow.py`（或 `app/workflow.js`）中实现 `ProjectRunner` 的各个业务流程。
5. **定制交互菜单**：编辑 `ui/menu.py`（或 `ui/menu.js`），删掉用不到的模板选项，补齐本项目所有高频操作与只读工具。
6. **安装依赖并自检**：
   - Python：`pip install -r requirements.txt` → `python main.py --auto --action preflight`
   - Node.js：`npm install` → `node index.js --auto --action preflight`
7. **编写并运行离线测试**：在 `test/` 下覆盖核心流程、台账防私钥泄漏、菜单裁剪与日切跳过逻辑，确认全部通过后再实盘运行。

---

## 五、工程与代码规范

- 统一使用 **UTF-8** 编码与 **简体中文** 注释（函数文档注释与关键逻辑注释）。
- 保留国际通用技术术语与品牌原名（如 `API`、`CLI`、`JSON`、`UTC`、`HTTP`、`Google` 等）。
- 敏感文件（`config/wallets.txt`、`config/proxy.json`、`config/*.txt`、`.env`、`logs/`）及本地开发隔离目录（`_dev/`）务必保持被 `.gitignore` 与打包门禁排除，严禁随脱敏版或源码仓库外泄。
