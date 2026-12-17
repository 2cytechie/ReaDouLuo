"""装备与养成链：带前置校验的受控单步。

覆盖：
  - 装备一键穿戴（X5_RoleEquip「一键穿戴」，仅换装、不消耗）
  - 套装升级 / 强化套装（X5_SuitPanel → X5_SuitPartTipPanel「升阶」，仅材料）
  - 魂导器强化（ArtifactModel；无魂导器数据时只记录不点击）
  - 魂环亲和（X5_HunHuanAffinityPanel；已满级只记录，不点击）
  - 天赋学习（X5_GeniusSkillPanel → 天赋 tips「升级」，消耗免费天赋点）

安全边界（docs/13）：
  - 只读 Laya 运行时树/模型定位面板与数据；点击前校验面板、文本、坐标与消耗；
  - 每步只执行一次动作（一键穿戴 1 次、升阶 1 次、升级 1 次）；
  - 任何含钻石/付费/购买/复活/拍卖/商城/支付/拆解/一键满级的项拒绝执行；
  - 套装升阶必须读到消耗且全部为材料（套装石/强化套装石），钻石/金币不变；
  - 天赋仅在天赋点>0、tip 等级未达品质上限且无禁词时点击「升级」一次；
  - 支持 dry_run（只读探测，不点击消费按钮）。
"""
import json
import re
import time
from pathlib import Path

from . import cleanup
from .cleanup import is_blocked_name

BLOCKED_WORDS = ("钻石", "充值", "付费", "购买", "复活", "拍卖", "商城", "支付", "拆解", "一键满级", "还原", "回退", "转换")


def _norm(s):
    return re.sub(r"\s+", "", str(s or ""))


def is_blocked_text(s):
    t = str(s or "")
    if any(w in t for w in BLOCKED_WORDS):
        return True
    if "钻" in t:
        return True
    return is_blocked_name(t)


# ────────────────────────── 纯逻辑校验 ──────────────────────────

def check_growth_cost(items, owned=None):
    """校验成长消耗：仅允许材料/金币，拒绝钻石/付费项。

    items: [{'itemId'|'modelId': id, 'itemNum'|'num': n, 'name': str}]
    owned: 可选 {id: count}，用于判断是否足够。
    """
    owned = owned or {}
    detail = []
    blocked = []
    missing = []
    for it in items or []:
        iid = it.get("itemId", it.get("modelId"))
        num = it.get("itemNum", it.get("num"))
        name = it.get("name") or ""
        own = it.get("owned", owned.get(iid))
        if is_blocked_text(name):
            blocked.append(name)
        detail.append({"itemId": iid, "itemNum": num, "name": name, "owned": own})
        if own is not None and isinstance(num, (int, float)) and own < num:
            missing.append({"itemId": iid, "name": name, "owned": own, "need": num})
    if not detail:
        return {"ok": False, "reason": "未读到消耗配置", "detail": [], "missing": [], "blocked": []}
    if blocked:
        return {"ok": False, "reason": f"消耗含钻石/付费项，拒绝执行: {','.join(blocked)}",
                "detail": detail, "missing": missing, "blocked": blocked}
    if missing:
        return {"ok": False, "reason": "材料不足", "detail": detail, "missing": missing, "blocked": []}
    return {"ok": True, "reason": "消耗全部为材料/金币，非钻石付费",
            "detail": detail, "missing": [], "blocked": []}


def evaluate_affinity_state(affinity_map, max_level=50):
    """判断魂环亲和是否已满：全部孔位 level >= max_level。"""
    levels = []
    for k, v in (affinity_map or {}).items():
        if isinstance(v, dict):
            lv = v.get("level")
            if isinstance(lv, (int, float)):
                levels.append(lv)
    if not levels:
        return {"maxed": False, "levels": [], "reason": "未读到亲和度"}
    return {"maxed": all(lv >= max_level for lv in levels), "levels": levels,
            "reason": "魂环亲和度已满" if all(lv >= max_level for lv in levels) else "存在未满孔位"}


def pick_talent_candidate(configs):
    """从角色天赋配置中挑可升级候选：lv < max，优先无品质上限(qualLv==0)，等级低者优先。"""
    best = None
    for c in configs or []:
        try:
            lv = int(c.get("qLevel") or 0)
            mx = int(c.get("qMaxLevel") or 0)
        except Exception:
            continue
        if mx <= 0 or lv >= mx:
            continue
        qual = int(c.get("qualityLv") or 0)
        key = (0 if qual == 0 else 1, qual, lv, int(c.get("qId") or 0))
        cand = {"qId": c.get("qId"), "qSkillId": c.get("qSkillId"), "name": c.get("qName") or c.get("name"),
                "cls": int(c.get("qClass") or 0), "lv": lv, "max": mx, "qualLv": qual, "part": c.get("part")}
        if best is None or key < best[0]:
            best = (key, cand)
    return best[1] if best else None


# ────────────────────────── 运行时 JS ──────────────────────────

