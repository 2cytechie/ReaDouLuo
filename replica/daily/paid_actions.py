"""付费可选步骤：中枢拍卖（独立「拍卖许可」，币种=威望）与钻石消费步骤（受「钻石消费许可」约束）。

覆盖：
  - `auction_buy`         中枢拍卖（可选，原版 `auctionbuy` / `38. 中枢拍卖`）：跨服一口价，消耗「威望」（独立拍卖许可）
  - `buy_challenge_times` 购买挑战次数（可选，钻石）
  - `paid_revive`         付费复活（可选，钻石）
  - `buy_fatigue`         购买疲劳（可选，钻石）
  - `pay_pray`            付费祈愿（可选，钻石）

安全设计：
  - 总开关默认关闭：未开启时只读/skipped，不点击任何消费按钮（拍卖看 auction_permit，钻石看 spending）；
  - 拍卖币种是游戏内「威望」：运行时探测确认字段/余额/商品价格单位并写入 probe/catalog；
  - 拍卖规则：周二/四/六 20:31（20:30:30 预热、提前 1 秒开抢、保护期结束前 1 秒、bindEndType==0 判据）；
  - 实机只读校准（2026-12-20）：`AuctionControl.ins.m_model/m_protocol`、`m_auctionGoods`/
    `m_nextAuctionGoods`、`AuctionCfgObj.ins`、`BagModel/BagCfgObj`、`DivinityPveModel.ins.SCORE_ITEM_ID=1061051`
    已核对；面板可开但非拍卖时段回 0 件；真实商品回包/出价/一口价仍待拍卖场次验证；
    按勾选道具/每件最高威望/优先级/单日最大威望/单件上限/单场最大出价次数/是否允许重复出价执行；
    发送前读取当前威望，超预算立即停；协议路径尚未实机验证，不点击界面坐标、不声称成交；
  - 钻石步骤上限/余额核对，超限立即停止并写明「预算超限」；真实消费前必须 `confirmed=True`；
  - dry-run 只列候选与预计总价，不点击。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import auction_permit, auction_protocol, spending

JS_DIAMOND = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const pi=com.game.model.UserObj.ins._playerInfo||{};
  return {diamond:num(pi._bing), gold:num(pi._gold), coin:num(pi._coin)};
} catch(e) { return {err:String(e), diamond:null, paths:{diamond:'UserObj.ins._playerInfo._bing'}}; } }"""

# 威望/拍卖目录读取统一走 auction_protocol（页面内 AuctionProtocol 等价链路，不再使用旧猜字段/坐标逻辑）

JS_ARENA = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  let C=null,M=null;
  try { C=com.game.dan.DanControl.ins; } catch(e) {}
  try { M=com.game.dan.DanModel.ins; } catch(e) {}
  return {found:!!(C||M), leftTimes:num((C&&C.leftTimes)||(M&&M.leftTimes)), baseTimes:num((C&&C.baseTimes)||(M&&M.baseTimes))};
} catch(e) { return {found:false, err:String(e)}; } }"""

JS_SOULTRIAL = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const C=com.game.throneTrain.ThroneTrainControl.ins; const CM=com.game.copy.model.CopyModel.ins;
  let vo=null; try{ vo=CM.getCopyVoByGroupID(174); }catch(e){}
  const cfg=com.Light37.ResourceSystem.data.ConfigCfgObj.ins;
  let maxTimes=0; try{ maxTimes=parseInt(cfg.getDataById(54803).content); }catch(e){}
  return {found:!!C, useTimes: vo?num(vo.useTimes):null, maxTimes: maxTimes, haveBuyTimes: vo?num(vo.haveBuyTimes):null, backTimes: vo?num(vo.backTimes):null};
} catch(e) { return {found:false, err:String(e)}; } }"""


def _write_json(out_dir, name, data):
    try:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def _shot(page, out_dir, name):
    try:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        return page.screenshot(path=str(Path(out_dir) / name))
    except Exception:
        return None


async def get_diamonds(page):
    try:
        r = await page.evaluate(JS_DIAMOND)
        if isinstance(r, dict) and r.get("diamond") is not None:
            return int(float(r["diamond"]))
    except Exception:
        pass
    return None


async def probe_prestige(page):
    """只读探测游戏内「威望」余额：auctionType==2 的 SCORE_ITEM_ID 道具数量（不猜测、不消费）。"""
    r = await auction_protocol.read_prestige(page)
    if not isinstance(r, dict):
        return {"found": False, "field": "", "path": "", "value": None, "candidates": [],
                "scanned": [], "note": "威望探测返回格式异常"}
    out = dict(r)
    out["field"] = "SCORE_ITEM_ID" if r.get("scoreItemId") else ""
    out["scanned"] = [r.get("path") or r.get("scorePath") or ""]
    out["candidates"] = []
    if r.get("value") is not None:
        try:
            out["value"] = int(round(float(r["value"])))
        except (TypeError, ValueError):
            pass
    if not out.get("note"):
        out["note"] = "auctionType=2 威望场 SCORE_ITEM_ID 余额读取成功" if out.get("ok") else "未读取到威望"
    return out


async def get_prestige(page):
    """读取当前威望余额（只读）；返回 (balance|None, probe)。"""
    p = await probe_prestige(page)
    v = p.get("value")
    try:
        bal = int(round(float(v))) if v is not None else None
    except (TypeError, ValueError):
        bal = None
    return bal, p


