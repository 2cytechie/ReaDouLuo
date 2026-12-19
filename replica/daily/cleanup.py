"""魂环强化 / 魂印分解 / 背包清理：带前置校验的受控单步。

设计约束（docs/13 安全边界）：
  - 只读 Laya 运行时树定位面板/控件/数据；点击前校验面板、文本、坐标与可用条件；
  - 每一步只执行一次动作（强化 1 次、分解 1 个低价值魂印、出售 1 种低价值道具、
    使用/开启 1 个道具、入库 1 件物品），动作前后读取运行时状态并对比留证；
  - 任何钻石/付费/购买/复活/拍卖相关项默认拒绝，不点击；
  - 前置校验失败或状态不符合预期时立即中止，不盲点其他坐标；
  - 支持 dry_run（只读探测，不点击消费按钮）。
"""
import asyncio
import json
import re
import time
from pathlib import Path

from . import screen
from .config import load_config

BLOCKED_WORDS = ("钻石", "钻", "充值", "付费", "购买", "复活", "拍卖", "商城", "支付")


def _norm(s):
    return re.sub(r"\s+", "", str(s or ""))


def is_blocked_name(s):
    t = str(s or "")
    if "钻石" in t or "钻" in t:
        return True
    return any(w in t for w in ("充值", "付费", "购买", "复活", "拍卖", "商城", "支付"))


def effective_cleanup_config():
    """清理配置：优先 config.json，缺失时回退「更多设置」默认/已保存值（不生成假数据）。"""
    cfg = dict(load_config() or {})
    try:
        from . import more_settings as _ms
        ms = _ms.load_settings()
        for k in ("backpack_cleanup_checked", "wishbox_select", "material_gift_choice"):
            if not cfg.get(k) and ms.get(k):
                cfg[k] = ms.get(k)
    except Exception:
        pass
    return cfg


def read_cleanup_labels():
    cfg = effective_cleanup_config()
    labels = cfg.get("backpack_cleanup_checked") or []
    return [str(x).strip() for x in labels if str(x).strip()]


# ────────────────────────── config 20 项映射 ──────────────────────────

BACKPACK_HANDLERS = {
    "出售装备": {"kind": "sell_equip"},
    "出售道具": {"kind": "sell_props"},
    "经验丹使用": {"kind": "use_item", "names": ["经验丹"], "exclude_names": ["VIP"]},
    "20钻石使用": {"kind": "blocked_paid", "reason": "钻石相关项（不碰钻石）"},
    "金币使用": {"kind": "use_item", "names": ["金币"]},
    "魂币使用": {"kind": "use_item", "ids": [109220, 109221, 109222], "names": ["魂币"]},
    "魂印使用": {"kind": "use_item", "ids": [100379], "names": ["魂印珈蓝冰选择宝箱", "魂印"]},
    "兽魂宝箱开启": {"kind": "use_item", "ids": [135002, 135005, 135007], "names": ["兽魂选择宝箱"]},
    "强化材料礼包开启": {"kind": "use_item", "ids": [1035281], "names": ["强化材料礼包"]},
    "幸运宝箱开启": {"kind": "use_item", "ids": [1038830], "names": ["幸运宝箱"]},
    "兽魂礼包开启": {"kind": "use_item", "ids": [131103], "names": ["兽魂礼包"]},
    "材料宝箱开启": {"kind": "use_item", "ids": [1060108], "names": ["材料宝箱"]},
    "青春礼包使用": {"kind": "use_item", "names": ["青春礼包"]},
    "中枢随机箱开启": {"kind": "use_item", "names": ["中枢随机箱"]},
    "圣堂宝箱开启": {"kind": "use_item", "names": ["圣堂宝箱"]},
    "威望宝箱开启": {"kind": "use_item", "names": ["威望宝箱"]},
    "青春彩票使用": {"kind": "use_item", "names": ["青春彩票"]},
    "贡献使用": {"kind": "use_item", "ids": [109216, 109217, 109218, 109219], "names": ["贡献"]},  # 1000/2500/5000/1万贡献
    "龙芝叶放入仓库": {"kind": "warehouse_item", "ids": [108101], "names": ["龙芝叶"]},
    "装备入库": {"kind": "warehouse_equip"},
}


def classify_cleanup_label(label):
    t = _norm(label)
    spec = BACKPACK_HANDLERS.get(t)
    if spec is None:
        if is_blocked_name(t):
            return {"kind": "blocked_paid", "reason": "名称含钻石/付费/购买等禁词"}
        return {"kind": "unknown", "reason": "未配置安全处理器"}
    if spec.get("kind") == "blocked_paid" or is_blocked_name(t):
        return {"kind": "blocked_paid", "reason": spec.get("reason") or "禁词"}
    if spec.get("kind") == "use_item" and any(is_blocked_name(x) for x in spec.get("names", [])):
        return {"kind": "blocked_paid", "reason": "道具名含禁词"}
    return dict(spec)


def build_cleanup_plan(labels=None):
    labels = labels if labels is not None else read_cleanup_labels()
    plan = []
    for lb in labels:
        h = classify_cleanup_label(lb)
        plan.append({"label": lb, "kind": h.get("kind"), "spec": h})
    return plan


# ────────────────────────── 纯逻辑校验 ──────────────────────────

def check_ring_cost(cost_defs, cfg_names=None):
    """校验魂环强化消耗：不得含钻石/付费；返回标志与逐项消耗。"""
    cfg_names = cfg_names or {}
    detail = []
    diamond = False
    for d in cost_defs or []:
        item_data = d.get("_itemData") if isinstance(d.get("_itemData"), dict) else {}
        mid = d.get("modelId") if d.get("modelId") is not None else d.get("_modelId")
        name = cfg_names.get(str(mid)) or cfg_names.get(mid) or d.get("name") or d.get("_name") or item_data.get("_chinaname")
        num = d.get("num") if d.get("num") is not None else d.get("_num")
        kind = "currency" if (d.get("type") or d.get("_type") in ("Currency", "Item")) and d.get("type") != "Item" else "item"
        if mid == 29:
            kind = "soul_force"
        if is_blocked_name(name) or is_blocked_name(d.get("name")):
            diamond = True
        detail.append({"modelId": mid, "num": num, "type": d.get("type"), "name": name, "kind": kind})
    if not detail:
        return {"ok": False, "reason": "未读到强化消耗配置", "diamond": False, "detail": detail}
    if diamond:
        return {"ok": False, "reason": "强化消耗含钻石/付费项，拒绝执行", "diamond": True, "detail": detail}
    return {"ok": True, "reason": "消耗为魂环碎片/魂币/材料，非钻石", "diamond": False, "detail": detail}


def pick_hunyin_target(able_ids, counts, cfg_map):
    """从可分解魂印中挑低价值项：1 级、同种数量>=2（优先保留至少一个）、经验产出最低。"""
    best = None
    for did in able_ids or []:
        c = cfg_map.get(did) or {}
        level = c.get("level")
        if level != 1:
            continue
        cnt = counts.get(did, 0)
        if cnt < 2:
            continue
        key = (int(c.get("swallowExp") or 0), int(did))
        cand = {"demonId": did, "count": cnt, "level": level, "name": c.get("name"),
                "swallowExp": c.get("swallowExp"), "key": key}
        if best is None or key < best["key"]:
            best = cand
    return best


# ────────────────────────── 运行时 JS ──────────────────────────

JS_PANELS = r"""() => { try {
  const L=window.Laya; if(!L||!L.stage) return [];
  const out=[]; const seen=new Set();
  const effVis=n=>{let a=n;while(a&&a!==L.stage){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const w=n=>{ if(!n||seen.has(n))return; seen.add(n);
    let uf=''; try{uf=n._uiFileName||'';}catch(e){}
    if(uf&&effVis(n)) out.push(uf);
    let ch=null; try{ch=n._childs||null;}catch(e){} if(ch)for(const c of ch)w(c);
  };
  w(L.stage); return out;
} catch(e){ return ['ERR:'+e]; } }"""

JS_TOP_CLOSE = r"""() => { try {
  const L=window.Laya, st=L.stage;
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const pt=n=>{try{const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));const sx=273/(st.width||576),sy=519/(st.height||1096);return [Math.round(p.x*sx),Math.round(p.y*sy)];}catch(e){return null;}};
  const panels=[]; const seen=new Set();
  const walk=(n,d)=>{if(!n||seen.has(n)||d>22)return;seen.add(n);let uf='';try{uf=n._uiFileName||'';}catch(e){}if(uf&&effVis(n)){panels.push({uf:uf,node:n});}let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)walk(c,d+1);};
  walk(st,0);
  const ign=(u)=>u==='X5_KeepOnlineRewardEffectPanel'||u.startsWith('X5_Main')||u==='X5_SmallChat'||u==='X5_GameMenu'||u==='X5_TransJobTopPanel'||u==='X5_FirstPayTopPanel'||u==='X5_MapLoading2'||u==='X5_MapNamePanel'||u==='X5_MainInterfaceChatPanel'||u==='X5_BtnQuickFight';
  const pops=panels.filter(p=>!ign(p.uf));
  if(!pops.length) return {top:null};
  const top=pops[pops.length-1]; const root=top.node; let found=null;
  const scan=(n,d)=>{ if(!n||d>16||found)return;
    if(effVis(n)){ let nm='';try{nm=n.name||'';}catch(e){} let sk='';try{sk=n.skin||n._skin||'';}catch(e){}
      const isClose = nm==='closeBtn' || /btn_close|btn_page_back|closeBtn/.test(sk) || nm==='btnClose';
      let hasClick=false; try{ hasClick=!!(n._events&&n._events.click); }catch(e){}
      if(isClose && hasClick){ found={c:pt(n),nm:nm,sk:sk}; return; }
    }
    let ch=null;try{ch=n._childs||null;}catch(e){} if(ch)for(const x of ch)scan(x,d+1);
  };
  scan(root,0);
  return {top:top.uf, close:found};
} catch(e){ return {err:String(e)}; } }"""

JS_VIS = r"""() => { try {
  const L=window.Laya; if(!L||!L.stage) return {err:'no laya'};
  const st=L.stage,sx=273/(st.width||576),sy=519/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const pt=n=>{try{const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(p.x*sx),Math.round(p.y*sy)];}catch(e){return null;}};
  const sink=n=>{try{const ev=n._events;if(!ev||!ev.click)return null;const a=ev.click;const o=[];const add=(it)=>{let f=null;if(typeof it==='function')f=it;else if(it&&typeof it==='object')f=it.method||it.listener||it.handler||it.fn;if(typeof f==='function')o.push(String(f));};if(Array.isArray(a)){for(const it of a)add(it);}else{add(a);}return o.length?o:null;}catch(e){return null;}};
  const notext=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(''===s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();return s;}catch(e){return '';}};
  const panels=[]; const s2=new Set();
  const pw=(n,d)=>{if(!n||s2.has(n)||d>20)return;s2.add(n);let uf='';try{uf=n._uiFileName||'';}catch(e){}if(uf&&effVis(n))panels.push(uf);let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)pw(c,d+1);};
  pw(st,0);
  const texts=[]; const buttons=[]; const seen=new Set();
  const walk=(n,d,path)=>{if(!n||seen.has(n)||d>30)return;seen.add(n);
    let nm='';try{nm=n.name||'';}catch(e){}
    let uf='';try{uf=n._uiFileName||'';}catch(e){}
    let sk='';try{sk=n.skin||n._skin||'';}catch(e){}
    const pp=path?path+'/'+(nm||uf||'?'):(nm||uf||'?');
    if(!effVis(n)){ let ch=null;try{ch=n._childs||null;}catch(e){} if(ch)for(const x of ch)walk(x,d+1,pp); return; }
    const t=notext(n); const c=pt(n);
    const cs=sink(n);
    if(t&&c&&-30<=c[0]<=303&&-30<=c[1]<=549&&t.length<200)texts.push({t:t,c:c,p:pp});
    if(cs&&c&&(n.width||0)>=15&&t.length<200)buttons.push({c:c,txt:t,nm:nm,sk:sk,uf:uf,p:pp,src:cs.map(s=>s.slice(0,220))});
    let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const x of ch)walk(x,d+1,pp);
  };
  walk(st,0,'');
  return {panels:panels,texts:texts,buttons:buttons};
} catch(e){ return {err:String(e)}; } }"""

