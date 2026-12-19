"""物品统计（原版 item_statistics + guard 5 Sheet 增强）。

采集真实游戏页面数据（只统计可赠送物品：present=1 且 canGive=1；魂核/中枢/背包+仓库），
输出 物品统计.json 与 物品统计.xlsx（5 Sheet：魂核统计/中枢统计/背包统计/物品总统计/区服总统计）。
没有已打开的游戏窗口时如实返回空结果，不生成任何占位假数据。
实机校准（2026-12-20，pid=7 唐门18709服）：`item_stats_collect.js` 直接执行成功，返回
server/name/vip/uid/diamond/roles/power/prestigeDragonBone/prestigeMifa/giftCount/items
等字段；items 含中枢(cat=1, 1 项)与可赠送(cat=90, 按种类去重 9 项)，giftCount=9；
KeelModel.ins.bagData / WarehouseModel.ins.warehouseData / WuHunRealControl.ins.model._hunheBagData /
SeasonShopModel.ins.m_coinItem / CrossServerTransactionControl.ins._$get_model().getBagData()
路径均存在且可读。实例级赠送扫描 `GIFT_JS_SCAN_ALL` 返回 66 条（同一物品多实例）。
"""
from __future__ import annotations

import json
import re
import time
import zipfile
import xml.sax.saxutils as saxutils
from pathlib import Path

from . import cdp

SHEETS = ["魂核统计", "中枢统计", "背包统计", "物品总统计", "区服总统计"]
_STAGE_NAMES = ("魂师", "大魂师", "魂尊", "魂王", "魂帝", "魂圣", "魂斗罗", "封号斗罗")
_W_BASE = {"A": 16, "B": 12, "C": 6, "D": 10, "E": 10, "F": 10, "G": 10, "H": 10,
           "I": 12, "J": 14, "K": 14, "L": 14}
_W_ITEM = 14


def _data_path():
    return Path(__file__).resolve().parent / "data" / "item_stats_collect.js"


def collect_js():
    return _data_path().read_text(encoding="utf-8")


