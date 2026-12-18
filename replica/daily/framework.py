"""通用运行时执行框架。

目标（docs/13 路线）：
  1. 通过只读 Laya 运行时树按「标题」定位任务行/控件，不依赖写死坐标（列表重排后仍可用）；
  2. 点击前校验视图、标题、按钮文本、可见/可点状态与坐标范围；
  3. 点击后截图留证，并用运行时状态/行变化验证结果；
  4. 预检失败可重试，失败时不盲点其他位置；全程支持 dry_run；
  5. 安全边界：免费领取默认可执行；购买/钻石/支付/消耗类能力可定位但默认禁用，需显式开启。

已接入：
  - 每日必做「领取」行（示例：每日登录、魂兽森林、特训、世界首领）；
  - 活动福利 → 签到页当日签到格（第 N 天高亮格）。
"""
import asyncio
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from . import screen
from .config import load_config

# ────────────────────────── 运行时只读 JS ──────────────────────────

JS_PANELS = r"""() => { try {
  const L=window.Laya; if(!L||!L.stage) return ['NO_LAYA'];
  const seen=new Set(); const names=[];
  const walk=(n,d)=>{ if(!n||seen.has(n)||d>16)return; seen.add(n);
    try{ const f=n._uiFileName||''; if(f&&n.visible) names.push(f); }catch(e){}
    let ch=null; try{ ch=n._childs||null; }catch(e){}
    if(ch) for(const c of ch) walk(c,d+1);
  };
  walk(L.stage,0); return names;
} catch(e) { return ['ERR:'+e]; } }"""

JS_TREE = r"""(target) => { try {
  const L=window.Laya; if(!L||!L.stage) return null;
  const seen=new Set(); let panel=null;
  const find=(n,d)=>{ if(!n||seen.has(n)||d>18||panel)return; seen.add(n);
    try{ if(n._uiFileName===target&&n.visible) panel=n; }catch(e){}
    let ch=null; try{ ch=n._childs||null; }catch(e){}
    if(ch) for(const c of ch) find(c,d+1);
  };
  find(L.stage,0);
  if(!panel) return null;
  const stage=L.stage;
  const sx=(window.innerWidth||273)/(stage.width||576);
  const sy=(window.innerHeight||519)/(stage.height||1096);
  const pt=(n,ox,oy)=>{ try{
    const p=n.localToGlobal(new Laya.Point(ox,oy));
    return [Math.round(p.x*sx), Math.round(p.y*sy)];
  }catch(e){ return null; } };
  const nodes=[];
  const walk=(n,d,path)=>{
    if(!n||d>28) return;
    let name=''; try{ name=n.name||''; }catch(e){}
    let uf=''; try{ uf=n._uiFileName||''; }catch(e){}
    let t=null; try{ if(typeof n.text==='string'&&n.text.trim()) t=n.text.trim().slice(0,120); }catch(e){}
    let vis=true; try{ if(n.visible===false) vis=false; }catch(e){}
    let me=null; try{ if(typeof n.mouseEnabled==='boolean') me=n.mouseEnabled; }catch(e){}
    let gray=null; try{ if(typeof n.gray==='boolean') gray=n.gray; }catch(e){}
    let disabled=null; try{ if(typeof n.disabled==='boolean') disabled=n.disabled; }catch(e){}
    const p=path?path+'/'+(name||'?'):(name||uf||'?');
    const c=pt(n,(n.width||0)/2,(n.height||0)/2);
    const tl=pt(n,0,0); const br=pt(n,n.width||0,n.height||0);
    if(t||name||uf||me===true){
      nodes.push({path:p,depth:d,name:name,uf:uf,text:t,vis:vis,me:me,gray:gray,disabled:disabled,
        x:c?c[0]:null,y:c?c[1]:null,lx:tl?tl[0]:null,ty:tl?tl[1]:null,r:br?br[0]:null,b:br?br[1]:null});
    }
    let ch=null; try{ ch=n._childs||null; }catch(e){}
    if(ch) for(const x of ch) walk(x,d+1,p);
  };
  walk(panel,0,'');
  return {panel:target, scale:sx, nodes:nodes};
} catch(e) { return {err:String(e)}; } }"""

