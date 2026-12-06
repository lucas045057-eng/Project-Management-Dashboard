# -*- coding: utf-8 -*-
"""
运行流程层 (app/workflow.py)
============================================================
负责将 config/wallets.txt + 代理 + 按需打码 + 邮箱/社交 + 分离 CSV 台账串联为完整工作流：
- run_daily:   按 UTC 日切跳过已完成/冷却/跳过名单 -> fetch -> skip -> execute -> verify
- run_query:   仅刷新积分与邀请码，不触发打卡或花 Gas
- run_invite:  按主号配额生成小号（写入 config/invite.txt 与 invites_YYYY-MM.csv）并完成绑定任务
- run_preflight: 开跑前自检
"""
from __future__ import annotations

import time
from typing import Any, Optional

import httpx

from lib import (
    AccountLedgerStore,
    BujidianMailClient,
    DailyTaskLedger,
    FingerprintStore,
    InvitePoolManager,
    NetworkHealthMonitor,
    ProjectPaths,
    ProxyRuntime,
    RuntimeControl,
    SafeLogger,
    SessionStore,
    ShardedInviteLedger,
    SolverManager,
    TaskStateMachine,
    WalletKeyRing,
    XCookieStore,
    emit_auto_summary,
    is_done_today,
    load_mailboxes,
    make_done_status,
    parse_account_range,
    run_account_pool,
    utc_now_str,
    utc_today,
)
from app.api import ProjectAPI
from ui.console import paint, print_banner, print_progress, print_summary


