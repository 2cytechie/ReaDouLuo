#!/usr/bin/env python3
"""Linux 侧 Windows 批处理安装链路静态/桩分支验证。

说明：Linux 无 cmd.exe/wine，无法实机执行 .bat；本脚本验证：
1) 编码：UTF-8 无 BOM + CRLF；2) 标签/跳转结构；3) 关键命令/顺序/参数/中文提示；
4) 用桩环境模拟三种路径（有 Python / 无 Python 但有 winget / 无 Python 且 winget 不可用→官网下载安装）；
5) 镜像回退顺序、Chromium 国内镜像/官方源/系统 Chrome 回退、诊断/绿色版脚本结构；
6) v1.5 绿色便携版故障复现与修复验证：
   - 复现旧 get-pip.py（pip 20.3.4）在无 distutils（Python 3.12+）环境下的导入失败；
   - 校验绿色 zip 内嵌文件（预装现代 pip、_pth、bootstrap_pip.py、pip wheel、无旧 get-pip）与链接/令牌扫描（包内不得含 链接*.txt 或真实 token/sign 链接）；
   - 在临时目录用系统 Python 实际执行 bootstrap_pip.py 解压 pip wheel 并运行 `python -m pip --version`。
Windows 实机行为仍需在 Windows 上验证。
"""
from __future__ import annotations
import argparse, base64, io, json, os, re, shutil, subprocess, sys, tempfile, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BATS = {
    "install.bat": ROOT / "install.bat",
    "诊断.bat": ROOT / "诊断.bat",
    "packaging/绿色启动.bat": ROOT / "packaging" / "绿色启动.bat",
    "packaging/build_green_portable.bat": ROOT / "packaging" / "build_green_portable.bat",
    "packaging/build_installer.bat": ROOT / "packaging" / "build_installer.bat",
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
        ("依赖版本", "for m in ('pip', 'playwright', 'cv2', 'numpy', 'cryptography', 'webview')"),
        ("Playwright 缓存", "%LOCALAPPDATA%\\ms-playwright"),
        ("Chrome 路径", "Google\\Chrome\\Application\\chrome.exe"),
        ("端口 8760 netstat", 'netstat -ano | findstr ":8760 "'),
        ("端口 8760 PowerShell", "Get-NetTCPConnection -LocalPort 8760"),
        ("路径中文/空格检测", "路径含中文或空格"),
        ("代理环境变量检测", "HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy"),
        ("系统代理检测", "ProxyEnable"),
        ("精简 wheel 章节标题", "[6] 精简 wheel 目录清单与关键依赖离线自检（大依赖首启走镜像）"),
        ("wheel 数量", "wheels 目录 wheel 数量"),
        ("wheel 文件清单", "wheel 文件清单"),
        ("关键 wheel 清单", "for %%P in (pip cryptography cffi pycparser proxy_tools) do call :check_wheel_pat %%P"),
        ("精简版说明", "精简版 wheels 仅含关键小 wheel"),
        ("大依赖联网说明", "阿里云→清华→官方 PyPI"),
        ("关键依赖离线解析自检", 'install --dry-run --ignore-installed --no-index --find-links "wheels" --only-binary=:all: cryptography proxy_tools'),
        ("关键依赖离线自检通过提示", "关键依赖离线解析自检：通过"),
        ("关键依赖离线自检失败提示", "关键依赖离线解析自检：失败"),
        ("pip 内置 CA 证书检查", "python\\Lib\\site-packages\\pip\\_vendor\\certifi\\cacert.pem"),
        ("输出 诊断.txt", "诊断.txt"), ("pause", "pause"), ("空行 echo(", "echo("),
        ("诊断[7] 标记/桌面壳/授权", "[7] 就绪标记 / 桌面壳 / 授权开关 / 启动日志"),
        ("就绪标记检查", r'python\.green_ready'),
        ("就绪标记版本 v2.10.0", 'findstr /c:"green ready v2.10.0"'),
        ("桌面依赖版本", "-m pip show pywebview pythonnet clr_loader"),
        ("包内版本读取", "包内版本"),
        ("授权开关环境变量", "REA_DOULUO_LICENSE_ENFORCE"),
        ("授权模式判断", "from replica.licensing.policy import is_dev_mode"),
        ("启动日志末尾", "Get-Content -LiteralPath '绿色启动.log' -Tail 15"),
        ("旧版日志提示", "没有 [desktop]/[replica.gui] 行"),
        ("异常关键词提示", "Traceback / No module named / 负退出码"),
        ("独立桌面壳日志", "open_verify\\desktop_shell.log"),
    ]:
        if s not in text:
            errs.append(f"诊断.bat 缺少 {label}: {s}")
    if "全离线" in text:
        errs.append("诊断.bat 仍写「全离线」与实际精简版联网安装行为不符")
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
        ("pip wheel 目录", "wheels\\pip-*.whl"),
        ("wheel 清单统计", "wheels\\*.whl"),
        ("wheel 清单关键依赖", "for %%P in (pip cryptography cffi pycparser proxy_tools)"),
        ("阿里云镜像地址", "PIP_MIRROR_1=https://mirrors.aliyun.com/pypi/simple/"),
        ("清华镜像地址", "PIP_MIRROR_2=https://pypi.tuna.tsinghua.edu.cn/simple"),
        ("官方 PyPI 地址", "PIP_OFFICIAL=https://pypi.org/simple"),
        ("关键 wheel 离线安装参数", "install --no-index --find-links wheels --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 1 cryptography proxy_tools"),
        ("关键 wheel 离线安装调用", 'call :run_pip "关键 wheel 离线安装"'),
        ("阿里云源调用", 'call :run_pip "阿里云源安装"'),
        ("清华源调用", 'call :run_pip "清华源安装"'),
        ("官方源调用", 'call :run_pip "官方源安装"'),
        ("镜像1", "PIP_MIRROR_1"), ("镜像2", "PIP_MIRROR_2"),
        ("阿里云安装参数", 'set "PIP_ATTEMPT_ARGS=install --find-links wheels -i %PIP_MIRROR_1% --trusted-host %PIP_HOST_1% --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt"'),
        ("清华安装参数", 'set "PIP_ATTEMPT_ARGS=install --find-links wheels -i %PIP_MIRROR_2% --trusted-host %PIP_HOST_2% --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt"'),
        ("官方源回退", 'set "PIP_ATTEMPT_ARGS=install --find-links wheels -i %PIP_OFFICIAL% --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt"'),
        ("Chromium 镜像", "PLAYWRIGHT_DOWNLOAD_HOST"), ("npmmirror", "https://npmmirror.com/mirrors/playwright"),
        ("Chromium 可执行校验", "p.chromium.executable_path"),
        ("系统 Chrome 回退", "Google\\Chrome\\Application\\chrome.exe"),
        ("系统 Chrome 默认通道", "REPLICA_DEFAULT_CHANNEL=chrome"),
        ("GUI 启动 runpy", "runpy.run_module('replica.gui'"),
        ("依赖 import 校验", "import cv2, numpy, playwright"), ("首次联网说明", "首次"),
        ("授权验签依赖", "playwright, cryptography"),
        ("绿色版版本 v2.10.0", "v2.10.0"),
        ("精简版说明", "精简版：关键小 wheel 离线 + 大依赖联网从镜像安装"),
        ("大依赖镜像顺序说明", "阿里云→清华→官方 PyPI"),
        ("桌面壳启动参数 --desktop", "--desktop"),
        ("启动不回退系统浏览器", "不打开系统浏览器"),
        ("网络错误关键词诊断", "ReadTimeoutError"),
        ("pip 输出写入独立文件", '> "%PIP_LAST%" 2>&1'),
        ("pip 输出追加进日志", 'type "%PIP_LAST%" >> "%LOG%"'),
        ("失败打印末尾报错子程序", "call :print_last_error"),
        ("末尾报错 Tail 20", "-Tail 20"),
        ("失败提示发日志给客服", "绿色启动.log 发给客服"),
        ("代理环境变量检测", "HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy"),
        ("系统代理检测", "ProxyEnable"),
        ("SSL 报错检测", "CERTIFICATE_VERIFY_FAILED"),
        ("SSL 中文提示", "SSL/证书校验失败"),
        ("wheel 缺失/平台不匹配提示", "No matching distribution found"),
        ("权限错误检测", "WinError 5"),
        ("文件缺失检测", "FileNotFoundError"),
        ("中文/空格路径检测", "[^\\x00-\\x7F]"),
        ("中文路径建议 D:\\ReaDouLuo", "D:\\ReaDouLuo"),
        ("cryptography 启动前 import 校验", "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey"),
        ("完整依赖含 cryptography import", "import cv2, numpy, playwright, cryptography"),
        ("日志", "绿色启动.log"), ("英文路径建议", "英文"),
        ("负退出码识别", 'if "!PIP_RC:~0,1!"=="-"'),
        ("负退出码转为 130", "exit /b 130"),
        ("取消分支标记", ":pip_cancelled"),
        ("取消失败分支", ":fail_pip_cancelled"),
        ("依赖精确退出码变量", 'set "DEP_RC=%ERRORLEVEL%"'),
        ("pip 成功精确判断", 'if "%PIP_RC%"=="0"'),
        ("取消关键词诊断", "Operation cancelled by user"),
        ("取消关键词诊断2", "KeyboardInterrupt"),
        ("下载等待勿 Ctrl+C 提示", "不要按 Ctrl+C 或关闭窗口"),
        ("marker 校验增强 sync_api", "import cv2, numpy, playwright, cryptography; from playwright.sync_api import sync_playwright"),
        ("marker 版本校验 v2.10.0", 'findstr /c:"green ready v2.10.0" "%MARK%"'),
        ("桌面壳日志写入绿色启动.log", 'set "REPLICA_SHELL_LOG=%~dp0绿色启动.log"'),
        ("桌面壳 stderr 落日志", '--desktop %* 2>>"%LOG%"'),
        ("WebView 依赖导入校验", "import webview, pythonnet, clr_loader"),
        ("退出码 0 也记日志", '桌面壳已退出（退出码 0）'),
    ]:
        if s not in text:
            errs.append(f"绿色启动.bat 缺少 {label}: {s}")
    if "get-pip" in text.lower():
        errs.append("绿色启动.bat 仍引用旧 get-pip（v1.4 根因，改用随包 pip wheel/bootstrap_pip.py）")
    if "可能网络/代理受阻" in text:
        errs.append("绿色启动.bat 仍只提示「可能网络/代理受阻」（应打印末尾错误并分情况诊断）")
    if "全离线" in text:
        errs.append("绿色启动.bat 仍写「全离线」与实际精简版联网安装行为不符")
    # 分支顺序：_pth/site → pip → bootstrap → 依赖安装 → Chromium → 启动
    order = [
        ("_pth", idx(text, "call :ensure_pth")),
        ("pip", idx(text, '-m pip --version')),
        ("bootstrap_pip", idx(text, "bootstrap_pip.py")),
        ("deps", idx(text, "call :pip_install_deps")),
        ("chromium", idx(text, "call :pw_install")),
        ("launch", idx(text, "runpy.run_module")),
    ]
    vals = [v for _, v in order]
    if not all(vals[i] < vals[i + 1] for i in range(len(vals) - 1)):
        errs.append("绿色启动.bat 分支顺序异常: " + str(order))
    # pip 安装顺序：关键 wheel 离线 → 阿里云 → 清华 → 官方 PyPI
    p_crit = idx(text, 'call :run_pip "关键 wheel 离线安装"')
    p_ali = idx(text, 'call :run_pip "阿里云源安装"')
    p_ts = idx(text, 'call :run_pip "清华源安装"')
    p_off = idx(text, 'call :run_pip "官方源安装"')
    p_ali_arg = idx(text, '-i %PIP_MIRROR_1%')
    p_ts_arg = idx(text, '-i %PIP_MIRROR_2%')
    p_off_arg = idx(text, '-i %PIP_OFFICIAL%')
    if not (p_crit < p_ali_arg < p_ali < p_ts_arg < p_ts < p_off_arg < p_off):
        errs.append("绿色启动.bat pip 顺序异常（应为 关键 wheel 离线→阿里云→清华→官方 PyPI）")
    # v1.20 回归：PIP_ATTEMPT_ARGS 漏写 install 子命令导致 `-m pip --find-links ...` 报 no such option
    attempt_assigns = re.findall(r'set "PIP_ATTEMPT_ARGS=([^"]*)"', text)
    if not attempt_assigns:
        errs.append("绿色启动.bat 未找到 PIP_ATTEMPT_ARGS 赋值")
    for val in attempt_assigns:
        if val and not val.lower().startswith("install "):
            errs.append(f"绿色启动.bat PIP_ATTEMPT_ARGS 缺少 install 子命令: {val[:80]}")
    if '-m pip %PIP_ATTEMPT_ARGS%' not in text:
        errs.append("绿色启动.bat 未通过 `-m pip %PIP_ATTEMPT_ARGS%` 执行安装")
    if "no such option" not in text or "pip 命令参数不被当前 pip 接受" not in text:
        errs.append("绿色启动.bat 缺少 pip 命令行用法/选项错误（no such option）诊断提示")
    # v1.22 回归：cmd 的 `if errorlevel 1` 对负退出码（Ctrl+C = -1073741510）误判为成功
    legacy_el = [ln.strip() for ln in text.splitlines() if re.search(r"\bif\s+(?:not\s+)?errorlevel\s+\d", ln, re.I)]
    if legacy_el:
        errs.append("绿色启动.bat 仍使用 if [not] errorlevel（负退出码会被误判成功）: " + " | ".join(legacy_el[:3]))
    if 'if "%DEP_RC%"=="2" goto :fail_pip_cancelled' not in text:
        errs.append("绿色启动.bat 未将取消(2)映射到 fail_pip_cancelled 分支")
    if 'if not "%ERRORLEVEL%"=="0" goto :fail_pw' not in text:
        errs.append("绿色启动.bat Chromium 步骤未使用精确非零退出码检查")
    if 'if not "%ERRORLEVEL%"=="0" goto :fail_deps_import' not in text:
        errs.append("绿色启动.bat 依赖 import 校验未使用精确非零退出码检查")
    # 绿色启动.bat 失败分支均有 pause + exit /b 1
    for lab in ("fail_nopy", "fail_py_broken", "fail_pth", "fail_pip_bootstrap", "fail_pip", "fail_pip_cancelled", "fail_crypto_import", "fail_deps_import", "fail_pw"):
        p0 = label_pos(text, lab)
        if p0 >= 10**8:
            errs.append(f"绿色启动.bat 缺少失败分支 :{lab}")
            continue
        blk = text[p0:p0 + 1200]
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
        ("授权验证端", "replica\\licensing\\verify.py"),
        ("内置吊销列表", "replica\\data\\revocation.bin"),
        ("排除签发工具目录", "\"%STAGE%\\tools\""),
        ("清理私钥", "*.pem"),
        ("保留 pip CA 证书（排除规则）", "cacert\\.pem$"),
        ("断言 pip CA 证书存在", "python\\Lib\\site-packages\\pip\\_vendor\\certifi\\cacert.pem"),
        ("清理台账", "license_ledger"),
        ("版本 2.10.0", "APP_VER=2.10.0"),
        ("绿色包文件名", "ReaDouLuo-green-v%APP_VER%.zip"),
        ("平台参数 win_amd64", "--platform win_amd64"),
        ("Python 3.12 参数", "--python-version 3.12"),
        ("cp312 ABI 参数", "--abi cp312"),
        ("下载 cryptography wheel", "cryptography==49.0.0"),
        ("下载 cffi wheel", "cffi==2.0.0"),
        ("下载 pycparser wheel", "pycparser==3.0"),
        ("proxy_tools wheel 辅助脚本", "make_proxy_tools_wheel.py"),
        ("关键 wheel 存在校验列表", "for %%P in (pip cryptography cffi pycparser proxy_tools)"),
        ("精简版说明", "精简版"),
        ("大依赖镜像说明", "阿里云→清华→官方 PyPI"),
        ("大件不入包说明", "playwright/opencv-python/numpy/pywebview/pythonnet 等大件不入包"),
        ("生成 sha256", "Get-FileHash"),
        ("写入 .sha256", ".sha256"),
        ("清理 links.example.txt", "links.example.txt"),
        ("复制启动控制台", "启动控制台.bat"),
    ]:
        if s not in builder_text:
            errs.append(f"build_green_portable.bat 缺少 {label}: {s}")
    if "get-pip.py" in builder_text.lower():
        errs.append("build_green_portable.bat 仍引用旧 get-pip.py")
    if "全离线" in builder_text:
        errs.append("build_green_portable.bat 仍写「全离线」与实际精简版不符")
    for big in ("playwright==", "opencv-python==", "numpy==", "pywebview==", "pythonnet==", "clr_loader==", "greenlet==", "pyee==", "bottle=="):
        if big in builder_text:
            errs.append(f"build_green_portable.bat 仍下载大件 wheel（{big}），精简版不应内置")
    if re.search(r"copy\s+/y[^\r\n]*links\.example\.txt", builder_text, re.I):
        errs.append("build_green_portable.bat 不应复制 links.example.txt（发行包禁止携带链接示例/链接文件）")
    # 清理 *.pem 不得再无条件删除（v1.17 根因：pip 内置 cacert.pem 被 for /r *.pem 删除）
    errs += check_pem_cleanup_safe(builder_text)
    # 绿色版显式校验 pip 已预装可用：检查 pip 版本后不需要旧 get-pip
    return errs


