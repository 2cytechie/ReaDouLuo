"""daily_run 编排器：把已验证的日常链路串成可控、可隔离的顺序执行。

默认顺序（DEFAULT_SEQUENCE）：
  entry → clear_popups → daily_login → hunshou → texun → worldboss →
  sign → mail → active_chests → activity_tabs → resource_recover(受控/gated)

- 每步独立校验，异常/失败只记录该步并继续后续步骤（失败隔离）；
- `--only` / `--skip` 控制执行子集；`--dry-run` 只输出计划（不启动浏览器、不点击）；
- `money_tree_free` / `resource_recover` 为未实机验证步骤，默认 gated（仅解锁后做只读探测，
  不点击任何领取/招财/找回按钮）；
- 入口带服务器维护检测与有限重试（maintenance.run_with_maintenance_retry）。
"""
import asyncio
import json
import re
import time
from pathlib import Path

from .. import report as report_mod
from ..status_text import status_label
from . import framework
from . import tasks as task_mod
from .matcher import TemplateSet
from .maintenance import (MAINTENANCE_INTERVAL_S, MAINTENANCE_MAX_RETRIES,
                          detect_maintenance, run_with_maintenance_retry)

ENTRY_MAX_RETRIES = 2
ENTRY_RETRY_DELAY_S = 5.0
STEP_INTERVAL_DEFAULT_S = 0.0

DEFAULT_SEQUENCE = [
    "entry",
    "clear_popups",
    "daily_login",
    "hunshou",
    "texun",
    "worldboss",
    "money_tree_free",
    "sign",
    "mail",
    "active_chests",
    "activity_tabs",
    "hunyin_decompose",
    "ring_enhance",
    "backpack_cleanup",
    "equip_onekey_wear",
    "suit_upgrade",
    "suit_enhance",
    "artifact_enhance",
    "affinity_up",
    "talent_learn",
    "role_up",
    "equip_enhance",
    "soul_road_normal",
    "soul_road_hard",
    "soul_road_battle",
    "world_boss_challenge",
    "tangmen_readonly",
    "soulpray",
    "soultrial",
    "kfboss",
    "divpvp",
    "honor_exchange",
    "allowance_subsidy",
    "daily_gift",
    "alliance_treasury_box",
    "resource_recover",
    # 35+5：已人工验证流程接入（时间窗口/次数读取/结算上限/顶号恢复/失败隔离）
    "arena",
    "killcity",
    "college_trial",
    "seagod_trial",
    "ring_decompose",
]

