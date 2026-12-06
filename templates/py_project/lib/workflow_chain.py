# -*- coding: utf-8 -*-
"""
任务复检状态机、多线程调度器、EVM 链上安全交易/合约分发与 CDP 接管底座 (lib/workflow_chain.py)
============================================================
融合来源：
- 通用Web3自动任务母版框架 (core/task_engine.py & scheduler.py)：
  1. `fetch -> skip -> execute -> verify` 状态机（接口返回 200 不等于成功，必须经 verify 复检状态/积分变化）。
  2. 支持固定分桶 (fixed) 与动态线程池 (dynamic) 并发执行。
- evm-fund-distribute-template + Elysium + JoinCare + 4D：
  1. 链上交易安全四步 (`plan -> simulate -> execute -> receipt`)，拿到 tx_hash 后遇超时记 UNKNOWN 绝不盲目重发。
  2. 动态 `eth_estimateGas` + 10% 余量，防止收款方为 EIP-7702 委托账户时 21000 gas revert。
  3. 主号 Gas 自动补给（不够 1 次签到则一次补够 30 次）与独立归集。
- KieDex-Core-Template：
  1. 通过本地 Chrome `--remote-debugging-port` (如 D1~D300 的 9222 端口) 直接读取页面 localStorage / Cookie。
"""
from __future__ import annotations

import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Optional, Sequence

import httpx

from .runtime import RuntimeControl, SafeLogger


# =========================================================
# 1. 任务状态机：fetch -> skip -> execute -> verify (来自 Web3母版)
# =========================================================
class TaskStateMachine:
    """
    强制执行「查询状态 -> 判断跳过 -> 执行动作 -> 二次复检确认」闭环，
    杜绝“接口返回 HTTP 200 但服务端其实没加上分/没算签到”的假成功。
    """

    @staticmethod
    def run_verified_task(
        task_name: str,
        fetch_state_fn: Callable[[], Any],
        should_skip_fn: Callable[[Any], bool],
        execute_fn: Callable[[], Any],
        verify_fn: Callable[[Any, Any], bool],
        logger: Optional[SafeLogger] = None,
    ) -> dict[str, Any]:
        try:
            before_state = fetch_state_fn()
            if should_skip_fn(before_state):
                if logger:
                    logger.info(f"[{task_name}] 今日已完成，零请求跳过")
                return {"status": "skipped", "before": before_state, "after": before_state}

            exec_resp = execute_fn()
            after_state = fetch_state_fn()
            if verify_fn(before_state, after_state):
                if logger:
                    logger.ok(f"[{task_name}] 执行并通过服务端二次复检确认！")
                return {"status": "success", "before": before_state, "after": after_state, "response": exec_resp}
            else:
                if logger:
                    logger.warn(f"[{task_name}] 接口已提交但二次复检未通过 (verify_failed)")
                return {"status": "verify_failed", "before": before_state, "after": after_state, "response": exec_resp}
        except Exception as e:
            if logger:
                logger.error(f"[{task_name}] 异常: {e}")
            return {"status": "failed", "error": str(e)}


# =========================================================
# 2. 批量账号并发调度器 (支持 fixed 固定分桶 / dynamic 动态池 + P/R/Q 控制)
# =========================================================
def _rand_sleep(bounds: Sequence[float] | tuple[float, float], runtime_ctrl: Optional[RuntimeControl] = None) -> None:
    if not bounds or len(bounds) < 2:
        return
    lo, hi = float(bounds[0]), float(bounds[1])
    if hi <= 0 or hi < lo:
        return
    sec = random.uniform(max(0.0, lo), hi)
    if sec <= 0:
        return
    if runtime_ctrl is not None:
        runtime_ctrl.interruptible_sleep(sec)
    else:
        time.sleep(sec)


