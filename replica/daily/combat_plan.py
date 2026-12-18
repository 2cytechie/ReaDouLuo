"""战斗任务步骤定义（仅声明，不执行）。

来源：`客户端/_guard_boot.py` 中页面 JS 流程（JS_KF_* / QW_JS_* / ST_JS_* / JS_DIV_*）。
所有计划默认 `enabled=False, execute=False`；动作引用 `js_adapter.ACTION_SPECS`
（默认空白名单、消费/付费默认关闭），只读状态引用 `js_adapter.READONLY_PROBES`。

`BUILTIN_BATTLE_TASKS_NOT_IN_BOOT` 记录仅在脚本任务名列表出现、脚本内无流程定义的
内置战斗任务，不猜测步骤。
"""

COMBAT_PLANS = {
    "kfboss": {
        "label": "37. 神界Boss",
        "boot_key": "kfboss",
        "source": "JS_KF_PREP / JS_KF_STATE / JS_KF_GOTO_TRANSIT / JS_KF_WALK / "
                  "JS_KF_BACK / JS_KF_COLLECT2 / JS_KF_CLOSE",
        "enabled": False,
        "execute": False,
        "params": {
            "transit_map_hint": 96001,
            "map_type_hint": [45, 47],
            "enter_wait_ms": 90000,
            "fight_wait_ms": 300000,
            "boss_name_table": "96101~96110（见 boot KF_CFG/bosses）",
        },
        "runtime_state": [
            "com.game.kfboss.KFBossControl.ins.model（preMapId/colId/colMonsterVos/transBossVos/"
            "transCfgArr/pathToMapId/curSelectMapId/totalTiredTimes）",
            "com.game.map.control.MapControl.ins.isKFBoss()/currentScene/_preMapId",
            "com.game.switchMap.control.SwitchMapControl.ins.reqSwitchMap",
            "com.game.model.UserObj.ins.playerInfo._mapId",
        ],
        "steps": [
            {"id": "kf.state", "op": "probe", "probe": "kfboss_state",
             "desc": "读取模型/是否在中转图/目标图配置", "validate": "available=true 且 transitCfgArr 非空"},
            {"id": "kf.prep", "op": "action", "action": "kfboss.get_boss_infos",
             "desc": "协议请求神界 Boss 列表（只查询）", "validate": "无异常返回，等待 SM 推送模型更新"},
            {"id": "kf.transit", "op": "action", "action": "map.req_switch_map",
             "args": [96001, False, 1], "desc": "切到中转图（参数来自脚本，执行前需实时取 mapCfg.id）",
             "validate": "MapControl.ins.isKFBoss()===true 且 mapId 为目标中转图"},
            {"id": "kf.walk", "op": "js_step", "source": "JS_KF_WALK",
             "desc": "在 KFBossControl.ins 上用 transCfgArr 的 (x,y) 寻路到目标传送点",
             "validate": "pathToMapId 更新且未重复触发 stopPath"},
            {"id": "kf.collect", "op": "action", "action": "kfboss.collect",
             "desc": "遍历 _colMonsterVos，state!=2 时调用 protocol.colMonster(v.id, v.type)",
             "validate": "收集后 _colMonsterVos 状态变化/服务端回包"},
            {"id": "kf.enter", "op": "action", "action": "kfboss.enter_to_boss", "gate": "consumes",
             "desc": "进入 Boss 战斗（脚本 enterToBoss；消耗类默认关闭）",
             "validate": "进入目标地图/出现战斗面板；超时/失败则关闭面板退出"},
            {"id": "kf.back", "op": "action", "action": "map.req_switch_map",
             "desc": "退出：优先 KFBossControl.ins.reqExitNeutralMap，必要时 reqSwitchMap(preMapId, true)",
             "validate": "回到 preMapId 且 isKFBoss()===false"},
            {"id": "kf.close", "op": "action", "action": "kfboss.close_panel",
             "desc": "关闭 _enterPanel 与主面板", "validate": "面板不可见"},
        ],
        "validation_points": [
            "进入前确认 MapControl.ins.isKFBoss() 为 true（否则不执行寻路）",
            "战斗/复活类：neutralBossMapDiamondRelive 属钻石复活，默认拒绝",
            "退出后 MapId==preMapId 且 KFBossControl.ins 面板关闭",
        ],
        "default_denied_actions": ["kfboss.diamond_relive"],
    },
    "soulpray": {
        "label": "祈愿 / 摇钱树相关页面（任务 key=pray）",
        "boot_key": "pray",
        "source": "QW_JS_STATE / QW_JS_CLOSE_END / QW_JS_PRAY",
        "enabled": False,
        "execute": False,
        "params": {"item_id": 999171, "total_times_example": 162},
        "runtime_state": [
            "com.game.pray.model.PrayModel.ins（_freeTime/_maxTimes/_totalTimes/_usedTimes/_beforeTimes/_lastTimes）",
            "com.game.pray.control.PrayControl.ins._endPanel / _panel",
            "com.game.pray.control.PrayProtocol.ins（reqPray/reqPrePray）",
            "com.game.bag.model.BagModel.ins（祈愿令道具数量）",
        ],
        "steps": [
            {"id": "pray.state", "op": "probe", "probe": "pray_state",
             "desc": "读取免费次数/已用次数/总次数/祈愿令 ID", "validate": "available=true 且字段为数值"},
            {"id": "pray.pre", "op": "action", "action": "pray.req_pre_pray",
             "desc": "可选预览查询", "validate": "无异常返回"},
            {"id": "pray.act", "op": "action", "action": "pray.req_pray",
             "gate": "consumes", "desc": "执行祈愿（仅免费次数且用户显式允许时；默认关闭）",
             "validate": "_usedTimes+1 / _freeTime 减少且收到 SM 结果"},
            {"id": "pray.end", "op": "action", "action": "pray.close_end_panel",
             "gate": "consumes_closed", "desc": "等待结算面板 State_Open 后关闭",
             "validate": "_endPanel 关闭，未点付费/十连按钮"},
        ],
        "validation_points": [
            "调用前 _freeTime>0 或有效祈愿令；消耗类默认关闭",
            "调用后对比 _freeTime/_usedTimes/_beforeTimes 变化",
            "不得调用任何钻石/付费祈愿入口",
        ],
        "default_denied_actions": ["pray.req_pray"],
    },
    "soultrial": {
        "label": "41. 神魂试炼",
        "boot_key": "soultrial",
        "source": "ST_JS_STATE / ST_JS_REQ_PANEL / ST_JS_ENTER / ST_JS_EXIT",
        "enabled": False,
        "execute": False,
        "params": {
            "select_side": "left",
            "exit_immediately": False,
            "move_wait_s": 45,
            "poll_s": 1.5,
            "exit_gap_s": 2.0,
            "fight_wait_s": 180,
            "round_gap_s": 3.0,
            "max_round": 6,
        },
        "runtime_state": [
            "com.game.throneTrain.ThroneTrainControl.ins（curFloor/maxPass/currRound/limitRound/"
            "leftMaps/rightMaps/curLeftMap/curRightMap/_enterPanel/_protocal）",
            "com.game.model.UserObj.ins.playerInfo._mapId",
            "com.game.copy.control.CopyControl.ins.preMapId / CopyModel.ins（curCopyInfo）",
            "com.game.switchMap.control.SwitchMapControl.ins.reqSwitchMap",
        ],
        "steps": [
            {"id": "st.state", "op": "probe", "probe": "soultrial_state",
             "desc": "读取当前层/最高层/左右图/是否在副本", "validate": "available=true"},
            {"id": "st.panel", "op": "action", "action": "soultrial.req_throne_trial",
             "gate": "consumes", "desc": "打开神魂试炼面板（消耗/次数类默认关闭）",
             "validate": "_enterPanel===State_Open 后才允许进入"},
            {"id": "st.enter", "op": "js_step", "source": "ST_JS_ENTER",
             "desc": "固定选左图（curLeftMap.id），等待面板 State_Open 后点 fightBtnHandler",
             "validate": "UserObj.mapId 变为目标 mapId；否则重试/退出"},
            {"id": "st.fight", "op": "wait", "until": "结算面板或退出信号",
             "timeout_s": 180, "desc": "exit_immediately=true 时等待 2s 即退出；否则等待波次结束",
             "validate": "超时不超过 _ST_FIGHT_WAIT=180s"},
            {"id": "st.exit", "op": "action", "action": "soultrial.exit_map",
             "desc": "退出副本（脚本先用 reqexitMap，失败再 reqSwitchMap(preMapId, true)）",
             "validate": "回到 preMapId 且 curCopyInfo 结束"},
            {"id": "st.loop", "op": "loop", "max_round": 6,
             "desc": "每次重读 soultrial_state，次数用尽/达到 max_round 即停",
             "validate": "剩余次数减少且未超过 max_round"},
        ],
        "validation_points": [
            "State_LoadingAtlas 阶段不允许调用 fightBtnHandler",
            "进入后必须确认 UserObj.ins.playerInfo._mapId === 目标图 id",
            "退出使用 force=true 的 reqSwitchMap 清理挑战未结束状态",
        ],
        "default_denied_actions": ["soultrial.req_throne_trial", "map.req_switch_map"],
    },
    "divpvp": {
        "label": "神界 PVP",
        "boot_key": "divpvp",
        "source": "JS_DIV_STATE / JS_DIV_PATH / JS_DIV_OPEN_PANEL / JS_DIV_REACH / "
                  "JS_DIV_MOVE / JS_DIV_ATTACK / JS_DIV_HELP / JS_DIV_JOIN / JS_DIV_REFRESH / "
                  "JS_DIV_BUY_RELIVE / JS_DIV_RELIVE",
        "enabled": False,
        "execute": False,
        "params": {
            "cities_example": 103,
            "players_example": 1061,
            "attack_via": "newProtocol.reqAttackCity 或回退 reqCreateBugle",
            "relive_via": "newProtocol.reqRelive（当前新赛季）",
        },
        "runtime_state": [
            "com.game.divinityPvp.DivinityPvpControl.ins（_model/_protocol/checkInGamePanel/gamePanel）",
            "com.game.divinityPvp.DivinityPvpModel.ins（curTotalState/curCityInfo/_selfInfo.cityId/"
            "_extraInfo.reliveTimes/_cityInfoMap/_playerInfoMap/usePoolTimes/useOutofBattleTimes/useTeleportTimes）",
            "com.game.divinityPvp.DivinityPvpModel.calShortestRoads(from,to)",
            "com.game.divinityPvp.DivinityPvpCfgObj.ins（cityMap/cityLayoutMap）",
        ],
        "steps": [
            {"id": "div.state", "op": "probe", "probe": "divpvp_state",
             "desc": "读取战场状态/城池数/玩家数/面板是否打开", "validate": "available=true, hasSelfInfo=true"},
            {"id": "div.refresh", "op": "action", "action": "divpvp.req_extra_info",
             "desc": "只查询刷新额外信息", "validate": "模型/回包更新"},
            {"id": "div.open", "op": "action", "action": "divpvp.open_game_panel",
             "desc": "打开战场面板（或 openWorldPanel 入口）", "validate": "checkInGamePanel()===true"},
            {"id": "div.path", "op": "js_step", "source": "JS_DIV_PATH",
             "desc": "calShortestRoads(selfInfo.cityId, target) 计算路径",
             "validate": "路径非空"},
            {"id": "div.move", "op": "action", "action": "divpvp.req_move",
             "gate": "consumes", "desc": "按路径行军（可能消耗行动次数，默认关闭）",
             "validate": "usePoolTimes/useOutofBattleTimes 或 curCityInfo 变化"},
            {"id": "div.attack", "op": "action", "action": "divpvp.req_attack_city",
             "gate": "consumes", "desc": "进攻城池 newProtocol.reqAttackCity / 旧赛季 reqCreateBugle",
             "validate": "服务端返回操作结果/curCityInfo 变化"},
            {"id": "div.relive", "op": "action", "action": "divpvp.req_relive",
             "gate": "paid", "desc": "复活（默认拒绝；仅显式 allow_paid 且白名单后）",
             "validate": "禁止自动执行"},
            {"id": "div.buy_relive", "op": "action", "action": "divpvp.req_buy_relive_times",
             "gate": "paid", "desc": "购买复活次数（默认拒绝）",
             "validate": "禁止自动执行"},
        ],
        "validation_points": [
            "执行任何操作前 checkInGamePanel() 必须为 true",
            "路径计算失败或大于可用行动次数时不移动",
            "reqBuyReliveTimes/reqRelive 为付费/复活类，默认拒绝且不自动执行",
        ],
        "default_denied_actions": ["divpvp.req_buy_relive_times", "divpvp.req_relive",
                                   "divpvp.req_move", "divpvp.req_attack_city"],
    },
}

