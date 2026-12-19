"""校验原生桌面版打包配置与产物（纯标准库；Linux 可用于离线校验）。

用法：
  python packaging/verify_desktop_build.py [--dist dist/小瑞日常] [--json]

检查：
  1. spec / desktop_entry.py / build_desktop.py / requirements(pywebview) / 启动脚本优先级；
  2. spec 与入口/构建脚本可被 Python 解析（ast.parse）；
  3. 若提供 --dist：检查 小瑞日常.exe（Windows）或 小瑞日常（Linux 验证构建）、_internal 静态页、
     _internal/客户端/config.json、pywebview/webview 包及禁止携带的凭据文件。
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def verify_packaging(root=None):
    root = Path(root) if root else ROOT
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    details, errors = [], []
    try:
        from replica.gui import desktop
        ok, d = desktop.verify_packaging_files(root)
        details += d
        if not ok:
            errors += [x for x in d if x.startswith("FAIL")]
    except Exception as e:
        errors.append(f"desktop.verify_packaging_files 异常: {type(e).__name__}: {e}")
    for rel in ("packaging/desktop_entry.py", "packaging/build_desktop.py"):
        p = root / rel
        try:
            ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            details.append(f"PASS 语法可解析: {rel}")
        except Exception as e:
            errors.append(f"{rel} 语法错误: {e}")
    for spec_rel, require_license in (("packaging/XiaoRuiRoutine.spec", True),
                                      ("packaging/ReaDouLuoGUI.spec", True)):
        spec = root / spec_rel
        try:
            stext = spec.read_text(encoding="utf-8")
            ast.parse(stext, filename=str(spec))
            details.append(f"PASS 语法可解析: {spec_rel}")
            if require_license:
                ok_lic = ('"cryptography"' in stext and 'root / "replica" / "data"' in stext
                          and '"tools"' in stext and ".pem" in stext)
                details.append(("PASS " if ok_lic else "FAIL ") + f"{spec_rel} 收集 cryptography/吊销列表并排除签发端")
                if not ok_lic:
                    errors.append(f"{spec_rel} 未正确收集 cryptography/吊销列表或未排除 tools/私钥/台账")
        except Exception as e:
            errors.append(f"spec 语法错误 {spec_rel}: {e}")
    return {"ok": not errors, "errors": errors, "details": details}


def verify_dist(dist_dir, exe_name=None):
    dist = Path(dist_dir)
    internal = dist / "_internal"
    errors, info = [], []
    if sys.platform.startswith("win"):
        exe = dist / (exe_name or "小瑞日常.exe")
    else:
        exe = dist / (exe_name or "小瑞日常")
    if not exe.is_file():
        errors.append(f"缺少可执行文件: {exe}")
    else:
        info.append(f"可执行文件: {exe}（{exe.stat().st_size} 字节）")
    for rel in ("replica/gui/static/index.html", "replica/gui/static/app.js", "replica/gui/static/style.css"):
        if not (internal / rel).is_file():
            errors.append(f"缺少内置前端文件: _internal/{rel}")
    cfg = internal / "客户端" / "config.json"
    pic = internal / "客户端" / "pic"
    if not cfg.is_file():
        errors.append("缺少内置 客户端/config.json（_internal/客户端/config.json）")
    else:
        info.append(f"内置 config: _internal/客户端/config.json")
    if not pic.is_dir() or not any(pic.glob("*.bmp")):
        errors.append("缺少内置客户端模板: _internal/客户端/pic/*.bmp")
    else:
        info.append(f"内置模板: {len(list(pic.glob('*.bmp')))} 个 bmp")
    has_webview = (internal / "webview").is_dir() or any(internal.glob("webview*")) or any(internal.rglob("webview/__init__.py"))
    if not has_webview:
        errors.append("未发现内置 pywebview 包（_internal/webview）")
    else:
        info.append("内置 pywebview 包: OK")
    has_webview2_hint = any(internal.rglob("*WebView2*")) or any(internal.rglob("*webview2*"))
    info.append("WebView2 绑定/loader: " + ("已收集" if has_webview2_hint else "未收集（运行时依赖系统 WebView2 Runtime，可接受）"))
    has_crypto = (internal / "cryptography").is_dir() or any(fp.is_dir() for fp in internal.rglob("cryptography"))
    if not has_crypto:
        errors.append("未发现内置 cryptography 包（_internal/cryptography，授权验签必需）")
    else:
        info.append("内置 cryptography（授权验签）: OK")
    if not (internal / "replica" / "data" / "revocation.bin").is_file():
        errors.append("缺少内置吊销列表: _internal/replica/data/revocation.bin")
    else:
        info.append("内置吊销列表: _internal/replica/data/revocation.bin")
    if not (internal / "replica" / "licensing" / "verify.py").is_file():
        errors.append("缺少授权验证端: _internal/replica/licensing/verify.py")
    if not (internal / "playwright" / "driver").is_dir():
        errors.append("缺少 Playwright driver: _internal/playwright/driver")
    for bad in ("链接.txt", "accounts.json", "accounts.key"):
        if (dist / bad).exists() or (internal / bad).exists():
            errors.append(f"禁止携带凭据文件: {bad}")
    for bad_dir in ("open_verify", "tools", "tests"):
        if (dist / bad_dir).exists() or (internal / bad_dir).exists():
            errors.append(f"禁止携带目录: {bad_dir}")
    for pat in ("*.pem", "*.pem.enc", "license_ledger*.json", "licensegen*.py"):
        for fp in dist.rglob(pat):
            rel = str(fp.relative_to(dist)).replace("\\", "/")
            if rel.endswith("pip/_vendor/certifi/cacert.pem"):
                continue
            errors.append(f"禁止携带签发端/私钥/台账文件: {fp.relative_to(dist)}")
    return {"ok": not errors, "errors": errors, "info": info}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", default="", help="校验 PyInstaller 产物目录（如 dist/小瑞日常）")
    ap.add_argument("--exe-name", default="")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    report = {"packaging": verify_packaging(ROOT)}
    report["ok"] = report["packaging"]["ok"]
    if a.dist:
        report["dist"] = verify_dist(a.dist, exe_name=a.exe_name or None)
        report["ok"] = report["ok"] and report["dist"]["ok"]
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        for d in report["packaging"]["details"]:
            print(d)
        for e in report["packaging"]["errors"]:
            print("FAIL", e)
        if "dist" in report:
            for i in report["dist"]["info"]:
                print("INFO", i)
            for e in report["dist"]["errors"]:
                print("FAIL", e)
        print("VERIFY_DESKTOP_BUILD_OK" if report["ok"] else "VERIFY_DESKTOP_BUILD_FAIL")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
