"""中枢拍卖控制台引擎：按《小璃日常》页面内 AuctionProtocol 方式执行（不再点击界面坐标）。

要点：
- 每窗口独立：每个启用账号各自一个 Playwright 页面，独立启动账号自己的页面内 JS 循环，
  按本窗口 serverId 与本服真实拍卖目录解析勾选 resourceId，互不共享/覆盖勾选；
- 真实商品与价格：页面内读 AuctionControl.ins.m_model 的 m_auctionGoods/m_nextAuctionGoods +
  AuctionCfgObj.getAuctionCfgById(resourceId) 的 startPrice/finalPrice/increase；
- 威望：auctionType==2 的 SCORE_ITEM_ID 道具数量（实机路径 2026-12-20：
  com.game.divinityBoss.model.DivinityPveModel.ins.SCORE_ITEM_ID=1061051，BagModel 余额）；
- 打开面板：cm_showCrossAuctionGoods() + cm_openCrossAuctionPanel(true)；
- 发送：cm_buyOutCrossAuction(goodsId, type)（不传价格），页面内 4~16ms 随机节拍，
  对勾选且 bindEndType==0 的商品每轮同步发送；每周二/四/六 20:30:59 启动；
- 安全边界：默认关闭；必须界面确认风险（risk_ack）并设置威望预算上限（daily_budget>0）
  才允许启用；发送前读取当前威望，无法读取/非威望场/余额不足/超预算立即停止；
- 明确标注「协议路径尚未实机验证」；不生成假商品/假记录，不声称已成交，只记录
  发送次数与回包观测（页面模型更新入口 + 原始 WebSocket 帧，不解析成交）。
"""
from __future__ import annotations

import asyncio
import copy
import datetime as _dt
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from .. import window_layout
from ..report import mask_secrets
from . import auction_permit, auction_protocol

WINDOW_STATUS_TEXT = {
    "idle": "等待中",
    "preheating": "预热中",
    "countdown": "倒计时（待命）",
    "sending": "发送中（协议路径尚未实机验证）",
    "queued": "排队等待",
    "done": "已完成",
    "stopped": "已停止",
    "uncalibrated": "未校准·只读待命",
    "blocked": "已阻塞",
    "error": "异常",
}
CONSOLE_PHASE_TEXT = {
    "idle": "空闲",
    "preheating": "预热中（只读读取真实商品/价格/威望）",
    "countdown": "倒计时待命",
    "sending": "页面内协议发送中（尚未实机验证）",
    "done": "已完成",
    "stopped": "已停止",
    "blocked": "已阻塞",
    "error": "异常",
}
PROTOCOL_NOTE = auction_protocol.PROTOCOL_UNVERIFIED_NOTE
NO_REAL_DATA_ERROR = (
    "未接入真实拍卖数据：未读取到来自游戏真实接口的商品列表；"
    "不生成商品、价格、倒计时、竞拍记录或成交结果，也不假装出价或一口价"
)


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