JS_CLICK_TEXT = r"""(arg) => { try {
  const L=window.Laya, st=L.stage;
  const want=(arg.text||'').replace(/\s+/g,'');
  const panelWant=arg.panel||null;
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const notext=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(''===s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();return s;}catch(e){return '';}};
  const sink=n=>{try{const ev=n._events;if(!ev||!ev.click)return false;return true;}catch(e){return false;}};
  let panel=null;
  if(panelWant){ const seen=new Set(); const find=(n,d)=>{if(!n||seen.has(n)||d>20||panel)return;seen.add(n);try{if(n._uiFileName===panelWant&&effVis(n)){panel=n;return;}}catch(e){}let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)find(c,d+1);}; find(st,0); }
  const root=panel||st; const found=[];
  const sx=273/(st.width||576), sy=519/(st.height||1096);
  const pickPt=(cl)=>{
    try{
      const a=cl.localToGlobal(new L.Point(0,0)), b=cl.localToGlobal(new L.Point(cl.width||0,cl.height||0));
      let x1=Math.min(a.x,b.x)*sx, x2=Math.max(a.x,b.x)*sx, y1=Math.min(a.y,b.y)*sy, y2=Math.max(a.y,b.y)*sy;
      if(x2-x1<4) return {c:[Math.round((a.x+b.x)/2*sx),Math.round((a.y+b.y)/2*sy)], covered:false};
      const cy=Math.round((y1+y2)/2);
      const fracs=[0.5,0.35,0.25,0.15,0.65,0.75,0.85];
      let fallback=null;
      for(const f of fracs){
        const cx=Math.round(x1+(x2-x1)*f);
        if(cx<0||cx>273-1||cy<0||cy>519-1) continue;
        if(!fallback) fallback=[cx,cy];
        let top=null; try{ top=document.elementFromPoint(cx,cy); }catch(e){ top=null; }
        const tag=top&&top.tagName?String(top.tagName).toUpperCase():'';
        if(!top || tag==='CANVAS' || tag==='BODY') return {c:[cx,cy], covered:false, bbox:[Math.round(x1),Math.round(y1),Math.round(x2),Math.round(y2)]};
      }
      return {c:fallback||[Math.round((x1+x2)/2),cy], covered:true, bbox:[Math.round(x1),Math.round(y1),Math.round(x2),Math.round(y2)]};
    }catch(e){ return {c:null, covered:true}; }
  };
  const walk=(n,d)=>{ if(!n||d>28)return;
    if(effVis(n)){ const t=notext(n).replace(/\s+/g,''); if(t && t===want){ let cl=n; let g=0; while(cl&&g<3){ if(sink(cl)) break; cl=cl.parent; g++; } if(cl&&sink(cl)){ try{ const pp=pickPt(cl); if(pp&&pp.c) found.push({c:pp.c, covered:!!pp.covered, bbox:pp.bbox||null, w:Math.round(cl.width||0), h:Math.round(cl.height||0)}); }catch(e){} } } }
    let ch=null;try{ch=n._childs||null;}catch(e){} if(ch)for(const c of ch)walk(c,d+1);
  };
  walk(root,0);
  found.sort((a,b)=>(a.covered?1:0)-(b.covered?1:0));
  return {found:found};
} catch(e){ return {err:String(e)}; } }"""

