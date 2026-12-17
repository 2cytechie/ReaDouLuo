"""受控 JS 适配层（页面 com.game / Laya 运行时）。

策略：
- 只读探测默认允许，但只能调用 READONLY_PROBES 注册表中的固定 JS（不接受任意表达式）；
- 任何会改变状态的调用必须同时满足：动作在显式白名单 allowed_actions 中、
  消费类开启 allow_consumable、付费/复活类开启 allow_paid（后两者默认关闭）；
- 购买/钻石/支付/拍卖/复活/赠出类动作一律标记 paid=True，默认拒绝且不自动执行；
- 本模块只提供受控能力与离线自检，不主动发起任何游戏动作。
"""
import asyncio
import json
import re
from dataclasses import dataclass


class AdapterError(RuntimeError):
    pass


class UnknownProbe(AdapterError):
    pass


class UnknownAction(AdapterError):
    pass


class ActionDenied(AdapterError):
    pass


PAID_PATTERN = re.compile(
    r"(buy|pay|diamond|auction|relive|gift|charge|recharge|purchase|sell|consume|cost)",
    re.I,
)


# ---------------------------------------------------------------------------
# 只读探测（默认允许，只读取状态，不调用 req*/send/改变状态）
# ---------------------------------------------------------------------------
_JS_LAYA_READY = r"""() => { try { return !!(window.Laya && window.Laya.stage); } catch(e) { return false; } }"""

_JS_DAYTASK_STATE = r"""() => { try {
  const L = window.Laya;
  const TM = (window.com && com.game.task && com.game.task.model && com.game.task.model.TaskModel && com.game.task.model.TaskModel.ins) || null;
  const out = {ok: true, laya: !!(L && L.stage), finishPoint: null, claimedIds: [], activeSum: 0, items: []};
  if (TM) {
    try {
      const init = TM.initialData || {};
      out.finishPoint = init.finishPoint;
      out.claimedIds = Array.isArray(init.finishPointRewIdList) ? init.finishPointRewIdList.slice(0, 40) : [];
    } catch(e) {}
    try { for (const x of (TM.activeData || [])) out.activeSum += (x.nowActiveValue || 0); } catch(e) {}
  }
  if (!L || !L.stage) return out;
  const sx = (window.innerWidth || 273) / (L.stage.width || 576);
  const sy = (window.innerHeight || 519) / (L.stage.height || 1096);
  const seen = new Set(); let panel = null;
  const find = (n, d) => {
    if (!n || seen.has(n) || d > 16 || panel) return; seen.add(n);
    try { if (n._uiFileName === 'X5_DayTaskPanel' && n.visible) panel = n; } catch(e) {}
    let ch = null; try { ch = n._childs || null; } catch(e) {}
    if (ch) for (const c of ch) find(c, d + 1);
  };
  find(L.stage, 0);
  out.panel = !!panel;
  if (panel) {
    const s2 = new Set();
    const walk = (n, d) => {
      if (!n || s2.has(n) || d > 20) return; s2.add(n);
      let nm = ''; try { nm = n.name || ''; } catch(e) {}
      let vis = true; try { if (n.visible === false) vis = false; } catch(e) {}
      if (vis && /^item\d+$/.test(nm)) {
        let c = null;
        try { const p = n.localToGlobal(new L.Point((n.width || 0) / 2, (n.height || 0) / 2)); c = [Math.round(p.x * sx), Math.round(p.y * sy)]; } catch(e) {}
        if (c && c[1] >= 55 && c[1] <= 125) {
          const texts = [];
          let stamped = false;
          const scan = (m, dd) => {
            if (!m || dd > 8) return;
            let t = ''; try { if (typeof m.text === 'string') t = m.text.trim(); } catch(e) {}
            if (t) texts.push(t);
            let sk = ''; try { sk = m.skin || m._skin || ''; } catch(e) {}
            let mv = true; try { if (m.visible === false) mv = false; } catch(e) {}
            if (mv && sk.indexOf('tipword_ylq') >= 0) stamped = true;
            let ch = null; try { ch = m._childs || null; } catch(e) {}
            if (ch) for (const x of ch) scan(x, dd + 1);
          };
          scan(n, 0);
          out.items.push({name: nm, taskId: n.taskId || null, texts: texts.slice(0, 20), stamped: stamped, c: c});
        }
      }
      let ch = null; try { ch = n._childs || null; } catch(e) {}
      if (ch) for (const x of ch) walk(x, d + 1);
    };
    walk(panel, 0);
  }
  return out;
} catch(e) { return {ok: false, err: String(e)}; } }"""

