# -*- coding: utf-8 -*-
"""Windows 批处理入口 (.bat) 的编码、换行符与实机 cmd 执行验证测试。"""
from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

FACTORY_DIR = Path(__file__).resolve().parent.parent

BAT_FILES = [
    "0_首次配对Mac免密登录.bat",
    "一键启动控制台.bat",
    "一键启动本地调度与中控.bat",
]


def _decode_console_bytes(data: bytes) -> str:
    """兼容 UTF-8 与 Windows 本地代码页解码控制台字节输出。"""
    for enc in ("utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


class BatWrappersTests(unittest.TestCase):
    """验证全部根目录 .bat 启动脚本符合纯 ASCII + CRLF 规范并可在 cmd.exe 正常启动。"""

    def test_all_bat_files_exist_ascii_and_crlf_only(self) -> None:
        actual_bats = sorted(p.name for p in FACTORY_DIR.glob("*.bat"))
        self.assertEqual(actual_bats, sorted(BAT_FILES))

        for name in BAT_FILES:
            path = FACTORY_DIR / name
            raw = path.read_bytes()
            self.assertTrue(raw.isascii(), f"{name} 含有非 ASCII 字节，在中文 Windows cmd 下极易乱码")
            self.assertIn(b"\r\n", raw, f"{name} 缺少 CRLF (\\r\\n) 换行符")
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), f"{name} 存在孤立 LF 换行符")

            text = raw.decode("ascii")
            self.assertIn("chcp 65001 >nul", text, f"{name} 缺少 chcp 65001 代码页切换")
            self.assertIn('cd /d "%~dp0"', text, f"{name} 缺少工作目录切换语句")

    @unittest.skipUnless(os.name == "nt", "仅在 Windows cmd.exe 环境下执行实机启动测试")
    def test_cmd_executes_manage_and_pair_launchers_cleanly(self) -> None:
        # 测试 0_首次配对Mac免密登录.bat --dry-run（若尚未配置 mac_connection.json，验证能优雅提示而非命令语法报错）
        res_pair = subprocess.run(
            ["cmd.exe", "/c", "0_首次配对Mac免密登录.bat", "--dry-run"],
            cwd=str(FACTORY_DIR),
            input=b"\r\n",
            capture_output=True,
            timeout=30,
        )
        stdout_pair = _decode_console_bytes(res_pair.stdout)
        stderr_pair = _decode_console_bytes(res_pair.stderr)
        self.assertNotIn("不是内部或外部命令", stderr_pair)
        if (FACTORY_DIR / "mac_connection.json").is_file():
            self.assertEqual(res_pair.returncode, 0, f"0_首次配对Mac免密登录.bat 执行失败: {stderr_pair}\n{stdout_pair}")
        else:
            self.assertIn("mac_connection.example.json", stdout_pair)

        # 测试 一键启动本地调度与中控.bat --check
        res_local = subprocess.run(
            ["cmd.exe", "/c", "一键启动本地调度与中控.bat", "--check"],
            cwd=str(FACTORY_DIR),
            input=b"\r\n",
            capture_output=True,
            timeout=30,
        )
        stdout_local = _decode_console_bytes(res_local.stdout)
        stderr_local = _decode_console_bytes(res_local.stderr)
        self.assertNotIn("不是内部或外部命令", stderr_local)
        self.assertIn("Auto-Factory 跨平台单机中控与 24h 调度启动台", stdout_local)

        # 测试 一键启动控制台.bat --list
        res_hub = subprocess.run(
            ["cmd.exe", "/c", "一键启动控制台.bat", "--list"],
            cwd=str(FACTORY_DIR),
            input=b"\r\n",
            capture_output=True,
            timeout=30,
        )
        stdout_hub = _decode_console_bytes(res_hub.stdout)
        stderr_hub = _decode_console_bytes(res_hub.stderr)
        self.assertEqual(res_hub.returncode, 0, f"一键启动控制台.bat 执行失败: {stderr_hub}\n{stdout_hub}")
        self.assertNotIn("不是内部或外部命令", stderr_hub)
        self.assertIn("Auto-Factory 统一总控启动台", stdout_hub)


if __name__ == "__main__":
    unittest.main()