JS_SIGN_STATE = r"""() => { try {
  const L=window.Laya; if(!L||!L.stage) return null;
  const seen=new Set(); let panel=null;
  const find=(n,d)=>{ if(!n||seen.has(n)||d>18||panel)return; seen.add(n);
    try{ if(n._uiFileName==='X5_SignView'&&n.visible) panel=n; }catch(e){}
    let ch=null; try{ ch=n._childs||null; }catch(e){}
    if(ch) for(const c of ch) find(c,d+1);
  };
  find(L.stage,0);
  if(!panel) return null;
  const stage=L.stage;
  const sx=(window.innerWidth||273)/(stage.width||576);
  const sy=(window.innerHeight||519)/(stage.height||1096);
  const pt=(n,ox,oy)=>{ try{ const p=n.localToGlobal(new Laya.Point(ox,oy)); return [Math.round(p.x*sx),Math.round(p.y*sy)]; }catch(e){ return null; } };
  const sd=panel.curSignData||{};
  const nodeText=(n)=>{ try{ return (typeof n.text==='string'?n.text.trim():''); }catch(e){ return ''; } };
  const signClickSrc=(n)=>{
    try{
      const ev=n._events; if(!ev||!ev.click) return null;
      const arr=ev.click;
      if(Array.isArray(arr)){
        for(const it of arr){
          let fn=null;
          if(typeof it==='function') fn=it;
          else if(it&&typeof it==='object') fn=it.listener||it.method||it.handler||it.fn||(typeof it[1]==='function'?it[1]:null);
          if(typeof fn==='function'){
            const s=String(fn);
            if(s.indexOf('signData')>=0||s.indexOf('reqSign')>=0) return s.slice(0,1200);
          }
        }
      }
    }catch(e){}
    return null;
  };
  const wantDay = sd.canSignDay || (sd.totalDays||0)+1;
  const wantText = '第'+wantDay+'天';
  let targetText=null, targetCell=null, targetInner=null, clickSrc=null;
  const walk=(n,d,path)=>{
    if(!n||d>28) return;
    let name=''; try{ name=n.name||''; }catch(e){}
    const t=nodeText(n);
    let vis=true; try{ if(n.visible===false) vis=false; }catch(e){}
    const p=path?path+'/'+(name||'?'):(name||'?');
    if(t===wantText&&!targetText){
      targetText={text:t,vis:vis,screen:pt(n,(n.width||0)/2,(n.height||0)/2),path:p};
    }
    const cs=signClickSrc(n);
    if(cs){
      let cell=null; try{ cell=n; let up=0; while(cell&&up<8){ if(/^item\d+$/.test(cell.name||'')) break; cell=cell.parent; up++; } }catch(e){}
      if(cell&&/^item\d+$/.test(cell.name||'')&&!targetCell){
        let has=false;
        const scan=(m,dd)=>{ if(!m||dd>8||has)return; if(nodeText(m)===wantText){has=true;return;} let ch=[]; try{ch=m._childs||[];}catch(e){} for(const c of ch) scan(c,dd+1); };
        scan(cell,0);
        if(has){
          targetCell={name:cell.name,vis:cell.visible!==false,me:cell.mouseEnabled,screen:pt(cell,(cell.width||0)/2,(cell.height||0)/2),w:cell.width,h:cell.height};
          targetInner={me:n.mouseEnabled,screen:pt(n,(n.width||0)/2,(n.height||0)/2),w:n.width,h:n.height};
          clickSrc=cs;
        }
      }
    }
    let ch=null; try{ ch=n._childs||null; }catch(e){}
    if(ch) for(const c of ch) walk(c,d+1,p);
  };
  walk(panel,0,'');
  return {
    panel:'X5_SignView',
    cur:{canSignDay:sd.canSignDay,isSigned:sd.isSigned,totalDays:sd.totalDays,canAddSignDays:sd.canAddSignDays,circle:sd.circle},
    wantDay:wantDay, wantText:wantText,
    targetText:targetText, targetCell:targetCell, targetInner:targetInner, clickSrc:clickSrc
  };
} catch(e) { return {err:String(e)}; } }"""


# ────────────────────────── 纯逻辑：文本/行/安全策略 ──────────────────────────

def normalize_text(s):
    return re.sub(r"\s+", "", str(s or ""))


@dataclass
class SafetyPolicy:
    """默认只允许免费领取与导航；购买/消耗类能力需显式开启，支付/钻石默认永久关闭。"""
    allow_free_claim: bool = True
    allow_navigation: bool = True
    allow_purchase_related: bool = False     # 「购买每日礼包」等标题含购买/礼包的任务奖励领取
    allow_consumable: bool = False           # 活跃值找回、补签等会消耗资源的动作
    allow_paid: bool = False                 # 钻石/充值/支付类按钮：默认关闭，只保留能力
    allow_unknown: bool = False


FREE_LABELS = ("领取", "一键领取", "全部领取", "签到", "免费招财", "免费特训")
NAV_LABELS = ("前往", "返回", "关闭")
HARD_PAID_WORDS = ("购买", "充值", "支付", "商城", "拍卖", "消费", "消耗", "钻石", "钻", "招财进宝", "补签")
BLOCKED_BUTTON_WORDS = ("购买", "充值", "支付", "招财进宝", "特训", "使用", "出售", "分解", "强化", "升级")


