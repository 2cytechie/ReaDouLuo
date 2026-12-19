"""校验 PyInstaller onedir 分发目录 / 离线 zip 结构与路径（纯标准库）。

用法（仓库根目录）：
  python packaging/verify_dist.py dist/ReaDouLuo
  python packaging/verify_dist.py dist/ReaDouLuo --manifest      # 生成 SHA256SUMS.txt
  python packaging/verify_dist.py dist/ReaDouLuo --check-manifest
  python packaging/verify_dist.py --self-test                    # 用临时骨架离线校验本脚本逻辑

检查项：
  1. ReaDouLuo.exe、_internal/replica/gui/static/{index.html,app.js,style.css}；
  2. Playwright driver（_internal/playwright/driver）；
  3. 模板/配置解析顺序：exe 同级 客户端/ 优先，其次 _internal/客户端/（与 config.candidate_roots /
     matcher._default_pic_dir 一致），并检查关键模板 活动福利/每日必做/签到 与 config.json；
  4. links.example.txt / 离线使用说明.txt；禁止携带 链接.txt、*token*.txt、open_verify、.venv、*.log 等凭据/产物；
  5. 带浏览器便携版：dist/ms-playwright + 启动控制台.bat（必须含 PLAYWRIGHT_BROWSERS_PATH 与 ms-playwright）；
  6. 可选 SHA256SUMS.txt 生成/校验。

说明：Linux 环境无法执行 Windows 构建，仅能对源码/脚本与临时骨架做离线校验；真实 dist 需在 Windows 构建后运行本脚本。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

REQUIRED_STATIC = ("index.html", "app.js", "style.css")
REQUIRED_LICENSE = ("replica/licensing/verify.py", "replica/licensing/license_store.py",
                    "replica/data/revocation.bin")
REQUIRED_TEMPLATES = ("活动福利.bmp", "每日必做.bmp", "签到.bmp")
FORBIDDEN_NAMES = ("链接.txt", "accounts.json", "accounts.key")
FORBIDDEN_DIRS = ("open_verify", ".venv", "venv", "tools", "tests")
FORBIDDEN_GLOBS = ("*token*.txt", "*.log", "accounts*.json", "accounts*.key",
                   "*.pem", "*.pem.enc", "license_ledger*.json", "licensegen*.py")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_paths(dist_dir, exe_name="ReaDouLuo.exe"):
    dist = Path(dist_dir)
    internal = dist / "_internal"
    if not internal.is_dir() and (dist / "replica").is_dir():
        internal = dist
    ext_client = dist / "客户端"
    int_client = internal / "客户端"
    # 与 matcher/config 一致：exe 同级优先，其次内置
    pic_dir = ext_client / "pic" if (ext_client / "pic").is_dir() else (int_client / "pic" if (int_client / "pic").is_dir() else None)
    config = ext_client / "config.json" if (ext_client / "config.json").is_file() else (
        int_client / "config.json" if (int_client / "config.json").is_file() else None)
    return {
        "dist": dist,
        "internal": internal,
        "exe": dist / exe_name,
        "static": internal / "replica" / "gui" / "static",
        "playwright_driver": internal / "playwright" / "driver",
        "pic_dir": pic_dir,
        "pic_source": ("exe同级" if pic_dir and pic_dir.is_relative_to(ext_client) else ("_internal" if pic_dir else None)),
        "config": config,
        "config_source": ("exe同级" if config and config.is_relative_to(ext_client) else ("_internal" if config else None)),
        "launcher": dist / "启动控制台.bat",
        "browsers": dist / "ms-playwright",
        "offline_readme": dist / "离线使用说明.txt",
    }


def verify_dist(dist_dir, exe_name="ReaDouLuo.exe"):
    p = resolve_paths(dist_dir, exe_name)
    errors, warnings, info = [], [], []
    if not p["dist"].is_dir():
        errors.append(f"分发目录不存在: {p['dist']}")
        return {"ok": False, "errors": errors, "warnings": warnings, "info": info, "paths": {}}
    if not p["exe"].is_file():
        errors.append(f"缺少主程序: {p['exe'].name}")
    for f in REQUIRED_STATIC:
        if not (p["static"] / f).is_file():
            errors.append(f"缺少前端静态文件: {p['static'] / f}")
    for rel in REQUIRED_LICENSE:
        if not (p["internal"] / rel).is_file():
            errors.append(f"缺少授权验签文件: {rel}")
    has_crypto = (p["internal"] / "cryptography").is_dir() or any(
        fp.is_dir() for fp in p["internal"].rglob("cryptography"))
    if not has_crypto:
        errors.append("缺少内置 cryptography 依赖（授权 Ed25519 验签）")
    else:
        info.append("内置授权验签与 cryptography: OK")
    drv = p["playwright_driver"]
    if not drv.is_dir():
        errors.append(f"缺少 Playwright driver: {drv}")
    else:
        info.append(f"Playwright driver: {drv}")
    if p["pic_dir"]:
        info.append(f"模板目录: {p['pic_dir']}（来源: {p['pic_source']}，符合 exe 同级优先）")
        for t in REQUIRED_TEMPLATES:
            if not (p["pic_dir"] / t).is_file():
                errors.append(f"模板目录缺少关键模板: {t}（{p['pic_dir']}）")
    else:
        errors.append("未找到模板目录：需 dist/客户端/pic 或 dist/_internal/客户端/pic")
    if p["config"]:
        try:
            cfg = json.loads(p["config"].read_text(encoding="utf-8"))
            if not isinstance(cfg, dict):
                errors.append(f"config.json 不是 JSON 对象: {p['config']}")
            else:
                info.append(f"config.json: {p['config']}（来源: {p['config_source']}）")
        except Exception as e:
            errors.append(f"config.json 无法解析: {e}")
    else:
        errors.append("未找到 客户端/config.json（exe 同级或 _internal/客户端）")
    if not (p["dist"] / "links.example.txt").is_file():
        warnings.append("缺少 links.example.txt（建议随包提供示例，不含真实链接）")
    if not p["offline_readme"].is_file():
        warnings.append("缺少 离线使用说明.txt（建议随包提供首次运行说明）")
    # 凭据 / 产物扫描
    for name in FORBIDDEN_NAMES:
        if (p["dist"] / name).exists():
            errors.append(f"分发包禁止携带凭据文件: {name}（请删除后再打包）")
    for d in FORBIDDEN_DIRS:
        if (p["dist"] / d).exists() or (p["internal"] / d).exists():
            errors.append(f"分发包不应包含目录: {d}")
    for pat in FORBIDDEN_GLOBS:
        for fp in p["dist"].rglob(pat):
            rel = str(fp.relative_to(p["dist"])).replace("\\", "/")
            if fp.name == "links.example.txt":
                continue
            # 保留 pip 内置 certifi CA 证书包（绿色包自带 pip，非签发端私钥）
            if rel.endswith("pip/_vendor/certifi/cacert.pem"):
                continue
            errors.append(f"分发包禁止包含文件: {fp.relative_to(p['dist'])}")
    # 浏览器分发模式
    has_browsers = p["browsers"].is_dir()
    has_launcher = p["launcher"].is_file()
    if has_browsers:
        chromium = list(p["browsers"].glob("chromium-*"))
        if not chromium:
            errors.append(f"{p['browsers']} 存在但未找到 chromium-* 目录（请执行 playwright install chromium）")
        if not has_launcher:
            errors.append("检测到 ms-playwright 但缺少 启动控制台.bat（便携版必须通过它设置 PLAYWRIGHT_BROWSERS_PATH）")
        else:
            bat = p["launcher"].read_text(encoding="utf-8", errors="ignore")
            if "PLAYWRIGHT_BROWSERS_PATH" not in bat or "ms-playwright" not in bat:
                errors.append("启动控制台.bat 未设置 PLAYWRIGHT_BROWSERS_PATH=%~dp0ms-playwright")
            if "ReaDouLuo.exe" not in bat:
                errors.append("启动控制台.bat 未启动 ReaDouLuo.exe")
        info.append("分发模式：带浏览器便携版（ms-playwright + 启动控制台.bat）")
    elif has_launcher:
        errors.append("存在 启动控制台.bat 但缺少 ms-playwright/（请重新 build.bat bundle）")
    else:
        info.append("分发模式：免安装 zip（无内置 Chromium；需系统 Chrome 或 Playwright 浏览器缓存）")
    manifest = p["dist"] / "SHA256SUMS.txt"
    if manifest.is_file():
        info.append("检测到 SHA256SUMS.txt（可用 --check-manifest 校验）")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "info": info,
            "paths": {k: (str(v) if isinstance(v, Path) else v) for k, v in p.items()}}


def write_manifest(dist_dir):
    dist = Path(dist_dir)
    lines = []
    for fp in sorted(x for x in dist.rglob("*") if x.is_file()):
        rel = fp.relative_to(dist).as_posix()
        if rel == "SHA256SUMS.txt":
            continue
        lines.append(f"{_sha256(fp)}  {rel}")
    out = dist / "SHA256SUMS.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out, len(lines)


def check_manifest(dist_dir):
    dist = Path(dist_dir)
    mf = dist / "SHA256SUMS.txt"
    if not mf.is_file():
        return {"ok": False, "errors": ["缺少 SHA256SUMS.txt"], "checked": 0}
    errors, checked = [], 0
    listed = {}
    for ln in mf.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", ln)
        if not m:
            errors.append(f"清单行格式错误: {ln[:60]}")
            continue
        digest, rel = m.group(1).lower(), m.group(2).strip()
        listed[rel] = digest
        fp = dist / rel
        if not fp.is_file():
            errors.append(f"清单文件缺失: {rel}")
            continue
        checked += 1
        if _sha256(fp) != digest:
            errors.append(f"哈希不匹配: {rel}")
    for fp in sorted(x for x in dist.rglob("*") if x.is_file()):
        rel = fp.relative_to(dist).as_posix()
        if rel == "SHA256SUMS.txt":
            continue
        if rel not in listed:
            errors.append(f"清单外新增文件: {rel}")
    return {"ok": not errors, "errors": errors, "checked": checked}


def self_test():
    """用临时骨架验证校验逻辑（不依赖 Windows 构建）。"""
    results = []
    ok = True

    def check(cond, msg):
        nonlocal ok
        results.append(("PASS " if cond else "FAIL ") + msg)
        if not cond:
            ok = False

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        dist = root / "ReaDouLuo"
        (dist / "_internal" / "replica" / "gui" / "static").mkdir(parents=True)
        (dist / "_internal" / "replica" / "licensing").mkdir(parents=True)
        (dist / "_internal" / "replica" / "data").mkdir(parents=True)
        (dist / "_internal" / "cryptography").mkdir(parents=True)
        for rel in REQUIRED_LICENSE:
            (dist / "_internal" / rel).write_bytes(b"x")
        (dist / "_internal" / "playwright" / "driver").mkdir(parents=True)
        int_pic = dist / "_internal" / "客户端" / "pic"
        int_pic.mkdir(parents=True)
        (dist / "_internal" / "客户端" / "config.json").write_text('{"sim": 0.85}', encoding="utf-8")
        (dist / "ReaDouLuo.exe").write_bytes(b"MZ")
        for f in REQUIRED_STATIC:
            (dist / "_internal" / "replica" / "gui" / "static" / f).write_text("x", encoding="utf-8")
        for t in REQUIRED_TEMPLATES:
            (int_pic / t).write_bytes(b"bmp")
        (dist / "links.example.txt").write_text("https://example.invalid/\n", encoding="utf-8")
        (dist / "离线使用说明.txt").write_text("说明", encoding="utf-8")
        r = verify_dist(dist)
        check(r["ok"] and r["paths"]["pic_source"] == "_internal", "方式A内置模板骨架校验通过")
        # 外置客户端优先
        ext_pic = dist / "客户端" / "pic"
        ext_pic.mkdir(parents=True)
        for t in REQUIRED_TEMPLATES:
            (ext_pic / t).write_bytes(b"bmp-ext")
        (dist / "客户端" / "config.json").write_text('{"sim": 0.9}', encoding="utf-8")
        r2 = verify_dist(dist)
        check(r2["ok"] and r2["paths"]["pic_source"] == "exe同级" and r2["paths"]["config_source"] == "exe同级",
              "外置 客户端/pic 与 config.json 优先于 _internal（exe 同级覆盖）")
        # 禁止凭据
        (dist / "链接.txt").write_text("https://x/?token=abc\n", encoding="utf-8")
        r3 = verify_dist(dist)
        check((not r3["ok"]) and any("链接.txt" in e for e in r3["errors"]), "检出分发包携带 链接.txt 并拒绝")
        (dist / "链接.txt").unlink()
        # 发行包排除签发端（tools/、私钥、台账），否则拒绝
        (dist / "tools").mkdir()
        (dist / "tools" / "licensegen.py").write_text("# dev tool", encoding="utf-8")
        r_tools = verify_dist(dist)
        check((not r_tools["ok"]) and any("tools" in e for e in r_tools["errors"]),
              "检出分发包携带 tools/ 签发端并拒绝")
        shutil.rmtree(dist / "tools")
        (dist / "_internal" / "licensegen_priv.pem").write_text("PRIVATE KEY", encoding="utf-8")
        r_pem = verify_dist(dist)
        check((not r_pem["ok"]) and any("licensegen_priv.pem" in e for e in r_pem["errors"]),
              "检出分发包携带私钥 .pem 并拒绝")
        (dist / "_internal" / "licensegen_priv.pem").unlink()
        (dist / "_internal" / "license_ledger.json").write_text("{}", encoding="utf-8")
        r_ledger = verify_dist(dist)
        check((not r_ledger["ok"]) and any("license_ledger.json" in e for e in r_ledger["errors"]),
              "检出分发包携带领用台账并拒绝")
        (dist / "_internal" / "license_ledger.json").unlink()
        # 清单生成与校验
        mf, n = write_manifest(dist)
        cm = check_manifest(dist)
        check(mf.is_file() and n > 0 and cm["ok"] and cm["checked"] == n, "SHA256SUMS.txt 生成与校验通过")
        (dist / "ReaDouLuo.exe").write_bytes(b"MZ-modified")
        bad = check_manifest(dist)
        check((not bad["ok"]) and any("哈希不匹配" in e for e in bad["errors"]), "篡改文件后清单校验失败")
        # 便携版：缺启动脚本/缺 chromium 均应报错
        (dist / "ms-playwright").mkdir()
        r4 = verify_dist(dist)
        check((not r4["ok"]) and any("启动控制台.bat" in e for e in r4["errors"])
              and any("chromium-*" in e for e in r4["errors"]), "便携版缺启动脚本/chromium 会报错")
        (dist / "ms-playwright" / "chromium-1228").mkdir()
        bat = "@echo off\r\nset \"PLAYWRIGHT_BROWSERS_PATH=%~dp0ms-playwright\"\r\nstart \"\" \"%~dp0ReaDouLuo.exe\" %*\r\n"
        (dist / "启动控制台.bat").write_text(bat, encoding="utf-8")
        r5 = verify_dist(dist)
        check(r5["ok"], "便携版（ms-playwright + 启动控制台.bat）校验通过")
        # 启动脚本缺环境变量应报错
        (dist / "启动控制台.bat").write_text("@echo off\r\nstart \"\" ReaDouLuo.exe\r\n", encoding="utf-8")
        r6 = verify_dist(dist)
        check((not r6["ok"]) and any("PLAYWRIGHT_BROWSERS_PATH" in e for e in r6["errors"]),
              "启动控制台.bat 缺 PLAYWRIGHT_BROWSERS_PATH 被拒绝")
    return ok, results


def main(argv=None):
    ap = argparse.ArgumentParser(description="校验 ReaDouLuo PyInstaller onedir 分发目录与离线 zip 结构")
    ap.add_argument("dist_dir", nargs="?", default="dist/ReaDouLuo", help="分发目录（默认 dist/ReaDouLuo）")
    ap.add_argument("--exe-name", default="ReaDouLuo.exe")
    ap.add_argument("--manifest", action="store_true", help="生成 SHA256SUMS.txt")
    ap.add_argument("--check-manifest", action="store_true", help="校验 SHA256SUMS.txt")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--self-test", action="store_true", help="用临时骨架自检本脚本")
    a = ap.parse_args(argv)
    if a.self_test:
        ok, results = self_test()
        for line in results:
            print(line)
        print("SELFTEST_OK" if ok else "SELFTEST_FAILED")
        return 0 if ok else 1
    r = verify_dist(a.dist_dir, a.exe_name)
    if a.manifest and Path(a.dist_dir).is_dir():
        mf, n = write_manifest(a.dist_dir)
        r["manifest"] = {"path": str(mf), "files": n}
    if a.check_manifest:
        r["manifest_check"] = check_manifest(a.dist_dir)
        if not r["manifest_check"]["ok"]:
            r["ok"] = False
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        print(f"== verify_dist: {a.dist_dir} ==")
        for x in r["info"]:
            print("  [INFO] " + x)
        for x in r["warnings"]:
            print("  [WARN] " + x)
        for x in r["errors"]:
            print("  [FAIL] " + x)
        if "manifest" in r:
            print(f"  [OK] SHA256SUMS.txt 已写入（{r['manifest']['files']} 个文件）")
        if "manifest_check" in r:
            mc = r["manifest_check"]
            print(f"  [{'OK' if mc['ok'] else 'FAIL'}] SHA256SUMS 校验（{mc['checked']} 项）")
            for e in mc["errors"]:
                print("    - " + e)
        print("  [OK] 校验通过" if r["ok"] else "  [FAIL] 校验未通过")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