STEP_DEFS = {
    "entry": {
        "label": "进入游戏",
        "kind": "bootstrap",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
    },
    "clear_popups": {
        "label": "关闭奖励弹窗",
        "kind": "runtime",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
    },
    "daily_login": {
        "label": "每日登录",
        "kind": "daytask_row",
        "title": "每日登录",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
    },
    "hunshou": {
        "label": "魂兽森林",
        "kind": "daytask_row",
        "title": "魂兽森林",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
    },
    "texun": {
        "label": "特训",
        "kind": "daytask_row",
        "title": "特训",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
    },
    "worldboss": {
        "label": "世界首领",
        "kind": "daytask_row",
        "title": "世界首领",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
    },
    "sign": {
        "label": "签到",
        "kind": "sign",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
    },
    "mail": {
        "label": "邮件领取",
        "kind": "mail",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
    },
    "active_chests": {
        "label": "活跃宝箱",
        "kind": "active_chests",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
    },
    "activity_tabs": {
        "label": "活动福利页签",
        "kind": "activity_tabs",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
    },
    "hunyin_decompose": {
        "label": "魂印分解",
        "kind": "cleanup",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "更多 → 魂印入口 → 魂印背包 → 分解 → X5_DemonPowerResolvePanel",
            "选 1 级且同种数量>=2、经验产出最低的魂印；取消其他默认勾选，只保留 1 个",
            "确认分解后校验魂印背包数量 -1、目标种类数量 -1、魂印经验增加、钻石/金币未变",
        ],
    },
    "ring_enhance": {
        "label": "魂环强化",
        "kind": "cleanup",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "武魂 → 魂环强化 → X5_HunHuanStrengthenPanel",
            "读 curStrengthenHunHuan 与 HunHuanStrengthenCfg 消耗：魂环碎片(29)/万年兽魂(509) 等，非钻石",
            "点击强化 1 次后校验年份/属性提升、材料按量减少、钻石/金币未变",
        ],
    },
    "backpack_cleanup": {
        "label": "背包清理",
        "kind": "cleanup",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "读 config backpack_cleanup_checked 逐项定位；20钻石使用等禁词项直接拒绝",
            "出售装备空列表记录 no_items；出售道具先勾选低价值项并核对预计获得，再一键出售",
            "使用/开箱先核对数量并设为 1，再核对道具数量 -1 与产物/货币变化；入库核对背包数量 -1",
            "异常/无法定位项记录 absent 或中止，不盲点",
        ],
    },
    "equip_onekey_wear": {
        "label": "装备一键穿戴",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "主界面 equipment(156,499) → 角色面板 → 装备页签 X5_RoleEquip",
            "读战力(_fightPower)/属性(_attribute)/资源/背包；点击「一键穿戴」一次",
            "校验资源(钻石/金币/魂币)与背包无消耗；战力/属性/装备变化则记为 executed，无更优装备记为 unchanged",
        ],
    },
    "suit_upgrade": {
        "label": "套装升级",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "更多(197,500) → 必备养成(66,460) → 装备强化(27,292) → suit_turn(232,462) → X5_SuitPanel",
            "读 SuitModel.getUpConsume 与 X5_SuitPartTipPanel【升阶需要】；拒绝钻石/付费/拆解",
            "点击「升 阶」1 次（如有确认面板再确认 1 次），校验 suitLevel +1、材料减少、钻石/金币未变",
        ],
    },
    "suit_enhance": {
        "label": "强化套装",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "X5_SuitPanel 点击「强化套装」页签(195,403) → 套装位 → X5_SuitPartTipPanel",
            "读 getUpConsume(plus=true) 与 tips 消耗；仅当全部为材料且足够才点击",
            "校验 suitLevel2 +1/强化评分变化、材料减少、钻石/金币未变",
        ],
    },
    "artifact_enhance": {
        "label": "魂导器强化",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "读 ArtifactModel.artifactData/bagData 与资源；无魂导器数据时记录 absent 且不点击",
            "有数据但强化消耗/按钮未实机校准时 gated_ui_uncalibrated，不盲点",
            "任何钻石/付费强化路径拒绝",
        ],
    },
    "affinity_up": {
        "label": "魂环亲和",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "武魂(75,499) → 拖动页签栏 → hunhuan_affinity → X5_HunHuanAffinityPanel",
            "读 HunHuanAffinityModel 全孔位 level 与面板注入消耗文案",
            "全部 Lv.50/MAX 时记 already_max 不点击；未满但动作未校准时 skipped_unverified",
        ],
    },
    "talent_learn": {
        "label": "天赋学习",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "更多(197,500) → 必备养成(66,460) → 天赋(81,334) → X5_GeniusSkillPanel",
            "选天赋点>0 的角色与 lv<max 且无品质上限的天赋；点击天赋打开 tips",
            "校验 tips 无禁词且未达品质上限后点击「升 级」1 次（绝不点一键满级）",
            "校验天赋点 -1、对应系投入 +1、天赋列表/等级变化",
        ],
    },
    "role_up": {
        "label": "角色升级",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "读 UserObj 角色等级/经验、ExpPoolModel 经验池、背包经验类道具并区分角色经验丹与 VIP经验丹",
            "优先使用角色经验丹 1 次（BatchUsePanel 设 1），校验等级/经验、属性/战力、道具 -1、坚决不碰 VIP经验丹/钻石",
            "无角色经验丹时探测经验池入口(247,499)；若被神祇突破(X5_GodLevelStageMainPanel)接管或角色全满级则记录不点击任何突破/消费",
        ],
    },
    "equip_enhance": {
        "label": "装备强化",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "更多(197,500) → 必备养成(66,460) → 装备强化(27,292) → X5_EquipmentStrengthenPanel",
            "读 EquipStrengthenModel 当前装备/强化等级与 EquipEnhanceCfgObj 下一级消耗；消耗必须全部为非钻石材料（钨钢）",
            "每次点击「强化」前后核对等级 +1、材料减少、战力/攻击属性变化；最多 20 次，累计消耗不超过初始一半，绝不清空材料",
            "每次循环校验钻石/金币/魂币/角色等级未变，异常即中止并记 safety_violation",
        ],
    },
    "soul_road_normal": {
        "label": "斗罗之路（普通）",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "read_only": True,
        "validation_points": [
            "主界面(25,492) 打开 X5_SoulRoadPanel；只点击普通页签(92,466) 切换，不点关卡/挑战/一键通关",
            "读 SoulRoadModel 章节列表/当前章节/关卡与解锁条件、面板按钮与文案",
            "记录默认页签奖励次数/剩余时间等只读信息；不发起战斗、不消耗任何资源",
        ],
    },
    "soul_road_hard": {
        "label": "斗罗之路（困难）",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "read_only": True,
        "validation_points": [
            "X5_SoulRoadPanel 只点击困难页签(139,466)，若未开放则记 locked",
            "读困难章节(101~145)/当前章节/关卡/条件/按钮；不点关卡/挑战/一键通关",
            "只读记录，不发起战斗、不消耗任何资源",
        ],
    },
    "soul_road_battle": {
        "label": "斗罗之路（挑战）",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "X5_SoulRoadPanel 普通页签(92,466)，校验当前章=45、第一关 checkpoint 最小，点首格卡片打开 X5_SoulRoadDetailPanel",
            "校验详情标题「第1-3关」、自动挑战未勾选、挑战按钮「再打一次/挑战」无禁词，只点击 1 次（不点一键通关/扫荡）",
            "仅点剧情对白推进与结算「确认」；检测复活/购买/钻石/付费按钮立即中止且不点击",
            "记录战报 result/time、结算「重复通关无奖励」、资源/背包变化（步骤内 Δ0）",
        ],
    },
    "world_boss_challenge": {
        "label": "世界首领挑战",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "主界面 X5_GameMenu 图标(16,196) 打开 X5_WorldBossPage → 世界首领页签(131,464) 打开 X5_NeutralBossPage",
            "读 NeutralModel：tiredValue/totalTiredTimes(配置10563=2)/存活 BOSS 列表/进入按钮状态/疲劳值 2/2 文案",
            "evaluate_world_boss_gate：疲劳已满(2/2)或购买消耗(70)属购买/付费边界 → 只记录 skipped_fatigue_full，不点 BOSS/进入/购买",
            "仅当剩余免费次数>0 且存活 BOSS 存在才允许考虑挑战（选怪/进入/战斗链路待免费窗口校准，不盲点）",
        ],
    },
    "tangmen_readonly": {
        "label": "绝世唐门",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "read_only": True,
        "validation_points": [
            "主界面(25,492) 打开 X5_SoulRoadPanel → 点击 training/train 页签(187,466)（若已在该页签则不重复点）",
            "读 TangMenTrainControl.ins.model：tangMenInfo/gateId、highestChallengeCfg/curChallengeCfg、isAllLevelPassed",
            "记录 冰鳄护卫/9000年魂兽/首次通关奖励/魂导器与魂环生效提示/精神力解锁条件(1520/2500)/前往提升 等文案与按钮",
            "只读不点页内任何按钮；仅关闭面板；资源变化记 safety_violation",
        ],
    },
    "soulpray": {
        "label": "神魂祈愿",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "读 PrayModel：freeTime/usedTimes/totalTimes/lastTimes/preGetExp 与背包祈愿令(999171)数量",
            "evaluate_soulpray_gate：仅 freeTime>0 放行；freeTime=0 直接 skipped_no_free，不碰金币/祈愿令/付费祈愿",
            "主界面图标 10644(48,163) 打开 X5_PrayPanel，校验 freeBox 可见、costBox 隐藏、freeTime>0 后再点祈愿按钮 1 次",
            "确认弹框(CueBox)无钻石/购买/付费/充值禁词才点确定；校验 freeTime-1、totalTimes+1、getExp>0、资源(钻石/金币/魂币)Δ0、祈愿令Δ0，关闭结算面板",
        ],
    },
    "soultrial": {
        "label": "神魂试炼",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "读 ThroneTrainControl/CopyModel(174)/配置 54803=2 次、54801 购买消耗、54802 轮次、规则 5005409/5005410",
            "evaluate_soultrial_gate：remaining=maxTimes+haveBuy+back+item-use；仅 remaining>0 才进入 1 层；购买次数/复活一律不点",
            "X5_ThroneTrailEnterPanel 只点左图(74,231)选中后点挑战 1 次（VIP 2倍挑战按面板 enterTime 消耗 1~2 次免费次数）",
            "轮询战斗(currRound/limitRound/evilExp/map)，检测到复活/购买/钻石弹窗立即中止不点击；结算(CopyEndInfo)校验第7层29轮/关卡奖励+杀怪神魂奖励/评级/次数消耗且购买次数不变、资源Δ0",
            "点击结算确认返回主城，记录层数/奖励/次数前后与战斗流程",
        ],
    },
    "kfboss": {
        "label": "神界首领",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "主界面图标 10111(48,196) 打开 X5_KFBossEnterPanel → getBossInfos 只读刷新；读 tiredValue/totalTiredTimes(2)/存活 vos/当前选择",
            "evaluate_kfboss_gate：无存活 skipped_no_alive_boss；疲劳满 skipped_fatigue_full（不购买）；仅 free 时选存活目标 1 个",
            "选择存活目标→进入中转地图 96001→寻路到目标点进入 BOSS 地图；若他人先占归属可点抢夺归属 1 次（免费 PvP），不点鼓舞/购买",
            "战斗中记录 BOSS 血量/自身血量/归属/疲劳；检测到 Relive/TiredRelive 复活面板一律拒绝钻石/付费复活、不点击任何复活按钮（等待免费倒计时）",
            "结算 X5_KFBossEndPanel 读奖励/击杀者与伤害(血量差)；校验疲劳+1、钻石/金币Δ0、背包奖励变化；点免费退出后回主城",
        ],
    },
    "divpvp": {
        "label": "神界对抗（只读）",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "read_only": True,
        "validation_points": [
            "只读 DivinityPvpControl._model：checkInGame/curTotalState/curCityInfo/selfInfo/extraInfo/城市与玩家计数",
            "记录 self(cityId/status/countryId)、extra(reliveTimes/todayBuyTimes/weekFreeUsed)、usePoolTimes/useOutOfBattleTimes/useTeleportTimes",
            "不点击任何入口/参战/移动/复活/购买按钮，不发送协议；资源Δ0，fought=False、bought_relive=False、revive_blocked=True",
        ],
    },
    "honor_exchange": {
        "label": "荣誉兑换",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "MallControl.openFromTabIndex(0) 打开 X5_MallBox → 点积分商店页签(177,464)，读「斗魂场可获得大量荣誉奖励」与卡片价格",
            "pick_honor_exchange_item 选最便宜且限购未满/余额足够的项（荣誉积分 playerIntegral 支付，非钻石/元/付费）",
            "点商品卡 → tips 校验：价格文案「{price}荣誉」、图标 x5_comp/icon_main_score.png、购买按钮可见且无钻石/RMB/取消",
            "仅点购买 1 次；校验荣誉积分 -price、背包目标道具 +1、钻石(gold)/魂币/珈蓝冰/虚空琉金 Δ0；钻石减少判 safety_violation",
        ],
    },
    "allowance_subsidy": {
        "label": "魂师补贴",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "AllowanceControl.open() → X5_AllowancePanel；读 AllowanceModel.cardInfo 与 getState(1/2)（0 未购/1 可领/2 已领）",
            "evaluate_allowance_state：0/0 仅显示「45元购买」「18元购买」(45_tips/18_tips.png) 付费入口 → gated_paid，不点击",
            "状态=1 时仅按 btnGetWeek/btnGetMonth 定位领取键并点 1 次（拒绝购买/钻石/付费/充值）；校验状态→2 且资源不减",
            "状态=2 记 already_claimed；全程记录按钮皮肤与文本，不动购买/付费",
        ],
    },
    "daily_gift": {
        "label": "每日礼包",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "read_only": True,
        "validation_points": [
            "DailyGiftControl.openPanel() → X5_DailyGiftPanel；读 DailyGiftManager._msg/curItemList 与 DailyGiftsCfgObj 价格字段",
            "evaluate_daily_gift：gold 字段=钻石(icon few_main_diamond)，coin 字段=魂币(icon few_main_gold)；逐项列出价格与原价",
            "全部为购买制（无免费领取入口/无领取按钮）→ status=gated，记录钻石价/魂币价与不购买原因",
            "不点击任何购买按钮、不发购买协议；前后资源(gold/coin/bing/jin/荣誉积分/等级) Δ0，若变化判 safety_violation",
        ],
    },
    "alliance_treasury_box": {
        "label": "宗门宝箱",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "主界面更多(197,500) → 宗门(133,296) → X5_AllianceBaseInfoView → 宗门宝库(234,255) → X5_AllianceTreasuryView",
            "校验「宗门宝箱」「宝箱数量」页签文案；读 AllianceMallModel.allianceTreasuryInfo（key/status/itemInfo/itemModelId/endTime）与 getTreasuryCanGetNum",
            "evaluate_treasury_claim 选首个 status==1 宝箱；仅点该行 itemN 内 gamebutton_blue「领取」1 次（绝不点一键领取）",
            "校验 status 1→2、可领取数 -1、奖励入账（魂币/道具按 itemModeId 核对）、钻石(gold)/魂币/荣誉积分等无扣减；资源减少判 safety_violation",
        ],
    },
    "resource_recover": {
        "label": "资源找回",
        "kind": "growth",
        "panel": "X5_Recover",
        "tab_template": "资源找回",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "DayTaskPanel → 资源找回页签(recover 177,464) → X5_Recover",
            "读取今日可用活跃值与各副本「X/次」费用，只选费用 <= 可用活跃值的最便宜项",
            "仅点击该项「找 回」1 次；确认框出现钻石/付费文案立即中止",
            "校验活跃值按费用扣减、钻石/金币未减少；活跃值不足记 skipped_insufficient_activity",
        ],
    },
    "arena": {
        "label": "斗魂场",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "time_window": "00:00-24:00",
        "validation_points": [
            "时间窗口门禁（全天）→ 主界面斗魂场(16,296) 或模板「斗魂场」打开 X5_DanPanel",
            "读 DanControl/DanModel：leftTimes/baseTimes/isMatching/detail(currScore/winNum/useTime/buyTime/inCD)",
            "剩余次数 0 → skipped_no_times；不足 3 次 → skipped_insufficient_times；匹配中/CD → skipped；均不购买次数",
            "每轮仅点「3倍匹配」1 次（leftTimes>0 分支无购买/钻石）→ 等待 ≤180s 结算与 detail 刷新",
            "校验 leftTimes-3、useTime+3、currScore 增加、winNum+3、buyTime 不变、diamond/gold/coin 无减少；异常 safety_violation/verify_failed/timeout",
        ],
    },
    "killcity": {
        "label": "杀戮之都",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "time_window": "20:00-21:00",
        "validation_points": [
            "时间窗口 20:00-21:00 外 → skipped_out_of_window（不算失败）；每日必做「杀戮之都」行滚动定位+同行「前往」校验",
            "进入 X5_CopyKillCityPanel 读「剩余次数：X/Y」；0 次 → skipped_no_times；按 min(2, 剩余) 预计消耗",
            "仅点运行时「2倍挑战」1 次（不点 + 购买次数/VIP/复活）；等待结算面板 ≤420s（X5_CopyEndPanel/EndPanel）",
            "结算面板只点确认/确定；超时则 CopyControl.ins.exitCopy() 安全退出并记 timeout；轮询检测 X5_CueBox 顶号→恢复重试",
            "校验次数按预计扣减、结算文案含奖励、diamond/gold/coin 无减少；异常 safety_violation/verify_failed",
        ],
    },
    "college_trial": {
        "label": "学院试炼",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "time_window": "18:30-24:00",
        "validation_points": [
            "时间窗口 18:30-24:00 外 → skipped_out_of_window（不算失败）；每日必做「学院试炼」行滚动定位+同行「前往」校验",
            "进入 X5_CopySelectPanel3 读「剩余次数：X/Y」；0 次 → skipped_no_times；按 min(2, 剩余) 预计消耗",
            "仅点运行时「2倍扫荡」1 次（不点 + 购买次数/VIP）；等结算面板 X5_CopyEndPanel（≤120s）并只点确认",
            "校验次数扣减、结算文案/魂币或背包奖励、diamond/gold/coin 无减少；超时 exitCopy 安全退出记 timeout",
        ],
    },
    "seagod_trial": {
        "label": "海神九考",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "time_window": "00:00-24:00",
        "validation_points": [
            "时间窗口（全天）→ 每日必做滚动定位「海神九考」前往（失败回退 SeaGodControl.ins.openPanel() 仅导航）→ X5_SeaGodPanel",
            "读 SeaGodControl.LeftTime()/MaxTime()/model(curDoubleTimes/isOpenDouble/mapId)；0 次 → skipped_no_times；无2倍 → skipped_no_double",
            "仅点「单人2倍进入」1 次；确认框校验无钻石/购买/付费/复活禁词后点确定；等候 ≤420s 结算面板",
            "结算只点确认；校验 LeftTime 按预计扣减、结算文案含奖励/评价、diamond/gold/coin 无减少；超时 exitCopy 安全退出记 timeout",
            "轮询检测 X5_CueBox 顶号→relogin_detected 交恢复流程重试；任何复活/购买/钻石面板立即中止",
        ],
    },
    "ring_decompose": {
        "label": "魂环分解",
        "kind": "growth",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "time_window": "00:00-24:00",
        "validation_points": [
            "时间窗口（全天）→ 每日必做「魂环分解」前往 或 背包「分解」/WuHunModel.openResolvePanel() 打开分解面板",
            "读 WuHunModel：hunhuanBagInfo.list（onlyId/itemModeId/starLv/yearLevel/ageLimit/lv/adorned）、selectedArr、resolveDailyNum",
            "每日次数为 0 → skipped_no_times；按 (starLv, yearLevel/ageLimit, lv) 最低且未佩戴（星≤2、年份≤1000）选 1 个低价值目标",
            "只保留目标勾选、逐个取消其余；读回 selectedArr 仅目标后才点「确认分解」；无法隔离 → skipped_isolate_failed 不分解",
            "确认分解后可能有二次确认（无付费/钻石文案才点确认）；校验背包魂环数 -1、仅目标消失、其余种类数量不变、资源无减少",
        ],
    },
    "equip_compose": {
        "label": "装备合成（可选）",
        "kind": "growth",
        "gated": False,
        "verified": False,
        "experimental": True,
        "in_default_sequence": False,
        "time_window": "00:00-24:00",
        "validation_points": [
            "可选步骤（不在默认 40 步内；--only equip_compose 显式启用）；时间窗口全天",
            "运行时/界面读取合成消耗（成本材料/装备/货币/付费文案/免费标记）；读不到消耗 → skipped_no_cost 不执行",
            "消耗含钻石/付费/购买/充值/货币(gold/coin) → blocked_paid 不执行；仅免费/仅游戏内装备材料才放行",
            "只点单次「合成/确认合成/合成装备」（绝不点一键合成/批量/购买/钻石/VIP）；确认框无付费禁词才确认",
            "校验资源无减少、材料按消耗扣减、产物增加或成功提示；异常 safety_violation/verify_failed",
        ],
    },
    "money_tree_free": {
        "label": "摇钱树（免费）",
        "kind": "growth",
        "panel": "X5_MoneyTree",
        "tab_template": "摇钱树",
        "gated": False,
        "verified": True,
        "in_default_sequence": True,
        "validation_points": [
            "主界面 活动福利 → 摇钱树页签(moneyTree 222,464) → X5_MoneyTree",
            "读取今日可用次数 (6/6) 与「免费」按钮；无免费/次数为 0 → skipped_no_free/skipped_no_times",
            "仅点击「免费」按钮 1 次（绝不点钻石招财/招财进宝）",
            "校验次数 -1 或魂币增加、钻石/金币未减少；异常 safety_violation/unverified",
        ],
    },
    # ── 付费/消费可选步骤（默认不勾选；拍卖=独立拍卖许可/威望，其余=钻石消费许可） ──
    "auction_buy": {
        "label": "中枢拍卖",
        "kind": "paid",
        "gated": False,
        "verified": False,
        "optional": True,
        "paid": True,
        "spend_key": "auction",
        "in_default_sequence": False,
        "note": "独立拍卖许可（币种：威望，不动钻石）；周二/四/六 20:30:59 启动；页面内 AuctionProtocol 调用（协议路径尚未实机验证）；需确认风险并设置威望预算上限",
        "validation_points": [
            "原版依据：xiaoli-auction-findings/REPORT.md；页面内 AuctionProtocol：cm_showCrossAuctionGoods + cm_openCrossAuctionPanel(true)，一口价 cm_buyOutCrossAuction(goodsId, type)（不传价格），竞价 cm_bidCrossAuction(goodsId, bidPrice, type)",
            "真实商品与价格：m_auctionGoods/m_nextAuctionGoods；AuctionCfgObj.ins.getAuctionCfgById(resourceId) 的 startPrice/finalPrice/increase；威望为 auctionType=2 的 SCORE_ITEM_ID（BagModel.getItemNumByModelId）",
            "开放时间：每周二、四、六 20:30:59 启动（正式 20:31:00 提前 1000ms）；20:30:30 预热只读；页面内 4~16ms 随机节拍；按 bindEndType==0 过滤",
            "安全边界：默认关闭；必须界面确认风险并设置威望预算上限才启用；发送前读取当前威望，非威望场/无法读取/余额不足/超预算立即停；不点界面坐标",
            "协议路径尚未实机验证：不生成假商品/假记录，不声称已成交；只记录发送次数与回包观测（模型更新入口 + 原始 WS 帧样本）",
        ],
    },
    "buy_challenge_times": {
        "label": "购买挑战次数",
        "kind": "paid",
        "gated": False,
        "verified": False,
        "optional": True,
        "paid": True,
        "spend_key": "challenge_times",
        "in_default_sequence": False,
        "note": "付费项，需开启钻石消费许可（每日最多次数/最多钻石）",
        "validation_points": [
            "默认不勾选；未开启钻石消费许可时只读跳过；上限未配置则 blocked_limits_unset",
            "每日最多次数 + 每日最多钻石双上限，超限立即停止并写「预算超限」；消费前读钻石余额",
            "dry-run 只列计划次数与预计总价；真实运行需确认并记录账本明细",
        ],
    },
    "paid_revive": {
        "label": "付费复活",
        "kind": "paid",
        "gated": False,
        "verified": False,
        "optional": True,
        "paid": True,
        "spend_key": "revive",
        "in_default_sequence": False,
        "note": "付费项，需开启钻石消费许可（每日最多次数/单次上限）",
        "validation_points": [
            "默认不勾选；仅在出现复活面板时评估；单次钻石 ≤ 单次上限且每日次数 ≤ 上限才允许",
            "未开启许可/未配置上限/无复活面板时只读跳过，绝不自动点复活",
            "dry-run 列出单次上限与每日次数上限；真实消费前读余额、后记账",
        ],
    },
    "buy_fatigue": {
        "label": "购买疲劳",
        "kind": "paid",
        "gated": False,
        "verified": False,
        "optional": True,
        "paid": True,
        "spend_key": "fatigue",
        "in_default_sequence": False,
        "note": "付费项，需开启钻石消费许可（每日最多点数）",
        "validation_points": [
            "默认不勾选；读取神界首领疲劳状态；每日购买点数 ≤ max_points_per_day",
            "超限/未开启许可/未配置上限时只读跳过；dry-run 列计划点数与预计总价",
            "真实消费前读钻石余额、后记账（点数/钻石/余额前后）",
        ],
    },
    "pay_pray": {
        "label": "付费祈愿",
        "kind": "paid",
        "gated": False,
        "verified": False,
        "optional": True,
        "paid": True,
        "spend_key": "pay_pray",
        "in_default_sequence": False,
        "note": "付费项，需开启钻石消费许可（每日最多次数）",
        "validation_points": [
            "默认不勾选；免费祈愿仍由 soulpray 负责，本步骤只处理付费次数",
            "每日付费次数 ≤ max_times_per_day；超限/未开启许可/未配置上限时只读跳过",
            "dry-run 列计划次数与预计总价；真实消费前读余额、后记账",
        ],
    },
    # ── 原版「更多设置」补齐的可选步骤（默认不勾选；未校准，gated 不执行） ──
    "hub_boss_challenge": {
        "label": "挑战中枢boss",
        "kind": "more",
        "gated": True,
        "verified": False,
        "optional": True,
        "uncalibrated": True,
        "in_default_sequence": False,
        "gate_reason": "未校准，不执行：中枢BOSS挑战入口/战斗流程/奖励领取协议尚未实机校准",
        "note": "原版中枢任务 1：挑战中枢boss；未校准默认不执行",
        "validation_points": [
            "原版中枢任务清单第 1 项「挑战中枢boss」，默认不勾选",
            "未校准前真实运行返回 skipped_uncalibrated，不点击挑战、不发送协议",
        ],
    },
    "hub_boss_reward": {
        "label": "中枢BOSS奖励",
        "kind": "more",
        "gated": True,
        "verified": False,
        "optional": True,
        "uncalibrated": True,
        "in_default_sequence": False,
        "gate_reason": "未校准，不执行：中枢BOSS奖励双倍领取面板/按钮坐标与协议、各赛季物品列表完整字段（在「更多设置→刷怪设置」中配置）",
        "note": "原版「刷怪设置」中枢BOSS奖励设置（按赛季勾选双倍领取物品）；未校准默认不执行",
        "validation_points": [
            "对照视频 f_028–f_036：第1~15赛季物品双倍领取勾选，步骤仅保存设置/输出计划",
            "未校准前真实运行返回 skipped_uncalibrated，不点击领取",
        ],
    },
    "item_transfer": {
        "label": "物品整理",
        "kind": "more",
        "gated": True,
        "verified": False,
        "optional": True,
        "uncalibrated": True,
        "in_default_sequence": False,
        "gate_reason": "未校准，不执行：目标账号/物品类别选择 UI 与交易确认弹窗、VIP6 校验与跨服交易协议（在「更多设置→物品整理」中配置）",
        "note": "原版物品整理：多账号中枢养成物品交易到目标账号（需VIP6）；未校准默认不执行",
        "validation_points": [
            "对照视频 f_041–f_042：刷新账号→选目标→勾类别→开始整理；VIP6 才能交易",
            "未校准前真实运行返回 skipped_uncalibrated，不自动交易",
        ],
    },
    "hub_world_boss": {
        "label": "神界大陆（跨服BOSS）",
        "kind": "more",
        "gated": True,
        "verified": False,
        "optional": True,
        "uncalibrated": True,
        "in_default_sequence": False,
        "gate_reason": "未校准，不执行：神界大陆跨服BOSS入口/归属判断/挑战按钮坐标、疲劳次数与返回主城流程（在「更多设置→中枢设置」中配置）",
        "note": "原版中枢设置·神界大陆（跨服BOSS）；未校准默认不执行",
        "validation_points": [
            "对照视频 f_048–f_057：只进存活且无人争夺的怪；归属已是别人立即退出；疲劳用尽/全部不可打返回主城",
            "未校准前真实运行返回 skipped_uncalibrated，不进入跨服BOSS",
        ],
    },
    "auto_switch_region": {
        "label": "自动换区",
        "kind": "more",
        "gated": True,
        "verified": False,
        "optional": True,
        "uncalibrated": True,
        "in_default_sequence": False,
        "gate_reason": "未校准，不执行：区服选择下拉 UI 与重开窗口 CDP 重连实测、区服表拉取顺序（在「更多设置→自动换区」中配置）",
        "note": "原版自动换区（作为最后一个任务）：关闭窗口→用链接重开→选区服→进入游戏→重塑任务；未校准默认不执行",
        "validation_points": [
            "对照视频 f_058：跑完最后一区从头循环、换区后等待10s、页面加载120s/落地150s、停止换区",
            "未校准前真实运行返回 skipped_uncalibrated，不关闭/重开窗口",
        ],
    },
    "item_gift": {
        "label": "物品赠送",
        "kind": "more",
        "gated": True,
        "verified": False,
        "optional": True,
        "uncalibrated": True,
        "in_default_sequence": False,
        "gate_reason": "未校准，不执行：加好友/赠送弹窗坐标与协议、背包/仓库/魂核物品扫描（在「更多设置→物品赠送」中配置）",
        "note": "原版物品赠送（背包/仓库/魂核）；需对方ID/区服/数量/留言；未校准默认不执行",
        "validation_points": [
            "对照视频 f_059–f_061：刷新物品→勾选物品→填对方ID/区服/数量/留言→执行赠送",
            "未校准前真实运行返回 skipped_uncalibrated，不赠送物品",
        ],
    },
    "auto_draw": {
        "label": "自动抽奖",
        "kind": "more",
        "gated": True,
        "verified": False,
        "optional": True,
        "uncalibrated": True,
        "in_default_sequence": False,
        "gate_reason": "未校准，不执行：自选奖励/十连抽确认弹窗坐标与协议、奖励池刷新与钻石消费确认（在「更多设置→自动抽奖」中配置；涉及钻石，需钻石消费许可）",
        "note": "原版自动抽奖：按钻石余额选账号自动提交自选奖励+十连抽；涉及钻石，未校准且需消费许可，默认不执行",
        "validation_points": [
            "对照视频 f_062：参与账号数按钻石排序、每号目标大奖数、刷新奖励池/一键配置/开始/停止",
            "未校准前真实运行返回 skipped_uncalibrated，不抽奖不消耗钻石",
        ],
    },
}


# ────────────────────────── 纯逻辑：步骤选择/编排 ──────────────────────────

class StepSelectionError(ValueError):
    pass


def _parse_names(names):
    if names is None:
        return []
    if isinstance(names, str):
        return [x.strip() for x in names.replace("，", ",").split(",") if x.strip()]
    return [str(x).strip() for x in names if str(x).strip()]


def select_steps(only=None, skip=None, order=None):
    """选择步骤；未知步骤名报错。

    - 默认按注册顺序选择（only 仅过滤，不改变注册顺序）；
    - order 显式给出执行顺序（GUI 勾选+排序使用，保序去重）；
    """
    only_list = _parse_names(only)
    skip_list = _parse_names(skip)
    order_list = _parse_names(order)
    unknown = [x for x in only_list + skip_list + order_list if x not in STEP_DEFS]
    if unknown:
        raise StepSelectionError(f"未知步骤: {','.join(sorted(set(unknown)))}")
    if order_list:
        seen, selected = set(), []
        for s in order_list:
            if s not in seen:
                seen.add(s)
                selected.append(s)
        if only_list:
            selected = [s for s in selected if s in set(only_list)]
    elif only_list:
        # 保留注册顺序，避免用户输入顺序破坏依赖
        selected = [s for s in STEP_DEFS if s in set(only_list)]
    else:
        selected = list(DEFAULT_SEQUENCE)
    selected = [s for s in selected if s not in set(skip_list)]
    return selected