def classify_action(title, label):
    """按标题+按钮文本给出动作类别与默认是否允许执行。

    返回 {'kind', 'allowed_by_default', 'reason'}。
    类别：free_claim / navigation / purchase_related / consumable / paid / unknown。
    """
    t = normalize_text(title)
    lb = normalize_text(label)
    if lb in FREE_LABELS:
        if any(w in t for w in ("购买", "礼包", "充值", "支付", "商城", "拍卖", "消费", "钻石")):
            return {"kind": "purchase_related", "allowed_by_default": False,
                    "reason": f"标题含购买/礼包/钻石相关词，默认关闭（{title}/{label}）"}
        return {"kind": "free_claim", "allowed_by_default": True, "reason": "免费领取"}
    if lb in NAV_LABELS:
        if any(w in t for w in ("购买", "充值", "支付", "消费", "消耗", "钻", "招财进宝")):
            return {"kind": "paid", "allowed_by_default": False, "reason": f"导向购买/消耗入口（{title}/{label}）"}
        return {"kind": "navigation", "allowed_by_default": True, "reason": "导航"}
    if any(w in lb for w in BLOCKED_BUTTON_WORDS) or any(w in t for w in HARD_PAID_WORDS):
        return {"kind": "paid", "allowed_by_default": False, "reason": f"购买/消耗/付费类按钮（{title}/{label}）"}
    if "补签" in t or "找回" in t:
        return {"kind": "consumable", "allowed_by_default": False, "reason": f"会消耗资源（{title}/{label}）"}
    return {"kind": "unknown", "allowed_by_default": False, "reason": f"未知动作（{title}/{label}）"}


def policy_allows(cls, policy=None):
    policy = policy or SafetyPolicy()
    kind = cls.get("kind")
    if kind == "paid":
        ok = bool(policy.allow_paid)
        return ok, ("允许付费类（已显式开启）" if ok else "付费/钻石/支付类默认关闭，需显式 allow_paid=True")
    if kind == "purchase_related":
        ok = bool(policy.allow_purchase_related)
        return ok, ("允许购买相关领取（已显式开启）" if ok else "购买相关领取默认关闭，需显式 allow_purchase_related=True")
    if kind == "consumable":
        ok = bool(policy.allow_consumable)
        return ok, ("允许消耗类（已显式开启）" if ok else "消耗类默认关闭，需显式 allow_consumable=True")
    if kind == "free_claim":
        ok = bool(policy.allow_free_claim)
        return ok, ("允许（免费领取）" if ok else "免费领取被策略关闭")
    if kind == "navigation":
        ok = bool(policy.allow_navigation)
        return ok, ("允许（导航）" if ok else "导航被策略关闭")
    ok = bool(policy.allow_unknown)
    return ok, ("允许未知动作（已显式开启）" if ok else "未知动作默认关闭，需显式 allow_unknown=True")


def locate_row_action(tree, title, labels=("领取",), y_tolerance=30, title_x_max=160):
    """在运行时树中按标题定位同一行的行动按钮。

    - 标题：可见文本规范化后等于 title，中心 x <= title_x_max；
    - 按钮：可见文本规范化后在 labels 中，位于标题右侧，中心距离 <= y_tolerance；
    - 校验按钮是该标题所在行（在所有可见任务标题里，该按钮最近的标题即目标标题）；
    - 返回 {ok, reason, title_node, action_node, click_xy, row_titles}。
    """
    if not tree or not isinstance(tree, dict) or not tree.get("nodes"):
        return {"ok": False, "reason": "运行时树为空/id=0", "title_node": None, "action_node": None, "click_xy": None}
    nodes = tree.get("nodes", [])
    nt = normalize_text(title)
    labs = {normalize_text(x) for x in labels}
    titles = [n for n in nodes if n.get("vis") and normalize_text(n.get("text")) == nt and (n.get("x") or 0) <= title_x_max]
    actions = [n for n in nodes if n.get("vis") and normalize_text(n.get("text")) in labs]
    # 所有「带同行按钮的可见左侧标题」用于最近行校验（排除进度数字/说明文字等干扰）
    all_titles = []
    for n in nodes:
        if not n.get("vis"):
            continue
        tx = normalize_text(n.get("text"))
        if not tx or (n.get("x") or 0) > title_x_max:
            continue
        if tx.lower() == "htmltext":
            continue
        if len(tx) > 12 or re.fullmatch(r"[\d/：:]+", tx) or re.fullmatch(r"[xX]\d+", tx):
            continue
        if tx.endswith("：") or tx.endswith(":") or tx in ("次数", "活跃"):
            continue
        has_action = any(
            a.get("vis") and normalize_text(a.get("text")) in labs
            and (a.get("x") or 0) > (n.get("x") or 0)
            and abs((a.get("y") or 0) - (n.get("y") or 0)) <= y_tolerance
            for a in actions
        )
        if has_action:
            all_titles.append(n)
    if not titles:
        return {"ok": False, "reason": f"未找到可见标题「{title}」", "title_node": None, "action_node": None, "click_xy": None}
    best = None
    for tn in titles:
        for an in actions:
            if not (an.get("x") is not None and tn.get("x") is not None):
                continue
            if an["x"] <= tn["x"]:
                continue
            dy = abs((an.get("y") or 0) - (tn.get("y") or 0))
            if dy > y_tolerance:
                continue
            # 按钮应是该行最近的标题（只在同列标题中比较，排除底部居中说明文字等干扰）
            nearest = None
            if all_titles:
                col = [q for q in all_titles
                       if abs((q.get("x") or 0) - (tn.get("x") or 0)) <= 20]
                nearest = min(col or all_titles, key=lambda q: abs((q.get("y") or 0) - (an.get("y") or 0)))
            nearest_ok = bool(nearest and normalize_text(nearest.get("text")) == nt)
            score = (0 if nearest_ok else 1, dy)
            if best is None or score < best[0]:
                best = (score, tn, an, nearest_ok)
    if best is None:
        return {"ok": False, "reason": f"未找到标题「{title}」同行的按钮（允许文本: {','.join(labels)}）",
                "title_node": titles[0], "action_node": None, "click_xy": None}
    _, tn, an, nearest_ok = best
    pt = [an.get("x"), an.get("y")]
    lx, ty, r, b = an.get("lx"), an.get("ty"), an.get("r"), an.get("b")
    in_rect = None not in (lx, ty, r, b, pt[0], pt[1]) and lx <= pt[0] <= r and ty <= pt[1] <= b
    in_window = pt[0] is not None and pt[1] is not None and 0 <= pt[0] < 273 and 0 <= pt[1] < 519
    if not nearest_ok:
        return {"ok": False, "reason": "按钮最近标题不是目标标题（行错位风险）", "title_node": tn, "action_node": an, "click_xy": None}
    if not in_rect:
        return {"ok": False, "reason": "目标点不在按钮矩形内", "title_node": tn, "action_node": an, "click_xy": None}
    if not in_window:
        return {"ok": False, "reason": "目标点超出 273x519 窗口", "title_node": tn, "action_node": an, "click_xy": None}
    # 注：按钮文本子节点常显示 mouseEnabled=false（点击由父容器处理），这里不据此拒绝；
    # 以「可见+同行+点位于按钮矩形内」为准，点击后由行状态变化验证结果。
    return {"ok": True, "reason": "行级校验通过", "title_node": tn, "action_node": an, "click_xy": pt,
            "nearest_title": normalize_text(nearest.get("text")) if nearest is not None else None}


