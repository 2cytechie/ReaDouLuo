"""独立 app 游戏窗口与自动平铺布局（纯逻辑 + Windows/Linux 屏幕区域 + Playwright CDP 窗口控制）。

设计：
- 游戏窗口统一使用 Chromium app 模式（`--app=<链接>`，无地址栏/标签栏/工具栏），
  由本模块启动独立浏览器进程并通过 `connect_over_cdp` 连接，Playwright 直接操作该 app 窗口的 page；
- 窗口内容区尺寸/间距/边距/列数/排列方向可配置（默认 273×519、缩放 1.0）；
- 自动平铺按屏幕可用区域计算每个窗口的 x/y，网格在行满后自动换行；
- 记住上次位置（可选）：上次分配/应用的窗口位置保存在 `open_verify/window_layout_positions.json`；
- Windows 125%/150% 缩放：启动参数强制 DPR=1，并按实测 innerWidth/innerHeight 与
  outer-inner 外框差做 CDP 二次校正，保证内容区接近设定尺寸、截图保持 273×519 像素；
- 无头模式不涉及布局。
- 实机校准（2026-12-20，当前 Chromium/CDP 游戏页）：`set_window_bounds_for_page` 将窗口从
  273×519 应用到 400×700 实际生效（inner/outer/canvas 均变为 400×700，单轮完成），再还原到
  273×519 成功；无边框 headless 下 outer==inner，Windows 标题栏/边框校正仍仅离线单测。
"""
from __future__ import annotations

import asyncio
import ctypes
import ctypes.util
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BASE_WIDTH = 273
BASE_HEIGHT = 519
MIN_WIDTH, MAX_WIDTH = 120, 1600
MIN_HEIGHT, MAX_HEIGHT = 160, 3000
MIN_SCALE, MAX_SCALE = 0.5, 4.0
MAX_COLUMNS = 12
CONFIG_KEY = "window_layout_cfg"
POSITIONS_REL = ("open_verify", "window_layout_positions.json")
DIRECTIONS = {"grid": "网格", "vertical": "竖排", "horizontal": "横排"}
SCALE_PRESETS = (1.0, 1.5, 2.0)

DEFAULT_WINDOW_LAYOUT = {
    "width": BASE_WIDTH,
    "height": BASE_HEIGHT,
    "scale": 1.0,
    "gap": 12,
    "margin": 16,
    "columns": 3,           # 默认 3 列 × 2 行 = 2×3（6 号窗口）；0 = 自动按屏幕可用宽度计算
    "direction": "grid",    # grid / vertical / horizontal
    "remember_positions": True,
    "screen_width": 0,      # 0 = 自动检测；>0 手动覆盖（用于特殊显示器/测试）
    "screen_height": 0,
}


def default_frame_extents():
    """窗口标题栏/边框额外占用的外框尺寸估计（内容尺寸→外框尺寸，用于平铺不重叠）。

    - Linux Xfwm/常见 WM：左右边框约 4px、标题栏约 28px（app 窗口无地址栏/工具栏）；
    - Windows Chromium app 窗口：左右边框 + 标题栏按 16×48 保守估计（运行时还会按实测外框校正尺寸）；
    - macOS：标题栏约 28px。
    """
    if sys.platform.startswith("win"):
        return 16, 48
    if sys.platform == "darwin":
        return 0, 28
    return 4, 28


def frame_from_metrics(metrics, default=None):
    """从实测 inner/outer 差得到外框额外尺寸；若 JS 看不到 WM 标题栏（差为 0）则退回平台默认值。"""
    d = default or default_frame_extents()
    m = metrics or {}
    try:
        fw = int(round(float(m.get("outer_w") or 0) - float(m.get("inner_w") or 0)))
        fh = int(round(float(m.get("outer_h") or 0) - float(m.get("inner_h") or 0)))
    except (TypeError, ValueError):
        return d
    fw = fw if 0 < fw <= 120 else d[0]
    fh = fh if 0 < fh <= 200 else d[1]
    return fw, fh


def _as_int(v, lo=0, hi=None):
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return lo
    if hi is not None:
        n = min(hi, n)
    return max(lo, n)


def _as_float(v, lo=0.0, hi=None):
    try:
        n = float(v)
    except (TypeError, ValueError):
        return lo
    if n != n:
        return lo
    if hi is not None:
        n = min(hi, n)
    return max(lo, n)


def normalize_layout(raw):
    """合并默认值并规范化类型/范围（不修改入参）。"""
    d = dict(DEFAULT_WINDOW_LAYOUT)
    if not isinstance(raw, dict):
        return d
    d["width"] = _as_int(raw.get("width", d["width"]), MIN_WIDTH, MAX_WIDTH)
    d["height"] = _as_int(raw.get("height", d["height"]), MIN_HEIGHT, MAX_HEIGHT)
    d["scale"] = round(_as_float(raw.get("scale", d["scale"]), MIN_SCALE, MAX_SCALE), 3)
    d["gap"] = _as_int(raw.get("gap", d["gap"]), 0, 200)
    d["margin"] = _as_int(raw.get("margin", d["margin"]), 0, 400)
    d["columns"] = _as_int(raw.get("columns", d["columns"]), 0, MAX_COLUMNS)
    dr = str(raw.get("direction") or d["direction"]).strip().lower()
    d["direction"] = dr if dr in DIRECTIONS else "grid"
    rp = raw.get("remember_positions", d["remember_positions"])
    if isinstance(rp, str):
        rp = rp.strip().lower() not in ("0", "false", "no", "off", "")
    d["remember_positions"] = bool(rp)
    d["screen_width"] = _as_int(raw.get("screen_width", 0), 0, 10000)
    d["screen_height"] = _as_int(raw.get("screen_height", 0), 0, 10000)
    return d


