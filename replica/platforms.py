"""可驱动的平台登录配置（浏览器方案）。

选择器为通用启发式 + 已知平台特化，均需按真实页面校准（confidence 标注把握度）。
由 catalog.PLATFORM_CATALOG 派生，登录 URL 来自解密常量的真实入口（公开端点）。
"""
from .catalog import PLATFORM_CATALOG

DEFAULT_SELECTORS = {
    "account": 'input[placeholder*="账号"], input[placeholder*="帐号"], input[name="username"], input[name="account"], input[type="text"]',
    "password": 'input[type="password"]',
    "agree": 'text=用户协议, .van-checkbox, .u-checkbox, input[type="checkbox"]',
    "login": 'button:has-text("登"), button:has-text("登陆"), input[type="submit"]',
    "enter_game": 'text=进入游戏, text=开始游戏',
}


def _cfg(catalog_key, login_url=None, params=None, selectors=None,
         token_patterns=None, link_type="7tu7tu", confidence="low"):
    c = PLATFORM_CATALOG[catalog_key]
    sel = dict(DEFAULT_SELECTORS)
    if selectors:
        sel.update(selectors)
    return {
        "name": c.get("name", catalog_key),
        "family": c.get("family", ""),
        "login_url": login_url or c.get("login", ""),
        "params": params or {},
        "selectors": sel,
        "token_patterns": token_patterns or ["u_token", "token", "time", "sign"],
        "link_type": link_type,
        "confidence": confidence,
        "hosts": c.get("hosts", []),
    }


PLATFORMS = {
    # 把握度较高：属性和选择器从 capture_worker 里由真实页面结构得出
    "xingyuyx": _cfg("xingyuyx", params={"gid": 3, "ag": 1}, confidence="medium",
                     selectors={
                         "account": 'input[placeholder*="账号"]',
                         "password": 'input[type="password"]',
                         "agree": ".van-checkbox, .u-checkbox, input[type=checkbox]",
                         "login": 'button:has-text("登")',
                         "enter_game": "text=进入游戏",
                     }),
    # 以下为骨架：URL 真实，选择器待校准
    "zhuzyou": _cfg("zhuzyou", confidence="low"),
    "huiyou": _cfg("huiyou", confidence="low"),
    "qili": _cfg("qili", confidence="low"),
    "xmshouyou": _cfg("xmshouyou", params={"game_id": 111, "agent_id": 10}, confidence="low"),
    "etuw": _cfg("etuw", confidence="low"),
    "wl37": _cfg("wl37", confidence="low"),
    "wl4399": _cfg("wl4399", token_patterns=["token", "time", "sign", "4399_HTML5_ACCESS_TOKEN"], confidence="low"),
}


def get(platform_key):
    if platform_key in PLATFORMS:
        return PLATFORMS[platform_key]
    if platform_key in PLATFORM_CATALOG:
        # 目录里有但还没做特化配置，用通用选择器兜底
        return _cfg(platform_key)
    raise KeyError(f"未知平台: {platform_key}; 已配置: {list(PLATFORMS)}; 目录: {list(PLATFORM_CATALOG)}")