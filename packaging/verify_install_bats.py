#!/usr/bin/env python3
"""Linux 侧 Windows 批处理安装链路静态/桩分支验证。

说明：Linux 无 cmd.exe/wine，无法实机执行 .bat；本脚本验证：
1) 编码：UTF-8 无 BOM + CRLF；2) 标签/跳转结构；3) 关键命令/顺序/参数/中文提示；
4) 用桩环境模拟三种路径（有 Python / 无 Python 但有 winget / 无 Python 且 winget 不可用→官网下载安装）；
5) 镜像回退顺序、Chromium 国内镜像/官方源/系统 Chrome 回退、诊断/绿色版脚本结构。
Windows 实机行为仍需在 Windows 上验证。
"""
from __future__ import annotations
import argparse, json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BATS = {
    "install.bat": ROOT / "install.bat",
    "诊断.bat": ROOT / "诊断.bat",
    "packaging/绿色启动.bat": ROOT / "packaging" / "绿色启动.bat",
    "packaging/build_green_portable.bat": ROOT / "packaging" / "build_green_portable.bat",
    "启动控制台.bat": ROOT / "启动控制台.bat",
    "run.bat": ROOT / "run.bat",
}


def check_encoding(path: Path):
    raw = path.read_bytes()
    errs = []
    if raw.startswith(b"\xef\xbb\xbf"):
        errs.append("contains UTF-8 BOM")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        return None, [f"not valid UTF-8: {e}"]
    if "\r\n" not in text:
        errs.append("not CRLF")
    # 不允许裸 LF
    if re.search(r"(?<!\r)\n", text):
        errs.append("has bare LF")
    return text, errs


def check_structure(name: str, text: str):
    errs = []
    lines = text.splitlines()
    labels = set()
    for ln in lines:
        m = re.match(r"^\s*:([A-Za-z0-9_\u4e00-\u9fff]+)\s*$", ln)
        if m:
            labels.add(m.group(1).lower())
    for i, ln in enumerate(lines, 1):
        if re.match(r"^\s*rem\b", ln, re.I):
            continue
        for m in re.finditer(r"\b(?:goto|call)\s+:([A-Za-z0-9_\u4e00-\u9fff]+)", ln, re.I):
            tgt = m.group(1).lower()
            if tgt == "eof":
                continue
            if tgt not in labels:
                errs.append(f"line {i}: undefined label :{m.group(1)}")
    # 引号成对（非 rem/echo 文本粗略检查）
    for i, ln in enumerate(lines, 1):
        if ln.count('"') % 2 != 0 and not ln.strip().startswith("echo"):
            errs.append(f"line {i}: odd quote count")
    return errs


def idx(text, s):
    p = text.find(s)
    return p if p >= 0 else 10**9


def label_pos(text, name):
    p = text.find("\n:" + name)
    return p if p >= 0 else 10**9


