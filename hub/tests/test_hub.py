from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    projects_dir = tmp_path / "projects"
    projects_dir.mkdir(parents=True)

    # Copy demo project into isolated temp projects dir
    demo_src = Path(__file__).resolve().parent.parent / "projects" / "demo_api_checker"
    demo_dst = projects_dir / "demo_api_checker"
    demo_dst.mkdir()
    for fname in ("main.py", "relogin.py"):
        (demo_dst / fname).write_text((demo_src / fname).read_text(encoding="utf-8"), encoding="utf-8")

    monkeypatch.setenv("HUB_DATA_DIR", str(data_dir))
    monkeypatch.setenv("HUB_PROJECTS_DIR", str(projects_dir))

    # Reload config & modules so temp paths take effect
    for mod_name in ("app.config", "app.database", "app.notifier", "app.git_sync", "app.runner", "app.scheduler", "app.main"):
        if mod_name in sys.modules:
            importlib.reload(sys.modules[mod_name])

    from app.main import app

    with TestClient(app) as tc:
        yield tc


def test_health_and_dashboard(client: TestClient):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["ok"] is True

    dash = client.get("/api/dashboard")
    assert dash.status_code == 200
    assert dash.json()["summary"]["total_projects"] == 0


def test_auth_expired_and_cookie_recovery_flow(client: TestClient):
    # 1. Create demo project with expired cookie
    create_res = client.post(
        "/api/projects",
        json={
            "name": "示例接口巡检",
            "category": "测试",
            "mode": "cron",
            "cron_expr": "0 9 * * *",
            "workdir": "demo_api_checker",
            "command": f"{sys.executable} main.py",
            "relogin_command": f"{sys.executable} relogin.py",
            "qr_image_path": "login_qr.svg",
            "secrets": {"COOKIE": "EXPIRED"},
        },
    )
    assert create_res.status_code == 201, create_res.text
    proj = create_res.json()
    pid = proj["id"]
    assert proj["secrets"]["COOKIE"] == "••••••••"

    # 2. Run project -> must detect auth_expired (exit 41)
    run_res = client.post(f"/api/projects/{pid}/run?wait=true")
    assert run_res.status_code == 200
    assert run_res.json()["run"]["status"] == "auth_expired"
    assert run_res.json()["run"]["exit_code"] == 41

    dash = client.get("/api/dashboard").json()
    assert dash["summary"]["auth_expired_count"] == 1
    assert dash["auth_expired_projects"][0]["id"] == pid

    # 3. Update cookie via auth endpoint and verify recovery
    auth_res = client.put(
        f"/api/projects/{pid}/auth",
        json={
            "secrets": {"COOKIE": "valid_session_token_12345"},
            "auth_file_path": "cookies.json",
            "auth_file_content": '{"cookie": "valid_session_token_12345"}',
            "rerun_after_save": False,
        },
    )
    assert auth_res.status_code == 200
    assert auth_res.json()["auth_file_written"] is not None

    run_ok = client.post(f"/api/projects/{pid}/run?wait=true")
    assert run_ok.status_code == 200
    assert run_ok.json()["run"]["status"] == "success"

    # 4. Run relogin command & fetch QR code image
    relogin_res = client.post(f"/api/projects/{pid}/relogin?wait=true")
    assert relogin_res.status_code == 200
    assert relogin_res.json()["run"]["status"] == "success"

    qr_res = client.get(f"/api/projects/{pid}/qr")
    assert qr_res.status_code == 200
    assert "svg" in qr_res.headers["content-type"]

    # 5. Inspect log endpoint
    run_id = run_ok.json()["run"]["id"]
    log_res = client.get(f"/api/runs/{run_id}/log")
    assert log_res.status_code == 200
    assert "HTTP 200 OK" in log_res.json()["log"]

    # 6. Daily report preview
    report_res = client.post("/api/notifications/daily-report")
    assert report_res.status_code == 200
    assert "示例接口巡检" in report_res.json()["body"]

    # 7. Delete project cleanly
    del_res = client.delete(f"/api/projects/{pid}")
    assert del_res.status_code == 200
    assert client.get(f"/api/projects/{pid}").status_code == 404


def test_optional_password_protection(client: TestClient):
    res = client.put("/api/settings", json={"panel_password": "secret123"})
    assert res.status_code == 200

    # Without password -> 401
    unauth = client.get("/api/dashboard")
    assert unauth.status_code == 401

    # Login sets HttpOnly cookie -> 200
    login = client.post("/api/auth/login", json={"password": "secret123"})
    assert login.status_code == 200
    authed = client.get("/api/dashboard")
    assert authed.status_code == 200


