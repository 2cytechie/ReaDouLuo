"""独立「拍卖许可」（币种：游戏内「威望」prestige，不动钻石）。

规则（2026-12-18 用户补充）：
- 开放时间：每周二、四、六 20:31:00；20:30:30 预热（提前打开面板、刷新商品表、读威望余额）；
  支持提前 1 秒开抢（20:30:59）与保护期结束前 1 秒（lead_ms=1000）节奏；错过时间给出中文提示；
- 拍卖消耗「威望」，不是钻石；策略为「威望允许的情况下，尽量多拍用户在设置里勾选的道具」；
- 同一件最多 5 人抢，一口价后约 5 秒随机选一人发放；出价后跟踪是否抢到/未中；
- 设置：总开关（默认关闭）、道具清单（名称/类别勾选、每件最高威望单价、优先级排序）、
  单件最高威望、单日最大威望、最多件数、是否允许重复抢同一件、单场最大出价次数、
  出价间隔（4~16ms，默认 8ms）；
- 安全：未开启拍卖许可不执行；威望不足即停；不超过单价/单日/单场上限；不竞拍未勾选道具；
  真实购买按钮/协议坐标未校准前只读探测并标记 `skipped_ui_uncalibrated`，不盲点。
"""
from __future__ import annotations

import copy
import datetime as _dt
import json
import os
import tempfile
from pathlib import Path

CONFIG_KEY = "auction_permit_cfg"
CALIBRATION_KEY = "auction_calibration_cfg"
PERMIT_OFF_TEXT = "需开启拍卖许可"
OVER_BUDGET_TEXT = "预算超限"
CURRENCY = "prestige"
CURRENCY_LABEL = "威望"
AUCTION_WEEKDAYS = (1, 3, 5)  # 周二、周四、周六（Monday=0）
AUCTION_TIME = "20:31:00"
PREHEAT_TIME = "20:30:30"
AUCTION_GRACE_S = 600          # 开抢后 10 分钟内仍视为可参与；超过则提示已错过
MAX_BID_INTERVAL_MS = 16
MIN_BID_INTERVAL_MS = 4
DEFAULT_BID_INTERVAL_MS = 8
MAX_SESSION_BIDS = 500
MAX_ITEM_RULES = 200
AUCTION_PHASES = {
    "idle": "未到拍卖时间",
    "preheat": "预热中（提前打开面板/刷新商品表/读威望余额）",
    "ready": "等待 20:31 开抢（提前 1 秒进入抢购）",
    "open": "拍卖进行中（抢购）",
    "missed": "已错过本次拍卖开始时间",
}

DEFAULT_PERMIT = {
    "enabled": False,
    "risk_ack": False,
    "whitelist": [],          # 兼容字段：勾选道具名称/ID；新配置优先使用 items
    "items": [],              # [{item_id,name,category,enabled,max_unit_price,priority}]
    "max_unit_price": 0,      # 单件最高威望（全局默认上限）
    "daily_budget": 0,        # 单日最大威望
    "max_items": 0,           # 最多件数（单日累计）
    "allow_repeat_item": False,   # 是否允许重复抢同一件
    "max_bids_per_session": 0,    # 单场最大出价次数
    "bid_interval_ms": DEFAULT_BID_INTERVAL_MS,  # 4~16ms
    "preheat_lead_s": 30,     # 20:30:30 预热（相对 20:31:00 提前 30s）
    "max_preheat_wait_s": 7200,  # 拍卖日提前多少秒内可自动等待到预热（默认 2 小时）
    "start_early_ms": 1000,   # 20:30:59 提前 1 秒开抢
    "protect_lead_ms": 1000,  # 保护期结束前 1 秒开始尝试
    "auction_time": AUCTION_TIME,
    "preheat_time": PREHEAT_TIME,
    "ledger": {
        "date": "",
        "total_prestige": 0,
        "total_bids": 0,
        "entries": [],
        "counts": {"items": 0, "prestige": 0, "bids": 0, "wins": 0, "losses": 0},
    },
}


def _as_int(v, lo=0, hi=None):
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return lo
    if hi is not None:
        n = min(hi, n)
    return max(lo, n)


def _as_num(v, lo=0.0):
    try:
        n = float(v)
    except (TypeError, ValueError):
        return lo
    if n != n:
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
    return out[:MAX_ITEM_RULES]


def _norm_items(raw_items, default_unit=0):
    out = []
    if not isinstance(raw_items, (list, tuple)):
        return out
    for idx, it in enumerate(raw_items[:MAX_ITEM_RULES]):
        if isinstance(it, str):
            it = {"name": it}
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or it.get("item_name") or it.get("label") or "").strip()
        item_id = str(it.get("item_id", it.get("itemId", it.get("id", ""))) or "").strip()
        if not name and not item_id:
            continue
        category = str(it.get("category") or it.get("type") or "未分类").strip() or "未分类"
        unit = _as_int(it.get("max_unit_price", it.get("unit_price", default_unit)), 0)
        priority = _as_int(it.get("priority", idx + 1), 0, 999)
        enabled = it.get("enabled", True)
        if isinstance(enabled, str):
            enabled = enabled.strip().lower() not in ("0", "false", "no", "off", "")
        out.append({
            "item_id": item_id,
            "name": name or item_id,
            "category": category,
            "enabled": bool(enabled),
            "max_unit_price": unit,
            "priority": priority or (idx + 1),
        })
    return out


def normalize_config(raw):
    """合并默认值并规范化（不修改入参）。"""
    d = copy.deepcopy(DEFAULT_PERMIT)
    d["currency"] = CURRENCY
    d["currency_label"] = CURRENCY_LABEL
    if not isinstance(raw, dict):
        return d
    d["enabled"] = bool(raw.get("enabled"))
    d["risk_ack"] = bool(raw.get("risk_ack"))
    d["max_unit_price"] = _as_int(raw.get("max_unit_price", 0), 0)
    d["daily_budget"] = _as_int(raw.get("daily_budget", 0), 0)
    d["max_items"] = _as_int(raw.get("max_items", 0), 0)
    d["allow_repeat_item"] = bool(raw.get("allow_repeat_item"))
    d["max_bids_per_session"] = _as_int(raw.get("max_bids_per_session", 0), 0, MAX_SESSION_BIDS)
    d["bid_interval_ms"] = _as_int(raw.get("bid_interval_ms", DEFAULT_BID_INTERVAL_MS),
                                   MIN_BID_INTERVAL_MS, MAX_BID_INTERVAL_MS)
    d["preheat_lead_s"] = _as_int(raw.get("preheat_lead_s", 30), 0, 600)
    d["max_preheat_wait_s"] = _as_int(raw.get("max_preheat_wait_s", 7200), 0, 86400)
    d["start_early_ms"] = _as_int(raw.get("start_early_ms", 1000), 0, 10000)
    d["protect_lead_ms"] = _as_int(raw.get("protect_lead_ms", 1000), 0, 60000)
    d["auction_time"] = str(raw.get("auction_time") or AUCTION_TIME)
    d["preheat_time"] = str(raw.get("preheat_time") or PREHEAT_TIME)
    d["items"] = _norm_items(raw.get("items"), default_unit=d["max_unit_price"])
    d["whitelist"] = _norm_whitelist(raw.get("whitelist"))
    if d["items"] and not d["whitelist"]:
        d["whitelist"] = [it["name"] for it in d["items"] if it["enabled"]]
    led = raw.get("ledger") if isinstance(raw.get("ledger"), dict) else {}
    entries = []
    for e in (led.get("entries") or [])[-2000:]:
        if isinstance(e, dict):
            ee = dict(e)
            ee.setdefault("currency", CURRENCY)
            ee.setdefault("currency_label", CURRENCY_LABEL)
            ee.setdefault("outcome", "pending")
            entries.append(ee)
    counts = {}
    rc = led.get("counts") if isinstance(led.get("counts"), dict) else {}
    for k in ("items", "prestige", "bids", "wins", "losses"):
        counts[k] = _as_int(rc.get(k, 0), 0)
    d["ledger"] = {
        "date": str(led.get("date") or ""),
        "total_prestige": _as_int(led.get("total_prestige", 0), 0),
        "total_bids": _as_int(led.get("total_bids", 0), 0),
        "entries": entries,
        "counts": counts,
        "item_stats": _compute_item_stats(entries),
    }
    return d


