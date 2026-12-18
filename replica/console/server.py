"""ReaDouLuo 本地控制台 HTTP 服务（stdlib，无第三方 Web 框架依赖）。

提供：
  GET  /                       控制台页面（静态资源在 replica/console/static/）
  GET  /api/license/status     授权状态（机器码、状态、到期日/剩余天数、功能位、窗口上限）
  POST /api/license/activate   粘贴授权码激活/续期（校验通过才写入，失败不覆盖旧授权）
  GET  /api/catalog            平台目录（首页/工具菜单的「平台目录」用）
  GET  /api/health             健康检查

启动：
  python -m replica.console.server [--host 127.0.0.1] [--port 8765] [--home DIR] [--open]
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

STATIC_DIR = (Path(__file__).resolve().parent / "static").resolve()
_MAX_BODY = 128 * 1024
_ACTIVATE_LOCK = threading.Lock()


def _catalog_payload() -> dict:
    from ..catalog import PLATFORM_CATALOG
    from ..platforms import PLATFORMS

    items = []
    for key, info in PLATFORM_CATALOG.items():
        items.append({
            "key": key,
            "name": info.get("name", key),
            "family": info.get("family", ""),
            "login": info.get("login", ""),
            "note": info.get("note", ""),
            "drivable": key in PLATFORMS,
            "confidence": (PLATFORMS.get(key) or {}).get("confidence", ""),
        })
    return {"count": len(items), "drivable_count": len(PLATFORMS), "platforms": items}


class ConsoleHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, handler_cls, quiet: bool = False):
        super().__init__(server_address, handler_cls)
        self.quiet = quiet
        self._catalog_cache = None

    def catalog(self) -> dict:
        if self._catalog_cache is None:
            self._catalog_cache = _catalog_payload()
        return self._catalog_cache


class ConsoleHandler(BaseHTTPRequestHandler):
    server_version = "ReaDouLuoConsole/1.0"
    protocol_version = "HTTP/1.1"

    # --- 基础工具 ---------------------------------------------------------
    def log_message(self, fmt, *args):  # noqa: A003
        if not getattr(self.server, "quiet", False):
            super().log_message(fmt, *args)

    def _send_bytes(self, data: bytes, content_type: str, status: int = 200,
                    cache: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if data and self.command != "HEAD":
            self.wfile.write(data)

    def _send_json(self, obj, status: int = 200) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(data, "application/json; charset=utf-8", status=status)

    def _send_error_json(self, status: int, message: str, detail: str = "") -> None:
        self._send_json({"error": message, "detail": detail}, status=status)

    def _serve_static(self, rel_path: str) -> None:
        try:
            target = (STATIC_DIR / rel_path).resolve()
            target.relative_to(STATIC_DIR)
        except (ValueError, OSError):
            self._send_error_json(403, "禁止访问")
            return
        if not target.is_file():
            self._send_error_json(404, "资源不存在")
            return
        data = target.read_bytes()
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif target.suffix == ".svg":
            ctype = "image/svg+xml"
        elif target.suffix == ".json":
            ctype = "application/json; charset=utf-8"
        self._send_bytes(data, ctype)

    # --- GET --------------------------------------------------------------
    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path in ("/", "/index.html"):
                self._serve_static("index.html")
                return
            if path.startswith("/static/"):
                self._serve_static(path[len("/static/"):])
                return
            if path == "/favicon.ico":
                self._send_bytes(b"", "image/x-icon", status=204)
                return
            if path == "/api/health":
                self._send_json({"ok": True, "name": "ReaDouLuo Console", "version": "1.0"})
                return
            if path == "/api/license/status":
                from ..licensing.license_store import build_license_status
                self._send_json(build_license_status())
                return
            if path == "/api/catalog":
                self._send_json(self.server.catalog())
                return
            self._send_error_json(404, "接口不存在")
        except Exception as e:  # 防止线程崩溃；给前端明确中文错误
            sys.stderr.write(f"[console] GET {path} 失败：{e!r}\n")
            self._send_error_json(500, "服务器内部错误", str(e))

    # --- POST -------------------------------------------------------------
    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path != "/api/license/activate":
                self._send_error_json(404, "接口不存在")
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > _MAX_BODY:
                self._send_error_json(400, "请求体为空或过大")
                return
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_error_json(400, "请求格式错误（需要 JSON）")
                return
            code = data.get("code", "")
            if not isinstance(code, str):
                self._send_error_json(400, "授权码参数类型错误")
                return

            from ..licensing.license_store import activate_license_code, build_license_status

            # 激活期间串行化，避免并发写入损坏 license.key / 水位线
            with _ACTIVATE_LOCK:
                result = activate_license_code(code)
                err = result.error
                activation = {
                    "ok": bool(result.ok),
                    "severity": err.severity.value if err else "ok",
                    "code": err.code if err else "",
                    "message": err.message if err else "激活成功",
                    "detail": err.detail if err else "",
                }
                status = build_license_status()
            self._send_json({"ok": bool(result.ok), "activation": activation, "status": status})
        except Exception as e:
            sys.stderr.write(f"[console] POST {path} 失败：{e!r}\n")
            self._send_error_json(500, "服务器内部错误", str(e))


def create_server(host: str = "127.0.0.1", port: int = 8765, quiet: bool = False) -> ConsoleHTTPServer:
    return ConsoleHTTPServer((host, port), ConsoleHandler, quiet=quiet)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m replica.console.server",
        description="ReaDouLuo 本地控制台（授权管理 GUI）",
    )
    ap.add_argument("--host", default="127.0.0.1", help="监听地址（默认仅本机 127.0.0.1）")
    ap.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765；0 表示自动分配）")
    ap.add_argument("--home", default=None,
                    help="用户数据目录（默认 Windows %%LOCALAPPDATA%%/ReaDouLuo 或 ~/.rea_douluo）")
    ap.add_argument("--open", action="store_true", help="启动后自动打开默认浏览器")
    ap.add_argument("--quiet", action="store_true", help="不打印每条请求日志")
    args = ap.parse_args(argv)

    if args.home:
        os.environ["REA_DOULUO_HOME"] = str(Path(args.home).expanduser().resolve())

    try:
        httpd = create_server(args.host, args.port, quiet=args.quiet)
    except OSError as e:
        print(f"[错误] 控制台启动失败：无法监听 {args.host}:{args.port}（{e}）", file=sys.stderr)
        print("       请换一个端口，例如：python -m replica.console.server --port 8766", file=sys.stderr)
        return 2

    host, port = httpd.server_address[0], httpd.server_address[1]
    url = f"http://{host}:{port}/"
    from ..licensing.state import _state_dir
    print(f"ReaDouLuo 控制台已启动：{url}")
    print(f"用户数据目录：{_state_dir()}")
    print("按 Ctrl+C 停止")

    if args.open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止控制台…")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
