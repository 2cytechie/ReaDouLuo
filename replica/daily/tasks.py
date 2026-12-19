"""日常任务步骤：入口流程 + 候选任务目录 + step 执行器。

step 结构：
  {'op':'click','template':'签到','retries':3,'after':800,'thresh':0.75}
  {'op':'click_xy','x':30,'y':402,'after':800}
  {'op':'wait','ms':800}
  {'op':'wait_for','template':'点击返回','timeout':20000}

⚠️ TASK_CANDIDATES 是「按 pic 模板名排好的候选步骤」，顺序/坐标需用真实界面截图微调。
"""
import re

from . import screen
from .config import sim_threshold
from .matcher import click, wait_for


REWARD_POPUP_FEATURE = "使用2"      # 奖励弹窗的黄色「使用」按钮特征（不点击）
REWARD_POPUP_FEATURE_THRESH = 0.55
REWARD_POPUP_CLOSE_TPL = "奖励弹窗X"   # 奖励弹窗右上角 X（从实跑截图裁出）
REWARD_POPUP_CLOSE_THRESH = 0.80
REWARD_POPUP_MAX_ROUNDS = 120         # 默认最大关闭轮次（CLI: --max-popup-rounds；实测 CommonHint 队列积压 98）
REWARD_POPUP_SETTLE_CHECKS = 2        # 连续 N 次无弹窗特征才视为清空稳定
REWARD_POPUP_SETTLE_MS = 500
REWARD_POPUP_CLICK_WAIT_MS = 450      # 运行时节点关闭后等待队列切换（原模板等待 900ms）
RELOGIN_CUEBOX_TPL = "重登录确定"      # X5_CueBox「帐号已在其它地方登录」的确定按钮（66×24）
RELOGIN_CUEBOX_THRESH = 0.80
# 占位模板清理（2026-12-18）：重登录确定无真实顶号截图可裁，已移除占位 BMP 并禁用模板回退点击分支；
# 运行时 X5_CueBox 定位路径（Laya 树）仍保留且优先使用，绝不让占位图参与点击匹配。
DISABLED_TEMPLATE_FALLBACKS = {
    "重登录确定": "无真实 X5_CueBox 顶号截图，已移除占位图并禁用模板回退点击（仅保留 Laya 运行时 X5_CueBox 定位）",
    "维护中": "无真实维护弹窗截图，已移除占位图并禁用模板匹配分支（仅保留 DOM 文本关键字只读检测）",
}
RELOGIN_CUEBOX_ACTIONS = ("confirm", "cancel")
# 7tu7tu 左侧悬浮按钮 #vspBox 实测 rect=(0, 155.7, 30, 28)，覆盖主界面任务入口中心
# (16,163)；改点其上方 (16,150)（元素顶层为 canvas）可正常打开 X5_DayTaskPanel。
DAYTASK_ENTRY_POINT = (16, 150)

# 只读 Laya 树：识别 X5_CueBox 当前真正可见的控件（用于「确定/取消/本次在线不再提示」）。
# 实测当前「帐号已在其它地方登录」变体只渲染可见「确定」；「取消」「本次在线不再提示」
# 节点在树里存在但 visible=false，不可点击。若其他变体渲染出它们，本函数可定位其屏幕坐标。
JS_CUEBOX_VISIBLE = r"""() => {
  try {
    const L = window.Laya;
    if (!L || !L.stage) return {laya: false};
    const seen = new Set(); let box = null;
    const find = (n, d, vis) => {
      if (!n || seen.has(n) || d > 14 || box) return; seen.add(n);
      let v = vis; try { if (n.visible === false) v = false; } catch(e) {}
      let uf = ''; try { uf = n._uiFileName || ''; } catch(e) {}
      if (v && uf === 'X5_CueBox') { box = n; return; }
      let ch = null; try { ch = n._childs || null; } catch(e) {}
      if (ch) for (const c of ch) find(c, d+1, v);
    };
    find(L.stage, 0, true);
    if (!box) return {laya: true, box: false};
    let root = box; while (root.parent && root.parent !== L.stage) root = root.parent;
    const scale = 273 / (root.width || 576);
    const nodes = [];
    const walk = (n, d, vis, px, py) => {
      if (!n || d > 14) return;
      let v = vis; try { if (n.visible === false) v = false; } catch(e) {}
      const nx = px + (n.x || 0), ny = py + (n.y || 0);
      const w = (n.width || 0) * scale, h = (n.height || 0) * scale;
      const cx = (nx + (n.width || 0) / 2) * scale, cy = (ny + (n.height || 0) / 2) * scale;
      let t = ''; try { if (typeof n.text === 'string') t = n.text; } catch(e) {}
      let nm = ''; try { nm = n.name || ''; } catch(e) {}
      if (v) nodes.push({name: nm, text: t, s: t.replace(/\s+/g, ''), w: Math.round(w), h: Math.round(h),
        x: Math.round(cx), y: Math.round(cy), lx: Math.round(nx*scale), ty: Math.round(ny*scale), d: d});
      let ch = null; try { ch = n._childs || null; } catch(e) {}
      if (ch) for (const c of ch) walk(c, d+1, v, nx, ny);
    };
    walk(box, 0, true, 0, 0);
    const norm = (s) => (s || '').replace(/\s+/g, '');
    let confirm = null, cancel = null, rememberText = null, rememberBox = null;
    for (const nd of nodes) {
      const s = norm(nd.text);
      if (s === '确定' || s === '确认' || nd.name === 'confirmBtn') {
        if (!confirm || nd.name === 'confirmBtn') confirm = {x: nd.x, y: nd.y, w: nd.w, h: nd.h, text: nd.text, name: nd.name};
      }
      if (s === '取消') cancel = {x: nd.x, y: nd.y, w: nd.w, h: nd.h, text: nd.text, name: nd.name};
      if (s.indexOf('本次在线不再提示') >= 0) rememberText = nd;
    }
    if (rememberText) {
      let best = null, bestD = 1e9;
      for (const nd of nodes) {
        if (nd === rememberText) continue;
        if (Math.abs(nd.y - rememberText.y) > 8) continue;
        if (nd.x >= rememberText.x) continue;
        if (nd.w > 30 || nd.h > 30 || nd.w <= 0 || nd.h <= 0) continue;
        const d = Math.abs(rememberText.x - nd.x);
        if (d < 80 && d < bestD) { bestD = d; best = nd; }
      }
      rememberBox = best ? {x: best.x, y: best.y, w: best.w, h: best.h, box: true}
                         : {x: rememberText.x, y: rememberText.y, w: rememberText.w, h: rememberText.h, box: false};
    }
    return {laya: true, box: true, controls: {
      confirm: confirm, cancel: cancel, remember: rememberBox,
      rememberText: rememberText ? {x: rememberText.x, y: rememberText.y, w: rememberText.w, h: rememberText.h} : null
    }};
  } catch(e) { return {laya: false, err: String(e)}; }
}"""


