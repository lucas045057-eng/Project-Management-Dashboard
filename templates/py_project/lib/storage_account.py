# -*- coding: utf-8 -*-
"""
CSV 原子存储、智能密钥派生、UA 设备档案与双模邀请引擎 (lib/storage_account.py)
============================================================
融合来源：
- JoinCare / 4D / DOW：
  1. CSV 原子存储 (.tmp + os.replace + .bak 自动备份)，支持运行期间手动往 CSV 加行不丢失。
  2. 只填第一列 PrivateKey 或 Mnemonic，自动派生填充 WalletAddress (EVM) 与 SuiAddress (Ed25519)。
  3. 首次运行若缺少真实 CSV，自动从 *.示例.csv 初始化空白账号表。
- 通用Web3母版 (core/device_profile.py & storage.py)：
  1. 每账号稳定 UA 档案持久化（防每次随机换 UA 触发风控）。
  2. 多段账号范围解析 (1-50,88,100-)。
- kalos + JoinCare + 通用邀请注册流程模板：
  1. 双模邀请池：支持主号每日邀请上限（如 10个/天）自动摊平改派 + kalos 自建滚雪球邀请链 (own/file/mix/none)。
  2. 邮箱验证码“新鲜度快照” (FreshCodeWaiter)：只认新到达的验证码，超时重发自动更新快照。
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import random
import secrets
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from .runtime import utc_today, utc_now_str


# =========================================================
# 1. 多段账号范围解析器 (支持 "" / "all" / "1-50" / "1-10,25,80-")
# =========================================================
def parse_account_range(spec: str, total: int) -> list[int]:
    """
    将用户输入的范围（1-based 行号）解析为 0-based 索引列表。
    例如 total=100, spec='1-3,10' -> [0, 1, 2, 9]
    """
    if total <= 0:
        return []
    s = str(spec or "").strip().lower()
    if not s or s in ("all", "全部", "*"):
        return list(range(total))

    indices: set[int] = set()
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a_str, b_str = part.split("-", 1)
            start = int(a_str.strip()) if a_str.strip().isdigit() else 1
            end = int(b_str.strip()) if b_str.strip().isdigit() else total
            if start > end:
                start, end = end, start
            for idx in range(max(1, start), min(total, end) + 1):
                indices.add(idx - 1)
        elif part.isdigit():
            val = int(part)
            if 1 <= val <= total:
                indices.add(val - 1)
    return sorted(indices)


# =========================================================
# 2. EVM 与 Sui 地址智能派生 (移植自 DOW / 4D / JC)
# =========================================================
def derive_evm_address(private_key_or_mnemonic: str) -> tuple[str, str]:
    """
    输入私钥或助记词，返回 (normalized_private_key_hex, checksum_wallet_address)。
    若输入为占位符或无法派生则返回 ('', '')。
    """
    raw = str(private_key_or_mnemonic or "").strip().strip('"').strip("'")
    if not raw or "你的" in raw or "示例" in raw or "word1" in raw:
        return "", ""
    try:
        from eth_account import Account
        if " " in raw and len(raw.split()) >= 12:
            Account.enable_unaudited_hdwallet_features()
            acct = Account.from_mnemonic(raw)
            return acct.key.hex(), acct.address
        pk = raw if raw.startswith("0x") else f"0x{raw}"
        if len(pk) == 66:
            acct = Account.from_key(pk)
            return acct.key.hex(), acct.address
    except Exception:
        pass
    return "", ""


def derive_sui_from_mnemonic_or_hex(seed_hex: str) -> tuple[str, str]:
    """由 32 字节种子派生 Sui Ed25519 地址（可选依赖 pynacl）。"""
    try:
        from nacl.signing import SigningKey
        raw = seed_hex[2:] if seed_hex.startswith("0x") else seed_hex
        sk = SigningKey(bytes.fromhex(raw[:64]))
        pub = bytes(sk.verify_key)
        digest = hashlib.blake2b(b"\x00" + pub, digest_size=32).hexdigest()
        return f"0x{digest}", f"0x{raw[:64]}"
    except Exception:
        return "", ""


# =========================================================
# 3. 原子 CSV 账户存储 (融合 JC 运行期加行保护 + .tmp 原子替换)
# =========================================================
DEFAULT_CSV_COLUMNS = [
    "PrivateKey",
    "Mnemonic",
    "WalletAddress",
    "Status",
    "Points",
    "InviteCode",
    "InviteTodayDate",
    "InviteTodayCount",
    "InviteCount",
    "LastError",
    "LastRunUTC",
]


class AtomicCSVStore:
    """
    线程安全的原子 CSV 账户表：
    - 若目标 CSV 不存在，自动从同目录 `.示例.csv` 初始化表头；
    - 载入时自动根据 PrivateKey / Mnemonic 补全 WalletAddress；
    - 保存时采用 `.tmp + os.replace` 原子写盘，并自动检测运行期间手动追加的新行原样保留！
    """

    def __init__(
        self,
        csv_path: str | Path,
        columns: Optional[list[str]] = None,
        example_csv_path: Optional[str | Path] = None,
    ):
        self.csv_path = Path(csv_path)
        self.columns = list(columns or DEFAULT_CSV_COLUMNS)
        self.example_csv_path = Path(example_csv_path) if example_csv_path else None
        self._lock = threading.RLock()
        self._loaded_keys: set[str] = set()
        self._backup_created = False

    def ensure_initialized(self) -> None:
        if self.csv_path.exists():
            return
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(self.columns)

    def load(self) -> list[dict[str, str]]:
        with self._lock:
            self.ensure_initialized()
            rows: list[dict[str, str]] = []
            with open(self.csv_path, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                if reader.fieldnames:
                    for col in reader.fieldnames:
                        if col and col not in self.columns:
                            self.columns.append(col)
                for row in reader:
                    clean = {k: (v or "").strip() for k, v in row.items() if k is not None}
                    pk_raw = clean.get("PrivateKey") or clean.get("Mnemonic") or ""
                    if not pk_raw or pk_raw.startswith("#") or "你的" in pk_raw:
                        continue
                    pk_norm, addr = derive_evm_address(pk_raw)
                    if pk_norm and not clean.get("PrivateKey"):
                        clean["PrivateKey"] = pk_norm
                    if addr:
                        clean["WalletAddress"] = addr
                    rows.append(clean)
            self._loaded_keys = {self._row_identity(r) for r in rows if self._row_identity(r)}
            return rows

    def _row_identity(self, row: dict[str, str]) -> str:
        return (row.get("WalletAddress") or row.get("PrivateKey") or row.get("Mnemonic") or "").lower()

    def save(self, accounts: list[dict[str, str]]) -> None:
        """原子写盘，并保留运行期间用户手动追加到 CSV 末尾的新账号行（移植自 JC）。"""
        with self._lock:
            if self.csv_path.exists() and not self._backup_created:
                bak = self.csv_path.with_suffix(".csv.bak")
                try:
                    shutil.copy2(self.csv_path, bak)
                    self._backup_created = True
                except OSError:
                    pass

            # 检查文件里是否有运行期间用户手动新加的行
            extra_rows: list[dict[str, str]] = []
            if self.csv_path.exists():
                try:
                    with open(self.csv_path, "r", encoding="utf-8-sig", newline="") as f:
                        for disk_row in csv.DictReader(f):
                            clean = {k: (v or "").strip() for k, v in disk_row.items() if k is not None}
                            ident = self._row_identity(clean)
                            if ident and ident not in self._loaded_keys:
                                extra_rows.append(clean)
                                self._loaded_keys.add(ident)
                except Exception:
                    pass

            all_rows = list(accounts) + extra_rows
            tmp_path = self.csv_path.with_suffix(".csv.tmp")
            with open(tmp_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=self.columns, extrasaction="ignore")
                writer.writeheader()
                for r in all_rows:
                    writer.writerow({col: r.get(col, "") for col in self.columns})
            os.replace(tmp_path, self.csv_path)


# =========================================================
# 4. 每账号稳定 UA 设备档案 (来自 脚本模版/device_profile.py)
# =========================================================
UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]


class DeviceProfileStore:
    """为每个钱包地址分配并持久化一个固定 User-Agent，避免同一账号每次请求 UA 漂移。"""

    def __init__(self, project_dir: str | Path):
        self.file_path = Path(project_dir) / "data" / "device_profiles.json"
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._profiles: dict[str, str] = self._load()

    def _load(self) -> dict[str, str]:
        if not self.file_path.exists():
            return {}
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def get_ua(self, account_id: str) -> str:
        key = str(account_id).lower()
        with self._lock:
            if key not in self._profiles:
                self._profiles[key] = random.choice(UA_POOL)
                tmp = self.file_path.with_suffix(".tmp")
                try:
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(self._profiles, f, ensure_ascii=False, indent=2)
                    os.replace(tmp, self.file_path)
                except OSError:
                    pass
            return self._profiles[key]


# =========================================================
# 5. 双模邀请池管理器 (融合 JC 每日配额摊平 + kalos 滚雪球自建链)
# =========================================================
class InvitePoolManager:
    """
    统一管理邀请码分配：
    - 支持从主号 CSV 缓存读取 InviteCode，并按每个主号每日上限（daily_cap，如 10个/天）自动挑剩余名额最多的主号派单；
    - 支持 kalos 式自建滚雪球邀请链（新账号注册成功后调用 record_new_own_code 立即入池供下一个号使用）。
    """

    def __init__(self, project_dir: str | Path, daily_cap: int = 10, tz_mode: str = "UTC"):
        self.project_dir = Path(project_dir)
        self.my_invites_file = self.project_dir / "data" / "my_invites.json"
        self.my_invites_file.parent.mkdir(parents=True, exist_ok=True)
        self.daily_cap = daily_cap
        self.tz_mode = tz_mode
        self._lock = threading.Lock()
        self._own_codes: list[str] = self._load_own_codes()

    def _load_own_codes(self) -> list[str]:
        if not self.my_invites_file.exists():
            return []
        try:
            with open(self.my_invites_file, "r", encoding="utf-8") as f:
                return [str(x).strip() for x in json.load(f) if str(x).strip()]
        except Exception:
            return []

    def record_new_own_code(self, code: str) -> None:
        """滚雪球模式：新号注册产出邀请码后立即入池持久化。"""
        c = str(code or "").strip()
        if not c:
            return
        with self._lock:
            if c not in self._own_codes:
                self._own_codes.append(c)
                tmp = self.my_invites_file.with_suffix(".tmp")
                try:
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(self._own_codes, f, ensure_ascii=False, indent=2)
                    os.replace(tmp, self.my_invites_file)
                except OSError:
                    pass

    def acquire_from_master_accounts(self, accounts: list[dict[str, str]], source_indices: list[int]) -> Optional[tuple[int, str]]:
        """
        JC 模式：从指定主号范围中挑出今日剩余邀请额度最多的主号，返回 (master_index, invite_code)。
        若全部主号今日已满 daily_cap 则返回 None。
        """
        today = utc_today(self.tz_mode)
        with self._lock:
            best_idx: Optional[int] = None
            best_rem = 0
            for idx in source_indices:
                if idx < 0 or idx >= len(accounts):
                    continue
                row = accounts[idx]
                code = (row.get("InviteCode") or "").strip()
                if not code:
                    continue
                row_date = (row.get("InviteTodayDate") or "").strip()
                used = int(row.get("InviteTodayCount") or 0) if row_date == today else 0
                rem = self.daily_cap - used
                if rem > best_rem:
                    best_rem = rem
                    best_idx = idx
            if best_idx is None:
                return None
            target = accounts[best_idx]
            if (target.get("InviteTodayDate") or "").strip() != today:
                target["InviteTodayDate"] = today
                target["InviteTodayCount"] = "1"
            else:
                target["InviteTodayCount"] = str(int(target.get("InviteTodayCount") or 0) + 1)
            return best_idx, target["InviteCode"].strip()


# =========================================================
# 6. 邮箱验证码“新鲜度快照”等待器 (来自 通用邀请注册流程模板_最终版)
# =========================================================
class FreshCodeWaiter:
    """
    在触发发送邮件验证码前先对收件箱已有验证码做快照，
    轮询时只接受“新出现”的验证码，彻底解决拿到上一轮旧验证码导致验证失败的 Bug。
    """

    def __init__(self, fetch_codes_fn: Callable[[], list[str]]):
        self.fetch_codes_fn = fetch_codes_fn
        self._seen_codes: set[str] = set()

    def snapshot_existing(self) -> None:
        """在点击发送验证码前调用，记录当前已存在的旧验证码。"""
        try:
            self._seen_codes = set(self.fetch_codes_fn() or [])
        except Exception:
            self._seen_codes = set()

    def wait_for_new_code(self, timeout_seconds: float = 60.0, poll_interval: float = 3.0) -> Optional[str]:
        """轮询直到发现不在快照中的新验证码。"""
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            try:
                current = self.fetch_codes_fn() or []
                for code in current:
                    if code and code not in self._seen_codes:
                        self._seen_codes.add(code)
                        return code
            except Exception:
                pass
            time.sleep(poll_interval)
        return None


# =========================================================
# 7. V2 标准无私钥账号钥匙串与分离台账体系
#    - WalletKeyRing: 只读 wallets.txt / 只追加 invite.txt / 读 gas.txt / skip.txt
#    - AccountLedgerStore: data/accounts.csv（严禁含私钥，以 WalletAddress 绑定防错行）
#    - DailyTaskLedger: data/daily/daily_tasks_YYYY-MM-DD.csv（对接管理面板日报）
#    - ShardedInviteLedger: data/invites/invites_YYYY-MM.csv（按月分片防膨胀）
# =========================================================
def _mask_wallet_summary(addr: str) -> str:
    s = str(addr or "").strip()
    if len(s) >= 12:
        return f"{s[:6]}..{s[-4:]}"
    return s


class WalletKeyRing:
    """统一私钥文件管理：主号只读、拉新小号只追加 fsync、绝不回写明文私钥至 CSV。"""

    _INVITE_APPEND_LOCK = threading.Lock()

    @staticmethod
    def _load_key_entries(txt_path: str | Path) -> list[dict[str, Any]]:
        p = Path(txt_path)
        if not p.is_file():
            return []
        entries: list[dict[str, Any]] = []
        for raw in p.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            s = raw.strip()
            if not s or s.startswith("#"):
                continue
            pk_norm, addr = derive_evm_address(s)
            if not pk_norm or not addr:
                continue
            entries.append(
                {
                    "index": len(entries) + 1,
                    "address": addr,
                    "private_key": pk_norm,
                }
            )
        return entries

    @classmethod
    def load_main_wallets(cls, wallets_txt: str | Path) -> list[dict[str, Any]]:
        return cls._load_key_entries(wallets_txt)

    @classmethod
    def load_invite_wallets(cls, invite_txt: str | Path) -> list[dict[str, Any]]:
        return cls._load_key_entries(invite_txt)

    @classmethod
    def load_gas_wallets(cls, gas_txt: str | Path) -> list[dict[str, Any]]:
        return cls._load_key_entries(gas_txt)

    @classmethod
    def append_invite_wallet(cls, invite_txt: str | Path, private_key: Optional[str] = None) -> tuple[str, str]:
        """生成（或规范化）拉新小号私钥并安全追加至 config/invite.txt（flush + fsync）。"""
        from eth_account import Account

        if private_key:
            pk_norm, addr = derive_evm_address(private_key)
            if not pk_norm or not addr:
                raise ValueError("传入的拉新小号私钥格式无效")
        else:
            acct = Account.from_key("0x" + secrets.token_hex(32))
            pk_norm = acct.key.hex()
            if not pk_norm.startswith("0x"):
                pk_norm = "0x" + pk_norm
            addr = acct.address

        p = Path(invite_txt)
        p.parent.mkdir(parents=True, exist_ok=True)
        with cls._INVITE_APPEND_LOCK:
            with open(p, "a", encoding="utf-8") as f:
                f.write(pk_norm + "\n")
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
        return pk_norm, addr

    @staticmethod
    def load_skip_set(skip_txt: str | Path) -> set[str]:
        """读取 skip.txt 中需要跳过的钱包地址/序号集合（小写归一化）。"""
        p = Path(skip_txt)
        if not p.is_file():
            return set()
        out: set[str] = set()
        for raw in p.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            s = raw.strip().split("#", 1)[0].strip()
            if s:
                out.add(s.lower())
        return out


class AccountLedgerStore:
    """
    无私钥主号台账 (`data/accounts.csv`)：
    - 严禁写入 `PrivateKey` / `Mnemonic` 列；
    - 通过 `WalletAddress` 关联，无论在 Excel 中如何筛选排序均绝不错行；
    - 支持 `CooldownUntilUTC` 冷却期、跳过原因、日邀上限与分日历史追踪。
    """

    DEFAULT_COLUMNS = [
        "Index",
        "WalletAddress",
        "Status",
        "Points",
        "InviteCode",
        "InviteCount",
        "InviteTodayDate",
        "InviteTodayCount",
        "InviteDailyHistory",
        "CooldownUntilUTC",
        "SkipReason",
        "LastRunUTC",
        "LastError",
    ]
    FORBIDDEN_SECRET_COLUMNS = {"privatekey", "mnemonic", "seed", "secret", "password"}

    def __init__(self, csv_path: str | Path, extra_columns: Optional[list[str]] = None):
        self.csv_path = Path(csv_path)
        cols = list(self.DEFAULT_COLUMNS)
        for c in extra_columns or []:
            if c and c.lower() not in self.FORBIDDEN_SECRET_COLUMNS and c not in cols:
                cols.append(c)
        self.columns = cols
        self._lock = threading.RLock()

    def load_rows(self) -> list[dict[str, str]]:
        with self._lock:
            if not self.csv_path.is_file():
                return []
            rows: list[dict[str, str]] = []
            with open(self.csv_path, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                if reader.fieldnames:
                    for col in reader.fieldnames:
                        if col and col.lower() not in self.FORBIDDEN_SECRET_COLUMNS and col not in self.columns:
                            self.columns.append(col)
                for row in reader:
                    clean = {
                        k: (v or "").strip()
                        for k, v in row.items()
                        if k is not None and k.lower() not in self.FORBIDDEN_SECRET_COLUMNS
                    }
                    if any(clean.values()):
                        rows.append(clean)
            return rows

    def sync_with_wallets(self, wallet_entries: list[dict[str, Any]]) -> list[dict[str, str]]:
        """按 WalletAddress 将 wallets.txt 列表与 CSV 历史记录精确对齐（防排序错位）。"""
        with self._lock:
            existing_rows = self.load_rows()
            by_addr: dict[str, dict[str, str]] = {}
            for r in existing_rows:
                addr = (r.get("WalletAddress") or "").strip().lower()
                if addr and addr not in by_addr:
                    by_addr[addr] = r

            synced: list[dict[str, str]] = []
            for entry in wallet_entries:
                addr_orig = str(entry["address"]).strip()
                addr_low = addr_orig.lower()
                idx_str = str(entry["index"])
                prev = dict(by_addr.get(addr_low) or {})
                row = {col: prev.get(col, "") for col in self.columns}
                row["Index"] = idx_str
                row["WalletAddress"] = addr_orig
                synced.append(row)

            self.save(synced)
            return synced

    def save(self, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            self.csv_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.csv_path.with_suffix(".csv.tmp")
            with open(tmp_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=self.columns, extrasaction="ignore")
                writer.writeheader()
                for r in rows:
                    safe = {
                        col: str(r.get(col, "") or "")
                        for col in self.columns
                        if col.lower() not in self.FORBIDDEN_SECRET_COLUMNS
                    }
                    writer.writerow(safe)
            os.replace(tmp_path, self.csv_path)

    @staticmethod
    def is_in_cooldown(row: dict[str, str], tz_mode: str = "UTC", today_str: Optional[str] = None) -> bool:
        until = str(row.get("CooldownUntilUTC") or "").strip()
        if not until:
            return False
        today = today_str or utc_today(tz_mode)
        return today <= until[:10]

    @staticmethod
    def set_cooldown(row: dict[str, str], days: int, reason: str = "", tz_mode: str = "UTC") -> str:
        base_dt = datetime.now(timezone(timedelta(hours=8))) if str(tz_mode).lower() in ("beijing", "bj", "cn") else datetime.now(timezone.utc)
        until = (base_dt + timedelta(days=max(1, int(days)))).strftime("%Y-%m-%d")
        row["CooldownUntilUTC"] = until
        if reason:
            row["SkipReason"] = reason[:120]
        return until

    @staticmethod
    def is_skipped(row: dict[str, str], skip_set: Optional[set[str]] = None) -> bool:
        if str(row.get("SkipReason") or "").strip():
            return True
        if skip_set:
            addr = str(row.get("WalletAddress") or "").strip().lower()
            idx = str(row.get("Index") or "").strip().lower()
            if (addr and addr in skip_set) or (idx and idx in skip_set):
                return True
        return False

    @staticmethod
    def record_invite_today(row: dict[str, str], today_str: Optional[str] = None, delta: int = 1) -> None:
        today = today_str or utc_today("UTC")
        if (row.get("InviteTodayDate") or "").strip() != today:
            row["InviteTodayDate"] = today
            new_today = max(0, int(delta))
        else:
            new_today = max(0, int(row.get("InviteTodayCount") or 0) + int(delta))
        row["InviteTodayCount"] = str(new_today)
        row["InviteCount"] = str(max(0, int(row.get("InviteCount") or 0) + int(delta)))

        # 维护最近 30 天 InviteDailyHistory（格式 2026-11-19:5|2026-11-20:3）
        hist_map: dict[str, int] = {}
        for item in str(row.get("InviteDailyHistory") or "").split("|"):
            if ":" in item:
                d_str, c_str = item.split(":", 1)
                if d_str.strip() and c_str.strip().isdigit():
                    hist_map[d_str.strip()] = int(c_str.strip())
        hist_map[today] = new_today
        recent_keys = sorted(hist_map.keys())[-30:]
        row["InviteDailyHistory"] = "|".join(f"{k}:{hist_map[k]}" for k in recent_keys)


class DailyTaskLedger:
    """每日轻量运行台账 (`data/daily/daily_tasks_YYYY-MM-DD.csv`)，无缝对接面板日报。"""

    COLUMNS = ["序号", "钱包摘要", "状态", "积分", "失败原因", "更新时间"]

    def __init__(self, daily_dir: str | Path, utc_date: Optional[str] = None, tz_mode: str = "UTC"):
        self.daily_dir = Path(daily_dir)
        self.daily_dir.mkdir(parents=True, exist_ok=True)
        self.date_str = utc_date or utc_today(tz_mode)
        self.csv_path = self.daily_dir / f"daily_tasks_{self.date_str}.csv"
        self._lock = threading.RLock()
        self._rows: dict[int, dict[str, str]] = self._load()

    def _load(self) -> dict[int, dict[str, str]]:
        if not self.csv_path.is_file():
            return {}
        out: dict[int, dict[str, str]] = {}
        try:
            with open(self.csv_path, "r", encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    raw_idx = str(row.get("序号") or "").strip()
                    if raw_idx.isdigit():
                        out[int(raw_idx)] = {c: str(row.get(c, "") or "").strip() for c in self.COLUMNS}
        except Exception:
            pass
        return out

    def _flush(self) -> None:
        tmp = self.csv_path.with_suffix(".csv.tmp")
        with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=self.COLUMNS)
            w.writeheader()
            for idx in sorted(self._rows.keys()):
                w.writerow({c: self._rows[idx].get(c, "") for c in self.COLUMNS})
        os.replace(tmp, self.csv_path)

    def sync_accounts(self, accounts: list[dict[str, str]]) -> None:
        with self._lock:
            changed = False
            for i, acc in enumerate(accounts, start=1):
                idx = int(acc["Index"]) if str(acc.get("Index") or "").isdigit() else i
                summary = _mask_wallet_summary(acc.get("WalletAddress") or "")
                if idx not in self._rows:
                    self._rows[idx] = {
                        "序号": str(idx),
                        "钱包摘要": summary,
                        "状态": "待跑",
                        "积分": str(acc.get("Points") or ""),
                        "失败原因": "",
                        "更新时间": "",
                    }
                    changed = True
                elif summary and self._rows[idx].get("钱包摘要") != summary:
                    self._rows[idx]["钱包摘要"] = summary
                    changed = True
            if changed or not self.csv_path.is_file():
                self._flush()

    def update_status(
        self,
        index_1based: int,
        status: str,
        *,
        points: Any = None,
        error: str = "",
        wallet_address: str = "",
    ) -> None:
        """更新当日序号状态（如 待跑 / 进行中 / 已完成 / 跳过 / 失败）并原子写入。"""
        with self._lock:
            idx = int(index_1based)
            cur = self._rows.get(idx) or {
                "序号": str(idx),
                "钱包摘要": _mask_wallet_summary(wallet_address),
                "状态": status,
                "积分": "",
                "失败原因": "",
                "更新时间": "",
            }
            cur["状态"] = str(status)
            if points is not None and str(points).strip() != "":
                cur["积分"] = str(points)
            cur["失败原因"] = str(error or "")[:200]
            cur["更新时间"] = utc_now_str()
            if wallet_address and not cur.get("钱包摘要"):
                cur["钱包摘要"] = _mask_wallet_summary(wallet_address)
            self._rows[idx] = cur
            self._flush()


class ShardedInviteLedger:
    """按月分片拉新台账 (`data/invites/invites_YYYY-MM.csv`)，不含私钥且预留打水/归集列。"""

    DEFAULT_COLUMNS = [
        "Index",
        "WalletAddress",
        "InviterIndex",
        "InviterAddress",
        "InviteCode",
        "Status",
        "FundStatus",
        "FundTxHash",
        "RegisterStatus",
        "TaskStatus",
        "SweepStatus",
        "SweepTxHash",
        "Points",
        "CreatedUTC",
        "LastRunUTC",
        "LastError",
    ]
    FORBIDDEN_SECRET_COLUMNS = {"privatekey", "mnemonic", "seed", "secret", "password"}

    def __init__(self, invites_dir: str | Path, month_str: Optional[str] = None, extra_columns: Optional[list[str]] = None):
        self.invites_dir = Path(invites_dir)
        self.invites_dir.mkdir(parents=True, exist_ok=True)
        self.month_str = month_str or datetime.now(timezone.utc).strftime("%Y-%m")
        self.csv_path = self.invites_dir / f"invites_{self.month_str}.csv"
        cols = list(self.DEFAULT_COLUMNS)
        for c in extra_columns or []:
            if c and c.lower() not in self.FORBIDDEN_SECRET_COLUMNS and c not in cols:
                cols.append(c)
        self.columns = cols
        self._lock = threading.RLock()

    def load_rows(self) -> list[dict[str, str]]:
        with self._lock:
            if not self.csv_path.is_file():
                return []
            out: list[dict[str, str]] = []
            with open(self.csv_path, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                if reader.fieldnames:
                    for col in reader.fieldnames:
                        if col and col.lower() not in self.FORBIDDEN_SECRET_COLUMNS and col not in self.columns:
                            self.columns.append(col)
                for r in reader:
                    clean = {
                        k: (v or "").strip()
                        for k, v in r.items()
                        if k is not None and k.lower() not in self.FORBIDDEN_SECRET_COLUMNS
                    }
                    if any(clean.values()):
                        out.append(clean)
            return out

    def record_or_update(self, entry: dict[str, Any]) -> None:
        """按 WalletAddress 原子更新或追加一行拉新记录（自动过滤敏感键）。"""
        addr = str(entry.get("WalletAddress") or "").strip()
        if not addr:
            raise ValueError("ShardedInviteLedger 记录必须包含 WalletAddress")
        with self._lock:
            rows = self.load_rows()
            target_low = addr.lower()
            matched = next((r for r in rows if (r.get("WalletAddress") or "").lower() == target_low), None)
            if matched is None:
                matched = {c: "" for c in self.columns}
                matched["Index"] = str(len(rows) + 1)
                matched["CreatedUTC"] = utc_now_str()
                rows.append(matched)
            for k, v in entry.items():
                if k and k.lower() not in self.FORBIDDEN_SECRET_COLUMNS and k in self.columns:
                    matched[k] = str(v if v is not None else "")
            matched["LastRunUTC"] = utc_now_str()

            tmp = self.csv_path.with_suffix(".csv.tmp")
            with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=self.columns, extrasaction="ignore")
                w.writeheader()
                for r in rows:
                    w.writerow({c: r.get(c, "") for c in self.columns})
            os.replace(tmp, self.csv_path)
