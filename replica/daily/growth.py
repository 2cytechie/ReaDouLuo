"""装备与养成链：带前置校验的受控单步。

覆盖：
  - 装备一键穿戴（X5_RoleEquip「一键穿戴」，仅换装、不消耗）
  - 套装升级 / 强化套装（X5_SuitPanel → X5_SuitPartTipPanel「升阶」，仅材料）
  - 魂导器强化（ArtifactModel；无魂导器数据时只记录不点击）
  - 魂环亲和（X5_HunHuanAffinityPanel；已满级只记录，不点击）
  - 天赋学习（X5_GeniusSkillPanel → 天赋 tips「升级」，消耗免费天赋点）
  - 角色升级（经验丹优先/经验池入口；读等级与材料，满级或入口被神祇突破接管时只记录）
  - 装备强化（X5_EquipmentStrengthenPanel「强化」；按单次上限 20 次且材料消耗不超过初始一半即停）
  - 斗罗之路普通/困难（X5_SoulRoadPanel 只读：章节/关卡/条件/按钮，不点关卡、不发起战斗）

安全边界（docs/13）：
  - 只读 Laya 运行时树/模型定位面板与数据；点击前校验面板、文本、坐标与消耗；
  - 一键穿戴/升阶/天赋升级每步只执行一次；装备强化按 hard cap 循环逐次核对，绝不清空材料；
  - 任何含钻石/付费/购买/复活/拍卖/商城/支付/拆解/一键满级的项拒绝执行；
  - 套装升阶必须读到消耗且全部为材料（套装石/强化套装石），钻石/金币不变；
  - 装备强化只允许非钻石材料（钨钢等），每次点击前后核对等级/材料/属性，资源变化即中止；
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


def classify_role_exp_items(exp_items):
    """区分角色经验丹与 VIP经验丹/经验药水：VIP经验丹仅加 VIP 经验，不算角色升级材料。"""
    role_pills, vip_pills, buffs = [], [], []
    for it in exp_items or []:
        name = str(it.get("name") or "")
        if "经验丹" in name:
            if "VIP" in name.upper():
                vip_pills.append(it)
            else:
                role_pills.append(it)
        else:
            buffs.append(it)
    return {"role_pills": role_pills, "vip_pills": vip_pills, "buffs": buffs}


def should_continue_enhance(initial_owned, consumed, next_cost, clicks, max_steps=20):
    """装备强化预算控制：最多 max_steps 次；单材料累计消耗不超过初始拥有量的一半。

    返回 (continue, reason)。half_material_reached 表示再点一次就会用掉超过一半。
    """
    if clicks >= max_steps:
        return False, "max_steps_reached"
    if not isinstance(next_cost, (int, float)) or next_cost <= 0:
        return False, "invalid_cost"
    if not isinstance(initial_owned, (int, float)) or initial_owned <= 0:
        return False, "missing_owned"
    if initial_owned - consumed < next_cost:
        return False, "insufficient"
    if (consumed + next_cost) * 2 > initial_owned:
        return False, "half_material_reached"
    return True, "ok"


def pick_soul_road_first_stage(stages, chapter=45, mode="normal"):
    """从斗罗之路章节关卡中挑第一关：按 checkpoint/id 升序，校验章节与难度。"""
    diff = 2 if mode == "hard" else 1
    cand = []
    for s in stages or []:
        try:
            if int(s.get("chapter") or 0) != int(chapter):
                continue
            if int(s.get("difficulty") or 0) != diff:
                continue
            cand.append(s)
        except Exception:
            continue
    cand.sort(key=lambda x: (int(x.get("checkpoint") or 0), int(x.get("id") or 0)))
    return cand[0] if cand else None


def summarize_soul_road_result(texts, report=None):
    """汇总斗罗之路结算文案与战报（只做判断，不触发任何操作）。"""
    xs = [str(x or "") for x in (texts or [])]
    joined = "".join(xs)
    title = None
    for i, x in enumerate(xs):
        if "恭喜你通关" in x:
            m = re.search(r"恭喜你通关\s*[—\-－]+\s*(.+)", x)
            cand = m.group(1).strip().strip("—-－ ").strip() if m else ""
            if cand and not any(k in cand for k in ("重复通关", "确认", "伤害统计")):
                title = cand
            elif i + 1 < len(xs):
                nxt = xs[i + 1].strip()
                if nxt and nxt.strip("—-－ ") and not any(k in nxt for k in ("重复通关", "确认", "伤害统计", "奖励")):
                    title = nxt
            if title:
                break
    if not title:
        joined_clean = joined.replace("重复通关无奖励", "").replace("伤害统计", "")
        m = re.search(r"恭喜你通关\s*[—\-－]+\s*([^\s，,。！!确伤—-]+)", joined_clean)
        if m and m.group(1).strip("—-－ "):
            title = m.group(1).strip("—-－ ")
    reported_win = None
    if isinstance(report, dict) and report.get("result") is not None:
        reported_win = (report.get("result") == 1)
    won = ("恭喜你通关" in joined) or ("战斗胜利" in joined) or bool(reported_win)
    confirm_text = next((x for x in xs if "确认" in x.replace(" ", "")), None)
    return {
        "won": bool(won),
        "reported_win": reported_win,
        "result_panel_text": ("恭喜你通关" in joined) or ("战斗胜利" in joined),
        "repeated_no_reward": ("重复通关无奖励" in joined),
        "has_damage_stats": ("伤害统计" in joined),
        "confirm_text": confirm_text,
        "title": title,
        "texts": [x for x in xs if any(k in x for k in ("通关", "胜利", "奖励", "伤害统计", "确认", title or "__none__"))][:20],
    }


def evaluate_world_boss_gate(tired, total, alive_count=1, buy_cost=70):
    """世界首领（NeutralBoss）免费挑战门禁。

    模型：totalTiredTimes=配置10563+buyTime；tiredValue() 为已消耗疲劳值；
    疲劳值已满(total - tired <= 0)时虽可前往但无法造成伤害/获得归属，且购买1点属购买/付费边界。
    """
    try:
        tired = int(tired)
        total = int(total)
        alive = int(alive_count or 0)
    except Exception:
        return {"free": False, "status": "state_error", "remaining": None,
                "reason": "世界首领疲劳/首领状态不可读"}
    remaining = max(0, total - tired)
    base = {"tired": tired, "total": total, "remaining": remaining,
            "buy_cost": buy_cost, "buy_blocked": True}
    if alive <= 0:
        return dict(base, free=False, status="no_alive_boss",
                    reason="世界首领当前无存活BOSS（全部已击杀），不点击进入")
    if remaining <= 0:
        return dict(base, free=False, status="fatigue_full",
                    reason=(f"疲劳值已满 {tired}/{total}（免费次数已耗尽，进入无法造成伤害/无归属）；"
                            f"购买1点需消耗 {buy_cost}，属购买/付费边界，拒绝执行"))
    return dict(base, free=True, status="ok",
                reason=f"疲劳值 {tired}/{total}，剩余免费挑战 {remaining} 次；无钻石/道具消耗")


def pick_alive_world_boss(boss_vos):
    """从 NeutralModel._vos 中挑存活 BOSS（优先 mapId 最小），无存活返回 None。"""
    alive = []
    for b in boss_vos or []:
        try:
            if b.get("isDead"):
                continue
            hp = b.get("curHp")
            if hp is not None and float(hp) <= 0:
                continue
            alive.append({"mapId": b.get("mapId"), "curHp": b.get("curHp"),
                          "maxHp": b.get("maxHp"), "battlingNum": b.get("battlingNum", 0)})
        except Exception:
            continue
    alive.sort(key=lambda x: (int(x.get("mapId") or 10 ** 9)))
    return alive[0] if alive else None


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

JS_ROLEUP_STATE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const U=com.game.model.UserObj.ins; const P=U.getPlayerList()||[];
  const out={players:[]};
  try{ out.cfg81200=ConfigValueHelper.getInteger(81200); }catch(e){}
  try{ out.popLevel=parseInt(ConfigCfgObj.ins.getContenById(81203)); }catch(e){}
  try{ out.maxLevelId=PlayerCfgObj.ins.getMaxLevelId(); }catch(e){}
  try{ const M=com.game.expPool.model.ExpPoolModel.ins; const ed=M._expData||{};
    out.expPool={curExp:num(ed.curExp), expLimit:num(M._expLimit), hookTotalExp:num(M._hookTotalExp),
      isFullExp:!!M._isFullExp, checkExpIsMeet:M.checkExpIsMeet?M.checkExpIsMeet():null,
      checkCanLevelStep:M.checkCanLevelStep?M.checkCanLevelStep():null};
  }catch(e){ out.expErr=String(e); }
  for(let i=0;i<P.length;i++){ const p=P[i];
    let need=null, hasExp=null, canUp=null, isMax=null, exp=null;
    try{ exp=num(p.exp); }catch(e){}
    try{ need=PlayerCfgObj.ins.getExpById(p.job,p.level,p.rebirthLv); }catch(e){}
    try{ hasExp=com.game.expPool.model.ExpPoolModel.ins.isHasExp(p.personId); }catch(e){}
    try{ canUp=p.canLevelUpExceptSoul(); }catch(e){}
    try{ isMax=p.isMaxLevel(); }catch(e){}
    out.players.push({idx:i, pid:String(p.personId||''), name:p._playerName||p.name||null,
      level:num(p._level||p.level), exp:exp, needExp:need, isHasExp:hasExp,
      canLevelUp:canUp, isMaxLevel:isMax, levelShow:p.levelShow});
  }
  try{ const B=com.game.bag.model.BagModel.ins, C=com.game.bag.model.BagCfgObj.ins; const counts={};
    for(const it of (B.bagData||[])){ if(!it) continue; const id=it.itemModeId; if(id!=null) counts[id]=(counts[id]||0)+(it.num||0); }
    const expItems=[];
    for(const id of Object.keys(counts)){ let nm=null; try{ const c=C.getItemById(parseInt(id)); nm=c&&c.chinaname; }catch(e){}
      if(nm && nm.indexOf('经验')>=0) expItems.push({id:parseInt(id), name:nm, num:counts[id]}); }
    out.expItems=expItems;
  }catch(e){ out.bagErr=String(e); }
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_EXP_POOL_UI = r"""() => { try {
  const L=window.Laya, st=L.stage, sx=(window.innerWidth||273)/(st.width||576), sy=(window.innerHeight||519)/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const pt=n=>{try{const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(p.x*sx),Math.round(p.y*sy)];}catch(e){return null;}};
  const btns=[]; const seen=new Set();
  const walk=(n,d)=>{ if(!n||seen.has(n)||d>30) return; seen.add(n);
    let nm='';try{nm=n.name||'';}catch(e){} let txt='';try{txt=typeof n.text==='string'?n.text.trim():'';}catch(e){}
    let click=false;try{click=!!(n._events&&n._events.click);}catch(e){}
    if(effVis(n) && ((nm&&/^LUBtn_\d+$/.test(nm)) || (click&&txt))){ btns.push({nm:nm, t:txt, c:pt(n), click:click}); }
    let ch=null;try{ch=n._childs||null;}catch(e){} if(ch) for(const x of ch) walk(x,d+1);
  };
  walk(st,0);
  return {buttons:btns.filter(b=>/^LUBtn_\d+$/.test(b.nm)), allTextButtons:btns.filter(b=>b.t).slice(0,60)};
} catch(e){ return {err:String(e)}; } }"""

JS_STRENGTH_STATE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const E=com.game.equip.model.EquipStrengthenModel.ins;
  const pid=String(E.selectedRoleId||''); const pos=E.selectedPos;
  const curLevel=num(E.getEnhanceLevel(pid,pos));
  let realLevel=null; try{ realLevel=num(E.getEnhanceRealLevel(pid,pos)); }catch(e){}
  const eq=E.curEquipData||null; const itemModeId=eq?eq.itemModeId:null;
  const B=com.game.bag.model.BagModel.ins, C=com.game.bag.model.BagCfgObj.ins;
  const counts={}; for(const it of (B.bagData||[])){ if(!it) continue; const id=it.itemModeId; if(id!=null) counts[id]=(counts[id]||0)+(it.num||0); }
  const U=com.game.model.UserObj.ins; const P=U.getPlayerList()||[]; const main=P[0]||{};
  let itemCfg=null; if(itemModeId!=null){ try{ const c=C.getItemById(itemModeId); if(c) itemCfg={id:itemModeId,name:c.chinaname,equipmentType:c.equipmentType,equipSteplv:c.equipSteplv}; }catch(e){} }
  const et=itemCfg&&itemCfg.equipmentType;
  let cfg=null, cfgErr=null;
  try{ const CFG=com.game.equip.model.EquipEnhanceCfgObj.ins; const r=CFG.getEnhanceItem(et, curLevel+1);
    if(r){ const items=[]; for(const itv of (r.item||[])){ let iid=null,numv=null;
        try{ const parts=String(itv.value).split(':'); iid=parseInt(parts[0]); numv=parseInt(parts[1]); }catch(e){}
        let nm=null; try{ const c=C.getItemById(iid); nm=c&&c.chinaname; }catch(e){}
        items.push({itemId:iid,itemNum:numv,name:nm,owned:counts[iid]||0}); }
      let attr=[]; try{ attr=(r._attribute||r.attribute||[]).map(x=>({type:x.type,value:num(x.value)})); }catch(e){}
      cfg={level:num(r.level), requireLevel:num(r.requireLevel), items:items, attr:attr}; }
  }catch(e){ cfgErr=String(e); }
  const pi=U._playerInfo||{}; let attr6=null; try{ const a=main._attribute; attr6=num(a&&a['6']); }catch(e){}
  const costCounts={}; if(cfg){ for(const it of cfg.items){ costCounts[String(it.itemId)]=counts[it.itemId]||0; } }
  let lvSum=null, lvMap=null;
  try{ const lvmap=E.enhanceLevel||E._enhanceLevel||{}; const m=lvmap[pid]||{}; lvMap={}; lvSum=0;
    for(const k of Object.keys(m)){ const v=num(m[k]); lvMap[k]=v; if(typeof v==='number') lvSum+=v; } }catch(e){}
  return {ok:true, pid:pid, pos:pos, curLevel:curLevel, realLevel:realLevel, itemModeId:itemModeId, itemCfg:itemCfg,
    cfg:cfg, cfgErr:cfgErr, fightPower:num(main._fightPower), attr6:attr6, lvSum:lvSum, lvMap:lvMap,
    resources:{diamond:num(pi._bing),gold:num(pi._gold),coin:num(pi._coin),level:num(pi._level)},
    costCounts:costCounts};
} catch(e){ return {err:String(e)}; } }"""