async def _cuebox_visible(page):
    try:
        return await page.evaluate(JS_CUEBOX_VISIBLE)
    except Exception:
        return {"laya": False}


# 奖励/提示弹窗（CommonHint 队列）运行时只读识别：
# 实测弹窗节点位于 popLayer，节点带 dataList（真实积压队列，曾见 98 条），
# 关闭按钮的 click 处理器源码为 `this.dataList.shift(), ... ? this.update() : this.close()`。
# 这里直接定位该关闭节点并读取队列长度，不依赖模板，也绝不触碰「使用」按钮。
JS_HINT_POPUP = r"""() => { try {
  const L = window.Laya;
  if (!L || !L.stage) return {laya: false};
  const stage = L.stage;
  const sx = 273 / (stage.width || 576);
  const sy = 519 / (stage.height || 1096);
  const pt = (n) => { try {
    const p = n.localToGlobal(new Laya.Point((n.width || 0) / 2, (n.height || 0) / 2));
    return [Math.round(p.x * sx), Math.round(p.y * sy)];
  } catch (e) { return null; } };
  const seen = new Set(); let popup = null;
  const walk = (n, d) => {
    if (!n || seen.has(n) || d > 16 || popup) return; seen.add(n);
    let vis = true; try { if (n.visible === false) vis = false; } catch (e) {}
    if (vis) {
      let dl = null, hasBtn = false;
      try { dl = n.dataList || n._dataList || null; } catch (e) {}
      try { hasBtn = !!n.hintCloseBtn || (n.hintCloseBtn === null); } catch (e) {}
      let isList = false; try { isList = !!(dl && typeof dl.length === 'number'); } catch (e) {}
      if (isList && (hasBtn || n.hintCloseBtn !== undefined)) { popup = n; return; }
    }
    let ch = null; try { ch = n._childs || null; } catch (e) {}
    if (ch) for (const c of ch) walk(c, d + 1);
  };
  walk(stage, 0);
  if (!popup) return {laya: true, present: false};
  let qlen = null; try { qlen = popup.dataList ? popup.dataList.length : (popup._dataList ? popup._dataList.length : null); } catch (e) {}
  let title = ''; try { if (popup.titleTxt && typeof popup.titleTxt.text === 'string') title = popup.titleTxt.text.trim(); } catch (e) {}
  if (!title) { try { const cur = popup.data; if (cur && typeof cur.content === 'string') title = cur.content.trim().slice(0, 40); } catch (e) {} }
  let close_xy = null, close_path = '';
  const findClose = (n, d, path) => {
    if (!n || d > 10 || close_xy) return;
    let name = ''; try { name = n.name || ''; } catch (e) {}
    const p = path ? path + '/' + (name || '?') : 'hint';
    try {
      const ev = n._events;
      if (ev && ev.click) {
        const arr = ev.click;
        if (Array.isArray(arr)) {
          for (const it of arr) {
            let fn = null;
            if (typeof it === 'function') fn = it;
            else if (it && typeof it === 'object') fn = it.method || it.listener || it.handler || it.fn || null;
            const s = (fn && typeof fn === 'function') ? String(fn) : '';
            if (s.indexOf('dataList.shift()') >= 0) { close_xy = pt(n); close_path = p; if (close_xy) return; }
          }
        } else if (typeof arr === 'function') {
          if (String(arr).indexOf('dataList.shift()') >= 0) { close_xy = pt(n); close_path = p; if (close_xy) return; }
        }
      }
    } catch (e) {}
    let ch = null; try { ch = n._childs || null; } catch (e) {}
    if (ch) for (const c of ch) findClose(c, d + 1, p);
  };
  findClose(popup, 0, '');
  return {laya: true, present: true, queue_len: qlen, title: title, close_xy: close_xy,
          close_path: close_path, popup_xy: pt(popup)};
} catch (e) { return {laya: true, err: String(e)}; } }"""


async def _hint_popup_state(page):
    try:
        return await page.evaluate(JS_HINT_POPUP)
    except Exception as e:
        return {"laya": False, "err": str(e)}


