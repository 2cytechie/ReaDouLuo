"""直连链接构建。

模板来自说明书「7 类直连链接」与上号器运行态 LINK_TYPES（ui_inventory.json）：
  类型1 · app.xxh5.z7xz.com        with_empty_imei=false
  类型2 · 7tu7tu.com/dldl          with_empty_imei=true
  类型3 · dldl.50pk.com            with_empty_imei=true
  类型4 · 伊号 yihao8888.com       with_empty_imei=true
  类型5 · 新玩加速器                with_empty_imei=true
  类型6 · 猪猪游加速器              with_empty_imei=true
  类型7 · 小童话加速器              with_empty_imei=true
类型影响 URL 模板与参数（gid/pid/token/time/sign/imei）。
"""
from urllib.parse import urlencode

# link_type -> (base_url, ordered param names)
LINK_TYPES = {
    # 类型1 官方 H5 直连
    "z7xz":   ("https://app.xxh5.z7xz.com/login.php", ["gid", "pid", "token", "time", "sign"]),
    # 类型2 通用加速器（默认）；实测样例只需 gid/pid/token（无 time/sign）
    "7tu7tu": ("https://7tu7tu.com/dldl",             ["gid", "pid", "token", "time", "sign"]),
    # 类型3 50pk（常量里确认是 gid & pid & token）
    "50pk":   ("https://dldl.50pk.com/login.php",     ["gid", "pid", "token"]),
    # 类型4 伊号
    "yihao":  ("http://www.yihao8888.com/login.php",  ["gid", "pid", "token", "time", "sign"]),
    # 类型5 新玩加速器
    "xinwan": ("https://xinwan.xinwanwl.com/login.php", ["gid", "pid", "token", "time", "sign"]),
    # 类型6 猪猪游加速器
    "zhuzyou": ("https://zzy.zhuzyou.com/login.php",  ["gid", "pid", "token", "time", "sign"]),
    # 类型7 小童话加速器
    "xiaotonghua": ("https://xiaotonghua.cn/login",   ["gid", "pid", "token", "time", "sign"]),
}

# 运行态 7 类链接精确标签与 with_empty_imei 语义（来自 ui_inventory.json.windows.login_manager.link_types）
LINK_TYPE_META = {
    "z7xz":       {"type": "type1", "label": "类型1 · app.xxh5.z7xz.com", "with_empty_imei": False},
    "7tu7tu":     {"type": "type2", "label": "类型2 · 7tu7tu.com/dldl", "with_empty_imei": True},
    "50pk":       {"type": "type3", "label": "类型3 · dldl.50pk.com", "with_empty_imei": True},
    "yihao":      {"type": "type4", "label": "类型4 · 伊号 yihao8888.com", "with_empty_imei": True},
    "xinwan":     {"type": "type5", "label": "类型5 · 新玩加速器", "with_empty_imei": True},
    "zhuzyou":    {"type": "type6", "label": "类型6 · 猪猪游加速器", "with_empty_imei": True},
    "xiaotonghua": {"type": "type7", "label": "类型7 · 小童话加速器", "with_empty_imei": True},
}

# 类型1~7 / 中文标签 / 内部键 -> 内部键
TYPE_ALIASES = {}
for _k, _m in LINK_TYPE_META.items():
    TYPE_ALIASES[_k] = _k
    TYPE_ALIASES[_m["type"]] = _k
    TYPE_ALIASES[_m["label"]] = _k

LINK_TYPE_OPTIONS = [
    {"value": _k, "type": _m["type"], "label": _m["label"],
     "with_empty_imei": _m["with_empty_imei"]}
    for _k, _m in LINK_TYPE_META.items()
]

DEFAULT_TYPE = "7tu7tu"


def resolve_type(link_type=DEFAULT_TYPE):
    key = str(link_type or DEFAULT_TYPE).strip()
    if key in TYPE_ALIASES:
        return TYPE_ALIASES[key]
    if key.isdigit() and 1 <= int(key) <= 7:
        return resolve_type("type" + key)
    return DEFAULT_TYPE if not key else key


def build_link(link_type=DEFAULT_TYPE, token="", time=None, sign=None, gid="", pid="", imei=None):
    """拼直连链接。空参数会被省略；with_empty_imei 的类型会保留 `imei=`。"""
    key = resolve_type(link_type)
    if key not in LINK_TYPES:
        raise ValueError(f"未知链接类型: {link_type}（支持: {', '.join(LINK_TYPES)}）")
    base, order = LINK_TYPES[key]
    values = {"gid": gid, "pid": pid, "token": token, "time": time, "sign": sign}
    params = [(k, values[k]) for k in order if values.get(k) not in (None, "")]
    meta = LINK_TYPE_META.get(key, {})
    if meta.get("with_empty_imei"):
        params.append(("imei", "" if imei is None else str(imei)))
    elif imei not in (None, ""):
        params.append(("imei", str(imei)))
    return base + "?" + urlencode(params)


if __name__ == "__main__":
    print(build_link("50pk", token="TOKEN123", gid="3", pid="7"))
    print(build_link("7tu7tu", token="TOKEN123", time="1700000000", sign="abcd", gid="3", pid="7"))
    print(build_link("type7", token="TOKEN123", gid="3", pid="7"))
