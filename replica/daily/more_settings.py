"""原版「更多设置」9 个品类：schema、配置读写、动作占位与步骤映射。

来源：用户提供的原版操作视频（62.97s，1280×736，30fps）逐帧识别，帧号对应关系：
  1fps 抽帧 f_NNN 对应 t = (NNN-1) 秒。
  - 日常设置：f_013–f_027（t=12–26s）
  - 刷怪设置（中枢BOSS奖励设置）：f_028–f_036（t=27–35s）
  - 背包清理：f_037–f_040（t=36–39s）
  - 物品整理：f_041–f_042（t=40–41s）
  - 荣誉兑换：f_043–f_047（t=42–46s）
  - 中枢设置：f_048–f_057（t=47–56s）
  - 自动换区：f_058（t=57s）
  - 物品赠送：f_059–f_061（t=58–60s）
  - 自动抽奖：f_062（t=61s）
对照依据：docs/13 §3（35 个 config 字段）、§4（原版 _guard_boot.py 静态清单；工作区无该文件）、
docs/13 §2（task_checked 43 项）。未校准能力绝不盲点，仅保存设置/输出计划/中文提示。
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
import time
from pathlib import Path

from . import config as daily_config

CURRENCY_NOTE = "本工具不启动/停止原版宿主 exe；定时启动/停止由控制台「定时运行」调度替代。"

# 原版 config.json 字段（部分在本项目已存在）+ 本模块新增字段
MANAGED_KEYS = [
    # 日常设置
    "win_w", "win_h", "enter_game_wait", "qiehhao_batch",
    "daily_schedule_cfg", "soul_beast_years_checked", "soul_beast_times",
    "worldboss_cfg", "soul_road_guarantee_one", "role_up_selection", "role_up_times",
    "gift_buy_cfg", "subsidy_cfg", "sign_allow_add", "sign_add_all",
    "kill_exit_immediately", "soultrial_exit_immediately",
    "ring_enhance_once", "equip_enhance_once",
    # 刷怪设置
    "hub_boss_double_seasons", "hub_boss_double_items",
    # 背包清理
    "backpack_cleanup_checked",
    # 物品整理
    "item_transfer_cfg",
    # 荣誉兑换
    "honor_exchange_cfg",
    # 中枢设置
    "hub_send_cfg", "hub_world_boss_cfg",
    # 自动换区
    "auto_switch_cfg",
    # 物品赠送
    "item_gift_cfg",
    # 自动抽奖
    "auto_draw_cfg",
]

SOUL_BEAST_YEARS = [
    "100年", "400年", "800年", "1000年", "1200年", "1400年", "1500年", "1600年",
    "1800年", "1900年", "2000年", "2200年", "2400年", "2600年", "2800年", "2900年",
    "3000年", "3100年", "3200年", "3300年", "3400年", "3500年",
    "天使之境", "罗刹之境", "海神之境",
]
# 视频 f_020–f_021 可见 19 个世界首领，与 config.json worldboss_cfg.ids 一致
WORLD_BOSS_OPTIONS = [
    {"value": 20301, "label": "曼陀罗蛇800年", "group": "丛林猛兽"},
    {"value": 20302, "label": "凤尾鸡冠蛇1200年", "group": "丛林猛兽"},
    {"value": 20303, "label": "大地之王1500年", "group": "丛林猛兽"},
    {"value": 20304, "label": "人面魔蛛1700年", "group": "丛林猛兽"},
    {"value": 20305, "label": "鬼藤1000年", "group": "丛林猛兽"},
    {"value": 20306, "label": "嗜血狼盗1400年", "group": "丛林猛兽"},
    {"value": 20307, "label": "粉红娘娘1600年", "group": "丛林猛兽"},
    {"value": 20308, "label": "泰坦巨猿1800年", "group": "丛林猛兽"},
    {"value": 20401, "label": "曼陀罗蛇2000年", "group": "洪荒异兽"},
    {"value": 20402, "label": "凤尾鸡冠蛇2400年", "group": "洪荒异兽"},
    {"value": 20403, "label": "大地之王2800年", "group": "洪荒异兽"},
    {"value": 20404, "label": "人面魔蛛3200年", "group": "洪荒异兽"},
    {"value": 20405, "label": "鬼藤2200年", "group": "洪荒异兽"},
    {"value": 20406, "label": "嗜血狼盗2600年", "group": "洪荒异兽"},
    {"value": 20407, "label": "粉红娘娘3000年", "group": "洪荒异兽"},
    {"value": 20408, "label": "泰坦巨猿3400年", "group": "洪荒异兽"},
    {"value": 20501, "label": "曼陀罗蛇3400年", "group": "上古神兽"},
    {"value": 20502, "label": "凤尾鸡冠蛇3400年", "group": "上古神兽"},
    {"value": 20503, "label": "鬼藤3400年", "group": "上古神兽"},
]
BACKPACK_OPTIONS = [
    "出售装备", "出售道具", "经验丹使用", "20钻石使用", "金币使用", "魂币使用",
    "魂印使用", "兽魂宝箱开启", "强化材料礼包开启", "幸运宝箱开启", "兽魂礼包开启",
    "材料宝箱开启", "青春礼包使用", "中枢随机箱开启", "圣堂宝箱开启", "威望宝箱开启",
    "青春彩票使用", "贡献使用", "龙芝叶放入仓库", "装备入库",
]
ITEM_TRANSFER_CATEGORIES = [
    "斗铠", "秘法", "圣物", "龙丹", "源晶", "本源", "权柄", "神器", "机甲",
    "模组", "宝具", "辉石", "真髓", "纹石", "至宝", "宝宝", "龙核", "魂印",
]
HONOR_WUHUN = [
    {"name": "修罗神", "calibrated": True,
     "skills": [{"name": "剑", "price": 500}, {"name": "戟", "price": 1200},
                {"name": "锤", "price": 800}]},
    {"name": "六翼天使", "calibrated": True,
     "skills": [{"name": "圣裁", "price": 500}, {"name": "万阳凌灭", "price": 1200},
                {"name": "天使神威", "price": 800}, {"name": "圣曜不灭", "price": 500},
                {"name": "天使冲击", "price": 800}, {"name": "天使光羽", "price": 1200}]},
    {"name": "九心海棠", "calibrated": True,
     "skills": [{"name": "生命绽放", "price": 500}, {"name": "治疗之触", "price": 1200},
                {"name": "移花接木", "price": 800}, {"name": "落叶无情", "price": 500},
                {"name": "新芽之护", "price": 800}, {"name": "花影婆娑", "price": 1200}]},
    {"name": "板甲巨犀", "calibrated": False, "skills": []},
    {"name": "蓝龙", "calibrated": False, "skills": []},
    {"name": "香肠神牛", "calibrated": False, "skills": []},
    {"name": "天狐", "calibrated": False, "skills": []},
    {"name": "月刃", "calibrated": False, "skills": []},
    {"name": "海神", "calibrated": False, "skills": []},
]
HUB_WORLD_BOSS_OPTIONS = [
    "生命之树[10万年]", "黑暗之树[20万年]", "死亡之树[30万年]", "破炉之树[40万年]",
    "毁灭之树[50万年]", "邪恶之树[60万年]", "极冰之树[100万年]", "空间之树[200万年]",
    "烈焰之树[300万年]", "采集神界符文",
]
HUB_BOSS_SEASONS = [f"第{i}赛季" for i in range(1, 16)]

DEFAULT_SOUL_BEAST = ["100年", "400年", "800年", "1000年", "1200年", "1400年",
                      "1500年", "1600年", "1800年", "1900年"]

DEFAULTS = {
    "win_w": 273, "win_h": 519,
    "enter_game_wait": 10, "qiehhao_batch": 30,
    "daily_schedule_cfg": {"auto_start": "", "auto_stop": ""},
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
    "item_transfer_cfg": {"enabled": False, "target": "", "categories": [], "require_vip6": True},
    "honor_exchange_cfg": {},
    "hub_send_cfg": {"enabled": False, "buy_relive": False, "relive_count": 9,
                     "city_level": 6, "check_in_game": True},
    "hub_world_boss_cfg": {"items": list(HUB_WORLD_BOSS_OPTIONS)},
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
    "daily": ["win_w", "win_h", "daily_schedule_cfg", "enter_game_wait", "qiehhao_batch",
              "soul_beast_years_checked", "soul_beast_times", "worldboss_cfg",
              "soul_road_guarantee_one", "role_up_selection", "role_up_times",
              "gift_buy_cfg", "subsidy_cfg", "sign_allow_add", "sign_add_all",
              "kill_exit_immediately", "soultrial_exit_immediately",
              "ring_enhance_once", "equip_enhance_once"],
    "farm": ["hub_boss_double_seasons", "hub_boss_double_items"],
    "backpack": ["backpack_cleanup_checked"],
    "transfer": ["item_transfer_cfg"],
    "honor": ["honor_exchange_cfg"],
    "hub": ["hub_send_cfg", "hub_world_boss_cfg"],
    "switch": ["auto_switch_cfg"],
    "gift": ["item_gift_cfg"],
    "draw": ["auto_draw_cfg"],
}

TABS = [
    {
        "id": "daily", "label": "日常设置",
        "title": "更多设置（日常设置）",
        "source_frames": "f_013–f_027（t=12–26s）",
        "summary": "窗口大小 / 定时启动停止 / 进入游戏等待 / 切号批量开窗 / 魂兽森林 / 世界首领 / 斗罗之路 / 角色升级 / 每日礼包 / 魂师补贴 / 签到 / 杀戮之都 / 神境试炼 / 强化",
        "sections": [
            {"id": "window", "title": "窗口大小",
             "fields": [
                 {"key": "win_w", "type": "reference", "label": "固定 273×519 / 自定义大小（只读展示）",
                  "text": "宽 273（在「窗口布局」卡片设置宽/高/缩放/自动平铺，默认 273×519）"},
                 {"key": "win_h", "type": "reference", "label": "窗口高（只读展示）",
                  "text": "高 519（在「窗口布局」卡片设置宽/高/缩放/自动平铺，默认 273×519）"},
             ], "note": "软件渲染/浏览器内核为客户专有宿主选项；本工具在「窗口布局」选择 app 模式/系统 Chrome。"},
            {"id": "schedule", "title": "定时启动 / 停止脚本",
             "fields": [
                 {"key": "daily_schedule_cfg.auto_start", "type": "time", "label": "每天自动启动时间（如 05:00）"},
                 {"key": "daily_schedule_cfg.auto_stop", "type": "time", "label": "每天自动停止时间（如 23:00）"},
             ], "note": "视频说明：需勾选窗口列表底部「定时」才生效；" + CURRENCY_NOTE},
            {"id": "enter", "title": "进入游戏等待 / 切号批量开窗",
             "fields": [
                 {"key": "enter_game_wait", "type": "number", "label": "进入游戏完成后等待秒数（0=不等，原版 7）", "min": 0, "max": 3600},
                 {"key": "qiehhao_batch", "type": "number", "label": "切号循环批量开窗口数（默认 30）", "min": 1, "max": 200},
             ], "note": "视频说明：分组1不足时从分组2补齐；本工具按账号库启用账号与并发数运行，批量开窗数仅保存供规划。"},
            {"id": "soulbeast", "title": "魂兽森林设置（勾选要挑战的年份/神境）",
             "fields": [
                 {"key": "soul_beast_years_checked", "type": "multi", "label": "年份/神境（按勾选顺序）", "options": SOUL_BEAST_YEARS},
                 {"key": "soul_beast_times", "type": "number", "label": "挑战次数", "min": 1, "max": 999},
             ], "note": "视频 f_017–f_018：共 25 个年份/神境；已接入既有 hunshou 步骤(dry-run 展示勾选配置)。"},
            {"id": "worldboss", "title": "世界首领设置（只打无归属的怪）",
             "fields": [
                 {"key": "worldboss_cfg.ids", "type": "multi", "label": "首领列表（按勾选顺序）", "options": WORLD_BOSS_OPTIONS},
             ], "note": "视频 f_019–f_021：丛林猛兽 8 / 洪荒异兽 8 / 上古神兽 3，共 19 只；已接入既有 worldboss 步骤。"},
            {"id": "soulroad", "title": "斗罗之路设置",
             "fields": [
                 {"key": "soul_road_guarantee_one", "type": "bool", "label": "斗罗之路普通保底打一关（全通关的号也打一次，默认关闭）"},
             ], "note": "视频 f_021–f_022；既有 soul_road_normal 仍按已实机验证流程执行，本开关写入配置。"},
            {"id": "roleup", "title": "角色升级设置（勾选要升级的角色）",
             "fields": [
                 {"key": "role_up_selection", "type": "multi", "label": "角色（角色1~角色5）",
                  "options": [{"value": i, "label": f"角色{i + 1}"} for i in range(5)]},
                 {"key": "role_up_times", "type": "number", "label": "总升级次数（0=升满）", "min": 0, "max": 99999},
             ], "note": "视频 f_022；既有 role_up 步骤已实机验证，角色勾选/次数写入配置并在 dry-run 中展示。"},
            {"id": "dailygift", "title": "每日礼包购买设置",
             "fields": [
                 {"key": "gift_buy_cfg.mode", "type": "select", "label": "购买方式",
                  "options": [{"value": "auto", "label": "自动买满（默认）"}, {"value": "pick", "label": "按下方勾选购买"}]},
                 {"key": "gift_buy_cfg.auto_count", "type": "number", "label": "自动购买上限（个）", "min": 0, "max": 50},
                 {"key": "gift_buy_cfg.allow_diamond", "type": "bool", "label": "允许花费钻石购买（默认关闭，需钻石消费许可）"},
                 {"key": "gift_buy_cfg.picks", "type": "lines", "label": "按勾选购买（每行一个礼包名，如 魂石礼包1 / 荣誉礼包2）"},
             ], "note": "视频 f_023–f_024：魂石礼包4档/荣誉礼包2档/兽魂礼包/黑市礼包/玄玉手礼包/魂石礼包；本项目 daily_gift 仍为只读（gated 不买），真实自动购买未校准。"},
            {"id": "subsidy", "title": "魂师补贴购买设置",
             "fields": [
                 {"key": "subsidy_cfg.buy_week", "type": "bool", "label": "购买周卡（45元，付费）"},
                 {"key": "subsidy_cfg.buy_month", "type": "bool", "label": "购买月卡（18元，付费）"},
             ], "note": "视频 f_025：均为付费购买；本项目 allowance_subsidy 仅在已购/免费可领时领取，绝不动付费购买按钮。"},
            {"id": "sign", "title": "签到设置",
             "fields": [
                 {"key": "sign_allow_add", "type": "bool", "label": "允许补签"},
                 {"key": "sign_add_all", "type": "bool", "label": "可补签时全部补签"},
             ], "note": "视频 f_025；既有 sign 步骤按已实机验证流程执行，设置写入配置。"},
            {"id": "killcity", "title": "杀戮之都设置",
             "fields": [
                 {"key": "kill_exit_immediately", "type": "bool", "label": "进入后立即退出（不做停留）"},
             ], "note": "视频 f_025；既有 killcity 步骤已实机验证，设置写入配置。"},
            {"id": "soultrial", "title": "神境试炼设置",
             "fields": [
                 {"key": "soultrial_exit_immediately", "type": "bool", "label": "进入后立即退出（不做停留）"},
             ], "note": "视频 f_026；既有 soultrial 步骤已实机验证，设置写入配置。"},
            {"id": "enhance", "title": "强化设置",
             "fields": [
                 {"key": "ring_enhance_once", "type": "bool", "label": "魂环强化只点一次"},
                 {"key": "equip_enhance_once", "type": "bool", "label": "装备强化只点一次"},
             ], "note": "视频 f_026；既有 ring_enhance/equip_enhance 已读取对应配置。"},
        ],
    },
    {
        "id": "farm", "label": "刷怪设置",
        "title": "更多设置（刷怪设置）",
        "source_frames": "f_028–f_036（t=27–35s）",
        "summary": "中枢BOSS奖励设置：按赛季勾选要双倍领取的物品",
        "sections": [
            {"id": "hubboss", "title": "中枢BOSS奖励设置·勾选双倍领取的物品（按赛季）",
             "fields": [
                 {"key": "hub_boss_double_seasons", "type": "multi", "label": "赛季（第1~第15赛季）", "options": HUB_BOSS_SEASONS},
                 {"key": "hub_boss_double_items", "type": "lines", "label": "双倍领取物品（每行一个；视频中逐赛季约 20~30 项复选框，完整清单待实机/源码校准）"},
             ], "note": "视频 f_028–f_036 可见：第1赛季 百锻石Q3/史莱克腰牌Q4/龙月图纸Q5/金阳之魂Q5/中枢经验丹Q3/神之合金宝箱Q6 等；勾选区含「赛季全选/全不选」。新增可选步骤 hub_boss_reward 默认关闭且标注未校准。"},
        ],
    },
    {
        "id": "backpack", "label": "背包清理",
        "title": "更多设置（背包清理）",
        "source_frames": "f_037–f_040（t=36–39s）",
        "summary": "背包清理设置：勾选允许清理/出售/开启/入库的项目",
        "sections": [
            {"id": "cleanup", "title": "背包清理设置·勾选允许清理的项目",
             "fields": [
                 {"key": "backpack_cleanup_checked", "type": "multi", "label": "清理项目（按视频与既有已实机验证项）", "options": BACKPACK_OPTIONS},
             ], "note": "视频 f_037 另有「魂骨吐纳设置（点击展开）」「开出物选择（点击展开）」两个展开项；本项目通过既有已实机验证的 cleanup.backpack_cleanup 读取本列表执行，未校准不新增子项。"},
        ],
    },
    {
        "id": "transfer", "label": "物品整理",
        "title": "更多设置（物品整理）",
        "source_frames": "f_041–f_042（t=40–41s）",
        "summary": "将多个账号的中枢养成物品交易到一个目标账号（需 VIP6）",
        "sections": [
            {"id": "transfer", "title": "物品整理·将多个账号的中枢养成物品交易到一个目标账号（需 VIP6）",
             "fields": [
                 {"key": "item_transfer_cfg.enabled", "type": "bool", "label": "启用物品整理（默认关闭，未校准）"},
                 {"key": "item_transfer_cfg.target", "type": "text", "label": "目标账号（别名/备注，仅本机配置）"},
                 {"key": "item_transfer_cfg.categories", "type": "multi", "label": "交易物品类别（勾选要转移的）", "options": ITEM_TRANSFER_CATEGORIES},
             ], "actions": [{"action": "refresh_accounts", "label": "刷新账号列表（未接入）"},
                             {"action": "start", "label": "开始整理（未校准）", "danger": True}],
             "note": "视频流程：刷新账号→选目标(c)→勾(cur)→选类别→开始整理；每个源账号依次发放给目标，目标同意后源锁物品，目标锁定，双方确认完成；VIP6 才能交易，同服/跨服均可。本项目仅保存配置与步骤入口（item_transfer，默认 gated/未校准），不自动交易。"},
        ],
    },
    {
        "id": "honor", "label": "荣誉兑换",
        "title": "更多设置（荣誉兑换）",
        "source_frames": "f_043–f_047（t=42–46s）",
        "summary": "荣誉兑换设置：每个武魂最多勾选 3 个专属技能书（本日限购 1 次，荣誉币 500/800/1200）",
        "sections": [
            {"id": "honor", "title": "荣誉兑换设置·商城→荣誉兑换页",
             "fields": [
                 {"key": "honor_exchange_cfg", "type": "honor", "label": "武魂专属技能书（每个武魂最多 3 个）", "options": HONOR_WUHUN},
             ], "note": "视频说明：只购买当前登录角色所属武魂下的勾选项；其他武魂勾选仅作配置保留；通用商品（深渊沉银/灵魔兽石/白银神秘）不买。已从视频逐字识别修罗神/六翼天使/九心海棠技能书；板甲巨犀/蓝龙/香肠神牛/天狐/月刃/海神仅见名称与选中态，技能表待校准。"},
        ],
    },
    {
        "id": "hub", "label": "中枢设置",
        "title": "更多设置（中枢设置）",
        "source_frames": "f_048–f_057（t=47–56s）",
        "summary": "中枢送人头（神界中枢）/ 神界大陆（跨服BOSS）/ 中枢拍卖（跨服一口价）",
        "sections": [
            {"id": "hub_send", "title": "中枢送人头（神界中枢）",
             "fields": [
                 {"key": "hub_send_cfg.enabled", "type": "bool", "label": "启用中枢送人头（记录配置；执行仍由既有只读 divpvp 步骤评估）"},
                 {"key": "hub_send_cfg.buy_relive", "type": "bool", "label": "开始时购买复活（付费项，需钻石消费许可且未校准，默认关闭）"},
                 {"key": "hub_send_cfg.relive_count", "type": "number", "label": "购买次数（原版 9）", "min": 0, "max": 99},
                 {"key": "hub_send_cfg.city_level", "type": "number", "label": "优先城池等级（1~6，原版 6）", "min": 1, "max": 6},
                 {"key": "hub_send_cfg.check_in_game", "type": "bool", "label": "先打开游戏「神界中枢战场」再启动"},
             ], "note": "视频 f_048/f_052：选城优先级 有号角→有交战→按等级；购买次数按设置强制、不看每日上限；本项目 divpvp 为只读评估，不购买复活/不参战。"},
            {"id": "hub_world", "title": "神界大陆（跨服BOSS）",
             "fields": [
                 {"key": "hub_world_boss_cfg.items", "type": "multi", "label": "勾选要挑战的跨服 BOSS", "options": HUB_WORLD_BOSS_OPTIONS},
             ], "actions": [{"action": "refresh_goods", "label": "刷新商品表（中枢拍卖·未接入）"}],
             "note": "视频 f_048–f_057：左列 生命之树[10万年]、死亡之树[30万年]、毁灭之树[50万年]、极冰之树[100万年]、烈焰之树[300万年]、采集神界符文；右列 黑暗之树[20万年]、破炉之树[40万年]、邪恶之树[60万年]、空间之树[200万年]。流程：按勾选顺序只进「存活且无人争夺」的怪；进图若归属已是别人立即退出换下一个；BOSS 被击杀、疲劳用尽（每天05:00重置共2次）或全部不可打时结束并返回主城。新增可选步骤 hub_world_boss 默认 gated/未校准；中枢拍卖使用「拍卖许可（威望）」卡片（已实现，独立威望门禁）。"},
        ],
    },
    {
        "id": "switch", "label": "自动换区",
        "title": "更多设置（自动换区）",
        "source_frames": "f_058（t=57s）",
        "summary": "自动换区（作为最后一个任务）：关闭窗口→用链接重开→拉区服表→选下一区服→进入游戏→重塑任务→再换",
        "sections": [
            {"id": "switch", "title": "自动换区（作为最后一个任务）",
             "fields": [
                 {"key": "auto_switch_cfg.enabled", "type": "bool", "label": "启用自动换区（作为最后一个任务，默认关闭/未校准）"},
                 {"key": "auto_switch_cfg.servers", "type": "lines", "label": "区服列表（每行一个，所有窗口共用同一顺序）"},
                 {"key": "auto_switch_cfg.loop_forever", "type": "bool", "label": "跑完最后一区：从头循环（无限）"},
                 {"key": "auto_switch_cfg.wait_after", "type": "number", "label": "换区后等待秒数（原版 10）", "min": 0, "max": 3600},
                 {"key": "auto_switch_cfg.load_timeout", "type": "number", "label": "页面加载超时秒数（原版 120）", "min": 30, "max": 600},
                 {"key": "auto_switch_cfg.land_timeout", "type": "number", "label": "落地超时秒数（原版 150）", "min": 30, "max": 900},
             ], "actions": [{"action": "stop_switch", "label": "停止换区"}],
             "note": "视频说明：窗口任务跑完立即给该窗口换区，不等待其他窗口；重开会重新分配 CDP 端口但窗口位置回原处；区服列表所有窗口共用、每个窗口独立记录换到第几个区。新增可选步骤 auto_switch_region 默认 gated/未校准（涉及关闭重开窗口与区服选择 UI 实测后再启用）。"},
        ],
    },
    {
        "id": "gift", "label": "物品赠送",
        "title": "更多设置（物品赠送）",
        "source_frames": "f_059–f_061（t=58–60s）",
        "summary": "物品赠送（背包/仓库/魂核）：填对方 ID/区服/数量/留言，在所有窗口找对方区服对应账号加好友并赠送",
        "sections": [
            {"id": "gift", "title": "物品赠送（背包 / 仓库 / 魂核）",
             "fields": [
                 {"key": "item_gift_cfg.enabled", "type": "bool", "label": "启用物品赠送（默认关闭/未校准）"},
                 {"key": "item_gift_cfg.target_id", "type": "text", "label": "对方 ID"},
                 {"key": "item_gift_cfg.server", "type": "text", "label": "对方区服"},
                 {"key": "item_gift_cfg.num", "type": "number", "label": "赠送数量（默认 1）", "min": 1, "max": 9999},
                 {"key": "item_gift_cfg.msg", "type": "text", "label": "留言"},
                 {"key": "item_gift_cfg.selected", "type": "lines", "label": "要赠送的物品（每行一个；对应 背包/仓库/魂核 分类）"},
             ], "actions": [{"action": "refresh_items", "label": "刷新物品（未接入）"},
                             {"action": "start", "label": "执行赠送（未校准）", "danger": True}],
             "note": "视频流程：1) 点「刷新物品」扫描所有窗口列出可赠送物品（背包/仓库/魂核）；2) 勾选物品填对方ID/区服/数量/留言；3) 在所有窗口找「对方区服」对应账号，用该账号加好友并赠送。新增可选步骤 item_gift 默认 gated/未校准，不自动赠送。"},
        ],
    },
    {
        "id": "draw", "label": "自动抽奖",
        "title": "更多设置（自动抽奖）",
        "source_frames": "f_062（t=61s）",
        "summary": "按钻石余额挑选账号，自动提交自选奖励 + 十连抽奖；抽到大奖的账号停止，其余继续",
        "sections": [
            {"id": "draw", "title": "自动抽奖",
             "fields": [
                 {"key": "auto_draw_cfg.accounts", "type": "number", "label": "参与账号数（按钻石排序，原版 10）", "min": 1, "max": 200},
                 {"key": "auto_draw_cfg.target_big", "type": "number", "label": "每号目标大奖数（原版 1）", "min": 1, "max": 100},
             ], "actions": [{"action": "refresh_reward_pool", "label": "刷新奖励池（未接入）"},
                             {"action": "one_key_config", "label": "一键配置（未接入）"},
                             {"action": "start", "label": "开始抽奖（未校准）", "danger": True},
                             {"action": "stop", "label": "停止"}],
             "note": "视频说明：按钻石余额挑选账号，自动提交自选奖励 + 十连抽奖；涉及钻石十连抽，需钻石消费许可与真实画面校准；新增可选步骤 auto_draw 默认 gated/未校准，不自动抽奖。"},
        ],
    },
]

# 未校准原因（真实执行会被跳过并输出中文原因）
UNCALIBRATED = {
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
        "guard_boot_present": False,
        "guard_boot_note": "工作区无 _guard_boot.py（gitignored 未随工作区保留）；对照依据为 docs/13 §4 静态摘要与 config.json 字段。",
        "version": "v1.9",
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


def normalize_config(raw):
    """把原始 config（或部分 dict）规范为受管字段的完整配置。"""
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for key in MANAGED_KEYS:
        if key in raw and raw.get(key) is not None:
            out[key] = raw[key]
        else:
            out[key] = copy.deepcopy(DEFAULTS[key])
    # 数值字段
    out["win_w"] = _as_int(out["win_w"], 273, 120, 1600)
    out["win_h"] = _as_int(out["win_h"], 519, 160, 3000)
    out["enter_game_wait"] = _as_int(out["enter_game_wait"], 10, 0, 3600)
    out["qiehhao_batch"] = _as_int(out["qiehhao_batch"], 30, 1, 200)
    out["soul_beast_times"] = _as_int(out["soul_beast_times"], 12, 1, 999)
    out["role_up_times"] = _as_int(out["role_up_times"], 0, 0, 99999)
    # 布尔字段
    for k in ("soul_road_guarantee_one", "sign_allow_add", "sign_add_all",
              "kill_exit_immediately", "soultrial_exit_immediately",
              "ring_enhance_once", "equip_enhance_once"):
        out[k] = _as_bool(out[k], DEFAULTS[k])
    # 列表字段
    years = [str(x) for x in _as_lines(out["soul_beast_years_checked"])]
    out["soul_beast_years_checked"] = years if years else list(DEFAULT_SOUL_BEAST)
    out["backpack_cleanup_checked"] = _as_lines(out["backpack_cleanup_checked"])
    out["hub_boss_double_seasons"] = [s for s in _as_lines(out["hub_boss_double_seasons"]) if s]
    out["hub_boss_double_items"] = _as_lines(out["hub_boss_double_items"])
    # 角色选择 0..4 去重保序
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
    # 子配置
    wb = out["worldboss_cfg"] if isinstance(out["worldboss_cfg"], dict) else {}
    ids = []
    for x in (wb.get("ids") if isinstance(wb.get("ids"), list) else []):
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n not in ids:
            ids.append(n)
    out["worldboss_cfg"] = {"ids": ids}
    ds = out["daily_schedule_cfg"] if isinstance(out["daily_schedule_cfg"], dict) else {}
    out["daily_schedule_cfg"] = {"auto_start": str(ds.get("auto_start") or "").strip()[:8],
                                 "auto_stop": str(ds.get("auto_stop") or "").strip()[:8]}
    gb = out["gift_buy_cfg"] if isinstance(out["gift_buy_cfg"], dict) else {}
    out["gift_buy_cfg"] = {
        "mode": gb.get("mode") if gb.get("mode") in ("auto", "pick") else "auto",
        "picks": _as_lines(gb.get("picks")),
        "auto_count": _as_int(gb.get("auto_count", 2), 2, 0, 50),
        "allow_diamond": _as_bool(gb.get("allow_diamond"), False),
    }
    sub = out["subsidy_cfg"] if isinstance(out["subsidy_cfg"], dict) else {}
    out["subsidy_cfg"] = {"buy_week": _as_bool(sub.get("buy_week"), False),
                          "buy_month": _as_bool(sub.get("buy_month"), False)}
    tr = out["item_transfer_cfg"] if isinstance(out["item_transfer_cfg"], dict) else {}
    out["item_transfer_cfg"] = {
        "enabled": _as_bool(tr.get("enabled"), False),
        "target": str(tr.get("target") or "").strip()[:120],
        "categories": [c for c in _as_lines(tr.get("categories")) if c in ITEM_TRANSFER_CATEGORIES],
        "require_vip6": True,
    }
    hx = out["honor_exchange_cfg"] if isinstance(out["honor_exchange_cfg"], dict) else {}
    hx_out = {}
    known = {g["name"]: [s["name"] for s in g["skills"]] for g in HONOR_WUHUN}
    for wuhun, picks in hx.items():
        if wuhun not in known:
            continue
        valid = known[wuhun]
        sel = [p for p in _as_lines(picks) if p in valid][:3]
        if sel:
            hx_out[wuhun] = sel
    out["honor_exchange_cfg"] = hx_out
    hs = out["hub_send_cfg"] if isinstance(out["hub_send_cfg"], dict) else {}
    out["hub_send_cfg"] = {
        "enabled": _as_bool(hs.get("enabled"), False),
        "buy_relive": _as_bool(hs.get("buy_relive"), False),
        "relive_count": _as_int(hs.get("relive_count", 9), 9, 0, 99),
        "city_level": _as_int(hs.get("city_level", 6), 6, 1, 6),
        "check_in_game": _as_bool(hs.get("check_in_game"), True),
    }
    hw = out["hub_world_boss_cfg"] if isinstance(out["hub_world_boss_cfg"], dict) else {}
    hw_items = _as_lines(hw.get("items") if isinstance(hw.get("items"), list) else [])
    out["hub_world_boss_cfg"] = {"items": [x for x in hw_items if x in HUB_WORLD_BOSS_OPTIONS]}
    sw = out["auto_switch_cfg"] if isinstance(out["auto_switch_cfg"], dict) else {}
    servers = _as_lines(sw.get("servers"))
    out["auto_switch_cfg"] = {
        "enabled": _as_bool(sw.get("enabled"), False),
        "servers": servers or list(DEFAULTS["auto_switch_cfg"]["servers"]),
        "loop_forever": _as_bool(sw.get("loop_forever"), True),
        "wait_after": _as_int(sw.get("wait_after", 10), 10, 0, 3600),
        "load_timeout": _as_int(sw.get("load_timeout", 120), 120, 30, 600),
        "land_timeout": _as_int(sw.get("land_timeout", 150), 150, 30, 900),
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
        "accounts": _as_int(ad.get("accounts", 10), 10, 1, 200),
        "target_big": _as_int(ad.get("target_big", 1), 1, 1, 100),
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
    data, p = load_file(path)
    cur = normalize_config(data)
    merged = copy.deepcopy(cur)
    for k in MANAGED_KEYS:
        if k in incom:
            merged[k] = incom[k]
    # 支持子字段点号写法（如 "gift_buy_cfg.auto_count"）
    for dotted, val in incom.items():
        if isinstance(dotted, str) and "." in dotted and dotted.split(".")[0] in MANAGED_KEYS:
            _deep_set(merged, dotted, val)
    norm = normalize_config(merged)
    for k in MANAGED_KEYS:
        data[k] = norm[k]
    _atomic_write(p, data)
    try:
        daily_config._load_config_cached.cache_clear()
    except Exception:
        pass
    return norm


def reset_tab(tab_id, path=None):
    if tab_id not in TAB_KEYS:
        raise ValueError(f"未知设置标签: {tab_id}")
    data, p = load_file(path)
    cur = normalize_config(data)
    for k in TAB_KEYS[tab_id]:
        cur[k] = copy.deepcopy(DEFAULTS[k])
    # 日常设置重置为当前 config 之外的原版推荐默认；角色选择等由 normalize 再规范
    for k in TAB_KEYS[tab_id]:
        data[k] = cur[k]
    _atomic_write(p, data)
    try:
        daily_config._load_config_cached.cache_clear()
    except Exception:
        pass
    return normalize_config(data)


def safe_action(tab_id, action, payload=None, windows_open=0):
    """原版「刷新/开始/停止」按钮的安全占位：不连接游戏、不交易、不抽奖、不赠送。"""
    payload = payload if isinstance(payload, dict) else {}
    action = str(action or "").strip()
    if action in ("stop_switch", "stop"):
        return {"ok": True, "status": "stopped", "blocked": False, "missing": [],
                "message": "已请求停止（当前没有运行中的自动换区/自动抽奖任务；真实任务启用前不会执行）"}
    if action in ("refresh_accounts", "refresh_items", "refresh_reward_pool",
                  "one_key_config", "refresh_goods", "refresh_catalog"):
        return {"ok": True, "status": "config_only", "blocked": False, "missing": [],
                "message": "未接入真实游戏窗口：仅在控制台保存配置/生成计划，不读取也不修改游戏数据（相关执行能力未校准，默认不执行）"}
    if action in ("start", "execute_once"):
        missing = list(UNCALIBRATED.get({
            "transfer": "item_transfer", "gift": "item_gift", "draw": "auto_draw",
            "farm": "hub_boss_reward", "switch": "auto_switch_region", "hub": "hub_world_boss",
        }.get(tab_id, ""), ["真实界面探测与按钮坐标"]))
        return {"ok": False, "status": "blocked_uncalibrated", "blocked": True,
                "missing": missing,
                "message": "未校准，不执行：" + "；".join(missing) + "。可先保存设置并在步骤列表中查看计划（默认不勾选/不执行）。"}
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
        return f"神境试炼设置：立即退出={cfg['soultrial_exit_immediately']}"
    if step_id == "backpack_cleanup":
        return f"背包清理设置：勾选 {len(cfg['backpack_cleanup_checked'])}/20 项"
    if step_id == "honor_exchange":
        picks = cfg["honor_exchange_cfg"]
        return f"荣誉兑换设置：已勾选 {sum(len(v) for v in picks.values())} 个技能书（{', '.join(picks.keys()) or '未指定武魂'}；技能书定向购买未校准，当前按已实机验证流程选最便宜项）"
    if step_id == "ring_enhance":
        return f"强化设置：魂环强化只点一次={cfg['ring_enhance_once']}"
    if step_id == "equip_enhance":
        return f"强化设置：装备强化只点一次={cfg['equip_enhance_once']}"
    if step_id == "soul_road_normal":
        return f"斗罗之路设置：普通保底打一关={cfg['soul_road_guarantee_one']}"
    if step_id == "divpvp":
        h = cfg["hub_send_cfg"]
        return (f"中枢送人头设置：启用={h['enabled']}，优先城池={h['city_level']}级，购买复活={h['buy_relive']}"
                f"×{h['relive_count']}（当前步骤只读评估，不购买/不参战）")
    if step_id == "auction_buy":
        return "中枢拍卖：使用「拍卖许可（威望）」卡片（独立威望门禁，不占钻石许可）"
    if step_id in UNCALIBRATED:
        return f"{step_id}：未校准，默认不执行（缺：" + "；".join(UNCALIBRATED[step_id]) + "）"
    return ""


def plan_for_step(step_id):
    note = step_note(step_id)
    if not note:
        return None
    return {"step": step_id, "note": note, "uncalibrated": bool(step_id in UNCALIBRATED)}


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
          "9 个视频品类标签齐全且顺序与视频一致")
    labels = [t["label"] for t in sc["tabs"]]
    check(labels == ["日常设置", "刷怪设置", "背包清理", "物品整理", "荣誉兑换", "中枢设置", "自动换区", "物品赠送", "自动抽奖"],
          "9 个标签中文名逐字匹配视频")
    check(all(t.get("source_frames") for t in sc["tabs"]), "每个标签标注来源帧号")
    all_keys = set()
    for t in sc["tabs"]:
        for sec in t["sections"]:
            for f in sec["fields"]:
                if not f["key"].startswith("__"):
                    all_keys.add(f["key"].split(".")[0])
    check(set(MANAGED_KEYS).issubset(all_keys), "所有受管 config 字段均在 schema 中可配置")
    d = normalize_config({})
    check(d["win_h"] == 519 and d["enter_game_wait"] == 10 and d["qiehhao_batch"] == 30
          and len(d["worldboss_cfg"]["ids"]) == 19 and d["soul_beast_times"] == 12
          and len(d["soul_beast_years_checked"]) == 10 and len(d["backpack_cleanup_checked"]) == 20,
          "默认值对齐原版 config/视频（273×519/等待10/批量30/19只世界首领/20项清理）")
    check(len(SOUL_BEAST_YEARS) == 25 and HUB_BOSS_SEASONS[-1] == "第15赛季"
          and len(HUB_WORLD_BOSS_OPTIONS) == 10 and len(ITEM_TRANSFER_CATEGORIES) == 18,
          "魂兽森林25项、赛季15项、神界大陆10项、物品整理18类")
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
                               "gift_buy_cfg": {"mode": "pick", "picks": ["魂石礼包1"], "auto_count": 3, "allow_diamond": True},
                               "subsidy_cfg": {"buy_week": False, "buy_month": False},
                               "sign_allow_add": True, "kill_exit_immediately": True,
                               "soultrial_exit_immediately": True,
                               "hub_boss_double_seasons": ["第1赛季"], "hub_boss_double_items": ["百锻石Q3"],
                               "backpack_cleanup_checked": ["出售装备", "出售道具"],
                               "item_transfer_cfg": {"enabled": True, "target": "目标号", "categories": ["斗铠", "非法类别"]},
                               "honor_exchange_cfg": {"修罗神": ["剑", "戟", "锤", "剑"], "未知武魂": ["x"]},
                               "hub_send_cfg": {"enabled": True, "buy_relive": True, "relive_count": 9, "city_level": 9},
                               "hub_world_boss_cfg": {"items": ["生命之树[10万年]", "不存在"]},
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
              and saved["honor_exchange_cfg"] == {"修罗神": ["剑", "戟", "锤"]}
              and saved["hub_send_cfg"]["city_level"] == 6 and saved["hub_send_cfg"]["relive_count"] == 9
              and saved["hub_world_boss_cfg"]["items"] == ["生命之树[10万年]"],
              "物品整理/荣誉兑换(最多3)/中枢送人头(城市1~6)/神界大陆 规范正确")
        check(saved["auto_switch_cfg"]["servers"] == ["青春·海神38服", "青春·海神37服"]
              and saved["item_gift_cfg"]["num"] == 2 and saved["auto_draw_cfg"]["accounts"] == 4
              and saved["hub_boss_double_items"] == ["百锻石Q3"]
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
    # 动作占位：不执行真实交易/抽奖/赠送；停止安全
    for tab, act in (("transfer", "start"), ("gift", "start"), ("draw", "start"), ("farm", "start")):
        r = safe_action(tab, act)
        check(r["blocked"] and not r["ok"] and r["status"] == "blocked_uncalibrated"
              and r["missing"] and "未校准，不执行" in r["message"], f"{tab}/{act} 未校准拦截并给中文原因")
    r_stop = safe_action("switch", "stop_switch")
    check(r_stop["ok"] and r_stop["status"] == "stopped", "停止换区安全返回")
    r_refresh = safe_action("draw", "refresh_reward_pool")
    check(r_refresh["ok"] and r_refresh["status"] == "config_only", "刷新奖励池仅配置层占位")
    # 步骤计划文案
    plan = {sid: plan_for_step(sid) for sid in
            ("hunshou", "worldboss", "role_up", "daily_gift", "allowance_subsidy", "sign",
             "killcity", "soultrial", "backpack_cleanup", "honor_exchange", "ring_enhance",
             "equip_enhance", "soul_road_normal", "divpvp", "auction_buy",
             "item_transfer", "auto_draw")}
    check(all(plan[s] and plan[s]["note"] for s in plan), "16+ 步骤均有更多设置计划说明")
    check(plan["item_transfer"]["uncalibrated"] and plan["auto_draw"]["uncalibrated"]
          and "未校准" in plan["auto_draw"]["note"], "未校准步骤计划标记清晰")
    check(plan_for_step("sign") is not None and "签到设置" in plan_for_step("sign")["note"],
          "签到设置映射到既有 sign 步骤")
    return ok, details
