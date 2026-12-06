# -*- coding: utf-8 -*-
"""Windows 主控面板、Mac 只读监控页及时间轴/远程控制扩展接口单元测试。"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

FACTORY_DIR = Path(__file__).resolve().parent.parent
if str(FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR))

from factory_lib.mac_connection import MacConnection  # noqa: E402
from factory_lib.mac_control import (  # noqa: E402
    fetch_mac_log_tail,
    fetch_mac_overview,
    stop_active_mac_task,
    validate_log_filename,
)
from factory_lib.projects_config import (  # noqa: E402
    load_projects_config,
    save_projects_config,
    shanghai_to_utc_hm,
    suggest_next_utc_slot,
    update_task,
)
from mac_monitor import make_monitor_server  # noqa: E402
from panel_server import make_panel_server  # noqa: E402


def _http_call(url: str, method: str = "GET", payload: Optional[dict[str, Any]] = None) -> tuple[int, str]:
    """发起标准库 HTTP 请求并返回 (status_code, body_text)。"""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode("utf-8")


class ProjectsScheduleHelpersTests(unittest.TestCase):
    """验证北京时间换算、update_task 与 24h 错峰时间建议算法。"""

    def test_shanghai_to_utc_and_update_task(self) -> None:
        self.assertEqual(shanghai_to_utc_hm("09:00"), "01:00")
        self.assertEqual(shanghai_to_utc_hm("02:30"), "18:30")
        with self.assertRaises(ValueError):
            shanghai_to_utc_hm("25:00")

        cfg = {
            "tasks": [
                {
                    "id": "demo",
                    "name": "Demo",
                    "enabled": False,
                    "archived": True,
                    "type": "python",
                    "entry": "projects/demo/main.py",
                    "args": "--action daily",
                    "utc_time": "01:00",
                    "timeout_minutes": 60,
                    "retry": 1,
                }
            ]
        }
        updated = update_task(cfg, "demo", {"name": "新名称", "utc_time": "03:30", "enabled": True, "timeout_minutes": 180})
        self.assertEqual(updated["name"], "新名称")
        self.assertEqual(updated["utc_time"], "03:30")
        self.assertTrue(updated["enabled"])
        self.assertFalse(updated["archived"])
        self.assertEqual(updated["timeout_minutes"], 180)

    def test_suggest_next_utc_slot_avoids_busy_windows(self) -> None:
        self.assertEqual(suggest_next_utc_slot([], duration_minutes=60), "00:15")
        tasks = [
            {"id": "a", "enabled": True, "archived": False, "utc_time": "00:15", "timeout_minutes": 90},
            {"id": "b", "enabled": False, "archived": False, "utc_time": "01:45", "timeout_minutes": 60},
        ]
        # 任务 a 占用 00:15~01:45，任务 b 已暂停不占用，故首个空闲 60m 窗口应推荐 01:45
        self.assertEqual(suggest_next_utc_slot(tasks, duration_minutes=60), "01:45")


class PanelAndMonitorServerTests(unittest.TestCase):
    """在随机空闲端口实测 Windows 管理面板与 Mac 只读监控页全部路由。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_windows_panel_crud_and_validation(self) -> None:
        factory = self.root / "win_factory"
        (factory / "projects/demo").mkdir(parents=True)
        (factory / "projects/demo/main.py").write_text("print('ok')\n", encoding="utf-8")
        (factory / "projects/unreg").mkdir(parents=True)
        (factory / "projects/unreg/index.js").write_text("console.log('hi');\n", encoding="utf-8")
        (factory / "web").mkdir(parents=True)
        (factory / "web/panel.html").write_text((FACTORY_DIR / "web/panel.html").read_text(encoding="utf-8"), encoding="utf-8")
        yaml_path = factory / "projects.yaml"
        save_projects_config(yaml_path, {"timezone": "UTC", "daily_report_utc": "12:00", "webhook_url": "", "tasks": []}, factory_dir=factory)

        srv = make_panel_server("127.0.0.1", 0, factory_dir=factory)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{srv.server_port}"
        try:
            code, html = _http_call(f"{base}/")
            self.assertEqual(code, 200)
            self.assertIn("Auto-Factory 总控管理面板", html)

            code, body = _http_call(f"{base}/api/config")
            self.assertEqual(code, 200)
            cfg_resp = json.loads(body)
            self.assertEqual(cfg_resp["suggested_utc_time"], "00:15")
            self.assertEqual([u["id"] for u in cfg_resp["unregistered_dirs"]], ["demo", "unreg"])

            # 新增项目（走北京时间自动换算 09:30 -> 01:30 UTC）
            code, body = _http_call(
                f"{base}/api/tasks",
                method="POST",
                payload={
                    "id": "demo",
                    "name": "示例任务",
                    "type": "python",
                    "entry": "projects/demo/main.py",
                    "args": "--action daily",
                    "shanghai_time": "09:30",
                    "timeout_minutes": 120,
                    "retry": 1,
                },
            )
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["task"]["utc_time"], "01:30")

            # 非法时间或目录逃逸应返回 400 且保留原有配置
            code, err_body = _http_call(
                f"{base}/api/tasks/demo",
                method="PUT",
                payload={"entry": "../evil.py", "utc_time": "99:99"},
            )
            self.assertEqual(code, 400)
            self.assertIn("error", json.loads(err_body))
            self.assertEqual(load_projects_config(yaml_path)["tasks"][0]["utc_time"], "01:30")

            # 合法编辑
            code, body = _http_call(
                f"{base}/api/tasks/demo",
                method="PUT",
                payload={"name": "改名后", "utc_time": "04:00", "timeout_minutes": 180},
            )
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["task"]["name"], "改名后")

            # 切换开关、归档与全局设置
            code, body = _http_call(f"{base}/api/tasks/demo/toggle", method="POST", payload={"enabled": False})
            self.assertEqual(code, 200)
            self.assertFalse(json.loads(body)["config"]["tasks"][0]["enabled"])

            code, body = _http_call(f"{base}/api/tasks/demo/archive", method="POST")
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(body)["config"]["tasks"][0]["archived"])

            code, body = _http_call(
                f"{base}/api/settings",
                method="PUT",
                payload={"daily_report_utc": "14:00", "webhook_url": "https://example.com/hook"},
            )
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["config"]["daily_report_utc"], "14:00")

            # 删除（不删除硬盘源码）
            code, body = _http_call(f"{base}/api/tasks/demo", method="DELETE")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["config"]["tasks"], [])
            self.assertTrue((factory / "projects/demo/main.py").exists())
        finally:
            srv.shutdown()
            srv.server_close()

    def test_mac_readonly_monitor_enforces_get_and_blocks_traversal(self) -> None:
        mac_root = self.root / "mac_root"
        (mac_root / "bin/web").mkdir(parents=True)
        (mac_root / "bin/web/monitor.html").write_text((FACTORY_DIR / "web/monitor.html").read_text(encoding="utf-8"), encoding="utf-8")
        (mac_root / "releases/rel-1/projects/vibe").mkdir(parents=True)
        (mac_root / "releases/rel-1/projects/vibe/main.py").write_text("print('hi')\n", encoding="utf-8")
        (mac_root / "releases/rel-1/projects.yaml").write_text(
            'timezone: "UTC"\ndaily_report_utc: "12:00"\nwebhook_url: "https://secret.hook/token"\ntasks:\n'
            '  - id: "vibe"\n    name: "VIBE"\n    enabled: true\n    archived: false\n'
            '    type: "python"\n    entry: "projects/vibe/main.py"\n    args: "--action daily"\n'
            '    utc_time: "01:00"\n    timeout_minutes: 360\n    retry: 1\n',
            encoding="utf-8",
        )
        # 在 Windows 上直接用目录模拟 current
        (mac_root / "current").mkdir(parents=True)
        (mac_root / "current/projects.yaml").write_text((mac_root / "releases/rel-1/projects.yaml").read_text(encoding="utf-8"), encoding="utf-8")
        (mac_root / "shared/logs/projects/vibe").mkdir(parents=True)
        (mac_root / "shared/scheduler").mkdir(parents=True)
        (mac_root / "shared/projects/vibe/config").mkdir(parents=True)
        (mac_root / "shared/projects/vibe/data").mkdir(parents=True)
        (mac_root / "shared/projects/vibe/config/钱包私钥.txt").write_text("SECRET_KEY_DO_NOT_LEAK\n", encoding="utf-8")
        (mac_root / "shared/projects/vibe/data/daily_tasks_2026-11-19.csv").write_text(
            "号,地址,状态,发币,买入,卖出,清仓,备注\n"
            "1,0xaaaa1111aaaa1111aaaa1111aaaa1111aaaa1111,已完成,1,3,1,0,ok\n"
            "2,0xbbbb2222bbbb2222bbbb2222bbbb2222bbbb2222,失败,0,0,0,0,PRIVATE_ERR\n",
            encoding="utf-8-sig",
        )
        (mac_root / "shared/logs/task_vibe_2026-11-19.log").write_text("line1\nline2\nline3\n", encoding="utf-8")
        (mac_root / "shared/logs/projects/vibe/2026-11-19.log").write_text(
            "===== 启动任务 vibe =====\n普通输出行 OK\n❌ A002 : 动作 buy 异常: timeout\n正常收尾\n",
            encoding="utf-8",
        )

        srv = make_monitor_server("127.0.0.1", 0, root_dir=mac_root)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{srv.server_port}"
        try:
            code, html = _http_call(f"{base}/")
            self.assertEqual(code, 200)
            self.assertIn("Auto-Factory Mac 监控页", html)

            code, body = _http_call(f"{base}/api/overview?date=2026-11-19")
            self.assertEqual(code, 200)
            self.assertNotIn("0xaaaa", body.lower())
            self.assertNotIn("SECRET_KEY_DO_NOT_LEAK", body)
            ov = json.loads(body)
            self.assertTrue(ov["readonly"])
            self.assertNotIn("webhook_url", ov["config"])
            self.assertEqual(ov["config"]["tasks"][0]["id"], "vibe")
            self.assertIn("task_vibe_2026-11-19.log", ov["log_files"])
            self.assertTrue(any(e["rel_path"] == "projects/vibe/2026-11-19.log" for e in ov["project_logs"]["vibe"]))
            self.assertEqual(ov["daily_report"]["summary"]["accounts_total"], 2)
            self.assertEqual(ov["daily_report"]["summary"]["accounts_success"], 1)
            self.assertEqual(ov["daily_report"]["summary"]["overall_success_rate"], 50.0)
            self.assertEqual(ov["daily_report"]["projects"][0]["launch_count"], 1)

            code, body = _http_call(f"{base}/api/logs/tail?file=task_vibe_2026-11-19.log&lines=2")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["content"], "line2\nline3")

            code, body = _http_call(f"{base}/api/logs/tail?path=projects/vibe/2026-11-19.log&level=errors")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["content"], "❌ A002 : 动作 buy 异常: timeout")

            code, body = _http_call(f"{base}/api/logs/tail?path=projects/vibe/2026-11-19.log&q={urllib.parse.quote('普通输出')}")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["content"], "普通输出行 OK")

            # 越权与写入拒绝验证
            for bad in ("../projects/vibe/config/钱包私钥.txt", "projects/vibe/../../config/钱包私钥.txt", "a/b.log", "secret.txt"):
                code, _ = _http_call(f"{base}/api/logs/tail?path={urllib.parse.quote(bad)}")
                self.assertEqual(code, 400)

            for method in ("POST", "PUT", "DELETE", "PATCH"):
                code, _ = _http_call(f"{base}/api/overview", method=method, payload={"x": 1})
                self.assertEqual(code, 405)
        finally:
            srv.shutdown()
            srv.server_close()


