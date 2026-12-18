"""链接文件读取与解析。

处理被粘连的多条链接：形如
  https://host/p?token=TOK1://host/p?token=TOK2
（两条直连链接漏了换行粘在一起，token 里不含 '://'）。
"""
import re


def parse_links(text):
    urls = []
    for tok in (text or "").lstrip("\ufeff").split():
        if not tok.lower().startswith("http"):
            continue
        parts = tok.split("://")
        if len(parts) < 2:
            continue
        urls.append(parts[0] + "://" + parts[1])
        for p in parts[2:]:
            if p:
                urls.append("https://" + p)
    # 去重保序
    seen, out = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def read_links(path):
    # utf-8-sig 兼容 Windows 记事本保存的 UTF-8 BOM
    with open(path, encoding="utf-8-sig", errors="ignore") as f:
        return parse_links(f.read())