"""机器码采集与匹配。

docs/16 §2 四因子方案：P 主板 UUID / D 系统盘卷序列号 / C CPU / G MachineGuid。
每个因子 BLAKE2s-256 后截 20 bit 标签；打包 10 B + CRC-16 + Crockford Base32。

实现约束：
- 采集层尽量快，不做网络请求；单个因子取不到视为缺失（标签 0）。
- 原始硬件值不落盘、不返回给 API、不上传。
- Windows 优先；Linux 走 /sys 降级，macOS / Windows Server 未覆盖（Windows Server 需单独适配）。
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
import re
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

from .codec import (
    b32_encode, b32_decode, crc16_ccitt, MACHINE_CODE_PREFIX,
    MACHINE_FACTOR_ORDER,
)

# 盐（公开域分离常量）—— 不是密钥，仅避免与其他用途哈希混用
_APP_SALT = b"ReaDouLuo-MachineCode-v1"
_FACTOR_NAMES = {"P": "主板/固件 UUID", "D": "系统盘卷序列号", "C": "CPU 特征", "G": "Windows MachineGuid"}
_PLACEHOLDER_UPERCUT = {
    "TO BE FILLED BY O.E.M.", "TOBEFILLEDBYOEM", "DEFAULT STRING", "SYSTEM SERIAL NUMBER",
    "NOT APPLICABLE", "N/A", "NONE", "UNKNOWN", "NOT SET", "00020003-0004-0005-0006-000700080009",
    "DEMO-MACHINE", "DEMO",
}

_MACHINE_CODE_BYTES = 12   # 10 B tags + 2 B CRC


# ---------------------------------------------------------------------------
# 四因子采集
# ---------------------------------------------------------------------------
def _run(cmd) -> str:
    try:
        kw = {"capture_output": True, "text": True, "timeout": 5}
        if os.name == "nt":
            # 避免 Windows 上采集机器码时反复弹出黑色 PowerShell 窗口/抢占焦点
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        p = subprocess.run(cmd, **kw)
        if p.returncode != 0:
            return ""
        return p.stdout.strip()
    except Exception:
        return ""


def _is_placeholder(raw: str) -> bool:
    if not raw:
        return True
    s = raw.strip().upper()
    # 全 0 / 全 F
    compact = s.replace("-", "").replace("{", "").replace("}", "").replace(" ", "")
    if all(c in "0F" for c in compact) and len(compact) >= 8:
        return True
    # 单字节重复（如 1111...）
    if len(compact) >= 8 and all(c == compact[0] for c in compact):
        return True
    if s in _PLACEHOLDER_UPERCUT:
        return True
    return False


def _normalize_uuid(raw: str) -> str:
    """去掉前后花括号、多余空白，统一大写；保留内部连字符。"""
    if not raw:
        return ""
    s = raw.strip().strip("{}").replace(" ", "").upper()
    # Windows 常给无连字符版本；我们统一为 8-4-4-4-12 便于比较
    compact = s.replace("-", "")
    if len(compact) == 32:
        s = f"{compact[0:8]}-{compact[8:12]}-{compact[12:16]}-{compact[16:20]}-{compact[20:32]}"
    return s


def _normalize_serial(raw: str) -> str:
    if not raw:
        return ""
    s = raw.strip().strip().replace(" ", "").upper()
    # 十六进制卷序列号常见 8 或 16 位
    if s and all(c in "0123456789ABCDEF" for c in s):
        return s
    return s


def _capture_windows_factor_P() -> str:
    """主板 UUID。优先 CIM，降级 WMI，再降级 GetVolumeInformationW 不可能的东西。"""
    # PowerShell CIM（快）
    ps = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
               "(Get-CimInstance Win32_ComputerSystemProduct).UUID"])
    if ps and not _is_placeholder(ps):
        return _normalize_uuid(ps)
    ps2 = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                "(Get-WmiObject Win32_ComputerSystemProduct).UUID"])
    if ps2 and not _is_placeholder(ps2):
        return _normalize_uuid(ps2)
    # SMBIOS fallback（需要管理员读 56 字节偏移，略复杂；暂用 WMI 覆盖）
    return ""


def _capture_windows_factor_D() -> str:
    """系统盘卷序列号（8 位十六进制）。"""
    root = os.environ.get("SystemDrive", "C:") + "\\"
    # 方法 1：ctypes GetVolumeInformationW
    try:
        buf_name = ctypes.create_unicode_buffer(260)
        buf_fs = ctypes.create_unicode_buffer(260)
        serial = ctypes.c_ulonglong(0)
        ret = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root), buf_name, 260,
            ctypes.byref(serial), None, None,
            buf_fs, 260,
        )
        if ret:
            s = format(serial.value, "016X")[-8:]  # 取低 8 位常见展示
            if s and not _is_placeholder(s):
                return s
    except Exception:
        pass
    # 方法 2：PowerShell（仅查询卷序列号，避免注册表标志位被当成序列号）
    ps = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
               "Get-Volume -DriveLetter ($env:SystemDrive -replace ':','') 2>$null | Select -ExpandProperty SerialNumber"])
    if ps:
        for line in reversed(ps.splitlines()):
            line = line.strip()
            if re.fullmatch(r"[0-9A-Fa-f]{1,16}", line):
                try:
                    val = _normalize_serial(format(int(line, 16), "016X")[-8:])
                except ValueError:
                    continue
                if val and not _is_placeholder(val):
                    return val
    return ""


def _capture_windows_factor_C() -> str:
    ps = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
               "$p=Get-CimInstance Win32_Processor; if($p) { $p.ProcessorId + '|' + $p.Name + '|' + $p.NumberOfCores }"])
    if ps and not _is_placeholder(ps):
        return ps.strip()
    return ""


def _capture_windows_factor_G() -> str:
    """MachineGuid（注册表）。"""
    ps = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
               "(Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Cryptography').MachineGuid"])
    if ps and not _is_placeholder(ps):
        return _normalize_uuid(ps)
    return ""


def _capture_linux() -> Dict[str, str]:
    """Linux 降级实现。映射：P→DMI product_uuid；D→根文件系统 UUID；C→/proc/cpuinfo；G→/etc/machine-id。"""
    def read(p: str) -> str:
        try:
            return Path(p).read_text(encoding="utf-8", errors="ignore").strip()
        except Exception:
            return ""
    out: Dict[str, str] = {}
    out["P"] = read("/sys/class/dmi/id/product_uuid")
    if _is_placeholder(out["P"]):
        out["P"] = ""
    out["D"] = read("/proc/diskuuid/root") or ""
    if not out["D"]:
        # lsblk + blkid
        blk = _run(["blkid", "-o", "value", "-s", "UUID"])
        out["D"] = blk
    if _is_placeholder(out["D"]):
        out["D"] = ""
    cpu_id = read("/proc/cpuinfo")
    # 简化：取 model name + physical id 拼接
    model = ""
    phys_ids = set()
    for line in cpu_id.splitlines():
        if line.startswith("model name"):
            model = line.split(":", 1)[1].strip()
        elif line.startswith("physical id"):
            phys_ids.add(line.split(":", 1)[1].strip())
    out["C"] = f"{model}|phys={len(phys_ids) or 1}"
    out["G"] = read("/etc/machine-id") or read("/var/lib/dbus/machine-id")
    return out


def capture_factors() -> Dict[str, str]:
    """返回四因子原始归一化值（缺失的映射为空串）。"""
    os_name = platform.system()
    out = {"P": "", "D": "", "C": "", "G": ""}
    if os_name == "Windows":
        out["P"] = _capture_windows_factor_P()
        out["D"] = _capture_windows_factor_D()
        out["C"] = _capture_windows_factor_C()
        out["G"] = _capture_windows_factor_G()
    elif os_name == "Linux":
        out.update(_capture_linux())
    # 其他平台：所有因子视为缺失（返回 0 标签），客户端无法生成可靠机器码
    for k in list(out.keys()):
        if _is_placeholder(out[k]):
            out[k] = ""
    return out


# ---------------------------------------------------------------------------
# 标签摘要（20 bit × 4 → 10 B）
# ---------------------------------------------------------------------------
def factor_tag(factor: str, raw: str) -> int:
    """对某因子原始值算 20 bit 标签（0 表示缺失/占位）。"""
    if not raw:
        return 0
    d = hashlib.blake2s(
        b"ReaDouLuo-MC-v1\x00" + factor.encode() + b"\x00" + raw.encode("utf-8"),
        digest_size=32, key=_APP_SALT,
    ).digest()
    t = int.from_bytes(d[:3], "big") >> 4  # 20 bit
    return t or 1  # 0 留给"缺失"


def pack_machine_fp(tags: Dict[str, int]) -> bytes:
    """把 P/D/C/G 四个 20 bit 标签打成 10 字节（大端位序）。"""
    out = bytearray()
    val = 0
    for f in MACHINE_FACTOR_ORDER:
        t = tags.get(f, 0) & 0xFFFFF
        val = (val << 20) | t
    out = val.to_bytes(10, "big")
    return bytes(out)


def unpack_machine_fp(fp: bytes) -> Dict[str, int]:
    if len(fp) != 10:
        raise ValueError("machine_fp 必须 10 字节")
    v = int.from_bytes(fp, "big")
    out = {}
    for f in MACHINE_FACTOR_ORDER:
        out[f] = (v >> 60) & 0xFFFFF
        v = v << 20
    return out


@dataclass
class MachineIdentity:
    factors: Dict[str, str]     # 归一化原始值（仅用于诊断，切勿落盘/上传）
    tags: Dict[str, int]        # 20 bit 标签
    fp: bytes                   # 10 B 打包
    code: str                   # 字符串机器码 RD1-...

    def non_zero_tags(self) -> int:
        return sum(1 for t in self.tags.values() if t != 0)


_IDENTITY_CACHE: Optional[MachineIdentity] = None


def clear_machine_identity_cache() -> None:
    """清空机器码缓存（测试/硬件变化时使用）。"""
    global _IDENTITY_CACHE
    _IDENTITY_CACHE = None


def get_machine_identity() -> MachineIdentity:
    # v1.24：进程内缓存一次采集结果，避免每次 /api/license/status /api/bootstrap 都重跑 PowerShell。
    global _IDENTITY_CACHE
    if _IDENTITY_CACHE is not None:
        return _IDENTITY_CACHE
    factors = capture_factors()
    tags = {f: factor_tag(f, factors.get(f, "")) for f in MACHINE_FACTOR_ORDER}
    fp = pack_machine_fp(tags)
    body = fp + crc16_ccitt(fp)
    raw = b32_encode(body)  # 10 B → 16 字符？10*8=80 bit → 16*5=80 bit → 16 字符
    # 12 B = 96 bit → 20 * 5 = 100 bit → 尾部 4 bit 零填充 → 20 字符 ✓
    code = MACHINE_CODE_PREFIX + "-".join(raw[i:i + 5] for i in range(0, len(raw), 5))
    _IDENTITY_CACHE = MachineIdentity(factors=factors, tags=tags, fp=fp, code=code)
    return _IDENTITY_CACHE


def decode_machine_code(code: str) -> Tuple[bytes, Dict[str, int]]:
    """从字符串机器码反解出 12 B（含 CRC）和标签字典；不校验标签有效性。"""
    body = b32_decode(code, expected_bytes=_MACHINE_CODE_BYTES, name="机器码")
    fp = body[:10]
    crc = body[10:]
    if crc16_ccitt(fp) != crc:
        raise ValueError("机器码 CRC 不匹配")
    tags = unpack_machine_fp(fp)
    return fp, tags


# ---------------------------------------------------------------------------
# 匹配（2-of-4 且必须含 P 或 D）
# ---------------------------------------------------------------------------
def match_machine(fp_or_code: bytes | str, identity: MachineIdentity = None) -> Tuple[bool, Dict[str, str]]:
    """判断授权码里的 machine_fp 与当前机器是否匹配。

    通过条件：
      - 命中（本地 tag == 载荷 tag 且均非 0）的因子数 ≥ 2，
      - 并且至少命中 P（主板）或 D（系统盘）之一，
      - 例外：若当前机器 P 和 D 都取不到（平台不支持 / 占位），**并且**载荷里 P、D 也是 0
        （签发端也取不到），则任意 2 个弱因子命中即可。

    返回 (通过, 诊断字典)。诊断字典含每个因子的本地值/载荷值/是否命中。
    """
    if identity is None:
        identity = get_machine_identity()
    if isinstance(fp_or_code, str):
        fp, _ = decode_machine_code(fp_or_code)
    else:
        fp = fp_or_code
    tags_offered = unpack_machine_fp(fp)
    diag = {}
    hit = 0
    hit_P = hit_D = False
    for f in MACHINE_FACTOR_ORDER:
        local_t = identity.tags.get(f, 0)
        offer_t = tags_offered.get(f, 0)
        same = (local_t != 0 and offer_t != 0 and local_t == offer_t)
        diag[f] = {"本地": hex(local_t), "载荷": hex(offer_t), "命中": same}
        if same:
            hit += 1
            if f == "P": hit_P = True
            if f == "D": hit_D = True
    # 当前机器和载荷里 P、D 都缺失 → 放宽规则，接受任意 2 个命中（同平台同不支持）
    both_missing_strong = (
        identity.tags.get("P", 0) == 0 and identity.tags.get("D", 0) == 0
        and tags_offered.get("P", 0) == 0 and tags_offered.get("D", 0) == 0
    )
    pass_ = hit >= 2 and (hit_P or hit_D or both_missing_strong)
    return pass_, diag
