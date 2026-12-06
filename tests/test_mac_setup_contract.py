# -*- coding: utf-8 -*-
"""mac_setup.sh 与 LaunchAgent plist 模板契约测试。"""
from __future__ import annotations

import unittest
from pathlib import Path

FACTORY_DIR = Path(__file__).resolve().parent.parent


def render_plist(root: str) -> str:
    tpl = (FACTORY_DIR / "mac/com.autofactory.scheduler.plist.template").read_text(encoding="utf-8")
    return tpl.replace("__ROOT_DIR__", root)


class MacSetupContractTests(unittest.TestCase):
    def test_plist_targets_stable_runner_and_shared_logs(self) -> None:
        plist = render_plist(root="/Users/macuser/auto-factory")
        self.assertIn("/Users/macuser/auto-factory/bin/run-current.sh", plist)
        self.assertIn("/Users/macuser/auto-factory/shared/logs/mac_daemon.out.log", plist)
        self.assertIn("/Users/macuser/auto-factory/shared/logs/mac_daemon.err.log", plist)
        self.assertIn("<key>PYTHONUNBUFFERED</key>", plist)

        mon_tpl = (FACTORY_DIR / "mac/com.autofactory.monitor.plist.template").read_text(encoding="utf-8")
        mon_plist = mon_tpl.replace("__ROOT_DIR__", "/Users/macuser/auto-factory")
        self.assertIn("<string>com.autofactory.monitor</string>", mon_plist)
        self.assertIn("/Users/macuser/auto-factory/bin/run-monitor.sh", mon_plist)
        self.assertIn("/Users/macuser/auto-factory/shared/logs/mac_monitor.out.log", mon_plist)

    def test_shell_scripts_use_pure_lf_and_multi_runtime_probes(self) -> None:
        for rel in ("mac_setup.sh", "mac/run-current.sh", "mac/activate_release.sh", "mac/run-monitor.sh"):
            raw = (FACTORY_DIR / rel).read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{rel} 存在 CRLF 换行符，会导致 macOS bash 报错")
            text = raw.decode("utf-8")
            self.assertIn("/opt/homebrew/bin/python3", text)
            self.assertIn("/Library/Frameworks/Python.framework/Versions/3.13/bin/python3", text)

        act_text = (FACTORY_DIR / "mac/activate_release.sh").read_text(encoding="utf-8")
        self.assertIn("os.replace", act_text)
        self.assertNotIn("mv -Tf", act_text)

        setup_text = (FACTORY_DIR / "mac_setup.sh").read_text(encoding="utf-8")
        self.assertIn("com.autofactory.monitor", setup_text)
        self.assertIn("mac_monitor.py", setup_text)


if __name__ == "__main__":
    unittest.main()
