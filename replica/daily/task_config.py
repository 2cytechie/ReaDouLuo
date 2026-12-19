"""config.json task_checked（43 项）→ 现有 daily_run 步骤映射。

要求：
- 读取 `客户端/config.json`（或 REPLICA_CONFIG_PATH / 指定 path）的 task_checked；
- 已映射项按现有步骤执行；未映射项（deprecated / 付费禁用 / 依赖 exe / 控制开关 / 未知项）
  明确列在 unmapped 中并给出原因，不静默丢弃；
- 支持手动覆盖 order（逗号分隔或列表），覆盖步骤校验必须存在于 STEP_DEFS；
- 纯逻辑，可离线自检。
"""
from __future__ import annotations

import json
from pathlib import Path

from . import config as cfg_mod
from ..status_text import status_label
from . import combat_plan
from .daily_run import DEFAULT_SEQUENCE, STEP_DEFS
from . import original_data as _od

# config.json 实际出现的 43 项 task_checked（顺序与配置文件一致）
CANONICAL_TASK_CHECKED = [
    "进入游戏", "拟态领取", "角色升级", "每日礼包", "魂师补贴", "荣誉兑换",
    "特训", "摇钱树", "签到", "宗门宝箱1", "学院试炼1", "魂兽森林", "世界首领",
    "斗魂场10次", "杀戮之都2次", "海神九考一", "海神九考二", "绝世唐门",
    "魂印分解", "魂环强化", "魂环分解", "装备合成", "装备一键穿戴", "装备强化",
    "套装升级", "强化套装", "魂导器强化", "魂环亲和", "天赋学习", "学院试炼2",
    "斗罗之路普通", "斗罗之路困难", "角色升级2", "kfboss", "auctionbuy",
    "soulpray", "soultrial", "divpvp", "活跃领取", "邮件领取", "背包清理",
    "切号循环", "autoswitch",
]

# 每项 task_checked 映射到的 daily_run 步骤（同一步骤被多项映射时自动去重）
TASK_STEP_MAP = {
    "进入游戏": ["entry", "clear_popups"],
    "拟态领取": [],
    "角色升级": ["role_up"],
    "每日礼包": ["daily_gift"],
    "魂师补贴": ["allowance_subsidy"],
    "荣誉兑换": ["honor_exchange"],
    "特训": ["texun"],
    "摇钱树": ["money_tree_free"],
    "签到": ["sign"],
    "宗门宝箱1": ["alliance_treasury_box"],
    "学院试炼1": ["college_trial"],
    "魂兽森林": ["hunshou"],
    "世界首领": ["worldboss", "world_boss_challenge"],
    "斗魂场10次": ["arena"],
    "杀戮之都2次": ["killcity"],
    "海神九考一": ["seagod_trial"],
    "海神九考二": ["seagod_trial"],
    "绝世唐门": ["tangmen_readonly"],
    "魂印分解": ["hunyin_decompose"],
    "魂环强化": ["ring_enhance"],
    "魂环分解": ["ring_decompose"],
    "装备合成": ["equip_compose"],
    "装备一键穿戴": ["equip_onekey_wear"],
    "装备强化": ["equip_enhance"],
    "套装升级": ["suit_upgrade"],
    "强化套装": ["suit_enhance"],
    "魂导器强化": ["artifact_enhance"],
    "魂环亲和": ["affinity_up"],
    "天赋学习": ["talent_learn"],
    "学院试炼2": ["college_trial"],
    "斗罗之路普通": ["soul_road_normal", "soul_road_battle"],
    "斗罗之路困难": ["soul_road_hard"],
    "角色升级2": ["role_up"],
    "kfboss": ["kfboss"],
    "auctionbuy": ["auction_buy"],
    "soulpray": ["soulpray"],
    "soultrial": ["soultrial"],
    "divpvp": ["divpvp"],
    "活跃领取": ["active_chests"],
    "邮件领取": ["mail"],
    "背包清理": ["backpack_cleanup"],
    "切号循环": [],
    "autoswitch": [],
}

