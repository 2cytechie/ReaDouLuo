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
    按勾选道具/每件最高威望/优先级/单日最大威望/单件上限/单场最大出价次数/是否允许重复出价执行；
    出价后约 5 秒随机发放，记录出价与中签/未中；未校准按钮/协议前只读探测并标记 skipped_ui_uncalibrated；
  - 钻石步骤上限/余额核对，超限立即停止并写明「预算超限」；真实消费前必须 `confirmed=True`；
  - dry-run 只列候选与预计总价，不点击。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import auction_permit, spending

JS_DIAMOND = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const pi=com.game.model.UserObj.ins._playerInfo||{};
  return {diamond:num(pi._bing), gold:num(pi._gold), coin:num(pi._coin)};
} catch(e) { return {err:String(e), diamond:null, paths:{diamond:'UserObj.ins._playerInfo._bing'}}; } }"""

# 运行时只读探测「威望」字段：扫描 _playerInfo / UserObj / 常见模型，记录实际字段名与读取路径
JS_PRESTIGE = r"""() => { try {
  const num=v=>{
    if (v && typeof v.toNumber === 'function') { try { return v.toNumber(); } catch(e) {} }
    if (typeof v === 'number' && isFinite(v)) return v;
    if (typeof v === 'string' && v.trim() !== '' && !isNaN(Number(v))) return Number(v);
    return null;
  };
  const out = {found:false, field:"", path:"", value:null, candidates:[], scanned:[],
               player_info_keys:[], source:"playerInfo", note:""};
  const seen = new Set();
  const re = /(wei.?wang|prestige|repute|reputation|fame|ming.?wang|sheng.?wang|honor|auction|威望|声望|荣誉)/i;
  const explicit = ['_weiwang','weiwang','_prestige','prestige','_repute','repute','_reputation',
                    '_fame','fame','_mingwang','_shengwang','_honorPoint','_honor','honor',
                    '_auctionMoney','_auctionCoin','_auctionPoint','_auctionScore','_bidMoney',
                    '_wei','_wang','wewang'];
  const pushCand = (path, field, v) => {
    if (out.candidates.length >= 80) return;
    const n = num(v);
    if (n === null) return;
    if (!out.candidates.some(x => x.path === path)) out.candidates.push({path, field, value:n});
  };
  const scan = (obj, base, depth, maxDepth) => {
    if (!obj || typeof obj !== 'object' || depth > maxDepth || seen.has(obj)) return;
    seen.add(obj);
    let keys = [];
    try { keys = Object.keys(obj); } catch(e) { return; }
    if (depth === 0) out.scanned.push(base + ' {' + keys.slice(0, 60).join(',') + '}');
    for (const k of keys) {
      let v; try { v = obj[k]; } catch(e) { continue; }
      const p = base + '.' + k;
      if (explicit.indexOf(k) >= 0 || re.test(k)) pushCand(p, k, v);
      if (v && typeof v === 'object') {
        if (num(v) !== null) pushCand(p, k, v);
        else if (depth < maxDepth) scan(v, p, depth + 1, maxDepth);
      }
    }
  };
  try {
    const ins = com.game.model.UserObj.ins;
    const pi = ins && ins._playerInfo;
    if (pi) {
      try { out.player_info_keys = Object.keys(pi); } catch(e) {}
      out.scanned.push('UserObj.ins._playerInfo');
      scan(pi, 'UserObj.ins._playerInfo', 0, 1);
    }
    try { out.playerInfo_alias = ins && ins.playerInfo ? 'UserObj.ins.playerInfo' : ''; } catch(e) {}
    if (ins) scan(ins, 'UserObj.ins', 0, 1);
    for (const mk of ['RoleModel','PlayerModel','MainModel','UserModel','UserVo','RoleVo']) {
      try {
        const m = com.game.model && com.game.model[mk];
        if (m && m.ins) scan(m.ins, 'com.game.model.' + mk + '.ins', 0, 2);
        else if (m) scan(m, 'com.game.model.' + mk, 0, 2);
      } catch(e) {}
    }
    try {
      const au = com.game.auction;
      if (au) {
        if (au.AuctionModel && au.AuctionModel.ins) scan(au.AuctionModel.ins, 'com.game.auction.AuctionModel.ins', 0, 1);
        if (au.AuctionControl && au.AuctionControl.ins) scan(au.AuctionControl.ins, 'com.game.auction.AuctionControl.ins', 0, 1);
      }
    } catch(e) {}
  } catch(e) { out.err = String(e); }
  // 选择优先级：显式字段名优先，其次路径包含 playerInfo
  const prefer = ['_weiwang','weiwang','_prestige','prestige','_repute','_reputation','_shengwang',
                  '_mingwang','_auctionMoney','_auctionCoin','_auctionPoint','_honorPoint','_honor','honor'];
  let chosen = null;
  for (const nm of prefer) {
    chosen = out.candidates.find(x => x.field === nm && x.path.indexOf('_playerInfo') >= 0)
          || out.candidates.find(x => x.field === nm);
    if (chosen) break;
  }
  if (!chosen) chosen = out.candidates.find(x => x.path.indexOf('_playerInfo') >= 0) || out.candidates[0] || null;
  if (chosen) {
    out.found = true; out.field = chosen.field; out.path = chosen.path; out.value = chosen.value;
  } else {
    out.note = '未在已扫描对象中找到威望字段；请在实机拍卖面板开启时运行只读探测并记录真实字段名';
  }
  return out;
} catch(e) { return {found:false, err:String(e), candidates:[], scanned:[]}; } }"""

JS_AUCTION = r"""(arg) => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const A = com.game.auction || null;
  const out = {module: !!A, opened: false, goods: [], sources: [], err: null, controlMethods: [], modelKeys: [], goodsKeys: [], currencyCandidates: [], sampleKeys: []};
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
        if (out.sampleKeys.length < 3) {
          try {
            const ks = Object.keys(vo).slice(0, 80);
            out.sampleKeys.push({keys: ks});
            for (const k of ks) {
              if (/(currency|money|coin|cost|price|weiwang|prestige|repute|fame|honor|bid|out)/i.test(k)
                  && out.currencyCandidates.length < 80) out.currencyCandidates.push(k);
            }
          } catch(e) {}
        }
        const itemId = pick(vo, ['itemModeId','itemId','modelId','goodsItemId','id']);
        const goodsId = pick(vo, ['goodsId','id','uid','guid','auctionId','orderId']);
        const name = pick(vo, ['chinaname','itemName','name','goodsName','title']) || '';
        const price = pick(vo, ['buyOutPrice','nowPrice','price','onePrice','curPrice','unitPrice','bidPrice']);
        const prestigePrice = pick(vo, ['weiwangPrice','prestigePrice','reputePrice','auctionPrice','sellPrice']);
        const currencyType = pick(vo, ['currencyType','moneyType','costType','priceType','coinType','moneyId']);
        const bindEndType = pick(vo, ['bindEndType','bind_end_type']);
        const endTime = pick(vo, ['endTime','end_time','sellEndTime']);
        const leftMs = pick(vo, ['leftTime','leftMs','remainTime','restTime']);
        const qty = pick(vo, ['num','count','goodsNum','sellNum']);
        const state = pick(vo, ['state','status']);
        out.goods.push({goodsId: normId(goodsId), itemId: normId(itemId), name: String(name),
          unit_price: num(price), prestige_price: prestigePrice === null ? null : num(prestigePrice),
          currency_type: currencyType === null ? null : String(currencyType),
          bindEndType: bindEndType === null || bindEndType === undefined ? null : num(bindEndType),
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


async def probe_prestige(page):
    """只读探测游戏内「威望」字段：返回 probe dict（found/field/path/value/candidates/scanned）。"""
    try:
        r = await page.evaluate(JS_PRESTIGE)
    except Exception as e:
        return {"found": False, "field": "", "path": "", "value": None, "candidates": [],
                "scanned": [], "err": f"{type(e).__name__}: {e}",
                "note": "威望字段探测异常（保持只读，不猜测、不消费）"}
    if not isinstance(r, dict):
        return {"found": False, "field": "", "path": "", "value": None, "candidates": [],
                "scanned": [], "note": "威望字段探测返回格式异常"}
    if r.get("value") is not None:
        try:
            r["value"] = int(round(float(r["value"])))
        except (TypeError, ValueError):
            pass
    return r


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
                r["sampleKeys"] = r2.get("sampleKeys") or r.get("sampleKeys") or []
                r["currencyCandidates"] = r2.get("currencyCandidates") or r.get("currencyCandidates") or []
                r["modelKeys"] = r2.get("modelKeys") or r.get("modelKeys") or []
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
        "ok": bool(cat.get("ok")), "readonly": True, "currency": auction_permit.CURRENCY,
        "currency_label": auction_permit.CURRENCY_LABEL,
        "opened": bool(cat.get("opened")), "sources": cat.get("sources"),
        "goods_count": len(goods), "goods_sample": sample,
        "goods_keys": cat.get("sampleKeys") or [], "currency_candidates": cat.get("currencyCandidates") or [],
        "banAuction": cat.get("banAuction"), "banTimestemp": cat.get("banTimestemp"),
        "prestige": {"value": prestige, "found": bool(probe.get("found")),
                     "field": probe.get("field") or "", "path": probe.get("path") or "",
                     "candidates": (probe.get("candidates") or [])[:40],
                     "player_info_keys": (probe.get("player_info_keys") or [])[:80],
                     "scanned": probe.get("scanned") or [],
                     "note": probe.get("note") or ""},
        "err": cat.get("err"),
        "note": "只读探测：仅打开面板/读取列表与威望余额，不点击任何商品/一口价/确认按钮",
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _write_json(out_dir, "catalog.json", cat)
    _write_json(out_dir, "probe.json", info)
    try:
        cal = auction_permit.load_calibration()
        cal["items_catalog"] = [{"name": g.get("name") or "", "item_id": g.get("itemId") or "",
                                 "goods_id": g.get("goodsId") or "", "price": g.get("unit_price"),
                                 "bindEndType": g.get("bindEndType"), "leftMs": g.get("leftMs")}
                                for g in goods[:200]]
        cal["items_refreshed_at"] = info["time"]
        cal["goods_sample"] = sample
        if probe.get("found"):
            cal["prestige_field"] = probe.get("path") or probe.get("field") or ""
            cal["prestige_balance_sample"] = prestige
        cal["uncalibrated_fields"] = auction_permit.calibration_status(cal)[1]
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


async def _execute_auction_calibrated(page, ts, queue, cfg, out_dir, log=print, now=None):
    """已校准后的一口价执行框架：按间隔轮转出价→确认→记录→约 5 秒后跟踪结果。

    仅当 auction_calibration_cfg 全部字段校准（calibrated=true + 按钮/列表/道具清单/威望字段）时执行；
    未校准时由调用方直接返回 skipped_ui_uncalibrated，绝不盲点。
    """
    cal = auction_permit.load_calibration()
    ok_cal, missing = auction_permit.calibration_status(cal)
    if not ok_cal:
        return {"ok": True, "status": "skipped_ui_uncalibrated",
                "uncalibrated": missing, "bids": [], "entries": [],
                "reason": ("拍卖按钮/列表/道具清单尚未实机校准（缺少："
                           + "、".join(missing) + "），按安全边界不盲点购买（未扣威望）")}
    session_id = time.strftime("s%Y%m%d_%H%M%S")
    entries = []
    max_bids = auction_permit._as_int(cfg.get("max_bids_per_session"), 0)
    interval_ms = auction_permit._as_int(cfg.get("bid_interval_ms", 8), 4, 16)
    bid_bt = cal.get("buyout_button") or {}
    cf_bt = cal.get("confirm_button") or {}
    row_h = int((cal.get("goods_list") or {}).get("row_height") or 0)
    for idx, cand in enumerate(queue):
        if max_bids > 0 and idx >= max_bids:
            break
        balance, probe = await get_prestige(page)
        gate = auction_permit.evaluate_spend(
            cfg, unit_price=cand.get("unit_price"), qty=1, balance=balance,
            item_name=cand.get("name"), item_id=cand.get("itemId"), session_bids=idx,
            session_item_bids=0, now=now, rule_key=cand.get("rule_key"))
        if not gate.get("ok"):
            if log:
                log(f"[auction] 出价前门禁停止: {gate.get('reason')}")
            break
        # 已校准路径（未来实机校准后启用）：点击一口价 → 确认（每轮 4~16ms 随机间隔）
        try:
            await page.mouse.click(int(bid_bt.get("x") or 0),
                                   int(bid_bt.get("y") or 0) + (idx * row_h))
            await page.wait_for_timeout(auction_permit.next_bid_interval_ms(cfg))
            await page.mouse.click(int(cf_bt.get("x") or 0), int(cf_bt.get("y") or 0))
            await page.wait_for_timeout(120)
        except Exception as e:
            if log:
                log(f"[auction] 点击一口价/确认异常，停止出价: {e}")
            break
        after_bal, _ = await get_prestige(page)
        cfg = auction_permit.record_bid(
            cfg, item=cand.get("name") or "", item_id=cand.get("itemId") or "",
            unit_price=cand.get("unit_price"), qty=1, total=cand.get("total") or cand.get("unit_price"),
            balance_before=balance, balance_after=after_bal, source="auction_buy",
            now=now, session_id=session_id, bid_seq=idx + 1, outcome="pending")
        try:
            auction_permit.save_permit(cfg, path=None, now=now)
        except Exception:
            pass
        entry = (cfg.get("ledger", {}).get("entries") or [])[-1]
        entries.append(entry)
        if log:
            log(f"[auction] 出价 #{idx + 1}: {cand.get('name')} 单价 {cand.get('unit_price')} 威望 "
                f"余额 {balance} -> {after_bal}（约 5 秒后随机发放）")
        await page.wait_for_timeout(interval_ms)
    # 约 5 秒随机发放后跟踪中签/未中（单笔可按余额变化判断；多笔/无法读取时保留 unknown 并如实标注）
    if entries:
        draw_wait_ms = 5000
        log(f"[auction] 等待约 {draw_wait_ms / 1000:g} 秒随机发放并跟踪结果...")
        try:
            await page.wait_for_timeout(draw_wait_ms)
        except Exception:
            pass
        bal_after, probe_after = await get_prestige(page)
        first_before = entries[0].get("balance_before")
        total_deducted = None
        if bal_after is not None and first_before is not None:
            total_deducted = max(0.0, float(first_before) - float(bal_after))
        led_entries = cfg.get("ledger", {}).get("entries") or []
        base_idx = max(0, len(led_entries) - len(entries))
        outcome_counts = {"won": 0, "lost": 0, "unknown": 0}
        for k, e in enumerate(entries):
            total = float(e.get("total") or 0)
            if len(entries) == 1 and total_deducted is not None:
                out = "won" if total_deducted >= max(1.0, total) * 0.9 else "lost"
            elif total_deducted is None:
                out = "unknown"
            else:
                out = "unknown"
            cfg = auction_permit.record_outcome(cfg, entry_index=base_idx + k, outcome=out,
                                                balance_after=bal_after, session_id=session_id)
            outcome_counts[out] = outcome_counts.get(out, 0) + 1
        try:
            auction_permit.save_permit(cfg, path=None, now=now)
        except Exception:
            pass
        entries = (cfg.get("ledger", {}).get("entries") or [])[base_idx:]
        ledger = auction_permit.ledger_summary(cfg, now=now)
        log(f"[auction] 结果跟踪：中签 {outcome_counts['won']} / 未中 {outcome_counts['lost']} / "
            f"待确认 {outcome_counts['unknown']}；当前威望余额={bal_after}"
            + ("" if probe_after.get("found") else "（未找到威望字段，结果保留 unknown）"))
    if entries:
        try:
            for p in (Path(out_dir) / "auction_entries.json",
                      Path(out_dir).parent / "auction_entries.json"):
                old = []
                if p.is_file():
                    try:
                        old = json.loads(p.read_text(encoding="utf-8"))
                    except Exception:
                        old = []
                if not isinstance(old, list):
                    old = []
                for e in entries:
                    if e not in old:
                        old.append(e)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
    result = {"ok": True, "status": "executed" if entries else "skipped_no_candidate",
              "bids": entries, "entries": entries, "session_id": session_id,
              "ledger": ledger if entries else auction_permit.ledger_summary(cfg, now=now),
              "reason": (f"已按校准配置出价 {len(entries)} 次（同一件最多 5 人抢，约 5 秒后随机发放；"
                         f"中签/未中已记录，多笔或无法从余额判断时标 unknown 待核对）" if entries else "无候选可出价")}
    return result


async def auction_buy_once(page, ts, out_dir, log=print, dry_run=False, confirmed=False,
                           cfg=None, cfg_path=None, now=None):
    """中枢拍卖（跨服一口价，可选）：独立「拍卖许可」，币种=威望。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    cfg = auction_permit.load_permit(path=cfg_path, now=now) if cfg is None else auction_permit.reset_ledger_if_new_day(cfg, now=now)
    result = _auction_result_init(cfg, dry_run=dry_run)
    log(f"[auction] permit={result['permit']['gate_text']} enabled={cfg.get('enabled')} "
        f"currency=威望 dry_run={dry_run} confirmed={confirmed}")
    if not cfg.get("enabled"):
        result.update(ok=True, status="skipped_permit_off",
                      reason=f"{auction_permit.PERMIT_OFF_TEXT}：总开关关闭，仅只读不竞拍（需在控制台「拍卖许可」开启并配置道具/上限）")
        _write_json(out_dir, "result.json", result)
        return result
    ok_cfg, missing = auction_permit.limits_status(cfg)
    if not ok_cfg:
        result.update(ok=True, status="blocked_limits_unset",
                      reason=f"拍卖许可未配置完整（缺少：{'、'.join(missing)}），只读浏览不竞拍")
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
    # 只读读取拍卖面板与威望字段/余额（不点击商品/购买）
    cat = await _auction_catalog(page, open_panel=True, log=log)
    result["catalog"] = {"ok": cat.get("ok"), "opened": cat.get("opened"), "sources": cat.get("sources"),
                         "goods_count": len(cat.get("goods") or []), "banAuction": cat.get("banAuction"),
                         "err": cat.get("err")}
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
        f"rejected={len(plan['rejected'])} balance={balance} prestige_field={probe.get('path') or '未找到'}")
    for c in plan["candidates"]:
        log(f"[auction] 候选: {c['name'] or c['itemId']} 单价 {c['unit_price']:.0f} 威望 x{c['qty']} "
            f"共 {c['total']:.0f} 威望（优先级 {c.get('priority')}）")
    if balance is None:
        plan["note"] = ((plan.get("note") or "") +
                        "；未找到威望字段/余额（只读探测结果见 prestige_probe），无法校验余额，不执行出价").strip("；")
    if no_real_data:
        result.update(ok=True, status="no_real_auction_data",
                      reason="未接入真实拍卖数据：未读到实时拍卖商品列表，不生成商品/价格/记录，不假装执行出价或一口价")
        _write_json(out_dir, "result.json", result)
        return result
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry-run 计划（威望）：候选 {len(plan['candidates'])} 件，"
                              f"预计总价 {plan['estimated_total_prestige']} 威望"
                              f"（未点击购买；实时商品 {len(cat.get('goods') or [])} 件；"
                              f"单场最多 {cfg.get('max_bids_per_session') or '不限'} 次，"
                              f"间隔 {cfg.get('bid_interval_min_ms', 4)}~{cfg.get('bid_interval_max_ms', 16)}ms 每轮随机，"
                              f"计划发送 {cfg.get('plan_send_time', '20:30:59')}）"))
        _write_json(out_dir, "result.json", result)
        return result
    if not confirmed:
        result.update(ok=True, status="skipped_need_confirmation",
                      reason=(f"需运行前确认：将按勾选道具与优先级出价 {len(plan['candidates'])} 件，"
                              f"预计总价 {plan['estimated_total_prestige']} 威望（未确认，未出价）"))
        _write_json(out_dir, "result.json", result)
        return result
    if balance is None:
        result.update(ok=True, status="blocked_prestige_unknown",
                      reason="未读取到威望字段/余额（请先运行只读探测确认威望字段与拍卖面板），按安全边界不出价")
        _write_json(out_dir, "result.json", result)
        return result
    if not plan["candidates"]:
        over = next((r for r in plan["rejected"]
                     if str(r.get("status") or "").startswith(("blocked_budget", "blocked_insufficient",
                                                               "blocked_session"))), None)
        if over:
            result.update(ok=False, status=over.get("status") or "blocked_budget_exceeded",
                          reason=over.get("reason") or f"{auction_permit.OVER_BUDGET_TEXT}：{over.get('reason')}")
        else:
            result.update(ok=True, status="skipped_no_candidate",
                          reason="勾选道具中暂无可一口价竞拍商品（bindEndType==0/威望余额/上限满足），未出价")
        _write_json(out_dir, "result.json", result)
        return result
    # 真实出价：未校准按钮/确认框前只读，不盲点
    sched = auction_permit.build_bid_schedule(plan["candidates"], cfg, balance)
    exec_res = await _execute_auction_calibrated(page, ts, sched["queue"], cfg, out_dir,
                                                log=log, now=now)
    result.update(ok=bool(exec_res.get("ok", True)),
                  status=exec_res.get("status") or "skipped_ui_uncalibrated",
                  reason=exec_res.get("reason") or "")
    if exec_res.get("uncalibrated"):
        result["uncalibrated"] = exec_res.get("uncalibrated")
    result["session_plan"] = sched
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
