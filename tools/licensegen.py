"""ReaDouLuo 授权签发端（licensegen）。

独立于客户端仓库运行的离线命令行签发工具。**本工具与私钥文件绝不可被打进客户端发行包**。

用法：
  python tools/licensegen.py keygen  --out KEY_DIR                 # 生成新密钥对（私钥加密）
  python tools/licensegen.py issue   --machine RD1-... --days 365 ...  # 签发
  python tools/licensegen.py revoke  --serial N --reason leak     # 吊销
  python tools/licensegen.py list    --status active              # 列台账
  python tools/licensegen.py verify  --code <code>                # 校验一枚码
  python tools/licensegen.py inspect --code <code>                # 仅解析展示字段

退出码：
  0 正常
  2 参数/输入错误
  3 私钥不可用 / 密码错误 / 权限问题
  4 台账/吊销列表损坏或写入失败
  9 其他错误
"""
from __future__ import annotations

import argparse
import datetime as dt
import getpass
import hashlib
import json
import os
import struct
import sys
from pathlib import Path
from typing import Tuple

# 客户端代码也会被导入
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from replica.licensing.codec import (
    Payload, decode_payload, b32_encode, b32_decode, crc16_ccitt, crc_matches,
    build_license_bytes, sign_domain_message, flags_from_names,
    LICENSE_BYTE_LEN, PAYLOAD_LEN, SIGNATURE_LEN, CRC_LEN,
    LICENSE_CODE_PREFIX, LICENSE_MAGIC,
)
from replica.licensing.machine import (
    decode_machine_code, match_machine, get_machine_identity,
)
from replica.licensing.revocation import (
    REVOCATION_MAGIC, REVOCATION_SIG_DOMAIN, verify_revocation, RevocationEntry,
    REASON_NAMES,
)
from replica.licensing.trusted import TRUSTED_KEYS


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
LEDGER_DEFAULT = "license_ledger.json"          # 台账默认文件名（放在 key_dir 下）
REVOCATION_DEFAULT = "revocation.bin"           # 吊销列表默认文件名
KEYNAME_PRIV = "licensegen_priv.pem.enc"        # 加密私钥
KEYNAME_PUB = "licensegen_pub.pem"              # 公钥（也内嵌到 trusted.py）
KEYNAME_README = "README.txt"                    # 元数据（指纹等）


class ExitCode:
    OK = 0
    USAGE = 2
    KEY = 3
    LEDGER = 4
    OTHER = 9


# ---------------------------------------------------------------------------
# 私钥读写
# ---------------------------------------------------------------------------
def _find_private_key_path(key_dir: Path, explicit: str | None = None) -> Path:
    """优先使用显式路径；否则在 key_dir 下找任意 PEM（.enc 优先）。"""
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            p = key_dir / p
        return p
    if not key_dir.exists():
        raise SystemExit(f"[错误 密钥] key-dir 不存在：{key_dir}", ExitCode.KEY)
    candidates = [p for p in key_dir.iterdir() if p.is_file() and p.suffix in (".pem", ".enc") and "priv" in p.name.lower()]
    # .enc 优先
    candidates.sort(key=lambda p: 0 if p.name.endswith(".enc") else 1)
    if not candidates:
        raise SystemExit(
            f"[错误 密钥] 在 {key_dir} 下未找到私钥文件（期望 *priv*.pem 或 *priv*.pem.enc）。",
            ExitCode.KEY,
        )
    return candidates[0]


def _read_private_key(priv_path: Path, password: bytes) -> Ed25519PrivateKey:
    if not priv_path.exists():
        raise SystemExit(f"[错误 密钥] 私钥文件不存在：{priv_path}", ExitCode.KEY)
    data = priv_path.read_bytes()
    try:
        return serialization.load_pem_private_key(data, password=password)
    except TypeError:
        # 无密码 PEM
        return serialization.load_pem_private_key(data, password=None)
    except ValueError as e:
        if "Bad decrypt" in str(e) or "Invalid encryption" in str(e):
            raise SystemExit("[错误 密钥] 私钥密码错误，解密失败。", ExitCode.KEY)
        raise


