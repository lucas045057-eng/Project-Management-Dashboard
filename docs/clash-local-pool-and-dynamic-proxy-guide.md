# Clash 本地多端口节点池轮换 & 动态住宅代理切换操作手册

> 本手册适用于 **Windows / macOS** 环境下的自动化批量脚本（基于 **Clash Verge Rev / Mihomo 内核**），帮助你 **3 分钟** 搭建零流量费的 **Clash 本地多端口代理池 (`local_pool`)**，并掌握与 **动态住宅代理 (`dynamic`)** 一键切换及混合分流的完整玩法。

---

## 一、三种代理模式怎么选？

在项目的 `config/proxy.json` 中，只需修改顶部的 `"mode"` 字段，即可在三种模式间 **1 秒无损切换**（其余字段可全部保留，切回时无需重新填写）：

| 模式 (`mode`) | 原理与特点 | 适用场景 | 成本 |
| :--- | :--- | :--- | :--- |
| **`direct`** | 本机直连（不走任何代理） | 单号调试、本地无 IP 限制的纯只读查询 | 免费 |
| **`local_pool`** | **Clash 本地多端口节点池**（`127.0.0.1:7000~7195`），每个端口绑定机场订阅里的 1 个独立节点，脚本按号分配并自动跨段轮换 | 日常签到、链上推理、高频交互、几十到几百号分散出口 | **0 额外流量费**（复用现有机场订阅） |
| **`dynamic`** | **动态住宅代理（粘性会话）**，每个账号自动生成唯一 `{session}` 会话号，500~1000 号做到 **1 号 1 独立全球住宅 IP** | 严防机房 IP、严格限单 IP 每日次数的水龙头领水 / 批量注册 | 按流量计费（通常每 GB 几元） |

> 💡 **省钱黄金法则（双通道分流）**：
> 若脚本支持独立代理分流（例如 `config.json` 中 `worker_proxy_mode: "local_pool"`），建议把 **`proxy.json` 的 `mode` 设为 `dynamic`**（专供严格限 IP 的领水/注册），同时保持电脑开着 **Clash 本地端口池 `7000-7195`**——高频任务会自动走免费的 Clash 多端口池，**省下 95% 动态住宅流量费**！

---

## 二、方案 A：3 分钟搭建 Clash 本地多端口节点池 (`local_pool`)

### 架构原理

```mermaid
flowchart LR
    Sub["机场订阅 (50~150 个节点)"] -->|"Clash Verge 全局扩展脚本"| Clash["Clash Verge Rev (Mihomo 内核)"]
    Clash -->|"127.0.0.1:7000"| N1["节点 #1 (新加坡)"]
    Clash -->|"127.0.0.1:7001"| N2["节点 #2 (日本)"]
    Clash -->|"127.0.0.1:7002"| N3["节点 #3 (美国)"]
    Clash -->|"127.0.0.1:70xx"| NN["节点 #N (...)"]
    Script["自动化脚本 (ProxyRuntime)"] -->|"启动两段探活 + 按号绑定 + 黄金步长跨段轮换"| Clash
```

普通开 Clash 只有一个混合端口（如 `7897`），所有并发账号全挤在同一个节点上。通过 Mihomo 原生 `listeners` 功能，可以把订阅里的**每个节点分别映射到 `7000, 7001, 7002...` 本地端口**，实现免费多 IP 并发轮换，且**完全不影响你电脑日常浏览器上网**。

---

### 第 1 步：在 Clash Verge Rev 中添加「全局扩展脚本」

1. 安装并打开 **Clash Verge Rev**（Windows / macOS 通用，需基于 Mihomo / Clash Meta 内核），先正常导入你的机场订阅并确认节点能连外网。
2. 在左侧菜单点击 **「订阅 (Profiles)」** → 右上角点击 **「全局扩展脚本 (Global Extend Script)」**（右键选择「编辑」）。
3. 将下面这段脚本**完整复制粘贴**进去并保存：