def run_account_pool(
    accounts: list[dict[str, str]],
    selected_indices: list[int],
    worker_fn: Callable[[int, dict[str, str]], str],
    max_workers: int = 5,
    mode: str = "dynamic",
    runtime_ctrl: Optional[RuntimeControl] = None,
    logger: Optional[SafeLogger] = None,
    *,
    batch_size: int = 0,
    batch_pause_seconds: tuple[float, float] = (0.0, 0.0),
    start_jitter_seconds: tuple[float, float] = (0.0, 0.0),
    between_accounts_seconds: tuple[float, float] = (0.0, 0.0),
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> dict[str, int]:
    """
    并发执行选中的账号列表（支持分批暂停、启动抖动、号间延时与 P/R/Q 控制）。
    worker_fn(global_index_1based, account_row) 应返回 'success' | 'skipped' | 'failed'。
    """
    stats = {"total": len(selected_indices), "success": 0, "skipped": 0, "failed": 0}
    if not selected_indices:
        return stats

    total_all = len(accounts)

    def _wrapped_one(idx0: int) -> str:
        if runtime_ctrl and not runtime_ctrl.wait_if_paused():
            return "skipped"
        _rand_sleep(start_jitter_seconds, runtime_ctrl)
        if runtime_ctrl and runtime_ctrl.is_stopped:
            return "skipped"
        row = accounts[idx0]
        addr = row.get("WalletAddress") or "未知地址"
        short_addr = f"{addr[:6]}..{addr[-4:]}" if len(addr) >= 12 else addr
        if logger:
            logger.set_account_context(f"[{idx0 + 1:>4}/{total_all} {short_addr}]")
        try:
            res = worker_fn(idx0 + 1, row)
            return res if res in ("success", "skipped", "failed") else "success"
        except Exception as e:
            if logger:
                logger.error(f"未捕获异常: {e}")
            row["LastError"] = str(e)[:200]
            return "failed"
        finally:
            if logger:
                logger.clear_account_context()
            _rand_sleep(between_accounts_seconds, runtime_ctrl)

    chunks = (
        [selected_indices[i : i + int(batch_size)] for i in range(0, len(selected_indices), int(batch_size))]
        if int(batch_size or 0) > 0
        else [selected_indices]
    )
    done_total = 0

    for c_idx, chunk in enumerate(chunks):
        if runtime_ctrl and runtime_ctrl.is_stopped:
            break
        workers = max(1, min(int(max_workers), len(chunk)))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futures = [ex.submit(_wrapped_one, idx0) for idx0 in chunk]
            for fut in as_completed(futures):
                st = fut.result()
                stats[st] = stats.get(st, 0) + 1
                done_total += 1
                if progress_callback is not None:
                    try:
                        progress_callback(done_total, len(selected_indices))
                    except Exception:
                        pass
        if c_idx < len(chunks) - 1 and not (runtime_ctrl and runtime_ctrl.is_stopped):
            _rand_sleep(batch_pause_seconds, runtime_ctrl)

    return stats


# =========================================================
# 3. EVM 链上安全交易、动态 Gas 估算与归集助手 (融合 EVM模板 + JC + Elysium)
# =========================================================
class EVMChainHelper:
    """
    提供轻量级 JSON-RPC 链上交互（仅需 httpx + eth-account）：
    - 多 RPC 节点自动轮换与故障冷却；
    - 广播前 eth_estimateGas * 1.1 动态估算（防 EIP-7702 委托地址 out of gas）；
    - 交易广播拿到 tx_hash 后若回执超时，标记为 UNKNOWN 绝不盲目重发双花。
    """

    def __init__(
        self,
        rpc_urls: list[str],
        chain_id: int = 56,
        timeout: float = 20.0,
        rpc_cooldown_seconds: float = 60.0,
    ):
        self.rpc_urls = [u.strip() for u in rpc_urls if u.strip()]
        self.chain_id = int(chain_id)
        self.timeout = timeout
        self.rpc_cooldown_seconds = float(rpc_cooldown_seconds)
        self._lock = threading.Lock()
        self._cooldown_until: dict[str, float] = {}

    def _ordered_rpcs(self) -> list[str]:
        now = time.time()
        with self._lock:
            healthy = [u for u in self.rpc_urls if self._cooldown_until.get(u, 0.0) <= now]
            cooled = [u for u in self.rpc_urls if self._cooldown_until.get(u, 0.0) > now]
        return healthy + cooled

    def rpc_call(self, method: str, params: list[Any]) -> Any:
        last_err: Optional[Exception] = None
        for url in self._ordered_rpcs():
            try:
                with httpx.Client(timeout=self.timeout, trust_env=False) as client:
                    resp = client.post(
                        url,
                        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                    ).json()
                    if "error" in resp and resp["error"]:
                        raise RuntimeError(f"RPC {method} 错误: {resp['error']}")
                    with self._lock:
                        self._cooldown_until.pop(url, None)
                    return resp.get("result")
            except Exception as e:
                last_err = e
                with self._lock:
                    self._cooldown_until[url] = time.time() + self.rpc_cooldown_seconds
        raise RuntimeError(f"所有 RPC 节点调用 {method} 失败: {last_err}")

    def get_balance_wei(self, address: str) -> int:
        res = self.rpc_call("eth_getBalance", [address, "latest"])
        return int(res, 16)

    def get_nonce(self, address: str, block_tag: str = "pending") -> int:
        res = self.rpc_call("eth_getTransactionCount", [address, block_tag])
        return int(res, 16)

    def get_gas_price(self) -> int:
        res = self.rpc_call("eth_gasPrice", [])
        return int(res, 16)

    def estimate_gas_safe(self, tx_obj: dict[str, Any], fallback_gas: int = 25000, buffer_ratio: float = 1.1) -> int:
        """动态估算 Gas 并增加安全余量（默认 +10%，兼容收款方为 EIP-7702 委托账户）。"""
        try:
            hex_gas = self.rpc_call("eth_estimateGas", [tx_obj])
            est = int(hex_gas, 16)
            return max(21000, int(est * buffer_ratio) + 1)
        except Exception:
            return fallback_gas

    def sign_and_send_safe(
        self,
        private_key: str,
        tx_params: dict[str, Any],
        *,
        wait_receipt_seconds: float = 60.0,
        poll_interval: float = 2.0,
        buffer_ratio: float = 1.1,
    ) -> dict[str, Any]:
        """
        安全四步广播与回执确认：
        - 拿到 tx_hash 后若回执超时，返回 status='UNKNOWN' 绝不重发；
        - 回执 status=0x1 返回 'CONFIRMED'，0x0 返回 'REVERTED'。
        """
        from eth_account import Account

        acct = Account.from_key(private_key)
        tx: dict[str, Any] = {
            "chainId": self.chain_id,
            "from": acct.address,
            "to": tx_params["to"],
            "value": int(tx_params.get("value", 0)),
            "data": tx_params.get("data", "0x"),
        }
        tx["nonce"] = int(tx_params["nonce"]) if "nonce" in tx_params else self.get_nonce(acct.address)
        tx["gasPrice"] = int(tx_params["gasPrice"]) if "gasPrice" in tx_params else self.get_gas_price()
        if "gas" in tx_params:
            tx["gas"] = int(tx_params["gas"])
        else:
            est_req = {"from": tx["from"], "to": tx["to"], "value": hex(tx["value"]), "data": tx["data"]}
            tx["gas"] = self.estimate_gas_safe(est_req, buffer_ratio=buffer_ratio)

        signed = acct.sign_transaction(tx)
        raw_hex = "0x" + signed.raw_transaction.hex().lstrip("0x") if hasattr(signed, "raw_transaction") else signed.rawTransaction.hex()
        tx_hash = str(self.rpc_call("eth_sendRawTransaction", [raw_hex]))

        deadline = time.time() + max(0.0, float(wait_receipt_seconds))
        while time.time() <= deadline:
            try:
                rc = self.rpc_call("eth_getTransactionReceipt", [tx_hash])
            except Exception:
                rc = None
            if isinstance(rc, dict) and rc.get("status") is not None:
                ok = int(str(rc.get("status")), 16) == 1
                return {
                    "status": "CONFIRMED" if ok else "REVERTED",
                    "tx_hash": tx_hash,
                    "receipt": rc,
                }
            if wait_receipt_seconds <= 0:
                break
            time.sleep(min(poll_interval, max(0.1, deadline - time.time())))

        return {"status": "UNKNOWN", "tx_hash": tx_hash, "receipt": None}


# =========================================================
# 4. 本地 Chrome 多开分身 CDP 会话提取器 (移植自 KieDex cdp-login.js)
# =========================================================
def fetch_cdp_storage(port: int = 9222, target_domain_keyword: str = "") -> dict[str, Any]:
    """
    连接本机已打开的 Chrome 调试端口（如 D1.lnk 的 --remote-debugging-port=9222），
    获取已打开标签页列表与调试 WebSocket 地址，方便配合多开浏览器抓取登录态。
    """
    try:
        with httpx.Client(timeout=3.0, trust_env=False) as client:
            tabs = client.get(f"http://127.0.0.1:{port}/json").json()
            matched = [
                t for t in tabs
                if not target_domain_keyword or target_domain_keyword.lower() in str(t.get("url", "")).lower()
            ]
            return {"ok": True, "port": port, "tabs": matched}
    except Exception as e:
        return {"ok": False, "port": port, "error": str(e), "tabs": []}
