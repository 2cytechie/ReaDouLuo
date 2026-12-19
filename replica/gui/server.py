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
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from .. import pure_view as pure_view
from .. import report as report_mod
from .. import scheduler as sched_mod
from .. import window_layout as window_layout
from ..account_store import AccountStore, AccountStoreError, DEFAULT_GROUP, link_fingerprint
from ..links_io import parse_links, read_links
from ..status_text import (JOB_STATUS_TEXT, MODE_TEXT, STATUS_TEXT, job_status_label,
                           mode_label, status_counts_text, status_from_label, status_label)
from . import app_shell
from . import desktop

VERSION = "2.10.0"
MAX_BODY = 1024 * 1024
MAX_LOGS = 12000
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
_LICENSE_LOCK = threading.Lock()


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
    """日志/错误脱敏：query 及 JSON/键值形式的 token/sign 等敏感值替换为 <redacted>。"""
    s = str(text)
    s = re.sub(r'((?:"?(?:token|access_token|refresh_token|sign|auth|password|pwd)"?\s*[:=]\s*"?))'
               r'([^&\s"\'<>},]+)', r"\1<redacted>", s, flags=re.I)
    return s


def probe_existing_console(host, port, timeout=1.0):
    """探测 host:port 是否已有 ReaDouLuo 控制台在运行（用于复用已有窗口）。"""
    if not port:
        return False
    h = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    url = f"http://{h}:{int(port)}/api/bootstrap"
    try:
        # 本机探测绕过系统 HTTP(S)_PROXY，避免代理配置导致误判已有控制台不存在
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", errors="ignore"))
        return bool(isinstance(data, dict) and data.get("ok")
                    and "steps" in data and "safety" in data)
    except Exception:
        return False


def maybe_open_console_browser(url, manager=None, no_browser=False, opener=None, max_age=10.0,
                               root=None, channel=None, log=None, shell_mode=None,
                               webview_mod=None, app_launcher=None, browser_launcher=None):
    """按需打开控制台桌面窗口：原生桌面窗口（pywebview）→ 独立 app 窗口 → 明确失败提示。

    返回：disabled（--no-browser / 环境变量）、existing_window（已有窗口心跳）、opened、failed。
    默认路径不再回退系统浏览器；opener 仅保留给旧调用/测试注入。
    """
    if no_browser or os.environ.get("REPLICA_GUI_NO_BROWSER"):
        return "disabled"
    if manager is not None and manager.has_recent_client(max_age=max_age, use_file=False):
        return "existing_window"
    if opener is not None:
        try:
            ok = opener(url, new=0, autoraise=True)
        except Exception:
            return "failed"
        return "opened" if ok else "failed"
    res = desktop.launch_console_shell(
        url, root or app_root(), version=VERSION, channel=channel, log=log,
        shell_mode=shell_mode, webview_mod=webview_mod, app_launcher=app_launcher,
        browser_launcher=browser_launcher)
    return "opened" if res.get("ok") else "failed"


class _RunStopped(BaseException):
    pass


class AccountLockError(RuntimeError):
    """同一账号/链接被并发运行或仍有打开窗口时拒绝启动（防顶号）。"""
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
            "optional": bool(sid not in DEFAULT_SEQUENCE),
            "paid": bool(d.get("paid")),
            "spend_key": d.get("spend_key") or "",
            "note": d.get("note") or "",
            "requires_budget": bool(d.get("paid")),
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
                 account_switch=True, step_interval_s=0.0, entry_retries=2,
                 entry_retry_delay_s=5.0, source="manual", on_finish=None,
                 keep_browser_open=None, confirm_spend=False, layout_cfg=None):
        self.id = jid
        self.mode = mode
        self.order = list(order)
        self.headless = bool(headless)
        self.channel = channel or None
        self.account_switch = bool(account_switch)
        self.layout_cfg = window_layout.normalize_layout(
            layout_cfg if layout_cfg is not None else window_layout.load_layout())
        self.screen = window_layout.detect_work_area(self.layout_cfg)
        self.window_plan = []
        self.window_actual = None
        self.step_interval_s = float(step_interval_s or 0.0)
        self.entry_retries = int(entry_retries)
        self.entry_retry_delay_s = float(entry_retry_delay_s)
        self.source = source or "manual"
        self.on_finish = on_finish
        self.links_path = Path(links_path)
        self.out_dir = Path(out_dir)
        self.status = "queued"
        self.created_at = time.time()
        self.started_ts = self.created_at
        self.finished_ts = None
        self.confirm_spend = bool(confirm_spend)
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
        self.pause_requested = threading.Event()
        self._browser_close_event = threading.Event()
        self.browser_handle = None
        self.browser_open = False
        self.keep_browser_open = (bool(mode == "real" and not self.headless)
                                  if keep_browser_open is None else bool(keep_browser_open))
        self.current_account = ""
        self.current_step = ""
        self.current_step_label = ""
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

    def _set_current(self, sid, label=""):
        sid = str(sid or "").strip()
        if not sid:
            return None
        st = self._step(sid)
        self.current_step = sid
        self.current_step_label = label or (st.get("label") if st else "") or sid
        return st

    def _parse_line(self, ln):
        m = re.match(r"^\[account (\d+)/(\d+)\] (.*)$", ln)
        rest = ln
        if m:
            self.current_account = f"account_{int(m.group(1)):02d}"
            rest = m.group(3)
        m = re.match(r"^\[run\] 步骤 ([^:]+):\s*(.*?)\s*开始(?:（[^）]*）)?\s*$", rest)
        if m:
            sid = m.group(1).strip()
            st = self._set_current(sid, m.group(2).strip())
            if st and st.get("status") in ("pending", None, "running"):
                st["status"] = "running"
                st["status_text"] = status_label("running")
                if not st.get("reason"):
                    st["reason"] = "正在执行..."
                st["account"] = self.current_account
            return
        m = re.match(r"^\[dry-run\] 步骤 ([^:]+): .* -> ([A-Za-z0-9_]+)(?:（.*）)?\s*$", rest)
        if m:
            sid = m.group(1).strip()
            st = self._set_current(sid)
            if st:
                st["status"] = m.group(2)
                st["status_text"] = status_label(st["status"])
                st["ok"] = True
                st["elapsed_s"] = 0.0
                st["account"] = self.current_account
                if not st["reason"]:
                    st["reason"] = "试运行预览计划步骤"
            return
        m = re.match(r"^\[gated\] 步骤 (\S+) 跳过[:：]?\s*(.*)$", rest)
        if m:
            st = self._set_current(m.group(1).strip())
            if st:
                st["status"] = "gated"
                st["status_text"] = status_label("gated")
                st["ok"] = True
                st["reason"] = m.group(2).strip() or "未实机验证，默认不执行"
                st["account"] = self.current_account
            return
        m = re.match(r"^\[fail\] 步骤 ([^:]+):\s*(.*)$", rest)
        if m:
            st = self._set_current(m.group(1).strip())
            if st:
                st["status"] = "failed"
                st["status_text"] = status_label("failed")
                st["ok"] = False
                st["reason"] = m.group(2).strip()
                st["account"] = self.current_account
            return
        m = re.match(r"^\[step\] ([^:]+): ok=(True|False)\s*(.*?)\s*状态=([^\(]+?)\s*\((\d+(?:\.\d+)?)s\)\s*$", rest)
        if m:
            st = self._set_current(m.group(1).strip())
            if st:
                st["ok"] = (m.group(2) == "True")
                label = m.group(4).strip()
                st["status"] = status_from_label(label) or "unknown"
                st["status_text"] = label
                st["reason"] = m.group(3).strip()
                st["elapsed_s"] = float(m.group(5))
                st["account"] = self.current_account

    # ── 执行 ──
    def start(self):
        self._thread = threading.Thread(target=self._run, name=f"replica-gui-job-{self.id}", daemon=True)
        self._thread.start()

    def stop(self):
        with self.lock:
            if self.status not in ("queued", "running", "paused"):
                return False
            self.stop_requested = True
            self.pause_requested.clear()
            self.log_line("[gui] 收到停止请求，正在取消任务并关闭浏览器上下文...")
            loop, task = self._loop, self._task
        if loop is not None and task is not None:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except Exception:
                pass
        return True

    def pause(self):
        with self.lock:
            if self.status not in ("queued", "running", "paused") or self.stop_requested:
                return False
            if self.pause_requested.is_set():
                return True
            self.pause_requested.set()
            self.log_line("[gui] 收到暂停请求：当前步骤完成后在步骤边界进入接管等待（可直接操作游戏窗口）")
        return True

    def resume(self):
        with self.lock:
            if not self.pause_requested.is_set() and self.status != "paused":
                return False
            self.pause_requested.clear()
            self.log_line("[gui] 收到继续请求：从下一步重新读取界面状态后继续")
        return True

    def close_browser(self):
        with self.lock:
            if not self.browser_open:
                return False
            self._browser_close_event.set()
            self.log_line("[gui] 收到关闭游戏窗口请求")
        return True

    async def _pause_gate(self):
        """步骤边界暂停闸门：等待人工接管，继续后由下一步重新读取界面状态。"""
        if self._browser_close_event.is_set():
            self.log_line("[gui] 步骤边界收到关闭游戏窗口请求：停止后续步骤并关闭窗口")
            raise _RunStopped()
        if not self.pause_requested.is_set():
            return
        with self.lock:
            if self.stop_requested:
                return
            self.status = "paused"
        self.log_line("[pause] 已暂停（接管中）：自动化在步骤边界等待，可直接在游戏窗口手动操作；点「继续」后从下一步重读状态继续")
        while self.pause_requested.is_set() and not self.stop_requested:
            await asyncio.sleep(0.15)
        if self.stop_requested:
            raise _RunStopped()
        with self.lock:
            if self.status == "paused":
                self.status = "running"
        self.log_line("[pause] 已继续：重新读取界面状态后执行下一步")
        await asyncio.sleep(0.35)

    def _on_browser_handle(self, handle):
        with self.lock:
            self.browser_handle = handle
            self.browser_open = True
            m = (handle or {}).get("metrics") or {}
            if m.get("inner_w") and m.get("inner_h"):
                self.window_actual = {"x": int(m.get("x") or 0), "y": int(m.get("y") or 0),
                                      "inner_w": int(m.get("inner_w") or 0),
                                      "inner_h": int(m.get("inner_h") or 0),
                                      "outer_w": int(m.get("outer_w") or 0),
                                      "outer_h": int(m.get("outer_h") or 0),
                                      "dpr": float(m.get("dpr") or 1)}
        self.log_line(f"[gui] 游戏窗口保持打开（headless={self.headless}）：可点「暂停/继续/关闭游戏窗口」，也可直接在游戏窗口手动操作")

    async def _close_browser_handle(self):
        h = self.browser_handle
        with self.lock:
            self.browser_open = False
        if h:
            if h.get("app_mode"):
                try:
                    await window_layout.close_browser_handle(h, log=self.log_line)
                except Exception:
                    pass
            else:
                for key in ("context", "browser", "pw"):
                    obj = h.get(key)
                    if obj is None:
                        continue
                    try:
                        if key == "pw":
                            await obj.stop()
                        else:
                            await obj.close()
                    except Exception:
                        pass
        with self.lock:
            self.browser_handle = None

    async def _wait_browser_close(self):
        while self.browser_open and not self._browser_close_event.is_set():
            h = self.browser_handle
            if h is not None:
                if h.get("app_mode"):
                    if not window_layout.handle_alive(h):
                        break
                else:
                    b = h.get("browser")
                    if b is not None:
                        try:
                            if hasattr(b, "is_connected") and not b.is_connected():
                                break
                        except Exception:
                            break
            await asyncio.sleep(0.2)

    def quick_hide_floating(self, timeout=15.0):
        if self.headless:
            return {"ok": True, "applied": 0, "total_open": 0, "message": "无头模式不涉及网页外壳"}
        loop = self._loop
        if loop is None or loop.is_closed():
            return {"ok": True, "applied": 0, "total_open": 0,
                    "message": "当前没有已打开的游戏窗口（快捷隐藏悬浮条将在下次运行时随纯净模式生效）"}
        try:
            fut = asyncio.run_coroutine_threadsafe(self._quick_hide_floating_async(), loop)
            return fut.result(timeout=timeout)
        except Exception as e:
            return {"ok": True, "applied": 0, "total_open": 0,
                    "error": mask_secrets(f"{type(e).__name__}: {e}")}

    async def _quick_hide_floating_async(self):
        h = self.browser_handle
        page = (h or {}).get("page")
        if not h or not page or not self.browser_open:
            return {"ok": True, "applied": 0, "total_open": 0, "message": "当前没有已打开的游戏窗口"}
        st = await pure_view.quick_hide_page(page)
        ok = isinstance(st, dict) and bool(st.get("quickHide"))
        self.log_line("[view] 收到快捷隐藏悬浮条请求：已即时隐藏悬浮条/工具栏/广告等非游戏元素"
                      if ok else "[view] 快捷隐藏悬浮条未生效（窗口可能已关闭）")
        return {"ok": True, "applied": 1 if ok else 0, "total_open": 1,
                "message": "已即时隐藏 1 个窗口的悬浮条/工具栏" if ok else "快捷隐藏未生效"}

    def apply_window_layout(self, retile=False, cfg=None, timeout=20.0):
        if self.headless:
            return {"ok": False, "applied": 0, "error": "无头模式不涉及窗口布局"}
        loop = self._loop
        if loop is None or loop.is_closed():
            return {"ok": False, "applied": 0, "error": "当前没有可操作的运行事件循环（窗口可能已关闭）"}
        try:
            fut = asyncio.run_coroutine_threadsafe(self._apply_window_layout_async(retile, cfg), loop)
            return fut.result(timeout=timeout)
        except Exception as e:
            return {"ok": False, "applied": 0, "error": mask_secrets(f"{type(e).__name__}: {e}")}

    async def _apply_window_layout_async(self, retile=False, cfg=None):
        cfg = window_layout.normalize_layout(cfg if cfg is not None else self.layout_cfg)
        h = self.browser_handle
        if not h or not h.get("page") or not self.browser_open:
            self.layout_cfg = cfg
            return {"ok": True, "applied": 0, "total_open": 0,
                    "message": "当前没有打开的游戏窗口；布局设置已保存，下次运行生效"}
        screen = dict(self.screen or {})
        frame = None
        try:
            m = await window_layout.page_metrics(h["page"])
            if m.get("avail_w", 0) > 0 and m.get("avail_h", 0) > 0:
                screen = {"x": 0, "y": 0, "width": int(m["avail_w"]),
                          "height": int(m["avail_h"]), "source": "window-metrics"}
            frame = window_layout.frame_from_metrics(m)
        except Exception:
            pass
        count = max(1, len(self.window_plan) or 1)
        keys = [e.get("key") for e in self.window_plan] if self.window_plan else ["link_01"]
        saved = window_layout.load_positions(app_root()) if (cfg.get("remember_positions") and not retile) else {}
        entries = window_layout.layout_for_accounts(count, cfg, screen, keys=keys,
                                                    saved=saved, force_grid=bool(retile),
                                                    frame=frame)
        e = entries[0]
        self.layout_cfg = cfg
        self.screen = screen
        self.window_plan = entries
        self.log_line(f"[window] {'重新平铺' if retile else '应用布局'}：({e['x']},{e['y']}) "
                      f"内容目标 {e['width']}×{e['height']}")
        res = await window_layout.apply_bounds_to_handle(h, e["x"], e["y"], e["width"], e["height"],
                                                         log=self.log_line)
        m = res.get("metrics") or {}
        if m.get("inner_w") and m.get("inner_h"):
            self.window_actual = {"x": int(m.get("x") or 0), "y": int(m.get("y") or 0),
                                  "inner_w": int(m.get("inner_w") or 0),
                                  "inner_h": int(m.get("inner_h") or 0),
                                  "outer_w": int(m.get("outer_w") or 0),
                                  "outer_h": int(m.get("outer_h") or 0),
                                  "dpr": float(m.get("dpr") or 1)}
        if cfg.get("remember_positions"):
            window_layout.save_positions(app_root(), screen, {e["key"]: e for e in entries})
        self.log_line(f"[window] {'重新平铺' if retile else '应用布局'}完成：{1 if res.get('ok') else 0}/1 个窗口")
        return {"ok": True, "applied": 1 if res.get("ok") else 0, "total_open": 1,
                "retile": bool(retile), "windows": [{"x": e["x"], "y": e["y"], "ok": bool(res.get("ok")),
                                                      "error": res.get("error", ""), "metrics": m}],
                "plan": entries, "screen": screen, "layout": cfg}

    def _run(self):
        from ..daily.daily_run import run_daily_multi
        from ..daily.framework import SafetyPolicy

        stopped = False
        loop = None
        finalized = False

        def _finalize():
            nonlocal finalized
            if finalized:
                return
            finalized = True
            if self.finished_ts is None:
                self.finished_ts = time.time()
            if self.summary is None:
                self._load_summary()
            if self.summary is None:
                self.summary = self._summary_from_steps()
            try:
                if self.out_dir.is_dir() and (self.out_dir / "summary.json").is_file():
                    report_mod.write_reports(self.out_dir)
            except Exception:
                pass
            if self.on_finish is not None:
                try:
                    self.on_finish(self)
                except Exception:
                    pass

        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            links = read_links(self.links_path) if self.links_path.exists() else []
            if self.mode == "dry_run" and not links:
                links = ["https://dry-run.invalid/?token=preview"]
            if self.stop_requested:
                raise _RunStopped()
            if not links:
                raise RuntimeError("链接.txt 为空或不存在，无法运行")
            app_windows = []
            if (not self.headless) and self.mode == "real":
                self.screen = window_layout.detect_work_area(self.layout_cfg)
                keys = [f"link_{i + 1:02d}" for i in range(len(links))]
                saved = window_layout.load_positions(app_root()) if self.layout_cfg.get("remember_positions") else {}
                entries = window_layout.layout_for_accounts(len(links), self.layout_cfg, self.screen,
                                                            keys=keys, saved=saved)
                self.window_plan = entries
                app_windows = [{"x": e["x"], "y": e["y"], "width": e["width"],
                                "height": e["height"]} for e in entries]
                if self.layout_cfg.get("remember_positions"):
                    window_layout.save_positions(app_root(), self.screen,
                                                 {e["key"]: e for e in entries})
            (self.out_dir / "request.json").write_text(json.dumps({
                "mode": self.mode,
                "order": self.order,
                "headless": self.headless,
                "show_window": not self.headless,
                "app_mode": bool(not self.headless and self.mode == "real"),
                "window_layout": self.layout_cfg,
                "screen": self.screen,
                "window_plan": self.window_plan,
                "keep_browser_open": self.keep_browser_open,
                "channel": self.channel,
                "account_switch": self.account_switch,
                "step_interval_s": self.step_interval_s,
                "entry_retries": self.entry_retries,
                "entry_retry_delay_s": self.entry_retry_delay_s,
                "source": self.source,
                "confirm_spend": self.confirm_spend,
                "links_file": self.links_path.name,
                "policy": {"allow_paid": False, "allow_purchase_related": False,
                           "allow_consumable": False},
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }, ensure_ascii=False, indent=1), encoding="utf-8")

            policy = SafetyPolicy(allow_purchase_related=False, allow_consumable=False, allow_paid=False)
            self.status = "running"
            self.log_line(
                f"[gui] 任务启动 mode={self.mode} steps={len(self.order)} "
                f"accounts={len(links)} headless={self.headless} show_window={not self.headless} "
                f"keep_browser_open={self.keep_browser_open} "
                f"channel={self.channel or 'chromium'} account_switch={self.account_switch} "
                f"step_interval_s={self.step_interval_s:g} entry_retries={self.entry_retries} "
                f"entry_retry_delay_s={self.entry_retry_delay_s:g} source={self.source} "
                f"confirm_spend={self.confirm_spend}"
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
                    step_interval_s=self.step_interval_s,
                    entry_retries=self.entry_retries,
                    entry_retry_delay_s=self.entry_retry_delay_s,
                    keep_browser_open=self.keep_browser_open,
                    on_browser=self._on_browser_handle if self.keep_browser_open else None,
                    pause_gate=self._pause_gate,
                    confirm_spend=self.confirm_spend,
                    app_windows=app_windows,
                )

            try:
                result = loop.run_until_complete(_main())
            except asyncio.CancelledError:
                stopped = True
                result = None
            finally:
                self._task = None
            if stopped:
                self.status = "stopped"
                self.log_line("[gui] 任务已停止（CancelledError；上下文/浏览器已在 finally 关闭）")
                self._load_summary()
            elif result is not None:
                self._apply_result(result)
                self.status = "done"
            else:
                self.status = "failed"
                self.error = self.error or "运行未返回结果"
                self.log_line("[gui] 任务异常结束：运行器未返回结果")
            _finalize()
            # 有头模式跑完不自动关闭：保持事件循环等待用户点「关闭游戏窗口」或手动关窗
            if self.browser_open and not self.stop_requested:
                self.log_line("[gui] 任务结束但游戏窗口保持打开：可点「关闭游戏窗口」或直接关闭浏览器窗口")
                try:
                    loop.run_until_complete(self._wait_browser_close())
                except Exception:
                    pass
            if self.browser_handle is not None:
                try:
                    loop.run_until_complete(self._close_browser_handle())
                except Exception:
                    pass
                self.browser_open = False
                self.log_line("[gui] 游戏窗口已关闭")
        except _RunStopped:
            self.status = "stopped"
            self.log_line("[gui] 任务已停止")
            self._load_summary()
        except Exception as e:
            self.error = mask_secrets(f"{type(e).__name__}: {e}")
            self.status = "failed"
            self.log_line("[gui] 任务异常: " + self.error)
        finally:
            _finalize()
            if loop is not None:
                if self.browser_handle is not None:
                    try:
                        loop.run_until_complete(self._close_browser_handle())
                    except Exception:
                        pass
                try:
                    loop.close()
                except Exception:
                    pass
            self._loop = None
            self._task = None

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
            pause_requested = self.pause_requested.is_set()
            browser_open = self.browser_open
            current_account = self.current_account
            current_step = self.current_step
            current_step_label = self.current_step_label
        for st in steps:
            if isinstance(st, dict):
                st["status_text"] = status_label(st.get("status"))
        shots = self.list_screenshots()
        spend_entries, spend_total = [], 0
        try:
            sp = self.out_dir / "spend_entries.json"
            if sp.is_file():
                arr = json.loads(sp.read_text(encoding="utf-8"))
                if isinstance(arr, list):
                    spend_entries = [e for e in arr if isinstance(e, dict)]
                    spend_total = sum(int(round(float(e.get("total") or 0))) for e in spend_entries)
        except Exception:
            spend_entries, spend_total = [], 0
        if isinstance(self.summary, dict):
            if not spend_entries and self.summary.get("spend_entries"):
                spend_entries = list(self.summary.get("spend_entries") or [])
            if not spend_total:
                try:
                    spend_total = int(self.summary.get("spend_total_diamonds") or 0)
                except (TypeError, ValueError):
                    spend_total = 0
        prestige_entries, prestige_total = [], 0
        try:
            ap = self.out_dir / "auction_entries.json"
            if ap.is_file():
                arr = json.loads(ap.read_text(encoding="utf-8"))
                if isinstance(arr, list):
                    prestige_entries = [e for e in arr if isinstance(e, dict)]
                    prestige_total = sum(int(round(float(e.get("total") or 0))) for e in prestige_entries)
        except Exception:
            prestige_entries, prestige_total = [], 0
        if not prestige_entries and isinstance(self.summary, dict):
            prestige_entries = list(self.summary.get("prestige_entries") or [])
            if not prestige_total:
                try:
                    prestige_total = int(self.summary.get("spend_total_prestige") or 0)
                except (TypeError, ValueError):
                    prestige_total = 0
        return {
            "id": self.id,
            "mode": self.mode,
            "mode_text": mode_label(self.mode),
            "status": status,
            "status_text": job_status_label(status),
            "running": status in ("queued", "running", "paused"),
            "paused": status == "paused",
            "pause_requested": pause_requested,
            "browser_open": browser_open,
            "keep_browser_open": self.keep_browser_open,
            "stop_requested": stop_requested,
            "order": self.order,
            "headless": self.headless,
            "show_window": not self.headless,
            "app_mode": bool(not self.headless and self.mode == "real"),
            "window_layout": self.layout_cfg,
            "window_plan": self.window_plan,
            "screen": self.screen,
            "window_actual": copy.deepcopy(self.window_actual),
            "channel": self.channel or "",
            "account_switch": self.account_switch,
            "step_interval_s": self.step_interval_s,
            "entry_retries": self.entry_retries,
            "entry_retry_delay_s": self.entry_retry_delay_s,
            "source": self.source,
            "started_at": self.created_at,
            "elapsed_s": round((self.finished_ts or time.time()) - self.started_ts, 2),
            "current_account": current_account,
            "current_step": current_step,
            "current_step_label": current_step_label,
            "out_dir": str(self.out_dir),
            "out_dir_rel": self._rel_out(),
            "logs": logs,
            "next_seq": next_seq,
            "steps": steps,
            "summary": summary,
            "error": error,
            "screenshots": shots,
            "latest_shot": shots[-1] if shots else None,
            "shot_count": len(shots),
            "confirm_spend": self.confirm_spend,
            "spend_entries": spend_entries,
            "spend_total_diamonds": spend_total,
            "prestige_entries": prestige_entries,
            "spend_total_prestige": prestige_total,
        }

    def _rel_out(self):
        try:
            return self.out_dir.resolve().relative_to(app_root().resolve()).as_posix()
        except Exception:
            return str(self.out_dir)