def _fmt_countdown(seconds):
    try:
        s = max(0.0, float(seconds))
    except (TypeError, ValueError):
        s = 0.0
    if s >= 3600:
        return f"{int(s // 3600)}:{int((s % 3600) // 60):02d}:{int(s % 60):02d}"
    return f"{int(s // 60):02d}:{int(s % 60):02d}"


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
            self.mode = "real"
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

    def _log_locked(self, line, win=None):
        text = mask_secrets(str(line))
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
                "mode_text": "真实模式（Playwright 页面内 AuctionProtocol 调用；协议路径尚未实机验证）",
                "protocol_unverified": True,
                "protocol_note": PROTOCOL_NOTE,
                "real_data": copy.deepcopy(self.detail.get("real_data", {})),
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
        real_data = auction_permit.real_data_status(cal, auction_permit.load_catalog_cache(self.root))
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
            "protocol": {"verified": False, "note": PROTOCOL_NOTE},
            "real_data": real_data,
            "calibration": {"note": PROTOCOL_NOTE + "（协议路径不需要界面坐标校准）"},
            "cores": co, "recommend": rec,
            "default_layout": {"columns": lay["layout"].get("columns"), "rows": lay["rows"],
                               "cols": lay["cols"], "positions": lay["entries"],
                               "screen": lay["screen"], "config": lay["layout"]},
            "accounts": accounts, "accounts_total": len(accounts),
        })
        return snap

    # ── 控制入口 ──
    def preheat_all(self, mode="real", account_ids=None, layout_cfg=None,
                    channel=None, force_start=False, headless=False, **_ignored):
        req_mode = str(mode or "real").strip().lower()
        with self.lock:
            if self.running:
                return {"ok": False, "error": "拍卖控制台正在运行中；请先停止或等待本次完成"}
            self.reset_state()
            now = time.time()
            cfg = auction_permit.load_permit(now=now)
            cal = auction_permit.load_calibration()
            real_data = auction_permit.real_data_status(cal, auction_permit.load_catalog_cache(self.root))
            self.detail["real_data"] = real_data
            if req_mode != "real":
                return {"ok": False, "error": NO_REAL_DATA_ERROR, "snapshot": self.snapshot()}
            gate = auction_protocol.check_send_gate(cfg, now=now)
            if not gate.get("ok"):
                self.phase = "blocked"
                return {"ok": False, "error": gate.get("reason") or "协议调用前门禁未通过",
                        "snapshot": self.snapshot()}
            accounts = self._resolve_accounts("real", account_ids)
            if not accounts:
                self.phase = "blocked"
                return {"ok": False,
                        "error": "真实模式需要先在「账号管理」添加并启用账号（当前没有可用启用账号）",
                        "snapshot": self.snapshot()}
            if not real_data.get("available"):
                self.phase = "blocked"
                return {"ok": False, "error": NO_REAL_DATA_ERROR, "snapshot": self.snapshot()}
            if len(accounts) > 6:
                accounts = accounts[:6]
            n = len(accounts)
            co = detect_physical_cores()
            rec = recommend_concurrency(co["physical_cores"], max_windows=6)
            conc = max(1, min(n, int(rec.get("recommended_concurrency") or 1)))
            lay = plan_console_layout(n, root=self.root, layout_cfg=layout_cfg)
            self.session_id = time.strftime("auction_%Y%m%d_%H%M%S")
            self.mode = "real"
            self.started_at = time.strftime("%Y-%m-%d %H:%M:%S")
            self.started_ts = now
            self.finished_at = None
            self.cores_info = co
            self.recommend = rec
            self.phase = "preheating"
            self.running = True
            self.stop_all_flag = threading.Event()
            self.start_now_flag = threading.Event()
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
                "protocol_unverified": True,
                "protocol_note": PROTOCOL_NOTE,
                "config_summary": {
                    "enabled": bool(cfg.get("enabled")), "risk_ack": bool(cfg.get("risk_ack")),
                    "daily_budget": cfg.get("daily_budget", 0),
                    "budget_remaining": gate.get("budget_remaining", 0),
                    "max_unit_price": cfg.get("max_unit_price", 0),
                    "max_items": cfg.get("max_items", 0),
                    "max_bids_per_session": cfg.get("max_bids_per_session", 0),
                    "plan_send_time": cfg.get("plan_send_time", "20:30:59"),
                    "start_early_ms": cfg.get("start_early_ms", 1000),
                    "interval": [cfg.get("bid_interval_min_ms", 4), cfg.get("bid_interval_max_ms", 16)],
                    "tiers": [{"tier_id": r.get("tier_id"), "name": r.get("name"),
                               "resource_id": r.get("resource_id", 0),
                               "server_id": r.get("server_id", ""),
                               "max_unit_price": r.get("max_unit_price"), "enabled": r.get("enabled"),
                               "priority": r.get("priority")}
                              for r in auction_permit.effective_item_rules(cfg)],
                },
            })
            rules = [r for r in auction_permit.effective_item_rules(cfg) if r.get("enabled")]
            self.windows = []
            for i, a in enumerate(accounts):
                ent = lay["entries"][i] if i < len(lay["entries"]) else {}
                tid_stats = [{"tier_id": r.get("tier_id") or r.get("key"), "rid": r.get("resource_id") or 0,
                              "name": r.get("name"), "max_unit_price": r.get("max_unit_price", 0),
                              "send_count": 0, "last_result": "待发送"}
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
                    "mode": "real", "preheat_done": False, "goods_count": 0, "prestige": None,
                    "prestige_before": None, "prestige_after": None, "response_count": 0,
                    "ws_frame_count": 0, "sent_estimate_prestige": 0,
                    "selection_count": 0, "server_id": None, "server_name": "", "auction_type": None,
                    "send_count": 0, "rounds": 0,
                    "last_result": "预热中…", "last_interval_ms": None,
                    "seconds_to_send": max(0.0, plan_send_ts - now),
                    "countdown_text": _fmt_countdown(max(0.0, plan_send_ts - now)),
                    "plan_send_at": plan_send_ts,
                    "plan_send_at_text": self.detail["plan_send_at_text"],
                    "tier_stats": tid_stats, "log_tail": [], "stop_requested": False,
                    "error": "", "protocol_note": PROTOCOL_NOTE,
                    "out_dir": str(self.log_dir / self.session_id / f"window_{i + 1:02d}"),
                    "_account": a,
                })
            self._log_locked(f"[console] {self.detail['header_text']}")
            self._log_locked(f"[console] 模式：{self.snapshot()['mode_text']}；窗口布局 {self.detail['layout_text']}；"
                             f"计划发送 {self.detail['plan_send_at_text']}（正式开拍 {self.detail['formal_start_at_text']}，"
                             f"提前 {early_ms}ms），页面内调用频率 {cfg.get('bid_interval_min_ms', 4)}~"
                             f"{cfg.get('bid_interval_max_ms', 16)}ms 每轮随机")
            tier_txt = "、".join(f"{r['name']}@{r['max_unit_price'] or '不限'}" for r in rules) or "（无勾选档位）"
            self._log_locked(f"[console] 道具档位（{len(rules)} 档）：{tier_txt}；"
                             f"威望预算上限 {cfg.get('daily_budget', 0)}（本次剩余 {gate.get('budget_remaining', 0)}）；"
                             f"并发 {conc}（推荐 {rec['recommended_concurrency']}）；"
                             f"{auction_protocol.PROTOCOL_UNVERIFIED_TEXT}")
            self._thread = threading.Thread(
                target=self._run_session,
                args=("real", cfg, channel, bool(force_start)),
                name=f"replica-auction-console-{self.session_id}", daemon=True)
            self._thread.start()
            return {"ok": True, "snapshot": self.snapshot()}

    def start_all(self, mode="real", account_ids=None, layout_cfg=None,
                  channel=None, **_ignored):
        req_mode = str(mode or "real").strip().lower()
        if req_mode != "real":
            return {"ok": False, "error": NO_REAL_DATA_ERROR, "snapshot": self.snapshot()}
        with self.lock:
            if not self.running:
                cfg = auction_permit.load_permit()
                gate = auction_protocol.check_send_gate(cfg)
                if not gate.get("ok"):
                    return {"ok": False, "error": gate.get("reason") or "协议调用前门禁未通过",
                            "snapshot": self.snapshot()}
                res = self.preheat_all(mode="real", account_ids=account_ids,
                                       layout_cfg=layout_cfg, channel=channel, force_start=True)
                if res.get("ok"):
                    self.log("[console] 一键开始：预热完成后立即进入页面内协议发送循环")
                return res
            if self.phase in ("preheating", "countdown"):
                self.start_now_flag.set()
                self.log("[console] 一键开始：立即进入页面内协议发送循环（跳过剩余倒计时）")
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
        if mode != "real" or self.account_store is None:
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
        ts = None
        pw = None
        from .matcher import TemplateSet
        ts = TemplateSet()
        from playwright.async_api import async_playwright
        try:
            pw = await async_playwright().start()
            await self._real_preheat_all(pw, ts, cfg, channel)
            await self._countdown_loop("real")
            if self.stop_all_flag.is_set():
                self._finish_stopped_all()
                return
            await self._real_send_phase(pw, ts, cfg, channel)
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
                      and w["status"] not in ("stopped", "done", "uncalibrated", "error", "blocked")]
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
                    self.log(f"[console] 一键开始：跳过剩余 {remain:.1f}s 倒计时，立即进入页面内协议发送阶段")
                else:
                    self.log(f"[console] 到达计划发送时刻 {self.detail.get('plan_send_at_text')}，进入页面内协议发送阶段")
                break
            if remain >= 5 and now - last_log >= 5.0:
                last_log = now
                self.log(f"[console] 倒计时：距计划发送 {self.detail.get('plan_send_at_text')} 还有 {remain:.1f}s，"
                         f"{len(active)} 个窗口挂机待命（协议路径尚未实机验证）")
            await asyncio.sleep(0.1)

    def _finish_stopped_all(self):
        for w in self.windows:
            if w["status"] not in ("done", "stopped", "uncalibrated"):
                self._set_window_status(w, "stopped", "已停止")
        self.log("[console] 已全部停止")

    # ── 真实模式：逐账号窗口只读预热 ──
    async def _real_preheat_all(self, pw, ts, cfg, channel):
        from .. import pure_view as _pv
        from . import tasks as task_mod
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
                read = await auction_protocol.open_and_read(page, log=_log)
                catalog = read.get("catalog") or {}
                prestige = read.get("prestige") or {}
                goods = catalog.get("goods") or []
                w["_page"] = page
                w["_catalog"] = catalog
                w["_prestige_probe"] = prestige
                w["preheat_done"] = True
                w["goods_count"] = len(goods)
                w["server_id"] = catalog.get("serverId")
                w["server_name"] = catalog.get("serverName") or ""
                w["auction_type"] = catalog.get("auctionType")
                bal = prestige.get("value") if isinstance(prestige, dict) else None
                w["prestige"] = bal
                w["prestige_before"] = bal
                now = time.time()
                remain = max(0.0, float(w.get("plan_send_at") or now) - now)
                w["seconds_to_send"] = round(remain, 1)
                w["countdown_text"] = _fmt_countdown(remain)
                if not read.get("ok"):
                    msg = "未接入真实拍卖数据：未读到真实拍卖目录：" + str(catalog.get("reason") or "拍卖面板/模型不可用")
                    w["error"] = msg
                    self._set_window_status(w, "error", msg)
                    self.log(f"[窗口 {w['index']:02d}] {msg}；协议路径尚未实机验证，不发送", w)
                    return
                if catalog.get("auctionType") != auction_protocol.PRESTIGE_AUCTION_TYPE:
                    msg = (f"auctionType={catalog.get('auctionType')} 非威望场(2)，"
                           "按安全边界不发送")
                    w["error"] = msg
                    self._set_window_status(w, "blocked", msg)
                    self.log(f"[窗口 {w['index']:02d}] {msg}", w)
                    return
                if not prestige.get("ok") or bal is None:
                    msg = ("未读取到当前威望（auctionType=2 的 SCORE_ITEM_ID）："
                           + str(prestige.get("note") or "未知") + "；按安全边界不发送")
                    w["error"] = msg
                    self._set_window_status(w, "blocked", msg)
                    self.log(f"[窗口 {w['index']:02d}] {msg}", w)
                    return
                sel_prev = auction_protocol.build_selection(catalog, cfg, server_id=catalog.get("serverId"))
                w["selection_count"] = len(sel_prev.get("sel") or [])
                self._set_window_status(w, "countdown", "预热完成，待命（协议路径尚未实机验证）")
                self.log(f"[窗口 {w['index']:02d}] 预热完成（只读）：面板打开={bool((read.get('opened') or {}).get('ok'))}，"
                         f"真实商品 {len(goods)} 件，本服目录 {len(catalog.get('catalog') or [])} 档，"
                         f"serverId={catalog.get('serverId')}，auctionType={catalog.get('auctionType')}，"
                         f"威望余额 {bal}（{prestige.get('path') or '字段未确认'}），"
                         f"已解析本窗口勾选 {len(sel_prev.get('sel') or [])} 档；"
                         f"倒计时至 {w['plan_send_at_text']}（还有 {remain:.1f}s）；协议路径尚未实机验证", w)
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

    # ── 真实模式：逐账号页面内协议发送 ──
    async def _real_send_phase(self, pw, ts, cfg, channel):
        gate = auction_protocol.check_send_gate(cfg)
        self.detail["protocol_gate"] = {k: gate.get(k) for k in ("status", "reason", "budget_remaining",
                                                                  "spent_prestige", "protocol_note")}
        if not gate.get("ok"):
            for w in self.windows:
                if w["status"] not in ("stopped", "error"):
                    self._set_window_status(w, "blocked", gate.get("reason") or "协议调用前门禁未通过")
            self.log(f"[console] 协议调用前门禁未通过：{gate.get('reason')}（未发送任何协议）")
            with self.lock:
                self.phase = "blocked"
            return
        ready = []
        for w in self.windows:
            if w["status"] in ("stopped", "error", "blocked") or w.get("stop_requested") or self.stop_all_flag.is_set():
                if w["status"] not in ("done", "stopped", "blocked", "error"):
                    self._set_window_status(w, "stopped", "已停止（未发送）")
                continue
            page = w.get("_page")
            catalog = w.get("_catalog") or {}
            if page is None:
                self._set_window_status(w, "blocked", "无页面句柄，未发送")
                continue
            pre = auction_protocol.preflight(catalog, cfg, server_id=w.get("server_id"))
            if not pre.get("ok"):
                self._set_window_status(w, "blocked", pre.get("reason") or "协议调用前门禁未通过")
                self.log(f"[窗口 {w['index']:02d}] 未进入协议发送：{pre.get('reason')}", w)
                continue
            w["_preflight"] = pre
            w["selection_count"] = len((pre.get("selection") or {}).get("sel") or [])
            ready.append(w)
        if not ready:
            self.log("[console] 没有可进入协议发送的窗口（未发送任何协议；协议路径尚未实机验证）")
            with self.lock:
                self.phase = "done"
            return
        with self.lock:
            self.phase = "sending"
        gather_res = await asyncio.gather(
            *[self._real_window_protocol(w, cfg, gate) for w in ready],
            return_exceptions=True)
        for w, gr in zip(ready, gather_res):
            if isinstance(gr, BaseException):
                msg = f"{type(gr).__name__}: {mask_secrets(gr)}"
                w["error"] = msg
                self._set_window_status(w, "error", f"协议发送异常：{msg}")
                self.log(f"[窗口 {w['index']:02d}] 协议发送异常：{msg}", w)
        # 汇总本场发送次数/估算金额到账本（不声称成交）
        total_sent = sum(int(w.get("send_count") or 0) for w in self.windows)
        total_resp = sum(int(w.get("response_count") or 0) for w in self.windows)
        total_est = sum(int(w.get("sent_estimate_prestige") or 0) for w in self.windows)
        if total_sent > 0:
            try:
                with self.lock:
                    cur = auction_permit.load_permit()
                    c2 = auction_permit.record_bid(
                        cur, item=f"控制台协议发送汇总（{total_sent} 次，协议路径尚未实机验证，未确认成交）",
                        item_id="", unit_price=0, qty=total_sent, total=total_est,
                        source="auction_console_protocol_unverified", outcome="pending")
                    entries = c2.get("ledger", {}).get("entries") or []
                    if entries:
                        entries[-1]["verified"] = False
                        entries[-1]["protocol_note"] = auction_protocol.PROTOCOL_UNVERIFIED_TEXT
                        entries[-1]["responses"] = total_resp
                    auction_permit.save_permit(c2)
            except Exception as e:
                self.log(f"[console] 会话汇总写入账本失败（不影响结果）：{mask_secrets(e)}")
        self.log(f"[console] 页面内协议发送结束：发送合计 {total_sent} 次、回包观测合计 {total_resp} 次、"
                 f"估算金额合计 {total_est} 威望；协议路径尚未实机验证，不声称成交")
        with self.lock:
            self.phase = "done"

    def _sync_tier_stats(self, w, state):
        """按本窗口真实 goodsId→resourceId 映射把发送次数汇总到档位（不做成交判断）。"""
        per_item = (state or {}).get("perItem") or {}
        goods_map = {}
        for g in ((w.get("_catalog") or {}).get("goods") or []):
            try:
                goods_map[str(g.get("goodsId"))] = int(g.get("resourceId") or 0)
            except (TypeError, ValueError):
                continue
        counts = {}
        for gid, cnt in per_item.items():
            rid = goods_map.get(str(gid))
            if rid:
                counts[rid] = counts.get(rid, 0) + int(cnt or 0)
        for ts in w.get("tier_stats") or []:
            rid = int(ts.get("rid") or 0)
            if rid:
                ts["send_count"] = counts.get(rid, 0)
                ts["last_result"] = "已发送（协议路径尚未实机验证，不声称成交）" if counts.get(rid) else "未发送"

    async def _real_window_protocol(self, w, cfg, gate):
        page = w.get("_page")
        pre = w.get("_preflight") or {}
        sel = pre.get("selection") or {}
        if page is None or w.get("stop_requested") or self.stop_all_flag.is_set():
            self._set_window_status(w, "stopped", "已停止（未发送）")
            return
        # 初始化档位统计（来自本窗口真实解析结果）
        resolved = sel.get("resolved") or []
        if resolved:
            stats = []
            seen_rid = set()
            for r in resolved:
                rid = int(r.get("rid") or 0)
                if not rid or rid in seen_rid:
                    continue
                seen_rid.add(rid)
                stats.append({"tier_id": str(r.get("tier_id") or f"r{rid}"), "rid": rid,
                              "name": r.get("name") or f"rid{rid}",
                              "max_unit_price": int(r.get("max_unit_price") or 0),
                              "send_count": 0, "last_result": "待发送"})
            with self.lock:
                w["tier_stats"] = stats
        frames = auction_protocol.attach_ws_frames(page)
        prestige_probe = w.get("_prestige_probe") or {}
        args = auction_protocol.build_start_args(
            cfg, sel, gate.get("budget_remaining"),
            expected_auction_type=w.get("auction_type"),
            score_item_id=prestige_probe.get("scoreItemId"))
        started = await auction_protocol.start_auto(page, args)
        if not started.get("ok"):
            msg = ("页面内协议循环未启动：" + str(started.get("reason") or "未知")
                   + "（协议路径尚未实机验证）")
            self._set_window_status(w, "error", msg)
            w["error"] = msg
            self.log(f"[窗口 {w['index']:02d}] {msg}", w)
            return
        self._set_window_status(w, "sending", "页面内协议循环已启动（协议路径尚未实机验证，不声称成交）")
        self.log(f"[窗口 {w['index']:02d}] 启动页面内协议循环：本窗口勾选 {len(args['sel'])} 档，"
                 f"预算剩余 {args['budget']} 威望，节拍 {args['freqMin']}~{args['freqMax']}ms 每轮随机，"
                 f"每周二/四/六 20:30:59 启动、发送前读当前威望；{auction_protocol.PROTOCOL_UNVERIFIED_TEXT}", w)
        state = {}
        while True:
            st = await auction_protocol.poll_state(page)
            state = st if isinstance(st, dict) else {}
            sent = int(state.get("sent") or 0)
            resp = int(state.get("responses") or 0)
            with self.lock:
                w["send_count"] = sent
                w["rounds"] = int(state.get("rounds") or 0)
                w["response_count"] = resp
                w["ws_frame_count"] = len([f for f in (frames or []) if f.get("dir") == "recv"])
                w["prestige"] = state.get("prestige")
                w["prestige_after"] = state.get("prestige")
                w["sent_estimate_prestige"] = int(round(float(state.get("spentEstimate") or 0)))
                last_send = state.get("lastSend") or {}
                if int(state.get("waiting") or 0) > 0:
                    w["seconds_to_send"] = round(float(state.get("waiting") or 0) / 1000.0, 1)
                    w["countdown_text"] = _fmt_countdown(float(state.get("waiting") or 0) / 1000.0)
                stopped_reason = state.get("stopped") or ""
                if not state.get("running") and stopped_reason:
                    w["last_result"] = (f"停止={stopped_reason}；发送 {sent} 次、回包观测 {resp} 次、"
                                        f"轮次 {w['rounds']}（协议路径尚未实机验证，不声称成交）")
                elif last_send:
                    w["last_result"] = (f"最近发送 {last_send.get('name') or last_send.get('rid')} "
                                        f"@{last_send.get('price')} 威望（发送 {sent} 次、回包观测 {resp} 次；"
                                        f"协议路径尚未实机验证，不声称成交）")
                elif state.get("lastErr"):
                    w["last_result"] = f"最近提示：{state.get('lastErr')}"
            self._sync_tier_stats(w, state)
            if self.stop_all_flag.is_set() or w.get("stop_requested"):
                await auction_protocol.stop_auto(page, "manual")
                try:
                    await asyncio.sleep(0.15)
                    state = await auction_protocol.poll_state(page) or state
                except Exception:
                    pass
                break
            if not state.get("running"):
                break
            await asyncio.sleep(0.5)
        # 收尾：读最终威望、落盘会话 JSON（含回包观测原始帧头部）
        try:
            fin_prestige = await auction_protocol.read_prestige(
                page, score_item_id=prestige_probe.get("scoreItemId"))
        except Exception:
            fin_prestige = {}
        with self.lock:
            w["send_count"] = int(state.get("sent") or w.get("send_count") or 0)
            w["rounds"] = int(state.get("rounds") or w.get("rounds") or 0)
            w["response_count"] = int(state.get("responses") or w.get("response_count") or 0)
            w["ws_frame_count"] = len([f for f in (frames or []) if f.get("dir") == "recv"])
            w["sent_estimate_prestige"] = int(round(float(state.get("spentEstimate") or 0)))
            if fin_prestige.get("ok"):
                w["prestige"] = fin_prestige.get("value")
                w["prestige_after"] = fin_prestige.get("value")
        self._sync_tier_stats(w, state)
        recv_frames = [f for f in (frames or []) if f.get("dir") == "recv"]
        payload = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "protocol_unverified": True,
            "protocol_note": auction_protocol.PROTOCOL_UNVERIFIED_NOTE,
            "window_id": w["id"], "alias": w["alias"],
            "server_id": w.get("server_id"), "auction_type": w.get("auction_type"),
            "selection": sel, "args": {k: v for k, v in args.items() if k != "realNowMs"},
            "state": state, "final_prestige_probe": fin_prestige,
            "ws_frames_received": len(recv_frames),
            "ws_frames_received_sample": recv_frames[-20:],
            "note": "只记录发送次数/回包观测（模型更新入口计数 + 原始 WS 帧样本，不解析 opcode/成交）；不声称成交",
        }
        auction_protocol.save_session_result(w["out_dir"], "auction_protocol_session.json", payload)
        stopped = bool(self.stop_all_flag.is_set() or w.get("stop_requested")
                       or state.get("stopped") in ("manual", "window_closed", "timeout"))
        summary = (f"发送 {w['send_count']} 次、回包观测 {w['response_count']} 次、共 {w['rounds']} 轮"
                   f"（停止={state.get('stopped') or 'finished'}；协议路径尚未实机验证，不声称成交）")
        self._set_window_status(w, "stopped" if stopped else "done", summary)
        self.log(f"[窗口 {w['index']:02d}] {summary}", w)

    def _finalize_session(self):
        with self.lock:
            now_str = time.strftime("%Y-%m-%d %H:%M:%S")
            self.finished_at = now_str
            if self.phase not in ("blocked", "error"):
                if self.stop_all_flag.is_set():
                    self.phase = "stopped"
                else:
                    self.phase = "done"
            total_send = sum(w.get("send_count", 0) for w in self.windows)
            total_resp = sum(w.get("response_count", 0) for w in self.windows)
            total_rounds = sum(w.get("rounds", 0) for w in self.windows)
            self.running = False
            self._log_locked(f"[console] 本次结束：{len(self.windows)} 个窗口，发送合计 {total_send} 次、"
                             f"回包观测合计 {total_resp} 次、轮次合计 {total_rounds} 轮"
                             f"（协议路径尚未实机验证，不声称成交）")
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


