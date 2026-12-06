# -*- coding: utf-8 -*-
"""手动触发 Mac 任务、调度器实时日志与防撞车锁单元测试。"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

FACTORY_DIR = Path(__file__).resolve().parent.parent
if str(FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR))


def _load_module(name: str, path: Path):
    """按文件路径加载带中文/数字前缀的入口模块。"""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ManualRemoteRunTests(unittest.TestCase):
    """覆盖 scheduler 实时日志/RUNNING 看板/锁检测、5_查看Mac状态 命令构造与 7_手动启动Mac项目 工具函数。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.factory = self.root / "factory"
        self.shared = self.root / "shared"
        self.logs = self.shared / "logs"
        self.proj_dir = self.factory / "projects" / "demo_stub"
        self.proj_dir.mkdir(parents=True, exist_ok=True)
        self.logs.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_execute_task_writes_realtime_log_and_extracts_summary(self) -> None:
        import scheduler

        stub = self.proj_dir / "main.py"
        stub.write_text(
            "import json\n"
            "print('实时日志输出测试行 1')\n"
            "print('[AUTO_SUMMARY] ' + json.dumps({'total': 5, 'success': 4, 'skipped': 1, 'failed': 0}))\n",
            encoding="utf-8",
        )
        task = {
            "id": "demo_stub",
            "name": "桩测试任务",
            "type": "python",
            "entry": "projects/demo_stub/main.py",
            "args": "--action daily",
            "timeout_minutes": 1,
            "retry": 0,
        }

        with (
            mock.patch.object(scheduler, "FACTORY_DIR", self.factory),
            mock.patch.object(scheduler, "SHARED_DIR", self.shared),
            mock.patch.object(scheduler, "LOGS_DIR", self.logs),
            mock.patch.object(scheduler, "STATE_FILE", self.shared / "scheduler" / "scheduler_daily_state.json"),
        ):
            cfg = {"tasks": [task], "daily_report_utc": "12:00", "webhook_url": ""}
            state = scheduler.load_daily_state()
            scheduler._mark_task_running(cfg, state, task, trigger="manual")
            res1 = scheduler.execute_task(task)
            scheduler._finalize_task_run(cfg, state, "demo_stub", res1)
            scheduler._mark_task_running(cfg, state, task, trigger="manual")
            res2 = scheduler.execute_task(task)
            scheduler._finalize_task_run(cfg, state, "demo_stub", res2)

        self.assertEqual(res2["status"], "SUCCESS")
        self.assertEqual(res2["summary"]["success"], 4)
        self.assertEqual(state["runs"]["demo_stub"]["launch_count"], 2)
        self.assertEqual(len(state["runs"]["demo_stub"]["launch_history"]), 2)
        expected_log = self.logs / "projects" / "demo_stub" / f"{scheduler.utc_today()}.log"
        self.assertEqual(Path(res2["log_file"]), expected_log)
        self.assertTrue(expected_log.exists())
        log_text = expected_log.read_text(encoding="utf-8")
        self.assertIn("实时日志输出测试行 1", log_text)
        self.assertIn("[AUTO_SUMMARY]", log_text)

    def test_report_renders_running_status(self) -> None:
        import scheduler

        cfg = {
            "tasks": [
                {
                    "id": "demo_stub",
                    "name": "桩测试任务",
                    "type": "python",
                    "utc_time": "01:00",
                    "enabled": True,
                    "archived": False,
                }
            ],
            "daily_report_utc": "12:00",
            "webhook_url": "",
        }
        state = {
            "utc_date": "2026-11-19",
            "runs": {
                "demo_stub": {
                    "id": "demo_stub",
                    "name": "桩测试任务",
                    "status": "RUNNING",
                    "utc_time": "14:30:00 UTC",
                    "summary": {},
                }
            },
            "report_sent": False,
        }

        with mock.patch.object(scheduler, "LOGS_DIR", self.logs):
            report_path = scheduler.generate_daily_markdown_report(cfg, state)

        content = report_path.read_text(encoding="utf-8")
        self.assertIn("🏃 运行中 (14:30:00 UTC)", content)

    def test_check_active_task_lock_distinguishes_live_and_stale_pids(self) -> None:
        import scheduler

        sched_dir = self.shared / "scheduler"
        sched_dir.mkdir(parents=True, exist_ok=True)
        marker = sched_dir / "active_task.json"

        # 当前进程 PID 一定存活
        marker.write_text(json.dumps({"pid": os.getpid(), "task_id": "demo_stub", "release_id": "rel-1"}), encoding="utf-8")
        live = scheduler.check_active_task_lock(self.shared)
        self.assertIsNotNone(live)
        assert live is not None
        self.assertEqual(live["task_id"], "demo_stub")

        # 不存在的超大 PID 应视作残留锁返回 None
        marker.write_text(json.dumps({"pid": 99999999, "task_id": "stale_task", "release_id": "rel-0"}), encoding="utf-8")
        self.assertIsNone(scheduler.check_active_task_lock(self.shared))

    def test_build_remote_run_command_validates_id_and_contains_safeguards(self) -> None:
        status_mod = _load_module("test_mod_5", FACTORY_DIR / "5_查看Mac状态.py")

        for bad_id in ("", "a;rm -rf /", "a && whoami", "../evil", "bad id"):
            with self.assertRaises(ValueError):
                status_mod.build_remote_run_command("~/auto-factory", bad_id, background=True)

        cmd = status_mod.build_remote_run_command("~/auto-factory", "vibe_testnet", background=True)
        self.assertIn("$HOME/${ROOT#??}", cmd)
        self.assertIn("nohup", cmd)
        self.assertIn("active_task.json", cmd)
        self.assertIn("active_tasks", cmd)
        self.assertIn("5;", cmd)
        self.assertIn("AUTO_FACTORY_SHARED_DIR", cmd)
        self.assertIn("--run-now", cmd)
        self.assertIn("vibe_testnet", cmd)

        cmd_ovr = status_mod.build_remote_run_command(
            "~/auto-factory", "DOW", background=True, override_args="--auto --action onetime --range 1-20 --workers 3"
        )
        self.assertIn("--override-args", cmd_ovr)
        self.assertIn("--action onetime", cmd_ovr)
        self.assertIn("--workers 3", cmd_ovr)
        for bad_args in ("--action daily; rm -rf /", "--workers $(whoami)", "--action daily && id"):
            with self.assertRaises(ValueError):
                status_mod.build_remote_run_command("~/auto-factory", "DOW", background=True, override_args=bad_args)

    def test_multi_active_tasks_up_to_five_and_independent_cleanup(self) -> None:
        from factory_lib.runtime_resolver import MAX_CONCURRENT_TASKS, active_task, list_active_tasks

        self.assertEqual(MAX_CONCURRENT_TASKS, 5)
        with active_task(self.shared, "r1", "proj_1"):
            with active_task(self.shared, "r1", "proj_2"):
                live = list_active_tasks(self.shared)
                ids = {item["task_id"] for item in live}
                self.assertEqual(ids, {"proj_1", "proj_2"})
            # 退出 proj_2 后 proj_1 仍存活，且旧版兼容锁 active_task.json 指向 proj_1
            live_after = list_active_tasks(self.shared)
            self.assertEqual({item["task_id"] for item in live_after}, {"proj_1"})
            self.assertTrue((self.shared / "scheduler" / "active_task.json").is_file())
        # 全部退出后所有锁均清理
        self.assertEqual(list_active_tasks(self.shared), [])
        self.assertFalse((self.shared / "scheduler" / "active_task.json").exists())

    def test_manual_launcher_helpers_and_list_cli(self) -> None:
        manual_mod = _load_module("test_mod_7", FACTORY_DIR / "7_手动启动Mac项目.py")
        from factory_lib.projects_config import save_projects_config

        self.assertTrue(manual_mod.configs_in_sync("a: 1\r\nb: 2\r\n", "a: 1\nb: 2\n"))
        self.assertFalse(manual_mod.configs_in_sync("a: 1\n", "a: 2\n"))

        tasks = [
            {"id": "alpha", "name": "Alpha", "utc_time": "01:00"},
            {"id": "beta", "name": "Beta", "utc_time": "02:00"},
        ]
        self.assertEqual(manual_mod.resolve_task_selection(tasks, "1")["id"], "alpha")
        self.assertEqual(manual_mod.resolve_task_selection(tasks, "beta")["id"], "beta")
        self.assertIsNone(manual_mod.resolve_task_selection(tasks, "99"))
        self.assertIsNone(manual_mod.resolve_task_selection(tasks, ""))

        yaml_path = self.factory / "projects.yaml"
        (self.proj_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
        save_projects_config(
            yaml_path,
            {
                "timezone": "UTC",
                "daily_report_utc": "12:00",
                "webhook_url": "",
                "tasks": [
                    {
                        "id": "demo_stub",
                        "name": "桩测试任务",
                        "enabled": True,
                        "archived": False,
                        "type": "python",
                        "entry": "projects/demo_stub/main.py",
                        "args": "--action daily",
                        "utc_time": "01:00",
                        "timeout_minutes": 360,
                        "retry": 1,
                    }
                ],
            },
            factory_dir=self.factory,
        )

        buf = io.StringIO()
        with mock.patch.object(manual_mod, "PROJECTS_YAML", yaml_path), contextlib.redirect_stdout(buf):
            rc = manual_mod.main(["--list"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("demo_stub", out)
        self.assertIn("--action daily", out)

    def test_resolve_ssl_cert_file_prefers_env_or_certifi(self) -> None:
        import scheduler

        fake_pem = self.root / "custom_ca.pem"
        fake_pem.write_text("DUMMY PEM\n", encoding="utf-8")

        with mock.patch.dict(os.environ, {"SSL_CERT_FILE": str(fake_pem)}):
            resolved = scheduler._resolve_ssl_cert_file()
        self.assertEqual(resolved, str(fake_pem))

        with mock.patch.dict(os.environ, {"SSL_CERT_FILE": str(self.root / "missing.pem")}):
            resolved_fallback = scheduler._resolve_ssl_cert_file()
        try:
            import certifi
            has_certifi = Path(certifi.where()).is_file()
        except Exception:
            has_certifi = False
        if has_certifi:
            self.assertTrue(Path(resolved_fallback).is_file())


if __name__ == "__main__":
    unittest.main()
