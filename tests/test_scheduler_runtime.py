# -*- coding: utf-8 -*-
"""factory_lib.runtime_resolver 与 scheduler 运行时集成单元测试。"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path


class SchedulerRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.release = self.root / "release"
        self.shared = self.root / "shared"
        self.release.mkdir()
        self.shared.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_python_task_uses_project_venv(self) -> None:
        from factory_lib.runtime_resolver import resolve_task_command

        venv_py = self.release / "projects/a/.venv/bin/python"
        venv_py.parent.mkdir(parents=True, exist_ok=True)
        venv_py.write_text("", encoding="utf-8")

        cmd = resolve_task_command(
            self.release,
            {"id": "a", "type": "python", "entry": "projects/a/main.py"},
            prefer_posix_layout=True,
        )
        self.assertEqual(Path(cmd[0]), venv_py)
        self.assertEqual(cmd[1:], ["main.py", "--auto", "--range", "all"])

    def test_node_task_uses_project_runtime(self) -> None:
        from factory_lib.runtime_resolver import resolve_task_command

        node_bin = self.release / "projects/b/.runtime/bin/node"
        node_bin.parent.mkdir(parents=True, exist_ok=True)
        node_bin.write_text("", encoding="utf-8")

        cmd = resolve_task_command(
            self.release,
            {"id": "b", "type": "node", "entry": "projects/b/index.js", "args": "--once --range 1-10"},
            prefer_posix_layout=True,
        )
        self.assertEqual(Path(cmd[0]), node_bin)
        self.assertEqual(cmd[1:], ["index.js", "--once", "--range", "1-10"])

    def test_active_marker_is_removed_after_exception(self) -> None:
        from factory_lib.runtime_resolver import active_task

        marker = self.shared / "scheduler/active_task.json"
        with self.assertRaises(RuntimeError):
            with active_task(self.shared, "r1", "a"):
                self.assertTrue(marker.exists())
                data = json.loads(marker.read_text(encoding="utf-8"))
                self.assertEqual(data["pid"], os.getpid())
                self.assertEqual(data["release_id"], "r1")
                self.assertEqual(data["task_id"], "a")
                raise RuntimeError("boom")
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