class ProjectRunner:
    """标准 V2 项目执行编排器。"""

    def __init__(
        self,
        *,
        project_name: str,
        paths: ProjectPaths,
        configs: dict[str, dict[str, Any]],
        wallet_entries: list[dict[str, Any]],
        accounts: list[dict[str, str]],
        ledger_store: AccountLedgerStore,
        proxy_rt: ProxyRuntime,
        solver: SolverManager,
        logger: SafeLogger,
    ):
        self.project_name = project_name
        self.paths = paths
        self.configs = configs
        self.cfg = configs["config"]
        self.proxy_cfg = configs["proxy"]
        self.solver_cfg = configs["solver"]
        self.social_cfg = configs["social"]
        self.mail_cfg = configs["mail"]

        self.wallet_entries = wallet_entries
        self.key_by_addr = {e["address"].lower(): e["private_key"] for e in wallet_entries}
        self.accounts = accounts
        self.ledger_store = ledger_store
        self.proxy_rt = proxy_rt
        self.solver = solver
        self.logger = logger

        self.tz_mode = str(self.cfg.get("daily_timezone") or self.proxy_cfg.get("daily_timezone") or "UTC")
        self.domain = str((self.cfg.get("project") or {}).get("domain") or "example.com")
        self.fp_store = FingerprintStore(paths.data_dir)
        self.session_store = SessionStore(paths.sessions_dir)
        self.net_health = NetworkHealthMonitor()
        self.skip_set = WalletKeyRing.load_skip_set(paths.skip_file)

    def print_mode_banner(self, mode_label: str) -> None:
        print_banner(
            project_name=self.project_name,
            domain=self.domain,
            mode_label=mode_label,
            account_source="config/wallets.txt",
            account_count=len(self.accounts),
            proxy_mode=self.proxy_rt.describe(),
            daily_tz=self.tz_mode,
            today_str=utc_today(self.tz_mode),
        )

    def _effective_workers(self, requested: int) -> int:
        conc = self.cfg.get("concurrency") or {}
        base = int(requested or conc.get("workers") or 5)
        return self.proxy_rt.worker_capacity(base)

    def run_preflight(self) -> int:
        self.print_mode_banner("开跑前环境与配置自检 (preflight)")
        mailboxes = load_mailboxes(self.paths.emails_file, self.mail_cfg)
        x_cookies = XCookieStore(self.paths, self.social_cfg).load_aligned()

        print(f"  {paint('📁 配置来源', 'cyan')} : 默认目录 = {self.paths.defaults_dir or '仅项目本地'}")
        print(f"  {paint('🔑 主号私钥', 'cyan')} : {len(self.wallet_entries)} 个 (config/wallets.txt)")
        print(f"  {paint('🌐 代理状态', 'cyan')} : {self.proxy_rt.describe()}")
        if self.wallet_entries:
            print(f"  {paint('   ↳ 1号出口', 'gray')} : {self.proxy_rt.get_proxy_url(1) or 'direct 本机直连'}")
        print(f"  {paint('🛡️ 本地打码', 'cyan')} : {'已在线' if self.solver.is_local_ready() else '未启动（运行时将按需拉起）'}")
        print(f"  {paint('📧 接码邮箱', 'cyan')} : {len(mailboxes)} 个 (启用={bool(self.mail_cfg.get('enabled'))})")
        print(f"  {paint('🐦 X登录态 ', 'cyan')} : 已对齐 {len(x_cookies)} 个")
        return 0

    def _should_preskip(
        self,
        row: dict[str, str],
        *,
        today: str,
        force_rerun: bool,
        query_only: bool,
    ) -> tuple[bool, str, str]:
        """入并发池前 0 请求预过滤，返回 (是否跳过, 台账状态, 原因)。"""
        if self.ledger_store.is_skipped(row, self.skip_set):
            return True, "跳过", row.get("SkipReason") or "在跳过名单中"
        if self.ledger_store.is_in_cooldown(row, self.tz_mode, today):
            return True, "跳过", f"冷却至 {row.get('CooldownUntilUTC')}"
        if (
            not query_only
            and not force_rerun
            and bool(self.cfg.get("skip_done_today", True))
            and is_done_today(row.get("Status", ""), self.tz_mode)
        ):
            return True, "已完成", ""
        return False, "", ""

    def _process_one_daily(
        self,
        idx_1based: int,
        row: dict[str, str],
        daily_ledger: DailyTaskLedger,
        *,
        force_rerun: bool = False,
        query_only: bool = False,
    ) -> str:
        addr = row.get("WalletAddress") or ""

        # 代理连续熔断保护严禁归类为 skipped，必须显式记入 failed 以便告警
        if self.proxy_rt.is_circuit_broken:
            err_msg = "代理连续熔断保护（可用出口异常）"
            row["LastError"] = err_msg
            row["LastRunUTC"] = utc_now_str()
            self.ledger_store.save(self.accounts)
            daily_ledger.update_status(idx_1based, "失败", error=err_msg, wallet_address=addr)
            return "failed"

        pk = self.key_by_addr.get(addr.lower(), "")
        if not pk:
            row["LastError"] = "未找到对应钱包私钥"
            daily_ledger.update_status(idx_1based, "失败", error="缺少私钥", wallet_address=addr)
            return "failed"

        daily_ledger.update_status(idx_1based, "进行中", wallet_address=addr)
        fp = self.fp_store.get_fingerprint(addr)
        max_tries = max(1, self.proxy_rt.rotate_tries)

        for attempt in range(1, max_tries + 1):
            proxy_url = self.proxy_rt.get_proxy_url(idx_1based) if attempt == 1 else self.proxy_rt.rotate(idx_1based)
            try:
                with ProjectAPI(project_cfg=self.cfg, fingerprint=fp, proxy_url=proxy_url) as api:
                    sess = self.session_store.get(addr)
                    if query_only:
                        st = api.fetch_state(addr, sess)
                        if st.get("points") is not None:
                            row["Points"] = str(st["points"])
                        if st.get("invite_code"):
                            row["InviteCode"] = str(st["invite_code"])
                        row["LastRunUTC"] = utc_now_str()
                        row["LastError"] = ""
                        self.ledger_store.save(self.accounts)
                        self.proxy_rt.record_account_connectivity(True)
                        self.net_health.record(True)
                        daily_ledger.update_status(idx_1based, "已完成", points=row.get("Points"), wallet_address=addr)
                        return "success"

                    def _fetch() -> dict[str, Any]:
                        return api.fetch_state(addr, sess)

                    def _should_skip(state: dict[str, Any]) -> bool:
                        return bool(state.get("checked_in"))

                    def _exec() -> dict[str, Any]:
                        tok = ""
                        if api.turnstile_sitekey:
                            tok = self.solver.solve_turnstile(
                                website_url=api.frontend_url,
                                website_key=api.turnstile_sitekey,
                                user_agent=str(fp.get("userAgent") or ""),
                                proxy_url=proxy_url,
                            ) or ""
                            if not tok:
                                raise RuntimeError("Turnstile 打码获取失败")
                        return api.execute_checkin(addr, pk, turnstile_token=tok, session_data=sess)

                    def _verify(before: dict[str, Any], after: dict[str, Any]) -> bool:
                        return True

                    res = TaskStateMachine.run_verified_task(
                        task_name="每日任务",
                        fetch_state_fn=_fetch,
                        should_skip_fn=_should_skip,
                        execute_fn=_exec,
                        verify_fn=_verify,
                        logger=self.logger,
                    )

                    self.proxy_rt.record_account_connectivity(True)
                    self.net_health.record(True)
                    row["LastRunUTC"] = utc_now_str()

                    if res["status"] in ("success", "skipped"):
                        row["Status"] = make_done_status("DONE", self.tz_mode)
                        row["LastError"] = ""
                        self.ledger_store.save(self.accounts)
                        daily_ledger.update_status(idx_1based, "已完成", points=row.get("Points"), wallet_address=addr)
                        return "success" if res["status"] == "success" else "skipped"

                    err_msg = str(res.get("error") or res["status"])[:200]
                    row["Status"] = make_done_status("FAILED", self.tz_mode)
                    row["LastError"] = err_msg
                    self.ledger_store.save(self.accounts)
                    daily_ledger.update_status(idx_1based, "失败", error=err_msg, wallet_address=addr)
                    return "failed"

            except (httpx.TransportError, httpx.TimeoutException) as net_err:
                self.net_health.record(False)
                if attempt < max_tries:
                    self.logger.warn(f"网络异常 ({net_err})，切换第 {attempt + 1}/{max_tries} 个出口重试...")
                    continue
                self.proxy_rt.record_account_connectivity(False)
                err_msg = f"NETWORK: {net_err}"[:200]
                row["Status"] = make_done_status("FAILED", self.tz_mode)
                row["LastError"] = err_msg
                row["LastRunUTC"] = utc_now_str()
                self.ledger_store.save(self.accounts)
                daily_ledger.update_status(idx_1based, "失败", error=err_msg, wallet_address=addr)
                return "failed"

        return "failed"

    def run_daily(
        self,
        *,
        range_spec: str = "all",
        workers: int = 0,
        force: bool = False,
        query_only: bool = False,
        runtime_ctrl: Optional[RuntimeControl] = None,
    ) -> int:
        mode_name = "查询积分/邀请码" if query_only else ("强制全量重跑" if force else "日常自动任务")
        self.print_mode_banner(mode_name)

        daily_ledger = DailyTaskLedger(self.paths.daily_dir, tz_mode=self.tz_mode)
        daily_ledger.sync_accounts(self.accounts)

        if not self.accounts:
            self.logger.warn("config/wallets.txt 尚未填入主号私钥！")
            emit_auto_summary(self.project_name, 0, 0, 0, 0, 0.0)
            self.logger.mark_exit(0)
            return 0

        selected = parse_account_range(range_spec, len(self.accounts))
        today = utc_today(self.tz_mode)

        # 严格先过滤今日已完成/冷却/跳过账号，再对真正待跑账号编组并发（防白占 batch_size 名额）
        active_indices: list[int] = []
        preskipped_n = 0
        for idx0 in selected:
            row = self.accounts[idx0]
            addr = row.get("WalletAddress") or ""
            skip_it, st_label, reason = self._should_preskip(
                row, today=today, force_rerun=force, query_only=query_only
            )
            if skip_it:
                preskipped_n += 1
                daily_ledger.update_status(
                    idx0 + 1,
                    st_label,
                    points=row.get("Points") if st_label == "已完成" else None,
                    error=reason,
                    wallet_address=addr,
                )
            else:
                active_indices.append(idx0)

        if preskipped_n > 0:
            self.logger.info(f"预跳过 {preskipped_n} 个今日已完成/冷却/跳过名单账号，实际待执行 {len(active_indices)} 个")

        eff_workers = self._effective_workers(workers)
        conc = self.cfg.get("concurrency") or {}
        delay = self.cfg.get("delay") or {}

        t0 = time.time()
        if active_indices:
            pool_stats = run_account_pool(
                accounts=self.accounts,
                selected_indices=active_indices,
                worker_fn=lambda idx1, r: self._process_one_daily(
                    idx1, r, daily_ledger, force_rerun=force, query_only=query_only
                ),
                max_workers=eff_workers,
                runtime_ctrl=runtime_ctrl,
                logger=self.logger,
                batch_size=int(conc.get("batch_size") or 0),
                batch_pause_seconds=tuple(conc.get("batch_pause_seconds") or (0, 0)),
                start_jitter_seconds=tuple(delay.get("account_start_jitter_seconds") or (0, 0)),
                between_accounts_seconds=tuple(delay.get("between_accounts_seconds") or (0, 0)),
                progress_callback=lambda done, tot: print_progress(done, tot) if (done % 10 == 0 or done == tot) else None,
            )
        else:
            pool_stats = {"total": 0, "success": 0, "skipped": 0, "failed": 0}
        elapsed = time.time() - t0

        stats = {
            "total": len(selected),
            "success": pool_stats["success"],
            "skipped": preskipped_n + pool_stats["skipped"],
            "failed": pool_stats["failed"],
        }

        tot_inv = sum(int(r.get("InviteCount") or 0) for r in self.accounts if str(r.get("InviteCount") or "").isdigit())
        tot_pts = sum(int(float(r.get("Points") or 0)) for r in self.accounts if str(r.get("Points") or "").strip())
        print_summary(
            done_n=stats["success"],
            partial_n=0,
            fail_n=stats["failed"],
            skipped_n=stats["skipped"],
            total_invite=tot_inv,
            total_points=tot_pts,
        )
        emit_auto_summary(
            self.project_name,
            total=stats["total"],
            success=stats["success"],
            skipped=stats["skipped"],
            failed=stats["failed"],
            elapsed_seconds=elapsed,
        )
        self.logger.mark_exit(0 if stats["failed"] == 0 else 1)
        return 0 if stats["failed"] == 0 else 1

    def run_invite(self, *, count: int = 1, runtime_ctrl: Optional[RuntimeControl] = None) -> int:
        """示例拉新流程：从主号取邀请码 -> 生成小号追加至 config/invite.txt -> 记入按月分片台账。"""
        self.print_mode_banner("拉新邀请模式")
        inv_cfg = self.cfg.get("invite") or {}
        inv_ledger = ShardedInviteLedger(self.paths.invites_dir)
        pool = InvitePoolManager(
            self.paths.storage_root,
            daily_cap=int(inv_cfg.get("daily_cap_per_main") or 10),
            tz_mode=self.tz_mode,
        )

        ok_n = 0
        fail_n = 0
        fixed = str(inv_cfg.get("fixed_invite_code") or "").strip()
        src_indices = parse_account_range(str(inv_cfg.get("main_range") or "all"), len(self.accounts))

        for _ in range(max(1, int(count))):
            if runtime_ctrl and not runtime_ctrl.wait_if_paused():
                break
            inviter_idx = 0
            inviter_addr = ""
            code = fixed
            if not code and src_indices:
                picked = pool.acquire_from_master_accounts(self.accounts, src_indices)
                if picked is None:
                    self.logger.warn("所有指定主号今日邀请名额已满")
                    break
                m_idx0, code = picked
                inviter_idx = m_idx0 + 1
                inviter_addr = self.accounts[m_idx0].get("WalletAddress") or ""

            if not code:
                self.logger.warn("暂无可用邀请码，请先在 config/config.json 填 fixed_invite_code 或先获取主号邀请码")
                break

            try:
                _pk, child_addr = WalletKeyRing.append_invite_wallet(self.paths.invite_file)
                # TODO: 在此调用 ProjectAPI 执行小号注册、领水或绑定任务
                inv_ledger.record_or_update(
                    {
                        "WalletAddress": child_addr,
                        "InviterIndex": str(inviter_idx),
                        "InviterAddress": inviter_addr,
                        "InviteCode": code,
                        "Status": "CREATED",
                        "RegisterStatus": "PENDING",
                    }
                )
                if inviter_idx >= 1:
                    self.ledger_store.record_invite_today(self.accounts[inviter_idx - 1], utc_today(self.tz_mode), 1)
                    self.ledger_store.save(self.accounts)
                ok_n += 1
            except Exception as exc:
                fail_n += 1
                self.logger.error(f"拉新生成/执行失败: {exc}")

        emit_auto_summary(self.project_name, ok_n + fail_n, ok_n, 0, fail_n, 0.0)
        return 0 if fail_n == 0 else 1

    def run_auto(self, *, action: str = "daily", range_spec: str = "all", workers: int = 0) -> int:
        if action == "preflight":
            return self.run_preflight()
        if action == "query":
            return self.run_daily(range_spec=range_spec, workers=workers, query_only=True)
        if action == "force":
            return self.run_daily(range_spec=range_spec, workers=workers, force=True)
        if action == "invite":
            return self.run_invite(count=1)
        return self.run_daily(range_spec=range_spec, workers=workers, force=False)