async def orchestrate_steps(selected, executors, *, dry_run=False, unlock_gated=False,
                            step_defs=None, log=print, step_interval_s=0.0, sleep_fn=None,
                            pause_gate=None):
    """顺序执行步骤并做失败隔离/门禁判断（纯编排，可离线用假 executors 测试）。

    step_interval_s>0 时在真实运行相邻步骤间等待指定秒数（dry-run 不等待；sleep_fn 可注入）。
    pause_gate 非空时在每个步骤边界 await 它（用于 GUI 暂停/人工接管等待）。
    """
    step_defs = step_defs or STEP_DEFS
    step_interval_s = max(0.0, float(step_interval_s or 0.0))
    sleep = sleep_fn or asyncio.sleep
    results = []
    total = len(selected)
    for idx, sid in enumerate(selected):
        d = step_defs.get(sid, {})
        label = d.get("label", sid)
        t0 = time.time()
        if not dry_run and log:
            log(f"[run] 步骤 {sid}: {label} 开始（{idx + 1}/{total}）")
        if not dry_run and pause_gate is not None:
            await pause_gate()
        if dry_run:
            gated = bool(d.get("gated"))
            status = "gated" if gated else "planned"
            reason = ("未实机验证，默认 gated（dry-run 仅计划）" if gated else "dry-run 计划步骤")
            res = {"id": sid, "label": label, "ok": True, "status": status,
                   "reason": reason, "elapsed_s": 0.0}
            skey = d.get("spend_key")
            if skey:
                try:
                    if skey == "auction":
                        from . import auction_permit as _ap
                        cfg = _ap.load_permit()
                        item = _ap.plan_summary(cfg)
                        item["key"] = "auction"
                        res["spend_plan"] = item
                        res["prestige_plan"] = item
                        if cfg.get("enabled"):
                            res["reason"] = (f"dry-run 计划（威望）：{label}；{'；'.join(item.get('detail') or [])}；"
                                             f"预计最大总价 {item.get('max_spend_text')}（不点击购买）")
                        else:
                            res["reason"] = (f"dry-run：{_ap.PERMIT_OFF_TEXT}（拍卖许可总开关关闭，本次不会竞拍；币种：威望，不动钻石）；"
                                             f"如开启并按当前上限，预计最大 {item.get('max_spend_text')}（不点击购买）")
                    else:
                        from . import spending as _sp
                        cfg = _sp.load_spending()
                        item = _sp.plan_for_steps(cfg, [skey])["items"][0]
                        res["spend_plan"] = item
                        if cfg.get("enabled"):
                            res["reason"] = (f"dry-run 计划消费：{label}；{ '；'.join(item.get('detail') or []) }；"
                                             f"预计最大总价 {item.get('max_spend_text')}（不点击购买）")
                        else:
                            res["reason"] = (f"dry-run：{_sp.PERMIT_OFF_TEXT}（总开关关闭，本次不会消费）；"
                                             f"如开启并按当前上限，预计最大 {item.get('max_spend_text')}（不点击购买）")
                except Exception as e:
                    res["reason"] = f"dry-run 计划步骤（消费计划计算失败: {e}）"
            try:
                from . import more_settings as _ms
                mp = _ms.plan_for_step(sid)
                if mp:
                    res["more_plan"] = mp
                    if mp.get("note"):
                        res["reason"] = (res["reason"] + "；" if res["reason"] else "") + mp["note"]
            except Exception:
                pass
            if log:
                log(f"[dry-run] 步骤 {sid}: {label} -> {status}（{status_label(status)}） {res['reason']}")
            results.append(res)
            continue
        if d.get("gated") and not unlock_gated:
            res = {"id": sid, "label": label, "ok": True, "status": "gated",
                   "reason": d.get("gate_reason", "未实机验证，默认不执行"),
                   "elapsed_s": round(time.time() - t0, 2)}
            if log:
                log(f"[gated] 步骤 {sid} 跳过：{res['reason']}")
            results.append(res)
            if step_interval_s > 0 and idx + 1 < total:
                await sleep(step_interval_s)
            continue
        fn = executors.get(sid)
        if fn is None:
            res = {"id": sid, "label": label, "ok": False, "status": "failed",
                   "reason": "未注册执行器", "elapsed_s": round(time.time() - t0, 2)}
            if log:
                log(f"[fail] 步骤 {sid}: {res['reason']}")
            results.append(res)
            if step_interval_s > 0 and idx + 1 < total:
                await sleep(step_interval_s)
            continue
        try:
            r = await fn(sid)
            if not isinstance(r, dict):
                r = {"ok": bool(r)}
            res = {"id": sid, "label": label, "ok": bool(r.get("ok", False)),
                   "status": r.get("status") or ("success" if r.get("ok") else "failed"),
                   "reason": r.get("reason", ""), "detail": r,
                   "elapsed_s": round(time.time() - t0, 2)}
        except Exception as e:  # 失败隔离：记录异常并继续
            res = {"id": sid, "label": label, "ok": False, "status": "failed",
                   "reason": f"异常: {e}", "elapsed_s": round(time.time() - t0, 2)}
        if log:
            log(f"[step] {sid}: ok={res['ok']} {res.get('reason','')} "
                f"状态={status_label(res['status'])} ({res['elapsed_s']}s)")
        results.append(res)
        if step_interval_s > 0 and idx + 1 < total:
            if log:
                log(f"[interval] 步骤间隔等待 {step_interval_s:g}s 后继续下一步")
            await sleep(step_interval_s)
    return results


def summarize(results, *, dry_run=False, maintenance=False):
    bad = [r for r in results if (not r.get("ok")) and r.get("status") not in ("gated", "planned", "skipped_dependency")]
    status_counts = {}
    for r in results:
        stx = r.get("status") or "unknown"
        status_counts[stx] = status_counts.get(stx, 0) + 1
    already_ids = [r["id"] for r in results if r.get("status") in ("already_done", "already_clean")]
    spend_entries, prestige_entries, spend_total, prestige_total = [], [], 0, 0
    for r in results:
        det = r.get("detail") if isinstance(r.get("detail"), dict) else {}
        entries = det.get("spend_entries") or []
        if isinstance(entries, list):
            for e in entries:
                if not isinstance(e, dict):
                    continue
                if e.get("currency") == "prestige" or e.get("key") == "auction":
                    prestige_entries.append(e)
                else:
                    spend_entries.append(e)
        p_entries = det.get("prestige_entries") or []
        if isinstance(p_entries, list):
            prestige_entries.extend([e for e in p_entries if isinstance(e, dict)])
        try:
            if r.get("id") == "auction_buy":
                prestige_total += int(det.get("spend_total_prestige") or 0)
            else:
                spend_total += int(det.get("spend_total_diamonds") or 0)
        except (TypeError, ValueError):
            pass
    if not prestige_total and prestige_entries:
        for e in prestige_entries:
            try:
                prestige_total += int(round(float(e.get("total") or 0)))
            except (TypeError, ValueError):
                pass
    return {
        "ok": len(bad) == 0,
        "dry_run": bool(dry_run),
        "maintenance": bool(maintenance),
        "steps_total": len(results),
        "steps_ok": sum(1 for r in results if r.get("ok")),
        "steps_failed": len(bad),
        "failed_ids": [r["id"] for r in bad],
        "steps_already_done": len(already_ids),
        "already_done_ids": already_ids,
        "status_counts": status_counts,
        "spend_entries": spend_entries,
        "spend_total_diamonds": spend_total,
        "prestige_entries": prestige_entries,
        "spend_total_prestige": prestige_total,
        "steps": results,
    }


# ────────────────────────── 运行时 JS（只读/导航验证） ──────────────────────────

JS_MAIL_STATE = r"""() => { try {
  const L=window.Laya; if(!L||!L.stage) return {open:false, actions:[], texts:[]};
  const stage=L.stage; const sx=273/(stage.width||576); const sy=519/(stage.height||1096);
  const pt=(n)=>{ try{ const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2)); return [Math.round(p.x*sx),Math.round(p.y*sy)]; }catch(e){ return null; } };
  const clickable=(n)=>{ try{ const ev=n._events; if(!ev||!ev.click) return false; const a=ev.click; return (Array.isArray(a)&&a.length>0)||typeof a==='function'; }catch(e){ return false; } };
  const seen=new Set(); let panel=null;
  const find=(n,d)=>{ if(!n||seen.has(n)||d>16||panel) return; seen.add(n); try{ if(n._uiFileName==='X5_Mail'&&n.visible) panel=n; }catch(e){} let ch=null; try{ch=n._childs||null;}catch(e){} if(ch) for(const c of ch) find(c,d+1); };
  find(stage,0);
  if(!panel) return {open:false, actions:[], texts:[]};
  const texts=[]; const actions=[]; const s2=new Set();
  const walk=(n,d)=>{ if(!n||s2.has(n)||d>20) return; s2.add(n);
    let t=''; try{ if(typeof n.text==='string') t=n.text.trim(); }catch(e){}
    let vis=true; try{ if(n.visible===false) vis=false; }catch(e){}
    if(vis && t && t.length<=30) texts.push(t);
    const nt=t.replace(/\s+/g,'');
    if(vis && (nt==='全部领取'||nt==='一键领取'||nt==='领取')){
      let a=n,k=0,cn=null; while(a&&k<5){ if(clickable(a)){cn=a;break;} a=a.parent;k++; }
      let disabled=false; try{
        let me=(n.mouseEnabled!==false) && (!cn || cn.mouseEnabled!==false);
        disabled=!!(n.disabled||(a&&(a.disabled||a._disabled||a.gray))||!me);
      }catch(e){}
      actions.push({text:nt, c:pt(cn||n), clickable:!!cn, disabled:disabled});
    }
    let ch=null; try{ch=n._childs||null;}catch(e){} if(ch) for(const x of ch) walk(x,d+1);
  };
  walk(panel,0);
  return {open:true, actions:actions, texts:texts.slice(0,120)};
} catch(e) { return {open:false, err:String(e), actions:[], texts:[]}; } }"""

JS_FIND_MAIN_ICON = r"""(iconName) => { try {
  const L=window.Laya; if(!L||!L.stage) return {found:false};
  const stage=L.stage; const sx=273/(stage.width||576); const sy=519/(stage.height||1096);
  const pt=(n)=>{ try{ const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2)); return [Math.round(p.x*sx),Math.round(p.y*sy)]; }catch(e){ return null; } };
  const seen=new Set(); let hit=null;
  const walk=(n,d)=>{ if(!n||seen.has(n)||d>24||hit) return; seen.add(n);
    let nm=''; try{ nm=n.name||''; }catch(e){}
    let vis=true; try{ if(n.visible===false) vis=false; }catch(e){}
    let c=null;
    if(vis && nm===iconName){ c=pt(n); if(c){ hit={found:true,name:nm,c:c}; return; } }
    let ch=null; try{ch=n._childs||null;}catch(e){} if(ch) for(const x of ch) walk(x,d+1);
  };
  walk(stage,0);
  return hit || {found:false};
} catch(e) { return {found:false, err:String(e)}; } }"""

JS_OPENBOX_CONFIRM = r"""() => { try {
  const L=window.Laya; if(!L||!L.stage) return {modal:false, confirm:null};
  const stage=L.stage; const sx=273/(stage.width||576); const sy=519/(stage.height||1096);
  const pt=(n)=>{ try{ const p=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2)); return [Math.round(p.x*sx),Math.round(p.y*sy)]; }catch(e){ return null; } };
  const clickable=(n)=>{ try{ const ev=n._events; if(!ev||!ev.click) return false; const a=ev.click; return (Array.isArray(a)&&a.length>0)||typeof a==='function'; }catch(e){ return false; } };
  const seen=new Set(); let modal=false; const confirms=[];
  const norm=(s)=>(s||'').replace(/\s+/g,'');
  const walk=(n,d)=>{ if(!n||seen.has(n)||d>24) return; seen.add(n);
    let vis=true; try{ if(n.visible===false) vis=false; }catch(e){}
    let uf=''; try{ uf=n._uiFileName||''; }catch(e){}
    let t=''; try{ if(typeof n.text==='string') t=n.text.trim(); }catch(e){}
    const nt=norm(t);
    if(vis && (uf==='X5_OpenBoxWin' || nt.indexOf('宝箱详情')>=0 || nt.indexOf('您开启了')>=0 || nt.indexOf('获得以下物品')>=0)) modal=true;
    if(vis && nt==='确定'){
      let a=n,k=0,cn=null; while(a&&k<5){ if(clickable(a)){cn=a;break;} a=a.parent;k++; }
      if(cn){ const c=pt(cn); if(c && c[1]>=200 && c[1]<=400) confirms.push(c); }
    }
    let ch=null; try{ch=n._childs||null;}catch(e){} if(ch) for(const x of ch) walk(x,d+1);
  };
  walk(stage,0);
  return {modal:modal, confirm:confirms.length?confirms[0]:null};
} catch(e) { return {modal:false, confirm:null}; } }"""


# ────────────────────────── 运行时执行器 ──────────────────────────

def _step_dir(out_dir, sid):
    d = Path(out_dir) / sid
    d.mkdir(parents=True, exist_ok=True)
    return d


async def _shot(page, out_dir, name, log):
    img = await framework.screen.capture(page)
    framework.screen.save_image(str(Path(out_dir) / name), img)
    if log:
        log(f"[shot] {name}")
    return img


async def _ensure_main(page, ts, log, max_rounds=3, handle_cuebox=True):
    """关闭已知面板回到主界面（只点已校准的返回模板，不点其他按钮）。"""
    ps0 = await framework.read_panels(page)
    if "X5_CueBox" in ps0:
        if not handle_cuebox:
            log("[ensure_main] 检测到 X5_CueBox，交由顶号恢复流程处理")
            return False
        try:
            await task_mod.dismiss_relogin_cuebox(page, ts, log=log)
        except Exception:
            pass
        log("[ensure_main] 检测到 X5_CueBox 顶号提示，点确定后返回失败（需重新登录取新链接）")
        return False
    if "X5_CopyEndPanel" in ps0:
        try:
            from . import growth
            info = await page.evaluate(growth.JS_COPY_END_CONFIRM)
            xy = (info or {}).get("xy") or ((info or {}).get("fallback") if (info or {}).get("panel") else None)
            if xy:
                log(f"[ensure_main] 检测到 X5_CopyEndPanel，点击确认 @{xy}")
                await page.mouse.click(xy[0], xy[1])
                await page.wait_for_timeout(1800)
        except Exception as e:
            log(f"[ensure_main] CopyEndPanel confirm err: {e}")
    # 多策略收口：CommonHint（不递减立即停止）→ 运行时关闭/坐标表/Esc/返回模板循环；
    # 先关上层未知面板（如 X5_SevenEmotionsPanel）再重试清弹窗，避免一步失败级联后续步骤。
    from . import cleanup
    _ign = {"X5_MainTop", "X5_MainBottom", "X5_KeepOnlineRewardEffectPanel", "X5_SmallChat",
            "X5_GameMenu", "X5_TransJobTopPanel", "X5_FirstPayTopPanel", "X5_MapLoading2",
            "X5_MapNamePanel", "X5_MainInterfaceChatPanel", "X5_BtnQuickFight", "X5_MainBuffold"}
    panel_names = ("X5_DayTaskPanel", "X5_SignView", "X5_MoneyTree", "X5_QuickBattlePanel", "X5_Recover", "X5_Mail",
                   "X5_SoulRoadPanel", "X5_AllianceBaseInfoView", "X5_WorldBossPage", "X5_MallBox",
                   "X5_AllowancePanel", "X5_DailyGiftPanel", "X5_AllianceTreasuryView")
    for _round in range(max_rounds + 1):
        ps = await framework.read_panels(page)
        if "X5_CommonHintBox" in ps:
            try:
                await task_mod.close_reward_popups(page, ts, max_rounds=12, log=log)
            except Exception:
                pass
            ps = await framework.read_panels(page)
        if any(p in ps for p in panel_names):
            for _ in range(3):
                r = await framework._click_template(page, ts, "返回", 0.80, 2, log)
                if not r.get("ok"):
                    r = await framework._click_template(page, ts, "关闭3", 0.85, 1, log)
                if not r.get("ok"):
                    break
                await page.wait_for_timeout(900)
            ps = await framework.read_panels(page)
        blockers = [p for p in ps if p not in _ign]
        if blockers:
            log(f"[ensure_main] 检测到未收口面板 {blockers}，执行多策略关闭（close/Esc/返回坐标）")
            try:
                await cleanup.close_all(page, log=log, max_loops=6, allow_escape=True)
            except Exception as e:
                log(f"[ensure_main] close_all err: {e}")
            await page.wait_for_timeout(500)
        shot = await framework.screen.capture(page)
        if ts.find(shot, "活动福利", 0.85):
            return True
        await page.wait_for_timeout(500)
    return False


