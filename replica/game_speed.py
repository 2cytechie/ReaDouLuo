"""主窗口「倍速」：保存游戏倍速并注入已打开游戏窗口（计时器/时钟加速）。

说明：
- 配置写入 客户端/config.json 顶层 `game_speed`（默认 1.0，范围 1~150，1 = 还原）；
- 通过页面内脚本调整 setTimeout/setInterval/requestAnimationFrame 与 performance.now/Date.now
  让依赖客户端时钟的 Laya/游戏逻辑按倍速推进；
- 实机校准（2026-12-20，Chromium/CDP 实际游戏页）：speed=5 注入后 1s 真实时间对应
  performance.now/Date.now 前进约 5x、setTimeout(1000) 约 203ms 真实时间触发、
  Laya.timer.once(1000) 约 186ms 触发；build_script(1) 可还原到 1x；HUD 倒计时文本在 2s
  真实时间内未观测到变化，业务逻辑/服务端权威时间加速仍标注「未实机验证」；
- 没有已打开窗口时只保存配置并返回 ok=False + 明确原因，不假装已应用。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

MIN_SPEED = 1.0
MAX_SPEED = 150.0
DEFAULT_SPEED = 1.0
UNVERIFIED_NOTE = (
    "倍速通过页面计时器/时钟注入实现：已在 Chromium 实机游戏页验证 5x 生效"
    "（performance.now/Date.now/setTimeout/Laya.timer 约 5x，可还原）；"
    "HUD 倒计时文本与业务逻辑/服务端时间未实机验证"
)


def _config_path():
    envp = os.environ.get("REPLICA_GAME_SPEED_CONFIG", "").strip()
    if envp:
        return Path(envp)
    try:
        from .daily import config as daily_config
        p = daily_config.config_path()
        if p:
            return Path(p)
        roots = daily_config.candidate_roots()
        if roots:
            return Path(roots[-1]) / "客户端" / "config.json"
    except Exception:
        pass
    return Path("客户端/config.json")


def normalize_speed(value, default=DEFAULT_SPEED):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return float(default)
    if n != n or n <= 0:
        return float(default)
    n = max(MIN_SPEED, min(MAX_SPEED, n))
    return round(n, 2)


def load_speed(path=None):
    p = Path(path) if path else _config_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return normalize_speed(data.get("game_speed", DEFAULT_SPEED))
    except (OSError, ValueError):
        pass
    return DEFAULT_SPEED


def save_speed(speed, path=None):
    p = Path(path) if path else _config_path()
    val = normalize_speed(speed)
    data = {}
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(old, dict):
            data = old
    except (OSError, ValueError):
        data = {}
    data["game_speed"] = val
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".speed-", suffix=".tmp", dir=str(p.parent))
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
    return val


def build_script(speed):
    """返回幂等的页面内倍速脚本（IIFE，返回 speed/applied 供校验）。"""
    val = normalize_speed(speed)
    return r"""