JS_SOULROAD_STATE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const conv=(v,d)=>{ d=d||0; try{ if(v&&typeof v.toNumber==='function') return v.toNumber(); if(v==null||typeof v!=='object') return v; if(d>2) return '[obj]';
    if(Array.isArray(v)) return v.slice(0,60).map(x=>conv(x,d+1));
    const o={}; for(const k of Object.keys(v).slice(0,50)){ if(k==='_idx_chaptername'||k==='_idx_name'||typeof v[k]==='function') continue; try{ o[k]=conv(v[k],d+1); }catch(e){} } return o; }catch(e){ return null; } };
  const out={};
  try{ const C=com.game.soulroad.control.SoulRoadControl.ins;
    out.control={index:C.index, hasPanel:!!C.panel, panelOpen:C.checkOpenPanel?C.checkOpenPanel():null};
    if(C.panel){ const p=C.panel;
      out.panel={_index:p._index,_pageIndex:p._pageIndex,_maxPage:p._maxPage,isNormal:p.isNormal,
        chaptersLen:(p._chapters||[]).length, itemListLen:(p.itemList||[]).length};
      try{ out.panel.items=(p.itemList||[]).map(it=>{ const d=it._data||it.data||null; return d?{id:d.id,chapter:d.chapter,checkpoint:d.checkpoint,name:d.name,matter:d.matter}:null; }); }catch(e){}
    }
  }catch(e){ out.ctrlErr=String(e); }
  try{ const M=com.game.soulroad.model.SoulRoadModel.ins;
    out.model={isNormal:M.isNormal, diffChaps:M.getDiffChaps?M.getDiffChaps():null,
      autoIdx:M.getAutoSoulRoadIndex?M.getAutoSoulRoadIndex():null,
      curNode1:conv(M.curNode1), curNode2:conv(M.curNode2),
      lastNode1:M.lastNode1?{id:M.lastNode1.id,name:M.lastNode1.name,chapter:M.lastNode1.chapter,checkpoint:M.lastNode1.checkpoint}:null,
      lastNode2:M.lastNode2?{id:M.lastNode2.id,name:M.lastNode2.name,chapter:M.lastNode2.chapter,checkpoint:M.lastNode2.checkpoint}:null,
      chapterIds:(M.chapterIds||[]).map(x=>({chapter:x.chapter,status:x.status,vo:(x.soulRoadVOList||[]).map(v=>({type:v.type,param1:v.param1,param2:v.param2,progress:v.progress,total:v.total}))})),
      finishIds:(M.finishIds||[]).slice(0,50), listIdsLen:(M.listIds||[]).length};
    let chs=[]; try{ chs=(M.getChapters?M.getChapters():[]).map(c=>({chapter:c.chapter,name:c.chaptername,conditions:(c.condition||[]).map(x=>({type:x.type,param:x.param}))})); }catch(e){ out.chsErr=String(e); }
    out.chapters=chs;
    try{ const cur=M.getCurrentChapData?M.getCurrentChapData():null;
      out.currentChapter=cur?{chapter:cur.chapter,name:cur.chaptername,
        conditions:(cur.condition||[]).map(x=>({type:x.type,param:x.param}))}:null;
      if(cur){ const nodes=M.getDataByChapId2?M.getDataByChapId2(cur.chapter):M.getDataByChapId(cur.chapter);
        out.currentStages=(nodes||[]).map(n=>({id:n.id,chapter:n.chapter,checkpoint:n.checkpoint,name:n.name,fullname:n.fullname,
          matter:n.matter,difficulty:n.difficulty,showBoss:n.showBoss,chestTaskId:n.chestTaskId,battleScore:n.battleScore,
          hunhuanScore:n.hunhuanScore,status:M.getStatus?M.getStatus(n.id):null,mapId:n.mapId,unlock:n.unlock})); } }catch(e){ out.stageErr=String(e); }
  }catch(e){ out.modelErr=String(e); }
  return out;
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


# ────────────────────────── 6) 角色升级（经验丹优先/经验池入口） ──────────────────────────

JS_BAG_COUNTS = r"""(ids) => { try {
  const B=com.game.bag.model.BagModel.ins; const out={};
  for(const k of (ids||[])) out[String(k)]=0;
  for(const it of (B.bagData||[])){ if(!it) continue; const k=String(it.itemModeId); if(k in out) out[k]=(out[k]||0)+(it.num||0); }
  return out;
} catch(e){ return {err:String(e)}; } }"""


def _panel_buttons(vis):
    out, seen = [], set()
    for b in (vis or {}).get("buttons") or []:
        key = (b.get("txt"), b.get("nm"), b.get("sk"), tuple(b.get("c") or []))
        if not (key[0] or key[1] or key[2]) or key in seen:
            continue
        seen.add(key)
        out.append({"txt": key[0], "nm": key[1], "sk": key[2], "c": list(key[3])})
    return out


