"""桌面应用外壳：用 Chromium/系统 Chrome 的 --app 模式打开独立控制台窗口。

目标：
- 控制台不再作为普通浏览器标签打开，而是独立 app 窗口（无地址栏/标签栏/工具栏）；
- 标题由页面 <title> 决定：原版名称「小璃日常 v2.10.0」；
- 默认窗口 1460×820（最小 1360×740），记住上次位置/尺寸（open_verify/console_window.json，由页面心跳回传）；
- 浏览器可执行文件解析顺序：环境变量 REPLICA_CONSOLE_APP_EXE → 系统 Chrome（标记/通道）→
  Playwright 内置 Chromium → 系统 Chromium/Chrome/Edge；
- 本模块仅使用标准库 + 可选调用 playwright 取可执行文件路径，不依赖网络；
- 作为原生桌面窗口（pywebview）不可用时的独立窗口回退方案，不打开普通浏览器标签/窗口。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

APP_TITLE_PREFIX = "小璃日常"
DEFAULT_WIDTH = 1460
DEFAULT_HEIGHT = 820
MIN_WIDTH, MIN_HEIGHT = 1360, 740
MAX_WIDTH, MAX_HEIGHT = 3200, 2400
GEOMETRY_REL = ("open_verify", "console_window.json")
APP_BASE_ARGS = [
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-background-networking",
    "--disable-sync",
    "--disable-infobars",
    "--disable-features=TranslateUI,Translate",
    "--disable-session-crashed-bubble",
]


def normalize_geometry(raw=None):
    """规范化窗口位置/尺寸：默认 1460×820（最小 1360×740）；非法值回退/夹紧。"""
    d = {"x": 80, "y": 60, "width": DEFAULT_WIDTH, "height": DEFAULT_HEIGHT}
    if not isinstance(raw, dict):
        return d
    try:
        w = int(float(raw.get("width", DEFAULT_WIDTH)))
    except (TypeError, ValueError):
        w = DEFAULT_WIDTH
    try:
        h = int(float(raw.get("height", DEFAULT_HEIGHT)))
    except (TypeError, ValueError):
        h = DEFAULT_HEIGHT
    try:
        x = int(float(raw.get("x", d["x"])))
    except (TypeError, ValueError):
        x = d["x"]
    try:
        y = int(float(raw.get("y", d["y"])))
    except (TypeError, ValueError):
        y = d["y"]
    return {"x": x, "y": y, "width": max(MIN_WIDTH, min(MAX_WIDTH, w)),
            "height": max(MIN_HEIGHT, min(MAX_HEIGHT, h))}


def default_centered_geometry(area=None):
    """默认 1460×820，按屏幕可用区居中（无法获取屏幕时用 (80,60)）。"""
    base = {"width": DEFAULT_WIDTH, "height": DEFAULT_HEIGHT}
    if isinstance(area, dict):
        try:
            aw, ah = int(area.get("width") or 0), int(area.get("height") or 0)
            ax, ay = int(area.get("x") or 0), int(area.get("y") or 0)
            w = min(DEFAULT_WIDTH, max(MIN_WIDTH, aw - 40)) if aw > 0 else DEFAULT_WIDTH
            h = min(DEFAULT_HEIGHT, max(MIN_HEIGHT, ah - 60)) if ah > 0 else DEFAULT_HEIGHT
            x = ax + max(0, (aw - w) // 2)
            y = ay + max(0, (ah - h) // 2)
            return {"x": int(x), "y": int(y), "width": int(w), "height": int(h)}
        except (TypeError, ValueError):
            pass
    return {"x": 80, "y": 60, **base}


def clamp_geometry(geo, area=None):
    """把窗口几何夹到屏幕可用区域内，保证标题栏/主体至少一部分可见。"""
    g = normalize_geometry(geo)
    if not isinstance(area, dict):
        return g
    try:
        ax, ay = int(area.get("x") or 0), int(area.get("y") or 0)
        aw, ah = int(area.get("width") or 0), int(area.get("height") or 0)
    except (TypeError, ValueError):
        return g
    if aw <= 0 or ah <= 0:
        return g
    w = min(g["width"], max(MIN_WIDTH, aw))
    h = min(g["height"], max(MIN_HEIGHT, ah))
    x = max(ax - 40, min(g["x"], ax + aw - 160))
    y = max(ay - 20, min(g["y"], ay + ah - 120))
    return {"x": int(x), "y": int(y), "width": int(w), "height": int(h)}


def geometry_path(root):
    return Path(root) / GEOMETRY_REL[0] / GEOMETRY_REL[1]


def load_window_geometry(root):
    p = geometry_path(root)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return normalize_geometry(data)
    except (OSError, ValueError):
        pass
    return {}


def save_window_geometry(root, geo):
    """保存上次窗口位置/尺寸（仅 app 窗口心跳回传时调用）。返回写入后的规范值。"""
    g = normalize_geometry(geo)
    p = geometry_path(root)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".console_geo_", suffix=".json", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({**g, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}, f,
                          ensure_ascii=False, indent=1)
            os.replace(tmp, p)
        finally:
            try:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            except OSError:
                pass
    except OSError:
        pass
    return g


def _system_chrome_candidates():
    out = []
    if sys.platform.startswith("win"):
        for envk, tails in (
            ("PROGRAMFILES", [("Google", "Chrome", "Application", "chrome.exe")]),
            ("PROGRAMFILES(X86)", [("Google", "Chrome", "Application", "chrome.exe")]),
            ("LOCALAPPDATA", [("Google", "Chrome", "Application", "chrome.exe")]),
            ("PROGRAMFILES(X86)", [("Microsoft", "Edge", "Application", "msedge.exe")]),
            ("PROGRAMFILES", [("Microsoft", "Edge", "Application", "msedge.exe")]),
        ):
            base = os.environ.get(envk)
            if base:
                for parts in tails:
                    out.append(os.path.join(base, *parts))
    elif sys.platform == "darwin":
        out += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ]
    else:
        for nm in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                   "microsoft-edge", "microsoft-edge-stable"):
            p = shutil.which(nm)
            if p:
                out.append(p)
    return out


def _playwright_chromium_path():
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        try:
            exe = pw.chromium.executable_path
        finally:
            try:
                pw.stop()
            except Exception:
                pass
        if exe and os.path.isfile(exe):
            return exe
    except Exception:
        pass
    return ""


def find_app_browser(root=None, channel=None):
    """解析可作为 app 窗口的浏览器可执行文件；找不到返回空字符串。"""
    env = str(os.environ.get("REPLICA_CONSOLE_APP_EXE", "") or "").strip()
    if env and os.path.isfile(env):
        return env
    prefer_chrome = False
    if str(channel or "").strip().lower() == "chrome":
        prefer_chrome = True
    if str(os.environ.get("REPLICA_DEFAULT_CHANNEL", "") or "").strip().lower() == "chrome":
        prefer_chrome = True
    if root is not None:
        try:
            if (Path(root) / ".use_system_chrome").is_file():
                prefer_chrome = True
        except OSError:
            pass
    sys_exes = [p for p in _system_chrome_candidates() if p and os.path.isfile(p)]
    if prefer_chrome and sys_exes:
        return sys_exes[0]
    pw = _playwright_chromium_path()
    if pw:
        return pw
    if sys_exes:
        return sys_exes[0]
    return ""


def build_console_app_args(exe, url, geometry=None, profile_dir=None, extra_args=None):
    g = normalize_geometry(geometry)
    args = [
        str(exe),
        f"--app={url}",
        f"--window-size={g['width']},{g['height']}",
        f"--window-position={g['x']},{g['y']}",
    ]
    if profile_dir:
        args.append(f"--user-data-dir={profile_dir}")
    args += list(APP_BASE_ARGS)
    if extra_args:
        args += [str(a) for a in extra_args if a]
    return args


def app_url_with_flag(url):
    u = str(url or "")
    sep = "&" if "?" in u else "?"
    if "app=1" in u:
        return u
    return u + sep + "app=1"


def launch_console_app(url, root, channel=None, log=None, exe=None, extra_args=None,
                       geometry=None, wait_existing_s=0.0):
    """以 Chromium/Chrome app 模式启动独立控制台窗口。

    返回 {"ok", "exe", "url", "geometry", "pid", "error"}；不打开普通浏览器标签。
    链接不含 token；日志仅记录地址与窗口几何。
    """
    root = Path(root)
    target = app_url_with_flag(url)
    browser = exe or find_app_browser(root, channel=channel)
    if not browser:
        return {"ok": False, "exe": "", "url": target, "geometry": {},
                "pid": None,
                "error": "未找到 Chromium/Chrome/Edge（可安装 Chrome/Edge，或保留 Playwright 内置 Chromium）"}
    area = None
    try:
        from .. import window_layout
        area = window_layout.detect_work_area({})
    except Exception:
        area = None
    saved = load_window_geometry(root)
    if geometry is not None:
        g = normalize_geometry(geometry)
    elif saved:
        g = saved
    else:
        g = default_centered_geometry(area)
    g = clamp_geometry(g, area)
    profile_dir = root / "open_verify" / "console_app_profile"
    try:
        profile_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        profile_dir = Path(tempfile.mkdtemp(prefix="replica_console_profile_"))
    args = build_console_app_args(browser, target, g, profile_dir=profile_dir, extra_args=extra_args)
    popen_kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL, "close_fds": True}
    if sys.platform.startswith("win"):
        try:
            popen_kw["creationflags"] = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
                                         | getattr(subprocess, "DETACHED_PROCESS", 0x8))
        except Exception:
            pass
    else:
        popen_kw["start_new_session"] = True
    try:
        proc = subprocess.Popen(args, **popen_kw)
    except Exception as e:
        return {"ok": False, "exe": browser, "url": target, "geometry": g, "pid": None,
                "error": f"{type(e).__name__}: {e}"}
    if log:
        try:
            log(f"[app] 启动独立应用窗口：{APP_TITLE_PREFIX}（Chromium app 模式，无地址栏/标签栏/工具栏）"
                f" 位置 ({g['x']},{g['y']}) 内容 {g['width']}×{g['height']}")
        except Exception:
            pass
    return {"ok": True, "exe": browser, "url": target, "geometry": g, "pid": proc.pid, "error": ""}


def self_test():
    """离线自检：默认 1460×820（最小 1360×740）、位置记忆/夹紧、app 参数（--app/--window-size/--window-position/独立 profile）。"""
    import tempfile
    details, ok = [], True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append("PASS " + msg)
        else:
            ok = False
            details.append("FAIL " + msg)

    g0 = normalize_geometry({})
    check(g0["width"] == 1460 and g0["height"] == 820 and DEFAULT_WIDTH == 1460 and DEFAULT_HEIGHT == 820
          and MIN_WIDTH == 1360 and MIN_HEIGHT == 740,
          "控制台 app 窗口默认尺寸 1460×820（最小 1360×740）")
    gc = default_centered_geometry({"x": 0, "y": 0, "width": 1920, "height": 1040})
    check(gc["width"] == 1460 and gc["height"] == 820 and gc["x"] == 230 and gc["y"] == 110,
          "默认按屏幕可用区居中（1920×1040 → (230,110)）")
    clamp = clamp_geometry({"x": 5000, "y": 5000, "width": 1460, "height": 820},
                           {"x": 0, "y": 0, "width": 1366, "height": 768})
    check(0 <= clamp["x"] <= 1366 and 0 <= clamp["y"] <= 768
          and clamp["width"] == 1366 and clamp["height"] == 768,
          "记住的位置越界时会夹回屏幕可用区")
    with tempfile.TemporaryDirectory() as td:
        check(load_window_geometry(td) == {}, "首次启动无位置记录时使用默认几何")
        saved = save_window_geometry(td, {"x": 210, "y": 140, "width": 1460, "height": 820})
        loaded = load_window_geometry(td)
        check(saved["x"] == 210 and loaded["x"] == 210 and loaded["y"] == 140
              and loaded["width"] == 1460 and loaded["height"] == 820,
              "上次窗口位置/尺寸保存到 open_verify/console_window.json 并重新读取一致")
    args = build_console_app_args("/opt/chrome", app_url_with_flag("http://127.0.0.1:8760/"),
                                  {"x": 100, "y": 50, "width": 1460, "height": 820},
                                  profile_dir="/tmp/prof")
    joined = " ".join(args)
    check("--app=http://127.0.0.1:8760/?app=1" in joined
          and "--window-size=1460,820" in args and "--window-position=100,50" in args
          and "--user-data-dir=/tmp/prof" in args
          and "--no-first-run" in args and "--no-default-browser-check" in args
          and any(a.startswith("--app=") for a in args),
          "app 参数：--app=<地址>（无地址栏/标签栏/工具栏）+ 1460×820 + 位置 + 独立 profile")
    check(app_url_with_flag("http://127.0.0.1:8760/") == "http://127.0.0.1:8760/?app=1"
          and app_url_with_flag("http://127.0.0.1:8760/") == app_url_with_flag("http://127.0.0.1:8760/?app=1")
          and APP_TITLE_PREFIX == "小璃日常",
          "app 窗口地址带 app=1 标记且不重复追加；标题前缀「小璃日常」")
    return (not any(str(x).startswith("FAIL") for x in details)), details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("APP_SHELL_SELF_TEST", "OK" if okk else "FAIL")
