"""中枢拍卖只读探测（页面内 AuctionProtocol 读取真实商品/价格/威望，不点坐标、不发购买协议）。

实机只读校准（2026-12-20）：`AuctionControl.ins.m_model` / `m_protocol`、`m_auctionGoods` /
`m_nextAuctionGoods`、`AuctionCfgObj.ins`、`BagModel/BagCfgObj`、
`com.game.divinityBoss.model.DivinityPveModel.ins.SCORE_ITEM_ID=1061051` 已核对；非拍卖时段
面板可打开但回包 0 件（空列表）。出价/一口价发送与真实商品回包仍标注「协议路径尚未实机验证」。
本工具只读：
    python -m replica.daily.auction_probe --link-file 链接.txt --out open_verify/auction_probe
    python -m replica.daily.auction_probe --link "https://..." --headless

流程：进入游戏（正常入口导航）→ 页面内调 cm_showCrossAuctionGoods() +
cm_openCrossAuctionPanel(true) 打开面板 → 读取 m_auctionGoods/m_nextAuctionGoods、
AuctionCfgObj 价格（startPrice/finalPrice/increase）与威望余额（auctionType=2 的 SCORE_ITEM_ID）
→ 截图 → 写入 out/probe.json、catalog.json、result.json，并把最近真实商品/价格/威望字段写入
auction_calibration_cfg（不发送任何购买协议、不生成假商品/假记录）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path


def _write(path, data):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


async def probe_auction(link, out_dir=None, headless=False, keep_open=False, channel=None, log=print):
    """进入游戏后只读探测拍卖面板；返回 {ok, entry, probe, out_dir}。"""
    from playwright.async_api import async_playwright
    from .. import window_layout
    from . import paid_actions, tasks
    from .matcher import TemplateSet

    if out_dir is None:
        out_dir = Path("open_verify") / f"auction_probe_{time.strftime('%Y%m%d_%H%M%S')}"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ts = TemplateSet()
    pw = None
    handle = None
    browser = None
    ctx = None
    try:
        pw = await async_playwright().start()
        if headless:
            browser = await pw.chromium.launch(headless=True)
            ctx = await browser.new_context(viewport={"width": 273, "height": 519})
            page = await ctx.new_page()
            await page.goto(link, wait_until="domcontentloaded", timeout=40000)
        else:
            handle = await window_layout.launch_app_window(pw, link, out, 273, 519, 16, 16,
                                                          channel=channel, log=log)
            handle["pw"] = pw
            ctx = handle["context"]
            page = handle["page"]
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=15000)
            except Exception:
                pass
        log("[probe] 进入游戏（正常入口导航，不点击任何购买/拍卖按钮）")
        entry_res = await tasks.run_steps(page, ts, tasks.ENTRY, log=log,
                                          max_popup_rounds=120, dry_run=False)
        entry = entry_res if isinstance(entry_res, dict) else {"ok": bool(entry_res)}
        _write(out / "entry.json", entry)
        if not bool(entry.get("ok")):
            log(f"[probe] 入口未通过（{entry.get('reason') or entry.get('status')}）；无法进入拍卖面板")
            res = {"ok": False, "entry": entry, "out_dir": str(out),
                   "reason": f"入口未通过：{entry.get('reason') or entry.get('status')}",
                   "note": "只读探测未执行；请确认直连链接有效、游戏可进入且未在维护"}
            _write(out / "result.json", res)
            return res
        cache_path = Path.cwd() / "open_verify" / "auction_catalog.json"
        info = await paid_actions.probe_auction_readonly(page, ts, out, log=log, cache_path=cache_path)
        _write(out / "result.json", {
            "ok": bool(info.get("ok")), "readonly": True, "entry": entry, "probe": info,
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "protocol_unverified": True,
            "readonly_verified": True,
            "note": ("只读探测：对象/面板/空列表/威望字段已实机核对（2026-12-20）；"
                     "真实商品回包与出价/一口价发送协议路径尚未实机验证；不点坐标、不发送购买协议"),
        })
        # 打印真实商品样例摘要（不含链接）
        sample = info.get("goods_sample") or []
        print("== 拍卖只读探测摘要 ==")
        print("面板打开:", info.get("opened"), "商品数:", info.get("goods_count"))
        print("威望字段:", (info.get("prestige") or {}).get("path") or "未找到",
              "余额:", (info.get("prestige") or {}).get("value"))
        for g in sample[:3]:
            print(" 样例:", g.get("name"), "一口价:", g.get("finalPrice"), "起拍:", g.get("startPrice"),
                  "加价:", g.get("increase"), "type:", g.get("type"), "bindEndType:", g.get("bindEndType"))
        print("输出目录:", out)
        if keep_open and handle is not None:
            handle["keep_open_requested"] = True
        return {"ok": bool(info.get("ok")), "entry": entry, "probe": info, "out_dir": str(out)}
    except Exception as e:
        res = {"ok": False, "error": f"{type(e).__name__}: {e}", "out_dir": str(out),
               "note": "只读探测异常；未点击任何购买"}
        _write(out / "result.json", res)
        log(f"[probe] 异常: {res['error']}")
        return res
    finally:
        if handle is not None and not handle.get("keep_open_requested"):
            try:
                await window_layout.close_browser_handle(handle)
            except Exception:
                pass
        elif browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        if pw is not None and handle is None:
            try:
                await pw.stop()
            except Exception:
                pass


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m replica.daily.auction_probe",
                                 description="中枢拍卖只读探测（不购买）")
    ap.add_argument("--link", default=None, help="直连链接（不写入日志）")
    ap.add_argument("--link-file", default=None, help="链接文件（默认 链接.txt，读取第一条）")
    ap.add_argument("--out", default=None, help="输出目录（默认 open_verify/auction_probe_时间）")
    ap.add_argument("--headless", action="store_true", help="无头模式（默认独立 app 窗口）")
    ap.add_argument("--channel", default="", help="chrome 使用系统 Chrome；留空使用内置 Chromium")
    a = ap.parse_args(argv)
    link = a.link
    if not link:
        from ..links_io import read_links
        fp = Path(a.link_file) if a.link_file else Path("链接.txt")
        try:
            links = read_links(fp) if fp.exists() else []
        except Exception:
            links = []
        if not links:
            print(f"[probe] 未找到链接：请用 --link 传入或把直连链接放入 {fp}")
            return 2
        link = links[0]
    res = asyncio.run(probe_auction(link, out_dir=a.out, headless=a.headless,
                                    channel=(a.channel or None)))
    return 0 if res.get("ok") else (3 if res.get("entry") else 1)


if __name__ == "__main__":
    raise SystemExit(main())
