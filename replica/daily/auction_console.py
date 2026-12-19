"""中枢拍卖控制台引擎：6 窗口（默认 2×3）预热、倒计时待命、到点高频发送与统计。

对应原版 v2.7.0 规格要点（docs/14 §13、docs/13 §8.42）：
- 每窗口独立状态：等待中/预热中/倒计时/发送中/已停止/未校准只读/完成；
  逐窗统计发送次数、成交件数、轮次、最近结果与每档位统计，日志输出
  「发送 N 次、成交 N 件、共 N 轮」；
- 日志头「N 个窗口 × 1 个任务，并发数 X（物理核 Y）」，并发推荐值按物理核数计算
  （16 物理核 → 推荐 6；默认 2×3 = 3 列 × 2 行）；
- 一键预热全部：预热后倒计时待命，到计划发送时刻（默认 20:30:59）自动进入发送；
- 一键开始：若未启动则预热后立即发送；倒计时中则立即开始；发送中不重复启动；
- 单窗口停止：仅停止该窗口（保留其计数与日志），不影响其它窗口；
- 演示模式（demo）：纯本地模拟 6 窗口（不连接游戏、不扣威望），用于界面演示/自检；
- 真实模式（real）：独立 app 窗口（2×3 平铺）进入游戏 → 只读预热打开拍卖面板/读商品/读威望；
  到点发送前检查隐藏校准状态（商品行/保护期倒计时/一口价/确认弹窗坐标等），
  未校准时只读待命、绝不盲点购买；校准齐全才进入真实点击循环。
"""
from __future__ import annotations

import asyncio
import copy
import datetime as _dt
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from .. import window_layout
from ..report import mask_secrets
from . import auction_permit

WINDOW_STATUS_TEXT = {
    "idle": "等待中",
    "preheating": "预热中",
    "countdown": "倒计时（待命）",
    "sending": "发送中",
    "queued": "排队等待",
    "done": "已完成",
    "stopped": "已停止",
    "uncalibrated": "未校准·只读待命",
    "blocked": "已阻塞",
    "error": "异常",
}
CONSOLE_PHASE_TEXT = {
    "idle": "空闲",
    "preheating": "预热中",
    "countdown": "倒计时待命",
    "sending": "高频发送中",
    "done": "已完成",
    "stopped": "已停止",
    "blocked": "已阻塞",
    "error": "异常",
}
DEFAULT_DEMO_TIERS = [
    {"name": "神龙鳞片", "category": "中枢", "enabled": True, "max_unit_price": 5000, "priority": 1},
    {"name": "山龙王头骨残骸", "category": "中枢", "enabled": True, "max_unit_price": 90000, "priority": 2},
    {"name": "神龙鳞片", "category": "中枢", "enabled": True, "max_unit_price": 15000, "priority": 3},
]
DEMO_BUDGET = 200000
DEMO_DEFAULT_ROUNDS = 4
DEMO_DEFAULT_SEND_DELAY_S = 5.0
DEMO_PRESTIGE_BALANCE = 600000
MAX_ROUNDS = 12


# ────────────────────────── 物理核数 / 并发推荐 / 2×3 布局 ──────────────────────────

def _linux_physical_cores():
    try:
        txt = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return 0
    pairs = set()
    phys = core = None
    for line in txt.splitlines() + [""]:
        s = line.strip()
        if not s:
            if phys is not None and core is not None:
                pairs.add((phys, core))
            phys = core = None
            continue
        if s.startswith("physical id"):
            phys = s.split(":", 1)[-1].strip()
        elif s.startswith("core id"):
            core = s.split(":", 1)[-1].strip()
    return len(pairs)


def _windows_physical_cores():
    try:
        out = subprocess.run(["wmic", "cpu", "get", "NumberOfCores", "/value"],
                             capture_output=True, text=True, timeout=3, check=False)
        vals = [int(m.group(1)) for m in re.finditer(r"NumberOfCores=(\d+)", out.stdout or "")]
        if vals:
            return sum(vals)
    except Exception:
        pass
    return 0


def _mac_physical_cores():
    try:
        out = subprocess.run(["sysctl", "-n", "hw.physicalcpu"],
                             capture_output=True, text=True, timeout=3, check=False)
        n = int((out.stdout or "").strip())
        if n > 0:
            return n
    except Exception:
        pass
    return 0


