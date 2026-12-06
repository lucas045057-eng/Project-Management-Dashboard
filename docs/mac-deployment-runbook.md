# Mac 原子发布、新建/迁移项目与运维操作手册 (`docs/mac-deployment-runbook.md`)

> **Windows 权威源**：`<你的本地工作区目录>`（例如 `D:\auto-factory`；唯一代码、排期 `projects.yaml` 与配置编辑源；可选 SMB 映射 `M:` 盘指向 `\\<Mac局域网IP>\shared`）  
> **Mac 24h 执行主机**：`<your_mac_user>@<Mac局域网IP>:~/auto-factory`（Apple Silicon `arm64` / Intel 均兼容，不可变发布 `releases/<id>` + `current`/`previous` 原子切换）  
> **双端管控入口**：Windows 本地 Web 面板 `http://127.0.0.1:8765` ｜ 手机公网中控 `https://panel.your-domain.com`

---

## 1. 核心原则与远端目录布局

1. **Windows 唯一权威编辑源**：所有代码编写、排期调整都在 `D:\auto-factory` 完成，再原子同步至 Mac；**严禁直接修改 Mac 上的 `~/auto-factory/current/`**。
2. **代码、凭证、台账、研发脏区彻底分离（Auto-Factory V2）**：
   - `lib/`（Py）或 `core/` & `utils/`（JS）、`.autofactory_project`、`启动_Win.bat`、`启动_Mac.command`：固定底座，不在单项目手改；
   - `app/api.*`、`app/workflow.*`、`ui/menu.*`、`main.py` / `index.js`：业务代码；
   - `config/`：仅放核心私钥、密码、代理与参数小文件；
   - `data/`：仅放无私钥 `accounts.csv`、`daily/daily_tasks_YYYY-MM-DD.csv` 与持久化状态；
   - `assets/`：静态图片、素材库与合约 ABI（随代码打包）；
   - `test/`：正式离线单元测试；`_dev/captures/`（抓包资料）与 `_dev/test_files/`（临时调试产物）受四道门禁强排除，永不传上 Mac。
3. **严禁直接往 `M:` 盘拖海量小文件**：SMB 逐个握手极慢；通过 Web 面板勾选 `--sync-secrets` 或命令行 `mac_deploy.py deploy --only <ID> --sync-secrets` 会把 `config/` 压缩成单个 `.tar.gz` 走 SSH 秒传。

### Mac 远端目录结构

```text
~/auto-factory/
├── bin/
│   ├── activate_release.sh     # 校验、准备 .venv/.runtime、挂载 shared 软链、原子切换与回滚
│   └── run-current.sh          # LaunchAgent 稳定入口 (caffeinate + AUTO_FACTORY_SHARED_DIR)
├── current -> releases/<id>    # 当前正在运行的不可变版本
├── previous -> releases/<id>   # 上一个正常版本（1 秒回滚目标）
├── incoming/                   # Windows 上传暂存区（激活后自动清理）
├── releases/                   # 历史版本库（默认保留 current、previous 及最新 3 个非活跃版本）
├── shared/                     # 持久数据与运行时状态（绝不随发布被覆盖或删除，即 Windows M: 盘）
│   ├── logs/                   # mac_daemon.{out,err}.log、分项目运行日志
│   ├── scheduler/              # scheduler_daily_state.json 与 active_tasks/*.json
│   └── projects/<id>/          # 各项目持久配置 (config/)、脱敏台账 (data/) 与 logs/
└── deploy.lock/                # 部署互斥锁目录
```

---

## 2. 首次配对与 Mac 初始化（仅首次换机/重装执行）

```powershell
# 1. Windows 端预览并绑定 Ed25519 免密 SSH 登录
cd D:\auto-factory
python 0_首次配对Mac.py --dry-run
python 0_首次配对Mac.py
```

在 Mac 终端执行一次初始化（配置防休眠电源策略 + 渲染 `LaunchAgent`）：

```bash
bash ~/auto-factory/mac_setup.sh
```

---

## 3. 新建或迁入标准 V2 项目

### 场景 A：从零新建标准 V2 项目
双击 `一键启动控制台.bat` 选 `[6] 新建项目`，或终端执行：

```powershell
cd D:\auto-factory
python 1_新建项目.py
```

- 按提示输入英文项目 ID（直接扁平建在 `projects/<项目ID>/`）、语言类型（`py` / `js`）及每日 UTC 时间；
- 开发期如需避免误触发或与其他对话冲突，可暂不登记 `projects.yaml`（或设为 `enabled: false`）；
- 抓包资料统一放 `_dev/captures/`，临时调试脚本与转储放 `_dev/test_files/`；
- 代理规范：`config/proxy.json` 本地端口池统一设为 `"7000-7195"`，探活兼容 `200`/`204`；Python 项目所有 `requests.Session()` 必须显式设置 `session.trust_env = False`。

### 场景 B：迁入外部改造好的 V2 项目

```powershell
robocopy "D:\外部项目目录" "D:\auto-factory\projects\<项目ID>" /MIR /XD __pycache__ .pytest_cache .venv logs
```

