"""日常任务步骤：入口流程 + 候选任务目录 + step 执行器。

step 结构：
  {'op':'click','template':'签到','retries':3,'after':800,'thresh':0.75}
  {'op':'click_xy','x':30,'y':402,'after':800}
  {'op':'wait','ms':800}
  {'op':'wait_for','template':'点击返回','timeout':20000}

⚠️ TASK_CANDIDATES 是「按 pic 模板名排好的候选步骤」，顺序/坐标需用真实界面截图微调。
"""
import re

from . import screen
from .config import sim_threshold
from .matcher import click, wait_for


async def wait_main_screen(page, ts, timeout_ms=45000, log=print):
    """进游戏后等待主界面就绪：看到 活动福利 即完成；
    期间若被 适龄提示/公告/奖励弹窗 遮挡，则依次点掉（点击返回/关闭弹窗/关闭3）。
    只在看不到 活动福利 时才点“返回类”，避免在主界面误退。"""
    waited = 0
    tick = 1500
    while waited <= timeout_ms:
        shot = await screen.capture(page)
        if ts.find(shot, "活动福利", 0.85):
            log("[main] 主界面就绪")
            return True
        acted = False
        for t, th in (("点击返回", 0.70), ("关闭弹窗", 0.70), ("关闭3", 0.85)):
            m = ts.find(shot, t, th)
            if m:
                cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2
                await page.mouse.click(cx, cy)
                log(f"[main] 关掉遮挡 {t} @({cx},{cy}) score={m['score']:.2f}")
                acted = True
                break
        await page.wait_for_timeout(tick)
        waited += tick
    log("[main] 等待主界面超时（继续）")
    return False


async def run_steps(page, ts, steps, log=print):
    for st in steps:
        op = st.get("op", "click")
        tpl = st.get("template")
        if op == "wait":
            await page.wait_for_timeout(st.get("ms", 500))
            continue
        if op == "wait_for":
            await wait_for(page, ts, tpl, timeout_ms=st.get("timeout", 15000),
                           thresh=st.get("thresh"), log=log)
            continue
        if op == "wait_main":
            await wait_main_screen(page, ts, timeout_ms=st.get("timeout", 45000), log=log)
            continue
        if op == "click_xy":
            await page.mouse.click(int(st["x"]), int(st["y"]))
            log(f"[click_xy] ({st['x']},{st['y']})")
            await page.wait_for_timeout(st.get("after", 800))
            continue
        if op == "click":
            ok = False
            for _ in range(int(st.get("retries", 1))):
                if await click(page, ts, tpl, st.get("thresh"), st.get("scales", (1.0,)), log):
                    ok = True
                    break
                await page.wait_for_timeout(st.get("interval", 600))
            if not ok and st.get("required"):
                log(f"[stop] 必需步骤失败: {tpl}")
                return False
            await page.wait_for_timeout(st.get("after", 800))
    return True


def steps_from_templates(names, after=800, retries=3):
    return [{"op": "click", "template": n, "retries": retries, "after": after} for n in names if n]


def steps_from_clicks(tokens, after=1100, retries=3, thresh=None):
    """把 "模板名" 或 "@x,y" 混排解析成步骤。

    tokens 可以是 list，也可以是原始字符串；字符串用正则切分，
    保证 "@193,467" 这种带逗号的坐标不会被逗号分隔符拆碎。
    """
    if isinstance(tokens, str):
        tokens = re.findall(r"@-?\d+,-?\d+|[^,]+", tokens)
    if thresh is None:
        thresh = sim_threshold()
    out = []
    for t in tokens:
        t = (t or "").strip()
        if not t:
            continue
        m = re.fullmatch(r"@(-?\d+),(-?\d+)", t)
        if m:
            out.append({"op": "click_xy", "x": int(m.group(1)), "y": int(m.group(2)), "after": after})
        else:
            out.append({"op": "click", "template": t, "retries": retries, "after": after, "thresh": thresh})
    return out


# ── 入口流程（实测校准）：等加载 → 关公告(若有) → 勾协议 → 进入游戏 ──
# 阈值按实测：点击返回(公告)~0.76、同意协议(勾选框)~0.48、进入游戏~0.62
ENTRY = [
    {"op": "wait", "ms": 12000},
    {"op": "click", "template": "点击返回", "retries": 2, "thresh": 0.65, "after": 2000},
    {"op": "click", "template": "同意协议", "retries": 2, "thresh": 0.45, "after": 900},
    {"op": "click", "template": "进入游戏", "retries": 5, "thresh": 0.5, "after": 3000},
    {"op": "wait_main", "timeout": 45000},
]