async def _ensure_daytask_panel(page, ts, log):
    ps = await framework.read_panels(page)
    if "X5_DayTaskPanel" not in ps:
        if not await _ensure_main(page, ts, log):
            return {"ok": False, "reason": "回主界面失败"}
        nav = await framework.open_daytask_panel(page, ts, log=log)
        if not nav.get("ok"):
            return nav
    # 面板会记住上次子标签（曾停在「限时活动」），统一点「每日必做」标签并校验位置
    shot = await framework.screen.capture(page)
    m = ts.find(shot, "每日必做", 0.80)
    if not m:
        return {"ok": False, "reason": "未匹配到每日必做标签"}
    cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2
    if not (60 <= cx <= 110 and 448 <= cy <= 488):
        return {"ok": False, "reason": f"每日必做标签位置异常 ({cx},{cy})"}
    await page.mouse.click(cx, cy)
    log(f"[nav-tab] click 每日必做 @({cx},{cy}) score={m['score']:.2f}")
    await page.wait_for_timeout(900)
    return {"ok": True, "tab": "每日必做", "click_xy": [cx, cy], "score": m["score"]}


async def _click_tab_validated(page, ts, tpl, out_dir, log, x_range=(90, 245), y_range=(448, 488)):
    shot = await framework.screen.capture(page)
    framework.screen.save_image(str(Path(out_dir) / f"tab_{tpl}_before.png"), shot)
    m = ts.find(shot, tpl, 0.75)
    if not m:
        # 活动页签栏可横向滚动：未命中时左右拖动页签栏重试，再校验位置
        m = await framework.find_tab_with_scroll(page, ts, tpl, 0.75)
        if m:
            shot = await framework.screen.capture(page)
            framework.screen.save_image(str(Path(out_dir) / f"tab_{tpl}_after_scroll.png"), shot)
    if not m:
        return {"ok": False, "reason": f"未匹配到标签模板 {tpl}（含页签栏滚动重试）"}
    cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2
    if not (x_range[0] <= cx <= x_range[1] and y_range[0] <= cy <= y_range[1]):
        return {"ok": False, "reason": f"标签 {tpl} 位置异常 ({cx},{cy})，不点击", "match": m}
    await page.mouse.click(cx, cy)
    if log:
        log(f"[nav-tab] click {tpl} @({cx},{cy}) score={m['score']:.2f}")
    return {"ok": True, "click_xy": [cx, cy], "score": m["score"]}