```javascript
// Clash Verge Rev 全局扩展脚本：自动将机场节点映射为 127.0.0.1:7000-7195 多端口节点池
function main(config) {
  const proxies = Array.isArray(config.proxies) ? config.proxies : [];
  // 自动过滤机场说明节点（剩余流量、到期提醒、官网地址等无效占位项）
  const excludeRe = /(剩余流量|距离下次重置|套餐到期|导航页|官网|重置|到期|Traffic|Expire|下载专用|失联)/i;

  const existingListeners = Array.isArray(config.listeners) ? config.listeners : [];
  // 清理旧的自动端口池，保留用户自己手动写的其他监听器
  const listeners = existingListeners.filter(
    (item) => !(item && typeof item.name === "string" && item.name.startsWith("pool-"))
  );

  let port = 7000;
  const maxPort = 7195;
  for (const p of proxies) {
    if (!p || !p.name || excludeRe.test(p.name)) continue;
    if (port > maxPort) break;
    listeners.push({
      name: `pool-${port}`,
      type: "mixed",
      listen: "127.0.0.1",
      port: port,
      proxy: p.name,
    });
    port++;
  }

  // 【可选】如果你同时需要给“动态住宅代理”开本地免 TUN 中转隧道（见第三章 3.2），可取消下面注释：
  /*
  listeners.push({
    name: "residential-relay",
    type: "tunnel",
    listen: "127.0.0.1",
    port: 23010,
    network: ["tcp"],
    target: "gate.your-proxy-provider.com:3010", // 替换为你的动态住宅代理主机:端口
    // proxy: "你的代理策略组名", // 可选：不写则按 Clash 规则自动分流；若仍直连超时可显式指定一个稳定节点/策略组
  });
  */

  config.listeners = listeners;
  return config;
}
```

4. 保存后，右键点击当前正在使用的订阅 → 点击 **「刷新」** 或重新选中一次该订阅，让内核重新加载配置（无红色报错弹窗即表示加载成功）。

> ⚠️ **注意两点**：
> - 如果你的机场订阅节点是以 `proxy-providers`（外部集合）形式引入而非直接写在 `proxies` 里，节点名不在 `config.proxies` 中，需改用支持 `proxy-providers` 的订阅链接，或在机场面板导出普通 Clash YAML 订阅。
> - 如果订阅里只有 40 个有效节点，脚本只会监听 `7000-7039`，**不用手动改脚本里的 `7000-7195` 范围**，因为程序启动时会自动探活过滤未监听的端口。

---

### 第 2 步：配置脚本的 `config/proxy.json`

将项目目录里的 `config/proxy.example.json` 复制为 `config/proxy.json`，把 `"mode"` 改为 `"local_pool"`（其余参数直接沿用最佳默认值即可）：

```json
{
  "mode": "local_pool",
  "daily_timezone": "UTC",
  "rotate_tries": 5,
  "breaker_threshold": 5,
  "local_pool": {
    "host": "127.0.0.1",
    "ports": "7000-7195",
    "assignment": "account",
    "check_ports": true,
    "connect_timeout": 0.5,
    "probe_egress": true,
    "probe_url": "http://www.gstatic.com/generate_204",
    "probe_timeout": 6.0,
    "probe_concurrency": 16,
    "rotate_on_429": true,
    "rotate_on_connect_error": true,
    "node_cooldown_seconds": 120,
    "blacklist_first_ttl": 300,
    "blacklist_ttl": 1800,
    "blacklist_floor": 8
  },
  "dynamic": {
    "scheme": "http",
    "host": "YOUR_PROXY_HOST:PORT",
    "username": "YOUR_USER-sid-{session}-t-{sticky}",
    "password": "YOUR_PASSWORD",
    "session_style": "random",
    "sticky_minutes": 30,
    "max_accounts_per_ip": 1
  }
}
```

#### 核心参数说明
- **`ports: "7000-7195"`**：强烈建议配宽范围字符串（不要写死窄数组），启动探活会自动剔除空端口和死节点。
- **`check_ports: true` + `probe_egress: true`**：启动时自动做**两段式探活**（先 `0.5s` TCP 测通端口，再请求 `generate_204` 验证真实外网出口，自动认可 HTTP `200`/`204`）。
- **`rotate_tries: 5`**：单个账号遇 `429` 限流、连接超时或 SSL EOF 时，最多自动跨段换 5 个不同端口重试。
- **`node_cooldown_seconds: 120`**：某端口报错后临时冷却 120 秒，防止其他线程连环撞上同一坏节点。
- **`blacklist_first_ttl` / `blacklist_ttl` / `blacklist_floor`**：跨进程分级坏端口黑名单（首次失败拉黑 5 分钟，连续失败拉黑 30 分钟；健康端口低于 `8` 个时保底不再继续拉黑；探活失败率 `> 80%` 自动判定为测速源波动，绝不误杀全池）。

---

### 第 3 步：5 秒验证节点池是否真的生效

打开终端（Windows 用 PowerShell，Mac 用 Terminal），执行下面任意一条命令检查：