async def dismiss_relogin_cuebox(page, ts, action="confirm", remember=False, log=print, dry_run=False):
    """识别并处理 X5_CueBox 重登录提示（只导航/关提示，不点任何游戏消耗按钮）。

    - 可见控件通过只读 Laya 树识别：确定 / 取消 / 本次在线不再提示（含复选框）；
    - 实测当前「帐号已在其它地方登录」变体只渲染「确定」，「取消」「本次在线不再提示」
      节点 visible=false（不可见、未验证点击行为）；此时 action="cancel" 会记录原因并回退「确定」；
    - remember=True 且「本次在线不再提示」可见时先点该复选框（其他变体行为未验证）；
    - 运行时不可用时回退到图像模板 `重登录确定`（阈值 0.80）。
    实测点「确定」后提示消失且页面重载到扫码登录页，需重新走 ENTRY。
    返回 {handled, method, action_used, clicked, controls_visible, ...} 或 None（无提示）。
    """
    if action not in RELOGIN_CUEBOX_ACTIONS:
        action = "confirm"
    info = await _cuebox_visible(page)
    if isinstance(info, dict) and info.get("box"):
        controls = info.get("controls") or {}
        confirm = controls.get("confirm")
        cancel = controls.get("cancel")
        remember_ctl = controls.get("remember")
        log(f"[cuebox] 可见控件: confirm={bool(confirm)} cancel={bool(cancel)} remember={bool(remember_ctl)}")
        remember_clicked = None
        if remember and remember_ctl:
            rx, ry = int(remember_ctl["x"]), int(remember_ctl["y"])
            remember_clicked = [rx, ry]
            if dry_run:
                log(f"[dry-run] 将点击 CueBox「本次在线不再提示」@({rx},{ry})")
            else:
                await page.mouse.click(rx, ry)
                log(f"[cuebox] 点击「本次在线不再提示」@({rx},{ry})"
                    + ("" if remember_ctl.get("box") else "（未定位到独立复选框，点击标签中心）"))
                await page.wait_for_timeout(400)
        target = None
        if action == "cancel":
            if cancel:
                target = ("取消", cancel)
            else:
                log("[cuebox] 请求取消但「取消」不可见（当前变体未渲染），回退「确定」")
        if target is None:
            if confirm:
                target = ("确定", confirm)
            elif cancel:
                target = ("取消", cancel)
        if target is None:
            log("[cuebox] 未找到可见的确定/取消控件，尝试图像模板回退")
        else:
            label, ctl = target
            cx, cy = int(ctl["x"]), int(ctl["y"])
            if dry_run:
                log(f"[dry-run] 将点击 CueBox「{label}」@({cx},{cy})")
            else:
                await page.mouse.click(cx, cy)
                log(f"[cuebox] 点击{label} @({cx},{cy})")
                await page.wait_for_timeout(1800)
                if label == "确定":
                    log("[cuebox] 点确定后页面通常重载到扫码登录页，需重新走 ENTRY")
            return {
                "handled": True, "method": "runtime", "action_used": label,
                "clicked": [] if dry_run else [cx, cy], "would_click": [cx, cy],
                "remember_clicked": remember_clicked, "dry_run": dry_run,
                "controls_visible": {"confirm": bool(confirm), "cancel": bool(cancel), "remember": bool(remember_ctl)},
            }
    elif isinstance(info, dict) and info.get("laya") and not info.get("box"):
        return None
    # 图像模板回退（运行时不可用 / 控件均不可见）
    # 占位模板已清理：缺少真实模板时禁用该回退点击分支，绝不让占位图参与点击
    if not ts.has(RELOGIN_CUEBOX_TPL):
        return None
    shot = await screen.capture(page)
    m = ts.find(shot, RELOGIN_CUEBOX_TPL, RELOGIN_CUEBOX_THRESH)
    if not m:
        return None
    cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2
    if dry_run:
        log(f"[dry-run] 将点击 模板={RELOGIN_CUEBOX_TPL} @({cx},{cy}) score={m['score']:.2f}（CueBox 确定）")
        return {"handled": True, "method": "template", "action_used": "确定",
                "clicked": [], "would_click": [cx, cy], "dry_run": True}
    await page.mouse.click(cx, cy)
    log(f"[cuebox] 图像模板识别重登录提示并点确定 @({cx},{cy}) score={m['score']:.2f}")
    await page.wait_for_timeout(1800)
    return {"handled": True, "method": "template", "action_used": "确定", "clicked": [cx, cy]}