class MacControlTests(unittest.TestCase):
    """离线 mock 测试 mac_control.py 的参数构造、日志校验与停机返回解析。"""

    def setUp(self) -> None:
        self.conn = MacConnection(host="192.0.2.10", user="macuser", port=22, root_dir="~/auto-factory")

    def test_validate_log_filename_and_mock_runners(self) -> None:
        self.assertEqual(validate_log_filename("今日运行看板_2026-11-19.md"), "今日运行看板_2026-11-19.md")
        for bad in ("", "../a.log", "dir/a.log", "a.txt", "a;rm.log"):
            with self.assertRaises(ValueError):
                validate_log_filename(bad)

        def ok_overview_runner(cmd: list[str], *, timeout: int = 15):
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps({"online": True, "current_release": "releases/r1"}), stderr=""
            )

        ov = fetch_mac_overview(self.conn, runner=ok_overview_runner)
        self.assertTrue(ov["online"])
        self.assertEqual(ov["current_release"], "releases/r1")

        def ok_tail_runner(cmd: list[str], *, timeout: int = 15):
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps({"ok": True, "file": "a.log", "content": "ok"}), stderr=""
            )

        tail = fetch_mac_log_tail(self.conn, "a.log", lines=50, runner=ok_tail_runner)
        self.assertEqual(tail["content"], "ok")

        def ok_stop_runner(cmd: list[str], *, timeout: int = 20):
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps({"ok": True, "stopped": True, "killed_pids": [101, 102]}), stderr=""
            )

        stop_res = stop_active_mac_task(self.conn, runner=ok_stop_runner)
        self.assertEqual(stop_res["killed_pids"], [101, 102])