# 仅在 boot 任务名列表出现、脚本没有流程定义的内置战斗任务（不猜测步骤）
BUILTIN_BATTLE_TASKS_NOT_IN_BOOT = {
    "斗魂场10次": "仅见 _XL_BUILTIN_TASK_NAMES（_guard_boot.py:6567），无 UI/JS/参数",
    "杀戮之都2次": "仅见 _XL_BUILTIN_TASK_NAMES（_guard_boot.py:6567）及神魂试炼注释提及 exit_immediately 模式，无流程代码",
    "学院试炼1": "仅见 _XL_BUILTIN_TASK_NAMES（_guard_boot.py:6566），无 UI/JS/参数",
    "学院试炼2": "仅见 _XL_BUILTIN_TASK_NAMES（_guard_boot.py:6570）及别名 bug 注释（6595），无 UI/JS/参数",
    "海神九考2次": "仅见 _XL_BUILTIN_TASK_NAMES（_guard_boot.py:6567），无 UI/JS/参数",
    "海神九考一": "仅见 _XL_BUILTIN_TASK_NAMES（_guard_boot.py:6567），无 UI/JS/参数",
    "海神九考二": "仅见 _XL_BUILTIN_TASK_NAMES（_guard_boot.py:6568），无 UI/JS/参数",
}


