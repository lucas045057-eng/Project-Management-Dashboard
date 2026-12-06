#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Auto-Factory V2 最小演示项目 (projects/demo_hello/main.py)
============================================================
零外部依赖，用于部署完成后 3 秒内验证：
1. 调度器 (`scheduler.py`) / Web 面板 / 手机中控能否正常触发与停止任务；
2. 标准每日台账 `data/daily/daily_tasks_YYYY-MM-DD.csv` 与进度条聚合是否生效；
3. 标准 `[AUTO_SUMMARY] {...}` 退出摘要与非 TTY 结构化日志是否正常展示。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

SUPPORTED_ACTIONS = ["daily", "query", "force", "preflight"]

PROJECT_DIR = Path(__file__).resolve().parent


def _resolve_data_dir() -> Path:
    shared_root = os.environ.get("AUTO_FACTORY_SHARED_DIR", "").strip()
    if shared_root:
        data_dir = Path(shared_root).resolve() / "projects" / PROJECT_DIR.name / "data"
    else:
        data_dir = PROJECT_DIR / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def _utc_today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _parse_range(raw: str, total: int) -> list[int]:
    spec = (raw or "all").strip().lower()
    if not spec or spec == "all":
        return list(range(1, total + 1))
    result: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = part.split("-", 1)
            start = max(1, int(lo))
            end = min(total, int(hi))
            result.extend(range(start, end + 1))
        else:
            idx = int(part)
            if 1 <= idx <= total:
                result.append(idx)
    return sorted(set(result))


def _daily_csv_path(data_dir: Path, utc_date: str) -> Path:
    daily_dir = data_dir / "daily"
    daily_dir.mkdir(parents=True, exist_ok=True)
    return daily_dir / f"daily_tasks_{utc_date}.csv"


def _load_today_status(csv_path: Path) -> dict[int, str]:
    done: dict[int, str] = {}
    if not csv_path.is_file():
        return done
    with open(csv_path, encoding="utf-8-sig", newline="") as fp:
        for row in csv.DictReader(fp):
            try:
                idx = int(row.get("序号") or 0)
            except ValueError:
                continue
            done[idx] = str(row.get("状态") or "").strip()
    return done


def _save_today_status(csv_path: Path, records: dict[int, dict[str, str]]) -> None:
    tmp = csv_path.parent / f".{csv_path.name}.{os.getpid()}.tmp"
    fieldnames = ["序号", "账号标识", "状态", "积分", "更新时间UTC"]
    with open(tmp, "w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        for idx in sorted(records):
            writer.writerow(records[idx])
    os.replace(tmp, csv_path)


def run_demo(action: str, range_spec: str, force: bool, delay_sec: float = 0.15) -> dict[str, int]:
    """执行演示任务，按当日完成即跳过原则写台账并输出标准摘要。"""
    total_accounts = 3
    selected = _parse_range(range_spec, total_accounts)
    utc_date = _utc_today()
    data_dir = _resolve_data_dir()
    csv_path = _daily_csv_path(data_dir, utc_date)
    existing = _load_today_status(csv_path)

    if action == "preflight":
        print(f"[{_ts()}] [INFO] ✅ [demo_hello] 环境预检通过 | Python {sys.version.split()[0]} | 数据目录: {data_dir}", flush=True)
        return {"total": len(selected), "success": len(selected), "skipped": 0, "failed": 0}

    if action == "query":
        done_cnt = sum(1 for i in selected if existing.get(i) in ("已完成", "SUCCESS"))
        print(f"[{_ts()}] [INFO] 📊 [demo_hello] 今日 ({utc_date} UTC) 已完成 {done_cnt}/{len(selected)} 个演示账号", flush=True)
        return {"total": len(selected), "success": done_cnt, "skipped": 0, "failed": 0}

    force_mode = force or action == "force"
    records: dict[int, dict[str, str]] = {}
    for idx in range(1, total_accounts + 1):
        records[idx] = {
            "序号": str(idx),
            "账号标识": f"demo_acc_{idx:03d}",
            "状态": existing.get(idx, "待执行"),
            "积分": "100" if existing.get(idx) == "已完成" else "0",
            "更新时间UTC": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        }

    success = 0
    skipped = 0
    failed = 0
    for idx in selected:
        if not force_mode and existing.get(idx) == "已完成":
            skipped += 1
            print(f"[{_ts()}] [INFO] ⏭️ [{idx}/{total_accounts} demo_acc_{idx:03d}] 今日已完成，自动跳过", flush=True)
            continue
        if delay_sec > 0:
            time.sleep(delay_sec)
        success += 1
        records[idx]["状态"] = "已完成"
        records[idx]["积分"] = "100"
        records[idx]["更新时间UTC"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        _save_today_status(csv_path, records)
        print(f"[{_ts()}] [INFO] ✅ [{idx}/{total_accounts} demo_acc_{idx:03d}] 演示签到成功 (+100 积分)", flush=True)

    return {"total": len(selected), "success": success, "skipped": skipped, "failed": failed}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass

    parser = argparse.ArgumentParser(description="Auto-Factory V2 最小演示项目")
    parser.add_argument("--auto", action="store_true", help="无人值守自动模式")
    parser.add_argument("--action", choices=SUPPORTED_ACTIONS, default="daily", help="执行动作")
    parser.add_argument("--range", default="all", help="账号范围，如 all 或 1-2")
    parser.add_argument("--workers", type=int, default=1, help="并发数（演示项目固定串行）")
    parser.add_argument("--force", action="store_true", help="强制重跑今日已完成账号")
    parser.add_argument("--no-delay", action="store_true", help="跳过模拟耗时（单测用）")
    args = parser.parse_args(argv)

    summary = run_demo(
        action=args.action,
        range_spec=args.range,
        force=args.force,
        delay_sec=0.0 if args.no_delay else 0.15,
    )
    print(f"[AUTO_SUMMARY] {json.dumps(summary, ensure_ascii=False)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
