"""钻石消费许可（Diamond Spending Permit）与消费账本。

设计目标（默认安全）：
- 总开关 `enabled` 默认关闭（False）；关闭时所有付费步骤只读/skipped，不点击任何消费按钮；
- 打开后按项目独立上限：
    auction          中枢拍卖：max_unit_price 单件最高价 / daily_budget 单日预算 / max_items 最多件数 / whitelist 物品白名单
    challenge_times  购买挑战次数：max_times_per_day 每日最多次数 / max_diamonds 每日最多钻石
    revive           付费复活：max_times_per_day 每日最多次数 / max_diamonds_once 单次上限
    fatigue          购买疲劳：max_points_per_day 每日最多点数（可选 price_per_point 预计单价）
    pay_pray         付费祈愿：max_times_per_day 每日最多次数（可选 price_per_time 预计单价）
- 每次消费前读取当前钻石余额并与本项上限/余额核对；超限立即停止并写「预算超限」；
- 消费后记录 项目/物品/单价/数量/总价/余额前/余额后 到账本并汇总进步骤结果与报告；
- 设置保存在本地 `客户端/config.json` 的 `diamond_spend_cfg`（纯标准库，不联网）。

本模块只做纯逻辑与本地配置/账本读写，不操作游戏页面。
"""
from __future__ import annotations

import copy
import datetime as _dt
import json
import os
import tempfile
from pathlib import Path

SPEND_KEYS = ("auction", "challenge_times", "revive", "fatigue", "pay_pray")
SPEND_LABELS = {
    "auction": "中枢拍卖",
    "challenge_times": "购买挑战次数",
    "revive": "付费复活",
    "fatigue": "购买疲劳",
    "pay_pray": "付费祈愿",
}
SPEND_STEP_IDS = {
    "auction": "auction_buy",
    "challenge_times": "buy_challenge_times",
    "revive": "paid_revive",
    "fatigue": "buy_fatigue",
    "pay_pray": "pay_pray",
}
CONFIG_KEY = "diamond_spend_cfg"
PERMIT_OFF_TEXT = "需开启钻石消费许可"
OVER_BUDGET_TEXT = "预算超限"

DEFAULT_SPENDING = {
    "enabled": False,
    "risk_ack": False,
    "auction": {"whitelist": [], "max_unit_price": 0, "daily_budget": 0, "max_items": 0},
    "challenge_times": {"max_times_per_day": 0, "max_diamonds": 0},
    "revive": {"max_times_per_day": 0, "max_diamonds_once": 0},
    "fatigue": {"max_points_per_day": 0, "price_per_point": 0},
    "pay_pray": {"max_times_per_day": 0, "price_per_time": 0},
    "ledger": {"date": "", "total_diamonds": 0, "entries": [], "counts": {}},
}


def today_str(now=None):
    if isinstance(now, str) and len(now) >= 10:
        return now[:10]
    if isinstance(now, _dt.datetime):
        return now.strftime("%Y-%m-%d")
    if isinstance(now, _dt.date):
        return now.strftime("%Y-%m-%d")
    return _dt.date.today().strftime("%Y-%m-%d")


def _as_int(v, lo=0):
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return lo
    return max(lo, n)


def _as_num(v, lo=0):
    try:
        n = float(v)
    except (TypeError, ValueError):
        return lo
    if n != n:  # NaN
        return lo
    return max(lo, n)


def _norm_whitelist(v):
    if isinstance(v, str):
        items = [x.strip() for x in v.replace("，", ",").split(",")]
    elif isinstance(v, (list, tuple)):
        items = [str(x).strip() for x in v]
    else:
        items = []
    out = []
    for x in items:
        if x and x not in out:
            out.append(x)
    return out[:200]


