"""付费/钻石消费步骤（受「钻石消费许可」总开关与逐项上限约束）。

覆盖：
  - `auction_buy`         中枢拍卖（可选，原版 `auctionbuy` / `38. 中枢拍卖`）：跨服一口价
  - `buy_challenge_times` 购买挑战次数（可选）
  - `paid_revive`         付费复活（可选）
  - `buy_fatigue`         购买疲劳（可选）
  - `pay_pray`            付费祈愿（可选）

安全设计：
  - 总开关默认关闭：未开启时只读/skipped，不点击任何消费按钮；
  - 开启后按项目上限 + 物品白名单 + 当日累计 + 当前钻石余额核对，超限立即停止并写明「预算超限」；
  - 真实消费前必须 `confirmed=True`（GUI 运行前确认弹窗 / CLI 显式确认），否则只读列出计划不购买；
  - 每次真实消费前后读取钻石余额并写入账本（spending.record_spend），结果含 spend_entries/spend_ledger；
  - dry-run 只列候选与预计总价，不点击；
  - 原版拍卖字段/入口依据见 docs/13 §8.33（说明书 §11 + 既有 `_guard_boot.py` 静态拆解记录 + 运行时模块只读探测）。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import spending

JS_DIAMOND = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const pi=com.game.model.UserObj.ins._playerInfo||{};
  return {diamond:num(pi._bing), gold:num(pi._gold), coin:num(pi._coin)};
} catch(e) { return {err:String(e), diamond:null}; } }"""

JS_AUCTION = r"""(arg) => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const A = com.game.auction || null;
  const out = {module: !!A, opened: false, goods: [], sources: [], err: null, controlMethods: [], modelKeys: []};
  if (!A) return out;
  let C=null, M=null;
  try { C = A.AuctionControl && A.AuctionControl.ins; } catch(e) {}
  try { M = A.AuctionModel && A.AuctionModel.ins; } catch(e) {}
  try { out.controlMethods = C ? Object.keys(C).filter(k => /open|panel/i.test(k)) : []; } catch(e) {}
  try { out.opened = !!(C && (C.isAuctionOpen || (C.get_isAuctionOpen && C.get_isAuctionOpen()))); } catch(e) {}
  if (arg && arg.open && !out.opened && C) {
    try {
      if (typeof C.openAuctionPanel === 'function') { C.openAuctionPanel(); out.opened = true; }
      else if (typeof C.openPanel === 'function') { C.openPanel(); out.opened = true; }
    } catch(e) { out.err = 'open: ' + String(e); }
  }
  if (!M) return out;
  try { out.modelKeys = Object.keys(M).slice(0, 80); } catch(e) {}
  const normId = v => { if (v == null) return ''; try { if (typeof v === 'object' && typeof v.toString === 'function') { const s=String(v.toString()); if (s && s !== '[object Object]') return s; } } catch(e) {} return String(v); };
  const pick = (o, keys) => { for (const k of keys) { try { if (o && o[k] !== undefined && o[k] !== null) return o[k]; } catch(e) {} } return null; };
  const pushGoods = (srcLabel, arr) => {
    try {
      if (!arr) return;
      const list = Array.isArray(arr) ? arr : (Array.isArray(arr.vos) ? arr.vos : Object.values(arr));
      out.sources.push(srcLabel + ':' + list.length);
      for (const raw of list.slice(0, 120)) {
        if (!raw || typeof raw !== 'object') continue;
        const vo = raw.vo || raw.goodsVo || raw._vo || raw;
        const itemId = pick(vo, ['itemModeId','itemId','modelId','goodsItemId','id']);
        const goodsId = pick(vo, ['goodsId','id','uid','guid','auctionId','orderId']);
        const name = pick(vo, ['chinaname','itemName','name','goodsName','title']) || '';
        const price = pick(vo, ['buyOutPrice','nowPrice','price','onePrice','curPrice','unitPrice','bidPrice']);
        const bindEndType = pick(vo, ['bindEndType','bind_end_type']);
        const endTime = pick(vo, ['endTime','end_time','sellEndTime']);
        const leftMs = pick(vo, ['leftTime','leftMs','remainTime','restTime']);
        const qty = pick(vo, ['num','count','goodsNum','sellNum']);
        const state = pick(vo, ['state','status']);
        out.goods.push({goodsId: normId(goodsId), itemId: normId(itemId), name: String(name),
          unit_price: num(price), bindEndType: bindEndType === null || bindEndType === undefined ? null : num(bindEndType),
          endTime: endTime === null ? null : num(endTime), leftMs: leftMs === null ? null : num(leftMs),
          qty: qty === null ? 1 : num(qty), state: state === null ? null : num(state), source: srcLabel});
      }
    } catch(e) {}
  };
  try { pushGoods('auctionGoods', M.auctionGoods); } catch(e) {}
  try { pushGoods('nextAuctionGoods', M.nextAuctionGoods); } catch(e) {}
  try { pushGoods('newGoodsOnSale', M.newGoodsOnSale); } catch(e) {}
  try { out.banAuction = !!(M.banAuction); out.banTimestemp = num(M.banTimestemp); out.hasAuction = !!M.hasAuction; } catch(e) {}
  try { out.protocolMethods = Object.keys(A.AuctionProtocol && A.AuctionProtocol.prototype || {}).filter(k => /cm_/.test(k)); } catch(e) {}
  return out;
} catch(e) { return {err:String(e), goods: []}; } }"""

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
    res = {"ok": False, "opened": False, "goods": [], "sources": [], "err": None}
    try:
        r = await page.evaluate(JS_AUCTION, {"open": bool(open_panel)})
    except Exception as e:
        r = {"err": f"{type(e).__name__}: {e}", "goods": []}
    if not isinstance(r, dict):
        r = {"err": "invalid result", "goods": []}
    if open_panel:
        try:
            await page.wait_for_timeout(1200)
            r2 = await page.evaluate(JS_AUCTION, {"open": False})
            if isinstance(r2, dict):
                if r2.get("goods"):
                    r["goods"] = r2.get("goods")
                r["sources"] = r2.get("sources") or r.get("sources")
                r["opened"] = r2.get("opened") or r.get("opened")
                r["banAuction"] = r2.get("banAuction")
                r["banTimestemp"] = r2.get("banTimestemp")
        except Exception:
            pass
    # 去重
    seen, goods = set(), []
    for g in (r.get("goods") or []):
        key = (str(g.get("goodsId") or ""), str(g.get("itemId") or ""), str(g.get("unit_price")), str(g.get("name")))
        if key in seen:
            continue
        seen.add(key)
        goods.append(g)
    r["goods"] = goods
    r["ok"] = bool(r.get("goods"))
    if log:
        log(f"[auction] catalog opened={r.get('opened')} sources={r.get('sources')} goods={len(goods)} "
            f"ban={r.get('banAuction')} err={r.get('err')}")
    return r


