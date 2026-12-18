"""命令行：

  python -m replica.cli catalog
  python -m replica.cli license machine-code       # 打印本机机器码（可复制）
  python -m replica.cli license status             # 查看授权状态（含剩余天数、功能位）
  python -m replica.cli license activate <CODE>    # 粘贴授权码激活
  python -m replica.cli license import-revocation <PATH>  # 手动导入吊销列表
  python -m replica.cli open   <链接...> | --file links.txt  [--keep] [--headless]
  python -m replica.cli daily  <链接> | --file 链接.txt  [--tasks 签到,邮件|all] [--click "a,@x,y"]
                               [--list-tasks] [--calibrate main.png] [--shot s.png] [--keep] [--headless]
  python -m replica.cli <platform> <account> <password> ...   # 账号登录抓 token（浏览器）
"""
import argparse
import asyncio
import json
import pathlib
import shutil
import sys
from typing import List, Optional

from .links import build_link, LINK_TYPES, DEFAULT_TYPE
from .links_io import read_links


# ---------------------------------------------------------------------------
# 授权守卫
# ---------------------------------------------------------------------------

# 白名单命令：这些命令不触发授权校验（license 自身、目录查看、帮助）
_WHITELIST_CMDS = {"license", "catalog", "list", "platforms", "--help", "--version", "-h"}

# 各命令所需的功能位
_CMD_REQUIRED_FLAGS = {
    "open": ("login",),
    "daily": ("login", "daily"),
    # 账号登录抓 token 也需要 login
    "__default__": ("login",),
}


def _check_license(required_flags: Optional[List[str]] = None) -> bool:
    """检查授权状态。失败时打印中文提示并返回 False。

    required_flags: 该命令需要的功能位，缺失时会提示。
    """
    from .licensing.license_store import verify_saved_license, format_status_banner
    from .licensing.verify import Severity

    result = verify_saved_license()

    if not result.ok:
        err = result.error
        if err:
            # L1 no_license 用更友好的语气引导激活
            if err.code == "no_license":
                print("\n⚠️  尚未激活授权码")
                print("   请到签发方获取授权码后运行：")
                print("     python -m replica.cli license activate <粘贴授权码>")
            else:
                print(f"\n❌  授权不可用 [{err.severity.name}]")
                print(f"   {err.message}")
                if err.detail:
                    print(f"   详情：{err.detail}")
            print("\n   （可用 license status 查看完整状态）")
        else:
            print("\n❌  授权不可用")
        return False

    # 功能位检查
    if required_flags:
        have = set(result.summary_flags)
        missing = [f for f in required_flags if f not in have]
        if missing:
            print(f"\n❌  当前授权缺少功能位：{', '.join(missing)}")
            print(f"   现有功能：{'、'.join(result.summary_flags) or '(无)'}")
            print(f"   请联系签发方升级授权。")
            return False

    # 正常情况下打印横幅（只在有终端时）
    if sys.stdout.isatty():
        print(format_status_banner(result))
    return True


# ---------------------------------------------------------------------------
# license 子命令
# ---------------------------------------------------------------------------

