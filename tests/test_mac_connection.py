# -*- coding: utf-8 -*-
"""factory_lib.mac_connection 配置校验与 SSH 参数构造单元测试。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from factory_lib.mac_connection import (
    MacConnection,
    ensure_ed25519_key,
    load_mac_connection,
    ssh_base_args,
)


class _DummyRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], **kwargs):
        self.calls.append(list(cmd))
        # 模拟生成公钥文件
        if cmd[0] == "ssh-keygen":
            out_path = Path(cmd[cmd.index("-f") + 1])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text("PRIVATE", encoding="utf-8")
            out_path.with_suffix(".pub").write_text("ssh-ed25519 AAAA dummy@win\n", encoding="utf-8")
        class _Res:
            returncode = 0
            stdout = ""
            stderr = ""
        return _Res()


class MacConnectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.path = self.root / "mac_connection.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_conn(self, **overrides) -> Path:
        data = {"mac_host": "192.0.2.10", "mac_user": "macuser", "mac_port": 22, "root_dir": "~/auto-factory"}
        data.update(overrides)
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return self.path

    def test_rejects_shell_metacharacters_in_remote_root(self) -> None:
        self._write_conn(root_dir="~/auto-factory; rm -rf x")
        with self.assertRaisesRegex(ValueError, "root_dir"):
            load_mac_connection(self.path)

        self._write_conn(root_dir="~/../escape")
        with self.assertRaisesRegex(ValueError, "root_dir"):
            load_mac_connection(self.path)

    def test_supports_legacy_mac_repo_dir_and_normalizes_allowlist(self) -> None:
        self.path.write_text(
            json.dumps(
                {
                    "mac_host": "192.0.2.10",
                    "mac_user": "macuser",
                    "mac_port": 22,
                    "mac_repo_dir": "~/auto-factory",
                    "secret_allowlist": ["projects\\demo\\accounts.csv"],
                }
            ),
            encoding="utf-8",
        )
        conn = load_mac_connection(self.path)
        self.assertEqual(conn.root_dir, "~/auto-factory")
        self.assertFalse(conn.sync_secret_files)
        self.assertEqual(conn.secret_allowlist, ("projects/demo/accounts.csv",))

    def test_builds_ssh_args_without_shell_joining(self) -> None:
        conn = MacConnection("mac.local", "runner", 22, "~/auto-factory", False, ())
        args = ssh_base_args(conn)
        self.assertEqual(args[:4], ["ssh", "-p", "22", "-o"])
        self.assertEqual(args[-1], "runner@mac.local")

    def test_missing_key_invokes_ssh_keygen_once(self) -> None:
        ssh_dir = self.root / ".ssh"
        runner = _DummyRunner()
        key = ensure_ed25519_key(ssh_dir, runner=runner)
        self.assertEqual(key.name, "id_ed25519")
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(runner.calls[0][:3], ["ssh-keygen", "-t", "ed25519"])
        # 第二次存在时不重复调用
        ensure_ed25519_key(ssh_dir, runner=runner)
        self.assertEqual(len(runner.calls), 1)


if __name__ == "__main__":
    unittest.main()
