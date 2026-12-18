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


def save_license(code_text: str) -> None:
    """写入用户粘贴的授权码。"""
    p = license_file_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".key.tmp")
    tmp.write_text(code_text.strip() + "\n", encoding="utf-8")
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
    identity/state 为 None 时用本机默认值。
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
        state = LicenseState()
    return verify_license_code(
        code_text=code,
        revocation_list=revl,
        identity=identity,
        state=state,
        skip_clock=skip_clock,
        skip_expiry=skip_expiry,
    )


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