def _auction_plan(goods, cfg, now=None, item_balance=None):
    """按白名单 + bindEndType==0 + 上限筛选候选并计算计划总价（只读，不点击）。"""
    lim = spending._key_limits(cfg, "auction")
    approved, rejected = [], []
    total = 0
    work = cfg
    for g in sorted(goods or [], key=lambda x: (float(x.get("unit_price") or 0), str(x.get("goodsId") or ""))):
        name, iid, price = g.get("name") or "", g.get("itemId") or "", float(g.get("unit_price") or 0)
        if g.get("bindEndType") is not None and int(g.get("bindEndType")) != 0:
            rejected.append({"item": name or iid, "unit_price": price, "reason": "保护期/不可一口价 (bindEndType!=0)"})
            continue
        gate = spending.evaluate_spend(work, "auction", unit_price=price, qty=1, balance=item_balance,
                                       item_name=name, item_id=iid, now=now)
        if not gate.get("ok"):
            rejected.append({"item": name or iid, "unit_price": price,
                             "reason": gate.get("reason"), "status": gate.get("status")})
            if gate.get("status") == "blocked_budget_exceeded":
                break
            continue
        approved.append({"goodsId": g.get("goodsId"), "itemId": iid, "name": name, "unit_price": price,
                         "qty": 1, "total": gate.get("total", price), "bindEndType": g.get("bindEndType"),
                         "endTime": g.get("endTime"), "leftMs": g.get("leftMs")})
        total += float(gate.get("total", price))
        work = spending.record_spend(work, "auction", item=name or iid, unit_price=price, qty=1,
                                     total=gate.get("total", price), balance_before=item_balance,
                                     balance_after=None, source="plan", now=now)
    return {"candidates": approved, "rejected": rejected[:30], "planned_items": len(approved),
            "estimated_total_diamonds": int(round(total))}


