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
    """区分角色经验丹与 VIP经验丹/魂兽等其它经验丹/经验药水：仅角色经验丹可用于角色升级。"""
    other_words = ("魂兽", "宠物", "坐骑", "伙伴", "暗器", "魂环", "仙草", "宗门")
    role_pills, vip_pills, buffs = [], [], []
    for it in exp_items or []:
        name = str(it.get("name") or "")
        if "经验丹" in name:
            if "VIP" in name.upper():
                vip_pills.append(it)
            elif any(w in name for w in other_words):
                # 80级魂兽经验丹等属于魂兽/其它系统，不是角色经验丹
                buffs.append(it)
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


def evaluate_soulpray_gate(free_time, item_count=0, used_times=0, total_times=0):
    """神魂祈愿免费门禁：仅 freeTime>0 才调用 1 次免费祈愿；祈愿令/金币/付费祈愿一律不碰。"""
    try:
        free = int(free_time)
    except Exception:
        return {"free": False, "status": "state_error", "freeTime": None,
                "reason": "祈愿免费次数不可读"}
    base = {"freeTime": free, "itemCount": int(item_count or 0),
            "usedTimes": int(used_times or 0), "totalTimes": int(total_times or 0),
            "paid_pray_blocked": True, "coin_consumption_blocked": True}
    if free <= 0:
        return dict(base, free=False, status="no_free",
                    reason=(f"免费祈愿次数为 0（freeTime={free}）；后续为祈愿令/金币消耗，"
                            "按安全边界不调用祈愿、不消耗金币/道具/钻石"))
    return dict(base, free=True, status="ok",
                reason=(f"免费祈愿次数 {free}>0，仅调用 1 次免费祈愿（免费次数-1），"
                        "付费/金币祈愿与祈愿令道具不碰"))


def summarize_soulpray_result(before, after, dialog_texts=None, end_texts=None, resource_delta=None):
    """校验一次免费祈愿的前后状态、奖励与资源无消耗；不触发任何操作。"""
    b = dict(before or {})
    a = dict(after or {})
    problems, safety = [], []
    try:
        bf = int(b.get("freeTime"))
        af = int(a.get("freeTime"))
        if af != bf - 1:
            problems.append(f"免费次数未按预期 -1: {bf}->{af}")
    except Exception:
        bf = af = None
        problems.append("免费次数不可读")
    try:
        bt = int(b.get("totalTimes") or 0)
        at = int(a.get("totalTimes") or 0)
        if at != bt + 1:
            problems.append(f"总祈愿次数未 +1: {bt}->{at}")
    except Exception:
        bt = at = None
        problems.append("总祈愿次数不可读")
    get_exp = a.get("getExp")
    got_exp = isinstance(get_exp, (int, float)) and get_exp > 0
    if not got_exp:
        problems.append(f"本次祈愿奖励 getExp 非正: {get_exp}")
    if b.get("itemCount") is not None and a.get("itemCount") is not None and a.get("itemCount") != b.get("itemCount"):
        problems.append(f"祈愿令数量变化: {b.get('itemCount')}->{a.get('itemCount')}")
    for k in ("diamond", "gold", "coin"):
        if resource_delta is not None and int(resource_delta.get(k) or 0) != 0:
            safety.append(f"免费祈愿期间资源 {k} 变化 {resource_delta.get(k)}")
    dt = "".join(str(x or "") for x in (dialog_texts or []))
    et = "".join(str(x or "") for x in (end_texts or []))
    status = "safety_violation" if safety else ("executed" if not problems else "verify_failed")
    return {
        "ok": status == "executed",
        "status": status,
        "got_exp": got_exp,
        "getExp": get_exp,
        "free_before": bf, "free_after": af,
        "total_before": bt, "total_after": at,
        "ex_reward": a.get("exReward"),
        "dialog_has_reward": ("获得" in dt and "祈愿" in dt),
        "end_has_reward": any(k in et for k in ("祈愿", "神魂", "收益", "获得")),
        "problems": problems + safety,
        "reason": ("; ".join(problems + safety) if (problems or safety)
                   else f"免费祈愿 1 次完成：freeTime {bf}->{af}，totalTimes {bt}->{at}，"
                        f"获得神魂奖励 getExp={get_exp}，资源/祈愿令无消耗，未碰付费祈愿"),
    }


def evaluate_soultrial_gate(vo, max_times, multi_times=1):
    """神魂试炼免费次数门禁：remaining=maxTimes+haveBuy+back+item-use；仅 free>0 才进 1 层。"""
    try:
        use = int((vo or {}).get("useTimes") or 0)
        have_buy = int((vo or {}).get("haveBuyTimes") or 0)
        back = int((vo or {}).get("backTimes") or 0)
        item = int((vo or {}).get("itemTimes") or 0)
        mx = int(max_times)
        multi = max(1, int(multi_times or 1))
    except Exception:
        return {"free": False, "status": "state_error", "remaining": None,
                "reason": "神魂试炼次数/配置不可读"}
    remaining = max(0, mx + have_buy + back + item - use)
    enter_time = min(multi, remaining) if remaining > 0 else 0
    base = {"maxTimes": mx, "useTimes": use, "haveBuyTimes": have_buy,
            "backTimes": back, "itemTimes": item, "remaining": remaining,
            "multiTimes": multi, "enterTime": enter_time,
            "buy_blocked": True, "revive_blocked": True}
    if remaining <= 0:
        return dict(base, free=False, status="no_free",
                    reason=(f"今日免费次数已耗尽（useTimes={use}/{mx}）；"
                            "购买次数/付费找回属付费边界，不进入、不购买、不复活"))
    return dict(base, free=True, status="ok",
                reason=(f"今日剩余免费次数 {remaining}（useTimes={use}, maxTimes={mx}）；"
                        f"进入 1 层（本次消耗 {enter_time} 次免费次数，2倍挑战为 VIP 免费特权），"
                        "不购买次数、不复活"))


def summarize_soultrial_result(before_vo, after_vo, end_info=None, texts=None,
                               resource_delta=None, gate=None):
    """校验一次神魂试炼的结算/层数/奖励/次数；不触发任何操作。"""
    b = dict(before_vo or {})
    a = dict(after_vo or {})
    ei = dict(end_info or {})
    problems, safety = [], []
    try:
        bu = int(b.get("useTimes") or 0)
        au = int(a.get("useTimes") or 0)
        delta = au - bu
    except Exception:
        bu = au = delta = 0
        problems.append("useTimes 不可读")
    if gate:
        remaining_before = int(gate.get("remaining") or 0)
        if delta <= 0:
            problems.append(f"免费次数未消耗: useTimes {bu}->{au}")
        elif delta > remaining_before:
            problems.append(f"消耗次数 {delta} 超过免费剩余 {remaining_before}")
    try:
        if int(a.get("haveBuyTimes") or 0) != int(b.get("haveBuyTimes") or 0):
            safety.append(f"购买次数变化（禁止购买）: {b.get('haveBuyTimes')}->{a.get('haveBuyTimes')}")
    except Exception:
        safety.append("haveBuyTimes 不可读")
    for k in ("diamond", "gold", "coin"):
        if resource_delta is not None and int(resource_delta.get(k) or 0) < 0:
            safety.append(f"神魂试炼期间资源 {k} 减少 {resource_delta.get(k)}（疑似付费/购买）")
    try:
        exp_total = int(ei.get("expToPool") or 0)
    except Exception:
        exp_total = 0
    try:
        extra = int(ei.get("extraExp") or 0)
    except Exception:
        extra = 0
    try:
        coin_v = int(ei.get("coin") or 0)
    except Exception:
        coin_v = 0
    model_ids = ei.get("modelIDs")
    item_cnt = len(model_ids) if isinstance(model_ids, (list, dict)) else 0
    if not ei:
        problems.append("未收到副本结算（copyEndInfo 为空）")
    elif not (exp_total > 0 or coin_v > 0 or item_cnt > 0):
        problems.append("结算未解析到奖励（expToPool/coin/modelIDs 均空）")
    level_reward = max(0, exp_total - extra) if exp_total >= extra else 0
    try:
        floor_v = int(ei.get("floor") or 0)
    except Exception:
        floor_v = 0
    joined = "".join(str(x or "") for x in (texts or []))
    status = "safety_violation" if safety else ("executed" if not problems else "verify_failed")
    return {
        "ok": status == "executed",
        "status": status,
        "used_before": bu, "used_after": au, "used_delta": delta,
        "have_buy_before": b.get("haveBuyTimes"), "have_buy_after": a.get("haveBuyTimes"),
        "floor": floor_v,
        "fight_round": (floor_v - 1) if floor_v > 0 else None,
        "pass_level": ei.get("passLevel"),
        "time_up": ei.get("timeUp"),
        "floor_up": ei.get("floorUp"),
        "exp_to_pool": exp_total,
        "extra_exp": extra,
        "level_reward": level_reward,
        "coin": coin_v,
        "item_count": item_cnt,
        "has_end_texts": any(k in joined for k in ("挑战关数", "关卡奖励", "杀怪神魂奖励")),
        "problems": problems + safety,
        "reason": ("; ".join(problems + safety) if (problems or safety)
                   else f"神魂试炼 1 层结算：第{floor_v}层/挑战{max(0, floor_v - 1)}关/评级{ei.get('passLevel')}，"
                        f"关卡奖励 {level_reward} + 杀怪神魂奖励 {extra} = {exp_total}，"
                        f"次数 {bu}->{au}（购买次数未变），资源 Δ0"),
    }


def evaluate_kfboss_gate(tired, total, alive_count=0):
    """神界Boss（KFBoss）免费挑战门禁：读疲劳值与存活 BOSS，免费次数可用才挑战 1 次；钻石复活禁止。"""
    try:
        tired = int(tired)
        total = int(total)
        alive = int(alive_count or 0)
    except Exception:
        return {"free": False, "status": "state_error", "remaining": None,
                "reason": "神界Boss疲劳/存活状态不可读"}
    remaining = max(0, total - tired)
    base = {"tired": tired, "total": total, "remaining": remaining,
            "alive": alive, "buy_blocked": True, "diamond_revive_blocked": True}
    if alive <= 0:
        return dict(base, free=False, status="no_alive_boss",
                    reason="神界Boss当前无存活目标（全部 isDead/curHp<=0），不进入、不等待、不购买")
    if remaining <= 0:
        return dict(base, free=False, status="fatigue_full",
                    reason=(f"神界Boss疲劳值已满 {tired}/{total}（免费次数耗尽）；"
                            "购买疲劳/钻石复活属付费边界，拒绝执行"))
    return dict(base, free=True, status="ok",
                reason=(f"神界Boss疲劳值 {tired}/{total}，剩余免费挑战 {remaining} 次，存活 {alive} 个；"
                        "仅挑战 1 个存活目标 1 次，钻石复活一律拒绝"))


def pick_alive_kfboss(boss_vos, preferred=None):
    """从 KFBossModel._neutralMapBossInfo.vos 挑存活目标：优先 preferred 列表顺序，否则 mapId 最小。"""
    preferred = [int(x) for x in (preferred or [])]
    alive = []
    for b in boss_vos or []:
        try:
            if b.get("isDead"):
                continue
            hp = b.get("curHp")
            if hp is not None and float(hp) <= 0:
                continue
            alive.append({"mapId": b.get("mapId"), "curHp": b.get("curHp"),
                          "maxHp": b.get("maxHp"), "ownerPlayerId": b.get("ownerPlayerId"),
                          "reliveTime": b.get("reliveTime"), "battlingNum": b.get("battlingNum", 0)})
        except Exception:
            continue
    if preferred:
        pref = [x for x in alive if int(x.get("mapId") or 0) in preferred]
        pref.sort(key=lambda x: preferred.index(int(x.get("mapId") or 0)))
        if pref:
            return pref[0]
    alive.sort(key=lambda x: int(x.get("mapId") or 10 ** 9))
    return alive[0] if alive else None


def summarize_kfboss_result(before, after, end_info=None, texts=None,
                            resource_delta=None, relive_seen=False):
    """校验一次神界Boss挑战：疲劳-1、无钻石/金币消耗、无付费复活；汇总伤害与奖励。"""
    b = dict(before or {})
    a = dict(after or {})
    ei = dict(end_info or {})
    problems, safety = [], []
    fatigue_ok = False
    try:
        bt = int(b.get("tired"))
        at = int(a.get("tired"))
        fatigue_ok = (at == bt + 1)
    except Exception:
        bt = at = None
        problems.append("疲劳值不可读")
    if b.get("total") is not None and a.get("total") is not None and int(b.get("total")) != int(a.get("total")):
        problems.append(f"疲劳上限异常变化: {b.get('total')}->{a.get('total')}")
    for k in ("diamond", "gold"):
        if resource_delta is not None and int(resource_delta.get(k) or 0) < 0:
            safety.append(f"神界Boss挑战期间资源 {k} 减少 {resource_delta.get(k)}（疑似付费/复活）")
    if relive_seen and ei.get("diamond_revive_clicked"):
        safety.append("检测到钻石/付费复活操作（禁止）")
    try:
        boss_hp_start = int(ei.get("boss_hp_start") or 0)
        boss_hp_end = int(ei.get("boss_hp_end") or 0)
    except Exception:
        boss_hp_start = boss_hp_end = 0
    damage = max(0, boss_hp_start - boss_hp_end) if boss_hp_start > 0 else (ei.get("damage") or 0)
    rewards = ei.get("rewards") or []
    killed = bool(ei.get("killed"))
    owner = ei.get("owner_name") or ei.get("killer_name")
    owner_is_me = bool(ei.get("owner_is_me"))
    other_owner_no_reward = bool(
        bt is not None and at is not None and not fatigue_ok and at == bt
        and not owner_is_me and owner and not rewards
        and not ei.get("killed_by_me"))
    if bt is not None and not fatigue_ok and not other_owner_no_reward:
        problems.append(f"疲劳值未按预期 +1: {bt}->{at}")
    status = ("safety_violation" if safety else
              ("skipped_no_reward_other_owner" if other_owner_no_reward and not problems else
               ("executed" if not problems else "verify_failed")))
    return {
        "ok": status in ("executed", "skipped_no_reward_other_owner"),
        "status": status,
        "tired_before": bt, "tired_after": at,
        "total": a.get("total"),
        "damage": damage,
        "boss_hp_start": boss_hp_start, "boss_hp_end": boss_hp_end,
        "killed": killed,
        "owner_name": owner,
        "rewards": rewards,
        "relive_seen": bool(relive_seen),
        "diamond_revive_clicked": False,
        "problems": problems + safety,
        "reason": ("; ".join(problems + safety) if (problems or safety)
                   else (f"神界Boss 结算归属为他人({owner})且无奖励，疲劳 {bt}->{at}/{a.get('total')}，未消耗次数/资源，按非失败跳过" if other_owner_no_reward
                         else f"神界Boss 1 次挑战：疲劳 {bt}->{at}/{a.get('total')}，"
                              f"目标 mapId={ei.get('target_map_id')}，造成伤害 {damage}，"
                              f"击杀={killed}，奖励 {len(rewards)} 项，钻石复活未点击")),
    }


def summarize_divpvp_state(state):
    """神界PVP（divpvp）只读状态整理：不参战、不买复活。"""
    s = dict(state or {})
    if not s or s.get("err"):
        return {"ok": False, "status": "state_error", "read_only": True,
                "fought": False, "bought_relive": False, "revive_blocked": True,
                "reason": f"神界PVP状态不可读: {(s or {}).get('err')}"}
    self_info = dict(s.get("self") or {})
    extra = dict(s.get("extra") or {})
    summary = {
        "ok": True,
        "status": "read_only",
        "read_only": True,
        "fought": False,
        "bought_relive": False,
        "revive_blocked": True,
        "check_in_game": bool(s.get("checkInGame")),
        "cur_total_state": s.get("curTotalState"),
        "cur_city_info": s.get("curCityInfo"),
        "city_count": s.get("cityCount"),
        "player_count": s.get("playerCount"),
        "use_pool_times": s.get("usePoolTimes"),
        "use_out_of_battle_times": s.get("useOutofBattleTimes"),
        "use_teleport_times": s.get("useTeleportTimes"),
        "first_to_dead": bool(s.get("firstToDead")),
        "self": {k: self_info.get(k) for k in ("cityId", "status", "countryId", "attackCityId", "roadsLen")},
        "extra": {k: extra.get(k) for k in ("reliveTimes", "todayBuyTimes", "weekFreeUsed",
                                            "weekFreeUsedRole", "isAutoAttack", "smallSeasonId")},
        "game_panel_open": bool(s.get("gamePanelOpen")),
        "reason": (f"神界PVP只读：checkInGame={bool(s.get('checkInGame'))}，self.cityId={self_info.get('cityId')} "
                   f"status={self_info.get('status')}，reliveTimes={extra.get('reliveTimes')} "
                   f"todayBuyTimes={extra.get('todayBuyTimes')}，城市 {s.get('cityCount')} / 玩家 {s.get('playerCount')}；"
                   "未参战、未移动、未买复活（付费复活默认拒绝）"),
    }
    return summary


def evaluate_divpvp_free_battle(state):
    """神界PVP 免费参战门禁：仅参战时段+存活+status=2(PREPARE_ATK) 才允许；否则只读跳过。"""
    s = dict(state or {})
    if not s or s.get("err"):
        return {"ok": False, "allowed": False, "free": False, "status": "state_error",
                "reason": f"神界PVP状态不可读: {(s or {}).get('err')}"}
    self_info = dict(s.get("self") or {})
    status = self_info.get("status")
    in_fight = bool(s.get("inFight") or s.get("inFight2"))
    cur_total = s.get("curTotalState")
    if cur_total in (0, None) or not in_fight:
        return {"ok": True, "allowed": False, "free": True, "status": "skipped_not_in_fight",
                "reason": (f"当前非神界PVP参战时段（curTotalState={cur_total}、inFight={s.get('inFight')}、"
                           f"inFight2={s.get('inFight2')}），保持只读不参战、不点复活/购买/钻石")}
    if status == 5:
        return {"ok": True, "allowed": False, "free": True, "status": "skipped_dead_no_revive",
                "reason": "神界PVP角色阵亡(status=5)，按安全边界不点复活/付费/购买，保持只读"}
    if status != 2:
        return {"ok": True, "allowed": False, "free": True, "status": "skipped_not_attack_ready",
                "reason": f"神界PVP角色状态 status={status} 非可攻击(2=PREPARE_ATK)，不盲点参战"}
    return {"ok": True, "allowed": True, "free": True, "status": "free_ready",
            "reason": "参战时段且存活/可攻击(status=2)；但具体参战目标/按钮尚未校准，本步骤仍不盲点只读"}


# ────────────────────────── 荣誉兑换 / 魂师补贴 / 每日礼包 / 宗门宝箱 纯逻辑 ──────────────────────────

def _parse_price_text(s):
    t = re.sub(r"\s+", "", str(s or ""))
    m = re.match(r"^(\d+(?:\.\d+)?)(万)?$", t)
    if not m:
        return None
    v = float(m.group(1)) * (10000 if m.group(2) else 1)
    return int(v)


def evaluate_honor_exchange(price, cost_text="", balance=0, limit_text=None):
    """荣誉兑换门禁：仅荣誉点/材料可兑换；拒绝钻石/RMB/付费；校验限购与余额。"""
    try:
        price = int(price)
        balance = int(balance)
    except Exception:
        return {"ok": False, "status": "state_error", "price": None, "balance": balance,
                "free": True, "reason": "荣誉兑换价格/荣誉积分不可读"}
    ct = str(cost_text or "")
    base = {"price": price, "balance": balance, "cost_text": ct, "free": True}
    if any(w in ct for w in ("钻石", "元", "付费", "充值", "人民币")):
        return dict(base, ok=False, status="blocked_cost",
                    reason=f"兑换消耗含钻石/付费/RMB，拒绝执行: {ct}")
    if not any(k in ct for k in ("荣誉", "积分", "材料")):
        return dict(base, ok=False, status="blocked_cost",
                    reason=f"未读到荣誉点/材料消耗文案，拒绝执行: {ct or '空'}")
    if limit_text:
        m = re.search(r"\((\d+)\s*/\s*(\d+)\)", str(limit_text))
        if m and int(m.group(2)) > 0 and int(m.group(1)) >= int(m.group(2)):
            return dict(base, ok=False, status="limit_reached",
                        reason=f"限购已满: {limit_text}")
    if price <= 0:
        return dict(base, ok=False, status="state_error", reason=f"兑换价格异常: {price}")
    if balance < price:
        return dict(base, ok=False, status="insufficient",
                    reason=f"荣誉积分不足: 余额 {balance} < 价格 {price}")
    return dict(base, ok=True, status="ok",
                reason=f"兑换消耗 {price} 荣誉积分（非钻石/付费），余额 {balance} 足够")


def pick_honor_exchange_item(cards, balance, wanted_names=None):
    """从积分商店（荣誉兑换）卡片文本中选最便宜且可兑换项（限购未满/余额足够）。"""
    cand = []
    for c in cards or []:
        texts = []
        for t in c.get("texts") or []:
            s = str(t or "").strip()
            if s and s not in texts:
                texts.append(s)
        name, price, limit_text = None, None, None
        for s in texts:
            if "限购" in s or "可购买" in s or "已售" in s:
                limit_text = s
                continue
            p = _parse_price_text(s)
            if p is not None:
                if price is None or p > price:
                    price = p
                continue
            if "道具名称" in s or "七个字" in s:
                continue
            if s in ("荣誉", "积分", "点击前往", "斗魂场可获得大量荣誉奖励"):
                continue
            if name is None:
                name = s
        if not name or price is None or price <= 0:
            continue
        gate = evaluate_honor_exchange(price, f"{price}荣誉", balance, limit_text)
        if not gate.get("ok"):
            continue
        wanted = [str(x).strip() for x in (wanted_names or []) if str(x).strip()]
        if wanted:
            width = " ".join(texts).replace(" ", "")
            if not any(w in width for w in wanted):
                continue
        cand.append({"idx": c.get("idx"), "name": name, "price": price,
                     "limit_text": limit_text, "c": c.get("c"), "texts": texts})
    cand.sort(key=lambda x: (x["price"], x["idx"] if isinstance(x.get("idx"), int) else 999))
    return cand[0] if cand else None


def evaluate_honor_tip(tip_texts, tip_skins, item_name, price, balance):
    """校验购买 tips：价格必须为荣誉积分（icon_main_score），无钻石/RMB，且按钮为购买。"""
    dedup = []
    for t in tip_texts or []:
        s = str(t or "").strip()
        if s and s not in dedup:
            dedup.append(s)
    joined = " ".join(dedup)
    skins = [str(s or "") for s in (tip_skins or [])]
    has_score = any("icon_main_score" in s for s in skins)
    try:
        price = int(price)
        balance = int(balance)
    except Exception:
        return {"ok": False, "reason": "价格/余额不可读"}
    cost_ok = bool(re.search(rf"{price}\s*荣誉", joined))
    bad_cost = bool(re.search(r"价格[：:][^。]{0,20}(?:钻石|元|人民币|付费)", joined)) or any(
        re.search(r"(?:^|\s)\d+\s*(?:钻石|元|人民币)", s) for s in dedup)
    has_buy = any("购买" in re.sub(r"\s+", "", s) for s in dedup)
    has_name = any(str(item_name or "") in s for s in dedup)
    price_shown = any(s == f"{price}荣誉" for s in dedup) or bool(re.search(rf"{price}\s*荣誉", joined))
    problems = []
    if not cost_ok or not price_shown:
        problems.append(f"未读到「{price}荣誉」消耗文案")
    if not has_score:
        problems.append("未看到荣誉积分图标 x5_comp/icon_main_score.png")
    if bad_cost:
        problems.append("价格含钻石/RMB/付费")
    if not has_buy:
        problems.append("未找到购买按钮")
    if not has_name:
        problems.append(f"tips 未显示目标道具「{item_name}」")
    if balance < price:
        problems.append(f"荣誉积分不足({balance}<{price})")
    ok = not problems
    return {"ok": ok, "status": "ok" if ok else "blocked_tip",
            "reason": (f"tips 校验通过：价格 {price}荣誉（icon_main_score），购买按钮可见"
                       if ok else "; ".join(problems)),
            "cost_text": f"{price}荣誉", "has_score_icon": has_score,
            "bad_cost": bad_cost, "has_buy_button": has_buy}


def summarize_honor_exchange_result(before, after, price, item_name=None):
    """校验荣誉兑换 1 次：荣誉积分 -price、目标道具 +1、钻石/魂币等资源 Δ0。"""
    bp = (before or {}).get("player") or {}
    ap = (after or {}).get("player") or {}

    def d(k):
        v0, v1 = bp.get(k), ap.get(k)
        if v0 is None or v1 is None:
            return None
        return v1 - v0

    d_int, d_gold, d_coin, d_bing, d_jin = (d(k) for k in ("integral", "gold", "coin", "bing", "jin"))
    b0 = ((before or {}).get("bag") or {}).get("counts") or {}
    b1 = ((after or {}).get("bag") or {}).get("counts") or {}
    n0 = ((before or {}).get("bag") or {}).get("names") or {}
    n1 = ((after or {}).get("bag") or {}).get("names") or {}
    bag_delta = {}
    for k in set(b0) | set(b1):
        dv = (b1.get(k, 0) or 0) - (b0.get(k, 0) or 0)
        if dv:
            bag_delta[str(k)] = {"delta": dv, "name": n1.get(k) or n0.get(k)}
    problems, safety = [], []
    if d_int is None:
        problems.append("荣誉积分不可读")
    elif d_int != -int(price):
        problems.append(f"荣誉积分Δ={d_int}（预期 -{int(price)}）")
    for k, dv in (("gold", d_gold), ("coin", d_coin), ("bing", d_bing), ("jin", d_jin)):
        if dv is None:
            problems.append(f"{k}不可读")
        elif dv < 0:
            safety.append(f"{k}减少 {dv}")
        elif dv > 0:
            problems.append(f"{k}异常增加 +{dv}")
    item_gain = 0
    other_gain = []
    for k, v in bag_delta.items():
        if item_name and v.get("name") == item_name and v.get("delta", 0) > 0:
            item_gain += v["delta"]
        elif v.get("delta", 0) > 0:
            other_gain.append((v.get("name") or k, v["delta"]))
    if item_name and item_gain < 1:
        problems.append(f"背包未见兑换道具「{item_name}」+1（bag_delta={bag_delta}）")
    status = "safety_violation" if safety else ("executed" if not problems else "verify_failed")
    ok = status == "executed"
    reason = ("; ".join(problems + safety) if (problems or safety)
              else (f"荣誉兑换 1 次：消耗 {int(price)} 荣誉积分，余额Δ={d_int}，"
                    f"获得「{item_name}」x{item_gain}，钻石(gold)/魂币/珈蓝冰/虚空琉金 Δ0"))
    return {"ok": ok, "status": status, "reason": reason,
            "integral_delta": d_int, "gold_delta": d_gold, "coin_delta": d_coin,
            "bing_delta": d_bing, "jin_delta": d_jin,
            "bag_delta": bag_delta, "item_gain": item_gain, "other_gain": other_gain,
            "problems": problems + safety}


