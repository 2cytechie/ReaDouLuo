"""授权码校验主逻辑。

把 codec / trusted / revocation / machine / state 串起来，完成：
  解码 → CRC → 解析载荷 → Ed25519 验签 → 字段合法性 → 吊销列表（serial + revoked_kids）
  → 机器 2-of-4 匹配 → 时钟回拨 → 到期日 → 功能位/窗口上限

所有校验集中到一个函数，返回结构化结果 + 中文错误分级（L1/L2/L3/W）。
设计见 docs/16 §6。
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Tuple

from cryptography.exceptions import InvalidSignature

from .codec import (
    LICENSE_BYTE_LEN, SIGNATURE_LEN, CRC_LEN, PAYLOAD_LEN,
    LICENSE_MAGIC, MACHINE_FACTOR_ORDER,
    b32_decode, crc16_ccitt, crc_matches, decode_payload, flags_to_names,
    LICENSE_B32_LEN,
    LICENSE_CODE_PREFIX,
)
from .machine import match_machine, MachineIdentity, get_machine_identity
from .revocation import RevocationList, verify_revocation, RevocationEntry
from .state import LicenseState
from .trusted import load_public_key, has_key, get_key, is_key_revoked


# ---------------------------------------------------------------------------
# 结果等级
# ---------------------------------------------------------------------------
class Severity(str, Enum):
    OK = "ok"        # 通过
    WARN = "warn"    # 警告（不阻断）
    L1 = "L1"        # 用户可自行修正（输入/格式）
    L2 = "L2"        # 码本身不可信或版本不匹配
    L3 = "L3"        # 策略/环境不满足


@dataclass
class VerificationIssue:
    severity: Severity
    code: str                # 机器可读错误码
    message: str             # 中文描述（面向用户）
    detail: str = ""         # 诊断信息（机器码、日期等）


@dataclass
class VerificationResult:
    ok: bool = False          # 是否可以放行特权功能
    issues: List[VerificationIssue] = field(default_factory=list)
    machine_code: str = ""
    machine_diag: dict = field(default_factory=dict)
    payload: Optional[object] = None
    # 方便 CLI 打印的字段
    summary_machine: str = ""
    summary_expiry: str = ""
    summary_flags: Tuple[str, ...] = ()

    @property
    def error(self) -> Optional[VerificationIssue]:
        for i in reversed(self.issues):   # 最严重的在后面
            if i.severity in (Severity.L1, Severity.L2, Severity.L3):
                return i
        return None

    def add(self, severity: Severity, code: str, message: str, detail: str = "") -> None:
        self.issues.append(VerificationIssue(severity, code, message, detail))


# ---------------------------------------------------------------------------
# 校验器
# ---------------------------------------------------------------------------
def verify_license_code(
    code_text: str,
    revocation_list: Optional[RevocationList] = None,
    identity: Optional[MachineIdentity] = None,
    state: Optional[LicenseState] = None,
    skip_clock: bool = False,
    skip_expiry: bool = False,
) -> VerificationResult:
    """对一段授权码做完整校验。

    code_text: 原始用户粘贴的授权码字符串（可含换行/连字符/前缀）。
    revocation_list: 已验签的吊销列表；None 表示没加载。
    identity: 本机机器码（用于测试注入）。
    state: 时钟水位线状态。
    skip_clock/skip_expiry: 内部用（测试时）。
    """
    result = VerificationResult()
    if identity is None:
        identity = get_machine_identity()
    if state is None:
        state = LicenseState()
    result.machine_code = identity.code

    # --- 0. 快速校验输入 -----------------------------------------------------
    if not code_text or not code_text.strip():
        result.add(Severity.L1, "empty", "未检测到授权码，请先激活。",
                   "使用命令：python -m replica.cli license activate <授权码>")
        return result

    # --- 1. 规范化 + 解码 ----------------------------------------------------
    try:
        raw_chars = code_text.strip()
        # 先去掉前缀（如果有）再交给 b32_decode；b32_decode 已做规范化
        buf = b32_decode(raw_chars, expected_bytes=LICENSE_BYTE_LEN, name="授权码")
    except ValueError as e:
        result.add(Severity.L1, "format", str(e),
                   "请确认已完整复制授权码，可忽略换行与连字符，字符数应为 160 个 Crockford Base32。")
        return result

    # --- 2. CRC-16 ----------------------------------------------------------
    body, crc = buf[:-CRC_LEN], buf[-CRC_LEN:]
    if not crc_matches(body, crc):
        result.add(Severity.L1, "crc",
                   "授权码校验位不匹配，可能复制不完整或有字符抄错，请重新复制或向签发方核对。")
        return result

    # --- 3. 拆分载荷 + 签名 --------------------------------------------------
    payload_bytes = body[:PAYLOAD_LEN]
    sig = body[PAYLOAD_LEN:PAYLOAD_LEN + SIGNATURE_LEN]

    # --- 4. 签名域分离 + Ed25519 验签 ---------------------------------------
    try:
        payload = decode_payload(payload_bytes)
    except ValueError as e:
        result.add(Severity.L2, "payload_bad",
                   f"授权码载荷解析失败（{e}），疑似数据损坏。")
        return result
    kid = payload.kid

    if not has_key(kid):
        result.add(Severity.L2, "unknown_kid",
                   f"该授权码由新版签发密钥（kid={kid}）签发，当前客户端尚不支持，请升级客户端后再激活。")
        return result
    if is_key_revoked(kid, revocation_list.revoked_kids if revocation_list else ()):
        result.add(Severity.L3, "kid_revoked",
                   f"签发密钥 kid={kid} 已被吊销，请升级客户端或联系签发方重新签发。")
        return result

    pk = load_public_key(kid)
    sig_msg = LICENSE_MAGIC + payload_bytes
    try:
        pk.verify(sig, sig_msg)
    except InvalidSignature:
        result.add(Severity.L2, "sig_invalid",
                   "授权码签名无效，请确认来源是官方签发；若刚续期/换机，请向签发方索取新码。")
        return result

    result.payload = payload

    # --- 5. 字段合法性 ------------------------------------------------------
    issues = _check_payload_fields(payload)
    for s, code, msg, detail in issues:
        result.add(s, code, msg, detail)
        if s.value.startswith("L2"):
            # 字段非法视为版本/数据问题
            return result

    if not issues:
        pass  # 通过

    # --- 6. 吊销列表 --------------------------------------------------------
    if revocation_list is None:
        result.add(Severity.L2, "revocation_missing",
                   "吊销列表缺失或损坏，无法完成授权校验。请重新安装客户端或导入官方吊销列表。")
        return result

    if revocation_list.contains_serial(payload.serial):
        # 给出原因（查 entry）
        reason_name = "其他"
        for e in revocation_list.entries:
            if e.serial == payload.serial:
                from .revocation import REASON_NAMES
                reason_name = REASON_NAMES.get(e.reason, "其他")
                break
        result.add(Severity.L3, "revoked",
                   f"授权已被吊销（原因：{reason_name}）。如需继续使用，请联系签发方重新签发。",
                   f"serial={payload.serial}，当前 kid={kid}")
        return result
    if kid in revocation_list.revoked_kids:
        result.add(Severity.L3, "kid_revoked_in_list",
                   f"签发密钥 kid={kid} 已在吊销列表中，授权无效，请升级客户端或联系签发方。")
        return result

    # --- 7. 机器匹配 --------------------------------------------------------
    passed, diag = match_machine(payload.machine_fp, identity)
    result.machine_diag = diag
    if not passed:
        miss = []
        for f, info in diag.items():
            if not info["命中"]:
                miss.append(f"{f}={info['本地']}")
        result.add(Severity.L3, "machine_mismatch",
                   f"授权码与本机不匹配（本机机器码：{identity.code}）。换机请把机器码发给签发方办理换机。",
                   "未命中因子：" + ", ".join(miss))
        return result

    # --- 8. 时钟回拨 --------------------------------------------------------
    effective_now_utc = state.last_seen_utc
    if not skip_clock:
        eff, status, gap = state.current_effective_time()
        effective_now_utc = eff
        if status == "block_24h":
            result.add(Severity.L3, "clock_rollback_24h",
                       f"检测到系统时间回拨超过 24 小时（回拨约 {int(gap/3600)} 小时），已暂停授权功能。请校准系统时间后重试。")
            return result
        if status == "block_strikes":
            result.add(Severity.L3, "clock_rollback_strikes",
                       "30 天内系统时间已多次回拨，已暂停授权功能。请校准系统时间后重试。")
            return result
        if status == "warn":
            result.add(Severity.WARN, "clock_rollback_warn",
                       "检测到系统时间早于上次运行时间（小幅度），已按上次记录时间评估授权；长期如此可能影响可用性，请检查系统时间。")
    else:
        effective_now_utc = _dt.datetime.now(_dt.timezone.utc).timestamp()

    # --- 9. 到期 ------------------------------------------------------------
    expiry = _beijing_day_from_epoch(payload.expiry_day)
    now_day = LicenseState.utc_to_beijing_day(effective_now_utc)
    if not skip_expiry:
        if now_day > expiry:
            result.add(Severity.L3, "expired",
                       f"授权已于 {expiry} 到期（北京时间 23:59:59 失效）。请向签发方续期；续期后使用同一机器码激活新码。")
            return result
    result.summary_expiry = str(expiry)

    # --- 10. 到期前提醒 -----------------------------------------------------
    remaining = (expiry - now_day).days
    thresholds = [30, 15, 7, 3, 1]
    hit = next((t for t in thresholds if remaining <= t and remaining > 0), None)
    if hit is not None:
        result.add(Severity.WARN, "expiry_reminder",
                   f"授权将在 {remaining} 天后到期（{expiry}），请及时续期。")

    # --- 11. 吊销列表新鲜度 -------------------------------------------------
    issued_dt = _dt.datetime.fromtimestamp(revocation_list.issued_at, _dt.timezone.utc)
    issued_beijing = issued_dt + _dt.timedelta(hours=8)
    age_days = (now_day - issued_beijing.date()).days
    if age_days > 120:
        result.add(Severity.L3, "revocation_expired",
                   f"吊销列表已超过 120 天未更新（当前 {age_days} 天），请升级客户端或导入最新吊销列表后重试。")
        return result
    if age_days > 90:
        result.add(Severity.WARN, "revocation_wide_warn",
                   f"吊销列表已 {age_days} 天未更新（离线宽限期剩余 {120 - age_days} 天），请尽快更新。")
    elif age_days > 30:
        result.add(Severity.WARN, "revocation_old_warn",
                   f"吊销列表已 {age_days} 天未更新，建议运行 license import-revocation 或升级客户端。")

    # --- 通过 ---------------------------------------------------------------
    result.ok = True
    result.summary_machine = identity.code
    result.summary_flags = flags_to_names(payload.flags)
    return result


def _check_payload_fields(payload) -> List[Tuple[Severity, str, str, str]]:
    issues = []
    if payload.ver != 1:
        issues.append((Severity.L2, "ver_unknown",
                       f"授权码格式版本 ver={payload.ver} 未知，当前客户端仅支持 v1。请升级客户端。"))
    if payload.edition > 3:
        issues.append((Severity.L2, "edition_unknown",
                       f"授权版本 edition={payload.edition} 未知，请升级客户端。"))
    if payload.expiry_day < payload.issue_day:
        issues.append((Severity.L2, "expiry_before_issue",
                       "授权到期日早于签发日，数据异常。"))
    if not (1 <= payload.max_windows <= 64 or payload.max_windows == 255):
        issues.append((Severity.L2, "max_windows_bad",
                       f"max_windows={payload.max_windows} 不在允许范围。"))
    if payload.reserved != 0:
        issues.append((Severity.L2, "reserved_bad",
                       "授权码保留位非 0，数据异常。"))
    if sum(1 for b in payload.machine_fp if b != 0) == 0:
        issues.append((Severity.L2, "machine_fp_all_zero",
                       "授权码未绑定任何机器因子，无法使用。"))
    # 非零机器因子数量 < 2 视为无效（即使签发端误签发，客户端也拒绝）
    tags_nonzero = sum(1 for i in range(0, 10, 3) for shift in (16, 0)
                       if ((payload.machine_fp[i:i + 3] if False else None)) != 0) if False else sum(1 for tag in _unpack_tags(payload.machine_fp) if tag != 0)
    if tags_nonzero < 2:
        issues.append((Severity.L2, "machine_fp_sparse",
                       f"授权码仅绑定 {tags_nonzero} 个非零机器因子，不足以形成可靠绑定。"))
    # 功能位至少一位为 1（否则空授权）
    if payload.flags == 0:
        issues.append((Severity.L2, "flags_empty",
                       "授权码无任何功能位，数据异常。"))
    # 未知高位为 1（向前兼容：拒绝）
    unknown_mask = 0xFC0  # bits 6..11，v1 预留
    if payload.flags & unknown_mask:
        issues.append((Severity.L2, "flags_unknown_bits",
                       "授权码包含当前客户端不识别的功能位，请升级客户端。"))
    return issues


def _unpack_tags(fp: bytes) -> Tuple[int, int, int, int]:
    """快速解 P/D/C/G 四标签（只做非零统计）。"""
    v = int.from_bytes(fp, "big")
    return ((v >> 60) & 0xFFFFF, (v >> 40) & 0xFFFFF, (v >> 20) & 0xFFFFF, v & 0xFFFFF)


# ---------------------------------------------------------------------------
# 到期日辅助
# ---------------------------------------------------------------------------
def _beijing_day_from_epoch(day: int) -> _dt.date:
    return _dt.date(2020, 1, 1) + _dt.timedelta(days=int(day))


def days_remaining(payload, effective_now_utc: float = None) -> int:
    expiry = _beijing_day_from_epoch(payload.expiry_day)
    if effective_now_utc is None:
        effective_now_utc = _dt.datetime.now(_dt.timezone.utc).timestamp()
    now_beijing = LicenseState.utc_to_beijing_day(effective_now_utc)
    return (expiry - now_beijing).days


# ---------------------------------------------------------------------------
# 便捷加载入口：客户端完整校验（含默认吊销列表）
# ---------------------------------------------------------------------------
def default_revocation_list() -> Optional[RevocationList]:
    """加载吊销列表：优先用户导入的（~/.rea_douluo/revocation.bin），
    其次发行包内置的（replica/data/revocation.bin）。都不存在返回 None。"""
    import pathlib as _p
    import os
    from .state import state_file_path as _sfp
    here = _p.Path(__file__).resolve().parent.parent  # replica/
    cand = [
        _sfp().parent / "revocation.bin",   # 用户导入优先（最新）
        here / "data" / "revocation.bin",   # 发行包内置
    ]
    for p in cand:
        try:
            return verify_revocation(p.read_bytes())
        except Exception:
            continue
    return None


def load_user_revocation(path: str) -> RevocationList:
    data = open(path, "rb").read()
    return verify_revocation(data)
