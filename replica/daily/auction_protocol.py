"""中枢拍卖协议引擎（等价复刻《小璃日常》页面内 AuctionProtocol 调用链）。

依据：xiaoli-auction-findings/REPORT.md 与 data/*.json
- 打开面板：页面内调 AuctionControl.openAuctionPanel()（加载面板）并显式发
  `cm_showCrossAuctionGoods()` + `cm_openCrossAuctionPanel(true)`；
- 读商品：`AuctionControl.ins.m_model/model/_model` 的 `m_auctionGoods` /
  `m_nextAuctionGoods`，价格/类型读 `AuctionCfgObj.ins.getAuctionCfgById(resourceId)`
  的 `startPrice/finalPrice/increase/type`，名称/品质读
  `BagCfgObj.ins.getItemById(cfg.item)`；
- 威望：`auctionType == 2`（AUCTION_FIGHT）时读
  `BagModel.ins.getItemNumByModelId(SCORE_ITEM_ID)`；
- 发送：`cm_bidCrossAuction(goodsId, bidPrice, type)` 与
  `cm_buyOutCrossAuction(goodsId, type)`（不传价格）；
- 时间：本地每周二/四/六 20:30:59 启动（页面时钟按 REAL_T0 差分校正），窗口至 21:05:00；
- 节拍：页面内 setTimeout 4~16ms 随机间隔，每轮对勾选且 `bindEndType === 0`
  的商品同步发一口价；
- 多窗口：每个账号窗口各自启动独立页面内循环，按本窗口 serverId 与真实目录解析勾选。

实机只读校准（2026-12-20，pid=7 / 唐门18709服，Chromium/CDP 实际进入游戏，未出价/未消费）：
- `com.game.auction.AuctionControl.ins` 存在，方法在 prototype（openAuctionPanel/openPanel/
  openAuctionRecoderPanel/setRedTips/setBubbleTxt/isAuctionOpen...），实例字段 `m_model` /
  `m_protocol` / `m_auctionPanel` / `m_recoderPanel` / `m_auctionConfirmAlert`；
- `AuctionModel.ins` 实际不存在（为 null），模型实例 = `AuctionControl.ins.m_model`；
  自有字段 `m_auctionGoods` / `m_nextAuctionGoods` 初始为 null（getter `auctionGoods` /
  `nextAuctionGoods` 懒初始化为 []），`m_newGoodsOnSale` / `m_banTimestemp` / `rankLimitInfo`
  等存在；`m_auctionGoods` 真值由 `updateAuctionGoods(SM_ShowCrossAuctionGoods)` 写入；
- `AuctionProtocol.ins` 实际不存在，协议实例 = `AuctionControl.ins.m_protocol`
  （instanceof AuctionProtocol 为 true），cm_* 方法在 prototype；
- `AuctionCfgObj.ins` 存在（`getAuctionCfgById`；`m_auctionMap` 268 项，字段
  id/type/item/time/startPrice/finalPrice/increase/reward/floor；`QCCROSSAUCTIONRESOURCE` 运行时为 null）；
- `BagModel.ins` / `BagCfgObj.ins` 位于 `com.game.bag.model.*`，
  `getItemNumByModelId` / `getItemById` 可用；
- `SCORE_ITEM_ID` 实际路径 = `com.game.divinityBoss.model.DivinityPveModel.ins.SCORE_ITEM_ID`
  （实机值 1061051「威望·纹章」，BagModel 余额 0）；`Fd` 只是编译后模块内别名、不是 window 全局，
  旧逆向的 912200 已过时；
- 打开拍卖面板实机结果：`openAuctionPanel()` 打开 `X5_AuctionPanel`（auctionType=2），
  发出 `cm_showCrossAuctionGoods` / `cm_openCrossAuctionPanel(true)`，当前服务器回 0 件在售
  （面板「商品上架中」，m_auctionGoods/m_nextAuctionGoods 均为空数组，rankLimitInfo
  presentCanUse=1/crossAuctionCanUse=0，banAuction=false）；真实商品回包字段样例与出价/一口价
  发送结果仍只能等周二/四/六 20:30 拍卖场次验证。

安全边界：
- 默认关闭；启用需 `risk_ack=True` 且 `daily_budget > 0`（威望预算上限）；
- 每次发送前读取当前威望；无法确认拍卖场为威望场(2)/SCORE_ITEM_ID/BagModel/
  一口价时立即停止；余额不足或估算已发送金额将超过预算立即停止；
- 协议路径尚未实机验证（只读对象/面板/空回包已实机核对；出价/一口价发送/回包/扣费未验证），
  界面与结果 JSON 均明确标注，不声称已成交，不生成假商品/假记录。
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from . import auction_permit

PROTOCOL_UNVERIFIED_TEXT = "协议路径尚未实机验证"
PROTOCOL_UNVERIFIED_NOTE = (
    "协议路径尚未实机验证：只读对象/面板打开/空商品回包已实机核对（AuctionControl.ins.m_model/"
    "m_protocol、m_auctionGoods/m_nextAuctionGoods、AuctionCfgObj.ins、BagModel/BagCfgObj、"
    "DivinityPveModel.ins.SCORE_ITEM_ID=1061051），但出价/一口价的真实发送、回包与扣费"
    "仍需在拍卖场次验证，不声称已成交。"
)
PRESTIGE_AUCTION_TYPE = 2
WINDOW_MS = 34 * 60 * 1000 + 1000  # 20:30:59 ~ 21:05:00


# ────────────────────────── 页面内 JS（Playwright evaluate） ──────────────────────────

JS_AUCTION_OPEN = r"""(arg) => { try {
  const A = (typeof com !== 'undefined' && com.game && com.game.auction) || null;
  if (!A) return {ok:false, reason:'找不到 com.game.auction'};
  const C = A.AuctionControl && A.AuctionControl.ins;
  if (!C) return {ok:false, reason:'找不到 AuctionControl.ins'};
  const resolveP = () => {
    const cands = [];
    try { cands.push(C.m_protocol, C.protocol, C._protocol); } catch(e) {}
    try {
      const AP = A.AuctionProtocol;
      if (AP) {
        cands.push(AP.ins, AP._ins);
        try { if (typeof AP._$GET_ins === 'function') cands.push(AP._$GET_ins()); } catch(e) {}
      }
    } catch(e) {}
    for (const p of cands) {
      if (p && (typeof p.cm_showCrossAuctionGoods === 'function' || typeof p.cm_buyOutCrossAuction === 'function')) return p;
    }
    return null;
  };
  const P = resolveP();
  if (!P) return {ok:false, reason:'找不到拍卖 protocol（AuctionProtocol/Control.protocol）'};
  let panelCalled = false, openedBefore = false, panelErr = '';
  try { const pn = C.m_auctionPanel || C.auctionPanel; openedBefore = !!(pn && pn.isOpen); } catch(e) {}
  // 加载面板对象（原版面板 onOpen 会发 show+openPanel；这里随后再显式补发协议请求，确保等价链路）
  if (!openedBefore && typeof C.openAuctionPanel === 'function') {
    try { C.openAuctionPanel(); panelCalled = true; } catch(e) { panelErr = String(e).slice(0, 80); }
  }
  let showSent = false, openSent = false, err = '';
  try {
    if (typeof P.cm_showCrossAuctionGoods === 'function') { P.cm_showCrossAuctionGoods(); showSent = true; }
    else err += '协议无 cm_showCrossAuctionGoods;';
  } catch(e) { err += 'show:' + String(e).slice(0, 80) + ';'; }
  try {
    if (typeof P.cm_openCrossAuctionPanel === 'function') { P.cm_openCrossAuctionPanel(true); openSent = true; }
    else err += '协议无 cm_openCrossAuctionPanel;';
  } catch(e) { err += 'openPanel:' + String(e).slice(0, 80) + ';'; }
  let panelOpen = false;
  try { const pn2 = C.m_auctionPanel || C.auctionPanel; panelOpen = !!(pn2 && pn2.isOpen); } catch(e) {}
  return {ok: !!(showSent && openSent), showSent: showSent, openSent: openSent,
          panelCalled: panelCalled, openedBefore: openedBefore, panelOpen: panelOpen,
          panelErr: panelErr, err: err};
} catch(e) { return {ok:false, reason:String(e).slice(0, 160)}; } }"""


JS_AUCTION_CATALOG = r"""(arg) => { try {
  const LI = v => {
    if (v === null || v === undefined) return 0;
    if (typeof v === 'number') return v;
    if (typeof v === 'object' && v.low !== undefined) return v.high * 4294967296 + (v.low >>> 0);
    if (typeof v === 'object' && typeof v.toNumber === 'function') { try { return v.toNumber(); } catch(e) {} }
    return Number(v) || 0;
  };
  const A = (typeof com !== 'undefined' && com.game && com.game.auction) || null;
  if (!A) return {ok:false, reason:'找不到 com.game.auction', goods:[], nextGoods:[], catalog:[]};
  const C = A.AuctionControl && A.AuctionControl.ins;
  if (!C) return {ok:false, reason:'找不到 AuctionControl.ins', goods:[], nextGoods:[], catalog:[]};
  const M = C.m_model || C.model || C._model ||
            (A.AuctionModel && (A.AuctionModel.ins || A.AuctionModel._ins)) || null;
  if (!M) return {ok:false, reason:'找不到拍卖 model（m_model/model/_model/AuctionModel.ins）', goods:[], nextGoods:[], catalog:[]};
  let P = C.m_protocol || C.protocol || C._protocol || null;
  if (!P && A.AuctionProtocol) P = A.AuctionProtocol.ins || A.AuctionProtocol._ins || null;
  const Acfg = (A.AuctionCfgObj && (A.AuctionCfgObj.ins || A.AuctionCfgObj._ins)) || A.AuctionCfgObj || null;
  const Bag = com.game.bag && com.game.bag.model && com.game.bag.model.BagCfgObj;
  const B = Bag ? (Bag.ins || Bag._ins || Bag) : null;
  const getCfg = rid => {
    try { if (Acfg && typeof Acfg.getAuctionCfgById === 'function') return Acfg.getAuctionCfgById(rid) || {}; } catch(e) {}
    return {};
  };
  const getItem = id => {
    try { if (B && typeof B.getItemById === 'function') return B.getItemById(id) || {}; } catch(e) {}
    return {};
  };
  let refreshSent = false;
  if (arg && arg.refresh && P && typeof P.cm_showCrossAuctionGoods === 'function') {
    try { P.cm_showCrossAuctionGoods(); refreshSent = true; } catch(e) {}
  }
  const pack = (x, isNext) => {
    if (!x) return null;
    const rid = Number(x.resourceId) || 0;
    if (!rid) return null;
    const cfg = getCfg(rid);
    const it = getItem(cfg.item);
    const name = String(it.chinaname || it.itemName || it.name || '');
    return {
      goodsId: String(x.goodsId), resourceId: rid, name: name,
      quality: (it.quality !== undefined ? it.quality : null),
      itemId: Number(cfg.item || 0),
      startPrice: Number(cfg.startPrice || 0), finalPrice: Number(cfg.finalPrice || 0),
      increase: Number(cfg.increase || 0), type: cfg.type, monitor: !!cfg.monitor,
      state: Number(x.state || 0), bindEndType: Number(x.bindEndType || 0),
      onShelfTime: LI(x.onShelfTime), offShelfTime: LI(x.offShelfTime),
      nextOnShelfTime: LI(x.nextOnShelfTime), nowPrice: LI(x.nowPrice), initPrice: LI(x.initPrice),
      queue: (x.queue !== undefined && x.queue !== null) ? Number(x.queue) : null,
      playerLimit: (x.playerLimit !== undefined && x.playerLimit !== null) ? Number(x.playerLimit) : null,
      next: !!isNext
    };
  };
  const gRaw = M.m_auctionGoods || M.auctionGoods || [];
  const nxRaw = M.m_nextAuctionGoods || M.nextAuctionGoods || [];
  const goods = [], nextGoods = [], by = {};
  const put = (x, isNext) => {
    const e = pack(x, isNext);
    if (!e) return null;
    if (isNext) nextGoods.push(e); else goods.push(e);
    let c = by[e.resourceId];
    if (!c) {
      c = by[e.resourceId] = {
        rid: e.resourceId, itemId: e.itemId, name: e.name, quality: e.quality,
        one: e.finalPrice, start: e.startPrice, increase: e.increase, type: e.type,
        count: 0, ready: 0, soon: 0, done: 0, next: 0, nextAt: 0, onShelfAt: 0
      };
    }
    c.count += 1;
    if (isNext) {
      c.next += 1;
      if (e.nextOnShelfTime && (!c.nextAt || e.nextOnShelfTime < c.nextAt)) c.nextAt = e.nextOnShelfTime;
    } else {
      if (e.onShelfTime && (!c.onShelfAt || e.onShelfTime < c.onShelfAt)) c.onShelfAt = e.onShelfTime;
      if (e.bindEndType === 0) c.ready += 1;
      if (e.state === 0 || e.state === 4) c.soon += 1;
      if (e.state === 3) c.done += 1;
    }
    return e;
  };
  for (const x of gRaw) put(x, false);
  for (const x of nxRaw) put(x, true);
  const catalog = Object.keys(by).map(k => by[k]);
  catalog.sort((a, b) => (a.itemId !== b.itemId ? a.itemId - b.itemId : (a.one || 0) - (b.one || 0)));
  let sid = 0, sname = '';
  try {
    const U = com.game.model.UserObj.ins;
    sid = LI(U._serverId !== undefined ? U._serverId : U.serverId);
    sname = String(U._serverName || U.serverName || '');
  } catch(e) {}
  let auctionType = null, panelOpen = false;
  try {
    const pn = C.m_auctionPanel || C.auctionPanel;
    if (pn) {
      panelOpen = !!pn.isOpen;
      if (pn.auctionType !== undefined && pn.auctionType !== null) auctionType = Number(pn.auctionType);
    }
  } catch(e) {}
  if (auctionType === null) {
    try { if (M.auctionType !== undefined && M.auctionType !== null) auctionType = Number(M.auctionType); } catch(e) {}
  }
  let banAuction = false, banTimestemp = 0, hasAuction = false, rankLimitInfo = null;
  try { banAuction = !!M.banAuction; banTimestemp = LI(M.banTimestemp); hasAuction = !!M.hasAuction; } catch(e) {}
  try {
    if (M.rankLimitInfo) {
      rankLimitInfo = {presentCanUse: M.rankLimitInfo.presentCanUse,
                       crossAuctionCanUse: M.rankLimitInfo.crossAuctionCanUse};
    }
  } catch(e) {}
  const protocolMethods = [];
  try {
    const collect = o => {
      if (!o) return;
      for (const k of Object.getOwnPropertyNames(o)) {
        if (/^cm_/.test(k) && protocolMethods.indexOf(k) < 0) protocolMethods.push(k);
      }
    };
    collect(P);
    if (P) collect(Object.getPrototypeOf(P));
  } catch(e) {}
  return {
    ok: true, goods: goods.slice(0, 300), nextGoods: nextGoods.slice(0, 300),
    catalog: catalog, total: gRaw.length, nextTotal: nxRaw.length,
    banAuction: banAuction, banTimestemp: banTimestemp, hasAuction: hasAuction,
    serverId: sid, serverName: sname, auctionType: auctionType, panelOpen: panelOpen,
    rankLimitInfo: rankLimitInfo, protocolMethods: protocolMethods,
    modelFields: {auctionGoods: (M.m_auctionGoods && M.m_auctionGoods.length) || (M.auctionGoods && M.auctionGoods.length) || 0,
                  nextAuctionGoods: (M.m_nextAuctionGoods && M.m_nextAuctionGoods.length) || (M.nextAuctionGoods && M.nextAuctionGoods.length) || 0},
    refreshSent: refreshSent, now: Date.now(), err: null
  };
} catch(e) {
  return {ok:false, reason:String(e).slice(0, 180), goods:[], nextGoods:[], catalog:[], err:String(e)};
} }"""


# 声望/威望余额：仅认可 auctionType==2（AUCTION_FIGHT）场次的 SCORE_ITEM_ID 道具数量
_JS_PRESTIGE_CORE = r"""
  const LI = v => {
    if (v === null || v === undefined) return 0;
    if (typeof v === 'number') return v;
    if (typeof v === 'object' && v.low !== undefined) return v.high * 4294967296 + (v.low >>> 0);
    if (typeof v === 'object' && typeof v.toNumber === 'function') { try { return v.toNumber(); } catch(e) {} }
    return Number(v) || 0;
  };
  const A = (typeof com !== 'undefined' && com.game && com.game.auction) || null;
  const C = A && A.AuctionControl && A.AuctionControl.ins;
  if (!A || !C) return {ok:false, found:false, auctionType:null, scoreItemId:null, value:null,
                        path:'', scorePath:'', note:'找不到 com.game.auction.AuctionControl.ins'};
  let auctionType = null;
  try {
    const pn = C.m_auctionPanel || C.auctionPanel;
    if (pn && pn.auctionType !== undefined && pn.auctionType !== null) auctionType = Number(pn.auctionType);
  } catch(e) {}
  if (auctionType === null) {
    try {
      const M0 = C.m_model || C.model || C._model;
      if (M0 && M0.auctionType !== undefined && M0.auctionType !== null) auctionType = Number(M0.auctionType);
    } catch(e) {}
  }
  let score = null, scorePath = '';
  const _args = (typeof __ARGS__ !== 'undefined') ? __ARGS__ : null;
  if (_args && _args.scoreItemId) { score = LI(_args.scoreItemId); scorePath = 'arg.scoreItemId'; }
  if (!score) {
    // 实机校准路径（2026-12-20）：SCORE_ITEM_ID=1061051「威望·纹章」在 DivinityPveModel.ins
    try {
      const DP = com.game.divinityBoss && com.game.divinityBoss.model && com.game.divinityBoss.model.DivinityPveModel;
      const dm = DP && (DP.ins || DP._ins);
      if (dm && dm.SCORE_ITEM_ID !== undefined) {
        const n = LI(dm.SCORE_ITEM_ID);
        if (n > 0) {
          score = n;
          scorePath = 'com.game.divinityBoss.model.DivinityPveModel.ins.SCORE_ITEM_ID';
        }
      }
    } catch(e) {}
  }
  if (!score) {
    // 兼容旧逆向：Fd 是编译后模块内别名，实机 window 上不存在；仅作兜底
    try {
      if (typeof Fd !== 'undefined' && Fd && Fd.ins && Fd.ins.SCORE_ITEM_ID !== undefined) {
        const n = LI(Fd.ins.SCORE_ITEM_ID);
        if (n > 0) { score = n; scorePath = 'Fd.ins.SCORE_ITEM_ID'; }
      }
    } catch(e) {}
  }
  if (!score) {
    const tried = new Set();
    const seenKeys = new Set();
    const budget = {n: 0};
    const scan = (obj, base, depth, maxDepth) => {
      if (!obj || typeof obj !== 'object' || depth > maxDepth || budget.n >= 5000) return;
      if (tried.has(obj)) return;
      tried.add(obj); budget.n++;
      let keys = [];
      try { keys = Object.getOwnPropertyNames(obj); } catch(e) { return; }
      for (const k of keys) {
        if (k === 'SCORE_ITEM_ID') {
          let v; try { v = obj[k]; } catch(e) { v = null; }
          const n = LI(v);
          if (n > 0) { score = n; scorePath = base + '.' + k; return; }
        }
      }
      if (depth >= maxDepth) return;
      for (const k of keys) {
        if (k === 'prototype' || k === 'constructor' || k === '__proto__') continue;
        let v; try { v = obj[k]; } catch(e) { continue; }
        if (v && typeof v === 'object' && !Array.isArray(v)) {
          scan(v, base + '.' + k, depth + 1, maxDepth);
          if (score) return;
        }
      }
    };
    try {
      if (A) scan(A, 'com.game.auction', 0, 3);
      if (!score && com.game.bag) scan(com.game.bag, 'com.game.bag', 0, 3);
      if (!score && com.game.consts) scan(com.game.consts, 'com.game.consts', 0, 3);
      if (!score && com.game.model) scan(com.game.model, 'com.game.model', 0, 3);
      if (!score && com.game.divinityBoss) scan(com.game.divinityBoss, 'com.game.divinityBoss', 0, 4);
      if (!score && com.game) scan(com.game, 'com.game', 0, 2);
    } catch(e) {}
  }
  if (auctionType === null) {
    return {ok:false, found:false, auctionType:null, scoreItemId:score, value:null, path:'',
            scorePath:scorePath, note:'无法读取拍卖场 auctionType，按安全边界不发送'};
  }
  if (auctionType !== __WANT_TYPE__) {
    return {ok:false, found:false, auctionType:auctionType, scoreItemId:score, value:null, path:'',
            scorePath:scorePath, note:'auctionType=' + auctionType + ' 非威望场(2)，按安全边界不发送'};
  }
  if (!score) {
    return {ok:false, found:false, auctionType:auctionType, scoreItemId:null, value:null, path:'',
            scorePath:'', note:'无法解析 SCORE_ITEM_ID，按安全边界不发送'};
  }
  let BM = null;
  try { BM = com.game.bag && com.game.bag.model && com.game.bag.model.BagModel && com.game.bag.model.BagModel.ins; } catch(e) {}
  if (!BM || typeof BM.getItemNumByModelId !== 'function') {
    return {ok:false, found:false, auctionType:auctionType, scoreItemId:score, value:null, path:'',
            scorePath:scorePath, note:'找不到 BagModel.ins.getItemNumByModelId，按安全边界不发送'};
  }
  let value;
  try { value = LI(BM.getItemNumByModelId(score)); } catch(e) {
    return {ok:false, found:false, auctionType:auctionType, scoreItemId:score, value:null, path:'',
            scorePath:scorePath, note:'读取威望异常: ' + String(e).slice(0, 100)};
  }
  return {ok:true, found:true, auctionType:auctionType, scoreItemId:score, value:value,
          path:'com.game.bag.model.BagModel.ins.getItemNumByModelId(' + score + ')',
          scorePath:scorePath, note:''};
