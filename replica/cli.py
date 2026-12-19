"""命令行：

  python -m replica.cli license machine-code       # 打印本机机器码（可复制）
  python -m replica.cli license status             # 查看授权状态（含剩余天数、功能位）
  python -m replica.cli license activate <CODE>    # 粘贴授权码激活
  python -m replica.cli license import-revocation <PATH>  # 手动导入吊销列表
  python -m replica.cli catalog
  python -m replica.cli open   <链接...> | --file links.txt  [--keep] [--headless]
  python -m replica.cli daily  <链接> | --file 链接.txt  [--tasks 签到,邮件|all] [--click "a,@x,y"]
                               [--max-popup-rounds 10] [--dry-run]
                               [--list-tasks] [--calibrate main.png] [--shot s.png] [--keep] [--headless]
  python -m replica.cli <platform> <account> <password> ...   # 账号登录抓 token（浏览器）
"""
import argparse
import asyncio
import json
import pathlib
import sys

from .links import build_link, LINK_TYPES, TYPE_ALIASES, DEFAULT_TYPE, resolve_type
from .links_io import read_links
from .licensing.policy import is_dev_mode, dev_mode_status, DEV_MODE_LABEL


# ---------------------------------------------------------------------------
# 授权守卫
# ---------------------------------------------------------------------------
_WHITELIST_CMDS = {"license", "catalog", "list", "platforms", "--help", "-h", "--version"}
_CMD_REQUIRED_FLAGS = {
    "open": ("login",),
    "daily": ("login", "daily"),
    "__default__": ("login",),
}


def _safe_license_status():
    """启动校验：读取授权状态；缺依赖或异常时返回带中文说明的失败状态。"""
    if is_dev_mode():
        return dev_mode_status()
    try:
        from .licensing.license_store import build_license_status
        return build_license_status()
    except Exception as e:
        return {
            "ok": False,
            "status": "error",
            "status_label": "授权组件异常",
            "message": f"无法读取授权状态：{type(e).__name__}: {e}",
            "detail": "请确认已安装依赖：pip install -r requirements.txt（需要 cryptography>=41.0）",
            "machine_code": "",
            "license": None,
            "warnings": [],
        }


def _print_license_failure(st):
    print("\n[失败] 授权不可用：" + str(st.get("status_label") or "授权异常"))
    print("   " + str(st.get("message") or "授权校验失败"))
    if st.get("detail"):
        print("   详情：" + str(st["detail"]))
    mc = st.get("machine_code") or ""
    if mc:
        print("   本机机器码：" + mc)
    print("   请打开「小瑞日常」主界面顶部横幅「去激活」，或进入 设置 → 授权 粘贴授权码激活；")
    print("   也可运行：python -m replica.cli license activate <授权码>")


def _check_license(required_flags=None, status=None):
    """启动/入口授权校验：未授权/过期/吊销/机器不匹配时中文提示并阻断；>15 天不打扰。"""
    if is_dev_mode():
        print("[授权] " + DEV_MODE_LABEL)
        return True
    st = status if status is not None else _safe_license_status()
    if not st.get("ok"):
        _print_license_failure(st)
        return False
    if st.get("status") == "expiring":
        print("[授权提醒] " + str(st.get("message") or "授权即将到期，请及时续期。"))
    elif st.get("status") == "valid":
        # 剩余 >15 天：静默不打扰
        pass
    lic = st.get("license") or {}
    flags = set(lic.get("flags") or [])
    missing = [f for f in (required_flags or []) if f not in flags]
    if missing:
        print("\n[失败] 当前授权缺少功能位：" + "、".join(missing))
        print("   现有功能：" + ("、".join(lic.get("flags") or []) or "（无）"))
        print("   请联系签发方升级授权。")
        return False
    return True