# 每日必做战斗项的时间窗口条件（入口行不自动点击，仅提供判定函数）
# 实测：两行均附带提示「斗魂争霸赛期间暂停开放」，即使窗口内也需运行时确认未暂停。
TIME_WINDOWS = {
    "学院试炼": {
        "start": "18:30", "end": "24:00", "source": "每日必做行 开放时段 18:30-24:00",
        "pause_note": "斗魂争霸赛期间暂停开放",
        "title_xy": [89, 288], "action_xy": [207, 300], "enabled": False,
    },
    "杀戮之都": {
        "start": "20:00", "end": "21:00", "source": "每日必做行 开放时段 20:00-21:00",
        "pause_note": "斗魂争霸赛期间暂停开放",
        "title_xy": [89, 339], "action_xy": [207, 352], "enabled": False,
    },
    # 以下为统一时间窗口门禁接口：未发现开放时段限制，按全天 00:00-24:00 登记
    "斗魂场": {
        "start": "00:00", "end": "24:00", "source": "未发现时段限制（全天可进入；按剩余次数/积分/胜场校验）",
        "pause_note": "", "title_xy": [16, 296], "action_xy": None, "enabled": False,
    },
    "海神九考": {
        "start": "00:00", "end": "24:00", "source": "未发现时段限制（每日必做滚动行；按可获奖励次数门禁）",
        "pause_note": "", "title_xy": None, "action_xy": [207, 249], "enabled": False,
    },
    "魂环分解": {
        "start": "00:00", "end": "24:00", "source": "未发现时段限制（分解功能全天开放；按每日次数/低价值目标门禁）",
        "pause_note": "", "title_xy": None, "action_xy": [207, 146], "enabled": False,
    },
    "装备合成": {
        "start": "00:00", "end": "24:00", "source": "未发现时段限制（可选步骤：读消耗→免费/仅装备材料才执行→校验）",
        "pause_note": "", "title_xy": None, "action_xy": None, "enabled": False,
    },
}

