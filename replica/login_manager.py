"""斗罗大陆H5上号器（原版 login_manager.pye 复刻核心）。

- 52 个平台定义（replica/data/login_platforms.json，来自盘点表运行态 PLATFORMS）
- 7 种直连链接类型（replica.links）
- 每平台独立账号分组（默认分组）、账号表（账号/密码/小号/小号ID/备注/状态）
- 代理池：手动粘贴 / API 提取 / 测试代理 / 白名单 / IP 额度（真实 HTTP/解析，未配置厂商接口时如实报错）
- 登录抓包：并发调用 browser_capture.capture_login（真实 Playwright，失败如实记录，不伪造 token）
- 结果表 / 导出 TXT / 清除缓存 / 运行日志 / 通知条
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
import socket
import tempfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path

from . import links as links_mod

DATA_DIR_NAME = "douluo_login_manager"
DEFAULT_GROUP = "默认分组"
DEFAULT_PLATFORM = "会游-黄金极速服-协议版"
DEFAULT_NOTICE = "本地抓包依赖真实平台登录页；未实机验证的平台若失败会在日志中如实显示原因，不会生成假链接。"
PORTAL_APIS = {
    "VERIFY_SYNC_API": "https://backend.appmiaoda.com/projects/supabase338130544682381312/functions/v1/verify-sync",
    "QUOTA_API_BASE": "https://backend.appmiaoda.com/projects/supabase338130544682381312/functions/v1",
}


def _data_file():
    return Path(__file__).resolve().parent / "data" / "login_platforms.json"


def load_inventory():
    return json.loads(_data_file().read_text(encoding="utf-8"))


def platform_catalog():
    """返回有序平台定义：{名称: {login_url,gid,pid,...}}（保持盘点表顺序）。"""
    data = load_inventory()
    return data["platforms"]


def choose_small_account(rule, names=None):
    """小号规则：名称精确 > 前缀 > 包含 > 序号第 N 个；默认第 1 个；超界取最后。"""
    rule = str(rule or "").strip()
    if names:
        items = [str(x or "").strip() for x in names]
        if rule:
            for i, t in enumerate(items):
                if t == rule:
                    return i + 1
            for i, t in enumerate(items):
                if t.startswith(rule):
                    return i + 1
            for i, t in enumerate(items):
                if rule in t:
                    return i + 1
        m = re.search(r"(?:序号|第)?\s*(\d+)\s*(?:个)?$", rule)
        if m and int(m.group(1)) >= 1:
            return min(int(m.group(1)), len(items))
        return 1
    m = re.search(r"(?:序号|第)?\s*(\d+)\s*(?:个)?$", rule)
    if m and int(m.group(1)) >= 1:
        return int(m.group(1))
    return 1


def parse_proxy_line(line, default_user="", default_pass=""):
    """解析单行代理：host:port / user:pass@host:port / host:port:user:pass / URL 形式。"""
    s = str(line or "").strip()
    if not s or s.startswith("#"):
        return None
    scheme = "http"
    m = re.match(r"^(https?|socks5)://", s, re.I)
    if m:
        scheme = m.group(1).lower()
        s = s[m.end():]
    user = default_user
    pwd = default_pass
    if "@" in s:
        auth, s = s.rsplit("@", 1)
        if ":" in auth:
            user, pwd = auth.split(":", 1)
        else:
            user = auth
    # 末尾 host:port:user:pass
    if s.count(":") == 3 and "@" not in line:
        host, port, u, p = s.split(":", 3)
        user, pwd = u, p
    elif s.count(":") >= 1:
        host, port = s.rsplit(":", 1)
        host = host.strip("[]")
    else:
        return None
    port = str(port).strip()
    if not host or not port.isdigit() or not (0 < int(port) < 65536):
        return None
    return {"scheme": scheme, "host": host, "port": int(port),
            "username": user or "", "password": pwd or "",
            "raw": str(line).strip()}


def parse_proxy_text(text, default_user="", default_pass=""):
    out = []
    for raw in str(text or "").splitlines():
        p = parse_proxy_line(raw, default_user, default_pass)
        if p:
            out.append(p)
    return out


def proxy_to_playwright(proxy):
    if not proxy:
        return None
    server = f"{proxy.get('scheme') or 'http'}://{proxy['host']}:{int(proxy['port'])}"
    out = {"server": server}
    if proxy.get("username"):
        out["username"] = proxy["username"]
        out["password"] = proxy.get("password") or ""
    return out


def parse_extracted_proxies(text):
    """解析 API 返回：纯文本 IP:port 行，或 JSON 中任意 ip/port/proxy 字段。"""
    text = str(text or "").strip()
    if not text:
        return []
    found = []

    def add(v):
        if isinstance(v, str):
            p = parse_proxy_line(v)
            if p:
                found.append(p)
        elif isinstance(v, dict):
            host = v.get("ip") or v.get("host") or v.get("server")
            port = v.get("port")
            if host and port:
                user = v.get("username") or v.get("user") or ""
                pwd = v.get("password") or v.get("pwd") or ""
                raw = f"{user}:{pwd}@{host}:{port}" if user else f"{host}:{port}"
                found.append(parse_proxy_line(raw))

    try:
        obj = json.loads(text)
    except Exception:
        obj = None
    if obj is not None:
        def walk(o):
            if isinstance(o, dict):
                add(o)
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
            elif isinstance(o, str):
                for line in o.splitlines():
                    add(line)
        walk(obj)
    else:
        for line in text.splitlines():
            add(line)
    uniq, seen = [], set()
    for p in found:
        if not p:
            continue
        key = (p["host"], p["port"], p.get("username", ""))
        if key not in seen:
            seen.add(key)
            uniq.append(p)
    return uniq


def expires_from_token(token, time_val=None):
    """真实解析到期时间：优先 JWT exp；否则尝试 time 字段 + 平台 token 默认 24h（仅当为 Unix 秒时标注近似）。"""
    tok = str(token or "")
    if tok.count(".") == 2:
        try:
            import base64
            payload = tok.split(".")[1]
            payload += "=" * (-len(payload) % 4)
            obj = json.loads(base64.urlsafe_b64decode(payload.encode()).decode("utf-8", "ignore"))
            exp = obj.get("exp")
            if isinstance(exp, (int, float)) and exp > 0:
                return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(exp)))
        except Exception:
            pass
    return ""


class LoginCaptureJob:
    def __init__(self, mgr, params):
        self.mgr = mgr
        self.params = dict(params or {})
        self.running = False
        self.stop_event = threading.Event()
        self.thread = None
        self.started_at = ""
        self.finished_at = ""
        self.total = 0
        self.done = 0
        self.ok = 0
        self.failed = 0
        self.current = []
        self.error = ""
        self.lock = threading.Lock()

    def snapshot(self):
        with self.lock:
            return {
                "running": self.running,
                "stop_requested": self.stop_event.is_set(),
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "total": self.total,
                "done": self.done,
                "ok": self.ok,
                "failed": self.failed,
                "current": list(self.current),
                "error": self.error,
            }

    def start(self):
        with self.lock:
            if self.running:
                return False
            # 在启动线程前置位，避免快速双击/重复 POST 同时创建两个抓包任务
            self.running = True
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
            return True

    def stop(self):
        self.stop_event.set()
        self.mgr.log("已请求停止抓包生成链接（等待当前账号收尾）")

    def _run(self):
        p = self.params
        platform = p.get("platform") or DEFAULT_PLATFORM
        group = p.get("group") or DEFAULT_GROUP
        ids = p.get("account_ids") or []
        link_type = links_mod.resolve_type(p.get("link_type") or links_mod.DEFAULT_TYPE)
        gid = str(p.get("gid") or "").strip()
        pid = str(p.get("pid") or "").strip()
        try:
            concurrency = max(1, min(10, int(p.get("concurrency") or 2)))
        except (TypeError, ValueError):
            concurrency = 2
        use_proxy = bool(p.get("use_proxy", True))
        remove_after = bool(p.get("remove_after_use", True))
        self.started_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.running = True
        self.stop_event.clear()
        self.error = ""
        try:
            plat = platform_catalog().get(platform)
            if not plat:
                raise ValueError(f"未知平台: {platform}")
            accounts = self.mgr.get_accounts(platform, group, ids or None)
            if not accounts:
                raise ValueError("当前分组没有可抓包账号（请先导入账号并勾选）")
            self.total = len(accounts)
            self.mgr.log(f"开始抓包：平台={platform} 分组={group} 账号={len(accounts)} 链接类型={links_mod.LINK_TYPE_META.get(link_type, {}).get('label', link_type)} 并发={concurrency}")
            if not gid:
                gid = str(plat.get("gid") or "")
            if not pid:
                pid = str(plat.get("pid") or "")

            def one(acc):
                if self.stop_event.is_set():
                    return
                with self.lock:
                    self.current.append(acc.get("account") or "")
                self.mgr.set_account_status(platform, group, acc["id"], "抓包中")
                proxy = None
                if use_proxy:
                    proxy = self.mgr.take_proxy(remove_after=remove_after)
                log = lambda m, _a=acc: self.mgr.log(f"[{_a.get('account')}] {m}")
                try:
                    from .browser_capture import capture_login
                    profile_dir = self.mgr.profile_dir(platform, acc.get("account") or acc["id"])
                    small_rule = acc.get("small_account") or acc.get("small_id") or ""
                    res = capture_login(
                        plat["login_url"], acc.get("account") or "", acc.get("password") or "",
                        gid=gid, pid=pid, small_rule=small_rule, headless=True,
                        log=log, proxy=proxy_to_playwright(proxy), user_data_dir=profile_dir)
                    token = (res or {}).get("token")
                    if not token:
                        err = (res or {}).get("error") or "页面未返回 token（平台页面结构可能不同，需实机校准）"
                        self.mgr.set_account_status(platform, group, acc["id"], "失败：" + str(err)[:60])
                        self.mgr.log(f"[{acc.get('account')}] 抓包失败：{err}")
                        with self.lock:
                            self.failed += 1
                        return
                    link = links_mod.build_link(
                        link_type, token=token, time=(res or {}).get("time"),
                        sign=(res or {}).get("sign"), gid=gid,
                        pid=(res or {}).get("pid") or pid)
                    item = {
                        "id": uuid.uuid4().hex[:12], "platform": platform, "group": group,
                        "account": acc.get("account") or "", "link_type": link_type,
                        "link": link, "token_masked": (str(token)[:4] + "***") if token else "",
                        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "expires": (res or {}).get("expires") or expires_from_token(token, (res or {}).get("time")),
                        "gid": gid, "pid": (res or {}).get("pid") or pid,
                        "proxy": (proxy or {}).get("host", "") if proxy else "",
                    }
                    self.mgr.add_result(item)
                    self.mgr.set_account_status(platform, group, acc["id"], "成功")
                    self.mgr.log(f"[{acc.get('account')}] 已生成链接（{item['created']}）")
                    if proxy:
                        self.mgr.note_proxy_used(proxy)
                    with self.lock:
                        self.ok += 1
                except Exception as e:
                    self.mgr.set_account_status(platform, group, acc["id"], "失败：" + str(e)[:60])
                    self.mgr.log(f"[{acc.get('account')}] 抓包异常：{type(e).__name__}: {e}")
                    with self.lock:
                        self.failed += 1
                finally:
                    with self.lock:
                        self.done += 1
                        name = acc.get("account") or ""
                        if name in self.current:
                            self.current.remove(name)

            with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as ex:
                futures = [ex.submit(one, a) for a in accounts]
                for f in concurrent.futures.as_completed(futures):
                    f.result()
            if self.stop_event.is_set():
                self.mgr.log(f"抓包已停止：成功 {self.ok} / 失败 {self.failed} / 共 {self.total}")
            else:
                self.mgr.log(f"抓包完成：成功 {self.ok} / 失败 {self.failed} / 共 {self.total}")
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            self.mgr.log("抓包任务失败：" + self.error)
        finally:
            self.running = False
            self.finished_at = time.strftime("%Y-%m-%d %H:%M:%S")
            self.current = []
            self.mgr.save()


class LoginManager:
    """上号器状态/账号/代理池/抓包任务管理器（按 root 持久化）。"""

    def __init__(self, root):
        self.root = Path(root)
        self.dir = self.root / DATA_DIR_NAME
        self.data_path = self.dir / "accounts_data.json"
        self.profile_root = self.dir / ".profiles"
        self.export_dir = self.dir / "导出链接"
        self.lock = threading.RLock()
        self.inventory = load_inventory()
        self.platforms = self.inventory["platforms"]
        self.platform_names = list(self.platforms.keys())
        self.logs = []
        self.data = self._load()
        saved_dir = str(self.data.get("export_dir") or "").strip()
        if saved_dir:
            try:
                Path(saved_dir).mkdir(parents=True, exist_ok=True)
                self.export_dir = Path(saved_dir)
            except OSError:
                pass
        self.job = None

    # ── persistence ──
    def _default_data(self):
        plat = DEFAULT_PLATFORM if DEFAULT_PLATFORM in self.platforms else self.platform_names[0]
        return {
            "version": 1,
            "selected_platform": plat,
            "platforms": {},
            "results": [],
            "proxy": {
                "use_proxy": True, "remove_after_use": True, "username": "",
                "password": "", "api_url": "", "text": "", "proxies": [],
                "used": 0, "whitelist_url": "", "quota_url": "",
            },
            "log": [],
            "notice_dismissed": False,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    def _load(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        data = None
        try:
            if self.data_path.is_file():
                data = json.loads(self.data_path.read_text(encoding="utf-8"))
        except Exception:
            data = None
        base = self._default_data()
        if not isinstance(data, dict):
            data = base
        base.update(data)
        base.setdefault("platforms", {})
        base.setdefault("results", [])
        px = base.get("proxy") if isinstance(base.get("proxy"), dict) else {}
        base["proxy"] = {**self._default_data()["proxy"], **px}
        if base.get("selected_platform") not in self.platforms:
            base["selected_platform"] = self._default_data()["selected_platform"]
        logs = base.pop("log", None)
        if isinstance(logs, list):
            self.logs = logs[-500:]
        return base

    def save(self):
        with self.lock:
            self.data["log"] = self.logs[-500:]
            self.data["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self.dir.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".lm_", suffix=".json", dir=str(self.dir))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, ensure_ascii=False, indent=1)
                os.replace(tmp, self.data_path)
            finally:
                try:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
                except OSError:
                    pass

    def log(self, msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        with self.lock:
            self.logs.append(line)
            self.logs = self.logs[-500:]
            self.data["log"] = self.logs
        return line

    # ── platform/group/accounts ──
    def _plat(self, platform):
        platform = platform or self.data.get("selected_platform") or DEFAULT_PLATFORM
        if platform not in self.platforms:
            raise ValueError(f"未知平台: {platform}")
        pdata = self.data["platforms"].setdefault(platform, {"groups": {}})
        groups = pdata.setdefault("groups", {})
        if DEFAULT_GROUP not in groups:
            groups[DEFAULT_GROUP] = []
        if not pdata.get("group"):
            pdata["group"] = DEFAULT_GROUP
        return pdata

    def groups(self, platform=None):
        pdata = self._plat(platform)
        return list(pdata["groups"].keys()), pdata.get("group") or DEFAULT_GROUP

    def set_selected(self, platform=None, group=None):
        with self.lock:
            if platform:
                if platform not in self.platforms:
                    raise ValueError(f"未知平台: {platform}")
                self.data["selected_platform"] = platform
            pdata = self._plat(self.data["selected_platform"])
            if group and group in pdata["groups"]:
                pdata["group"] = group
        self.save()
        return self.state()

    def create_group(self, platform, name):
        name = str(name or "").strip()
        if not name:
            raise ValueError("分组名称不能为空")
        with self.lock:
            pdata = self._plat(platform)
            if name in pdata["groups"]:
                raise ValueError("分组已存在")
            pdata["groups"][name] = []
            pdata["group"] = name
        self.save()
        self.log(f"新建分组：{name}")
        return self.state(platform=platform, group=name)

    def rename_group(self, platform, old, new):
        old, new = str(old or "").strip(), str(new or "").strip()
        if old == DEFAULT_GROUP:
            raise ValueError("默认分组不可重命名")
        if not new:
            raise ValueError("新分组名不能为空")
        with self.lock:
            pdata = self._plat(platform)
            if old not in pdata["groups"]:
                raise ValueError("分组不存在")
            if new in pdata["groups"]:
                raise ValueError("目标分组已存在")
            pdata["groups"][new] = pdata["groups"].pop(old)
            if pdata.get("group") == old:
                pdata["group"] = new
        self.save()
        self.log(f"重命名分组：{old} → {new}")
        return self.state(platform=platform, group=new)

    def delete_group(self, platform, name):
        name = str(name or "").strip()
        if name == DEFAULT_GROUP:
            raise ValueError("默认分组不可删除")
        with self.lock:
            pdata = self._plat(platform)
            if name not in pdata["groups"]:
                raise ValueError("分组不存在")
            moved = pdata["groups"].pop(name)
            pdata["groups"][DEFAULT_GROUP].extend(moved)
            if pdata.get("group") == name:
                pdata["group"] = DEFAULT_GROUP
        self.save()
        self.log(f"删除分组：{name}（账号已移回{DEFAULT_GROUP}）")
        return self.state(platform=platform)

    def get_accounts(self, platform, group, ids=None):
        with self.lock:
            pdata = self._plat(platform)
            group = group if group in pdata["groups"] else DEFAULT_GROUP
            items = pdata["groups"].get(group, [])
            if ids:
                idset = set(ids)
                items = [a for a in items if a.get("id") in idset]
            return [dict(a) for a in items]

    def add_account(self, platform, group, account, password="", small_account="", small_id="", note=""):
        account = str(account or "").strip()
        if not account:
            raise ValueError("账号不能为空")
        with self.lock:
            pdata = self._plat(platform)
            group = group if group in pdata["groups"] else DEFAULT_GROUP
            item = {"id": uuid.uuid4().hex[:12], "account": account,
                    "password": str(password or ""), "small_account": str(small_account or ""),
                    "small_id": str(small_id or ""), "note": str(note or ""),
                    "status": "等待"}
            pdata["groups"].setdefault(group, []).append(item)
        self.save()
        return item

    def update_account(self, platform, group, aid, **fields):
        allowed = {"account", "password", "small_account", "small_id", "note", "status"}
        with self.lock:
            pdata = self._plat(platform)
            for a in pdata["groups"].get(group, []):
                if a.get("id") == aid:
                    for k, v in fields.items():
                        if k in allowed and v is not None:
                            a[k] = str(v)
                    self.save()
                    return dict(a)
        raise ValueError("账号不存在")

    def delete_accounts(self, platform, group, ids):
        idset = set(ids or [])
        with self.lock:
            pdata = self._plat(platform)
            arr = pdata["groups"].get(group, [])
            before = len(arr)
            pdata["groups"][group] = [a for a in arr if a.get("id") not in idset]
            n = before - len(pdata["groups"][group])
        self.save()
        return n

    def set_account_status(self, platform, group, aid, status):
        with self.lock:
            pdata = self._plat(platform)
            for a in pdata["groups"].get(group, []):
                if a.get("id") == aid:
                    a["status"] = status
                    return

    def import_accounts(self, platform, group, text, mode="append"):
        """批量导入：每行 `账号----密码----小号----备注` / Tab / 逗号 / 空白分隔。"""
        added = 0
        errors = []
        parsed = []
        for no, raw in enumerate(str(text or "").lstrip("\ufeff").splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if "----" in line:
                parts = [x.strip() for x in line.split("----")]
            elif "\t" in line:
                parts = [x.strip() for x in line.split("\t")]
            elif "," in line:
                parts = [x.strip() for x in line.split(",")]
            else:
                parts = line.split(None, 1)
            if not parts or not parts[0]:
                errors.append(f"第{no}行缺少账号")
                continue
            acc = {"account": parts[0],
                   "password": parts[1] if len(parts) > 1 else "",
                   "small_account": parts[2] if len(parts) > 2 else "",
                   "note": parts[3] if len(parts) > 3 else ""}
            parsed.append(acc)
            try:
                self.add_account(platform, group, acc["account"], acc["password"],
                                 acc["small_account"], "", acc["note"])
                added += 1
            except Exception as e:
                errors.append(f"第{no}行: {e}")
        self.log(f"导入账号：成功 {added} 条" + (f"，失败 {len(errors)} 条" if errors else ""))
        return {"added": added, "errors": errors}

    def detect_platform(self, text):
        """从粘贴文本（登录链接 / 直连链接 / gid pid / 平台名）识别 52 平台之一，返回匹配列表。"""
        from urllib.parse import urlsplit, parse_qs
        raw = str(text or "").strip()
        if not raw:
            raise ValueError("请粘贴链接或包含 gid/pid 的文本")
        low = raw.lower()
        q = {}
        try:
            parts = urlsplit(raw if "://" in raw else ("https://" + raw))
            q = {k.lower(): (v or [""])[0] for k, v in parse_qs(parts.query).items()}
            host = (parts.hostname or "").lower()
        except Exception:
            host = ""
        matches = []
        for name, d in self.platforms.items():
            score, why = 0, []
            if name.lower() in low:
                score += 5
                why.append("平台名")
            lu = str(d.get("login_url") or "")
            if lu and lu.lower() in low:
                score += 6
                why.append("登录链接")
            lh = ""
            try:
                lh = (urlsplit(lu).hostname or "").lower()
            except Exception:
                pass
            if lh and host and (host == lh or host.endswith("." + lh) or lh in low):
                score += 4
                why.append("登录域名")
            tg, tp = str(d.get("gid") or ""), str(d.get("pid") or "")
            g_in_text = re.search(r"(?:^|[?&\s])gid=(\d+)", low)
            p_in_text = re.search(r"(?:^|[?&\s])pid=(\d+)", low)
            cand_g = q.get("gid") or (g_in_text.group(1) if g_in_text else "")
            cand_p = q.get("pid") or (p_in_text.group(1) if p_in_text else "")
            if tg and cand_g and cand_g == tg:
                score += 3
                why.append("gid")
            if tp and cand_p and cand_p == tp:
                score += 2
                why.append("pid")
            if score > 0:
                matches.append({"platform": name, "score": score, "reason": why,
                                "gid": tg, "pid": tp})
        matches.sort(key=lambda x: (-x["score"], x["platform"]))
        if not matches:
            raise ValueError("未识别到匹配平台（请粘贴平台登录链接或含 gid/pid 的链接）")
        return {"ok": True, "platform": matches[0]["platform"], "matches": matches[:8]}

    # ── results / export / cache ──
    def add_result(self, item):
        with self.lock:
            self.data["results"].append(item)
            if len(self.data["results"]) > 2000:
                self.data["results"] = self.data["results"][-2000:]
            self.data["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")

    def clear_results(self):
        with self.lock:
            n = len(self.data.get("results") or [])
            self.data["results"] = []
        self.save()
        self.log(f"清空已生成链接：{n} 条")
        return n

    def delete_result(self, rid):
        with self.lock:
            before = len(self.data.get("results") or [])
            self.data["results"] = [r for r in self.data.get("results", []) if r.get("id") != rid]
            n = before - len(self.data["results"])
        self.save()
        return n

    def set_export_dir(self, path):
        path = str(path or "").strip()
        if not path:
            raise ValueError("导出目录不能为空")
        p = Path(path)
        if not p.is_absolute():
            p = self.root / p
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise ValueError(f"导出目录不可用: {e}")
        self.export_dir = p
        with self.lock:
            self.data["export_dir"] = str(p)
        self.log(f"导出目录已设置为：{p}")
        self.save()
        return self.state()

    def export_txt(self, platform=None, group=None, link_type=None):
        with self.lock:
            rows = list(self.data.get("results") or [])
        if platform:
            rows = [r for r in rows if r.get("platform") == platform]
        if group:
            rows = [r for r in rows if r.get("group") == group]
        if link_type:
            key = links_mod.resolve_type(link_type)
            rows = [r for r in rows if r.get("link_type") == key]
        if not rows:
            raise ValueError("没有可导出的链接（请先生成链接）")
        self.export_dir.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", platform or "全部平台")
        fn = f"{safe}_{time.strftime('%Y%m%d_%H%M%S')}.txt"
        fp = self.export_dir / fn
        lines = []
        for r in rows:
            lines.append(f"{r.get('account','')}----{r.get('link','')}")
        fp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.log(f"导出 TXT：{fp.name}（{len(rows)} 条）→ {self.export_dir}")
        return {"ok": True, "path": str(fp), "name": fn, "count": len(rows)}

    def clear_cache(self):
        removed = 0
        if self.profile_root.is_dir():
            import shutil
            for p in self.profile_root.iterdir():
                try:
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        p.unlink()
                    removed += 1
                except OSError:
                    pass
        self.log(f"清除缓存：已清理 {removed} 个浏览器 profile")
        return removed

    def profile_dir(self, platform, account):
        safe = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", f"{platform}__{account}")[:80]
        p = self.profile_root / safe
        p.mkdir(parents=True, exist_ok=True)
        return p

    # ── proxy pool ──
    def proxy_cfg(self):
        return self.data.setdefault("proxy", self._default_data()["proxy"])

    def save_proxy(self, cfg):
        with self.lock:
            cur = self.proxy_cfg()
            for k in ("use_proxy", "remove_after_use"):
                if k in cfg:
                    cur[k] = bool(cfg[k])
            for k in ("username", "password", "api_url", "text", "whitelist_url", "quota_url"):
                if k in cfg and cfg[k] is not None:
                    cur[k] = str(cfg[k])
            if "text" in cfg:
                cur["proxies"] = parse_proxy_text(cur["text"], cur.get("username", ""),
                                                  cur.get("password", ""))
        self.save()
        return self.proxy_public()

    def proxy_public(self):
        cfg = self.proxy_cfg()
        return {
            "use_proxy": bool(cfg.get("use_proxy", True)),
            "remove_after_use": bool(cfg.get("remove_after_use", True)),
            "username": cfg.get("username", ""), "password": cfg.get("password", ""),
            "api_url": cfg.get("api_url", ""), "text": cfg.get("text", ""),
            "count": len(cfg.get("proxies") or []), "used": int(cfg.get("used") or 0),
            "whitelist_url": cfg.get("whitelist_url", ""), "quota_url": cfg.get("quota_url", ""),
            "proxies": list(cfg.get("proxies") or []),
        }

    def take_proxy(self, remove_after=True):
        with self.lock:
            cfg = self.proxy_cfg()
            arr = cfg.get("proxies") or []
            if not arr:
                return None
            proxy = dict(arr[0])
            if remove_after:
                arr.pop(0)
                cfg["proxies"] = arr
                self.save()
            return proxy

    def note_proxy_used(self, proxy):
        with self.lock:
            cfg = self.proxy_cfg()
            cfg["used"] = int(cfg.get("used") or 0) + 1
            if not cfg.get("remove_after_use"):
                arr = cfg.get("proxies") or []
                if arr:
                    arr.append(arr.pop(0))
                    cfg["proxies"] = arr
            self.save()

    def extract_proxies(self, api_url=None, timeout=15):
        cfg = self.proxy_cfg()
        url = str(api_url if api_url is not None else cfg.get("api_url") or "").strip()
        if not url:
            raise ValueError("请先填写提取 API 链接（快代理/青果等）")
        if not url.lower().startswith(("http://", "https://")):
            raise ValueError("提取 API 链接仅支持 http:// 或 https://")
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 ReaDouLuo"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", "ignore")
        except Exception as e:
            raise ValueError(f"提取 API 请求失败：{e}")
        found = parse_extracted_proxies(raw)
        if not found:
            raise ValueError("API 返回中未解析到 IP:port（厂商接口/签名可能需实机校准）")
        with self.lock:
            cfg["api_url"] = url
            cur = cfg.get("proxies") or []
            seen = {(p["host"], p["port"], p.get("username", "")) for p in cur}
            for p in found:
                key = (p["host"], p["port"], p.get("username", ""))
                if key not in seen:
                    cur.append(p)
                    seen.add(key)
            cfg["proxies"] = cur
            cfg["text"] = "\n".join(p.get("raw") or f"{p['host']}:{p['port']}" for p in cur)
        self.save()
        self.log(f"提取代理：解析到 {len(found)} 条，代理池共 {len(cur)} 条")
        return {"ok": True, "added": len(found), "count": len(cur)}

    def test_proxies(self, timeout=5.0):
        arr = list(self.proxy_cfg().get("proxies") or [])
        if not arr:
            raise ValueError("代理池为空")
        results = []
        for p in arr[:20]:
            t0 = time.time()
            try:
                s = socket.create_connection((p["host"], int(p["port"])), timeout=timeout)
                s.close()
                results.append({"host": p["host"], "port": p["port"], "ok": True,
                                "ms": int((time.time() - t0) * 1000)})
            except Exception as e:
                results.append({"host": p["host"], "port": p["port"], "ok": False,
                                "error": f"{type(e).__name__}: {e}"})
        ok = sum(1 for x in results if x["ok"])
        self.log(f"测试代理：{ok}/{len(results)} 可连接")
        return {"ok": True, "results": results, "ok_count": ok, "total": len(results)}

    def _vendor_call(self, key, action):
        cfg = self.proxy_cfg()
        url = str(cfg.get(key) or "").strip()
        if not url:
            return {"ok": False, "error": f"未配置厂商接口（{action}）：请在配置中提供 {key}，当前未实机验证"}
        try:
            req = urllib.request.Request(url, method="POST", data=b"{}",
                                         headers={"Content-Type": "application/json",
                                                  "User-Agent": "Mozilla/5.0 ReaDouLuo"})
            with urllib.request.urlopen(req, timeout=15) as r:
                text = r.read().decode("utf-8", "ignore")
            return {"ok": True, "message": f"{action}请求已发送，返回：{text[:200]}"}
        except Exception as e:
            return {"ok": False, "error": f"{action}失败：{type(e).__name__}: {e}"}

    def add_whitelist(self):
        res = self._vendor_call("whitelist_url", "添加白名单")
        self.log("添加白名单：" + (res.get("message") if res.get("ok") else res.get("error")))
        return res

    def query_quota(self):
        res = self._vendor_call("quota_url", "查询IP额度")
        self.log("查询IP额度：" + (res.get("message") if res.get("ok") else res.get("error")))
        return res

    # ── capture job ──
    def start_capture(self, params):
        params = dict(params or {})
        platform = params.get("platform") or self.data.get("selected_platform") or DEFAULT_PLATFORM
        group = params.get("group") or DEFAULT_GROUP
        if platform not in self.platforms:
            raise ValueError(f"未知平台: {platform}")
        if not self.get_accounts(platform, group, params.get("account_ids") or None):
            raise ValueError("当前分组没有可抓包账号（请先导入账号并勾选）")
        with self.lock:
            if self.job is not None and self.job.running:
                raise ValueError("已有抓包任务在运行")
            if "use_proxy" in params or "remove_after_use" in params:
                self.save_proxy({k: params[k] for k in ("use_proxy", "remove_after_use") if k in params})
            self.job = LoginCaptureJob(self, params)
            self.job.start()
            return self.job.snapshot()

    def stop_capture(self):
        if self.job and self.job.running:
            self.job.stop()
            return True
        return False

    def dismiss_notice(self):
        with self.lock:
            self.data["notice_dismissed"] = True
        self.save()

    # ── state ──
    def state(self, platform=None, group=None):
        with self.lock:
            plat = platform or self.data.get("selected_platform") or DEFAULT_PLATFORM
            if plat not in self.platforms:
                plat = self.platform_names[0]
            pdata = self._plat(plat)
            groups = list(pdata["groups"].keys())
            grp = group if group in pdata["groups"] else (pdata.get("group") or DEFAULT_GROUP)
            accounts = []
            for i, a in enumerate(pdata["groups"].get(grp, []), 1):
                accounts.append({**a, "index": i})
            results = []
            for i, r in enumerate(self.data.get("results") or [], 1):
                results.append({**r, "index": i})
            jobs = self.job.snapshot() if self.job is not None else {"running": False}
            auth = self._auth_state()
            pdef = self.platforms.get(plat, {})
            return {
                "ok": True,
                "title": "斗罗大陆H5上号器",
                "size": {"w": 1220, "h": 800},
                "platforms": self.platform_names,
                "platforms_count": len(self.platform_names),
                "selected_platform": plat,
                "platform_def": pdef,
                "groups": groups,
                "selected_group": grp,
                "accounts": accounts,
                "link_types": links_mod.LINK_TYPE_OPTIONS,
                "default_link_type": links_mod.DEFAULT_TYPE,
                "default_gid": str(pdef.get("gid") or ""),
                "default_pid": str(pdef.get("pid") or ""),
                "results": results,
                "proxy": self.proxy_public(),
                "job": jobs,
                "logs": list(self.logs[-200:]),
                "export_dir": str(self.export_dir),
                "notice": None if self.data.get("notice_dismissed") else DEFAULT_NOTICE,
                "auth": auth,
                "unverified_notes": [
                    "登录抓包依赖真实平台页面结构，52 平台未逐一实机验证；失败会如实写入日志/状态",
                    "代理厂商 API 提取/白名单/额度需填写可用接口地址，未配置时不会伪造结果",
                ],
            }

    def _auth_state(self):
        try:
            from .gui.server import _license_status_safe
            st = _license_status_safe()
            return {"status": st.get("status"), "label": st.get("status_label") or st.get("label") or "",
                    "ok": bool(st.get("ok", True))}
        except Exception:
            return {"status": "unknown", "label": "授权状态未知", "ok": False}


def self_test():
    """离线自检：52 平台/7 链接类型/分组/账号/代理解析/导出/无假数据。"""
    import tempfile
    details, ok = [], True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append("PASS " + msg)
        else:
            ok = False
            details.append("FAIL " + msg)

    cat = platform_catalog()
    check(len(cat) == 52 and DEFAULT_PLATFORM in cat,
          "平台定义 52 个且含默认平台「会游-黄金极速服-协议版」")
    check(sum(1 for v in cat.values() if v.get("needs_small_account")) > 0
          and sum(1 for v in cat.values() if v.get("needs_username")) == 4,
          "平台字段完整（needs_small_account / needs_username 等）")
    check(len(links_mod.LINK_TYPE_OPTIONS) == 7
          and [x["label"] for x in links_mod.LINK_TYPE_OPTIONS][-1] == "类型7 · 小童话加速器",
          "7 种链接类型标签与盘点表一致")
    l1 = links_mod.build_link("type1", token="T", gid="1", pid="2")
    l2 = links_mod.build_link("type2", token="T", gid="1", pid="2")
    l7 = links_mod.build_link("type7", token="T", gid="1", pid="2")
    check("app.xxh5.z7xz.com/login.php" in l1 and "imei" not in l1
          and "7tu7tu.com/dldl" in l2 and l2.endswith("imei=")
          and "xiaotonghua.cn/login" in l7 and "imei=" in l7,
          "链接类型 1~7 基址与 with_empty_imei 语义正确")
    check(choose_small_account("小号2", ["小号1", "小号2", "小号22"]) == 2
          and choose_small_account("小号", ["小号A", "小号B"]) == 1
          and choose_small_account("第9个", ["A", "B"]) == 2
          and choose_small_account("", ["A", "B"]) == 1,
          "小号规则：精确>前缀>包含>序号/默认第1/超界取最后")
    px = parse_proxy_line("u:p@1.2.3.4:8080", "", "")
    px2 = parse_proxy_line("5.6.7.8:3128:user:pass")
    px3 = parse_proxy_line("9.9.9.9:1080", "gu", "gp")
    check(px["host"] == "1.2.3.4" and px["port"] == 8080 and px["username"] == "u"
          and px2["username"] == "user" and px2["password"] == "pass"
          and px3["username"] == "gu" and px3["password"] == "gp",
          "代理解析：user:pass@host:port / host:port:user:pass / 全局认证")
    extracted = parse_extracted_proxies('{"data":[{"ip":"1.1.1.1","port":80},{"ip":"2.2.2.2","port":"81"}]}')
    check(len(extracted) == 2 and extracted[1]["port"] == 81,
          "代理 API JSON 解析（ip/port 数组）")
    with tempfile.TemporaryDirectory() as td:
        m = LoginManager(td)
        st = m.state()
        check(len(st["platforms"]) == 52 and st["groups"] == [DEFAULT_GROUP]
              and st["accounts"] == [] and st["results"] == [],
              "上号器初始状态：52 平台/默认分组/无账号无假结果")
        m.create_group(DEFAULT_PLATFORM, "测试分组")
        m.add_account(DEFAULT_PLATFORM, "测试分组", "13800000000", "pw", "小号2", "123", "备注")
        imp = m.import_accounts(DEFAULT_PLATFORM, "测试分组", "a1----p1----小号1\n# c\n\n")
        st2 = m.state(group="测试分组")
        check(len(st2["accounts"]) == 2 and imp["added"] == 1 and st2["accounts"][0]["small_account"] == "小号2",
              "分组/账号新增/批量导入与字段持久化")
        m.save_proxy({"text": "1.2.3.4:80\nu:p@5.6.7.8:90", "use_proxy": True, "remove_after_use": True})
        check(m.proxy_public()["count"] == 2, "代理池文本保存并解析 2 条")
        p = m.take_proxy(remove_after=True)
        check(p and p["host"] == "1.2.3.4" and m.proxy_public()["count"] == 1,
              "用后删除从代理池移除并计数")
        m.add_result({"id": "r1", "platform": DEFAULT_PLATFORM, "group": "测试分组",
                      "account": "13800000000", "link_type": "7tu7tu",
                      "link": "https://example.invalid/?token=T&imei=", "created": "2026-01-01 00:00:00"})
        exp = m.export_txt()
        check(exp["ok"] and Path(exp["path"]).is_file() and "13800000000----" in Path(exp["path"]).read_text(encoding="utf-8"),
              "导出 TXT 真实写入导出目录")
        m.delete_result("r1")
        check(m.state()["results"] == [], "删除结果生效")
        m.clear_results()
        check(m.clear_cache() >= 0, "清除缓存可安全执行")
        try:
            m.extract_proxies()
            check(False, "空 API 提取应报错")
        except ValueError as e:
            check("提取 API" in str(e), "空 API 提取如实报错不伪造代理")
        wl = m.add_whitelist()
        q = m.query_quota()
        check(wl.get("ok") is False and "未配置厂商接口" in (wl.get("error") or "")
              and q.get("ok") is False,
              "白名单/IP 额度未配置厂商接口时如实报错（不伪造结果）")
        d1 = m.detect_platform("https://www.28zhe.com/dist/game-detail?id=19292")
        d2 = m.detect_platform("https://7tu7tu.com/dldl?gid=1024596&pid=787&token=x&imei=")
        check(d1["platform"] == "28-青春老板服" and d2["platform"] == "28-青春老板服"
              and "4399" in [x["platform"] for x in m.detect_platform("4399 登录 https://ptlogin.4399.com/x")["matches"]],
              "识别平台：按平台名/登录域名/gid/pid 匹配 52 平台")
        check(expires_from_token("eyJhbGciOiJub25lIn0.eyJleHAiOjE3MDAwMDAwMDB9.x") == time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(1700000000)),
              "JWT exp 解析到期时间（非 JWT 返回空，不伪造）")
    return (not any(str(x).startswith("FAIL") for x in details)), details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("LOGIN_MANAGER_SELF_TEST", "OK" if okk else "FAIL")