async def close_reward_popups(page, ts, max_rounds=REWARD_POPUP_MAX_ROUNDS, log=print, dry_run=False):
    """循环关闭奖励/提示弹窗（CommonHint 队列）直到稳定或达到上限，绝不点「使用」。

    - 优先读运行时节点：定位带 dataList 的 CommonHint 弹窗与其关闭节点
      （click 源码含 `this.dataList.shift()`），点击关闭节点的真实屏幕中心；
    - 每次记录队列长度与当前弹窗标题，实测队列可能积压 98 条（不是模板误判/同一弹窗未关）；
    - 运行时无弹窗前再回退模板 `使用2` 特征 + `奖励弹窗X`（兼容 Laya 不可用/过渡态）；
    - 连续 REWARD_POPUP_SETTLE_CHECKS 次无弹窗才判定「清空完毕」；
    - 达到 max_rounds 仍存在弹窗时如实记录「未清空完毕」并返回 False；
    - dry_run 时只记录首轮将要点击的运行时节点/坐标/队列长度，不实际点击、不循环。
    """
    max_rounds = max(0, int(max_rounds))
    closed = 0
    stable = 0
    last_qlen = None
    same_qlen = 0
    while True:
        rs = await _hint_popup_state(page)
        if isinstance(rs, dict) and rs.get("present"):
            stable = 0
            qlen = rs.get("queue_len")
            title = rs.get("title") or ""
            xy = rs.get("close_xy")
            if qlen == last_qlen:
                same_qlen += 1
            else:
                same_qlen = 0
                last_qlen = qlen
            # 点击后队列长度连续不递减：立即停止并记录（可能被其它面板遮挡/弹窗不可关），不无限循环
            if same_qlen >= 2 and closed > 0:
                log(f"[popup] CommonHint 队列点击未递减（qlen={qlen}，当前={title}，已关闭 {closed} 个），立即停止清弹窗")
                return False
            if same_qlen >= 6:
                try:
                    from .framework import read_panels
                    ps_cur = await read_panels(page)
                except Exception:
                    ps_cur = []
                if "X5_CueBox" in ps_cur:
                    log(f"[popup] CommonHint 队列 stuck={qlen} 且检测到 X5_CueBox（疑似顶号），停止清弹窗")
                    return False
            if dry_run:
                if closed >= max_rounds:
                    log(f"[dry-run] CommonHint 弹窗未清空：队列剩余 {qlen}，上限 {max_rounds}")
                    return False
                if not xy:
                    log(f"[dry-run] 检测到 CommonHint 弹窗（队列 {qlen}，当前={title}），但未定位到运行时关闭节点")
                    return False
                log(f"[dry-run] 将点击 运行时节点=CommonHint关闭X @({xy[0]},{xy[1]})"
                    f"（队列剩余 {qlen}，当前={title}；不点「使用」）")
                log("[dry-run] 未实际点击，弹窗队列不会推进（仅演练首轮）")
                return True
            if closed >= max_rounds:
                log(f"[popup] 奖励弹窗未清空完毕：已关闭 {closed} 个，达到上限 max_rounds={max_rounds}，"
                    f"CommonHint 队列仍剩 {qlen} 个（当前={title}）")
                return False
            if not xy:
                log(f"[popup] 检测到 CommonHint 弹窗（队列 {qlen}，当前={title}），但运行时未定位到关闭节点")
                return False
            await page.mouse.click(int(xy[0]), int(xy[1]))
            closed += 1
            log(f"[popup] 关闭运行时弹窗#{closed} @({xy[0]},{xy[1]}) 队列剩余={qlen} 当前={title} (上限 {max_rounds})")
            await page.wait_for_timeout(REWARD_POPUP_CLICK_WAIT_MS)
            continue
        # 运行时未发现 CommonHint 弹窗（或 Laya 不可用）：用模板特征确认是否还有其它弹窗/过渡残留
        if ts is None:
            if closed:
                log(f"[popup] 奖励弹窗清空完毕（关闭 {closed} 个；未提供模板集，跳过模板回退）")
            else:
                log(f"[popup] 未检测到运行时奖励弹窗（未提供模板集，跳过模板回退；上限 {max_rounds}）")
            return True
        shot = await screen.capture(page)
        feat = ts.find(shot, REWARD_POPUP_FEATURE, REWARD_POPUP_FEATURE_THRESH)
        if dry_run:
            if not feat:
                log(f"[dry-run] 未检测到奖励弹窗（无需关闭；上限 {max_rounds}）")
                return True
            xm = ts.find(shot, REWARD_POPUP_CLOSE_TPL, REWARD_POPUP_CLOSE_THRESH)
            if not xm:
                log(f"[dry-run] 检测到奖励弹窗(使用2={feat['score']:.2f})，但未命中关闭模板 {REWARD_POPUP_CLOSE_TPL}")
                return False
            cx, cy = xm["x"] + xm["w"] // 2, xm["y"] + xm["h"] // 2
            log(f"[dry-run] 将点击 模板={REWARD_POPUP_CLOSE_TPL} @({cx},{cy}) score={xm['score']:.2f}"
                f"（关闭奖励弹窗；特征 使用2={feat['score']:.2f}）")
            log("[dry-run] 未实际点击，弹窗队列不会推进（仅演练首轮）")
            return True
        if not feat:
            stable += 1
            if stable >= REWARD_POPUP_SETTLE_CHECKS:
                if closed:
                    log(f"[popup] 奖励弹窗清空完毕（关闭 {closed} 个，连续 {stable} 次确认无弹窗；上限 {max_rounds}）")
                else:
                    log(f"[popup] 未检测到奖励弹窗（无需关闭；上限 {max_rounds}）")
                return True
            await page.wait_for_timeout(REWARD_POPUP_SETTLE_MS)
            continue
        stable = 0
        if closed >= max_rounds:
            log(f"[popup] 奖励弹窗未清空完毕：已关闭 {closed} 个，达到上限 max_rounds={max_rounds}，"
                f"仍检测到弹窗特征(使用2={feat['score']:.2f})")
            return False
        xm = ts.find(shot, REWARD_POPUP_CLOSE_TPL, REWARD_POPUP_CLOSE_THRESH)
        if not xm:
            log(f"[popup] 奖励弹窗未清空完毕：检测到弹窗特征(使用2={feat['score']:.2f})，"
                f"但未命中关闭模板 {REWARD_POPUP_CLOSE_TPL}")
            return False
        cx, cy = xm["x"] + xm["w"] // 2, xm["y"] + xm["h"] // 2
        log("[popup] 运行时未识别到 CommonHint 节点，回退模板关闭")
        await page.mouse.click(cx, cy)
        closed += 1
        log(f"[popup] 关闭奖励弹窗#{closed} @({cx},{cy}) use={feat['score']:.2f} x={xm['score']:.2f} (上限 {max_rounds})")
        await page.wait_for_timeout(REWARD_POPUP_CLICK_WAIT_MS)


