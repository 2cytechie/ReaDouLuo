"""时间窗口验证脚本：到点后各执行一次 --only 并留证。

窗口（与 combat_plan.TIME_WINDOWS 一致）：
  - college_trial（学院试炼）：18:30-24:00
  - killcity（杀戮之都）：20:00-21:00

用法（仓库根目录）：
  python -m replica.daily.window_verify college_trial --file 链接.txt
  python -m replica.daily.window_verify killcity --file 链接.txt
  python -m replica.daily.window_verify all --file 链接.txt --wait   # 到点自动执行
  python -m replica.daily.window_verify check                         # 只看窗口状态

窗口外只写 check_<step>.json 不执行；窗口内执行一次：
  python -m replica.cli daily --file <链接> --headless --daily-run --only <step> --out-dir <dir>
并保存 window_verify.json / cli_stdout.log；原 out_dir 内另有 summary.json/report.json/report.csv/daily_run.log。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from .combat_plan import time_window_state

STEP_TASK = {"college_trial": "学院试炼", "killcity": "杀戮之都"}
STEP_WINDOWS = {"college_trial": "18:30-24:00", "killcity": "20:00-21:00"}
STEPS = ("college_trial", "killcity")


def app_root():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def check_window(step, now=None):
    """返回 {step, task, window, in_window, now, reason}。"""
    if step not in STEP_TASK:
        raise ValueError(f"不支持的时间窗口步骤: {step}（仅支持 {','.join(STEPS)}）")
    now = now or datetime.now()
    st = time_window_state(STEP_TASK[step], now)
    return {
        "step": step,
        "task": STEP_TASK[step],
        "window": f"{st['start']}-{st['end']}",
        "in_window": bool(st["in_window"]),
        "now": st["now"],
        "reason": st["reason"],
    }


def build_cli_args(step, link_file, out_dir, python_exe=None):
    py = python_exe or sys.executable
    return [
        str(py), "-u", "-m", "replica.cli", "daily",
        "--file", str(link_file),
        "--headless", "--daily-run",
        "--only", step,
        "--out-dir", str(out_dir),
    ]


def _load_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_json(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _compact_summary(s):
    if not isinstance(s, dict):
        return None
    keys = ("ok", "dry_run", "steps_total", "steps_ok", "steps_failed", "failed_ids",
            "steps_already_done", "status_counts", "elapsed_s", "selected")
    return {k: s[k] for k in keys if k in s}


def _rel(path, root):
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except Exception:
        return str(path)


def run_step(step, link_file=None, out_root=None, now=None, log=print, runner=None, timeout_s=3600):
    """检查窗口；窗口内执行一次 --only 并写证据，窗口外只写 check 记录不执行。"""
    root = Path(out_root) if out_root else (app_root() / "open_verify" / "window_verify")
    root.mkdir(parents=True, exist_ok=True)
    win = check_window(step, now)
    now = now or datetime.now()
    record = {
        "step": step,
        "task": win["task"],
        "window": win["window"],
        "checked_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "now": win["now"],
        "in_window": win["in_window"],
    }
    if not win["in_window"]:
        record.update({
            "ok": True, "ran": False, "status": "outside_window",
            "message": f"当前 {win['now']} 不在 {win['window']} 内，未执行；到点后重新运行本脚本",
        })
        p = root / f"check_{step}.json"
        _write_json(p, record)
        if log:
            log(f"[window_verify] {record['message']}（记录: {p}）")
        return record

    link = Path(link_file) if link_file else (app_root() / "链接.txt")
    if not link.exists():
        record.update({"ok": False, "ran": False, "status": "missing_links",
                       "message": f"链接文件不存在: {link}"})
        _write_json(root / f"check_{step}.json", record)
        if log:
            log("[window_verify] " + record["message"])
        return record

    ts = now.strftime("%Y%m%d_%H%M%S")
    out_dir = root / f"{step}_{ts}"
    n = 2
    while out_dir.exists():
        out_dir = root / f"{step}_{ts}_{n}"
        n += 1
    out_dir.mkdir(parents=True, exist_ok=True)
    args = build_cli_args(step, link, out_dir)
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(app_root()) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    if log:
        log(f"[window_verify] {step} 在窗口 {win['window']} 内，执行 --only {step} -> {out_dir}")
    t0 = time.time()
    timed_out = False
    if runner is not None:
        res = runner(args, env)
        rc = int(getattr(res, "returncode", 0))
        stdout = getattr(res, "stdout", "") or ""
        stderr = getattr(res, "stderr", "") or ""
    else:
        try:
            p = subprocess.run(args, cwd=str(app_root()), env=env, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=timeout_s)
            rc, stdout, stderr = p.returncode, p.stdout or "", p.stderr or ""
        except subprocess.TimeoutExpired as e:
            timed_out = True
            rc = -1
            stdout = (e.stdout or "") if isinstance(e.stdout, str) else ""
            stderr = f"子进程超时（{timeout_s}s）已终止"
    elapsed = round(time.time() - t0, 2)
    (out_dir / "cli_stdout.log").write_text(stdout + ("\n--- STDERR ---\n" + stderr if stderr else ""),
                                            encoding="utf-8")
    summary = _load_json(out_dir / "summary.json")
    steps = (summary or {}).get("steps") or []
    step_res = next((s for s in steps if isinstance(s, dict) and s.get("id") == step), None)
    ok_all = bool(rc == 0 and isinstance(summary, dict) and summary.get("ok"))
    record.update({
        "ok": ok_all,
        "ran": True,
        "status": "ran_timeout" if timed_out else ("ran_ok" if ok_all else "ran_failed"),
        "message": (f"子进程超时（{timeout_s}s）已终止" if timed_out else ""),
        "started_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_s": elapsed,
        "exit_code": rc,
        "out_dir": _rel(out_dir, root),
        "summary": _compact_summary(summary),
        "step_result": ({
            "id": step_res.get("id"), "ok": step_res.get("ok"),
            "status": step_res.get("status"), "elapsed_s": step_res.get("elapsed_s"),
            "reason": step_res.get("reason", ""),
        } if step_res else None),
    })
    _write_json(out_dir / "window_verify.json", record)
    _write_json(root / f"last_{step}.json", record)
    if log:
        sr = record.get("step_result") or {}
        log(f"[window_verify] {step} 完成 ok={ok_all} status={sr.get('status')} elapsed={elapsed}s out={out_dir}")
    return record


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

    c1 = check_window("college_trial", datetime(2026, 12, 18, 18, 29))
    c2 = check_window("college_trial", datetime(2026, 12, 18, 18, 30))
    c3 = check_window("college_trial", datetime(2026, 12, 18, 23, 59))
    c4 = check_window("college_trial", datetime(2026, 12, 19, 0, 0))
    check((not c1["in_window"]) and c2["in_window"] and c3["in_window"] and (not c4["in_window"]),
          "学院试炼窗口：18:29 外 / 18:30 内 / 23:59 内 / 00:00 外")
    k1 = check_window("killcity", datetime(2026, 12, 18, 19, 59))
    k2 = check_window("killcity", datetime(2026, 12, 18, 20, 0))
    k3 = check_window("killcity", datetime(2026, 12, 18, 20, 59))
    k4 = check_window("killcity", datetime(2026, 12, 18, 21, 0))
    check((not k1["in_window"]) and k2["in_window"] and k3["in_window"] and (not k4["in_window"]),
          "杀戮之都窗口：19:59 外 / 20:00 内 / 20:59 内 / 21:00 外")
    args = build_cli_args("college_trial", "links.txt", "out/x")
    check(all(x in args for x in ("replica.cli", "daily", "--only", "college_trial", "--out-dir"))
          and args[args.index("--only") + 1] == "college_trial",
          "CLI 参数构造包含 --only <step> 与 --out-dir")
    try:
        check_window("arena", datetime(2026, 12, 18, 20, 0))
        check(False, "不支持的步骤应报错")
    except ValueError:
        check(True, "不支持的步骤报错")
    import tempfile

    class _R:
        returncode = 0
        stdout = "ok"
        stderr = ""

    with tempfile.TemporaryDirectory() as td:
        r = run_step("killcity", link_file=None, out_root=td, now=datetime(2026, 12, 18, 13, 0),
                     log=lambda *a: None)
        rec = _load_json(Path(td) / "check_killcity.json") or {}
        check(r.get("ran") is False and r.get("status") == "outside_window"
              and rec.get("status") == "outside_window",
              "窗口外只写 check 记录、不执行")
        links = Path(td) / "links.txt"
        links.write_text("https://example.invalid/\n", encoding="utf-8")
        called = []

        def fake_runner(args, env):
            called.append(args)
            od = Path(args[args.index("--out-dir") + 1])
            od.mkdir(parents=True, exist_ok=True)
            (od / "summary.json").write_text(json.dumps({
                "ok": True, "steps_total": 1, "steps_ok": 1, "steps_failed": 0,
                "failed_ids": [], "status_counts": {"success": 1}, "elapsed_s": 1.0,
                "steps": [{"id": "killcity", "ok": True, "status": "success",
                           "elapsed_s": 1.0, "reason": "ok"}],
            }, ensure_ascii=False), encoding="utf-8")
            return _R()

        r2 = run_step("killcity", link_file=str(links), out_root=td,
                      now=datetime(2026, 12, 18, 20, 5), log=lambda *a: None, runner=fake_runner)
        check(len(called) == 1 and r2.get("ran") and r2.get("ok")
              and (r2.get("step_result") or {}).get("status") == "success"
              and (Path(td) / "last_killcity.json").is_file(),
              "窗口内执行一次（--only）并写 window_verify/last 证据")
        r3 = run_step("college_trial", link_file=str(links), out_root=td,
                      now=datetime(2026, 12, 18, 18, 31), log=lambda *a: None, runner=fake_runner)
        check(len(called) == 2 and r3.get("ran") and r3.get("ok"),
              "学院试炼窗口内同样执行一次并留证")
    return ok, details


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m replica.daily.window_verify",
                                 description="时间窗口验证：到点后 --only 执行 college_trial / killcity 并留证")
    ap.add_argument("step", nargs="?", default="check",
                    choices=["check", "all"] + list(STEPS))
    ap.add_argument("--file", default=None, help="链接文件（默认应用根/链接.txt）")
    ap.add_argument("--out-root", default=None, help="证据根目录（默认 open_verify/window_verify）")
    ap.add_argument("--now", default=None, help="覆盖当前时间（YYYY-MM-DD HH:MM，离线验证用）")
    ap.add_argument("--wait", action="store_true", help="窗口外等待到点后自动执行（每 15s 检查）")
    ap.add_argument("--poll", type=float, default=15.0, help="--wait 轮询秒数（默认 15）")
    ap.add_argument("--json", action="store_true", help="仅输出 JSON")
    a = ap.parse_args(argv)
    if a.now:
        try:
            now = datetime.strptime(a.now, "%Y-%m-%d %H:%M")
        except ValueError:
            ap.error("--now 格式应为 YYYY-MM-DD HH:MM")
    else:
        now = datetime.now()
    log = (lambda *x: None) if a.json else (lambda *x: print(*x, flush=True))

    def _emit(rec):
        if a.json:
            print(json.dumps(rec, ensure_ascii=False))

    if a.step == "check":
        out = [check_window(s, now) for s in STEPS]
        if a.json:
            print(json.dumps(out, ensure_ascii=False, indent=1))
        else:
            for x in out:
                print(f"{x['step']:14} 窗口 {x['window']:12} 当前 {x['now']} -> "
                      f"{'在窗口内' if x['in_window'] else '窗口外'}")
        return 0
    targets = list(STEPS) if a.step == "all" else [a.step]
    overall = True
    for step in targets:
        while True:
            win = check_window(step, now if a.now else None)
            if win["in_window"] or not a.wait:
                break
            if not a.json:
                print(f"[window_verify] 等待 {step} 窗口 {win['window']}（当前 {datetime.now().strftime('%H:%M')}）...",
                      flush=True)
            time.sleep(max(1.0, float(a.poll)))
        rec = run_step(step, link_file=a.file, out_root=a.out_root,
                       now=now if a.now else None, log=log)
        _emit(rec)
        if rec.get("ran") and not rec.get("ok"):
            overall = False
        if rec.get("ran") is False and rec.get("status") == "missing_links":
            overall = False
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
