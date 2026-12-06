# 🛠️ Auto-Factory 日常操作、接入项目与排障手册 (`OPERATIONS_GUIDE.md`)

部署完成后，这份手册告诉你每天怎么用面板、怎么接入自己的新脚本、怎么改代码同步上 Mac、以及遇到常见问题怎么 1 分钟排查恢复。

---

## 一、日常入口一览

| 场景 | 入口 | 端口 / 命令 |
| :--- | :--- | :--- |
| **Windows 本地全功能总控（双机管理）** | 双击 `一键启动控制台.bat` 选 `[4]` | `http://127.0.0.1:8765`（`panel_server.py`） |
| **纯 Windows / 纯 Mac 单机三件套** | Win 双击 `一键启动本地调度与中控.bat`<br/>Mac 双击 `start_local_mac.command` | `http://127.0.0.1:8765`（`hub`）+ `:8766` |
| **手机 5G 外网远程中控** | 手机浏览器 / 桌面 PWA 图标 | `https://panel.你的域名`（Cloudflare Zero Trust） |
| **命令行交互总控台** | `python launcher.py` | `[0]~[9]` 全部常用工具一键调用 |
| **离线回归体检** | `python -m unittest discover -s tests` | 改核心代码后必跑 |

---

## 二、Windows 本地 Web 管理面板操作指南 (`panel_server.py`)

适合在 Windows 开发机上统筹管理所有项目与双机同步：

1. **顶部状态条**：
   - 显示 Mac 连接状态、当前生效版本号（`rel-YYYYMMDD-HHMMSS`）、当前活跃运行任务数（`x/5`）与磁盘可用空间；
   - 如果本地某项目的核心业务代码改过但还没推送到 Mac，顶部会自动亮起差异提醒徽章（基于 SHA-256 指纹对比，自动忽略文档/测试/临时文件噪音）。
2. **新增 / 编辑项目排期**：
   - 点击 **「+ 新增项目」** 或行内 **「编辑」**：设置项目 ID、入口脚本、启动参数（如 `--auto --action daily --range all --workers 5`）、每日 UTC 执行时间（面板自动换算并显示对应北京时间，并支持智能推荐空闲错峰时段）、超时分钟与重试次数；
   - **保存后自动热同步**：若已配置 `mac_connection.json`，保存时会自动把 `projects.yaml` 秒级热同步到 Mac，调度器 20 秒内自动生效，无需重新部署代码。
3. **🚀 同步到 Mac（原子部署）**：
   - **平时只改了某 1 个项目的代码**：只勾选该项目，**不要勾选** `--sync-secrets`，点击部署即可——Mac 上其他项目代码、所有私钥和历史台账原封不动！
   - **首次上线新项目，或修改了 `config/` 里的私钥/代理/配置**：勾选目标项目 + **勾选 `--sync-secrets`**，系统会把 `config/` 压缩成单个 `.tar.gz` 经 SSH 2 秒传上 Mac `shared/` 并自动挂载。
   - **1 秒回滚**：万一新版本异常，点「回滚上一版」（或命令行 `python mac_deploy.py rollback`），立即切回 `previous` 版本。
4. **单项目远程操作**：
   - **▶ 立即运行**：不等到 UTC 排期点，立刻在 Mac 触发运行（遵循并发互斥锁，同一项目不会重入）；
   - **⏹ 停止**：核验 PID 安全终止当前正在跑的进程树；
   - **📜 看日志**：实时拉取该项目当日隔离日志，支持按「仅看报错/警告」和关键字过滤；
   - **切换代理模式**：支持在面板直接切换项目的 `local_pool` / `dynamic` 代理模式并热同步至 Mac。

---

## 三、手机 5G 公网中控台操作指南 (`hub/`)

手机打开 `https://panel.你的域名`（或本机 `http://127.0.0.1:8765`），顶部有两个主视图切换：

### 视图 1：「🏭 Auto-Factory（现役项目）」
1. **顶部告警条与 KPI 卡片**：
   - 自动扫描当日各项目日志最后 48KB，若发现 `401 Unauthorized` / `登录过期` / `Cookie 失效` / `Token expired` 等关键词，**自动在页面最顶部高亮置顶告警**，点一下直接定位到报错行！
   - 展示当日总账号完成数 / 跳过数 / 失败数、在线并发数、磁盘可用空间与日期切换（可回看历史 UTC 日期台账）。
