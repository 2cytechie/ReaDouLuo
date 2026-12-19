"""本机 CDP（Chrome/Edge --remote-debugging-port）探测与求值工具（标准库 + Playwright）。"""
from __future__ import annotations

import asyncio
import json
import re
import socket
import subprocess
import sys
import urllib.request
from urllib.parse import urlsplit

PORT_MIN, PORT_MAX = 9222, 9460


def _listen_ports_linux():
    ports = set()
    for fn in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = open(fn, encoding="utf-8", errors="ignore").read().splitlines()[1:]
        except OSError:
            continue
        for ln in lines:
            parts = ln.split()
            if len(parts) < 4 or parts[3] != "0A":  # LISTEN
                continue
            try:
                port = int(parts[1].split(":")[-1], 16)
            except ValueError:
                continue
            if PORT_MIN <= port <= PORT_MAX:
                ports.add(port)
    return sorted(ports)


def parse_ports_from_netstat(text):
    """解析 netstat -ano 输出中的 9222~9460 LISTENING 端口与 PID。"""
    out = {}
    for line in str(text or "").splitlines():
        if "LISTEN" not in line.upper():
            continue
        m = re.search(r"(?:127\.0\.0\.1|0\.0\.0\.0|\[::1?\]|\[::\]|localhost):(\d+)\s+\S+\s+LISTENING\s+(\d+)",
                      line, re.I)
        if not m:
            parts = line.split()
            port = None
            pid = None
            for i, p in enumerate(parts):
                mm = re.match(r"^(?:127\.0\.0\.1|0\.0\.0\.0|\[::1?\]|\[::\]):(\d+)$", p)
                if mm:
                    port = int(mm.group(1))
                if p.isdigit() and i == len(parts) - 1:
                    pid = int(p)
            if port and PORT_MIN <= port <= PORT_MAX:
                out[port] = pid or 0
            continue
        port, pid = int(m.group(1)), int(m.group(2))
        if PORT_MIN <= port <= PORT_MAX:
            out[port] = pid
    return out


def parse_ports_from_ss(text):
    out = {}
    for line in str(text or "").splitlines():
        if "LISTEN" not in line.upper():
            continue
        m = re.search(r"(?:127\.0\.0\.1|0\.0\.0\.0|\*|\[::1?\]|\[::\]):(\d+)", line)
        pid_m = re.search(r"pid=(\d+)", line)
        if m:
            port = int(m.group(1))
            if PORT_MIN <= port <= PORT_MAX:
                out[port] = int(pid_m.group(1)) if pid_m else 0
    return out


def listening_ports():
    """返回本机 9222~9460 监听端口列表（Linux /proc；Windows netstat；macOS lsof）。"""
    if sys.platform.startswith("linux"):
        try:
            from pathlib import Path as _P
            if _P("/proc/net/tcp").is_file():
                return _listen_ports_linux()
        except Exception:
            pass
    try:
        if sys.platform.startswith("win"):
            out = subprocess.check_output(["netstat", "-ano"], text=True, errors="ignore",
                                          timeout=6)
            return sorted(parse_ports_from_netstat(out).keys())
        for cmd in (["ss", "-ltnp"], ["netstat", "-ltnp"]):
            try:
                out = subprocess.check_output(cmd, text=True, errors="ignore", timeout=6)
                ports = parse_ports_from_ss(out)
                if ports:
                    return sorted(ports.keys())
            except Exception:
                continue
    except Exception:
        pass
    return _listen_ports_linux()


def http_json(port, path="/json/list", timeout=1.2):
    url = f"http://127.0.0.1:{int(port)}{path}"
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def mask_url(url):
    try:
        sp = urlsplit(str(url or ""))
        host = sp.netloc.split("@")[-1]
        return f"{sp.scheme}://{host}{sp.path}" + ("?***" if sp.query else "")
    except Exception:
        return ""


def port_pages(port, timeout=1.2):
    """返回端口下 type=page 的页面（过滤 about/chrome 内部页）。"""
    try:
        items = http_json(port, "/json/list", timeout=timeout)
    except Exception:
        return []
    pages = []
    for it in items if isinstance(items, list) else []:
        if it.get("type") != "page":
            continue
        url = str(it.get("url") or "")
        if url.startswith(("about:", "chrome://", "chrome-extension://", "devtools://", "edge://")):
            continue
        try:
            host = (urlsplit(url).hostname or "").lower()
        except Exception:
            host = ""
        # 排除本地控制台/同步器自身（含 8760/8781 等），只保留游戏页面
        if host in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
            continue
        pages.append(it)
    return pages


def scan_game_pages(timeout=1.0):
    """扫描所有已知监听端口及正在运行的浏览器 CDP 端口。"""
    ports = set(listening_ports())
    # 兜底：快速探测范围内常见端口（仅在未发现监听端口时）
    if not ports:
        for p in range(PORT_MIN, PORT_MIN + 60):
            try:
                s = socket.create_connection(("127.0.0.1", p), timeout=0.03)
                s.close()
                ports.add(p)
            except Exception:
                pass
    out = []
    for port in sorted(ports):
        try:
            ver = http_json(port, "/json/version", timeout=timeout)
            browser = str(ver.get("Browser") or "")
        except Exception:
            continue
        pages = port_pages(port, timeout=timeout)
        if not pages:
            continue
        pg = pages[0]
        out.append({
            "port": port,
            "pid": 0,
            "browser": browser,
            "title": str(pg.get("title") or ""),
            "url_masked": mask_url(pg.get("url")),
            "page_type": "game",
        })
    return out


def _pick_page(pages):
    return pages[0] if pages else None


async def _eval_async(port, expr, timeout_ms=20000):
    from playwright.async_api import async_playwright
    pw = await async_playwright().start()
    browser = None
    try:
        browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{int(port)}", timeout=timeout_ms)
        page = None
        for ctx in browser.contexts:
            for pg in ctx.pages:
                try:
                    u = pg.url or ""
                except Exception:
                    u = ""
                if u.startswith(("http://", "https://")):
                    page = pg
                    break
            if page is not None:
                break
        if page is None:
            raise RuntimeError("未找到游戏页面")
        return await page.evaluate(expr)
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        try:
            await pw.stop()
        except Exception:
            pass


def eval_port(port, expr, timeout_ms=20000):
    """在指定 CDP 端口游戏页面求值（新连接，结束后仅断开不关闭游戏窗口）。"""
    return asyncio.run(_eval_async(port, expr, timeout_ms=timeout_ms))


def eval_port_json(port, expr, timeout_ms=20000):
    raw = eval_port(port, expr, timeout_ms=timeout_ms)
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:
            return {"ok": False, "err": "无效 JSON: " + raw[:120]}
    return raw if isinstance(raw, dict) else {"ok": False, "err": "返回类型异常"}
