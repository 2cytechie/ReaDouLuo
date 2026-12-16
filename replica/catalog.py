"""平台目录（来自解密常量里的真实入口 URL，均为公开端点，不含密钥/凭据）。

login    = 建议的浏览器登录/进游戏入口（可含 {gid}/{ag}）
hosts    = 该平台相关的后端主机（登录/换票/资源）
family   = 平台家族，便于归类
note     = 说明 / 流传
"""

PLATFORM_CATALOG = {
    "xingyuyx": {
        "name": "畅玩-青春绝世服", "family": "xingyuyx",
        "login": "https://h5.xingyuyx.com/h5/login/index?gid={gid}&ag={ag}",
        "hosts": ["h5.xingyuyx.com", "hjy.xingyuyx.com"],
        "note": "登录页 gid/ag；hjy SdkLogin/issue/platformSdkLogin 换 JWT→u_token",
    },
    "zhuzyou": {
        "name": "猪猪游", "family": "zhuzyou",
        "login": "https://game.zhuzyou.com/#/h5/18/8",
        "hosts": ["game.zhuzyou.com", "m.zhuzyou.com", "hjy.zhuzyou.com", "speed.zhuzyou.com"],
        "note": "gameapi/h5/login；hjy platformSdkLogin；speed iframe",
    },
    "huiyou": {
        "name": "会游", "family": "huiyou",
        "login": "https://game.huiyouyx.com/#/play/1/2314",
        "hosts": ["game.huiyouyx.com", "gameapi.huiyouyx.com"],
        "note": "play 路由 pid/gid",
    },
    "qili": {
        "name": "七里", "family": "qili",
        "login": "https://game.7li.cn/#/play/179/472",
        "hosts": ["game.7li.cn", "d.7li.cn", "gameapi.7li.cn"],
        "note": "有纯协议登录(gameapi.7li.cn/h5/login + getSignConfig)，但需厂商签名密钥，默认走浏览器",
    },
    "xmshouyou": {
        "name": "小某某/手游(sdk.php)", "family": "xmshouyou",
        "login": "https://m.xmshouyou.xin/sdk.php/game?game_id=111&agent_id=10",
        "hosts": ["m.xmshouyou.xin", "hjy.xmshouyou.xin"],
        "note": "sdk.php/game 进入；hjy platformSdkLogin",
    },
    "xiaodingd": {
        "name": "小叮当", "family": "xiaodingd",
        "login": "https://page.xiaodingd.cn/active/h5Iframe?url=https%3A%2F%2Fm.xiaodingd.cn%2Fsdk.php%2Fgame",
        "hosts": ["page.xiaodingd.cn", "m.xiaodingd.cn"],
        "note": "h5Iframe 包裹 sdk.php/game(game_id/agent_id/q_id)",
    },
    "cdqcwl": {
        "name": "七创(cdqcwl)", "family": "cdqcwl",
        "login": "https://h5sdk.cdqcwl.com/",
        "hosts": ["h5sdk.cdqcwl.com", "h5sdk.cdqcwl2.com", "h5issue-game.cdqcwl.com", "h5issue-game.cdqcwl2.com"],
        "note": "platformSdkLogin 返回 JWT→u_token；纯协议签名=RSA 分段",
    },
    "etuw": {
        "name": "E兔玩", "family": "etuw",
        "login": "https://game.etuw.cn/#/h5/1/1013",
        "hosts": ["game.etuw.cn"],
        "note": "h5 路由",
    },
    "tao648": {
        "name": "桃648", "family": "tao648",
        "login": "https://game.tao648.cn/#/h5/1/111",
        "hosts": ["game.tao648.cn"],
    },
    "tianxsy": {
        "name": "天-xsy", "family": "tianxsy",
        "login": "https://game.tian-xsy.com/#/h5/4/4",
        "hosts": ["game.tian-xsy.com"],
    },
    "zaomeng": {
        "name": "造梦", "family": "zaomeng",
        "login": "https://game.zaomeng.cc/#/h5/7/104",
        "hosts": ["game.zaomeng.cc"],
    },
    "cheinapp": {
        "name": "chein(72)", "family": "cheinapp",
        "login": "https://72.cheinapp.com/h5/#/home/pages/detail/index?id=131&appid=10006578",
        "hosts": ["72.cheinapp.com"],
    },
    "hlygames": {
        "name": "欢乐游", "family": "hlygames",
        "login": "https://hlygames.com/#/h5/3/14",
        "hosts": ["hlygames.com", "game.huiyouyx.com"],
    },
    "kkwanyx": {
        "name": "KK玩/白虎", "family": "kkwanyx",
        "login": "https://kkw.kkwanyx.com/pages/discover/gameDetail/index?gameId=32",
        "hosts": ["kkw.kkwanyx.com", "kkw-tuiguang-admin.kkwanyx.com"],
    },
    "wan5144": {
        "name": "5144玩", "family": "wan5144",
        "login": "https://admin.m.5144wan.com/h5/gamenew",
        "hosts": ["admin.m.5144wan.com"],
    },
    "wl37": {
        "name": "37游戏", "family": "wl37",
        "login": "https://37.com.cn/h5game/public/?pid=46&gid=1005176",
        "hosts": ["37.com.cn", "m-api.37.com.cn", "pvt-api.37.com.cn"],
        "note": "ptoken → h5sdk/active → token/time/sign",
    },
    "wl4399": {
        "name": "4399", "family": "wl4399",
        "login": "https://www.4399.com/",
        "hosts": ["h.api.4399.com"],
        "note": "OAuth：intermodal/user/login + grant2，Cookie 4399_HTML5_ACCESS_TOKEN",
    },
    # 直连/进游戏入口（不是登录页，用于 token 消费）
    "z7xz": {"name": "z7xz直连", "family": "link", "login": "https://app.xxh5.z7xz.com/login.php", "hosts": ["app.xxh5.z7xz.com", "click.xxh5.z7xz.com"]},
    "s50pk": {"name": "50pk直连", "family": "link", "login": "https://dldl.50pk.com/login.php", "hosts": ["dldl.50pk.com"]},
    "t7tu7tu": {"name": "7tu7tu直连", "family": "link", "login": "https://7tu7tu.com/dldl", "hosts": ["7tu7tu.com"]},
    "yihao": {"name": "伊号直连", "family": "link", "login": "http://www.yihao8888.com/login.php", "hosts": ["www.yihao8888.com"]},
}


def list_all():
    for k, v in PLATFORM_CATALOG.items():
        print(f"{k:12} {v.get('name',''):16} {v.get('family',''):10} {v.get('login','')}")