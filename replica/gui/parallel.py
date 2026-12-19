"""多账号并发运行引擎（每个账号独立浏览器进程/context/窗口、独立日志/步骤/截图/报告）。

设计（docs/14 §10）：
- 每个账号一个 AccountRun（独立状态机），由 ParallelJob 统一调度；
- 并发数由 Semaphore 控制（默认 2，硬上限 6，>4 给出内存/CPU 提醒）；
- 每个账号独立 Playwright + Chromium（headless=False 时各自独立窗口，按网格错开：
  `--window-position=x,y`），账号失败/停止只影响自己；
- 每账号独立目录 `out_dir/account_NN/`（summary.json/daily_run.log/report.json/截图），
  根目录聚合 summary.json/report.json/accounts_plan.json（不含任何链接/令牌）；
- 支持每账号暂停/继续/停止/关闭窗口；窗口手动关闭可被检测（is_connected）；
- 运行结束后真实窗口保持打开（与单账号 v1.6 行为一致），由「关闭窗口」或新任务关闭。
"""
from __future__ import annotations

import asyncio
import copy
import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import quote

from .. import report as report_mod
from .. import window_layout
from ..report import IMAGE_SUFFIXES, mask_secrets
from ..status_text import (JOB_STATUS_TEXT, mode_label, status_from_label, status_label)

MAX_CONCURRENCY = 6
DEFAULT_CONCURRENCY = 2
WARN_CONCURRENCY = 4
MAX_LOGS = 12000

ACCOUNT_STATUS_TEXT = {
    **JOB_STATUS_TEXT,
    "skipped": "已跳过",
    "failed": "存在失败",
}

_ACTIVE = ("queued", "running", "paused")


