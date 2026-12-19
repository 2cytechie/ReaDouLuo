"""吊销列表（Ed25519 签名的二进制快照）。

格式见 docs/16 §8.1：Magic RDRL1 (4B) + list_version (4B) + issued_at (4B) + issuer_kid (1B)
+ revoked_kids_count (1B) + revoked_kids (1B × K) + entry_count (4B) + entries (8B × N)
+ signature Ed25519 (64B) + CRC-16 (2B)。

签名域分离：b"ReaDouLuo-Revocation-v1\\x00" + 前面全部（不包含 CRC）。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .codec import crc16_ccitt, crc_matches
from .trusted import load_public_key


REVOCATION_MAGIC = b"RDRL1"  # 5 bytes, 包含末尾数字 1
REVOCATION_SIG_DOMAIN = b"ReaDouLuo-Revocation-v1\x00"
SIG_LEN = 64
CRC_LEN = 2

REASON_NAMES = {
    0: "换机/解绑", 1: "退款", 2: "泄露/盗版", 3: "滥用/违规", 4: "其他", 5: "密钥轮换",
}


@dataclass
class RevocationList:
    list_version: int
    issued_at: int                   # Unix 秒（签发端生成时间）
    issuer_kid: int
    revoked_kids: Tuple[int, ...]    # 被吊销的签发密钥 kid 列表
    entries: Tuple["RevocationEntry", ...]
    signature: bytes                 # 仅用于记录，验签后才持有本对象

    def revoked_serials(self) -> Tuple[int, ...]:
        return tuple(e.serial for e in self.entries)

    def contains_serial(self, serial: int) -> bool:
        # 简单线性扫描；吊销规模 ≤1 万条时可接受。若后续 >1 万，签发端可输出二进制搜索友好格式。
        for e in self.entries:
            if e.serial == serial:
                return True
        return False


@dataclass
class RevocationEntry:
    serial: int                      # uint32
    revoked_day: int                 # 相对 2020-01-01 天数，uint16
    reason: int                      # 0..5
    reserved: int = 0                # v1 必须 0


def _parse_head(buf: bytes) -> Tuple[int, int, int, int, Tuple[int, ...], int]:
    if len(buf) < 15:
        raise ValueError("吊销列表过短")
    magic = buf[:5]
    if magic != REVOCATION_MAGIC:
        raise ValueError(f"吊销列表 magic 不匹配：{magic!r}")
    list_version = struct.unpack(">I", buf[5:9])[0]
    issued_at = struct.unpack(">I", buf[9:13])[0]
    issuer_kid = buf[13]
    k_count = buf[14]
    p = 15
    if p + k_count + 4 > len(buf):
        raise ValueError("吊销列表头部截断")
    revoked_kids = tuple(buf[p:p + k_count])
    p += k_count
    entry_count = struct.unpack(">I", buf[p:p + 4])[0]
    p += 4
    expected_total = p + entry_count * 8
    if len(buf) != expected_total:
        raise ValueError(f"吊销列表 entries 长度不匹配：需要 {expected_total}，实际 {len(buf)}")
    # entries
    entries = []
    for _ in range(entry_count):
        serial, r_day, reason, reserved = struct.unpack(">IHBB", buf[p:p + 8])
        entries.append(RevocationEntry(serial, r_day, reason, reserved))
        p += 8
    return list_version, issued_at, issuer_kid, revoked_kids, entries, p


def decode_revocation(buf: bytes) -> RevocationList:
    """解析二进制吊销列表；不验签不校验 CRC —— 调用方先用 verify_revocation。"""
    if len(buf) < 12 + SIG_LEN + CRC_LEN:
        raise ValueError("吊销列表过短，至少 78 字节")
    crc = buf[-CRC_LEN:]
    sig = buf[-(CRC_LEN + SIG_LEN):-CRC_LEN]
    body = buf[:-(CRC_LEN + SIG_LEN)]
    if not crc_matches(buf[:-CRC_LEN], crc):
        raise ValueError("吊销列表 CRC 不匹配")
    list_version, issued_at, issuer_kid, revoked_kids, entries, _ = _parse_head(buf[:-(CRC_LEN + SIG_LEN)])
    return RevocationList(
        list_version=list_version, issued_at=issued_at, issuer_kid=issuer_kid,
        revoked_kids=tuple(revoked_kids), entries=tuple(entries), signature=sig,
    )


def verify_revocation(buf: bytes) -> RevocationList:
    """CRC + Ed25519 验签 + 结构解析；失败抛 ValueError。"""
    try:
        rl = decode_revocation(buf)
    except ValueError:
        raise
    # 验签
    try:
        pk = load_public_key(rl.issuer_kid)
    except (KeyError, ValueError) as e:
        raise ValueError(f"吊销列表签发者公钥不可用: kid={rl.issuer_kid}") from e
    sig_data = REVOCATION_SIG_DOMAIN + buf[:-(CRC_LEN + SIG_LEN)]
    try:
        pk.verify(rl.signature, sig_data)
    except InvalidSignature as e:
        raise ValueError("吊销列表签名无效") from e
    return rl
