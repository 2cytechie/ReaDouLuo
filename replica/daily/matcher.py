"""模板匹配与点击。

模板来自 客户端/pic（默认 273×519 窗口下截取的按钮小图）。
find() 用 cv2.TM_CCOEFF_NORMED，返回最佳匹配位置与得分；click() 命中后按中心点点击。
"""
import os

import cv2

from . import screen
from .config import candidate_roots, sim_threshold


def _default_pic_dir():
    roots = candidate_roots()
    for r in roots:
        p = os.path.join(r, "客户端", "pic")
        if os.path.isdir(p):
            return os.path.normpath(p)
    return os.path.normpath(os.path.join(roots[-1], "客户端", "pic"))


PIC_DIR = _default_pic_dir()


class TemplateSet:
    def __init__(self, pic_dir=None):
        self.dir = pic_dir or PIC_DIR
        self._cache = {}

    def _path(self, name):
        if not name:
            return None
        for ext in ("", ".bmp", ".png"):
            p = os.path.join(self.dir, str(name) + ext)
            if os.path.exists(p):
                return p
        return None

    def get(self, name):
        if name in self._cache:
            return self._cache[name]
        p = self._path(name)
        if not p:
            raise FileNotFoundError(f"模板不存在: {name!r} 于 {self.dir}")
        img = screen.load_image(p)
        if img is None:
            raise ValueError(f"模板解码失败: {p}")
        self._cache[name] = img
        return img

    def has(self, name):
        """模板文件是否存在（不抛异常；用于禁用缺失模板回退分支）。"""
        return bool(self._path(name))

    def names(self):
        out = []
        try:
            files = sorted(os.listdir(self.dir))
        except OSError:
            return out
        for f in files:
            if f.lower().endswith((".bmp", ".png")):
                out.append(os.path.splitext(f)[0])
        return out

    def find(self, screen_img, name, thresh=None, scales=(1.0,)):
        if screen_img is None or not name:
            return None
        if thresh is None:
            thresh = sim_threshold()
        tmpl = self.get(name)
        best = None
        for s in scales:
            t = tmpl if s == 1.0 else cv2.resize(tmpl, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            if t.shape[0] > screen_img.shape[0] or t.shape[1] > screen_img.shape[1]:
                continue
            res = cv2.matchTemplate(screen_img, t, cv2.TM_CCOEFF_NORMED)
            _, maxv, _, maxl = cv2.minMaxLoc(res)
            if best is None or maxv > best["score"]:
                best = {"score": float(maxv), "x": int(maxl[0]), "y": int(maxl[1]),
                        "w": int(t.shape[1]), "h": int(t.shape[0]), "scale": s}
        if best and best["score"] >= thresh:
            return best
        return None

    def find_any(self, screen_img, names, thresh=None):
        if thresh is None:
            thresh = sim_threshold()
        best_name, best_m = None, None
        for n in names:
            m = self.find(screen_img, n, thresh)
            if m and (best_m is None or m["score"] > best_m["score"]):
                best_name, best_m = n, m
        return best_name, best_m


async def click(page, ts, name, thresh=None, scales=(1.0,), log=print, dry_run=False):
    """截图匹配 name 模板，命中则点击其中心。返回是否点到（dry_run 时只记录不点击）。"""
    if thresh is None:
        thresh = sim_threshold()
    shot = await screen.capture(page)
    m = ts.find(shot, name, thresh, scales)
    if not m:
        log(f"[miss] {name}（未达阈值 {thresh}）")
        return False
    cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2
    if dry_run:
        log(f"[dry-run] 将点击 模板={name} @({cx},{cy}) score={m['score']:.2f}")
        return True
    await page.mouse.click(cx, cy)
    log(f"[click] {name} @({cx},{cy}) score={m['score']:.2f}")
    return True


async def wait_for(page, ts, name, timeout_ms=30000, interval_ms=1000, thresh=None, log=print):
    """轮询等待某模板出现。返回匹配结果或 None。"""
    if thresh is None:
        thresh = sim_threshold()
    waited = 0
    while waited <= timeout_ms:
        shot = await screen.capture(page)
        m = ts.find(shot, name, thresh)
        if m:
            log(f"[ready] {name} 出现 score={m['score']:.2f}")
            return m
        await page.wait_for_timeout(interval_ms)
        waited += interval_ms
    log(f"[timeout] 等待 {name} 超时")
    return None