def _compute_item_stats(entries):
    stats = {}
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        key = str(e.get("item_id") or e.get("item") or e.get("name") or "?")
        st = stats.setdefault(key, {"item": e.get("item") or e.get("name") or key,
                                    "item_id": str(e.get("item_id") or ""),
                                    "bids": 0, "won": 0, "lost": 0, "pending": 0,
                                    "total_prestige": 0})
        st["bids"] += 1
        try:
            st["total_prestige"] += int(round(float(e.get("total") or 0)))
        except (TypeError, ValueError):
            pass
        outcome = str(e.get("outcome") or "pending")
        if outcome == "won":
            st["won"] += 1
        elif outcome == "lost":
            st["lost"] += 1
        else:
            st["pending"] += 1
    return stats


def today_str(now=None):
    if isinstance(now, str) and len(now) >= 10:
        return now[:10]
    if isinstance(now, _dt.datetime):
        return now.strftime("%Y-%m-%d")
    if isinstance(now, _dt.date):
        return now.strftime("%Y-%m-%d")
    return _dt.date.today().strftime("%Y-%m-%d")


def reset_ledger_if_new_day(cfg, now=None):
    c = normalize_config(cfg)
    day = today_str(now)
    if c["ledger"].get("date") != day:
        c["ledger"] = {"date": day, "total_prestige": 0, "total_bids": 0,
                       "entries": [], "counts": {"items": 0, "prestige": 0, "bids": 0,
                                                 "wins": 0, "losses": 0},
                       "item_stats": {}}
    return c


def _config_path_write():
    envp = os.environ.get("REPLICA_AUCTION_PERMIT_PATH", "").strip()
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


def load_permit(path=None, now=None):
    p = Path(path) if path else _config_path_write()
    raw = {}
    old_auction = None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            raw = data.get(CONFIG_KEY) or {}
            dsc = data.get("diamond_spend_cfg")
            if isinstance(dsc, dict) and isinstance(dsc.get("auction"), dict):
                old_auction = dsc.get("auction")
    except (OSError, ValueError):
        raw = {}
    if not raw and old_auction:
        # 安全迁移旧钻石许可里的拍卖白名单/上限到独立拍卖许可；总开关强制关闭、需重新确认风险
        raw = {
            "enabled": False, "risk_ack": False,
            "whitelist": old_auction.get("whitelist") or [],
            "max_unit_price": old_auction.get("max_unit_price", 0),
            "daily_budget": old_auction.get("daily_budget", 0),
            "max_items": old_auction.get("max_items", 0),
        }
    return reset_ledger_if_new_day(normalize_config(raw), now=now)


def save_permit(cfg, path=None, now=None):
    p = Path(path) if path else _config_path_write()
    norm = reset_ledger_if_new_day(cfg, now=now)
    data = {}
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(old, dict):
            data = old
    except (OSError, ValueError):
        data = {}
    # ledger 里的 item_stats 是派生视图，不必落盘
    to_save = copy.deepcopy(norm)
    to_save["ledger"].pop("item_stats", None)
    data[CONFIG_KEY] = to_save
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".auc_", suffix=".json", dir=str(p.parent))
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
    cur = load_permit(path=path, now=now)
    fresh = copy.deepcopy(DEFAULT_PERMIT)
    fresh["ledger"] = cur.get("ledger") or fresh["ledger"]
    return save_permit(fresh, path=path, now=now)


# ────────────────────────── 明晚活动校准配置（未校准项如实标注） ──────────────────────────

DEFAULT_CALIBRATION = {
    "calibrated": False,
    "items_catalog": [],          # 真实道具清单快照（只读探测写入）
    "items_refreshed_at": "",
    "prestige_field": "",         # 实际威望字段路径（运行时探测确认后写入）
    "prestige_balance_sample": None,
    "goods_sample": [],           # 真实商品样例（只读探测）
    "auction_panel_open": {"x": 0, "y": 0, "note": "更多设置 → 中枢拍卖 面板入口"},
    "goods_list": {"x": 0, "y": 0, "row_height": 0, "columns": 1,
                   "note": "商品列表区域/行高（用于定位逐个道具）"},
    "buyout_button": {"x": 0, "y": 0, "note": "一口价按钮坐标"},
    "confirm_button": {"x": 0, "y": 0, "note": "确认弹窗按钮坐标"},
    "refresh_button": {"x": 0, "y": 0, "note": "刷新商品表按钮坐标"},
    "calibrated_fields": [],
    "uncalibrated_fields": ["items_catalog", "auction_panel_open", "goods_list",
                            "buyout_button", "confirm_button", "refresh_button"],
    "note": "道具清单/列表位置/一口价按钮/确认弹窗坐标需在拍卖活动开启后实机只读探测并校准；未校准前不盲点购买",
}


def load_calibration(path=None):
    p = Path(path) if path else _config_path_write()
    d = copy.deepcopy(DEFAULT_CALIBRATION)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get(CALIBRATION_KEY), dict):
            raw = data[CALIBRATION_KEY]
            for k in ("calibrated", "items_catalog", "items_refreshed_at", "prestige_field",
                      "prestige_balance_sample", "goods_sample", "calibrated_fields",
                      "uncalibrated_fields", "note"):
                if k in raw:
                    d[k] = raw[k]
            for k in ("auction_panel_open", "goods_list", "buyout_button", "confirm_button",
                      "refresh_button"):
                if isinstance(raw.get(k), dict):
                    d[k] = {**d[k], **raw[k]}
    except (OSError, ValueError):
        pass
    return d


def save_calibration(cal, path=None):
    p = Path(path) if path else _config_path_write()
    cur = load_calibration(path=p)
    merged = {**cur, **(cal or {})}
    data = {}
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(old, dict):
            data = old
    except (OSError, ValueError):
        data = {}
    data[CALIBRATION_KEY] = merged
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".auc_cal_", suffix=".json", dir=str(p.parent))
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
    return merged


def calibration_status(cal=None):
    """返回 (可真实点按?, 未校准字段列表)。"""
    c = cal if isinstance(cal, dict) else load_calibration()
    missing = []
    if not c.get("calibrated"):
        missing.append("总校准开关 calibrated")
    if not c.get("items_catalog"):
        missing.append("真实道具清单 items_catalog")
    if not c.get("prestige_field"):
        missing.append("威望字段 prestige_field")
    for key, label in (("buyout_button", "一口价按钮坐标"), ("confirm_button", "确认弹窗按钮坐标"),
                       ("goods_list", "商品列表位置")):
        v = c.get(key) or {}
        if not (isinstance(v, dict) and (int(v.get("x") or 0) > 0 or int(v.get("width") or 0) > 0)):
            missing.append(label)
    return (len(missing) == 0), missing