def normalize_stat(raw):
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, dict):
        return None
    if "server" not in raw and "name" not in raw:
        return None
    items = raw.get("items") if isinstance(raw.get("items"), dict) else {}
    return {
        "server": str(raw.get("server") or "未知区服"),
        "name": str(raw.get("name") or ""),
        "uid": str(raw.get("uid") or ""),
        "vip": int(raw.get("vip") or 0),
        "roles": raw.get("roles") if isinstance(raw.get("roles"), list) else [],
        "power": int(raw.get("power") or 0),
        "diamond": int(raw.get("diamond") or 0),
        "prestigeDragonBone": int(raw.get("prestigeDragonBone") or 0),
        "prestigeMifa": int(raw.get("prestigeMifa") or 0),
        "items": items,
        "giftCount": int(raw.get("giftCount") or 0),
        "collected_at": raw.get("collected_at") or time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def collect_from_port(port, timeout_ms=25000):
    try:
        raw = cdp.eval_port(int(port), collect_js(), timeout_ms=timeout_ms)
        stat = normalize_stat(raw)
        if stat is None:
            raise ValueError("页面返回不是账号数据（可能未进入游戏主界面）")
        stat["port"] = int(port)
        return stat, None
    except Exception as e:
        return None, f"端口 {port}: {type(e).__name__}: {e}"


def collect_all(ports=None):
    """扫描所有已打开游戏窗口并逐个采集真实数据；失败逐窗记录，不伪造。"""
    pages = cdp.scan_game_pages() if ports is None else [{"port": int(p)} for p in ports]
    if not pages:
        return {"ok": False, "stats": [], "errors": [],
                "message": "未找到已打开的游戏窗口（请先启动游戏并进入主界面）", "sheets": SHEETS}
    stats, errors = [], []
    for row in pages:
        port = int(row["port"])
        stat, err = collect_from_port(port)
        if stat is not None:
            stats.append(stat)
        else:
            errors.append(err)
    if not stats:
        return {"ok": False, "stats": [], "errors": errors,
                "message": "已发现窗口但采集失败：" + ("；".join(errors[:3]) if errors else "无有效数据"),
                "sheets": SHEETS}
    return {"ok": True, "stats": stats, "errors": errors,
            "message": f"已采集 {len(stats)} 个账号" + (f"，{len(errors)} 个窗口失败" if errors else ""),
            "sheets": SHEETS}


# ───────────────────────── Excel 5 Sheet ─────────────────────────

def _role_str(ro):
    try:
        lv = int((ro or {}).get("lv", 0) or 0)
    except Exception:
        lv = 0
    try:
        st = int((ro or {}).get("st", 0) or 0)
    except Exception:
        st = 0
    nm = _STAGE_NAMES[st - 2] if 2 <= st <= 9 else ""
    return f"{nm}{lv}" if nm else str(lv)


def _item_str(info):
    try:
        num = int((info or {}).get("num", 0) or 0)
    except Exception:
        num = 0
    try:
        can = int((info or {}).get("can", 0) or 0)
    except Exception:
        can = 0
    if can and can != num:
        return f"{num}({can})"
    return str(num)


def _collect_keys(stats_list, src_filter=None):
    seen = {}
    for st in stats_list:
        for k, v in (st.get("items") or {}).items():
            if not isinstance(v, dict):
                continue
            if src_filter is not None and v.get("src") != src_filter:
                continue
            if k not in seen:
                seen[k] = v

    def sk(k):
        v = seen[k]
        c = v.get("cat", 99)
        if isinstance(c, str):
            c = 98
        return (c, str(v.get("name", "")), str(k))
    return sorted(seen.keys(), key=sk), seen


def _item_header(meta, k):
    nm = meta[k].get("name", k)
    st = meta[k].get("star", -1)
    if isinstance(st, int) and st > 0:
        nm = f"{nm}({st}星)"
    return nm


def build_sheets(stats_list):
    """生成 5 个 Sheet 的行数据（表头 + 数据），供 openpyxl 或内置 xlsx 写出共用/测试。"""
    out = []
    specs = [
        ("魂核统计", "魂核", True), ("中枢统计", "中枢", False),
        ("背包统计", "背包", False), ("物品总统计", None, False),
    ]
    for title, src, _first in specs:
        keys, meta = _collect_keys(stats_list, src)
        header = ["区服", "角色名", "VIP", "角色1", "角色2", "角色3", "角色4", "角色5",
                  "钻石", "威望·龙骸", "威望·秘法", "战力"] + [_item_header(meta, k) for k in keys]
        rows = [header]
        for s in sorted(stats_list, key=lambda x: (str(x.get("server", "")), str(x.get("uid", "")))):
            row = [s.get("server", ""), s.get("name", ""), s.get("vip", 0)]
            for i in range(5):
                ro = (s.get("roles") or [])[i] if i < len(s.get("roles") or []) else {}
                row.append(_role_str(ro))
            row += [s.get("diamond", 0), s.get("prestigeDragonBone", 0),
                    s.get("prestigeMifa", 0), s.get("power", 0)]
            items = s.get("items") or {}
            for k in keys:
                info = items.get(k)
                ok = bool(info) and (info.get("src") == meta[k].get("src") or meta[k].get("src") is None)
                row.append(_item_str(info) if ok else "")
            rows.append(row)
        out.append({"title": title, "rows": rows, "freeze": "D2",
                    "widths": {**_W_BASE}})
        # 记录物品列宽索引
        out[-1]["item_start"] = 13  # M 列起
    # 区服总统计
    keys, meta = _collect_keys(stats_list, None)
    header = ["区服", "账号数", "钻石", "威望·龙骸", "威望·秘法", "战力"] + [_item_header(meta, k) for k in keys]
    rows = [header]
    by_server = {}
    for s in stats_list:
        by_server.setdefault(str(s.get("server", "未知区服")), []).append(s)
    for srv in sorted(by_server.keys()):
        rs = by_server[srv]
        rec = [srv, len(rs),
               sum(int(r.get("diamond", 0) or 0) for r in rs),
               sum(int(r.get("prestigeDragonBone", 0) or 0) for r in rs),
               sum(int(r.get("prestigeMifa", 0) or 0) for r in rs),
               sum(int(r.get("power", 0) or 0) for r in rs)]
        for k in keys:
            tot = 0
            for r in rs:
                info = (r.get("items") or {}).get(k)
                if not info:
                    continue
                if info.get("src") != meta[k].get("src") and meta[k].get("src") is not None:
                    continue
                try:
                    tot += int(info.get("num", 0) or 0)
                except Exception:
                    pass
            rec.append(tot)
        rows.append(rec)
    out.append({"title": "区服总统计", "rows": rows, "freeze": "B2", "item_start": 7,
                "widths": {**_W_BASE, "B": 8, "C": 12, "D": 14}})
    return out


def _col_letter(n):
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _write_xlsx_builtin(sheets, path):
    """无 openpyxl 时的标准库 XLSX 写出（inlineStr + 表头蓝底白字 + 冻结窗格 + 列宽）。"""
    def esc(v):
        return saxutils.escape(str(v))
    ct = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
          '<Default Extension="xml" ContentType="application/xml"/>',
          '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
          '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>']
    for i in range(1, len(sheets) + 1):
        ct.append(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
    ct.append('</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>')
    wb = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
          '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>']
    wbrels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
              '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    for i, sh in enumerate(sheets, 1):
        wb.append(f'<sheet name="{esc(sh["title"])}" sheetId="{i}" r:id="rId{i}"/>')
        wbrels.append(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>')
    wb.append('</sheets></workbook>')
    wbrels.append(f'<Relationship Id="rId{len(sheets)+1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>')
    wbrels.append('</Relationships>')
    styles = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="2"><font><sz val="10"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="10"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF4472C4"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>'''
    zf = zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED)
    try:
        zf.writestr("[Content_Types].xml", "".join(ct))
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", "".join(wb))
        zf.writestr("xl/_rels/workbook.xml.rels", "".join(wbrels))
        zf.writestr("xl/styles.xml", styles)
        for i, sh in enumerate(sheets, 1):
            rows = sh["rows"]
            max_cols = max((len(r) for r in rows), default=1)
            widths = dict(sh.get("widths") or {})
            for c in range(max(1, sh.get("item_start", 100)), max_cols + 1):
                widths.setdefault(_col_letter(c), _W_ITEM)
            def _col_num(s):
                n = 0
                for ch in str(s).upper():
                    if "A" <= ch <= "Z":
                        n = n * 26 + (ord(ch) - 64)
                return n

            cols_xml = "".join(
                f'<col min="{_col_num(col)}" max="{_col_num(col)}" width="{w}" customWidth="1"/>'
                for col, w in sorted(widths.items(), key=lambda kv: _col_num(kv[0])) if _col_num(col))
            fr = str(sh.get("freeze") or "")
            freeze_xml = ""
            _m = re.match(r"^([A-Z]+)(\d+)$", fr.upper())
            if _m:
                col = _col_num(_m.group(1))
                ysplit = int(_m.group(2)) - 1
                xsplit = col - 1
                freeze_xml = (f'<pane xSplit="{xsplit}" ySplit="{ysplit}" '
                              f'topLeftCell="{fr}" activePane="bottomRight" state="frozen"/>')
            xml = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                   '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
                   f'<sheetViews><sheetView workbookViewId="0">{freeze_xml}</sheetView></sheetViews>',
                   f'<cols>{cols_xml}</cols><sheetData>']
            for r_i, row in enumerate(rows, 1):
                xml.append(f'<row r="{r_i}">')
                for c_i, val in enumerate(row, 1):
                    ref = f"{_col_letter(c_i)}{r_i}"
                    style = ' s="1"' if r_i == 1 else ''
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        xml.append(f'<c r="{ref}"{style}><v>{val}</v></c>')
                    else:
                        xml.append(f'<c r="{ref}"{style} t="inlineStr"><is><t xml:space="preserve">{esc(val)}</t></is></c>')
                xml.append("</row>")
            xml.append("</sheetData></worksheet>")
            zf.writestr(f"xl/worksheets/sheet{i}.xml", "".join(xml))
    finally:
        zf.close()


