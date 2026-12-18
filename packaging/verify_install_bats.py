#!/usr/bin/env python3
"""Linux 侧 Windows 批处理安装链路静态/桩分支验证。

说明：Linux 无 cmd.exe/wine，无法实机执行 .bat；本脚本验证：
1) 编码：UTF-8 无 BOM + CRLF；2) 标签/跳转结构；3) 关键命令/顺序/参数/中文提示；
4) 用桩环境模拟三种路径（有 Python / 无 Python 但有 winget / 无 Python 且 winget 不可用→官网下载安装）；
5) 镜像回退顺序、Chromium 国内镜像/官方源/系统 Chrome 回退、诊断/绿色版脚本结构；
6) v1.5 绿色便携版故障复现与修复验证：
   - 复现旧 get-pip.py（pip 20.3.4）在无 distutils（Python 3.12+）环境下的导入失败；
   - 校验绿色 zip 内嵌文件（预装现代 pip、_pth、bootstrap_pip.py、pip wheel、无旧 get-pip）；
   - 在临时目录用系统 Python 实际执行 bootstrap_pip.py 解压 pip wheel 并运行 `python -m pip --version`。
Windows 实机行为仍需在 Windows 上验证。
"""
from __future__ import annotations
import argparse, base64, json, os, re, shutil, subprocess, sys, tempfile, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BATS = {
    "install.bat": ROOT / "install.bat",
    "诊断.bat": ROOT / "诊断.bat",
    "packaging/绿色启动.bat": ROOT / "packaging" / "绿色启动.bat",
    "packaging/绿色启动_精简版.bat": ROOT / "packaging" / "绿色启动_精简版.bat",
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
    t1 = idx(text, 'pip install -i "%PIP_MIRROR_1%"')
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
        ("处理器架构", "PROCESSOR_ARCHITECTURE"),
        ("Python 启动器", "where py"), ("py -3 版本", "py -3 --version"), ("py -0p 列表", "py -0p"),
        ("python 命令", "where python"), ("python 版本", "python --version"),
        ("venv 状态", "%VENV_PY%"), ("绿色 Python 状态", "%GREEN_PY%"),
        ("_pth 内容检查", "python\\python312._pth"), ("内置 pip 检查", "python\\Lib\\site-packages\\pip\\__init__.py"),
        ("依赖版本", "for m in ('pip', 'playwright', 'cv2', 'numpy')"),
        ("Playwright 缓存", "%LOCALAPPDATA%\\ms-playwright"),
        ("Chrome 路径", "Google\\Chrome\\Application\\chrome.exe"),
        ("端口 8760 netstat", 'netstat -ano | findstr ":8760 "'),
        ("端口 8760 PowerShell", "Get-NetTCPConnection -LocalPort 8760"),
        ("输出 诊断.txt", "诊断.txt"), ("pause", "pause"), ("空行 echo(", "echo("),
    ]:
        if s not in text:
            errs.append(f"诊断.bat 缺少 {label}: {s}")
    if 'call :out ""' in text:
        errs.append("诊断.bat 仍用 call :out \"\"（会输出 ECHO is off.）")
    first_exit = text.find("exit /b")
    done_pos = text.find("诊断完成")
    if first_exit < 0 or done_pos < 0 or first_exit < done_pos:
        errs.append("诊断.bat 可能在生成完整内容前提前 exit（v1.4 截断问题回归）")
    return errs


