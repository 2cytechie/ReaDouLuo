"""小璃抽奖 · 免费版 / 自动抽奖（原版 douro_lottery + guard MYTH 协议复刻）。

- 原版界面数据：S/A/B 档奖励池、4 个任务、上限（S1/A2/B5）、钻石门槛 8100、抽到 S 级就停
- 真实执行：通过 CDP 在已打开的游戏页面执行 大活动抽奖（海神/神话降临 seaTreasure）协议：
  打开自选面板 → 读取在线奖励池（eggId/modelId/name）→ 提交自选 → 十连 → 等待回包稳定 → 背包差值判大奖
- 抽奖历史写入 douluo_auto/bp_records.xlsx（与界面「自动追加到 Excel」一致）
- 任务2 大活动抽奖 / 任务1 进入游戏（复用 window_sync 启动层）/ 任务3 赠送物品（guard GIFT 协议）/
  任务4 切号循环（按分组批量开窗→跑任务→关窗→下一组，无限循环直到停止）
- 未实机验证的部分（活动面板/协议/赠送/切号）在状态与日志中如实标注，失败不伪造结果
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from . import cdp

DEFAULT_GROUP = "默认分组"
TASK_KEYS = ("enter", "draw", "gift", "qiehhao")
LEVEL_LIMITS = {"S": 1, "A": 2, "B": 5}
LEVEL_NUM = {"S": "3", "A": "2", "B": "1"}
UNVERIFIED_NOTES = [
    "大活动抽奖协议（seaTreasure）来自原版 guard，需要在真实游戏窗口实机验证",
    "赠送物品 / 切号循环 / 轻量模式启动均未实机验证，失败会如实写入日志",
    "奖励池按「刷新奖励池」读取当前在线活动配置；未能匹配所选奖品时会停止该账号而不误抽",
]


def _data_path(name):
    return Path(__file__).resolve().parent / "data" / name


def _load_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {} if default is None else default


def load_inventory():
    return _load_json(_data_path("lottery_inventory.json"), {})


def load_engine():
    return _load_json(_data_path("lottery_engine.json"), {})


class LotteryService:
    def __init__(self, root, account_store, sync_service=None):
        self.root = Path(root)
        self.account_store = account_store
        self.sync_service = sync_service
        self.dir = self.root / "douluo_auto"
        self.cfg_path = self.dir / "lottery_config.json"
        self.history_json = self.dir / "bp_records.json"
        self.history_xlsx = self.dir / "bp_records.xlsx"
        self.inv = load_inventory()
        self.engine = load_engine()
        self.lock = threading.RLock()
        self.logs = []
        self.history = []
        self.live_pool = None
        self.running = False
        self.stop_event = threading.Event()
        self.worker = None
        self._progress = {}
        self.cfg = self._load_cfg()

    # ── config ──
    def pool_def(self):
        ui = self.inv.get("pool_ui") or {}
        return {k: [{"name": x.get("name"), "limit": x.get("limit"),
                     "label": x.get("label"), "checked": bool(x.get("checked"))}
                    for x in (ui.get(k) or [])] for k in ("S", "A", "B")}

    def _default_cfg(self):
        return {
            "tasks": {"enter": True, "draw": False, "gift": False, "qiehhao": False},
            "receiver_nick": "",
            "batch_windows": 5,
            "picks": {"S": [], "A": [], "B": []},
            "diamond_min": 8100,
            "stop_on_s": True,
            "diamond_floor": 540,
            "target": 1,
            "accounts": 10,
            "ten": True,
            "big_item": "",
            "gift_item": "",
            "gift_num": 1,
            "gift_msg": "",
            "browser_path": "",
            "launch": {"light_mode": False, "width": 273, "height": 519,
                       "keep_title": False, "x5game_path": "", "launcher_path": ""},
        }

    def normalize_cfg(self, raw):
        base = self._default_cfg()
        if isinstance(raw, dict):
            base.update({k: v for k, v in raw.items() if k in base and k not in ("tasks", "picks", "launch")})
            if isinstance(raw.get("tasks"), dict):
                for k in TASK_KEYS:
                    if k in raw["tasks"]:
                        base["tasks"][k] = bool(raw["tasks"][k])
            if isinstance(raw.get("picks"), dict):
                pool = self.pool_def()
                for lvl in ("S", "A", "B"):
                    names = raw["picks"].get(lvl) or []
                    valid = {x["name"] for x in pool[lvl]}
                    seen = []
                    for n in names:
                        if n in valid and n not in seen:
                            seen.append(n)
                    base["picks"][lvl] = seen[:LEVEL_LIMITS[lvl]]
            if isinstance(raw.get("launch"), dict):
                for k in ("light_mode", "keep_title"):
                    if k in raw["launch"]:
                        base["launch"][k] = bool(raw["launch"][k])
                for k in ("x5game_path", "launcher_path"):
                    if k in raw["launch"] and raw["launch"][k] is not None:
                        base["launch"][k] = str(raw["launch"][k]).strip()[:500]
                for k, lo, hi in (("width", 200, 2000), ("height", 300, 3000)):
                    try:
                        base["launch"][k] = max(lo, min(hi, int(raw["launch"].get(k, base["launch"][k]))))
                    except (TypeError, ValueError):
                        pass
        for k, lo, hi in (("batch_windows", 1, 99), ("accounts", 1, 99), ("target", 1, 99),
                          ("diamond_min", 0, 99999999), ("diamond_floor", 0, 99999999),
                          ("gift_num", 1, 999)):
            try:
                base[k] = max(lo, min(hi, int(base.get(k))))
            except (TypeError, ValueError):
                base[k] = self._default_cfg()[k]
        for k in ("receiver_nick", "big_item", "gift_item", "gift_msg", "browser_path"):
            base[k] = str(base.get(k) or "").strip()[:200]
        base["stop_on_s"] = bool(base.get("stop_on_s", True))
        base["ten"] = bool(base.get("ten", True))
        return base

    def _load_cfg(self):
        raw = _load_json(self.cfg_path, {})
        return self.normalize_cfg(raw)

    def save_cfg(self, raw):
        with self.lock:
            self.cfg = self.normalize_cfg({**self.cfg, **(raw or {})})
            self.dir.mkdir(parents=True, exist_ok=True)
            self.cfg_path.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
        return dict(self.cfg)

    def log(self, msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        with self.lock:
            self.logs.append(line)
            self.logs = self.logs[-400:]
        return line

    def _load_history(self):
        data = _load_json(self.history_json, [])
        self.history = data if isinstance(data, list) else []
        return self.history

    def _save_history(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        self.history_json.write_text(json.dumps(self.history[-500:], ensure_ascii=False, indent=1),
                                     encoding="utf-8")
        self._write_history_excel()

    def _write_history_excel(self):
        try:
            from .item_statistics import _write_xlsx_builtin
            header = ["时间", "区服", "角色", "十连次数", "钻石消耗", "获得大奖",
                      "获得珍稀奖", "结束原因"]
            rows = [header]
            for h in self.history[-500:]:
                rows.append([
                    h.get("time", ""), h.get("server", ""), h.get("nick", ""),
                    h.get("dials", 0), h.get("diamond_cost", 0),
                    h.get("big_text", ""), h.get("rare_text", ""), h.get("reason", ""),
                ])
            self.dir.mkdir(parents=True, exist_ok=True)
            _write_xlsx_builtin([{
                "title": "抽奖记录", "rows": rows, "freeze": "A2",
                "widths": {"A": 20, "B": 16, "C": 16, "D": 10, "E": 12,
                           "F": 24, "G": 30, "H": 30},
            }], self.history_xlsx)
        except Exception as e:
            self.log(f"写入抽奖历史 Excel 失败：{e}")

    def _record(self, res):
        entry = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "server": res.get("server", ""), "nick": res.get("nick", ""),
            "dials": int(res.get("dials") or 0),
            "diamond_cost": max(0, int(res.get("diamondStart") or 0) - int(res.get("diamondEnd") or 0)),
            "big": res.get("big") or [], "rare": res.get("rare") or [],
            "big_text": "；".join(f"{x.get('name')}×{x.get('count', 1)}" for x in (res.get("big") or [])),
            "rare_text": "；".join(f"{x.get('name')}×{x.get('count', 1)}" for x in (res.get("rare") or [])[:6]),
            "reason": res.get("reason", ""),
            "port": res.get("port"),
        }
        with self.lock:
            self.history.append(entry)
            self.history = self.history[-500:]
            self._save_history()
        return entry

    # ── state ──
    def state(self):
        try:
            groups = self.account_store.groups_summary()
        except Exception:
            groups = []
        try:
            accounts = self.account_store.list_accounts()
        except Exception:
            accounts = []
        acc_view = [{"id": a.get("id"), "alias": a.get("alias") or a.get("id"),
                     "group": a.get("group") or DEFAULT_GROUP,
                     "enabled": bool(a.get("enabled", True)),
                     "has_link": bool(a.get("has_link", True))} for a in accounts]
        try:
            from .gui.server import _license_status_safe
            auth = _license_status_safe()
        except Exception:
            auth = {"status": "unknown", "label": "授权状态未知", "ok": False}
        with self.lock:
            return {
                "ok": True,
                "title": "小璃抽奖 · 免费版",
                "size": {"w": 1460, "h": 820},
                "pool": self.pool_def(),
                "pool_limits": self.inv.get("pool_limits_ui") or {},
                "tasks_ui": self.inv.get("tasks_ui") or [],
                "config": dict(self.cfg),
                "live_pool": self.live_pool,
                "accounts": acc_view,
                "groups": groups,
                "windows": cdp.scan_game_pages(),
                "running": self.running,
                "progress": dict(self._progress),
                "logs": list(self.logs[-200:]),
                "history": list(self.history[-100:]),
                "history_excel": str(self.history_xlsx),
                "history_count": len(self.history),
                "auth": auth,
                "notes": UNVERIFIED_NOTES,
                "engine_ready": bool(self.engine.get("js")),
            }

    # ── pool refresh ──
    def scan_accounts(self, ports=None):
        pages = cdp.scan_game_pages() if ports is None else [{"port": int(p)} for p in ports]
        js = self.engine["js"]["MYTH_JS_POOL"]
        accs, errs = [], []
        for row in pages:
            port = int(row["port"])
            try:
                r = cdp.eval_port_json(port, js, timeout_ms=20000)
                if r.get("ok") and r.get("nick"):
                    r["port"] = port
                    accs.append(r)
                else:
                    errs.append(f"端口 {port}: {r.get('err') or r.get('err1') or '未进入游戏或活动未开启'}")
            except Exception as e:
                errs.append(f"端口 {port}: {type(e).__name__}: {e}")
        return accs, errs

    def refresh_pool(self):
        accs, errs = self.scan_accounts()
        if not accs:
            msg = ("未找到已进入游戏的活动窗口" + ("：" + "；".join(errs[:2]) if errs else ""))
            self.log("刷新奖励池失败：" + msg)
            return {"ok": False, "error": msg, "accounts": [], "errors": errs}
        pool = []
        seen = set()
        for a in accs:
            for g in a.get("groups") or []:
                for it in g.get("items") or []:
                    key = (g.get("level"), it.get("eggId"))
                    if key in seen:
                        continue
                    seen.add(key)
                    pool.append({"level": g.get("level"), "label": g.get("label"),
                                 "eggId": it.get("eggId"), "name": it.get("name"),
                                 "remain": it.get("remain"), "num": it.get("num"),
                                 "modelId": it.get("modelId"), "index": it.get("index")})
        self.live_pool = {"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                          "count": len(accs), "items": pool,
                          "errors": errs[:5]}
        self.log(f"刷新奖励池：{len(accs)} 个账号，{len(pool)} 个在线奖品"
                 + (f"，{len(errs)} 个窗口失败" if errs else ""))
        return {"ok": True, "live_pool": self.live_pool, "accounts": accs, "errors": errs}

    def one_key_config(self):
        """一键配置：按原版 quick picks 在当前奖励池中挑选 S1/A2/B5。"""
        pool = self.pool_def()
        quick = ["金箍棒宝箱", "修罗宝箱(2026)", "雪茄选择宝箱", "蓝银之种宝箱",
                 "钨钢", "小腊肠(永久)", "中阶致命魂石", "中阶攻击魂石", "中阶生命魂石"]

        def pick(lvl, n):
            names = [x["name"] for x in pool.get(lvl, [])]
            out = []
            for q in quick:
                for nm in names:
                    if (nm == q or nm.startswith(q) or q in nm) and nm not in out:
                        out.append(nm)
                        break
                if len(out) >= n:
                    break
            for nm in names:
                if len(out) >= n:
                    break
                if nm not in out:
                    out.append(nm)
            return out[:n]
        cfg = self.save_cfg({"picks": {"S": pick("S", 1), "A": pick("A", 2), "B": pick("B", 5)}})
        self.log("一键配置：S=%s A=%s B=%s" % (cfg["picks"]["S"], cfg["picks"]["A"], cfg["picks"]["B"]))
        return {"ok": True, "config": cfg}

    # ── execution ──
    def start(self, overrides=None, account_ids=None, group=None):
        with self.lock:
            if self.running:
                raise ValueError("抽奖任务已在运行")
            cfg = self.normalize_cfg({**self.cfg, **(overrides or {})})
            self.cfg = cfg
            self.save_cfg(cfg)
            self.stop_event.clear()
            self.running = True
            self.logs = []
            self.worker = threading.Thread(
                target=self._run, args=(cfg, account_ids, group), daemon=True)
            self.worker.start()
        return {"ok": True, "running": True}

    def stop(self):
        self.stop_event.set()
        self.log("已请求停止抽奖（等待当前十连收包）")
        return {"ok": True, "stopping": True}

    def _run(self, cfg, account_ids, group):
        try:
            tasks = cfg["tasks"]
            self.log("启动脚本：任务=" + "、".join(k for k in TASK_KEYS if tasks.get(k))
                     + f"（钻石门槛 {cfg['diamond_min']}，抽到 S 停={cfg['stop_on_s']}）")
            if not any(tasks.get(k) for k in TASK_KEYS):
                self.log("未勾选任何任务，已结束")
                return
            if tasks.get("qiehhao"):
                self._run_loop(cfg, group)
            else:
                self._run_once(cfg, account_ids, group)
        except Exception as e:
            self.log(f"任务异常：{type(e).__name__}: {e}")
        finally:
            self.running = False
            self._progress = {}
            self.log("脚本已停止")

    def _ensure_windows(self, cfg, account_ids=None, group=None):
        """任务1：进入游戏。复用现有窗口启动层（SyncService → window_layout）。"""
        live = cdp.scan_game_pages()
        if self.sync_service is None:
            self.log("未接入窗口启动层（SyncService 不可用）")
            return live
        if live and not account_ids:
            self.log(f"检测到 {len(live)} 个已打开游戏窗口，跳过开窗（进入游戏状态未实机验证）")
            return live
        try:
            accs, _disabled = self.account_store.resolve_for_run(
                account_ids=account_ids if account_ids else None,
                group=group if group and group != "all" else None, only_enabled=False)
            if not accs:
                self.log("账号库为空/未选中账号，跳过启动游戏窗口")
                return live
        except Exception:
            pass
        try:
            res = self.sync_service.launch_accounts(
                account_ids=account_ids, group=group if group and group != "all" else None,
                overrides={**cfg.get("launch", {}), "light_mode": False})
            self.log(f"启动层已处理：成功 {sum(1 for r in res.get('results', []) if r.get('ok'))} / "
                     f"{len(res.get('results', []))}（游戏内进入状态未实机验证）")
            time.sleep(5)
            return cdp.scan_game_pages()
        except Exception as e:
            self.log(f"启动账号窗口失败：{e}")
            return cdp.scan_game_pages()

    def _run_once(self, cfg, account_ids=None, group=None):
        tasks = cfg["tasks"]
        if tasks.get("enter"):
            wins_after = self._ensure_windows(cfg, account_ids, group)
            if wins_after:
                self.log("进入游戏完成后等待 4 秒再执行后续任务（原版 15 秒；本地缩短，可实机调整）")
                time.sleep(4)
            else:
                self.log("当前没有在线游戏窗口，跳过等待直接执行后续任务")
        if tasks.get("draw"):
            self._task_draw(cfg)
        if tasks.get("gift"):
            self._task_gift(cfg)

    def _match_picks(self, acc, cfg):
        """把界面勾选的奖品名称映射到该账号在线奖励池的 eggId/modelId。缺失则如实报错。"""
        groups = {str(g.get("level")): g for g in (acc.get("groups") or [])}
        chosen = []
        missing = []
        limits = {"S": "3", "A": "2", "B": "1"}
        for lvl in ("S", "A", "B"):
            names = cfg["picks"].get(lvl) or []
            items = (groups.get(limits[lvl]) or {}).get("items") or []
            for nm in names:
                hit = None
                for it in items:
                    if str(it.get("name") or "") == nm:
                        hit = it
                        break
                if not hit:
                    missing.append(f"{lvl}:{nm}")
                else:
                    chosen.append({"level": lvl, "name": nm, "eggId": int(hit.get("eggId") or 0),
                                   "modelId": int(hit.get("modelId") or 0)})
        return chosen, missing

    def _task_draw(self, cfg):
        accs, errs = self.scan_accounts()
        if not accs:
            self.log("大活动抽奖：没有可用的游戏窗口：" + ("；".join(errs[:2]) if errs else "未检测到窗口"))
            return
        floor_min = int(cfg.get("diamond_min") or 0)
        sorted_accs = sorted(accs, key=lambda a: int(a.get("diamond") or 0), reverse=True)
        eligible = [a for a in sorted_accs if int(a.get("diamond") or 0) >= max(floor_min, 1)]
        picked_names = [n for lvl in ("S", "A", "B") for n in (cfg["picks"].get(lvl) or [])]
        if not picked_names:
            self.log("大活动抽奖：未配置自选奖励（请先在右侧勾选或点「自动选满名额」）")
            return
        limit = int(cfg.get("accounts") or 10)
        selected = eligible[:limit]
        self.log(f"大活动抽奖：在线 {len(accs)} 个账号，满足钻石≥{floor_min} 的 {len(eligible)} 个，本次执行 {len(selected)} 个")
        if not selected:
            self.log(f"大活动抽奖：没有账号满足钻石门槛 {floor_min}")
            return
        for acc in selected:
            if self.stop_event.is_set():
                break
            res = self._myth_run_one(acc, cfg)
            self._record(res)
            self._progress = {"port": acc.get("port"), "nick": acc.get("nick"),
                              "dials": res.get("dials"), "reason": res.get("reason")}
            self.log(f"[{acc.get('nick') or acc.get('port')}] 抽奖结束：十连 {res.get('dials')} 次，"
                     f"大奖 {len(res.get('big') or [])}，原因：{res.get('reason')}")

    def _myth_run_one(self, acc, cfg):
        port = int(acc["port"])
        nick = acc.get("nick") or f"端口{port}"
        server = acc.get("server") or ""
        js = self.engine["js"]
        res = {"port": port, "nick": nick, "server": server,
               "diamondStart": int(acc.get("diamond") or 0), "diamondEnd": 0,
               "dials": 0, "scoreStart": int(acc.get("score") or 0), "scoreEnd": 0,
               "got": [], "big": [], "rare": [], "reason": "", "ok": False}

        chosen, missing = self._match_picks(acc, cfg)
        if missing:
            res["reason"] = "在线奖励池未找到所选奖品：" + "、".join(missing[:4])
            return res
        if not chosen:
            res["reason"] = "未配置自选奖励"
            return res
        big_pick = next((c for c in chosen if c["level"] == "S"), None)
        big_name = big_pick["name"] if big_pick else (chosen[0]["name"] if chosen else "")
        big_mid = int(big_pick.get("modelId") or 0) if big_pick else 0
        if big_pick and not big_mid:
            egg_map = self.engine.get("egg_map") or {}
            for v in egg_map.values():
                if v.get("name") == big_name:
                    big_mid = int(v.get("modelId") or 0)
                    break
        if big_pick and not big_mid:
            res["reason"] = f"无法确定大奖「{big_name}」的 modelId（请先打开活动自选面板再刷新奖励池）"
            return res
        # 尝试打开活动自选面板并提交自选
        try:
            if js.get("MYTH_JS_OPEN_PANEL"):
                cdp.eval_port_json(port, js["MYTH_JS_OPEN_PANEL"], timeout_ms=12000)
                time.sleep(0.8)
            ids = [c["eggId"] for c in chosen]
            sub = cdp.eval_port_json(port, js["MYTH_JS_SUBMIT_SELECT"].replace("__IDS__", json.dumps(ids)),
                                     timeout_ms=12000)
            if not (sub.get("ok") or sub.get("sent")):
                # 若面板未打开，协议可能仍可提交；给出如实原因
                self.log(f"[{nick}] 提交自选返回：{sub.get('err') or sub}")
            time.sleep(0.6)
        except Exception as e:
            res["reason"] = f"提交自选异常：{type(e).__name__}: {e}"
            return res

        target = max(1, int(cfg.get("target") or 1))
        diamond_floor = max(0, int(cfg.get("diamond_floor") or 540))
        big_count = 0
        stop_on_s = bool(cfg.get("stop_on_s", True))
        max_loops = 300
        for _loop in range(max_loops):
            if self.stop_event.is_set():
                res["reason"] = "已停止"
                break
            try:
                before = cdp.eval_port_json(
                    port, js["MYTH_JS_SNAPSHOT"].replace("__BIGIDS__", json.dumps([big_mid])),
                    timeout_ms=12000)
            except Exception as e:
                res["reason"] = f"快照异常：{e}"
                break
            if not before or not before.get("ok"):
                res["reason"] = "快照失败"
                break
            dm = int(before.get("diamond") or 0)
            if dm < diamond_floor:
                res["reason"] = f"钻石不足（{dm}）"
                break
            try:
                dial = cdp.eval_port_json(
                    port, js["MYTH_JS_DO_DIAL"].replace("__TEN__", "true" if cfg.get("ten", True) else "false"),
                    timeout_ms=12000)
            except Exception as e:
                res["reason"] = f"抽奖异常：{e}"
                break
            if not dial.get("ok"):
                res["reason"] = "抽奖失败：" + str(dial.get("err") or "")
                break
            res["dials"] += 1
            # 等待回包稳定：连续两次读数一致且与抽奖前不同
            before_sig = (dm, int((before.get("bag") or {}).get(str(big_mid)) or 0),
                          int(before.get("times") or 0))
            after, prev_sig = None, None
            for _ in range(16):
                time.sleep(0.5)
                try:
                    snap = cdp.eval_port_json(
                        port, js["MYTH_JS_SNAPSHOT"].replace("__BIGIDS__", json.dumps([big_mid])),
                        timeout_ms=12000)
                except Exception:
                    prev_sig = None
                    continue
                if not snap.get("ok"):
                    prev_sig = None
                    continue
                sig = (int(snap.get("diamond") or 0),
                       int((snap.get("bag") or {}).get(str(big_mid)) or 0),
                       int(snap.get("times") or 0))
                after = snap
                if sig != before_sig and prev_sig == sig:
                    break
                prev_sig = sig
            if not after or not after.get("ok"):
                res["reason"] = "回包快照失败"
                break
            gain = int((after.get("bag") or {}).get(str(big_mid)) or 0) - \
                int((before.get("bag") or {}).get(str(big_mid)) or 0)
            if gain > 0:
                big_count += gain
                res["big"].append({"eggId": 0, "name": big_name, "level": 3,
                                   "count": gain, "byBag": True})
                self.log(f"[{nick}] 抽到 {big_name} ×{gain}（累计 {big_count}）")
            rare = self._diff_groups(before, after, acc, cfg, big_mid)
            for g in rare:
                res["got"].append(g)
                if g.get("level") == 2:
                    res["rare"].append(g)
                self.log(f"[{nick}] 获得 {g.get('name')} ×{g.get('count', 1)}")
            res["diamondEnd"] = int(after.get("diamond") or 0)
            res["scoreEnd"] = int(after.get("score") or 0)
            if big_count >= target or (stop_on_s and big_pick and big_count > 0):
                res["reason"] = f"已达成目标（{big_count} 个{big_name}）"
                res["ok"] = True
                return res
        else:
            res["reason"] = "达到循环上限"
        res["ok"] = True
        if not res["reason"]:
            res["reason"] = "已停止" if self.stop_event.is_set() else "完成"
        return res

    def _diff_groups(self, before, after, acc, cfg, big_mid):
        """按 getResNum 差值统计珍稀/普通奖。"""
        out = []
        ep = self.engine.get("egg_map") or {}
        b_rem = before.get("remain") or {}
        a_rem = after.get("remain") or {}
        picks = cfg.get("picks") or {}
        by_name = {}
        for lvl in ("S", "A", "B"):
            for nm in picks.get(lvl) or []:
                by_name[nm] = lvl
        segs = {"3": "S", "2": "A", "1": "B"}
        for lvl, group in ((str(g.get("level")), g) for g in (acc.get("groups") or [])):
            tier = segs.get(lvl)
            if not tier:
                continue
            for it in group.get("items") or []:
                nm = str(it.get("name") or "")
                if by_name.get(nm) != tier:
                    continue
                eid = str(it.get("eggId"))
                try:
                    bv, av = int(b_rem.get(eid) or 0), int(a_rem.get(eid) or 0)
                except Exception:
                    continue
                gain = av - bv
                if gain > 0:
                    out.append({"eggId": it.get("eggId"), "name": nm,
                                "level": int(lvl), "count": gain})
        return out

    # ── gift task (guard GIFT 协议，简化版，未实机验证) ──
    def _task_gift(self, cfg):
        js = self.engine.get("js") or {}
        nick_target = cfg.get("receiver_nick") or ""
        accs, errs = self.scan_accounts()
        if not accs:
            self.log("赠送物品：没有在线游戏窗口")
            return
        # 扫描持有可赠物品的窗口（复用 GIFT_JS_SCAN_ALL）
        wins = {}
        scan_js = js.get("GIFT_JS_SCAN_ALL")
        if not scan_js:
            self.log("赠送物品：缺少赠送协议 JS，标记未实机验证")
            return
        for a in accs:
            port = a["port"]
            try:
                r = cdp.eval_port_json(port, scan_js, timeout_ms=18000)
                if r.get("ok") and (r.get("me") or {}).get("nick"):
                    wins[port] = {"port": port, "me": r.get("me") or {},
                                  "items": r.get("list") or []}
            except Exception as e:
                self.log(f"赠送物品：扫描端口 {port} 失败：{e}")
        if not wins:
            self.log("赠送物品：没有扫描到可赠送物品/账号")
            return
        want_key = cfg.get("gift_item") or ""
        if not want_key:
            # 留空：取第一个可赠物品
            for w in wins.values():
                for it in w.get("items") or []:
                    if int(it.get("canGive", 1) or 0):
                        want_key = str(it.get("key") or "")
                        break
                if want_key:
                    break
        if not want_key:
            self.log("赠送物品：窗口内没有可赠送物品")
            return
        hit = None
        for w in wins.values():
            for it in w.get("items") or []:
                if str(it.get("key")) == want_key:
                    hit = it
                    break
            if hit:
                break
        if not hit:
            self.log("赠送物品：找不到所选物品（请重新刷新）")
            return
        want_kind = str(hit.get("kind") or f"{hit.get('bagType')}|{hit.get('itemId')}")
        holders = []
        for w in wins.values():
            for it in w.get("items") or []:
                k = str(it.get("kind") or f"{it.get('bagType')}|{it.get('itemId')}")
                if k == want_kind and int(w["me"].get("vip") or 0) >= 4:
                    holders.append((w, it))
                    break
        if not holders:
            self.log("赠送物品：没有 VIP≥4 的账号持有该物品")
            return
        remaining = max(1, int(cfg.get("gift_num") or 1))
        target = nick_target
        for w, item in holders:
            if remaining <= 0 or self.stop_event.is_set():
                break
            port = w["port"]
            me = w["me"]
            if not target:
                target = str(me.get("nick") or "")
            take = min(int(item.get("num") or 1), remaining)
            if take <= 0:
                continue
            try:
                # 搜索玩家（若好友列表中有直接命中）
                sr = cdp.eval_port_json(
                    port, js["GIFT_JS_SEARCH_RESULT"].replace("__NICK__", json.dumps(target)),
                    timeout_ms=12000)
                fid = sid = None
                if sr.get("ok") and sr.get("matched"):
                    m = sr["matched"][0]
                    fid, sid = m.get("friendId"), m.get("serverId")
                if fid is None:
                    cdp.eval_port_json(port, js["GIFT_JS_SEARCH"].replace("__NICK__", json.dumps(target)),
                                       timeout_ms=12000)
                    for _ in range(8):
                        if self.stop_event.is_set():
                            break
                        time.sleep(0.5)
                        cdp.eval_port_json(port, js["GIFT_JS_CLOSE_SEARCH"], timeout_ms=8000)
                        sr2 = cdp.eval_port_json(
                            port, js["GIFT_JS_SEARCH_RESULT"].replace("__NICK__", json.dumps(target)),
                            timeout_ms=12000)
                        if sr2.get("ok") and sr2.get("matched"):
                            m = sr2["matched"][0]
                            fid, sid = m.get("friendId"), m.get("serverId")
                            break
                if fid is None:
                    self.log(f"赠送物品：找不到玩家「{target}」")
                    continue
                guid = str(item.get("onlyId") or item.get("key") or "")
                msg = cfg.get("gift_msg") or ""
                pres = js["GIFT_JS_PRESENT"]
                expr = (pres.replace("__GUID__", json.dumps(guid))
                        .replace("__NUM__", str(take))
                        .replace("__NICK__", json.dumps(target))
                        .replace("__MSG__", json.dumps(msg))
                        .replace("__BAG__", str(int(item.get("bagType") or 1)))
                        .replace("__SID__", str(int(sid or 0))))
                r = cdp.eval_port_json(port, expr, timeout_ms=12000)
                if r.get("ok"):
                    remaining -= take
                    self.log(f"赠送物品：{me.get('nick')} → {target} {hit.get('name')} ×{take}（协议已发送，未实机验证）")
                    try:
                        cdp.eval_port_json(port, js["GIFT_JS_CLOSE_POPUP"], timeout_ms=8000)
                    except Exception:
                        pass
                else:
                    self.log(f"赠送物品失败：{r.get('err')}")
            except Exception as e:
                self.log(f"赠送物品异常：{type(e).__name__}: {e}")
        if remaining > 0:
            self.log(f"赠送物品：还差 {remaining} 个未送出")

    def _run_loop(self, cfg, group):
        """任务4 切号循环：按分组批量开窗→跑任务→关窗→下一组无限循环直到停止。"""
        groups = []
        try:
            for g in self.account_store.groups_summary():
                name = g.get("name") or g.get("group") if isinstance(g, dict) else str(g)
                if name:
                    groups.append(name)
        except Exception:
            pass
        if not groups:
            groups = [DEFAULT_GROUP]
        batch = max(1, int(cfg.get("batch_windows") or 5))
        while not self.stop_event.is_set():
            for g in groups:
                if self.stop_event.is_set():
                    break
                try:
                    items = self.account_store.list_accounts(group=g)
                except Exception as e:
                    self.log(f"切号循环：读取分组 {g} 失败：{e}")
                    continue
                ids = [a.get("id") for a in items if a.get("enabled", True)][:batch]
                if not ids:
                    continue
                self.log(f"切号循环：分组「{g}」本批 {len(ids)} 个窗口")
                if self.sync_service is not None:
                    try:
                        self.sync_service.launch_accounts(
                            account_ids=ids, overrides={**cfg.get("launch", {}), "light_mode": False})
                    except Exception as e:
                        self.log(f"切号循环：开窗失败：{e}")
                        continue
                time.sleep(5)
                if cfg["tasks"].get("draw"):
                    self._task_draw(cfg)
                if cfg["tasks"].get("gift"):
                    self._task_gift(cfg)
                if self.sync_service is not None:
                    try:
                        self.sync_service.close_all()
                    except Exception:
                        pass
                time.sleep(2)
        self.log("切号循环已停止")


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

    inv = load_inventory()
    ui = inv.get("pool_ui") or {}
    check(len(ui.get("S", [])) == 3 and len(ui.get("A", [])) == 23
          and len(ui.get("B", [])) == 21,
          "原版奖励池：S 3 个 / A 23 个 / B 21 个")
    check(ui["S"][0]["name"] == "修罗宝箱(2026)" and ui["S"][0]["limit"] == "不限"
          and ui["B"][0]["name"] == "沧海之粟" and ui["B"][0]["limit"] == "×150",
          "S/A/B 奖品名称与限购文案来自盘点表")
    tasks = inv.get("tasks_ui") or []
    check([t["text"] for t in tasks] == [
        "1. 进入游戏（功能1）", "2. 大活动抽奖（功能2）",
        "3. 赠送物品（功能3，本区送本区）", "4. 切号循环"],
        "4 个任务文案与盘点表一致")
    eng = load_engine()
    need = ["MYTH_JS_POOL", "MYTH_JS_OPEN_PANEL", "MYTH_JS_CLOSE_PANEL", "MYTH_JS_SUBMIT_SELECT",
            "MYTH_JS_DO_DIAL", "MYTH_JS_SNAPSHOT", "GIFT_JS_SCAN_ALL", "GIFT_JS_PRESENT"]
    check(all(len(eng["js"].get(k) or "") > 100 for k in need)
          and "__IDS__" in eng["js"]["MYTH_JS_SUBMIT_SELECT"]
          and "__BIGIDS__" in eng["js"]["MYTH_JS_SNAPSHOT"]
          and "reqDoSeaTreasureDial" in eng["js"]["MYTH_JS_DO_DIAL"],
          "抽奖/赠送协议 JS 与占位符完整")
    with tempfile.TemporaryDirectory() as td:
        from .account_store import AccountStore
        store = AccountStore(root=Path(td))
        store.add_account("https://7tu7tu.com/dldl?gid=1&pid=2&token=T&imei=", alias="测试号")
        svc = LotteryService(td, store)
        st = svc.state()
        check(st["size"] == {"w": 1460, "h": 820}
              and st["config"]["tasks"] == {"enter": True, "draw": False, "gift": False, "qiehhao": False}
              and st["config"]["diamond_min"] == 8100 and st["config"]["stop_on_s"] is True
              and st["config"]["batch_windows"] == 5,
              "抽奖窗口状态：1460×820 与原版默认配置（任务1勾选/8100 钻/抽到 S 停/每批 5）")
        bad = svc.save_cfg({"picks": {"S": ["修罗宝箱(2026)", "圣火金龙极火", "不存在"],
                                      "A": ["雪茄选择宝箱", "蓝银之种宝箱", "蛛皇之血宝箱"],
                                      "B": ["沧海之粟", "钨钢", "小腊肠(永久)", "魔晶", "方晶碎片", "森灵之叶"]}})
        check(bad["picks"]["S"] == ["修罗宝箱(2026)"]
              and len(bad["picks"]["A"]) == 2 and len(bad["picks"]["B"]) == 5
              and "不存在" not in bad["picks"]["S"],
              "自选奖励按原版上限截断（S1/A2/B5）并过滤不存在的奖品")
        svc.save_cfg({"tasks": {"draw": True}})
        cfg2 = LotteryService(td, store).cfg
        check(cfg2["tasks"]["draw"] is True and cfg2["tasks"]["enter"] is True,
              "抽奖配置持久化并保留未改任务项")
        q = svc.one_key_config()["config"]["picks"]
        check(len(q["S"]) == 1 and len(q["A"]) == 2 and len(q["B"]) == 5,
              "一键配置自动选满原版名额（1/2/5）")
        rp = svc.refresh_pool()
        check(rp.get("ok") is False and "未找到" in (rp.get("error") or ""),
              "无游戏窗口时刷新奖励池如实失败（不伪造在线奖励池）")
        # 历史 Excel 真实写出
        svc._record({"port": 9222, "server": "唐门1服", "nick": "小瑞", "dials": 3,
                     "diamondStart": 9000, "diamondEnd": 7380,
                     "big": [{"name": "修罗宝箱(2026)", "count": 1}],
                     "rare": [{"name": "雪茄选择宝箱", "count": 2}], "reason": "已达成目标"})
        check(svc.history_xlsx.is_file() and svc.history_json.is_file(),
              "抽奖历史写入 douluo_auto/bp_records.xlsx 与 JSON")
        import zipfile
        with zipfile.ZipFile(svc.history_xlsx) as z:
            check("抽奖记录" in z.read("xl/workbook.xml").decode("utf-8")
                  and "修罗宝箱" in z.read("xl/worksheets/sheet1.xml").decode("utf-8"),
                  "抽奖历史 Excel 含表头与记录内容")
        try:
            svc._task_draw(svc.cfg)
            check(True, "无窗口执行抽奖不崩溃且记录日志")
        except Exception as e:
            check(False, f"无窗口执行抽奖异常: {e}")
        check(any("没有可用的游戏窗口" in x or "未找到" in x for x in svc.logs),
              "无窗口执行抽奖如实记录原因")
        try:
            svc._match_picks({"groups": []}, svc.cfg)
            check(True, "_match_picks 可处理空窗口分组")
        except Exception as e:
            check(False, f"_match_picks 异常: {e}")
    return (not any(str(x).startswith("FAIL") for x in details)), details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("LOTTERY_SELF_TEST", "OK" if okk else "FAIL")