def verify_row_claim(before_tree, after_tree, title, original_label):
    """点击领取后的结果验证：行消失或按钮文本/状态改变即视为成功。"""
    if not after_tree or not isinstance(after_tree, dict):
        return False, "点击后运行时树为空，无法验证"
    nt = normalize_text(title)
    nodes = after_tree.get("nodes", [])
    title_nodes = [n for n in nodes if n.get("vis") and normalize_text(n.get("text")) == nt and (n.get("x") or 0) <= 160]
    if not title_nodes:
        return True, f"「{title}」行已从列表移除（完成态）"
    res = locate_row_action(after_tree, title, labels=(original_label,))
    if not res.get("ok"):
        return True, f"「{title}」行不再存在可点的「{original_label}」按钮（状态已变化）"
    after_label = normalize_text(res.get("action_node", {}).get("text"))
    if after_label != normalize_text(original_label):
        return True, f"按钮文本由「{original_label}」变为「{after_label}」"
    return False, f"「{title}」行及「{original_label}」按钮仍存在，未观察到状态变化"


# ────────────────────────── 运行时交互 ──────────────────────────

async def read_panels(page):
    try:
        ps = await page.evaluate(JS_PANELS)
        return ps if isinstance(ps, list) else []
    except Exception:
        return []


async def read_tree(page, panel_name):
    try:
        t = await page.evaluate(JS_TREE, panel_name)
    except Exception:
        return None
    if not isinstance(t, dict) or t.get("err") or not t.get("nodes"):
        return None
    return t


async def read_sign_state(page):
    try:
        st = await page.evaluate(JS_SIGN_STATE)
    except Exception as e:
        return {"err": str(e)}
    return st


async def wait_panel(page, panel_name, timeout_ms=8000, interval_ms=250):
    waited = 0
    while waited <= timeout_ms:
        ps = await read_panels(page)
        if panel_name in ps:
            return True, ps
        await page.wait_for_timeout(interval_ms)
        waited += interval_ms
    return False, await read_panels(page)


async def wait_any_panel(page, names, timeout_ms=8000, interval_ms=250):
    wanted = set(names)
    waited = 0
    while waited <= timeout_ms:
        ps = await read_panels(page)
        if wanted.intersection(ps):
            return True, ps
        await page.wait_for_timeout(interval_ms)
        waited += interval_ms
    return False, await read_panels(page)


async def _capture(page, out_dir, name, log):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    img = await screen.capture(page)
    screen.save_image(str(out_dir / name), img)
    if log:
        log(f"[shot] {name}")
    return img


