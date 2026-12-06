# -*- coding: utf-8 -*-
"""projects_config 配置加载、校验与原子持久化单元测试。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from factory_lib.projects_config import (
    add_task,
    archive_task,
    get_task,
    load_projects_config,
    remove_task,
    save_projects_config,
    set_task_enabled,
    update_task_time,
    utc_to_shanghai_hm,
    validate_projects_config,
)


def _write_yaml_text(directory: Path, content: str) -> Path:
    path = directory / "projects.yaml"
    path.write_text(content, encoding="utf-8")
    return path


class ProjectsConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.temp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_load_normalizes_defaults(self) -> None:
        path = _write_yaml_text(
            self.temp_dir,
            "tasks:\n"
            "  - id: a\n"
            "    entry: projects/a/main.py\n"
            "    utc_time: '02:00'\n",
        )
        cfg = load_projects_config(path)
        self.assertEqual(cfg["timezone"], "UTC")
        self.assertEqual(cfg["daily_report_utc"], "12:00")
        self.assertEqual(cfg["webhook_url"], "")
        self.assertEqual(len(cfg["tasks"]), 1)
        t = cfg["tasks"][0]
        self.assertTrue(t["enabled"])
        self.assertFalse(t["archived"])
        self.assertEqual(t["type"], "python")
        self.assertEqual(t["args"], "--auto --range all")
        self.assertEqual(t["timeout_minutes"], 60)
        self.assertEqual(t["retry"], 1)

    def test_validation_rejects_duplicate_ids_invalid_time_and_escaping_entry(self) -> None:
        cfg = {
            "tasks": [
                {"id": "a", "entry": "projects/a/main.py", "utc_time": "25:00"},
                {"id": "a", "entry": "../outside.py", "utc_time": "02:00"},
                {"id": "b", "type": "ruby", "entry": "/abs/path.rb", "utc_time": "02:00", "timeout_minutes": 0, "retry": -1},
            ]
        }
        errors = validate_projects_config(cfg, self.temp_dir)
        self.assertTrue(any("重复" in e for e in errors), errors)
        self.assertTrue(any("HH:MM" in e for e in errors), errors)
        self.assertTrue(any("projects" in e for e in errors), errors)
        self.assertTrue(any("type" in e for e in errors), errors)
        self.assertTrue(any("timeout_minutes" in e for e in errors), errors)
        self.assertTrue(any("retry" in e for e in errors), errors)

    def test_failed_replace_preserves_previous_yaml(self) -> None:
        path = self.temp_dir / "projects.yaml"
        path.write_text("tasks: []\n", encoding="utf-8")
        with patch.object(os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                save_projects_config(
                    path,
                    {"tasks": [{"id": "a", "entry": "projects/a/main.py", "utc_time": "02:00"}]},
                )
        self.assertEqual(path.read_text(encoding="utf-8"), "tasks: []\n")
        leftover_tmps = list(self.temp_dir.glob("*.tmp"))
        self.assertEqual(leftover_tmps, [])

    def test_mutation_helpers_and_shanghai_conversion(self) -> None:
        cfg: dict = {"timezone": "UTC", "daily_report_utc": "12:00", "webhook_url": "", "tasks": []}
        add_task(cfg, {"id": "demo", "entry": "projects/demo/main.py", "utc_time": "18:30"})
        with self.assertRaises(ValueError):
            add_task(cfg, {"id": "demo", "entry": "projects/demo/main.py", "utc_time": "18:30"})

        self.assertIsNotNone(get_task(cfg, "demo"))
        self.assertIsNone(get_task(cfg, "missing"))

        archive_task(cfg, "demo")
        self.assertFalse(cfg["tasks"][0]["enabled"])
        self.assertTrue(cfg["tasks"][0]["archived"])

        set_task_enabled(cfg, "demo", True)
        self.assertTrue(cfg["tasks"][0]["enabled"])
        self.assertFalse(cfg["tasks"][0]["archived"])

        update_task_time(cfg, "demo", "01:15")
        self.assertEqual(cfg["tasks"][0]["utc_time"], "01:15")
        self.assertEqual(utc_to_shanghai_hm("01:15"), "09:15")
        self.assertEqual(utc_to_shanghai_hm("18:30"), "02:30 (次日)")

        remove_task(cfg, "demo")
        self.assertEqual(cfg["tasks"], [])

        with self.assertRaises(ValueError):
            set_task_enabled(cfg, "nonexistent", False)


if __name__ == "__main__":
    unittest.main()