def detect_physical_cores():
    """检测物理核数（支持环境变量 REPLICA_PHYSICAL_CORES 覆盖，供测试/特殊机器）。"""
    env = str(os.environ.get("REPLICA_PHYSICAL_CORES", "") or "").strip()
    logical = os.cpu_count() or 1
    if env:
        try:
            n = max(1, int(float(env)))
            return {"physical_cores": n, "logical_cores": logical, "source": "env"}
        except ValueError:
            pass
    src, n = "logical", 0
    if sys.platform.startswith("linux"):
        n = _linux_physical_cores()
        src = "proc_cpuinfo" if n else "logical"
    elif sys.platform.startswith("win"):
        n = _windows_physical_cores()
        src = "wmic" if n else "logical"
    elif sys.platform == "darwin":
        n = _mac_physical_cores()
        src = "sysctl" if n else "logical"
    if n <= 0:
        n = max(1, logical // 2) if logical > 1 else logical
    return {"physical_cores": int(n), "logical_cores": int(logical), "source": src}


def recommend_concurrency(physical_cores, max_windows=6):
    """由物理核数计算推荐并发数：2→1、4→2、6→3、8→4、12→5、16+→6（2×3 六窗口上限）。"""
    try:
        cores = max(1, int(physical_cores))
    except (TypeError, ValueError):
        cores = 1
    table = [(2, 1), (4, 2), (6, 3), (8, 4), (12, 5), (16, 6)]
    rec = 1
    for th, val in table:
        if cores >= th:
            rec = val
    cap = max(1, int(max_windows or 6))
    rec = max(1, min(rec, cap))
    return {
        "physical_cores": cores, "recommended_concurrency": rec, "max_windows": cap,
        "text": f"物理核 {cores} → 推荐并发 {rec}（{rec} 个窗口 × 1 个任务；上限 2×3=6 窗口）",
        "rule": "物理核≥16→6；≥12→5；≥8→4；≥6→3；≥4→2；其余 1",
    }


def console_header_text(window_count, concurrency, physical_cores):
    return (f"{int(window_count)} 个窗口 × 1 个任务，并发数 {int(concurrency)}"
            f"（物理核 {int(physical_cores)}）")


def default_demo_config(base_cfg=None):
    """演示/自检使用的配置：优先用已保存配置（有勾选档位且日预算>0），否则回退示例三档。"""
    cfg = auction_permit.normalize_config(base_cfg or {})
    enabled_items = [r for r in cfg["items"] if r.get("enabled") and r.get("name")]
    if not enabled_items or int(cfg.get("daily_budget") or 0) <= 0:
        demo = {
            "enabled": True, "risk_ack": True,
            "items": copy.deepcopy(DEFAULT_DEMO_TIERS),
            "daily_budget": DEMO_BUDGET,
            "max_unit_price": 0, "max_items": 0, "max_bids_per_session": 0,
            "allow_repeat_item": True,
            "start_early_ms": cfg.get("start_early_ms", 1000),
            "auction_time": cfg.get("auction_time", auction_permit.AUCTION_TIME),
            "bid_interval_min_ms": cfg.get("bid_interval_min_ms", 4),
            "bid_interval_max_ms": cfg.get("bid_interval_max_ms", 16),
            "bid_interval_random": True,
        }
        cfg = auction_permit.normalize_config(demo)
    cfg["enabled"] = True
    cfg["risk_ack"] = True
    return cfg


def plan_console_layout(count, root=None, layout_cfg=None):
    """计算控制台 2×3（3 列×2 行，6 窗口）窗口位置（默认 columns=3）。"""
    cfg = window_layout.normalize_layout(layout_cfg if layout_cfg is not None else window_layout.load_layout())
    if int(cfg.get("columns") or 0) <= 0:
        cfg["columns"] = 3
    screen = window_layout.detect_work_area(cfg)
    keys = [f"win_{i + 1:02d}" for i in range(int(count))]
    entries = window_layout.layout_for_accounts(int(count), cfg, screen, keys=keys,
                                                saved={}, force_grid=True)
    rows = max((e.get("row", 0) for e in entries), default=-1) + 1 if entries else 0
    cols = max((e.get("column", 0) for e in entries), default=-1) + 1 if entries else 0
    return {"entries": entries, "layout": cfg, "screen": screen, "rows": rows, "cols": cols}


def _fmt_hm(dt):
    return dt.strftime("%H:%M:%S")


# ────────────────────────── 控制台管理器 ──────────────────────────

class AuctionConsoleManager:
    """拍卖控制台状态机（线程安全；snapshot 不含链接/令牌）。"""

    def __init__(self, root, account_store=None, log_dir=None):
        self.root = Path(root)
        self.account_store = account_store
        self.log_dir = Path(log_dir) if log_dir else (self.root / "open_verify" / "auction_console")
        self.lock = threading.RLock()
        self._thread = None
        self._loop = None
        self.reset_state()

    # ── 状态 ──
    def reset_state(self):
        with self.lock:
            self.session_id = ""
            self.mode = "demo"
            self.phase = "idle"
            self.running = False
            self.windows = []
            self.logs = []
            self.next_seq = 1
            self.started_at = None
            self.finished_at = None
            self.started_ts = None
            self.config_snapshot = {}
            self.detail = {}
            self.cores_info = detect_physical_cores()
            self.recommend = recommend_concurrency(self.cores_info["physical_cores"])
            self.stop_all_flag = threading.Event()
            self.start_now_flag = threading.Event()
            self._demo_rounds = DEMO_DEFAULT_ROUNDS
            self._demo_round_interval_s = 0.12
            self._demo_preheat_delay_s = 0.06

    def _log_locked(self, line, win=None):
        text = mask_secrets(str(line))
        if self.mode == "demo" and not text.startswith("【演示】"):
            text = "【演示】" + text
        t = round(time.time() - (self.started_ts or time.time()), 2) if self.started_ts else 0.0
        item = {"seq": self.next_seq, "t": t, "line": text,
                "window_id": (win or {}).get("id", "") if isinstance(win, dict) else "",
                "alias": (win or {}).get("alias", "") if isinstance(win, dict) else ""}
        self.logs.append(item)
        self.next_seq += 1
        if len(self.logs) > 3000:
            del self.logs[: len(self.logs) - 3000]
        if isinstance(win, dict):
            win.setdefault("log_tail", []).append(text)
            if len(win["log_tail"]) > 80:
                del win["log_tail"][: len(win["log_tail"]) - 80]

    def log(self, line, win=None):
        with self.lock:
            self._log_locked(line, win)

    def _public_window(self, w):
        out = {}
        for k, v in w.items():
            if k.startswith("_"):
                continue
            out[k] = copy.deepcopy(v)
        return out

    def snapshot(self):
        with self.lock:
            now = time.time()
            wins = []
            for w in self.windows:
                pw = self._public_window(w)
                if self.running and self.phase in ("preheating", "countdown") and w.get("plan_send_at"):
                    sec = max(0.0, float(w["plan_send_at"]) - now)
                    pw["seconds_to_send"] = round(sec, 1)
                    pw["countdown_text"] = _fmt_countdown(sec)
                wins.append(pw)
            return {
                "ok": True, "session_id": self.session_id, "mode": self.mode,
                "mode_text": ("演示模式（6 窗模拟，不连接游戏、不扣威望）" if self.mode == "demo"
                              else "真实模式（独立 app 窗口 + 只读预热；未校准不盲点）"),
                "phase": self.phase, "phase_text": CONSOLE_PHASE_TEXT.get(self.phase, self.phase),
                "running": bool(self.running), "finished": bool(self.finished_at and not self.running),
                "started_at": self.started_at, "finished_at": self.finished_at,
                "plan_send_at": self.detail.get("plan_send_at"),
                "plan_send_at_text": self.detail.get("plan_send_at_text", ""),
                "formal_start_at_text": self.detail.get("formal_start_at_text", ""),
                "preheat_at_text": self.detail.get("preheat_at_text", ""),
                "start_early_ms": self.detail.get("start_early_ms", 1000),
                "window_count": len(wins), "concurrency": self.detail.get("concurrency", 0),
                "physical_cores": self.cores_info.get("physical_cores", 1),
                "logical_cores": self.cores_info.get("logical_cores", 1),
                "cores_source": self.cores_info.get("source", ""),
                "recommended_concurrency": self.recommend.get("recommended_concurrency", 1),
                "recommend_text": self.recommend.get("text", ""),
                "header_text": self.detail.get("header_text", ""),
                "layout": copy.deepcopy(self.detail.get("layout", {})),
                "layout_text": self.detail.get("layout_text", ""),
                "calibration": copy.deepcopy(self.detail.get("calibration", {})),
                "config_summary": copy.deepcopy(self.detail.get("config_summary", {})),
                "errors": copy.deepcopy(self.detail.get("errors", [])),
                "windows": wins,
                "logs": copy.deepcopy(self.logs[-400:]),
                "log_total": len(self.logs),
                "server_time": time.strftime("%Y-%m-%d %H:%M:%S"),
            }

    def info(self, layout_cfg=None):
        """GET /api/auction-console 返回：配置、推荐并发、布局、可用账号概览与当前快照。"""
        cfg = auction_permit.load_permit()
        plan = auction_permit.plan_summary(cfg)
        cal = auction_permit.load_calibration()
        ok_cal, missing_cal = auction_permit.calibration_status(cal)
        co = detect_physical_cores()
        rec = recommend_concurrency(co["physical_cores"])
        try:
            accs, _ = self.account_store.resolve_for_run(None, only_enabled=True) if self.account_store else ([], [])
        except Exception:
            accs = []
        accounts = [{"id": a.get("id"), "alias": a.get("alias"), "group": a.get("group")} for a in accs]
        lay = plan_console_layout(6, root=self.root, layout_cfg=layout_cfg)
        snap = self.snapshot()
        snap.update({
            "config": cfg, "plan": plan,
            "calibration": {"calibrated": ok_cal, "missing": missing_cal,
                            "note": cal.get("note") or ""},
            "cores": co, "recommend": rec,
            "default_layout": {"columns": lay["layout"].get("columns"), "rows": lay["rows"],
                               "cols": lay["cols"], "positions": lay["entries"],
                               "screen": lay["screen"], "config": lay["layout"]},
            "accounts": accounts, "accounts_total": len(accounts),
            "demo_tiers": copy.deepcopy(DEFAULT_DEMO_TIERS),
        })
        return snap

    # ── 控制入口 ──
    def preheat_all(self, mode="demo", account_ids=None, demo_send_in_s=None,
                    layout_cfg=None, channel=None, demo_rounds=None,
                    demo_round_interval_s=None, force_start=False, headless=False):
        mode = "real" if str(mode or "").lower() == "real" else "demo"
        with self.lock:
            if self.running:
                return {"ok": False, "error": "拍卖控制台正在运行中；请先停止或等待本次完成"}
            self.reset_state()
            now = time.time()
            cfg_saved = auction_permit.load_permit(now=now)
            demo = (mode == "demo")
            cfg = default_demo_config(cfg_saved) if demo else cfg_saved
            accounts = self._resolve_accounts(mode, account_ids)
            if mode == "real" and not accounts:
                return {"ok": False,
                        "error": "真实模式需要先在「账号管理」添加并启用账号（当前没有可用启用账号）"}
            if demo and not accounts:
                accounts = [{"id": f"demo_{i + 1:02d}", "alias": f"演示窗口 {i + 1:02d}",
                             "group": "演示", "link": "", "link_fp": ""} for i in range(6)]
            if not demo and len(accounts) > 6:
                accounts = accounts[:6]
            n = len(accounts)
            co = detect_physical_cores()
            rec = recommend_concurrency(co["physical_cores"], max_windows=6)
            conc = max(1, min(n, int(rec.get("recommended_concurrency") or 1)))
            lay = plan_console_layout(n, root=self.root, layout_cfg=layout_cfg)
            self.session_id = time.strftime("auction_%Y%m%d_%H%M%S")
            self.mode = mode
            self.started_at = time.strftime("%Y-%m-%d %H:%M:%S")
            self.started_ts = now
            self.finished_at = None
            self.cores_info = co
            self.recommend = rec
            self.phase = "preheating"
            self.running = True
            self.stop_all_flag = threading.Event()
            self.start_now_flag = threading.Event()
                    # 计划发送时刻：演示用 demo_send_in_s（默认 5s，随时可演示）；真实按周二/四/六定时
            if demo:
                delay = DEMO_DEFAULT_SEND_DELAY_S if demo_send_in_s is None else max(0.0, float(demo_send_in_s))
                plan_send_ts = now + delay
                early_ms = int(cfg.get("start_early_ms") or 1000)
                formal_ts = plan_send_ts + early_ms / 1000.0
                preheat_ts = plan_send_ts - float(cfg.get("preheat_lead_s") or 30)
                extra_note = ("演示模式：使用演示倒计时" if delay != DEMO_DEFAULT_SEND_DELAY_S
                              else "演示模式：当前非拍卖时段按 5 秒演示倒计时")
                self.detail["demo_note"] = extra_note
            else:
                timer = auction_permit.plan_timer(_dt.datetime.fromtimestamp(now), cfg,
                                                  max_preheat_wait_s=cfg.get("max_preheat_wait_s", 7200))
                if timer.get("action") in ("skip_out_of_window", "missed"):
                    self.running = False
                    self.phase = "idle"
                    return {"ok": False, "error": timer.get("reason") or "当前不在拍卖开放时间"}
                early_ms = int(cfg.get("start_early_ms") or 1000)
                plan_send_ts = float(timer.get("next_early_start_ts") or (now + 1))
                formal_ts = float(timer.get("next_start_ts") or (plan_send_ts + early_ms / 1000.0))
                preheat_ts = float(timer.get("next_preheat_ts") or (plan_send_ts - 30))
            self.detail.update({
                "plan_send_at": plan_send_ts,
                "plan_send_at_text": _fmt_hm(_dt.datetime.fromtimestamp(plan_send_ts)),
                "formal_start_at_text": _fmt_hm(_dt.datetime.fromtimestamp(formal_ts)),
                "preheat_at_text": _fmt_hm(_dt.datetime.fromtimestamp(preheat_ts)),
                "start_early_ms": early_ms,
                "concurrency": conc,
                "header_text": console_header_text(n, conc, co["physical_cores"]),
                "layout": {"columns": lay["layout"].get("columns"), "rows": lay["rows"],
                           "cols": lay["cols"], "gap": lay["layout"].get("gap"),
                           "margin": lay["layout"].get("margin"),
                           "screen": lay["screen"], "positions": lay["entries"]},
                "layout_text": f"{lay['rows']} 行 × {lay['cols']} 列（2×3 六窗口默认平铺）",
                "calibration": {"calibrated": auction_permit.calibration_status(
                    auction_permit.load_calibration())[0],
                    "missing": auction_permit.calibration_status(
                        auction_permit.load_calibration())[1]},
                "config_summary": {
                    "enabled": bool(cfg.get("enabled")), "risk_ack": bool(cfg.get("risk_ack")),
                    "daily_budget": cfg.get("daily_budget", 0),
                    "max_unit_price": cfg.get("max_unit_price", 0),
                    "max_items": cfg.get("max_items", 0),
                    "max_bids_per_session": cfg.get("max_bids_per_session", 0),
                    "plan_send_time": cfg.get("plan_send_time", "20:30:59"),
                    "start_early_ms": cfg.get("start_early_ms", 1000),
                    "interval": [cfg.get("bid_interval_min_ms", 4), cfg.get("bid_interval_max_ms", 16)],
                    "tiers": [{"tier_id": r.get("tier_id"), "name": r.get("name"),
                               "max_unit_price": r.get("max_unit_price"), "enabled": r.get("enabled"),
                               "priority": r.get("priority")}
                              for r in auction_permit.effective_item_rules(cfg)],
                },
            })
            self._demo_rounds = max(1, min(MAX_ROUNDS, int(demo_rounds or DEMO_DEFAULT_ROUNDS)))
            self._demo_round_interval_s = max(0.0, float(
                0.12 if demo_round_interval_s is None else demo_round_interval_s))
            self._demo_preheat_delay_s = 0.06
            rules = [r for r in auction_permit.effective_item_rules(cfg) if r.get("enabled")]
            self.windows = []
            for i, a in enumerate(accounts):
                ent = lay["entries"][i] if i < len(lay["entries"]) else {}
                tid_stats = [{"tier_id": r.get("tier_id") or r.get("key"), "name": r.get("name"),
                              "max_unit_price": r.get("max_unit_price", 0),
                              "send_count": 0, "deal_count": 0, "last_result": "待发送"}
                             for r in rules]
                self.windows.append({
                    "id": f"win_{i + 1:02d}", "index": i + 1,
                    "account_id": str(a.get("id") or f"acc_{i + 1}"),
                    "alias": str(a.get("alias") or f"窗口 {i + 1:02d}"),
                    "group": str(a.get("group") or "默认分组"),
                    "label": f"window_{i + 1:02d}",
                    "window": {"x": int(ent.get("x") or 0), "y": int(ent.get("y") or 0),
                               "width": int(ent.get("width") or 273),
                               "height": int(ent.get("height") or 519),
                               "row": int(ent.get("row") or 0), "column": int(ent.get("column") or 0)},
                    "status": "preheating", "status_text": WINDOW_STATUS_TEXT["preheating"],
                    "mode": mode, "preheat_done": False, "goods_count": 0, "prestige": None,
                    "prestige_before": None, "prestige_after": None,
                    "send_count": 0, "deal_count": 0, "deal_estimated": False, "rounds": 0,
                    "last_result": "预热中…", "last_interval_ms": None,
                    "seconds_to_send": max(0.0, plan_send_ts - now),
                    "countdown_text": _fmt_countdown(max(0.0, plan_send_ts - now)),
                    "plan_send_at": plan_send_ts,
                    "plan_send_at_text": self.detail["plan_send_at_text"],
                    "tier_stats": tid_stats, "log_tail": [], "stop_requested": False,
                    "error": "", "out_dir": str(self.log_dir / self.session_id / f"window_{i + 1:02d}"),
                    "_account": a,
                })
            self._log_locked(f"[console] {self.detail['header_text']}")
            self._log_locked(f"[console] 模式：{self.snapshot()['mode_text']}；窗口布局 {self.detail['layout_text']}；"
                             f"计划发送 {self.detail['plan_send_at_text']}（正式开拍 {self.detail['formal_start_at_text']}，"
                             f"提前 {early_ms}ms），调用频率 {cfg.get('bid_interval_min_ms', 4)}~"
                             f"{cfg.get('bid_interval_max_ms', 16)}ms 每轮随机")
            tier_txt = "、".join(f"{r['name']}@{r['max_unit_price'] or '不限'}" for r in rules) or "（无勾选档位）"
            self._log_locked(f"[console] 道具档位（{len(rules)} 档，同名不同价独立）：{tier_txt}；"
                             f"单件上限 {'不限' if not cfg.get('max_unit_price') else cfg.get('max_unit_price')}；"
                             f"日预算闸 {cfg.get('daily_budget', 0)} 威望；并发 {conc}（推荐 {rec['recommended_concurrency']}）")
            if not demo:
                ok_cal = self.detail["calibration"]["calibrated"]
                if not ok_cal:
                    self._log_locked("[console] 真实界面尚未校准（缺少："
                                     + "、".join(self.detail["calibration"]["missing"])
                                     + "）；未校准前保持只读待命、绝不盲点购买")
            self._thread = threading.Thread(
                target=self._run_session,
                args=(mode, cfg, channel, bool(force_start)),
                name=f"replica-auction-console-{self.session_id}", daemon=True)
            self._thread.start()
            return {"ok": True, "snapshot": self.snapshot()}

    def start_all(self, mode="demo", account_ids=None, demo_send_in_s=None,
                  layout_cfg=None, channel=None, demo_rounds=None,
                  demo_round_interval_s=None):
        mode = "real" if str(mode or "").lower() == "real" else "demo"
        with self.lock:
            if not self.running:
                if mode == "real":
                    cfg = auction_permit.load_permit()
                    ok_cfg, missing = auction_permit.limits_status(cfg)
                    if not cfg.get("enabled"):
                        return {"ok": False, "error": "需先开启「拍卖许可（威望）」并确认风险提示，才能一键开始"}
                    if not ok_cfg:
                        return {"ok": False, "error": f"拍卖许可未配置完整（缺少：{'、'.join(missing)}）"}
                res = self.preheat_all(mode=mode, account_ids=account_ids, demo_send_in_s=demo_send_in_s,
                                       layout_cfg=layout_cfg, channel=channel, demo_rounds=demo_rounds,
                                       demo_round_interval_s=demo_round_interval_s, force_start=True)
                if res.get("ok"):
                    self.log("[console] 一键开始：预热完成后立即进入高频发送循环")
                return res
            if self.phase in ("preheating", "countdown"):
                self.start_now_flag.set()
                self.log("[console] 一键开始：立即进入高频发送循环（跳过剩余倒计时）")
                return {"ok": True, "snapshot": self.snapshot()}
            if self.phase == "sending":
                return {"ok": True, "already_sending": True, "snapshot": self.snapshot()}
            return {"ok": False, "error": "本次已结束；请先重新预热或重置"}

    def stop_window(self, window_id=None, account_id=None):
        with self.lock:
            target = None
            for w in self.windows:
                if (window_id and w["id"] == window_id) or (account_id and w["account_id"] == account_id):
                    target = w
                    break
            if target is None:
                return {"ok": False, "error": "未找到该窗口/账号"}
            target["stop_requested"] = True
            if (not self.running or self.phase in ("idle", "done", "stopped", "blocked", "error")
                    or target["status"] in ("preheating", "countdown", "queued")):
                if target["status"] not in ("done", "stopped", "uncalibrated"):
                    target["status"] = "stopped"
                    target["status_text"] = WINDOW_STATUS_TEXT["stopped"]
                    target["last_result"] = "已单窗口停止"
            self._log_locked(f"[console] 窗口 {target['index']}（{target['alias']}）收到单窗口停止请求", target)
            return {"ok": True, "snapshot": self.snapshot()}

    def stop_all(self):
        with self.lock:
            self.stop_all_flag.set()
            self.start_now_flag.clear()
            for w in self.windows:
                w["stop_requested"] = True
            if not self.running:
                for w in self.windows:
                    if w["status"] not in ("done", "stopped", "uncalibrated"):
                        w["status"] = "stopped"
                        w["status_text"] = WINDOW_STATUS_TEXT["stopped"]
                self.phase = "stopped" if self.windows else "idle"
            self._log_locked("[console] 收到全部停止请求")
            return {"ok": True, "snapshot": self.snapshot()}

    def reset(self):
        with self.lock:
            if self.running:
                return {"ok": False, "error": "拍卖控制台运行中，请先停止全部"}
            self.reset_state()
            return {"ok": True, "snapshot": self.snapshot()}

    def close(self):
        try:
            self.stop_all()
        except Exception:
            pass
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=2.0)

    # ── 账号解析 ──
    def _resolve_accounts(self, mode, account_ids=None):
        if mode != "real":
            return []
        if self.account_store is None:
            return []
        try:
            if account_ids:
                accs, _ = self.account_store.resolve_for_run(list(account_ids), only_enabled=True)
            else:
                accs, _ = self.account_store.resolve_for_run(None, only_enabled=True)
            return list(accs or [])
        except Exception:
            return []

    # ── 会话主线程 ──
    def _run_session(self, mode, cfg, channel, force_start):
        loop = asyncio.new_event_loop()
        self._loop = loop
        try:
            loop.run_until_complete(self._async_session(mode, cfg, channel, force_start))
        except Exception as e:
            with self.lock:
                self.phase = "error"
                self.running = False
                self.finished_at = time.strftime("%Y-%m-%d %H:%M:%S")
                self.detail.setdefault("errors", []).append(f"{type(e).__name__}: {mask_secrets(e)}")
                self._log_locked(f"[console] 异常结束：{type(e).__name__}: {mask_secrets(e)}")
        finally:
            try:
                loop.close()
            except Exception:
                pass
            with self.lock:
                self.running = False
                if self.finished_at is None:
                    self.finished_at = time.strftime("%Y-%m-%d %H:%M:%S")
                if self._thread is not None and threading.current_thread() is self._thread:
                    self._thread = None
                self._loop = None

    async def _async_session(self, mode, cfg, channel, force_start):
        if force_start:
            self.start_now_flag.set()
        # 1) 预热全部窗口
        ts = None
        pw = None
        if mode == "real":
            from .matcher import TemplateSet
            ts = TemplateSet()
            from playwright.async_api import async_playwright
            pw = await async_playwright().start()
        try:
            if mode == "real":
                await self._real_preheat_all(pw, ts, cfg, channel)
            else:
                await self._demo_preheat_all(cfg)
            # 2) 倒计时待命（到点自动发送）
            await self._countdown_loop(mode)
            if self.stop_all_flag.is_set():
                self._finish_stopped_all()
                return
            # 3) 发送阶段
            if mode == "real":
                await self._real_send_phase(pw, ts, cfg, channel)
            else:
                await self._demo_send_phase(cfg)
        finally:
            if pw is not None:
                for w in self.windows:
                    h = w.get("_handle")
                    if h is not None:
                        try:
                            await window_layout.close_browser_handle(h, log=None)
                        except Exception:
                            pass
                        w["_handle"] = None
                try:
                    await pw.stop()
                except Exception:
                    pass
            self._finalize_session()

    def _set_window_status(self, w, status, last_result=None):
        with self.lock:
            w["status"] = status
            w["status_text"] = WINDOW_STATUS_TEXT.get(status, status)
            if last_result is not None:
                w["last_result"] = last_result

    async def _demo_preheat_all(self, cfg):
        for w in self.windows:
            if self.stop_all_flag.is_set() or w.get("stop_requested"):
                self._set_window_status(w, "stopped", "已停止（未预热）")
                continue
            self._set_window_status(w, "preheating", "正在预热：打开拍卖面板、读取商品表与威望余额…")
            self.log(f"[窗口 {w['index']:02d}] 预热：打开拍卖面板 / 刷新商品表 / 读取威望余额"
                     f"（演示模式，布局 {w['window']['row'] + 1} 行 {w['window']['column'] + 1} 列 @"
                     f"({w['window']['x']},{w['window']['y']}) {w['window']['width']}×{w['window']['height']}）", w)
            if self._demo_preheat_delay_s > 0:
                await asyncio.sleep(self._demo_preheat_delay_s)
            if self.stop_all_flag.is_set() or w.get("stop_requested"):
                self._set_window_status(w, "stopped", "已停止（未预热完成）")
                continue
            plan_send = w.get("plan_send_at") or time.time()
            remain = max(0.0, plan_send - time.time())
            w["preheat_done"] = True
            w["goods_count"] = 12
            w["prestige"] = DEMO_PRESTIGE_BALANCE
            w["prestige_before"] = DEMO_PRESTIGE_BALANCE
            w["seconds_to_send"] = remain
            w["countdown_text"] = _fmt_countdown(remain)
            self._set_window_status(w, "countdown", "待命")
            self.log(f"[窗口 {w['index']:02d}] 预热完成：商品表 12 件，威望余额 {DEMO_PRESTIGE_BALANCE}；"
                     f"倒计时至 {w['plan_send_at_text']}（还有 {remain:.1f}s）", w)

    async def _countdown_loop(self, mode):
        with self.lock:
            self.phase = "countdown"
        last_log = 0.0
        while True:
            now = time.time()
            if self.stop_all_flag.is_set():
                return
            wins = list(self.windows)
            active = [w for w in wins if not w.get("stop_requested")
                      and w["status"] not in ("stopped", "done", "uncalibrated", "error")]
            if not active:
                return
            plan_send = self.detail.get("plan_send_at") or now
            remain = max(0.0, float(plan_send) - now)
            for w in active:
                if w["status"] in ("preheating",):
                    continue
                sec = max(0.0, float(w.get("plan_send_at") or plan_send) - now)
                w["seconds_to_send"] = round(sec, 1)
                w["countdown_text"] = _fmt_countdown(sec)
            if self.start_now_flag.is_set() or remain <= 0:
                if self.start_now_flag.is_set() and remain > 0.05:
                    self.log(f"[console] 一键开始：跳过剩余 {remain:.1f}s 倒计时，立即进入发送阶段")
                else:
                    self.log(f"[console] 到达计划发送时刻 {self.detail.get('plan_send_at_text')}，进入高频发送阶段")
                break
            if remain >= 5 and now - last_log >= 5.0:
                last_log = now
                self.log(f"[console] 倒计时：距计划发送 {self.detail.get('plan_send_at_text')} 还有 {remain:.1f}s，"
                         f"{len(active)} 个窗口挂机待命")
            await asyncio.sleep(0.1)

    def _finish_stopped_all(self):
        for w in self.windows:
            if w["status"] not in ("done", "stopped", "uncalibrated"):
                self._set_window_status(w, "stopped", "已停止")
        self.log("[console] 已全部停止")

    # ── 演示发送 ──
    async def _demo_send_phase(self, cfg):
        with self.lock:
            self.phase = "sending"
        conc = max(1, int(self.detail.get("concurrency") or len(self.windows) or 1))
        sem = asyncio.Semaphore(conc)
        await asyncio.gather(*[self._demo_window_send(w, cfg, sem) for w in self.windows])

    async def _demo_window_send(self, w, cfg, sem):
        if self.stop_all_flag.is_set() or w.get("stop_requested"):
            self._set_window_status(w, "stopped", "已停止（未发送）")
            self.log(f"[窗口 {w['index']:02d}] {self._summary_text(w)}（未发送，已停止）", w)
            return
        rules = [r for r in auction_permit.effective_item_rules(cfg) if r.get("enabled")]
        for r in rules:
            for ts in w["tier_stats"]:
                if ts["tier_id"] == (r.get("tier_id") or r.get("key")):
                    ts["max_unit_price"] = r.get("max_unit_price", 0)
        daily_budget = int(cfg.get("daily_budget") or 0)
        spent = 0
        rng = random.Random(20261218 + w["index"] * 97)
        async with sem:
            if self.stop_all_flag.is_set() or w.get("stop_requested"):
                self._set_window_status(w, "stopped", "已停止（未发送）")
                return
            self._set_window_status(w, "sending", "高频发送中…")
            self.log(f"[窗口 {w['index']:02d}] 进入发送循环：{len(rules)} 档位，"
                     f"调用间隔 {cfg.get('bid_interval_min_ms', 4)}~{cfg.get('bid_interval_max_ms', 16)}ms 每轮随机", w)
            rounds_target = int(self._demo_rounds)
            for rnd in range(1, rounds_target + 1):
                if self.stop_all_flag.is_set() or w.get("stop_requested"):
                    break
                round_sends = 0
                round_deals = 0
                parts = []
                for ti, rule in enumerate(rules):
                    if self.stop_all_flag.is_set() or w.get("stop_requested"):
                        break
                    price = int(rule.get("max_unit_price") or 0)
                    if price <= 0:
                        price = 10000  # 单件上限不限的演示估算价
                    if daily_budget > 0 and spent + price > daily_budget:
                        self.log(f"[窗口 {w['index']:02d}] 日预算闸：已用 {spent}/{daily_budget} 威望，"
                                 f"跳过 {rule['name']}@{price}", w)
                        continue
                    interval = auction_permit.next_bid_interval_ms(cfg, rng)
                    w["last_interval_ms"] = interval
                    w["send_count"] += 1
                    round_sends += 1
                    ts = next((x for x in w["tier_stats"]
                               if x["tier_id"] == (rule.get("tier_id") or rule.get("key"))), None)
                    won = ((rnd + ti + w["index"]) % 3 == 1)
                    if won:
                        w["deal_count"] += 1
                        round_deals += 1
                        spent += price
                        if ts is not None:
                            ts["deal_count"] += 1
                            ts["last_result"] = f"轮{rnd} 成交 @{price}"
                        result_txt = f"成交 @{price}"
                        w["last_result"] = f"轮{rnd} {rule['name']}@{price} 成交"
                    else:
                        if ts is not None:
                            ts["last_result"] = f"轮{rnd} 未中 @{price}"
                        result_txt = f"未中 @{price}"
                        w["last_result"] = f"轮{rnd} {rule['name']}@{price} 未中"
                    if ts is not None:
                        ts["send_count"] += 1
                    parts.append(f"{rule['name']}@{price} {result_txt}")
                    # 模拟一轮内微间隔（不真正拖慢演示）
                    await asyncio.sleep(min(0.01, interval / 1000.0))
                w["rounds"] = rnd
                self.log(f"[窗口 {w['index']:02d}] 第 {rnd} 轮：发送 {round_sends} 次，本轮成交 {round_deals} 件，"
                         f"累计 发送 {w['send_count']} 次 / 成交 {w['deal_count']} 件 / 共 {w['rounds']} 轮"
                         f"（" + "；".join(parts) + f"；本轮到点间隔随机 {w['last_interval_ms']}ms）", w)
                if self._demo_round_interval_s > 0:
                    await asyncio.sleep(self._demo_round_interval_s)
            stopped = bool(self.stop_all_flag.is_set() or w.get("stop_requested"))
            if stopped:
                self._set_window_status(w, "stopped", f"已停止（发送 {w['send_count']} 次、成交 {w['deal_count']} 件、共 {w['rounds']} 轮）")
                self.log(f"[窗口 {w['index']:02d}] {self._summary_text(w)}（已单窗口停止）", w)
            else:
                self._set_window_status(w, "done", f"发送 {w['send_count']} 次、成交 {w['deal_count']} 件、共 {w['rounds']} 轮")
                self.log(f"[窗口 {w['index']:02d}] {self._summary_text(w)}", w)

    def _summary_text(self, w):
        return f"发送 {w['send_count']} 次、成交 {w['deal_count']} 件、共 {w['rounds']} 轮"

    # ── 真实模式：app 窗口预热/倒计时/发送/未校准门禁 ──
    async def _real_preheat_all(self, pw, ts, cfg, channel):
        from .. import pure_view as _pv
        from . import paid_actions, tasks as task_mod
        pure_on = bool(_pv.load_config().get("pure_mode", True))

        async def one(w):
            acct = w.get("_account") or {}
            link = str(acct.get("link") or "")
            if not link:
                self._set_window_status(w, "error", "缺少链接（不可运行）")
                w["error"] = "缺少链接"
                self.log(f"[窗口 {w['index']:02d}] 缺少账号链接，跳过预热", w)
                return
            if self.stop_all_flag.is_set() or w.get("stop_requested"):
                self._set_window_status(w, "stopped", "已停止（未预热）")
                return
            self.log(f"[窗口 {w['index']:02d}] 启动 app 窗口（{w['window']['width']}×{w['window']['height']} @"
                     f"({w['window']['x']},{w['window']['y']})）并进入游戏…", w)

            def _log(*a):
                self.log(" ".join(str(x) for x in a), w)

            try:
                out_dir = Path(w["out_dir"])
                out_dir.mkdir(parents=True, exist_ok=True)
                handle = await window_layout.launch_app_window(
                    pw, link, out_dir, w["window"]["width"], w["window"]["height"],
                    w["window"]["x"], w["window"]["y"], channel=channel, log=_log)
                w["_handle"] = handle
                page = handle["page"]
                try:
                    await _pv.install_page(page, pure_mode=pure_on)
                except Exception:
                    pass
                ok_entry = await task_mod.run_steps(page, ts, task_mod.ENTRY, log=_log, dry_run=False)
                if not ok_entry:
                    raise RuntimeError("进入游戏入口步骤未通过")
                if self.stop_all_flag.is_set() or w.get("stop_requested"):
                    self._set_window_status(w, "stopped", "已停止（预热阶段）")
                    return
                cat = await paid_actions._auction_catalog(page, open_panel=True, log=_log)
                balance, probe = await paid_actions.get_prestige(page)
                goods = cat.get("goods") or []
                w["_goods"] = goods
                w["_page"] = page
                w["preheat_done"] = True
                w["goods_count"] = len(goods)
                w["prestige"] = balance
                w["prestige_before"] = balance
                now = time.time()
                remain = max(0.0, float(w.get("plan_send_at") or now) - now)
                w["seconds_to_send"] = round(remain, 1)
                w["countdown_text"] = _fmt_countdown(remain)
                self._set_window_status(w, "countdown", "预热完成，待命")
                self.log(f"[窗口 {w['index']:02d}] 预热完成：面板打开={bool(cat.get('opened'))}，商品 "
                         f"{len(goods)} 件，威望余额 {balance}（字段 {probe.get('path') or '未找到'}）；"
                         f"倒计时至 {w['plan_send_at_text']}（还有 {remain:.1f}s）", w)
            except Exception as e:
                w["error"] = f"{type(e).__name__}: {mask_secrets(e)}"
                self._set_window_status(w, "error", f"预热失败：{w['error']}")
                self.log(f"[窗口 {w['index']:02d}] 预热失败：{w['error']}", w)

        conc = max(1, int(self.detail.get("concurrency") or len(self.windows) or 1))
        sem = asyncio.Semaphore(conc)

        async def guarded(w):
            async with sem:
                await one(w)

        await asyncio.gather(*[guarded(w) for w in self.windows])

    async def _real_send_phase(self, pw, ts, cfg, channel):
        ok_cfg, missing_cfg = auction_permit.limits_status(cfg)
        if not cfg.get("enabled"):
            for w in self.windows:
                if w["status"] not in ("stopped", "error"):
                    self._set_window_status(w, "blocked", "需开启拍卖许可（总开关关闭），不发送")
            self.log("[console] 真实模式：拍卖许可总开关关闭，保持只读、不发送（未点击任何购买按钮）")
            with self.lock:
                self.phase = "blocked"
            return
        if not ok_cfg:
            for w in self.windows:
                if w["status"] not in ("stopped", "error"):
                    self._set_window_status(w, "blocked", f"拍卖许可未配置完整（缺少：{'、'.join(missing_cfg)}）")
            self.log(f"[console] 真实模式：拍卖许可未配置完整（缺少：{'、'.join(missing_cfg)}），保持只读、不发送")
            with self.lock:
                self.phase = "blocked"
            return
        cal = auction_permit.load_calibration()
        ok_cal, missing_cal = auction_permit.calibration_status(cal)
        if not ok_cal:
            msg = ("真实界面未校准（缺少：" + "、".join(missing_cal) + "），未校准前保持只读待命、不盲点购买")
            for w in self.windows:
                if w["status"] not in ("stopped", "error"):
                    self._set_window_status(w, "uncalibrated", "未校准，只读待命（未发送）")
                    w["last_result"] = "未校准，未发送（不盲点）"
                    self.log(f"[窗口 {w['index']:02d}] {msg}；{self._summary_text(w)}", w)
            self.log(f"[console] {msg}；本次 0 次真实点击")
            with self.lock:
                self.phase = "done"
            return
        await self._real_send_calibrated(cfg, cal)
        with self.lock:
            self.phase = "done"

    async def _real_send_calibrated(self, cfg, cal):
        """已校准后的真实高频发送循环（当前无真实校准数据；保留安全框架）。"""
        from . import paid_actions
        with self.lock:
            self.phase = "sending"
        conc = max(1, int(self.detail.get("concurrency") or len(self.windows) or 1))
        sem = asyncio.Semaphore(conc)
        bid_bt = cal.get("buyout_button") or {}
        cf_bt = cal.get("confirm_button") or {}
        rows = cal.get("goods_list") or {}
        row_y0 = int(rows.get("y") or 0)
        row_h = int(rows.get("row_height") or 0)
        max_rounds = 50

        async def one(w):
            page = w.get("_page")
            if page is None or w.get("stop_requested") or self.stop_all_flag.is_set():
                if w["status"] not in ("done", "stopped", "error", "uncalibrated"):
                    self._set_window_status(w, "stopped", "已停止")
                return
            async with sem:
                self._set_window_status(w, "sending", "高频发送中…")
                rng = random.Random()
                for rnd in range(1, max_rounds + 1):
                    if self.stop_all_flag.is_set() or w.get("stop_requested"):
                        break
                    balance = w.get("prestige")
                    try:
                        balance, _ = await paid_actions.get_prestige(page)
                    except Exception:
                        pass
                    if balance is not None:
                        w["prestige"] = balance
                    goods = w.get("_goods") or []
                    sel = auction_permit.select_bid_candidates(
                        goods, cfg, balance=balance, now=None, session_bids=w["send_count"],
                        session_item_counts={t["tier_id"]: t["send_count"] for t in w["tier_stats"]})
                    if not sel.get("candidates"):
                        w["last_result"] = sel.get("stop_reason") or "无候选"
                        self.log(f"[窗口 {w['index']:02d}] 第 {rnd} 轮无候选：{w['last_result']}", w)
                        await asyncio.sleep(0.2)
                        continue
                    for cand in sel["candidates"]:
                        if self.stop_all_flag.is_set() or w.get("stop_requested"):
                            break
                        try:
                            row_i = 0
                            for gi, g in enumerate(goods):
                                if str(g.get("goodsId") or "") == str(cand.get("goodsId") or ""):
                                    row_i = gi
                                    break
                            await page.mouse.click(int(bid_bt.get("x") or 0),
                                                   row_y0 + row_i * row_h if row_h else int(bid_bt.get("y") or 0))
                            await page.wait_for_timeout(auction_permit.next_bid_interval_ms(cfg, rng))
                            await page.mouse.click(int(cf_bt.get("x") or 0), int(cf_bt.get("y") or 0))
                            await page.wait_for_timeout(60)
                        except Exception as e:
                            w["last_result"] = f"点击异常：{type(e).__name__}"
                            self.log(f"[窗口 {w['index']:02d}] 点击一口价/确认异常，停止该窗口：{e}", w)
                            break
                        w["send_count"] += 1
                        ts = next((x for x in w["tier_stats"]
                                   if x["tier_id"] == cand.get("tier_id")), None)
                        if ts is not None:
                            ts["send_count"] += 1
                            ts["last_result"] = f"轮{rnd} 已发送 @{cand.get('unit_price')}"
                        w["last_result"] = f"轮{rnd} {cand.get('name')}@{cand.get('unit_price')} 已发送（结果待判定）"
                        await page.wait_for_timeout(auction_permit.next_bid_interval_ms(cfg, rng))
                    w["rounds"] = rnd
                    # 每轮后按威望余额变化粗判成交（校准后可按真实结果字段替换）
                    try:
                        bal_after, _ = await paid_actions.get_prestige(page)
                        if bal_after is not None and w.get("prestige") is not None:
                            drop = float(w["prestige"]) - float(bal_after)
                            if drop > 0:
                                w["deal_count"] += 1
                                w["deal_estimated"] = True
                                w["last_result"] = f"轮{rnd} 余额减少 {drop:.0f} 威望（估算：疑似成交 1 件，待核对）"
                            w["prestige"] = bal_after
                            w["prestige_after"] = bal_after
                    except Exception:
                        pass
                    self.log(f"[窗口 {w['index']:02d}] 第 {rnd} 轮：{self._summary_text(w)}；最近：{w['last_result']}", w)
                    await asyncio.sleep(0.05)
                stopped = bool(self.stop_all_flag.is_set() or w.get("stop_requested"))
                self._set_window_status(w, "stopped" if stopped else "done",
                                        f"发送 {w['send_count']} 次、成交 {w['deal_count']} 件、共 {w['rounds']} 轮")
                self.log(f"[窗口 {w['index']:02d}] {self._summary_text(w)}", w)

        await asyncio.gather(*[one(w) for w in self.windows])

    def _finalize_session(self):
        with self.lock:
            now_str = time.strftime("%Y-%m-%d %H:%M:%S")
            self.finished_at = now_str
            if self.phase not in ("blocked", "error"):
                if self.stop_all_flag.is_set():
                    self.phase = "stopped"
                else:
                    self.phase = "done"
            total_send = sum(w["send_count"] for w in self.windows)
            total_deal = sum(w["deal_count"] for w in self.windows)
            total_rounds = sum(w["rounds"] for w in self.windows)
            self.running = False
            self._log_locked(f"[console] 本次结束：{len(self.windows)} 个窗口，发送合计 {total_send} 次、"
                             f"成交合计 {total_deal} 件、轮次合计 {total_rounds} 轮")
            # 落盘快照（不含链接）
            try:
                d = self.log_dir / self.session_id
                d.mkdir(parents=True, exist_ok=True)
                (d / "console_summary.json").write_text(
                    json.dumps({k: v for k, v in self.snapshot().items() if k != "logs"},
                               ensure_ascii=False, indent=1), encoding="utf-8")
                (d / "console.log").write_text(
                    "\n".join(x["line"] for x in self.logs), encoding="utf-8")
            except Exception:
                pass