def write_excel(stats_list, path, log=None):
    """写 5 Sheet Excel：优先 openpyxl（若已安装），否则标准库写出（同名/同列/同表头样式）。"""
    sheets = build_sheets(stats_list)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import openpyxl  # type: ignore
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
        wb = openpyxl.Workbook()
        for i, sh in enumerate(sheets):
            ws = wb.active if i == 0 else wb.create_sheet()
            ws.title = sh["title"]
            for row in sh["rows"]:
                ws.append(row)
            for c_i in range(1, len(sh["rows"][0]) + 1):
                cell = ws.cell(row=1, column=c_i)
                cell.fill = PatternFill("solid", fgColor="4472C4")
                cell.font = Font(bold=True, color="FFFFFF", size=10)
                cell.alignment = Alignment(horizontal="center", vertical="center")
            for col, wd in (sh.get("widths") or {}).items():
                ws.column_dimensions[col].width = wd
            for c_i in range(max(1, sh.get("item_start", 100)), len(sh["rows"][0]) + 1):
                ws.column_dimensions[get_column_letter(c_i)].width = _W_ITEM
            ws.freeze_panes = sh.get("freeze") or "A2"
        wb.save(str(path))
    except ImportError:
        _write_xlsx_builtin(sheets, path)
    if log:
        log(f"Excel 已写入 5 个 Sheet：{path}（{len(stats_list)} 个账号）")
    return {"path": str(path), "sheets": [s["title"] for s in sheets]}


