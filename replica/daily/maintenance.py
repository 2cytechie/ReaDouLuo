"""服务器维护检测与有限重试。

- 识别维护弹窗：模板 `维护中`（从实拍维护弹窗文字裁出，阈值 0.80）或页面文本关键字；
- 检测到维护后绝不点击维护弹窗按钮，避免空转/误点；
- 有限重试：按间隔重新加载入口，超过 max_retries 后优雅退出并记录；
- 纯逻辑 `classify_maintenance` / `run_with_maintenance_retry` 支持离线测试，
  通过注入 `enter_once` / `detect_once` / `sleep_fn` 验证顺序与超限退出。
"""
import asyncio
import re

MAINTENANCE_TPL = "维护中"
MAINTENANCE_THRESH = 0.80
MAINTENANCE_KEYWORDS = ("维护中", "服务器维护", "停机维护", "系统维护", "maintenance")
MAINTENANCE_MAX_RETRIES = 3
MAINTENANCE_INTERVAL_S = 30.0


def classify_maintenance(tpl_hit=None, body_text=None, laya_ready=None):
    """纯逻辑：根据模板命中/页面文本/Laya 可用性判断是否维护中。

    仅凭 laya_ready=False 不判定维护（也可能加载中/登录页）。
    返回 {maintenance, method, reasons, score, xy, laya_ready, body_hit}
    """
    reasons = []
    method = None
    score = None
    xy = None
    if isinstance(tpl_hit, dict):
        method = "template"
        score = tpl_hit.get("score")
        xy = [tpl_hit.get("x", 0) + tpl_hit.get("w", 0) // 2,
              tpl_hit.get("y", 0) + tpl_hit.get("h", 0) // 2]
        reasons.append(f"模板「{MAINTENANCE_TPL}」score={score:.2f}" if isinstance(score, (int, float))
                       else f"模板「{MAINTENANCE_TPL}」命中")
    body_hit = None
    if body_text:
        norm = str(body_text).replace(" ", "")
        for kw in MAINTENANCE_KEYWORDS:
            if kw.lower() in norm.lower():
                body_hit = kw
                if method is None:
                    method = "dom"
                reasons.append(f"页面文本含「{kw}」")
                break
    return {
        "maintenance": bool(reasons),
        "method": method,
        "reasons": reasons,
        "score": score,
        "xy": xy,
        "laya_ready": laya_ready,
        "body_hit": body_hit,
    }


async def detect_maintenance(page, ts, shot=None, log=None):
    """运行时检测：模板 + DOM 文本 + Laya stage 可用性（只读，不点击）。"""
    from . import screen

    if shot is None:
        shot = await screen.capture(page)
    # 占位模板已清理：缺少真实「维护中」模板时禁用模板匹配分支（只读检测），仅保留 DOM 文本关键字
    tpl_available = bool(getattr(ts, "has", lambda _n: False)(MAINTENANCE_TPL))
    tpl_hit = ts.find(shot, MAINTENANCE_TPL, MAINTENANCE_THRESH) if tpl_available else None
    body = ""
    try:
        body = await page.inner_text("body")
    except Exception:
        body = ""
    laya_ready = None
    try:
        laya_ready = bool(await page.evaluate("() => !!(window.Laya && window.Laya.stage)"))
    except Exception:
        laya_ready = None
    res = classify_maintenance(tpl_hit=tpl_hit, body_text=body, laya_ready=laya_ready)
    res["template_available"] = tpl_available
    res["shot_xy"] = [tpl_hit["x"] + tpl_hit["w"] // 2, tpl_hit["y"] + tpl_hit["h"] // 2] if tpl_hit else None
    if res["maintenance"] and log:
        log(f"[maintenance] 检测到服务器维护：{'; '.join(res['reasons'])}"
            + (f" @{res['shot_xy']}" if res.get("shot_xy") else ""))
    return res


async def run_with_maintenance_retry(enter_once, detect_once, max_retries=MAINTENANCE_MAX_RETRIES,
                                     interval_s=MAINTENANCE_INTERVAL_S, sleep_fn=None, log=print,
                                     entry_retries=0, entry_retry_delay_s=0.0):
    """有限重试核心：每次尝试先 enter_once()，再 detect_once() 判断维护。

    - 维护中且未达上限：记录并等待 interval_s 后重试；
    - 维护中且达到上限：记录并优雅退出（返回 maintenance=True 且 ok=False）；
    - 检测到非维护但 enter_once 失败：`entry_retries` 次延时 `entry_retry_delay_s` 自动重试，
      仍失败则返回 ok=False（entry_retries=0 时保持旧行为不重试）；
    - enter_once 成功且非维护：返回 ok=True。
    不执行任何点击（点击逻辑由 enter_once 内部负责，且维护页应被提前识别）。
    """
    max_retries = max(1, int(max_retries))
    interval_s = max(0.0, float(interval_s))
    entry_retries = max(0, int(entry_retries))
    entry_retry_delay_s = max(0.0, float(entry_retry_delay_s))
    sleep = sleep_fn or asyncio.sleep
    last_det = None
    maint_attempt = 0
    fail_retries_used = 0
    total_attempts = 0
    while True:
        maint_attempt += 1
        total_attempts += 1
        if log:
            extra = f"（入口失败重试 {fail_retries_used}/{entry_retries}）" if fail_retries_used else ""
            log(f"[maintenance] 入口尝试 {maint_attempt}/{max_retries}{extra}")
        ok = bool(await enter_once())
        det = await detect_once() or {}
        last_det = det
        if det.get("maintenance"):
            if maint_attempt < max_retries:
                if log:
                    log(f"[maintenance] 第 {maint_attempt}/{max_retries} 次仍维护，{interval_s:g}s 后重试")
                await sleep(interval_s)
                continue
            if log:
                log(f"[maintenance] 重试 {max_retries} 次仍维护，优雅退出并记录")
            return {"ok": False, "maintenance": True, "attempts": maint_attempt,
                    "max_retries": max_retries, "total_attempts": total_attempts,
                    "failed_retries": fail_retries_used, "detection": det,
                    "reason": f"服务器维护中，重试 {max_retries} 次后仍失败"}
        if not ok:
            if fail_retries_used < entry_retries:
                fail_retries_used += 1
                if log:
                    log(f"[entry] 入口失败（非维护），{entry_retry_delay_s:g}s 后自动重试 "
                        f"{fail_retries_used}/{entry_retries}")
                await sleep(entry_retry_delay_s)
                maint_attempt -= 1  # 入口失败重试不占用维护重试预算
                continue
            reason = "入口流程失败（非维护）"
            if fail_retries_used:
                reason = f"入口流程失败（非维护，延时重试 {fail_retries_used} 次后仍失败）"
            return {"ok": False, "maintenance": False, "attempts": maint_attempt,
                    "max_retries": max_retries, "total_attempts": total_attempts,
                    "failed_retries": fail_retries_used, "detection": det,
                    "reason": reason}
        return {"ok": True, "maintenance": False, "attempts": maint_attempt,
                "max_retries": max_retries, "total_attempts": total_attempts,
                "failed_retries": fail_retries_used, "detection": det}


def self_test():
    """离线自检：维护分类与有限重试（异步核心用假回调，不联网）。"""
    details = []
    ok = True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append(msg)
        else:
            ok = False
            details.append("FAIL: " + msg)

    # 1) 模板命中判定维护
    c1 = classify_maintenance(tpl_hit={"score": 0.98, "x": 10, "y": 20, "w": 80, "h": 14},
                              body_text="", laya_ready=False)
    check(c1["maintenance"] and c1["method"] == "template", "模板命中判定维护")
    # 2) DOM 文本命中判定维护
    c2 = classify_maintenance(tpl_hit=None, body_text="唐门18632服维护中", laya_ready=False)
    check(c2["maintenance"] and c2["method"] == "dom", "DOM 文本含维护判定维护")
    # 3) 仅 laya=false 不误判维护
    c3 = classify_maintenance(tpl_hit=None, body_text="连点器", laya_ready=False)
    check(not c3["maintenance"], "仅 laya=false 不误判维护")
    # 4) 正常页面不误判
    c4 = classify_maintenance(tpl_hit=None, body_text="进入游戏 公告", laya_ready=True)
    check(not c4["maintenance"], "正常页面不误判维护")

    # 5) 有限重试：第1次维护，第2次成功
    calls = {"enter": 0, "sleep": 0}

    async def enter_ok_then():
        calls["enter"] += 1
        return True

    seen = {"n": 0}

    async def detect_maint_then_ok():
        seen["n"] += 1
        return {"maintenance": seen["n"] == 1}

    async def fake_sleep(_s):
        calls["sleep"] += 1

    r1 = asyncio.run(run_with_maintenance_retry(enter_ok_then, detect_maint_then_ok,
                                               max_retries=3, interval_s=0.01,
                                               sleep_fn=fake_sleep, log=lambda *a: None))
    check(r1["ok"] and not r1["maintenance"] and r1["attempts"] == 2 and calls["sleep"] == 1,
          "维护后第2次成功（重试1次）")

    # 6) 有限重试：持续维护到上限后优雅退出
    calls2 = {"enter": 0, "sleep": 0}

    async def enter_any():
        calls2["enter"] += 1
        return False

    async def detect_always_maint():
        return {"maintenance": True, "reasons": ["模板命中"]}

    async def fake_sleep2(_s):
        calls2["sleep"] += 1

    r2 = asyncio.run(run_with_maintenance_retry(enter_any, detect_always_maint,
                                               max_retries=3, interval_s=0.01,
                                               sleep_fn=fake_sleep2, log=lambda *a: None))
    check((not r2["ok"]) and r2["maintenance"] and r2["attempts"] == 3
          and calls2["enter"] == 3 and calls2["sleep"] == 2,
          "持续维护重试到上限后优雅退出（不空转）")

    # 7) 非维护入口失败不重试
    calls3 = {"enter": 0}

    async def enter_fail():
        calls3["enter"] += 1
        return False

    async def detect_no_maint():
        return {"maintenance": False}

    r3 = asyncio.run(run_with_maintenance_retry(enter_fail, detect_no_maint,
                                               max_retries=3, interval_s=0.01,
                                               sleep_fn=fake_sleep, log=lambda *a: None))
    check((not r3["ok"]) and (not r3["maintenance"]) and r3["attempts"] == 1
          and calls3["enter"] == 1,
          "非维护入口失败不重试")

    # 8) 入口失败自动延时重试 N 次：第 3 次成功
    calls4 = {"enter": 0, "sleep": []}

    async def enter_fail_fail_ok():
        calls4["enter"] += 1
        return calls4["enter"] >= 3

    async def sleep4(s):
        calls4["sleep"].append(s)

    r4 = asyncio.run(run_with_maintenance_retry(enter_fail_fail_ok, detect_no_maint,
                                               max_retries=3, interval_s=1.0, sleep_fn=sleep4,
                                               log=lambda *a: None,
                                               entry_retries=2, entry_retry_delay_s=2.5))
    check(r4["ok"] and calls4["enter"] == 3 and calls4["sleep"] == [2.5, 2.5]
          and r4["total_attempts"] == 3 and r4["failed_retries"] == 2 and r4["attempts"] == 1,
          "入口失败延时重试 2 次后第 3 次成功（延时/次数正确）")

    # 9) 入口持续失败：重试到上限后失败并返回明确原因
    calls5 = {"enter": 0, "sleep": 0}

    async def enter_always_fail():
        calls5["enter"] += 1
        return False

    async def sleep5(_s):
        calls5["sleep"] += 1

    r5 = asyncio.run(run_with_maintenance_retry(enter_always_fail, detect_no_maint,
                                               max_retries=3, interval_s=1.0, sleep_fn=sleep5,
                                               log=lambda *a: None,
                                               entry_retries=2, entry_retry_delay_s=0.01))
    check((not r5["ok"]) and (not r5["maintenance"]) and calls5["enter"] == 3
          and calls5["sleep"] == 2 and r5["failed_retries"] == 2
          and "延时重试 2 次" in r5["reason"],
          "入口持续失败重试到上限后退出并记录重试次数")
    return ok, details