JS_GROWTH_CORE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const U=com.game.model.UserObj.ins; const P=U.getPlayerList()||[];
  const B=com.game.bag.model.BagModel.ins, C=com.game.bag.model.BagCfgObj.ins;
  const main=P[0]||{}; const pid=String(main.personId||'');
  const counts={}; for(const it of (B.bagData||[])){ if(!it) continue; const id=it.itemModeId; if(id==null) continue; counts[id]=(counts[id]||0)+(it.num||0); }
  const names={}; for(const id of Object.keys(counts)){ try{ const c=C.getItemById(parseInt(id)); if(c) names[id]=c.chinaname; }catch(e){} }
  const pi=U._playerInfo||{};
  const G=com.game.controller.genius.GeniusController.ins.model;
  const players=P.map((p)=>{ const q=String(p.personId||''); const gv=(G._player2GeniusInfoVo||{})[q]||{};
    return {pid:q,name:p._playerName||p.name||null,level:num(p._level||p.level),fightPower:num(p._fightPower),
      geniusPoint:num(gv._geniusPoint),idsLen:(gv._ids||[]).length,ids:(gv._ids||[]).map(x=>num(x)),
      type2Point:gv._type2Point?Object.fromEntries(Object.keys(gv._type2Point).map(k=>[k,num(gv._type2Point[k])])):null};
  });
  let equipSig=null;
  try{ const E=com.game.equip.model.RoleEquipModel.ins; const arr=E.equipArr;
    if(Array.isArray(arr)){ equipSig=arr.map(x=>x?{pos:x.pos,itemModeId:x.itemModeId,quality:x.quality,equipScore:num(x.equipScore),isEquiped:x.isEquiped,enhanceL:x.enhanceL}:null).slice(0,20); }
  }catch(e){}
  let attr=null; try{ const a=main._attribute; if(a){ attr={}; for(const k of Object.keys(a)){ const v=num(a[k]); if(typeof v==='number') attr[k]=v; } } }catch(e){}
  const S=com.game.suit.model.SuitModel.ins; const si=(S.info&&S.info.suitInfos||{})[pid]||{}; const sd={};
  for(const k of Object.keys(si.suitDatas||{})){ sd[k]={suitLevel:si.suitDatas[k].suitLevel,suitLevel2:si.suitDatas[k].suitLevel2,suitExtraLevel:si.suitDatas[k].suitExtraLevel}; }
  const A=com.game.wuHun.model.HunHuanAffinityModel.ins; const am=(A._affineMapInfo||{})[pid]||{}; const aff={};
  for(const k of Object.keys(am)){ const v=am[k]; aff[k]={level:v&&v.level,exp:v&&v.exp}; }
  return {pid:pid,mainName:main._playerName||main.name||null,
    resources:{diamond:num(pi._bing),gold:num(pi._gold),coin:num(pi._coin),level:num(pi._level)},
    fightPower:num(main._fightPower), attr:attr, equipSig:equipSig,
    bag:{total:(B.bagData||[]).length,totalNum:B.totalBagNum,itemSum:Object.values(counts).reduce((a,b)=>a+b,0)},
    bagCounts:counts, bagNames:names,
    players:players, suit:sd, suitPower:si.suitPower||null, affinity:aff,
    artifact:{bagLen:(com.game.artifact.model.ArtifactModel.ins.bagData||[]).length,
      data:!!com.game.artifact.model.ArtifactModel.ins.artifactData,
      betterArr:(com.game.artifact.model.ArtifactModel.ins.betterArr||[]).length}
  };
} catch(e){ return {err:String(e)}; } }"""

JS_GENIUS_CANDIDATES = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const U=com.game.model.UserObj.ins; const P=U.getPlayerList()||[];
  const M=com.game.controller.genius.GeniusController.ins.model;
  const out=[];
  for(let idx=0; idx<P.length; idx++){
    const p=P[idx]; const pid=String(p.personId||'');
    const gv=(M._player2GeniusInfoVo||{})[pid]||{};
    const info={idx:idx, pid:pid, name:p._playerName||p.name||null, point:num(gv._geniusPoint), idsLen:(gv._ids||[]).length,
      type2Point:gv._type2Point?Object.fromEntries(Object.keys(gv._type2Point).map(k=>[k,num(gv._type2Point[k])])):null, configs:[]};
    let list=null; try{ list=M.getGeniusConfigListByRoleId?M.getGeniusConfigListByRoleId(pid):(M._geniusConfigList||{})[pid]; }catch(e){}
    if(Array.isArray(list)){
      for(const c of list){
        try{ info.configs.push({qId:num(c.qId),qSkillId:num(c.qSkillId),qName:c.qName||null,qClass:c.qClass,qLevel:num(c.qLevel),qMaxLevel:num(c.qMaxLevel),qualityLv:c.qualityLv,part:c.part}); }catch(e){}
      }
    }
    out.push(info);
  }
  return {roles:out};
} catch(e){ return {err:String(e)}; } }"""