def limits_status(cfg):
    """返回 (configured_ok, missing_fields)。"""
    c = normalize_config(cfg)
    missing = []
    has_items = bool(c["whitelist"]) or any(it["enabled"] for it in c["items"])
    if not has_items:
        missing.append("勾选道具（道具清单/白名单）")
    for key, label in (("max_unit_price", "单件最高威望"),
                       ("daily_budget", "单日最大威望"),
                       ("max_items", "最多件数"),
                       ("max_bids_per_session", "单场最大出价次数")):
        if (c.get(key) or 0) <= 0:
            missing.append(label)
    return (len(missing) == 0), missing


def effective_item_rules(cfg):
    """按优先级排序并合并每件最高威望：返回 [{key,name,item_id,category,enabled,priority,max_unit_price}]。"""
    c = normalize_config(cfg)
    rules = []
    if c["items"]:
        for idx, it in enumerate(sorted(c["items"], key=lambda x: (x.get("priority") or 999, x["name"]))):
            unit = it.get("max_unit_price") or c["max_unit_price"]
            rules.append({"key": it["item_id"] or it["name"], "name": it["name"],
                          "item_id": it["item_id"], "category": it["category"],
                          "enabled": bool(it["enabled"]), "priority": it["priority"] or idx + 1,
                          "max_unit_price": unit})
    else:
        for idx, w in enumerate(c["whitelist"]):
            rules.append({"key": w, "name": w, "item_id": "", "category": "未分类",
                          "enabled": True, "priority": idx + 1,
                          "max_unit_price": c["max_unit_price"]})
    return rules


def find_item_rule(cfg, item_name=None, item_id=None):
    nm = str(item_name or "").strip()
    iid = str(item_id if item_id is not None else "").strip()
    for r in effective_item_rules(cfg):
        if iid and r["item_id"] and (r["item_id"] == iid):
            return r
        if nm and r["name"] and (r["name"] == nm or (len(r["name"]) >= 2 and r["name"] in nm)
                                 or (len(nm) >= 2 and nm in r["name"])):
            return r
        if iid and r["name"] == iid:
            return r
    return None


def is_item_selected(cfg, item_name=None, item_id=None):
    r = find_item_rule(cfg, item_name, item_id)
    return bool(r and r.get("enabled"))


def _counts(cfg):
    c = (cfg.get("ledger") or {}).get("counts") or {}
    return {k: _as_int(c.get(k, 0), 0) for k in ("items", "prestige", "bids", "wins", "losses")}


def spent_today(cfg, now=None):
    c = reset_ledger_if_new_day(cfg, now=now)
    cnt = _counts(c)
    return {"items": cnt["items"], "prestige": cnt["prestige"], "bids": cnt["bids"],
            "wins": cnt["wins"], "losses": cnt["losses"]}


def evaluate_spend(cfg, *, unit_price=None, qty=1, balance=None, item_name=None, item_id=None,
                   now=None, for_dry_run=False, session_bids=0, session_item_bids=0):
    """拍卖出价前门禁（币种：威望）。

    返回 {ok, status, reason, currency, currency_label, unit_price, qty, total, balance, ...}
    status: ok / skipped_permit_off / blocked_limits_unset / blocked_not_selected /
            blocked_repeat_item / blocked_price_unknown / blocked_budget_exceeded /
            blocked_insufficient_balance / blocked_session_limit
    """
    c = reset_ledger_if_new_day(cfg, now=now)
    res = {"ok": False, "status": "", "reason": "", "key": "auction",
           "label": "中枢拍卖", "currency": CURRENCY, "currency_label": CURRENCY_LABEL,
           "unit_price": None, "qty": _as_int(qty, 0), "total": 0, "balance": balance,
           "over_budget": False, "item_name": item_name or "", "item_id": item_id or ""}
    if not c.get("enabled"):
        res.update(status="skipped_permit_off",
                   reason=f"{PERMIT_OFF_TEXT}：总开关关闭，拍卖保持只读/跳过（未点击任何竞拍/一口价按钮）")
        return res
    ok_cfg, missing = limits_status(c)
    if not ok_cfg:
        res.update(status="blocked_limits_unset",
                   reason=f"拍卖许可未配置完整（缺少：{'、'.join(missing)}），按安全边界不竞拍")
        return res
    rule = find_item_rule(c, item_name=item_name, item_id=item_id)
    if not rule or not rule.get("enabled"):
        res.update(status="blocked_not_selected",
                   reason=f"道具「{item_name or item_id}」未在拍卖设置中勾选，不竞拍")
        return res
    if not c.get("allow_repeat_item") and _as_int(session_item_bids, 0) > 0:
        res.update(status="blocked_repeat_item",
                   reason=f"未允许重复抢同一件：本场已对「{item_name or item_id}」出价过 {session_item_bids} 次，不重复出价")
        return res
    q = _as_int(qty, 0)
    if q <= 0:
        res.update(status="blocked_budget_exceeded", over_budget=True,
                   reason=f"{OVER_BUDGET_TEXT}：出价数量必须 > 0")
        return res
    price = None if unit_price is None else _as_num(unit_price, 0)
    res["unit_price"] = price
    if price is None or price <= 0:
        res.update(status="blocked_price_unknown",
                   reason=f"道具「{item_name or item_id}」威望价格不可读（<=0），按安全边界不竞拍")
        return res
    item_cap = rule.get("max_unit_price") or c["max_unit_price"]
    if price > item_cap:
        res.update(status="blocked_budget_exceeded", over_budget=True,
                   reason=f"{OVER_BUDGET_TEXT}：单价 {price:.0f} 威望 > 该道具最高威望单价 {item_cap}")
        return res
    used = spent_today(c, now=now)
    remain_items = c["max_items"] - used["items"]
    remain_budget = c["daily_budget"] - used["prestige"]
    remain_session_bids = c["max_bids_per_session"] - _as_int(session_bids, 0)
    if remain_session_bids <= 0:
        res.update(status="blocked_session_limit", over_budget=True,
                   reason=f"{OVER_BUDGET_TEXT}：本场出价次数已达上限 {c['max_bids_per_session']}")
        return res
    if remain_items <= 0:
        res.update(status="blocked_budget_exceeded", over_budget=True,
                   reason=f"{OVER_BUDGET_TEXT}：今日已成功拍得/出价件数 {used['items']} 达到最多件数 {c['max_items']}")
        return res
    total = price * q
    if remain_budget < total:
        res.update(status="blocked_budget_exceeded", over_budget=True,
                   reason=(f"{OVER_BUDGET_TEXT}：今日已出价 {used['prestige']}/{c['daily_budget']} 威望，"
                           f"剩余预算 {max(0, remain_budget)} 威望，本次需要 {total:.0f} 威望"))
        return res
    if balance is not None and total > float(balance):
        res.update(status="blocked_insufficient_balance",
                   reason=f"威望余额不足：余额 {balance} < 需要 {total:.0f} 威望（停止竞拍）")
        return res
    res.update(ok=True, status="ok", qty=q, total=total,
               remaining={"items": remain_items - q, "budget": remain_budget - total,
                          "session_bids": remain_session_bids - q},
               limits={"max_unit_price": c["max_unit_price"], "daily_budget": c["daily_budget"],
                       "max_items": c["max_items"], "max_bids_per_session": c["max_bids_per_session"],
                       "item_max_unit_price": item_cap, "allow_repeat_item": c["allow_repeat_item"]})
    res["reason"] = f"校验通过：{item_name or item_id} 单价 {price:.0f} 威望 x{q} 共 {total:.0f} 威望"
    return res