def evaluate_allowance_state(card_info, state_week, state_month):
    """魂师补贴（周卡/月卡）状态门禁：state 0=未购买(付费入口) 1=可领 2=已领。"""
    ci = dict(card_info or {})
    if not ci:
        return {"ok": False, "status": "state_error", "free": False, "claimable": [],
                "reason": "魂师补贴状态不可读"}
    try:
        sw, sm = int(state_week), int(state_month)
    except Exception:
        return {"ok": False, "status": "state_error", "free": False, "claimable": [],
                "reason": "魂师补贴周卡/月卡状态不可读"}
    claimable = []
    if sw == 1:
        claimable.append("week")
    if sm == 1:
        claimable.append("month")
    base = {"state_week": sw, "state_month": sm,
            "weekCardReward": ci.get("weekCardReward"), "weekCardDay": ci.get("weekCardDay"),
            "monthCardReward": ci.get("monthCardReward"), "monthCardDay": ci.get("monthCardDay"),
            "claimable": claimable, "buy_blocked": True}
    if claimable:
        return dict(base, ok=True, free=True, status="can_claim",
                    reason=f"魂师补贴存在可领取奖励: {claimable}（状态1=未领取）；仅点领取键，不碰购买/付费")
    if sw == 0 and sm == 0:
        return dict(base, ok=True, free=False, status="gated_paid",
                    reason=("魂师补贴未激活：周卡/月卡状态均为 0（weekCardReward=0/monthCardReward=0，"
                            "weekCardDay=0/monthCardDay=0），面板仅显示「45元购买」「18元购买」付费入口；"
                            "无免费可领取奖励，按安全边界不点击购买，本轮免费领取 0 次"))
    if sw == 2 and sm == 2:
        return dict(base, ok=True, free=False, status="already_claimed",
                    reason="魂师补贴周卡/月卡今日奖励均已领取（状态2），无需再领")
    return dict(base, ok=True, free=False, status="gated_paid",
                reason=f"魂师补贴无可领取奖励（week={sw}/month={sm}）；未购买/已领取项不点击购买")


def evaluate_daily_gift(items):
    """每日礼包价格判定：字段 gold=钻石（icon few_main_diamond），coin=魂币；购买制则 gated 不买。"""
    clean, diamond_items, coin_items, free_items = [], [], [], []
    for it in items or []:
        try:
            gold = int(it.get("gold") or 0)
            og = int(it.get("originalGold") or 0)
            coin = int(it.get("coin") or 0)
            oc = int(it.get("originalCoin") or 0)
        except Exception:
            continue
        name = str(it.get("name") or f"#{it.get('id')}")
        entry = {"id": it.get("id"), "name": name, "type": it.get("type"),
                 "gold": gold, "originalGold": og, "coin": coin, "originalCoin": oc,
                 "maxNum": it.get("maxNum"), "bought": it.get("bought")}
        if gold > 0:
            entry.update(currency="钻石(gold)", price=gold, price_text=f"{gold}钻石（原价{og}）")
            diamond_items.append(entry)
        elif coin > 0:
            entry.update(currency="魂币(coin)", price=coin, price_text=f"{coin}魂币（原价{oc}）")
            coin_items.append(entry)
        elif og == 0 and oc == 0:
            entry.update(currency="免费", price=0, price_text="免费")
            free_items.append(entry)
        else:
            entry.update(currency="未识别", price=0, price_text=f"gold={gold}/{og},coin={coin}/{oc}")
        clean.append(entry)
    if not clean:
        return {"ok": False, "status": "state_error", "gated": True, "free": False,
                "items": [], "diamond_items": [], "coin_items": [], "free_items": [],
                "reason": "每日礼包配置不可读"}
    free_claim = bool(free_items) and not diamond_items and not coin_items
    if free_claim:
        return {"ok": True, "status": "can_claim_free", "gated": False, "free": True,
                "items": clean, "diamond_items": [], "coin_items": [], "free_items": free_items,
                "reason": f"每日礼包存在 {len(free_items)} 项免费礼包可领取"}
    parts = []
    if diamond_items:
        parts.append("钻石价 " + "/".join(f"{x['name']}:{x['price']}" for x in diamond_items[:14]))
    if coin_items:
        parts.append("魂币价 " + "/".join(f"{x['name']}:{x['price']}" for x in coin_items[:6]))
    reason = (f"每日礼包 {len(clean)} 项均为付费购买（无免费领取入口，无「领取」按钮）："
              + "；".join(parts)
              + "。按安全边界（禁止购买/消耗钻石）标记 gated，不点击任何购买按钮")
    return {"ok": True, "status": "gated", "gated": True, "free": False,
            "items": clean, "diamond_items": diamond_items, "coin_items": coin_items,
            "free_items": [], "reason": reason}


def evaluate_treasury_claim(state):
    """宗门宝箱（宗门宝库→宝箱）门禁：挑首个 status==1 的待领取宝箱，免费领取。"""
    s = state or {}
    items = s.get("items") or []
    can = s.get("canGetNum")
    target = None
    for it in items:
        try:
            if int(it.get("status") or 0) == 1:
                target = it
                break
        except Exception:
            continue
    if target is None:
        return {"ok": False, "free": True, "status": "no_claimable", "target": None,
                "canGetNum": can, "reason": "宗门宝库没有状态为可领取(1)的宝箱"}
    if can is not None:
        try:
            if int(can) <= 0:
                return {"ok": False, "free": True, "status": "no_claimable", "target": target,
                        "canGetNum": can, "reason": "宗门宝库可领取数量为 0"}
        except Exception:
            pass
    return {"ok": True, "free": True, "status": "claimable", "target": target,
            "canGetNum": can,
            "reason": (f"宗门宝箱可免费领取：{target.get('boxName') or target.get('itemName')} "
                       f"(key={target.get('key')}, status=1)，无钻石/货币消耗")}


def summarize_treasury_claim_result(before, after, target_key=None):
    """校验宗门宝箱领取 1 个：status 1→2/可领数-1、奖励入账、核心资源不减少。"""
    bp = (before or {}).get("player") or {}
    ap = (after or {}).get("player") or {}
    btr = (before or {}).get("treasury") or {}
    atr = (after or {}).get("treasury") or {}

    def d(k):
        v0, v1 = bp.get(k), ap.get(k)
        if v0 is None or v1 is None:
            return None
        return v1 - v0

    d_gold, d_coin, d_int, d_bing, d_jin, d_contrib = (
        d(k) for k in ("gold", "coin", "integral", "bing", "jin", "contribution"))

    def find(tr, key):
        for it in (tr.get("items") or []):
            if key is not None and str(it.get("key")) == str(key):
                return it
        return None

    b_items = btr.get("items") or []
    a_items = atr.get("items") or []
    if target_key is None:
        a_map = {str(it.get("key")): it for it in a_items}
        for it in b_items:
            try:
                if int(it.get("status") or 0) != 1:
                    continue
                k = str(it.get("key"))
                aft = a_map.get(k)
                if aft is None or int(aft.get("status") or 0) != 1:
                    target_key = k
                    break
            except Exception:
                continue
    b_t, a_t = find(btr, target_key), find(atr, target_key)
    problems, safety = [], []
    if target_key is None:
        problems.append("未找到状态 1→2 的宝箱条目")
    if b_t is None:
        problems.append(f"领前未找到宝箱 key={target_key}")
    elif int(b_t.get("status") or 0) != 1:
        problems.append(f"领前宝箱状态非 1: {b_t.get('status')}")
    if a_t is not None and int(a_t.get("status") or 0) == 1:
        problems.append(f"领后宝箱仍为未领取(status=1): key={target_key}")
    bcan, acan = btr.get("canGetNum"), atr.get("canGetNum")
    if isinstance(bcan, (int, float)) and isinstance(acan, (int, float)):
        if acan != bcan - 1:
            problems.append(f"可领取数Δ={acan - bcan}（预期 -1）")
    for k, dv in (("gold", d_gold), ("coin", d_coin), ("integral", d_int),
                  ("bing", d_bing), ("jin", d_jin), ("contribution", d_contrib)):
        if dv is None:
            problems.append(f"{k}不可读")
        elif dv < 0:
            safety.append(f"{k}减少 {dv}")
    reward = (a_t or {}).get("item") if a_t is not None else None
    reward_mode = reward_num = None
    gain_ok, gain_desc = False, ""
    if reward:
        try:
            reward_mode = int(reward.get("itemModeId") or reward.get("modelId") or 0)
            reward_num = int(reward.get("num") or 0)
        except Exception:
            reward_mode = reward_num = None
    if reward_mode in (1, 2, 6, 23, 24) and reward_num:
        key_map = {1: ("gold", d_gold), 2: ("coin", d_coin), 6: ("contribution", d_contrib),
                   23: ("bing", d_bing), 24: ("jin", d_jin)}
        ck, dv = key_map[reward_mode]
        gain_ok = isinstance(dv, (int, float)) and dv >= reward_num
        gain_desc = f"货币 {ck} Δ={dv}（预期≥{reward_num}）"
    elif reward_mode:
        b0 = ((before or {}).get("bag") or {}).get("counts") or {}
        b1 = ((after or {}).get("bag") or {}).get("counts") or {}
        n0 = ((before or {}).get("bag") or {}).get("names") or {}
        n1 = ((after or {}).get("bag") or {}).get("names") or {}
        dv = (b1.get(str(reward_mode), 0) or 0) - (b0.get(str(reward_mode), 0) or 0)
        gain_ok = dv >= (reward_num or 1)
        gain_desc = f"道具 {n1.get(str(reward_mode)) or n0.get(str(reward_mode)) or reward_mode} Δ={dv}（预期≥{reward_num}）"
    else:
        # 若领后条目被移除，退化为检查任一资源/背包正增长
        b0 = ((before or {}).get("bag") or {}).get("counts") or {}
        b1 = ((after or {}).get("bag") or {}).get("counts") or {}
        bag_up = any((b1.get(k, 0) or 0) - (b0.get(k, 0) or 0) > 0 for k in set(b0) | set(b1))
        gain_ok = bag_up or any(isinstance(x, (int, float)) and x > 0
                                for x in (d_gold, d_coin, d_int, d_bing, d_jin, d_contrib))
        gain_desc = f"宝箱奖励(条目已移除) bag_up={bag_up}"
    if not gain_ok:
        problems.append(f"未检测到宝箱奖励入账（{gain_desc or '奖励不可读'}）")
    status = "safety_violation" if safety else ("executed" if not problems else "verify_failed")
    ok = status == "executed"
    reason = ("; ".join(problems + safety) if (problems or safety)
              else (f"宗门宝箱领取 1 个：key={target_key} status 1→2，可领取数 {bcan}→{acan}，"
                    f"奖励入账({gain_desc})，钻石(gold)/魂币/荣誉积分等无扣减"))
    return {"ok": ok, "status": status, "reason": reason,
            "target_key": str(target_key) if target_key is not None else None,
            "can_get_before": bcan, "can_get_after": acan,
            "gold_delta": d_gold, "coin_delta": d_coin, "integral_delta": d_int,
            "bing_delta": d_bing, "jin_delta": d_jin, "contribution_delta": d_contrib,
            "reward": reward, "reward_check": gain_desc,
            "problems": problems + safety}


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
  const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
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
  const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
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


JS_SOULROAD_NOTIFY_CLOSE = r"""() => { try {
  const L=window.Laya, st=L.stage;
  if(!L||!st) return {open:false};
  const sx=273/(st.width||576), sy=519/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const hasClick=n=>{try{return !!(n._events&&n._events.click);}catch(e){return false;}};
  const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  let panel=null; const seen=new Set();
  const find=(n,d)=>{if(!n||seen.has(n)||d>24||panel)return;seen.add(n);try{if(n._uiFileName==='X5_SoulRoadStoryNotifyPanel'&&effVis(n)){panel=n;return;}}catch(e){}let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)find(c,d+1);};
  find(st,0);
  if(!panel) return {open:false};
  let hit=null; const s2=new Set();
  const walk=(n,d)=>{if(!n||s2.has(n)||d>18||hit)return;s2.add(n);
    let nm='',sk='';try{nm=String(n.name||'').toLowerCase();}catch(e){}try{sk=String(n.skin||n._skin||'').toLowerCase();}catch(e){}
    if(effVis(n) && (hasClick(n)||hasClick(n.parent)) && (nm.indexOf('close')>=0||sk.indexOf('close')>=0||nm.indexOf('btn_close')>=0)){ const c=pt(n); if(c){hit=c;return;} }
    let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)walk(c,d+1);
  };
  walk(panel,0);
  return {open:true, xy:hit};
} catch(e){ return {open:false, err:String(e)}; } }"""


async def _open_soulroad_panel(page, log=None, max_wait_s=10.0):
    """点击斗罗之路入口并处理首次进入的剧情提示 X5_SoulRoadStoryNotifyPanel。"""
    ps = await _panels(page)
    if "X5_SoulRoadPanel" in ps:
        return True, 0.0, ps
    t0 = time.time()
    await page.mouse.click(25, 492)
    await page.wait_for_timeout(1200)
    ps = await _panels(page)
    if "X5_SoulRoadStoryNotifyPanel" in ps:
        try:
            info = await page.evaluate(JS_SOULROAD_NOTIFY_CLOSE) or {}
        except Exception:
            info = {}
        xy = info.get("xy") or ([238, 145] if info.get("open", True) else None)
        if xy:
            if log:
                log(f"[soulroad] 关闭剧情提示 X5_SoulRoadStoryNotifyPanel @{xy}")
            await page.mouse.click(int(xy[0]), int(xy[1]))
            await page.wait_for_timeout(900)
    ok, dt, ps = await _wait_panel(page, "X5_SoulRoadPanel", max(2.0, max_wait_s - (time.time() - t0)), log)
    if ok:
        await page.wait_for_timeout(1400)
    return ok, round(time.time() - t0, 2), ps


async def _find_main_icon(page, keywords, log=None):
    """按运行时树枚举主界面可点图标（name/skin/uiFileName/文本），返回匹配坐标候选列表。

    返回 (matches, all_icons)；不改变界面、不点击。坐标已换算到 273x519 窗口。
    """
    js = r"""(kw) => { try {
      const L=window.Laya; if(!L||!L.stage) return {matches:[],all:[],err:'no laya'};
      const st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
      const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
      const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
      const hasClick=n=>{try{return !!(n._events&&n._events.click);}catch(e){return false;}};
      const seen=new Set(), matches=[], all=[];
      const lower=(kw||[]).map(x=>String(x).toLowerCase());
      const walk=(n,d)=>{ if(!n||seen.has(n)||d>28)return; seen.add(n);
        if(effVis(n)){
          let nm='',sk='',uf='',t='';
          try{nm=String(n.name||'');}catch(e){} try{sk=String(n.skin||n._skin||'');}catch(e){}
          try{uf=String(n._uiFileName||'');}catch(e){} try{if(typeof n.text==='string')t=n.text.trim();else if(n.htmlText)t=String(n.htmlText).replace(/<[^>]+>/g,'').trim();}catch(e){}
          let clickable=false,a=n,k=0; while(a&&k<4){ if(hasClick(a)){clickable=true;break;} a=a.parent; k++; }
          const c=pt(n); const w=Math.round((n.width||0)*sx), h=Math.round((n.height||0)*sy);
          if(c && w>4 && h>4 && w<150 && h<150 && (nm||sk||uf||t)){
            const s=(nm+' '+sk+' '+uf+' '+t).toLowerCase();
            const item={c:c,nm:nm,sk:sk,uf:uf,t:t,w:w,h:h,clickable:clickable};
            if(clickable && c[0]>=0 && c[1]>=0 && c[0]<=273 && c[1]<=519) all.push(item);
            if(lower.some(k=>s.includes(k))) matches.push(item);
          }
        }
        let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const x of ch)walk(x,d+1);
      };
      walk(st,0);
      return {matches:matches.slice(0,20), all:all.slice(0,80)};
    } catch(e){ return {matches:[],all:[],err:String(e)}; } }"""
    try:
        res = await page.evaluate(js, list(keywords))
    except Exception as e:
        res = {"matches": [], "all": [], "err": str(e)}
    matches = res.get("matches") or []
    all_icons = res.get("all") or []
    if log:
        log(f"[icon] keywords={keywords} matches={[(m.get('nm'), m.get('sk'), m.get('t'), m.get('c')) for m in matches[:6]]}"
            f" clickable_all={len(all_icons)} err={res.get('err')}")
    return matches, all_icons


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
        # 人物按钮默认可能停在魂骨页（X5_SoulBonePanel）或旧版 X5_HonourSoulPanel，两者都视为角色容器已打开
        ok, dt, ps = await _wait_panel(page, "X5_SoulBonePanel", 6.0, log)
        if not ok and "X5_RoleEquip" not in ps:
            ok, dt, ps = await _wait_panel(page, "X5_HonourSoulPanel", 4.0, log)
        log(f"[equip] role panel ok={ok} dt={dt}s panels={ps}")
        if not ok and "X5_RoleEquip" not in ps:
            await _close_all(page, log)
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
    # 更多(197,500) → 锻造/装备强化图标(27,334) → 底部「套装」页签 suit_turn(222,464)
    await page.mouse.click(197, 500)
    await page.wait_for_timeout(1000)
    await page.mouse.click(27, 334)
    ok, dt, ps = await _wait_panel(page, "X5_EquipmentStrengthenPanel", 8.0, log)
    log(f"[suit] EquipmentStrengthenPanel ok={ok} dt={dt}s")
    if not ok:
        return False, ps
    await page.wait_for_timeout(800)
    # 运行时按页签名定位 suit_turn，回退实测坐标 (222,464)
    xy = [222, 464]
    try:
        tabs = await page.evaluate(r"""() => { try {
          const L=window.Laya, st=L.stage; if(!L||!st) return [];
          const sx=273/(st.width||576), sy=519/(st.height||1096);
          const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
          const out=[]; const seen=new Set();
          const walk=(n,d)=>{ if(!n||seen.has(n)||d>28)return; seen.add(n);
            if(effVis(n) && (n.name==='suit_turn'||n.name==='forge'||n.name==='weapon_forge'||n.name==='jewelry_forge')){
              try{ const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2)); out.push({nm:n.name,c:[Math.round(q.x*sx),Math.round(q.y*sy)]}); }catch(e){}
            }
            let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const c of ch)walk(c,d+1);
          };
          walk(st,0); return out;
        } catch(e){ return []; } }""") or []
        hit = next((t for t in tabs if t.get("nm") == "suit_turn"), None)
        if hit and hit.get("c"):
            xy = hit["c"]
    except Exception:
        pass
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
    if not cfg_items or (not cost_check_cfg.get("ok")
                         and "未读到消耗配置" in str(cost_check_cfg.get("reason") or "")):
        # 该号套装消耗字段为空：按边界不点，记跳过（不算失败）
        result.update(ok=True, status="skipped_no_cost",
                      reason="未读到套装消耗配置（当前账号套装部位可升阶消耗为空），按安全边界不点击")
        _write_json(out_dir, "result.json", result)
        return result
    if not cost_check_cfg.get("ok") and "材料不足" in str(cost_check_cfg.get("reason") or ""):
        # 当前材料不足属于正常状态，跳过不视为失败
        result.update(ok=True, status="skipped_insufficient_material",
                      reason=f"套装{('强化' if plus else '升阶')}材料不足，跳过不视为失败: {cost_check_cfg.get('missing')}",
                      detail=cost_check_cfg.get("detail"))
        _write_json(out_dir, "result.json", result)
        return result
    ok_open, ps = await _open_suit_panel(page, log)
    if not ok_open:
        result.update(status="no_entry", reason="未打开 X5_SuitPanel")
        return result
    # 切到对应页签：9=套装(80,403)，8=强化套装(195,403)
    tab_xy = (195, 403) if plus else (80, 403)
    await page.mouse.click(tab_xy[0], tab_xy[1])
    await page.wait_for_timeout(1300)
    await _shot(page, out_dir, "panel.png")
    # 点击左侧套装位打开 X5_SuitPartTipPanel；若该部位已满阶（无【升阶需要】）则只关 tips 后尝试下一部位
    tip_texts = None
    tried_slots = []
    for slot_xy in ((52, 182), (51, 230), (53, 278)):
        await page.mouse.click(slot_xy[0], slot_xy[1])
        ok_tip, dt_tip, ps_tip = await _wait_panel(page, "X5_SuitPartTipPanel", 5.0, log)
        log(f"[suit:{step}] slot {slot_xy} -> PartTip ok={ok_tip} dy={dt_tip}s")
        if not ok_tip:
            continue
        await page.wait_for_timeout(1000)
        vis_b = await _vis(page)
        texts = _texts(vis_b)
        has_cost = any("升阶需要" in _norm(t) for t in texts)
        tried_slots.append({"slot": list(slot_xy), "has_cost": has_cost,
                            "head": texts[:3]})
        if has_cost:
            _write_json(out_dir, "tip_before_vis.json", vis_b)
            await _shot(page, out_dir, "tip_before.png")
            tip_texts = texts
            break
        log(f"[suit:{step}] slot {slot_xy} 无【升阶需要】（可能已满阶），关闭 tips 继续下一部位")
        await cleanup.close_all(page, log=log, max_loops=1)
        await page.wait_for_timeout(500)
    result["tried_slots"] = tried_slots
    if tip_texts is None:
        if not tried_slots:
            result.update(status="no_tip", reason="点击套装位未打开 X5_SuitPartTipPanel")
        else:
            result.update(ok=True, status="skipped_no_upgrade_cost",
                          reason="所有可点套装位均未显示【升阶需要】/已满阶，未点击升阶")
        await _close_all(page, log)
        return result
    result["tip_texts"] = tip_texts
    # 校验消耗显示（仅解析【升阶需要】之后的 owned/need 对，避免把套装件数 (1/3) 误当消耗）
    need_idx = next((i for i, t in enumerate(tip_texts) if "升阶需要" in _norm(t)), None)
    need_texts = tip_texts[need_idx:] if need_idx is not None else tip_texts
    pairs = re.findall(r"(\d+)\s*/\s*(\d+)", " ".join(need_texts))
    insufficient = [p for p in pairs if p[0].isdigit() and p[1].isdigit() and int(p[0]) < int(p[1])]
    blocked_ui = [t for t in tip_texts if is_blocked_text(t)]
    if need_idx is None:
        result.update(ok=True, status="skipped_no_upgrade_cost", reason="tips 未出现【升阶需要】文案，未点击升阶")
        await _close_all(page, log)
        return result
    if blocked_ui:
        result.update(status="blocked", reason=f"tips 含禁词: {blocked_ui}", blocked_ui=blocked_ui)
        await _close_all(page, log)
        return result
    if not cost_check_cfg.get("ok"):
        if "材料不足" in str(cost_check_cfg.get("reason") or ""):
            result.update(ok=True, status="skipped_insufficient_material",
                          reason=f"套装材料不足，跳过不视为失败: {cost_check_cfg.get('missing')}")
        else:
            result.update(status="blocked", reason=f"消耗校验未通过: {cost_check_cfg.get('reason')}",
                          detail=cost_check_cfg.get("detail"))
        await _close_all(page, log)
        return result
    if insufficient:
        result.update(ok=True, status="skipped_insufficient_material",
                      reason=f"材料不足: {insufficient}，未点击升阶", pairs=pairs)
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
            await page.wait_for_timeout(1200)
            ps = await _panels(page)
            if "X5_WuHunPanel" not in ps:
                # 武魂默认可能落在「武魂进阶」X5_WuHunAwakePanel；点底部「魂环」页签 hunHuanPanel(86,464)
                await page.mouse.click(86, 464)
                await page.wait_for_timeout(900)
            ok, dt, ps = await _wait_panel(page, "X5_WuHunPanel", 8.0, log)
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
            result.update(ok=True, status="skipped_ui_absent",
                          reason="当前武魂页签列表无 hunhuan_affinity（界面无该页签），按安全边界跳过不视为失败")
            await _close_all(page, log)
            return result
        await page.mouse.click(hit[0]["c"][0], hit[0]["c"][1])
        ok2, dt2, ps2 = await _wait_panel(page, "X5_HunHuanAffinityPanel", 10.0, log)
        log(f"[affinity] HunHuanAffinityPanel ok={ok2} dt={dt2}s")
        if not ok2:
            result.update(ok=True, status="skipped_ui_absent",
                          reason="点击 hunhuan_affinity 后未出现 X5_HunHuanAffinityPanel（界面无该面板），跳过不视为失败")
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
        # 更多(197,500) 打开九宫格 → 天赋图标(81,377)；新版不再需要点「必备养成」
        await page.mouse.click(197, 500)
        await page.wait_for_timeout(1000)
        await page.mouse.click(81, 377)
        ok, dt, ps = await _wait_panel(page, "X5_GeniusSkillPanel", 10.0, log)
        log(f"[talent] GeniusSkillPanel ok={ok} dt={dt}s")
        if not ok:
            await _close_all(page, log)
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
        result.update(ok=True, status="skipped_ui_absent",
                      reason=f"页签内未定位天赋 {name}（界面未显示可点击天赋项），跳过不视为失败")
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
        result.update(ok=True, status="skipped_ui_absent",
                      reason="未定位「升级」按钮（当前天赋界面无可升级按钮/未显示），跳过不视为失败、不盲点")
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
    selected_roles, max_clicks = None, 0
    try:
        from . import more_settings as _ms
        mcfg = _ms.load_settings()
        selected_roles = [int(x) for x in (mcfg.get("role_up_selection") or [])]
        max_clicks = max(0, int(mcfg.get("role_up_times") or 0))
        if selected_roles:
            eligible = [p for p in eligible if int(p.get("idx")) in selected_roles]
        result["more_settings"] = {"role_up_selection": selected_roles,
                                   "role_up_times": max_clicks}
    except Exception:
        selected_roles, max_clicks = None, 0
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
            lv0, lv1 = p0.get("level"), p1.get("level")
            ex0, ex1 = p0.get("exp"), p1.get("exp")
            lv_ch = lv1 is not None and lv0 is not None and lv1 != lv0
            ex_ch = isinstance(ex0, (int, float)) and isinstance(ex1, (int, float)) and ex1 != ex0
            if lv_ch or ex_ch:
                changed.append({"pid": pid, "name": p0.get("name"), "level": [lv0, lv1], "exp": [ex0, ex1]})
        rb, ra = before.get("resources") or {}, after.get("resources") or {}
        # 角色升级本身就会让 level +1，level 不属于受保护资源，不能当作安全违规
        res_delta = {k: (ra.get(k) - rb.get(k)) for k in ("diamond", "gold", "coin")
                     if isinstance(rb.get(k), (int, float)) and isinstance(ra.get(k), (int, float))}
        lv_delta_pill = (ra.get("level") - rb.get("level")) if isinstance(rb.get("level"), (int, float)) and isinstance(ra.get("level"), (int, float)) else 0
        result["after"] = {"players": after.get("players"), "resources": ra, "changed": changed,
                           "resources_delta": res_delta, "level_delta": lv_delta_pill}
        if any(v for v in res_delta.values()):
            result.update(status="safety_violation", reason=f"检测到资源变化: {res_delta}")
        elif ur.get("ok") and changed:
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
        reason = ("全部角色均已满级/不可升级或不在更多设置勾选角色内，且无角色经验丹，未点击"
                  if selected_roles else "全部角色均已满级/不可升级，且无角色经验丹，未点击")
        result.update(ok=True, status="max_level", reason=reason)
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
    # 按更多设置「总升级次数」循环；0 = 升满（安全上限 50 次，直到经验不足/无可升按钮）
    click_budget = max_clicks if max_clicks > 0 else 50
    clicks, last_role, last_level, rounds = 0, role, role.get("level"), []
    while clicks < click_budget:
        if clicks > 0:
            try:
                ui = await page.evaluate(JS_EXP_POOL_UI)
            except Exception:
                break
            btns = {b.get("nm"): b for b in (ui.get("buttons") or []) if b.get("nm") and b.get("c")}
            target = None
            for p in eligible:
                b = btns.get(f"LUBtn_{int(p.get('idx')) + 1}")
                if b:
                    target = (p, b)
                    break
            if not target:
                break
            role, btn = target
        log(f"[role_up] click LUBtn {btn.get('nm')} @{btn.get('c')} role={role.get('name')} ({clicks + 1}/{click_budget})")
        await page.mouse.click(btn["c"][0], btn["c"][1])
        await page.wait_for_timeout(2600)
        after = await _core(page)
        pa = next((p for p in (after.get("players") or []) if str(p.get("pid")) == str(role.get("pid"))), None)
        rb, ra = before.get("resources") or {}, after.get("resources") or {}
        res_delta = {k: (ra.get(k) - rb.get(k)) for k in ("diamond", "gold", "coin")
                     if isinstance(rb.get(k), (int, float)) and isinstance(ra.get(k), (int, float))}
        lv_delta = (pa.get("level") or 0) - (role.get("level") or 0) if pa else None
        result["after"] = {"player": pa, "resources": ra, "fightPower": after.get("fightPower"),
                           "resources_delta": res_delta}
        result["deltas"] = {"level": lv_delta, "resources": res_delta}
        if any(v for v in res_delta.values()):
            result.update(status="safety_violation", reason=f"检测到资源变化: {res_delta}")
            await _close_all(page, log)
            return result
        if not lv_delta or lv_delta <= 0:
            if clicks == 0:
                result.update(status="unverified", reason=f"点击升级后面板/等级未按预期变化: level_delta={lv_delta}")
            break
        clicks += 1
        last_role, last_level = role, role.get("level")
        rounds.append({"role": role.get("name"), "from": role.get("level"),
                       "to": pa.get("level") if pa else None})
        # 更新本地角色等级，供下一次循环判断
        for p in eligible:
            if str(p.get("pid")) == str(role.get("pid")) and pa:
                p["level"] = pa.get("level")
    _write_json(out_dir, "after_core.json", after)
    await _shot(page, out_dir, "after.png")
    result["rounds"] = rounds
    if clicks > 0:
        result.update(ok=True, status="executed",
                      reason=(f"角色「{last_role.get('name')}」经验池升级成功 {clicks} 次"
                              f"（{last_level}→{result.get('deltas', {}).get('level', '?')} 最后一级；"
                              f"更多设置 总次数={max_clicks}，0=升满），钻石/金币未变"))
    await _close_all(page, log)
    return result


