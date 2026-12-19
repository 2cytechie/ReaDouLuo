"""客户端授权码持久化与快捷校验。

授权码以纯文本形式存于：
  Windows: %LOCALAPPDATA%/ReaDouLuo/license.key
  Linux/macOS: ~/.rea_douluo/license.key

与 LicenseState 同目录。state 管时钟水位线，license.key 管当前激活码。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, List

from .codec import flags_to_names
from .machine import get_machine_identity
from .revocation import RevocationList
from .state import LicenseState, state_file_path
from .policy import is_dev_mode, dev_mode_status
from .trusted import has_key, get_key  # noqa: F401 — 方便外部统一 import
from .verify import (
    VerificationResult,
    Severity,
    verify_license_code,
    default_revocation_list,
)


def license_file_path() -> Path:
    """当前用户的授权码文件路径。"""
    return state_file_path().parent / "license.key"


def revocation_import_path() -> Path:
    """签发方通过 `license import-revocation` 导入吊销列表后落盘的位置。"""
    return state_file_path().parent / "revocation.bin"


def load_license() -> Optional[str]:
    """读取用户已激活的授权码（纯文本）；不存在返回 None。"""
    p = license_file_path()
    try:
        raw = p.read_text(encoding="utf-8").strip()
        return raw if raw else None
    except FileNotFoundError:
        return None
    except Exception:
        return None


def normalize_license_input(code_text: str) -> str:
    """去掉所有空白/换行（多行分段粘贴），保留连字符与前缀（b32_decode 都能处理）。"""
    return "".join((code_text or "").split())


def save_license(code_text: str) -> None:
    """写入用户粘贴的授权码（单行规范化，去掉换行）。"""
    p = license_file_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".key.tmp")
    tmp.write_text(normalize_license_input(code_text) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def clear_license() -> None:
    """清除本地授权码。"""
    p = license_file_path()
    try:
        p.unlink()
    except FileNotFoundError:
        pass


def verify_saved_license(
    revocation_list: Optional[RevocationList] = None,
    identity=None,
    state: Optional[LicenseState] = None,
    skip_clock: bool = False,
    skip_expiry: bool = False,
) -> VerificationResult:
    """对当前本机已激活的授权码做完整校验。

    找不到授权码时返回 L1 empty。
    revocation_list 为 None 时自动 default_revocation_list()；
    identity/state 为 None 时用本机默认值（state 从水位线文件加载）。
    """
    code = load_license()
    if code is None:
        r = VerificationResult()
        r.add(Severity.L1, "no_license",
              "当前尚未激活授权码，请先使用 license activate 激活。")
        return r
    revl = revocation_list if revocation_list is not None else default_revocation_list()
    if identity is None:
        identity = get_machine_identity()
    if state is None:
        state = LicenseState.load()
    result = verify_license_code(
        code_text=code,
        revocation_list=revl,
        identity=identity,
        state=state,
        skip_clock=skip_clock,
        skip_expiry=skip_expiry,
    )
    if result.ok and not skip_clock:
        try:
            state.touch()
            state.save()
        except Exception:
            pass
    return result


def activate_license_code(
    code_text: str,
    revocation_list: Optional[RevocationList] = None,
    identity=None,
    state: Optional[LicenseState] = None,
) -> VerificationResult:
    """校验授权码，只有通过才写入 license.key（失败不覆盖旧授权）。"""
    if identity is None:
        identity = get_machine_identity()
    if state is None:
        state = LicenseState.load()
    revl = revocation_list if revocation_list is not None else default_revocation_list()
    cleaned = normalize_license_input(code_text)
    result = verify_license_code(
        code_text=cleaned,
        revocation_list=revl,
        identity=identity,
        state=state,
    )
    if result.ok:
        save_license(cleaned)
        if result.payload is not None:
            state.license_serial = int(result.payload.serial)
        try:
            state.touch()
            state.save()
        except Exception:
            pass
    return result


# ---------------------------------------------------------------------------
# 状态 JSON（控制台 / GUI 用）
# ---------------------------------------------------------------------------
EDITION_NAMES = {0: "个人版", 1: "专业版", 2: "团队版", 3: "试用版"}
FLAG_LABELS = {
    "login": "上号器登录",
    "daily": "日常任务",
    "multi": "多开",
    "sync": "窗口同步",
    "speed": "倍速",
    "batch": "批量操作",
}
EXPIRING_DAYS = 15

# verify 错误码 → (status, 中文 label)
_ERROR_STATUS_MAP = {
    "expired": ("expired", "已过期"),
    "revoked": ("revoked", "已吊销"),
    "kid_revoked": ("revoked", "已吊销"),
    "kid_revoked_in_list": ("revoked", "已吊销"),
    "machine_mismatch": ("mismatch", "机器不匹配"),
    "format": ("corrupted", "码损坏"),
    "crc": ("corrupted", "码损坏"),
    "payload_bad": ("corrupted", "码损坏"),
    "empty": ("corrupted", "码损坏"),
    "sig_invalid": ("invalid", "授权码无效"),
    "unknown_kid": ("invalid", "授权码无效"),
    "ver_unknown": ("invalid", "授权码无效"),
    "edition_unknown": ("invalid", "授权码无效"),
    "expiry_before_issue": ("invalid", "授权码无效"),
    "max_windows_bad": ("invalid", "授权码无效"),
    "reserved_bad": ("invalid", "授权码无效"),
    "machine_fp_all_zero": ("invalid", "授权码无效"),
    "machine_fp_sparse": ("invalid", "授权码无效"),
    "flags_empty": ("invalid", "授权码无效"),
    "flags_unknown_bits": ("invalid", "授权码无效"),
    "clock_rollback_24h": ("clock_error", "时钟异常"),
    "clock_rollback_strikes": ("clock_error", "时钟异常"),
}


def _revocation_summary(revl: Optional[RevocationList]) -> Optional[dict]:
    if revl is None:
        return None
    try:
        import datetime as _dt
        issued = _dt.datetime.fromtimestamp(revl.issued_at, _dt.timezone.utc) + _dt.timedelta(hours=8)
        return {
            "version": revl.list_version,
            "issued_at": issued.date().isoformat(),
            "entries": len(revl.entries),
            "issuer_kid": revl.issuer_kid,
        }
    except Exception:
        return None


def build_license_status() -> dict:
    """构造控制台「授权」页所需的完整状态 JSON（可直接 json 序列化）。"""
    import time as _time
    from .codec import date_for_epoch_day, flags_to_names

    if is_dev_mode():
        return dev_mode_status()

    identity = get_machine_identity()
    state = LicenseState.load()
    code = load_license()
    revl = default_revocation_list()
    now_utc = _time.time()
    today_beijing = LicenseState.utc_to_beijing_day(now_utc)

    doc = {
        "ok": False,
        "status": "unlicensed",
        "status_label": "未授权",
        "machine_code": identity.code,
        "machine_fp": identity.fp.hex(),
        "license": None,
        "message": "尚未激活授权码",
        "detail": "",
        "warnings": [],
        "alert": None,
        "revocation": _revocation_summary(revl),
        "today": today_beijing.isoformat(),
        "paths": {
            "license_key": str(license_file_path()),
            "state": str(state_file_path()),
            "revocation": str(revocation_import_path()),
        },
    }
    if code is None:
        return doc

    result = verify_license_code(code, revl, identity, state)
    err = result.error
    # 刷新水位线（时钟阻断时不动状态）
    if not (err and err.code.startswith("clock_rollback")):
        try:
            state.touch()
            state.save()
        except Exception:
            pass

    payload = result.payload
    license_info = None
    if payload is not None:
        expiry_date = date_for_epoch_day(payload.expiry_day)
        issue_date = date_for_epoch_day(payload.issue_day)
        # 与校验一致：用有效时间（水位线与当前时间取较晚者）计算剩余天数
        effective_now = max(now_utc, state.last_seen_utc or 0.0)
        effective_today = LicenseState.utc_to_beijing_day(effective_now)
        days_left = (expiry_date - effective_today).days
        flags = list(result.summary_flags or flags_to_names(payload.flags))
        license_info = {
            "edition": payload.edition,
            "edition_name": EDITION_NAMES.get(payload.edition, f"未知({payload.edition})"),
            "serial": payload.serial,
            "kid": payload.kid,
            "issue_date": issue_date.isoformat(),
            "expiry_date": expiry_date.isoformat(),
            "days_remaining": days_left,
            "flags": flags,
            "flag_labels": [FLAG_LABELS.get(f, f) for f in flags],
            "max_windows": payload.max_windows,
        }
    doc["license"] = license_info
    doc["warnings"] = [
        {"code": i.code, "message": i.message}
        for i in result.issues if i.severity == Severity.WARN
    ]

    if result.ok:
        days_left = license_info["days_remaining"] if license_info else 0
        if 0 <= days_left <= EXPIRING_DAYS and license_info:
            doc["ok"] = True
            doc["status"] = "expiring"
            doc["status_label"] = "将到期"
            if days_left == 0:
                msg = f"授权将于今天（{license_info['expiry_date']}）到期，请及时续期。"
            else:
                msg = f"授权将在 {days_left} 天后到期（{license_info['expiry_date']}），请及时续期。"
            doc["message"] = msg
            doc["alert"] = {
                "type": "expiring",
                "days": days_left,
                "expiry": license_info["expiry_date"],
                "message": msg,
            }
        else:
            doc["ok"] = True
            doc["status"] = "valid"
            doc["status_label"] = "有效"
            doc["message"] = "授权有效"
        return doc

    err_code = err.code if err else ""
    status, label = _ERROR_STATUS_MAP.get(err_code, ("error", "授权异常"))
    doc["ok"] = False
    doc["status"] = status
    doc["status_label"] = label
    doc["message"] = err.message if err else "授权校验失败"
    doc["detail"] = err.detail if err else ""
    doc["alert"] = {
        "type": status,
        "message": doc["message"],
        "detail": doc["detail"],
    }
    return doc


# ---------------------------------------------------------------------------
# 打印辅助（CLI 友好输出）
# ---------------------------------------------------------------------------

_SEVERITY_COLOR = {
    Severity.OK:     "\033[32m",   # green
    Severity.WARN:   "\033[33m",   # yellow
    Severity.L1:     "\033[31m",   # red
    Severity.L2:     "\033[31m",
    Severity.L3:     "\033[31m",
}
_RESET = "\033[0m"


def _supports_color() -> bool:
    return os.environ.get("NO_COLOR") is None and os.environ.get("TERM") not in ("", "dumb")


def format_status_banner(result: VerificationResult, identity=None) -> str:
    """返回一段单行横幅：授权类型/到期/剩余/功能位。适合 CLI 启动时打印。"""
    if not result.ok:
        err = result.error
        return f"\033[31m[ReaDouLuo] 授权无效\033[0m — {err.message if err else '未知错误'}"
    p = result.payload
    flags = result.summary_flags or ()
    edition_map = {0: "个人版", 1: "专业版", 2: "团队版", 3: "试用版"}
    edition = edition_map.get(p.edition, f"未知({p.edition})")
    expiry = result.summary_expiry or "-"
    # 剩余天数
    try:
        from datetime import date, timedelta
        exp_dt = date.fromisoformat(expiry)
        today = date.today()
        remaining = (exp_dt - today).days
        if remaining < 0:
            remain_txt = "已过期"
        elif remaining == 0:
            remain_txt = "今天到期"
        else:
            remain_txt = f"剩余 {remaining} 天"
    except Exception:
        remain_txt = ""
    flag_str = "、".join(flags) if flags else "(无)"
    return (f"\033[32m[ReaDouLuo]\033[0m {edition} · 到期 {expiry}（{remain_txt}）"
            f" · 功能 [{flag_str}] · 窗口上限 {p.max_windows}")


def print_status_report(result: VerificationResult, identity=None) -> None:
    """多行详细状态输出，供 `license status` 使用。"""
    use_color = _supports_color()
    code = result.payload.serial if result.payload else None
    print("=" * 60)
    print("  ReaDouLuo 授权状态")
    print("=" * 60)
    if not result.ok:
        err = result.error
        level = err.severity.name if err else "?"
        msg = err.message if err else "未知错误"
        if use_color:
            col = _SEVERITY_COLOR.get(err.severity, "")
            print(f"  {col}[{level}] {msg}{_RESET}")
        else:
            print(f"  [{level}] {msg}")
        if err and err.detail:
            print(f"    详情：{err.detail}")
    else:
        p = result.payload
        edition_map = {0: "个人版", 1: "专业版", 2: "团队版", 3: "试用版"}
        print(f"  serial:       {p.serial}")
        print(f"  kid:          {p.kid}")
        print(f"  版本:         {edition_map.get(p.edition, '?')}")
        print(f"  功能:         {'、'.join(result.summary_flags) or '(无)'}")
        from .codec import date_for_epoch_day
        print(f"  签发日:       {date_for_epoch_day(p.issue_day)}")
        print(f"  到期日:       {date_for_epoch_day(p.expiry_day)}")
        try:
            from datetime import date
            remaining = (date.fromisoformat(result.summary_expiry) - date.today()).days
            print(f"  剩余天数:     {remaining}")
        except Exception:
            pass
        print(f"  窗口上限:     {p.max_windows}")
        print(f"  机器 fp:      {p.machine_fp.hex()}")
        if result.machine_code:
            print(f"  本机机器码:   {result.machine_code}")
    # 警告
    for iss in result.issues:
        if iss.severity == Severity.WARN:
            if use_color:
                print(f"  \033[33m[WARN] {iss.message}{_RESET}")
            else:
                print(f"  [WARN] {iss.message}")
    print("=" * 60)
