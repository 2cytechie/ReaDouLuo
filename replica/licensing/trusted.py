"""客户端内置的 Ed25519 公钥表。

v1 默认信任一张公钥（签发端 kid=1），后续轮换按 docs/16 §9.3 扩展。
所有公钥以 hex 硬编码在源码中（不是秘密）；私钥**永不**写入客户端或仓库。

扩展方式：直接在 _KEY_SOURCES 里追加一行，格式：
    ("kid", "algorithm", "pub-hex", "status", "note")
status ∈ {active, retired, revoked}
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Dict

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


# ---------------------------------------------------------------------------
# 内置密钥表（可公开）。所有 kid 必须 ≥ 1；0 保留。
# ---------------------------------------------------------------------------
_KEY_SOURCES = [
    # 开发/测试密钥（签发端 licensegen 在 /tmp/licdev/ 里的私钥；沙箱重置后已重新生成，不进仓库）
    (1, "ed25519", "8bae9438211b613992b19c8d348acca73ebff7a44dc860a75a426542ccc560c0",
     "active", "ReaDouLuo 开发测试密钥（dev）"),
]


@dataclass(frozen=True)
class TrustedKey:
    kid: int
    algorithm: str                 # 只支持 ed25519
    public_key_bytes: bytes        # 32 B 原始 Ed25519
    fingerprint: str               # SHA-256(pub) 前 8 字节 hex
    status: str                    # active / retired / revoked
    note: str = ""

    def load(self) -> Ed25519PublicKey:
        if self.algorithm != "ed25519":
            raise ValueError(f"不支持的算法 {self.algorithm}")
        return Ed25519PublicKey.from_public_bytes(self.public_key_bytes)


def _build_table() -> Dict[int, TrustedKey]:
    out = {}
    for kid, algo, hex_, status, note in _KEY_SOURCES:
        if kid in out:
            raise ValueError(f"trusted.py 里 kid={kid} 重复")
        pb = bytes.fromhex(hex_)
        fp = hashlib.sha256(pb).hexdigest()[:16]
        out[kid] = TrustedKey(kid=kid, algorithm=algo, public_key_bytes=pb,
                              fingerprint=fp, status=status, note=note)
    return out


TRUSTED_KEYS: Dict[int, TrustedKey] = _build_table()


def has_key(kid: int) -> bool:
    return kid in TRUSTED_KEYS


def get_key(kid: int) -> TrustedKey:
    if kid not in TRUSTED_KEYS:
        raise KeyError(f"未知 kid={kid}")
    return TRUSTED_KEYS[kid]


def load_public_key(kid: int) -> Ed25519PublicKey:
    return get_key(kid).load()


def is_key_revoked(kid: int, revocation_kids) -> bool:
    """客户端内置 status=revoked 或被吊销列表列入 revoked_kids 均视为不信任。"""
    if kid not in TRUSTED_KEYS:
        return True
    if TRUSTED_KEYS[kid].status == "revoked":
        return True
    if kid in (revocation_kids or ()):
        return True
    return False


def load_from_extra(extra_hex: str) -> bytes:
    """签发端辅助：把额外 pub key hex 写进 trusted.py —— 由 licensegen 打印追加行。"""
    pb = bytes.fromhex(extra_hex)
    fp = hashlib.sha256(pb).hexdigest()[:16]
    print(f"追加到 _KEY_SOURCES：")
    print(f'    (?, "ed25519", "{extra_hex}", "active", "<desc>"),   # fp={fp}')
    return pb