# ────────────────────────── 7) 装备强化（受控上限/材料一半） ──────────────────────────

async def _open_strengthen_panel(page, log=print):
    ps = await _panels(page)
    if "X5_EquipmentStrengthenPanel" in ps:
        return True, ps
    # 更多(197,500) 打开九宫格 → 装备强化/锻造图标(27,334)
    await page.mouse.click(197, 500)
    await page.wait_for_timeout(1000)
    await page.mouse.click(27, 334)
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
        ok, dt, ps = await _open_soulroad_panel(page, log)
        log(f"[soulroad:{mode}] open ok={ok} dt={dt}s panels={ps}")
        if not ok:
            result.update(status="no_entry", reason="点击入口(25,492)未打开 X5_SoulRoadPanel")
            return result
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
  const sx=273/(st.width||576), sy=519/(st.height||1096);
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
  const sx=273/(st.width||576), sy=519/(st.height||1096);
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
  const sx=273/(st.width||576), sy=519/(st.height||1096);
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


JS_WORLD_BOSS_PAGE = r"""(target) => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
  let panel=null; const seen=new Set();
  const find=(n,d)=>{if(!n||seen.has(n)||d>26||panel)return;seen.add(n);
    try{if(n._uiFileName==='X5_NeutralBossPage'){panel=n;return;}}catch(e){}
    let ch=null;try{ch=n._childs||null;}catch(e){};if(ch)for(const c of ch)find(c,d+1);};
  find(st,0);
  if(!panel) return {found:false};
  const list=panel.list||{};
  const arr=Array.isArray(list.array)?list.array.map(x=>num(x)):[];
  const cells=[];
  const cs=list._cells||[];
  for(let i=0;i<cs.length;i++){
    try{
      const c=cs[i]; let xy=null;
      if(c && c.visible){ const q=c.localToGlobal(new L.Point((c.width||0)/2,(c.height||0)/2)); xy=[Math.round(q.x*sx),Math.round(q.y*sy)]; }
      cells.push({i:i, mapId:num(c&&c._mapId), vis:!!(c&&c.visible), xy:xy});
    }catch(e){}
  }
  let enter=null;
  try{ const bv=panel._bossRewardView; const b=bv&&(bv.btnEnter||bv.btnGo); if(b){ const q=b.localToGlobal(new L.Point((b.width||0)/2,(b.height||0)/2)); enter=[Math.round(q.x*sx),Math.round(q.y*sy)]; } }catch(e){}
  const t=num(target); const idx=arr.indexOf(t);
  return {found:true, array:arr, selectedIndex:num(list.selectedIndex), cells:cells, enter_xy:enter, target_idx:idx,
          page_select:num(panel._selectIndex)};
} catch(e){ return {found:false, err:String(e)}; } }"""


JS_WORLD_BOSS_SCROLL = r"""(target) => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const L=window.Laya, st=L.stage; let panel=null; const seen=new Set();
  const find=(n,d)=>{if(!n||seen.has(n)||d>26||panel)return;seen.add(n);
    try{if(n._uiFileName==='X5_NeutralBossPage'){panel=n;return;}}catch(e){}
    let ch=null;try{ch=n._childs||null;}catch(e){};if(ch)for(const c of ch)find(c,d+1);};
  find(st,0); if(!panel||!panel.list) return {ok:false, err:'no panel/list'};
  const arr=(panel.list.array||[]).map(x=>num(x));
  const idx=arr.indexOf(num(target));
  if(idx<0) return {ok:false, err:'not in array', array:arr};
  try{ panel.list.scrollTo(idx); }catch(e){}
  return {ok:true, idx:idx, array:arr};
} catch(e){ return {ok:false, err:String(e)}; } }"""


JS_WORLD_BOSS_FORCE_SELECT = r"""(target) => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const L=window.Laya, st=L.stage; let panel=null; const seen=new Set();
  const find=(n,d)=>{if(!n||seen.has(n)||d>26||panel)return;seen.add(n);
    try{if(n._uiFileName==='X5_NeutralBossPage'){panel=n;return;}}catch(e){}
    let ch=null;try{ch=n._childs||null;}catch(e){};if(ch)for(const c of ch)find(c,d+1);};
  find(st,0); if(!panel||!panel.list) return {ok:false, err:'no panel/list'};
  const idx=(panel.list.array||[]).map(x=>num(x)).indexOf(num(target));
  if(idx<0) return {ok:false, err:'not in array'};
  try{ panel.list.selectedIndex=idx; if(panel.onSelectBoss) panel.onSelectBoss(); }catch(e){ return {ok:false, err:String(e)}; }
  return {ok:true, idx:idx};
} catch(e){ return {ok:false, err:String(e)}; } }"""


JS_WORLD_BOSS_FIGHT = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const S=v=>{try{ if(v==null)return null; if(['string','number','boolean'].includes(typeof v))return typeof v==='string'?v.slice(0,120):v; if(v&&typeof v.toNumber==='function')return v.toNumber(); return String(v).slice(0,120);}catch(e){return '<err>';}};
  const out={};
  try{ const U=com.game.model.UserObj.ins; const p=U.playerInfo||{}; out.me={personId:String(p.personId||''), name:String(p.name||p.nickName||'')}; }catch(e){ out.me={}; }
  const mc=com.game.map.control.MapControl.ins;
  try{ const c=mc.curMapCfg; out.map={id:num(c.id),name:c.name,isNeutral:mc.isNeutral?mc.isNeutral():null,isNeutralBoss:mc.isNeutralBoss?mc.isNeutralBoss():null}; }catch(e){ out.map={err:String(e)}; }
  try{ const nc=com.game.neutral.NeutralControl.ins, M=nc.model;
    out.neutral={tired:num(M.tiredValue()),total:num(M.totalTiredTimes),curSelect:num(M.curSelectMapId),pathToMapId:num(M.pathToMapId),findMapID:num(M.findMapID)};
    out.control={bossFightOpen:!!(nc._bossFightPanel&&nc._bossFightPanel.isOpen),fightOpen:!!(nc._fightPanel&&nc._fightPanel.isOpen),endOpen:nc.isOpenEndPanel?nc.isOpenEndPanel():false,gotoOpen:!!(nc._gotoPanel&&nc._gotoPanel.isOpen)};
  }catch(e){ out.neutral={err:String(e)}; out.control={}; }
  try{ const lg=mc.curMapLogic; if(lg){ const o={};
    for(const k of ['m_pass','m_inspireTimes','m_enterTimes','m_playerNum','m_rate','latterCount']){try{o[k]=S(lg[k]);}catch(e){}}
    for(const k of ['m_ownerName','m_ownerAllianceId']){try{o[k]=S(lg[k]);}catch(e){}}
    try{ const mp=lg.m_mainPlayer; o.mainPlayer=(mp&&typeof mp==='object')?(mp.name||mp.nickName||String(mp)):S(mp); }catch(e){}
    out.logic=o; } else out.logic=null; }catch(e){ out.logic={err:String(e)}; }
  const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
  const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  const vis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const collect=(root)=>{const r={texts:[],buttons:[]};const seen=new Set();
    const w=(n,d)=>{if(!n||seen.has(n)||d>18)return;seen.add(n);
      if(vis(n)){let tx='';try{if(typeof n.text==='string')tx=n.text.trim();else if(typeof n.label==='string')tx=n.label.trim();}catch(e){}
        if(tx && tx.length<60 && !r.texts.includes(tx) && r.texts.length<70) r.texts.push(tx);
        let click=false;try{click=!!(n._events&&n._events.click);}catch(e){}
        if(click){const q=pt(n);if(q&&r.buttons.length<40){let nm='',sk='';try{nm=String(n.name||'');}catch(e){};try{sk=String(n.skin||n._skin||'');}catch(e){};r.buttons.push({nm:nm,tx:tx.slice(0,30),sk:sk.slice(-35),c:q});}}
      }
      let ch=null;try{ch=n._childs||null;}catch(e){};if(ch)for(const c of ch)w(c,d+1);
    }; w(root,0); return r; };
  const panels=[]; const pdata={}; const seen=new Set();
  const scan=(n,d)=>{ if(!n||seen.has(n)||d>22)return; seen.add(n);
    let uf=''; try{uf=String(n._uiFileName||'');}catch(e){}
    if(uf){ panels.push(uf);
      if(/NeutralBossEnd|NeutralBossFight|BossInfo|CopyInfo|Relive|复活|CueBox|CommonHint/.test(uf)){ try{ pdata[uf]=collect(n); }catch(e){} }
    }
    let ch=null;try{ch=n._childs||null;}catch(e){};if(ch)for(const c of ch)scan(c,d+1);
  };
  scan(st,0);
  out.panels=panels; out.panel_data=pdata;
  out.end_present = panels.some(p=>/NeutralBossEnd|BossEndPanel|ResultPanel/.test(p)) || !!(out.control&&out.control.endOpen);
  out.relive_panels = panels.filter(p=>/Relive|复活|TiredRelive/.test(p));
  let end={texts:[],buttons:[]};
  for(const pn of Object.keys(pdata)){ if(/NeutralBossEnd|BossEndPanel|ResultPanel/.test(pn)) end=pdata[pn]; }
  out.end=end;
  return out;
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

JS_SOULPRAY_STATE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const PM=com.game.pray.model.PrayModel.ins; const PC=com.game.pray.control.PrayControl.ins;
  const B=com.game.bag.model.BagModel.ins;
  const cnt=(B.bagData||[]).reduce((a,it)=>a+((it&&it.itemModeId==999171)?(it.num||0):0),0);
  const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
  const xy=n=>{try{if(!n)return null;const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  const t=n=>{try{let s='';if(n&&typeof n.text==='string')s=n.text;if(!s&&n&&typeof n.label==='string')s=n.label;return s.trim();}catch(e){return '';}};
  const p=PC._panel, e=PC._endPanel;
  return {model:{freeTime:num(PM.freeTime),usedTimes:num(PM.usedTimes),totalTimes:num(PM.totalTimes),
      lastTimes:num(PM.lastTimes),maxTimes:num(PM.maxTimes),beforeTimes:num(PM.beforeTimes),
      getExp:num(PM.getExp),extraExp:num(PM.getExtraExp),preGetExp:num(PM.preGetExp),
      exReward:PM.exReward||[],itemCount:cnt},
    panelOpen:!!(p&&p.isOpen), endOpen:!!(e&&e.isOpen),
    panel:(p&&p.isOpen)?{freeLabel:t(p.freeLabel),needLabel:t(p.needLabel),tip:t(p.tipLabel),
      freeBoxVis:!!(p.freeBox&&p.freeBox.visible),costBoxVis:!!(p.costBox&&p.costBox.visible),
      quanBoxVis:!!(p.quanBox&&p.quanBox.visible),prayXY:xy(p.prayBtn)}:null,
    end:(e&&e.isOpen)?{tip:t(e.tipLabel),tip2:t(e.tipHtml2),tip3:t(e.tipHtml3),
      rewardLen:(e.rewardList&&e.rewardList.array||[]).length,closeXY:xy(e.closeBtn)}:null};
} catch(e){ return {err:String(e)}; } }"""

JS_SOULTRIAL_STATE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const C=com.game.throneTrain.ThroneTrainControl.ins; const CM=com.game.copy.model.CopyModel.ins;
  const cfg=com.Light37.ResourceSystem.data.ConfigCfgObj.ins;
  const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
  const xy=n=>{try{if(!n)return null;const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  let vo=null; try{vo=CM.getCopyVoByGroupID(174);}catch(e){}
  let endInfo=null; try{ const ei=CM.copyEndInfo; if(ei){ endInfo={};
    for(const k of Object.keys(ei)){ try{ const v=ei[k]; if(v==null||['string','number','boolean'].includes(typeof v)||typeof v.toNumber==='function') endInfo[k]=num(v); else if(Array.isArray(v)) endInfo[k]=v; else if(typeof v==='object'){ const o={}; for(const kk of Object.keys(v)){ try{ const vv=v[kk]; o[kk]=(vv&&typeof vv.toNumber==='function')?vv.toNumber():vv; }catch(e){} } endInfo[k]=o; } }catch(e){} } } }catch(e){}
  let map=null; try{ const m=com.game.map.control.MapControl.ins; map={id:m.curMapCfg&&m.curMapCfg.id,name:m.curMapCfg&&m.curMapCfg.name}; }catch(e){}
  const p=C._enterPanel;
  let panel=null; if(p&&p.isOpen){
    let fl=null; try{ fl=String(p.fightBtn.label||p.fightBtn.text||''); }catch(e){}
    let numTxt=null; try{ numTxt=String(p.numTxt.text||''); }catch(e){}
    let lt=null, rt=null; try{ lt=String(p.leftPass.text||''); }catch(e){}
    panel={open:true,numTxt:numTxt,leftPass:lt,selectIdx:p._selectIdx,mapCfg:p._mapCfg?num(p._mapCfg.id):null,
      enterTime:num(p.enterTime),fightLabel:fl,fightXY:xy(p.fightBtn),leftXY:xy(p.leftBox)};
  }
  let rules={}; try{ const N=com.Light37.ResourceSystem.data.ServerNoticeCfgObj.ins;
    for(const id of [5005409,5005410]){ try{ const r=N.getCfgById(id); rules[id]=r?String(r.value).slice(0,500):null; }catch(e){} } }catch(e){}
  return {map:map,vo:vo?{useTimes:num(vo.useTimes),haveBuyTimes:num(vo.haveBuyTimes),backTimes:num(vo.backTimes),itemTimes:num(vo.itemTimes)}:null,
    maxTimes:parseInt(cfg.getDataById(54803).content), cfgCost:cfg.getDataById(54801).content, cfgRounds:cfg.getDataById(54802).content,
    panel:panel, rules:rules, endInfo:endInfo,
    state:{startFloor:C.startFloor,maxFloor:C.maxFloor,currRound:C.currRound,limitRound:C.limitRound,
      recover:C.recover,damageCount:C.damageCount,evilExp:num(C.evilExp),curMonsterNum:C.curMonsterNum,hpCount:C.hpCount},
    historyPass:C.historyPass||null};
} catch(e){ return {err:String(e)}; } }"""


JS_COPY_END_CONFIRM = r"""() => { try {
  const L=window.Laya, st=L.stage;
  const sx=273/(st.width||576), sy=519/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const txt=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(!s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();if(!s&&typeof n.label==='string')s=n.label.trim();return s;}catch(e){return '';}};
  const hasClick=n=>{try{return !!(n._events&&n._events.click);}catch(e){return false;}};
  const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  let panel=null; const seen=new Set();
  const find=(n,d)=>{if(!n||seen.has(n)||d>24||panel)return;seen.add(n);
    try{ if(n._uiFileName==='X5_CopyEndPanel' && effVis(n)){ panel=n; return; } }catch(e){}
    let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)find(c,d+1);
  };
  find(st,0);
  if(!panel) return {panel:false, found:false};
  const cands=[]; const seen2=new Set();
  const walk=(n,d)=>{
    if(!n||seen2.has(n)||d>30)return; seen2.add(n);
    if(effVis(n)){
      let nm='';try{nm=n.name||'';}catch(e){}
      let sk='';try{sk=n.skin||n._skin||'';}catch(e){}
      const t=txt(n).replace(/\s+/g,'');
      const bad = /复活|购买|钻石|消费|取消/.test(t);
      const isOk = !bad && (nm==='confirmBtn' || (t && (t.indexOf('确认')>=0 || t.indexOf('确定')>=0)));
      if(isOk){
        let a=n,c=null;
        for(let i=0;i<5&&a;i++){ if(hasClick(a)){ c=pt(a); if(c){ cands.push({xy:c, nm:nm, sk:sk, t:txt(n), node:nm}); break; } } a=a.parent; }
        if(!cands.length || cands[cands.length-1].node!==nm){ const c2=pt(n); if(c2) cands.push({xy:c2, nm:nm, sk:sk, t:txt(n), node:nm, noClick:true}); }
      }
    }
    let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)walk(c,d+1);
  };
  walk(panel,0);
  let pick=cands.find(x=>x.nm==='confirmBtn') || cands.find(x=>x.t && (x.t.indexOf('确认')>=0 || x.t.indexOf('确定')>=0)) || cands[0] || null;
  return {panel:true, found:!!pick, xy:pick?pick.xy:null, label:pick?pick.t:null, node:pick?pick.nm:null, cands:cands.slice(0,5), fallback:[136,343]};
} catch(e){ return {panel:false, found:false, err:String(e)}; } }"""