async def wait_main_screen(page, ts, timeout_ms=45000, log=print,
                           max_popup_rounds=REWARD_POPUP_MAX_ROUNDS, dry_run=False):
    """进游戏后等待主界面就绪：看到 活动福利 即完成；
    期间若被 适龄提示/公告/奖励弹窗 遮挡，则依次点掉（点击返回/关闭弹窗/关闭3）。
    只在看不到 活动福利 时才点“返回类”，避免在主界面误退。
    奖励弹窗：先用 使用2 识别弹窗特征，再点其右上角 X 循环关闭（不点使用）。
    dry_run 时只记录将要点击的模板/坐标/分数，不实际点击；因不改变界面状态，记录后即停止等待。"""
    waited = 0
    tick = 1500
    while waited <= timeout_ms:
        cue = await dismiss_relogin_cuebox(page, ts, log=log, dry_run=dry_run)
        if cue and cue.get("handled"):
            if dry_run:
                log("[dry-run] 检测到重登录提示（未实际点击）；停止等待主界面")
            else:
                log("[main] 检测到重登录提示并已处理（页面通常重载到扫码登录）；停止等待主界面，需重新登录")
            return False
        shot = await screen.capture(page)
        # 维护弹窗/维护页优先识别：命中后立即停止，不点击「关闭弹窗」等模板，避免误点空转
        try:
            from .maintenance import detect_maintenance
            maint = await detect_maintenance(page, ts, shot=shot, log=log)
            if maint.get("maintenance"):
                log("[maintenance] 检测到服务器维护页面/弹窗，停止等待主界面（不点击维护弹窗）")
                return False
        except Exception:
            pass
        if ts.find(shot, "活动福利", 0.85):
            log("[main] 主界面就绪")
            await close_reward_popups(page, ts, max_rounds=max_popup_rounds, log=log, dry_run=dry_run)
            if dry_run:
                return True
            # 等弹窗关闭/下一弹窗动画稳定，避免紧随其后的入口点击被过渡态吞掉
            await page.wait_for_timeout(800)
            return True
        if ts.find(shot, REWARD_POPUP_FEATURE, REWARD_POPUP_FEATURE_THRESH):
            log("[main] 检测到奖励弹窗，先识别特征再关闭 X")
            await close_reward_popups(page, ts, max_rounds=max_popup_rounds, log=log, dry_run=dry_run)
            if dry_run:
                log("[dry-run] 未实际点击，无法推进到主界面；停止等待主界面")
                return False
            await page.wait_for_timeout(tick)
            waited += tick
            continue
        acted = False
        for t, th in (("点击返回", 0.70), ("关闭弹窗", 0.70), ("关闭3", 0.85)):
            m = ts.find(shot, t, th)
            if m:
                cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2
                if dry_run:
                    log(f"[dry-run] 将点击 模板={t} @({cx},{cy}) score={m['score']:.2f}（关闭遮挡）")
                else:
                    await page.mouse.click(cx, cy)
                    log(f"[main] 关掉遮挡 {t} @({cx},{cy}) score={m['score']:.2f}")
                acted = True
                break
        if dry_run:
            log("[dry-run] 未实际点击，无法推进界面状态；停止等待主界面")
            return False
        await page.wait_for_timeout(tick)
        waited += tick
    log("[main] 等待主界面超时")
    return False


async def run_steps(page, ts, steps, log=print, max_popup_rounds=REWARD_POPUP_MAX_ROUNDS,
                    dry_run=False):
    for st in steps:
        cue = await dismiss_relogin_cuebox(page, ts, log=log, dry_run=dry_run)
        if cue and cue.get("handled"):
            if dry_run:
                log("[dry-run] 检测到重登录提示（未实际点击）；演练流程停止")
            else:
                log("[cuebox] 重登录提示已处理（页面通常重载到扫码登录）；当前流程停止，需重新登录取新链接后重试")
            return False
        op = st.get("op", "click")
        tpl = st.get("template")
        if op == "wait":
            await page.wait_for_timeout(st.get("ms", 500))
            continue
        if op == "wait_for":
            await wait_for(page, ts, tpl, timeout_ms=st.get("timeout", 15000),
                           thresh=st.get("thresh"), log=log)
            continue
        if op == "wait_main":
            main_ok = await wait_main_screen(
                page, ts, timeout_ms=st.get("timeout", 45000), log=log,
                max_popup_rounds=st.get("max_popup_rounds", max_popup_rounds),
                dry_run=dry_run,
            )
            if not main_ok and not dry_run:
                log("[stop] 主界面未就绪（维护/超时），停止后续步骤")
                return False
            continue
        if op == "click_xy":
            if dry_run:
                log(f"[dry-run] 将点击 坐标 @({st['x']},{st['y']})")
            else:
                await page.mouse.click(int(st["x"]), int(st["y"]))
                log(f"[click_xy] ({st['x']},{st['y']})")
                await page.wait_for_timeout(st.get("after", 800))
            continue
        if op == "click":
            ok = False
            for _ in range(int(st.get("retries", 1))):
                if await click(page, ts, tpl, st.get("thresh"), st.get("scales", (1.0,)), log, dry_run=dry_run):
                    ok = True
                    break
                if not dry_run:
                    await page.wait_for_timeout(st.get("interval", 600))
            if not ok and st.get("required"):
                log(f"[stop] 必需步骤失败: {tpl}")
                return False
            if not dry_run:
                await page.wait_for_timeout(st.get("after", 800))
    return True


def steps_from_templates(names, after=800, retries=3):
    return [{"op": "click", "template": n, "retries": retries, "after": after} for n in names if n]


def steps_from_clicks(tokens, after=1100, retries=3, thresh=None):
    """把 "模板名" 或 "@x,y" 混排解析成步骤。

    tokens 可以是 list，也可以是原始字符串；字符串用正则切分，
    保证 "@193,467" 这种带逗号的坐标不会被逗号分隔符拆碎。
    """
    if isinstance(tokens, str):
        tokens = re.findall(r"@-?\d+,-?\d+|[^,]+", tokens)
    if thresh is None:
        thresh = sim_threshold()
    out = []
    for t in tokens:
        t = (t or "").strip()
        if not t:
            continue
        m = re.fullmatch(r"@(-?\d+),(-?\d+)", t)
        if m:
            # 坐标点击后常伴随面板异步加载（实测 DayTaskPanel 约需 1.2s 才渲染出来）
            out.append({"op": "click_xy", "x": int(m.group(1)), "y": int(m.group(2)),
                        "after": max(after, 1800)})
        else:
            out.append({"op": "click", "template": t, "retries": retries, "after": after, "thresh": thresh})
    return out


# ── 入口流程（实测校准）：等加载 → 关公告(若有) → 勾协议 → 进入游戏 ──
# 阈值按实测：点击返回(公告)~0.76、同意协议(勾选框)~0.48、进入游戏~0.62
ENTRY = [
    {"op": "wait", "ms": 12000},
    {"op": "click", "template": "点击返回", "retries": 2, "thresh": 0.65, "after": 2000},
    {"op": "click", "template": "同意协议", "retries": 2, "thresh": 0.45, "after": 900},
    {"op": "click", "template": "进入游戏", "retries": 5, "thresh": 0.5, "after": 3000},
    {"op": "wait_main", "timeout": 45000},
]