# 未映射项的明确原因（不静默丢弃）
UNMAPPED_REASONS = {
    "拟态领取": {
        "reason": "已废弃（不实现）：旧模板为金币堆误配且运行时树无拟态入口",
        "decision_key": "mimic_claim",
        "status": "deprecated",
    },
    "切号循环": {
        "reason": "非独立步骤：由“多账号切号循环”开关控制，按链接文件逐行切号",
        "decision_key": "account_switch",
        "status": "control_flag",
        "control_flag": "account_switch",
    },
    "autoswitch": {
        "reason": "依赖原程序/Windows 窗口管理与多区服凭据，明确不实现（多账号用独立浏览器上下文顺序切号）",
        "decision_key": "autoswitch",
        "status": "not_implemented_exe_dependent",
    },
}

# 原版运行实例右侧任务清单：43 项（42 个编号 + 无编号「自动换区」），
# 默认勾选态按原版：1~33 勾选，34~38 不勾选，39~42 勾选，自动换区不勾选。
# 来源：xiaoli-full-inventory/ui_inventory.json → data_dictionaries.DAILY_TASKS_final
ORIGINAL_TASKS = [
    {
        "key": t["key"],
        "display": t["display"],
        "default_checked": bool(t["default_checked"]),
        "steps": list(TASK_STEP_MAP.get(t["key"], [])),
    }
    for t in _od.ORIGINAL_DAILY_TASKS
]


def original_tasks():
    """返回原版 43 项右侧任务清单（含默认勾选态与映射步骤，供前端渲染/执行同步）。"""
    return [dict(t, steps=list(t["steps"])) for t in ORIGINAL_TASKS]


# 已映射但需提示的步骤（例如 gated 探测/可选步骤）
MAPPED_NOTES = {
    "摇钱树": "对应默认门禁步骤「摇钱树（可选）」（未实机验证，默认不执行）",
    "装备合成": "对应可选步骤「装备合成（可选）」（读消耗→仅免费/仅装备材料才执行→校验）",
    "进入游戏": "同时包含「关闭奖励弹窗」",
    "斗罗之路普通": "同时包含「斗罗之路（普通）」只读与「斗罗之路（挑战）」受控挑战 1 次",
    "世界首领": "同时包含「世界首领」行领取与「世界首领挑战」受控挑战 1 次",
}


def _default_rank():
    rank = {sid: i for i, sid in enumerate(DEFAULT_SEQUENCE)}
    for i, sid in enumerate(STEP_DEFS):
        if sid not in rank:
            rank[sid] = len(DEFAULT_SEQUENCE) + i
    return rank


def _parse_override(override):
    if override is None:
        return None
    if isinstance(override, str):
        items = [x.strip() for x in override.replace("，", ",").split(",") if x.strip()]
    elif isinstance(override, (list, tuple)):
        items = [str(x).strip() for x in override if str(x).strip()]
    else:
        raise ValueError("override 必须是逗号分隔字符串或步骤 id 列表")
    if not items:
        return None
    seen, out = set(), []
    for sid in items:
        if sid not in STEP_DEFS:
            raise ValueError(f"手动覆盖包含未知步骤: {sid}")
        if sid not in seen:
            seen.add(sid)
            out.append(sid)
    return out


def read_task_checked(config_path=None):
    """读取 task_checked；返回 (tasks, path_or_None, found)。"""
    if config_path:
        data, path = cfg_mod.load_config_with_path([str(config_path)])
    else:
        data, path = cfg_mod.load_config_with_path()
    if path is None:
        return [], None, False
    raw = data.get("task_checked")
    if not isinstance(raw, list):
        return [], path, True
    tasks, seen = [], set()
    for x in raw:
        s = str(x).strip()
        if s and s not in seen:
            seen.add(s)
            tasks.append(s)
    return tasks, path, True