async def _click_template(page, ts, name, thresh, retries, log, dry_run=False, interval_ms=500):
    for i in range(max(1, int(retries))):
        shot = await screen.capture(page)
        m = ts.find(shot, name, thresh)
        if m:
            cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2
            if dry_run:
                if log:
                    log(f"[dry-run] 将点击 模板={name} @({cx},{cy}) score={m['score']:.2f}")
                return {"ok": True, "dry_run": True, "click_xy": [cx, cy], "score": m["score"]}
            await page.mouse.click(cx, cy)
            if log:
                log(f"[click] {name} @({cx},{cy}) score={m['score']:.2f}")
            return {"ok": True, "click_xy": [cx, cy], "score": m["score"]}
        if not dry_run:
            await page.wait_for_timeout(interval_ms)
    if log:
        log(f"[miss] {name}（未达阈值 {thresh}，重试 {retries} 次）")
    return {"ok": False, "reason": f"模板 {name} 未命中"}


async def open_daytask_panel(page, ts, log=print, dry_run=False, after_ms=1200):
    """主界面打开 X5_DayTaskPanel（点 (16,150) 避开 7tu7tu 悬浮条），并用运行时确认面板出现。"""
    from .tasks import DAYTASK_ENTRY_POINT
    ps = await read_panels(page)
    if "X5_DayTaskPanel" in ps:
        return {"ok": True, "already_open": True, "panels": ps}
    x, y = DAYTASK_ENTRY_POINT
    if dry_run:
        if log:
            log(f"[dry-run] 将点击 坐标 @({x},{y})（主界面→X5_DayTaskPanel）")
        return {"ok": True, "dry_run": True, "would_click": [x, y]}
    await page.mouse.click(x, y)
    if log:
        log(f"[nav] click DayTask entry @({x},{y})")
    ok, ps = await wait_any_panel(page, ("X5_DayTaskPanel", "X5_Recover"), timeout_ms=8000)
    if not ok:
        return {"ok": False, "reason": "点击后未出现 X5_DayTaskPanel/X5_Recover", "panels": ps}
    switched = False
    if "X5_Recover" in ps and "X5_DayTaskPanel" not in ps:
        # 游戏记住上次子标签可能落到资源找回；点「每日必做」标签切回
        m = None
        for _ in range(12):
            shot = await screen.capture(page)
            m = ts.find(shot, "每日必做", 0.75)
            if m:
                break
            await page.wait_for_timeout(300)
        if not m:
            return {"ok": False, "reason": "落到 X5_Recover 且未匹配到每日必做标签", "panels": ps}
        cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2
        if not (60 <= cx <= 110 and 448 <= cy <= 488):
            return {"ok": False, "reason": f"每日必做标签位置异常 ({cx},{cy})，不点击", "match": m, "panels": ps}
        await page.mouse.click(cx, cy)
        if log:
            log(f"[nav-tab] X5_Recover -> 每日必做 @({cx},{cy}) score={m['score']:.2f}")
        ok2, ps2 = await wait_panel(page, "X5_DayTaskPanel", timeout_ms=8000)
        if not ok2:
            return {"ok": False, "reason": "点击每日必做标签后未出现 X5_DayTaskPanel", "panels": ps2, "match": m}
        ps = ps2
        switched = True
    await page.wait_for_timeout(after_ms)
    return {"ok": True, "panels": ps, "switched_from_recover": switched}


async def _drag_bar(page, x1, y1, x2, y2):
    """在底部页签栏内水平拖动（仅用于活动/武魂标签栏滚动，不点击页签本身）。"""
    await page.mouse.move(x1, y1)
    await page.mouse.down()
    for i in range(1, 13):
        await page.mouse.move(x1 + (x2 - x1) * i / 12, y1 + (y2 - y1) * i / 12)
        await page.wait_for_timeout(22)
    await page.mouse.up()
    await page.wait_for_timeout(500)


async def find_tab_with_scroll(page, ts, name, thresh=0.75, max_swipes=2):
    """查找底部标签模板；未命中时左右拖动活动页签栏（横向可滚动）后重试。"""
    shot = await screen.capture(page)
    m = ts.find(shot, name, thresh)
    if m:
        return m
    # 先向左拖（露出右侧标签），再向右拖（露出左侧标签）
    for x1, x2 in ((232, 92), (232, 92), (92, 232), (92, 232)):
        await _drag_bar(page, x1, 465, x2, 465)
        shot = await screen.capture(page)
        m = ts.find(shot, name, thresh)
        if m:
            return m
    return None