JS_SUIT_COST = r"""() => { try {
  const U=com.game.model.UserObj.ins; const P=U.getPlayerList()||[]; const main=P[0]||{};
  const pid=String(main.personId||'');
  const M=com.game.suit.model.SuitModel.ins; const si=(M.info&&M.info.suitInfos||{})[pid]||{};
  const B=com.game.bag.model.BagModel.ins, C=com.game.bag.model.BagCfgObj.ins;
  const counts={}; for(const it of (B.bagData||[])){ if(!it) continue; const id=it.itemModeId; if(id!=null) counts[id]=(counts[id]||0)+(it.num||0); }
  const out={openType:M.info&&M.info.openType, parts:{}, errors:[]};
  for(const part of [2,3,4,5,6,7,8,9]){
    out.parts[part]={};
    for(const plus of [false,true]){
      try{
        const arr=M.getUpConsume(main, si, part, plus);
        const list=(arr||[]).map(x=>{ let nm=null; try{ const c=C.getItemById(parseInt(x.itemId)); if(c) nm=c.chinaname; }catch(e){} return {itemId:x.itemId,itemNum:x.itemNum,owned:counts[x.itemId]||0,name:nm}; });
        out.parts[part][plus?'plus':'normal']=list;
      }catch(e){ out.errors.push(part+':'+plus+':'+e); }
    }
  }
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_TAGS = r"""() => { try {
  const L=window.Laya, st=L.stage, sx=(window.innerWidth||273)/(st.width||576), sy=(window.innerHeight||519)/(st.height||1096);
  const out=[]; const seen=new Set();
  const pt=n=>{try{const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(p.x*sx),Math.round(p.y*sy)];}catch(e){return null;}};
  const walk=(n,d)=>{if(!n||seen.has(n)||d>30)return;seen.add(n);
    let nm='';try{nm=n.name||'';}catch(e){}
    let path=[];let a=n;while(a&&a!==st&&path.length<8){let q='';try{q=a.name||a._uiFileName||'';}catch(e){};path.push(q);a=a.parent;}
    if(path.includes('tagLayer')&&nm&&n.visible!==false&&nm!=='tagLayer'&&nm!=='tagLayerBg'){out.push({nm:nm,c:pt(n)});}
    let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const x of ch)walk(x,d+1);
  };
  walk(st,0); return {tags:out};
} catch(e){ return {err:String(e)}; } }"""


# ────────────────────────── 辅助 ──────────────────────────

async def _panels(page):
    try:
        return await page.evaluate(cleanup.JS_PANELS) or []
    except Exception:
        return []


async def _wait_panel(page, name, timeout_s=10.0, log=None):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        ps = await _panels(page)
        if name in ps:
            return True, round(time.time() - t0, 2), ps
        await page.wait_for_timeout(300)
    return False, round(time.time() - t0, 2), await _panels(page)


async def _vis(page):
    try:
        return await page.evaluate(cleanup.JS_VIS) or {}
    except Exception as e:
        return {"err": str(e)}


async def _core(page):
    try:
        return await page.evaluate(JS_GROWTH_CORE) or {}
    except Exception as e:
        return {"err": str(e)}


def _write_json(out_dir, name, data):
    try:
        p = Path(out_dir) / name
        p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


async def _shot(page, out_dir, name):
    try:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(Path(out_dir) / name))
    except Exception:
        pass


async def _drag(page, x1, y1, x2, y2):
    await page.mouse.move(x1, y1)
    await page.mouse.down()
    for i in range(1, 13):
        await page.mouse.move(x1 + (x2 - x1) * i / 12, y1 + (y2 - y1) * i / 12)
        await page.wait_for_timeout(22)
    await page.mouse.up()
    await page.wait_for_timeout(450)


async def _dismiss_tip(page):
    """点击面板外空白区域关闭道具/天赋 tips（tips 无 _uiFileName）。"""
    try:
        ps = await _panels(page)
        if "X5_MainTop" in ps:
            return
        ignored = {"X5_KeepOnlineRewardEffectPanel", "X5_SmallChat", "X5_MainBottom", "X5_GameMenu",
                   "X5_TransJobTopPanel", "X5_FirstPayTopPanel"}
        popups = [p for p in ps if p not in ignored]
        if not popups:
            await page.mouse.click(20, 120)
            await page.wait_for_timeout(450)
    except Exception:
        pass


async def _close_all(page, log=None):
    await _dismiss_tip(page)
    try:
        await cleanup.close_all(page, log=log or (lambda *a: None), max_loops=10)
    except Exception:
        pass


def _sum_bag_items(core):
    return (core.get("bag") or {}).get("itemSum")


def _texts(vis):
    out = []
    for t in (vis or {}).get("texts") or []:
        s = t.get("t")
        if s and s not in out:
            out.append(s)
    return out


# ────────────────────────── 1) 装备一键穿戴 ──────────────────────────

async def equip_onekey_wear_once(page, ts, out_dir, log=print, dry_run=False):
    """装备 → 角色(X5_RoleEquip) → 一键穿戴一次；前后对比战力/属性，确认无消耗。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": "equip_onekey_wear", "ok": False, "status": "init", "reason": ""}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    result["before"] = {"fightPower": before.get("fightPower"), "attr": before.get("attr"),
                        "resources": before.get("resources"), "bag": before.get("bag"),
                        "equipSig": before.get("equipSig")}
    ps = await _panels(page)
    if "X5_RoleEquip" not in ps:
        await page.mouse.click(156, 499)
        ok, dt, ps = await _wait_panel(page, "X5_HonourSoulPanel", 10.0, log)
        log(f"[equip] role panel ok={ok} dt={dt}s panels={ps}")
        if not ok and "X5_RoleEquip" not in ps:
            result.update(status="no_entry", reason="未打开角色面板（主界面 equipment 按钮）")
            return result
        await page.wait_for_timeout(1200)
        # 装备页签被返回键部分遮挡，点其可见右缘 (76,450/452)
        opened = False
        for xy in ((76, 450), (77, 462), (76, 455)):
            await page.mouse.click(xy[0], xy[1])
            ok2, dt2, ps2 = await _wait_panel(page, "X5_RoleEquip", 5.0, log)
            log(f"[equip] click {xy} -> RoleEquip ok={ok2} panels={ps2}")
            if ok2:
                opened = True
                break
        if not opened:
            result.update(status="no_panel", reason="未打开 X5_RoleEquip（装备页签点击未命中）")
            await _close_all(page, log)
            return result
        await page.wait_for_timeout(900)
    vis_b = await _vis(page)
    _write_json(out_dir, "before_vis.json", vis_b)
    await _shot(page, out_dir, "before.png")
    texts = _texts(vis_b)
    if any(is_blocked_text(x) for x in texts if x not in ("商城中有新的道具出售",)):
        # 面板出现禁词仅记录，不阻断一键穿戴（不含消费）；保守起见仍检查
        result["blocked_words_in_ui"] = [x for x in texts if is_blocked_text(x)]
    xy = await cleanup._click_text(page, "一键穿戴", panel="X5_RoleEquip", log=log)
    if not xy:
        xy = [188, 410]
        log("[equip] 一键穿戴 文本未命中，使用实测坐标 [188,410]")
    result["click"] = xy
    if dry_run:
        result.update(ok=True, status="dry_run", reason="已定位一键穿戴按钮（未点击）")
        await _close_all(page, log)
        return result
    log(f"[equip] click 一键穿戴 once @{xy}")
    await page.mouse.click(xy[0], xy[1])
    await page.wait_for_timeout(2800)
    vis_a = await _vis(page)
    _write_json(out_dir, "after_vis.json", vis_a)
    await _shot(page, out_dir, "after.png")
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    result["after"] = {"fightPower": after.get("fightPower"), "attr": after.get("attr"),
                       "resources": after.get("resources"), "bag": after.get("bag"),
                       "equipSig": after.get("equipSig")}
    rb = before.get("resources") or {}
    ra = after.get("resources") or {}
    res_delta = {k: (ra.get(k) - rb.get(k)) if isinstance(rb.get(k), (int, float)) and isinstance(ra.get(k), (int, float)) else None
                 for k in ("diamond", "gold", "coin", "level")}
    bag_cost = (_sum_bag_items(before) or 0) - (_sum_bag_items(after) or 0)
    fp_changed = before.get("fightPower") != after.get("fightPower")
    attr_changed = before.get("attr") != after.get("attr")
    eq_changed = before.get("equipSig") != after.get("equipSig")
    result["deltas"] = {"resources": res_delta, "bag_item_sum_delta": -bag_cost,
                        "fightPower": (after.get("fightPower") or 0) - (before.get("fightPower") or 0)}
    result["changed"] = {"fightPower": fp_changed, "attr": attr_changed, "equip": eq_changed}
    resource_touched = any(v for v in res_delta.values() if v)
    if resource_touched:
        result.update(status="safety_violation", reason=f"检测到资源变化: {res_delta}")
    elif fp_changed or attr_changed or eq_changed:
        result.update(ok=True, status="executed",
                      reason="一键穿戴执行 1 次，战力/属性/装备发生变化，资源与背包总数无消耗")
    else:
        result.update(ok=True, status="unchanged",
                      reason="一键穿戴已执行 1 次，当前无可替换的更优装备（战力/属性/装备未变），资源与背包无消耗")
    await _close_all(page, log)
    return result