# 主界面 → 活动福利面板（实测：活动福利打开 X5_SignView 签到页，底部为可横向滚动的
# 活动子标签「摇钱树/特训/签到」等，并不含「每日必做」——实测 活动福利 面板上
# 每日必做 仅 ~0.52~0.59 不命中；「每日必做/限时活动/资源找回」在独立的 DayTaskPanel）
OPEN_DAILY = [
    {"op": "click", "template": "关闭弹窗", "thresh": 0.65, "retries": 2, "after": 600, "required": False},
    {"op": "click", "template": "活动福利", "thresh": 0.8, "retries": 3, "after": 1500, "required": True},
    # 兼容旧版本二级面板：可选步骤，当前活动福利面板不会命中（不影响主流程）
    {"op": "click", "template": "每日必做", "thresh": 0.8, "retries": 1, "after": 1200, "required": False},
]
CLOSE_DAILY = [
    {"op": "click", "template": "关闭3", "thresh": 0.8, "retries": 2, "after": 600, "required": False},
]
# 实测坐标参考（273×519，模板命中分数见注释）
COORDS = {
    # 主界面
    "活动福利": (256, 166),     # score 0.92
    "拟态领取": (135, 377),     # ❌ deprecated：复核为金币堆误配（见 docs/13），不点击
    "活跃礼盒关闭": (187, 430),  # 模板 关闭弹窗 0.74
    "武魂": (76, 503), "背包": (115, 499), "更多": (196, 500),
    "猎魂森林": (14, 195), "斗魂场": (16, 295),
    # 奖励弹窗（先识别 使用2 0.616 @(135,336)，再点右上角 X 关闭）
    "奖励弹窗X": (170, 263),   # 模板 奖励弹窗X，多截图 0.92~1.00
    "奖励弹窗_使用": (135, 336),  # 模板 使用2 0.616（只识别，不点击）
    # 活动福利面板（初始打开 X5_SignView 签到页；底部为可横向滚动的活动子标签）
    "活动_返回": (31, 460),    # 返回 0.910
    "活动_摇钱树": (129, 467),  # 0.820；点击→X5_MoneyTree 已验证（页面内招财进宝未点）
    "活动_特训": (179, 468),   # 0.779~0.792；点击→X5_QuickBattlePanel 已验证（未点特训按钮）
    "活动_签到": (222, 465),   # 0.820~0.873；点击→X5_SignView 已验证（未点领取）
    "活动_关闭": (254, 35),    # 关闭3 0.897；点击关闭活动面板回主界面 已验证
    # DayTaskPanel（独立面板，内部 tagLayer: taskDay/taskAct/recover）
    # 主界面任务入口 id=1018/type=64：7tu7tu #vspBox rect=(0,155.7,30,28) 盖住中心
    # (16,163)；改点 (16,150) 顶层为 canvas，三会话共 6/6 次点击均打开 X5_DayTaskPanel。
    "任务入口": DAYTASK_ENTRY_POINT,
    "任务_返回": (31, 460),    # 0.910；点后关闭 DayTaskPanel 回主界面 已验证
    "任务_每日必做": (85, 467),  # 每日必做 0.934~0.941（面板默认页；切回点击未干净复验）
    "任务_限时活动": (132, 467),  # 限时活动 1.000；点击后停留在 X5_DayTaskPanel 切到限时活动页 已验证
    "任务_资源找回": (176, 467),  # 资源找回 0.991~1.000；点击打开 X5_Recover 已验证
    "找回_返回": (31, 460),    # 返回 0.910；X5_Recover 内点击关闭面板回主界面 已验证
    # X5_CueBox「帐号已在其它地方登录」提示的确定按钮（模板 重登录确定，点后重载回扫码登录）
    "重登录_确定": (136, 292),
    # 面板右上角关闭（各弹窗通用）
    "面板关闭": (254, 35),      # 模板 关闭3 0.897~0.90
}