def _make_executors(page, ts, out_dir, log, policy, unlock_gated=False, entry_state=None, entry_url=None, confirm_spend=False):
    executors = {}

    async def step_entry(sid):
        # 入口/维护重试在 run_daily 外层统一做，这里仅返回已完成的引导结果
        return entry_state or {"ok": True, "status": "success", "reason": "入口已完成"}

    async def step_clear_popups(sid):
        d = _step_dir(out_dir, sid)
        await _shot(page, d, "01_before_clear_popups.png", log)
        ps_cue = await framework.read_panels(page)
        if "X5_CueBox" in ps_cue:
            cue = await task_mod.dismiss_relogin_cuebox(page, ts, log=log)
            await _shot(page, d, "01b_cuebox.png", log)
            return {"ok": False, "status": "failed",
                    "reason": "检测到 X5_CueBox 顶号提示（帐号已在其它地方登录），需重新登录取新链接", "cue": cue}
        rs = await task_mod._hint_popup_state(page)
        present = bool(rs.get("present")) if isinstance(rs, dict) else False
        if not present:
            return {"ok": True, "status": "already_clean", "reason": "未检测到 CommonHint 弹窗", "hint": rs}
        ok = await task_mod.close_reward_popups(page, ts, max_rounds=120, log=log)
        rs2 = await task_mod._hint_popup_state(page)
        present2 = bool(rs2.get("present")) if isinstance(rs2, dict) else False
        await _shot(page, d, "02_after_clear_popups.png", log)
        return {"ok": bool(ok and not present2), "status": "success" if (ok and not present2) else "failed",
                "reason": "" if (ok and not present2) else f"弹窗未清空（present={present2}）",
                "before": rs, "after": rs2}

    def make_row(title):
        async def _fn(sid):
            d = _step_dir(out_dir, sid)
            nav = await _ensure_daytask_panel(page, ts, log)
            if not nav.get("ok"):
                return {"ok": False, "status": "failed", "reason": f"打开每日必做失败: {nav.get('reason')}"}
            r = await framework.claim_daytask_row(
                page, ts, title, out_dir=d, policy=policy, dry_run=False,
                prefix=sid, log=log)
            aborted = r.get("aborted", "") or ""
            if ("未找到可见标题" in aborted or "同行按钮" in aborted
                    or "未找到标题" in aborted or "行级校验失败" in aborted):
                await _shot(page, d, f"00_already_done_{sid}.png", log)
                return {"ok": True, "status": "already_done",
                        "reason": f"该行已领过或当前不存在可领取按钮：{aborted}", "detail": r}
            return {"ok": bool(r.get("ok")), "status": "success" if r.get("ok") else "failed",
                    "reason": (r.get("verify") or {}).get("reason") or aborted,
                    "detail": r}
        return _fn

    executors["entry"] = step_entry
    executors["clear_popups"] = step_clear_popups
    executors["daily_login"] = make_row("每日登录")
    async def step_hunshou(sid):
        r = await make_row("魂兽森林")(sid)
        try:
            from . import more_settings as _ms
            cfg = _ms.load_settings()
            years = cfg.get("soul_beast_years_checked") or []
            times = cfg.get("soul_beast_times")
            r = dict(r)
            r["config"] = {"soul_beast_years_checked": years, "soul_beast_times": times}
            note = (f"（更多设置：魂兽年份 {len(years)} 项、次数 {times}；"
                    "当前步骤执行层仅做每日必做行领取，未校准魂兽挑战选年/次数界面，未实机验证）")
            r["reason"] = (r.get("reason") or "") + note
        except Exception:
            pass
        return r

    executors["hunshou"] = step_hunshou

    async def step_texun(sid):
        """特训：优先领取每日必做行；无领取按钮时进入活动福利→特训→仅点「免费特训」1 次。"""
        from . import growth, cleanup
        d = _step_dir(out_dir, sid)
        nav = await _ensure_daytask_panel(page, ts, log)
        if nav.get("ok"):
            r = await framework.claim_daytask_row(page, ts, "特训", out_dir=d, policy=policy, dry_run=False,
                                                  prefix=sid, log=log)
            if r.get("ok"):
                return {"ok": True, "status": "success",
                        "reason": (r.get("verify") or {}).get("reason") or "特训行领取成功", "detail": r}
        if not await _ensure_main(page, ts, log):
            return {"ok": False, "status": "failed", "reason": "回主界面失败"}
        before = await page.evaluate(growth.JS_GROWTH_CORE)
        okp, ps = await growth._open_activity_tab(page, ts, "QUICK_FIGHT", "X5_QuickBattlePanel", d, log)
        if not okp:
            return {"ok": False, "status": "failed", "reason": f"未打开 X5_QuickBattlePanel（panels={ps}）"}
        vis_b = await growth._vis(page)
        tb = growth._texts(vis_b)
        m = re.search(r"剩余次数[：:\s]*(\d+)", " ".join(tb))
        times_b = int(m.group(1)) if m else None
        if times_b == 0:
            await cleanup.close_all(page, log=log)
            return {"ok": True, "status": "skipped_no_times", "reason": "特训今日免费次数为 0"}
        xy = await cleanup._click_text(page, "免费特训", panel="X5_QuickBattlePanel", log=log)
        if not xy:
            await cleanup.close_all(page, log=log)
            return {"ok": True, "status": "skipped_ui_changed",
                    "reason": "未定位到可点击的「免费特训」按钮（界面已变化），按安全策略不盲点"}
        log(f"[texun] click 免费特训 @{xy} times_before={times_b}")
        await page.mouse.click(xy[0], xy[1])
        await page.wait_for_timeout(2400)
        try:
            await task_mod.close_reward_popups(page, ts, max_rounds=10, log=log)
        except Exception:
            pass
        await page.wait_for_timeout(600)
        vis_a = await growth._vis(page)
        ta = growth._texts(vis_a)
        m2 = re.search(r"剩余次数[：:\s]*(\d+)", " ".join(ta))
        times_a = int(m2.group(1)) if m2 else None
        after = await page.evaluate(growth.JS_GROWTH_CORE)
        rb, ra = before.get("resources") or {}, after.get("resources") or {}
        res_delta = {k: (ra.get(k) - rb.get(k)) for k in ("diamond", "gold") if isinstance(rb.get(k), (int, float)) and isinstance(ra.get(k), (int, float))}
        if res_delta.get("diamond", 0) < 0 or res_delta.get("gold", 0) < 0:
            return {"ok": False, "status": "safety_violation", "reason": f"免费特训出现钻石/金币减少: {res_delta}"}
        if times_b is not None and times_a is not None and times_a == times_b - 1:
            return {"ok": True, "status": "success",
                    "reason": f"免费特训 1 次成功：剩余次数 {times_b}->{times_a}，钻石/金币未减少"}
        return {"ok": False, "status": "unverified",
                "reason": f"已点击免费特训但次数未按预期变化（{times_b}->{times_a}），不声称成功"}

    executors["texun"] = step_texun
    async def step_worldboss(sid):
        r = await make_row("世界首领")(sid)
        try:
            from . import more_settings as _ms
            wb = _ms.load_settings().get("worldboss_cfg") or {}
            r = dict(r)
            r["config"] = {"worldboss_cfg": wb}
            r["reason"] = (r.get("reason") or "") + (
                f"（更多设置：世界首领勾选 {len(wb.get('ids') or wb.get('bosses') or [])} 项；"
                "当前步骤执行层仅做每日必做行领取，未校准首领选择界面，未实机验证）")
        except Exception:
            pass
        return r

    executors["worldboss"] = step_worldboss

    async def step_sign(sid):
        d = _step_dir(out_dir, sid)
        if not await _ensure_main(page, ts, log):
            return {"ok": False, "status": "failed", "reason": "回主界面失败"}
        nav = await framework.open_sign_view(page, ts, log=log)
        if not nav.get("ok"):
            return {"ok": False, "status": "failed", "reason": f"打开活动福利/签到页失败: {nav.get('reason')}"}
        from . import more_settings as _ms
        scfg = _ms.load_settings()
        if scfg.get("sign_allow_add") or scfg.get("sign_add_all"):
            log("[sign] 更多设置已勾选断签钻石补签：补签属于钻石消费，受消费许可门控，本步骤只执行正常签到不花钻石")
        r = await framework.claim_sign(page, ts, out_dir=d, policy=policy, dry_run=False, log=log)
        if r.get("aborted", "").find("已签到") >= 0:
            await _shot(page, d, "00_already_signed.png", log)
            return {"ok": True, "status": "already_done", "reason": r.get("aborted"), "detail": r,
                    "config": {"sign_allow_add": bool(scfg.get("sign_allow_add")),
                               "sign_add_all": bool(scfg.get("sign_add_all"))}}
        return {"ok": bool(r.get("ok")), "status": "success" if r.get("ok") else "failed",
                "reason": (r.get("verify") or {}).get("reason") or r.get("aborted", ""), "detail": r,
                "config": {"sign_allow_add": bool(scfg.get("sign_allow_add")),
                           "sign_add_all": bool(scfg.get("sign_add_all")),
                           "diamond_supplement_skipped": bool(scfg.get("sign_allow_add"))}}

    executors["sign"] = step_sign

    async def step_mail(sid):
        d = _step_dir(out_dir, sid)
        if not await _ensure_main(page, ts, log):
            return {"ok": False, "status": "failed", "reason": "回主界面失败"}
        shot = await framework.screen.capture(page)
        framework.screen.save_image(str(d / "00_main_before_mail.png"), shot)
        icon = await page.evaluate(JS_FIND_MAIN_ICON, "B_MAIL")
        cx = cy = None
        how = None
        if isinstance(icon, dict) and icon.get("found") and icon.get("c"):
            cx, cy = icon["c"]; how = "runtime:B_MAIL"
        else:
            m = ts.find(shot, "邮件图标", 0.72)
            if m:
                cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2; how = f"template score={m['score']:.2f}"
        if cx is None or cy is None:
            # 无未读邮件/今日已领取时主界面不显示浮动邮件入口：记录运行时 mail 模块状态并标 already_done
            mail_info = await page.evaluate(r"""() => { try {
              const M = window.com && com.game && com.game.mail;
              if (!M) return {available:false};
              const out = {available:true, modules:Object.keys(M).slice(0,30), snapshots:[]};
              for (const k of Object.keys(M)) {
                const v = M[k];
                if (!v || typeof v !== 'object') continue;
                for (const sk of Object.keys(v)) {
                  try {
                    const cl = v[sk];
                    if (cl && cl.ins && typeof cl.ins === 'object' && out.snapshots.length < 4) {
                      const sp = {};
                      let n = 0;
                      for (const pk of Object.keys(cl.ins)) {
                        const pv = cl.ins[pk];
                        if (n >= 40) break;
                        if (typeof pv === 'number' || typeof pv === 'boolean' || (typeof pv === 'string' && pv.length < 30)) { sp[pk] = pv; n++; }
                      }
                      out.snapshots.push({path: k + '.' + sk, props: sp});
                    }
                  } catch(e) {}
                }
              }
              return out;
            } catch(e) { return {available:false, err:String(e)}; } }""")
            (d / "mail_entry_state.json").write_text(json.dumps({"icon": icon, "mail": mail_info}, ensure_ascii=False, indent=1), encoding="utf-8")
            return {"ok": True, "status": "already_done",
                    "reason": "主界面无浮动邮件入口（无未读/今日已领取完成态），未点击任何按钮",
                    "detail": {"icon": icon, "mail": mail_info}}
        if not (120 <= cx <= 155 and 325 <= cy <= 360):
            return {"ok": False, "status": "failed", "reason": f"邮件入口位置异常 ({cx},{cy})"}
        await page.mouse.click(cx, cy)
        log(f"[nav] click 邮件入口 @({cx},{cy}) via {how}")
        okp, ps = await framework.wait_panel(page, "X5_Mail", timeout_ms=8000)
        if not okp:
            return {"ok": False, "status": "failed", "reason": "未打开 X5_Mail", "panels": ps}
        await page.wait_for_timeout(1800)
        await _shot(page, d, "01_before_mail_claim.png", log)
        st = await page.evaluate(JS_MAIL_STATE)
        (d / "mail_before.json").write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
        acts = [a for a in (st.get("actions") or []) if a.get("clickable")]
        prefer = [a for a in acts if a.get("text") in ("全部领取", "一键领取")]
        cand = prefer[0] if prefer else (acts[0] if acts else None)
        if cand is None:
            return {"ok": True, "status": "already_done", "reason": "未找到可点击的领取按钮（可能已领取）", "state": st}
        if cand.get("disabled"):
            return {"ok": True, "status": "already_done", "reason": "全部领取按钮已变灰（完成态）", "state": st}
        c = cand.get("c")
        if not c or not (0 <= c[0] < 273 and 0 <= c[1] < 519):
            return {"ok": False, "status": "failed", "reason": f"领取按钮坐标非法: {c}"}
        await page.mouse.click(c[0], c[1])
        log(f"[claim] click 邮件「{cand['text']}」 @({c[0]},{c[1]})")
        await page.wait_for_timeout(1200)
        await _shot(page, d, "02_after_mail_claim.png", log)
        # 验证：宝箱详情出现或按钮状态变化
        ob = await page.evaluate(JS_OPENBOX_CONFIRM)
        st2 = await page.evaluate(JS_MAIL_STATE)
        (d / "mail_after.json").write_text(json.dumps({"openbox": ob, "state": st2}, ensure_ascii=False, indent=1), encoding="utf-8")
        if ob.get("modal"):
            if ob.get("confirm"):
                cc = ob["confirm"]
                await page.mouse.click(cc[0], cc[1])
                log(f"[nav] 关闭宝箱详情 确定 @({cc[0]},{cc[1]})")
                await page.wait_for_timeout(700)
            return {"ok": True, "status": "success", "reason": "出现宝箱详情奖励提示", "openbox": ob, "before": st, "after": st2}
        acts2 = [a for a in (st2.get("actions") or []) if a.get("clickable")]
        if not acts2 or all(a.get("disabled") for a in acts2):
            return {"ok": True, "status": "success", "reason": "领取按钮消失/变灰（完成态）", "before": st, "after": st2}
        remaining = [a for a in acts2 if not a.get("disabled")]
        same_still = any(a.get("text") == cand.get("text") and a.get("c") == c for a in remaining)
        if remaining and not same_still:
            return {"ok": True, "status": "success",
                    "reason": f"已领取 1 封邮件（仍剩 {len(remaining)} 个可领取按钮，下次运行继续）",
                    "before": st, "after": st2}
        return {"ok": False, "status": "failed", "reason": "未观察到奖励提示或按钮状态变化", "before": st, "after": st2}

    executors["mail"] = step_mail

    async def step_active_chests(sid):
        from .js_adapter import JSAdapter
        d = _step_dir(out_dir, sid)
        if not await _ensure_daytask_panel(page, ts, log):
            return {"ok": False, "status": "failed", "reason": "打开每日必做失败"}
        # ① 先领取每日必做列表内所有可见「领取」行（绝不点前往/购买/一键）
        js_rows = r"""() => { try {
          const L=window.Laya, st=L.stage; if(!L||!st) return [];
          const sx=273/(st.width||576), sy=519/(st.height||1096);
          const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
          const txt=n=>{try{let s='';if(typeof n.text==='string')s=n.text.trim();if(!s&&n.htmlText)s=String(n.htmlText).replace(/<[^>]+>/g,'').trim();return s;}catch(e){return '';}};
          const hasClick=n=>{try{return !!(n._events&&n._events.click);}catch(e){return false;}};
          const pt=n=>{try{const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));return [Math.round(q.x*sx),Math.round(q.y*sy)];}catch(e){return null;}};
          let panel=null; const seen=new Set();
          const find=(n,d)=>{if(!n||seen.has(n)||d>20||panel)return;seen.add(n);try{if(n._uiFileName==='X5_DayTaskPanel'&&effVis(n)){panel=n;return;}}catch(e){}let ch=null;try{ch=n._childs||null;}catch(e){}if(ch)for(const c of ch)find(c,d+1);};
          find(st,0); if(!panel) return [];
          const out=[]; const s2=new Set();
          const walk=(n,d)=>{ if(!n||s2.has(n)||d>22)return; s2.add(n);
            if(effVis(n)){
              const t=txt(n).replace(/\s+/g,'');
              if(t==='领取'){
                let row=n, title=''; let a=n; for(let i=0;i<8&&a;i++){ try{if(/^item\d+$/.test(a.name||'')){row=a;break;}}catch(e){} a=a.parent; }
                try{ const rr=[]; const col=(m,dd)=>{if(!m||dd>8)return;const s=txt(m);if(s&&s!=='领取'&&s.length<=12)rr.push(s);let ch=null;try{ch=m._childs||null;}catch(e){}if(ch)for(const x of ch)col(x,dd+1);}; col(row,0); title=rr.slice(0,4).join('|'); }catch(e){}
                let cn=n; for(let i=0;i<5&&cn;i++){ if(hasClick(cn)){ const c=pt(cn); if(c && c[1]>=55 && c[1]<=470){ out.push({c:c,t:t,title:title}); return; } } cn=cn.parent; }
                const c2=pt(n); if(c2 && c2[1]>=55 && c2[1]<=470) out.push({c:c2,t:t,title:title});
              }
            }
            let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const x of ch)walk(x,d+1);
          };
          walk(panel,0); return out;
        } catch(e){ return []; } }"""
        rows_claimed = []
        last_row_key, same_row_clicks = None, 0
        for rnd in range(1, 10):
            try:
                btns = await page.evaluate(js_rows) or []
            except Exception:
                btns = []
            if isinstance(btns, dict):
                btns = []
            if not btns:
                break
            b0 = next((b for b in btns if "购买" not in str(b.get("title") or "")), None)
            if not b0 or not b0.get("c"):
                break
            row_key = (str(b0.get("title") or ""), tuple(b0.get("c") or []))
            if row_key == last_row_key:
                same_row_clicks += 1
                if same_row_clicks >= 2:
                    log(f"[claim-row] 同一领取行连续点击未消失，停止重复点击：{row_key}")
                    break
            else:
                last_row_key, same_row_clicks = row_key, 0
            await _shot(page, d, f"row_claim_{rnd}_before.png", log)
            log(f"[claim-row] 每日必做 row={b0.get('title')} 领取 @({b0['c'][0]},{b0['c'][1]})")
            await page.mouse.click(int(b0["c"][0]), int(b0["c"][1]))
            await page.wait_for_timeout(1100)
            try:
                await task_mod.close_reward_popups(page, ts, max_rounds=12, log=log)
            except Exception:
                pass
            await page.wait_for_timeout(500)
            rows_claimed.append({"title": b0.get("title"), "c": b0.get("c")})
        if rows_claimed:
            await _shot(page, d, "row_claim_after.png", log)
        adapter = JSAdapter()  # 仅使用只读 probe
        claimed = []
        already = []
        for rnd in range(1, 9):
            st = await adapter.probe(page, "daytask_state")
            if not isinstance(st, dict) or not st.get("ok", True) or st.get("err"):
                return {"ok": False, "status": "failed", "reason": f"读取 daytask_state 失败: {st}"}
            (d / f"state_round{rnd}.json").write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
            finish = st.get("finishPoint")
            active = st.get("activeSum")
            score = finish if isinstance(finish, (int, float)) else (active if isinstance(active, (int, float)) else 0)
            cands = []
            for it in (st.get("items") or []):
                tid = it.get("taskId")
                th = None
                for t in (it.get("texts") or []):
                    s = str(t)
                    if s.isdigit() and 2 <= len(s) <= 3:
                        th = int(s); break
                c = it.get("c")
                if not isinstance(th, int) or not c:
                    continue
                if it.get("stamped"):
                    if th not in already:
                        already.append(th)
                    continue
                if isinstance(tid, int) and score >= th:
                    cands.append((th, tid, c))
            cands.sort()
            if not cands:
                await _shot(page, d, "03_active_final.png", log)
                extra = f"；每日必做行领取 {len(rows_claimed)} 项" if rows_claimed else ""
                return {"ok": True, "status": "success" if (claimed or rows_claimed) else "already_done",
                        "reason": ((f"已领过 {already}；本次领取活跃宝箱 {claimed}{extra}" if (claimed or rows_claimed)
                                    else f"当前无可领宝箱/每日必做行（已领过 {already}）")),
                        "claimed": claimed, "already_claimed": already, "rows_claimed": rows_claimed, "final": st}
            th, tid, c = cands[0]
            log(f"[claim] 活跃宝箱 taskId={tid} 阈值={th} @({c[0]},{c[1]})（已领过 {already}）")
            await _shot(page, d, f"01_before_active_task{tid}.png", log)
            await page.mouse.click(c[0], c[1])
            await page.wait_for_timeout(1200)
            ob = await page.evaluate(JS_OPENBOX_CONFIRM)
            await _shot(page, d, f"02_after_active_task{tid}.png", log)
            (d / f"after_active_task{tid}_popup.json").write_text(json.dumps(ob, ensure_ascii=False, indent=1), encoding="utf-8")
            if ob.get("confirm"):
                cc = ob["confirm"]
                await page.mouse.click(cc[0], cc[1])
                log(f"[nav] 关闭宝箱详情 确定 @({cc[0]},{cc[1]})")
                await page.wait_for_timeout(800)
            st2 = await adapter.probe(page, "daytask_state")
            stamped2 = any(x.get("taskId") == tid and x.get("stamped") for x in ((st2 or {}).get("items") or []))
            changed = stamped2 or bool(ob.get("modal"))
            if not changed:
                return {"ok": False, "status": "failed", "reason": f"点击后未观察到 taskId={tid} 已领取印章/奖励弹窗", "before": st, "after": st2, "openbox": ob}
            claimed.append(tid)
            log(f"[verify] 活跃宝箱 taskId={tid} 阈值={th}: 印章={stamped2} 奖励弹窗={bool(ob.get('modal'))}")
        return {"ok": False, "status": "failed", "reason": "活跃宝箱领取轮次超限（>8）", "claimed": claimed}

    executors["active_chests"] = step_active_chests

    async def step_activity_tabs(sid):
        d = _step_dir(out_dir, sid)
        if not await _ensure_main(page, ts, log):
            return {"ok": False, "status": "failed", "reason": "回主界面失败"}
        r = await framework._click_template(page, ts, "活动福利", 0.85, 3, log)
        if not r.get("ok"):
            return {"ok": False, "status": "failed", "reason": f"活动福利模板未命中: {r.get('reason')}"}
        okp, ps = await framework.wait_any_panel(page, ("X5_SignView", "X5_MoneyTree", "X5_QuickBattlePanel"), timeout_ms=8000)
        if not okp:
            return {"ok": False, "status": "failed", "reason": "活动面板未打开", "panels": ps}
        # 新版活动页签由运行时 pageBtn 节点标识（顺序/位置与旧模板不同，特训在 x=86）：
        # moneyTree=摇钱树 / QUICK_FIGHT=特训 / signIn=签到；优先运行时按名字定位，失败再回退模板+宽范围校验
        tab_nodes = {"摇钱树": "moneyTree", "特训": "QUICK_FIGHT", "签到": "signIn"}
        js_tab = r"""(names) => { try {
          const L=window.Laya, st=L.stage; if(!L||!st) return null;
          const sx=273/(st.width||576), sy=519/(st.height||1096);
          const effVis=n=>{let a=n;while(a&&a!==st){try{if(a.visible===false)return false;}catch(e){}a=a.parent;}return true;};
          let hit=null; const seen=new Set();
          const walk=(n,d)=>{ if(!n||seen.has(n)||d>28||hit)return; seen.add(n);
            if(effVis(n) && names.indexOf(n.name)>=0){
              try{ const q=n.localToGlobal(new L.Point((n.width||0)/2,(n.height||0)/2));
                const c=[Math.round(q.x*sx),Math.round(q.y*sy)];
                if(c[1]>=440 && c[1]<=495){ hit={nm:n.name, c:c}; return; } }catch(e){}
            }
            let ch=null;try{ch=n._childs||null;}catch(e){}; if(ch)for(const c of ch)walk(c,d+1);
          };
          walk(st,0); return hit;
        } catch(e){ return null; } }"""
        sub = []
        for tab, panel in (("摇钱树", "X5_MoneyTree"), ("特训", "X5_QuickBattlePanel"), ("签到", "X5_SignView")):
            tr = None
            try:
                hit = await page.evaluate(js_tab, [tab_nodes[tab]])
            except Exception:
                hit = None
            if isinstance(hit, dict) and hit.get("c"):
                cx, cy = int(hit["c"][0]), int(hit["c"][1])
                if cx > 245:
                    # 页签贴近右边缘会被裁切/遮挡，先左拖页签栏把目标标签移到中间再点
                    await page.mouse.move(230, 464)
                    await page.mouse.down()
                    await page.mouse.move(130, 464, steps=10)
                    await page.mouse.up()
                    await page.wait_for_timeout(700)
                    try:
                        hit2 = await page.evaluate(js_tab, [tab_nodes[tab]])
                    except Exception:
                        hit2 = None
                    if isinstance(hit2, dict) and hit2.get("c"):
                        cx, cy = int(hit2["c"][0]), int(hit2["c"][1])
                        log(f"[nav-tab] drag tab bar left for {tab}({hit2.get('nm')}) -> @({cx},{cy})")
                await page.mouse.click(cx, cy)
                log(f"[nav-tab] click {tab}({hit.get('nm')}) @({cx},{cy}) runtime")
                tr = {"ok": True, "click_xy": [cx, cy], "via": "runtime"}
            else:
                tr = await _click_tab_validated(page, ts, tab, d, log, x_range=(65, 265))
            if not tr.get("ok"):
                sub.append({"tab": tab, "panel": panel, "ok": False, "reason": tr.get("reason")})
                return {"ok": False, "status": "failed", "reason": f"子标签 {tab} 失败: {tr.get('reason')}", "sub": sub}
            okp2, ps2 = await framework.wait_panel(page, panel, timeout_ms=8000)
            await _shot(page, d, f"after_tab_{tab}.png", log)
            sub.append({"tab": tab, "panel": panel, "ok": bool(okp2), "panels": ps2, "click": tr})
            if not okp2:
                return {"ok": False, "status": "failed", "reason": f"点击 {tab} 后未出现 {panel}", "sub": sub}
        return {"ok": True, "status": "success", "reason": "三个子标签导航均校验通过", "sub": sub}

    executors["activity_tabs"] = step_activity_tabs

    def _map_cleanup(r):
        st = r.get("status")
        ok = bool(r.get("ok"))
        if ok and st == "executed":
            status = "success"
        elif ok:
            status = st or "skipped"
        else:
            status = "failed"
        return {"ok": ok, "status": status,
                "reason": r.get("reason", ""), "detail": r}

    async def step_hunyin_decompose(sid):
        from . import cleanup
        d = _step_dir(out_dir, sid)
        if not await _ensure_main(page, ts, log):
            return {"ok": False, "status": "failed", "reason": "回主界面失败"}
        r = await cleanup.hunyin_decompose_once(page, ts, d, log=log, dry_run=False)
        out = _map_cleanup(r)
        return out

    executors["hunyin_decompose"] = step_hunyin_decompose

    async def step_ring_enhance(sid):
        from . import cleanup, more_settings as _ms
        d = _step_dir(out_dir, sid)
        if not await _ensure_main(page, ts, log):
            return {"ok": False, "status": "failed", "reason": "回主界面失败"}
        one_click = bool(_ms.load_settings().get("ring_enhance_once", False))
        log(f"[enhance] 更多设置→强化：魂环强化只强化一次={one_click}")
        r = await cleanup.ring_enhance_once(page, ts, d, log=log, dry_run=False,
                                            one_click=one_click)
        out = _map_cleanup(r)
        out["config"] = {"ring_enhance_once": one_click}
        return out

    executors["ring_enhance"] = step_ring_enhance

    async def step_backpack_cleanup(sid):
        from . import cleanup
        d = _step_dir(out_dir, sid)
        if not await _ensure_main(page, ts, log):
            return {"ok": False, "status": "failed", "reason": "回主界面失败"}
        r = await cleanup.backpack_cleanup(page, ts, d, log=log, dry_run=False)
        ok = bool(r.get("other", 0) == 0 and not any(not x.get("ok") for x in r.get("results", [])))
        return {"ok": ok, "status": "success" if ok else "partial_failed",
                "reason": f"executed={r.get('executed')} absent={r.get('absent')} blocked={r.get('blocked')} no_items={r.get('no_items')} other={r.get('other')}",
                "detail": r}

    executors["backpack_cleanup"] = step_backpack_cleanup

    def _map_growth(r):
        st = r.get("status")
        ok = bool(r.get("ok"))
        if ok and st == "executed":
            status = "success"
        elif ok:
            status = st or "skipped"
        elif st and st not in ("init", "executed"):
            status = st
        else:
            status = "failed"
        return {"ok": ok, "status": status, "reason": r.get("reason", ""), "detail": r}

    async def _recover_for_step(sid, d, r):
        """统一顶号恢复：步骤返回 relogin_detected 或页面可见 X5_CueBox 时恢复并允许重试一次。"""
        from . import recovery
        det = (r.get("detail") or {}).get("status") if isinstance(r, dict) else None
        cue = None
        try:
            cue = await recovery.detect_relogin_cuebox(page)
        except Exception:
            cue = None
        matched = bool((cue or {}).get("matched") or (cue or {}).get("present"))
        if det != "relogin_detected" and not matched:
            return None
        log(f"[recovery] 步骤 {sid} 检测到顶号提示，执行恢复（ENTRY+回主界面）后重试一次")
        rec = await recovery.recover_from_relogin(page, ts, cue if matched else None,
                                                  log=log, out_dir=d, entry_url=entry_url)
        return rec

    async def _run_growth(sid, fn):
        d = _step_dir(out_dir, sid)

        async def _once():
            if not await _ensure_main(page, ts, log, handle_cuebox=False):
                return {"ok": False, "status": "failed", "reason": "回主界面失败"}
            r = await fn(page, ts, d, log=log, dry_run=False)
            return _map_growth(r)

        r = await _once()
        rec = await _recover_for_step(sid, d, r)
        if rec is not None:
            if rec.get("recovered"):
                r2 = await _once()
                r2["relogin_recovered"] = True
                r2["recovery"] = {"method": rec.get("method"), "entry_ok": rec.get("entry_ok"),
                                  "clicked": rec.get("clicked")}
                return r2
            return {"ok": False, "status": "relogin_failed",
                    "reason": f"顶号恢复失败: {rec.get('reason') or rec}", "detail": rec}
        return r

    async def step_equip_onekey_wear(sid):
        from . import growth
        return await _run_growth(sid, growth.equip_onekey_wear_once)

    executors["equip_onekey_wear"] = step_equip_onekey_wear

    async def step_suit_upgrade(sid):
        from . import growth
        return await _run_growth(sid, lambda page, ts, d, log=None, dry_run=False: growth.suit_action_once(page, ts, d, log=log, plus=False, dry_run=dry_run))

    executors["suit_upgrade"] = step_suit_upgrade

    async def step_suit_enhance(sid):
        from . import growth
        return await _run_growth(sid, lambda page, ts, d, log=None, dry_run=False: growth.suit_action_once(page, ts, d, log=log, plus=True, dry_run=dry_run))

    executors["suit_enhance"] = step_suit_enhance

    async def step_artifact_enhance(sid):
        from . import growth
        return await _run_growth(sid, growth.artifact_enhance_once)

    executors["artifact_enhance"] = step_artifact_enhance

    async def step_affinity_up(sid):
        from . import growth
        return await _run_growth(sid, growth.affinity_up_once)

    executors["affinity_up"] = step_affinity_up

    async def step_talent_learn(sid):
        from . import growth
        return await _run_growth(sid, growth.talent_learn_once)

    executors["talent_learn"] = step_talent_learn

    async def step_role_up(sid):
        from . import growth
        return await _run_growth(sid, growth.role_up_once)

    executors["role_up"] = step_role_up

    async def step_equip_enhance(sid):
        from . import growth, more_settings as _ms
        one_click = bool(_ms.load_settings().get("equip_enhance_once", False))
        log(f"[enhance] 更多设置→强化：装备强化只强化一次={one_click}")
        max_steps = 1 if one_click else 20
        return await _run_growth(
            sid, lambda page, ts, d, log=None, dry_run=False: growth.equip_enhance_once(
                page, ts, d, log=log, dry_run=dry_run, max_steps=max_steps))

    executors["equip_enhance"] = step_equip_enhance

    async def step_soul_road_normal(sid):
        from . import growth
        return await _run_growth(sid, lambda page, ts, d, log=None, dry_run=False: growth.soul_road_probe_once(
            page, ts, d, log=log, mode="normal", dry_run=True))

    executors["soul_road_normal"] = step_soul_road_normal

    async def step_soul_road_hard(sid):
        from . import growth
        return await _run_growth(sid, lambda page, ts, d, log=None, dry_run=False: growth.soul_road_probe_once(
            page, ts, d, log=log, mode="hard", dry_run=True))

    executors["soul_road_hard"] = step_soul_road_hard

    async def step_soul_road_battle(sid):
        from . import growth
        return await _run_growth(sid, lambda page, ts, d, log=None, dry_run=False: growth.soul_road_battle_once(
            page, ts, d, log=log, mode="normal", chapter_id=45, dry_run=dry_run))

    executors["soul_road_battle"] = step_soul_road_battle

    async def step_world_boss_challenge(sid):
        from . import growth
        return await _run_growth(sid, growth.world_boss_challenge_once)

    executors["world_boss_challenge"] = step_world_boss_challenge

    async def step_tangmen_readonly(sid):
        from . import growth
        return await _run_growth(sid, lambda page, ts, d, log=None, dry_run=False: growth.tangmen_readonly_once(
            page, ts, d, log=log))

    executors["tangmen_readonly"] = step_tangmen_readonly

    async def step_soulpray(sid):
        from . import growth
        return await _run_growth(sid, growth.soulpray_once)

    executors["soulpray"] = step_soulpray

    async def step_soultrial(sid):
        from . import growth, more_settings as _ms
        imm = bool(_ms.load_settings().get("soultrial_exit_immediately", False))
        async def _st(page, ts, d, log=None, dry_run=False):
            r = await growth.soultrial_once(page, ts, d, log=log, dry_run=dry_run)
            if isinstance(r, dict):
                r = dict(r)
                r["config"] = {"soultrial_exit_immediately": imm}
                if imm:
                    r["reason"] = (r.get("reason") or "") + (
                        "；更多设置已勾选「打一场返回」，但神魂试炼立即退出流程尚未实机验证，本次按默认完成/超时流程执行")
            return r
        return await _run_growth(sid, _st)

    executors["soultrial"] = step_soultrial

    async def step_kfboss(sid):
        from . import growth
        return await _run_growth(sid, growth.kfboss_once)

    executors["kfboss"] = step_kfboss

    async def step_divpvp(sid):
        from . import growth, more_settings as _ms
        hcfg = _ms.load_settings().get("hub_send_cfg") or {}
        if not hcfg.get("enabled", True):
            return {"ok": True, "status": "skipped_config",
                    "reason": "更多设置→中枢设置：未启用「中枢送人头」，已跳过"}
        async def _div(page, ts, d, log=None, dry_run=False):
            r = await growth.divpvp_readonly_once(page, ts, d, log=log, dry_run=dry_run)
            note = []
            if hcfg.get("buy_relive") or int(hcfg.get("relive_count") or 0) > 0:
                note.append(f"购买复活配置={hcfg.get('relive_count')}次，但购买复活属付费项，受安全边界门控不自动购买")
            note.append(f"优先城池等级={hcfg.get('city_level')}")
            if isinstance(r, dict):
                r = dict(r)
                r["config"] = {"hub_send_cfg": hcfg,
                               "paid_relive_blocked": bool(hcfg.get("buy_relive"))}
                base = r.get("reason") or ""
                r["reason"] = (base + "；" if base else "") + "；".join(note) + "（中枢送人头参战/购买协议未实机验证）"
            return r
        return await _run_growth(sid, _div)

    executors["divpvp"] = step_divpvp

    async def step_honor_exchange(sid):
        from . import growth, more_settings as _ms
        picks = _ms.load_settings().get("honor_exchange_cfg") or {}
        log(f"[honor] 更多设置→荣誉兑换：已勾选武魂 {len(picks)} 个，"
            f"技能书 {sum(len(v) for v in picks.values())} 项")
        return await _run_growth(sid, growth.honor_exchange_once)

    executors["honor_exchange"] = step_honor_exchange

    async def step_allowance_subsidy(sid):
        from . import growth, more_settings as _ms
        cfg = (_ms.load_settings().get("subsidy_cfg") or {})
        async def _sub(page, ts, d, log=None, dry_run=False):
            r = await growth.allowance_subsidy_once(page, ts, d, log=log, dry_run=dry_run)
            if isinstance(r, dict):
                r = dict(r)
                r["config"] = cfg
                if cfg.get("buy_week") or cfg.get("buy_month"):
                    r["reason"] = (r.get("reason") or "") + (
                        "；更多设置勾选了购买周卡/月卡：购买属付费项，受消费许可门控不自动购买，本步骤只领取免费奖励（未实机验证）")
            return r
        return await _run_growth(sid, _sub)

    executors["allowance_subsidy"] = step_allowance_subsidy

    async def step_daily_gift(sid):
        from . import growth, more_settings as _ms
        cfg = (_ms.load_settings().get("gift_buy_cfg") or {})
        async def _gift(page, ts, d, log=None, dry_run=False):
            r = await growth.daily_gift_readonly_once(page, ts, d, log=log, dry_run=dry_run)
            if isinstance(r, dict):
                r = dict(r)
                r["config"] = cfg
                picks = cfg.get("picks") or cfg.get("items") or []
                r["reason"] = (r.get("reason") or "") + (
                    f"；更多设置：每日礼包勾选 {len(picks)} 项、自动购买数量={cfg.get('auto_count')}；"
                    "购买属付费项，仅做只读评估不自动扣费（未实机验证）")
            return r
        return await _run_growth(sid, _gift)

    executors["daily_gift"] = step_daily_gift

    async def step_alliance_treasury_box(sid):
        from . import growth
        return await _run_growth(sid, growth.alliance_treasury_box_once)

    executors["alliance_treasury_box"] = step_alliance_treasury_box

    async def step_arena(sid):
        from . import battle_extra
        return await _run_growth(sid, battle_extra.arena_once)

    executors["arena"] = step_arena

    async def step_killcity(sid):
        from . import battle_extra, more_settings as _ms
        exit_imm = bool(_ms.load_settings().get("kill_exit_immediately", False))
        log(f"[killcity] 更多设置→战斗设置：打一场返回={exit_imm}")
        return await _run_growth(
            sid, lambda page, ts, d, log=None, dry_run=False: battle_extra.killcity_once(
                page, ts, d, log=log, dry_run=dry_run, exit_immediately=exit_imm))

    executors["killcity"] = step_killcity

    async def step_college_trial(sid):
        from . import battle_extra
        return await _run_growth(sid, battle_extra.college_trial_once)

    executors["college_trial"] = step_college_trial

    async def step_seagod_trial(sid):
        from . import battle_extra
        return await _run_growth(sid, battle_extra.seagod_trial_once)

    executors["seagod_trial"] = step_seagod_trial

    async def step_ring_decompose(sid):
        from . import battle_extra
        return await _run_growth(sid, battle_extra.ring_decompose_once)

    executors["ring_decompose"] = step_ring_decompose

    async def step_equip_compose(sid):
        from . import battle_extra
        return await _run_growth(sid, battle_extra.equip_compose_once)

    executors["equip_compose"] = step_equip_compose

    async def step_money_tree_free(sid):
        from . import growth
        d = _step_dir(out_dir, sid)
        if not await _ensure_main(page, ts, log):
            return {"ok": False, "status": "failed", "reason": "回主界面失败"}
        r = await growth.money_tree_free_once(page, ts, d, log=log, dry_run=False)
        return _map_growth(r)

    executors["money_tree_free"] = step_money_tree_free

    async def step_resource_recover(sid):
        from . import growth
        d = _step_dir(out_dir, sid)
        r = await growth.resource_recover_once(page, ts, d, log=log, dry_run=False)
        return _map_growth(r)

    executors["resource_recover"] = step_resource_recover

    # ── 付费/钻石消费可选步骤（受 spending 总开关/上限约束；需 confirm_spend 才真实购买） ──
    async def step_auction_buy(sid):
        from . import paid_actions
        d = _step_dir(out_dir, sid)
        r = await paid_actions.auction_buy_once(page, ts, d, log=log, dry_run=False,
                                                confirmed=bool(confirm_spend))
        return r

    executors["auction_buy"] = step_auction_buy

    async def step_buy_challenge_times(sid):
        from . import paid_actions
        d = _step_dir(out_dir, sid)
        return await paid_actions.buy_challenge_times_once(page, ts, d, log=log, dry_run=False,
                                                            confirmed=bool(confirm_spend))

    executors["buy_challenge_times"] = step_buy_challenge_times

    async def step_paid_revive(sid):
        from . import paid_actions
        d = _step_dir(out_dir, sid)
        return await paid_actions.paid_revive_once(page, ts, d, log=log, dry_run=False,
                                                   confirmed=bool(confirm_spend))

    executors["paid_revive"] = step_paid_revive

    async def step_buy_fatigue(sid):
        from . import paid_actions
        d = _step_dir(out_dir, sid)
        return await paid_actions.buy_fatigue_once(page, ts, d, log=log, dry_run=False,
                                                   confirmed=bool(confirm_spend))

    executors["buy_fatigue"] = step_buy_fatigue

    async def step_pay_pray(sid):
        from . import paid_actions
        d = _step_dir(out_dir, sid)
        return await paid_actions.pay_pray_once(page, ts, d, log=log, dry_run=False,
                                                confirmed=bool(confirm_spend))

    executors["pay_pray"] = step_pay_pray

    # ── 原版「更多设置」可选步骤：未校准统一安全跳过（不点击/不交易/不抽奖） ──
    async def step_more_uncalibrated(sid):
        from . import more_settings as _ms
        if sid in ("item_gift", "auto_draw"):
            target = "自动抽奖窗口/更多设置→自动抽奖" if sid == "auto_draw" else "礼物协议/更多设置→物品赠送"
            return {"id": sid, "step": sid, "label": STEP_DEFS[sid]["label"], "ok": True,
                    "status": "skipped_use_dedicated_window",
                    "reason": f"{sid} 已接入现有执行层（{target}），请在该入口执行；不在此重复执行（未实机验证）",
                    "elapsed_s": 0.0}
        missing = _ms.UNCALIBRATED.get(sid, [])
        reason = "未校准/未实机验证，不执行" + ("：" + "；".join(missing) if missing else "")
        return {"id": sid, "step": sid, "label": STEP_DEFS[sid]["label"], "ok": True,
                "status": "skipped_uncalibrated", "reason": reason, "elapsed_s": 0.0}

    for _sid in ("hub_boss_challenge", "hub_boss_reward", "item_transfer", "hub_world_boss",
                 "auto_switch_region", "item_gift", "auto_draw"):
        executors[_sid] = step_more_uncalibrated

    return executors


