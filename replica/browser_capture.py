"""浏览器驱动登录抓取（Playwright，含诊断模式）。

debug=True 时额外采集：每阶段页面/iframe 结构（输入框/按钮/标题）、Cookie 名、localStorage 键、
含 token/time/sign 的网络请求。用于本地实测校准（值一律脱敏）。
不使用任何厂商硬编码密钥，也不做指纹规避。
"""
import re
from urllib.parse import parse_qs, urlparse

from playwright.async_api import async_playwright

from .platforms import get

_NAMES = ("u_token", "g_token", "access_token", "token", "time", "sign", "gid", "pid")
_AGREE_RE = re.compile(r"同意|已阅读|用户协议|隐私政策")
_ENTER_RE = re.compile(r"进入游戏|开始游戏")

_SNAP_JS = r"""() => {
  const vis = el => { try { const r=el.getBoundingClientRect(); const s=getComputedStyle(el);
    return r.width>0 && r.height>0 && s.visibility!=='hidden' && s.display!=='none'; } catch(e){ return false; } };
  const inputs=[...document.querySelectorAll('input,textarea')].filter(vis).map(e=>({
     tag:e.tagName.toLowerCase(), type:e.type||'', name:e.name||'', id:e.id||'',
     placeholder:e.placeholder||'', cls:(e.className||'').toString().slice(0,60)}));
  const buttons=[...document.querySelectorAll('button,a,[role=button],input[type=submit]')]
     .filter(vis).map(e=>(e.innerText||e.value||'').trim()).filter(Boolean).slice(0,40);
  return {url:location.href, title:document.title, inputs, buttons};
}"""


def _mask(v):
    if not v:
        return v
    v = str(v)
    return v if len(v) <= 6 else f"{v[:2]}…{v[-2:]}(len={len(v)})"


def _harvest(cap, text):
    if not text:
        return
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8", "ignore")
        except Exception:
            return
    try:
        q = parse_qs(urlparse(text).query)
        for k, vv in q.items():
            if k in _NAMES and vv:
                cap.setdefault(k, vv[0])
    except Exception:
        pass
    for k, v in re.findall(
            r'(u_token|g_token|access_token|token|time|sign|gid|pid)["\']?\s*[=:]\s*["\']?([A-Za-z0-9%+/=_\-]{2,})',
            text, re.I):
        if k.lower() in _NAMES:
            cap.setdefault(k, v)


async def _snapshot(target, stage, extra=None):
    d = {"stage": stage}
    try:
        info = await target.evaluate(_SNAP_JS)
        d.update(info)
    except Exception as e:
        d["error"] = str(e)
    if extra:
        d.update(extra)
    return d


def _targets(page):
    return [page] + list(page.frames)


async def _fill(page, sel, account, password, log):
    for t in _targets(page):
        try:
            acc = t.locator(sel["account"])
            if await acc.count():
                await acc.first.fill(account, timeout=5000)
                pw = t.locator(sel["password"])
                if await pw.count():
                    await pw.first.fill(password, timeout=5000)
                log("已填写账号密码")
                return True
        except Exception:
            continue
    log("[!] 未找到登录表单（用 --debug 看页面结构，或关 --headless 观察）")
    return False


async def _agree(page, sel, log):
    for t in _targets(page):
        try:
            loc = t.get_by_text(_AGREE_RE)
            if await loc.count():
                await loc.first.click(timeout=2000)
                log("已点协议文本")
                return
        except Exception:
            pass
    for t in _targets(page):
        try:
            loc = t.locator(sel["agree"])
            if await loc.count():
                await loc.first.click(timeout=2000)
                return
        except Exception:
            pass


async def _login(page, sel, log):
    for t in _targets(page):
        try:
            loc = t.locator(sel["login"])
            if await loc.count():
                await loc.first.click(timeout=6000)
                log("已点击登录")
                return True
        except Exception:
            pass
    log("[!] 未找到登录按钮")
    return False