def check_pem_cleanup_safe(builder_text: str):
    """检查构建脚本清理 *.pem 时显式排除 pip 内置 CA 证书，防止 v1.17 根因回归。"""
    errs = []
    bad_unconditional = False
    for ln in builder_text.splitlines():
        s = ln.strip()
        if not s or s.lower().startswith("rem"):
            continue
        # 旧的 for /r ... (*.pem ...) do del 无条件清理
        if re.search(r"for\s+/r\b.*\(\*\.pem\b", s, re.I) and "cacert" not in s.lower():
            bad_unconditional = True
    if bad_unconditional:
        errs.append("build_green_portable.bat 仍用 for /r (*.pem) 无条件删除 .pem（会误删 pip 内置 cacert.pem）")
    if "pip\\_vendor\\certifi\\cacert.pem" not in builder_text:
        errs.append("build_green_portable.bat 未显式保留/断言 pip 内置 cacert.pem")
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
            "python/Lib/site-packages/pip/_vendor/certifi/cacert.pem",
            "replica/gui/server.py", "客户端/config.json", "客户端/pic/签到.bmp",
            "replica/licensing/verify.py", "replica/licensing/license_store.py",
            "replica/licensing/policy.py", "replica/cli.py",
            "replica/data/revocation.bin",
            "packaging/installer.iss", "packaging/build_installer.bat", "packaging/安装包制作说明.md",
            "packaging/make_proxy_tools_wheel.py",
            "启动控制台.bat",
        ]
        checks = res["checks"]
        checks["required_files"] = all(n in nameset for n in req)
        missing = [n for n in req if n not in nameset]
        if missing:
            errs.append("缺少关键文件: " + ", ".join(missing))
        # pip 内置 CA 证书（v1.17 根因：被清理规则误删导致所有 pip 安装 FileNotFoundError）
        cacert_name = "python/Lib/site-packages/pip/_vendor/certifi/cacert.pem"
        checks["pip_cacert_present"] = (cacert_name in nameset)
        if not checks["pip_cacert_present"]:
            errs.append("缺少 pip 内置 CA 证书 python/Lib/site-packages/pip/_vendor/certifi/cacert.pem（pip 将无法创建 SSL 上下文）")
        else:
            cacert_raw = z.read(cacert_name)
            checks["pip_cacert_valid"] = b"-----BEGIN CERTIFICATE-----" in cacert_raw and b"-----END CERTIFICATE-----" in cacert_raw
            if not checks["pip_cacert_valid"]:
                errs.append("pip 内置 CA 证书内容异常（不是有效 PEM）")
        wheels = [n for n in names if re.match(r"^wheels/pip-.*\.whl$", n)]
        checks["pip_wheel_bundled"] = bool(wheels)
        if not wheels:
            errs.append("缺少 wheels/pip-*.whl 兜底")
        crypto_wheels = [n for n in names if re.match(r"^wheels/cryptography-.*win_amd64\.whl$", n)]
        checks["cryptography_wheel_bundled"] = bool(crypto_wheels)
        if not crypto_wheels:
            errs.append("缺少 windows 平台 wheels/cryptography-*-win_amd64.whl 离线兜底")
        else:
            try:
                with zipfile.ZipFile(io.BytesIO(z.read(crypto_wheels[0]))) as cw:
                    cnames = set(cw.namelist())
                ok_cw = ("cryptography/__init__.py" in cnames
                         and any(n.endswith(".pyd") for n in cnames)
                         and any("hazmat" in n for n in cnames))
                checks["cryptography_wheel_valid"] = ok_cw
                if not ok_cw:
                    errs.append("随包 cryptography wheel 内容异常（缺 __init__.py / .pyd / hazmat）")
            except Exception as e:
                checks["cryptography_wheel_valid"] = False
                errs.append(f"随包 cryptography wheel 无法读取: {e}")
        # v1.20 精简版：wheels 仅保留 pip + 关键小 wheel（cryptography/cffi/pycparser/proxy_tools）
        wheel_specs = [
            ("pip", r"^wheels/pip-.*\.whl$"),
            ("cryptography", r"^wheels/cryptography-.*win_amd64\.whl$"),
            ("cffi", r"^wheels/cffi-.*win_amd64\.whl$"),
            ("pycparser", r"^wheels/pycparser-.*\.whl$"),
            ("proxy_tools", r"^wheels/proxy_tools-.*\.whl$"),
        ]
        missing_wheels = []
        invalid_wheels = []
        wheel_names_found = {}
        for label, pat in wheel_specs:
            hits = [n for n in names if re.match(pat, n)]
            if not hits:
                missing_wheels.append(label)
                continue
            wheel_names_found[label] = hits[0]
            try:
                with zipfile.ZipFile(io.BytesIO(z.read(hits[0]))) as ww:
                    wn = set(ww.namelist())
                has_meta = any(n.endswith(".dist-info/METADATA") for n in wn)
                if not has_meta:
                    invalid_wheels.append(f"{label}:缺 METADATA")
                if label == "proxy_tools" and "proxy_tools/__init__.py" not in wn:
                    invalid_wheels.append("proxy_tools:缺 proxy_tools/__init__.py")
            except Exception as e:
                invalid_wheels.append(f"{label}:无法读取({e})")
        res["wheels"] = wheel_names_found
        checks["core_wheel_set"] = not missing_wheels
        if missing_wheels:
            errs.append("缺少精简版关键 wheel: " + ", ".join(missing_wheels))
        checks["wheels_valid"] = not invalid_wheels
        if invalid_wheels:
            errs.append("随包 wheel 内容异常: " + ", ".join(invalid_wheels))
        # 精简版不应再内置大件 wheel
        big_wheel_re = re.compile(r"^wheels/(playwright|pyee|greenlet|typing_extensions|opencv_python|numpy|pywebview|pythonnet|clr_loader|bottle)-", re.I)
        big_bundled = [n for n in names if big_wheel_re.match(n)]
        checks["slim_no_big_wheels"] = not big_bundled
        if big_bundled:
            errs.append("精简版包内不应包含大件 wheel: " + ", ".join(big_bundled[:10]))
        wheel_bytes = sum(z.getinfo(n).file_size for n in names if n.startswith("wheels/") and n.endswith(".whl"))
        res["wheel_bytes"] = wheel_bytes
        checks["slim_wheel_bytes"] = wheel_bytes < 10 * 1024 * 1024
        if not checks["slim_wheel_bytes"]:
            errs.append(f"精简版 wheels 体积过大: {wheel_bytes} 字节（应 < 10MB）")
        checks["slim_package_size"] = res.get("bytes", 0) < 40 * 1024 * 1024
        if not checks["slim_package_size"]:
            errs.append(f"精简版 zip 体积过大: {res.get('bytes', 0)} 字节（应 < 40MB）")
        req_txt = z.read("requirements.txt").decode("utf-8", "replace") if "requirements.txt" in nameset else ""
        checks["requirements_full"] = all(k in req_txt for k in ("playwright", "opencv-python", "numpy", "cryptography", "pywebview"))
        if not checks["requirements_full"]:
            errs.append("requirements.txt 缺少大依赖声明（联网安装清单不完整）")
        srv_src = z.read("replica/gui/server.py").decode("utf-8", "replace")
        mv = re.search(r'VERSION\s*=\s*"([0-9.]+)"', srv_src)
        res["version"] = mv.group(1) if mv else ""
        checks["version_2_10_0"] = (res["version"] == "2.10.0")
        if not checks["version_2_10_0"]:
            errs.append(f"包内 server.py VERSION 不是 2.10.0: {res.get('version')}")
        idx_html = z.read("replica/gui/static/index.html").decode("utf-8", "replace")
        checks["title_2_10_0"] = ("小璃日常 v2.10.0" in idx_html)
        if not checks["title_2_10_0"]:
            errs.append("包内 index.html 标题不是 小璃日常 v2.10.0")
        # v1.23：开发模式默认关闭授权校验，REA_DOULUO_LICENSE_ENFORCE=1 才恢复强制
        policy_src = z.read("replica/licensing/policy.py").decode("utf-8", "replace") if "replica/licensing/policy.py" in nameset else ""
        cli_src = z.read("replica/cli.py").decode("utf-8", "replace") if "replica/cli.py" in nameset else ""
        app_js = z.read("replica/gui/static/app.js").decode("utf-8", "replace") if "replica/gui/static/app.js" in nameset else ""
        checks["dev_mode_policy"] = all(s in policy_src for s in (
            "REA_DOULUO_LICENSE_ENFORCE", "开发模式，授权校验已关闭",
            "def is_dev_mode", "def is_license_enforcement_enabled", "def dev_mode_status"))
        if not checks["dev_mode_policy"]:
            errs.append("包内 policy.py 缺少开发模式/REA_DOULUO_LICENSE_ENFORCE 实现")
        checks["dev_mode_wired"] = all(s in srv_src for s in ("is_dev_mode", "dev_mode_status")) and ("is_dev_mode" in cli_src)
        if not checks["dev_mode_wired"]:
            errs.append("包内 server.py/cli.py 未接入开发模式开关")
        checks["dev_mode_ui"] = ("开发模式，授权校验已关闭" in app_js and "查看授权（可选）" in app_js)
        if not checks["dev_mode_ui"]:
            errs.append("包内 app.js 缺少开发模式横幅「开发模式，授权校验已关闭」")
        # v1.24：开发模式状态不得再采集机器码（避免 Windows 每次调用 PowerShell 阻塞启动）
        checks["dev_mode_fast"] = ("get_machine_identity" not in policy_src and "from .machine import" not in policy_src and "开发模式不需要机器码" in policy_src)
        if not checks["dev_mode_fast"]:
            errs.append("包内 policy.dev_mode_status 仍调用 get_machine_identity（Windows 启动会卡在 PowerShell 机器码采集）")
        checks["pywebview_stack_pinned"] = all(s in req_txt for s in ("pywebview==6.2", "pythonnet==3.0.5", "clr_loader==0.2.10"))
        if not checks["pywebview_stack_pinned"]:
            errs.append("requirements.txt 未固定已验证的 pywebview/pythonnet/clr_loader 版本")
        # v1.26：拍卖模块移除本地假数据，无真实数据时明确提示并拒绝动作
        permit_src = z.read("replica/daily/auction_permit.py").decode("utf-8", "replace") if "replica/daily/auction_permit.py" in nameset else ""
        console_src = z.read("replica/daily/auction_console.py").decode("utf-8", "replace") if "replica/daily/auction_console.py" in nameset else ""
        checks["auction_no_fake_data"] = (
            "REAL_DATA_MISSING_TEXT = \"未接入真实拍卖数据\"" in permit_src
            and "def real_data_status" in permit_src
            and "NO_REAL_DATA_ERROR" in console_src
            and "auction_real_data" in srv_src
            and "未接入真实拍卖数据" in app_js
            and "已接入真实拍卖数据" in app_js
            and "演示模式（本地模拟" not in app_js
        )
        if not checks["auction_no_fake_data"]:
            errs.append("包内拍卖模块未正确移除假数据/未接入真实数据提示或真实数据缓存逻辑缺失")
        # v1.27：合并 audit/real-data-sources-20261219，确认 5 项审计改动生效且不恢复 demo
        settings_src = z.read("replica/daily/more_settings.py").decode("utf-8", "replace") if "replica/daily/more_settings.py" in nameset else ""
        checks["audit_central_task_list"] = (
            "加载任务状态…" in idx_html
            and "renderCentralTaskList" in app_js
            and 'const CENTRAL_TASK_IDS = ["hub_boss_challenge", "item_transfer"]' in app_js
            and "renderCentralTaskList();" in app_js
        )
        if not checks["audit_central_task_list"]:
            errs.append("包内中枢任务复选框未按真实任务步骤动态渲染（renderCentralTaskList/CENTRAL_TASK_IDS 缺失）")
        checks["v290_more_settings_real_actions"] = (
            all(lbl in settings_src for lbl in (
                "立即清理已打开窗口", "立即兑换已打开窗口", "执行一次中枢送人头",
                "执行一次神界大陆", "刷新商品表（中枢拍卖）", "停止换区", "执行赠送",
                "刷新奖励池", "一键配置", "开始抽奖", "刷新账号列表", "刷新物品"))
            and settings_src.count('"unverified": True') >= 10
            and "未实机验证" in settings_src
            and "data-more-action" in app_js and "more-unverified" in app_js
            and "/api/more-settings/action" in srv_src and "live_actions" in srv_src
            and '检查未接入占位' not in settings_src
        )
        if not checks["v290_more_settings_real_actions"]:
            errs.append("包内 9 标签更多设置真实动作入口/未实机验证标注缺失")
        checks["audit_window_list_source"] = (
            "窗口列表（本地任务视图）" in idx_html
            and "窗口标题（本地别名）" in idx_html
            and "winListSourceNote" in idx_html
            and "不枚举系统窗口句柄或标题" in idx_html
            and "已刷新本地窗口视图" in app_js
        )
        if not checks["audit_window_list_source"]:
            errs.append("包内窗口列表标题/来源说明或本地刷新行为缺失")
        checks["audit_history_prestige"] = (
            "威望消费" in app_js
            and "spend_total_prestige" in app_js
            and "prestige_count" in app_js
            and "auction_entries.json" in srv_src
            and "prestige_count" in srv_src
        )
        if not checks["audit_history_prestige"]:
            errs.append("包内历史页威望消费列/后端汇总（auction_entries.json/prestige_count）缺失")
        # v1.28：合并 feat/auction-protocol-redo，确认协议路径/门禁/未实机验证标注/无坐标点击与演示残留
        proto_src = z.read("replica/daily/auction_protocol.py").decode("utf-8", "replace") if "replica/daily/auction_protocol.py" in nameset else ""
        paid_src = z.read("replica/daily/paid_actions.py").decode("utf-8", "replace") if "replica/daily/paid_actions.py" in nameset else ""
        checks["protocol_unverified_label"] = (
            "协议路径尚未实机验证" in permit_src
            and "协议路径尚未实机验证" in proto_src
            and "协议路径尚未实机验证" in app_js
            and "协议路径尚未实机验证" in idx_html
        )
        if not checks["protocol_unverified_label"]:
            errs.append("包内缺少「协议路径尚未实机验证」明确标注（permit/protocol/app.js/index.html）")
        checks["protocol_gate_default_off"] = (
            "确认风险提示（risk_ack）" in permit_src
            and "单日最大威望（日预算闸/威望预算上限）" in permit_src
            and "勾选道具档位" in permit_src
            and "开启拍卖许可必须至少勾选一个真实道具档位" in srv_src
            and "开启拍卖许可必须设置威望预算上限" in srv_src
            and "开启拍卖许可需先确认风险提示" in srv_src
            and "risk_ack" in app_js and "daily_budget" in app_js
            and "开启拍卖许可必须至少勾选一个真实道具档位" in app_js
        )
        if not checks["protocol_gate_default_off"]:
            errs.append("包内拍卖启用门禁不完整（默认关闭 + 真实档位 + 威望预算上限>0 + 确认风险）")
        checks["protocol_prestige_budget_stop"] = (
            "function readPrestige" in proto_src
            and "发送前读取当前威望失败" in proto_src
            and "budget_exceeded_actual" in proto_src
            and "budget_exceeded" in proto_src
            and "prestige_insufficient" in proto_src
            and "cm_buyOutCrossAuction" in proto_src
        )
        if not checks["protocol_prestige_budget_stop"]:
            errs.append("包内协议路径缺少「发送前读威望、超预算即停」逻辑")
        checks["no_coordinate_click_or_demo"] = (
            "mouse.click" not in console_src.lower()
            and "deal_count" not in console_src
            and ("demo" not in console_src.lower())
            and ("demo" not in proto_src.lower())
            and ("mouse.click" not in proto_src.lower())
            and ("btnAucAddDemoTiers" not in app_js)
            and ("HUB_AUCTION_REF_ITEMS" not in app_js)
            and ("演示模式" not in app_js)
            and ("演示模式" not in idx_html)
            and ('"buyout_button": {' not in permit_src)
            and ('"confirm_button": {' not in permit_src)
        )
        if not checks["no_coordinate_click_or_demo"]:
            errs.append("包内仍有坐标点击/演示模式残留（mouse.click/deal_count/demo/示例档位/坐标校准字段）")
        # v2.7.0：原版 2.7.0 主界面（1460×820 / 最小 1360×740 / 三栏 / 9 标签更多设置 / 43 项任务 37 勾选 / 高级设置 4 标签）
        desk_src = z.read("replica/gui/desktop.py").decode("utf-8", "replace") if "replica/gui/desktop.py" in nameset else ""
        shell_src = z.read("replica/gui/app_shell.py").decode("utf-8", "replace") if "replica/gui/app_shell.py" in nameset else ""
        orig_src = z.read("replica/daily/original_data.py").decode("utf-8", "replace") if "replica/daily/original_data.py" in nameset else ""
        css_src = z.read("replica/gui/static/style.css").decode("utf-8", "replace") if "replica/gui/static/style.css" in nameset else ""
        checks["v270_window_geometry"] = (
            "1460" in desk_src and "820" in desk_src and "1360" in desk_src and "740" in desk_src
            and "DEFAULT_WIDTH = 1460" in shell_src and "DEFAULT_HEIGHT = 820" in shell_src
            and "MIN_WIDTH, MIN_HEIGHT = 1360, 740" in shell_src
        )
        if not checks["v270_window_geometry"]:
            errs.append("包内窗口几何不是默认 1460×820 / 最小 1360×740（desktop.py/app_shell.py）")
        checks["v270_three_column_layout"] = (
            'ref-col ref-left' in idx_html and 'ref-col ref-center' in idx_html and 'ref-col ref-right' in idx_html
            and ".ref-left" in css_src and ".ref-center" in css_src and ".ref-right" in css_src
        )
        if not checks["v270_three_column_layout"]:
            errs.append("包内主界面缺少三栏布局（ref-left/ref-center/ref-right）")
        checks["v270_more_settings_9_tabs"] = (
            all(lbl in settings_src for lbl in (
                "日常设置", "刷怪设置", "背包清理", "物品整理", "荣誉兑换",
                "中枢设置", "自动换区", "物品赠送", "自动抽奖"))
            and "moreSettingsModal" in idx_html and "moreTabs" in app_js and "openMoreSettingsModal" in app_js
        )
        if not checks["v270_more_settings_9_tabs"]:
            errs.append("包内更多设置不是 9 个标签或未接入独立弹窗（more_settings.py/index.html/app.js）")
        checks["v270_tasks_43_37"] = (
            "ORIGINAL_DAILY_TASKS" in orig_src
            and orig_src.count("'default_checked': True") == 37
            and orig_src.count("'default_checked': False") == 6
            and all(k in orig_src for k in ("kfboss", "auctionbuy", "soulpray", "soultrial", "divpvp", "autoswitch"))
            and "renderCentralTaskList" in app_js and "renderTaskSideList" in app_js
        )
        if not checks["v270_tasks_43_37"]:
            errs.append("包内 43 项日常任务/默认勾选 37 项（34~38 与自动换区不勾）或任务渲染逻辑缺失")
        checks["v270_advanced_tabs"] = (
            all(t in idx_html for t in ('data-sp-tab="window"', 'data-sp-tab="auction"',
                                        'data-sp-tab="diamond"', 'data-sp-tab="license"'))
            and "纯净模式" in idx_html and "拍卖许可" in idx_html and "钻石许可" in idx_html and "授权" in idx_html
        )
        if not checks["v270_advanced_tabs"]:
            errs.append("包内「高级设置（自研扩展）」缺少 纯净模式/拍卖许可/钻石许可/授权 标签")
        # v2.8.0：四个原版独立窗口（上号器/同步器/物品统计/抽奖）及新模块入包、尺寸、入口按钮、未实机验证标注
        win_js = z.read("replica/gui/static/windows.js").decode("utf-8", "replace") if "replica/gui/static/windows.js" in nameset else ""
        win_css = z.read("replica/gui/static/windows.css").decode("utf-8", "replace") if "replica/gui/static/windows.css" in nameset else ""
        need_files = [
            "replica/login_manager.py", "replica/window_sync.py", "replica/item_statistics.py",
            "replica/lottery.py", "replica/cdp.py", "replica/pywebview_launcher.py",
            "replica/window_sync_keys.py", "replica/gui/full_windows_api.py",
            "replica/gui/static/windows.js", "replica/gui/static/windows.css",
            "replica/data/item_stats_collect.js", "replica/data/login_platforms.json",
            "replica/data/lottery_engine.json", "replica/data/lottery_inventory.json",
        ]
        checks["v280_four_windows_files"] = all(f in nameset for f in need_files)
        if not checks["v280_four_windows_files"]:
            errs.append("包内缺少四个原版独立窗口新模块/数据文件: " + ", ".join(f for f in need_files if f not in nameset))
        checks["v280_window_sizes"] = (
            ".fw-login-win{width:1220px;height:800px}" in win_css
            and ".fw-sync-win{width:900px;height:700px}" in win_css
            and ".fw-item-win{width:1180px;height:760px}" in win_css
            and ".fw-lottery-win{width:1460px;height:820px}" in win_css
            and '"w": 1220, "h": 800' in (z.read("replica/login_manager.py").decode("utf-8", "replace") if "replica/login_manager.py" in nameset else "")
            and '"w": 900, "h": 700' in (z.read("replica/window_sync.py").decode("utf-8", "replace") if "replica/window_sync.py" in nameset else "")
            and '"w": 1180, "h": 760' in (z.read("replica/item_statistics.py").decode("utf-8", "replace") if "replica/item_statistics.py" in nameset else "")
            and '"w": 1460, "h": 820' in (z.read("replica/lottery.py").decode("utf-8", "replace") if "replica/lottery.py" in nameset else "")
        )
        if not checks["v280_window_sizes"]:
            errs.append("包内四窗口尺寸不是 1220×800 / 900×700 / 1180×760 / 1460×820（CSS 或后端状态缺失）")
        checks["v280_entry_buttons"] = (
            all(b in idx_html for b in ('id="btnOpenLoginManager"', 'id="btnOpenSyncWindow"',
                                        'id="btnItemStatsQuick"', 'id="btnOpenLotteryWindow"'))
            and "/static/windows.css" in idx_html and "/static/windows.js" in idx_html
            and 'bind("btnOpenLoginManager"' in win_js
            and 'bind("btnOpenSyncWindow"' in win_js
            and 'bind("btnItemStatsQuick"' in win_js
            and 'bind("btnOpenLotteryWindow"' in win_js
            and 'FullWindows' in win_js
        )
        if not checks["v280_entry_buttons"]:
            errs.append("主窗口缺少四个窗口入口按钮或 windows.js 绑定（上号器/同步器/物品统计/小璃抽奖）")
        checks["v280_unverified_no_fake"] = (
            "未实机验证" in win_js and "未实机验证" in (z.read("replica/window_sync.py").decode("utf-8", "replace") if "replica/window_sync.py" in nameset else "")
            and "未实机验证" in (z.read("replica/lottery.py").decode("utf-8", "replace") if "replica/lottery.py" in nameset else "")
            and "不会生成占位假数据" in win_js and "不伪造" in (z.read("replica/login_manager.py").decode("utf-8", "replace") if "replica/login_manager.py" in nameset else "")
            and "不生成任何占位假数据" in (z.read("replica/item_statistics.py").decode("utf-8", "replace") if "replica/item_statistics.py" in nameset else "")
        )
        if not checks["v280_unverified_no_fake"]:
            errs.append("四窗口缺少「未实机验证」标注或不生成假数据约束")
        # v2.9.0：主窗口控件真实动作（批量打开/关闭、倍速、定时、演练、暂停/继续）与更多设置真实动作入口
        need_v290 = ["replica/gui/live_actions.py", "replica/game_speed.py"]
        checks["v290_new_files"] = all(f in nameset for f in need_v290)
        if not checks["v290_new_files"]:
            errs.append("包内缺少 v2.9.0 新模块: " + ", ".join(f for f in need_v290 if f not in nameset))
        checks["v290_main_controls"] = (
            all(s in idx_html for s in (
                'id="btnWinOpenChecked"', 'id="btnWinCloseAll"', 'id="speedInput"',
                'id="btnSpeedApply"', 'id="btnSpeedRestore"', 'id="speedStatus"',
                'id="chkTimer"', 'id="timerStatus"', 'id="btnDryRun"',
                'id="btnPause"', 'id="btnResume"'))
            and all(s in app_js for s in (
                "btnWinCloseAll", "btnSpeedApply", "btnSpeedRestore", "chkTimer",
                "/api/game-speed", "/api/windows/close-all", "btnDryRun", "btnPause", "btnResume"))
            and all(s in srv_src for s in ("/api/game-speed", "/api/windows/close-all", "/api/more-settings/action"))
            and "未实机验证" in idx_html
        )
        if not checks["v290_main_controls"]:
            errs.append("包内主窗口批量打开/关闭/倍速/定时/演练/暂停继续控件或接口缺失")
        checks["v290_unverified_labels"] = (
            "未实机验证" in idx_html and "未实机验证" in app_js
            and "unverified=True" in (z.read("replica/gui/live_actions.py").decode("utf-8", "replace") if "replica/gui/live_actions.py" in nameset else "")
            and "未实机验证" in (z.read("replica/game_speed.py").decode("utf-8", "replace") if "replica/game_speed.py" in nameset else "")
        )
        if not checks["v290_unverified_labels"]:
            errs.append("包内未实机验证标注缺失（主窗口/更多设置/倍速/实时动作）")
        # v2.9.1：实机只读校准（拍卖 model/protocol、威望 SCORE_ITEM_ID 扫描兜底、空商品回包标 empty、倍速还原、窗口尺寸实机验证）
        proto_src = z.read("replica/daily/auction_protocol.py").decode("utf-8", "replace") if "replica/daily/auction_protocol.py" in nameset else ""
        paid_src = z.read("replica/daily/paid_actions.py").decode("utf-8", "replace") if "replica/daily/paid_actions.py" in nameset else ""
        speed_src = z.read("replica/game_speed.py").decode("utf-8", "replace") if "replica/game_speed.py" in nameset else ""
        layout_src = z.read("replica/window_layout.py").decode("utf-8", "replace") if "replica/window_layout.py" in nameset else ""
        checks["v291_auction_model_protocol"] = all(t in proto_src for t in (
            "AuctionControl", "m_model", "m_protocol", "C.m_model || C.model || C._model",
            "C.m_protocol || C.protocol || C._protocol"))
        if not checks["v291_auction_model_protocol"]:
            errs.append("包内拍卖协议未读取 AuctionControl.ins.m_model / .m_protocol")
        checks["v291_prestige_score_item"] = all(t in proto_src for t in (
            "DivinityPveModel", "SCORE_ITEM_ID", "1061051", "com.game.divinityBoss", "scan("))
        if not checks["v291_prestige_score_item"]:
            errs.append("包内威望未读取 DivinityPveModel.ins.SCORE_ITEM_ID（1061051）或缺少扫描兜底")
        checks["v291_auction_empty_success"] = all(t in paid_src for t in (
            '"empty": not bool(goods)', '"has_goods": bool(goods)', '"panelOpen": bool(raw.get("panelOpen"))',
            'opened = bool('))
        if not checks["v291_auction_empty_success"]:
            errs.append("包内空商品回包未按成功处理或缺少 empty/has_goods 标记")
        checks["v291_speed_restore"] = (
            "window.__replicaGameSpeed" in speed_src and "build_script(1)" in speed_src
            and "已注入页面若直接跳过 1x" in speed_src)
        if not checks["v291_speed_restore"]:
            errs.append("包内倍速已注入时还原 1x 的修复缺失")
        checks["v291_window_size_verified"] = (
            '"verified_browser": True' in srv_src and "Chromium/CDP 窗口尺寸与 canvas 重算已实机验证" in srv_src
            and "400×700" in layout_src and "273×519 成功" in layout_src)
        if not checks["v291_window_size_verified"]:
            errs.append("包内窗口尺寸实机验证标记/记录缺失")
        # v2.10.0：全项目审查修复（授权强校验 POST 拦截、本机 Origin/Host/Content-Type 校验、账号库损坏明确报错、重复绑定/变量遮蔽/下载文件名/异常传播/Playwright 清理）
        acc_src = z.read("replica/account_store.py").decode("utf-8", "replace") if "replica/account_store.py" in nameset else ""
        ws_src = z.read("replica/window_sync.py").decode("utf-8", "replace") if "replica/window_sync.py" in nameset else ""
        ac_src = z.read("replica/daily/auction_console.py").decode("utf-8", "replace") if "replica/daily/auction_console.py" in nameset else ""
        dr_src = z.read("replica/daily/daily_run.py").decode("utf-8", "replace") if "replica/daily/daily_run.py" in nameset else ""
        rn_src = z.read("replica/daily/runner.py").decode("utf-8", "replace") if "replica/daily/runner.py" in nameset else ""
        ms_src = z.read("replica/daily/more_settings.py").decode("utf-8", "replace") if "replica/daily/more_settings.py" in nameset else ""
        checks["v210_post_security"] = all(t in srv_src for t in (
            "def _post_security_error", "拒绝非本机 Host 的 POST 请求", "拒绝跨站 Origin 的 POST 请求",
            "POST 请求必须使用 application/json", "sec = self._post_security_error()"))
        if not checks["v210_post_security"]:
            errs.append("包内本机 POST Origin/Host/Content-Type 校验缺失")
        checks["v210_license_enforce_post"] = all(t in srv_src for t in (
            "is_license_enforcement_enabled", "/api/license/activate", "/api/license/logout",
            "授权校验未通过，请先激活授权："))
        if not checks["v210_license_enforce_post"]:
            errs.append("包内 REA_DOULUO_LICENSE_ENFORCE=1 未接线到 POST 路由拦截")
        checks["v210_account_store_corrupt"] = all(t in acc_src for t in (
            "账号库密钥文件损坏或无法读取", "账号库文件损坏", "保留无法解密的条目，避免一次保存把账号从磁盘上永久删除",
            "raise AccountStoreError"))
        if not checks["v210_account_store_corrupt"]:
            errs.append("包内账号库损坏明确报错/保留不可解密条目修复缺失")
        checks["v210_more_settings_single_bind"] = (
            app_js.count('$("moreTabs").addEventListener("click", onMoreClick)') == 1
            and app_js.count('$("morePanel").addEventListener("click", onMoreClick)') == 1
            and app_js.count('$("morePanel").addEventListener("change", onMoreChange)') == 1
            and "避免重复触发" in app_js)
        if not checks["v210_more_settings_single_bind"]:
            errs.append("包内更多设置事件重复绑定修复缺失")
        checks["v210_window_layout_shadow"] = (
            "for aid, handle in items:" in ws_src and "apply_bounds_to_handle(\n                        handle, x, y, w, h" in ws_src
            and "n = max(0, min(64, int(count or 0)))" in srv_src)
        if not checks["v210_window_layout_shadow"]:
            errs.append("包内窗口布局变量遮蔽修复缺失（window_sync handle / 窗口尺寸 count 解析）")
        checks["v210_download_filename"] = (
            "filename*=UTF-8''" in srv_src and "ascii_name" in srv_src)
        if not checks["v210_download_filename"]:
            errs.append("包内中文下载文件名 Content-Disposition 兼容修复缺失")
        checks["v210_auction_gather"] = (
            "return_exceptions=True" in ac_src and "协议发送异常：" in ac_src)
        if not checks["v210_auction_gather"]:
            errs.append("包内拍卖并发 gather 异常显式记录修复缺失")
        checks["v210_playwright_cleanup"] = (
            "await pw.stop()" in dr_src and "if browser is not None:" in rn_src
            and "keep_open_requested" in (z.read("replica/daily/auction_probe.py").decode("utf-8", "replace") if "replica/daily/auction_probe.py" in nameset else ""))
        if not checks["v210_playwright_cleanup"]:
            errs.append("包内 Playwright 启动失败清理/保活句柄修复缺失")
        checks["v210_hub_boss_challenge"] = (
            "hub_boss_challenge" in ms_src and "hub_boss_challenge" in dr_src
            and '"hub_boss_challenge"' in app_js)
        if not checks["v210_hub_boss_challenge"]:
            errs.append("包内原版中枢任务「挑战中枢boss」未校准占位修复缺失")
        # 精简版文档不得继续宣称「全离线」安装全部依赖
        for dn in ("README.md", "packaging/离线使用说明.txt", "诊断.bat", "绿色启动.bat"):
            if dn in nameset:
                dtxt = z.read(dn).decode("utf-8", "ignore")
                if "全离线" in dtxt:
                    checks[f"no_all_offline_claim_{dn}"] = False
                    errs.append(f"包内 {dn} 仍宣称「全离线」，与实际精简版联网安装不符")
                else:
                    checks[f"no_all_offline_claim_{dn}"] = True
        pics = [n for n in names if n.startswith("客户端/pic/") and not n.endswith("/")]
        res["pic_count"] = len(pics)
        checks["pic_93"] = len(pics) >= 93
        if len(pics) < 93:
            errs.append(f"客户端/pic 模板不足：{len(pics)}")
        bad = []
        for n in names:
            low = n.lower()
            base = low.rsplit("/", 1)[-1]
            if low == "get-pip.py" or low.endswith("/get-pip.py"):
                bad.append(n)
            if base.endswith(".txt") and (base.startswith("链接") or base == "links.example.txt" or "token" in base or base.startswith("links")):
                bad.append(n)
            if base in ("accounts.json", "accounts.key") or (base.startswith("accounts") and base.endswith((".json", ".key", ".tmp"))):
                bad.append(n)
            if low.endswith(".log") or ".venv/" in low or low.startswith("open_verify/") or ".attachments/" in low or "/__pycache__/" in low:
                bad.append(n)
            if low.startswith("tools/") or "/tools/" in low or low.startswith("tests/") or "/tests/" in low:
                bad.append(n)
            if base.endswith(".pem") or base.endswith(".pem.enc") or base.startswith("license_ledger") or "licensegen" in base:
                if low == "python/lib/site-packages/pip/_vendor/certifi/cacert.pem":
                    pass
                else:
                    bad.append(n)
            if (low.endswith(".zip") and not low.startswith("python/")) or low.endswith(".sha256") or low.endswith(".log"):
                bad.append(n)
        checks["no_forbidden"] = not bad
        if bad:
            errs.append("包内出现禁止文件（含链接/凭据/日志/产物）: " + ", ".join(bad[:10]))
        # 链接扫描：v1.6 包内不得包含任何账号直连链接（真实 token/sign）或 链接*.txt
        real_link_re = re.compile(r"https?://[^\s\"'<>]+[?&](?:token|sign)=(?!(?:<|\{|\*|\.\.\.))[A-Za-z0-9+/=%_\-]{16,}")
        text_exts = (".py", ".md", ".txt", ".bat", ".js", ".html", ".css", ".json", ".spec", ".ini", ".cfg", ".toml", ".yml", ".yaml", ".pth")
        link_hits = []
        for n in names:
            if n.endswith("/"):
                continue
            low = n.lower()
            if low.startswith("python/") or low.startswith("wheels/"):
                continue
            if not low.endswith(text_exts):
                continue
            try:
                raw = z.read(n)
            except Exception:
                continue
            if len(raw) > 2_000_000:
                continue
            txt = raw.decode("utf-8", "ignore")
            if real_link_re.search(txt):
                link_hits.append(n)
        res["link_scan_hits"] = link_hits
        checks["no_links_in_package"] = not link_hits
        if link_hits:
            errs.append("包内检测到疑似真实账号链接/令牌: " + ", ".join(link_hits[:10]))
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
            pt_wheels = [n for n in names if re.match(r"^wheels/proxy_tools-.*\.whl$", n)]
            for wname in pt_wheels[:1]:
                (tmp / "wheels" / Path(wname).name).write_bytes(wz.read(wname))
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
            sim_cacert = site / "pip" / "_vendor" / "certifi" / "cacert.pem"
            checks["bootstrap_sim_cacert_ok"] = sim_cacert.is_file() and sim_cacert.stat().st_size > 1000
            # 回归验证 v1.17 根因：pip 26.x 安装命令会走 _create_truststore_ssl_context → certifi.where()
            # 若 cacert.pem 缺失则这里必定 FileNotFoundError；离线 --no-index 也必须通过
            p3_cmd = [sys.executable, "-S", "-m", "pip", "install", "--dry-run", "--ignore-installed",
                      "--no-index", "--find-links", str(tmp / "wheels"), "--no-deps",
                      "--disable-pip-version-check", "--break-system-packages", "proxy_tools"]
            p3 = subprocess.run(p3_cmd, env=env, capture_output=True, text=True)
            # 反向对照：临时移走 cacert.pem，必须复现用户 v1.17 的 FileNotFoundError（证明冒烟能抓住根因）
            neg_hit = False
            try:
                bak = sim_cacert.with_suffix(".pem.bak")
                sim_cacert.rename(bak)
                pneg = subprocess.run(p3_cmd, env=env, capture_output=True, text=True)
                neg_out = (pneg.stdout or "") + (pneg.stderr or "")
                neg_hit = (pneg.returncode != 0 and "FileNotFoundError" in neg_out
                           and "load_verify_locations" in neg_out)
            finally:
                if sim_cacert.with_suffix(".pem.bak").exists():
                    sim_cacert.with_suffix(".pem.bak").rename(sim_cacert)
            res["bootstrap_sim"] = {
                "before_pip_missing_rc": p_before.returncode,
                "bootstrap_rc": p.returncode,
                "bootstrap_out": (p.stdout or "").strip(),
                "pip_rc": p2.returncode,
                "pip_version_out": (p2.stdout or "").strip(),
                "pip_cacert_ok": checks["bootstrap_sim_cacert_ok"],
                "pip_offline_rc": p3.returncode,
                "pip_offline_tail": ((p3.stdout or "") + (p3.stderr or "")).strip().splitlines()[-2:],
                "cacert_missing_repro_ok": neg_hit,
            }
            checks["bootstrap_sim_ok"] = (p_before.returncode != 0 and p.returncode == 0 and p2.returncode == 0
                                          and "pip " in (p2.stdout or "") and checks["bootstrap_sim_cacert_ok"])
            if not checks["bootstrap_sim_ok"]:
                errs.append("bootstrap_pip.py 模拟解压/运行失败: " + json.dumps(res["bootstrap_sim"], ensure_ascii=False))
            checks["pip_offline_smoke_ok"] = (p3.returncode == 0 and "proxy_tools" in ((p3.stdout or "") + (p3.stderr or "")).lower())
            if not checks["pip_offline_smoke_ok"]:
                errs.append("随包 pip 离线安装冒烟失败（cacert.pem/truststore 回归）: " + json.dumps(res["bootstrap_sim"], ensure_ascii=False))
            checks["cacert_missing_repro_ok"] = neg_hit
            if not neg_hit:
                errs.append("反向对照失败：移走 cacert.pem 后未复现 FileNotFoundError/load_verify_locations（根因回归用例失效）")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    res["ok"] = not errs
    return res



def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--green-zip", default="", help="可选：校验绿色便携版 zip 内容与 bootstrap 模拟")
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
    repro = reproduce_old_getpip()
    report["root_cause_repro"] = repro
    if repro.get("available") and not repro.get("ok"):
        report["ok"] = False
    if a.green_zip:
        gr = verify_green_package(Path(a.green_zip))
        report["green_package"] = gr
        if not gr.get("ok"):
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
        print("说明:", report["note"])
        print("VERIFY_INSTALL_BATS_OK" if report["ok"] else "VERIFY_INSTALL_BATS_FAILED")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
