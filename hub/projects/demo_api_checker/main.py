"""演示项目：纯接口脚本 + 登录态过期检测规范示例。

你可以在 Windows 上开发自己的程序时参考这个极简约定：
1. 凭证通过环境变量（os.environ["COOKIE"]）或同目录 cookies.json 读取，绝不写死进代码或 Git。
2. 一旦接口返回 401 / 登录态失效：
   - 打印包含 [AUTH_EXPIRED] 的提示，并 sys.exit(41)
   - Mac 中控台会自动把项目标黄为「🔑 登录过期」并立刻推送手机提醒！
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

AUTH_EXPIRED_EXIT_CODE = int(os.environ.get("HUB_AUTH_EXPIRED_EXIT_CODE", "41"))


def load_cookie() -> str:
    env_cookie = os.environ.get("COOKIE", "").strip()
    if env_cookie:
        return env_cookie
    cookie_file = Path(__file__).parent / "cookies.json"
    if cookie_file.exists():
        try:
            data = json.loads(cookie_file.read_text(encoding="utf-8"))
            return str(data.get("cookie", "")).strip()
        except Exception:
            pass
    return ""


def main() -> None:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now}] 开始执行示例 API 接口检查...")

    cookie = load_cookie()
    if not cookie or cookie.upper() == "EXPIRED":
        print("[AUTH_EXPIRED] 接口返回 401 Unauthorized：当前 Cookie 为空或已过期！")
        print("请在手机打开中控面板 -> 点「🔑 凭证/重登」粘贴新 COOKIE 或点击运行重登脚本。")
        sys.exit(AUTH_EXPIRED_EXIT_CODE)

    masked = cookie[:4] + "***" + cookie[-3:] if len(cookie) > 8 else "***"
    print(f"使用凭证 {masked} 请求目标接口 -> HTTP 200 OK")
    print(f"[{now}] 接口数据同步完成：拉取 12 条新记录，状态正常。")


if __name__ == "__main__":
    main()
