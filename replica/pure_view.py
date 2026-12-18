"""纯净游戏画面模式（只显示 Laya canvas，隐藏 7tu7tu 等网页外壳）与坐标换算。

功能：
- 页面注入控制器与样式：隐藏顶部导航/工具栏/悬浮条(smart-button/vsp)/广告/底部说明/客服/二维码/公告外框等，
  只保留主 canvas（Laya canvas，优先 #layaCanvas 或面积最大者），并把 canvas 移到 body 顶层避免被外壳裁剪；
- canvas 铺满窗口可用区域并保持游戏原始比例 273:519（不拉伸；必要时居中留黑边；背景纯黑不露网页背景）；
- 坐标换算：所有点击坐标以「游戏画面逻辑坐标(273×519) → 窗口屏幕坐标(CSS px)」换算，
  `page.mouse.click/move/down/up/dblclick` 在页面安装时自动包装；`screen.capture` 按 canvas 区域裁剪并缩放回 273×519 逻辑图；
- 配置：`客户端/config.json` 的 `game_view_cfg.pure_mode`（默认 True，可关闭用于排查）；
- 快捷隐藏悬浮条：`quick_hide_page(page)` 对当前已打开窗口即时隐藏悬浮条/工具栏（无需重启）。
"""
from __future__ import annotations

import copy
import json
import math
import os
import tempfile
from pathlib import Path

LOGICAL_W = 273
LOGICAL_H = 519
CONFIG_KEY = "game_view_cfg"
DEFAULT_CONFIG = {"pure_mode": True}
BACKGROUND = "#000000"


def normalize_config(raw):
    d = dict(DEFAULT_CONFIG)
    if isinstance(raw, dict):
        pm = raw.get("pure_mode", True)
        if isinstance(pm, str):
            pm = pm.strip().lower() not in ("0", "false", "no", "off", "")
        d["pure_mode"] = bool(pm)
    return d


def _config_path_write():
    envp = os.environ.get("REPLICA_GAME_VIEW_PATH", "").strip()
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