# 活动福利面板底部子标签（横向滚动；实测可见时中心坐标）
ACTIVITY_TABS = {"摇钱树": (129, 467), "特训": (179, 468), "签到": (222, 465)}
# 活动子标签点击后实际打开的运行时面板（只读探查 panel 名）
ACTIVITY_TAB_VIEWS = {"签到": "X5_SignView", "摇钱树": "X5_MoneyTree", "特训": "X5_QuickBattlePanel"}
# DayTaskPanel 底部一级标签（3 标签固定不滚动；资源找回打开 X5_Recover）
DAYTASK_TABS = {"每日必做": (85, 467), "限时活动": (132, 467), "资源找回": (176, 467)}
# DayTaskPanel「每日必做」页任务入口实测坐标表（273×519；只读运行时树 + 截图校准，未点击任何入口按钮）
# 列表可上下滚动，行距约 51.5px；action_xy 是该行位于截图槽位时的按钮中心，
# scroll_offset 为对应列表滚动偏移；content_y 为列表内容坐标（不随滚动变化）。
# 序号 22/23 为红字需求行（无领取/前往按钮）。
DAYTASK_TASK_ENTRIES = [
    {"no": 1,  "name": "魂兽森林",         "action": "领取", "action_xy": (207, 146), "scroll_offset": 0,   "content_y": 146,  "crop": "open_verify/daytask_entries/01_魂兽森林.png"},
    {"no": 2,  "name": "特训",             "action": "领取", "action_xy": (207, 197), "scroll_offset": 0,   "content_y": 197,  "crop": "open_verify/daytask_entries/02_特训.png"},
    {"no": 3,  "name": "每日登录",         "action": "领取", "action_xy": (207, 249), "scroll_offset": 0,   "content_y": 249,  "crop": "open_verify/daytask_entries/03_每日登录.png"},
    {"no": 4,  "name": "学院试炼",         "action": "前往", "action_xy": (207, 146), "scroll_offset": 154, "content_y": 300,  "crop": "open_verify/daytask_entries/04_学院试炼.png"},
    {"no": 5,  "name": "杀戮之都",         "action": "前往", "action_xy": (207, 197), "scroll_offset": 154, "content_y": 352,  "crop": "open_verify/daytask_entries/05_杀戮之都.png"},
    {"no": 6,  "name": "神魂试炼",         "action": "前往", "action_xy": (207, 249), "scroll_offset": 154, "content_y": 404,  "crop": "open_verify/daytask_entries/06_神魂试炼.png"},
    {"no": 7,  "name": "斗魂场",           "action": "前往", "action_xy": (207, 146), "scroll_offset": 309, "content_y": 455,  "crop": "open_verify/daytask_entries/07_斗魂场.png"},
    {"no": 8,  "name": "景阳山脉",         "action": "前往", "action_xy": (207, 197), "scroll_offset": 309, "content_y": 507,  "crop": "open_verify/daytask_entries/08_景阳山脉.png"},
    {"no": 9,  "name": "神界大陆",         "action": "前往", "action_xy": (207, 249), "scroll_offset": 309, "content_y": 559,  "crop": "open_verify/daytask_entries/09_神界大陆.png"},
    {"no": 10, "name": "绝世唐门",         "action": "前往", "action_xy": (207, 146), "scroll_offset": 463, "content_y": 610,  "crop": "open_verify/daytask_entries/10_绝世唐门.png"},
    {"no": 11, "name": "祈愿",             "action": "前往", "action_xy": (207, 197), "scroll_offset": 463, "content_y": 662,  "crop": "open_verify/daytask_entries/11_祈愿.png"},
    {"no": 12, "name": "购买魂卡招募礼包", "action": "前往", "action_xy": (207, 249), "scroll_offset": 463, "content_y": 714,  "crop": "open_verify/daytask_entries/12_购买魂卡招募礼包.png"},
    {"no": 13, "name": "购买每日礼包",     "action": "前往", "action_xy": (207, 146), "scroll_offset": 618, "content_y": 765,  "crop": "open_verify/daytask_entries/13_购买每日礼包.png"},
    {"no": 14, "name": "每日强化",         "action": "前往", "action_xy": (207, 197), "scroll_offset": 618, "content_y": 817,  "crop": "open_verify/daytask_entries/14_每日强化.png"},
    {"no": 15, "name": "海神九考",         "action": "前往", "action_xy": (207, 249), "scroll_offset": 618, "content_y": 869,  "crop": "open_verify/daytask_entries/15_海神九考.png"},
    {"no": 16, "name": "魂环分解",         "action": "前往", "action_xy": (207, 146), "scroll_offset": 774, "content_y": 920,  "crop": "open_verify/daytask_entries/16_魂环分解.png"},
    {"no": 17, "name": "世界首领",         "action": "前往", "action_xy": (207, 197), "scroll_offset": 774, "content_y": 972,  "crop": "open_verify/daytask_entries/17_世界首领.png"},
    {"no": 18, "name": "魂环强化",         "action": "前往", "action_xy": (207, 249), "scroll_offset": 774, "content_y": 1024, "crop": "open_verify/daytask_entries/18_魂环强化.png"},
    {"no": 19, "name": "猎魂塔",           "action": "前往", "action_xy": (207, 300), "scroll_offset": 774, "content_y": 1075, "crop": "open_verify/daytask_entries/19_猎魂塔.png"},
    {"no": 20, "name": "挑战斗罗之路",     "action": "前往", "action_xy": (207, 352), "scroll_offset": 774, "content_y": 1127, "crop": "open_verify/daytask_entries/20_挑战斗罗之路.png"},
    {"no": 21, "name": "每日消耗200钻",    "action": "前往", "action_xy": (207, 276), "scroll_offset": 903, "content_y": 1179, "crop": "open_verify/daytask_entries/21_每日消耗200钻.png"},
    {"no": 22, "name": "宇宙星域",         "action": None,   "action_xy": None,       "scroll_offset": 903, "content_y": 1229, "crop": "open_verify/daytask_entries/22_宇宙星域.png"},
    {"no": 23, "name": "神界中枢(图标文字待核对)", "action": None, "action_xy": None,  "scroll_offset": 903, "content_y": 1281, "crop": "open_verify/daytask_entries/23_神界中枢.png"},
]
# 活动福利内部 tagLayer 子节点运行时名（只读探查所得）
ACTIVITY_TAGLAYER_NAMES = ["POSEIDON_PAVILION", "moneyTree", "QUICK_FIGHT", "signIn", "SOULMASTER_NOTE1", "activateCode"]
# DayTaskPanel 内部 tagLayer 子节点名：「每日必做」二级标签（会横向滚动居中，优先模板）
DAILY_SUBTABS = ["魂师补贴", "摇钱树", "特训", "签到", "成就任务", "邀请码"]
# 资源找回面板（X5_Recover）内「找回」按钮会消耗活跃值，坐标/确认流程未验证，不写入坐标常量

# ── 候选任务（按 pic 模板名排序；顺序/层级待真实界面微调）──
TASK_CANDIDATES = [
    {"name": "签到",     "steps": ["签到", "领取", "点击返回"]},
    {"name": "邮件",     "steps": ["邮件", "一键领取", "关闭弹窗"]},
    {"name": "摇钱树",   "steps": ["摇钱树", "免费招财", "关闭弹窗"]},
    {"name": "特训",     "steps": ["特训", "免费特训", "关闭弹窗"]},
    {"name": "拟态领取", "steps": ["拟态领取", "领取", "点击返回"]},
    {"name": "宗门",     "steps": ["宗门", "宗门宝库", "全部领取", "点击返回"]},
    {"name": "学院试炼", "steps": ["学院试炼（文字）", "前往（学院）", "挑战（学院）", "确认（学院）", "点击返回"]},
    {"name": "魂兽森林", "steps": ["魂兽森林", "挑战（魂兽森林备用）", "点击返回"]},
    {"name": "斗魂场",   "steps": ["斗魂场", "匹配对手", "确认（斗魂场）", "点击返回"]},
    {"name": "杀戮之都", "steps": ["杀戮之都", "单人进入", "挑战（杀戮之都）", "确认（杀戮之都）", "点击返回"]},
    {"name": "海神九考", "steps": ["海神九考", "前往（海神九考）", "确定（海神）", "退出（海神）"]},
    {"name": "分解",     "steps": ["背包", "分解", "批量分解", "相同魂环保留一个", "确认分解", "点击返回"]},
    {"name": "魂环强化", "steps": ["魂环背包", "魂环强化", "强化10次", "点击返回"]},
]


