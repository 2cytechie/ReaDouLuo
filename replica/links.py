"""直连链接构建。

模板来自说明书「7 类直连链接」与解密常量中的登录入口（如 dldl.50pk.com/login.php?gid=&pid=&token=）。
不同加速器的真实参数（是否带 time/sign/pid）可能不同，需用真实凭据实测校准。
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
}

DEFAULT_TYPE = "7tu7tu"


def build_link(link_type=DEFAULT_TYPE, token="", time=None, sign=None, gid="", pid=""):
    """拼直连链接。空参数会被省略。"""
    base, order = LINK_TYPES[link_type]
    values = {"gid": gid, "pid": pid, "token": token, "time": time, "sign": sign}
    params = [(k, values[k]) for k in order if values.get(k) not in (None, "")]
    return base + "?" + urlencode(params)


if __name__ == "__main__":
    print(build_link("50pk", token="TOKEN123", gid="3", pid="7"))
    print(build_link("7tu7tu", token="TOKEN123", time="1700000000", sign="abcd", gid="3", pid="7"))