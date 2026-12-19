"""补充战斗/分解步骤（斗魂场、杀戮之都、学院试炼、海神九考、魂环分解）。

设计原则（docs/13 / docs/14）：
  - 所有步骤先做时间窗口判断；窗口外返回 ok=True/status=skipped_out_of_window，不算失败；
  - 先读取次数并做门禁；次数为 0/不足时返回 ok=True/status=skipped_*，绝不购买次数；
  - 进入/挑战/扫荡前记录前后运行时状态与资源；结算等待有上限（max_wait_s），超时安全退出并记 timeout；
  - 结算面板只点确认/确定，绝不点复活/购买/钻石/付费/取消；
  - 顶号提示（X5_CueBox 帐号已在其它地方登录）在轮询中立即返回 relogin_detected，
    由 daily_run._run_growth 统一调用 recovery.recover_from_relogin 恢复并重试一次；
  - dry_run=True 时只输出计划/只读状态，不点击任何按钮；
  - 魂环分解只选 1 个低价值未佩戴魂环，取消其余勾选并校验只剩目标后才点确认分解；
    隔离失败则 skipped_isolate_failed 安全中止（不分解）。
"""
import json
import re
import time
from datetime import datetime
from pathlib import Path

from . import framework
from . import growth
from . import recovery
from .combat_plan import TIME_WINDOWS, time_window_state

# 复用 growth 的运行时只读/截图辅助（不复制业务逻辑）
_panels = growth._panels
_wait_panel = growth._wait_panel
_vis = growth._vis
_core = growth._core
_write_json = growth._write_json
_shot = growth._shot
_close_all = growth._close_all
_texts = growth._texts
_panel_buttons = growth._panel_buttons

RING_MAX_STAR = 2
RING_MAX_YEAR = 1000
COMPOSE_BLOCKED_WORDS = ("钻石", "付费", "充值", "购买", "点券", "RMB", "人民币", "元宝", "代金券")


def check_time_window(name, now=None):
    """统一时间窗口判断；未配置窗口的任务默认全天开放。"""
    now = now or datetime.now()
    if name not in TIME_WINDOWS:
        return {"task": name, "in_window": True, "now": now.strftime("%H:%M"),
                "start": "00:00", "end": "24:00", "pause_note": "",
                "reason": f"{name} 未配置时间限制（默认全天）"}
    return time_window_state(name, now)


# ────────────────────────── 纯逻辑：门禁/校验（离线自检覆盖） ──────────────────────────

def evaluate_arena_gate(state, min_times=3):
    """斗魂场 3 倍匹配门禁：读数/匹配中/CD/剩余次数；不足 3 次或 0 次记 skipped。"""
    st = state or {}
    if st.get("err") or st.get("leftTimes") is None:
        return {"ok": False, "free": False, "status": "state_error",
                "leftTimes": None, "baseTimes": None, "min_times": min_times,
                "buy_blocked": True, "reason": "斗魂场次数不可读（DanControl/DanModel 缺失）"}
    try:
        left = int(st.get("leftTimes"))
        base = int(st.get("baseTimes") or 0)
        mn = max(1, int(min_times or 3))
    except Exception:
        return {"ok": False, "free": False, "status": "state_error",
                "leftTimes": None, "baseTimes": None, "min_times": min_times,
                "buy_blocked": True, "reason": "斗魂场次数格式异常"}
    detail = st.get("detail") or {}
    base_info = {"ok": True, "leftTimes": left, "baseTimes": base, "min_times": mn,
                 "isMatching": bool(st.get("isMatching")),
                 "inCD": bool(detail.get("inCD")),
                 "currScore": detail.get("currScore"), "winNum": detail.get("winNum"),
                 "buyTime": detail.get("buyTime"), "buy_blocked": True}
    if base_info["isMatching"]:
        return dict(base_info, free=False, status="skipped_matching",
                    reason="斗魂场正在匹配中（isMatching=true），不重复点击")
    if base_info["inCD"]:
        return dict(base_info, free=False, status="skipped_cd",
                    reason="斗魂场技能/匹配 CD 中（inCD=true），不点击")
    if left <= 0:
        return dict(base_info, free=False, status="skipped_no_times",
                    reason=f"斗魂场剩余次数 0/{base or '?'}，不购买次数、不点钻石")
    if left < mn:
        return dict(base_info, free=False, status="skipped_insufficient_times",
                    reason=f"斗魂场剩余次数 {left}/{base or '?'} 不足一次 {mn} 倍匹配，不购买次数")
    rounds = left // mn
    return dict(base_info, free=True, status="ok", rounds_possible=rounds,
                reason=f"斗魂场剩余次数 {left}/{base or '?'}，可执行 {rounds} 轮 3 倍匹配（每轮消耗 {mn} 次；剩余<{mn} 即停）")


def verify_arena_round(before, after, resource_delta=None, min_times=3, expected_times=3):
    """校验一轮斗魂场：次数 -expected（3倍匹配=3；新版「匹配对手」=1）、useTime 对应增加、未购买、资源无减少。"""
    problems, safety = [], []
    exp = int(expected_times or 3)
    b = before or {}
    a = after or {}
    bd = b.get("detail") or {}
    ad = a.get("detail") or {}
    try:
        lb, la = int(b.get("leftTimes")), int(a.get("leftTimes"))
    except Exception:
        lb = la = None
        problems.append("leftTimes 不可读")
    if lb is not None and la is not None and la != lb - exp:
        problems.append(f"剩余次数未按 {exp} 倍扣减: {lb}->{la}")
    try:
        bu, au = int(bd.get("useTime") or 0), int(ad.get("useTime") or 0)
        if au - bu != exp:
            problems.append(f"useTime 未增加 {exp}: {bu}->{au}")
    except Exception:
        problems.append("useTime 不可读")
    try:
        bb, ab = int(bd.get("buyTime") or 0), int(ad.get("buyTime") or 0)
        if ab != bb:
            safety.append(f"购买次数变化（禁止购买次数）: {bb}->{ab}")
    except Exception:
        safety.append("buyTime 不可读")
    try:
        bs, as_ = int(bd.get("currScore") or 0), int(ad.get("currScore") or 0)
        score_delta = as_ - bs
        if exp >= 3 and score_delta <= 0:
            problems.append(f"积分未增加: {bs}->{as_}")
    except Exception:
        score_delta = None
        if exp >= 3:
            problems.append("currScore 不可读")
    try:
        bw, aw = int(bd.get("winNum") or 0), int(ad.get("winNum") or 0)
        win_delta = aw - bw
        if exp >= 3 and win_delta < 3:
            problems.append(f"胜场未按 3 倍增加: {bw}->{aw}（Δ{win_delta}）")
    except Exception:
        win_delta = None
        if exp >= 3:
            problems.append("winNum 不可读")
    if resource_delta:
        for k in ("diamond", "gold", "coin"):
            v = resource_delta.get(k)
            if isinstance(v, (int, float)) and v < 0:
                safety.append(f"斗魂场期间资源 {k} 减少 {v}（疑似付费/购买）")
    status = "safety_violation" if safety else ("executed" if not problems else "verify_failed")
    label = "3 倍匹配" if exp >= 3 else "匹配对手"
    return {"ok": status == "executed", "status": status,
            "left_before": lb, "left_after": la, "expected_times": exp,
            "score_delta": score_delta, "win_delta": win_delta,
            "problems": problems + safety,
            "reason": ("; ".join(problems + safety) if (problems or safety)
                       else f"{label} 1 轮校验通过：次数 {lb}->{la}，积分变化 {score_delta}，胜场变化 {win_delta}，未购买次数、资源无减少")}


def parse_times_from_texts(texts):
    """从面板/行文本解析「剩余次数：2/2」→ {remaining,max,text}。"""
    xs = [str(x or "") for x in (texts or [])]
    for i, x in enumerate(xs):
        if "剩余次数" in re.sub(r"\s+", "", x):
            for y in xs[i:i + 5]:
                m = re.search(r"(\d+)\s*/\s*(\d+)", y)
                if m:
                    return {"remaining": int(m.group(1)), "max": int(m.group(2)), "text": y.strip()}
    joined = re.sub(r"\s+", "", "".join(xs))
    m = re.search(r"剩余次数[：:]*(\d+)/(\d+)", joined)
    if m:
        return {"remaining": int(m.group(1)), "max": int(m.group(2)), "text": m.group(0)}
    return None


def evaluate_trial_gate(remaining, max_times=None, multi=2, name="副本"):
    """杀戮之都/学院试炼等 2 倍次数门禁：0 次 skipped_no_times；>0 放行 expected=min(2, remaining)。"""
    if remaining is None:
        return {"ok": False, "free": False, "status": "state_error", "remaining": None,
                "expected": 0, "multi": max(2, int(multi or 2)), "buy_blocked": True,
                "reason": f"{name} 次数不可读"}
    try:
        rem = int(remaining)
        mx = int(max_times) if max_times is not None else None
        mu = max(1, int(multi or 2))
    except Exception:
        return {"ok": False, "free": False, "status": "state_error", "remaining": None,
                "expected": 0, "multi": multi, "buy_blocked": True,
                "reason": f"{name} 次数格式异常"}
    if rem <= 0:
        return {"ok": True, "free": False, "status": "skipped_no_times",
                "remaining": rem, "max": mx, "expected": 0, "multi": mu, "buy_blocked": True,
                "reason": f"{name} 剩余次数 0/{mx if mx is not None else '?'}；不购买次数"}
    expected = min(mu, rem)
    return {"ok": True, "free": True, "status": "ok",
            "remaining": rem, "max": mx, "expected": expected, "multi": mu, "buy_blocked": True,
            "reason": f"{name} 剩余次数 {rem}/{mx if mx is not None else '?'}，放行一次 {mu} 倍动作（预计消耗 {expected} 次）"}


def summarize_trial_copy_result(kind, before_times=None, after_times=None, end_texts=None,
                                resource_delta=None, end_seen=True, multi=2, bag_item_delta=None,
                                gate=None):
    """学院试炼/杀戮之都结算校验：结算面板/次数扣减/奖励文案/资源无减少。"""
    problems, safety = [], []
    if not end_seen:
        problems.append("未等到结算面板（X5_CopyEndPanel/EndPanel）")
    b = before_times if isinstance(before_times, dict) else None
    a = after_times if isinstance(after_times, dict) else None
    expected = None
    if gate and gate.get("expected") is not None:
        expected = int(gate.get("expected") or 0)
    elif b and b.get("remaining") is not None:
        expected = min(max(1, int(multi or 2)), int(b.get("remaining") or 0))
    consumed = None
    if b and a and b.get("remaining") is not None and a.get("remaining") is not None:
        consumed = int(b.get("remaining")) - int(a.get("remaining"))
        if expected is not None and consumed != expected:
            problems.append(f"{kind} 次数消耗异常: {b.get('remaining')}->{a.get('remaining')}，期望 -{expected}")
    elif expected and b:
        # 结算后次数不可读时不硬失败，但记录缺失
        pass
    if resource_delta:
        for k in ("diamond", "gold", "coin"):
            v = resource_delta.get(k)
            if isinstance(v, (int, float)) and v < 0:
                safety.append(f"{kind} 期间资源 {k} 减少 {v}（疑似付费/购买）")
    joined = "".join(str(x or "") for x in (end_texts or []))
    has_reward = any(w in joined for w in ("获得", "奖励", "物品", "魂币", "经验", "通关", "挑战"))
    if not end_texts:
        problems.append("结算面板未解析到文本")
    elif not has_reward:
        problems.append("结算文案未识别到奖励/通关信息")
    status = "safety_violation" if safety else ("executed" if not problems else "verify_failed")
    after_missing = bool(b and not a)
    return {"ok": status == "executed", "status": status,
            "kind": kind, "consumed": consumed, "expected": expected,
            "after_times_missing": after_missing,
            "resources_ok": not safety, "bag_item_delta": bag_item_delta,
            "problems": problems + safety,
            "reason": ("; ".join(problems + safety) if (problems or safety)
                       else (f"{kind} 2 倍动作完成：结算已确认，次数消耗 {consumed if consumed is not None else expected}"
                             f"{'（结算后次数未读回，按结算面板判定）' if after_missing else ''}，资源无减少/无购买"))}


def evaluate_seagod_gate(state, multi=2):
    """海神九考门禁：读 LeftTime/curDoubleTimes；0 次 skipped_no_times。"""
    st = state or {}
    if st.get("err") or st.get("left") is None:
        return {"ok": False, "free": False, "status": "state_error", "left": None,
                "max": st.get("max"), "curDoubleTimes": st.get("curDoubleTimes"),
                "expected": 0, "buy_blocked": True, "reason": "海神九考可获奖励次数不可读"}
    try:
        left = int(st.get("left"))
        mx = int(st.get("max")) if st.get("max") is not None else None
        dbl = int(st.get("curDoubleTimes")) if st.get("curDoubleTimes") is not None else int(multi or 2)
    except Exception:
        return {"ok": False, "free": False, "status": "state_error", "left": None,
                "max": None, "curDoubleTimes": None, "expected": 0, "buy_blocked": True,
                "reason": "海神九考次数格式异常"}
    base = {"ok": True, "left": left, "max": mx, "curDoubleTimes": dbl,
            "isOpenDouble": bool(st.get("isOpenDouble")),
            "buy_blocked": True, "revive_blocked": True}
    if dbl <= 0:
        return dict(base, free=False, status="skipped_no_double", expected=0,
                    reason="海神九考当前无 2 倍次数（curDoubleTimes<=0），不点击")
    if left <= 0:
        return dict(base, free=False, status="skipped_no_times", expected=0,
                    reason=f"海神九考可获奖励次数 0/{mx if mx is not None else '?'}；不购买次数")
    expected = min(dbl, left)
    return dict(base, free=True, status="ok", expected=expected,
                reason=f"海神九考可获奖励次数 {left}/{mx if mx is not None else '?'}，放行单人 2 倍进入（预计消耗 {expected} 次）")


def summarize_seagod_result(before_state, after_state, end_texts=None, resource_delta=None,
                            end_seen=True, expected=None, row_after=None):
    """海神九考结算校验：结算面板/次数扣减/奖励文案/资源无减少（不复活、不购买）。"""
    problems, safety = [], []
    b = before_state or {}
    a = after_state or {}
    if not end_seen:
        problems.append("未等到结算面板")
    try:
        bl = int(b.get("left"))
    except Exception:
        bl = None
        problems.append("进入前 LeftTime 不可读")
    try:
        al = int(a.get("left"))
    except Exception:
        al = None
        problems.append("结算后 LeftTime 不可读")
    exp = expected
    if exp is None and bl is not None:
        dbl = b.get("curDoubleTimes")
        exp = min(int(dbl) if dbl else 2, bl)
    consumed = (bl - al) if (bl is not None and al is not None) else None
    if exp is not None and consumed is not None and consumed != exp:
        problems.append(f"海神九考次数消耗异常: {bl}->{al}，期望 -{exp}")
    if row_after and row_after.get("remaining") is not None and al is not None:
        if int(row_after.get("remaining")) != al:
            problems.append(f"每日必做行次数与 LeftTime 不一致: row={row_after.get('remaining')} left={al}")
    if resource_delta:
        for k in ("diamond", "gold", "coin"):
            v = resource_delta.get(k)
            if isinstance(v, (int, float)) and v < 0:
                safety.append(f"海神九考期间资源 {k} 减少 {v}（疑似付费/购买/复活）")
    joined = "".join(str(x or "") for x in (end_texts or []))
    has_reward = any(w in joined for w in ("获得", "奖励", "物品", "魂币", "经验", "通关", "评价", "九考"))
    if not end_texts:
        problems.append("结算面板未解析到文本")
    elif not has_reward:
        problems.append("结算文案未识别到奖励/通关信息")
    status = "safety_violation" if safety else ("executed" if not problems else "verify_failed")
    return {"ok": status == "executed", "status": status,
            "left_before": bl, "left_after": al, "consumed": consumed, "expected": exp,
            "map_after": a.get("mapId"), "resources_ok": not safety,
            "problems": problems + safety,
            "reason": ("; ".join(problems + safety) if (problems or safety)
                       else f"海神九考单人 2 倍进入并完成结算：次数 {bl}->{al}（消耗 {consumed}），资源无减少/无购买/无复活")}


