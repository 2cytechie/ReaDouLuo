"""PyInstaller 入口：小瑞日常 原生桌面版（windowed，双击直接起服务并开原生窗口）。

- 默认 `main([])`：窗口模式 auto = pywebview 原生窗口 → 不可用回退独立 app 窗口（无浏览器界面）；
  两者都不可用时给出明确中文提示并退出，不回退系统浏览器；
- windowed 模式无 stdout/stderr，启动日志写入 open_verify/desktop_shell.log（也供问题排查）；
- 关闭原生窗口后 server.main 停止本地服务并退出。
"""
import multiprocessing
import os
import sys
import traceback
from pathlib import Path


def _app_root():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _prepare_streams():
    root = _app_root()
    log_path = None
    fh = None
    for base in (root / "open_verify", Path(os.environ.get("TEMP", "") or root)):
        try:
            base.mkdir(parents=True, exist_ok=True)
            log_path = base / "desktop_shell.log"
            fh = open(log_path, "a", encoding="utf-8", buffering=1)
            break
        except OSError:
            log_path = None
            continue
    if log_path is not None:
        os.environ.setdefault("REPLICA_SHELL_LOG", str(log_path))
        if sys.stdout is None:
            sys.stdout = fh
        if sys.stderr is None:
            sys.stderr = fh
        if sys.stdout is not fh and sys.stderr is not fh:
            try:
                fh.close()
            except Exception:
                pass
    else:
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _show_error(text):
    try:
        if sys.platform.startswith("win"):
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, str(text), "小瑞日常", 0x10)
            return
    except Exception:
        pass
    try:
        print(text, file=sys.stderr)
    except Exception:
        pass


if __name__ == "__main__":
    _prepare_streams()
    multiprocessing.freeze_support()
    rc = 0
    try:
        from replica.gui.server import main  # noqa: E402
        rc = int(main([]) or 0)
    except SystemExit as e:
        rc = int(e.code or 0)
    except Exception as e:
        detail = traceback.format_exc()
        try:
            if hasattr(sys.stderr, "write"):
                sys.stderr.write(detail)
        except Exception:
            pass
        _show_error("小瑞日常启动失败：" + str(e) +
                    "\n\n若提示缺少 WebView2 运行时，请安装 Microsoft Edge WebView2 Runtime 后重试"
                    "（https://developer.microsoft.com/microsoft-edge/webview2/）。"
                    "\n程序不会改用系统浏览器打开。"
                    "\n详细日志见 open_verify\\desktop_shell.log")
        rc = 1
    sys.exit(rc)
