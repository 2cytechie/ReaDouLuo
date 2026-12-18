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
]
binaries = []
hiddenimports = collect_submodules("replica")

# Playwright 的 driver（node + package）在包数据目录中，需要整体收集
for _pkg in ("playwright",):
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

a = Analysis(
    [str(root / "packaging" / "gui_entry.py")],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "IPython"],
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
