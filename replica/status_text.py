"""状态展示中文化统一映射。

内部状态 id（success/already_done/skipped_out_of_window/gated/failed 等）保持不变，
仅用于展示时通过本模块映射为中文；GUI / 报告 JSON·CSV / CLI / 日志共用同一份对照表。
"""
from __future__ import annotations

# 内部状态 id → 中文展示文案（对照表）
STATUS_TEXT = {
    # ── 成功 / 已完成 ──
    "success": "成功",
    "executed": "成功",
    "ok": "成功",
    "ran_ok": "成功",
    "already_done": "已完成",
    "already_claimed": "已完成",
    "already_clean": "已完成（无需清理）",
    "already_max": "已完成（已满级）",
    "already_max_or_no_cost": "跳过（已满级或无可用消耗）",
    "unchanged": "已完成（无需变更）",
    "done": "已完成",
    "end": "已结束",
    "panel_closed": "已关闭面板",
    "skip": "跳过",
    "skipped": "跳过",
    # ── 计划 / 运行中 / 只读 ──
    "pending": "等待中",
    "queued": "排队中",
    "running": "运行中",
    "planned": "计划执行",
    "dry_run": "试运行预览",
    "read_only": "只读检查",
    "probe_only": "只读探测",
    "max_level": "跳过（已满级）",
    # ── 跳过（窗口 / 次数 / 入口 / 界面 / 条件） ──
    "skipped_out_of_window": "跳过（时间窗口外）",
    "outside_window": "跳过（时间窗口外）",
    "skipped_no_times": "跳过（次数不足）",
    "skipped_insufficient_times": "跳过（次数不足）",
    "skipped_limit": "跳过（次数不足）",
    "insufficient": "跳过（次数不足）",
    "limit_reached": "跳过（次数不足）",
    "cap_reached": "跳过（次数不足）",
    "skipped_no_free": "跳过（无免费次数）",
    "no_free": "跳过（无免费次数）",
    "no_free_points": "跳过（无免费次数）",
    "skipped_vip_paid": "跳过（付费入口）",
    "skipped_no_entry": "跳过（未找到入口）",
    "blocked_no_entry": "跳过（未找到入口）",
    "no_entry": "未找到入口",
    "skipped_no_panel": "跳过（未找到面板）",
    "no_panel": "未找到面板",
    "skipped_no_cost": "跳过（无可用消耗）",
    "skipped_no_upgrade_cost": "跳过（无可用升阶消耗）",
    "blocked_cost": "未执行（消耗校验未通过）",
    "blocked_auto": "未执行（消耗校验未通过）",
    "skipped_ui_absent": "跳过（界面无此项）",
    "no_tab": "跳过（界面无页签）",
    "no_button": "跳过（界面无按钮）",
    "no_buy_button": "跳过（界面无购买按钮）",
    "no_claim_button": "跳过（界面无领取按钮）",
    "no_claimable": "跳过（暂无可领取项）",
    "no_challenge_button": "跳过（界面无挑战按钮）",
    "no_confirm": "跳过（界面无确认按钮）",
    "no_confirm_button": "跳过（界面无确认按钮）",
    "no_use_button": "跳过（界面无使用按钮）",
    "no_row": "跳过（界面无对应任务行）",
    "no_target": "跳过（无可用目标）",
    "no_items": "跳过（无可用项目）",
    "no_candidate": "跳过（无可用候选）",
    "no_card": "跳过（无可用卡片）",
    "no_detail": "跳过（无详情数据）",
    "no_tip": "跳过（无提示信息）",
    "no_treasury": "跳过（无宗门宝库）",
    "no_equip": "跳过（无装备）",
    "not_box_tab": "跳过（非目标页签）",
    "not_attack_ready": "跳过（未到可挑战状态）",
    "not_in_fight": "跳过（未进入战斗）",
    "skipped_not_attack_ready": "跳过（未到可挑战状态）",
    "skipped_not_in_fight": "跳过（未进入战斗）",
    "skipped_dependency": "跳过（前置步骤未就绪）",
    "skipped_no_double": "跳过（无免费双倍次数）",
    "skipped_no_alive_boss": "跳过（无存活首领）",
    "no_alive_boss": "跳过（无存活首领）",
    "skipped_fatigue_full": "跳过（疲劳已满）",
    "fatigue_full": "跳过（疲劳已满）",
    "skipped_matching": "跳过（匹配中）",
    "skipped_cd": "跳过（冷却中）",
    "skipped_dead_no_revive": "跳过（已阵亡且不复活）",
    "skipped_relive_blocked": "跳过（复活受限）",
    "skipped_no_item": "跳过（无可用物品）",
    "skipped_no_low_value": "跳过（无低价值目标）",
    "skipped_choice_box": "跳过（出现选项框）",
    "skipped_free_unverified": "跳过（免费入口未验证）",
    "skipped_unverified": "跳过（界面未验证）",
    "skipped_insufficient_material": "跳过（材料不足）",
    "skipped_isolate_failed": "跳过（勾选隔离失败）",
    "skipped_verify_partial": "跳过（部分校验未通过）",
    "skipped_no_claimable": "跳过（暂无可领取项）",
    # ── 未执行：gated / 付费 / 安全边界 ──
    "gated": "未执行（未实机验证）",
    "gated_unverified": "未执行（未实机验证）",
    "gated_ui_uncalibrated": "未执行（界面未校准）",
    "gated_paid": "未执行（付费项，禁止）",
    "gated_paid_panel": "未执行（付费面板，禁止）",
    "blocked_paid": "未执行（付费/购买项，禁止）",
    "blocked": "未执行（校验未通过）",
    "blocked_tip": "未执行（提示校验未通过）",
    "blocked_god_level": "未执行（神级条件未满足）",
    "blocked_role_level": "未执行（角色等级条件未满足）",
    "skipped_permit_off": "跳过（需开启钻石消费许可）",
    "blocked_limits_unset": "跳过（未配置上限）",
    "skipped_need_confirmation": "跳过（待运行前确认）",
    "blocked_budget_exceeded": "预算超限",
    "skipped_ui_uncalibrated": "跳过（界面未校准）",
    "skipped_no_candidate": "跳过（无可买候选）",
    "skipped_no_action": "跳过（无付费入口）",
    "blocked_not_whitelisted": "跳过（不在白名单）",
    "blocked_insufficient_balance": "跳过（钻石余额不足）",
    "blocked_price_unknown": "跳过（价格不可读）",
    "skipped_": "跳过",
    "absent": "跳过（不存在）",
    "locked": "未执行（未解锁）",
    "deprecated": "未实现（已废弃）",
    "not_implemented_exe_dependent": "未实现（依赖原程序）",
    "control_flag": "由开关控制",
    "implemented_controlled": "已实现（受控）",
    "implemented_via_multi_account": "已实现（多账号）",
    # ── 失败 / 异常 / 需恢复 ──
    "failed": "失败",
    "error": "失败（异常）",
    "timeout": "失败（等待超时）",
    "verify_failed": "失败（校验未通过）",
    "safety_violation": "失败（安全校验拦截）",
    "safety_prompt": "失败（出现安全提示）",
    "relogin_detected": "检测到顶号（待恢复）",
    "relogin_failed": "失败（顶号恢复失败）",
    "maintenance": "服务器维护中",
    "read_error": "失败（读取状态失败）",
    "state_error": "失败（状态异常）",
    "precheck_failed": "失败（预检查未通过）",
    "select_failed": "失败（选择未成功）",
    "batch_set_failed": "失败（批量设置失败）",
    "invalid_mapping": "失败（映射无效）",
    "tab_mismatch": "失败（页签不一致）",
    "target_mismatch": "失败（目标不一致）",
    "tips_mismatch": "失败（提示不一致）",
    "unhandled": "失败（未处理异常）",
    "unknown": "未知状态",
    "unmapped": "未映射",
    "unverified": "未验证",
    "missing_links": "失败（链接为空）",
    "missing_summary": "缺少汇总",
    "queued ": "排队中",
    # ── 内部流程/探测状态（非步骤主状态，展示兜底） ──
    "init": "初始化",
    "can_claim": "可领取",
    "can_claim_free": "可免费领取",
    "claimable": "可领取",
    "free_ready": "免费可用",
    "free_compose": "免费合成",
    "cell_blocked": "格子受限",
    "control_flag": "由开关控制",
    "placeholder_removed_fallback_disabled": "占位已清理（回退禁用）",
    "placeholder_removed_template_disabled": "占位已清理（模板禁用）",
    "recropped_real": "已用真实截图重裁",
}