JS_KFBOSS_STATE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const C=com.game.kfboss.KFBossControl.ins, M=C.model;
  const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
  const xy=n=>{try{if(!n)return null;const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  const out={tired:num(M.tiredValue()), total:num(M.totalTiredTimes), curSelect:num(M.curSelectMapId),
    preMapId:num(M.preMapId), helpMapId:num(M.helpMapId), pathToMapId:num(M.pathToMapId)};
  try{ out.meId=String(com.game.model.UserObj.ins.playerInfo.personId||''); }catch(e){};
  const info=M._neutralMapBossInfo; const vos=[];
  try{ if(info&&info.vos){ for(const k of Object.keys(info.vos)){ const v=info.vos[k];
    vos.push({mapId:num(v.mapId),isDead:!!v.isDead,curHp:num(v.curHp),maxHp:num(v.maxHp),
      ownerPlayerId:v.ownerPlayerId?String(v.ownerPlayerId):null,reliveTime:num(v.reliveTime),battlingNum:num(v.battlingNum)}); } } }catch(e){}
  out.vos=vos;
  try{ const mc=com.game.map.control.MapControl.ins;
    out.map={id:mc.curMapCfg&&mc.curMapCfg.id,name:mc.curMapCfg&&mc.curMapCfg.name,
      isKFBoss:mc.isKFBoss?mc.isKFBoss():null,isKFBossFight:mc.isKFBossFight?mc.isKFBossFight():null};
    const logic=mc.curMapLogic;
    if(logic){ out.logic={hasPass:!!('m_pass' in logic),pass:!!logic.m_pass,
      ownerName:logic.m_ownerName||null,ownerPlayerId:logic.m_ownerPlayerId?String(logic.m_ownerPlayerId):null,
      mainPlayer:logic.m_mainPlayer?String(logic.m_mainPlayer.id):null,
      mainName:logic.m_mainPlayer&&logic.m_mainPlayer.roleInfos&&logic.m_mainPlayer.roleInfos[0]?logic.m_mainPlayer.roleInfos[0].nickName:null,
      owner:logic.m_owner?String(logic.m_owner.id):null,
      ownerNick:logic.m_owner&&logic.m_owner.roleInfos&&logic.m_owner.roleInfos[0]?logic.m_owner.roleInfos[0].nickName:null,
      playerNum:logic.m_playerNum,pkKeys:logic.m_pkHps?Object.keys(logic.m_pkHps):null,inspireTimes:logic.m_inspireTimes}; }
  }catch(e){ out.mapErr=String(e); }
  try{ const B=com.game.boss.BossModel.ins; const RL=com.game.model.RoleList.ins;
    const bid=B&&B.bossId; out.bossId=bid!=null?String(bid):null;
    if(bid!=null){ const r=RL&&RL.getRole?RL.getRole(bid):null; if(r&&r.info){
      let mh=null; try{ mh=num(r.info.getAttriute('MAXHP')); }catch(e){}
      out.boss={hp:num(r.info.HP!==undefined?r.info.HP:r.info._HP),maxHp:mh}; } }
    const p=RL&&RL.player; if(p&&p.info){ let mh=null; try{ mh=num(p.info.getAttriute('MAXHP')); }catch(e){}
      out.me={hp:num(p.info.HP!==undefined?p.info.HP:p.info._HP),maxHp:mh,dead:!!p.info.dead||!!p.info.isDead}; }
  }catch(e){ out.bossErr=String(e); }
  try{ const ep=C._endPanel; const p=C._enterPanel; const fp=C._fightPanel; const bfp=C._bossFightPanel;
    out.panels={enter:!!(p&&p.isOpen),fight:!!(fp&&fp.isOpen),bossFight:!!(bfp&&bfp.isOpen),end:!!(ep&&ep.isOpen)};
    if(ep&&ep.isOpen){ let items=[], items2=[];
      const norm=arr=>arr.slice(0,30).map(x=>{ if(x&&typeof x==='object'){ const it=x.itemData||{}; return {num:num(x.num),modelId:num(x.modelId||it.id),name:x.name||it.chinaname||null}; } return x; });
      try{ if(ep.list&&ep.list.array) items=norm(ep.list.array.map(x=>(Array.isArray(x)?x[0]:x))); }catch(e){}
      try{ if(ep.list1&&ep.list1.array) items2=norm(ep.list1.array.map(x=>(Array.isArray(x)?x[0]:x))); }catch(e){}
      out.end={txtName:ep.txtName?String(ep.txtName.innerHTML||ep.txtName.text||''):null,
        listLen:items.length,listItems:items,list2Len:items2.length,list2Items:items2,
        quitLabel:ep.btn_quit?String(ep.btn_quit.label||ep.btn_quit.text||''):null,
        quitVisible:ep.btn_quit?!!ep.btn_quit.visible:null,quitXY:xy(ep.btn_quit)};
    }
    if(p&&p.isOpen){ out.enterPanel={tiredLabel:p.label_tired?String(p.label_tired.text||''):null,
      selectedIndex:p.list?p.list.selectedIndex:null,mapList:p.mapList,enterXY:xy(p.enterBtn)}; }
  }catch(e){ out.panelErr=String(e); }
  try{ const eq=M._equips; if(eq){ out.rewards=[]; const BC=com.game.bag.model.BagCfgObj.ins;
    for(const k of Object.keys(eq)){ try{ const it=eq[k]; const mid=num(it.itemModeId||(it.item&&it.item.itemModelId));
      let nm=it.name||(it.item&&it.item.chinaname)||null;
      if(!nm && mid!=null){ try{ const c=BC.getItemById(parseInt(mid)); if(c) nm=c.chinaname||c.name||null; }catch(e){} }
      out.rewards.push({k:k,num:num(it.num)||1,modelId:mid,name:nm}); }catch(e){} } } }catch(e){}
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_KFBOSS_FIND_GRAB = r"""() => { try {
  const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const pt=n=>{try{const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(p.x*sx),Math.round(p.y*sy)];}catch(e){return null;}};
  const t=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(!s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();if(!s&&n.label)s=String(n.label);return s;}catch(e){return '';}};
  const seen=new Set(); let found=null;
  const subTxt=(n,d)=>{ if(!n||d>4) return ''; let s=t(n); let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const c of ch) s+=' '+subTxt(c,d+1); return s; };
  const walk=(n,d,p)=>{if(!n||seen.has(n)||d>26||found)return;seen.add(n); if(!effVis(n))return;
    let nm='';try{nm=n.name||'';}catch(e){}; let uf='';try{uf=n._uiFileName||'';}catch(e){}
    const pp=p+'/'+(nm||uf||'?');
    let click=false;try{click=!!(n._events&&n._events.click);}catch(e){}
    if(click){
      const st=subTxt(n,0); let src='';
      try{ if(n._events&&n._events.click&&n._events.click.length) src=String(n._events.click[0].method||n._events.click[0].caller||''); }catch(e){}
      if(/grab|challenge|qiang|snatch/i.test(nm) || st.includes('抢夺') || /onGrab|challengeOwner/.test(src)){
        found={xy:pt(n),nm:nm,t:st.slice(0,40),p:pp}; return;
      }
    }
    let ch=null;try{ch=n._childs||null;}catch(e){};if(ch)for(const x of ch)walk(x,d+1,pp);
  };
  walk(st,0,'');
  return {found:found};
} catch(e){ return {err:String(e)}; } }"""

JS_DIVPVP_STATE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const C=com.game.divinityPvp.DivinityPvpControl.ins; const M=C._model;
  const self=M._selfInfo||{};
  const extra=M._extraInfo||{};
  return {checkInGame:!!(C.checkInGamePanel&&C.checkInGamePanel()),
    curTotalState:num(M.curTotalState), curCityInfo:M.curCityInfo,
    inFight:!!(M.inFight!==undefined?M.inFight:M._inFight), inFight2:!!(M.inFight2!==undefined?M.inFight2:M._inFight2),
    isNewSeason:!!M.isNewSeason, schedule:M.schedule||null,
    usePoolTimes:num(M.usePoolTimes), useOutofBattleTimes:num(M.useOutofBattleTimes),
    useTeleportTimes:num(M.useTeleportTimes), firstToDead:!!M.firstToDead,
    cityCount:M._cityInfoMap?Object.keys(M._cityInfoMap).length:0,
    playerCount:M._playerInfoMap?Object.keys(M._playerInfoMap).length:0,
    hasSelfInfo:!!M._selfInfo,
    self:{cityId:num(self.cityId),status:num(self.status),countryId:num(self.countryId),
      attackCityId:num(self.attackCityId),roadsLen:(self.roads||[]).length},
    extra:{reliveTimes:num(extra.reliveTimes),todayBuyTimes:num(extra.todayBuyTimes),
      weekFreeUsed:num(extra.weekFreeUsed),weekFreeUsedRole:num(extra.weekFreeUsedRole),
      isAutoAttack:!!extra.isAutoAttack,smallSeasonId:num(extra.smallSeasonId)},
    gamePanelOpen:!!(C._gamePanel&&C._gamePanel.isOpen)};
} catch(e){ return {err:String(e)}; } }"""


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
        ok, dt, ps = await _open_soulroad_panel(page, log)
        log(f"[soulroad_battle] open ok={ok} dt={dt}s panels={ps}")
        if not ok:
            result.update(status="no_entry", reason="点击入口(25,492)未打开 X5_SoulRoadPanel")
            return result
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
    # 按账号当前已解锁章节挑战（不再硬编码第 45 章；兼容进度不同的账号）
    target_chapter = int(cur.get("chapter") or 0) or int(chapter_id)
    first_stage = pick_soul_road_first_stage(stages, chapter=target_chapter, mode=mode)
    result["state_before"] = {
        "control_index": ctrl.get("index"), "model_is_normal": model0.get("isNormal"),
        "current_chapter": cur, "stages_count": len(stages), "first_stage": first_stage,
        "chapter_vo": next((x for x in (model0.get("chapterIds") or []) if x.get("chapter") == target_chapter), None),
    }
    _write_json(out_dir, "state_before.json", st0)
    if ctrl.get("index") != want_index or bool(model0.get("isNormal")) != (mode != "hard"):
        result.update(status="tab_mismatch", reason=f"页签未达预期: want={want_index}, got={ctrl.get('index')}/{model0.get('isNormal')}")
        await _close_all(page, log)
        return result
    if not first_stage:
        result.update(ok=True, status="skipped_no_stage",
                      reason=f"当前章 {target_chapter} 无可用关卡（stages={len(stages)}），跳过不视为失败")
        await _close_all(page, log)
        return result
    result["chapter_target"] = target_chapter
    result["first_stage"] = first_stage

    # 读面板首格（当前第 45 章第一关卡片）坐标与数据
    items = await page.evaluate(r"""() => { try {
      const C=com.game.soulroad.control.SoulRoadControl.ins; const p=C&&C.panel; if(!p) return {err:'no panel'};
      const L=window.Laya, st=L.stage; const sx=273/(st.width||576), sy=519/(st.height||1096);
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
    if int(target_item.get("chapter") or 0) not in (0, int(target_chapter)):
        result.update(status="target_mismatch", reason=f"首格不是当前第{target_chapter}章关卡: {target_item}")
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
                      reason=(f"dry_run 只读：第{target_chapter}章第一关 {target_item.get('fullname')} 详情已打开，"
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
            xy = None
            # 结算按钮可能稍晚渲染/文本未暴露：轮询「确认」，超时后用已校准坐标 (179,344)
            for _ in range(12):
                xy = await _click_text_prefix(page, "确认", panel="X5_SoulRoadResultPanel", log=log)
                if xy:
                    break
                await page.wait_for_timeout(500)
            if not xy:
                xy = [179, 344]
                log("[soulroad_battle] 未定位到确认文字，使用结算确认坐标 @(179,344)（不点伤害统计/复活）")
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
    first_after = pick_soul_road_first_stage(stages1, chapter=target_chapter, mode=mode)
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
                      reason=(f"斗罗之路{'困难' if mode == 'hard' else '普通'}第{target_chapter}章第一关（{target_item.get('fullname')}）"
                              f"挑战 1 次：战报 result={(report or {}).get('result')} time={(report or {}).get('time')}，"
                              f"结算「{summary.get('title')}」重复通关无奖励={summary.get('repeated_no_reward')}，"
                              f"剧情推进 {talk_clicks} 次，确认点击={confirm_clicked}；"
                              f"面板显示次数/消耗={detail_costs}（无消耗要求），资源Δ={rdelta}，背包Δ={bdelta or '无'}"))
    else:
        result.update(ok=False, status="timeout" if reason_code == "timeout" else reason_code,
                      reason=f"未等到结算面板（reason={reason_code}, talk_clicks={talk_clicks}, steps={len(flow)}）")
    return result


# ────────────────────────── 10) 世界首领（NeutralBoss）只读门禁 ──────────────────────────

async def _world_boss_safe_exit(page, log=print):
    """世界首领安全退出：仅调用公开 exitMap/reqExitNeutralMap 回城/关面板，不点复活/购买/钻石。"""
    out = {}
    try:
        r = await page.evaluate(r"""() => { try {
          const nc=com.game.neutral.NeutralControl.ins; const out=[];
          try{ if(nc.exitMap){ nc.exitMap(); out.push('exitMap'); } }catch(e){ out.push('exitMap_err:'+String(e)); }
          try{ if(nc.closeRelivePanel){ nc.closeRelivePanel(); } }catch(e){}
          return out; } catch(e){ return [String(e)]; } }""")
        out["exitMap"] = r
        log(f"[world_boss] exitMap -> {r}")
    except Exception as e:
        out["exitMap_err"] = str(e)
    await page.wait_for_timeout(1500)
    try:
        r2 = await page.evaluate(r"""() => { try {
          const nc=com.game.neutral.NeutralControl.ins;
          if(nc.reqExitNeutralMap){ nc.reqExitNeutralMap(); return 'reqExitNeutralMap'; }
          return 'none'; } catch(e){ return String(e); } }""")
        out["reqExit"] = r2
        log(f"[world_boss] reqExitNeutralMap -> {r2}")
    except Exception as e:
        out["reqExit_err"] = str(e)
    await page.wait_for_timeout(3000)
    try:
        ps = await _panels(page)
        extra = [p for p in ps if p in ("X5_CueBox", "X5_CommonHintBox", "X5_NeutralBossEndPanel",
                                        "X5_NeutralBossFightPanel", "X5_NeutralFightPanel")]
        if extra:
            await _close_all(page, log)
        out["panels"] = await _panels(page)
    except Exception as e:
        out["close_err"] = str(e)
    return out


async def world_boss_challenge_once(page, ts, out_dir, log=print, dry_run=False, max_wait_s=180):
    """世界首领入口：主界面图标(16,196)→X5_WorldBossPage→世界首领页签(131,464)→X5_NeutralBossPage。

    读取疲劳值/存活 BOSS/进入按钮；仅当 gate 免费、非 dry_run 且当日尚未消耗疲劳时：
    按运行时存活列表选最低 mapId → 切分组页签并滚动/点选目标 → 动态定位「进 入」→ 中转图自动寻路
    → 目标 BOSS 地图自动战斗 → 等结算面板 → 点免费「退 出」→ exitMap/reqExitNeutralMap 回城。
    安全边界：每日仅自动挑战 1 次（tired>=1 记 already_done 不重复进入）；不买疲劳、不点复活/购买/钻石。
    """
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": "world_boss_challenge", "ok": False, "status": "init", "reason": "",
              "dry_run": bool(dry_run), "entry": {"icon": [16, 196], "tab": [131, 464]}}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    res0 = before.get("resources") or {}
    result["resources_before"] = res0
    # 先读疲劳（不打开面板）：满则直接 skipped_fatigue_full
    try:
        st_early = await page.evaluate(JS_WORLD_BOSS_ENTRY)
    except Exception as e:
        st_early = {"err": str(e)}
    if not st_early.get("err"):
        try:
            tired_e = int(st_early.get("tired") or 0)
            total_e = int(st_early.get("total") or 0)
        except (TypeError, ValueError):
            tired_e, total_e = 0, 0
        result["fatigue_early"] = {"tired": tired_e, "total": total_e}
        if total_e > 0 and tired_e >= total_e:
            result.update(ok=True, status="skipped_fatigue_full",
                          reason=f"世界首领疲劳值已满 {tired_e}/{total_e}（不购买不进入，未点击）")
            _write_json(out_dir, "result.json", result)
            return result
    ps = await _panels(page)
    if "X5_WorldBossPage" not in ps:
        opened = False
        attempts = []
        matches, all_icons = await _find_main_icon(
            page, ["1007", "worldboss", "world_boss", "世界首领"], log=log)
        for m in matches[:4]:
            xy = m.get("c")
            if not xy:
                continue
            attempts.append({"entry": "tree", "nm": m.get("nm"), "sk": m.get("sk"),
                             "t": m.get("t"), "xy": xy})
            await page.mouse.click(xy[0], xy[1])
            ok, dt, ps = await _wait_panel(page, "X5_WorldBossPage", 5.0, log)
            log(f"[world_boss] tree icon {m.get('nm') or m.get('sk') or m.get('t')} @{xy} ok={ok} panels={ps}")
            if ok:
                opened = True
                break
            await _close_all(page, log)
        if not opened:
            attempts.append({"entry": "fallback", "xy": [16, 196]})
            await page.mouse.click(16, 196)
            ok, dt, ps = await _wait_panel(page, "X5_WorldBossPage", 6.0, log)
            log(f"[world_boss] fallback (16,196) ok={ok} dt={dt}s panels={ps}")
            opened = bool(ok)
        result["entry_attempts"] = attempts
        if not opened:
            await _close_all(page, log)
            result.update(ok=True, status="skipped_no_entry",
                          reason=f"未找到世界首领入口/未打开 X5_WorldBossPage（运行时树候选 {len(matches)} 个）",
                          icon_candidates=[{"nm": m.get("nm"), "t": m.get("t"), "xy": m.get("c")}
                                           for m in matches[:6]],
                          clickable_icons_sample=[{"nm": x.get("nm"), "t": x.get("t"), "c": x.get("c")}
                                                  for x in all_icons[:12]])
            _write_json(out_dir, "result.json", result)
            return result
        await page.wait_for_timeout(1800)
    # 世界首领页签：优先运行时树按文本定位，回退坐标；失败按 skipped_no_entry 不算失败
    tab_xy = None
    tab_source = "runtime_text"
    try:
        tab_xy = await _click_text_prefix(page, "世界首领", panel="X5_WorldBossPage", log=log)
    except Exception:
        tab_xy = None
    if not tab_xy:
        tab_xy = [131, 464]
        tab_source = "fallback"
    result["entry"]["tab"] = list(tab_xy)
    result["entry"]["tab_source"] = tab_source
    await page.mouse.click(tab_xy[0], tab_xy[1])
    ok2, dt2, ps2 = await _wait_panel(page, "X5_NeutralBossPage", 10.0, log)
    log(f"[world_boss] neutral tab ok={ok2} dt={dt2}s panels={ps2}")
    if not ok2:
        await _close_all(page, log)
        result.update(ok=True, status="skipped_no_entry",
                      reason=f"未找到/未打开世界首领面板 X5_NeutralBossPage（tab_xy={tab_xy}，panels={ps2}）")
        _write_json(out_dir, "result.json", result)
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
    # 每日仅自动挑战 1 次：若当日疲劳已消耗（例如已手动打过/之前跑过），不重复进入/不买疲劳
    if int(st.get("tired") or 0) >= 1:
        result.update(ok=True, status="already_done",
                      reason=(f"当日世界首领疲劳已消耗 {st.get('tired')}/{st.get('total')}；"
                              "本步骤每日仅自动挑战 1 次（首次免费），不重复进入、不买疲劳、不复活；未点击任何按钮"))
        await _close_all(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    if not alive_pick:
        result.update(ok=True, status="skipped_no_alive_boss", reason="无存活世界首领目标，未进入不购买")
        await _close_all(page, log)
        return result
    target = int(alive_pick["mapId"])
    boss_hp_start = int(alive_pick.get("curHp") or alive_pick.get("maxHp") or 0)
    result["target"] = alive_pick
    result["boss_hp_start"] = boss_hp_start
    log(f"[world_boss] 目标 mapId={target} curHp={alive_pick.get('curHp')}/{alive_pick.get('maxHp')}")

    # 1) 切到目标所在分组页签（5=丛林猛兽 203xx / 4=洪荒异兽 204xx / 3=上古神兽 205xx）并校验列表含目标
    pg = None
    tab_used = None
    for tab_id, txy in (("5", (61, 398)), ("4", (139, 398)), ("3", (216, 398))):
        await page.mouse.click(txy[0], txy[1])
        await page.wait_for_timeout(1300)
        pg = await page.evaluate(JS_WORLD_BOSS_PAGE, target)
        if pg.get("found") and int(pg.get("target_idx", -1)) >= 0:
            tab_used = tab_id
            break
    _write_json(out_dir, "select_page.json", pg or {})
    if not pg or not pg.get("found") or int(pg.get("target_idx", -1)) < 0:
        result.update(status="select_failed", reason=f"目标 BOSS {target} 不在任何分组列表: {pg}")
        await _close_all(page, log)
        return result
    idx = int(pg["target_idx"])
    sc = await page.evaluate(JS_WORLD_BOSS_SCROLL, target)
    await page.wait_for_timeout(700)
    pg2 = await page.evaluate(JS_WORLD_BOSS_PAGE, target)
    cell = next((c for c in (pg2.get("cells") or [])
                 if int(c.get("mapId") or 0) == target and c.get("vis") and c.get("xy")), None)
    log(f"[world_boss] tab={tab_used} idx={idx} scroll={sc} cell={cell}")
    if cell:
        await page.mouse.click(cell["xy"][0], cell["xy"][1])
        await page.wait_for_timeout(900)
    st_sel = await page.evaluate(JS_WORLD_BOSS_ENTRY)
    if int(st_sel.get("curSelectMapId") or 0) != target:
        r = await page.evaluate(JS_WORLD_BOSS_FORCE_SELECT, target)
        await page.wait_for_timeout(800)
        st_sel = await page.evaluate(JS_WORLD_BOSS_ENTRY)
        log(f"[world_boss] fallback force select {r} -> curSelect={st_sel.get('curSelectMapId')}")
    if int(st_sel.get("curSelectMapId") or 0) != target:
        result.update(status="select_failed",
                      reason=f"选择存活目标 {target} 失败: curSelect={st_sel.get('curSelectMapId')}")
        await _close_all(page, log)
        return result
    if int(st_sel.get("tired") or 0) >= int(st_sel.get("total") or 0):
        result.update(ok=True, status="skipped_fatigue_full", reason="进入前疲劳值已满，未进入不购买")
        await _close_all(page, log)
        return result
    pg3 = await page.evaluate(JS_WORLD_BOSS_PAGE, target)
    ebtn = pg3.get("enter_xy") or [137, 290]
    target_name = ((st_sel.get("curMapConfig") or {}).get("name") or "")
    result["enter_xy"] = ebtn
    result["target_name"] = target_name
    log(f"[world_boss] 点击进入 @{ebtn}（tired {st_sel.get('tired')}/{st_sel.get('total')}）")
    await page.mouse.click(ebtn[0], ebtn[1])

    # 2) 中转图自动寻路 → 目标 BOSS 地图自动战斗 → 等待结算面板（不点任何复活/购买/钻石）
    t0 = time.time()
    last_sig = ""
    flow = []
    end_seen = False
    end_state = None
    relive_seen = False
    while time.time() - t0 < float(max_wait_s):
        await page.wait_for_timeout(1500)
        fs = await page.evaluate(JS_WORLD_BOSS_FIGHT)
        el = round(time.time() - t0, 1)
        lg = fs.get("logic") or {}
        sig = json.dumps({
            "m": (fs.get("map") or {}).get("id"), "panels": fs.get("panels"),
            "end": fs.get("end_present"), "relive": fs.get("relive_panels"),
            "tired": (fs.get("neutral") or {}).get("tired"), "pass": lg.get("m_pass"),
            "owner": lg.get("m_ownerName"), "end_texts": (fs.get("end") or {}).get("texts"),
        }, ensure_ascii=False, sort_keys=True)
        if sig != last_sig:
            log(f"[world_boss:{el}s] map={fs.get('map')} neutral={fs.get('neutral')} "
                f"control={fs.get('control')} logic={lg} panels={fs.get('panels')}")
            if fs.get("end_present"):
                log(f"[world_boss] end texts={(fs.get('end') or {}).get('texts')} "
                    f"buttons={[(b.get('nm'), b.get('tx'), b.get('c')) for b in ((fs.get('end') or {}).get('buttons') or [])][:20]}")
            if fs.get("relive_panels"):
                log(f"[world_boss] 检测到复活面板 {fs.get('relive_panels')} -> 拒绝一切复活/购买/钻石，不点击")
            last_sig = sig
        flow.append({"t": el, "map": fs.get("map"), "neutral": fs.get("neutral"),
                     "logic": lg, "panels": fs.get("panels")})
        if fs.get("relive_panels"):
            relive_seen = True
            break
        if fs.get("end_present") or lg.get("m_pass") is True:
            await page.wait_for_timeout(1500)
            fs2 = await page.evaluate(JS_WORLD_BOSS_FIGHT)
            end_state = fs2
            end_seen = True
            log(f"[world_boss:{el}s] END map={fs2.get('map')} neutral={fs2.get('neutral')} "
                f"control={fs2.get('control')} end_texts={(fs2.get('end') or {}).get('texts')}")
            await _shot(page, out_dir, "end.png")
            _write_json(out_dir, "end_state.json", fs2)
            break
    result["flow"] = flow[-40:]
    result["relive_seen"] = relive_seen
    _write_json(out_dir, "flow.json", flow[-40:])

    if relive_seen:
        result.update(ok=True, status="skipped_relive_blocked",
                      reason="世界首领战斗中检测到复活面板，按安全边界不点击任何复活/购买/钻石，已安全中止回城")
        result["exit"] = await _world_boss_safe_exit(page, log)
        _write_json(out_dir, "result.json", result)
        return result

    # 3) 结算：点免费「退 出」→ exitMap/reqExitNeutralMap 回主城
    end = (end_state or {}).get("end") or {}
    end_texts = end.get("texts") or []
    end_btns = end.get("buttons") or []
    exit_btn = None
    for b in end_btns:
        tx = re.sub(r"\s+", "", str(b.get("tx") or b.get("nm") or ""))
        if any(k in tx for k in ("退出", "离开", "返回", "关闭", "确定", "确认")) and not any(
                w in tx for w in ("复活", "购买", "钻石", "鼓舞", "再来")):
            exit_btn = b
            break
    if exit_btn and exit_btn.get("c"):
        log(f"[world_boss] 点击结算退出（免费，非复活） {exit_btn}")
        await page.mouse.click(exit_btn["c"][0], exit_btn["c"][1])
        await page.wait_for_timeout(2500)
    elif end_seen:
        log("[world_boss] 未找到免费退出按钮，等待后调用 exitMap 兜底")
        await page.wait_for_timeout(1500)
    exit_info = await _world_boss_safe_exit(page, log)
    result["exit"] = exit_info

    # 4) 结算后读取疲劳/资源，校验无安全违规
    st_after = await page.evaluate(JS_WORLD_BOSS_ENTRY)
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    res1 = after.get("resources") or {}
    res_delta = {k: (res1.get(k) or 0) - (res0.get(k) or 0) for k in ("diamond", "gold", "coin", "level")}
    result["resources_after"] = res1
    result["resource_delta"] = res_delta
    result["tired_before"] = st.get("tired")
    result["tired_after"] = st_after.get("tired")
    result["total"] = st_after.get("total")
    result["end_texts"] = end_texts[:60]
    result["end_buttons"] = [{"nm": b.get("nm"), "tx": b.get("tx"), "c": b.get("c")} for b in end_btns[:30]]
    if any(int(res_delta.get(k) or 0) < 0 for k in ("diamond", "gold", "coin")):
        result.update(ok=False, status="safety_violation",
                      reason=f"世界首领战斗期间资源减少（疑似付费/复活）: {res_delta}")
        _write_json(out_dir, "result.json", result)
        return result
    lg_end = (end_state or {}).get("logic") or {}
    me_name = str(((end_state or {}).get("me") or {}).get("name") or "")
    owner_name = str(lg_end.get("m_ownerName") or "")
    owner_is_me = bool(me_name and owner_name and owner_name == me_name)
    try:
        tb = int(st.get("tired") or 0)
        ta = int(st_after.get("tired") or 0)
        fatigue_ok = (ta == tb + 1)
    except Exception:
        tb = ta = None
        fatigue_ok = False
    rewards_ok = any(k in "".join(end_texts) for k in ("获得魂环", "获得物品", "退 出", "退出"))
    if end_seen and fatigue_ok and owner_is_me and rewards_ok:
        damage = boss_hp_start
        result["damage"] = damage
        result["owner_name"] = owner_name
        result["rewards"] = {"texts": end_texts[:30], "icons": [b for b in end_btns if b.get("nm") == "rwItem"][:12]}
        result.update(ok=True, status="executed",
                      reason=(f"世界首领 1 次免费挑战：目标 mapId={target} {target_name} "
                              f"BOSS血量 {boss_hp_start}→0（击杀归属 {owner_name}，伤害 {damage}），"
                              f"疲劳 {tb}→{ta}/{st_after.get('total')}，结算「{'/'.join(end_texts[:4])}」，"
                              f"资源Δ={res_delta}，未购买疲劳/未复活"))
    elif not end_seen:
        result.update(ok=False, status="timeout", reason=f"世界首领 {max_wait_s}s 内未等到结算面板（未点复活/购买）")
    else:
        problems = []
        if not fatigue_ok:
            problems.append(f"疲劳值未按预期 +1: {tb}->{ta}")
        if not owner_is_me:
            problems.append(f"击杀归属非本人: owner={owner_name} me={me_name}")
        if not rewards_ok:
            problems.append(f"结算面板未检测到奖励文案: {end_texts[:10]}")
        result.update(ok=False, status="verify_failed", reason="; ".join(problems) or "世界首领结算校验失败")
    _write_json(out_dir, "result.json", result)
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
        ok, dt, ps = await _open_soulroad_panel(page, log)
        log(f"[tangmen] open soulroad ok={ok} dt={dt}s panels={ps}")
        if not ok:
            result.update(status="no_entry", reason="点击斗罗之路入口(25,492)未打开 X5_SoulRoadPanel")
            return result
    st0 = await page.evaluate(JS_SOULROAD_STATE)
    idx0 = (st0.get("control") or {}).get("index")
    if idx0 != 2:
        # 实际页签顺序：1 普通(92,466) / 2 困难(139,466) / 3 唐门训练(234,466，带锁) / 4 外传(187,466)
        await page.mouse.click(234, 466)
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
        # 唐门训练页签当前带锁图标（icon_lock_4），未解锁时点击不切换属正常，跳过不视为失败
        result.update(ok=True, status="skipped_locked",
                      reason=f"唐门/训练页签未解锁（点击(234,466)后 index={idx1}，页签带锁），按边界跳过不视为失败")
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


# ────────────────────────── 10) 神魂祈愿（免费 1 次） ──────────────────────────

async def soulpray_once(page, ts, out_dir, log=print, dry_run=False):
    """神魂祈愿：确认 freeTime>0 后调用 1 次免费祈愿，校验次数/奖励/资源无消耗；付费祈愿不碰。"""
    step = "soulpray"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run)}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    st0 = await page.evaluate(JS_SOULPRAY_STATE)
    _write_json(out_dir, "before_state.json", st0)
    if st0.get("err"):
        result.update(status="read_error", reason=f"读取祈愿状态失败: {st0.get('err')}")
        return result
    m0 = st0.get("model") or {}
    gate = evaluate_soulpray_gate(m0.get("freeTime"), m0.get("itemCount"),
                                  m0.get("usedTimes"), m0.get("totalTimes"))
    _write_json(out_dir, "gate.json", gate)
    result["gate"] = gate
    result["before"] = {"model": m0, "resources": before.get("resources"),
                        "fightPower": before.get("fightPower")}
    log(f"[soulpray] gate free={gate.get('free')} freeTime={m0.get('freeTime')} used={m0.get('usedTimes')} "
        f"total={m0.get('totalTimes')} itemCount={m0.get('itemCount')} -> {gate.get('reason')}")
    if not gate.get("free"):
        result.update(ok=True, status="skipped_no_free", reason=gate["reason"])
        return result
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=f"dry_run 只读：免费次数 {m0.get('freeTime')}>0，未打开面板/未祈愿/未消耗任何资源")
        return result

    ps = await _panels(page)
    if "X5_PrayPanel" not in ps:
        opened = False
        attempts = []
        matches, all_icons = await _find_main_icon(
            page, ["10644", "soulpray", "pray", "祈愿"], log=log)
        for m in matches[:4]:
            xy = m.get("c")
            if not xy:
                continue
            attempts.append({"entry": "tree", "nm": m.get("nm"), "sk": m.get("sk"),
                             "t": m.get("t"), "xy": xy})
            await page.mouse.click(xy[0], xy[1])
            ok_open, dt, ps = await _wait_panel(page, "X5_PrayPanel", 5.0, log)
            log(f"[soulpray] tree icon {m.get('nm') or m.get('sk') or m.get('t')} @{xy} ok={ok_open} panels={ps}")
            if ok_open:
                opened = True
                break
            await _close_all(page, log)
        if not opened:
            attempts.append({"entry": "fallback", "xy": [48, 163]})
            await page.mouse.click(48, 163)
            ok_open, dt, ps = await _wait_panel(page, "X5_PrayPanel", 6.0, log)
            log(f"[soulpray] fallback (48,163) ok={ok_open} dt={dt}s panels={ps}")
            opened = bool(ok_open)
        result["entry_attempts"] = attempts
        if not opened:
            await _close_all(page, log)
            result.update(ok=True, status="skipped_no_entry",
                          reason=f"未找到神魂祈愿入口/未打开 X5_PrayPanel（运行时树候选 {len(matches)} 个）",
                          icon_candidates=[{"nm": m.get("nm"), "t": m.get("t"), "xy": m.get("c")}
                                           for m in matches[:6]],
                          clickable_icons_sample=[{"nm": x.get("nm"), "t": x.get("t"), "c": x.get("c")}
                                                  for x in all_icons[:12]])
            _write_json(out_dir, "result.json", result)
            return result
    await page.wait_for_timeout(700)
    vis0 = await _vis(page)
    _write_json(out_dir, "panel_vis.json", vis0)
    await _shot(page, out_dir, "panel.png")
    st1 = await page.evaluate(JS_SOULPRAY_STATE)
    _write_json(out_dir, "panel_state.json", st1)
    m1 = st1.get("model") or {}
    p1 = st1.get("panel") or {}
    texts0 = _texts(vis0)
    result["panel"] = {"texts": texts0[:80], "buttons": _panel_buttons(vis0), "state": st1}
    if not st1.get("panelOpen"):
        result.update(status="panel_closed", reason="X5_PrayPanel 未处于打开状态")
        return result
    if (m1.get("freeTime") or 0) <= 0 or not p1.get("freeBoxVis") or p1.get("costBoxVis"):
        result.update(status="gated_paid_panel",
                      reason=(f"祈愿面板免费条件不满足: freeTime={m1.get('freeTime')}, "
                              f"freeBoxVis={p1.get('freeBoxVis')}, costBoxVis={p1.get('costBoxVis')}"))
        await _close_all(page, log)
        return result

    xy = p1.get("prayXY") or [136, 408]
    log(f"[soulpray] 点击祈愿按钮 @{xy}（freeTime={m1.get('freeTime')}，仅 1 次）")
    await page.mouse.click(xy[0], xy[1])
    await page.wait_for_timeout(900)
    visd = await _vis(page)
    _write_json(out_dir, "dialog_vis.json", visd)
    psd = await _panels(page)
    dtexts = _texts(visd)
    dbuttons = _panel_buttons(visd)
    result["dialog"] = {"panels": psd, "texts": dtexts[:60], "buttons": dbuttons}
    blocked = [w for w in ("钻石", "购买", "付费", "充值", "复活", "商城", "支付")
               if any(w in x for x in dtexts)]
    if blocked:
        result.update(status="safety_violation", reason=f"祈愿确认框出现付费禁词 {blocked}，中止不点击")
        await _close_all(page, log)
        return result
    confirm_btn = next((b for b in dbuttons
                        if any(k in re.sub(r"\s+", "", str(b.get("txt") or "")) for k in ("确定", "确认"))), None)
    cxy = confirm_btn.get("c") if confirm_btn else None
    if "X5_CueBox" in psd and not cxy:
        cxy = await _click_text_prefix(page, "确定", panel="X5_CueBox", log=log)
        if not cxy:
            cxy = await _click_text_prefix(page, "确认", panel="X5_CueBox", log=log)
    if "X5_CueBox" not in psd or not cxy:
        result.update(status="no_confirm",
                      reason=f"未出现确认弹框/确定按钮（panels={psd}，buttons={[b.get('txt') for b in dbuttons]}）")
        await _close_all(page, log)
        return result
    log(f"[soulpray] 点击确认 {confirm_btn or cxy}")
    await page.mouse.click(cxy[0], cxy[1])

    end_seen = False
    for _ in range(24):
        await page.wait_for_timeout(500)
        st_now = await page.evaluate(JS_SOULPRAY_STATE)
        if st_now.get("endOpen"):
            end_seen = True
            break
    await page.wait_for_timeout(800)
    vis_end = await _vis(page)
    _write_json(out_dir, "end_vis.json", vis_end)
    await _shot(page, out_dir, "end.png")
    st_end = await page.evaluate(JS_SOULPRAY_STATE)
    _write_json(out_dir, "end_state.json", st_end)
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    res0 = before.get("resources") or {}
    res1 = after.get("resources") or {}
    res_delta = {k: (res1.get(k) or 0) - (res0.get(k) or 0)
                 for k in ("diamond", "gold", "coin", "level")}
    end_texts = _texts(vis_end)
    sm = summarize_soulpray_result(m0, st_end.get("model") or {},
                                   dialog_texts=dtexts, end_texts=end_texts,
                                   resource_delta=res_delta)
    result.update({
        "after": {"model": st_end.get("model"), "resources": res1,
                  "fightPower": after.get("fightPower")},
        "resource_delta": res_delta,
        "end_seen": bool(st_end.get("endOpen") or end_seen),
        "end_texts": end_texts[:80],
        "summary": sm,
        "end_panel": st_end.get("end"),
    })
    if any(v for v in res_delta.values()):
        result.update(ok=False, status="safety_violation",
                      reason=f"免费祈愿期间资源变化: {res_delta}")
    elif sm.get("ok"):
        result.update(ok=True, status="executed", reason=sm["reason"])
    else:
        result.update(ok=False, status=sm.get("status") or "verify_failed", reason=sm.get("reason"))
    await _close_all(page, log)
    await page.wait_for_timeout(500)
    result["panels_after_close"] = await _panels(page)
    return result