def verify_install(text):
    errs = []
    req = [
        ("py -3 候选", "try_py_cmd \"py -3\""),
        ("python 候选", "try_py_cmd \"python\""),
        ("py 启动器候选", "try_py_cmd \"py\""),
        ("版本判断 >=3.10", "sys.version_info >= (3,10)"),
        ("winget 检查", "where winget"),
        ("winget 静默安装 3.12", "winget install -e --id Python.Python.3.12 --silent"),
        ("官网安装包 URL", "https://www.python.org/ftp/python/"),
        ("amd64 安装包", "python-%PY_VER%-amd64.exe"),
        ("临时目录", "%TEMP%\\ReaDouLuo_py_install"),
        ("静默安装参数", "/quiet InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_test=0"),
        ("刷新 PATH", "refresh_path"),
        ("清华镜像", "https://pypi.tuna.tsinghua.edu.cn/simple"),
        ("阿里云镜像", "https://mirrors.aliyun.com/pypi/simple/"),
        ("官方源回退", "pip install --timeout 60 --retries 2"),
        ("Playwright 国内镜像", "PLAYWRIGHT_DOWNLOAD_HOST"),
        ("npmmirror 镜像地址", "https://npmmirror.com/mirrors/playwright"),
        ("系统 Chrome 检测", "Google\\Chrome\\Application\\chrome.exe"),
        ("日志 install.log", "install.log"),
        ("失败 pause", "pause"),
        ("诊断提示", "诊断.bat"),
        ("中文步骤提示", "[步骤 1/6]"),
    ]
    for label, s in req:
        if s not in text:
            errs.append(f"缺少 {label}: {s}")
    # 候选顺序 py -3 → python → py
    p1, p2, p3 = idx(text, 'try_py_cmd "py -3"'), idx(text, 'try_py_cmd "python"'), idx(text, 'try_py_cmd "py"')
    if not (p1 < p2 < p3):
        errs.append("Python 候选检测顺序不是 py -3 → python → py")
    # winget 分支顺序：where winget → winget install → download_python
    pw, pwi, pd = idx(text, "where winget"), idx(text, "winget install -e --id Python.Python.3.12"), label_pos(text, "download_python")
    if not (pw < pwi < pd):
        errs.append("winget 分支顺序异常")
    # pip 镜像回退顺序
    t1 = idx(text, "PIP_MIRROR_1") if False else idx(text, 'pip install -i "%PIP_MIRROR_1%"')
    t2 = idx(text, 'pip install -i "%PIP_MIRROR_2%"')
    t3 = idx(text, "pip install --timeout 60 --retries 2 %PIP_ARGS%")
    if not (t1 < t2 < t3):
        errs.append("pip 镜像回退顺序不是 清华→阿里云→官方")
    # playwright 回退顺序
    a = idx(text, 'PLAYWRIGHT_DOWNLOAD_HOST=%PLAYWRIGHT_MIRROR%')
    b = idx(text, 'set "PLAYWRIGHT_DOWNLOAD_HOST="')
    c = idx(text, ":check_chrome")
    if not (a < b < c):
        errs.append("Chromium 国内镜像→官方→系统 Chrome 回退顺序异常")
    return errs


def simulate_paths(text):
    """桩分支模拟：根据 stub 环境判断安装路径，并核对 bat 是否具备该路径所需分支。"""
    scenarios = []
    # 场景 1：有 Python（py -3 可用）
    scenarios.append({
        "scenario": "with_python", "stub": {"py": True, "py_version": "3.12.10", "python": True, "winget": False},
        "expected": "detect_python: 使用 py -3，不进入自动安装",
        "ok": text.find('try_py_cmd "py -3"') < label_pos(text, "auto_install_python") and "call :detect_python" in text,
    })
    # 场景 2：无 Python，winget 可用且成功
    _a0, _d0 = label_pos(text, "auto_install_python"), label_pos(text, "download_python")
    winget_block = text[_a0:_d0]
    scenarios.append({
        "scenario": "no_python_with_winget", "stub": {"py": False, "python": False, "winget": True, "winget_success": True},
        "expected": "auto_install_python: winget 安装 Python 3.12 → refresh_path → detect_python",
        "ok": ("where winget" in winget_block and "winget install -e --id Python.Python.3.12" in winget_block
               and "call :refresh_path" in winget_block and "call :detect_python" in winget_block),
    })
    # 场景 3：无 Python，winget 不可用/失败 → 下载 python.org 3.12 安装包
    _dl0, _df0 = label_pos(text, "download_python"), label_pos(text, "download_fail")
    dl_block = text[_dl0:_df0]
    scenarios.append({
        "scenario": "no_python_no_winget_download", "stub": {"py": False, "python": False, "winget": False},
        "expected": "download_python: 下载 python.org 3.12 amd64 → 静默参数安装 → refresh_path → 定位 Python",
        "ok": ("PY_URL" in text and "python-%PY_VER%-amd64.exe" in text
               and "/quiet InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_test=0" in dl_block
               and "call :refresh_path" in dl_block and "call :detect_python" in dl_block
               and "Python312*" in dl_block),
    })
    return scenarios