# 主界面 → 日常面板（实测：关活跃礼盒 → 活动福利 → 每日必做；结束关面板）
OPEN_DAILY = [
    {"op": "click", "template": "关闭弹窗", "thresh": 0.65, "retries": 2, "after": 600, "required": False},
    {"op": "click", "template": "活动福利", "thresh": 0.8, "retries": 3, "after": 1500, "required": True},
    {"op": "click", "template": "每日必做", "thresh": 0.8, "retries": 3, "after": 1200, "required": True},
]
CLOSE_DAILY = [
    {"op": "click", "template": "关闭3", "thresh": 0.8, "retries": 2, "after": 600, "required": False},
]
# 实测坐标参考（273×519，模板命中分数见注释）
COORDS = {
    # 主界面
    "活动福利": (256, 166),     # score 0.92
    "拟态领取": (135, 377),     # score 0.80（主界面直接可领）
    "活跃礼盒关闭": (187, 430),  # 模板 关闭弹窗 0.74
    "武魂": (76, 503), "背包": (115, 499), "更多": (196, 500),
    "猎魂森林": (14, 195), "斗魂场": (16, 295),
    # 活动福利面板：一级底部标签（返回/每日必做/限时活动/资源找回，3标签不滚动、坐标稳定）
    "活动_返回": (31, 460), "活动_每日必做": (85, 467),   # 每日必做 score 0.93
    "活动_限时活动": (139, 467), "活动_资源找回": (193, 467),
    # 面板右上角关闭（各弹窗通用）
    "面板关闭": (254, 35),      # 模板 关闭3 0.90
    # 资源找回：两处「找回」按钮（消耗活跃值，非钻石）
    "找回_杀戮之都": (215, 122), "找回_神遗试炼": (215, 223),
}

# 活动福利面板一级标签
ACTIVITY_TABS = {"每日必做": (85, 467), "限时活动": (139, 467), "资源找回": (193, 467)}
# 「每日必做」二级标签（会横向滚动居中，坐标漂移；能用模板就优先模板）
DAILY_SUBTABS = ["魂师补贴", "摇钱树", "特训", "签到", "成就任务", "邀请码"]
# 资源找回「找回」按钮（活跃值消耗）
RECLAIM_POINTS = [(215, 122), (215, 223)]

# ── 候选任务（按 pic 模板名排序；顺序/层级待真实界面微调）──
TASK_CANDIDATES = [
    {"name": "签到",     "steps": ["签到", "领取", "点击返回"]},
    {"name": "邮件",     "steps": ["邮件", "一键领取", "关闭弹窗"]},
    {"name": "摇钱树",   "steps": ["摇钱树", "免费招财", "关闭弹窗"]},
    {"name": "特训",     "steps": ["特训", "免费特训", "关闭弹窗"]},
    {"name": "拟态领取", "steps": ["拟态领取", "领取", "点击返回"]},
    {"name": "宗门",     "steps": ["宗门", "宗门宝库", "全部领取", "点击返回"]},
    {"name": "学院试炼", "steps": ["学院试炼（文字）", "前往（学院）", "挑战（学院）", "确认（学院）", "点击返回"]},
    {"name": "魂兽森林", "steps": ["魂兽森林", "挑战（魂兽森林备用）", "点击返回"]},
    {"name": "斗魂场",   "steps": ["斗魂场", "匹配对手", "确认（斗魂场）", "点击返回"]},
    {"name": "杀戮之都", "steps": ["杀戮之都", "单人进入", "挑战（杀戮之都）", "确认（杀戮之都）", "点击返回"]},
    {"name": "海神九考", "steps": ["海神九考", "前往（海神九考）", "确定（海神）", "退出（海神）"]},
    {"name": "分解",     "steps": ["背包", "分解", "批量分解", "相同魂环保留一个", "确认分解", "点击返回"]},
    {"name": "魂环强化", "steps": ["魂环背包", "魂环强化", "强化10次", "点击返回"]},
]


def _mk(tpl):
    return {"op": "click", "template": tpl, "retries": 2, "thresh": 0.7, "after": 700}