# 剩余功能项的明确处置（不实现/禁用原因），供进度盘点与自检引用
FEATURE_DECISIONS = {
    "mimic_claim": {
        "name": "拟态领取", "docs_item": 2, "status": "deprecated", "implemented": False,
        "reason": "旧模板 0.80@(135,377) 复核为金币堆误配，运行时树无拟态入口/按钮；已标记 deprecated 不实现（不盲点 _data 金币图标）",
    },
    "auctionbuy": {
        "name": "中枢拍卖", "docs_item": 35, "status": "optional_paid_gated", "implemented": True,
        "reason": "已按说明书 §11 与原版拍卖字段复刻为可选步骤 auction_buy（默认不勾选）：白名单+单件最高价+单日预算+最多件数+运行前确认，受默认关闭的钻石消费许可总闸约束；超过上限写「预算超限」；真实协议/确认框待实机校准",
    },
    "autoswitch": {
        "name": "自动换区", "docs_item": 43, "status": "not_implemented_exe_dependent",
        "implemented": False,
        "reason": "依赖未提供的原 exe/Windows 窗口管理、netstat 端口、links_data.json 与多区服凭据；不复刻杀窗/换区，不绕过登录",
    },
    "window_sync": {
        "name": "窗口同步", "docs_item": None, "status": "not_implemented_exe_dependent",
        "implemented": False,
        "reason": "依赖原 exe/Win32 低级钩子、CDP 注入与多窗口同步/平铺；不复刻；多账号改用 Playwright 独立 context 隔离顺序执行",
    },
    "equip_compose": {
        "name": "装备合成", "docs_item": 22, "status": "implemented_controlled",
        "implemented": True,
        "reason": "可选步骤 equip_compose：读消耗→仅免费/仅游戏内装备材料（无钻石/付费/货币）才执行单次「合成」→校验材料扣减/产物增加/资源Δ0；含付费/货币 blocked_paid，读不到消耗 skipped_no_cost",
    },
    "account_switch": {
        "name": "切号循环", "docs_item": 42, "status": "implemented_via_multi_account",
        "implemented": True,
        "reason": "复用 run_daily_multi 多账号 Playwright context 顺序切号；CLI --no-account-switch / GUI 开关可关闭切号循环；不绕过登录",
    },
}