class JobManager:
    def __init__(self, root, links_path, accounts_path=None):
        self.root = Path(root)
        self.links_path = Path(links_path)
        self.account_store = AccountStore(root=self.root, accounts_path=accounts_path,
                                          legacy_links_path=self.links_path)
        try:
            self.account_store.load(auto_import=True)
        except Exception:
            pass
        self.jobs = {}
        self.order = []
        self.lock = threading.Lock()
        self.counter = 0
        self.last_client_ts = 0.0
        self.alive_marker = self.root / "open_verify" / ".gui_client_alive"
        self.scheduler = sched_mod.SchedulerService(
            self.root / "schedule.json",
            self._scheduler_trigger,
            log_dir=self.root,
            poll_interval=5.0,
            stop_trigger=self._scheduler_stop,
        )
        try:
            from ..daily import auction_console as _auc_console
            self.auction_console = _auc_console.AuctionConsoleManager(self.root, self.account_store)
        except Exception as e:
            self.auction_console = None
            self.auction_console_error = f"{type(e).__name__}: {e}"

    def start_scheduler(self):
        self.scheduler.start()

    def stop_scheduler(self):
        self.scheduler.stop()

    def touch_client(self, geometry=None, app_window=False):
        """控制台窗口心跳：更新内存时间戳与标记文件；app 窗口额外记住位置/尺寸。"""
        now = time.time()
        self.last_client_ts = now
        try:
            self.alive_marker.parent.mkdir(parents=True, exist_ok=True)
            self.alive_marker.write_text(f"{now:.3f}\n", encoding="utf-8")
        except OSError:
            pass
        if app_window and isinstance(geometry, dict):
            try:
                w = float(geometry.get("width") or 0)
                h = float(geometry.get("height") or 0)
                if w >= 400 and h >= 300:
                    app_shell.save_window_geometry(self.root, geometry)
            except Exception:
                pass

    def has_recent_client(self, max_age=10.0, use_file=True):
        now = time.time()
        if now - float(self.last_client_ts or 0.0) <= max_age:
            return True
        if not use_file:
            return False
        try:
            st = self.alive_marker.stat()
            return (now - st.st_mtime) <= max_age
        except OSError:
            return False

    def _scheduler_trigger(self, cfg, slot):
        """定时到达：校验无运行中任务与链接后，复用 create() 启动同一条日常流程。"""
        from ..daily.daily_run import DEFAULT_SEQUENCE
        active = self.active_job()
        if active is not None:
            return {"ok": False, "error": f"已有运行中的任务 {active.id}，本次定时触发跳过"}
        mode = cfg.get("mode") or "real"
        order = cfg.get("order") or list(DEFAULT_SEQUENCE)
        try:
            accounts, _ = self.account_store.resolve_for_run(None, only_enabled=True)
            if mode == "real" and not accounts:
                return {"ok": False, "error": "账号库没有启用的账号，本次定时触发跳过"}
            if not accounts:
                accounts = [{"id": "dry_run", "alias": "试运行", "group": DEFAULT_GROUP,
                             "link": "https://dry-run.invalid/?token=preview",
                             "link_fp": "dry-run-preview",
                             "link_masked": "https://dry-run.invalid/?token=***",
                             "index": 1, "note": ""}]
            job = self.create_parallel(
                mode, order, accounts, headless=bool(cfg.get("headless", False)),
                channel=cfg.get("channel") or None,
                concurrency=int(cfg.get("concurrency") or 1),
                step_interval_s=float(cfg.get("step_interval_s") or 0.0),
                entry_retries=int(cfg.get("entry_retries", 2)),
                entry_retry_delay_s=float(cfg.get("entry_retry_delay_s", 5.0)),
                source="scheduled", on_finish=self._on_scheduled_finish,
                keep_browser_open=False,
            )
        except Exception as e:
            return {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")}
        return {"ok": True, "job_id": job.id}

    def _scheduler_stop(self, cfg, slot):
        """定时到达「每天自动停止」：停止所有运行中任务并请求关闭其游戏窗口。"""
        with self.lock:
            jobs = [self.jobs[jid] for jid in self.order if jid in self.jobs]
        stopped, closed = [], 0
        for j in jobs:
            if j.status in ("queued", "running", "paused"):
                try:
                    if j.stop():
                        stopped.append(j.id)
                except Exception:
                    pass
            try:
                if getattr(j, "browser_open", False) and j.close_browser():
                    closed += 1
            except Exception:
                pass
        note = (f"已停止定时任务 {len(stopped)} 个：{', '.join(stopped[:3])}"
                if stopped else "到达定时停止时间，但当前没有运行中的任务")
        sched_mod.append_scheduler_log(
            self.root,
            f"[schedule] 自动停止 time={slot} stopped={stopped} closed={closed}",
        )
        return {"ok": True, "job_id": stopped[0] if stopped else None,
                "stopped_jobs": stopped, "closed_jobs": closed, "note": note}

    def _on_scheduled_finish(self, job):
        """定时任务结束：写 last_run.json 与 scheduler.log（日志/汇总均在任务 out_dir）。"""
        sdir = self.root / "open_verify" / "scheduled"
        sdir.mkdir(parents=True, exist_ok=True)
        summary = job.summary or {}
        info = {
            "job_id": job.id,
            "source": job.source,
            "status": job.status,
            "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "out_dir_rel": job._rel_out(),
            "report_json": (job._rel_out().rstrip("/") + "/report.json"),
            "report_csv": (job._rel_out().rstrip("/") + "/report.csv"),
            "summary": {k: summary.get(k) for k in (
                "ok", "dry_run", "steps_total", "steps_ok", "steps_failed", "failed_ids",
                "steps_already_done", "status_counts", "elapsed_s", "accounts_total",
                "accounts_ok", "accounts_failed", "failed_accounts") if k in summary},
        }
        try:
            (sdir / "last_run.json").write_text(json.dumps(info, ensure_ascii=False, indent=1),
                                                encoding="utf-8")
        except OSError:
            pass
        sched_mod.append_scheduler_log(
            self.root,
            f"[schedule] 定时任务结束 job_id={job.id} status={job.status} "
            f"ok={summary.get('ok')} steps_ok={summary.get('steps_ok')} "
            f"steps_failed={summary.get('steps_failed')} out_dir={job._rel_out()}",
        )

    # ── 账号库/并发锁 ──
    def _account_locks_locked(self):
        """收集被活动任务或保留窗口占用的账号/链接锁（调用方需持有 self.lock）。"""
        locks = {}
        active_fps = set()
        for jid in self.order:
            j = self.jobs.get(jid)
            if j is None:
                continue
            runs = getattr(j, "runs", None)
            if runs is not None:
                job_active = j.status in ("queued", "running", "paused")
                for acc in runs:
                    try:
                        acc.check_browser_alive()
                    except Exception:
                        pass
                    if (job_active and acc.status in ("queued", "running", "paused")) or acc.browser_open:
                        locks[("id", acc.account_id)] = jid
                        locks[("fp", acc.link_fp)] = jid
                        active_fps.add(acc.link_fp)
            else:
                job_active = j.status in ("queued", "running", "paused")
                if job_active or getattr(j, "browser_open", False):
                    for fp in getattr(j, "_lock_fps", set()) or set():
                        locks[("fp", fp)] = jid
                        active_fps.add(fp)
        return locks, active_fps

    def account_runtime_map(self):
        """账号运行态（供账号管理页显示占用/忙碌/上次并行状态），不含链接。"""
        with self.lock:
            out = {}
            for jid in reversed(self.order):
                j = self.jobs.get(jid)
                if j is None:
                    continue
                runs = getattr(j, "runs", None)
                if runs is None:
                    continue
                job_active = j.status in ("queued", "running", "paused")
                for acc in runs:
                    try:
                        acc.check_browser_alive()
                    except Exception:
                        pass
                    busy = bool((job_active and acc.status in ("queued", "running", "paused"))
                                or acc.browser_open)
                    cur = out.get(acc.account_id)
                    if cur is not None and cur.get("busy") and not busy:
                        continue
                    out[acc.account_id] = {
                        "busy": busy,
                        "job_id": j.id,
                        "status": acc.status,
                        "status_text": acc.status_text_label() if hasattr(acc, "status_text_label") else acc.status,
                        "browser_open": bool(acc.browser_open),
                        "out_dir_rel": acc._rel_out(),
                    }
            return out

    def active_job(self):
        with self.lock:
            for jid in reversed(self.order):
                if self.jobs[jid].status in ("queued", "running", "paused"):
                    return self.jobs[jid]
        return None

    def quick_hide_floating(self):
        """对当前已打开的游戏窗口即时隐藏悬浮条/工具栏（无需重启任务）。"""
        with self.lock:
            jobs = [self.jobs[jid] for jid in reversed(self.order) if jid in self.jobs]
        total_open = applied = 0
        details = []
        for j in jobs:
            if not hasattr(j, "quick_hide_floating"):
                continue
            runs = getattr(j, "runs", None)
            is_open = bool(getattr(j, "browser_open", False)) or any(
                bool(getattr(a, "browser_open", False)) for a in (runs or []))
            if not is_open:
                continue
            r = j.quick_hide_floating()
            details.append({"job_id": j.id, **r})
            total_open += int(r.get("total_open") or 0)
            applied += int(r.get("applied") or 0)
        if not details:
            return {"applied": 0, "total_open": 0, "jobs": [],
                    "message": "当前没有已打开的游戏窗口；快捷隐藏悬浮条将在下次运行时随纯净模式生效"}
        msg = (f"已即时隐藏 {applied}/{total_open} 个窗口的悬浮条/工具栏"
               if total_open else "当前没有已打开的游戏窗口")
        return {"applied": applied, "total_open": total_open, "jobs": details, "message": msg}

    def close_all_game_windows(self):
        """主窗口「批量关闭」：请求关闭所有任务窗口与同步器/主窗口打开的游戏窗口。"""
        with self.lock:
            jobs = [self.jobs[jid] for jid in reversed(self.order) if jid in self.jobs]
        job_closed, job_ids, job_active = 0, [], 0
        for j in jobs:
            open_now = bool(getattr(j, "browser_open", False))
            runs = getattr(j, "runs", None)
            if runs is not None:
                for a in runs:
                    try:
                        a.check_browser_alive()
                    except Exception:
                        pass
                    open_now = open_now or bool(getattr(a, "browser_open", False))
            if open_now:
                try:
                    if j.close_browser():
                        job_closed += 1
                        job_ids.append(j.id)
                        if j.status in ("queued", "running", "paused"):
                            job_active += 1
                except Exception:
                    pass
        return {"job_closed": job_closed, "job_ids": job_ids, "job_active": job_active}

    def apply_window_layout(self, cfg=None, retile=False):
        """把布局设置应用到当前已打开的游戏窗口（支持并发任务/单账号任务）。"""
        with self.lock:
            jobs = [self.jobs[jid] for jid in reversed(self.order) if jid in self.jobs]
        results = []
        total_open = 0
        applied = 0
        for j in jobs:
            if not hasattr(j, "apply_window_layout"):
                continue
            if getattr(j, "headless", False):
                continue
            runs = getattr(j, "runs", None)
            is_open = bool(getattr(j, "browser_open", False)) or any(
                bool(getattr(a, "browser_open", False)) for a in (runs or []))
            if not is_open:
                continue
            r = j.apply_window_layout(retile=retile, cfg=cfg)
            item = {"job_id": j.id, **r}
            results.append(item)
            total_open += int(r.get("total_open") or 0)
            applied += int(r.get("applied") or 0)
        if not results:
            return {"ok": True, "applied": 0, "total_open": 0, "jobs": [],
                    "message": "当前没有已打开的游戏窗口；布局设置已保存，下次运行生效"}
        return {"ok": True, "applied": applied, "total_open": total_open, "jobs": results,
                "message": f"已处理 {len(results)} 个任务：{applied}/{total_open} 个窗口"}

    def get(self, jid):
        with self.lock:
            return self.jobs.get(jid)

    def latest(self):
        with self.lock:
            if not self.order:
                return None
            return self.jobs[self.order[-1]]

    def create(self, mode, order, headless, channel, account_switch=True,
               step_interval_s=0.0, entry_retries=2, entry_retry_delay_s=5.0,
               source="manual", on_finish=None, keep_browser_open=None, confirm_spend=False,
               layout_cfg=None):
        from ..daily.daily_run import select_steps

        selected = select_steps(order=order)
        catalog, optional = steps_catalog()
        meta = {x["id"]: x for x in list(catalog) + list(optional)}
        with self.lock:
            active = None
            for jid in reversed(self.order):
                if self.jobs[jid].status in ("queued", "running", "paused"):
                    active = self.jobs[jid]
                    break
            if active is not None:
                raise RuntimeError(f"已有运行中的任务：{active.id}")
            # 新任务开始前关闭上一次保持打开的游戏窗口，避免多个窗口残留
            prev_open = None
            for jid in reversed(self.order):
                pj = self.jobs[jid]
                if pj.browser_open:
                    prev_open = pj
                    break
            if prev_open is not None:
                prev_open.close_browser()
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
                      account_switch=account_switch, step_interval_s=step_interval_s,
                      entry_retries=entry_retries, entry_retry_delay_s=entry_retry_delay_s,
                      source=source, on_finish=on_finish, keep_browser_open=keep_browser_open,
                      confirm_spend=confirm_spend, layout_cfg=layout_cfg)
            try:
                legacy_links = read_links(self.links_path) if self.links_path.exists() else []
                if not account_switch:
                    legacy_links = legacy_links[:1]
                job._lock_fps = {link_fingerprint(u) for u in legacy_links} if mode == "real" else set()
            except Exception:
                job._lock_fps = set()
            self.jobs[jid] = job
            self.order.append(jid)
            if len(self.order) > 30:
                old = self.order.pop(0)
                self.jobs.pop(old, None)
        job.start()
        return job

    def create_parallel(self, mode, order, accounts, headless=True, channel=None,
                        concurrency=2, step_interval_s=0.0, entry_retries=2,
                        entry_retry_delay_s=5.0, source="manual", on_finish=None,
                        keep_browser_open=None, confirm_spend=False, layout_cfg=None):
        """创建多账号并发任务（每账号独立浏览器/窗口/日志/目录）。"""
        from .parallel import (DEFAULT_CONCURRENCY, MAX_CONCURRENCY, ParallelJob,
                               concurrency_warning)
        from ..daily.daily_run import select_steps

        selected = select_steps(order=order)
        try:
            conc = int(concurrency if concurrency is not None else DEFAULT_CONCURRENCY)
        except (TypeError, ValueError):
            raise ValueError("并发数必须是整数")
        if conc < 1 or conc > MAX_CONCURRENCY:
            raise ValueError(f"并发数需在 1~{MAX_CONCURRENCY} 之间")
        accounts = list(accounts or [])
        if not accounts:
            raise ValueError("至少选择 1 个启用的账号")
        catalog, optional = steps_catalog()
        meta = {x["id"]: x for x in list(catalog) + list(optional)}
        with self.lock:
            locks, active_fps = self._account_locks_locked()
            seen = {}
            for a in accounts:
                fp = a.get("link_fp") or link_fingerprint(a.get("link"))
                aid = a.get("id")
                if aid and ("id", aid) in locks:
                    raise AccountLockError(
                        f"账号「{a.get('alias')}」正在运行或仍有打开的游戏窗口（任务 {locks[('id', aid)]}），"
                        f"禁止并发重复运行（防顶号）；请先等待结束或关闭其窗口")
                if fp in locks:
                    raise AccountLockError(
                        f"账号「{a.get('alias')}」的链接正在运行或仍有打开的窗口（任务 {locks[('fp', fp)]}），"
                        f"禁止并发重复运行（防顶号）")
                if fp in seen:
                    raise AccountLockError(
                        f"所选账号包含相同链接（{seen[fp]} / {a.get('alias')}），禁止并发重复运行（防顶号）")
                seen[fp] = a.get("alias") or aid
            if len(active_fps | set(seen.keys())) > MAX_CONCURRENCY:
                raise AccountLockError(
                    f"同时运行的账号总数上限 {MAX_CONCURRENCY}（当前已占用 {len(active_fps)} 个），"
                    f"请先关闭部分窗口或减少本次选择")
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
            job = ParallelJob(
                jid, mode, selected, meta, out_dir, headless=headless, channel=channel,
                accounts_spec=accounts, concurrency=conc, step_interval_s=step_interval_s,
                entry_retries=entry_retries, entry_retry_delay_s=entry_retry_delay_s,
                source=source, on_finish=on_finish, keep_browser_open=keep_browser_open,
                confirm_spend=confirm_spend, links_path=self.links_path,
                account_store=self.account_store, root=self.root, layout_cfg=layout_cfg)
            self.jobs[jid] = job
            self.order.append(jid)
            while len(self.order) > 40:
                old = self.order[0]
                oj = self.jobs.get(old)
                if oj is not None and oj.status in ("queued", "running", "paused"):
                    break
                self.order.pop(0)
                self.jobs.pop(old, None)
        job.start()
        return job