# ────────────────────────── 2) 套装升级 / 强化套装 ──────────────────────────

async def _open_suit_panel(page, log=print):
    ps = await _panels(page)
    if "X5_SuitPanel" in ps:
        return True, ps
    # 更多 → 必备养成 → 装备强化/锻造(27,292) → 底部 suit_turn 页签
    await page.mouse.click(197, 500)
    await page.wait_for_timeout(1000)
    await page.mouse.click(66, 460)
    await page.wait_for_timeout(700)
    await page.mouse.click(27, 292)
    ok, dt, ps = await _wait_panel(page, "X5_EquipmentStrengthenPanel", 10.0, log)
    log(f"[suit] EquipmentStrengthenPanel ok={ok} dt={dt}s")
    if not ok:
        return False, ps
    await page.wait_for_timeout(800)
    for xy in ((232, 462), (226, 462), (238, 462)):
        await page.mouse.click(xy[0], xy[1])
        ok2, dt2, ps2 = await _wait_panel(page, "X5_SuitPanel", 6.0, log)
        log(f"[suit] suit_turn click {xy} -> SuitPanel ok={ok2} panels={ps2}")
        if ok2:
            await page.wait_for_timeout(900)
            return True, ps2
    return False, await _panels(page)


async def suit_action_once(page, ts, out_dir, log=print, plus=False, dry_run=False):
    """套装升级(plus=False)/强化套装(plus=True)：读消耗，仅材料时执行升阶 1 次。"""
    step = "suit_enhance" if plus else "suit_upgrade"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "plus": bool(plus), "ok": False, "status": "init", "reason": ""}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    cost_all = await page.evaluate(JS_SUIT_COST)
    _write_json(out_dir, "suit_cost.json", cost_all)
    result["cost_config"] = cost_all
    # 检查所有部位该模式消耗安全（材料/金币）
    cfg_items = []
    for part, v in (cost_all.get("parts") or {}).items():
        key = "plus" if plus else "normal"
        for it in (v.get(key) or []):
            cfg_items.append(dict(it, part=part))
    cost_check_cfg = check_growth_cost(cfg_items)
    result["cost_check_config"] = cost_check_cfg
    ok_open, ps = await _open_suit_panel(page, log)
    if not ok_open:
        result.update(status="no_entry", reason="未打开 X5_SuitPanel")
        return result
    # 切到对应页签：9=套装(80,403)，8=强化套装(195,403)
    tab_xy = (195, 403) if plus else (80, 403)
    await page.mouse.click(tab_xy[0], tab_xy[1])
    await page.wait_for_timeout(1300)
    await _shot(page, out_dir, "panel.png")
    # 点击左侧首个套装位打开 X5_SuitPartTipPanel
    tip_ok = False
    for slot_xy in ((52, 182), (51, 230), (53, 278)):
        await page.mouse.click(slot_xy[0], slot_xy[1])
        ok_tip, dt_tip, ps_tip = await _wait_panel(page, "X5_SuitPartTipPanel", 5.0, log)
        log(f"[suit:{step}] slot {slot_xy} -> PartTip ok={ok_tip} dy={dt_tip}s")
        if ok_tip:
            tip_ok = True
            break
    if not tip_ok:
        result.update(status="no_tip", reason="点击套装位未打开 X5_SuitPartTipPanel")
        await _close_all(page, log)
        return result
    await page.wait_for_timeout(1000)
    vis_b = await _vis(page)
    _write_json(out_dir, "tip_before_vis.json", vis_b)
    await _shot(page, out_dir, "tip_before.png")
    tip_texts = _texts(vis_b)
    result["tip_texts"] = tip_texts
    # 校验消耗显示（owned/need 对）与禁词
    pairs = re.findall(r"(\d+)\s*/\s*(\d+)", " ".join(tip_texts))
    insufficient = [p for p in pairs if p[0].isdigit() and p[1].isdigit() and int(p[0]) < int(p[1])]
    blocked_ui = [t for t in tip_texts if is_blocked_text(t)]
    if "升阶需要" not in _norm("".join(tip_texts)):
        result.update(status="precheck_failed", reason="tips 未出现【升阶需要】文案", blocked_ui=blocked_ui)
        await _close_all(page, log)
        return result
    if blocked_ui:
        result.update(status="blocked", reason=f"tips 含禁词: {blocked_ui}", blocked_ui=blocked_ui)
        await _close_all(page, log)
        return result
    if not cost_check_cfg.get("ok"):
        result.update(status="blocked", reason=f"消耗校验未通过: {cost_check_cfg.get('reason')}",
                      detail=cost_check_cfg.get("detail"))
        await _close_all(page, log)
        return result
    if insufficient:
        result.update(status="insufficient", reason=f"材料不足: {insufficient}", pairs=pairs)
        await _close_all(page, log)
        return result
    xy = await cleanup._click_text(page, "升 阶", log=log)
    if not xy:
        result.update(status="no_button", reason="未定位「升 阶」按钮（拒绝盲点）")
        await _close_all(page, log)
        return result
    result["click"] = xy
    result["before"] = {"suit": before.get("suit"), "suitPower": before.get("suitPower"),
                        "fightPower": before.get("fightPower"), "attr": before.get("attr"),
                        "bag_item_sum": _sum_bag_items(before), "resources": before.get("resources")}
    if dry_run:
        result.update(ok=True, status="dry_run", reason="前置校验通过（未点击升阶）")
        await _close_all(page, log)
        return result
    log(f"[suit:{step}] click 升阶 once @{xy} (plus={plus})")
    await page.mouse.click(xy[0], xy[1])
    await page.wait_for_timeout(1700)
    # 若弹出确认面板（X5_SuitOpenPanel 等），读取文案并仅点一次确认按钮
    ps_mid = await _panels(page)
    extra = [p for p in ps_mid if p not in ("X5_SuitPanel", "X5_SuitPartTipPanel", "X5_KeepOnlineRewardEffectPanel")]
    result["confirm_panels"] = extra
    if extra:
        vis_mid = await _vis(page)
        _write_json(out_dir, "confirm_vis.json", vis_mid)
        await _shot(page, out_dir, "confirm.png")
        mid_texts = _texts(vis_mid)
        result["confirm_texts"] = mid_texts
        if any(is_blocked_text(t) for t in mid_texts):
            result.update(status="blocked", reason="确认面板含禁词，拒绝继续点击")
            await _close_all(page, log)
            return result
        cxy = None
        for label in ("升 阶", "确 定", "提 升", "升 级"):
            cxy = await cleanup._click_text(page, label, log=log)
            if cxy:
                break
        if not cxy:
            result.update(status="no_confirm_button", reason=f"出现确认面板 {extra} 但未定位确认按钮（拒绝盲点）")
            await _close_all(page, log)
            return result
        result["confirm_click"] = cxy
        log(f"[suit:{step}] confirm click @{cxy}")
        await page.mouse.click(cxy[0], cxy[1])
        await page.wait_for_timeout(2500)
    else:
        await page.wait_for_timeout(1200)
    await _shot(page, out_dir, "after.png")
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    vis_a = await _vis(page)
    _write_json(out_dir, "after_vis.json", vis_a)
    result["after"] = {"suit": after.get("suit"), "suitPower": after.get("suitPower"),
                       "fightPower": after.get("fightPower"), "attr": after.get("attr"),
                       "bag_item_sum": _sum_bag_items(after), "resources": after.get("resources")}
    rb = before.get("resources") or {}
    ra = after.get("resources") or {}
    res_delta = {k: (ra.get(k) - rb.get(k)) if isinstance(rb.get(k), (int, float)) and isinstance(ra.get(k), (int, float)) else None
                 for k in ("diamond", "gold", "coin", "level")}
    # 材料消耗（按 itemId 差）
    bc0 = before.get("bagCounts") or {}
    bc1 = after.get("bagCounts") or {}
    consumed = []
    for iid, v0 in bc0.items():
        v1 = bc1.get(iid, 0)
        if isinstance(v0, (int, float)) and isinstance(v1, (int, float)) and v1 < v0:
            consumed.append({"itemId": int(iid), "name": (before.get("bagNames") or {}).get(iid),
                             "before": v0, "after": v1, "delta": v1 - v0})
    suited_delta = {}
    for part, v0 in (before.get("suit") or {}).items():
        v1 = (after.get("suit") or {}).get(part) or {}
        key = "suitLevel2" if plus else "suitLevel"
        if (v0 or {}).get(key) != v1.get(key):
            suited_delta[part] = {key: [v0.get(key), v1.get(key)],
                                  "other": {"suitLevel": [v0.get("suitLevel"), v1.get("suitLevel")],
                                            "suitLevel2": [v0.get("suitLevel2"), v1.get("suitLevel2")]}}
    sp0 = before.get("suitPower") or {}
    sp1 = after.get("suitPower") or {}
    power_changed = sp0 != sp1
    result["deltas"] = {"resources": res_delta, "consumed_items": consumed,
                        "suit_levels": suited_delta, "suitPower_changed": power_changed,
                        "fightPower": (after.get("fightPower") or 0) - (before.get("fightPower") or 0)}
    resource_touched = any(v for v in res_delta.values() if v)
    if resource_touched:
        result.update(status="safety_violation", reason=f"检测到资源变化: {res_delta}")
    elif suited_delta and consumed and not resource_touched:
        result.update(ok=True, status="executed",
                      reason=f"升阶 1 次成功；消耗 {[(c.get('name'), c.get('delta')) for c in consumed]}，钻石/金币未变")
    else:
        result.update(status="unverified", reason=f"套装等级或材料消耗未达预期: levels={suited_delta} consumed={consumed}")
    await _close_all(page, log)
    return result


