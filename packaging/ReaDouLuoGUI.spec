# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir 打包配置（Windows / Linux 通用）。

用法（仓库根目录）：
  .venv\\Scripts\\python.exe -m PyInstaller --noconfirm --clean packaging\\ReaDouLuoGUI.spec
或直接双击 build.bat。

包含：replica 全部子模块、客户端静态页面、playwright（含 node driver）；
若仓库根存在 客户端/pic 与 客户端/config.json 则一并打入（可用 --exclude 客户端 自行外置）。
"""
import os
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

# Playwright 的 driver（node + package）与 cryptography（授权 Ed25519 验签）整体收集
for _pkg in ("playwright", "cryptography"):
    _d, _b, _h = collect_all(_pkg)
    datas += _d
    binaries += _b
    hiddenimports += _h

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
    [str(root / "packaging" / "gui_entry.py")],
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
    name="ReaDouLuo",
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
    name="ReaDouLuo",
)