"""

JS_AUCTION_PRESTIGE = (
    "(arg) => { try {\n"
    "  const __ARGS__ = arg;\n"
    "  const __WANT_TYPE__ = " + str(PRESTIGE_AUCTION_TYPE) + ";\n"
    + _JS_PRESTIGE_CORE +
    "} catch(e) { return {ok:false, found:false, value:null, note:'异常: ' + String(e).slice(0,120)}; } }"
)


JS_AUCTION_START_AUTO = r"""(arg) => { try {
  const A = (typeof com !== 'undefined' && com.game && com.game.auction) || null;
  if (!A) return {ok:0, reason:'找不到 com.game.auction'};
  const C = A.AuctionControl && A.AuctionControl.ins;
  if (!C) return {ok:0, reason:'找不到 AuctionControl.ins'};
  const M = C.m_model || C.model || C._model ||
            (A.AuctionModel && (A.AuctionModel.ins || A.AuctionModel._ins)) || null;
  if (!M) return {ok:0, reason:'找不到拍卖 model'};
  const P = C.m_protocol || C.protocol || C._protocol ||
            (A.AuctionProtocol && (A.AuctionProtocol.ins || A.AuctionProtocol._ins)) || null;
  if (!P || typeof P.cm_buyOutCrossAuction !== 'function') return {ok:0, reason:'找不到拍卖 protocol / cm_buyOutCrossAuction'};
  const Acfg = (A.AuctionCfgObj && (A.AuctionCfgObj.ins || A.AuctionCfgObj._ins)) || A.AuctionCfgObj || null;
  const Bag = com.game.bag && com.game.bag.model && com.game.bag.model.BagCfgObj;
  const B = Bag ? (Bag.ins || Bag._ins || Bag) : null;

  arg = arg || {};
  const SEL = Array.isArray(arg.sel) ? arg.sel.map(x => Number(x) || 0).filter(x => x > 0) : [];
  if (!SEL.length) return {ok:0, reason:'勾选商品列表为空'};
  const CAPS = arg.caps || {};
  const BUDGET = Number(arg.budget || 0);
  if (!(BUDGET > 0)) return {ok:0, reason:'未设置威望预算上限（budget<=0）'};
  const MAX_PER_ITEM = Math.max(0, Number(arg.maxPerItem || 0));
  const MAX_SENDS = Math.max(0, Number(arg.maxSends || 0));
  let FREQ_MIN = Number(arg.freqMin === undefined ? 4 : arg.freqMin);
  let FREQ_MAX = Number(arg.freqMax === undefined ? 16 : arg.freqMax);
  if (!isFinite(FREQ_MIN)) FREQ_MIN = 4;
  if (!isFinite(FREQ_MAX)) FREQ_MAX = 16;
  if (FREQ_MAX < FREQ_MIN) { const t = FREQ_MIN; FREQ_MIN = FREQ_MAX; FREQ_MAX = t; }
  if (FREQ_MIN < 0) FREQ_MIN = 0;
  function nextDelay() {
    if (FREQ_MAX <= FREQ_MIN) return FREQ_MIN;
    return FREQ_MIN + Math.floor(Math.random() * (FREQ_MAX - FREQ_MIN + 1));
  }
  function LI(v) {
    if (v === null || v === undefined) return 0;
    if (typeof v === 'number') return v;
    if (typeof v === 'object' && v.low !== undefined) return v.high * 4294967296 + (v.low >>> 0);
    if (typeof v === 'object' && typeof v.toNumber === 'function') { try { return v.toNumber(); } catch(e) {} }
    return Number(v) || 0;
  }

  // 解析 SCORE_ITEM_ID（仅 auctionType==2 威望场使用）
  // 实机校准路径（2026-12-20）：com.game.divinityBoss.model.DivinityPveModel.ins.SCORE_ITEM_ID=1061051
  let SCORE_ID = Number(arg.scoreItemId || 0) || null;
  if (!SCORE_ID) {
    try {
      const DP = com.game.divinityBoss && com.game.divinityBoss.model && com.game.divinityBoss.model.DivinityPveModel;
      const dm = DP && (DP.ins || DP._ins);
      if (dm && dm.SCORE_ITEM_ID !== undefined) {
        const n = LI(dm.SCORE_ITEM_ID); if (n > 0) SCORE_ID = n;
      }
    } catch(e) {}
  }
  if (!SCORE_ID) {
    // 兼容旧逆向：Fd 只是编译后模块内别名，实机 window 上不存在；仅作兜底
    try {
      if (typeof Fd !== 'undefined' && Fd && Fd.ins && Fd.ins.SCORE_ITEM_ID !== undefined) {
        const n = LI(Fd.ins.SCORE_ITEM_ID); if (n > 0) SCORE_ID = n;
      }
    } catch(e) {}
  }
  if (!SCORE_ID) {
    const tried = new Set(); const budget = {n: 0};
    const scan = (obj, depth, maxDepth) => {
      if (!obj || typeof obj !== 'object' || depth > maxDepth || budget.n >= 4000 || SCORE_ID) return;
      if (tried.has(obj)) return; tried.add(obj); budget.n++;
      let keys = []; try { keys = Object.getOwnPropertyNames(obj); } catch(e) { return; }
      for (const k of keys) {
        if (k === 'SCORE_ITEM_ID') { let v; try { v = obj[k]; } catch(e) { v = null; } const n = LI(v); if (n > 0) { SCORE_ID = n; return; } }
      }
      if (depth >= maxDepth) return;
      for (const k of keys) {
        if (k === 'prototype' || k === 'constructor' || k === '__proto__') continue;
        let v; try { v = obj[k]; } catch(e) { continue; }
        if (v && typeof v === 'object' && !Array.isArray(v)) { scan(v, depth + 1, maxDepth); if (SCORE_ID) return; }
      }
    };
    try {
      if (A) scan(A, 0, 3);
      if (!SCORE_ID && com.game.bag) scan(com.game.bag, 0, 3);
      if (!SCORE_ID && com.game.consts) scan(com.game.consts, 0, 3);
      if (!SCORE_ID && com.game.model) scan(com.game.model, 0, 3);
      if (!SCORE_ID && com.game.divinityBoss) scan(com.game.divinityBoss, 0, 4);
      if (!SCORE_ID && com.game) scan(com.game, 0, 2);
    } catch(e) {}
  }
  let BM = null;
  try { BM = com.game.bag && com.game.bag.model && com.game.bag.model.BagModel && com.game.bag.model.BagModel.ins; } catch(e) {}
  function readAuctionType() {
    let at = null;
    try {
      const pn = C.m_auctionPanel || C.auctionPanel;
      if (pn && pn.auctionType !== undefined && pn.auctionType !== null) at = Number(pn.auctionType);
    } catch(e) {}
    if (at === null && arg.expectedAuctionType !== undefined && arg.expectedAuctionType !== null) {
      at = Number(arg.expectedAuctionType);
    }
    return at;
  }
  function readPrestige() {
    try {
      const at = readAuctionType();
      if (at !== 2) return null;
      if (!SCORE_ID || !BM || typeof BM.getItemNumByModelId !== 'function') return null;
      const n = LI(BM.getItemNumByModelId(SCORE_ID));
      return isFinite(n) ? n : null;
    } catch(e) { return null; }
  }
  const at0 = readAuctionType();
  if (at0 !== 2) return {ok:0, reason:'auctionType=' + at0 + ' 非威望场(2)，按安全边界不发送'};
  if (!SCORE_ID) return {ok:0, reason:'无法解析 SCORE_ITEM_ID，按安全边界不发送'};
  if (!BM || typeof BM.getItemNumByModelId !== 'function') return {ok:0, reason:'找不到 BagModel.getItemNumByModelId，按安全边界不发送'};
  const bal0 = readPrestige();
  if (bal0 === null) return {ok:0, reason:'发送前读取当前威望失败，按安全边界不发送'};

  function itemName(rid) {
    try {
      const cfg = (Acfg && typeof Acfg.getAuctionCfgById === 'function') ? (Acfg.getAuctionCfgById(rid) || {}) : {};
      const it = (B && typeof B.getItemById === 'function') ? B.getItemById(cfg.item) : null;
      return it ? String(it.chinaname || it.itemName || it.name || '') : '';
    } catch(e) { return ''; }
  }
  function getCfg(rid) {
    try { if (Acfg && typeof Acfg.getAuctionCfgById === 'function') return Acfg.getAuctionCfgById(rid) || {}; } catch(e) {}
    return {};
  }

  // 时间校正：页面 Date.now() 可能与真实时间有偏移，用启动时差分还原
  const PAGE_T0 = Date.now();
  const REAL_T0 = Number(arg.realNowMs || Date.now());
  function nowReal() { return Date.now() - (PAGE_T0 - REAL_T0); }
  const FIX_HOUR = 20, FIX_MIN = 30, FIX_SEC = 59, WINDOW_MS = 34 * 60 * 1000 + 1000;
  function calcOpenAt() {
    try {
      const now = nowReal();
      const d = new Date(now);
      const todayFix = new Date(d.getFullYear(), d.getMonth(), d.getDate(), FIX_HOUR, FIX_MIN, FIX_SEC, 0).getTime();
      if (now >= todayFix && now <= todayFix + WINDOW_MS) return now;
      for (let k = 0; k < 8; k++) {
        const cand = todayFix + k * 86400000;
        const wd = new Date(cand).getDay();
        if (wd !== 2 && wd !== 4 && wd !== 6) continue;
        if (cand > now) return cand;
      }
      return 0;
    } catch(e) { return 0; }
  }
  const openAt0 = calcOpenAt();

  const st = {
    running: true, rounds: 0, sent: 0, perItem: {}, observedEnded: {},
    skippedByCap: 0, sendErrors: 0, t0: nowReal(), openAt: openAt0, windowStart: 0,
    waiting: 0, lastErr: '', stopped: '', ban: 0, pulls: 0, lastPull: 0,
    responses: 0, respUpdate: 0, respSingle: 0, respEvent: 0, respBuySuc: 0,
    lastRespKind: '', lastRespAt: 0,
    prestige: bal0, prestigeStart: bal0, spentEstimate: 0, budget: BUDGET,
    lastSend: null, sends: [], firstSeen: 0,
    auctionType: at0, scoreItemId: SCORE_ID, selCount: SEL.length,
    maxSends: MAX_SENDS, freqMin: FREQ_MIN, freqMax: FREQ_MAX,
    protocol: true, unverified: true, note: '协议路径尚未实机验证'
  };
  if (window.__rdl_auction_stop) { try { window.__rdl_auction_stop('restart'); } catch(e) {} }
  window.__rdl_auction_state = st;
  let timerId = null;
  let respOrig = null;
  function restoreObserver() {
    try {
      if (respOrig && respOrig.m) {
        if (respOrig.updateAuctionGoods) M.updateAuctionGoods = respOrig.updateAuctionGoods;
        if (respOrig.updateSingleGoods) M.updateSingleGoods = respOrig.updateSingleGoods;
      }
    } catch(e) {}
    respOrig = null;
  }
  function stop(reason) {
    if (!st.running) return;
    st.running = false; st.stopped = reason || 'manual'; st.waiting = 0;
    try { if (timerId !== null) clearTimeout(timerId); } catch(e) {}
    timerId = null;
    restoreObserver();
  }
  window.__rdl_auction_stop = function(reason) { stop(reason); };
  window.__rdl_auction_bid = function(goodsId, bidPrice, type) {
    try {
      if (!P || typeof P.cm_bidCrossAuction !== 'function') return {ok:false, reason:'protocol 无 cm_bidCrossAuction'};
      P.cm_bidCrossAuction(goodsId, bidPrice, type);
      return {ok:true, sent:true, protocol:'cm_bidCrossAuction', note:'协议路径尚未实机验证'};
    } catch(e) { return {ok:false, reason:String(e).slice(0,120)}; }
  };

  // 回包观测（只统计模型更新入口/事件，不解析成交、不声称成交）
  function installObserver() {
    try {
      respOrig = {m: true, updateAuctionGoods: M.updateAuctionGoods, updateSingleGoods: M.updateSingleGoods};
      if (typeof M.updateAuctionGoods === 'function') {
        const o1 = M.updateAuctionGoods;
        M.updateAuctionGoods = function() {
          try { st.responses++; st.respUpdate++; st.lastRespKind = 'updateAuctionGoods'; st.lastRespAt = nowReal(); } catch(e) {}
          return o1.apply(this, arguments);
        };
      }
      if (typeof M.updateSingleGoods === 'function') {
        const o2 = M.updateSingleGoods;
        M.updateSingleGoods = function() {
          try { st.responses++; st.respSingle++; st.lastRespKind = 'updateSingleGoods'; st.lastRespAt = nowReal(); } catch(e) {}
          return o2.apply(this, arguments);
        };
      }
      if (typeof M.on === 'function') {
        try { M.on('UPDATE_AUCTION_GOODS', function() { st.responses++; st.respEvent++; st.lastRespKind = 'UPDATE_AUCTION_GOODS'; st.lastRespAt = nowReal(); }); } catch(e) {}
        try { M.on('GOODS_BUY_SUC', function() { st.responses++; st.respBuySuc++; st.lastRespKind = 'GOODS_BUY_SUC'; st.lastRespAt = nowReal(); }); } catch(e) {}
      }
    } catch(e) {}
  }
  installObserver();

  function pullGoods() {
    try {
      if (P && typeof P.cm_showCrossAuctionGoods === 'function') {
        P.cm_showCrossAuctionGoods();
        st.pulls++; st.lastPull = nowReal();
      }
    } catch(e) { st.lastErr = 'pull:' + String(e).slice(0, 80); }
  }
  function pullGap(nowTs) {
    const oa = st.openAt || 0;
    if (!oa) return 1000;
    const left = oa - nowTs;
    if (left > 600000) return 5000;
    if (left > 60000) return 1000;
    if (left > 10000) return 500;
    if (left > 3000) return 200;
    if (left > 0) return 60;
    return 40;
  }
  function schedule(ms) { timerId = setTimeout(tick, Math.max(0, Number(ms) || 0)); }

  function tick() {
    timerId = null;
    if (!st.running) return;
    st.rounds++;
    try {
      const banTs = LI(M.banTimestemp);
      if (banTs > 0) { st.ban = banTs; stop('ban'); return; }
      if (M.banAuction) { stop('banAuction'); return; }
      const nowTs = nowReal();
      if (st.windowStart && nowTs > st.windowStart + WINDOW_MS) { stop('window_closed'); return; }
      if (nowTs - (st.lastPull || 0) >= pullGap(nowTs)) pullGoods();
      const openAt2 = calcOpenAt();
      st.openAt = openAt2;
      if (openAt2 && nowTs < openAt2) {
        st.waiting = openAt2 - nowTs;
        schedule(Math.min(500, Math.max(1, openAt2 - nowTs)));
        return;
      }
      st.waiting = 0;
      if (!st.windowStart) st.windowStart = nowTs;

      // 发送前读取当前威望（auctionType==2 的 SCORE_ITEM_ID），不可读即停
      let bal = readPrestige();
      if (bal === null || !isFinite(bal)) { st.lastErr = '发送前读取当前威望失败'; stop('prestige_unknown'); return; }
      st.prestige = bal;
      if (st.prestigeStart !== null && BUDGET > 0 && (st.prestigeStart - bal) > BUDGET) {
        stop('budget_exceeded_actual'); return;
      }
      if (BUDGET > 0 && st.spentEstimate > BUDGET) { stop('budget_exceeded'); return; }

      const g = M.m_auctionGoods || M.auctionGoods || [];
      let emit = 0, allDone = true;
      for (let i = 0; i < g.length; i++) {
        const y = g[i];
        if (!y) continue;
        const rid = Number(y.resourceId) || 0;
        if (SEL.indexOf(rid) < 0) continue;
        const gid = String(y.goodsId);
        const bind = LI(y.bindEndType);
        if (bind !== 0) {
          if (st.observedEnded[gid] === undefined && LI(y.state) === 3) {
            const nm0 = itemName(rid);
            st.observedEnded[gid] = nm0 || ('rid' + rid);
          }
          continue;
        }
        allDone = false;
        const cnt = st.perItem[gid] || 0;
        if (MAX_PER_ITEM > 0 && cnt >= MAX_PER_ITEM) continue;
        if (MAX_SENDS > 0 && st.sent >= MAX_SENDS) { stop('session_limit'); return; }
        const cfg = getCfg(rid);
        const price = Number(cfg.finalPrice || 0);
        if (!isFinite(price) || price <= 0) {
          st.lastErr = '一口价 finalPrice 不可读: rid=' + rid;
          stop('price_unknown'); return;
        }
        const capRaw = CAPS[String(rid)];
        const cap = Number(capRaw || 0) || 0;
        if (cap > 0 && price > cap) { st.skippedByCap++; continue; }
        // 每次发送前重新读取当前威望
        const curBal = readPrestige();
        if (curBal === null || !isFinite(curBal)) { stop('prestige_unknown'); return; }
        st.prestige = curBal;
        if (st.prestigeStart !== null && BUDGET > 0 && (st.prestigeStart - curBal) > BUDGET) {
          stop('budget_exceeded_actual'); return;
        }
        if (curBal < price) { stop('prestige_insufficient'); return; }
        if (BUDGET > 0 && (st.spentEstimate + price) > BUDGET) { stop('budget_exceeded'); return; }
        if (!st.firstSeen) st.firstSeen = nowTs;
        let ok = true, err = '';
        // 一口价协议不传价格：cm_buyOutCrossAuction(goodsId, type)
        try { P.cm_buyOutCrossAuction(y.goodsId, cfg.type); } catch(e) { ok = false; err = String(e).slice(0, 100); st.lastErr = 'send:' + err; }
        if (ok) {
          st.perItem[gid] = cnt + 1;
          st.sent++; emit++;
          st.spentEstimate += price;
          st.lastSend = {t: nowTs, goodsId: gid, rid: rid, name: itemName(rid), price: price, type: cfg.type};
          st.sends.push(st.lastSend);
          if (st.sends.length > 40) st.sends.shift();
        } else {
          st.sendErrors++;
          if (st.sendErrors >= 5) { stop('send_error'); return; }
        }
      }
      if (allDone && emit === 0) { stop('done'); return; }
      if (BUDGET > 0 && st.spentEstimate >= BUDGET) { stop('budget_exhausted'); return; }
    } catch(e) {
      st.lastErr = String(e).slice(0, 150);
    }
    if (st.running) schedule(nextDelay());
  }
  tick();
  return {ok:1, started:true, sel:SEL.length, maxPerItem:MAX_PER_ITEM, maxSends:MAX_SENDS,
          freqMin:FREQ_MIN, freqMax:FREQ_MAX, budget:BUDGET, openAt:openAt0,
          auctionType:at0, scoreItemId:SCORE_ID, prestige:bal0,
          note:'协议路径尚未实机验证'};
} catch(e) { return {ok:0, reason:String(e).slice(0, 200)}; } }"""


JS_AUCTION_STATE = r"""() => { try {
  const st = window.__rdl_auction_state;
  if (!st) return {ok:true, exists:false, running:false};
  return {
    ok:true, exists:true, running:!!st.running, rounds:st.rounds || 0, sent:st.sent || 0,
    perItem:st.perItem || {}, observedEnded:st.observedEnded || {},
    skippedByCap:st.skippedByCap || 0, sendErrors:st.sendErrors || 0,
    t0:st.t0 || 0, openAt:st.openAt || 0, waiting:st.waiting || 0, now:Date.now(),
    lastErr:st.lastErr || '', stopped:st.stopped || '', ban:st.ban || 0, pulls:st.pulls || 0,
    responses:st.responses || 0, respUpdate:st.respUpdate || 0, respSingle:st.respSingle || 0,
    respEvent:st.respEvent || 0, respBuySuc:st.respBuySuc || 0,
    lastRespKind:st.lastRespKind || '', lastRespAt:st.lastRespAt || 0,
    prestige:st.prestige, prestigeStart:st.prestigeStart, spentEstimate:st.spentEstimate || 0,
    budget:st.budget || 0, lastSend:st.lastSend || null, sends:(st.sends || []).slice(-20),
    firstSeen:st.firstSeen || 0, auctionType:st.auctionType, scoreItemId:st.scoreItemId,
    selCount:st.selCount || 0, maxSends:st.maxSends || 0, freqMin:st.freqMin, freqMax:st.freqMax,
    protocol:true, unverified:true, note:'协议路径尚未实机验证'
  };
} catch(e) { return {ok:false, reason:String(e).slice(0, 120)}; } }"""


JS_AUCTION_STOP = r"""(arg) => { try {
  if (typeof window.__rdl_auction_stop === 'function') {
    window.__rdl_auction_stop((arg && arg.reason) || 'manual');
  }
  return {ok:true, stopped:true};
} catch(e) { return {ok:false, reason:String(e).slice(0, 120)}; } }"""


JS_AUCTION_BID = r"""(arg) => { try {
  const A = (typeof com !== 'undefined' && com.game && com.game.auction) || null;
  const C = A && A.AuctionControl && A.AuctionControl.ins;
  if (!C) return {ok:false, reason:'找不到 AuctionControl.ins'};
  let P = C.m_protocol || C.protocol || C._protocol || null;
  if (!P && A.AuctionProtocol) P = A.AuctionProtocol.ins || A.AuctionProtocol._ins || null;
  if (!P || typeof P.cm_bidCrossAuction !== 'function') return {ok:false, reason:'protocol 无 cm_bidCrossAuction'};
  P.cm_bidCrossAuction(arg.goodsId, arg.bidPrice, arg.type);
  return {ok:true, sent:true, protocol:'cm_bidCrossAuction', note:'协议路径尚未实机验证'};
} catch(e) { return {ok:false, reason:String(e).slice(0, 120)}; } }"""


# ────────────────────────── 纯逻辑（协议调用前分支） ──────────────────────────

def _to_int(v, default=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def check_send_gate(cfg, now=None):
    """发送前门禁（协议调用前分支）：默认关闭 / 风险确认 / 威望预算上限 / 道具勾选 / 日预算。"""
    c = auction_permit.normalize_config(cfg)
    res = {
        "ok": False, "status": "", "reason": "",
        "enabled": bool(c.get("enabled")), "risk_ack": bool(c.get("risk_ack")),
        "daily_budget": int(c.get("daily_budget") or 0), "budget_remaining": 0,
        "spent_prestige": 0, "protocol_verified": False,
        "protocol_note": PROTOCOL_UNVERIFIED_NOTE,
    }
    if not c.get("enabled"):
        res.update(status="skipped_permit_off",
                   reason=f"{auction_permit.PERMIT_OFF_TEXT}：总开关关闭，拍卖保持只读/跳过")
        return res
    if not c.get("risk_ack"):
        res.update(status="blocked_risk_ack",
                   reason="开启拍卖许可需先在界面确认风险提示（risk_ack=true），当前未确认")
        return res
    if int(c.get("daily_budget") or 0) <= 0:
        res.update(status="blocked_budget_unset",
                   reason="必须设置威望预算上限（单日最大威望 > 0）才能启用拍卖协议发送")
        return res
    ok_cfg, missing = auction_permit.limits_status(c)
    if not ok_cfg:
        res.update(status="blocked_limits_unset",
                   reason=f"拍卖许可未配置完整（缺少：{'、'.join(missing)}），按安全边界不发送")
        return res
    used = auction_permit.spent_today(c, now=now)
    remain = max(0, int(c["daily_budget"]) - int(used.get("prestige") or 0))
    res["spent_prestige"] = int(used.get("prestige") or 0)
    res["budget_remaining"] = remain
    if remain <= 0:
        res.update(status="blocked_budget_exceeded",
                   reason=(f"{auction_permit.OVER_BUDGET_TEXT}：今日已发送估算 {used.get('prestige') or 0}/"
                           f"{c['daily_budget']} 威望，剩余预算 0，立即停止"))
        return res
    res.update(ok=True, status="ok",
               reason=(f"门禁通过：威望预算上限 {c['daily_budget']}，今日已用 {used.get('prestige') or 0}，"
                       f"剩余可发送估算 {remain}；协议路径尚未实机验证"))
    return res


def _match_rule_catalog(rule, item):
    """把用户勾选规则匹配到真实目录条目（不猜价格/不内置商品表）。"""
    rid = _to_int(item.get("rid") or item.get("resource_id"), 0)
    r_rid = _to_int(rule.get("resource_id") or rule.get("rid"), 0)
    if r_rid > 0 and r_rid == rid:
        return True
    r_iid = str(rule.get("item_id") or "").strip()
    i_iid = str(item.get("itemId") if item.get("itemId") is not None else item.get("item_id") or "").strip()
    if r_iid and i_iid and r_iid == i_iid:
        return True
    rn = str(rule.get("name") or "").strip()
    inm = str(item.get("name") or "").strip()
    if rn and inm and (rn == inm or (len(rn) >= 2 and rn in inm) or (len(inm) >= 2 and inm in rn)):
        return True
    return False


def build_selection(catalog, cfg, server_id=None):
    """按本窗口真实目录 + 勾选规则生成 resourceId 列表与每档单价上限。

    跨服同一 resourceId 指向不同商品：优先使用带 server_id 的规则，
    或按 item_id/名称匹配本服真实目录；不确定时跳过并记录原因。
    """
    c = auction_permit.normalize_config(cfg)
    rules = [r for r in auction_permit.effective_item_rules(c) if r.get("enabled")]
    items = (catalog or {}).get("catalog") or (catalog or {}).get("list") or []
    by_rid = {}
    for it in items or []:
        rid = _to_int(it.get("rid") or it.get("resource_id"), 0)
        if rid > 0:
            by_rid[rid] = it
    sid = server_id if server_id is not None else (catalog or {}).get("serverId")
    try:
        sid_int = int(float(sid)) if sid not in (None, "", 0) else None
    except (TypeError, ValueError):
        sid_int = None
    sel = []
    caps = {}
    names = {}
    resolved = []
    unresolved = []

    def add_rid(rid, rule):
        if rid <= 0:
            return
        if rid not in sel:
            sel.append(rid)
        cap = int(rule.get("max_unit_price") or 0)
        key = str(rid)
        prev = caps.get(key)
        if prev is None:
            caps[key] = cap
        else:
            caps[key] = 0 if (prev == 0 or cap == 0) else max(prev, cap)
        if not names.get(key):
            names[key] = rule.get("name") or (by_rid.get(rid) or {}).get("name") or f"rid{rid}"
        resolved.append({"rid": rid, "name": names.get(key), "max_unit_price": caps[key],
                         "rule": rule.get("name"), "tier_id": rule.get("tier_id")})

    for rule in rules:
        r_sid = str(rule.get("server_id") or "").strip()
        if r_sid and sid_int is not None and str(sid_int) != r_sid:
            unresolved.append({"rule": rule.get("name"), "reason": f"规则绑定 server_id={r_sid}，本窗口 serverId={sid_int}"})
            continue
        if r_sid and sid_int is None:
            unresolved.append({"rule": rule.get("name"), "reason": "规则绑定了 server_id 但无法读取本窗口 serverId"})
            continue
        r_rid = _to_int(rule.get("resource_id") or rule.get("rid"), 0)
        chosen = []
        if r_rid > 0 and r_sid:
            # 已明确绑定本服 resourceId
            chosen.append(r_rid)
        elif r_rid > 0:
            it = by_rid.get(r_rid)
            if it is not None and _match_rule_catalog(rule, it):
                chosen.append(r_rid)
            else:
                # resourceId 与本服目录不符或无法确认：按 item_id/名称在本服目录重新解析
                for rid, it2 in by_rid.items():
                    if _match_rule_catalog({"item_id": rule.get("item_id"), "name": rule.get("name")}, it2):
                        chosen.append(rid)
                if not chosen and not by_rid and sid_int is None:
                    unresolved.append({"rule": rule.get("name"),
                                       "reason": "缺 server_id/本服目录，无法确认跨服 resourceId 映射，安全跳过"})
                    continue
        else:
            for rid, it2 in by_rid.items():
                if _match_rule_catalog(rule, it2):
                    chosen.append(rid)
        # 目录为空（空场/尚未上架）时允许带 server_id 或明确 rid 的规则继续等待页面匹配
        if not chosen and r_rid > 0 and not r_sid and not by_rid and sid_int is not None:
            # 没有本服目录，但配置里只有 resource_id 无 server_id：无法确认跨服映射，安全跳过
            unresolved.append({"rule": rule.get("name"),
                               "reason": "本服目录为空且规则缺 server_id，无法确认跨服 resourceId 映射，安全跳过"})
            continue
        if not chosen:
            unresolved.append({"rule": rule.get("name"), "reason": "本服真实拍卖目录中未找到匹配的勾选商品"})
            continue
        for rid in chosen:
            add_rid(rid, rule)
    return {
        "ok": bool(sel), "sel": sorted(sel), "caps": caps, "names": names,
        "resolved": resolved, "unresolved": unresolved,
        "server_id": sid_int, "auction_type": (catalog or {}).get("auctionType"),
        "rule_count": len(rules),
    }


def preflight(catalog, cfg, server_id=None, now=None):
    """协议调用前完整门禁：许可/风险确认/预算 + 威望场 + 本服勾选解析。"""
    gate = check_send_gate(cfg, now=now)
    out = {"ok": False, "status": gate.get("status"), "reason": gate.get("reason"),
           "gate": gate, "selection": None, "protocol_note": PROTOCOL_UNVERIFIED_NOTE,
           "protocol_verified": False}
    if not gate.get("ok"):
        return out
    if not isinstance(catalog, dict) or not catalog.get("ok"):
        out.update(status="blocked_catalog_unavailable",
                   reason="未读到真实拍卖目录：" + str((catalog or {}).get("reason") or "拍卖面板/模型不可用"))
        return out
    at = catalog.get("auctionType")
    if at is None or _to_int(at, -1) != PRESTIGE_AUCTION_TYPE:
        out.update(status="blocked_not_prestige_auction",
                   reason=f"auctionType={at} 非威望场(2)，不能按威望预算发送（安全停止）")
        return out
    sel = build_selection(catalog, cfg, server_id=server_id)
    out["selection"] = sel
    if not sel.get("ok"):
        out.update(status="skipped_no_selection",
                   reason=("本窗口未解析到可发送的勾选商品（不会发送）："
                           + "；".join(f"{u.get('rule')}: {u.get('reason')}" for u in (sel.get("unresolved") or [])[:5])))
        return out
    out.update(ok=True, status="ok", reason="协议调用前门禁通过（协议路径尚未实机验证）")
    return out


# ────────────────────────── Playwright 页面执行 ──────────────────────────

async def open_panel(page):
    try:
        return await page.evaluate(JS_AUCTION_OPEN, {}) or {"ok": False, "reason": "返回空"}
    except Exception as e:
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


async def read_catalog(page, refresh=True):
    try:
        return await page.evaluate(JS_AUCTION_CATALOG, {"refresh": bool(refresh)}) or {"ok": False, "reason": "返回空"}
    except Exception as e:
        return {"ok": False, "reason": f"{type(e).__name__}: {e}", "goods": [], "catalog": []}


async def read_prestige(page, score_item_id=None):
    try:
        return await page.evaluate(JS_AUCTION_PRESTIGE, {"scoreItemId": score_item_id}) or {"ok": False}
    except Exception as e:
        return {"ok": False, "found": False, "value": None, "note": f"{type(e).__name__}: {e}"}


async def open_and_read(page, log=None, settle_ms=800):
    """打开面板 → 读真实目录 → 读当前威望（只读，不发送任何购买协议）。"""
    opened = await open_panel(page)
    if log:
        log(f"[auction-protocol] 打开面板：{opened}")
    try:
        await page.wait_for_timeout(int(settle_ms))
    except Exception:
        await asyncio.sleep(max(0.0, settle_ms / 1000.0))
    catalog = await read_catalog(page, refresh=True)
    if opened.get("ok"):
        await page.wait_for_timeout(300)
        catalog2 = await read_catalog(page, refresh=False)
        if isinstance(catalog2, dict) and catalog2.get("ok"):
            if not catalog2.get("goods") and catalog.get("goods"):
                catalog2["goods"] = catalog.get("goods")
            if not catalog2.get("catalog") and catalog.get("catalog"):
                catalog2["catalog"] = catalog.get("catalog")
            catalog = catalog2
    prestige = {"ok": False, "found": False, "value": None, "note": "未读取"}
    if catalog.get("ok"):
        prestige = await read_prestige(page, score_item_id=None)
    if log:
        log(f"[auction-protocol] 目录：goods={len(catalog.get('goods') or [])} "
            f"catalog={len(catalog.get('catalog') or [])} serverId={catalog.get('serverId')} "
            f"auctionType={catalog.get('auctionType')} 威望={prestige.get('value')} "
            f"({prestige.get('note') or prestige.get('path') or 'ok'})")
    return {"ok": bool(catalog.get("ok")), "opened": opened, "catalog": catalog,
            "prestige": prestige, "protocol_note": PROTOCOL_UNVERIFIED_NOTE}


def build_start_args(cfg, selection, budget_remaining, expected_auction_type=2,
                     score_item_id=None, now_ts=None):
    c = auction_permit.normalize_config(cfg)
    rng = auction_permit.next_bid_interval_ms(c)  # noqa: F841 - 仅确认配置有效
    max_bids = _to_int(c.get("max_bids_per_session"), 0)
    return {
        "sel": list((selection or {}).get("sel") or []),
        "caps": dict((selection or {}).get("caps") or {}),
        "budget": int(budget_remaining or 0),
        "freqMin": int(c.get("bid_interval_min_ms") or 4),
        "freqMax": int(c.get("bid_interval_max_ms") or 16),
        "maxPerItem": 0,
        "maxSends": max_bids if max_bids > 0 else 0,
        "realNowMs": float(now_ts if now_ts is not None else time.time() * 1000.0),
        "expectedAuctionType": int(expected_auction_type if expected_auction_type is not None else 2),
        "scoreItemId": score_item_id,
    }


async def start_auto(page, args):
    try:
        return await page.evaluate(JS_AUCTION_START_AUTO, args) or {"ok": 0, "reason": "返回空"}
    except Exception as e:
        return {"ok": 0, "reason": f"{type(e).__name__}: {e}"}


async def poll_state(page):
    try:
        return await page.evaluate(JS_AUCTION_STATE) or {"ok": False, "exists": False, "running": False}
    except Exception as e:
        return {"ok": False, "exists": False, "running": False, "reason": f"{type(e).__name__}: {e}"}


async def stop_auto(page, reason="manual"):
    try:
        return await page.evaluate(JS_AUCTION_STOP, {"reason": reason}) or {"ok": False}
    except Exception as e:
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


async def send_bid(page, goods_id, bid_price, auction_type):
    """竞价协议等价入口 cm_bidCrossAuction(goodsId, bidPrice, type)：不参与自动一口价循环。"""
    return await page.evaluate(JS_AUCTION_BID, {
        "goodsId": str(goods_id), "bidPrice": bid_price, "type": auction_type})


def attach_ws_frames(page):
    """用 Playwright 监听该页面 WebSocket 原始帧（仅记录，不解析 opcode；不代表成交）。"""
    frames = []

    def _add(direction, payload):
        try:
            if isinstance(payload, (bytes, bytearray, memoryview)):
                b = bytes(payload)
                if len(frames) < 400:
                    frames.append({"dir": direction, "ts": round(time.time(), 3),
                                   "bytes": len(b), "hex": b[:24].hex()})
        except Exception:
            pass

    def _on_ws(ws):
        try:
            ws.on("framereceived", lambda p: _add("recv", p))
        except Exception:
            pass
        try:
            ws.on("framesent", lambda p: _add("sent", p))
        except Exception:
            pass

    try:
        page.on("websocket", _on_ws)
    except Exception:
        pass
    return frames


def record_session_summary(cfg, state, now=None, log=None):
    """把一次协议发送会话汇总写入账本（只记发送次数/估算金额，不声称成交）。"""
    sent = _to_int((state or {}).get("sent"), 0)
    if sent <= 0:
        return cfg
    spent = _to_int(round(float((state or {}).get("spentEstimate") or 0)), 0)
    c = auction_permit.record_bid(
        cfg, item=f"协议发送汇总（{sent} 次，协议路径尚未实机验证，未确认成交）",
        item_id="", unit_price=0, qty=sent, total=spent,
        balance_before=(state or {}).get("prestigeStart"),
        balance_after=(state or {}).get("prestige"),
        source="auction_protocol_unverified", now=now, outcome="pending")
    try:
        entries = c.get("ledger", {}).get("entries") or []
        if entries:
            entries[-1]["verified"] = False
            entries[-1]["protocol_note"] = PROTOCOL_UNVERIFIED_TEXT
            entries[-1]["responses"] = _to_int((state or {}).get("responses"), 0)
            entries[-1]["stopped"] = str((state or {}).get("stopped") or "")
    except Exception:
        pass
    if log:
        log(f"[auction-protocol] 会话汇总：发送 {sent} 次，回包观测 {_to_int((state or {}).get('responses'), 0)} 次，"
            f"轮次 {_to_int((state or {}).get('rounds'), 0)}，估算金额 {spent} 威望，"
            f"停止原因={((state or {}).get('stopped') or '-')}（协议路径尚未实机验证，不声称成交）")
    return c


def save_session_result(out_dir, name, payload):
    try:
        d = Path(out_dir)
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


async def run_protocol_session(page, cfg, log=print, out_dir=None, stop_check=None,
                               server_id=None, now=None, poll_s=0.5, max_seconds=None):
    """只读预检 → 页面内协议自动发一口价 → 轮询状态；不点任何界面坐标。

    stop_check: 可选 callable，返回 True 时停止本窗口循环。
    返回 {ok, status, reason, sent, rounds, responses, state, ws_frames, protocol_verified:False}
    """
    out = {"ok": False, "status": "init", "reason": "", "sent": 0, "rounds": 0,
           "responses": 0, "state": None, "ws_frames": [], "catalog": None,
           "selection": None, "prestige": None,
           "protocol_verified": False, "protocol_note": PROTOCOL_UNVERIFIED_NOTE}
    gate = preflight(None, cfg, server_id=server_id, now=now)
    if gate.get("status") not in ("blocked_catalog_unavailable",):
        # 明显门禁失败时在打开面板前即返回（协议调用前分支）
        if gate.get("gate") and not gate["gate"].get("ok"):
            out.update(status=gate["gate"].get("status"), reason=gate["gate"].get("reason"),
                       gate=gate["gate"])
            return out
    read = await open_and_read(page, log=log)
    catalog = read.get("catalog") or {}
    prestige = read.get("prestige") or {}
    out.update(catalog={k: v for k, v in catalog.items() if k not in ("goods", "nextGoods")},
               prestige=prestige)
    if not catalog.get("ok"):
        out.update(status="blocked_catalog_unavailable",
                   reason="未读到真实拍卖目录：" + str(catalog.get("reason") or "拍卖面板/模型不可用"))
        return out
    pre = preflight(catalog, cfg, server_id=server_id, now=now)
    out["selection"] = pre.get("selection")
    if not pre.get("ok"):
        out.update(status=pre.get("status"), reason=pre.get("reason"), gate=pre.get("gate"))
        return out
    if not prestige.get("ok") or prestige.get("value") is None:
        out.update(status="blocked_prestige_unknown",
                   reason="未读取到当前威望（auctionType=2 的 SCORE_ITEM_ID）："
                          + str(prestige.get("note") or "未知"))
        return out
    frame_cache = attach_ws_frames(page)
    args = build_start_args(cfg, pre["selection"], pre["gate"].get("budget_remaining"),
                            expected_auction_type=catalog.get("auctionType"),
                            score_item_id=prestige.get("scoreItemId"))
    started = await start_auto(page, args)
    if not started.get("ok"):
        out.update(status="blocked_protocol_start",
                   reason="页面内协议循环未启动：" + str(started.get("reason") or "未知"))
        return out
    if log:
        log(f"[auction-protocol] 已启动页面内循环：本窗口勾选 {len(args['sel'])} 档，"
            f"预算剩余 {args['budget']} 威望，节拍 {args['freqMin']}~{args['freqMax']}ms 每轮随机；"
            f"{PROTOCOL_UNVERIFIED_TEXT}")
    t_start = time.time()
    last = {}
    while True:
        st = await poll_state(page)
        last = st if isinstance(st, dict) else {}
        if stop_check is not None:
            try:
                if stop_check():
                    await stop_auto(page, "manual")
                    break
            except Exception:
                pass
        if not last.get("running"):
            break
        if max_seconds is not None and time.time() - t_start >= float(max_seconds):
            await stop_auto(page, "timeout")
            last = await poll_state(page)
            break
        await asyncio.sleep(poll_s)
    state = last if not last.get("running") else await poll_state(page)
    frames = list(frame_cache or [])
    recv = [f for f in frames if f.get("dir") == "recv"]
    payload = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "protocol_unverified": True,
        "protocol_note": PROTOCOL_UNVERIFIED_NOTE,
        "selection": pre.get("selection"),
        "args": {k: v for k, v in args.items() if k != "realNowMs"},
        "state": state,
        "ws_frames_received": len(recv),
        "ws_frames_received_sample": recv[-20:],
        "note": "仅记录发送次数/回包观测（原始帧与模型更新入口，不解析 opcode/成交）；不声称成交",
    }
    if out_dir:
        save_session_result(out_dir, "auction_protocol_session.json", payload)
    out.update({
        "ok": True, "status": "stopped" if (state or {}).get("stopped") else "finished",
        "state": state, "sent": _to_int((state or {}).get("sent"), 0),
        "rounds": _to_int((state or {}).get("rounds"), 0),
        "responses": _to_int((state or {}).get("responses"), 0),
        "ws_frames": recv,
        "ws_frames_received": len(recv),
        "stopped_reason": (state or {}).get("stopped") or "",
        "reason": ("协议循环结束：发送 %s 次、回包观测 %s 次（页面模型入口）/原始接收帧 %s，共 %s 轮；"
                   "停止原因=%s；协议路径尚未实机验证，不声称成交") % (
            _to_int((state or {}).get("sent"), 0), _to_int((state or {}).get("responses"), 0),
            len(recv), _to_int((state or {}).get("rounds"), 0),
            (state or {}).get("stopped") or "finished"),
    })
    return out


# ────────────────────────── 离线自检（只覆盖协议调用前的分支） ──────────────────────────

def self_test():
    """离线自检：不启动浏览器、不调用任何协议；覆盖门禁/目录解析/JS 结构等协议前分支。"""
    import tempfile
    details, ok = [], True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append("PASS " + msg)
        else:
            ok = False
            details.append("FAIL " + msg)

    # 1) 默认关闭 / 未确认风险 / 未设威望预算上限 → 全部在协议调用前拦截
    d0 = auction_permit.normalize_config({})
    g0 = check_send_gate(d0)
    check((not g0["ok"]) and g0["status"] == "skipped_permit_off"
          and g0.get("protocol_verified") is False
          and "协议路径尚未实机验证" in g0.get("protocol_note", ""),
          "默认关闭：未开启拍卖许可在协议调用前跳过，并标注「协议路径尚未实机验证」")
    g_noack = check_send_gate({"enabled": True, "risk_ack": False, "daily_budget": 1000,
                               "items": [{"name": "x", "enabled": True, "max_unit_price": 10}]})
    check((not g_noack["ok"]) and g_noack["status"] == "blocked_risk_ack",
          "未确认风险提示（risk_ack=false）→ 协议调用前拦截")
    g_nobudget = check_send_gate({"enabled": True, "risk_ack": True, "daily_budget": 0,
                                  "items": [{"name": "x", "enabled": True, "max_unit_price": 10}]})
    check((not g_nobudget["ok"]) and g_nobudget["status"] == "blocked_budget_unset",
          "未设置威望预算上限（daily_budget=0）→ 协议调用前拦截")
    g_noitem = check_send_gate({"enabled": True, "risk_ack": True, "daily_budget": 1000, "items": []})
    check((not g_noitem["ok"]) and g_noitem["status"] == "blocked_limits_unset",
          "未勾选道具 → 协议调用前拦截")
    good_cfg = {
        "enabled": True, "risk_ack": True, "daily_budget": 1000,
        "max_unit_price": 0, "max_items": 0, "max_bids_per_session": 0,
        "items": [{"name": "A", "item_id": "101", "resource_id": 247, "server_id": 13,
                   "enabled": True, "max_unit_price": 300, "priority": 1}],
    }
    g_ok = check_send_gate(good_cfg)
    check(g_ok["ok"] and g_ok["budget_remaining"] == 1000 and "协议路径尚未实机验证" in g_ok["reason"],
          "确认风险 + 威望预算上限 + 勾选道具 → 协议前门禁通过（仍标注未实机验证）")
    # 日预算已用尽 → 立即停
    c_used = auction_permit.record_bid(good_cfg, item="汇总", unit_price=0, qty=1, total=1000,
                                       source="test", outcome="pending")
    g_used = check_send_gate(c_used)
    check((not g_used["ok"]) and g_used["status"] == "blocked_budget_exceeded",
          "今日已用威望达到预算上限 → 协议调用前立即停止")

    # 2) 本服目录解析：resourceId + server_id + 每档上限；跨服不误配
    catalog = {
        "ok": True, "auctionType": 2, "serverId": 13,
        "goods": [{"goodsId": "g1", "resourceId": 247, "name": "光明之龙角残骸",
                   "startPrice": 100, "finalPrice": 300, "increase": 20, "type": 2,
                   "state": 1, "bindEndType": 0}],
        "catalog": [
            {"rid": 247, "itemId": 101, "name": "光明之龙角残骸", "one": 300, "start": 100,
             "increase": 20, "type": 2, "count": 1, "ready": 1},
            {"rid": 248, "itemId": 102, "name": "秘法精华", "one": 500, "start": 200,
             "increase": 20, "type": 2, "count": 1, "ready": 1},
        ],
    }
    sel = build_selection(catalog, good_cfg, server_id=13)
    check(sel["ok"] and sel["sel"] == [247] and sel["caps"].get("247") == 300
          and sel["names"].get("247") == "A",
          "勾选解析：命中本服真实目录 resourceId=247，带上档位单价上限 300")
    wrong_sid = build_selection(catalog, good_cfg, server_id=11)
    check((not wrong_sid["ok"]) and wrong_sid["unresolved"]
          and "server_id" in wrong_sid["unresolved"][0]["reason"],
          "跨服保护：规则绑定 server_id=13，在 serverId=11 窗口不匹配（不误用 rid 247）")
    name_only_cfg = auction_permit.normalize_config({
        "enabled": True, "risk_ack": True, "daily_budget": 1000,
        "items": [{"name": "秘法精华", "enabled": True, "max_unit_price": 0, "priority": 1}],
    })
    sel2 = build_selection(catalog, name_only_cfg, server_id=11)
    check(sel2["ok"] and sel2["sel"] == [248] and sel2["caps"].get("248") == 0,
          "仅名称规则：按本窗口真实目录解析到本服 resourceId=248；上限 0=不限")

    # 3) 威望场门禁：auctionType!=2 / 未读到目录 → 不进入协议
    pre_bad = preflight({"ok": True, "auctionType": 1, "serverId": 13, "catalog": catalog["catalog"]},
                        good_cfg, server_id=13)
    check((not pre_bad["ok"]) and pre_bad["status"] == "blocked_not_prestige_auction",
          "auctionType!=2（非威望场）→ 协议调用前拦截")
    pre_none = preflight({"ok": False, "reason": "找不到拍卖 model"}, good_cfg, server_id=13)
    check((not pre_none["ok"]) and pre_none["status"] == "blocked_catalog_unavailable",
          "未读到真实拍卖目录 → 协议调用前拦截（不生成假商品）")

    # 4) start_auto 参数构造：必须带正预算、4~16ms、勾选与上限
    args = build_start_args(good_cfg, sel, g_ok["budget_remaining"],
                            expected_auction_type=2, score_item_id=1061051, now_ts=1.0)
    check(args["sel"] == [247] and args["budget"] == 1000 and args["freqMin"] == 4
          and args["freqMax"] == 16 and args["expectedAuctionType"] == 2
          and args["scoreItemId"] == 1061051 and args["maxSends"] == 0,
          "页面内循环参数：勾选 resourceId/威望预算/4~16ms/SCORE_ITEM_ID/无单场次数=不限")
    bad_args = build_start_args(good_cfg, sel, 0)
    check(bad_args["budget"] == 0, "预算为 0 时参数明确（页面 JS 会拒绝启动）")

    # 5) JS 结构检查：原版等价调用链 + 安全边界 + 无坐标点击
    js_all = "\n".join([JS_AUCTION_OPEN, JS_AUCTION_CATALOG, JS_AUCTION_PRESTIGE,
                        JS_AUCTION_START_AUTO, JS_AUCTION_STATE, JS_AUCTION_STOP, JS_AUCTION_BID])
    need_js = ["cm_showCrossAuctionGoods", "cm_openCrossAuctionPanel", "cm_bidCrossAuction",
               "cm_buyOutCrossAuction", "m_auctionGoods", "m_nextAuctionGoods",
               "getAuctionCfgById", "startPrice", "finalPrice", "increase",
               "SCORE_ITEM_ID", "getItemNumByModelId", "bindEndType",
               "DivinityPveModel", "m_model", "m_protocol",
               "AuctionProtocol", "FIX_HOUR = 20", "FIX_MIN = 30", "FIX_SEC = 59",
               "nextDelay", "budget_exceeded", "prestige_unknown",
               "prestige_insufficient", "协议路径尚未实机验证"]
    miss_js = [k for k in need_js if k not in js_all]
    check(not miss_js, f"页面内 JS 覆盖等价协议链路/真实字段/定时/预算/未验证标注（缺 {miss_js}）")
    check("mouse" not in js_all.lower() and "click(" not in js_all.lower()
          and "cm_buyOutCrossAuction(y.goodsId, cfg.type)" in JS_AUCTION_START_AUTO,
          "页面内 JS 不点击界面坐标，一口价仅传 goodsId/type（不传价格）")
    check("PAGE_T0" in JS_AUCTION_START_AUTO and "REAL_T0" in JS_AUCTION_START_AUTO
          and "wd !== 2 && wd !== 4 && wd !== 6" in JS_AUCTION_START_AUTO
          and "setTimeout" in JS_AUCTION_START_AUTO,
          "周二/四/六 20:30:59 + 页面时钟差分校正 + 页面内 setTimeout 随机节拍")

    # 6) 账本汇总：只记发送次数/估算金额，不生成成交（wins 保持 0）
    c_s = record_session_summary(good_cfg, {"sent": 5, "spentEstimate": 150, "responses": 2,
                                            "rounds": 3, "stopped": "done",
                                            "prestigeStart": 2000, "prestige": 1850})
    led = auction_permit.ledger_summary(c_s)
    last = (led.get("entries") or [])[-1]
    check(led["counts"]["bids"] == 5 and led["counts"]["wins"] == 0
          and led["total_prestige"] == 150 and last.get("verified") is False
          and "未确认成交" in last.get("item", ""),
          "会话汇总只记发送次数/估算金额，不计成交（wins=0），标注未实机验证/未确认成交")

    # 7) 结果文件结构（临时目录）
    with tempfile.TemporaryDirectory() as td:
        save_session_result(td, "s.json", {"sent": 0, "protocol_unverified": True})
        p = Path(td) / "s.json"
        check(p.is_file() and json.loads(p.read_text(encoding="utf-8")).get("protocol_unverified") is True,
              "会话结果 JSON 落盘带 protocol_unverified=true")
    return (not any(str(x).startswith("FAIL") for x in details)), details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("AUCTION_PROTOCOL_SELF_TEST", "OK" if okk else "FAIL")
