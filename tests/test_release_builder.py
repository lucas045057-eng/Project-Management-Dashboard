# -*- coding: utf-8 -*-
"""factory_lib.release_builder 不可变发布包与清单单元测试。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from factory_lib.projects_config import save_projects_config
from factory_lib.release_builder import build_private_release


class ReleaseBuilderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.factory = self.root / "factory"
        self.factory.mkdir()
        (self.factory / "scheduler.py").write_text("print('ok')\n", encoding="utf-8")
        (self.factory / "mac_setup.sh").write_text("#!/bin/bash\n", encoding="utf-8")
        (self.factory / "factory_lib").mkdir()
        (self.factory / "factory_lib" / "__init__.py").write_text("", encoding="utf-8")
        (self.factory / "core_lib").mkdir()
        (self.factory / "core_lib" / "helper.py").write_text("x = 1\n", encoding="utf-8")
        (self.factory / "core_lib" / "vault_整合遗产库").mkdir()
        (self.factory / "core_lib" / "vault_整合遗产库" / "legacy.py").write_text("y = 2\n", encoding="utf-8")
        (self.factory / "templates").mkdir()
        (self.factory / "logs").mkdir()
        (self.factory / "logs" / "debug.log").write_text("noise", encoding="utf-8")

        proj_a = self.factory / "projects" / "a"
        proj_a.mkdir(parents=True)
        (proj_a / "main.py").write_text("print('run')\n", encoding="utf-8")
        (proj_a / "accounts.示例.csv").write_text("PrivateKey\n", encoding="utf-8")
        (proj_a / "accounts.csv").write_text("0xSECRET\n", encoding="utf-8")
        (proj_a / "node_modules").mkdir()
        (proj_a / "node_modules" / "pkg.js").write_text("x", encoding="utf-8")
        (proj_a / "capture.har").write_text("har", encoding="utf-8")

        save_projects_config(
            self.factory / "projects.yaml",
            {"tasks": [{"id": "a", "entry": "projects/a/main.py", "utc_time": "02:00"}]},
            factory_dir=self.factory,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_manifest_hashes_files_and_excludes_runtime_junk(self) -> None:
        out = self.root / "out1"
        built = build_private_release(self.factory, out, include_secrets=False, secret_allowlist=(), release_id="r-test")
        manifest = json.loads(built.manifest_path.read_text(encoding="utf-8"))
        paths = {f["path"] for f in manifest["files"]}
        self.assertIn("scheduler.py", paths)
        self.assertIn("projects/a/main.py", paths)
        self.assertIn("projects/a/accounts.示例.csv", paths)
        self.assertNotIn("logs/debug.log", paths)
        self.assertNotIn("projects/a/accounts.csv", paths)
        self.assertNotIn("projects/a/capture.har", paths)
        self.assertNotIn("projects/a/node_modules/pkg.js", paths)
        self.assertNotIn("core_lib/vault_整合遗产库/legacy.py", paths)
        self.assertRegex(manifest["files"][0]["sha256"], r"^[0-9a-f]{64}$")
        self.assertTrue(built.archive_path.exists())

    def test_secrets_require_flag_and_allowlist(self) -> None:
        without = build_private_release(
            self.factory, self.root / "o1", include_secrets=False, secret_allowlist=["projects/a/accounts.csv"], release_id="r1"
        )
        with_secrets = build_private_release(
            self.factory, self.root / "o2", include_secrets=True, secret_allowlist=["projects/a/accounts.csv"], release_id="r2"
        )
        self.assertFalse((without.root / "_secrets/projects/a/accounts.csv").exists())
        self.assertTrue((with_secrets.root / "_secrets/projects/a/accounts.csv").exists())

    def test_missing_secret_never_creates_delete_instruction(self) -> None:
        built = build_private_release(
            self.factory, self.root / "o3", include_secrets=True, secret_allowlist=["projects/a/missing.env"], release_id="r3"
        )
        manifest = json.loads(built.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["secrets"]["delete"], [])
        self.assertEqual(manifest["secrets"]["included"], [])

    def test_deterministic_release_hashes(self) -> None:
        b1 = build_private_release(self.factory, self.root / "d1", False, (), release_id="r-det")
        b2 = build_private_release(self.factory, self.root / "d2", False, (), release_id="r-det")
        m1 = json.loads(b1.manifest_path.read_text(encoding="utf-8"))
        m2 = json.loads(b2.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(m1["files"], m2["files"])

    def test_partial_only_projects_filters_code_and_secrets(self) -> None:
        proj_b = self.factory / "projects" / "b"
        proj_b.mkdir(parents=True)
        (proj_b / "main.py").write_text("print('run b')\n", encoding="utf-8")
        (proj_b / "accounts.csv").write_text("0xSECRET_B\n", encoding="utf-8")

        built = build_private_release(
            self.factory,
            self.root / "o-partial",
            include_secrets=True,
            secret_allowlist=["projects/a/accounts.csv", "projects/b/accounts.csv"],
            release_id="r-partial",
            only_projects=["b"],
        )
        manifest = json.loads(built.manifest_path.read_text(encoding="utf-8"))
        paths = {f["path"] for f in manifest["files"]}
        self.assertEqual(manifest["deploy_mode"], "partial")
        self.assertEqual(manifest["selected_projects"], ["b"])
        self.assertIn("projects/b/main.py", paths)
        self.assertNotIn("projects/a/main.py", paths)
        secret_paths = {s["path"] for s in manifest["secrets"]["included"]}
        self.assertEqual(secret_paths, {"projects/b/accounts.csv"})

    def test_partial_unknown_project_raises(self) -> None:
        with self.assertRaises(ValueError):
            build_private_release(
                self.factory,
                self.root / "o-bad",
                include_secrets=False,
                secret_allowlist=(),
                release_id="r-bad",
                only_projects=["nonexistent_proj"],
            )


if __name__ == "__main__":
    unittest.main()