_JS_SIGNVIEW_STATE = r"""() => { try {
  const L = window.Laya; if (!L || !L.stage) return {ok: false, laya: false};
  const seen = new Set(); let panel = null;
  const find = (n, d) => {
    if (!n || seen.has(n) || d > 16 || panel) return; seen.add(n);
    try { if (n._uiFileName === 'X5_SignView' && n.visible) panel = n; } catch(e) {}
    let ch = null; try { ch = n._childs || null; } catch(e) {}
    if (ch) for (const c of ch) find(c, d + 1);
  };
  find(L.stage, 0);
  if (!panel) return {ok: true, open: false};
  const sd = panel.curSignData || {};
  return {ok: true, open: true, canSignDay: sd.canSignDay, isSigned: sd.isSigned,
          totalDays: sd.totalDays, canAddSignDays: sd.canAddSignDays};
} catch(e) { return {ok: false, err: String(e)}; } }"""

_JS_KFBOSS_STATE = r"""() => { try {
  const C = window.com && com.game.kfboss && com.game.kfboss.KFBossControl && com.game.kfboss.KFBossControl.ins;
  if (!C) return {ok: true, available: false};
  const M = C.model || {};
  const MC = window.com && com.game.map && com.game.map.control && com.game.map.control.MapControl && com.game.map.control.MapControl.ins;
  let inTransit = null;
  try { if (MC && typeof MC.isKFBoss === 'function') inTransit = !!MC.isKFBoss(); } catch(e) {}
  return {ok: true, available: true, inTransit: inTransit, preMapId: M.preMapId || M._preMapId || null,
          colId: M.colId || M._colId || null, pathToMapId: M.pathToMapId || null,
          totalTiredTimes: M.totalTiredTimes, curSelectMapId: M.curSelectMapId || null,
          transCfgLen: (M.transCfgArr || []).length};
} catch(e) { return {ok: false, err: String(e)}; } }"""

_JS_PRAY_STATE = r"""() => { try {
  const PM = window.com && com.game.pray && com.game.pray.model && com.game.pray.model.PrayModel && com.game.pray.model.PrayModel.ins;
  if (!PM) return {ok: true, available: false};
  return {ok: true, available: true, freeTime: PM._freeTime, maxTimes: PM._maxTimes,
          totalTimes: PM._totalTimes, usedTimes: PM._usedTimes, beforeTimes: PM._beforeTimes,
          lastTimes: PM._lastTimes, maxGold: PM._maxGold, itemId: PM.ITEMID || null};
} catch(e) { return {ok: false, err: String(e)}; } }"""

_JS_SOULTRIAL_STATE = r"""() => { try {
  const C = window.com && com.game.throneTrain && com.game.throneTrain.ThroneTrainControl && com.game.throneTrain.ThroneTrainControl.ins;
  if (!C) return {ok: true, available: false};
  let mapId = null;
  try { mapId = com.game.model.UserObj.ins.playerInfo._mapId; } catch(e) {}
  return {ok: true, available: true, startFloor: C.startFloor, maxFloor: C.maxFloor,
          currRound: C.currRound, limitRound: C.limitRound, maxPass: C.maxPass,
          curFloor: C.curFloor, hpCount: C.hpCount, damageCount: C.damageCount,
          curMonsterNum: C.curMonsterNum, leftLen: (C.leftMaps || []).length,
          rightLen: (C.rightMaps || []).length, mapId: mapId};
} catch(e) { return {ok: false, err: String(e)}; } }"""

