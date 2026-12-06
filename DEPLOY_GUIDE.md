# 🚀 Auto-Factory 全平台完整部署手册 (`DEPLOY_GUIDE.md`)

本手册覆盖从零搭建整套系统的全部步骤，你可以按自己手头的设备选择任意一条路线：
- **[路线一：纯 Windows 单机部署](#路线一纯-windows-单机部署最简单最快)**（只有一台 Windows 电脑）
- **[路线二：纯 Mac 单机部署](#路线二纯-mac-单机部署适合一台-mac-7x24-挂机)**（只有一台 Mac mini / MacBook）
- **[路线三：Windows 开发 + Mac 7×24 执行双机联动](#路线三windows--mac-双机原子同步部署旗舰黄金方案)**（推荐：Windows 写代码，Mac 稳跑）
- **[进阶 A：配置手机 5G 公网中控（Cloudflare Tunnel + Zero Trust 零端口暴露）](#进阶-a配置手机-5g-公网中控cloudflare-tunnel--zero-trust)**
- **[进阶 B：配置双核物理隔离代理池（日常梯子与脚本多端口池彻底分离）](#进阶-b配置双核物理隔离代理池可选)**

> 💡 **懒人捷径**：如果你装了 Claude Code / Cursor / Codex / Google Antigravity，可以直接打开本仓库并把 [`AI_PROMPT_GUIDE.md`](AI_PROMPT_GUIDE.md) 里的「场景 1 提示词」发给 AI，让 AI 自动帮你探测环境并一步步执行本手册！

---

## 0. 通用前置环境准备

### Windows 环境要求
1. **Python 3.10+**（推荐 3.11 ~ 3.13，安装时务必勾选 **Add python.exe to PATH**）。
2. **Git**（用于拉取代码与后续版本管理）。
3. **Node.js 18+ / 20+ / 22+**（可选：仅当你要跑 Node.js 自动化脚本时需要）。
4. **OpenSSH Client**（Windows 10/11 已内置，可在 PowerShell 输入 `ssh -V` 验证；仅双机模式需要）。

### macOS 环境要求（Apple Silicon M1/M2/M3/M4 与 Intel 均支持）
1. **Homebrew**（推荐，方便装工具）：
   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```
2. **Python 3.11+（推荐 3.13）与可选 Node.js**：
   ```bash
   brew install python@3.13 node
   ```
3. 验证版本：
   ```bash
   python3 --version
   node --version   # 可选
   ```

---

## 路线一：纯 Windows 单机部署（最简单最快）

适合只有一台 Windows 电脑，希望实现「24 小时定时跑项目 + 浏览器可视化看台账日志 + 可选手机远程控机」的用户。

### 第 1 步：下载代码并安装依赖
建议把仓库放在一个**不含中文、不含空格**的短路径（如 `D:\auto-factory`）：

```powershell
cd D:\auto-factory

# 1. 安装工厂核心依赖
pip install -r requirements.txt

# 2. 安装跨平台 Web / 手机中控台 (hub) 依赖
pip install -r hub\requirements.txt

# 3. 自检依赖是否齐全
python start_local_stack.py --check
```

### 第 2 步：跑通内置演示项目验证链路
```powershell
python scheduler.py --run-now demo_hello
```
看到输出 `demo_hello` 成功与 `[AUTO_SUMMARY]` 即表示调度器与台账完全正常。

### 第 3 步：一键启动单机三件套
直接双击根目录的 **`一键启动本地调度与中控.bat`**（或在终端运行 `python start_local_stack.py`）：
- 自动同时拉起：
  1. `scheduler.py`（24h UTC 定时调度器）
  2. `mac_monitor.py`（`127.0.0.1:8766` 只读监控与每日台账接口）
  3. `hub`（`127.0.0.1:8765` Web / 手机中控台）
- 浏览器会自动弹出 **`http://127.0.0.1:8765`**。
- 点击页面上 `demo_hello` 卡片的 **「▶ 运行」** 和 **「📜 日志」**，看到实时日志与 `3/3` 进度条即大功告成！

### 第 4 步（可选）：配置 Windows 开机自启
1. 打开 **Windows 任务计划程序**（按 `Win + R` 输入 `taskschd.msc`）。
2. 右侧点击 **创建任务**：
   - 名称：`AutoFactoryLocalStack`
   - 勾选 **不管用户是否登录都要运行**（或选择 **仅在用户登录时运行**，更方便看本地网络/代理）
   - 触发器：**启动时** 或 **登录时**
   - 操作：程序填 `pythonw.exe`（或 `python.exe`），参数填 `start_local_stack.py --no-browser`，起始于填 `D:\auto-factory`
   - 条件：取消勾选“只有在计算机使用交流电源时才启动”
3. 如需手机在外网远程操控这台 Windows，直接跳转至 [**进阶 A：配置手机 5G 公网中控**](#进阶-a配置手机-5g-公网中控cloudflare-tunnel--zero-trust)。

---

## 路线二：纯 Mac 单机部署（适合一台 Mac 7×24 挂机）

适合直接在 Mac mini / MacBook 上开发并 7×24 无人值守运行的用户。

### 第 1 步：放好目录并安装依赖
建议放在 `~/auto-factory`：

```bash
cd ~/auto-factory

# 1. 安装工厂核心依赖
python3 -m pip install -r requirements.txt

# 2. 为手机/Web 中控台创建独立虚拟环境并安装依赖（推荐，避免污染系统 Python）
python3 -m venv hub/.venv
hub/.venv/bin/pip install -r hub/requirements.txt

# 3. 赋予脚本可执行权限
chmod +x mac_setup.sh start_local_mac.command mac/*.sh hub/scripts/*.sh
```

### 第 2 步：快速体验（前台一键启动）
```bash
python3 start_local_stack.py
```
或者直接双击 Finder 里的 **`start_local_mac.command`**，浏览器打开 `http://127.0.0.1:8765` 即可使用。

### 第 3 步：升级为 7×24 永不休眠 + 开机自启守护服务（推荐）
如果你想合盖/断电重启后自动恢复运行：

```bash
cd ~/auto-factory

# 1. 创建本地 current 软链指向仓库本身（若纯 Mac 单机直跑）
ln -sfn "$PWD" "$PWD/current"

# 2. 运行 Mac 防休眠 + 注册调度器 (scheduler) 与监控 (monitor :8766) LaunchAgent
#    过程中会提示输入一次 Mac 开机密码，用于配置 pmset 永不休眠
bash mac_setup.sh

# 3. 注册手机/Web 中控台 (hub :8765) 开机自启 LaunchAgent
AUTO_FACTORY_ROOT="$PWD" bash hub/scripts/install_launchagent.sh
```

验证三个常驻服务全部在线：
```bash
launchctl list | grep autofactory
curl -s http://127.0.0.1:8766/api/overview | head -c 200
curl -s http://127.0.0.1:8765/api/health
```
如果全部返回正常 JSON，你的 Mac 已经进入 **7×24 全自动无人值守模式**！如需手机 5G 外网操控，继续看 [**进阶 A**](#进阶-a配置手机-5g-公网中控cloudflare-tunnel--zero-trust)。

---

## 路线三：Windows ↔ Mac 双机原子同步部署（旗舰黄金方案）

这是最稳的工程架构：**Windows 负责写代码、管排期、做测试；Mac 负责 7×24 不可变原子执行、只读监控与手机公网中控**。两台电脑处于**同一个局域网（同一路由器下）**即可。

### 第 1 步：Mac 端准备工作（仅首次做一次）
1. **开启 Mac 的 SSH 远程登录**：
   - 打开 Mac **系统设置 → 通用 → 共享 → 打开「远程登录 (Remote Login)」**。
   - 记住页面上显示的 `用户名@局域网IP`（也可在 Mac 终端执行 `whoami` 和 `ipconfig getifaddr en0` 获取）。
2. **建议在路由器后台给 Mac 绑定静态 DHCP IP**（防止路由器重启后 Mac IP 变化导致连不上）。
3. **（可选）开启 Mac 文件共享（方便 Windows 映射盘直读日志）**：
   - 系统设置 → 通用 → 共享 → 打开「文件共享」，把 `~/auto-factory/shared` 加入共享文件夹；
   - 之后在 Windows 资源管理器右键「此电脑 → 映射网络驱动器」，把 `\\<Mac局域网IP>\shared` 映射为 `M:` 盘（可随时直接在 Windows 查看 Mac 运行日志和台账，**但切勿用 SMB 往里拖大批量小文件**，传代码与配置务必走 SSH 原子部署！）。
4. 确保 Mac 已安装 Python 3.10+（推荐 `brew install python@3.13`）及依赖：
   ```bash
   python3 -m pip install pyyaml httpx requests certifi
   ```

### 第 2 步：Windows 端填写 `mac_connection.json`
1. 在 Windows 仓库根目录（例如 `D:\auto-factory`）安装依赖：
   ```powershell
   pip install -r requirements.txt
   ```
2. 复制模板文件 `mac_connection.example.json` 为 **`mac_connection.json`**（该文件已被 `.gitignore` 忽略，绝不会误推 Git），填入你 Mac 的真实信息：
   ```json
   {
     "mac_host": "192.168.1.100",
     "mac_user": "你的Mac用户名",
     "mac_port": 22,
     "root_dir": "~/auto-factory",
     "sync_secret_files": false,
     "secret_allowlist": []
   }
   ```

### 第 3 步：一键配对 Windows ↔ Mac SSH 免密登录并完成首次原子推送
在 Windows 终端执行（或直接双击 `0_首次配对Mac免密登录.bat`）：

```powershell
# 先干跑预览将要执行的步骤（零修改）
python 0_首次配对Mac.py --dry-run

# 正式配对：自动生成 Ed25519 密钥、写入 Mac authorized_keys 并触发首次部署
python 0_首次配对Mac.py
```
> 提示输入 `Password:` 时，盲打输入 Mac 的开机登录密码按回车（屏幕不显示星号属正常现象）。从此以后所有同步、查状态、看日志、启停任务**全部自动免密秒连**！

### 第 4 步：在 Mac 上执行一次初始化（开启防休眠 + 注册 24h 守护服务）
在 Mac 终端运行一次（首次部署已把 `mac_setup.sh` 推送至 `~/auto-factory/current/`）：

```bash
bash ~/auto-factory/current/mac_setup.sh
```
脚本会自动：
1. 调用 `sudo pmset` 关闭休眠、开启断电来电自启；
2. 安装 `~/auto-factory/bin/{activate_release.sh,run-current.sh,run-monitor.sh,mac_monitor.py}`；
3. 注册并拉起两个开机自启 `LaunchAgent`：
   - `com.autofactory.scheduler`（24h UTC 调度器）
   - `com.autofactory.monitor`（`8766` 只读监控服务端）

### 第 5 步：在 Windows 启动本地全功能 Web 总控面板
双击 **`一键启动控制台.bat`** → 输入 **`4`**（或直接运行 `python panel_server.py`），浏览器将打开 `http://127.0.0.1:8765`：
- 顶部显示 Mac 在线状态、当前生效版本号（`rel-YYYYMMDD-HHMMSS`）、磁盘剩余与并发数；
- 点击 `demo_hello` 行的 **「▶ 立即运行」** 与 **「📜 看日志」**，验证双机全链路闭环！

### 第 6 步（强烈推荐）：在 Mac 上部署手机 5G 中控台 (`hub`)
在 Mac 端放一份本仓库的 `hub/` 目录（例如放到 `~/autofactory-hub`），初始化虚拟环境并注册自启：

```bash
# 从 Windows 把 hub/ 复制到 Mac，或在 Mac 直接 git clone 本仓库后进入 hub/ 目录
cd ~/auto-factory-repo/hub   # 替换为你 Mac 上存放 hub 的实际路径

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
chmod +x scripts/*.sh

# 注册开机自启，自动关联 ~/auto-factory
AUTO_FACTORY_ROOT="$HOME/auto-factory" bash scripts/install_launchagent.sh
```
验证本机访问 `curl -s http://127.0.0.1:8765/api/health` 返回 `{"ok": true, ...}` 后，继续下面 **进阶 A** 打通手机 5G 公网访问！

---

## 进阶 A：配置手机 5G 公网中控（Cloudflare Tunnel + Zero Trust）

> 原理：本机中控台（`hub`）**只监听本机回环 `127.0.0.1:8765`**，不对外开任何防火墙端口；由 `cloudflared` 主动连向 Cloudflare 边缘节点，并叠加 **Cloudflare Zero Trust 邮箱验证码门禁**。免费、免公网 IP、手机开不开梯子都能秒开！

### 第 1 步：准备一个托管在 Cloudflare 的域名
1. 任意域名商购买一个最便宜的域名（如 `.top` / `.xyz` / `.cc`，首年通常只需几元人民币）。
2. 注册免费的 [Cloudflare 账号](https://dash.cloudflare.com/)，添加你的域名，按指引将域名的 NS 服务器修改为 Cloudflare 提供的两条 NS，等待生效（通常 5~15 分钟）。

### 第 2 步：创建 Cloudflare Tunnel 隧道并配置路由
1. 打开 **Cloudflare Zero Trust 控制台**（`https://one.dash.cloudflare.com/`）→ 左侧菜单 **Networks → Tunnels** → 点击 **Create a tunnel**。
2. 选择 **Cloudflared**，起个名字（例如 `my-factory-tunnel`）并保存。
3. 在 **Install and run a connector** 页面，**点击复制 Token / 安装命令**（里面包含一段 `eyJ...` 开头的长字符串）。
4. 点击下一步进入 **Public Hostname（公开主机名）** 配置：
   - **Subdomain**：`panel`（最终访问地址即 `https://panel.你的域名`）
   - **Domain**：选择你的域名
   - **Service Type**：`HTTP`
   - **URL**：`127.0.0.1:8765`
   - 点击 **Save hostname** 保存。

### 第 3 步：在本机启动 `cloudflared` 守护进程
- **如果你是 macOS**：
  ```bash
  # 1. 安装 cloudflared
  brew install cloudflared

  # 2. 复制上一步的 Cloudflare Token 后，一键自动提取 Token 并注册开机自启 LaunchAgent
  bash hub/scripts/setup_cloudflare_tunnel.sh --clipboard
  # （或手动传入：bash hub/scripts/setup_cloudflare_tunnel.sh "eyJh..."）
  ```
- **如果你是 Windows**：
  ```powershell
  # 1. 安装 cloudflared
  winget install --id Cloudflare.cloudflared

  # 2. 复制 Token 后运行（加 -InstallService 可用管理员权限注册 Windows 开机自启服务）
  cd D:\auto-factory\hub\scripts
  .\setup_cloudflare_tunnel_win.ps1 -FromClipboard
  # 注册为系统服务：.\setup_cloudflare_tunnel_win.ps1 -FromClipboard -InstallService
  ```

等 3~5 秒，回到 Cloudflare 后台 Tunnels 页面，看到状态变成绿色 **`HEALTHY` / `Connected`** 即打通！

### 第 4 步：强烈建议！配置 Cloudflare Zero Trust 邮箱验证码门禁
不加门禁的话，任何人猜到域名都能打开你的面板！加免费邮箱验证码门禁只需 2 分钟：
1. 在 Cloudflare Zero Trust 控制台进入 **Access → Applications → Add an application → Self-hosted**。
2. 填写：
   - **Application name**：`Auto-Factory Panel`
   - **Session Duration**：`1 month`（手机一个月只需验证一次邮箱，体验丝滑）
   - **Subdomain**：`panel`，**Domain**：选择你的域名
3. 下一步 **Policies（策略）**：
   - Policy name：`Allow Only Me`
   - Action：`Allow`
   - Include Selector 选 **`Emails`** → 填入**你自己的邮箱地址**
4. 保存后，用手机 5G 打开 `https://panel.你的域名`，你会看到 Cloudflare 登录页 → 输入你的邮箱 → 收 6 位验证码登入！
5. **（可选双重保险）** 你也可以在面板右上角 **「⚙️ 设置」** 中再加一层「面板访问密码」并填入 `panel_url` 与 Bark/飞书/TG 推送地址。
6. **添加到 iPhone 桌面图标**：Safari 打开面板 → 底部「分享」按钮 → 「添加到主屏幕」，即可像原生 App 一样一键全屏打开！

### ⚠️ 第 5 步（避坑必看！）：Clash Verge Rev 与 Cloudflare Tunnel 共存放行
如果你在运行 `cloudflared` 的机器上同时开着 **Clash Verge Rev（尤其是开了 TUN 模式）**，部分机场节点会拦截 `h2.cftunnel.com`，导致隧道频繁掉线。
**只需在 Clash Verge Rev 的全局扩展脚本 `Script.js` 的规则顶部加入直连放行即可 100% 解决**：

```javascript
function main(config) {
  const prependRules = [
    "PROCESS-NAME,cloudflared,DIRECT",
    "PROCESS-NAME,cloudflared.exe,DIRECT",
    "PROCESS-NAME,mihomo-pool,DIRECT",
    "PROCESS-NAME,mihomo-pool.exe,DIRECT",
    "DOMAIN-SUFFIX,argotunnel.com,DIRECT",
    "DOMAIN-SUFFIX,cftunnel.com,DIRECT",
    "IP-CIDR,198.41.192.0/24,DIRECT,no-resolve",
    "IP-CIDR,198.41.200.0/24,DIRECT,no-resolve",
  ];
  config.rules = [...prependRules, ...(config.rules || [])];

  // 若开启 Fake-IP，跳过 Tunnel 域名避免解析异常
  if (config.dns) {
    const skips = ["*.argotunnel.com", "*.cftunnel.com"];
    config.dns["fake-ip-filter"] = [
      ...new Set([...(config.dns["fake-ip-filter"] || []), ...skips]),
    ];
  }
  return config;
}
```

---

## 进阶 B：配置双核物理隔离代理池（可选）

如果你同时跑大流量多账号脚本和日常办公/AI 工具，强烈建议启用仓库内置的 `proxy_pool/` 双核物理隔离代理架构：
- 日常 Clash Verge Rev 保持纯净不重载，绝不打断 AI 工具长连接；
- 后台独立 `mihomo-pool` 进程独占 `127.0.0.1:7000-7195` 活节点多端口池 + `23010/23011` 免 TUN 动态住宅回环转发，每 30 分钟自动拉取订阅、`-t` 校验、零停机热重载并导出 `live_clash_ports.json`。

完整图文步骤与 AI 自动配置规范见：
👉 [**proxy_pool/双核物理隔离代理架构部署指南（含AI_Agent自动配置规范）.md**](proxy_pool/双核物理隔离代理架构部署指南（含AI_Agent自动配置规范）.md)

---

## ✅ 部署完成终极验收清单

- [ ] `python -m unittest discover -s tests` 全部离线单测通过
- [ ] `python scheduler.py --run-now demo_hello` 输出 `[AUTO_SUMMARY]` 且退出码为 `0`
- [ ] 本地浏览器打开 `http://127.0.0.1:8765` 能看到 `demo_hello` 的进度条 `3/3` 与实时日志
- [ ] （双机模式）`python mac_deploy.py status` 显示 Mac 在线、`Current: rel-...`、`Launchd` 已加载
- [ ] （公网中控）手机关闭 Wi-Fi 走 5G 流量打开 `https://panel.你的域名`，经 Zero Trust 邮箱验证后能正常查看看板并点一次 `demo_hello` 的「▶ 立即运行」

一切验收通过后，请阅读 [**`OPERATIONS_GUIDE.md`**](OPERATIONS_GUIDE.md) 开始你的日常自动化运维！
