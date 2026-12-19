"""浏览器驱动登录抓取（Playwright，含诊断模式）。

debug=True 时额外采集：每阶段页面/iframe 结构（输入框/按钮/标题）、Cookie 名、localStorage 键、
含 token/time/sign 的网络请求。用于本地实测校准（值一律脱敏）。
不使用任何厂商硬编码密钥，也不做指纹规避。
"""
import re
from urllib.parse import parse_qs, urlparse

from playwright.async_api import async_playwright

from .platforms import DEFAULT_SELECTORS, get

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
    return "***" if len(v) <= 6 else f"{v[:2]}…{v[-2:]}(len={len(v)})"


def _mask_url(u):
    s = str(u or "")
    return re.sub(r'([?&](?:token|sign|access_token|auth|password|pwd)=)[^&#]*',
                  r'\1***', s, flags=re.I)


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
            kl = k.lower()
            if kl in _NAMES and vv:
                cap.setdefault(kl, vv[0])
    except Exception:
        pass
    for k, v in re.findall(
            r'(u_token|g_token|access_token|token|time|sign|gid|pid)["\']?\s*[=:]\s*["\']?([A-Za-z0-9%+/=_\-]{2,})',
            text, re.I):
        kl = k.lower()
        if kl in _NAMES:
            cap.setdefault(kl, v)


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


def pick_small_index(candidates, rule=None):
    """按原版小号规则选择索引：名称精确 > 前缀 > 包含 > 序号第 N 个；默认第 1 个，超界取最后。"""
    items = [str(x or "").strip() for x in (candidates or [])]
    if not items:
        return 0
    rule = str(rule or "").strip()
    if rule:
        for i, txt in enumerate(items):
            if txt == rule:
                return i
        for i, txt in enumerate(items):
            if txt.startswith(rule):
                return i
        for i, txt in enumerate(items):
            if rule in txt:
                return i
        m = re.search(r"(?:序号|第)?\s*(\d+)\s*(?:个)?$", rule)
        if m:
            want = int(m.group(1))
            if want >= 1:
                return min(want - 1, len(items) - 1)
    return 0


async def _enter_game(page, sel, small_account, log, small_rule=None):
    try:
        loc = page.get_by_text(_ENTER_RE)
        if not await loc.count():
            loc = page.locator(sel["enter_game"])
        n = await loc.count()
        if n:
            rule = small_rule if small_rule not in (None, "") else small_account
            if isinstance(rule, str) and rule.strip() and not rule.strip().isdigit():
                texts = []
                for i in range(n):
                    try:
                        texts.append(await loc.nth(i).inner_text(timeout=800))
                    except Exception:
                        texts.append("")
                idx = pick_small_index(texts, rule)
            else:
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
    diag = {"platform": platform_key, "login_url": _mask_url(url), "stages": [], "cookie_names": [], "localstorage_keys": [], "events": []} if debug else None
    sel = cfg["selectors"]

    async def snap(target, stage):
        if diag is not None:
            d = await _snapshot(target, stage)
            if isinstance(d, dict) and d.get("url"):
                d["url"] = _mask_url(d["url"])
            diag["stages"].append(d)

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
                        info = await fr.evaluate(_SNAP_JS)
                        if isinstance(info, dict) and info.get("url"):
                            info["url"] = _mask_url(info["url"])
                        diag["stages"].append({"stage": "frame", "url": _mask_url(fr.url), **(info or {})})
                    except Exception as e:
                        diag["stages"].append({"stage": "frame", "url": _mask_url(fr.url), "error": str(e)})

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
                    cap.setdefault(c["name"].lower(), c["value"])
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
                    diag["stages"].append({"stage": "page_url", "url": _mask_url(x.url)})

            cap["_pages"] = [_mask_url(x.url) for x in ctx.pages if not x.is_closed()]
        finally:
            await browser.close()

    token = (cap.get("u_token") or cap.get("token") or cap.get("g_token")
             or cap.get("4399_HTML5_ACCESS_TOKEN") or cap.get("access_token"))
    out = {"token": token, "time": cap.get("time"), "sign": cap.get("sign"),
           "gid": gid, "pid": cap.get("pid"), "raw": cap}
    if diag is not None:
        diag["captured"] = {"token": _mask(token), "time": _mask(cap.get("time")),
                            "sign": _mask(cap.get("sign")), "gid": gid, "pid": _mask(cap.get("pid"))}
        out["_diag"] = diag
    return out