def verify_green(text, builder_text):
    errs = []
    for label, s in [
        ("嵌入式 Python", "python\\python.exe"), ("site-packages 检查", "site-packages"),
        ("启用 site", "import site"), ("_pth 修复", "python312._pth"),
        ("根目录 .. 路径", "Where-Object { $_ -eq '..' }"),
        ("pip 检查", "-m pip --version"), ("离线 pip 引导", "bootstrap_pip.py"),
        ("pip wheel 目录", "wheels\\pip-*.whl"), ("离线依赖 wheel", "wheels\\opencv_python-*.whl"),
        ("镜像1", "PIP_MIRROR_1"), ("镜像2", "PIP_MIRROR_2"),
        ("官方源回退", "pip install --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt"),
        ("Chromium 镜像", "PLAYWRIGHT_DOWNLOAD_HOST"), ("npmmirror", "https://npmmirror.com/mirrors/playwright"),
        ("Chromium 可执行校验", "p.chromium.executable_path"),
        ("系统 Chrome 回退", "Google\\Chrome\\Application\\chrome.exe"),
        ("系统 Chrome 默认通道", "REPLICA_DEFAULT_CHANNEL=chrome"),
        ("GUI 启动 runpy", "runpy.run_module('replica.gui'"),
        ("依赖 import 校验", "import cv2, numpy, playwright"), ("首次联网说明", "首次"),
        ("日志", "绿色启动.log"), ("英文路径建议", "英文"),
    ]:
        if s not in text:
            errs.append(f"绿色启动.bat 缺少 {label}: {s}")
    if "get-pip" in text.lower():
        errs.append("绿色启动.bat 仍引用旧 get-pip（v1.4 根因，改用随包 pip wheel/bootstrap_pip.py）")
    # 分支顺序：_pth/site → pip → bootstrap → 依赖安装 → Chromium → 启动
    order = [
        ("_pth", idx(text, "call :ensure_pth")),
        ("pip", idx(text, '"-m pip"') if False else idx(text, '-m pip --version')),
        ("bootstrap_pip", idx(text, "bootstrap_pip.py")),
        ("deps", idx(text, "call :pip_install_deps")),
        ("chromium", idx(text, "call :pw_install")),
        ("launch", idx(text, "runpy.run_module")),
    ]
    vals = [v for _, v in order]
    if not all(vals[i] < vals[i + 1] for i in range(len(vals) - 1)):
        errs.append("绿色启动.bat 分支顺序异常: " + str(order))
    # 绿色启动.bat 失败分支均有 pause + exit /b 1
    for lab in ("fail_nopy", "fail_py_broken", "fail_pth", "fail_pip_bootstrap", "fail_pip", "fail_deps_import", "fail_pw"):
        p0 = label_pos(text, lab)
        if p0 >= 10**8:
            errs.append(f"绿色启动.bat 缺少失败分支 :{lab}")
            continue
        blk = text[p0:p0 + 800]
        nxt = re.search(r"\n:", blk[1:])
        blk = blk[:nxt.start() + 1] if nxt else blk
        if "pause" not in blk or "exit /b 1" not in blk:
            errs.append(f"绿色启动.bat 失败分支 :{lab} 缺少 pause/exit /b 1")
    # 生成脚本
    for label, s in [
        ("embeddable URL", "embed-amd64.zip"), ("npmmirror 备用", "npmmirror.com/mirrors/python"),
        ("pip wheel 下载", "pip download"), ("wheels 目录", "wheels"), ("bootstrap_pip.py", "bootstrap_pip.py"),
        ("_pth 修正", "python312._pth"), ("根目录 .. 路径", "Where-Object { $_ -eq '..' }"),
        ("压缩输出", "Compress-Archive"),
    ]:
        if s not in builder_text:
            errs.append(f"build_green_portable.bat 缺少 {label}: {s}")
    if "get-pip.py" in builder_text.lower():
        errs.append("build_green_portable.bat 仍引用旧 get-pip.py")
    # 绿色版显式校验 pip 已预装可用：检查 pip 版本后不需要旧 get-pip
    return errs