def resolve_task_config(task_checked=None, config_path=None, override=None):
    """把 task_checked 解析为映射结果与执行顺序（不静默丢弃任何项）。

    - task_checked 显式传入时优先（离线自检/测试用），否则读取 config.json；
    - override 非空时作为最终顺序（仍校验未知步骤并报错）；
    - 返回 mapped（每项含 steps/note）、unmapped（每项含 reason/status）、
      order（由映射步骤按默认序列顺序去重得到）、effective_order（含手动覆盖）。
    """
    if task_checked is None:
        tasks, path, found = read_task_checked(config_path)
    else:
        if isinstance(task_checked, str):
            tasks = [task_checked]
        else:
            tasks = list(task_checked or [])
        path, found = (str(config_path), True) if config_path else (None, True)
        seen, dedup = set(), []
        for x in tasks:
            s = str(x).strip()
            if s and s not in seen:
                seen.add(s)
                dedup.append(s)
        tasks = dedup

    mapped, unmapped = [], []
    derived = []
    note_tasks = {}
    for name in tasks:
        steps = list(TASK_STEP_MAP.get(name, []))
        if steps:
            valid = []
            for sid in steps:
                if sid not in STEP_DEFS:
                    unmapped.append({
                        "task": name, "reason": f"映射目标步骤未注册: {sid}",
                        "status": "invalid_mapping", "decision_key": "",
                    })
                    continue
                valid.append(sid)
                if sid not in derived:
                    derived.append(sid)
            if valid:
                item = {"task": name, "steps": valid, "mapped": True,
                        "note": MAPPED_NOTES.get(name, "")}
                mapped.append(item)
                if item["note"]:
                    note_tasks[name] = item["note"]
            continue
        reason_info = UNMAPPED_REASONS.get(name)
        if reason_info is None:
            # 兼容 combat_plan 已登记的决策（未来配置新增名称时仍能给出原因）
            for key, dec in combat_plan.FEATURE_DECISIONS.items():
                if dec.get("name") == name:
                    reason_info = {
                        "reason": f"{dec.get('status')}: {dec.get('reason')}",
                        "decision_key": key,
                        "status": dec.get("status"),
                    }
                    break
        if reason_info is None:
            reason_info = {
                "reason": "未注册映射（该任务名不在现有映射表，已跳过；可在界面手动覆盖步骤顺序）",
                "decision_key": "",
                "status": "unmapped",
            }
        st_code = reason_info.get("status", "unmapped")
        entry = {"task": name, "reason": reason_info["reason"],
                 "status": st_code, "status_text": status_label(st_code),
                 "decision_key": reason_info.get("decision_key", "")}
        if reason_info.get("control_flag"):
            entry["control_flag"] = reason_info["control_flag"]
        unmapped.append(entry)

    rank = _default_rank()
    derived.sort(key=lambda sid: rank.get(sid, 9999))
    override_list = _parse_override(override)
    effective = override_list if override_list is not None else list(derived)
    return {
        "found": bool(found),
        "config_path": path or "",
        "task_checked_total": len(tasks),
        "task_checked": tasks,
        "mapped": mapped,
        "unmapped": unmapped,
        "mapped_tasks": len(mapped),
        "unmapped_tasks": len(unmapped),
        "order": derived,
        "order_count": len(derived),
        "override_used": override_list is not None,
        "override": override_list,
        "effective_order": effective,
        "effective_count": len(effective),
        "notes": [f"{k}: {v}" for k, v in note_tasks.items()],
    }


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

    # 0) 原版右侧 43 项清单：显示文本、默认勾选态与来源
    check(len(ORIGINAL_TASKS) == 43
          and [t["key"] for t in ORIGINAL_TASKS] == CANONICAL_TASK_CHECKED,
          "原版 43 项任务与 config task_checked 基准清单顺序一致")
    check(ORIGINAL_TASKS[0]["display"] == "1. 进入游戏"
          and ORIGINAL_TASKS[32]["display"].startswith("33.")
          and ORIGINAL_TASKS[33]["display"].startswith("34.")
          and ORIGINAL_TASKS[41]["display"].startswith("42.")
          and ORIGINAL_TASKS[42]["display"] == "自动换区"
          and not ORIGINAL_TASKS[42]["display"].startswith("43."),
          "原版任务清单为 42 个编号项 + 无编号「自动换区」")
    check(all(t["default_checked"] for t in ORIGINAL_TASKS[:33])
          and not any(t["default_checked"] for t in ORIGINAL_TASKS[33:38])
          and all(t["default_checked"] for t in ORIGINAL_TASKS[38:42])
          and not ORIGINAL_TASKS[42]["default_checked"],
          "原版默认勾选态：1~33 勾选、34~38 不勾、39~42 勾选、自动换区不勾")

    # 1) 43 项全覆盖：每项要么映射到有效步骤，要么在 UNMAPPED_REASONS 中写明原因
    check(len(CANONICAL_TASK_CHECKED) == 43 and len(set(CANONICAL_TASK_CHECKED)) == 43,
          "config task_checked 基准清单为 43 项且无重复")
    missing_map = []
    bad_targets = []
    for name in CANONICAL_TASK_CHECKED:
        if name in TASK_STEP_MAP and TASK_STEP_MAP[name]:
            for sid in TASK_STEP_MAP[name]:
                if sid not in STEP_DEFS:
                    bad_targets.append(f"{name}->{sid}")
        elif name not in UNMAPPED_REASONS:
            missing_map.append(name)
    check(not missing_map and not bad_targets,
          "43 项 task_checked 全部有明确去向（映射有效步骤或未映射原因），无静默丢弃")
    check(set(TASK_STEP_MAP) == set(CANONICAL_TASK_CHECKED),
          "映射表覆盖全部 43 项 task_checked 名称")
    check(TASK_STEP_MAP["装备合成"] == ["equip_compose"]
          and TASK_STEP_MAP["斗魂场10次"] == ["arena"]
          and TASK_STEP_MAP["杀戮之都2次"] == ["killcity"]
          and TASK_STEP_MAP["学院试炼1"] == ["college_trial"]
          and TASK_STEP_MAP["海神九考一"] == ["seagod_trial"]
          and TASK_STEP_MAP["魂环分解"] == ["ring_decompose"]
          and TASK_STEP_MAP["进入游戏"] == ["entry", "clear_popups"],
          "关键 task_checked 映射到对应步骤（含 35+5 与可选 equip_compose）")
    check(UNMAPPED_REASONS["拟态领取"]["status"] == "deprecated"
          and "auctionbuy" not in UNMAPPED_REASONS
          and TASK_STEP_MAP["auctionbuy"] == ["auction_buy"]
          and UNMAPPED_REASONS["autoswitch"]["status"] == "not_implemented_exe_dependent"
          and UNMAPPED_REASONS["切号循环"].get("control_flag") == "account_switch",
          "未映射项原因与决策一致（拟态 deprecated / 中枢拍卖改为可选步骤 auction_buy / exe 依赖 / 切号开关）")
    check(all(UNMAPPED_REASONS[k].get("reason") for k in UNMAPPED_REASONS),
          "所有未映射项都有明确原因文本")

    # 2) 子集解析：已映射 + 未映射 + 未知项都不静默丢弃
    r = resolve_task_config(task_checked=["进入游戏", "签到", "拟态领取", "auctionbuy",
                                          "切号循环", "未知任务X", "进入游戏"])
    check(r["found"] and r["task_checked_total"] == 6
          and [m["task"] for m in r["mapped"]] == ["进入游戏", "签到", "auctionbuy"]
          and r["order"] == ["entry", "clear_popups", "sign", "auction_buy"]
          and [u["task"] for u in r["unmapped"]] == ["拟态领取", "切号循环", "未知任务X"],
          "子集映射保序去重（auctionbuy 映射到可选 auction_buy）、未映射/未知项明确列出不静默丢弃")
    unk = next(u for u in r["unmapped"] if u["task"] == "未知任务X")
    check(unk["status"] == "unmapped" and "未注册映射" in unk["reason"],
          "未知 task_checked 标记 unmapped 并说明原因")
    ctrl = next(u for u in r["unmapped"] if u["task"] == "切号循环")
    check(ctrl.get("control_flag") == "account_switch",
          "切号循环标明由 account_switch 开关控制")

    # 3) 重复映射去重 + 默认序列顺序
    r2 = resolve_task_config(task_checked=["学院试炼2", "学院试炼1", "海神九考二", "海神九考一",
                                           "role_up", "角色升级", "角色升级2", "签到"])
    check(r2["order"] == ["sign", "role_up", "college_trial", "seagod_trial"],
          "多项映射同一步骤自动去重且按默认序列排序")
    check(r2["unmapped_tasks"] == 1 and r2["unmapped"][0]["task"] == "role_up",
          "未知英文名 role_up 不静默丢弃（列未映射）")

    # 4) 全 43 项：超出默认 40 步的 equip_compose/money_tree_free 也被保留
    r3 = resolve_task_config(task_checked=CANONICAL_TASK_CHECKED)
    check(len(r3["task_checked"]) == 43 and "equip_compose" in r3["order"]
          and "money_tree_free" in r3["order"]
          and all(s in STEP_DEFS for s in r3["order"])
          and len(r3["order"]) == len(set(r3["order"])),
          "全量 43 项映射保留可选步骤并去重")
    check(len(r3["unmapped"]) == 3
          and {u["task"] for u in r3["unmapped"]} == {"拟态领取", "切号循环", "autoswitch"}
          and "auction_buy" in r3["order"],
          "全量 43 项中 auctionbuy 映射为可选 auction_buy，剩余 3 项未映射明确列出")
    default_in_order = [s for s in DEFAULT_SEQUENCE if s in set(r3["order"])]
    check([s for s in r3["order"] if s in set(DEFAULT_SEQUENCE)] == default_in_order,
          "全量映射中默认序列步骤保持默认先后顺序")

    # 5) 手动覆盖
    r4 = resolve_task_config(task_checked=["签到", "邮件领取"], override="sign, entry, sign")
    check(r4["override_used"] and r4["effective_order"] == ["sign", "entry"]
          and r4["order"] == ["sign", "mail"],
          "手动覆盖替换最终顺序并保序去重")
    r5 = resolve_task_config(task_checked=["签到"], override="  ")
    check(not r5["override_used"] and r5["effective_order"] == r5["order"],
          "空白覆盖回退到映射顺序")
    try:
        resolve_task_config(task_checked=["签到"], override="sign,nope")
        check(False, "非法覆盖应报错")
    except ValueError as e:
        check("未知步骤: nope" in str(e), "非法覆盖步骤报错并指出名称")

    # 6) 配置文件读取（临时文件，缺失/无 task_checked 容错）
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "config.json"
        p.write_text(json.dumps({"task_checked": ["签到", "装备合成", "auctionbuy"]}, ensure_ascii=False),
                     encoding="utf-8")
        rf = resolve_task_config(config_path=str(p))
        check(rf["found"] and rf["config_path"] == str(p) and rf["task_checked_total"] == 3
              and rf["order"] == ["sign", "equip_compose", "auction_buy"]
              and not rf["unmapped"],
              "按指定 config.json 读取 task_checked 并映射（含 auctionbuy→auction_buy 可选步骤）")
        p2 = Path(td) / "nocfg.json"
        rm = resolve_task_config(config_path=str(p2))
        check((not rm["found"]) and rm["task_checked_total"] == 0 and rm["order"] == []
              and rm["effective_order"] == [],
              "配置缺失时返回 found=False 且不报错")
        p.write_text(json.dumps({"sim": 0.85}, ensure_ascii=False), encoding="utf-8")
        rn = resolve_task_config(config_path=str(p))
        check(rn["found"] and rn["task_checked_total"] == 0 and rn["unmapped"] == [],
              "配置无 task_checked 时返回空映射")
    return ok, details