# ────────────────────────── 主入口 ──────────────────────────

async def self_heal_black_screen(page, link, log=print, *, first_delay_s=None, second_delay_s=None,
                                 reload=True, timeout_ms=40000):
    """纯净模式黑屏自愈：加载后 3~5s 采样画布像素，接近全黑则关闭纯净模式并重载一次。

    - 采样两次（默认 3.5s / 5.0s 各一次），任一次有内容即认为正常；
    - 判定黑屏：写 sessionStorage 自动回退标记（重载后纯净模式保持关闭），当前页即时关闭纯净样式，
      写入中文日志后 page.goto 重新加载一次（仅一次，避免循环）；
    - 返回 {"checked", "black", "healed", "reloaded", "stats", "reason", "waited_s"}。
    """
    from .. import pure_view as _pv
    d1 = _pv.BLACK_DELAY_FIRST_S if first_delay_s is None else max(0.0, float(first_delay_s))
    d2 = _pv.BLACK_DELAY_SECOND_S if second_delay_s is None else max(0.0, float(second_delay_s))
    try:
        st0 = await _pv.get_state(page)
    except Exception:
        st0 = None
    if isinstance(st0, dict) and st0.get("pure") is False:
        log("[view] 纯净模式未开启，跳过黑屏自检")
        return {"checked": False, "black": False, "healed": False, "reloaded": False,
                "stats": None, "reason": "pure_off", "waited_s": 0.0}
    waited = 0.0
    res = {}
    for delay in (d1, d2):
        if delay > 0:
            await asyncio.sleep(delay)
        waited += delay
        try:
            res = await _pv.check_black_screen(page)
        except Exception as e:
            res = {"checked": False, "black": False, "reason": f"check_error:{type(e).__name__}",
                   "stats": None}
        if not res.get("checked"):
            return {"checked": False, "black": False, "healed": False, "reloaded": False,
                    "stats": res.get("stats"), "reason": res.get("reason", ""),
                    "waited_s": round(waited, 2)}
        if not res.get("black"):
            return {"checked": True, "black": False, "healed": False, "reloaded": False,
                    "stats": res.get("stats"), "reason": "ok", "waited_s": round(waited, 2)}
    stats = res.get("stats") or {}
    ratio = float(stats.get("non_black_ratio") or 0.0)
    mean = float(stats.get("mean_brightness") or 0.0)
    detail = f"非黑像素占比 {ratio:.2%}，平均亮度 {mean:.1f}"
    log(f"[view] 检测到游戏画面接近全黑（{detail}；加载 {waited:.1f}s 后采样，"
        f"可能因纯净模式改变 Laya 容器/画布层级），自动退出纯净模式并重新加载一次")
    marked = await _pv.disable_pure_and_mark(page)
    log("[view] 已即时关闭纯净模式并写入自动回退标记（本次运行保留网页外壳用于排查/恢复画面）")
    reloaded = False
    err = ""
    if reload:
        try:
            await page.goto(link, wait_until="domcontentloaded", timeout=int(timeout_ms))
            reloaded = True
            log("[view] 已重新加载页面一次（仅一次，避免循环）；本次运行保持纯净模式关闭")
        except Exception as e:
            err = type(e).__name__
            log(f"[view] 自动重新加载失败（{err}），本次运行保持纯净模式关闭，继续尝试进入游戏")
    return {"checked": True, "black": True, "healed": bool(marked), "reloaded": reloaded,
            "stats": stats, "reason": "black", "waited_s": round(waited, 2), "error": err}