_JS_DIVPVP_STATE = r"""() => { try {
  const C = window.com && com.game.divinityPvp && com.game.divinityPvp.DivinityPvpControl && com.game.divinityPvp.DivinityPvpControl.ins;
  if (!C) return {ok: true, available: false};
  const M = C._model || {};
  let panelOpen = null;
  try { if (typeof C.checkInGamePanel === 'function') panelOpen = !!C.checkInGamePanel(); } catch(e) {}
  return {ok: true, available: true, panelOpen: panelOpen, curTotalState: M.curTotalState || 0,
          curCityInfo: M.curCityInfo || null, usePoolTimes: M.usePoolTimes || 0,
          useOutofBattleTimes: M.useOutofBattleTimes || 0, useTeleportTimes: M.useTeleportTimes || 0,
          firstToDead: !!M.firstToDead, cityCount: M._cityInfoMap ? Object.keys(M._cityInfoMap).length : null,
          playerCount: M._playerInfoMap ? Object.keys(M._playerInfoMap).length : null,
          hasSelfInfo: !!M._selfInfo};
} catch(e) { return {ok: false, err: String(e)}; } }"""

_JS_PANEL_TEXTS = r"""(panelName) => { try {
  const L = window.Laya; if (!L || !L.stage) return {ok: false, laya: false, open: false};
  const sx = (window.innerWidth || 273) / (L.stage.width || 576);
  const sy = (window.innerHeight || 519) / (L.stage.height || 1096);
  const seen = new Set(); let panel = null;
  const find = (n, d) => {
    if (!n || seen.has(n) || d > 18 || panel) return; seen.add(n);
    try { if (n._uiFileName === panelName && n.visible) panel = n; } catch(e) {}
    let ch = null; try { ch = n._childs || null; } catch(e) {}
    if (ch) for (const c of ch) find(c, d + 1);
  };
  find(L.stage, 0);
  if (!panel) return {ok: true, open: false};
  const texts = [];
  const walk = (n, d) => {
    if (!n || d > 16) return;
    let vis = true; try { if (n.visible === false) vis = false; } catch(e) {}
    let t = ''; try { if (typeof n.text === 'string') t = n.text.trim(); } catch(e) {}
    if (vis && t && t.length <= 40) {
      let c = null;
      try { const p = n.localToGlobal(new L.Point((n.width || 0) / 2, (n.height || 0) / 2)); c = [Math.round(p.x * sx), Math.round(p.y * sy)]; } catch(e) {}
      texts.push({t: t, c: c});
    }
    let ch = null; try { ch = n._childs || null; } catch(e) {}
    if (ch) for (const x of ch) walk(x, d + 1);
  };
  walk(panel, 0);
  return {ok: true, open: true, texts: texts.slice(0, 80)};
} catch(e) { return {ok: false, err: String(e)}; } }"""

READONLY_PROBES = {
    "laya_ready": _JS_LAYA_READY,
    "daytask_state": _JS_DAYTASK_STATE,
    "signview_state": _JS_SIGNVIEW_STATE,
    "kfboss_state": _JS_KFBOSS_STATE,
    "pray_state": _JS_PRAY_STATE,
    "soultrial_state": _JS_SOULTRIAL_STATE,
    "divpvp_state": _JS_DIVPVP_STATE,
    "panel_texts": _JS_PANEL_TEXTS,
}
try:  # 复用已实测的 CommonHint 只读探测
    from .tasks import JS_HINT_POPUP as _JS_HINT_POPUP
    READONLY_PROBES["hint_popup"] = _JS_HINT_POPUP
except Exception:  # pragma: no cover
    pass


# ---------------------------------------------------------------------------
# 动作注册表（方法名均来自当前页面只读探测到的原型/调用方式）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ActionSpec:
    name: str
    receiver: str
    method: str
    mutates: bool = True
    consumes: bool = False
    paid: bool = False
    description: str = ""


_PRAY_PROTO = "(function(){var P=window.com&&com.game.pray&&com.game.pray.control&&com.game.pray.control.PrayProtocol;return P?(P.ins||P._ins||null):null;})()"
_DIV_PROTO = "com.game.divinityPvp.DivinityPvpControl.ins._protocol"
_DIV_ATTACK_PROTO = "(function(){var P=com.game.divinityPvp.DivinityPvpControl.ins._protocol;return (P&&P.newProtocol)||P;})()"
_KF_PROTO = "com.game.kfboss.KFBossControl.ins.protocol"
_ST_PROTO = "com.game.throneTrain.ThroneTrainControl.ins._protocal"