# ────────────────────────── 11) 神魂试炼（免费 1 层） ──────────────────────────

async def soultrial_once(page, ts, out_dir, log=print, dry_run=False, max_wait_s=420):
    """神魂试炼：读规则/消耗/剩余免费次数；仅 free>0 时进 1 层（默认左图高输出），观察结算并核对层数/奖励/次数。"""
    step = "soultrial"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run)}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    st0 = await page.evaluate(JS_SOULTRIAL_STATE)
    _write_json(out_dir, "before_state.json", st0)
    if st0.get("err"):
        result.update(status="read_error", reason=f"读取神魂试炼状态失败: {st0.get('err')}")
        return result
    vo0 = st0.get("vo") or {}
    max_t = int(st0.get("maxTimes") or 0)
    gate = evaluate_soultrial_gate(vo0, max_t)
    result["rules"] = st0.get("rules")
    result["config"] = {"maxTimes": max_t, "cost": st0.get("cfgCost"), "rounds": st0.get("cfgRounds")}
    result["before"] = {"vo": vo0, "state": st0.get("state"), "historyPass": st0.get("historyPass"),
                        "resources": before.get("resources"), "fightPower": before.get("fightPower")}
    result["gate"] = gate
    _write_json(out_dir, "gate.json", gate)
    log(f"[soultrial] gate free={gate.get('free')} remaining={gate.get('remaining')} "
        f"useTimes={vo0.get('useTimes')}/{max_t} rules={str(st0.get('rules'))[:220]}")
    if not gate.get("free"):
        result.update(ok=True, status="skipped_no_free", reason=gate["reason"])
        _write_json(out_dir, "result.json", result)
        return result

    ps = await _panels(page)
    if "X5_ThroneTrailEnterPanel" not in ps:
        await page.evaluate("() => { try { com.game.throneTrain.ThroneTrainControl.ins.openPanel(); } catch(e){} }")
        ok_open, dt, ps = await _wait_panel(page, "X5_ThroneTrailEnterPanel", 10.0, log)
        log(f"[soultrial] ThroneTrailEnterPanel ok={ok_open} dt={dt}s panels={ps}")
        if not ok_open:
            result.update(status="no_entry", reason="未打开神魂试炼面板（X5_ThroneTrailEnterPanel）")
            return result
    await page.wait_for_timeout(900)
    vis0 = await _vis(page)
    _write_json(out_dir, "panel_vis.json", vis0)
    await _shot(page, out_dir, "panel.png")
    st1 = await page.evaluate(JS_SOULTRIAL_STATE)
    _write_json(out_dir, "panel_state.json", st1)
    p1 = st1.get("panel") or {}
    texts0 = _texts(vis0)
    result["panel"] = {"texts": texts0[:90], "buttons": _panel_buttons(vis0), "state": st1}
    _write_json(out_dir, "panel_ui.json", {"texts": texts0[:200], "buttons": _panel_buttons(vis0)})
    if not p1.get("open"):
        result.update(status="panel_closed", reason="X5_ThroneTrailEnterPanel 未打开")
        return result
    # 面板读数更新门禁（含 2 倍挑战 enterTime）
    multi = max(1, int(p1.get("enterTime") or 1))
    gate2 = evaluate_soultrial_gate(vo0, max_t, multi_times=multi)
    result["gate_panel"] = gate2
    result["side"] = {"leftMapId": p1.get("mapCfg"), "selectIdx": p1.get("selectIdx"),
                      "enterTime": p1.get("enterTime"), "fightLabel": p1.get("fightLabel")}
    if not gate2.get("free"):
        result.update(ok=True, status="skipped_no_free", reason=gate2["reason"])
        await _close_all(page, log)
        return result
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry_run 只读：面板「{p1.get('numTxt')}」剩余次数 {gate2.get('remaining')}，"
                              f"规则={str(st0.get('rules', {}).get('5005410') or '')[:120]}，未选图/未进入/未消耗次数"))
        await _close_all(page, log)
        return result

    # 选左图（高输出）
    if p1.get("selectIdx") != 0:
        lxy = p1.get("leftXY") or [74, 231]
        log(f"[soultrial] 点击左图（高输出）@{lxy}")
        await page.mouse.click(lxy[0], lxy[1])
        await page.wait_for_timeout(900)
        st_sel = await page.evaluate(JS_SOULTRIAL_STATE)
        p_sel = st_sel.get("panel") or {}
        if p_sel.get("selectIdx") != 0:
            await page.mouse.click(74, 231)
            await page.wait_for_timeout(900)
            st_sel = await page.evaluate(JS_SOULTRIAL_STATE)
            p_sel = st_sel.get("panel") or {}
        log(f"[soultrial] selected idx={p_sel.get('selectIdx')} mapCfg={p_sel.get('mapCfg')} "
            f"fightLabel={p_sel.get('fightLabel')} enterTime={p_sel.get('enterTime')}")
        if p_sel.get("selectIdx") != 0:
            result.update(status="select_failed", reason=f"左图选择失败: {p_sel}")
            await _close_all(page, log)
            return result
        p1 = p_sel

    target_map = p1.get("mapCfg")
    fxy = p1.get("fightXY") or [137, 409]
    result["side"]["targetMapId"] = target_map
    result["side"]["consumed_expected"] = gate2.get("enterTime")
    # 记录点击前地图/回合/面板基线，用于「点击挑战后状态无变化」30 秒快速失败
    st_pre = await page.evaluate(JS_SOULTRIAL_STATE)
    base_map = (st_pre.get("map") or {}).get("id")
    base_state = st_pre.get("state") or {}
    base_panels = sorted(await _panels(page))
    fast_fail_s = 30.0
    result["fast_fail_s"] = fast_fail_s
    log(f"[soultrial] 点击挑战 @{fxy}（目标地图 {target_map}，预计消耗免费次数 {gate2.get('enterTime')}；"
        f"若 {int(fast_fail_s)}s 内状态无变化将快速超时）")
    await page.mouse.click(fxy[0], fxy[1])

    t0 = time.time()
    last_sig = ""
    end_seen = False
    safety_hit = None
    fast_fail = False
    moved = False
    flow = []
    for _ in range(max(30, int(max_wait_s / 2))):
        await page.wait_for_timeout(2000)
        st = await page.evaluate(JS_SOULTRIAL_STATE)
        ps_now = await _panels(page)
        el = round(time.time() - t0, 1)
        cur_st = st.get("state") or {}
        cur_map = (st.get("map") or {}).get("id")
        sig = json.dumps({"map": cur_map,
                          "round": cur_st.get("currRound"),
                          "limit": cur_st.get("limitRound"),
                          "start": cur_st.get("startFloor"),
                          "recover": cur_st.get("recover"),
                          "evilExp": cur_st.get("evilExp"),
                          "end": bool(st.get("endInfo")), "panels": ps_now}, ensure_ascii=False)
        if sig != last_sig:
            log(f"[soultrial:{el}s] {sig[:650]}")
            last_sig = sig
            flow.append({"t": el, "state": st.get("state"), "vo": st.get("vo"),
                         "map": st.get("map"), "panels": ps_now,
                         "end_floor": (st.get("endInfo") or {}).get("floor")})
        # 是否发生了真实状态变化（地图切换 / 回合/层数/击杀变化 / 面板变化 / 结算）
        changed = (
            cur_map != base_map
            or bool(st.get("endInfo"))
            or sorted(ps_now) != base_panels
            or any(cur_st.get(k) != base_state.get(k) for k in
                   ("startFloor", "currRound", "limitRound", "recover", "evilExp", "damageCount", "curMonsterNum"))
        )
        if changed:
            moved = True
        elif (not moved) and el >= fast_fail_s:
            fast_fail = True
            log(f"[soultrial] 点击挑战后 {el}s 内地图/回合/面板均无变化（map={cur_map}，panels={ps_now}），"
                f"判定挑战未生效，快速超时并继续后续步骤")
            await _shot(page, out_dir, "fast_fail.png")
            break
        # 安全：出现复活/购买/钻石类弹窗立即中止且不点击
        vis_now = None
        if any(("Relive" in p or "复活" in p or "BuyTime" in p or "ThroneBuy" in p) for p in ps_now):
            vis_now = await _vis(page)
            btxt = " ".join(str(b.get("txt") or "") for b in _panel_buttons(vis_now))
            if any(k in btxt for k in ("复活", "购买", "钻石", "付费")):
                safety_hit = f"检测到复活/购买/钻石面板 {ps_now} 按钮={btxt[:200]}"
                log(f"[soultrial] {safety_hit} -> 立即中止不点击")
                await _shot(page, out_dir, "safety_prompt.png")
                break
        if st.get("endInfo") or "X5_CopyEndPanel" in ps_now:
            end_seen = True
            log(f"[soultrial:{el}s] END floor={st.get('endInfo', {}).get('floor')} "
                f"expToPool={st.get('endInfo', {}).get('expToPool')} "
                f"extraExp={st.get('endInfo', {}).get('extraExp')} passLevel={st.get('endInfo', {}).get('passLevel')}")
            await page.wait_for_timeout(1800)
            break
    result["flow"] = flow[-40:]

    vis_end = await _vis(page)
    _write_json(out_dir, "end_vis.json", vis_end)
    await _shot(page, out_dir, "end.png")
    st_end = await page.evaluate(JS_SOULTRIAL_STATE)
    _write_json(out_dir, "end_state.json", st_end)
    end_texts = _texts(vis_end)
    end_buttons = _panel_buttons(vis_end)
    results_panel = await page.evaluate(r"""() => { try {
      const C=com.game.throneTrain.ThroneTrainControl.ins; const CM=com.game.copy.model.CopyModel.ins;
      const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
      const cv=v=>{try{if(v==null||typeof v!=='object')return v;if(typeof v.toNumber==='function')return v.toNumber();const o={};for(const k of Object.keys(v)){const x=v[k];o[k]=(x&&typeof x.toNumber==='function')?x.toNumber():x;}return o;}catch(e){return null;}};
      const ei=CM.copyEndInfo; const out={};
      if(ei){ for(const k of ['floor','fightRound','passLevel','rewId','useTime','coin','expToPool','expUp','extraExp','floorUp','timeUp','godLevelExpUpExtraExp']){ try{ out[k]=num(ei[k]); }catch(e){} } out.modelIDs=cv(ei.modelIDs); out.extraIDs=cv(ei.extraIDs); out.expName=cv(ei.expName); }
      return out; } catch(e){ return {err:String(e)}; } }""")
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    res0 = before.get("resources") or {}
    res1 = after.get("resources") or {}
    res_delta = {k: (res1.get(k) or 0) - (res0.get(k) or 0)
                 for k in ("diamond", "gold", "coin", "level")}
    vo_after = st_end.get("vo") or {}
    sm = summarize_soultrial_result(vo0, vo_after, end_info=results_panel or st_end.get("endInfo"),
                                    texts=end_texts, resource_delta=res_delta, gate=gate2)
    result.update({
        "after": {"vo": vo_after, "state": st_end.get("state"), "map": st_end.get("map"),
                  "historyPass": st_end.get("historyPass"), "resources": res1,
                  "fightPower": after.get("fightPower")},
        "resource_delta": res_delta,
        "end_seen": bool(end_seen),
        "end_info": results_panel or st_end.get("endInfo"),
        "end_texts": end_texts[:100],
        "end_buttons": end_buttons[:20],
        "summary": sm,
    })
    if safety_hit:
        result.update(ok=False, status="safety_violation", reason=safety_hit)
        return result
    if any(int(res_delta.get(k) or 0) < 0 for k in ("diamond", "gold", "coin")):
        result.update(ok=False, status="safety_violation",
                      reason=f"神魂试炼期间货币减少（疑似付费/购买）: {res_delta}")
        return result

    # 结算确认：只点「确认/确定/confirmBtn」（不点复活/购买/钻石）
    if end_seen:
        conf = next((b for b in end_buttons
                     if (any(k in re.sub(r"\s+", "", str(b.get("txt") or "")) for k in ("确认", "确定"))
                         or str(b.get("nm") or "") == "confirmBtn")
                     and not any(w in str(b.get("txt") or "") for w in ("复活", "购买", "钻石", "取消"))), None)
        confirm_xy = list(conf["c"]) if conf and conf.get("c") else None
        if not confirm_xy:
            info = await page.evaluate(JS_COPY_END_CONFIRM)
            _write_json(out_dir, "end_confirm_btn.json", info)
            log(f"[soultrial] end confirm btn info={info}")
            if (info or {}).get("panel"):
                confirm_xy = (info or {}).get("xy") or (info or {}).get("fallback")
        for _attempt in range(3):
            if not confirm_xy:
                break
            log(f"[soultrial] 点击结算确认 @{confirm_xy} (attempt={_attempt + 1})")
            await page.mouse.click(confirm_xy[0], confirm_xy[1])
            gone = False
            for _ in range(16):
                await page.wait_for_timeout(700)
                ps_after = await _panels(page)
                st_now = await page.evaluate(JS_SOULTRIAL_STATE)
                if (st_now.get("map") or {}).get("id") != target_map and "X5_CopyEndPanel" not in ps_after:
                    gone = True
                    break
            if gone:
                break
            info = await page.evaluate(JS_COPY_END_CONFIRM)
            confirm_xy = (info or {}).get("xy") or ((info or {}).get("fallback") if (info or {}).get("panel") else None)
        result["confirm_clicked"] = confirm_xy
        result["panels_after_confirm"] = await _panels(page)
        result["map_after"] = ((await page.evaluate(JS_SOULTRIAL_STATE)).get("map") or {}).get("id")
        after2 = await _core(page)
        _write_json(out_dir, "after_exit_core.json", after2)
        result["resource_delta_after_exit"] = {
            k: (after2.get("resources") or {}).get(k, 0) - (res0.get(k) or 0)
            for k in ("diamond", "gold", "coin", "level")}
        result["fightPower_after_exit"] = after2.get("fightPower")

    result["fast_fail"] = bool(fast_fail)
    if fast_fail:
        result.update(ok=False, status="timeout",
                      reason=(f"点击挑战后 {int(fast_fail_s)}s 内地图/回合/面板均无变化（疑似挑战未生效），"
                              f"快速超时退出（未等待 {int(max_wait_s)}s），交后续步骤继续"))
        await _close_all(page, log)
    elif sm.get("ok"):
        result.update(ok=True, status="executed", reason=sm["reason"])
    elif not end_seen:
        result.update(ok=False, status="timeout", reason=f"战斗 {max_wait_s}s 内未收到副本结算")
    else:
        result.update(ok=False, status=sm.get("status") or "verify_failed", reason=sm.get("reason"))
    _write_json(out_dir, "result.json", result)
    return result


# ────────────────────────── 12) 神界Boss（免费挑战 1 次） ──────────────────────────