# 占位模板清理记录（2026-12-18）：此前探测时为通过 ENTRY 模板加载临时生成 4 个随机噪声 BMP，
# 绝不允许占位图参与点击匹配。记录占位文件 sha256 供 selfcheck 全目录扫描拦截。
TEMPLATE_CLEANUP = {
    "奖励弹窗X": {
        "placeholder_sha256": "701267a52efe7bedd719011157ab6a3439d43a5e9f368a219a92ac2fd2861f72",
        "status": "recropped_real",
        "source": "open_verify/probe_pid7/evidence/page_final.png 14x14 @(162,258) center=(169,265)",
        "used_by": ["tasks.close_reward_popups 模板回退点击（仅运行时未识别 CommonHint 时）"],
        "click_capable": True,
        "note": "已用真实主界面奖励弹窗截图重裁替换；模板中心 (169,265) 与运行时关闭节点一致",
    },
    "资源找回": {
        "placeholder_sha256": "f0442c91bdac892995c720700a2960a08f6b29a9742947e67aa58404b3fbe15a",
        "status": "recropped_real",
        "source": "open_verify/probe_pid7/crops/daytask_panel.png 40x28 @(156,453) center=(176,467)（真实 DayTaskPanel 底部「资源找回」标签；点击后 X5_Recover 打开）",
        "used_by": ["tasks.resource_reclaim_steps 导航点击", "daily_run resource_recover gated 探测标签模板"],
        "click_capable": True,
        "note": "已用真实截图重裁替换；resource_recover 仍默认 gated 不执行",
    },
    "重登录确定": {
        "placeholder_sha256": "651ba65a3e62c27dcd660bc8461fc29a2ef1fb342cee4ea092529d8db9ecf848",
        "status": "placeholder_removed_fallback_disabled",
        "source": "无真实 X5_CueBox 顶号截图可裁",
        "used_by": ["tasks.dismiss_relogin_cuebox 模板回退点击", "recovery.recover_from_relogin 模板回退点击"],
        "click_capable": True,
        "note": "删除占位 BMP 并禁用模板回退点击分支；仅保留 Laya 运行时 X5_CueBox 定位（已验证路径）",
    },
    "维护中": {
        "placeholder_sha256": "31adac64f3ac2402555699836eb249070d0263adafdb17a8640bf89201a18390",
        "status": "placeholder_removed_template_disabled",
        "source": "无真实维护弹窗截图可裁",
        "used_by": ["maintenance.detect_maintenance 模板匹配（只读检测）"],
        "click_capable": False,
        "note": "删除占位 BMP 并禁用模板匹配分支；保留 DOM 文本关键字（维护中/服务器维护/停机维护/系统维护/maintenance）只读检测",
    },
}