def test_autofactory_security_and_config_update(tmp_path: Path):
    """Verify Auto-Factory bridge preserves webhook_url, validates schema, blocks log traversal, and supports flat local layout."""
    import asyncio
    import shutil
    from app import autofactory

    repo_root = Path(__file__).resolve().parents[2]
    assert (repo_root / "factory_lib" / "projects_config.py").is_file()

    # A. Mac 原子发布布局 (current/ + shared/)
    fake_af = tmp_path / "af_atomic"
    (fake_af / "current" / "factory_lib").mkdir(parents=True)
    (fake_af / "current" / "projects" / "demo_proj").mkdir(parents=True)
    (fake_af / "bin" / "factory_lib").mkdir(parents=True)
    (fake_af / "shared" / "logs" / "projects" / "demo_proj").mkdir(parents=True)
    (fake_af / "shared" / "scheduler").mkdir(parents=True)

    shutil.copy(repo_root / "factory_lib" / "projects_config.py", fake_af / "current" / "factory_lib" / "projects_config.py")
    shutil.copy(repo_root / "mac_monitor.py", fake_af / "bin" / "mac_monitor.py")
    shutil.copy(repo_root / "factory_lib" / "daily_metrics.py", fake_af / "bin" / "factory_lib" / "daily_metrics.py")
    (fake_af / "current" / "projects" / "demo_proj" / "main.py").write_text("print('ok')\n", encoding="utf-8")

    # Seed projects.yaml with a secret webhook_url
    (fake_af / "current" / "projects.yaml").write_text(
        'timezone: "UTC"\n'
        'daily_report_utc: "12:00"\n'
        'webhook_url: "https://secret.webhook.example/token123"\n'
        'tasks:\n'
        '  - id: "demo_proj"\n'
        '    name: "测试项目"\n'
        '    enabled: true\n'
        '    archived: false\n'
        '    type: "python"\n'
        '    entry: "projects/demo_proj/main.py"\n'
        '    args: "--auto --range all"\n'
        '    utc_time: "02:00"\n'
        '    timeout_minutes: 60\n'
        '    retry: 1\n',
        encoding="utf-8",
    )

    # 1. Update task enabled/utc_time -> preserves webhook_url untouched
    res = autofactory.update_task_config(
        "demo_proj",
        {"enabled": False, "utc_time": "05:30", "args": "--auto --range 1-10"},
        root=fake_af,
    )
    assert res["ok"] is True
    assert res["task"]["enabled"] is False
    assert res["task"]["utc_time"] == "05:30"
    assert res["task"]["shanghai_time"] == "13:30"
    saved_text = (fake_af / "current" / "projects.yaml").read_text(encoding="utf-8")
    assert "https://secret.webhook.example/token123" in saved_text

    # 2. Invalid UTC time must be rejected
    with pytest.raises(ValueError):
        autofactory.update_task_config("demo_proj", {"utc_time": "25:99"}, root=fake_af)

    # 3. Log path traversal to config/ MUST be blocked
    with pytest.raises(ValueError):
        asyncio.run(autofactory.read_log_tail("../../projects/demo_proj/config/accounts.csv", root=fake_af))

    # 4. Auth hint scanner detects 401/expired log lines cleanly
    today_log = fake_af / "shared" / "logs" / "projects" / "demo_proj" / "2026-11-24.log"
    today_log.write_text("info ok\n[ERROR] HTTP 401 Unauthorized: token expired\n", encoding="utf-8")
    warns = autofactory._scan_auth_warnings(fake_af, ["demo_proj"], "2026-11-24")
    assert "demo_proj" in warns and warns["demo_proj"]["count"] == 1
    filtered = asyncio.run(autofactory.read_log_tail("projects/demo_proj/2026-11-24.log", level="auth", root=fake_af))
    assert "401 Unauthorized" in filtered["content"]
    assert "info ok" not in filtered["content"]

    # B. 单机平铺布局（Windows / Mac 直接运行根目录，无 current/ 与 shared/）
    flat_af = tmp_path / "af_flat"
    (flat_af / "factory_lib").mkdir(parents=True)
    (flat_af / "projects" / "demo_flat").mkdir(parents=True)
    (flat_af / "logs" / "projects" / "demo_flat").mkdir(parents=True)
    shutil.copy(repo_root / "factory_lib" / "projects_config.py", flat_af / "factory_lib" / "projects_config.py")
    shutil.copy(repo_root / "factory_lib" / "daily_metrics.py", flat_af / "factory_lib" / "daily_metrics.py")
    shutil.copy(repo_root / "mac_monitor.py", flat_af / "mac_monitor.py")
    (flat_af / "projects" / "demo_flat" / "main.py").write_text("print('flat ok')\n", encoding="utf-8")
    (flat_af / "projects.yaml").write_text(
        'timezone: "UTC"\n'
        'daily_report_utc: "12:00"\n'
        'tasks:\n'
        '  - id: "demo_flat"\n'
        '    name: "单机平铺示例"\n'
        '    enabled: true\n'
        '    archived: false\n'
        '    type: "python"\n'
        '    entry: "projects/demo_flat/main.py"\n'
        '    args: "--auto --action daily"\n'
        '    utc_time: "03:00"\n'
        '    timeout_minutes: 30\n'
        '    retry: 0\n',
        encoding="utf-8",
    )
    overview = asyncio.run(autofactory.get_overview(root=flat_af))
    assert overview["available"] is True
    assert overview["control_enabled"] is True
    proj_ids = [p["id"] for p in overview["daily_report"]["projects"]]
    assert "demo_flat" in proj_ids