def record_bid(cfg, *, item, item_id="", unit_price, qty=1, total=None, balance_before=None,
               balance_after=None, source="auction_buy", now=None, session_id="",
               bid_seq=None, outcome="pending", ts=None):
    """记录一次出价（币种：威望）到账本；返回新配置（调用方负责 save_permit）。"""
    c = reset_ledger_if_new_day(cfg, now=now)
    q = _as_int(qty, 0)
    up = _as_num(unit_price, 0)
    tot = _as_num(total if total is not None else up * q, 0)
    day = today_str(now)
    led = c["ledger"]
    if led.get("date") != day:
        led = {"date": day, "total_prestige": 0, "total_bids": 0, "entries": [],
               "counts": {"items": 0, "prestige": 0, "bids": 0, "wins": 0, "losses": 0}}
        c["ledger"] = led
    entry = {
        "ts": ts or _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
        "key": "auction", "label": "中枢拍卖", "currency": CURRENCY,
        "currency_label": CURRENCY_LABEL, "item": str(item or ""),
        "item_id": str(item_id or ""), "unit_price": up, "qty": q, "total": tot,
        "balance_before": balance_before, "balance_after": balance_after,
        "source": source, "session_id": session_id,
        "bid_seq": int(bid_seq) if bid_seq is not None else len(led.get("entries") or []) + 1,
        "outcome": outcome or "pending", "settled_at": None,
    }
    led.setdefault("entries", []).append(entry)
    if len(led["entries"]) > 2000:
        led["entries"] = led["entries"][-2000:]
    cnt = led.setdefault("counts", {})
    cnt["bids"] = _as_int(cnt.get("bids", 0), 0) + q
    cnt["prestige"] = _as_int(cnt.get("prestige", 0), 0) + int(round(tot))
    led["total_prestige"] = _as_int(led.get("total_prestige", 0), 0) + int(round(tot))
    led["total_bids"] = _as_int(led.get("total_bids", 0), 0) + q
    if outcome == "won":
        cnt["wins"] = _as_int(cnt.get("wins", 0), 0) + 1
        cnt["items"] = _as_int(cnt.get("items", 0), 0) + q
    elif outcome == "lost":
        cnt["losses"] = _as_int(cnt.get("losses", 0), 0) + 1
    c["ledger"]["item_stats"] = _compute_item_stats(led.get("entries") or [])
    return c


def record_outcome(cfg, entry_index=None, outcome="won", balance_after=None, now=None,
                   session_id=None, item=None):
    """更新出价结果（won/lost/unknown）；可按 entry_index 或 session_id/item 定位。"""
    c = reset_ledger_if_new_day(cfg, now=now)
    led = c["ledger"]
    entries = led.get("entries") or []
    target = None
    if entry_index is not None and 0 <= int(entry_index) < len(entries):
        target = entries[int(entry_index)]
    else:
        for e in reversed(entries):
            if e.get("outcome") == "pending" and (session_id is None or e.get("session_id") == session_id) \
                    and (item is None or e.get("item") == item):
                target = e
                break
    if target is None:
        return c
    old = str(target.get("outcome") or "pending")
    if old == outcome:
        return c
    target["outcome"] = outcome
    target["settled_at"] = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if balance_after is not None:
        target["balance_after"] = balance_after
    cnt = led.setdefault("counts", {})
    if old == "won":
        cnt["wins"] = max(0, _as_int(cnt.get("wins", 0), 0) - 1)
        cnt["items"] = max(0, _as_int(cnt.get("items", 0), 0) - int(target.get("qty") or 1))
    elif old == "lost":
        cnt["losses"] = max(0, _as_int(cnt.get("losses", 0), 0) - 1)
    if outcome == "won":
        cnt["wins"] = _as_int(cnt.get("wins", 0), 0) + 1
        cnt["items"] = _as_int(cnt.get("items", 0), 0) + int(target.get("qty") or 1)
    elif outcome == "lost":
        cnt["losses"] = _as_int(cnt.get("losses", 0), 0) + 1
    c["ledger"]["item_stats"] = _compute_item_stats(entries)
    return c


def ledger_summary(cfg, now=None, limit_entries=100):
    c = reset_ledger_if_new_day(cfg, now=now)
    led = c.get("ledger") or {}
    entries = led.get("entries") or []
    return {
        "date": led.get("date") or today_str(now),
        "currency": CURRENCY, "currency_label": CURRENCY_LABEL,
        "total_prestige": _as_int(led.get("total_prestige", 0), 0),
        "total_bids": _as_int(led.get("total_bids", 0), 0),
        "entry_count": len(entries),
        "entries": entries[-limit_entries:],
        "counts": _counts(c),
        "item_stats": _compute_item_stats(entries),
        "item_stats_list": sorted(_compute_item_stats(entries).values(),
                                  key=lambda x: (-x["bids"], x["item"])),
    }


def plan_summary(cfg, now=None):
    c = reset_ledger_if_new_day(cfg, now=now)
    ok_cfg, missing = limits_status(c)
    used = spent_today(c, now=now)
    rem_items = max(0, c["max_items"] - used["items"])
    rem_budget = max(0, c["daily_budget"] - used["prestige"])
    cap_by_price = c["max_unit_price"] * rem_items
    max_spend = min(rem_budget, cap_by_price) if ok_cfg else 0
    rules = effective_item_rules(c)
    return {
        "key": "auction", "label": "中枢拍卖", "currency": CURRENCY,
        "currency_label": CURRENCY_LABEL, "enabled": bool(c.get("enabled")) and ok_cfg,
        "configured": ok_cfg, "missing": missing,
        "permit_text": "已开启（受威望上限约束）" if c.get("enabled") else PERMIT_OFF_TEXT,
        "gate_text": (PERMIT_OFF_TEXT if not c.get("enabled") else
                      (f"需配置：{'、'.join(missing)}" if not ok_cfg else "可启用（受威望上限约束）")),
        "limits": {"max_unit_price": c["max_unit_price"], "daily_budget": c["daily_budget"],
                   "max_items": c["max_items"], "max_bids_per_session": c["max_bids_per_session"],
                   "allow_repeat_item": c["allow_repeat_item"], "bid_interval_ms": c["bid_interval_ms"]},
        "used": used,
        "items": rules,
        "selected_items": [r for r in rules if r["enabled"]],
        "max_spend_prestige": int(max_spend),
        "max_spend_text": f"{int(max_spend)} 威望" if ok_cfg else "需先配置上限",
        "detail": [f"已勾选道具 {sum(1 for r in rules if r['enabled'])} 件",
                   f"单件最高威望 ≤ {c['max_unit_price']}",
                   f"单日最大威望 ≤ {c['daily_budget']}（今日已出价 {used['prestige']} 威望）",
                   f"最多件数 ≤ {c['max_items']}（今日已得 {used['items']} 件）",
                   f"单场最大出价次数 ≤ {c['max_bids_per_session']}",
                   f"是否允许重复抢同一件：{'是' if c['allow_repeat_item'] else '否'}",
                   f"出价间隔 {c['bid_interval_ms']}ms（4~16ms）"],
        "session": {"weekdays": list(AUCTION_WEEKDAYS),
                    "auction_time": c["auction_time"], "preheat_time": c["preheat_time"],
                    "start_early_ms": c["start_early_ms"], "protect_lead_ms": c["protect_lead_ms"],
                    "phase": auction_phase(now, c)["phase"],
                    "phase_text": auction_phase(now, c)["phase_text"],
                    "message": auction_phase(now, c)["message"],
                    "next": auction_phase(now, c)["next"]},
        "ledger": ledger_summary(c, now=now),
    }


# ────────────────────────── 拍卖时间/阶段（周二/四/六 20:31） ──────────────────────────