def pick_ring_resolve_target(rings, max_star=RING_MAX_STAR, max_year=RING_MAX_YEAR):
    """从魂环背包挑 1 个低价值、未佩戴魂环作为唯一保留勾选并分解的目标。

    低价值口径：未佩戴（adorned=False）、state=0、starLv<=max_star、yearLevel/ageLimit<=max_year；
    按 (starLv, yearLevel/ageLimit, lv, onlyId) 升序取最低。
    """
    cands = []
    for r in rings or []:
        try:
            if not isinstance(r, dict):
                continue
            if r.get("adorned"):
                continue
            if r.get("state") not in (None, 0):
                continue
            oid = r.get("onlyId")
            if oid is None or str(oid) == "":
                continue
            star = float(r.get("starLv") or 0)
            year = float(r.get("yearLevel") if r.get("yearLevel") is not None else (r.get("ageLimit") or 0))
            lv = float(r.get("lv") or 0)
        except Exception:
            continue
        if star > max_star or year > max_year:
            continue
        key = (star, year, lv, str(oid))
        cands.append((key, r))
    if not cands:
        return None
    cands.sort(key=lambda x: x[0])
    out = dict(cands[0][1])
    out["value_key"] = [cands[0][0][0], cands[0][0][1], cands[0][0][2]]
    return out


def verify_ring_decomposed(before_state, after_state, target_only_id, resource_delta=None):
    """校验魂环分解：仅目标魂环消失、背包数量 -1、其余魂环数量不变、资源无减少。"""
    problems, safety = [], []
    b = before_state or {}
    a = after_state or {}
    tgt = str(target_only_id)
    b_rings = b.get("rings") or []
    a_rings = a.get("rings") or []
    bl, al = b.get("bagLen"), a.get("bagLen")
    if bl is None or al is None:
        try:
            bl = len(b_rings) if bl is None else bl
            al = len(a_rings) if al is None else al
        except Exception:
            pass
    if bl is None or al is None:
        problems.append("魂环背包数量不可读")
    elif int(al) != int(bl) - 1:
        problems.append(f"魂环背包数量未减少 1: {bl}->{al}")
    target_before = next((r for r in b_rings if str(r.get("onlyId")) == tgt), None)
    if target_before is None:
        problems.append(f"目标魂环 onlyId={tgt} 不在分解前列表")
    if any(str(r.get("onlyId")) == tgt for r in a_rings):
        problems.append(f"目标魂环 onlyId={tgt} 分解后仍存在")
    def _counts(rs):
        c = {}
        for r in rs or []:
            k = r.get("itemModeId")
            if k is not None:
                c[str(k)] = c.get(str(k), 0) + 1
        return c
    bc, ac = _counts(b_rings), _counts(a_rings)
    tmode = str(target_before.get("itemModeId")) if target_before and target_before.get("itemModeId") is not None else None
    if tmode:
        if bc.get(tmode, 0) - ac.get(tmode, 0) != 1:
            problems.append(f"目标种类魂环数量变化异常 mode={tmode}: {bc.get(tmode, 0)}->{ac.get(tmode, 0)}")
    for k, v in bc.items():
        if tmode and k == tmode:
            continue
        if ac.get(k, 0) != v:
            problems.append(f"非目标魂环数量变化 mode={k}: {v}->{ac.get(k, 0)}")
    if resource_delta:
        for key in ("diamond", "gold", "coin"):
            delta = resource_delta.get(key)
            if isinstance(delta, (int, float)) and delta < 0:
                safety.append(f"魂环分解期间资源 {key} 减少 {delta}（疑似付费/购买）")
    status = "safety_violation" if safety else ("executed" if not problems else "verify_failed")
    return {"ok": status == "executed", "status": status,
            "target_only_id": tgt,
            "bag_before": bl, "bag_after": al,
            "problems": problems + safety,
            "reason": ("; ".join(problems + safety) if (problems or safety)
                       else f"魂环分解完成：仅分解低价值目标 onlyId={tgt}（背包 {bl}->{al}），其余魂环数量不变，资源无减少")}


def extract_compose_cost(probe):
    """从 JS_COMPOSE_PROBE 结果提取装备合成消耗（材料/装备、货币、付费文案、免费标记）。"""
    p = probe or {}
    cost_items, target_items, money, signals = [], [], {}, []
    free_flag = False
    texts = []
    for x in (p.get("texts") or []):
        if isinstance(x, dict):
            texts.append(str(x.get("t") or ""))
        else:
            texts.append(str(x or ""))

    def add_item(d, target=False):
        if not isinstance(d, dict):
            return
        iid = d.get("itemModeId", d.get("itemId", d.get("id")))
        num = d.get("num", d.get("count", d.get("need", d.get("value", d.get("itemNum")))))
        name = d.get("name") or d.get("chinaname") or ""
        try:
            num = int(num) if num is not None else 0
        except Exception:
            num = 0
        if iid is None and not name:
            return
        rec = {"itemId": iid, "itemModeId": iid, "num": num, "name": str(name)}
        (target_items if target else cost_items).append(rec)

    def walk_val(key, val, depth=0, target=False):
        nonlocal free_flag
        if depth > 3:
            return
        k = str(key or "").lower()
        if isinstance(val, dict):
            if any(x in val for x in ("itemModeId", "itemId", "num", "count", "need", "itemNum")):
                add_item(val, target=target)
            for kk, vv in val.items():
                kl = str(kk).lower()
                if any(w in kl for w in ("cost", "consume", "need", "material", "recipe", "item", "price",
                                          "money", "diamond", "gold", "coin", "yuan", "rmb", "free",
                                          "target", "result", "product")):
                    walk_val(kk, vv, depth + 1, target or (("target" in kl or "result" in kl or "product" in kl)
                                                           and not any(w in kl for w in ("cost", "consume", "need"))))
        elif isinstance(val, list):
            for x in val[:20]:
                if isinstance(x, dict):
                    if any(kk in x for kk in ("itemModeId", "itemId", "id")):
                        add_item(x, target=target)
                    else:
                        walk_val(key, x, depth + 1, target=target)
                elif isinstance(x, (list, tuple)) and len(x) == 2 and all(isinstance(z, (int, float)) for z in x):
                    add_item({"itemId": int(x[0]), "num": int(x[1])}, target=target)
        elif isinstance(val, (int, float)) and not isinstance(val, bool):
            if any(w in k for w in ("diamond", "gold", "coin", "money", "price", "yuan", "rmb", "costnum")):
                if val > 0:
                    money[str(key)] = val
        elif isinstance(val, str):
            if ("免费" in val or "不消耗" in val) and any(w in k for w in ("free", "text", "desc", "tip")):
                free_flag = True
            if any(w in val for w in COMPOSE_BLOCKED_WORDS) and any(
                    w in k for w in ("cost", "consume", "need", "price", "text", "desc", "tip")):
                signals.append(val[:100])
        elif isinstance(val, bool) and "free" in k and val:
            free_flag = True

    for node in p.get("cost_nodes") or []:
        if not isinstance(node, dict):
            continue
        key = str(node.get("key") or "")
        kl = key.lower()
        val = node.get("value")
        if "free" in kl and val in (True, 1, "true", "1"):
            free_flag = True
            continue
        is_target = any(w in kl for w in ("target", "result", "product")) and not any(
            w in kl for w in ("cost", "consume", "need", "material"))
        if is_target or any(w in kl for w in ("cost", "consume", "need", "material", "recipe", "item", "equip",
                                              "price", "money", "diamond", "gold", "coin", "yuan", "rmb")):
            walk_val(key, val, target=is_target)

    # 文本：免费标记 + 消耗语境中的付费禁词
    for t in texts:
        tn = re.sub(r"\s+", "", t)
        if "免费" in tn or "不消耗" in tn:
            free_flag = True
        if any(w in tn for w in ("消耗", "需要", "花费", "费用", "合成需要")):
            if any(w in tn for w in COMPOSE_BLOCKED_WORDS):
                signals.append(t[:100])

    def dedup(items):
        out, seen = [], set()
        for it in items:
            key = (str(it.get("itemId")), str(it.get("name")), int(it.get("num") or 0))
            if key in seen:
                continue
            seen.add(key)
            out.append(it)
        return out

    return {"cost_items": dedup(cost_items), "target_items": dedup(target_items),
            "money": money, "paid_signals": list(dict.fromkeys(signals)),
            "free": bool(free_flag), "texts": texts[:40]}


def evaluate_compose_cost(cost):
    """装备合成门禁：读不到消耗→skipped_no_cost；含钻石/付费/货币→blocked_paid；免费/仅装备材料→放行。

    免费口径：不消耗钻石/付费/货币（diamond/gold/coin/price/钱），允许消耗已读明的游戏内装备/材料。
    """
    c = cost or {}
    paid_signals = list(c.get("paid_signals") or [])
    blocked_items = [it for it in (c.get("cost_items") or [])
                     if any(w in str(it.get("name") or "") for w in COMPOSE_BLOCKED_WORDS)]
    money = {k: v for k, v in (c.get("money") or {}).items()
             if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0}
    if paid_signals or blocked_items or money:
        parts = paid_signals[:4] + [str(it.get("name")) for it in blocked_items[:4]]
        parts += [f"{k}={v}" for k, v in list(money.items())[:4]]
        return {"ok": True, "free": False, "status": "blocked_paid",
                "cost_items": c.get("cost_items") or [], "target_items": c.get("target_items") or [],
                "money": money,
                "reason": f"装备合成消耗含钻石/付费/货币（{','.join(parts)[:140]}），按安全边界不执行"}
    items = [it for it in (c.get("cost_items") or []) if int(it.get("num") or 0) > 0]
    targets = c.get("target_items") or []
    if items or c.get("free"):
        return {"ok": True, "free": True, "status": "free_compose",
                "cost_items": items, "target_items": targets, "money": money,
                "free_flag": bool(c.get("free")),
                "reason": ("装备合成消耗已读明：免费/仅游戏内装备材料（无钻石/付费/货币），允许执行 1 次"
                           if items else "装备合成读取为免费/零消耗，允许执行 1 次")}
    return {"ok": True, "free": False, "status": "skipped_no_cost",
            "cost_items": [], "target_items": targets, "money": {},
            "reason": "未读到装备合成消耗，无法确认免费/非付费，不执行"}


def verify_compose_result(before, after, cost_items=None, target_item_id=None,
                          resource_delta=None, texts=None):
    """校验装备合成：资源无减少、材料按消耗扣减、产物增加或成功提示。"""
    problems, safety = [], []
    bc = (before or {}).get("bagCounts") or {}
    ac = (after or {}).get("bagCounts") or {}
    for k in ("diamond", "gold", "coin"):
        v = (resource_delta or {}).get(k)
        if isinstance(v, (int, float)) and v < 0:
            safety.append(f"装备合成期间资源 {k} 减少 {v}（疑似付费/购买）")
    checked = 0
    for it in cost_items or []:
        iid = it.get("itemId") if it.get("itemId") is not None else it.get("itemModeId")
        try:
            num = int(it.get("num") or 0)
        except Exception:
            num = 0
        if iid is None or num <= 0:
            continue
        sid = str(iid)
        if sid not in bc:
            continue
        checked += 1
        b = int(bc.get(sid) or 0)
        a = int(ac.get(sid) or 0)
        if a > b - num:
            problems.append(f"合成材料 {sid} 数量未按消耗减少: {b}->{a}（期望 -{num}）")
    if cost_items and checked == 0:
        problems.append("消耗材料 itemId 未在背包数量中找到，无法校验材料扣减")
    if target_item_id is not None:
        b = int(bc.get(str(target_item_id)) or 0)
        a = int(ac.get(str(target_item_id)) or 0)
        if a <= b:
            problems.append(f"合成产物 {target_item_id} 未增加: {b}->{a}")
    else:
        increased = [k for k, v in ac.items() if int(v or 0) > int(bc.get(k) or 0)]
        ok_text = any(("合成成功" in str(t) or "获得" in str(t)) for t in (texts or []))
        if not increased and not ok_text:
            problems.append("未观察到合成产物数量增加或成功提示")
    status = "safety_violation" if safety else ("executed" if not problems else "verify_failed")
    return {"ok": status == "executed", "status": status,
            "materials_checked": checked,
            "problems": problems + safety,
            "reason": ("; ".join(problems + safety) if (problems or safety)
                       else "装备合成完成校验：材料按消耗扣减、产物增加/成功提示、资源无减少")}


# ────────────────────────── 运行时 JS（只读/导航） ──────────────────────────

