# -*- coding: utf-8 -*-
"""确定性模拟远端 Mac 原子发布环境与 SSH 执行器（支持 Windows 离线跑全部发布/回滚测试）。"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

BUSY_EXIT_CODE = 75


@dataclass
class FakeProcessResult:
    returncode: int
    stdout: bytes = b""
    stderr: bytes = b""


class FakeMacRemote:
    """模拟 Mac 上的 ~/auto-factory 目录、incoming/releases/shared、current/previous 指针及活跃锁。"""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.root = self.base_dir / "mac_root"
        self.incoming = self.root / "incoming"
        self.releases = self.root / "releases"
        self.shared = self.root / "shared"
        self.outside_sentinel = self.base_dir / "outside_sentinel.txt"
        self.outside_sentinel.write_text("DO_NOT_DELETE", encoding="utf-8")

        for d in (self.incoming, self.releases, self.shared / "logs", self.shared / "scheduler", self.shared / "projects"):
            d.mkdir(parents=True, exist_ok=True)

        self._current: Optional[str] = None
        self._previous: Optional[str] = None

    @property
    def outside_sentinel_deleted(self) -> bool:
        return not self.outside_sentinel.exists()

    def current_target(self) -> str:
        return f"releases/{self._current}" if self._current else "not-installed"

    def current_release(self) -> Optional[str]:
        return self._current

    def current_path(self, rel: str) -> Path:
        if not self._current:
            raise RuntimeError("current not installed")
        return self.releases / self._current / rel

    def release_names(self) -> set[str]:
        return {p.name for p in self.releases.iterdir() if p.is_dir()}

    def seed_current(self, release_id: str) -> None:
        rel_dir = self.releases / release_id
        rel_dir.mkdir(parents=True, exist_ok=True)
        (rel_dir / "scheduler.py").write_text("print('old')\n", encoding="utf-8")
        self._current = release_id

    def seed_releases(self, ids: list[str]) -> None:
        for idx, rid in enumerate(ids):
            d = self.releases / rid
            d.mkdir(parents=True, exist_ok=True)
            # 按列表顺序赋予递增时间戳便于验证保留最新 3 个
            ts = 1_700_000_000 + idx * 10
            os.utime(d, (ts, ts))

    def point(self, slot: str, release_id: str) -> None:
        if slot == "current":
            self._current = release_id
        elif slot == "previous":
            self._previous = release_id

    def seed_incoming(self, release_id: str, complete: bool = True) -> None:
        inc = self.incoming / release_id
        inc.mkdir(parents=True, exist_ok=True)
        if complete:
            (inc / "manifest.json").write_text('{"files": []}', encoding="utf-8")

    def write_active_release(self, release_id: str, pid: int) -> None:
        marker = self.shared / "scheduler/active_task.json"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({"pid": pid, "release_id": release_id, "task_id": "job"}), encoding="utf-8")

    def _is_pid_alive(self, pid: int) -> bool:
        if pid <= 0:
            return False
        if pid == os.getpid():
            return True
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def activate(self, release_id: str, wait_seconds: int = 0, health_rc: int = 0) -> FakeProcessResult:
        marker = self.shared / "scheduler/active_task.json"
        if marker.exists():
            data = json.loads(marker.read_text(encoding="utf-8"))
            if self._is_pid_alive(int(data.get("pid", 0))) and wait_seconds == 0:
                return FakeProcessResult(BUSY_EXIT_CODE, stderr=b"active task busy")

        inc = self.incoming / release_id
        manifest_file = inc / "manifest.json"
        archive_file = inc / "release.tar.gz"
        if not manifest_file.exists() or not archive_file.exists():
            return FakeProcessResult(1, stderr=b"incomplete incoming release")

        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        rel_dir = self.releases / release_id
        if rel_dir.exists():
            shutil.rmtree(rel_dir)
        rel_dir.mkdir(parents=True, exist_ok=True)

        try:
            with tarfile.open(archive_file, "r:gz") as tf:
                tf.extractall(rel_dir, filter="data")
            for item in manifest.get("files", []):
                fp = rel_dir / item["path"]
                if not fp.is_file() or fp.stat().st_size != item["size"]:
                    raise ValueError(f"size mismatch: {item['path']}")
                digest = hashlib.sha256(fp.read_bytes()).hexdigest()
                if digest != item["sha256"]:
                    raise ValueError(f"hash mismatch: {item['path']}")
        except Exception as exc:
            shutil.rmtree(rel_dir, ignore_errors=True)
            return FakeProcessResult(1, stderr=str(exc).encode("utf-8"))

        old = self._current
        if old and old != release_id:
            self._previous = old
        self._current = release_id

        if health_rc != 0:
            if old:
                self._current = old
            return FakeProcessResult(health_rc, stderr=b"health check failed, rolled back")

        shutil.rmtree(inc, ignore_errors=True)
        self.cleanup(keep=3)
        return FakeProcessResult(0, stdout=f"activated {release_id}".encode("utf-8"))

    def install_valid_release(self, release_id: str, health_rc: int = 0) -> FakeProcessResult:
        inc = self.incoming / release_id
        inc.mkdir(parents=True, exist_ok=True)
        payload_file = self.base_dir / f"_tmp_{release_id}.tar.gz"
        tmp_src = self.base_dir / f"_src_{release_id}"
        tmp_src.mkdir(parents=True, exist_ok=True)
        (tmp_src / "scheduler.py").write_text("print('new')\n", encoding="utf-8")
        raw_bytes = (tmp_src / "scheduler.py").read_bytes()
        with tarfile.open(payload_file, "w:gz") as tf:
            tf.add(tmp_src / "scheduler.py", arcname="scheduler.py")
        shutil.copy2(payload_file, inc / "release.tar.gz")
        manifest = {
            "files": [
                {
                    "path": "scheduler.py",
                    "size": len(raw_bytes),
                    "sha256": hashlib.sha256(raw_bytes).hexdigest(),
                }
            ]
        }
        (inc / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return self.activate(release_id, health_rc=health_rc)

    def rollback(self) -> FakeProcessResult:
        if not self._previous:
            return FakeProcessResult(1, stderr=b"no previous release")
        cur = self._current
        self._current = self._previous
        if cur:
            self._previous = cur
        return FakeProcessResult(0, stdout=f"rolled back to {self._current}".encode("utf-8"))

    def cleanup(self, keep: int = 3) -> None:
        protected = set()
        if self._current:
            protected.add(self._current)
        if self._previous:
            protected.add(self._previous)
        marker = self.shared / "scheduler/active_task.json"
        if marker.exists():
            try:
                rid = json.loads(marker.read_text(encoding="utf-8")).get("release_id")
                if rid:
                    protected.add(str(rid))
            except Exception:
                pass
        inactive = [p for p in self.releases.iterdir() if p.is_dir() and p.name not in protected]
        inactive.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
        for old_dir in inactive[keep:]:
            shutil.rmtree(old_dir, ignore_errors=True)


class FakeSSHRunner:
    """拦截 mac_deploy 的参数数组调用，记录步骤顺序并可按规则注入失败，或联动 FakeMacRemote。"""

    def __init__(self, remote: Optional[FakeMacRemote] = None, fail_step: Optional[str] = None) -> None:
        self.remote = remote
        self.fail_step = fail_step
        self.calls: list[list[str]] = []
        self.events: list[str] = []

    def index_of(self, event_prefix: str) -> int:
        for i, ev in enumerate(self.events):
            if ev.startswith(event_prefix):
                return i
        raise ValueError(f"未记录到事件: {event_prefix}")

    def was_called(self, event_prefix: str) -> bool:
        return any(ev.startswith(event_prefix) for ev in self.events)

    def __call__(self, cmd: list[str], *, input_bytes: Optional[bytes] = None, timeout: int = 300) -> FakeProcessResult:
        self.calls.append(list(cmd))
        remote_cmd = cmd[-1]

        if remote_cmd.startswith("mkdir -p"):
            self.events.append("mkdir")
            if self.fail_step == "mkdir":
                return FakeProcessResult(1, stderr=b"mkdir failed")
            return FakeProcessResult(0)

        if remote_cmd.startswith("cat > "):
            target = remote_cmd.split("cat > ", 1)[1].split(" &&", 1)[0].strip()
            self.events.append(f"upload:{target}")
            if self.fail_step == "upload":
                return FakeProcessResult(1, stderr=b"upload interrupted")
            if self.remote is not None and input_bytes is not None:
                # 映射 ~/auto-factory/... 到 remote.root/...
                rel_part = target.split("/", 2)[-1] if target.startswith("~/") else target
                dest = self.remote.root / rel_part
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(input_bytes)
            return FakeProcessResult(0)

        if "activate_release.sh install " in remote_cmd:
            parts = remote_cmd.split()
            rid = parts[parts.index("install") + 1]
            self.events.append(f"activate install:{rid}")
            if self.fail_step == "activate":
                return FakeProcessResult(1, stderr=b"activate failed")
            if self.remote is not None:
                return self.remote.activate(rid, wait_seconds=0)
            return FakeProcessResult(0, stdout=b"activated")

        if "activate_release.sh rollback" in remote_cmd:
            self.events.append("activate rollback")
            if self.remote is not None:
                return self.remote.rollback()
            return FakeProcessResult(0, stdout=b"rolled back")

        if "activate_release.sh status" in remote_cmd:
            self.events.append("activate status")
            if self.remote is not None:
                return FakeProcessResult(0, stdout=f"Current: {self.remote.current_target()}\n".encode("utf-8"))
            return FakeProcessResult(0, stdout=b"Current: not-installed\n")

        return FakeProcessResult(0)