迁入后核对必备清单：
- `.autofactory_project`、`main.py` / `index.js`（支持 `--auto` / `--action` / `--range` / `--workers`）、`requirements.txt` / `package.json`；
- 动作列表声明在 `choices=[...]`、`SUPPORTED_ACTIONS = [...]` 或 `.autofactory_actions.json`（供 Web 面板自动识别）；
- `data/accounts.csv` 零私钥列；抓包与调试产物归入 `_dev/`；海量静态素材迁入 `assets/`。

---

## 4. 本地三连自检（上 Mac 前必做）

```powershell
# 1. 工厂离线回归测试
cd D:\auto-factory
python -m unittest discover -s tests

# 2. 单项目离线测试与环境体检
cd D:\auto-factory\projects\<项目ID>
python run_tests.py
python main.py --auto --action preflight

# 3. 单号冒烟验证闭环
python main.py --auto --action daily --range 1-1 --workers 1
```

---

## 5. 登记排期与原子同步到 Mac

### 方式 1：Web 可视化总控台（推荐）
1. 双击 `一键启动控制台.bat` 选 `[4] 打开 Web 管理面板`（`http://127.0.0.1:8765`）；
2. 点击 **「+ 新增项目」** 或 **「编辑」** 配置排期与参数（保存即自动热同步 `projects.yaml` 到 Mac）；
3. 点击顶部 **「🚀 同步到 Mac」**：勾选目标项目（推荐单项目增量勾选）；**首次上线或改了 `config/` 下私钥/代理/配置时**勾选 `--sync-secrets`。

### 方式 2：命令行操作

```powershell
cd D:\auto-factory

# 查看当前排期（同时对照 UTC 与北京时间）
python manage_projects.py status

# 干跑预演（核对打包清单，确认零敏感泄露、零 _dev 文件）
python mac_deploy.py dry-run --only <项目ID>

# 首次上线，或修改了 config/ 下的私钥/代理/配置时（单项目增量 + 同步敏感配置）
python mac_deploy.py deploy --only <项目ID> --sync-secrets

# 平时仅改业务代码时（绝不动 Mac 已有 config/ 与 data/）
python mac_deploy.py deploy --only <项目ID>

# 交互式多选同步 / 查看远端状态 / 1 秒回滚上一版
python 4_同步到Mac.py
python 5_查看Mac状态.py
python mac_deploy.py rollback
```

---

## 6. 双端验收与安全保障机制

### 双端实时验证
- **Windows Web 面板**（`http://127.0.0.1:8765`）：点击 **「▶ 立即运行」** 或 **「📜 看日志」**；命令行也可用 `python 7_手动启动Mac项目.py` 或 `python 5_查看Mac状态.py --run <项目ID>`；
- **手机 5G 公网中控**（`https://panel.your-domain.com`）：Zero Trust 邮箱验证码登录后，可用 **「⚡ 临时参数」**（如 `1-10` / `workers 1`）不改配置直接试跑，实时查看日志、双段进度条与登录态异常告警。

### 底层安全保护
1. **活跃任务互斥保护**：调度器执行期间在 `shared/scheduler/active_tasks/` 维护活跃锁；`activate_release.sh` 切换版本前等待活跃任务，避免打断在途任务。
2. **`shared/` 跨版本持久化挂载**：各项目的 `config/`、`data/`、`logs/` 位于 `shared/projects/<id>/`，每次发布以软链挂载，代码更新或未带 `--sync-secrets` 时**绝不覆盖或删除 Mac 已有凭证与运行进度**。
3. **健康检查失败自动回滚**：切换 `current` 并重载 `com.autofactory.scheduler` 后立即执行健康校验，异常时自动恢复 `previous` 版本。

---

## 7. 日常变更速查与局域网 IP 变更恢复

### 常见变更速查表

| 场景 | 正确操作 |
| :--- | :--- |
| Windows Web 面板改排期 / 线程 / 参数 | 点保存即自动热同步 Mac，无需再手动部署。 |
| 手机端 `panel.your-domain.com` 临时暂停或改排期 | Mac 20 秒内热生效；**如需长期生效，务必同步更新 Windows 的 `projects.yaml`**，避免下次发版覆盖。 |
| 仅改单个项目代码（`.py` / `.js`） | `python mac_deploy.py deploy --only <项目ID>`（不加 `--sync-secrets`）。 |
| 增删私钥、换代理、改 `config/*.json` | `python mac_deploy.py deploy --only <项目ID> --sync-secrets`。 |
| 活动结束停跑（保留源码与数据） | Web 面板点「归档」或「移除」，或 `python manage_projects.py remove <ID> --yes`。 |
| 升级 `core_lib/` 通用底座 | 先 `python 3_升级所有项目底座.py`，再 `python mac_deploy.py deploy` 全量同步。 |
| 脱敏发群分享单项目 | 运行 `python 2_打包发群里.py`（自动剔除私钥、Cookie 与 `_dev/` 并通过安全审计）。 |

### 路由器重启 / Mac 局域网 IP 变更恢复
若 Mac 局域网 IP 发生变动：
1. 在 Mac 终端运行 `ipconfig getifaddr en0` 查看最新局域网 IP；
2. 更新 Windows 侧 `mac_connection.json` 中的 `mac_host`（若挂载了 SMB 映射盘也一并更新为 `\\<新IP>\shared`）；
3. 运行 `python mac_deploy.py status` 验证 SSH 与版本状态恢复连通（建议在路由器后台固定 Mac 静态 DHCP IP）。
