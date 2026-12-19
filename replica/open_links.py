"""直连链接打开器（对应「日常」的开窗）。

给一条或多条已经带 token 的直连链接（如 https://7tu7tu.com/dldl?gid=&pid=&token=），
逐条在 Chromium 里开窗（默认 273×519，与日常一致）。不需要账号密码。
"""
import asyncio
import re

from playwright.async_api import async_playwright

WIN_W, WIN_H = 273, 519


def _mask_url(u):
    return re.sub(r'([?&](?:token|sign|access_token|auth|password|pwd)=)[^&#]*',
                  r'\1***', str(u or ""), flags=re.I)


def _clean(links):
    out = []
    for u in links:
        if not u:
            continue
        u = u.strip()
        if u.startswith("http://") or u.startswith("https://"):
            out.append(u)
    return out


async def open_links(links, headless=False, keep_open=False, timeout_ms=30000, log=print):
    links = _clean(links)
    if not links:
        log("没有有效链接（需 http/https）")
        return []
    pages, urls = [], []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=headless)
        try:
            for i, u in enumerate(links, 1):
                ctx = await browser.new_context(viewport={"width": WIN_W, "height": WIN_H})
                pg = await ctx.new_page()
                try:
                    await pg.goto(u, wait_until="domcontentloaded", timeout=timeout_ms)
                    log(f"[{i}/{len(links)}] 打开成功 -> {_mask_url(pg.url)[:70]}")
                except Exception as e:
                    log(f"[{i}/{len(links)}] 打开失败: {e}")
                pages.append(pg)
            if keep_open and not headless:
                log("窗口已保留；关闭所有窗口或 Ctrl+C 结束。")
                while any(not p.is_closed() for p in pages):
                    await asyncio.sleep(1)
            urls = [p.url for p in pages if not p.is_closed()]
        finally:
            await browser.close()
    return urls