def _result_init(step, key, cfg, dry_run=False):
    r = {
        "step": step, "spend_key": key, "label": spending.SPEND_LABELS.get(key, key),
        "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run),
        "permit": {
            "enabled": bool(cfg.get("enabled")), "risk_ack": bool(cfg.get("risk_ack")),
            "gate_text": spending.step_gate_text(cfg, key),
            "limits": spending._key_limits(cfg, key),
        },
        "spend_entries": [], "spend_total_diamonds": 0,
        "balance_before": None, "balance_after": None,
        "plan": None,
    }
    return r


def _persist_ledger_entry(cfg, result, out_dir, key, *, item, unit_price, qty, total, before, after, source,
                          cfg_path=None, now=None, log=None):
    entry_cfg = spending.record_spend(cfg, key, item=item, unit_price=unit_price, qty=qty,
                                      total=total, balance_before=before, balance_after=after,
                                      source=source, now=now)
    try:
        saved = spending.save_spending(entry_cfg, path=cfg_path, now=now)
        entry_cfg = saved
    except Exception as e:
        if log:
            log(f"[spend] 账本保存失败（不影响本次结果记录）: {e}")
    led = spending.ledger_summary(entry_cfg, now=now)
    result["spend_entries"] = list(led.get("entries") or [])
    result["spend_total_diamonds"] = int(led.get("total_diamonds") or 0)
    result["ledger"] = led
    result["balance_after"] = after
    # 合并到 job 级持久账本，便于报告汇总
    _append_job_spend_in(out_dir, (led.get("entries") or [None])[-1])
    return entry_cfg


def _append_job_spend_in(out_dir, entry):
    if not entry:
        return
    try:
        targets = [Path(out_dir) / "spend_entries.json"]
        parent = Path(out_dir).parent
        if parent and parent.name != Path(out_dir).name:
            targets.append(parent / "spend_entries.json")
        for p in targets:
            old = []
            if p.is_file():
                try:
                    old = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    old = []
            if not isinstance(old, list):
                old = []
            if entry not in old:
                old.append(entry)
            p.write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


async def _auction_catalog(page, open_panel=False, log=None):
    """读取真实拍卖商品/价格（页面内 m_auctionGoods/m_nextAuctionGoods + AuctionCfgObj），不点坐标。"""
    open_result = None
    if open_panel:
        open_result = await auction_protocol.open_panel(page)
        try:
            await page.wait_for_timeout(900)
        except Exception:
            pass
    raw = await auction_protocol.read_catalog(page, refresh=bool(open_panel))
    if open_panel:
        try:
            await page.wait_for_timeout(300)
            raw2 = await auction_protocol.read_catalog(page, refresh=False)
            if isinstance(raw2, dict) and raw2.get("ok"):
                if not raw2.get("goods") and raw.get("goods"):
                    raw2["goods"] = raw.get("goods")
                if not raw2.get("catalog") and raw.get("catalog"):
                    raw2["catalog"] = raw.get("catalog")
                raw = raw2
        except Exception:
            pass
    if not isinstance(raw, dict):
        raw = {"ok": False, "reason": "invalid result"}
    goods, seen = [], set()
    for g in (raw.get("goods") or []):
        if not isinstance(g, dict):
            continue
        item = {
            "goodsId": str(g.get("goodsId") or ""),
            "resourceId": int(g.get("resourceId") or 0),
            "resource_id": int(g.get("resourceId") or 0),
            "itemId": g.get("itemId"),
            "name": g.get("name") or "",
            "quality": g.get("quality"),
            "unit_price": g.get("finalPrice"),
            "prestige_price": g.get("finalPrice"),
            "finalPrice": g.get("finalPrice"),
            "startPrice": g.get("startPrice"),
            "increase": g.get("increase"),
            "type": g.get("type"),
            "bindEndType": g.get("bindEndType"),
            "state": g.get("state"),
            "nowPrice": g.get("nowPrice"),
            "initPrice": g.get("initPrice"),
            "onShelfTime": g.get("onShelfTime"),
            "offShelfTime": g.get("offShelfTime"),
            "nextOnShelfTime": g.get("nextOnShelfTime"),
            "queue": g.get("queue"),
            "playerLimit": g.get("playerLimit"),
            "source": "m_auctionGoods",
        }
        key = (item["goodsId"], item["resourceId"], str(item["unit_price"]), item["name"])
        if key in seen:
            continue
        seen.add(key)
        goods.append(item)
    opened = bool((open_result or {}).get("ok") or raw.get("panelOpen"))
    res = {
        # 实机校准（2026-12-20）：非拍卖时段面板可正常打开但服务端回 0 件（m_auctionGoods=[]），
        # 只读读取成功应以 raw.ok + 面板已打开/模型可读判定，空列表单独用 empty/has_goods 表达
        "ok": bool(raw.get("ok")) and bool(opened or goods or raw.get("catalog")),
        "opened": opened,
        "panelOpen": bool(raw.get("panelOpen")),
        "empty": not bool(goods),
        "has_goods": bool(goods),
        "open_result": open_result,
        "goods": goods,
        "nextGoods": raw.get("nextGoods") or [],
        "catalog": raw.get("catalog") or [],
        "sources": [f"m_auctionGoods:{raw.get('total')}", f"m_nextAuctionGoods:{raw.get('nextTotal')}"],
        "serverId": raw.get("serverId"),
        "serverName": raw.get("serverName"),
        "auctionType": raw.get("auctionType"),
        "banAuction": raw.get("banAuction"),
        "banTimestemp": raw.get("banTimestemp"),
        "hasAuction": raw.get("hasAuction"),
        "rankLimitInfo": raw.get("rankLimitInfo"),
        "protocolMethods": raw.get("protocolMethods") or [],
        "modelFields": raw.get("modelFields") or {},
        "sampleKeys": [],
        "currencyCandidates": ["SCORE_ITEM_ID"],
        "modelKeys": [],
        "err": raw.get("reason"),
        "protocol_verified": False,
        "protocol_note": auction_protocol.PROTOCOL_UNVERIFIED_NOTE,
    }
    if log:
        log(f"[auction] catalog opened={res.get('opened')} sources={res.get('sources')} goods={len(goods)} "
            f"auctionType={res.get('auctionType')} serverId={res.get('serverId')} ban={res.get('banAuction')} "
            f"err={res.get('err')}")
    return res


