"""运行结果报告导出：把 summary.json / account_NN 汇总整理为 JSON 与 CSV（每步状态、耗时、截图路径）。

- 纯标准库；不含 token/链接（reason 等文本再做一次脱敏）；
- 单账号：读取 out_dir/summary.json 的 steps，截图目录为 out_dir/<step>/；
- 多账号：读取 out_dir/account_NN/summary.json 的 steps，截图目录为 out_dir/account_NN/<step>/；
- `write_reports(out_dir)` 自动写 report.json / report.csv（UTF-8-SIG，便于 Excel 打开）。
"""
from __future__ import annotations

import csv
import json
import re
import time
from pathlib import Path

from .status_text import status_counts_text, status_label

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
SECRET_RE = re.compile(r'((?:"?(?:token|access_token|refresh_token|sign|auth|password|pwd)"?\s*[:=]\s*"?))'
                       r'([^&\s"\'<>},]+)', re.I)
CSV_COLUMNS = ["account", "step", "label", "status", "ok", "elapsed_s", "reason",
               "screenshot_paths", "screenshot_count", "result_path", "status_text",
               "account_alias", "account_group",
               "spend_currency", "spend_total", "balance_before", "balance_after"]


def mask_secrets(text):
    return SECRET_RE.sub(r"\1<redacted>", str(text))


def _mask_obj(v):
    if isinstance(v, str):
        return mask_secrets(v)
    if isinstance(v, list):
        return [_mask_obj(x) for x in v]
    if isinstance(v, dict):
        return {k: _mask_obj(x) for k, x in v.items()}
    return v


