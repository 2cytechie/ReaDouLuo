"""对当前已打开真实游戏窗口执行「更多设置」动作（不再只返回占位文案）。

约束：
- 只连接真实已打开的游戏窗口（CDP 端口 9222~9460 / 窗口句柄端口）；
- 没有窗口、未登录或未进入主界面时如实返回 ok=False + 中文原因，不伪造成功；
- 真正执行时复用现有 daily_run 执行器 / 拍卖只读探测 / 倍速注入 / 抽奖引擎；
- 尚未实机验证的能力统一带 unverified=True 并在 message 中标注「未实机验证」。
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

from .. import cdp, game_speed, pure_view, window_layout
from ..daily import daily_run, framework, more_settings


READY_JS = r"""
(() => {
  try {
    if (typeof com === 'undefined' || !com || !com.game) {
      return {ready: false, reason: '页面中未发现游戏引擎（未登录或未进入游戏）'};
    }
    var U = null;
    try { U = com.game.model.UserObj.ins; } catch (e) {}
    if (!U || !U.playerInfo) {
      return {ready: false, reason: '未登录游戏角色（未取得 UserObj.playerInfo）'};
    }
    var pi = U.playerInfo || {};
    return {ready: true, nick: String(pi._nickName || pi._playerName || ''),
            server: String(U._serverName || U.serverName || '')};
  } catch (e) {
    return {ready: false, reason: '游戏状态读取失败: ' + (e && e.message ? e.message : e)};
  }
})()
"""


def collect_open_ports(manager=None, sync_service=None):
    """收集所有已知已打开游戏窗口的 CDP 端口（去重排序）。"""
    ports = set()
    try:
        for row in cdp.scan_game_pages():
            try:
                ports.add(int(row.get("port")))
            except (TypeError, ValueError):
                pass
    except Exception:
        pass
    if sync_service is not None:
        try:
            for meta in (getattr(sync_service, "launched", {}) or {}).values():
                p = (meta or {}).get("port")
                if p:
                    ports.add(int(p))
        except Exception:
            pass
        try:
            for h in (getattr(sync_service, "handles", {}) or {}).values():
                p = (h or {}).get("cdp_port")
                if p:
                    ports.add(int(p))
        except Exception:
            pass
    if manager is not None:
        try:
            with manager.lock:
                jobs = [manager.jobs[jid] for jid in manager.order if jid in manager.jobs]
            for j in jobs:
                handles = []
                if getattr(j, "browser_handle", None):
                    handles.append(j.browser_handle)
                for a in (getattr(j, "runs", None) or []):
                    if getattr(a, "browser_handle", None):
                        handles.append(a.browser_handle)
                for h in handles:
                    p = (h or {}).get("cdp_port")
                    if p:
                        ports.add(int(p))
        except Exception:
            pass
    return sorted(ports)


async def _connect_first_game_page(pw, port, timeout_ms=12000):
    browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{int(port)}",
                                                 timeout=timeout_ms)
    page = None
    for ctx in browser.contexts:
        for pg in ctx.pages:
            try:
                u = pg.url or ""
            except Exception:
                u = ""
            if u.startswith(("http://", "https://")) and "127.0.0.1:8760" not in u:
                page = pg
                break
        if page is not None:
            break
    return browser, page


async def _run_urls(ports, step_id, root, confirm_spend=False, auction_whitelist=None,
                    timeout_s=360):
    from playwright.async_api import async_playwright

    ts_root = Path(root) / "open_verify" / "live_actions" / (
        time.strftime("%Y%m%d_%H%M%S") + "_" + step_id)
    results = []
    logs = []

    def log(msg):
        line = str(msg)
        logs.append(line)
        logs[:] = logs[-80:]

    pw = await async_playwright().start()
    try:
        for port in ports:
            browser = None
            r = {"port": int(port), "ok": False, "status": "error", "reason": ""}
            try:
                browser, page = await _connect_first_game_page(pw, port)
                if page is None:
                    r.update(status="no_page", reason="该端口未找到游戏页面")
                    results.append(r)
                    continue
                ready = await page.evaluate(READY_JS)
                if not isinstance(ready, dict) or not ready.get("ready"):
                    why = (ready or {}).get("reason") if isinstance(ready, dict) else "未登录"
                    r.update(status="not_logged_in",
                             reason=f"未登录/未进入游戏主界面：{why}")
                    results.append(r)
                    continue
                r["nick"] = ready.get("nick", "")
                r["server"] = ready.get("server", "")
                try:
                    pure_on = bool(pure_view.load_config().get("pure_mode", True))
                    await pure_view.install_page(page, pure_mode=pure_on)
                except Exception:
                    pass
                try:
                    await game_speed.install_on_page(page, game_speed.load_speed())
                except Exception:
                    pass
                out = ts_root / f"port_{port}"
                out.mkdir(parents=True, exist_ok=True)
                ts = daily_run.TemplateSet()
                policy = framework.SafetyPolicy(allow_purchase_related=False,
                                                allow_consumable=False, allow_paid=False)
                entry_state = {"ok": True, "status": "success",
                               "reason": "已通过实时窗口就绪检查（未重复执行入口）"}
                if step_id == "auction_buy" and auction_whitelist is not None:
                    from ..daily import auction_permit, paid_actions
                    acfg = auction_permit.load_permit()
                    if auction_whitelist:
                        acfg = dict(acfg)
                        acfg["whitelist"] = list(auction_whitelist)

                    async def _exec(sid):
                        return await paid_actions.auction_buy_once(
                            page, ts, out / sid, log=log, dry_run=False,
                            confirmed=bool(confirm_spend), cfg=acfg)

                    executors = {step_id: _exec}
                else:
                    executors = daily_run._make_executors(
                        page, ts, out, log, policy, unlock_gated=False,
                        entry_state=entry_state, confirm_spend=bool(confirm_spend))
                fn = executors.get(step_id)
                if fn is None:
                    r.update(status="unsupported", reason=f"执行层不支持步骤 {step_id}")
                    results.append(r)
                    continue
                res = await asyncio.wait_for(fn(step_id), timeout=float(timeout_s))
                if not isinstance(res, dict):
                    res = {"ok": bool(res), "reason": ""}
                r.update({"ok": bool(res.get("ok", False)),
                          "status": res.get("status") or ("success" if res.get("ok") else "failed"),
                          "reason": res.get("reason") or "",
                          "detail": res})
            except asyncio.TimeoutError:
                r.update(status="timeout", reason=f"执行超时（>{int(timeout_s)}s）")
            except Exception as e:
                r.update(status="error", reason=f"{type(e).__name__}: {e}")
            finally:
                if browser is not None:
                    try:
                        await browser.close()
                    except Exception:
                        pass
            results.append(r)
    finally:
        try:
            await pw.stop()
        except Exception:
            pass
    return results, logs


def run_live_step(step_id, root, manager=None, sync_service=None, *,
                  confirm_spend=False, auction_whitelist=None, timeout_s=360):
    """在已打开的真实游戏窗口运行一个 daily_run 步骤。"""
    step_id = str(step_id or "").strip()
    ports = collect_open_ports(manager, sync_service)
    if not ports:
        return {"ok": False, "status": "no_windows", "unverified": True,
                "message": "当前没有已打开的游戏窗口：请先点主窗口「批量打开勾选」并登录游戏后再执行（未实机验证）",
                "error": "没有已打开的游戏窗口", "results": [], "logs": []}
    try:
        results, logs = asyncio.run(_run_urls(
            ports, step_id, root, confirm_spend=confirm_spend,
            auction_whitelist=auction_whitelist, timeout_s=timeout_s))
    except Exception as e:
        return {"ok": False, "status": "error", "unverified": True,
                "message": f"执行 {step_id} 失败：{type(e).__name__}: {e}",
                "error": str(e), "results": [], "logs": []}
    ok_rows = [r for r in results if r.get("ok")]
    ready_rows = [r for r in results if r.get("status") not in ("no_page", "not_logged_in")]
    if not results:
        return {"ok": False, "status": "error", "unverified": True,
                "message": "没有可执行的游戏窗口", "error": "没有可执行的游戏窗口",
                "results": [], "logs": logs}
    if not ready_rows:
        why = "；".join(f"端口{r['port']}: {r.get('reason')}" for r in results[:3])
        return {"ok": False, "status": "not_logged_in", "unverified": True,
                "message": f"已发现窗口但未登录/未进入游戏主界面：{why}（未实机验证）",
                "error": why, "results": results, "logs": logs}
    all_ok = len(ok_rows) == len(ready_rows)
    if ok_rows:
        msg = (f"已在 {len(ok_rows)}/{len(ready_rows)} 个游戏窗口执行 {step_id}（未实机验证）"
               + (f"：{ok_rows[0].get('reason')}" if ok_rows[0].get("reason") else ""))
    else:
        why = "；".join(f"端口{r['port']}: {r.get('reason') or r.get('status')}"
                         for r in ready_rows[:3])
        msg = f"执行 {step_id} 失败：{why}（未实机验证）"
    return {"ok": bool(all_ok and ok_rows), "status": "success" if all_ok and ok_rows else "failed",
            "partial": bool(ok_rows and not all_ok), "unverified": True,
            "message": msg, "error": "" if ok_rows else msg,
            "results": results, "logs": logs[-30:]}


def apply_speed(speed, root=None, manager=None, sync_service=None):
    """保存倍速并注入所有已打开游戏窗口；没有窗口时明确说明未应用。"""
    val = game_speed.save_speed(speed)
    ports = collect_open_ports(manager, sync_service)
    if not ports:
        return {"ok": False, "status": "no_windows", "saved": True, "speed": val,
                "applied": 0, "total_open": 0, "unverified": True,
                "message": (f"倍速 {val:g}x 已保存，但当前没有已打开的游戏窗口，未应用到游戏"
                            "（下次运行生效；未实机验证）"),
                "error": "当前没有已打开的游戏窗口"}
    res = game_speed.apply_to_ports(ports, val)
    applied = int(res.get("applied") or 0)
    total = int(res.get("total") or 0)
    if applied <= 0:
        errs = "；".join((res.get("errors") or [])[:3]) or "窗口无响应"
        return {"ok": False, "status": "failed", "saved": True, "speed": val,
                "applied": 0, "total_open": total, "unverified": True,
                "message": f"倍速 {val:g}x 已保存，但应用到游戏窗口失败：{errs}（未实机验证）",
                "error": errs, "results": res.get("results")}
    msg = (f"已把 {val:g}x 倍速应用到 {applied}/{total} 个已打开游戏窗口"
           "（页面计时器/时钟与 Laya.timer 5x 已实机验证；HUD 文本/业务逻辑未实机验证）"
           if applied == total else
           f"已把 {val:g}x 倍速应用到 {applied}/{total} 个窗口，其余失败"
           "（页面计时器/时钟与 Laya.timer 5x 已实机验证；HUD 文本/业务逻辑未实机验证）")
    return {"ok": applied == total, "status": "success" if applied == total else "partial",
            "saved": True, "speed": val, "applied": applied, "total_open": total,
            "unverified": True, "message": msg,
            "error": "" if applied == total else "部分窗口注入失败",
            "results": res.get("results")}


async def _probe_auction(root, ports, timeout_s=60):
    from playwright.async_api import async_playwright
    from ..daily import paid_actions
    out = Path(root) / "open_verify" / "live_actions" / (
        time.strftime("%Y%m%d_%H%M%S") + "_refresh_goods")
    logs = []

    def log(m):
        logs.append(str(m))
        logs[:] = logs[-60:]

    pw = await async_playwright().start()
    try:
        for port in ports:
            browser = None
            try:
                browser, page = await _connect_first_game_page(pw, port)
                if page is None:
                    continue
                ready = await page.evaluate(READY_JS)
                if not isinstance(ready, dict) or not ready.get("ready"):
                    continue
                ts = daily_run.TemplateSet()
                info = await asyncio.wait_for(
                    paid_actions.probe_auction_readonly(page, ts, out / f"port_{port}", log=log),
                    timeout=float(timeout_s))
                return {"ok": bool((info or {}).get("ok")), "info": info or {}, "logs": logs,
                        "nick": ready.get("nick", ""), "server": ready.get("server", ""),
                        "port": int(port)}
            except Exception as e:
                logs.append(f"端口 {port}: {type(e).__name__}: {e}")
            finally:
                if browser is not None:
                    try:
                        await browser.close()
                    except Exception:
                        pass
    finally:
        try:
            await pw.stop()
        except Exception:
            pass
    return {"ok": False, "info": {}, "logs": logs}


def refresh_auction_goods(root, manager=None, sync_service=None):
    ports = collect_open_ports(manager, sync_service)
    if not ports:
        return {"ok": False, "status": "no_windows", "unverified": True,
                "goods": [], "message": "当前没有已打开的游戏窗口：请先批量打开并登录游戏后再刷新商品表（未实机验证）",
                "error": "没有已打开的游戏窗口"}
    try:
        res = asyncio.run(_probe_auction(root, ports))
    except Exception as e:
        return {"ok": False, "status": "error", "unverified": True, "goods": [],
                "message": f"刷新商品表失败：{type(e).__name__}: {e}",
                "error": str(e), "logs": []}
    info = res.get("info") or {}
    goods = info.get("catalog") or info.get("goods_sample") or []
    if not res.get("ok"):
        err = info.get("err") or "；".join(res.get("logs") or [])[-220:] or "拍卖面板未打开或无商品数据"
        return {"ok": False, "status": "failed", "unverified": True,
                "goods": [], "message": f"刷新商品表失败：{err}（未实机验证）",
                "error": err, "logs": res.get("logs") or []}
    if not goods:
        return {"ok": False, "status": "empty", "unverified": True, "goods": [],
                "message": "拍卖面板已读取，但当前没有在售商品（未实机验证）",
                "error": "当前没有在售商品", "logs": res.get("logs") or []}
    rows = []
    for g in goods[:200]:
        if not isinstance(g, dict):
            continue
        rows.append({
            "goods_id": str(g.get("goodsId") or g.get("goods_id") or g.get("id") or ""),
            "name": str(g.get("name") or ""),
            "item_id": str(g.get("itemId") or g.get("item_id") or ""),
            "price": g.get("finalPrice") if g.get("finalPrice") is not None else g.get("unit_price"),
            "start": g.get("startPrice"),
            "increase": g.get("increase"),
            "type": g.get("type"),
            "bindEndType": g.get("bindEndType"),
            "server_id": str(g.get("serverId") or info.get("serverId") or ""),
        })
    return {"ok": True, "status": "success", "unverified": True, "goods": rows,
            "count": len(rows), "logs": (res.get("logs") or [])[-30:],
            "message": f"已读取真实在售商品 {len(rows)} 项（协议路径未实机验证，不声称成交）"}


def self_test():
    details, ok = [], True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append("PASS " + msg)
        else:
            ok = False
            details.append("FAIL " + msg)

    import tempfile
    import os
    check(collect_open_ports() == [], "未启动游戏窗口时不伪造在线端口")
    r = run_live_step("backpack_cleanup", Path("."))
    check(r["ok"] is False and r["status"] == "no_windows" and "没有已打开的游戏窗口" in r["message"]
          and r["unverified"] is True,
          "无窗口执行实时步骤如实失败并提示原因")
    with tempfile.TemporaryDirectory() as td:
        old = os.environ.get("REPLICA_GAME_SPEED_CONFIG")
        os.environ["REPLICA_GAME_SPEED_CONFIG"] = str(Path(td) / "config.json")
        try:
            sp = apply_speed(2, Path(td))
        finally:
            if old is None:
                os.environ.pop("REPLICA_GAME_SPEED_CONFIG", None)
            else:
                os.environ["REPLICA_GAME_SPEED_CONFIG"] = old
        check(sp["ok"] is False and sp["status"] == "no_windows" and sp["saved"] is True
              and sp["applied"] == 0 and "未应用到游戏" in sp["message"],
              "无窗口应用倍速：仅保存配置并明确未应用")
    ag = refresh_auction_goods(Path("."))
    check(ag["ok"] is False and ag["status"] == "no_windows" and not ag["goods"],
          "无窗口刷新拍卖商品表如实失败且不生成商品")
    return ok, details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("LIVE_ACTIONS_SELF_TEST", "OK" if okk else "FAIL")