def _parse_hms(s, default=(20, 31, 0)):
    try:
        parts = [int(x) for x in str(s).split(":")]
        if len(parts) == 2:
            parts.append(0)
        if len(parts) == 3:
            return parts[0], parts[1], parts[2]
    except (TypeError, ValueError):
        pass
    return default


def auction_session_times(day, cfg=None):
    """给定日期，返回该日拍卖关键时间（若非拍卖日返回 None）。"""
    c = normalize_layout_like(cfg)
    d = day if isinstance(day, _dt.date) else _dt.date.today()
    if isinstance(day, _dt.datetime):
        d = day.date()
    if d.weekday() not in AUCTION_WEEKDAYS:
        return None
    ah, am, asec = _parse_hms(c.get("auction_time", AUCTION_TIME), (20, 31, 0))
    start = _dt.datetime(d.year, d.month, d.day, ah, am, asec)
    early = start - _dt.timedelta(milliseconds=_as_int(c.get("start_early_ms", 1000), 0))
    preheat = start - _dt.timedelta(seconds=_as_int(c.get("preheat_lead_s", 30), 0))
    return {"date": d.isoformat(), "preheat_at": preheat, "start_at": start,
            "early_start_at": early, "grace_until": start + _dt.timedelta(seconds=AUCTION_GRACE_S)}


def normalize_layout_like(cfg):
    if cfg is None:
        return normalize_config({})
    return normalize_config(cfg) if not isinstance(cfg, dict) or "auction_time" not in cfg else cfg


def auction_phase(now=None, cfg=None):
    """判断当前处于拍卖哪个阶段，并给出下次拍卖/错过提示。"""
    c = normalize_config(cfg) if isinstance(cfg, dict) else normalize_config({})
    if now is None:
        now = _dt.datetime.now()
    if isinstance(now, str):
        try:
            now = _dt.datetime.strptime(now[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            now = _dt.datetime.fromisoformat(now)
    if isinstance(now, _dt.date) and not isinstance(now, _dt.datetime):
        now = _dt.datetime(now.year, now.month, now.day, 20, 31, 0)
    # 找到今天/最近一次拍卖
    today = auction_session_times(now.date(), c)
    phase = "idle"
    message = ""
    session = None
    if today:
        if now < today["preheat_at"]:
            phase = "idle"
            message = (f"等待预热：{today['preheat_at'].strftime('%H:%M:%S')} 预热，"
                       f"{today['early_start_at'].strftime('%H:%M:%S')} 提前 1 秒开抢（正式 {today['start_at'].strftime('%H:%M:%S')}）")
            session = today
        elif now < today["early_start_at"]:
            phase = "preheat"
            message = (f"预热中：提前打开拍卖面板、刷新商品表、读取威望余额；"
                       f"{today['early_start_at'].strftime('%H:%M:%S')} 开始抢购")
            session = today
        elif now < today["start_at"]:
            phase = "ready"
            message = f"提前 1 秒抢购窗口：{today['early_start_at'].strftime('%H:%M:%S')} 起可开始出价"
            session = today
        elif now <= today["grace_until"]:
            phase = "open"
            message = f"拍卖进行中（{today['start_at'].strftime('%H:%M:%S')} 开抢），按勾选道具与威望上限出价"
            session = today
        else:
            phase = "missed"
            session = None
            message = (f"已错过今日拍卖开始时间 {today['start_at'].strftime('%H:%M:%S')}；"
                       f"下次拍卖：{_next_session(now, c)['start_at'].strftime('%Y-%m-%d %H:%M:%S')}（周二/四/六）")
    else:
        nxt = _next_session(now, c)
        phase = "idle"
        message = (f"今日非拍卖日（仅周二/周四/周六）；下次预热 {nxt['preheat_at'].strftime('%Y-%m-%d %H:%M:%S')}，"
                   f"开抢 {nxt['start_at'].strftime('%Y-%m-%d %H:%M:%S')}")
    nxt = session or _next_session(now, c)
    return {
        "phase": phase, "phase_text": AUCTION_PHASES.get(phase, phase), "message": message,
        "now": now.strftime("%Y-%m-%d %H:%M:%S %A"),
        "current_session": {k: v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, _dt.datetime) else v
                            for k, v in (today or {}).items()} if today else None,
        "next": {k: v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, _dt.datetime) else v
                 for k, v in nxt.items()},
        "next_start_ts": nxt["start_at"].timestamp(),
        "next_preheat_ts": nxt["preheat_at"].timestamp(),
        "seconds_to_preheat": max(0.0, (nxt["preheat_at"] - now).total_seconds()),
        "seconds_to_start": max(0.0, (nxt["early_start_at"] - now).total_seconds()),
        "missed": phase == "missed",
        "weekdays": list(AUCTION_WEEKDAYS), "weekday_text": "每周二、四、六 20:31:00",
    }


def plan_timer(now=None, cfg=None, max_preheat_wait_s=7200):
    """纯逻辑定时计划：返回 {action, wait_s, reason, phase, next_start_ts, ...}。

    action 取值：
      - wait_preheat：今天拍卖日且距 20:30:30 预热在 max_preheat_wait_s 内 → 等待到预热；
      - preheat_then_bid：已过预热（或提前窗口）→ 预热后等到 20:30:59（提前 1 秒）开抢；
      - bid：已进入抢购窗口（提前 1 秒 ~ 开拍后 10 分钟）；
      - missed：今日开拍时间已过（给出错过提示与下次时间）；
      - skip_out_of_window：非拍卖日或距预热太久 / 已错过；不等待。
    """
    c = normalize_config(cfg) if isinstance(cfg, dict) else normalize_config({})
    if now is None:
        now = _dt.datetime.now()
    if isinstance(now, str):
        try:
            now = _dt.datetime.strptime(now[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            now = _dt.datetime.fromisoformat(now)
    if isinstance(now, _dt.date) and not isinstance(now, _dt.datetime):
        now = _dt.datetime(now.year, now.month, now.day, 20, 31, 0)
    today = auction_session_times(now.date(), c)
    nxt = today or _next_session(now, c)
    base = {"phase": "", "action": "", "wait_s": 0.0, "reason": "",
            "next_preheat_ts": nxt["preheat_at"].timestamp(),
            "next_early_start_ts": nxt["early_start_at"].timestamp(),
            "next_start_ts": nxt["start_at"].timestamp(),
            "next": {k: v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, _dt.datetime) else v
                     for k, v in nxt.items()}}
    if today:
        now_ts = now.timestamp()
        if today["preheat_at"] <= now < today["early_start_at"]:
            wait = max(0.0, today["early_start_at"].timestamp() - now_ts)
            return {**base, "phase": "preheat", "action": "preheat_then_bid", "wait_s": wait,
                    "reason": (f"预热中：提前打开拍卖面板/刷新商品表/读威望余额，"
                               f"{today['early_start_at'].strftime('%H:%M:%S')} 开抢")}
        if today["early_start_at"] <= now <= today["grace_until"]:
            return {**base, "phase": "open", "action": "bid", "wait_s": 0.0,
                    "reason": f"拍卖进行中（{today['start_at'].strftime('%H:%M:%S')} 开抢），立即按勾选道具出价"}
        if now < today["preheat_at"]:
            wait = (today["preheat_at"] - now).total_seconds()
            if wait <= float(max_preheat_wait_s):
                return {**base, "phase": "idle", "action": "wait_preheat", "wait_s": wait,
                        "reason": (f"等待 {today['preheat_at'].strftime('%H:%M:%S')} 预热"
                                   f"（还需 {int(wait)} 秒），20:30:59 提前 1 秒开抢")}
            return {**base, "phase": "idle", "action": "skip_out_of_window", "wait_s": 0.0,
                    "reason": (f"距离今日预热 {today['preheat_at'].strftime('%H:%M:%S')} 还有 {int(wait)} 秒，"
                               f"超过自动等待上限 {int(max_preheat_wait_s)} 秒；不等待，"
                               f"请在 20:30 前后再运行（下次开抢 {today['start_at'].strftime('%Y-%m-%d %H:%M:%S')}）")}
        if now > today["grace_until"]:
            n2 = _next_session(now + _dt.timedelta(seconds=1), c)
            return {**base, "phase": "missed", "action": "missed", "wait_s": 0.0,
                    "next": {k: v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, _dt.datetime) else v
                             for k, v in n2.items()},
                    "next_start_ts": n2["start_at"].timestamp(),
                    "next_preheat_ts": n2["preheat_at"].timestamp(),
                    "next_early_start_ts": n2["early_start_at"].timestamp(),
                    "reason": (f"已错过今日拍卖开始时间 {today['start_at'].strftime('%H:%M:%S')}；"
                               f"下次拍卖 {n2['preheat_at'].strftime('%Y-%m-%d %H:%M:%S')} 预热 / "
                               f"{n2['start_at'].strftime('%Y-%m-%d %H:%M:%S')} 开抢（周二/四/六）")}
    return {**base, "phase": "idle", "action": "skip_out_of_window", "wait_s": 0.0,
            "reason": (f"当前不在拍卖开放时间（仅每周二/四/六 20:31，20:30:30 预热）；"
                       f"下次预热 {nxt['preheat_at'].strftime('%Y-%m-%d %H:%M:%S')}，"
                       f"开抢 {nxt['start_at'].strftime('%Y-%m-%d %H:%M:%S')}")}


