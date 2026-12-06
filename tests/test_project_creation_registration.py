# -*- coding: utf-8 -*-
"""1_新建项目.py 事务化创建与配置注册单元测试。"""
from __future__ import annotations

import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from factory_lib.projects_config import get_task, load_projects_config


class ProjectCreationRegistrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config = self.root / "projects.yaml"
        self.config.write_text("timezone: 'UTC'\ndaily_report_utc: '12:00'\nwebhook_url: ''\ntasks: []\n", encoding="utf-8")
        self.module = importlib.import_module("1_新建项目")

        self._patches = [
            patch.object(self.module, "FACTORY_DIR", self.root),
            patch.object(self.module, "PROJECTS_DIR", self.root / "projects"),
            patch.object(self.module, "PROJECTS_YAML", self.config),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def test_create_project_registers_valid_task_after_files_exist(self) -> None:
        target = self.module.create_project("demo", "py", "03:15", True)
        task = get_task(load_projects_config(self.config), "demo")
        self.assertTrue((target / "main.py").exists())
        self.assertIsNotNone(task)
        assert task is not None
        self.assertEqual(task["entry"], "projects/demo/main.py")
        self.assertEqual(task["utc_time"], "03:15")
        self.assertEqual(task["archived"], False)

    def test_copy_failure_does_not_register_task(self) -> None:
        with patch.object(self.module.shutil, "copytree", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.module.create_project("broken", "py", register_yaml=True)
        self.assertIsNone(get_task(load_projects_config(self.config), "broken"))
        self.assertFalse((self.root / "projects" / "broken").exists())

    def test_invalid_utc_time_rolls_back_created_directory_and_skips_yaml(self) -> None:
        with self.assertRaises(ValueError):
            self.module.create_project("bad_time", "py", "25:00", True)
        self.assertIsNone(get_task(load_projects_config(self.config), "bad_time"))
        self.assertFalse((self.root / "projects" / "bad_time").exists())


if __name__ == "__main__":
    unittest.main()
