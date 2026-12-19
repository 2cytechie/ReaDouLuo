"""本地账号库（accounts.json）：分组、启用、备注、脱敏展示、链接加密存储。

设计要点（docs/14 §10）：
- 兼容旧 `链接.txt`：账号库为空时自动导入（也可手动导入），不修改旧链接文件；
- 链接原始值不通过 API 返回、不写日志；页面/导出只给脱敏后的 `link_masked`；
- 落盘用本地密钥 + HMAC-SHA256 计数器密钥流异或 + HMAC 校验（`accounts.key`，同目录 0600）。
  这不是硬件级加密（密钥与数据同目录），目的是避免明文直读、截图/日志/误上传泄露；
- 导出默认只导出脱敏账号与分组，不导出链接明文；数据文件本身含密文，不入 git、不进发布包；
- 分组管理：新增、重命名、删除（账号移回默认分组）；默认分组始终存在。

本模块只依赖标准库，可在无浏览器环境离线自检。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from .links_io import parse_links

DEFAULT_GROUP = "默认分组"
ACCOUNTS_VERSION = 1
ENC_PREFIX = "enc:v1:"
_SAFE_PARAM_KEYS = {"gid", "pid"}
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)


class AccountStoreError(ValueError):
    """账号库操作错误（面向用户的中文原因）。"""


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def mask_link(url, max_len=120):
    """脱敏链接：仅保留协议/主机/路径与 gid/pid，其余参数值一律 ***。"""
    s = str(url or "").strip()
    if not s:
        return ""
    try:
        sp = urlsplit(s)
        host = sp.netloc
        if "@" in host:
            host = host.split("@", 1)[1]
        out = f"{sp.scheme}://{host}{sp.path}" if sp.scheme else f"{host}{sp.path}"
        qs = parse_qsl(sp.query, keep_blank_values=True)
        if qs:
            parts = []
            for k, v in qs:
                if k.lower() in _SAFE_PARAM_KEYS and v and len(v) <= 24:
                    parts.append(f"{k}={v}")
                else:
                    parts.append(f"{k}=***")
            out += "?" + "&".join(parts)
    except Exception:
        out = re.sub(r"(https?://[^/?#]+).*", r"\1/***", s)
    if len(out) > max_len:
        out = out[: max_len - 3] + "..."
    return out


def link_fingerprint(url):
    """链接指纹（不可逆，用于重复检测/锁账号，不泄露链接）。"""
    return hashlib.sha256(("rdl-link:" + str(url or "").strip()).encode("utf-8")).hexdigest()[:16]


def _keystream(key, nonce, length):
    out = bytearray()
    ctr = 0
    while len(out) < length:
        out.extend(hmac.new(key, b"rdl-acc-v1" + nonce + ctr.to_bytes(4, "big"),
                            hashlib.sha256).digest())
        ctr += 1
    return bytes(out[:length])


def encrypt_link(link, key):
    if not isinstance(key, (bytes, bytearray)) or len(key) < 16:
        raise AccountStoreError("账号加密密钥无效")
    data = str(link).encode("utf-8")
    nonce = os.urandom(16)
    ks = _keystream(bytes(key), nonce, len(data))
    ct = bytes(a ^ b for a, b in zip(data, ks))
    tag = hmac.new(bytes(key), b"rdl-tag" + nonce + ct, hashlib.sha256).digest()
    return ENC_PREFIX + base64.b64encode(nonce + ct + tag).decode("ascii")


def decrypt_link(token, key):
    s = str(token or "")
    if not s.startswith(ENC_PREFIX):
        raise AccountStoreError("账号链接密文格式不支持")
    try:
        raw = base64.b64decode(s[len(ENC_PREFIX):].encode("ascii"))
    except Exception as e:
        raise AccountStoreError(f"账号链接密文解码失败: {e}")
    if len(raw) < 48:
        raise AccountStoreError("账号链接密文长度异常")
    nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
    want = hmac.new(bytes(key), b"rdl-tag" + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, want):
        raise AccountStoreError("账号链接密文校验失败（密钥不匹配或数据损坏）")
    ks = _keystream(bytes(key), nonce, len(ct))
    return bytes(a ^ b for a, b in zip(ct, ks)).decode("utf-8")


def _valid_link(url):
    return bool(isinstance(url, str) and re.match(r"^https?://\S+$", url.strip(), re.I)
                and len(url) <= 4096)


def parse_account_lines(text, default_group=DEFAULT_GROUP, default_note=""):
    """批量粘贴解析：每行支持 `别名<TAB>链接<TAB>分组<TAB>备注`、`别名|链接` 或纯链接。

    返回 (entries, errors)；entries: [{alias, link, group, note}]；链接粘连按 parse_links 拆开。
    """
    entries, errors = [], []
    dgroup = (default_group or DEFAULT_GROUP).strip() or DEFAULT_GROUP
    for ln_no, raw in enumerate((text or "").lstrip("\ufeff").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cols = []
        if "\t" in line:
            cols = [c.strip() for c in line.split("\t")]
        elif "|" in line:
            cols = [c.strip() for c in line.split("|")]
        if cols:
            nonempty = [c for c in cols if c]
            if not any(_URL_RE.search(c) for c in nonempty):
                errors.append(f"第 {ln_no} 行未找到 http(s) 链接")
                continue
            url_idx = next(i for i, c in enumerate(cols) if _URL_RE.search(c))
            alias = cols[0] if url_idx > 0 and cols[0] and not _URL_RE.search(cols[0]) else ""
            url_text = cols[url_idx]
            after = [c for c in cols[url_idx + 1:] if c and not _URL_RE.search(c)]
            group = after[0] if len(after) >= 1 else dgroup
            note = after[1] if len(after) >= 2 else default_note
            urls = parse_links(url_text) or ([url_text] if _valid_link(url_text) else [])
        else:
            m = _URL_RE.search(line)
            if not m:
                errors.append(f"第 {ln_no} 行未找到 http(s) 链接")
                continue
            prefix = line[: m.start()].strip(" \t|,，;；")
            suffix = line[m.end():].strip(" \t|,，;；")
            alias = prefix if prefix and not _URL_RE.search(prefix) else ""
            urls = parse_links(m.group(0)) or [m.group(0)]
            group = suffix or dgroup
            note = default_note
        group = (group or dgroup).strip() or dgroup
        note = (note or "").strip()[:200]
        urls = [u for u in urls if _valid_link(u)]
        if not urls:
            errors.append(f"第 {ln_no} 行链接无效")
            continue
        for j, u in enumerate(urls):
            al = alias.strip()[:60]
            if al and len(urls) > 1:
                al = f"{al}-{j + 1}"
            entries.append({"alias": al, "link": u, "group": group, "note": note})
    return entries, errors


class AccountStore:
    """账号库（线程安全）。所有对外方法只返回脱敏视图，链接仅在内部解析用于运行。"""

    def __init__(self, root=None, accounts_path=None, key_path=None,
                 legacy_links_path=None):
        self.root = Path(root) if root else Path(".")
        self.path = Path(accounts_path) if accounts_path else (self.root / "accounts.json")
        self.key_path = Path(key_path) if key_path else self.path.with_name(self.path.stem + ".key")
        self.legacy_links_path = (Path(legacy_links_path) if legacy_links_path
                                  else (self.root / "链接.txt"))
        self.lock = threading.RLock()
        self._key_bytes = None
        self.data = {"version": ACCOUNTS_VERSION, "updated_at": "", "groups": [DEFAULT_GROUP],
                     "accounts": []}
        self._loaded = False

    # ── 加密密钥 ──
    def _key(self):
        if self._key_bytes is not None:
            return self._key_bytes
        if self.key_path.is_file():
            try:
                raw = self.key_path.read_text(encoding="ascii").strip()
                kb = bytes.fromhex(raw) if re.fullmatch(r"[0-9a-fA-F]{64}", raw) else base64.b64decode(raw)
                if len(kb) >= 16:
                    self._key_bytes = kb
                    return kb
                raise ValueError("密钥长度无效")
            except Exception as e:
                # 密钥文件已存在但损坏时绝不覆盖生成新密钥，否则已有密文账号将永久无法解密
                raise AccountStoreError(f"账号库密钥文件损坏或无法读取: {self.key_path.name}: {e}")
        kb = secrets.token_bytes(32)
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.key_path.write_text(kb.hex() + "\n", encoding="ascii")
            try:
                os.chmod(self.key_path, 0o600)
            except Exception:
                pass
        except OSError:
            pass
        self._key_bytes = kb
        return kb

    # ── 读写 ──
    def _normalize_loaded(self, raw):
        groups = [DEFAULT_GROUP]
        for g in (raw.get("groups") or []):
            g = str(g or "").strip()
            if g and g not in groups:
                groups.append(g)
        accounts = []
        seen_fp = set()
        key = self._key()
        for i, a in enumerate(raw.get("accounts") or []):
            if not isinstance(a, dict):
                continue
            link = None
            if a.get("link_enc"):
                try:
                    link = decrypt_link(a["link_enc"], key)
                except AccountStoreError:
                    # 保留无法解密的条目，避免一次保存把账号从磁盘上永久删除
                    group = str(a.get("group") or DEFAULT_GROUP).strip() or DEFAULT_GROUP
                    if group not in groups:
                        groups.append(group)
                    alias = str(a.get("alias") or "").strip() or f"账号 {i + 1:02d}"
                    accounts.append({
                        "id": str(a.get("id") or f"acc_{secrets.token_hex(4)}"),
                        "alias": alias[:60],
                        "link_enc": a.get("link_enc"),
                        "link_fp": a.get("link_fp") or "",
                        "group": group,
                        "enabled": bool(a.get("enabled", True)),
                        "note": str(a.get("note") or "")[:200],
                        "created_at": a.get("created_at") or _now(),
                        "updated_at": a.get("updated_at") or _now(),
                        "last_run": a.get("last_run") if isinstance(a.get("last_run"), dict) else None,
                    })
                    continue
            elif a.get("link"):
                link = str(a["link"]).strip()
            if not _valid_link(link):
                continue
            fp = link_fingerprint(link)
            if fp in seen_fp:
                continue
            seen_fp.add(fp)
            group = str(a.get("group") or DEFAULT_GROUP).strip() or DEFAULT_GROUP
            if group not in groups:
                groups.append(group)
            alias = str(a.get("alias") or "").strip() or f"账号 {i + 1:02d}"
            accounts.append({
                "id": str(a.get("id") or f"acc_{secrets.token_hex(4)}"),
                "alias": alias[:60],
                "link_enc": a.get("link_enc") or encrypt_link(link, key),
                "link_fp": fp,
                "group": group,
                "enabled": bool(a.get("enabled", True)),
                "note": str(a.get("note") or "")[:200],
                "created_at": a.get("created_at") or _now(),
                "updated_at": a.get("updated_at") or _now(),
                "last_run": a.get("last_run") if isinstance(a.get("last_run"), dict) else None,
            })
        return {"version": ACCOUNTS_VERSION, "updated_at": raw.get("updated_at") or _now(),
                "groups": groups, "accounts": accounts}

    def load(self, auto_import=True):
        with self.lock:
            if self._loaded:
                return self.data
            if self.path.is_file():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                except Exception as e:
                    raise AccountStoreError(f"账号库文件损坏: {self.path.name}: {e}")
                if not isinstance(raw, dict):
                    raise AccountStoreError("账号库文件格式错误")
                dirty = any(a.get("link") and not a.get("link_enc") for a in (raw.get("accounts") or [])
                            if isinstance(a, dict))
                self.data = self._normalize_loaded(raw)
                self._loaded = True
                if dirty:
                    self.save()
            else:
                self._loaded = True
                self.data = {"version": ACCOUNTS_VERSION, "updated_at": _now(),
                             "groups": [DEFAULT_GROUP], "accounts": []}
                if auto_import:
                    try:
                        self.import_legacy_links()
                    except Exception:
                        pass
            return self.data

    def save(self):
        with self.lock:
            self.data["updated_at"] = _now()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except Exception:
                pass
            os.replace(tmp, self.path)

    def _ensure_group(self, name):
        g = (str(name or "").strip() or DEFAULT_GROUP)[:40]
        if g not in self.data["groups"]:
            self.data["groups"].append(g)
        return g

    def _find(self, account_id):
        for a in self.data["accounts"]:
            if a.get("id") == account_id:
                return a
        return None

    def _alias_of_fp(self, fp, exclude_id=None):
        for a in self.data["accounts"]:
            if a.get("id") != exclude_id and a.get("link_fp") == fp:
                return a.get("alias")
        return None

    @staticmethod
    def internal_view(a):
        """内部运行视图（含明文链接，绝不直接返回前端/写日志）。"""
        return {"id": a["id"], "alias": a["alias"], "group": a["group"],
                "enabled": bool(a.get("enabled", True)), "note": a.get("note", ""),
                "link": a["_link"], "link_fp": a["link_fp"]}

    @staticmethod
    def public_view(a):
        return {
            "id": a["id"],
            "alias": a["alias"],
            "group": a["group"],
            "enabled": bool(a.get("enabled", True)),
            "note": a.get("note", ""),
            "link_masked": mask_link(a.get("_link", "")),
            "has_link": bool(a.get("_link")),
            "created_at": a.get("created_at"),
            "updated_at": a.get("updated_at"),
            "last_run": a.get("last_run"),
        }

    def _decrypt_all(self):
        """为内部使用解密链接（不写回数据）；返回 [{**account, '_link': ...}]。"""
        out = []
        for a in self.data["accounts"]:
            b = dict(a)
            try:
                b["_link"] = decrypt_link(a["link_enc"], self._key())
            except AccountStoreError:
                b["_link"] = ""
            out.append(b)
        return out

    def _materialize_links(self):
        # 供 public_view/internal_view 使用；不持久化明文
        self._view_cache = self._decrypt_all()

    def list_accounts(self, group=None, enabled=None, query=None):
        with self.lock:
            self.load()
            view = self._decrypt_all()
            items = []
            for a in view:
                if group and group != "all" and a["group"] != group:
                    continue
                if enabled is not None and bool(a.get("enabled", True)) != bool(enabled):
                    continue
                if query:
                    q = str(query).lower()
                    if q not in a["alias"].lower() and q not in a["group"].lower() \
                            and q not in (a.get("note") or "").lower() \
                            and q not in mask_link(a.get("_link", "")).lower():
                        continue
                items.append(self.public_view(a))
            return items

    def groups_summary(self):
        with self.lock:
            self.load()
            view = self._decrypt_all()
            counts = {g: {"name": g, "total": 0, "enabled": 0} for g in self.data["groups"]}
            for a in view:
                g = a["group"]
                counts.setdefault(g, {"name": g, "total": 0, "enabled": 0})
                counts[g]["total"] += 1
                if a.get("enabled", True):
                    counts[g]["enabled"] += 1
            return list(counts.values())

    def stats(self):
        with self.lock:
            self.load()
            accs = self.data["accounts"]
            return {"total": len(accs), "enabled": sum(1 for a in accs if a.get("enabled", True)),
                    "disabled": sum(1 for a in accs if not a.get("enabled", True)),
                    "groups": len(self.data["groups"])}

    # ── 增删改 ──
    def add_account(self, link, alias="", group=DEFAULT_GROUP, enabled=True, note="",
                    created_at=None):
        link = str(link or "").strip()
        if not _valid_link(link):
            raise AccountStoreError("链接格式无效（需 http:// 或 https:// 开头）")
        with self.lock:
            self.load()
            fp = link_fingerprint(link)
            dup = self._alias_of_fp(fp)
            if dup:
                raise AccountStoreError(f"该链接已存在（别名：{dup}）")
            g = self._ensure_group(group)
            n = len(self.data["accounts"]) + 1
            al = (str(alias or "").strip() or f"账号 {n:02d}")[:60]
            acc = {
                "id": f"acc_{secrets.token_hex(4)}",
                "alias": al,
                "link_enc": encrypt_link(link, self._key()),
                "link_fp": fp,
                "group": g,
                "enabled": bool(enabled),
                "note": str(note or "").strip()[:200],
                "created_at": created_at or _now(),
                "updated_at": _now(),
                "last_run": None,
            }
            self.data["accounts"].append(acc)
            self.save()
            return self.public_view(dict(acc, _link=link))

    def batch_add(self, text, default_group=DEFAULT_GROUP, default_note=""):
        entries, errors = parse_account_lines(text, default_group=default_group,
                                              default_note=default_note)
        created, skipped = [], []
        with self.lock:
            self.load()
            used = {str(a.get("alias") or "") for a in self.data["accounts"]}
            seq = 1
            for e in entries:
                alias = e["alias"]
                if not alias:
                    while True:
                        cand = f"导入_{seq:03d}"
                        seq += 1
                        if cand not in used:
                            alias = cand
                            break
                    used.add(alias)
                try:
                    acc = self.add_account(e["link"], alias=alias, group=e["group"],
                                           note=e["note"], enabled=True)
                    created.append(acc)
                except AccountStoreError as err:
                    skipped.append({"alias": alias, "group": e["group"],
                                    "link_masked": mask_link(e["link"]), "reason": str(err)})
            return {"created": created, "skipped": skipped, "errors": errors,
                    "created_count": len(created), "skipped_count": len(skipped)}

    def import_legacy_links(self, path=None, text=None, default_group=DEFAULT_GROUP):
        with self.lock:
            self.load(auto_import=False)
            if text is None:
                p = Path(path) if path else self.legacy_links_path
                if not p.is_file():
                    return {"imported": 0, "skipped": 0, "errors": [], "source": str(p),
                            "found": False}
                raw = p.read_text(encoding="utf-8-sig", errors="ignore")
                source = str(p)
            else:
                raw = text
                source = "text"
            entries, errors = parse_account_lines(raw, default_group=default_group,
                                                  default_note="来自旧 链接.txt 导入")
            imported, skipped = 0, 0
            for e in entries:
                try:
                    self.add_account(e["link"], alias=e["alias"], group=e["group"],
                                     note=e["note"] or "来自旧 链接.txt 导入", enabled=True)
                    imported += 1
                except AccountStoreError:
                    skipped += 1
            if imported:
                self.save()
            return {"imported": imported, "skipped": skipped, "errors": errors,
                    "source": source, "found": True}

    def update_account(self, account_id, *, alias=None, group=None, enabled=None,
                       note=None, link=None):
        with self.lock:
            self.load()
            acc = self._find(account_id)
            if acc is None:
                raise AccountStoreError("账号不存在")
            if alias is not None:
                al = str(alias).strip()[:60]
                if not al:
                    raise AccountStoreError("别名不能为空")
                acc["alias"] = al
            if group is not None:
                acc["group"] = self._ensure_group(group)
            if enabled is not None:
                acc["enabled"] = bool(enabled)
            if note is not None:
                acc["note"] = str(note).strip()[:200]
            if link is not None and str(link).strip():
                lk = str(link).strip()
                if not _valid_link(lk):
                    raise AccountStoreError("链接格式无效（需 http:// 或 https:// 开头）")
                fp = link_fingerprint(lk)
                dup = self._alias_of_fp(fp, exclude_id=account_id)
                if dup:
                    raise AccountStoreError(f"该链接已存在（别名：{dup}）")
                acc["link_enc"] = encrypt_link(lk, self._key())
                acc["link_fp"] = fp
            acc["updated_at"] = _now()
            self.save()
            return self.public_view(dict(acc, _link=decrypt_link(acc["link_enc"], self._key())))

    def delete_account(self, account_id):
        with self.lock:
            self.load()
            before = len(self.data["accounts"])
            self.data["accounts"] = [a for a in self.data["accounts"] if a.get("id") != account_id]
            if len(self.data["accounts"]) == before:
                return False
            self.save()
            return True

    def delete_accounts(self, ids):
        ids = {str(x) for x in (ids or [])}
        with self.lock:
            self.load()
            before = len(self.data["accounts"])
            self.data["accounts"] = [a for a in self.data["accounts"] if a.get("id") not in ids]
            deleted = before - len(self.data["accounts"])
            if deleted:
                self.save()
            return deleted

    def set_enabled(self, ids, enabled):
        ids = {str(x) for x in (ids or [])}
        with self.lock:
            self.load()
            n = 0
            for a in self.data["accounts"]:
                if a.get("id") in ids:
                    a["enabled"] = bool(enabled)
                    a["updated_at"] = _now()
                    n += 1
            if n:
                self.save()
            return n

    def record_last_run(self, account_id, *, status, ok, elapsed_s=None, out_dir_rel=None,
                        spend_total_diamonds=0, steps_ok=0, steps_failed=0, steps_skipped=0,
                        finished_at=None):
        """记录账号上次运行结果（不含链接/令牌）。"""
        with self.lock:
            try:
                self.load()
            except Exception:
                return False
            acc = self._find(account_id)
            if acc is None:
                return False
            acc["last_run"] = {
                "finished_at": finished_at or _now(),
                "status": str(status or ""),
                "ok": bool(ok),
                "elapsed_s": elapsed_s,
                "out_dir_rel": out_dir_rel,
                "spend_total_diamonds": int(spend_total_diamonds or 0),
                "steps_ok": int(steps_ok or 0),
                "steps_failed": int(steps_failed or 0),
                "steps_skipped": int(steps_skipped or 0),
            }
            try:
                self.save()
            except Exception:
                return False
            return True

    # ── 分组 ──
    def add_group(self, name):
        with self.lock:
            self.load()
            g = str(name or "").strip()[:40]
            if not g:
                raise AccountStoreError("分组名称不能为空")
            if g in self.data["groups"]:
                raise AccountStoreError("分组已存在")
            self.data["groups"].append(g)
            self.save()
            return g

    def rename_group(self, old, new):
        with self.lock:
            self.load()
            old = str(old or "").strip()
            new = str(new or "").strip()[:40]
            if old == DEFAULT_GROUP:
                raise AccountStoreError("默认分组不可重命名")
            if old not in self.data["groups"]:
                raise AccountStoreError("分组不存在")
            if not new:
                raise AccountStoreError("新分组名称不能为空")
            if new == old:
                return new
            if new in self.data["groups"]:
                raise AccountStoreError("目标分组已存在")
            self.data["groups"] = [new if g == old else g for g in self.data["groups"]]
            for a in self.data["accounts"]:
                if a.get("group") == old:
                    a["group"] = new
                    a["updated_at"] = _now()
            self.save()
            return new

    def delete_group(self, name):
        with self.lock:
            self.load()
            name = str(name or "").strip()
            if name == DEFAULT_GROUP:
                raise AccountStoreError("默认分组不可删除")
            if name not in self.data["groups"]:
                raise AccountStoreError("分组不存在")
            self.data["groups"] = [g for g in self.data["groups"] if g != name]
            moved = 0
            for a in self.data["accounts"]:
                if a.get("group") == name:
                    a["group"] = DEFAULT_GROUP
                    a["updated_at"] = _now()
                    moved += 1
            self.save()
            return moved

    # ── 内部解析/导出 ──
    def resolve_for_run(self, account_ids=None, group=None, only_enabled=True):
        """按 id 列表/分组解析可运行账号（内部含明文链接，仅服务端使用）。"""
        with self.lock:
            self.load()
            view = self._decrypt_all()
            by_id = {a["id"]: a for a in view}
            if account_ids is not None:
                ids = []
                for x in account_ids:
                    s = str(x).strip()
                    if s and s not in ids:
                        ids.append(s)
                picked = []
                missing = []
                for i in ids:
                    if i in by_id:
                        picked.append(by_id[i])
                    else:
                        missing.append(i)
                if missing:
                    raise AccountStoreError(f"账号不存在: {', '.join(missing[:5])}")
            elif group and group != "all":
                picked = [a for a in view if a["group"] == group]
            else:
                picked = list(view)
            disabled = []
            if only_enabled:
                disabled = [a["alias"] for a in picked if not a.get("enabled", True)]
                picked = [a for a in picked if a.get("enabled", True)]
            accounts = []
            for idx, a in enumerate(picked, 1):
                if not _valid_link(a.get("_link")):
                    raise AccountStoreError(f"账号「{a['alias']}」链接无效，请重新编辑")
                accounts.append({
                    "id": a["id"], "alias": a["alias"], "group": a["group"],
                    "link": a["_link"], "link_fp": a["link_fp"], "index": idx,
                    "link_masked": mask_link(a["_link"]), "note": a.get("note", ""),
                })
            return accounts, disabled

    def export_masked(self):
        """导出脱敏账号库（不包含任何链接明文/密文/指纹）。"""
        with self.lock:
            self.load()
            view = self._decrypt_all()
            accounts = []
            for a in view:
                p = self.public_view(a)
                p.pop("has_link", None)
                accounts.append(p)
            return {
                "exported_at": _now(),
                "schema": "readouluo-accounts-export-v1",
                "links_included": False,
                "note": "默认导出不含链接明文；如需恢复运行请使用原 accounts.json 或重新从链接.txt/上号器导入。",
                "groups": list(self.data["groups"]),
                "accounts": accounts,
            }


# ────────────────────────── 离线自检 ──────────────────────────

def self_test():
    import tempfile

    ok = True
    details = []

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append(msg)
        else:
            ok = False
            details.append("FAIL: " + msg)

    _tok = "SECRETTOKEN" + "1234567890"
    _sig = "abcdef0123" + "456789"
    secret_link = ("https://7tu7tu.com/dldl?gid=1002997&pid=7&token=" + _tok
                   + "&time=1749404958&sign=" + _sig + "&appVer=1060&platCode=37wan")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        # 兼容旧 链接.txt 自动导入
        (root / "链接.txt").write_text(secret_link + "\n", encoding="utf-8")
        st = AccountStore(root=root)
        accs = st.list_accounts()
        check(len(accs) == 1 and accs[0]["alias"] == "账号 01" and accs[0]["group"] == DEFAULT_GROUP,
              "账号库为空时兼容旧 链接.txt 自动导入为账号（默认分组）")
        pub = accs[0]
        check(_tok not in json.dumps(pub, ensure_ascii=False)
              and "token=***" in pub["link_masked"] and "gid=1002997" in pub["link_masked"]
              and "sign=***" in pub["link_masked"],
              "对外视图链接脱敏：token/sign 值均为 ***，不含明文")
        raw_file = (root / "accounts.json").read_text(encoding="utf-8")
        check(_tok not in raw_file and "enc:v1:" in raw_file
              and (root / "accounts.key").is_file(),
              "落盘 accounts.json 仅保存 enc:v1 密文 + 本地密钥文件，不含链接明文")
        # 加密往返与篡改检测
        key = st._key()
        enc = encrypt_link(secret_link, key)
        check(decrypt_link(enc, key) == secret_link and "SECRETTOKEN" not in enc,
              "链接加密/解密往返正确且密文不含明文")
        bad = enc[:-4] + "AAAA"
        try:
            decrypt_link(bad, key)
            tamper_ok = False
        except AccountStoreError:
            tamper_ok = True
        check(tamper_ok, "密文篡改被 HMAC 校验拒绝")
        try:
            decrypt_link(enc, secrets.token_bytes(32))
            wrong_ok = False
        except AccountStoreError:
            wrong_ok = True
        check(wrong_ok, "错误密钥无法解密")
        # 批量粘贴解析
        txt = (
            "# comment\n"
            "主号\t" + secret_link.replace(_tok, "TOK_A") + "\t主力\t大号备注\n"
            "小号 | https://7tu7tu.com/dldl?gid=1&pid=2&token=TOK_B&sign=S2 | 小号组\n"
            "https://7tu7tu.com/dldl?gid=3&pid=4&token=TOK_C\n"
            "无效行没有链接\n"
        )
        r = st.batch_add(txt, default_group="批量组")
        check(r["created_count"] == 3 and len(r["errors"]) == 1
              and any(x["alias"] == "主号" and x["group"] == "主力" and x["note"] == "大号备注"
                      for x in r["created"])
              and any(x["alias"] == "小号" and x["group"] == "小号组" for x in r["created"])
              and any(x["group"] == "批量组" for x in r["created"]),
              "批量粘贴解析别名/链接/分组/备注并报告无效行")
        st2 = st.batch_add("重复 | " + secret_link.replace(_tok, "TOK_A"))
        check(st2["created_count"] == 0 and st2["skipped_count"] == 1
              and "已存在" in st2["skipped"][0]["reason"],
              "批量导入重复链接跳过并说明原因")
        # CRUD / 启用 / 分组
        added = st.add_account("https://7tu7tu.com/dldl?gid=9&pid=9&token=TOK_D", alias="待编辑",
                               group="测试组", note="n1")
        aid = added["id"]
        upd = st.update_account(aid, alias="改名", group="主力", enabled=False, note="n2")
        check(upd["alias"] == "改名" and upd["group"] == "主力" and upd["enabled"] is False
              and upd["note"] == "n2", "编辑别名/分组/启用/备注生效")
        upd2 = st.update_account(aid, link="https://7tu7tu.com/dldl?gid=9&pid=9&token=TOK_E")
        check("TOK_E" not in json.dumps(upd2, ensure_ascii=False) and upd2["link_masked"].startswith("https://"),
              "编辑链接后重新加密且仍只返回脱敏值")
        try:
            st.update_account(aid, link=secret_link.replace(_tok, "TOK_A"))
            dup_ok = False
        except AccountStoreError:
            dup_ok = True
        check(dup_ok, "编辑为已存在链接被拒绝")
        check(st.add_group("备用组") == "备用组", "新增分组")
        try:
            st.rename_group(DEFAULT_GROUP, "x"); ren_def = False
        except AccountStoreError:
            ren_def = True
        check(ren_def, "默认分组不可重命名")
        st.rename_group("备用组", "备用组2")
        check("备用组2" in st.data["groups"] and "备用组" not in st.data["groups"], "分组重命名")
        moved = st.delete_group("小号组")
        check(moved >= 1 and all(a["group"] == DEFAULT_GROUP for a in st.list_accounts()
                                  if a["alias"] == "小号"), "删除分组后账号移回默认分组")
        # 启用筛选与解析
        enabled_only = st.list_accounts(enabled=True)
        check(all(a["enabled"] for a in enabled_only) and all(a["id"] != aid for a in enabled_only),
              "按启用状态筛选")
        accs_run, disabled = st.resolve_for_run(None)
        check(aid not in [a["id"] for a in accs_run] and "改名" in disabled,
              "停用账号不进入运行列表并记录 disabled")
        picked, _ = st.resolve_for_run([r["created"][0]["id"]])
        pv = st.public_view(dict(st._find(picked[0]["id"]), _link=picked[0]["link"])) if picked else {}
        check(len(picked) == 1 and picked[0]["link"].startswith("https://")
              and "link" not in pv and "TOK_" not in json.dumps(pv, ensure_ascii=False),
              "内部解析含明文链接（仅服务端），公开视图不含明文")
        # 导出默认无明文
        exp = st.export_masked()
        ej = json.dumps(exp, ensure_ascii=False)
        check(exp["links_included"] is False and "TOK_" not in ej and "SECRETTOKEN" not in ej
              and "link_enc" not in ej and all("link" not in a for a in exp["accounts"]),
              "导出默认只含脱敏链接，不含链接明文/密文")
        # 上次运行记录
        st.record_last_run(aid, status="done", ok=True, elapsed_s=12.3, out_dir_rel="open_verify/x",
                           spend_total_diamonds=0, steps_ok=3, steps_failed=0, steps_skipped=1)
        again = next(a for a in st.list_accounts() if a["id"] == aid)
        check(again["last_run"]["ok"] and again["last_run"]["steps_skipped"] == 1,
              "记录账号上次运行结果（不含链接）")
        # 删除
        n_del = st.delete_accounts([aid])
        check(n_del == 1 and all(a["id"] != aid for a in st.list_accounts()), "批量删除账号")
        # 重新加载仍可解密
        st_b = AccountStore(root=root)
        check(len(st_b.list_accounts()) >= 3 and any("token=***" in a["link_masked"]
                                                     for a in st_b.list_accounts()),
              "重新加载账号库可正常解密并继续脱敏展示")
        # 独立账号库文件路径（供测试服务使用，不影响默认仓库）
        alt = AccountStore(root=root, accounts_path=root / "alt" / "accounts.json",
                           legacy_links_path=root / "nonexist.txt")
        check(alt.stats()["total"] == 0, "支持自定义 accounts.json 路径")
    return ok, details


if __name__ == "__main__":
    ok, details = self_test()
    print("\n".join(details))
    raise SystemExit(0 if ok else 1)