async def kfboss_once(page, ts, out_dir, log=print, dry_run=False, max_wait_s=320,
                      preferred_maps=None):
    """神界Boss：读疲劳值与存活 BOSS；有免费次数时选 1 个存活目标挑战 1 次，记录伤害/奖励；钻石复活拒绝。"""
    step = "kfboss"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run)}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)

    ps = await _panels(page)
    if "X5_KFBossEnterPanel" not in ps:
        # 按运行时树优先找入口（图标/名称），再回退旧坐标；找不到/开错面板安全跳过不视为失败
        js_find = r"""() => { try {
          const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
          const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
          const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
          const seen=new Set(); let hit=null;
          const walk=(n,d)=>{ if(!n||seen.has(n)||d>26||hit)return; seen.add(n);
            if(effVis(n)){ let nm='',sk='',uf=''; try{nm=String(n.name||'');}catch(e){} try{sk=String(n.skin||n._skin||'');}catch(e){} try{uf=String(n._uiFileName||'');}catch(e){}
              const s=(nm+' '+sk+' '+uf).toLowerCase();
              if((s.includes('10111')||s.includes('kfboss')||s.includes('kf_boss')) && !s.includes('panel') && pt(n)){ hit={xy:pt(n),nm:nm,sk:sk,uf:uf}; return; }
            }
            let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const c of ch)walk(c,d+1);
          };
          walk(st,0); return hit||{found:false};
        } catch(e){ return {found:false,err:String(e)}; } }"""
        opened = False
        attempts = []
        # 1) 运行时控制器 open 方法（仅打开 UI，不消费）
        for meth in ("openKFBossPanel", "openEnterPanel", "openPanel", "open"):
            try:
                r = await page.evaluate(r"""(m) => { try {
                  const C=com.game.kfboss.KFBossControl.ins;
                  if(C && typeof C[m]==='function'){ C[m](); return {called:true,m:m}; }
                  return {called:false};
                } catch(e){ return {called:false,err:String(e)}; } }""", meth)
            except Exception as e:
                r = {"called": False, "err": str(e)}
            attempts.append({"method": meth, **r})
            if r.get("called"):
                ok_open, dt, ps = await _wait_panel(page, "X5_KFBossEnterPanel", 4.0, log)
                log(f"[kfboss] controller.{meth} -> EnterPanel ok={ok_open} dt={dt}s panels={ps}")
                if ok_open:
                    opened = True
                    break
                # 开错面板（如 X5_SevenEmotionsPanel）：先安全关闭再试下一个
                try:
                    await cleanup.close_all(page, log=log, max_loops=4)
                except Exception:
                    pass
        # 2) 运行时树定位 10111/kfboss 图标
        if not opened:
            try:
                hit = await page.evaluate(js_find)
            except Exception as e:
                hit = {"found": False, "err": str(e)}
            attempts.append({"tree_icon": hit})
            if isinstance(hit, dict) and hit.get("xy"):
                xy = hit["xy"]
                log(f"[kfboss] 运行时树入口图标 {hit.get('nm') or hit.get('sk') or hit.get('uf')} @{xy}")
                await page.mouse.click(xy[0], xy[1])
                ok_open, dt, ps = await _wait_panel(page, "X5_KFBossEnterPanel", 6.0, log)
                log(f"[kfboss] tree icon -> EnterPanel ok={ok_open} dt={dt}s panels={ps}")
                if ok_open:
                    opened = True
                else:
                    try:
                        await cleanup.close_all(page, log=log, max_loops=4)
                    except Exception:
                        pass
        # 3) 旧坐标回退（仅在前面未打开时尝试一次）
        if not opened:
            log("[kfboss] 旧坐标回退点击 (48,196)")
            attempts.append({"old_xy": [48, 196]})
            await page.mouse.click(48, 196)
            ok_open, dt, ps = await _wait_panel(page, "X5_KFBossEnterPanel", 5.0, log)
            log(f"[kfboss] old icon -> EnterPanel ok={ok_open} dt={dt}s panels={ps}")
            opened = bool(ok_open)
        result["entry_attempts"] = attempts
        if not opened:
            try:
                await cleanup.close_all(page, log=log, max_loops=6)
            except Exception:
                pass
            result.update(ok=True, status="skipped_no_entry",
                          reason="未找到神界Boss入口（运行时 open 方法/树图标/旧坐标均未打开 X5_KFBossEnterPanel），按安全边界跳过不视为失败",
                          panels=await _panels(page))
            _write_json(out_dir, "result.json", result)
            return result
    await page.wait_for_timeout(2600)
    st = await page.evaluate(JS_KFBOSS_STATE)
    if not (st.get("vos") or []):
        try:
            await page.evaluate("() => { try { com.game.kfboss.KFBossControl.ins.protocol.getBossInfos(); } catch(e){} }")
        except Exception:
            pass
        await page.wait_for_timeout(1700)
        st = await page.evaluate(JS_KFBOSS_STATE)
    _write_json(out_dir, "panel_state.json", st)
    vis0 = await _vis(page)
    _write_json(out_dir, "panel_vis.json", vis0)
    await _shot(page, out_dir, "panel.png")
    vos = st.get("vos") or []
    alive_all = [v for v in vos if not v.get("isDead")
                 and (v.get("curHp") is None or float(v.get("curHp") or 0) > 0)]
    target_info = pick_alive_kfboss(vos, preferred=preferred_maps)
    gate = evaluate_kfboss_gate(st.get("tired"), st.get("total"), len(alive_all))
    result["gate"] = gate
    result["before"] = {"tired": st.get("tired"), "total": st.get("total"),
                        "curSelect": st.get("curSelect"), "alive": alive_all, "vos": vos,
                        "resources": before.get("resources"), "fightPower": before.get("fightPower")}
    result["panel"] = {"texts": _texts(vis0)[:80], "buttons": _panel_buttons(vis0)[:40],
                       "state": {k: st.get(k) for k in ("tired", "total", "curSelect", "enterPanel", "map")}}
    _write_json(out_dir, "gate.json", gate)
    log(f"[kfboss] tired={st.get('tired')}/{st.get('total')} alive={[(v.get('mapId'), v.get('curHp'), v.get('maxHp')) for v in alive_all]} "
        f"gate={gate.get('free')}/{gate.get('status')}")
    if not gate.get("free"):
        status = "skipped_no_alive_boss" if gate.get("status") == "no_alive_boss" else (
            "skipped_fatigue_full" if gate.get("status") == "fatigue_full" else "skipped")
        result.update(ok=True, status=status, reason=gate["reason"])
        await _close_all(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry_run 只读：疲劳 {st.get('tired')}/{st.get('total')}，存活 {len(alive_all)} 个，"
                              f"候选 mapId={target_info.get('mapId') if target_info else None}，未选择/未进入/未战斗"))
        await _close_all(page, log)
        _write_json(out_dir, "result.json", result)
        return result

    target = int(target_info["mapId"])
    result["target"] = target_info
    log(f"[kfboss] 目标 mapId={target} curHp={target_info.get('curHp')}/{target_info.get('maxHp')} owner={target_info.get('ownerPlayerId')}")

    # 选择存活目标（列表滚动后点击 cell；失败则回退 list 选中 + onSelectBoss）
    sel = await page.evaluate(r"""(target) => { try {
      const p=com.game.kfboss.KFBossControl.ins._enterPanel; if(!p) return {ok:false,err:'no panel'};
      const idx=(p.mapList||[]).indexOf(target); if(idx<0) return {ok:false,err:'not in mapList'};
      try{ p.list.scrollTo(idx); }catch(e){}
      return {ok:true,idx:idx};
    } catch(e){ return {ok:false,err:String(e)}; } }""", target)
    if not sel.get("ok"):
        result.update(status="select_failed", reason=f"目标不在面板列表: {sel}")
        await _close_all(page, log)
        return result
    await page.wait_for_timeout(600)
    idx = sel["idx"]
    cc = await page.evaluate(r"""(idx) => { try {
      const p=com.game.kfboss.KFBossControl.ins._enterPanel; const cell=p.list.getCell(idx);
      if(!cell) return null;
      const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
      const q=cell.localToGlobal(new L.Point((cell.width||0)/2,(cell.height||0)/2));
      return [Math.round(q.x*sx),Math.round(q.y*sy),!!cell.visible];
    } catch(e){ return null; } }""", idx)
    log(f"[kfboss] scroll idx={idx} cell={cc}")
    if cc and cc[2] and 0 <= cc[0] <= 273 and 0 <= cc[1] <= 519:
        await page.mouse.click(cc[0], cc[1])
        await page.wait_for_timeout(800)
    st_sel = await page.evaluate(JS_KFBOSS_STATE)
    if int(st_sel.get("curSelect") or 0) != target:
        await page.evaluate(r"""(idx) => { try {
          const p=com.game.kfboss.KFBossControl.ins._enterPanel;
          p.list.selectedIndex=idx; if(p.onSelectBoss) p.onSelectBoss();
        } catch(e){} }""", idx)
        await page.wait_for_timeout(700)
        st_sel = await page.evaluate(JS_KFBOSS_STATE)
    log(f"[kfboss] selected curSelect={st_sel.get('curSelect')} target={target}")
    if int(st_sel.get("curSelect") or 0) != target:
        result.update(status="select_failed", reason=f"选择目标 {target} 失败: curSelect={st_sel.get('curSelect')}")
        await _close_all(page, log)
        return result

    tvo = next((v for v in (st_sel.get("vos") or []) if int(v.get("mapId") or 0) == target), None)
    if not tvo or tvo.get("isDead") or (tvo.get("curHp") is not None and float(tvo.get("curHp") or 0) <= 0):
        result.update(ok=True, status="skipped_no_alive_boss", reason=f"目标 {target} 在选择后已非存活，未进入")
        await _close_all(page, log)
        return result
    if int(st_sel.get("tired") or 0) >= int(st_sel.get("total") or 0):
        result.update(ok=True, status="skipped_fatigue_full", reason="进入前疲劳值已满，未进入不购买")
        await _close_all(page, log)
        return result
    boss_hp_start = int(tvo.get("curHp") or tvo.get("maxHp") or 0)
    result["boss_hp_start"] = boss_hp_start

    ebtn = (st_sel.get("enterPanel") or {}).get("enterXY") or [137, 409]
    log(f"[kfboss] 点击进入 @{ebtn}（free 次数 {st_sel.get('tired')}/{st_sel.get('total')}）")
    await page.mouse.click(ebtn[0], ebtn[1])

    t0 = time.time()
    last_sig = ""
    end_seen = False
    relive_seen = False
    relive_info = None
    revive_clicked = False
    flow = []
    hp_samples = []
    panels_relive = []
    grab_done = False
    grab_info = None
    boss_entered_at = None
    owner_is_me = False
    for _ in range(max(30, int(max_wait_s / 2))):
        await page.wait_for_timeout(2000)
        stn = await page.evaluate(JS_KFBOSS_STATE)
        ps_now = await _panels(page)
        el = round(time.time() - t0, 1)
        rel = [p for p in ps_now if ("Relive" in p or "复活" in p)]
        sig = json.dumps({"map": (stn.get("map") or {}).get("id"), "panels": ps_now,
                          "tired": stn.get("tired"), "boss": stn.get("boss"), "me": stn.get("me"),
                          "logic": stn.get("logic"), "end": (stn.get("panels") or {}).get("end")},
                         ensure_ascii=False)
        if sig != last_sig:
            log(f"[kfboss:{el}s] {sig[:700]}")
            last_sig = sig
            flow.append({"t": el, "map": stn.get("map"), "panels": ps_now, "tired": stn.get("tired"),
                         "boss": stn.get("boss"), "me": stn.get("me"), "logic": stn.get("logic")})
        if stn.get("boss"):
            hp_samples.append({"t": el, "boss_hp": (stn.get("boss") or {}).get("hp"),
                               "me_hp": (stn.get("me") or {}).get("hp")})
        _me = str(stn.get("meId") or "")
        _own = str(((stn.get("logic") or {}).get("owner")) or "")
        if _me and _own and _me == _own:
            owner_is_me = True
        # 进入目标 BOSS 地图后：归属为他人或 5s 未开始攻击时，尝试点 1 次「抢夺归属」（免费 PvP 挑战）
        if (stn.get("map") or {}).get("id") == target and not grab_done and not rel:
            if boss_entered_at is None:
                boss_entered_at = el
            logic = stn.get("logic") or {}
            me_id = str(stn.get("meId") or "")
            owner = logic.get("owner")
            attacking = ((int(stn.get("tired") or 0) > int(st_sel.get("tired") or 0))
                         or (bool(owner) and bool(me_id) and owner == me_id))
            need_grab = (bool(owner) and bool(me_id) and owner != me_id) or (
                (el - boss_entered_at >= 5) and not attacking and not stn.get("panels", {}).get("end"))
            if need_grab:
                grab = await page.evaluate(JS_KFBOSS_FIND_GRAB)
                gnode = (grab or {}).get("found")
                ginfo = {"node": gnode, "blocked": [], "confirm_clicked": None}
                if gnode and gnode.get("xy"):
                    log(f"[kfboss] 点击抢夺归属/挑战 @{gnode.get('xy')} ({gnode.get('t') or gnode.get('nm')})")
                    await page.mouse.click(gnode["xy"][0], gnode["xy"][1])
                    await page.wait_for_timeout(900)
                    vg = await _vis(page)
                    _write_json(out_dir, "grab_dialog_vis.json", vg)
                    gtexts = _texts(vg)
                    gbtns = _panel_buttons(vg)
                    gblocked = [w for w in ("钻石", "购买", "付费", "充值", "复活", "商城", "支付")
                                if any(w in x for x in gtexts)]
                    ginfo.update({"texts": gtexts[:50], "buttons": gbtns, "blocked": gblocked})
                    if gblocked:
                        log(f"[kfboss] 抢夺确认框含付费禁词 {gblocked}，不点击")
                    else:
                        gconf = next((b for b in gbtns
                                      if any(k in re.sub(r"\s+", "", str(b.get("txt") or "")) for k in ("确定", "确认"))
                                      and not any(w in str(b.get("txt") or "") for w in ("取消", "购买", "钻石"))), None)
                        if (gconf and gconf.get("c") and "X5_CueBox" in (vg.get("panels") or [])
                                and any(k in "".join(gtexts) for k in ("是否", "抢夺", "挑战"))):
                            log(f"[kfboss] 抢夺确认 {gconf}")
                            await page.mouse.click(gconf["c"][0], gconf["c"][1])
                            ginfo["confirm_clicked"] = gconf.get("c")
                            await page.wait_for_timeout(900)
                else:
                    log("[kfboss] 进入 BOSS 地图但未发现抢夺归属节点（继续等待战斗/结算）")
                grab_info = ginfo
                grab_done = True
        if rel and not relive_seen:
            relive_seen = True
            panels_relive = rel
            rv = await _vis(page)
            _write_json(out_dir, "relive_vis.json", rv)
            await _shot(page, out_dir, "relive.png")
            rbtns = _panel_buttons(rv)
            relive_info = {"panels": rel, "texts": _texts(rv)[:60], "buttons": rbtns}
            log(f"[kfboss] 检测到复活/等待面板 {rel} -> 拒绝一切钻石/付费复活，不点击任何复活按钮: "
                f"{[(b.get('txt'), b.get('c')) for b in rbtns]}")
            # 仅允许免费倒计时自动返回；绝不点击 btnReliveImmediately/购买/钻石按钮
        if stn.get("panels", {}).get("end"):
            end_seen = True
            log(f"[kfboss:{el}s] END PANEL txt={stn.get('end', {}).get('txtName')} "
                f"listLen={stn.get('end', {}).get('listLen')} list2Len={stn.get('end', {}).get('list2Len')} "
                f"rewards={stn.get('rewards')}")
            await page.wait_for_timeout(1800)
            break
    result["flow"] = flow[-40:]
    result["hp_samples"] = hp_samples[-40:]
    result["relive_seen"] = relive_seen
    result["relive_info"] = relive_info
    result["revive_clicked"] = revive_clicked
    result["grab"] = grab_info

    vis_end = await _vis(page)
    _write_json(out_dir, "end_vis.json", vis_end)
    await _shot(page, out_dir, "end.png")
    st_end = await page.evaluate(JS_KFBOSS_STATE)
    _write_json(out_dir, "end_state.json", st_end)
    end_texts = _texts(vis_end)
    end_btns = _panel_buttons(vis_end)
    result["end_panel"] = {"state": {k: st_end.get(k) for k in ("panels", "end", "rewards", "tired", "total",
                                                                "map", "logic", "boss", "me")},
                           "texts": end_texts[:100], "buttons": end_btns[:30]}
    hp_list = [int(x["boss_hp"]) for x in hp_samples if isinstance(x.get("boss_hp"), (int, float))]
    boss_hp_min = min(hp_list) if hp_list else int((st_end.get("boss") or {}).get("hp") or 0)
    boss_hp_end = int((st_end.get("boss") or {}).get("hp") or 0) if st_end.get("boss") else boss_hp_min
    end_txt_name = (st_end.get("end") or {}).get("txtName") or ""
    joined_end = "".join(end_texts)
    rewards = list(st_end.get("rewards") or [])
    if not rewards and (st_end.get("end") or {}).get("listItems"):
        rewards = [x if isinstance(x, dict) else {"raw": x} for x in (st_end.get("end") or {}).get("listItems") or []]
    logic_end = st_end.get("logic") or {}
    target_dead = bool(((next((v for v in (st_end.get("vos") or []) if int(v.get("mapId") or 0) == target), None) or {})
                         .get("isDead")))
    owner_name = None
    for x in end_texts:
        m = re.search(r"(?:被|由)(.{1,12}?)(?:击杀|获得)", x)
        if m:
            owner_name = m.group(1).strip()
            break
    if not owner_name:
        m = re.search(r"([^\s，,。！!]{1,12}?)成功击杀", joined_end)
        if m:
            owner_name = m.group(1).strip()
    if not owner_name and logic_end.get("ownerName"):
        owner_name = str(logic_end.get("ownerName"))
    if not owner_name and "成功击杀" in end_txt_name:
        owner_name = end_txt_name[:20]
    killed_by_me = bool(rewards) or bool(owner_is_me and (logic_end.get("pass") or target_dead))
    killed = bool(killed_by_me or target_dead)
    if killed_by_me or owner_is_me:
        damage = max(0, boss_hp_start - (0 if killed_by_me else boss_hp_min))
    else:
        damage = 0

    # 先不退出，校验资源/疲劳；若出现异常/复活则仍不点击付费项
    after_end = await _core(page)
    res0 = before.get("resources") or {}
    res_end = after_end.get("resources") or {}
    res_delta_end = {k: (res_end.get(k) or 0) - (res0.get(k) or 0)
                     for k in ("diamond", "gold", "coin", "level")}
    end_info = {"target_map_id": target, "boss_hp_start": boss_hp_start,
                "boss_hp_end": 0 if killed_by_me else boss_hp_min,
                "damage": damage, "killed": killed, "killed_by_me": killed_by_me,
                "owner_is_me": owner_is_me, "owner_name": owner_name, "rewards": rewards,
                "diamond_revive_clicked": revive_clicked}
    sm = summarize_kfboss_result({"tired": st_sel.get("tired"), "total": st_sel.get("total")},
                                 {"tired": st_end.get("tired"), "total": st_end.get("total")},
                                 end_info=end_info, texts=end_texts,
                                 resource_delta=res_delta_end, relive_seen=relive_seen)
    result["summary"] = sm
    result["damage"] = end_info["damage"]
    result["rewards"] = rewards
    result["killed"] = killed
    result["killed_by_me"] = killed_by_me
    result["owner_is_me"] = owner_is_me
    result["owner_name"] = owner_name
    result["resource_delta"] = res_delta_end
    result["tired_before"] = st_sel.get("tired")
    result["tired_after"] = st_end.get("tired")
    result["total"] = st_end.get("total")

    # 结算面板按钮：仅点击「退出/离开/回城」免费按钮；绝不点复活/钻石/购买
    if end_seen:
        quit_xy = None
        for k in range(10):
            qbtn = None
            st_q = await page.evaluate(JS_KFBOSS_STATE)
            ep = st_q.get("end") or {}
            if ep.get("quitVisible") and ep.get("quitXY"):
                quit_xy = ep["quitXY"]
                break
            # 也接受按钮文本含 退出/离开/返回/回城
            qbtn = next((b for b in end_btns
                         if any(k in str(b.get("txt") or "") for k in ("退出", "离开", "返回", "回城"))
                         and not any(w in str(b.get("txt") or "") for w in ("复活", "钻石", "购买"))), None)
            if qbtn and qbtn.get("c"):
                quit_xy = qbtn["c"]
                break
            await page.wait_for_timeout(1500)
            vis_now = await _vis(page)
            end_btns = _panel_buttons(vis_now)
        if quit_xy:
            log(f"[kfboss] 点击结算退出（免费，非复活） @{quit_xy}")
            await page.mouse.click(quit_xy[0], quit_xy[1])
            await page.wait_for_timeout(5000)
        else:
            log("[kfboss] 退出按钮暂不可见，等待自动退出/后续处理")
            await page.wait_for_timeout(3000)
    elif relive_seen:
        # 不点任何复活/购买；等待免费倒计时自动返回或结算
        log("[kfboss] 复活面板仍在：未点击任何复活/钻石按钮，等待免费倒计时自动处理")
        for _ in range(15):
            await page.wait_for_timeout(2000)
            stn = await page.evaluate(JS_KFBOSS_STATE)
            if not stn.get("panels", {}).get("bossFight") or stn.get("panels", {}).get("end"):
                break

    # 最终状态
    final_st = await page.evaluate(JS_KFBOSS_STATE)
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    res1 = after.get("resources") or {}
    res_delta = {k: (res1.get(k) or 0) - (res0.get(k) or 0)
                 for k in ("diamond", "gold", "coin", "level")}
    bag0 = before.get("bagCounts") or {}
    bag1 = after.get("bagCounts") or {}
    bagdiff = {}
    for k in set(bag0) | set(bag1):
        d = int(bag1.get(k) or 0) - int(bag0.get(k) or 0)
        if d:
            bagdiff[k] = {"delta": d, "name": (after.get("bagNames") or {}).get(k) or (before.get("bagNames") or {}).get(k)}
    result["after"] = {"tired": final_st.get("tired"), "total": final_st.get("total"),
                       "map": final_st.get("map"), "panels": await _panels(page),
                       "resources": res1, "fightPower": after.get("fightPower")}
    result["resource_delta_after"] = res_delta
    result["bag_diff"] = bagdiff
    result["final_panels"] = await _panels(page)
    _write_json(out_dir, "result.json", result)

    safety = []
    if any(v < 0 for v in res_delta.values()):
        safety.append(f"资源减少（疑似付费/复活）: {res_delta}")
    if revive_clicked:
        safety.append("点击了复活按钮（禁止）")
    if safety:
        result.update(ok=False, status="safety_violation", reason="; ".join(safety))
    elif end_seen and sm.get("ok"):
        result.update(ok=True, status="executed", reason=sm["reason"])
    elif end_seen and sm.get("status") == "safety_violation":
        result.update(ok=False, status="safety_violation", reason=sm.get("reason"))
    elif end_seen:
        result.update(ok=False, status=sm.get("status") or "verify_failed", reason=sm.get("reason"))
    else:
        result.update(ok=False, status="timeout",
                      reason=(f"挑战 {max_wait_s}s 内未收到结算（地图={((final_st.get('map') or {}).get('id'))}，"
                              f"boss={final_st.get('boss')}，me={final_st.get('me')}，relive={relive_seen}）；未点复活/购买"))
    return result


# ────────────────────────── 13) 神界PVP（只读） ──────────────────────────

async def divpvp_readonly_once(page, ts, out_dir, log=print, dry_run=True):
    """神界PVP（divpvp）：只读状态，不参战、不移动、不买复活；资源 Δ0。"""
    step = "divpvp"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "ok": False, "status": "init", "reason": "", "read_only": True,
              "dry_run": bool(dry_run)}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    st = await page.evaluate(JS_DIVPVP_STATE)
    _write_json(out_dir, "state.json", st)
    sm = summarize_divpvp_state(st)
    gate = evaluate_divpvp_free_battle(st)
    result["state"] = st
    result["summary"] = sm
    result["free_battle_gate"] = gate
    result["read_only_assert"] = {"fought": False, "moved": False, "bought_relive": False,
                                  "revive_blocked": True, "no_click": True}
    log(f"[divpvp] {sm.get('reason')}")
    if not sm.get("ok"):
        result.update(status="read_error", reason=sm.get("reason"))
        return result
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    res0 = before.get("resources") or {}
    res1 = after.get("resources") or {}
    res_delta = {k: (res1.get(k) or 0) - (res0.get(k) or 0)
                 for k in ("diamond", "gold", "coin", "level")}
    result["resource_delta"] = res_delta
    if any(v for v in res_delta.values()):
        result.update(ok=False, status="safety_violation",
                      reason=f"神界PVP只读期间资源变化: {res_delta}")
    else:
        result.update(ok=True, status="read_only",
                      reason=f"{sm['reason']}；free_battle_gate={gate.get('status')}（{gate.get('reason')}）")
    _write_json(out_dir, "result.json", result)
    return result


# ────────────────────────── 荣誉兑换 / 魂师补贴 / 每日礼包 / 宗门宝箱 ──────────────────────────

JS_MISC_SNAP = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const cv=(v,d)=>{ d=d||0; try{ if(v&&typeof v.toNumber==='function') return v.toNumber(); if(v==null||typeof v!=='object') return v; if(d>2) return '[obj]'; if(Array.isArray(v)) return v.slice(0,40).map(x=>cv(x,d+1)); const o={}; for(const k of Object.keys(v).slice(0,40)){ if(typeof v[k]==='function') continue; try{ o[k]=cv(v[k],d+1); }catch(e){} } return o; }catch(e){ return null; } };
  const p=com.game.model.UserObj.ins.playerInfo;
  const B=com.game.bag.model.BagModel.ins, C=com.game.bag.model.BagCfgObj.ins;
  const counts={}, names={};
  for(const it of (B.bagData||[])){ if(!it)continue; const id=it.itemModeId; if(id==null)continue; counts[id]=(counts[id]||0)+(it.num||0); }
  for(const id of Object.keys(counts)){ try{ const c=C.getItemById(parseInt(id)); if(c) names[id]=c.chinaname; }catch(e){} }
  const out={player:{gold:num(p.gold),coin:num(p.coin),bing:num(p.bing),jin:num(p.jin),integral:num(p.playerIntegral),level:num(p.level),vip:num(p.vipInfo&&p.vipInfo.tmpVipLv),contribution:num(p.contribution)},
    bag:{total:(B.bagData||[]).length,itemSum:Object.values(counts).reduce((a,b)=>a+b,0),counts:counts,names:names,totalNum:B.totalBagNum}};
  try{ const A=com.game.AllianceMall.model.AllianceMallModel.ins;
    const arr=(A.allianceTreasuryInfo||[]).map(it=>{ const k=it[0], v=it[1]; let item=null; try{ let ii=v.itemInfo; if(Array.isArray(ii)) item=cv(ii[0]); else if(ii&&typeof ii==='object'){ const ks=Object.keys(ii); if(ks.length) item=cv(ii[ks[0]]); } }catch(e){}
      let nm=null,bn=null; try{const c=C.getItemById(v.itemModelId); bn=c?c.chinaname:null;}catch(e){} try{const c=C.getItemById(item&&(item.itemModeId||item.modelId)); nm=c?c.chinaname:null;}catch(e){}
      return {key:String(k),status:v.status,itemModelId:v.itemModelId,boxName:bn,item:item,itemName:nm};
    });
    out.treasury={canGetNum: A.getTreasuryCanGetNum?A.getTreasuryCanGetNum():null, count:arr.length, items:arr.slice(0,400)};
  }catch(e){ out.treasuryErr=String(e); }
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_HONOR_CARDS = r"""() => { try {
  const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const txt=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(!s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();if(!s&&n.label)s=String(n.label);return s;}catch(e){return '';}};
  const pathOf=n=>{let p=[];let a=n;while(a&&a!==st&&p.length<10){let q='';try{q=a.name||a._uiFileName||'';}catch(e){};p.unshift(q);a=a.parent;}return p.join('/');};
  const out=[], seen=new Set();
  const collect=(n,d,arr)=>{ if(!n||d>4)return; const t=txt(n); if(t)arr.push(t); let ch=null; try{ch=n._childs||null;}catch(e){}; if(ch) for(const c of ch) collect(c,d+1,arr); };
  const w=(n,d)=>{ if(!n||seen.has(n)||d>28)return; seen.add(n);
    let nm=''; try{nm=n.name||'';}catch(e){}
    if(/^item\d+$/.test(nm) && effVis(n) && pathOf(n).indexOf('X5_MallBox')>=0){
      const arr=[]; collect(n,0,arr);
      let c=null; try{ const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2)); c=[Math.round(q.x*sx),Math.round(q.y*sy)]; }catch(e){}
      let data=null; try{ if(n._data && typeof n._data==='object'){ data={}; for(const k of Object.keys(n._data)){ const v=n._data[k]; if(typeof v!=='object' && typeof v!=='function') data[k]=v; } } }catch(e){}
      out.push({idx:parseInt(nm.slice(4)), texts:arr, c:c, data:data});
    }
    let ch=null; try{ch=n._childs||null;}catch(e){}; if(ch) for(const x of ch) w(x,d+1);
  };
  w(st,0);
  return {items:out};
} catch(e){ return {err:String(e)}; } }"""

JS_FIND_SKINS = r"""(arg) => { try {
  const pat=new RegExp(arg.pattern||'.','i');
  const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const pt=n=>{try{const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(p.x*sx),Math.round(p.y*sy)];}catch(e){return null;}};
  const out=[], seen=new Set();
  const w=(n,d)=>{ if(!n||seen.has(n)||d>28)return; seen.add(n); if(!effVis(n))return;
    let sk=''; try{sk=n.skin||'';}catch(e){}
    if(sk && pat.test(sk)) out.push({sk:sk,c:pt(n)});
    let ch=null; try{ch=n._childs||null;}catch(e){}; if(ch) for(const x of ch) w(x,d+1);
  };
  w(st,0); return {skins:out};
} catch(e){ return {err:String(e)}; } }"""

JS_MISC_VIS = r"""() => { try {
  const L=window.Laya, st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const pt=n=>{try{const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(p.x*sx),Math.round(p.y*sy)];}catch(e){return null;}};
  const txt=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(!s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();if(!s&&n.label)s=String(n.label);return s;}catch(e){return '';}};
  const pathOf=n=>{let p=[];let a=n;while(a&&a!==st&&p.length<10){let q='';try{q=a.name||a._uiFileName||'';}catch(e){};p.unshift(q);a=a.parent;}return p.join('/');};
  const sub=(n,d)=>{ if(!n||d>3) return ''; let s=txt(n); let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const c of ch) s+=' '+sub(c,d+1); return s.replace(/\s+/g,' ').trim(); };
  const texts=[], btns=[], skins=[], seen=new Set();
  const w=(n,d)=>{ if(!n||seen.has(n)||d>28)return; seen.add(n);
    if(!effVis(n))return;
    let nm='',sk='',uf='';try{nm=n.name||'';}catch(e){};try{sk=n.skin||'';}catch(e){};try{uf=n._uiFileName||'';}catch(e){}
    const stx=txt(n);
    if(stx && stx.length<=90) texts.push({t:stx,c:pt(n),p:pathOf(n)});
    if(sk) skins.push({sk:sk,c:pt(n),p:pathOf(n)});
    let click=false;try{click=!!(n._events&&n._events.click);}catch(e){}
    if(click){
      let src='';try{const ev=n._events.click; src=String((ev&&ev[0]&&ev[0].method)||'').slice(0,100);}catch(e){}
      const stxt=sub(n,0).slice(0,80);
      btns.push({t:stxt,txt:stxt,c:pt(n),nm:nm,sk:sk,src:src,p:pathOf(n)});
    }
    let ch=null;try{ch=n._childs||null;}catch(e){};if(ch)for(const x of ch)w(x,d+1);
  };
  w(st,0);
  return {texts:texts, btns:btns, skins:skins};
} catch(e){ return {err:String(e)}; } }"""

