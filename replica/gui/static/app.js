(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const LAYOUT_KEY = "replica_gui_layout_v1";
  const OPTS_KEY = "replica_gui_opts_v1";

  const state = {
    boot: null,
    steps: [],
    links: null,
    dirty: false,
    jobId: null,
    job: null,
    nextSeq: 0,
    pollTimer: null,
    shotsKey: "",
    dragIndex: -1,
    taskConfig: null,
    schedule: null,
    history: [],
    lastJobStatus: null,
    spending: null,
    spendingPlan: null,
  };

  const STATUS_TEXT = {
    queued: "排队中",
    running: "运行中",
    paused: "已暂停（接管中）",
    done: "已完成",
    failed: "运行异常",
    stopped: "已停止",
  };
  let STATUS_TABLE = Object.assign({}, STATUS_TEXT);
  let JOB_STATUS_TABLE = Object.assign({}, STATUS_TEXT);
  let MODE_TABLE = { dry_run: "试运行预览", real: "真实运行" };

  function statusLabel(st) {
    if (st === null || st === undefined || st === "") return "等待中";
    const k = String(st);
    if (STATUS_TABLE[k]) return STATUS_TABLE[k];
    if (k.startsWith("skipped_")) return "跳过（" + k.slice(8) + "）";
    if (k.startsWith("blocked_")) return "未执行（" + k.slice(8) + "）";
    if (k.startsWith("gated_")) return "未执行（" + k.slice(6) + "）";
    if (k.startsWith("no_")) return "跳过（" + k.slice(3) + "）";
    return "未知状态（" + k + "）";
  }
  function jobStatusLabel(st) { return JOB_STATUS_TABLE[String(st)] || statusLabel(st); }
  function modeLabel(m) { return MODE_TABLE[String(m)] || (m === "dry_run" ? "试运行预览" : "真实运行"); }
  function stepLabel(id) {
    const st = (state.steps || []).find((x) => x.id === id);
    if (st && st.label) return st.label;
    const bs = ((state.boot && state.boot.steps) || []).concat((state.boot && state.boot.optional_steps) || []);
    const hit = bs.find((x) => x.id === id);
    return (hit && hit.label) || id;
  }
  function accountLabel(label) {
    const s = String(label || "");
    const m = s.match(/^account_(\d+)$/);
    return m ? ("账号 " + m[1]) : (s || "-");
  }

  // 控制台窗口心跳 + 重复标签页聚焦/复用（同一浏览器内已有窗口时不再重复开）
  function setupPresence() {
    const TAB_ID = Math.random().toString(36).slice(2) + Date.now().toString(36);
    const ping = () => {
      try {
        fetch("/api/presence", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
          keepalive: true,
        }).catch(() => {});
      } catch (e) { /* ignore */ }
    };
    ping();
    setInterval(ping, 2500);
    if (!("BroadcastChannel" in window)) return;
    try {
      const ch = new BroadcastChannel("readouluo_gui_tabs");
      let dup = false;
      ch.onmessage = (ev) => {
        const d = ev.data || {};
        if (d.type === "ping" && d.id !== TAB_ID) {
          try { window.focus(); } catch (e) { /* ignore */ }
          ch.postMessage({ type: "pong", id: TAB_ID, to: d.id });
        } else if (d.type === "pong" && d.to === TAB_ID && d.id !== TAB_ID && !dup) {
          dup = true;
          toast("控制台已在另一个窗口打开，已切换到已有窗口", "ok", 4500);
          setTimeout(() => { try { window.close(); } catch (e) { /* ignore */ } }, 350);
        }
      };
      ch.postMessage({ type: "ping", id: TAB_ID });
    } catch (e) { /* ignore */ }
  }

  function showWindowChecked() {
    const el = $("optShowWindow");
    return el ? !!el.checked : true;
  }

  function toast(msg, kind = "", ms = 3400) {
    const el = $("toast");
    el.textContent = msg;
    el.className = "toast " + (kind || "");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => { el.className = "toast hidden"; }, ms);
  }

  function setConn(ok) {
    const el = $("connBadge");
    if (ok) {
      el.textContent = "本地服务已连接";
      el.className = "badge badge-ok";
    } else {
      el.textContent = "本地服务未连接";
      el.className = "badge badge-bad";
    }
  }

  async function api(path, opts = {}) {
    const init = Object.assign({ headers: {} }, opts);
    if (init.body && !init.headers["Content-Type"]) {
      init.headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(path, init);
    let data = null;
    try { data = await resp.json(); } catch (e) { data = { ok: false, error: `接口请求失败（状态码 ${resp.status}）` }; }
    if (!resp.ok || data.ok === false) {
      throw new Error((data && data.error) || `接口请求失败（状态码 ${resp.status}）`);
    }
    return data;
  }

  function maskLink(url) {
    let s = String(url || "").trim();
    s = s.replace(/([?&](?:token|sign|access_token|auth|password|pwd)=)[^&#]*/gi, "$1***");
    if (s.length > 110) s = s.slice(0, 107) + "...";
    return s;
  }

  function parseLinksClient(text) {
    const urls = [];
    const seen = new Set();
    for (const tok of String(text || "").replace(/^\ufeff/, "").split(/\s+/)) {
      if (!tok.toLowerCase().startsWith("http")) continue;
      const parts = tok.split("://");
      if (parts.length < 2) continue;
      const cands = [parts[0] + "://" + parts[1]];
      for (let i = 2; i < parts.length; i++) {
        if (parts[i]) cands.push("https://" + parts[i]);
      }
      for (const u of cands) {
        if (!seen.has(u)) { seen.add(u); urls.push(u); }
      }
    }
    return urls;
  }

  function statusKind(st) {
    if (st === "running") return "run";
    if (["success", "executed", "already_done", "already_clean", "unchanged", "read_only", "probe_only", "planned"].includes(st)) return "ok";
    if (["failed", "timeout", "verify_failed", "safety_violation", "skipped_dependency"].includes(st)) return "bad";
    if (st === "pending") return "muted";
    if (st === "gated" || st === "gated_paid" || st === "dry_run" || st === "no_items" || st === "blocked" || st === "absent" || String(st).startsWith("skipped")) return "warn";
    return "muted";
  }

  function saveLayout() {
    try {
      const checked = {};
      for (const s of state.steps) checked[s.id] = !!s.checked;
      localStorage.setItem(LAYOUT_KEY, JSON.stringify({
        order: state.steps.map((s) => s.id),
        checked,
      }));
    } catch (e) { /* ignore */ }
  }

  function loadLayout() {
    try { return JSON.parse(localStorage.getItem(LAYOUT_KEY) || "null"); } catch (e) { return null; }
  }

  function numVal(id, fallback) {
    const v = Number($(id).value);
    return Number.isFinite(v) ? v : fallback;
  }

  function saveOpts() {
    try {
      localStorage.setItem(OPTS_KEY, JSON.stringify({
        show_window: showWindowChecked(),
        channel: $("optChannel").value || "",
        account_switch: $("optSwitch").checked,
        step_interval_s: numVal("optStepInterval", 0),
        entry_retries: Math.round(numVal("optEntryRetries", 2)),
        entry_retry_delay_s: numVal("optEntryDelay", 5),
      }));
    } catch (e) { /* ignore */ }
  }

  // ── 链接文件 ──
  function renderAccounts(accounts) {
    const ul = $("accountsList");
    ul.textContent = "";
    if (!accounts || !accounts.length) {
      const li = document.createElement("li");
      li.className = "empty-line";
      li.textContent = "未解析到链接（每行一条以 https:// 开头）";
      ul.appendChild(li);
      return;
    }
    for (const a of accounts) {
      const li = document.createElement("li");
      const idx = document.createElement("span");
      idx.className = "acc-idx";
      idx.textContent = accountLabel(a.label || `account_${String(a.index).padStart(2, "0")}`);
      const url = document.createElement("span");
      url.className = "acc-url";
      url.textContent = a.masked || maskLink(a.url || "");
      li.append(idx, url);
      ul.appendChild(li);
    }
  }

  function renderAccountsFromText(text) {
    const urls = parseLinksClient(text);
    renderAccounts(urls.map((u, i) => ({
      index: i + 1,
      label: `account_${String(i + 1).padStart(2, "0")}`,
      masked: maskLink(u),
    })));
    $("linksMeta").textContent = `等待保存 · ${urls.length} 个账号`;
  }

  function applyLinks(links, keepSavedLabel = false) {
    state.links = links;
    $("linksInput").value = links.content || "";
    state.dirty = false;
    state.links = links;
    $("linksMeta").textContent = links.exists
      ? `${links.name} · ${links.accounts_total} 个账号`
      : `${links.name}（尚未创建）`;
    renderAccounts(links.accounts || []);
    if (!keepSavedLabel) {
      const el = $("linksSaved");
      el.textContent = links.exists ? "已加载" : "未创建";
      el.className = "save-state";
    }
  }

  async function saveLinks(silent = false) {
    try {
      const content = $("linksInput").value;
      const data = await api("/api/links", { method: "POST", body: JSON.stringify({ content }) });
      applyLinks(data.links);
      const el = $("linksSaved");
      el.textContent = `已保存 · ${data.links.accounts_total} 个账号`;
      el.className = "save-state saved";
      if (!silent) toast(`链接.txt 已保存，解析 ${data.links.accounts_total} 个账号`, "ok");
      return true;
    } catch (e) {
      toast("保存失败: " + e.message, "error", 5000);
      return false;
    }
  }

  async function reloadLinks() {
    if (state.dirty && !confirm("放弃未保存修改并从磁盘重新载入链接.txt？")) return;
    try {
      const data = await api("/api/links");
      applyLinks(data.links);
      toast("已重新载入链接.txt", "ok");
    } catch (e) {
      toast("载入失败: " + e.message, "error");
    }
  }

  // ── 步骤勾选与排序 ──
  function selectedIds() {
    return state.steps.filter((s) => s.checked).map((s) => s.id);
  }

  const STEP_GROUPS = {
    entry: ["prep", "准备"], clear_popups: ["prep", "准备"],
    daily_login: ["daily", "每日必做"], hunshou: ["daily", "每日必做"], texun: ["daily", "每日必做"],
    worldboss: ["daily", "每日必做"], money_tree_free: ["daily", "每日必做"], sign: ["daily", "每日必做"],
    mail: ["daily", "每日必做"], active_chests: ["daily", "每日必做"], activity_tabs: ["daily", "每日必做"],
    resource_recover: ["daily", "每日必做"],
    world_boss_challenge: ["battle", "副本挑战"], soul_road_normal: ["battle", "副本挑战"],
    soul_road_hard: ["battle", "副本挑战"], soul_road_battle: ["battle", "副本挑战"],
    tangmen_readonly: ["battle", "副本挑战"], soulpray: ["battle", "副本挑战"], soultrial: ["battle", "副本挑战"],
    kfboss: ["battle", "副本挑战"], divpvp: ["battle", "副本挑战"], arena: ["battle", "副本挑战"],
    killcity: ["battle", "副本挑战"], college_trial: ["battle", "副本挑战"], seagod_trial: ["battle", "副本挑战"],
    ring_decompose: ["battle", "副本挑战"],
    backpack_cleanup: ["clean", "整理清理"], equip_onekey_wear: ["growth", "装备养成"],
    equip_enhance: ["growth", "装备养成"], suit_upgrade: ["growth", "装备养成"], suit_enhance: ["growth", "装备养成"],
    equip_compose: ["growth", "装备养成"], artifact_enhance: ["growth", "装备养成"],
    affinity_up: ["growth", "装备养成"], talent_learn: ["growth", "装备养成"], role_up: ["growth", "装备养成"],
    hunyin_decompose: ["growth", "装备养成"], ring_enhance: ["growth", "装备养成"],
    honor_exchange: ["benefit", "权益领取"], allowance_subsidy: ["benefit", "权益领取"],
    daily_gift: ["benefit", "权益领取"], alliance_treasury_box: ["benefit", "权益领取"],
    auction_buy: ["paidopt", "付费可选（默认关闭）"], buy_challenge_times: ["paidopt", "付费可选（默认关闭）"],
    paid_revive: ["paidopt", "付费可选（默认关闭）"], buy_fatigue: ["paidopt", "付费可选（默认关闭）"],
    pay_pray: ["paidopt", "付费可选（默认关闭）"],
  };
  function stepGroup(id) {
    const g = STEP_GROUPS[id] || ["other", "其它"];
    return { key: g[0], label: g[1] };
  }

  function renderStepsCount() {
    const n = state.steps.filter((s) => s.checked).length;
    $("stepsCount").textContent = `已勾选 ${n} / ${state.steps.length} 步`;
    updateStepsProgress();
  }

  function updateStepsProgress() {
    const total = state.steps.length || 1;
    const job = state.job;
    const jobSteps = job && Array.isArray(job.steps) ? job.steps : [];
    const jobById = new Map(jobSteps.map((x) => [x.id, x]));
    let overallDone = 0;
    const groupStats = {};
    state.steps.forEach((s) => {
      const g = stepGroup(s.id).key;
      if (!groupStats[g]) groupStats[g] = { total: 0, done: 0, checked: 0 };
      groupStats[g].total += 1;
      if (s.checked) groupStats[g].checked += 1;
      const js = jobById.get(s.id);
      if (job && job.running !== undefined) {
        if (js && js.status && js.status !== "pending") { groupStats[g].done += 1; overallDone += 1; }
      } else if (s.checked) {
        groupStats[g].done += 1; overallDone += 1;
      }
    });
    const bar = $("stepsProgressBar");
    if (bar) bar.style.width = Math.round((overallDone / total) * 100) + "%";
    document.querySelectorAll("#stepsList .step-group").forEach((el) => {
      const g = el.dataset.group;
      const st = groupStats[g] || { total: 0, done: 0, checked: 0 };
      const prog = el.querySelector(".g-progress");
      if (prog) prog.textContent = job ? `${st.done}/${st.total}` : `${st.checked}/${st.total}`;
    });
  }

  function highlightCurrentStep() {
    const job = state.job;
    const cur = job && job.running ? job.current_step : "";
    document.querySelectorAll("#stepsList .step-item").forEach((el) => {
      el.classList.toggle("current", !!cur && el.dataset.stepId === cur);
    });
  }

  function moveStep(from, to) {
    if (from < 0 || to < 0 || from >= state.steps.length || to >= state.steps.length || from === to) return;
    const arr = state.steps;
    const item = arr.splice(from, 1)[0];
    arr.splice(to, 0, item);
    saveLayout();
    renderSteps();
    renderStepsCount();
    if (!state.job || !state.job.running) renderStatusPreview();
  }

  function renderSteps() {
    const ol = $("stepsList");
    ol.textContent = "";
    let lastGroup = "";
    state.steps.forEach((s, i) => {
      const grp = stepGroup(s.id);
      if (grp.key !== lastGroup) {
        lastGroup = grp.key;
        const gh = document.createElement("li");
        gh.className = "step-group";
        gh.dataset.group = grp.key;
        const gl = document.createElement("span");
        gl.textContent = grp.label;
        const gp = document.createElement("span");
        gp.className = "g-progress";
        gh.append(gl, gp);
        ol.appendChild(gh);
      }
      const li = document.createElement("li");
      li.className = "step-item" + (s.checked ? "" : " unchecked") + (s.paid ? " paid" : "");
      li.draggable = true;
      li.dataset.index = String(i);
      li.dataset.stepId = s.id;

      const handle = document.createElement("span");
      handle.className = "handle";
      handle.textContent = "⋮⋮";
      handle.title = "拖拽排序";

      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = !!s.checked;
      cb.setAttribute("aria-label", `勾选步骤 ${s.label || s.id}`);
      cb.addEventListener("change", () => {
        s.checked = cb.checked;
        li.classList.toggle("unchecked", !s.checked);
        saveLayout();
        renderStepsCount();
        if (!state.job || !state.job.running) renderStatusPreview();
      });

      const order = document.createElement("span");
      order.className = "step-order";
      order.textContent = `${i + 1}.`;

      const main = document.createElement("div");
      main.className = "step-main";
      const title = document.createElement("div");
      title.className = "step-title";
      const id = document.createElement("span");
      id.className = "step-id";
      id.textContent = s.label || s.id;
      id.title = s.id;
      title.appendChild(id);
      if (s.prerequisite) {
        const t = document.createElement("span");
        t.className = "tag t-pre";
        t.textContent = "前置";
        title.appendChild(t);
      }
      if (s.read_only) {
        const t = document.createElement("span");
        t.className = "tag t-readonly";
        t.textContent = "只读";
        title.appendChild(t);
      }
      if (s.gated) {
        const t = document.createElement("span");
        t.className = "tag t-gated";
        t.textContent = "未验证";
        title.appendChild(t);
      }
      if (s.optional) {
        const t = document.createElement("span");
        t.className = "tag t-optional";
        t.textContent = "可选";
        title.appendChild(t);
      }
      main.append(title);
      if (s.paid) {
        const note = document.createElement("div");
        note.className = "step-note";
        const cfg = state.spending;
        let gate = "需开启钻石消费许可";
        if (cfg && cfg.enabled) {
          const it = ((state.spendingPlan && state.spendingPlan.items) || []).find((x) => x.key === s.spend_key);
          gate = (it && !it.configured) ? ("需配置：" + ((it.missing || []).join("、") || "上限")) : "可启用（受上限约束）";
        }
        note.textContent = `付费项，需设置预算 · ${gate}`;
        note.title = `${s.note || "付费项，需设置预算"} · ${gate}`;
        main.appendChild(note);
      }

      const move = document.createElement("div");
      move.className = "step-move";
      const up = document.createElement("button");
      up.type = "button";
      up.textContent = "↑";
      up.title = "上移";
      up.disabled = i === 0;
      up.addEventListener("click", (e) => { e.stopPropagation(); moveStep(i, i - 1); });
      const down = document.createElement("button");
      down.type = "button";
      down.textContent = "↓";
      down.title = "下移";
      down.disabled = i === state.steps.length - 1;
      down.addEventListener("click", (e) => { e.stopPropagation(); moveStep(i, i + 1); });
      move.append(up, down);

      li.addEventListener("dragstart", (e) => {
        state.dragIndex = i;
        li.classList.add("dragging");
        e.dataTransfer.effectAllowed = "move";
        try { e.dataTransfer.setData("text/plain", String(i)); } catch (err) { /* ignore */ }
      });
      li.addEventListener("dragend", () => {
        li.classList.remove("dragging");
        document.querySelectorAll(".step-item.drag-over").forEach((el) => el.classList.remove("drag-over"));
        state.dragIndex = -1;
      });
      li.addEventListener("dragover", (e) => {
        if (state.dragIndex < 0) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = "move";
        li.classList.add("drag-over");
      });
      li.addEventListener("dragleave", () => li.classList.remove("drag-over"));
      li.addEventListener("drop", (e) => {
        e.preventDefault();
        const from = state.dragIndex;
        const to = i;
        li.classList.remove("drag-over");
        if (from >= 0 && from !== to) moveStep(from, to);
      });

      li.append(handle, cb, order, main, move);
      ol.appendChild(li);
    });
    updateStepsProgress();
    highlightCurrentStep();
  }

  // ── 逐步状态 ──
  function splitStatusText(full) {
    const s = String(full || "").trim();
    const m = s.match(/^([^（(]*)(.*)$/);
    const main = (m && m[1] ? m[1] : s).trim();
    const sub = (m && m[2] ? m[2] : "").trim();
    return { main: main || s, sub };
  }

  function makeStatusRow(index, st) {
    const row = document.createElement("div");
    row.className = "st-row" + (st.status === "running" ? " running" : "");
    const idx = document.createElement("span");
    idx.className = "st-idx";
    idx.textContent = `${index + 1}`;
    const id = document.createElement("span");
    id.className = "st-id";
    id.textContent = st.label || stepLabel(st.id);
    id.title = st.id;
    const acc = document.createElement("span");
    acc.className = "st-acc";
    acc.textContent = st.account ? accountLabel(st.account) : "-";
    const fullText = st.status_text || (st.status === "running" ? "执行中" : statusLabel(st.status || "pending"));
    const parts = splitStatusText(fullText);
    const statusCell = document.createElement("div");
    statusCell.className = "st-status";
    statusCell.title = fullText;
    const badge = document.createElement("span");
    badge.className = "badge badge-" + statusKind(st.status);
    badge.textContent = parts.main;
    badge.title = fullText;
    statusCell.appendChild(badge);
    if (parts.sub) {
      const sub = document.createElement("span");
      sub.className = "st-sub";
      sub.textContent = parts.sub;
      sub.title = fullText;
      statusCell.appendChild(sub);
    }
    const elapsed = document.createElement("span");
    elapsed.className = "st-elapsed";
    elapsed.textContent = (st.elapsed_s === null || st.elapsed_s === undefined) ? "-" : `${st.elapsed_s}s`;
    const reason = document.createElement("span");
    reason.className = "st-reason";
    reason.textContent = st.reason || "";
    reason.title = st.reason || "";
    row.append(idx, id, acc, statusCell, elapsed, reason);
    return row;
  }

  function renderStatusPreview() {
    const box = $("stepsStatus");
    box.textContent = "";
    const sel = state.steps.filter((s) => s.checked);
    $("statusSummaryMeta").textContent = `未运行 · 已勾选 ${sel.length} 步`;
    if (!sel.length) {
      const p = document.createElement("p");
      p.className = "empty-state";
      p.textContent = "尚未勾选步骤，或尚未启动运行。";
      box.appendChild(p);
      return;
    }
    sel.forEach((s, i) => {
      box.appendChild(makeStatusRow(i, {
        id: s.id, label: s.label, status: "pending", account: "", elapsed_s: null,
        reason: s.gated ? "未实机验证，默认不执行" : "等待运行",
      }));
    });
  }

  function renderStepsStatus(job) {
    const box = $("stepsStatus");
    box.textContent = "";
    const steps = job.steps || [];
    let done = 0, failed = 0;
    for (const st of steps) {
      if (st.status && st.status !== "pending") done++;
      if (st.ok === false) failed++;
    }
    $("statusSummaryMeta").textContent = `${job.status_text || jobStatusLabel(job.status)} · 已处理 ${done}/${steps.length} · 失败 ${failed}` +
      (job.browser_open ? " · 游戏窗口保持打开" : "");
    let activeAssigned = false;
    steps.forEach((st, i) => {
      let view = st;
      if (st.status === "running") {
        activeAssigned = true;
        view = Object.assign({}, st, {
          status: "running",
          reason: job.paused ? "已暂停（接管中），等待继续..." : (st.reason || "正在执行..."),
        });
      } else if (job.running && !job.paused && st.status === "pending" && !activeAssigned) {
        view = Object.assign({}, st, { status: "running", reason: st.reason || "等待执行..." });
        activeAssigned = true;
      }
      box.appendChild(makeStatusRow(i, view));
    });
  }

  // ── 汇总 ──
  function sumCard(k, v, cls = "") {
    const div = document.createElement("div");
    div.className = "sum-card";
    const kk = document.createElement("span");
    kk.className = "k";
    kk.textContent = k;
    const vv = document.createElement("span");
    vv.className = "v " + cls;
    vv.textContent = v;
    div.append(kk, vv);
    return div;
  }

  function renderSummary(job) {
    const box = $("summaryBody");
    box.textContent = "";
    $("summaryMode").textContent = job.mode_text || modeLabel(job.mode);
    const s = job.summary;
    if (!s) {
      box.className = "summary-body empty";
      box.textContent = job.running ? "运行中，结束后这里会显示本次汇总..." : "暂无汇总";
      return;
    }
    box.className = "summary-body";
    const failedMode = !s.ok;
    const cards = document.createElement("div");
    cards.className = "sum-cards";
    const resultText = job.status === "stopped" ? "已停止（部分）" : (s.ok ? "通过" : "存在失败");
    cards.appendChild(sumCard("结果", resultText, s.ok ? "ok" : (job.status === "stopped" ? "warn" : "bad")));
    cards.appendChild(sumCard("总步数", String(s.steps_total ?? 0)));
    cards.appendChild(sumCard("成功", String(s.steps_ok ?? 0), "ok"));
    cards.appendChild(sumCard("失败", String(s.steps_failed ?? 0), (s.steps_failed || 0) > 0 ? "bad" : ""));
    cards.appendChild(sumCard("已领过", String(s.steps_already_done ?? 0), "warn"));
    cards.appendChild(sumCard("耗时", `${Number(s.elapsed_s ?? job.elapsed_s ?? 0).toFixed(1)}s`));
    if (s.accounts_total !== undefined) {
      cards.appendChild(sumCard("账号", `${s.accounts_ok ?? 0}/${s.accounts_total ?? 0}`,
        (s.accounts_failed || 0) > 0 ? "bad" : "ok"));
    }
    box.appendChild(cards);

    if (s.failed_ids && s.failed_ids.length) {
      const p = document.createElement("div");
      p.className = "sum-note fail";
      p.textContent = `失败步骤：${s.failed_ids.map(stepLabel).join("、")}`;
      box.appendChild(p);
    }
    if (s.failed_accounts && s.failed_accounts.length) {
      const p = document.createElement("div");
      p.className = "sum-note fail";
      p.textContent = `失败账号：${s.failed_accounts.join(", ")}`;
      box.appendChild(p);
    }
    if (s.reason) {
      const p = document.createElement("div");
      p.className = "sum-note fail";
      p.textContent = `原因：${s.reason}`;
      box.appendChild(p);
    }
    if (s.status_counts && Object.keys(s.status_counts).length) {
      const wrap = document.createElement("div");
      wrap.className = "counts";
      for (const [k, v] of Object.entries(s.status_counts)) {
        const chip = document.createElement("span");
        chip.className = "count-chip";
        const b = document.createElement("b");
        b.textContent = String(v);
        chip.append(`${statusLabel(k)} `, b);
        wrap.appendChild(chip);
      }
      box.appendChild(wrap);
    }
    const accounts = Array.isArray(s.accounts) ? s.accounts : [];
    if (accounts.length > 1) {
      const table = document.createElement("table");
      table.className = "acc-table";
      const thead = document.createElement("thead");
      const trh = document.createElement("tr");
      for (const h of ["账号", "结果", "步骤", "失败", "已领过", "耗时", "失败项"]) {
        const th = document.createElement("th");
        th.textContent = h;
        trh.appendChild(th);
      }
      thead.appendChild(trh);
      const tbody = document.createElement("tbody");
      for (const a of accounts) {
        const tr = document.createElement("tr");
        const cells = [
          accountLabel(a.label || "-"),
          a.ok ? "通过" : "失败",
          `${a.steps_ok ?? 0}/${a.steps_total ?? 0}`,
          String(a.steps_failed ?? 0),
          String(a.steps_already_done ?? 0),
          `${Number(a.elapsed_s ?? 0).toFixed(1)}s`,
          (a.failed_ids || []).map(stepLabel).join("、") || "-",
        ];
        for (const c of cells) {
          const td = document.createElement("td");
          td.textContent = c;
          tr.appendChild(td);
        }
        tbody.appendChild(tr);
      }
      table.append(thead, tbody);
      box.appendChild(table);
    }
    const note = document.createElement("div");
    note.className = "sum-note";
    note.textContent = `输出目录：${job.out_dir_rel || job.out_dir}` +
      (job.error ? ` · 错误：${job.error}` : "") +
      (failedMode && job.status === "done" ? " · 请查看下方逐步状态与日志定位失败步骤" : "");
    box.appendChild(note);
  }

  // ── 定时运行 ──
  function renderSchedule(st) {
    state.schedule = st || null;
    if (!st) return;
    const cfg = st.config || {};
    $("optSchedEnabled").checked = !!cfg.enabled;
    if (document.activeElement !== $("schedTimes")) {
      $("schedTimes").value = (cfg.times || []).join(",");
    }
    if (document.activeElement !== $("schedMode")) {
      $("schedMode").value = cfg.mode === "dry_run" ? "dry_run" : "real";
    }
    const badge = $("schedMeta");
    badge.textContent = cfg.enabled ? "已开启" : "已关闭";
    badge.className = "meta";
    const parts = [];
    if (cfg.enabled) {
      const nr = (st.next_runs || []).map((x) => x.at);
      parts.push("下次运行：" + (nr.length ? nr.join(" | ") : "无"));
    } else {
      parts.push("下次运行：未开启");
    }
    parts.push("上次触发：" + (st.last_triggered_at || "从未"));
    if (st.last_job_id) parts.push("上次任务：" + st.last_job_id);
    if (st.last_error) parts.push("最近错误：" + st.last_error);
    parts.push("调度线程：" + (st.running ? "运行中" : "未运行"));
    parts.push("配置：" + (st.config_path || "-"));
    $("schedStatus").textContent = parts.join(" · ");
    const tail = st.log_tail || [];
    $("schedLog").textContent = tail.length ? tail.join("\n") : "暂无调度日志";
  }

  async function loadSchedule() {
    try {
      const st = await api("/api/schedule");
      renderSchedule(st);
    } catch (e) {
      $("schedMeta").textContent = "加载失败";
    }
  }

  async function saveSchedule() {
    const order = selectedIds();
    if (!order.length) {
      toast("请至少勾选 1 个步骤作为定时任务步骤", "error");
      return;
    }
    const body = {
      enabled: $("optSchedEnabled").checked,
      times: $("schedTimes").value.trim(),
      mode: $("schedMode").value,
      order,
      headless: !showWindowChecked(),
      channel: $("optChannel").value || "",
      account_switch: $("optSwitch").checked,
      step_interval_s: numVal("optStepInterval", 0),
      entry_retries: Math.round(numVal("optEntryRetries", 2)),
      entry_retry_delay_s: numVal("optEntryDelay", 5),
    };
    try {
      const st = await api("/api/schedule", { method: "POST", body: JSON.stringify(body) });
      renderSchedule(st);
      const cfg = st.config || {};
      toast("定时设置已保存（" + (cfg.enabled ? "已开启：" + (cfg.times || []).join(", ") : "未开启") + "）", "ok");
    } catch (e) {
      toast("保存定时设置失败: " + e.message, "error", 5000);
    }
  }

  // ── config task_checked 映射 ──
  function renderTaskConfig(tc) {
    state.taskConfig = tc || null;
    const meta = $("taskConfigMeta");
    const sumEl = $("taskCfgSummary");
    const mappedEl = $("taskCfgMapped");
    const unmappedEl = $("taskCfgUnmapped");
    mappedEl.textContent = "";
    unmappedEl.textContent = "";
    if (!tc || tc.error) {
      meta.textContent = "映射读取失败";
      sumEl.textContent = (tc && tc.error) || "";
      return;
    }
    meta.textContent = tc.found
      ? `${tc.config_path} · 任务勾选 ${tc.task_checked_total} 项`
      : "未找到 客户端/config.json（可填手动覆盖或放置配置文件后刷新）";
    sumEl.textContent =
      `已映射 ${tc.mapped_tasks || 0} 项 → ${tc.order_count || 0} 个步骤；` +
      `未映射 ${tc.unmapped_tasks || 0} 项（已列出并跳过）；` +
      `最终顺序 ${tc.effective_count || 0} 步${tc.override_used ? "（已手动覆盖）" : ""}`;
    if (!tc.found) {
      const p = document.createElement("p");
      p.className = "hint";
      p.textContent = "配置缺失：可将 config.json 放到 客户端/config.json 后刷新；当前仍可在上方输入手动覆盖步骤顺序。";
      mappedEl.appendChild(p);
      return;
    }
    if (!(tc.mapped || []).length) {
      const p = document.createElement("p");
      p.className = "hint";
      p.textContent = "没有已映射的任务勾选项。";
      mappedEl.appendChild(p);
    }
    for (const m of (tc.mapped || [])) {
      const row = document.createElement("div");
      row.className = "mapped-row";
      const name = document.createElement("span");
      name.className = "task-name";
      name.textContent = m.task;
      const arrow = document.createElement("span");
      arrow.className = "task-arrow";
      arrow.textContent = "→";
      row.append(name, arrow);
      for (const sid of (m.steps || [])) {
        const chip = document.createElement("span");
        chip.className = "step-chip";
        chip.textContent = stepLabel(sid);
        chip.title = sid;
        row.appendChild(chip);
      }
      if (m.note) {
        const note = document.createElement("span");
        note.className = "task-note";
        note.textContent = m.note;
        note.title = m.note;
        row.appendChild(note);
      }
      mappedEl.appendChild(row);
    }
    if ((tc.unmapped || []).length) {
      const head = document.createElement("div");
      head.className = "subhead";
      head.textContent = `未映射项（${tc.unmapped.length} 项，已明确跳过）`;
      unmappedEl.appendChild(head);
      for (const u of tc.unmapped) {
        const row = document.createElement("div");
        row.className = "unmapped-row";
        const name = document.createElement("span");
        name.className = "task-name";
        name.textContent = u.task;
        const st = document.createElement("span");
        st.className = "badge badge-warn";
        st.textContent = u.status_text || statusLabel(u.status || "unmapped");
        const reason = document.createElement("span");
        reason.className = "task-reason";
        reason.textContent = u.reason || "";
        reason.title = u.reason || "";
        row.append(name, st, reason);
        unmappedEl.appendChild(row);
      }
    }
  }

  async function loadTaskConfig(showToast = false) {
    const ov = $("taskOverrideInput").value.trim();
    try {
      const data = await api("/api/task-config" + (ov ? ("?override=" + encodeURIComponent(ov)) : ""));
      renderTaskConfig(data.task_config);
      if (showToast) toast("已刷新 config 映射", "ok");
      return data.task_config;
    } catch (e) {
      toast("映射解析失败: " + e.message, "error", 5000);
      return null;
    }
  }

  async function applyTaskConfig() {
    const tc = await loadTaskConfig(false);
    if (!tc) return;
    const eff = tc.effective_order || [];
    if (!eff.length) {
      toast("映射结果为空，无法应用（可填手动覆盖步骤）", "error");
      return;
    }
    const byId = new Map(state.steps.map((s) => [s.id, s]));
    const missing = eff.filter((id) => !byId.has(id));
    const next = [];
    for (const id of eff) {
      const s = byId.get(id);
      if (s) { s.checked = true; next.push(s); byId.delete(id); }
    }
    for (const s of state.steps) {
      if (byId.has(s.id)) { s.checked = false; next.push(s); }
    }
    state.steps = next;
    saveLayout();
    renderSteps();
    renderStepsCount();
    if (!state.job || !state.job.running) renderStatusPreview();
    toast(`已按映射勾选 ${eff.length} 步` +
      (tc.unmapped_tasks ? `，跳过 ${tc.unmapped_tasks} 个未映射项` : "") +
      (missing.length ? `，缺少 ${missing.length} 个步骤` : ""), "ok", 5000);
  }

  // ── 运行历史 ──
  function renderHistory() {
    const box = $("historyList");
    box.textContent = "";
    const items = state.history || [];
    $("historyMeta").textContent = `${items.length} 条`;
    if (!items.length) {
      const p = document.createElement("p");
      p.className = "hint";
      p.textContent = "暂无历史运行记录。";
      box.appendChild(p);
      return;
    }
    const table = document.createElement("table");
    table.className = "acc-table history-table";
    const thead = document.createElement("thead");
    const trh = document.createElement("tr");
    for (const h of ["时间", "来源", "模式", "结果", "步骤（成功/总）", "失败", "耗时", "钻石消费", "导出"]) {
      const th = document.createElement("th");
      th.textContent = h;
      trh.appendChild(th);
    }
    thead.appendChild(trh);
    const tbody = document.createElement("tbody");
    for (const it of items) {
      const tr = document.createElement("tr");
      const cells = [
        it.created_at || "-",
        it.source === "scheduled" ? "定时" : "手动",
        it.mode_text || modeLabel(it.mode),
        it.ok ? "通过" : "存在失败",
        `${it.steps_ok ?? 0}/${it.steps_total ?? 0}`,
        String(it.steps_failed ?? 0),
        `${Number(it.elapsed_s ?? 0).toFixed(1)}s`,
        (it.spend_total_diamonds || it.spend_count)
          ? `${it.spend_total_diamonds || 0} 钻 / ${it.spend_count || 0} 笔`
          : "0 钻",
      ];
      cells.forEach((c, idx) => {
        const td = document.createElement("td");
        if (idx === 3) {
          const b = document.createElement("span");
          b.className = "badge " + (it.ok ? "badge-ok" : "badge-bad");
          b.textContent = c;
          td.appendChild(b);
        } else {
          td.textContent = c;
        }
        tr.appendChild(td);
      });
      const tdOps = document.createElement("td");
      tdOps.className = "hist-ops";
      for (const [label, href] of [["JSON 报告", it.report_json_url], ["CSV 表格", it.report_csv_url], ["日志", it.log_url]]) {
        const a = document.createElement("a");
        a.className = "btn btn-sm btn-link";
        a.textContent = label;
        a.href = href || "#";
        a.title = `${it.out_dir_rel || it.key} · 下载${label}`;
        a.setAttribute("download", "");
        tdOps.appendChild(a);
      }
      const tdDir = document.createElement("div");
      tdDir.className = "hist-dir";
      tdDir.textContent = it.out_dir_rel || it.key;
      tdDir.title = tdDir.textContent;
      tdOps.appendChild(tdDir);
      tr.appendChild(tdOps);
      tbody.appendChild(tr);
    }
    table.append(thead, tbody);
    box.appendChild(table);
  }

  async function loadHistory() {
    try {
      const data = await api("/api/history?limit=50");
      state.history = data.history || [];
      renderHistory();
    } catch (e) {
      $("historyMeta").textContent = "加载失败";
    }
  }

  // ── 截图 ──
  function renderShots(job) {
    const shots = job.screenshots || [];
    $("shotsMeta").textContent = `${shots.length} 张`;
    const key = `${job.id}|` + shots.map((x) => `${x.path}@${x.mtime}`).join(",");
    if (key === state.shotsKey) return;
    state.shotsKey = key;
    const grid = $("shotsGrid");
    grid.textContent = "";
    if (!shots.length) {
      const p = document.createElement("p");
      p.className = "hint";
      p.textContent = job.running
        ? "运行中，截图生成后会自动显示..."
        : (job.mode === "dry_run" ? "试运行预览不启动浏览器，因此没有截图。" : "本次运行暂无步骤截图。");
      grid.appendChild(p);
      return;
    }
    for (const it of shots) {
      const a = document.createElement("a");
      a.className = "shot-card";
      a.href = it.url;
      a.target = "_blank";
      a.rel = "noopener";
      a.title = it.path;
      const thumb = document.createElement("div");
      thumb.className = "shot-thumb";
      const img = document.createElement("img");
      img.loading = "lazy";
      img.src = it.url;
      img.alt = it.name;
      thumb.appendChild(img);
      const cap = document.createElement("div");
      cap.className = "shot-cap";
      const step = document.createElement("span");
      step.className = "shot-step";
      step.textContent = it.account ? `${accountLabel(it.account)}/${stepLabel(it.step)}` : (it.step ? stepLabel(it.step) : "根目录");
      cap.append(step, ` · ${it.name}`);
      a.append(thumb, cap);
      a.addEventListener("click", (e) => {
        e.preventDefault();
        openLightbox(it);
      });
      grid.appendChild(a);
    }
  }

  function openLightbox(it) {
    $("lightboxImg").src = it.url;
    $("lightboxImg").alt = it.name;
    $("lightboxCap").textContent = `${it.account ? accountLabel(it.account) + " / " : ""}${it.step ? stepLabel(it.step) : "根目录"} / ${it.name}`;
    $("lightbox").classList.remove("hidden");
  }

  // ── 任务渲染与轮询 ──
  function appendLogs(logs) {
    if (!logs || !logs.length) return;
    const view = $("logView");
    const frag = document.createDocumentFragment();
    for (const item of logs) {
      const row = document.createElement("div");
      row.className = "log-line";
      const ts = document.createElement("span");
      ts.className = "log-t";
      ts.textContent = typeof item.t === "number" ? `${item.t.toFixed(1)}s` : "-";
      const msg = document.createElement("span");
      msg.className = "log-msg";
      msg.textContent = item.line || "";
      row.append(ts, msg);
      frag.appendChild(row);
    }
    view.appendChild(frag);
    if ($("autoScroll").checked) view.scrollTop = view.scrollHeight;
  }

  function renderJob(job) {
    if (!job) return;
    const running = !!job.running;
    const paused = job.status === "paused" || !!job.paused;
    const modeBadge = $("jobModeBadge");
    modeBadge.textContent = (job.mode_text || modeLabel(job.mode)) + " · " + (job.status_text || jobStatusLabel(job.status));
    modeBadge.className = "badge " + (
      job.status === "failed" ? "badge-bad" :
      job.status === "stopped" ? "badge-warn" :
      paused ? "badge-paused" :
      running ? "badge-run" :
      job.status === "done" ? "badge-ok" : "badge-muted"
    );
    const jobPill = $("jobPill");
    if (jobPill) {
      jobPill.textContent = paused ? "已暂停 · 接管中" : (job.status_text || jobStatusLabel(job.status));
      jobPill.className = modeBadge.className;
    }
    $("jobId").textContent = job.id;
    $("jobStatus").textContent = job.status_text || jobStatusLabel(job.status);
    $("jobElapsed").textContent = `${Number(job.elapsed_s || 0).toFixed(1)}s`;
    $("jobOutDir").textContent = job.out_dir_rel || job.out_dir || "-";
    $("btnDryRun").disabled = running;
    $("btnRealRun").disabled = running;
    $("btnPause").disabled = !running || paused || !!job.stop_requested;
    $("btnResume").disabled = !paused;
    $("btnStop").disabled = !running;
    $("btnStop").textContent = job.stop_requested ? "停止中..." : "停止";
    $("btnCloseBrowser").disabled = !job.browser_open;
    $("btnPause").textContent = job.pause_requested && !paused ? "暂停中..." : "暂停";
    renderLive(job);

    const jidEnc = job.id ? encodeURIComponent(job.id) : "";
    const setDl = (el, href, enabled) => {
      el.className = "btn btn-sm" + (enabled ? "" : " disabled-link");
      el.setAttribute("aria-disabled", enabled ? "false" : "true");
      if (enabled) {
        el.href = href;
        el.setAttribute("download", "");
      } else {
        el.removeAttribute("href");
        el.removeAttribute("download");
      }
    };
    setDl($("btnExportJson"), `/api/job/${jidEnc}/report?format=json`, !!jidEnc);
    setDl($("btnExportCsv"), `/api/job/${jidEnc}/report?format=csv`, !!jidEnc);
    setDl($("btnDownloadLog"), `/api/job/${jidEnc}/log`, !!jidEnc);

    const steps = job.steps || [];
    const done = steps.filter((s) => s.status && s.status !== "pending").length;
    const failed = steps.filter((s) => s.ok === false).length;
    const bar = $("progressBar");
    const pct = steps.length ? Math.round((done / steps.length) * 100) : 0;
    bar.style.width = pct + "%";
    bar.className = "progress-bar" + (!running && job.status === "done" && failed === 0 ? " done" : (!running && failed > 0 ? " failed" : ""));

    updateStepsProgress();
    highlightCurrentStep();
    renderStepsStatus(job);
    renderSummary(job);
    renderShots(job);
  }

  function renderLive(job) {
    const stepKey = job.current_step || "";
    $("liveStep").textContent = stepKey
      ? `${stepLabel(stepKey)}${job.current_step_label && job.current_step_label !== stepLabel(stepKey) ? "（" + job.current_step_label + "）" : ""}`
      : "-";
    const stateBits = [];
    stateBits.push(job.status_text || jobStatusLabel(job.status));
    if (job.paused) stateBits.push("已暂停·接管中（可在游戏窗口手动操作）");
    if (job.browser_open) stateBits.push("游戏窗口：已打开（跑完不自动关闭）");
    else if (job.show_window && job.mode === "real" && job.status === "done") stateBits.push("游戏窗口：已关闭");
    if (job.show_window && job.mode === "dry_run") stateBits.push("试运行预览不打开窗口");
    $("liveState").textContent = stateBits.join(" · ");
    $("liveState").title = stateBits.join(" · ");
    const shots = job.screenshots || [];
    const latest = job.latest_shot || (shots.length ? shots[shots.length - 1] : null);
    const img = $("liveShot");
    const empty = $("liveShotEmpty");
    const cap = $("liveShotCap");
    if (!latest) {
      img.classList.add("hidden");
      img.removeAttribute("src");
      empty.classList.remove("hidden");
      cap.textContent = job.running ? "等待第一张步骤截图..." : "";
      return;
    }
    empty.classList.add("hidden");
    img.classList.remove("hidden");
    const key = `${latest.url}|${latest.mtime}`;
    if (img.dataset.key !== key) {
      img.dataset.key = key;
      img.src = latest.url;
    }
    const where = latest.account ? `${accountLabel(latest.account)} / ` : "";
    cap.textContent = `最近截图：${where}${latest.step ? stepLabel(latest.step) : "根目录"} / ${latest.name}`;
    cap.title = cap.textContent;
  }

  async function jobAction(kind, okMsg) {
    if (!state.jobId) return;
    try {
      await api(`/api/job/${encodeURIComponent(state.jobId)}/${kind}`, { method: "POST", body: "{}" });
      if (okMsg) toast(okMsg, "ok");
      if (state.pollTimer) { clearTimeout(state.pollTimer); state.pollTimer = null; }
      state.pollTimer = setTimeout(pollJob, 250);
    } catch (e) {
      toast("操作失败: " + e.message, "error", 4500);
    }
  }

  async function pollJob() {
    if (!state.jobId) return;
    try {
      const data = await api(`/api/job/${encodeURIComponent(state.jobId)}?since=${state.nextSeq}`);
      const job = data.job;
      appendLogs(job.logs);
      state.nextSeq = job.next_seq;
      state.job = job;
      setConn(true);
      const prevStatus = state.lastJobStatus;
      state.lastJobStatus = job.status;
      renderJob(job);
      if (job.running) {
        state.pollTimer = setTimeout(pollJob, job.paused ? 500 : 700);
      } else if (job.browser_open) {
        state.pollTimer = setTimeout(pollJob, 1200);
      } else {
        state.pollTimer = null;
        if (prevStatus !== job.status) {
          loadHistory();
          loadSchedule();
        }
      }
    } catch (e) {
      setConn(false);
      state.pollTimer = setTimeout(pollJob, 1800);
    }
  }

  async function attachJob(jobId, resetView, preJob = null) {
    if (state.pollTimer) { clearTimeout(state.pollTimer); state.pollTimer = null; }
    state.jobId = jobId;
    state.job = preJob;
    state.nextSeq = preJob ? preJob.next_seq : 0;
    state.shotsKey = "";
    if (resetView) {
      $("logView").textContent = "";
    }
    if (preJob) {
      renderJob(preJob);
    }
    await pollJob();
  }

  // ── 钻石消费许可（总开关默认关闭 + 逐项上限 + 风险提示 + 运行前确认） ──
  function intField(id) {
    const n = parseInt(($(id) && $(id).value) || "0", 10);
    return Number.isFinite(n) && n > 0 ? n : 0;
  }

  function fillSpendingForm(cfg) {
    if (!cfg) return;
    const a = cfg.auction || {};
    $("spAuctionWhitelist").value = (a.whitelist || []).join(",");
    $("spAuctionMaxUnit").value = a.max_unit_price || 0;
    $("spAuctionBudget").value = a.daily_budget || 0;
    $("spAuctionMaxItems").value = a.max_items || 0;
    const c = cfg.challenge_times || {};
    $("spChallengeTimes").value = c.max_times_per_day || 0;
    $("spChallengeDiamonds").value = c.max_diamonds || 0;
    const r = cfg.revive || {};
    $("spReviveTimes").value = r.max_times_per_day || 0;
    $("spReviveOnce").value = r.max_diamonds_once || 0;
    const f = cfg.fatigue || {};
    $("spFatiguePoints").value = f.max_points_per_day || 0;
    $("spFatiguePrice").value = f.price_per_point || 0;
    const pp = cfg.pay_pray || {};
    $("spPrayTimes").value = pp.max_times_per_day || 0;
    $("spPrayPrice").value = pp.price_per_time || 0;
  }

  function collectSpendingConfig() {
    const cur = state.spending || {};
    const wl = $("spAuctionWhitelist").value.split(/[,，\n]/).map((x) => x.trim()).filter(Boolean);
    return {
      enabled: !!$("spendEnabled").checked,
      risk_ack: !!cur.risk_ack,
      auction: {
        whitelist: wl,
        max_unit_price: intField("spAuctionMaxUnit"),
        daily_budget: intField("spAuctionBudget"),
        max_items: intField("spAuctionMaxItems"),
      },
      challenge_times: {
        max_times_per_day: intField("spChallengeTimes"),
        max_diamonds: intField("spChallengeDiamonds"),
      },
      revive: { max_times_per_day: intField("spReviveTimes"), max_diamonds_once: intField("spReviveOnce") },
      fatigue: { max_points_per_day: intField("spFatiguePoints"), price_per_point: intField("spFatiguePrice") },
      pay_pray: { max_times_per_day: intField("spPrayTimes"), price_per_time: intField("spPrayPrice") },
    };
  }

  function renderSpendingCard() {
    const cfg = state.spending;
    if (!cfg) return;
    fillSpendingForm(cfg);
    const on = !!cfg.enabled;
    $("spendEnabled").checked = on;
    const pill = $("spendingPill");
    pill.textContent = on ? "已开启" : "未开启";
    pill.className = "badge " + (on ? "badge-ok" : "badge-muted");
    $("spendingMeta").textContent = on ? "已开启 · 受逐项上限约束" : "总开关默认关闭 · 不消费钻石";
    const plan = state.spendingPlan || {};
    const led = plan.ledger || {};
    const box = $("spendingLedger");
    box.textContent = "";
    const line = document.createElement("div");
    line.textContent = `${led.date || "今日"} 已消费 ${led.total_diamonds || 0} 钻石 / ${led.entry_count || 0} 笔；总开关：${on ? "开启（受上限约束）" : "关闭（付费步骤只读/跳过）"}`;
    box.appendChild(line);
    for (const e of (led.entries || []).slice(-3)) {
      const row = document.createElement("div");
      row.textContent = `· ${e.label || e.key}：${e.item || ""} ×${e.qty} 单价 ${e.unit_price} 总价 ${e.total} 钻（余额 ${e.balance_before}→${e.balance_after}）`;
      box.appendChild(row);
    }
    if (on) {
      const total = plan.estimated_max_total_diamonds;
      const sum = document.createElement("div");
      sum.textContent = `按当前上限预计最大总消费：${plan.estimated_max_total_known ? (total || 0) + " 钻石" : (total || 0) + " 钻石 + 以游戏内价格为准项"}`;
      box.appendChild(sum);
    }
  }

  function applySpending(data) {
    state.spending = data.config || state.spending;
    state.spendingPlan = data.plan || state.spendingPlan;
    if (state.boot) {
      state.boot.spending_config = state.spending;
      state.boot.spending_plan = state.spendingPlan;
    }
    renderSpendingCard();
    renderSteps();
    renderStepsCount();
    if (!state.job || !state.job.running) renderStatusPreview();
  }

  async function saveSpending(opts = {}) {
    const cfg = collectSpendingConfig();
    if (opts.enabled !== undefined) cfg.enabled = !!opts.enabled;
    const riskAck = !!opts.risk_ack;
    try {
      const data = await api("/api/spending-config", {
        method: "POST",
        body: JSON.stringify({ config: cfg, risk_ack: riskAck }),
      });
      applySpending(data);
      const saved = $("spendingSaved");
      saved.textContent = "已保存到本地配置";
      saved.className = "save-state";
      toast(cfg.enabled ? "已保存并开启钻石消费许可（受逐项上限约束）" : "已保存（总开关关闭）", "ok");
      return true;
    } catch (e) {
      toast("保存许可失败: " + e.message, "error", 5000);
      fillSpendingForm(state.spending);
      if (state.spending) $("spendEnabled").checked = !!state.spending.enabled;
      return false;
    }
  }

  function askRiskConfirm() {
    return new Promise((resolve) => {
      const modal = $("riskModal");
      modal.classList.remove("hidden");
      const done = (v) => {
        modal.classList.add("hidden");
        $("riskCancel").onclick = null;
        $("riskConfirm").onclick = null;
        resolve(v);
      };
      $("riskCancel").onclick = () => done(false);
      $("riskConfirm").onclick = () => done(true);
    });
  }

  async function askSpendConfirm(paidSteps) {
    const keys = [...new Set(paidSteps.map((s) => s.spend_key).filter(Boolean))];
    let data = null;
    try {
      data = await api("/api/spending-plan?keys=" + encodeURIComponent(keys.join(",")));
    } catch (e) {
      toast("读取消费计划失败: " + e.message, "error", 5000);
      return false;
    }
    const plan = (data && data.plan) || {};
    const cfg = (data && data.config) || state.spending || {};
    const body = $("spendConfirmBody");
    body.textContent = "";
    const enabled = !!cfg.enabled;
    const p0 = document.createElement("p");
    if (enabled) {
      p0.textContent = "钻石消费许可已开启。以下为所选付费步骤的配置上限与预计最大总价（实际以运行前读取的当前钻石余额和游戏内实时价格为准）：";
    } else {
      p0.textContent = "当前钻石消费许可未开启（总开关关闭）：所选付费步骤将只读/跳过，不会消耗钻石。如要消费请先在右侧开启许可并配置上限。";
    }
    body.appendChild(p0);
    const list = document.createElement("div");
    list.className = "spend-confirm-list";
    for (const it of (plan.items || [])) {
      const row = document.createElement("div");
      row.className = "spend-confirm-row";
      const title = document.createElement("div");
      title.className = "spend-confirm-title";
      title.textContent = `${it.label}：${it.enabled ? "可执行（受上限约束）" : it.gate_text}`;
      row.appendChild(title);
      const det = document.createElement("div");
      det.className = "meta";
      det.textContent = `${(it.detail || []).join("；")}；预计最大总价：${it.max_spend_text}`;
      row.appendChild(det);
      list.appendChild(row);
    }
    body.appendChild(list);
    if (enabled) {
      const tot = document.createElement("p");
      tot.className = "spend-confirm-total";
      tot.textContent = `所选付费步骤预计本次最大总消费：${plan.estimated_max_total_diamonds || 0} 钻石`
        + (plan.estimated_max_total_known ? "" : " + 以游戏内价格为准项") + "（超过任一上限将立即停止并记「预算超限」）";
      body.appendChild(tot);
    }
    const ackWrap = $("spendConfirmAckWrap");
    const ack = $("spendConfirmAck");
    ack.checked = false;
    ackWrap.classList.toggle("hidden", !enabled);
    const go = $("spendConfirmGo");
    go.disabled = !!enabled && !ack.checked;
    ack.onchange = () => { go.disabled = !!enabled && !ack.checked; };
    go.textContent = enabled ? "确认并开始" : "继续（付费步骤将跳过）";
    return await new Promise((resolve) => {
      const modal = $("spendConfirmModal");
      modal.classList.remove("hidden");
      const done = (v) => {
        modal.classList.add("hidden");
        $("spendConfirmCancel").onclick = null;
        $("spendConfirmGo").onclick = null;
        ack.onchange = null;
        resolve(v);
      };
      $("spendConfirmCancel").onclick = () => done(false);
      $("spendConfirmGo").onclick = () => {
        if (enabled && !ack.checked) { toast("请先勾选确认已核对消费项与总价上限", "error"); return; }
        done(true);
      };
    });
  }

  async function startRun(mode, opts = {}) {
    if (state.job && state.job.running) {
      toast("已有运行中的任务，请先等待结束或点击停止", "error");
      return;
    }
    const order = selectedIds();
    if (!order.length) {
      toast("请至少勾选 1 个步骤", "error");
      return;
    }
    if (state.dirty) {
      const ok = await saveLinks(true);
      if (!ok) return;
    }
    const body = {
      mode,
      order,
      headless: !showWindowChecked(),
      channel: $("optChannel").value || "",
      account_switch: $("optSwitch").checked,
      step_interval_s: numVal("optStepInterval", 0),
      entry_retries: Math.round(numVal("optEntryRetries", 2)),
      entry_retry_delay_s: numVal("optEntryDelay", 5),
      confirm_spend: !!opts.confirm_spend,
    };
    try {
      $("btnDryRun").disabled = true;
      $("btnRealRun").disabled = true;
      const data = await api("/api/run", { method: "POST", body: JSON.stringify(body) });
      $("logView").textContent = "";
      $("summaryBody").textContent = "";
      $("summaryBody").className = "summary-body empty";
      $("shotsGrid").textContent = "";
      await attachJob(data.job_id, true, data.job);
      toast(mode === "dry_run" ? "已启动试运行预览" : "已启动真实运行", "ok");
    } catch (e) {
      $("btnDryRun").disabled = false;
      $("btnRealRun").disabled = false;
      toast("启动失败: " + e.message, "error", 5000);
    }
  }

  async function stopRun() {
    if (!state.jobId || !state.job || !state.job.running) return;
    try {
      await api(`/api/job/${encodeURIComponent(state.jobId)}/stop`, { method: "POST", body: "{}" });
      toast("已发送停止请求", "ok");
      if (state.pollTimer) { clearTimeout(state.pollTimer); state.pollTimer = null; }
      state.pollTimer = setTimeout(pollJob, 200);
    } catch (e) {
      toast("停止失败: " + e.message, "error");
    }
  }

  function wireEvents() {
    $("linksInput").addEventListener("input", () => {
      state.dirty = true;
      const el = $("linksSaved");
      el.textContent = "未保存";
      el.className = "save-state dirty";
      renderAccountsFromText($("linksInput").value);
    });
    $("btnSaveLinks").addEventListener("click", () => saveLinks(false));
    $("btnReloadLinks").addEventListener("click", reloadLinks);
    $("btnDryRun").addEventListener("click", () => startRun("dry_run"));
    $("btnRealRun").addEventListener("click", async () => {
      if (state.job && state.job.running) {
        toast("已有运行中的任务，请先等待结束或点击停止", "error");
        return;
      }
      const order = selectedIds();
      if (!order.length) { toast("请至少勾选 1 个步骤", "error"); return; }
      const paid = state.steps.filter((s) => s.checked && s.paid);
      if (paid.length) {
        const ok = await askSpendConfirm(paid);
        if (!ok) return;
        startRun("real", { confirm_spend: true });
      } else {
        if (!confirm("确认开始真实运行？将读取已保存的 链接.txt，在游戏中按勾选步骤执行（未勾选付费步骤，不会消费钻石）。")) return;
        startRun("real");
      }
    });
    $("spendEnabled").addEventListener("change", async () => {
      const want = $("spendEnabled").checked;
      if (want && !(state.spending && state.spending.risk_ack)) {
        const ok = await askRiskConfirm();
        if (!ok) { $("spendEnabled").checked = false; return; }
        await saveSpending({ enabled: true, risk_ack: true });
      } else {
        await saveSpending({ enabled: want });
      }
    });
    $("btnSaveSpending").addEventListener("click", async () => {
      const want = $("spendEnabled").checked;
      if (want && !(state.spending && state.spending.risk_ack)) {
        const ok = await askRiskConfirm();
        if (!ok) return;
        await saveSpending({ enabled: true, risk_ack: true });
      } else {
        await saveSpending({ enabled: want });
      }
    });
    $("btnResetSpending").addEventListener("click", async () => {
      if (!confirm("恢复默认（全关）？将关闭钻石消费许可并清空所有上限（保留今日消费账本）。")) return;
      try {
        const data = await api("/api/spending-reset", { method: "POST", body: "{}" });
        applySpending(data);
        const saved = $("spendingSaved");
        saved.textContent = "已恢复默认（全关）";
        saved.className = "save-state";
        toast("已恢复默认：钻石消费许可全关、上限清零", "ok");
      } catch (e) {
        toast("恢复默认失败: " + e.message, "error", 5000);
      }
    });
    $("btnStop").addEventListener("click", stopRun);
    $("btnPause").addEventListener("click", () => jobAction("pause", "已请求暂停：当前步骤结束后进入接管等待"));
    $("btnResume").addEventListener("click", () => jobAction("resume", "已请求继续：从下一步重新读取界面状态"));
    $("btnCloseBrowser").addEventListener("click", () => jobAction("close_browser", "已请求关闭游戏窗口"));
    $("btnSelectAll").addEventListener("click", () => {
      state.steps.forEach((s) => { s.checked = true; });
      saveLayout();
      renderSteps();
      renderStepsCount();
      if (!state.job || !state.job.running) renderStatusPreview();
    });
    $("btnSelectNone").addEventListener("click", () => {
      state.steps.forEach((s) => { s.checked = false; });
      saveLayout();
      renderSteps();
      renderStepsCount();
      if (!state.job || !state.job.running) renderStatusPreview();
    });
    $("btnResetOrder").addEventListener("click", () => {
      const def = (state.boot && state.boot.default_order) || [];
      const byId = new Map(state.steps.map((s) => [s.id, s]));
      const next = [];
      for (const id of def) {
        if (byId.has(id)) { next.push(byId.get(id)); byId.delete(id); }
      }
      for (const s of byId.values()) next.push(s);
      state.steps = next;
      saveLayout();
      renderSteps();
      renderStepsCount();
      if (!state.job || !state.job.running) renderStatusPreview();
      toast("已恢复默认顺序（勾选状态保留）", "ok");
    });
    $("btnClearLogView").addEventListener("click", () => { $("logView").textContent = ""; });
    $("optShowWindow").addEventListener("change", saveOpts);
    $("optSwitch").addEventListener("change", saveOpts);
    $("optChannel").addEventListener("change", saveOpts);
    $("optStepInterval").addEventListener("change", saveOpts);
    $("optEntryRetries").addEventListener("change", saveOpts);
    $("optEntryDelay").addEventListener("change", saveOpts);
    $("btnSaveSchedule").addEventListener("click", saveSchedule);
    $("btnRefreshTaskCfg").addEventListener("click", () => loadTaskConfig(true));
    $("btnApplyTaskCfg").addEventListener("click", applyTaskConfig);
    $("taskOverrideInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); loadTaskConfig(true); }
    });
    $("btnRefreshHistory").addEventListener("click", loadHistory);
    for (const id of ["btnExportJson", "btnExportCsv", "btnDownloadLog"]) {
      $(id).addEventListener("click", (e) => {
        if ($(id).getAttribute("aria-disabled") === "true") e.preventDefault();
      });
    }
    $("lightbox").addEventListener("click", () => $("lightbox").classList.add("hidden"));
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") $("lightbox").classList.add("hidden");
    });
  }

  async function init() {
    wireEvents();
    setupPresence();
    try {
      const boot = await api("/api/bootstrap");
      state.boot = boot;
      STATUS_TABLE = Object.assign({}, STATUS_TEXT, boot.status_text || {});
      JOB_STATUS_TABLE = Object.assign({}, boot.job_status_text || {});
      MODE_TABLE = Object.assign({}, boot.mode_text || { dry_run: "试运行预览", real: "真实运行" });
      setConn(true);
      $("versionTag").textContent = "v" + boot.version;
      $("safetyNote").textContent = `${boot.safety.note} 仅监听 127.0.0.1。`;

      const locks = $("safetyLocks");
      locks.textContent = "";
      for (const lock of boot.safety.locked || []) {
        const parts = String(lock.label || "").split("/").map((x) => x.trim()).filter(Boolean);
        for (const p of parts) {
          const chip = document.createElement("span");
          chip.className = "lock-chip";
          chip.textContent = p;
          chip.title = `${lock.label}：固定禁用`;
          locks.appendChild(chip);
        }
      }

      const sel = $("optChannel");
      sel.textContent = "";
      for (const c of boot.channel_options || []) {
        const opt = document.createElement("option");
        opt.value = c.value;
        opt.textContent = c.label;
        sel.appendChild(opt);
      }
      let savedOpts = null;
      try {
        savedOpts = JSON.parse(localStorage.getItem(OPTS_KEY) || "null");
        const o = savedOpts;
        if (o) {
          $("optShowWindow").checked = o.show_window !== undefined
            ? !!o.show_window
            : (o.headless !== undefined ? !o.headless : true);
          $("optSwitch").checked = o.account_switch !== false;
          if (o.channel !== undefined) sel.value = o.channel || "";
          if (sel.value !== (o.channel || "")) sel.value = "";
          $("optStepInterval").value = o.step_interval_s !== undefined ? o.step_interval_s : 0;
          $("optEntryRetries").value = o.entry_retries !== undefined ? o.entry_retries : 2;
          $("optEntryDelay").value = o.entry_retry_delay_s !== undefined ? o.entry_retry_delay_s : 5;
        }
      } catch (e) { /* ignore */ }
      if (boot.default_channel === "chrome" && !(savedOpts && savedOpts.channel !== undefined)) {
        sel.value = "chrome";
      }

      state.spending = boot.spending_config || null;
      state.spendingPlan = boot.spending_plan || null;
      renderSpendingCard();
      const layout = loadLayout();
      const checkedMap = (layout && layout.checked) || {};
      let ordered = boot.steps.slice();
      for (const s of (boot.optional_steps || [])) {
        ordered.push(Object.assign({}, s, { optional: true, in_default_sequence: false }));
      }
      if (layout && Array.isArray(layout.order) && layout.order.length) {
        const byId = new Map(ordered.map((s) => [s.id, s]));
        const next = [];
        for (const id of layout.order) {
          if (byId.has(id)) { next.push(byId.get(id)); byId.delete(id); }
        }
        for (const s of ordered) {
          if (byId.has(s.id)) next.push(s);
        }
        ordered = next;
      }
      state.steps = ordered.map((s) => {
        const has = Object.prototype.hasOwnProperty.call(checkedMap, s.id);
        const checked = has ? !!checkedMap[s.id] : (!!s.in_default_sequence && !s.optional);
        return Object.assign({}, s, { checked });
      });
      renderSteps();
      renderStepsCount();
      renderStatusPreview();
      applyLinks(boot.links);
      renderTaskConfig(boot.task_config);
      renderSchedule(boot.schedule);
      await loadHistory();

      if (boot.latest_job_id) {
        await attachJob(boot.latest_job_id, true);
      }
    } catch (e) {
      setConn(false);
      toast("初始化失败: " + e.message, "error", 6000);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