def _write_encrypted_private_key(priv: Ed25519PrivateKey, priv_path: Path, password: bytes,
                                 overwrite: bool = False) -> None:
    if priv_path.exists() and not overwrite:
        raise SystemExit(f"[错误] 私钥文件已存在：{priv_path}。请删除或换路径后重试。", ExitCode.KEY)
    pem = priv.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(password),
    )
    priv_path.parent.mkdir(parents=True, exist_ok=True)
    priv_path.write_bytes(pem)
    os.chmod(priv_path, 0o600)


def _write_public_key(pub_pem: bytes, pub_path: Path, fingerprint: str,
                      overwrite: bool = False) -> None:
    if pub_path.exists() and not overwrite:
        raise SystemExit(f"[错误] 公钥文件已存在：{pub_path}。", ExitCode.KEY)
    pub_path.parent.mkdir(parents=True, exist_ok=True)
    pub_path.write_bytes(pub_pem)
    os.chmod(pub_path, 0o644)
    # 同时内嵌 hex 到 stdout 与 README
    readme = pub_path.parent / KEYNAME_README
    readme.write_text(
        "ReaDouLuo 签发密钥目录（请妥善保管私钥）\n"
        "---------------------------------------------\n"
        f"kid  = 1\n"
        f"fingerprint = {fingerprint}\n"
        "私钥文件名必须保密；公钥可公开，随 trusted.py 内嵌到客户端\n"
        "签发工具 licensegen.py 必须放在仓库外或打包禁入清单中\n",
        encoding="utf-8",
    )
    os.chmod(readme, 0o644)


# ---------------------------------------------------------------------------
# 台账（JSON 文件 + 简单文件锁语义）
# ---------------------------------------------------------------------------
def _load_ledger(path: Path) -> dict:
    if not path.exists():
        return {"schema_version": 1, "serial_max": 0, "records": [], "next_list_version": 1}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SystemExit(f"[错误 台账] JSON 损坏：{e}", ExitCode.LEDGER)
    if data.get("schema_version") != 1:
        raise SystemExit(f"[错误 台账] schema_version 不支持：{data.get('schema_version')}", ExitCode.LEDGER)
    return data