async def role_up_once(page, ts, out_dir, log=print, dry_run=False):
    """角色升级：读等级/经验丹/经验池；优先非 VIP 经验丹，否则探测经验池入口（神祇开启时被接管则只记录）。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": "role_up", "ok": False, "status": "init", "reason": ""}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    st = await page.evaluate(JS_ROLEUP_STATE)
    _write_json(out_dir, "roleup_state.json", st)
    if st.get("err"):
        result.update(status="read_error", reason=f"读取角色/经验池状态失败: {st.get('err')}")
        return result
    cls = classify_role_exp_items(st.get("expItems"))
    players = st.get("players") or []
    eligible = [p for p in players if p.get("canLevelUp") and not p.get("isMaxLevel")]
    result["before"] = {
        "players": players, "expPool": st.get("expPool"), "expItems": st.get("expItems"),
        "classified": cls, "cfg81200": st.get("cfg81200"), "popLevel": st.get("popLevel"),
        "resources": before.get("resources"), "fightPower": before.get("fightPower"), "attr": before.get("attr"),
    }
    log(f"[role_up] players={[(p.get('name'), p.get('level'), p.get('canLevelUp'), p.get('isMaxLevel')) for p in players]}")
    log(f"[role_up] expItems={st.get('expItems')} eligible={[p.get('name') for p in eligible]}")

    # 优先：非 VIP 经验丹且存在可升级角色
    if cls["role_pills"] and eligible:
        pill = cls["role_pills"][0]
        result["route"] = "role_exp_pill"
        result["chosen_pill"] = pill
        if dry_run:
            result.update(ok=True, status="dry_run", reason=f"存在角色经验丹 {pill.get('name')} 与可升级角色，dry_run 未使用")
            return result
        ur = await cleanup._use_item(page, "角色升级-经验丹", {"ids": [pill["id"]], "names": [pill["name"]]},
                                     out_dir, log=log, dry_run=False)
        _write_json(out_dir, "use_result.json", ur)
        after = await _core(page)
        _write_json(out_dir, "after_core.json", after)
        pb = {p.get("pid"): p for p in players}
        pa = {p.get("pid"): p for p in (after.get("players") or [])}
        changed = []
        for pid, p0 in pb.items():
            p1 = pa.get(pid) or {}
            if p1.get("level") != p0.get("level") or p1.get("exp") != p0.get("exp"):
                changed.append({"pid": pid, "name": p0.get("name"), "level": [p0.get("level"), p1.get("level")],
                                "exp": [p0.get("exp"), p1.get("exp")]})
        rb, ra = before.get("resources") or {}, after.get("resources") or {}
        res_delta = {k: (ra.get(k) - rb.get(k)) for k in ("diamond", "gold", "coin", "level")
                     if isinstance(rb.get(k), (int, float)) and isinstance(ra.get(k), (int, float))}
        result["after"] = {"players": after.get("players"), "resources": ra, "changed": changed, "resources_delta": res_delta}
        if any(v for v in res_delta.values()):
            result.update(status="safety_violation", reason=f"检测到资源变化: {res_delta}")
        elif ur.get("ok") and changed and not any(v for v in res_delta.values()):
            result.update(ok=True, status="executed",
                          reason=f"使用角色经验丹 1 次：等级/经验变化 {changed}，材料 -1，钻石/金币未变")
        else:
            result.update(status="unverified", reason=f"使用结果未达预期: use={ur.get('status')} changed={changed}")
        await _close_all(page, log)
        return result

    # 无角色经验丹或角色均满级：只读探测经验池入口（247,499），不点击任何消费/突破/升级按钮
    result["route"] = "exp_pool_entry"
    ps0 = await _panels(page)
    if any(p not in ("X5_MainTop", "X5_MainBottom", "X5_KeepOnlineRewardEffectPanel", "X5_SmallChat",
                     "X5_GameMenu", "X5_TransJobTopPanel", "X5_FirstPayTopPanel") for p in ps0):
        await _close_all(page, log)
        await page.wait_for_timeout(600)
    await page.mouse.click(247, 499)
    await page.wait_for_timeout(2800)
    ps1 = await _panels(page)
    vis_entry = await _vis(page)
    _write_json(out_dir, "entry_vis.json", vis_entry)
    await _shot(page, out_dir, "entry.png")
    redirect = next((p for p in ps1 if p in ("X5_GodLevelStageMainPanel", "X5_GodHeadLineMainPanel", "X5_GodLevelPanel")), None)
    entry_texts = _texts(vis_entry)
    result["entry"] = {"click": [247, 499], "panels": ps1, "redirect": redirect,
                       "texts": entry_texts[:40]}
    log(f"[role_up] exp pool entry panels={ps1} redirect={redirect}")
    if redirect:
        # 入口被神祇系统接管：只记录，不点击神祇突破
        await _close_all(page, log)
        if not eligible:
            result.update(ok=True, status="max_level",
                          reason=("全部角色均已满级/不可升级（canLevelUp=false, isMaxLevel=true）；"
                                  f"背包无角色经验丹（仅 VIP经验丹 {[(x.get('name'), x.get('num')) for x in cls['vip_pills']]} 不计入，"
                                  f"经验药水 {[(x.get('name'), x.get('num')) for x in cls['buffs']]} 为增益）；"
                                  f"经验池入口(247,499)被神祇系统接管打开 {redirect}（神祇突破），未点击任何升级/突破"))
        else:
            result.update(ok=True, status="blocked_god_level",
                          reason=(f"存在可升级角色但无角色经验丹；经验池入口(247,499)被神祇系统接管打开 {redirect}，"
                                  "无法打开经验池升级面板；按边界未点击神祇突破/付费项"))
        return result
    # 未发生接管：检查是否打开经验池面板并定位 LUBtn
    ui = await page.evaluate(JS_EXP_POOL_UI)
    _write_json(out_dir, "exp_pool_ui.json", ui)
    result["exp_pool_ui"] = ui
    if not eligible:
        await _close_all(page, log)
        result.update(ok=True, status="max_level", reason="全部角色均已满级/不可升级，且无角色经验丹，未点击")
        return result
    btns = {b.get("nm"): b for b in (ui.get("buttons") or []) if b.get("nm") and b.get("c")}
    target = None
    for p in eligible:
        b = btns.get(f"LUBtn_{int(p.get('idx')) + 1}")
        if b:
            target = (p, b)
            break
    if not target:
        await _close_all(page, log)
        result.update(ok=True, status="blocked_no_entry",
                      reason="经验池面板未出现可用的 LUBtn 升级按钮（未校准/不可升级），按安全边界不点击")
        return result
    role, btn = target
    result["chosen_role"] = {"idx": role.get("idx"), "name": role.get("name"), "pid": role.get("pid"),
                             "level": role.get("level"), "button": btn}
    if dry_run:
        await _close_all(page, log)
        result.update(ok=True, status="dry_run", reason=f"已定位 {role.get('name')} 的升级按钮，dry_run 未点击")
        return result
    log(f"[role_up] click LUBtn {btn.get('nm')} @{btn.get('c')} role={role.get('name')}")
    await page.mouse.click(btn["c"][0], btn["c"][1])
    await page.wait_for_timeout(2600)
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    await _shot(page, out_dir, "after.png")
    pa = next((p for p in (after.get("players") or []) if str(p.get("pid")) == str(role.get("pid"))), None)
    rb, ra = before.get("resources") or {}, after.get("resources") or {}
    res_delta = {k: (ra.get(k) - rb.get(k)) for k in ("diamond", "gold", "coin", "level")
                 if isinstance(rb.get(k), (int, float)) and isinstance(ra.get(k), (int, float))}
    lv_delta = (pa.get("level") or 0) - (role.get("level") or 0) if pa else None
    result["after"] = {"player": pa, "resources": ra, "fightPower": after.get("fightPower"), "resources_delta": res_delta}
    result["deltas"] = {"level": lv_delta, "resources": res_delta}
    if any(v for v in res_delta.values()):
        result.update(status="safety_violation", reason=f"检测到资源变化: {res_delta}")
    elif lv_delta and lv_delta > 0:
        result.update(ok=True, status="executed",
                      reason=f"角色「{role.get('name')}」经验池升级成功：等级 {(role.get('level'))}→{pa.get('level')}，钻石/金币未变")
    else:
        result.update(status="unverified", reason=f"点击升级后面板/等级未按预期变化: level_delta={lv_delta}")
    await _close_all(page, log)
    return result


# ────────────────────────── 7) 装备强化（受控上限/材料一半） ──────────────────────────

async def _open_strengthen_panel(page, log=print):
    ps = await _panels(page)
    if "X5_EquipmentStrengthenPanel" in ps:
        return True, ps
    await page.mouse.click(197, 500)
    await page.wait_for_timeout(1000)
    await page.mouse.click(66, 460)
    await page.wait_for_timeout(700)
    await page.mouse.click(27, 292)
    ok, dt, ps = await _wait_panel(page, "X5_EquipmentStrengthenPanel", 10.0, log)
    log(f"[enhance] EquipmentStrengthenPanel ok={ok} dt={dt}s panels={ps}")
    if ok:
        await page.wait_for_timeout(1200)
    return ok, ps


async def equip_enhance_once(page, ts, out_dir, log=print, dry_run=False, max_steps=20):
    """装备强化：按单次上限 max_steps 次且单材料累计消耗不超过初始一半即停；每次点击前后核对。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": "equip_enhance", "ok": False, "status": "init", "reason": "", "max_steps": max_steps}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    ok_open, ps = await _open_strengthen_panel(page, log)
    if not ok_open:
        result.update(status="no_entry", reason="未打开 X5_EquipmentStrengthenPanel")
        return result
    st0 = await page.evaluate(JS_STRENGTH_STATE)
    _write_json(out_dir, "strength_before.json", st0)
    vis_b = await _vis(page)
    _write_json(out_dir, "before_vis.json", vis_b)
    await _shot(page, out_dir, "before.png")
    result["before"] = {
        "strengthen": st0,
        "core": {"fightPower": before.get("fightPower"), "attr": before.get("attr"),
                 "resources": before.get("resources"), "bag": before.get("bag")},
        "panel": "X5_EquipmentStrengthenPanel",
    }
    if st0.get("err"):
        result.update(status="read_error", reason=f"读取强化面板状态失败: {st0.get('err')}")
        await _close_all(page, log)
        return result
    if st0.get("curLevel") is None:
        result.update(ok=True, status="no_equip", reason="未读到当前选中装备/强化等级，未点击")
        await _close_all(page, log)
        return result
    cfg0 = st0.get("cfg")
    if not cfg0 or not cfg0.get("items"):
        result.update(ok=True, status="already_max_or_no_cost",
                      reason=f"未读到下一级强化配置（curLevel={st0.get('curLevel')}，可能已达上限）: {st0.get('cfgErr')}")
        await _close_all(page, log)
        return result
    if cfg0.get("level") != st0.get("curLevel") + 1:
        result.update(ok=True, status="gated_unverified",
                      reason=f"下一级配置等级({cfg0.get('level')})与当前等级+1({st0.get('curLevel') + 1})不一致，拒绝盲点")
        await _close_all(page, log)
        return result
    if cfg0.get("requireLevel") and st0.get("resources", {}).get("level") is not None:
        if cfg0.get("requireLevel") > st0["resources"]["level"]:
            result.update(ok=True, status="blocked_role_level",
                          reason=f"强化需求角色等级 {cfg0.get('requireLevel')} > 当前等级 {st0['resources']['level']}")
            await _close_all(page, log)
            return result
    cost_check0 = check_growth_cost(cfg0.get("items"))
    result["cost_check"] = cost_check0
    if not cost_check0.get("ok"):
        result.update(status="blocked", reason=f"消耗校验未通过: {cost_check0.get('reason')}", detail=cost_check0.get("detail"))
        await _close_all(page, log)
        return result
    initial_owned = {str(it.get("itemId")): it.get("owned", 0) for it in cfg0.get("items") or []}
    result["initial_owned"] = initial_owned
    result["focus"] = {"pid": st0.get("pid"), "pos": st0.get("pos"), "itemModeId": st0.get("itemModeId"),
                       "itemCfg": st0.get("itemCfg"), "level": st0.get("curLevel"),
                       "lvSum": st0.get("lvSum"), "cost": cfg0.get("items"), "next_attr": cfg0.get("attr")}
    # dry run / 预算预判
    cont0, why0 = True, "ok"
    for it in cfg0.get("items") or []:
        cont0, why0 = should_continue_enhance(initial_owned.get(str(it.get("itemId")), 0), 0,
                                              it.get("itemNum"), 0, max_steps)
        if not cont0:
            break
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=f"前置校验通过（未点击强化）：curLevel={st0.get('curLevel')} cost={[(i.get('name'), i.get('itemNum')) for i in cfg0.get('items') or []]} budget={why0}")
        await _close_all(page, log)
        return result
    if not cont0:
        result.update(ok=True, status=("insufficient" if why0 == "insufficient" else "skipped_" + why0),
                      reason=f"初始材料不满足预算规则({why0})：初始={initial_owned} 首次消耗={[(i.get('name'), i.get('itemNum')) for i in cfg0.get('items') or []]}，未点击")
        await _close_all(page, log)
        return result

    iterations = []
    consumed_by_id = {k: 0 for k in initial_owned}
    clicks = 0
    stop_reason = ""
    ok_all = True
    violation = None
    st = st0
    while True:
        if clicks > 0:
            st = await page.evaluate(JS_STRENGTH_STATE)
        if st.get("err"):
            stop_reason = "state_error"; ok_all = False; break
        rb0, rb = st0.get("resources") or {}, st.get("resources") or {}
        res_delta = {k: (rb.get(k) - rb0.get(k)) for k in ("diamond", "gold", "coin", "level")
                     if isinstance(rb.get(k), (int, float)) and isinstance(rb0.get(k), (int, float))}
        if any(v for v in res_delta.values()):
            violation = res_delta; stop_reason = "resource_changed"; ok_all = False; break
        cfg = st.get("cfg") or {}
        items = cfg.get("items") or []
        if not items:
            stop_reason = "no_cost_config"; break
        cc = check_growth_cost(items)
        if not cc.get("ok"):
            stop_reason = "blocked_cost"; result["blocked_cost_check"] = cc; ok_all = False; break
        stop = None
        for it in items:
            iid = str(it.get("itemId"))
            cont, why = should_continue_enhance(initial_owned.get(iid, it.get("owned", 0)), consumed_by_id.get(iid, 0),
                                                it.get("itemNum"), clicks, max_steps)
            if not cont:
                stop = why; break
        if stop:
            stop_reason = stop; break
        xy = await cleanup._click_text(page, "强化", panel="X5_EquipmentStrengthenPanel", log=log)
        if not xy:
            stop_reason = "no_button"; ok_all = False; break
        lv0 = st.get("curLevel")
        lvsum0 = st.get("lvSum")
        fp0 = st.get("fightPower")
        owned_before = {str(it.get("itemId")): it.get("owned") for it in items}
        log(f"[enhance] click {clicks + 1}/{max_steps} 强化 @{xy} level={lv0} lvSum={lvsum0} "
            f"cost={[(it.get('name'), it.get('itemNum')) for it in items]} owned={owned_before}")
        await page.mouse.click(xy[0], xy[1])
        # 轮询：材料减少且总强化等级(lvSum)+（或当前槽 level+）；再等战力更新（属性事件可能延迟约 1~2s）
        st2 = None
        t0 = time.time()
        seen_change = False
        while time.time() - t0 < 8.0:
            await page.wait_for_timeout(350)
            st2 = await page.evaluate(JS_STRENGTH_STATE)
            if st2.get("err"):
                break
            cnts_now = await page.evaluate(JS_BAG_COUNTS, list(initial_owned.keys()))
            mat_down = all((owned_before.get(iid, 0) - cnts_now.get(iid, 0)) >= (next(it2.get("itemNum") for it2 in items if str(it2.get("itemId")) == iid))
                           for iid in initial_owned)
            g1 = st2.get("lvSum") is not None and lvsum0 is not None and st2.get("lvSum") > lvsum0
            g2 = st2.get("curLevel") != lv0
            if mat_down and (g1 or g2):
                seen_change = True
                break
        if not st2 or st2.get("err"):
            stop_reason = "state_error_after_click"; ok_all = False; break
        if not seen_change:
            stop_reason = "level_not_changed"; ok_all = False; break
        # 等战力更新（最多再等 2.8s，变化即停）
        t1 = time.time()
        while time.time() - t1 < 2.8:
            if st2.get("fightPower") != fp0:
                break
            await page.wait_for_timeout(350)
            st2 = await page.evaluate(JS_STRENGTH_STATE)
            if st2.get("err"):
                break
        if st2.get("err"):
            stop_reason = "state_error_after_click"; ok_all = False; break
        lv1 = st2.get("curLevel")
        lvsum1 = st2.get("lvSum")
        after_counts = await page.evaluate(JS_BAG_COUNTS, list(initial_owned.keys()))
        step_consumed = {}
        for iid in initial_owned:
            b0 = owned_before.get(iid, initial_owned[iid])
            b1 = after_counts.get(iid, 0)
            d = (b0 or 0) - (b1 or 0)
            step_consumed[iid] = d
            consumed_by_id[iid] = consumed_by_id.get(iid, 0) + d
        step_lv_delta = (lvsum1 - lvsum0) if isinstance(lvsum1, (int, float)) and isinstance(lvsum0, (int, float)) else None
        rec = {"n": clicks + 1, "click": xy, "level_before": lv0, "level_after": lv1,
               "lvSum_before": lvsum0, "lvSum_after": lvsum1, "step_lv_delta": step_lv_delta,
               "cost": [{"itemId": it.get("itemId"), "name": it.get("name"), "itemNum": it.get("itemNum")} for it in items],
               "bag_before": owned_before, "bag_after": after_counts, "consumed_delta": step_consumed,
               "fightPower": [fp0, st2.get("fightPower")],
               "attr6": [st.get("attr6"), st2.get("attr6")],
               "lvMap_after": st2.get("lvMap")}
        iterations.append(rec)
        clicks += 1
        rb2 = st2.get("resources") or {}
        rd2 = {k: (rb2.get(k) - rb0.get(k)) for k in ("diamond", "gold", "coin", "level")
               if isinstance(rb2.get(k), (int, float)) and isinstance(rb0.get(k), (int, float))}
        if any(v for v in rd2.values()):
            violation = rd2; stop_reason = "resource_changed"; ok_all = False; break
        if not isinstance(step_lv_delta, (int, float)) or step_lv_delta <= 0:
            stop_reason = "level_not_changed"; ok_all = False; break
        st = st2
        ps_now = await _panels(page)
        extra = [p for p in ps_now if p not in ("X5_EquipmentStrengthenPanel", "X5_KeepOnlineRewardEffectPanel")
                 and not p.startswith("X5_Main") and p != "X5_SmallChat"]
        if extra:
            rec["extra_panels"] = extra
            stop_reason = "extra_panel"; break

    await page.wait_for_timeout(500)
    await _shot(page, out_dir, "after.png")
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    vis_a = await _vis(page)
    _write_json(out_dir, "after_vis.json", vis_a)
    # 汇总材料消耗（按全部背包差异）
    bc0, bc1 = before.get("bagCounts") or {}, after.get("bagCounts") or {}
    consumed_all = []
    for iid, v0 in bc0.items():
        v1 = bc1.get(iid, 0)
        if isinstance(v0, (int, float)) and isinstance(v1, (int, float)) and v1 < v0:
            consumed_all.append({"itemId": int(iid), "name": (before.get("bagNames") or {}).get(iid),
                                 "before": v0, "after": v1, "delta": v1 - v0})
    tracked_ids = set(initial_owned.keys())
    unexpected = [c for c in consumed_all if str(c.get("itemId")) not in tracked_ids]
    rb, ra = before.get("resources") or {}, after.get("resources") or {}
    res_delta_total = {k: (ra.get(k) - rb.get(k)) for k in ("diamond", "gold", "coin", "level")
                       if isinstance(rb.get(k), (int, float)) and isinstance(ra.get(k), (int, float))}
    focus_after = await page.evaluate(JS_STRENGTH_STATE)
    _write_json(out_dir, "strength_after.json", focus_after)
    lv_after = focus_after.get("curLevel")
    lv_before = st0.get("curLevel")
    lv_delta = (lv_after - lv_before) if isinstance(lv_after, (int, float)) and isinstance(lv_before, (int, float)) else None
    lvsum_before, lvsum_after = st0.get("lvSum"), focus_after.get("lvSum")
    lvsum_delta = ((lvsum_after - lvsum_before) if isinstance(lvsum_after, (int, float)) and isinstance(lvsum_before, (int, float)) else None)
    fp_delta = (after.get("fightPower") or 0) - (before.get("fightPower") or 0)
    attr_changed = before.get("attr") != after.get("attr")
    budget_ok = True
    for iid, own0 in initial_owned.items():
        if own0 > 0 and consumed_by_id.get(iid, 0) * 2 > own0:
            budget_ok = False
    result.update({
        "clicks": clicks, "iterations": iterations, "stop_reason": stop_reason,
        "after": {"strengthen": focus_after, "fightPower": after.get("fightPower"), "attr": after.get("attr"),
                  "resources": after.get("resources"), "bag": after.get("bag")},
    })
    result["deltas"] = {
        "resources": res_delta_total, "consumed_items": consumed_all, "unexpected_consumed": unexpected,
        "selected_levels": [lv_before, lv_after], "selected_level_delta": lv_delta,
        "total_enhance_levels": [lvsum_before, lvsum_after], "total_enhance_delta": lvsum_delta,
        "fightPower_delta": fp_delta, "attr_changed": attr_changed,
        "consumed_by_id": consumed_by_id, "initial_owned": initial_owned,
        "remaining": {iid: (initial_owned[iid] - consumed_by_id.get(iid, 0)) for iid in initial_owned},
    }
    step_ok = all((it.get("step_lv_delta") or 0) > 0 for it in iterations) and len(iterations) == clicks
    total_lv_ok = (lvsum_delta == clicks) if lvsum_delta is not None else (lv_delta == clicks)
    if any(v for v in res_delta_total.values()):
        result.update(status="safety_violation", reason=f"检测到资源变化: {res_delta_total}")
    elif violation:
        result.update(status="safety_violation", reason=f"循环中检测到资源变化: {violation}")
    elif clicks == 0:
        result.update(ok=True, status="skipped_" + (stop_reason or "budget"),
                      reason=f"未点击强化：预检停止原因={stop_reason}，初始材料={initial_owned}，不清空材料")
    elif not ok_all:
        result.update(status="unverified", reason=f"强化循环在第 {clicks} 次后异常停止: {stop_reason}，详见 iterations")
    elif unexpected:
        result.update(status="unverified", reason=f"检测到非强化材料减少: {unexpected}")
    elif step_ok and total_lv_ok and clicks > 0 and budget_ok and (fp_delta != 0 or attr_changed):
        result.update(ok=True, status="executed",
                      reason=(f"装备强化 {clicks} 次成功（单次上限 {max_steps}；停止={stop_reason}）：总强化等级 {lvsum_before}→{lvsum_after}（Δ{lvsum_delta}，选中槽 {lv_before}→{lv_after}），"
                              f"战力 Δ{fp_delta:+d}，每步消耗 {[(c.get('name'), c.get('delta')) for c in consumed_all]}，"
                              f"剩余 {result['deltas']['remaining']}（未超过初始一半，不清空材料）；钻石/金币未变"))
    elif step_ok and total_lv_ok and clicks > 0 and budget_ok:
        result.update(ok=True, status="executed",
                      reason=f"装备强化 {clicks} 次成功（总等级 {lvsum_before}→{lvsum_after}，消耗 {[(c.get('name'), c.get('delta')) for c in consumed_all]}）；战力/属性未检测到变化，请复核")
    else:
        result.update(status="unverified", reason=f"强化次数与等级/消耗不一致: clicks={clicks} lvsum_delta={lvsum_delta} selected_lv_delta={lv_delta} budget_ok={budget_ok}")
    await _close_all(page, log)
    return result


