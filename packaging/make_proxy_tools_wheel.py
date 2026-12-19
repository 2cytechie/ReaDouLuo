#!/usr/bin/env python3
"""把 PyPI 上只有 sdist 的 proxy_tools 0.1.0 打成纯 Python wheel（Windows 构建脚本使用，无第三方依赖）。

用法：python packaging/make_proxy_tools_wheel.py <proxy_tools-0.1.0.tar.gz> <输出.whl>
"""
import base64, hashlib, io, sys, tarfile, zipfile
from pathlib import Path


def main():
    if len(sys.argv) != 3:
        print("用法: make_proxy_tools_wheel.py <sdist.tar.gz> <out.whl>")
        return 2
    src = Path(sys.argv[1])
    out = Path(sys.argv[2])
    with tarfile.open(src, "r:gz") as tf:
        members = {m.name.split("/", 1)[-1]: m for m in tf.getmembers() if m.isfile()}
        init_key = next((k for k in members if k.endswith("proxy_tools/__init__.py")), None)
        if not init_key:
            print("[make_proxy_tools_wheel] 找不到 proxy_tools/__init__.py")
            return 1
        init_data = tf.extractfile(members[init_key]).read()
    name, version = "proxy_tools", "0.1.0"
    files = {
        "proxy_tools/__init__.py": init_data,
        f"{name}-{version}.dist-info/METADATA": (
            "Metadata-Version: 2.1\n"
            f"Name: {name}\nVersion: {version}\nSummary: Proxy Implementation\n"
            "Home-page: http://github.com/jtushman/proxy_tools\n"
            "Author: Jonathan Tushman\nAuthor-email: jonathan@zefr.com\nLicense: MIT\n"
            "Requires-Python: >=3.6\n"
        ).encode("utf-8"),
        f"{name}-{version}.dist-info/WHEEL": (
            "Wheel-Version: 1.0\nGenerator: ReaDouLuo proxy_tools wheel builder\n"
            "Root-Is-Purelib: true\nTag: py3-none-any\n"
        ).encode("utf-8"),
        f"{name}-{version}.dist-info/top_level.txt": b"proxy_tools\n",
    }
    rec = []
    for n, data in files.items():
        d = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        rec.append(f"{n},sha256={d},{len(data)}")
    rec.append(f"{name}-{version}.dist-info/RECORD,,")
    files[f"{name}-{version}.dist-info/RECORD"] = ("\n".join(rec) + "\n").encode("utf-8")
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in files.items():
            z.writestr(n, data)
    print(f"[make_proxy_tools_wheel] 已生成 {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
