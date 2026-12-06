# 🤝 Auto-Factory 开源共创协作指南 (`CONTRIBUTING.md`)

欢迎所有小伙伴一起共建 **Auto-Factory 跨平台自动化调度、双机原子同步与手机中控框架**！  
本仓库完全公开开源，采用标准的 **Fork → 改代码 → Pull Request (PR) → 自动 CI 验收 → 合并** 协作流程。

---

## 1. 如何下载最新代码（随时保持最新）

- **已克隆到本地（推荐）**：
  ```bash
  git checkout main
  git pull origin main
  ```
- **首次下载**：
  ```bash
  git clone https://github.com/runway6/Project-Management-Dashboard.git
  ```
- **不会用 Git 的小伙伴**：直接点击仓库首页绿色按钮 **`<> Code` → `Download ZIP`** 即可拿到最新完整源码和文档。

> 你的个人配置（`mac_connection.json`、`projects/*/config/`、`projects/*/data/`、`hub/data/`）均已被 `.gitignore` 保护，`git pull` 绝不会覆盖你的私钥与本地数据。

---

## 2. 如何上传你的修改（Fork + PR 4 步走）

1. 点击本仓库右上角 **`Fork`**，复制一份到你自己的 GitHub 账号下；
2. 克隆你 Fork 的仓库并切出新分支（建议先在 **Issues** 里看看有没有人在做同一个需求，避免撞车）：
   ```bash
   git clone https://github.com/<你的GitHub用户名>/Project-Management-Dashboard.git
   cd Project-Management-Dashboard
   git remote add upstream https://github.com/runway6/Project-Management-Dashboard.git

   # 每次开发前先同步主仓最新 main
   git fetch upstream && git checkout main && git merge upstream/main
   git checkout -b feat/你的功能名
   ```
3. 改完代码后，本地跑一遍 **防泄露审计 + 单测**（与云端 GitHub Actions CI 完全一致）：
   ```bash
   python scripts/ci_security_audit.py
   python -m unittest discover -s tests
   python -m unittest discover -s projects/demo_hello/test
   # 若改动了 hub/：cd hub && pytest -v tests/test_hub.py
   ```
4. 推送分支并提交 Pull Request：
   ```bash
   git add <你改动的文件>
   git commit -m "feat(panel): 简明描述本次改动"
   git push -u origin feat/你的功能名
   ```
   回到 GitHub 页面点击 **「Contribute → Open pull request」**，等 **Ubuntu + Windows 双平台 CI 全部绿勾** 后，由维护者审核合并进 `main`！

---

## 3. 共创 3 条红线

1. **严禁提交任何真实隐私与运行态文件**：`mac_connection.json`、私钥、助记词、Cookie、邮箱/代理账密、`hub/data/` 与 `_dev/` 抓包文件；所有配置模板必须命名为 `*.example.*`（云端 CI 会自动拦截）。
2. **跨平台工程规范**：`.sh` / `.command` / `.plist.template` 必须纯 **LF**；根目录 `.bat` 必须纯 **ASCII + CRLF**；Python 网络客户端必须显式设置 `trust_env = False`。
3. **测试与兼容底线**：新增功能或修复非琐碎 Bug 须同步补充离线单元测试；不破坏老用户已有的 `projects.yaml` 与 `config/` 配置兼容。

---

## 4. 🤖 懒人福利：直接让 AI 帮你拉更新 / 改代码提 PR

把本仓库用 **Cursor / Claude Code / Codex / Google Antigravity** 打开，直接复制下面任一句发给 AI：

- **同步最新代码**：
  > 「帮我把当前仓库同步到上游最新 `main`，并告诉我最近合进了哪些新功能或修复。」
- **让 AI 帮你做功能并准备 PR**：
  ````text
  请先阅读本仓库的 AGENTS.md 和 CONTRIBUTING.md。
  我想给这个项目贡献一个改动：【简述你的功能或修复】。
  请帮我：
  1. 基于最新 main 切出一个规范分支（如 feat/xxx 或 fix/xxx）；
  2. 按最小变更原则修改代码并补充对应离线单元测试；
  3. 严禁触碰或提交任何真实私钥、mac_connection.json、hub/data/ 或 _dev/；
  4. 运行 `python scripts/ci_security_audit.py` 与 `python -m unittest discover -s tests`（改了 hub 再跑 `pytest hub/tests`）确保全绿；
  5. 展示 `git diff --stat` 与推荐的 commit 信息和 PR 描述，经我确认后再 commit 并 push 分支。
  ````
