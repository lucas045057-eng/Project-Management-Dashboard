# -*- coding: utf-8 -*-
"""manage_projects.py CLI 单元测试。"""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from factory_lib.projects_config import load_projects_config, save_projects_config


class ManageProjectsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.path = self.root / "projects.yaml"
        save_projects_config(
            self.path,
            {
                "tasks": [
                    {
                        "id": "a",
                        "name": "项目A",
                        "type": "python",
                        "entry": "projects/a/main.py",
                        "utc_time": "02:00",
                    }
                ]
            },
            factory_dir=self.root,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_pause_resume_and_remove_are_atomic(self) -> None:
        from manage_projects import main

        self.assertEqual(main(["--config", str(self.path), "pause", "a"]), 0)
        self.assertFalse(load_projects_config(self.path)["tasks"][0]["enabled"])
        self.assertEqual(main(["--config", str(self.path), "resume", "a"]), 0)
        self.assertTrue(load_projects_config(self.path)["tasks"][0]["enabled"])
        self.assertEqual(main(["--config", str(self.path), "remove", "a", "--yes"]), 0)
        cfg = load_projects_config(self.path)
        self.assertTrue(cfg["tasks"][0]["archived"])
        self.assertFalse(cfg["tasks"][0]["enabled"])

    def test_invalid_add_does_not_change_file(self) -> None:
        from manage_projects import main

        before = self.path.read_bytes()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(
                [
                    "--config",
                    str(self.path),
                    "add",
                    "--id",
                    "bad",
                    "--type",
                    "python",
                    "--entry",
                    "../bad.py",
                    "--utc-time",
                    "02:00",
                ]
            )
        self.assertEqual(rc, 2)
        self.assertEqual(self.path.read_bytes(), before)

    def test_missing_id_and_status_and_run_now(self) -> None:
        from manage_projects import main

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--config", str(self.path), "pause", "no_such_id"])
        self.assertEqual(rc, 2)
        self.assertIn("未找到", buf.getvalue())

        status_buf = io.StringIO()
        with redirect_stdout(status_buf):
            rc_st = main(["--config", str(self.path), "status"])
        self.assertEqual(rc_st, 0)
        self.assertIn("UTC", status_buf.getvalue())
        self.assertIn("10:00", status_buf.getvalue())

        with patch("manage_projects.subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            rc_rn = main(["--config", str(self.path), "run-now", "a"])
            self.assertEqual(rc_rn, 0)
            called_cmd = mock_run.call_args[0][0]
            self.assertEqual(called_cmd[0], sys.executable)
            self.assertEqual(called_cmd[-2:], ["--run-now", "a"])
            self.assertFalse(mock_run.call_args.kwargs.get("shell", False))


if __name__ == "__main__":
    unittest.main()