ACTION_SPECS = {
    "kfboss.get_boss_infos": ActionSpec(
        "kfboss.get_boss_infos", _KF_PROTO, "getBossInfos", mutates=False,
        description="请求神界 Boss 列表（只查询，不消耗）"),
    "kfboss.collect": ActionSpec(
        "kfboss.collect", _KF_PROTO, "colMonster", mutates=True,
        description="采集神界 Boss 副本掉落（参数 id,type）"),
    "kfboss.enter_to_boss": ActionSpec(
        "kfboss.enter_to_boss", "com.game.kfboss.KFBossControl.ins", "enterToBoss",
        mutates=True, consumes=True, description="进入神界 Boss 战斗（可能消耗次数）"),
    "kfboss.close_panel": ActionSpec(
        "kfboss.close_panel", "com.game.kfboss.KFBossControl.ins", "closePanel",
        mutates=True, description="关闭神界 Boss 面板"),
    "kfboss.diamond_relive": ActionSpec(
        "kfboss.diamond_relive", _KF_PROTO, "neutralBossMapDiamondRelive",
        mutates=True, consumes=True, paid=True, description="钻石复活（默认拒绝）"),
    "pray.req_pre_pray": ActionSpec(
        "pray.req_pre_pray", _PRAY_PROTO, "reqPrePray", mutates=False,
        description="祈愿预览查询"),
    "pray.req_pray": ActionSpec(
        "pray.req_pray", _PRAY_PROTO, "reqPray", mutates=True, consumes=True,
        description="执行祈愿（消耗免费次数/祈愿令，默认关闭）"),
    "pray.close_end_panel": ActionSpec(
        "pray.close_end_panel",
        "(function(){var c=com.game.pray.control.PrayControl.ins;return c&&c._endPanel||null;})()",
        "close", mutates=True, description="关闭祈愿结算面板"),
    "soultrial.req_throne_trial": ActionSpec(
        "soultrial.req_throne_trial", _ST_PROTO, "reqThroneTrial",
        mutates=True, consumes=True, description="请求开启神魂试炼面板/次数"),
    "soultrial.exit_map": ActionSpec(
        "soultrial.exit_map", _ST_PROTO, "reqexitMap", mutates=True,
        description="退出神魂试炼副本"),
    "map.req_switch_map": ActionSpec(
        "map.req_switch_map", "com.game.switchMap.control.SwitchMapControl.ins", "reqSwitchMap",
        mutates=True, description="切图（参数 mapId, force, ...）；神魂试炼/神界 Boss 使用"),
    "divpvp.open_game_panel": ActionSpec(
        "divpvp.open_game_panel", "com.game.divinityPvp.DivinityPvpControl.ins", "openGamePanel",
        mutates=True, description="打开神界 PVP 战场面板"),
    "divpvp.req_extra_info": ActionSpec(
        "divpvp.req_extra_info", _DIV_PROTO, "reqExtraInfo", mutates=False,
        description="刷新神界 PVP 额外信息（只查询）"),
    "divpvp.req_move": ActionSpec(
        "divpvp.req_move", _DIV_PROTO, "reqMove", mutates=True, consumes=True,
        description="神界 PVP 行军（可能消耗行动次数）"),
    "divpvp.req_attack_city": ActionSpec(
        "divpvp.req_attack_city", _DIV_ATTACK_PROTO, "reqAttackCity",
        mutates=True, consumes=True, description="神界 PVP 进攻城池（参数 cityId,type）"),
    "divpvp.req_join_bugle": ActionSpec(
        "divpvp.req_join_bugle", _DIV_PROTO, "reqJoinBugle",
        mutates=True, consumes=True, description="加入集结（旧赛季接口）"),
    "divpvp.req_help": ActionSpec(
        "divpvp.req_help", _DIV_PROTO, "reqHelp", mutates=True, consumes=True,
        description="神界 PVP 帮助/支援"),
    "divpvp.req_buy_relive_times": ActionSpec(
        "divpvp.req_buy_relive_times", _DIV_PROTO, "reqBuyReliveTimes",
        mutates=True, consumes=True, paid=True, description="购买复活次数（默认拒绝）"),
    "divpvp.req_relive": ActionSpec(
        "divpvp.req_relive", _DIV_ATTACK_PROTO, "reqRelive",
        mutates=True, consumes=True, paid=True, description="神界 PVP 复活（默认拒绝）"),
}