def load_config(path=None):
    p = Path(path) if path else _config_path_write()
    raw = {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            raw = data.get(CONFIG_KEY) or {}
    except (OSError, ValueError):
        raw = {}
    return normalize_config(raw)


def save_config(cfg, path=None):
    p = Path(path) if path else _config_path_write()
    norm = normalize_config(cfg)
    data = {}
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(old, dict):
            data = old
    except (OSError, ValueError):
        data = {}
    data[CONFIG_KEY] = norm
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gv_", suffix=".json", dir=str(p.parent))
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


# ────────────────────────── 坐标换算（纯逻辑，供 selfcheck） ──────────────────────────

def fit_rect(view_w, view_h, logical_w=LOGICAL_W, logical_h=LOGICAL_H, integer_scale=False):
    """计算保持游戏比例 (273:519) 的 canvas 显示矩形（CSS px）：居中留边，铺满可用区域。

    integer_scale=False：按 min(view_w/273, view_h/519) 等比例缩放（1.5x 窗口即 1.5x 铺满）；
    integer_scale=True：仅用 >=1 的整数倍缩放（放大到整数倍，不足时留边）。
    """
    vw = float(view_w or 0)
    vh = float(view_h or 0)
    lw = float(logical_w or LOGICAL_W)
    lh = float(logical_h or LOGICAL_H)
    if vw <= 0 or vh <= 0:
        return {"scale": 1.0, "offset_x": 0.0, "offset_y": 0.0,
                "canvas_w": lw, "canvas_h": lh, "view_w": max(0.0, vw), "view_h": max(0.0, vh),
                "logical_w": lw, "logical_h": lh, "letterboxed": False}
    s = min(vw / lw, vh / lh)
    if integer_scale:
        s = max(1.0, float(math.floor(s)))
    cw, ch = lw * s, lh * s
    ox, oy = (vw - cw) / 2.0, (vh - ch) / 2.0
    return {"scale": s, "offset_x": ox, "offset_y": oy,
            "canvas_w": cw, "canvas_h": ch,
            "view_w": vw, "view_h": vh,
            "logical_w": lw, "logical_h": lh,
            "letterboxed": bool(ox > 0.51 or oy > 0.51)}


def logical_to_screen(x, y, rect):
    """游戏画面逻辑坐标 (273×519) → 窗口屏幕坐标（CSS px）。"""
    r = rect or fit_rect(LOGICAL_W, LOGICAL_H)
    s = float(r.get("scale") or 1.0)
    ox = float(r.get("offset_x") or 0.0)
    oy = float(r.get("offset_y") or 0.0)
    return ox + float(x) * s, oy + float(y) * s


def screen_to_logical(sx, sy, rect):
    """窗口屏幕坐标（CSS px）→ 游戏画面逻辑坐标 (273×519)。"""
    r = rect or fit_rect(LOGICAL_W, LOGICAL_H)
    s = float(r.get("scale") or 1.0)
    ox = float(r.get("offset_x") or 0.0)
    oy = float(r.get("offset_y") or 0.0)
    return (float(sx) - ox) / s, (float(sy) - oy) / s


def crop_resize_box(rect, img_w, img_h, logical_w=LOGICAL_W, logical_h=LOGICAL_H):
    """由 real 截图与纯画面状态计算裁剪框 (x0,y0,x1,y1)（整数、已夹在图像内）。"""
    r = rect or {}
    s = float(r.get("scale") or 0.0)
    if s <= 0:
        return None
    ox = float(r.get("offset_x", r.get("offsetX", 0.0)) or 0.0)
    oy = float(r.get("offset_y", r.get("offsetY", 0.0)) or 0.0)
    cw = float(r.get("canvas_w", r.get("canvasW", 0.0)) or 0.0)
    ch = float(r.get("canvas_h", r.get("canvasH", 0.0)) or 0.0)
    if cw <= 1 or ch <= 1:
        return None
    x0 = max(0, int(round(ox)))
    y0 = max(0, int(round(oy)))
    wpx = max(1, int(round(cw)))
    hpx = max(1, int(round(ch)))
    x1 = min(int(img_w), x0 + wpx)
    y1 = min(int(img_h), y0 + hpx)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return x0, y0, x1, y1


# ────────────────────────── 页面注入控制器 ──────────────────────────

QUICK_HIDE_SELECTORS = (
    "#vspBox, .smart-button, .vsp_left, .vsp_right, [class*='vsp_'], [id*='vspBox'], "
    "[class*='smart-button'], [id*='smart-button'], [class*='toolbar'], [class*='tool-bar'], "
    "[class*='kefu'], [class*='qrcode'], [class*='advert'], [class*='download-bar'], "
    "[class*='float-bar'], [class*='floatBar'], [class*='suspend']"
)


def build_init_script(pure_mode=True):
    """返回页面初始化脚本（IIFE 表达式）：安装 window.__replicaPureView 控制器。"""
    pure_js = "true" if pure_mode else "false"
    qsel = QUICK_HIDE_SELECTORS
    return r"""(function () {
  if (window.__replicaPureView && window.__replicaPureView.__v === 1) {
    try { window.__replicaPureView.setConfig({ pure: __PURE__ }); } catch (e) {}
    return window.__replicaPureView.state();
  }
  var LOGW = 273, LOGH = 519;
  var cfg = { pure: __PURE__, quickHide: false };
  var state = { pure: cfg.pure, quickHide: false, canvasFound: false, scale: 1, offsetX: 0, offsetY: 0,
                canvasW: 0, canvasH: 0, viewW: 0, viewH: 0, letterboxed: false,
                canvasId: '', pureApplied: false };
  var canvas = null;
  var lastCss = null;
  function fit(vw, vh) {
    if (!(vw > 0) || !(vh > 0)) return { scale: 1, offsetX: 0, offsetY: 0, canvasW: LOGW, canvasH: LOGH, lb: false };
    var s = Math.min(vw / LOGW, vh / LOGH);
    var cw = LOGW * s, ch = LOGH * s;
    var ox = (vw - cw) / 2, oy = (vh - ch) / 2;
    return { scale: s, offsetX: ox, offsetY: oy, canvasW: cw, canvasH: ch, lb: (ox > 0.51 || oy > 0.51) };
  }
  function ensureStyle() {
    var st = document.getElementById('replica-pure-style');
    if (!st) {
      st = document.createElement('style');
      st.id = 'replica-pure-style';
      (document.head || document.documentElement).appendChild(st);
    }
    return st;
  }
  function findCanvas() {
    var cands = [];
    try { cands = Array.prototype.slice.call(document.querySelectorAll('canvas')); } catch (e) { return null; }
    if (!cands.length) return null;
    var best = null, bestArea = -1;
    for (var i = 0; i < cands.length; i++) {
      var c = cands[i], area = (c.width || 1) * (c.height || 1);
      try { var r = c.getBoundingClientRect(); area = Math.max(area, r.width * r.height); } catch (e) {}
      if (c.id === 'layaCanvas') area += 1e15;
      if (area > bestArea) { bestArea = area; best = c; }
    }
    return best;
  }
  var QUICK_SEL = "__QSEL__";
  function quickHideDom() {
    try {
      var els = document.querySelectorAll(QUICK_SEL);
      for (var i = 0; i < els.length; i++) {
        if (els[i].tagName !== 'CANVAS') els[i].style.setProperty('display', 'none', 'important');
      }
    } catch (e) {}
    try {
      var kids = Array.prototype.slice.call(document.body.children || []);
      for (var j = 0; j < kids.length; j++) {
        var el = kids[j];
        if (el.tagName === 'CANVAS' || el === canvas) continue;
        if (canvas && el.contains(canvas)) continue;
        var cs = getComputedStyle(el);
        if (cs.position === 'fixed' || cs.position === 'sticky') el.style.setProperty('display', 'none', 'important');
      }
    } catch (e) {}
  }
  function apply() {
    var vw = window.innerWidth || LOGW, vh = window.innerHeight || LOGH;
    state.viewW = vw; state.viewH = vh;
    state.quickHide = !!cfg.quickHide;
    var st = ensureStyle();
    if (!cfg.pure) {
      state.pure = false; state.pureApplied = false;
      var qcss = cfg.quickHide ? ("html,body{background:#000 !important;} " + QUICK_SEL + "{display:none !important;visibility:hidden !important;}") : "";
      if (lastCss !== qcss) { st.textContent = qcss; lastCss = qcss; }
      if (cfg.quickHide) quickHideDom();
      var c0 = canvas || findCanvas();
      if (c0) {
        canvas = c0;
        try {
          var r0 = c0.getBoundingClientRect();
          state.canvasFound = r0.width > 1 && r0.height > 1;
          if (state.canvasFound) {
            state.scale = r0.width / LOGW; state.offsetX = r0.left; state.offsetY = r0.top;
            state.canvasW = r0.width; state.canvasH = r0.height; state.letterboxed = false;
            state.canvasId = c0.id || '';
          }
        } catch (e) {}
      } else { state.canvasFound = false; }
      return state;
    }
    var c = canvas || findCanvas();
    if (!c) { state.canvasFound = false; return state; }
    if (c !== canvas) {
      canvas = c;
      try {
        if (canvas.parentNode !== document.body && document.body) document.body.appendChild(canvas);
      } catch (e) {}
      try {
        canvas.classList.add('pure-game-canvas');
        canvas.setAttribute('data-pure-game', '1');
        canvas.style.setProperty('visibility', 'visible', 'important');
      } catch (e) {}
    }
    var g = fit(vw, vh);
    state.pure = true; state.pureApplied = true; state.canvasFound = true;
    state.scale = g.scale; state.offsetX = g.offsetX; state.offsetY = g.offsetY;
    state.canvasW = g.canvasW; state.canvasH = g.canvasH; state.letterboxed = g.lb;
    state.canvasId = canvas.id || '';
    var css = "html,body{margin:0 !important;padding:0 !important;width:100vw !important;height:100vh !important;" +
      "min-width:0 !important;min-height:0 !important;overflow:hidden !important;background:__BG__ !important;font-size:0 !important;}" +
      "body > *:not(canvas.pure-game-canvas){display:none !important;visibility:hidden !important;}" +
      "canvas:not(.pure-game-canvas){display:none !important;visibility:hidden !important;}" +
      "canvas.pure-game-canvas{display:block !important;visibility:visible !important;opacity:1 !important;" +
      "position:fixed !important;left:" + g.offsetX + "px !important;top:" + g.offsetY + "px !important;" +
      "width:" + g.canvasW + "px !important;height:" + g.canvasH + "px !important;" +
      "max-width:none !important;max-height:none !important;min-width:0 !important;min-height:0 !important;" +
      "margin:0 !important;padding:0 !important;border:0 !important;background:__BG__ !important;" +
      "z-index:2147483647 !important;transform:none !important;object-fit:fill !important;}";
    if (lastCss !== css) { st.textContent = css; lastCss = css; }
    return state;
  }
  var api = {
    __v: 1,
    state: function () { return JSON.parse(JSON.stringify(state)); },
    mapPoint: function (x, y) {
      if (!state.canvasFound || !state.scale) return [x, y];
      return [state.offsetX + x * state.scale, state.offsetY + y * state.scale];
    },
    screenToLogical: function (x, y) {
      if (!state.canvasFound || !state.scale) return [x, y];
      return [(x - state.offsetX) / state.scale, (y - state.offsetY) / state.scale];
    },
    setConfig: function (nc) {
      if (nc && typeof nc.pure === 'boolean') cfg.pure = nc.pure;
      if (nc && typeof nc.quickHide === 'boolean') cfg.quickHide = nc.quickHide;
      apply();
      return api.state();
    },
    apply: apply,
    quickHide: function () { cfg.quickHide = true; apply(); return api.state(); },
    fit: fit
  };
  window.__replicaPureView = api;
  var ticking = false;
  function tick() {
    if (ticking) return;
    ticking = true;
    try { apply(); } catch (e) {}
    ticking = false;
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', tick);
  window.addEventListener('resize', function () { tick(); });
  try {
    var mo = new MutationObserver(function () { tick(); });
    var startObs = function () { try { mo.observe(document.body || document.documentElement, { childList: true, subtree: true }); } catch (e) {} };
    if (document.body) startObs(); else document.addEventListener('DOMContentLoaded', startObs);
  } catch (e) {}
  tick();
  try { setInterval(tick, 500); } catch (e) {}
  return api.state();
})()""".replace("__PURE__", pure_js).replace("__QSEL__", qsel).replace("__BG__", BACKGROUND)


# ────────────────────────── 页面安装/快捷隐藏/状态/截图辅助 ──────────────────────────

async def install_page(page, pure_mode=True):
    """在页面安装纯净模式控制器并包装 page.mouse（幂等）。返回初始 state dict。"""
    script = build_init_script(bool(pure_mode))
    try:
        await page.add_init_script(script)
    except Exception:
        pass
    state = None
    try:
        state = await page.evaluate(script)
    except Exception:
        state = None
    try:
        mouse = page.mouse
        if not getattr(mouse, "_replica_pure_mouse", False):
            orig_click = mouse.click
            orig_move = mouse.move
            orig_down = mouse.down
            orig_up = mouse.up
            orig_dbl = mouse.dblclick

            async def _mapped_xy(x, y):
                try:
                    pt = await page.evaluate(
                        "(p)=>{var v=window.__replicaPureView; return v&&v.mapPoint?v.mapPoint(p[0],p[1]):[p[0],p[1]];}",
                        [x, y])
                    if isinstance(pt, (list, tuple)) and len(pt) == 2:
                        return float(pt[0]), float(pt[1])
                except Exception:
                    pass
                return x, y

            async def _click(x, y, *a, **kw):
                sx, sy = await _mapped_xy(x, y)
                return await orig_click(sx, sy, *a, **kw)

            async def _move(x, y, *a, **kw):
                sx, sy = await _mapped_xy(x, y)
                return await orig_move(sx, sy, *a, **kw)

            async def _dblclick(x, y, *a, **kw):
                sx, sy = await _mapped_xy(x, y)
                return await orig_dbl(sx, sy, *a, **kw)

            mouse.click = _click
            mouse.move = _move
            mouse.dblclick = _dblclick
            mouse.down = orig_down
            mouse.up = orig_up
            mouse._replica_pure_mouse = True
    except Exception:
        pass
    return state if isinstance(state, dict) else {}


async def get_state(page):
    try:
        st = await page.evaluate("() => { var v = window.__replicaPureView; return v && v.state ? v.state() : null; }")
        return st if isinstance(st, dict) else None
    except Exception:
        return None


async def map_point(page, x, y):
    """逻辑坐标(273×519) → 页面屏幕坐标；页面未安装控制器时原样返回。"""
    try:
        pt = await page.evaluate(
            "(p)=>{var v=window.__replicaPureView; return v&&v.mapPoint?v.mapPoint(p[0],p[1]):[p[0],p[1]];}",
            [x, y])
        if isinstance(pt, (list, tuple)) and len(pt) == 2:
            return float(pt[0]), float(pt[1])
    except Exception:
        pass
    return float(x), float(y)


async def quick_hide_page(page):
    """即时隐藏当前窗口悬浮条/工具栏（不需要重启任务）。返回 state dict。"""
    js = r"""(function () {
      var v = window.__replicaPureView;
      if (v && v.quickHide) return v.quickHide();
      var st = document.getElementById('replica-quick-hide-style');
      if (!st) { st = document.createElement('style'); st.id = 'replica-quick-hide-style'; (document.head || document.documentElement).appendChild(st); }
      st.textContent = "__QSEL__{display:none !important;visibility:hidden !important;}";
      try {
        var kids = Array.prototype.slice.call(document.body.children || []);
        for (var i = 0; i < kids.length; i++) {
          var el = kids[i];
          if (el.tagName === 'CANVAS') continue;
          var cs = getComputedStyle(el);
          if (cs.position === 'fixed' || cs.position === 'sticky') el.style.setProperty('display', 'none', 'important');
        }
      } catch (e) {}
      return { quickHide: true, fallback: true };
    })()""".replace("__QSEL__", QUICK_HIDE_SELECTORS)
    try:
        return await page.evaluate(js)
    except Exception:
        return {"quickHide": False}


async def set_pure_live(page, pure_mode):
    """在当前窗口即时切换纯净模式（调试用）；返回 state。"""
    try:
        return await page.evaluate("(p)=>{var v=window.__replicaPureView; if(v&&v.setConfig) return v.setConfig({pure:!!p}); return null;}", bool(pure_mode))
    except Exception:
        return None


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

    d = normalize_config({})
    check(d["pure_mode"] is True and normalize_config({"pure_mode": "false"})["pure_mode"] is False,
          "纯净模式配置默认开启，可显式关闭（用于排查）")
    r1 = fit_rect(273, 519)
    check(abs(r1["scale"] - 1.0) < 1e-6 and r1["offset_x"] == 0 and r1["offset_y"] == 0
          and r1["canvas_w"] == 273 and r1["canvas_h"] == 519 and r1["letterboxed"] is False,
          "坐标换算 1x：273×519 窗口 canvas 铺满无偏移")
    x, y = logical_to_screen(120, 250, r1)
    check(abs(x - 120) < 1e-6 and abs(y - 250) < 1e-6, "坐标换算 1x：逻辑点 (120,250) → 屏幕 (120,250)")
    r15 = fit_rect(409.5, 778.5)
    x15, y15 = logical_to_screen(100, 200, r15)
    check(abs(r15["scale"] - 1.5) < 1e-6 and abs(x15 - 150) < 1e-6 and abs(y15 - 300) < 1e-6
          and r15["letterboxed"] is False,
          "坐标换算 1.5x：逻辑点 (100,200) → 屏幕 (150,300)，canvas 1.5 倍铺满")
    lx, ly = screen_to_logical(x15, y15, r15)
    check(abs(lx - 100) < 1e-6 and abs(ly - 200) < 1e-6, "坐标换算 1.5x：屏幕→逻辑逆变换正确")
    r15r = fit_rect(410, 779)
    check(abs(r15r["scale"] - 779.0 / 519.0) < 1e-6
          and abs(r15r["offset_x"] - (410 - 273 * r15r["scale"]) / 2) < 1e-6
          and r15r["canvas_h"] <= 779 + 1e-6 and r15r["letterboxed"] is False,
          "1.5x 取整窗口 410×779：按比例取小值缩放（亚像素微留边），不拉伸")
    rl = fit_rect(600, 519)
    check(abs(rl["scale"] - 1.0) < 1e-6 and abs(rl["offset_x"] - 163.5) < 1e-6
          and rl["offset_y"] == 0 and rl["letterboxed"] is True,
          "留边居中：600×519 窗口按 273×519 居中，左右各留 163.5px 黑边")
    xl, yl = logical_to_screen(10, 20, rl)
    check(abs(xl - 173.5) < 1e-6 and abs(yl - 20) < 1e-6,
          "留边居中：逻辑点 (10,20) → 屏幕 (173.5,20)（含居中偏移）")
    lx2, ly2 = screen_to_logical(173.5, 20, rl)
    check(abs(lx2 - 10) < 1e-6 and abs(ly2 - 20) < 1e-6, "留边居中：屏幕→逻辑逆变换正确")
    rh = fit_rect(400, 900)
    check(abs(rh["scale"] - 400.0 / 273.0) < 1e-6
          and abs(rh["canvas_h"] - 519 * 400.0 / 273.0) < 1e-6
          and abs(rh["offset_y"] - (900 - 519 * 400.0 / 273.0) / 2) < 1e-6
          and rh["letterboxed"] is True,
          "竖向留边：400×900 窗口按宽 400 缩放、上下居中黑边（保持比例）")
    ri = fit_rect(500, 900, integer_scale=True)
    check(ri["scale"] == 1.0 and ri["canvas_w"] == 273 and ri["canvas_h"] == 519
          and ri["letterboxed"] is True,
          "整数倍缩放模式：500×900 仅放大到 1 倍整数（273×519）居中留边")
    box = crop_resize_box(rl, 600, 519)
    check(box == (164, 0, 437, 519), "逻辑截图裁剪框：留边居中时裁剪 canvas 区域 (164,0)-(437,519)")
    js_on = build_init_script(True)
    js_off = build_init_script(False)
    check("__replicaPureView" in js_on and "pure-game-canvas" in js_on
          and "body > *:not(canvas.pure-game-canvas)" in js_on
          and "#vspBox" in js_on and "smart-button" in js_on
          and "var cfg = { pure: true" in js_on and "var cfg = { pure: false" in js_off,
          "注入脚本：默认纯净模式隐藏非 canvas 外壳（vspBox/smart-button 等）并保留关闭分支")
    with tempfile.TemporaryDirectory() as td:
        fp = Path(td) / "config.json"
        fp.write_text(json.dumps({"other": 1}), encoding="utf-8")
        saved = save_config({"pure_mode": False}, path=fp)
        raw = json.loads(fp.read_text(encoding="utf-8"))
        loaded = load_config(path=fp)
        check(raw.get("other") == 1 and saved["pure_mode"] is False
              and loaded["pure_mode"] is False and raw.get(CONFIG_KEY, {}).get("pure_mode") is False,
              "画面设置保存到 config.json 的 game_view_cfg 并保留其它配置项")
    return (not any(str(x).startswith("FAIL") for x in details)), details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("PURE_VIEW_SELF_TEST", "OK" if okk else "FAIL")