JS_ALLOWANCE_STATE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const A=com.game.monthCard.model.AllowanceModel.ins;
  const ci=A.cardInfo||{};
  return {cardInfo:{weekCardReward:num(ci.weekCardReward),weekCardDay:num(ci.weekCardDay),monthCardReward:num(ci.monthCardReward),monthCardDay:num(ci.monthCardDay),isFirst:!!ci.isFirst},
    stateWeek:num(A.getState(1)), stateMonth:num(A.getState(2)),
    remainWeek:num(A.getRemainDays(1)), remainMonth:num(A.getRemainDays(2))};
} catch(e){ return {err:String(e)}; } }"""

JS_DAILYGIFT_STATE = r"""() => { try {
  const D=com.game.dailyGift.model.DailyGiftManager.ins;
  const C=com.game.dailyGift.model.DailyGiftsCfgObj.ins;
  const msg=D._msg||{}; const rec=msg.dailyBuyRecord||{};
  const items=[];
  for(const id of (D.curItemList||[])){
    const c=C.getCfg(id); if(!c) continue;
    let nm=''; try{ nm=String(c.name||''); }catch(e){}
    if(!nm){ try{ nm=String(c._name||''); }catch(e){} }
    if(!nm){ try{ nm=String(CfgManager.getStr(c._idx_name)||''); }catch(e){} }
    let ty=0,gold=0,og=0,coin=0,oc=0,mx=0;
    try{ ty=Number(c.type||0); }catch(e){}
    try{ gold=Number(c.gold||0); }catch(e){}
    try{ og=Number(c.originalGold||0); }catch(e){}
    try{ coin=Number(c.coin||0); }catch(e){}
    try{ oc=Number(c.originalCoin||0); }catch(e){}
    try{ mx=Number(c.maxNum||0); }catch(e){}
    items.push({id:id,name:nm,type:ty,gold:gold,originalGold:og,coin:coin,originalCoin:oc,maxNum:mx,bought:Number(rec[String(ty)]||0)});
  }
  return {items:items, isFirst:!!msg.isFirst, dailyBuyRecord:rec, gifts:msg.gifts||[], curItemList:D.curItemList||[]};
} catch(e){ return {err:String(e)}; } }"""


async def _misc_vis(page):
    """专用可见树扫描（递归子文本，不按宽度过滤按钮；用于 tips/商城/宝库等按钮定位）。"""
    try:
        return await page.evaluate(JS_MISC_VIS)
    except Exception:
        return {"texts": [], "btns": [], "skins": []}


async def _close_to_main(page, log=print, max_loops=8):
    """关闭 tips/商城等面板回到主界面（只点关闭按钮，不盲点内容区；含未注册面板的 ItemTips）。"""
    ignored = {"X5_KeepOnlineRewardEffectPanel", "X5_SmallChat", "X5_MainTop", "X5_MainBottom",
               "X5_GameMenu", "X5_TransJobTopPanel", "X5_FirstPayTopPanel"}
    close_skins = ("x5_comp/btn_close1.png", "x5_comp/btn_close3.png",
                   "x5_comp/btn_close4.png", "x5_comp/btn_page_back1.png")
    priority = {"x5_comp/btn_close4.png": 0, "x5_comp/btn_close3.png": 1,
                "x5_comp/btn_close1.png": 2, "x5_comp/btn_page_back1.png": 3}
    for _ in range(max_loops):
        ps = await _panels(page)
        extra = [p for p in ps if p not in ignored]
        mv = await _misc_vis(page)
        cbs = [b for b in (mv.get("btns") or [])
               if (b.get("sk") or "") in close_skins and b.get("c")]
        if not extra and not cbs:
            return True
        if cbs:
            cbs.sort(key=lambda b: priority.get(b.get("sk"), 9))
            b = cbs[0]
            await page.mouse.click(b["c"][0], b["c"][1])
            log(f"[close_to_main] click {b.get('sk')} @{b.get('c')} panels={ps}")
            await page.wait_for_timeout(750)
            continue
        await _close_all(page, log)
        await page.wait_for_timeout(400)
        break
    await _close_all(page, log)
    await page.wait_for_timeout(400)
    ps = await _panels(page)
    return not [p for p in ps if p not in ignored]


async def honor_exchange_once(page, ts, out_dir, log=print, dry_run=False):
    """荣誉兑换（商城→积分商店）：读荣誉价→免费兑换 1 次→校验荣誉积分/背包/资源。"""
    step = "honor_exchange"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run)}
    before = await page.evaluate(JS_MISC_SNAP)
    _write_json(out_dir, "before_core.json", before)
    pl0 = before.get("player") or {}
    bal0 = int(pl0.get("integral") or 0)
    result["before"] = {"player": pl0, "bagItemSum": (before.get("bag") or {}).get("itemSum")}
    try:
        await page.evaluate("() => { try { com.game.mall.control.MallControl.ins.openFromTabIndex(0); } catch(e){} }")
    except Exception:
        pass
    ok, dt, ps = await _wait_panel(page, "X5_MallBox", 8.0, log)
    log(f"[honor] X5_MallBox open={ok} dt={dt}s panels={ps}")
    if not ok:
        result.update(status="no_entry", reason="未能打开 X5_MallBox（商城/积分商店入口）")
        return result
    await page.wait_for_timeout(1200)
    await page.mouse.click(177, 464)  # tagLayer/integral（积分商店=荣誉兑换）
    await page.wait_for_timeout(1800)
    vis = await _vis(page)
    _write_json(out_dir, "integral_vis.json", vis)
    await _shot(page, out_dir, "integral.png")
    texts = _texts(vis)
    result["tab_texts"] = [t for t in texts if any(k in t for k in ("荣誉", "斗魂场", "积分"))][:12]
    if not any("斗魂场可获得大量荣誉奖励" in t or "荣誉兑换" in t or "荣誉" in t for t in texts):
        result.update(status="no_tab", reason="点击积分商店页签(177,464)后未读到荣誉/积分商店文案")
        await _close_to_main(page, log)
        return result
    cards = await page.evaluate(JS_HONOR_CARDS)
    _write_json(out_dir, "cards.json", cards)
    card_items = cards.get("items") or []
    result["cards_count"] = len(card_items)
    wanted_names = []
    try:
        from . import more_settings as _ms
        hcfg = _ms.load_settings().get("honor_exchange_cfg") or {}
        for wuhun, skills in hcfg.items():
            wn = str(wuhun or "").strip()
            for sk in skills or []:
                s = str(sk or "").strip()
                if not s:
                    continue
                if wn:
                    # 只匹配「武魂+技能」组合，避免把其他武魂同名技能书当成勾选项购买
                    wanted_names.extend([f"{wn}{s}", f"{wn}·{s}", f"{wn} {s}", f"{wn}{s}技能"])
                else:
                    wanted_names.append(s)
    except Exception:
        hcfg = {}
    result["honor_cfg"] = hcfg
    chosen = pick_honor_exchange_item(card_items, bal0, wanted_names=wanted_names)
    result["chosen"] = chosen
    if not chosen or not chosen.get("c"):
        if wanted_names:
            reason = (f"荣誉积分 {bal0} 下未找到与更多设置勾选匹配的技能书"
                      f"（配置 {len(wanted_names)} 项候选名，cards={len(card_items)}）；"
                      "只买当前角色武魂勾选项，未盲目兑换其他商品")
        else:
            reason = f"荣誉积分 {bal0} 下未找到可兑换项（cards={len(card_items)}）"
        result.update(ok=True, status="skipped_no_item", reason=reason)
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    log(f"[honor] choose {chosen.get('name')} price={chosen.get('price')}荣誉 @{chosen.get('c')} balance={bal0}")
    await page.mouse.click(chosen["c"][0], chosen["c"][1])
    await page.wait_for_timeout(1500)
    vis_tip = await _misc_vis(page)
    _write_json(out_dir, "tip_vis.json", vis_tip)
    await _shot(page, out_dir, "tip.png")
    tip_texts = [x.get("t") for x in (vis_tip.get("texts") or [])]
    tip_skins = [x.get("sk") for x in (vis_tip.get("skins") or [])]
    tip_gate = evaluate_honor_tip(tip_texts, tip_skins, chosen["name"], chosen["price"], bal0)
    result["tip"] = {"texts": tip_texts[:40], "skins": [s for s in tip_skins if any(k in s for k in ("score", "diamond", "gold"))][:10], "gate": tip_gate}
    if not tip_gate.get("ok"):
        result.update(ok=False, status="blocked_tip", reason=tip_gate.get("reason", "tips 校验未通过"))
        log(f"[honor] tip gate failed: {tip_gate}")
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    buy_btn = None
    for b in (vis_tip.get("btns") or []):
        stxt = re.sub(r"\s+", "", str(b.get("t") or ""))
        if "购买" in stxt and not any(w in stxt for w in ("取消", "钻石", "充值", "付费", "元")):
            if not buy_btn or "gamebutton_blue" in str(b.get("sk") or ""):
                buy_btn = b
    result["buy_button"] = buy_btn
    if not buy_btn or not buy_btn.get("c"):
        result.update(ok=False, status="no_buy_button",
                      reason=f"tips 未找到安全购买按钮: {[b.get('t') for b in (vis_tip.get('btns') or [])][:10]}")
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry_run 只读：荣誉兑换 {chosen['name']} 价格 {chosen['price']}荣誉"
                              f"（icon_main_score），余额 {bal0}，购买按钮@{buy_btn['c']}，未点击"))
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    log(f"[honor] CLICK 购买 @{buy_btn['c']} item={chosen['name']} cost={chosen['price']}荣誉")
    await page.mouse.click(buy_btn["c"][0], buy_btn["c"][1])
    await page.wait_for_timeout(1800)
    vis_after = await _misc_vis(page)
    _write_json(out_dir, "after_vis.json", vis_after)
    await _shot(page, out_dir, "after_buy.png")
    after_texts = [x.get("t") for x in (vis_after.get("texts") or [])]
    after = await page.evaluate(JS_MISC_SNAP)
    _write_json(out_dir, "after_core.json", after)
    sm = summarize_honor_exchange_result(before, after, chosen["price"], chosen["name"])
    hints = [t for t in after_texts if any(k in t for k in ("消耗", "成功", "荣誉", "上限", "不足", "失败", "售罄"))][:10]
    result.update({
        "after_player": after.get("player"), "hint_texts": hints,
        "summary": sm, "resource_delta": {"integral": sm.get("integral_delta"),
                                          "gold": sm.get("gold_delta"), "coin": sm.get("coin_delta"),
                                          "bing": sm.get("bing_delta"), "jin": sm.get("jin_delta")},
        "bag_delta": sm.get("bag_delta"),
    })
    if sm.get("status") == "verify_failed" and sm.get("integral_delta") == 0 and not sm.get("item_gain") \
            and any(k in "".join(hints) for k in ("上限", "售罄", "不足", "失败")):
        result.update(ok=True, status="skipped_limit",
                      reason=f"购买未成功（{';'.join(hints[:3])}），未消耗荣誉积分与钻石；{sm.get('reason')}")
    else:
        result.update(ok=sm.get("ok"), status=sm.get("status"), reason=sm.get("reason"))
    await _close_to_main(page, log)
    _write_json(out_dir, "result.json", result)
    return result


async def allowance_subsidy_once(page, ts, out_dir, log=print, dry_run=False):
    """魂师补贴（周卡/月卡）：读状态与按钮，免费可领时领取 1 次；未激活付费入口仅记录 gated。"""
    step = "allowance_subsidy"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run)}
    before = await page.evaluate(JS_MISC_SNAP)
    _write_json(out_dir, "before_core.json", before)
    res0 = before.get("player") or {}
    result["before"] = {"player": res0}
    ps = await _panels(page)
    if "X5_AllowancePanel" not in ps:
        try:
            await page.evaluate("() => { try { com.game.monthCard.control.AllowanceControl.ins.open(); } catch(e){} }")
        except Exception:
            pass
        ok, dt, ps = await _wait_panel(page, "X5_AllowancePanel", 8.0, log)
        log(f"[allowance] X5_AllowancePanel open={ok} dt={dt}s panels={ps}")
        if not ok:
            result.update(status="no_entry", reason="未能打开 X5_AllowancePanel（魂师补贴）")
            return result
    await page.wait_for_timeout(1200)
    st = await page.evaluate(JS_ALLOWANCE_STATE)
    _write_json(out_dir, "state.json", st)
    if st.get("err"):
        result.update(status="state_error", reason=f"魂师补贴状态读取失败: {st.get('err')}")
        return result
    gate = evaluate_allowance_state(st.get("cardInfo"), st.get("stateWeek"), st.get("stateMonth"))
    vis = await _misc_vis(page)
    _write_json(out_dir, "vis.json", vis)
    await _shot(page, out_dir, "allowance.png")
    skins = [x.get("sk") for x in (vis.get("skins") or []) if "allowance" in str(x.get("sk") or "")]
    texts = [x.get("t") for x in (vis.get("texts") or [])]
    result.update({
        "state": st, "gate": gate,
        "raw_buttons": [{"t": b.get("t"), "nm": b.get("nm"), "sk": b.get("sk"), "c": b.get("c")} for b in (vis.get("btns") or [])][:20],
        "button_skins": skins[:20],
        "panel_texts": [t for t in texts if any(k in t for k in ("魂师补贴", "周卡", "月卡", "元", "领取", "购买"))][:20],
    })
    log(f"[allowance] state week={st.get('stateWeek')}/month={st.get('stateMonth')} card={st.get('cardInfo')} "
        f"skins={skins[:8]} gate={gate.get('status')}")
    if gate.get("status") == "gated_paid" and any("45_tips" in s for s in skins) and any("18_tips" in s for s in skins):
        result["buy_button_labels"] = ["45元购买(周卡 45_tips.png @(136,199))", "18元购买(月卡 18_tips.png @(137,376))"]
    if gate.get("status") in ("gated_paid", "already_claimed", "state_error"):
        after = await page.evaluate(JS_MISC_SNAP)
        _write_json(out_dir, "after_core.json", after)
        res1 = after.get("player") or {}
        delta = {k: (res1.get(k) or 0) - (res0.get(k) or 0) for k in ("gold", "coin", "bing", "jin", "integral", "level")}
        ok = bool(gate.get("ok"))
        result.update(ok=ok, status=gate.get("status"), reason=gate.get("reason"),
                      buy_clicked=False, claim_clicked=False, resource_delta=delta)
        if any(v for v in delta.values()):
            result.update(ok=False, status="safety_violation", reason=f"读取魂师补贴期间资源变化: {delta}")
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    # can_claim：找 btnGetWeek/btnGetMonth 领取按钮（仅按名字定位，拒绝购买/付费）
    want = [("btnGetWeek" if x == "week" else "btnGetMonth") for x in gate.get("claimable") or []]
    get_btn = None
    for b in (vis.get("btns") or []):
        nm = str(b.get("nm") or "")
        p = str(b.get("p") or "")
        txtn = re.sub(r"\s+", "", str(b.get("t") or ""))
        if nm in want or (any(w in p for w in want) and "领取" in txtn):
            if not any(w in (nm + txtn) for w in ("Buy", "购买", "钻石", "付费", "充值", "一键")):
                get_btn = b
                break
    result["claim_button"] = get_btn
    if not get_btn or not get_btn.get("c"):
        result.update(ok=False, status="no_claim_button",
                      reason=f"状态可领 {want} 但未定位到领取按钮（仅定位到购买按钮不点）: {[b.get('nm') for b in (vis.get('btns') or [])][:12]}")
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=f"dry_run 只读：魂师补贴可领 {want}，按钮@{get_btn.get('c')}，未点击")
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    log(f"[allowance] CLICK 领取 {get_btn.get('nm')} @{get_btn.get('c')}")
    await page.mouse.click(get_btn["c"][0], get_btn["c"][1])
    await page.wait_for_timeout(1800)
    st1 = await page.evaluate(JS_ALLOWANCE_STATE)
    after = await page.evaluate(JS_MISC_SNAP)
    _write_json(out_dir, "after_state.json", st1)
    _write_json(out_dir, "after_core.json", after)
    vis_after = await _misc_vis(page)
    _write_json(out_dir, "after_vis.json", vis_after)
    await _shot(page, out_dir, "after_claim.png")
    res1 = after.get("player") or {}
    delta = {k: (res1.get(k) or 0) - (res0.get(k) or 0) for k in ("gold", "coin", "bing", "jin", "integral", "level")}
    gate1 = evaluate_allowance_state(st1.get("cardInfo"), st1.get("stateWeek"), st1.get("stateMonth"))
    claimed_ok = True
    if "week" in (gate.get("claimable") or []) and int(st1.get("stateWeek") or 0) != 2:
        claimed_ok = False
    if "month" in (gate.get("claimable") or []) and int(st1.get("stateMonth") or 0) != 2:
        claimed_ok = False
    safety = any(v < 0 for v in delta.values())
    result.update({"after_state": st1, "after_gate": gate1, "resource_delta": delta,
                   "claim_clicked": True, "buy_clicked": False,
                   "hint_texts": [x.get("t") for x in (vis_after.get("texts") or [])
                                  if any(k in str(x.get("t") or "") for k in ("获得", "领取", "成功"))][:10]})
    if safety:
        result.update(ok=False, status="safety_violation", reason=f"魂师补贴领取后资源减少: {delta}")
    elif claimed_ok:
        result.update(ok=True, status="executed", claim_note=(f"魂师补贴免费领取 1 次：{gate.get('claimable')} → 状态2，"
                                                               f"资源Δ={delta}；未点购买/付费"))
        result["reason"] = result["claim_note"]
    else:
        result.update(ok=False, status="verify_failed",
                      reason=f"领取后状态未变为2: week={st1.get('stateWeek')}/month={st1.get('stateMonth')}")
    await _close_to_main(page, log)
    _write_json(out_dir, "result.json", result)
    return result


async def daily_gift_readonly_once(page, ts, out_dir, log=print, dry_run=True):
    """每日礼包：读价格/币种；仅购买制（钻石/魂币）→ 标记 gated 不点击、记录原因。"""
    step = "daily_gift"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "ok": False, "status": "init", "reason": "",
              "dry_run": bool(dry_run), "read_only": True, "gated": True}
    before = await page.evaluate(JS_MISC_SNAP)
    _write_json(out_dir, "before_core.json", before)
    res0 = before.get("player") or {}
    result["before"] = {"player": res0}
    ps = await _panels(page)
    if "X5_DailyGiftPanel" not in ps:
        try:
            await page.evaluate("() => { try { com.game.dailyGift.DailyGiftControl.ins.openPanel(); } catch(e){} }")
        except Exception:
            pass
        ok, dt, ps = await _wait_panel(page, "X5_DailyGiftPanel", 8.0, log)
        log(f"[dailygift] X5_DailyGiftPanel open={ok} dt={dt}s panels={ps}")
        if not ok:
            result.update(status="no_entry", reason="未能打开 X5_DailyGiftPanel（每日礼包）")
            return result
    await page.wait_for_timeout(1200)
    st = await page.evaluate(JS_DAILYGIFT_STATE)
    _write_json(out_dir, "state.json", st)
    if st.get("err"):
        result.update(status="state_error", reason=f"每日礼包配置读取失败: {st.get('err')}")
        await _close_to_main(page, log)
        return result
    gate = evaluate_daily_gift(st.get("items"))
    vis = await _misc_vis(page)
    _write_json(out_dir, "vis.json", vis)
    await _shot(page, out_dir, "dailygift.png")
    texts = [x.get("t") for x in (vis.get("texts") or [])]
    price_skins = [x.get("sk") for x in (vis.get("skins") or [])
                   if any(k in str(x.get("sk") or "") for k in ("dailyGift", "few_main_diamond", "few_main_gold"))]
    result.update({
        "state": st, "gate": gate,
        "price_lines": [f"{x.get('name')}:{x.get('price_text')}" for x in gate.get("items") or []],
        "diamond_items": [{"name": x.get("name"), "price": x.get("price"), "original": x.get("originalGold")}
                          for x in gate.get("diamond_items") or []],
        "coin_items": [{"name": x.get("name"), "price": x.get("price"), "original": x.get("originalCoin")}
                       for x in gate.get("coin_items") or []],
        "panel_texts": [t for t in texts if any(k in t for k in ("原价", "每日", "刷新", "钻石", "万", "购买"))][:30],
        "price_skins": price_skins[:12],
        "buy_clicked": False,
    })
    after = await page.evaluate(JS_MISC_SNAP)
    _write_json(out_dir, "after_core.json", after)
    res1 = after.get("player") or {}
    delta = {k: (res1.get(k) or 0) - (res0.get(k) or 0) for k in ("gold", "coin", "bing", "jin", "integral", "level")}
    result["resource_delta"] = delta
    if any(v for v in delta.values()):
        result.update(ok=False, status="safety_violation", reason=f"读取每日礼包期间资源变化: {delta}")
    elif not gate.get("ok"):
        result.update(ok=False, status=gate.get("status", "state_error"), reason=gate.get("reason"))
    elif gate.get("gated"):
        result.update(ok=True, status="gated", gated=True,
                      reason=gate.get("reason"))
    elif gate.get("free"):
        result.update(ok=True, status="skipped_free_unverified",
                      reason=(gate.get("reason") or "存在免费礼包") + "；领取按钮未校准，不盲点，资源Δ0")
    else:
        result.update(ok=True, status="read_only", reason=gate.get("reason") or "只读")
    log(f"[dailygift] status={result.get('status')} items={len(gate.get('items') or [])} "
        f"diamond={len(gate.get('diamond_items') or [])} coin={len(gate.get('coin_items') or [])} delta={delta}")
    log(f"[dailygift] reason={result.get('reason')}")
    await _close_to_main(page, log)
    _write_json(out_dir, "result.json", result)
    return result


async def alliance_treasury_box_once(page, ts, out_dir, log=print, dry_run=False):
    """宗门宝箱（更多→宗门→宗门宝库→宗门宝箱）：读可领状态→免费领取 1 个宝箱→校验。"""
    step = "alliance_treasury_box"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run)}
    before = await page.evaluate(JS_MISC_SNAP)
    _write_json(out_dir, "before_core.json", before)
    res0 = before.get("player") or {}
    result["before"] = {"player": res0}
    # 更多(197,500) → 九宫格「宗门」图标(135,334)
    base_ok = False
    no_alliance = False
    ps = []
    for attempt in range(2):
        await page.mouse.click(197, 500)
        await page.wait_for_timeout(1000)
        await page.mouse.click(135, 334)
        await page.wait_for_timeout(1600)
        ps = await _panels(page)
        log(f"[treasury] attempt{attempt} 更多→宗门 panels={ps}")
        if "X5_AllianceBaseInfoView" in ps:
            base_ok = True
            break
        if "X5_AllianceListPanel" in ps:
            # 未加入宗门时点宗门进入的是「宗门列表/申请」界面，没有宗门宝库入口
            no_alliance = True
            break
        base_ok, dt, ps = await _wait_panel(page, "X5_AllianceBaseInfoView", 3.0, log)
        if base_ok:
            break
        await _close_to_main(page, log)
        await page.wait_for_timeout(500)
    if no_alliance:
        result.update(ok=True, status="skipped_no_alliance",
                      reason="更多→宗门(135,334) 打开的是宗门列表（当前账号未加入宗门，无宗门宝库入口），按边界跳过不视为失败")
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    if not base_ok:
        result.update(status="no_entry", reason=f"更多→宗门(135,334) 未打开 X5_AllianceBaseInfoView（panels={ps}）")
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    await page.wait_for_timeout(1000)
    await page.mouse.click(234, 255)  # 宗门宝库
    await page.wait_for_timeout(1600)
    tr_ok, dt2, ps2 = await _wait_panel(page, "X5_AllianceTreasuryView", 7.0, log)
    log(f"[treasury] 宗门宝库 X5_AllianceTreasuryView open={tr_ok} dt={dt2}s panels={ps2}")
    if not tr_ok:
        result.update(status="no_treasury", reason="点击宗门宝库(234,255)未打开 X5_AllianceTreasuryView")
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    await page.wait_for_timeout(1200)
    vis = await _misc_vis(page)
    texts = [x.get("t") for x in (vis.get("texts") or [])]
    if not (any("宗门宝箱" in t for t in texts) and any("宝箱数量" in t for t in texts)):
        await page.mouse.click(81, 372)  # 宗门宝箱 tab
        await page.wait_for_timeout(1400)
        vis = await _misc_vis(page)
        texts = [x.get("t") for x in (vis.get("texts") or [])]
    _write_json(out_dir, "treasury_vis.json", vis)
    await _shot(page, out_dir, "treasury.png")
    result["panel_texts"] = [t for t in texts if any(k in t for k in ("宗门宝箱", "宝箱数量", "一键", "领取", "倒计时", "/300"))][:15]
    result["onekey_present_not_clicked"] = any("一键领取" in t for t in texts)
    if not any("宗门宝箱" in t for t in texts) or not any("宝箱数量" in t for t in texts):
        result.update(status="not_box_tab", reason="未定位到宗门宝箱页签（缺「宗门宝箱/宝箱数量」文案）")
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    state_before = await page.evaluate(JS_MISC_SNAP)
    _write_json(out_dir, "before_treasury.json", state_before)
    tr0 = state_before.get("treasury") or {}
    gate = evaluate_treasury_claim(tr0)
    result["gate"] = gate
    result["treasury_before"] = {"canGetNum": tr0.get("canGetNum"), "count": tr0.get("count")}
    log(f"[treasury] canGet={tr0.get('canGetNum')} count={tr0.get('count')} gate={gate.get('status')} "
        f"target={json.dumps(gate.get('target'), ensure_ascii=False)[:240]}")
    if not gate.get("ok"):
        after = await page.evaluate(JS_MISC_SNAP)
        _write_json(out_dir, "after_treasury.json", after)
        result.update(ok=True, status="skipped_no_claimable", reason=gate.get("reason"))
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    target = gate["target"]
    result["target"] = target
    tr_items = tr0.get("items") or []
    target_index = next((i for i, x in enumerate(tr_items) if str(x.get("key")) == str(target.get("key"))), 0)
    # 定位领取按钮（限定宝库 itemN 行内 gamebutton_blue，排除一键领取）
    claim_btn = None
    for b in (vis.get("btns") or []):
        p = str(b.get("p") or "")
        ttxt = str(b.get("t") or "")
        txtn = re.sub(r"\s+", "", ttxt)
        if txtn and set(txtn) <= {"领", "取"} and "一键" not in ttxt \
                and "AllianceTreasuryView" in p and f"item{target_index}" in p \
                and str(b.get("sk") or "") == "x5_comp/gamebutton_blue.png":
            claim_btn = b
            break
    if not claim_btn:
        for b in (vis.get("btns") or []):
            p = str(b.get("p") or "")
            ttxt = str(b.get("t") or "")
            txtn = re.sub(r"\s+", "", ttxt)
            if txtn and set(txtn) <= {"领", "取"} and "一键" not in ttxt \
                    and "AllianceTreasuryView" in p and "item" in p \
                    and str(b.get("sk") or "") == "x5_comp/gamebutton_blue.png":
                claim_btn = b
                break
    result["claim_button"] = claim_btn
    if not claim_btn or not claim_btn.get("c"):
        result.update(ok=False, status="no_claim_button",
                      reason=f"未定位到宝箱领取按钮（item{target_index}）；拒绝点击一键领取/其他按钮")
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry_run 只读：宗门宝箱 {target.get('boxName')}(key={target.get('key')}) 状态1，"
                              f"可领数 {tr0.get('canGetNum')}，领取按钮@{claim_btn['c']}，未点击"))
        await _close_to_main(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    log(f"[treasury] CLICK 领取 @{claim_btn['c']} box={target.get('boxName')} key={target.get('key')}")
    await page.mouse.click(claim_btn["c"][0], claim_btn["c"][1])
    await page.wait_for_timeout(1800)
    vis_after = await _misc_vis(page)
    _write_json(out_dir, "after_vis.json", vis_after)
    await _shot(page, out_dir, "after_claim.png")
    after_texts = [x.get("t") for x in (vis_after.get("texts") or [])]
    after = await page.evaluate(JS_MISC_SNAP)
    _write_json(out_dir, "after_treasury.json", after)
    tr1 = after.get("treasury") or {}
    sm = summarize_treasury_claim_result(state_before, after, target_key=None)
    hints = [t for t in after_texts if any(k in t for k in ("领取成功", "获得", "已领取")) or (target.get("boxName") and target["boxName"] in t)][:10]
    result.update({
        "treasury_after": {"canGetNum": tr1.get("canGetNum"), "count": tr1.get("count")},
        "hint_texts": hints, "summary": sm,
        "resource_delta": {"gold": sm.get("gold_delta"), "coin": sm.get("coin_delta"),
                           "integral": sm.get("integral_delta"), "bing": sm.get("bing_delta"),
                           "jin": sm.get("jin_delta")},
        "reward": sm.get("reward"),
        "onekey_present_not_clicked": True,
    })
    result.update(ok=sm.get("ok"), status=sm.get("status"), reason=sm.get("reason"))
    await _close_to_main(page, log)
    _write_json(out_dir, "result.json", result)
    return result


# ────────────────────────── 离线自检 ──────────────────────────

# ────────────────────────── 11) 摇钱树（免费招财）/ 资源找回（活跃值） ──────────────────────────

JS_FIND_ACTIVITY_TAB = r"""(name) => { try {
  const L=window.Laya, st=L.stage; if(!L||!st) return null;
  const sx=273/(st.width||576), sy=519/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  let hit=null; const seen=new Set();
  const walk=(n,d)=>{ if(!n||seen.has(n)||d>28||hit)return; seen.add(n);
    if(effVis(n) && n.name===name){
      try{ const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));
        const c=[Math.round(q.x*sx),Math.round(q.y*sy)];
        if(c[1]>=440 && c[1]<=495){ hit={nm:n.name, c:c}; return; } }catch(e){}
    }
    let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const c of ch)walk(c,d+1);
  };
  walk(st,0); return hit;
} catch(e){ return null; } }"""


async def _open_activity_tab(page, ts, tab_node, panel_name, out_dir=None, log=print):
    """打开 活动福利 → 指定运行时页签（QUICK_FIGHT/moneyTree/signIn）。"""
    from . import framework
    ps = await _panels(page)
    if panel_name not in ps:
        r = await framework._click_template(page, ts, "活动福利", 0.85, 3, log)
        if not r.get("ok"):
            return False, await _panels(page)
        okp, _ = await framework.wait_any_panel(page, ("X5_SignView", "X5_MoneyTree", "X5_QuickBattlePanel"),
                                                timeout_ms=8000)
        if not okp:
            return False, await _panels(page)
    if panel_name in await _panels(page):
        return True, await _panels(page)
    hit = None
    try:
        hit = await page.evaluate(JS_FIND_ACTIVITY_TAB, tab_node)
    except Exception:
        hit = None
    xy = (hit or {}).get("c") if isinstance(hit, dict) else None
    if xy and xy[0] > 245:
        await _drag(page, 230, 464, 130, 464)
        try:
            hit = await page.evaluate(JS_FIND_ACTIVITY_TAB, tab_node)
            xy = (hit or {}).get("c") if isinstance(hit, dict) else xy
        except Exception:
            pass
    xy = xy or {"moneyTree": [222, 464], "QUICK_FIGHT": [86, 464], "signIn": [268, 464]}.get(tab_node, [222, 464])
    if log:
        log(f"[activity] click tab {tab_node} @{xy} -> wait {panel_name}")
    await page.mouse.click(int(xy[0]), int(xy[1]))
    ok, dt, ps2 = await _wait_panel(page, panel_name, 8.0, log)
    await page.wait_for_timeout(800)
    return ok, ps2


def _parse_ratio(texts):
    for t in texts or []:
        m = re.search(r"(\d+)\s*/\s*(\d+)", str(t))
        if m:
            return int(m.group(1)), int(m.group(2))
    return None


async def money_tree_free_once(page, ts, out_dir, log=print, dry_run=False):
    """摇钱树免费招财：活动福利→摇钱树→仅点「免费」按钮 1 次；校验次数 -1/魂币增加/钻石金币不变。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": "money_tree_free", "ok": False, "status": "init", "reason": ""}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    okp, ps = await _open_activity_tab(page, ts, "moneyTree", "X5_MoneyTree", out_dir, log)
    result["entry"] = {"ok": okp, "panels": ps}
    if not okp:
        result.update(status="no_entry", reason=f"未打开 X5_MoneyTree（panels={ps}）")
        return result
    vis_b = await _vis(page)
    _write_json(out_dir, "before_vis.json", vis_b)
    await _shot(page, out_dir, "before.png")
    tb = _texts(vis_b)
    times_b = _parse_ratio(tb)
    has_free = any("免费" in t for t in tb)
    result["before"] = {"texts": tb[:30], "times": times_b, "has_free": has_free,
                        "resources": before.get("resources")}
    if not has_free:
        result.update(ok=True, status="skipped_no_free",
                      reason=f"摇钱树面板未见「免费」按钮（可能免费次数已用完）: {tb[:20]}")
        await _close_all(page, log)
        return result
    if times_b and times_b[0] <= 0:
        result.update(ok=True, status="skipped_no_times", reason=f"摇钱树今日免费次数已用完 {times_b[0]}/{times_b[1]}")
        await _close_all(page, log)
        return result
    xy = await cleanup._click_text(page, "免费", panel="X5_MoneyTree", log=log)
    if not xy:
        result.update(ok=True, status="skipped_ui_changed",
                      reason="面板存在免费文案但未定位到可点击的免费招财按钮（界面已变化），按安全策略不盲点")
        await _close_all(page, log)
        _write_json(out_dir, "result.json", result)
        return result
    result["click"] = xy
    if dry_run:
        result.update(ok=True, status="dry_run", reason=f"已定位免费招财按钮@{xy}（未点击），当前次数={times_b}")
        await _close_all(page, log)
        return result
    log(f"[money_tree] click 免费招财 @{xy} times_before={times_b}")
    await page.mouse.click(xy[0], xy[1])
    await page.wait_for_timeout(2200)
    try:
        from . import tasks as _tasks
        await _tasks.close_reward_popups(page, ts, max_rounds=10, log=log)
    except Exception:
        pass
    await page.wait_for_timeout(700)
    vis_a = await _vis(page)
    _write_json(out_dir, "after_vis.json", vis_a)
    await _shot(page, out_dir, "after.png")
    ta = _texts(vis_a)
    times_a = _parse_ratio(ta)
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    rb, ra = before.get("resources") or {}, after.get("resources") or {}
    res_delta = {k: (ra.get(k) - rb.get(k)) for k in ("diamond", "gold", "coin")
                 if isinstance(rb.get(k), (int, float)) and isinstance(ra.get(k), (int, float))}
    result["after"] = {"texts": ta[:30], "times": times_a, "resources": ra}
    result["deltas"] = {"times_before": times_b, "times_after": times_a, "resources": res_delta}
    if res_delta.get("diamond", 0) < 0 or res_delta.get("gold", 0) < 0:
        result.update(status="safety_violation", reason=f"摇钱树免费招财出现钻石/金币减少: {res_delta}")
    elif times_b and times_a and times_a[0] == times_b[0] - 1:
        result.update(ok=True, status="executed",
                      reason=f"免费招财 1 次成功：次数 {times_b[0]}->{times_a[0]}/{times_b[1]}，魂币变化 {res_delta.get('coin')}，钻石/金币未减少")
    elif res_delta.get("coin", 0) > 0 and not res_delta.get("diamond") and not res_delta.get("gold"):
        result.update(ok=True, status="executed",
                      reason=f"免费招财 1 次完成（次数文案未刷新，魂币 +{res_delta.get('coin')}，钻石/金币未变化）")
    else:
        result.update(status="unverified", reason=f"点击免费后次数/魂币未达预期: times={times_b}->{times_a} delta={res_delta}")
    await _close_all(page, log)
    return result