# ────────────────────────── 3) 魂导器强化 ──────────────────────────

async def artifact_enhance_once(page, ts, out_dir, log=print, dry_run=False):
    """魂导器强化：读取 ArtifactModel 状态与消耗；无魂导器数据时只记录不点击。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": "artifact_enhance", "ok": False, "status": "init", "reason": ""}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    art = before.get("artifact") or {}
    result["before"] = {"artifact": art, "resources": before.get("resources"),
                        "fightPower": before.get("fightPower")}
    if not art.get("data") and not art.get("bagLen"):
        result.update(ok=True, status="absent",
                      reason="ArtifactModel.artifactData=null 且 bagData 为空：无魂导器/无强化数据，无法读取消耗，未执行点击")
        await _shot(page, out_dir, "no_artifact.png")
        return result
    # 有魂导器数据但 UI 流程未校准：只读记录，不盲点
    result.update(ok=True, status="gated_ui_uncalibrated",
                  reason="存在魂导器数据，但强化按钮/消耗字段未实机校准；按安全边界不点击")
    return result


# ────────────────────────── 4) 魂环亲和 ──────────────────────────

async def affinity_up_once(page, ts, out_dir, log=print, dry_run=False):
    """魂环亲和：武魂 → 拖动页签栏 → 魂环亲和；读点数/消耗；已满级记录不点击。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": "affinity_up", "ok": False, "status": "init", "reason": ""}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    result["before"] = {"affinity": before.get("affinity"), "resources": before.get("resources")}
    st = evaluate_affinity_state(before.get("affinity"))
    result["affinity_state"] = st
    ps = await _panels(page)
    if "X5_HunHuanAffinityPanel" not in ps:
        if "X5_WuHunPanel" not in ps:
            await page.mouse.click(75, 499)
            ok, dt, ps = await _wait_panel(page, "X5_WuHunPanel", 10.0, log)
            log(f"[affinity] WuHunPanel ok={ok} dt={dt}s")
            if not ok:
                result.update(status="no_entry", reason="未打开 X5_WuHunPanel")
                return result
            await page.wait_for_timeout(900)
        # 向左拖动页签栏，露出 hunhuan_affinity
        await _drag(page, 240, 464, 80, 464)
        await _drag(page, 240, 464, 80, 464)
        tags = await page.evaluate(JS_TAGS)
        tag_list = (tags or {}).get("tags") or []
        log(f"[affinity] tags={[(t.get('nm'), t.get('c')) for t in tag_list]}")
        hit = [t for t in tag_list if t.get("nm") == "hunhuan_affinity"]
        if not hit:
            result.update(status="no_tab", reason="未找到 hunhuan_affinity 页签")
            await _close_all(page, log)
            return result
        await page.mouse.click(hit[0]["c"][0], hit[0]["c"][1])
        ok2, dt2, ps2 = await _wait_panel(page, "X5_HunHuanAffinityPanel", 10.0, log)
        log(f"[affinity] HunHuanAffinityPanel ok={ok2} dt={dt2}s")
        if not ok2:
            result.update(status="no_panel", reason="未打开 X5_HunHuanAffinityPanel")
            await _close_all(page, log)
            return result
        await page.wait_for_timeout(900)
    vis = await _vis(page)
    _write_json(out_dir, "panel_vis.json", vis)
    await _shot(page, out_dir, "panel.png")
    texts = _texts(vis)
    result["ui_texts"] = texts
    if any(is_blocked_text(t) for t in texts):
        # 面板含「自动选择最低级孔位」等说明，仅当含消费禁词才阻断
        bad = [t for t in texts if is_blocked_text(t)]
        result["blocked_ui_texts"] = bad
    if st.get("maxed"):
        result.update(ok=True, status="already_max",
                      reason="魂环亲和度已满（全部孔位 Lv.50/MAX），无可用提升点数/材料需求，未点击")
    else:
        result.update(ok=True, status="skipped_unverified",
                      reason=f"存在未满孔位 {st.get('levels')}；亲和提升按钮/消耗未实机校准，按安全边界不点击")
    await _close_all(page, log)
    return result


