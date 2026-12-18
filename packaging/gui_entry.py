"""PyInstaller 入口：启动本地 Web 控制台（等价于 python -m replica.gui）。"""
import multiprocessing
import os
import sys

# windowed（console=False）模式下 stdout/stderr 可能为 None，先兜底避免 print 报错
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

from replica.gui.server import main  # noqa: E402

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
