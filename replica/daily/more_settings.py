"""原版「更多设置」9 个品类：schema、配置读写、动作占位与步骤映射。

数据来源：`xiaoli-full-inventory/ui_inventory.json`（原版运行实例控件树/文案/默认值）
与 `REPORT.md` §6、`GAP.md` §3。静态清单（43 任务/13 赛季 268 项/54 武魂/87 礼包树）
集中放在 `original_data.py`。

未校准能力绝不盲点：仅保存设置/输出计划/中文提示。
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
import time
from pathlib import Path

from . import config as daily_config
from . import original_data as od

CURRENCY_NOTE = "本工具不启动/停止原版宿主 exe；定时启动/停止由控制台「定时运行」调度替代。"

# 原版 config.json 字段（部分在本项目已存在）+ 本模块新增字段
MANAGED_KEYS = [
    # 日常设置
    "win_fixed", "win_w", "win_h", "enter_game_wait", "qiehhao_batch",
    "daily_schedule_cfg", "soul_beast_years_checked", "soul_beast_times",
    "worldboss_cfg", "soul_road_guarantee_one", "role_up_selection", "role_up_times",
    "gift_buy_cfg", "subsidy_cfg", "sign_allow_add", "sign_add_all",
    "kill_exit_immediately", "soultrial_exit_immediately",
    "ring_enhance_once", "equip_enhance_once",
    # 刷怪设置
    "hub_boss_double_seasons", "hub_boss_double_items",
    # 背包清理
    "backpack_cleanup_checked", "wishbox_select", "material_gift_choice",
    # 物品整理
    "item_transfer_cfg",
    # 荣誉兑换
    "honor_exchange_cfg",
    # 中枢设置
    "hub_send_cfg", "hub_world_boss_cfg", "hub_auction_cfg",
    # 自动换区
    "auto_switch_cfg",
    # 物品赠送
    "item_gift_cfg",
    # 自动抽奖
    "auto_draw_cfg",
]

# ────────────────────────── 原版静态清单（来自 original_data） ──────────────────────────
ORIGINAL_DAILY_TASKS = od.ORIGINAL_DAILY_TASKS
ORIGINAL_HUB_TASKS = od.ORIGINAL_HUB_TASKS

SOUL_BEAST_YEARS = [
    "100年", "400年", "800年", "1000年", "1200年", "1400年", "1500年", "1600年",
    "1800年", "1900年", "2000年", "2200年", "2400年", "2600年", "2800年", "2900年",
    "3000年", "3100年", "3200年", "3300年", "3400年", "3500年",
    "天使之境", "罗刹之境", "海神之境",
]
DEFAULT_SOUL_BEAST = ["100年", "400年", "800年", "1000年", "1200年", "1400年",
                      "1500年", "1600年", "1800年", "1900年"]

# 原版 19 只世界首领（3 组，按原版顺序）
WORLD_BOSS_GROUPS = [
    ("【丛林猛兽】", [
        (20301, "曼陀罗蛇 800年"), (20302, "鬼藤 1000年"), (20303, "凤尾鸡冠蛇 1200年"),
        (20304, "嗜血狼盗 1400年"), (20305, "大地之王 1500年"), (20306, "粉红娘娘 1600年"),
        (20307, "人面魔蛛 1700年"), (20308, "泰坦巨猿 1800年"),
    ]),
    ("【洪荒异兽】", [
        (20401, "曼陀罗蛇 2000年"), (20402, "鬼藤 2200年"), (20403, "凤尾鸡冠蛇 2400年"),
        (20404, "嗜血狼盗 2600年"), (20405, "大地之王 2800年"), (20406, "粉红娘娘 3000年"),
        (20407, "人面魔蛛 3200年"), (20408, "泰坦巨猿 3400年"),
    ]),
    ("【上古神兽】", [
        (20501, "曼陀罗蛇 3400年"), (20502, "鬼藤 3400年"), (20503, "凤尾鸡冠蛇 3400年"),
    ]),
]
WORLD_BOSS_OPTIONS = [
    {"value": vid, "label": label, "group": group}
    for group, items in WORLD_BOSS_GROUPS for vid, label in items
]
WORLD_BOSS_VALID_IDS = {o["value"] for o in WORLD_BOSS_OPTIONS}

BACKPACK_OPTIONS = [
    "出售装备", "出售道具", "经验丹使用", "20钻石使用", "金币使用", "魂币使用",
    "魂印使用", "兽魂宝箱开启", "强化材料礼包开启", "幸运宝箱开启", "兽魂礼包开启",
    "材料宝箱开启", "青春礼包使用", "中枢随机箱开启", "圣堂宝箱开启", "威望宝箱开启",
    "青春彩票使用", "贡献使用", "龙芝叶放入仓库", "装备入库",
]
# 原版：宝玉 / 龙骸（不是宝宝 / 龙核）
ITEM_TRANSFER_CATEGORIES = [
    "斗铠", "秘法", "圣物", "龙丹", "源晶", "本源", "权柄", "神器", "机甲",
    "模组", "宝具", "辉石", "真髓", "纹石", "至宝", "宝玉", "龙骸", "魂印",
]

# 原版：54 个武魂，每项含专属技能书/价格（最多勾 3 个）
HONOR_WUHUN = od.HONOR_WUHUN_DATA
HONOR_NAMES = [g["name"] for g in HONOR_WUHUN]
HONOR_SKILL_MAP = {g["name"]: [s["name"] for s in g["skills"]] for g in HONOR_WUHUN}

# 原版：九「之神」+ 采集神界符文（默认全部未勾）
HUB_WORLD_BOSS_OPTIONS = [
    "生命之神[10万年]", "黑暗之神[20万年]", "死亡之神[30万年]", "嫉妒之神[40万年]",
    "毁灭之神[50万年]", "邪恶之神[60万年]", "极冰之神[100万年]",
    "空间之神[200万年]", "烈焰之神[300万年]", "采集神界符文",
]

# 原版：13 个赛季（不是 15）
HUB_BOSS_SEASONS = [f"第{i}赛季" for i in range(1, 14)]
HUB_BOSS_SEASON_ITEMS = od.HUB_BOSS_SEASON_ITEMS
HUB_BOSS_ITEM_LABELS = {
    label for sec in HUB_BOSS_SEASON_ITEMS for label in sec["items"]
}

SOUL_HUN_OPTIONS = [
    "百年兽魂", "三百年兽魂", "五百年兽魂", "七百年兽魂", "千年兽魂",
    "三千年兽魂", "五千年兽魂", "七千年兽魂",
]
SOUL_HUN_ID = {
    "百年兽魂": 501, "三百年兽魂": 502, "五百年兽魂": 503, "七百年兽魂": 504,
    "千年兽魂": 505, "三千年兽魂": 506, "五千年兽魂": 507, "七千年兽魂": 508,
}
# 原版 6 个兽魂选择宝箱（1/2/3/4/5/7 级）默认档位
BOX_LEVELS = [
    ("1", "1级兽魂选择宝箱", 135001, 2),
    ("2", "2级兽魂选择宝箱", 135002, 3),
    ("3", "3级兽魂选择宝箱", 135003, 4),
    ("4", "4级兽魂选择宝箱", 135004, 5),
    ("5", "5级兽魂选择宝箱", 135005, 6),
    ("7", "7级兽魂选择宝箱", 135007, 8),
]
DEFAULT_WISHBOX_SELECT = {str(item_id): SOUL_HUN_ID[SOUL_HUN_OPTIONS[idx - 1]]
                          for _lv, _name, item_id, idx in BOX_LEVELS}
GIFT_TREE_DATA = od.GIFT_TREE_DATA

DEFAULTS = {
    "win_fixed": True, "win_w": 273, "win_h": 519,
    "enter_game_wait": 10, "qiehhao_batch": 30,
    "daily_schedule_cfg": {"auto_start": "08:00", "auto_stop": "23:00"},
    "soul_beast_years_checked": list(DEFAULT_SOUL_BEAST),
    "soul_beast_times": 12,
    "worldboss_cfg": {"ids": [o["value"] for o in WORLD_BOSS_OPTIONS]},
    "soul_road_guarantee_one": False,
    "role_up_selection": [0, 1, 2, 3, 4],
    "role_up_times": 0,
    "gift_buy_cfg": {"mode": "auto", "picks": [], "auto_count": 2, "allow_diamond": False},
    "subsidy_cfg": {"buy_week": True, "buy_month": True},
    "sign_allow_add": False, "sign_add_all": True,
    "kill_exit_immediately": False,
    "soultrial_exit_immediately": False,
    "ring_enhance_once": False, "equip_enhance_once": False,
    "hub_boss_double_seasons": [],
    "hub_boss_double_items": [],
    "backpack_cleanup_checked": list(BACKPACK_OPTIONS),
    "wishbox_select": dict(DEFAULT_WISHBOX_SELECT),
    "material_gift_choice": "魔晶",
    "item_transfer_cfg": {"enabled": False, "target": "", "sources": [],
                          "categories": list(ITEM_TRANSFER_CATEGORIES), "require_vip6": True},
    "honor_exchange_cfg": {},
    "hub_send_cfg": {"enabled": True, "buy_relive": True, "relive_count": 6,
                     "city_level": "6", "check_in_game": True},
    "hub_world_boss_cfg": {"items": []},
    "hub_auction_cfg": {"enabled": True, "freq_min": 4, "freq_max": 16},
    "auto_switch_cfg": {"enabled": False,
                        "servers": ["青春·海神38服", "青春·海神37服", "青春·海神36服"],
                        "loop_forever": True, "wait_after": 10,
                        "load_timeout": 120, "land_timeout": 150},
    "item_gift_cfg": {"enabled": False, "target_id": "", "server": "",
                      "num": 1, "msg": "", "selected": []},
    "auto_draw_cfg": {"accounts": 10, "target_big": 1, "reward_pool": [],
                      "configured": False, "running": False},
}

TAB_KEYS = {
    "daily": ["win_fixed", "win_w", "win_h", "daily_schedule_cfg", "enter_game_wait",
              "qiehhao_batch", "soul_beast_years_checked", "soul_beast_times",
              "worldboss_cfg", "soul_road_guarantee_one", "role_up_selection",
              "role_up_times", "gift_buy_cfg", "subsidy_cfg", "sign_allow_add",
              "sign_add_all", "kill_exit_immediately", "soultrial_exit_immediately",
              "ring_enhance_once", "equip_enhance_once"],
    "farm": ["hub_boss_double_seasons", "hub_boss_double_items"],
    "backpack": ["backpack_cleanup_checked", "wishbox_select", "material_gift_choice"],
    "transfer": ["item_transfer_cfg"],
    "honor": ["honor_exchange_cfg"],
    "hub": ["hub_send_cfg", "hub_world_boss_cfg", "hub_auction_cfg"],
    "switch": ["auto_switch_cfg"],
    "gift": ["item_gift_cfg"],
    "draw": ["auto_draw_cfg"],
}


def _build_tabs():
    city_opts = [
        {"value": "random", "label": "随机（1~4级）"},
        {"value": "6", "label": "6级（龙眠之地）"},
        {"value": "5", "label": "5级（龙神之塔）"},
    ]
    return [
        {
            "id": "daily", "label": "日常设置", "title": "日常设置",
            "summary": "窗口大小 / 定时启动停止 / 进入游戏等待 / 切号批量开窗 / 魂兽森林 / 世界首领 / 斗罗之路 / 角色升级 / 每日礼包 / 魂师补贴 / 签到 / 杀戮之都 / 神魂试炼 / 强化",
            "sections": [
                {"id": "window", "title": "窗口大小（Chrome/Edge 内核，固定 273×519 像素一致）",
                 "fields": [
                     {"key": "win_fixed", "type": "radio", "label": "",
                      "options": [
                          {"value": True, "label": "固定 273×519（推荐，跨电脑零像素误差）"},
                          {"value": False, "label": "自定义大小"},
                      ]},
                     {"key": "win_w", "type": "number", "label": "宽", "suffix": " px", "min": 1, "max": 10000},
                     {"key": "win_h", "type": "number", "label": "高", "suffix": " px", "min": 1, "max": 10000},
                 ],
                 "actions": [{"action": "apply_window_size", "label": "应用", "unverified": True}],
                 "note": "固定 273×519 + 软件渲染 + DPI=1.0 = 不同电脑渲染完全一致；点「应用」会把尺寸写入窗口布局并实时调整已打开窗口（未实机验证，无窗口时会明确提示仅保存）"},
                {"id": "schedule", "title": "定时启动/停止脚本", "unverified": True,
                 "fields": [
                     {"key": "daily_schedule_cfg.auto_start", "type": "time", "label": "每天自动启动"},
                     {"key": "daily_schedule_cfg.auto_stop", "type": "time", "label": "每天自动停止"},
                 ],
                 "note": "勾选主窗口「定时启动/停止」后生效：auto_start 触发启动，auto_stop 触发自动停止；电脑不能锁屏/睡眠，否则定时器不会触发。"},
                {"id": "enter", "title": "进入游戏等待时长",
                 "fields": [
                     {"key": "enter_game_wait", "type": "number", "label": "进入游戏完成后等待",
                      "suffix": " 秒", "trailing": "再运行下一个任务", "min": 0, "max": 300},
                 ],
                 "note": "默认10秒：进入游戏落地后停留片刻再执行任务2，给游戏加载资源的时间。0=不等待。改动即时生效。"},
                {"id": "qiehhao", "title": "切号循环批量开窗口数",
                 "fields": [
                     {"key": "qiehhao_batch", "type": "number", "label": "切号循环每批开",
                      "suffix": " 个", "trailing": "窗口（分组不够从下一组补）", "min": 1, "max": 1000},
                 ],
                 "note": "默认30：分组1只有10个链接时，自动从分组2补20个凑够30个一起跑。改动即时生效。"},
                {"id": "soulbeast", "title": "魂兽森林设置 · 勾选要挑战的年份/神境", "unverified": True,
                 "fields": [
                     {"key": "soul_beast_years_checked", "type": "multi", "label": "",
                      "options": SOUL_BEAST_YEARS},
                     {"key": "soul_beast_times", "type": "number", "label": "挑战次数：",
                      "min": 1, "max": 99},
                 ],
                 "notes": ["次（默认12；打满设定次数或今日免费次数用完即停）",
                           "按勾选顺序从上到下依次尝试年份/神境，找不到自动滚动或切换下一个；神境需对应神器激活（天使之剑/罗刹之杖/海神之冠）且500级"]},
                {"id": "worldboss", "title": "世界首领设置 · 勾选要挑战的怪物（只打无归属的怪）", "unverified": True,
                 "fields": [
                     {"key": "worldboss_cfg.ids", "type": "multi", "label": "",
                      "options": WORLD_BOSS_OPTIONS, "group_tools": True, "global_tools": True},
                 ],
                 "note": "按勾选顺序依次挑战：只进【存活且无人争夺】的怪；进图后若发现归属已是别人，立即退出换下一只；BOSS被击杀、疲劳用尽(每天05:00重置共2次)或勾选的怪全部不可打时结束并自动返回主城。"},
                {"id": "soulroad", "title": "斗罗之路设置", "unverified": True,
                 "fields": [
                     {"key": "soul_road_guarantee_one", "type": "bool",
                      "label": "斗罗之路普通保底打一关（全通关的号也打一次）"},
                 ],
                 "note": "默认关闭：普通全通关直接跳过；勾上后全通关也打一关已通关的关卡。困难关卡不受此开关影响（已通关始终跳过）。改动即时生效。"},
                {"id": "roleup", "title": "角色升级设置 · 勾选要升级的角色", "unverified": True,
                 "fields": [
                     {"key": "role_up_selection", "type": "multi", "label": "",
                      "options": [{"value": i, "label": f"角色{i + 1}"} for i in range(5)]},
                     {"key": "role_up_times", "type": "number", "label": "总升级次数：",
                      "min": 0, "max": 200},
                 ],
                 "notes": ["0 = 升满（把经验池用完为止）",
                           "升级次数在勾选的角色之间平均分配（角色1~5 对应经验池面板从上往下5个升级位）；升满模式会一直升级直到经验不足或全部满级"]},
                {"id": "dailygift", "title": "每日礼包购买设置", "unverified": True,
                 "fields": [
                     {"key": "gift_buy_cfg.mode", "type": "radio", "label": "",
                      "options": [
                          {"value": "auto", "label": "自动购买：按面板顺序买前"},
                          {"value": "pick", "label": "勾选购买：在下方列表勾选要买的礼包（链式礼包按 Ⅰ→Ⅱ→Ⅲ 自动按顺序买）"},
                      ]},
                     {"key": "gift_buy_cfg.auto_count", "type": "number", "label": "",
                      "suffix": " 个", "trailing": "非钻石礼包（金币/免费，绝不花钻石）",
                      "min": 1, "max": 10},
                     {"key": "gift_buy_cfg.picks", "type": "gift_tree", "label": "",
                      "options": GIFT_TREE_DATA,
                      "filter_placeholder": "输入礼包名关键字过滤列表，如：威望 / 坐骑 / 锻造"},
                     {"key": "gift_buy_cfg.allow_diamond", "type": "bool",
                      "label": "勾选模式允许购买钻石价档位（默认关闭；勾选后才会买钻石价的链/档位，会花钻石！自动模式始终不买钻石礼包）"},
                 ],
                 "note": "默认与原来一致：自动买前2个非钻石礼包（金币+免费）。礼包配置固定列出全部种类；商店每天5点随机刷新，勾了但当天没刷出的礼包执行时自动跳过；◆=含钻石价档位。威望▪秘法宝箱等链式礼包：勾Ⅲ会自动按 Ⅰ→Ⅱ→Ⅲ 顺序逐档购买（买完前一档服务器才出下一档）。今日已购自动跳过，改动即时生效。"},
                {"id": "subsidy", "title": "魂师补贴购买设置", "unverified": True,
                 "fields": [
                     {"key": "subsidy_cfg.buy_week", "type": "bool",
                      "label": "购买 18元 超值周卡（7天特权：跳过战斗；每日可领钻石等奖励）"},
                     {"key": "subsidy_cfg.buy_month", "type": "bool",
                      "label": "购买 45元 至尊月卡（30天特权：聊天框/特训/杀戮之都等 100%加成；每日可领）"},
                 ]},
                {"id": "sign", "title": "签到设置", "unverified": True,
                 "fields": [
                     {"key": "sign_allow_add", "type": "bool",
                      "label": "断签时花钻石自动补签（默认关闭，不花钻石）"},
                     {"key": "sign_add_all", "type": "bool",
                      "label": "一次把可补的格位全部补完（关闭则每天只补1条）"},
                 ],
                 "note": "仅功能6「签到」生效，与特训/摇钱树无关。改动即时生效。"},
                {"id": "killcity", "title": "杀戮之都设置", "unverified": True,
                 "fields": [
                     {"key": "kill_exit_immediately", "type": "bool",
                      "label": "进入后立即退出（默认不勾选=打完才回城）"},
                 ],
                 "note": "仅任务「杀戮之都」协议模式生效：勾选后每轮进图落地即退出，快速消耗今日次数；不勾选则等待挑战打完（结算面板自动确认/死亡自动复活）后才回城。改动即时生效。"},
                {"id": "soultrial", "title": "神魂试炼", "unverified": True,
                 "fields": [
                     {"key": "soultrial_exit_immediately", "type": "bool",
                      "label": "进入后立即退出（刷次数）"},
                 ],
                 "note": "固定选左图。勾选「进入后立即退出」则进图后马上回城刷次数；不勾选则一直打到本场结束（波次打满或停止推进）再退出。按今日剩余次数自动跑满。"},
                {"id": "enhance", "title": "强化设置", "unverified": True,
                 "fields": [
                     {"key": "ring_enhance_once", "type": "bool",
                      "label": "魂环强化只强化一次（默认不勾选=一直强化到顶）"},
                     {"key": "equip_enhance_once", "type": "bool",
                      "label": "装备强化只强化一次（默认不勾选=一直强化到顶）"},
                 ],
                 "note": "仅协议模式生效：「一次」= 全部可强化部位/魂环各发1轮强化请求后即停；不勾选则循环强化直至材料/等级/满级拦截。装备强化已启用快速模式（结算等待减半）。"},
            ],
        },
        {
            "id": "farm", "label": "刷怪设置", "title": "刷怪设置",
            "summary": "中枢BOSS奖励设置：13 赛季 268 项按赛季勾选双倍领取物品",
            "sections": [
                {"id": "hubboss", "title": "中枢BOSS奖励设置 · 勾选双倍领取的物品（按赛季）",
                 "unverified": True,
                 "extra_keys": ["hub_boss_double_seasons"],
                 "fields": [
                     {"key": "hub_boss_double_items", "type": "season_items", "label": "",
                      "options": HUB_BOSS_SEASON_ITEMS},
                 ],
                 "note": "打完中枢BOSS后结算时：掉落物品命中勾选项 → 花50赛季币双倍领取；未命中 → 单倍免费领取。\n百锻石/金龙之魄/材料宝箱等通用物品跨赛季共用同一勾选（勾一处全赛季生效）。改动即时生效。\n执行层当前无已校准的中枢BOSS结算面板/协议，步骤执行时如实跳过并提示原因（未实机验证）。"},
            ],
        },
        {
            "id": "backpack", "label": "背包清理", "title": "背包清理",
            "summary": "背包清理设置：20 项主复选 + 兽魂档位设置 + 开出物选择",
            "sections": [
                {"id": "cleanup", "title": "背包清理设置 · 勾选要清理的项目",
                 "fields": [
                     {"key": "backpack_cleanup_checked", "type": "backpack", "label": "",
                      "options": BACKPACK_OPTIONS,
                      "box_levels": [{"level": lv, "label": name, "item_id": str(iid),
                                      "allowed_count": idx}
                                     for lv, name, iid, idx in BOX_LEVELS],
                      "box_options": SOUL_HUN_OPTIONS,
                      "out_options": ["魔晶", "御之星尘"],
                      "out_key": "material_gift_choice",
                      "box_key": "wishbox_select"},
                 ],
                 "actions": [{"action": "cleanup_now", "label": "立即清理已打开窗口", "danger": True,
                              "unverified": True}],
                 "note": "配置项由 daily_run 的 backpack_cleanup 步骤真实读取（背包清理/开箱选择）；点「立即清理已打开窗口」会在当前已打开且已登录的游戏窗口执行一次背包清理（未实机验证，无窗口时明确报错）。"},
            ],
        },
        {
            "id": "transfer", "label": "物品整理", "title": "物品整理",
            "summary": "将多个账号的中枢养成物品交易到一个目标账号（需 VIP6）",
            "sections": [
                {"id": "transfer", "title": "物品整理 · 将多个账号的中枢养成物品交易到一个目标账号（需 VIP6）",
                 "fields": [
                     {"key": "item_transfer_cfg", "type": "account_picker", "label": "",
                      "action_label": "刷新账号列表"},
                     {"key": "item_transfer_cfg.categories", "type": "multi",
                      "label": "交易物品类别（勾选要转移的）", "options": ITEM_TRANSFER_CATEGORIES},
                     {"key": "", "type": "log_view", "label": ""},
                 ],
                 "actions": [{"action": "start", "label": "▶ 开始整理", "danger": True,
                              "unverified": True}],
                 "note": "流程：刷新账号 → 选目标(○) + 勾源(✓) → 选类别 → 开始整理。\n每个源账号依次发邀请给目标，目标同意后源锁物品、目标锁空，双方确认完成。\nVIP6 才能交易；同服/跨服均可。改动类别即时保存。\n「刷新账号列表」读取真实账号库；交易界面/协议未校准，点开始会如实报错（未实机验证）。"},
            ],
        },
        {
            "id": "honor", "label": "荣誉兑换", "title": "荣誉兑换",
            "summary": "荣誉兑换设置：54 个武魂，每个最多勾选 3 个专属技能书（本日限购 1 次，荣誉币 500/800/1200）",
            "sections": [
                {"id": "honor", "title": "荣誉兑换设置",
                 "fields": [
                     {"key": "honor_exchange_cfg", "type": "honor", "label": "",
                      "options": HONOR_WUHUN},
                 ],
                 "actions": [{"action": "exchange_now", "label": "立即兑换已打开窗口", "danger": True,
                              "unverified": True}],
                 "notes": ["商城→荣誉兑换页：每个武魂最多勾选3个专属技能书（全部为本日限购1次，荣誉币500/800/1200）。任务执行时只购买当前登录角色所属武魂下的勾选项，其他武魂的勾选仅作配置保留（换号/换角色通用）。通用商品（深海沉银/易魂魔石/百炼神核）不买。改动自动保存。",
                           "荣誉兑换执行器已读取本页勾选（按「武魂+技能」组合匹配，不盲目买其他商品）；点「立即兑换已打开窗口」会对真实游戏窗口执行一次（未实机验证，无窗口/未登录会明确报错）。"]},
            ],
        },
        {
            "id": "hub", "label": "中枢设置", "title": "中枢设置",
            "summary": "中枢送人头（神界中枢）/ 神界大陆（跨服BOSS）/ 中枢拍卖（跨服一口价）",
            "sections": [
                {"id": "hub_send", "title": "中枢送人头（神界中枢）",
                 "unverified": True,
                 "fields": [
                     {"key": "hub_send_cfg.enabled", "type": "bool", "label": "启用中枢送人头"},
                     {"key": "hub_send_cfg.buy_relive", "type": "bool", "label": "开始时购买复活"},
                     {"key": "hub_send_cfg.relive_count", "type": "number", "label": "购买次数：",
                      "min": 0, "max": 99},
                     {"key": "hub_send_cfg.city_level", "type": "select", "label": "优先城池：",
                      "options": city_opts},
                 ],
                 "actions": [{"action": "send_once", "label": "执行一次中枢送人头", "danger": True,
                              "unverified": True}],
                 "note": "先打开游戏里的「神界中枢战场」界面再启动。选城优先级：有号角 → 有交战 → 按等级。购买复活属付费项，受安全边界门控不会自动购买。中枢送人头参战/购买协议未实机验证；无窗口/未登录会明确报错。"},
                {"id": "hub_world", "title": "神界大陆（跨服BOSS）",
                 "unverified": True,
                 "fields": [
                     {"key": "hub_world_boss_cfg.items", "type": "multi", "label": "",
                      "options": HUB_WORLD_BOSS_OPTIONS, "global_tools": True},
                 ],
                 "actions": [{"action": "world_boss_once", "label": "执行一次神界大陆", "danger": True,
                              "unverified": True}],
                 "note": "按勾选顺序依次挑战：只进【存活且无人争夺】的怪；进图后若归属已是别人，立即退出换下一个；BOSS被击杀、疲劳用尽（每天05:00重置共2次）或全部不可打时结束并返回主城。\n神界大陆跨服BOSS入口/归属判断/挑战协议未校准，点击执行会如实报错（未实机验证）。"},
                {"id": "hub_auction", "title": "中枢拍卖（跨服一口价）", "unverified": True,
                 "fields": [
                     {"key": "hub_auction_cfg.enabled", "type": "bool", "label": "启用中枢拍卖"},
                     {"key": "hub_auction_cfg.freq_min", "type": "number", "label": "调用频率：",
                      "suffix": " ms", "min": 0, "max": 60000},
                     {"key": "hub_auction_cfg.freq_max", "type": "number", "label": "~",
                      "suffix": " ms", "trailing": "（每轮随机间隔）", "min": 0, "max": 60000},
                     {"key": "", "type": "auction_list", "label": "",
                      "status": "状态：等待操作",
                      "empty": "（暂无在售商品 — 点上方「刷新商品表」拉取，需先启动游戏窗口）",
                      "desc": "列表 = 拍卖行当前在售商品，每个价格档位独立一项。选中后按最快速度抢一口价：扫描与下单在同一段注入脚本内完成，无中间往返。只买【竞拍中且未被买断】的货。跨服场消耗积分，请在游戏内确认余额充足。"},
                 ],
                 "actions": [{"action": "refresh_goods", "label": "刷新商品表（中枢拍卖）",
                              "unverified": True},
                             {"action": "auction_all", "label": "全部全选"},
                             {"action": "auction_none", "label": "全部全不选"},
                             {"action": "execute_once", "label": "立即执行一次",
                              "danger": True, "unverified": True}],
                 "note": "「刷新商品表」连接当前已打开的真实游戏窗口做只读探测并列出在售商品；勾选后「立即执行一次」走现有拍卖执行层（受拍卖许可/消费许可门控，未实机验证；无窗口/未登录会明确报错）。"},
            ],
        },
        {
            "id": "switch", "label": "自动换区", "title": "自动换区",
            "summary": "自动换区（作为最后一个任务）：关闭窗口→用原链接重开→拉区服表→选下一区服→进游戏→重跑任务→再换",
            "sections": [
                {"id": "switch", "title": "自动换区",
                 "unverified": True,
                 "fields": [
                     {"key": "auto_switch_cfg.enabled", "type": "bool",
                      "label": "启用自动换区（作为最后一个任务）"},
                     {"key": "auto_switch_cfg.servers", "type": "lines",
                      "label": "区服列表（每行一个，所有窗口共用同一顺序）：",
                      "placeholder": "青春·海神38服\n青春·海神37服\n青春·海神36服"},
                     {"key": "auto_switch_cfg.loop_forever", "type": "select_bool",
                      "label": "跑完最后一区：",
                      "options": [{"value": True, "label": "从头循环（无限）"},
                                  {"value": False, "label": "停止"}]},
                     {"key": "auto_switch_cfg.wait_after", "type": "number", "label": "换区后等待：",
                      "suffix": " 秒", "min": 0, "max": 300},
                     {"key": "auto_switch_cfg.load_timeout", "type": "number", "label": "页面加载超时：",
                      "suffix": " 秒", "min": 60, "max": 600},
                     {"key": "auto_switch_cfg.land_timeout", "type": "number", "label": "落地超时：",
                      "suffix": " 秒", "min": 30, "max": 600},
                 ],
                 "actions": [{"action": "stop_switch", "label": "停止换区", "unverified": True}],
                 "note": "工作方式：窗口任务跑完（状态显示「完成」）→ 立即给该窗口换区，不等其他窗口。\n换区步骤：关闭窗口 → 用原链接重开 → 拉区服表 → 选下一个区服 → 进入游戏 → 重跑勾选的任务 → 完成后再换。\n重开会重新分配 CDP 端口，但窗口位置会挪回原处；区服列表所有窗口共用，每个窗口独立记录换到第几个区。\n自动换区的区服表/选服界面未校准，执行步骤会如实跳过；「停止换区」会真实检查并请求停止当前换区任务（未实机验证）。"},
            ],
        },
        {
            "id": "gift", "label": "物品赠送", "title": "物品赠送",
            "summary": "物品赠送（背包/仓库/魂核）：填对方 ID/区服/数量/留言，在所有窗口找对方区服对应账号加好友并赠送",
            "sections": [
                {"id": "gift", "title": "物品赠送（背包 / 仓库 / 魂核）",
                 "fields": [
                     {"key": "item_gift_cfg.selected", "type": "gift_items", "label": "",
                      "action_label": "刷新物品"},
                     {"key": "item_gift_cfg.target_id", "type": "text", "label": "对方ID："},
                     {"key": "item_gift_cfg.server", "type": "select", "label": "对方区服：",
                      "options": []},
                     {"key": "item_gift_cfg.num", "type": "text_int", "label": "赠送数量："},
                     {"key": "item_gift_cfg.msg", "type": "text", "label": "留言："},
                     {"key": "", "type": "gift_selected", "label": "当前选中：（点击下方列表中的物品名选择）",
                      "path": "item_gift_cfg.selected"},
                 ],
                 "actions": [{"action": "start", "label": "执行赠送", "danger": True,
                              "unverified": True}],
                 "note": "状态：等待操作\n1) 点「刷新物品」扫描所有已打开窗口，列出可赠送物品（背包/仓库/魂核，真实 GIFT 协议扫描 + item_statistics 汇总）\n2) 选物品、填对方ID和区服、数量、留言，点「执行赠送」\n3) 会在所有窗口里找「对方区服」对应的账号，用该账号加好友并赠送\n无窗口/未登录/未选物品/无 VIP≥4 持有者会明确报错，不伪造结果；赠送协议未实机验证（发送后不保证对方到账）。"},
                {"id": "gift_summary", "title": "各区服可赠送物品汇总",
                 "fields": [
                     {"key": "", "type": "gift_summary", "label": "",
                      "tabs": ["背包 / 仓库", "魂核"]},
                 ]},
            ],
        },
        {
            "id": "draw", "label": "自动抽奖", "title": "自动抽奖",
            "summary": "按钻石余额挑选账号，自动提交自选奖励 + 十连抽；抽到大奖的账号停止，其余继续",
            "sections": [
                {"id": "draw", "title": "自动抽奖",
                 "fields": [
                     {"key": "auto_draw_cfg.accounts", "type": "number",
                      "label": "参与账号数（按钻石降序）:", "min": 1, "max": 99},
                     {"key": "auto_draw_cfg.target_big", "type": "number",
                      "label": "每号目标大奖数:", "min": 1, "max": 99},
                     {"key": "", "type": "log_view", "label": ""},
                 ],
                 "actions": [{"action": "refresh_reward_pool", "label": "刷新奖励池",
                              "unverified": True},
                             {"action": "one_key_config", "label": "一键配置"},
                             {"action": "start", "label": "开始抽奖", "danger": True,
                              "unverified": True},
                             {"action": "stop", "label": "停止"}],
                 "note": "按钻石余额挑选账号，自动提交自选奖励 + 十连抽奖；抽到大奖的账号停止，其余继续。\n执行层已接入 lottery：刷新奖励池读取真实窗口在线奖池；开始前预检窗口/登录/钻石门槛/自选奖励，不满足会明确报错；停止会真实请求停止。抽奖协议未实机验证。"},
            ],
        },
    ]


TABS = _build_tabs()

# 未校准原因（真实执行会被跳过并输出中文原因）
UNCALIBRATED = {
    "hub_boss_challenge": ["中枢BOSS挑战入口/战斗流程/奖励领取协议"],
    "hub_boss_reward": ["中枢BOSS奖励双倍领取面板/按钮坐标与协议", "各赛季物品列表完整字段"],
    "item_transfer": ["目标账号/物品类别选择 UI 与交易确认弹窗", "VIP6 校验与跨服交易协议"],
    "hub_world_boss": ["神界大陆跨服BOSS入口/归属判断/挑战按钮坐标", "疲劳次数与返回主城流程"],
    "auto_switch_region": ["区服选择下拉 UI 与重开窗口 CDP 重连实测", "区服表拉取顺序"],
    "item_gift": ["加好友/赠送弹窗坐标与协议", "背包/仓库/魂核物品扫描"],
    "auto_draw": ["自选奖励/十连抽确认弹窗坐标与协议", "奖励池刷新与钻石消费确认"],
}


def _schema_tabs():
    return copy.deepcopy(TABS)


def schema():
    """返回给 GUI 的「更多设置」9 品类 schema（不含用户数据）。"""
    return {
        "tabs": _schema_tabs(),
        "managed_keys": list(MANAGED_KEYS),
        "uncalibrated": copy.deepcopy(UNCALIBRATED),
        "dialog_title": "更多设置（日常设置 / 中枢设置 / 背包清理）",
        "dialog_size": {"w": 920, "h": 720},
        "guard_boot_present": False,
        "guard_boot_note": "依据 xiaoli-full-inventory/ui_inventory.json 原版运行实例控件树与 REPORT.md §6 重建。",
        "version": "v2.0",
    }


def _as_int(v, default=0, lo=None, hi=None):
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        n = int(default)
    if lo is not None:
        n = max(lo, n)
    if hi is not None:
        n = min(hi, n)
    return n


def _as_bool(v, default=False):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on", "是", "开启")
    return bool(default)


def _as_lines(v):
    if isinstance(v, str):
        return [x.strip() for x in v.replace("\r", "\n").split("\n") if x.strip()]
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    return []


def _deep_get(raw, dotted, default=None):
    cur = raw
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return default
        cur = cur.get(part, default)
    return cur


def _deep_set(raw, dotted, value):
    parts = dotted.split(".")
    cur = raw
    for p in parts[:-1]:
        if not isinstance(cur.get(p), dict):
            cur[p] = {}
        cur = cur[p]
    cur[parts[-1]] = value


def _norm_city(v):
    if isinstance(v, (int, float)):
        n = int(v)
        if n == 5:
            return "5"
        return "6" if n >= 6 else "random"
    s = str(v or "").strip()
    if s in ("5", "6", "random"):
        return s
    if "5级" in s or "龙神" in s:
        return "5"
    if "6级" in s or "龙眠" in s:
        return "6"
    if "随机" in s:
        return "random"
    return "6"


def normalize_config(raw):
    """把原始 config（或部分 dict）规范为受管字段的完整配置。"""
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for key in MANAGED_KEYS:
        if key in raw and raw.get(key) is not None:
            out[key] = raw[key]
        else:
            out[key] = copy.deepcopy(DEFAULTS[key])
    out["win_fixed"] = _as_bool(out["win_fixed"], True)
    out["win_w"] = _as_int(out["win_w"], 273, 1, 10000)
    out["win_h"] = _as_int(out["win_h"], 519, 1, 10000)
    out["enter_game_wait"] = _as_int(out["enter_game_wait"], 10, 0, 300)
    out["qiehhao_batch"] = _as_int(out["qiehhao_batch"], 30, 1, 1000)
    out["soul_beast_times"] = _as_int(out["soul_beast_times"], 12, 1, 99)
    out["role_up_times"] = _as_int(out["role_up_times"], 0, 0, 200)
    for k in ("soul_road_guarantee_one", "sign_allow_add", "sign_add_all",
              "kill_exit_immediately", "soultrial_exit_immediately",
              "ring_enhance_once", "equip_enhance_once"):
        out[k] = _as_bool(out[k], DEFAULTS[k])
    years = [str(x) for x in _as_lines(out["soul_beast_years_checked"])]
    out["soul_beast_years_checked"] = [y for y in years if y in SOUL_BEAST_YEARS]
    if not out["soul_beast_years_checked"] and "soul_beast_years_checked" not in raw:
        out["soul_beast_years_checked"] = list(DEFAULT_SOUL_BEAST)
    out["backpack_cleanup_checked"] = [x for x in _as_lines(out["backpack_cleanup_checked"])
                                       if x in BACKPACK_OPTIONS]
    if "backpack_cleanup_checked" not in raw:
        out["backpack_cleanup_checked"] = list(BACKPACK_OPTIONS)
    out["hub_boss_double_seasons"] = [s for s in _as_lines(out["hub_boss_double_seasons"])
                                      if s in HUB_BOSS_SEASONS]
    out["hub_boss_double_items"] = [x for x in _as_lines(out["hub_boss_double_items"])
                                    if x in HUB_BOSS_ITEM_LABELS]
    wx = out["wishbox_select"] if isinstance(out["wishbox_select"], dict) else {}
    wish = {}
    for lv, _name, item_id, default_idx in BOX_LEVELS:
        key = str(item_id)
        allowed = [SOUL_HUN_ID[x] for x in SOUL_HUN_OPTIONS[:default_idx]]
        try:
            val = int(wx.get(key, DEFAULT_WISHBOX_SELECT[key]))
        except (TypeError, ValueError):
            val = DEFAULT_WISHBOX_SELECT[key]
        wish[key] = val if val in allowed else DEFAULT_WISHBOX_SELECT[key]
    out["wishbox_select"] = wish
    choice = str(out.get("material_gift_choice") or "魔晶").strip()
    out["material_gift_choice"] = choice if choice in ("魔晶", "御之星尘") else "魔晶"
    roles, seen = [], set()
    for x in (out["role_up_selection"] if isinstance(out["role_up_selection"], list) else []):
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if 0 <= n <= 4 and n not in seen:
            seen.add(n)
            roles.append(n)
    out["role_up_selection"] = roles or [0, 1, 2, 3, 4]
    wb = out["worldboss_cfg"] if isinstance(out["worldboss_cfg"], dict) else {}
    ids = []
    for x in (wb.get("ids") if isinstance(wb.get("ids"), list) else []):
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n in WORLD_BOSS_VALID_IDS and n not in ids:
            ids.append(n)
    out["worldboss_cfg"] = {"ids": ids}
    ds = out["daily_schedule_cfg"] if isinstance(out["daily_schedule_cfg"], dict) else {}
    out["daily_schedule_cfg"] = {
        "auto_start": (str(ds.get("auto_start") or "").strip()[:8] or "08:00"),
        "auto_stop": (str(ds.get("auto_stop") or "").strip()[:8] or "23:00"),
    }
    gb = out["gift_buy_cfg"] if isinstance(out["gift_buy_cfg"], dict) else {}
    out["gift_buy_cfg"] = {
        "mode": gb.get("mode") if gb.get("mode") in ("auto", "pick") else "auto",
        "picks": _as_lines(gb.get("picks")),
        "auto_count": _as_int(gb.get("auto_count", 2), 2, 1, 10),
        "allow_diamond": _as_bool(gb.get("allow_diamond"), False),
    }
    sub = out["subsidy_cfg"] if isinstance(out["subsidy_cfg"], dict) else {}
    out["subsidy_cfg"] = {"buy_week": _as_bool(sub.get("buy_week"), True),
                          "buy_month": _as_bool(sub.get("buy_month"), True)}
    tr = out["item_transfer_cfg"] if isinstance(out["item_transfer_cfg"], dict) else {}
    cats_raw = tr.get("categories")
    if cats_raw is None:
        cats = list(ITEM_TRANSFER_CATEGORIES)
    else:
        cats = [c for c in _as_lines(cats_raw) if c in ITEM_TRANSFER_CATEGORIES]
    out["item_transfer_cfg"] = {
        "enabled": _as_bool(tr.get("enabled"), False),
        "target": str(tr.get("target") or "").strip()[:120],
        "sources": _as_lines(tr.get("sources")),
        "categories": cats,
        "require_vip6": True,
    }
    hx = out["honor_exchange_cfg"] if isinstance(out["honor_exchange_cfg"], dict) else {}
    hx_out = {}
    for wuhun, picks in hx.items():
        if wuhun not in HONOR_SKILL_MAP:
            continue
        valid = HONOR_SKILL_MAP[wuhun]
        sel = []
        for p in _as_lines(picks):
            if p in valid and p not in sel:
                sel.append(p)
        if sel:
            hx_out[wuhun] = sel[:3]
    out["honor_exchange_cfg"] = hx_out
    hs = out["hub_send_cfg"] if isinstance(out["hub_send_cfg"], dict) else {}
    out["hub_send_cfg"] = {
        "enabled": _as_bool(hs.get("enabled"), True),
        "buy_relive": _as_bool(hs.get("buy_relive"), True),
        "relive_count": _as_int(hs.get("relive_count", 6), 6, 0, 99),
        "city_level": _norm_city(hs.get("city_level", "6")),
        "check_in_game": _as_bool(hs.get("check_in_game"), True),
    }
    hw = out["hub_world_boss_cfg"] if isinstance(out["hub_world_boss_cfg"], dict) else {}
    hw_items = _as_lines(hw.get("items") if isinstance(hw.get("items"), list) else [])
    out["hub_world_boss_cfg"] = {"items": [x for x in hw_items if x in HUB_WORLD_BOSS_OPTIONS]}
    ha = out["hub_auction_cfg"] if isinstance(out["hub_auction_cfg"], dict) else {}
    fmin = _as_int(ha.get("freq_min", 4), 4, 0, 60000)
    fmax = _as_int(ha.get("freq_max", 16), 16, 0, 60000)
    if fmin > fmax:
        fmin, fmax = fmax, fmin
    out["hub_auction_cfg"] = {
        "enabled": _as_bool(ha.get("enabled"), True),
        "freq_min": fmin, "freq_max": fmax,
    }
    sw = out["auto_switch_cfg"] if isinstance(out["auto_switch_cfg"], dict) else {}
    servers = _as_lines(sw.get("servers"))
    out["auto_switch_cfg"] = {
        "enabled": _as_bool(sw.get("enabled"), False),
        "servers": servers or list(DEFAULTS["auto_switch_cfg"]["servers"]),
        "loop_forever": _as_bool(sw.get("loop_forever"), True),
        "wait_after": _as_int(sw.get("wait_after", 10), 10, 0, 300),
        "load_timeout": _as_int(sw.get("load_timeout", 120), 120, 60, 600),
        "land_timeout": _as_int(sw.get("land_timeout", 150), 150, 30, 600),
    }
    ig = out["item_gift_cfg"] if isinstance(out["item_gift_cfg"], dict) else {}
    out["item_gift_cfg"] = {
        "enabled": _as_bool(ig.get("enabled"), False),
        "target_id": str(ig.get("target_id") or "").strip()[:80],
        "server": str(ig.get("server") or "").strip()[:80],
        "num": _as_int(ig.get("num", 1), 1, 1, 9999),
        "msg": str(ig.get("msg") or "").strip()[:120],
        "selected": _as_lines(ig.get("selected")),
    }
    ad = out["auto_draw_cfg"] if isinstance(out["auto_draw_cfg"], dict) else {}
    out["auto_draw_cfg"] = {
        "accounts": _as_int(ad.get("accounts", 10), 10, 1, 99),
        "target_big": _as_int(ad.get("target_big", 1), 1, 1, 99),
        "reward_pool": _as_lines(ad.get("reward_pool")),
        "configured": _as_bool(ad.get("configured"), False),
        "running": False,
    }
    return out


def resolve_config_path(path=None):
    if path:
        return Path(path)
    try:
        p = daily_config.config_path()
        if p:
            return Path(p)
    except Exception:
        pass
    return Path(daily_config.candidate_roots()[0]) / "客户端" / "config.json"


def load_file(path=None):
    p = resolve_config_path(path)
    try:
        data = json.loads(p.read_text("utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    return data, p


def load_settings(path=None):
    data, _ = load_file(path)
    return normalize_config(data)


def _atomic_write(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_settings(payload, path=None):
    """合并保存受管字段到 config.json，保留未受管字段。返回规范化后的受管配置。"""
    incom = payload.get("config") if isinstance(payload, dict) and isinstance(payload.get("config"), dict) else payload
    incom = incom if isinstance(incom, dict) else {}
    p = resolve_config_path(path)
    with daily_config.config_lock(p):
        data, p = load_file(path)
        cur = normalize_config(data)
        merged = copy.deepcopy(cur)
        for k in MANAGED_KEYS:
            if k in incom:
                merged[k] = incom[k]
        for dotted, val in incom.items():
            if isinstance(dotted, str) and "." in dotted and dotted.split(".")[0] in MANAGED_KEYS:
                _deep_set(merged, dotted, val)
        norm = normalize_config(merged)
        for k in MANAGED_KEYS:
            data[k] = norm[k]
        # 原版「中枢拍卖→调用频率」与拍卖许可中的随机间隔是同一项，双向同步避免改一边无效
        hub_touched = ("hub_auction_cfg" in incom
                       or any(isinstance(k, str) and k.startswith("hub_auction_cfg.")
                              for k in incom))
        if hub_touched:
            ha = norm["hub_auction_cfg"]
            ap_raw = data.get("auction_permit_cfg")
            ap = copy.deepcopy(ap_raw) if isinstance(ap_raw, dict) else {}
            ap["bid_interval_min_ms"] = ha["freq_min"]
            ap["bid_interval_max_ms"] = ha["freq_max"]
            data["auction_permit_cfg"] = ap
        _atomic_write(p, data)
    try:
        daily_config._load_config_cached.cache_clear()
    except Exception:
        pass
    return norm


def reset_tab(tab_id, path=None):
    if tab_id not in TAB_KEYS:
        raise ValueError(f"未知设置标签: {tab_id}")
    p = resolve_config_path(path)
    with daily_config.config_lock(p):
        data, p = load_file(path)
        cur = normalize_config(data)
        for k in TAB_KEYS[tab_id]:
            cur[k] = copy.deepcopy(DEFAULTS[k])
        for k in TAB_KEYS[tab_id]:
            data[k] = cur[k]
        _atomic_write(p, data)
    try:
        daily_config._load_config_cached.cache_clear()
    except Exception:
        pass
    return normalize_config(data)


# 仍无法校准/未实机验证、行内步骤会安全跳过的项目
BLOCKED_STEPS = {"hub_boss_challenge", "hub_boss_reward", "item_transfer", "hub_world_boss", "auto_switch_region"}


def safe_action(tab_id, action, payload=None, windows_open=0):
    """无服务端上下文时的安全回复：如实说明缺少窗口/执行上下文，绝不伪造成功。

    服务端 /api/more-settings/action 已接入真实执行层（live_actions / lottery / window_layout /
    account_store / item_statistics），本函数仅作为离线库调用的兜底并保持语义诚实。
    """
    payload = payload if isinstance(payload, dict) else {}
    action = str(action or "").strip()
    windows_open = int(windows_open or 0)
    if action in ("stop_switch", "stop"):
        return {"ok": False, "status": "idle", "blocked": False, "missing": [],
                "message": "当前没有运行中的自动换区/自动抽奖任务，无需停止"}
    if action == "one_key_config":
        return {"ok": True, "status": "config_only", "blocked": False, "missing": [],
                "message": "已按原版默认档位生成自选配置（仅本地配置，不执行抽奖）"}
    if action in ("refresh_accounts",):
        return {"ok": False, "status": "needs_runtime", "blocked": False,
                "missing": ["服务端账号库执行上下文"],
                "message": "刷新账号列表需要服务端账号库（离线调用不生成假账号列表）"}
    if action in ("refresh_items", "refresh_reward_pool", "refresh_goods", "refresh_catalog",
                  "apply_window_size"):
        if windows_open <= 0:
            return {"ok": False, "status": "no_windows", "blocked": False, "missing": [],
                    "message": "当前没有已打开的游戏窗口（或未连接执行层），无法执行；未读取也未修改游戏数据（未实机验证）"}
        return {"ok": False, "status": "needs_runtime", "blocked": False,
                "missing": ["服务端真实窗口执行上下文（live_actions/lottery）"],
                "message": f"检测到 {windows_open} 个窗口，但离线 safe_action 无真实执行上下文；请在界面由服务端执行（未实机验证）"}
    if action in ("start", "execute_once", "exchange_now", "cleanup_now", "send_once",
                  "world_boss_once"):
        step_map = {
            "transfer": "item_transfer", "farm": "hub_boss_reward",
            "switch": "auto_switch_region", "hub": "hub_world_boss",
        }
        sid = step_map.get(str(tab_id))
        if action == "send_once":
            sid = None
        if action == "world_boss_once":
            sid = "hub_world_boss"
        if sid and sid in BLOCKED_STEPS:
            missing = list(UNCALIBRATED.get(sid, ["真实界面探测与按钮坐标"]))
            return {"ok": False, "status": "blocked_uncalibrated", "blocked": True,
                    "missing": missing, "unverified": True,
                    "message": "未校准/未实机验证，不执行：" + "；".join(missing) + "。可先保存设置并在步骤列表中查看计划。"}
        if tab_id == "draw" and action == "start":
            missing = ["服务端 lottery 执行上下文（真实窗口/账号库）"]
        elif tab_id == "gift" and action == "start":
            missing = ["服务端 GIFT/lottery 执行上下文（真实窗口）"]
        else:
            missing = []
        if windows_open <= 0:
            return {"ok": False, "status": "no_windows", "blocked": False,
                    "missing": missing, "unverified": True,
                    "message": "当前没有已打开的游戏窗口（或未连接执行层），无法执行；未执行任何游戏操作（未实机验证）"}
        return {"ok": False, "status": "needs_runtime", "blocked": False,
                "missing": missing or ["服务端真实执行上下文"], "unverified": True,
                "message": "离线 safe_action 无服务端真实执行上下文，未执行任何游戏操作（未实机验证）"}
    return {"ok": False, "status": "unsupported", "blocked": True, "missing": [],
            "message": f"不支持的界面动作: {action}"}


def step_note(step_id):
    """既有步骤与更多设置字段的对应（用于 dry-run 计划展示，不改变既有执行器）。"""
    try:
        cfg = load_settings()
    except Exception:
        cfg = normalize_config({})
    if step_id == "hunshou":
        return f"魂兽森林设置：年份/神境 {len(cfg['soul_beast_years_checked'])} 项，挑战次数 {cfg['soul_beast_times']}"
    if step_id == "worldboss":
        ids = cfg["worldboss_cfg"]["ids"]
        return f"世界首领设置：勾选 {len(ids)}/19 只（{', '.join(str(x) for x in ids[:5])}{'…' if len(ids) > 5 else ''}）"
    if step_id == "role_up":
        return f"角色升级设置：角色 {[x + 1 for x in cfg['role_up_selection']]}，总次数 {cfg['role_up_times']}（0=升满）"
    if step_id == "daily_gift":
        g = cfg["gift_buy_cfg"]
        return f"每日礼包设置：方式 {g['mode']}，自动上限 {g['auto_count']}，允许钻石={g['allow_diamond']}（当前步骤只读，不购买）"
    if step_id == "allowance_subsidy":
        s = cfg["subsidy_cfg"]
        return f"魂师补贴设置：周卡={s['buy_week']} 月卡={s['buy_month']}（付费购买不执行，仅免费领取）"
    if step_id == "sign":
        return f"签到设置：允许补签={cfg['sign_allow_add']}，全部补签={cfg['sign_add_all']}"
    if step_id == "killcity":
        return f"杀戮之都设置：立即退出={cfg['kill_exit_immediately']}"
    if step_id == "soultrial":
        return f"神魂试炼设置：立即退出={cfg['soultrial_exit_immediately']}"
    if step_id == "backpack_cleanup":
        return f"背包清理设置：勾选 {len(cfg['backpack_cleanup_checked'])}/20 项"
    if step_id == "honor_exchange":
        picks = cfg["honor_exchange_cfg"]
        return f"荣誉兑换设置：已勾选 {sum(len(v) for v in picks.values())} 个技能书（{', '.join(picks.keys()) or '未指定武魂'}；执行器按「武魂+技能」匹配勾选项，未匹配则不购买；未实机验证）"
    if step_id == "ring_enhance":
        return f"强化设置：魂环强化只强化一次={cfg['ring_enhance_once']}"
    if step_id == "equip_enhance":
        return f"强化设置：装备强化只强化一次={cfg['equip_enhance_once']}"
    if step_id == "soul_road_normal":
        return f"斗罗之路设置：普通保底打一关={cfg['soul_road_guarantee_one']}"
    if step_id == "divpvp":
        h = cfg["hub_send_cfg"]
        return (f"中枢送人头设置：启用={h['enabled']}，优先城池={h['city_level']}，购买复活={h['buy_relive']}"
                f"×{h['relive_count']}（购买复活受付费门控不自动购买；步骤走现有只读评估，未实机验证）")
    if step_id == "auction_buy":
        return "中枢拍卖：使用「拍卖许可（威望）」卡片（独立威望门禁，不占钻石许可）；协议未实机验证"
    if step_id == "item_gift":
        return "物品赠送：已接入 GIFT 协议与 item_statistics 汇总，请在「自动抽奖→任务3 赠送」或「更多设置→物品赠送」执行（行内步骤不重复执行；未实机验证）"
    if step_id == "auto_draw":
        return "自动抽奖：已接入 lottery 执行层，请在「自动抽奖」窗口或「更多设置→自动抽奖」执行（行内步骤不重复执行；未实机验证）"
    if step_id in UNCALIBRATED:
        return f"{step_id}：未校准/未实机验证，默认不执行（缺：" + "；".join(UNCALIBRATED[step_id]) + "）"
    return ""


def plan_for_step(step_id):
    note = step_note(step_id)
    if not note:
        return None
    return {"step": step_id, "note": note,
            "uncalibrated": bool(step_id in BLOCKED_STEPS)}


def self_test():
    ok = True
    details = []

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append(msg)
        else:
            ok = False
            details.append("FAIL: " + msg)

    sc = schema()
    ids = [t["id"] for t in sc["tabs"]]
    check(ids == ["daily", "farm", "backpack", "transfer", "honor", "hub", "switch", "gift", "draw"],
          "9 个品类标签齐全且顺序与原版一致")
    labels = [t["label"] for t in sc["tabs"]]
    check(labels == ["日常设置", "刷怪设置", "背包清理", "物品整理", "荣誉兑换", "中枢设置", "自动换区", "物品赠送", "自动抽奖"],
          "9 个标签中文名逐字匹配原版")
    check(sc["dialog_title"] == "更多设置（日常设置 / 中枢设置 / 背包清理）"
          and sc["dialog_size"] == {"w": 920, "h": 720},
          "更多设置弹窗标题为原版陈旧三段式、尺寸 920×720")
    all_keys = set()
    for t in sc["tabs"]:
        for sec in t["sections"]:
            all_keys.update(sec.get("extra_keys", []))
            for f in sec["fields"]:
                if f.get("key"):
                    all_keys.add(f["key"].split(".")[0])
                for meta in ("box_key", "out_key"):
                    if f.get(meta):
                        all_keys.add(f[meta])
    check(set(MANAGED_KEYS).issubset(all_keys), "所有受管 config 字段均在 schema 中可配置")

    d = normalize_config({})
    check(d["win_fixed"] is True and d["win_w"] == 273 and d["win_h"] == 519
          and d["enter_game_wait"] == 10 and d["qiehhao_batch"] == 30
          and d["daily_schedule_cfg"] == {"auto_start": "08:00", "auto_stop": "23:00"}
          and len(d["worldboss_cfg"]["ids"]) == 19 and d["soul_beast_times"] == 12
          and len(d["soul_beast_years_checked"]) == 10 and len(d["backpack_cleanup_checked"]) == 20,
          "默认值对齐原版（273×519/08:00-23:00/等待10/批量30/19只世界首领/20项清理）")
    check(d["subsidy_cfg"] == {"buy_week": True, "buy_month": True},
          "魂师补贴两项默认勾选")
    # 数据错误修正断言
    check(len(HUB_BOSS_SEASONS) == 13 and HUB_BOSS_SEASONS[-1] == "第13赛季"
          and len(HUB_BOSS_SEASON_ITEMS) == 13
          and sum(len(s["items"]) for s in HUB_BOSS_SEASON_ITEMS) == 268,
          "刷怪设置 13 个赛季共 268 项")
    check(len(HONOR_WUHUN) == 54 and HONOR_WUHUN[0]["name"] == "修罗神"
          and [s["name"] for s in HONOR_WUHUN[0]["skills"]] == ["剑", "噬", "戮"]
          and [s["price"] for s in HONOR_WUHUN[0]["skills"]] == [500, 800, 1200],
          "荣誉兑换 54 个武魂（修罗神 剑500/噬800/戮1200）")
    check(ITEM_TRANSFER_CATEGORIES == [
        "斗铠", "秘法", "圣物", "龙丹", "源晶", "本源", "权柄", "神器", "机甲",
        "模组", "宝具", "辉石", "真髓", "纹石", "至宝", "宝玉", "龙骸", "魂印"],
        "物品整理 18 类含 宝玉/龙骸")
    check(len(HUB_WORLD_BOSS_OPTIONS) == 10
          and HUB_WORLD_BOSS_OPTIONS[0] == "生命之神[10万年]"
          and "嫉妒之神[40万年]" in HUB_WORLD_BOSS_OPTIONS
          and not any("之树" in x or "破炉" in x for x in HUB_WORLD_BOSS_OPTIONS),
          "神界大陆 9 个「之神」+ 采集神界符文（无之树/破炉）")
    check(d["hub_world_boss_cfg"]["items"] == []
          and d["hub_send_cfg"]["enabled"] is True and d["hub_send_cfg"]["buy_relive"] is True
          and d["hub_send_cfg"]["relive_count"] == 6 and d["hub_send_cfg"]["city_level"] == "6"
          and d["hub_auction_cfg"] == {"enabled": True, "freq_min": 4, "freq_max": 16},
          "中枢默认值对齐（神界Boss 全不勾 / 送人头启用+购复活+6次+6级 / 拍卖启用+4~16ms）")
    subsidy_labels = [f["label"] for sec in sc["tabs"][0]["sections"]
                      if sec["id"] == "subsidy" for f in sec["fields"]]
    check(any("18元" in x and "周卡" in x for x in subsidy_labels)
          and any("45元" in x and "月卡" in x for x in subsidy_labels),
          "魂师补贴价格方向正确（18元周卡 / 45元月卡）")
    check(len(ORIGINAL_DAILY_TASKS) == 43 and ORIGINAL_DAILY_TASKS[-1]["display"] == "自动换区"
          and all(t["default_checked"] for t in ORIGINAL_DAILY_TASKS[:33])
          and not any(t["default_checked"] for t in ORIGINAL_DAILY_TASKS[33:38])
          and all(t["default_checked"] for t in ORIGINAL_DAILY_TASKS[38:42])
          and not ORIGINAL_DAILY_TASKS[42]["default_checked"],
          "43 项任务与默认勾选态对齐原版（34~38/自动换区不勾）")

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "config.json"
        base = {"unknown_keep": {"a": 1}, "task_checked": ["sign"], "sim": 0.9}
        base.update({k: copy.deepcopy(v) for k, v in DEFAULTS.items()})
        base["soul_beast_years_checked"] = ["100年", "400年", "800年"]
        p.write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")
        cfg = load_settings(p)
        check(cfg["win_w"] == 273 and cfg["soul_beast_years_checked"] == ["100年", "400年", "800年"],
              "读取现有 config 保留魂兽森林勾选")
        saved = save_settings({"enter_game_wait": 7, "qiehhao_batch": 12,
                               "soul_beast_years_checked": ["1000年", "海神之境"],
                               "role_up_selection": [1, 1, 9, 2], "role_up_times": 5,
                               "gift_buy_cfg": {"mode": "pick", "picks": ["魂石礼包"], "auto_count": 3, "allow_diamond": True},
                               "subsidy_cfg": {"buy_week": False, "buy_month": False},
                               "sign_allow_add": True, "kill_exit_immediately": True,
                               "soultrial_exit_immediately": True,
                               "hub_boss_double_seasons": ["第1赛季"], "hub_boss_double_items": ["百锻石 Q3"],
                               "backpack_cleanup_checked": ["出售装备", "出售道具"],
                               "item_transfer_cfg": {"enabled": True, "target": "目标号", "categories": ["斗铠", "非法类别"]},
                               "honor_exchange_cfg": {"修罗神": ["剑", "噬", "戮", "剑"], "未知武魂": ["x"]},
                               "hub_send_cfg": {"enabled": True, "buy_relive": True, "relive_count": 9, "city_level": 9},
                               "hub_world_boss_cfg": {"items": ["生命之神[10万年]", "不存在"]},
                               "hub_auction_cfg": {"enabled": True, "freq_min": 20, "freq_max": 5},
                               "auto_switch_cfg": {"enabled": True, "servers": ["青春·海神38服", "青春·海神37服"],
                                                   "wait_after": 15, "load_timeout": 100, "land_timeout": 180},
                               "item_gift_cfg": {"enabled": True, "target_id": "1001", "server": "S1", "num": 2, "msg": "hi"},
                               "auto_draw_cfg": {"accounts": 4, "target_big": 2}}, p)
        data = json.loads(p.read_text("utf-8"))
        check(saved["enter_game_wait"] == 7 and saved["qiehhao_batch"] == 12
              and saved["gift_buy_cfg"]["auto_count"] == 3 and saved["gift_buy_cfg"]["allow_diamond"] is True
              and saved["sign_allow_add"] is True and saved["kill_exit_immediately"] is True
              and saved["soultrial_exit_immediately"] is True,
              "保存/读取多字段（日常设置）往返正确")
        check(saved["role_up_selection"] == [1, 2] and saved["role_up_times"] == 5
              and saved["soul_beast_years_checked"] == ["1000年", "海神之境"],
              "角色选择去重/范围限制，魂兽勾选保留")
        check(saved["item_transfer_cfg"]["categories"] == ["斗铠"]
              and saved["honor_exchange_cfg"] == {"修罗神": ["剑", "噬", "戮"]}
              and saved["hub_send_cfg"]["city_level"] == "6" and saved["hub_send_cfg"]["relive_count"] == 9
              and saved["hub_world_boss_cfg"]["items"] == ["生命之神[10万年]"]
              and saved["hub_auction_cfg"] == {"enabled": True, "freq_min": 5, "freq_max": 20},
              "物品整理/荣誉兑换(最多3)/中枢送人头/神界大陆/拍卖频率交换 规范正确")
        check(saved["auto_switch_cfg"]["servers"] == ["青春·海神38服", "青春·海神37服"]
              and saved["item_gift_cfg"]["num"] == 2 and saved["auto_draw_cfg"]["accounts"] == 4
              and saved["hub_boss_double_items"] == ["百锻石 Q3"]
              and saved["backpack_cleanup_checked"] == ["出售装备", "出售道具"],
              "自动换区/物品赠送/自动抽奖/刷怪/背包清理 保存正确")
        check(data.get("unknown_keep") == {"a": 1} and data.get("task_checked") == ["sign"]
              and data.get("sim") == 0.9,
              "保存不破坏未受管字段（task_checked/sim/未知字段）")
        reset = reset_tab("daily", p)
        check(reset["enter_game_wait"] == 10 and reset["qiehhao_batch"] == 30
              and reset["soul_beast_years_checked"] == DEFAULT_SOUL_BEAST
              and reset["worldboss_cfg"]["ids"] == [o["value"] for o in WORLD_BOSS_OPTIONS],
              "按页恢复默认（日常设置）")
        reset2 = reset_tab("gift", p)
        check(reset2["item_gift_cfg"]["enabled"] is False and reset2["item_gift_cfg"]["num"] == 1
              and reset2["item_transfer_cfg"]["target"] == "目标号",
              "恢复默认只影响当前页")
        txt = p.read_text("utf-8")
        check("token=" not in txt and "sign=" not in txt, "配置写入不含链接/token 明文")
    # 动作标签不再保留「未接入」占位；未实机验证项必须在 schema 中标注
    labels_all = []
    unverified_actions = []
    for t in sc["tabs"]:
        for sec in t["sections"]:
            for a in sec.get("actions") or []:
                labels_all.append(a.get("label", ""))
                if a.get("unverified"):
                    unverified_actions.append((t["id"], a.get("action")))
    check(not any("未接入" in x for x in labels_all), "9 个标签的动作标签不再保留「未接入」占位")
    check(len(unverified_actions) >= 12, "无法实机验证的执行动作均在界面标注 unverified（未实机验证）")
    for tab, act in (("transfer", "start"), ("farm", "start")):
        r = safe_action(tab, act)
        check(r["blocked"] and not r["ok"] and r["status"] == "blocked_uncalibrated"
              and r["missing"] and "未校准" in r["message"],
              f"{tab}/{act} 在无执行层时仍如实拦截并给中文原因")
    for tab, act in (("gift", "start"), ("draw", "start")):
        r = safe_action(tab, act)
        check(not r["ok"] and r["status"] == "no_windows" and "没有已打开的游戏窗口" in r["message"]
              and not r["blocked"], f"{tab}/{act} 无窗口时如实报未执行而非伪造成功")
    r_stop = safe_action("switch", "stop_switch")
    check(not r_stop["ok"] and r_stop["status"] == "idle" and "没有运行中" in r_stop["message"],
          "停止换区在无运行任务时如实返回 idle")
    r_refresh = safe_action("draw", "refresh_reward_pool")
    check(not r_refresh["ok"] and r_refresh["status"] == "no_windows" and "未读取" in r_refresh["message"],
          "刷新奖励池在离线/无窗口时如实说明未读取")
    r_apply = safe_action("daily", "apply_window_size", windows_open=1)
    check(not r_apply["ok"] and r_apply["status"] == "needs_runtime",
          "应用窗口大小在离线上下文如实要求服务端执行")
    r_onekey = safe_action("draw", "one_key_config")
    check(r_onekey["ok"] and r_onekey["status"] == "config_only", "一键配置为纯本地配置动作")
    plan = {sid: plan_for_step(sid) for sid in
            ("hunshou", "worldboss", "role_up", "daily_gift", "allowance_subsidy", "sign",
             "killcity", "soultrial", "backpack_cleanup", "honor_exchange", "ring_enhance",
             "equip_enhance", "soul_road_normal", "divpvp", "auction_buy",
             "item_transfer", "auto_draw", "item_gift")}
    check(all(plan[s] and plan[s]["note"] for s in plan), "18 步骤均有更多设置计划说明")
    check(plan["item_transfer"]["uncalibrated"] and not plan["auto_draw"]["uncalibrated"]
          and "自动抽奖：已接入 lottery 执行层" in plan["auto_draw"]["note"]
          and "未实机验证" in plan["auto_draw"]["note"],
          "未校准步骤与已接入但未实机验证步骤区分清晰")
    check(plan_for_step("sign") is not None and "签到设置" in plan_for_step("sign")["note"],
          "签到设置映射到既有 sign 步骤")
    return ok, details