def _auction_plan(goods, cfg, balance=None, now=None, session_bids=0, session_item_counts=None):
    """按勾选道具/优先级/每件最高威望/bindEndType==0/上限筛选候选并计算预计总价（只读，不点击）。"""
    sel = auction_permit.select_bid_candidates(goods or [], cfg, balance=balance, now=now,
                                               session_bids=session_bids,
                                               session_item_counts=session_item_counts)
    c = auction_permit.normalize_config(cfg)
    sel.update({
        "currency": auction_permit.CURRENCY, "currency_label": auction_permit.CURRENCY_LABEL,
        "estimated_total_diamonds": 0,
        "rules": {
            "schedule": (f"每周二、四、六 {c['auction_time']}（{c['preheat_time']} 预热、"
                         f"{c['plan_send_time']} 计划发送，提前 {c['start_early_ms']}ms）"),
            "protection": "商品上架 60 秒保护期，保护期结束前 1 秒开始尝试；可买判据 bindEndType==0",
            "concurrency": "同一件最多 5 人抢，一口价后约 5 秒随机选一人发放",
            "interval_ms": c["bid_interval_ms"],
            "interval_min_ms": c["bid_interval_min_ms"],
            "interval_max_ms": c["bid_interval_max_ms"],
            "interval_random": c["bid_interval_random"],
            "plan_send_time": c["plan_send_time"],
            "start_early_ms": c["start_early_ms"],
            "allow_repeat_item": c["allow_repeat_item"],
            "max_bids_per_session": c["max_bids_per_session"],
            "protect_lead_ms": c["protect_lead_ms"],
        },
    })
    return sel


def _auction_result_init(cfg, dry_run=False):
    ok_cfg, missing = auction_permit.limits_status(cfg)
    return {
        "step": "auction_buy", "spend_key": "auction", "label": "中枢拍卖",
        "currency": auction_permit.CURRENCY, "currency_label": auction_permit.CURRENCY_LABEL,
        "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run),
        "permit": {
            "enabled": bool(cfg.get("enabled")), "risk_ack": bool(cfg.get("risk_ack")),
            "gate_text": auction_permit.plan_summary(cfg).get("gate_text"),
            "configured": ok_cfg, "missing": missing,
            "limits": {"max_unit_price": cfg.get("max_unit_price", 0),
                       "daily_budget": cfg.get("daily_budget", 0),
                       "max_items": cfg.get("max_items", 0),
                       "max_bids_per_session": cfg.get("max_bids_per_session", 0),
                       "allow_repeat_item": bool(cfg.get("allow_repeat_item")),
                       "bid_interval_ms": cfg.get("bid_interval_ms", 8),
                       "bid_interval_min_ms": cfg.get("bid_interval_min_ms", 4),
                       "bid_interval_max_ms": cfg.get("bid_interval_max_ms", 16),
                       "plan_send_time": cfg.get("plan_send_time", auction_permit.PLAN_SEND_TIME),
                       "start_early_ms": cfg.get("start_early_ms", 1000)},
        },
        "prestige_entries": [], "spend_total_prestige": 0, "spend_total_diamonds": 0,
        "balance_before": None, "balance_after": None,
        "prestige_probe": None, "goods_sample": [], "bids": [], "plan": None,
    }