async def _enter_game(page, sel, small_account, log):
    try:
        loc = page.get_by_text(_ENTER_RE)
        if not await loc.count():
            loc = page.locator(sel["enter_game"])
        n = await loc.count()
        if n:
            idx = min(max(int(small_account) - 1, 0), n - 1) if small_account not in (None, "", 0) else 0
            await loc.nth(idx).click(timeout=8000)
            log(f"进入第 {idx + 1} 个（共 {n}）")
    except Exception as e:
        log(f"[!] 进游戏失败: {e}")


async def capture(platform_key, account, password, gid=None, small_account=None,
                  headless=True, timeout_ms=40000, debug=False, log=print):
    cfg = get(platform_key)
    p = dict(cfg.get("params") or {})
    gid = gid if gid not in (None, "") else p.get("gid", "")
    ag = p.get("ag", "")
    url = cfg["login_url"].format(gid=gid, ag=ag) if "{" in cfg["login_url"] else cfg["login_url"]

    cap = {}
    diag = {"platform": platform_key, "login_url": url, "stages": [], "cookie_names": [], "localstorage_keys": [], "events": []} if debug else None
    sel = cfg["selectors"]

    async def snap(target, stage):
        if diag is not None:
            diag["stages"].append(await _snapshot(target, stage))

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=headless)
        ctx = await browser.new_context()

        def attach(pg):
            def on_req(r):
                _harvest(cap, f"{r.url} {r.post_data or ''}")
                if diag is not None and re.search(r"(token|u_token|time|sign)=", r.url + " " + (r.post_data or ""), re.I):
                    diag["events"].append({"kind": "request", "url": _mask(r.url), "post": _mask(r.post_data or "")})
            def on_resp(r):
                _harvest(cap, r.url)
                if diag is not None and re.search(r"(token|u_token|time|sign)=", r.url, re.I):
                    diag["events"].append({"kind": "response", "url": _mask(r.url)})
            pg.on("request", on_req)
            pg.on("response", on_resp)

        ctx.on("page", attach)
        page = await ctx.new_page()
        attach(page)
        try:
            log(f"打开登录页: {url}")
            await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            await snap(page, "after_goto")
            if diag is not None:
                for fr in page.frames:
                    try:
                        diag["stages"].append({"stage": "frame", "url": fr.url, **(await fr.evaluate(_SNAP_JS))})
                    except Exception as e:
                        diag["stages"].append({"stage": "frame", "url": fr.url, "error": str(e)})

            await _fill(page, sel, account, password, log)
            await _agree(page, sel, log)
            await _login(page, sel, log)
            await page.wait_for_timeout(4000)
            await snap(page, "after_login")

            live = [x for x in ctx.pages if not x.is_closed()]
            page = live[-1] if live else page
            await _enter_game(page, sel, small_account, log)
            await page.wait_for_timeout(4000)
            await snap(page, "after_enter")

            for c in await ctx.cookies():
                if "token" in c["name"].lower():
                    cap.setdefault(c["name"], c["value"])
                if diag is not None:
                    diag["cookie_names"].append({"name": c["name"], "len": len(c["value"])})

            for x in [pg for pg in ctx.pages if not pg.is_closed()]:
                try:
                    entries = await x.evaluate("() => Object.fromEntries(Object.entries(localStorage))")
                    for k, v in (entries or {}).items():
                        _harvest(cap, f"{k}={v}")
                        if diag is not None:
                            diag["localstorage_keys"].append({"key": k, "len": len(str(v))})
                except Exception:
                    pass
                _harvest(cap, x.url)
                if diag is not None:
                    diag["stages"].append({"stage": "page_url", "url": x.url})

            cap["_pages"] = [x.url for x in ctx.pages if not x.is_closed()]
        finally:
            await browser.close()

    token = (cap.get("u_token") or cap.get("token") or cap.get("g_token")
             or cap.get("4399_HTML5_ACCESS_TOKEN") or cap.get("access_token"))
    out = {"token": token, "time": cap.get("time"), "sign": cap.get("sign"),
           "gid": gid, "pid": cap.get("pid"), "raw": cap}
    if diag is not None:
        diag["captured"] = {"token": _mask(token), "time": cap.get("time"),
                            "sign": cap.get("sign"), "gid": gid, "pid": cap.get("pid")}
        out["_diag"] = diag
    return out