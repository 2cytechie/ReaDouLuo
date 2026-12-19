"""原生桌面壳：启动本地服务后用 pywebview 创建真正的桌面窗口（不经过浏览器 UI）。

启动优先级（见 launch_console_shell）：
  1. 原生窗口：pywebview（Windows 使用 Edge WebView2 / WinForms 后端，无地址栏/标签栏）；
  2. 回退：Chromium/Chrome/Edge 的 --app 独立窗口（app_shell，无地址栏/标签栏/浏览器外框）；
  3. 两者都不可用：不再打开系统浏览器，记录中文原因并给出明确提示，由调用方停止服务并失败退出。

窗口属性：
  - 标题「小璃日常 v…」（页面 <title> 同步）；
  - 默认 1460×820（最小 1360×740），按屏幕可用区居中；记住上次位置/尺寸（open_verify/console_window.json，
    与 app_shell 共用格式）；可最小化/最大化/缩放；
  - 关闭窗口后 webview.start() 返回，由 server.main 停止本地服务。

Windows WebView2：Win10/11 通常自带；缺失时不崩溃，给出中文原因与安装指引，并回退不显示
浏览器界面的独立 app 窗口；若独立窗口也不可用则弹窗/输出明确提示，不会静默改用系统浏览器。
本模块不依赖网络与第三方库导入（pywebview 延迟导入），可在无 GUI 的 Linux 上自检回退逻辑。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import app_shell

SHELL_ENV = "REPLICA_CONSOLE_SHELL"
SHELL_MODES = ("auto", "desktop", "app")
MODE_TEXT = {
    "desktop": "原生桌面窗口（pywebview）",
    "app": "独立窗口（Chromium/Edge --app，无浏览器界面）",
    "failed": "未打开窗口（无可用桌面窗口）",
}
WEBVIEW2_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"


def _default_version():
    try:
        from .server import VERSION
        return str(VERSION)
    except Exception:
        return "2.10.0"


def console_title(version=None):
    v = str(version or _default_version())
    return f"{app_shell.APP_TITLE_PREFIX} v{v}"


def mode_text(mode):
    return MODE_TEXT.get(str(mode or ""), "未知模式")


def normalize_shell_mode(value=None):
    raw = str(value if value is not None else os.environ.get(SHELL_ENV, "") or "").strip().lower()
    if not raw:
        return "auto"
    return raw if raw in SHELL_MODES else "auto"


def webview2_install_guide():
    return ("Windows 10/11 通常已自带 Microsoft Edge WebView2 运行时；若缺失，请下载并安装 "
            f"WebView2 Runtime（Evergreen Bootstrapper）：{WEBVIEW2_URL} ，安装完成后重新启动「小瑞日常」。")


def failure_message(reason="", hint="", app_error=""):
    """构造无可用桌面窗口时的中文明确提示（不会改用系统浏览器打开）。"""
    lines = ["小瑞日常无法打开桌面窗口（不会改用系统浏览器打开）。"]
    if reason:
        lines.append(f"原生桌面窗口不可用：{reason}")
    if hint:
        lines.append(f"处理建议：{hint}")
    if app_error:
        lines.append(f"独立窗口不可用：{app_error}")
    lines.append("可安装 Microsoft Edge WebView2 Runtime 或 Google Chrome / Microsoft Edge 后重新启动；"
                 "若仍失败，请查看 open_verify\\desktop_shell.log 或 绿色启动.log。")
    return "\n".join(lines)


def show_error_dialog(text, title=None, platform=None, message_box=None):
    """无可用窗口时给出明确提示：Windows 弹 MessageBox，其他平台写 stderr。

    message_box 仅用于离线自检注入；返回是否已输出提示。
    """
    title = str(title or app_shell.APP_TITLE_PREFIX)
    body = str(text or "")
    if message_box is not None:
        try:
            message_box(title, body)
            return True
        except Exception:
            pass
    plat = platform if platform is not None else sys.platform
    if str(plat).startswith("win"):
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, body, title, 0x10)
            return True
        except Exception:
            pass
    try:
        if sys.stderr is not None:
            print(body, file=sys.stderr, flush=True)
            return True
    except Exception:
        pass
    return False


def webview2_runtime_status(platform=None, env=None):
    """检测 Windows WebView2 运行时是否安装；非 Windows 返回不适用（None）。"""
    plat = platform if platform is not None else sys.platform
    if not str(plat).startswith("win"):
        return {"applicable": False, "installed": None, "detail": "非 Windows 平台，不适用 WebView2"}
    envd = env if env is not None else os.environ
    exe_dir = str(envd.get("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER", "") or "").strip()
    if exe_dir and os.path.isfile(os.path.join(exe_dir, "msedgewebview2.exe")):
        return {"applicable": True, "installed": True, "detail": f"环境变量指定 WebView2：{exe_dir}"}
    # 注册表（按机器/当前用户）
    try:
        import winreg  # type: ignore
        for hive, sub in (
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}"),
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}"),
            (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}"),
        ):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    pv, _ = winreg.QueryValueEx(k, "pv")
                    if pv and str(pv).strip() and str(pv).strip() != "0.0.0.0":
                        return {"applicable": True, "installed": True, "detail": f"注册表 WebView2 版本 {pv}"}
            except OSError:
                continue
    except Exception:
        pass
    # 常见安装目录
    for base in (
        envd.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        envd.get("ProgramFiles", r"C:\Program Files"),
        envd.get("LOCALAPPDATA", ""),
    ):
        if not base:
            continue
        root = Path(base) / "Microsoft" / "EdgeWebView" / "Application"
        try:
            if root.is_dir() and any(root.glob("*/msedgewebview2.exe")):
                return {"applicable": True, "installed": True, "detail": f"安装目录 WebView2：{root}"}
        except OSError:
            continue
    return {"applicable": True, "installed": False, "detail": "未检测到 WebView2 运行时"}


def check_native_ready(webview_mod=None, platform=None, webview2_installed=None):
    """检查原生窗口条件：pywebview 可导入 + Windows WebView2 可用。"""
    mod = webview_mod
    if mod is None:
        try:
            import webview as mod  # type: ignore
        except Exception as e:
            return {"ok": False, "reason": f"未安装 pywebview（{type(e).__name__}）",
                    "hint": "请执行 pip install pywebview，或使用已内置 pywebview 的桌面版 小瑞日常.exe。"}
    if mod is None:
        return {"ok": False, "reason": "未安装 pywebview", "hint": "请执行 pip install pywebview。"}
    plat = platform if platform is not None else sys.platform
    if str(plat).startswith("win"):
        if webview2_installed is not None:
            st = {"applicable": True, "installed": bool(webview2_installed), "detail": ""}
        else:
            st = webview2_runtime_status(platform=plat)
        if st.get("installed") is False:
            return {"ok": False, "reason": "未检测到 Microsoft Edge WebView2 运行时",
                    "hint": webview2_install_guide()}
    return {"ok": True, "reason": "", "hint": ""}


def build_window_kwargs(url, root, version=None, geometry=None, area=None):
    """构造 pywebview.create_window 参数：标题/URL/默认 1460×820/位置/可缩放。"""
    target = app_shell.app_url_with_flag(url)
    saved = geometry if geometry is not None else app_shell.load_window_geometry(root)
    if saved:
        g = app_shell.normalize_geometry(saved)
    else:
        g = app_shell.default_centered_geometry(area)
    if area is not None:
        g = app_shell.clamp_geometry(g, area)
    return {
        "title": console_title(version),
        "url": target,
        "width": int(g["width"]),
        "height": int(g["height"]),
        "x": int(g["x"]),
        "y": int(g["y"]),
        "min_size": (app_shell.MIN_WIDTH, app_shell.MIN_HEIGHT),
        "resizable": True,
        "fullscreen": False,
        "confirm_close": False,
        "easy_drag": False,
        "text_select": False,
    }, g


def _subscribe_event(ev, handler):
    if ev is None:
        return False
    try:
        if hasattr(ev, "subscribe"):
            ev.subscribe(handler)
            return True
        ev += handler
        return True
    except Exception:
        return False


def _window_geometry(window):
    try:
        w = int(float(getattr(window, "width", 0) or 0))
        h = int(float(getattr(window, "height", 0) or 0))
        x = int(float(getattr(window, "x", 0) or 0))
        y = int(float(getattr(window, "y", 0) or 0))
        if w >= 400 and h >= 300:
            return {"x": x, "y": y, "width": w, "height": h}
    except Exception:
        pass
    return None


def _bind_window_events(window, root, log=None, on_close=None):
    """绑定移动/缩放/关闭事件：保存窗口位置，关闭时回调停服务（只触发一次）。"""
    closed_flag = {"done": False}

    def _save():
        geo = _window_geometry(window)
        if geo:
            try:
                app_shell.save_window_geometry(root, geo)
            except Exception:
                pass

    def _closed(*_args):
        _save()
        if closed_flag["done"]:
            return
        closed_flag["done"] = True
        if callable(on_close):
            try:
                on_close()
            except Exception:
                pass

    events = getattr(window, "events", None)
    for name in ("moved", "resized"):
        _subscribe_event(getattr(events, name, None) if events is not None else None, lambda *a, **k: _save())
    _subscribe_event(getattr(events, "closed", None) if events is not None else None, _closed)
    return closed_flag, _save, _closed


def run_native_window(url, root, version=None, geometry=None, log=None, on_close=None,
                      webview_mod=None, platform=None, webview2_installed=None, area=None):
    """用 pywebview 打开原生窗口（阻塞到窗口关闭）。返回 {ok, mode, ...}。"""
    root = Path(root)

    def emit(msg):
        if log:
            try:
                log(msg)
            except Exception:
                pass

    ready = check_native_ready(webview_mod=webview_mod, platform=platform,
                               webview2_installed=webview2_installed)
    if not ready.get("ok"):
        emit(f"[desktop] 原生桌面窗口不可用：{ready.get('reason', '未知原因')}")
        if ready.get("hint"):
            emit(f"[desktop] 处理建议：{ready['hint']}")
        return {"ok": False, "mode": "desktop", "reason": ready.get("reason", ""),
                "hint": ready.get("hint", ""), "geometry": {}, "title": console_title(version)}
    mod = webview_mod
    if mod is None:
        try:
            import webview as mod  # type: ignore
        except Exception as e:
            return {"ok": False, "mode": "desktop", "reason": f"{type(e).__name__}: {e}",
                    "hint": "请执行 pip install pywebview。", "geometry": {}, "title": console_title(version)}
    if area is None:
        try:
            from .. import window_layout
            area = window_layout.detect_work_area({})
        except Exception:
            area = None
    kwargs, geo = build_window_kwargs(url, root, version=version, geometry=geometry, area=area)
    try:
        window = mod.create_window(**kwargs)
    except Exception as e:
        emit(f"[desktop] 原生桌面窗口创建失败：{type(e).__name__}: {e}")
        return {"ok": False, "mode": "desktop", "reason": f"{type(e).__name__}: {e}",
                "hint": "请检查系统图形环境（Windows 需 WebView2 运行时）。",
                "geometry": geo, "title": kwargs["title"]}
    if window is None:
        return {"ok": False, "mode": "desktop", "reason": "create_window 未返回窗口",
                "hint": "", "geometry": geo, "title": kwargs["title"]}
    closed_flag, save_geo, closed_cb = _bind_window_events(window, root, log=log, on_close=on_close)
    emit(f"[desktop] 启动原生桌面窗口：{kwargs['title']}（pywebview"
         f"{' + WebView2' if str(platform if platform is not None else sys.platform).startswith('win') else ''}，"
         f"无地址栏/标签栏）位置 ({geo['x']},{geo['y']}) 内容 {geo['width']}×{geo['height']}")
    try:
        mod.start()
    except Exception as e:
        emit(f"[desktop] 原生桌面窗口启动失败：{type(e).__name__}: {e}")
        return {"ok": False, "mode": "desktop", "reason": f"{type(e).__name__}: {e}",
                "hint": "请检查系统图形环境/WebView2 运行时。",
                "geometry": geo, "title": kwargs["title"]}
    try:
        save_geo()
    except Exception:
        pass
    if not closed_flag["done"]:
        closed_flag["done"] = True
        if callable(on_close):
            try:
                on_close()
            except Exception:
                pass
    emit(f"[desktop] 原生桌面窗口已关闭：{kwargs['title']}（停止本地服务）")
    return {"ok": True, "mode": "desktop", "title": kwargs["title"], "url": kwargs["url"],
            "geometry": geo, "window": window}


def launch_console_shell(url, root, version=None, channel=None, log=None, shell_mode=None,
                         webview_mod=None, app_launcher=None, browser_launcher=None,
                         platform=None, webview2_installed=None, area=None,
                         app_extra_args=None, on_close=None):
    """按优先级打开控制台桌面窗口：原生桌面窗口 → 独立 app 窗口 → 明确失败提示。

    默认路径不会打开系统浏览器（browser_launcher 仅为旧调用兼容保留，不再调用）。
    每一步都以中文日志说明当前模式/失败原因。返回 {ok, mode, mode_text, ...}。
    """
    root = Path(root)
    mode = normalize_shell_mode(shell_mode)
    lines = []
    _ = browser_launcher  # 兼容旧签名；按用户要求不再回退系统浏览器

    def emit(msg):
        lines.append(str(msg))
        if log:
            try:
                log(msg)
            except Exception:
                pass

    emit(f"[desktop] 窗口模式请求={mode}（auto=原生桌面优先；不可用时仅回退无浏览器界面的独立窗口，不打开系统浏览器）")
    native_reason, native_hint = "", ""
    if mode in ("auto", "desktop"):
        res = run_native_window(url, root, version=version, log=emit, webview_mod=webview_mod,
                                platform=platform, webview2_installed=webview2_installed,
                                area=area, on_close=on_close)
        if res.get("ok"):
            emit(f"[desktop] 当前窗口模式：{mode_text('desktop')}")
            res.update({"mode_text": mode_text("desktop"), "logs": lines})
            return res
        native_reason = str(res.get("reason", "") or "")
        native_hint = str(res.get("hint", "") or "")
        emit("[desktop] 回退：原生桌面窗口不可用，尝试独立窗口（Chromium/Edge --app，"
             "无地址栏/标签栏/浏览器外框）；不会改用系统浏览器。")
    app_error = ""
    if mode in ("auto", "desktop", "app"):
        if app_launcher is not None:
            try:
                ares = app_launcher(url, root, channel=channel, log=emit)
            except TypeError:
                try:
                    ares = app_launcher(url, root)
                except Exception as e:
                    ares = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            except Exception as e:
                ares = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        else:
            try:
                ares = app_shell.launch_console_app(url, root, channel=channel, log=emit,
                                                    extra_args=app_extra_args)
            except Exception as e:
                ares = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        if isinstance(ares, dict) and ares.get("ok"):
            emit(f"[desktop] 当前窗口模式：{mode_text('app')}")
            return {"ok": True, "mode": "app", "mode_text": mode_text("app"),
                    "exe": ares.get("exe", ""), "pid": ares.get("pid"),
                    "geometry": ares.get("geometry", {}), "logs": lines}
        app_error = str((ares or {}).get("error", "") if isinstance(ares, dict) else "") \
            or "未找到 Chromium/Chrome/Edge"
        emit(f"[desktop] 独立窗口不可用（{app_error}）。")
    msg = failure_message(reason=native_reason, hint=native_hint, app_error=app_error)
    emit(f"[desktop] 未打开桌面窗口：{msg}")
    emit("[desktop] 已取消系统浏览器回退；本地服务将停止并退出。")
    return {"ok": False, "mode": "failed", "mode_text": mode_text("failed"),
            "reason": native_reason, "hint": native_hint, "error": app_error,
            "message": msg, "logs": lines}


def verify_packaging_files(root=None):
    """离线校验原生桌面打包配置（spec/入口/构建脚本/requirements/启动脚本）。"""
    root = Path(root) if root else Path(__file__).resolve().parents[2]
    details, ok = [], True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append("PASS " + msg)
        else:
            ok = False
            details.append("FAIL " + msg)

    spec = root / "packaging" / "XiaoRuiRoutine.spec"
    entry = root / "packaging" / "desktop_entry.py"
    builder = root / "packaging" / "build_desktop.py"
    req = root / "requirements.txt"
    stext = spec.read_text(encoding="utf-8") if spec.is_file() else ""
    check(spec.is_file() and 'name="小瑞日常"' in stext and "console=False" in stext
          and "desktop_entry.py" in stext,
          "spec 存在：入口 desktop_entry.py、console=False、输出名 小瑞日常")
    check("pywebview" in stext and "collect_all" in stext and '"webview"' in stext
          and "WebView2Loader.dll" in stext and "客户端" in stext and '"playwright"' in stext,
          "spec 收集 pywebview/WebView2 loader、客户端模板与 playwright")
    check('"cryptography"' in stext and 'root / "replica" / "data"' in stext
          and '"tools"' in stext and ".pem" in stext,
          "spec 收集 cryptography 与授权吊销列表，并排除 tools/私钥/台账")
    check(entry.is_file() and "replica.gui.server" in entry.read_text(encoding="utf-8")
          and "freeze_support" in entry.read_text(encoding="utf-8"),
          "desktop_entry.py 为 windowed 入口并调用 server.main + freeze_support")
    check(builder.is_file() and "PyInstaller" in builder.read_text(encoding="utf-8")
          and "verify" in builder.read_text(encoding="utf-8"),
          "build_desktop.py 脚本存在并包含构建与校验")
    rtext = req.read_text(encoding="utf-8") if req.is_file() else ""
    check("pywebview" in rtext, "requirements.txt 包含 pywebview")
    check("cryptography>=41.0" in rtext, "requirements.txt 包含 cryptography>=41.0（授权验签）")
    for name, markers in (
        ("启动控制台.bat", ("小瑞日常.exe", "--desktop", "--app-shell")),
        ("packaging/绿色启动.bat", ("小瑞日常.exe", "--desktop", "--app-shell")),
    ):
        p = root / name
        txt = ""
        if p.is_file():
            raw = p.read_bytes()
            try:
                txt = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                txt = raw.decode("gbk", errors="ignore")
        order_ok = all(m in txt for m in markers)
        if order_ok:
            pe = txt.find("小瑞日常.exe")
            pd = txt.find("--desktop")
            pa = txt.find("--app-shell")
            order_ok = 0 <= pe < pd < pa if name == "启动控制台.bat" else 0 <= pe < pd and pa >= 0
        check(p.is_file() and order_ok, f"{name} 启动优先级：桌面版 exe → Python 桌面壳 → app 窗口")
        if name == "packaging/绿色启动.bat":
            check("cryptography" in txt, "绿色启动.bat 依赖导入校验包含 cryptography")
    return ok, details


class _FakeEvent:
    def __init__(self):
        self.handlers = []

    def subscribe(self, fn):
        self.handlers.append(fn)

    def fire(self, *a):
        for fn in list(self.handlers):
            fn(*a)


class _FakeWindow:
    def __init__(self, **kw):
        self.__dict__.update(kw)
        self.events = type("E", (), {"moved": _FakeEvent(), "resized": _FakeEvent(),
                                     "closed": _FakeEvent()})()


class _FakeWebview:
    def __init__(self, fail_start=False, fail_create=False):
        self.created = None
        self.start_calls = 0
        self.fail_start = fail_start
        self.fail_create = fail_create

    def create_window(self, **kwargs):
        if self.fail_create:
            raise RuntimeError("gtk missing")
        self.created = _FakeWindow(**kwargs)
        return self.created

    def start(self):
        self.start_calls += 1
        if self.fail_start:
            raise RuntimeError("webview backend failed")




def self_test():
    """离线自检：原生窗口参数/位置记忆/关闭回调/三级回退/WebView2 缺失提示/打包配置。"""
    import tempfile
    details, ok = [], True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append("PASS " + msg)
        else:
            ok = False
            details.append("FAIL " + msg)

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        area = {"x": 0, "y": 0, "width": 1920, "height": 1040}
        kw, geo = build_window_kwargs("http://127.0.0.1:8760/", root, version="9.9",
                                      area=area)
        check(kw["title"] == "小璃日常 v9.9" and kw["url"] == "http://127.0.0.1:8760/?app=1"
              and kw["width"] == 1460 and kw["height"] == 820 and kw["resizable"] is True
              and kw["x"] == 230 and kw["y"] == 110 and kw["min_size"] == (1360, 740),
              "原生窗口参数：标题「小璃日常 v…」、app=1、默认 1460×820 居中（最小 1360×740）、可缩放/最小化最大化")
        # 原生窗口+位置持久化+关闭回调
        fw = _FakeWebview()
        closed = {"n": 0}
        logs = []
        res = run_native_window("http://127.0.0.1:8760/", root, version="9.9", log=logs.append,
                                on_close=lambda: closed.__setitem__("n", closed["n"] + 1),
                                webview_mod=fw, area=area)
        check(res.get("ok") and res.get("mode") == "desktop" and fw.start_calls == 1
              and fw.created.title == "小璃日常 v9.9" and closed["n"] == 1
              and any("原生桌面窗口" in x for x in logs),
              "pywebview 创建原生窗口并阻塞运行，关闭后回调停服务一次")
        # 模拟移动窗口后保存/下次恢复
        win = fw.created
        win.x, win.y, win.width, win.height = 210, 140, 1460, 820
        win.events.moved.fire()
        saved = app_shell.load_window_geometry(root)
        check(saved.get("x") == 210 and saved.get("y") == 140 and saved.get("width") == 1460
              and saved.get("height") == 820,
              "原生窗口移动/关闭时保存位置尺寸到 open_verify/console_window.json")
        fw2 = _FakeWebview()
        run_native_window("http://127.0.0.1:8760/", root, version="9.9",
                          webview_mod=fw2, area={"x": 0, "y": 0, "width": 2560, "height": 1440})
        check(fw2.created.x == 210 and fw2.created.y == 140 and fw2.created.width == 1460
              and fw2.created.height == 820,
              "下次启动读取上次位置尺寸（记住位置）")
        # 回退链：原生不可用 → app
        calls = {"app": 0, "browser": 0}
        logs2 = []

        def app_ok(url, root, **kw):
            calls["app"] += 1
            return {"ok": True, "exe": "/fake/chrome", "pid": 123, "geometry": {}}

        def app_fail(url, root, **kw):
            calls["app"] += 1
            return {"ok": False, "error": "未找到 Chromium"}

        def br_ok(url):
            calls["browser"] += 1
            return True

        r1 = launch_console_shell("http://127.0.0.1:8760/", root, version="9.9",
                                  log=logs2.append, webview_mod=_FakeWebview(fail_start=True),
                                  app_launcher=app_ok, browser_launcher=br_ok)
        check(r1.get("ok") and r1.get("mode") == "app" and calls["app"] == 1 and calls["browser"] == 0
              and any("回退" in x and "app" in x for x in logs2),
              "回退 1：原生窗口失败 → 独立 app 窗口（中文日志说明，不打开浏览器）")
        calls = {"app": 0, "browser": 0}
        logs3 = []
        r2 = launch_console_shell("http://127.0.0.1:8760/", root, version="9.9",
                                  log=logs3.append, webview_mod=None,
                                  app_launcher=app_fail, browser_launcher=br_ok,
                                  platform="linux")
        check(not r2.get("ok") and r2.get("mode") == "failed" and calls["app"] == 1
              and calls["browser"] == 0 and "不会改用系统浏览器" in r2.get("message", "")
              and any("取消系统浏览器回退" in x for x in logs3),
              "回退 2：原生与独立窗口均不可用 → 明确中文提示并失败退出，不打开系统浏览器")
        # 原生成功时不走 app/browser
        calls = {"app": 0, "browser": 0}
        r3 = launch_console_shell("http://127.0.0.1:8760/", root, version="9.9",
                                  webview_mod=_FakeWebview(), app_launcher=app_ok, browser_launcher=br_ok)
        check(r3.get("ok") and r3.get("mode") == "desktop" and calls["app"] == 0 and calls["browser"] == 0,
              "auto 模式优先原生桌面窗口，不触发回退")
        # 指定 app 模式跳过原生
        r4 = launch_console_shell("http://127.0.0.1:8760/", root, version="9.9",
                                  shell_mode="app", webview_mod=_FakeWebview(),
                                  app_launcher=app_ok, browser_launcher=br_ok)
        check(r4.get("mode") == "app", "shell_mode=app 强制走独立 app 窗口（测试/兼容）")
        # --desktop（shell_mode=desktop）与 auto/desktop/app 三模式一致：原生→独立窗口→明确失败
        calls = {"app": 0, "browser": 0}
        r4d = launch_console_shell("http://127.0.0.1:8760/", root, version="9.9",
                                   shell_mode="desktop", webview_mod=_FakeWebview(),
                                   app_launcher=app_ok, browser_launcher=br_ok)
        check(r4d.get("ok") and r4d.get("mode") == "desktop" and calls["app"] == 0 and calls["browser"] == 0,
              "shell_mode=desktop（--desktop）优先原生桌面窗口")
        calls = {"app": 0, "browser": 0}
        r4f = launch_console_shell("http://127.0.0.1:8760/", root, version="9.9",
                                   shell_mode="desktop", webview_mod=_FakeWebview(fail_start=True),
                                   app_launcher=app_ok, browser_launcher=br_ok)
        check(r4f.get("ok") and r4f.get("mode") == "app" and calls["app"] == 1 and calls["browser"] == 0,
              "shell_mode=desktop（--desktop）原生失败回退独立窗口，不打开系统浏览器")
        calls = {"app": 0, "browser": 0}
        r4x = launch_console_shell("http://127.0.0.1:8760/", root, version="9.9",
                                   shell_mode="desktop", webview_mod=None,
                                   app_launcher=app_fail, browser_launcher=br_ok, platform="linux")
        check(not r4x.get("ok") and r4x.get("mode") == "failed" and calls["browser"] == 0,
              "shell_mode=desktop（--desktop）两者均不可用时明确失败，不打开系统浏览器")
        # WebView2 缺失中文提示
        ready = check_native_ready(webview_mod=_FakeWebview(), platform="win32",
                                   webview2_installed=False)
        check(ready.get("ok") is False and "WebView2" in ready.get("reason", "")
              and "WebView2" in ready.get("hint", "") and "http" in ready.get("hint", ""),
              "Windows 缺 WebView2 时返回中文原因与安装指引")
        logs4 = []
        r5 = run_native_window("http://127.0.0.1:8760/", root, version="9.9",
                               log=logs4.append, webview_mod=_FakeWebview(),
                               platform="win32", webview2_installed=False)
        check(r5.get("ok") is False and any("WebView2" in x for x in logs4),
              "原生窗口缺 WebView2 时记录中文日志并交回退链")
        # WebView2 缺失 → 不露浏览器的独立 app 窗口
        calls = {"app": 0, "browser": 0}
        logs_w2 = []
        rw = launch_console_shell("http://127.0.0.1:8760/", root, version="9.9",
                                  log=logs_w2.append, webview_mod=_FakeWebview(),
                                  platform="win32", webview2_installed=False,
                                  app_launcher=app_ok, browser_launcher=br_ok)
        check(rw.get("ok") and rw.get("mode") == "app" and calls["app"] == 1
              and calls["browser"] == 0 and any("WebView2" in x for x in logs_w2)
              and any("不会改用系统浏览器" in x for x in logs_w2),
              "Windows 缺 WebView2：回退不显示浏览器界面的独立 app 窗口，不打开系统浏览器")
        # WebView2 缺失且独立窗口也失败 → 明确提示含安装指引
        calls = {"app": 0, "browser": 0}
        logs_w2f = []
        rwf = launch_console_shell("http://127.0.0.1:8760/", root, version="9.9",
                                   log=logs_w2f.append, webview_mod=_FakeWebview(),
                                   platform="win32", webview2_installed=False,
                                   app_launcher=app_fail, browser_launcher=br_ok)
        check(not rwf.get("ok") and rwf.get("mode") == "failed" and calls["browser"] == 0
              and "WebView2" in rwf.get("message", "") and "https://" in rwf.get("message", ""),
              "Windows 缺 WebView2 且独立窗口失败：明确提示含 WebView2 安装指引，不静默用浏览器")
        # 无可用窗口时的弹窗提示入口
        dialog_seen = {}
        shown = show_error_dialog("测试提示", title="小瑞日常", platform="linux",
                                  message_box=lambda t, b: dialog_seen.update(title=t, body=b))
        check(shown and dialog_seen.get("title") == "小瑞日常"
              and dialog_seen.get("body") == "测试提示",
              "无可用窗口时可通过 show_error_dialog 输出明确中文提示")
        # 环境变量/非法模式（不再包含 browser 模式）
        check(normalize_shell_mode("AUTO") == "auto" and normalize_shell_mode("bogus") == "auto"
              and normalize_shell_mode("app") == "app"
              and normalize_shell_mode("browser") == "auto"
              and "browser" not in SHELL_MODES
              and console_title("1.2") == "小璃日常 v1.2",
              "窗口模式规范化（无浏览器回退模式）与标题「小璃日常 v…」")
    # 打包配置与 server 集成文本检查
    pok, pdet = verify_packaging_files()
    for d in pdet:
        if d.startswith("FAIL"):
            ok = False
        details.append(d)
    try:
        srv = (Path(__file__).resolve().parent / "server.py").read_text(encoding="utf-8")
        check("desktop.launch_console_shell" in srv, "server.py 已接入桌面壳回退链")
        check("desktop.show_error_dialog" in srv,
              "server.py 在无可用桌面窗口时调用明确提示（show_error_dialog）")
        check("--desktop" in srv and "--app-shell" in srv and "--shell" in srv,
              "server CLI 支持 --desktop / --shell / --app-shell")
        check("elif args.desktop:" in srv and 'shell_mode = "desktop"' in srv
              and "elif args.app_shell:" in srv and 'shell_mode = "app"' in srv
              and "choices=list(desktop.SHELL_MODES)" in srv,
              "server CLI：--desktop→desktop、--app-shell→app、--shell 仅 auto/desktop/app，与桌面壳模式一致")
    except OSError as e:
        check(False, f"读取 server.py 失败: {e}")
    return ok, details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("DESKTOP_SELF_TEST", "OK" if okk else "FAIL")