def _load_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _scan_images(base_dir, step_id):
    d = Path(base_dir) / step_id if step_id else Path(base_dir)
    if not d.is_dir():
        return []
    out = []
    try:
        for p in sorted(d.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            try:
                rel = p.relative_to(Path(base_dir)).as_posix()
            except ValueError:
                continue
            out.append(rel)
    except OSError:
        return []
    return out


def _step_dir_base(out_dir, account):
    return Path(out_dir) / account if account else Path(out_dir)


def _make_row(out_dir, account, st):
    sid = str(st.get("id") or "")
    base = _step_dir_base(out_dir, account)
    shots = _scan_images(base, sid)
    if account:
        shots = [f"{account}/{s}" for s in shots]
    rel_dir = f"{account}/{sid}" if account else sid
    result_json = Path(out_dir) / rel_dir / "result.json"
    detail = _load_json(result_json) if result_json.is_file() else {}
    detail = detail if isinstance(detail, dict) else {}
    auc = (sid == "auction_buy") or (detail.get("currency") == "prestige")
    spend_currency = ""
    spend_total = ""
    if auc and detail:
        spend_currency = "威望"
        spend_total = detail.get("spend_total_prestige", detail.get("spend_total"))
    elif detail and sid in ("buy_challenge_times", "paid_revive", "buy_fatigue", "pay_pray"):
        spend_currency = "钻石"
        spend_total = detail.get("spend_total_diamonds", detail.get("spend_total"))
    return {
        "account": account,
        "step": sid,
        "label": mask_secrets(st.get("label") or sid),
        "status": str(st.get("status") or ("success" if st.get("ok") else "unknown")),
        "status_text": status_label(st.get("status") or ("success" if st.get("ok") else "unknown")),
        "ok": bool(st.get("ok")),
        "elapsed_s": st.get("elapsed_s"),
        "reason": mask_secrets(st.get("reason") or ""),
        "screenshots": shots,
        "screenshot_paths": ";".join(shots),
        "screenshot_count": len(shots),
        "result_path": (f"{rel_dir}/result.json" if result_json.is_file() else ""),
        "spend_currency": spend_currency,
        "spend_total": "" if spend_total is None else spend_total,
        "balance_before": "" if detail.get("balance_before") is None else detail.get("balance_before"),
        "balance_after": "" if detail.get("balance_after") is None else detail.get("balance_after"),
    }


def build_report(out_dir):
    """构造报告 dict（不修改磁盘）。"""
    out = Path(out_dir)
    root_summary = _load_json(out / "summary.json") or {}
    rows = []
    account_dirs = sorted([p for p in out.glob("account_*") if p.is_dir()]) if out.is_dir() else []
    multi = bool(root_summary.get("multi_account")) or bool(account_dirs)
    if multi:
        seen_accounts = set()
        for adir in account_dirs:
            asum = _load_json(adir / "summary.json")
            if asum is None:
                rows.append({
                    "account": adir.name, "step": "(account)", "label": "账号汇总",
                    "status": "missing_summary", "status_text": status_label("missing_summary"),
                    "ok": False, "elapsed_s": None,
                    "reason": "缺少账号汇总 summary.json", "screenshots": [],
                    "screenshot_paths": "", "screenshot_count": 0, "result_path": "",
                })
                continue
            seen_accounts.add(adir.name)
            steps = asum.get("steps") or []
            if not isinstance(steps, list) or not steps:
                acc_status = "success" if asum.get("ok") else "failed"
                rows.append({
                    "account": adir.name, "step": "(account)", "label": "账号汇总",
                    "status": acc_status, "status_text": status_label(acc_status),
                    "ok": bool(asum.get("ok")), "elapsed_s": asum.get("elapsed_s"),
                    "reason": mask_secrets(asum.get("reason") or "无步骤明细"),
                    "screenshots": [], "screenshot_paths": "", "screenshot_count": 0,
                    "result_path": "",
                })
                continue
            for st in steps:
                if isinstance(st, dict):
                    rows.append(_make_row(out, adir.name, st))
        for acc in (root_summary.get("accounts") or []):
            label = acc.get("label") if isinstance(acc, dict) else None
            if label and label not in seen_accounts and not (out / label / "summary.json").is_file():
                acc_status2 = "success" if acc.get("ok") else "failed"
                rows.append({
                    "account": label, "step": "(account)", "label": "账号汇总",
                    "status": acc_status2, "status_text": status_label(acc_status2),
                    "ok": bool(acc.get("ok")), "elapsed_s": acc.get("elapsed_s"),
                    "reason": mask_secrets(acc.get("reason") or "无步骤明细（账号级汇总）"),
                    "screenshots": [], "screenshot_paths": "", "screenshot_count": 0,
                    "result_path": "",
                })
    else:
        steps = root_summary.get("steps") or []
        if isinstance(steps, list) and not steps and root_summary:
            run_status = "success" if root_summary.get("ok") else "failed"
            rows.append({
                "account": "", "step": "(run)", "label": "运行汇总",
                "status": run_status, "status_text": status_label(run_status),
                "ok": bool(root_summary.get("ok")), "elapsed_s": root_summary.get("elapsed_s"),
                "reason": mask_secrets(root_summary.get("reason") or "无步骤明细"),
                "screenshots": [], "screenshot_paths": "", "screenshot_count": 0,
                "result_path": "",
            })
        else:
            for st in steps:
                if isinstance(st, dict):
                    rows.append(_make_row(out, "", st))
    acc_meta = {}
    for acc in (root_summary.get("accounts") or []):
        if isinstance(acc, dict) and acc.get("label"):
            acc_meta[acc["label"]] = acc
    for r in rows:
        meta = acc_meta.get(r.get("account") or "")
        r["account_alias"] = (meta or {}).get("alias") or ""
        r["account_group"] = (meta or {}).get("group") or ""
        if r.get("account") and not r.get("account_alias"):
            r["account_alias"] = r.get("account")
    keep_keys = ("ok", "dry_run", "multi_account", "maintenance", "steps_total", "steps_ok",
                 "steps_failed", "failed_ids", "steps_already_done", "already_done_ids",
                 "status_counts", "elapsed_s", "accounts_total", "accounts_ok", "accounts_failed",
                 "failed_accounts", "accounts", "selected", "reason", "spend_total_diamonds",
                 "spend_entries", "prestige_entries", "spend_total_prestige",
                 "steps_skipped", "steps_success", "parallel", "concurrency",
                 "concurrency_warning")
    summary_subset = {k: _mask_obj(root_summary[k]) for k in keep_keys if k in root_summary}
    if isinstance(summary_subset.get("status_counts"), dict):
        summary_subset["status_counts_text"] = status_counts_text(summary_subset["status_counts"])
    # 付费/钻石消费明细汇总（来自各步骤/根目录 spend_entries.json）
    spend_entries = []
    seen_spend = set()
    for sp in [out / "spend_entries.json"] + sorted(out.glob("account_*/spend_entries.json")):
        try:
            arr = json.loads(sp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            arr = []
        if isinstance(arr, list):
            for e in arr:
                if not isinstance(e, dict):
                    continue
                sig = json.dumps(e, ensure_ascii=False, sort_keys=True)
                if sig not in seen_spend:
                    seen_spend.add(sig)
                    spend_entries.append(e)
    if not spend_entries:
        spend_entries = list(root_summary.get("spend_entries") or [])
    spend_total = 0
    for e in spend_entries:
        try:
            spend_total += int(round(float(e.get("total") or 0)))
        except (TypeError, ValueError):
            pass
    if not spend_total:
        try:
            spend_total = int(root_summary.get("spend_total_diamonds") or 0)
        except (TypeError, ValueError):
            pass
    # 拍卖（威望）明细汇总：独立币种，不与钻石混算
    prestige_entries = []
    seen_p = set()
    for ap in [out / "auction_entries.json"] + sorted(out.glob("account_*/auction_entries.json")):
        try:
            arr = json.loads(ap.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            arr = []
        if isinstance(arr, list):
            for e in arr:
                if not isinstance(e, dict):
                    continue
                ee = dict(e)
                ee.setdefault("currency", "prestige")
                ee.setdefault("currency_label", "威望")
                sig = json.dumps(ee, ensure_ascii=False, sort_keys=True)
                if sig not in seen_p:
                    seen_p.add(sig)
                    prestige_entries.append(ee)
    if not prestige_entries:
        for e in list(root_summary.get("prestige_entries") or []):
            if isinstance(e, dict):
                ee = dict(e)
                ee.setdefault("currency", "prestige")
                ee.setdefault("currency_label", "威望")
                sig = json.dumps(ee, ensure_ascii=False, sort_keys=True)
                if sig not in seen_p:
                    seen_p.add(sig)
                    prestige_entries.append(ee)
    # 兼容曾写入 spend_entries 的旧拍卖条目：按 key/currency 拆出
    if not prestige_entries:
        from_old = [e for e in spend_entries if e.get("currency") == "prestige" or e.get("key") == "auction"]
        if from_old:
            prestige_entries = from_old
            spend_entries = [e for e in spend_entries if e not in from_old]
            spend_total = sum(int(round(float(e.get("total") or 0))) for e in spend_entries)
    prestige_total = 0
    for e in prestige_entries:
        try:
            prestige_total += int(round(float(e.get("total") or 0)))
        except (TypeError, ValueError):
            pass
    if not prestige_total:
        try:
            prestige_total = int(root_summary.get("spend_total_prestige") or 0)
        except (TypeError, ValueError):
            pass
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "out_dir": str(out),
        "dry_run": bool(root_summary.get("dry_run")),
        "multi_account": multi,
        "ok": bool(root_summary.get("ok")),
        "summary": summary_subset,
        "rows_total": len(rows),
        "screenshots_total": sum(r["screenshot_count"] for r in rows),
        "spend_entries": spend_entries,
        "spend_total_diamonds": spend_total,
        "prestige_entries": prestige_entries,
        "spend_total_prestige": prestige_total,
        "currencies": {"diamond": {"label": "钻石", "entries": len(spend_entries), "total": spend_total},
                       "prestige": {"label": "威望", "entries": len(prestige_entries),
                                    "total": prestige_total}},
        "rows": rows,
    }


def write_reports(out_dir):
    """生成并写入 report.json / report.csv；返回 {report_json, report_csv, rows_total}。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = build_report(out)
    jp = out / "report.json"
    cp = out / "report.csv"
    jp.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    with open(cp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in report["rows"]:
            row = {k: r.get(k, "") for k in CSV_COLUMNS}
            row["elapsed_s"] = "" if r.get("elapsed_s") is None else r.get("elapsed_s")
            row["ok"] = "true" if r.get("ok") else "false"
            w.writerow(row)
    return {"report_json": str(jp), "report_csv": str(cp), "rows_total": report["rows_total"]}


def self_test():
    import tempfile

    details = []
    ok = True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append(msg)
        else:
            ok = False
            details.append("FAIL: " + msg)

    with tempfile.TemporaryDirectory() as td:
        # 单账号
        d1 = Path(td) / "single"
        d1.mkdir()
        (d1 / "sign").mkdir()
        (d1 / "sign" / "01_a.png").write_bytes(b"x")
        (d1 / "mail").mkdir()
        (d1 / "mail" / "result.json").write_text("{}", encoding="utf-8")
        (d1 / "summary.json").write_text(json.dumps({
            "ok": False, "dry_run": False, "steps_total": 2, "steps_ok": 1, "steps_failed": 1,
            "failed_ids": ["mail"], "status_counts": {"success": 1, "failed": 1}, "elapsed_s": 3.5,
            "steps": [
                {"id": "sign", "label": "签到", "ok": True, "status": "success", "reason": "ok", "elapsed_s": 1.2},
                {"id": "mail", "label": "邮件", "ok": False, "status": "failed",
                 "reason": "token=SECRET failed", "elapsed_s": 2.3},
            ],
        }, ensure_ascii=False), encoding="utf-8")
        paths = write_reports(d1)
        rep = json.loads((d1 / "report.json").read_text(encoding="utf-8"))
        ctext = (d1 / "report.csv").read_text(encoding="utf-8-sig")
        check(Path(paths["report_json"]).is_file() and Path(paths["report_csv"]).is_file()
              and rep["rows_total"] == 2, "单账号生成 report.json/report.csv（2 步）")
        r_sign = next(r for r in rep["rows"] if r["step"] == "sign")
        r_mail = next(r for r in rep["rows"] if r["step"] == "mail")
        check(r_sign["screenshots"] == ["sign/01_a.png"] and r_sign["screenshot_paths"] == "sign/01_a.png"
              and r_sign["elapsed_s"] == 1.2 and r_sign["status"] == "success",
              "报告每步含状态/耗时/截图路径")
        check(r_mail["result_path"] == "mail/result.json" and "SECRET" not in r_mail["reason"]
              and "token=<redacted>" in r_mail["reason"],
              "报告记录 result.json 路径并脱敏 reason 中 token")
        check("account,step,label,status,ok,elapsed_s,reason,screenshot_paths" in ctext
              and "sign/01_a.png" in ctext and "SECRET" not in ctext,
              "CSV 含表头/截图路径且无 token 泄露")
        check(all(r.get("status_text") for r in rep["rows"])
              and r_sign.get("status_text") == "成功" and r_mail.get("status_text") == "失败"
              and "status_text" in ctext.splitlines()[0] and "成功" in ctext,
              "报告 JSON/CSV 含中文状态展示字段 status_text（成功/失败），内部英文 status 保留")

        # 多账号
        d2 = Path(td) / "multi"
        d2.mkdir()
        for i, status in enumerate(("success", "failed"), 1):
            ad = d2 / f"account_{i:02d}"
            (ad / "entry").mkdir(parents=True)
            (ad / "entry" / "shot.png").write_bytes(b"x")
            (ad / "summary.json").write_text(json.dumps({
                "ok": status == "success", "steps_total": 1, "steps_ok": int(status == "success"),
                "steps_failed": int(status != "success"), "elapsed_s": 5.0,
                "steps": [{"id": "entry", "label": "入口", "ok": status == "success",
                           "status": status, "reason": "", "elapsed_s": 5.0}],
            }, ensure_ascii=False), encoding="utf-8")
        (d2 / "summary.json").write_text(json.dumps({
            "ok": False, "multi_account": True, "accounts_total": 2, "accounts_ok": 1,
            "accounts_failed": 1, "steps_total": 2, "steps_ok": 1, "steps_failed": 1,
            "elapsed_s": 10.0, "accounts": [],
        }, ensure_ascii=False), encoding="utf-8")
        write_reports(d2)
        rep2 = json.loads((d2 / "report.json").read_text(encoding="utf-8"))
        check(rep2["multi_account"] and rep2["rows_total"] == 2
              and {r["account"] for r in rep2["rows"]} == {"account_01", "account_02"}
              and next(r for r in rep2["rows"] if r["account"] == "account_01")["screenshot_paths"]
              == "account_01/entry/shot.png",
              "多账号报告聚合各 account_NN 步骤与截图路径")
        # 空/缺失 summary 容错
        d3 = Path(td) / "empty"
        d3.mkdir()
        write_reports(d3)
        rep3 = json.loads((d3 / "report.json").read_text(encoding="utf-8"))
        check(rep3["rows"] == [] and rep3["rows_total"] == 0,
              "空运行目录生成空报告不报错")
    return ok, details
