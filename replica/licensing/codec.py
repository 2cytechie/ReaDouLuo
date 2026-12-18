"""授权码编解码 / 校验位 / 载荷结构。

本模块完全是纯字节处理：
- Crockford Base32 编码 / 解码（含规范化：I/L→1、O→0、前缀剥离、连字符/空白忽略）
- CRC-16/CCITT-FALSE 计算
- 授权码 Payload（34 B）与 MachineCode（12 B）的 encode/decode

不做签名、不做验签逻辑（见 verify.py）。不读取任何硬件、文件、网络。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Tuple

# ---------------------------------------------------------------------------
# Crockford Base32
# ---------------------------------------------------------------------------
CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_CROCKFORD_INDEX = {c: i for i, c in enumerate(CROCKFORD_ALPHABET)}
# 规范化时易混字符映射
_AMBIGUOUS_MAP = {"I": "1", "L": "1", "O": "0"}

MACHINE_CODE_PREFIX = "RD1-"
LICENSE_CODE_PREFIX = "RDLC1-"


def _normalize_chars(text: str, allowed_chars: str = None) -> str:
    """移除前缀、连字符、空白；I/L→1，O→0；转大写。

    仅返回可能属于 Crockford 的字符；出现 U 或其他非法字符则在调用侧判为错误。
    """
    if text is None:
        raise ValueError("输入为空")
    s = str(text).strip().upper()
    # 去掉已知前缀（两种都试，命中后跳过）
    for prefix in (MACHINE_CODE_PREFIX, LICENSE_CODE_PREFIX):
        if s.startswith(prefix):
            s = s[len(prefix):]
            break
    out = []
    for ch in s:
        if ch in ("-", " ", "\t", "\r", "\n"):
            continue
        if ch in _AMBIGUOUS_MAP:
            out.append(_AMBIGUOUS_MAP[ch])
        elif ch in _CROCKFORD_INDEX:
            out.append(ch)
        elif ch == "U":
            raise ValueError(f"含非法字符 'U'：易混字 O 映射为 0，请检查复制")
        else:
            raise ValueError(f"含非法字符 {ch!r}（Crockford Base32 不接受）")
    return "".join(out)


def b32_encode(data: bytes) -> str:
    """将 bytes 以 Crockford Base32 编码输出。输入长度任意，输出字符数自动补齐到 5 bit 对齐。"""
    bits = "".join(f"{b:08b}" for b in data)
    pad = (-len(bits)) % 5
    bits += "0" * pad
    if pad:
        # Crockford 允许填充（'=' 是其一，但我们不写；解码时校验末 n 位必须是 0）
        pass
    return "".join(CROCKFORD_ALPHABET[int(bits[i:i + 5], 2)] for i in range(0, len(bits), 5))


def b32_decode(text: str, expected_bytes: int = None, name: str = "数据") -> bytes:
    """解码规范化后的 Crockford 字符串。

    expected_bytes 用来校验期望长度（授权码 100，机器码 12）。超出/不足都报 ValueError。
    """
    norm = _normalize_chars(text)
    if not norm:
        raise ValueError(f"{name} 为空")
    # 长度必须是 5 的倍数
    if len(norm) % 5 != 0:
        raise ValueError(f"{name} 字符数不是 5 的倍数（当前 {len(norm)}）")
    bits = "".join(f"{_CROCKFORD_INDEX[c]:05b}" for c in norm)
    byte_count = len(bits) // 8
    if len(bits) % 8 != 0:
        # 末尾有 1..7 bit 填充位；必须全为 0（Crockford 标准）
        tail = bits[byte_count * 8:]
        if tail.strip("0"):
            raise ValueError(f"{name} 尾部填充位非 0")
    if expected_bytes is not None and byte_count != expected_bytes:
        raise ValueError(f"{name} 解码后应为 {expected_bytes} 字节，实际 {byte_count}")
    data = bytes(int(bits[i:i + 8], 2) for i in range(0, byte_count * 8, 8))
    return data


def group_chars(text: str, width: int = 5) -> str:
    """把纯字符串按 width 分组，连字符分隔。"""
    return "-".join(text[i:i + width] for i in range(0, len(text), width))


def format_machine_code(raw_chars: str) -> str:
    return MACHINE_CODE_PREFIX + group_chars(raw_chars, 5)


def format_license_code(raw_chars: str, per_line: int = 32) -> str:
    """按 docs/16 示例：4 行，每行 8 组。单行时 per_line=0 即整串。"""
    grouped = group_chars(raw_chars, 5)
    if per_line <= 0:
        return LICENSE_CODE_PREFIX + grouped
    # 每行 8 组，即 40 字符 + 7 个连字符 = 47 个（加前缀 6 字符后首行 53 字符）
    groups = grouped.split("-")
    lines = ["-".join(groups[i:i + per_line]) for i in range(0, len(groups), per_line)]
    lines[0] = LICENSE_CODE_PREFIX + lines[0]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CRC-16/CCITT-FALSE
# ---------------------------------------------------------------------------
def crc16_ccitt(data: bytes) -> bytes:
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if (crc & 0x8000) else (crc << 1) & 0xFFFF
    return crc.to_bytes(2, "big")


def crc_matches(data: bytes, crc: bytes) -> bool:
    if len(crc) != 2:
        return False
    return crc16_ccitt(data) == crc


# ---------------------------------------------------------------------------
# 载荷定义
# ---------------------------------------------------------------------------
PAYLOAD_LEN = 34
SIGNATURE_LEN = 64
CRC_LEN = 2
LICENSE_BYTE_LEN = PAYLOAD_LEN + SIGNATURE_LEN + CRC_LEN  # 100
LICENSE_B32_LEN = 160  # 800 bit / 5
LICENSE_MAGIC = b"ReaDouLuo-License-v1\x00"  # 域分离，含终止 0
MACHINE_FACTOR_ORDER = ("P", "D", "C", "G")  # 主板/系统盘/CPU/MachineGuid，各 20 bit = 10 B


# 日期起点（相对 2020-01-01 天数）—— 仅作编码基准，不是安全值
def epoch_day_for(date) -> int:
    """date: datetime.date 或 datetime.datetime（按北京时间 UTC+8 的天）。返回 uint16。"""
    import datetime as _dt
    if isinstance(date, _dt.datetime):
        # 统一按本地日期；签发端/客户端都固定用北京时间天
        date = date.astimezone().date() if date.tzinfo else date.date()
    base = _dt.date(2020, 1, 1)
    d = (date - base).days
    if d < 0 or d > 0xFFFF:
        raise ValueError(f"日期超出编码范围：{date}")
    return d


def date_for_epoch_day(day: int):
    import datetime as _dt
    return _dt.date(2020, 1, 1) + _dt.timedelta(days=int(day))


def read_big_uint(data: bytes, offset: int, size: int) -> int:
    return int.from_bytes(data[offset:offset + size], "big")


@dataclass(frozen=True)
class Payload:
    """授权码载荷（34 字节签名覆盖对象）。

    字段布局与 docs/16 §3 一致；所有整数大端；机器指纹为 4 因子 20 bit 打包。
    """
    ver: int
    kid: int
    machine_fp: bytes            # 10 B
    edition: int                 # 4 bit
    flags: int                   # 12 bit
    issue_day: int               # 相对 2020-01-01 的天数
    expiry_day: int              # 同上
    max_windows: int             # 1..64，255 表示不限
    serial: int                  # uint32 单调
    batch: int                   # uint16
    note_hash: bytes             # 8 B，无备注为全 0
    reserved: int = 0            # v1 必须为 0

    # --- 派生 ----------------------------------------------------------------
    @property
    def edition_flags(self) -> int:
        return ((self.edition & 0xF) << 12) | (self.flags & 0xFFF)

    def edition_name(self) -> str:
        return {0: "个人版", 1: "专业版", 2: "团队版", 3: "试用版"}.get(self.edition, f"edition={self.edition}")

    def has_flag(self, name: str) -> bool:
        return bool(self.flags & (1 << _FLAG_BIT(name)))

    def flag_names(self) -> Tuple[str, ...]:
        return tuple(n for n in _FLAGS.keys() if self.has_flag(n))

    # --- 编解码 --------------------------------------------------------------
    def encode(self) -> bytes:
        if not (0 <= self.ver < 256):
            raise ValueError("ver 越界")
        if not (1 <= self.kid <= 255):
            raise ValueError("kid 越界（必须 1..255）")
        if len(self.machine_fp) != 10:
            raise ValueError("machine_fp 长度必须 10")
        if not (0 <= self.edition <= 3):
            raise ValueError("edition 越界（v1 仅 0..3）")
        if self.flags & ~0xFFF:
            raise ValueError("flags 越界（必须 ≤12 bit）")
        if self.expiry_day < self.issue_day:
            raise ValueError("expiry_day 不得早于 issue_day")
        if self.expiry_day - self.issue_day > 0xFFFF:
            raise ValueError("有效期超出编码范围")
        if not (1 <= self.max_windows <= 64 or self.max_windows == 255):
            raise ValueError("max_windows 必须在 1..64 或 =255")
        if not (0 <= self.serial <= 0xFFFFFFFF):
            raise ValueError("serial 越界")
        if not (0 <= self.batch <= 0xFFFF):
            raise ValueError("batch 越界")
        if len(self.note_hash) != 8:
            raise ValueError("note_hash 长度必须 8")
        if self.reserved != 0:
            raise ValueError("reserved v1 必须为 0")
        return b"".join([
            bytes([self.ver, self.kid]),
            self.machine_fp,
            self.edition_flags.to_bytes(2, "big"),
            self.issue_day.to_bytes(2, "big"),
            self.expiry_day.to_bytes(2, "big"),
            bytes([self.max_windows]),
            self.serial.to_bytes(4, "big"),
            self.batch.to_bytes(2, "big"),
            self.note_hash,
            bytes([self.reserved]),
        ])


def decode_payload(buf: bytes) -> Payload:
    if len(buf) != PAYLOAD_LEN:
        raise ValueError(f"载荷长度应为 {PAYLOAD_LEN}，实际 {len(buf)}")
    ver = buf[0]
    kid = buf[1]
    machine_fp = buf[2:12]
    ef = read_big_uint(buf, 12, 2)
    issue_day = read_big_uint(buf, 14, 2)
    expiry_day = read_big_uint(buf, 16, 2)
    max_windows = buf[18]
    serial = read_big_uint(buf, 19, 4)
    batch = read_big_uint(buf, 23, 2)
    note_hash = buf[25:33]
    reserved = buf[33]
    edition = (ef >> 12) & 0xF
    flags = ef & 0xFFF
    return Payload(ver=ver, kid=kid, machine_fp=bytes(machine_fp),
                   edition=edition, flags=flags,
                   issue_day=issue_day, expiry_day=expiry_day,
                   max_windows=max_windows, serial=serial, batch=batch,
                   note_hash=bytes(note_hash), reserved=reserved)


# ---------------------------------------------------------------------------
# 功能位命名与 bit
# ---------------------------------------------------------------------------
_FLAGS = {
    "login": 0,    # 上号器登录 / 生成直连
    "daily": 1,    # 日常：图像驱动任务
    "multi": 2,    # 多开（>1 窗口）
    "sync": 3,     # 窗口同步（预留）
    "speed": 4,    # 倍速（预留）
    "batch": 5,    # 批量（预留）
}

KNOWN_FLAGS_MASK = (1 << len(_FLAGS)) - 1   # v1 全部 6 位


def _FLAG_BIT(name: str) -> int:
    if name not in _FLAGS:
        raise ValueError(f"未知功能位 {name!r}，可用：{', '.join(_FLAGS)}")
    return _FLAGS[name]


def flags_from_names(names) -> int:
    out = 0
    for n in names:
        out |= 1 << _FLAG_BIT(n)
    return out


def flags_to_names(flags: int) -> Tuple[str, ...]:
    return tuple(n for n, bit in _FLAGS.items() if flags & (1 << bit))


def build_license_bytes(payload: Payload, signature: bytes) -> bytes:
    """把 payload + signature + CRC-16 拼成完整授权码字节（100 B）。"""
    if len(signature) != SIGNATURE_LEN:
        raise ValueError(f"签名长度必须 {SIGNATURE_LEN}")
    body = payload.encode() + signature
    crc = crc16_ccitt(body)
    return body + crc


def split_license_bytes(buf: bytes) -> Tuple[bytes, bytes, bytes]:
    """完整 100 B → (payload, signature, crc)；不校验。"""
    if len(buf) != LICENSE_BYTE_LEN:
        raise ValueError(f"授权码字节数必须 {LICENSE_BYTE_LEN}")
    return buf[:PAYLOAD_LEN], buf[PAYLOAD_LEN:PAYLOAD_LEN + SIGNATURE_LEN], buf[PAYLOAD_LEN + SIGNATURE_LEN:]


def sign_domain_message(payload_bytes: bytes) -> bytes:
    """Ed25519 签名/验签的原始消息（含域分离）。"""
    return LICENSE_MAGIC + payload_bytes