class DailyMetricsAndLogFilterTests(unittest.TestCase):
    """验证 498/500 成功率日报计算、分项目日志隔离、错误过滤及防穿越校验。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_498_of_500_report_and_privacy_isolation(self) -> None:
        from factory_lib.daily_metrics import (
            build_daily_report,
            filter_log_content,
            list_grouped_logs,
            validate_log_rel_path,
        )

        logs_dir = self.root / "shared" / "logs"
        (logs_dir / "projects" / "alpha").mkdir(parents=True)
        (logs_dir / "projects" / "beta").mkdir(parents=True)
        data_dir = self.root / "shared" / "projects" / "alpha" / "data"
        data_dir.mkdir(parents=True)

        rows = ["号,地址,状态,发币,买入,卖出,清仓"]
        for i in range(1, 501):
            st = "已完成" if i <= 498 else "失败"
            rows.append(f"{i},0x1111222233334444555566667777888899990000,{st},0,2,1,0")
        (data_dir / "daily_tasks_2026-11-19.csv").write_text("\n".join(rows), encoding="utf-8-sig")

        (logs_dir / "projects" / "alpha" / "2026-11-19.log").write_text(
            "===== 启动任务 alpha =====\n正常行\n===== 启动任务 alpha =====\n❌ 失败行\n",
            encoding="utf-8",
        )
        (logs_dir / "projects" / "beta" / "2026-11-19.log").write_text("beta ok\n", encoding="utf-8")
        (logs_dir / "mac_daemon.out.log").write_text("daemon ok\n", encoding="utf-8")

        grouped = list_grouped_logs(logs_dir, task_ids=["alpha", "beta"])
        self.assertEqual(grouped["project_logs"]["alpha"][0]["rel_path"], "projects/alpha/2026-11-19.log")
        self.assertEqual(grouped["project_logs"]["beta"][0]["rel_path"], "projects/beta/2026-11-19.log")
        self.assertEqual(grouped["system_logs"][0]["rel_path"], "mac_daemon.out.log")

        rep = build_daily_report(
            self.root,
            [{"id": "alpha", "name": "Alpha", "enabled": True, "archived": False, "utc_time": "01:00"}],
            {"utc_date": "2026-11-19", "runs": {}},
            utc_date="2026-11-19",
        )
        self.assertEqual(rep["summary"]["accounts_success"], 498)
        self.assertEqual(rep["summary"]["accounts_total"], 500)
        self.assertEqual(rep["summary"]["overall_completion_rate"], 99.6)
        self.assertEqual(rep["summary"]["overall_success_rate"], 99.6)
        self.assertEqual(rep["projects"][0]["launch_count"], 2)
        self.assertIn("498 / 500", rep["markdown_report"])
        self.assertIn("99.6%", rep["markdown_report"])
        self.assertNotIn("0x11112222", json.dumps(rep, ensure_ascii=False))

        filtered_err = filter_log_content("正常行\n❌ 失败行\n⚠️ 警告\n", level="errors")
        self.assertEqual(filtered_err, "❌ 失败行\n⚠️ 警告")
        filtered_q = filter_log_content("alpha row\nbeta row\n", level="all", query="BETA")
        self.assertEqual(filtered_q, "beta row")

        self.assertEqual(validate_log_rel_path("projects/alpha/2026-11-19.log"), "projects/alpha/2026-11-19.log")
        for bad in ("../secret.log", "projects/alpha/../../x.log", "projects/alpha/sub/x.log", r"C:\x.log"):
            with self.assertRaises(ValueError):
                validate_log_rel_path(bad)

    def test_daily_report_respects_range_cn_status_failed_and_paused(self) -> None:
        """验证：--range 仅统计配置范围内账号、识别'完成'状态、启动失败不被误盖成 PENDING、暂停项目不污染总分母。"""
        from factory_lib.daily_metrics import build_daily_report

        p_range = self.root / "shared" / "projects" / "ranged" / "data" / "daily"
        p_range.mkdir(parents=True)
        rows_r = ["序号,钱包摘要,状态,积分"] + [
            f"{i},0x00{i:04d},{'已完成' if i <= 110 else '待跑'},10" for i in range(1, 201)
        ]
        (p_range / "daily_tasks_2026-12-06.csv").write_text("\n".join(rows_r) + "\n", encoding="utf-8-sig")

        p_cn = self.root / "shared" / "projects" / "cn_done" / "data" / "daily"
        p_cn.mkdir(parents=True)
        rows_cn = ["序号,钱包摘要,状态,积分"] + [
            f"{i},0x11{i:04d},{'完成' if i <= 48 else '失败'},5" for i in range(1, 51)
        ]
        (p_cn / "daily_tasks_2026-12-06.csv").write_text("\n".join(rows_cn) + "\n", encoding="utf-8-sig")

        p_fail = self.root / "shared" / "projects" / "fail_proj" / "data"
        p_fail.mkdir(parents=True)
        rows_f = ["Index,WalletAddress,Status"] + [f"{i},0x22{i:04d},DONE_2026-11-01" for i in range(1, 201)]
        (p_fail / "accounts.csv").write_text("\n".join(rows_f) + "\n", encoding="utf-8-sig")

        p_paused = self.root / "shared" / "projects" / "paused_proj" / "data"
        p_paused.mkdir(parents=True)
        rows_p = ["Index,WalletAddress,Status"] + [f"{i},0x33{i:04d}," for i in range(1, 101)]
        (p_paused / "accounts.csv").write_text("\n".join(rows_p) + "\n", encoding="utf-8-sig")

        tasks = [
            {"id": "ranged", "name": "范围项目", "enabled": True, "archived": False, "utc_time": "01:00", "args": "--auto --action daily --range 1-110"},
            {"id": "cn_done", "name": "中文完成", "enabled": True, "archived": False, "utc_time": "02:00", "args": "--auto --action daily --range all"},
            {"id": "fail_proj", "name": "启动失败", "enabled": True, "archived": False, "utc_time": "03:00", "args": "--auto --action daily --range 1-134"},
            {"id": "paused_proj", "name": "暂停项目", "enabled": False, "archived": False, "utc_time": "04:00", "args": "--auto --action daily --range all"},
        ]
        daily_state = {
            "utc_date": "2026-12-06",
            "runs": {"fail_proj": {"status": "FAILED", "summary": {"total": 200, "success": 0, "failed": 200}}},
        }
        rep = build_daily_report(self.root, tasks, daily_state, utc_date="2026-12-06")
        by_id = {p["id"]: p for p in rep["projects"]}

        self.assertEqual(by_id["ranged"]["total"], 110)
        self.assertEqual(by_id["ranged"]["completion_rate"], 100.0)
        self.assertEqual(by_id["ranged"]["status"], "SUCCESS")
        self.assertEqual(by_id["cn_done"]["success"], 48)
        self.assertEqual(by_id["cn_done"]["status"], "PARTIAL")
        self.assertEqual(by_id["fail_proj"]["total"], 134)
        self.assertEqual(by_id["fail_proj"]["status"], "FAILED")
        self.assertEqual(by_id["paused_proj"]["status"], "PAUSED")
        self.assertEqual(rep["summary"]["accounts_total"], 294)


class PanelProxyModeTests(unittest.TestCase):
    """验证面板编辑弹窗的代理模式默认 local_pool、脱敏读取、原子保存与 Mac 热同步校验。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_panel_proxy_mode_default_edit_and_zero_credential_leak(self) -> None:
        factory = self.root / "proxy_panel_factory"
        (factory / "projects/demo/config").mkdir(parents=True)
        (factory / "projects/demo/main.py").write_text("print('ok')\n", encoding="utf-8")
        (factory / "projects/fresh").mkdir(parents=True)
        (factory / "projects/fresh/main.py").write_text("print('ok')\n", encoding="utf-8")
        (factory / "web").mkdir(parents=True)
        (factory / "web/panel.html").write_text((FACTORY_DIR / "web/panel.html").read_text(encoding="utf-8"), encoding="utf-8")

        # 写入包含住宅代理模拟凭证的 proxy.json，验证不会经 /api/config 泄露且修改 mode 时完整保留
        proxy_file = factory / "projects/demo/config/proxy.json"
        proxy_file.write_text(
            json.dumps(
                {
                    "mode": "local_pool",
                    "local_pool": {"host": "127.0.0.1", "ports": "7000-7195"},
                    "dynamic": {
                        "scheme": "http",
                        "host": "127.0.0.1:23010",
                        "username": "secret_user_token_abc",
                        "password": "super_secret_password_xyz",
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        yaml_path = factory / "projects.yaml"
        save_projects_config(
            yaml_path,
            {
                "timezone": "UTC",
                "daily_report_utc": "12:00",
                "webhook_url": "",
                "tasks": [
                    {
                        "id": "demo",
                        "name": "Demo",
                        "enabled": True,
                        "archived": False,
                        "type": "python",
                        "entry": "projects/demo/main.py",
                        "args": "--auto --action daily",
                        "utc_time": "01:00",
                        "timeout_minutes": 60,
                        "retry": 1,
                    }
                ],
            },
            factory_dir=factory,
        )

        srv = make_panel_server("127.0.0.1", 0, factory_dir=factory)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{srv.server_port}"
        try:
            # 1) HTML 中包含代理选择下拉框且默认 local_pool，且同步弹窗默认全不选
            code, html = _http_call(f"{base}/")
            self.assertEqual(code, 200)
            self.assertIn('id="fProxyMode"', html)
            self.assertIn('value="local_pool" selected', html)
            self.assertIn("setDeploySelection('all')", html)
            self.assertIn("setDeploySelection('none')", html)
            self.assertIn('id="deployStatusBanner"', html)
            self.assertIn("renderDeployStatusBanner(", html)
            self.assertIn("restoreDeployStatusBanner();", html)
            self.assertIn('class="deploy-proj-cb" value="${esc(t.id)}" data-diff="${isDiff ? "1" : "0"}" />', html)
            self.assertNotIn('(changed.size > 0 ? isDiff : true) ? "checked" : ""', html)

            # 2) /api/config 返回 proxy_mode 与 has_dynamic_config，绝不泄露代理账密
            code, body = _http_call(f"{base}/api/config")
            self.assertEqual(code, 200)
            self.assertNotIn("secret_user_token_abc", body)
            self.assertNotIn("super_secret_password_xyz", body)
            t0 = json.loads(body)["config"]["tasks"][0]
            self.assertEqual(t0["proxy_mode"], "local_pool")
            self.assertTrue(t0["proxy_profile"]["has_dynamic_config"])

            # 3) 编辑项目切换为 dynamic，必须保留全部原账密且不写入 projects.yaml
            code, body = _http_call(
                f"{base}/api/tasks/demo",
                method="PUT",
                payload={"name": "Demo", "utc_time": "01:00", "proxy_mode": "dynamic"},
            )
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["config"]["tasks"][0]["proxy_mode"], "dynamic")
            saved_proxy = json.loads(proxy_file.read_text(encoding="utf-8"))
            self.assertEqual(saved_proxy["mode"], "dynamic")
            self.assertEqual(saved_proxy["dynamic"]["username"], "secret_user_token_abc")
            self.assertEqual(saved_proxy["dynamic"]["password"], "super_secret_password_xyz")
            self.assertNotIn("proxy_mode", yaml_path.read_text(encoding="utf-8"))

            # 4) 非法 proxy_mode 应返回 400
            code, _ = _http_call(
                f"{base}/api/tasks/demo",
                method="PUT",
                payload={"name": "Demo", "utc_time": "01:00", "proxy_mode": "socks_evil"},
            )
            self.assertEqual(code, 400)

            # 5) 新增无 proxy.json 的项目时，默认创建标准 local_pool proxy.json
            code, body = _http_call(
                f"{base}/api/tasks",
                method="POST",
                payload={
                    "id": "fresh",
                    "name": "Fresh",
                    "type": "python",
                    "entry": "projects/fresh/main.py",
                    "args": "--auto --action daily",
                    "utc_time": "03:00",
                    "proxy_mode": "local_pool",
                },
            )
            self.assertEqual(code, 200)
            fresh_proxy = factory / "projects/fresh/config/proxy.json"
            self.assertTrue(fresh_proxy.is_file())
            fresh_data = json.loads(fresh_proxy.read_text(encoding="utf-8"))
            self.assertEqual(fresh_data["mode"], "local_pool")
            self.assertEqual(fresh_data["local_pool"]["ports"], "7000-7195")
            self.assertEqual(fresh_data["local_pool"]["probe_url"], "http://www.gstatic.com/generate_204")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_sync_project_proxy_mode_to_mac_validation(self) -> None:
        from factory_lib.mac_control import sync_project_proxy_mode_to_mac

        conn = MacConnection(host="192.0.2.10", user="tester", port=22, root_dir="~/auto-factory")
        for bad_id in ("", "../evil", "a/b", "demo;rm"):
            with self.assertRaises(ValueError):
                sync_project_proxy_mode_to_mac(conn, bad_id, "local_pool")
        with self.assertRaises(ValueError):
            sync_project_proxy_mode_to_mac(conn, "FlopNetwork", "invalid_mode")

        captured: list[list[str]] = []

        def _fake_runner(cmd: list[str], timeout: int = 12) -> subprocess.CompletedProcess[str]:
            captured.append(list(cmd))
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps({"ok": True, "synced": True, "mode": "dynamic"}),
                stderr="",
            )

        res = sync_project_proxy_mode_to_mac(conn, "FlopNetwork", "dynamic", runner=_fake_runner)
        self.assertTrue(res["ok"])
        self.assertTrue(res["synced"])
        self.assertEqual(res["mode"], "dynamic")
        self.assertEqual(len(captured), 1)

    def test_panel_log_highlighter_supports_indexed_wallet_tags(self) -> None:
        html = (FACTORY_DIR / "web" / "panel.html").read_text(encoding="utf-8")
        self.assertIn(r"/(\[(?:\d+\/\d+\s+)?0x[0-9a-fA-F…\.]{4,}\])/g", html)


class PanelDeployFlowAndQueueTests(unittest.TestCase):
    """验证本地 vs Mac 代码差异比对、权威同步状态机防卡死与「空闲自动同步队列」。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _prepare_factory(self) -> Path:
        factory = self.root / "deploy_panel_factory"
        for pid in ("alpha", "beta", "gamma"):
            (factory / "projects" / pid / "config").mkdir(parents=True)
            (factory / "projects" / pid / "data").mkdir(parents=True)
            (factory / "projects" / pid / "_dev" / "captures").mkdir(parents=True)
            (factory / "projects" / pid / "main.py").write_text(f"print('{pid} v1')\n", encoding="utf-8")
            (factory / "projects" / pid / "config" / "wallets.txt").write_text("0x" + "11" * 32 + "\n", encoding="utf-8")
            (factory / "projects" / pid / "data" / "accounts.csv").write_text("id,addr\n1,0xabc\n", encoding="utf-8")
            (factory / "projects" / pid / "_dev" / "captures" / "raw.har").write_text("{}\n", encoding="utf-8")
        (factory / "scheduler.py").write_text("print('sched')\n", encoding="utf-8")
        (factory / "web").mkdir(parents=True)
        (factory / "web" / "panel.html").write_text(
            (FACTORY_DIR / "web" / "panel.html").read_text(encoding="utf-8"), encoding="utf-8"
        )
        (factory / "mac_connection.json").write_text(
            json.dumps({"host": "127.0.0.1", "user": "tester", "port": 1, "root_dir": "~/auto-factory"}),
            encoding="utf-8",
        )
        save_projects_config(
            factory / "projects.yaml",
            {
                "timezone": "UTC",
                "daily_report_utc": "12:00",
                "webhook_url": "",
                "tasks": [
                    {
                        "id": pid,
                        "name": pid.upper(),
                        "enabled": True,
                        "archived": False,
                        "type": "python",
                        "entry": f"projects/{pid}/main.py",
                        "args": "--auto --action daily",
                        "utc_time": f"0{i}:00",
                        "timeout_minutes": 60,
                        "retry": 1,
                    }
                    for i, pid in enumerate(("alpha", "beta", "gamma"), 1)
                ],
            },
            factory_dir=factory,
        )
        return factory

    def test_code_diff_detects_modified_new_and_synced_without_leaking_secrets(self) -> None:
        from factory_lib.release_builder import compute_local_code_fingerprints

        factory = self._prepare_factory()
        # 模拟 Mac 上当前已有 alpha（完全一致）与 beta（旧版本），还没有 gamma
        base_fp = compute_local_code_fingerprints(factory)
        remote_fp = {
            k: v for k, v in base_fp.items()
            if not k.startswith("projects/gamma/")
        }
        remote_fp["projects/beta/main.py"] = "0" * 64
        # 模拟 Mac 上 npm install 自动生成的 package-lock.json、.DS_Store 以及项目运行期写出的 runtime/referral-codes.txt，均不得误报 alpha 有改动
        remote_fp["projects/alpha/package-lock.json"] = "a" * 64
        remote_fp["projects/alpha/.DS_Store"] = "b" * 64
        remote_fp["projects/alpha/runtime/referral-codes.txt"] = "c" * 64

        srv = make_panel_server(
            "127.0.0.1",
            0,
            factory_dir=factory,
            coordinator_kwargs={
                "fingerprints_fetcher": lambda _conn: {
                    "ok": True,
                    "release_id": "releases/rel-old",
                    "files": remote_fp,
                },
                "overview_fetcher": lambda _conn, **_kw: {"online": True, "active_tasks": []},
                "queue_poll_interval": 0.1,
            },
        )
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{srv.server_port}"
        try:
            code, body = _http_call(f"{base}/api/mac/code-diff?refresh=1")
            self.assertEqual(code, 200)
            data = json.loads(body)
            self.assertTrue(data["available"])
            self.assertFalse(data["in_sync"])
            self.assertEqual(data["projects"]["alpha"]["status"], "synced")
            self.assertEqual(data["projects"]["beta"]["status"], "modified")
            self.assertEqual(data["projects"]["beta"]["changed_count"], 1)
            self.assertIn("main.py", data["projects"]["beta"]["sample_files"])
            self.assertEqual(data["projects"]["gamma"]["status"], "new")
            self.assertEqual(sorted(data["changed_projects"]), ["beta", "gamma"])
            # 确认敏感与 _dev 文件绝不进入指纹
            self.assertNotIn("wallets.txt", body)
            self.assertNotIn("accounts.csv", body)
            self.assertNotIn("raw.har", body)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_async_deploy_and_idle_auto_queue_lifecycle(self) -> None:
        import time as _time
        import mac_deploy

        factory = self._prepare_factory()
        state_box = {"busy": True, "calls": []}

        def _fake_overview(_conn, **_kw):
            return {
                "online": True,
                "current_release": "releases/rel-20261129-162102",
                "active_tasks": [{"task_id": "FlopNetwork", "pid": 15874}] if state_box["busy"] else [],
            }

        def _fake_deploy(_conn, built, wait_seconds=30, factory_dir=None, on_stage=None):
            if on_stage:
                on_stage(2, 3, "上传测试包")
                on_stage(3, 3, "原子切换")
            manifest = json.loads(built.manifest_path.read_text(encoding="utf-8"))
            selected = manifest.get("selected_projects", [])
            state_box["calls"].append(selected)
            if state_box["busy"]:
                return mac_deploy.DeployResult(
                    False,
                    built.release_id,
                    75,
                    "远端激活失败 (code=75): ⏳ 存在活跃任务正在运行 (FlopNetwork(PID=15874))，拒绝切换版本！",
                )
            return mac_deploy.DeployResult(True, built.release_id, 0, f"✅ 原子激活成功: current -> releases/{built.release_id}")

        srv = make_panel_server(
            "127.0.0.1",
            0,
            factory_dir=factory,
            coordinator_kwargs={
                "overview_fetcher": _fake_overview,
                "deploy_runner": _fake_deploy,
                "queue_poll_interval": 0.08,
            },
        )
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{srv.server_port}"
        try:
            # 1) 忙碌时发起异步同步：必须快速返回 202，结束后切入 error + busy_blocked=True（绝不卡在 running）
            code, body = _http_call(f"{base}/api/mac/deploy", method="POST", payload={"only": ["alpha"], "async": True})
            self.assertEqual(code, 202)
            self.assertTrue(json.loads(body)["accepted"])

            deadline = _time.time() + 5.0
            final_st = None
            while _time.time() < deadline:
                _, sbody = _http_call(f"{base}/api/mac/deploy/status")
                final_st = json.loads(sbody)["deploy_state"]
                if final_st["status"] != "running":
                    break
                _time.sleep(0.05)
            assert final_st is not None
            self.assertEqual(final_st["status"], "error")
            self.assertTrue(final_st["busy_blocked"])
            self.assertEqual(final_st["busy_tasks"], ["FlopNetwork(PID=15874)"])

            # 2) 加入空闲自动同步队列，连续追加 alpha 与 beta，应自动合并去重并维持 queued
            code, body = _http_call(f"{base}/api/mac/deploy/queue", method="POST", payload={"only": ["alpha"]})
            self.assertEqual(code, 200)
            code, body = _http_call(f"{base}/api/mac/deploy/queue", method="POST", payload={"only": ["beta", "alpha"]})
            self.assertEqual(code, 200)
            q_st = json.loads(body)["deploy_state"]
            self.assertEqual(q_st["status"], "queued")
            self.assertEqual(q_st["queue"]["projects"], ["alpha", "beta"])

            # 3) 模拟 Mac 运行中任务结束变为 idle -> 后台自动合并同步并切为 done、清空队列
            state_box["busy"] = False
            deadline = _time.time() + 5.0
            done_st = None
            while _time.time() < deadline:
                _, sbody = _http_call(f"{base}/api/mac/deploy/status")
                done_st = json.loads(sbody)["deploy_state"]
                if done_st["status"] == "done":
                    break
                _time.sleep(0.05)
            assert done_st is not None
            self.assertEqual(done_st["status"], "done")
            self.assertEqual(done_st["triggered_by"], "auto_queue")
            self.assertFalse(done_st["queue"]["active"])
            self.assertEqual(state_box["calls"][-1], ["alpha", "beta"])
            self.assertIn("alpha", done_st["project_history"])
            self.assertIn("beta", done_st["project_history"])

            # 4) 关闭横幅后复位为 idle
            code, body = _http_call(f"{base}/api/mac/deploy/dismiss", method="POST")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["deploy_state"]["status"], "idle")

            # 5) 取消排队测试
            state_box["busy"] = True
            _http_call(f"{base}/api/mac/deploy/queue", method="POST", payload={"only": ["gamma"]})
            code, body = _http_call(f"{base}/api/mac/deploy/cancel-queue", method="POST")
            self.assertEqual(code, 200)
            c_st = json.loads(body)["deploy_state"]
            self.assertEqual(c_st["status"], "idle")
            self.assertFalse(c_st["queue"]["active"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_panel_html_script_syntax_and_sync_controls(self) -> None:
        import re as _re
        import shutil as _shutil

        html = (FACTORY_DIR / "web" / "panel.html").read_text(encoding="utf-8")
        for token in (
            'id="deployQueueFromErrBtn"',
            'id="deployModalQueueBtn"',
            "applyDeployState(",
            "isSelectionAlreadySynced(",
            "/api/mac/code-diff",
            "/api/mac/deploy/queue",
            "/api/panel/heartbeat",
            "/api/panel/client-leave",
            "sendPanelHeartbeat(",
            "notifyPanelLeave(",
        ):
            self.assertIn(token, html)

        # 若本机存在 node，对 <script> 内联代码执行真实语法校验
        node_bin = _shutil.which("node")
        if not node_bin:
            for p in Path.home().glob(".workbuddy-ai/binaries/node/versions/*/node.exe"):
                if p.is_file():
                    node_bin = str(p)
                    break
        if node_bin:
            scripts = _re.findall(r"<script>([\s\S]*?)</script>", html)
            self.assertTrue(scripts)
            tmp_js = self.root / "panel_inline_check.js"
            tmp_js.write_text("\n".join(scripts), encoding="utf-8")
            proc = subprocess.run([node_bin, "--check", str(tmp_js)], capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, f"panel.html JS 语法检查失败:\n{proc.stderr}")

    def test_disabled_archived_and_removed_projects_excluded_from_scan_and_sync(self) -> None:
        import mac_deploy
        from factory_lib.release_builder import compute_local_code_fingerprints

        factory = self._prepare_factory()
        # 额外放一个已从排期表移除/未登记的目录 removed_proj
        (factory / "projects" / "removed_proj").mkdir(parents=True)
        (factory / "projects" / "removed_proj" / "main.py").write_text("print('removed')\n", encoding="utf-8")

        # 把 beta 设为停用(enabled=False)，gamma 设为归档(archived=True)，仅 alpha 保持启用
        cfg = load_projects_config(factory / "projects.yaml")
        for t in cfg["tasks"]:
            if t["id"] == "beta":
                t["enabled"] = False
            elif t["id"] == "gamma":
                t["enabled"] = False
                t["archived"] = True
        save_projects_config(factory / "projects.yaml", cfg, factory_dir=factory)

        # 模拟 Mac 上 alpha 一致，beta/gamma/removed_proj 均在本地改动或不存在
        base_fp = compute_local_code_fingerprints(factory, only_projects=["alpha"])
        captured_selected: list[list[str]] = []

        def _fake_deploy(_conn, built, wait_seconds=30, factory_dir=None, on_stage=None):
            manifest = json.loads(built.manifest_path.read_text(encoding="utf-8"))
            captured_selected.append(list(manifest.get("selected_projects") or []))
            return mac_deploy.DeployResult(True, built.release_id, 0, "ok")

        srv = make_panel_server(
            "127.0.0.1",
            0,
            factory_dir=factory,
            coordinator_kwargs={
                "fingerprints_fetcher": lambda _conn: {
                    "ok": True,
                    "release_id": "releases/rel-cur",
                    "files": dict(base_fp),
                },
                "overview_fetcher": lambda _conn, **_kw: {
                    "online": True,
                    "active_tasks": [{"task_id": "DOW", "pid": 999}],
                },
                "deploy_runner": _fake_deploy,
                "queue_poll_interval": 0.2,
            },
        )
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{srv.server_port}"
        try:
            # 1) code-diff 仅扫描启用中的 alpha，忽略停用的 beta、归档的 gamma 与已移除的 removed_proj
            code, body = _http_call(f"{base}/api/mac/code-diff?refresh=1")
            self.assertEqual(code, 200)
            data = json.loads(body)
            self.assertTrue(data["in_sync"])
            self.assertEqual(data["enabled_projects"], ["alpha"])
            self.assertEqual(sorted(data["skipped_inactive_projects"]), ["beta", "gamma"])
            self.assertEqual(list(data["projects"].keys()), ["alpha"])
            self.assertNotIn("beta", data["projects"])
            self.assertNotIn("gamma", data["projects"])
            self.assertNotIn("removed_proj", data["projects"])

            # 2) 针对已停用或已移除项目请求同步/排队应被拒绝 (400)
            code, _ = _http_call(f"{base}/api/mac/deploy", method="POST", payload={"only": ["beta"]})
            self.assertEqual(code, 400)
            code, _ = _http_call(f"{base}/api/mac/deploy/queue", method="POST", payload={"only": ["removed_proj"]})
            self.assertEqual(code, 400)

            # 3) 全量同步 (only=[]) 仅打包当前启用中的 ["alpha"]，绝不包含停用/归档/已移除项目
            code, body = _http_call(f"{base}/api/mac/deploy", method="POST", payload={"only": []})
            self.assertEqual(code, 200, body)
            self.assertEqual(captured_selected[-1], ["alpha"])

            # 4) alpha 加入排队后若在面板停用 alpha，应自动从队列清理并复位为 idle
            code, _ = _http_call(f"{base}/api/mac/deploy/queue", method="POST", payload={"only": ["alpha"]})
            self.assertEqual(code, 200)
            code, _ = _http_call(f"{base}/api/tasks/alpha/toggle", method="POST", payload={"enabled": False})
            self.assertEqual(code, 200)
            _, sbody = _http_call(f"{base}/api/mac/deploy/status")
            st = json.loads(sbody)["deploy_state"]
            self.assertEqual(st["status"], "idle")
            self.assertFalse(st["queue"]["active"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_code_diff_ignores_non_runtime_and_separates_base_only(self) -> None:
        from factory_lib.release_builder import compute_local_code_fingerprints

        factory = self._prepare_factory()
        # 为 alpha / beta / gamma 准备文档、测试、底座与自声明保留文件
        (factory / "projects" / "alpha" / "core").mkdir(parents=True)
        (factory / "projects" / "alpha" / "core" / "accountStore.js").write_text("v1\n", encoding="utf-8")
        (factory / "projects" / "alpha" / "test").mkdir(parents=True)
        (factory / "projects" / "alpha" / "test" / "unit.test.js").write_text("t1\n", encoding="utf-8")
        (factory / "projects" / "alpha" / "CHANGELOG.md").write_text("# v1\n", encoding="utf-8")
        (factory / "projects" / "alpha" / "启动_Win.bat").write_text("@echo off\n", encoding="utf-8")

        (factory / "projects" / "beta" / "utils").mkdir(parents=True)
        (factory / "projects" / "beta" / "utils" / "captcha.js").write_text("cap v1\n", encoding="utf-8")
        (factory / "projects" / "beta" / ".autofactory_project").write_text(
            json.dumps({"preserve_base_files": ["utils/captcha.js"]}),
            encoding="utf-8",
        )

        (factory / "projects" / "gamma" / "app").mkdir(parents=True)
        (factory / "projects" / "gamma" / "app" / "worker.py").write_text("w1\n", encoding="utf-8")
        (factory / "projects" / "gamma" / "CHANGELOG.md").write_text("# g1\n", encoding="utf-8")

        # 仅 Windows 本地使用的根目录文件
        (factory / "core_lib" / "js_lib").mkdir(parents=True)
        (factory / "core_lib" / "js_lib" / "base.js").write_text("b1\n", encoding="utf-8")
        (factory / "templates" / "js_project").mkdir(parents=True)
        (factory / "templates" / "js_project" / "index.js").write_text("tpl1\n", encoding="utf-8")
        (factory / "factory_lib").mkdir(parents=True)
        (factory / "factory_lib" / "release_builder.py").write_text("rb1\n", encoding="utf-8")
        (factory / "factory_lib" / "mac_control.py").write_text("mc1\n", encoding="utf-8")

        # 以当前快照作为 Mac 远端基线
        remote_fp = compute_local_code_fingerprints(factory)

        # 场景 1：仅改动非 Mac 运行文件（文档/测试/启动脚本/Windows 控制层）+ alpha 通用底座微调
        (factory / "projects" / "alpha" / "CHANGELOG.md").write_text("# v2\n", encoding="utf-8")
        (factory / "projects" / "alpha" / "test" / "unit.test.js").write_text("t2\n", encoding="utf-8")
        (factory / "projects" / "alpha" / "启动_Win.bat").write_text("@echo v2\n", encoding="utf-8")
        (factory / "projects" / "alpha" / "core" / "accountStore.js").write_text("v2\n", encoding="utf-8")
        (factory / "core_lib" / "js_lib" / "base.js").write_text("b2\n", encoding="utf-8")
        (factory / "templates" / "js_project" / "index.js").write_text("tpl2\n", encoding="utf-8")
        (factory / "factory_lib" / "release_builder.py").write_text("rb2\n", encoding="utf-8")
        (factory / "factory_lib" / "mac_control.py").write_text("mc2\n", encoding="utf-8")

        srv = make_panel_server(
            "127.0.0.1",
            0,
            factory_dir=factory,
            coordinator_kwargs={
                "fingerprints_fetcher": lambda _conn: {
                    "ok": True,
                    "release_id": "releases/rel-base",
                    "files": dict(remote_fp),
                },
                "overview_fetcher": lambda _conn, **_kw: {"online": True, "active_tasks": []},
                "queue_poll_interval": 0.2,
            },
        )
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{srv.server_port}"
        try:
            code, body = _http_call(f"{base}/api/mac/code-diff?refresh=1")
            self.assertEqual(code, 200)
            d1 = json.loads(body)
            self.assertTrue(d1["in_sync"], f"纯底座微调与非运行文件不应触发待同步提醒: {d1}")
            self.assertEqual(d1["changed_projects"], [])
            self.assertEqual(d1["base_only_projects"], ["alpha"])
            self.assertEqual(d1["projects"]["alpha"]["status"], "base_only")
            self.assertEqual(d1["projects"]["alpha"]["changed_count"], 0)
            self.assertEqual(d1["projects"]["alpha"]["base_changed_count"], 1)
            self.assertEqual(d1["projects"]["alpha"]["base_sample_files"], ["core/accountStore.js"])
            self.assertFalse(d1["core"]["changed"])

            # 场景 2：改动 beta 的 preserve_base_files (utils/captcha.js)、gamma 业务代码+CHANGELOG 与 scheduler.py
            (factory / "projects" / "beta" / "utils" / "captcha.js").write_text("cap v2\n", encoding="utf-8")
            (factory / "projects" / "gamma" / "CHANGELOG.md").write_text("# g2\n", encoding="utf-8")
            (factory / "projects" / "gamma" / "app" / "worker.py").write_text("w2\n", encoding="utf-8")
            (factory / "scheduler.py").write_text("print('sched v2')\n", encoding="utf-8")

            code, body = _http_call(f"{base}/api/mac/code-diff?refresh=1")
            self.assertEqual(code, 200)
            d2 = json.loads(body)
            self.assertFalse(d2["in_sync"])
            self.assertEqual(sorted(d2["changed_projects"]), ["beta", "gamma"])
            self.assertEqual(d2["base_only_projects"], ["alpha"])
            self.assertEqual(d2["projects"]["beta"]["status"], "modified")
            self.assertEqual(d2["projects"]["beta"]["sample_files"], ["utils/captcha.js"])
            self.assertEqual(d2["projects"]["gamma"]["status"], "modified")
            self.assertEqual(d2["projects"]["gamma"]["changed_count"], 1)
            self.assertEqual(d2["projects"]["gamma"]["sample_files"], ["app/worker.py"])
            self.assertTrue(d2["core"]["changed"])
            self.assertIn("scheduler.py", d2["core"]["sample_files"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_auto_exit_on_browser_close_refresh_guard_and_single_instance(self) -> None:
        import time as _time
        import panel_server as _ps

        factory = self._prepare_factory()
        busy_flag = {"busy": False}
        exit_event = threading.Event()

        srv = make_panel_server(
            "127.0.0.1",
            0,
            factory_dir=factory,
            coordinator_kwargs={
                "overview_fetcher": lambda _conn, **_kw: {"online": True, "active_tasks": []},
                "queue_poll_interval": 0.2,
            },
            lifecycle_kwargs={
                "auto_exit_on_close": False,
                "close_grace_seconds": 0.35,
                "heartbeat_timeout_seconds": 5.0,
                "initial_connect_timeout_seconds": 10.0,
                "poll_interval_seconds": 0.05,
                "can_exit_check": lambda: not busy_flag["busy"],
                "on_auto_exit": lambda: (exit_event.set(), srv.shutdown()),
            },
        )
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        port = srv.server_port
        base = f"http://127.0.0.1:{port}"
        try:
            # 1) ping 正常，且再次执行 panel_server.main(--auto-exit-on-close --no-browser) 应单实例复用并激活 auto_exit
            code, body = _http_call(f"{base}/api/panel/ping")
            self.assertEqual(code, 200)
            pinfo = json.loads(body)
            self.assertEqual(pinfo["app"], "auto-factory-panel")
            self.assertFalse(pinfo["lifecycle"]["auto_exit_on_close"])

            rc = _ps.main(
                [
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--factory-dir",
                    str(factory),
                    "--no-browser",
                    "--auto-exit-on-close",
                ]
            )
            self.assertEqual(rc, 0)
            _, body2 = _http_call(f"{base}/api/panel/ping")
            self.assertTrue(json.loads(body2)["lifecycle"]["auto_exit_on_close"])

            # 2) 模拟打开 2 个标签页，仅关闭其中 1 个不得退出
            _http_call(f"{base}/api/panel/heartbeat", method="POST", payload={"client_id": "tab-1"})
            _http_call(f"{base}/api/panel/heartbeat", method="POST", payload={"client_id": "tab-2"})
            _http_call(f"{base}/api/panel/client-leave", method="POST", payload={"client_id": "tab-1"})
            _time.sleep(0.5)
            self.assertFalse(exit_event.is_set())

            # 3) 模拟 F5 刷新：关闭 tab-2 后在宽限期内快速连入 tab-3，不得退出
            _http_call(f"{base}/api/panel/client-leave", method="POST", payload={"client_id": "tab-2"})
            _time.sleep(0.1)
            _http_call(f"{base}/api/panel/heartbeat", method="POST", payload={"client_id": "tab-3"})
            _time.sleep(0.5)
            self.assertFalse(exit_event.is_set())

            # 4) 模拟同步进行中关闭全部标签页：不得中途掐断，等同步结束后立刻自动退出
            busy_flag["busy"] = True
            _http_call(f"{base}/api/panel/client-leave", method="POST", payload={"client_id": "tab-3"})
            _time.sleep(0.55)
            self.assertFalse(exit_event.is_set(), "同步进行中不应强行退出后台服务")

            busy_flag["busy"] = False
            self.assertTrue(exit_event.wait(timeout=2.0), "同步结束且无活跃浏览器页面后应自动退出")
            th.join(timeout=2.0)
            self.assertFalse(th.is_alive())
        finally:
            try:
                srv.shutdown()
            except Exception:
                pass
            srv.server_close()

    def test_silent_panel_vbs_launcher_exists_and_is_pure_ascii(self) -> None:
        vbs_path = FACTORY_DIR / "一键启动监控面板.vbs"
        self.assertTrue(vbs_path.is_file(), "根目录缺少 一键启动监控面板.vbs")
        raw = vbs_path.read_bytes()
        self.assertTrue(raw.isascii(), "一键启动监控面板.vbs 必须为纯 ASCII 以防中文 Windows 代码页乱码")
        text = raw.decode("ascii")
        self.assertIn("--auto-exit-on-close", text)
        self.assertIn("--headless-log", text)
        self.assertIn("shell.Run cmd, 0, False", text)


if __name__ == "__main__":
    unittest.main()