def _next_session(now, cfg=None):
    c = normalize_config(cfg) if isinstance(cfg, dict) else normalize_config({})
    d = now.date() if isinstance(now, _dt.datetime) else now
    for add in range(0, 8):
        day = d + _dt.timedelta(days=add)
        st = auction_session_times(day, c)
        if st and st["grace_until"] >= now:
            return st
    return auction_session_times(d + _dt.timedelta(days=7), c)


# ────────────────────────── 抢购选择/出价计划（纯逻辑，供执行与自检） ──────────────────────────

def select_bid_candidates(goods, cfg, balance, now=None, session_bids=0, session_item_counts=None):
    """从实时商品列表中按优先级/勾选/价格/威望余额筛选可出价候选（只读计算）。"""
    c = normalize_config(cfg)
    rules = [r for r in effective_item_rules(c) if r["enabled"]]
    rules.sort(key=lambda r: (r.get("priority") or 999, r["name"]))
    session_item_counts = session_item_counts or {}
    approved, rejected = [], []
    work = c
    bids_left = max(0, c["max_bids_per_session"] - _as_int(session_bids, 0))
    if bids_left <= 0:
        return {"candidates": [], "rejected": [], "planned_items": 0,
                "estimated_total_prestige": 0, "session_bids": session_bids,
                "stop_reason": f"{OVER_BUDGET_TEXT}：本场出价次数已达上限 {c['max_bids_per_session']}"}
    stop_reason = ""
    for rule in rules:
        if bids_left <= 0:
            break
        # 找该规则对应的实时商品（可能同件多个，按价格升序）
        matches = []
        for g in goods or []:
            if not is_item_selected({"items": c["items"], "whitelist": c["whitelist"],
                                     "max_unit_price": c["max_unit_price"]}, g.get("name"), g.get("itemId")):
                continue
            if not _good_matches_rule(rule, g):
                continue
            matches.append(g)
        if not matches:
            rejected.append({"item": rule["name"], "reason": "实时列表中未找到该道具"})
            continue
        key = rule["key"]
        for g in sorted(matches, key=lambda x: float(x.get("unit_price") or 0)):
            if bids_left <= 0:
                break
            name = g.get("name") or rule["name"]
            iid = str(g.get("itemId") or g.get("goodsId") or "")
            price = float(g.get("unit_price") or 0)
            bind_end = g.get("bindEndType")
            if bind_end is not None and int(bind_end) != 0:
                rejected.append({"item": name, "unit_price": price, "reason": "保护期/不可一口价 (bindEndType!=0)"})
                continue
            gate = evaluate_spend(work, unit_price=price, qty=1, balance=balance,
                                  item_name=name, item_id=iid or rule.get("item_id") or rule["name"],
                                  now=now, session_bids=session_bids + len(approved),
                                  session_item_bids=session_item_counts.get(key, 0)
                                  + sum(1 for x in approved if x.get("rule_key") == key))
            if not gate.get("ok"):
                rejected.append({"item": name, "unit_price": price, "reason": gate.get("reason"),
                                 "status": gate.get("status")})
                if gate.get("status") == "blocked_insufficient_balance":
                    stop_reason = gate.get("reason")
                    break
                if gate.get("status") in ("blocked_session_limit", "blocked_budget_exceeded"):
                    stop_reason = gate.get("reason")
                    if not c.get("allow_repeat_item") or len(approved) >= 1:
                        # 预算/单场上限：全局停止；重复拦截只跳过该道具继续其它道具
                        if gate.get("status") == "blocked_session_limit":
                            break
                        if "今日已出价" in str(gate.get("reason")) or "今日已成功" in str(gate.get("reason")):
                            break
                continue
            item = {"rule_key": key, "goodsId": g.get("goodsId"), "itemId": iid or rule.get("item_id", ""),
                    "name": name, "category": rule.get("category", "未分类"),
                    "unit_price": price, "qty": 1, "total": gate.get("total", price),
                    "bindEndType": bind_end, "endTime": g.get("endTime"),
                    "leftMs": g.get("leftMs"), "priority": rule.get("priority")}
            approved.append(item)
            work = record_bid(work, item=name, item_id=iid or rule.get("item_id", ""),
                              unit_price=price, qty=1, total=gate.get("total", price),
                              balance_before=balance, balance_after=None, source="plan",
                              now=now, session_id="plan")
            if not c.get("allow_repeat_item"):
                break
            if not c.get("allow_repeat_item") or sum(1 for x in approved if x.get("rule_key") == key) >= 1:
                break
        if stop_reason:
            break
    total = sum(float(x["total"]) for x in approved)
    return {"candidates": approved, "rejected": rejected[:50], "planned_items": len(approved),
            "estimated_total_prestige": int(round(total)), "estimated_total_diamonds": 0,
            "currency": CURRENCY, "currency_label": CURRENCY_LABEL,
            "session_bids": _as_int(session_bids, 0) + len(approved),
            "stop_reason": stop_reason}


def _good_matches_rule(rule, good):
    nm = str(good.get("name") or "").strip()
    iid = str(good.get("itemId") or good.get("goodsId") or "").strip()
    if rule.get("item_id") and iid and rule["item_id"] == iid:
        return True
    rn = str(rule.get("name") or "").strip()
    if rn and nm and (rn == nm or (len(rn) >= 2 and rn in nm) or (len(nm) >= 2 and nm in rn)):
        return True
    return False