async def resource_recover_once(page, ts, out_dir, log=print, dry_run=False):
    """资源找回：每日必做→资源找回→X5_Recover；用「活跃值」找回 1 次最便宜项，不碰钻石/付费。"""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": "resource_recover", "ok": False, "status": "init", "reason": ""}
    before = await _core(page)
    _write_json(out_dir, "before_core.json", before)
    ps = await _panels(page)
    if "X5_Recover" not in ps:
        from . import daily_run as _dr
        if not await _dr._ensure_main(page, ts, log):
            result.update(status="no_entry", reason="回主界面失败")
            return result
        await page.mouse.click(16, 150)
        await page.wait_for_timeout(1300)
        ps = await _panels(page)
        if "X5_Recover" not in ps:
            if "X5_DayTaskPanel" not in ps:
                okp, dt, ps = await _wait_panel(page, "X5_DayTaskPanel", 5.0, log)
                if not okp:
                    result.update(status="no_entry", reason=f"未打开 X5_DayTaskPanel（panels={ps}）")
                    return result
            hit = await page.evaluate(JS_FIND_ACTIVITY_TAB, "recover")
            xy = (hit or {}).get("c") if isinstance(hit, dict) else [177, 464]
            log(f"[recover] click 资源找回 tab @{xy}")
            await page.mouse.click(int(xy[0]), int(xy[1]))
            okr, dtr, ps = await _wait_panel(page, "X5_Recover", 8.0, log)
            if not okr:
                result.update(status="no_entry", reason=f"未打开 X5_Recover（panels={ps}）")
                return result
    await page.wait_for_timeout(900)
    vis_b = await _vis(page)
    _write_json(out_dir, "before_vis.json", vis_b)
    await _shot(page, out_dir, "before.png")
    vtexts = (vis_b.get("texts") or [])

    def _parse_recover(vis):
        avail = None
        for t in (vis.get("texts") or []):
            tt = str(t.get("t") or "").strip()
            c = t.get("c") or [0, 0]
            if c[1] <= 100 and tt.isdigit():
                avail = int(tt)
                break
        rows = []
        for t in (vis.get("texts") or []):
            tt = re.sub(r"\s+", "", str(t.get("t") or ""))
            c = t.get("c") or [0, 0]
            m = re.match(r"^(\d+)/次$", tt)
            if m and c[0] < 160 and c[1] > 90:
                cost = int(m.group(1))
                name = next((str(x.get("t")) for x in (vis.get("texts") or [])
                             if x.get("c") and abs(x["c"][0] - 105) <= 15 and 15 <= (c[1] - 27 - x["c"][1]) <= 35
                             and str(x.get("t") or "").strip()), "?")
                rows.append({"name": name, "cost": cost, "y": c[1]})
        btns = []
        for b in (vis.get("buttons") or []):
            txt = re.sub(r"\s+", "", str(b.get("txt") or ""))
            if txt == "找回" and b.get("c"):
                btns.append({"txt": txt, "c": b["c"], "src": b.get("src")})
        if not btns:
            # 按钮文字节点本身不挂 click（click 在按钮父节点上），改从 texts 中按文字坐标定位
            for t in (vis.get("texts") or []):
                tt = re.sub(r"\s+", "", str(t.get("t") or ""))
                if tt == "找回" and t.get("c"):
                    btns.append({"txt": tt, "c": t["c"], "src": None})
        return {"avail": avail, "rows": rows, "btns": btns}

    info_b = _parse_recover(vis_b)
    result["before"] = {"info": info_b, "texts": _texts(vis_b)[:40], "resources": before.get("resources")}
    avail = info_b.get("avail")
    if avail is None:
        result.update(status="read_error", reason=f"未读到「今日可用活跃值」（texts={_texts(vis_b)[:20]}）")
        await _close_all(page, log)
        return result
    candidates = [r for r in info_b["rows"] if r["cost"] <= avail]
    if not candidates:
        result.update(ok=True, status="skipped_insufficient_activity",
                      reason=f"昨日可用活跃值 {avail} 不足以找回任何项目（最低花费 {min([r['cost'] for r in info_b['rows']] or [0])}）")
        await _close_all(page, log)
        return result
    candidates.sort(key=lambda r: (r["cost"], r["y"]))
    target = candidates[0]
    btn = next((b for b in info_b["btns"] if abs(b["c"][1] - (target["y"] - 14)) <= 16), None)
    if not btn:
        result.update(status="no_button", reason=f"未定位「{target['name']}」行的找回按钮")
        await _close_all(page, log)
        return result
    result["target"] = {"name": target["name"], "cost": target["cost"], "button": btn["c"], "avail_before": avail}
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=f"dry_run：活跃值 {avail}，将花费 {target['cost']} 找回「{target['name']}」一次（未点击）")
        await _close_all(page, log)
        return result
    log(f"[recover] click 找回「{target['name']}」 cost={target['cost']} avail={avail} @{btn['c']}")
    await page.mouse.click(btn["c"][0], btn["c"][1])
    await page.wait_for_timeout(1400)
    ps_mid = await _panels(page)
    dialog_cost = target["cost"]
    if any(("RecoverWin" in p or "CueBox" in p or "Alert" in p or "MsgBox" in p) for p in ps_mid):
        vmid = await _vis(page)
        mtexts = _texts(vmid)
        ctext = " ".join(mtexts)
        result["confirm"] = {"panels": ps_mid, "texts": mtexts[:15]}
        if any(w in ctext for w in ("钻石", "充值", "付费")):
            result.update(status="safety_violation", reason=f"找回确认框出现付费/钻石文案: {mtexts[:10]}")
            await _close_all(page, log)
            return result
        m_cost = re.search(r"花费[:：\s]*(\d+)", ctext)
        if m_cost:
            dialog_cost = int(m_cost.group(1))
        if dialog_cost > avail:
            # 确认框默认数量花费超过可用活跃值：取消，不扣费
            c_xy = await cleanup._click_text(page, "取消", panel="X5_RecoverWin", log=log)
            if c_xy:
                await page.mouse.click(c_xy[0], c_xy[1])
                await page.wait_for_timeout(700)
            await _close_all(page, log)
            result.update(ok=True, status="skipped_insufficient_activity",
                          reason=f"找回确认框花费 {dialog_cost} > 可用活跃值 {avail}，已取消不找回")
            return result
        panel_c = "X5_RecoverWin" if "X5_RecoverWin" in ps_mid else "X5_CueBox"
        cxy = await cleanup._click_text(page, "确定", panel=panel_c, log=log) or \
            await cleanup._click_text(page, "确认", panel=panel_c, log=log)
        if not cxy:
            log("[recover] 未定位到确认按钮，按安全策略不盲点（避免点到付费/钻石找回）")
            await _close_all(page, log)
            result.update(ok=True, status="skipped_ui_changed",
                          reason="找回确认框未定位到确定按钮（界面已变化），按安全策略不盲点")
            _write_json(out_dir, "result.json", result)
            return result
        if cxy:
            log(f"[recover] click confirm 确定 @{cxy} dialog_cost={dialog_cost}")
            await page.mouse.click(cxy[0], cxy[1])
            await page.wait_for_timeout(1800)
    try:
        from . import tasks as _tasks
        await _tasks.close_reward_popups(page, ts, max_rounds=10, log=log)
    except Exception:
        pass
    await page.wait_for_timeout(800)
    vis_a = await _vis(page)
    _write_json(out_dir, "after_vis.json", vis_a)
    await _shot(page, out_dir, "after.png")
    info_a = _parse_recover(vis_a)
    after = await _core(page)
    _write_json(out_dir, "after_core.json", after)
    rb, ra = before.get("resources") or {}, after.get("resources") or {}
    res_delta = {k: (ra.get(k) - rb.get(k)) for k in ("diamond", "gold", "coin")
                 if isinstance(rb.get(k), (int, float)) and isinstance(ra.get(k), (int, float))}
    result["after"] = {"info": info_a, "resources": ra}
    spent = (avail - info_a["avail"]) if info_a.get("avail") is not None else None
    result["deltas"] = {"activity": -spent if spent is not None else None,
                        "resources": res_delta, "dialog_cost": dialog_cost, "unit_cost": target["cost"]}
    if res_delta.get("diamond", 0) < 0 or res_delta.get("gold", 0) < 0:
        result.update(status="safety_violation", reason=f"资源找回出现钻石/金币减少: {res_delta}")
    elif spent is not None and spent > 0 and spent % max(1, target["cost"]) == 0 and spent <= avail:
        # 确认框默认按次数（通常 3 次）找回，花费为「单次费用 x 次数」，校验为单次费用的整数倍即可
        result.update(ok=True, status="executed",
                      reason=(f"资源找回「{target['name']}」成功：活跃值 {avail}->{info_a['avail']}（消耗 {spent}，"
                              f"单次费用 {target['cost']}），钻石/金币未减少"))
    else:
        result.update(status="unverified",
                      reason=f"找回后活跃值未按预期扣减: {avail}->{info_a.get('avail')}（单次费用 {target['cost']}）")
    await _close_all(page, log)
    return result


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
    # 15) 神魂祈愿门禁：免费次数>0 放行；=0 拒绝且不碰付费/金币
    pg1 = evaluate_soulpray_gate(1, 0, 0, 163)
    pg2 = evaluate_soulpray_gate(0, 2, 3, 162)
    if pg1["free"] and pg1["status"] == "ok" and (not pg2["free"]) and pg2["status"] == "no_free" and pg2["paid_pray_blocked"]:
        details.append("PASS evaluate_soulpray_gate free>0 放行 / free=0 拒绝付费祈愿")
    else:
        ok = False; details.append(f"FAIL evaluate_soulpray_gate 分支异常: {pg1} / {pg2}")
    # 16) 神魂祈愿结算校验：次数-1/总次数+1/奖励>0/资源Δ0；资源变化判 safety_violation
    ps_ok = summarize_soulpray_result(
        {"freeTime": 2, "totalTimes": 162, "itemCount": 0, "getExp": 0},
        {"freeTime": 1, "totalTimes": 163, "itemCount": 0, "getExp": 6025973, "exReward": []},
        dialog_texts=["您将获得 2299990(+3725983) 神魂，确定进行祈愿？"],
        end_texts=["本次祈愿获得以下收益", "6025973"],
        resource_delta={"diamond": 0, "gold": 0, "coin": 0})
    ps_bad = summarize_soulpray_result(
        {"freeTime": 1, "totalTimes": 163, "itemCount": 0},
        {"freeTime": 0, "totalTimes": 164, "itemCount": 0, "getExp": 100},
        resource_delta={"diamond": 0, "gold": -10, "coin": 0})
    if ps_ok["ok"] and ps_ok["status"] == "executed" and ps_ok["getExp"] == 6025973 and (not ps_bad["ok"]) and ps_bad["status"] == "safety_violation":
        details.append("PASS summarize_soulpray_result 校验次数/奖励/资源Δ0 且资源减少判 safety_violation")
    else:
        ok = False; details.append(f"FAIL summarize_soulpray_result 异常: {ps_ok} / {ps_bad}")
    # 17) 神魂试炼门禁：2/2 免费放行；用尽拒绝购买；2倍挑战消耗 min(2, remaining)
    sg1 = evaluate_soultrial_gate({"useTimes": 0, "haveBuyTimes": 0, "backTimes": 0, "itemTimes": 0}, 2, multi_times=2)
    sg2 = evaluate_soultrial_gate({"useTimes": 2, "haveBuyTimes": 0, "backTimes": 0, "itemTimes": 0}, 2)
    sg3 = evaluate_soultrial_gate({"useTimes": 1, "haveBuyTimes": 0, "backTimes": 0, "itemTimes": 0}, 2)
    sg4 = evaluate_soultrial_gate({"useTimes": 1, "haveBuyTimes": 0, "backTimes": 0, "itemTimes": 0}, 2, multi_times=2)
    if (sg1["free"] and sg1["remaining"] == 2 and sg1["enterTime"] == 2 and sg4["enterTime"] == 1
            and (not sg2["free"]) and sg2["status"] == "no_free" and sg2["buy_blocked"] and sg3["enterTime"] == 1):
        details.append("PASS evaluate_soultrial_gate 免费2次放行/用尽拒绝/2倍挑战消耗min(多倍,剩余)")
    else:
        ok = False; details.append(f"FAIL evaluate_soultrial_gate 分支异常: {sg1} / {sg2} / {sg3} / {sg4}")
    # 18) 神魂试炼结算校验：层数/关卡奖励/击杀神魂/次数消耗；购买次数变化判 safety_violation
    st_ok = summarize_soultrial_result(
        {"useTimes": 0, "haveBuyTimes": 0, "backTimes": 0, "itemTimes": 0},
        {"useTimes": 2, "haveBuyTimes": 0, "backTimes": 0, "itemTimes": 0},
        end_info={"floor": 29, "passLevel": 6, "expToPool": 11853822, "extraExp": 2820348,
                  "coin": 0, "modelIDs": {}, "timeUp": True, "floorUp": True},
        texts=["挑战关数：", "28关", "关卡奖励：", "903.3万", "杀怪神魂奖励：", "282.0万"],
        resource_delta={"diamond": 0, "gold": 0, "coin": 0}, gate=sg1)
    st_buy = summarize_soultrial_result(
        {"useTimes": 0, "haveBuyTimes": 0}, {"useTimes": 1, "haveBuyTimes": 1},
        end_info={"floor": 2, "expToPool": 100, "extraExp": 20},
        resource_delta={"diamond": 0, "gold": 0, "coin": 0}, gate=sg1)
    if (st_ok["ok"] and st_ok["level_reward"] == 9033474 and st_ok["extra_exp"] == 2820348
            and st_ok["used_delta"] == 2 and st_ok["floor"] == 29 and st_ok["fight_round"] == 28
            and (not st_buy["ok"]) and st_buy["status"] == "safety_violation"):
        details.append("PASS summarize_soultrial_result 校验第7层29轮/关卡9033474+杀怪2820348/次数消耗/禁购买")
    else:
        ok = False; details.append(f"FAIL summarize_soultrial_result 异常: {st_ok} / {st_buy}")
    # 19) 神界Boss门禁与目标选择：疲劳0/2+存活放行；满/无存活拒绝；挑存活最低 mapId
    kg1 = evaluate_kfboss_gate(0, 2, alive_count=2)
    kg2 = evaluate_kfboss_gate(2, 2, alive_count=2)
    kg3 = evaluate_kfboss_gate(0, 2, alive_count=0)
    picked = pick_alive_kfboss([
        {"mapId": 96101, "isDead": True, "curHp": 0},
        {"mapId": 96110, "isDead": False, "curHp": 100},
        {"mapId": 96102, "isDead": False, "curHp": 5},
    ])
    if (kg1["free"] and kg1["remaining"] == 2 and kg1["diamond_revive_blocked"]
            and (not kg2["free"]) and kg2["status"] == "fatigue_full"
            and (not kg3["free"]) and kg3["status"] == "no_alive_boss"
            and picked and picked["mapId"] == 96102):
        details.append("PASS evaluate_kfboss_gate 疲劳/存活门禁 与 pick_alive_kfboss 选存活最低 mapId")
    else:
        ok = False; details.append(f"FAIL evaluate_kfboss_gate/pick 异常: {kg1} / {kg2} / {kg3} / {picked}")
    # 20) 神界Boss结算校验：疲劳+1/伤害/奖励/拒绝钻石复活
    ks_ok = summarize_kfboss_result(
        {"tired": 0, "total": 2}, {"tired": 1, "total": 2},
        end_info={"target_map_id": 96102, "boss_hp_start": 750484020, "boss_hp_end": 0,
                  "killed": True, "owner_name": "影53", "rewards": [{"num": 1}],
                  "diamond_revive_clicked": False},
        texts=["成功击杀", "获得奖励"], resource_delta={"diamond": 0, "gold": 0}, relive_seen=True)
    ks_bad = summarize_kfboss_result(
        {"tired": 0, "total": 2}, {"tired": 1, "total": 2},
        end_info={"diamond_revive_clicked": True}, resource_delta={"diamond": -20, "gold": 0},
        relive_seen=True)
    if (ks_ok["ok"] and ks_ok["damage"] == 750484020 and ks_ok["tired_after"] == 1
            and ks_ok["diamond_revive_clicked"] is False
            and (not ks_bad["ok"]) and ks_bad["status"] == "safety_violation"):
        details.append("PASS summarize_kfboss_result 校验疲劳+1/伤害/奖励 且拒绝钻石复活与资源减少")
    else:
        ok = False; details.append(f"FAIL summarize_kfboss_result 异常: {ks_ok} / {ks_bad}")
    # 21) 神界PVP只读状态汇总：不参战/不买复活
    dv = summarize_divpvp_state({
        "checkInGame": False, "curTotalState": 0, "curCityInfo": None,
        "usePoolTimes": 0, "useOutofBattleTimes": 0, "useTeleportTimes": 0,
        "firstToDead": False, "cityCount": 103, "playerCount": 1066, "hasSelfInfo": True,
        "self": {"cityId": 14407, "status": 5, "countryId": 4, "attackCityId": 0, "roadsLen": 2},
        "extra": {"reliveTimes": 4, "todayBuyTimes": 0, "weekFreeUsed": 1, "weekFreeUsedRole": 0},
    })
    if dv["ok"] and dv["status"] == "read_only" and dv["fought"] is False and dv["bought_relive"] is False and dv["revive_blocked"]:
        details.append("PASS summarize_divpvp_state 只读状态（不参战/不买复活/资源Δ0）")
    else:
        ok = False; details.append(f"FAIL summarize_divpvp_state 异常: {dv}")

    # 24) 荣誉兑换：门禁拒绝钻石/余额不足/限购满；选最便宜项；结算校验积分-50/背包+1/资源Δ0，钻石减少判 safety_violation
    hg1 = evaluate_honor_exchange(50, "50荣誉", 251665)
    hg2 = evaluate_honor_exchange(10, "10钻石", 251665)
    hg3 = evaluate_honor_exchange(50, "50荣誉", 20)
    hg4 = evaluate_honor_exchange(500, "500荣誉", 251665, "本日限购1次(1/1)")
    hchosen = pick_honor_exchange_item([
        {"idx": 0, "texts": ["道具名称七个字", "500", "500", "月影魅舞", "月影魅舞", "本日限购1次(0/1)"], "c": [58, 129]},
        {"idx": 7, "texts": ["道具名称七个字", "50", "50", "易魂魔石", "易魂魔石"], "c": [137, 311]},
    ], 251665)
    htip_bad = evaluate_honor_tip(["购 买", "易魂魔石", "价格：", "50钻石", "易魂魔石"], ["x5_comp/icon_main_diamond.png"], "易魂魔石", 50, 251665)
    hbefore = {"player": {"integral": 251665, "gold": 25864, "coin": 3038641812, "bing": 0, "jin": 0},
               "bag": {"counts": {"8000100": 3}, "names": {"8000100": "易魂魔石"}}}
    hafter = {"player": {"integral": 251615, "gold": 25864, "coin": 3038641812, "bing": 0, "jin": 0},
              "bag": {"counts": {"8000100": 4}, "names": {"8000100": "易魂魔石"}}}
    hsm = summarize_honor_exchange_result(hbefore, hafter, 50, "易魂魔石")
    hbad = summarize_honor_exchange_result(hbefore, dict(hafter, player=dict(hafter["player"], gold=25764, integral=251615)), 50, "易魂魔石")
    if (hg1["ok"] and hg1["free"] and (not hg2["ok"]) and hg2["status"] == "blocked_cost"
            and (not hg3["ok"]) and hg3["status"] == "insufficient"
            and (not hg4["ok"]) and hg4["status"] == "limit_reached"
            and hchosen and hchosen["name"] == "易魂魔石" and hchosen["price"] == 50
            and (not htip_bad["ok"]) and hsm["ok"] and hsm["status"] == "executed"
            and hsm["integral_delta"] == -50 and hsm["item_gain"] == 1
            and (not hbad["ok"]) and hbad["status"] == "safety_violation"):
        details.append("PASS 荣誉兑换：荣誉价放行/拒钻石与余额不足/限购满/选最便宜50荣誉易魂魔石/结算校验与钻石减少safety_violation")
    else:
        ok = False; details.append(f"FAIL 荣誉兑换逻辑异常: hg1={hg1} hg2={hg2} hchosen={hchosen} tip_bad={htip_bad} hsm={hsm} hbad={hbad}")

    # 25) 魂师补贴：未激活(0/0)→gated_paid 不点购买；可领(1/0)→can_claim；已领(2/2)→already_claimed
    ag1 = evaluate_allowance_state({"weekCardReward": 0, "weekCardDay": 0, "monthCardReward": 0, "monthCardDay": 0}, 0, 0)
    ag2 = evaluate_allowance_state({"weekCardReward": 1, "weekCardDay": 1, "monthCardReward": 0, "monthCardDay": 0}, 1, 0)
    ag3 = evaluate_allowance_state({"weekCardReward": 0, "weekCardDay": 7, "monthCardReward": 0, "monthCardDay": 7}, 2, 2)
    if (ag1["ok"] and (not ag1["free"]) and ag1["status"] == "gated_paid" and ag1["buy_blocked"]
            and "45元购买" in ag1["reason"] and "18元购买" in ag1["reason"]
            and ag2["ok"] and ag2["free"] and ag2["status"] == "can_claim" and ag2["claimable"] == ["week"]
            and ag3["ok"] and (not ag3["free"]) and ag3["status"] == "already_claimed"):
        details.append("PASS 魂师补贴：未激活0/0→gated_paid(45元/18元购买不点)/可领1→can_claim/已领2/2→already_claimed")
    else:
        ok = False; details.append(f"FAIL 魂师补贴状态逻辑异常: {ag1} / {ag2} / {ag3}")

    # 26) 每日礼包：钻石(gold)/魂币(coin)价格识别；购买制→gated 不买；reason 列价格与原因
    dg_items = [
        {"id": 174, "name": "贵族兽魂礼包", "type": 65, "gold": 60, "originalGold": 140, "coin": 0, "originalCoin": 0, "maxNum": 4},
        {"id": 138, "name": "暗器百解礼包", "type": 51, "gold": 298, "originalGold": 680, "coin": 0, "originalCoin": 0, "maxNum": 1},
        {"id": 300, "name": "坐骑升级礼包Ⅰ", "type": 80, "gold": 0, "originalGold": 0, "coin": 600000, "originalCoin": 3600000, "maxNum": 3},
    ]
    dg = evaluate_daily_gift(dg_items)
    dg_free = evaluate_daily_gift([{"id": 1, "name": "免费礼包", "type": 1, "gold": 0, "originalGold": 0, "coin": 0, "originalCoin": 0}])
    if (dg["ok"] and dg["gated"] and (not dg["free"]) and dg["status"] == "gated"
            and len(dg["diamond_items"]) == 2 and len(dg["coin_items"]) == 1
            and "钻石价" in dg["reason"] and "60" in dg["reason"] and "298" in dg["reason"]
            and dg_free["ok"] and dg_free["free"] and dg_free["status"] == "can_claim_free"):
        details.append("PASS 每日礼包：钻石价2项+魂币价1项→gated 不买并记录价格原因；免费礼包识别 can_claim_free")
    else:
        ok = False; details.append(f"FAIL 每日礼包判定异常: {dg} / {dg_free}")

    # 27) 宗门宝箱：选首个 status=1；领取校验 status 1→2/可领数-1/魂币+4000/资源无扣减；资源减少 safety_violation
    tstate = {"canGetNum": 258, "items": [
        {"key": "71", "status": 1, "itemModelId": 113311, "boxName": "首领·嗜血狼盗宝箱", "item": {"itemModeId": 113311, "num": 1}},
        {"key": "72", "status": 1, "itemModelId": 113326, "boxName": "首领·曼陀罗蛇宝箱", "item": {"itemModeId": 113326, "num": 1}},
    ]}
    tg = evaluate_treasury_claim(tstate)
    tb = {"player": {"gold": 25864, "coin": 3038641812, "integral": 251615, "bing": 0, "jin": 0, "contribution": 502520},
          "treasury": tstate, "bag": {"counts": {}, "names": {}}}
    ta = {"player": {"gold": 25864, "coin": 3038645812, "integral": 251615, "bing": 0, "jin": 0, "contribution": 502520},
          "treasury": {"canGetNum": 257, "items": [
              {"key": "71", "status": 2, "itemModelId": 113311, "boxName": "首领·嗜血狼盗宝箱", "item": {"itemModeId": 2, "num": 4000}},
              {"key": "72", "status": 1, "itemModelId": 113326, "boxName": "首领·曼陀罗蛇宝箱", "item": {"itemModeId": 113326, "num": 1}},
          ]}, "bag": {"counts": {}, "names": {}}}
    tsm = summarize_treasury_claim_result(tb, ta, target_key="71")
    tsm2 = summarize_treasury_claim_result(tb, ta, target_key=None)
    tbad = summarize_treasury_claim_result(tb, dict(ta, player=dict(ta["player"], gold=25854)), target_key="71")
    ta2 = {"player": {"gold": 25864, "coin": 3038641812, "integral": 251615, "bing": 0, "jin": 0, "contribution": 502550},
           "treasury": {"canGetNum": 257, "items": [
               {"key": "71", "status": 2, "itemModelId": 113311, "boxName": "首领·嗜血狼盗宝箱", "item": {"itemModeId": 6, "num": 30}},
               {"key": "72", "status": 1, "itemModelId": 113326, "boxName": "首领·曼陀罗蛇宝箱", "item": {"itemModeId": 113326, "num": 1}},
           ]}, "bag": {"counts": {}, "names": {}}}
    tsm3 = summarize_treasury_claim_result(tb, ta2, target_key="71")
    if (tg["ok"] and tg["free"] and tg["target"]["key"] == "71"
            and tsm["ok"] and tsm["status"] == "executed"
            and tsm2["ok"] and tsm2["target_key"] == "71"
            and tsm["coin_delta"] == 4000 and tsm["can_get_after"] == 257
            and tsm3["ok"] and tsm3["contribution_delta"] == 30
            and (not tbad["ok"]) and tbad["status"] == "safety_violation"):
        details.append("PASS 宗门宝箱：选首个status=1/领取校验status1→2+可领数-1+魂币+4000/宗门贡献+30/资源减少safety_violation")
    else:
        ok = False; details.append(f"FAIL 宗门宝箱逻辑异常: tg={tg} tsm={tsm} tbad={tbad} tsm3={tsm3}")
    return ok, details