JS_SNAP = r"""() => { try {
  const B=com.game.bag.model.BagModel.ins, C=com.game.bag.model.BagCfgObj.ins, U=com.game.model.UserObj.ins;
  const counts={}; const names={};
  for(const it of (B.bagData||[])){ if(!it) continue; const id=it.itemModeId; if(id==null) continue; counts[id]=(counts[id]||0)+(it.num||0); }
  const out={counts:counts, resources:{}, diamond:null, gold:null, coin:null};
  try{ const pi=U.playerInfo;
    const num=(v)=> (v&&typeof v.toNumber==='function')?v.toNumber():v;
    out.diamond = num(pi._bing) || 0; out.gold = num(pi._gold) || 0; out.coin = num(pi._coin) || 0;
    out.resources={diamond:out.diamond, gold:out.gold, coin:out.coin, contribution:num(pi._contribution), elementExp:num(pi._elementExp), level:num(pi._level), exp:num(pi._exp)};
  }catch(e){}
  try{ out.soulForce=U.soulForce && U.soulForce.toNumber?U.soulForce.toNumber():U.soulForce; }catch(e){}
  try{ out.cfg={}; for(const id of Object.keys(counts)){ try{ const c=C.getItemById(parseInt(id)); if(c) out.cfg[id]={name:c.chinaname, sellPrice:c.sellPrice, sellDiamond:c.sellDiamond, quality:c.quality, type:c.type}; }catch(e){} } }catch(e){}
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_BAG_PAGE = r"""() => { try {
  const L=window.Laya, st=L.stage;
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const pt=n=>{try{const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));const sx=273/(st.width||576),sy=519/(st.height||1096);return [Math.round(p.x*sx),Math.round(p.y*sy)];}catch(e){return null;}};
  const C=com.game.bag.model.BagCfgObj.ins;
  const panels=[]; const seen=new Set();
  const find=(n,d)=>{if(!n||seen.has(n)||d>22)return;seen.add(n);try{if(n._uiFileName==='X5_Bag'&&effVis(n)){panels.push(n);}}catch(e){}let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)find(c,d+1);};
  find(st,0); if(!panels.length) return {found:false};
  const out={found:true, items:[], panelCount:panels.length};
  const pages=[];
  for(let pi=0; pi<panels.length; pi++){
    const panel=panels[pi];
    const walk=(n,d)=>{ if(!n||d>16)return;
      let nm='';try{nm=n.name||'';}catch(e){}
      if(/^item\d+$/.test(nm) && effVis(n) && n.saveItem){
        const pts={};
        const wc=(m,d2)=>{ if(!m||d2>6)return; let mn='';try{mn=m.name||'';}catch(e){}
          const mm=/^icon_(\d+)$/.exec(mn); if(mm){ const c=pt(m); if(c) pts[parseInt(mm[1])]=c; }
          let ch2=null;try{ch2=m._childs||null;}catch(e){} if(ch2)for(const x of ch2)wc(x,d2+1);
        };
        wc(n,0);
        pages.push({node:n, nm:nm, pts:pts, self:pt(n), panel:panel, pi:pi});
      }
      let ch=null;try{ch=n._childs||null;}catch(e){} if(ch)for(const x of ch)walk(x,d+1);
    };
    walk(panel,0);
  }
  // 背包为双页轮播（item0/item1）：只取当前屏内可见页（图标/自身中心落在视口内）
  const getIt=(e)=>{ if(!e) return null; if(e.itemModeId!=null) return e; if(e.item&&e.item.itemModeId!=null) return e.item; if(e.value&&e.value.itemModeId!=null) return e.value; if(e.value&&e.value.item&&e.value.item.itemModeId!=null) return e.value.item; if(e.vo&&e.vo.itemModeId!=null) return e.vo; if(e.data&&e.data.itemModeId!=null) return e.data; return null; };
  const info = pages.map(p=>{ const arr=p.node.saveItem||[]; const ids=[]; let cnt=0; let sample=null; for(let k=0;k<arr.length;k++){ const e=arr[k]; if(e){ if(!sample){ try{ sample={keys:Object.keys(e||{}).slice(0,12), itemNull: !e.item}; }catch(err){} } const it=getIt(e); if(it){cnt++; if(ids.length<3) ids.push(it.itemModeId!=null?it.itemModeId:null);} } } return {pi:p.pi, nm:p.nm, self:p.self, i0:p.pts[0]||null, len:arr.length, filled:cnt, ids:ids, sample:sample}; });
  const onScr = (p)=>{
    const p0=p.pts[0]; const s=p.self;
    return (p0 && p0[0]>=-5 && p0[0]<=273 && p0[1]>=-5 && p0[1]<=519) || (s && s[0]>=-5 && s[0]<=273 && s[1]>=-5 && s[1]<=519);
  };
  const fillN = (p)=>{ const arr=p.node.saveItem||[]; let c=0; for(let k=0;k<arr.length;k++){ if(getIt(arr[k])) c++; } return c; };
  let curPage=null;
  for(const p of pages){ if(onScr(p) && fillN(p)>0){ curPage=p; break; } }
  if(!curPage){ for(const p of pages){ if(fillN(p)>0){ curPage=p; break; } } }
  if(!curPage){ for(const p of pages){ if(onScr(p)){ curPage=p; break; } } }
  if(!curPage){ for(const p of pages){ if(onScr(p)){ curPage=p; break; } } }
  if(!curPage && pages.length){
    pages.sort((a,b)=>{ const ax=a.self?a.self[0]:999, bx=b.self?b.self[0]:999; return Math.abs(ax-136)-Math.abs(bx-136); });
    curPage=pages[0];
  }
  if(!curPage){ return {found:true, items:[], pages:pages.length, pageNames:pages.map(p=>p.nm), pageInfo:info}; }
  out.pageNode = curPage.nm;
  out.pagePi = curPage.pi;
  out.pageInfo = info;
  const si=curPage.node.saveItem||[];
  for(let i=0;i<Math.min(si.length,35);i++){ const e=si[i]; const it=getIt(e); if(!it){ out.items.push({i:i,empty:true}); continue; } let cname=null; try{ const c=C.getItemById(it.itemModeId); if(c) cname=c.chinaname; }catch(err){} out.items.push({i:i,itemModeId:it.itemModeId,num:it.num,name:cname,xy:curPage.pts[i]||null}); }
  try{ out.curType = curPage.panel.curType; }catch(e){}
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_RING_STATE = r"""() => { try {
  const L=window.Laya, st=L.stage;
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const pt=n=>{try{const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));const sx=273/(st.width||576),sy=519/(st.height||1096);return [Math.round(p.x*sx),Math.round(p.y*sy)];}catch(e){return null;}};
  const MM=com.game.wuHun.model.HunHuanStrengthenModel.ins;
  const CFG=com.game.wuHun.model.HunHuanStrengthenCfg.ins;
  const B=com.game.bag.model.BagModel.ins, U=com.game.model.UserObj.ins, BC=com.game.bag.model.BagCfgObj.ins;
  const TW=com.utils.TableWordIndex.ins;
  const out={};
  let panel=null; const seen=new Set();
  const find=(n,d)=>{if(!n||seen.has(n)||d>20||panel)return;seen.add(n);try{if(n._uiFileName==='X5_HunHuanStrengthenPanel'&&effVis(n)){panel=n;return;}}catch(e){}let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)find(c,d+1);};
  find(st,0); out.panelVisible=!!panel;
  const cur=MM.curStrengthenHunHuan;
  if(cur && cur.item){ const item=cur.item; out.itemModeId=item.itemModeId; out.ageLimit=item.ageLimit; out.starLv=item.starLv; out.onlyId=item.onlyId; out.kongId=cur.kongId;
    try{ const scfg=CFG.getDataByAge(item.ageLimit); if(scfg){ out.soulPoint=scfg.soulPoint; out.costDefs=TW.getParseRewardObjByDefs(scfg.soulPoint,14,false); } }catch(e){ out.costErr=String(e); }
  }
  try{ out.selectRoleId=MM.selectRoleId; out.selectType=MM.selectType; out.isBatchStrengthen=MM.isBatchStrengthen; }catch(e){}
  const num=(v)=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  try{ out.resources={diamond:num(U.playerInfo._bing), gold:num(U.playerInfo._gold), coin:num(U.playerInfo._coin), soulForce:num(U.soulForce)}; }catch(e){}
  try{ if(out.costDefs){ out.costDetail=[]; for(const d of out.costDefs){ let owned=null, name=null; try{ if(d.modelId==29) owned=num(U.soulForce); else if(d.type==TW.CURRENCY) owned=num(U.playerInfo._coin); else owned=B.getItemNumByModelId(d.modelId); }catch(e){} try{ const it=BC.getItemById(d.modelId); if(it) name=it.chinaname||null; }catch(e){} out.costDetail.push({modelId:d.modelId, num:d.num, type:d.type, owned:owned, name:name}); } } }catch(e){ out.costDetailErr=String(e); }
  if(panel){
    out.ui={};
    const gt=(k)=>{ try{ const v=panel[k]; if(v===undefined) return undefined; if(v&&typeof v==='object'){ let t='',ht='',lbl=''; try{t=v.text||'';}catch(e){} try{ht=v.htmlText||'';}catch(e){} try{lbl=v.label||'';}catch(e){} return {text:String(t).slice(0,120),html:String(ht).slice(0,180),label:String(lbl),visible:v.visible,disabled:v.disabled}; } return v; }catch(e){ return undefined; } };
    for(const k of ['_nameLabel','cur_age_label','_stBoxCurAgeLabel','_stBoxNextAgeLabel','curAttrDiv0','curAttrDiv1','curAttrDiv2','upAttrDiv0','upAttrDiv1','upAttrDiv2','_consumeLabel0','_consumeLabel1','_consumeLabel2','_consumeLabel3','_maxLevelLabel']){ const v=gt(k); if(v!==undefined) out.ui[k]=v; }
    try{ const up=panel._upBtn; if(up){ out.ui.upBtn={label:String(up.label||''),visible:up.visible,disabled:up.disabled,c:pt(up)}; } }catch(e){}
    try{ const cb=panel.batchCheckBox; if(cb) out.ui.batchSelected=cb.selected; }catch(e){}
  }
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_HUNYIN_STATE = r"""() => { try {
  const DM=com.game.demonPower.DemonPowerManager.ins;
  const EC=com.game.element.model.ElementCfgObj.ins;
  const BC=com.game.bag.model.BagCfgObj.ins;
  const B=com.game.bag.model.BagModel.ins;
  const U=com.game.model.UserObj.ins;
  const num=(v)=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const out={};
  const cfgOf=(id)=>{ try{ const c=EC.getCfgById(id); if(!c) return null; let name=null,quality=null; try{ const it=BC.getItemById(c.itemId); if(it){ name=it.chinaname; quality=it.quality; } }catch(e){} return {id:c.id,itemId:c.itemId,type:c.type,level:c.level,name:name,quality:quality,swallowExp:c.swallowExp}; }catch(e){ return {err:String(e)}; } };
  try{ const items=DM.getBagItems(); out.bagLen=items.length; out.bagIds=items.slice(0,120); out.counts={}; out.cfgMap={}; for(const id of items){ const c=cfgOf(id); if(c) out.cfgMap[id]=c; const k=(c&&c.name||'?')+'#'+(c&&c.itemId)+'|t'+(c&&c.type)+'|lv'+(c&&c.level); out.counts[k]=(out.counts[k]||0)+1; } }catch(e){ out.bagErr=String(e); }
  try{ out.resolveAble=DM.getResolveAbleList(); }catch(e){}
  try{ out.resolveList=(DM.resolveList||[]).map(x=>({demonId:x.demonId,indexId:x.indexId})); }catch(e){}
  try{ out.resources={diamond:num(U.playerInfo._bing), gold:num(U.playerInfo._gold), coin:num(U.playerInfo._coin), elementExp:num(U.playerInfo._elementExp), soulForce:num(U.soulForce)}; }catch(e){}
  try{ const m={}; for(const it of (B.bagData||[])){ if(!it) continue; const id=it.itemModeId; if(id==null) continue; let nm=null; try{ const c=BC.getItemById(id); nm=c&&c.chinaname; }catch(e){} const k=(nm||'?')+'#'+id; m[k]=(m[k]||0)+(it.num||0); } out.bagCounts=m; out.bagDataLen=B.bagData.length; }catch(e){ out.bagErr2=String(e); }
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_HUNYIN_CELLS = r"""() => { try {
  const L=window.Laya, st=L.stage;
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const pt=n=>{try{const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));const sx=273/(st.width||576),sy=519/(st.height||1096);return [Math.round(p.x*sx),Math.round(p.y*sy)];}catch(e){return null;}};
  let panel=null; const seen=new Set();
  const find=(n,d)=>{if(!n||seen.has(n)||d>20||panel)return;seen.add(n);try{if(n._uiFileName==='X5_DemonPowerResolvePanel'&&effVis(n)){panel=n;return;}}catch(e){}let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)find(c,d+1);};
  find(st,0); if(!panel) return {found:false};
  const out={found:true, cells:[]};
  try{ const rb=panel.btnResolve; if(rb){ out.btnResolve={c:pt(rb),label:String(rb.label||''),disabled:rb.disabled,visible:rb.visible}; } }catch(e){}
  try{ const list=panel.itemList; const cells=list?list.cells:null; if(cells){ for(let i=0;i<cells.length;i++){ const c=cells[i]; if(!c) continue; let data=null; try{ data=c.data?{demonId:c.data.demonId,indexId:c.data.indexId}:null; }catch(e){} let isSel=null; try{ isSel=!!c.isSelect; }catch(e){} out.cells.push({i:i,data:data,c:pt(c),isSelect:isSel}); } } }catch(e){}
  try{ out.listScroll = panel.itemList && panel.itemList.scrollBar ? {value:panel.itemList.scrollBar.value, max:panel.itemList.scrollBar.max} : null; }catch(e){}
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_FUSION_STATE = r"""() => { try {
  const L=window.Laya, st=L.stage;
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const pt=n=>{try{const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));const sx=273/(st.width||576),sy=519/(st.height||1096);return [Math.round(p.x*sx),Math.round(p.y*sy)];}catch(e){return null;}};
  const notext=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(''===s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();return s;}catch(e){return '';}};
  const sink=n=>{try{const ev=n._events;if(!ev||!ev.click)return false;return true;}catch(e){return false;}};
  const C=com.game.bag.model.BagCfgObj.ins;
  let panel=null; const seen=new Set();
  const find=(n,d)=>{if(!n||seen.has(n)||d>20||panel)return;seen.add(n);try{if(n._uiFileName==='X5_FusionPropView'&&effVis(n)){panel=n;return;}}catch(e){}let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)find(c,d+1);};
  find(st,0); if(!panel) return {found:false};
  const out={found:true, cells:[], expected:null, fusionBtn:null};
  try{ const fb=panel.fusionBtn; if(fb) out.fusionBtn={c:pt(fb),label:String(fb.label||''),text:String(fb.text||''),visible:fb.visible,disabled:fb.disabled}; }catch(e){}
  const walk=(n,d)=>{ if(!n||d>16)return;
    let nm='';try{nm=n.name||'';}catch(e){}
    if(nm==='item0' && effVis(n)){
      try{ const si=n.saveItem||[]; let cb=[]; let iconIdx=[];
        const walkCell=(m,dd,path)=>{ if(!m||dd>5)return; let mn='';try{mn=m.name||'';}catch(e){} let sk='';try{sk=m.skin||m._skin||'';}catch(e){} let t=notext(m);
          if(/^icon_\d+$/.test(mn)){ const k=parseInt(mn.split('_')[1]); iconIdx[k]=pt(m); }
          if(/checkbox/i.test(String(sk)+String(mn)) || (sk&&String(sk).indexOf('check')>=0)){ const mm=/^icon_(\d+)$/.exec(path||''); if(mm) cb[parseInt(mm[1])]={c:pt(m),nm:mn,sk:sk}; }
          let ch=null;try{ch=m._childs||null;}catch(e){} if(ch)for(const x of ch)walkCell(x,dd+1,/^icon_\d+$/.test(mn)?mn:(path||''));
        };
        walkCell(n,0,'');
        for(let i=0;i<Math.min(si.length,35);i++){ const e=si[i]; if(!e){ out.cells.push({i:i,empty:true}); continue; }
          let itemModeId=null, num=null, name=null; const tryObj=(o)=>{ if(!o||typeof o!=='object')return; if(itemModeId==null&&o.itemModeId!=null)itemModeId=o.itemModeId; if(num==null&&o.num!=null)num=o.num; };
          tryObj(e); tryObj(e.item); tryObj(e.value); tryObj(e.value&&e.value.item); tryObj(e.value&&e.value.vo); tryObj(e.vo);
          try{ if(itemModeId!=null){ const c=C.getItemById(itemModeId); if(c) name=c.chinaname; } }catch(err){}
          out.cells.push({i:i,itemModeId:itemModeId,num:num,name:name,isSelect:e.isSelect,icon:iconIdx[i]||null,checkbox:cb[i]||null});
        }
      }catch(err){ out.cellErr=String(err); }
    }
    let ch=null;try{ch=n._childs||null;}catch(e){} if(ch)for(const x of ch)walk(x,d+1);
  };
  walk(panel,0);
  // expected text near bottom
  let txts=[]; const w2=(n,d)=>{ if(!n||d>16)return; if(effVis(n)){ const t=notext(n); if(t&&t.length<50&&/预计|获得|出售/.test(t)) txts.push({t:t,c:pt(n)}); } let ch=null;try{ch=n._childs||null;}catch(e){} if(ch)for(const x of ch)w2(x,d+1); };
  w2(panel,0); out.texts=txts.slice(0,10);
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_BATCH_STATE = r"""() => { try {
  const L=window.Laya, st=L.stage;
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const pt=n=>{try{const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));const sx=273/(st.width||576),sy=519/(st.height||1096);return [Math.round(p.x*sx),Math.round(p.y*sy)];}catch(e){return null;}};
  const notext=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(''===s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();return s;}catch(e){return '';}};
  const sink=n=>{try{const ev=n._events;if(!ev||!ev.click)return false;return true;}catch(e){return false;}};
  let panel=null; const seen=new Set();
  const find=(n,d)=>{if(!n||seen.has(n)||d>20||panel)return;seen.add(n);try{if(n._uiFileName==='X5_BatchUsePanel'&&effVis(n)){panel=n;return;}}catch(e){}let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)find(c,d+1);};
  find(st,0); if(!panel) return {found:false};
  const out={found:true, fields:{}, nodes:[]};
  for(const k of Object.keys(panel)){ try{ const v=panel[k]; if(v===undefined) continue; if(typeof v==='number'||typeof v==='string'||typeof v==='boolean'){ if(k.length<24) out.fields[k]=typeof v==='string'?v.slice(0,40):v; } else if(v && typeof v==='object'){ let t='';try{t=String(v.text||'').slice(0,30);}catch(e){} out.fields[k]={t:t,c:pt(v),w:Math.round(v.width||0),h:Math.round(v.height||0),visible:v.visible,value:v.value,min:v.min,max:v.max}; } }catch(e){} }
  const walk=(n,d)=>{ if(!n||d>16)return;
    if(effVis(n)){ let nm='';try{nm=n.name||'';}catch(e){} let sk='';try{sk=n.skin||n._skin||'';}catch(e){} let t=notext(n); if((nm||sk||t||sink(n)) && (n.width||0)>=8){ out.nodes.push({nm:nm,sk:sk,t:t.slice(0,30),c:pt(n),w:Math.round(n.width||0),h:Math.round(n.height||0),click:sink(n)}); } }
    let ch=null;try{ch=n._childs||null;}catch(e){} if(ch)for(const x of ch)walk(x,d+1);
  };
  walk(panel,0);
  try{
    const loc=(n,lx,ly)=>{ const p=n.localToGlobal(new L.Point(lx,ly)); return [Math.round(p.x),Math.round(p.y)]; };
    const mb=panel.moveBar, br=panel.moveBrick, add=panel.btnAdd, red=panel.btnReduce;
    out.geom={
      saveNum: (typeof panel.saveNum==='number'? panel.saveNum: null),
      barLeft: mb? loc(mb,0,(mb.height||0)/2): null,
      barRight: mb? loc(mb,mb.width||0,(mb.height||0)/2): null,
      brick: br? pt(br): null,
      btnAdd: add? pt(add): null,
      btnReduce: red? pt(red): null,
      barWidth: panel.barWidth||null
    };
  }catch(e){ out.geomErr=String(e); }
  return out;
} catch(e){ return {err:String(e)}; } }"""

async def _panels(page):
    try:
        return await page.evaluate(JS_PANELS)
    except Exception:
        return []


async def _wait_panel(page, name, timeout_s=20):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        ps = await _panels(page)
        if name in ps:
            return True, round(time.time() - t0, 2), ps
        await page.wait_for_timeout(500)
    return False, round(time.time() - t0, 2), await _panels(page)


async def _shot(page, out_dir, name):
    im = await screen.capture(page)
    screen.save_image(str(Path(out_dir) / name), im)