def normalize_config(raw):
    """合并默认值并规范化类型（不修改入参）。"""
    d = copy.deepcopy(DEFAULT_SPENDING)
    if not isinstance(raw, dict):
        return d
    d["enabled"] = bool(raw.get("enabled"))
    d["risk_ack"] = bool(raw.get("risk_ack"))
    a = raw.get("auction") if isinstance(raw.get("auction"), dict) else {}
    d["auction"] = {
        "whitelist": _norm_whitelist(a.get("whitelist")),
        "max_unit_price": _as_int(a.get("max_unit_price")),
        "daily_budget": _as_int(a.get("daily_budget")),
        "max_items": _as_int(a.get("max_items")),
    }
    c = raw.get("challenge_times") if isinstance(raw.get("challenge_times"), dict) else {}
    d["challenge_times"] = {
        "max_times_per_day": _as_int(c.get("max_times_per_day")),
        "max_diamonds": _as_int(c.get("max_diamonds")),
    }
    r = raw.get("revive") if isinstance(raw.get("revive"), dict) else {}
    d["revive"] = {
        "max_times_per_day": _as_int(r.get("max_times_per_day")),
        "max_diamonds_once": _as_int(r.get("max_diamonds_once")),
    }
    f = raw.get("fatigue") if isinstance(raw.get("fatigue"), dict) else {}
    d["fatigue"] = {
        "max_points_per_day": _as_int(f.get("max_points_per_day")),
        "price_per_point": _as_int(f.get("price_per_point")),
    }
    pp = raw.get("pay_pray") if isinstance(raw.get("pay_pray"), dict) else {}
    d["pay_pray"] = {
        "max_times_per_day": _as_int(pp.get("max_times_per_day")),
        "price_per_time": _as_int(pp.get("price_per_time")),
    }
    led = raw.get("ledger") if isinstance(raw.get("ledger"), dict) else {}
    entries = []
    for e in (led.get("entries") or [])[-500:]:
        if isinstance(e, dict):
            entries.append(e)
    counts = {}
    if isinstance(led.get("counts"), dict):
        for k, v in led["counts"].items():
            if k in SPEND_KEYS and isinstance(v, dict):
                counts[k] = {kk: _as_int(vv) for kk, vv in v.items() if isinstance(vv, (int, float, str))}
    d["ledger"] = {
        "date": str(led.get("date") or ""),
        "total_diamonds": _as_int(led.get("total_diamonds")),
        "entries": entries,
        "counts": counts,
    }
    return d


def reset_ledger_if_new_day(cfg, now=None):
    """跨天清空当日计数（保留当日之前的 entries 只保留在已生成报告里；账本按日重置）。"""
    c = normalize_config(cfg)
    day = today_str(now)
    if c["ledger"].get("date") != day:
        c["ledger"] = {"date": day, "total_diamonds": 0, "entries": [], "counts": {}}
    return c


def _config_path_write():
    envp = os.environ.get("REPLICA_SPENDING_PATH", "").strip()
    if envp:
        return Path(envp)
    try:
        from . import config as daily_config
        p = daily_config.config_path()
        if p:
            return Path(p)
        roots = daily_config.candidate_roots()
        if roots:
            return Path(roots[-1]) / "客户端" / "config.json"
    except Exception:
        pass
    return Path("客户端/config.json")