def _cmd_license(argv: List[str]) -> int:
    """处理 license 子命令。返回退出码（0 成功；其他失败）。"""
    ap = argparse.ArgumentParser(
        prog="license",
        description="ReaDouLuo 授权管理：查看机器码、激活、状态、导入吊销列表。",
    )
    sub = ap.add_subparsers(dest="act", required=True)

    sub.add_parser("machine-code",
                   help="打印本机机器码（含 RD1- 前缀，可复制发给签发方）")

    sub.add_parser("status",
                   help="查看当前授权详细状态（serial、到期日、功能位、窗口上限）")

    act_p = sub.add_parser("activate",
                           help="粘贴签发方提供的授权码，激活本机授权")
    act_p.add_argument("code", help="授权码（可含换行/连字符，粘贴完整即可）")

    imp_p = sub.add_parser("import-revocation",
                           help="手动导入签发方提供的吊销列表 .bin 文件")
    imp_p.add_argument("path", help="吊销列表文件路径（.bin）")

    args = ap.parse_args(argv)

    from .licensing.machine import get_machine_identity
    from .licensing.license_store import (
        save_license, load_license, verify_saved_license,
        activate_license_code, print_status_report, revocation_import_path,
    )
    from .licensing.verify import Severity

    if args.act == "machine-code":
        identity = get_machine_identity()
        mc = identity.code
        print(mc)
        if sys.stdout.isatty():
            tags_str = ", ".join(f"{k}={v}" for k, v in identity.tags.items() if v != 0)
            print(f"\n（机器 fp: {identity.fp.hex()}）")
            if tags_str:
                print(f"（有效因子: {tags_str}）")
        return 0

    if args.act == "status":
        result = verify_saved_license()
        print_status_report(result)
        return 0 if result.ok else 1

    if args.act == "activate":
        code = args.code.strip()
        if not code or code == "<粘贴授权码>":
            print("❌ 授权码为空，请粘贴完整的单行或多行授权码。")
            print("   示例：python -m replica.cli license activate RDLC1-040G0-...")
            return 2
        # 先完整校验，通过后才写入（失败不覆盖旧授权）
        print("📝 正在校验授权码...")
        result = activate_license_code(code)
        if result.ok:
            p = result.payload
            from .licensing.codec import date_for_epoch_day
            flags_txt = "、".join(result.summary_flags) or "(无)"
            print(f"✅  激活成功（授权码已保存）")
            print(f"   serial:       {p.serial}")
            print(f"   到期日:       {date_for_epoch_day(p.expiry_day)}")
            print(f"   功能:         {flags_txt}")
            print(f"   窗口上限:     {p.max_windows}")
            return 0
        else:
            err = result.error
            print(f"❌  校验失败")
            if err:
                print(f"   [{err.severity.name}] {err.message}")
                if err.detail:
                    print(f"   详情：{err.detail}")
            return 1

    if args.act == "import-revocation":
        import os
        src = pathlib.Path(args.path)
        if not src.exists():
            print(f"❌ 吊销列表文件不存在：{src}")
            return 2
        # 先验签再复制
        try:
            from .licensing.revocation import verify_revocation, decode_revocation
            buf = src.read_bytes()
            rl = verify_revocation(buf)  # 会 CRC + 验签 + 结构校验
            print(f"✅  吊销列表验签通过：version={rl.list_version}, entries={len(rl.entries)}, "
                  f"kid={rl.issuer_kid}")
        except Exception as e:
            print(f"❌ 吊销列表无效：{e}")
            return 1
        dst = revocation_import_path()
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        print(f"📦 已导入：{dst}")
        return 0

    return 2


# ---------------------------------------------------------------------------
# 原有命令处理
# ---------------------------------------------------------------------------

def _cmd_catalog():
    from .catalog import PLATFORM_CATALOG
    from .platforms import PLATFORMS
    print("== 可驱动平台 ==")
    for k, v in PLATFORMS.items():
        print(f"  {k:12} {v['name']:18} confidence={v['confidence']}")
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
    from .daily.tasks import (DAILY_STEPS, ENTRY, build_daily_steps, build_free_daily,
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
    ap.add_argument("--thresh", type=float, default=0.75)
    a = ap.parse_args(args)

    if a.list_tasks:
        for t in TASK_CANDIDATES:
            print(f"  {t['name']:8} -> " + ", ".join(s if isinstance(s, str) else s.get("template", s.get("op")) for s in t["steps"]))
        return

    link = a.link
    if not link and a.file:
        ls = read_links(a.file)
        link = ls[0] if ls else None
    if not link:
        print("需要 link 或 --file")
        return

    if a.calibrate:
        asyncio.run(entry_and_shot(link, a.calibrate, headless=a.headless))
        return
    if a.shot:
        asyncio.run(screenshot_only(link, a.shot, headless=a.headless))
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
                    end_shot=a.end_shot))


# ---------------------------------------------------------------------------
# main 分发
# ---------------------------------------------------------------------------

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(__doc__)
        return 0

    cmd = argv[0]

    # --- 1. 白名单：直接分发，不做授权校验 ---
    if cmd in ("license",):
        return _cmd_license(argv[1:]) or 0
    if cmd in ("catalog", "list", "platforms"):
        _cmd_catalog()
        return 0
    if cmd in ("-h", "--help"):
        print(__doc__)
        return 0

    # --- 2. 入口守卫 ---
    required = list(_CMD_REQUIRED_FLAGS.get(cmd, _CMD_REQUIRED_FLAGS["__default__"]))
    ok = _check_license(required_flags=required)
    if not ok:
        return 1

    # --- 3. 分发原有命令 ---
    if cmd == "open":
        _cmd_open(argv[1:])
        return 0
    if cmd == "daily":
        _cmd_daily(argv[1:])
        return 0

    # 账号登录抓 token（未识别子命令 → 按 platform 处理）
    from .browser_capture import capture
    from .platforms import get
    ap = argparse.ArgumentParser(description="账号登录抓 token（浏览器）")
    ap.add_argument("platform")
    ap.add_argument("account")
    ap.add_argument("password")
    ap.add_argument("--gid", default=None)
    ap.add_argument("--small", default=None)
    ap.add_argument("--type", default=None, choices=list(LINK_TYPES))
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
