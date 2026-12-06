# demo_hello — Auto-Factory V2 全链路验证演示项目

这是一个零外部依赖、零网络请求的最小标准 V2 示例项目，用于在刚部署好 Auto-Factory 后的 3 秒内验证整套链路是否工作正常：

- **本地冒烟**：
  ```bash
  python projects/demo_hello/main.py --auto --action preflight
  python projects/demo_hello/main.py --auto --action daily --range all
  ```
- **通过调度器触发**：
  ```bash
  python scheduler.py --run-now demo_hello
  ```
- **验证点**：运行后在 Web 面板或手机中控台刷新，应能看到 `demo_hello` 的今日完成进度 `3/3`、实时日志与 `[AUTO_SUMMARY]` 状态。确认全链路畅通后，即可在面板中将其归档或用 `python 1_新建项目.py` 创建自己的业务项目。