# ────────────────────────── 8) 斗罗之路（普通/困难只读） ──────────────────────────

async def soul_road_probe_once(page, ts, out_dir, log=print, mode="normal", dry_run=True):
    """斗罗之路普通/困难：打开入口与切换页签读章节/关卡/条件/按钮；绝不点击关卡或战斗按钮。"""
    step = "soul_road_hard" if mode == "hard" else "soul_road_normal"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "mode": mode, "ok": False, "status": "init", "reason": "", "read_only": True}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    ps = await _panels(page)
    if "X5_SoulRoadPanel" not in ps:
        await page.mouse.click(25, 492)
        ok, dt, ps = await _wait_panel(page, "X5_SoulRoadPanel", 10.0, log)
        log(f"[soulroad:{mode}] open ok={ok} dt={dt}s panels={ps}")
        if not ok:
            result.update(status="no_entry", reason="点击入口(25,492)未打开 X5_SoulRoadPanel")
            return result
        await page.wait_for_timeout(1600)
    # 默认页签（通常为外传）只读快照：记录奖励次数/剩余时间/一键通关等
    init_state = await page.evaluate(JS_SOULROAD_STATE)
    init_vis = await _vis(page)
    _write_json(out_dir, "default_tab_state.json", init_state)
    _write_json(out_dir, "default_tab_vis.json", init_vis)
    init_texts = _texts(init_vis)
    result["default_tab"] = {
        "control_index": (init_state.get("control") or {}).get("index"),
        "current_chapter": init_state.get("currentChapter"),
        "texts": init_texts,
        "times_texts": [t for t in init_texts if any(k in t for k in ("次数", "剩余时间", "轮")) or re.search(r"\d+\s*/\s*\d+", t)],
        "buttons": [b for b in _panel_buttons(init_vis) if b.get("txt") or "gamebutton" in str(b.get("sk"))],
    }
    # 切换页签：普通(92,466) / 困难(139,466)
    tab_xy = [139, 466] if mode == "hard" else [92, 466]
    await page.mouse.click(tab_xy[0], tab_xy[1])
    await page.wait_for_timeout(2000)
    st = await page.evaluate(JS_SOULROAD_STATE)
    _write_json(out_dir, "state.json", st)
    vis = await _vis(page)
    _write_json(out_dir, "vis.json", vis)
    await _shot(page, out_dir, "panel.png")
    texts = _texts(vis)
    ctrl = st.get("control") or {}
    model = st.get("model") or {}
    want_index = 1 if mode == "hard" else 0
    want_normal = (mode != "hard")
    tab_ok = (ctrl.get("index") == want_index) and (bool(model.get("isNormal")) == want_normal)
    buttons = _panel_buttons(vis)
    chapters = st.get("chapters") or []
    cur = st.get("currentChapter")
    stages = st.get("currentStages") or []
    chapter_vo = None
    if cur:
        for x in model.get("chapterIds") or []:
            if x.get("chapter") == cur.get("chapter"):
                chapter_vo = x
                break
    times_texts = [t for t in texts if any(k in t for k in ("次数", "剩余时间")) or re.search(r"\d+\s*/\s*\d+", t)]
    cost_texts = [t for t in texts if any(k in t for k in ("消耗", "花费", "需要", "钻石", "金币", "门票", "扫荡", "券"))]
    result.update({
        "entry": {"click": [25, 492], "panel": "X5_SoulRoadPanel", "tab_click": tab_xy},
        "tab_ok": tab_ok, "control_index": ctrl.get("index"), "model_is_normal": model.get("isNormal"),
        "diff_chaps": model.get("diffChaps"),
        "chapters_count": len(chapters),
        "chapters": chapters,
        "current_chapter": cur,
        "current_chapter_vo": chapter_vo,
        "stages_count": len(stages),
        "stages": stages,
        "panel_items": (st.get("panel") or {}).get("items"),
        "ui_texts": texts,
        "times_texts": times_texts,
        "cost_texts": cost_texts,
        "buttons": buttons,
        "cost_note": "普通/困难列表页未显示货币/道具消耗文案；关卡点击进入详情（本步不点击）；静态 JS 仅见战力/魂环评分门槛与经验池满提示，未执行战斗",
    })
    if not tab_ok:
        if mode == "hard" and not model.get("diffChaps"):
            result.update(ok=True, status="locked",
                          reason=f"困难页签未开放/未切换（diffChaps={model.get('diffChaps')}，当前 index={ctrl.get('index')}），只读记录未点击")
        else:
            result.update(status="unverified", reason=f"页签切换未达预期: want={want_index}/{want_normal} got={ctrl.get('index')}/{model.get('isNormal')}")
        await _close_all(page, log)
        return result
    summary_times = f"默认页签奖励次数文案={result['default_tab']['times_texts']}；本页次数文案={times_texts or '无显示'}"
    result.update(ok=True, status="read_only",
                  reason=(f"斗罗之路{'困难' if mode == 'hard' else '普通'}只读：章节 {len(chapters)} 章，"
                          f"当前 {cur.get('name') if cur else '?'}，关卡 {len(stages)} 关（展示格 {(st.get('panel') or {}).get('items') and len((st.get('panel') or {}).get('items') or []) or '?'}），"
                          f"按钮 {len(buttons)} 个；{summary_times}；消耗文案={cost_texts or '未显示'}；未点击任何关卡/战斗/一键通关"))
    await _close_all(page, log)
    return result