def build_daily_steps(names=None):
    """assembling: 入口 + 打开面板 + 选中任务（默认全部）+ 每任务后关弹窗。"""
    chosen = TASK_CANDIDATES
    if names:
        chosen = [t for t in TASK_CANDIDATES if t["name"] in names]
    steps = list(ENTRY) + list(OPEN_DAILY)
    for t in chosen:
        for s in t["steps"]:
            steps.append(s if isinstance(s, dict) else _mk(s))
        steps.append({"op": "click", "template": "关闭弹窗", "retries": 1, "thresh": 0.7, "after": 400})
    steps += list(CLOSE_DAILY)
    return steps


# 默认只跑前三个较稳的任务，避免误点；要全部用 --tasks all
DAILY_STEPS = build_daily_steps(["签到", "邮件", "摇钱树"])


# ══════════════════════════════════════════════════════════════════
# 免费日常（2026-12-17 依据 6 张实录校准；⚠️ 未跑通全链路，需本机验证）
# 原则：只点「免费/领取/找回」，绝不点 20 钻的 特训/招财进宝（除非显式开启）。
# ══════════════════════════════════════════════════════════════════

# 主界面免费领取：关活跃礼盒弹窗 → 拟态领取 → 内部一键/领取 → 返回
MAIN_FREE = [
    {"op": "click", "template": "关闭弹窗", "thresh": 0.70, "retries": 2, "after": 600, "required": False},
    {"op": "click", "template": "拟态领取", "thresh": 0.78, "retries": 3, "after": 1500, "required": False},
    {"op": "click", "template": "一键领取", "thresh": 0.72, "retries": 2, "after": 800, "required": False},
    {"op": "click", "template": "领取",   "thresh": 0.72, "retries": 2, "after": 800, "required": False},
    {"op": "click", "template": "点击返回", "thresh": 0.65, "retries": 2, "after": 900, "required": False},
    {"op": "click", "template": "返回",   "thresh": 0.70, "retries": 2, "after": 900, "required": False},
]


def resource_reclaim_steps():
    """⚠️ 未定位：实测「活动福利」打开的是每日必做子面板，(193,467)=特训子标签，
    不是资源找回。资源找回入口待重新定位后再启用。保留占位，默认不调用。"""
    x, y = ACTIVITY_TABS["资源找回"]
    steps = [
        {"op": "click", "template": "活动福利", "thresh": 0.85, "retries": 3, "after": 1200, "required": True},
        {"op": "click_xy", "x": x, "y": y, "after": 1000},
    ]
    for (px, py) in RECLAIM_POINTS:
        steps.append({"op": "click_xy", "x": px, "y": py, "after": 700})
        steps.append({"op": "click", "template": "确定", "thresh": 0.80, "retries": 1, "after": 500, "required": False})
        steps.append({"op": "click", "template": "确认", "thresh": 0.80, "retries": 1, "after": 500, "required": False})
    steps.append({"op": "click", "template": "返回", "thresh": 0.70, "retries": 2, "after": 800, "required": False})
    return steps


def daily_free_steps():
    """活动福利 →(直接进每日必做子面板) 摇钱树(仅免费招财) → 关闭。跳过 特训/招财进宝(20钻)。
    注：实测「活动福利」直接打开每日必做子面板（魂师补贴/摇钱树/特训/签到…），
    故「每日必做」这一步改为可选（若某版本仍是二级面板才需要）。"""
    return [
        {"op": "click", "template": "活动福利", "thresh": 0.85, "retries": 3, "after": 1400, "required": True},
        {"op": "click", "template": "每日必做", "thresh": 0.80, "retries": 1, "after": 1000, "required": False},
        {"op": "click", "template": "摇钱树",   "thresh": 0.80, "retries": 2, "after": 1000, "required": False},
        {"op": "click", "template": "免费招财", "thresh": 0.80, "retries": 2, "after": 900, "required": False},
        {"op": "click", "template": "关闭3",    "thresh": 0.80, "retries": 2, "after": 700, "required": False},
    ]


def build_free_daily():
    """免费日常：入口 + 主界面拟态领取 + 每日必做免费项（摇钱树免费招财）。
    资源找回入口尚未定位，暂不纳入（见 resource_reclaim_steps 注释）。"""
    return list(ENTRY) + list(MAIN_FREE) + daily_free_steps()