"""四个原版独立窗口的后端 API：
上号器（login-manager）/ 同步器（sync）/ 物品统计（item-stats）/ 小璃抽奖（lottery）。

在 server.py 的 do_GET / do_POST 开头调用；服务对象惰性挂在 manager 上复用。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from urllib.parse import parse_qs

from .. import item_statistics, login_manager, lottery as lottery_mod, window_sync
from .server import mask_secrets

_SVC_LOCK = threading.Lock()


def _svc(handler):
    mgr = handler.manager
    with _SVC_LOCK:
        if not hasattr(mgr, "login_manager"):
            mgr.login_manager = login_manager.LoginManager(mgr.root)
        if not hasattr(mgr, "sync_service"):
            mgr.sync_service = window_sync.SyncService(mgr.root, mgr.account_store)
        if not hasattr(mgr, "lottery_service"):
            mgr.lottery_service = lottery_mod.LotteryService(
                mgr.root, mgr.account_store, mgr.sync_service)
    return mgr.login_manager, mgr.sync_service, mgr.lottery_service


def _err(handler, e, code=500):
    msg = str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"
    handler._json(code, {"ok": False, "error": mask_secrets(msg)})


def handle_get(handler, path, qs):
    if not path.startswith(("/api/login-manager", "/api/sync", "/api/item-stats", "/api/lottery")):
        return False
    try:
        lm, ss, ls = _svc(handler)
    except Exception as e:
        _err(handler, e)
        return True
    try:
        if path == "/api/login-manager/state":
            plat = (qs.get("platform") or [""])[0] or None
            grp = (qs.get("group") or [""])[0] or None
            handler._json(200, lm.state(platform=plat, group=grp))
            return True
        if path == "/api/login-manager/download":
            name = Path((qs.get("name") or [""])[0]).name
            fp = (lm.export_dir / name).resolve()
            if not name or not str(fp).startswith(str(lm.export_dir.resolve())) or not fp.is_file():
                handler._json(404, {"ok": False, "error": "导出文件不存在"})
                return True
            data = fp.read_bytes()
            handler._send_download(200, data, "text/plain; charset=utf-8", fp.name)
            return True
        if path == "/api/sync/state":
            if (qs.get("refresh") or [""])[0] in ("1", "true"):
                ss.refresh_windows()
            handler._json(200, ss.state())
            return True
        if path == "/api/item-stats/state":
            st = item_statistics.load_state(ss.root)
            st["output_dir"] = str(ss.root)
            handler._json(200, st)
            return True
        if path == "/api/item-stats/download":
            fmt = (qs.get("fmt") or ["xlsx"])[0].lower()
            name = "物品统计.xlsx" if fmt == "xlsx" else "物品统计.json"
            fp = ss.root / name
            if not fp.is_file():
                handler._json(404, {"ok": False, "error": f"尚未生成 {name}，请先执行物品统计"})
                return True
            ctype = ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                     if fmt == "xlsx" else "application/json; charset=utf-8")
            handler._send_download(200, fp.read_bytes(), ctype, name)
            return True
        if path == "/api/lottery/state":
            if (qs.get("refresh") or [""])[0] in ("1", "true"):
                pass
            handler._json(200, ls.state())
            return True
        if path == "/api/lottery/history/download":
            if not ls.history_xlsx.is_file():
                handler._json(404, {"ok": False, "error": "暂无抽奖历史"})
                return True
            handler._send_download(
                200, ls.history_xlsx.read_bytes(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "bp_records.xlsx")
            return True
        handler._json(404, {"ok": False, "error": "not found"})
        return True
    except Exception as e:
        _err(handler, e)
        return True


def handle_post(handler, path, body):
    if not path.startswith(("/api/login-manager", "/api/sync", "/api/item-stats", "/api/lottery")):
        return False
    try:
        lm, ss, ls = _svc(handler)
    except Exception as e:
        _err(handler, e)
        return True
    try:
        # ── 上号器 ──
        if path == "/api/login-manager/select":
            handler._json(200, lm.set_selected(body.get("platform"), body.get("group")))
            return True
        if path == "/api/login-manager/detect":
            res = lm.detect_platform(body.get("text"))
            handler._json(200, res)
            return True
        if path == "/api/login-manager/groups":
            action = body.get("action")
            plat = body.get("platform") or lm.data.get("selected_platform")
            if action == "create":
                res = lm.create_group(plat, body.get("name"))
            elif action == "rename":
                res = lm.rename_group(plat, body.get("name"), body.get("new_name"))
            elif action == "delete":
                res = lm.delete_group(plat, body.get("name"))
            else:
                raise ValueError("未知分组操作")
            handler._json(200, res)
            return True
        if path == "/api/login-manager/accounts":
            action = body.get("action")
            plat = body.get("platform") or lm.data.get("selected_platform")
            grp = body.get("group") or login_manager.DEFAULT_GROUP
            if action == "add":
                lm.add_account(plat, grp, body.get("account"), body.get("password", ""),
                               body.get("small_account", ""), body.get("small_id", ""),
                               body.get("note", ""))
                res = lm.state(platform=plat, group=grp)
            elif action == "update":
                lm.update_account(plat, grp, body.get("id"),
                                  **{k: body.get(k) for k in
                                     ("account", "password", "small_account", "small_id", "note")
                                     if k in body})
                res = lm.state(platform=plat, group=grp)
            elif action == "delete":
                n = lm.delete_accounts(plat, grp, body.get("ids") or [])
                res = {**lm.state(platform=plat, group=grp), "deleted": n}
            elif action == "import":
                imp = lm.import_accounts(plat, grp, body.get("text") or "")
                res = {**lm.state(platform=plat, group=grp), **imp}
            else:
                raise ValueError("未知账号操作")
            handler._json(200, res)
            return True
        if path == "/api/login-manager/capture/start":
            res = lm.start_capture(body)
            handler._json(200, {**res, "state": lm.state()})
            return True
        if path == "/api/login-manager/capture/stop":
            stopped = lm.stop_capture()
            handler._json(200, {"ok": True, "stop_requested": stopped, "state": lm.state()})
            return True
        if path == "/api/login-manager/proxy":
            action = body.get("action") or "save"
            if action == "save":
                res = lm.save_proxy(body.get("config") if isinstance(body.get("config"), dict) else body)
            elif action == "extract":
                res = lm.extract_proxies(body.get("api_url"))
            elif action == "test":
                res = lm.test_proxies()
            elif action == "add_whitelist":
                res = lm.add_whitelist()
            elif action == "query_quota":
                res = lm.query_quota()
            elif action == "save_whitelist_urls":
                res = lm.save_proxy({"whitelist_url": body.get("whitelist_url", ""),
                                     "quota_url": body.get("quota_url", "")})
            else:
                raise ValueError("未知代理操作")
            handler._json(200, {"ok": True, "result": res, "state": lm.state()})
            return True
        if path == "/api/login-manager/export_txt":
            res = lm.export_txt(body.get("platform"), body.get("group"), body.get("link_type"))
            res["download_url"] = "/api/login-manager/download?name=" + res["name"]
            handler._json(200, res)
            return True
        if path == "/api/login-manager/export_dir":
            res = lm.set_export_dir(body.get("path"))
            handler._json(200, {"ok": True, "state": res})
            return True
        if path == "/api/login-manager/results":
            action = body.get("action")
            if action == "clear":
                n = lm.clear_results()
            elif action == "delete":
                n = lm.delete_result(body.get("id"))
            else:
                raise ValueError("未知结果操作")
            handler._json(200, {"ok": True, "affected": n, "state": lm.state()})
            return True
        if path == "/api/login-manager/clear_cache":
            n = lm.clear_cache()
            handler._json(200, {"ok": True, "removed": n, "state": lm.state()})
            return True
        if path == "/api/login-manager/notice":
            lm.dismiss_notice()
            handler._json(200, {"ok": True, "state": lm.state()})
            return True
        # ── 同步器 ──
        if path == "/api/sync/refresh":
            rows = ss.refresh_windows()
            handler._json(200, {"ok": True, "windows": rows, "state": ss.state()})
            return True
        if path == "/api/sync/config":
            cfg = ss.save_cfg(body.get("config") if isinstance(body.get("config"), dict) else body)
            handler._json(200, {"ok": True, "config": cfg, "state": ss.state()})
            return True
        if path == "/api/sync/launch":
            res = ss.launch_accounts(
                account_ids=body.get("account_ids") if "account_ids" in body else None,
                group=body.get("group"), overrides=body)
            handler._json(200, {**res, "state": ss.state()})
            return True
        if path == "/api/sync/close_all":
            n = ss.close_all()
            handler._json(200, {"ok": True, "closed": n, "state": ss.state()})
            return True
        if path == "/api/sync/start":
            opts = {k: body.get(k) for k in ("clipboard", "skills", "master_badge", "badge_text")
                    if k in body}
            st = ss.start_sync(body.get("master_port"), body.get("slave_ports") or [], opts)
            handler._json(200, {"ok": True, "sync": st, "state": ss.state()})
            return True
        if path == "/api/sync/find_x5game":
            from pathlib import Path as _P
            cands = []
            for env in ("X5GAME_PATH", "X5_GAME_PATH", "REPLICA_X5GAME_PATH"):
                v = __import__("os").environ.get(env, "").strip()
                if v:
                    cands.append(v)
            found = next((c for c in cands if _P(c).is_file()), "")
            if found:
                handler._json(200, {"ok": True, "path": found})
            else:
                handler._json(200, {"ok": False, "error": "未找到 X5Game 路径，请手动选择（未实机验证）"})
            return True
        if path == "/api/sync/stop":
            st = ss.stop_sync(body.get("reason") or "手动停止")
            handler._json(200, {"ok": True, "sync": st, "state": ss.state()})
            return True
        # ── 物品统计 ──
        if path == "/api/item-stats/collect":
            ss.log("开始物品统计：扫描已打开游戏窗口并读取真实背包/魂核/中枢数据")
            res = item_statistics.collect_and_save(ss.root, log=ss.log)
            if res.get("ok"):
                res["downloads"] = {"json": "/api/item-stats/download?fmt=json",
                                    "xlsx": "/api/item-stats/download?fmt=xlsx"}
                res["state"] = item_statistics.load_state(ss.root)
            handler._json(200, res)
            return True
        # ── 小璃抽奖 / 自动抽奖 ──
        if path == "/api/lottery/config":
            cfg = ls.save_cfg(body.get("config") if isinstance(body.get("config"), dict) else body)
            handler._json(200, {"ok": True, "config": cfg, "state": ls.state()})
            return True
        if path == "/api/lottery/refresh_pool":
            res = ls.refresh_pool()
            handler._json(200, res)
            return True
        if path == "/api/lottery/one_key":
            res = ls.one_key_config()
            handler._json(200, res)
            return True
        if path == "/api/lottery/detect_browser":
            from pathlib import Path as _P
            from . import app_shell as _sh
            given = str(body.get("path") or "").strip()
            if given:
                if _P(given).is_file():
                    handler._json(200, {"ok": True, "path": given, "label": given})
                else:
                    handler._json(200, {"ok": False, "error": f"路径不存在：{given}"})
                return True
            found = _sh.find_app_browser(ss.root, None)
            handler._json(200, {"ok": bool(found), "path": found,
                                "label": found or "未检测到 Chrome/Chromium",
                                "error": "" if found else "未检测到可用浏览器内核"})
            return True
        if path == "/api/lottery/start":
            cfg = body.get("config") if isinstance(body.get("config"), dict) else \
                {k: body.get(k) for k in ("tasks", "picks", "receiver_nick", "batch_windows",
                                          "diamond_min", "diamond_floor", "stop_on_s", "accounts",
                                          "target", "target_big", "big_item", "gift_item",
                                          "gift_num", "gift_msg", "launch", "browser_path", "ten")
                 if k in body}
            res = ls.start(overrides=cfg, account_ids=body.get("account_ids") or None,
                           group=body.get("group"))
            handler._json(200, res)
            return True
        if path == "/api/lottery/stop":
            handler._json(200, ls.stop())
            return True
        if path == "/api/lottery/logs/clear":
            with ls.lock:
                ls.logs = []
            handler._json(200, {"ok": True})
            return True
        handler._json(404, {"ok": False, "error": "not found"})
        return True
    except ValueError as e:
        _err(handler, e, 400)
        return True
    except Exception as e:
        _err(handler, e)
        return True