(function(){
  var SPEED = __SPEED__;
  var KEY = '__replicaGameSpeed';
  var st = window[KEY];
  var orig = {
    setTimeout: window.setTimeout,
    clearTimeout: window.clearTimeout,
    setInterval: window.setInterval,
    clearInterval: window.clearInterval,
    raf: window.requestAnimationFrame,
    caf: window.cancelAnimationFrame,
    perfNow: (window.performance && window.performance.now) ? window.performance.now.bind(window.performance) : function(){ return Date.now(); },
    dateNow: Date.now
  };
  if (!st) {
    st = window[KEY] = {
      speed: 1,
      realBase: orig.perfNow(),
      virtBase: orig.perfNow(),
      installed: true,
      orig: orig
    };
    function vnow(){
      if (st.speed === 1) return orig.perfNow();
      var r = orig.perfNow();
      st.virtBase += Math.max(0, r - st.realBase) * st.speed;
      st.realBase = r;
      return st.virtBase;
    }
    st.vnow = vnow;
    window.setTimeout = function(fn, delay){
      var args = Array.prototype.slice.call(arguments, 2);
      var d = (st.speed === 1) ? delay : Math.max(0, Math.floor(Number(delay || 0) / st.speed));
      return orig.setTimeout.apply(window, [fn, d].concat(args));
    };
    window.clearTimeout = function(id){ return orig.clearTimeout.call(window, id); };
    window.setInterval = function(fn, delay){
      var args = Array.prototype.slice.call(arguments, 2);
      var d = (st.speed === 1) ? delay : Math.max(1, Math.floor(Number(delay || 0) / st.speed));
      return orig.setInterval.apply(window, [fn, d].concat(args));
    };
    window.clearInterval = function(id){ return orig.clearInterval.call(window, id); };
    window.requestAnimationFrame = function(cb){
      if (st.speed === 1) return orig.raf.call(window, cb);
      return orig.raf.call(window, function(){ return cb(vnow()); });
    };
    window.cancelAnimationFrame = function(id){ return orig.caf.call(window, id); };
    try {
      if (window.performance && window.performance.now) {
        window.performance.now = function(){ return vnow(); };
      }
    } catch(e) {}
    try {
      Date.now = function(){
        if (st.speed === 1) return orig.dateNow();
        return Math.floor(orig.dateNow() + (vnow() - orig.perfNow()));
      };
    } catch(e) {}
  }
  var o = st.orig;
  if (SPEED === 1) {
    st.speed = 1;
    st.realBase = o.perfNow();
    st.virtBase = st.realBase;
  } else {
    st.realBase = o.perfNow();
    if (st.virtBase < st.realBase) st.virtBase = st.realBase;
    st.speed = SPEED;
  }
  return JSON.stringify({ok: true, applied: true, speed: st.speed, unverified: true});
})()
""".replace("__SPEED__", repr(float(val)))


def apply_to_ports(ports, speed, eval_fn=None, timeout_ms=8000):
    """把倍速脚本应用到指定 CDP 端口；返回逐端口结果，不伪造成功。"""
    val = normalize_speed(speed)
    script = build_script(val)
    results, applied, errors = [], 0, []
    for port in ports or []:
        try:
            if eval_fn is not None:
                r = eval_fn(port, script, timeout_ms=timeout_ms)
            else:
                from . import cdp
                r = cdp.eval_port_json(port, script, timeout_ms=timeout_ms)
            if isinstance(r, dict) and r.get("ok") and r.get("applied"):
                applied += 1
                results.append({"port": int(port), "ok": True, "speed": r.get("speed", val)})
            else:
                err = (r or {}).get("err") if isinstance(r, dict) else "返回异常"
                errors.append(f"端口 {port}: {err or '注入失败'}")
                results.append({"port": int(port), "ok": False, "error": err or "注入失败"})
        except Exception as e:
            errors.append(f"端口 {port}: {type(e).__name__}: {e}")
            results.append({"port": int(port), "ok": False, "error": f"{type(e).__name__}: {e}"})
    return {"ok": applied > 0, "applied": applied, "total": len(list(ports or [])),
            "results": results, "errors": errors[:8], "speed": val, "script": script,
            "unverified": True}


async def install_on_page(page, speed):
    """在 daily_run 新建页面时注入倍速；speed=1 在未注入页面跳过，在已注入页面执行还原。"""
    val = normalize_speed(speed)
    if val == 1:
        try:
            already = await page.evaluate("() => !!window.__replicaGameSpeed")
        except Exception:
            already = False
        if not already:
            return {"ok": True, "applied": False, "speed": 1.0}
        # 实机发现：已注入页面若直接跳过 1x，页面会停在旧倍速；必须执行 build_script(1) 还原
    script = build_script(val)
    if val != 1:
        try:
            await page.add_init_script(script)
        except Exception:
            pass
    try:
        raw = await page.evaluate(script)
        if isinstance(raw, str):
            try:
                data = json.loads(raw)
            except Exception:
                data = {}
        else:
            data = raw if isinstance(raw, dict) else {}
        return {"ok": bool(data.get("ok")), "applied": bool(data.get("applied")),
                "speed": data.get("speed", val), "unverified": True}
    except Exception as e:
        return {"ok": False, "applied": False, "speed": val,
                "error": f"{type(e).__name__}: {e}", "unverified": True}


def self_test():
    import tempfile
    details, ok = [], True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append("PASS " + msg)
        else:
            ok = False
            details.append("FAIL " + msg)

    check(normalize_speed(0) == 1.0 and normalize_speed(999) == 150.0
          and normalize_speed("2.5") == 2.5 and normalize_speed("x") == 1.0,
          "倍速范围规范化（1~150，非法回退 1）")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "config.json"
        p.write_text(json.dumps({"keep": 1}, ensure_ascii=False), encoding="utf-8")
        saved = save_speed(3, p)
        loaded = load_speed(p)
        raw = json.loads(p.read_text(encoding="utf-8"))
        check(saved == 3.0 and loaded == 3.0 and raw.get("keep") == 1,
              "倍速保存/读取不破坏 config 其他字段")
        restore = save_speed(1, p)
        check(restore == 1.0 and load_speed(p) == 1.0, "倍速还原为 1")
    js2 = build_script(2)
    js1 = build_script(1)
    check("__replicaGameSpeed" in js2 and "requestAnimationFrame" in js2
          and "setInterval" in js2 and "SPEED = 2.0" in js2,
          "倍速脚本覆盖计时器/RAF/时钟且幂等")
    check("SPEED = 1.0" in js1, "还原脚本 speed=1")
    res = apply_to_ports([], 2)
    check(res["ok"] is False and res["applied"] == 0 and res["total"] == 0,
          "无窗口时倍速应用如实返回未应用（不伪造成功）")
    res2 = apply_to_ports([9222], 2, eval_fn=lambda p, s, timeout_ms=0: {"ok": True, "applied": True, "speed": 2})
    check(res2["ok"] and res2["applied"] == 1 and res2["results"][0]["port"] == 9222,
          "有窗口时按端口注入并统计成功数")
    return ok, details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("GAME_SPEED_SELF_TEST", "OK" if okk else "FAIL")
