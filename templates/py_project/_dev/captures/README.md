# 抓包与逆向资料目录 (`_dev/captures/`)

本目录专用于存放本项目开发与排障期间收集的**原始抓包与接口逆向资料**，严禁散落在项目根目录、`docs/`、`assets/` 或 `data/` 中：

- 抓包原始文件：`.har`、`.pcap`、Charles / Fiddler / DevTools 导出包；
- 接口样本与逆向笔记：原始请求/响应 JSON、curl 命令记录、前端 JS 片段、接口分析文档与流程截图。

> **安全隔离保证**：`_dev/` 已被纳入 Git `.gitignore`、Mac 发布（`release_builder.py`）、群发脱敏包（`2_打包发群里.py`）与加密更新发布（`publisher/staging.py`）四道门禁的强制排除名单，永不上传 Mac、永不进入群发包。