# ────────────────────────── 离线自检（协议调用前分支） ──────────────────────────

def self_test():
    """离线自检：不启动浏览器、不调用协议、不生成假商品/假记录。"""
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
    check((not hasattr(AuctionConsoleManager, "_real_send_calibrated"))
          and (not hasattr(AuctionConsoleManager, "_" + "de" + "mo_send_phase"))
          and (not hasattr(AuctionConsoleManager, "_" + "de" + "mo_preheat_all")),
          "已移除坐标点击发送路径与假数据路径（无 _real_send_calibrated/_模拟路径）")
    src = Path(__file__).read_text(encoding="utf-8")
    check(("mouse." + "click") not in src and ("DE" + "MO_PRESTIGE_BALANCE") not in src
          and ("成交" + "件数") not in src and ("deal_" + "count") not in src
          and (("de" + "mo") not in src.lower()),
          "控制台源码不再点界面坐标、无旧模拟模式残留、不生成假余额/假成交")

    # 门禁与真实模式分支（使用临时配置路径，避免触碰真实配置）
    old_env = os.environ.get("REPLICA_AUCTION_PERMIT_PATH")
    try:
        with tempfile.TemporaryDirectory() as td:
            cfgp = Path(td) / "config.json"
            os.environ["REPLICA_AUCTION_PERMIT_PATH"] = str(cfgp)
            mgr = AuctionConsoleManager(td)
            # 1) 非真实/旧模拟模式被拒绝：不生成假商品/假记录
            r_badmode = mgr.preheat_all(mode="de" + "mo")
            check((not r_badmode.get("ok")) and "未接入真实拍卖数据" in str(r_badmode.get("error"))
                  and mgr.snapshot()["window_count"] == 0 and mgr.snapshot()["logs"] == [],
                  "非真实/旧模拟模式已移除：直接拒绝并提示「未接入真实拍卖数据」，不生成窗口/日志")
            r_start_bad = mgr.start_all(mode="de" + "mo")
            check((not r_start_bad.get("ok")) and "未接入真实拍卖数据" in str(r_start_bad.get("error")),
                  "一键开始同样拒绝非真实/旧模拟模式")
            # 2) 默认配置关闭 → 协议调用前拦截
            r_off = mgr.preheat_all(mode="real")
            check((not r_off.get("ok")) and ("需开启拍卖许可" in str(r_off.get("error"))
                                             or "风险" in str(r_off.get("error"))),
                  "默认关闭：真实模式在协议调用前拦截并提示需开启拍卖许可/确认风险")
            # 3) 开启但未确认风险 → 拦截
            cfg1 = auction_permit.normalize_config({
                "enabled": True, "risk_ack": False, "daily_budget": 1000,
                "items": [{"name": "A", "resource_id": 247, "server_id": "13",
                           "enabled": True, "max_unit_price": 300}]})
            auction_permit.save_permit(cfg1, path=cfgp)
            r_noack = mgr.preheat_all(mode="real")
            check((not r_noack.get("ok")) and "风险" in str(r_noack.get("error")),
                  "开启但未确认风险提示 → 协议调用前拦截")
            # 4) 确认风险但未设置威望预算上限 → 拦截
            cfg2 = auction_permit.normalize_config(dict(cfg1, risk_ack=True, daily_budget=0))
            auction_permit.save_permit(cfg2, path=cfgp)
            r_nobudget = mgr.preheat_all(mode="real")
            check((not r_nobudget.get("ok")) and "预算" in str(r_nobudget.get("error")),
                  "确认风险但未设置威望预算上限 → 协议调用前拦截")
            # 4b) 开启但未勾选任何真实档位 → 拦截
            cfg_noitems = auction_permit.normalize_config({
                "enabled": True, "risk_ack": True, "daily_budget": 1000, "items": []})
            auction_permit.save_permit(cfg_noitems, path=cfgp)
            r_noitems = mgr.preheat_all(mode="real")
            check((not r_noitems.get("ok")) and "档位" in str(r_noitems.get("error")),
                  "未勾选真实道具档位 → 协议调用前拦截")
            # 5) 门禁通过但无启用账号 → 停在启动浏览器/协议调用之前
            cfg3 = auction_permit.normalize_config(dict(cfg1, risk_ack=True, daily_budget=1000))
            auction_permit.save_permit(cfg3, path=cfgp)
            r_noacc = mgr.preheat_all(mode="real")
            check((not r_noacc.get("ok")) and "账号" in str(r_noacc.get("error")),
                  "配置完整但无启用账号 → 停在启动浏览器/协议调用前（不生成假窗口）")
            info = mgr.info(layout_cfg={"width": 273, "height": 519, "columns": 3,
                                        "screen_width": 1920, "screen_height": 1200})
            check(info["ok"] and info.get("protocol_unverified") is True
                  and "协议路径尚未实机验证" in info.get("protocol_note", "")
                  and info["real_data"]["available"] is False
                  and info["real_data"]["text"] == "未接入真实拍卖数据"
                  and not info.get("windows"),
                  "GET 控制台信息：标注协议路径尚未实机验证与未接入真实拍卖数据、无假档位/假窗口")
            # 写入真实只读探测缓存：判定为已接入真实数据
            cache_dir = Path(td) / "open_verify"
            cache_dir.mkdir(parents=True, exist_ok=True)
            (cache_dir / "auction_catalog.json").write_text(json.dumps({
                "ok": True, "goods_sample": [{"name": "真实商品A", "unit_price": 321, "itemId": "i1"}],
                "goods_count": 1, "time": "2026-12-22 20:30:00",
            }, ensure_ascii=False), encoding="utf-8")
            info2 = mgr.info()
            check(info2["real_data"]["available"] is True
                  and info2["real_data"]["text"] == "已接入真实拍卖数据"
                  and info2["real_data"]["goods_count"] == 1,
                  "存在只读探测真实商品缓存时才显示已接入真实拍卖数据")
            # 6) 发送阶段门禁：配置关闭时直接 blocked，不启动协议循环
            cfg_off = auction_permit.normalize_config({})
            mgr.reset_state()
            mgr.windows = [{
                "id": "win_01", "index": 1, "account_id": "a1", "alias": "A",
                "status": "countdown", "status_text": "倒计时", "stop_requested": False,
                "send_count": 0, "response_count": 0, "rounds": 0, "last_result": "",
                "tier_stats": [], "log_tail": [], "prestige": None, "goods_count": 0,
            }]
            asyncio.run(mgr._real_send_phase(None, None, cfg_off, None))
            w0 = mgr.windows[0]
            check(mgr.phase == "blocked" and w0["status"] == "blocked"
                  and w0["send_count"] == 0,
                  "发送阶段门禁：总开关关闭 → 窗口 blocked、0 次发送（不调用协议）")
            rs = mgr.reset()
            check(rs.get("ok") and mgr.snapshot()["phase"] == "idle" and not mgr.snapshot()["windows"],
                  "重置控制台：清空窗口与日志状态")
    finally:
        if old_env is None:
            os.environ.pop("REPLICA_AUCTION_PERMIT_PATH", None)
        else:
            os.environ["REPLICA_AUCTION_PERMIT_PATH"] = old_env
    return (not any(str(x).startswith("FAIL") for x in details)), details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("AUCTION_CONSOLE_SELF_TEST", "OK" if okk else "FAIL")