JS_ARENA_STATE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  let C=null, M=null;
  for(const p of ['com.game.dan.DanControl','com.game.dan.control.DanControl']){
    try{ const cl=eval(p); if(cl&&cl.ins){ C=cl.ins; break; } }catch(e){}
  }
  for(const p of ['com.game.dan.DanModel','com.game.dan.model.DanModel','com.game.dan.control.DanModel']){
    try{ const cl=eval(p); if(cl&&cl.ins){ M=cl.ins; break; } }catch(e){}
  }
  if(!M && C){ M=C.model||C._model||C; }
  const detail=(M&&(M.detailInfo||M.detail||M._detailInfo))||{};
  const out={found:!!(C||M),
    leftTimes:num((C&&C.leftTimes!==undefined)?C.leftTimes:(M&&M.leftTimes)),
    baseTimes:num((C&&C.baseTimes!==undefined)?C.baseTimes:(M&&M.baseTimes)),
    isMatching:!!((C&&C.isMatching!==undefined)?C.isMatching:(M&&M.isMatching)),
    funType:num(C&&C.funType),
    detail:{currScore:num(detail.currScore),preScore:num(detail.preScore),winNum:num(detail.winNum),
      failNum:num(detail.failNum),drawNum:num(detail.drawNum),useTime:num(detail.useTime),
      buyTime:num(detail.buyTime),useItemTime:num(detail.useItemTime),inCD:!!detail.inCD}};
  try{ out.gold=num(com.game.model.UserObj.ins._playerInfo._gold); }catch(e){}
  const L=window.Laya; if(!L||!L.stage) return out;
  const st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const txt=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(!s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();return s;}catch(e){return '';}};
  const hasClick=n=>{try{return !!(n._events&&n._events.click);}catch(e){return false;}};
  const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  let panel=null; const seen=new Set();
  const find=(n,d)=>{if(!n||seen.has(n)||d>20||panel)return;seen.add(n);try{if(n._uiFileName==='X5_DanPanel'&&effVis(n)){panel=n;return;}}catch(e){}let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)find(c,d+1);};
  find(st,0);
  out.panelOpen=!!panel;
  const panels=[]; const sp=new Set();
  const pw=(n,d)=>{if(!n||sp.has(n)||d>20)return;sp.add(n);let uf='';try{uf=n._uiFileName||'';}catch(e){}if(uf&&effVis(n)&&panels.indexOf(uf)<0)panels.push(uf);let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)pw(c,d+1);};
  pw(st,0); out.panels=panels;
  const texts=[], buttons=[]; const s2=new Set();
  const walk=(n,d)=>{if(!n||s2.has(n)||d>26)return;s2.add(n);
    if(effVis(n)){ const t=txt(n), c=pt(n);
      if(t && t.length<=80 && c) texts.push({t:t,c:c});
      if(t && c){ let a=n; for(let i=0;i<4&&a;i++){ if(hasClick(a)){ const cc=pt(a); if(cc) buttons.push({t:t,c:cc,sk:a.skin||a._skin||''}); break; } a=a.parent; } }
    }
    let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const x of ch)walk(x,d+1);
  };
  walk(panel||st,0);
  out.texts=texts.slice(0,80); out.buttons=buttons.slice(0,30);
  out.match_btn=buttons.find(b=>b.t.replace(/\s+/g,'').indexOf('3倍匹配')>=0) || buttons.find(b=>b.t.replace(/\s+/g,'').indexOf('匹配对手')>=0) || buttons.find(b=>b.t.replace(/\s+/g,'')==='匹配') || null;
  out.match_label = out.match_btn ? out.match_btn.t.replace(/\s+/g,'') : null;
  out.match_expected = (out.match_label && out.match_label.indexOf('3倍')>=0) ? 3 : 1;
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_SEAGOD_STATE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  let SC=null, M=null;
  try{ SC=com.game.seaGod.SeaGodControl.ins; }catch(e){}
  try{ M=com.game.seaGod.SeaGodModel.ins; }catch(e){}
  if(!M && SC){ M=SC.model||SC._model||null; }
  const st=M||{};
  const out={found:!!(SC||M), left:null, max:null,
    curDoubleTimes:num(st.curDoubleTimes), isOpenDouble:!!st.isOpenDouble,
    startFloor:num(st.startFloor), maxFloor:num(st.maxFloor), mapPass:!!st.mapPass,
    mapId:null, panels:[], texts:[], buttons:[]};
  try{ if(SC&&typeof SC.LeftTime==='function') out.left=num(SC.LeftTime()); }catch(e){}
  try{ if(SC&&typeof SC.MaxTime==='function') out.max=num(SC.MaxTime()); }catch(e){}
  try{ out.mapId=num(com.game.model.UserObj.ins.playerInfo._mapId); }catch(e){}
  const L=window.Laya; if(!L||!L.stage) return out;
  const stage=L.stage, sx=273/(stage.width||576), sy=519/(stage.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==stage){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const txt=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(!s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();return s;}catch(e){return '';}};
  const hasClick=n=>{try{return !!(n._events&&n._events.click);}catch(e){return false;}};
  const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  const panels=[]; const sp=new Set();
  let panel=null;
  const pw=(n,d)=>{if(!n||sp.has(n)||d>20)return;sp.add(n);let uf='';try{uf=n._uiFileName||'';}catch(e){}if(uf&&effVis(n)&&panels.indexOf(uf)<0)panels.push(uf);if(uf==='X5_SeaGodPanel'&&effVis(n)&&!panel)panel=n;let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)pw(c,d+1);};
  pw(stage,0); out.panels=panels; out.panelOpen=!!panel;
  const texts=[], buttons=[]; const s2=new Set();
  const walk=(n,d)=>{if(!n||s2.has(n)||d>26)return;s2.add(n);
    if(effVis(n)){ const t=txt(n), c=pt(n);
      if(t && t.length<=90 && c) texts.push({t:t,c:c});
      if(t && c){ let a=n; for(let i=0;i<4&&a;i++){ if(hasClick(a)){ const cc=pt(a); if(cc) buttons.push({t:t,c:cc,sk:a.skin||a._skin||''}); break; } a=a.parent; } }
    }
    let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const x of ch)walk(x,d+1);
  };
  walk(stage,0);
  out.texts=texts.slice(0,100); out.buttons=buttons.slice(0,35);
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_RING_STATE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  // onlyId 是 64 位整型（>2^53），经 toNumber() 会丢精度导致不同魂环碰撞；必须保留字符串原文
  const normId=v=>{ if(v==null) return null;
    if(typeof v==='object'){
      try{ if(typeof v.toString==='function'){ const s=String(v.toString()).replace(/,/g,''); if(s && s!=='[object Object]') return s; } }catch(e){}
      try{ if(v.low!==undefined && v.high!==undefined){ return String(BigInt(v.high>>>0)*4294967296n + BigInt(v.low>>>0)); } }catch(e){}
      try{ if(typeof v.toNumber==='function') return String(Math.trunc(v.toNumber())); }catch(e){}
    }
    return String(v); };
  let M=null; try{ M=com.game.wuHun.model.WuHunModel.ins; }catch(e){}
  const out={found:!!M, rings:[], selected:[], bagLen:null, resolveDailyNum:null,
    curQuality:null, resolveAgeLimit:null, autoSoulLoopResolve:null,
    panels:[], texts:[], buttons:[], cells:[], checks:[]};
  if(M){
    const bag=M.hunhuanBagInfo||M._hunhuanBagInfo||{};
    const list=bag.list||bag._list||[];
    out.resolveDailyNum=num(bag.resolveDailyNum);
    out.bagLen=list.length;
    out.rings=list.map((e,i)=>{ const it=(e&&(e.item||e._item))||e||{}; const oid=(it.onlyId!==undefined)?it.onlyId:(e&&e.onlyId);
      return {idx:i, onlyId:normId(oid), itemModeId:num(it.itemModeId||it.modelId||it._itemModeId),
        yearLevel:num(it.yearLevel), ageLimit:num(it.ageLimit), starLv:num(it.starLv),
        extraStarLv:num(it.extraStarLv), lv:num(it.lv), adorned:!!it.adorned, state:num(it.state), num:num(it.num||1)};})
      .filter(x=>x.onlyId!==null);
    const sel=M.selectedArr||M._selectedArr||[];
    out.selected=sel.map(x=>normId((x&&x.onlyId!==undefined)?x.onlyId:x)).filter(x=>x!==null);
    out.curQuality=num(M.curQuality); out.resolveAgeLimit=num(M.resolveAgeLimit);
    out.autoSoulLoopResolve=!!M.autoSoulLoopResolve;
  }
  const L=window.Laya; if(!L||!L.stage) return out;
  const st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const txt=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(!s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();return s;}catch(e){return '';}};
  const hasClick=n=>{try{return !!(n._events&&n._events.click);}catch(e){return false;}};
  const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  const panels=[]; const sp=new Set();
  const walkP=(n,d)=>{if(!n||sp.has(n)||d>20)return;sp.add(n);let uf='';try{uf=n._uiFileName||'';}catch(e){}if(uf&&effVis(n)&&panels.indexOf(uf)<0)panels.push(uf);let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)walkP(c,d+1);};
  walkP(st,0); out.panels=panels;
  const onlyIdOf=(n)=>{ let a=n; for(let k=0;k<4&&a;k++){
      for(const f of ['onlyId','_onlyId']){ try{ if(a[f]!==undefined&&a[f]!==null){ return normId(a[f]); } }catch(e){} }
      for(const f of ['data','_data','item','_item','vo','itemData']){ try{ const o=a[f]; if(o&&typeof o==='object'){ const v=(o.onlyId!==undefined)?o.onlyId:o._onlyId; if(v!==undefined&&v!==null) return normId(v); } }catch(e){} }
      a=a.parent; } return null; };
  const selOf=(n,depth=0)=>{ if(!n||depth>8) return null; try{ if(typeof n.selected==='boolean') return n.selected; if(typeof n._selected==='boolean') return n._selected; }catch(e){} let ch=null; try{ch=n._childs||null;}catch(e){} if(ch){ for(const c of ch){ const r=selOf(c,depth+1); if(r!==null) return r; } } return null; };
  const texts=[], buttons=[], cells=[], checks=[]; const seen=new Set();
  const walk=(n,d,panelName)=>{ if(!n||seen.has(n)||d>28)return; seen.add(n); let uf=''; try{uf=n._uiFileName||'';}catch(e){}; const pn=uf||panelName;
    if(effVis(n)){
      let name=''; try{name=n.name||'';}catch(e){}; let sk=''; try{sk=n.skin||n._skin||'';}catch(e){}
      const t=txt(n), c=pt(n);
      if(t && t.length<=100 && c) texts.push({t:t,c:c,p:pn});
      if(/check|checkbox/i.test(name) || /check/i.test(sk)){ if(c) checks.push({c:c,name:name,sk:sk,selected:selOf(n),onlyId:onlyIdOf(n),p:pn}); }
      if(/^item\d+$/.test(name) && c){
        const sub=[]; const sc=new Set();
        const collect=(m,dd)=>{ if(!m||sc.has(m)||dd>6)return; sc.add(m); const tt=txt(m); if(tt) sub.push(tt); let ch2=null; try{ch2=m._childs||null;}catch(e){} if(ch2)for(const x of ch2)collect(x,dd+1); };
        collect(n,0);
        cells.push({c:c,name:name,sk:sk,lines:sub.slice(0,6),selected:selOf(n),onlyId:onlyIdOf(n),p:pn});
      }
      if(t && c){ let a=n; for(let i=0;i<4&&a;i++){ if(hasClick(a)){ const cc=pt(a); if(cc){ buttons.push({t:t,c:cc,sk:a.skin||a._skin||'',panel:pn}); break; } a=a.parent; } } }
    }
    let ch=null; try{ch=n._childs||null;}catch(e){}; if(ch)for(const x of ch)walk(x,d+1,pn);
  };
  walk(st,0,'');
  const filt=x=>!x.p||/WuHun|HunHuan|Resolve/i.test(x.p);
  out.texts=texts.filter(filt).slice(0,120);
  out.buttons=buttons.slice(0,40);
  out.cells=cells.filter(filt).slice(0,40);
  out.checks=checks.filter(filt).slice(0,40);
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_COPY_INFO = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const out={copy_end:null, mapId:null, preMapId:null};
  try{ out.mapId=num(com.game.model.UserObj.ins.playerInfo._mapId); }catch(e){}
  try{
    const CM=com.game.copy.model.CopyModel.ins;
    out.preMapId=num(CM.preMapId);
    const ei=CM.copyEndInfo||CM._copyEndInfo;
    if(ei&&typeof ei==='object'){
      const d={};
      for(const k of Object.keys(ei)){
        try{ const v=ei[k]; if(typeof v==='number'||typeof v==='boolean'||typeof v==='string') d[k]=v;
          else if(v&&typeof v.toNumber==='function') d[k]=v.toNumber();
          else if(v&&typeof v==='object'){ const o={}; for(const kk of Object.keys(v)){ const x=v[kk]; if(typeof x==='number'||typeof x==='string') o[kk]=x; } d[k]=o; }
        }catch(e){}
      }
      out.copy_end=d;
    }
  }catch(e){}
  return out;
} catch(e){ return {err:String(e)}; } }"""


# ────────────────────────── 运行时辅助 ──────────────────────────

def _ret(result, out_dir):
    _write_json(out_dir, "result.json", result)
    return result


async def _relogin_present(page):
    try:
        info = await recovery.detect_relogin_cuebox(page)
        if isinstance(info, dict) and (info.get("matched") or info.get("present")):
            return info
    except Exception:
        pass
    return None


async def _ensure_daytask_daily_tab(page, ts, log=print):
    ps = await _panels(page)
    if "X5_DayTaskPanel" not in ps:
        nav = await framework.open_daytask_panel(page, ts, log=log)
        if not nav.get("ok"):
            return {"ok": False, "reason": nav.get("reason") or "打开 X5_DayTaskPanel 失败"}
    clicked = False
    try:
        shot = await framework.screen.capture(page)
        m = ts.find(shot, "每日必做", 0.80)
        if m:
            cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2
            if 60 <= cx <= 110 and 448 <= cy <= 488:
                await page.mouse.click(cx, cy)
                await page.wait_for_timeout(700)
                clicked = True
    except Exception:
        pass
    if not clicked:
        # 页签模板未命中时按固定坐标点击「每日必做」，避免停在限时活动/资源找回页
        try:
            await page.mouse.click(85, 467)
            await page.wait_for_timeout(900)
        except Exception:
            pass
    return {"ok": True}


async def _locate_daytask_row(page, ts, title, log=print, labels=("前往",), max_scroll=14):
    nav = await _ensure_daytask_daily_tab(page, ts, log)
    if not nav.get("ok"):
        return {"ok": False, "reason": nav.get("reason")}
    last = {"ok": False, "reason": f"未定位「{title}」行"}
    try:
        await page.mouse.move(137, 260)
        for _ in range(2):
            await page.mouse.wheel(0, -900)
            await page.wait_for_timeout(180)
    except Exception:
        pass
    for _attempt in range(max_scroll):
        tree = await framework.read_tree(page, "X5_DayTaskPanel")
        if tree:
            r = framework.locate_row_action(tree, title, labels=labels)
            if r.get("ok"):
                r["tree"] = tree
                return r
            last = r
        try:
            await page.mouse.wheel(0, 110)
            await page.wait_for_timeout(240)
        except Exception:
            await page.wait_for_timeout(300)
    return last


def _times_from_tree(tree, title_node):
    if not tree or not title_node:
        return None
    y0 = title_node.get("y") or 0
    cands = []
    for n in tree.get("nodes", []):
        if not n.get("vis"):
            continue
        t = str(n.get("text") or "").strip()
        m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", t)
        if not m:
            continue
        y, x = n.get("y"), n.get("x")
        if y is None or x is None:
            continue
        if abs(y - y0) <= 32 and x <= 185:
            cands.append((abs(y - y0), int(m.group(1)), int(m.group(2)), t, x, y))
    if not cands:
        return None
    cands.sort(key=lambda z: z[0])
    _, rem, mx, t, x, y = cands[0]
    return {"remaining": rem, "max": mx, "text": t, "xy": [x, y]}


async def _read_row_times_after(page, ts, title, log=print):
    try:
        await _close_all(page, log)
        ps = await _panels(page)
        if any(any(k in p for k in ("X5_CopyInfoPanel", "X5_CopyWaveTipView", "X5_CopyBeginView",
                                    "X5_CopyKillCitySkillIcon", "X5_EnterMission", "X5_CopyInfo"))
               for p in ps):
            await _safe_exit_copy(page, log)
            await _close_all(page, log)
        nav = await _ensure_daytask_daily_tab(page, ts, log)
        if not nav.get("ok"):
            return None
        r = await _locate_daytask_row(page, ts, title, log)
        if not r.get("ok"):
            return None
        return _times_from_tree(r.get("tree"), r.get("title_node"))
    except Exception as e:
        log(f"[copy] 读取结算后行次数异常: {type(e).__name__}: {e}")
        return None


async def _safe_exit_copy(page, log=print):
    """副本结算超时/残留时用已验证的 CopyControl.ins.exitCopy() UI 导航退出。"""
    try:
        r = await page.evaluate("""() => { try {
            const C=com.game.copy.control.CopyControl.ins;
            if(C && typeof C.exitCopy==='function'){ C.exitCopy(); return true; }
            return false;
        } catch(e){ return false; } }""")
        if r:
            log("[copy] 调用 CopyControl.ins.exitCopy() 安全退出副本")
        await page.wait_for_timeout(1400)
        return bool(r)
    except Exception:
        return False


async def _wait_copy_settlement(page, ts, out_dir, log=print, max_wait_s=120, kind="copy"):
    """等待结算面板：轮询顶号/复活购买安全面板/EndPanel，上限 max_wait_s。"""
    t0 = time.time()
    last_sig = ""
    while time.time() - t0 <= max_wait_s:
        cue = await _relogin_present(page)
        if cue:
            return {"status": "relogin_detected", "relogin": cue}
        ps = await _panels(page)
        if any(("Relive" in p or "Revive" in p or "BuyTime" in p or "复活" in p) for p in ps):
            vis = await _vis(page)
            btxt = " ".join(str(b.get("txt") or "") for b in _panel_buttons(vis))
            if any(k in btxt for k in ("复活", "购买", "钻石", "付费")) or any("Relive" in p for p in ps):
                await _shot(page, out_dir, f"safety_{kind}.png")
                return {"status": "safety_violation",
                        "reason": f"检测到复活/购买类面板 {ps}，按钮={btxt[:160]}，立即中止不点击",
                        "panels": ps}
        end_panel = next((p for p in ps if p == "X5_CopyEndPanel"
                          or (("EndPanel" in p or "EndView" in p or "CopyEnd" in p
                               or ("SeaGod" in p and "End" in p)) and "Main" not in p)), None)
        if end_panel:
            await page.wait_for_timeout(1000)
            cue2 = await _relogin_present(page)
            if cue2:
                return {"status": "relogin_detected", "relogin": cue2}
            vis = await _vis(page)
            await _shot(page, out_dir, f"end_{kind}.png")
            info = await page.evaluate(JS_COPY_INFO)
            return {"status": "end", "panel": end_panel, "panels": ps,
                    "texts": _texts(vis), "buttons": _panel_buttons(vis),
                    "copy_info": info, "elapsed_s": round(time.time() - t0, 1)}
        sig = json.dumps(ps, ensure_ascii=False)
        if sig != last_sig:
            log(f"[{kind}:{round(time.time() - t0, 1)}s] panels={ps}")
            last_sig = sig
        await page.wait_for_timeout(1500)
    return {"status": "timeout", "elapsed_s": round(time.time() - t0, 1),
            "panels": await _panels(page)}


async def _confirm_end_panel(page, ts, out_dir, log=print, max_attempts=3):
    """点击结算面板确认（只点确认/确定，不点复活/购买/钻石/取消），直到面板消失或达上限。"""
    clicked = []
    for attempt in range(max_attempts):
        info = await page.evaluate(growth.JS_COPY_END_CONFIRM)
        _write_json(out_dir, f"end_confirm_{attempt + 1}.json", info)
        xy = None
        if (info or {}).get("panel"):
            xy = (info or {}).get("xy") or (info or {}).get("fallback")
        if not xy:
            vis = await _vis(page)
            btn = next((b for b in _panel_buttons(vis)
                        if any(k in re.sub(r"\s+", "", str(b.get("txt") or "")) for k in ("确认", "确定", "离开"))
                        and not any(w in str(b.get("txt") or "") for w in ("复活", "购买", "钻石", "取消", "付费"))), None)
            if btn and btn.get("c"):
                xy = btn["c"]
        if not xy:
            break
        log(f"[copy] 结算确认 @{xy} attempt={attempt + 1}")
        await page.mouse.click(xy[0], xy[1])
        clicked.append(list(xy))
        await page.wait_for_timeout(1500)
        ps = await _panels(page)
        if "X5_CopyEndPanel" not in ps and not any(
                (p.endswith("EndPanel") or p.endswith("EndView")) and "Main" not in p for p in ps):
            break
    await page.wait_for_timeout(600)
    return {"clicked": clicked, "panels": await _panels(page)}


# ────────────────────────── 1) 斗魂场（3 倍匹配循环到次数<3） ──────────────────────────

async def arena_once(page, ts, out_dir, log=print, dry_run=False, max_rounds=4,
                     max_wait_s=180, min_times=3, now=None):
    step = "arena"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run)}
    win = check_time_window("斗魂场", now)
    result["time_window"] = win
    if not win["in_window"]:
        result.update(ok=True, status="skipped_out_of_window", reason=win["reason"])
        return _ret(result, out_dir)
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry_run 计划：{win['reason']}；打开斗魂场→读 leftTimes/currScore/winNum→"
                              f"循环点 3 倍匹配直到剩余次数<{min_times}（单次上限 {max_rounds} 轮，"
                              f"每轮等待≤{max_wait_s}s；校验次数-3/积分增加/胜场+3/资源Δ0；不购买次数、不点钻石/复活）"))
        return _ret(result, out_dir)
    try:
        before_core = await _core(page)
        _write_json(out_dir, "before_core.json", before_core)
        ps = await _panels(page)
        if "X5_DanPanel" not in ps:
            opened = False
            attempts = []
            matches, all_icons = await growth._find_main_icon(
                page, ["斗魂场", "arena", "douluo", "dòu"], log=log)
            for m in matches[:4]:
                xy = m.get("c")
                if not xy:
                    continue
                attempts.append({"entry": "tree", "nm": m.get("nm"), "sk": m.get("sk"),
                                 "t": m.get("t"), "xy": xy})
                await page.mouse.click(xy[0], xy[1])
                await page.wait_for_timeout(1300)
                ps = await _panels(page)
                log(f"[arena] tree icon {m.get('nm') or m.get('sk') or m.get('t')} @{xy} panels={ps}")
                if "X5_DanPanel" in ps:
                    opened = True
                    break
                await _close_all(page, log)
            if not opened:
                # 模板回退
                try:
                    r = await framework._click_template(page, ts, "斗魂场", 0.80, 2, log)
                    attempts.append({"entry": "template", "result": r})
                    await page.wait_for_timeout(1000)
                    ps = await _panels(page)
                    if "X5_DanPanel" in ps:
                        opened = True
                except Exception as e:
                    attempts.append({"entry": "template", "err": str(e)})
            if not opened:
                attempts.append({"entry": "fallback", "xy": [16, 296]})
                await page.mouse.click(16, 296)
                await page.wait_for_timeout(1300)
                ps = await _panels(page)
                if "X5_DanPanel" in ps:
                    opened = True
            result["entry_attempts"] = attempts
            if not opened:
                await _close_all(page, log)
                result.update(ok=True, status="skipped_no_entry",
                              reason=f"未找到斗魂场入口/未打开 X5_DanPanel（运行时树候选 {len(matches)} 个，panels={ps}）",
                              icon_candidates=[{"nm": m.get("nm"), "t": m.get("t"), "xy": m.get("c")}
                                               for m in matches[:6]],
                              clickable_icons_sample=[{"nm": x.get("nm"), "t": x.get("t"), "c": x.get("c")}
                                                      for x in all_icons[:12]])
                return _ret(result, out_dir)
        cue = await _relogin_present(page)
        if cue:
            result.update(status="relogin_detected", reason="斗魂场打开前检测到顶号提示")
            return _ret(result, out_dir)
        st0 = await page.evaluate(JS_ARENA_STATE)
        _write_json(out_dir, "before_state.json", st0)
        await _shot(page, out_dir, "before.png")
        # 新版界面按钮为「匹配对手」(消耗 1 次)，旧版为「3倍匹配」(消耗 3 次)；按实际按钮决定门禁与校验
        exp_times = int(st0.get("match_expected") or 3)
        gate = evaluate_arena_gate(st0, min_times=exp_times)
        result["gate"] = gate
        result["match_expected_times"] = exp_times
        result["match_label"] = st0.get("match_label")
        result["before"] = {"leftTimes": st0.get("leftTimes"), "baseTimes": st0.get("baseTimes"),
                            "detail": st0.get("detail"), "resources": before_core.get("resources")}
        log(f"[arena] gate free={gate.get('free')} status={gate.get('status')} "
            f"left={gate.get('leftTimes')}/{gate.get('baseTimes')} reason={gate.get('reason')}")
        if gate.get("status") == "state_error":
            result.update(status="read_error", reason=gate.get("reason", ""))
            await _close_all(page, log)
            return _ret(result, out_dir)
        if not gate.get("free"):
            result.update(ok=True, status=gate["status"], reason=gate["reason"])
            await _close_all(page, log)
            return _ret(result, out_dir)

        rounds = []
        result["rounds"] = rounds
        rounds_done = 0
        while rounds_done < max_rounds:
            cue = await _relogin_present(page)
            if cue:
                result.update(status="relogin_detected", reason="斗魂场循环前检测到顶号提示")
                return _ret(result, out_dir)
            # 每轮开始前确保 X5_DanPanel 已打开（结算后可能回主界面/加载图）
            ps_r = await _panels(page)
            if "X5_DanPanel" not in ps_r:
                log(f"[arena] 第 {rounds_done + 1} 轮前重新打开 X5_DanPanel（当前 panels={ps_r}）")
                reopened = False
                for attempt in range(2):
                    try:
                        await framework._click_template(page, ts, "斗魂场", 0.80, 2, log)
                    except Exception:
                        pass
                    await page.wait_for_timeout(1300)
                    ps_r = await _panels(page)
                    if "X5_DanPanel" in ps_r:
                        reopened = True
                        break
                    await _close_all(page, log)
                    await page.wait_for_timeout(600)
                if not reopened:
                    if rounds_done > 0:
                        log(f"[arena] 已执行 {rounds_done} 轮，但未能重新打开 X5_DanPanel，停止循环（不记失败）")
                        break
                    await _close_all(page, log)
                    result.update(ok=True, status="skipped_no_entry",
                                  reason=f"未能打开斗魂场面板 X5_DanPanel（panels={ps_r}），跳过不视为失败")
                    return _ret(result, out_dir)
            st_before = await page.evaluate(JS_ARENA_STATE)
            exp_i = int(st_before.get("match_expected") or exp_times or 3)
            gate_i = evaluate_arena_gate(st_before, min_times=exp_i)
            if gate_i.get("status") == "state_error":
                result.update(status="read_error", reason=gate_i.get("reason", ""))
                await _close_all(page, log)
                return _ret(result, out_dir)
            if not gate_i.get("free"):
                log(f"[arena] 停止循环: {gate_i.get('status')} {gate_i.get('reason')}")
                break
            core_b0 = await _core(page)
            xy = (st_before.get("match_btn") or {}).get("c")
            btn_label = str(st_before.get("match_label") or ("3倍匹配" if exp_i >= 3 else "匹配对手"))
            if not xy and exp_i >= 3:
                xy = await growth._click_text_prefix(page, "3倍匹配", panel="X5_DanPanel", log=log)
            if not xy:
                xy = await growth._click_text_prefix(page, "匹配对手", panel="X5_DanPanel", log=log)
            if not xy:
                if rounds_done > 0:
                    log(f"[arena] 已执行 {rounds_done} 轮，未定位到下一轮匹配按钮，停止循环（不记失败）")
                    break
                result.update(status="no_button",
                              reason=f"未定位到「3倍匹配/匹配对手」按钮（leftTimes={gate_i.get('leftTimes')}）")
                await _close_all(page, log)
                return _ret(result, out_dir)
            log(f"[arena] round {rounds_done + 1}: click {btn_label} @{xy} expect_times={exp_i} left={gate_i.get('leftTimes')} "
                f"score={(gate_i.get('currScore'))} wins={(gate_i.get('winNum'))}")
            await page.mouse.click(xy[0], xy[1])
            t0 = time.time()
            ended = False
            relogin = None
            last_sig = ""
            while time.time() - t0 <= max_wait_s:
                await page.wait_for_timeout(1500)
                cue = await _relogin_present(page)
                if cue:
                    relogin = cue
                    break
                ps_now = await _panels(page)
                if any(("Relive" in p or "Revive" in p or "BuyTime" in p) for p in ps_now):
                    vis_now = await _vis(page)
                    btxt = " ".join(str(b.get("txt") or "") for b in _panel_buttons(vis_now))
                    if any(k in btxt for k in ("复活", "购买", "钻石", "付费")):
                        await _shot(page, out_dir, "safety_prompt.png")
                        result.update(status="safety_violation",
                                      reason=f"斗魂场出现复活/购买/钻石面板 {ps_now} 按钮={btxt[:160]}，中止不点击")
                        return _ret(result, out_dir)
                st_now = await page.evaluate(JS_ARENA_STATE)
                if st_now.get("err"):
                    continue
                det = st_now.get("detail") or {}
                bdet = st_before.get("detail") or {}
                left_ok = (st_now.get("leftTimes") is not None and st_before.get("leftTimes") is not None
                           and int(st_now.get("leftTimes")) <= int(st_before.get("leftTimes")) - exp_i)
                score_ok = (det.get("currScore") is not None and bdet.get("currScore") is not None
                            and int(det.get("currScore")) > int(bdet.get("currScore")))
                win_ok = (det.get("winNum") is not None and bdet.get("winNum") is not None
                          and int(det.get("winNum")) >= int(bdet.get("winNum")) + exp_i)
                if exp_i < 3:
                    score_ok = True  # 单次匹配可能平局/失利，只校验次数扣减与结算完成
                fight_panels = [p for p in ps_now if p in ("X5_DanFightPanel", "X5_DanZhen", "X5_EnterMission",
                                                           "X5_DanArenaSuccessPanel")]
                sig = json.dumps({"left": st_now.get("leftTimes"), "matching": st_now.get("isMatching"),
                                  "score": det.get("currScore"), "wins": det.get("winNum"),
                                  "panels": ps_now}, ensure_ascii=False)
                if sig != last_sig:
                    log(f"[arena:{round(time.time() - t0, 1)}s] {sig[:500]}")
                    last_sig = sig
                # 次数已按 3 倍扣减且积分增加、战斗面板结束即视为本轮结束（胜场字段可能延迟/未刷新，后续校验区分）
                if left_ok and not st_now.get("isMatching") and score_ok and not fight_panels:
                    ended = True
                    break
            if relogin:
                result.update(status="relogin_detected", reason="斗魂场等待结算期间检测到顶号提示")
                return _ret(result, out_dir)
            if not ended:
                await _shot(page, out_dir, f"timeout_round{rounds_done + 1}.png")
                result.update(status="timeout",
                              reason=f"第 {rounds_done + 1} 轮斗魂场匹配 {max_wait_s}s 内未完成结算或次数未刷新")
                await _close_all(page, log)
                return _ret(result, out_dir)
            core_a0 = await _core(page)
            st_after = await page.evaluate(JS_ARENA_STATE)
            res_delta = {k: (core_a0.get("resources") or {}).get(k, 0) - (core_b0.get("resources") or {}).get(k, 0)
                         for k in ("diamond", "gold", "coin", "level")}
            vr = verify_arena_round(st_before, st_after, resource_delta=res_delta, expected_times=exp_i)
            rounds.append({"round": rounds_done + 1, "click_xy": list(xy), "expected_times": exp_i,
                           "left_before": (st_before.get("leftTimes")),
                           "left_after": st_after.get("leftTimes"),
                           "score_before": (st_before.get("detail") or {}).get("currScore"),
                           "score_after": (st_after.get("detail") or {}).get("currScore"),
                           "wins_before": (st_before.get("detail") or {}).get("winNum"),
                           "wins_after": (st_after.get("detail") or {}).get("winNum"),
                           "resource_delta": res_delta, "verify": vr})
            log(f"[arena] round {rounds_done + 1} verify ok={vr.get('ok')} status={vr.get('status')} "
                f"left {vr.get('left_before')}->{vr.get('left_after')} scoreΔ={vr.get('score_delta')} "
                f"winΔ={vr.get('win_delta')} reason={vr.get('reason')}")
            rounds_done += 1
            if not vr.get("ok"):
                await _shot(page, out_dir, f"round{rounds_done}_failed.png")
                probs = vr.get("problems") or []
                only_win = (vr.get("status") == "verify_failed"
                            and any("胜场未按 3 倍增加" in str(x) for x in probs)
                            and not any(("未按 3 倍扣减" in str(x) or "积分未增加" in str(x)
                                         or "购买次数变化" in str(x)) for x in probs))
                if rounds_done == 1 and only_win:
                    result.update(ok=True, status="skipped_verify_partial",
                                  reason=("本轮次数已按 3 倍扣减且积分增加、无购买/资源减少，但胜场字段未按预期 +3："
                                          + vr.get("reason", "") + "；按安全边界记录跳过不视为失败"))
                    await _close_all(page, log)
                    return _ret(result, out_dir)
                result.update(status=vr.get("status") or "verify_failed", reason=vr.get("reason", ""))
                await _close_all(page, log)
                return _ret(result, out_dir)
        st_end = await page.evaluate(JS_ARENA_STATE)
        result["rounds_run"] = rounds_done
        result["after"] = {"leftTimes": st_end.get("leftTimes"), "baseTimes": st_end.get("baseTimes"),
                           "detail": st_end.get("detail")}
        is3x = int(exp_times or 3) >= 3
        mode_label = "3 倍匹配" if is3x else "匹配对手"
        if rounds_done <= 0:
            result.update(ok=True, status="already_done",
                          reason=f"斗魂场剩余次数不足一次{mode_label}，未执行")
        else:
            extra = "（达到单次上限）" if (st_end.get("leftTimes") or 0) >= int(exp_times or 3) else ""
            rule_desc = "每轮次数-3/积分增加/胜场+3" if is3x else "每轮次数-1/useTime+1"
            result.update(ok=True, status="executed",
                          reason=(f"斗魂场{mode_label}完成 {rounds_done} 轮{extra}，剩余次数 "
                                  f"{st_end.get('leftTimes')}/{st_end.get('baseTimes')}；{rule_desc} 已校验，"
                                  "未购买次数、未触碰钻石/付费/复活"))
        await _shot(page, out_dir, "after.png")
        await _close_all(page, log)
        return _ret(result, out_dir)
    except Exception as e:
        result.update(ok=False, status="failed", reason=f"异常: {type(e).__name__}: {e}")
        try:
            await _close_all(page, log)
        except Exception:
            pass
        return _ret(result, out_dir)


# ────────────────────────── 2/3) 杀戮之都 / 学院试炼（2 倍挑战/扫荡→等结算） ──────────────────────────

async def _copy_trial_once(page, ts, out_dir, log=print, *, kind, title, panel_name,
                           action_label, max_wait_s=240, now=None, dry_run=False,
                           exit_immediately=False):
    result = {"step": kind, "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run)}
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    win = check_time_window(title, now)
    result["time_window"] = win
    if not win["in_window"]:
        result.update(ok=True, status="skipped_out_of_window", reason=win["reason"])
        return _ret(result, out_dir)
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry_run 计划：{win['reason']}；每日必做「{title}」→ 前往 → {panel_name} → 读剩余次数 → "
                              f"点击「{action_label}」1 次 → 等结算面板（≤{max_wait_s}s）→ 只点确认 → 校验次数扣减/奖励/资源Δ0；"
                              "次数 0 或窗口外记 skipped，不购买次数、不复活"))
        return _ret(result, out_dir)
    try:
        r = await _locate_daytask_row(page, ts, title, log)
        if not r.get("ok"):
            await _shot(page, out_dir, "no_row.png")
            result.update(status="no_row", reason=f"未定位每日必做「{title}」行: {r.get('reason')}")
            return _ret(result, out_dir)
        times_before = _times_from_tree(r.get("tree"), r.get("title_node"))
        result["row_before"] = times_before
        xy = r["click_xy"]
        log(f"[{kind}] click 每日必做「{title}」前往 @{xy} row_times={times_before}")
        await page.mouse.click(xy[0], xy[1])
        okp, dt, ps = await _wait_panel(page, panel_name, 10.0, log)
        if not okp:
            await _shot(page, out_dir, "no_panel.png")
            result.update(status="no_panel", reason=f"点击「{title}」前往后未打开 {panel_name}（panels={ps}）")
            return _ret(result, out_dir)
        await page.wait_for_timeout(900)
        cue = await _relogin_present(page)
        if cue:
            result.update(status="relogin_detected", reason=f"{title}面板打开后检测到顶号提示")
            return _ret(result, out_dir)
        vis = await _vis(page)
        await _shot(page, out_dir, "panel.png")
        texts = _texts(vis)
        btns = _panel_buttons(vis)
        pt_ui = parse_times_from_texts(texts)
        result["panel_before"] = {"panels": ps, "texts": texts[:80], "buttons": btns[:25], "times": pt_ui}
        _write_json(out_dir, "panel_before.json", result["panel_before"])
        times_now = pt_ui or times_before
        remaining = (times_now or {}).get("remaining") if times_now else None
        gate = evaluate_trial_gate(remaining, (times_now or {}).get("max") if times_now else None,
                                   multi=2, name=title)
        result["gate"] = gate
        log(f"[{kind}] gate status={gate.get('status')} free={gate.get('free')} remaining={gate.get('remaining')} "
            f"expected={gate.get('expected')} reason={gate.get('reason')}")
        if gate.get("status") == "state_error":
            result.update(status="read_error", reason=gate.get("reason", ""))
            await _close_all(page, log)
            return _ret(result, out_dir)
        if not gate.get("free"):
            result.update(ok=True, status=gate["status"], reason=gate["reason"])
            await _close_all(page, log)
            return _ret(result, out_dir)
        bxy = await growth._click_text_prefix(page, action_label, panel=panel_name, log=log)
        if not bxy:
            cand = next((b for b in btns if action_label.replace(" ", "") in re.sub(r"\s+", "", str(b.get("txt") or ""))), None)
            if cand and cand.get("c"):
                bxy = cand["c"]
        if not bxy:
            result.update(status="no_button", reason=f"{panel_name} 未找到「{action_label}」按钮")
            await _shot(page, out_dir, "no_button.png")
            await _close_all(page, log)
            return _ret(result, out_dir)
        before_core = await _core(page)
        _write_json(out_dir, "before_core.json", before_core)
        result["clicked"] = list(bxy)
        log(f"[{kind}] click {action_label} @{bxy} expected_consume={gate.get('expected')}")
        await page.mouse.click(bxy[0], bxy[1])
        if exit_immediately:
            await page.wait_for_timeout(1200)
            exited = await _safe_exit_copy(page, log)
            result["config"] = {"exit_immediately": True}
            result["exit_copy"] = exited
            await _shot(page, out_dir, "exit_immediately.png")
            await _close_all(page, log)
            result.update(ok=True, status="exited_early",
                          reason=(f"已按更多设置→战斗设置「立即退出副本」点击 {action_label} 后调用安全退出"
                                  f"（exitCopy={exited}），未等待结算/未校验奖励，未实机验证"))
            return _ret(result, out_dir)
        wait_res = await _wait_copy_settlement(page, ts, out_dir, log, max_wait_s=max_wait_s, kind=kind)
        result["settlement"] = {k: v for k, v in wait_res.items()
                                if k in ("status", "panel", "elapsed_s", "reason")}
        if wait_res.get("status") == "relogin_detected":
            result.update(status="relogin_detected", reason=f"{title}等待结算期间检测到顶号提示")
            return _ret(result, out_dir)
        if wait_res.get("status") == "safety_violation":
            result.update(status="safety_violation", reason=wait_res.get("reason", ""))
            return _ret(result, out_dir)
        if wait_res.get("status") != "end":
            await _shot(page, out_dir, f"timeout_{kind}.png")
            _write_json(out_dir, "timeout_panels.json", {"panels": wait_res.get("panels")})
            exited = await _safe_exit_copy(page, log)
            result["timeout_exit_copy"] = exited
            result.update(status="timeout",
                          reason=f"{title}「{action_label}」等待结算 {max_wait_s}s 超时；已安全退出（exitCopy={exited}），未点购买/复活")
            await _close_all(page, log)
            return _ret(result, out_dir)
        end_texts = wait_res.get("texts") or []
        result["end_seen"] = True
        result["end_panel"] = wait_res.get("panel")
        result["end_texts"] = end_texts[:100]
        result["copy_end"] = (wait_res.get("copy_info") or {}).get("copy_end")
        conf = await _confirm_end_panel(page, ts, out_dir, log)
        result["confirm"] = {"clicked": conf.get("clicked"), "panels_after": conf.get("panels")}
        await page.wait_for_timeout(800)
        after_core = await _core(page)
        _write_json(out_dir, "after_core.json", after_core)
        res_delta = {k: (after_core.get("resources") or {}).get(k, 0) - (before_core.get("resources") or {}).get(k, 0)
                     for k in ("diamond", "gold", "coin", "level")}
        bag_delta = ((after_core.get("bag") or {}).get("itemSum") or 0) - ((before_core.get("bag") or {}).get("itemSum") or 0)
        result["resource_delta"] = res_delta
        result["bag_item_delta"] = bag_delta
        row_after = await _read_row_times_after(page, ts, title, log)
        result["row_after"] = row_after
        sm = summarize_trial_copy_result(title, before_times=times_now, after_times=row_after,
                                         end_texts=end_texts, resource_delta=res_delta, end_seen=True,
                                         multi=2, bag_item_delta=bag_delta, gate=gate)
        result["summary"] = sm
        if sm.get("ok"):
            result.update(ok=True, status="executed", reason=sm["reason"])
        else:
            result.update(ok=False, status=sm.get("status") or "verify_failed", reason=sm.get("reason", ""))
        await _shot(page, out_dir, "after.png")
        await _close_all(page, log)
        return _ret(result, out_dir)
    except Exception as e:
        result.update(ok=False, status="failed", reason=f"异常: {type(e).__name__}: {e}")
        try:
            await _close_all(page, log)
        except Exception:
            pass
        return _ret(result, out_dir)


async def killcity_once(page, ts, out_dir, log=print, dry_run=False, max_wait_s=420, now=None,
                        exit_immediately=None):
    """杀戮之都（20:00-21:00）：每日必做前往→X5_CopyKillCityPanel→2倍挑战→等结算面板→确认→校验次数/资源。"""
    if exit_immediately is None:
        try:
            from . import more_settings as _ms
            exit_immediately = bool(_ms.load_settings().get("kill_exit_immediately", False))
        except Exception:
            exit_immediately = False
    return await _copy_trial_once(
        page, ts, out_dir, log, kind="killcity", title="杀戮之都",
        panel_name="X5_CopyKillCityPanel", action_label="2倍挑战",
        max_wait_s=max_wait_s, now=now, dry_run=dry_run,
        exit_immediately=bool(exit_immediately))


async def college_trial_once(page, ts, out_dir, log=print, dry_run=False, max_wait_s=120, now=None):
    """学院试炼（18:30-24:00）：每日必做前往→X5_CopySelectPanel3→2倍扫荡→立即结算→确认→校验次数/资源。"""
    return await _copy_trial_once(
        page, ts, out_dir, log, kind="college_trial", title="学院试炼",
        panel_name="X5_CopySelectPanel3", action_label="2倍扫荡",
        max_wait_s=max_wait_s, now=now, dry_run=dry_run)


# ────────────────────────── 4) 海神九考（单人 2 倍进入并等结算） ──────────────────────────

async def seagod_trial_once(page, ts, out_dir, log=print, dry_run=False, max_wait_s=420, now=None):
    step = "seagod_trial"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run)}
    win = check_time_window("海神九考", now)
    result["time_window"] = win
    if not win["in_window"]:
        result.update(ok=True, status="skipped_out_of_window", reason=win["reason"])
        return _ret(result, out_dir)
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry_run 计划：{win['reason']}；每日必做「海神九考」→ X5_SeaGodPanel → 读 LeftTime/MaxTime → "
                              f"点击「单人2倍进入」→ 确认框（无付费词）→ 等结算面板（≤{max_wait_s}s）→ 只点确认 → "
                              "校验次数扣减/奖励/资源Δ0；次数 0 记 skipped，不购买次数、不复活"))
        return _ret(result, out_dir)
    try:
        before_core = await _core(page)
        row_times = None
        r = await _locate_daytask_row(page, ts, "海神九考", log)
        if r.get("ok"):
            row_times = _times_from_tree(r.get("tree"), r.get("title_node"))
            log(f"[seagod] click 每日必做「海神九考」前往 @{r['click_xy']} row_times={row_times}")
            await page.mouse.click(r["click_xy"][0], r["click_xy"][1])
            okp, dt, ps = await _wait_panel(page, "X5_SeaGodPanel", 8.0, log)
        else:
            okp, dt, ps = False, 0, await _panels(page)
        if not okp:
            log("[seagod] 每日必做行未打开 X5_SeaGodPanel，尝试运行时 openPanel() 导航（仅打开 UI，不消耗）")
            try:
                await page.evaluate("""() => { try {
                    const C=com.game.seaGod.SeaGodControl.ins;
                    if(C && typeof C.openPanel==='function'){ C.openPanel(); return true; }
                    return false;
                } catch(e){ return false; } }""")
            except Exception:
                pass
            okp, dt, ps = await _wait_panel(page, "X5_SeaGodPanel", 8.0, log)
        if not okp:
            await _shot(page, out_dir, "no_entry.png")
            result.update(status="no_entry", reason=f"未打开 X5_SeaGodPanel（panels={ps}）")
            return _ret(result, out_dir)
        await page.wait_for_timeout(900)
        cue = await _relogin_present(page)
        if cue:
            result.update(status="relogin_detected", reason="海神九考面板打开后检测到顶号提示")
            return _ret(result, out_dir)
        vis = await _vis(page)
        await _shot(page, out_dir, "panel.png")
        st0 = await page.evaluate(JS_SEAGOD_STATE)
        _write_json(out_dir, "before_state.json", st0)
        texts = _texts(vis)
        btns = _panel_buttons(vis)
        panel_times = parse_times_from_texts(texts)
        result["row_before"] = row_times
        result["before_state"] = st0
        result["before_resources"] = before_core.get("resources")
        result["panel_before"] = {"panels": ps, "texts": texts[:80], "buttons": btns[:25], "times": panel_times}
        _write_json(out_dir, "panel_before.json", result["panel_before"])
        gate = evaluate_seagod_gate(st0)
        if gate.get("status") == "state_error" and panel_times and panel_times.get("remaining") == 0:
            result["gate"] = gate
            result.update(ok=True, status="skipped_no_times", reason="海神九考可获奖励次数 0/2；不购买次数")
            await _close_all(page, log)
            return _ret(result, out_dir)
        result["gate"] = gate
        log(f"[seagod] gate status={gate.get('status')} free={gate.get('free')} left={gate.get('left')} "
            f"max={gate.get('max')} double={gate.get('curDoubleTimes')} expected={gate.get('expected')}")
        if gate.get("status") == "state_error":
            result.update(status="read_error", reason=gate.get("reason", ""))
            await _close_all(page, log)
            return _ret(result, out_dir)
        if not gate.get("free"):
            result.update(ok=True, status=gate["status"], reason=gate["reason"])
            await _close_all(page, log)
            return _ret(result, out_dir)
        # 新版面板按钮文字为「单人进入」/「队伍进入」（旧版为「单人2倍进入」）；只点单人，绝不点队伍/购买
        bxy = await growth._click_text_prefix(page, "单人2倍进入", panel="X5_SeaGodPanel", log=log)
        btn_used = "单人2倍进入"
        if not bxy:
            bxy = await growth._click_text_prefix(page, "单人进入", panel="X5_SeaGodPanel", log=log)
            btn_used = "单人进入"
        if not bxy:
            cand = next((b for b in btns if re.sub(r"\s+", "", str(b.get("txt") or "")) in ("单人2倍进入", "单人进入")), None)
            if cand and cand.get("c"):
                bxy = cand["c"]
        if not bxy:
            result.update(status="no_button",
                          reason=f"X5_SeaGodPanel 未找到「单人进入」按钮（buttons={[b.get('txt') for b in btns][:12]}）")
            await _close_all(page, log)
            return _ret(result, out_dir)
        result["clicked_label"] = btn_used
        result["clicked"] = list(bxy)
        log(f"[seagod] click 单人2倍进入 @{bxy} expected_consume={gate.get('expected')}")
        await page.mouse.click(bxy[0], bxy[1])
        await page.wait_for_timeout(900)
        psd = await _panels(page)
        visd = await _vis(page)
        dtexts = _texts(visd)
        dbtns = _panel_buttons(visd)
        result["dialog"] = {"panels": psd, "texts": dtexts[:50], "buttons": dbtns[:20]}
        _write_json(out_dir, "dialog.json", result["dialog"])
        blocked = [w for w in ("钻石", "购买", "付费", "充值", "复活", "商城", "支付")
                   if any(w in x for x in dtexts)]
        if blocked:
            result.update(status="safety_violation",
                          reason=f"海神九考确认框出现付费禁词 {blocked}，中止不点击")
            await _close_all(page, log)
            return _ret(result, out_dir)
        if "X5_CueBox" in psd:
            cxy = None
            cb = next((b for b in dbtns if re.sub(r"\s+", "", str(b.get("txt") or "")) in ("确定", "确认")), None)
            if cb and cb.get("c"):
                cxy = cb["c"]
            if not cxy:
                cxy = await growth._click_text_prefix(page, "确定", panel="X5_CueBox", log=log)
            if not cxy:
                cxy = await growth._click_text_prefix(page, "确认", panel="X5_CueBox", log=log)
            if not cxy:
                result.update(status="no_confirm", reason=f"海神九考进入确认框未找到确定按钮（buttons={dbtns}）")
                await _close_all(page, log)
                return _ret(result, out_dir)
            log(f"[seagod] click 确认 @{cxy}")
            await page.mouse.click(cxy[0], cxy[1])
        else:
            log("[seagod] 未出现 X5_CueBox 确认框，继续等待进入/结算")
        wait_res = await _wait_copy_settlement(page, ts, out_dir, log, max_wait_s=max_wait_s, kind="seagod")
        result["settlement"] = {k: v for k, v in wait_res.items()
                                if k in ("status", "panel", "elapsed_s", "reason")}
        if wait_res.get("status") == "relogin_detected":
            result.update(status="relogin_detected", reason="海神九考等待结算期间检测到顶号提示")
            return _ret(result, out_dir)
        if wait_res.get("status") == "safety_violation":
            result.update(status="safety_violation", reason=wait_res.get("reason", ""))
            return _ret(result, out_dir)
        if wait_res.get("status") != "end":
            await _shot(page, out_dir, "timeout_seagod.png")
            exited = await _safe_exit_copy(page, log)
            result["timeout_exit_copy"] = exited
            result.update(status="timeout",
                          reason=f"海神九考等待结算 {max_wait_s}s 超时；已尝试安全退出（exitCopy={exited}），未点购买/复活")
            await _close_all(page, log)
            return _ret(result, out_dir)
        end_texts = wait_res.get("texts") or []
        result["end_seen"] = True
        result["end_panel"] = wait_res.get("panel")
        result["end_texts"] = end_texts[:100]
        result["copy_end"] = (wait_res.get("copy_info") or {}).get("copy_end")
        conf = await _confirm_end_panel(page, ts, out_dir, log)
        result["confirm"] = {"clicked": conf.get("clicked"), "panels_after": conf.get("panels")}
        await page.wait_for_timeout(900)
        st_after = await page.evaluate(JS_SEAGOD_STATE)
        _write_json(out_dir, "after_state.json", st_after)
        after_core = await _core(page)
        _write_json(out_dir, "after_core.json", after_core)
        res_delta = {k: (after_core.get("resources") or {}).get(k, 0) - (before_core.get("resources") or {}).get(k, 0)
                     for k in ("diamond", "gold", "coin", "level")}
        row_after = await _read_row_times_after(page, ts, "海神九考", log)
        result["row_after"] = row_after
        result["after_state"] = st_after
        result["resource_delta"] = res_delta
        sm = summarize_seagod_result(st0, st_after, end_texts=end_texts, resource_delta=res_delta,
                                     end_seen=True, expected=gate.get("expected"), row_after=row_after)
        result["summary"] = sm
        if sm.get("ok"):
            result.update(ok=True, status="executed", reason=sm["reason"])
        else:
            result.update(ok=False, status=sm.get("status") or "verify_failed", reason=sm.get("reason", ""))
        await _shot(page, out_dir, "after.png")
        await _close_all(page, log)
        return _ret(result, out_dir)
    except Exception as e:
        result.update(ok=False, status="failed", reason=f"异常: {type(e).__name__}: {e}")
        try:
            await _close_all(page, log)
        except Exception:
            pass
        return _ret(result, out_dir)


# ────────────────────────── 5) 魂环分解（保留低价值、取消其余勾选后分解） ──────────────────────────

async def _open_ring_resolve_panel(page, ts, out_dir, log=print):
    ps = await _panels(page)
    if any("Resolve" in p for p in ps):
        return {"ok": True, "panels": ps}
    r = await _locate_daytask_row(page, ts, "魂环分解", log)
    if r.get("ok"):
        log(f"[ring] click 每日必做「魂环分解」前往 @{r['click_xy']}")
        await page.mouse.click(r["click_xy"][0], r["click_xy"][1])
        await page.wait_for_timeout(1500)
        ps = await _panels(page)
        if any("Resolve" in p for p in ps):
            return {"ok": True, "panels": ps}
    # 运行时 UI 导航：在 WuHunModel/WuHunControl 上尝试已校准/常见打开方法（仅打开面板，不执行分解）
    try:
        opened = await page.evaluate("""() => { try {
            const objs=[];
            try{ objs.push(com.game.wuHun.model.WuHunModel.ins); }catch(e){}
            try{ objs.push(com.game.wuHun.control.WuHunControl.ins); }catch(e){}
            try{ objs.push(com.game.wuHun.model.WuHunBagModel.ins); }catch(e){}
            const names=['openResolvePanel','openResolve','openResolveView','openResolveBag','reqOpenResolve','showResolvePanel','openPanel'];
            for(const o of objs){ if(!o) continue;
              for(const m of names){ if(typeof o[m]==='function'){ try{ o[m](); return m; }catch(e){} } }
            }
            return false;
        } catch(e){ return false; } }""")
        log(f"[ring] 运行时打开方法 -> {opened}")
    except Exception as e:
        log(f"[ring] 运行时打开方法异常: {e}")
    await page.wait_for_timeout(1600)
    ps = await _panels(page)
    if any(("Resolve" in p or "HunHuan" in p or "WuHun" in p) for p in ps):
        if any("Resolve" in p for p in ps):
            return {"ok": True, "panels": ps}
    # 回退：打开主界面背包（运行时树找背包图标/坐标 115,499），在背包内点「分解」
    close_attempted = False
    try:
        ps = await _panels(page)
        if "X5_Bag" not in ps:
            await _close_all(page, log)
            close_attempted = True
            matches, _all = await growth._find_main_icon(page, ["背包", "bag"], log=log)
            bxy = matches[0].get("c") if matches else None
            if not bxy:
                bxy = [115, 499]
            log(f"[ring] 尝试打开背包 @{bxy}")
            await page.mouse.click(bxy[0], bxy[1])
            await page.wait_for_timeout(1600)
        ps = await _panels(page)
        log(f"[ring] 背包/当前面板 panels={ps}")
        # 优先运行时文本定位「分解」按钮
        xy = await growth._click_text_prefix(page, "分解", log=log)
        if not xy:
            try:
                rr = await framework._click_template(page, ts, "分解", 0.80, 2, log)
                if rr.get("ok"):
                    xy = rr.get("click_xy")
            except Exception:
                pass
            if not xy:
                m2, _ = await growth._find_main_icon(page, ["分解", "resolve"], log=log)
                if m2:
                    xy = m2[0].get("c")
        if xy:
            await page.mouse.click(xy[0], xy[1])
            await page.wait_for_timeout(1500)
            ps = await _panels(page)
            if any("Resolve" in p for p in ps):
                return {"ok": True, "panels": ps}
    except Exception as e:
        log(f"[ring] 背包回退异常: {e}")
    ps = await _panels(page)
    if any("Resolve" in p for p in ps):
        return {"ok": True, "panels": ps}
    return {"ok": False, "panels": ps, "reason": f"未打开魂环分解面板（panels={ps}）"}


async def _select_only_ring_via_api(page, target, log=print):
    """用 X5_HunHuanResolve 面板/模型 API 直接设置仅目标勾选（不靠坐标盲点）。

    实测结构：面板 root 有 list.cells（每 cell 含 hunHuanVo/_hunHunVo 与 check_box）与
    selectedArr（引用 WuHunModel.ins.selectedArr 数组）；root.updateView(true) 重建列表，
    root.resolveGoods() 刷新分解获得；设置 selectedArr 仅目标并同步 cell/checkbox 后回读。
    """
    js = r"""(onlyId) => { try {
      const L=window.Laya, st=L.stage;
      const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
      let root=null; const seen=new Set();
      const find=(n,d)=>{ if(!n||seen.has(n)||d>24||root)return; seen.add(n); let uf='';try{uf=n._uiFileName||'';}catch(e){}; if(uf==='X5_HunHuanResolve'&&effVis(n)){root=n;return;} let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const c of ch)find(c,d+1); };
      find(st,0); if(!root) return {ok:false,err:'no X5_HunHuanResolve panel'};
      const M=com.game.wuHun.model.WuHunModel.ins;
      const normId=v=>{ if(v==null) return '';
        if(typeof v==='object'){
          try{ if(typeof v.toString==='function'){ const s=String(v.toString()).replace(/,/g,''); if(s && s!=='[object Object]') return s; } }catch(e){}
          try{ if(v.low!==undefined && v.high!==undefined){ return String(BigInt(v.high>>>0)*4294967296n + BigInt(v.low>>>0)); } }catch(e){}
          try{ if(typeof v.toNumber==='function') return String(Math.trunc(v.toNumber())); }catch(e){}
        }
        return String(v); };
      const tgt=normId(onlyId);
      const findVo=(arr)=>{ try{ if(!arr) return null; for(const x of arr){ const v=(x&&x.vo)?x.vo:x; if(v&&normId(v.onlyId)===tgt) return v; } }catch(e){} return null; };
      let vo=null;
      try{ const r=M.getHunhuanByOnlyId&&M.getHunhuanByOnlyId(onlyId); if(r && typeof r==='object'){ if(normId(r.onlyId)===tgt) vo=r; else if(Array.isArray(r)) vo=findVo(r); } }catch(e){}
      if(!vo) vo=findVo(M.selectedArr);
      if(!vo){ try{ const bi=M.hunhuanBagInfo||M._hunhuanBagInfo||{}; vo=findVo(bi.list||bi._list); }catch(e){} }
      if(!vo) vo=findVo(root._showArr);
      if(!vo){ try{ for(const c of ((root.list&&root.list.cells)||[])){ const v=c.hunHuanVo||c._hunHunVo; if(v&&normId(v.onlyId)===tgt){ vo=v; break; } } }catch(e){} }
      if(!vo) return {ok:false,err:'target vo not found in model/panel', tgt:tgt, arrLen:(M.selectedArr||[]).length, arrSample:(M.selectedArr||[]).slice(0,4).map(x=>x&&normId(x.onlyId)), hasGet:typeof M.getHunhuanByOnlyId};
      const handler=root.selectedHunHuanHandler;
      const cells=()=>((root.list&&root.list.cells)||[]);
      const cellFor=(oid)=>cells().find(c=>{ const v=c.hunHuanVo||c._hunHunVo; return v&&normId(v.onlyId)===oid; });
      const toggled=[];
      // 1) 用游戏自身勾选处理器取消其它已选项（不靠坐标，cell 对象由运行时树/列表取得）
      for(const sel of Array.from(M.selectedArr||[])){
        const oid=normId(sel&&sel.onlyId); if(oid===tgt) continue;
        const c=cellFor(oid);
        if(c && typeof handler==='function'){ try{ handler({type:'click', currentTarget:c}); toggled.push(oid); }catch(e){} }
      }
      let selNow=(M.selectedArr||[]).map(x=>normId(x&&x.onlyId));
      // 2) 若目标未勾选，同样用处理器勾上
      if(!selNow.includes(tgt)){
        const c=cellFor(tgt);
        if(c && typeof handler==='function'){ try{ handler({type:'click', currentTarget:c}); toggled.push(tgt); }catch(e){} }
      }
      selNow=(M.selectedArr||[]).map(x=>normId(x&&x.onlyId));
      // 3) 仍有偏差（如已选项不在可见 cells）时直接设置模型数组并同步面板引用
      if(!(selNow.length===1 && selNow[0]===tgt)){
        try{ M.selectedArr=[vo]; root._selectedArr=M.selectedArr; selNow=[tgt]; }catch(e){}
      }
      try{ if(typeof root.resolveGoods==='function') root.resolveGoods(); }catch(e){}
      const cellsOut=[]; try{ for(const c of cells()){ const v=c.hunHuanVo||c._hunHunVo; cellsOut.push({onlyId:v?normId(v.onlyId):null, checked:!!(c.check_box&&c.check_box.selected), seleted:!!c.seleted}); } }catch(e){}
      return {ok: selNow.length===1 && selNow[0]===tgt, method:'handlerApi', selected:selNow, toggled:toggled, visibleSelected:cellsOut.filter(x=>x.checked).length, cells:cellsOut};
    } catch(e){ return {ok:false,err:String(e)}; } }"""
    try:
        res = await page.evaluate(js, str(target.get("onlyId")))
    except Exception as e:
        res = {"ok": False, "err": f"{type(e).__name__}: {e}"}
    if log:
        log(f"[ring] API 设置仅目标勾选 onlyId={target.get('onlyId')} -> {res}")
    return res if isinstance(res, dict) else {"ok": False, "err": "invalid result"}


def _ring_cells(st):
    return st.get("cells") or []


def _find_ring_cell(st, only_id):
    oid = str(only_id)
    for cell in _ring_cells(st):
        if cell.get("onlyId") is not None and str(cell.get("onlyId")) == oid:
            return cell
    return None


async def _click_ring_cell(page, cell):
    c = cell.get("c")
    if not c:
        return False
    await page.mouse.click(int(c[0]), int(c[1]))
    await page.wait_for_timeout(450)
    return True


def _ring_selected(st):
    sel = [str(x) for x in (st.get("selected") or [])]
    if sel:
        return sel
    ui = []
    for cell in _ring_cells(st):
        if cell.get("selected") is True and cell.get("onlyId") is not None:
            ui.append(str(cell.get("onlyId")))
    for chk in (st.get("checks") or []):
        if chk.get("selected") is True and chk.get("onlyId") is not None:
            ui.append(str(chk.get("onlyId")))
    return ui


async def _isolate_ring_selection(page, st0, target, log=print, max_steps=12):
    """只保留目标魂环勾选：勾选目标、逐个取消其他；读回校验仅剩目标。"""
    tgt = str(target["onlyId"])
    for _attempt in range(2):
        for step_i in range(max_steps):
            st = await page.evaluate(JS_RING_STATE)
            cur = _ring_selected(st)
            if cur == [tgt]:
                return {"ok": True, "selected": cur, "steps": step_i}
            cells = _ring_cells(st)
            checks = st.get("checks") or []
            if not cur:
                cell = _find_ring_cell(st, tgt)
                if not cell:
                    return {"ok": False,
                            "reason": f"无法定位目标魂环 onlyId={tgt} 的界面单元（cells={len(cells)}，无 onlyId 映射）"}
                await _click_ring_cell(page, cell)
                st2 = await page.evaluate(JS_RING_STATE)
                if _ring_selected(st2) == [tgt]:
                    return {"ok": True, "selected": [tgt], "steps": step_i + 1}
                return {"ok": False,
                        "reason": f"点击目标后无法读回选中状态（selected={st2.get('selected')} cells={len(st2.get('cells') or [])}）"}
            if tgt not in cur:
                cell = _find_ring_cell(st, tgt)
                if cell:
                    await _click_ring_cell(page, cell)
                    continue
                return {"ok": False, "reason": f"目标魂环 onlyId={tgt} 未选中且界面无法按 onlyId 定位"}
            other = next((x for x in cur if x != tgt), None)
            cell = _find_ring_cell(st, other)
            clicked = False
            if cell:
                await _click_ring_cell(page, cell)
                clicked = True
            else:
                chk = next((c for c in checks if str(c.get("onlyId")) == str(other) and c.get("c")), None)
                if chk:
                    await page.mouse.click(int(chk["c"][0]), int(chk["c"][1]))
                    await page.wait_for_timeout(450)
                    clicked = True
            if not clicked:
                return {"ok": False, "reason": f"无法定位待取消勾选的魂环 onlyId={other}"}
            st_c = await page.evaluate(JS_RING_STATE)
            new_cur = _ring_selected(st_c)
            log(f"[ring] isolate step={step_i + 1}: {cur} -> {new_cur} (clicked {other})")
            if new_cur == cur:
                break
    st_f = await page.evaluate(JS_RING_STATE)
    return {"ok": False,
            "reason": f"无法只保留目标魂环 onlyId={tgt} 勾选（selected={st_f.get('selected')}，cells={len(st_f.get('cells') or [])}）"}


async def ring_decompose_once(page, ts, out_dir, log=print, dry_run=False, now=None,
                              max_star=RING_MAX_STAR, max_year=RING_MAX_YEAR, max_wait_s=8):
    step = "ring_decompose"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run)}
    win = check_time_window("魂环分解", now)
    result["time_window"] = win
    if not win["in_window"]:
        result.update(ok=True, status="skipped_out_of_window", reason=win["reason"])
        return _ret(result, out_dir)
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry_run 计划：{win['reason']}；每日必做「魂环分解」→ 分解面板 → 读魂环背包/每日次数 → "
                              f"选低价值未佩戴魂环（星≤{max_star}、年份≤{max_year}）→ 取消其余勾选并校验仅剩目标 → "
                              "点确认分解 → 校验背包-1/仅目标消失/资源Δ0；隔离失败则 skipped_isolate_failed 中止"))
        return _ret(result, out_dir)
    try:
        # 执行前先收口主界面（清结算/未知面板），避免前一步残留面板导致本步失败
        try:
            from . import daily_run as _dr
            main_ok = await _dr._ensure_main(page, ts, log)
            result["ensure_main"] = bool(main_ok)
            if not main_ok:
                result["ensure_main_panels"] = await _panels(page)
                await _shot(page, out_dir, "ensure_main_failed.png")
                result.update(status="failed", reason="回主界面失败（执行前 _ensure_main 未收口）")
                return _ret(result, out_dir)
        except Exception as e:
            result["ensure_main_err"] = str(e)
        before_core = await _core(page)
        _write_json(out_dir, "before_core.json", before_core)
        op = await _open_ring_resolve_panel(page, ts, out_dir, log)
        result["entry"] = {"ok": op.get("ok"), "panels": op.get("panels")}
        if not op.get("ok"):
            await _shot(page, out_dir, "no_entry.png")
            result.update(ok=True, status="skipped_no_entry",
                          reason=(op.get("reason") or "未打开魂环分解面板") + "；按安全边界跳过不视为失败")
            await _close_all(page, log)
            return _ret(result, out_dir)
        await page.wait_for_timeout(800)
        cue = await _relogin_present(page)
        if cue:
            result.update(status="relogin_detected", reason="魂环分解面板打开后检测到顶号提示")
            return _ret(result, out_dir)
        st0 = await page.evaluate(JS_RING_STATE)
        _write_json(out_dir, "before_state.json", st0)
        await _shot(page, out_dir, "before.png")
        result["before"] = {"panels": st0.get("panels"), "bagLen": st0.get("bagLen"),
                            "resolveDailyNum": st0.get("resolveDailyNum"),
                            "selected": st0.get("selected"), "rings_count": len(st0.get("rings") or []),
                            "cells": len(st0.get("cells") or []), "checks": len(st0.get("checks") or []),
                            "texts": (st0.get("texts") or [])[:40]}
        if st0.get("err") or not st0.get("found"):
            result.update(status="read_error", reason=f"读取 WuHunModel 失败: {st0.get('err') or 'model 不存在'}")
            await _close_all(page, log)
            return _ret(result, out_dir)
        daily = st0.get("resolveDailyNum")
        if daily is not None and int(daily) <= 0:
            result.update(ok=True, status="skipped_no_times",
                          reason=f"魂环分解每日次数不足/为 0（resolveDailyNum={daily}），不操作")
            await _close_all(page, log)
            return _ret(result, out_dir)
        rings = st0.get("rings") or []
        if not rings:
            result.update(ok=True, status="skipped_no_low_value", reason="魂环背包为空，无可分解魂环")
            await _close_all(page, log)
            return _ret(result, out_dir)
        target = pick_ring_resolve_target(rings, max_star=max_star, max_year=max_year)
        result["target"] = target
        if not target:
            result.update(ok=True, status="skipped_no_low_value",
                          reason=f"未找到低价值未佩戴魂环（星数≤{max_star}、年份≤{max_year}），不分解")
            await _close_all(page, log)
            return _ret(result, out_dir)
        log(f"[ring] target low-value={target} bagLen={st0.get('bagLen')} selected={st0.get('selected')}")
        tgt = str(target["onlyId"])
        api_sel = await _select_only_ring_via_api(page, target, log)
        result["api_selection"] = api_sel
        st_sel = await page.evaluate(JS_RING_STATE)
        _write_json(out_dir, "selected_state_api.json", st_sel)
        sel_ids = _ring_selected(st_sel)
        if not (api_sel.get("ok") and len(sel_ids) == 1 and sel_ids[0] == tgt):
            # API 未成功时回退既有隔离流程（仍不盲点，失败安全中止）
            log(f"[ring] API 勾选未达预期（sel={sel_ids}），回退隔离勾选流程")
            sel_res = await _isolate_ring_selection(page, st0, target, log)
            result["selection"] = sel_res
            if not sel_res.get("ok"):
                await _shot(page, out_dir, "isolate_failed.png")
                result.update(ok=True, status="skipped_isolate_failed",
                              reason=(sel_res.get("reason") or "无法仅保留目标魂环勾选") + "，安全中止不分解")
                await _close_all(page, log)
                return _ret(result, out_dir)
            st_sel = await page.evaluate(JS_RING_STATE)
            _write_json(out_dir, "selected_state.json", st_sel)
            sel_ids = _ring_selected(st_sel)
        else:
            result["selection"] = api_sel
        await _shot(page, out_dir, "selected_one.png")
        if len(sel_ids) != 1 or sel_ids[0] != tgt:
            result.update(ok=True, status="skipped_isolate_failed",
                          reason=f"隔离选中校验失败（当前选中={sel_ids}，目标={tgt}），不分解")
            await _close_all(page, log)
            return _ret(result, out_dir)
        cxy = await growth._click_text_prefix(page, "确认分解", log=log)
        if not cxy:
            vis = await _vis(page)
            cb = next((b for b in _panel_buttons(vis)
                       if "确认分解" in re.sub(r"\s+", "", str(b.get("txt") or ""))), None)
            if cb and cb.get("c"):
                cxy = cb["c"]
        if not cxy:
            try:
                rr = await framework._click_template(page, ts, "确认分解", 0.80, 2, log)
                if rr.get("ok"):
                    cxy = rr.get("click_xy")
            except Exception:
                pass
        if not cxy:
            result.update(status="no_button", reason="未找到「确认分解」按钮，未分解")
            await _close_all(page, log)
            return _ret(result, out_dir)
        result["confirm_clicked"] = list(cxy)
        log(f"[ring] click 确认分解 @{cxy} target onlyId={tgt}")
        await page.mouse.click(cxy[0], cxy[1])
        await page.wait_for_timeout(1100)
        ps_alert = await _panels(page)
        if any(k in str(p) for p in ps_alert for k in ("CueBox", "Alert", "MsgBox", "Tips", "Window", "Confirm")):
            vis_alert = await _vis(page)
            atext = _texts(vis_alert)
            abtn = _panel_buttons(vis_alert)
            result["alert"] = {"panels": ps_alert, "texts": atext[:30], "buttons": abtn[:15]}
            if any(w in " ".join(atext) for w in ("钻石", "购买", "付费", "充值")):
                result.update(status="safety_violation", reason="分解确认框出现付费/钻石文案，中止不点击")
                await _close_all(page, log)
                return _ret(result, out_dir)
            axy = None
            cb = next((b for b in abtn if any(k in re.sub(r"\s+", "", str(b.get("txt") or "")) for k in ("确认", "确定"))
                       and not any(w in str(b.get("txt") or "") for w in ("取消", "购买", "钻石"))), None)
            if cb and cb.get("c"):
                axy = cb["c"]
            if not axy:
                axy = await growth._click_text_prefix(page, "确认", log=log)
            if not axy:
                axy = await growth._click_text_prefix(page, "确定", log=log)
            if axy:
                log(f"[ring] click alert confirm @{axy}")
                await page.mouse.click(axy[0], axy[1])
                await page.wait_for_timeout(1200)
        t0 = time.time()
        st_after = None
        while time.time() - t0 <= max_wait_s:
            await page.wait_for_timeout(650)
            cue = await _relogin_present(page)
            if cue:
                result.update(status="relogin_detected", reason="魂环分解等待结果期间检测到顶号提示")
                return _ret(result, out_dir)
            st_after = await page.evaluate(JS_RING_STATE)
            bl, al = st0.get("bagLen"), st_after.get("bagLen")
            if bl is not None and al is not None and int(al) < int(bl):
                break
        if st_after is None:
            st_after = await page.evaluate(JS_RING_STATE)
        after_core = await _core(page)
        _write_json(out_dir, "after_core.json", after_core)
        res_delta = {k: (after_core.get("resources") or {}).get(k, 0) - (before_core.get("resources") or {}).get(k, 0)
                     for k in ("diamond", "gold", "coin", "level")}
        result["after"] = {"bagLen": st_after.get("bagLen"), "selected": st_after.get("selected"),
                           "rings_count": len(st_after.get("rings") or []),
                           "resources": after_core.get("resources")}
        result["resource_delta"] = res_delta
        _write_json(out_dir, "after_state.json", st_after)
        await _shot(page, out_dir, "after.png")
        sm = verify_ring_decomposed(st0, st_after, target_only_id=tgt, resource_delta=res_delta)
        result["summary"] = sm
        if sm.get("ok"):
            result.update(ok=True, status="executed", reason=sm["reason"])
        else:
            result.update(ok=False, status=sm.get("status") or "verify_failed", reason=sm.get("reason", ""))
        await _close_all(page, log)
        return _ret(result, out_dir)
    except Exception as e:
        result.update(ok=False, status="failed", reason=f"异常: {type(e).__name__}: {e}")
        try:
            await _close_all(page, log)
        except Exception:
            pass
        return _ret(result, out_dir)


JS_COMPOSE_PROBE = r"""() => { try {
  const num=v=>(v&&typeof v.toNumber==='function')?v.toNumber():v;
  const safe=(v,d=0)=>{ if(v==null) return null; if(typeof v==='number'||typeof v==='boolean'||typeof v==='string') return v; if(typeof v==='object'&&typeof v.toNumber==='function') return v.toNumber(); if(d>2) return '[obj]'; if(Array.isArray(v)){ const arr=[]; for(let i=0;i<Math.min(v.length,8);i++){ const x=v[i]; if(x==null||typeof x!=='object') arr.push(x); else { const o={}; let c=0; for(const k of Object.keys(x)){ const y=x[k]; if(y==null||typeof y!=='object'||(y&&typeof y.toNumber==='function')){ o[k]=(y&&typeof y.toNumber==='function')?y.toNumber():y; if(++c>=12) break; } } arr.push(o); } } return arr; } const o={}; let c=0; for(const k of Object.keys(v)){ let x; try{x=v[k];}catch(e){continue} if(x==null||typeof x!=='object'){ o[k]=x; if(++c>=16) break; } else if(typeof x.toNumber==='function'){ o[k]=x.toNumber(); if(++c>=16) break; } } return o; };
  const out={modules:[], cost_nodes:[], panels:[], texts:[], buttons:[], compose_panel:false};
  let g=null; try{ g=(typeof com!=='undefined'&&com.game)?com.game:null; }catch(e){}
  if(g){
    let keys=[]; try{ keys=Object.keys(g).filter(k=>/compose/i.test(k)); }catch(e){}
    for(const k of keys){
      const mod=g[k]; const rec={key:k, entries:[]}; const seen=new Set();
      const walk=(node,path,depth)=>{ if(!node||depth>2||seen.has(node)||typeof node!=='object') return; seen.add(node);
        if(node.ins && typeof node.ins==='object'){
          const ins=node.ins; const p=path+'.ins'; const scalars={}, methods=[];
          let ks=[]; try{ks=Object.keys(ins);}catch(e){}
          for(const kk of ks){
            let v; try{v=ins[kk];}catch(e){continue}
            if(typeof v==='function'){ if(methods.length<60) methods.push(kk); continue; }
            if(v==null||typeof v!=='object'||typeof v.toNumber==='function'){
              if(Object.keys(scalars).length<80) scalars[kk]=safe(v);
              if(/cost|consume|need|material|recipe|price|gold|coin|diamond|money|yuan|rmb|free|target|result|item|equip/i.test(kk)) out.cost_nodes.push({path:p,key:kk,value:safe(v)});
            } else if(/cost|consume|need|material|recipe|price|money|item|equip|target|result|product/i.test(kk)){
              out.cost_nodes.push({path:p,key:kk,value:safe(v)});
            }
          }
          rec.entries.push({path:p, scalars:scalars, methods:methods});
        } else {
          let ks=[]; try{ks=Object.keys(node);}catch(e){}
          for(const kk of ks){ if(kk==='ins') continue; let v; try{v=node[kk];}catch(e){continue}
            if(v&&typeof v==='object' && depth<2) walk(v,path+'.'+kk,depth+1);
            else if(/free|cost|consume|need|material|recipe|price|gold|coin|diamond/i.test(kk)) out.cost_nodes.push({path:path,key:kk,value:safe(v)});
          }
        }
      };
      try{ walk(mod,'com.game.'+k,0); }catch(e){}
      out.modules.push(rec);
    }
  }
  const L=window.Laya; if(!L||!L.stage) return out;
  const st=L.stage, sx=273/(st.width||576), sy=519/(st.height||1096);
  const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
  const txt=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(!s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();return s;}catch(e){return '';}};
  const hasClick=n=>{try{return !!(n._events&&n._events.click);}catch(e){return false;}};
  const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
  const panels=[]; const sp=new Set(); let composePanel=null;
  const pw=(n,d)=>{if(!n||sp.has(n)||d>20)return;sp.add(n);let uf='';try{uf=n._uiFileName||'';}catch(e){}if(uf&&effVis(n)&&panels.indexOf(uf)<0)panels.push(uf);if(uf&&/Compose|合成/i.test(uf)&&effVis(n)&&!composePanel)composePanel=n;let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)pw(c,d+1);};
  pw(st,0); out.panels=panels; out.compose_panel=!!composePanel;
  const texts=[],buttons=[]; const s2=new Set();
  const walkUI=(n,d)=>{if(!n||s2.has(n)||d>26)return;s2.add(n);
    if(effVis(n)){ const t=txt(n), c=pt(n);
      if(t&&t.length<=100&&c) texts.push({t:t,c:c});
      if(t&&c){ let a=n; for(let i=0;i<4&&a;i++){ if(hasClick(a)){ const cc=pt(a); if(cc) buttons.push({t:t,c:cc,sk:a.skin||a._skin||''}); break; } a=a.parent; } }
    }
    let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const x of ch)walkUI(x,d+1);
  };
  walkUI(composePanel||st,0);
  out.texts=texts.slice(0,100); out.buttons=buttons.slice(0,40);
  return out;
} catch(e){ return {err:String(e)}; } }"""

JS_COMPOSE_OPEN = r"""() => { try {
  if(typeof com==='undefined'||!com.game) return {opened:false, reason:'no com.game'};
  let keys=[]; try{ keys=Object.keys(com.game).filter(k=>/compose/i.test(k)); }catch(e){}
  const tried=[];
  for(const k of keys){
    const mod=com.game[k]; const seen=new Set();
    const walk=(node,path,depth)=>{ if(!node||depth>2||seen.has(node)||typeof node!=='object') return {opened:false}; seen.add(node);
      if(node.ins && typeof node.ins==='object'){
        for(const m of ['openPanel','openComposePanel','openMainPanel','openEquipCompose','open','show']){
          try{
            if(typeof node.ins[m]==='function'){ node.ins[m](); return {opened:true, via:path+'.ins.'+m}; }
          }catch(e){ tried.push(path+'.ins.'+m+':'+String(e).slice(0,60)); }
        }
      }
      let ks=[]; try{ks=Object.keys(node);}catch(e){}
      for(const kk of ks){ if(kk==='ins') continue; let v; try{v=node[kk];}catch(e){continue} if(v&&typeof v==='object'&&depth<2){ const r=walk(v,path+'.'+kk,depth+1); if(r&&r.opened) return r; } }
      return {opened:false};
    };
    const r=walk(mod,'com.game.'+k,0);
    if(r&&r.opened) return r;
  }
  return {opened:false, keys:keys, tried:tried.slice(0,10)};
} catch(e){ return {opened:false, err:String(e)}; } }"""


async def equip_compose_once(page, ts, out_dir, log=print, dry_run=False, now=None, max_wait_s=8):
    """装备合成（可选步骤）：读消耗→免费/仅装备材料才执行 1 次→校验材料扣减/产物/资源Δ0。

    - 时间窗口（全天）；窗口外 skipped_out_of_window；
    - 未找到合成入口或未读到消耗 → ok=True/skipped_no_cost（不盲点）；
    - 消耗含钻石/付费/购买/货币 → ok=True/blocked_paid（不执行）；
    - 只点单次「合成/确认合成/合成装备」，绝不点一键合成/批量/购买/钻石/VIP；
    - 校验资源无减少、材料按消耗扣减、产物增加或出现成功提示；异常 safety_violation/verify_failed。
    """
    step = "equip_compose"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    result = {"step": step, "ok": False, "status": "init", "reason": "", "dry_run": bool(dry_run)}
    win = check_time_window("装备合成", now)
    result["time_window"] = win
    if not win["in_window"]:
        result.update(ok=True, status="skipped_out_of_window", reason=win["reason"])
        return _ret(result, out_dir)
    if dry_run:
        result.update(ok=True, status="dry_run",
                      reason=(f"dry_run 计划：{win['reason']}；打开装备合成→读消耗（材料/装备/货币）→"
                              "仅免费/仅装备材料且无钻石/付费/货币才执行单次「合成」1 次→"
                              "校验材料扣减/产物增加/资源Δ0；消耗含钻石/付费/货币 blocked_paid，读不到消耗 skipped_no_cost"))
        return _ret(result, out_dir)
    try:
        before_core = await _core(page)
        try:
            opened = await page.evaluate(JS_COMPOSE_OPEN)
        except Exception as e:
            opened = {"opened": False, "err": str(e)}
        log(f"[compose] open result={opened}")
        await page.wait_for_timeout(1500)
        cue = await _relogin_present(page)
        if cue:
            result.update(status="relogin_detected", reason="装备合成打开前检测到顶号提示")
            return _ret(result, out_dir)
        probe = await page.evaluate(JS_COMPOSE_PROBE)
        _write_json(out_dir, "compose_probe.json", probe)
        vis = await _vis(page)
        await _shot(page, out_dir, "before.png")
        texts = _texts(vis) + [str(x.get("t")) for x in (probe.get("texts") or []) if isinstance(x, dict)]
        probe_cost = dict(probe)
        probe_cost["texts"] = texts
        cost = extract_compose_cost(probe_cost)
        gate = evaluate_compose_cost(cost)
        result["opened"] = opened
        result["cost"] = cost
        result["gate"] = gate
        log(f"[compose] gate status={gate.get('status')} free={gate.get('free')} "
            f"items={gate.get('cost_items')} money={gate.get('money')} reason={gate.get('reason')}")
        if gate.get("status") == "state_error":
            result.update(status="read_error", reason=gate.get("reason", ""))
            await _close_all(page, log)
            return _ret(result, out_dir)
        if not gate.get("free"):
            result.update(ok=True, status=gate["status"], reason=gate["reason"])
            await _close_all(page, log)
            return _ret(result, out_dir)
        btns = probe.get("buttons") or _panel_buttons(vis)

        def _bt(b):
            return re.sub(r"\s+", "", str(b.get("t") if "t" in b else (b.get("txt") or "")))

        cand = next((b for b in btns
                     if _bt(b) in ("合成", "确认合成", "合成装备")
                     and not any(w in _bt(b) for w in ("一键", "自动", "批量", "购买", "钻石", "VIP", "取消", "关闭"))),
                    None)
        if not cand or not cand.get("c"):
            result.update(status="no_button",
                          reason=f"未找到单次「合成」按钮（buttons={[_bt(b) for b in btns[:15]]}）")
            await _close_all(page, log)
            return _ret(result, out_dir)
        bxy = cand["c"]
        before_core = await _core(page)
        _write_json(out_dir, "before_core.json", before_core)
        result["clicked"] = list(bxy)
        log(f"[compose] click 单次合成 @{bxy} cost_items={gate.get('cost_items')}")
        await page.mouse.click(bxy[0], bxy[1])
        await page.wait_for_timeout(900)
        alert_texts = []
        for _attempt in range(2):
            ps_now = await _panels(page)
            if not any(k in str(p) for p in ps_now for k in ("CueBox", "Alert", "MsgBox", "Confirm")):
                break
            vis2 = await _vis(page)
            t2 = _texts(vis2)
            b2 = _panel_buttons(vis2)
            result.setdefault("alerts", []).append({"panels": ps_now, "texts": t2[:30],
                                                    "buttons": [x.get("txt") for x in b2[:15]]})
            if any(w in " ".join(t2) for w in COMPOSE_BLOCKED_WORDS):
                result.update(status="safety_violation",
                              reason="装备合成确认框出现付费/钻石文案，中止不点击")
                await _close_all(page, log)
                return _ret(result, out_dir)
            ab = next((x for x in b2 if re.sub(r"\s+", "", str(x.get("txt") or "")) in ("确认", "确定", "合成", "确认合成")
                       and not any(w in str(x.get("txt") or "") for w in ("取消", "购买", "钻石"))), None)
            axy = ab.get("c") if ab else None
            if not axy:
                axy = await growth._click_text_prefix(page, "确定", panel="X5_CueBox", log=log)
            if not axy:
                axy = await growth._click_text_prefix(page, "确认", panel="X5_CueBox", log=log)
            if not axy:
                break
            alert_texts.extend(t2)
            log(f"[compose] click 确认框 @{axy}")
            await page.mouse.click(axy[0], axy[1])
            await page.wait_for_timeout(900)
        after_core = before_core
        t0 = time.time()
        while time.time() - t0 <= max_wait_s:
            await page.wait_for_timeout(600)
            cue = await _relogin_present(page)
            if cue:
                result.update(status="relogin_detected", reason="装备合成等待结果期间检测到顶号提示")
                return _ret(result, out_dir)
            after_core = await _core(page)
            if (after_core.get("bagCounts") or {}) != (before_core.get("bagCounts") or {}):
                break
        vis_after = await _vis(page)
        texts_after = _texts(vis_after) + alert_texts
        res_delta = {k: (after_core.get("resources") or {}).get(k, 0) - (before_core.get("resources") or {}).get(k, 0)
                     for k in ("diamond", "gold", "coin", "level")}
        target_items = gate.get("target_items") or []
        target_id = target_items[0].get("itemId") if target_items else None
        result["resource_delta"] = res_delta
        result["after_texts"] = texts_after[:40]
        _write_json(out_dir, "after_core.json", after_core)
        await _shot(page, out_dir, "after.png")
        sm = verify_compose_result(before_core, after_core, cost_items=gate.get("cost_items") or [],
                                   target_item_id=target_id, resource_delta=res_delta, texts=texts_after)
        result["summary"] = sm
        if sm.get("ok"):
            result.update(ok=True, status="executed", reason=sm["reason"])
        else:
            result.update(ok=False, status=sm.get("status") or "verify_failed", reason=sm.get("reason", ""))
        await _close_all(page, log)
        return _ret(result, out_dir)
    except Exception as e:
        result.update(ok=False, status="failed", reason=f"异常: {type(e).__name__}: {e}")
        try:
            await _close_all(page, log)
        except Exception:
            pass
        return _ret(result, out_dir)


# ────────────────────────── 离线自检 ──────────────────────────

def self_test():
    details = []
    ok = True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append(msg)
        else:
            ok = False
            details.append("FAIL: " + msg)

    # 1) 时间窗口
    from datetime import datetime as _dt
    check(check_time_window("学院试炼", _dt(2026, 12, 18, 18, 30))["in_window"]
          and check_time_window("学院试炼", _dt(2026, 12, 18, 23, 59))["in_window"]
          and not check_time_window("学院试炼", _dt(2026, 12, 18, 18, 29))["in_window"]
          and check_time_window("杀戮之都", _dt(2026, 12, 18, 20, 0))["in_window"]
          and check_time_window("杀戮之都", _dt(2026, 12, 18, 20, 59))["in_window"]
          and not check_time_window("杀戮之都", _dt(2026, 12, 18, 21, 0))["in_window"]
          and check_time_window("斗魂场", _dt(2026, 12, 18, 9, 0))["in_window"]
          and check_time_window("海神九考", _dt(2026, 12, 18, 9, 0))["in_window"]
          and check_time_window("魂环分解", _dt(2026, 12, 18, 9, 0))["in_window"],
          "时间窗口：学院试炼18:30-24:00 / 杀戮之都20:00-21:00 / 斗魂场·海神九考·魂环分解全天")

    # 2) 斗魂场门禁
    arena_st = {"leftTimes": 10, "baseTimes": 10, "isMatching": False,
                "detail": {"currScore": 660, "winNum": 18, "useTime": 0, "buyTime": 0, "inCD": False}}
    ag_ok = evaluate_arena_gate(arena_st)
    ag_m = evaluate_arena_gate(dict(arena_st, isMatching=True))
    ag_cd = evaluate_arena_gate(dict(arena_st, detail=dict(arena_st["detail"], inCD=True)))
    ag_2 = evaluate_arena_gate(dict(arena_st, leftTimes=2))
    ag_0 = evaluate_arena_gate(dict(arena_st, leftTimes=0))
    ag_err = evaluate_arena_gate({"err": "x"})
    check(ag_ok["free"] and ag_ok["rounds_possible"] == 3
          and ag_m["status"] == "skipped_matching" and ag_cd["status"] == "skipped_cd"
          and ag_2["ok"] and (not ag_2["free"]) and ag_2["status"] == "skipped_insufficient_times"
          and ag_0["ok"] and ag_0["status"] == "skipped_no_times" and not ag_0["free"]
          and ag_err["status"] == "state_error",
          "斗魂场门禁：10 次放行3轮/匹配中·CD跳过/2次不足跳过/0次skipped_no_times/读数异常")

    # 3) 斗魂场单轮校验
    b_round = {"leftTimes": 7, "detail": {"currScore": 765, "winNum": 21, "useTime": 3, "buyTime": 0, "inCD": False}}
    a_round = {"leftTimes": 4, "detail": {"currScore": 880, "winNum": 24, "useTime": 6, "buyTime": 0, "inCD": False}}
    vr_ok = verify_arena_round(b_round, a_round, {"diamond": 0, "gold": 0, "coin": 0})
    vr_buy = verify_arena_round(b_round, dict(a_round, detail=dict(a_round["detail"], buyTime=1)))
    vr_gold = verify_arena_round(b_round, a_round, {"diamond": 0, "gold": -70, "coin": 0})
    vr_win = verify_arena_round(b_round, dict(a_round, detail=dict(a_round["detail"], winNum=21)))
    vr_score = verify_arena_round(b_round, dict(a_round, detail=dict(a_round["detail"], currScore=765)))
    vr_left = verify_arena_round(b_round, dict(a_round, leftTimes=6))
    check(vr_ok["ok"] and vr_ok["status"] == "executed" and vr_ok["left_before"] == 7 and vr_ok["left_after"] == 4
          and vr_ok["score_delta"] == 115 and vr_ok["win_delta"] == 3
          and (not vr_buy["ok"]) and vr_buy["status"] == "safety_violation"
          and (not vr_gold["ok"]) and vr_gold["status"] == "safety_violation"
          and (not vr_win["ok"]) and (not vr_score["ok"]) and (not vr_left["ok"]),
          "斗魂场 3 倍单轮校验：次数-3/积分+115/胜场+3 通过；购买·钻石减少·胜场不足·积分未增·次数异常均拒绝")

    # 4) 次数解析
    pt = parse_times_from_texts(["剩余次数：", "2/2", "每日5点刷新进入次数"])
    pt2 = parse_times_from_texts(["剩余次数：0/2", "每日5点刷新"])
    check(pt and pt["remaining"] == 2 and pt["max"] == 2
          and pt2 and pt2["remaining"] == 0 and pt2["max"] == 2,
          "次数解析：剩余次数 2/2 与 0/2 均正确")

    # 5) 副本 2 倍门禁 + 结算
    tg_2 = evaluate_trial_gate(2, 10, 2, "学院试炼")
    tg_1 = evaluate_trial_gate(1, 10, 2, "杀戮之都")
    tg_0 = evaluate_trial_gate(0, 10, 2, "学院试炼")
    tg_e = evaluate_trial_gate(None, 10, 2, "学院试炼")
    check(tg_2["free"] and tg_2["expected"] == 2 and tg_1["expected"] == 1
          and tg_0["ok"] and (not tg_0["free"]) and tg_0["status"] == "skipped_no_times"
          and tg_e["status"] == "state_error",
          "2 倍副本门禁：2/2 放行消耗2、1/2 消耗1、0 次 skipped_no_times、不可读 state_error")
    tr_ok = summarize_trial_copy_result(
        "学院试炼", before_times={"remaining": 2, "max": 10}, after_times={"remaining": 0, "max": 10},
        end_texts=["获得物品", "获得 1296000魂币", "获得 2000魂环碎片"],
        resource_delta={"diamond": 0, "gold": 0, "coin": 1296000, "level": 0},
        end_seen=True, multi=2, bag_item_delta=2000, gate=tg_2)
    tr_to = summarize_trial_copy_result("杀戮之都", {"remaining": 2}, {"remaining": 0},
                                        ["获得经验"], {"diamond": 0, "gold": 0, "coin": 0},
                                        end_seen=False, multi=2, gate=tg_2)
    tr_gold = summarize_trial_copy_result("学院试炼", {"remaining": 2}, {"remaining": 0},
                                          ["获得奖励"], {"diamond": 0, "gold": -10, "coin": 0},
                                          end_seen=True, multi=2, gate=tg_2)
    tr_times = summarize_trial_copy_result("学院试炼", {"remaining": 2}, {"remaining": 2},
                                           ["获得奖励"], {"diamond": 0, "gold": 0, "coin": 0},
                                           end_seen=True, multi=2, gate=tg_2)
    check(tr_ok["ok"] and tr_ok["consumed"] == 2 and tr_ok["status"] == "executed"
          and (not tr_to["ok"]) and tr_to["status"] == "verify_failed"
          and (not tr_gold["ok"]) and tr_gold["status"] == "safety_violation"
          and (not tr_times["ok"]) and tr_times["status"] == "verify_failed",
          "学院试炼/杀戮之都结算校验：次数2→0+奖励通过；未结算·钻石减少·次数未扣均拒绝")

    # 6) 海神九考门禁 + 结算
    sg_ok = evaluate_seagod_gate({"left": 2, "max": 2, "curDoubleTimes": 2, "isOpenDouble": True})
    sg_0 = evaluate_seagod_gate({"left": 0, "max": 2, "curDoubleTimes": 2})
    sg_nd = evaluate_seagod_gate({"left": 2, "max": 2, "curDoubleTimes": 0})
    sg_err = evaluate_seagod_gate({"err": "x"})
    check(sg_ok["free"] and sg_ok["expected"] == 2
          and sg_0["ok"] and sg_0["status"] == "skipped_no_times"
          and sg_nd["ok"] and sg_nd["status"] == "skipped_no_double"
          and sg_err["status"] == "state_error",
          "海神九考门禁：LeftTime 2/2 放行消耗2、0 次 skipped_no_times、无2倍 skipped_no_double")
    ss_ok = summarize_seagod_result(
        {"left": 2, "max": 2, "curDoubleTimes": 2}, {"left": 0, "max": 2, "curDoubleTimes": 2, "mapId": 15051},
        end_texts=["挑战完成", "获得奖励", "评价 S"], resource_delta={"diamond": 0, "gold": 0, "coin": 0},
        end_seen=True, expected=2, row_after={"remaining": 0})
    ss_bad = summarize_seagod_result(
        {"left": 2}, {"left": 2}, end_texts=["获得奖励"], resource_delta={"diamond": 0, "gold": 0, "coin": 0},
        end_seen=True, expected=2)
    ss_gold = summarize_seagod_result(
        {"left": 2}, {"left": 0}, end_texts=["获得奖励"], resource_delta={"diamond": 0, "gold": -5, "coin": 0},
        end_seen=True, expected=2)
    check(ss_ok["ok"] and ss_ok["consumed"] == 2 and ss_ok["status"] == "executed"
          and (not ss_bad["ok"]) and ss_bad["status"] == "verify_failed"
          and (not ss_gold["ok"]) and ss_gold["status"] == "safety_violation",
          "海神九考结算校验：2→0 消耗+奖励通过；次数未扣拒绝；钻石减少判 safety_violation")

    # 7) 魂环分解目标选择 + 结果校验
    rings = [
        {"onlyId": "1001", "itemModeId": 9999907, "starLv": 1, "yearLevel": 57, "lv": 1, "adorned": False, "state": 0},
        {"onlyId": "1002", "itemModeId": 9999908, "starLv": 5, "yearLevel": 800, "lv": 1, "adorned": False, "state": 0},
        {"onlyId": "1003", "itemModeId": 9999909, "starLv": 0, "yearLevel": 300, "lv": 2, "adorned": True, "state": 0},
        {"onlyId": "1004", "itemModeId": 9999910, "starLv": 0, "yearLevel": 200, "lv": 1, "adorned": False, "state": 0},
    ]
    rt = pick_ring_resolve_target(rings)
    rt_none = pick_ring_resolve_target([rings[1], rings[2]])
    check(rt and rt["onlyId"] == "1004" and rt["value_key"] == [0.0, 200.0, 1.0] and rt_none is None,
          "魂环分解目标选择：排除已佩戴/高星，选最低价值 onlyId=1004；无低价值时返回 None")
    rb = {"bagLen": 2, "rings": [rings[0], rings[3]]}
    ra = {"bagLen": 1, "rings": [rings[0]]}
    rv_ok = verify_ring_decomposed(rb, ra, "1004", {"diamond": 0, "gold": 0, "coin": 0})
    rv_other = verify_ring_decomposed(rb, {"bagLen": 1, "rings": [rings[3]]}, "1004",
                                      {"diamond": 0, "gold": 0, "coin": 0})
    rv_gold = verify_ring_decomposed(rb, ra, "1004", {"diamond": 0, "gold": -1, "coin": 0})
    rv_none = verify_ring_decomposed(rb, rb, "1004", {"diamond": 0, "gold": 0, "coin": 0})
    check(rv_ok["ok"] and rv_ok["status"] == "executed"
          and (not rv_other["ok"]) and (not rv_gold["ok"]) and rv_gold["status"] == "safety_violation"
          and (not rv_none["ok"]),
          "魂环分解校验：仅目标消失+背包-1 通过；误分解其他魂环/资源减少/未分解均拒绝")

    # 8) 装备合成：读消耗→免费/仅装备材料才执行→校验；付费/货币 blocked_paid；无消耗信息 skipped_no_cost
    c_free = evaluate_compose_cost({"cost_items": [
        {"itemId": 1001, "num": 3, "name": "玄水护腕"},
        {"itemId": 1002, "num": 1, "name": "合成符"},
    ], "target_items": [{"itemId": 2001, "num": 1, "name": "玄水战甲"}], "money": {}, "paid_signals": []})
    c_paid = evaluate_compose_cost({"cost_items": [{"itemId": 1, "num": 10, "name": "钻石"}],
                                    "money": {"gold": 50}, "paid_signals": ["消耗50钻石"]})
    c_none = evaluate_compose_cost({"cost_items": [], "money": {}, "paid_signals": [], "free": False})
    c_free_flag = evaluate_compose_cost({"cost_items": [], "free": True})
    check(c_free["free"] and c_free["status"] == "free_compose"
          and (not c_paid["free"]) and c_paid["status"] == "blocked_paid"
          and (not c_none["free"]) and c_none["status"] == "skipped_no_cost"
          and c_free_flag["free"] and c_free_flag["status"] == "free_compose",
          "装备合成门禁：免费/仅装备材料放行；含钻石/付费/货币 blocked_paid；未读到消耗 skipped_no_cost")
    cb = {"bagCounts": {"1001": 5, "1002": 2, "900": 4}}
    ca = {"bagCounts": {"1001": 2, "1002": 1, "900": 4, "2001": 1}}
    cv_ok = verify_compose_result(cb, ca, cost_items=c_free["cost_items"], target_item_id=2001,
                                  resource_delta={"diamond": 0, "gold": 0, "coin": 0}, texts=["合成成功"])
    cv_mat = verify_compose_result(cb, ca, cost_items=c_free["cost_items"], target_item_id=2001,
                                   resource_delta={"diamond": 0, "gold": -3, "coin": 0}, texts=["合成成功"])
    cv_unchanged = verify_compose_result(cb, cb, cost_items=c_free["cost_items"], target_item_id=2001,
                                         resource_delta={"diamond": 0, "gold": 0, "coin": 0}, texts=[])
    cv_notarget = verify_compose_result(cb, {"bagCounts": {"1001": 2, "1002": 1, "900": 4}}, cost_items=c_free["cost_items"],
                                        target_item_id=2001, resource_delta={"diamond": 0, "gold": 0, "coin": 0},
                                        texts=["合成成功"])
    check(cv_ok["ok"] and cv_ok["status"] == "executed" and cv_ok["materials_checked"] == 2
          and (not cv_mat["ok"]) and cv_mat["status"] == "safety_violation"
          and (not cv_unchanged["ok"]) and (not cv_notarget["ok"]),
          "装备合成校验：材料按消耗扣减+产物+1 通过；资源减少 safety_violation；材料未减/产物未增拒绝")
    return ok, details
