# -*- coding: utf-8 -*-
"""Windows -> Mac 端到端原子发布 (v1 -> v2 -> rollback) 测试。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from factory_lib.mac_connection import MacConnection
from factory_lib.projects_config import save_projects_config
from factory_lib.release_builder import build_private_release
from mac_deploy import cmd_rollback, deploy
from tests.fixtures.fake_ssh import FakeMacRemote, FakeSSHRunner


class MacDeployE2ETests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.factory = self.root / "factory"
        self.factory.mkdir()
        (self.factory / "scheduler.py").write_text("print('scheduler')\n", encoding="utf-8")
        (self.factory / "mac").mkdir()
        (self.factory / "mac/activate_release.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
        (self.factory / "mac/run-current.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")

        proj_a = self.factory / "projects/a"
        proj_a.mkdir(parents=True)
        (proj_a / "main.py").write_text("print('a')\n", encoding="utf-8")
        (proj_a / "obsolete.py").write_text("# old\n", encoding="utf-8")

        save_projects_config(
            self.factory / "projects.yaml",
            {"tasks": [{"id": "a", "entry": "projects/a/main.py", "utc_time": "02:00"}]},
            factory_dir=self.factory,
        )

        self.conn = MacConnection("192.0.2.10", "macuser", 22, "~/auto-factory", False, ())
        self.remote = FakeMacRemote(self.root)
        self.runner = FakeSSHRunner(remote=self.remote)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_deploy_v1_then_v2_then_rollback(self) -> None:
        v1 = build_private_release(self.factory, self.root / "out_v1", False, (), release_id="rel-v1")
        r1 = deploy(self.conn, v1, self.runner, factory_dir=self.factory)
        self.assertTrue(r1.ok)
        self.assertEqual(self.remote.current_release(), "rel-v1")
        self.assertTrue(self.remote.current_path("projects/a/obsolete.py").exists())

        # 删除旧文件并部署 v2
        (self.factory / "projects/a/obsolete.py").unlink()
        v2 = build_private_release(self.factory, self.root / "out_v2", False, (), release_id="rel-v2")
        r2 = deploy(self.conn, v2, self.runner, factory_dir=self.factory)
        self.assertTrue(r2.ok)
        self.assertEqual(self.remote.current_release(), "rel-v2")
        self.assertFalse(self.remote.current_path("projects/a/obsolete.py").exists())

        # 回滚到 v1，旧文件立刻恢复
        rc_rb = cmd_rollback(self.conn, runner=self.runner)
        self.assertEqual(rc_rb, 0)
        self.assertEqual(self.remote.current_release(), "rel-v1")
        self.assertTrue(self.remote.current_path("projects/a/obsolete.py").exists())


if __name__ == "__main__":
    unittest.main()