```powershell
# 1) 查看 7000~7010 端口是否已经在监听（Windows PowerShell）
7000..7005 | ForEach-Object { $p=$_; $ok=(Test-NetConnection 127.0.0.1 -Port $p -WarningAction SilentlyContinue).TcpTestSucceeded; "Port $p -> $ok" }
```

```bash
# 2) 验证 3 个不同端口查到的真实公网 IP 是否各不相同（Windows/Mac 通用，需已安装 curl）
curl -s --proxy http://127.0.0.1:7000 https://api.ipify.org && echo ""
curl -s --proxy http://127.0.0.1:7001 https://api.ipify.org && echo ""
curl -s --proxy http://127.0.0.1:7002 https://api.ipify.org && echo ""
```

✅ 如果返回了 **3 个互不相同的公网 IP**，说明 Clash 本地多端口节点池已经 100% 搭建成功！

---

## 三、方案 B：接入动态住宅代理 (`dynamic`) 与一键切换

### 3.1 直接配置 `dynamic` 模式

当你跑的项目严格限制单 IP 每日次数（例如水龙头单 IP 每天仅限 3 次），把 `config/proxy.json` 顶部改为 `"mode": "dynamic"`，并填好 `"dynamic"` 区块：

```json
{
  "mode": "dynamic",
  "rotate_tries": 5,
  "breaker_threshold": 5,
  "dynamic": {
    "scheme": "http",
    "host": "gate.your-proxy-provider.com:3010",
    "username": "YOUR_USER-region-Rand-sid-{session}-t-{sticky}",
    "password": "YOUR_PASSWORD",
    "session_style": "random",
    "sticky_minutes": 30,
    "max_accounts_per_ip": 1
  }
}
```

#### 用户名模板占位符说明（极其重要！）
脚本在运行时会自动把 `"username"` 中的占位符替换成**每个账号专属的全局唯一会话 ID**（毫秒时间戳 + 随机十六进制，千号零碰撞）：

| 占位符 | 含义 | 说明 |
| :--- | :--- | :--- |
| `{session}` / `{session_id}` / `{sid}` | 随机唯一会话号 | **必填！** 漏写会导致 1000 个账号共用同一个出口 IP 瞬间触发 429 |
| `{sticky}` | 粘性保活时长（分钟） | 自动替换成 `"sticky_minutes"` 的数值（如 `30`） |
| `"session_style"` | 会话号字符风格 | 默认 `"random"`（字母+数字）；若你的代理商只认纯数字会话号，改为 `"numeric"` |

#### 主流动态住宅代理商用户名写法参考（请以自己后台生成的示例为准）
- **格式 1（带 `-sid-` 与 `-t-`）**：`YOUR_USER-region-Rand-sid-{session}-t-{sticky}`
- **格式 2（带 `-session-` 与 `-sessTime-`）**：`YOUR_USER-zone-custom-session-{session}-sessTime-{sticky}`
- **格式 3（带 `_session-`）**：`YOUR_USER_country-US_session-{session}_lifetime-{sticky}m`
- **格式 4（不带粘性参数，仅按 session 换 IP）**：`YOUR_USER-session-{session}`

> 🔑 **怎么找自己的准确模板？**
> 登录你的动态住宅代理商后台 → 生成一条「粘性会话 (Sticky Session)」代理链接 → 把生成的随机 session 字符串替换成 `{session}`，把时长数字替换成 `{sticky}` 填进 `username` 即可！

---

### 3.2 进阶技巧：国内连境外动态代理超时/EOF？用 Clash 开本地中转隧道！

很多海外动态住宅代理网关（如 `gate.provider.com:3010`）在国内直连容易出现 `ReadTimeout` 或 `SSL: UNEXPECTED_EOF`。你**不需要给整个系统开 TUN 全局代理**，只需在 Clash Verge Rev 的全局扩展脚本里加一个 **TCP 中转隧道**：

1. 在第二章的全局扩展脚本里，取消 `residential-relay` 那段注释，把 `target` 改成你的动态住宅网关地址和端口（例如 `gate.provider.com:3010`），保存并重载 Clash。
2. 在脚本的 `config/proxy.json` 里，把 `dynamic.host` 改为本地中转端口：
   ```json
   "dynamic": {
     "scheme": "http",
     "host": "127.0.0.1:23010",
     "username": "YOUR_USER-region-Rand-sid-{session}-t-{sticky}",
     "password": "YOUR_PASSWORD",
     "session_style": "random",
     "sticky_minutes": 30
   }
   ```