def concurrency_warning(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return ""
    if n > WARN_CONCURRENCY:
        return (f"并发 {n} 较高：每个有头账号是独立 Chromium 进程/窗口，约占用 350~600MB 内存与明显 CPU；"
                f"建议不超过 {WARN_CONCURRENCY}，过高可能导致卡顿、内存不足或窗口错位。")
    return ""


def account_status_label(acc):
    st = acc.status if hasattr(acc, "status") else str(acc.get("status") or "")
    if hasattr(acc, "error") and acc.error:
        return "运行异常"
    if st == "failed":
        return "存在失败"
    return ACCOUNT_STATUS_TEXT.get(st, status_label(st))


def _step_counts(steps):
    """按步骤统计 成功 / 跳过 / 失败 / 等待（用于账号与总汇总）。"""
    success = skipped = failed = pending = 0
    skip_prefixes = ("skipped", "gated", "planned", "dry_run", "already", "max_level", "locked",
                     "no_", "not_", "blocked_", "deprecated", "read_only", "probe_only")
    for st in steps or []:
        if not isinstance(st, dict):
            continue
        status = str(st.get("status") or "pending")
        ok = st.get("ok")
        if status in ("pending", "queued", "running", None, ""):
            pending += 1
        elif status.startswith(skip_prefixes) or status == "maintenance":
            skipped += 1
        elif ok is False:
            failed += 1
        else:
            success += 1
    return {"success": success, "skipped": skipped, "failed": failed, "pending": pending}


def _write_json(path, data):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


class AccountRun:
    """单个账号的运行状态机（独立日志、步骤、截图、窗口句柄与暂停/停止控制）。"""

    def __init__(self, spec, index, job, order, meta_by_id):
        self.job = job
        self.account_id = str(spec.get("id"))
        self.alias = str(spec.get("alias") or f"账号 {index:02d}")
        self.group = str(spec.get("group") or "默认分组")
        self.link = str(spec.get("link") or "")   # 仅内部使用，绝不写日志/快照
        self.link_fp = str(spec.get("link_fp") or "")
        self.link_masked = str(spec.get("link_masked") or "")
        self.note = str(spec.get("note") or "")
        self.index = int(index)
        self.label = f"account_{index:02d}"
        self.out_dir = job.out_dir / self.label
        self.order = list(order)
        self.steps = [
            {"id": sid, "label": (meta_by_id.get(sid) or {}).get("label", sid),
             "status": "pending", "ok": None, "reason": "", "elapsed_s": None, "account": self.label}
            for sid in self.order
        ]
        self.lock = threading.RLock()
        self.logs = []
        self.next_seq = 1
        self.status = "queued"
        self.ok = None
        self.error = ""
        self.reason = ""
        self.current_step = ""
        self.current_step_label = ""
        self.started_ts = None
        self.finished_ts = None
        self.pause_requested = threading.Event()
        self.stop_requested = False
        self._browser_close_event = threading.Event()
        self.browser_open = False
        self.browser_handle = None
        self.window = None
        self.window_actual = None
        self._window_closed_logged = False
        self.task = None
        self.loop = None
        self.summary = None
        self._spend_entries = []
        self._spend_total = 0
        self._prestige_entries = []
        self._prestige_total = 0

    # ── 日志 ──
    def log_line(self, *args):
        text = mask_secrets(" ".join(str(x) for x in args))
        with self.lock:
            for ln in (text.splitlines() or [""]):
                t = round(time.time() - (self.started_ts or self.job.started_ts or time.time()), 2)
                self.logs.append({"seq": self.next_seq, "t": t, "line": ln})
                self.next_seq += 1
                self._parse_line(ln)
            if len(self.logs) > MAX_LOGS:
                del self.logs[: len(self.logs) - MAX_LOGS]
        if self.job is not None:
            self.job._aggregate_log(self, text)

    def _set_current(self, sid, label=""):
        sid = str(sid or "").strip()
        if not sid:
            return None
        st = next((x for x in self.steps if x["id"] == sid), None)
        self.current_step = sid
        self.current_step_label = label or (st.get("label") if st else "") or sid
        return st

    def _parse_line(self, ln):
        m = re.match(r"^\[run\] 步骤 ([^:]+):\s*(.*?)\s*开始(?:（[^）]*）)?\s*$", ln)
        if m:
            sid = m.group(1).strip()
            st = self._set_current(sid, m.group(2).strip())
            if st and st.get("status") in ("pending", None, "running"):
                st["status"] = "running"
                st["status_text"] = status_label("running")
                st["reason"] = st.get("reason") or "正在执行..."
                st["account"] = self.label
            return
        m = re.match(r"^\[dry-run\] 步骤 ([^:]+): .* -> ([A-Za-z0-9_]+)(?:（.*）)?\s*$", ln)
        if m:
            sid = m.group(1).strip()
            st = self._set_current(sid)
            if st:
                st["status"] = m.group(2)
                st["status_text"] = status_label(st["status"])
                st["ok"] = True
                st["elapsed_s"] = 0.0
                st["account"] = self.label
                st["reason"] = st.get("reason") or "试运行预览计划步骤"
            return
        m = re.match(r"^\[gated\] 步骤 (\S+) 跳过[:：]?\s*(.*)$", ln)
        if m:
            st = self._set_current(m.group(1).strip())
            if st:
                st["status"] = "gated"
                st["status_text"] = status_label("gated")
                st["ok"] = True
                st["reason"] = m.group(2).strip() or "未实机验证，默认不执行"
                st["account"] = self.label
            return
        m = re.match(r"^\[fail\] 步骤 ([^:]+):\s*(.*)$", ln)
        if m:
            st = self._set_current(m.group(1).strip())
            if st:
                st["status"] = "failed"
                st["status_text"] = status_label("failed")
                st["ok"] = False
                st["reason"] = m.group(2).strip()
                st["account"] = self.label
            return
        m = re.match(r"^\[step\] ([^:]+): ok=(True|False)\s*(.*?)\s*状态=([^\(]+?)\s*\((\d+(?:\.\d+)?)s\)\s*$", ln)
        if m:
            st = self._set_current(m.group(1).strip())
            if st:
                st["ok"] = (m.group(2) == "True")
                label = m.group(4).strip()
                st["status"] = status_from_label(label) or "unknown"
                st["status_text"] = label
                st["reason"] = m.group(3).strip()
                st["elapsed_s"] = float(m.group(5))
                st["account"] = self.label
            return
        if ln.startswith("[pause] 已暂停"):
            if self.status == "running":
                self.status = "paused"

    # ── 控制 ──
    def pause(self):
        with self.lock:
            if self.status not in _ACTIVE or self.stop_requested:
                return False
            if self.pause_requested.is_set():
                return True
            self.pause_requested.set()
        self.log_line("[gui] 收到暂停请求：当前步骤完成后在步骤边界接管等待（可直接操作该账号窗口）")
        return True

    def resume(self):
        with self.lock:
            if not self.pause_requested.is_set() and self.status != "paused":
                return False
            self.pause_requested.clear()
        self.log_line("[gui] 收到继续请求：从下一步重新读取界面状态后继续")
        return True

    def stop(self):
        with self.lock:
            if self.status not in _ACTIVE or self.stop_requested:
                return False
            self.stop_requested = True
            self.pause_requested.clear()
            self._browser_close_event.set()
            loop, task = self.loop, self.task
        self.log_line("[gui] 收到停止请求：正在取消该账号并关闭其窗口...")
        if loop is not None and task is not None:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except Exception:
                pass
        return True

    def close_browser(self):
        with self.lock:
            if not self.browser_open:
                return False
            self._browser_close_event.set()
        self.log_line("[gui] 收到关闭该账号游戏窗口请求")
        return True

    def _on_browser_handle(self, handle):
        with self.lock:
            self.browser_handle = handle
            self.browser_open = True
            self._window_closed_logged = False
            m = (handle or {}).get("metrics") or {}
            if m.get("inner_w") and m.get("inner_h"):
                self.window_actual = {
                    "x": int(m.get("x") or 0), "y": int(m.get("y") or 0),
                    "inner_w": int(m.get("inner_w") or 0), "inner_h": int(m.get("inner_h") or 0),
                    "outer_w": int(m.get("outer_w") or 0), "outer_h": int(m.get("outer_h") or 0),
                    "dpr": float(m.get("dpr") or 1),
                }
        mode_txt = "独立 app 窗口（无地址栏/标签栏）" if (handle or {}).get("app_mode") else "浏览器窗口"
        self.log_line(f"[gui] 游戏窗口保持打开（headless={self.job.headless}，{mode_txt}）："
                      f"可单独暂停/停止/关闭该账号窗口，或直接手动关闭")

    def check_browser_alive(self):
        """窗口关闭检测：浏览器断开/用户手动关窗时更新 browser_open。"""
        handle = self.browser_handle
        if not self.browser_open or not handle:
            return True
        if handle.get("app_mode"):
            alive = window_layout.handle_alive(handle)
        else:
            b = handle.get("browser")
            alive = True
            try:
                if hasattr(b, "is_connected"):
                    alive = bool(b.is_connected())
            except Exception:
                alive = False
        if not alive and self.browser_open:
            with self.lock:
                self.browser_open = False
                logged = self._window_closed_logged
                self._window_closed_logged = True
            if not logged:
                self.log_line("[window] 检测到该账号游戏窗口已关闭（手动关窗或浏览器退出）")
        return alive

    async def _close_handle(self):
        handle = None
        with self.lock:
            handle = self.browser_handle
            was_open = self.browser_open
            self.browser_open = False
            self._browser_close_event.set()
        if not handle:
            if was_open:
                self.log_line("[window] 游戏窗口已关闭")
            return
        ctx = handle.get("context")
        browser = handle.get("browser")
        pw = handle.get("pw")
        owned = bool(handle.get("owned", True))
        if handle.get("app_mode"):
            try:
                await window_layout.close_browser_handle(handle, log=self.log_line)
            except Exception:
                pass
        else:
            try:
                if ctx is not None:
                    await ctx.close()
            except Exception:
                pass
            if owned:
                try:
                    if browser is not None:
                        await browser.close()
                except Exception:
                    pass
                try:
                    if pw is not None:
                        await pw.stop()
                except Exception:
                    pass
        with self.lock:
            self.browser_handle = None
        if was_open and not handle.get("app_mode"):
            self.log_line("[window] 该账号游戏窗口已关闭")

    async def _wait_window(self):
        """任务结束后保持窗口打开，直到用户关闭该窗口或点「关闭窗口」。"""
        while True:
            self.check_browser_alive()
            with self.lock:
                open_now = self.browser_open
                stop_now = self.stop_requested or self.job.stop_requested
                close_req = self._browser_close_event.is_set()
            if not open_now or stop_now or close_req:
                break
            await asyncio.sleep(0.2)
        await self._close_handle()

    async def _pause_gate(self):
        if self.stop_requested or self.job.stop_requested or self._browser_close_event.is_set():
            raise asyncio.CancelledError()
        want = self.pause_requested.is_set() or self.job.pause_requested.is_set()
        if not want:
            return
        with self.lock:
            if self.status not in ("paused",):
                self.status = "paused"
        self.log_line("[pause] 已暂停（接管中）：自动化在步骤边界等待，可直接在该账号窗口手动操作；点「继续」后从下一步重读状态继续")
        while (self.pause_requested.is_set() or self.job.pause_requested.is_set()):
            if self.stop_requested or self.job.stop_requested:
                raise asyncio.CancelledError()
            await asyncio.sleep(0.15)
        if self.stop_requested or self.job.stop_requested:
            raise asyncio.CancelledError()
        with self.lock:
            if self.status == "paused":
                self.status = "running"
        self.log_line("[pause] 已继续：重新读取界面状态后执行下一步")
        await asyncio.sleep(0.3)

    # ── 结果 ──
    def mark_stopped(self, reason="已手动停止"):
        with self.lock:
            if self.status in ("done", "failed", "stopped"):
                return
            self.status = "stopped"
            self.ok = False
            self.reason = reason
            self.finished_ts = time.time()
            for st in self.steps:
                if st.get("status") in ("pending", "running"):
                    st["status"] = "stopped"
                    st["ok"] = False
                    st["reason"] = reason
                    st["status_text"] = status_label("stopped")

    def mark_failed(self, error):
        with self.lock:
            self.status = "failed"
            self.ok = False
            self.error = str(error)
            self.reason = str(error)
            self.finished_ts = time.time()
            for st in self.steps:
                if st.get("status") in ("pending", "running"):
                    st["status"] = "skipped_dependency"
                    st["ok"] = False
                    st["reason"] = f"账号运行异常: {error}"
                    st["status_text"] = status_label("skipped_dependency")

    def apply_result(self, result):
        res = result if isinstance(result, dict) else {}
        with self.lock:
            self.summary = res
            steps = res.get("steps")
            if isinstance(steps, list) and steps:
                by = {s.get("id"): s for s in steps if isinstance(s, dict)}
                for st in self.steps:
                    r = by.get(st["id"])
                    if r:
                        st["ok"] = bool(r.get("ok"))
                        st["status"] = r.get("status") or ("success" if st["ok"] else "failed")
                        st["reason"] = r.get("reason", "")
                        st["elapsed_s"] = r.get("elapsed_s")
                        st["account"] = self.label
            self.finished_ts = time.time()
            self.ok = bool(res.get("ok"))
            if self.stop_requested:
                self.status = "stopped"
                self.ok = False
                self.reason = "已手动停止"
            else:
                self.status = "done" if self.ok else "failed"
                self.reason = res.get("reason") or ("" if self.ok else "存在失败步骤")
            self._load_spend_locked()
            for st in self.steps:
                st["status_text"] = st.get("status_text") or status_label(st.get("status"))

    def _load_spend_locked(self):
        entries, total = [], 0
        try:
            sp = self.out_dir / "spend_entries.json"
            if sp.is_file():
                arr = json.loads(sp.read_text(encoding="utf-8"))
                if isinstance(arr, list):
                    entries = [e for e in arr if isinstance(e, dict)]
        except Exception:
            entries = []
        for e in entries:
            try:
                total += int(round(float(e.get("total") or 0)))
            except (TypeError, ValueError):
                pass
        if not entries and isinstance(self.summary, dict):
            se = self.summary.get("spend_entries")
            if isinstance(se, list):
                entries = [e for e in se if isinstance(e, dict)]
            try:
                total = total or int(self.summary.get("spend_total_diamonds") or 0)
            except (TypeError, ValueError):
                pass
        self._spend_entries = entries
        self._spend_total = total
        p_entries, p_total = [], 0
        try:
            ap = self.out_dir / "auction_entries.json"
            if ap.is_file():
                arr = json.loads(ap.read_text(encoding="utf-8"))
                if isinstance(arr, list):
                    p_entries = [e for e in arr if isinstance(e, dict)]
        except Exception:
            p_entries = []
        if not p_entries and isinstance(self.summary, dict):
            pe = self.summary.get("prestige_entries")
            if isinstance(pe, list):
                p_entries = [e for e in pe if isinstance(e, dict)]
        for e in p_entries:
            try:
                p_total += int(round(float(e.get("total") or 0)))
            except (TypeError, ValueError):
                pass
        if not p_total and isinstance(self.summary, dict):
            try:
                p_total = int(self.summary.get("spend_total_prestige") or 0)
            except (TypeError, ValueError):
                p_total = 0
        self._prestige_entries = p_entries
        self._prestige_total = p_total

    def _rel_out(self):
        try:
            return self.out_dir.resolve().relative_to(self.job.root.resolve()).as_posix()
        except Exception:
            return self.out_dir.name

    def list_screenshots(self, limit=120):
        if not self.out_dir.is_dir():
            return []
        items = []
        try:
            for p in self.out_dir.rglob("*"):
                if not p.is_file() or p.suffix.lower() not in IMAGE_SUFFIXES:
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                rel = p.relative_to(self.out_dir).as_posix()
                parts = rel.split("/")
                step = parts[0] if len(parts) >= 2 else ""
                try:
                    rel_job = p.relative_to(self.job.out_dir).as_posix()
                except Exception:
                    rel_job = f"{self.label}/{rel}"
                items.append({
                    "path": rel_job, "name": p.name, "step": step,
                    "account": self.label, "account_id": self.account_id,
                    "mtime": round(st.st_mtime, 2), "size": st.st_size,
                    "url": f"/api/job/{self.job.id}/shot?path={quote(rel_job)}",
                })
        except OSError:
            return []
        items.sort(key=lambda x: (x["mtime"], x["path"]))
        return items[-limit:]

    def elapsed(self):
        with self.lock:
            end = self.finished_ts or time.time()
        return round(max(0.0, end - (self.started_ts or self.job.started_ts or end)), 2)

    def status_text_label(self):
        return account_status_label(self)

    def snapshot(self, since=0, include_logs=True, include_shots=True, include_steps=True):
        self.check_browser_alive()
        with self.lock:
            logs = [x for x in self.logs if x["seq"] > since] if include_logs else []
            next_seq = self.next_seq
            steps = copy.deepcopy(self.steps)
            status = self.status
            paused = bool(self.pause_requested.is_set() or status == "paused")
            pause_requested = self.pause_requested.is_set()
            stop_requested = self.stop_requested
            browser_open = self.browser_open
            current_step = self.current_step
            current_step_label = self.current_step_label
            summary = copy.deepcopy(self.summary)
            error = self.error
            reason = self.reason
            ok = self.ok
        self.check_browser_alive()
        with self.lock:
            browser_open = self.browser_open
            spend_entries = list(self._spend_entries)
            spend_total = self._spend_total
            prestige_entries = list(self._prestige_entries)
            prestige_total = self._prestige_total
        for st in steps:
            st["status_text"] = st.get("status_text") or status_label(st.get("status"))
        counts = _step_counts(steps)
        done = counts["success"] + counts["skipped"] + counts["failed"]
        total = len(steps)
        shots = self.list_screenshots() if include_shots else []
        latest_shot = shots[-1] if shots else None
        elapsed_s = self.elapsed()
        snap = {
            "id": self.account_id,
            "account_id": self.account_id,
            "label": self.label,
            "alias": self.alias,
            "group": self.group,
            "index": self.index,
            "note": self.note,
            "link_masked": self.link_masked,
            "status": status,
            "status_text": account_status_label(self),
            "running": status in _ACTIVE,
            "paused": paused,
            "pause_requested": pause_requested,
            "stop_requested": stop_requested,
            "browser_open": browser_open,
            "window": copy.deepcopy(self.window),
            "window_actual": copy.deepcopy(self.window_actual),
            "current_step": current_step,
            "current_step_label": current_step_label,
            "elapsed_s": elapsed_s,
            "progress": {"done": done, "total": total,
                         "pct": int(round(done * 100 / total)) if total else 0},
            "step_counts": counts,
            "counts": {"success": counts["success"], "skipped": counts["skipped"],
                       "failed": counts["failed"]},
            "ok": ok,
            "error": error,
            "reason": reason,
            "out_dir_rel": self._rel_out(),
            "spend_entries": spend_entries,
            "spend_total_diamonds": spend_total,
            "spend_entries_count": len(spend_entries),
            "prestige_entries": prestige_entries,
            "spend_total_prestige": prestige_total,
            "prestige_entries_count": len(prestige_entries),
            "shot_count": len(shots),
            "last_log": logs[-1]["line"] if logs else "",
            "last_log_t": logs[-1]["t"] if logs else None,
        }
        if include_logs:
            snap["logs"] = logs
            snap["next_seq"] = next_seq
        if include_shots:
            snap["screenshots"] = shots
            snap["latest_shot"] = latest_shot
        if include_steps:
            snap["steps"] = steps
            snap["summary"] = summary
        return snap

    def result_record(self):
        snap = self.snapshot(include_logs=False, include_shots=False, include_steps=False)
        res = {
            "label": self.label, "account_id": self.account_id, "alias": self.alias,
            "group": self.group, "index": self.index,
            "status": snap["status"], "status_text": snap["status_text"], "ok": bool(self.ok),
            "error": self.error, "reason": self.reason,
            "elapsed_s": snap["elapsed_s"],
            "steps_total": snap["progress"]["total"],
            "steps_ok": snap["progress"]["done"] - snap["counts"]["failed"],
            "steps_success": snap["counts"]["success"],
            "steps_skipped": snap["counts"]["skipped"],
            "steps_failed": snap["counts"]["failed"],
            "failed_ids": [s["id"] for s in self.steps
                           if s.get("ok") is False and s.get("status") not in
                           ("skipped_dependency", "stopped")],
            "status_counts": self._status_counts(),
            "spend_total_diamonds": snap["spend_total_diamonds"],
            "spend_entries_count": snap["spend_entries_count"],
            "spend_total_prestige": snap["spend_total_prestige"],
            "prestige_entries_count": snap["prestige_entries_count"],
            "out_dir_rel": snap["out_dir_rel"],
            "counts": snap["counts"],
        }
        return res

    def _status_counts(self):
        counts = {}
        for st in self.steps:
            k = st.get("status") or "unknown"
            counts[k] = counts.get(k, 0) + 1
        return counts


class ParallelJob:
    """多账号并发任务（兼容 Job 的 snapshot/controls 接口，供 GUI 轮询与操作）。"""

    def __init__(self, jid, mode, order, meta_by_id, out_dir, headless=True, channel=None,
                 accounts_spec=None, concurrency=DEFAULT_CONCURRENCY, step_interval_s=0.0,
                 entry_retries=2, entry_retry_delay_s=5.0, source="manual", on_finish=None,
                 keep_browser_open=None, confirm_spend=False, links_path=None,
                 account_store=None, root=None, layout_cfg=None):
        from .server import app_root
        self.id = jid
        self.mode = mode
        self.order = list(order)
        self.meta_by_id = meta_by_id or {}
        self.root = Path(root) if root is not None else app_root()
        self.out_dir = Path(out_dir)
        self.headless = bool(headless)
        self.channel = channel or None
        self.concurrency = max(1, min(MAX_CONCURRENCY, int(concurrency or DEFAULT_CONCURRENCY)))
        self.concurrency_warning = concurrency_warning(self.concurrency)
        self.step_interval_s = float(step_interval_s or 0.0)
        self.entry_retries = int(entry_retries)
        self.entry_retry_delay_s = float(entry_retry_delay_s)
        self.source = source or "manual"
        self.on_finish = on_finish
        self.links_path = Path(links_path) if links_path else (self.root / "链接.txt")
        self.account_store = account_store
        self.confirm_spend = bool(confirm_spend)
        self.keep_browser_open = (bool(mode == "real" and not self.headless)
                                  if keep_browser_open is None else bool(keep_browser_open))
        self.status = "queued"
        self.started_ts = time.time()
        self.created_at = self.started_ts
        self.finished_ts = None
        self.errors = ""
        self.error = ""
        self.stop_requested = False
        self.pause_requested = threading.Event()
        self.logs = []
        self.next_seq = 1
        self.lock = threading.RLock()
        self.summary = None
        self._loop = None
        self._task = None
        self._thread = None
        self._finalized = False
        specs = list(accounts_spec or [])
        self.runs = [AccountRun(s, i, self, self.order, self.meta_by_id)
                     for i, s in enumerate(specs, 1)]
        self.run_by_id = {r.account_id: r for r in self.runs}
        # 独立 app 窗口布局（无头模式不涉及布局）
        from .. import window_layout as _wl
        self.layout_cfg = _wl.normalize_layout(
            layout_cfg if layout_cfg is not None else _wl.load_layout())
        self.screen = _wl.detect_work_area(self.layout_cfg)
        self.window_plan = []
        if not self.headless and self.runs:
            keys = [r.account_id for r in self.runs]
            saved = _wl.load_positions(self.root) if self.layout_cfg.get("remember_positions") else {}
            entries = _wl.layout_for_accounts(len(self.runs), self.layout_cfg, self.screen,
                                              keys=keys, saved=saved)
            self.window_plan = entries
            for r, e in zip(self.runs, entries):
                r.window = {k: e[k] for k in ("key", "x", "y", "width", "height",
                                              "row", "column", "index", "source")}
            if self.layout_cfg.get("remember_positions"):
                _wl.save_positions(self.root, self.screen,
                                   {e["key"]: e for e in entries})
        self._window_waiters = []
        self.steps = [
            {"id": sid, "label": (self.meta_by_id.get(sid) or {}).get("label", sid),
             "status": "pending", "ok": None, "reason": "", "elapsed_s": None, "account": ""}
            for sid in self.order
        ]
        self.current_account = ""
        self.current_step = ""
        self.current_step_label = ""

    # ── 日志聚合 ──
    def log_line(self, *args):
        text = mask_secrets(" ".join(str(x) for x in args))
        with self.lock:
            for ln in (text.splitlines() or [""]):
                self.logs.append({"seq": self.next_seq,
                                  "t": round(time.time() - self.started_ts, 2), "line": ln})
                self.next_seq += 1
            if len(self.logs) > MAX_LOGS:
                del self.logs[: len(self.logs) - MAX_LOGS]

    def _aggregate_log(self, acc, text):
        prefix = f"[{acc.alias}] " if len(self.runs) > 1 else ""
        lines = text.splitlines() or [""]
        with self.lock:
            for ln in lines:
                self.logs.append({"seq": self.next_seq,
                                  "t": round(time.time() - self.started_ts, 2),
                                  "line": prefix + mask_secrets(ln)})
                self.next_seq += 1
            if len(self.logs) > MAX_LOGS:
                del self.logs[: len(self.logs) - MAX_LOGS]

    # ── 兼容属性 ──
    @property
    def browser_open(self):
        return any(a.browser_open for a in self.runs)

    @property
    def paused(self):
        active = [a for a in self.runs if a.status in _ACTIVE]
        if active and all(a.status == "paused" for a in active):
            return True
        if self.pause_requested.is_set() and active and not any(a.status == "running" for a in active):
            return True
        return False

    @property
    def running(self):
        return self.status in _ACTIVE

    @property
    def status_label(self):
        return ACCOUNT_STATUS_TEXT.get(self.status, self.status)

    # ── 控制（全体） ──
    def start(self):
        self._thread = threading.Thread(target=self._run, name=f"replica-gui-parallel-{self.id}",
                                        daemon=True)
        self._thread.start()

    def pause(self):
        with self.lock:
            if self.status not in _ACTIVE or self.stop_requested:
                return False
            first = not self.pause_requested.is_set()
            self.pause_requested.set()
        if first:
            self.log_line("[gui] 收到全部暂停请求：各账号在当前步骤结束后进入接管等待")
        for a in self.runs:
            a.pause()
        return True

    def resume(self):
        with self.lock:
            if not self.pause_requested.is_set() and not any(
                    a.pause_requested.is_set() or a.status == "paused" for a in self.runs):
                return False
            first = self.pause_requested.is_set()
            self.pause_requested.clear()
        if first:
            self.log_line("[gui] 收到全部继续请求：各暂停账号从下一步重新读取界面状态后继续")
        for a in self.runs:
            a.resume()
        return True

    def stop(self):
        with self.lock:
            if self.status not in _ACTIVE or self.stop_requested:
                return False
            self.stop_requested = True
            self.pause_requested.clear()
            loop, task = self._loop, self._task
        self.log_line("[gui] 收到全部停止请求：正在取消所有账号并关闭各自窗口...")
        for a in self.runs:
            a.stop()
        if loop is not None and task is not None:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except Exception:
                pass
        return True

    def close_browser(self):
        closed = False
        for a in self.runs:
            if a.browser_open:
                a.close_browser()
                closed = True
        if closed:
            self.log_line("[gui] 收到关闭全部账号窗口请求")
        return closed

    # ── 单账号控制 ──
    def get_account(self, account_id):
        return self.run_by_id.get(str(account_id))

    def account_pause(self, account_id):
        acc = self.get_account(account_id)
        return bool(acc and acc.pause())

    def account_resume(self, account_id):
        acc = self.get_account(account_id)
        return bool(acc and acc.resume())

    def account_stop(self, account_id):
        acc = self.get_account(account_id)
        return bool(acc and acc.stop())

    def account_close_browser(self, account_id):
        acc = self.get_account(account_id)
        return bool(acc and acc.close_browser())

    def account_snapshot(self, account_id, since=0):
        acc = self.get_account(account_id)
        if acc is None:
            return None
        return acc.snapshot(since=since, include_logs=True, include_shots=True, include_steps=True)

    # ── 执行 ──
    def _write_plan(self):
        self.out_dir.mkdir(parents=True, exist_ok=True)
        plan_accounts = []
        for a in self.runs:
            plan_accounts.append({
                "label": a.label, "account_id": a.account_id, "alias": a.alias,
                "group": a.group, "index": a.index, "link_redacted": "<redacted>",
                "isolated": "playwright-browser-context-window-per-account",
            })
        plan = {
            "parallel": True, "dry_run": self.mode == "dry_run",
            "concurrency": self.concurrency, "max_concurrency": MAX_CONCURRENCY,
            "concurrency_warning": self.concurrency_warning,
            "accounts_total": len(self.runs), "accounts": plan_accounts,
            "selected": self.order, "step_interval_s": self.step_interval_s,
            "entry_retries": self.entry_retries, "entry_retry_delay_s": self.entry_retry_delay_s,
            "confirm_spend": self.confirm_spend,
            "app_mode": not self.headless,
            "window_layout": self.layout_cfg,
            "screen": self.screen,
            "window_plan": self.window_plan,
        }
        _write_json(self.out_dir / "plan.json", plan)
        _write_json(self.out_dir / "accounts_plan.json", plan_accounts)
        _write_json(self.out_dir / "request.json", {
            "mode": self.mode, "order": self.order, "headless": self.headless,
            "show_window": not self.headless, "keep_browser_open": self.keep_browser_open,
            "app_mode": not self.headless, "window_layout": self.layout_cfg,
            "window_plan": self.window_plan,
            "channel": self.channel, "concurrency": self.concurrency,
            "concurrency_warning": self.concurrency_warning,
            "account_ids": [a.account_id for a in self.runs],
            "accounts": plan_accounts,
            "step_interval_s": self.step_interval_s, "entry_retries": self.entry_retries,
            "entry_retry_delay_s": self.entry_retry_delay_s, "source": self.source,
            "confirm_spend": self.confirm_spend,
            "links_file": self.links_path.name if self.links_path else "",
            "policy": {"allow_paid": False, "allow_purchase_related": False,
                       "allow_consumable": False,
                       "spend_permit": "diamond_spend_cfg (default disabled)"},
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        })

    def _window_args(self, acc):
        """兼容保留：app 模式不再通过 Playwright launch args 传窗口位置（由 app_window 控制）。"""
        return None

    def _app_window(self, acc):
        if self.headless or not acc.window:
            return None
        return {"x": int(acc.window.get("x") or 0), "y": int(acc.window.get("y") or 0),
                "width": int(acc.window.get("width") or 273),
                "height": int(acc.window.get("height") or 519)}

    async def _run_account(self, acc):
        from ..daily import daily_run
        from ..daily.framework import SafetyPolicy
        acc.out_dir.mkdir(parents=True, exist_ok=True)
        acc.loop = self._loop
        acc.task = asyncio.current_task()
        keep_i = bool(self.keep_browser_open and self.mode == "real"
                      and not acc.stop_requested and not self.headless)
        policy = SafetyPolicy(allow_purchase_related=False, allow_consumable=False, allow_paid=False)
        return await daily_run._run_daily_session(
            acc.link, out_dir=str(acc.out_dir), headless=self.headless,
            dry_run=(self.mode == "dry_run"), order=self.order, policy=policy,
            unlock_gated=False, log=acc.log_line, browser=None, account_label=acc.label,
            channel=self.channel,
            step_interval_s=self.step_interval_s, entry_retries=self.entry_retries,
            entry_retry_delay_s=self.entry_retry_delay_s,
            keep_browser_open=keep_i,
            on_browser=acc._on_browser_handle if keep_i else None,
            pause_gate=acc._pause_gate, confirm_spend=self.confirm_spend,
            browser_args=None, app_window=self._app_window(acc),
        )

    # ── 窗口布局应用 / 重新平铺 ──
    def apply_window_layout(self, retile=False, cfg=None, timeout=20.0):
        """把当前「窗口布局」设置应用到已打开窗口；retile=True 忽略记住位置重新计算网格。"""
        if self.headless:
            return {"ok": False, "applied": 0, "error": "无头模式不涉及窗口布局"}
        loop = self._loop
        if loop is None or loop.is_closed():
            return {"ok": False, "applied": 0, "error": "当前没有可操作的运行事件循环（窗口可能已关闭）"}
        try:
            fut = asyncio.run_coroutine_threadsafe(self._apply_window_layout_async(retile, cfg), loop)
            return fut.result(timeout=timeout)
        except Exception as e:
            return {"ok": False, "applied": 0, "error": mask_secrets(f"{type(e).__name__}: {e}")}

    async def _apply_window_layout_async(self, retile=False, cfg=None):
        cfg = window_layout.normalize_layout(cfg if cfg is not None else self.layout_cfg)
        open_runs = [a for a in self.runs
                     if a.browser_open and a.browser_handle and a.browser_handle.get("page")]
        # 优先用已打开窗口实测的屏幕可用区域与外框尺寸
        screen = dict(self.screen or {})
        frame = None
        if open_runs:
            try:
                m = await window_layout.page_metrics(open_runs[0].browser_handle["page"])
                if m.get("avail_w", 0) > 0 and m.get("avail_h", 0) > 0:
                    screen = {"x": 0, "y": 0, "width": int(m["avail_w"]),
                              "height": int(m["avail_h"]), "source": "window-metrics"}
                frame = window_layout.frame_from_metrics(m)
            except Exception:
                pass
        keys = [a.account_id for a in self.runs]
        saved = window_layout.load_positions(self.root) if (cfg.get("remember_positions") and not retile) else {}
        entries = window_layout.layout_for_accounts(len(self.runs), cfg, screen, keys=keys,
                                                    saved=saved, force_grid=bool(retile),
                                                    frame=frame)
        by_id = {e["key"]: e for e in entries}
        self.layout_cfg = cfg
        self.screen = screen
        self.window_plan = entries
        for a in self.runs:
            e = by_id.get(a.account_id)
            if e:
                a.window = {k: e[k] for k in ("key", "x", "y", "width", "height",
                                              "row", "column", "index", "source")}
        if not cfg.get("remember_positions") and not retile:
            self.log_line("[window] 未开启「记住上次位置」：本次按网格重新应用，不写入上次位置")
        applied = 0
        details = []
        for a in open_runs:
            e = by_id.get(a.account_id)
            if not e:
                continue
            self.log_line(f"[window] {'重新平铺' if retile else '应用布局'}：{a.alias} -> ({e['x']},{e['y']}) "
                          f"内容目标 {e['width']}×{e['height']}")
            res = await window_layout.apply_bounds_to_handle(
                a.browser_handle, e["x"], e["y"], e["width"], e["height"], log=a.log_line)
            m = res.get("metrics") or {}
            if m.get("inner_w") and m.get("inner_h"):
                a.window_actual = {"x": int(m.get("x") or 0), "y": int(m.get("y") or 0),
                                   "inner_w": int(m.get("inner_w") or 0),
                                   "inner_h": int(m.get("inner_h") or 0),
                                   "outer_w": int(m.get("outer_w") or 0),
                                   "outer_h": int(m.get("outer_h") or 0),
                                   "dpr": float(m.get("dpr") or 1)}
            if res.get("ok"):
                applied += 1
            details.append({"account_id": a.account_id, "alias": a.alias,
                            "x": e["x"], "y": e["y"], "width": e["width"], "height": e["height"],
                            "ok": bool(res.get("ok")), "error": res.get("error", ""),
                            "metrics": m})
        if cfg.get("remember_positions"):
            window_layout.save_positions(self.root, screen,
                                         {e["key"]: e for e in entries})
        if not open_runs:
            self.log_line("[window] 当前没有已打开的游戏窗口；布局设置已保存，下次运行生效")
        else:
            self.log_line(f"[window] {'重新平铺' if retile else '应用布局'}完成：{applied}/{len(open_runs)} 个窗口")
        return {"ok": True, "applied": applied, "total_open": len(open_runs),
                "retile": bool(retile), "windows": details,
                "plan": entries, "screen": screen, "layout": cfg}

    # ── 快捷隐藏悬浮条（即时生效） ──
    def quick_hide_floating(self, timeout=15.0):
        if self.headless:
            return {"ok": True, "applied": 0, "total_open": 0, "message": "无头模式不涉及网页外壳"}
        loop = self._loop
        if loop is None or loop.is_closed():
            return {"ok": True, "applied": 0, "total_open": 0,
                    "message": "当前没有已打开的游戏窗口（快捷隐藏悬浮条将在下次运行时随纯净模式生效）"}
        try:
            fut = asyncio.run_coroutine_threadsafe(self._quick_hide_floating_async(), loop)
            return fut.result(timeout=timeout)
        except Exception as e:
            return {"ok": True, "applied": 0, "total_open": 0,
                    "error": mask_secrets(f"{type(e).__name__}: {e}")}

    async def _quick_hide_floating_async(self):
        from .. import pure_view
        open_runs = [a for a in self.runs
                     if a.browser_open and a.browser_handle and a.browser_handle.get("page")]
        applied = 0
        for a in open_runs:
            st = await pure_view.quick_hide_page(a.browser_handle["page"])
            if isinstance(st, dict) and st.get("quickHide"):
                applied += 1
                a.log_line("[view] 收到快捷隐藏悬浮条请求：已即时隐藏悬浮条/工具栏/广告等非游戏元素")
        if open_runs:
            self.log_line(f"[view] 快捷隐藏悬浮条完成：{applied}/{len(open_runs)} 个窗口")
        else:
            self.log_line("[view] 当前没有已打开的游戏窗口；快捷隐藏悬浮条未执行")
        return {"ok": True, "applied": applied, "total_open": len(open_runs),
                "message": (f"已即时隐藏 {applied} 个窗口的悬浮条/工具栏" if open_runs
                            else "当前没有已打开的游戏窗口")}

    def _run(self):
        loop = None
        started = time.time()
        self.started_ts = started
        try:
            self._write_plan()
            self.status = "running"
            self.log_line(
                f"[gui] 并行任务启动 mode={self.mode} accounts={len(self.runs)} "
                f"concurrency={self.concurrency} steps={len(self.order)} "
                f"headless={self.headless} show_window={not self.headless} "
                f"keep_browser_open={self.keep_browser_open} channel={self.channel or 'chromium'} "
                f"confirm_spend={self.confirm_spend} source={self.source}"
            )
            if self.concurrency_warning:
                self.log_line("[gui] 注意：" + self.concurrency_warning)
            if not self.headless:
                wl = self.layout_cfg
                sz = window_layout.effective_size(wl)
                self.log_line(
                    f"[window] 窗口布局：app 模式（无地址栏/标签栏），内容 {sz[0]}×{sz[1]}（{wl['width']}×{wl['height']}×{wl['scale']:g}），"
                    f"间距 {wl['gap']}，边距 {wl['margin']}，列数 {wl['columns'] or '自动'}，方向 {window_layout.DIRECTIONS.get(wl['direction'], wl['direction'])}，"
                    f"记住位置={'是' if wl['remember_positions'] else '否'}，屏幕可用区 {self.screen.get('width')}×{self.screen.get('height')}，"
                    f"共 {len(self.window_plan)} 个窗口")
                for e in self.window_plan:
                    self.log_line(f"[window] 预分配位置：{e['index']} -> ({e['x']},{e['y']}) {e['width']}×{e['height']} "
                                  f"第{e['row'] + 1}行第{e['column'] + 1}列（{e.get('source')}）")

            async def _main():
                self._task = asyncio.current_task()
                sem = asyncio.Semaphore(self.concurrency)

                async def run_one(acc):
                    async with sem:
                        if self.stop_requested or acc.stop_requested:
                            acc.mark_stopped("未开始（已停止）")
                            return
                        acc.started_ts = time.time()
                        acc.status = "running"
                        acc.loop = loop
                        acc.task = asyncio.current_task()
                        acc.log_line(
                            f"[gui] 账号开始运行 alias={acc.alias} group={acc.group} label={acc.label} "
                            f"并发={self.concurrency}")
                        try:
                            res = await self._run_account(acc)
                            acc.apply_result(res)
                            acc.log_line(
                                f"[gui] 账号运行结束 status={acc.status} ok={acc.ok} elapsed={acc.elapsed()}s")
                        except asyncio.CancelledError:
                            acc.mark_stopped("已手动停止")
                            acc.log_line("[gui] 账号已停止（任务取消，浏览器上下文已关闭）")
                        except Exception as e:
                            acc.mark_failed(f"{type(e).__name__}: {mask_secrets(e)}")
                            acc.log_line(f"[gui] 账号运行异常: {acc.error}")
                        finally:
                            acc.task = None
                            if (keep_ok := (self.keep_browser_open and acc.browser_open
                                            and not acc.stop_requested and not self.stop_requested)):
                                self._window_waiters.append(asyncio.create_task(acc._wait_window()))
                            elif acc.browser_open or acc.browser_handle is not None:
                                try:
                                    await acc._close_handle()
                                except Exception:
                                    pass
                        if self.account_store is not None:
                            try:
                                rec = acc.result_record()
                                self.account_store.record_last_run(
                                    acc.account_id, status=rec["status"], ok=rec["ok"],
                                    elapsed_s=rec["elapsed_s"], out_dir_rel=rec["out_dir_rel"],
                                    spend_total_diamonds=rec["spend_total_diamonds"],
                                    steps_ok=rec["steps_success"], steps_failed=rec["steps_failed"],
                                    steps_skipped=rec["steps_skipped"])
                            except Exception:
                                pass

                tasks = [asyncio.create_task(run_one(acc)) for acc in self.runs]
                try:
                    await asyncio.gather(*tasks, return_exceptions=True)
                except asyncio.CancelledError:
                    for t in tasks:
                        if not t.done():
                            t.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    self.log_line("[gui] 并行任务已停止")
                    raise
                self._finalize(stopped=bool(self.stop_requested))
                return True

            loop = asyncio.new_event_loop()
            self._loop = loop
            asyncio.set_event_loop(loop)
            loop.run_until_complete(_main())
            # 保持窗口打开等待关闭（与单账号 v1.6 一致）
            if self._window_waiters and not self.stop_requested:
                n = sum(1 for a in self.runs if a.browser_open)
                self.log_line(f"[gui] 任务结束但 {n} 个账号窗口保持打开：可分别「关闭窗口」或点「关闭全部窗口」")
                try:
                    loop.run_until_complete(asyncio.gather(*self._window_waiters,
                                                           return_exceptions=True))
                except Exception:
                    pass
            self._finalize(stopped=bool(self.stop_requested))
        except asyncio.CancelledError:
            self.log_line("[gui] 并行任务已取消")
            self._finalize(stopped=True)
        except Exception as e:
            self.error = mask_secrets(f"{type(e).__name__}: {e}")
            self.errors = self.error
            self.status = "failed"
            self.log_line("[gui] 并行任务异常: " + self.error)
            self._finalize(stopped=False)
        finally:
            if loop is not None:
                for a in self.runs:
                    if a.browser_open or a.browser_handle is not None:
                        try:
                            loop.run_until_complete(a._close_handle())
                        except Exception:
                            pass
                try:
                    asyncio.set_event_loop(None)
                except Exception:
                    pass
                try:
                    loop.close()
                except Exception:
                    pass
            self._loop = None
            self._task = None

    def _finalize(self, stopped=False):
        with self.lock:
            if self._finalized:
                return
            self._finalized = True
            if self.finished_ts is None:
                self.finished_ts = time.time()
            if self.status in _ACTIVE or self.status == "queued":
                self.status = "stopped" if stopped else "done"
        results = [a.result_record() for a in self.runs]
        entries = []
        seen = set()
        p_entries = []
        seen_p = set()
        for a in self.runs:
            for e in a._spend_entries:
                sig = json.dumps(e, ensure_ascii=False, sort_keys=True)
                if sig not in seen:
                    seen.add(sig)
                    entries.append(e)
            for e in a._prestige_entries:
                ee = dict(e)
                ee.setdefault("currency", "prestige")
                ee.setdefault("currency_label", "威望")
                sig = json.dumps(ee, ensure_ascii=False, sort_keys=True)
                if sig not in seen_p:
                    seen_p.add(sig)
                    p_entries.append(ee)
        status_counts = {}
        for r in results:
            for k, v in (r.get("status_counts") or {}).items():
                try:
                    status_counts[k] = status_counts.get(k, 0) + int(v)
                except (TypeError, ValueError):
                    continue
        failed = [r for r in results if not r.get("ok")]
        agg = {
            "ok": len(failed) == 0 and all(r.get("status") != "stopped" for r in results),
            "dry_run": self.mode == "dry_run",
            "multi_account": len(results) > 1,
            "parallel": True,
            "concurrency": self.concurrency,
            "concurrency_warning": self.concurrency_warning,
            "accounts_total": len(results),
            "accounts_ok": sum(1 for r in results if r.get("ok")),
            "accounts_failed": len(failed),
            "failed_accounts": [r.get("alias") or r.get("label") for r in failed],
            "steps_total": sum(int(r.get("steps_total") or 0) for r in results),
            "steps_ok": sum(int(r.get("steps_ok") or 0) for r in results),
            "steps_success": sum(int(r.get("steps_success") or 0) for r in results),
            "steps_skipped": sum(int(r.get("steps_skipped") or 0) for r in results),
            "steps_failed": sum(int(r.get("steps_failed") or 0) for r in results),
            "steps_already_done": sum(
                int((r.get("status_counts") or {}).get("already_done", 0))
                + int((r.get("status_counts") or {}).get("already_clean", 0)) for r in results),
            "failed_ids": [sid for r in results for sid in (r.get("failed_ids") or [])],
            "status_counts": status_counts,
            "elapsed_s": round((self.finished_ts or time.time()) - self.started_ts, 2),
            "accounts": results,
            "spend_entries": entries,
            "spend_total_diamonds": sum(int(r.get("spend_total_diamonds") or 0) for r in results),
            "prestige_entries": p_entries,
            "spend_total_prestige": sum(int(r.get("spend_total_prestige") or 0) for r in results),
            "selected": self.order,
            "reason": "已停止" if stopped else ("" if not failed else f"{len(failed)} 个账号存在失败/停止"),
        }
        self.summary = agg
        try:
            _write_json(self.out_dir / "summary.json", agg)
            _write_json(self.out_dir / "spend_entries.json", entries)
            _write_json(self.out_dir / "auction_entries.json", p_entries)
            report_mod.write_reports(self.out_dir)
        except Exception as e:
            self.log_line(f"[gui] 写汇总/报告失败: {type(e).__name__}: {mask_secrets(e)}")
        if self.on_finish is not None:
            try:
                self.on_finish(self)
            except Exception:
                pass

    # ── 视图 ──
    def _focus_account(self):
        with self.lock:
            for a in self.runs:
                if a.status in _ACTIVE:
                    return a
            for a in self.runs:
                if a.status == "paused":
                    return a
        return self.runs[0] if self.runs else None

    def list_screenshots(self, limit=400):
        if not self.out_dir.is_dir():
            return []
        items = []
        try:
            for p in self.out_dir.rglob("*"):
                if not p.is_file() or p.suffix.lower() not in IMAGE_SUFFIXES:
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                rel = p.relative_to(self.out_dir).as_posix()
                parts = rel.split("/")
                if len(parts) >= 3 and parts[0].startswith("account_"):
                    account, step = parts[0], parts[1]
                elif len(parts) >= 2:
                    account, step = "", parts[0]
                else:
                    account, step = "", ""
                items.append({
                    "path": rel, "name": p.name, "step": step, "account": account,
                    "mtime": round(st.st_mtime, 2), "size": st.st_size,
                    "url": f"/api/job/{self.id}/shot?path={quote(rel)}",
                })
        except OSError:
            return []
        items.sort(key=lambda x: (x["mtime"], x["path"]))
        return items[-limit:]

    def _rel_out(self):
        try:
            return self.out_dir.resolve().relative_to(self.root.resolve()).as_posix()
        except Exception:
            return str(self.out_dir)

    def snapshot(self, since=0):
        with self.lock:
            logs = [x for x in self.logs if x["seq"] > since]
            next_seq = self.next_seq
            base_status = self.status
            stop_requested = self.stop_requested
            pause_requested = self.pause_requested.is_set()
            summary = copy.deepcopy(self.summary)
            error = self.error
        for a in self.runs:
            a.check_browser_alive()
        accounts = [a.snapshot(include_logs=False, include_shots=True, include_steps=False)
                    for a in self.runs]
        focus = self._focus_account()
        focus_full = focus.snapshot(include_logs=False, include_shots=True, include_steps=True) \
            if focus is not None else None
        steps = focus_full["steps"] if focus_full else copy.deepcopy(self.steps)
        for st in steps:
            st["status_text"] = st.get("status_text") or status_label(st.get("status"))
        paused = self.paused
        status = base_status
        if status in _ACTIVE:
            status = "paused" if paused else "running"
        all_shots = self.list_screenshots()
        entries = (summary or {}).get("spend_entries") if isinstance(summary, dict) else None
        if not entries:
            entries = []
            for a in self.runs:
                entries.extend(a._spend_entries)
        total_spend = 0
        for e in entries:
            try:
                total_spend += int(round(float(e.get("total") or 0)))
            except (TypeError, ValueError):
                pass
        if not total_spend and isinstance(summary, dict):
            try:
                total_spend = int(summary.get("spend_total_diamonds") or 0)
            except (TypeError, ValueError):
                total_spend = 0
        p_entries = []
        seen_p = set()
        for a in self.runs:
            for e in a._prestige_entries:
                ee = dict(e)
                ee.setdefault("currency", "prestige")
                ee.setdefault("currency_label", "威望")
                sig = json.dumps(ee, ensure_ascii=False, sort_keys=True)
                if sig not in seen_p:
                    seen_p.add(sig)
                    p_entries.append(ee)
        p_total = sum(int(a._prestige_total or 0) for a in self.runs)
        if not p_total and isinstance(summary, dict):
            try:
                p_total = int(summary.get("spend_total_prestige") or 0)
            except (TypeError, ValueError):
                p_total = 0
        return {
            "id": self.id,
            "parallel": True,
            "mode": self.mode,
            "mode_text": mode_label(self.mode),
            "status": status,
            "status_text": ACCOUNT_STATUS_TEXT.get(status, status_label(status)),
            "running": status in _ACTIVE,
            "paused": paused,
            "pause_requested": pause_requested,
            "browser_open": self.browser_open,
            "keep_browser_open": self.keep_browser_open,
            "stop_requested": stop_requested,
            "order": self.order,
            "headless": self.headless,
            "show_window": not self.headless,
            "app_mode": not self.headless,
            "window_layout": self.layout_cfg,
            "window_plan": self.window_plan,
            "screen": self.screen,
            "channel": self.channel or "",
            "account_switch": True,
            "step_interval_s": self.step_interval_s,
            "entry_retries": self.entry_retries,
            "entry_retry_delay_s": self.entry_retry_delay_s,
            "source": self.source,
            "started_at": self.created_at,
            "elapsed_s": round((self.finished_ts or time.time()) - self.started_ts, 2),
            "current_account": focus.label if focus else "",
            "current_step": focus_full["current_step"] if focus_full else "",
            "current_step_label": focus_full["current_step_label"] if focus_full else "",
            "out_dir": str(self.out_dir),
            "out_dir_rel": self._rel_out(),
            "logs": logs,
            "next_seq": next_seq,
            "steps": steps,
            "summary": summary,
            "error": error,
            "screenshots": all_shots,
            "latest_shot": all_shots[-1] if all_shots else None,
            "shot_count": len(all_shots),
            "confirm_spend": self.confirm_spend,
            "spend_entries": entries,
            "spend_total_diamonds": total_spend,
            "prestige_entries": p_entries,
            "spend_total_prestige": p_total,
            "accounts": accounts,
            "accounts_total": len(accounts),
            "accounts_ok": sum(1 for a in accounts if a.get("ok")),
            "accounts_failed": sum(1 for a in accounts if a.get("status") in ("failed", "stopped")),
            "concurrency": self.concurrency,
            "max_concurrency": MAX_CONCURRENCY,
            "concurrency_warning": self.concurrency_warning,
            "focus_account_id": focus.account_id if focus else "",
        }


# ────────────────────────── 离线自检 ──────────────────────────

def self_test():
    """离线自检：并发 dry-run 多账号、独立目录/日志/汇总、脱敏、控制与计数。"""
    import tempfile
    from ..daily.daily_run import select_steps, STEP_DEFS

    ok = True
    details = []

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append(msg)
        else:
            ok = False
            details.append("FAIL: " + msg)

    check(MAX_CONCURRENCY == 6 and DEFAULT_CONCURRENCY == 2
          and "并发 5 较高" in concurrency_warning(5) and concurrency_warning(4) == "",
          "并发默认 2 / 上限 6 / >4 输出内存与 CPU 提醒")
    counts = _step_counts([
        {"status": "success", "ok": True}, {"status": "skipped_no_entry", "ok": True},
        {"status": "failed", "ok": False}, {"status": "pending", "ok": None},
        {"status": "planned", "ok": True}, {"status": "gated", "ok": True},
    ])
    check(counts == {"success": 1, "skipped": 3, "failed": 1, "pending": 1},
          "步骤计数区分成功/跳过/失败/等待")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        out_dir = root / "open_verify" / "gui_dry_parallel"
        order = select_steps(order=["entry", "sign", "auction_buy"])
        meta = {sid: {"label": STEP_DEFS[sid]["label"]} for sid in order}
        specs = [
            {"id": "acc_a", "alias": "主号", "group": "主群", "link": "https://example.invalid/?token=SECRET_A",
             "link_fp": "f1", "link_masked": "https://example.invalid/?token=***"},
            {"id": "acc_b", "alias": "小号", "group": "小群", "link": "https://example.invalid/?token=SECRET_B",
             "link_fp": "f2", "link_masked": "https://example.invalid/?token=***"},
            {"id": "acc_c", "alias": "备用", "group": "主群", "link": "https://example.invalid/?token=SECRET_C",
             "link_fp": "f3", "link_masked": "https://example.invalid/?token=***"},
        ]
        job = ParallelJob("gui_dry_test_01", "dry_run", order, meta, out_dir, headless=True,
                          accounts_spec=specs, concurrency=2, root=root)
        job.start()
        job._thread.join(timeout=20)
        check(not job._thread.is_alive() and job.summary is not None, "并发 dry-run 任务线程结束并产出汇总")
        snap = job.snapshot()
        check(len(snap["accounts"]) == 3 and snap["parallel"] and snap["concurrency"] == 2
              and snap["accounts_total"] == 3, "多账号快照含 3 个账号且带并发数")
        check(all(a["status"] == "done" for a in snap["accounts"])
              and all(a["progress"]["total"] == len(order) for a in snap["accounts"]),
              "每个账号独立完成 dry-run 且进度/步骤齐全")
        check(all((out_dir / f"account_{i:02d}" / "summary.json").is_file() for i in (1, 2, 3)),
              "每账号独立输出目录 account_01..03/summary.json")
        check({a["alias"] for a in snap["summary"]["accounts"]} == {"主号", "小号", "备用"}
              and all(a["group"] in ("主群", "小群") for a in snap["summary"]["accounts"]),
              "根汇总按账号包含别名/分组")
        check("steps_success" in snap["summary"] and "steps_skipped" in snap["summary"]
              and "spend_total_diamonds" in snap["summary"],
              "根汇总包含成功/跳过/失败与钻石消费字段")
        dumped = json.dumps([
            snap["summary"], {k: v for k, v in snap.items() if k != "accounts"},
            snap["logs"], snap["accounts"],
        ], ensure_ascii=False)
        check("SECRET_A" not in dumped and "SECRET_B" not in dumped and "SECRET_C" not in dumped,
              "快照/日志/汇总不含任何链接或 token")
        files = "\n".join((p.read_text(encoding="utf-8", errors="ignore")
                           for p in out_dir.rglob("*.json")))
        check("SECRET_A" not in files and "SECRET_B" not in files and "SECRET_C" not in files,
              "落盘计划/请求/报告不含任何链接明文")
        aid = "acc_b"
        asnap = job.account_snapshot(aid)
        check(asnap is not None and asnap["alias"] == "小号" and asnap["group"] == "小群"
              and isinstance(asnap.get("logs"), list) and isinstance(asnap.get("steps"), list)
              and asnap.get("summary") is not None,
              "单账号详情接口含独立日志/步骤/摘要/截图")
        check(job.account_pause(aid) is False and job.account_stop(aid) is False,
              "已完成账号不可再暂停/停止")
        # 失败隔离与停止状态
        acc = job.get_account("acc_a")
        acc.apply_result({"ok": False, "steps": [{"id": "sign", "ok": False, "status": "failed",
                                                   "reason": "模拟失败", "elapsed_s": 1.0}]})
        check(acc.status == "failed" and any(r["alias"] == "备用" and r["ok"] for r in
                                             [a.result_record() for a in job.runs]),
              "单账号失败不影响其他账号结果")
        # 空账号
        empty = ParallelJob("gui_dry_empty", "dry_run", order, meta, root / "empty", headless=True,
                            accounts_spec=[], concurrency=2, root=root)
        empty.start()
        empty._thread.join(timeout=5)
        check(empty.summary is not None and empty.summary["accounts_total"] == 0,
              "空账号列表也能安全结束不报错")
        # 窗口布局/自动平铺（无头不涉及布局；有头按屏幕可用区与配置分配 x/y）
        headless_snap = job.snapshot()
        check(headless_snap.get("window_plan") == [] and headless_snap.get("app_mode") is False
              and headless_snap.get("window_layout", {}).get("width") == 273,
              "无头并发任务不分配窗口布局（window_plan 为空）")
        lcfg = {"width": 273, "height": 519, "scale": 1.0, "gap": 10, "margin": 10,
                "columns": 2, "direction": "grid", "remember_positions": False,
                "screen_width": 1366, "screen_height": 1200}
        ljob = ParallelJob("gui_layout_test", "real", order, meta, root / "layout_out",
                           headless=False, accounts_spec=specs, concurrency=2, root=root,
                           layout_cfg=lcfg)
        wp = ljob.window_plan
        lfw, lfh = window_layout.default_frame_extents()
        check(len(wp) == 3 and wp[0]["x"] == 10 and wp[0]["y"] == 10
              and wp[1]["x"] == 10 + 273 + lfw + 10 and wp[1]["y"] == 10
              and wp[2]["x"] == 10 and wp[2]["y"] == 10 + 519 + lfh + 10
              and all(a.window and a.window["width"] == 273 for a in ljob.runs),
              "有头并发按布局配置分配窗口位置（2 列网格：第 3 个账号自动换行，步进含外框不重叠）")
        ls = ljob.snapshot()
        check(ls.get("app_mode") is True and len(ls.get("window_plan") or []) == 3
              and ls.get("window_layout", {}).get("columns") == 2
              and ls["accounts"][0].get("window", {}).get("x") == 10,
              "并发任务快照包含 app 模式/窗口布局/每账号窗口位置")
        lcfg2 = dict(lcfg, width=273, height=519, scale=1.5, columns=0, remember_positions=True)
        ljob2 = ParallelJob("gui_layout_scale", "real", order, meta, root / "layout_out2",
                            headless=False, accounts_spec=specs, concurrency=2, root=root,
                            layout_cfg=lcfg2)
        check(all(e["width"] == 410 and e["height"] == 779 for e in ljob2.window_plan)
              and ljob2.window_plan[0]["x"] == 10,
              "缩放 1.5x 时窗口布局按 410×779 排版")
        # 重新平铺/应用到当前窗口在无打开窗口时安全返回（不抛异常）
        chk = ljob.apply_window_layout(retile=True)
        check(isinstance(chk, dict) and ("applied" in chk or "error" in chk),
              "重新平铺接口在无事件循环/无窗口时安全返回")
    return ok, details


if __name__ == "__main__":
    ok, details = self_test()
    print("\n".join(details))
    raise SystemExit(0 if ok else 1)