def build_bid_schedule(candidates, cfg, balance):
    """把候选按优先级转成出价队列（含单场上限/重复/余额停止说明；纯逻辑）。"""
    c = normalize_config(cfg)
    queue = []
    running_balance = float(balance) if balance is not None else None
    for cand in sorted(candidates or [], key=lambda x: (x.get("priority") or 999,
                                                        float(x.get("unit_price") or 0))):
        if len(queue) >= max(0, c["max_bids_per_session"]):
            break
        price = float(cand.get("unit_price") or 0)
        if price <= 0:
            continue
        if running_balance is not None and price > running_balance:
            break
        queue.append(dict(cand))
        if running_balance is not None:
            running_balance -= price
        if not c.get("allow_repeat_item"):
            # 每个规则只出价一次；同规则其他候选忽略
            continue
    return {"queue": queue, "bid_interval_ms": c["bid_interval_ms"],
            "max_bids_per_session": c["max_bids_per_session"],
            "allow_repeat_item": c["allow_repeat_item"],
            "estimated_total_prestige": int(round(sum(float(x.get("total") or x.get("unit_price") or 0)
                                                      for x in queue)))}


# ────────────────────────── 离线自检 ──────────────────────────

def self_test():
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
    check(d["enabled"] is False and d["risk_ack"] is False and d["max_unit_price"] == 0
          and d["daily_budget"] == 0 and d["max_items"] == 0 and d["max_bids_per_session"] == 0
          and d["allow_repeat_item"] is False and d["bid_interval_ms"] == 8
          and d["currency_label"] == "威望",
          "拍卖许可默认：全关、威望币种、单价/日预算/件数/单场次数为 0、不允许重复、出价间隔 8ms")
    check(normalize_config({"bid_interval_ms": 1})["bid_interval_ms"] == 4
          and normalize_config({"bid_interval_ms": 99})["bid_interval_ms"] == 16,
          "出价间隔限制在 4~16ms")
    g0 = evaluate_spend(d, unit_price=100, balance=1000, item_name="金龙百锻礼包")
    check((not g0["ok"]) and g0["status"] == "skipped_permit_off" and PERMIT_OFF_TEXT in g0["reason"],
          "未开启拍卖许可 → 不执行并提示「需开启拍卖许可」")
    cfg = normalize_config({
        "enabled": True, "risk_ack": True,
        "max_unit_price": 200, "daily_budget": 400, "max_items": 3,
        "max_bids_per_session": 4, "allow_repeat_item": False,
        "items": [
            {"name": "金龙百锻礼包", "item_id": "1001", "category": "礼包", "enabled": True,
             "max_unit_price": 180, "priority": 1},
            {"name": "时光宝箱", "item_id": "1002", "category": "宝箱", "enabled": True,
             "max_unit_price": 100, "priority": 2},
            {"name": "未勾选道具", "item_id": "1003", "category": "其他", "enabled": False,
             "max_unit_price": 50, "priority": 3},
        ],
    })
    okc, missing = limits_status(cfg)
    check(okc and not missing, "拍卖许可上限配置完整（道具/单件最高威望/单日最大威望/最多件数/单场最大出价次数）")
    a1 = evaluate_spend(cfg, unit_price=150, balance=1000, item_name="金龙百锻礼包", item_id="1001")
    check(a1["ok"] and a1["total"] == 150 and a1["currency"] == "prestige"
          and a1["currency_label"] == "威望", "勾选道具、单价≤每件最高威望、余额足够 → 放行（币种：威望）")
    a2 = evaluate_spend(cfg, unit_price=150, balance=1000, item_name="未勾选道具", item_id="1003")
    check((not a2["ok"]) and a2["status"] == "blocked_not_selected" and "未在拍卖设置中勾选" in a2["reason"],
          "未勾选道具不竞拍")
    a3 = evaluate_spend(cfg, unit_price=190, balance=1000, item_name="金龙百锻礼包", item_id="1001")
    check((not a3["ok"]) and a3["status"] == "blocked_budget_exceeded" and "威望" in a3["reason"]
          and "180" in a3["reason"], "单价 190 > 该道具最高威望单价 180 → 预算超限")
    a4 = evaluate_spend(cfg, unit_price=150, balance=1000, item_name="时光宝箱", item_id="1002",
                        session_item_bids=1)
    check(a4["status"] == "blocked_repeat_item", "不允许重复抢同一件：同道具第二次出价被拒绝")
    cfg_repeat = normalize_config(dict(cfg, allow_repeat_item=True))
    a5 = evaluate_spend(cfg_repeat, unit_price=90, balance=1000, item_name="时光宝箱", item_id="1002",
                        session_item_bids=1)
    check(a5["ok"], "允许重复抢同一件时可再次出价")
    a6 = evaluate_spend(cfg, unit_price=150, balance=100, item_name="金龙百锻礼包", item_id="1001")
    check((not a6["ok"]) and a6["status"] == "blocked_insufficient_balance"
          and "威望余额不足" in a6["reason"] and "100" in a6["reason"],
          "威望余额不足即停（中文提示余额与所需威望）")
    a7 = evaluate_spend(cfg, unit_price=100, balance=1000, item_name="时光宝箱", item_id="1002",
                        session_bids=4)
    check(a7["status"] == "blocked_session_limit" and "单场最大出价次数" in a7["reason"]
          or "本场出价次数" in a7["reason"],
          "单场最大出价次数达上限 → 停止出价")
    a8 = evaluate_spend(cfg, unit_price=100, balance=1000, item_name="时光宝箱", item_id="1002",
                        session_bids=3)
    check(a8["ok"] and a8["remaining"]["session_bids"] == 0,
          "单场最后 1 次出价次数允许使用（剩余次数归零）")
    # 账本：出价/结果跟踪/每件统计
    cfg_l = record_bid(cfg, item="金龙百锻礼包", item_id="1001", unit_price=150, qty=1, total=150,
                       balance_before=1000, balance_after=1000, session_id="s1", bid_seq=1)
    cfg_l = record_bid(cfg_l, item="时光宝箱", item_id="1002", unit_price=80, qty=1, total=80,
                       balance_before=1000, balance_after=1000, session_id="s1", bid_seq=2)
    led = ledger_summary(cfg_l, now=today_str())
    check(led["currency"] == "prestige" and led["currency_label"] == "威望"
          and led["total_prestige"] == 230 and led["counts"]["bids"] == 2
          and led["entries"][0]["currency_label"] == "威望"
          and led["entries"][0]["bid_seq"] == 1,
          "拍卖账本记录出价时间/道具/价格/威望余额前后（币种：威望）")
    cfg_l = record_outcome(cfg_l, entry_index=0, outcome="won")
    cfg_l = record_outcome(cfg_l, entry_index=1, outcome="lost")
    led2 = ledger_summary(cfg_l, now=today_str())
    stats = led2["item_stats"]
    check(led2["counts"]["wins"] == 1 and led2["counts"]["losses"] == 1
          and led2["counts"]["items"] == 1
          and stats["1001"]["won"] == 1 and stats["1002"]["lost"] == 1
          and stats["1001"]["bids"] == 1 and stats["1002"]["bids"] == 1,
          "出价结果跟踪：抢到/未中并汇总每件出价次数与命中情况")
    # 候选筛选（按优先级/勾选/价格/余额）
    goods = [
        {"goodsId": "g2", "itemId": "1002", "name": "时光宝箱", "unit_price": 80, "bindEndType": 0},
        {"goodsId": "g1", "itemId": "1001", "name": "金龙百锻礼包", "unit_price": 160, "bindEndType": 0},
        {"goodsId": "g3", "itemId": "1003", "name": "未勾选道具", "unit_price": 10, "bindEndType": 0},
        {"goodsId": "g4", "itemId": "1001", "name": "金龙百锻礼包", "unit_price": 190,
         "bindEndType": 0},
    ]
    sel = select_bid_candidates(goods, cfg, balance=500)
    names = [c["name"] for c in sel["candidates"]]
    check(sel["candidates"] and names[0] == "金龙百锻礼包" and sel["planned_items"] == 2
          and all(c["name"] != "未勾选道具" for c in sel["candidates"])
          and sel["estimated_total_prestige"] == 160 + 80
          and sel["currency_label"] == "威望",
          "候选按优先级筛选：只选勾选道具、每件最高价生效、估算总价以威望计")
    sel_bal = select_bid_candidates(goods, cfg, balance=100)
    check(len(sel_bal["candidates"]) == 0 or all(c["unit_price"] <= 100 for c in sel_bal["candidates"]),
          "威望余额不足的候选被停止/剔除")
    # 定时：周二/四/六 20:31，20:30:30 预热，提前 1 秒
    tue = _dt.datetime(2026, 12, 22, 20, 30, 35)  # 2026-12-22 是周二
    p_tue = auction_phase(tue, cfg)
    check(p_tue["phase"] == "preheat" and p_tue["next"]["start_at"].endswith("20:31:00")
          and p_tue["next"]["preheat_at"].endswith("20:30:30")
          and p_tue["next"]["early_start_at"].endswith("20:30:59")
          and p_tue["weekday_text"] == "每周二、四、六 20:31:00",
          "定时阶段：周二 20:30:30 预热、20:30:59 提前 1 秒、20:31:00 正式开抢")
    p_open = auction_phase(_dt.datetime(2026, 12, 22, 20, 31, 5), cfg)
    check(p_open["phase"] == "open" and "拍卖进行中" in p_open["message"],
          "周二 20:31:05 处于抢购阶段")
    p_missed = auction_phase(_dt.datetime(2026, 12, 22, 21, 0, 0), cfg)
    check(p_missed["phase"] == "missed" and p_missed["missed"] is True
          and "已错过" in p_missed["message"] and "下次拍卖" in p_missed["message"],
          "错过拍卖开始时间给出中文提示并给出下次拍卖时间")
    p_fri = auction_phase(_dt.datetime(2026, 12, 18, 20, 0, 0), cfg)  # 周五
    check(p_fri["phase"] == "idle" and "非拍卖日" in p_fri["message"]
          and p_fri["next"]["start_at"].startswith("2026-12-19"),
          "非拍卖日提示仅周二/四/六并给出下一次（周六）日期")
    # 定时计划：等待预热→预热→提前 1 秒开抢→进行中→错过/不等待
    timers = {
        "wait": plan_timer(_dt.datetime(2026, 12, 22, 19, 0, 0), cfg),
        "preheat": plan_timer(_dt.datetime(2026, 12, 22, 20, 30, 35), cfg),
        "bid": plan_timer(_dt.datetime(2026, 12, 22, 20, 30, 59), cfg),
        "open": plan_timer(_dt.datetime(2026, 12, 22, 20, 31, 1), cfg),
        "missed": plan_timer(_dt.datetime(2026, 12, 22, 21, 0, 0), cfg),
        "fri": plan_timer(_dt.datetime(2026, 12, 18, 20, 0, 0), cfg),
        "far": plan_timer(_dt.datetime(2026, 12, 22, 10, 0, 0), cfg, max_preheat_wait_s=3600),
    }
    check(timers["wait"]["action"] == "wait_preheat" and abs(timers["wait"]["wait_s"] - 5430) <= 1,
          "定时器：拍卖日 19:00 → 等待到 20:30:30 预热（5430 秒）")
    check(timers["preheat"]["action"] == "preheat_then_bid" and abs(timers["preheat"]["wait_s"] - 24) <= 1,
          "定时器：20:30:35 预热中 → 等到 20:30:59 提前 1 秒开抢")
    check(timers["bid"]["action"] == "bid" and timers["open"]["action"] == "bid",
          "定时器：20:30:59（提前 1 秒）与 20:31:01 均进入抢购")
    check(timers["missed"]["action"] == "missed" and "已错过" in timers["missed"]["reason"],
          "定时器：21:00 已错过 → 提示并给下次拍卖时间")
    check(timers["fri"]["action"] == "skip_out_of_window" and "仅每周二/四/六" in timers["fri"]["reason"],
          "定时器：非拍卖日不等待并提示下次时间")
    check(timers["far"]["action"] == "skip_out_of_window" and "超过自动等待上限" in timers["far"]["reason"],
          "定时器：距预热超过自动等待上限时不长时间阻塞并提示")
    # 每件最高威望与优先级排序
    rules = effective_item_rules(cfg)
    check([r["name"] for r in rules][:2] == ["金龙百锻礼包", "时光宝箱"]
          and rules[0]["max_unit_price"] == 180 and rules[1]["max_unit_price"] == 100,
          "道具清单按优先级排序且每件最高威望单价生效")
    plan = plan_summary(cfg, now=today_str())
    check(plan["currency_label"] == "威望" and plan["max_spend_text"].endswith("威望")
          and plan["limits"]["max_bids_per_session"] == 4
          and len(plan["selected_items"]) == 2 and plan["session"]["weekdays"] == [1, 3, 5],
          "拍卖计划摘要：威望币种、上限、已选道具与周二/四/六场次")
    # 保存/读取/恢复默认（临时配置）
    with tempfile.TemporaryDirectory() as td:
        fp = Path(td) / "config.json"
        fp.write_text(json.dumps({"other": 1}), encoding="utf-8")
        saved = save_permit(cfg_l, path=fp, now=today_str())
        raw = json.loads(fp.read_text(encoding="utf-8"))
        loaded = load_permit(path=fp, now=today_str())
        check(raw.get("other") == 1 and raw.get(CONFIG_KEY, {}).get("enabled") is True
              and raw.get(CONFIG_KEY, {}).get("items")
              and loaded["max_bids_per_session"] == 4 and loaded["allow_repeat_item"] is False
              and loaded["bid_interval_ms"] == 8 and "item_stats" not in raw[CONFIG_KEY]["ledger"]
              and ledger_summary(loaded, now=today_str())["total_prestige"] == 230,
              "拍卖许可保存到独立配置键 auction_permit_cfg（含道具清单/每件上限/优先级/场次），重新读取一致")
        reset = reset_all(path=fp, now=today_str())
        check(reset["enabled"] is False and reset["max_unit_price"] == 0
              and reset["items"] == [] and ledger_summary(reset, now=today_str())["total_prestige"] == 230,
              "恢复默认（全关）清空上限/道具与总开关、保留拍卖账本")
        # 校准时未校准项如实标注（按钮/列表/道具清单/威望字段未齐前禁止真实点按）
        cal = load_calibration(path=fp)
        okc, missc = calibration_status(cal)
        check(not okc and "总校准开关 calibrated" in missc and "威望字段 prestige_field" in missc
              and "一口价按钮坐标" in missc and "确认弹窗按钮坐标" in missc,
              "默认校准状态：未校准并逐项标注（道具清单/威望字段/一口价/确认按钮/列表位置）")
        cal2 = save_calibration({"calibrated": True, "items_catalog": [{"name": "x"}],
                                 "prestige_field": "UserObj.ins._playerInfo._weiwang",
                                 "goods_list": {"x": 10, "y": 20, "row_height": 30},
                                 "buyout_button": {"x": 100, "y": 200},
                                 "confirm_button": {"x": 120, "y": 300}}, path=fp)
        okc2, missc2 = calibration_status(cal2)
        check(okc2 and not missc2, "校准字段齐全后 calibration_status 通过（可进入真实点按路径）")
    return (not any(str(x).startswith("FAIL") for x in details)), details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("AUCTION_PERMIT_SELF_TEST", "OK" if okk else "FAIL")
