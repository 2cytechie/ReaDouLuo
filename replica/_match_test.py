"""Probe which pic templates match each real daily panel, with scores + centers."""
import os
import sys
import cv2
import numpy as np

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_here))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from replica.daily.matcher import TemplateSet

SRC = _here
ts = TemplateSet()

CANDIDATES = [
    "特训", "摇钱树", "签到", "每日必做", "活动福利", "邮件", "拟态领取",
    "免费特训", "免费招财", "一键领取", "领取", "全部领取", "返回", "点击返回",
    "关闭弹窗", "关闭3", "确认", "确定", "使用1", "使用2", "宗门", "宗门宝库",
    "背包", "魂环强化", "分解", "斗魂场", "猎魂森林", "魂兽森林", "武魂",
    "更多", "海神九考", "杀戮之都", "学院试炼（文字）", "宝箱", "纳物袋",
]
SCALES = (0.9, 1.0, 1.1)


def load(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


for n in range(0, 6):
    p = os.path.join(SRC, f"_cap_{n}.png")
    if not os.path.exists(p):
        continue
    img = load(p)
    print(f"\n===== _cap_{n}.png =====")
    hits = []
    for name in CANDIDATES:
        try:
            m = ts.find(img, name, thresh=0.55, scales=SCALES)
        except Exception as e:
            print("  ERR", name, e)
            continue
        if m:
            cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2
            hits.append((m["score"], name, cx, cy, m["w"], m["h"], m.get("scale")))
    hits.sort(reverse=True)
    for score, name, cx, cy, w, h, sc in hits:
        print(f"  {score:.3f}  {name:<10} center=({cx},{cy}) size={w}x{h} scale={sc}")
