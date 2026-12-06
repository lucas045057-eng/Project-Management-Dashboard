# -*- coding: utf-8 -*-
"""Foundation 与项目管理流程冒烟测试。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from factory_lib.projects_config import get_task, load_projects_config, save_projects_config
from manage_projects import main as manage_main


class FoundationSmokeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.path = self.root / "projects.yaml"
        save_projects_config(self.path, {"tasks": []}, factory_dir=self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_add_pause_resume_archive_round_trip(self) -> None:
        self.assertEqual(
            manage_main(
                [
                    "--config",
                    str(self.path),
                    "add",
                    "--id",
                    "demo",
                    "--type",
                    "python",
                    "--entry",
                    "projects/demo/main.py",
                    "--utc-time",
                    "01:30",
                ]
            ),
            0,
        )
        self.assertEqual(manage_main(["--config", str(self.path), "pause", "demo"]), 0)
        self.assertFalse(get_task(load_projects_config(self.path), "demo")["enabled"])
        self.assertEqual(manage_main(["--config", str(self.path), "resume", "demo"]), 0)
        self.assertTrue(get_task(load_projects_config(self.path), "demo")["enabled"])
        self.assertEqual(manage_main(["--config", str(self.path), "remove", "demo", "--yes"]), 0)
        task = get_task(load_projects_config(self.path), "demo")
        self.assertIsNotNone(task)
        assert task is not None
        self.assertTrue(task["archived"])
        self.assertFalse(task["enabled"])


if __name__ == "__main__":
    unittest.main()