async def auction_buy_once(page, ts, out_dir, log=print, dry_run=False, confirmed=False,
                           cfg=None, cfg_path=None, now=None):
    """中枢拍卖（跨服一口价）可选付费步骤：白名单 + 单件最高价 + 单日预算 + 最多件数 + 运行前确认。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    cfg = spending.load_spending(path=cfg_path, now=now) if cfg is None else spending.reset_ledger_if_new_day(cfg, now=now)
    result = _result_init("auction_buy", "auction", cfg, dry_run=dry_run)
    log(f"[auction] permit={result['permit']['gate_text']} enabled={cfg.get('enabled')} dry_run={dry_run} confirmed={confirmed}")
    if not cfg.get("enabled"):
        result.update(ok=True, status="skipped_permit_off",
                      reason=f"{spending.PERMIT_OFF_TEXT}：总开关关闭，仅只读不购买（需在控制台开启并配置白名单/预算）")
        _write_json(out_dir, "result.json", result)
        return result
    ok_cfg, missing = spending.limits_status(cfg, "auction")
    if not ok_cfg:
        result.update(ok=True, status="blocked_limits_unset",
                      reason=f"拍卖预算未配置完整（缺少：{'、'.join(missing)}），只读浏览不购买")
        _write_json(out_dir, "result.json", result)
        return result
    # 只读读取拍卖目录（允许打开拍卖面板，不点击任何商品/购买）
    cat = await _auction_catalog(page, open_panel=True, log=log)
    result["catalog"] = {"ok": cat.get("ok"), "opened": cat.get("opened"), "sources": cat.get("sources"),
                         "goods_count": len(cat.get("goods") or []), "banAuction": cat.get("banAuction"),
                         "err": cat.get("err")}
    _write_json(out_dir, "catalog.json", cat)
    await _shot(page, out_dir, "before.png")
    balance = await get_diamonds(page)
    result["balance_before"] = balance
    plan = _auction_plan(cat.get("goods") or [], cfg, now=now, item_balance=balance)
    max_spend = spending.plan_for_steps(cfg, ["auction"], now=now)["items"][0]["max_spend_diamonds"]
    if not cat.get("goods"):
        plan["note"] = "未读到实时拍卖商品列表；以下按配置上限估算，实际运行前需以游戏内列表为准"
        plan["estimated_max_total_diamonds"] = int(max_spend or 0)
    result["plan"] = plan
    _write_json(out_dir, "plan.json", plan)
    log(f"[auction] candidates={len(plan['candidates'])} total={plan['estimated_total_diamonds']} "
        f"rejected={len(plan['rejected'])} balance={balance}")
    for c in plan["candidates"]:
        log(f"[auction] 候选: {c['name'] or c['itemId']} 单价 {c['unit_price']:.0f} x{c['qty']} 共 {c['total']:.0f} 钻石")
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry-run 计划：白名单 {spending._key_limits(cfg, 'auction')['whitelist']}，"
                              f"候选 {len(plan['candidates'])} 件，预计总价 {plan['estimated_total_diamonds']} 钻石"
                              f"（未点击购买；实时商品 {len(cat.get('goods') or [])} 件）"))
        _write_json(out_dir, "result.json", result)
        return result
    if not confirmed:
        result.update(ok=True, status="skipped_need_confirmation",
                      reason=(f"需运行前确认：将按白名单购买 {len(plan['candidates'])} 件，"
                              f"预计总价 {plan['estimated_total_diamonds']} 钻石（未确认，未购买）"))
        _write_json(out_dir, "result.json", result)
        return result
    # 真实执行前二次校验：预算/白名单/余额（逐件）
    if not plan["candidates"]:
        # 可能全部被白名单/预算拦截；如存在预算超限拒绝记录，明确报告
        over = next((r for r in plan["rejected"] if r.get("status") == "blocked_budget_exceeded"), None)
        if over:
            result.update(ok=False, status="blocked_budget_exceeded",
                          reason=f"{spending.OVER_BUDGET_TEXT}：{over.get('reason')}")
        else:
            result.update(ok=True, status="skipped_no_candidate",
                          reason="白名单内暂无可一口价购买商品（bindEndType==0），未购买")
        _write_json(out_dir, "result.json", result)
        return result
    # 原版协议/确认框参数未完成实机校准：按安全边界不盲点，保留候选与预算校验结果
    result.update(ok=True, status="skipped_ui_uncalibrated",
                  reason=(f"已通过白名单/预算/余额校验（候选 {len(plan['candidates'])} 件，"
                          f"预计总价 {plan['estimated_total_diamonds']} 钻石），"
                          "但原版 cm_buyOutCrossAuction 参数与确认弹窗尚未实机校准，"
                          "按安全边界不盲点购买（未扣钻石）；请先用 dry-run 核对候选清单"))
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
    ok, details = spending.self_test()
    return ok, ["spending: " + x for x in details]


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("PAID_ACTIONS_SELF_TEST", "OK" if okk else "FAIL")