def verify_slim(text):
    """精简绿色包启动脚本（无嵌入式 Python，首启检测/自动安装 Python 后建 .venv）。"""
    errs = []
    for label, s in [
        ("Python 检测", "call :detect_python"), ("py -3 候选", 'try_py_cmd "py -3"'),
        ("python 候选", 'try_py_cmd "python"'), ("py 候选", 'try_py_cmd "py"'),
        ("版本判断 >=3.10", "sys.version_info >= (3,10)"),
        ("winget 检查", "where winget"),
        ("winget 静默安装 3.12", "winget install -e --id Python.Python.3.12 --silent"),
        ("官网安装包 URL", "https://www.python.org/ftp/python/"),
        ("amd64 安装包", "python-%PY_VER%-amd64.exe"),
        ("静默安装参数", "/quiet InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_test=0"),
        ("刷新 PATH", "call :refresh_path"),
        ("虚拟环境", "%VENV_PY%"), ("ensurepip 兜底", "ensurepip --upgrade"),
        ("清华镜像", "https://pypi.tuna.tsinghua.edu.cn/simple"),
        ("阿里云镜像", "https://mirrors.aliyun.com/pypi/simple/"),
        ("官方源回退", "pip install --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt"),
        ("依赖 import 校验", "import cv2, numpy, playwright"),
        ("Chromium 国内镜像", "PLAYWRIGHT_DOWNLOAD_HOST=%PW_MIRROR%"),
        ("npmmirror", "https://npmmirror.com/mirrors/playwright"),
        ("Chromium 可执行校验", "p.chromium.executable_path"),
        ("系统 Chrome 回退", "Google\\Chrome\\Application\\chrome.exe"),
        ("系统 Chrome 默认通道", "REPLICA_DEFAULT_CHANNEL=chrome"),
        ("GUI 启动", "-m replica.gui"),
        ("首次联网说明", "首次"), ("日志", "绿色启动.log"), ("pause", "pause"),
    ]:
        if s not in text:
            errs.append(f"精简绿色启动.bat 缺少 {label}: {s}")
    if "get-pip" in text.lower():
        errs.append("精简绿色启动.bat 不应引用旧 get-pip")
    # 主流程顺序：检测 Python → 自动安装 → 建 venv → 装依赖 → Chromium → 启动
    order = [
        ("detect", idx(text, "call :detect_python")),
        ("auto_install", idx(text, "call :auto_install_python")),
        ("venv", idx(text, ":make_venv")),
        ("deps", idx(text, "call :pip_install_deps")),
        ("chromium", idx(text, "call :pw_install")),
        ("launch", idx(text, '"%VENV_PY%" -m replica.gui')),
    ]
    vals = [v for _, v in order]
    if not all(vals[i] < vals[i + 1] for i in range(len(vals) - 1)):
        errs.append("精简绿色启动.bat 主流程顺序异常: " + str(order))
    for lab in ("fail_python", "fail_venv", "fail_pip", "fail_import", "fail_pw"):
        p0 = label_pos(text, lab)
        if p0 >= 10**8:
            errs.append(f"精简绿色启动.bat 缺少失败分支 :{lab}")
            continue
        blk = text[p0:p0 + 700]
        nxt = re.search(r"\n:", blk[1:])
        blk = blk[:nxt.start() + 1] if nxt else blk
        if "pause" not in blk or "exit /b 1" not in blk:
            errs.append(f"精简绿色启动.bat 失败分支 :{lab} 缺少 pause/exit /b 1")
    return errs


def reproduce_old_getpip():
    """在 Linux 上复现 v1.4 失败：解码旧 get-pip.py 内嵌的 pip 20.3.4，导入 cmdoptions 触发缺 distutils。"""
    old = ROOT / "open_verify" / "green_download" / "get-pip.py"
    res = {"available": old.is_file(), "ok": False}
    if not old.is_file():
        res["note"] = "未找到旧 get-pip.py 样本（open_verify 为本地验证目录，包内不含）"
        return res
    raw = old.read_bytes()
    m = re.search(rb'DATA = b"""\n(.*?)\n"""', raw, re.S)
    if not m:
        res["note"] = "旧 get-pip.py 格式不符合预期"
        return res
    data = base64.b85decode(m.group(1).replace(b"\n", b""))
    tmp = Path(tempfile.mkdtemp(prefix="oldpip_"))
    try:
        with zipfile.ZipFile(__import__("io").BytesIO(data)) as z:
            res["embedded_pip_files"] = len(z.namelist())
            z.extractall(tmp)
            cmdoptions = z.read("pip/_internal/cli/cmdoptions.py").decode("utf-8", "replace").splitlines()
            line_no, line_txt = None, None
            for i, line in enumerate(cmdoptions, 1):
                if "distutils" in line:
                    line_no, line_txt = i, line.strip()
                    break
            res["cmdoptions_line"] = line_no
            res["cmdoptions_code"] = line_txt
        env = dict(os.environ)
        env["PYTHONPATH"] = str(tmp)
        p = subprocess.run([sys.executable, "-c", "import pip._internal.cli.cmdoptions"],
                           env=env, capture_output=True, text=True)
        res["import_rc"] = p.returncode
        err_lines = [x for x in (p.stderr or "").strip().splitlines() if x.strip()]
        res["import_error"] = err_lines[-1] if err_lines else ""
        res["ok"] = (p.returncode != 0 and "No module named 'distutils'" in res["import_error"]
                     and res.get("cmdoptions_line") == 18 and "distutils" in (line_txt or ""))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return res


