"""同步器轻量模式启动器：pywebview + Windows WebView2（约 80MB/窗口）。

用法（由 window_sync 在子进程中调用）：
  python -m replica.pywebview_launcher <url> <title> <width> <height> [x] [y]
若当前环境没有 pywebview/WebView2，本模块直接返回非 0 退出码，由调用方降级到 Edge/Chrome。
"""
from __future__ import annotations

import sys


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 4:
        print("usage: pywebview_launcher <url> <title> <width> <height> [x] [y]")
        return 2
    url, title, w, h = args[0], args[1], int(args[2]), int(args[3])
    x = int(args[4]) if len(args) > 4 else 0
    y = int(args[5]) if len(args) > 5 else 0
    try:
        import webview  # type: ignore
    except Exception as e:
        print(f"pywebview unavailable: {e}", file=sys.stderr)
        return 3
    try:
        webview.create_window(title=title, url=url, width=w, height=h, x=x, y=y,
                              resizable=True)
        webview.start(gui="edgechromium" if sys.platform.startswith("win") else None)
        return 0
    except Exception as e:
        print(f"pywebview start failed: {e}", file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