# ────────────────────────── 9) 斗罗之路普通第一关战斗 1 次 ──────────────────────────

JS_CLICK_TEXT_PREFIX = r"""(arg) => { try {
  const L=window.Laya, st=L.stage;
  const prefix=String(arg.prefix||'').replace(/\s+/g,'');
  const panelWant=arg.panel||null;
  const sx=(window.innerWidth||273)/(st.width||576), sy=(window.innerHeight||519)/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const txt=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(!s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();return s;}catch(e){return '';}};
  const hasClick=n=>{try{return !!(n._events&&n._events.click);}catch(e){return false;}};
  const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  let root=st;
  if(panelWant){ let panel=null; const seen=new Set();
    const find=(n,d)=>{if(!n||seen.has(n)||d>22||panel)return;seen.add(n);try{if(n._uiFileName===panelWant&&effVis(n)){panel=n;return;}}catch(e){}let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)find(c,d+1);};
    find(st,0); if(!panel) return {found:[], err:'panel not found'}; root=panel;
  }
  const found=[]; const seen2=new Set();
  const walk=(n,d)=>{ if(!n||seen2.has(n)||d>28)return; seen2.add(n);
    if(effVis(n)){ const t=txt(n).replace(/\s+/g,''); if(t && t.indexOf(prefix)===0){
      let pushed=false;
      let a=n; for(let i=0;i<4&&a;i++){ if(hasClick(a)){ const c=pt(a); if(c){ found.push({t:txt(n), c:c, sk:a.skin||a._skin||'', w:Math.round(a.width||0), h:Math.round(a.height||0), via:'ancestor'}); pushed=true; } break; } a=a.parent; }
      if(!pushed){ const c=pt(n); if(c) found.push({t:txt(n), c:c, sk:'', via:'text'}); }
    } }
    let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const c of ch)walk(c,d+1);
  };
  walk(root,0);
  return {found:found};
} catch(e){ return {found:[], err:String(e)}; } }"""

JS_SOULROAD_DETAIL_INFO = r"""() => { try {
  const L=window.Laya, st=L.stage;
  const sx=(window.innerWidth||273)/(st.width||576), sy=(window.innerHeight||519)/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const txt=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(!s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();return s;}catch(e){return '';}};
  const hasClick=n=>{try{return !!(n._events&&n._events.click);}catch(e){return false;}};
  const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  let panel=null; const seen=new Set();
  const find=((n,d)=>{if(!n||seen.has(n)||d>22||panel)return;seen.add(n);try{if(n._uiFileName==='X5_SoulRoadDetailPanel'&&effVis(n)){panel=n;return;}}catch(e){}let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)find(c,d+1);});
  find(st,0); if(!panel) return {ok:false, err:'detail panel not open'};
  const texts=[]; const checks=[]; const buttons=[]; const seen2=new Set();
  const labels=['再打一次','挑战','开始挑战','一键通关','扫荡','自动挑战','前往提升'];
  const walk=(n,d,path)=>{ if(!n||seen2.has(n)||d>14)return; seen2.add(n);
    let nm='';try{nm=n.name||'';}catch(e){}; let sk='';try{sk=n.skin||n._skin||'';}catch(e){}
    const pp=path+'/'+(nm||'?');
    if(effVis(n)){
      const t=txt(n); const c=pt(n);
      if(t && t.length<=120) texts.push({t:t, c:c, p:pp});
      if(/checkbox/i.test(sk)) checks.push({sk:sk, c:c, selected:!!(n.selected||n._selected), path:pp});
      const nt=t.replace(/\s+/g,'');
      if(nt && labels.indexOf(nt)>=0){
        let a=n; for(let i=0;i<4&&a;i++){ if(hasClick(a)){ const cc=pt(a); if(cc) buttons.push({label:nt, c:cc, sk:a.skin||a._skin||'', path:pp}); break; } a=a.parent; }
      }
    }
    let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const x of ch)walk(x,d+1,pp);
  };
  walk(panel,0,'X5_SoulRoadDetailPanel');
  const all=texts.map(x=>x.t);
  return {ok:true, texts:texts, checks:checks, buttons:buttons,
    title: (texts.find(x=>/第\s*\d+\s*-\s*\d+\s*关/.test(x.t))||{}).t || null,
    story: all.find(x=>x.length>20) || null,
    reward_texts: all.filter(x=>/x\d+|首次通关奖励|奖励/.test(x)).slice(0,12),
    cost_texts: all.filter(x=>/消耗|花费|次数|门票|挑战券|钻石|金币/.test(x)).slice(0,20)};
} catch(e){ return {ok:false, err:String(e)}; } }"""

JS_SOULROAD_FLOW = r"""() => { try {
  const L=window.Laya, st=L.stage;
  const sx=(window.innerWidth||273)/(st.width||576), sy=(window.innerHeight||519)/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const txt=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(!s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();return s;}catch(e){return '';}};
  const hasClick=n=>{try{return !!(n._events&&n._events.click);}catch(e){return false;}};
  const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  const panels=[]; const seenP=new Set();
  const pw=(n,d)=>{if(!n||seenP.has(n)||d>20)return;seenP.add(n);let uf='';try{uf=n._uiFileName||'';}catch(e){}if(uf&&effVis(n)&&panels.indexOf(uf)<0)panels.push(uf);let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)pw(c,d+1);};
  pw(st,0);
  const texts=[]; const buttons=[]; const seen=new Set();
  const walk=(n,d,path)=>{ if(!n||seen.has(n)||d>26)return; seen.add(n);
    let nm='';try{nm=n.name||'';}catch(e){}; let uf='';try{uf=n._uiFileName||'';}catch(e){}; const pp=path+'/'+(nm||uf||'?');
    if(effVis(n)){
      const t=txt(n); const c=pt(n);
      if(t && t.length<=120 && c) texts.push({t:t, c:c, p:pp});
      if(t){
        let a=n; for(let i=0;i<4&&a;i++){ if(hasClick(a)){ const cc=pt(a); if(cc) buttons.push({t:t, c:cc, sk:a.skin||a._skin||'', p:pp}); break; } a=a.parent; }
      }
    }
    let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const x of ch)walk(x,d+1,pp);
  };
  walk(st,0,'');
  const dedT=new Set(); const ut=[]; for(const x of texts){ const k=x.t+'@'+JSON.stringify(x.c); if(!dedT.has(k)){dedT.add(k); ut.push(x);} }
  const dedB=new Set(); const ub=[]; for(const x of buttons){ const k=x.t+'@'+JSON.stringify(x.c); if(!dedB.has(k)){dedB.add(k); ub.push(x);} }
  const out={panels:panels, texts:ut.slice(0,90), buttons:ub.slice(0,30)};
  try{ const M=com.game.soulroad.model.SoulRoadModel.ins; const C=com.game.soulroad.control.SoulRoadControl.ins;
    out.sr={curId:M.curId, canFight:M.canFightBattle, auto:M._auto, isOpenResult:!!C.isOpenResult,
      isMovieing:!!com.game.map.control.ExploreSoulRoadControl.isMovieing,
      hasNode:!!C.hasNode, nodeId:C.hasNode?C.hasNode.id:null, status: M.getStatus?M.getStatus(104513):null};
  }catch(e){ out.sr={err:String(e)}; }
  try{ const R=com.game.serverFight.ServerFightModel.ins; const ri=R.reportInfo;
    out.report=ri?{result:ri.result, time:ri.time, winnerAccount:ri.winnerAccount, mapId:ri.mapId}:null;
  }catch(e){ out.report={err:String(e)}; }
  try{ const MC=com.game.map.control.MapControl.ins; const cfg=MC.curMapCfg; out.map=cfg?{id:cfg.id, name:cfg.name}:null; out.inSoulRoadMap=MC.isSoulRoadMap?MC.isSoulRoadMap():null; }catch(e){ out.map={err:String(e)}; }
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_WORLD_BOSS_ENTRY = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const M=com.game.neutral.NeutralModel.ins;
  const mi=M._neutralMapBossInfo||{};
  const vos=(mi._vos||mi[0]&&mi||[]).map?((mi._vos||[]).map(b=>({mapId:num(b.mapId),curHp:num(b.curHp),maxHp:num(b.maxHp),isDead:!!b.isDead,battlingNum:num(b.battlingNum),reliveTime:num(b.reliveTime)}))):[];
  let cur=null; try{ const c=M.curMapConfig; cur=c?{id:c.id,name:c.name}:null; }catch(e){}
  let cfg10563=null, buyPrice=null;
  try{ const C=com.Light37.ResourceSystem.data.ConfigCfgObj.ins; cfg10563=C.getContenById(10563); }catch(e){}
  try{ buyPrice=num(M.getTiredPrice(M.tiredValue())); }catch(e){}
  return {tired:num(M.tiredValue()), total:num(M.totalTiredTimes), buyTime:num(M.buyTime()),
    curSelectMapId:M.curSelectMapId, curMapConfig:cur, vos:vos, cfg10563:cfg10563, tiredPrice:buyPrice,
    isOpen:M.isOpen, enterCDEnd:num(M.getEnterCDEndTime?M.getEnterCDEndTime():mi._enterCDEnd)};
} catch(e){ return {err:String(e)}; } }"""