def load_spending(path=None, now=None):
    """读取本地配置（优先 REPLICA_SPENDING_PATH / 客户端/config.json），缺失字段用安全默认。"""
    p = Path(path) if path else _config_path_write()
    raw = {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            raw = data.get(CONFIG_KEY) or {}
    except (OSError, ValueError):
        raw = {}
    return reset_ledger_if_new_day(normalize_config(raw), now=now)


def save_spending(cfg, path=None, now=None):
    """把规范化后的 diamond_spend_cfg 写回本地 config.json（保留其它配置项）。"""
    p = Path(path) if path else _config_path_write()
    norm = reset_ledger_if_new_day(cfg, now=now)
    data = {}
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(old, dict):
            data = old
    except (OSError, ValueError):
        data = {}
    data[CONFIG_KEY] = norm
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".cfg_", suffix=".json", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
    return norm


def reset_all(path=None, now=None):
    """恢复默认（全关 + 上限清零，保留账本审计记录）。"""
    cur = load_spending(path=path, now=now)
    fresh = copy.deepcopy(DEFAULT_SPENDING)
    fresh["ledger"] = cur.get("ledger") or fresh["ledger"]
    return save_spending(fresh, path=path, now=now)


def _key_limits(cfg, key):
    c = cfg.get(key) if isinstance(cfg.get(key), dict) else {}
    ps = {k: m for k, m in c.items() if k != "whitelist"}
    if key == "auction":
        return {
            "max_unit_price": _as_int(c.get("max_unit_price")),
            "daily_budget": _as_int(c.get("daily_budget")),
            "max_items": _as_int(c.get("max_items")),
            "whitelist": _norm_whitelist(c.get("whitelist")),
        }
    return {k: _as_int(v) for k, v in (cfg.get(key) or {}).items()} if isinstance(cfg.get(key), dict) else {}


def limits_status(cfg, key):
    """返回 (configured_ok, missing_fields) 判断该项上限是否已配置完整。"""
    lim = _key_limits(cfg, key)
    missing = []
    if key == "auction":
        if not lim.get("whitelist"):
            missing.append("物品白名单")
        for k, label in (("max_unit_price", "单件最高价"), ("daily_budget", "单日预算"), ("max_items", "最多件数")):
            if (lim.get(k) or 0) <= 0:
                missing.append(label)
    elif key == "challenge_times":
        for k, label in (("max_times_per_day", "每日最多次数"), ("max_diamonds", "最多钻石")):
            if (lim.get(k) or 0) <= 0:
                missing.append(label)
    elif key == "revive":
        for k, label in (("max_times_per_day", "每日最多次数"), ("max_diamonds_once", "单次上限")):
            if (lim.get(k) or 0) <= 0:
                missing.append(label)
    elif key == "fatigue":
        if (lim.get("max_points_per_day") or 0) <= 0:
            missing.append("每日最多点数")
    elif key == "pay_pray":
        if (lim.get("max_times_per_day") or 0) <= 0:
            missing.append("每日最多次数")
    else:
        missing.append("未知项目")
    return (len(missing) == 0), missing


def _counts(cfg, key):
    c = (cfg.get("ledger") or {}).get("counts") or {}
    raw = c.get(key) if isinstance(c.get(key), dict) else {}
    return {k: _as_int(v) for k, v in raw.items()}


def spent_today(cfg, key, now=None):
    c = reset_ledger_if_new_day(cfg, now=now)
    cnt = _counts(c, key)
    return {
        "items": cnt.get("items", 0), "times": cnt.get("times", 0),
        "points": cnt.get("points", 0), "diamonds": cnt.get("diamonds", 0),
    }


def whitelist_matches(whitelist, item_name=None, item_id=None):
    wl = _norm_whitelist(whitelist)
    if not wl:
        return False
    nm = str(item_name or "").strip()
    iid = str(item_id if item_id is not None else "").strip()
    for w in wl:
        if iid and (w == iid):
            return True
        if nm and (w == nm or (len(w) >= 2 and w in nm)):
            return True
    return False


def evaluate_spend(cfg, key, *, unit_price=None, qty=1, points=1, balance=None,
                   item_name=None, item_id=None, now=None, for_dry_run=False):
    """消费前门禁：总开关 -> 上限配置 -> 白名单 -> 单件/单项上限 -> 当日累计 -> 钻石余额。

    返回 dict：{ok, status, reason, key, unit_price, qty, total, balance, remaining, over_budget}
    status 取值：ok / skipped_permit_off / blocked_limits_unset / blocked_not_whitelisted /
                blocked_budget_exceeded / blocked_insufficient_balance / blocked_price_unknown
    """
    c = reset_ledger_if_new_day(cfg, now=now)
    res = {"ok": False, "status": "", "reason": "", "key": key, "label": SPEND_LABELS.get(key, key),
           "unit_price": None, "qty": _as_int(qty, 0), "total": 0, "balance": balance,
           "over_budget": False, "limits": _key_limits(c, key), "used": spent_today(c, key, now=now)}
    if key not in SPEND_KEYS:
        res.update(status="blocked_unknown_key", reason=f"未知消费项目: {key}")
        return res
    if not c.get("enabled"):
        res.update(status="skipped_permit_off",
                   reason=f"{PERMIT_OFF_TEXT}：总开关关闭，付费步骤保持只读/跳过（未点击任何消费按钮）")
        return res
    ok_cfg, missing = limits_status(c, key)
    if not ok_cfg:
        res.update(status="blocked_limits_unset",
                   reason=f"未配置上限（缺少：{'、'.join(missing)}），按安全边界不消费")
        return res
    lim = res["limits"]
    used = res["used"]
    q = _as_int(qty, 0)
    if q <= 0:
        res.update(status="blocked_budget_exceeded", over_budget=True, reason=f"{OVER_BUDGET_TEXT}：购买数量必须 > 0")
        return res
    price = None if unit_price is None else _as_num(unit_price, 0)
    res["unit_price"] = price
    if key == "auction":
        if not whitelist_matches(lim.get("whitelist"), item_name=item_name, item_id=item_id):
            res.update(status="blocked_not_whitelisted",
                       reason=f"不在拍卖物品白名单内（item={item_name or item_id}），不购买")
            return res
        if price is None or price <= 0:
            res.update(status="blocked_price_unknown", reason="拍卖商品单价不可读（<=0），不购买")
            return res
        if price > lim["max_unit_price"]:
            res.update(status="blocked_budget_exceeded", over_budget=True,
                       reason=f"{OVER_BUDGET_TEXT}：单价 {price:.0f} > 单件最高价 {lim['max_unit_price']}")
            return res
        remain_items = lim["max_items"] - used["items"]
        remain_budget = lim["daily_budget"] - used["diamonds"]
        if remain_items <= 0:
            res.update(status="blocked_budget_exceeded", over_budget=True,
                       reason=f"{OVER_BUDGET_TEXT}：今日已购件数 {used['items']} 达到最多件数 {lim['max_items']}")
            return res
        by_budget_items = min(q, remain_items, int(remain_budget // price) if price > 0 else 0)
        if by_budget_items <= 0:
            res.update(status="blocked_budget_exceeded", over_budget=True,
                       reason=(f"{OVER_BUDGET_TEXT}：今日已花 {used['diamonds']}/{lim['daily_budget']} 钻石，"
                               f"剩余预算 {max(0, remain_budget)}，单价 {price:.0f} 无法再买"))
            return res
        total = price * q
        if balance is not None and total > float(balance):
            res.update(status="blocked_insufficient_balance",
                       reason=f"钻石余额不足：余额 {balance} < 需要 {total:.0f}")
            return res
        if by_budget_items < q:
            res.update(ok=False, status="blocked_budget_exceeded", over_budget=True,
                       qty=by_budget_items, total=price * by_budget_items,
                       reason=(f"{OVER_BUDGET_TEXT}：请求 {q} 件超过允许 {by_budget_items} 件"
                               f"（剩余件数 {remain_items} / 剩余预算 {remain_budget}）"))
            return res
        res.update(ok=True, status="ok", qty=q, total=total, remaining={
            "items": remain_items - q, "budget": remain_budget - total})
        res["reason"] = f"校验通过：{item_name or item_id} x{q} 单价 {price:.0f} 总价 {total:.0f}"
        return res
    # 其它四项
    if key == "challenge_times":
        remain_times = lim["max_times_per_day"] - used["times"]
        remain_diamonds = lim["max_diamonds"] - used["diamonds"]
        if remain_times <= 0:
            res.update(status="blocked_budget_exceeded", over_budget=True,
                       reason=f"{OVER_BUDGET_TEXT}：今日已购次数 {used['times']} 达每日最多 {lim['max_times_per_day']} 次")
            return res
        if price is None or price <= 0:
            if not for_dry_run:
                res.update(status="blocked_price_unknown", reason="购买挑战次数单价不可读，按安全边界不购买")
                return res
            price = 0
            total = 0
        else:
            total = price * q
        if q > remain_times:
            res.update(status="blocked_budget_exceeded", over_budget=True,
                       reason=f"{OVER_BUDGET_TEXT}：请求 {q} 次超过今日剩余可购 {remain_times} 次")
            return res
        if price > 0 and total > remain_diamonds:
            res.update(status="blocked_budget_exceeded", over_budget=True,
                       reason=f"{OVER_BUDGET_TEXT}：本次 {total:.0f} 钻石超过今日剩余钻石上限 {max(0, remain_diamonds)}")
            return res
        if price > 0 and balance is not None and total > float(balance):
            res.update(status="blocked_insufficient_balance", reason=f"钻石余额不足：余额 {balance} < 需要 {total:.0f}")
            return res
        res.update(ok=True, status="ok", qty=q, total=total, unit_price=price,
                   remaining={"times": remain_times - q, "diamonds": remain_diamonds - total})
        res["reason"] = f"校验通过：购买挑战次数 x{q} 总价 {total:.0f} 钻石"
        return res
    if key == "revive":
        remain_times = lim["max_times_per_day"] - used["times"]
        if remain_times <= 0:
            res.update(status="blocked_budget_exceeded", over_budget=True,
                       reason=f"{OVER_BUDGET_TEXT}：今日已复活 {used['times']} 次达每日最多 {lim['max_times_per_day']} 次")
            return res
        if price is None or price <= 0:
            if not for_dry_run:
                res.update(status="blocked_price_unknown", reason="复活钻石消耗不可读，按安全边界不复活")
                return res
            price = 0
            total = 0
        else:
            if price > lim["max_diamonds_once"]:
                res.update(status="blocked_budget_exceeded", over_budget=True,
                           reason=f"{OVER_BUDGET_TEXT}：单次复活 {price:.0f} > 单次上限 {lim['max_diamonds_once']}")
                return res
            total = price * q
        if q > remain_times:
            res.update(status="blocked_budget_exceeded", over_budget=True,
                       reason=f"{OVER_BUDGET_TEXT}：请求 {q} 次超过今日剩余复活 {remain_times} 次")
            return res
        if price > 0 and balance is not None and total > float(balance):
            res.update(status="blocked_insufficient_balance", reason=f"钻石余额不足：余额 {balance} < 需要 {total:.0f}")
            return res
        res.update(ok=True, status="ok", qty=q, total=total, unit_price=price,
                   remaining={"times": remain_times - q})
        res["reason"] = f"校验通过：付费复活 x{q} 单次 {price:.0f} 总价 {total:.0f} 钻石"
        return res
    if key == "fatigue":
        remain_points = lim["max_points_per_day"] - used["points"]
        if points > remain_points or points <= 0:
            res.update(status="blocked_budget_exceeded", over_budget=True,
                       reason=f"{OVER_BUDGET_TEXT}：请求 {points} 点超过今日剩余可购疲劳 {max(0, remain_points)} 点")
            return res
        if price is None or price <= 0:
            if not for_dry_run:
                res.update(status="blocked_price_unknown", reason="购买疲劳钻石消耗不可读，按安全边界不购买")
                return res
            price = 0
            total = 0
        else:
            total = price * q
        if price > 0 and balance is not None and total > float(balance):
            res.update(status="blocked_insufficient_balance", reason=f"钻石余额不足：余额 {balance} < 需要 {total:.0f}")
            return res
        res.update(ok=True, status="ok", qty=q, total=total, unit_price=price,
                   remaining={"points": remain_points - points})
        res["reason"] = f"校验通过：购买疲劳 {points} 点 总价 {total:.0f} 钻石"
        return res
    if key == "pay_pray":
        remain_times = lim["max_times_per_day"] - used["times"]
        if remain_times <= 0:
            res.update(status="blocked_budget_exceeded", over_budget=True,
                       reason=f"{OVER_BUDGET_TEXT}：今日付费祈愿 {used['times']} 次达每日最多 {lim['max_times_per_day']} 次")
            return res
        if q > remain_times:
            res.update(status="blocked_budget_exceeded", over_budget=True,
                       reason=f"{OVER_BUDGET_TEXT}：请求 {q} 次超过今日剩余付费祈愿 {remain_times} 次")
            return res
        if price is None or price <= 0:
            if not for_dry_run:
                res.update(status="blocked_price_unknown", reason="付费祈愿钻石消耗不可读，按安全边界不执行")
                return res
            price = 0
            total = 0
        else:
            total = price * q
        if price > 0 and balance is not None and total > float(balance):
            res.update(status="blocked_insufficient_balance", reason=f"钻石余额不足：余额 {balance} < 需要 {total:.0f}")
            return res
        res.update(ok=True, status="ok", qty=q, total=total, unit_price=price,
                   remaining={"times": remain_times - q})
        res["reason"] = f"校验通过：付费祈愿 x{q} 总价 {total:.0f} 钻石"
        return res
    res.update(status="blocked_unknown_key", reason=f"未支持消费项目: {key}")
    return res


def record_spend(cfg, key, *, item, unit_price, qty=1, total=None, balance_before=None,
                 balance_after=None, source="", now=None, points=None):
    """记录一次实际消费（更新账本并返回新配置；调用方负责 save_spending）。"""
    c = reset_ledger_if_new_day(cfg, now=now)
    if key not in SPEND_KEYS:
        return c
    q = _as_int(qty, 0)
    up = _as_num(unit_price, 0)
    tot = _as_num(total if total is not None else up * q, 0)
    day = today_str(now)
    led = c["ledger"]
    if led.get("date") != day:
        led = {"date": day, "total_diamonds": 0, "entries": [], "counts": {}}
        c["ledger"] = led
    cnt = led.setdefault("counts", {}).setdefault(key, {})
    if key in ("auction",):
        cnt["items"] = _as_int(cnt.get("items")) + q
    elif key == "fatigue":
        cnt["points"] = _as_int(cnt.get("points")) + _as_int(points if points is not None else q)
    else:
        cnt["times"] = _as_int(cnt.get("times")) + q
    cnt["diamonds"] = _as_int(cnt.get("diamonds")) + int(round(tot))
    led["total_diamonds"] = _as_int(led.get("total_diamonds")) + int(round(tot))
    entry = {
        "ts": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "key": key, "label": SPEND_LABELS.get(key, key),
        "item": str(item or ""), "unit_price": up, "qty": q, "total": tot,
        "balance_before": balance_before, "balance_after": balance_after,
        "source": source,
    }
    led.setdefault("entries", []).append(entry)
    if len(led["entries"]) > 500:
        led["entries"] = led["entries"][-500:]
    return c


def plan_for_steps(cfg, keys=None, now=None):
    """给 GUI 运行前确认/干跑展示：按当前配置列出各付费项上限与预计最大总价。"""
    c = reset_ledger_if_new_day(cfg, now=now)
    keys = list(keys or SPEND_KEYS)
    items = []
    total_max = 0
    all_known = True
    for key in keys:
        if key not in SPEND_KEYS:
            continue
        lim = _key_limits(c, key)
        used = spent_today(c, key, now=now)
        ok_cfg, missing = limits_status(c, key)
        label = SPEND_LABELS.get(key, key)
        max_spend = 0
        detail = []
        if key == "auction":
            rem_items = max(0, lim.get("max_items", 0) - used["items"])
            rem_budget = max(0, lim.get("daily_budget", 0) - used["diamonds"])
            cap_by_price = (lim.get("max_unit_price", 0) or 0) * rem_items
            max_spend = min(rem_budget, cap_by_price) if ok_cfg else 0
            detail = [f"白名单: {', '.join(lim.get('whitelist') or []) or '未配置'}",
                      f"单件最高价 ≤ {lim.get('max_unit_price', 0)}",
                      f"单日预算 ≤ {lim.get('daily_budget', 0)}（今日已花 {used['diamonds']}）",
                      f"最多件数 ≤ {lim.get('max_items', 0)}（今日已购 {used['items']}）"]
        elif key == "challenge_times":
            rem = max(0, lim.get("max_times_per_day", 0) - used["times"])
            max_spend = max(0, lim.get("max_diamonds", 0) - used["diamonds"]) if ok_cfg else 0
            detail = [f"每日最多次数 ≤ {lim.get('max_times_per_day', 0)}（今日已购 {used['times']}）",
                      f"每日最多钻石 ≤ {lim.get('max_diamonds', 0)}（今日已花 {used['diamonds']}）"]
        elif key == "revive":
            rem = max(0, lim.get("max_times_per_day", 0) - used["times"])
            max_spend = (lim.get("max_diamonds_once", 0) or 0) * rem if ok_cfg else 0
            detail = [f"每日最多次数 ≤ {lim.get('max_times_per_day', 0)}（今日已复活 {used['times']}）",
                      f"单次上限 ≤ {lim.get('max_diamonds_once', 0)}"]
        elif key == "fatigue":
            rem = max(0, lim.get("max_points_per_day", 0) - used["points"])
            pp = lim.get("price_per_point", 0) or 0
            max_spend = rem * pp if pp > 0 else None
            if max_spend is None:
                all_known = False
            detail = [f"每日最多点数 ≤ {lim.get('max_points_per_day', 0)}（今日已购 {used['points']} 点）"]
        elif key == "pay_pray":
            rem = max(0, lim.get("max_times_per_day", 0) - used["times"])
            pp = lim.get("price_per_time", 0) or 0
            max_spend = rem * pp if pp > 0 else None
            if max_spend is None:
                all_known = False
            detail = [f"每日最多次数 ≤ {lim.get('max_times_per_day', 0)}（今日已付费 {used['times']} 次）"]
        if max_spend is not None:
            total_max += int(max_spend)
        items.append({
            "key": key, "label": label, "configured": ok_cfg, "missing": missing,
            "enabled": bool(c.get("enabled")) and ok_cfg,
            "limits": lim, "used": used,
            "max_spend_diamonds": max_spend,
            "max_spend_text": (f"{int(max_spend)} 钻石" if max_spend is not None else "以游戏内显示为准"),
            "detail": detail,
            "gate_text": (PERMIT_OFF_TEXT if not c.get("enabled") else
                          (f"需配置：{'、'.join(missing)}" if not ok_cfg else "可启用（受上限约束）")),
        })
    return {
        "enabled": bool(c.get("enabled")),
        "risk_ack": bool(c.get("risk_ack")),
        "permit_text": "已开启（受上限约束）" if c.get("enabled") else PERMIT_OFF_TEXT,
        "items": items,
        "estimated_max_total_diamonds": total_max,
        "estimated_max_total_known": all_known,
        "ledger": ledger_summary(c, now=now),
    }


def ledger_summary(cfg, now=None, limit_entries=100):
    c = reset_ledger_if_new_day(cfg, now=now)
    led = c.get("ledger") or {}
    entries = led.get("entries") or []
    by_key = {}
    for k in SPEND_KEYS:
        cnt = _counts(c, k)
        by_key[k] = {"label": SPEND_LABELS.get(k, k), "diamonds": cnt.get("diamonds", 0),
                     "items": cnt.get("items", 0), "times": cnt.get("times", 0), "points": cnt.get("points", 0)}
    return {
        "date": led.get("date") or today_str(now),
        "total_diamonds": _as_int(led.get("total_diamonds")),
        "entry_count": len(entries),
        "entries": entries[-limit_entries:],
        "by_key": by_key,
    }


def step_gate_text(cfg, key):
    c = normalize_config(cfg)
    if not c.get("enabled"):
        return PERMIT_OFF_TEXT
    ok, missing = limits_status(c, key)
    if not ok:
        return f"需配置：{'、'.join(missing)}"
    return "可启用（受上限约束）"


def self_test():
    """离线自检：默认关闭、上限/白名单/预算/余额、账本、跨天与计划汇总。"""
    import tempfile
    details, ok = [], True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append("PASS " + msg)
        else:
            ok = False
            details.append("FAIL " + msg)

    d = normalize_config({})
    check(d["enabled"] is False and all(d[k].get(v, 0) == 0 for k, v, in (
        ("auction", "max_unit_price"), ("challenge_times", "max_diamonds"),
        ("revive", "max_diamonds_once"), ("fatigue", "max_points_per_day"),
        ("pay_pray", "max_times_per_day"))), "默认全关且上限为 0")
    g0 = evaluate_spend(d, "auction", unit_price=100, qty=1, item_name="金龙百锻礼包", item_id="1001")
    check((not g0["ok"]) and g0["status"] == "skipped_permit_off" and PERMIT_OFF_TEXT in g0["reason"],
          "总开关关闭 → 付费步骤 skipped 且提示「需开启钻石消费许可」")
    d_on = normalize_config({"enabled": True})
    g1 = evaluate_spend(d_on, "auction", unit_price=100, qty=1, item_name="金龙百锻礼包")
    check(g1["status"] == "blocked_limits_unset", "开启总开关但未配置上限 → blocked_limits_unset")
    cfg = normalize_config({
        "enabled": True, "risk_ack": True,
        "auction": {"whitelist": ["金龙百锻礼包", "1002"], "max_unit_price": 200, "daily_budget": 300, "max_items": 2},
        "challenge_times": {"max_times_per_day": 2, "max_diamonds": 100},
        "revive": {"max_times_per_day": 2, "max_diamonds_once": 50},
        "fatigue": {"max_points_per_day": 4, "price_per_point": 10},
        "pay_pray": {"max_times_per_day": 2, "price_per_time": 30},
    })
    a1 = evaluate_spend(cfg, "auction", unit_price=150, qty=1, balance=1000, item_name="金龙百锻礼包")
    check(a1["ok"] and a1["total"] == 150, "拍卖白名单内且单价/预算/余额满足 → 放行")
    a2 = evaluate_spend(cfg, "auction", unit_price=150, qty=1, balance=1000, item_name="未知物品")
    check(a2["status"] == "blocked_not_whitelisted", "拍卖不在白名单 → 拒绝")
    a3 = evaluate_spend(cfg, "auction", unit_price=250, qty=1, balance=1000, item_name="金龙百锻礼包")
    check(a3["status"] == "blocked_budget_exceeded" and OVER_BUDGET_TEXT in a3["reason"],
          "拍卖单价超单件最高价 → 预算超限")
    a4 = evaluate_spend(cfg, "auction", unit_price=150, qty=3, balance=1000, item_name="1002")
    check((not a4["ok"]) and a4["status"] == "blocked_budget_exceeded", "拍卖件数/预算超限 → 立即拒绝")
    a5 = evaluate_spend(cfg, "auction", unit_price=150, qty=1, balance=100, item_name="金龙百锻礼包")
    check(a5["status"] == "blocked_insufficient_balance", "钻石余额不足 → 拒绝")
    c1 = evaluate_spend(cfg, "challenge_times", unit_price=60, qty=1, balance=1000)
    check(c1["ok"] and c1["total"] == 60, "购买挑战次数 60≤100 放行")
    c2 = evaluate_spend(cfg, "challenge_times", unit_price=60, qty=2, balance=1000)
    check((not c2["ok"]) and c2["status"] == "blocked_budget_exceeded", "购买挑战次数两笔 120>100 预算超限")
    r1 = evaluate_spend(cfg, "revive", unit_price=60, qty=1, balance=1000)
    check((not r1["ok"]) and r1["status"] == "blocked_budget_exceeded", "复活单次 60>50 上限拒绝")
    r2 = evaluate_spend(cfg, "revive", unit_price=40, qty=1, balance=1000)
    check(r2["ok"], "复活 40≤50 放行")
    f1 = evaluate_spend(cfg, "fatigue", unit_price=10, qty=2, points=2, balance=1000)
    check(f1["ok"] and f1["total"] == 20, "购买疲劳 2 点放行")
    f2 = evaluate_spend(cfg, "fatigue", unit_price=10, qty=5, points=5, balance=1000)
    check((not f2["ok"]) and f2["status"] == "blocked_budget_exceeded", "购买疲劳 5>4 点预算超限")
    p1 = evaluate_spend(cfg, "pay_pray", unit_price=30, qty=1, balance=1000)
    check(p1["ok"], "付费祈愿 1 次放行")
    # 账本记录与累计上限
    day = "2026-12-18"
    cfg_l = record_spend(cfg, "auction", item="金龙百锻礼包", unit_price=150, qty=1, total=150,
                         balance_before=1000, balance_after=850, source="auction_buy", now=day)
    led = ledger_summary(cfg_l, now=day)
    check(led["total_diamonds"] == 150 and led["entries"][-1]["balance_before"] == 1000
          and led["entries"][-1]["balance_after"] == 850 and led["by_key"]["auction"]["items"] == 1,
          "消费账本记录 项目/单价/数量/总价/余额前后")
    a6 = evaluate_spend(cfg_l, "auction", unit_price=151, qty=1, balance=850, item_name="金龙百锻礼包", now=day)
    check((not a6["ok"]) and a6["status"] == "blocked_budget_exceeded", "累计 150+151>300 预算 → 超限停止")
    a7 = evaluate_spend(cfg_l, "auction", unit_price=100, qty=1, balance=850, item_name="金龙百锻礼包", now=day)
    check(a7["ok"] and a7["total"] == 100, "累计 150+100≤300 仍放行")
    day2 = "2026-12-19"
    a8 = evaluate_spend(cfg_l, "auction", unit_price=150, qty=1, balance=850, item_name="金龙百锻礼包", now=day2)
    check(a8["ok"] and spent_today(cfg_l, "auction", now=day2)["diamonds"] == 0, "跨天重置当日计数")
    plan = plan_for_steps(cfg, ["auction", "challenge_times", "revive", "fatigue", "pay_pray"], now=day)
    check(plan["estimated_max_total_diamonds"] == 300 + 100 + 100 + 40 + 60,
          "运行前计划汇总预计最大总价（拍卖 min(300,200*2)=300 等）")
    # 保存/读取/恢复默认（临时配置文件）
    with tempfile.TemporaryDirectory() as td:
        fp = Path(td) / "config.json"
        fp.write_text(json.dumps({"other": 1}), encoding="utf-8")
        saved = save_spending(cfg_l, path=fp, now=day)
        raw = json.loads(fp.read_text(encoding="utf-8"))
        check(raw.get("other") == 1 and raw.get(CONFIG_KEY, {}).get("enabled") is True,
              "保存配置保留其它键且写入 diamond_spend_cfg")
        loaded = load_spending(path=fp, now=day)
        check(loaded["enabled"] and loaded["auction"]["whitelist"] == ["金龙百锻礼包", "1002"],
              "重新读取配置一致")
        reset = reset_all(path=fp, now=day)
        check((not reset["enabled"]) and reset["auction"]["max_unit_price"] == 0
              and ledger_summary(reset, now=day)["total_diamonds"] == 150,
              "恢复默认（全关）清空上限与总开关、保留消费账本")
    return ok, details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("SPENDING_SELF_TEST", "OK" if okk else "FAIL")