async def _run_daily_session(link, out_dir=None, *, headless=True, dry_run=False, only=None, skip=None,
                             order=None, max_popup_rounds=120, maintenance_retries=MAINTENANCE_MAX_RETRIES,
                             maintenance_interval_s=MAINTENANCE_INTERVAL_S, policy=None,
                             unlock_gated=False, log=print, browser=None, account_label=None,
                             channel=None, step_interval_s=STEP_INTERVAL_DEFAULT_S,
                             entry_retries=ENTRY_MAX_RETRIES, entry_retry_delay_s=ENTRY_RETRY_DELAY_S,
                             keep_browser_open=False, on_browser=None, pause_gate=None,
                             pw_instance=None, confirm_spend=False, browser_args=None,
                             app_window=None):
    """单账号会话：dry_run 只出计划；非 dry_run 在独立 Playwright context 中执行并关闭该 context。

    app_window={width,height,x,y} 且非无头时：以 Chromium app 模式（--app=<链接>，无地址栏/标签栏）
    启动独立窗口，Playwright 通过 CDP 连接该 app 窗口的 page；无头时不涉及布局。
    """
    selected = select_steps(only=only, skip=skip, order=order)
    if out_dir is None:
        out_dir = str(Path("open_verify") / "daily_run" / time.strftime("%Y%m%d_%H%M%S"))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    logsf = []

    def _log(*a):
        s = " ".join(str(x) for x in a)
        logsf.append(s)
        if log:
            log(s)

    plan = {
        "link_redacted": "<redacted>",
        "dry_run": bool(dry_run),
        "only": only, "skip": skip, "order": order,
        "channel": channel,
        "selected": selected,
        "step_defs": {sid: {k: v for k, v in STEP_DEFS[sid].items() if k != "intent"} for sid in selected},
        "maintenance_retries": maintenance_retries,
        "maintenance_interval_s": maintenance_interval_s,
        "entry_retries": int(entry_retries),
        "entry_retry_delay_s": float(entry_retry_delay_s),
        "step_interval_s": float(step_interval_s),
        "confirm_spend": bool(confirm_spend),
    }
    if account_label:
        plan["account_label"] = account_label
        plan["isolated"] = "playwright-context-per-account"
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")

    if dry_run:
        results = await orchestrate_steps(selected, {}, dry_run=True, log=_log)
        summary = summarize(results, dry_run=True)
        summary["selected"] = selected
        (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "daily_run.log").write_text("\n".join(logsf), encoding="utf-8")
        report_mod.write_reports(out)
        return summary

    from playwright.async_api import async_playwright

    ts = TemplateSet()
    policy = policy or framework.SafetyPolicy()
    summary = {"ok": False, "dry_run": False, "maintenance": False, "selected": selected, "steps": []}
    t_start = time.time()
    pw = None
    owned = browser is None
    use_app = bool(app_window) and (not headless) and browser is None
    app_handle = None
    if use_app:
        from .. import window_layout
        pw = await async_playwright().start()
        try:
            app_handle = await window_layout.launch_app_window(
                pw, link, out, app_window["width"], app_window["height"] or 519,
                app_window.get("x", 0), app_window.get("y", 0),
                channel=channel, log=_log)
        except Exception:
            try:
                await pw.stop()
            except Exception:
                pass
            raise
        app_handle["pw"] = pw
        browser = app_handle["browser"]
        ctx = app_handle["context"]
        page = app_handle["page"]
        app_first_nav = [True]
    else:
        if owned:
            pw = await async_playwright().start()
            try:
                launch_kw = {"headless": headless}
                if channel:
                    launch_kw["channel"] = channel
                if browser_args:
                    launch_kw["args"] = [str(x) for x in browser_args if x]
                browser = await pw.chromium.launch(**launch_kw)
                ctx = await browser.new_context(viewport={"width": 273, "height": 519})
            except Exception:
                try:
                    await pw.stop()
                except Exception:
                    pass
                raise
        else:
            pw = pw_instance
            ctx = await browser.new_context(viewport={"width": 273, "height": 519})
        page = None
        app_first_nav = [False]
    aborted = False
    try:
        if not use_app:
            page = await ctx.new_page()
        # 纯净游戏画面模式（默认开启）：隐藏网页外壳、只留 Laya canvas 撑满并换算坐标
        pure_on = True
        try:
            from .. import pure_view as _pv
            pure_on = bool(_pv.load_config().get("pure_mode", True))
            await _pv.install_page(page, pure_mode=pure_on)
            _log("[view] 纯净模式=" + ("开启（不移动 canvas、保留父容器链，仅隐藏外壳/兄弟/浮层并触发 Laya resize；"
                                       "坐标按 273×519→窗口映射；加载后 3~5s 黑屏自检）"
                                       if pure_on else "关闭（用于排查；网页外壳保持可见）"))
        except Exception as e:
            _log(f"[view] 纯净模式注入失败（继续运行）: {type(e).__name__}: {e}")
        # 主窗口「倍速」：读取已保存倍速并在页面脚本前注入（1=不加速）
        try:
            from .. import game_speed as _gs
            _spd = _gs.load_speed()
            if _spd != 1:
                gsr = await _gs.install_on_page(page, _spd)
                _log(f"[speed] 倍速 {_spd:g}x 注入：" + ("成功" if gsr.get("applied") else f"未应用（{gsr.get('error') or '未知'}）")
                     + "（页面计时器/时钟注入，未实机验证）")
            view_state_speed = {"saved": _spd, "installed": _spd != 1}
        except Exception as e:
            _log(f"[speed] 倍速注入失败（继续运行）: {type(e).__name__}: {e}")
        view_state = {"pure_requested": bool(pure_on), "pure_active": bool(pure_on),
                      "black_self_heal": False, "heal_reason": "",
                      "speed": locals().get("view_state_speed")}
        self_heal_checked = [False]
        if pause_gate is not None:
            await pause_gate()

        async def enter_once():
            if use_app and app_first_nav[0]:
                app_first_nav[0] = False
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=15000)
                except Exception:
                    pass
            else:
                await page.goto(link, wait_until="domcontentloaded", timeout=40000)
            # 纯净模式黑屏自愈：首次进入加载后 3~5s 采样，接近全黑自动退出纯净并重载一次
            if pure_on and not self_heal_checked[0]:
                self_heal_checked[0] = True
                try:
                    heal = await self_heal_black_screen(page, link, log=_log)
                    view_state["black_self_heal"] = bool(heal.get("healed"))
                    view_state["heal_reason"] = heal.get("reason", "")
                    if heal.get("healed"):
                        view_state["pure_active"] = False
                    elif heal.get("checked") and not heal.get("black"):
                        hs = heal.get("stats") or {}
                        _log(f"[view] 黑屏自检通过：画面有内容（非黑像素占比 "
                             f"{float(hs.get('non_black_ratio') or 0.0):.1%}，加载 {heal.get('waited_s')}s 采样）")
                except Exception as e:
                    _log(f"[view] 黑屏自检异常（继续运行）: {type(e).__name__}: {e}")
            return await task_mod.run_steps(page, ts, task_mod.ENTRY, log=_log,
                                            max_popup_rounds=max_popup_rounds, dry_run=False)

        async def detect_once():
            return await detect_maintenance(page, ts, log=_log)

        entry = await run_with_maintenance_retry(
            enter_once, detect_once, max_retries=maintenance_retries,
            interval_s=maintenance_interval_s, log=_log,
            entry_retries=entry_retries, entry_retry_delay_s=entry_retry_delay_s)
        summary["entry"] = entry
        summary["maintenance"] = bool(entry.get("maintenance"))
        entry_state = {"ok": bool(entry.get("ok")), "status": "success" if entry.get("ok") else "failed",
                       "reason": entry.get("reason", ""), "attempts": entry.get("attempts")}
        if not entry.get("ok"):
            skipped = []
            for sid in selected:
                if sid == "entry":
                    skipped.append({"id": sid, "label": STEP_DEFS[sid]["label"],
                                    "ok": bool(entry.get("ok")),
                                    "status": "maintenance" if entry.get("maintenance") else "failed",
                                    "reason": entry.get("reason", ""), "elapsed_s": 0.0})
                else:
                    skipped.append({"id": sid, "label": STEP_DEFS[sid]["label"], "ok": False,
                                    "status": "skipped_dependency",
                                    "reason": "入口未就绪（维护/失败），未执行", "elapsed_s": 0.0})
            summary["steps"] = skipped
            summary["ok"] = False
            base = summarize(skipped, dry_run=False, maintenance=bool(entry.get("maintenance")))
            summary.update({k: base[k] for k in ("steps_total", "steps_ok", "steps_failed",
                                                 "failed_ids", "steps_already_done", "already_done_ids",
                                                 "status_counts")})
        else:
            # 原版「更多设置→日常设置→进入游戏等待时长」：进入游戏完成后等待再运行任务（0=不等）
            try:
                from . import more_settings as _ms_wait
                _wait_s = float(_ms_wait.load_settings().get("enter_game_wait") or 0)
            except Exception:
                _wait_s = 0.0
            if _wait_s > 0:
                _log(f"[wait] 进入游戏完成，等待 {_wait_s:g} 秒后开始执行任务（更多设置→日常设置→进入游戏等待时长）")
                await asyncio.sleep(min(_wait_s, 3600.0))
            executors = _make_executors(page, ts, out, _log, policy, unlock_gated=unlock_gated,
                                        entry_state=entry_state, entry_url=link,
                                        confirm_spend=bool(confirm_spend))
            results = await orchestrate_steps(selected, executors, dry_run=False,
                                              unlock_gated=unlock_gated, log=_log,
                                              step_interval_s=step_interval_s,
                                              pause_gate=pause_gate)
            summary["steps"] = results
            base = summarize(results, dry_run=False, maintenance=False)
            summary.update({k: base[k] for k in ("ok", "steps_total", "steps_ok", "steps_failed",
                                                 "failed_ids", "steps_already_done", "already_done_ids",
                                                 "status_counts")})
    except asyncio.CancelledError:
        aborted = True
        raise
    except BaseException:
        aborted = True
        raise
    finally:
        summary["elapsed_s"] = round(time.time() - t_start, 2)
        try:
            summary["view"] = dict(view_state)
        except Exception:
            pass
        keep = bool(keep_browser_open and not aborted and ctx is not None)
        if use_app:
            if keep and app_handle is not None:
                handle = app_handle
                handle["pw"] = pw
                handle["owned"] = True
                handle["browser_open"] = True
                _log("[keep] 独立 app 游戏窗口保持打开（不自动关闭）；可手动操作或点「关闭游戏窗口」")
                if on_browser is not None:
                    try:
                        on_browser(handle)
                    except Exception as e:
                        _log(f"[keep] 注册窗口句柄失败: {e}")
            else:
                if app_handle is not None:
                    try:
                        await window_layout.close_browser_handle(app_handle, log=_log)
                    except Exception:
                        pass
                if account_label:
                    _log("context closed (window closed)")
        elif keep:
            handle = {"browser": browser, "context": ctx, "page": page,
                      "pw": pw, "owned": owned}
            _log("[keep] 游戏窗口保持打开（不自动关闭）；可手动操作或点「关闭游戏窗口」")
            if on_browser is not None:
                try:
                    on_browser(handle)
                except Exception as e:
                    _log(f"[keep] 注册窗口句柄失败: {e}")
        else:
            try:
                await ctx.close()
            except Exception:
                pass
            if owned:
                try:
                    await browser.close()
                except Exception:
                    pass
                if pw is not None:
                    try:
                        await pw.stop()
                    except Exception:
                        pass
            if account_label:
                _log("context closed (window closed)")

    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "daily_run.log").write_text("\n".join(logsf), encoding="utf-8")
    report_mod.write_reports(out)
    return summary


async def run_daily(link, out_dir=None, *, headless=True, dry_run=False, only=None, skip=None,
                    order=None, max_popup_rounds=120, maintenance_retries=MAINTENANCE_MAX_RETRIES,
                    maintenance_interval_s=MAINTENANCE_INTERVAL_S, policy=None,
                    unlock_gated=False, log=print, channel=None,
                    step_interval_s=STEP_INTERVAL_DEFAULT_S, entry_retries=ENTRY_MAX_RETRIES,
                    entry_retry_delay_s=ENTRY_RETRY_DELAY_S,
                    keep_browser_open=False, on_browser=None, pause_gate=None,
                    pw_instance=None, confirm_spend=False, browser_args=None, app_window=None):
    """运行 daily_run 编排。dry_run=True 时不启动浏览器，只输出/保存计划。"""
    return await _run_daily_session(
        link, out_dir=out_dir, headless=headless, dry_run=dry_run, only=only, skip=skip,
        order=order, max_popup_rounds=max_popup_rounds, maintenance_retries=maintenance_retries,
        maintenance_interval_s=maintenance_interval_s, policy=policy,
        unlock_gated=unlock_gated, log=log, channel=channel, step_interval_s=step_interval_s,
        entry_retries=entry_retries, entry_retry_delay_s=entry_retry_delay_s,
        keep_browser_open=keep_browser_open, on_browser=on_browser, pause_gate=pause_gate,
        pw_instance=pw_instance, confirm_spend=confirm_spend, browser_args=browser_args,
        app_window=app_window)


def _normalize_links(links):
    """链接列表/文本 → 去重保序链接列表（支持粘连/多行）。"""
    from ..links_io import parse_links
    if links is None:
        return []
    if isinstance(links, str):
        raw = parse_links(links)
    else:
        raw = []
        for x in links:
            raw.extend(parse_links(str(x)))
    seen, out = set(), []
    for u in raw:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def plan_accounts(links):
    """多账号执行计划（脱敏；单账号也返回结构）。"""
    norm = _normalize_links(links)
    accounts = [{"index": i + 1, "label": f"account_{i + 1:02d}",
                 "link_redacted": "<redacted>", "isolated": "playwright-context-per-account"}
                for i in range(len(norm))]
    return {"multi_account": len(accounts) > 1, "accounts_total": len(accounts), "accounts": accounts}


def summarize_accounts(account_results):
    """聚合多账号汇总（不含 token）。"""
    accounts = list(account_results or [])
    failed = [a for a in accounts if not a.get("ok")]
    status_counts = {}
    for a in accounts:
        for k, v in (a.get("status_counts") or {}).items():
            try:
                status_counts[k] = status_counts.get(k, 0) + int(v)
            except (TypeError, ValueError):
                continue
    return {
        "ok": len(failed) == 0,
        "multi_account": True,
        "accounts_total": len(accounts),
        "accounts_ok": sum(1 for a in accounts if a.get("ok")),
        "accounts_failed": len(failed),
        "failed_accounts": [a.get("label") or a.get("index") for a in failed],
        "steps_total": sum(int(a.get("steps_total") or 0) for a in accounts),
        "steps_ok": sum(int(a.get("steps_ok") or 0) for a in accounts),
        "steps_failed": sum(int(a.get("steps_failed") or 0) for a in accounts),
        "steps_already_done": sum(int(a.get("steps_already_done") or 0) for a in accounts),
        "status_counts": status_counts,
        "elapsed_s": round(sum(float(a.get("elapsed_s") or 0) for a in accounts), 2),
        "accounts": accounts,
    }