JS_TANGMEN_READ = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const C=com.game.tangMenTrain.TangMenTrainControl.ins; const M=C&&C.model;
  const pickCfg=c=>{ if(!c) return null; return {id:num(c.id), chapter:num(c.chapter), index:num(c.index), checkpoint:num(c.checkpoint),
    score:num(c.score), monsterId:num(c.monsterId), mapId:num(c.map), reward:num(c.reward), matter:c.matter||null, matter2:c.matter2||null, dec:c.dec||null}; };
  const info=M&&M.tangMenInfo;
  const out={ok:!!M};
  if(!M) return out;
  out.state={gateId:info&&info.gateId!==undefined?num(info.gateId):null, infoKeys:info?Object.keys(info):null,
    highest:pickCfg(M.highestChallengeCfg), cur:pickCfg(M.curChallengeCfg),
    isAllLevelPassed:!!M.isAllLevelPassed, hasOpenPanel:!!M.hasOpenPanel};
  try{ out.soulroad={index:com.game.soulroad.control.SoulRoadControl.ins.index}; }catch(e){}
  return out;
} catch(e){ return {ok:false, err:String(e)}; } }"""


async def _click_text_prefix(page, prefix, panel=None, log=None):
    try:
        r = await page.evaluate(JS_CLICK_TEXT_PREFIX, {"prefix": prefix, "panel": panel})
    except Exception:
        return None
    found = (r or {}).get("found") or []
    if not found:
        return None
    xy = found[0].get("c")
    if log:
        log(f"[click-prefix] {prefix} -> {found[0]}")
    if xy:
        try:
            await cleanup._uncover_point(page, xy[0], xy[1], log=log or (lambda *a: None))
        except Exception:
            pass
    return xy


async def soul_road_battle_once(page, ts, out_dir, log=print, mode="normal", chapter_id=45,
                                dry_run=False, max_wait_s=120):
    """斗罗之路普通：选当前第 45 章第一关→详情校验→点「挑战/再打一次」1 次→观察战斗/结算。

    安全：
      - 只在普通页签、当前章==chapter_id、详情标题含第 1-x 关、自动挑战关闭时点击 1 次；
      - 只点详情页挑战按钮 1 次；进入战斗后仅点击剧情对白推进与结算「确认」；
      - 检测到复活/购买/钻石按钮立即中止，绝不点击；
      - 前后对比资源，任何 diamond/gold/coin/level 变化记 safety_violation。
    """
    step = "soul_road_battle"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "mode": mode, "chapter_target": chapter_id, "ok": False, "status": "init",
              "reason": "", "dry_run": bool(dry_run), "cost": {"shown": False, "attempts": None, "items": []}}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    res0 = before.get("resources") or {}
    bag0 = before.get("bagCounts") or {}
    result["before"] = {"resources": res0, "fightPower": before.get("fightPower")}

    ps = await _panels(page)
    if "X5_SoulRoadPanel" not in ps:
        await page.mouse.click(25, 492)
        ok, dt, ps = await _wait_panel(page, "X5_SoulRoadPanel", 10.0, log)
        log(f"[soulroad_battle] open ok={ok} dt={dt}s panels={ps}")
        if not ok:
            result.update(status="no_entry", reason="点击入口(25,492)未打开 X5_SoulRoadPanel")
            return result
        await page.wait_for_timeout(1600)
    if mode == "hard":
        tab_xy = [139, 466]
        want_index = 1
    else:
        tab_xy = [92, 466]
        want_index = 0
    await page.mouse.click(tab_xy[0], tab_xy[1])
    await page.wait_for_timeout(1600)
    st0 = await page.evaluate(JS_SOULROAD_STATE)
    ctrl = st0.get("control") or {}
    model0 = st0.get("model") or {}
    cur = st0.get("currentChapter") or {}
    stages = st0.get("currentStages") or []
    first_stage = pick_soul_road_first_stage(stages, chapter=chapter_id, mode=mode)
    result["state_before"] = {
        "control_index": ctrl.get("index"), "model_is_normal": model0.get("isNormal"),
        "current_chapter": cur, "stages_count": len(stages), "first_stage": first_stage,
        "chapter_vo": next((x for x in (model0.get("chapterIds") or []) if x.get("chapter") == cur.get("chapter")), None),
    }
    _write_json(out_dir, "state_before.json", st0)
    if ctrl.get("index") != want_index or bool(model0.get("isNormal")) != (mode != "hard"):
        result.update(status="tab_mismatch", reason=f"页签未达预期: want={want_index}, got={ctrl.get('index')}/{model0.get('isNormal')}")
        await _close_all(page, log)
        return result
    if not first_stage or int(cur.get("chapter") or 0) != int(chapter_id):
        result.update(status="target_mismatch", reason=f"当前章/关卡不符合目标: cur={cur.get('chapter')}, first={first_stage}")
        await _close_all(page, log)
        return result
    result["first_stage"] = first_stage

    # 读面板首格（当前第 45 章第一关卡片）坐标与数据
    items = await page.evaluate(r"""() => { try {
      const C=com.game.soulroad.control.SoulRoadControl.ins; const p=C&&C.panel; if(!p) return {err:'no panel'};
      const L=window.Laya, st=L.stage; const sx=(window.innerWidth||273)/(st.width||576), sy=(window.innerHeight||519)/(st.height||1096);
      const out=[];
      for(let i=0;i<(p.itemList||[]).length;i++){ const it=p.itemList[i]; const d=it._data||it.data||{};
        let c=null; try{const q=it.localToGlobal(new L.Point((it.width||0)/2,(it.height||0)/2)); c=[Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){}
        out.push({i:i, id:d.id, chapter:d.chapter, checkpoint:d.checkpoint, fullname:d.fullname, matter:d.matter, c:c});
      }
      return {items:out};
    } catch(e){ return {err:String(e)}; } }""")
    _write_json(out_dir, "panel_items.json", items)
    pitems = items.get("items") or []
    target_item = None
    for it in pitems:
        if it.get("checkpoint") == first_stage.get("checkpoint") or it.get("id") == first_stage.get("id"):
            target_item = it; break
    if not target_item and pitems:
        target_item = pitems[0]
    if not target_item or not target_item.get("c"):
        result.update(status="no_card", reason="未定位到第一关卡片坐标")
        await _close_all(page, log)
        return result
    if int(target_item.get("chapter") or 0) not in (0, int(chapter_id)) and "第四十五章" not in str(target_item.get("fullname")):
        result.update(status="target_mismatch", reason=f"首格不是第{chapter_id}章关卡: {target_item}")
        await _close_all(page, log)
        return result
    result["card"] = target_item
    log(f"[soulroad_battle] click card {target_item.get('fullname')} id={target_item.get('id')} @{target_item['c']}")
    await page.mouse.click(target_item["c"][0], target_item["c"][1])
    okd, dt, ps = await _wait_panel(page, "X5_SoulRoadDetailPanel", 8.0, log)
    log(f"[soulroad_battle] detail open={okd} dt={dt}s panels={ps}")
    if not okd:
        result.update(status="no_detail", reason="点击第一关卡片未打开 X5_SoulRoadDetailPanel")
        await _close_all(page, log)
        return result
    await page.wait_for_timeout(900)
    dinfo = await page.evaluate(JS_SOULROAD_DETAIL_INFO)
    _write_json(out_dir, "detail_info.json", dinfo)
    vis_d = await _vis(page)
    _write_json(out_dir, "detail_vis.json", vis_d)
    await _shot(page, out_dir, "detail.png")
    if not dinfo.get("ok"):
        result.update(status="no_detail", reason=f"详情读取失败: {dinfo.get('err')}")
        await _close_all(page, log)
        return result
    result["detail"] = {"title": dinfo.get("title"), "buttons": dinfo.get("buttons"),
                        "checks": dinfo.get("checks"), "cost_texts": dinfo.get("cost_texts"),
                        "reward_texts": dinfo.get("reward_texts")}
    cost_any = dinfo.get("cost_texts") or []
    result["cost"] = {"shown": bool(cost_any), "attempts": next((x for x in cost_any if "次数" in x), None),
                      "items": cost_any}
    # 选挑战按钮（再打一次/挑战），拒绝禁词
    challenge_btn = None
    for b in dinfo.get("buttons") or []:
        lab = str(b.get("label") or "")
        if lab in ("再打一次", "挑战", "开始挑战") and not is_blocked_text(lab):
            challenge_btn = b; break
    if not challenge_btn:
        result.update(status="no_challenge_button",
                      reason=f"详情未找到安全挑战按钮: {[b.get('label') for b in (dinfo.get('buttons') or [])]}")
        await _close_all(page, log)
        return result
    result["challenge_button"] = challenge_btn
    # 自动挑战关闭校验：若选中则点一次关闭并复核
    auto_on = any(bool(c.get("selected")) or "checkbox_2" in str(c.get("sk")) for c in (dinfo.get("checks") or []))
    if auto_on:
        cb = (dinfo.get("checks") or [{}])[0]
        if not cb.get("c"):
            result.update(status="blocked_auto", reason="自动挑战已勾选且无法定位取消勾选，拒绝挑战")
            await _close_all(page, log)
            return result
        log(f"[soulroad_battle] auto-challenge ON -> click checkbox to turn OFF @{cb['c']}")
        await page.mouse.click(cb["c"][0], cb["c"][1])
        await page.wait_for_timeout(500)
        dinfo2 = await page.evaluate(JS_SOULROAD_DETAIL_INFO)
        auto_on2 = any(bool(c.get("selected")) or "checkbox_2" in str(c.get("sk")) for c in (dinfo2.get("checks") or []))
        result["auto_toggled_off"] = True
        if auto_on2:
            result.update(status="blocked_auto", reason="取消自动挑战后仍为勾选状态，拒绝挑战")
            await _close_all(page, log)
            return result
    result["auto_challenge_on"] = False

    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry_run 只读：第{chapter_id}章第一关 {target_item.get('fullname')} 详情已打开，"
                              f"挑战按钮={challenge_btn.get('label')}@{challenge_btn.get('c')}，自动挑战关闭，"
                              f"未点击挑战；面板无次数/消耗文案={not bool(cost_any)}"))
        await _close_all(page, log)
        return result

    # 只点击挑战按钮一次
    log(f"[soulroad_battle] CLICK challenge '{challenge_btn.get('label')}' @{challenge_btn['c']}")
    await page.mouse.click(challenge_btn["c"][0], challenge_btn["c"][1])
    t0 = time.time()
    flow = []
    last_sig = None
    last_beat = -10
    talk_clicks = 0
    result_seen = False
    revive_detected = False
    reason_code = "timeout"
    result_texts = []
    result_buttons = []
    report = None
    confirm_clicked = None
    max_steps = max(40, int(max_wait_s / 0.5))
    for step_i in range(max_steps):
        await page.wait_for_timeout(450)
        el = round(time.time() - t0, 1)
        fs = await page.evaluate(JS_SOULROAD_FLOW)
        ps_now = fs.get("panels") or []
        tx = [x.get("t") for x in (fs.get("texts") or [])]
        btns = fs.get("buttons") or []
        rep = fs.get("report") if isinstance(fs.get("report"), dict) else None
        if rep and rep.get("result") is not None:
            report = rep
        sig = (tuple(ps_now), (rep or {}).get("result"), len(btns),
               talk_clicks if "X5_MovieScreenTalkPanel" in ps_now else 0)
        if sig != last_sig or int(el) - last_beat >= 4:
            changed = sig != last_sig
            last_sig = sig
            last_beat = int(el)
            log(f"[soulroad_battle:{el}s] panels={ps_now} sr={json.dumps(fs.get('sr'), ensure_ascii=False)} "
                f"map={fs.get('map')} report={rep}")
            if btns:
                log(f"  btns={json.dumps([(b.get('t'), b.get('c')) for b in btns], ensure_ascii=False)}")
            if changed:
                flow.append({"t": el, "panels": ps_now, "sr": fs.get("sr"), "map": fs.get("map"),
                             "report": rep, "buttons": [{"t": b.get("t"), "c": b.get("c")} for b in btns],
                             "texts": tx[:50]})
        # 复活/付费/购买按钮 → 立即中止且不点击
        if any(any(k in str(b.get("t") or "") for k in ("复活", "购买", "钻石", "付费", "充值")) for b in btns):
            revive_detected = True
            reason_code = "safety_prompt"
            log("[soulroad_battle] 检测到复活/购买/钻石/付费按钮，立即中止，不点击")
            break
        # 结算面板
        if (fs.get("sr") or {}).get("isOpenResult") or "X5_SoulRoadResultPanel" in ps_now:
            result_seen = True
            result_texts = tx
            result_buttons = btns
            log(f"[soulroad_battle] RESULT at {el}s texts={json.dumps(tx[:55], ensure_ascii=False)}")
            await _shot(page, out_dir, "result.png")
            xy = await _click_text_prefix(page, "确认", panel="X5_SoulRoadResultPanel", log=log)
            if xy:
                log(f"[soulroad_battle] click result confirm @{xy}")
                await page.mouse.click(xy[0], xy[1])
                confirm_clicked = xy
                for _ in range(24):
                    await page.wait_for_timeout(450)
                    ps_after = await _panels(page)
                    if "X5_SoulRoadResultPanel" not in ps_after:
                        break
            reason_code = "result_panel"
            break
        # 剧情对白：点空白推进（不点任何选项/复活/购买）
        if "X5_MovieScreenTalkPanel" in ps_now:
            await page.mouse.click(137, 200)
            talk_clicks += 1
            continue
        # 回到斗罗列表
        if step_i > 20 and "X5_SoulRoadPanel" in ps_now and "X5_SoulRoadDetailPanel" not in ps_now:
            if not (fs.get("sr") or {}).get("isMovieing"):
                reason_code = "back_to_list"
                break
    _write_json(out_dir, "flow.json", flow)
    await _shot(page, out_dir, "after_battle.png")

    # 收尾：若确认后仍停留在斗罗地图，使用公开 UI 退出方法回城（不消耗资源）
    exited_fallback = False
    if reason_code == "result_panel" and confirm_clicked:
        await page.wait_for_timeout(1500)
        ps_now = await _panels(page)
        fs_now = await page.evaluate(JS_SOULROAD_FLOW)
        if "X5_SoulRoadResultPanel" not in ps_now and "X5_MainTop" not in ps_now:
            try:
                await page.evaluate(r"""() => { try { com.game.soulroad.control.SoulRoadControl.ins.exitMap(); return true; } catch(e){ return String(e); } }""")
                exited_fallback = True
                await page.wait_for_timeout(2500)
            except Exception:
                pass
    if reason_code != "safety_prompt":
        try:
            await _close_all(page, log)
        except Exception:
            pass
    await page.wait_for_timeout(500)
    await _shot(page, out_dir, "final.png")

    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    res1 = after.get("resources") or {}
    bag1 = after.get("bagCounts") or {}
    rdelta = {k: (res1.get(k) or 0) - (res0.get(k) or 0) for k in ("diamond", "gold", "coin", "level")}
    bdelta = {k: (bag1.get(k, 0) - bag0.get(k, 0)) for k in set(bag1) | set(bag0) if bag1.get(k, 0) != bag0.get(k, 0)}
    st1 = await page.evaluate(JS_SOULROAD_STATE)
    _write_json(out_dir, "state_after.json", st1)
    stages1 = st1.get("currentStages") or []
    first_after = pick_soul_road_first_stage(stages1, chapter=chapter_id, mode=mode)
    summary = summarize_soul_road_result(result_texts, report)
    result.update({
        "flow_summary": {
            "talk_clicks": talk_clicks, "result_seen": result_seen, "confirm_clicked": confirm_clicked,
            "exit_fallback": exited_fallback, "steps": len(flow), "reason_code": reason_code,
            "panels_seen": sorted({p for f in flow for p in (f.get("panels") or []) if p not in ("X5_SmallChat", "X5_MainTop", "X5_MainBottom", "X5_GameMenu")}),
        },
        "battle_report": report,
        "settlement": summary,
        "result_texts": result_texts[:60],
        "result_buttons": [{"t": b.get("t"), "c": b.get("c")} for b in result_buttons],
        "stage_after": first_after,
        "resource_delta": rdelta,
        "bag_delta": bdelta,
    })
    if any(v for v in rdelta.values()):
        result.update(ok=False, status="safety_violation", reason=f"检测到资源变化: {rdelta}")
    elif revive_detected:
        result.update(ok=False, status="safety_prompt", reason="出现复活/购买/钻石/付费按钮，已中止未点击")
    elif result_seen:
        rep_ok = (report or {}).get("result") == 1 or summary.get("won")
        detail_costs = cost_any or "无"
        result.update(ok=bool(rep_ok), status="executed" if rep_ok else "unverified",
                      reason=(f"斗罗之路{'困难' if mode == 'hard' else '普通'}第{chapter_id}章第一关（{target_item.get('fullname')}）"
                              f"挑战 1 次：战报 result={(report or {}).get('result')} time={(report or {}).get('time')}，"
                              f"结算「{summary.get('title')}」重复通关无奖励={summary.get('repeated_no_reward')}，"
                              f"剧情推进 {talk_clicks} 次，确认点击={confirm_clicked}；"
                              f"面板显示次数/消耗={detail_costs}（无消耗要求），资源Δ={rdelta}，背包Δ={bdelta or '无'}"))
    else:
        result.update(ok=False, status="timeout" if reason_code == "timeout" else reason_code,
                      reason=f"未等到结算面板（reason={reason_code}, talk_clicks={talk_clicks}, steps={len(flow)}）")
    return result


# ────────────────────────── 10) 世界首领（NeutralBoss）只读门禁 ──────────────────────────

async def world_boss_challenge_once(page, ts, out_dir, log=print, dry_run=False):
    """世界首领入口：主界面图标(16,196)→X5_WorldBossPage→世界首领页签(131,464)→X5_NeutralBossPage。

    读取疲劳值/存活 BOSS/进入按钮；仅当 gate 免费且非 dry_run 时才考虑进入挑战。
    当前疲劳值 2/2 已满（免费次数耗尽，进入无法造成伤害/无归属），购买1点属购买/付费，
    因此只记录 skipped_fatigue_full，不点击任何 BOSS/进入/购买按钮。
    """
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": "world_boss_challenge", "ok": False, "status": "init", "reason": "",
              "dry_run": bool(dry_run), "entry": {"icon": [16, 196], "tab": [131, 464]}}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    res0 = before.get("resources") or {}
    result["resources_before"] = res0
    ps = await _panels(page)
    if "X5_WorldBossPage" not in ps:
        await page.mouse.click(16, 196)
        ok, dt, ps = await _wait_panel(page, "X5_WorldBossPage", 12.0, log)
        log(f"[world_boss] open select page ok={ok} dt={dt}s panels={ps}")
        if not ok:
            result.update(status="no_entry", reason="点击主界面世界首领图标(16,196)未打开 X5_WorldBossPage")
            return result
        await page.wait_for_timeout(1800)
    await page.mouse.click(131, 464)
    ok2, dt2, ps2 = await _wait_panel(page, "X5_NeutralBossPage", 10.0, log)
    log(f"[world_boss] neutral tab ok={ok2} dt={dt2}s panels={ps2}")
    if not ok2:
        result.update(status="no_panel", reason="点击世界首领页签(131,464)未打开 X5_NeutralBossPage")
        await _close_all(page, log)
        return result
    await page.wait_for_timeout(1500)
    vis = await _vis(page)
    _write_json(out_dir, "vis.json", vis)
    await _shot(page, out_dir, "panel.png")
    texts = _texts(vis)
    buttons = _panel_buttons(vis)
    st = await page.evaluate(JS_WORLD_BOSS_ENTRY)
    _write_json(out_dir, "state.json", st)
    if st.get("err"):
        result.update(status="state_error", reason=f"世界首领状态读取失败: {st.get('err')}")
        await _close_all(page, log)
        return result
    vos = st.get("vos") or []
    alive = [b for b in vos if not b.get("isDead") and (b.get("curHp") is None or float(b.get("curHp")) > 0)]
    alive_pick = pick_alive_world_boss(vos)
    gate = evaluate_world_boss_gate(st.get("tired"), st.get("total"), len(alive), st.get("tiredPrice") or 70)
    result.update({
        "boss_state": {
            "tired": st.get("tired"), "total": st.get("total"), "remaining": gate.get("remaining"),
            "buy_time": st.get("buyTime"), "cur_select_map": st.get("curSelectMapId"),
            "cur_select": next((b for b in vos if b.get("mapId") == st.get("curSelectMapId")), None),
            "total_boss": len(vos), "alive_count": len(alive), "alive_sample": alive[:6],
            "alive_pick": alive_pick, "cfg10563": st.get("cfg10563"), "buy_price": st.get("tiredPrice"),
            "reset_note": next((x for x in texts if "清零" in x), None),
            "entered_cd_end": st.get("enterCDEnd"),
        },
        "ui": {"texts": texts[:80], "buttons": buttons},
        "cost": {"type": "疲劳值", "current": st.get("tired"), "max": st.get("total"),
                 "remaining_free": gate.get("remaining"), "buy_cost": st.get("tiredPrice"),
                 "buy_allowed": False, "diamond_cost": None},
        "gate": gate, "free": bool(gate.get("free")),
    })
    _write_json(out_dir, "gate.json", {"state": st, "gate": gate, "texts": texts[:120], "buttons": buttons})
    if not gate.get("free"):
        result.update(ok=True, status="skipped_" + str(gate.get("status")),
                      reason=(f"世界首领门禁未通过（未点击任何BOSS/进入/购买）：{gate.get('reason')}；"
                              f"BOSS 共 {len(vos)} 个，存活 {len(alive)} 个，当前选中 mapId={st.get('curSelectMapId')}；"
                              f"页面显示 {st.get('tired')}/{st.get('total')}，每日05:00清零；未消耗资源"))
        await _close_all(page, log)
        return result
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=f"世界首领疲劳未满（剩余 {gate.get('remaining')} 次），dry_run 未点击进入/未挑战")
        await _close_all(page, log)
        return result
    # 免费次数存在时：当前未实机校准选怪→进入→战斗的完整链路，按安全边界不盲点
    result.update(ok=True, status="gated_free_selector_unverified",
                  reason=("世界首领疲劳未满，但选怪/进入/战斗链路尚未实机校准（当前账号疲劳已满无法演练），"
                          "按安全边界不盲点；仅记录可挑战状态与存活候选"))
    await _close_all(page, log)
    return result


# ────────────────────────── 11) 绝世唐门（唐门训练页签）只读 ──────────────────────────

async def tangmen_readonly_once(page, ts, out_dir, log=print):
    """绝世唐门：主界面斗罗之路入口→唐门(train)页签→只读状态/文案/按钮，不点击页内任何按钮。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": "tangmen_readonly", "ok": False, "status": "init", "reason": "", "read_only": True,
              "entry": {"icon": [25, 492], "tab": [187, 466]}}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    res0 = before.get("resources") or {}
    ps = await _panels(page)
    if "X5_SoulRoadPanel" not in ps:
        await page.mouse.click(25, 492)
        ok, dt, ps = await _wait_panel(page, "X5_SoulRoadPanel", 10.0, log)
        log(f"[tangmen] open soulroad ok={ok} dt={dt}s panels={ps}")
        if not ok:
            result.update(status="no_entry", reason="点击斗罗之路入口(25,492)未打开 X5_SoulRoadPanel")
            return result
        await page.wait_for_timeout(1500)
    st0 = await page.evaluate(JS_SOULROAD_STATE)
    idx0 = (st0.get("control") or {}).get("index")
    if idx0 != 2:
        await page.mouse.click(187, 466)
        await page.wait_for_timeout(1800)
    st1 = await page.evaluate(JS_SOULROAD_STATE)
    idx1 = (st1.get("control") or {}).get("index")
    vis = await _vis(page)
    _write_json(out_dir, "vis.json", vis)
    await _shot(page, out_dir, "panel.png")
    texts = _texts(vis)
    buttons = _panel_buttons(vis)
    tm = await page.evaluate(JS_TANGMEN_READ)
    _write_json(out_dir, "state.json", tm)
    _write_json(out_dir, "ui.json", {"texts": texts, "buttons": buttons})
    # 只记录唐门相关按钮/页签，不点击任何页内动作按钮
    tm_buttons = [b for b in buttons if any(k in (str(b.get("nm") or "") + str(b.get("sk") or "")).lower()
                                             for k in ("tang", "train", "tab", "item_", "tip", "arrow", "world"))]
    result.update({
        "tab_index_before": idx0, "tab_index": idx1, "tab_ok": idx1 == 2,
        "ui_texts": texts[:80],
        "buttons": buttons,
        "tangmen_buttons": tm_buttons,
        "state": tm,
        "unlock_note": next((x for x in texts if "开启" in x or "精神力" in x), None),
        "action_buttons_not_clicked": [b for b in tm_buttons if any(k in str(b.get("name") or b.get("nm") or "").lower()
                                                                    for k in ("boss", "btn")) or b.get("txt")],
    })
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    res1 = after.get("resources") or {}
    rdelta = {k: (res1.get(k) or 0) - (res0.get(k) or 0) for k in ("diamond", "gold", "coin", "level")}
    result["resource_delta"] = rdelta
    await _close_all(page, log)
    if idx1 != 2:
        result.update(status="tab_mismatch", reason=f"未切换到唐门/训练页签: index={idx1}")
    elif any(v for v in rdelta.values()):
        result.update(ok=False, status="safety_violation", reason=f"只读探测期间资源变化: {rdelta}")
    else:
        tm_state = (tm.get("state") or {}) if isinstance(tm, dict) else {}
        hi = tm_state.get("highest") or {}
        result.update(ok=True, status="read_only",
                      reason=(f"绝世唐门（X5_SoulRoadPanel train 页签 index={idx1}）只读："
                              f"文案含「{next((x for x in texts if '魂兽' in x), '?')}」/解锁条件「{result.get('unlock_note')}」；"
                              f"TangMenTrainModel gateId={tm_state.get('gateId')} highest="
                              f"{(hi.get('chapter'), hi.get('index'), hi.get('checkpoint'), hi.get('score'))}；"
                              f"按钮 {len(buttons)} 个（仅记录，未点击页内任何按钮）；资源Δ={rdelta}"))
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
    # 7) 经验丹分类：VIP经验丹不计入角色经验丹
    cls = classify_role_exp_items([
        {"id": 34, "name": "VIP经验丹", "num": 851},
        {"id": 999, "name": "经验丹", "num": 2},
        {"id": 107102, "name": "2倍经验药水", "num": 5},
    ])
    if ([x["name"] for x in cls["role_pills"]] == ["经验丹"]
            and [x["name"] for x in cls["vip_pills"]] == ["VIP经验丹"]
            and [x["name"] for x in cls["buffs"]] == ["2倍经验药水"]):
        details.append("PASS classify_role_exp_items 排除 VIP经验丹/药水，仅角色经验丹计入")
    else:
        ok = False; details.append(f"FAIL classify_role_exp_items 分类错误: {cls}")
    # 8) 装备强化预算：20 次上限 + 材料一半即停
    chk = [
        should_continue_enhance(469, 0, 16, 0, 20) == (True, "ok"),
        should_continue_enhance(469, 224, 16, 14, 20) == (False, "half_material_reached"),
        should_continue_enhance(469, 128, 16, 20, 20) == (False, "max_steps_reached"),
        should_continue_enhance(10, 0, 16, 0, 20) == (False, "insufficient"),
        should_continue_enhance(469, 224, 0, 14, 20) == (False, "invalid_cost"),
    ]
    if all(chk):
        details.append("PASS should_continue_enhance 预算规则（上限/一半/不足/无效消耗）")
    else:
        ok = False; details.append(f"FAIL should_continue_enhance 规则异常: {chk}")
    # 9) 强化模拟：469 个材料、每次 16，最多 14 次、剩余不少于一半（不清空）
    owned0, cost, consumed, n = 469, 16, 0, 0
    while True:
        c, _ = should_continue_enhance(owned0, consumed, cost, n, 20)
        if not c:
            break
        consumed += cost; n += 1
    if n == 14 and consumed == 224 and owned0 - consumed == 245 and (owned0 - consumed) * 2 >= owned0:
        details.append("PASS 强化预算模拟：469→14 次/消耗 224/剩余 245（≥一半，未清空）")
    else:
        ok = False; details.append(f"FAIL 强化预算模拟: n={n} consumed={consumed} remaining={owned0 - consumed}")
    # 10) 钨钢材料校验通过
    r5 = check_growth_cost([{"itemId": 108040, "itemNum": 17, "name": "钨钢", "owned": 469}])
    if r5["ok"]:
        details.append("PASS check_growth_cost 接受钨钢强化材料")
    else:
        ok = False; details.append(f"FAIL check_growth_cost 误拒钨钢: {r5}")
    # 11) 世界首领门禁：疲劳已满 2/2 → 非免费且禁止购买
    g1 = evaluate_world_boss_gate(2, 2, alive_count=11, buy_cost=70)
    if (not g1["free"]) and g1["status"] == "fatigue_full" and g1["remaining"] == 0 and g1["buy_blocked"]:
        details.append("PASS evaluate_world_boss_gate 疲劳已满 2/2 判定非免费且禁止购买")
    else:
        ok = False; details.append(f"FAIL evaluate_world_boss_gate 疲劳已满判定异常: {g1}")
    # 12) 世界首领门禁：有剩余免费次数放行；无存活 BOSS 拒绝
    g2 = evaluate_world_boss_gate(1, 2, alive_count=3, buy_cost=70)
    g3 = evaluate_world_boss_gate(0, 2, alive_count=0)
    if g2["free"] and g2["remaining"] == 1 and (not g3["free"]) and g3["status"] == "no_alive_boss":
        details.append("PASS evaluate_world_boss_gate 剩余次数放行 / 无存活 BOSS 拒绝")
    else:
        ok = False; details.append(f"FAIL evaluate_world_boss_gate 分支异常: {g2} / {g3}")
    # 13) 斗罗之路结算文案：重复通关无奖励 + 通关标题
    sr = summarize_soul_road_result(["战斗胜利", "恭喜你通关 ——", "复活神光", "重复通关无奖励", "确 认(87)", "伤害统计"],
                                    {"result": 1})
    if sr["won"] and sr["repeated_no_reward"] and sr["has_damage_stats"] and sr["title"] == "复活神光":
        details.append("PASS summarize_soul_road_result 识别通关/重复无奖励/伤害统计/标题")
    else:
        ok = False; details.append(f"FAIL summarize_soul_road_result 解析异常: {sr}")
    # 14) 斗罗之路第一关候选：按 checkpoint 升序且校验章节/难度
    fs = pick_soul_road_first_stage([
        {"id": 104521, "chapter": 45, "checkpoint": 229, "difficulty": 1},
        {"id": 204511, "chapter": 145, "checkpoint": 228, "difficulty": 2},
        {"id": 104511, "chapter": 45, "checkpoint": 228, "difficulty": 1},
    ], chapter=45, mode="normal")
    if fs and fs["id"] == 104511:
        details.append("PASS pick_soul_road_first_stage 选出第45章普通第一关 104511")
    else:
        ok = False; details.append(f"FAIL pick_soul_road_first_stage 选择异常: {fs}")
    return ok, details
