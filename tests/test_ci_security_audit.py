# -*- coding: utf-8 -*-
"""验证共创仓库 CI 安全防泄露守门员 (scripts/ci_security_audit.py) 的拦截能力与零误报。"""
from __future__ import annotations

import importlib.util
import secrets
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_audit_mod():
    spec = importlib.util.spec_from_file_location(
        "ci_security_audit_under_test", REPO_ROOT / "scripts" / "ci_security_audit.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class CiSecurityAuditTests(unittest.TestCase):
    def test_current_repository_passes_zero_findings(self) -> None:
        mod = _load_audit_mod()
        errors = mod.audit_repository(REPO_ROOT)
        self.assertEqual(errors, [], f"当前仓库触发审计告警: {errors}")

    def test_blocks_secrets_forbidden_files_dev_and_crlf_shell(self) -> None:
        mod = _load_audit_mod()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "mac_connection.json").write_text('{"mac_host":"192.0.2.1"}\n', encoding="utf-8")
            (root / "hub" / "data").mkdir(parents=True)
            (root / "hub" / "data" / "hub.db").write_bytes(b"db")
            (root / "projects" / "demo" / "_dev" / "captures").mkdir(parents=True)
            (root / "projects" / "demo" / "_dev" / "captures" / "raw.json").write_text("{}", encoding="utf-8")
            (root / "bad.sh").write_bytes(b"#!/usr/bin/env bash\r\necho hi\r\n")
            fake_pk = "0x" + secrets.token_hex(32)
            (root / "leak.py").write_text(f'PK = "{fake_pk}"\n', encoding="utf-8")

            errs = "\n".join(mod.audit_repository(root))
            self.assertIn("mac_connection.json", errs)
            self.assertIn("hub/data", errs)
            self.assertIn("_dev", errs)
            self.assertIn("line_ending", errs)
            self.assertIn("hex64_secret", errs)


if __name__ == "__main__":
    unittest.main()
