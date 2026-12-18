#!/usr/bin/env python3
"""离线引导 pip：把 wheels/pip-*.whl 解压到嵌入式 Python 的 site-packages。

替代旧版 get-pip.py（pip 20.3.4 在 Python 3.12 上会因缺少 distutils 失败）。
只依赖标准库 zipfile，适用于 Windows 嵌入式 Python 与 Linux 侧验证。

用法：
  python bootstrap_pip.py                 # 默认根目录=本脚本所在目录
  python bootstrap_pip.py <绿色版根目录>
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path


def find_pip_wheel(wheels_dir: Path):
    cands = sorted(wheels_dir.glob("pip-*.whl"))
    return cands[-1] if cands else None


def bootstrap(root: Path) -> int:
    root = root.resolve()
    site = root / "python" / "Lib" / "site-packages"
    wheels_dir = root / "wheels"
    wheel = find_pip_wheel(wheels_dir)
    if wheel is None:
        print(f"[bootstrap_pip] 未找到 {wheels_dir}\\pip-*.whl")
        return 1
    try:
        with zipfile.ZipFile(wheel) as z:
            names = set(z.namelist())
            if "pip/__init__.py" not in names:
                print(f"[bootstrap_pip] {wheel.name} 不是有效的 pip wheel")
                return 2
            site.mkdir(parents=True, exist_ok=True)
            z.extractall(site)
    except Exception as e:  # 压缩包损坏/被杀软拦截/磁盘权限
        print(f"[bootstrap_pip] 解压失败：{e}")
        return 3
    ok = (site / "pip" / "__init__.py").is_file()
    print(f"[bootstrap_pip] 已解压 {wheel.name} -> {site} ({'OK' if ok else 'FAIL'})")
    return 0 if ok else 4


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = Path(args[0]) if args else Path(__file__).resolve().parent
    return bootstrap(root)


if __name__ == "__main__":
    sys.exit(main())
