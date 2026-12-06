# -*- coding: utf-8 -*-
"""Auto-Factory V2 标准项目模板、两级配置、按需打码、接码与安全门禁全量测试。"""
from __future__ import annotations

import csv
import importlib
import io
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from eth_account import Account

FACTORY_DIR = Path(__file__).resolve().parent.parent
CORE_PY_PARENT = FACTORY_DIR / "core_lib"
if str(FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR))
if str(CORE_PY_PARENT) not in sys.path:
    sys.path.insert(0, str(CORE_PY_PARENT))

from factory_lib.daily_metrics import build_daily_report, summarize_project_csv  # noqa: E402
from factory_lib.release_builder import build_private_release  # noqa: E402
from factory_lib.projects_config import save_projects_config  # noqa: E402
from py_lib import (  # noqa: E402
    AccountLedgerStore,
    BujidianMailClient,
    CFSharedClearanceManager,
    DailyTaskLedger,
    PrivySessionVault,
    ProjectPaths,
    ProxyRuntime,
    ShardedInviteLedger,
    SolverManager,
    WalletKeyRing,
    build_chrome_ua_override,
    choose_fallback_stride,
    clean_refresh_token,
    decode_jwt_payload,
    default_mail_config,
    default_project_config,
    default_proxy_config,
    default_solver_config,
    deep_merge_config,
    extract_verification_codes,
    is_jwt_fresh,
    load_mailboxes,
    load_merged_json,
    mask_email,
    parse_retry_after_ms,
    print_banner,
    print_menu,
    select_fresh_verification_code,
    write_example_configs,
)


def _find_node_binary() -> str | None:
    if sys_node := shutil.which("node"):
        return sys_node
    for p in Path.home().glob(".workbuddy-ai/binaries/node/versions/*/node.exe"):
        if p.is_file():
            return str(p)
    for p in (Path.home() / "Desktop").glob("*/cf*/*scraper*/runtime/node.exe"):
        if p.is_file():
            return str(p)
    return None


