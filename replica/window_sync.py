"""斗罗大陆H5窗口同步器（原版 sync_panel.pye / sync_engine 复刻）。

- 账号列表复用现有账号库（account_store，真实链接），只显示已生成链接的账号
- 窗口列表：真实探测本机 9222~9460 CDP 端口（/json/version + /json/list）
- 启动选中账号游戏：复用 window_layout.launch_app_window（Chrome/Edge --app + 独立 profile + CDP 端口）
- 轻量模式：优先 game_launcher.exe / pywebview(WebView2)；不可用时自动降级 Edge/Chrome 并如实记录
- 同步：主控窗口键鼠/滚轮/剪贴板/技能经 CDP Input 注入从窗；主控徽标 overlay；ESC 低层钩子急停
  （低层键鼠/ESC 钩子仅 Windows；非 Windows / 未实机验证环境会在界面与日志如实标注）
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import cdp
from . import window_layout

SYNC_DEFAULT = {
    "light_mode": False,
    "x5game_path": "",
    "launcher_path": "",
    "width": 273,
    "height": 519,
    "keep_title": False,
    "remember_mode": False,
    "clipboard": True,
    "skills": True,
    "master_badge": True,
    "badge_text": "★ 主控 · 操作此窗口 ★",
}

HOOK_NOTE = "低层键鼠/ESC 钩子仅支持 Windows（当前环境或未实机验证时不可用，停止同步仍可用按钮）"
LAUNCH_NOTE = "轻量模式（WebView2/pywebview 或 game_launcher.exe）需 Windows 环境；缺失时自动降级 Edge/Chrome"


class _LoopThread:
    def __init__(self):
        self.loop = None
        self.thread = None
        self.ready = threading.Event()

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        def run():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            self.ready.set()
            self.loop.run_forever()
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        self.ready.wait(3)

    def submit(self, coro, timeout=60.0):
        self.start()
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return fut.result(timeout=timeout)

    def call_soon(self, coro):
        self.start()
        return asyncio.run_coroutine_threadsafe(coro, self.loop)


def normalize_config(raw=None):
    d = dict(SYNC_DEFAULT)
    if isinstance(raw, dict):
        for k in ("light_mode", "keep_title", "remember_mode", "clipboard", "skills", "master_badge"):
            if k in raw:
                d[k] = bool(raw[k])
        for k in ("x5game_path", "launcher_path", "badge_text"):
            if k in raw and raw[k] is not None:
                d[k] = str(raw[k]).strip()[:500]
        for k, lo, hi in (("width", 200, 2000), ("height", 300, 3000)):
            try:
                d[k] = max(lo, min(hi, int(raw.get(k, d[k]))))
            except (TypeError, ValueError):
                pass
    if not d["badge_text"]:
        d["badge_text"] = SYNC_DEFAULT["badge_text"]
    return d


def compute_launch_positions(count, width, height, work_area=None):
    """从左上角按 w+4 步进自动平铺，返回 (x, y) 列表。"""
    wa = work_area if isinstance(work_area, dict) else {}
    try:
        aw = int(wa.get("width") or wa.get("avail_w") or 1920)
        ah = int(wa.get("height") or wa.get("avail_h") or 1080)
        ax = int(wa.get("x") or 0)
        ay = int(wa.get("y") or 0)
    except (TypeError, ValueError):
        aw, ah, ax, ay = 1920, 1080, 0, 0
    cols = max(1, aw // max(1, int(width) + 4))
    rows = max(1, ah // max(1, int(height) + 4))
    out = []
    for i in range(max(0, int(count))):
        col = i % cols
        row = (i // cols) % rows
        out.append((ax + col * (int(width) + 4), ay + row * (int(height) + 4)))
    return out


def light_mode_decision(cfg, launcher_exists=False, pywebview_ok=False):
    """轻量模式决策：返回 (mode, note)；mode in launcher/pywebview/chrome。"""
    if not cfg.get("light_mode"):
        return "chrome", ""
    if launcher_exists:
        return "launcher", "使用 game_launcher.exe 轻量启动器"
    if pywebview_ok:
        return "pywebview", "使用 pywebview/WebView2 轻量启动器（未实机验证）"
    return "chrome", "轻量启动器不可用，已降级到 Edge/Chrome"


def _pywebview_available():
    try:
        import webview  # noqa: F401
        return True
    except Exception:
        return False


class SyncEngine:
    """窗口同步会话（CDP 注入 + Windows 低层钩子）。"""

    def __init__(self, log=None):
        self.log_cb = log or (lambda m: None)
        self.running = False
        self.master_port = None
        self.slave_ports = []
        self.options = {}
        self.master_title = ""
        self.badge_html = ""
        self._loop = _LoopThread()
        self._pw = None
        self._browsers = {}
        self._pages = {}
        self._sessions = {}
        self._tasks = set()
        self._hook_thread = None
        self._hook_stop = threading.Event()
        self._hook_available = False
        self._master_geo = {"x": 0, "y": 0, "w": 273, "h": 519}
        self._clipboard_text = ""
        self._lock = threading.RLock()
        self._last_log = []

    def log(self, msg):
        line = f"[同步] {msg}"
        self._last_log.append(line)
        self._last_log = self._last_log[-200:]
        try:
            self.log_cb(line)
        except Exception:
            pass

    def status(self):
        with self._lock:
            return {
                "running": bool(self.running),
                "master_port": self.master_port,
                "slave_ports": list(self.slave_ports),
                "options": dict(self.options),
                "hook_available": bool(self._hook_available),
                "hook_supported": sys.platform.startswith("win"),
                "log": list(self._last_log[-80:]),
                "note": HOOK_NOTE if not self._hook_available else "",
            }

    # ── CDP attach ──
    async def _attach_all(self, master_port, slave_ports, options):
        from playwright.async_api import async_playwright
        self._pw = await async_playwright().start()
        for port in [master_port] + list(slave_ports):
            try:
                browser = await self._pw.chromium.connect_over_cdp(
                    f"http://127.0.0.1:{int(port)}", timeout=15000)
                page = None
                for ctx in browser.contexts:
                    for pg in ctx.pages:
                        try:
                            u = pg.url or ""
                        except Exception:
                            u = ""
                        if u.startswith(("http://", "https://")):
                            page = pg
                            break
                    if page is not None:
                        break
                if page is None:
                    raise RuntimeError("未找到游戏页面")
                sess = await page.context.new_cdp_session(page)
                self._browsers[port] = browser
                self._pages[port] = page
                self._sessions[port] = sess
            except Exception as e:
                self.log(f"连接端口 {port} 失败：{type(e).__name__}: {e}")
        if master_port not in self._pages:
            raise RuntimeError(f"主控窗口端口 {master_port} 连接失败")
        mp = self._pages[master_port]
        try:
            self.master_title = await mp.title()
            geo = await mp.evaluate("() => ({x: window.screenX, y: window.screenY, w: window.innerWidth, h: window.innerHeight})")
            if isinstance(geo, dict):
                self._master_geo = {"x": int(geo.get("x") or 0), "y": int(geo.get("y") or 0),
                                    "w": int(geo.get("w") or 273), "h": int(geo.get("h") or 519)}
        except Exception:
            self.master_title = ""
        if options.get("master_badge"):
            self.badge_html = f"""