def _fmt_countdown(seconds):
    try:
        s = max(0.0, float(seconds))
    except (TypeError, ValueError):
        s = 0.0
    if s >= 3600:
        return f"{int(s // 3600)}:{int((s % 3600) // 60):02d}:{int(s % 60):02d}"
    return f"{int(s // 60):02d}:{int(s % 60):02d}"


# ────────────────────────── 离线自检 ──────────────────────────

def self_test():
    """离线自检：物理核推荐/2×3 默认布局/演示控制台完整流程/单窗停止/日志统计。"""
    import tempfile
    details, ok = [], True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append("PASS " + msg)
        else:
            ok = False
            details.append("FAIL " + msg)

    co = detect_physical_cores()
    rec16 = recommend_concurrency(16)
    rec8 = recommend_concurrency(8)
    rec4 = recommend_concurrency(4)
    check(co["physical_cores"] >= 1 and rec16["recommended_concurrency"] == 6
          and "物理核 16" in rec16["text"] and "推荐并发 6" in rec16["text"]
          and rec8["recommended_concurrency"] == 4 and rec4["recommended_concurrency"] == 2
          and recommend_concurrency(64)["recommended_concurrency"] == 6,
          "并发推荐：物理核 16→6、8→4、4→2，上限 2×3=6 并带中文说明")
    check(console_header_text(6, 6, 16) == "6 个窗口 × 1 个任务，并发数 6（物理核 16）",
          "控制台日志头：6 个窗口 × 1 个任务，并发数 6（物理核 16）")
    lay = plan_console_layout(6, layout_cfg={"width": 273, "height": 519, "columns": 0,
                                             "screen_width": 1920, "screen_height": 1200})
    check(len(lay["entries"]) == 6 and lay["rows"] == 2 and lay["cols"] == 3
          and lay["entries"][0]["row"] == 0 and lay["entries"][5]["row"] == 1
          and lay["entries"][5]["column"] == 2 and lay["layout"]["columns"] == 3,
          "控制台默认 2×3 平铺：3 列 × 2 行共 6 个窗口")
    dcfg = default_demo_config({})
    drules = auction_permit.effective_item_rules(dcfg)
    check(dcfg["enabled"] and len(drules) == 3
          and sorted((r["name"], r["max_unit_price"]) for r in drules)
          == [("山龙王头骨残骸", 90000), ("神龙鳞片", 5000), ("神龙鳞片", 15000)],
          "演示配置示例三档：神龙鳞片 5000 / 山龙王头骨残骸 90000 / 神龙鳞片 15000（同名两档独立）")
    with tempfile.TemporaryDirectory() as td:
        mgr = AuctionConsoleManager(td)
        res = mgr.preheat_all(mode="demo", demo_send_in_s=0.6, demo_rounds=2,
                              demo_round_interval_s=0.02,
                              layout_cfg={"width": 273, "height": 519, "columns": 3,
                                          "screen_width": 1920, "screen_height": 1200})
        snap = mgr.snapshot()
        check(res.get("ok") and snap["running"] and snap["window_count"] == 6
              and snap["layout"]["rows"] == 2 and snap["layout"]["cols"] == 3
              and any("6 个窗口 × 1 个任务，并发数" in x["line"] for x in snap["logs"])
              and any("计划发送" in x["line"] and "4~16ms" in x["line"] for x in snap["logs"])
              and all(w["status"] in ("preheating", "countdown") for w in snap["windows"]),
              "一键预热全部：6 窗口先预热→倒计时待命，日志含窗口数/并发/物理核/计划发送/4~16ms 随机")
        deadline = time.time() + 6.0
        while time.time() < deadline:
            s = mgr.snapshot()
            if not s["running"]:
                break
            time.sleep(0.05)
        s = mgr.snapshot()
        lines = [x["line"] for x in s["logs"]]
        check((not s["running"]) and s["phase"] == "done" and len(s["windows"]) == 6
              and all(w["status"] == "done" and w["rounds"] == 2 and w["send_count"] > 0
                      and w["deal_count"] > 0 for w in s["windows"])
              and any(re.search(r"发送 \d+ 次、成交 \d+ 件、共 2 轮", ln) for ln in lines)
              and all(len(w["tier_stats"]) == 3 and all(t["send_count"] > 0 for t in w["tier_stats"])
                      for w in s["windows"]),
              "演示流程到点自动高频发送：逐窗记录发送次数/成交件数/轮次/每档位统计，日志含「发送 N 次、成交 N 件、共 2 轮」")
        # 单窗口停止（长倒计时阶段停止 win_2，不影响其它窗口）
        res2 = mgr.preheat_all(mode="demo", demo_send_in_s=30.0, demo_rounds=1,
                               layout_cfg={"width": 273, "height": 519, "columns": 3,
                                           "screen_width": 1920, "screen_height": 1200})
        time.sleep(0.35)
        sr = mgr.stop_window("win_02")
        time.sleep(0.25)
        snap2 = mgr.snapshot()
        w2 = next(w for w in snap2["windows"] if w["id"] == "win_02")
        w1 = next(w for w in snap2["windows"] if w["id"] == "win_01")
        check(res2.get("ok") and sr.get("ok") and w2["status"] == "stopped"
              and w2["stop_requested"] is True and w1["status"] == "countdown"
              and "单窗口停止请求" in "\n".join(x["line"] for x in snap2["logs"]),
              "单窗口停止：只停止 win_02，其它窗口仍倒计时待命")
        sr2 = mgr.start_all()
        deadline = time.time() + 4.0
        while time.time() < deadline:
            s3 = mgr.snapshot()
            if not s3["running"]:
                break
            time.sleep(0.05)
        s3 = mgr.snapshot()
        w2b = next(w for w in s3["windows"] if w["id"] == "win_02")
        w3 = next(w for w in s3["windows"] if w["id"] == "win_03")
        check(sr2.get("ok") and not s3["running"] and w2b["status"] == "stopped"
              and w2b["send_count"] == 0 and w3["status"] == "done" and w3["send_count"] > 0,
              "一键开始：立即跳过倒计时发送；已单窗停止的窗口保持停止不发送，其它窗口正常完成")
        info = mgr.info(layout_cfg={"width": 273, "height": 519, "columns": 3,
                                    "screen_width": 1920, "screen_height": 1200})
        check(info["ok"] and info["recommend"]["recommended_concurrency"] >= 1
              and info["default_layout"]["rows"] == 2 and info["default_layout"]["cols"] == 3
              and "accounts" in info and "calibration" in info,
              "GET 控制台信息：含推荐并发/默认 2×3 布局/账号概览/校准状态")
        rs = mgr.reset()
        check(rs.get("ok") and mgr.snapshot()["phase"] == "idle" and not mgr.snapshot()["windows"],
              "重置控制台：清空窗口与日志状态")
    return (not any(str(x).startswith("FAIL") for x in details)), details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("AUCTION_CONSOLE_SELF_TEST", "OK" if okk else "FAIL")