def _cmd_license(argv):
    """license 子命令：machine-code / status / activate / import-revocation。"""
    ap = argparse.ArgumentParser(prog="license", description="小瑞日常授权管理")
    sub = ap.add_subparsers(dest="act", required=True)
    sub.add_parser("machine-code", help="打印本机机器码（RD1-…，可复制发给签发方）")
    sub.add_parser("status", help="查看当前授权详细状态")
    act_p = sub.add_parser("activate", help="粘贴签发方提供的授权码，激活/续期本机授权")
    act_p.add_argument("code", help="授权码（可含换行/空格/连字符）")
    imp_p = sub.add_parser("import-revocation", help="手动导入签发方提供的吊销列表 .bin")
    imp_p.add_argument("path", help="吊销列表文件路径（.bin）")
    args = ap.parse_args(argv)

    from .licensing.machine import get_machine_identity
    from .licensing.codec import date_for_epoch_day

    if args.act == "machine-code":
        print(get_machine_identity().code)
        return 0

    if args.act == "status":
        if is_dev_mode():
            st = dev_mode_status()
        else:
            from .licensing.license_store import build_license_status
            st = build_license_status()
        lic = st.get("license")
        print("=" * 60)
        print("  小瑞日常授权状态")
        print("=" * 60)
        print(f"  状态：       {st.get('status_label')}（{st.get('status')}）")
        print(f"  说明：       {st.get('message')}")
        if st.get("detail"):
            print(f"  详情：       {st.get('detail')}")
        print(f"  本机机器码： {st.get('machine_code')}")
        if lic:
            print(f"  授权类型：   {lic.get('edition_name')}")
            print(f"  到期日：     {lic.get('expiry_date')}（剩余 {lic.get('days_remaining')} 天）")
            print(f"  功能位：     {'、'.join(lic.get('flag_labels') or lic.get('flags') or []) or '（无）'}")
            print(f"  最大窗口数： {lic.get('max_windows')}")
            print(f"  序列号/kid： #{lic.get('serial')} / kid={lic.get('kid')}")
        for w in (st.get("warnings") or []):
            print(f"  [提醒] {w.get('message')}")
        print("=" * 60)
        return 0 if st.get("ok") else 1

    if args.act == "activate":
        code = (args.code or "").strip()
        if not code or code == "<授权码>":
            print("[失败] 授权码为空，请粘贴完整的单行或多行授权码。")
            return 2
        print("正在校验授权码…")
        from .licensing.license_store import activate_license_code
        result = activate_license_code(code)
        if result.ok:
            p = result.payload
            flags_txt = "、".join(result.summary_flags) or "（无）"
            print("[成功] 激活成功（授权码已保存，立即生效）")
            print(f"   serial:       {p.serial}")
            print(f"   到期日:       {date_for_epoch_day(p.expiry_day)}")
            print(f"   功能:         {flags_txt}")
            print(f"   窗口上限:     {p.max_windows}")
            return 0
        err = result.error
        print("[失败] 校验失败")
        if err:
            print(f"   [{err.severity.name}] {err.message}")
            if err.detail:
                print(f"   详情：{err.detail}")
        return 1

    if args.act == "import-revocation":
        import shutil
        src = pathlib.Path(args.path)
        if not src.exists():
            print(f"[失败] 吊销列表文件不存在：{src}")
            return 2
        try:
            from .licensing.revocation import verify_revocation
            rl = verify_revocation(src.read_bytes())
            print(f"[成功] 吊销列表验签通过：version={rl.list_version}, entries={len(rl.entries)}, kid={rl.issuer_kid}")
        except Exception as e:
            print(f"[失败] 吊销列表无效：{e}")
            return 1
        from .licensing.license_store import revocation_import_path
        dst = revocation_import_path()
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        print(f"[已导入] {dst}")
        return 0
    return 2


def _cmd_catalog():
    from .catalog import PLATFORM_CATALOG
    from .platforms import PLATFORMS
    print("== 可驱动平台 ==")
    conf_cn = {"high": "高", "medium": "中", "low": "低"}
    for k, v in PLATFORMS.items():
        c = str(v.get("confidence", ""))
        print(f"  {k:12} {v['name']:18} 置信度={conf_cn.get(c, c)}")
    print("\n== 全部目录 ==")
    for k, v in PLATFORM_CATALOG.items():
        print(f"  {k:12} {v.get('name',''):18} {v.get('login','')}")


def _cmd_open(args):
    from .open_links import open_links
    ap = argparse.ArgumentParser(prog="open", description="按直连链接开窗（不需账号密码）")
    ap.add_argument("links", nargs="*")
    ap.add_argument("--file", help="从文件读取（支持粘连链接）")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args(args)
    links = list(a.links)
    if a.file:
        links += read_links(a.file)
    if not links:
        print("没有提供链接")
        return
    asyncio.run(open_links(links, headless=a.headless, keep_open=a.keep))


