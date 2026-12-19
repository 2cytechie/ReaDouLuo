# -*- mode: python ; coding: utf-8 -*-
"""小瑞日常 原生桌面版 PyInstaller onedir 打包配置（Windows / Linux 通用）。

用法（仓库根目录）：
  .venv\\Scripts\\python.exe packaging\\build_desktop.py
  或双击 build_desktop.bat

产物（Windows）：dist\\小瑞日常\\小瑞日常.exe（onedir，windowed 无命令行窗口）
  - 内含 replica 全部模块、pywebview 及 Windows WebView2/WinForms 绑定、playwright driver、
    前端静态页与 客户端 模板/config（客户端优先读取 exe 同级外置目录）；
  - Windows WebView2 运行时本身由系统提供（Win10/11 通常自带）；spec 会收集
    WebView2Loader.dll / Microsoft.Web.WebView2.*.dll（若随包提供于 packaging/webview2 或 pywebview 包内）；
  - 缺失 WebView2 时程序不崩溃：中文提示 + 安装指引，并回退无浏览器界面的独立 app 窗口；
    若独立窗口也不可用则明确提示并退出，不回退系统浏览器。
"""
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

_spec_dir = Path(SPECPATH).resolve()
root = _spec_dir.parent if (_spec_dir.parent / "replica").is_dir() else _spec_dir

datas = [
    (str(root / "replica" / "gui" / "static"), "replica/gui/static"),
    # 授权校验内置吊销列表（只随发行包携带验证端与吊销列表，不含签发工具/私钥/台账）
    (str(root / "replica" / "data"), "replica/data"),
]
binaries = []
hiddenimports = collect_submodules("replica")

# pywebview（原生窗口）/ playwright / cryptography（授权 Ed25519 验签）；未安装时由 build_desktop.py 提示
for _pkg in ("webview", "clr_loader", "pythonnet", "playwright", "cryptography"):
    try:
        _d, _b, _h = collect_all(_pkg)
        datas += _d
        binaries += _b
        hiddenimports += _h
    except Exception as _e:
        print(f"[spec] 跳过收集 {_pkg}: {type(_e).__name__}: {_e}")

# 各平台 pywebview 后端（Windows 使用 edgechromium/winforms）
for _mod in (
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "webview.platforms.mshtml",
    "webview.platforms.cef",
    "webview.platforms.gtk",
    "webview.platforms.qt",
    "webview.platforms.cocoa",
):
    if _mod not in hiddenimports:
        hiddenimports.append(_mod)

# WebView2 loader / 绑定 dll：若随仓库 packaging/webview2 放置或 exe 同级存在则一并打入
for _dll in ("WebView2Loader.dll", "Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll"):
    for _base in (root / "packaging" / "webview2", root / "packaging", root):
        _p = _base / _dll
        if _p.is_file():
            binaries.append((str(_p), "."))
            break

# 客户端模板与 config（运行时优先读取 exe 同级外置 客户端/，其次内置）
_client = root / "客户端"
if _client.is_dir():
    datas.append((str(_client), "客户端"))
_links_example = root / "links.example.txt"
if _links_example.is_file():
    datas.append((str(_links_example), "."))
_offline_readme = root / "packaging" / "离线使用说明.txt"
if _offline_readme.is_file():
    datas.append((str(_offline_readme), "."))

# 发行包排除签发端（tools/、licensegen、私钥/台账等）；仅保留授权验证端
_FORBIDDEN_HINTS = (".pem", ".pem.enc", "license_ledger", "licensegen")


def _is_forbidden_data(src, dest):
    s = str(src).replace("\\", "/").lower() + "|" + str(dest).replace("\\", "/").lower()
    return any(h in s for h in _FORBIDDEN_HINTS) or "/tools/" in s or s.startswith("tools/")


datas = [x for x in datas if not _is_forbidden_data(*x)]
binaries = [x for x in binaries if not _is_forbidden_data(*x)]

a = Analysis(
    [str(root / "packaging" / "desktop_entry.py")],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "IPython", "tools", "licensegen", "tests"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="小瑞日常",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="小瑞日常",
)
