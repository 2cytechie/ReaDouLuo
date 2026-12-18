"""本地 Web 控制台后端：静态页面 + JSON API + 后台执行 daily_run（复用现有执行器）。

安全约束：
- 默认只监听 127.0.0.1，不对外网开放；
- 不复制日常业务逻辑，只调用 daily_run.run_daily_multi；
- 安全策略固定为 allow_paid=False / allow_purchase_related=False / allow_consumable=False；
- 日志、错误和摘要统一脱敏（token/sign → <redacted>），不写原始链接。
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import mimetypes
import os
import re
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from ..links_io import parse_links, read_links

VERSION = "1.0"
MAX_BODY = 1024 * 1024
MAX_LOGS = 12000
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}


def app_root():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def static_dir():
    return Path(__file__).resolve().parent / "static"


def mask_link(url):
    """脱敏展示单条链接（保留 host/path 轮廓，隐藏 token 等参数值）。"""
    s = str(url or "").strip()
    s = re.sub(r"([?&](?:token|sign|access_token|auth|password|pwd)=)[^&#]*",
               r"\1***", s, flags=re.I)
    if len(s) > 110:
        s = s[:107] + "..."
    return s


def mask_secrets(text):
    """日志/错误脱敏：任何 token/sign 参数值替换为 <redacted>。"""
    s = str(text)
    s = re.sub(r"((?:token|access_token|sign|auth|password|pwd)=)[^&\s\"'<>]+",
               r"\1<redacted>", s, flags=re.I)
    return s


class _RunStopped(BaseException):
    pass


def steps_catalog():
    from ..daily.daily_run import DEFAULT_SEQUENCE, STEP_DEFS
    main_steps, optional = [], []
    for sid, d in STEP_DEFS.items():
        item = {
            "id": sid,
            "label": d.get("label", sid),
            "kind": d.get("kind", ""),
            "gated": bool(d.get("gated")),
            "verified": bool(d.get("verified", True)),
            "read_only": bool(d.get("read_only")),
            "in_default_sequence": bool(d.get("in_default_sequence", sid in DEFAULT_SEQUENCE)),
            "prerequisite": sid == "entry",
        }
        if sid in DEFAULT_SEQUENCE:
            main_steps.append(item)
        else:
            optional.append(item)
    order = {sid: i for i, sid in enumerate(DEFAULT_SEQUENCE)}
    main_steps.sort(key=lambda x: order.get(x["id"], 999))
    return main_steps, optional


def links_info(links_path):
    exists = links_path.exists()
    content = ""
    err = ""
    if exists:
        try:
            content = links_path.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError as e:
            err = f"{type(e).__name__}: {e}"
    urls = parse_links(content)
    accounts = [
        {"index": i + 1, "label": f"account_{i + 1:02d}", "masked": mask_link(u)}
        for i, u in enumerate(urls)
    ]
    return {
        "path": str(links_path),
        "name": links_path.name,
        "exists": exists,
        "content": content,
        "accounts": accounts,
        "accounts_total": len(accounts),
        "error": err,
    }


class Job:
    def __init__(self, jid, mode, order, meta_by_id, out_dir, headless, channel, links_path,
                 account_switch=True):
        self.id = jid
        self.mode = mode
        self.order = list(order)
        self.headless = bool(headless)
        self.channel = channel or None
        self.account_switch = bool(account_switch)
        self.links_path = Path(links_path)
        self.out_dir = Path(out_dir)
        self.status = "queued"
        self.created_at = time.time()
        self.started_ts = self.created_at
        self.finished_ts = None
        self.logs = []
        self.next_seq = 1
        self.lock = threading.RLock()
        self.steps = [
            {"id": sid, "label": meta_by_id.get(sid, {}).get("label", sid),
             "status": "pending", "ok": None, "reason": "", "elapsed_s": None, "account": ""}
            for sid in self.order
        ]
        self.summary = None
        self.error = ""
        self.stop_requested = False
        self.current_account = ""
        self._loop = None
        self._task = None
        self._thread = None

    # ── 日志与状态解析 ──
    def log_line(self, text):
        text = mask_secrets(str(text))
        with self.lock:
            for ln in (text.splitlines() or [""]):
                self.logs.append({
                    "seq": self.next_seq,
                    "t": round(time.time() - self.started_ts, 2),
                    "line": ln,
                })
                self.next_seq += 1
                self._parse_line(ln)
            if len(self.logs) > MAX_LOGS:
                del self.logs[: len(self.logs) - MAX_LOGS]

    def _log_cb(self, *args):
        if self.stop_requested:
            raise _RunStopped()
        self.log_line(" ".join(str(x) for x in args))

    def _step(self, sid):
        for st in self.steps:
            if st["id"] == sid:
                return st
        return None

    def _parse_line(self, ln):
        m = re.match(r"^\[account (\d+)/(\d+)\] (.*)$", ln)
        rest = ln
        if m:
            self.current_account = f"account_{int(m.group(1)):02d}"
            rest = m.group(3)
        m = re.match(r"^\[dry-run\] 步骤 ([^:]+): .* -> (\S+)\s*$", rest)
        if m:
            st = self._step(m.group(1).strip())
            if st:
                st["status"] = m.group(2)
                st["ok"] = True
                st["elapsed_s"] = 0.0
                st["account"] = self.current_account
                if not st["reason"]:
                    st["reason"] = "dry-run 计划步骤"
            return
        m = re.match(r"^\[gated\] 步骤 (\S+) 跳过[:：]?\s*(.*)$", rest)
        if m:
            st = self._step(m.group(1).strip())
            if st:
                st["status"] = "gated"
                st["ok"] = True
                st["reason"] = m.group(2).strip() or "未实机验证，默认 gated"
                st["account"] = self.current_account
            return
        m = re.match(r"^\[fail\] 步骤 ([^:]+):\s*(.*)$", rest)
        if m:
            st = self._step(m.group(1).strip())
            if st:
                st["status"] = "failed"
                st["ok"] = False
                st["reason"] = m.group(2).strip()
                st["account"] = self.current_account
            return
        m = re.match(r"^\[step\] ([^:]+): ok=(True|False) status=(\S+)\s*(.*?)\s*\((\d+(?:\.\d+)?)s\)\s*$", rest)
        if m:
            st = self._step(m.group(1).strip())
            if st:
                st["ok"] = (m.group(2) == "True")
                st["status"] = m.group(3)
                st["reason"] = m.group(4).strip()
                st["elapsed_s"] = float(m.group(5))
                st["account"] = self.current_account

    # ── 执行 ──
    def start(self):
        self._thread = threading.Thread(target=self._run, name=f"replica-gui-job-{self.id}", daemon=True)
        self._thread.start()

    def stop(self):
        with self.lock:
            if self.status not in ("queued", "running"):
                return False
            self.stop_requested = True
            self.log_line("[gui] 收到停止请求，正在取消任务并关闭浏览器上下文...")
            loop, task = self._loop, self._task
        if loop is not None and task is not None:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except Exception:
                pass
        return True

    def _run(self):
        from ..daily.daily_run import run_daily_multi
        from ..daily.framework import SafetyPolicy

        stopped = False
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            (self.out_dir / "request.json").write_text(json.dumps({
                "mode": self.mode,
                "order": self.order,
                "headless": self.headless,
                "channel": self.channel,
                "account_switch": self.account_switch,
                "links_file": self.links_path.name,
                "policy": {"allow_paid": False, "allow_purchase_related": False,
                           "allow_consumable": False},
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }, ensure_ascii=False, indent=1), encoding="utf-8")

            links = read_links(self.links_path) if self.links_path.exists() else []
            if self.mode == "dry_run" and not links:
                links = ["https://dry-run.invalid/?token=preview"]
            if self.stop_requested:
                raise _RunStopped()
            if not links:
                raise RuntimeError("链接.txt 为空或不存在，无法运行")

            policy = SafetyPolicy(allow_purchase_related=False, allow_consumable=False, allow_paid=False)
            self.status = "running"
            self.log_line(
                f"[gui] 任务启动 mode={self.mode} steps={len(self.order)} "
                f"accounts={len(links)} headless={self.headless} "
                f"channel={self.channel or 'chromium'} account_switch={self.account_switch}"
            )
            loop = asyncio.new_event_loop()
            self._loop = loop

            async def _main():
                self._task = asyncio.current_task()
                return await run_daily_multi(
                    links,
                    out_dir=str(self.out_dir),
                    headless=self.headless,
                    dry_run=(self.mode == "dry_run"),
                    order=self.order,
                    policy=policy,
                    unlock_gated=False,
                    log=self._log_cb,
                    account_delay_s=1.0,
                    channel=self.channel,
                    account_switch=self.account_switch,
                )

            try:
                result = loop.run_until_complete(_main())
            except asyncio.CancelledError:
                stopped = True
                result = None
            finally:
                self._task = None
                self._loop = None
                try:
                    loop.close()
                except Exception:
                    pass
            if stopped:
                self.status = "stopped"
                self.log_line("[gui] 任务已停止（CancelledError；上下文/浏览器已在 finally 关闭）")
                self._load_summary()
            elif result is not None:
                self._apply_result(result)
                self.status = "done"
        except _RunStopped:
            self.status = "stopped"
            self.log_line("[gui] 任务已停止")
            self._load_summary()
        except Exception as e:
            self.error = mask_secrets(f"{type(e).__name__}: {e}")
            self.status = "failed"
            self.log_line("[gui] 任务异常: " + self.error)
        finally:
            self.finished_ts = time.time()
            if self.summary is None:
                self._load_summary()
            if self.summary is None:
                self.summary = self._summary_from_steps()

    def _apply_result(self, result):
        if not isinstance(result, dict):
            result = {}
        self.summary = self._compact(result)
        steps = result.get("steps")
        if isinstance(steps, list) and steps:
            by = {s.get("id"): s for s in steps if isinstance(s, dict)}
            with self.lock:
                for st in self.steps:
                    r = by.get(st["id"])
                    if r:
                        st["ok"] = bool(r.get("ok"))
                        st["status"] = r.get("status") or ("success" if st["ok"] else "failed")
                        st["reason"] = r.get("reason", "")
                        st["elapsed_s"] = r.get("elapsed_s")
                        if self.current_account:
                            st["account"] = self.current_account
        else:
            self._merge_account_steps()

    def _merge_account_steps(self):
        if not self.out_dir.is_dir():
            return
        for adir in sorted(self.out_dir.glob("account_*")):
            fp = adir / "summary.json"
            if not fp.is_file():
                continue
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            by = {s.get("id"): s for s in (data.get("steps") or []) if isinstance(s, dict)}
            with self.lock:
                for st in self.steps:
                    r = by.get(st["id"])
                    if r:
                        st["ok"] = bool(r.get("ok"))
                        st["status"] = r.get("status") or ("success" if st["ok"] else "failed")
                        st["reason"] = r.get("reason", "")
                        st["elapsed_s"] = r.get("elapsed_s")
                        st["account"] = adir.name

    def _load_summary(self):
        fp = self.out_dir / "summary.json"
        if not fp.is_file():
            return
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.summary = self._compact(data)
        if not (data.get("steps")):
            self._merge_account_steps()

    def _summary_from_steps(self):
        with self.lock:
            steps = copy.deepcopy(self.steps)
        counts, already = {}, []
        for st in steps:
            status = st.get("status") or "unknown"
            counts[status] = counts.get(status, 0) + 1
            if status in ("already_done", "already_clean"):
                already.append(st["id"])
        failed = [st["id"] for st in steps if st.get("ok") is False and st.get("status") not in ("gated", "planned")]
        pending = [st for st in steps if st.get("status") in ("pending", None)]
        return {
            "ok": len(failed) == 0 and not pending and all(st.get("ok") is True for st in steps),
            "partial": True,
            "dry_run": self.mode == "dry_run",
            "steps_total": len(steps),
            "steps_ok": sum(1 for st in steps if st.get("ok") is True),
            "steps_failed": len(failed),
            "failed_ids": failed,
            "steps_already_done": len(already),
            "already_done_ids": already,
            "status_counts": counts,
            "elapsed_s": round((self.finished_ts or time.time()) - self.started_ts, 2),
        }

    @staticmethod
    def _compact(data):
        keys = (
            "ok", "dry_run", "maintenance", "multi_account", "steps_total", "steps_ok",
            "steps_failed", "failed_ids", "steps_already_done", "already_done_ids",
            "status_counts", "elapsed_s", "accounts_total", "accounts_ok", "accounts_failed",
            "failed_accounts", "accounts", "selected", "reason", "partial",
        )
        out = {}
        for k in keys:
            if k in data:
                out[k] = data[k]
        return out

    # ── 视图 ──
    def list_screenshots(self):
        if not self.out_dir.is_dir():
            return []
        items = []
        try:
            for p in self.out_dir.rglob("*"):
                if not p.is_file() or p.suffix.lower() not in IMAGE_SUFFIXES:
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                rel = p.relative_to(self.out_dir).as_posix()
                parts = rel.split("/")
                if len(parts) >= 3 and parts[0].startswith("account_"):
                    account, step = parts[0], parts[1]
                elif len(parts) >= 2:
                    account, step = "", parts[0]
                else:
                    account, step = "", ""
                items.append({
                    "path": rel,
                    "name": p.name,
                    "step": step,
                    "account": account,
                    "mtime": st.st_mtime,
                    "size": st.st_size,
                })
        except OSError:
            return []
        items.sort(key=lambda x: (x["mtime"], x["path"]))
        items = items[-400:]
        for it in items:
            it["mtime"] = round(it["mtime"], 2)
            it["url"] = f"/api/job/{self.id}/shot?path={quote(it['path'])}"
        return items

    def snapshot(self, since=0):
        with self.lock:
            logs = [x for x in self.logs if x["seq"] > since]
            next_seq = self.next_seq
            steps = copy.deepcopy(self.steps)
            summary = copy.deepcopy(self.summary)
            status = self.status
            error = self.error
            stop_requested = self.stop_requested
            current_account = self.current_account
        return {
            "id": self.id,
            "mode": self.mode,
            "status": status,
            "running": status in ("queued", "running"),
            "stop_requested": stop_requested,
            "order": self.order,
            "headless": self.headless,
            "channel": self.channel or "",
            "account_switch": self.account_switch,
            "started_at": self.created_at,
            "elapsed_s": round((self.finished_ts or time.time()) - self.started_ts, 2),
            "current_account": current_account,
            "out_dir": str(self.out_dir),
            "out_dir_rel": self._rel_out(),
            "logs": logs,
            "next_seq": next_seq,
            "steps": steps,
            "summary": summary,
            "error": error,
            "screenshots": self.list_screenshots(),
        }

    def _rel_out(self):
        try:
            return self.out_dir.resolve().relative_to(app_root().resolve()).as_posix()
        except Exception:
            return str(self.out_dir)


class JobManager:
    def __init__(self, root, links_path):
        self.root = Path(root)
        self.links_path = Path(links_path)
        self.jobs = {}
        self.order = []
        self.lock = threading.Lock()
        self.counter = 0

    def active_job(self):
        with self.lock:
            for jid in reversed(self.order):
                if self.jobs[jid].status in ("queued", "running"):
                    return self.jobs[jid]
        return None

    def get(self, jid):
        with self.lock:
            return self.jobs.get(jid)

    def latest(self):
        with self.lock:
            if not self.order:
                return None
            return self.jobs[self.order[-1]]

    def create(self, mode, order, headless, channel, account_switch=True):
        from ..daily.daily_run import select_steps

        selected = select_steps(order=order)
        catalog, _ = steps_catalog()
        meta = {x["id"]: x for x in catalog}
        with self.lock:
            active = None
            for jid in reversed(self.order):
                if self.jobs[jid].status in ("queued", "running"):
                    active = self.jobs[jid]
                    break
            if active is not None:
                raise RuntimeError(f"已有运行中的任务：{active.id}")
            self.counter += 1
            ts = time.strftime("%Y%m%d_%H%M%S")
            prefix = "gui_dry" if mode == "dry_run" else "gui_run"
            base = self.root / "open_verify" / f"{prefix}_{ts}"
            out_dir = base
            n = 2
            while out_dir.exists():
                out_dir = Path(f"{base}_{n}")
                n += 1
            jid = f"{prefix}_{ts}_{self.counter:02d}"
            job = Job(jid, mode, selected, meta, out_dir, headless, channel, self.links_path,
                      account_switch=account_switch)
            self.jobs[jid] = job
            self.order.append(jid)
            if len(self.order) > 30:
                old = self.order.pop(0)
                self.jobs.pop(old, None)
        job.start()
        return job


# ────────────────────────── HTTP 服务 ──────────────────────────

class GuiHandler(BaseHTTPRequestHandler):
    server_version = f"ReaDouLuoGUI/{VERSION}"

    def log_message(self, fmt, *args):
        # 不记录请求行/查询串，避免任何链接或 token 进入日志
        return

    @property
    def manager(self):
        return self.server.manager

    def _send_bytes(self, code, data, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(code, data, "application/json; charset=utf-8")

    def _read_json(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        if n > MAX_BODY:
            raise ValueError("请求体过大")
        raw = self.rfile.read(n)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as e:
            raise ValueError(f"JSON 解析失败: {e}")
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def do_GET(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        if path in ("/", "/index.html"):
            fp = static_dir() / "index.html"
            if not fp.is_file():
                self._json(500, {"ok": False, "error": "缺少 static/index.html"})
                return
            self._send_bytes(200, fp.read_bytes(), "text/html; charset=utf-8")
            return
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            if "/" in name or "\\" in name or name.startswith("."):
                self._json(404, {"ok": False, "error": "not found"})
                return
            fp = static_dir() / name
            if not fp.is_file():
                self._json(404, {"ok": False, "error": "not found"})
                return
            ctype = mimetypes.guess_type(str(fp))[0] or "application/octet-stream"
            if fp.suffix == ".js":
                ctype = "application/javascript; charset=utf-8"
            elif fp.suffix == ".css":
                ctype = "text/css; charset=utf-8"
            elif fp.suffix == ".html":
                ctype = "text/html; charset=utf-8"
            self._send_bytes(200, fp.read_bytes(), ctype)
            return
        if path == "/api/bootstrap":
            catalog, optional = steps_catalog()
            from ..daily.daily_run import DEFAULT_SEQUENCE
            latest = self.manager.latest()
            self._json(200, {
                "ok": True,
                "version": VERSION,
                "links": links_info(self.manager.links_path),
                "steps": catalog,
                "optional_steps": optional,
                "default_order": list(DEFAULT_SEQUENCE),
                "safety": {
                    "locked": [
                        {"key": "allow_paid", "label": "钻石 / 付费 / 购买 / 复活", "enabled": False},
                        {"key": "allow_purchase_related", "label": "购买相关礼包领取", "enabled": False},
                        {"key": "allow_consumable", "label": "消耗活跃值/次数类动作", "enabled": False},
                    ],
                    "note": "界面不提供开启入口；日志中的 token/sign 统一脱敏；仅监听本机。",
                },
                "channel_options": [
                    {"value": "", "label": "内置 Chromium（Playwright）"},
                    {"value": "chrome", "label": "系统 Chrome（channel=chrome）"},
                ],
                "latest_job_id": latest.id if latest else None,
                "root": str(self.manager.root),
                "frozen": bool(getattr(sys, "frozen", False)),
            })
            return
        if path == "/api/links":
            self._json(200, {"ok": True, "links": links_info(self.manager.links_path)})
            return
        if path == "/api/jobs":
            items = []
            with self.manager.lock:
                for jid in reversed(self.manager.order):
                    j = self.manager.jobs[jid]
                    items.append({"id": j.id, "mode": j.mode, "status": j.status,
                                  "out_dir_rel": j._rel_out(),
                                  "elapsed_s": round((j.finished_ts or time.time()) - j.started_ts, 2)})
            self._json(200, {"ok": True, "jobs": items})
            return
        if path == "/api/job/latest":
            j = self.manager.latest()
            self._json(200, {"ok": True, "id": j.id if j else None})
            return
        if path.startswith("/api/job/"):
            parts = path[len("/api/job/"):].split("/")
            jid = parts[0]
            job = self.manager.get(jid)
            if job is None:
                self._json(404, {"ok": False, "error": "任务不存在"})
                return
            if len(parts) == 1:
                try:
                    since = int((qs.get("since") or ["0"])[0])
                except ValueError:
                    since = 0
                self._json(200, {"ok": True, "job": job.snapshot(since=since)})
                return
            if len(parts) == 2 and parts[1] == "shot":
                rel = (qs.get("path") or [""])[0]
                self._serve_shot(job, rel)
                return
        if path == "/favicon.ico":
            self._send_bytes(204, b"", "image/x-icon")
            return
        self._json(404, {"ok": False, "error": "not found"})

    def _serve_shot(self, job, rel):
        try:
            target = (job.out_dir / rel).resolve()
            root = job.out_dir.resolve()
            target.relative_to(root)
        except Exception:
            self._json(400, {"ok": False, "error": "非法路径"})
            return
        if not target.is_file() or target.suffix.lower() not in IMAGE_SUFFIXES:
            self._json(404, {"ok": False, "error": "截图不存在"})
            return
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        try:
            self._send_bytes(200, target.read_bytes(), ctype)
        except OSError:
            self._json(404, {"ok": False, "error": "截图读取失败"})

    def do_POST(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        try:
            body = self._read_json()
        except ValueError as e:
            self._json(400, {"ok": False, "error": str(e)})
            return
        if path == "/api/links":
            content = body.get("content")
            if not isinstance(content, str):
                self._json(400, {"ok": False, "error": "content 必须是字符串"})
                return
            if len(content) > 262144:
                self._json(400, {"ok": False, "error": "内容过大（>256KB）"})
                return
            content = content.replace("\r\n", "\n").replace("\r", "\n")
            if content.strip() and not content.endswith("\n"):
                content += "\n"
            fp = self.manager.links_path
            try:
                fp.parent.mkdir(parents=True, exist_ok=True)
                with open(fp, "w", encoding="utf-8", newline="\n") as f:
                    f.write(content)
            except OSError as e:
                self._json(500, {"ok": False, "error": f"保存失败: {type(e).__name__}: {e}"})
                return
            self._json(200, {"ok": True, "saved": True, "links": links_info(fp)})
            return
        if path == "/api/run":
            for k in ("allow_paid", "allow_purchase_related", "allow_consumable", "unlock_gated"):
                if body.get(k):
                    self._json(400, {"ok": False, "error": "界面不支持开启付费/钻石/复活/消耗类开关"})
                    return
            mode = body.get("mode")
            if mode not in ("dry_run", "real"):
                self._json(400, {"ok": False, "error": "mode 必须是 dry_run 或 real"})
                return
            order = body.get("order")
            if order is None:
                from ..daily.daily_run import DEFAULT_SEQUENCE
                order = list(DEFAULT_SEQUENCE)
            if not isinstance(order, list) or not [x for x in order if str(x).strip()]:
                self._json(400, {"ok": False, "error": "至少勾选 1 个步骤"})
                return
            order = [str(x).strip() for x in order if str(x).strip()]
            try:
                from ..daily.daily_run import StepSelectionError, select_steps
                select_steps(order=order)
            except StepSelectionError as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            except Exception as e:
                self._json(400, {"ok": False, "error": mask_secrets(e)})
                return
            channel = body.get("channel") or None
            if channel in ("", "chromium", "bundled"):
                channel = None
            if channel not in (None, "chrome"):
                self._json(400, {"ok": False, "error": "channel 仅支持 chromium 或 chrome"})
                return
            headless = bool(body.get("headless", True))
            account_switch = bool(body.get("account_switch", True))
            links = read_links(self.manager.links_path) if self.manager.links_path.exists() else []
            if mode == "real" and not links:
                self._json(400, {"ok": False, "error": "链接.txt 为空或不存在，请先填入账号链接并保存"})
                return
            try:
                job = self.manager.create(mode, order, headless, channel, account_switch=account_switch)
            except RuntimeError as e:
                self._json(409, {"ok": False, "error": str(e)})
                return
            except Exception as e:
                self._json(500, {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")})
                return
            self._json(201, {"ok": True, "job_id": job.id, "job": job.snapshot(since=0)})
            return
        if path.startswith("/api/job/") and path.endswith("/stop"):
            jid = path[len("/api/job/"):-len("/stop")].strip("/")
            job = self.manager.get(jid)
            if job is None:
                self._json(404, {"ok": False, "error": "任务不存在"})
                return
            stopped = job.stop()
            self._json(200, {"ok": True, "stop_requested": stopped, "status": job.status})
            return
        self._json(404, {"ok": False, "error": "not found"})


def create_server(host="127.0.0.1", port=8760, root=None, links_path=None):
    root = Path(root).resolve() if root else app_root()
    links_path = Path(links_path).resolve() if links_path else (root / "链接.txt")
    manager = JobManager(root, links_path)
    srv = ThreadingHTTPServer((host, int(port)), GuiHandler)
    srv.daemon_threads = True
    srv.manager = manager
    srv.root = root
    return srv


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m replica.gui", description="ReaDouLuo 本地 Web 控制台")
    ap.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，仅本机）")
    ap.add_argument("--port", type=int, default=8760, help="监听端口（默认 8760）")
    ap.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    ap.add_argument("--links", default=None, help="链接文件路径（默认 应用根目录/链接.txt）")
    ap.add_argument("--root", default=None, help="工作目录（默认应用根目录）")
    args = ap.parse_args(argv)
    srv = create_server(args.host, args.port, args.root, args.links)
    host, port = srv.server_address[0], srv.server_address[1]
    url = f"http://{host if host not in ('0.0.0.0', '::') else '127.0.0.1'}:{port}/"

    def _say(msg):
        try:
            if sys.stdout is not None:
                print(msg, flush=True)
        except Exception:
            pass

    _say(f"[replica.gui] 本地控制台已启动: {url}")
    _say(f"[replica.gui] 链接文件: {srv.manager.links_path}")
    if not args.no_browser and not os.environ.get("REPLICA_GUI_NO_BROWSER"):
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