<div id="xl-sync-master-badge" style="position:fixed;z-index:2147483647;top:0;left:50%;transform:translateX(-50%);
background:#7C83FD;color:#fff;font:700 13px 'Microsoft YaHei UI',sans-serif;padding:5px 18px;
border-radius:0 0 10px 10px;pointer-events:none;box-shadow:0 2px 8px rgba(0,0,0,.25);">{options.get('badge_text')}</div>"""
            try:
                await mp.evaluate("(html) => { let old=document.getElementById('xl-sync-master-mount'); if(old) old.remove(); const w=document.createElement('div'); w.id='xl-sync-master-mount'; w.innerHTML=html; document.documentElement.appendChild(w.firstElementChild); }", self.badge_html)
            except Exception as e:
                self.log(f"主控徽标注入失败：{e}")

    async def _detach_all(self):
        for port in list(self._pages.keys()):
            try:
                if port == self.master_port:
                    await self._pages[port].evaluate("() => { const e=document.getElementById('xl-sync-master-badge'); if(e) e.remove(); }")
            except Exception:
                pass
            try:
                await self._sessions.get(port).detach()
            except Exception:
                pass
        for port, br in list(self._browsers.items()):
            try:
                await br.close()
            except Exception:
                pass
        self._browsers.clear()
        self._pages.clear()
        self._sessions.clear()
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None

    def start(self, master_port, slave_ports, options=None):
        with self._lock:
            if self.running:
                raise ValueError("同步已在运行")
            opts = {
                "clipboard": True, "skills": True, "master_badge": True,
                "badge_text": SYNC_DEFAULT["badge_text"],
            }
            if isinstance(options, dict):
                for k in ("clipboard", "skills", "master_badge"):
                    if k in options:
                        opts[k] = bool(options[k])
                if options.get("badge_text"):
                    opts["badge_text"] = str(options["badge_text"])
            self.options = opts
            self.master_port = int(master_port)
            self.slave_ports = [int(p) for p in (slave_ports or []) if int(p) != int(master_port)]
            if not self.slave_ports:
                raise ValueError("请至少勾选一个跟随窗口")
            self._last_log = []
            self.log(f"开始同步：主控端口 {self.master_port}，跟随窗口 {self.slave_ports}（未实机验证：需真实游戏窗口观察注入效果）")
            try:
                self._loop.submit(self._attach_all(self.master_port, self.slave_ports, opts), timeout=30)
            except Exception:
                # 连接部分窗口后失败时回收 Playwright 驱动与已建立的 CDP 连接，避免进程/句柄泄漏
                try:
                    self._loop.submit(self._detach_all(), timeout=15)
                except Exception:
                    pass
                self.master_port = None
                self.slave_ports = []
                raise
            self.running = True
            self._hook_available = False
            self._hook_stop.clear()
            if sys.platform.startswith("win"):
                self._hook_thread = threading.Thread(target=self._win_hook_loop, daemon=True)
                self._hook_thread.start()
            else:
                self.log(HOOK_NOTE)
            return self.status()

    def stop(self, reason="手动停止"):
        with self._lock:
            if not self.running:
                return self.status()
            self.running = False
            self._hook_stop.set()
        self.log(f"停止同步：{reason}")
        try:
            self._loop.submit(self._detach_all(), timeout=15)
        except Exception:
            pass
        return self.status()

    # ── event dispatch (runs on loop thread) ──
    def _emit_event(self, coro):
        if not self.running:
            return
        try:
            self._loop.call_soon(coro)
        except Exception:
            pass

    async def _send_key(self, ev_type, vk, key_name, code, modifiers=0):
        for port in self.slave_ports:
            sess = self._sessions.get(port)
            if sess is None:
                continue
            try:
                await sess.send("Input.dispatchKeyEvent", {
                    "type": ev_type, "windowsVirtualKeyCode": int(vk),
                    "nativeVirtualKeyCode": int(vk), "key": key_name or "",
                    "code": code or "", "modifiers": int(modifiers),
                })
            except Exception:
                pass

    async def _send_mouse(self, ev_type, x, y, button="left", clicks=1, delta=None):
        for port in self.slave_ports:
            sess = self._sessions.get(port)
            if sess is None:
                continue
            try:
                params = {"type": ev_type, "x": float(x), "y": float(y),
                          "button": button if ev_type != "mouseMoved" else "none",
                          "clickCount": int(clicks)}
                if delta:
                    params["deltaX"] = float(delta[0])
                    params["deltaY"] = float(delta[1])
                await sess.send("Input.dispatchMouseEvent", params)
            except Exception:
                pass

    async def _push_clipboard(self, text):
        if not text:
            return
        self._clipboard_text = text
        for port in self.slave_ports:
            page = self._pages.get(port)
            if page is None:
                continue
            try:
                await page.evaluate("(t) => navigator.clipboard && navigator.clipboard.writeText(t).catch(()=>{})", text)
            except Exception:
                pass

    # ── Windows low-level hooks ──
    def _win_hook_loop(self):
        try:
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
            WM_KEYDOWN, WM_KEYUP = 0x0100, 0x0101
            WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0104, 0x0105
            WM_MOUSEMOVE = 0x0200
            WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0201, 0x0202
            WM_RBUTTONDOWN, WM_RBUTTONUP = 0x0204, 0x0205
            WM_MOUSEWHEEL = 0x020A
            VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
            VK_ESCAPE = 0x1B
            VK_C, VK_V = 0x43, 0x56

            def fg_matches_master():
                hwnd = user32.GetForegroundWindow()
                if not hwnd:
                    return False
                buf = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(hwnd, buf, 512)
                title = buf.value or ""
                if not self.master_title:
                    return True
                return title == self.master_title or title.startswith(self.master_title) or "主控" in title

            def read_clipboard():
                try:
                    if not user32.OpenClipboard(0):
                        return ""
                    try:
                        CF_UNICODETEXT = 13
                        h = user32.GetClipboardData(CF_UNICODETEXT)
                        if not h:
                            return ""
                        ptr = kernel32.GlobalLock(h)
                        if not ptr:
                            return ""
                        try:
                            return ctypes.wstring_at(ptr)
                        finally:
                            kernel32.GlobalUnlock(h)
                    finally:
                        user32.CloseClipboard()
                except Exception:
                    return ""

            def emit_key(vk, up):
                self._emit_event(self._dispatch_key_win(vk, up))

            class KBD(ctypes.Structure):
                _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                            ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                            ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG))]

            class MS(ctypes.Structure):
                _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                            ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                            ("time", wintypes.DWORD),
                            ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG))]

            def kb_proc(code, wparam, lparam):
                try:
                    if code >= 0:
                        info = ctypes.cast(lparam, ctypes.POINTER(KBD)).contents
                        vk = int(info.vkCode)
                        if vk == VK_ESCAPE and wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                            # 低层钩子回调中不能同步等待 CDP 断开，异步停止避免冻结系统键鼠输入
                            threading.Thread(target=self.stop, args=("ESC 急停",), daemon=True).start()
                            return 1
                        if fg_matches_master() and wparam in (WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP):
                            up = wparam in (WM_KEYUP, WM_SYSKEYUP)
                            if vk not in (VK_CONTROL, VK_SHIFT, VK_MENU):
                                if self.options.get("clipboard") and vk == VK_C and not up:
                                    def later_copy():
                                        time.sleep(0.12)
                                        txt = read_clipboard()
                                        if txt:
                                            self._emit_event(self._push_clipboard(txt))
                                    threading.Thread(target=later_copy, daemon=True).start()
                                if self.options.get("skills") or vk not in range(0x31, 0x3A):
                                    emit_key(vk, up)
                except Exception:
                    pass
                return user32.CallNextHookEx(None, code, wparam, lparam)

            def ms_proc(code, wparam, lparam):
                try:
                    if code >= 0 and fg_matches_master():
                        info = ctypes.cast(lparam, ctypes.POINTER(MS)).contents
                        mx, my = int(info.dx), int(info.dy)
                        x = mx - self._master_geo.get("x", 0)
                        y = my - self._master_geo.get("y", 0)
                        if wparam == WM_MOUSEMOVE:
                            self._emit_event(self._send_mouse("mouseMoved", x, y))
                        elif wparam in (WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONDOWN, WM_RBUTTONUP):
                            btn = "left" if wparam in (WM_LBUTTONDOWN, WM_LBUTTONUP) else "right"
                            kind = "mousePressed" if wparam in (WM_LBUTTONDOWN, WM_RBUTTONDOWN) else "mouseReleased"
                            self._emit_event(self._send_mouse(kind, x, y, button=btn))
                        elif wparam == WM_MOUSEWHEEL:
                            delta = ctypes.c_short((int(info.mouseData) >> 16) & 0xFFFF).value
                            self._emit_event(self._send_mouse("mouseWheel", x, y, delta=(0, -delta / 120.0)))
                except Exception:
                    pass
                return user32.CallNextHookEx(None, code, wparam, lparam)

            kproc = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)(kb_proc)
            mproc = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)(ms_proc)
            hk = user32.SetWindowsHookExW(WH_KEYBOARD_LL, kproc, kernel32.GetModuleHandleW(None), 0)
            hm = user32.SetWindowsHookExW(WH_MOUSE_LL, mproc, kernel32.GetModuleHandleW(None), 0)
            if not hk:
                self.log("ESC/键盘低层钩子注册失败（未实机验证）")
                return
            self._hook_available = True
            self.log("ESC 急停与键鼠低层钩子已启用（Windows，未实机验证）")
            msg = wintypes.MSG()
            while not self._hook_stop.is_set() and self.running:
                if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                else:
                    time.sleep(0.01)
            try:
                user32.UnhookWindowsHookEx(hk)
                if hm:
                    user32.UnhookWindowsHookEx(hm)
            except Exception:
                pass
        except Exception as e:
            self.log(f"低层钩子不可用（未实机验证）：{type(e).__name__}: {e}")

    async def _dispatch_key_win(self, vk, up):
        try:
            from . import window_sync_keys as _keys
            key_name, code = _keys.vk_name(vk)
        except Exception:
            key_name, code = "", ""
        mods = 0
        try:
            u = ctypes.windll.user32
            if u.GetAsyncKeyState(0x11) & 0x8000:
                mods |= 2
            if u.GetAsyncKeyState(0x10) & 0x8000:
                mods |= 8
            if u.GetAsyncKeyState(0x12) & 0x8000:
                mods |= 1
        except Exception:
            pass
        await self._send_key("keyUp" if up else "rawKeyDown", vk, key_name, code, mods)


