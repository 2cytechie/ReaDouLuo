"""授权校验总开关。

默认关闭（开发模式）：启动不再要求激活，也不按授权状态/功能位拦截任何功能；
界面与 `/api/license/status` 明确显示「开发模式，授权校验已关闭」，激活入口保留但不强制。

需要恢复原有授权校验时，设置环境变量：
    REA_DOULUO_LICENSE_ENFORCE=1   # 也接受 true / yes / on
未设置或为 0/false/off 时均为开发模式。
"""
from __future__ import annotations

import os

LICENSE_ENFORCE_ENV = "REA_DOULUO_LICENSE_ENFORCE"
DEV_MODE_STATUS = "dev_mode"
DEV_MODE_LABEL = "开发模式，授权校验已关闭"
DEV_MODE_MESSAGE = "启动与功能不再要求激活，激活入口保留但不强制。"
DEV_MODE_DETAIL = f"如需恢复授权校验，请设置环境变量 {LICENSE_ENFORCE_ENV}=1 后重启。"

_TRUE_VALUES = {"1", "true", "yes", "on"}


def is_license_enforcement_enabled() -> bool:
    raw = (os.environ.get(LICENSE_ENFORCE_ENV) or "").strip().lower()
    return raw in _TRUE_VALUES


def is_dev_mode() -> bool:
    return not is_license_enforcement_enabled()


def dev_mode_status() -> dict:
    """开发模式状态 JSON（与 build_license_status 返回结构保持一致，不依赖 cryptography）。"""
    import time as _time

    # v1.24：开发模式不需要机器码，也绝不在此采集机器码（Windows 采集会串行启动多条
    # PowerShell，每条最长 5s，采集主板/CPU/卷序列号/MachineGuid；此前在
    # /api/bootstrap、/api/license/status 与启动前都会被调用，导致桌面窗口打开前
    # 长时间无响应，用户日志停在“启动桌面壳”之后）。需要激活/强制校验时由
    # activate_license_code()/build_license_status() 按需采集（已加进程内缓存）。
    machine_code = ""
    machine_fp = ""

    today = ""
    paths = {}
    try:
        from .state import LicenseState, state_file_path
        today = LicenseState.utc_to_beijing_day(_time.time()).isoformat()
        base = state_file_path().parent
        paths = {
            "license_key": str(base / "license.key"),
            "state": str(state_file_path()),
            "revocation": str(base / "revocation.bin"),
        }
    except Exception:
        pass

    return {
        "ok": True,
        "status": DEV_MODE_STATUS,
        "status_label": DEV_MODE_LABEL,
        "machine_code": machine_code,
        "machine_fp": machine_fp,
        "license": None,
        "message": DEV_MODE_MESSAGE,
        "detail": DEV_MODE_DETAIL,
        "warnings": [],
        "alert": None,
        "revocation": None,
        "today": today,
        "paths": paths,
    }
