"""控制台「授权」GUI 自检（Playwright）。

覆盖四种状态：
  1. 未授权（首页引导 + 复制机器码 + 设置→授权页）
  2. 激活成功（多行分段粘贴自动去空格/连字符、即时刷新、无需重启）
  3. 粘贴错误码（中文错误提示、失败不覆盖旧授权）
  4. 到期提示（≤15 天时首页顶部提醒）

同时检查 1440×900 / 1366×768 两种视口无横向溢出、无 console error / 请求失败。
截图写入 docs/screenshots/gui-license/。

运行（需要 cryptography + playwright + chromium）：
  /tmp/licenv/bin/python tests/test_console_playwright.py
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "docs" / "screenshots" / "gui-license"
KEY_DIR = Path("/tmp/licdev")

RESULTS = []
SHOTS = []


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": bool(ok), "detail": detail})
    mark = "PASS" if ok else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not ok else ""))


def check(name: str, cond: bool, detail: str = "") -> None:
    record(name, cond, detail)
    if not cond:
        raise AssertionError(f"{name}: {detail}")


def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def http_json(url: str, data=None, timeout: float = 5.0):
    if data is None:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    req = urllib.request.Request(
        url, data=json.dumps(data).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def start_server(home: Path, port: int):
    env = os.environ.copy()
    env["REA_DOULUO_HOME"] = str(home)
    proc = subprocess.Popen(
        [sys.executable, "-m", "replica.console.server", "--port", str(port), "--quiet"],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 20
    while time.time() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate()
            raise RuntimeError(f"控制台启动失败（rc={proc.returncode}）：{out}\n{err}")
        try:
            st, _ = http_json(base + "/api/health", timeout=1)
            if st == 200:
                return proc, base
        except Exception:
            time.sleep(0.15)
    proc.terminate()
    raise RuntimeError("控制台启动超时")


def stop_server(proc) -> None:
    try:
        proc.terminate()
        proc.wait(timeout=6)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def issue_code(machine_code: str, work: Path, days: int = 365,
               features: str = "login,daily,multi", max_windows: int = 3) -> str:
    ledger = work / "ledger.json"
    rev = work / "revocation.bin"
    cmd = [
        sys.executable, str(ROOT / "tools" / "licensegen.py"), "issue",
        "--machine", machine_code,
        "--key-dir", str(KEY_DIR),
        "--days", str(days),
        "--features", features,
        "--max-windows", str(max_windows),
        "--note", "console-selftest",
        "--ledger", str(ledger),
        "--revocation", str(rev),
        "--kid", "1",
    ]
    r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"licensegen issue 失败 rc={r.returncode}: {r.stderr[-800:]}")
    for line in r.stdout.splitlines():
        if "单行粘贴" in line:
            return line.split("：", 1)[1].strip()
    raise RuntimeError(f"未找到授权码输出：{r.stdout[-500:]}")


def make_messy_multiline(code: str) -> str:
    """模拟用户从聊天窗口/文档复制来的多行、带空格、带连字符的授权码。"""
    body = code[len("RDLC1-"):] if code.startswith("RDLC1-") else code
    groups = body.split("-")
    lines = []
    for i in range(0, len(groups), 8):
        lines.append("-".join(groups[i:i + 8]))
    lines[0] = "RDLC1-" + lines[0]
    return "\n".join("  " + ln.replace("-", " - ") + "  " for ln in lines) + "\n"


def tamper_code(code: str) -> str:
    """改掉 payload 里的一个字符（CRC 必然不匹配）。"""
    chars = list(code)
    for i in range(20, len(chars)):
        if chars[i] != "-":
            chars[i] = "0" if chars[i] != "0" else "1"
            break
    return "".join(chars)


def overflow_metrics(page) -> dict:
    return page.evaluate("""() => ({
        innerWidth: window.innerWidth,
        clientWidth: document.documentElement.clientWidth,
        docScrollWidth: document.documentElement.scrollWidth,
        bodyScrollWidth: document.body.scrollWidth,
    })""")


def check_no_overflow(page, label: str) -> None:
    m = overflow_metrics(page)
    ok = (m["docScrollWidth"] <= m["innerWidth"] and m["bodyScrollWidth"] <= m["innerWidth"])
    check(f"{label} 无横向溢出",
          ok, f"metrics={m}")


def attach_error_collectors(page):
    state = {"console": [], "pageerror": [], "requestfailed": [], "bad": []}
    page.on("console", lambda msg: state["console"].append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: state["pageerror"].append(str(exc)))
    page.on("requestfailed", lambda req: state["requestfailed"].append(f"{req.method} {req.url} {req.failure}"))
    page.on("response", lambda res: state["bad"].append(f"{res.status} {res.url}") if res.status >= 400 else None)
    return state


def check_browser_clean(state: dict, label: str) -> None:
    detail = json.dumps(state, ensure_ascii=False)
    check(f"{label} 无 console error / 页面异常 / 失败请求",
          not state["console"] and not state["pageerror"]
          and not state["requestfailed"] and not state["bad"], detail)


def shot(page, name: str, full_page: bool = False) -> None:
    path = OUT_DIR / name
    page.screenshot(path=str(path), full_page=full_page)
    SHOTS.append(str(path))


def wait_toast_hidden(page) -> None:
    try:
        page.wait_for_selector('[data-testid="toast"].hidden', timeout=4000)
    except Exception:
        pass


def reset_modal_scroll(page) -> None:
    page.evaluate("""() => {
        const b = document.querySelector('#settings-modal .modal-body');
        if (b) b.scrollTop = 0;
    }""")


def paste_into_textarea(page, text: str) -> None:
    page.evaluate("(t) => navigator.clipboard.writeText(t)", text)
    textarea = page.locator('[data-testid="license-code-input"]')
    textarea.click()
    page.keyboard.press("Control+V")
    page.wait_for_timeout(120)


def main() -> int:
    if not (KEY_DIR / "licensegen_priv.pem").exists():
        print(f"[错误] 未找到开发密钥 {KEY_DIR / 'licensegen_priv.pem'}，无法签发测试授权码。")
        return 2
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("[错误] 当前 Python 缺少 playwright，请用 /tmp/licenv/bin/python 运行本脚本。")
        return 2

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="rdconsole_pw_"))
    procs = []

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)

            # ============================================================
            # 场景 1：未授权 → 激活成功 → 粘贴错误码
            # ============================================================
            print("\n=== 场景 1：未授权 / 激活成功 / 粘贴错误码 ===")
            home1 = tmp / "home1"
            work1 = tmp / "work1"
            home1.mkdir()
            work1.mkdir()
            port1 = free_port()
            proc1, base1 = start_server(home1, port1)
            procs.append(proc1)

            context = browser.new_context(
                viewport={"width": 1440, "height": 900},
                permissions=["clipboard-read", "clipboard-write"],
            )
            page = context.new_page()
            errs = attach_error_collectors(page)
            page.goto(base1 + "/", wait_until="networkidle")

            # ---- 1a. 未授权 ----
            page.wait_for_selector('[data-testid="unlicensed-guide"]')
            guide_text = page.inner_text('[data-testid="unlicensed-guide"]')
            check("未授权首页显示明确引导（复制机器码 → 联系签发 → 去激活）",
                  "复制本机机器码" in guide_text and "发给签发方" in guide_text
                  and "去激活" in guide_text)
            check("未授权顶部状态徽标显示未授权",
                  page.get_attribute('[data-testid="topbar-license-chip"]', "data-status") == "unlicensed")
            check("未授权统计卡显示未授权",
                  "未授权" in page.inner_text('[data-testid="stat-status-badge"]'))

            status1 = http_json(base1 + "/api/license/status")[1]
            mc1 = status1["machine_code"]
            check("首页机器码与本机机器码一致",
                  page.inner_text('[data-testid="machine-code-home"]').strip() == mc1, mc1)

            # 复制机器码
            page.click('[data-testid="copy-machine-code-home"]')
            page.wait_for_selector('[data-testid="toast"]:not(.hidden)')
            clip = page.evaluate("() => navigator.clipboard.readText()")
            check("未授权首页可一键复制机器码", clip.strip() == mc1, f"clipboard={clip!r}")
            check("复制后出现中文提示",
                  "已复制" in page.inner_text('[data-testid="toast"]'))
            wait_toast_hidden(page)

            # 1440 / 1366 溢出检查 + 截图
            page.set_viewport_size({"width": 1440, "height": 900})
            page.wait_for_timeout(120)
            check_no_overflow(page, "未授权首页 1440")
            shot(page, "01-unlicensed-home-1440.png", full_page=True)
            page.set_viewport_size({"width": 1366, "height": 768})
            page.wait_for_timeout(120)
            check_no_overflow(page, "未授权首页 1366")
            shot(page, "01-unlicensed-home-1366.png", full_page=True)

            # 工具菜单 → 授权管理
            page.set_viewport_size({"width": 1440, "height": 900})
            page.click('[data-testid="tool-menu-button"]')
            page.wait_for_selector('[data-testid="tool-menu"]:not(.hidden)')
            page.click('[data-testid="menu-license"]')
            page.wait_for_selector('[data-testid="panel-license"]:not(.hidden)')
            check("工具菜单可打开设置弹窗的「授权」页", page.is_visible('[data-testid="panel-license"]'))
            check("授权页显示未授权状态",
                  page.inner_text('[data-testid="license-status-badge"]').strip() == "未授权")
            check("授权页机器码与首页一致",
                  page.inner_text('[data-testid="machine-code-license"]').strip() == mc1)
            reset_modal_scroll(page)
            check_no_overflow(page, "未授权授权页 1440")
            shot(page, "01b-unlicensed-license-tab-1440.png")
            page.set_viewport_size({"width": 1366, "height": 768})
            page.wait_for_timeout(120)
            check_no_overflow(page, "未授权授权页 1366")

            # 设置弹窗标签切换：通用 / 关于 / 授权
            page.click('[data-testid="tab-general"]')
            check("设置弹窗「通用」标签可切换",
                  page.is_visible('[data-testid="panel-general"]') and not page.is_visible('[data-testid="panel-license"]'))
            page.click('[data-testid="tab-about"]')
            check("设置弹窗「关于」标签可切换", page.is_visible('[data-testid="panel-about"]'))
            page.click('[data-testid="tab-license"]')
            check("设置弹窗切回「授权」标签", page.is_visible('[data-testid="panel-license"]'))
            page.click('[data-testid="modal-close"]')

            # ---- 1b. 激活成功 ----
            page.set_viewport_size({"width": 1440, "height": 900})
            code_ok = issue_code(mc1, work1, days=365)
            messy = make_messy_multiline(code_ok)
            check("测试用多行分段授权码包含换行/空格/连字符",
                  "\n" in messy and " - " in messy)
            page.click('[data-testid="topbar-license-chip"]')
            page.wait_for_selector('[data-testid="panel-license"]:not(.hidden)')

            # 真实粘贴（Ctrl+V）验证自动去空格/连字符
            paste_into_textarea(page, messy)
            ta_val = page.input_value('[data-testid="license-code-input"]')
            check("多行分段粘贴后自动整理为规范分组（无多余空格）",
                  "\n" in ta_val and " - " not in ta_val and "--" not in ta_val, repr(ta_val[:80]))
            count_txt = page.inner_text('[data-testid="code-count"]')
            check("粘贴后字符计数识别为 160 / 160", "160 / 160" in count_txt, count_txt)

            page.evaluate("() => { window.__rdTestMarker = 42; }")
            page.click('[data-testid="activate-button"]')
            page.wait_for_selector('[data-testid="activation-message"][data-kind="success"]', timeout=10000)
            msg = page.inner_text('[data-testid="activation-message"]')
            check("激活成功提示为中文且包含版本/到期信息",
                  "激活成功" in msg and "专业版" in msg and "到期" in msg, msg)
            check("激活成功后状态即时变为有效（无需重启）",
                  page.get_attribute('[data-testid="license-status-badge"]', "data-status") == "valid"
                  and "有效" in page.inner_text('[data-testid="license-status-badge"]'))
            check("激活后页面未重载（即时刷新）",
                  page.evaluate("() => window.__rdTestMarker") == 42)
            check("激活后到期日与剩余天数已显示",
                  "剩余 365 天" in page.inner_text('[data-testid="lic-detail-remaining"]'),
                  page.inner_text('[data-testid="lic-detail-remaining"]'))
            check("激活后功能位与窗口上限已显示",
                  "上号器登录" in page.inner_text('[data-testid="lic-detail-flags"]')
                  and page.inner_text('[data-testid="lic-detail-windows"]').strip() == "3")
            check("激活后顶栏徽标变为已授权",
                  page.get_attribute('[data-testid="topbar-license-chip"]', "data-status") == "valid"
                  and "专业版" in page.inner_text('[data-testid="topbar-license-chip"]'))

            wait_toast_hidden(page)
            reset_modal_scroll(page)
            check_no_overflow(page, "激活成功授权页 1440")
            shot(page, "02-activated-license-1440.png")
            page.set_viewport_size({"width": 1366, "height": 768})
            page.wait_for_timeout(120)
            reset_modal_scroll(page)
            check_no_overflow(page, "激活成功授权页 1366")
            # 1366 宽度截图用更高的视口，完整展示弹窗内容
            page.set_viewport_size({"width": 1366, "height": 900})
            page.wait_for_timeout(100)
            reset_modal_scroll(page)
            shot(page, "02-activated-license-1366.png")

            # 关闭弹窗：已授权首页不打扰（无提醒横幅）
            page.click('[data-testid="modal-close"]')
            page.set_viewport_size({"width": 1440, "height": 900})
            page.wait_for_timeout(120)
            check("已授权首页无打扰横幅",
                  page.evaluate("""() => {
                    const slot = document.querySelector('#home-alert');
                    return slot.classList.contains('hidden') || slot.children.length === 0;
                  }"""))
            check("已授权首页统计卡显示有效",
                  "有效" in page.inner_text('[data-testid="stat-status-badge"]'))
            check("已授权功能模块徽标变为可用",
                  "可用" in page.inner_text('[data-feature-badge="login"]')
                  and "可用" in page.inner_text('[data-feature-badge="daily"]'))
            check_no_overflow(page, "已授权首页 1440")
            shot(page, "02b-activated-home-1440.png", full_page=True)

            # 平台目录弹窗
            page.click('[data-testid="tool-menu-button"]')
            page.click('[data-testid="menu-catalog"]')
            page.wait_for_selector('#catalog-body table tbody tr')
            rows = page.locator('#catalog-body table tbody tr').count()
            check("工具菜单的平台目录可加载平台列表", rows >= 10, f"rows={rows}")
            check_no_overflow(page, "平台目录弹窗 1440")
            page.click('[data-testid="catalog-close"]')

            # ---- 1c. 粘贴错误码 ----
            code_bad = tamper_code(code_ok)
            page.click('[data-testid="side-open-license"]')
            page.wait_for_selector('[data-testid="panel-license"]:not(.hidden)')
            page.click('#clear-code')
            paste_into_textarea(page, make_messy_multiline(code_bad))
            check("错误码粘贴后同样识别 160 字符",
                  "160 / 160" in page.inner_text('[data-testid="code-count"]'))
            page.click('[data-testid="activate-button"]')
            page.wait_for_selector('[data-testid="activation-message"][data-kind="error"]', timeout=10000)
            err_msg = page.inner_text('[data-testid="activation-message"]')
            check("错误授权码显示中文错误提示",
                  "激活失败" in err_msg and ("校验位" in err_msg or "签名" in err_msg or "授权码" in err_msg),
                  err_msg)
            check("激活失败不覆盖旧授权（状态仍为有效）",
                  page.get_attribute('[data-testid="license-status-badge"]', "data-status") == "valid")
            status_after_bad = http_json(base1 + "/api/license/status")[1]
            check("服务端状态在错误激活后仍为有效", status_after_bad.get("status") == "valid",
                  str(status_after_bad.get("status")))

            wait_toast_hidden(page)
            reset_modal_scroll(page)
            check_no_overflow(page, "错误码授权页 1440")
            shot(page, "03-error-code-1440.png")
            page.set_viewport_size({"width": 1366, "height": 768})
            page.wait_for_timeout(120)
            reset_modal_scroll(page)
            check_no_overflow(page, "错误码授权页 1366")
            page.set_viewport_size({"width": 1366, "height": 900})
            page.wait_for_timeout(100)
            reset_modal_scroll(page)
            shot(page, "03-error-code-1366.png")
            page.set_viewport_size({"width": 1440, "height": 900})
            page.wait_for_timeout(80)

            # 清空输入
            page.click('#clear-code')
            check("清空按钮可清空授权码输入框", page.input_value('[data-testid="license-code-input"]') == "")

            check_browser_clean(errs, "场景 1（未授权/激活成功/错误码）")
            context.close()
            stop_server(proc1)
            procs.remove(proc1)

            # ============================================================
            # 场景 2：快到期（≤15 天）首页顶部提醒
            # ============================================================
            print("\n=== 场景 2：快到期提醒（≤15 天）===")
            home2 = tmp / "home2"
            work2 = tmp / "work2"
            home2.mkdir()
            work2.mkdir()
            port2 = free_port()
            proc2, base2 = start_server(home2, port2)
            procs.append(proc2)

            context2 = browser.new_context(
                viewport={"width": 1440, "height": 900},
                permissions=["clipboard-read", "clipboard-write"],
            )
            page2 = context2.new_page()
            errs2 = attach_error_collectors(page2)
            page2.goto(base2 + "/", wait_until="networkidle")
            page2.wait_for_selector('[data-testid="unlicensed-guide"]')

            mc2 = http_json(base2 + "/api/license/status")[1]["machine_code"]
            code_exp = issue_code(mc2, work2, days=5)
            page2.click('[data-testid="open-license-tab"]')
            page2.wait_for_selector('[data-testid="panel-license"]:not(.hidden)')
            page2.fill('[data-testid="license-code-input"]', make_messy_multiline(code_exp))
            page2.click('[data-testid="activate-button"]')
            page2.wait_for_selector('[data-testid="activation-message"][data-kind="success"]', timeout=10000)
            check("快到期授权码激活成功", "激活成功" in page2.inner_text('[data-testid="activation-message"]'))
            check("授权页状态显示「将到期」",
                  page2.get_attribute('[data-testid="license-status-badge"]', "data-status") == "expiring"
                  and "将到期" in page2.inner_text('[data-testid="license-status-badge"]'))
            check("授权页剩余天数显示 5 天",
                  "剩余 5 天" in page2.inner_text('[data-testid="lic-detail-remaining"]'))
            wait_toast_hidden(page2)
            page2.click('[data-testid="modal-close"]')

            page2.wait_for_selector('[data-testid="expiry-banner"]')
            banner = page2.inner_text('[data-testid="expiry-banner"]')
            check("首页顶部显示到期提醒（≤15 天）",
                  "授权即将到期" in banner and "5 天后到期" in banner, banner)
            check("将到期时顶栏徽标为提醒态",
                  page2.get_attribute('[data-testid="topbar-license-chip"]', "data-status") == "expiring")
            check("将到期时统计卡显示将到期",
                  "将到期" in page2.inner_text('[data-testid="stat-status-badge"]'))
            check_no_overflow(page2, "到期提醒首页 1440")
            shot(page2, "04-expiring-home-1440.png", full_page=True)
            page2.set_viewport_size({"width": 1366, "height": 768})
            page2.wait_for_timeout(120)
            check_no_overflow(page2, "到期提醒首页 1366")
            shot(page2, "04-expiring-home-1366.png", full_page=True)

            # 从提醒横幅进入授权页
            page2.click('[data-testid="expiry-view-license"]')
            page2.wait_for_selector('[data-testid="panel-license"]:not(.hidden)')
            check("到期提醒可跳转到授权页", page2.is_visible('[data-testid="panel-license"]'))
            reset_modal_scroll(page2)
            check_no_overflow(page2, "到期提醒授权页 1366")
            page2.set_viewport_size({"width": 1440, "height": 900})
            page2.wait_for_timeout(100)
            reset_modal_scroll(page2)
            shot(page2, "04b-expiring-license-1440.png")

            check_browser_clean(errs2, "场景 2（到期提醒）")
            context2.close()
            stop_server(proc2)
            procs.remove(proc2)

            browser.close()

        # 汇总
        print("\n" + "=" * 60)
        failed = [r for r in RESULTS if not r["ok"]]
        print(f"检查项：{len(RESULTS)} 项，通过 {len(RESULTS) - len(failed)}，失败 {len(failed)}")
        print(f"截图（{len(SHOTS)} 张）：")
        for s in SHOTS:
            print("  " + s)
        report = {
            "ok": not failed,
            "total": len(RESULTS),
            "passed": len(RESULTS) - len(failed),
            "failed": len(failed),
            "results": RESULTS,
            "screenshots": SHOTS,
        }
        (OUT_DIR / "verification-report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("=" * 60)
        return 1 if failed else 0
    finally:
        for p in procs:
            stop_server(p)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