async def open_sign_view(page, ts, log=print, dry_run=False):
    """主界面 → 活动福利 →（若默认非签到页）用签到标签模板进入 X5_SignView。"""
    r = await _click_template(page, ts, "活动福利", 0.85, 3, log, dry_run=dry_run)
    if not r.get("ok") or dry_run:
        return r
    await page.wait_for_timeout(1500)
    ok, ps = await wait_any_panel(page, ("X5_SignView", "X5_MoneyTree", "X5_QuickBattlePanel", "X5_SignView"), timeout_ms=8000)
    if not ok:
        return {"ok": False, "reason": "活动福利面板未打开", "panels": ps}
    if "X5_SignView" in ps:
        await page.wait_for_timeout(1000)
        return {"ok": True, "panels": ps, "sign_tab_clicked": False}
    # 当前落到其他子页（如摇钱树/特训）：用签到标签模板定位（必要时横向拖动页签栏）并校验位置后点击
    m = await find_tab_with_scroll(page, ts, "签到", 0.75)
    if not m:
        return {"ok": False, "reason": "未匹配到签到标签模板（含页签栏左右滚动重试）", "panels": ps}
    cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2
    if not (60 <= cx <= 260 and 448 <= cy <= 488):
        return {"ok": False, "reason": f"签到标签位置异常 ({cx},{cy})，不点击", "match": m, "panels": ps}
    await page.mouse.click(cx, cy)
    if log:
        log(f"[nav-tab] click 签到 @({cx},{cy}) score={m['score']:.2f}")
    ok2, ps2 = await wait_panel(page, "X5_SignView", timeout_ms=8000)
    if not ok2:
        return {"ok": False, "reason": "点击签到标签后未出现 X5_SignView", "panels": ps2, "match": m}
    await page.wait_for_timeout(1000)
    return {"ok": True, "panels": ps2, "sign_tab_clicked": True,
            "sign_tab": {"click_xy": [cx, cy], "score": m["score"]}}


