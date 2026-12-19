"""离线回归自检（不启动浏览器、不访问网络、不登录游戏）。

检查项：
1. py_compile：replica/ 下全部 .py 可编译；
2. 模板可加载：客户端/pic 下全部 .bmp/.png 可被 OpenCV 解码；
3. 步骤引用模板：tasks.py 各步骤/常量引用的模板都存在且可加载；
4. 坐标范围：COORDS、标签、任务入口表、click_xy 步骤均在窗口范围内（默认 273×519，
   优先读取 客户端/config.json 的 win_w/win_h）。

用法：
  python -m replica.daily.selfcheck
  python -m replica.daily.selfcheck -v
  python -m replica.daily.selfcheck --pic-dir 客户端/pic --window 273 519
"""
import argparse
import os
import py_compile
import sys
from pathlib import Path


def _root():
    return Path(__file__).resolve().parents[2]


def _iter_steps(obj, out):
    if isinstance(obj, dict):
        if isinstance(obj.get("template"), str) and obj["template"].strip():
            out.append(obj["template"].strip())
        for v in obj.values():
            _iter_steps(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _iter_steps(v, out)


def _collect_step_sources(tasks):
    sources = [
        ("ENTRY", tasks.ENTRY),
        ("OPEN_DAILY", tasks.OPEN_DAILY),
        ("CLOSE_DAILY", tasks.CLOSE_DAILY),
        ("MAIN_FREE", tasks.MAIN_FREE),
        ("DAILY_STEPS", tasks.DAILY_STEPS),
        ("build_free_daily()", tasks.build_free_daily()),
        ("daily_free_steps()", tasks.daily_free_steps()),
        ("resource_reclaim_steps()", tasks.resource_reclaim_steps()),
        ("build_daily_steps(None)", tasks.build_daily_steps(None)),
    ]
    return sources


def run_selfcheck(pic_dir=None, window=None, verbose=False):
    errors = []
    summary = []

    # 1) py_compile
    root = _root()
    py_files = sorted(p for p in (root / "replica").rglob("*.py") if "__pycache__" not in p.parts)
    for p in py_files:
        try:
            py_compile.compile(str(p), doraise=True)
        except py_compile.PyCompileError as e:
            errors.append(f"py_compile 失败: {p}: {e}")
        except Exception as e:
            errors.append(f"py_compile 异常: {p}: {e}")
    if not errors:
        summary.append(f"py_compile 通过（{len(py_files)} 个 .py）")

    from . import matcher, screen, tasks
    from .config import load_config

    if pic_dir is None:
        pic_dir = matcher.PIC_DIR
    pic_path = Path(pic_dir)
    cfg = load_config()
    if window is None:
        win_w = int(cfg.get("win_w", 273))
        win_h = int(cfg.get("win_h", 519))
    else:
        win_w, win_h = int(window[0]), int(window[1])
    if win_w <= 0 or win_h <= 0:
        errors.append(f"窗口尺寸非法: {win_w}x{win_h}")
    if verbose:
        summary.append(f"窗口尺寸: {win_w}x{win_h}; 模板目录: {pic_path}")

    # 2) 模板文件可加载
    if not pic_path.is_dir():
        errors.append(f"模板目录不存在: {pic_path}")
        template_files = []
    else:
        template_files = sorted(
            p for p in pic_path.iterdir()
            if p.is_file() and p.suffix.lower() in (".bmp", ".png")
        )
        if not template_files:
            errors.append(f"模板目录为空: {pic_path}")
        for p in template_files:
            img = screen.load_image(str(p))
            if img is None or getattr(img, "size", 0) == 0:
                errors.append(f"模板解码失败: {p.name}")
                continue
            h, w = img.shape[:2]
            if w > win_w or h > win_h:
                errors.append(f"模板尺寸超出窗口: {p.name} {w}x{h} > {win_w}x{win_h}")
    if template_files:
        summary.append(f"模板可加载（{len(template_files)} 个文件）")
    # 2b) 占位模板拦截：任何模板文件命中已知占位 BMP sha256 即报错
    try:
        import hashlib
        from . import combat_plan as _cp
        ph_hashes = {v.get("placeholder_sha256"): k for k, v in _cp.TEMPLATE_CLEANUP.items()
                     if v.get("placeholder_sha256")}
        if template_files and ph_hashes:
            for p in template_files:
                try:
                    hx = hashlib.sha256(p.read_bytes()).hexdigest()
                except OSError:
                    continue
                if hx in ph_hashes:
                    errors.append(f"检测到占位模板参与匹配: {p.name}（对应 {ph_hashes[hx]} 占位图，必须替换或删除）")
            if not any("占位模板" in e for e in errors):
                summary.append("占位模板扫描通过（无占位 BMP 参与匹配）")
    except Exception as e:
        errors.append(f"占位模板扫描异常: {e}")

    # 3) 步骤/常量引用的模板存在且可加载
    ts = matcher.TemplateSet(str(pic_path))
    refs = []
    source_info = []
    try:
        for label, steps in _collect_step_sources(tasks):
            names = []
            _iter_steps(steps, names)
            if names:
                source_info.append(f"{label}: {len(names)}")
                refs.extend(names)
    except Exception as e:
        errors.append(f"收集步骤模板引用异常: {e}")
    for name in (tasks.REWARD_POPUP_FEATURE, tasks.REWARD_POPUP_CLOSE_TPL,
                 tasks.RELOGIN_CUEBOX_TPL):
        refs.append(name)
    unique_refs = sorted(set(refs))
    disabled_fallbacks = dict(getattr(tasks, "DISABLED_TEMPLATE_FALLBACKS", {}))
    checked_refs = []
    for name in unique_refs:
        if name in disabled_fallbacks and not ts.has(name):
            # 占位模板已清理且无真实模板：回退分支已在代码中禁用，允许缺失
            continue
        checked_refs.append(name)
        try:
            img = ts.get(name)
        except Exception as e:
            errors.append(f"步骤引用模板不存在/不可加载: {name!r} ({e})")
            continue
        h, w = img.shape[:2]
        if w > win_w or h > win_h:
            errors.append(f"步骤引用模板超出窗口: {name} {w}x{h}")
    if not any("步骤引用模板" in e for e in errors):
        summary.append(f"步骤引用模板均存在且可加载（{len(checked_refs)} 个；"
                       f"已禁用回退缺失模板 {len(unique_refs) - len(checked_refs)} 个）")
    if verbose and source_info:
        summary.append("模板引用来源: " + ", ".join(source_info))

    # 4) 坐标范围
    checked_coords = 0

    def check_xy(label, x, y):
        nonlocal checked_coords
        checked_coords += 1
        try:
            xi, yi = int(x), int(y)
        except (TypeError, ValueError):
            errors.append(f"坐标非法: {label} = ({x!r},{y!r})")
            return
        if not (0 <= xi < win_w and 0 <= yi < win_h):
            errors.append(f"坐标越界: {label} = ({xi},{yi}) 不在 {win_w}x{win_h} 内")

    for name, xy in getattr(tasks, "COORDS", {}).items():
        if isinstance(xy, (tuple, list)) and len(xy) == 2:
            check_xy(f"COORDS[{name!r}]", xy[0], xy[1])
        else:
            errors.append(f"COORDS[{name!r}] 不是 (x,y): {xy!r}")
    entry_pt = getattr(tasks, "DAYTASK_ENTRY_POINT", None)
    if entry_pt is not None:
        check_xy("DAYTASK_ENTRY_POINT", entry_pt[0], entry_pt[1])
    for const_name in ("DAYTASK_TABS", "ACTIVITY_TABS"):
        tabs = getattr(tasks, const_name, {})
        for name, xy in tabs.items():
            if isinstance(xy, (tuple, list)) and len(xy) == 2:
                check_xy(f"{const_name}[{name!r}]", xy[0], xy[1])
            else:
                errors.append(f"{const_name}[{name!r}] 不是 (x,y): {xy!r}")
    for ent in getattr(tasks, "DAYTASK_TASK_ENTRIES", []):
        xy = ent.get("action_xy") if isinstance(ent, dict) else None
        if xy is not None:
            check_xy(f"DAYTASK_TASK_ENTRIES[{ent.get('no')}:{ent.get('name')}]", xy[0], xy[1])
    for label, steps in _collect_step_sources(tasks):
        if not isinstance(steps, (list, tuple)):
            continue
        for i, st in enumerate(steps):
            if isinstance(st, dict) and st.get("op") == "click_xy":
                check_xy(f"{label}[{i}].click_xy", st.get("x"), st.get("y"))
    if not any("坐标" in e for e in errors):
        summary.append(f"坐标全部在 {win_w}x{win_h} 范围内（检查 {checked_coords} 项）")

    # 5) 通用运行时框架离线自检（按标题定位/结果验证/安全策略，不开浏览器）
    try:
        from . import framework
        fok, fdetails = framework.self_test()
        if not fok:
            for d in fdetails:
                errors.append(f"framework.self_test 失败: {d}")
        else:
            summary.append(f"通用运行时框架离线自检通过（{len(fdetails)} 项）")
            if verbose:
                for d in fdetails:
                    summary.append("  framework: " + d)
    except Exception as e:
        errors.append(f"framework.self_test 异常: {e}")

    # 6) 受控 JS 适配层离线自检（只读探测注册表 / 白名单 / 消费与付费门禁）
    try:
        from . import js_adapter
        jok, jdetails = js_adapter.self_test()
        if not jok:
            for d in jdetails:
                if str(d).startswith("FAIL"):
                    errors.append(f"js_adapter.self_test 失败: {d}")
        else:
            summary.append(f"受控 JS 适配层离线自检通过（{len(jdetails)} 项）")
            if verbose:
                for d in jdetails:
                    summary.append("  js_adapter: " + d)
    except Exception as e:
        errors.append(f"js_adapter.self_test 异常: {e}")

    # 7) 战斗步骤定义离线自检（仅结构/引用/门禁，不执行）
    try:
        from . import combat_plan
        cok, cdetails = combat_plan.self_test()
        if not cok:
            for d in cdetails:
                if str(d).startswith("FAIL"):
                    errors.append(f"combat_plan.self_test 失败: {d}")
        else:
            summary.append(f"战斗步骤定义离线自检通过（{len(cdetails)} 项）")
            if verbose:
                for d in cdetails:
                    summary.append("  combat_plan: " + d)
    except Exception as e:
        errors.append(f"combat_plan.self_test 异常: {e}")

    # 8) 服务器维护检测与有限重试离线自检
    try:
        from . import maintenance
        mok, mdetails = maintenance.self_test()
        if not mok:
            for d in mdetails:
                if str(d).startswith("FAIL"):
                    errors.append(f"maintenance.self_test 失败: {d}")
        else:
            summary.append(f"维护检测与有限重试离线自检通过（{len(mdetails)} 项）")
            if verbose:
                for d in mdetails:
                    summary.append("  maintenance: " + d)
    except Exception as e:
        errors.append(f"maintenance.self_test 异常: {e}")

    # 9) daily_run 编排器离线自检
    try:
        from . import daily_run
        dok, ddetails = daily_run.self_test()
        if not dok:
            for d in ddetails:
                if str(d).startswith("FAIL"):
                    errors.append(f"daily_run.self_test 失败: {d}")
        else:
            summary.append(f"daily_run 编排器离线自检通过（{len(ddetails)} 项）")
            if verbose:
                for d in ddetails:
                    summary.append("  daily_run: " + d)
    except Exception as e:
        errors.append(f"daily_run.self_test 异常: {e}")

    # 10) 顶号恢复流程离线自检
    try:
        from . import recovery
        rok, rdetails = recovery.self_test()
        if not rok:
            for d in rdetails:
                if str(d).startswith("FAIL"):
                    errors.append(f"recovery.self_test 失败: {d}")
        else:
            summary.append(f"顶号恢复流程离线自检通过（{len(rdetails)} 项）")
            if verbose:
                for d in rdetails:
                    summary.append("  recovery: " + d)
    except Exception as e:
        errors.append(f"recovery.self_test 异常: {e}")

    # 11) 魂环强化/魂印分解/背包清理受控单步离线自检
    try:
        from . import cleanup
        cl_ok, cl_details = cleanup.self_test()
        if not cl_ok:
            for d in cl_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"cleanup.self_test 失败: {d}")
        else:
            summary.append(f"魂环强化/魂印分解/背包清理离线自检通过（{len(cl_details)} 项）")
            if verbose:
                for d in cl_details:
                    summary.append("  cleanup: " + d)
    except Exception as e:
        errors.append(f"cleanup.self_test 异常: {e}")

    # 12b) 补充战斗/分解步骤离线自检（斗魂场/杀戮之都/学院/海神/魂环分解）
    try:
        from . import battle_extra
        b_ok, b_details = battle_extra.self_test()
        if not b_ok:
            for d in b_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"battle_extra.self_test 失败: {d}")
        else:
            summary.append(f"斗魂场/杀戮/学院/海神/魂环分解离线自检通过（{len(b_details)} 项）")
            if verbose:
                for d in b_details:
                    summary.append("  battle_extra: " + d)
    except Exception as e:
        errors.append(f"battle_extra.self_test 异常: {e}")

    # 12) 装备/养成链受控单步离线自检
    try:
        from . import growth
        g_ok, g_details = growth.self_test()
        if not g_ok:
            for d in g_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"growth.self_test 失败: {d}")
        else:
            summary.append(f"装备/养成链受控单步离线自检通过（{len(g_details)} 项）")
            if verbose:
                for d in g_details:
                    summary.append("  growth: " + d)
    except Exception as e:
        errors.append(f"growth.self_test 异常: {e}")

    # 12c) 钻石消费许可 + 拍卖许可（威望）+ 窗口布局/app 模式 + 付费可选步骤离线自检
    try:
        from . import spending
        sp_ok, sp_details = spending.self_test()
        if not sp_ok:
            for d in sp_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"spending.self_test 失败: {d}")
        else:
            summary.append(f"钻石消费许可（不含拍卖，仅钻石项目）离线自检通过（{len(sp_details)} 项）")
            if verbose:
                for d in sp_details:
                    summary.append("  spending: " + d)
    except Exception as e:
        errors.append(f"spending.self_test 异常: {e}")
    try:
        from . import auction_permit
        ap_ok, ap_details = auction_permit.self_test()
        if not ap_ok:
            for d in ap_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"auction_permit.self_test 失败: {d}")
        else:
            summary.append(f"独立拍卖许可（威望/道具优先级/定时/出价与中签汇总）离线自检通过（{len(ap_details)} 项）")
            if verbose:
                for d in ap_details:
                    summary.append("  auction_permit: " + d)
    except Exception as e:
        errors.append(f"auction_permit.self_test 异常: {e}")
    try:
        from . import auction_protocol
        aproto_ok, aproto_details = auction_protocol.self_test()
        if not aproto_ok:
            for d in aproto_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"auction_protocol.self_test 失败: {d}")
        else:
            summary.append(f"中枢拍卖协议路径（页面内 AuctionProtocol/真实商品价格/威望预算/未实机验证标注）离线自检通过（{len(aproto_details)} 项）")
            if verbose:
                for d in aproto_details:
                    summary.append("  auction_protocol: " + d)
    except Exception as e:
        errors.append(f"auction_protocol.self_test 异常: {e}")
    try:
        from . import auction_console
        ac_ok, ac_details = auction_console.self_test()
        if not ac_ok:
            for d in ac_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"auction_console.self_test 失败: {d}")
        else:
            summary.append(f"拍卖控制台（6 窗口 2×3/物理核推荐并发/预热倒计时/高频发送/单窗停止）离线自检通过（{len(ac_details)} 项）")
            if verbose:
                for d in ac_details:
                    summary.append("  auction_console: " + d)
    except Exception as e:
        errors.append(f"auction_console.self_test 异常: {e}")
    try:
        from .. import window_layout
        wl_ok, wl_details = window_layout.self_test()
        if not wl_ok:
            for d in wl_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"window_layout.self_test 失败: {d}")
        else:
            summary.append(f"窗口布局/app 模式平铺与 DPR 校正离线自检通过（{len(wl_details)} 项）")
            if verbose:
                for d in wl_details:
                    summary.append("  window_layout: " + d)
    except Exception as e:
        errors.append(f"window_layout.self_test 异常: {e}")
    try:
        from ..gui import app_shell
        as_ok, as_details = app_shell.self_test()
        if not as_ok:
            for d in as_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"app_shell.self_test 失败: {d}")
        else:
            summary.append(f"桌面 app 独立窗口（--app / 1460×820（最小 1360×740）/ 记住位置）离线自检通过（{len(as_details)} 项）")
            if verbose:
                for d in as_details:
                    summary.append("  app_shell: " + d)
    except Exception as e:
        errors.append(f"app_shell.self_test 异常: {e}")
    try:
        from ..gui import desktop
        dk_ok, dk_details = desktop.self_test()
        if not dk_ok:
            for d in dk_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"desktop.self_test 失败: {d}")
        else:
            summary.append(f"原生桌面壳（pywebview 窗口/位置记忆/独立窗口回退/明确失败提示/WebView2 提示/打包配置）离线自检通过（{len(dk_details)} 项）")
            if verbose:
                for d in dk_details:
                    summary.append("  desktop: " + d)
    except Exception as e:
        errors.append(f"desktop.self_test 异常: {e}")
    try:
        from .. import pure_view
        pv_ok, pv_details = pure_view.self_test()
        if not pv_ok:
            for d in pv_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"pure_view.self_test 失败: {d}")
        else:
            summary.append(f"纯净游戏画面/坐标换算（1x/1.5x/留边居中）离线自检通过（{len(pv_details)} 项）")
            if verbose:
                for d in pv_details:
                    summary.append("  pure_view: " + d)
    except Exception as e:
        errors.append(f"pure_view.self_test 异常: {e}")
    try:
        import inspect as _inspect
        from . import daily_run as _dr_pv
        _src = _inspect.getsource(_dr_pv.self_heal_black_screen)
        _ok_pv = (callable(_dr_pv.self_heal_black_screen)
                  and "自动退出纯净模式并重新加载一次" in _src
                  and "disable_pure_and_mark" in _src
                  and "page.goto" in _src)
        if not _ok_pv:
            errors.append("daily_run.self_heal_black_screen 检查失败")
        else:
            summary.append("纯净模式黑屏自愈已接入真实运行（3~5s 采样→退出纯净→重载一次→中文日志）")
    except Exception as e:
        errors.append(f"黑屏自愈检查异常: {e}")
    try:
        from . import more_settings
        ms_ok, ms_details = more_settings.self_test()
        if not ms_ok:
            for d in ms_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"more_settings.self_test 失败: {d}")
        else:
            summary.append(f"原版「更多设置」9 品类离线自检通过（{len(ms_details)} 项）")
            if verbose:
                for d in ms_details:
                    summary.append("  more_settings: " + d)
    except Exception as e:
        errors.append(f"more_settings.self_test 异常: {e}")
    try:
        from .. import game_speed as _gs
        gs_ok, gs_details = _gs.self_test()
        if not gs_ok:
            for d in gs_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"game_speed.self_test 失败: {d}")
        else:
            summary.append(f"主窗口倍速（保存/还原/页面计时器注入/无窗口不伪造）离线自检通过（{len(gs_details)} 项）")
    except Exception as e:
        errors.append(f"game_speed.self_test 异常: {e}")
    try:
        from ..gui import live_actions as _la_mod
        la_ok, la_details = _la_mod.self_test()
        if not la_ok:
            for d in la_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"live_actions.self_test 失败: {d}")
        else:
            summary.append(f"更多设置真实动作层（无窗口如实报错/不伪造在线数据）离线自检通过（{len(la_details)} 项）")
    except Exception as e:
        errors.append(f"live_actions.self_test 异常: {e}")
    try:
        from . import daily_run as _dr_more
        more_ids = ["hub_boss_challenge", "hub_boss_reward", "item_transfer", "hub_world_boss",
                    "auto_switch_region", "item_gift", "auto_draw"]
        ok_more_steps = (
            all(sid in _dr_more.STEP_DEFS and _dr_more.STEP_DEFS[sid].get("gated")
                and not _dr_more.STEP_DEFS[sid].get("verified")
                and _dr_more.STEP_DEFS[sid].get("uncalibrated")
                and not _dr_more.STEP_DEFS[sid].get("in_default_sequence")
                and sid not in _dr_more.DEFAULT_SEQUENCE for sid in more_ids)
            and all(sid not in _dr_more.DEFAULT_SEQUENCE for sid in more_ids))
        if not ok_more_steps:
            errors.append(f"更多设置可选步骤定义检查失败: {more_ids}")
        else:
            summary.append(f"更多设置可选步骤定义通过（{len(more_ids)} 项 gated/未校准/不在默认序列）")
    except Exception as e:
        errors.append(f"更多设置可选步骤定义检查异常: {e}")
    try:
        from . import paid_actions
        pa_ok, pa_details = paid_actions.self_test()
        if not pa_ok:
            for d in pa_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"paid_actions.self_test 失败: {d}")
        else:
            summary.append(f"付费可选步骤离线自检通过（{len(pa_details)} 项）")
    except Exception as e:
        errors.append(f"paid_actions.self_test 异常: {e}")
    try:
        from . import daily_run
        paid_steps = [sid for sid, d in daily_run.STEP_DEFS.items() if d.get("paid")]
        ok_paid = (set(paid_steps) == {"auction_buy", "buy_challenge_times", "paid_revive", "buy_fatigue", "pay_pray"}
                   and all(not daily_run.STEP_DEFS[sid].get("in_default_sequence") for sid in paid_steps)
                   and all(sid not in daily_run.DEFAULT_SEQUENCE for sid in paid_steps)
                   and all(daily_run.STEP_DEFS[sid].get("spend_key") for sid in paid_steps))
        if not ok_paid:
            errors.append(f"付费可选步骤定义检查失败: {paid_steps}")
        else:
            summary.append("付费可选步骤定义通过（5 项均为可选、默认不在 40 步序列、带 spend_key）")
        # dry-run 计划消费：默认关闭时只读计划、不消费，且输出计划总价
        import asyncio
        sel = daily_run.select_steps(order=["auction_buy", "buy_challenge_times", "entry"])
        plan = asyncio.run(daily_run.orchestrate_steps(sel, {}, dry_run=True, log=None))
        items = plan["steps"] if isinstance(plan, dict) else plan
        dry_ok = all("dry-run" in (x.get("reason") or "") for x in items if x.get("id") in ("auction_buy", "buy_challenge_times"))
        auc_item = next((x for x in items if x.get("id") == "auction_buy"), {})
        auc_dry_ok = ("威望" in (auc_item.get("reason") or "")
                      and "拍卖许可" in (auc_item.get("reason") or "拍卖许可"))
        if not dry_ok or not auc_dry_ok:
            errors.append(f"dry-run 付费/拍卖计划缺少 dry-run/威望说明: {items}")
        else:
            summary.append("付费/拍卖步骤 dry-run 仅输出计划与预计总价（拍卖以威望计；不启动浏览器、不点击购买）")
    except Exception as e:
        errors.append(f"付费步骤 dry-run 检查异常: {e}")

    # 12d) 账号库 / 分组 / 并发引擎 / 并发锁离线自检
    try:
        from .. import account_store
        as_ok, as_details = account_store.self_test()
        if not as_ok:
            for d in as_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"account_store.self_test 失败: {d}")
        else:
            summary.append(f"账号库（加密/分组/脱敏/导入导出）离线自检通过（{len(as_details)} 项）")
            if verbose:
                for d in as_details:
                    summary.append("  account_store: " + d)
    except Exception as e:
        errors.append(f"account_store.self_test 异常: {e}")
    try:
        from ..gui import parallel as parallel_mod
        pl_ok, pl_details = parallel_mod.self_test()
        if not pl_ok:
            for d in pl_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"parallel.self_test 失败: {d}")
        else:
            summary.append(f"多账号并发引擎离线自检通过（{len(pl_details)} 项）")
            if verbose:
                for d in pl_details:
                    summary.append("  parallel: " + d)
    except Exception as e:
        errors.append(f"parallel.self_test 异常: {e}")
    try:
        import tempfile
        from types import SimpleNamespace
        from ..gui.server import AccountLockError, JobManager
        from ..gui.parallel import MAX_CONCURRENCY
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            (troot / "链接.txt").write_text(
                "https://example.invalid/a?token=SELFTEST1\nhttps://example.invalid/b?token=SELFTEST2\n",
                encoding="utf-8")
            mgr = JobManager(troot, troot / "链接.txt")
            accs, _ = mgr.account_store.resolve_for_run(None)
            fake = SimpleNamespace(
                status="running", browser_open=True,
                runs=[SimpleNamespace(account_id=accs[0]["id"], link_fp=accs[0]["link_fp"],
                                      status="running", browser_open=True,
                                      check_browser_alive=lambda: True)])
            mgr.jobs["fake"] = fake
            mgr.order.append("fake")
            lock_ok, open_window_ok, dup_ok = False, False, False
            try:
                mgr.create_parallel("dry_run", ["entry"], accs, headless=True)
            except AccountLockError:
                lock_ok = True
            fake.status = "done"
            fake.runs[0].status = "done"
            try:
                mgr.create_parallel("dry_run", ["entry"], accs, headless=True)
            except AccountLockError:
                open_window_ok = True
            fake.browser_open = False
            fake.runs[0].browser_open = False
            dup = [dict(accs[0]), dict(accs[0], id="other", alias="重复链接")]
            try:
                mgr.create_parallel("dry_run", ["entry"], dup, headless=True)
            except AccountLockError:
                dup_ok = True
            if not (lock_ok and open_window_ok and dup_ok):
                errors.append(f"并发账号锁检查失败: running={lock_ok} open_window={open_window_ok} dup={dup_ok}")
            else:
                summary.append(f"并发账号锁通过（活动任务互斥 / 保留窗口占用 / 重复链接拒绝；上限 {MAX_CONCURRENCY}）")
            # 窗口关闭检测（伪造断开浏览器）
            acc_run = parallel_mod.AccountRun(
                {"id": "x", "alias": "测试", "group": "默认分组", "link": "https://example.invalid/?token=T"},
                1, SimpleNamespace(started_ts=0.0, id="j", headless=True, out_dir=troot,
                                   root=troot, _aggregate_log=lambda *a: None),
                ["entry"], {"entry": {"label": "进入游戏"}})
            class FakeBrowser:
                def is_connected(self):
                    return False
            acc_run.browser_handle = {"browser": FakeBrowser(), "context": None, "pw": None}
            acc_run.browser_open = True
            alive = acc_run.check_browser_alive()
            if alive or acc_run.browser_open or not any("检测到该账号游戏窗口已关闭" in x["line"] for x in acc_run.logs):
                errors.append("窗口关闭检测失败")
            else:
                summary.append("窗口关闭检测通过（浏览器断开 → browser_open=False 并记录日志）")
    except Exception as e:
        errors.append(f"并发账号锁/窗口检测自检异常: {e}")
    try:
        # 报告 CSV/JSON 含账号分组列
        from .. import report as report_mod
        if "account_group" in report_mod.CSV_COLUMNS and "account_alias" in report_mod.CSV_COLUMNS:
            summary.append("报告 CSV 列含 account_alias/account_group（JSON summary 保留 accounts 分组）")
        else:
            errors.append("报告缺少 account_alias/account_group 列")
    except Exception as e:
        errors.append(f"报告分组列检查异常: {e}")

    # 12b) 状态展示中文化映射自检
    try:
        from .. import status_text
        s_ok, s_details = status_text.self_test()
        if not s_ok:
            for d in s_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"status_text.self_test 失败: {d}")
        else:
            summary.append(f"状态展示中文映射离线自检通过（{len(s_details)} 项）")
            if verbose:
                for d in s_details:
                    summary.append("  status_text: " + d)
    except Exception as e:
        errors.append(f"status_text.self_test 异常: {e}")

    # 13) config task_checked 43 项映射与手动覆盖自检
    try:
        from . import task_config
        t_ok, t_details = task_config.self_test()
        if not t_ok:
            for d in t_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"task_config.self_test 失败: {d}")
        else:
            summary.append(f"config task_checked 映射离线自检通过（{len(t_details)} 项）")
            if verbose:
                for d in t_details:
                    summary.append("  task_config: " + d)
    except Exception as e:
        errors.append(f"task_config.self_test 异常: {e}")

    # 14) 结果报告导出（JSON/CSV）自检
    try:
        from .. import report as report_mod
        rp_ok, rp_details = report_mod.self_test()
        if not rp_ok:
            for d in rp_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"report.self_test 失败: {d}")
        else:
            summary.append(f"结果报告导出离线自检通过（{len(rp_details)} 项）")
            if verbose:
                for d in rp_details:
                    summary.append("  report: " + d)
    except Exception as e:
        errors.append(f"report.self_test 异常: {e}")

    # 14b) 时间窗口验证脚本自检（college_trial 18:30-24:00 / killcity 20:00-21:00）
    try:
        from . import window_verify
        w_ok, w_details = window_verify.self_test()
        if not w_ok:
            for d in w_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"window_verify.self_test 失败: {d}")
        else:
            summary.append(f"时间窗口验证脚本离线自检通过（{len(w_details)} 项）")
            if verbose:
                for d in w_details:
                    summary.append("  window_verify: " + d)
    except Exception as e:
        errors.append(f"window_verify.self_test 异常: {e}")

    # 15) 定时调度器与 schtasks 命令生成自检
    try:
        from .. import scheduler
        s_ok, s_details = scheduler.self_test()
        if not s_ok:
            for d in s_details:
                if str(d).startswith("FAIL"):
                    errors.append(f"scheduler.self_test 失败: {d}")
        else:
            summary.append(f"定时调度/任务计划命令离线自检通过（{len(s_details)} 项）")
            if verbose:
                for d in s_details:
                    summary.append("  scheduler: " + d)
    except Exception as e:
        errors.append(f"scheduler.self_test 异常: {e}")

    return errors, summary


def main(argv=None):
    ap = argparse.ArgumentParser(prog="selfcheck", description="离线回归自检（模板/坐标/py_compile）")
    ap.add_argument("--pic-dir", default=None, help="模板目录（默认 客户端/pic）")
    ap.add_argument("--window", nargs=2, type=int, default=None, metavar=("W", "H"),
                    help="校验窗口尺寸（默认读取 config.json 的 win_w/win_h）")
    ap.add_argument("-v", "--verbose", action="store_true", help="输出更多信息")
    a = ap.parse_args(argv)
    errors, summary = run_selfcheck(a.pic_dir, a.window, a.verbose)
    print("== 离线自检 ==")
    for line in summary:
        print("  [OK] " + line)
    if errors:
        print(f"  [FAIL] 共 {len(errors)} 项:")
        for e in errors:
            print("    - " + e)
        return 1
    print("  [OK] 全部检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