MODE_TEXT = {"dry_run": "试运行预览", "real": "真实运行"}
JOB_STATUS_TEXT = {
    "queued": "排队中",
    "running": "运行中",
    "paused": "已暂停（接管中）",
    "done": "已完成",
    "stopped": "已停止",
    "failed": "运行异常",
}


# 中文展示文案 → 内部状态 id（用于从日志中文状态回读解析；最终以结构化结果为准）
REVERSE_STATUS_TEXT = {
    "成功": "success", "已完成": "already_done", "已完成（无需清理）": "already_clean",
    "已完成（无需变更）": "unchanged", "等待中": "pending", "运行中": "running",
    "计划执行": "planned", "试运行预览": "dry_run", "只读检查": "read_only",
    "跳过（时间窗口外）": "skipped_out_of_window", "跳过（次数不足）": "skipped_insufficient_times",
    "跳过（无免费次数）": "skipped_no_free", "跳过（未找到入口）": "skipped_no_entry",
    "跳过（无可用消耗）": "skipped_no_cost", "跳过（界面无此项）": "skipped_ui_absent",
    "跳过（勾选隔离失败）": "skipped_isolate_failed", "跳过（部分校验未通过）": "skipped_verify_partial",
    "跳过（前置步骤未就绪）": "skipped_dependency", "跳过（已满级）": "max_level",
    "未执行（未实机验证）": "gated", "未执行（界面未校准）": "gated_ui_uncalibrated",
    "未执行（付费项，禁止）": "gated_paid", "未执行（付费/购买项，禁止）": "blocked_paid",
    "未执行（校验未通过）": "blocked", "失败": "failed", "失败（等待超时）": "timeout",
    "失败（校验未通过）": "verify_failed", "失败（安全校验拦截）": "safety_violation",
    "检测到顶号（待恢复）": "relogin_detected", "失败（顶号恢复失败）": "relogin_failed",
    "服务器维护中": "maintenance", "已停止": "stopped", "运行异常": "failed",
}