async def probe_auction_readonly(page, ts, out_dir, log=print, cache_path=None):
    """只读探测拍卖面板：打开面板、读取商品列表/威望字段/余额与真实商品样例；绝不点击购买。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    cat = await _auction_catalog(page, open_panel=True, log=log)
    await _shot(page, out_dir, "auction_panel_readonly.png")
    prestige, probe = await get_prestige(page)
    goods = cat.get("goods") or []
    sample = goods[:5]
    info = {
        "ok": bool(cat.get("ok")), "readonly": True, "readonly_verified": True,
        "currency": auction_permit.CURRENCY,
        "currency_label": auction_permit.CURRENCY_LABEL,
        "protocol": "AuctionProtocol/页面内调用（不点击界面坐标）",
        "protocol_verified": False,
        "protocol_note": auction_protocol.PROTOCOL_UNVERIFIED_NOTE,
        "opened": bool(cat.get("opened")), "panelOpen": bool(cat.get("panelOpen")),
        "empty": bool(cat.get("empty")), "has_goods": bool(cat.get("has_goods")),
        "sources": cat.get("sources"),
        "serverId": cat.get("serverId"), "serverName": cat.get("serverName"),
        "auctionType": cat.get("auctionType"),
        "rankLimitInfo": cat.get("rankLimitInfo"),
        "goods_count": len(goods), "goods_sample": sample,
        "catalog": (cat.get("catalog") or [])[:200],
        "goods_keys": cat.get("sampleKeys") or [], "currency_candidates": cat.get("currencyCandidates") or [],
        "protocolMethods": cat.get("protocolMethods") or [],
        "banAuction": cat.get("banAuction"), "banTimestemp": cat.get("banTimestemp"),
        "prestige": {"value": prestige, "found": bool(probe.get("found")),
                     "auctionType": probe.get("auctionType"),
                     "scoreItemId": probe.get("scoreItemId"),
                     "scorePath": probe.get("scorePath") or "",
                     "field": probe.get("field") or "", "path": probe.get("path") or "",
                     "candidates": (probe.get("candidates") or [])[:40],
                     "scanned": probe.get("scanned") or [],
                     "note": probe.get("note") or ""},
        "err": cat.get("err"),
        "note": ("只读探测：已实机校准对象/面板/空列表与威望字段（SCORE_ITEM_ID=1061051，"
                 "com.game.divinityBoss.model.DivinityPveModel.ins）；真实商品回包/出价/一口价"
                 "仍待拍卖场次验证；不点坐标、不发送购买协议"),
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _write_json(out_dir, "catalog.json", cat)
    _write_json(out_dir, "probe.json", info)
    try:
        cal = auction_permit.load_calibration()
        cal["items_catalog"] = [{"name": g.get("name") or "", "item_id": g.get("itemId") or "",
                                 "resource_id": g.get("resourceId") or "",
                                 "server_id": cat.get("serverId") or "",
                                 "goods_id": g.get("goodsId") or "",
                                 "price": g.get("finalPrice"),
                                 "one": g.get("finalPrice"), "start": g.get("startPrice"),
                                 "increase": g.get("increase"), "type": g.get("type"),
                                 "bindEndType": g.get("bindEndType")}
                                for g in goods[:200]]
        cal["items_refreshed_at"] = info["time"]
        cal["goods_sample"] = sample
        cal["server_id"] = cat.get("serverId")
        cal["auction_type"] = cat.get("auctionType")
        if probe.get("found"):
            cal["prestige_field"] = probe.get("scorePath") or probe.get("path") or probe.get("field") or ""
            cal["prestige_score_item_id"] = probe.get("scoreItemId") or 0
            cal["prestige_balance_sample"] = prestige
        cal["uncalibrated_fields"] = auction_permit.calibration_status(cal)[1]
        cal["note"] = ("只读探测：对象/面板/空列表/威望字段已实机核对（2026-12-20，SCORE_ITEM_ID=1061051）；"
                       "真实商品回包与出价/一口价发送协议路径尚未实机验证，不使用坐标点击")
        auction_permit.save_calibration(cal)
    except Exception as e:
        if log:
            log(f"[auction] 校准配置更新失败（不影响只读探测结果）: {e}")
    if cache_path:
        try:
            Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
            Path(cache_path).write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass
    if log:
        log(f"[auction] 只读探测：面板打开={info['opened']} 商品={len(goods)} 件 "
            f"威望字段={info['prestige']['path'] or '未找到'} 余额={prestige} "
            f"样例={sample[0].get('name') if sample else '-'} 价格={sample[0].get('unit_price') if sample else '-'}")
    return info


async def _auction_preheat_readonly(page, ts, out_dir, log=print):
    """20:30:30 预热（只读）：提前打开拍卖面板、刷新/读取商品表、读取威望余额。"""
    cat = await _auction_catalog(page, open_panel=True, log=log)
    balance, probe = await get_prestige(page)
    await _shot(page, out_dir, "preheat_panel.png")
    info = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "opened": bool(cat.get("opened")),
            "goods_count": len(cat.get("goods") or []),
            "goods_sample": (cat.get("goods") or [])[:5],
            "prestige": balance, "prestige_field": probe.get("path") or probe.get("field") or "",
            "prestige_found": bool(probe.get("found")), "banAuction": cat.get("banAuction"),
            "note": "预热只读：打开面板/读取商品表/读取威望余额；不点击任何商品或购买按钮"}
    _write_json(out_dir, "preheat.json", info)
    log(f"[auction] 预热完成：面板打开={info['opened']} 商品={info['goods_count']} 件 "
        f"威望余额={balance} 字段={info['prestige_field'] or '未找到'}")
    return info


async def _wait_auction_window(page, ts, cfg, out_dir, log=print, now_fn=None, sleep_fn=None):
    """拍卖定时器：等待预热(20:30:30)→预热只读→提前1秒(20:30:59)开抢/立即抢购/错过提示。"""
    import asyncio as _asyncio
    import datetime as _dt
    sleep = sleep_fn or _asyncio.sleep
    now = now_fn or time.time
    max_wait = auction_permit._as_int((cfg or {}).get("max_preheat_wait_s", 7200), 0, 86400) if isinstance(cfg, dict) else 7200
    plan = auction_permit.plan_timer(_dt.datetime.fromtimestamp(now()), cfg, max_preheat_wait_s=max_wait)
    plan_send_txt = plan.get("plan_send_time") or (cfg or {}).get("plan_send_time") or "20:30:59"
    log(f"[auction] 定时检查：phase={plan.get('phase')} action={plan.get('action')} "
        f"计划发送={plan_send_txt} {plan.get('reason')}")
    if plan["action"] in ("skip_out_of_window", "missed"):
        return {"ok": False, "status": "skipped_out_of_window", "reason": plan["reason"], "timer": plan}
    if plan["action"] == "bid":
        return {"ok": True, "status": "open", "timer": plan, "preheat": None}
    if plan["action"] == "wait_preheat":
        remaining = float(plan.get("wait_s") or 0)
        log(f"[auction] 定时等待预热：还需约 {int(remaining)} 秒（20:30:30 预热，20:30:59 提前 1 秒开抢）")
        while remaining > 0:
            step = min(5.0, remaining)
            await sleep(step)
            remaining -= step
            p2 = auction_permit.plan_timer(_dt.datetime.fromtimestamp(now()), cfg,
                                           max_preheat_wait_s=max_wait)
            if p2.get("action") != "wait_preheat":
                plan = p2
                break
        if plan.get("action") == "wait_preheat":
            plan = auction_permit.plan_timer(_dt.datetime.fromtimestamp(now()), cfg,
                                             max_preheat_wait_s=max_wait)
        if plan.get("action") == "wait_preheat":
            return {"ok": False, "status": "skipped_out_of_window",
                    "reason": "预热等待超时（本机时钟可能回拨），不进入抢购", "timer": plan}
        if plan.get("action") in ("skip_out_of_window", "missed"):
            return {"ok": False, "status": "skipped_out_of_window",
                    "reason": plan.get("reason") or "不在拍卖开放时间", "timer": plan}
        if plan.get("action") == "bid":
            return {"ok": True, "status": "open", "timer": plan, "preheat": None}
    # preheat_then_bid（或刚过预热）
    log(f"[auction] 进入预热阶段：{plan.get('reason')}")
    preheat = await _auction_preheat_readonly(page, ts, out_dir, log=log)
    wait_s = float(plan.get("wait_s") or 0)
    if wait_s > 0:
        log(f"[auction] 预热完成，等待 {wait_s:.1f} 秒到 {plan_send_txt}（提前量 "
            f"{(cfg or {}).get('start_early_ms', 1000)}ms）开始抢购")
        remaining = wait_s
        while remaining > 0:
            step = min(1.0, remaining)
            await sleep(step)
            remaining -= step
    log(f"[auction] {plan_send_txt} 进入抢购（正式 {(cfg or {}).get('auction_time', '20:31:00')} 开拍；"
        f"保护期结束前 {(cfg or {}).get('protect_lead_ms', 1000)}ms 尝试）")
    return {"ok": True, "status": "open", "preheat": preheat, "timer": plan}


async def _execute_auction_protocol(page, ts, cfg, out_dir, log=print, now=None, stop_check=None):
    """按《小璃日常》页面内 AuctionProtocol 链路发一口价：不点任何界面坐标、不声称成交。"""
    session = await auction_protocol.run_protocol_session(
        page, cfg, log=log, out_dir=out_dir, stop_check=stop_check, now=now)
    state = session.get("state") or {}
    cfg2 = auction_protocol.record_session_summary(cfg, state, now=now, log=log)
    try:
        auction_permit.save_permit(cfg2, path=None, now=now)
    except Exception:
        pass
    entries = (cfg2.get("ledger", {}).get("entries") or [])[-1:] if int(state.get("sent") or 0) > 0 else []
    session["ledger"] = auction_permit.ledger_summary(cfg2, now=now)
    session["entries"] = entries
    session["bids"] = entries
    session["protocol_verified"] = False
    session["protocol_note"] = auction_protocol.PROTOCOL_UNVERIFIED_NOTE
    return session


async def auction_buy_once(page, ts, out_dir, log=print, dry_run=False, confirmed=False,
                           cfg=None, cfg_path=None, now=None):
    """中枢拍卖（页面内协议一口价，可选）：独立「拍卖许可」，币种=威望，协议路径尚未实机验证。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    cfg = auction_permit.load_permit(path=cfg_path, now=now) if cfg is None else auction_permit.reset_ledger_if_new_day(cfg, now=now)
    result = _auction_result_init(cfg, dry_run=dry_run)
    result["protocol"] = "AuctionProtocol(页面内 cm_showCrossAuctionGoods/cm_openCrossAuctionPanel/cm_buyOutCrossAuction)"
    result["protocol_verified"] = False
    result["protocol_note"] = auction_protocol.PROTOCOL_UNVERIFIED_NOTE
    log(f"[auction] permit={result['permit']['gate_text']} enabled={cfg.get('enabled')} "
        f"currency=威望 dry_run={dry_run} confirmed={confirmed} 协议路径尚未实机验证")
    if not cfg.get("enabled"):
        result.update(ok=True, status="skipped_permit_off",
                      reason=f"{auction_permit.PERMIT_OFF_TEXT}：总开关关闭，仅只读不竞拍（需在控制台「拍卖许可」开启、确认风险并设置威望预算上限）")
        _write_json(out_dir, "result.json", result)
        return result
    if not cfg.get("risk_ack"):
        result.update(ok=True, status="blocked_risk_ack",
                      reason="开启拍卖许可需先在界面确认风险提示并设置威望预算上限（未确认风险，不发送）")
        _write_json(out_dir, "result.json", result)
        return result
    ok_cfg, missing = auction_permit.limits_status(cfg)
    if not ok_cfg:
        result.update(ok=True, status="blocked_limits_unset",
                      reason=f"拍卖许可未配置完整（缺少：{'、'.join(missing)}），只读浏览不发送")
        _write_json(out_dir, "result.json", result)
        return result
    gate0 = auction_protocol.check_send_gate(cfg, now=now)
    result["permit"]["protocol_gate"] = {k: gate0.get(k) for k in ("status", "reason", "budget_remaining",
                                                                    "spent_prestige", "protocol_note")}
    if not gate0.get("ok"):
        result.update(ok=True, status=gate0.get("status") or "blocked_preflight",
                      reason=gate0.get("reason") or "协议调用前门禁未通过")
        _write_json(out_dir, "result.json", result)
        return result
    # 真实且已确认：先按周二/四/六 20:30:30 预热 → 20:30:59（提前 1 秒）开抢定时器
    result["timer"] = auction_permit.plan_timer(now=now, cfg=cfg)
    if (not dry_run) and confirmed:
        wres = await _wait_auction_window(page, ts, cfg, out_dir, log=log,
                                          now_fn=(now if callable(now) else None))
        result["timer"] = wres.get("timer") or result["timer"]
        if wres.get("preheat"):
            result["preheat"] = wres["preheat"]
        if not wres.get("ok"):
            result.update(ok=True, status=wres.get("status") or "skipped_out_of_window",
                          reason=wres.get("reason") or "不在拍卖开放时间")
            _write_json(out_dir, "result.json", result)
            return result
        now = None  # 开抢后使用当前时间记录/校验
    # 只读读取真实拍卖目录/价格与威望余额（不点坐标、不发购买协议）
    cat = await _auction_catalog(page, open_panel=True, log=log)
    result["catalog"] = {"ok": cat.get("ok"), "opened": cat.get("opened"), "sources": cat.get("sources"),
                         "goods_count": len(cat.get("goods") or []), "banAuction": cat.get("banAuction"),
                         "serverId": cat.get("serverId"), "serverName": cat.get("serverName"),
                         "auctionType": cat.get("auctionType"), "err": cat.get("err")}
    _write_json(out_dir, "catalog.json", cat)
    await _shot(page, out_dir, "before.png")
    balance, probe = await get_prestige(page)
    result["balance_before"] = balance
    result["prestige_probe"] = probe
    result["goods_sample"] = (cat.get("goods") or [])[:5]
    plan = _auction_plan(cat.get("goods") or [], cfg, balance=balance, now=now)
    no_real_data = not cat.get("goods")
    if no_real_data:
        plan["note"] = ("未接入真实拍卖数据：未读到实时拍卖商品列表"
                        "（未生成或估算任何商品、价格、记录或成交结果）")
        plan["estimated_total_prestige"] = 0
    result["plan"] = plan
    result["bids"] = plan["candidates"]
    _write_json(out_dir, "plan.json", plan)
    _write_json(out_dir, "probe.json", {"prestige": probe, "goods_sample": result["goods_sample"],
                                        "goods_keys": cat.get("sampleKeys") or [],
                                        "currency_candidates": cat.get("currencyCandidates") or [],
                                        "time": time.strftime("%Y-%m-%d %H:%M:%S")})
    log(f"[auction] candidates={len(plan['candidates'])} total={plan['estimated_total_prestige']} 威望 "
        f"rejected={len(plan['rejected'])} balance={balance} prestige_path={probe.get('path') or '未找到'} "
        f"auctionType={cat.get('auctionType')} serverId={cat.get('serverId')}")
    for c in plan["candidates"]:
        log(f"[auction] 候选: {c['name'] or c['itemId']} 单价 {c['unit_price']:.0f} 威望 x{c['qty']} "
            f"共 {c['total']:.0f} 威望（优先级 {c.get('priority')}）")
    if balance is None:
        plan["note"] = ((plan.get("note") or "") +
                        "；未读取到当前威望（auctionType=2 的 SCORE_ITEM_ID），无法校验余额，不执行发送").strip("；")
    if no_real_data:
        result.update(ok=True, status="no_real_auction_data",
                      reason="未接入真实拍卖数据：未读到实时拍卖商品列表，不生成商品/价格/记录，不假装执行出价或一口价")
        _write_json(out_dir, "result.json", result)
        return result
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry-run 计划（威望/协议路径尚未实机验证）：候选 {len(plan['candidates'])} 件，"
                              f"预计总价 {plan['estimated_total_prestige']} 威望"
                              f"（未发送；实时商品 {len(cat.get('goods') or [])} 件；"
                              f"单场最多 {cfg.get('max_bids_per_session') or '不限'} 次，"
                              f"间隔 {cfg.get('bid_interval_min_ms', 4)}~{cfg.get('bid_interval_max_ms', 16)}ms 每轮随机，"
                              f"计划发送 {cfg.get('plan_send_time', '20:30:59')}）"))
        _write_json(out_dir, "result.json", result)
        return result
    if not confirmed:
        result.update(ok=True, status="skipped_need_confirmation",
                      reason=(f"需运行前确认（协议路径尚未实机验证）：将按勾选商品/威望上限在页面内发一口价，"
                              f"当前实时列表候选 {len(plan['candidates'])} 件，"
                              f"预计总价 {plan['estimated_total_prestige']} 威望（未确认，未发送）"))
        _write_json(out_dir, "result.json", result)
        return result
    if balance is None:
        result.update(ok=True, status="blocked_prestige_unknown",
                      reason="未读取到当前威望（auctionType=2 的 SCORE_ITEM_ID），按安全边界不发送")
        _write_json(out_dir, "result.json", result)
        return result
    # 正式执行：页面内协议循环（不点坐标），由 JS 每轮发送前读威望并按预算立即停
    session = await _execute_auction_protocol(page, ts, cfg, out_dir, log=log, now=now)
    result.update(ok=bool(session.get("ok", True)),
                  status=session.get("status") or "blocked_protocol",
                  reason=session.get("reason") or "")
    result["protocol_session"] = {k: v for k, v in session.items()
                                  if k not in ("entries", "bids", "ledger", "state", "ws_frames")}
    result["state"] = session.get("state")
    result["entries"] = session.get("entries") or []
    result["bids"] = session.get("bids") or []
    result["ledger"] = session.get("ledger")
    result["sent"] = session.get("sent", 0)
    result["rounds"] = session.get("rounds", 0)
    result["responses"] = session.get("responses", 0)
    result["protocol_verified"] = False
    result["protocol_note"] = auction_protocol.PROTOCOL_UNVERIFIED_NOTE
    _write_json(out_dir, "result.json", result)
    return result


