# -*- coding: utf-8 -*-
"""scheduler.py 配置校验与当日任务判定单元测试。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from factory_lib.projects_config import save_projects_config


class SchedulerConfigIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.path = self.root / "projects.yaml"
        import scheduler
        self.scheduler = scheduler

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_scheduler_rejects_invalid_config_before_running(self) -> None:
        save_projects_config(
            self.path,
            {"tasks": [{"id": "a", "entry": "../bad.py", "utc_time": "02:00"}]},
            factory_dir=None,
        )
        with self.assertRaisesRegex(ValueError, "projects"):
            self.scheduler.load_scheduler_config(self.path, factory_dir=self.root)

    def test_reenabled_task_already_in_state_is_not_due(self) -> None:
        task = {"id": "a", "enabled": True, "archived": False, "utc_time": "02:00"}
        self.assertFalse(self.scheduler.task_due(task, {"runs": {"a": {"status": "SUCCESS"}}}, "03:00"))
        self.assertTrue(self.scheduler.task_due(task, {"runs": {}}, "02:00"))
        self.assertFalse(self.scheduler.task_due(task, {"runs": {}}, "01:59"))
        self.assertFalse(self.scheduler.task_due({"id": "a", "enabled": True, "archived": True, "utc_time": "02:00"}, {"runs": {}}, "03:00"))
        self.assertFalse(self.scheduler.task_due({"id": "a", "enabled": False, "archived": False, "utc_time": "02:00"}, {"runs": {}}, "03:00"))


if __name__ == "__main__":
    unittest.main()
