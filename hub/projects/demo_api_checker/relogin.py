"""演示重登脚本：模拟生成登录二维码并自动写入新凭证 cookies.json。"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

DEMO_QR_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="220" height="220" viewBox="0 0 220 220">
  <rect width="220" height="220" fill="#ffffff"/>
  <rect x="20" y="20" width="54" height="54" fill="#111827"/>
  <rect x="30" y="30" width="34" height="34" fill="#ffffff"/>
  <rect x="38" y="38" width="18" height="18" fill="#111827"/>
  <rect x="146" y="20" width="54" height="54" fill="#111827"/>
  <rect x="156" y="30" width="34" height="34" fill="#ffffff"/>
  <rect x="164" y="38" width="18" height="18" fill="#111827"/>
  <rect x="20" y="146" width="54" height="54" fill="#111827"/>
  <rect x="30" y="156" width="34" height="34" fill="#ffffff"/>
  <rect x="38" y="164" width="18" height="18" fill="#111827"/>
  <rect x="92" y="92" width="36" height="36" fill="#2563eb"/>
  <text x="110" y="208" font-size="12" text-anchor="middle" fill="#334155">DEMO LOGIN QR</text>
</svg>
"""


def main() -> None:
    workdir = Path(__file__).parent
    qr_path = workdir / "login_qr.svg"
    qr_path.write_text(DEMO_QR_SVG, encoding="utf-8")
    print("已生成登录二维码：login_qr.svg（手机面板已可直接显示）")
    time.sleep(1)

    new_cookie = f"session_ok_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    cookie_file = workdir / "cookies.json"
    cookie_file.write_text(
        json.dumps({"cookie": new_cookie, "updated_at": datetime.now().isoformat()}, indent=2),
        encoding="utf-8",
    )
    print(f"模拟扫码登录成功！已将最新凭证写入 {cookie_file.name}。")


if __name__ == "__main__":
    main()