class JSAdapter:
    """受控 JS 适配层：只读探测默认开放，动作需显式白名单 + 消费/付费开关。"""

    def __init__(self, allowed_actions=()):
        allowed = tuple(allowed_actions)
        for name in allowed:
            if name not in ACTION_SPECS:
                raise UnknownAction(f"未知动作: {name!r}")
        self.allowed_actions = frozenset(allowed)
        self.allow_consumable = False
        self.allow_paid = False

    def enable_consumable(self):
        self.allow_consumable = True
        return self

    def enable_paid(self):
        self.allow_paid = True
        return self

    @staticmethod
    def probe_js(name):
        if name not in READONLY_PROBES:
            raise UnknownProbe(f"未注册的只读探测: {name!r}")
        return READONLY_PROBES[name]

    async def probe(self, page, name, *args):
        js = self.probe_js(name)
        if name == "panel_texts":
            if len(args) != 1 or not isinstance(args[0], str):
                raise UnknownProbe("探测 'panel_texts' 需要且仅接受一个面板名参数")
            if not re.fullmatch(r"[A-Za-z0-9_]+", args[0]):
                raise UnknownProbe("面板名格式非法")
            return await page.evaluate(js, args[0])
        if args:
            raise UnknownProbe(f"探测 {name!r} 不接受参数")
        return await page.evaluate(js)

    def check_action(self, name):
        spec = ACTION_SPECS.get(name)
        if spec is None:
            raise UnknownAction(f"未知动作: {name!r}")
        if name not in self.allowed_actions:
            raise ActionDenied(f"动作不在显式白名单: {name}")
        # 方法名命中付费/消费模式的，必须已登记为 paid=True，防止漏标绕过
        if PAID_PATTERN.search(spec.method) and not spec.paid:
            raise ActionDenied(f"危险动作未分类为 paid: {name}")
        if spec.paid and not self.allow_paid:
            raise ActionDenied(f"付费/钻石/复活类动作默认拒绝: {name}")
        if spec.consumes and not self.allow_consumable:
            raise ActionDenied(f"消费类动作默认关闭: {name}")
        return spec

    async def call(self, page, name, args=()):
        spec = self.check_action(name)
        payload = json.dumps(list(args), ensure_ascii=False)
        js = (
            "(args) => { try { const recv = %s; const fn = recv && recv[%s];"
            " if (typeof fn !== 'function') return {ok:false, reason:'method unavailable'};"
            " const r = fn.apply(recv, args); return {ok:true, result:(r===undefined?null:r)};"
            " } catch(e) { return {ok:false, reason:String(e).slice(0,200)}; } }"
            % (spec.receiver, json.dumps(spec.method))
        )
        return await page.evaluate(js, json.loads(payload))


async def probe_panel(page, panel_name):
    """只读探测指定 uiFileName 面板的可见文本（如 X5_MoneyTree / X5_Recover）。"""
    return await page.evaluate(_JS_PANEL_TEXTS, panel_name)