class StandardTemplateV2Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # 1. ProjectPaths 本地与 Mac SHARED 解析
    def test_project_paths_local_and_shared_env(self) -> None:
        factory = self.root / "factory"
        (factory / "config_defaults").mkdir(parents=True)
        proj = factory / "projects" / "demo_p"
        proj.mkdir(parents=True)

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AUTO_FACTORY_SHARED_DIR", None)
            os.environ.pop("AUTO_FACTORY_DEFAULTS_DIR", None)
            p_local = ProjectPaths(proj)
            self.assertEqual(p_local.storage_root, proj.resolve())
            self.assertEqual(p_local.defaults_dir, (factory / "config_defaults").resolve())
            self.assertEqual(p_local.wallets_file, proj.resolve() / "config" / "wallets.txt")
            self.assertEqual(p_local.assets_dir, proj.resolve() / "assets")

        shared = self.root / "mac_shared"
        with patch.dict(os.environ, {"AUTO_FACTORY_SHARED_DIR": str(shared)}, clear=False):
            os.environ.pop("AUTO_FACTORY_DEFAULTS_DIR", None)
            p_mac = ProjectPaths(proj)
            self.assertEqual(p_mac.storage_root, shared.resolve() / "projects" / "demo_p")
            self.assertEqual(p_mac.defaults_dir, shared.resolve() / "defaults")
            self.assertEqual(p_mac.config_dir, shared.resolve() / "projects" / "demo_p" / "config")
            self.assertEqual(p_mac.daily_dir, shared.resolve() / "projects" / "demo_p" / "data" / "daily")
            self.assertEqual(p_mac.solver_runtime_file, shared.resolve() / "scheduler" / "solver_runtime.json")

    # 2. 两级继承配置与敏感文件禁止继承
    def test_config_loader_inheritance_and_secret_block(self) -> None:
        factory = self.root / "f2"
        defaults = factory / "config_defaults"
        proj = factory / "projects" / "my_proj"
        (proj / "config").mkdir(parents=True)
        defaults.mkdir(parents=True)

        (defaults / "proxy.json").write_text(
            json.dumps(
                {
                    "mode": "dynamic",
                    "dynamic": {
                        "host": "proxy.example.net:3010",
                        "username": "global_user-{session}",
                        "password": "global_secret_pw",
                    },
                }
            ),
            encoding="utf-8",
        )
        # 项目级填写占位符与 False 开关，测试占位符不覆盖真值但 False 允许覆盖 True
        (proj / "config" / "proxy.json").write_text(
            json.dumps(
                {
                    "mode": "local_pool",
                    "dynamic": {
                        "host": "YOUR_PROXY_HOST:PORT",
                        "password": "",
                    },
                }
            ),
            encoding="utf-8",
        )
        (defaults / "solver.json").write_text(
            json.dumps({"enabled": True, "online": {"twocaptcha": {"api_key": "global_cap_key"}}}),
            encoding="utf-8",
        )
        (proj / "config" / "solver.json").write_text(
            json.dumps({"enabled": False, "online": {"twocaptcha": {"api_key": ""}}}),
            encoding="utf-8",
        )

        with patch.dict(os.environ, {"AUTO_FACTORY_DEFAULTS_DIR": str(defaults)}, clear=False):
            paths = ProjectPaths(proj)
            proxy_cfg = load_merged_json("proxy.json", default_proxy_config, paths)
            solver_cfg = load_merged_json("solver.json", default_solver_config, paths)

        self.assertEqual(proxy_cfg["mode"], "local_pool")
        self.assertEqual(proxy_cfg["dynamic"]["host"], "proxy.example.net:3010")
        self.assertEqual(proxy_cfg["dynamic"]["password"], "global_secret_pw")
        self.assertFalse(solver_cfg["enabled"])
        self.assertEqual(solver_cfg["online"]["twocaptcha"]["api_key"], "global_cap_key")

        for secret_file in ("wallets.txt", "invite.txt", "gas.txt", "emails.txt"):
            with self.assertRaises(ValueError):
                load_merged_json(secret_file, dict, paths)

    # 3. 无私钥账号与分离台账体系
    def test_wallet_keyring_and_separated_ledgers(self) -> None:
        proj = self.root / "ledger_proj"
        paths = ProjectPaths(proj)
        paths.ensure_dirs()

        pk1 = "0x" + secrets.token_hex(32)
        pk2 = "0x" + secrets.token_hex(32)
        a1 = Account.from_key(pk1).address
        a2 = Account.from_key(pk2).address
        paths.wallets_file.write_text(f"# test\n{pk1}\n{pk2}\n", encoding="utf-8")

        entries = WalletKeyRing.load_main_wallets(paths.wallets_file)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["address"], a1)

        ledger = AccountLedgerStore(paths.accounts_csv)
        rows = ledger.sync_with_wallets(entries)
        rows[0]["Points"] = "120"
        rows[1]["Points"] = "350"
        ledger.set_cooldown(rows[1], days=3, reason="threshold")
        ledger.record_invite_today(rows[0], "2026-11-20", 2)
        ledger.save(rows)

        # 检查 CSV 绝不含 PrivateKey 或私钥字符串
        raw_csv = paths.accounts_csv.read_text(encoding="utf-8-sig")
        self.assertNotIn("PrivateKey", raw_csv)
        self.assertNotIn(pk1[2:], raw_csv)
        self.assertNotIn(pk2[2:], raw_csv)

        # 模拟 Excel 把 accounts.csv 两行颠倒顺序，再 sync_with_wallets 后应恢复对应且 Points 不错行
        with open(paths.accounts_csv, "r", encoding="utf-8-sig", newline="") as f:
            r = list(csv.DictReader(f))
        r.reverse()
        ledger.save(r)
        resynced = ledger.sync_with_wallets(entries)
        self.assertEqual(resynced[0]["WalletAddress"], a1)
        self.assertEqual(resynced[0]["Points"], "120")
        self.assertEqual(resynced[0]["InviteTodayCount"], "2")
        self.assertEqual(resynced[1]["WalletAddress"], a2)
        self.assertEqual(resynced[1]["Points"], "350")
        self.assertTrue(ledger.is_in_cooldown(resynced[1], today_str="2026-11-20"))

        # 测试 invite.txt 只追加 + 日台账 + 按月分片拉新表
        child_pk1, child_a1 = WalletKeyRing.append_invite_wallet(paths.invite_file)
        child_pk2, child_a2 = WalletKeyRing.append_invite_wallet(paths.invite_file)
        self.assertNotEqual(child_pk1, child_pk2)
        self.assertEqual(len(WalletKeyRing.load_invite_wallets(paths.invite_file)), 2)

        daily = DailyTaskLedger(paths.daily_dir, utc_date="2026-11-20")
        daily.sync_accounts(resynced)
        daily.update_status(1, "已完成", points="120", wallet_address=a1)
        daily_txt = daily.csv_path.read_text(encoding="utf-8-sig")
        self.assertNotIn(a1, daily_txt)  # 仅短摘要，不存完整地址
        self.assertIn(a1[:6], daily_txt)

        inv_ledger = ShardedInviteLedger(paths.invites_dir, month_str="2026-11")
        inv_ledger.record_or_update({"WalletAddress": child_a1, "InviterIndex": "1", "PrivateKey": "should_drop"})
        inv_raw = inv_ledger.csv_path.read_text(encoding="utf-8-sig")
        self.assertNotIn("PrivateKey", inv_raw)
        self.assertNotIn("should_drop", inv_raw)

    # 4. SolverManager 按需拉起 / 多任务租约 / 空闲自动关 / 不误杀外部实例 / 云端降级
    def test_solver_manager_lifecycle_and_single_flight(self) -> None:
        rt_file = self.root / "solver_runtime.json"
        solver_dir = self.root / "mock_solver"
        solver_dir.mkdir()
        (solver_dir / "start.js").write_text("console.log('mock');\n", encoding="utf-8")

        fake_proc = MagicMock()
        fake_proc.pid = os.getpid()  # 确保 is_pid_alive 判定存活
        fake_proc.poll.return_value = None

        cfg_a = default_solver_config()
        cfg_a["local"]["idle_shutdown_seconds"] = 0.15
        cfg_a["local"]["auto_start"] = True

        killed_pids: list[int] = []
        ready_state = {"ready": False}

        def fake_spawn(self_obj, _dir, _cmd):
            ready_state["ready"] = True
            return fake_proc

        with (
            patch.object(SolverManager, "_resolve_local_solver_dir", return_value=solver_dir),
            patch.object(SolverManager, "_build_start_command", return_value=["node", "start.js"]),
            patch.object(SolverManager, "_spawn_local_process", fake_spawn),
            patch.object(SolverManager, "is_local_ready", side_effect=lambda: ready_state["ready"]),
            patch("py_lib.solver.terminate_process_tree", side_effect=lambda pid: killed_pids.append(pid)),
        ):
            s1 = SolverManager(cfg_a, runtime_file=rt_file, watchdog_interval_seconds=0.05)
            # on_demand=True：构造不拉起
            self.assertFalse(ready_state["ready"])

            s1.ensure_local_running(wait_seconds=2)
            self.assertTrue(ready_state["ready"])

            # 第二个并发任务 s2 复用同一本地打码
            s2 = SolverManager(cfg_a, runtime_file=rt_file, watchdog_interval_seconds=10.0)
            s2.ensure_local_running(wait_seconds=2)

            # s1 退出关闭时因 s2 租约仍在，绝不能杀进程
            s1.close()
            self.assertEqual(killed_pids, [])

            # s2 退出释放最后一个租约 -> 立即关闭托管进程
            s2.close()
            self.assertEqual(killed_pids, [os.getpid()])

        # 验证空闲超时自动关闭看门狗
        killed_idle: list[int] = []
        rt_idle = self.root / "solver_idle.json"
        ready_idle = {"ready": False}

        def fake_spawn_idle(self_obj, _dir, _cmd):
            ready_idle["ready"] = True
            return fake_proc

        with (
            patch.object(SolverManager, "_resolve_local_solver_dir", return_value=solver_dir),
            patch.object(SolverManager, "_build_start_command", return_value=["node", "start.js"]),
            patch.object(SolverManager, "_spawn_local_process", fake_spawn_idle),
            patch.object(SolverManager, "is_local_ready", side_effect=lambda: ready_idle["ready"]),
            patch("py_lib.solver.terminate_process_tree", side_effect=lambda pid: killed_idle.append(pid)),
        ):
            s_watch = SolverManager(cfg_a, runtime_file=rt_idle, watchdog_interval_seconds=0.05)
            s_watch.ensure_local_running(wait_seconds=2)
            time.sleep(0.35)
            s_watch.close()
            self.assertGreaterEqual(len(killed_idle), 1)

        # 验证外部预先开启的服务不被误杀
        killed_ext: list[int] = []
        rt_ext = self.root / "solver_ext.json"
        with (
            patch.object(SolverManager, "is_local_ready", return_value=True),
            patch("py_lib.solver.terminate_process_tree", side_effect=lambda pid: killed_ext.append(pid)),
        ):
            s_ext = SolverManager(cfg_a, runtime_file=rt_ext)
            self.assertTrue(s_ext.ensure_local_running(wait_seconds=2))
            s_ext.close()
            self.assertEqual(killed_ext, [])

        # 验证云端兜底顺序与单飞 cf_clearance 缓存
        cfg_fb = default_solver_config()
        cfg_fb["providers"] = ["local", "yescaptcha"]
        cfg_fb["online"]["yescaptcha"]["api_key"] = "dummy_yes_key"
        s_fb = SolverManager(cfg_fb, runtime_file=self.root / "rt_fb.json")
        with (
            patch.object(s_fb, "ensure_local_running", return_value=False),
            patch.object(s_fb, "_solve_yescaptcha", return_value="T" * 60),
        ):
            tok = s_fb.solve_turnstile("https://app.example.com", "0x4AAAAA")
            self.assertEqual(tok, "T" * 60)
        s_fb.close()

        cf_mgr = CFSharedClearanceManager(ttl_seconds=60)
        calls = {"n": 0}
        def _fetcher():
            calls["n"] += 1
            return "cf_clear_val_1", "UA1"
        v1, _ = cf_mgr.refresh_single_flight("", _fetcher)
        v2, _ = cf_mgr.refresh_single_flight("", _fetcher)
        self.assertEqual((v1, v2, calls["n"]), ("cf_clear_val_1", "cf_clear_val_1", 1))

    # 5. BujidianMailClient 邮箱解析、脱敏、HTML 提取与唤醒降级
    def test_mail_otp_parsing_snapshot_fallback_and_wake(self) -> None:
        mfile = self.root / "emails.txt"
        mfile.write_text(
            "# comment\n"
            "alice123@example.com----Pass123456----cid1----auth1\n"
            "邮箱: bob_user@example.com  密码: Secret2\n",
            encoding="utf-8",
        )
        boxes = load_mailboxes(mfile)
        self.assertEqual(len(boxes), 2)
        self.assertEqual(boxes[0].email, "alice123@example.com")
        self.assertEqual(boxes[1].mail_password, "Secret2")
        self.assertEqual(mask_email("alice123@example.com"), "al***3@example.com")

        html_mail = "<div>Your verification code is: <b>482910</b></div><style>.n{color:123456}</style>"
        self.assertEqual(extract_verification_codes(html_mail), ["482910"])
        self.assertEqual(select_fresh_verification_code([html_mail], {"482910"}), None)
        self.assertEqual(select_fresh_verification_code([html_mail], {"111111"}), "482910")

        # 测试超时后触发 wake_mailbox 并重查拿到新码
        mcfg = default_mail_config()
        mcfg["wait_seconds"] = 0.2
        mcfg["poll_interval_seconds"] = 0.05
        mcfg["bujidian"]["web_auth"] = "mock_web_auth"
        mcfg["bujidian"]["wake_wait_seconds"] = 0.01
        client = BujidianMailClient(mcfg)
        state = {"woke": False}

        def fake_fetch(box, proxy_url=None):
            if not state["woke"]:
                return True, ["Your code below: 111222"], ""  # 旧码
            return True, ["Your code below: 999888"], ""      # 唤醒后新码

        def fake_wake(box, proxy_url=None):
            state["woke"] = True
            return True, "ok"

        with (
            patch.object(client, "fetch_mail", side_effect=fake_fetch),
            patch.object(client, "wake_mailbox", side_effect=fake_wake),
        ):
            code = client.wait_for_fresh_code(boxes[0], ignored_codes={"111222"})
        self.assertTrue(state["woke"])
        self.assertEqual(code, "999888")

    # 6. JoinCare UI 控制台样式断言（无旧 ASCII 狗/推特/免责声明）
    def test_ui_console_joincare_style_and_no_old_banner(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_banner("DemoProj", "example.com", "日常", "config/wallets.txt", 10, "direct", "UTC", "2026-11-20")
            print_menu("DemoProj", "example.com", [("1", "日常"), ("q", "退出")], "UTC", "2026-11-20")
        out = buf.getvalue()
        self.assertIn("╭", out)
        self.assertIn("╰", out)
        self.assertIn("DemoProj 批量自动化系统", out)
        self.assertNotIn("lumaogou", out)
        self.assertNotIn("免责声明", out)
        self.assertNotIn("／￣|", out)
        self.assertNotIn("\033[", out)  # StringIO 非 TTY 自动去色

    # 7. release_builder 与 2_打包发群里 安全隔离与红线拦截
    def test_release_and_share_pack_security_gates(self) -> None:
        pack_mod = importlib.import_module("2_打包发群里")
        factory = self.root / "sec_factory"
        (factory / "factory_lib").mkdir(parents=True)
        (factory / "factory_lib" / "__init__.py").write_text("", encoding="utf-8")
        (factory / "scheduler.py").write_text("print('ok')\n", encoding="utf-8")
        (factory / "mac_setup.sh").write_text("#!/bin/bash\n", encoding="utf-8")
        (factory / "config_defaults").mkdir()
        (factory / "config_defaults" / "proxy.json").write_text("{\"mode\":\"dynamic\"}", encoding="utf-8")

        proj = factory / "projects" / "v2proj"
        (proj / ".autofactory_project").parent.mkdir(parents=True)
        (proj / ".autofactory_project").write_text('{"schema":2,"lang":"py"}', encoding="utf-8")
        (proj / "main.py").write_text("print('ok')\n", encoding="utf-8")
        (proj / "app").mkdir()
        (proj / "app" / "api.py").write_text("# api\n", encoding="utf-8")
        (proj / "assets").mkdir()
        (proj / "assets" / "quiz.json").write_text('{"q":"a"}\n', encoding="utf-8")
        (proj / "config").mkdir()
        (proj / "config" / "wallets.txt").write_text("0x" + secrets.token_hex(32) + "\n", encoding="utf-8")
        (proj / "config" / "invite.txt").write_text("0x" + secrets.token_hex(32) + "\n", encoding="utf-8")
        (proj / "config" / "proxy.json").write_text('{"dynamic":{"password":"real_proxy_pw"}}\n', encoding="utf-8")
        (proj / "data" / "daily").mkdir(parents=True)
        (proj / "data" / "accounts.csv").write_text("Index,WalletAddress\n1,0x111\n", encoding="utf-8")
        (proj / "data" / "daily" / "daily_tasks_2026-11-20.csv").write_text("序号\n1\n", encoding="utf-8")

        save_projects_config(
            factory / "projects.yaml",
            {"tasks": [{"id": "v2proj", "entry": "projects/v2proj/main.py", "utc_time": "02:00"}]},
            factory_dir=factory,
        )

        # 检查 release_builder 放行 assets/ 并排除 config/* 与 data/*
        built = build_private_release(factory, self.root / "rel_out", include_secrets=False, release_id="r-v2")
        manifest_paths = {f["path"] for f in json.loads(built.manifest_path.read_text(encoding="utf-8"))["files"]}
        self.assertIn("projects/v2proj/assets/quiz.json", manifest_paths)
        self.assertNotIn("projects/v2proj/config/wallets.txt", manifest_paths)
        self.assertNotIn("projects/v2proj/config/proxy.json", manifest_paths)
        self.assertNotIn("projects/v2proj/data/accounts.csv", manifest_paths)
        self.assertNotIn("config_defaults/proxy.json", manifest_paths)

        # 检查 2_打包发群里 对敏感文本拦截
        bad_dir = self.root / "bad_audit"
        bad_dir.mkdir()
        fake_ck = "auth_" + "token=" + "real_cookie_secret_9876543210"
        fake_mail = "user01@domain.com" + "----" + "RealPwd9988"
        (bad_dir / "leak1.py").write_text(f'CK = "{fake_ck}"\n', encoding="utf-8")
        (bad_dir / "leak2.txt").write_text(f"{fake_mail}\n", encoding="utf-8")
        (bad_dir / "leak3.json").write_text('{"online":{"twocaptcha":{"api_key":"real_2cap_secret"}}}\n', encoding="utf-8")
        findings = pack_mod.security_audit_directory(bad_dir)
        joined = "\n".join(findings)
        self.assertIn("疑似X登录态Cookie", joined)
        self.assertIn("疑似邮箱账密行", joined)
        self.assertIn("JSON敏感凭证残留", joined)

        # 对 V2 正常项目打包应 0 误报，且 zip 内含脱敏 *.example.* 与 assets/quiz.json
        with patch.object(pack_mod, "DIST_DIR", self.root / "dist_out"):
            zpath = pack_mod.package_project(proj)
            self.assertTrue(zpath.is_file())
            with zipfile.ZipFile(zpath, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("v2proj/assets/quiz.json", names)
                self.assertIn("v2proj/config/proxy.example.json", names)
                self.assertIn("v2proj/data/accounts.example.csv", names)
                self.assertNotIn("v2proj/config/wallets.txt", names)
                self.assertNotIn("v2proj/config/proxy.json", names)
                self.assertNotIn("v2proj/data/accounts.csv", names)

    # 8. daily_metrics 兼容 vibe 旧格式、V2 daily/ 目录及无私钥 accounts.csv (含冷却跳过)
    def test_daily_metrics_supports_v2_daily_and_accounts_cooldown(self) -> None:
        r = self.root / "metrics_root"
        (r / "logs").mkdir(parents=True)
        # V2 按日目录项目 p_daily
        p_daily = r / "projects" / "p_daily" / "data" / "daily"
        p_daily.mkdir(parents=True)
        (p_daily / "daily_tasks_2026-11-20.csv").write_text(
            "序号,钱包摘要,状态,积分,失败原因,更新时间\n1,0x11..aa,已完成,10,,\n2,0x22..bb,跳过,0,冷却,\n",
            encoding="utf-8-sig",
        )
        # 单表模式项目 p_single
        p_single = r / "projects" / "p_single" / "data"
        p_single.mkdir(parents=True)
        (p_single / "accounts.csv").write_text(
            "Index,WalletAddress,Status,CooldownUntilUTC,SkipReason\n"
            "1,0x1111111111111111111111111111111111111111,DONE_2026-11-20,,\n"
            "2,0x2222222222222222222222222222222222222222,,2026-11-25,\n"
            "3,0x3333333333333333333333333333333333333333,FAILED_2026-11-20,,\n",
            encoding="utf-8-sig",
        )
        tasks = [
            {"id": "p_daily", "name": "日切项目", "enabled": True, "archived": False},
            {"id": "p_single", "name": "单表项目", "enabled": True, "archived": False},
        ]
        rep = build_daily_report(r, tasks, {"utc_date": "2026-11-20", "runs": {}}, utc_date="2026-11-20")
        by_id = {p["id"]: p for p in rep["projects"]}
        self.assertEqual(by_id["p_daily"]["total"], 2)
        self.assertEqual(by_id["p_daily"]["success"], 1)
        self.assertEqual(by_id["p_daily"]["skipped"], 1)

        self.assertEqual(by_id["p_single"]["total"], 3)
        self.assertEqual(by_id["p_single"]["success"], 1)
        self.assertEqual(by_id["p_single"]["skipped"], 1)  # 冷却计入 skipped 而非 failed
        self.assertEqual(by_id["p_single"]["failed"], 1)
        self.assertIn("2026-11-20", rep["available_dates"])
        self.assertNotIn("0x111111", json.dumps(rep, ensure_ascii=False))

    # 9. 端到端新建 Py/Js V2 项目、运行 preflight/--auto 与打包审计 + 3_升级守卫验证
    def test_e2e_create_run_pack_and_upgrade_guard(self) -> None:
        create_mod = importlib.import_module("1_新建项目")
        pack_mod = importlib.import_module("2_打包发群里")
        upg_mod = importlib.import_module("3_升级所有项目底座")

        ws = self.root / "ws"
        ws.mkdir()
        yaml_p = ws / "projects.yaml"
        yaml_p.write_text("timezone: 'UTC'\ndaily_report_utc: '12:00'\nwebhook_url: ''\ntasks: []\n", encoding="utf-8")

        with (
            patch.object(create_mod, "FACTORY_DIR", ws),
            patch.object(create_mod, "PROJECTS_DIR", ws / "projects"),
            patch.object(create_mod, "PROJECTS_YAML", yaml_p),
            patch.object(pack_mod, "DIST_DIR", self.root / "e2e_dist"),
        ):
            py_dir = create_mod.create_project("demo_py", "py", "03:00", True)
            js_dir = create_mod.create_project("demo_js", "js", "04:00", True)

            # 确认 V2 正式测试目录与 _dev 本地研发隔离目录均已生成
            for p_dir in (py_dir, js_dir):
                self.assertTrue((p_dir / "test").is_dir())
                self.assertTrue((p_dir / "_dev" / "captures").is_dir())
                self.assertTrue((p_dir / "_dev" / "test_files").is_dir())
                self.assertTrue((p_dir / "_dev" / "captures" / "README.md").is_file())
                self.assertTrue((p_dir / "_dev" / "test_files" / "README.md").is_file())

            # 确认 .command 纯 LF
            for cmd_f in (py_dir / "启动_Mac.command", js_dir / "启动_Mac.command"):
                self.assertNotIn(b"\r\n", cmd_f.read_bytes())

            # 运行 Py 模板 preflight 与 daily
            r_pre = subprocess.run(
                [sys.executable, "main.py", "--auto", "--action", "preflight"],
                cwd=str(py_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
            )
            self.assertEqual(r_pre.returncode, 0, r_pre.stderr)
            r_run = subprocess.run(
                [sys.executable, "main.py", "--auto", "--action", "daily"],
                cwd=str(py_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
            )
            self.assertEqual(r_run.returncode, 0, r_run.stderr)
            self.assertIn("[AUTO_SUMMARY]", r_run.stdout)

            # 运行 JS 模板 preflight 与 once
            node_bin = _find_node_binary()
            self.assertIsNotNone(node_bin, "未在本机探测到 node 可执行文件，无法验证 JS 模板")
            assert node_bin is not None
            r_js_pre = subprocess.run(
                [node_bin, "index.js", "--once", "--action", "preflight"],
                cwd=str(js_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
            )
            self.assertEqual(r_js_pre.returncode, 0, r_js_pre.stderr)
            r_js_run = subprocess.run(
                [node_bin, "index.js", "--once", "--action", "daily"],
                cwd=str(js_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
            )
            self.assertEqual(r_js_run.returncode, 0, r_js_run.stderr)
            self.assertIn("[AUTO_SUMMARY]", r_js_run.stdout)

            # 对新建 Py/Js 模板打包做红线审计（必须 0 误报）
            z_py = pack_mod.package_project(py_dir)
            z_js = pack_mod.package_project(js_dir)
            self.assertTrue(z_py.is_file() and z_js.is_file())

            # 测试 3_升级所有项目底座 跳过模拟 vibe_testnet 外部项目
            custom_proj = ws / "projects" / "custom_ext"
            (custom_proj / "lib").mkdir(parents=True)
            sentinel = custom_proj / "lib" / "paths.py"
            sentinel.write_text("# custom external paths\n", encoding="utf-8")

            py_n, js_n = upg_mod.upgrade_all(
                projects_dir=ws / "projects",
                tpl_py_lib=self.root / "_dummy_tpl_py_lib",
                tpl_js_dir=self.root / "_dummy_tpl_js",
            )
            self.assertEqual((py_n, js_n), (1, 1))
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "# custom external paths\n")

    # 10. _dev/captures 与 _dev/test_files 在三道门禁中强制隔离，同时保留正式 test/
    def test_dev_captures_and_test_files_isolation_gates(self) -> None:
        pack_mod = importlib.import_module("2_打包发群里")

        factory = self.root / "dev_gate_factory"
        (factory / "factory_lib").mkdir(parents=True)
        (factory / "factory_lib" / "__init__.py").write_text("", encoding="utf-8")
        (factory / "scheduler.py").write_text("print('ok')\n", encoding="utf-8")
        (factory / "mac_setup.sh").write_text("#!/bin/bash\n", encoding="utf-8")

        proj = factory / "projects" / "iso_proj"
        (proj / "app").mkdir(parents=True)
        (proj / "test").mkdir(parents=True)
        (proj / "_dev" / "captures").mkdir(parents=True)
        (proj / "_dev" / "test_files").mkdir(parents=True)
        (proj / ".autofactory_project").write_text('{"schema":2,"lang":"py"}', encoding="utf-8")
        (proj / "main.py").write_text("print('ok')\n", encoding="utf-8")
        (proj / "app" / "api.py").write_text("# api\n", encoding="utf-8")
        (proj / "test" / "test_unit.py").write_text("assert 1 + 1 == 2\n", encoding="utf-8")

        fake_secret = "0x" + secrets.token_hex(32)
        fake_ck_dev = "auth_" + "token=" + "real_cookie_secret_9876543210"
        (proj / "_dev" / "captures" / "site.har").write_text(
            json.dumps({"cookie": fake_ck_dev}) + "\n", encoding="utf-8"
        )
        (proj / "_dev" / "captures" / "api_dump.json").write_text(
            json.dumps({"private_key": fake_secret, "api_key": "real_live_key_999999"}),
            encoding="utf-8",
        )
        (proj / "_dev" / "captures" / "notes.md").write_text("# 抓包分析笔记\n", encoding="utf-8")
        (proj / "_dev" / "test_files" / "probe_api.py").write_text(
            f'PK = "{fake_secret}"\nCK = "{fake_ck_dev}"\n',
            encoding="utf-8",
        )
        (proj / "_dev" / "test_files" / "response.html").write_text("<html>debug</html>\n", encoding="utf-8")

        save_projects_config(
            factory / "projects.yaml",
            {"tasks": [{"id": "iso_proj", "entry": "projects/iso_proj/main.py", "utc_time": "02:00"}]},
            factory_dir=factory,
        )

        # 1) Mac 不可变发布门禁：保留 test/，彻底排除 _dev/
        built = build_private_release(factory, self.root / "rel_dev_out", include_secrets=False, release_id="r-dev")
        manifest_paths = {f["path"] for f in json.loads(built.manifest_path.read_text(encoding="utf-8"))["files"]}
        self.assertIn("projects/iso_proj/test/test_unit.py", manifest_paths)
        self.assertFalse(any("/_dev/" in p or p.startswith("_dev/") for p in manifest_paths), manifest_paths)

        # 2) 群发脱敏打包门禁：含真实私钥/Cookie 的 _dev/ 被排除且 0 误报
        with patch.object(pack_mod, "DIST_DIR", self.root / "dist_dev_out"):
            zpath = pack_mod.package_project(proj)
            self.assertTrue(zpath.is_file())
            with zipfile.ZipFile(zpath, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("iso_proj/test/test_unit.py", names)
                self.assertFalse(any("/_dev/" in n for n in names), names)

        # 3) .gitignore 门禁：确保忽略 projects/*/_dev/
        gi_text = (FACTORY_DIR / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("projects/*/_dev/", gi_text)

    # 11. Python 通用底座：跨段代理步长、live_clash_ports 自动探测、Retry-After 精确解析、无头 Chrome UA 元数据
    def test_py_core_lib_resilience_and_stealth_helpers(self) -> None:
        import math

        # 1) 默认 proxy.json 模板对齐 7000-7195 + generate_204 + ports_file
        pcfg = default_proxy_config()
        self.assertEqual(pcfg["local_pool"]["ports"], "7000-7195")
        self.assertEqual(pcfg["local_pool"]["probe_url"], "http://www.gstatic.com/generate_204")
        self.assertIn("ports_file", pcfg["local_pool"])

        # 2) 黄金比例跨段步长：72 端口池连续 21 个坏端口一步跳出，且与池长度互质
        stride = choose_fallback_stride(72)
        self.assertEqual(math.gcd(stride, 72), 1)
        self.assertGreater(stride, 21)
        self.assertEqual(choose_fallback_stride(2), 1)

        # 3) ProxyRuntime 自动探测 AUTO_FACTORY_SHARED_DIR/live_clash_ports.json 与跨段 rotate
        shared = self.root / "mac_shared"
        proj_shared = shared / "projects" / "demo_stride"
        proj_shared.mkdir(parents=True)
        ports_72 = list(range(7000, 7072))
        (shared / "live_clash_ports.json").write_text(
            json.dumps({"ports": ports_72}, ensure_ascii=False), encoding="utf-8"
        )
        proj_dir = self.root / "stride_proj"
        proj_dir.mkdir()
        with patch.dict(os.environ, {"AUTO_FACTORY_SHARED_DIR": str(proj_shared)}, clear=False):
            os.environ.pop("LOCAL_POOL_PORTS_FILE", None)
            rt = ProxyRuntime(
                proj_dir,
                config_dict={
                    "mode": "local_pool",
                    "local_pool": {
                        "host": "127.0.0.1",
                        "ports": "7000-7005",
                        "check_ports": False,
                        "probe_egress": False,
                    },
                },
            )
            first_url = rt.get_proxy_url(1)
            self.assertEqual(first_url, "http://127.0.0.1:7000")
            # 模拟前 21 个端口（7000..7020）全部异常冷却，rotate(1) 应跨段一步跳出坏段
            rotated_url = rt.rotate(1)
            self.assertIsNotNone(rotated_url)
            rotated_port = int(str(rotated_url).rsplit(":", 1)[-1])
            self.assertEqual(rotated_port, 7000 + stride)
            self.assertGreater(rotated_port, 7020)

        # 4) parse_retry_after_ms：支持秒、毫秒头、HTTP-Date、reset-after 与钳位
        fixed_now = 1_700_000_000.0
        self.assertEqual(parse_retry_after_ms({"Retry-After": "12"}, now_ts=fixed_now), 12000)
        self.assertEqual(parse_retry_after_ms({"retry-after-ms": "750"}, now_ts=fixed_now), 750)
        self.assertEqual(parse_retry_after_ms({"x-ratelimit-reset-after": "4.5"}, now_ts=fixed_now), 4500)
        # HTTP-Date: fixed_now + 25 秒
        from email.utils import formatdate

        future_http_date = formatdate(fixed_now + 25.0, usegmt=True)
        self.assertEqual(parse_retry_after_ms({"Retry-After": future_http_date}, now_ts=fixed_now), 25000)
        self.assertEqual(parse_retry_after_ms(999, now_ts=fixed_now), 120000)
        self.assertEqual(parse_retry_after_ms(0.05, now_ts=fixed_now), 200)
        self.assertIsNone(parse_retry_after_ms(formatdate(fixed_now - 10.0, usegmt=True), now_ts=fixed_now))

        # 5) build_chrome_ua_override：彻底清除 HeadlessChrome 并生成完整 Client Hints 元数据
        ov = build_chrome_ua_override(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) HeadlessChrome/135.0.7049.95 Safari/537.36",
            language="en-US",
            arch="arm",
        )
        self.assertNotIn("Headless", ov["userAgent"])
        self.assertIn("Chrome/135.0.7049.95", ov["userAgent"])
        meta = ov["userAgentMetadata"]
        self.assertEqual(meta["platform"], "macOS")
        self.assertEqual(meta["architecture"], "arm")
        self.assertEqual(meta["fullVersion"], "135.0.7049.95")
        brand_names = [b["brand"] for b in meta["brands"]]
        self.assertIn("Google Chrome", brand_names)
        self.assertIn("Chromium", brand_names)
        self.assertFalse(any("Headless" in b for b in brand_names))

    # 12. Node.js 通用底座：跨段步长、Retry-After 解析、非幂等写禁盲重放、无头 Chrome 覆写
    def test_js_core_lib_resilience_and_stealth_helpers(self) -> None:
        node_bin = _find_node_binary()
        self.assertIsNotNone(node_bin, "未在本机探测到 node 可执行文件")
        assert node_bin is not None

        tpl_js = FACTORY_DIR / "templates" / "js_project"
        js_code = r"""
const assert = require("assert");
const Module = require("module");
const path = require("path");
const fs = require("fs");

let impitCalls = 0;
class FakeImpit {
  async fetch() {
    impitCalls += 1;
    throw new Error("ETIMEDOUT simulated write timeout");
  }
}

const origLoad = Module._load;
Module._load = function (request, parent, isMain) {
  if (request === "impit") return { Impit: FakeImpit };
  if (request === "https-proxy-agent") return { HttpsProxyAgent: class {} };
  if (request === "socks-proxy-agent") return { SocksProxyAgent: class {} };
  if (request === "axios") return { get: async () => ({ data: {} }) };
  return origLoad.apply(this, arguments);
};

const tplDir = process.env.TPL_JS_DIR;
const { defaultProxyConfig } = require(path.join(tplDir, "core/configLoader.js"));
const HttpClient = require(path.join(tplDir, "core/HttpClient.js"));
const ProxyManager = require(path.join(tplDir, "core/ProxyManager.js"));
const { buildChromeUaOverride } = require(path.join(tplDir, "utils/cdp-login.js"));

(async () => {
  // 1) configLoader 默认代理配置
  const pcfg = defaultProxyConfig();
  assert.strictEqual(pcfg.local_pool.ports, "7000-7195");
  assert.strictEqual(pcfg.local_pool.probe_url, "http://www.gstatic.com/generate_204");
  assert.strictEqual(pcfg.local_pool.ports_file, "");

  // 2) ProxyManager 跨段步长与 live_clash_ports.json 自动探测
  const stride = ProxyManager.chooseFallbackStride(72);
  assert.ok(stride > 21 && stride < 72, "stride should escape 21 bad nodes: " + stride);
  const loaded = ProxyManager.loadLivePortsFile("");
  assert.deepStrictEqual(loaded.ports.slice(0, 3), [7000, 7001, 7002]);
  assert.strictEqual(loaded.ports.length, 72);

  // 3) HttpClient.parseRetryAfterMs 支持秒/毫秒/HTTP-Date/bigint/钳位
  const nowMs = 1700000000000;
  assert.strictEqual(HttpClient.parseRetryAfterMs({ "retry-after-ms": "650" }, nowMs), 650);
  assert.strictEqual(HttpClient.parseRetryAfterMs({ "Retry-After": "9" }, nowMs), 9000);
  assert.strictEqual(
    HttpClient.parseRetryAfterMs({ "Retry-After": new Date(nowMs + 18000).toUTCString() }, nowMs),
    18000
  );
  assert.strictEqual(HttpClient.parseRetryAfterMs({ retryAfterMs: 4200n }, nowMs), 4200);
  assert.strictEqual(HttpClient.parseRetryAfterMs({ "x-ratelimit-reset-after": "3.5" }, nowMs), 3500);
  assert.strictEqual(HttpClient.parseRetryAfterMs(999, nowMs), 120000);
  assert.strictEqual(HttpClient.parseRetryAfterMs(0.01, nowMs), 200);

  // 4) 非幂等写操作传 allowNetworkRetry: false 时遇网络超时严禁重放
  const client = new HttpClient();
  impitCalls = 0;
  const res = await client.request("https://example.invalid/order", "POST", { a: 1 }, { retries: 4, allowNetworkRetry: false });
  assert.strictEqual(res.success, false);
  assert.strictEqual(impitCalls, 1, "allowNetworkRetry=false 必须仅发送 1 次不盲重放");

  // 5) buildChromeUaOverride 清除 HeadlessChrome
  const ov = buildChromeUaOverride(
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/136.0.7103.49 Safari/537.36"
  );
  assert.ok(!/Headless/i.test(ov.userAgent));
  assert.strictEqual(ov.userAgentMetadata.platform, "Windows");
  assert.strictEqual(ov.userAgentMetadata.fullVersion, "136.0.7103.49");
  assert.ok(ov.userAgentMetadata.brands.some((b) => b.brand === "Google Chrome" && b.version === "136"));
  console.log("JS_CORE_LIB_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
        shared = self.root / "js_mac_shared"
        proj_shared = shared / "projects" / "demo_js_stride"
        proj_shared.mkdir(parents=True)
        (shared / "live_clash_ports.json").write_text(
            json.dumps({"ports": list(range(7000, 7072))}), encoding="utf-8"
        )
        env = dict(os.environ)
        env["TPL_JS_DIR"] = str(tpl_js)
        env["AUTO_FACTORY_SHARED_DIR"] = str(proj_shared)
        env.pop("LOCAL_POOL_PORTS_FILE", None)

        proc = subprocess.run(
            [node_bin, "-e", js_code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}")
        self.assertIn("JS_CORE_LIB_OK", proc.stdout)

    # 13. Privy/OAuth 底座、防占位符覆盖、非继承敏感文件、模板预跳过与 CDP 升序排序
    def test_privy_vault_template_preskip_and_cdp_sort(self) -> None:
        import base64

        # 1) default_project_config 不再含假域名 example.com，且 accounts.txt/sessions.json 禁止继承
        dcfg = default_project_config()
        self.assertEqual(dcfg["project"]["domain"], "")
        self.assertEqual(dcfg["project"]["base_url"], "")
        self.assertEqual(dcfg["project"]["frontend_url"], "")

        paths = ProjectPaths(self.root / "privy_proj")
        self.assertEqual(paths.accounts_file, (self.root / "privy_proj").resolve() / "config" / "accounts.txt")
        self.assertEqual(paths.sessions_vault_file, (self.root / "privy_proj").resolve() / "config" / "sessions.json")
        for secret_file in ("accounts.txt", "sessions.json"):
            with self.assertRaises(ValueError):
                load_merged_json(secret_file, dict, paths)

        # 2) PrivySessionVault JWT 过期判断、refresh_token 清洗与原子轮换落盘
        self.assertEqual(
            clean_refresh_token('privy-refresh-token="rtok_1234567890abcdef"; Path=/'),
            "rtok_1234567890abcdef",
        )
        hdr = base64.urlsafe_b64encode(b'{"alg":"ES256"}').decode().rstrip("=")
        pl_fresh = base64.urlsafe_b64encode(
            json.dumps({"exp": int(time.time()) + 3600}).encode()
        ).decode().rstrip("=")
        pl_exp = base64.urlsafe_b64encode(
            json.dumps({"exp": int(time.time()) - 60}).encode()
        ).decode().rstrip("=")
        jwt_fresh = f"{hdr}.{pl_fresh}.sig"
        jwt_exp = f"{hdr}.{pl_exp}.sig"
        self.assertTrue(is_jwt_fresh(jwt_fresh))
        self.assertFalse(is_jwt_fresh(jwt_exp))
        self.assertIn("exp", decode_jwt_payload(jwt_fresh))

        vault = PrivySessionVault(paths.sessions_vault_file)
        ca1 = vault.get_or_create_ca_id("privy:abc123")
        self.assertEqual(vault.get_or_create_ca_id("privy:abc123"), ca1)
        vault.update("privy:abc123", refresh_token="rt_new_1234567890abcdef", access_token=jwt_fresh)
        reloaded = PrivySessionVault(paths.sessions_vault_file).get("privy:abc123")
        self.assertEqual(reloaded["refresh_token"], "rt_new_1234567890abcdef")
        self.assertEqual(reloaded["access_token"], jwt_fresh)

        # 3) Python 模板 main.py 导出 SUPPORTED_ACTIONS 与 isatty 防线；workflow.py 含入池前预跳过与熔断记 failed
        tpl_main = (FACTORY_DIR / "templates" / "py_project" / "main.py").read_text(encoding="utf-8")
        self.assertIn("SUPPORTED_ACTIONS", tpl_main)
        self.assertIn("isatty()", tpl_main)
        tpl_wf = (FACTORY_DIR / "templates" / "py_project" / "app" / "workflow.py").read_text(encoding="utf-8")
        self.assertIn("_should_preskip", tpl_wf)
        self.assertIn("active_indices", tpl_wf)
        self.assertIn("代理连续熔断保护", tpl_wf)

        # 4) 模板 tools/import_from_cdp.py 按 chrome_<N> 数值升序排齐落盘
        spec = importlib.util.spec_from_file_location(
            "tpl_import_cdp", FACTORY_DIR / "templates" / "py_project" / "tools" / "import_from_cdp.py"
        )
        assert spec and spec.loader
        cdp_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cdp_mod)
        sorted_lines = cdp_mod.sort_account_lines(["chrome_10|t10", "chrome_2|t2", "chrome_1|t1", "custom|tc"])
        self.assertEqual(sorted_lines, ["chrome_1|t1", "chrome_2|t2", "chrome_10|t10", "custom|tc"])


if __name__ == "__main__":
    unittest.main()