async def _generic_paid_step(page, out_dir, key, step, log, dry_run, confirmed, cfg, cfg_path, now,
                             plan_fn):
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = _result_init(step, key, cfg, dry_run=dry_run)
    log(f"[{step}] permit={result['permit']['gate_text']} enabled={cfg.get('enabled')} dry_run={dry_run} confirmed={confirmed}")
    if not cfg.get("enabled"):
        result.update(ok=True, status="skipped_permit_off",
                      reason=f"{spending.PERMIT_OFF_TEXT}：总开关关闭，付费动作保持只读/跳过")
        _write_json(out_dir, "result.json", result)
        return result
    ok_cfg, missing = spending.limits_status(cfg, key)
    if not ok_cfg:
        result.update(ok=True, status="blocked_limits_unset",
                      reason=f"{spending.SPEND_LABELS.get(key)} 预算未配置完整（缺少：{'、'.join(missing)}），只读不消费")
        _write_json(out_dir, "result.json", result)
        return result
    balance = await get_diamonds(page)
    result["balance_before"] = balance
    plan = await plan_fn(balance)
    result["plan"] = plan
    _write_json(out_dir, "plan.json", plan)
    gate = plan.get("gate") or {}
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(plan.get("dry_run_reason") or
                              f"dry-run 计划：{plan.get('summary')}；预计总价 {plan.get('estimated_total_diamonds', 0)} 钻石（未点击）"))
        _write_json(out_dir, "result.json", result)
        return result
    if gate.get("status") == "blocked_budget_exceeded":
        result.update(ok=False, status="blocked_budget_exceeded",
                      reason=gate.get("reason") or f"{spending.OVER_BUDGET_TEXT}：超过配置上限，停止")
        _write_json(out_dir, "result.json", result)
        return result
    if not plan.get("candidates") and not plan.get("action_available"):
        result.update(ok=True, status="skipped_no_action",
                      reason=plan.get("no_action_reason") or "当前界面未发现可执行的付费入口，未点击")
        _write_json(out_dir, "result.json", result)
        return result
    if not confirmed:
        result.update(ok=True, status="skipped_need_confirmation",
                      reason=(f"需运行前确认：{plan.get('summary')}，预计总价 "
                              f"{plan.get('estimated_total_diamonds', 0)} 钻石（未确认，未消费）"))
        _write_json(out_dir, "result.json", result)
        return result
    result.update(ok=True, status="skipped_ui_uncalibrated",
                  reason=(f"已通过 {spending.SPEND_LABELS.get(key)} 预算/余额校验（{plan.get('summary')}），"
                          "但该付费购买确认入口/协议参数尚未实机校准，按安全边界不盲点（未扣钻石）"))
    _write_json(out_dir, "result.json", result)
    return result