def effective_size(cfg):
    """按 宽/高 × 缩放 计算窗口内容区目标像素（默认 273×519）。"""
    c = normalize_layout(cfg)
    w = int(math.floor(c["width"] * c["scale"] + 0.5))
    h = int(math.floor(c["height"] * c["scale"] + 0.5))
    return max(40, w), max(40, h)


# ────────────────────────── 配置读写（客户端/config.json） ──────────────────────────

def _config_path_write():
    envp = os.environ.get("REPLICA_WINDOW_LAYOUT_PATH", "").strip()
    if envp:
        return Path(envp)
    try:
        from .daily import config as daily_config
        p = daily_config.config_path()
        if p:
            return Path(p)
        roots = daily_config.candidate_roots()
        if roots:
            return Path(roots[-1]) / "客户端" / "config.json"
    except Exception:
        pass
    return Path("客户端/config.json")


def load_layout(path=None):
    p = Path(path) if path else _config_path_write()
    raw = {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            raw = dict(data.get(CONFIG_KEY) or {}) if isinstance(data.get(CONFIG_KEY), dict) else {}
            # 「更多设置→日常设置→窗口大小」为窗口尺寸权威配置：存在时覆盖布局里的宽/高
            if any(k in data for k in ("win_fixed", "win_w", "win_h")):
                fixed = data.get("win_fixed", True)
                if isinstance(fixed, str):
                    fixed = fixed.strip().lower() in ("1", "true", "yes", "on", "是")
                try:
                    w = int(float(data.get("win_w", BASE_WIDTH)))
                except (TypeError, ValueError):
                    w = BASE_WIDTH
                try:
                    h = int(float(data.get("win_h", BASE_HEIGHT)))
                except (TypeError, ValueError):
                    h = BASE_HEIGHT
                raw["scale"] = 1.0
                if fixed:
                    raw["width"], raw["height"] = BASE_WIDTH, BASE_HEIGHT
                else:
                    raw["width"] = max(MIN_WIDTH, min(MAX_WIDTH, w))
                    raw["height"] = max(MIN_HEIGHT, min(MAX_HEIGHT, h))
    except (OSError, ValueError):
        raw = {}
    return normalize_layout(raw)


def save_layout(cfg, path=None):
    p = Path(path) if path else _config_path_write()
    norm = normalize_layout(cfg)
    data = {}
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(old, dict):
            data = old
    except (OSError, ValueError):
        data = {}
    data[CONFIG_KEY] = norm
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".wl_", suffix=".json", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
    return norm


def reset_layout(path=None):
    return save_layout(normalize_layout({}), path=path)


# ────────────────────────── 屏幕可用区域 ──────────────────────────

def _parse_env_workarea():
    raw = os.environ.get("REPLICA_SCREEN_WORKAREA", "").strip().lower()
    if not raw:
        return None
    try:
        if "x" in raw and "," not in raw:
            parts = raw.split("x")
            if len(parts) == 2:
                w, h = int(float(parts[0])), int(float(parts[1]))
                if w > 0 and h > 0:
                    return {"x": 0, "y": 0, "width": w, "height": h, "source": "env"}
        if "," in raw:
            parts = [int(float(x)) for x in raw.split(",")]
            if len(parts) == 4 and parts[2] > 0 and parts[3] > 0:
                return {"x": parts[0], "y": parts[1], "width": parts[2], "height": parts[3], "source": "env"}
    except (TypeError, ValueError):
        return None
    return None


def _detect_windows_workarea():
    try:
        from ctypes import wintypes

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        rect = RECT()
        # SPI_GETWORKAREA = 0x0030：主显示器工作区（排除任务栏）
        ok = ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
        if ok:
            w, h = int(rect.right - rect.left), int(rect.bottom - rect.top)
            if w > 0 and h > 0:
                return {"x": int(rect.left), "y": int(rect.top), "width": w, "height": h, "source": "win-workarea"}
    except Exception:
        pass
    try:
        u = ctypes.windll.user32
        w = int(u.GetSystemMetrics(0))
        h = int(u.GetSystemMetrics(1))
        if w > 0 and h > 0:
            return {"x": 0, "y": 0, "width": w, "height": h, "source": "win-screen"}
    except Exception:
        pass
    return None


def _detect_x11_workarea():
    try:
        libname = ctypes.util.find_library("X11")
        if not libname:
            return None
        x = ctypes.cdll.LoadLibrary(libname)
        x.XOpenDisplay.restype = ctypes.c_void_p
        dpy = x.XOpenDisplay(None)
        if not dpy:
            return None
        try:
            x.XDefaultScreen.restype = ctypes.c_int
            scr = x.XDefaultScreen(ctypes.c_void_p(dpy))
            x.XDisplayWidth.restype = ctypes.c_int
            x.XDisplayHeight.restype = ctypes.c_int
            w = int(x.XDisplayWidth(ctypes.c_void_p(dpy), scr))
            h = int(x.XDisplayHeight(ctypes.c_void_p(dpy), scr))
            if w > 0 and h > 0:
                return {"x": 0, "y": 0, "width": w, "height": h, "source": "x11"}
        finally:
            x.XCloseDisplay.argtypes = [ctypes.c_void_p]
            x.XCloseDisplay(ctypes.c_void_p(dpy))
    except Exception:
        return None
    return None


def detect_work_area(cfg=None, screen_override=None):
    """返回屏幕可用区域 {x,y,width,height,source}。

    优先级：显式 screen_override → 配置 screen_width/height → 环境变量
    REPLICA_SCREEN_WORKAREA（WxH 或 x,y,w,h）→ 系统 API（Windows 工作区 / Linux X11）→ 1920×(1080-任务栏)。
    """
    if isinstance(screen_override, dict) and screen_override.get("width") and screen_override.get("height"):
        return {"x": int(screen_override.get("x", 0)), "y": int(screen_override.get("y", 0)),
                "width": int(screen_override["width"]), "height": int(screen_override["height"]),
                "source": str(screen_override.get("source") or "given")}
    c = normalize_layout(cfg)
    if c["screen_width"] > 0 and c["screen_height"] > 0:
        return {"x": 0, "y": 0, "width": c["screen_width"], "height": c["screen_height"], "source": "config"}
    env_wa = _parse_env_workarea()
    if env_wa:
        return env_wa
    if sys.platform.startswith("win"):
        wa = _detect_windows_workarea()
        if wa:
            return wa
    elif sys.platform.startswith("linux"):
        wa = _detect_x11_workarea()
        if wa:
            return wa
    return {"x": 0, "y": 0, "width": 1920, "height": 1040, "source": "fallback"}


# ────────────────────────── 平铺布局算法 ──────────────────────────

def compute_layout(count, cfg, screen=None, frame=None):
    """按屏幕可用区域计算 count 个窗口的外框位置与内容尺寸（返回列表，顺序=账号顺序）。

    - x/y 为窗口外框（标题栏+边框）左上角，宽/高为设定内容尺寸；排版步进按 外框尺寸+间距
      计算，避免标题栏/边框导致相邻窗口重叠；
    - grid：按列从左到右、行从上到下（列数=配置列数或自动容纳列数，行满自动换行）；
    - horizontal：从左到右排列，一行满后自动换行；
    - vertical：从上到下排列（列满后换下一列）；配置列数>0 时按列均分（列优先）。
    """
    c = normalize_layout(cfg)
    n = max(0, int(count or 0))
    if n == 0:
        return []
    fw, fh = frame if frame else default_frame_extents()
    fw, fh = max(0, int(fw)), max(0, int(fh))
    wa = detect_work_area(c, screen)
    w, h = effective_size(c)
    ow, oh = w + fw, h + fh
    gap, margin = c["gap"], c["margin"]
    area_x, area_y = wa["x"], wa["y"]
    sw, sh = wa["width"], wa["height"]
    avail_w = max(1, sw - 2 * margin)
    avail_h = max(1, sh - 2 * margin)
    fit_cols = max(1, int((avail_w + gap) // (ow + gap)))
    fit_rows = max(1, int((avail_h + gap) // (oh + gap)))
    explicit_cols = c["columns"] if c["columns"] > 0 else 0
    direction = c["direction"]
    slots = []
    if direction == "vertical":
        if explicit_cols:
            cols = min(explicit_cols, n)
            rows_per_col = max(1, int(math.ceil(n / float(cols))))
        else:
            rows_per_col = min(n, fit_rows) if fit_rows > 0 else 1
        for i in range(n):
            col = i // rows_per_col
            row = i % rows_per_col
            slots.append((row, col))
    else:
        cols = explicit_cols if explicit_cols > 0 else fit_cols
        cols = max(1, cols)
        for i in range(n):
            slots.append((i // cols, i % cols))
    out = []
    max_x = area_x + sw - ow
    max_y = area_y + sh - oh
    for i, (row, col) in enumerate(slots):
        x = area_x + margin + col * (ow + gap)
        y = area_y + margin + row * (oh + gap)
        # 超出屏幕右侧/底部时夹回可用区域，避免窗口完全不可见
        if x > max_x and max_x >= area_x:
            x = max_x
        if y > max_y and max_y >= area_y:
            y = max_y
        out.append({"index": i + 1, "x": int(x), "y": int(y),
                    "width": int(w), "height": int(h),
                    "outer_width": int(ow), "outer_height": int(oh),
                    "frame_w": fw, "frame_h": fh,
                    "row": int(row), "column": int(col), "screen": dict(wa)})
    return out


def layout_preview(count, cfg, screen=None, frame=None):
    c = normalize_layout(cfg)
    fw, fh = frame if frame else default_frame_extents()
    wa = detect_work_area(c, screen)
    w, h = effective_size(c)
    positions = compute_layout(count, c, wa, frame=(fw, fh))
    rows = (max((p["row"] for p in positions), default=-1) + 1) if positions else 0
    cols = (max((p["column"] for p in positions), default=-1) + 1) if positions else 0
    fits = True
    for p in positions:
        if (p["x"] + p["outer_width"] > wa["x"] + wa["width"] + 2
                or p["y"] + p["outer_height"] > wa["y"] + wa["height"] + 2):
            fits = False
            break
    return {
        "count": max(0, int(count or 0)),
        "screen": wa,
        "size": {"width": w, "height": h},
        "outer_size": {"width": w + int(fw), "height": h + int(fh)},
        "frame": {"width": int(fw), "height": int(fh)},
        "gap": c["gap"], "margin": c["margin"], "columns": c["columns"],
        "direction": c["direction"], "direction_label": DIRECTIONS.get(c["direction"], c["direction"]),
        "rows": rows, "cols": cols, "fits_screen": fits,
        "positions": positions,
        "summary": (f"{max(0, int(count or 0))} 个窗口：内容 {w}×{h}（外框约 {w + int(fw)}×{h + int(fh)}），"
                    f"{rows} 行 × {cols} 列，间距 {c['gap']}，边距 {c['margin']}，"
                    f"屏幕可用区 {wa['width']}×{wa['height']}"
                    + ("" if fits else "（部分窗口超出屏幕，可缩小尺寸/缩放或调整列数）")),
    }


# ────────────────────────── 记住上次位置 ──────────────────────────

def positions_path(root):
    return Path(root) / POSITIONS_REL[0] / POSITIONS_REL[1]


def load_positions(root):
    p = positions_path(root)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {"positions": {}}


def save_positions(root, screen, positions):
    p = positions_path(root)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        cur = load_positions(root)
        merged = dict(cur.get("positions") or {})
        for k, v in (positions or {}).items():
            if isinstance(v, dict):
                merged[str(k)] = {kk: int(v.get(kk) or 0) for kk in ("x", "y", "width", "height")}
        data = {"screen": dict(screen or {}), "positions": merged,
                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)
        return data
    except OSError:
        return {"positions": {}}


def _clamp_pos(x, y, w, h, wa):
    ax, ay = wa["x"], wa["y"]
    maxx = ax + max(0, wa["width"] - w)
    maxy = ay + max(0, wa["height"] - h)
    return int(max(ax, min(int(x), maxx))), int(max(ay, min(int(y), maxy)))


def layout_for_accounts(count, cfg, screen=None, keys=None, saved=None, force_grid=False, frame=None):
    """为 count 个账号分配位置；remember_positions 且保存位置有效时优先复用（尺寸取当前配置）。

    keys: 账号键（如 account_id），与返回顺序一致；saved: load_positions(root) 的结构。
    force_grid=True 时忽略上次位置，强制按当前配置重新计算网格（用于重新平铺）。
    frame: (frame_w, frame_h) 外框额外尺寸；None 用平台默认值（避免标题栏/边框重叠）。
    """
    c = normalize_layout(cfg)
    fw, fh = frame if frame else default_frame_extents()
    fw, fh = max(0, int(fw)), max(0, int(fh))
    wa = detect_work_area(c, screen)
    w, h = effective_size(c)
    ow, oh = w + fw, h + fh
    base = compute_layout(count, c, wa, frame=(fw, fh))
    keys = list(keys or [])
    saved_pos = {}
    if (not force_grid) and c["remember_positions"] and isinstance(saved, dict):
        sp = saved.get("positions")
        if isinstance(sp, dict):
            saved_pos = sp
    out = []
    for i, slot in enumerate(base):
        key = str(keys[i]) if i < len(keys) else f"account_{i + 1:02d}"
        chosen = None
        s = saved_pos.get(key) if saved_pos else None
        if isinstance(s, dict):
            try:
                sx, sy = int(s.get("x")), int(s.get("y"))
                ax, ay = wa["x"], wa["y"]
                if (ax - 60 <= sx <= ax + wa["width"] - 40) and (ay - 60 <= sy <= ay + wa["height"] - 40):
                    sx, sy = _clamp_pos(sx, sy, ow, oh, wa)
                    chosen = {"x": sx, "y": sy, "source": "remembered"}
            except (TypeError, ValueError):
                chosen = None
        if chosen is None:
            chosen = {"x": slot["x"], "y": slot["y"], "source": "layout"}
        out.append({
            "key": key, "account_id": key, "index": i + 1,
            "x": int(chosen["x"]), "y": int(chosen["y"]),
            "width": int(w), "height": int(h),
            "outer_width": int(ow), "outer_height": int(oh),
            "frame_w": fw, "frame_h": fh,
            "row": int(slot["row"]), "column": int(slot["column"]),
            "source": chosen["source"], "requested_x": int(slot["x"]), "requested_y": int(slot["y"]),
        })
    return out


# ────────────────────────── app 窗口启动与 CDP 控制 ──────────────────────────

def _port_free(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", int(port)))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _free_port():
    """优先分配 9222~9460 内的 CDP 端口，保证 cdp.scan_game_pages 能发现游戏窗口。"""
    try:
        from . import cdp as _cdp
        lo, hi = int(_cdp.PORT_MIN), int(_cdp.PORT_MAX)
    except Exception:
        lo, hi = 9222, 9460
    for port in range(lo, hi + 1):
        if _port_free(port):
            return port
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def resolve_browser_executable(pw, channel=None):
    """解析浏览器可执行文件（channel=chrome 时优先系统 Chrome，找不到则回退内置 Chromium）。"""
    if channel == "chrome":
        candidates = []
        if sys.platform.startswith("win"):
            for envk in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
                base = os.environ.get(envk)
                if base:
                    candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
        elif sys.platform == "darwin":
            candidates.append("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        else:
            for nm in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
                p = shutil.which(nm)
                if p:
                    candidates.append(p)
        for c in candidates:
            if c and os.path.isfile(c):
                return c
    try:
        exe = pw.chromium.executable_path
        if exe and os.path.isfile(exe):
            return exe
    except Exception:
        pass
    raise RuntimeError("未找到可用的 Chromium/Chrome 可执行文件")


APP_BASE_ARGS = [
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-background-networking",
    "--disable-sync",
    "--disable-infobars",
    "--disable-features=TranslateUI,Translate",
    "--disable-session-crashed-bubble",
    "--force-device-scale-factor=1",
]


def build_app_args(executable, link, port, user_data_dir, width, height, x, y, extra_args=None):
    """构造 app 窗口启动参数：--app=<链接> + 固定窗口大小/位置 + 强制 DPR=1。"""
    args = [
        str(executable),
        f"--app={link}",
        f"--remote-debugging-port={int(port)}",
        f"--user-data-dir={user_data_dir}",
        f"--window-size={int(width)},{int(height)}",
        f"--window-position={int(x)},{int(y)}",
    ] + list(APP_BASE_ARGS)
    if extra_args:
        args += [str(a) for a in extra_args if a]
    return args


async def page_metrics(page):
    """读取 app 窗口的实测尺寸/位置/DPR/屏幕可用区域（CSS 像素）。"""
    js = """() => ({
      inner_w: window.innerWidth, inner_h: window.innerHeight,
      outer_w: window.outerWidth, outer_h: window.outerHeight,
      dpr: window.devicePixelRatio || 1,
      x: (typeof window.screenX === 'number') ? window.screenX : window.screenLeft,
      y: (typeof window.screenY === 'number') ? window.screenY : window.screenTop,
      avail_w: window.screen ? window.screen.availWidth : 0,
      avail_h: window.screen ? window.screen.availHeight : 0,
      screen_w: window.screen ? window.screen.width : 0,
      screen_h: window.screen ? window.screen.height : 0
    })"""
    try:
        r = await page.evaluate(js)
        if isinstance(r, dict):
            return {k: (float(v) if isinstance(v, (int, float)) else 0) for k, v in r.items()}
    except Exception:
        pass
    return {}


def calibrate_bounds(target_w, target_h, metrics, x, y):
    """纯函数：按实测 inner/outer 外框差计算让内容区达到 target 的窗口外框 bounds。"""
    m = metrics or {}
    iw, ih = float(m.get("inner_w") or 0), float(m.get("inner_h") or 0)
    ow, oh = float(m.get("outer_w") or 0), float(m.get("outer_h") or 0)
    fw = max(0, int(round(ow - iw))) if ow and iw else 0
    fh = max(0, int(round(oh - ih))) if oh and ih else 0
    return {"left": int(x), "top": int(y),
            "width": int(target_w) + fw, "height": int(target_h) + fh,
            "frame_w": fw, "frame_h": fh}


async def set_window_bounds_for_page(page, context, x, y, target_w, target_h,
                                    max_rounds=2, log=None):
    """用 CDP 设置窗口外框位置/大小，并按实测外框差/内容区迭代校正到目标内容尺寸。"""
    metrics0 = await page_metrics(page)
    result = {"ok": False, "requested": {"x": int(x), "y": int(y), "width": int(target_w), "height": int(target_h)},
              "metrics": metrics0, "rounds": 0, "error": ""}
    cdp = None
    try:
        cdp = await context.new_cdp_session(page)
        win = await cdp.send("Browser.getWindowForTarget")
        wid = win["windowId"]
        metrics = metrics0
        for rnd in range(max(0, int(max_rounds))):
            iw, ih = float(metrics.get("inner_w") or 0), float(metrics.get("inner_h") or 0)
            mx, my = metrics.get("x"), metrics.get("y")
            if (abs(iw - target_w) <= 1 and abs(ih - target_h) <= 1
                    and mx is not None and abs(mx - x) <= 1 and abs(my - y) <= 1):
                break
            cb = calibrate_bounds(target_w, target_h, metrics, x, y)
            bounds = {"left": cb["left"], "top": cb["top"], "width": cb["width"], "height": cb["height"]}
            await cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": bounds})
            result["rounds"] = rnd + 1
            await asyncio.sleep(0.25)
            metrics = await page_metrics(page)
            result["bounds"] = bounds
        result["metrics"] = metrics
        iw, ih = float(metrics.get("inner_w") or 0), float(metrics.get("inner_h") or 0)
        dpr = float(metrics.get("dpr") or 1)
        result["ok"] = (abs(iw - target_w) <= 3 and abs(ih - target_h) <= 3)
        result["dpr"] = dpr
        if log:
            log(f"[window] 窗口校正: 目标内容 {int(target_w)}×{int(target_h)} "
                f"实测内容 {int(iw)}×{int(ih)} 外框 {int(metrics.get('outer_w') or 0)}×{int(metrics.get('outer_h') or 0)} "
                f"位置 ({metrics.get('x', '?')},{metrics.get('y', '?')}) dpr={dpr:g}"
                + ("" if result["ok"] else "（未完全对齐，已按实测外框/DPR 补偿）"))
            if dpr and abs(dpr - 1.0) > 0.01:
                log(f"[window] 检测到 devicePixelRatio={dpr:g}（系统缩放）：已强制 DPR=1 并保持内容区 CSS 尺寸；"
                    f"截图按 CSS 像素对齐模板")
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"
        if log:
            log(f"[window] 窗口校正跳过（CDP 不可用或窗口已关闭）: {result['error']}")
        m = metrics0
        result["ok"] = (abs(float(m.get("inner_w") or 0) - target_w) <= 3
                        and abs(float(m.get("inner_h") or 0) - target_h) <= 3)
    finally:
        if cdp is not None:
            try:
                await cdp.detach()
            except Exception:
                pass
    return result


async def launch_app_window(pw, link, out_dir, width, height, x, y, channel=None,
                            extra_args=None, log=None, timeout_s=30.0):
    """启动独立 Chromium app 窗口（--app=<链接>），返回含 page/browser/context/proc 的句柄。

    注意：link 仅作为进程参数，不写日志/文件快照。
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    exe = resolve_browser_executable(pw, channel)
    port = _free_port()
    profile_dir = Path(tempfile.mkdtemp(prefix="replica_app_profile_", dir=str(out)))
    args = build_app_args(exe, link, port, profile_dir, width, height, x, y, extra_args=extra_args)
    if log:
        log(f"[window] 启动独立 app 窗口（Chromium app 模式，无地址栏/标签栏/工具栏）："
            f"内容目标 {int(width)}×{int(height)} @ ({int(x)},{int(y)})")
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    browser = None
    last_err = ""
    deadline = time.time() + max(5.0, float(timeout_s))
    while time.time() < deadline:
        if proc.poll() is not None:
            shutil.rmtree(profile_dir, ignore_errors=True)
            raise RuntimeError(f"app 窗口进程提前退出（退出码 {proc.returncode}）")
        try:
            browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            break
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
            await asyncio.sleep(0.25)
    if browser is None:
        try:
            proc.terminate()
        except Exception:
            pass
        shutil.rmtree(profile_dir, ignore_errors=True)
        raise RuntimeError(f"连接 app 窗口调试端口超时：{last_err}")
    ctx = None
    page = None
    deadline = time.time() + 12.0
    while time.time() < deadline:
        try:
            for c in browser.contexts:
                for pg in c.pages:
                    try:
                        u = pg.url or ""
                    except Exception:
                        u = ""
                    if u and not u.startswith(("about:", "chrome://", "chrome-extension://",
                                                "devtools://")):
                        ctx, page = c, pg
                        break
                if page is not None:
                    break
        except Exception:
            pass
        if page is not None:
            break
        await asyncio.sleep(0.2)
    if page is None:
        try:
            for c in browser.contexts:
                for pg in c.pages:
                    try:
                        u = pg.url or ""
                    except Exception:
                        u = ""
                    if u and not u.startswith("about:"):
                        ctx, page = c, pg
                        break
                if page is not None:
                    break
        except Exception:
            pass
    if page is None or ctx is None:
        try:
            await browser.close()
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass
        shutil.rmtree(profile_dir, ignore_errors=True)
        raise RuntimeError("app 窗口未打开目标页面（链接无效或被浏览器拦截）")
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        pass
    handle = {
        "app_mode": True, "browser": browser, "context": ctx, "page": page, "pw": None,
        "owned": True, "proc": proc, "profile_dir": str(profile_dir),
        "cdp_port": port, "channel": channel or "", "target_size": [int(width), int(height)],
        "target_pos": [int(x), int(y)], "metrics": {},
    }
    cal = await set_window_bounds_for_page(page, ctx, x, y, width, height, log=log)
    handle["calibration"] = cal
    handle["metrics"] = cal.get("metrics") or {}
    if log and cal.get("metrics", {}).get("avail_w"):
        m = cal["metrics"]
        log(f"[window] app 窗口已就绪：屏幕可用区 {int(m.get('avail_w') or 0)}×{int(m.get('avail_h') or 0)}，"
            f"内容区 {int(m.get('inner_w') or 0)}×{int(m.get('inner_h') or 0)}")
    return handle


def handle_alive(handle):
    """app/normal 句柄存活检测（浏览器连接断开或 app 进程退出 → False）。"""
    if not handle or handle.get("closed"):
        return False
    proc = handle.get("proc")
    if proc is not None:
        try:
            if proc.poll() is not None:
                return False
        except Exception:
            pass
    b = handle.get("browser")
    if b is None:
        return (not handle.get("app_mode")) and (proc is None or proc.poll() is None)
    try:
        if hasattr(b, "is_connected"):
            return bool(b.is_connected())
    except Exception:
        return False
    return True


async def close_browser_handle(handle, log=None):
    """关闭句柄（app 窗口：结束进程 + 断开 CDP + 清理临时 profile；普通句柄：关闭 context/browser/pw）。"""
    if not handle:
        return
    was_open = bool(handle.get("browser_open", True))
    if handle.get("app_mode"):
        proc = handle.get("proc")
        browser = handle.get("browser")
        pw = handle.get("pw")
        page = handle.get("page")
        try:
            if page is not None:
                await page.close()
        except Exception:
            pass
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
            for _ in range(25):
                if proc.poll() is not None:
                    break
                await asyncio.sleep(0.1)
            if proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        if pw is not None:
            try:
                await pw.stop()
            except Exception:
                pass
        pdir = handle.get("profile_dir")
        if pdir:
            shutil.rmtree(pdir, ignore_errors=True)
        handle.update({"browser": None, "context": None, "page": None, "pw": None,
                       "proc": None, "closed": True})
        if log and was_open:
            log("[window] 该账号 app 窗口已关闭")
        return
    # 普通浏览器句柄
    ctx = handle.get("context")
    browser = handle.get("browser")
    pw = handle.get("pw")
    owned = bool(handle.get("owned", True))
    try:
        if ctx is not None:
            await ctx.close()
    except Exception:
        pass
    if owned:
        try:
            if browser is not None:
                await browser.close()
        except Exception:
            pass
        try:
            if pw is not None:
                await pw.stop()
        except Exception:
            pass


async def apply_bounds_to_handle(handle, x, y, width, height, log=None):
    """把已打开窗口移动到 (x,y) 并保持内容区 width×height（CDP）。"""
    if not handle or not handle.get("page") or not handle.get("context"):
        return {"ok": False, "error": "窗口页面不可用"}
    if not handle_alive(handle):
        return {"ok": False, "error": "窗口已关闭"}
    res = await set_window_bounds_for_page(handle["page"], handle["context"], x, y, width, height,
                                           max_rounds=2, log=log)
    if res.get("metrics"):
        handle["metrics"] = res["metrics"]
    handle["target_pos"] = [int(x), int(y)]
    handle["target_size"] = [int(width), int(height)]
    return res


# ────────────────────────── 离线自检 ──────────────────────────

def self_test():
    details, ok = [], True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append("PASS " + msg)
        else:
            ok = False
            details.append("FAIL " + msg)

    d = normalize_layout({})
    check(d["width"] == 273 and d["height"] == 519 and d["scale"] == 1.0 and d["gap"] == 12
          and d["margin"] == 16 and d["columns"] == 3 and d["direction"] == "grid"
          and d["remember_positions"] is True, "默认窗口布局：273×519、缩放 1.0、间距 12、边距 16、默认 3 列（2×3 六窗口）、网格、记住位置")
    check(effective_size({"width": 273, "height": 519, "scale": 1.5}) == (410, 779)
          and effective_size({"width": 273, "height": 519, "scale": 2.0}) == (546, 1038),
          "缩放 1.5x/2x 计算内容尺寸 410×779 / 546×1038")
    bad = normalize_layout({"width": "x", "height": -5, "scale": 99, "gap": -1, "margin": 9999,
                            "columns": 99, "direction": "diagonal",
                            "remember_positions": "false", "screen_width": 0})
    check(MIN_WIDTH <= bad["width"] <= MAX_WIDTH and MIN_HEIGHT <= bad["height"] <= MAX_HEIGHT
          and bad["scale"] == MAX_SCALE and bad["gap"] == 0 and bad["margin"] == 400
          and bad["columns"] == MAX_COLUMNS and bad["direction"] == "grid"
          and bad["remember_positions"] is False, "布局配置范围会被规范化（非法值回退/夹紧）")
    scr = {"x": 0, "y": 0, "width": 1920, "height": 1040, "source": "test"}
    pos4 = compute_layout(4, {"width": 273, "height": 519, "gap": 12, "margin": 16, "columns": 0}, scr)
    fw0, fh0 = default_frame_extents()
    check(len(pos4) == 4 and pos4[0]["x"] == 16 and pos4[0]["y"] == 16
          and pos4[1]["x"] == 16 + 273 + fw0 + 12 and pos4[2]["row"] == 0 and pos4[3]["column"] == 3
          and pos4[0]["width"] == 273 and pos4[0]["height"] == 519
          and pos4[0]["outer_width"] == 273 + fw0 and pos4[0]["outer_height"] == 519 + fh0,
          "网格自动列（columns=0）：1920 宽一行排 4 个 273 宽窗口（步进含外框标题栏/边框避免重叠）")
    pos6 = compute_layout(6, {"width": 273, "height": 519, "gap": 12, "margin": 16}, scr)
    pos7 = compute_layout(7, {"width": 273, "height": 519, "gap": 12, "margin": 16}, scr)
    check(len(pos6) == 6 and pos6[0]["row"] == 0 and pos6[2]["column"] == 2
          and pos6[3]["row"] == 1 and pos6[3]["column"] == 0 and pos6[5]["row"] == 1
          and pos7[6]["row"] == 2 and pos7[6]["column"] == 0,
          "默认 2×3 网格：6 个窗口排成 2 行 × 3 列（第 7 个到第三行）")
    pos_auto6 = compute_layout(6, {"width": 273, "height": 519, "gap": 12, "margin": 16, "columns": 0}, scr)
    check(len(pos_auto6) == 6 and all(p["row"] == 0 for p in pos_auto6),
          "网格自动列（columns=0）：1920 宽一行 6 个窗口")
    pos_narrow = compute_layout(4, {"width": 273, "height": 519, "gap": 10, "margin": 10, "columns": 2},
                                {"x": 0, "y": 0, "width": 800, "height": 900})
    check(pos_narrow[0]["row"] == 0 and pos_narrow[1]["column"] == 1 and pos_narrow[2]["row"] == 1
          and pos_narrow[3]["column"] == 1, "显式列数=2：4 个窗口排成 2×2 网格")
    pos_v = compute_layout(4, {"width": 273, "height": 519, "gap": 12, "margin": 16,
                               "direction": "vertical", "columns": 2}, scr)
    check(pos_v[0]["column"] == 0 and pos_v[1]["column"] == 0 and pos_v[0]["row"] == 0
          and pos_v[1]["row"] == 1 and pos_v[2]["column"] == 1 and pos_v[2]["row"] == 0,
          "竖排方向：按列优先（先填满第 1 列再换第 2 列）")
    pos_h = compute_layout(4, {"width": 273, "height": 519, "gap": 12, "margin": 16,
                               "direction": "horizontal", "columns": 3}, scr)
    check(pos_h[0]["row"] == 0 and pos_h[2]["column"] == 2 and pos_h[3]["row"] == 1
          and pos_h[3]["column"] == 0, "横排方向：一行 3 个后自动换行")
    check(compute_layout(0, {}, scr) == [], "0 个窗口布局返回空列表")
    # 记住上次位置
    saved = {"positions": {"acc_a": {"x": 700, "y": 300, "width": 273, "height": 519}}}
    lay = layout_for_accounts(2, {"remember_positions": True}, scr, keys=["acc_a", "acc_b"],
                              saved=saved)
    check(lay[0]["source"] == "remembered" and lay[0]["x"] == 700 and lay[0]["y"] == 300
          and lay[1]["source"] == "layout", "记住上次位置：已有有效位置复用，新账号按网格分配")
    lay2 = layout_for_accounts(2, {"remember_positions": True}, scr, keys=["acc_a", "acc_b"],
                               saved=saved, force_grid=True)
    check(lay2[0]["source"] == "layout" and lay2[0]["x"] == 16,
          "重新平铺（force_grid）忽略上次位置重新计算网格")
    lay3 = layout_for_accounts(1, {"remember_positions": False}, scr, keys=["acc_a"], saved=saved)
    check(lay3[0]["source"] == "layout", "关闭记住位置时不复用上次位置")
    # 屏幕可用区域覆盖
    wa = detect_work_area({"screen_width": 1600, "screen_height": 900})
    check(wa["width"] == 1600 and wa["height"] == 900 and wa["source"] == "config",
          "屏幕可用区域支持配置覆盖（1600×900）")
    prev = detect_work_area({}, {"x": 0, "y": 0, "width": 1280, "height": 720, "source": "given"})
    pv = layout_preview(2, {"width": 273, "height": 519, "margin": 8, "gap": 8}, prev)
    check(pv["screen"]["width"] == 1280 and pv["cols"] == 2 and pv["fits_screen"] is True
          and "2 个窗口" in pv["summary"], "布局预览：1280×720 两个窗口并排且不超屏")
    # app 启动参数
    args = build_app_args("/opt/chrome", "https://example.invalid/?token=T", 9222,
                          "/tmp/prof", 410, 779, 100, 50)
    joined = " ".join(args)
    check(args[1] == "--app=https://example.invalid/?token=T"
          and "--window-size=410,779" in args and "--window-position=100,50" in args
          and "--remote-debugging-port=9222" in args and "--force-device-scale-factor=1" in args
          and any(a.startswith("--user-data-dir=") for a in args),
          "app 模式参数：--app=<链接> / --window-size / --window-position / 独立 user-data-dir / DPR=1")
    # 外框校正纯函数（Windows 标题栏/边框：outer-inner 差 16/56）
    m = {"inner_w": 257, "inner_h": 463, "outer_w": 273, "outer_h": 519}
    cb = calibrate_bounds(273, 519, m, 100, 50)
    check(cb["width"] == 289 and cb["height"] == 575 and cb["left"] == 100 and cb["top"] == 50
          and cb["frame_w"] == 16 and cb["frame_h"] == 56,
          "实测外框校正：内容区差 16×56 时外框设为 289×575 以保持 273×519 内容")
    m2 = {"inner_w": 273, "inner_h": 519, "outer_w": 273, "outer_h": 519}
    cb2 = calibrate_bounds(273, 519, m2, 0, 0)
    check(cb2["width"] == 273 and cb2["height"] == 519, "无边框时外框尺寸=内容目标")
    # 配置保存/读取（临时配置）
    with tempfile.TemporaryDirectory() as td:
        fp = Path(td) / "config.json"
        fp.write_text(json.dumps({"other": 1}), encoding="utf-8")
        saved_cfg = save_layout({"width": 300, "height": 540, "scale": 1.5, "gap": 8,
                                 "margin": 10, "columns": 2, "direction": "vertical",
                                 "remember_positions": False}, path=fp)
        raw = json.loads(fp.read_text(encoding="utf-8"))
        loaded = load_layout(path=fp)
        check(raw.get("other") == 1 and loaded == saved_cfg and loaded["scale"] == 1.5
              and loaded["columns"] == 2 and loaded["direction"] == "vertical"
              and loaded["remember_positions"] is False,
              "窗口布局保存到 config.json 并保留其它配置项、重新读取一致")
        # 位置保存/读取
        save_positions(td, scr, {"acc_a": {"x": 210, "y": 120, "width": 410, "height": 779}})
        lp = load_positions(td)
        check(lp["positions"]["acc_a"]["x"] == 210 and lp["positions"]["acc_a"]["height"] == 779,
              "上次窗口位置保存/读取（open_verify/window_layout_positions.json）")
    return (not any(str(x).startswith("FAIL") for x in details)), details


if __name__ == "__main__":
    ok, det = self_test()
    for x in det:
        print(x)
    print("WINDOW_LAYOUT_SELF_TEST", "OK" if ok else "FAIL")