# ────────────────────────── 历史 / 报告 / 日志导出 ──────────────────────────

_RUN_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def resolve_run_dir(root, key):
    """把历史 key 解析为 open_verify 下的运行目录（拒绝路径穿越）。"""
    key = str(key or "")
    if not key or not _RUN_KEY_RE.match(key) or key.startswith("."):
        return None
    base = (Path(root) / "open_verify").resolve()
    target = (base / key).resolve()
    if target.parent != base or not target.is_dir():
        return None
    return target


def build_log_text(run_dir):
    """读取一次运行的日志文本：优先根 daily_run.log，其次拼接 account_*/daily_run.log。"""
    run_dir = Path(run_dir)
    root_log = run_dir / "daily_run.log"
    if root_log.is_file():
        try:
            return mask_secrets(root_log.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            return ""
    parts = []
    for adir in sorted(run_dir.glob("account_*")):
        lp = adir / "daily_run.log"
        if lp.is_file():
            try:
                parts.append(f"===== {adir.name} =====\n" +
                             lp.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                continue
    if parts:
        return mask_secrets("\n".join(parts))
    return ""


def scan_history(root, limit=50):
    """扫描 open_verify 下已有运行目录（含重启前/定时运行），返回历史列表（新→旧）。"""
    base = Path(root) / "open_verify"
    if not base.is_dir():
        return []
    items = []
    try:
        dirs = [d for d in base.iterdir() if d.is_dir()]
    except OSError:
        return []
    for d in dirs:
        if not (d.name.startswith("gui_run_") or d.name.startswith("gui_dry_")
                or d.name.startswith("daily_run")):
            continue
        sp = d / "summary.json"
        if not sp.is_file():
            continue
        try:
            summary = json.loads(sp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(summary, dict):
            continue
        req = {}
        rp = d / "request.json"
        if rp.is_file():
            try:
                req = json.loads(rp.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                req = {}
        if not isinstance(req, dict):
            req = {}
        try:
            mtime = sp.stat().st_mtime
        except OSError:
            mtime = 0.0
        dry = bool(summary.get("dry_run")) or d.name.startswith("gui_dry_")
        try:
            rel = d.resolve().relative_to(Path(root).resolve()).as_posix()
        except Exception:
            rel = d.name
        qkey = quote(d.name, safe="")
        spend_entries = []
        try:
            sp = d / "spend_entries.json"
            if sp.is_file():
                arr = json.loads(sp.read_text(encoding="utf-8"))
                if isinstance(arr, list):
                    spend_entries = [e for e in arr if isinstance(e, dict)]
        except Exception:
            spend_entries = []
        if not spend_entries and summary.get("spend_entries"):
            spend_entries = list(summary.get("spend_entries") or [])
        spend_total = 0
        for e in spend_entries:
            try:
                spend_total += int(round(float(e.get("total") or 0)))
            except (TypeError, ValueError):
                pass
        if not spend_total:
            try:
                spend_total = int(summary.get("spend_total_diamonds") or 0)
            except (TypeError, ValueError):
                spend_total = 0
        prestige_entries = []
        try:
            ap = d / "auction_entries.json"
            if ap.is_file():
                arr = json.loads(ap.read_text(encoding="utf-8"))
                if isinstance(arr, list):
                    prestige_entries = [e for e in arr if isinstance(e, dict)]
        except (OSError, ValueError):
            prestige_entries = []
        if not prestige_entries and isinstance(summary.get("prestige_entries"), list):
            prestige_entries = [e for e in summary.get("prestige_entries") if isinstance(e, dict)]
        prestige_total = 0
        for e in prestige_entries:
            try:
                prestige_total += int(round(float(e.get("total") or 0)))
            except (TypeError, ValueError):
                pass
        if not prestige_total:
            try:
                prestige_total = int(summary.get("spend_total_prestige") or 0)
            except (TypeError, ValueError):
                prestige_total = 0
        items.append({
            "key": d.name,
            "out_dir_rel": rel,
            "mode": "dry_run" if dry else "real",
            "mode_text": mode_label("dry_run" if dry else "real"),
            "dry_run": dry,
            "source": req.get("source") or "manual",
            "ok": bool(summary.get("ok")),
            "status": "done" if summary.get("ok") else "failed",
            "status_text": status_label("done" if summary.get("ok") else "failed"),
            "steps_total": summary.get("steps_total"),
            "steps_ok": summary.get("steps_ok"),
            "steps_failed": summary.get("steps_failed", 0),
            "failed_ids": summary.get("failed_ids") or [],
            "elapsed_s": summary.get("elapsed_s"),
            "accounts_total": summary.get("accounts_total"),
            "accounts_ok": summary.get("accounts_ok"),
            "accounts_failed": summary.get("accounts_failed"),
            "created_at": req.get("created_at") or time.strftime("%Y-%m-%d %H:%M:%S",
                                                                  time.localtime(mtime)),
            "mtime": round(mtime, 2),
            "report_json_url": f"/api/history/{qkey}/report?format=json",
            "report_csv_url": f"/api/history/{qkey}/report?format=csv",
            "log_url": f"/api/history/{qkey}/log",
            "spend_total_diamonds": spend_total,
            "spend_count": len(spend_entries),
            "spend_total_prestige": prestige_total,
            "prestige_count": len(prestige_entries),
        })
    items.sort(key=lambda x: (x["mtime"], x["key"]), reverse=True)
    return items[:max(1, int(limit))]


def _game_view_response():
    cfg = pure_view.load_config()
    return {"ok": True, "config": cfg,
            "note": ("纯净模式默认开启：不移动 canvas、保留其父容器链，对顶部导航/工具栏/悬浮条/广告/客服/二维码等网页外壳/兄弟/浮层"
                     "仅做 visibility:hidden + pointer-events:none 并触发 Laya resize；canvas 按 273:519 比例显示并换算点击坐标；"
                     "加载后 3~5 秒采样画布像素，接近全黑自动退出纯净模式并重新加载一次。保存后下次运行生效；关闭用于排查。"),
            "quick_hide": {"applies_to": "当前已打开的游戏窗口", "selectors": pure_view.QUICK_HIDE_SELECTORS}}


def _spending_response():
    from ..daily import spending
    cfg = spending.load_spending()
    plan = spending.plan_for_steps(cfg)
    return {"ok": True, "config": cfg, "plan": plan,
            "permit_text": plan.get("permit_text"),
            "ledger": plan.get("ledger")}


def _auction_permit_response():
    from ..daily import auction_permit, auction_protocol
    cfg = auction_permit.load_permit()
    plan = auction_permit.plan_summary(cfg)
    cal = auction_permit.load_calibration()
    ok_cal, missing_cal = auction_permit.calibration_status(cal)
    cache = auction_permit.load_catalog_cache(app_root())
    real_data = auction_permit.real_data_status(cal, cache)
    return {"ok": True, "config": cfg, "plan": plan,
            "permit_text": plan.get("permit_text"),
            "protocol_verified": False,
            "protocol_note": auction_protocol.PROTOCOL_UNVERIFIED_NOTE,
            "ledger": plan.get("ledger"),
            "real_data": real_data,
            "calibration": {"calibrated": ok_cal, "missing": missing_cal,
                            "protocol_verified": False,
                            "protocol_note": auction_protocol.PROTOCOL_UNVERIFIED_TEXT,
                            "prestige_field": cal.get("prestige_field") or "",
                            "items_catalog": cal.get("items_catalog") or [],
                            "goods_sample": cal.get("goods_sample") or [],
                            "items_refreshed_at": cal.get("items_refreshed_at") or "",
                            "note": cal.get("note") or auction_protocol.PROTOCOL_UNVERIFIED_NOTE},
            "catalog": cache}


def _paid_permit_state(order):
    """返回 (需钻石确认?, 需拍卖威望确认?)：仅当对应许可总开关开启且选中了对应步骤。"""
    from ..daily import auction_permit, spending
    from ..daily.daily_run import STEP_DEFS
    spend_cfg = spending.load_spending()
    auc_cfg = auction_permit.load_permit()
    sel_diamond = [sid for sid in order
                   if (STEP_DEFS.get(sid) or {}).get("spend_key") in spending.SPEND_KEYS]
    sel_auction = [sid for sid in order
                   if (STEP_DEFS.get(sid) or {}).get("spend_key") == "auction"]
    need_diamond = bool(spend_cfg.get("enabled") and sel_diamond)
    need_auction = bool(auc_cfg.get("enabled") and sel_auction)
    return need_diamond, need_auction


def _window_layout_response(count=0, cfg=None):
    cfg = window_layout.normalize_layout(cfg) if cfg is not None else window_layout.load_layout()
    try:
        n = max(0, min(64, int(count or 0)))
    except (TypeError, ValueError):
        n = 0
    preview = window_layout.layout_preview(n, cfg)
    return {"ok": True, "config": cfg, "preview": preview, "screen": preview["screen"],
            "size": preview["size"], "summary": preview["summary"],
            "scale_presets": list(window_layout.SCALE_PRESETS),
            "direction_options": [{"value": k, "label": v} for k, v in window_layout.DIRECTIONS.items()],
            "app_mode": "Chromium app 模式（--app=<链接>，无地址栏/标签栏/工具栏）"}


def _more_settings_response(handler=None):
    from ..daily import more_settings
    from .. import game_speed
    sc = more_settings.schema()
    cfg = more_settings.load_settings()
    p = more_settings.resolve_config_path()
    out = {
        "ok": True,
        "schema": sc["tabs"],
        "managed_keys": sc["managed_keys"],
        "uncalibrated": sc["uncalibrated"],
        "guard_boot_present": sc["guard_boot_present"],
        "guard_boot_note": sc["guard_boot_note"],
        "dialog_title": sc["dialog_title"],
        "dialog_size": sc["dialog_size"],
        "config": cfg,
        "game_speed": game_speed.load_speed(),
        "meta": {
            "tabs": len(sc["tabs"]),
            "config_file": p.name,
            "currency_note": more_settings.CURRENCY_NOTE,
            "source": "xiaoli-full-inventory/ui_inventory.json 原版运行实例控件树（REPORT.md §6 / GAP.md §3）",
        },
    }
    if handler is not None:
        try:
            from . import live_actions as _la
            from . import full_windows_api as _fwa
            _lm, _ss, _ls = _fwa._svc(handler)
            _mgr = handler.manager
            out["runtime"] = {
                "open_ports": _la.collect_open_ports(_mgr, _ss),
                "gift": {"running": bool(getattr(_ls, "gift_running", False)),
                         "result": getattr(_ls, "gift_result", None)},
                "draw": {"running": bool(getattr(_ls, "running", False))},
                "schedule": _mgr.scheduler.status(),
            }
        except Exception as e:
            out["runtime"] = {"error": f"{type(e).__name__}: {e}"}
    return out


def _sync_scheduler_from_daily_settings(manager):
    """更多设置→日常设置 保存后，若已开启定时，则同步启动/停止时间到调度器。"""
    try:
        from ..daily import more_settings
        cfg = more_settings.load_settings()
        ds = cfg.get("daily_schedule_cfg") or {}
        cur = manager.scheduler.get_config()
        if not cur.get("enabled"):
            return
        merged = dict(cur)
        merged["times"] = [ds.get("auto_start") or "08:00"]
        merged["stop_time"] = ds.get("auto_stop") or ""
        sched_mod.validate_schedule(merged)
        manager.scheduler.set_config(merged)
    except Exception:
        pass


def _handle_more_settings_action(handler, body):
    """更多设置 9 个标签动作统一路由：接真实执行层，无窗口/未校准/未登录如实报错。"""
    from ..daily import more_settings
    from . import full_windows_api as _fwa
    from . import live_actions as _la
    from .. import game_speed
    tab = str(body.get("tab") or "").strip()
    action = str(body.get("action") or "").strip()
    payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
    manager = handler.manager
    root = app_root()
    try:
        _lm, _ss, _ls = _fwa._svc(handler)
    except Exception as e:
        _ss, _ls = None, None
        svc_err = f"{type(e).__name__}: {e}"
    else:
        svc_err = ""
    cfg = more_settings.load_settings()
    ports = _la.collect_open_ports(manager, _ss)

    def no_window_msg(what):
        return f"当前没有已打开的游戏窗口：请先点主窗口「批量打开勾选」并登录游戏后再{what}（未实机验证）"

    if tab == "draw":
        if _ls is None:
            return {"ok": False, "message": f"抽奖执行层不可用：{svc_err}", "error": svc_err,
                    "unverified": True}
        if action == "refresh_reward_pool":
            r = _ls.refresh_pool()
            ok = bool(r.get("ok"))
            if ok:
                msg = (r.get("message") or
                       f"在线奖励池已刷新：{len((r.get('live_pool') or {}).get('items') or [])} 个奖品（未实机验证）")
            else:
                err = r.get("error") or "未找到已进入游戏的活动窗口"
                msg = "刷新奖励池失败：" + err
            return {"ok": ok, "unverified": True, "message": msg,
                    "error": r.get("error") or "", "detail": r}
        if action == "one_key_config":
            r = _ls.one_key_config()
            return {"ok": True, "unverified": False,
                    "message": "已按原版名额自动选满奖励池（S1/A2/B5；仅本地配置，未执行抽奖）",
                    "detail": r}
        if action == "start":
            ad = cfg.get("auto_draw_cfg") or {}
            over = {"accounts": ad.get("accounts", 10), "target": ad.get("target_big", 1),
                    "tasks": {"enter": False, "draw": True, "gift": False, "qiehhao": False}}
            picked_auto = False
            if not _ls.cfg.get("picks") or not any(_ls.cfg["picks"].values()):
                _ls.one_key_config()
                picked_auto = True
            try:
                r = _ls.start(overrides=over)
            except ValueError as e:
                return {"ok": False, "message": str(e), "error": str(e), "unverified": True}
            msg = r.get("message") or "自动抽奖任务已启动（未实机验证）"
            if picked_auto:
                msg += "；已自动应用一键配置自选奖励"
            return {"ok": bool(r.get("ok")), "running": True, "started": True,
                    "message": msg, "unverified": True, "detail": r}
        if action == "stop":
            r = _ls.stop()
            return dict(r, unverified=True)
    if tab == "gift":
        if _ls is None:
            return {"ok": False, "message": f"赠送执行层不可用：{svc_err}", "error": svc_err}
        if action == "refresh_items":
            r = _ls.refresh_gift_items()
            return dict(r, unverified=True)
        if action == "start":
            g = cfg.get("item_gift_cfg") or {}
            gcfg = {"target_id": payload.get("target_id", g.get("target_id")),
                    "server": payload.get("server", g.get("server")),
                    "num": payload.get("num", g.get("num")),
                    "msg": payload.get("msg", g.get("msg")),
                    "selected": payload.get("selected") or g.get("selected") or []}
            r = _ls.start_gift(gcfg)
            return dict(r, unverified=True)
    if tab == "daily":
        if action == "apply_window_size":
            fixed = bool(cfg.get("win_fixed", True))
            try:
                w = int(window_layout.BASE_WIDTH if fixed else cfg.get("win_w") or window_layout.BASE_WIDTH)
                h = int(window_layout.BASE_HEIGHT if fixed else cfg.get("win_h") or window_layout.BASE_HEIGHT)
            except (TypeError, ValueError):
                return {"ok": False, "message": "窗口宽/高必须为整数", "error": "窗口宽/高非法"}
            if fixed:
                w, h = window_layout.BASE_WIDTH, window_layout.BASE_HEIGHT
            if not (window_layout.MIN_WIDTH <= w <= window_layout.MAX_WIDTH
                    and window_layout.MIN_HEIGHT <= h <= window_layout.MAX_HEIGHT):
                return {"ok": False,
                        "message": (f"窗口大小 {w}×{h} 超出允许范围 "
                                    f"{window_layout.MIN_WIDTH}~{window_layout.MAX_WIDTH}×"
                                    f"{window_layout.MIN_HEIGHT}~{window_layout.MAX_HEIGHT}"),
                        "error": "窗口大小超出范围"}
            layout_cfg = window_layout.save_layout(window_layout.load_layout())
            mgr_res = manager.apply_window_layout(cfg=layout_cfg, retile=False)
            sync_res = _ss.apply_layout(layout_cfg) if _ss is not None else {"applied": 0, "total_open": 0}
            applied = int(mgr_res.get("applied") or 0) + int(sync_res.get("applied") or 0)
            total = int(mgr_res.get("total_open") or 0) + int(sync_res.get("total_open") or 0)
            if total <= 0:
                return {"ok": False, "status": "no_windows", "saved": True,
                        "layout": layout_cfg, "unverified": True,
                        "message": f"窗口大小已保存为 {w}×{h}，但当前没有已打开的游戏窗口，未应用到游戏（下次运行生效；未实机验证）",
                        "error": "当前没有已打开的游戏窗口"}
            ok = applied > 0
            msg = (f"已把 {w}×{h} 应用到 {applied}/{total} 个已打开游戏窗口"
                   "（Chromium/CDP 窗口尺寸与 canvas 重算已实机验证；Windows 外框校正仍仅离线单测）"
                   if applied == total and ok else
                   f"应用窗口大小 {w}×{h}：成功 {applied}/{total} 个窗口"
                   "（Chromium/CDP 窗口尺寸已实机验证；其余窗口失败）")
            return {"ok": ok, "applied": applied, "total_open": total, "saved": True,
                    "layout": layout_cfg, "unverified": False, "verified_browser": True,
                    "layout_result": mgr_res,
                    "sync_result": sync_res, "message": msg,
                    "error": "" if ok else "窗口无响应或已关闭，未应用成功"}
    if tab == "hub":
        if action == "refresh_goods":
            return _la.refresh_auction_goods(root, manager, _ss)
        if action in ("auction_all", "auction_none"):
            return {"ok": True, "unverified": False, "status": "local",
                    "message": "商品勾选已在前端更新"}
        if action == "execute_once":
            hcfg = cfg.get("hub_auction_cfg") or {}
            if not hcfg.get("enabled"):
                return {"ok": False, "message": "中枢拍卖未启用：请先在「中枢设置→中枢拍卖」勾选「启用中枢拍卖」",
                        "error": "中枢拍卖未启用", "unverified": True}
            selected = payload.get("selected") or payload.get("goods") or []
            if isinstance(selected, str):
                selected = [selected]
            selected = [str(x) for x in selected if str(x).strip()]
            if not selected:
                return {"ok": False, "message": "请先点「刷新商品表」并勾选至少一个在售商品",
                        "error": "未勾选商品", "unverified": True}
            if not ports:
                return {"ok": False, "status": "no_windows", "unverified": True,
                        "message": no_window_msg("执行中枢拍卖"), "error": "没有已打开的游戏窗口"}
            from ..daily import auction_permit
            ap = auction_permit.load_permit()
            if not ap.get("enabled"):
                return {"ok": False, "status": "blocked_permit", "unverified": True,
                        "message": "拍卖许可（威望）总开关关闭，本次未执行拍卖（不扣钻石/威望）",
                        "error": "拍卖许可未开启"}
            r = _la.run_live_step("auction_buy", root, manager, _ss,
                                  confirm_spend=True, auction_whitelist=selected,
                                  timeout_s=180)
            r["message"] = (r.get("message") or "") + f"；已选商品 {len(selected)} 项"
            return r
        if action == "send_once":
            hcfg = cfg.get("hub_send_cfg") or {}
            if not hcfg.get("enabled", True):
                return {"ok": False, "message": "更多设置→中枢设置：未启用「中枢送人头」，未执行",
                        "error": "中枢送人头未启用", "unverified": True}
            r = _la.run_live_step("divpvp", root, manager, _ss, timeout_s=180)
            if hcfg.get("buy_relive"):
                r["message"] = (r.get("message") or "") + "（购买复活属付费项，受安全边界门控不会自动购买）"
            return r
        if action == "world_boss_once":
            missing = list(more_settings.UNCALIBRATED.get("hub_world_boss") or [])
            if not ports:
                return {"ok": False, "status": "no_windows", "blocked": True,
                        "missing": missing, "unverified": True,
                        "message": no_window_msg("执行神界大陆") + "；且神界大陆挑战未校准，缺：" + "；".join(missing),
                        "error": "没有已打开的游戏窗口"}
            return {"ok": False, "status": "blocked_uncalibrated", "blocked": True,
                    "missing": missing, "unverified": True,
                    "message": "未校准/未实机验证，不执行神界大陆：缺 " + "；".join(missing),
                    "error": "未校准"}
    if tab == "backpack" and action == "cleanup_now":
        return _la.run_live_step("backpack_cleanup", root, manager, _ss, timeout_s=300)
    if tab == "honor" and action == "exchange_now":
        return _la.run_live_step("honor_exchange", root, manager, _ss, timeout_s=180)
    if tab == "transfer":
        if action == "refresh_accounts":
            try:
                accounts = manager.account_store.list_accounts()
            except Exception as e:
                return {"ok": False, "message": f"读取账号库失败：{e}", "error": str(e)}
            if not accounts:
                return {"ok": False, "status": "empty_accounts", "count": 0,
                        "message": "账号库为空：请先在链接管理添加账号再刷新账号列表"}
            enabled = sum(1 for a in accounts if a.get("enabled", True))
            return {"ok": True, "count": len(accounts), "enabled": enabled,
                    "online_ports": len(ports),
                    "message": (f"已刷新账号列表：{len(accounts)} 个账号（启用 {enabled}），"
                                f"当前在线游戏窗口 {len(ports)} 个（交易执行未校准/未实机验证）")}
        if action in ("start", "refresh_categories"):
            missing = list(more_settings.UNCALIBRATED.get("item_transfer") or [])
            tcfg = cfg.get("item_transfer_cfg") or {}
            if not tcfg.get("categories"):
                missing.append("未勾选交易物品类别")
            if not ports:
                return {"ok": False, "status": "no_windows", "blocked": True, "missing": missing,
                        "unverified": True,
                        "message": no_window_msg("开始物品整理") + "；且交易协议未校准，缺：" + "；".join(missing),
                        "error": "没有已打开的游戏窗口"}
            return {"ok": False, "status": "blocked_uncalibrated", "blocked": True,
                    "missing": missing, "unverified": True,
                    "message": "未校准/未实机验证，不执行物品整理（交易界面/协议缺：" + "；".join(missing) + "）",
                    "error": "未校准"}
    if tab == "switch":
        if action == "stop_switch":
            stopped = []
            with manager.lock:
                jobs = [manager.jobs[jid] for jid in manager.order if jid in manager.jobs]
            for j in jobs:
                order = getattr(j, "order", []) or []
                if "auto_switch_region" in order and j.status in ("queued", "running", "paused"):
                    if j.stop():
                        stopped.append(j.id)
            if stopped:
                return {"ok": True, "status": "stopped", "stopped_jobs": stopped,
                        "message": f"已请求停止含自动换区的任务：{', '.join(stopped[:3])}（自动换区执行未实机验证）",
                        "unverified": True}
            return {"ok": False, "status": "idle",
                    "message": "当前没有运行中的自动换区任务（自动换区执行层未校准/未实机验证，配置已保存）"}
    if tab == "farm":
        missing = list(more_settings.UNCALIBRATED.get("hub_boss_reward") or [])
        if not ports:
            return {"ok": False, "status": "no_windows", "blocked": True, "missing": missing,
                    "unverified": True,
                    "message": no_window_msg("执行中枢BOSS双倍领取") + "；且结算面板未校准，缺：" + "；".join(missing),
                    "error": "没有已打开的游戏窗口"}
        return {"ok": False, "status": "blocked_uncalibrated", "blocked": True,
                "missing": missing, "unverified": True,
                "message": "未校准/未实机验证，不执行中枢BOSS双倍领取：缺 " + "；".join(missing),
                "error": "未校准"}
    res = more_settings.safe_action(tab, action, payload, windows_open=len(ports))
    res["unverified"] = True
    return res


# ────────────────────────── 授权状态 / 激活 ──────────────────────────

def _license_status_safe():
    """读取授权状态；缺依赖或异常时返回中文可读的失败状态（不静默）。"""
    def _err_status(e):
        msg = f"无法读取授权状态：{type(e).__name__}: {mask_secrets(e)}"
        return {
            "ok": False,
            "status": "error",
            "status_label": "授权组件异常",
            "machine_code": "",
            "license": None,
            "message": msg,
            "detail": "请确认已安装依赖：pip install -r requirements.txt（需要 cryptography>=41.0）",
            "warnings": [],
            "alert": {"type": "error", "message": msg, "detail": ""},
            "revocation": None,
            "paths": {},
        }
    try:
        from ..licensing.policy import is_dev_mode, dev_mode_status
        if is_dev_mode():
            return dev_mode_status()
    except Exception as e:
        return _err_status(e)
    try:
        from ..licensing.license_store import build_license_status
        return build_license_status()
    except Exception as e:
        return _err_status(e)


def _license_activate(code_text):
    """校验并激活授权码；通过后才写入本地，失败不覆盖旧授权。"""
    from ..licensing.license_store import activate_license_code
    with _LICENSE_LOCK:
        result = activate_license_code(code_text or "")
        err = result.error
        activation = {
            "ok": bool(result.ok),
            "severity": err.severity.value if err else "ok",
            "code": err.code if err else "",
            "message": err.message if err else "激活成功",
            "detail": err.detail if err else "",
        }
        status = _license_status_safe()
    return {"ok": bool(result.ok), "activation": activation, "status": status}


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
        if path.startswith(("/api/login-manager", "/api/sync/", "/api/item-stats", "/api/lottery")):
            from . import full_windows_api
            if full_windows_api.handle_get(self, path, qs):
                return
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
        if path == "/api/license/status":
            self._json(200, _license_status_safe())
            return
        if path == "/api/spending-config":
            self._json(200, _spending_response())
            return
        if path == "/api/auction-permit":
            self._json(200, _auction_permit_response())
            return
        if path == "/api/auction-console":
            mgr = getattr(self.manager, "auction_console", None)
            if mgr is None:
                self._json(500, {"ok": False, "error": "拍卖控制台初始化失败: " +
                                 str(getattr(self.manager, "auction_console_error", "未知错误"))})
                return
            try:
                self._json(200, mgr.info(layout_cfg=window_layout.load_layout()))
            except Exception as e:
                self._json(500, {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")})
            return
        if path == "/api/game-view":
            self._json(200, _game_view_response())
            return
        if path == "/api/auction-permit/catalog":
            self._json(200, _auction_permit_response())
            return
        if path == "/api/window-layout":
            try:
                cnt = int((qs.get("count") or ["0"])[0] or 0)
            except ValueError:
                cnt = 0
            self._json(200, _window_layout_response(cnt))
            return
        if path == "/api/game-speed":
            from .. import game_speed
            from . import full_windows_api as _fwa
            from . import live_actions as _la
            try:
                _lm, _ss, _ls = _fwa._svc(self)
                ports = _la.collect_open_ports(self.manager, _ss)
            except Exception:
                ports = _la.collect_open_ports(self.manager, None)
            self._json(200, {"ok": True, "speed": game_speed.load_speed(),
                             "min": game_speed.MIN_SPEED, "max": game_speed.MAX_SPEED,
                             "open_ports": ports, "total_open": len(ports),
                             "unverified": True, "verified_browser": True,
                             "note": game_speed.UNVERIFIED_NOTE})
            return
        if path == "/api/more-settings":
            self._json(200, _more_settings_response(self))
            return
        if path == "/api/spending-plan":
            from ..daily import spending
            qs = parse_qs(parsed.query)
            keys_raw = (qs.get("keys") or [""])[0]
            keys = [k.strip() for k in keys_raw.split(",") if k.strip()] or list(spending.SPEND_KEYS)
            cfg = spending.load_spending()
            plan = spending.plan_for_steps(cfg, keys)
            self._json(200, {"ok": True, "config": cfg, "plan": plan})
            return
        if path == "/api/bootstrap":
            catalog, optional = steps_catalog()
            from ..daily.daily_run import DEFAULT_SEQUENCE
            from ..daily.task_config import original_tasks, resolve_task_config
            from ..daily import more_settings as _ms
            latest = self.manager.latest()
            try:
                tc = resolve_task_config()
            except Exception as e:
                tc = {"found": False, "error": mask_secrets(e), "mapped": [], "unmapped": [],
                      "order": [], "effective_order": []}
            try:
                auc_resp = _auction_permit_response()
            except Exception as e:
                auc_resp = {
                    "ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}"),
                    "config": {}, "plan": {}, "permit_text": "", "protocol_verified": False,
                    "protocol_note": "", "ledger": [], "real_data": {},
                    "calibration": {"calibrated": False, "missing": [],
                                    "protocol_verified": False, "protocol_note": "",
                                    "prestige_field": "", "items_catalog": [],
                                    "goods_sample": [], "items_refreshed_at": "", "note": ""},
                    "catalog": {}}
            try:
                spending_resp = _spending_response()
            except Exception as e:
                spending_resp = {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}"),
                                 "config": {}, "plan": {}, "permit_text": "", "ledger": []}
            try:
                auc_console = (self.manager.auction_console.info(layout_cfg=window_layout.load_layout())
                               if getattr(self.manager, "auction_console", None) is not None else None)
            except Exception as e:
                auc_console = {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")}
            try:
                more_resp = _more_settings_response()
            except Exception as e:
                more_resp = {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}"),
                             "config": {}, "schema": [], "tested": {}, "actions": {}}
            try:
                acc_stats = self.manager.account_store.stats()
                acc_groups = self.manager.account_store.groups_summary()
            except AccountStoreError as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            from .. import game_speed as _gs_boot
            self._json(200, {
                "ok": True,
                "version": VERSION,
                "game_speed": _gs_boot.load_speed(),
                "links": links_info(self.manager.links_path),
                "steps": catalog,
                "optional_steps": optional,
                "default_order": list(DEFAULT_SEQUENCE),
                "status_text": STATUS_TEXT,
                "job_status_text": JOB_STATUS_TEXT,
                "mode_text": MODE_TEXT,
                "task_config": tc,
                "original_tasks": original_tasks(),
                "original_hub_tasks": list(_ms.ORIGINAL_HUB_TASKS),
                "license": _license_status_safe(),
                "accounts": {"stats": acc_stats, "groups": acc_groups},
                "parallel": {
                    "default_concurrency": 2,
                    "max_concurrency": 6,
                    "warn_above": 4,
                    "warning_text": "并发 >4 时每个有头账号为独立 Chromium 进程/窗口，约 350~600MB 内存，可能卡顿或内存不足；建议 ≤4。",
                },
                "spending_config": spending_resp["config"],
                "spending_plan": spending_resp["plan"],
                "auction_permit_config": auc_resp["config"],
                "auction_permit_plan": auc_resp["plan"],
                "auction_permit_calibration": auc_resp["calibration"],
                "auction_permit_catalog": auc_resp["catalog"],
                "auction_real_data": auc_resp["real_data"],
                "auction_console": auc_console,
                "game_view_config": pure_view.load_config(),
                "window_layout_config": window_layout.load_layout(),
                "window_layout_preview": _window_layout_response(1)["preview"],
                "more_settings": more_resp,
                "window_layout_options": {
                    "scale_presets": list(window_layout.SCALE_PRESETS),
                    "directions": [{"value": k, "label": v} for k, v in window_layout.DIRECTIONS.items()],
                    "app_mode": "Chromium app 模式（--app=<链接>，无地址栏/标签栏/工具栏）",
                },
                "schedule": self.manager.scheduler.status(),
                "safety": {
                    "locked": [
                        {"key": "allow_paid", "label": "钻石消费许可总闸（默认关闭，需风险确认与逐项上限）", "enabled": False},
                        {"key": "allow_purchase_related", "label": "购买相关礼包领取", "enabled": False},
                        {"key": "allow_consumable", "label": "消耗活跃值/次数类动作", "enabled": False},
                    ],
                    "note": "付费操作仅在「钻石消费许可」开启且不超过逐项上限时执行；日志中的令牌/签名统一脱敏；仅监听本机。",
                },
                "channel_options": [
                    {"value": "", "label": "内置内核（Chromium）"},
                    {"value": "chrome", "label": "系统 Chrome"},
                ],
                "default_channel": "chrome" if os.environ.get("REPLICA_DEFAULT_CHANNEL", "").strip().lower() == "chrome" else "",
                "default_show_window": True,
                "latest_job_id": latest.id if latest else None,
                "root": str(self.manager.root),
                "frozen": bool(getattr(sys, "frozen", False)),
            })
            return
        if path == "/api/schedule":
            st = self.manager.scheduler.status()
            st["ok"] = True
            self._json(200, st)
            return
        if path == "/api/task-config":
            from ..daily.task_config import resolve_task_config
            override = (qs.get("override") or [""])[0]
            try:
                tc = resolve_task_config(override=override or None)
            except ValueError as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            self._json(200, {"ok": True, "task_config": tc})
            return
        if path == "/api/history":
            try:
                limit = int((qs.get("limit") or ["50"])[0])
            except ValueError:
                limit = 50
            items = scan_history(self.manager.root, limit=limit)
            self._json(200, {"ok": True, "history": items, "total": len(items)})
            return
        if path.startswith("/api/history/"):
            parts = [p for p in path[len("/api/history/"):].split("/") if p]
            if len(parts) == 2 and parts[1] in ("report", "log"):
                key = unquote(parts[0])
                run_dir = resolve_run_dir(self.manager.root, key)
                if run_dir is None:
                    self._json(404, {"ok": False, "error": "历史运行不存在"})
                    return
                if parts[1] == "report":
                    self._serve_report_dir(run_dir, key, (qs.get("format") or ["json"])[0])
                else:
                    self._serve_log_dir(run_dir, key)
                return
        if path == "/api/links":
            self._json(200, {"ok": True, "links": links_info(self.manager.links_path)})
            return
        if path == "/api/groups":
            store = self.manager.account_store
            try:
                self._json(200, {"ok": True, "groups": store.groups_summary(), "stats": store.stats()})
            except AccountStoreError as e:
                self._json(400, {"ok": False, "error": str(e)})
            return
        if path == "/api/accounts":
            store = self.manager.account_store
            group = (qs.get("group") or ["all"])[0]
            enabled_raw = (qs.get("enabled") or [""])[0]
            enabled = None if enabled_raw == "" else enabled_raw in ("1", "true", "True")
            query = (qs.get("q") or [""])[0]
            try:
                items = store.list_accounts(group=group if group != "all" else None,
                                            enabled=enabled, query=query)
                runtime = self.manager.account_runtime_map()
                for it in items:
                    rt = runtime.get(it["id"]) or {"busy": False}
                    it["runtime"] = rt
                self._json(200, {
                    "ok": True, "accounts": items, "groups": store.groups_summary(),
                    "stats": store.stats(), "filter": {"group": group, "enabled": enabled_raw, "q": query},
                })
            except AccountStoreError as e:
                self._json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self._json(500, {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")})
            return
        if path == "/api/accounts/export":
            store = self.manager.account_store
            try:
                exp = store.export_masked()
            except Exception as e:
                self._json(500, {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")})
                return
            data = json.dumps(exp, ensure_ascii=False, indent=1).encode("utf-8")
            self._send_download(200, data, "application/json; charset=utf-8",
                                "accounts-export-masked.json")
            return
        if path == "/api/presence":
            self.manager.touch_client()
            self._json(200, {"ok": True, "recent_clients": self.manager.has_recent_client(10.0)})
            return
        if path == "/api/jobs":
            items = []
            with self.manager.lock:
                for jid in reversed(self.manager.order):
                    j = self.manager.jobs[jid]
                    items.append({"id": j.id, "mode": j.mode, "mode_text": mode_label(j.mode),
                                  "status": j.status, "status_text": job_status_label(j.status),
                                  "out_dir_rel": j._rel_out(),
                                  "elapsed_s": round((j.finished_ts or time.time()) - j.started_ts, 2)})
            self._json(200, {"ok": True, "jobs": items})
            return
        if path == "/api/job/latest":
            j = self.manager.latest()
            self._json(200, {"ok": True, "id": j.id if j else None})
            return
        if path.startswith("/api/job/"):
            parts = [unquote(p) for p in path[len("/api/job/"):].split("/")]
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
            if len(parts) == 2 and parts[1] == "accounts":
                if not hasattr(job, "account_snapshot"):
                    self._json(200, {"ok": True, "accounts": []})
                    return
                self._json(200, {"ok": True, "accounts": [
                    a.snapshot(include_logs=False, include_shots=False, include_steps=False)
                    for a in job.runs]})
                return
            if len(parts) == 3 and parts[1] == "accounts":
                if not hasattr(job, "account_snapshot"):
                    self._json(404, {"ok": False, "error": "该任务不含账号级详情"})
                    return
                try:
                    since = int((qs.get("since") or ["0"])[0])
                except ValueError:
                    since = 0
                asnap = job.account_snapshot(parts[2], since=since)
                if asnap is None:
                    self._json(404, {"ok": False, "error": "任务中不存在该账号"})
                    return
                self._json(200, {"ok": True, "account": asnap})
                return
            if len(parts) == 2 and parts[1] == "shot":
                rel = (qs.get("path") or [""])[0]
                self._serve_shot(job, rel)
                return
            if len(parts) == 2 and parts[1] == "report":
                self._serve_report_dir(job.out_dir, job.id, (qs.get("format") or ["json"])[0])
                return
            if len(parts) == 2 and parts[1] == "log":
                self._serve_job_log(job)
                return
        if path == "/favicon.ico":
            self._send_bytes(204, b"", "image/x-icon")
            return
        self._json(404, {"ok": False, "error": "not found"})

    def _send_download(self, code, data, ctype, filename):
        fname = str(filename or "download")
        ascii_name = fname.encode("ascii", "ignore").decode("ascii").strip()
        ascii_name = re.sub(r'[\\/\r\n"]+', "_", ascii_name) or "download"
        utf8_name = quote(fname, safe="")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition",
                         f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _serve_report_dir(self, run_dir, name, fmt):
        fmt = (fmt or "json").lower()
        if fmt not in ("json", "csv"):
            self._json(400, {"ok": False, "error": "format 仅支持 json 或 csv"})
            return
        run_dir = Path(run_dir)
        if not run_dir.is_dir():
            self._json(404, {"ok": False, "error": "运行目录不存在"})
            return
        try:
            report_mod.write_reports(run_dir)
        except Exception as e:
            self._json(500, {"ok": False, "error": mask_secrets(f"生成报告失败: {type(e).__name__}: {e}")})
            return
        fp = run_dir / ("report.json" if fmt == "json" else "report.csv")
        try:
            data = fp.read_bytes()
        except OSError:
            self._json(404, {"ok": False, "error": "报告不存在"})
            return
        safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", f"report_{name}.{fmt}")
        ctype = "application/json; charset=utf-8" if fmt == "json" else "text/csv; charset=utf-8"
        self._send_download(200, data, ctype, safe_name)

    def _serve_log_dir(self, run_dir, name):
        text = build_log_text(run_dir)
        if not text:
            self._json(404, {"ok": False, "error": "日志不存在"})
            return
        safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", f"log_{name}.txt")
        self._send_download(200, text.encode("utf-8"), "text/plain; charset=utf-8", safe_name)

    def _serve_job_log(self, job):
        text = build_log_text(job.out_dir) if job.out_dir.is_dir() else ""
        if not text:
            with job.lock:
                lines = list(job.logs)
            text = "\n".join(f"{x['seq']:06d} +{x['t']:7.2f}s {x['line']}" for x in lines)
        if not text:
            self._json(404, {"ok": False, "error": "日志为空"})
            return
        safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", f"log_{job.id}.txt")
        self._send_download(200, mask_secrets(text).encode("utf-8"),
                            "text/plain; charset=utf-8", safe_name)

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

    def _post_security_error(self):
        """本机控制台 POST 防护：拒绝跨站 Origin / 非本机 Host / 非 JSON 请求（防本地 CSRF）。"""
        host = (self.headers.get("Host") or "").strip().lower()
        if host:
            hh = host[1:].split("]")[0] if host.startswith("[") else host.split(":")[0]
            if hh not in ("127.0.0.1", "localhost", "::1"):
                return (403, "拒绝非本机 Host 的 POST 请求")
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            try:
                oh = (urlsplit(origin).hostname or "").lower()
            except Exception:
                oh = ""
            if oh not in ("127.0.0.1", "localhost", "::1"):
                return (403, "拒绝跨站 Origin 的 POST 请求")
        try:
            cl = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            cl = 0
        if cl > 0:
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json" and not ctype.endswith("+json"):
                return (415, "POST 请求必须使用 application/json")
        return None

    def do_POST(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        sec = self._post_security_error()
        if sec:
            self._json(sec[0], {"ok": False, "error": sec[1]})
            return
        try:
            body = self._read_json()
        except ValueError as e:
            self._json(400, {"ok": False, "error": str(e)})
            return
        try:
            from ..licensing.policy import is_license_enforcement_enabled
            _enforcing = is_license_enforcement_enabled()
        except Exception:
            _enforcing = False
        if _enforcing and path not in ("/api/license/activate", "/api/license/logout",
                                       "/api/presence"):
            _lic = _license_status_safe()
            if not _lic.get("ok"):
                self._json(403, {"ok": False,
                                 "error": "授权校验未通过，请先激活授权："
                                          + str(_lic.get("message") or _lic.get("status_label") or "未授权"),
                                 "license": _lic})
                return
        if path.startswith(("/api/login-manager", "/api/sync/", "/api/item-stats", "/api/lottery")):
            from . import full_windows_api
            if full_windows_api.handle_post(self, path, body):
                return
        if path == "/api/license/activate":
            code = body.get("code", "")
            if not isinstance(code, str):
                self._json(400, {"ok": False, "error": "授权码参数类型错误"})
                return
            try:
                res = _license_activate(code)
            except Exception as e:
                self._json(500, {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")})
                return
            self._json(200, res)
            return
        if path == "/api/license/logout":
            try:
                from ..licensing.license_store import clear_license
                clear_license()
                status = _license_status_safe()
            except Exception as e:
                self._json(500, {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")})
                return
            self._json(200, {"ok": True, "message": "已退出授权（已清除本机授权文件）", "license": status})
            return
        if path == "/api/spending-config":
            from ..daily import spending
            cur = spending.load_spending()
            incoming = body.get("config") if isinstance(body.get("config"), dict) else body
            merged = copy.deepcopy(cur)
            was_enabled = bool(cur.get("enabled"))
            # 仅接受允许字段，忽略未知字段；账本由服务端维护
            if "enabled" in incoming:
                merged["enabled"] = bool(incoming.get("enabled"))
            if body.get("risk_ack") or incoming.get("risk_ack"):
                merged["risk_ack"] = True
            if merged.get("enabled") and not was_enabled and not body.get("risk_ack") and not incoming.get("risk_ack"):
                self._json(400, {"ok": False, "error": "首次开启钻石消费许可需先确认中文风险提示（risk_ack=true）"})
                return
            for key in spending.SPEND_KEYS:
                if isinstance(incoming.get(key), dict):
                    src = incoming[key]
                    dst = merged.setdefault(key, {})
                    for k in list(dst.keys()):
                        if k in src:
                            dst[k] = spending._as_int(src.get(k))
            if not merged.get("enabled"):
                merged["risk_ack"] = False
            norm = spending.normalize_config(merged)
            try:
                saved = spending.save_spending(norm)
            except OSError as e:
                self._json(500, {"ok": False, "error": f"保存配置失败: {type(e).__name__}: {e}"})
                return
            resp = _spending_response()
            self._json(200, resp)
            return
        if path == "/api/spending-reset":
            from ..daily import spending
            try:
                saving = spending.reset_all()
            except OSError as e:
                self._json(500, {"ok": False, "error": f"恢复默认失败: {type(e).__name__}: {e}"})
                return
            self._json(200, _spending_response())
            return
        if path == "/api/game-view":
            incoming = body.get("config") if isinstance(body.get("config"), dict) else body
            try:
                pure_view.save_config(pure_view.normalize_config(incoming))
            except OSError as e:
                self._json(500, {"ok": False, "error": f"保存画面设置失败: {type(e).__name__}: {e}"})
                return
            self._json(200, _game_view_response())
            return
        if path == "/api/game-view/hide-floating":
            res = self.manager.quick_hide_floating()
            out = dict(res)
            out["ok"] = True
            self._json(200, out)
            return
        if path == "/api/auction-permit":
            from ..daily import auction_permit
            cur = auction_permit.load_permit()
            incoming = body.get("config") if isinstance(body.get("config"), dict) else body
            merged = copy.deepcopy(cur)
            was_enabled = bool(cur.get("enabled"))
            if "enabled" in incoming:
                merged["enabled"] = bool(incoming.get("enabled"))
            risk_ack = bool(body.get("risk_ack") or incoming.get("risk_ack"))
            if risk_ack:
                merged["risk_ack"] = True
            if isinstance(incoming.get("whitelist"), (list, str)):
                merged["whitelist"] = auction_permit._norm_whitelist(incoming.get("whitelist"))
            if isinstance(incoming.get("items"), list):
                merged["items"] = incoming.get("items")
            for k in ("max_unit_price", "daily_budget", "max_items", "max_bids_per_session",
                      "bid_interval_ms", "bid_interval_min_ms", "bid_interval_max_ms",
                      "start_early_ms", "preheat_lead_s", "protect_lead_ms",
                      "max_preheat_wait_s"):
                if k in incoming:
                    merged[k] = auction_permit._as_int(incoming.get(k))
            for k in ("allow_repeat_item", "bid_interval_random"):
                if k in incoming:
                    merged[k] = bool(incoming.get(k))
            for k in ("auction_time", "preheat_time"):
                if isinstance(incoming.get(k), str) and incoming.get(k).strip():
                    merged[k] = incoming.get(k).strip()
            if not merged.get("enabled"):
                merged["risk_ack"] = False
            norm = auction_permit.normalize_config(merged)
            if norm.get("enabled") and not was_enabled and not risk_ack:
                self._json(400, {"ok": False,
                                 "error": "首次开启拍卖许可需先确认中文风险提示（risk_ack=true）"})
                return
            if norm.get("enabled") and not norm.get("risk_ack"):
                self._json(400, {"ok": False,
                                 "error": "开启拍卖许可需先确认风险提示（risk_ack=true）"})
                return
            if norm.get("enabled") and auction_permit._as_int(norm.get("daily_budget"), 0) <= 0:
                self._json(400, {"ok": False,
                                 "error": "开启拍卖许可必须设置威望预算上限（单日最大威望 > 0）"})
                return
            if norm.get("enabled"):
                has_items = bool(norm.get("whitelist")) or any(
                    bool(it.get("enabled")) for it in (norm.get("items") or []))
                if not has_items:
                    self._json(400, {"ok": False,
                                     "error": "开启拍卖许可必须至少勾选一个真实道具档位（items 至少一项 enabled=true）"})
                    return
            try:
                auction_permit.save_permit(norm)
            except OSError as e:
                self._json(500, {"ok": False, "error": f"保存拍卖许可失败: {type(e).__name__}: {e}"})
                return
            self._json(200, _auction_permit_response())
            return
        if path == "/api/auction-permit/reset":
            from ..daily import auction_permit
            try:
                auction_permit.reset_all()
            except OSError as e:
                self._json(500, {"ok": False, "error": f"恢复默认失败: {type(e).__name__}: {e}"})
                return
            self._json(200, _auction_permit_response())
            return
        if path in ("/api/auction-console/preheat", "/api/auction-console/start",
                    "/api/auction-console/stop", "/api/auction-console/stop-all",
                    "/api/auction-console/reset"):
            mgr = getattr(self.manager, "auction_console", None)
            if mgr is None:
                self._json(500, {"ok": False, "error": "拍卖控制台初始化失败: " +
                                 str(getattr(self.manager, "auction_console_error", "未知错误"))})
                return
            try:
                if path.endswith("/preheat"):
                    lay = body.get("layout_cfg") if isinstance(body.get("layout_cfg"), dict) else None
                    if lay is None:
                        try:
                            lay = window_layout.load_layout()
                        except Exception:
                            lay = None
                    res = mgr.preheat_all(
                        mode=body.get("mode") or "real",
                        account_ids=body.get("account_ids") or None,
                        layout_cfg=lay, channel=body.get("channel") or None)
                elif path.endswith("/start"):
                    lay = body.get("layout_cfg") if isinstance(body.get("layout_cfg"), dict) else None
                    if lay is None:
                        try:
                            lay = window_layout.load_layout()
                        except Exception:
                            lay = None
                    res = mgr.start_all(
                        mode=body.get("mode") or "real",
                        account_ids=body.get("account_ids") or None,
                        layout_cfg=lay, channel=body.get("channel") or None)
                elif path.endswith("/stop"):
                    res = mgr.stop_window(window_id=body.get("window_id") or None,
                                          account_id=body.get("account_id") or None)
                elif path.endswith("/stop-all"):
                    res = mgr.stop_all()
                else:
                    res = mgr.reset()
                out = dict(res)
                out.setdefault("snapshot", mgr.snapshot())
                self._json(200, out)
            except Exception as e:
                self._json(500, {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")})
            return
        if path == "/api/more-settings":
            from ..daily import more_settings
            incoming = body.get("config") if isinstance(body.get("config"), dict) else body
            try:
                more_settings.save_settings(incoming)
            except (OSError, ValueError) as e:
                self._json(500, {"ok": False, "error": f"保存更多设置失败: {type(e).__name__}: {e}"})
                return
            try:
                from . import full_windows_api as _fwa
                _lm, _ss, _ls = _fwa._svc(self)
                _ad = more_settings.load_settings().get("auto_draw_cfg") or {}
                _ls.save_cfg({"accounts": _ad.get("accounts", 10),
                              "target": _ad.get("target_big", 1)})
            except Exception:
                pass
            _sync_scheduler_from_daily_settings(self.manager)
            resp = _more_settings_response(self)
            resp["message"] = ("已保存更多设置（写入 config.json 并同步窗口尺寸/定时时间；执行动作已接入真实执行层，"
                               "无法实机验证的项目已标注「未实机验证」）")
            self._json(200, resp)
            return
        if path == "/api/more-settings/reset":
            from ..daily import more_settings
            tab = str(body.get("tab") or "").strip()
            if tab not in more_settings.TAB_KEYS:
                self._json(400, {"ok": False, "error": f"未知设置标签: {tab or '(空)'}"})
                return
            try:
                more_settings.reset_tab(tab)
            except (OSError, ValueError) as e:
                self._json(500, {"ok": False, "error": f"恢复默认失败: {type(e).__name__}: {e}"})
                return
            _sync_scheduler_from_daily_settings(self.manager)
            resp = _more_settings_response(self)
            resp["message"] = f"已恢复「{tab}」页默认值"
            self._json(200, resp)
            return
        if path == "/api/more-settings/action":
            tab = str(body.get("tab") or "").strip()
            action = str(body.get("action") or "").strip()
            try:
                res = _handle_more_settings_action(self, body)
            except Exception as e:
                res = {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}"),
                       "message": f"执行失败：{type(e).__name__}: {e}"}
            res["ok"] = bool(res.get("ok"))
            res["tab"] = tab
            res["action"] = action
            self._json(200, res)
            return
        if path == "/api/game-speed":
            from .. import game_speed
            from . import full_windows_api as _fwa
            from . import live_actions as _la
            if not isinstance(body, dict) or "speed" not in body:
                self._json(400, {"ok": False, "error": "缺少 speed（1~150，1=还原）"})
                return
            try:
                _lm, _ss, _ls = _fwa._svc(self)
            except Exception:
                _ss = None
            try:
                res = _la.apply_speed(body.get("speed"), root=app_root(),
                                      manager=self.manager, sync_service=_ss)
                res["mode"] = "restore" if int(float(res.get("speed") or 1)) == 1 else "apply"
                self._json(200, res)
            except Exception as e:
                self._json(500, {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")})
            return
        if path == "/api/windows/close-all":
            from . import full_windows_api as _fwa
            try:
                _lm, _ss, _ls = _fwa._svc(self)
            except Exception:
                _ss = None
            job_res = self.manager.close_all_game_windows()
            sync_res = {"closed": 0, "errors": []}
            if _ss is not None:
                try:
                    sr = _ss.close_all()
                    if isinstance(sr, dict):
                        sync_res = {"closed": int(sr.get("closed") or 0),
                                    "errors": sr.get("errors") or [],
                                    "kept": int(sr.get("kept") or 0)}
                    else:
                        sync_res = {"closed": int(sr or 0), "errors": [], "kept": 0}
                except Exception as e:
                    sync_res = {"closed": 0, "errors": [f"{type(e).__name__}: {e}"]}
            closed = int(job_res.get("job_closed") or 0) + int(sync_res.get("closed") or 0)
            if closed <= 0:
                res = {"ok": False, "status": "no_windows", "closed": 0,
                       "job": job_res, "sync": sync_res,
                       "message": "当前没有可关闭的游戏窗口（任务窗口/批量打开窗口均未打开）"}
            else:
                res = {"ok": True, "status": "closed", "closed": closed,
                       "job": job_res, "sync": sync_res,
                       "message": (f"已请求关闭游戏窗口：任务 {job_res.get('job_closed', 0)} 个、"
                                   f"批量窗口 {sync_res.get('closed', 0)} 个"
                                   + ("（任务窗口将在步骤边界关闭）" if job_res.get("job_active") else ""))}
            self._json(200, res)
            return
        if path == "/api/window-layout":
            incoming = body.get("config") if isinstance(body.get("config"), dict) else body
            cfg = window_layout.normalize_layout(incoming)
            try:
                saved = window_layout.save_layout(cfg)
            except OSError as e:
                self._json(500, {"ok": False, "error": f"保存窗口布局失败: {type(e).__name__}: {e}"})
                return
            count = body.get("count") or 0
            self._json(200, _window_layout_response(count, saved))
            return
        if path == "/api/window-layout/apply":
            incoming = body.get("config") if isinstance(body.get("config"), dict) else None
            if incoming is not None:
                try:
                    cfg = window_layout.save_layout(window_layout.normalize_layout(incoming))
                except OSError as e:
                    self._json(500, {"ok": False, "error": f"保存窗口布局失败: {type(e).__name__}: {e}"})
                    return
            else:
                cfg = window_layout.load_layout()
            retile = bool(body.get("retile"))
            res = self.manager.apply_window_layout(cfg=cfg, retile=retile)
            out = dict(res)
            out["layout"] = cfg
            out["retile"] = retile
            self._json(200, out)
            return
        if path in ("/api/accounts", "/api/accounts/batch", "/api/accounts/import-links",
                    "/api/accounts/update", "/api/accounts/delete", "/api/accounts/delete-batch",
                    "/api/accounts/set-enabled", "/api/groups"):
            store = self.manager.account_store
            try:
                if path == "/api/accounts":
                    created = store.add_account(
                        body.get("link"), alias=body.get("alias") or "",
                        group=body.get("group") or DEFAULT_GROUP,
                        enabled=bool(body.get("enabled", True)), note=body.get("note") or "")
                    self._json(201, {"ok": True, "account": created, "groups": store.groups_summary(),
                                     "stats": store.stats()})
                    return
                if path == "/api/accounts/batch":
                    text = body.get("text")
                    if not isinstance(text, str) or not text.strip():
                        self._json(400, {"ok": False, "error": "请粘贴至少一行账号（每行链接或 别名|链接|分组）"})
                        return
                    res = store.batch_add(text, default_group=body.get("group") or DEFAULT_GROUP,
                                          default_note=body.get("note") or "")
                    res.update({"ok": True, "groups": store.groups_summary(), "stats": store.stats()})
                    self._json(200, res)
                    return
                if path == "/api/accounts/import-links":
                    text = body.get("text")
                    res = store.import_legacy_links(path=None if text is None else self.manager.links_path,
                                                    text=text)
                    res.update({"ok": True, "groups": store.groups_summary(), "stats": store.stats()})
                    self._json(200, res)
                    return
                if path == "/api/accounts/update":
                    aid = str(body.get("id") or "")
                    kw = {}
                    for k in ("alias", "group", "note", "link"):
                        if k in body:
                            kw[k] = body.get(k)
                    if "enabled" in body:
                        kw["enabled"] = bool(body.get("enabled"))
                    upd = store.update_account(aid, **kw)
                    self._json(200, {"ok": True, "account": upd, "groups": store.groups_summary(),
                                     "stats": store.stats()})
                    return
                if path == "/api/accounts/delete":
                    deleted = store.delete_account(str(body.get("id") or ""))
                    self._json(200, {"ok": True, "deleted": 1 if deleted else 0,
                                     "groups": store.groups_summary(), "stats": store.stats()})
                    return
                if path == "/api/accounts/delete-batch":
                    n = store.delete_accounts(body.get("ids") or [])
                    self._json(200, {"ok": True, "deleted": n, "groups": store.groups_summary(),
                                     "stats": store.stats()})
                    return
                if path == "/api/accounts/set-enabled":
                    n = store.set_enabled(body.get("ids") or [], bool(body.get("enabled", True)))
                    self._json(200, {"ok": True, "updated": n, "groups": store.groups_summary(),
                                     "stats": store.stats()})
                    return
                if path == "/api/groups":
                    action = str(body.get("action") or "").strip()
                    if action == "add":
                        g = store.add_group(body.get("name"))
                        msg = f"已新增分组「{g}」"
                    elif action == "rename":
                        g = store.rename_group(body.get("name"), body.get("new_name"))
                        msg = f"已重命名分组为「{g}」"
                    elif action == "delete":
                        moved = store.delete_group(body.get("name"))
                        msg = f"已删除分组，{moved} 个账号移回默认分组"
                    else:
                        self._json(400, {"ok": False, "error": "action 仅支持 add / rename / delete"})
                        return
                    self._json(200, {"ok": True, "message": msg, "groups": store.groups_summary(),
                                     "stats": store.stats()})
                    return
            except AccountStoreError as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            except Exception as e:
                self._json(500, {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")})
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
                self._json(400, {"ok": False, "error": "运行模式仅支持：试运行预览（dry_run）或真实运行（real）"})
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
                self._json(400, {"ok": False, "error": "浏览器仅支持内置浏览器（留空）或系统 Chrome（chrome）"})
                return
            headless = bool(body.get("headless", False))
            account_switch = bool(body.get("account_switch", True))
            raw_account_ids = body.get("account_ids")
            group = body.get("group")
            if mode == "dry_run" and not body.get("parallel") and not group and not raw_account_ids:
                # 演练可不选账号：走通用 dry-run 计划（不打开游戏、不伪造账号数据）
                use_parallel = False
            else:
                use_parallel = (raw_account_ids is not None) or bool(group) or bool(body.get("parallel"))
            if use_parallel and raw_account_ids is not None and not isinstance(raw_account_ids, list):
                self._json(400, {"ok": False, "error": "account_ids 必须是账号 id 数组"})
                return
            from .parallel import DEFAULT_CONCURRENCY, MAX_CONCURRENCY, concurrency_warning
            try:
                concurrency = int(body.get("concurrency", DEFAULT_CONCURRENCY)
                                  if body.get("concurrency") is not None else DEFAULT_CONCURRENCY)
            except (TypeError, ValueError):
                self._json(400, {"ok": False, "error": "并发数必须是整数"})
                return
            if concurrency < 1 or concurrency > MAX_CONCURRENCY:
                self._json(400, {"ok": False, "error": f"并发数需在 1~{MAX_CONCURRENCY} 之间"})
                return
            conc_warning = concurrency_warning(concurrency) if use_parallel else ""
            try:
                step_interval = float(body.get("step_interval_s", 0.0) or 0.0)
            except (TypeError, ValueError):
                self._json(400, {"ok": False, "error": "步骤间隔（秒）必须是数字"})
                return
            if step_interval < 0 or step_interval > 3600:
                self._json(400, {"ok": False, "error": "步骤间隔需在 0~3600 秒之间"})
                return
            try:
                entry_retries = int(body.get("entry_retries", 2))
            except (TypeError, ValueError):
                self._json(400, {"ok": False, "error": "入口失败重试次数必须是整数"})
                return
            if entry_retries < 0 or entry_retries > 10:
                self._json(400, {"ok": False, "error": "入口失败重试次数需在 0~10 之间"})
                return
            try:
                entry_retry_delay = float(body.get("entry_retry_delay_s", 5.0))
            except (TypeError, ValueError):
                self._json(400, {"ok": False, "error": "入口重试间隔（秒）必须是数字"})
                return
            if entry_retry_delay < 0 or entry_retry_delay > 600:
                self._json(400, {"ok": False, "error": "入口重试间隔需在 0~600 秒之间"})
                return
            if not use_parallel:
                links = read_links(self.manager.links_path) if self.manager.links_path.exists() else []
                if mode == "real" and not links:
                    self._json(400, {"ok": False, "error": "链接.txt 为空或不存在，请先填入账号链接并保存"})
                    return
            # 消费许可：钻石消费许可/独立拍卖许可（威望）在真实运行前需确认；总开关关闭时照常跳过
            from ..daily.daily_run import STEP_DEFS
            need_diamond, need_auction = _paid_permit_state(order)
            confirm_spend = bool(body.get("confirm_spend"))
            if mode == "real" and (need_diamond or need_auction) and not confirm_spend:
                parts = []
                if need_auction:
                    parts.append("拍卖（威望）")
                if need_diamond:
                    parts.append("钻石消费")
                self._json(400, {"ok": False,
                                 "error": ("运行前确认：所选" + "、".join(parts) +
                                           "步骤需先在确认弹窗核对消费项与上限（confirm_spend=true）")})
                return
            effective_confirm = bool(confirm_spend and (need_diamond or need_auction))
            if use_parallel:
                try:
                    accounts, disabled = self.manager.account_store.resolve_for_run(
                        account_ids=raw_account_ids if raw_account_ids is not None else None,
                        group=group if group else None, only_enabled=True)
                except AccountStoreError as e:
                    self._json(400, {"ok": False, "error": str(e)})
                    return
                if not accounts:
                    self._json(400, {"ok": False, "error": "所选账号为空或全部已停用，请先在账号管理启用账号"})
                    return
                try:
                    job = self.manager.create_parallel(
                        mode, order, accounts, headless=headless, channel=channel,
                        concurrency=concurrency, step_interval_s=step_interval,
                        entry_retries=entry_retries, entry_retry_delay_s=entry_retry_delay,
                        source="manual", confirm_spend=effective_confirm)
                except AccountLockError as e:
                    self._json(409, {"ok": False, "error": str(e)})
                    return
                except ValueError as e:
                    self._json(400, {"ok": False, "error": str(e)})
                    return
                except Exception as e:
                    self._json(500, {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")})
                    return
                self._json(201, {"ok": True, "job_id": job.id, "job": job.snapshot(since=0),
                                 "warning": conc_warning, "disabled_skipped": disabled,
                                 "accounts_total": len(accounts)})
                return
            try:
                job = self.manager.create(
                    mode, order, headless, channel, account_switch=account_switch,
                    step_interval_s=step_interval, entry_retries=entry_retries,
                    entry_retry_delay_s=entry_retry_delay, source="manual",
                    confirm_spend=effective_confirm)
            except RuntimeError as e:
                self._json(409, {"ok": False, "error": str(e)})
                return
            except Exception as e:
                self._json(500, {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")})
                return
            self._json(201, {"ok": True, "job_id": job.id, "job": job.snapshot(since=0)})
            return
        if path == "/api/schedule":
            cur = self.manager.scheduler.get_config()
            merged = dict(cur)
            for k in ("enabled", "times", "stop_time", "mode", "order", "headless", "channel",
                      "account_switch", "step_interval_s", "entry_retries", "entry_retry_delay_s"):
                if k in body:
                    merged[k] = body[k]
            if merged.get("order"):
                try:
                    from ..daily.daily_run import select_steps
                    select_steps(order=merged["order"])
                except Exception as e:
                    self._json(400, {"ok": False, "error": mask_secrets(f"步骤顺序非法: {e}")})
                    return
            try:
                sched_mod.validate_schedule(merged)
                self.manager.scheduler.set_config(merged)
            except ValueError as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            st = self.manager.scheduler.status()
            st["ok"] = True
            self._json(200, st)
            return
        if path == "/api/presence":
            self.manager.touch_client(geometry=body.get("geometry") if isinstance(body, dict) else None,
                                      app_window=bool(isinstance(body, dict) and body.get("app")))
            self._json(200, {"ok": True, "recent_clients": True})
            return
        if path.startswith("/api/job/"):
            tail = path[len("/api/job/"):].strip("/")
            parts = [unquote(p) for p in tail.split("/") if p]
            if len(parts) == 4 and parts[1] == "accounts" and parts[3] in (
                    "pause", "resume", "stop", "close_browser", "retry"):
                jid, aid, action = parts[0], parts[2], parts[3]
                job = self.manager.get(jid)
                if job is None:
                    self._json(404, {"ok": False, "error": "任务不存在"})
                    return
                if not hasattr(job, "get_account"):
                    self._json(404, {"ok": False, "error": "该任务不含账号级控制"})
                    return
                acc = job.get_account(aid)
                if acc is None:
                    self._json(404, {"ok": False, "error": "任务中不存在该账号"})
                    return
                if action == "pause":
                    ok = job.account_pause(aid)
                    self._json(200, {"ok": True, "requested": ok,
                                     "account": job.account_snapshot(aid, since=acc.next_seq)})
                    return
                if action == "resume":
                    ok = job.account_resume(aid)
                    self._json(200, {"ok": True, "requested": ok,
                                     "account": job.account_snapshot(aid, since=acc.next_seq)})
                    return
                if action == "stop":
                    ok = job.account_stop(aid)
                    self._json(200, {"ok": True, "requested": ok,
                                     "account": job.account_snapshot(aid, since=acc.next_seq)})
                    return
                if action == "close_browser":
                    ok = job.account_close_browser(aid)
                    self._json(200, {"ok": True, "requested": ok, "browser_open": acc.browser_open})
                    return
                # retry：为该账号创建单账号新任务（防顶号：原窗口关闭且账号不在运行中）
                acc.check_browser_alive()
                if acc.status in ("queued", "running", "paused"):
                    self._json(409, {"ok": False, "error": "该账号正在运行，请先停止后再重跑"})
                    return
                if acc.browser_open:
                    self._json(409, {"ok": False, "error": "该账号仍有打开的游戏窗口，请先关闭该账号窗口后再重跑（防顶号）"})
                    return
                try:
                    accounts, disabled = self.manager.account_store.resolve_for_run(
                        account_ids=[aid], only_enabled=True)
                except AccountStoreError as e:
                    self._json(400, {"ok": False, "error": str(e)})
                    return
                if not accounts:
                    self._json(400, {"ok": False, "error": f"账号「{acc.alias}」已停用或不存在，无法重跑"})
                    return
                need_diamond, need_auction = _paid_permit_state(job.order)
                confirm_retry = bool(body.get("confirm_spend"))
                if job.mode == "real" and (need_diamond or need_auction) and not confirm_retry:
                    parts = []
                    if need_auction:
                        parts.append("拍卖（威望）")
                    if need_diamond:
                        parts.append("钻石消费")
                    self._json(400, {"ok": False,
                                     "error": ("重跑前确认：所选" + "、".join(parts) +
                                               "步骤需在确认弹窗核对消费项与上限（confirm_spend=true）")})
                    return
                eff_confirm = bool(confirm_retry and (need_diamond or need_auction))
                try:
                    new_job = self.manager.create_parallel(
                        job.mode, job.order, accounts, headless=job.headless, channel=job.channel,
                        concurrency=1, step_interval_s=job.step_interval_s,
                        entry_retries=job.entry_retries,
                        entry_retry_delay_s=job.entry_retry_delay_s, source="retry",
                        keep_browser_open=job.keep_browser_open, confirm_spend=eff_confirm)
                except AccountLockError as e:
                    self._json(409, {"ok": False, "error": str(e)})
                    return
                except Exception as e:
                    self._json(500, {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")})
                    return
                self._json(201, {"ok": True, "job_id": new_job.id, "job": new_job.snapshot(since=0),
                                 "retry_of": {"job_id": job.id, "account_id": aid,
                                              "alias": acc.alias, "group": acc.group}})
                return
            if len(parts) == 2 and parts[1] in ("stop", "pause", "resume", "close_browser"):
                jid, action = parts
                job = self.manager.get(jid)
                if job is None:
                    self._json(404, {"ok": False, "error": "任务不存在"})
                    return
                if action == "stop":
                    ok = job.stop()
                    self._json(200, {"ok": True, "stop_requested": ok, "status": job.status})
                elif action == "pause":
                    ok = job.pause()
                    paused_now = bool(getattr(job, "paused", job.status == "paused"))
                    self._json(200, {"ok": True, "pause_requested": ok, "status": job.status,
                                     "paused": paused_now})
                elif action == "resume":
                    ok = job.resume()
                    paused_now = bool(getattr(job, "paused", job.status == "paused"))
                    self._json(200, {"ok": True, "resume_requested": ok, "status": job.status,
                                     "paused": paused_now})
                else:
                    ok = job.close_browser()
                    self._json(200, {"ok": True, "close_requested": ok,
                                     "browser_open": job.browser_open, "status": job.status})
                return
        self._json(404, {"ok": False, "error": "not found"})


def create_server(host="127.0.0.1", port=8760, root=None, links_path=None):
    root = Path(root).resolve() if root else app_root()
    links_path = Path(links_path).resolve() if links_path else (root / "链接.txt")
    # 先绑定端口再启动调度线程，避免端口被占用时遗留后台线程
    srv = ThreadingHTTPServer((host, int(port)), GuiHandler)
    srv.daemon_threads = True
    manager = JobManager(root, links_path)
    manager.start_scheduler()
    srv.manager = manager
    srv.root = root
    return srv


def _append_shell_log(msg):
    """windowed 桌面版无 stdout 时，把中文启动日志追加到 REPLICA_SHELL_LOG 文件。"""
    path = os.environ.get("REPLICA_SHELL_LOG", "").strip()
    if not path:
        return
    try:
        fp = Path(path)
        fp.parent.mkdir(parents=True, exist_ok=True)
        with open(fp, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except OSError:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m replica.gui", description="ReaDouLuo 本地控制台")
    ap.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，仅本机）")
    ap.add_argument("--port", type=int, default=8760, help="监听端口（默认 8760）")
    ap.add_argument("--no-browser", action="store_true", help="启动后不自动打开控制台窗口（调试用）")
    ap.add_argument("--desktop", action="store_true",
                    help="优先使用原生桌面窗口（pywebview + Windows WebView2；不可用时回退无浏览器界面的独立窗口）")
    ap.add_argument("--shell", choices=list(desktop.SHELL_MODES), default=None,
                    help="窗口外壳：auto（默认，原生→独立窗口）/desktop/app（不回退系统浏览器）")
    ap.add_argument("--app-shell", action="store_true",
                    help="强制以 Chromium/Chrome --app 独立窗口打开（跳过原生桌面窗口；兼容/测试）")
    ap.add_argument("--links", default=None, help="链接文件路径（默认 应用根目录/链接.txt）")
    ap.add_argument("--root", default=None, help="工作目录（默认应用根目录）")
    args = ap.parse_args(argv)
    try:
        app_root_dir = Path(args.root).resolve() if args.root else app_root()
    except Exception:
        app_root_dir = app_root()
    try:
        app_channel = "chrome" if (
            os.environ.get("REPLICA_DEFAULT_CHANNEL", "").strip().lower() == "chrome"
            or (app_root_dir / ".use_system_chrome").is_file()) else None
    except Exception:
        app_channel = None
    if args.shell:
        shell_mode = args.shell
    elif args.app_shell:
        shell_mode = "app"
    elif args.desktop:
        shell_mode = "desktop"
    else:
        shell_mode = desktop.normalize_shell_mode(os.environ.get(desktop.SHELL_ENV))

    def _say(msg):
        try:
            if sys.stdout is not None:
                print(msg, flush=True)
        except Exception:
            pass
        _append_shell_log(msg)

    def _show_shell_failure(res):
        res = res if isinstance(res, dict) else {}
        msg = str(res.get("message") or "").strip() or desktop.failure_message(
            reason=res.get("reason", ""), hint=res.get("hint", ""),
            app_error=res.get("error", ""))
        try:
            desktop.show_error_dialog(msg)
        except Exception:
            pass
        return 1

    # 启动校验：始终读取授权状态；未授权/过期/吊销/机器不匹配等中文提示，剩余 >15 天不打扰
    _startup_license = _license_status_safe()
    if _startup_license.get("status") == "dev_mode":
        _say(f"[授权] {_startup_license.get('status_label')}：{_startup_license.get('message')}")
    elif not _startup_license.get("ok"):
        _say(f"[授权] {_startup_license.get('status_label')}：{_startup_license.get('message')}")
        if _startup_license.get("detail"):
            _say(f"[授权] {_startup_license.get('detail')}")
        if _startup_license.get("machine_code"):
            _say(f"[授权] 本机机器码：{_startup_license.get('machine_code')}")
        _say("[授权] 可在主界面顶部横幅点击「去激活」，或进入 设置 → 授权 粘贴授权码激活")
    elif _startup_license.get("status") == "expiring":
        _say(f"[授权提醒] {_startup_license.get('message')}")

    connect_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    if args.port and probe_existing_console(connect_host, args.port):
        url = f"http://{connect_host}:{args.port}/"
        _say(f"[replica.gui] 检测到本地控制台已在运行，复用已有窗口: {url}")
        marker = app_root_dir / "open_verify" / ".gui_client_alive"
        fresh = False
        try:
            fresh = marker.is_file() and (time.time() - marker.stat().st_mtime) < 8.0
        except OSError:
            fresh = False
        if fresh:
            _say("[replica.gui] 已有控制台窗口在线，跳过重复启动")
            return 0
        res = desktop.launch_console_shell(url, app_root_dir, version=VERSION, channel=app_channel,
                                           log=_say, shell_mode=shell_mode)
        _say(f"[replica.gui] 复用已有服务；当前窗口模式：{desktop.mode_text(res.get('mode'))}")
        if not res.get("ok"):
            _say("[desktop] 未能打开桌面窗口，已取消系统浏览器回退")
            return _show_shell_failure(res)
        return 0

    try:
        srv = create_server(args.host, args.port, args.root, args.links)
    except OSError as e:
        _say(f"[replica.gui] 无法绑定 {args.host}:{args.port}：{e}"
             "（端口可能已被占用；请关闭占用进程或使用 --port 指定其他端口）")
        return 1
    host, port = srv.server_address[0], srv.server_address[1]
    url = f"http://{host if host not in ('0.0.0.0', '::') else '127.0.0.1'}:{port}/"
    # 后台线程提供本地服务，主线程运行原生窗口（pywebview/WinForms 需要主线程消息循环）
    serve_thread = threading.Thread(target=srv.serve_forever, name="replica-http", daemon=True)
    serve_thread.start()
    _say(f"[replica.gui] 本地控制台已启动: {url}")
    _say(f"[replica.gui] 链接文件: {srv.manager.links_path}")
    try:
        for _ in range(40):
            if probe_existing_console(connect_host, port, timeout=0.3):
                break
            time.sleep(0.1)
    except Exception:
        pass
    stopped = threading.Event()

    def _shutdown():
        if stopped.is_set():
            return
        stopped.set()
        try:
            srv.shutdown()
        except Exception:
            pass
        try:
            srv.server_close()
        except Exception:
            pass
        try:
            srv.manager.stop_scheduler()
        except Exception:
            pass

    if args.no_browser or os.environ.get("REPLICA_GUI_NO_BROWSER"):
        _say("[replica.gui] 已禁用自动打开窗口（--no-browser），仅本地服务运行")
        try:
            while serve_thread.is_alive():
                serve_thread.join(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            _shutdown()
        return 0

    # 优先原生桌面窗口（pywebview）→ 不可用时回退独立 app 窗口（无浏览器界面）；不再回退系统浏览器
    res = desktop.launch_console_shell(url, app_root_dir, version=VERSION, channel=app_channel,
                                       log=_say, shell_mode=shell_mode)
    if res.get("mode") == "desktop" and res.get("ok"):
        _say("[desktop] 原生桌面窗口已关闭，正在停止本地服务并退出")
        _shutdown()
        return 0
    if not res.get("ok"):
        _say("[desktop] 无可用桌面窗口，正在停止本地服务并退出")
        _shutdown()
        return _show_shell_failure(res)
    app_launched_at = time.time()
    seen_client = False
    try:
        while serve_thread.is_alive():
            serve_thread.join(0.5)
            if srv.manager.has_recent_client(max_age=3.0, use_file=True):
                seen_client = True
            if seen_client and not srv.manager.has_recent_client(max_age=15.0, use_file=True):
                _say("[app] 独立窗口已关闭（心跳超时），正在停止本地服务")
                break
            if not seen_client and (time.time() - app_launched_at) > 120.0:
                _say("[app] 独立窗口未在 120 秒内连接控制台，正在停止本地服务")
                break
    except KeyboardInterrupt:
        pass
    finally:
        _shutdown()
    return 0

if __name__ == "__main__":
    main()