async def buy_challenge_times_once(page, ts, out_dir, log=print, dry_run=False, confirmed=False,
                                   cfg=None, cfg_path=None, now=None):
    cfg = spending.load_spending(path=cfg_path, now=now) if cfg is None else spending.reset_ledger_if_new_day(cfg, now=now)
    async def _plan(balance):
        st = {}
        try:
            st = await page.evaluate(JS_ARENA) or {}
        except Exception as e:
            st = {"err": str(e)}
        lim = spending._key_limits(cfg, "challenge_times")
        unit = lim.get("unit_price") or 0
        gate = spending.evaluate_spend(cfg, "challenge_times", unit_price=unit if unit > 0 else None, qty=1,
                                       balance=balance, now=now, for_dry_run=True)
        return {"arena": st, "candidates": [{"item": "斗魂场挑战次数", "qty": 1, "unit_price": unit}] if balance is not None or st else [],
                "action_available": False,
                "gate": gate,
                "estimated_total_diamonds": int(gate.get("total") or 0),
                "summary": f"购买挑战次数 x1（每日最多 {lim.get('max_times_per_day', 0)} 次 / {lim.get('max_diamonds', 0)} 钻石）",
                "dry_run_reason": (f"dry-run 计划：购买挑战次数 x1，单价 {unit or '以游戏内为准'}，"
                                   f"预计总价 {gate.get('total') or unit} 钻石；每日最多 {lim.get('max_times_per_day', 0)} 次 / "
                                   f"{lim.get('max_diamonds', 0)} 钻石（未点击）"),
                "no_action_reason": "未定位到可校准的「购买挑战次数」按钮/价格，只读跳过不购买"}
    return await _generic_paid_step(page, out_dir, "challenge_times", "buy_challenge_times",
                                    log, dry_run, confirmed, cfg, cfg_path, now, _plan)