def verify_green_package(zip_path: Path):
    """校验绿色便携版 zip 内容并模拟 bootstrap_pip.py（Linux 侧，不运行 Windows python.exe）。"""
    res = {"path": str(zip_path), "exists": zip_path.is_file(), "errors": [], "checks": {}}
    errs = res["errors"]
    if not zip_path.is_file():
        errs.append("绿色 zip 不存在")
        return res
    res["bytes"] = zip_path.stat().st_size
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        res["files"] = len([n for n in names if not n.endswith("/")])
        nameset = set(names)
        req = [
            "绿色启动.bat", "诊断.bat", "bootstrap_pip.py", "requirements.txt", "README.md",
            "python/python.exe", "python/python312._pth",
            "python/Lib/site-packages/pip/__init__.py",
            "python/Lib/site-packages/pip/_internal/cli/cmdoptions.py",
            "replica/gui/server.py", "客户端/config.json", "客户端/pic/签到.bmp",
        ]
        checks = res["checks"]
        checks["required_files"] = all(n in nameset for n in req)
        missing = [n for n in req if n not in nameset]
        if missing:
            errs.append("缺少关键文件: " + ", ".join(missing))
        wheels = [n for n in names if re.match(r"^wheels/pip-.*\.whl$", n)]
        checks["pip_wheel_bundled"] = bool(wheels)
        if not wheels:
            errs.append("缺少 wheels/pip-*.whl 兜底")
        pics = [n for n in names if n.startswith("客户端/pic/") and not n.endswith("/")]
        res["pic_count"] = len(pics)
        checks["pic_93"] = len(pics) >= 93
        if len(pics) < 93:
            errs.append(f"客户端/pic 模板不足：{len(pics)}")
        bad = []
        for n in names:
            low = n.lower()
            if low == "get-pip.py" or low.endswith("/get-pip.py") or low.endswith("链接.txt") or low.endswith("链接1.txt"):
                bad.append(n)
            if low.endswith(".log") or ".venv/" in low or low.startswith("open_verify/") or ".attachments/" in low or "/__pycache__/" in low:
                bad.append(n)
            if re.search(r"(^|/)[^/]*token[^/]*\.txt$", low):
                bad.append(n)
        checks["no_forbidden"] = not bad
        if bad:
            errs.append("包内出现禁止文件: " + ", ".join(bad[:10]))
        pth = z.read("python/python312._pth").decode("utf-8", "replace")
        pth_lines = [x.strip() for x in pth.splitlines()]
        res["pth"] = pth_lines
        checks["pth_site"] = ("import site" in pth_lines and "Lib\\site-packages" in pth_lines and ".." in pth_lines)
        if not checks["pth_site"]:
            errs.append("python312._pth 缺少 import site / Lib\\site-packages / ..")
        pip_init = z.read("python/Lib/site-packages/pip/__init__.py").decode("utf-8", "replace")
        m = re.search(r'__version__\s*=\s*"([0-9.]+)"', pip_init)
        res["preinstalled_pip_version"] = m.group(1) if m else ""
        checks["pip_modern"] = bool(m and int(m.group(1).split(".")[0]) >= 23)
        if not checks["pip_modern"]:
            errs.append(f"预装 pip 版本异常: {res['preinstalled_pip_version']}")
        cmd = z.read("python/Lib/site-packages/pip/_internal/cli/cmdoptions.py").decode("utf-8", "replace")
        checks["pip_no_distutils_import"] = not re.search(r"^\s*(from|import)\s+distutils", cmd, re.M)
        if not checks["pip_no_distutils_import"]:
            errs.append("预装 pip 仍 import distutils")
        # zip 内 bat 编码/结构
        for bn in ("绿色启动.bat", "诊断.bat"):
            raw = z.read(bn)
            txt = raw.decode("utf-8")
            checks[f"bat_{bn}_crlf"] = (not raw.startswith(b"\xef\xbb\xbf")) and ("\r\n" in txt) and not re.search(r"(?<!\r)\n", txt)
            if not checks[f"bat_{bn}_crlf"]:
                errs.append(f"zip 内 {bn} 编码/换行异常")
        # 实际在临时目录执行 bootstrap_pip.py（用当前系统 Python）验证兜底脚本可用
        tmp = Path(tempfile.mkdtemp(prefix="green_bootstrap_"))
        try:
            (tmp / "wheels").mkdir()
            wz = zipfile.ZipFile(zip_path)
            (tmp / "bootstrap_pip.py").write_bytes(wz.read("bootstrap_pip.py"))
            wheel_name = wheels[0]
            (tmp / "wheels" / Path(wheel_name).name).write_bytes(wz.read(wheel_name))
            wz.close()
            site = tmp / "python" / "Lib" / "site-packages"
            site.mkdir(parents=True, exist_ok=True)
            env0 = dict(os.environ)
            env0["PYTHONPATH"] = str(site)
            # 模拟 v1.4 失败分支：site-packages 为空（无 pip），用 -S 隔离系统 site-packages
            p_before = subprocess.run(
                [sys.executable, "-S", "-c", "import importlib.util as u, sys; sys.exit(0 if u.find_spec('pip') else 1)"],
                env=env0, capture_output=True, text=True)
            p = subprocess.run([sys.executable, str(tmp / "bootstrap_pip.py"), str(tmp)],
                               capture_output=True, text=True)
            env = dict(os.environ)
            env["PYTHONPATH"] = str(site)
            p2 = subprocess.run([sys.executable, "-S", "-m", "pip", "--version"], env=env, capture_output=True, text=True)
            res["bootstrap_sim"] = {
                "before_pip_missing_rc": p_before.returncode,
                "bootstrap_rc": p.returncode,
                "bootstrap_out": (p.stdout or "").strip(),
                "pip_rc": p2.returncode,
                "pip_version_out": (p2.stdout or "").strip(),
            }
            checks["bootstrap_sim_ok"] = (p_before.returncode != 0 and p.returncode == 0 and p2.returncode == 0
                                          and "pip " in (p2.stdout or ""))
            if not checks["bootstrap_sim_ok"]:
                errs.append("bootstrap_pip.py 模拟解压/运行失败: " + json.dumps(res["bootstrap_sim"], ensure_ascii=False))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    res["ok"] = not errs
    return res