def _write_json(out_dir, name, data):
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    (Path(out_dir) / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


JS_UNCOVER = r"""(arg) => { try {
  const el=document.elementFromPoint(arg.x, arg.y);
  if(!el) return {ok:true, none:true};
  const tag=String(el.tagName||'').toUpperCase();
  if(tag==='CANVAS'||tag==='BODY'||tag==='HTML') return {ok:true};
  const r=el.getBoundingClientRect();
  const info={tag:tag,id:el.id||'',cls:String(el.className||'').slice(0,80),rect:[Math.round(r.x),Math.round(r.y),Math.round(r.width),Math.round(r.height)],html:String(el.outerHTML||'').slice(0,180)};
  // 仅隐藏小尺寸网页悬浮广告（如 7tu7tu 右侧红包/福利按钮），不碰大容器/游戏 canvas
  if(r.width<=130 && r.height<=170){
    let e=el; let n=0;
    while(e && e!==document.body && n<3){ const rr=e.getBoundingClientRect(); if(rr.width>130||rr.height>170) break; try{ e.style.pointerEvents='none'; e.style.visibility='hidden'; }catch(err){} e=e.parentElement; n++; }
    return {ok:true, hidden:info};
  }
  return {ok:false, blocker:info};
} catch(e){ return {ok:false, err:String(e)}; } }"""


async def _uncover_point(page, x, y, log=print):
    try:
        r = await page.evaluate(JS_UNCOVER, {"x": int(x), "y": int(y)})
        if isinstance(r, dict) and r.get("hidden"):
            log(f"[cleanup] 隐藏遮挡网页浮层 @({x},{y}): {r['hidden'].get('tag')}#{r['hidden'].get('id')} {r['hidden'].get('rect')}")
        return r
    except Exception:
        return None


async def _click_text(page, text, panel=None, log=None):
    try:
        r = await page.evaluate(JS_CLICK_TEXT, {"text": text, "panel": panel})
    except Exception:
        return None
    found = (r or {}).get("found") or []
    if not found:
        return None
    if log:
        log(f"[click-text] {text} -> {found[0]}")
    xy = found[0]["c"]
    await _uncover_point(page, xy[0], xy[1], log=log or (lambda *a: None))
    return xy


PANEL_CLOSE_XY = {
    "X5_FusionPropView": (244, 86),
    "X5_FusionView": (244, 86),
    "X5_DemonPowerResolvePanel": (245, 89),
    "X5_DemonPowerBag": (253, 36),
    "X5_DemonPowerPanel": (253, 36),
    "X5_Bag": (253, 36),
    "X5_WuHunPanel": (253, 36),
    "X5_HunHuanStrengthenPanel": (253, 36),
    # 神祇突破面板（role_up 探测入口被接管时打开；左下角返回箭头，不点突破/付费）
    "X5_GodheadLinePanel": (16, 484),
    # 斗罗之路结算面板：右侧「确认」按钮（左侧为伤害统计，不点；重复通关无奖励）
    "X5_SoulRoadResultPanel": (179, 344),
    # 海神九考结算面板：免费「离 开」按钮
    "X5_SeaGodEndPanel": (137, 345),
}


_ESCAPE_TRIED = set()
_FALLBACK_COORDS = [(253, 36), (244, 86), (16, 484), (40, 467), (31, 460), (16, 500)]


async def close_all(page, log=print, max_loops=8, allow_escape=True):
    """多策略关闭顶部面板：运行时 close 控件 → 坐标表 → Esc → 校准返回坐标轮询。"""
    tried_by_top = {}
    esc_done = {}
    for _ in range(max_loops):
        st = await page.evaluate(JS_TOP_CLOSE)
        top = st.get("top")
        if not top:
            return True, await _panels(page)
        cl = st.get("close")
        if cl and cl.get("c"):
            xy = cl["c"]
            log(f"[close] top={top} via {cl.get('nm')}/{cl.get('sk')} @{xy}")
        elif top in PANEL_CLOSE_XY:
            xy = list(PANEL_CLOSE_XY[top])
            log(f"[close] top={top} via PANEL_CLOSE_XY @{xy}")
        elif allow_escape and not esc_done.get(top):
            esc_done[top] = True
            log(f"[close] top={top} no close btn; 尝试 Esc")
            try:
                await page.keyboard.press("Escape")
            except Exception:
                pass
            await page.wait_for_timeout(700)
            continue
        else:
            n = tried_by_top.get(top, 0)
            xy = list(_FALLBACK_COORDS[n % len(_FALLBACK_COORDS)])
            tried_by_top[top] = n + 1
            log(f"[close] top={top} no close btn; 兜底返回坐标#{n + 1} @{xy}")
        await page.mouse.click(xy[0], xy[1])
        await page.wait_for_timeout(900)
    return False, await _panels(page)


JS_WEB_POPUP = r"""() => { try {
  const vis=e=>{ const st=getComputedStyle(e); const r=e.getBoundingClientRect(); return st.display!=='none'&&st.visibility!=='hidden'&&parseFloat(st.opacity||'1')>0&&r.width>0&&r.height>0; };
  const els=[...document.querySelectorAll('body *')];
  let header=null, decline=null, claim=null;
  const center=(r)=>({x:Math.round(r.x+r.width/2), y:Math.round(r.y+r.height/2), rect:[Math.round(r.x),Math.round(r.y),Math.round(r.width),Math.round(r.height)]});
  for(const e of els){
    if(!vis(e)) continue;
    const t=(e.textContent||'').trim();
    if(e.childElementCount===0 && t==='放弃福利'){ const r=e.getBoundingClientRect(); decline=center(r); }
    if(e.childElementCount===0 && t==='领取福利'){ const r=e.getBoundingClientRect(); claim=center(r); }
    if(e.childElementCount===0 && /7兔福利/.test(t) && t.length<12){ const r=e.getBoundingClientRect(); header=center(r); }
  }
  return {present: !!(header||decline), header: header, decline: decline, claim: claim};
} catch(e){ return {present:false, err:String(e)}; } }"""


async def _dismiss_web_popup(page, log=print):
    """关闭 7tu7tu 网页浮层（如「7兔福利」），只点「放弃福利」，绝不点「领取福利」。"""
    try:
        st = await page.evaluate(JS_WEB_POPUP)
    except Exception:
        return False
    if not st.get("present"):
        return False
    if st.get("decline"):
        xy = (st["decline"]["x"], st["decline"]["y"])
        log(f"[cleanup] 关闭网页浮层（放弃福利）@{xy}")
        await page.mouse.click(xy[0], xy[1])
        await page.wait_for_timeout(700)
        return True
    log(f"[cleanup] 检测到网页浮层但未找到「放弃福利」按钮: {st}")
    return False


async def _bag_has_items(page):
    try:
        pg = await page.evaluate(JS_BAG_PAGE)
    except Exception:
        return False
    for it in (pg.get("items") or []):
        if not it.get("empty") and it.get("itemModeId") is not None:
            return True
    return False


async def _wait_bag_data(page, rounds=10, interval_ms=500, need=2):
    """等待背包页数据稳定（连续 need 次读到真实道具，避免使用道具后刷新中的空占位页）。"""
    ok_streak = 0
    for i in range(rounds):
        ok = await _bag_has_items(page)
        ok_streak = ok_streak + 1 if ok else 0
        if ok_streak >= need:
            return True
        await page.wait_for_timeout(interval_ms)
    return False


async def _open_bag(page, log=print):
    await _dismiss_web_popup(page, log=log)
    if "X5_Bag" in await _panels(page):
        if await _wait_bag_data(page, rounds=2, interval_ms=300, need=2):
            return True
        # 背包开着但处于空占位刷新态：关闭后干净重开
        log("[cleanup] 背包已开但数据为空，关闭后重开")
        await close_all(page, log=log)
        await page.wait_for_timeout(900)
    await page.mouse.click(116, 499)
    ok, dt, _ = await _wait_panel(page, "X5_Bag", 15)
    log(f"[cleanup] 打开背包 ok={ok} dt={dt}s")
    if not ok:
        return False
    await page.wait_for_timeout(1000)
    if await _wait_bag_data(page, rounds=8, interval_ms=500, need=2):
        return True
    log("[cleanup] 背包数据为空，关闭后重开一次")
    await close_all(page, log=log)
    await page.wait_for_timeout(1000)
    await page.mouse.click(116, 499)
    ok2, dt2, _ = await _wait_panel(page, "X5_Bag", 12)
    await page.wait_for_timeout(1200)
    data_ok = await _wait_bag_data(page, rounds=10, interval_ms=600, need=2)
    log(f"[cleanup] 重开背包 ok={ok2} dt={dt2}s data={data_ok}")
    return ok2


async def _close_bag(page, log=print):
    ok, ps = await close_all(page, log=log)
    return ok


async def _close_popups_keep_bag(page, log=print, max_loops=6):
    """关闭背包之上的弹窗/结果面板，但保留 X5_Bag 打开（避免使用道具后重开背包出现空页）。"""
    for _ in range(max_loops):
        st = await page.evaluate(JS_TOP_CLOSE)
        top = st.get("top")
        if not top or top == "X5_Bag":
            return True
        cl = st.get("close")
        if cl and cl.get("c"):
            xy = cl["c"]
            log(f"[close-popup] top={top} via {cl.get('nm')}/{cl.get('sk')} @{xy}")
        elif top in PANEL_CLOSE_XY:
            xy = list(PANEL_CLOSE_XY[top])
        else:
            xy = [233, 147]
            log(f"[close-popup] top={top} fallback @{xy}")
        await page.mouse.click(xy[0], xy[1])
        await page.wait_for_timeout(800)
    return False


async def _swipe_bag(page, direction="left"):
    if direction == "left":
        await page.mouse.move(230, 160)
        await page.mouse.down()
        await page.mouse.move(40, 160, steps=8)
        await page.mouse.up()
    else:
        await page.mouse.move(40, 160)
        await page.mouse.down()
        await page.mouse.move(230, 160, steps=8)
        await page.mouse.up()
    await page.wait_for_timeout(900)


def _cell_xy(idx):
    return (49 + (idx % 5) * 44, 79 + (idx // 5) * 40)


def _safe_cell_xy(xy):
    """图标点击点：最右列会被 7tu7tu 右侧悬浮红包/福利按钮覆盖，左移 12px 仍落在图标内。"""
    x, y = int(xy[0]), int(xy[1])
    if x >= 210:
        x -= 12
    return x, y


JS_SAFE_POINT = r"""(arg) => { try {
  const offs = arg.offs || [[0,0],[0,10],[0,12],[0,14],[-10,10],[-10,12],[0,-10],[-8,10],[-8,-10],[-12,10],[-12,-10],[8,10],[8,-10],[-15,12],[0,-14]];
  for(const o of offs){
    const x=arg.x+o[0], y=arg.y+o[1];
    if(x<1||y<1||x>=273-1||y>=519-1) continue;
    let el=null; try{ el=document.elementFromPoint(x,y); }catch(e){ el=null; }
    const tag=el&&el.tagName?String(el.tagName).toUpperCase():'';
    if(!el || tag==='CANVAS' || tag==='BODY') return {x:x,y:y,ok:true};
  }
  return {x:arg.x,y:arg.y,ok:false};
} catch(e){ return {x:arg.x,y:arg.y,ok:false,err:String(e)}; } }"""


async def _safe_cell_point(page, xy):
    """在格子图标范围内找一个未被 DOM 浮层遮挡（elementFromPoint=CANVAS）的点击点。"""
    try:
        r = await page.evaluate(JS_SAFE_POINT, {"x": int(xy[0]), "y": int(xy[1])})
        if isinstance(r, dict) and r.get("x") is not None:
            return int(r["x"]), int(r["y"]), bool(r.get("ok"))
    except Exception:
        pass
    x, y = _safe_cell_xy(xy)
    return x, y, False


async def _find_bag_item(page, spec, log=print):
    ids = set(spec.get("ids") or [])
    names = [str(x) for x in (spec.get("names") or [])]
    excludes = [str(x) for x in (spec.get("exclude_names") or [])]

    def _excluded(nm):
        nm = str(nm or "")
        return any(x and x in nm for x in excludes)
    last_sig = None
    retry_swipe = False
    empty_wait = 0
    for sw in range(12):
        pg = await page.evaluate(JS_BAG_PAGE)
        items = pg.get("items") or []
        if (not items) or all(it.get("empty") for it in items):
            # 刷新中的空占位页：等待数据到位而不是滑动
            empty_wait += 1
            if empty_wait >= 5:
                log(f"[cleanup] 背包页连续空占位（page={pg.get('pageNode')} info={pg.get('pageInfo')}）")
                return {"found": False, "reason": "bag_empty", "swipes": sw}
            await page.wait_for_timeout(600)
            continue
        empty_wait = 0
        sig = tuple(x.get("itemModeId") for x in items[:6])
        # exact name priority, then ids, then contains
        match = None
        for it in items:
            if it.get("empty") or it.get("i", 99) >= 35:
                continue
            if is_blocked_name(it.get("name")) or _excluded(it.get("name")):
                continue
            if it.get("name") in names or it.get("itemModeId") in ids:
                match = it
                break
        if not match and not ids:
            for it in items:
                if it.get("empty") or it.get("i", 99) >= 35:
                    continue
                nm = str(it.get("name") or "")
                if is_blocked_name(nm) or _excluded(nm):
                    continue
                if any(nm and (n and (n in nm)) for n in names):
                    match = it
                    break
        if match:
            xy = tuple(match["xy"]) if match.get("xy") else _cell_xy(match["i"])
            return {"found": True, "idx": match["i"], "xy": xy, "itemModeId": match.get("itemModeId"),
                    "num": match.get("num"), "name": match.get("name"), "swipes": sw}
        if last_sig is not None and sig == last_sig and all(x is None for x in sig):
            log(f"[cleanup] 背包页无数据（page={pg.get('pageNode')} pi={pg.get('pagePi')} panels={pg.get('panelCount')} info={pg.get('pageInfo')}）")
            break
        if last_sig is not None and sig == last_sig:
            if retry_swipe:
                break
            retry_swipe = True
            # 换一个滑动起止位置重试一次（避免落在单元格/动画中）
            await page.mouse.move(215, 205)
            await page.mouse.down()
            await page.mouse.move(55, 205, steps=10)
            await page.mouse.up()
            await page.wait_for_timeout(1000)
            continue
        retry_swipe = False
        last_sig = sig
        await _swipe_bag(page, "left")
    return {"found": False, "swipes": 12, "last_page_sig": last_sig}


async def _bag_snapshot(page):
    return await page.evaluate(JS_SNAP)


async def _find_with_reopen(page, spec, log=print):
    hit = await _find_bag_item(page, spec, log=log)
    if hit.get("found"):
        return hit
    for attempt in range(2):
        await close_all(page, log=log)
        await page.wait_for_timeout(1000)
        await _open_bag(page, log)
        await _wait_bag_data(page, rounds=8, interval_ms=500, need=2)
        hit = await _find_bag_item(page, spec, log=log)
        if hit.get("found"):
            return hit
        log(f"[cleanup] 重开背包后仍未定位（attempt={attempt+1}）")
    return hit


def _vis_has_text(vis, name):
    n = _norm(name)
    if not n:
        return False
    for t in (vis or {}).get("texts") or []:
        if n in _norm(t.get("t")):
            return True
    return False


def _vis_texts(vis, limit=14):
    return [t.get("t") for t in (vis or {}).get("texts") or [] if t.get("t")][:limit]


# ────────────────────────── 1) 魂环强化一次 ──────────────────────────

async def ring_enhance_once(page, ts, out_dir, log=print, dry_run=False, one_click=None):
    """魂环强化：更多设置「只强化一次」True=强化1次；False=循环强化到顶（材料/满级拦截）。"""
    if one_click is None:
        try:
            from . import more_settings as _ms
            one_click = bool(_ms.load_settings().get("ring_enhance_once", False))
        except Exception:
            one_click = False
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {"step": "ring_enhance", "ok": False, "status": "init", "reason": ""}
    ps = await _panels(page)
    if "X5_HunHuanStrengthenPanel" not in ps:
        await page.mouse.click(75, 499)
        await page.wait_for_timeout(1200)
        ps = await _panels(page)
        if "X5_WuHunPanel" not in ps:
            # 武魂默认可停在武魂进阶 X5_WuHunAwakePanel；点底部「魂环」页签 hunHuanPanel(86,464)
            await page.mouse.click(86, 464)
            await page.wait_for_timeout(900)
        ok, dt, ps = await _wait_panel(page, "X5_WuHunPanel", 8)
        log(f"[ring] WuHunPanel ok={ok} dt={dt}s")
        if not ok:
            result.update(status="no_entry", reason="未打开 X5_WuHunPanel")
            return result
        await page.wait_for_timeout(900)
        # 新版底部页签顺序：魂环(86) / 武魂进阶(131) / 魂环强化(177) / 魂环升星(222) ...
        await page.mouse.click(177, 464)
        ok2, dt2, ps2 = await _wait_panel(page, "X5_HunHuanStrengthenPanel", 12)
        log(f"[ring] HunHuanStrengthenPanel ok={ok2} dt={dt2}s")
        if not ok2:
            result.update(status="no_panel", reason="未打开 X5_HunHuanStrengthenPanel")
            return result
        await page.wait_for_timeout(1000)
    before = await page.evaluate(JS_RING_STATE)
    _write_json(out_dir, "ring_before.json", before)
    await _shot(page, out_dir, "ring_before.png")
    log(f"[ring] before age={before.get('ageLimit')} cost={before.get('costDetail')} res={before.get('resources')}")
    if before.get("err"):
        result.update(status="read_error", reason=before.get("err"))
        return result
    cost_check = check_ring_cost(before.get("costDetail") or [], {})
    if not cost_check["ok"]:
        result.update(status="blocked", reason=cost_check["reason"], cost_check=cost_check)
        await close_all(page, log=log)
        return result
    # 用运行时的真实 owned 再校验
    need_ok = True
    lacks = []
    for d in before.get("costDetail") or []:
        if d.get("owned") is None or d.get("num") is None or d["owned"] < d["num"]:
            need_ok = False
            lacks.append(d)
    if not need_ok:
        result.update(status="insufficient", reason="强化材料/魂币不足", lacks=lacks)
        await close_all(page, log=log)
        return result
    ui = before.get("ui") or {}
    up = ui.get("upBtn") or {}
    if not before.get("panelVisible") or not before.get("ageLimit") or up.get("disabled"):
        result.update(status="precheck_failed", reason="面板/按钮/魂环状态不满足", ui=ui)
        await close_all(page, log=log)
        return result
    result["before"] = {"ageLimit": before.get("ageLimit"), "cost": before.get("costDetail"),
                        "resources": before.get("resources"), "ui": {k: ui.get(k) for k in
                        ("_nameLabel", "curAttrDiv0", "curAttrDiv1", "curAttrDiv2", "upAttrDiv0", "upAttrDiv1", "upAttrDiv2")}}
    if dry_run:
        result.update(ok=True, status="dry_run", reason="前置校验通过（未点击强化）")
        await close_all(page, log=log)
        return result
    xy = up.get("c") or [137, 409]
    log(f"[ring] click 强化 once @{xy}")
    await page.mouse.click(xy[0], xy[1])
    await page.wait_for_timeout(2800)
    try:
        from . import tasks as _tasks
        await _tasks.close_reward_popups(page, ts, max_rounds=6, log=log)
    except Exception:
        pass
    await page.wait_for_timeout(600)
    after = await page.evaluate(JS_RING_STATE)
    _write_json(out_dir, "ring_after.json", after)
    await _shot(page, out_dir, "ring_after.png")
    log(f"[ring] after age={after.get('ageLimit')} cost={after.get('costDetail')} res={after.get('resources')}")
    age_changed = (after.get("ageLimit") or 0) > (before.get("ageLimit") or 0)
    deltas = {}
    for k in ("diamond", "gold", "coin", "soulForce"):
        bv = (before.get("resources") or {}).get(k)
        av = (after.get("resources") or {}).get(k)
        if isinstance(bv, (int, float)) and isinstance(av, (int, float)):
            deltas[k] = av - bv
    cost_deltas = []
    for bd, ad in zip(before.get("costDetail") or [], after.get("costDetail") or []):
        cost_deltas.append({"modelId": bd.get("modelId"), "name": bd.get("name"),
                            "before": bd.get("owned"), "after": ad.get("owned"), "cost": bd.get("num")})
    costs_consumed = any(isinstance(cd["before"], (int, float)) and isinstance(cd["after"], (int, float)) and cd["before"] - cd["after"] > 0 for cd in cost_deltas)
    diamond_touched = bool(deltas.get("diamond")) or bool(deltas.get("gold"))
    result["after"] = {"ageLimit": after.get("ageLimit"), "cost": after.get("costDetail"),
                       "resources": after.get("resources")}
    result["deltas"] = {"resources": deltas, "cost": cost_deltas}
    result["age_changed"] = age_changed
    result["costs_consumed"] = costs_consumed
    if age_changed and costs_consumed and not diamond_touched:
        result.update(ok=True, status="executed", reason="强化 1 次成功，消耗非钻石资源，钻石/金币未变化")
    elif diamond_touched:
        result.update(status="safety_violation", reason="检测到钻石/金币变化")
    else:
        result.update(status="unverified", reason="属性或消耗变化未达预期")
    await close_all(page, log=log)
    if result.get("ok") and result.get("status") == "executed" and not one_click and not dry_run:
        rounds = [{"from": before.get("ageLimit"), "to": after.get("ageLimit")}]
        total, stop_reason = 1, "强化次数上限 50"
        for i in range(2, 51):
            r2 = await ring_enhance_once(
                page, ts, out_dir / f"round_{i}", log=log, dry_run=False, one_click=True)
            if r2.get("ok") and r2.get("status") == "executed":
                total += 1
                rounds.append({"from": ((r2.get("before") or {}).get("ageLimit")),
                               "to": ((r2.get("after") or {}).get("ageLimit"))})
                continue
            stop_reason = r2.get("status") or "stop"
            break
        result["rounds"] = rounds
        result["clicks_total"] = total
        result["stop_reason"] = stop_reason
        result["reason"] = (f"循环强化 {total} 次（更多设置 只强化一次={one_click}），"
                            f"停止原因={stop_reason}；每次均校验钻石/金币未变化")
    return result


# ────────────────────────── 2) 魂印分解一次 ──────────────────────────

async def _hunyin_deselect_others(page, target_index, log=print):
    for step in range(50):
        cur = await page.evaluate(JS_HUNYIN_CELLS)
        st = await page.evaluate(JS_HUNYIN_STATE)
        rl = st.get("resolveList") or []
        if len(rl) == 1:
            return True
        if len(rl) == 0:
            return False
        picked = None
        for cell in cur.get("cells") or []:
            d = cell.get("data") or {}
            cc = cell.get("c") or [0, 0]
            if not d:
                continue
            if not any(x.get("indexId") == d.get("indexId") for x in rl):
                continue
            if d.get("indexId") == target_index:
                continue
            if cc[1] < 145 or cc[1] > 335 or cc[0] < 20 or cc[0] > 255:
                continue
            picked = cell
            break
        if picked:
            cc = picked["c"]
            await page.mouse.click(cc[0], cc[1])
            await page.wait_for_timeout(260)
            continue
        sc0 = ((cur.get("listScroll") or {}).get("value") or 0)
        await page.mouse.move(137, 235)
        await page.mouse.wheel(0, 140)
        await page.wait_for_timeout(450)
        cur1 = await page.evaluate(JS_HUNYIN_CELLS)
        sc1 = ((cur1.get("listScroll") or {}).get("value") or 0)
        if sc1 == sc0:
            await page.mouse.wheel(0, -140)
            await page.wait_for_timeout(450)
            cur2 = await page.evaluate(JS_HUNYIN_CELLS)
            sc2 = ((cur2.get("listScroll") or {}).get("value") or 0)
            if sc2 == sc0:
                log(f"[hunyin] deselect stuck at step{step} remain={len(rl)}")
                return False
    return False


async def hunyin_decompose_once(page, ts, out_dir, log=print, dry_run=False):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {"step": "hunyin_decompose", "ok": False, "status": "init", "reason": ""}
    ps = await _panels(page)
    if "X5_DemonPowerResolvePanel" not in ps:
        await page.mouse.click(197, 500)
        await page.wait_for_timeout(1000)
        # 新版更多九宫格：魂印图标位于 (81,334)（旧版 (81,292) 已偏移）
        await page.mouse.click(81, 334)
        ok, dt, _ = await _wait_panel(page, "X5_DemonPowerPanel", 25)
        log(f"[hunyin] DemonPowerPanel ok={ok} dt={dt}s")
        if not ok:
            result.update(status="no_entry", reason="未打开 X5_DemonPowerPanel")
            return result
        await page.wait_for_timeout(600)
        await page.mouse.click(131, 464)
        okb, dtb, _ = await _wait_panel(page, "X5_DemonPowerBag", 15)
        log(f"[hunyin] DemonPowerBag ok={okb} dt={dtb}s")
        if not okb:
            result.update(status="no_panel", reason="未打开 X5_DemonPowerBag")
            return result
        await page.wait_for_timeout(900)
        xy = await _click_text(page, "分解", panel="X5_DemonPowerBag")
        if not xy:
            result.update(status="no_button", reason="未找到魂印背包分解按钮")
            return result
        await page.mouse.click(xy[0], xy[1])
        okr, dtr, _ = await _wait_panel(page, "X5_DemonPowerResolvePanel", 12)
        log(f"[hunyin] ResolvePanel ok={okr} dt={dtr}s")
        if not okr:
            result.update(status="no_panel", reason="未打开魂印分解面板")
            return result
        await page.wait_for_timeout(900)
    before = await page.evaluate(JS_HUNYIN_STATE)
    _write_json(out_dir, "hunyin_before.json", before)
    await _shot(page, out_dir, "hunyin_before.png")
    able = before.get("resolveAble") or []
    cfg_map = before.get("cfgMap") or {}
    counts = {}
    for did in before.get("bagIds") or []:
        counts[did] = counts.get(did, 0) + 1
    # cfgMap keys are ints in JS -> string keys in JSON; normalize
    cfg_norm = {}
    for k, v in cfg_map.items():
        try:
            cfg_norm[int(k)] = v
        except Exception:
            pass
    target = pick_hunyin_target(able, counts, cfg_norm)
    if not target:
        result.update(status="no_target", reason="未找到可分解的低价值重复魂印（1级且数量>=2）")
        await close_all(page, log=log)
        return result
    rl = before.get("resolveList") or []
    sel = next((x for x in rl if x.get("demonId") == target["demonId"]), None)
    result["before"] = {"bagLen": before.get("bagLen"), "elementExp": (before.get("resources") or {}).get("elementExp"),
                        "resources": before.get("resources"), "resolveCount": len(rl), "target": target,
                        "counts": before.get("counts")}
    if dry_run:
        result.update(ok=True, status="dry_run", reason="前置校验通过（未分解）")
        await close_all(page, log=log)
        return result
    if not sel:
        # 目标默认未选中：先在列表中定位并点选
        cur = await page.evaluate(JS_HUNYIN_CELLS)
        hit = None
        for cell in cur.get("cells") or []:
            d = cell.get("data") or {}
            cc = cell.get("c") or [0, 0]
            if d.get("demonId") == target["demonId"] and 145 <= cc[1] <= 335:
                hit = cell
                break
        if not hit:
            # 滚动查找
            for _ in range(6):
                await page.mouse.move(137, 235)
                await page.mouse.wheel(0, 140)
                await page.wait_for_timeout(400)
                cur = await page.evaluate(JS_HUNYIN_CELLS)
                for cell in cur.get("cells") or []:
                    d = cell.get("data") or {}
                    cc = cell.get("c") or [0, 0]
                    if d.get("demonId") == target["demonId"] and 145 <= cc[1] <= 335:
                        hit = cell
                        break
                if hit:
                    break
        if not hit:
            result.update(status="target_not_visible", reason="目标魂印未出现在可见列表")
            await close_all(page, log=log)
            return result
        await page.mouse.click(hit["c"][0], hit["c"][1])
        await page.wait_for_timeout(500)
        st = await page.evaluate(JS_HUNYIN_STATE)
        sel = next((x for x in (st.get("resolveList") or []) if x.get("demonId") == target["demonId"]), None)
        if not sel:
            result.update(status="select_failed", reason="目标魂印选中失败")
            await close_all(page, log=log)
            return result
    target_index = sel["indexId"]
    if len(rl) > 1:
        ok_sel = await _hunyin_deselect_others(page, target_index, log=log)
        st2 = await page.evaluate(JS_HUNYIN_STATE)
        rl2 = st2.get("resolveList") or []
        if (not ok_sel) or len(rl2) != 1 or rl2[0].get("indexId") != target_index:
            log("[hunyin] 首次隔离选中未成功，重试一次")
            ok_sel = await _hunyin_deselect_others(page, target_index, log=log)
            st2 = await page.evaluate(JS_HUNYIN_STATE)
            rl2 = st2.get("resolveList") or []
        await _shot(page, out_dir, "hunyin_selected_one.png")
        if not ok_sel or len(rl2) != 1 or rl2[0].get("indexId") != target_index:
            result.update(ok=True, status="skipped_isolate_failed",
                          reason="无法只保留 1 个目标魂印选中，重试后仍失败，安全中止不分解", resolveList=rl2)
            await close_all(page, log=log)
            return result
    cur = await page.evaluate(JS_HUNYIN_CELLS)
    rb = cur.get("btnResolve") or {}
    xy = rb.get("c")
    if not xy or rb.get("disabled"):
        result.update(status="no_button", reason="确认分解按钮不可用")
        await close_all(page, log=log)
        return result
    log(f"[hunyin] click 确认分解 @{xy} target={target}")
    await page.mouse.click(xy[0], xy[1])
    await page.wait_for_timeout(1500)
    ps_a = await _panels(page)
    if any(k in str(x) for x in ps_a for k in ("Alert", "CueBox", "MsgBox", "Tips", "Window")):
        await _shot(page, out_dir, "hunyin_alert.png")
        for txt in ("确定", "确认", "确认分解"):
            c2 = await _click_text(page, txt)
            if c2:
                log(f"[hunyin] click alert {txt} @{c2}")
                await page.mouse.click(c2[0], c2[1])
                await page.wait_for_timeout(1500)
                break
    await page.wait_for_timeout(1200)
    try:
        from . import tasks as _tasks
        await _tasks.close_reward_popups(page, ts, max_rounds=8, log=log)
    except Exception:
        pass
    await _shot(page, out_dir, "hunyin_after.png")
    after = await page.evaluate(JS_HUNYIN_STATE)
    _write_json(out_dir, "hunyin_after.json", after)
    log(f"[hunyin] after bagLen={after.get('bagLen')} exp={(after.get('resources') or {}).get('elementExp')}")
    bcounts = {}
    for did in before.get("bagIds") or []:
        bcounts[did] = bcounts.get(did, 0) + 1
    acounts = {}
    for did in after.get("bagIds") or []:
        acounts[did] = acounts.get(did, 0) + 1
    target_before = bcounts.get(target["demonId"], 0)
    target_after = acounts.get(target["demonId"], 0)
    bexp = (before.get("resources") or {}).get("elementExp")
    aexp = (after.get("resources") or {}).get("elementExp")
    exp_delta = (aexp - bexp) if isinstance(bexp, (int, float)) and isinstance(aexp, (int, float)) else None
    bag_len_delta = (after.get("bagLen") or 0) - (before.get("bagLen") or 0)
    res_b = before.get("resources") or {}
    res_a = after.get("resources") or {}
    diamond_changed = (res_b.get("diamond") != res_a.get("diamond")) or (res_b.get("gold") != res_a.get("gold"))
    result["after"] = {"bagLen": after.get("bagLen"), "elementExp": aexp, "resources": res_a,
                       "targetCount": target_after, "counts": after.get("counts")}
    result["deltas"] = {"bagLen": bag_len_delta, "targetCount": target_after - target_before,
                        "elementExp": exp_delta,
                        "diamond": (res_a.get("diamond") or 0) - (res_b.get("diamond") or 0),
                        "gold": (res_a.get("gold") or 0) - (res_b.get("gold") or 0),
                        "coin": (res_a.get("coin") or 0) - (res_b.get("coin") or 0)}
    if bag_len_delta == -1 and target_after == target_before - 1 and (exp_delta or 0) >= 0 and not diamond_changed:
        result.update(ok=True, status="executed",
                      reason=f"分解 {target['name']} Lv.1 x1 成功，魂印背包 {before.get('bagLen')}->{after.get('bagLen')}，魂印经验 +{exp_delta}")
    else:
        result.update(status="unverified", reason="魂印数量/经验变化未达预期")
    await close_all(page, log=log)
    return result


# ────────────────────────── 3) 背包清理单步 ──────────────────────────

async def _sell_equip(page, out_dir, log=print, dry_run=False):
    await _open_bag(page, log)
    await page.mouse.click(82, 410)
    ok, dt, ps = await _wait_panel(page, "X5_FusionView", 10)
    log(f"[cleanup:sell_equip] X5_FusionView ok={ok} dt={dt}s")
    await page.wait_for_timeout(1000)
    await _shot(page, out_dir, "sell_equip.png")
    vis = await page.evaluate(JS_VIS)
    _write_json(out_dir, "sell_equip_vis.json", vis)
    texts = [t.get("t") for t in (vis.get("texts") or [])]
    empty = any("暂时没有装备可出售" in (t or "") for t in texts)
    res = {"label": "出售装备", "kind": "sell_equip", "ok": True,
           "status": "no_items" if empty else "probe_only",
           "reason": "无装备可出售（已实机校验空列表，无变更）" if empty else "检测到可出售装备，未自动确认出售",
           "texts": [t for t in texts if t and ("暂" in t or "预计" in t or "出售" in t or "获得" in t)][:8]}
    await close_all(page, log=log)
    return res


async def _sell_props(page, out_dir, log=print, dry_run=False):
    res = {"label": "出售道具", "kind": "sell_props", "ok": False, "status": "init"}
    before = await _bag_snapshot(page)
    await _open_bag(page, log)
    await page.mouse.click(191, 410)
    ok, dt, ps = await _wait_panel(page, "X5_FusionPropView", 10)
    log(f"[cleanup:sell_props] X5_FusionPropView ok={ok} dt={dt}s")
    if not ok:
        res.update(status="no_panel", reason="未打开出售道具面板")
        await close_all(page, log=log)
        return res
    await page.wait_for_timeout(1000)
    fs = await page.evaluate(JS_FUSION_STATE)
    _write_json(out_dir, "sell_props_state.json", fs)
    await _shot(page, out_dir, "sell_props_before.png")
    cells = [c for c in (fs.get("cells") or []) if not c.get("empty") and c.get("checkbox") and not is_blocked_name(c.get("name"))]
    if not cells:
        texts = [t.get("t") for t in (fs.get("texts") or []) if t.get("t")]
        empty = any("暂时没有道具可出售" in t for t in texts)
        if empty:
            res.update(ok=True, status="no_items",
                       reason="无道具可出售（面板提示“暂时没有道具可出售”，无变更）",
                       texts=[t for t in texts if "暂" in t or "预计" in t][:4])
        else:
            res.update(status="no_items", reason="未发现可出售道具或未定位到勾选框", state=fs.get("cells"))
        await close_all(page, log=log)
        return res
    # 选低价值：优先单位售价低且数量少（总价值低）
    def score(c):
        cfg = (before.get("cfg") or {}).get(str(c.get("itemModeId"))) or {}
        sp = cfg.get("sellPrice") or 0
        return (sp * (c.get("num") or 1), c.get("itemModeId") or 0)
    cells.sort(key=score)
    pick = cells[0]
    res["pick"] = pick
    res["before"] = {"coin": before.get("coin"), "gold": before.get("gold"), "diamond": before.get("diamond"),
                     "count": (before.get("counts") or {}).get(str(pick.get("itemModeId")))}
    if dry_run:
        res.update(ok=True, status="dry_run", reason="前置校验通过（未点击勾选/出售）")
        await close_all(page, log=log)
        return res
    cb = pick["checkbox"]["c"]
    already_sel = bool(pick.get("isSelect"))
    if already_sel:
        log(f"[cleanup:sell_props] {pick.get('name')} 已预选中，跳过勾选点击避免反选")
    else:
        log(f"[cleanup:sell_props] select {pick.get('name')} id={pick.get('itemModeId')} checkbox@{cb}")
        await page.mouse.click(cb[0], cb[1])
    await page.wait_for_timeout(800)
    fs2 = await page.evaluate(JS_FUSION_STATE)
    vis2 = await page.evaluate(JS_VIS)
    _write_json(out_dir, "sell_props_selected.json", {"state": fs2, "vis": vis2})
    await _shot(page, out_dir, "sell_props_selected.png")
    exp_texts = [t.get("t") for t in (vis2.get("texts") or []) if "预计" in (t.get("t") or "") or "获得" in (t.get("t") or "")]
    # 验证选中生效：同一格 isSelect 或 预计获得>0
    sel_ok = False
    for c in fs2.get("cells") or []:
        if c.get("i") == pick.get("i") and c.get("isSelect"):
            sel_ok = True
    sel_state = [c.get("isSelect") for c in (fs2.get("cells") or []) if c.get("i") == pick.get("i")]
    log(f"[cleanup:sell_props] after select isSelect={sel_state} expected={exp_texts} already_sel={already_sel}")
    if not sel_ok:
        res.update(status="select_failed", reason="勾选未生效，已中止不出售", expected=exp_texts)
        await close_all(page, log=log)
        return res
    fb = fs2.get("fusionBtn") or {}
    xy = fb.get("c") or [205, 405]
    log(f"[cleanup:sell_props] click 一键出售 @{xy}")
    await page.mouse.click(xy[0], xy[1])
    await page.wait_for_timeout(1200)
    v3 = await page.evaluate(JS_VIS)
    _write_json(out_dir, "sell_props_confirm_vis.json", v3)
    await _shot(page, out_dir, "sell_props_confirm.png")
    for txt in ("确定", "确认", "出售"):
        c2 = await _click_text(page, txt)
        if c2:
            log(f"[cleanup:sell_props] click confirm {txt} @{c2}")
            await page.mouse.click(c2[0], c2[1])
            await page.wait_for_timeout(1500)
            break
    await page.wait_for_timeout(1200)
    await _shot(page, out_dir, "sell_props_after.png")
    await close_all(page, log=log)
    after = await _bag_snapshot(page)
    _write_json(out_dir, "sell_props_after.json", after)
    mid = str(pick.get("itemModeId"))
    cb_cnt = (before.get("counts") or {}).get(mid, 0)
    ca_cnt = (after.get("counts") or {}).get(mid, 0)
    coin_delta = (after.get("coin") or 0) - (before.get("coin") or 0)
    gold_delta = (after.get("gold") or 0) - (before.get("gold") or 0)
    res["after"] = {"coin": after.get("coin"), "gold": after.get("gold"), "count": ca_cnt}
    res["deltas"] = {"count": ca_cnt - cb_cnt, "coin": coin_delta, "gold": gold_delta}
    if ca_cnt < cb_cnt and coin_delta > 0 and gold_delta == 0:
        res.update(ok=True, status="executed", reason=f"出售 {pick.get('name')} x{cb_cnt - ca_cnt}，获得魂币 +{coin_delta}")
    else:
        res.update(status="unverified", reason="数量或魂币变化未达预期")
    return res


async def _set_batch_one(page, log=print, out_dir=None):
    """把批量使用数量滑块置为 1 并返回是否成功（读面板 saveNum/batchNum，不读图标堆叠数）。"""
    async def _state():
        st = await page.evaluate(JS_BATCH_STATE)
        f = st.get("fields") or {}
        g = st.get("geom") or {}
        q = g.get("saveNum")
        if q is None:
            q = f.get("saveNum") if isinstance(f.get("saveNum"), (int, float)) else None
        if q is None:
            bn = f.get("batchNum")
            if isinstance(bn, dict) and str(bn.get("t") or "").isdigit():
                q = int(bn["t"])
        return st, (int(q) if isinstance(q, (int, float)) else None), g

    st, qty, geom = await _state()
    if out_dir is not None:
        _write_json(out_dir, "batch_state_debug.json", st)
    log(f"[cleanup:use] batch qty before={qty} geom={geom}")
    if qty == 1:
        return True

    async def _drag_to(tx, ty, x0, y0):
        await page.mouse.move(x0, y0)
        await page.wait_for_timeout(120)
        await page.mouse.down()
        await page.wait_for_timeout(120)
        steps = 24
        for k in range(1, steps + 1):
            await page.mouse.move(x0 + (tx - x0) * k / steps, y0 + (ty - y0) * k / steps)
            await page.wait_for_timeout(18)
        await page.mouse.up()
        await page.wait_for_timeout(600)
        st2, q2, g2 = await _state()
        log(f"[cleanup:use] drag ({x0},{y0})->({tx},{ty}) saveNum={q2}")
        return st2, q2, g2

    async def _click_node(xy, label):
        if not xy:
            return
        await page.mouse.click(xy[0], xy[1])
        await page.wait_for_timeout(260)
        log(f"[cleanup:use] click {label} @{xy}")

    brick = geom.get("brick") or [175, 254]
    bar_left = (geom.get("barLeft") or [96, 254])
    # 拖动滑块到滑条左端；Laya showMove 用 s=clamp(mouseX-moveBar.x,0,barWidth-2)，左端得到 1 或 0
    for tx in (bar_left[0] + 2, bar_left[0], brick[0] - 20, brick[0] - 40):
        st, q, geom = await _drag_to(tx, brick[1], brick[0], brick[1])
        if q == 1:
            return True
        if q == 0:
            await _click_node((geom.get("btnAdd") or [186, 253]), "plus")
            st2, q2, g2 = await _state()
            log(f"[cleanup:use] after plus saveNum={q2}")
            if q2 == 1:
                return True
        if q is not None and 1 < q <= 8:
            for _ in range(q - 1):
                await _click_node((geom.get("btnReduce") or [86, 253]), "minus")
            st2, q2, g2 = await _state()
            log(f"[cleanup:use] after minus x{q-1} saveNum={q2}")
            if q2 == 1:
                return True
    # 最后兜底：单击减号逐步减到 1（若此前减号有效）
    st, q, geom = await _state()
    if q is not None and 1 < q <= 40:
        for i in range(q - 1):
            await _click_node((geom.get("btnReduce") or [86, 253]), "minus")
        st2, q2, g2 = await _state()
        log(f"[cleanup:use] minus loop end saveNum={q2}")
        if q2 == 1:
            return True
    return False


async def _use_item(page, label, spec, out_dir, log=print, dry_run=False):
    res = {"label": label, "kind": "use_item", "ok": False, "status": "init"}
    before = await _bag_snapshot(page)
    await _open_bag(page, log)
    hit = await _find_with_reopen(page, spec, log=log)
    log(f"[cleanup:use] locate {label}: {hit}")
    if not hit.get("found"):
        if hit.get("reason") == "bag_empty":
            res.update(ok=True, status="absent", reason="背包页持续空占位（使用道具后刷新异常），未定位未操作")
        else:
            res.update(ok=True, status="absent", reason="当前背包未找到该道具")
        await close_all(page, log=log)
        return res
    if is_blocked_name(hit.get("name")):
        res.update(ok=True, status="blocked_paid", reason="道具名含禁词，拒绝使用")
        await close_all(page, log=log)
        return res
    res["item"] = hit
    res["before"] = {"count": (before.get("counts") or {}).get(str(hit.get("itemModeId"))),
                     "resources": before.get("resources"), "soulForce": before.get("soulForce")}
    if dry_run:
        res.update(ok=True, status="dry_run", reason="前置校验通过（未点击使用）")
        await close_all(page, log=log)
        return res
    await _dismiss_web_popup(page, log=log)
    await _uncover_point(page, int(hit["xy"][0]), int(hit["xy"][1]), log=log)
    cx, cy, free = await _safe_cell_point(page, hit["xy"])
    if not free:
        await _dismiss_web_popup(page, log=log)
        await _uncover_point(page, int(hit["xy"][0]), int(hit["xy"][1]), log=log)
        cx, cy, free = await _safe_cell_point(page, hit["xy"])
    if not free:
        res.update(status="cell_blocked", reason="目标格子被网页浮层遮挡，已中止不点击")
        await close_all(page, log=log)
        return res
    log(f"[cleanup:use] click cell @({cx},{cy})")
    await page.mouse.click(cx, cy)
    await page.wait_for_timeout(1100)
    await _shot(page, out_dir, "tips.png")
    tips = await page.evaluate(JS_VIS)
    _write_json(out_dir, "tips_vis.json", tips)
    if not _vis_has_text(tips, hit.get("name")):
        if await _dismiss_web_popup(page, log=log):
            # 网页浮层拦截了点击：关闭后重试一次同一格
            await page.wait_for_timeout(500)
            cx2, cy2, free2 = await _safe_cell_point(page, hit["xy"])
            await page.mouse.click(cx2, cy2)
            await page.wait_for_timeout(1100)
            await _shot(page, out_dir, "tips.png")
            tips = await page.evaluate(JS_VIS)
            _write_json(out_dir, "tips_vis.json", tips)
    if not _vis_has_text(tips, hit.get("name")):
        res.update(status="tips_mismatch", reason=f"点击后详情未显示目标道具「{hit.get('name')}」，已中止不操作",
                   click=[cx, cy], tips=_vis_texts(tips))
        await close_all(page, log=log)
        return res
    use_xy = await _click_text(page, "使用", log=log)
    if not use_xy:
        res.update(status="no_use_button", reason="道具详情无「使用」按钮（可能不可使用）")
        await close_all(page, log=log)
        return res
    txts = [t.get("t") or "" for t in (tips.get("texts") or [])]
    joined = " ".join(txts)
    if any(k in joined for k in ("选择宝箱", "可从下列道具中选择", "任选")):
        res.update(ok=True, status="skipped_choice_box", reason="选择类宝箱（需自选奖励），按安全边界跳过不使用")
        await close_all(page, log=log)
        return res
    if any(k in joined for k in ("VIP", "成为VIP后可使用", "VIP经验", "再充值")):
        res.update(ok=True, status="skipped_vip_paid", reason="VIP/充值类道具，按付费边界跳过不使用")
        await close_all(page, log=log)
        return res
    await page.mouse.click(use_xy[0], use_xy[1])
    await page.wait_for_timeout(1200)
    ps = await _panels(page)
    if any(p in ps for p in ("X5_UseWishful", "X5_Vip")):
        res.update(ok=True, status="skipped_choice_box" if "X5_UseWishful" in ps else "skipped_vip_paid",
                   reason=f"点击后打开 {'/'.join(p for p in ps if p in ('X5_UseWishful', 'X5_Vip'))}，按边界跳过不选择/不充值")
        await close_all(page, log=log)
        return res
    if "X5_BatchUsePanel" in ps:
        await _shot(page, out_dir, "batch_dialog.png")
        ok1 = await _set_batch_one(page, log=log, out_dir=out_dir)
        if not ok1:
            res.update(status="batch_set_failed", reason="无法把批量使用数量设为 1")
            await close_all(page, log=log)
            return res
        await page.wait_for_timeout(300)
        use2 = await _click_text(page, "使用", panel="X5_BatchUsePanel", log=log)
        if not use2:
            res.update(status="no_confirm_button", reason="批量使用面板未找到确认使用按钮")
            await close_all(page, log=log)
            return res
        log(f"[cleanup:use] click batch 使用 @{use2}")
        await page.mouse.click(use2[0], use2[1])
        await page.wait_for_timeout(1600)
    else:
        # 直接使用/开启
        await page.wait_for_timeout(900)
    # 处理后续弹窗：选择/奖励/确定
    handled = False
    prev_state = None
    for round_i in range(5):
        ps = await _panels(page)
        vis = await page.evaluate(JS_VIS)
        _write_json(out_dir, f"after_use_r{round_i}_vis.json", vis)
        await _shot(page, out_dir, f"after_use_r{round_i}.png")
        texts = [t.get("t") for t in (vis.get("texts") or []) if t.get("t")]
        log(f"[cleanup:use] r{round_i} panels={ps} texts={texts[:12]}")
        cur_state = (tuple(ps), tuple(texts[:16]))
        if round_i > 0 and cur_state == prev_state:
            log("[cleanup:use] 界面无变化，停止重复点击")
            break
        prev_state = cur_state
        cfg = effective_cleanup_config()
        choice = cfg.get("material_gift_choice")
        # 选择类弹窗：尝试按配置选择（如 魔晶）
        if choice and any(choice in (t or "") for t in texts):
            cc = await _click_text(page, choice)
            if cc:
                log(f"[cleanup:use] choose {choice} @{cc}")
                await page.mouse.click(cc[0], cc[1])
                await page.wait_for_timeout(1000)
                handled = True
                continue
        # 普通确认弹窗
        for txt in ("确定", "确认", "使用", "领取", "开启"):
            c2 = await _click_text(page, txt, log=log)
            if c2:
                log(f"[cleanup:use] click {txt} @{c2}")
                await page.mouse.click(c2[0], c2[1])
                await page.wait_for_timeout(1400)
                handled = True
                break
        else:
            break
    # 关闭可能残留的普通弹窗（不点使用/购买）
    try:
        from . import tasks as _tasks
        await _tasks.close_reward_popups(page, None, max_rounds=4, log=log)
    except Exception:
        pass
    await _close_popups_keep_bag(page, log=log)
    after = await _bag_snapshot(page)
    _write_json(out_dir, "after.json", after)
    mid = str(hit.get("itemModeId"))
    cb = (before.get("counts") or {}).get(mid, 0)
    ca = (after.get("counts") or {}).get(mid, 0)
    added = {}
    for k, v in (after.get("counts") or {}).items():
        d = v - ((before.get("counts") or {}).get(k, 0))
        if d:
            added[k] = {"name": (after.get("cfg") or {}).get(k, {}).get("name"), "delta": d}
    res["after"] = {"count": ca, "resources": after.get("resources"), "soulForce": after.get("soulForce")}
    res["deltas"] = {"count": ca - cb, "resources": {k: (after.get("resources") or {}).get(k, 0) - (before.get("resources") or {}).get(k, 0)
                                                    for k in ("diamond", "gold", "coin", "elementExp", "contribution", "exp", "level")},
                     "bag": added}
    gold_delta = res["deltas"]["resources"].get("gold", 0)
    diamond_delta = res["deltas"]["resources"].get("diamond", 0)
    if ca == cb - 1 and diamond_delta == 0 and gold_delta == 0:
        res.update(ok=True, status="executed",
                   reason=f"使用 {hit.get('name')} x1，数量 {cb}->{ca}，产物 {list(added.keys())[:4]}")
    elif ca == cb and not handled:
        res.update(status="unverified", reason="数量未变化且未捕获确认弹窗")
    else:
        res.update(status="unverified", reason="使用后数量/货币变化需复核")
    await close_all(page, log=log)
    await page.wait_for_timeout(900)
    return res


async def _warehouse_item(page, label, spec, out_dir, log=print, dry_run=False):
    res = {"label": label, "kind": "warehouse_item", "ok": False, "status": "init"}
    before = await _bag_snapshot(page)
    await _open_bag(page, log)
    hit = await _find_with_reopen(page, spec, log=log)
    log(f"[cleanup:wh] locate {label}: {hit}")
    if not hit.get("found"):
        if hit.get("reason") == "bag_empty":
            res.update(ok=True, status="absent", reason="背包页持续空占位（使用道具后刷新异常），未定位未操作")
        else:
            res.update(ok=True, status="absent", reason="当前背包未找到该道具")
        await close_all(page, log=log)
        return res
    mid = str(hit.get("itemModeId"))
    res["item"] = hit
    res["before"] = {"count": (before.get("counts") or {}).get(mid)}
    if dry_run:
        res.update(ok=True, status="dry_run", reason="前置校验通过（未点击放入仓库）")
        await close_all(page, log=log)
        return res
    await _dismiss_web_popup(page, log=log)
    await _uncover_point(page, int(hit["xy"][0]), int(hit["xy"][1]), log=log)
    cx, cy, free = await _safe_cell_point(page, hit["xy"])
    if not free:
        await _dismiss_web_popup(page, log=log)
        await _uncover_point(page, int(hit["xy"][0]), int(hit["xy"][1]), log=log)
        cx, cy, free = await _safe_cell_point(page, hit["xy"])
    if not free:
        res.update(status="cell_blocked", reason="目标格子被网页浮层遮挡，已中止不点击")
        await close_all(page, log=log)
        return res
    log(f"[cleanup:wh] click cell @({cx},{cy})")
    await page.mouse.click(cx, cy)
    await page.wait_for_timeout(1100)
    await _shot(page, out_dir, "tips.png")
    tips = await page.evaluate(JS_VIS)
    _write_json(out_dir, "tips_vis.json", tips)
    if not _vis_has_text(tips, hit.get("name")):
        if await _dismiss_web_popup(page, log=log):
            await page.wait_for_timeout(500)
            cx2, cy2, free2 = await _safe_cell_point(page, hit["xy"])
            await page.mouse.click(cx2, cy2)
            await page.wait_for_timeout(1100)
            await _shot(page, out_dir, "tips.png")
            tips = await page.evaluate(JS_VIS)
            _write_json(out_dir, "tips_vis.json", tips)
    if not _vis_has_text(tips, hit.get("name")):
        res.update(status="tips_mismatch", reason=f"点击后详情未显示目标道具「{hit.get('name')}」，已中止不操作",
                   click=[cx, cy], tips=_vis_texts(tips))
        await close_all(page, log=log)
        return res
    wh_xy = await _click_text(page, "放入仓库", log=log)
    if not wh_xy:
        res.update(status="no_button", reason="道具详情无「放入仓库」按钮")
        await close_all(page, log=log)
        return res
    log(f"[cleanup:wh] click 放入仓库 @{wh_xy}")
    await page.mouse.click(wh_xy[0], wh_xy[1])
    await page.wait_for_timeout(1300)
    vis2 = await page.evaluate(JS_VIS)
    _write_json(out_dir, "after_vis.json", vis2)
    await _shot(page, out_dir, "after.png")
    for txt in ("确定", "确认"):
        c2 = await _click_text(page, txt)
        if c2:
            await page.mouse.click(c2[0], c2[1])
            await page.wait_for_timeout(1200)
            break
    await _close_popups_keep_bag(page, log=log)
    after = await _bag_snapshot(page)
    _write_json(out_dir, "after.json", after)
    cb = (before.get("counts") or {}).get(mid, 0)
    ca = (after.get("counts") or {}).get(mid, 0)
    res["after"] = {"count": ca, "resources": after.get("resources")}
    res["deltas"] = {"count": ca - cb,
                     "gold": (after.get("gold") or 0) - (before.get("gold") or 0),
                     "diamond": (after.get("diamond") or 0) - (before.get("diamond") or 0)}
    gold_delta = res["deltas"]["gold"]
    diamond_delta = res["deltas"]["diamond"]
    if ca < cb and diamond_delta == 0 and gold_delta == 0:
        moved = cb - ca
        res.update(ok=True, status="executed",
                   reason=f"放入仓库 {hit.get('name')} x{moved}（整组移入仓库），背包数量 {cb}->{ca}，钻石/金币未变")
    else:
        res.update(status="unverified", reason="背包数量未减少或货币变化异常")
    await close_all(page, log=log)
    await page.wait_for_timeout(900)
    return res


async def _sell_props_simple(page, out_dir, log=print, dry_run=False):
    # 占位避免重复定义困惑（实际使用上面的 _sell_props）
    return await _sell_props(page, out_dir, log=log, dry_run=dry_run)


async def backpack_cleanup_step(page, ts, out_dir, label, log=print, dry_run=False):
    out_dir = Path(out_dir) / re.sub(r"[^\w\u4e00-\u9fff]+", "_", label)
    out_dir.mkdir(parents=True, exist_ok=True)
    cls = classify_cleanup_label(label)
    kind = cls.get("kind")
    if kind == "blocked_paid":
        log(f"[cleanup] {label}: 拒绝（{cls.get('reason')}）")
        return {"label": label, "kind": kind, "ok": True, "status": "blocked_paid", "reason": cls.get("reason")}
    if kind == "unknown":
        return {"label": label, "kind": kind, "ok": True, "status": "unknown", "reason": cls.get("reason")}
    if kind == "sell_equip":
        return await _sell_equip(page, out_dir, log=log, dry_run=dry_run)
    if kind == "sell_props":
        return await _sell_props(page, out_dir, log=log, dry_run=dry_run)
    if kind == "use_item":
        return await _use_item(page, label, cls, out_dir, log=log, dry_run=dry_run)
    if kind == "warehouse_item":
        return await _warehouse_item(page, label, cls, out_dir, log=log, dry_run=dry_run)
    if kind == "warehouse_equip":
        return {"label": label, "kind": kind, "ok": True, "status": "absent", "reason": "装备入库需按装备实例选择，当前未定位可入库装备"}
    return {"label": label, "kind": kind, "ok": True, "status": "unhandled", "reason": "未实现"}


async def backpack_cleanup(page, ts, out_dir, log=print, dry_run=False, only=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    plan = build_cleanup_plan()
    results = []
    for item in plan:
        lb = item["label"]
        if only and lb not in only:
            continue
        try:
            r = await backpack_cleanup_step(page, ts, out_dir, lb, log=log, dry_run=dry_run)
        except Exception as e:
            r = {"label": lb, "kind": item["kind"], "ok": False, "status": "error", "reason": f"{type(e).__name__}: {e}"}
        results.append(r)
        _write_json(out_dir, f"result_{re.sub(r'[^\w\u4e00-\u9fff]+', '_', lb)}.json", r)
        log(f"[cleanup] {lb} -> {r.get('status')} ok={r.get('ok')} {r.get('reason','')}")
    nonfail = ("executed", "absent", "blocked_paid", "dry_run", "no_items",
               "probe_only", "skipped_choice_box", "skipped_vip_paid")
    summary = {"total": len(results),
               "executed": sum(1 for r in results if r.get("status") == "executed"),
               "absent": sum(1 for r in results if r.get("status") == "absent"),
               "blocked": sum(1 for r in results if r.get("status") == "blocked_paid"),
               "dry_run": sum(1 for r in results if r.get("status") == "dry_run"),
               "no_items": sum(1 for r in results if r.get("status") == "no_items"),
               "skipped": sum(1 for r in results if r.get("status") in ("skipped_choice_box", "skipped_vip_paid")),
               "probe_only": sum(1 for r in results if r.get("status") == "probe_only"),
               "other": sum(1 for r in results if r.get("status") not in nonfail),
               "results": results}
    _write_json(out_dir, "summary.json", summary)
    try:
        await close_all(page, log=log)
    except Exception:
        pass
    return summary


# ────────────────────────── 自检纯逻辑 ──────────────────────────

def self_test():
    details = []
    labels = read_cleanup_labels()
    assert len(labels) == 20, f"backpack_cleanup_checked 应为 20 项，实际 {len(labels)}"
    details.append(f"config backpack_cleanup_checked 共 {len(labels)} 项")
    plan = build_cleanup_plan(labels)
    assert len(plan) == 20
    kinds = {p["label"]: p["kind"] for p in plan}
    assert kinds["20钻石使用"] == "blocked_paid"
    assert kinds["出售装备"] == "sell_equip" and kinds["出售道具"] == "sell_props"
    for blocked in ("20钻石使用", "购买礼包", "钻石使用", "复活"):
        assert classify_cleanup_label(blocked)["kind"] == "blocked_paid", blocked
    details.append("20 项均已映射；钻石/购买/复活类拒绝")
    # 魂环消耗不是钻石
    ok = check_ring_cost([{"modelId": 29, "num": 707, "type": 0}, {"modelId": 509, "num": 4, "type": 0}],
                         {"29": "魂环碎片", "509": "万年兽魂"})
    assert ok["ok"] and not ok["diamond"], ok
    bad = check_ring_cost([{"modelId": 2, "num": 10, "type": 0, "name": "钻石"}])
    assert not bad["ok"] and bad["diamond"]
    details.append("魂环强化消耗校验：魂环碎片/万年兽魂放行，含钻石拒绝")
    # 魂印目标：1级、重复>=2、经验最低
    cfg = {1: {"level": 1, "swallowExp": 100, "name": "A"},
           2: {"level": 1, "swallowExp": 50, "name": "B"},
           3: {"level": 2, "swallowExp": 10, "name": "C"},
           4: {"level": 1, "swallowExp": 10, "name": "D"}}
    t = pick_hunyin_target([1, 2, 3, 4], {1: 2, 2: 3, 3: 5, 4: 1}, cfg)
    assert t and t["demonId"] == 2, t
    details.append("魂印分解目标选择：1级、数量>=2、经验产出最低")
    # 背包网格坐标范围
    for i in (0, 4, 5, 24):
        x, y = _cell_xy(i)
        assert 0 < x <= 273 and 0 < y <= 519
    for xy in ((75, 499), (131, 464), (196, 500), (81, 292), (191, 410), (137, 409)):
        assert 0 <= xy[0] <= 273 and 0 <= xy[1] <= 519
    details.append("背包网格与关键入口坐标均在 273×519 内")
    return True, details
