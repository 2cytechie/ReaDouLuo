"""构建小瑞日常原生桌面版（PyInstaller onedir，产出 小瑞日常.exe / Linux 验证产物 小瑞日常）。

用法（仓库根目录）：
  .venv\\Scripts\\python.exe packaging\\build_desktop.py
  python packaging/build_desktop.py --check-only        # 仅离线校验打包配置，不实际构建
  python packaging/build_desktop.py --distpath dist --workpath build

Windows 输出：dist\\小瑞日常\\小瑞日常.exe（windowed，无命令行窗口）
Linux 输出：  dist/小瑞日常/小瑞日常（仅用于验证 spec/收集配置；正式 exe 需 Windows 构建）
"""
from __future__ import annotations

import argparse
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_desktop_build import verify_dist, verify_packaging  # noqa: E402


def _pip_install(args, label):
    print(f"[build] 安装缺失依赖：{label} ...")
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check"] + list(args)
    p = subprocess.run(cmd)
    return p.returncode == 0


def _ensure_deps(skip_install=False):
    errs = []
    if importlib.util.find_spec("PyInstaller") is None:
        if skip_install or not _pip_install(["pyinstaller>=6"], "PyInstaller"):
            errs.append("缺少 PyInstaller，请执行：python -m pip install pyinstaller>=6")
    try:
        has_webview = importlib.util.find_spec("webview") is not None
    except Exception:
        has_webview = False
    if not has_webview:
        if skip_install or not _pip_install(
                ["pywebview==6.2", "pythonnet==3.0.5", "clr_loader==0.2.10"],
                "pywebview（6.2 已知稳定组合）"):
            errs.append("缺少 pywebview，请执行：python -m pip install -r requirements.txt")
    return errs


def build(root=None, distpath=None, workpath=None, check_only=False, skip_install=False, clean=True):
    root = Path(root) if root else ROOT
    pkg = verify_packaging(root)
    print("[build] 打包配置离线校验：", "OK" if pkg["ok"] else "FAIL")
    for d in pkg["details"]:
        print("  " + d)
    for e in pkg["errors"]:
        print("  FAIL " + e)
    if not pkg["ok"] or check_only:
        return 0 if pkg["ok"] else 1
    derrs = _ensure_deps(skip_install=skip_install)
    if derrs:
        for e in derrs:
            print("[build] 错误：" + e)
        return 1
    spec = root / "packaging" / "XiaoRuiRoutine.spec"
    if not spec.is_file():
        print(f"[build] 错误：spec 不存在 {spec}")
        return 1
    dist = Path(distpath).resolve() if distpath else (root / "dist")
    work = Path(workpath).resolve() if workpath else (root / "build")
    out_dir = dist / "小瑞日常"
    if clean:
        if out_dir.exists():
            shutil.rmtree(out_dir, ignore_errors=True)
        if work.exists():
            shutil.rmtree(work, ignore_errors=True)
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
           "--distpath", str(dist), "--workpath", str(work), str(spec)]
    print("[build] 执行:", " ".join(cmd))
    p = subprocess.run(cmd, cwd=str(root))
    if p.returncode != 0:
        print(f"[build] PyInstaller 失败（退出码 {p.returncode}）")
        return p.returncode
    res = verify_dist(out_dir)
    for i in res["info"]:
        print("  INFO " + i)
    for e in res["errors"]:
        print("  FAIL " + e)
    print("[build] 产物目录:", out_dir)
    print("[build] 结果:", "BUILD_DESKTOP_OK" if res["ok"] else "BUILD_DESKTOP_VERIFY_FAIL")
    return 0 if res["ok"] else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="构建小瑞日常原生桌面版（PyInstaller onedir）")
    ap.add_argument("--check-only", action="store_true", help="只做离线配置校验，不运行 PyInstaller")
    ap.add_argument("--skip-install", action="store_true", help="不自动 pip 安装缺失依赖")
    ap.add_argument("--no-clean", action="store_true", help="不清理旧构建目录")
    ap.add_argument("--distpath", default="", help="输出目录（默认 仓库/dist）")
    ap.add_argument("--workpath", default="", help="临时构建目录（默认 仓库/build）")
    a = ap.parse_args(argv)
    return build(distpath=a.distpath or None, workpath=a.workpath or None,
                 check_only=a.check_only, skip_install=a.skip_install, clean=not a.no_clean)


if __name__ == "__main__":
    sys.exit(main())