async def capture_login(login_url, account, password, gid="", pid="",
                        small_rule=None, selectors=None, headless=True,
                        timeout_ms=40000, log=print, proxy=None,
                        user_data_dir=None, debug=False):
    """上号器通用登录抓包：按平台 login_url + 通用选择器进入游戏并抓取 token/time/sign。

    与旧 capture() 的区别：直接接受 52 平台定义里的 login_url，不依赖 catalog 17 个键；
    支持代理（Playwright proxy 字典）与独立浏览器 profile（.profiles/<账号>）。
    平台验证码/页面结构差异需实机校准；失败返回 error 而不伪造 token。
    """
    sel = dict(DEFAULT_SELECTORS)
    if selectors:
        sel.update(selectors)
    cap = {}
    diag = {"login_url": _mask_url(login_url), "stages": [], "cookie_names": [],
            "events": []} if debug else None

    async def snap(target, stage):
        if diag is not None:
            d = await _snapshot(target, stage)
            if isinstance(d, dict) and d.get("url"):
                d["url"] = _mask_url(d["url"])
            diag["stages"].append(d)

    launch_kwargs = {"headless": bool(headless)}
    if proxy:
        launch_kwargs["proxy"] = proxy
    pw = await async_playwright().start()
    browser = None
    ctx = None
    try:
        if user_data_dir:
            ctx = await pw.chromium.launch_persistent_context(
                str(user_data_dir), **launch_kwargs,
                args=["--no-first-run", "--no-default-browser-check"])
        else:
            browser = await pw.chromium.launch(**launch_kwargs)
            ctx = await browser.new_context()

        def attach(pg):
            def on_req(r):
                _harvest(cap, f"{r.url} {r.post_data or ''}")
                if diag is not None and re.search(r"(token|u_token|time|sign)=",
                                                  r.url + " " + (r.post_data or ""), re.I):
                    diag["events"].append({"kind": "request", "url": _mask(r.url)})
            def on_resp(r):
                _harvest(cap, r.url)
                if diag is not None and re.search(r"(token|u_token|time|sign)=", r.url, re.I):
                    diag["events"].append({"kind": "response", "url": _mask(r.url)})
            pg.on("request", on_req)
            pg.on("response", on_resp)

        ctx.on("page", attach)
        pages = list(ctx.pages)
        page = pages[0] if pages else await ctx.new_page()
        attach(page)
        try:
            log(f"打开登录页: {_mask(login_url)}")
            await page.goto(login_url, wait_until="domcontentloaded", timeout=timeout_ms)
            await snap(page, "after_goto")
            if not await page.locator(sel["account"]).count():
                # 入口可能是游戏详情页：尝试点击进入/开始游戏
                await _enter_game(page, sel, None, log)
                await page.wait_for_timeout(3000)
            await _fill(page, sel, account, password, log)
            await _agree(page, sel, log)
            await _login(page, sel, log)
            await page.wait_for_timeout(4000)
            await snap(page, "after_login")
            live = [x for x in ctx.pages if not x.is_closed()]
            page = live[-1] if live else page
            await _enter_game(page, sel, None, log, small_rule=small_rule)
            await page.wait_for_timeout(4000)
            await snap(page, "after_enter")

            for c in await ctx.cookies():
                if "token" in c["name"].lower():
                    cap.setdefault(c["name"].lower(), c["value"])
                if diag is not None:
                    diag["cookie_names"].append({"name": c["name"], "len": len(c["value"])})
            for x in [pg for pg in ctx.pages if not pg.is_closed()]:
                try:
                    entries = await x.evaluate("() => Object.fromEntries(Object.entries(localStorage))")
                    for k, v in (entries or {}).items():
                        _harvest(cap, f"{k}={v}")
                except Exception:
                    pass
                _harvest(cap, x.url)
            cap["_pages"] = [x.url for x in ctx.pages if not x.is_closed()]
        except Exception as e:
            log(f"[!] 抓包异常: {type(e).__name__}: {e}")
            done = {"token": None, "time": None, "sign": None, "gid": gid,
                    "pid": None, "raw": cap, "error": f"{type(e).__name__}: {e}"}
            if diag is not None:
                done["_diag"] = diag
            return done
    finally:
        try:
            if ctx is not None:
                await ctx.close()
        except Exception:
            pass
        try:
            if browser is not None:
                await browser.close()
        except Exception:
            pass
        try:
            await pw.stop()
        except Exception:
            pass

    token = (cap.get("u_token") or cap.get("token") or cap.get("g_token")
             or cap.get("4399_HTML5_ACCESS_TOKEN") or cap.get("access_token"))
    out = {"token": token, "time": cap.get("time"), "sign": cap.get("sign"),
           "gid": gid, "pid": cap.get("pid") or pid, "raw": cap, "error": ""}
    if diag is not None:
        diag["captured"] = {"token": _mask(token), "time": _mask(cap.get("time")),
                            "sign": _mask(cap.get("sign")), "gid": gid, "pid": _mask(out.get("pid"))}
        out["_diag"] = diag
    return out