def verify_diag(text):
    errs = []
    for label, s in [
        ("系统版本 ver", "ver >>"), ("系统版本 PowerShell", "OSVersion.VersionString"),
        ("Python 启动器", "where py"), ("python 命令", "where python"), ("venv 状态", "%VENV_PY%"),
        ("依赖版本", "for m in ('pip','playwright','cv2','numpy')"),
        ("Playwright 缓存", "%LOCALAPPDATA%\\ms-playwright"),
        ("Chrome 路径", "Google\\Chrome\\Application\\chrome.exe"),
        ("端口 8760 netstat", 'netstat -ano | findstr ":8760 "'),
        ("端口 8760 PowerShell", "Get-NetTCPConnection -LocalPort 8760"),
        ("输出 诊断.txt", "诊断.txt"), ("pause", "pause"),
    ]:
        if s not in text:
            errs.append(f"诊断.bat 缺少 {label}: {s}")
    return errs


def verify_green(text, builder_text):
    errs = []
    for label, s in [
        ("嵌入式 Python", "python\\python.exe"), ("get-pip.py", "get-pip.py"),
        ("启用 site", "import site"), ("镜像", "PIP_MIRROR_1"),
        ("Chromium 镜像", "PLAYWRIGHT_DOWNLOAD_HOST"), ("系统 Chrome 回退", "Google\\Chrome\\Application\\chrome.exe"),
        ("GUI 启动", "-m replica.gui"), ("首次联网说明", "首次"),
    ]:
        if s not in text:
            errs.append(f"绿色启动.bat 缺少 {label}: {s}")
    for label, s in [("embeddable URL", "embed-amd64.zip"), ("get-pip URL", "get-pip.py"), ("压缩输出", "Compress-Archive")]:
        if s not in builder_text:
            errs.append(f"build_green_portable.bat 缺少 {label}: {s}")
    return errs


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    report = {"files": {}, "simulations": [], "ok": True}
    texts = {}
    for name, p in BATS.items():
        if not p.is_file():
            report["files"][name] = {"exists": False, "errors": ["文件不存在"]}
            report["ok"] = False
            continue
        text, enc_errs = check_encoding(p)
        errs = list(enc_errs)
        if text is None:
            text = ""
        struct_errs = check_structure(name, text)
        errs += struct_errs
        if name == "install.bat":
            errs += verify_install(text)
        elif name == "诊断.bat":
            errs += verify_diag(text)
        elif name.startswith("packaging/绿色启动"):
            texts["green"] = text
        if name.startswith("packaging/build_green"):
            texts["green_builder"] = text
        texts[name] = text
        report["files"][name] = {"exists": True, "bytes": p.stat().st_size, "errors": errs}
        if errs:
            report["ok"] = False
    if "green" in texts and "green_builder" in texts:
        gerrs = verify_green(texts["green"], texts["green_builder"])
        report["files"]["packaging/绿色启动.bat"]["errors"] += gerrs
        if gerrs:
            report["ok"] = False
    if "install.bat" in texts:
        sims = simulate_paths(texts["install.bat"])
        report["simulations"] = sims
        if not all(s["ok"] for s in sims):
            report["ok"] = False
    report["note"] = "Linux 侧静态/桩分支模拟，不执行 cmd.exe；Windows 实机（含安装器静默参数/winget/镜像下载）未验证"
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        for name, info in report["files"].items():
            print(f"[{'OK' if info.get('errors')==[] else 'FAIL'}] {name} ({info.get('bytes',0)} bytes)")
            for e in info.get("errors", []):
                print("   -", e)
        for s in report["simulations"]:
            print(f"[{'OK' if s['ok'] else 'FAIL'}] 桩模拟 {s['scenario']}: {s['expected']}")
        print("说明:", report["note"])
        print("VERIFY_INSTALL_BATS_OK" if report["ok"] else "VERIFY_INSTALL_BATS_FAILED")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