class SyncService:
    """窗口同步器窗口后端：配置/窗口扫描/启动/关闭/同步控制。"""

    def __init__(self, root, account_store):
        self.root = Path(root)
        self.account_store = account_store
        self.cfg_path = self.root / "sync_config.json"
        self.out_dir = self.root / "open_verify" / "sync_windows"
        self.lock = threading.RLock()
        self.cfg = self._load_cfg()
        self.logs = []
        self._loop = _LoopThread()
        self.handles = {}      # account_id -> handle dict
        self.launched = {}     # account_id -> {alias, port, pid, launched_at, mode}
        self.engine = SyncEngine(log=self.log)
        self.last_windows = []

    def _load_cfg(self):
        try:
            raw = json.loads(self.cfg_path.read_text(encoding="utf-8"))
            return normalize_config(raw)
        except Exception:
            return dict(SYNC_DEFAULT)

    def save_cfg(self, raw):
        with self.lock:
            cur = normalize_config({**self.cfg, **(raw or {})})
            self.cfg = cur
            try:
                self.cfg_path.write_text(json.dumps(cur, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
            except OSError as e:
                self.log(f"保存同步器配置失败：{e}")
            return dict(cur)

    def log(self, msg):
        with self.lock:
            self.logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")
            self.logs = self.logs[-300:]

    def _accounts_view(self, group=None):
        try:
            items = self.account_store.list_accounts(group=group if group and group != "all" else None)
        except Exception:
            items = []
        out = []
        for a in items:
            out.append({
                "id": a.get("id"), "alias": a.get("alias") or a.get("id"),
                "group": a.get("group") or "默认分组", "enabled": bool(a.get("enabled", True)),
                "note": a.get("note") or "", "link_masked": a.get("link_masked") or "",
                "has_link": bool(a.get("has_link", True)),
            })
        return out

    def refresh_windows(self):
        rows = cdp.scan_game_pages()
        with self.lock:
            for i, r in enumerate(rows, 1):
                r["index"] = i
                info = None
                for lid, meta in self.launched.items():
                    if meta.get("port") == r["port"]:
                        info = meta
                        break
                r["account"] = info.get("alias") if info else ""
                r["pid"] = info.get("pid") if info else r.get("pid", 0)
            self.last_windows = rows
        return rows

    def state(self, group=None):
        try:
            groups = self.account_store.groups_summary()
        except Exception:
            groups = []
        try:
            screen = window_layout.detect_work_area()
        except Exception:
            screen = {"width": 0, "height": 0}
        return {
            "ok": True,
            "title": "斗罗大陆H5窗口同步器",
            "size": {"w": 900, "h": 700},
            "screen": {"w": screen.get("width") or 0, "h": screen.get("height") or 0},
            "config": dict(self.cfg),
            "accounts": self._accounts_view(group),
            "groups": groups,
            "windows": list(self.last_windows),
            "launched": {k: dict(v) for k, v in self.launched.items()},
            "sync": self.engine.status(),
            "logs": list(self.logs[-120:]),
            "hook_supported": sys.platform.startswith("win"),
            "notes": [HOOK_NOTE, LAUNCH_NOTE, "同步注入与轻量模式均需在真实游戏窗口上实机验证"],
        }

    # ── launch / close ──
    async def _launch_one(self, acc, x, y, w, h, mode, cfg, out_dir, title):
        if mode == "launcher":
            proc = subprocess.Popen([cfg["launcher_path"], acc["link"]],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"app_mode": False, "proc": proc, "launched_mode": "launcher", "cdp_port": None}
        if mode == "pywebview":
            proc = subprocess.Popen(
                [sys.executable, "-m", "replica.pywebview_launcher", acc["link"], title,
                 str(w), str(h), str(x), str(y)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"app_mode": False, "proc": proc, "launched_mode": "pywebview", "cdp_port": None}
        from playwright.async_api import async_playwright
        pw = await async_playwright().start()
        try:
            handle = await window_layout.launch_app_window(
                pw, acc["link"], out_dir, w, h, x, y,
                log=lambda m: self.log(str(m)))
            handle["launched_mode"] = "chrome"
            handle["_pw_keep"] = pw
            if not cfg.get("keep_title"):
                try:
                    await handle["page"].evaluate("(t) => { try { document.title = t; } catch(e) {} }", title)
                except Exception:
                    pass
            return handle
        except Exception:
            try:
                await pw.stop()
            except Exception:
                pass
            raise

    def launch_accounts(self, account_ids=None, group=None, overrides=None):
        raw = dict(self.cfg)
        if isinstance(overrides, dict):
            for k in SYNC_DEFAULT:
                if k in overrides:
                    raw[k] = overrides[k]
        cfg = normalize_config(raw)
        if overrides and cfg.get("remember_mode"):
            self.save_cfg(cfg)
        else:
            self.cfg = cfg
        explicit_empty = (account_ids is not None and not list(account_ids)
                          and not (group and group != "all"))
        if explicit_empty:
            raise ValueError("未勾选任何账号：请先在账号列表勾选要打开的账号")
        try:
            accounts, disabled = self.account_store.resolve_for_run(
                account_ids=account_ids if account_ids else None,
                group=group if group and group != "all" else None,
                only_enabled=False)
        except Exception as e:
            raise ValueError(str(e))
        use_layout = bool(overrides.get("use_layout"))
        if use_layout:
            # 主窗口「批量打开勾选」：只打开启用账号，尺寸与平铺读取窗口布局/日常设置
            accounts = [a for a in accounts if a.get("enabled", True)]
            if not accounts:
                raise ValueError("所选账号全部已停用，请先在账号管理启用账号")
        if not accounts:
            raise ValueError("没有选中可启动的账号（账号需已生成链接）")
        missing_links = [str(a.get("alias") or a.get("id")) for a in accounts if not a.get("link")]
        if missing_links:
            raise ValueError("所选账号缺少链接（未登录链接）：" + "、".join(missing_links[:4]))
        try:
            wa = window_layout.detect_work_area()
        except Exception:
            wa = {"width": 1920, "height": 1080}
        layout_used = None
        if use_layout:
            layout_cfg = window_layout.load_layout()
            layout_used = layout_cfg
            w, h = window_layout.effective_size(layout_cfg)
            cfg["width"], cfg["height"] = w, h
            entries = window_layout.layout_for_accounts(
                len(accounts), layout_cfg, wa, keys=[a.get("id") for a in accounts])
            positions = [(int(e["x"]), int(e["y"])) for e in entries]
        else:
            positions = compute_launch_positions(len(accounts), cfg["width"], cfg["height"], wa)
        launcher_exists = bool(cfg.get("launcher_path") and Path(cfg["launcher_path"]).is_file())
        mode, note = light_mode_decision(cfg, launcher_exists=launcher_exists,
                                         pywebview_ok=_pywebview_available())
        if note:
            self.log(note)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        results = []
        self.log(f"启动选中账号游戏：{len(accounts)} 个，模式={mode}，窗口 {cfg['width']}×{cfg['height']}，未更改标题名={cfg.get('keep_title')}")
        for acc, (x, y) in zip(accounts, positions):
            try:
                handle = self._loop.submit(
                    self._launch_one(acc, x, y, cfg["width"], cfg["height"], mode, cfg,
                                     self.out_dir, acc["alias"]), timeout=60)
                with self.lock:
                    self.handles[acc["id"]] = handle
                    port = handle.get("cdp_port")
                    pid = (handle.get("proc").pid if handle.get("proc") is not None else 0)
                    self.launched[acc["id"]] = {
                        "alias": acc["alias"], "port": port, "pid": pid,
                        "mode": handle.get("launched_mode") or mode,
                        "pos": [x, y], "size": [cfg["width"], cfg["height"]],
                        "launched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "cdp_available": bool(port),
                    }
                self.log(f"已启动「{acc['alias']}」({x},{y}) {cfg['width']}×{cfg['height']}"
                         + (f" CDP:{port}" if port else " 无 CDP（轻量模式同步注入未实机验证）"))
                results.append({"account_id": acc["id"], "alias": acc["alias"], "ok": True,
                                "port": port, "pid": pid, "mode": handle.get("launched_mode") or mode})
            except Exception as e:
                self.log(f"启动「{acc['alias']}」失败：{type(e).__name__}: {e}")
                results.append({"account_id": acc["id"], "alias": acc["alias"], "ok": False,
                                "error": f"{type(e).__name__}: {e}"})
        ok_count = sum(1 for r in results if r.get("ok"))
        err_count = len(results) - ok_count
        message = (f"已打开 {ok_count}/{len(results)} 个勾选账号窗口（{cfg['width']}×{cfg['height']}，游戏内登录/进入状态未实机验证）"
                   if ok_count else
                   "批量打开失败：" + "；".join(r.get("error", "未知错误") for r in results[:3]))
        return {"ok": ok_count > 0, "mode": mode, "note": note,
                "message": message,
                "layout": layout_used,
                "results": results, "windows": self.refresh_windows()}

    def apply_layout(self, cfg=None):
        """把窗口尺寸/位置应用到同步器启动的已打开窗口（保留各自位置或重排）。"""
        if not self.handles:
            return {"ok": False, "applied": 0, "total_open": 0,
                    "error": "当前没有由同步器/主窗口打开的游戏窗口"}
        layout_cfg = window_layout.normalize_layout(cfg if cfg is not None else window_layout.load_layout())
        try:
            wa = window_layout.detect_work_area(layout_cfg)
        except Exception:
            wa = {"width": 1920, "height": 1080}
        with self.lock:
            items = list(self.handles.items())
        w, h = window_layout.effective_size(layout_cfg)
        results, applied, errors = [], 0, []
        for aid, handle in items:
            m = handle.get("metrics") or {}
            meta = (self.launched.get(aid) or {})
            pos = meta.get("pos") or [int(layout_cfg.get("margin", 16)), int(layout_cfg.get("margin", 16))]
            x = m.get("x") if isinstance(m.get("x"), (int, float)) else pos[0]
            y = m.get("y") if isinstance(m.get("y"), (int, float)) else pos[1]
            try:
                r = self._loop.submit(
                    window_layout.apply_bounds_to_handle(
                        handle, x, y, w, h, log=lambda m: self.log(str(m))), timeout=25)
                if r.get("ok"):
                    applied += 1
                    meta["size"] = [w, h]
                    self.launched[aid] = meta
                elif r.get("error"):
                    errors.append(str(r.get("error")))
                results.append({"account_id": aid, "ok": bool(r.get("ok")),
                                "error": r.get("error", "")})
            except Exception as e:
                errors.append(f"{type(e).__name__}: {e}")
                results.append({"account_id": aid, "ok": False, "error": str(e)})
        ok = applied > 0
        return {"ok": ok, "applied": applied, "total_open": len(items),
                "windows": results, "errors": errors[:5],
                "message": (f"已把 {w}×{h} 应用到 {applied}/{len(items)} 个已打开窗口（保留原位置；未实机验证）"
                            if ok else
                            "应用窗口大小失败：" + ("；".join(errors[:2]) or "窗口无响应或已关闭"))}

    def close_all(self):
        closed = 0
        with self.lock:
            items = list(self.handles.items())
            self.handles = {}
            self.launched = {}
        for aid, h in items:
            try:
                self._loop.submit(self._close_handle(h), timeout=15)
                closed += 1
            except Exception:
                pass
        # 关闭非本管理器启动但仍在 9222~9460 的游戏窗口
        for row in cdp.scan_game_pages():
            try:
                if self._loop.submit(self._close_port(row["port"]), timeout=10):
                    closed += 1
            except Exception:
                pass
        self.log(f"关闭所有游戏：已处理 {closed} 个窗口")
        return closed

    async def _close_handle(self, h):
        try:
            await window_layout.close_browser_handle(h)
        except Exception:
            pass
        proc = h.get("proc")
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except Exception:
                        proc.kill()
            except Exception:
                pass
        try:
            pw = h.get("_pw_keep")
            if pw is not None:
                await pw.stop()
        except Exception:
            pass

    async def _close_port(self, port):
        from playwright.async_api import async_playwright
        pw = await async_playwright().start()
        try:
            browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{int(port)}", timeout=6000)
            page = None
            for ctx in browser.contexts:
                for pg in ctx.pages:
                    u = pg.url or ""
                    if u.startswith(("http://", "https://")):
                        page = pg
                        break
                if page is not None:
                    break
            if page is None:
                return False
            try:
                if "127.0.0.1:8760" in (page.url or ""):
                    return False
            except Exception:
                pass
            # 通过 CDP Browser.close 关闭窗口；若连接失败则返回 False
            try:
                sess = await page.context.new_cdp_session(page)
                await sess.send("Browser.close")
                return True
            except Exception:
                return False
        except Exception:
            return False
        finally:
            try:
                await pw.stop()
            except Exception:
                pass

    # ── sync control ──
    def start_sync(self, master_port, slave_ports, options=None):
        st = self.engine.start(master_port, slave_ports, options)
        self.log(f"启动同步：主控 {master_port}，跟随 {slave_ports}")
        return st

    def stop_sync(self, reason="手动停止"):
        st = self.engine.stop(reason)
        self.log(f"停止同步：{reason}")
        return st


def self_test():
    import tempfile
    details, ok = [], True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append("PASS " + msg)
        else:
            ok = False
            details.append("FAIL " + msg)

    d = normalize_config({"width": 100, "height": 99999, "light_mode": True, "keep_title": True,
                          "clipboard": False})
    check(d["width"] == 200 and d["height"] == 3000 and d["light_mode"]
          and d["keep_title"] and d["clipboard"] is False,
          "同步器配置范围夹紧（宽 200~2000 / 高 300~3000）与布尔项")
    pos = compute_launch_positions(4, 273, 519, {"width": 1920, "height": 1080, "x": 0, "y": 0})
    check(pos == [(0, 0), (277, 0), (554, 0), (831, 0)], "273×519 窗口按 w+4 从左上平铺")
    mode, note = light_mode_decision({"light_mode": True}, launcher_exists=False, pywebview_ok=False)
    check(mode == "chrome" and "降级" in note,
          "轻量模式缺失启动器时降级 Edge/Chrome 并如实提示")
    mode2, _ = light_mode_decision({"light_mode": True}, launcher_exists=True)
    mode3, _ = light_mode_decision({"light_mode": True}, pywebview_ok=True)
    mode4, _ = light_mode_decision({"light_mode": False})
    check(mode2 == "launcher" and mode3 == "pywebview" and mode4 == "chrome",
          "轻量模式优先级：game_launcher.exe → pywebview/WebView2 → Edge/Chrome")
    net = ("  TCP    127.0.0.1:9222         0.0.0.0:0              LISTENING       1234\n"
           "  TCP    0.0.0.0:9555           0.0.0.0:0              LISTENING       1\n")
    check(cdp.parse_ports_from_netstat(net) == {9222: 1234}, "CDP 端口解析只取 9222~9460 监听端口")
    with tempfile.TemporaryDirectory() as td:
        from .account_store import AccountStore
        store = AccountStore(root=Path(td))
        store.add_account("https://7tu7tu.com/dldl?gid=1&pid=2&token=ABC&imei=", alias="测试号")
        svc = SyncService(td, store)
        st = svc.state()
        check(st["size"] == {"w": 900, "h": 700} and len(st["accounts"]) == 1
              and st["accounts"][0]["alias"] == "测试号"
              and st["sync"]["running"] is False,
              "同步器状态：900×700 / 账号复用现有账号库 / 未运行")
        saved = svc.save_cfg({"light_mode": True, "width": 300, "height": 600})
        svc2 = SyncService(td, store)
        check(saved["light_mode"] and svc2.cfg["width"] == 300 and svc2.cfg["height"] == 600,
              "同步器启动方式/窗口宽高持久化")
        try:
            svc.start_sync(None, [])
            check(False, "缺少主控应报错")
        except Exception:
            check(True, "start_sync 参数校验生效")
        eng = SyncEngine()
        stt = eng.status()
        check(stt["running"] is False and stt["hook_supported"] == sys.platform.startswith("win"),
              "同步引擎状态含 ESC 钩子平台标记（非 Windows 如实标注不可用）")
        try:
            svc.refresh_windows()
            check(True, "CDP 窗口扫描离线可执行且不崩溃")
        except Exception as e:
            check(False, f"CDP 扫描异常: {e}")
    return (not any(str(x).startswith("FAIL") for x in details)), details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("WINDOW_SYNC_SELF_TEST", "OK" if okk else "FAIL")