async def paid_revive_once(page, ts, out_dir, log=print, dry_run=False, confirmed=False,
                           cfg=None, cfg_path=None, now=None):
    cfg = spending.load_spending(path=cfg_path, now=now) if cfg is None else spending.reset_ledger_if_new_day(cfg, now=now)
    async def _plan(balance):
        ps = []
        try:
            from . import growth
            ps = await growth._panels(page)
        except Exception:
            pass
        has_revive = any(("Relive" in p or "Revive" in p or "BuyTime" in p or "复活" in p) for p in ps)
        lim = spending._key_limits(cfg, "revive")
        gate = spending.evaluate_spend(cfg, "revive", unit_price=None, qty=1, balance=balance, now=now, for_dry_run=True)
        return {"panels": ps, "has_revive_panel": has_revive,
                "candidates": [{"item": "付费复活", "qty": 1}] if has_revive else [],
                "action_available": False,
                "gate": gate,
                "estimated_total_diamonds": int(gate.get("total") or 0),
                "summary": f"付费复活 x1（单次上限 {lim.get('max_diamonds_once', 0)} 钻石 / 每日最多 {lim.get('max_times_per_day', 0)} 次）",
                "dry_run_reason": (f"dry-run 计划：付费复活至多 1 次，单次上限 {lim.get('max_diamonds_once', 0)} 钻石，"
                                   f"每日最多 {lim.get('max_times_per_day', 0)} 次；当前有复活面板={has_revive}（未点击）"),
                "no_action_reason": "当前无复活弹窗（Relive/Revive/BuyTime），跳过不触发复活"}
    return await _generic_paid_step(page, out_dir, "revive", "paid_revive",
                                    log, dry_run, confirmed, cfg, cfg_path, now, _plan)


