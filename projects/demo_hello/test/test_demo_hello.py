# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJ_DIR = Path(__file__).resolve().parents[1]


class DemoHelloTests(unittest.TestCase):
    def test_demo_daily_and_skip_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, AUTO_FACTORY_SHARED_DIR=tmp, PYTHONIOENCODING="utf-8")
            cmd = [sys.executable, str(PROJ_DIR / "main.py"), "--auto", "--action", "daily", "--no-delay"]
            r1 = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertIn("[AUTO_SUMMARY]", r1.stdout)
            self.assertIn('"success": 3', r1.stdout)

            # 当日二次执行应自动跳过已完成账号
            r2 = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertIn('"skipped": 3', r2.stdout)


if __name__ == "__main__":
    unittest.main()