async def claim_daytask_row(page, ts, title, out_dir=None, allowed_labels=("领取",),
                            policy=None, dry_run=False, retries=2, prefix="", log=print,
                            allow_purchase_related=None, verify_fn=None):
    """按标题定位并领取每日必做某一行；点击前校验、点击后截图并验证，失败不盲点。"""
    policy = policy or SafetyPolicy()
    if allow_purchase_related is not None:
        policy = SafetyPolicy(**{**policy.__dict__, "allow_purchase_related": bool(allow_purchase_related)})
    out_dir = Path(out_dir) if out_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
    tag = normalize_text(title) or "row"
    fprefix = f"{prefix}_{tag}" if prefix else tag
    res = {"title": title, "dry_run": bool(dry_run), "steps": []}

    def _save_result():
        if out_dir:
            (out_dir / f"result_{fprefix}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    pre = await locate_with_retry(page, title, allowed_labels, retries=retries, log=log)
    res["precheck"] = pre
    if out_dir and pre.get("tree"):
        (out_dir / f"tree_before_{fprefix}.json").write_text(json.dumps(pre["tree"], ensure_ascii=False, indent=1), encoding="utf-8")
    if not pre.get("ok") or not pre.get("click_xy"):
        res["ok"] = False
        res["aborted"] = pre.get("reason") or "行级校验失败，未点击"
        if log:
            log(f"[abort] {title}: {res['aborted']}")
        _save_result()
        return res
    an = pre.get("action_node") or {}
    label = an.get("text")
    cls = classify_action(title, label)
    allowed, why = policy_allows(cls, policy)
    res["safety"] = {"classify": cls, "allowed": allowed, "reason": why}
    if log:
        log(f"[safety] {title}/{label} -> {cls['kind']} allowed={allowed} ({why})")
    if not allowed:
        res["ok"] = False
        res["aborted"] = f"安全策略拒绝：{why}"
        if log:
            log(f"[abort] {title}: {res['aborted']}")
        _save_result()
        return res
    if out_dir:
        await _capture(page, out_dir, f"01_before_{fprefix}.png", log)
        if log:
            brief = {k: pre.get(k) for k in ("ok", "reason", "click_xy", "nearest_title", "title_node", "action_node")}
            log(f"[before] {title}: " + json.dumps(brief, ensure_ascii=False))
    click_xy = pre.get("click_xy")
    res["click_xy"] = click_xy
    if dry_run:
        if log:
            log(f"[dry-run] 将点击 运行时行={title} 按钮={label} @({click_xy[0]},{click_xy[1]})")
        res["ok"] = True
        return res
    t0 = time.time()
    await page.mouse.click(click_xy[0], click_xy[1])
    if log:
        log(f"[claim] click {title} 「{normalize_text(label)}」 @({click_xy[0]},{click_xy[1]})")
    for i, delay in enumerate((400, 600, 900)):
        await page.wait_for_timeout(delay)
        if out_dir:
            await _capture(page, out_dir, f"02_after_{fprefix}_{i+1}_{int((time.time()-t0)*1000)}ms.png", log)
    await page.wait_for_timeout(300)
    if out_dir:
        await _capture(page, out_dir, f"03_final_{fprefix}.png", log)
    after_tree = await read_tree(page, "X5_DayTaskPanel")
    if out_dir and after_tree:
        (out_dir / f"tree_after_{fprefix}.json").write_text(json.dumps(after_tree, ensure_ascii=False, indent=1), encoding="utf-8")
    if verify_fn:
        vok, vreason = verify_fn(after_tree, {"before": pre, "title": title, "label": label})
    else:
        vok, vreason = verify_row_claim(pre.get("tree"), after_tree, title, label)
    res["verify"] = {"ok": bool(vok), "reason": vreason}
    res["after_title_present"] = bool(after_tree and any(
        n.get("vis") and normalize_text(n.get("text")) == normalize_text(title) for n in after_tree.get("nodes", [])))
    res["elapsed_s"] = round(time.time() - t0, 2)
    res["ok"] = bool(vok)
    if log:
        log(f"[verify] {title}: ok={vok} {vreason} ({res['elapsed_s']}s)")
    if out_dir:
        (out_dir / f"result_{fprefix}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


async def locate_with_retry(page, title, allowed_labels=("领取",), retries=2, interval_ms=600, log=print):
    last = {"ok": False, "reason": "未开始"}
    for i in range(max(1, int(retries))):
        tree = await read_tree(page, "X5_DayTaskPanel")
        if tree:
            r = locate_row_action(tree, title, labels=allowed_labels)
            if r.get("ok"):
                r["tree"] = tree
                r["attempt"] = i + 1
                return r
            last = r
            last["tree"] = tree
        else:
            last = {"ok": False, "reason": "X5_DayTaskPanel 运行时树读取失败", "attempt": i + 1}
        if log:
            log(f"[precheck] {title} 第{i+1}次未通过: {last.get('reason')}")
        await page.wait_for_timeout(interval_ms)
    return last


async def claim_sign(page, ts, out_dir=None, policy=None, dry_run=False, log=print):
    """在 X5_SignView 签到页按运行时数据定位当前可签到格并领取一次，点击后验证。"""
    policy = policy or SafetyPolicy()
    out_dir = Path(out_dir) if out_dir else None
    res = {"action": "sign_claim", "dry_run": bool(dry_run)}
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
    st = await read_sign_state(page)
    if out_dir and st:
        (out_dir / "state_before.json").write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    if not isinstance(st, dict) or st.get("err"):
        res.update({"ok": False, "aborted": "签到页运行时状态读取失败，未点击"})
        if log:
            log(f"[abort] {res['aborted']}")
        return res
    cur = st.get("cur") or {}
    if cur.get("isSigned") is True:
        res.update({"ok": False, "aborted": "当前已签到（isSigned=true），未点击", "state": cur})
        if log:
            log(f"[abort] {res['aborted']}")
        return res
    price = classify_action("签到页当前签到格", "签到")
    allowed, why = policy_allows(price, policy)
    res["safety"] = {"classify": price, "allowed": allowed, "reason": why}
    if not allowed:
        res.update({"ok": False, "aborted": f"安全策略拒绝：{why}"})
        return res
    tt = st.get("targetText") or {}
    tc = st.get("targetCell") or {}
    ti = st.get("targetInner") or {}
    click_xy = ti.get("screen") or tc.get("screen")
    checks = {
        "ok_view_signview": st.get("panel") == "X5_SignView",
        "ok_not_signed": cur.get("isSigned") is False,
        "ok_day_next": cur.get("canSignDay") == (cur.get("totalDays") or 0) + 1,
        "ok_tile_text": tt.get("text") == st.get("wantText") and tt.get("vis") is True,
        "ok_tile_cell": bool(tc.get("vis") and tc.get("me") is True),
        "ok_clickable_inner": bool(ti.get("me") is True),
        "ok_sign_handler": bool(st.get("clickSrc") and ("signData" in str(st.get("clickSrc")) or "reqSign" in str(st.get("clickSrc")))),
        "ok_pos": bool(click_xy and 0 <= click_xy[0] < 273 and 0 <= click_xy[1] < 519),
    }
    res["precheck"] = {"ok": all(checks.values()), "checks": checks, "click_xy": click_xy,
                       "cur": cur, "target_text": tt.get("text"), "target_cell": tc.get("name")}
    if log:
        log("[precheck] sign=" + json.dumps(res["precheck"], ensure_ascii=False))
    if not all(checks.values()):
        res.update({"ok": False, "aborted": "签到页行级校验失败，未点击"})
        if log:
            log(f"[abort] {res['aborted']}")
        return res
    if out_dir:
        (out_dir).mkdir(parents=True, exist_ok=True)
        await _capture(page, out_dir, "01_before_sign.png", log)
    res["click_xy"] = click_xy
    if dry_run:
        if log:
            log(f"[dry-run] 将点击 签到页当前可签到格 {st.get('wantText')} @({click_xy[0]},{click_xy[1]})")
        return {"ok": True, "dry_run": True, "precheck": res["precheck"]}
    t0 = time.time()
    await page.mouse.click(click_xy[0], click_xy[1])
    if log:
        log(f"[claim] click 签到页当前可签到格 {st.get('wantText')} @({click_xy[0]},{click_xy[1]})")
    shots = []
    for i, delay in enumerate((400, 700, 900, 1200)):
        await page.wait_for_timeout(delay)
        if out_dir:
            name = f"02_after_sign_{i+1}_{int((time.time()-t0)*1000)}ms.png"
            await _capture(page, out_dir, name, log)
            shots.append(name)
    await page.wait_for_timeout(300)
    if out_dir:
        await _capture(page, out_dir, "03_final_sign.png", log)
    after = await read_sign_state(page)
    if not isinstance(after, dict) or after.get("err"):
        after = {"err": (after or {}).get("err", "read failed")}
    if out_dir:
        (out_dir / "state_after.json").write_text(json.dumps(after, ensure_ascii=False, indent=1), encoding="utf-8")
    acur = after.get("cur") or {}
    vok = bool(acur.get("isSigned") is True and (acur.get("totalDays") or 0) == (cur.get("totalDays") or 0) + 1)
    res["verify"] = {"ok": vok,
                     "reason": (f"isSigned={acur.get('isSigned')} totalDays={cur.get('totalDays')}->{acur.get('totalDays')}"),
                     "after_cur": acur}
    res["shots"] = shots
    res["elapsed_s"] = round(time.time() - t0, 2)
    res["ok"] = vok
    if log:
        log(f"[verify] sign: ok={vok} {res['verify']['reason']} ({res['elapsed_s']}s)")
    if out_dir:
        (out_dir / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


# ────────────────────────── 离线自检 ──────────────────────────

def _synthetic_daytask_tree(rows):
    nodes = []
    for i, (title, label, x, y) in enumerate(rows):
        nodes.append({"vis": True, "text": title, "name": "", "uf": "", "me": False,
                      "x": 89, "y": y, "lx": 70, "ty": y - 8, "r": 107, "b": y + 7, "depth": 4, "path": f"/row{i}"})
        if label:
            nodes.append({"vis": True, "text": label, "name": "", "uf": "", "me": True,
                          "x": x, "y": y + 12, "lx": x - 29, "ty": y + 1, "r": x + 30, "b": y + 24,
                          "depth": 4, "path": f"/row{i}/btn"})
    return {"panel": "X5_DayTaskPanel", "nodes": nodes}


def self_test():
    """离线纯逻辑自检（不联网、不开浏览器）。返回 (ok, details)。"""
    details = []
    rows = [("魂兽森林", "领取", 207, 133), ("特训", "领取", 207, 184),
            ("世界首领", "领取", 207, 236), ("每日登录", "领取", 207, 288),
            ("购买每日礼包", "领取", 207, 339)]
    tree = _synthetic_daytask_tree(rows)
    # 1) 重排后按标题定位（每日登录在第4行）
    r = locate_row_action(tree, "每日登录", ("领取",))
    if not (r["ok"] and r["click_xy"] == [207, 300]):
        return False, [f"按标题定位失败: {r}"]
    details.append("按标题定位行通过（每日登录 -> (207,300)）")
    # 2) 不存在的行必须失败
    r2 = locate_row_action(tree, "不存在的任务", ("领取",))
    if r2["ok"]:
        return False, ["不存在标题却定位成功"]
    details.append("不存在标题安全失败")
    # 3) 行消失判定成功
    after = _synthetic_daytask_tree([r for r in rows if r[0] != "每日登录"])
    ok, why = verify_row_claim(tree, after, "每日登录", "领取")
    if not ok:
        return False, [f"行移除验证失败: {why}"]
    details.append("点击后行移除验证通过")
    # 4) 行未变化判定失败
    ok2, _ = verify_row_claim(tree, tree, "每日登录", "领取")
    if ok2:
        return False, ["行未变化却判定成功"]
    details.append("无变化判定为失败")
    # 5) 安全策略：免费领取允许；购买/钻石/消耗默认拒绝
    c_free = classify_action("魂兽森林", "领取")
    c_buy = classify_action("购买每日礼包", "领取")
    c_paid = classify_action("每日消耗200钻", "前往")
    c_diamond = classify_action("摇钱树", "招财进宝")
    c_sign_add = classify_action("签到补签", "补签")
    if not (c_free["kind"] == "free_claim" and c_free["allowed_by_default"]):
        return False, [f"免费领取分类错误: {c_free}"]
    for c in (c_buy, c_paid, c_diamond, c_sign_add):
        okp, _ = policy_allows(c, SafetyPolicy())
        if okp:
            return False, [f"高风险动作未被默认拒绝: {c}"]
    details.append("安全策略通过（免费允许；购买/钻石/招财/补签默认拒绝）")
    # 6) dry-run 分类不改变策略
    okp, _ = policy_allows(c_free, SafetyPolicy(allow_free_claim=False))
    if okp:
        return False, ["策略关闭免费领取未生效"]
    details.append("策略开关生效")
    # 7) 底部居中说明文字（x=137）不应干扰同列标题的最近行校验
    tree_footer = dict(tree)
    tree_footer["nodes"] = list(tree.get("nodes", [])) + [{
        "vis": True, "text": "每日5点刷新进度重置状态", "name": "", "uf": "", "me": False,
        "x": 137, "y": 290, "lx": 137, "ty": 282, "r": 137, "b": 298, "depth": 0, "path": "/footer"}]
    r3 = locate_row_action(tree_footer, "每日登录", ("领取",))
    if not (r3["ok"] and r3["click_xy"] == [207, 300]):
        return False, [f"底部说明文字干扰最近标题校验: {r3}"]
    details.append("底部居中说明文字不干扰行标题校验")
    return True, details