# ────────────────────────── 5) 天赋学习 ──────────────────────────

async def talent_learn_once(page, ts, out_dir, log=print, dry_run=False):
    """更多 → 天赋 → 选有免费天赋点的角色 → 选可升级天赋 → tips「升级」一次。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": "talent_learn", "ok": False, "status": "init", "reason": ""}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    cand = await page.evaluate(JS_GENIUS_CANDIDATES)
    _write_json(out_dir, "candidates.json", cand)
    roles = (cand or {}).get("roles") or []
    chosen = None
    for r in roles:
        if (r.get("point") or 0) <= 0:
            continue
        c = pick_talent_candidate(r.get("configs"))
        if c:
            chosen = {"role": r, "candidate": c}
            break
    result["before_players"] = [{"name": p.get("name"), "geniusPoint": p.get("geniusPoint"),
                                 "type2Point": p.get("type2Point"), "idsLen": p.get("idsLen")}
                                for p in before.get("players") or []]
    if not chosen:
        result.update(ok=True, status="no_free_points",
                      reason="所有角色天赋点均为 0 或无可升级天赋，未执行")
        return result
    role = chosen["role"]
    t = chosen["candidate"]
    result["chosen"] = {"role_idx": role.get("idx"), "pid": role.get("pid"), "role_name": role.get("name"),
                        "geniusPoint": role.get("point"), "talent": t}
    # 打开天赋面板（更多→必备养成→天赋(81,334)）
    ps = await _panels(page)
    if "X5_GeniusSkillPanel" not in ps:
        await page.mouse.click(197, 500)
        await page.wait_for_timeout(1000)
        await page.mouse.click(66, 460)
        await page.wait_for_timeout(700)
        await page.mouse.click(81, 334)
        ok, dt, ps = await _wait_panel(page, "X5_GeniusSkillPanel", 10.0, log)
        log(f"[talent] GeniusSkillPanel ok={ok} dt={dt}s")
        if not ok:
            result.update(status="no_entry", reason="未打开 X5_GeniusSkillPanel")
            return result
        await page.wait_for_timeout(1000)
    # 切换角色（顶部队列 item0..4：x=40+49*idx, y=72）
    idx = int(role.get("idx") or 0)
    if idx != 0:
        rx = 40 + 49 * idx
        await page.mouse.click(rx, 72)
        await page.wait_for_timeout(1300)
        v0 = await _vis(page)
        log(f"[talent] switched role idx={idx} texts={_texts(v0)[:15]}")
    # 切换到天赋系页签：cls 1→28(62,390)，2→26(139,390)，3→27(217,390)
    cls = int(t.get("cls") or 1)
    tab_x = {1: 62, 2: 139, 3: 217}.get(cls, 62)
    await page.mouse.click(tab_x, 390)
    await page.wait_for_timeout(1300)
    vis_tab = await _vis(page)
    _write_json(out_dir, "tab_vis.json", vis_tab)
    name = t.get("name")
    if not name:
        result.update(status="no_candidate", reason="候选天赋缺少名称")
        await _close_all(page, log)
        return result
    xy = await cleanup._click_text(page, name, panel="X5_GeniusSkillPanel", log=log)
    if not xy:
        result.update(status="no_talent_item", reason=f"页签内未定位天赋 {name}")
        await _close_all(page, log)
        return result
    await page.mouse.click(xy[0], xy[1])
    await page.wait_for_timeout(1400)
    vis_tip = await _vis(page)
    _write_json(out_dir, "tip_before_vis.json", vis_tip)
    await _shot(page, out_dir, "tip_before.png")
    tip_texts = _texts(vis_tip)
    result["tip_texts"] = tip_texts
    blocked_ui = [x for x in tip_texts if is_blocked_text(x) and x not in ("一键满级",)]
    if blocked_ui:
        result.update(status="blocked", reason=f"tips 含禁词: {blocked_ui}")
        await _close_all(page, log)
        return result
    # 等级校验：进度 x/y 与品质上限
    joined = "".join(tip_texts)
    m_lv = re.search(r"等级：?(\d+)\s*/\s*(\d+)", joined)
    m_cap = re.search(r"上限等级为\s*(\d+)", joined)
    lv_now = int(m_lv.group(1)) if m_lv else None
    lv_max = int(m_lv.group(2)) if m_lv else None
    cap = int(m_cap.group(1)) if m_cap else None
    result["level_check"] = {"now": lv_now, "max": lv_max, "cap": cap}
    if lv_now is not None and lv_max is not None and lv_now >= lv_max:
        result.update(status="already_max", reason="天赋已满级，未点击")
        await _close_all(page, log)
        return result
    if lv_now is not None and cap is not None and lv_now >= cap:
        result.update(status="cap_reached",
                      reason=f"当前品质上限等级={cap}，天赋 {lv_now}/{lv_max} 已达上限，拒绝点击（需提升装备品质）")
        await _close_all(page, log)
        return result
    uxy = await cleanup._click_text(page, "升级", log=log)
    if not uxy:
        result.update(status="no_button", reason="未定位「升级」按钮（拒绝盲点）")
        await _close_all(page, log)
        return result
    result["click"] = uxy
    result["before"] = {"pid": role.get("pid"), "geniusPoint": role.get("point"),
                        "type2Point": role.get("type2Point"), "ids": (role.get("ids") or [])[:6]}
    if dry_run:
        result.update(ok=True, status="dry_run", reason="前置校验通过（未点击升级）")
        await _close_all(page, log)
        return result
    log(f"[talent] click 升级 once @{uxy} role={role.get('name')} talent={name} lv={lv_now}/{lv_max}")
    await page.mouse.click(uxy[0], uxy[1])
    await page.wait_for_timeout(2200)
    vis_after = await _vis(page)
    _write_json(out_dir, "tip_after_vis.json", vis_after)
    await _shot(page, out_dir, "tip_after.png")
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    pa = None
    for p in after.get("players") or []:
        if str(p.get("pid")) == str(role.get("pid")):
            pa = p
            break
    result["after"] = {"player": pa, "tip_texts": _texts(vis_after)}
    if not pa:
        result.update(status="read_error", reason="升级后未读到角色天赋数据")
        await _close_all(page, log)
        return result
    point_delta = (pa.get("geniusPoint") or 0) - (role.get("point") or 0)
    t2_b = (role.get("type2Point") or {}).get(str(cls), 0)
    t2_a = (pa.get("type2Point") or {}).get(str(cls), 0)
    t2_delta = (t2_a or 0) - (t2_b or 0)
    ids_changed = (pa.get("ids") or []) != (role.get("ids") or [])
    result["deltas"] = {"geniusPoint": point_delta, "type2Point": t2_delta, "ids_changed": ids_changed}
    if point_delta == -1 and t2_delta == 1 and ids_changed:
        result.update(ok=True, status="executed",
                      reason=f"天赋「{name}」升级 1 次成功：天赋点 -1，魂环系投入 +1，等级 {lv_now}→{(lv_now + 1) if lv_now is not None else '?'}")
    else:
        result.update(status="unverified", reason=f"天赋点/投入/列表变化未达预期: {result['deltas']}")
    await _close_all(page, log)
    return result


# ────────────────────────── 离线自检 ──────────────────────────

def self_test():
    details = []
    ok = True
    # 1) 消耗校验：材料通过
    r = check_growth_cost([{"itemId": 120031, "itemNum": 7, "name": "套装石·饰", "owned": 199}])
    if r["ok"]:
        details.append("PASS check_growth_cost 接受材料消耗（套装石）")
    else:
        ok = False; details.append(f"FAIL check_growth_cost 拒绝了材料消耗: {r['reason']}")
    # 2) 消耗校验：钻石/付费拒绝
    r2 = check_growth_cost([{"itemId": 2, "itemNum": 10, "name": "钻石", "owned": 100}])
    if not r2["ok"] and "钻石" in r2["reason"]:
        details.append("PASS check_growth_cost 拒绝钻石消耗")
    else:
        ok = False; details.append(f"FAIL check_growth_cost 未拒绝钻石: {r2}")
    r3 = check_growth_cost([{"itemId": 9, "itemNum": 1, "name": "付费礼包", "owned": 5}])
    if not r3["ok"]:
        details.append("PASS check_growth_cost 拒绝付费项")
    else:
        ok = False; details.append("FAIL check_growth_cost 未拒绝付费项")
    # 3) 消耗不足
    r4 = check_growth_cost([{"itemId": 120033, "itemNum": 20, "name": "强化套装石·饰", "owned": 5}])
    if not r4["ok"] and r4["missing"]:
        details.append("PASS check_growth_cost 识别材料不足")
    else:
        ok = False; details.append(f"FAIL check_growth_cost 未识别材料不足: {r4}")
    # 4) 亲和 max 判定
    a = evaluate_affinity_state({"1": {"level": 50}, "2": {"level": 50}})
    if a["maxed"]:
        details.append("PASS evaluate_affinity_state 判定全 Lv.50 已满")
    else:
        ok = False; details.append(f"FAIL evaluate_affinity_state 未判定已满: {a}")
    a2 = evaluate_affinity_state({"1": {"level": 50}, "2": {"level": 40}})
    if not a2["maxed"]:
        details.append("PASS evaluate_affinity_state 识别未满孔位")
    else:
        ok = False; details.append("FAIL evaluate_affinity_state 误判未满为已满")
    # 5) 天赋候选
    c = pick_talent_candidate([
        {"qId": 1, "qName": "已满", "qLevel": 5, "qMaxLevel": 5, "qClass": 1, "qualityLv": 0},
        {"qId": 2, "qName": "有品质上限", "qLevel": 4, "qMaxLevel": 10, "qClass": 1, "qualityLv": 3},
        {"qId": 3, "qName": "可学", "qLevel": 3, "qMaxLevel": 10, "qClass": 2, "qualityLv": 0},
    ])
    if c and c["name"] == "可学":
        details.append("PASS pick_talent_candidate 优先无品质上限的可升级天赋")
    else:
        ok = False; details.append(f"FAIL pick_talent_candidate 选择错误: {c}")
    # 6) 禁词守卫
    if is_blocked_text("一键满级") and is_blocked_text("钻石升级") and not is_blocked_text("升 阶"):
        details.append("PASS is_blocked_text 守卫一键满级/钻石/放行升阶")
    else:
        ok = False; details.append("FAIL is_blocked_text 守卫异常")
    return ok, details