def _cmd_daily(args):
    from .daily.runner import run, screenshot_only, entry_and_shot
    from .daily.tasks import (DAILY_STEPS, ENTRY, REWARD_POPUP_MAX_ROUNDS,
                              build_daily_steps, build_free_daily,
                              steps_from_clicks, TASK_CANDIDATES)
    ap = argparse.ArgumentParser(prog="daily", description="开链接跑日常（图像匹配点击）")
    ap.add_argument("link", nargs="?", default=None)
    ap.add_argument("--file", help="从文件读取链接（取第一条）")
    ap.add_argument("--tasks", help="任务名，逗号分隔；或 all")
    ap.add_argument("--free-daily", action="store_true", help="跑免费日常(资源找回+拟态领取+每日必做免费项)")
    ap.add_argument("--enter", action="store_true", help="先跑入口流程(进游戏)再执行 --click 步骤")
    ap.add_argument("--list-tasks", action="store_true", help="列出候选任务步骤")
    ap.add_argument("--click", help="逗号分隔点击步骤：模板名 或 @x,y")
    ap.add_argument("--shot", help="仅截图（开链后）")
    ap.add_argument("--calibrate", help="跑入口流程后截主界面图（校准用）")
    ap.add_argument("--end-shot", help="步骤跑完后自动截图到该路径（验证用）")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--ready", default="", help="等待该模板出现再开始（默认无）")
    ap.add_argument("--thresh", type=float, default=None,
                    help="默认模板匹配阈值（缺省读取 config.json 的 sim，未配置时为 0.85）")
    ap.add_argument("--max-popup-rounds", type=int, default=REWARD_POPUP_MAX_ROUNDS,
                    help=f"奖励弹窗最大关闭轮次（默认 {REWARD_POPUP_MAX_ROUNDS}；循环清空直到稳定或达到上限）")
    ap.add_argument("--dry-run", action="store_true",
                    help="试运行预览：所有点击只记录将要点击的模板、坐标、分数，不真正点击")
    ap.add_argument("--claim-daytask", default="", metavar="标题[,标题...]",
                    help="通用运行时框架：进入游戏→每日必做→按标题定位并领取（校验+前后截图+验证）")
    ap.add_argument("--claim-sign", action="store_true",
                    help="通用运行时框架：进入游戏→活动福利→签到页→按运行时状态领取当日签到")
    ap.add_argument("--out-dir", default="",
                    help="运行时领取的截图/结果输出目录（默认 open_verify/runtime_<action>）")
    ap.add_argument("--allow-purchase-related", action="store_true",
                    help="显式开启标题含购买/礼包的任务奖励领取（默认关闭）")
    ap.add_argument("--allow-consumable", action="store_true",
                    help="显式开启会消耗资源的动作（如补签/找回，默认关闭）")
    ap.add_argument("--allow-paid", action="store_true",
                    help="显式开启钻石/付费/购买类动作（默认关闭，不建议自动执行）")
    ap.add_argument("--daily-run", action="store_true",
                    help="运行日常编排器：入口→清弹窗→每日登录/魂兽森林/特训/世界首领→签到→邮件→活跃宝箱→活动子标签→资源找回(受控)")
    ap.add_argument("--only", default="", help="daily_run 仅执行指定步骤（逗号分隔）")
    ap.add_argument("--skip", default="", help="daily_run 跳过指定步骤（逗号分隔）")
    ap.add_argument("--account-delay", type=float, default=1.0,
                    help="多账号切换时每账号结束后的等待秒数（默认 1.0）")
    ap.add_argument("--account-switch", dest="account_switch", action="store_true", default=True,
                    help="切号循环开关：多账号按链接.txt逐行顺序切号（默认开启）")
    ap.add_argument("--no-account-switch", dest="account_switch", action="store_false",
                    help="关闭切号循环：仅执行链接.txt 第 1 条链接")
    ap.add_argument("--channel", default="",
                    help="浏览器通道：留空=Playwright Chromium；chrome=使用系统 Chrome（channel=chrome）")
    ap.add_argument("--maintenance-retries", type=int, default=3,
                    help="维护时入口最大尝试次数（默认 3）")
    ap.add_argument("--maintenance-interval", type=float, default=30.0,
                    help="维护重试间隔秒数（默认 30）")
    ap.add_argument("--entry-retries", type=int, default=2,
                    help="入口失败（非维护）自动延时重试次数（默认 2；0=不重试）")
    ap.add_argument("--entry-retry-delay", type=float, default=5.0,
                    help="入口失败重试间隔秒数（默认 5）")
    ap.add_argument("--step-interval", type=float, default=0.0,
                    help="步骤间等待秒数（默认 0；例如 2 表示每步之间等待 2 秒）")
    ap.add_argument("--from-config", nargs="?", const="", default=None, metavar="PATH",
                    help="读取 客户端/config.json 的任务勾选（task_checked）映射为执行顺序（可选指定配置文件路径）")
    ap.add_argument("--task-override", default="",
                    help="配合 --from-config 手动覆盖步骤顺序（逗号分隔步骤标识，未知步骤报错）")
    ap.add_argument("--unlock-gated", action="store_true",
                    help="解锁未实机验证的默认不执行步骤（仅只读探测，不点击招财/找回）")
    a = ap.parse_args(args)

    if a.list_tasks:
        for t in TASK_CANDIDATES:
            print(f"  {t['name']:8} -> " + ", ".join(s if isinstance(s, str) else s.get("template", s.get("op")) for s in t["steps"]))
        return

    link = a.link
    links = []
    if a.file:
        links = read_links(a.file)
    if link:
        links = [link] + list(links)
    if not links:
        print("需要 link 或 --file")
        return
    link = links[0]

    if a.calibrate:
        asyncio.run(entry_and_shot(link, a.calibrate, headless=a.headless))
        return
    if a.shot:
        asyncio.run(screenshot_only(link, a.shot, headless=a.headless))
        return

    if a.daily_run:
        from .daily.daily_run import run_daily_multi
        from .daily.framework import SafetyPolicy
        order = None
        task_cfg_info = None
        if a.from_config is not None:
            from .daily.task_config import resolve_task_config
            try:
                tc = resolve_task_config(
                    config_path=(a.from_config or None),
                    override=(a.task_override or None))
            except ValueError as e:
                print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
                return
            order = tc["effective_order"]
            task_cfg_info = {
                "config_path": tc["config_path"],
                "found": tc["found"],
                "task_checked_total": tc["task_checked_total"],
                "mapped_tasks": tc["mapped_tasks"],
                "unmapped": [{"task": u["task"], "status": u.get("status", ""),
                              "reason": u["reason"]} for u in tc["unmapped"]],
                "order": order,
                "override_used": tc["override_used"],
            }
            if not order:
                print(json.dumps({"ok": False, "error": "配置任务勾选（task_checked）未映射到可执行步骤",
                                  "task_config": task_cfg_info}, ensure_ascii=False))
                return
            # 输出去向（已映射/未映射）但保持 stdout 最终 JSON 单一对象
        pol = SafetyPolicy(allow_purchase_related=a.allow_purchase_related,
                           allow_consumable=a.allow_consumable,
                           allow_paid=a.allow_paid)
        res = asyncio.run(run_daily_multi(
            links, out_dir=a.out_dir or None, headless=a.headless, dry_run=a.dry_run,
            only=a.only or None, skip=a.skip or None, order=order,
            max_popup_rounds=a.max_popup_rounds,
            maintenance_retries=a.maintenance_retries,
            maintenance_interval_s=a.maintenance_interval,
            policy=pol, unlock_gated=a.unlock_gated,
            account_delay_s=a.account_delay, channel=(a.channel or None),
            account_switch=a.account_switch,
            step_interval_s=a.step_interval, entry_retries=a.entry_retries,
            entry_retry_delay_s=a.entry_retry_delay))
        from .daily.daily_run import STEP_DEFS
        from .status_text import mode_label, status_counts_text
        st_counts = res.get("status_counts") or {}
        failed_ids = res.get("failed_ids") or []
        out = {"ok": bool(res.get("ok")), "dry_run": bool(res.get("dry_run")),
               "mode_text": mode_label("dry_run" if a.dry_run else "real"),
               "maintenance": bool(res.get("maintenance")),
               "steps_total": res.get("steps_total"),
               "steps_ok": res.get("steps_ok"),
               "steps_failed": res.get("steps_failed", 0),
               "failed_ids": failed_ids,
               "failed_labels": [STEP_DEFS.get(x, {}).get("label", x) for x in failed_ids],
               "steps_already_done": res.get("steps_already_done", 0),
               "status_counts": res.get("status_counts"),
               "status_counts_text": status_counts_text(st_counts),
               "elapsed_s": res.get("elapsed_s")}
        if task_cfg_info is not None:
            out["task_config"] = task_cfg_info
        if res.get("multi_account"):
            out.update({"accounts_total": res.get("accounts_total"),
                        "accounts_ok": res.get("accounts_ok"),
                        "accounts_failed": res.get("accounts_failed"),
                        "failed_accounts": res.get("failed_accounts"),
                        "account_switch": bool(a.account_switch)})
        print(json.dumps(out, ensure_ascii=False))
        return

    if a.claim_daytask or a.claim_sign:
        from .daily.runner import run_claim_daytask, run_claim_sign
        if a.claim_daytask:
            titles = [x.strip() for x in a.claim_daytask.split(",") if x.strip()]
            out_dir = a.out_dir or "open_verify/runtime_daytask"
            res = asyncio.run(run_claim_daytask(
                link, titles, out_dir, headless=a.headless,
                max_popup_rounds=a.max_popup_rounds, dry_run=a.dry_run,
                allow_purchase_related=a.allow_purchase_related,
                allow_consumable=a.allow_consumable, allow_paid=a.allow_paid))
        else:
            out_dir = a.out_dir or "open_verify/runtime_sign"
            res = asyncio.run(run_claim_sign(
                link, out_dir, headless=a.headless,
                max_popup_rounds=a.max_popup_rounds, dry_run=a.dry_run))
        print(json.dumps({"ok": bool(res.get("ok")), "out_dir": out_dir},
                         ensure_ascii=False))
        return

    if a.free_daily:
        steps = build_free_daily()
    elif a.click:
        steps = steps_from_clicks(a.click)
        if a.enter:
            steps = list(ENTRY) + steps
    elif a.tasks:
        if a.tasks.strip().lower() == "all":
            steps = build_daily_steps(None)
        else:
            steps = build_daily_steps([x.strip() for x in a.tasks.split(",") if x.strip()])
        if a.enter:
            steps = list(ENTRY) + steps
    else:
        steps = DAILY_STEPS

    asyncio.run(run(link, steps, headless=a.headless, keep=a.keep,
                    ready_template=a.ready or None, thresh=a.thresh,
                    end_shot=a.end_shot, max_popup_rounds=a.max_popup_rounds,
                    dry_run=a.dry_run))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # 启动校验：始终调用 build_license_status()（未授权/过期/吊销/机器不匹配不静默失败）
    _startup_status = _safe_license_status()
    if not argv:
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "license":
        return _cmd_license(argv[1:])
    if cmd in ("catalog", "list", "platforms"):
        _cmd_catalog()
        return 0
    if cmd in ("-h", "--help", "--version"):
        print(__doc__)
        return 0

    # 入口守卫：未授权/过期/吊销/机器不匹配 → 中文提示并阻断；>15 天不打扰
    required = _CMD_REQUIRED_FLAGS.get(cmd, _CMD_REQUIRED_FLAGS["__default__"])
    if not _check_license(required, status=_startup_status):
        return 1

    if cmd == "open":
        _cmd_open(argv[1:])
        return 0
    if cmd == "daily":
        _cmd_daily(argv[1:])
        return 0

    # 账号登录抓 token
    from .browser_capture import capture
    from .platforms import get
    ap = argparse.ArgumentParser(description="账号登录抓 token（浏览器）")
    ap.add_argument("platform")
    ap.add_argument("account")
    ap.add_argument("password")
    ap.add_argument("--gid", default=None)
    ap.add_argument("--small", default=None)
    ap.add_argument("--type", default=None,
                    help="链接类型：z7xz/7tu7tu/50pk/yihao/xinwan/zhuzyou/xiaotonghua 或 type1..type7 / 1..7")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args(argv)
    cfg = get(args.platform)
    res = asyncio.run(capture(args.platform, args.account, args.password,
                              gid=args.gid, small_account=args.small,
                              headless=args.headless, debug=args.debug))
    shown = {k: ("<略>" if k in ("raw", "_diag") else v) for k, v in res.items()}
    print(json.dumps(shown, ensure_ascii=False, indent=2))
    if args.debug and res.get("_diag"):
        p = pathlib.Path(f"replica/_probe_{args.platform}.json")
        p.write_text(json.dumps(res["_diag"], ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"诊断已写入 {p}")
    lt = args.type or cfg.get("link_type") or DEFAULT_TYPE
    if res.get("token"):
        print(build_link(lt, token=res["token"], time=res.get("time"), sign=res.get("sign"),
                         gid=res.get("gid") or "", pid=res.get("pid") or ""))
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)