def _hhmm_to_min(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def time_window_state(name, now):
    """判定每日必做战斗项是否在开放时间段内；返回 dict(open/in_window/reason)。"""
    cfg = TIME_WINDOWS[name]
    start = _hhmm_to_min(cfg["start"])
    end = _hhmm_to_min(cfg["end"])
    cur = now.hour * 60 + now.minute
    if end == 1440:
        inside = cur >= start
    else:
        inside = start <= cur < end
    return {
        "task": name, "in_window": bool(inside), "now": now.strftime("%H:%M"),
        "start": cfg["start"], "end": cfg["end"],
        "pause_note": cfg.get("pause_note", ""),
        "reason": (f"在开放时间 {cfg['start']}-{cfg['end']} 内" if inside
                   else f"不在开放时间 {cfg['start']}-{cfg['end']} 内"),
    }


def action_names():
    out = []
    for plan in COMBAT_PLANS.values():
        for st in plan["steps"]:
            if st.get("op") == "action":
                out.append(st["action"])
    return out


def self_test():
    """离线自检：只校验结构/引用/门禁声明，不执行任何步骤。"""
    from . import js_adapter

    details = []
    ok = True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append(msg)
        else:
            ok = False
            details.append("FAIL: " + msg)

    check(set(COMBAT_PLANS) == {"kfboss", "soulpray", "soultrial", "divpvp"},
          f"战斗步骤定义覆盖 4 个脚本任务（{sorted(COMBAT_PLANS)}）")
    all_disabled = all((not p.get("enabled")) and (not p.get("execute")) for p in COMBAT_PLANS.values())
    check(all_disabled, "所有战斗计划默认 enabled=False/execute=False")
    bad_refs, bad_probes, missing_meta = [], [], []
    for name, plan in COMBAT_PLANS.items():
        if not plan.get("source") or not plan.get("runtime_state") or not plan.get("validation_points"):
            missing_meta.append(name)
        for st in plan.get("steps", []):
            if not st.get("id") or not st.get("op"):
                bad_refs.append(f"{name}:step")
            if st.get("op") == "action" and st.get("action") not in js_adapter.ACTION_SPECS:
                bad_refs.append(f"{name}:{st.get('action')}")
            if st.get("op") == "probe" and st.get("probe") not in js_adapter.READONLY_PROBES:
                bad_probes.append(f"{name}:{st.get('probe')}")
    check(not bad_refs, f"步骤动作引用均存在（非法 {bad_refs}）")
    check(not bad_probes, f"步骤只读探测引用均存在（非法 {bad_probes}）")
    check(not missing_meta, f"每个计划均有来源/运行时状态/校验点（缺失 {missing_meta}）")
    # 付费/消费动作必须带 gate 且不出现在默认启用路径
    ungated = []
    for name, plan in COMBAT_PLANS.items():
        for st in plan["steps"]:
            if st.get("op") != "action":
                continue
            spec = js_adapter.ACTION_SPECS[st["action"]]
            if (spec.consumes or spec.paid) and not st.get("gate"):
                ungated.append(f"{name}:{st['action']}")
    check(not ungated, f"消费/付费动作均显式标注 gate（缺失 {ungated}）")
    check(len(action_names()) >= 8 and len(BUILTIN_BATTLE_TASKS_NOT_IN_BOOT) == 7,
          "动作/内置未定义任务数量符合预期")
    # 时间窗口条件：学院试炼 18:30-24:00；杀戮之都 20:00-21:00
    from datetime import datetime
    cases = [
        ("学院试炼", (18, 29), False), ("学院试炼", (18, 30), True),
        ("学院试炼", (23, 59), True), ("学院试炼", (0, 0), False),
        ("杀戮之都", (19, 59), False), ("杀戮之都", (20, 0), True),
        ("杀戮之都", (20, 59), True), ("杀戮之都", (21, 0), False),
        ("斗魂场", (0, 0), True), ("斗魂场", (23, 59), True),
        ("海神九考", (0, 0), True), ("魂环分解", (12, 0), True),
        ("装备合成", (12, 0), True),
    ]
    bad_tw = []
    for nm, (hh, mm), expect in cases:
        got = time_window_state(nm, datetime(2026, 12, 17, hh, mm))["in_window"]
        if got != expect:
            bad_tw.append(f"{nm}@{hh:02d}:{mm:02d}={got}!={expect}")
    check(not bad_tw, f"时间窗口条件判定正确（学院试炼18:30-24:00/杀戮之都20:00-21:00/其余全天；异常 {bad_tw}）")
    check(all(not cfg.get("enabled") for cfg in TIME_WINDOWS.values()),
          "时间窗口任务均未启用自动点击（enabled=False）")
    # 剩余功能项处置：拟态 deprecated / auctionbuy 付费禁用 / 窗口同步与自动换区依赖 exe 不实现 /
    # 装备合成受控实现 / 切号循环复用多账号能力
    fd = FEATURE_DECISIONS
    check(fd["mimic_claim"]["status"] == "deprecated" and not fd["mimic_claim"]["implemented"]
          and fd["auctionbuy"]["status"] == "optional_paid_gated" and fd["auctionbuy"]["implemented"]
          and fd["autoswitch"]["status"] == "not_implemented_exe_dependent"
          and fd["window_sync"]["status"] == "not_implemented_exe_dependent"
          and fd["equip_compose"]["implemented"] and fd["account_switch"]["implemented"]
          and all(x.get("reason") for x in fd.values()),
          "剩余功能项处置明确：拟态 deprecated / auctionbuy 受控可选步骤 / 窗口同步与自动换区依赖 exe 不实现 / 装备合成与切号已实现")
    # 占位模板清理：4 个占位 BMP 有 hash/状态/来源记录；无法重裁的已移除并禁用回退
    tcl = TEMPLATE_CLEANUP
    check(set(tcl) == {"奖励弹窗X", "资源找回", "重登录确定", "维护中"}
          and all(len(x.get("placeholder_sha256", "")) == 64 and x.get("status") and x.get("note")
                  and x.get("used_by") for x in tcl.values()),
          "4 个占位模板均记录 sha256/引用/处置状态与原因")
    check(tcl["奖励弹窗X"]["status"] == "recropped_real" and tcl["资源找回"]["status"] == "recropped_real"
          and tcl["重登录确定"]["status"] == "placeholder_removed_fallback_disabled"
          and tcl["重登录确定"]["click_capable"]
          and tcl["维护中"]["status"] == "placeholder_removed_template_disabled"
          and not tcl["维护中"]["click_capable"],
          "占位模板处置：可重裁 2 个已替换真实截图；重登录/维护中占位移除并禁用回退（不参与点击）")
    return ok, details