def _save_ledger(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    os.chmod(path, 0o644)


def _assign_serial(ledger: dict) -> int:
    ledger["serial_max"] = int(ledger.get("serial_max", 0)) + 1
    return ledger["serial_max"]


# ---------------------------------------------------------------------------
# 吊销列表生成
# ---------------------------------------------------------------------------
def _build_revocation_body(
    list_version: int,
    issued_at_unix: int,
    issuer_kid: int,
    revoked_kids: list[int],
    entries: list[RevocationEntry],
) -> bytes:
    head = REVOCATION_MAGIC
    head += struct.pack(">I", list_version)
    head += struct.pack(">I", issued_at_unix)
    head += bytes([issuer_kid])
    head += bytes([len(revoked_kids)])
    head += bytes(revoked_kids)
    head += struct.pack(">I", len(entries))
    body = head + b"".join(struct.pack(">IHBB", e.serial, e.revoked_day, e.reason, e.reserved) for e in entries)
    return body


def _sign_and_write_revocation(priv: Ed25519PrivateKey, list_version: int,
                               issuer_kid: int, revoked_kids: list[int],
                               entries: list[RevocationEntry], out_path: Path) -> Tuple[int, Path]:
    """构造签名吊销列表，写 out_path。返回 (list_version, path)。"""
    body = _build_revocation_body(list_version, int(dt.datetime.now(dt.timezone.utc).timestamp()),
                                  issuer_kid, revoked_kids, entries)
    sig = priv.sign(REVOCATION_SIG_DOMAIN + body)
    full = body + sig + crc16_ccitt(body + sig)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(full)
    return list_version, out_path


def _load_ledger_entries_for_revocation(ledger: dict) -> list[RevocationEntry]:
    """把台账里 status=revoked 的记录翻成 RevocationEntry。"""
    entries = []
    for r in ledger.get("records", []):
        if r.get("status") == "revoked":
            reason = r.get("revoke_reason_code", 4)
            revoked_day = r.get("revoked_day", 0)
            # revoked_day 没填则用当前日
            if not revoked_day:
                revoked_day = (dt.date.today() - dt.date(2020, 1, 1)).days
            entries.append(RevocationEntry(
                serial=int(r["serial"]),
                revoked_day=int(revoked_day),
                reason=int(reason),
            ))
    return entries


# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------
def cmd_keygen(args) -> int:
    out_dir = Path(args.out).resolve()
    priv_path = out_dir / KEYNAME_PRIV
    pub_path = out_dir / KEYNAME_PUB
    if priv_path.exists() or pub_path.exists():
        if not args.force:
            raise SystemExit("[错误] 目录已存在密钥文件；加 --force 覆盖（慎用）。", ExitCode.KEY)

    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    pub_bytes = pub.public_bytes_raw()
    fingerprint = hashlib.sha256(pub_bytes).hexdigest()[:16]

    password = getpass.getpass("私钥加密密码（至少 8 字符）：")
    if len(password) < 8:
        raise SystemExit("[错误] 密码长度必须 ≥ 8。", ExitCode.KEY)
    password2 = getpass.getpass("请再次输入：")
    if password != password2:
        raise SystemExit("[错误] 两次密码不匹配。", ExitCode.KEY)
    _write_encrypted_private_key(priv, priv_path, password.encode("utf-8"),
                                 overwrite=bool(args.force))

    pub_pem = pub.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    _write_public_key(pub_pem, pub_path, fingerprint, overwrite=bool(args.force))

    print("\n=== 密钥生成成功 ===")
    print(f"私钥（加密）：{priv_path}")
    print(f"公钥：         {pub_path}")
    print(f"kid：          {args.kid}（需手动与 trusted.py 内嵌 kid 保持一致）")
    print(f"指纹：         {fingerprint}")
    print(f"公钥 hex：     {pub_bytes.hex()}")
    print("\n⚠️  私钥文件与密码必须严格离线保管；公钥与指纹可公开。")
    return 0


def _prompt_password(priv_path: Path) -> bytes:
    """返回空串表示无密码（PEM 文件未加密）。"""
    try:
        size = priv_path.stat().st_size
    except FileNotFoundError:
        raise SystemExit(f"[错误 密钥] 私钥文件不存在：{priv_path}", ExitCode.KEY)
    # 未加密 Ed25519 PKCS#8 PEM 大约 85–95 字节；加密版本 ≥ 250 字节
    if size < 200:
        return b""
    for _ in range(3):
        p = getpass.getpass(f"私钥密码（{priv_path.name}）：")
        if p:
            return p.encode("utf-8")
        print("(未输入密码；如需无密码私钥请改用空 PEM 文件)")
    raise SystemExit("[错误] 未提供密码。", ExitCode.KEY)


def cmd_issue(args) -> int:
    key_dir = Path(args.key_dir)
    priv_path = _find_private_key_path(key_dir, getattr(args, "priv", None))
    ledger_path = Path(args.ledger or key_dir / LEDGER_DEFAULT)
    revoc_path = Path(args.revocation or key_dir / REVOCATION_DEFAULT)

    # 私钥
    priv = _read_private_key(priv_path, _prompt_password(priv_path))
    pub = priv.public_key()
    pub_bytes = pub.public_bytes_raw()

    # 机器码
    try:
        machine_fp, machine_tags = decode_machine_code(args.machine)
    except ValueError as e:
        raise SystemExit(f"[错误 机器码] {e}", ExitCode.USAGE)
    tags_nonzero = sum(1 for t in machine_tags.values() if t != 0)
    if tags_nonzero < 2:
        raise SystemExit(
            f"[错误 机器码] 该机器码仅绑定 {tags_nonzero} 个非零因子，不足以签发。",
            ExitCode.USAGE,
        )

    # 授权版本/功能位
    try:
        edition = int(args.edition)
        if edition not in (0, 1, 2, 3):
            raise SystemExit("[错误] --edition 必须是 0..3（0 个人版 / 1 专业版 / 2 团队版 / 3 试用版）。", ExitCode.USAGE)
        flags = flags_from_names([x.strip() for x in (args.features or "").split(",") if x.strip()])
    except ValueError as e:
        raise SystemExit(f"[错误 功能位] {e}", ExitCode.USAGE)

    # 日期
    today = dt.date.today()
    if args.days is not None:
        issue = today
        expiry = issue + dt.timedelta(days=int(args.days))
    elif args.expires:
        try:
            expiry = dt.date.fromisoformat(args.expires)
        except ValueError:
            raise SystemExit("[错误 --expires] 日期格式错误，应为 YYYY-MM-DD。", ExitCode.USAGE)
        issue = today
    else:
        issue = today
        expiry = issue + dt.timedelta(days=365)

    # 窗口
    max_windows = int(args.max_windows)
    if not (1 <= max_windows <= 64):
        raise SystemExit("[错误 --max-windows] 必须是 1..64。", ExitCode.USAGE)

    # 备注哈希
    note_hash = (hashlib.blake2s(b"ReaDouLuo-Note-v1\x00" + (args.note or "").encode("utf-8"),
                                digest_size=32).digest())[:8]

    # 台账
    ledger = _load_ledger(ledger_path)
    serial = _assign_serial(ledger)

    # 换机替换旧序号
    replaces = None
    if args.replaces:
        try:
            replaces = int(args.replaces)
        except ValueError:
            raise SystemExit("[错误 --replaces] 必须是整数 serial。", ExitCode.USAGE)
        # 旧序号标记为 revoked（换机原因 = 0）
        found = None
        for r in ledger["records"]:
            if r["serial"] == replaces:
                found = r
                break
        if not found:
            raise SystemExit(f"[错误 --replaces] 台账未找到 serial={replaces}。", ExitCode.LEDGER)
        if found.get("status") == "revoked":
            raise SystemExit(f"[错误 --replaces] serial={replaces} 已处于 revoked 状态。", ExitCode.LEDGER)
        found["status"] = "revoked"
        found["revoked_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        found["revoke_reason_code"] = 0  # 换机
        found["revoke_reason"] = "换机/解绑"
        found["revoked_day"] = (dt.date.today() - dt.date(2020, 1, 1)).days
        found["replaced_by_serial"] = serial
        found["transfer_count"] = int(found.get("transfer_count", 0)) + 1
        found["last_transfer_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        ledger["next_list_version"] = int(ledger.get("next_list_version", 1)) + 1

    issue_day = (issue - dt.date(2020, 1, 1)).days
    expiry_day = (expiry - dt.date(2020, 1, 1)).days
    batch = int(args.batch) if args.batch is not None else (ledger.get("records")[-1].get("batch", 1) if ledger["records"] else 1)

    kid = args.kid if args.kid is not None else (
        next((k for k in TRUSTED_KEYS), 1)
    )

    payload = Payload(
        ver=1, kid=kid, machine_fp=machine_fp,
        edition=edition, flags=flags,
        issue_day=issue_day, expiry_day=expiry_day,
        max_windows=max_windows, serial=serial, batch=batch,
        note_hash=note_hash,
    )
    payload_bytes = payload.encode()
    sig = priv.sign(sign_domain_message(payload_bytes))
    full = build_license_bytes(payload, sig)
    raw_chars = b32_encode(full)
    code = f"{LICENSE_CODE_PREFIX}{raw_chars}"
    display = "\n".join(
        (LICENSE_CODE_PREFIX if i == 0 else "      ") +
        "-".join(raw_chars[i:i + 5] for i in range(0, len(raw_chars), 5))
        for i in range(0, len(raw_chars), 40)
    )

    # 自验
    verify_sig = priv.public_key().verify(sig, sign_domain_message(payload_bytes))
    if verify_sig is not None and not verify_sig:
        pass  # Ed25519PublicKey.verify 失败会 raise
    assert len(full) == LICENSE_BYTE_LEN and crc_matches(full[:-CRC_LEN], full[-CRC_LEN:])

    # 台账追加
    record = {
        "serial": serial,
        "batch": batch,
        "kid": kid,
        "machine_code": args.machine,
        "machine_fp": machine_fp.hex(),
        "edition": edition,
        "flags": flags,
        "issue_day": issue_day,
        "expiry_day": expiry_day,
        "max_windows": max_windows,
        "note": args.note or "",
        "note_hash": note_hash.hex(),
        "status": "active",
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "transfer_count": 0,
        "operator": os.environ.get("USER") or os.environ.get("USERNAME") or "unknown",
    }
    ledger["records"].append(record)
    if not args.dry_run:
        _save_ledger(ledger_path, ledger)

    print("\n=== 签发成功 ===")
    print(f"serial:   {serial}")
    print(f"kid:      {kid}")
    print(f"批次:     {batch}")
    print(f"版本/功能: {payload.edition_name()} · 功能 = {'、'.join(payload.flag_names()) or '(无)'}")
    print(f"机器码:   {args.machine}")
    print(f"签发日/到期: {issue} → {expiry}")
    print(f"窗口上限: {max_windows}")
    if args.replaces:
        print(f"换机替换: serial={replaces}（已标记 revoked，待吊销列表签发）")
    print(f"\n授权码（4 行展示）:\n{display}\n")
    print(f"单行粘贴：{code}\n")
    print(f"台账已写入：{ledger_path}")

    if args.dry_run:
        print("(dry-run，未实际落盘)")
    return 0


def cmd_revoke(args) -> int:
    key_dir = Path(args.key_dir)
    priv_path = _find_private_key_path(key_dir, getattr(args, "priv", None))
    ledger_path = Path(args.ledger or key_dir / LEDGER_DEFAULT)
    revoc_path = Path(args.revocation or key_dir / REVOCATION_DEFAULT)

    priv = _read_private_key(priv_path, _prompt_password(priv_path))
    issuer_kid = args.kid
    ledger = _load_ledger(ledger_path)
    target = int(args.serial)
    reason_code = int(args.reason_code) if args.reason_code is not None else _reason_code_for(args.reason)
    reason_name = REASON_NAMES.get(reason_code, "其他")

    found = None
    for r in ledger["records"]:
        if int(r["serial"]) == target:
            found = r
            break
    if not found:
        raise SystemExit(f"[错误] 台账未找到 serial={target}", ExitCode.LEDGER)
    if found.get("status") == "revoked":
        print(f"serial={target} 已处于 revoked 状态，补充原因。")

    found["status"] = "revoked"
    found["revoked_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    found["revoke_reason_code"] = reason_code
    found["revoke_reason"] = reason_name
    found["revoked_day"] = (dt.date.today() - dt.date(2020, 1, 1)).days
    ledger["next_list_version"] = int(ledger.get("next_list_version", 1)) + 1
    _save_ledger(ledger_path, ledger)

    # 重新生成吊销列表
    revoked_kids = []  # v1 仅吊销 serial；kid 吊销单独命令
    entries = _load_ledger_entries_for_revocation(ledger)
    _sign_and_write_revocation(priv, ledger["next_list_version"], issuer_kid, revoked_kids, entries, revoc_path)

    print("\n=== 吊销完成 ===")
    print(f"serial:          {target}")
    print(f"原因:            {reason_name}（code={reason_code}）")
    print(f"新吊销列表:      {revoc_path}")
    print(f"list_version:    {ledger['next_list_version']}")
    print(f"包含条目:        {len(entries)} 条")
    return 0


def _reason_code_for(text: str) -> int:
    mapping = {
        "transfer": 0, "换机": 0, "解绑": 0,
        "refund": 1, "退款": 1,
        "leak": 2, "泄露": 2, "盗版": 2,
        "abuse": 3, "滥用": 3,
        "other": 4, "其他": 4,
        "key": 5, "密钥": 5,
    }
    t = (text or "").lower()
    if t.isdigit():
        v = int(t)
        if 0 <= v <= 5:
            return v
    if t in mapping:
        return mapping[t]
    raise SystemExit(f"[错误 --reason] 未知值 {text!r}；可用：transfer/refund/leak/abuse/other/key，或整数 0..5。", ExitCode.USAGE)


def cmd_list(args) -> int:
    ledger_path = Path(args.ledger)
    ledger = _load_ledger(ledger_path)
    records = list(ledger.get("records", []))
    if args.status:
        records = [r for r in records if r.get("status") == args.status]
    if args.batch:
        records = [r for r in records if r.get("batch") == int(args.batch)]
    if args.expiring_days is not None:
        limit = dt.date.today() + dt.timedelta(days=int(args.expiring_days))
        limit_day = (limit - dt.date(2020, 1, 1)).days
        records = [r for r in records if int(r["expiry_day"]) <= limit_day and r.get("status") != "revoked"]

    records.sort(key=lambda r: r.get("serial", 0))
    if args.json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
        return 0

    # 表头
    print(f"{'serial':>7} {'bat':>4} {'kid':>4} {'状态':<8} {'签发':>10} {'到期':>10} {'机器码':<24} {'备注'}")
    print("-" * 100)
    for r in records:
        issue = (dt.date(2020, 1, 1) + dt.timedelta(days=int(r["issue_day"]))).isoformat()
        expiry = (dt.date(2020, 1, 1) + dt.timedelta(days=int(r["expiry_day"]))).isoformat()
        mc = r.get("machine_code", "(无)")
        if len(mc) > 24:
            mc = mc[:22] + ".."
        note = r.get("note", "")
        if len(note) > 20:
            note = note[:18] + ".."
        print(f"{r['serial']:>7} {r['batch']:>4} {r['kid']:>4} {r.get('status',''):<8} {issue:>10} {expiry:>10} {mc:<24} {note}")
    print(f"\n共 {len(records)} 条；serial_max={ledger.get('serial_max',0)}")
    return 0


def cmd_verify(args) -> int:
    if args.code is not None and args.code != "":
        code_text = args.code.strip()
    elif args.code_file:
        code_text = Path(args.code_file).read_text(encoding="utf-8").strip()
    else:
        raise SystemExit("[错误] verify 需要 --code <文本> 或 --code-file <路径>。", ExitCode.USAGE)
    buf = b32_decode(code_text, expected_bytes=LICENSE_BYTE_LEN, name="授权码")
    body = buf[:-CRC_LEN]; crc = buf[-CRC_LEN:]
    if not crc_matches(body, crc):
        print("[校验失败] CRC 不匹配 —— 授权码可能被复制错误。")
        return ExitCode.USAGE
    payload = decode_payload(body[:PAYLOAD_LEN])
    sig = body[PAYLOAD_LEN:PAYLOAD_LEN + SIGNATURE_LEN]
    # 签名校验：加载 TRUSTED_KEYS
    from replica.licensing.trusted import load_public_key
    try:
        pk = load_public_key(payload.kid)
    except KeyError:
        print(f"[校验失败] kid={payload.kid} 不在当前客户端信任密钥表；可能需要升级客户端或签发方切换密钥。")
        return ExitCode.KEY
    try:
        pk.verify(sig, sign_domain_message(payload.encode()))
    except InvalidSignature:
        print("[校验失败] Ed25519 签名无效；授权码被篡改或不是由此密钥签发。")
        return ExitCode.KEY

    # 到期模拟
    effective_day = None
    if args.at:
        effective_day = (dt.date.fromisoformat(args.at) - dt.date(2020, 1, 1)).days

    print("\n=== 授权码校验通过（签名有效） ===")
    print(f"kid={payload.kid}  serial={payload.serial}  batch={payload.batch}")
    print(f"机器 fp: {payload.machine_fp.hex()}")
    print(f"版本/功能: {payload.edition_name()} · {'、'.join(payload.flag_names())}")
    issue = (dt.date(2020, 1, 1) + dt.timedelta(days=payload.issue_day)).isoformat()
    expiry = (dt.date(2020, 1, 1) + dt.timedelta(days=payload.expiry_day)).isoformat()
    print(f"签发/到期: {issue} → {expiry}  max_windows={payload.max_windows}")
    if effective_day is not None:
        print(f"模拟日期 {args.at}: {'已过期' if effective_day > payload.expiry_day else '有效'}（距离到期 {payload.expiry_day - effective_day} 天）")
    return 0


def cmd_inspect(args) -> int:
    if args.code is not None and args.code != "":
        code_text = args.code.strip()
    elif args.code_file:
        code_text = Path(args.code_file).read_text(encoding="utf-8").strip()
    else:
        raise SystemExit("[错误] inspect 需要 --code <文本> 或 --code-file <路径>。", ExitCode.USAGE)
    buf = b32_decode(code_text, expected_bytes=LICENSE_BYTE_LEN, name="授权码")
    body = buf[:-CRC_LEN]; crc = buf[-CRC_LEN:]
    payload = decode_payload(body[:PAYLOAD_LEN])
    print("\n=== 授权码字段解码 ===")
    print(f"version={payload.ver}  kid={payload.kid}  crc={'OK' if crc_matches(body,crc) else 'INVALID'}")
    print(f"machine_fp = {payload.machine_fp.hex()}")
    print(f"edition={payload.edition} ({payload.edition_name()})  flags=0x{payload.flags:03X} ({', '.join(payload.flag_names()) or '无'})")
    issue = (dt.date(2020, 1, 1) + dt.timedelta(days=payload.issue_day)).isoformat()
    expiry = (dt.date(2020, 1, 1) + dt.timedelta(days=payload.expiry_day)).isoformat()
    print(f"issue={issue}  expiry={expiry}  max_windows={payload.max_windows}  serial={payload.serial}  batch={payload.batch}")
    print(f"note_hash={payload.note_hash.hex()}  reserved={payload.reserved}")
    return 0


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="licensegen",
        description="ReaDouLuo 自研离线授权体系签发端工具（**必须离线使用**）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "退出码：0 正常；2 参数错误；3 密钥/密码错误；4 台账/吊销错误；9 其他。\n"
            "私钥密码请妥善保管；本工具与私钥绝对不可随客户端发行包分发。"
        ),
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    # keygen
    k = sub.add_parser("keygen", help="生成 Ed25519 密钥对（私钥加密，公钥可公开）。")
    k.add_argument("--kid", type=int, default=1, help="密钥 ID，默认 1（客户端 trusted.py 中按 kid 索引）。")
    k.add_argument("--out", required=True, help="密钥输出目录；将写入 licensegen_priv.pem.enc / licensegen_pub.pem / README.txt")
    k.add_argument("--force", action="store_true", help="允许覆盖已有目录中的密钥（慎用）。")
    k.set_defaults(func=cmd_keygen)

    # issue
    i = sub.add_parser("issue", help="按机器码 + 有效期 + 功能位签发一枚授权码。")
    i.add_argument("--machine", required=True, help="用户机器码（RD1-...）")
    i.add_argument("--key-dir", required=True, help="密钥目录（含 licensegen_priv.pem.enc）")
    i.add_argument("--ledger", default=None, help="台账文件路径（默认与 key-dir 同目录 license_ledger.json）")
    i.add_argument("--revocation", default=None, help="吊销列表输出路径（默认 key-dir/revocation.bin）")
    i.add_argument("--kid", type=int, default=None, help="签发密钥 ID（默认用 trusted.py 里首个 active）")
    i.add_argument("--edition", default="1", help="版本：0 个人版 / 1 专业版 / 2 团队版 / 3 试用版；默认 1。")
    i.add_argument("--features", default="login,daily,multi", help="功能位名称，逗号分隔，如 login,daily,multi,sync")
    e = i.add_mutually_exclusive_group(required=True)
    e.add_argument("--days", type=int, help="从今天起有效天数")
    e.add_argument("--expires", help="到期日 YYYY-MM-DD")
    i.add_argument("--max-windows", type=int, default=3, help="最大并发窗口数 1..64")
    i.add_argument("--batch", type=int, default=None, help="签发批次号（默认沿用台账末尾批次）")
    i.add_argument("--note", default="", help="签发备注（只留哈希在授权码里；明文进台账）")
    i.add_argument("--replaces", default=None, help="换机：替换此 serial（自动标记旧码 revoked，下次 revoke 会补新吊销列表）")
    i.add_argument("--dry-run", action="store_true", help="只打印不落盘（台账不更新）")
    i.set_defaults(func=cmd_issue)

    # revoke
    r = sub.add_parser("revoke", help="吊销某个 serial；重生成吊销列表。")
    r.add_argument("--serial", required=True, help="要吊销的 serial")
    r.add_argument("--reason", default="other", help="吊销原因：transfer/refund/leak/abuse/other/key；或整数 0..5")
    r.add_argument("--reason-code", default=None, help="直接指定 0..5")
    r.add_argument("--key-dir", required=True)
    r.add_argument("--ledger", default=None)
    r.add_argument("--revocation", default=None)
    r.add_argument("--kid", type=int, default=1, help="用哪个 kid 签吊销列表（默认与签发端一致）")
    r.set_defaults(func=cmd_revoke)

    # list
    l = sub.add_parser("list", help="查看台账（支持过滤）。")
    l.add_argument("--ledger", required=True, help="台账文件路径")
    l.add_argument("--status", default=None, help="过滤状态：active / revoked")
    l.add_argument("--batch", default=None, help="过滤批次号")
    l.add_argument("--expiring-days", type=int, default=None, help="过滤多少天内到期的 active 授权")
    l.add_argument("--json", action="store_true", help="JSON 输出")
    l.set_defaults(func=cmd_list)

    # verify
    v = sub.add_parser("verify", help="校验一枚授权码（CRC + 签名 + kid 检查）—— 只依赖 trusted.py，不用私钥。")
    v.add_argument("--code", default=None, help="授权码字符串")
    v.add_argument("--code-file", default=None, help="授权码文件（单行或多行粘贴）")
    v.add_argument("--at", default=None, help="模拟当前日期 YYYY-MM-DD（检查到期）")
    v.set_defaults(func=cmd_verify)

    # inspect
    ins = sub.add_parser("inspect", help="只解码授权码字段，不验签（排障用）。")
    ins.add_argument("--code", default=None)
    ins.add_argument("--code-file", default=None)
    ins.set_defaults(func=cmd_inspect)

    return p


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except SystemExit:
        raise
    except Exception as e:
        print(f"[异常] {type(e).__name__}: {e}", file=sys.stderr)
        return ExitCode.OTHER


if __name__ == "__main__":
    sys.exit(main())