async def buy_fatigue_once(page, ts, out_dir, log=print, dry_run=False, confirmed=False,
                           cfg=None, cfg_path=None, now=None):
    cfg = spending.load_spending(path=cfg_path, now=now) if cfg is None else spending.reset_ledger_if_new_day(cfg, now=now)
    async def _plan(balance):
        st = {}
        try:
            from . import growth, battle_extra
            ps = await growth._panels(page)
            if "X5_KFBossEnterPanel" not in ps:
                try:
                    await page.evaluate("() => { try { com.game.kfboss.KFBossControl.ins.openPanel(); } catch(e){} }")
                    await page.wait_for_timeout(1200)
                except Exception:
                    pass
            st = await page.evaluate(battle_extra.JS_KFBOSS_STATE) or {}
        except Exception as e:
            st = {"err": str(e)}
        lim = spending._key_limits(cfg, "fatigue")
        unit = lim.get("price_per_point") or 0
        gate = spending.evaluate_spend(cfg, "fatigue", unit_price=unit if unit > 0 else None, qty=1, points=1,
                                       balance=balance, now=now, for_dry_run=True)
        return {"kfboss": {"tired": st.get("tired"), "total": st.get("total")},
                "candidates": [{"item": "神界首领疲劳点数", "qty": 1, "unit_price": unit}],
                "action_available": False,
                "gate": gate,
                "estimated_total_diamonds": int(gate.get("total") or 0),
                "summary": f"购买疲劳 1 点（每日最多 {lim.get('max_points_per_day', 0)} 点）",
                "dry_run_reason": (f"dry-run 计划：购买疲劳 1 点，单价 {unit or '以游戏内为准'}，"
                                   f"每日最多 {lim.get('max_points_per_day', 0)} 点；当前疲劳 {st.get('tired')}/{st.get('total')}（未点击）"),
                "no_action_reason": "未定位到可校准的购买疲劳按钮/价格，只读跳过不购买"}
    return await _generic_paid_step(page, out_dir, "fatigue", "buy_fatigue",
                                    log, dry_run, confirmed, cfg, cfg_path, now, _plan)


async def pay_pray_once(page, ts, out_dir, log=print, dry_run=False, confirmed=False,
                        cfg=None, cfg_path=None, now=None):
    cfg = spending.load_spending(path=cfg_path, now=now) if cfg is None else spending.reset_ledger_if_new_day(cfg, now=now)
    async def _plan(balance):
        st = {}
        try:
            from . import growth
            st = await page.evaluate(growth.JS_SOULPRAY_STATE) or {}
        except Exception as e:
            st = {"err": str(e)}
        lim = spending._key_limits(cfg, "pay_pray")
        unit = lim.get("price_per_time") or 0
        gate = spending.evaluate_spend(cfg, "pay_pray", unit_price=unit if unit > 0 else None, qty=1,
                                       balance=balance, now=now, for_dry_run=True)
        return {"soulpray": {"freeTime": st.get("freeTime"), "itemCount": st.get("itemCount"), "gold": st.get("gold")},
                "candidates": [{"item": "神魂祈愿付费次数", "qty": 1, "unit_price": unit}],
                "action_available": False,
                "gate": gate,
                "estimated_total_diamonds": int(gate.get("total") or 0),
                "summary": f"付费祈愿 1 次（每日最多 {lim.get('max_times_per_day', 0)} 次）",
                "dry_run_reason": (f"dry-run 计划：付费祈愿 1 次，单价 {unit or '以游戏内为准'}，"
                                   f"每日最多 {lim.get('max_times_per_day', 0)} 次；当前免费次数 {st.get('freeTime')}（未点击）"),
                "no_action_reason": "未定位到可校准的付费祈愿按钮/钻石价格，只读跳过不消费"}
    return await _generic_paid_step(page, out_dir, "pay_pray", "pay_pray",
                                    log, dry_run, confirmed, cfg, cfg_path, now, _plan)


def self_test():
    ok1, d1 = spending.self_test()
    ok2, d2 = auction_permit.self_test()
    return (ok1 and ok2), ["spending: " + x for x in d1] + ["auction_permit: " + x for x in d2]


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("PAID_ACTIONS_SELF_TEST", "OK" if okk else "FAIL")