def collect_and_save(root, log=None):
    root = Path(root)
    res = collect_all()
    if not res.get("ok"):
        return {**res, "files": None}
    stats = res["stats"]
    for s in stats:
        s.setdefault("collected_at", time.strftime("%Y-%m-%d %H:%M:%S"))
    json_path = root / "物品统计.json"
    xlsx_path = root / "物品统计.xlsx"
    payload = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
               "count": len(stats), "errors": res.get("errors") or [],
               "sheets": SHEETS, "stats": stats}
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    xl = write_excel(stats, xlsx_path, log=log)
    if log:
        log(f"物品统计完成：{len(stats)} 个账号，已写出 {json_path.name} 与 {xlsx_path.name}")
    return {"ok": True, "stats": stats, "errors": res.get("errors") or [],
            "message": res.get("message"), "sheets": SHEETS,
            "files": {"json": str(json_path), "xlsx": str(xlsx_path),
                      "json_name": json_path.name, "xlsx_name": xlsx_path.name}}


def load_state(root):
    """读取上次真实采集结果（没有文件时返回空，不造占位数据）。"""
    root = Path(root)
    info = {"ok": True, "has_data": False, "generated_at": "", "count": 0,
            "size": {"w": 1180, "h": 760},
            "sheets": SHEETS, "stats": [], "files": {}, "errors": []}
    jp = root / "物品统计.json"
    xp = root / "物品统计.xlsx"
    if jp.is_file():
        try:
            data = json.loads(jp.read_text(encoding="utf-8"))
            info.update({"has_data": True, "generated_at": data.get("generated_at") or "",
                         "count": int(data.get("count") or 0),
                         "stats": data.get("stats") or [],
                         "errors": data.get("errors") or []})
        except Exception as e:
            info["error"] = f"读取 {jp.name} 失败: {e}"
    if xp.is_file():
        info["files"] = {"json": str(jp) if jp.is_file() else "",
                         "xlsx": str(xp),
                         "json_name": jp.name if jp.is_file() else "",
                         "xlsx_name": xp.name}
    if info.get("stats"):
        try:
            info["sheets_data"] = build_sheets(info["stats"])
        except Exception as e:
            info["sheets_data"] = []
            info["error"] = f"构建预览表失败: {e}"
    else:
        info["sheets_data"] = []
    return info


