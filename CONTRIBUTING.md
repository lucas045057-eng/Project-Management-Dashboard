# 🤝 Auto-Factory 群内共创协作指南 (`CONTRIBUTING.md`)

欢迎一起共建 **Auto-Factory 跨平台自动化调度、双机原子同步与手机中控框架**！  
本仓库采用 **「私密共创开发仓 + 公开加密热更新分发」** 双轨模式：所有核心成员在这里通过 **Issue + 分支 + Pull Request (PR)** 一起迭代，合并并验证稳定后，由管理员统一打加密版本推送给全体群友自动热更新。

---

## 1. 共创核心规则（3 条底线）

1. **禁止直接向 `main` 分支推送代码**：所有改动必须从最新 `main` 切出独立功能/修复分支，通过 **Pull Request** 提交，经 CI 全绿 + 管理员审核通过后合并。
2. **零敏感信息入库红线**：严禁提交任何真实私钥、助记词、Cookie、邮箱密码、代理账密、`mac_connection.json`、`live_clash_ports.json`、`hub/data/` 或 `_dev/` 抓包文件。所有配置模板一律命名为 `*.example.*`。
3. **测试先行与跨平台规范**：
   - 修复非琐碎 Bug 或新增核心能力，须同步补充离线单元测试；
   - `.sh` / `.command` / `.plist.template` 必须保持纯 **LF** 换行符；根目录 `.bat` 必须为纯 **ASCII + CRLF**；
   - Python 网络请求 (`requests.Session` / `httpx.Client`) 必须显式设置 `trust_env = False`。

---

## 2. 标准共创开发流程（5 步走）

```bash
# 1. 同步最新 main 分支
git checkout main
git pull origin main

# 2. 按功能或修复新建分支（命名：feat/xxx、fix/xxx、docs/xxx）
git checkout -b feat/panel-dark-theme

# 3. 编写代码并补充离线单测（建议先在 Issues 里认领或新建提案，避免多人撞车）

# 4. 提交前本地必跑三连自检（与 GitHub Actions CI 完全一致）
python scripts/ci_security_audit.py
python -m unittest discover -s tests
python -m unittest discover -s projects/demo_hello/test
# 如修改了 hub/，同时运行：cd hub && pytest -v tests/test_hub.py

# 5. 推送分支并在 GitHub 页面发起 Pull Request
git add <你修改的文件>
git commit -m "feat(panel): 简明描述本次改动"
git push -u origin feat/panel-dark-theme
```

> 发起 PR 后，GitHub Actions 会自动在 **Ubuntu + Windows** 双平台执行防泄露审计与全量单测。CI 全绿后，管理员 Review 并点 **Squash and merge** 即可合入主干！

---

## 3. 🤖 懒人福利：直接让 AI 帮你改代码并提 PR

如果你使用 **Claude Code / Cursor / Codex / Google Antigravity**，直接复制下面这段提示词发给 AI：

````text
请先阅读本仓库的 AGENTS.md 和 CONTRIBUTING.md。
我想为 Auto-Factory 贡献一个改动：【在这里简述你要加的功能或要修的 Bug】。

请严格按共创流程协助我：
1. 先检查 git status，从最新 main 切出一个规范命名的功能分支（如 feat/xxx 或 fix/xxx），绝不直接改 main；
2. 遵循最小变更原则完成代码修改，并同步补充对应的离线单元测试；
3. 严禁触碰或提交任何真实配置、私钥、mac_connection.json、hub/data/ 或 _dev/；
4. 改完后运行 `python scripts/ci_security_audit.py` 和 `python -m unittest discover -s tests`（改了 hub 则再跑 `pytest hub/tests`），确保全部 PASS；
5. 向我展示 `git diff --stat` 与推荐的 commit 信息及 PR 说明，经我确认后再 commit 并 push 分支。
````

---

## 4. 管理员合完 PR 后如何发加密热更新给小白群友

在管理员本机拉取最新共创 `main` 后，切到主生产工厂目录执行一条发布命令即可（自动脱敏审计 + 加密 `.afpkg` + 签名 + 推送至公开仓 `Project-Management-Dashboard` Release，老群友重启即无感升级）：

```powershell
# 1. 在共创目录拉取最新已合并代码
cd D:\auto-factory-public
git checkout main
git pull origin main

# 2. 在主工厂目录递增版本号发布加密热更新（按提示盲打输入共享授权码与签名口令）
cd D:\auto-factory
python publish.py release AutoFactory --version 1.0.1 --repo runway6/Project-Management-Dashboard --source-dir D:\auto-factory-public --entry launcher.py --notes "汇总本次共创 PR 的更新内容"
```
