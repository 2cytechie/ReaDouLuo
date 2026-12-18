"""客户端运行时授权状态与时钟水位线。

v1 采用简单 JSON 状态文件（%LOCALAPPDATA%/ReaDouLuo/license.state 或 ~/.rea_douluo/license.state），
**不做** Windows DPAPI —— 提高门槛但不保证安全，且 Linux/macOS 无 DPAPI；统一路径即可。

保护策略：
- 每次启动/每 10 分钟/正常退出时更新 `last_seen_utc = max(old, now_utc)`；
- 系统时间回拨幅度 > 5 分钟即判定，幅度 > 24 小时或 30 天内 ≥ 3 次则阻断；
- 状态文件损坏/缺失时用当前 UTC 重新初始化，可被攻击者清空绕过。

已知残余风险：攻击者可同时回拨时间并删除状态文件 —— 离线无法 100% 阻止。
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import platform
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional, Tuple, List


def _state_dir() -> Path:
    # 开发/测试隔离：可把授权码、水位线、吊销列表重定向到独立目录（不影响校验逻辑，不是绕过开关）
    override = os.environ.get("REA_DOULUO_HOME")
    if override:
        return Path(override).expanduser()
    if platform.system() == "Windows":
        root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(root) / "ReaDouLuo"
    return Path.home() / ".rea_douluo"


def state_file_path() -> Path:
    return _state_dir() / "license.state"


def _now_utc() -> float:
    return _dt.datetime.now(_dt.timezone.utc).timestamp()


def _tz_shifted_day(d: _dt.datetime) -> _dt.date:
    """把 UTC 时间当作北京时间 (UTC+8) 的天来算 —— 与 docs/16 固定 UTC+8 的约定一致。"""
    # 为了简单统一，签发端与客户端都把“当前 UTC 时间 + 8 小时”当作“本地天”
    bt = d.astimezone(_dt.timezone.utc) + _dt.timedelta(hours=8)
    return bt.date()


@dataclass
class LicenseState:
    last_seen_utc: float = 0.0             # 见过的最大 UTC 时间戳（秒）
    rollback_strikes: List[float] = field(default_factory=list)   # 30 天窗口内的回拨发生时间戳
    revoked_kid_version_seen: int = 0      # 已见过的最高吊销列表版本
    last_reminder: dict = field(default_factory=dict)   # {expiry_day_str: last_seen_date_str}
    last_revocation_refresh: str = ""       # YYYY-MM-DD
    license_serial: int = 0                 # 当前授权 serial（用于变更检测）

    # --- 序列化 -------------------------------------------------------------
    @classmethod
    def load(cls, path: Path = None) -> "LicenseState":
        p = path or state_file_path()
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        except Exception:
            return cls()

    def save(self, path: Path = None) -> None:
        p = path or state_file_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".state.tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)

    # --- 水位线更新 ---------------------------------------------------------
    def touch(self, now_utc: float = None) -> None:
        t = now_utc or _now_utc()
        if t > self.last_seen_utc:
            self.last_seen_utc = t

    def current_effective_time(self, now_utc: float = None) -> Tuple[float, str, Optional[float]]:
        """返回 (effective_now_utc, 状态描述, 回拨幅度秒 or None)。

        状态值：ok（正常）/ warn（≤24h 回拨）/ warn_strikes（短时间多次）/ block_24h / block_strikes。
        """
        t = now_utc or _now_utc()
        waterline = self.last_seen_utc or t
        gap = waterline - t  # 正表示系统时钟被拨回
        if gap < 0:
            # 时钟跳前 —— 按 docs/16 视为正常（可能时区调整/用户主动）
            return t, "ok", None

        # 容差 5 分钟
        if gap <= 5 * 60:
            return max(t, waterline), "ok", None

        # 记一次 strike（30 天窗口内）
        window = 30 * 24 * 3600
        self.rollback_strikes = [s for s in self.rollback_strikes if t - s <= window]
        self.rollback_strikes.append(t)
        self.touch(t)  # 水位线更新
        self.save()

        if gap > 24 * 3600:
            return waterline, "block_24h", gap
        if len(self.rollback_strikes) >= 3:
            return waterline, "block_strikes", gap
        return waterline, "warn", gap

    # --- 日期工具 -----------------------------------------------------------
    @staticmethod
    def utc_to_beijing_day(t: float) -> _dt.date:
        return _tz_shifted_day(_dt.datetime.fromtimestamp(t, _dt.timezone.utc))