def status_from_label(label):
    """日志中文状态回读：返回内部状态 id；未知返回 None。"""
    s = str(label or "").strip()
    if s in REVERSE_STATUS_TEXT:
        return REVERSE_STATUS_TEXT[s]
    for k, v in STATUS_TEXT.items():
        if v == s:
            return k
    return None


def status_label(status, default="未知状态"):
    """内部状态 id → 中文展示文案（保留内部 id 不变）。"""
    if status is None:
        return "等待中"
    s = str(status)
    if s in STATUS_TEXT:
        return STATUS_TEXT[s]
    if s.startswith("skipped_"):
        return f"跳过（{s[len('skipped_'):]}）"
    if s.startswith("blocked_"):
        return f"未执行（{s[len('blocked_'):]}）"
    if s.startswith("gated_"):
        return f"未执行（{s[len('gated_'):]}）"
    if s.startswith("no_"):
        return f"跳过（{s[len('no_'):]}）"
    return f"{default}（{s}）"


def mode_label(mode):
    return MODE_TEXT.get(str(mode), "真实运行" if str(mode) == "real" else str(mode))


def job_status_label(status):
    return JOB_STATUS_TEXT.get(str(status), status_label(status))


def status_counts_text(counts):
    """把 {内部状态id: 数量} 转为 {中文状态: 数量}（仅展示用）。"""
    out = {}
    for k, v in (counts or {}).items():
        label = status_label(k)
        out[label] = out.get(label, 0) + (v if isinstance(v, int) else 0)
    return out


def self_test():
    details = []
    ok = True

    def check(cond, msg):
        nonlocal ok
        if cond:
            details.append(msg)
        else:
            ok = False
            details.append("FAIL: " + msg)

    required = [
        "success", "already_done", "already_clean", "skipped_out_of_window",
        "skipped_insufficient_times", "skipped_no_entry", "skipped_no_free",
        "skipped_no_cost", "skipped_ui_absent", "skipped_isolate_failed",
        "gated", "gated_paid", "gated_ui_uncalibrated", "blocked_paid",
        "failed", "relogin_detected", "maintenance", "read_only", "max_level",
    ]
    check(all(k in STATUS_TEXT for k in required), "关键状态均有中文展示映射")
    check(STATUS_TEXT["success"] == "成功" and STATUS_TEXT["already_done"] == "已完成"
          and STATUS_TEXT["skipped_out_of_window"] == "跳过（时间窗口外）"
          and STATUS_TEXT["skipped_insufficient_times"] == "跳过（次数不足）"
          and "付费" in STATUS_TEXT["gated_paid"] and STATUS_TEXT["failed"] == "失败",
          "示例对照表：成功/已完成/跳过（时间窗口外）/跳过（次数不足）/未执行（付费）/失败")
    check(all(any("\u4e00" <= ch <= "\u9fff" for ch in str(v)) for v in STATUS_TEXT.values()),
          "所有展示文案包含中文")
    check(status_label("some_new_success") == "未知状态（some_new_success）"
          and status_label("skipped_new_case").startswith("跳过（"),
          "未知状态保留内部 id 并给出中文兜底")
    check(mode_label("dry_run") == "试运行预览" and mode_label("real") == "真实运行"
          and job_status_label("done") == "已完成"
          and "暂停" in job_status_label("paused") and "接管" in job_status_label("paused")
          and status_counts_text({"success": 2, "failed": 1})
          == {"成功": 2, "失败": 1},
          "模式/任务状态（含已暂停/接管中）/状态计数展示映射一致")
    return ok, details