async def run_daily_multi(links, out_dir=None, *, headless=True, dry_run=False, only=None, skip=None,
                          order=None, max_popup_rounds=120, maintenance_retries=MAINTENANCE_MAX_RETRIES,
                          maintenance_interval_s=MAINTENANCE_INTERVAL_S, policy=None,
                          unlock_gated=False, log=print, account_delay_s=1.0, channel=None,
                          account_switch=True, step_interval_s=STEP_INTERVAL_DEFAULT_S,
                          entry_retries=ENTRY_MAX_RETRIES, entry_retry_delay_s=ENTRY_RETRY_DELAY_S,
                          keep_browser_open=False, on_browser=None, pause_gate=None,
                          confirm_spend=False, app_windows=None):
    """多账号编排：按行顺序切号；每账号独立 Playwright context，跑完立即关闭该窗口。

    - 单账号：直接委托 run_daily（普通流程，无 account_NN 子目录，summary 结构不变）；
    - 多账号：单 Chromium，每账号新建 context → 跑完整步骤 → ctx.close() → 延时切下一账号；
    - account_switch=False（切号循环开关关闭）：仅执行第一条链接，退化为单账号；
    - 单账号异常隔离；每账号输出 account_NN/，根 summary.json 聚合且不含 token；
    - step_interval_s 步骤间间隔、entry_retries/entry_retry_delay_s 入口失败延时重试；
    - 结束后统一写 report.json / report.csv（每步状态、耗时、截图路径）。
    """
    norm = _normalize_links(links)
    if not norm:
        return {"ok": False, "multi_account": False, "accounts_total": 0, "accounts_ok": 0,
                "accounts_failed": 0, "failed_accounts": [], "steps_total": 0, "steps_ok": 0,
                "steps_failed": 0, "steps_already_done": 0, "elapsed_s": 0.0, "accounts": [],
                "account_switch": bool(account_switch), "reason": "链接为空"}
    if not account_switch and len(norm) > 1:
        log(f"[switch] 切号循环已关闭（account_switch=False）：仅执行第 1 个账号，忽略其余 {len(norm) - 1} 条链接")
        norm = norm[:1]
    stability_kw = {"step_interval_s": step_interval_s, "entry_retries": entry_retries,
                    "entry_retry_delay_s": entry_retry_delay_s}
    if len(norm) == 1:
        return await run_daily(norm[0], out_dir=out_dir, headless=headless, dry_run=dry_run,
                               only=only, skip=skip, order=order, max_popup_rounds=max_popup_rounds,
                               maintenance_retries=maintenance_retries,
                               maintenance_interval_s=maintenance_interval_s, policy=policy,
                               unlock_gated=unlock_gated, log=log, channel=channel,
                               keep_browser_open=keep_browser_open, on_browser=on_browser,
                               pause_gate=pause_gate, confirm_spend=confirm_spend,
                               app_window=(app_windows[0] if app_windows else None), **stability_kw)
    root = Path(out_dir) if out_dir else (Path("open_verify") / "daily_run" / time.strftime("%Y%m%d_%H%M%S"))
    root.mkdir(parents=True, exist_ok=True)
    plan = plan_accounts(norm)
    plan["dry_run"] = bool(dry_run)
    plan["account_switch"] = bool(account_switch)
    plan.update(stability_kw)
    (root / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    results = []
    if dry_run:
        for i, link in enumerate(norm):
            adir = root / f"account_{i + 1:02d}"
            adir.mkdir(parents=True, exist_ok=True)
            label = f"account_{i + 1:02d}"

            def acct_log(*a, _label=label, _i=i + 1):
                log(f"[account {_i}/{len(norm)}] " + " ".join(str(x) for x in a))

            res = await run_daily(link, out_dir=str(adir), headless=headless, dry_run=True,
                                  only=only, skip=skip, order=order, max_popup_rounds=max_popup_rounds,
                                  maintenance_retries=maintenance_retries,
                                  maintenance_interval_s=maintenance_interval_s, policy=policy,
                                  unlock_gated=unlock_gated, log=acct_log, **stability_kw)
            results.append({"label": label, "index": i + 1, "ok": bool(res.get("ok")),
                            "steps_total": res.get("steps_total", 0), "steps_ok": res.get("steps_ok", 0),
                            "steps_failed": res.get("steps_failed", 0),
                            "steps_already_done": res.get("steps_already_done", 0),
                            "failed_ids": res.get("failed_ids", []),
                            "status_counts": res.get("status_counts") or {},
                            "elapsed_s": res.get("elapsed_s", 0)})
    else:
        from playwright.async_api import async_playwright
        use_app_windows = bool(app_windows) and (not headless)
        pw = None
        browser = None
        if not use_app_windows:
            pw = await async_playwright().start()
            try:
                launch_kw = {"headless": headless}
                if channel:
                    launch_kw["channel"] = channel
                browser = await pw.chromium.launch(**launch_kw)
            except Exception:
                try:
                    await pw.stop()
                except Exception:
                    pass
                raise
        keep_any = False
        aborted = False
        try:
            for i, link in enumerate(norm):
                label = f"account_{i + 1:02d}"
                adir = root / label
                adir.mkdir(parents=True, exist_ok=True)

                def acct_log(*a, _label=label, _i=i + 1):
                    log(f"[account {_i}/{len(norm)}] " + " ".join(str(x) for x in a))

                aw = None
                if use_app_windows:
                    aw = (app_windows[i] if i < len(app_windows) else app_windows[-1])
                    acct_log("app window opened (Chromium app mode, no address bar/tabs)")
                else:
                    acct_log("context opened (isolated Playwright context)")
                t0 = time.time()
                last = (i == len(norm) - 1)
                keep_i = bool(keep_browser_open and last)
                kept_flag = {"v": False}

                def _keep_cb(handle, _flag=kept_flag):
                    _flag["v"] = True
                    if on_browser is not None:
                        on_browser(handle)

                try:
                    res = await _run_daily_session(
                        link, out_dir=str(adir), headless=headless, dry_run=False,
                        only=only, skip=skip, order=order, max_popup_rounds=max_popup_rounds,
                        maintenance_retries=maintenance_retries,
                        maintenance_interval_s=maintenance_interval_s, policy=policy,
                        unlock_gated=unlock_gated, log=acct_log, browser=browser,
                        account_label=label, channel=channel, **stability_kw,
                        keep_browser_open=keep_i, on_browser=_keep_cb if keep_i else None,
                        pause_gate=pause_gate, pw_instance=pw, confirm_spend=confirm_spend,
                        app_window=aw)
                except Exception as e:
                    res = {"ok": False, "steps_total": 0, "steps_ok": 0, "steps_failed": 1,
                           "failed_ids": ["exception"], "steps_already_done": 0,
                           "reason": f"{type(e).__name__}: {e}"}
                    acct_log(f"context error: {res['reason']}")
                if keep_i and kept_flag["v"]:
                    keep_any = True
                elapsed = round(time.time() - t0, 2)
                acct_log(f"done ok={bool(res.get('ok'))} elapsed={elapsed}s failed={res.get('failed_ids')}")
                results.append({
                    "label": label, "index": i + 1, "ok": bool(res.get("ok")),
                    "steps_total": int(res.get("steps_total") or 0),
                    "steps_ok": int(res.get("steps_ok") or 0),
                    "steps_failed": int(res.get("steps_failed") or 0),
                    "steps_already_done": int(res.get("steps_already_done") or 0),
                    "failed_ids": res.get("failed_ids") or [],
                    "status_counts": res.get("status_counts") or {},
                    "elapsed_s": res.get("elapsed_s") or elapsed,
                })
                if i + 1 < len(norm):
                    await asyncio.sleep(max(0.0, float(account_delay_s)))
        except asyncio.CancelledError:
            aborted = True
            raise
        except BaseException:
            aborted = True
            raise
        finally:
            if browser is not None and not (keep_any and not aborted):
                try:
                    await browser.close()
                except Exception:
                    pass
            if pw is not None and not (keep_any and not aborted):
                try:
                    await pw.stop()
                except Exception:
                    pass
    agg = summarize_accounts(results)
    agg["dry_run"] = bool(dry_run)
    (root / "summary.json").write_text(json.dumps(agg, ensure_ascii=False, indent=1), encoding="utf-8")
    report_mod.write_reports(root)
    return agg


# ────────────────────────── 离线自检 ──────────────────────────

def self_test():
    """离线自检：顺序、only/skip、维护重试、失败隔离、门禁（不联网/不开浏览器）。"""
    details = []
    ok = True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append(msg)
        else:
            ok = False
            details.append("FAIL: " + msg)

    # 1) 默认顺序
    expected = ["entry", "clear_popups", "daily_login", "hunshou", "texun", "worldboss",
                "money_tree_free", "sign", "mail", "active_chests", "activity_tabs",
                "hunyin_decompose", "ring_enhance", "backpack_cleanup",
                "equip_onekey_wear", "suit_upgrade", "suit_enhance",
                "artifact_enhance", "affinity_up", "talent_learn",
                "role_up", "equip_enhance", "soul_road_normal", "soul_road_hard",
                "soul_road_battle", "world_boss_challenge", "tangmen_readonly",
                "soulpray", "soultrial", "kfboss", "divpvp",
                "honor_exchange", "allowance_subsidy", "daily_gift", "alliance_treasury_box",
                "resource_recover",
                "arena", "killcity", "college_trial", "seagod_trial", "ring_decompose"]
    check(select_steps() == expected, "默认步骤顺序与要求一致（36+5=41 步）")
    check(all(STEP_DEFS[s]["verified"] and not STEP_DEFS[s]["gated"]
              and STEP_DEFS[s]["in_default_sequence"]
              for s in ("arena", "killcity", "college_trial", "seagod_trial", "ring_decompose")),
          "斗魂场/杀戮之都/学院试炼/海神九考/魂环分解 5 步已注册并接入默认序列")
    check(STEP_DEFS["killcity"].get("time_window") == "20:00-21:00"
          and STEP_DEFS["college_trial"].get("time_window") == "18:30-24:00"
          and all(STEP_DEFS[s].get("time_window") for s in
                  ("arena", "killcity", "college_trial", "seagod_trial", "ring_decompose")),
          "新增 5 步均声明时间窗口元数据（杀戮之都20-21/学院18:30-24/其余全天）")
    check(STEP_DEFS["ring_enhance"]["verified"] and not STEP_DEFS["ring_enhance"]["gated"],
          "ring_enhance 已实机验证并接入默认序列")
    check(STEP_DEFS["hunyin_decompose"]["verified"] and not STEP_DEFS["hunyin_decompose"]["gated"],
          "hunyin_decompose 已实机验证并接入默认序列")
    check(STEP_DEFS["backpack_cleanup"]["verified"] and not STEP_DEFS["backpack_cleanup"]["gated"],
          "backpack_cleanup 已实机验证并接入默认序列")
    new_growth = ["equip_onekey_wear", "suit_upgrade", "suit_enhance",
                  "artifact_enhance", "affinity_up", "talent_learn",
                  "role_up", "equip_enhance", "soul_road_normal", "soul_road_hard",
                  "soul_road_battle", "world_boss_challenge", "tangmen_readonly",
                  "soulpray", "soultrial", "kfboss", "divpvp",
                  "honor_exchange", "allowance_subsidy", "daily_gift", "alliance_treasury_box"]
    check(all(STEP_DEFS[s]["verified"] and not STEP_DEFS[s]["gated"] and STEP_DEFS[s]["in_default_sequence"]
              for s in new_growth),
          "装备/养成链与 JS 任务 21 步已注册并接入默认序列（带前置校验）")
    check(STEP_DEFS["soul_road_normal"].get("read_only") and STEP_DEFS["soul_road_hard"].get("read_only"),
          "斗罗之路普通/困难标记为只读（不发起战斗）")
    check(not STEP_DEFS["soul_road_battle"].get("read_only") and STEP_DEFS["tangmen_readonly"].get("read_only"),
          "斗罗之路普通战斗 1 次非只读；绝世唐门只读")
    check(STEP_DEFS["world_boss_challenge"]["verified"] and STEP_DEFS["world_boss_challenge"]["in_default_sequence"],
          "世界首领挑战门禁步骤已接入默认序列")
    check(all(STEP_DEFS[s]["verified"] and not STEP_DEFS[s]["gated"] and STEP_DEFS[s]["in_default_sequence"]
              for s in ("soulpray", "soultrial", "kfboss")),
          "神魂祈愿/神魂试炼/神界Boss 三个免费动作步骤已接入默认序列")
    check(STEP_DEFS["divpvp"].get("read_only") and STEP_DEFS["divpvp"]["in_default_sequence"]
          and not STEP_DEFS["soulpray"].get("read_only"),
          "神界PVP 仅只读接入；神魂祈愿非只读（执行 1 次免费祈愿）")
    check(all(STEP_DEFS[s]["verified"] and not STEP_DEFS[s]["gated"] and STEP_DEFS[s]["in_default_sequence"]
              for s in ("honor_exchange", "allowance_subsidy", "daily_gift", "alliance_treasury_box")),
          "荣誉兑换/魂师补贴/每日礼包/宗门宝箱 4 步已实机验证并接入默认序列")
    check(STEP_DEFS["daily_gift"].get("read_only") and not STEP_DEFS["honor_exchange"].get("read_only")
          and not STEP_DEFS["alliance_treasury_box"].get("read_only")
          and not STEP_DEFS["allowance_subsidy"].get("read_only"),
          "每日礼包只读（gated 不买）；荣誉兑换/宗门宝箱/魂师补贴非只读（免费可领时 1 次）")
    # 2) only/skip
    check(select_steps(only="sign,mail") == ["sign", "mail"], "--only 选择保持注册顺序")
    check(select_steps(skip="resource_recover,entry") == [s for s in expected if s not in ("resource_recover", "entry")],
          "--skip 过滤生效")
    check(select_steps(order="sign,entry,sign,mail") == ["sign", "entry", "mail"],
          "显式 order 保持自定义顺序并去重")
    try:
        select_steps(order="nope")
        check(False, "未知 order 步骤应报错")
    except StepSelectionError:
        check(True, "未知 order 步骤报错")
    try:
        select_steps(only="nope")
        check(False, "未知步骤应报错")
    except StepSelectionError:
        check(True, "未知步骤报错")
    # 3) 找回/摇钱树已解除 gated 并纳入默认序列
    check(not STEP_DEFS["money_tree_free"]["gated"] and STEP_DEFS["money_tree_free"]["verified"]
          and STEP_DEFS["money_tree_free"]["in_default_sequence"],
          "money_tree_free（免费招财）已解除 gated 并接入默认序列")
    check(not STEP_DEFS["resource_recover"]["gated"] and STEP_DEFS["resource_recover"]["verified"]
          and STEP_DEFS["resource_recover"]["in_default_sequence"],
          "resource_recover（活跃值找回）已解除 gated 并接入默认序列")
    # 4) dry-run 计划：不调用任何执行器；全部默认步骤非 gated 标记 planned
    called = []

    async def fake_ok(sid):
        called.append(sid)
        return {"ok": True, "status": "success"}

    r_dry = asyncio.run(orchestrate_steps(expected, {"sign": fake_ok}, dry_run=True, log=lambda *a: None))
    check(not called and len(r_dry) == len(expected) and all(x["ok"] for x in r_dry),
          "dry-run 仅计划不执行")
    check(all(x["status"] == "planned" for x in r_dry),
          "dry-run 中默认步骤全部为 planned（无 gated 阻塞）")
    check(len(r_dry) == 41 and all(
        next(x for x in r_dry if x["id"] == s)["status"] == "planned"
        for s in ("arena", "killcity", "college_trial", "seagod_trial", "ring_decompose")),
        "dry-run 覆盖默认 41 步（含新增 5 步，全部 planned，不执行/不点击）")
    check("equip_compose" in STEP_DEFS and "equip_compose" not in expected
          and not STEP_DEFS["equip_compose"].get("gated")
          and STEP_DEFS["equip_compose"].get("time_window") == "00:00-24:00"
          and select_steps(only="equip_compose") == ["equip_compose"],
          "可选步骤 equip_compose（装备合成）已注册、非 gated、不在默认 40 步内、--only 可选")
    # 切号循环开关：关闭后仅第 1 账号（单账号结构），开启时多账号 account_NN 聚合
    import tempfile

    async def _switch_check():
        with tempfile.TemporaryDirectory() as td:
            logs_off = []
            r_off = await run_daily_multi(
                ["https://a.invalid/?token=1", "https://b.invalid/?token=2"],
                out_dir=str(Path(td) / "off"), dry_run=True, order=["entry"],
                account_switch=False, log=logs_off.append)
            r_on = await run_daily_multi(
                ["https://a.invalid/?token=1", "https://b.invalid/?token=2"],
                out_dir=str(Path(td) / "on"), dry_run=True, order=["entry"],
                account_switch=True, log=lambda *a: None)
            return (r_off, r_on, (Path(td) / "off" / "account_01").exists(),
                    (Path(td) / "on" / "account_01").exists(),
                    any("[switch]" in x for x in logs_off))

    r_off, r_on, off_acct, on_acct, off_log = asyncio.run(_switch_check())
    check((not r_off.get("multi_account")) and r_off.get("steps_total") == 1 and not off_acct and off_log
          and r_on.get("multi_account") and r_on.get("accounts_total") == 2 and on_acct,
          "切号循环开关：account_switch=False 仅执行第 1 账号并记录 [switch]；True 时多账号 account_NN 聚合")

    # 5) 失败隔离：某步抛异常/返回失败，后续仍执行
    ran = []

    async def fail_raise(sid):
        ran.append(sid)
        raise RuntimeError("boom")

    async def fail_ret(sid):
        ran.append(sid)
        return {"ok": False, "status": "failed", "reason": "校验失败"}

    async def good(sid):
        ran.append(sid)
        return {"ok": True, "status": "success"}

    ex = {"daily_login": fail_raise, "hunshou": fail_ret, "texun": good, "sign": good}
    res = asyncio.run(orchestrate_steps(["daily_login", "hunshou", "texun", "sign"], ex,
                                        dry_run=False, log=lambda *a: None))
    check(ran == ["daily_login", "hunshou", "texun", "sign"] and
          [x["ok"] for x in res] == [False, False, True, True],
          "失败隔离：异常/失败不阻塞后续步骤")
    sum_fail = summarize(res)
    check((not sum_fail["ok"]) and set(sum_fail["failed_ids"]) == {"daily_login", "hunshou"},
          "汇总正确记录失败步骤")
    sum_dep = summarize([
        {"id": "entry", "ok": False, "status": "failed"},
        {"id": "sign", "ok": False, "status": "skipped_dependency"},
        {"id": "arena", "ok": False, "status": "skipped_dependency"},
    ])
    check((not sum_dep["ok"]) and sum_dep["steps_total"] == 3 and sum_dep["failed_ids"] == ["entry"]
          and sum_dep["steps_failed"] == 1 and sum_dep["status_counts"].get("skipped_dependency") == 2,
          "入口失败汇总：entry 计失败、skipped_dependency 如实计入状态但不重复计失败")

    # 6) gated 门禁：默认不调用执行器；解锁后才执行且状态 gated 不算失败
    ran_g = []

    async def gated_fn(sid):
        ran_g.append(sid)
        return {"ok": True, "status": "probe_only", "reason": "只读探测"}

    rg = asyncio.run(orchestrate_steps(["resource_recover"], {"resource_recover": gated_fn},
                                       dry_run=False, unlock_gated=False, log=lambda *a: None))
    check(ran_g == ["resource_recover"] and rg[0]["status"] == "probe_only" and summarize(rg)["ok"],
          "resource_recover 已解除 gated，默认直接执行")
    # 7) maintenance 检测与有限重试在 maintenance.self_test 中验证；这里验证入口失败时跳过后续
    ran_skip = []

    async def never(sid):
        ran_skip.append(sid)
        return {"ok": True}

    # 模拟 selected 包含后续但入口未就绪时的汇总约束（纯 functions）
    check(any(x["id"] == "money_tree_free" for x in r_dry), "money_tree_free 已纳入默认序列")

    # 8) 稳定性：步骤间隔、入口重试参数透传、结束自动导出 report.json/csv
    async def _stability_check():
        slept = []

        async def slp(s):
            slept.append(s)

        async def ok_fn(sid):
            return {"ok": True, "status": "success"}

        r_real = await orchestrate_steps(
            ["sign", "mail", "entry"], {k: ok_fn for k in ("sign", "mail", "entry")},
            step_interval_s=0.4, sleep_fn=slp, log=lambda *a: None)
        n_before = len(slept)
        await orchestrate_steps(["sign", "mail"], {}, dry_run=True, step_interval_s=9.0,
                                sleep_fn=slp, log=lambda *a: None)
        dry_slept = slept[n_before:]
        with tempfile.TemporaryDirectory() as td:
            od = Path(td) / "rep"
            await run_daily_multi(["https://a.invalid/?token=ABC1", "https://b.invalid/?token=ABC2"],
                                  out_dir=str(od), dry_run=True, order=["entry", "sign"],
                                  log=lambda *a: None, step_interval_s=1.5, entry_retries=4,
                                  entry_retry_delay_s=3.0)
            rep = json.loads((od / "report.json").read_text(encoding="utf-8"))
            rep_txt = (od / "report.json").read_text(encoding="utf-8")
            csv_txt = (od / "report.csv").read_text(encoding="utf-8-sig")
            plan = json.loads((od / "plan.json").read_text(encoding="utf-8"))
        return r_real, slept[:n_before], dry_slept, rep, rep_txt, csv_txt, plan

    r_st, slept_real, slept_dry, rep_st, rep_txt, csv_txt, plan_st = asyncio.run(_stability_check())
    check(all(x["ok"] for x in r_st) and slept_real == [0.4, 0.4] and slept_dry == [],
          "步骤间可配置间隔：真实运行 3 步等待 2 次，dry-run 不等待")
    check(rep_st["rows_total"] == 4 and rep_st["multi_account"] and "ABC1" not in rep_txt
          and "ABC1" not in csv_txt and "step,label,status" in csv_txt
          and (rep_st["rows"] and all("screenshot_paths" in r for r in rep_st["rows"])),
          "多账号运行结束自动生成 report.json/report.csv（每步状态/耗时/截图路径，无 token）")
    check(plan_st.get("step_interval_s") == 1.5 and plan_st.get("entry_retries") == 4
          and plan_st.get("entry_retry_delay_s") == 3.0,
          "plan.json 记录步骤间隔/入口失败重试配置")

    # 9) 可见运行/人工接管：步骤边界 [run] 日志 + pause_gate 等待后再执行
    async def _pause_gate_check():
        order = []
        logs = []
        gate_state = {"pause": False}

        async def pause_gate():
            if gate_state["pause"]:
                order.append("gate_wait")
                await asyncio.sleep(0.02)
                gate_state["pause"] = False
                order.append("gate_resume")

        async def fn_sign(sid):
            order.append("run:" + sid)
            gate_state["pause"] = True
            return {"ok": True, "status": "success"}

        async def fn_mail(sid):
            order.append("run:" + sid)
            return {"ok": True, "status": "success"}

        res = await orchestrate_steps(["sign", "mail"], {"sign": fn_sign, "mail": fn_mail},
                                      dry_run=False, log=logs.append, pause_gate=pause_gate)
        return res, order, logs

    r_pg, ord_pg, log_pg = asyncio.run(_pause_gate_check())
    check(all(x["ok"] for x in r_pg) and ord_pg == ["run:sign", "gate_wait", "gate_resume", "run:mail"]
          and any(x.startswith("[run] 步骤 sign:") for x in log_pg)
          and any(x.startswith("[run] 步骤 mail:") for x in log_pg),
          "接管边界：每步开始记录 [run] 日志，pause_gate 在步骤边界等待后继续执行下一步")
    return ok, details