3. **原理**：脚本把带 `{session}` 鉴权头的请求发给本地 `127.0.0.1:23010` → Clash 走稳定线路透传给境外动态住宅网关 → 住宅网关照常根据每个账号的 `{session}` 分配全球不同住宅 IP！**实测每个账号依然是 100% 独立的真实住宅公网 IP**，同时彻底解决国内直连丢包。

---

### 3.3 如何在 `local_pool` 和 `dynamic` 之间自由切换？

你的 `config/proxy.json` 可以**同时保留 `local_pool` 和 `dynamic` 两套完整配置**。日常切换只需改第 2 行 `"mode"` 这一个单词，保存后重启脚本即生效：

```json
// 切到 Clash 免费多端口节点池：
"mode": "local_pool",

// 切到动态住宅代理：
"mode": "dynamic",

// 切回本机直连（单号调试）：
"mode": "direct",
```

---

## 四、脚本底层智能轮换机制（开箱即用，无需手动干预）

1. **按号绑定 + 跨进程粘性持久化**：
   - `local_pool` 模式下，脚本按账号序号分散绑定到不同健康端口，避免多线程扎堆同一节点；
   - `dynamic` 模式下，每个账号的会话 ID 会持久化保存在 `data/proxy_sessions.json` 中，在 `sticky_minutes` 内保持同一 IP 不乱跳，减少目标站点的风控校验。
2. **黄金比例跨段轮换（彻底告别连续撞死段）**：
   - 当某端口遇到 `429`、连接超时或 TLS 断开时，脚本**不会傻傻地 `+1` 线性递增**（机场相邻端口往往在同一机房，容易连环报错），而是使用与健康池长度互质的**黄金比例步长**一步跨出坏段，秒切其他地区健康节点。
3. **自动隔离系统全局代理（防劫持）**：
   - 脚本发出的业务请求均显式设置 `trust_env = False`，即使你的电脑开着 Clash 系统代理（`127.0.0.1:7897`），也**绝不会静默覆盖掉你在 `proxy.json` 里指定的节点池或动态住宅出口**。
4. **单号触发 429 自动换新 IP**：
   - `dynamic` 模式下遇 429 调用 `rotate()` 会强制生成全新 `{session}` 立即换新住宅 IP；`local_pool` 模式下会将旧端口冷却 `120s` 并跨段切到新端口。

---

## 五、常见问题与 10 秒排障速查

| 现象 / 报错 | 常见原因 | 10 秒解决办法 |
| :--- | :--- | :--- |
| **`local_pool` 探活显示 `健康端口 0/196`** | Clash 未启动、全局扩展脚本未生效、或订阅使用 `proxy-providers` 导致 `config.proxies` 为空 | 1. 确认 Clash Verge Rev 已开启；<br>2. 跑第二章第 3 步的 PowerShell 端口检查；<br>3. 若 7000 未监听，检查扩展脚本保存后是否重新选中/刷新了订阅 |
| **多个账号查到的出口 IP 全是一模一样的** | ① `dynamic.username` 忘记写 `{session}` 占位符；<br>② 机场订阅里多个节点名其实共用同一个落地出口 IP | ① 检查 `username` 必须包含 `{session}`；<br>② 在终端用 `curl --proxy` 抽查 `7000/7005/7010` 确认机场是否真有多出口 |
| **`dynamic` 频繁报 `ReadTimeout` / `SSL UNEXPECTED_EOF`** | 国内直连海外动态住宅网关不稳定，或抽到慢速住宅节点 | ① 按 3.2 节给住宅网关配一个 Clash `127.0.0.1:23010` 本地 TCP 中转隧道；<br>② 把 `rotate_tries` 设为 `5`，让脚本自动秒切其他住宅出口 |
| **某些好端口一直被跳过** | 之前偶发网络波动被写进了 30 分钟本地黑名单 | 删除项目目录 `data/proxy_blacklist.json` 后重启即可立即释放全部端口（脚本本身也会在到期后自动解封） |
| **刷新机场订阅后发现部分端口不通** | 机场下架了旧节点、新增了新节点 | 重新在 Clash Verge Rev 刷新一次订阅，扩展脚本会自动重新分配 `7000+` 端口，重启自动化脚本即可重新探活对齐 |
| **开 20 并发但日志显示实际只开了 12 并发** | `local_pool` 健康节点只有 12 个 | 正常防撞保护！脚本会自动把并发收敛到不超过健康节点数，防止多账号挤爆同一个节点 |