def verify_slim_package(zip_path: Path):
    """校验精简绿色包（不含 python 嵌入目录与 wheels，首启自动检测/安装 Python）。"""
    res = {"path": str(zip_path), "exists": zip_path.is_file(), "errors": [], "checks": {}}
    errs = res["errors"]
    if not zip_path.is_file():
        errs.append("精简绿色 zip 不存在")
        return res
    res["bytes"] = zip_path.stat().st_size
    checks = res["checks"]
    checks["size_under_2mb"] = res["bytes"] <= 2_000_000
    if not checks["size_under_2mb"]:
        errs.append(f"体积超过 2MB：{res['bytes']}")
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        nameset = set(names)
        res["files"] = len([n for n in names if not n.endswith("/")])
        req = [
            "绿色启动.bat", "诊断.bat", "install.bat", "启动控制台.bat", "requirements.txt", "links.example.txt",
            "README.md", "replica/gui/server.py", "packaging/绿色启动_精简版.bat",
            "客户端/config.json", "客户端/pic/签到.bmp", "docs/14-最终使用文档.md",
        ]
        checks["required_files"] = all(n in nameset for n in req)
        missing = [n for n in req if n not in nameset]
        if missing:
            errs.append("缺少关键文件: " + ", ".join(missing))
        bad = []
        for n in names:
            low = n.lower()
            if low.startswith("python/") or low.startswith("wheels/"):
                bad.append(n)
            if low == "get-pip.py" or low.endswith("/get-pip.py") or low.endswith("链接.txt"):
                bad.append(n)
            if low.endswith(".log") or ".venv/" in low or low.startswith("open_verify/") or ".attachments/" in low or "/__pycache__/" in low:
                bad.append(n)
            if re.search(r"(^|/)[^/]*token[^/]*\.txt$", low):
                bad.append(n)
        checks["no_forbidden"] = not bad
        if bad:
            errs.append("包内出现禁止文件/目录: " + ", ".join(bad[:10]))
        pics = [n for n in names if n.startswith("客户端/pic/") and not n.endswith("/")]
        res["pic_count"] = len(pics)
        checks["pic_93"] = len(pics) >= 93
        if len(pics) < 93:
            errs.append(f"客户端/pic 模板不足：{len(pics)}")
        root_bat = z.read("绿色启动.bat")
        t_txt = root_bat.decode("utf-8")
        checks["root_bat_crlf"] = (not root_bat.startswith(b"\xef\xbb\xbf")) and ("\r\n" in t_txt) and not re.search(r"(?<!\r)\n", t_txt)
        if not checks["root_bat_crlf"]:
            errs.append("根目录 绿色启动.bat 编码/换行异常")
        checks["root_bat_is_slim"] = ("call :auto_install_python" in t_txt
                                       and "python\\python.exe" not in t_txt
                                       and "bootstrap_pip.py" not in t_txt)
        if not checks["root_bat_is_slim"]:
            errs.append("根目录 绿色启动.bat 不是精简版脚本（应调用 :auto_install_python，且不引用嵌入式 python/bootstrap_pip）")
        checks["root_bat_matches_template"] = (root_bat == z.read("packaging/绿色启动_精简版.bat"))
        if not checks["root_bat_matches_template"]:
            errs.append("根目录 绿色启动.bat 与 packaging/绿色启动_精简版.bat 不一致")
    res["ok"] = not errs
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--green-zip", default="", help="可选：校验绿色便携版 zip 内容与 bootstrap 模拟")
    ap.add_argument("--slim-zip", default="", help="可选：校验精简绿色包 zip 结构/体积/脚本")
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
        elif name == "packaging/绿色启动.bat":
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
    if "packaging/绿色启动_精简版.bat" in texts:
        serrs = verify_slim(texts["packaging/绿色启动_精简版.bat"])
        report["files"]["packaging/绿色启动_精简版.bat"]["errors"] += serrs
        if serrs:
            report["ok"] = False
    repro = reproduce_old_getpip()
    report["root_cause_repro"] = repro
    if repro.get("available") and not repro.get("ok"):
        report["ok"] = False
    if a.green_zip:
        gr = verify_green_package(Path(a.green_zip))
        report["green_package"] = gr
        if not gr.get("ok"):
            report["ok"] = False
    if a.slim_zip:
        sr = verify_slim_package(Path(a.slim_zip))
        report["slim_package"] = sr
        if not sr.get("ok"):
            report["ok"] = False
    report["note"] = "Linux 侧静态/桩分支模拟与旧 get-pip 失败复现，不执行 cmd.exe/Windows python.exe；Windows 实机未验证"
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        for name, info in report["files"].items():
            print(f"[{'OK' if info.get('errors')==[] else 'FAIL'}] {name} ({info.get('bytes',0)} bytes)")
            for e in info.get("errors", []):
                print("   -", e)
        for s in report["simulations"]:
            print(f"[{'OK' if s['ok'] else 'FAIL'}] 桩模拟 {s['scenario']}: {s['expected']}")
        if repro.get("available"):
            print(f"[{'OK' if repro['ok'] else 'FAIL'}] 根因复现：旧 get-pip 内嵌 pip 导入 cmdoptions 第 {repro.get('cmdoptions_line')} 行 {repro.get('cmdoptions_code')} → {repro.get('import_error')}")
        else:
            print("[SKIP] 根因复现：", repro.get("note"))
        if "green_package" in report:
            gr = report["green_package"]
            print(f"[{'OK' if gr.get('ok') else 'FAIL'}] 绿色便携版 zip：{gr['path']} ({gr.get('bytes',0)} 字节, {gr.get('files',0)} 文件)")
            for k, v in gr.get("checks", {}).items():
                print(f"   - {k}: {'OK' if v else 'FAIL'}")
            if gr.get("bootstrap_sim"):
                print("   - bootstrap 模拟:", json.dumps(gr["bootstrap_sim"], ensure_ascii=False))
            for e in gr.get("errors", []):
                print("   !", e)
        if "slim_package" in report:
            sr = report["slim_package"]
            print(f"[{'OK' if sr.get('ok') else 'FAIL'}] 精简绿色包 zip：{sr['path']} ({sr.get('bytes',0)} 字节, {sr.get('files',0)} 文件)")
            for k, v in sr.get("checks", {}).items():
                print(f"   - {k}: {'OK' if v else 'FAIL'}")
            for e in sr.get("errors", []):
                print("   !", e)
        print("说明:", report["note"])
        print("VERIFY_INSTALL_BATS_OK" if report["ok"] else "VERIFY_INSTALL_BATS_FAILED")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
