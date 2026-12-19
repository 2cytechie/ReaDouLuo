"""开链接 + 跑日常步骤（图像匹配点击）。"""
import asyncio

import cv2
from playwright.async_api import async_playwright

from . import screen
from .config import sim_threshold
from .matcher import TemplateSet, wait_for
from .tasks import ENTRY, REWARD_POPUP_MAX_ROUNDS, run_steps

_VIEW = {"width": 273, "height": 519}


def _safe(link):
    i = link.find("token=")
    return link[:i] + "token=***" if i >= 0 else link


async def entry_and_shot(link, out_path, headless=False, log=print):
    """跑入口流程（关公告→勾协议→进入游戏）后截图，用于主界面校准。"""
    ts = TemplateSet()
    pw = await async_playwright().start()
    browser = None
    try:
        browser = await pw.chromium.launch(headless=headless)
        ctx = await browser.new_context(viewport=_VIEW)
        page = await ctx.new_page()
        log(f"打开: {_safe(link)}")
        await page.goto(link, wait_until="domcontentloaded", timeout=40000)
        await page.wait_for_timeout(12000)
        await run_steps(page, ts, ENTRY, log=log)
        # 若仍在欢迎页（进入游戏仍可见），用模板勾协议 + 进入游戏，多试几次
        for _ in range(4):
            shot = await screen.capture(page)
            m = ts.find(shot, "进入游戏", 0.5)
            if not m:
                break
            ag = ts.find(shot, "同意协议", 0.45)
            if ag:
                await page.mouse.click(ag["x"] + ag["w"] // 2, ag["y"] + ag["h"] // 2)
                await page.wait_for_timeout(500)
            await page.mouse.click(m["x"] + m["w"] // 2, m["y"] + m["h"] // 2)
            await page.wait_for_timeout(3000)
        await page.wait_for_timeout(10000)
        img = await screen.capture(page)
        screen.save_image(out_path, img)
        log(f"主界面截图已保存: {out_path} size={img.shape}")
        return out_path
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        try:
            await pw.stop()
        except Exception:
            pass


async def run(link, steps, pic_dir=None, headless=False, keep=False,
              ready_template=None, ready_timeout_ms=60000, thresh=None, end_shot=None,
              max_popup_rounds=REWARD_POPUP_MAX_ROUNDS, dry_run=False, log=print):
    if thresh is None:
        thresh = sim_threshold()
    ts = TemplateSet(pic_dir)
    pw = await async_playwright().start()
    browser = None
    try:
        browser = await pw.chromium.launch(headless=headless)
        ctx = await browser.new_context(viewport=_VIEW)
        page = await ctx.new_page()
        log(f"打开: {_safe(link)}")
        if dry_run:
            log("[dry-run] 演练模式：所有点击只记录将要点击的模板/坐标/分数，不实际点击")
        await page.goto(link, wait_until="domcontentloaded", timeout=40000)
        if ready_template:
            await wait_for(page, ts, ready_template, timeout_ms=ready_timeout_ms, thresh=thresh, log=log)
        ok = await run_steps(page, ts, steps, log=log, max_popup_rounds=max_popup_rounds, dry_run=dry_run)
        log("任务执行结束" + ("（成功）" if ok else "（中途停止）") + (" [dry-run]" if dry_run else ""))
        if end_shot:
            if not dry_run:
                await page.wait_for_timeout(400)
            img = await screen.capture(page)
            screen.save_image(end_shot, img)
            log(f"结束截图已保存: {end_shot}")
        if keep and not headless:
            log("窗口保留中；关闭窗口或 Ctrl+C 结束。")
            while any(not p.is_closed() for p in ctx.pages):
                await asyncio.sleep(1)
        return ok
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        try:
            await pw.stop()
        except Exception:
            pass


async def screenshot_only(link, out_path, headless=False, wait_ms=8000, log=print):
    pw = await async_playwright().start()
    browser = None
    try:
        browser = await pw.chromium.launch(headless=headless)
        ctx = await browser.new_context(viewport=_VIEW)
        page = await ctx.new_page()
        log(f"打开: {_safe(link)}")
        await page.goto(link, wait_until="domcontentloaded", timeout=40000)
        await page.wait_for_timeout(wait_ms)
        img = await screen.capture(page)
        screen.save_image(out_path, img)
        log(f"截图已保存: {out_path} size={img.shape}")
        return out_path
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        try:
            await pw.stop()
        except Exception:
            pass


async def run_claim_daytask(link, titles, out_dir, headless=True,
                            max_popup_rounds=REWARD_POPUP_MAX_ROUNDS, dry_run=False,
                            allow_purchase_related=False, allow_consumable=False,
                            allow_paid=False, log=print):
    """通用运行时框架：进入游戏 → 打开每日必做 → 按标题逐行领取并验证。"""
    from . import framework
    ts = TemplateSet()
    out_path = __import__("pathlib").Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    policy = framework.SafetyPolicy(allow_purchase_related=allow_purchase_related,
                                    allow_consumable=allow_consumable, allow_paid=allow_paid)
    results = []
    pw = await async_playwright().start()
    browser = None
    try:
        browser = await pw.chromium.launch(headless=headless)
        ctx = await browser.new_context(viewport=_VIEW)
        page = await ctx.new_page()
        log(f"打开: {_safe(link)}")
        await page.goto(link, wait_until="domcontentloaded", timeout=40000)
        ok = await run_steps(page, ts, ENTRY, log=log, max_popup_rounds=max_popup_rounds, dry_run=dry_run)
        log(f"ENTRY ok={ok}")
        if not ok:
            summary = {"ok": False, "reason": "ENTRY 失败", "results": []}
            (out_path / "summary.json").write_text(__import__("json").dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
            return summary
        nav = await framework.open_daytask_panel(page, ts, log=log, dry_run=dry_run)
        log("[nav] DayTaskPanel " + __import__("json").dumps(nav, ensure_ascii=False))
        if not nav.get("ok"):
            summary = {"ok": False, "reason": nav.get("reason", "DayTaskPanel 未打开"), "results": []}
            (out_path / "summary.json").write_text(__import__("json").dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
            return summary
        for i, title in enumerate(titles):
            title = title.strip()
            if not title:
                continue
            log(f"=== [{i+1}/{len(titles)}] {title} ===")
            r = await framework.claim_daytask_row(
                page, ts, title, out_dir=out_path, policy=policy, dry_run=dry_run,
                prefix=f"{i+1:02d}", log=log)
            results.append(r)
            if not r.get("ok"):
                log(f"[stop] {title} 未成功（{r.get('aborted') or (r.get('verify') or {}).get('reason')}），本批停止，不继续点击其他行")
                break
        summary = {"ok": all(r.get("ok") for r in results) if results else False,
                   "results": results}
        (out_path / "summary.json").write_text(__import__("json").dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        return summary
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        try:
            await pw.stop()
        except Exception:
            pass


async def run_claim_sign(link, out_dir, headless=True,
                         max_popup_rounds=REWARD_POPUP_MAX_ROUNDS, dry_run=False, log=print):
    """通用运行时框架：进入游戏 → 活动福利 → 签到页 → 按运行时数据领取当前签到格。"""
    from . import framework
    ts = TemplateSet()
    out_path = __import__("pathlib").Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    pw = await async_playwright().start()
    browser = None
    try:
        browser = await pw.chromium.launch(headless=headless)
        ctx = await browser.new_context(viewport=_VIEW)
        page = await ctx.new_page()
        log(f"打开: {_safe(link)}")
        await page.goto(link, wait_until="domcontentloaded", timeout=40000)
        ok = await run_steps(page, ts, ENTRY, log=log, max_popup_rounds=max_popup_rounds, dry_run=dry_run)
        log(f"ENTRY ok={ok}")
        if not ok:
            summary = {"ok": False, "reason": "ENTRY 失败"}
        else:
            nav = await framework.open_sign_view(page, ts, log=log, dry_run=dry_run)
            log("[nav] SignView " + __import__("json").dumps(nav, ensure_ascii=False))
            if not nav.get("ok"):
                summary = {"ok": False, "reason": nav.get("reason", "签到页未打开"), "nav": nav}
            else:
                summary = await framework.claim_sign(page, ts, out_dir=out_path, dry_run=dry_run, log=log)
                summary["nav"] = nav
        (out_path / "summary.json").write_text(__import__("json").dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        return summary
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        try:
            await pw.stop()
        except Exception:
            pass