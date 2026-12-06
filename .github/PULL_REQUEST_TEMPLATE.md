## 改动说明
<!-- 简明说明本次 PR 解决了什么问题或新增了什么能力，关联 Issue 编号（如 Closes #12） -->
- 

## 改动类型
- [ ] 🐛 Bug 修复 (`fix`)
- [ ] ✨ 新功能 (`feat`)
- [ ] 📖 文档完善 (`docs`)
- [ ] ♻️ 重构 / 性能优化 (`refactor` / `perf`)

## 提交前自检（必填）
- [ ] 已运行 `python scripts/ci_security_audit.py` 且 **0 告警**（确认零私钥、零 Cookie、零 `mac_connection.json`、零 `_dev/`、换行符合规）
- [ ] 已运行 `python -m unittest discover -s tests` 全部通过
- [ ] 如修改了 `hub/`，已确认兼容 macOS 与 Windows 且 `pytest hub/tests` 通过
- [ ] 如修改了现有配置项，已确保对旧配置向下兼容（不会破坏群友已有 `config/` 与 `projects.yaml`）

## 没测到的边界 / 潜在风险（如实交代）
- 