2. **每张项目卡片的核心操作**：
   - **双段进度条**：直观展示 `已完成 + 已跳过 / 总账号数`，绿/灰/红一眼看懂当天战果；
   - **▶ 运行 / ⚡ 临时参数**：不修改 `projects.yaml`，临时传参试跑（例如 `--auto --action daily --range 1-5 --workers 1` 单号/小批次排障超级顺手）；
   - **⏹ 停止 / 强制终止**：任务卡死时远程安全掐断；
   - **📜 日志**：支持 4 档过滤（全部 / 仅报错 / 仅登录异常 / 关键字搜索），手机 5G 加载极快；
   - **✏️ 改排期 / 暂停 / 启用**：临时调整 UTC 时间、暂停某项目或重置今日运行标记。
   > ⚠️ **双机模式重要提醒**：在手机端改的排期会在 Mac 上 20 秒内热生效，但下次你在 Windows 点部署时会被 Windows 侧的 `projects.yaml` 覆盖。**需要长期保留的排期改动，记得同步改回 Windows 侧的 `projects.yaml`！**

### 视图 2：「🧩 独立扩展项目」
用来托管不符合 V2 结构、但你想 24 小时挂机或在线维护的小工具/监控脚本：
- 支持 **定时（Cron 表达式）** 与 **24h 常驻守护（挂掉自动指数退避重启）** 两种模式；
- 支持配置 Git 仓库地址一键拉取更新；
- 支持 **在线粘贴更新 Cookie / Token / 环境变量 / 鉴权文件**（保存后可选自动触发一次验证重跑）；
- 支持配置重登脚本与二维码图片路径（手机端直接显示最新登录二维码扫码重登）。

### 右上角「⚙️ 设置与手机推送通知」
配置好推送后，任务失败、登录过期或每日定时日报会自动推到你的手机：
- **Bark**（iPhone 强烈推荐）：填入你的 Bark 推送 URL；
- **飞书 / 企业微信 / 钉钉 / Telegram / 自定义 Webhook**：按提示填入机器人 Webhook 或 Bot Token + Chat ID，点「发送测试推送」验证秒收。

---

## 四、如何新建或接入你自己的自动化项目

### 方式 1：从零新建标准 V2 项目（推荐）
```bash
python 1_新建项目.py
```
按交互提示输入英文项目 ID（例如 `my_airdrop`）、语言类型（Python 或 Node.js）和每日 UTC 排期时间。脚本会自动生成符合 V2 规范的完整目录结构：

```text
projects/my_airdrop/
├── .autofactory_project   # 项目元信息标识
├── main.py (或 index.js)  # 标准 CLI 入口（--auto / --action / --range / --workers / --force）
├── app/                   # 你只需要把业务代码写在这里（api.* / workflow.*）
├── lib/ (或 core/utils/)  # 固定通用底座（后续可用 3_升级所有项目底座.py 统一热升级）
├── ui/                    # 交互菜单
├── config/                # 真实私钥/代理/参数（仅 *.example.* 进 Git，真实文件绝不入库）
├── data/                  # 账号无私钥台账（data/daily/daily_tasks_YYYY-MM-DD.csv）
├── assets/                # 静态公开素材（图片、ABI 等）
├── test/                  # 正式离线单元测试
└── _dev/
    ├── captures/          # 抓包 .har / 接口逆向笔记（绝不入库、绝不上 Mac）
    └── test_files/        # 临时调试脚本与响应转储（绝不入库、绝不上 Mac）
```

### 方式 2：把已有的老脚本接入 Auto-Factory
只要你的脚本满足以下 **4 条极简契约**，就能完美融入调度器、双段进度条与手机中控台（或者直接把老脚本和 [`AI_PROMPT_GUIDE.md`](AI_PROMPT_GUIDE.md) 的场景 3 提示词发给 AI，让 AI 3 分钟帮你改好！）：
1. **放在 `projects/<项目ID>/` 扁平一级目录**，入口为 `main.py` 或 `index.js`；
2. **支持非交互 `--auto` 参数**：运行期间绝不阻塞等待 `input()` 键盘输入；
3. **退出前打印一行标准 JSON 摘要**：
   ```text
   [AUTO_SUMMARY] {"total": 50, "success": 48, "skipped": 2, "failed": 0}
   ```
