"""顶号（帐号已在其它地方登录）检测与可复用恢复流程。

流程：检测 X5_CueBox 顶号提示 → 点击「确定」→ 重新执行 ENTRY（等待主界面/清弹窗）
→ 返回给调用方继续原步骤。本模块只处理重登录提示与入口恢复，不点击任何游戏内消费按钮。
"""
import re
from pathlib import Path

from . import screen

RELOGIN_PATTERN = re.compile(r"帐号已在(其|其它|其他|另)地方登录|账号已在(其|其它|其他|另)地方登录")
RELOGIN_TEMPLATE = "重登录确定"
RELOGIN_TEMPLATE_THRESH = 0.80

JS_RELOGIN_CUEBOX = r"""() => { try {
  const L = window.Laya; if (!L || !L.stage) return {present: false, laya: false};
  const st = L.stage;
  const sx = 273 / (st.width || 576);
  const sy = 519 / (st.height || 1096);
  const effVis = (n) => { let a = n; while (a && a !== st) { try { if (a.visible === false) return false; } catch(e) {} a = a.parent; } return true; };
  const pt = (n) => { try { const p = n.localToGlobal(new L.Point((n.width||0)/2, (n.height||0)/2)); return [Math.round(p.x*sx), Math.round(p.y*sy)]; } catch(e) { return null; } };
  const seen = new Set(); let box = null;
  const find = (n, d) => { if (!n || seen.has(n) || d > 14 || box) return; seen.add(n);
    let v = true; try { if (n.visible === false) v = false; } catch(e) {}
    let uf = ''; try { uf = n._uiFileName || ''; } catch(e) {}
    if (v && uf === 'X5_CueBox' && effVis(n)) { box = n; return; }
    let ch = null; try { ch = n._childs || null; } catch(e) {}
    if (ch) for (const c of ch) find(c, d + 1);
  };
  find(st, 0);
  if (!box) return {present: false, laya: true};
  let joined = ''; let confirm = null;
  const seen2 = new Set();
  const walk = (n, d) => { if (!n || seen2.has(n) || d > 14) return; seen2.add(n);
    if (!effVis(n)) return;
    let t = ''; try { if (typeof n.text === 'string') t = n.text.trim(); } catch(e) {}
    if (t) joined += t + ' ';
    const nt = t.replace(/\s+/g, '');
    if (nt === '确定' || nt === '确认') {
      let a = n, k = 0, cn = null;
      while (a && k < 5 && a !== st) {
        let has = false; try { const ev = a._events; has = !!(ev && ev.click); } catch(e) {}
        if (has) { cn = a; break; }
        a = a.parent; k++;
      }
      if (cn) { const c = pt(cn); if (c) confirm = {x: c[0], y: c[1]}; }
    }
    let ch = null; try { ch = n._childs || null; } catch(e) {}
    if (ch) for (const c of ch) walk(c, d + 1);
  };
  walk(box, 0);
  const present = /帐号已在(其|其它|其他|另)地方登录|账号已在(其|其它|其他|另)地方登录/.test(joined);
  return {present: present, laya: true, text: joined.trim().slice(0, 120), confirm: confirm};
} catch(e) { return {present: false, err: String(e)}; } }"""


def is_relogin_text(text):
    return bool(RELOGIN_PATTERN.search(text or ""))


async def detect_relogin_cuebox(page):
    try:
        info = await page.evaluate(JS_RELOGIN_CUEBOX)
        if isinstance(info, dict):
            info["matched"] = bool(info.get("present") or is_relogin_text(info.get("text", "")))
            return info
    except Exception as e:
        return {"present": False, "laya": False, "err": str(e), "matched": False}
    return {"present": False, "laya": False, "matched": False}


async def recover_from_relogin(page, ts, relogin=None, log=print, out_dir=None,
                               max_popup_rounds=120, entry_url=None):
    """检测并恢复顶号提示；返回 dict(recovered, clicked, entry_ok, method, ...)。

    - relogin: 可传入 detect_relogin_cuebox() 的结果避免重复探测；
    - entry_url: 点击确定后若页面重载到登录/扫码页，用直连链接重新 goto 后再走 ENTRY；
    - 点击确定后执行既有 ENTRY（含维护检测、奖励弹窗清空、主界面就绪等待）；
    - 调用方拿到 recovered=True 后自行重新打开原面板（如斗魂场）并继续原步骤。
    """
    if relogin is None:
        relogin = await detect_relogin_cuebox(page)
    if not relogin.get("matched") and not relogin.get("present"):
        return {"recovered": False, "reason": "未检测到顶号提示", "relogin": relogin}

    log(f"[recovery] 检测到顶号提示: {relogin.get('text', '')!r}")
    method = "runtime"
    clicked = None
    confirm = relogin.get("confirm")
    if confirm:
        clicked = [int(confirm["x"]), int(confirm["y"])]
    else:
        # 占位模板已清理：缺少真实模板时禁用模板回退点击，仅允许运行时控件定位
        if not getattr(ts, "has", lambda _n: False)(RELOGIN_TEMPLATE):
            return {"recovered": False,
                    "reason": "顶号提示确定按钮不可定位（模板回退已禁用：缺少真实模板 重登录确定）",
                    "relogin": relogin}
        shot = await screen.capture(page)
        m = ts.find(shot, RELOGIN_TEMPLATE, RELOGIN_TEMPLATE_THRESH)
        if not m:
            return {"recovered": False, "reason": "顶号提示确定按钮不可定位", "relogin": relogin}
        clicked = [m["x"] + m["w"] // 2, m["y"] + m["h"] // 2]
        method = "template"

    if out_dir is not None:
        try:
            odir = Path(out_dir)
            im = await screen.capture(page)
            screen.save_image(str(odir / "recovery_cuebox.png"), im)
        except Exception:
            pass
    await page.mouse.click(clicked[0], clicked[1])
    log(f"[recovery] 点击顶号提示「确定」@({clicked[0]},{clicked[1]}) [{method}]")
    await page.wait_for_timeout(1800)
    if entry_url:
        try:
            log("[recovery] 重新加载直连链接进入 ENTRY")
            await page.goto(entry_url, wait_until="domcontentloaded", timeout=150000)
            await page.wait_for_timeout(800)
        except Exception as e:
            log(f"[recovery] 重新加载直连链接异常（继续尝试 ENTRY）: {type(e).__name__}")

    from .tasks import ENTRY, run_steps
    entry_ok = await run_steps(page, ts, ENTRY, log=log, max_popup_rounds=max_popup_rounds)
    log(f"[recovery] 重新 ENTRY 完成 ok={entry_ok}，可返回原步骤继续")
    if out_dir is not None:
        try:
            im = await screen.capture(page)
            screen.save_image(str(out_dir / "recovery_after_entry.png"), im)
        except Exception:
            pass
    return {"recovered": bool(entry_ok), "clicked": clicked, "method": method,
            "entry_ok": bool(entry_ok), "relogin_text": relogin.get("text", "")}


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

    check(is_relogin_text("帐号已在其它地方登录"), "识别「帐号已在其它地方登录」")
    check(is_relogin_text("账号已在其他地方登录"), "识别「账号已在其他地方登录」")
    check(not is_relogin_text("这个副本组队挑战会更轻松！"), "普通提示不误判为顶号")
    check("X5_CueBox" in JS_RELOGIN_CUEBOX and "确定" in JS_RELOGIN_CUEBOX,
          "恢复探测 JS 含 CueBox 与确定控件定位")
    check(callable(recover_from_relogin), "恢复流程函数可调用")
    return ok, details
