# -*- coding: utf-8 -*-
"""mac_deploy 编排与 FakeRemote 激活/回滚/清理边界单元测试。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from factory_lib.mac_connection import MacConnection
from factory_lib.projects_config import save_projects_config
from factory_lib.release_builder import build_private_release
from mac_deploy import deploy
from tests.fixtures.fake_ssh import BUSY_EXIT_CODE, FakeMacRemote, FakeSSHRunner


class RemoteActivationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.remote = FakeMacRemote(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_interrupted_incoming_does_not_change_current(self) -> None:
        self.remote.seed_current("old")
        self.remote.seed_incoming("new", complete=False)
        result = self.remote.activate("new")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.remote.current_target(), "releases/old")

    def test_failed_health_check_restores_previous(self) -> None:
        self.remote.seed_current("old")
        result = self.remote.install_valid_release("new", health_rc=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.remote.current_target(), "releases/old")

    def test_activation_refuses_to_switch_while_marker_is_live(self) -> None:
        self.remote.seed_current("old")
        self.remote.write_active_release("old", pid=os.getpid())
        result = self.remote.activate("new", wait_seconds=0)
        self.assertEqual(result.returncode, BUSY_EXIT_CODE)
        self.assertEqual(self.remote.current_target(), "releases/old")

    def test_cleanup_keeps_current_previous_and_active_release(self) -> None:
        self.remote.seed_releases(["r1", "r2", "r3", "r4", "r5"])
        self.remote.point("current", "r5")
        self.remote.point("previous", "r4")
        self.remote.write_active_release("r3", pid=os.getpid())
        self.remote.cleanup(keep=3)
        self.assertTrue({"r3", "r4", "r5"}.issubset(self.remote.release_names()))
        self.assertFalse(self.remote.outside_sentinel_deleted)


class MacDeployOrchestratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.factory = self.root / "factory"
        self.factory.mkdir()
        (self.factory / "scheduler.py").write_text("print('ok')\n", encoding="utf-8")
        (self.factory / "mac").mkdir()
        (self.factory / "mac/activate_release.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
        (self.factory / "mac/run-current.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
        (self.factory / "projects").mkdir()
        save_projects_config(self.factory / "projects.yaml", {"tasks": []}, factory_dir=self.factory)
        self.built = build_private_release(self.factory, self.root / "out", False, (), release_id="rel-test-1")
        self.conn = MacConnection("192.0.2.10", "macuser", 22, "~/auto-factory", False, ())

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_deploy_uploads_incoming_before_remote_install(self) -> None:
        runner = FakeSSHRunner()
        result = deploy(self.conn, self.built, runner, factory_dir=self.factory)
        self.assertTrue(result.ok)
        self.assertEqual(result.release_id, self.built.release_id)
        self.assertLess(runner.index_of("upload"), runner.index_of("activate install"))

    def test_upload_failure_never_calls_activate(self) -> None:
        runner = FakeSSHRunner(fail_step="upload")
        result = deploy(self.conn, self.built, runner, factory_dir=self.factory)
        self.assertFalse(result.ok)
        self.assertFalse(runner.was_called("activate install"))


if __name__ == "__main__":
    unittest.main()
