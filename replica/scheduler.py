"""定时运行调度器：每日固定时间（可多个）自动跑日常；配置持久化 + 下次运行计算 +
Windows 任务计划（schtasks）命令生成。纯标准库，离线自检不启动浏览器。

设计：
- 配置文件 `schedule.json`（应用根目录，.gitignore 忽略；不含任何链接/token）；
- 进程内调度器 `SchedulerService` 由 GUI 控制台持有：到达配置时间且无运行中任务时触发一次，
  同一分钟只触发一次；触发结果写 `open_verify/scheduled/scheduler.log` 与 `last_run.json`；
- 也可用 `python -m replica.scheduler schtasks --execute`（Windows）注册系统任务计划，
  调用根目录 `run_scheduled.bat` 无人值守执行并写入日志与汇总。
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

DEFAULT_TIMES = ["08:00"]
MAX_LOG_TAIL = 30
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_SECRET_RE = re.compile(r"((?:token|access_token|sign|auth|password|pwd)=)[^&\s\"'<>]+", re.I)

DEFAULT_CONFIG = {
    "enabled": False,
    "times": list(DEFAULT_TIMES),
    "stop_time": "",
    "mode": "real",
    "order": None,
    "headless": False,
    "channel": "",
    "account_switch": True,
    "step_interval_s": 0.0,
    "entry_retries": 2,
    "entry_retry_delay_s": 5.0,
}


def app_root():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def default_config_path(root=None):
    return (Path(root) if root else app_root()) / "schedule.json"


def mask_secrets(text):
    return _SECRET_RE.sub(r"\1<redacted>", str(text))


def normalize_times(times):
    """接受列表或逗号/分号/空白分隔字符串，返回去重排序后的 HH:MM 列表；非法值报错。"""
    if times is None:
        raw = []
    elif isinstance(times, str):
        raw = [x for x in re.split(r"[,，;；\s]+", times.strip()) if x]
    elif isinstance(times, (list, tuple)):
        raw = []
        for x in times:
            raw.extend([y for y in re.split(r"[,，;；\s]+", str(x).strip()) if y])
    else:
        raise ValueError("times 必须是字符串或列表")
    out = []
    bad = []
    for item in raw:
        s = item.strip()
        m = _TIME_RE.match(s)
        if not m:
            bad.append(item)
            continue
        out.append(f"{int(m.group(1)):02d}:{m.group(2)}")
    if bad:
        raise ValueError(f"时间格式非法（需 HH:MM，00:00-23:59）: {','.join(bad)}")
    return sorted(set(out))


def validate_schedule(data):
    """校验并归一化调度配置，返回新 dict（不修改入参）；非法抛 ValueError。"""
    if not isinstance(data, dict):
        raise ValueError("配置必须是 JSON 对象")
    base = copy.deepcopy(DEFAULT_CONFIG)
    out = {}
    out["enabled"] = bool(data.get("enabled", base["enabled"]))
    try:
        times = normalize_times(data.get("times", base["times"]))
    except ValueError:
        raise
    if out["enabled"] and not times:
        raise ValueError("开启定时运行时至少需要一个时间点（如 08:00）")
    out["times"] = times if times else list(DEFAULT_TIMES)
    stop_raw = str(data.get("stop_time") or "").strip()
    if stop_raw:
        stop_ts = normalize_times(stop_raw)
        if len(stop_ts) > 1:
            raise ValueError("stop_time 只能填一个时间点（HH:MM）")
        out["stop_time"] = stop_ts[0]
    else:
        out["stop_time"] = ""
    mode = data.get("mode", base["mode"])
    if mode not in ("real", "dry_run"):
        raise ValueError("mode 必须是 real 或 dry_run")
    out["mode"] = mode
    order = data.get("order", base["order"])
    if order is not None:
        if not isinstance(order, (list, tuple)):
            raise ValueError("order 必须是步骤 id 列表或 null")
        order = [str(x).strip() for x in order if str(x).strip()]
        if not order:
            order = None
    out["order"] = order
    out["headless"] = bool(data.get("headless", base["headless"]))
    channel = data.get("channel", base["channel"]) or ""
    if channel in ("chromium", "bundled"):
        channel = ""
    if channel not in ("", "chrome"):
        raise ValueError("channel 仅支持留空或 chrome")
    out["channel"] = channel
    out["account_switch"] = bool(data.get("account_switch", base["account_switch"]))
    try:
        step_interval = float(data.get("step_interval_s", base["step_interval_s"]))
    except (TypeError, ValueError):
        raise ValueError("step_interval_s 必须是数字")
    if step_interval < 0 or step_interval > 3600:
        raise ValueError("step_interval_s 需在 0~3600 秒之间")
    out["step_interval_s"] = round(step_interval, 2)
    try:
        entry_retries = int(data.get("entry_retries", base["entry_retries"]))
    except (TypeError, ValueError):
        raise ValueError("entry_retries 必须是整数")
    if entry_retries < 0 or entry_retries > 10:
        raise ValueError("entry_retries 需在 0~10 之间")
    out["entry_retries"] = entry_retries
    try:
        delay = float(data.get("entry_retry_delay_s", base["entry_retry_delay_s"]))
    except (TypeError, ValueError):
        raise ValueError("entry_retry_delay_s 必须是数字")
    if delay < 0 or delay > 600:
        raise ValueError("entry_retry_delay_s 需在 0~600 秒之间")
    out["entry_retry_delay_s"] = round(delay, 2)
    return out


def load_schedule(path=None):
    """读取 schedule.json；缺失/损坏时回退默认值（不抛异常）。"""
    p = Path(path) if path else default_config_path()
    raw = {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    try:
        return validate_schedule(raw if isinstance(raw, dict) else {})
    except ValueError:
        base = copy.deepcopy(DEFAULT_CONFIG)
        base["enabled"] = False
        return base


def save_schedule(path, data):
    """校验后原子写入 schedule.json（UTF-8，不含任何链接/token）。"""
    cfg = validate_schedule(data)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    return cfg


def next_runs(times, now=None, count=5):
    """返回从 now 之后最近的 count 个运行时间点（跨天），由近到远。"""
    ts = normalize_times(times)
    if not ts or count <= 0:
        return []
    now = now or datetime.now()
    out = []
    for day in range(0, 3):
        base = (now + timedelta(days=day)).replace(second=0, microsecond=0)
        for t in ts:
            hh, mm = int(t[:2]), int(t[3:])
            dt = base.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if dt <= now:
                continue
            out.append({
                "at": dt.strftime("%Y-%m-%d %H:%M"),
                "time": t,
                "in_s": int((dt - now).total_seconds()),
            })
            if len(out) >= count:
                return out
    return out


def due_slot(times, now, last_slot=None):
    """当前分钟命中配置时间且未触发过时返回 'YYYY-MM-DD HH:MM'，否则 None。"""
    now = now or datetime.now()
    hm = now.strftime("%H:%M")
    try:
        ts = normalize_times(times)
    except ValueError:
        return None
    if hm not in ts:
        return None
    slot = now.strftime("%Y-%m-%d %H:%M")
    return None if slot == last_slot else slot


def scheduler_log_path(root_or_log_dir):
    p = Path(root_or_log_dir)
    if p.name == "scheduled" and p.parent.name == "open_verify":
        return p / "scheduler.log"
    return p / "open_verify" / "scheduled" / "scheduler.log"


def append_scheduler_log(log_dir, line):
    """追加一行到定时调度日志（自动脱敏 token/sign；失败不抛异常）。"""
    p = scheduler_log_path(log_dir)
    text = mask_secrets(str(line)).replace("\r", " ").replace("\n", " ")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
    except OSError:
        return None
    return p


def read_log_tail(log_dir, limit=MAX_LOG_TAIL):
    p = scheduler_log_path(log_dir)
    try:
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    return lines[-max(1, int(limit)):]


def task_name_for(time_str):
    t = normalize_times([time_str])[0]
    return "ReaDouLuo_Daily_" + t.replace(":", "")


def schtasks_create_args(time_str, run_bat):
    t = normalize_times([time_str])[0]
    bat = str(Path(run_bat).resolve())
    return ["schtasks", "/Create", "/TN", task_name_for(t), "/SC", "DAILY",
            "/ST", t, "/TR", f'"{bat}"', "/RL", "LIMITED", "/F"]


def schtasks_remove_args(time_str):
    t = normalize_times([time_str])[0]
    return ["schtasks", "/Delete", "/TN", task_name_for(t), "/F"]


def _quote_arg(a):
    s = str(a)
    if not s or any(ch in s for ch in ' \t"'):
        return '"' + s.replace('"', '\\"') + '"'
    return s


def format_command(args):
    return " ".join(_quote_arg(a) for a in args)


def build_schtasks_plan(times, run_bat, remove=False):
    """生成 Windows 任务计划命令列表（每个时间点一个每日任务）。"""
    ts = normalize_times(times)
    if not ts:
        raise ValueError("至少需要一个时间点")
    plan = []
    for t in ts:
        create_args = schtasks_create_args(t, run_bat) if run_bat else None
        remove_args = schtasks_remove_args(t)
        plan.append({
            "time": t,
            "task_name": task_name_for(t),
            "create_args": create_args,
            "create": format_command(create_args) if create_args else "",
            "remove_args": remove_args,
            "remove": format_command(remove_args),
        })
    return plan


class SchedulerService:
    """进程内定时调度服务：后台线程按分钟轮询，到期调用 trigger(cfg, slot)。

    trigger 返回值应为 dict（如 {"ok": True, "job_id": ...} 或 {"ok": False, "error": ...}）。
    可用 now_fn 注入时间、手动调用 tick() 做离线验证（不依赖真实时钟/线程）。
    """

    def __init__(self, config_path, trigger, log_dir=None, poll_interval=5.0, now_fn=None,
                 stop_trigger=None):
        self.config_path = Path(config_path)
        self.log_dir = Path(log_dir) if log_dir else self.config_path.parent
        self.trigger = trigger
        self.stop_trigger = stop_trigger
        self.poll_interval = max(0.2, float(poll_interval))
        self._now = now_fn or datetime.now
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self.config = load_schedule(self.config_path)
        self.last_slot = None
        self.last_stop_slot = None
        self.last_triggered_at = None
        self.last_stopped_at = None
        self.last_job_id = None
        self.last_result = None
        self.last_stop_result = None
        self.last_error = ""
        self.trigger_count = 0
        self.stop_count = 0

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="replica-scheduler", daemon=True)
            self._thread.start()

    def stop(self):
        with self._lock:
            self._stop.set()
            t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
        with self._lock:
            if self._thread is t and (t is None or not t.is_alive()):
                self._thread = None

    def _loop(self):
        while not self._stop.wait(self.poll_interval):
            try:
                self.tick()
            except Exception as e:  # 调度线程不能因单次异常退出
                with self._lock:
                    self.last_error = mask_secrets(f"{type(e).__name__}: {e}")
                append_scheduler_log(self.log_dir, "[schedule] tick 异常: " + self.last_error)

    def get_config(self):
        with self._lock:
            return copy.deepcopy(self.config)

    def set_config(self, data):
        with self._lock:
            cfg = save_schedule(self.config_path, data)
            self.config = cfg
            self.last_slot = None if not cfg["enabled"] else self.last_slot
            self.last_stop_slot = None if not cfg["enabled"] else self.last_stop_slot
        append_scheduler_log(
            self.log_dir,
            f"[schedule] 配置已更新 enabled={cfg['enabled']} times={','.join(cfg['times'])} "
            f"stop_time={cfg.get('stop_time') or '-'} "
            f"mode={cfg['mode']} step_interval_s={cfg['step_interval_s']:g} "
            f"entry_retries={cfg['entry_retries']} entry_retry_delay_s={cfg['entry_retry_delay_s']:g}",
        )
        return cfg

    def tick(self, now=None):
        now = now or self._now()
        start_slot = stop_slot = None
        with self._lock:
            cfg = copy.deepcopy(self.config)
            if not cfg["enabled"]:
                return None
            start_slot = due_slot(cfg["times"], now, self.last_slot)
            if start_slot:
                self.last_slot = start_slot
            stop_time = cfg.get("stop_time") or ""
            if stop_time:
                stop_slot = due_slot([stop_time], now, self.last_stop_slot)
                if stop_slot:
                    self.last_stop_slot = stop_slot
        result = None
        if stop_slot:
            append_scheduler_log(self.log_dir, f"[schedule] 到达定时停止时间 {stop_slot}，触发停止")
            stop_result = None
            if self.stop_trigger is not None:
                try:
                    stop_result = self.stop_trigger(cfg, stop_slot)
                except Exception as e:
                    stop_result = {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")}
            else:
                stop_result = {"ok": False, "error": "未配置停止回调"}
            if not isinstance(stop_result, dict):
                stop_result = {"ok": bool(stop_result)}
            with self._lock:
                self.stop_count += 1
                self.last_stopped_at = now.strftime("%Y-%m-%d %H:%M:%S")
                self.last_stop_result = stop_result
                if not stop_result.get("ok"):
                    self.last_error = mask_secrets(stop_result.get("error") or stop_result.get("reason") or "停止失败")
            append_scheduler_log(
                self.log_dir,
                f"[schedule] 停止结果 ok={bool(stop_result.get('ok'))} "
                f"note={stop_result.get('error') or stop_result.get('reason') or stop_result.get('note') or ''}",
            )
            result = dict(stop_result)
            result.setdefault("stop_slot", stop_slot)
        if not start_slot:
            return result
        append_scheduler_log(self.log_dir, f"[schedule] 到达定时时间 {start_slot}，触发 {cfg['mode']} 运行")
        try:
            start_result = self.trigger(cfg, start_slot)
        except Exception as e:
            start_result = {"ok": False, "error": mask_secrets(f"{type(e).__name__}: {e}")}
        if not isinstance(start_result, dict):
            start_result = {"ok": bool(start_result)}
        with self._lock:
            self.trigger_count += 1
            self.last_triggered_at = now.strftime("%Y-%m-%d %H:%M:%S")
            self.last_result = start_result
            if start_result.get("ok"):
                self.last_job_id = start_result.get("job_id") or self.last_job_id
                self.last_error = ""
            else:
                self.last_error = mask_secrets(start_result.get("error") or start_result.get("reason") or "触发失败")
        append_scheduler_log(
            self.log_dir,
            f"[schedule] 触发结果 ok={bool(start_result.get('ok'))} job_id={start_result.get('job_id') or '-'} "
            f"note={start_result.get('error') or start_result.get('reason') or ''}",
        )
        if stop_slot and not start_result.get("ok") and result is not None and "stop_slot" in result:
            merged = dict(start_result)
            merged["stop_slot"] = stop_slot
            merged["stop_result"] = result
            return merged
        return start_result

    def status(self, now=None):
        now = now or self._now()
        with self._lock:
            cfg = copy.deepcopy(self.config)
            data = {
                "config": cfg,
                "running": bool(self._thread and self._thread.is_alive()),
                "enabled": cfg["enabled"],
                "stop_time": cfg.get("stop_time") or "",
                "next_runs": next_runs(cfg["times"], now=now, count=5) if cfg["enabled"] else [],
                "next_stop_runs": (next_runs([cfg["stop_time"]], now=now, count=3)
                                   if (cfg["enabled"] and cfg.get("stop_time")) else []),
                "last_slot": self.last_slot,
                "last_stop_slot": self.last_stop_slot,
                "last_triggered_at": self.last_triggered_at,
                "last_stopped_at": self.last_stopped_at,
                "last_job_id": self.last_job_id,
                "last_result": copy.deepcopy(self.last_result),
                "last_stop_result": copy.deepcopy(self.last_stop_result),
                "last_error": self.last_error,
                "trigger_count": self.trigger_count,
                "stop_count": self.stop_count,
                "config_path": str(self.config_path),
                "log_path": str(scheduler_log_path(self.log_dir)),
                "log_tail": read_log_tail(self.log_dir, 20),
            }
        return data


def _print_json(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m replica.scheduler",
                                 description="ReaDouLuo 定时运行配置 / Windows 任务计划生成")
    ap.add_argument("--config", default=None, help="schedule.json 路径（默认应用根目录）")
    sub = ap.add_subparsers(dest="cmd")

    p_status = sub.add_parser("status", help="查看当前定时配置/下次运行/日志尾部")
    p_status.add_argument("--now", default=None, help="覆盖当前时间（YYYY-MM-DD HH:MM，离线校验用）")

    p_set = sub.add_parser("set", help="修改并保存 schedule.json")
    p_set.add_argument("--enable", dest="enabled", action="store_true", default=None)
    p_set.add_argument("--disable", dest="enabled", action="store_false")
    p_set.add_argument("--times", default=None, help="逗号分隔的每日时间，如 08:00,20:30")
    p_set.add_argument("--stop-time", default=None, help="每日自动停止时间 HH:MM（留空清除）")
    p_set.add_argument("--mode", choices=["real", "dry_run"], default=None)
    p_set.add_argument("--step-interval", type=float, default=None)
    p_set.add_argument("--entry-retries", type=int, default=None)
    p_set.add_argument("--entry-retry-delay", type=float, default=None)
    p_set.add_argument("--channel", choices=["", "chrome"], default=None)
    p_set.add_argument("--no-account-switch", dest="account_switch", action="store_false", default=None)
    p_set.add_argument("--account-switch", dest="account_switch", action="store_true")

    p_task = sub.add_parser("schtasks", help="生成/注册 Windows 任务计划（schtasks）")
    p_task.add_argument("--times", default=None, help="覆盖配置的时间点（逗号分隔）")
    p_task.add_argument("--run-bat", default=None, help="要计划执行的 bat 路径（默认 <应用根>/run_scheduled.bat）")
    p_task.add_argument("--remove", action="store_true", help="生成/执行删除任务命令")
    p_task.add_argument("--execute", action="store_true", help="在当前 Windows 环境实际执行 schtasks")

    a = ap.parse_args(argv)
    cfg_path = Path(a.config) if a.config else default_config_path()
    cmd = a.cmd or "status"
    if cmd == "status":
        cfg = load_schedule(cfg_path)
        now = datetime.strptime(a.now, "%Y-%m-%d %H:%M") if a.now else datetime.now()
        _print_json({
            "config_path": str(cfg_path),
            "config": cfg,
            "next_runs": next_runs(cfg["times"], now=now, count=5) if cfg["enabled"] else [],
            "next_stop_runs": (next_runs([cfg["stop_time"]], now=now, count=3)
                               if (cfg["enabled"] and cfg.get("stop_time")) else []),
            "log_tail": read_log_tail(cfg_path.parent, 20),
        })
        return 0
    if cmd == "set":
        cfg = load_schedule(cfg_path)
        updates = {}
        attr_to_key = {
            "enabled": "enabled", "mode": "mode", "step_interval": "step_interval_s",
            "entry_retries": "entry_retries", "entry_retry_delay": "entry_retry_delay_s",
            "channel": "channel", "account_switch": "account_switch",
        }
        for attr, key in attr_to_key.items():
            val = getattr(a, attr, None)
            if val is not None:
                updates[key] = val
        if a.times is not None:
            updates["times"] = a.times
        if a.stop_time is not None:
            updates["stop_time"] = a.stop_time
        cfg.update(updates)
        try:
            saved = save_schedule(cfg_path, cfg)
        except ValueError as e:
            print(f"[错误] {e}", file=sys.stderr)
            return 2
        _print_json({"ok": True, "config_path": str(cfg_path), "config": saved})
        return 0
    if cmd == "schtasks":
        cfg = load_schedule(cfg_path)
        times = normalize_times(a.times) if a.times else cfg["times"]
        run_bat = Path(a.run_bat) if a.run_bat else (app_root() / "run_scheduled.bat")
        try:
            plan = build_schtasks_plan(times, run_bat, remove=a.remove)
        except ValueError as e:
            print(f"[错误] {e}", file=sys.stderr)
            return 2
        out = {"ok": True, "times": times, "run_bat": str(run_bat.resolve()),
               "remove": bool(a.remove), "commands": [p["remove"] if a.remove else p["create"] for p in plan]}
        if a.execute:
            if sys.platform != "win32":
                out.update({"ok": False, "executed": False,
                            "error": "schtasks 仅支持 Windows；已打印命令，请在 Windows 上执行"})
                _print_json(out)
                return 2
            import subprocess
            results = []
            for p in plan:
                args = p["remove_args"] if a.remove else p["create_args"]
                r = subprocess.run(args, capture_output=True, text=True)
                results.append({"task_name": p["task_name"], "rc": r.returncode,
                                "stdout": mask_secrets(r.stdout.strip()),
                                "stderr": mask_secrets(r.stderr.strip())})
            out["executed"] = True
            out["results"] = results
            out["ok"] = all(x["rc"] == 0 for x in results)
            _print_json(out)
            return 0 if out["ok"] else 1
        _print_json(out)
        return 0
    ap.print_help()
    return 1


# ────────────────────────── 离线自检 ──────────────────────────

def self_test():
    import tempfile

    details = []
    ok = True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append(msg)
        else:
            ok = False
            details.append("FAIL: " + msg)

    # 1) 时间格式归一化/排序/去重与非法拒绝
    check(normalize_times("20:30, 8:00, 08:00") == ["08:00", "20:30"],
          "时间解析支持多时间/补零/去重排序")
    try:
        normalize_times(["25:00"])
        check(False, "非法时间应报错")
    except ValueError:
        check(True, "非法时间（25:00）报错")
    try:
        normalize_times("ab:cd")
        check(False, "非法时间文本应报错")
    except ValueError:
        check(True, "非法时间文本报错")

    # 2) 配置校验
    v = validate_schedule({"enabled": True, "times": ["20:30", "08:00"], "mode": "dry_run",
                           "step_interval_s": 1.5, "entry_retries": 4, "entry_retry_delay_s": 2})
    check(v["enabled"] and v["times"] == ["08:00", "20:30"] and v["mode"] == "dry_run"
          and v["step_interval_s"] == 1.5 and v["entry_retries"] == 4,
          "配置校验归一化时间/间隔/入口重试")
    for bad, key in (
        ({"enabled": True, "times": []}, "开启但无时间"),
        ({"mode": "x"}, "非法 mode"),
        ({"step_interval_s": -1}, "负步骤间隔"),
        ({"entry_retries": 99}, "入口重试超上限"),
        ({"channel": "msedge"}, "非法 channel"),
    ):
        try:
            validate_schedule(bad)
            check(False, f"非法配置应报错: {key}")
        except ValueError:
            check(True, f"非法配置拒绝: {key}")

    # 3) 下次运行计算（跨天/多时间排序）
    base = datetime(2026, 12, 18, 23, 30, 0)
    nr = next_runs(["20:30", "08:00"], now=base, count=3)
    check([x["at"] for x in nr] == ["2026-12-19 08:00", "2026-12-19 20:30", "2026-12-20 08:00"],
          "多时间下次运行计算（跨天有序）")
    check([x["time"] for x in nr] == ["08:00", "20:30", "08:00"],
          "下次运行时间点正确")

    # 4) 同一分钟只触发一次
    t_hit = datetime(2026, 12, 18, 8, 0, 30)
    slot = due_slot(["08:00", "20:30"], t_hit, None)
    check(slot == "2026-12-18 08:00" and due_slot(["08:00", "20:30"], t_hit, slot) is None
          and due_slot(["08:00", "20:30"], datetime(2026, 12, 18, 8, 1, 0), slot) is None,
          "due_slot 命中分钟触发且同分钟不重复")
    check(due_slot(["08:00"], datetime(2026, 12, 18, 8, 0, 0), None) == "2026-12-18 08:00",
          "整点分钟边界可触发")

    # 5) 配置读写与缺失回退
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "schedule.json"
        check(load_schedule(p)["enabled"] is False and load_schedule(p)["times"] == ["08:00"],
              "配置缺失回退默认（关闭 + 08:00）")
        saved = save_schedule(p, {"enabled": True, "times": "20:00,7:30", "mode": "real"})
        loaded = load_schedule(p)
        check(loaded == saved and loaded["times"] == ["07:30", "20:00"] and loaded["enabled"],
              "schedule.json 保存/加载往返一致")
        raw = p.read_text(encoding="utf-8")
        check("token" not in raw.lower() and "http" not in raw.lower(),
              "schedule.json 仅含调度配置，不含链接/token")

    # 6) schtasks 命令生成/移除
    plan = build_schtasks_plan(["08:00", "20:30"], r"C:\Games\ReaDouLuo\run_scheduled.bat")
    check(len(plan) == 2 and plan[0]["task_name"] == "ReaDouLuo_Daily_0800"
          and plan[1]["task_name"] == "ReaDouLuo_Daily_2030",
          "schtasks 为每个时间生成独立任务名")
    check(all("/Create" in x["create"] and "/SC DAILY" in x["create"] and "/ST " in x["create"]
              and "run_scheduled.bat" in x["create"] and "/F" in x["create"] for x in plan),
          "schtasks /Create 每日任务命令包含 /SC DAILY /ST /TR /F")
    check(all("/Delete" in x["remove"] and "/TN ReaDouLuo_Daily_" in x["remove"]
              for x in plan),
          "schtasks 删除命令生成")
    try:
        build_schtasks_plan([], "x.bat")
        check(False, "空时间应报错")
    except ValueError:
        check(True, "schtasks 空时间报错")

    # 7) SchedulerService：关闭不触发、到点触发一次、同分钟去重、写日志
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "schedule.json"
        calls = []

        def trig(cfg, slot):
            calls.append((cfg["mode"], slot))
            return {"ok": True, "job_id": "job_1"}

        svc = SchedulerService(p, trig, log_dir=td, poll_interval=60)
        check(svc.tick(datetime(2026, 12, 18, 8, 0, 0)) is None and not calls,
              "调度服务关闭时不触发")
        svc.set_config({"enabled": True, "times": ["08:00", "20:30"], "mode": "dry_run"})
        r1 = svc.tick(datetime(2026, 12, 18, 8, 0, 5))
        r2 = svc.tick(datetime(2026, 12, 18, 8, 0, 40))
        r3 = svc.tick(datetime(2026, 12, 18, 20, 30, 0))
        check(r1 and r1.get("job_id") == "job_1" and r2 is None and r3 is not None
              and len(calls) == 2 and calls[0] == ("dry_run", "2026-12-18 08:00"),
              "调度服务到点触发一次且同分钟去重/多时间生效")
        st = svc.status(now=datetime(2026, 12, 18, 20, 31, 0))
        check(st["enabled"] and st["trigger_count"] == 2 and st["last_job_id"] == "job_1"
              and st["next_runs"] and st["next_runs"][0]["at"] == "2026-12-19 08:00",
              "调度状态含触发计数/上次任务/下次运行")
        tail = read_log_tail(td, 20)
        check(any("到达定时时间 2026-12-18 08:00" in x for x in tail)
              and any("触发结果 ok=True" in x for x in tail),
              "调度触发写入 scheduler.log")
        # 触发异常不抛出且记录错误
        svc2 = SchedulerService(Path(td) / "s2.json", lambda c, s: (_ for _ in ()).throw(RuntimeError("boom")),
                                log_dir=td, poll_interval=60)
        svc2.set_config({"enabled": True, "times": ["09:00"]})
        rr = svc2.tick(datetime(2026, 12, 18, 9, 0, 0))
        check(rr and rr.get("ok") is False and "boom" in (rr.get("error") or ""),
              "触发异常被捕获并记录")
        # 定时停止：stop_time 到点触发 stop_trigger 且同分钟只触发一次
        stops = []
        svc3 = SchedulerService(
            Path(td) / "s3.json", lambda c, s: {"ok": True}, log_dir=td, poll_interval=60,
            stop_trigger=lambda c, s: (stops.append(s) or {"ok": True, "note": "定时停止"}))
        vstop = validate_schedule({"enabled": True, "times": ["08:00"], "stop_time": "23:00"})
        check(vstop["stop_time"] == "23:00", "stop_time 校验保留 HH:MM")
        svc3.set_config({"enabled": True, "times": ["08:00"], "stop_time": "23:00"})
        rs1 = svc3.tick(datetime(2026, 12, 18, 23, 0, 10))
        rs2 = svc3.tick(datetime(2026, 12, 18, 23, 0, 40))
        st3 = svc3.status(now=datetime(2026, 12, 18, 23, 1, 0))
        check(rs1 and rs1.get("ok") and len(stops) == 1 and rs2 is None
              and st3["stop_count"] == 1 and st3["last_stop_slot"] == "2026-12-18 23:00"
              and st3["config"]["stop_time"] == "23:00",
              "定时停止到点触发一次、同分钟去重并写入状态")
        try:
            validate_schedule({"enabled": True, "times": ["08:00"], "stop_time": "23:00,00:00"})
            check(False, "多个 stop_time 应报错")
        except ValueError:
            check(True, "stop_time 只允许单个时间点")

    # 8) 日志脱敏
    with tempfile.TemporaryDirectory() as td:
        append_scheduler_log(td, "test https://x.invalid/?token=SECRET&sign=ABC")
        txt = scheduler_log_path(td).read_text(encoding="utf-8")
        check("SECRET" not in txt and "token=<redacted>" in txt and "sign=<redacted>" in txt,
              "调度日志脱敏 token/sign")
    return ok, details


if __name__ == "__main__":
    sys.exit(main())