4. **所有读写路径兼容 `AUTO_FACTORY_SHARED_DIR`**：
   - 使用底座 `ProjectPaths`（Python 在 `lib/paths.py`，Node.js 在 `core/paths.js`）读取 `config/` 和写入 `data/daily/daily_tasks_YYYY-MM-DD.csv`，双机同步后数据自动持久化在 `shared/`，升级代码绝不丢数据！
   - Python 使用 `requests.Session()` 时务必写 `session.trust_env = False`，避免被系统代理覆盖代码指定的端口池。

### 上线前必做三连验证
```bash
# 1. 环境预检
python projects/<项目ID>/main.py --auto --action preflight

# 2. 单号冒烟测试
python projects/<项目ID>/main.py --auto --action daily --range 1-1 --workers 1

# 3. 干跑预演部署清单（双机模式：确认零私钥泄露、零 _dev 文件）
python mac_deploy.py dry-run --only <项目ID>

# 4. 首次同步上 Mac（含 config/）
python mac_deploy.py deploy --only <项目ID> --sync-secrets
```

---

## 五、命令行高频操作速查表

```bash
# 查看所有项目排期（同步展示 UTC 与北京时间）
python manage_projects.py status

# 仅同步单个项目的最新代码到 Mac（不动 config/ 与 data/）
python mac_deploy.py deploy --only <项目ID>

# 同步单个项目代码 + 更新其 config/ 下的私钥/代理/配置
python mac_deploy.py deploy --only <项目ID> --sync-secrets

# 查看 Mac 运行版本、守护进程、活跃任务与今日看板
python mac_deploy.py status
python 5_查看Mac状态.py

# 异常 1 秒回滚到上一个正常版本
python mac_deploy.py rollback

# 在本机直接试跑某个已登记项目（不改排期）
python scheduler.py --run-now <项目ID> --override-args "--auto --action daily --range 1-1 --workers 1"

# 升级 core_lib/ 后，一键热更新全部标准项目的底座
python 3_升级所有项目底座.py

# 将某个项目打包成 100% 脱敏的 .zip 发给群友
python 2_打包发群里.py
```

---

## 六、常见运维问题与排障速查

### 1. 部署到 Mac 时提示 `exit code 75`（拒绝切换版本）
- **原因**：Mac 上此时正有项目在运行，活跃任务保护机制拒绝强行切版本以防打断在途任务。
- **处理**：在面板上等该任务跑完（或手动点「⏹ 停止」），再重新点部署即可。

### 2. 路由器重启后 Windows 连不上 Mac（SSH 超时）
- **原因**：路由器给 Mac 分配了新的局域网 IP。
- **处理**：
  1. 在 Mac 终端运行 `ipconfig getifaddr en0` 查看新 IP；
  2. 修改 Windows 根目录 `mac_connection.json` 里的 `mac_host`；
  3. 执行 `python mac_deploy.py status` 验证恢复（强烈建议在路由器后台绑定 Mac 静态 DHCP IP 永绝后患）。

### 3. Mac 上服务没反应，如何手动重启后台守护？
在 Mac 终端执行：
```bash
# 查看所有 Auto-Factory 相关服务状态
launchctl list | grep autofactory

# 重启 24h 调度器
launchctl kickstart -k "gui/$(id -u)/com.autofactory.scheduler"

# 重启 8766 只读监控
launchctl kickstart -k "gui/$(id -u)/com.autofactory.monitor"

# 重启 8765 手机中控台
launchctl kickstart -k "gui/$(id -u)/com.autofactory.hub"

# 重启 Cloudflare Tunnel 隧道
launchctl kickstart -k "gui/$(id -u)/com.autofactory.cloudflared"
```

### 4. Python 脚本在 Mac 上无视代码指定的代理，全走了系统代理
- **原因**：macOS 开启 Clash 系统代理后，`requests` 默认读取环境变量 `HTTP_PROXY` 静默覆盖自定义代理。
- **处理**：确保代码中使用底座 `lib/http_client.py`，或手动在 `requests.Session()` 后显式设置 `session.trust_env = False`。

### 5. `hub` 启动提示端口 `8765` 被占用
- **原因**：Windows 上 `panel_server.py` 和 `hub` 默认都使用 `8765` 端口。
- **处理**：
  - 双机模式：Windows 跑 `panel_server.py :8765`，Mac 跑 `hub :8765`，互不冲突；
  - 单机模式：直接用 `hub :8765`（已具备全部控制与手机访问功能），如需同时跑两者，给其中一个指定端口如 `python panel_server.py --port 8768` 或设置环境变量 `HUB_PORT=8768`。