def self_test():
    """离线自检（不使用浏览器，不执行游戏动作）。返回 (ok, details)。"""
    details = []
    ok = True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append(msg)
        else:
            ok = False
            details.append("FAIL: " + msg)

    # 1) 只读探测注册表
    need = {"laya_ready", "daytask_state", "signview_state", "kfboss_state",
            "pray_state", "soultrial_state", "divpvp_state", "hint_popup"}
    check(need.issubset(set(READONLY_PROBES)), f"只读探测表包含核心项（{len(READONLY_PROBES)} 项）")
    bad_js = []
    for n, js in READONLY_PROBES.items():
        # 只读探测内不得出现会发协议/改变状态的调用
        if re.search(r"\.\s*(req[A-Z]\w*|send\w*|buy\w*|pay\w*)\s*\(", js):
            bad_js.append(n)
    check(not bad_js, f"只读探测 JS 无 req/send/付费调用（违规 {bad_js}）")

    # 2) 未注册探测拒绝
    try:
        JSAdapter.probe_js("no_such_probe")
        check(False, "未注册探测被拒绝")
    except UnknownProbe:
        check(True, "未注册探测被拒绝")

    # 3) 动作规格完整且危险动作标记 paid
    missing = [n for n, s in ACTION_SPECS.items() if not s.receiver or not s.method]
    unmarked = [n for n, s in ACTION_SPECS.items()
                if PAID_PATTERN.search(s.method) and not s.paid]
    check(not missing, f"动作注册表完整（{len(ACTION_SPECS)} 项）")
    check(not unmarked, f"危险方法名均已标记 paid（漏标 {unmarked}）")

    # 4) 默认状态：动作全部拒绝
    a0 = JSAdapter()
    try:
        a0.check_action("divpvp.req_extra_info")
        check(False, "默认空白名单拒绝动作")
    except ActionDenied:
        check(True, "默认空白名单拒绝动作")

    # 5) 显式白名单 + 只读类动作可放行
    a1 = JSAdapter(["divpvp.req_extra_info", "pray.req_pray",
                    "divpvp.req_buy_relive_times"])
    try:
        a1.check_action("divpvp.req_extra_info")
        check(True, "白名单内只读类动作可放行")
    except ActionDenied as e:
        check(False, f"白名单内只读类动作应放行: {e}")

    # 6) 消费类默认关闭；开启后才放行
    try:
        a1.check_action("pray.req_pray")
        check(False, "消费类默认关闭")
    except ActionDenied:
        check(True, "消费类默认关闭")
    a1.enable_consumable()
    try:
        a1.check_action("pray.req_pray")
        check(True, "开启 consumable 后白名单消费类放行")
    except ActionDenied as e:
        check(False, f"开启 consumable 后应放行: {e}")

    # 7) 付费/复活类即使开启 consumable 仍拒绝，需额外 allow_paid
    try:
        a1.check_action("divpvp.req_buy_relive_times")
        check(False, "付费/复活类需 allow_paid")
    except ActionDenied:
        check(True, "付费/复活类需 allow_paid")
    a1.enable_paid()
    try:
        a1.check_action("divpvp.req_buy_relive_times")
        check(True, "显式 allow_paid + 白名单后付费类放行")
    except ActionDenied as e:
        check(False, f"显式 allow_paid 后应放行: {e}")

    # 8) 不在白名单的动作即使有消费/付费开关也拒绝
    a2 = JSAdapter(["pray.req_pray"]).enable_consumable().enable_paid()
    try:
        a2.check_action("divpvp.req_relive")
        check(False, "未列入白名单的付费动作仍拒绝")
    except ActionDenied:
        check(True, "未列入白名单的付费动作仍拒绝")

    # 9) 未知动作拒绝
    try:
        a2.check_action("nope.action")
        check(False, "未知动作拒绝")
    except UnknownAction:
        check(True, "未知动作拒绝")

    # 10) 受控调用路径（假 page，仅验证调用约定与白名单门禁）
    class _FakePage:
        def __init__(self):
            self.calls = []

        async def evaluate(self, js, *a):
            self.calls.append((js, a))
            return {"ok": True}

    fake = _FakePage()
    a3 = JSAdapter(["divpvp.req_extra_info"])
    try:
        asyncio.run(a3.call(fake, "divpvp.req_extra_info"))
        check(bool(fake.calls) and "reqExtraInfo" in fake.calls[0][0],
              "允许动作经固定 receiver/method 调用")
    except Exception as e:  # pragma: no cover
        check(False, f"允许动作调用异常: {e}")
    try:
        asyncio.run(a3.call(fake, "divpvp.req_move", [1]))
        check(False, "未授权动作不执行")
    except ActionDenied:
        check(True, "未授权动作不执行")

    return ok, details
