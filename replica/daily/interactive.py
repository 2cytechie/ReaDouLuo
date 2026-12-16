"""交互式截图（校准主界面用）。

打开一条直连链接（可见窗口），你手动勾协议/进入游戏/打开任意界面；
回到终端按回车 = 截一张图，存到 replica/_cap_N.png；输入 q 回车 = 结束。

用法：
  python -m replica.daily.interactive --file "D:/斗罗大陆/链接.txt"
  python -m replica.daily.interactive "<直连链接>"
"""
import argparse
import os

import cv2
import numpy as np
from playwright.sync_api import sync_playwright

from ..links_io import read_links
from . import screen


def main(argv=None):
    ap = argparse.ArgumentParser(prog="interactive", description="交互式截图校准")
    ap.add_argument("link", nargs="?", default=None)
    ap.add_argument("--file", help="从文件读取链接（取第一条）")
    ap.add_argument("--outdir", default=None, help="截图目录，默认 replica/")
    ap.add_argument("--start", type=int, default=0, help="起始编号")
    a = ap.parse_args(argv)

    link = a.link
    if not link and a.file:
        ls = read_links(a.file)
        link = ls[0] if ls else None
    if not link:
        print("需要 link 或 --file")
        return
    outdir = a.outdir or os.path.join(os.path.dirname(__file__), "..")

    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=False)
        ctx = b.new_context(viewport={"width": 273, "height": 519})
        pg = ctx.new_page()
        i = link.find("token=")
        print("打开:", (link[:i] + "token=***") if i >= 0 else link)
        pg.goto(link, wait_until="domcontentloaded", timeout=40000)
        print("请在弹出的窗口里操作（勾协议 / 进入游戏 / 打开日常面板等）。")
        print("回到本终端：直接回车 = 截图；输入 q 回车 = 结束。")
        n = a.start
        while True:
            try:
                cmd = input("> ").strip().lower()
            except EOFError:
                break
            if cmd == "q":
                break
            png = pg.screenshot(type="png")
            img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
            path = os.path.normpath(os.path.join(outdir, f"_cap_{n}.png"))
            screen.save_image(path, img)
            print("已保存", path, img.shape)
            n += 1
        b.close()


if __name__ == "__main__":
    main()