def self_test():
    import tempfile
    details, ok = [], True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append("PASS " + msg)
        else:
            ok = False
            details.append("FAIL " + msg)

    check(len(collect_js()) > 3000 and "canGive" in collect_js()
          and "present" in collect_js() and "giftCount" in collect_js(),
          "采集 JS 含可赠送判据（present/canGive）与魂核/中枢/背包逻辑")
    sample = [{
        "server": "唐门1服", "name": "小瑞", "uid": "u1", "vip": 6,
        "roles": [{"lv": 120, "st": 9}, {"lv": 100, "st": 7}],
        "diamond": 8100, "prestigeDragonBone": 50, "prestigeMifa": 120, "power": 99999,
        "items": {
            "1001": {"cat": 0, "name": "修罗魂核", "num": 3, "can": 1, "star": 2, "src": "魂核"},
            "2001": {"cat": 0, "name": "龙骸", "num": 10, "can": 10, "src": "中枢"},
            "9000003001": {"cat": 90, "name": "沧海之粟", "num": 300, "can": 300,
                           "where": "背包", "star": -1, "src": "背包"},
        },
    }, {
        "server": "唐门1服", "name": "小璃", "uid": "u2", "vip": 3,
        "roles": [{"lv": 90, "st": 6}], "diamond": 2000, "power": 5000,
        "prestigeDragonBone": 5, "prestigeMifa": 0,
        "items": {"2001": {"cat": 0, "name": "龙骸", "num": 4, "can": 4, "src": "中枢"}},
    }]
    sheets = build_sheets(sample)
    titles = [s["title"] for s in sheets]
    check(titles == SHEETS, "5 Sheet 名称与顺序：魂核统计/中枢统计/背包统计/物品总统计/区服总统计")
    hdr = sheets[3]["rows"][0]
    check(hdr[:12] == ["区服", "角色名", "VIP", "角色1", "角色2", "角色3", "角色4", "角色5",
                       "钻石", "威望·龙骸", "威望·秘法", "战力"]
          and "修罗魂核(2星)" in hdr and "沧海之粟" in hdr,
          "总统计表头字段固定且含星级/物品列")
    check(sheets[0]["rows"][0][-1] == "修罗魂核(2星)" and len(sheets[0]["rows"]) == 3,
          "魂核统计仅含 src=魂核 物品")
    check(sheets[1]["rows"][0][-1] == "龙骸" and len(sheets[1]["rows"]) == 3,
          "中枢统计仅含 src=中枢 物品")
    check(sheets[2]["rows"][0][-1] == "沧海之粟" and len(sheets[2]["rows"]) == 3,
          "背包统计仅含 src=背包 物品")
    srv = sheets[4]["rows"]
    check(srv[1][0] == "唐门1服" and srv[1][1] == 2 and srv[1][2] == 10100
          and srv[1][-1] == 300 and srv[1][-2] == 14 and srv[1][-3] == 3,
          "区服总统计按区服聚合账号数/钻石/各物品数量")
    with tempfile.TemporaryDirectory() as td:
        jp = Path(td) / "物品统计.json"
        xp = Path(td) / "物品统计.xlsx"
        jp.write_text(json.dumps({"count": 2, "stats": sample}, ensure_ascii=False), encoding="utf-8")
        write_excel(sample, xp)
        check(xp.is_file() and xp.stat().st_size > 1000, "XLSX 真实写出")
        with zipfile.ZipFile(xp) as z:
            names = z.namelist()
            wb = z.read("xl/workbook.xml").decode("utf-8")
            s1 = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
            st = z.read("xl/styles.xml").decode("utf-8")
            check(all(t in wb for t in SHEETS), "XLSX workbook 含 5 个 Sheet 名")
            check("修罗魂核(2星)" in s1 and 'state="frozen"' in s1
                  and 's="1"' in s1 and "4472C4" in st,
                  "XLSX 含表头蓝底白字样式（#4472C4）、冻结窗格与真实物品列")
        stt = load_state(td)
        check(stt["has_data"] and stt["count"] == 2 and stt["files"]["xlsx"].endswith("物品统计.xlsx"),
              "物品统计文件状态可读取")
    # 没有打开窗口时如实返回失败，不造数据
    empty = collect_all(ports=[])
    check(empty.get("ok") is False and empty.get("stats") == [] and "未找到" in empty.get("message", ""),
          "无已打开窗口时如实返回空结果（不生成假数据）")
    stat, err = collect_from_port(1, timeout_ms=500)
    check(stat is None and bool(err), "无效 CDP 端口返回错误而非假数据")
    return (not any(str(x).startswith("FAIL") for x in details)), details


if __name__ == "__main__":
    okk, det = self_test()
    for x in det:
        print(x)
    print("ITEM_STATISTICS_SELF_TEST", "OK" if okk else "FAIL")