def _mk(tpl):
    return {"op": "click", "template": tpl, "retries": 2, "thresh": 0.7, "after": 700}


def build_daily_steps(names=None):
    """assembling: 入口 + 打开面板 + 选中任务（默认全部）+ 每任务后关弹窗。"""
    chosen = TASK_CANDIDATES
    if names:
        chosen = [t for t in TASK_CANDIDATES if t["name"] in names]
    steps = list(ENTRY) + list(OPEN_DAILY)
    for t in chosen:
        for s in t["steps"]:
            steps.append(s if isinstance(s, dict) else _mk(s))
        steps.append({"op": "click", "template": "关闭弹窗", "retries": 1, "thresh": 0.7, "after": 400})
    steps += list(CLOSE_DAILY)
    return steps


# 默认只跑前三个较稳的任务，避免误点；要全部用 --tasks all
DAILY_STEPS = build_daily_steps(["签到", "邮件", "摇钱树"])


# ══════════════════════════════════════════════════════════════════
# 免费日常（2026-12-17 依据 6 张实录校准；⚠️ 未跑通全链路，需本机验证）
# 原则：只点「免费/领取/找回」，绝不点 20 钻的 特训/招财进宝（除非显式开启）。
# ══════════════════════════════════════════════════════════════════

# 主界面免费领取：关活跃礼盒弹窗 → 内部一键/领取 → 返回
# （原「拟态领取」模板 0.80 实为金币堆误配，已移除点击，避免误点）
MAIN_FREE = [
    {"op": "click", "template": "关闭弹窗", "thresh": 0.70, "retries": 2, "after": 600, "required": False},
    {"op": "click", "template": "一键领取", "thresh": 0.72, "retries": 2, "after": 800, "required": False},
    {"op": "click", "template": "领取",   "thresh": 0.72, "retries": 2, "after": 800, "required": False},
    {"op": "click", "template": "点击返回", "thresh": 0.65, "retries": 2, "after": 900, "required": False},
    {"op": "click", "template": "返回",   "thresh": 0.70, "retries": 2, "after": 900, "required": False},
]


def resource_reclaim_steps():
    """资源找回完整导航（仅导航，绝不点「找回」）。

    实测已验证（open_verify/continue_verify/）：

    1. 主界面点 (16,150)（避让 7tu7tu #vspBox (0,155.7,30,28)，原中心 (16,163) 被遮挡）
       → 打开 X5_DayTaskPanel（6/6 次成功）；
    2. 点底部「资源找回」模板 0.991~1.000 @(176,467) → 打开 X5_Recover；
    3. 点「返回」0.910 @(31,460) → 关闭 X5_Recover/DayTaskPanel 回主界面。

    未验证（故不写入步骤）：X5_Recover 内「找回」按钮坐标/确认流程（消耗活跃值，
    只读原则禁止点击）。若被踢号出现 X5_CueBox 重登录提示，调用
    dismiss_relogin_cuebox() 点确定后页面会重载回扫码登录页，需重新走 ENTRY。
    """
    return [
        {"op": "click_xy", "x": DAYTASK_ENTRY_POINT[0], "y": DAYTASK_ENTRY_POINT[1], "after": 2200},
        {"op": "click", "template": "资源找回", "thresh": 0.85, "retries": 2, "after": 2400, "required": True},
        {"op": "click", "template": "返回", "thresh": 0.70, "retries": 2, "after": 1200, "required": False},
    ]


def daily_free_steps():
    """主界面活动福利 →(可横向滚动的活动子标签) 摇钱树(仅免费招财) → 关闭。
    跳过 特训/招财进宝(20钻)。
    注：实测「活动福利」打开的是活动子面板（内部 tagLayer: POSEIDON_PAVILION/moneyTree/
    QUICK_FIGHT/signIn/SOULMASTER_NOTE1/activateCode，可见 摇钱树/特训/签到 等，
    横向滚动后可见 特训/签到/成就任务/邀请码）；「每日必做」不在此面板。
    注：活动面板子标签点击已验证（摇钱树→X5_MoneyTree、特训→X5_QuickBattlePanel、
    签到→X5_SignView）；但 摇钱树页内实际显示「招财进宝」按钮，
    ⚠️ 「免费招财」按钮是否存在/命中以及领取点击本次只读验证未点、未验证。"""
    return [
        {"op": "click", "template": "活动福利", "thresh": 0.85, "retries": 3, "after": 1400, "required": True},
        {"op": "click", "template": "摇钱树",   "thresh": 0.80, "retries": 2, "after": 1000, "required": False},
        {"op": "click", "template": "免费招财", "thresh": 0.80, "retries": 2, "after": 900, "required": False},
        {"op": "click", "template": "关闭3",    "thresh": 0.80, "retries": 2, "after": 700, "required": False},
    ]


def build_free_daily():
    """免费日常：入口 + 主界面拟态领取 + 活动面板免费项（摇钱树免费招财）。
    资源找回入口已定位到 DayTaskPanel，但「找回」会消耗活跃值；只保留导航占位
    resource_reclaim_steps()，默认不纳入。"""
    return list(ENTRY) + list(MAIN_FREE) + daily_free_steps()