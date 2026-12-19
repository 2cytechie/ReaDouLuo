(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const LAYOUT_KEY = "replica_gui_layout_v2";
  const OPTS_KEY = "replica_gui_opts_v1";
  const ACC_SEL_KEY = "replica_gui_account_sel_v1";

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
    windowLayout: null,
    windowLayoutPreview: null,
    auctionPermit: null,
    auctionPlan: null,
    auctionCatalog: null,
    auctionCalibration: null,
    auctionRealData: null,
    auctionItemsDraft: [],
    auctionConsole: null,
    auctionConsoleTimer: null,
    auctionConsoleLoading: false,
    license: null,
    licenseLoading: false,
    licActivating: false,
    gameView: null,
    moreData: null,
    moreSchema: [],
    moreConfig: {},
    moreUncalibrated: {},
    moreMeta: {},
    moreTab: "daily",
    moreHonorSelected: "修罗神",
    moreTransferAccounts: false,
    moreSaveTimer: null,
    moreGiftItems: [],
    moreGiftAccounts: [],
    moreGiftSummary: null,
    moreAuctionGoods: [],
    moreAuctionSelected: new Set(),
    gameSpeed: 1,
    originalTasks: [],
    originalHubTasks: [],
    linkGroupFilter: "",
    linkQuery: "",
    accounts: [],
    groups: [],
    accountStats: { total: 0, enabled: 0, disabled: 0, groups: 0 },
    selectedAccountIds: new Set(),
    accFilterGroup: "all",
    accFilterEnabled: "",
    accQuery: "",
    concurrency: 2,
    editingAccountId: null,
    parDetailAccountId: "",
    parDetailNextSeq: 0,
    parDetailLoading: false,
    spActiveTab: "daily",
    drawerTab: "accounts",
    collapsedGroups: new Set(),
    sidebarCollapsed: false,
    aucMirrorSession: "",
    aucMirrorSeq: 0,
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
  let MODE_TABLE = { dry_run: "演练", real: "运行" };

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
  function modeLabel(m) { return MODE_TABLE[String(m)] || (m === "dry_run" ? "演练" : "运行"); }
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

  // 控制台窗口心跳（app 窗口回传位置/尺寸，供下次启动记住位置）
  function setupPresence() {
    const TAB_ID = Math.random().toString(36).slice(2) + Date.now().toString(36);
    const isAppWindow = new URLSearchParams(location.search).get("app") === "1";
    const ping = () => {
      try {
        const payload = isAppWindow ? {
          app: true,
          geometry: {
            x: Math.round(Number(window.screenX) || 0),
            y: Math.round(Number(window.screenY) || 0),
            width: Math.round(Number(window.outerWidth) || 0),
            height: Math.round(Number(window.outerHeight) || 0),
          },
        } : {};
        fetch("/api/presence", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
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
      el.textContent = "已连接";
      el.className = "tb-conn ok";
    } else {
      el.textContent = "未连接";
      el.className = "tb-conn err";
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
      const checkedTasks = {};
      for (const t of (state.originalTasks || [])) checkedTasks[t.key] = !!t.checked;
      localStorage.setItem(LAYOUT_KEY, JSON.stringify({
        order: state.steps.map((s) => s.id),
        checked,
        checkedTasks,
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

  function clampConcurrency(v) {
    const n = parseInt(v, 10);
    if (!Number.isFinite(n)) return 2;
    return Math.max(1, Math.min(6, n));
  }

  function saveOpts() {
    try {
      localStorage.setItem(OPTS_KEY, JSON.stringify({
        show_window: showWindowChecked(),
        channel: $("optChannel").value || "",
        concurrency: state.concurrency,
        step_interval_s: numVal("optStepInterval", 0),
        entry_retries: Math.round(numVal("optEntryRetries", 2)),
        entry_retry_delay_s: numVal("optEntryDelay", 5),
      }));
    } catch (e) { /* ignore */ }
  }

  function concurrencyWarnText(n) {
    const base = (state.boot && state.boot.parallel && state.boot.parallel.warning_text)
      || `并发 >4 时每个有头账号为独立 Chromium 进程/窗口，约 350~600MB 内存，可能卡顿或内存不足；建议 ≤4。`;
    return `当前并发数 ${n}：${base}`;
  }

  function syncConcurrencyUI() {
    const n = clampConcurrency(state.concurrency);
    state.concurrency = n;
    for (const id of ["optConcurrencyOv", "optConcurrency", "parConcurrency"]) {
      const el = $(id);
      if (el && document.activeElement !== el) el.value = String(n);
    }
    const text = n > 4 ? concurrencyWarnText(n) : "";
    for (const id of ["accConcWarn", "parConcurrencyWarn"]) {
      const el = $(id);
      if (!el) continue;
      el.textContent = text;
      el.classList.toggle("hidden", !text);
    }
    const cm = $("parConcMeta");
    if (cm) cm.textContent = `并发 ${n} / 上限 6`;
    updateAccSelectionMeta();
  }

  function askConcWarn(n) {
    if (n <= 4) return Promise.resolve(true);
    const body = $("concWarnBody");
    if (body) body.textContent = concurrencyWarnText(n);
    const modal = $("concWarnModal");
    if (!modal) return Promise.resolve(true);
    return new Promise((resolve) => {
      modal.classList.remove("hidden");
      const done = (v) => {
        modal.classList.add("hidden");
        $("concWarnCancel").onclick = null;
        $("concWarnOk").onclick = null;
        resolve(v);
      };
      $("concWarnCancel").onclick = () => done(false);
      $("concWarnOk").onclick = () => done(true);
    });
  }

  // ── 账号库（accounts.json；脱敏视图，链接不进入前端存储） ──
  function loadSavedSelection() {
    try {
      const raw = localStorage.getItem(ACC_SEL_KEY);
      if (raw === null) return null;
      const arr = JSON.parse(raw);
      return Array.isArray(arr) ? new Set(arr.map(String)) : null;
    } catch (e) { return null; }
  }

  function saveAccountSelection() {
    try { localStorage.setItem(ACC_SEL_KEY, JSON.stringify(Array.from(state.selectedAccountIds))); }
    catch (e) { /* ignore */ }
  }

  function visibleAccounts() {
    const q = String(state.accQuery || "").trim().toLowerCase();
    return state.accounts.filter((a) => {
      if (state.accFilterGroup !== "all" && a.group !== state.accFilterGroup) return false;
      if (state.accFilterEnabled === "1" && !a.enabled) return false;
      if (state.accFilterEnabled === "0" && a.enabled) return false;
      if (q) {
        const hay = `${a.alias} ${a.group} ${a.note || ""} ${a.link_masked || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function selectedAccounts() {
    return state.accounts.filter((a) => state.selectedAccountIds.has(a.id));
  }

  function enabledSelectedAccounts() {
    return selectedAccounts().filter((a) => a.enabled);
  }

  function selectedGroupName() {
    const inAccounts = $("accGroupFilter") && $("accGroupFilter").value;
    const inPar = $("parGroupSelect") && $("parGroupSelect").value;
    // 账号管理页优先用其分组筛选；并行页无筛选时用并行页本组选择
    if (document.body.dataset.view === "parallel") return inPar || "all";
    return inAccounts || state.accFilterGroup || "all";
  }

  function fillUserGroupSelect(el, value, includeAll, allLabel) {
    if (!el) return;
    const prev = value !== undefined ? value : el.value;
    el.textContent = "";
    if (includeAll) {
      const o = document.createElement("option");
      o.value = "all";
      o.textContent = allLabel || "全部分组";
      el.appendChild(o);
    }
    const names = [];
    for (const g of state.groups || []) {
      if (g && g.name && !names.includes(g.name)) names.push(g.name);
    }
    if (!names.includes("默认分组")) names.unshift("默认分组");
    for (const name of names) {
      const o = document.createElement("option");
      o.value = name;
      o.textContent = name;
      el.appendChild(o);
    }
    if (prev && Array.from(el.options).some((o) => o.value === prev)) el.value = prev;
  }

  function syncAccountSelects() {
    const gf = $("accGroupFilter");
    if (gf) {
      fillUserGroupSelect(gf, state.accFilterGroup, true, "全部分组");
      gf.value = state.accFilterGroup;
    }
    const ps = $("parGroupSelect");
    if (ps) {
      const prev = ps.value || "all";
      ps.textContent = "";
      const oa = document.createElement("option");
      oa.value = "all";
      oa.textContent = "全部启用账号";
      ps.appendChild(oa);
      const groups = state.groups || [];
      for (const g of groups) {
        const o = document.createElement("option");
        o.value = g.name;
        o.textContent = `${g.name}（启用 ${g.enabled}/${g.total}）`;
        ps.appendChild(o);
      }
      if (prev && Array.from(ps.options).some((o) => o.value === prev)) ps.value = prev;
    }
  }

  function renderOverviewAccounts() {
    const ul = $("accountsList");
    if (!ul) return;
    ul.textContent = "";
    const sel = selectedAccounts();
    const enabledSel = sel.filter((a) => a.enabled);
    const enabledAll = state.accounts.filter((a) => a.enabled).length;
    const meta = $("linksMeta");
    if (meta) {
      meta.textContent = `账号库 ${state.accounts.length} 个 · 启用 ${enabledAll} · 已选 ${sel.length}（启用 ${enabledSel.length}）· 并发 ${state.concurrency}`;
    }
    if (!sel.length) {
      const li = document.createElement("li");
      li.className = "empty-line";
      li.textContent = state.accounts.length ? "未选择账号（请到「账号管理」勾选）" : "账号库为空（可导入 链接.txt 或新增账号）";
      ul.appendChild(li);
      return;
    }
    const show = sel.slice(0, 8);
    for (const a of show) {
      const li = document.createElement("li");
      const idx = document.createElement("span");
      idx.className = "acc-idx";
      idx.textContent = a.alias + (a.enabled ? "" : "（停用）");
      idx.title = `${a.alias} · ${a.group}`;
      const url = document.createElement("span");
      url.className = "acc-url";
      url.textContent = a.link_masked || "";
      url.title = a.link_masked || "";
      li.append(idx, url);
      ul.appendChild(li);
    }
    if (sel.length > show.length) {
      const li = document.createElement("li");
      li.className = "empty-line";
      li.textContent = `… 另有 ${sel.length - show.length} 个已选账号`;
      ul.appendChild(li);
    }
  }

  function updateAccSelectionMeta() {
    const sel = selectedAccounts();
    const enabledSel = sel.filter((a) => a.enabled);
    const vis = visibleAccounts();
    const em = $("accSelectedMeta");
    if (em) em.textContent = `已选 ${sel.length} 个账号（启用 ${enabledSel.length}）`;
    const pm = $("parSelectedMeta");
    if (pm) pm.textContent = `已选 ${enabledSel.length} 个启用账号 · 当前并发 ${state.concurrency}`;
    const tm = $("accTableMeta");
    if (tm) tm.textContent = `显示 ${vis.length} / ${state.accounts.length} 个`;
    const ids = Array.from(state.selectedAccountIds);
    for (const [id, needEnabled] of [["btnAccRunSelected", true], ["btnAccDrySelected", true]]) {
      const b = $(id);
      if (b) b.disabled = needEnabled && !enabledSel.length;
    }
    for (const id of ["btnAccEnable", "btnAccDisable", "btnAccDelete"]) {
      const b = $(id);
      if (b) b.disabled = !ids.length;
    }
    renderTopAccountPicker();
    renderAccSidebar();
  }

  function lastRunText(a) {
    const r = a.last_run;
    const rt = a.runtime || {};
    if (rt.busy) {
      return `占用中 · ${rt.status_text || rt.status || "运行中"}`;
    }
    if (!r) return "未运行";
    let st = r.status || "";
    if (st === "done") st = "已完成";
    else if (st === "failed") st = "存在失败";
    else if (st === "stopped") st = "已停止";
    return `${r.ok ? "通过" : "失败"} · ${Number(r.elapsed_s || 0).toFixed(1)}s · ${r.spend_total_diamonds || 0} 钻 / ${r.spend_total_prestige || 0} 威望`;
  }

  function badgeClassForRun(status) {
    if (status === "running") return "badge-run";
    if (status === "paused") return "badge-paused";
    if (status === "done") return "badge-ok";
    if (status === "failed" || status === "stopped") return "badge-bad";
    if (status === "queued") return "badge-warn";
    return "badge-muted";
  }

  function renderAccountsTable() {
    const wrap = $("accTableWrap");
    if (!wrap) return;
    const stats = state.accountStats || { total: 0, enabled: 0, disabled: 0, groups: 0 };
    const st = $("accStats");
    if (st) st.textContent = `共 ${stats.total} 个账号 · 启用 ${stats.enabled} · 停用 ${stats.disabled} · ${stats.groups} 个分组`;
    const vis = visibleAccounts();
    wrap.textContent = "";
    if (!vis.length) {
      const p = document.createElement("p");
      p.className = "acc-empty";
      p.textContent = state.accounts.length
        ? "当前筛选条件没有账号（可切换分组/启用状态或清空搜索）。"
        : "账号库为空：点击「导入 链接.txt」或「新增账号 / 批量粘贴」添加账号。";
      wrap.appendChild(p);
      updateAccSelectionMeta();
      return;
    }
    const allVisibleSelected = vis.every((a) => state.selectedAccountIds.has(a.id));
    const table = document.createElement("table");
    table.className = "acc-table";
    const thead = document.createElement("thead");
    const trh = document.createElement("tr");
    const thCheck = document.createElement("th");
    thCheck.className = "acc-check-col";
    const cbAll = document.createElement("input");
    cbAll.type = "checkbox";
    cbAll.checked = allVisibleSelected && vis.length > 0;
    cbAll.title = "全选/取消当前显示的账号";
    cbAll.addEventListener("change", () => {
      for (const a of vis) {
        if (cbAll.checked) state.selectedAccountIds.add(a.id);
        else state.selectedAccountIds.delete(a.id);
      }
      saveAccountSelection();
      renderAccountsTable();
      renderOverviewAccounts();
    });
    thCheck.appendChild(cbAll);
    trh.appendChild(thCheck);
    for (const h of ["别名", "分组", "链接（脱敏）", "启用", "备注", "最近运行", "操作"]) {
      const th = document.createElement("th");
      th.textContent = h;
      trh.appendChild(th);
    }
    thead.appendChild(trh);
    table.appendChild(thead);
    const tbody = document.createElement("tbody");
    for (const a of vis) {
      const tr = document.createElement("tr");
      if (state.selectedAccountIds.has(a.id)) tr.className = "selected";
      const tdCb = document.createElement("td");
      tdCb.className = "acc-check-col";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = state.selectedAccountIds.has(a.id);
      cb.setAttribute("aria-label", `选择账号 ${a.alias}`);
      cb.addEventListener("click", (e) => e.stopPropagation());
      cb.addEventListener("change", () => {
        if (cb.checked) state.selectedAccountIds.add(a.id);
        else state.selectedAccountIds.delete(a.id);
        saveAccountSelection();
        tr.classList.toggle("selected", cb.checked);
        updateAccSelectionMeta();
        renderOverviewAccounts();
      });
      tdCb.appendChild(cb);
      tr.appendChild(tdCb);

      const tdAlias = document.createElement("td");
      const al = document.createElement("span");
      al.className = "acc-alias";
      al.textContent = a.alias;
      tdAlias.appendChild(al);
      if (a.runtime && a.runtime.busy) {
        const busy = document.createElement("span");
        busy.className = "acc-busy";
        busy.textContent = "占用中";
        busy.title = "正在运行或仍有打开的游戏窗口，禁止并发重复运行";
        tdAlias.appendChild(busy);
      }
      tr.appendChild(tdAlias);

      const tdGroup = document.createElement("td");
      const gb = document.createElement("span");
      gb.className = "acc-group-badge";
      gb.textContent = a.group || "默认分组";
      tdGroup.appendChild(gb);
      tr.appendChild(tdGroup);

      const tdLink = document.createElement("td");
      const lk = document.createElement("code");
      lk.className = "acc-link";
      lk.textContent = a.link_masked || "-";
      lk.title = a.link_masked || "";
      tdLink.appendChild(lk);
      tr.appendChild(tdLink);

      const tdEn = document.createElement("td");
      const w = document.createElement("label");
      w.className = "acc-inline-toggle";
      const en = document.createElement("input");
      en.type = "checkbox";
      en.checked = !!a.enabled;
      en.addEventListener("change", async () => {
        try {
          await api("/api/accounts/update", { method: "POST", body: JSON.stringify({ id: a.id, enabled: en.checked }) });
          await loadAccounts();
          toast(en.checked ? `已启用「${a.alias}」` : `已停用「${a.alias}」`, "ok");
        } catch (e) {
          en.checked = !en.checked;
          toast("更新失败: " + e.message, "error", 4500);
        }
      });
      w.append(en, document.createTextNode("启用"));
      tdEn.appendChild(w);
      tr.appendChild(tdEn);

      const tdNote = document.createElement("td");
      const nt = document.createElement("span");
      nt.className = "acc-note";
      nt.textContent = a.note || "-";
      nt.title = a.note || "";
      tdNote.appendChild(nt);
      tr.appendChild(tdNote);

      const tdLast = document.createElement("td");
      const lr = document.createElement("span");
      lr.className = "acc-last";
      lr.textContent = lastRunText(a);
      const info = [a.last_run && a.last_run.finished_at, a.last_run && a.last_run.out_dir_rel].filter(Boolean).join(" · ");
      lr.title = info || (a.runtime && a.runtime.out_dir_rel) || "";
      tdLast.appendChild(lr);
      tr.appendChild(tdLast);

      const tdOps = document.createElement("td");
      const ops = document.createElement("div");
      ops.className = "acc-actions";
      const be = document.createElement("button");
      be.className = "btn btn-sm";
      be.textContent = "编辑";
      be.addEventListener("click", () => openAccountEdit(a.id));
      const bd = document.createElement("button");
      bd.className = "btn btn-sm btn-stop";
      bd.textContent = "删除";
      bd.addEventListener("click", () => deleteAccount(a));
      ops.append(be, bd);
      tdOps.appendChild(ops);
      tr.appendChild(tdOps);
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    wrap.appendChild(table);
    updateAccSelectionMeta();
  }

  function renderAccountWidgets() {
    const stats = state.accountStats || { total: 0, enabled: 0, disabled: 0, groups: 0 };
    const st = $("accStats");
    if (st) st.textContent = `共 ${stats.total} 个账号 · 启用 ${stats.enabled} · 停用 ${stats.disabled} · ${stats.groups} 个分组`;
    syncAccountSelects();
    renderAccountsTable();
    renderOverviewAccounts();
    syncConcurrencyUI();
  }

  async function loadAccounts(showToast = false) {
    try {
      const data = await api("/api/accounts");
      state.accounts = data.accounts || [];
      state.groups = data.groups || [];
      state.accountStats = data.stats || { total: 0, enabled: 0, disabled: 0, groups: 0 };
      const valid = new Set(state.accounts.map((a) => a.id));
      const saved = loadSavedSelection();
      if (saved === null) {
        state.selectedAccountIds = new Set(state.accounts.filter((a) => a.enabled).map((a) => a.id));
        saveAccountSelection();
      } else {
        state.selectedAccountIds = new Set(Array.from(saved).filter((id) => valid.has(id)));
      }
      if (state.accFilterGroup !== "all" && !(state.groups || []).some((g) => g.name === state.accFilterGroup)) {
        state.accFilterGroup = "all";
      }
      renderAccountWidgets();
      if (showToast) toast("账号库已刷新", "ok");
      return data;
    } catch (e) {
      toast("加载账号库失败: " + e.message, "error", 5000);
      return null;
    }
  }

  async function importLegacyLinks() {
    try {
      const data = await api("/api/accounts/import-links", { method: "POST", body: "{}" });
      await loadAccounts();
      if (!data.found) toast("未找到 链接.txt，可改用「新增账号 / 批量粘贴」", "error", 4500);
      else toast(`已从 链接.txt 导入 ${data.imported} 个账号，跳过重复 ${data.skipped} 个` + ((data.errors || []).length ? `，无效行 ${data.errors.length}` : ""), "ok", 4500);
      return data;
    } catch (e) {
      toast("导入 链接.txt 失败: " + e.message, "error", 5000);
      return null;
    }
  }

  async function deleteAccount(a) {
    if (!confirm(`确认删除账号「${a.alias}」（${a.group}）？链接密文将一并从本机账号库移除，不可恢复。`)) return;
    try {
      await api("/api/accounts/delete", { method: "POST", body: JSON.stringify({ id: a.id }) });
      state.selectedAccountIds.delete(a.id);
      saveAccountSelection();
      await loadAccounts();
      toast(`已删除账号「${a.alias}」`, "ok");
    } catch (e) {
      toast("删除失败: " + e.message, "error", 5000);
    }
  }

  function openAccountEdit(id) {
    const acc = id ? state.accounts.find((a) => a.id === id) : null;
    state.editingAccountId = acc ? acc.id : null;
    $("accEditTitle").textContent = acc ? `编辑账号 · ${acc.alias}` : "新增账号";
    $("accEditAlias").value = acc ? acc.alias : "";
    $("accEditLink").value = "";
    $("accEditLink").placeholder = acc
      ? "留空表示保持当前链接不变（当前仅显示脱敏链接）"
      : "https://...（仅保存在本机加密账号库，不支持明文导出）";
    $("accEditMasked").textContent = acc ? `当前链接（脱敏）：${acc.link_masked || "-"}` : "";
    $("accEditEnabled").checked = acc ? !!acc.enabled : true;
    $("accEditNote").value = acc ? (acc.note || "") : "";
    const gs = $("accEditGroup");
    fillUserGroupSelect(gs, acc ? acc.group : (state.accFilterGroup !== "all" ? state.accFilterGroup : "默认分组"), false);
    if (acc && acc.group) {
      if (!Array.from(gs.options).some((o) => o.value === acc.group)) {
        const o = document.createElement("option");
        o.value = acc.group; o.textContent = acc.group; gs.appendChild(o);
      }
      gs.value = acc.group;
    }
    $("accEditModal").classList.remove("hidden");
    setTimeout(() => ($("accEditAlias").focus()), 30);
  }

  async function saveAccountEdit() {
    const id = state.editingAccountId;
    const alias = $("accEditAlias").value.trim();
    const link = $("accEditLink").value.trim();
    const group = $("accEditGroup").value || "默认分组";
    const enabled = $("accEditEnabled").checked;
    const note = $("accEditNote").value.trim();
    if (!id && !link) { toast("新增账号必须填写链接（https:// 开头）", "error"); return; }
    try {
      let data;
      if (id) {
        const body = { id, alias: alias || undefined, group, enabled, note };
        if (link) body.link = link;
        data = await api("/api/accounts/update", { method: "POST", body: JSON.stringify(body) });
      } else {
        data = await api("/api/accounts", { method: "POST", body: JSON.stringify({ alias, link, group, enabled, note }) });
      }
      $("accEditModal").classList.add("hidden");
      await loadAccounts();
      toast(id ? "账号已更新" : `已新增账号「${(data.account && data.account.alias) || alias || "账号"}」`, "ok");
    } catch (e) {
      toast("保存失败: " + e.message, "error", 5000);
    }
  }

  function openBatchModal() {
    $("accBatchText").value = "";
    $("accBatchNote").value = "";
    $("accBatchResult").textContent = "";
    const gs = $("accBatchGroup");
    fillUserGroupSelect(gs, state.accFilterGroup !== "all" ? state.accFilterGroup : "默认分组", false);
    $("accBatchModal").classList.remove("hidden");
    setTimeout(() => ($("accBatchText").focus()), 30);
  }

  async function importBatchAccounts() {
    const text = $("accBatchText").value;
    if (!text.trim()) { toast("请粘贴至少一行账号", "error"); return; }
    try {
      const data = await api("/api/accounts/batch", {
        method: "POST",
        body: JSON.stringify({ text, group: $("accBatchGroup").value || "默认分组", note: $("accBatchNote").value.trim() }),
      });
      const lines = [`成功导入 ${data.created_count} 个，跳过 ${data.skipped_count} 个`];
      for (const s of (data.skipped || []).slice(0, 6)) lines.push(`· 跳过「${s.alias || s.link_masked}」：${s.reason}`);
      for (const e of (data.errors || []).slice(0, 6)) lines.push(`· ${e}`);
      $("accBatchResult").textContent = lines.join("\n");
      await loadAccounts();
      toast(`批量导入完成：新增 ${data.created_count}，跳过 ${data.skipped_count}`, "ok", 4500);
    } catch (e) {
      toast("批量导入失败: " + e.message, "error", 5000);
    }
  }

  function renderGroupModal() {
    const box = $("accGroupList");
    if (!box) return;
    box.textContent = "";
    for (const g of (state.groups || [])) {
      const row = document.createElement("div");
      row.className = "acc-group-row";
      const left = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = g.name;
      const meta = document.createElement("span");
      meta.className = "meta";
      meta.textContent = `共 ${g.total} · 启用 ${g.enabled}`;
      left.append(name, meta);
      const ops = document.createElement("div");
      ops.className = "acc-actions";
      if (g.name !== "默认分组") {
        const rn = document.createElement("button");
        rn.className = "btn btn-sm"; rn.textContent = "重命名";
        rn.addEventListener("click", async () => {
          const v = prompt(`将分组「${g.name}」重命名为：`, g.name);
          if (!v || !v.trim() || v.trim() === g.name) return;
          try {
            await api("/api/groups", { method: "POST", body: JSON.stringify({ action: "rename", name: g.name, new_name: v.trim() }) });
            if (state.accFilterGroup === g.name) state.accFilterGroup = v.trim();
            await loadAccounts();
            renderGroupModal();
            toast("分组已重命名", "ok");
          } catch (e) { toast("重命名失败: " + e.message, "error", 4500); }
        });
        const del = document.createElement("button");
        del.className = "btn btn-sm btn-stop"; del.textContent = "删除";
        del.addEventListener("click", async () => {
          if (!confirm(`删除分组「${g.name}」？组内 ${g.total} 个账号将移回默认分组。`)) return;
          try {
            const r = await api("/api/groups", { method: "POST", body: JSON.stringify({ action: "delete", name: g.name }) });
            if (state.accFilterGroup === g.name) state.accFilterGroup = "all";
            await loadAccounts();
            renderGroupModal();
            toast(r.message || "分组已删除", "ok");
          } catch (e) { toast("删除分组失败: " + e.message, "error", 4500); }
        });
        ops.append(rn, del);
      }
      row.append(left, ops);
      box.appendChild(row);
    }
  }

  async function addGroupFromModal() {
    const inp = $("accNewGroupName");
    const name = inp.value.trim();
    if (!name) { toast("请输入分组名称", "error"); return; }
    try {
      await api("/api/groups", { method: "POST", body: JSON.stringify({ action: "add", name }) });
      inp.value = "";
      await loadAccounts();
      renderGroupModal();
      toast(`已新增分组「${name}」`, "ok");
    } catch (e) {
      toast("新增分组失败: " + e.message, "error", 4500);
    }
  }

  function openGroupModal() {
    renderGroupModal();
    $("accGroupModal").classList.remove("hidden");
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
        let gate = "需开启钻石消费许可";
        let prefix = "付费项，需设置预算";
        if (s.spend_key === "auction") {
          prefix = "拍卖项（威望，不动钻石）";
          const acfg = state.auctionPermit;
          gate = "需开启拍卖许可";
          if (acfg && acfg.enabled) {
            const ap = state.auctionPlan || {};
            gate = (ap.configured === false) ? ("需配置：" + ((ap.missing || []).join("、") || "上限")) : "可启用（受威望上限约束）";
          }
        } else {
          const cfg = state.spending;
          if (cfg && cfg.enabled) {
            const it = ((state.spendingPlan && state.spendingPlan.items) || []).find((x) => x.key === s.spend_key);
            gate = (it && !it.configured) ? ("需配置：" + ((it.missing || []).join("、") || "上限")) : "可启用（受上限约束）";
          }
        }
        note.textContent = `${prefix} · ${gate}`;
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
    renderTaskSideList();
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
    if (accounts.length > 1 || (job.parallel && accounts.length)) {
      const table = document.createElement("table");
      table.className = "acc-table";
      const thead = document.createElement("thead");
      const trh = document.createElement("tr");
      for (const h of ["账号", "分组", "结果", "成功/跳过/失败", "耗时", "钻石/威望消费", "失败项"]) {
        const th = document.createElement("th");
        th.textContent = h;
        trh.appendChild(th);
      }
      thead.appendChild(trh);
      const tbody = document.createElement("tbody");
      for (const a of accounts) {
        const tr = document.createElement("tr");
        const c = a.counts || {};
        const succ = a.steps_success !== undefined ? a.steps_success : (c.success ?? a.steps_ok ?? 0);
        const skip = a.steps_skipped !== undefined ? a.steps_skipped : (c.skipped ?? 0);
        const fail = a.steps_failed !== undefined ? a.steps_failed : (c.failed ?? 0);
        const cells = [
          a.alias || accountLabel(a.label || "-"),
          a.group || "-",
          a.ok ? "通过" : (a.status === "stopped" ? "已停止" : "失败"),
          `${succ}/${skip}/${fail}`,
          `${Number(a.elapsed_s ?? 0).toFixed(1)}s`,
          `${a.spend_total_diamonds ?? 0} 钻 / ${a.spend_total_prestige ?? 0} 威望`,
          (a.failed_ids || []).map(stepLabel).join("、") || "-",
        ];
        for (const cell of cells) {
          const td = document.createElement("td");
          td.textContent = cell;
          if (cell.length > 24) td.title = cell;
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

  // ── 倍速 / 定时状态 ──
  function renderSpeedStatus(speed, res) {
    const val = Number(speed || 1);
    const inp = $("speedInput");
    if (inp && document.activeElement !== inp) inp.value = String(val);
    const el = $("speedStatus");
    if (!el) return;
    if (res && res.saved && !res.ok) {
      el.textContent = `${val}x（已保存，未应用到游戏：无已打开窗口或注入失败；未实机验证）`;
    } else if (res && res.ok) {
      el.textContent = `${val}x（已应用到 ${res.applied || 0}/${res.total_open || res.total || 0} 个窗口；页面计时器/Laya.timer 已实机验证，HUD/业务逻辑未实机验证）`;
    } else {
      el.textContent = `${val}x（未实机验证）`;
    }
  }

  function renderTimerStatus(st) {
    const el = $("timerStatus");
    if (!el) return;
    const cfg = (st && st.config) || {};
    if (!cfg.enabled) {
      el.textContent = "定时未开启（未实机验证）";
      return;
    }
    const starts = (cfg.times || []).join(" / ") || "未设置";
    const stop = cfg.stop_time || "未设置";
    el.textContent = `定时已开启：每天 ${starts} 启动 / ${stop} 停止（未实机验证）`;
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
    if ($("chkTimer")) $("chkTimer").checked = !!cfg.enabled;
    renderTimerStatus(st);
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
    if (cfg.enabled && cfg.stop_time) {
      const ns = (st.next_stop_runs || []).map((x) => x.at);
      parts.push("下次停止：" + (ns.length ? ns.join(" | ") : cfg.stop_time));
    }
    parts.push("上次触发：" + (st.last_triggered_at || "从未"));
    if (st.last_stopped_at) parts.push("上次定时停止：" + st.last_stopped_at);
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
    for (const h of ["时间", "来源", "模式", "结果", "步骤（成功/总）", "失败", "耗时", "钻石消费", "威望消费", "导出"]) {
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
        (it.spend_total_prestige || it.prestige_count)
          ? `${it.spend_total_prestige || 0} 威望 / ${it.prestige_count || 0} 笔`
          : "0 威望",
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
      for (const [label, href] of [["报告", it.report_json_url], ["表格", it.report_csv_url], ["日志", it.log_url]]) {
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
        : (job.mode === "dry_run" ? "演练不操作游戏，因此没有截图。" : "本次运行暂无步骤截图。");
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
  function logLevelOf(line) {
    const s = String(line || "");
    if (/\[fail\]|\[error\]|Traceback|Error:|安全违规|异常|超时|失败(?!\s*0\b)/.test(s)) return ["错误", "lv-err"];
    if (/\[warn\]|注意|警告|提醒|已跳过|维护|停止|未校准|预算超限|上限/.test(s)) return ["警告", "lv-warn"];
    if (/成功|完成|通过|已启动|已保存|\[click\]|\[ready\]|执行成功/.test(s)) return ["成功", "lv-ok"];
    return ["信息", "lv-info"];
  }

  function nowHms() {
    const d = new Date();
    const p = (n) => String(n).padStart(2, "0");
    return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  }

  function updateLogDockMeta() {
    const view = $("logView");
    const n = view ? view.children.length : 0;
    const el = $("logDockMeta");
    if (el) el.textContent = `${n} 行`;
  }

  function appendLogs(logs) {
    if (!logs || !logs.length) return;
    const view = $("logView");
    if (!view) return;
    const frag = document.createDocumentFragment();
    const tsText = nowHms();
    for (const item of logs) {
      const rawLine = item.line || "";
      const line = String(rawLine)
        .replace(/\[dry-run\]/gi, "[演练]")
        .replace(/dry-run/gi, "演练")
        .replace(/dry_run/g, "演练");
      const [lvText, lvCls] = logLevelOf(line);
      const row = document.createElement("div");
      row.className = "log-line " + lvCls;
      const ts = document.createElement("span");
      ts.className = "log-t";
      ts.textContent = `[${tsText}]`;
      const msg = document.createElement("span");
      msg.className = "log-msg";
      msg.textContent = line;
      row.title = `${tsText} [${lvText}] ${line}`;
      row.append(ts, msg);
      frag.appendChild(row);
    }
    view.appendChild(frag);
    // 控制内存：只保留最近 1200 行
    while (view.children.length > 1200) view.removeChild(view.firstChild);
    if ($("autoScroll") && $("autoScroll").checked) view.scrollTop = view.scrollHeight;
    updateLogDockMeta();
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
    updateWindowGrid(job);
    renderWindowList(job);
    const curStepEl = $("ctrlCurrentStep");
    if (curStepEl) {
      const cs = job.current_step ? stepLabel(job.current_step) : (job.current_step_label || "");
      curStepEl.textContent = cs || (job.running ? "准备中" : (job.status_text || jobStatusLabel(job.status) || "-"));
    }
    const curAccEl = $("ctrlCurrentAccount");
    if (curAccEl) {
      const accs = job.accounts || [];
      const cur = accs.find((a) => a.current_step) || accs[0];
      curAccEl.textContent = cur ? (cur.alias || cur.label || "当前任务") : "当前任务";
    }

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
    if ($("ctrlProgressText")) $("ctrlProgressText").textContent = pct + "%";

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
    if (job.show_window && job.mode === "dry_run") stateBits.push("演练不操作游戏（不打开窗口）");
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
    if (!state.jobId) { toast("当前没有可控制的运行任务", "error", 3600); return; }
    try {
      const res = await api(`/api/job/${encodeURIComponent(state.jobId)}/${kind}`, { method: "POST", body: "{}" });
      const flag = { pause: "pause_requested", resume: "resume_requested", stop: "stop_requested", close_browser: "close_requested" }[kind];
      const requested = flag && flag in res ? !!res[flag] : true;
      if (!requested) {
        const why = { pause: "当前任务不在可暂停状态（可能已暂停/正在停止/已结束）",
          resume: "当前任务未处于暂停状态，无需继续",
          stop: "当前任务不在运行中，无需停止",
          close_browser: "当前任务没有已打开的游戏窗口" }[kind] || "操作未生效";
        toast(why, "error", 4500);
      } else if (okMsg) {
        toast(okMsg + "（真实执行层已响应）", "ok");
      }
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
      if (prevStatus && prevStatus !== job.status && ["done", "failed", "stopped"].includes(job.status)) {
        const accs = job.accounts || [];
        const tail = [];
        if (accs.length) {
          accs.slice(0, 6).forEach((a, i) => {
            const sc = a.step_counts || {};
            const idx = a.index || (i + 1);
            tail.push({ t: job.elapsed_s, line: `窗口 ${idx} ${a.alias || ""}：完成 ${sc.success || 0} 项，跳过 ${sc.skipped || 0}，失败 ${sc.failed || 0}，耗时 ${Number(a.elapsed_s || 0).toFixed(1)}s` });
          });
        } else {
          tail.push({ t: job.elapsed_s, line: `本次运行${job.status === "done" ? "完成" : "结束"}，耗时 ${Number(job.elapsed_s || 0).toFixed(1)}s` });
        }
        appendLogs(tail);
      }
      if (job.parallel) {
        renderParallel(job);
        if (state.parDetailAccountId) await pollParallelDetail();
      }
      if (job.running) {
        state.pollTimer = setTimeout(pollJob, job.paused ? 500 : 700);
      } else if (job.browser_open) {
        state.pollTimer = setTimeout(pollJob, 1200);
      } else {
        state.pollTimer = null;
        if (prevStatus !== job.status) {
          loadHistory();
          loadSchedule();
          loadAccounts();
        }
      }
    } catch (e) {
      setConn(false);
      state.pollTimer = setTimeout(pollJob, 1800);
    }
  }

  async function attachJob(jobId, resetView, preJob = null) {
    if (state.pollTimer) { clearTimeout(state.pollTimer); state.pollTimer = null; }
    const changed = state.jobId && state.jobId !== jobId;
    state.jobId = jobId;
    state.job = preJob;
    state.nextSeq = preJob ? preJob.next_seq : 0;
    state.shotsKey = "";
    if (changed || resetView) {
      state.parDetailAccountId = "";
      state.parDetailNextSeq = 0;
      clearParallelDetail();
    }
    if (resetView) {
      $("logView").textContent = "";
      updateLogDockMeta();
    }
    if (preJob) {
      if (preJob.parallel && preJob.concurrency) {
        state.concurrency = clampConcurrency(preJob.concurrency);
        syncConcurrencyUI();
      }
      renderJob(preJob);
      if (preJob.parallel) renderParallel(preJob);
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
    return {
      enabled: !!$("spendEnabled").checked,
      risk_ack: !!cur.risk_ack,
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
    const keys = [...new Set(paidSteps.map((s) => s.spend_key).filter((k) => k && k !== "auction"))];
    const hasAuction = paidSteps.some((s) => s.spend_key === "auction");
    let data = null;
    let aucData = null;
    try {
      if (keys.length) data = await api("/api/spending-plan?keys=" + encodeURIComponent(keys.join(",")));
      if (hasAuction) aucData = await api("/api/auction-permit");
    } catch (e) {
      toast("读取消费计划失败: " + e.message, "error", 5000);
      return false;
    }
    const plan = (data && data.plan) || {};
    const cfg = (data && data.config) || state.spending || {};
    const aucPlan = (aucData && aucData.plan) || state.auctionPlan || {};
    const aucCfg = (aucData && aucData.config) || state.auctionPermit || {};
    const diamondEnabled = !!(cfg.enabled && keys.length);
    const auctionEnabled = !!(hasAuction && aucCfg.enabled);
    const enabled = diamondEnabled || auctionEnabled;
    const body = $("spendConfirmBody");
    body.textContent = "";
    const p0 = document.createElement("p");
    if (enabled) {
      p0.textContent = "所选消费许可已开启：以下为配置上限与预计最大消耗（钻石与威望分开计算，实际以运行前读取的当前余额和游戏内实时价格为准）：";
    } else {
      p0.textContent = "当前所选付费/拍卖步骤对应的许可未开启（总开关关闭）：这些步骤将只读/跳过，不会消耗钻石或威望。";
    }
    body.appendChild(p0);
    const list = document.createElement("div");
    list.className = "spend-confirm-list";
    for (const it of (plan.items || [])) {
      if (keys.length === 0) break;
      const row = document.createElement("div");
      row.className = "spend-confirm-row";
      const title = document.createElement("div");
      title.className = "spend-confirm-title";
      title.textContent = `${it.label}（钻石）：${it.enabled ? "可执行（受上限约束）" : it.gate_text}`;
      row.appendChild(title);
      const det = document.createElement("div");
      det.className = "meta";
      det.textContent = `${(it.detail || []).join("；")}；预计最大总价：${it.max_spend_text}`;
      row.appendChild(det);
      list.appendChild(row);
    }
    if (hasAuction) {
      const row = document.createElement("div");
      row.className = "spend-confirm-row";
      const title = document.createElement("div");
      title.className = "spend-confirm-title";
      const canAuc = auctionEnabled && aucPlan.configured !== false;
      title.textContent = `中枢拍卖（威望）：${aucCfg.enabled ? (canAuc ? "可执行（受威望上限约束）" : (aucPlan.gate_text || "需配置上限")) : (aucPlan.gate_text || "需开启拍卖许可")}`;
      row.appendChild(title);
      const det = document.createElement("div");
      det.className = "meta";
      const detail = (aucPlan.detail || []).join("；");
      det.textContent = `${detail}；预计最大总价：${aucPlan.max_spend_text || "需先配置上限"}（币种：威望，不动钻石；协议路径尚未实机验证）`;
      row.appendChild(det);
      list.appendChild(row);
    }
    body.appendChild(list);
    if (enabled) {
      const tot = document.createElement("p");
      tot.className = "spend-confirm-total";
      const parts = [];
      if (diamondEnabled) {
        parts.push(`钻石 ${plan.estimated_max_total_diamonds || 0} 钻石`
          + (plan.estimated_max_total_known ? "" : " + 以游戏内价格为准项"));
      }
      if (auctionEnabled) {
        parts.push(`拍卖威望 ${aucPlan.max_spend_prestige || 0} 威望`);
      }
      tot.textContent = `所选步骤预计本次最大消耗：${parts.join("；")}（超过任一上限/余额不足将立即停止并记录原因）`;
      body.appendChild(tot);
    }
    const ackWrap = $("spendConfirmAckWrap");
    const ack = $("spendConfirmAck");
    ack.checked = false;
    ackWrap.classList.toggle("hidden", !enabled);
    const go = $("spendConfirmGo");
    go.disabled = !!enabled && !ack.checked;
    ack.onchange = () => { go.disabled = !!enabled && !ack.checked; };
    go.textContent = enabled ? "确认并开始" : "继续（消费步骤将跳过）";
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

  // ── 窗口布局（app 模式 + 自动平铺） ──
  function wlSelectedCount() {
    const n = enabledSelectedAccounts().length || selectedAccounts().length || 1;
    return Math.max(1, Math.min(64, n));
  }

  function fillWindowLayoutForm(cfg) {
    if (!cfg) return;
    $("wlWidth").value = cfg.width || 273;
    $("wlHeight").value = cfg.height || 519;
    const sc = String(cfg.scale !== undefined ? cfg.scale : 1);
    const sel = $("wlScale");
    let found = false;
    for (const o of sel.options) { if (Number(o.value) === Number(sc)) { sel.value = o.value; found = true; break; } }
    if (!found) {
      const opt = document.createElement("option");
      opt.value = sc; opt.textContent = sc + "x";
      sel.appendChild(opt); sel.value = sc;
    }
    $("wlDirection").value = cfg.direction || "grid";
    $("wlGap").value = cfg.gap !== undefined ? cfg.gap : 12;
    $("wlMargin").value = cfg.margin !== undefined ? cfg.margin : 16;
    $("wlColumns").value = cfg.columns !== undefined ? cfg.columns : 0;
    $("wlRemember").checked = cfg.remember_positions !== false;
  }

  function collectWindowLayoutConfig() {
    const cur = state.windowLayout || {};
    const w = Math.max(120, Math.min(1600, Math.round(numVal("wlWidth", 273))));
    const h = Math.max(160, Math.min(3000, Math.round(numVal("wlHeight", 519))));
    const scale = Math.max(0.5, Math.min(4, Number($("wlScale").value) || 1));
    return {
      width: w, height: h, scale: scale,
      gap: Math.max(0, Math.min(200, Math.round(numVal("wlGap", 12)))),
      margin: Math.max(0, Math.min(400, Math.round(numVal("wlMargin", 16)))),
      columns: Math.max(0, Math.min(12, Math.round(numVal("wlColumns", 0)))),
      direction: $("wlDirection").value || "grid",
      remember_positions: !!$("wlRemember").checked,
      screen_width: cur.screen_width || 0,
      screen_height: cur.screen_height || 0,
    };
  }

  function updateWlEffective() {
    const w = Math.round(Math.max(120, Math.min(1600, numVal("wlWidth", 273))) * (Number($("wlScale").value) || 1));
    const h = Math.round(Math.max(160, Math.min(3000, numVal("wlHeight", 519))) * (Number($("wlScale").value) || 1));
    const el = $("wlEffective");
    if (el) el.textContent = `实际内容尺寸（缩放后）：${w}×${h}（目标内容区；外框按实测标题栏/边框与 DPR 自动校正）`;
  }

  function renderWindowLayoutPreview(preview) {
    const plan = preview || state.windowLayoutPreview;
    if (!plan) return;
    const scr = plan.screen || {};
    $("wlScreenInfo").textContent = `屏幕可用区域：${scr.width || "?"}×${scr.height || "?"}（来源：${scr.source || "自动检测"}）`;
    $("wlPlanInfo").textContent = plan.summary || "";
    const pos = plan.positions || [];
    if (pos.length) {
      const first = pos.slice(0, 8).map((p) => `#${p.index}(${p.x},${p.y}) ${p.width}×${p.height}`).join("；");
      $("wlPlanInfo").textContent += `；前几个位置：${first}${pos.length > 8 ? " …" : ""}`;
    }
  }

  function renderWindowLayoutCard() {
    fillWindowLayoutForm(state.windowLayout || {});
    updateWlEffective();
    renderWindowLayoutPreview(state.windowLayoutPreview);
    const cfg = state.windowLayout || {};
    const meta = $("wlMeta");
    if (meta) meta.textContent = "独立 app 窗口（Chromium --app，无地址栏/标签栏/工具栏）· 自动平铺";
    const pill = $("wlPill");
    if (pill) pill.textContent = (cfg.remember_positions === false ? "每次按网格" : "记住位置");
  }

  async function refreshWindowLayoutPreview() {
    try {
      const data = await api("/api/window-layout?count=" + wlSelectedCount());
      state.windowLayoutPreview = data.preview || state.windowLayoutPreview;
      renderWindowLayoutPreview(state.windowLayoutPreview);
    } catch (e) { /* ignore preview refresh errors */ }
  }

  async function saveWindowLayout(opts = {}) {
    const cfg = collectWindowLayoutConfig();
    try {
      const data = await api("/api/window-layout", {
        method: "POST", body: JSON.stringify({ config: cfg, count: wlSelectedCount() }),
      });
      state.windowLayout = data.config || cfg;
      state.windowLayoutPreview = data.preview || state.windowLayoutPreview;
      renderWindowLayoutCard();
      if (!opts.silent) {
        const saved = $("wlSaved");
        if (saved) saved.textContent = "已保存，下次运行生效";
        toast("窗口布局已保存，下次运行生效", "ok");
      }
      return data;
    } catch (e) {
      toast("保存窗口布局失败: " + e.message, "error", 5000);
      return null;
    }
  }

  async function applyWindowLayout(retile) {
    const saved = await saveWindowLayout({ silent: true });
    if (!saved) return;
    try {
      const res = await api("/api/window-layout/apply", {
        method: "POST", body: JSON.stringify({ config: state.windowLayout, retile: !!retile }),
      });
      const el = $("wlSaved");
      if (el) el.textContent = res.message || (res.total_open ? `已处理 ${res.applied}/${res.total_open} 个窗口` : "当前没有已打开窗口");
      if (res.plan && res.plan.length) {
        state.windowLayoutPreview = Object.assign({}, state.windowLayoutPreview || {}, { positions: res.plan });
        renderWindowLayoutPreview(state.windowLayoutPreview);
      }
      if (res.error) toast("窗口布局应用失败: " + res.error, "error", 5000);
      else toast(res.message || (retile ? "已重新平铺已打开窗口" : "已应用布局到已打开窗口"), "ok", 4000);
    } catch (e) {
      toast("应用窗口布局失败: " + e.message, "error", 5000);
    }
  }

  // ── 游戏画面 · 纯净模式 ──
  function renderGameViewCard() {
    const cfg = state.gameView || { pure_mode: true };
    const on = cfg.pure_mode !== false;
    if ($("gvPureMode")) $("gvPureMode").checked = on;
    const pill = $("gvPill");
    if (pill) { pill.textContent = on ? "纯净模式开启" : "纯净模式关闭（排查）"; pill.className = "badge " + (on ? "badge-ok" : "badge-muted"); }
    const st = $("gvState");
    if (st) st.textContent = `纯净模式：${on ? "开启（默认）" : "关闭（用于排查外层界面）"}；不移动 canvas、保留父容器链、仅 visibility:hidden 外壳/兄弟/浮层并触发 Laya resize；坐标映射：273×519 逻辑坐标 → 窗口屏幕坐标（1x/1.5x/2x/留边居中）；加载后 3~5s 黑屏检测→自动退出纯净并重载一次；快捷隐藏悬浮条：对当前已打开窗口即时生效`;
  }

  async function saveGameView() {
    const cfg = { pure_mode: !!$("gvPureMode").checked };
    try {
      const data = await api("/api/game-view", { method: "POST", body: JSON.stringify({ config: cfg }) });
      state.gameView = (data && data.config) || cfg;
      if (state.boot) state.boot.game_view_config = state.gameView;
      renderGameViewCard();
      const saved = $("gvSaved");
      if (saved) saved.textContent = "已保存，下次运行生效";
      toast(cfg.pure_mode ? "已保存：纯净模式开启（下次运行生效）" : "已保存：纯净模式关闭（用于排查，下次运行生效）", "ok");
    } catch (e) {
      toast("保存画面设置失败: " + e.message, "error", 5000);
    }
  }

  async function quickHideFloating() {
    try {
      const res = await api("/api/game-view/hide-floating", { method: "POST", body: "{}" });
      const saved = $("gvSaved");
      if (saved) saved.textContent = res.message || "已即时隐藏悬浮条";
      toast(res.message || "已即时隐藏悬浮条", res.applied > 0 ? "ok" : "error", 4200);
    } catch (e) {
      toast("快捷隐藏悬浮条失败: " + e.message, "error", 5000);
    }
  }

  // ── 原版「更多设置」9 品类（日常/刷怪/背包清理/物品整理/荣誉兑换/中枢设置/自动换区/物品赠送/自动抽奖） ──
  function moreClone(o) { return JSON.parse(JSON.stringify(o || {})); }
  function escMore(s) {
    return String(s === null || s === undefined ? "" : s).replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }
  function moreGet(obj, path) {
    if (!path) return undefined;
    const parts = String(path).split(".");
    let cur = obj;
    for (const p of parts) {
      if (cur === null || cur === undefined || typeof cur !== "object") return undefined;
      cur = cur[p];
    }
    return cur;
  }
  function moreSet(obj, path, value) {
    const parts = String(path).split(".");
    let cur = obj;
    for (let i = 0; i < parts.length - 1; i++) {
      const p = parts[i];
      if (!cur[p] || typeof cur[p] !== "object" || Array.isArray(cur[p])) cur[p] = {};
      cur = cur[p];
    }
    cur[parts[parts.length - 1]] = value;
  }
  function moreOptValue(o) { return (o && typeof o === "object" && !Array.isArray(o)) ? o.value : o; }
  function moreOptLabel(o) { return (o && typeof o === "object" && !Array.isArray(o)) ? (o.label !== undefined ? o.label : o.value) : o; }
  function moreValHas(arr, v) {
    if (!Array.isArray(arr)) return false;
    return arr.some((x) => String(x) === String(v));
  }
  function moreFieldWrap(f, inner) {
    const cls = `more-field more-field-${f.type || "text"}`;
    return `<div class="${cls}">${inner}</div>`;
  }
  function morePickedLabel(f, val) {
    const v = moreGet(state.moreConfig || {}, f.path || "");
    return Array.isArray(v) && v.length ? v.join("、") : "未选择";
  }
  function renderMoreField(f, cfg, tabId) {
    if (f.type === "reference") {
      return `<div class="more-field"><div class="more-ref"><b>${escMore(f.label)}</b>${escMore(f.text || "")}</div></div>`;
    }
    const path = f.key || "";
    const val = path ? moreGet(cfg, path) : undefined;
    const pid = escMore(path);
    const pre = f.label ? escMore(f.label) : "";
    const suf = f.suffix ? `<span class="more-unit">${escMore(f.suffix)}</span>` : "";
    const trail = f.trailing ? `<span class="more-trailing">${escMore(f.trailing)}</span>` : "";
    if (f.type === "bool") {
      return `<label class="more-field more-bool"><input type="checkbox" data-more-path="${pid}" data-more-type="bool" ${val ? "checked" : ""}> <span>${pre}</span></label>`;
    }
    if (f.type === "number") {
      return `<label class="more-field more-inline">${pre}<input type="number" data-more-path="${pid}" data-more-type="number" min="${f.min !== undefined ? f.min : 0}" max="${f.max !== undefined ? f.max : 999999}" step="1" value="${escMore(val === undefined || val === null ? "" : val)}">${suf}${trail}</label>`;
    }
    if (f.type === "text" || f.type === "time" || f.type === "text_int") {
      const it = f.type === "time" ? "time" : "text";
      const dt = f.type === "text_int" ? "text_int" : "text";
      return `<label class="more-field more-inline">${pre}<input type="${it}" ${f.type === "text_int" ? 'inputmode="numeric"' : ""} data-more-path="${pid}" data-more-type="${dt}" value="${escMore(val === undefined || val === null ? "" : val)}">${suf}${trail}</label>`;
    }
    if (f.type === "select") {
      const opts = (f.options || []).map((o) => {
        const ov = String(moreOptValue(o));
        return `<option value="${escMore(ov)}" ${String(val) === ov ? "selected" : ""}>${escMore(moreOptLabel(o))}</option>`;
      }).join("");
      return `<label class="more-field more-inline">${pre}<select data-more-path="${pid}" data-more-type="text">${opts || '<option value="">（暂无选项）</option>'}</select>${suf}${trail}</label>`;
    }
    if (f.type === "select_bool") {
      const opts = (f.options || []).map((o) => {
        const ov = String(moreOptValue(o));
        return `<option value="${ov}" ${String(!!val) === ov ? "selected" : ""}>${escMore(moreOptLabel(o))}</option>`;
      }).join("");
      return `<label class="more-field more-inline">${pre}<select data-more-path="${pid}" data-more-type="select_bool">${opts}</select>${suf}${trail}</label>`;
    }
    if (f.type === "radio") {
      const items = (f.options || []).map((o) => {
        const ov = moreOptValue(o);
        const raw = escMore(JSON.stringify(ov));
        const on = String(val) === String(ov);
        return `<label class="more-radio"><input type="radio" name="more_${pid || tabId}" data-more-path="${pid}" data-more-type="radio" data-more-value="${raw}" ${on ? "checked" : ""}> <span>${escMore(moreOptLabel(o))}</span></label>`;
      }).join("");
      return `<div class="more-field more-radio-group">${items}</div>`;
    }
    if (f.type === "lines") {
      const txt = Array.isArray(val) ? val.join("\n") : String(val || "");
      return `<label class="more-field more-lines" style="grid-column:1/-1">${pre}<textarea rows="3" data-more-path="${pid}" data-more-type="lines" placeholder="${escMore(f.placeholder || "每行一项")}">${escMore(txt)}</textarea></label>`;
    }
    if (f.type === "multi") {
      const arr = Array.isArray(val) ? val : [];
      const options = f.options || [];
      let html = `<div class="more-field more-multi"><div class="more-multi-head"><span>${pre}（已选 ${arr.length}/${options.length}）</span>`;
      html += `<span class="more-multi-tools"><button type="button" class="more-mini-btn" data-more-multi="all" data-more-path="${pid}">全选</button><button type="button" class="more-mini-btn" data-more-multi="none" data-more-path="${pid}">全不选</button></span></div>`;
      let lastGroup = "";
      let gridOpen = false;
      for (const o of options) {
        const ov = moreOptValue(o);
        const group = (o && typeof o === "object" && o.group) ? o.group : "";
        if (group !== lastGroup && group) {
          if (gridOpen) { html += "</div>"; gridOpen = false; }
          html += `<div class="more-group-head"><span class="more-group-label">${escMore(group)}</span>`;
          if (f.group_tools) {
            const gRaw = escMore(group);
            html += `<span class="more-group-tools"><button type="button" class="more-mini-btn" data-more-group="all" data-more-group-val="${gRaw}" data-more-path="${pid}">全选</button><button type="button" class="more-mini-btn" data-more-group="none" data-more-group-val="${gRaw}" data-more-path="${pid}">全不选</button></span>`;
          }
          html += `</div><div class="more-multi-grid">`;
          gridOpen = true;
          lastGroup = group;
        } else if (!gridOpen) {
          html += `<div class="more-multi-grid">`;
          gridOpen = true;
        }
        const checked = moreValHas(arr, ov);
        const raw = escMore(JSON.stringify(ov));
        html += `<label class="more-opt"><input type="checkbox" data-more-path="${pid}" data-more-type="multi" data-more-value="${raw}" ${checked ? "checked" : ""}> <span>${escMore(moreOptLabel(o))}</span></label>`;
      }
      if (gridOpen) html += "</div>";
      html += "</div>";
      return html;
    }
    if (f.type === "season_items") {
      const arr = Array.isArray(val) ? val : [];
      const opts = f.options || [];
      const total = opts.reduce((n, s) => n + ((s.items || []).length), 0);
      let html = `<div class="more-field more-season-items"><div class="more-multi-head"><span>${pre}（已选 ${arr.length}/${total}）</span><span class="more-multi-tools"><button type="button" class="more-mini-btn" data-more-multi="all" data-more-path="${pid}">全选</button><button type="button" class="more-mini-btn" data-more-multi="none" data-more-path="${pid}">全不选</button></span></div>`;
      for (const sec of opts) {
        const items = sec.items || [];
        html += `<div class="season-block"><div class="season-sep">━━━━━━ ${escMore(sec.season)} ━━━━━━</div><div class="more-multi-grid season-grid">`;
        for (const it of items) {
          const on = moreValHas(arr, it);
          const raw = escMore(JSON.stringify(it));
          html += `<label class="more-opt"><input type="checkbox" data-more-path="${pid}" data-more-type="multi" data-more-value="${raw}" ${on ? "checked" : ""}> <span>${escMore(it)}</span></label>`;
        }
        html += "</div></div>";
      }
      html += "</div>";
      return html;
    }
    if (f.type === "backpack") {
      const arr = Array.isArray(cfg.backpack_cleanup_checked) ? cfg.backpack_cleanup_checked : [];
      const options = f.options || [];
      const wish = cfg.wishbox_select || {};
      const mkOpt = (it) => `<label class="more-opt"><input type="checkbox" data-more-path="backpack_cleanup_checked" data-more-type="multi" data-more-value="${escMore(JSON.stringify(it))}" ${arr.includes(it) ? "checked" : ""}> <span>${escMore(it)}</span></label>`;
      let html = `<div class="more-field more-backpack"><div class="more-multi-grid">`;
      html += options.slice(0, 8).map(mkOpt).join("");
      html += `</div><details class="more-details"><summary>▸ 兽魂档位设置（点击展开）</summary><div class="more-box-grid">`;
      for (const bl of (f.box_levels || [])) {
        const cur = wish[bl.item_id];
        const allowed = (f.box_options || []).slice(0, bl.allowed_count || (f.box_options || []).length);
        const opts = allowed.map((name, idx) => {
          const val = 501 + idx;
          return `<option value="${val}" ${Number(cur) === val ? "selected" : ""}>${escMore(name)}</option>`;
        }).join("");
        html += `<label class="more-inline more-box-row"><span>${escMore(bl.label)}</span><select data-more-path="wishbox_select.${escMore(bl.item_id)}" data-more-type="number">${opts}</select></label>`;
      }
      html += `</div></details>`;
      html += `<div class="more-multi-grid">${options.slice(8, 9).map(mkOpt).join("")}</div>`;
      html += `<details class="more-details"><summary>▸ 开出物选择（点击展开）</summary><div class="more-box-grid"><label class="more-inline more-box-row"><span>材料礼包开出物</span><select data-more-path="${escMore(f.out_key || "material_gift_choice")}" data-more-type="text">${(f.out_options || []).map((n) => `<option value="${escMore(n)}" ${cfg[f.out_key || "material_gift_choice"] === n ? "selected" : ""}>${escMore(n)}</option>`).join("")}</select></label></div></details>`;
      html += `<div class="more-multi-grid">${options.slice(9).map(mkOpt).join("")}</div>`;
      html += `<div class="more-multi-head more-backpack-foot"><span>已选 ${arr.length}/${options.length}</span><span class="more-multi-tools"><button type="button" class="more-mini-btn" data-more-multi="all" data-more-path="backpack_cleanup_checked">全选</button><button type="button" class="more-mini-btn" data-more-multi="none" data-more-path="backpack_cleanup_checked">全不选</button></span></div></div>`;
      return html;
    }
    if (f.type === "honor") {
      const cur = (val && typeof val === "object") ? val : {};
      const groups = f.options || [];
      if (!groups.some((g) => g.name === state.moreHonorSelected)) state.moreHonorSelected = groups.length ? groups[0].name : "";
      let list = "";
      for (const g of groups) {
        const picked = Array.isArray(cur[g.name]) ? cur[g.name] : [];
        const on = g.name === state.moreHonorSelected;
        list += `<button type="button" class="honor-wuhun${on ? " active" : ""}" data-more-honor-pick="${escMore(g.name)}"><span>${escMore(g.name)}</span><span class="honor-cnt">${picked.length ? "已选 " + picked.length + "/3" : ""}</span></button>`;
      }
      const selGroup = groups.find((g) => g.name === state.moreHonorSelected) || groups[0];
      let skills = "";
      if (selGroup) {
        const picked = Array.isArray(cur[selGroup.name]) ? cur[selGroup.name] : [];
        for (const sk of (selGroup.skills || [])) {
          const on = picked.includes(sk.name);
          const disabled = (!on && picked.length >= 3) ? "disabled" : "";
          skills += `<label class="more-opt honor-skill"><input type="checkbox" data-more-type="honor" data-more-honor="${escMore(selGroup.name)}" data-more-skill="${escMore(sk.name)}" ${on ? "checked" : ""} ${disabled}> <span>${escMore(sk.name)}（${escMore(sk.price)}荣誉币）</span></label>`;
        }
      }
      return `<div class="more-field more-honor"><div class="more-honor-title">${escMore(selGroup ? selGroup.name : "")} <span class="meta">已选 ${selGroup ? ((cur[selGroup.name] || []).length) : 0}/3</span></div><div class="more-honor-wrap"><div class="more-honor-list">${list}</div><div class="more-honor-skills">${skills || '<span class="meta">（无技能书数据）</span>'}</div></div></div>`;
    }
    if (f.type === "gift_tree") {
      const picks = Array.isArray(val) ? val : [];
      const groups = f.options || [];
      let rows = "";
      for (const grp of groups) {
        const tiers = grp.tiers || [];
        rows += `<div class="gift-chain"><div class="gift-chain-name">◆ ${escMore(tiers[0] ? tiers[0].name.replace(/[ⅠⅡⅢⅣ]+$/, "") : "礼包")}</div><div class="gift-tiers">`;
        for (const t of tiers) {
          const on = picks.includes(t.name);
          const price = t.price > 0 ? `${t.price} 钻` : (t.gold > 0 ? `${t.gold} 金币` : "免费");
          rows += `<label class="more-opt gift-tier" data-gift-name="${escMore(t.name)}"><input type="checkbox" data-more-path="${pid}" data-more-type="multi" data-more-value="${escMore(JSON.stringify(t.name))}" ${on ? "checked" : ""}> <span>${escMore(t.name)}</span> <span class="gift-price">${escMore(price)}</span> <span class="gift-lv">开放等级：—</span></label>`;
        }
        rows += "</div></div>";
      }
      return `<div class="more-field more-gift-tree"><input type="search" id="giftTreeFilter" class="ref-input gift-filter" placeholder="${escMore(f.filter_placeholder || "过滤礼包")}" data-more-filter="gift"><div class="gift-actions"><button type="button" class="more-mini-btn" data-more-gift="free">全选金币/免费</button><button type="button" class="more-mini-btn" data-more-gift="none">全不选</button><span class="meta">已选 ${picks.length} 项</span></div><div class="gift-tree">${rows}</div></div>`;
    }
    if (f.type === "gift_items") {
      const selected = Array.isArray(cfg.item_gift_cfg && cfg.item_gift_cfg.selected) ? cfg.item_gift_cfg.selected : [];
      const live = state.moreGiftItems || [];
      const liveByKey = new Map(live.map((it) => [String(it.key || it.name || ""), it]));
      const seen = new Set();
      let opts = selected.map((x) => {
        seen.add(String(x));
        const it = liveByKey.get(String(x));
        const label = it ? `${it.name || x}${it.num ? " ×" + it.num : ""}${it.where ? " · " + it.where : ""}${it.nick ? " · " + it.nick : ""}` : x;
        return `<option value="${escMore(x)}" selected>${escMore(label)}</option>`;
      }).join("");
      for (const it of live) {
        const key = String(it.key || it.name || "");
        if (!key || seen.has(key)) continue;
        seen.add(key);
        const label = `${it.name || key}${it.num ? " ×" + it.num : ""}${it.where ? " · " + it.where : ""}${it.nick ? " · " + it.nick : ""}`;
        opts += `<option value="${escMore(key)}" ${selected.includes(key) ? "selected" : ""}>${escMore(label)}</option>`;
      }
      return `<div class="more-field more-inline more-gift-items"><label>物品：<select data-more-path="${pid}" data-more-type="gift_select">${opts || '<option value="">（点「刷新物品」加载可赠送物品）</option>'}</select></label><button type="button" class="more-btn" data-more-action="refresh_items">${escMore(f.action_label || "刷新物品")}</button><span class="more-unverified">未实机验证</span><span class="meta">${live.length ? `已扫描 ${live.length} 项可赠物品` : "尚未刷新"}</span></div>`;
    }
    if (f.type === "gift_selected") {
      const selected = Array.isArray(cfg.item_gift_cfg && cfg.item_gift_cfg.selected) ? cfg.item_gift_cfg.selected : [];
      return `<div class="more-field more-gift-selected"><span>${escMore(f.label)}</span><span class="more-gift-picked">${selected.length ? escMore(selected.join("、")) : "未选择"}</span></div>`;
    }
    if (f.type === "gift_summary") {
      const tabs = f.tabs || ["背包 / 仓库", "魂核"];
      const sm = state.moreGiftSummary || {};
      const accs = state.moreGiftAccounts || [];
      const bodyHtml = (name) => {
        const rows = Array.isArray(sm[name]) ? sm[name] : [];
        if (!rows.length) return "（暂无数据 — 点上方「刷新物品」扫描所有窗口）";
        return rows.map((r) => `<div class="gift-summary-row">${escMore(r.name)} ×${escMore(r.count)}</div>`).join("");
      };
      const accHtml = accs.length ? `<div class="meta">在线账号：${accs.map((a) => escMore(`${a.nick || "?"}(${a.server || "?"})`)).join("、")}</div>` : "";
      return `<div class="more-field more-gift-summary"><div class="gift-summary-tabs">${tabs.map((t, i) => `<button type="button" class="gift-summary-tab${i === 0 ? " active" : ""}" data-more-summary-tab="${i}">${escMore(t)}</button>`).join("")}</div>${tabs.map((t, i) => `<div class="gift-summary-body${i === 0 ? "" : " hidden"}" data-more-summary-body="${i}">${bodyHtml(t)}</div>`).join("")}${accHtml}</div>`;
    }
    if (f.type === "log_view") {
      return `<textarea class="more-log" readonly placeholder=""></textarea>`;
    }
    if (f.type === "account_picker") {
      const tr = cfg.item_transfer_cfg || {};
      let accHtml = "";
      if (state.moreTransferAccounts) {
        const accs = state.accounts || [];
        if (!accs.length) accHtml = '<div class="meta">账号库为空，请先在主窗口添加链接。</div>';
        else {
          accHtml = `<div class="transfer-acc-grid"><div class="transfer-col"><div class="transfer-col-head">目标账号（○单选）</div>${accs.map((a) => `<label class="more-opt"><input type="radio" name="moreTransferTarget" data-more-type="transfer_target" data-more-value="${escMore(a.alias || a.id)}" ${String(tr.target || "") === String(a.alias || a.id) ? "checked" : ""}> <span>${escMore(a.alias || a.id)}</span></label>`).join("")}</div><div class="transfer-col"><div class="transfer-col-head">源账号（✓多选）</div>${accs.map((a) => `<label class="more-opt"><input type="checkbox" data-more-type="transfer_source" data-more-value="${escMore(a.alias || a.id)}" ${Array.isArray(tr.sources) && tr.sources.includes(a.alias || a.id) ? "checked" : ""}> <span>${escMore(a.alias || a.id)}</span></label>`).join("")}</div></div>`;
        }
      } else {
        accHtml = '<div class="meta">（点击上方「刷新账号列表」加载账号）</div>';
      }
      return `<div class="more-field more-account-picker"><button type="button" class="more-btn" data-more-action="refresh_accounts">${escMore(f.action_label || "刷新账号列表")}</button><div id="moreTransferAccounts">${accHtml}</div></div>`;
    }
    if (f.type === "auction_list") {
      const goods = state.moreAuctionGoods || [];
      const sel = state.moreAuctionSelected || new Set();
      let box = escMore(f.empty || "");
      if (goods.length) {
        box = `<div class="more-auction-goods">${goods.map((g, i) => {
          const name = g.name || g.goods_id || ("商品#" + (i + 1));
          const id = String(g.goods_id || g.name || i);
          const price = (g.price !== undefined && g.price !== null && g.price !== "") ? ("一口价 " + g.price) : "";
          return `<label class="more-opt"><input type="checkbox" data-more-auction-goods="${escMore(id)}" data-more-auction-name="${escMore(name)}" ${sel.has(id) ? "checked" : ""}> <span>${escMore(name)} ${escMore(price)}</span></label>`;
        }).join("")}</div>`;
      }
      const status = goods.length
        ? `已读取在售商品 ${goods.length} 项，已勾选 ${sel.size} 项（协议未实机验证）`
        : (f.status || "状态：等待操作");
      return `<div class="more-field more-auction-list"><div class="more-auction-status">${escMore(status)}</div><div class="more-auction-listbox">${box}</div><div class="more-auction-desc">${escMore(f.desc || "")}</div></div>`;
    }
    return "";
  }
  function renderMoreSettingsCard() {
    const tabsEl = $("moreTabs"); const panel = $("morePanel");
    if (!tabsEl || !panel) return;
    const schema = state.moreSchema || [];
    const cfg = state.moreConfig || {};
    if ($("moreMeta")) {
      $("moreMeta").textContent = `共 ${schema.length} 个分类 · 改动即时写入 config.json；执行动作已接入真实执行层，无窗口/未校准/未登录会如实报错，仍无法实机验证的标注「未实机验证」`;
    }
    if (!schema.length) { tabsEl.innerHTML = ""; panel.innerHTML = '<p class="hint">更多设置加载中…</p>'; return; }
    if (!schema.some((t) => t.id === state.moreTab)) state.moreTab = schema[0].id;
    tabsEl.innerHTML = schema.map((t) => `<button type="button" role="tab" class="more-tab${t.id === state.moreTab ? " active" : ""}" data-more-tab="${escMore(t.id)}" aria-selected="${t.id === state.moreTab ? "true" : "false"}">${escMore(t.label)}</button>`).join("");
    const tab = schema.find((t) => t.id === state.moreTab) || schema[0];
    panel.innerHTML = (tab.sections || []).map((sec) => {
      const fields = (sec.fields || []).map((f) => renderMoreField(f, cfg, tab.id)).join("");
      const actions = (sec.actions || []).length
        ? `<div class="more-section-actions">${sec.actions.map((a) => `<button type="button" class="more-btn${a.danger ? " more-btn-danger" : ""}" data-more-action="${escMore(a.action)}">${escMore(a.label)}</button>${a.unverified ? '<span class="more-unverified" title="该动作尚未在真实游戏窗口完整实机验证">未实机验证</span>' : ""}`).join("")}</div>` : "";
      const notes = (sec.notes && sec.notes.length) ? sec.notes.map((n) => `<p class="more-note">${escMore(n)}</p>`).join("") : (sec.note ? `<p class="more-note">${escMore(sec.note)}</p>` : "");
      const secBadge = sec.unverified ? ' <span class="more-unverified" title="该分类涉及的能力尚未在真实游戏窗口完整实机验证">未实机验证</span>' : "";
      return `<div class="more-section" data-more-section="${escMore(sec.id || "")}"><div class="more-sec-head"><h3>${escMore(sec.title || "")}${secBadge}</h3></div><div class="more-fields">${fields}</div>${actions}${notes}</div>`;
    }).join("");
    if ($("moreSource")) {
      $("moreSource").textContent = `来源：xiaoli-full-inventory/ui_inventory.json 原版运行实例控件树 · ${tab.summary || ""}`;
    }
    if ($("morePill")) $("morePill").textContent = `${schema.length} 品类`;
  }
  function loadMoreSettings(data) {
    if (!data || !Array.isArray(data.schema)) return;
    state.moreData = data;
    state.moreSchema = data.schema || [];
    state.moreConfig = moreClone(data.config || {});
    state.moreUncalibrated = data.uncalibrated || {};
    state.moreMeta = data.meta || {};
    if (data.dialog_title && $("moreDialogTitle")) $("moreDialogTitle").textContent = data.dialog_title;
    if (!state.moreTab || !state.moreSchema.some((t) => t.id === state.moreTab)) {
      state.moreTab = state.moreSchema.length ? state.moreSchema[0].id : "daily";
    }
    renderMoreSettingsCard();
  }
  async function refreshMoreSettings() {
    try {
      const data = await api("/api/more-settings");
      loadMoreSettings(data);
    } catch (e) { /* ignore */ }
  }
  function moreSchemaField(path) {
    const tab = (state.moreSchema || []).find((t) => t.id === state.moreTab);
    for (const sec of ((tab && tab.sections) || [])) {
      for (const f of (sec.fields || [])) {
        if (f.key === path) return f;
      }
    }
    return null;
  }
  function queueMoreSave() {
    const saved = $("moreSaved");
    if (saved) saved.textContent = "保存中…";
    clearTimeout(state.moreSaveTimer);
    state.moreSaveTimer = setTimeout(async () => {
      try {
        const data = await api("/api/more-settings", { method: "POST", body: JSON.stringify({ config: state.moreConfig }) });
        if (state.boot) state.boot.more_settings = data;
        if ($("moreSaved")) $("moreSaved").textContent = "已自动保存";
        renderSteps();
      } catch (e) {
        if ($("moreSaved")) $("moreSaved").textContent = "保存失败";
        toast("保存更多设置失败: " + e.message, "error", 5000);
      }
    }, 320);
  }
  function onMoreChange(e) {
    const el = e.target;
    if (!el || !el.dataset) return;
    if (el.dataset.moreAuctionGoods !== undefined) {
      const id = String(el.dataset.moreAuctionGoods || "");
      if (!state.moreAuctionSelected) state.moreAuctionSelected = new Set();
      if (el.checked) state.moreAuctionSelected.add(id);
      else state.moreAuctionSelected.delete(id);
      const st = document.querySelector(".more-auction-status");
      if (st) st.textContent = `已读取在售商品 ${(state.moreAuctionGoods || []).length} 项，已勾选 ${state.moreAuctionSelected.size} 项（协议未实机验证）`;
      return;
    }
    const type = el.dataset.moreType;
    if (!type) return;
    const draft = state.moreConfig || (state.moreConfig = {});
    if (type === "bool") {
      moreSet(draft, el.dataset.morePath, !!el.checked);
      queueMoreSave();
      return;
    }
    if (type === "number") {
      const n = el.value === "" ? 0 : Number(el.value);
      moreSet(draft, el.dataset.morePath, Number.isFinite(n) ? n : 0);
      queueMoreSave();
      return;
    }
    if (type === "text_int") {
      const n = parseInt(el.value, 10);
      moreSet(draft, el.dataset.morePath, Number.isFinite(n) ? n : 0);
      queueMoreSave();
      return;
    }
    if (type === "text") {
      moreSet(draft, el.dataset.morePath, el.value);
      queueMoreSave();
      return;
    }
    if (type === "select_bool") {
      moreSet(draft, el.dataset.morePath, el.value === "true");
      queueMoreSave();
      return;
    }
    if (type === "radio") {
      let v;
      try { v = JSON.parse(el.dataset.moreValue); } catch (err) { v = el.dataset.moreValue; }
      moreSet(draft, el.dataset.morePath, v);
      queueMoreSave();
      return;
    }
    if (type === "lines") {
      const arr = String(el.value || "").split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
      moreSet(draft, el.dataset.morePath, arr);
      queueMoreSave();
      return;
    }
    if (type === "multi") {
      const path = el.dataset.morePath;
      let v;
      try { v = JSON.parse(el.dataset.moreValue); } catch (err) { v = el.dataset.moreValue; }
      let arr = moreGet(draft, path);
      arr = Array.isArray(arr) ? arr.slice() : [];
      if (el.checked) {
        if (!moreValHas(arr, v)) arr.push(v);
      } else {
        arr = arr.filter((x) => String(x) !== String(v));
      }
      moreSet(draft, path, arr);
      renderMoreSettingsCard();
      queueMoreSave();
      return;
    }
    if (type === "honor") {
      const wuhun = el.dataset.moreHonor;
      const skill = el.dataset.moreSkill;
      const all = moreGet(draft, "honor_exchange_cfg");
      const cur = (all && typeof all === "object") ? all : {};
      let arr = Array.isArray(cur[wuhun]) ? cur[wuhun].slice() : [];
      if (el.checked) {
        if (!arr.includes(skill) && arr.length < 3) arr.push(skill);
      } else {
        arr = arr.filter((x) => x !== skill);
      }
      if (arr.length) cur[wuhun] = arr; else delete cur[wuhun];
      moreSet(draft, "honor_exchange_cfg", cur);
      renderMoreSettingsCard();
      queueMoreSave();
      return;
    }
    if (type === "gift_select") {
      const val = el.value;
      moreSet(draft, el.dataset.morePath, val ? [val] : []);
      renderMoreSettingsCard();
      queueMoreSave();
      return;
    }
    if (type === "transfer_target") {
      const cfgT = draft.item_transfer_cfg || (draft.item_transfer_cfg = {});
      cfgT.target = el.dataset.moreValue || "";
      queueMoreSave();
      return;
    }
    if (type === "transfer_source") {
      const cfgT = draft.item_transfer_cfg || (draft.item_transfer_cfg = {});
      let arr = Array.isArray(cfgT.sources) ? cfgT.sources.slice() : [];
      const v = el.dataset.moreValue || "";
      if (el.checked) { if (!arr.includes(v)) arr.push(v); }
      else arr = arr.filter((x) => x !== v);
      cfgT.sources = arr;
      queueMoreSave();
      return;
    }
  }
  function onMoreInput(e) {
    const el = e.target;
    if (!el || !el.dataset || !el.dataset.moreFilter) return;
    const q = String(el.value || "").trim().toLowerCase();
    const isGift = el.dataset.moreFilter === "gift";
    document.querySelectorAll(isGift ? ".gift-tier" : ".task-row").forEach((row) => {
      const txt = String(row.dataset.giftName || row.textContent || "").toLowerCase();
      row.classList.toggle("hidden", !!q && !txt.includes(q));
    });
  }
  function moreActionOptions(path) {
    const tab = (state.moreSchema || []).find((t) => t.id === state.moreTab);
    for (const sec of ((tab && tab.sections) || [])) {
      for (const f of (sec.fields || [])) {
        const p = f.path || f.key;
        if (p === path) {
          if (f.type === "season_items") return (f.options || []).flatMap((s) => s.items || []);
          return f.options || [];
        }
      }
    }
    if (path === "backpack_cleanup_checked") return [];
    return [];
  }
  async function onMoreClick(e) {
    const target = e.target.closest ? e.target : null;
    if (!target) return;
    const tabBtn = target.closest("[data-more-tab]");
    if (tabBtn) {
      state.moreTab = tabBtn.dataset.moreTab;
      if ($("moreSaved")) $("moreSaved").textContent = "";
      if ($("moreActionStatus")) { $("moreActionStatus").classList.remove("show"); $("moreActionStatus").textContent = ""; }
      renderMoreSettingsCard();
      return;
    }
    const honorPick = target.closest("[data-more-honor-pick]");
    if (honorPick) {
      state.moreHonorSelected = honorPick.dataset.moreHonorPick;
      renderMoreSettingsCard();
      return;
    }
    const summaryTab = target.closest("[data-more-summary-tab]");
    if (summaryTab) {
      const idx = summaryTab.dataset.moreSummaryTab || "0";
      document.querySelectorAll(".gift-summary-tab").forEach((b) => b.classList.toggle("active", b === summaryTab));
      document.querySelectorAll("[data-more-summary-body]").forEach((b) => b.classList.toggle("hidden", b.dataset.moreSummaryBody !== idx));
      return;
    }
    const giftBtn = target.closest("[data-more-gift]");
    if (giftBtn) {
      const draft = state.moreConfig || (state.moreConfig = {});
      const cfgG = draft.gift_buy_cfg || (draft.gift_buy_cfg = {});
      if (giftBtn.dataset.moreGift === "none") cfgG.picks = [];
      else {
        const field = moreSchemaField("gift_buy_cfg.picks");
        const names = [];
        for (const grp of ((field && field.options) || [])) {
          for (const t of (grp.tiers || [])) {
            if (Number(t.price) <= 0) names.push(t.name);
          }
        }
        const uniq = [];
        for (const n of names) if (!uniq.includes(n)) uniq.push(n);
        cfgG.picks = uniq;
      }
      renderMoreSettingsCard();
      queueMoreSave();
      return;
    }
    const multiBtn = target.closest("[data-more-multi]");
    if (multiBtn) {
      const path = multiBtn.dataset.morePath;
      const mode = multiBtn.dataset.moreMulti;
      const field = moreSchemaField(path);
      const draft = state.moreConfig || (state.moreConfig = {});
      const options = path === "backpack_cleanup_checked"
        ? ((field && field.options) || [])
        : moreActionOptions(path);
      const vals = mode === "all" ? options.map(moreOptValue) : [];
      moreSet(draft, path, vals);
      renderMoreSettingsCard();
      queueMoreSave();
      return;
    }
    const groupBtn = target.closest("[data-more-group]");
    if (groupBtn) {
      const path = groupBtn.dataset.morePath;
      const group = groupBtn.dataset.moreGroupVal;
      const mode = groupBtn.dataset.moreGroup;
      const field = moreSchemaField(path);
      const draft = state.moreConfig || (state.moreConfig = {});
      const opts = ((field && field.options) || []).filter((o) => (o && o.group) === group).map(moreOptValue);
      let arr = moreGet(draft, path);
      arr = Array.isArray(arr) ? arr.slice() : [];
      for (const v of opts) {
        const has = moreValHas(arr, v);
        if (mode === "all" && !has) arr.push(v);
        if (mode === "none" && has) arr = arr.filter((x) => String(x) !== String(v));
      }
      moreSet(draft, path, arr);
      renderMoreSettingsCard();
      queueMoreSave();
      return;
    }
    const actBtn = target.closest("[data-more-action]");
    if (actBtn) {
      const action = actBtn.dataset.moreAction;
      if (action === "auction_all" || action === "auction_none") {
        const goods = state.moreAuctionGoods || [];
        if (!goods.length) {
          showMoreActionStatus("暂无在售商品 — 请先在已打开并登录的游戏窗口中点「刷新商品表」", false);
          return;
        }
        state.moreAuctionSelected = action === "auction_all"
          ? new Set(goods.map((g, i) => String(g.goods_id || g.name || i)))
          : new Set();
        renderMoreSettingsCard();
        return;
      }
      if (action === "refresh_accounts") {
        await runMoreAction(action, actBtn, { openAccounts: true });
        return;
      }
      await runMoreAction(action, actBtn);
    }
  }
  function showMoreActionStatus(msg, ok) {
    const st = $("moreActionStatus");
    if (st) {
      st.textContent = msg || "";
      st.classList.add("show");
    }
    toast(msg || "操作完成", ok ? "ok" : "error", ok ? 4600 : 6200);
  }
  async function runMoreAction(action, btn, opts) {
    opts = opts || {};
    try {
      if (btn) btn.disabled = true;
      // 先把当前页最新配置落盘，保证服务端执行层读到刚编辑的值
      if (state.moreSaveTimer) {
        clearTimeout(state.moreSaveTimer);
        state.moreSaveTimer = null;
        try {
          const sd = await api("/api/more-settings", { method: "POST", body: JSON.stringify({ config: state.moreConfig }) });
          if (state.boot) state.boot.more_settings = sd;
          if ($("moreSaved")) $("moreSaved").textContent = "已自动保存";
        } catch (e) { /* 保存失败时继续按后端现有配置执行并如实报错 */ }
      }
      const payload = {};
      const gcfg = (state.moreConfig && state.moreConfig.item_gift_cfg) || {};
      if (state.moreTab === "gift" && action === "start") {
        payload.target_id = gcfg.target_id || "";
        payload.server = gcfg.server || "";
        payload.num = gcfg.num || 1;
        payload.msg = gcfg.msg || "";
        payload.selected = Array.isArray(gcfg.selected) ? gcfg.selected : [];
      }
      if (state.moreTab === "hub" && action === "execute_once") {
        const names = [];
        for (const id of (state.moreAuctionSelected || [])) {
          const g = (state.moreAuctionGoods || []).find((x, i) => String(x.goods_id || x.name || i) === String(id));
          if (g) names.push(g.name || g.goods_id || id);
        }
        payload.selected = names;
      }
      const res = await fetch("/api/more-settings/action", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tab: state.moreTab, action: action, payload: payload }),
      });
      const data = await res.json().catch(() => ({}));
      if (action === "refresh_items" && data.ok) {
        state.moreGiftItems = data.items || [];
        state.moreGiftAccounts = data.accounts || [];
        state.moreGiftSummary = data.summary || {};
        renderMoreSettingsCard();
      }
      if (action === "refresh_goods" && data.ok) {
        state.moreAuctionGoods = data.goods || [];
        state.moreAuctionSelected = new Set();
        renderMoreSettingsCard();
      }
      if (action === "refresh_accounts") {
        state.moreTransferAccounts = true;
        try { await loadAccounts(); } catch (err) { /* ignore */ }
        renderMoreSettingsCard();
      }
      if (opts.openAccounts && data.ok) state.moreTransferAccounts = true;
      let msg = data.message || data.error || "操作完成";
      if (data.unverified && msg.indexOf("未实机验证") < 0) msg += "（未实机验证）";
      showMoreActionStatus(msg, !!data.ok);
      if (action === "start" && state.moreTab === "draw" && data.ok) setTimeout(refreshMoreSettings, 1200);
    } catch (e) {
      showMoreActionStatus("操作失败: " + e.message, false);
    } finally {
      if (btn) btn.disabled = false;
    }
  }
  async function saveMoreSettings() {
    clearTimeout(state.moreSaveTimer);
    try {
      const data = await api("/api/more-settings", { method: "POST", body: JSON.stringify({ config: state.moreConfig }) });
      loadMoreSettings(data);
      if ($("moreSaved")) $("moreSaved").textContent = "已保存（写入 config.json），下次运行生效";
      if (state.boot) state.boot.more_settings = data;
      renderSteps();
    } catch (e) {
      toast("保存更多设置失败: " + e.message, "error", 5000);
    }
  }
  async function resetMoreTab() {
    const tab = state.moreTab;
    if (!confirm("恢复当前页默认值？仅影响当前品类，其他设置不变。")) return;
    try {
      const data = await api("/api/more-settings/reset", { method: "POST", body: JSON.stringify({ tab: tab }) });
      loadMoreSettings(data);
      if ($("moreSaved")) $("moreSaved").textContent = "已恢复本页默认值";
      toast("已恢复当前页默认值", "ok");
      if (state.boot) state.boot.more_settings = data;
    } catch (e) {
      toast("恢复默认失败: " + e.message, "error", 5000);
    }
  }
  function openMoreSettingsModal() {
    const modal = $("moreSettingsModal");
    if (!modal) return;
    modal.classList.remove("hidden");
    if ($("settingsModal")) $("settingsModal").classList.add("hidden");
    if ($("drawerOverlay")) $("drawerOverlay").classList.add("hidden");
    refreshMoreSettings();
  }
  function closeMoreSettingsModal() {
    const pending = !!state.moreSaveTimer;
    clearTimeout(state.moreSaveTimer);
    state.moreSaveTimer = null;
    const modal = $("moreSettingsModal");
    if (modal) modal.classList.add("hidden");
    // 关闭时若还有 320ms 防抖内的修改未落盘，立即保存，避免编辑丢失
    if (pending) saveMoreSettings();
  }

  // ── 拍卖许可（威望，独立于钻石消费许可） ──
  function aucIntField(id, fallback = 0) {
    const n = parseInt(($(id) && $(id).value) || String(fallback), 10);
    return Number.isFinite(n) && n > 0 ? n : 0;
  }

  function normalizeDraftItems(cfg) {
    const items = [];
    if (cfg && Array.isArray(cfg.items) && cfg.items.length) {
      for (const it of cfg.items) {
        items.push({
          tier_id: String(it.tier_id || it.tier || ""),
          item_id: String(it.item_id || it.itemId || ""),
          resource_id: Number(it.resource_id || it.rid || 0) || 0,
          server_id: String(it.server_id || it.serverId || ""),
          name: String(it.name || it.item_name || ""),
          category: String(it.category || "未分类"),
          enabled: it.enabled !== false,
          max_unit_price: Number(it.max_unit_price || 0) || 0,
          priority: Number(it.priority || 0) || 0,
        });
      }
    } else if (cfg && Array.isArray(cfg.whitelist) && cfg.whitelist.length) {
      cfg.whitelist.forEach((w, i) => {
        items.push({ tier_id: "t" + (i + 1), item_id: "", name: String(w), category: "未分类", enabled: true,
          max_unit_price: Number(cfg.max_unit_price || 0) || 0, priority: i + 1 });
      });
    }
    return items;
  }

  function computePlanSendPreview(auctionTime, earlyMs) {
    let h = 20, m = 31, s = 0;
    const mtx = String(auctionTime || "20:31:00").trim().match(/^(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?$/);
    if (mtx) { h = parseInt(mtx[1], 10) || 0; m = parseInt(mtx[2], 10) || 0; s = parseInt(mtx[3] || "0", 10) || 0; }
    let total = (h * 3600 + m * 60 + s - Math.round((Number(earlyMs) || 0) / 1000)) % 86400;
    if (total < 0) total += 86400;
    const pad = (v) => String(v).padStart(2, "0");
    return `${pad(Math.floor(total / 3600))}:${pad(Math.floor((total % 3600) / 60))}:${pad(total % 60)}`;
  }

  function updateAuctionPlanPreview() {
    const pv = $("aucPlanSend");
    if (!pv) return;
    pv.value = computePlanSendPreview(($("aucAuctionTime") && $("aucAuctionTime").value) || "20:31:00",
      ($("aucStartEarly") && $("aucStartEarly").value) || 1000);
  }

  function fillAuctionForm(cfg) {
    if (!cfg) return;
    $("aucEnabled").checked = !!cfg.enabled;
    $("aucMaxUnit").value = cfg.max_unit_price || 0;
    $("aucDailyBudget").value = cfg.daily_budget || 0;
    $("aucMaxItems").value = cfg.max_items || 0;
    $("aucMaxBids").value = cfg.max_bids_per_session || 0;
    if ($("aucInterval")) $("aucInterval").value = cfg.bid_interval_ms || 8;
    if ($("aucStartEarly")) $("aucStartEarly").value = cfg.start_early_ms !== undefined ? cfg.start_early_ms : 1000;
    if ($("aucAuctionTime")) $("aucAuctionTime").value = cfg.auction_time || "20:31:00";
    if ($("aucIntervalMin")) $("aucIntervalMin").value = cfg.bid_interval_min_ms !== undefined ? cfg.bid_interval_min_ms : 4;
    if ($("aucIntervalMax")) $("aucIntervalMax").value = cfg.bid_interval_max_ms !== undefined ? cfg.bid_interval_max_ms : 16;
    if ($("aucIntervalRandom")) $("aucIntervalRandom").checked = cfg.bid_interval_random !== false;
    if ($("aucRepeat")) $("aucRepeat").checked = !!cfg.allow_repeat_item;
    updateAuctionPlanPreview();
    state.auctionItemsDraft = normalizeDraftItems(cfg);
    renderAuctionItemsTable();
  }

  function renderAuctionItemsTable() {
    const body = $("aucItemsBody");
    if (!body) return;
    body.textContent = "";
    const items = state.auctionItemsDraft || [];
    if (!items.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "meta";
      td.textContent = "暂无道具规则：点击「添加道具规则」或「刷新运行时清单」读取真实道具后勾选。";
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }
    items.forEach((it, idx) => {
      const tr = document.createElement("tr");
      const tdCk = document.createElement("td");
      const ck = document.createElement("input");
      ck.type = "checkbox"; ck.checked = !!it.enabled;
      ck.addEventListener("change", () => { it.enabled = ck.checked; });
      tdCk.appendChild(ck);
      tr.appendChild(tdCk);
      const mkInput = (key, type, placeholder) => {
        const td = document.createElement("td");
        const inp = document.createElement("input");
        inp.type = type; inp.value = it[key] !== undefined ? it[key] : "";
        if (placeholder) inp.placeholder = placeholder;
        inp.addEventListener("input", () => {
          it[key] = type === "number" ? Math.max(0, parseInt(inp.value || "0", 10) || 0) : inp.value;
        });
        td.appendChild(inp); tr.appendChild(td);
      };
      mkInput("name", "text", "道具名称（可同名多档）");
      mkInput("category", "text", "类别");
      mkInput("max_unit_price", "number", "0=不限");
      mkInput("priority", "number");
      const tdDel = document.createElement("td");
      const del = document.createElement("button");
      del.type = "button"; del.className = "btn btn-sm auc-del"; del.textContent = "×";
      del.title = "删除该道具规则";
      del.addEventListener("click", () => { items.splice(idx, 1); renderAuctionItemsTable(); });
      tdDel.appendChild(del); tr.appendChild(tdDel);
      body.appendChild(tr);
    });
  }

  function collectAuctionPermitConfig() {
    const cur = state.auctionPermit || {};
    const items = (state.auctionItemsDraft || []).map((it, idx) => ({
      tier_id: String(it.tier_id || ""),
      item_id: String(it.item_id || ""),
      resource_id: Math.max(0, parseInt(it.resource_id || 0, 10) || 0),
      server_id: String(it.server_id || "").trim(),
      name: String(it.name || "").trim(),
      category: String(it.category || "未分类").trim() || "未分类",
      enabled: !!it.enabled,
      max_unit_price: Math.max(0, parseInt(it.max_unit_price || 0, 10) || 0),
      priority: Math.max(0, parseInt(it.priority || 0, 10) || (idx + 1)),
    })).filter((it) => it.name || it.item_id || it.resource_id);
    const bminRaw = Math.round(numVal("aucIntervalMin", 4));
    const bmaxRaw = Math.round(numVal("aucIntervalMax", 16));
    let bmin = Math.max(4, Math.min(16, bminRaw || 4));
    let bmax = Math.max(4, Math.min(16, bmaxRaw || 16));
    if (bmin > bmax) { const tmp = bmin; bmin = bmax; bmax = tmp; }
    const legacyInterval = $("aucInterval") ? Math.max(4, Math.min(16, Math.round(numVal("aucInterval", 8)))) : 8;
    const aucTimeRaw = (($("aucAuctionTime") && $("aucAuctionTime").value) || "20:31:00").trim();
    const aucTime = /^\d{1,2}:\d{1,2}(:\d{1,2})?$/.test(aucTimeRaw) ? aucTimeRaw : "20:31:00";
    return {
      enabled: !!$("aucEnabled").checked,
      risk_ack: !!cur.risk_ack,
      items: items,
      whitelist: items.filter((it) => it.enabled).map((it) => it.name || it.item_id),
      max_unit_price: aucIntField("aucMaxUnit", 0),
      daily_budget: aucIntField("aucDailyBudget", 0),
      max_items: aucIntField("aucMaxItems", 0),
      max_bids_per_session: aucIntField("aucMaxBids", 0),
      bid_interval_ms: legacyInterval || 8,
      bid_interval_min_ms: bmin,
      bid_interval_max_ms: bmax,
      bid_interval_random: $("aucIntervalRandom") ? !!$("aucIntervalRandom").checked : true,
      allow_repeat_item: !!$("aucRepeat").checked,
      preheat_lead_s: cur.preheat_lead_s !== undefined ? cur.preheat_lead_s : 30,
      start_early_ms: Math.max(0, Math.min(10000, parseInt((($("aucStartEarly") && $("aucStartEarly").value) || "1000"), 10) || 0)),
      auction_time: aucTime,
      preheat_time: cur.preheat_time || "20:30:30",
      protect_lead_ms: cur.protect_lead_ms !== undefined ? cur.protect_lead_ms : 1000,
    };
  }

  function auctionRealData() {
    return state.auctionRealData || (state.auctionConsole && state.auctionConsole.real_data) || {};
  }

  function renderAuctionCatalogInfo() {
    const el = $("aucCatalogInfo");
    if (!el) return;
    const cal = state.auctionCalibration || {};
    const rd = auctionRealData();
    const bits = [];
    if (!rd.available) {
      bits.push("未接入真实拍卖数据：当前未读取到来自游戏真实接口的商品/价格/记录，不生成示例商品、价格、倒计时、竞拍记录或成交结果");
    } else {
      bits.push(`已接入真实拍卖数据：${rd.goods_count || 0} 件商品（来源：${rd.source || "真实只读探测"}${rd.refreshed_at ? "，" + rd.refreshed_at : ""}）`);
    }
    if (cal.items_refreshed_at) bits.push(`最近读取道具清单：${cal.items_refreshed_at}（${(cal.items_catalog || []).length} 件）`);
    if (cal.prestige_field) bits.push(`威望字段：${cal.prestige_field}${cal.prestige_balance_sample !== null && cal.prestige_balance_sample !== undefined ? "（样例余额 " + cal.prestige_balance_sample + "）" : ""}`);
    else bits.push("威望字段：尚未实机探测确认（拍卖开启后按 auctionType=2 的 SCORE_ITEM_ID 只读探测）");
    const goods = rd.goods || [];
    if (goods.length) {
      const g = goods[0];
      bits.push(`真实商品样例：${g.name || g.item_id || g.goods_id} 一口价 ${g.finalPrice ?? g.unit_price ?? "未读取"} / 起拍 ${g.startPrice ?? "-"} / 加价 ${g.increase ?? "-"}${g.bindEndType !== null && g.bindEndType !== undefined ? "（bindEndType=" + g.bindEndType + "）" : ""}`);
    }
    bits.push("协议路径尚未实机验证（页面内 AuctionProtocol 调用，不点击界面坐标、不声称成交）");
    el.textContent = bits.join("；");
  }

  function renderAuctionLedger() {
    const box = $("auctionLedger");
    if (!box) return;
    const plan = state.auctionPlan || {};
    const led = plan.ledger || {};
    const entries = led.entries || [];
    const rd = auctionRealData();
    if (!entries.length) {
      box.textContent = (rd.available ? "暂无真实竞拍记录与成交结果" : "未接入真实拍卖数据") +
        "：未生成任何模拟竞拍记录或成交结果。";
      return;
    }
    const counts = led.counts || {};
    const lines = [];
    lines.push(`${led.date || "今日"}：协议发送 ${counts.bids || 0} 次 / 估算 ${led.total_prestige || 0} 威望；协议路径尚未实机验证，不声称成交（pending 表示未确认结果）`);
    const stats = led.item_stats_list || [];
    for (const s of stats.slice(0, 6)) {
      lines.push(`· ${s.item}：发送 ${s.bids} 次，已确认中签 ${s.won}，已确认未中 ${s.lost}，估算 ${s.total_prestige} 威望`);
    }
    for (const e of (led.entries || []).slice(-4)) {
      lines.push(`· ${e.ts || ""} ${e.item || ""} ${e.unit_price ? "单价 " + e.unit_price + " 威望 " : ""}余额 ${e.balance_before ?? "-"}→${e.balance_after ?? "-"} 结果 ${e.outcome || "pending"}${e.verified === false ? "（协议路径尚未实机验证）" : ""}`);
    }
    box.textContent = lines.join("\n");
  }

  function renderAuctionPermitCard() {
    const cfg = state.auctionPermit || {};
    const plan = state.auctionPlan || {};
    fillAuctionForm(cfg);
    const on = !!cfg.enabled;
    const pill = $("aucPermitPill");
    if (pill) { pill.textContent = on ? "已开启" : "未开启"; pill.className = "badge " + (on ? "badge-ok" : "badge-muted"); }
    $("aucMeta").textContent = on ? "独立许可已开启 · 受威望预算上限约束（不动钻石）· 协议路径尚未实机验证" : "独立许可 · 消耗游戏内「威望」，不动钻石 · 总开关默认关闭 · 协议路径尚未实机验证";
    const banner = $("aucDataBanner");
    if (banner) {
      const rd = auctionRealData();
      banner.textContent = rd.available
        ? `已接入真实拍卖数据（${rd.goods_count || 0} 件商品；来源：${rd.source || "真实只读探测"}${rd.refreshed_at ? "，" + rd.refreshed_at : ""}）`
        : "未接入真实拍卖数据：不生成商品、价格、倒计时、竞拍记录或成交结果，也不假装执行出价或一口价";
    }
    const sess = (plan.session || {});
    const phaseEl = $("aucPhase");
    if (phaseEl) {
      const bits = [`当前阶段：${sess.phase_text || "未到拍卖时间"}`, sess.message || ""];
      if (sess.next && sess.next.preheat_at && !String(sess.message || "").includes("下次")) {
        bits.push(`下次预热 ${sess.next.preheat_at} / 开抢 ${sess.next.start_at}`);
      }
      bits.push(`固定场次：${sess.weekday_text || "每周二、四、六 20:31:00"}（${sess.preheat_time || "20:30:30"} 预热 / 计划发送 ${sess.plan_send_time || "20:30:59"}，提前 ${sess.start_early_ms ?? 1000}ms；调用间隔 ${sess.bid_interval_min_ms ?? 4}~${sess.bid_interval_max_ms ?? 16}ms 每轮随机）`);
      phaseEl.textContent = bits.filter(Boolean).join("；");
    }
    renderAuctionCatalogInfo();
    renderAuctionLedger();
  }

  async function saveAuctionPermit(opts = {}) {
    const cfg = collectAuctionPermitConfig();
    if (opts.enabled !== undefined) cfg.enabled = !!opts.enabled;
    if (opts.risk_ack) cfg.risk_ack = true;
    if (cfg.enabled && !cfg.risk_ack) {
      toast("开启拍卖许可需先确认风险提示（协议路径尚未实机验证）", "error", 5000);
      renderAuctionPermitCard();
      return null;
    }
    if (cfg.enabled && !(Number(cfg.daily_budget) > 0)) {
      toast("开启拍卖许可必须设置威望预算上限（单日最大威望 > 0）", "error", 5000);
      renderAuctionPermitCard();
      return null;
    }
    const hasEnabledTier = (cfg.items || []).some((it) => it.enabled && (it.name || it.item_id || it.resource_id)) ||
      (cfg.whitelist || []).length > 0;
    if (cfg.enabled && !hasEnabledTier) {
      toast("开启拍卖许可必须至少勾选一个真实道具档位", "error", 5000);
      renderAuctionPermitCard();
      return null;
    }
    try {
      const data = await api("/api/auction-permit", {
        method: "POST", body: JSON.stringify({ config: cfg, risk_ack: !!opts.risk_ack }),
      });
      state.auctionPermit = data.config || cfg;
      state.auctionPlan = data.plan || state.auctionPlan;
      state.auctionCalibration = data.calibration || state.auctionCalibration;
      state.auctionCatalog = data.catalog || state.auctionCatalog;
      state.auctionRealData = data.real_data || state.auctionRealData;
      if (state.boot) {
        state.boot.auction_permit_config = state.auctionPermit;
        state.boot.auction_permit_plan = state.auctionPlan;
        state.boot.auction_permit_calibration = state.auctionCalibration;
        state.boot.auction_permit_catalog = state.auctionCatalog;
        state.boot.auction_real_data = state.auctionRealData;
      }
      renderAuctionPermitCard();
      renderSteps();
      if (!opts.silent) {
        const saved = $("aucSaved");
        if (saved) saved.textContent = "已保存并生效";
        toast(cfg.enabled ? "已保存拍卖许可（受威望预算上限约束；协议路径尚未实机验证，不声称成交）"
                          : "已保存拍卖许可（总开关关闭）", "ok", 4200);
      }
      return data;
    } catch (e) {
      toast("保存拍卖许可失败: " + e.message, "error", 5000);
      renderAuctionPermitCard();
      return null;
    }
  }

  function askAuctionRiskConfirm() {
    return new Promise((resolve) => {
      const modal = $("auctionRiskModal");
      modal.classList.remove("hidden");
      const done = (v) => {
        modal.classList.add("hidden");
        $("auctionRiskCancel").onclick = null;
        $("auctionRiskConfirm").onclick = null;
        resolve(v);
      };
      $("auctionRiskCancel").onclick = () => done(false);
      $("auctionRiskConfirm").onclick = () => done(true);
    });
  }

  async function refreshAuctionCatalog() {
    try {
      const data = await api("/api/auction-permit/catalog");
      state.auctionCalibration = data.calibration || null;
      state.auctionCatalog = data.catalog || null;
      state.auctionRealData = data.real_data || null;
      if (data.config) state.auctionPermit = data.config;
      if (data.plan) state.auctionPlan = data.plan;
      const cal = data.calibration || {};
      const catalog = cal.items_catalog || ((data.catalog || {}).goods_sample || []);
      let added = 0;
      const draft = state.auctionItemsDraft || (state.auctionItemsDraft = []);
      const have = new Set(draft.map((x) => String(x.name || "") + "|" + String(x.item_id || "")));
      for (const g of catalog) {
        const name = String(g.name || g.item_name || "");
        const iid = String(g.item_id || g.itemId || "");
        const rid = Number(g.resource_id || g.rid || 0) || 0;
        const sid = String(g.server_id || cal.server_id || (data.catalog || {}).serverId || "").trim();
        if (!name && !iid && !rid) continue;
        const sig = name + "|" + iid + "|" + rid + "|" + sid;
        if (have.has(sig)) continue;
        draft.push({ tier_id: "", item_id: iid, resource_id: rid, server_id: sid,
          name: name || iid || ("rid" + rid), category: String(g.category || "未分类"),
          enabled: false, max_unit_price: Number((data.config || {}).max_unit_price || 0) || 0,
          priority: draft.length + 1 });
        have.add(sig); added++;
      }
      renderAuctionItemsTable();
      renderAuctionCatalogInfo();
      renderAuctionLedger();
      if (added) toast(`已从运行时清单加入 ${added} 个道具（默认未勾选，请勾选并设置每件最高威望）`, "ok", 5000);
      else if (catalog.length) toast("运行时清单已是最新", "ok");
      else toast("未接入真实拍卖数据：暂无运行时探测快照，请在拍卖开放时间运行 python -m replica.daily.auction_probe 只读探测（或在拍卖控制台真实模式预热时读取）", "error", 6000);
    } catch (e) {
      toast("刷新运行时清单失败: " + e.message, "error", 5000);
    }
  }

  // ── 拍卖控制台（6 窗口 2×3 / 倒计时 / 高频发送 / 单窗口停止） ──
  function stopAucConsolePolling() {
    if (state.auctionConsoleTimer) {
      clearInterval(state.auctionConsoleTimer);
      state.auctionConsoleTimer = null;
    }
  }

  function ensureAucConsolePolling() {
    if (state.auctionConsoleTimer) return;
    state.auctionConsoleTimer = setInterval(async () => {
      const am = document.getElementById("auctionConsoleModal");
      if (!am || am.classList.contains("hidden")) return;
      try {
        const data = await api("/api/auction-console");
        state.auctionConsole = data;
        renderAuctionConsole(data);
        if (!data.running) stopAucConsolePolling();
      } catch (e) { /* 轮询失败时保留上次显示 */ }
    }, 600);
  }

  function aucWindowBadgeClass(st) {
    if (st === "done") return "badge-ok";
    if (st === "sending") return "badge-run";
    if (st === "preheating" || st === "countdown") return "badge-warn";
    if (st === "stopped") return "badge-muted";
    if (st === "uncalibrated" || st === "blocked") return "badge-warn";
    if (st === "error") return "badge-bad";
    return "badge-muted";
  }

  function renderAuctionConsoleWindows(data) {
    const box = $("aucConsoleWindows");
    if (!box) return;
    const wins = (data && data.windows) || [];
    const meta = $("aucConsoleWindowsMeta");
    if (meta) {
      const sendSum = wins.reduce((a, w) => a + (w.send_count || 0), 0);
      const respSum = wins.reduce((a, w) => a + (w.response_count || 0), 0);
      meta.textContent = wins.length ? `${wins.length} 个窗口 · 发送合计 ${sendSum} 次 · 回包观测合计 ${respSum} 次（协议路径尚未实机验证，不声称成交）` : "未接入真实拍卖数据";
    }
    if (!wins.length) {
      box.textContent = "";
      const p = document.createElement("p");
      p.className = "hint";
      const rd = (data && data.real_data) || {};
      p.textContent = rd.available
        ? "已接入真实拍卖数据：点击「一键预热全部」后，仅使用真实启用账号按 2×3 平铺只读预热，并记录来自真实接口的数据；协议路径尚未实机验证，不声称成交。"
        : "未接入真实拍卖数据：不生成模拟窗口、商品、价格、倒计时、出价或成交结果；接入真实数据后才可操作（协议路径尚未实机验证）。";
      box.appendChild(p);
      return;
    }
    box.textContent = "";
    for (const w of wins) {
      const card = document.createElement("div");
      card.className = "auc-window-card status-" + (w.status || "idle");
      card.dataset.windowId = w.id || "";
      const head = document.createElement("div");
      head.className = "auc-window-head";
      const title = document.createElement("div");
      title.className = "auc-window-title";
      const strong = document.createElement("strong");
      strong.textContent = `窗口 ${String(w.index || 0).padStart(2, "0")} · ${w.alias || ""}`;
      const sub = document.createElement("span");
      sub.className = "meta";
      const ww = w.window || {};
      sub.textContent = `${w.group || ""} · ${w.label || ""} · (${ww.x ?? 0},${ww.y ?? 0}) ${ww.width ?? 0}×${ww.height ?? 0} · 第${(ww.row ?? 0) + 1}行第${(ww.column ?? 0) + 1}列`;
      title.append(strong, sub);
      const badge = document.createElement("span");
      badge.className = "badge " + aucWindowBadgeClass(w.status);
      badge.textContent = w.status_text || w.status || "-";
      head.append(title, badge);
      card.appendChild(head);

      const cd = document.createElement("div");
      cd.className = "auc-window-countdown";
      const remain = (w.seconds_to_send !== undefined && w.seconds_to_send !== null) ? Number(w.seconds_to_send) : null;
      if (w.status === "sending") cd.textContent = `页面内协议发送中（4~16ms 随机节拍，发送前读威望；协议路径尚未实机验证）`;
      else if (w.status === "done") cd.textContent = "本轮协议发送完成（不声称成交）";
      else if (w.status === "stopped") cd.textContent = "已停止（保留发送次数与回包观测统计）";
      else if (w.status === "blocked") cd.textContent = `已阻塞：${w.last_result || w.error || "协议调用前门禁未通过"}`;
      else if (w.status === "uncalibrated") cd.textContent = "协议路径尚未实机验证 · 待命";
      else if (remain !== null) cd.textContent = `倒计时 ${w.countdown_text || "--:--"}（${remain.toFixed(1)}s）→ 计划发送 ${w.plan_send_at_text || "-"}`;
      else cd.textContent = `计划发送 ${w.plan_send_at_text || "-"}`;
      card.appendChild(cd);

      const stats = document.createElement("div");
      stats.className = "auc-window-stats";
      const mkStat = (k, v) => {
        const d = document.createElement("div");
        const kk = document.createElement("span"); kk.className = "k"; kk.textContent = k;
        const vv = document.createElement("strong"); vv.textContent = String(v);
        d.append(kk, vv); return d;
      };
      stats.append(mkStat("发送次数", w.send_count ?? 0), mkStat("回包观测", w.response_count ?? 0),
                   mkStat("轮次", w.rounds ?? 0), mkStat("真实商品/威望余额", `${w.goods_count ?? 0} 件 / ${w.prestige ?? "-"}`));
      card.appendChild(stats);

      const last = document.createElement("div");
      last.className = "auc-window-last";
      last.textContent = `最近结果：${w.last_result || "待命"}`;
      last.title = last.textContent;
      card.appendChild(last);

      const tiers = document.createElement("div");
      tiers.className = "auc-window-tiers";
      for (const t of (w.tier_stats || [])) {
        const row = document.createElement("div");
        row.className = "auc-tier-row";
        const nm = document.createElement("span");
        nm.textContent = `${t.name || ""} @${t.max_unit_price || "不限"}`;
        const val = document.createElement("span");
        val.className = "meta";
        val.textContent = `发送 ${t.send_count || 0} 次${t.rid ? " (rid " + t.rid + ")" : ""} · ${t.last_result || ""}`;
        row.append(nm, val);
        tiers.appendChild(row);
      }
      card.appendChild(tiers);

      const foot = document.createElement("div");
      foot.className = "auc-window-foot";
      const tail = (w.log_tail || []).slice(-2).join(" | ");
      const logEl = document.createElement("span");
      logEl.className = "meta auc-window-log";
      logEl.textContent = tail || w.error || "—";
      logEl.title = (w.log_tail || []).join("\n");
      const stopBtn = document.createElement("button");
      stopBtn.type = "button";
      stopBtn.className = "btn btn-sm btn-stop";
      stopBtn.textContent = "停止该窗口";
      stopBtn.disabled = !data.running || ["done", "stopped", "uncalibrated", "error"].includes(w.status);
      stopBtn.addEventListener("click", () => stopAucConsoleWindow(w.id));
      foot.append(logEl, stopBtn);
      card.appendChild(foot);
      box.appendChild(card);
    }
  }

  function renderAuctionConsole(data) {
    if (!data) return;
    const fin = data.default_layout || {};
    const runs = data.windows || [];
    const curLayout = data.layout || {};
    const rows = curLayout.rows || fin.rows || 2;
    const cols = curLayout.cols || fin.cols || 3;
    if ($("aucConsoleHeader")) {
      $("aucConsoleHeader").textContent = data.header_text
        || `${runs.length || 6} 个窗口 × 1 个任务，并发数 ${data.concurrency ?? 0}（物理核 ${data.physical_cores ?? "-"}）`;
    }
    const pill = $("aucConsolePill");
    if (pill) {
      const ph = data.phase || "idle";
      pill.textContent = data.phase_text || ph;
      pill.className = "badge " + (ph === "sending" ? "badge-run" : (ph === "done" ? "badge-ok" :
        ((ph === "preheating" || ph === "countdown") ? "badge-warn" : (ph === "error" ? "badge-bad" : "badge-muted"))));
    }
    const mode = "real";
    if ($("aucConsoleMode")) $("aucConsoleMode").value = mode;
    const realData = data.real_data || {};
    if ($("aucConsoleModeBadge")) {
      $("aucConsoleModeBadge").textContent = realData.available
        ? "真实模式 · 协议路径尚未实机验证"
        : "未接入真实拍卖数据 · 协议路径尚未实机验证";
      $("aucConsoleModeBadge").className = "badge " + (realData.available ? "badge-warn" : "badge-muted");
    }
    const dataBanner = $("aucConsoleDataBanner");
    if (dataBanner) {
      dataBanner.textContent = realData.available
        ? `已接入真实拍卖数据：${realData.goods_count || 0} 件商品（来源：${realData.source || "真实只读探测"}${realData.refreshed_at ? "，" + realData.refreshed_at : ""}）`
        : "未接入真实拍卖数据：不生成任何商品、价格、倒计时、竞拍记录或成交结果，也不假装执行出价或一口价";
      dataBanner.className = "warn-banner auc-data-banner" + (realData.available ? " hidden" : "");
    }
    if ($("aucConsoleCores")) {
      $("aucConsoleCores").textContent = `物理核 ${data.physical_cores ?? "-"} · 推荐并发 ${data.recommended_concurrency ?? "-"}`;
    }
    if ($("aucConsoleRec")) {
      $("aucConsoleRec").textContent = `推荐并发：${data.recommended_concurrency ?? "-"}（${data.recommend_text || "按物理核计算"}）`;
    }
    if ($("aucConsolePlanSend")) {
      $("aucConsolePlanSend").textContent = `${data.plan_send_at_text || data.config?.plan_send_time || "20:30:59"}（提前 ${data.start_early_ms ?? data.config?.start_early_ms ?? 1000}ms）`;
    }
    if ($("aucConsoleFormal")) {
      $("aucConsoleFormal").textContent = data.formal_start_at_text || data.config?.auction_time || "20:31:00";
    }
    if ($("aucConsoleLayout")) {
      $("aucConsoleLayout").textContent = `${rows} 行 × ${cols} 列（2×3 六窗口默认平铺；${data.layout_text || (fin.config ? `间距 ${fin.config.gap ?? 12} / 边距 ${fin.config.margin ?? 16}` : "默认")}）`;
    }
    const calEl = $("aucConsoleCal");
    if (calEl) {
      calEl.textContent = "协议路径尚未实机验证（页面内 AuctionProtocol 调用，不点击界面坐标；不声称成交）";
    }
    const tiersEl = $("aucConsoleTiers");
    if (tiersEl) {
      const tiers = (data.config_summary && data.config_summary.tiers) || [];
      tiersEl.textContent = tiers.length
        ? tiers.map((t) => `${t.name}@${t.max_unit_price || "不限"}${t.enabled ? "" : "（未勾选）"}`).join("、")
        : ((data.config && data.config.items || []).map((t) => `${t.name}@${t.max_unit_price || "不限"}`).join("、") || "（尚未配置档位）");
    }
    const warn = $("aucConsoleWarn");
    if (warn) {
      const msgs = [];
      if (!realData.available) {
        msgs.push("未接入真实拍卖数据：不生成商品、价格、倒计时、竞拍记录或成交结果，也不动作。");
      }
      msgs.push("协议路径尚未实机验证：通过页面内 AuctionProtocol 调用，不点击界面坐标；发送前读取当前威望，超预算立即停；不声称成交。");
      if (data.accounts_total === 0) {
        msgs.push("真实模式：账号库当前没有启用账号，请先到「账号管理」添加并启用。");
      }
      if ((data.errors || []).length) msgs.push("异常：" + data.errors.join("；"));
      warn.textContent = msgs.join(" ");
      warn.classList.remove("hidden");
    }
    const canAct = !!realData.available;
    if ($("btnAucConsolePreheat")) {
      $("btnAucConsolePreheat").disabled = !canAct && !data.running;
      $("btnAucConsolePreheat").title = canAct ? "" : "未接入真实拍卖数据，不能动作";
    }
    if ($("btnAucConsoleStart")) {
      $("btnAucConsoleStart").disabled = !canAct && !data.running;
      $("btnAucConsoleStart").title = canAct ? "" : "未接入真实拍卖数据，不能动作";
    }
    renderAuctionConsoleWindows(data);
    const logEl = $("aucConsoleLog");
    if (logEl) {
      const logs = data.logs || [];
      logEl.textContent = logs.map((x) => `${(Number(x.t) || 0).toFixed(1).padStart(6, " ")}s  ${x.line || ""}`).join("\n");
      logEl.scrollTop = logEl.scrollHeight;
      if ($("aucConsoleLogMeta")) $("aucConsoleLogMeta").textContent = `${data.log_total ?? logs.length} 行`;
      // 把拍卖控制台的新日志同步到底部主日志（含「发送 N 次、成交 N 件、共 N 轮」原版格式）
      try {
        if (data.session_id && data.session_id !== state.aucMirrorSession) {
          state.aucMirrorSession = data.session_id;
          state.aucMirrorSeq = 0;
        }
        const fresh = logs.filter((x) => (Number(x.seq) || 0) > (state.aucMirrorSeq || 0));
        if (fresh.length) {
          state.aucMirrorSeq = Math.max(...fresh.map((x) => Number(x.seq) || 0));
          appendLogs(fresh.map((x) => ({ t: x.t, line: x.line })));
        }
      } catch (e) { /* ignore */ }
    }
    const running = !!data.running;
    if ($("btnAucConsoleStopAll")) $("btnAucConsoleStopAll").disabled = !running && !(data.windows || []).length;
    if (running) ensureAucConsolePolling();
  }

  async function loadAuctionConsole(silent = false) {
    if (state.auctionConsoleLoading) return;
    state.auctionConsoleLoading = true;
    try {
      const data = await api("/api/auction-console");
      state.auctionConsole = data;
      renderAuctionConsole(data);
      if (data.running) ensureAucConsolePolling();
    } catch (e) {
      if (!silent) toast("加载拍卖控制台失败: " + e.message, "error", 5000);
    } finally {
      state.auctionConsoleLoading = false;
    }
  }

  function aucConsolePayload() {
    return { mode: "real" };
  }

  async function aucConsoleAction(action) {
    const payload = aucConsolePayload();
    try {
      const res = await api(`/api/auction-console/${action}`, { method: "POST", body: JSON.stringify(payload) });
      if (res && res.snapshot) {
        state.auctionConsole = res.snapshot;
        if (state.auctionConsole && res.snapshot.config === undefined) {
          // snapshot 不含 extra 信息时保留上次 extra，但同步运行态
          state.auctionConsole = Object.assign({}, state.auctionConsole || {}, res.snapshot);
        }
        renderAuctionConsole(state.auctionConsole);
      }
      if (res && res.ok === false) {
        toast(res.error || "操作失败", "error", 5500);
        return res;
      }
      if (action === "preheat") toast("已开始真实模式预热（仅使用真实账号与真实接口；无真实数据不会动作）", "ok", 4200);
      else if (action === "start") toast(res && res.already_sending ? "当前已在发送中" : "已开始（仅真实数据可动作；协议路径尚未实机验证）", "ok", 3500);
      else if (action === "stop-all") toast("已请求全部停止", "ok", 3000);
      else if (action === "reset") toast("已重置拍卖控制台", "ok", 3000);
      if (res && res.ok !== false) ensureAucConsolePolling();
      else stopAucConsolePolling();
      // 刷新一次带完整配置/推荐/校准信息的响应
      if (res && res.ok !== false) setTimeout(() => loadAuctionConsole(true), 140);
      return res;
    } catch (e) {
      toast("拍卖控制台操作失败: " + e.message, "error", 5500);
      return null;
    }
  }

  async function stopAucConsoleWindow(windowId) {
    try {
      const res = await api("/api/auction-console/stop", { method: "POST", body: JSON.stringify({ window_id: windowId }) });
      if (res && res.ok === false) { toast(res.error || "停止失败", "error", 4500); return; }
      toast("已请求停止该窗口（不影响其它窗口）", "ok", 3000);
      await loadAuctionConsole(true);
    } catch (e) {
      toast("停止窗口失败: " + e.message, "error", 5000);
    }
  }

  // ── 并行运行页 / 账号级控制 ──
  function setBadge(el, text, cls) {
    if (!el) return;
    el.textContent = text;
    el.className = "badge " + (cls || "badge-muted");
  }

  function clearParallelDetail() {
    const log = $("parDetailLog");
    if (log) log.textContent = "";
    const steps = $("parDetailSteps");
    if (steps) steps.textContent = "";
    const alias = $("parDetailAlias");
    if (alias) alias.textContent = "未选择账号";
    const top = $("parDetailTop");
    if (top) top.textContent = "点击任一账号卡片查看独立日志、步骤与最近截图。";
    const wrap = $("parDetailShotWrap");
    if (wrap) wrap.classList.add("hidden");
    document.querySelectorAll("#parCards .par-card").forEach((el) => el.classList.remove("active"));
  }

  function renderParallelCards(job) {
    const box = $("parCards");
    if (!box) return;
    box.textContent = "";
    const accounts = job.accounts || [];
    if (!job.parallel) {
      const p = document.createElement("p");
      p.className = "par-empty";
      p.textContent = "当前任务不是账号并发任务（可能是旧版单账号/定时顺序任务）。请到「账号管理」勾选账号后点击「运行选中」。";
      box.appendChild(p);
      return;
    }
    if (!accounts.length) {
      const p = document.createElement("p");
      p.className = "par-empty";
      p.textContent = "本次任务没有账号。";
      box.appendChild(p);
      return;
    }
    for (const a of accounts) {
      const card = document.createElement("div");
      card.className = "par-card" + (state.parDetailAccountId === a.account_id ? " active" : "");
      card.dataset.accountId = a.account_id;
      card.addEventListener("click", () => selectParallelAccount(a.account_id));

      const head = document.createElement("div");
      head.className = "par-card-head";
      const title = document.createElement("div");
      title.className = "par-card-title";
      const strong = document.createElement("strong");
      strong.textContent = a.alias || a.label;
      strong.title = `${a.alias} · ${a.group} · ${a.label}`;
      const meta = document.createElement("span");
      meta.className = "meta";
      meta.textContent = `${a.group} · ${a.label}`;
      title.append(strong, meta);
      const badge = document.createElement("span");
      setBadge(badge, a.status_text || statusLabel(a.status), badgeClassForRun(a.status));
      if (a.paused) { badge.textContent = "已暂停 · 接管中"; badge.className = "badge badge-paused"; }
      head.append(title, badge);
      card.appendChild(head);

      const body = document.createElement("div");
      body.className = "par-card-body";
      const shot = document.createElement("div");
      shot.className = "par-card-shot";
      if (a.latest_shot && a.latest_shot.url) {
        const img = document.createElement("img");
        img.loading = "lazy";
        img.src = a.latest_shot.url;
        img.alt = `最近截图 ${a.latest_shot.name || ""}`;
        img.title = "点击查看大图";
        img.addEventListener("click", (e) => {
          e.stopPropagation();
          openLightbox(a.latest_shot);
        });
        shot.appendChild(img);
      } else {
        shot.textContent = job.mode === "dry_run" ? "演练\n无截图" : "暂无截图";
      }
      const info = document.createElement("div");
      info.className = "par-card-info";
      const stepLine = document.createElement("div");
      stepLine.className = "par-card-step";
      stepLine.textContent = a.current_step ? stepLabel(a.current_step) : (a.status === "queued" ? "排队等待中" : "—");
      stepLine.title = a.current_step || "";
      const prog = document.createElement("div");
      prog.className = "par-card-progress";
      const track = document.createElement("div");
      track.className = "par-progress-track";
      const bar = document.createElement("div");
      bar.className = "par-progress-bar" + ((a.step_counts && a.step_counts.failed > 0) ? " failed" : "");
      bar.style.width = `${(a.progress && a.progress.pct) || 0}%`;
      track.appendChild(bar);
      const ptext = document.createElement("span");
      ptext.textContent = `${(a.progress && a.progress.done) || 0}/${(a.progress && a.progress.total) || 0}`;
      prog.append(track, ptext);
      const line1 = document.createElement("div");
      line1.className = "par-card-line";
      const c = a.step_counts || { success: 0, skipped: 0, failed: 0 };
      line1.innerHTML = "";
      const s1 = document.createElement("span"); s1.textContent = `成功 ${c.success}`;
      const s2 = document.createElement("span"); s2.textContent = `跳过 ${c.skipped}`;
      const s3 = document.createElement("span"); s3.textContent = `失败 ${c.failed}`;
      line1.append(s1, s2, s3);
      const line2 = document.createElement("div");
      line2.className = "par-card-line";
      const el1 = document.createElement("span"); el1.textContent = `耗时 ${Number(a.elapsed_s || 0).toFixed(1)}s`;
      const el2 = document.createElement("span"); el2.textContent = `钻石 ${a.spend_total_diamonds || 0} / 威望 ${a.spend_total_prestige || 0}`;
      line2.append(el1, el2);
      const line3 = document.createElement("div");
      line3.className = "par-card-line";
      line3.textContent = a.reason || a.error || a.last_log || "";
      line3.title = line3.textContent;
      line3.style.whiteSpace = "nowrap";
      line3.style.overflow = "hidden";
      line3.style.textOverflow = "ellipsis";
      line3.style.display = "block";
      info.append(stepLine, prog, line1, line2, line3);
      body.append(shot, info);
      card.appendChild(body);

      const actions = document.createElement("div");
      actions.className = "par-card-actions";
      const addBtn = (label, cls, fn, title) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "btn btn-sm" + (cls ? " " + cls : "");
        b.textContent = label;
        if (title) b.title = title;
        b.addEventListener("click", (e) => { e.stopPropagation(); fn(); });
        actions.appendChild(b);
        return b;
      };
      if (a.status === "paused" || a.pause_requested) {
        addBtn("继续", "", () => accountAction(a.account_id, "resume", `已请求继续「${a.alias}」`));
      } else if (a.status === "running" || a.status === "queued") {
        addBtn("暂停", "", () => accountAction(a.account_id, "pause", `已请求暂停「${a.alias}」`));
      }
      if (a.status === "running" || a.status === "queued" || a.status === "paused") {
        addBtn("停止", "btn-stop", () => accountAction(a.account_id, "stop", `已请求停止「${a.alias}」`));
      }
      if (a.browser_open) {
        addBtn("关闭窗口", "", () => accountAction(a.account_id, "close_browser", `已请求关闭「${a.alias}」窗口`));
      }
      if (["done", "failed", "stopped", "skipped"].includes(a.status)) {
        addBtn("重跑", "", () => retryAccount(a.account_id), "为该账号创建单账号重跑任务（原窗口需先关闭）");
      }
      addBtn("详情", "btn-link", () => selectParallelAccount(a.account_id));
      card.appendChild(actions);
      box.appendChild(card);
    }
  }

  function renderParallel(job) {
    if (!job) return;
    state.parallelJob = job;
    const running = !!job.running;
    const paused = !!job.paused || job.status === "paused";
    setBadge($("parPill"), paused ? "已暂停 · 接管中" : (job.status_text || jobStatusLabel(job.status)),
      paused ? "badge-paused" : badgeClassForRun(job.status));
    $("parMeta").textContent = `${job.mode_text || modeLabel(job.mode)} · 并发 ${job.concurrency || state.concurrency} · ${job.parallel ? "独立窗口/日志/报告" : "顺序任务"}`;
    $("parJobId").textContent = job.id || "-";
    $("parOutDir").textContent = job.out_dir_rel || "-";
    const stopReq = !!job.stop_requested;
    $("btnParPauseAll").disabled = !running || paused || stopReq;
    $("btnParResumeAll").disabled = !paused && !((job.accounts || []).some((a) => a.paused || a.pause_requested));
    $("btnParStopAll").disabled = !running;
    $("btnParCloseAll").disabled = !job.browser_open;
    const jidEnc = job.id ? encodeURIComponent(job.id) : "";
    for (const [id, url] of [["btnParExport", `/api/job/${jidEnc}/report?format=json`], ["btnParExportCsv", `/api/job/${jidEnc}/report?format=csv`]]) {
      const a = $(id);
      if (!a) continue;
      a.className = "btn btn-sm" + (jidEnc ? "" : " disabled-link");
      a.setAttribute("aria-disabled", jidEnc ? "false" : "true");
      if (jidEnc) { a.href = url; a.setAttribute("download", ""); }
      else { a.removeAttribute("href"); a.removeAttribute("download"); }
    }
    const accounts = job.accounts || [];
    const total = accounts.length;
    const runningCount = accounts.filter((a) => ["queued", "running", "paused"].includes(a.status)).length;
    const doneCount = accounts.filter((a) => a.status === "done").length;
    const failedCount = accounts.filter((a) => ["failed", "stopped"].includes(a.status)).length;
    const pausedCount = accounts.filter((a) => a.paused || a.status === "paused").length;
    const sumC = { success: 0, skipped: 0, failed: 0 };
    for (const a of accounts) {
      const c = a.step_counts || {};
      sumC.success += c.success || 0; sumC.skipped += c.skipped || 0; sumC.failed += c.failed || 0;
    }
    $("parTotal").textContent = String(total);
    $("parStatusBreak").textContent = total ? `完成 ${doneCount} · 运行 ${runningCount} · 失败 ${failedCount}` : "—";
    $("parRunning").textContent = String(runningCount);
    $("parDone").textContent = String(doneCount);
    $("parDoneMeta").textContent = pausedCount ? `其中暂停 ${pausedCount}` : "运行结束";
    $("parFailed").textContent = String(failedCount);
    $("parFailMeta").textContent = (job.summary && job.summary.failed_accounts && job.summary.failed_accounts.length)
      ? `失败：${job.summary.failed_accounts.slice(0, 2).join("、")}` : "无";
    $("parSteps").textContent = `${sumC.success}/${sumC.skipped}/${sumC.failed}`;
    $("parSpend").textContent = `${job.spend_total_diamonds || 0} 钻 / ${job.spend_total_prestige || 0} 威望`;
    $("parElapsed").textContent = `${Number(job.elapsed_s || 0).toFixed(1)}s`;
    $("parConcMeta").textContent = `并发 ${job.concurrency || state.concurrency} / 上限 6`;
    $("parCardsMeta").textContent = total ? `${total} 个账号 · 点击卡片查看详情` : "—";
    renderParallelCards(job);
    if (state.parDetailAccountId) {
      const cur = accounts.find((a) => a.account_id === state.parDetailAccountId);
      if (!cur) { state.parDetailAccountId = ""; clearParallelDetail(); }
      else updateParallelDetailHead(cur);
    }
  }

  function updateParallelDetailHead(acc) {
    $("parDetailAlias").textContent = `${acc.alias} · ${acc.group || "默认分组"} · ${acc.label || ""}`;
    const bits = [];
    bits.push(acc.status_text || statusLabel(acc.status));
    if (acc.paused) bits.push("已暂停（可在该账号窗口手动操作）");
    bits.push(`进度 ${acc.progress ? acc.progress.done : 0}/${acc.progress ? acc.progress.total : 0}`);
    bits.push(`耗时 ${Number(acc.elapsed_s || 0).toFixed(1)}s`);
    bits.push(`成功 ${(acc.step_counts && acc.step_counts.success) || 0} / 跳过 ${(acc.step_counts && acc.step_counts.skipped) || 0} / 失败 ${(acc.step_counts && acc.step_counts.failed) || 0}`);
    bits.push(`钻石 ${acc.spend_total_diamonds || 0}`);
    bits.push(`威望 ${acc.spend_total_prestige || 0}`);
    if (acc.browser_open) bits.push("窗口已打开（跑完不自动关）");
    if (acc.current_step) bits.push(`当前：${stepLabel(acc.current_step)}`);
    $("parDetailTop").textContent = bits.join(" · ");
    $("parDetailTop").title = bits.join(" · ");
    const wrap = $("parDetailShotWrap");
    const img = $("parDetailShot");
    if (acc.latest_shot && acc.latest_shot.url) {
      wrap.classList.remove("hidden");
      const key = `${acc.latest_shot.url}|${acc.latest_shot.mtime}`;
      if (img.dataset.key !== key) {
        img.dataset.key = key;
        img.src = acc.latest_shot.url;
        img.alt = acc.latest_shot.name || "最近截图";
        img.title = acc.latest_shot.path || "";
      }
    } else {
      wrap.classList.add("hidden");
    }
    document.querySelectorAll("#parCards .par-card").forEach((el) => {
      el.classList.toggle("active", el.dataset.accountId === state.parDetailAccountId);
    });
  }

  function renderParallelDetailSteps(steps) {
    const box = $("parDetailSteps");
    if (!box) return;
    box.textContent = "";
    if (!steps || !steps.length) {
      const p = document.createElement("p");
      p.className = "hint";
      p.textContent = "暂无步骤状态";
      box.appendChild(p);
      return;
    }
    for (const st of steps) {
      const row = document.createElement("div");
      row.className = "par-detail-step";
      const name = document.createElement("span");
      name.className = "name";
      name.textContent = `${st.label || st.id}`;
      name.title = `${st.id} · ${st.reason || ""}`;
      const elapsed = document.createElement("span");
      elapsed.className = "meta";
      elapsed.textContent = st.elapsed_s === null || st.elapsed_s === undefined ? "" : `${Number(st.elapsed_s).toFixed(1)}s`;
      const b = document.createElement("span");
      const status = st.status || "pending";
      b.className = "badge " + (status === "success" ? "badge-ok" :
        (status === "failed" || status === "timeout" || status === "verify_failed" || status === "safety_violation") ? "badge-bad" :
        status === "running" ? "badge-run" : status === "pending" ? "badge-muted" : "badge-warn");
      b.textContent = st.status_text || statusLabel(status);
      row.append(name, elapsed, b);
      box.appendChild(row);
    }
  }

  function appendParallelDetailLogs(logs) {
    if (!logs || !logs.length) return;
    const pre = $("parDetailLog");
    if (!pre) return;
    const lines = logs.map((x) => `${typeof x.t === "number" ? x.t.toFixed(1) + "s" : "-"}  ${x.line || ""}`);
    pre.textContent += (pre.textContent ? "\n" : "") + lines.join("\n");
    pre.scrollTop = pre.scrollHeight;
  }

  async function pollParallelDetail() {
    if (!state.jobId || !state.job || !state.job.parallel || !state.parDetailAccountId) return;
    if (state.parDetailLoading) return;
    state.parDetailLoading = true;
    try {
      const jid = encodeURIComponent(state.jobId);
      const aid = encodeURIComponent(state.parDetailAccountId);
      const data = await api(`/api/job/${jid}/accounts/${aid}?since=${state.parDetailNextSeq}`);
      const acc = data.account;
      if (!acc) return;
      state.parDetailNextSeq = acc.next_seq || 0;
      appendParallelDetailLogs(acc.logs || []);
      renderParallelDetailSteps(acc.steps || []);
      updateParallelDetailHead(acc);
    } catch (e) {
      /* 任务切换/网络抖动忽略，下一轮继续 */
    } finally {
      state.parDetailLoading = false;
    }
  }

  async function selectParallelAccount(aid) {
    if (state.parDetailAccountId !== aid) {
      state.parDetailAccountId = aid;
      state.parDetailNextSeq = 0;
      const log = $("parDetailLog");
      if (log) log.textContent = "";
      const steps = $("parDetailSteps");
      if (steps) steps.textContent = "";
    }
    await pollParallelDetail();
    const accounts = (state.parallelJob && state.parallelJob.accounts) || [];
    const cur = accounts.find((a) => a.account_id === aid);
    if (cur) updateParallelDetailHead(cur);
  }

  async function accountAction(aid, action, okMsg) {
    if (!state.jobId) return;
    try {
      await api(`/api/job/${encodeURIComponent(state.jobId)}/accounts/${encodeURIComponent(aid)}/${action}`,
        { method: "POST", body: "{}" });
      if (okMsg) toast(okMsg, "ok");
      if (state.pollTimer) { clearTimeout(state.pollTimer); state.pollTimer = null; }
      state.pollTimer = setTimeout(pollJob, 250);
    } catch (e) {
      toast("账号操作失败: " + e.message, "error", 4500);
    }
  }

  async function retryAccount(aid) {
    if (!state.jobId || !state.job) return;
    const acc = (state.job.accounts || []).find((a) => a.account_id === aid);
    if (!acc) return;
    const paid = state.steps.filter((s) => s.checked && s.paid);
    let confirmSpend = false;
    if (state.job.mode === "real" && paid.length) {
      const ok = await askSpendConfirm(paid);
      if (!ok) return;
      confirmSpend = true;
    }
    try {
      const data = await api(`/api/job/${encodeURIComponent(state.jobId)}/accounts/${encodeURIComponent(aid)}/retry`, {
        method: "POST",
        body: JSON.stringify({ confirm_spend: confirmSpend }),
      });
      toast(`已创建重跑任务：${acc.alias}（1 个账号）`, "ok");
      await attachJob(data.job_id, true, data.job);
      if (window.setGuiView) window.setGuiView("parallel");
      loadAccounts();
    } catch (e) {
      toast("重跑失败: " + e.message, "error", 5000);
    }
  }

  function updatedConcurrencyFrom(el) {
    state.concurrency = clampConcurrency(el.value);
    syncConcurrencyUI();
    saveOpts();
  }

  function syncShowWindow(fromPar) {
    const a = $("optShowWindow");
    const b = $("parShowWindow");
    if (!a || !b) return;
    if (fromPar) a.checked = b.checked;
    else b.checked = a.checked;
    saveOpts();
  }

  async function runAccounts(mode, opts = {}) {
    if (state.job && state.job.running) {
      toast("已有运行中的任务，请先等待结束或点击「全部停止」", "error");
      return;
    }
    const order = selectedIds();
    if (!order.length) {
      toast("请至少勾选 1 个步骤", "error");
      return;
    }
    let ids = opts.accountIds || Array.from(state.selectedAccountIds);
    const accounts = state.accounts.filter((a) => ids.includes(a.id) && a.enabled);
    const genericDry = mode === "dry_run" && !accounts.length;
    if (!accounts.length && !genericDry) {
      const hasAny = (state.accounts || []).length > 0;
      toast(hasAny ? "所选账号全部未启用：请先在「账号管理」勾选至少 1 个启用的账号"
        : "账号库为空：请先在链接管理添加并按提示登录游戏；演练可直接生成通用计划", "error", 5200);
      return;
    }
    const concurrency = clampConcurrency(state.concurrency);
    state.concurrency = concurrency;
    syncConcurrencyUI();
    if (concurrency > 4) {
      const ok = await askConcWarn(concurrency);
      if (!ok) return;
    }
    const paid = state.steps.filter((s) => s.checked && s.paid);
    let confirmSpend = false;
    if (mode === "real") {
      if (paid.length) {
        const ok = await askSpendConfirm(paid);
        if (!ok) return;
        confirmSpend = true;
      } else {
        const winTxt = showWindowChecked() ? "显示各自独立 app 游戏窗口（无地址栏/标签栏，按「窗口布局」自动平铺）" : "无头模式（不显示窗口，不涉及布局）";
        if (!confirm(`确认开始运行？\n账号：${accounts.length} 个（启用）\n并发：${concurrency}\n窗口：${winTxt}\n按勾选步骤执行（未勾选付费步骤，不会消费钻石）。`)) return;
      }
    }
    const body = {
      mode,
      order,
      concurrency,
      parallel: !genericDry,
      headless: !showWindowChecked(),
      channel: $("optChannel").value || "",
      step_interval_s: numVal("optStepInterval", 0),
      entry_retries: Math.round(numVal("optEntryRetries", 2)),
      entry_retry_delay_s: numVal("optEntryDelay", 5),
      confirm_spend: confirmSpend,
    };
    if (!genericDry) body.account_ids = accounts.map((a) => a.id);
    try {
      for (const id of ["btnDryRun", "btnRealRun", "btnAccRunSelected", "btnAccDrySelected", "btnAccRunGroup", "btnParRunSelected", "btnParDryRun", "btnParRunGroup"]) {
        if ($(id)) $(id).disabled = true;
      }
      const data = await api("/api/run", { method: "POST", body: JSON.stringify(body) });
      $("logView").textContent = "";
      updateLogDockMeta();
      $("summaryBody").textContent = "";
      $("summaryBody").className = "summary-body empty";
      $("shotsGrid").textContent = "";
      await attachJob(data.job_id, true, data.job);
      if (opts.switchToParallel && window.setGuiView) window.setGuiView("parallel");
      toast(genericDry
        ? "已开始演练：未选启用账号，生成通用执行计划（不打开游戏窗口、不产生假账号数据）"
        : `已开始${mode === "dry_run" ? "演练" : "运行"}：${accounts.length} 个账号，并发 ${concurrency}`
          + (data.disabled_skipped && data.disabled_skipped.length ? `（已跳过停用 ${data.disabled_skipped.length} 个）` : ""), "ok", 4200);
      if (data.warning) toast(data.warning, "error", 6000);
      loadAccounts();
    } catch (e) {
      toast("启动失败: " + e.message, "error", 5500);
      for (const id of ["btnDryRun", "btnRealRun", "btnAccRunSelected", "btnAccDrySelected", "btnAccRunGroup", "btnParRunSelected", "btnParDryRun", "btnParRunGroup"]) {
        if ($(id)) $(id).disabled = false;
      }
    }
  }

  async function runGroup(mode, groupName, switchToParallel) {
    const g = groupName || "all";
    const accounts = state.accounts.filter((a) => a.enabled && (g === "all" || a.group === g));
    if (!accounts.length) {
      toast(g === "all" ? "没有启用的账号" : `分组「${g}」没有启用的账号`, "error");
      return;
    }
    await runAccounts(mode, { accountIds: accounts.map((a) => a.id), switchToParallel });
  }

  async function startRun(mode, opts = {}) {
    return runAccounts(mode, opts);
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

  // ────────────────────────── 授权体系（顶部横幅/徽标 + 设置「授权」标签页） ──────────────────────────
  const LICENSE_STATUS_META = {
    valid: { theme: "ok", title: "授权有效" },
    expiring: { theme: "warn", title: "授权即将到期" },
    expired: { theme: "danger", title: "授权已过期" },
    unlicensed: { theme: "neutral", title: "尚未激活授权" },
    revoked: { theme: "danger", title: "授权已吊销" },
    mismatch: { theme: "danger", title: "机器不匹配" },
    corrupted: { theme: "danger", title: "授权码损坏" },
    invalid: { theme: "danger", title: "授权码无效" },
    clock_error: { theme: "danger", title: "系统时间异常" },
    error: { theme: "danger", title: "授权异常" },
    dev_mode: { theme: "neutral", title: "开发模式，授权校验已关闭" },
  };

  function licenseMeta(status) {
    return LICENSE_STATUS_META[status] || { theme: "danger", title: "授权异常" };
  }

  function licenseRemainingText(lic) {
    if (!lic || lic.days_remaining === null || lic.days_remaining === undefined) return "—";
    const d = Number(lic.days_remaining);
    if (d > 0) return `剩余 ${d} 天`;
    if (d === 0) return "今天到期";
    return `已过期 ${Math.abs(d)} 天`;
  }

  function licenseShortRemaining(lic) {
    if (!lic || lic.days_remaining === null || lic.days_remaining === undefined) return "";
    const d = Number(lic.days_remaining);
    if (d > 0) return `剩 ${d} 天`;
    if (d === 0) return "今天到期";
    return `过期 ${Math.abs(d)} 天`;
  }

  function licenseCleanCode(text) {
    let s = String(text || "").toUpperCase();
    s = s.replace(/[\s\-–—]+/g, "");
    if (s.indexOf("RDLC1") === 0) s = s.slice(5);
    return s;
  }

  function licenseFormatCode(text) {
    const clean = licenseCleanCode(text);
    if (!clean) return "";
    const groups = clean.match(/.{1,5}/g) || [];
    const lines = [];
    for (let i = 0; i < groups.length; i += 8) {
      lines.push(groups.slice(i, i + 8).join("-"));
    }
    return lines.join("\n");
  }

  function licenseCopyText(text, okMessage) {
    if (!text) { toast("没有可复制的内容", "error"); return; }
    const fallback = () => {
      try {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.top = "-1000px";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        const ok = document.execCommand("copy");
        ta.remove();
        if (!ok) throw new Error("copy failed");
        toast(okMessage || "已复制", "ok");
      } catch (e) {
        toast("复制失败，请手动选择文本复制", "error");
      }
    };
    try {
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(() => toast(okMessage || "已复制", "ok")).catch(fallback);
        return;
      }
    } catch (e) { /* fallback */ }
    fallback();
  }

  function renderLicenseBadge() {
    const el = $("licenseBadge");
    if (!el) return;
    const st = state.license;
    if (!st) {
      el.className = "ref-license-badge neutral";
      el.textContent = "授权检查中";
      return;
    }
    const meta = licenseMeta(st.status);
    el.className = "ref-license-badge " + meta.theme;
    if (st.ok && st.license) {
      el.textContent = `${st.license.edition_name} · ${licenseShortRemaining(st.license)}`;
    } else {
      el.textContent = st.status_label || meta.title;
    }
    el.title = "点击打开 设置 → 授权";
  }

  function renderLicenseBanner() {
    const slot = $("licenseBanner");
    if (!slot) return;
    const st = state.license;
    if (!st || st.status === "valid" || st.status === "dev_mode") {
      slot.className = "license-banner hidden";
      slot.innerHTML = "";
      return;
    }
    if (st.status === "dev_mode") {
      slot.className = "license-banner neutral";
      slot.innerHTML = `
        <span class="lb-icon" aria-hidden="true">i</span>
        <div class="lb-text">
          <strong>${escMore(st.status_label || "开发模式，授权校验已关闭")}</strong>
          <span>${escMore(st.message || "启动与功能不再要求激活，激活入口保留但不强制。")}</span>
        </div>
        <div class="lb-actions">
          <button type="button" class="ref-btn ref-btn-sm" id="btnBannerActivate">查看授权（可选）</button>
        </div>`;
      const actBtn = $("btnBannerActivate");
      if (actBtn) actBtn.addEventListener("click", () => openSettingsModal("license"));
      return;
    }
    const mc = st.machine_code || "";
    if (st.status === "expiring") {
      slot.className = "license-banner warn";
      slot.innerHTML = `
        <span class="lb-icon" aria-hidden="true">!</span>
        <div class="lb-text"><strong>授权即将到期</strong><span>${escMore((st.alert && st.alert.message) || st.message || "")}</span></div>
        <div class="lb-actions">
          ${mc ? '<button type="button" class="ref-btn ref-btn-sm" id="btnBannerCopy">复制机器码</button>' : ""}
          <button type="button" class="ref-btn ref-btn-sm" id="btnBannerActivate">查看授权 / 续期</button>
        </div>`;
      const copyBtn = $("btnBannerCopy");
      if (copyBtn) copyBtn.addEventListener("click", () => licenseCopyText(mc, "机器码已复制"));
      const actBtn = $("btnBannerActivate");
      if (actBtn) actBtn.addEventListener("click", () => openSettingsModal("license"));
      return;
    }
    const danger = st.status !== "unlicensed";
    const label = st.status_label || "未授权";
    const msg = st.status === "unlicensed"
      ? "尚未激活授权码，激活后才能使用上号器、日常任务与多开窗口。"
      : (st.message || "授权校验失败");
    const detail = st.detail ? `<span class="lb-detail">详情：${escMore(st.detail)}</span>` : "";
    slot.className = "license-banner " + (danger ? "danger" : "neutral");
    slot.innerHTML = `
      <span class="lb-icon" aria-hidden="true">!</span>
      <div class="lb-text">
        <strong>${escMore(label)}</strong><span>${escMore(msg)}</span>${detail}
        ${mc ? `<span class="lb-detail">本机机器码：<code class="lb-machine">${escMore(mc)}</code></span>` : ""}
      </div>
      <div class="lb-actions">
        ${mc ? '<button type="button" class="ref-btn ref-btn-sm" id="btnBannerCopy">复制机器码</button>' : ""}
        <button type="button" class="ref-btn ref-btn-green" id="btnBannerActivate">去激活</button>
      </div>`;
    const copyBtn = $("btnBannerCopy");
    if (copyBtn) copyBtn.addEventListener("click", () => licenseCopyText(mc, "机器码已复制"));
    const actBtn = $("btnBannerActivate");
    if (actBtn) actBtn.addEventListener("click", () => openSettingsModal("license"));
  }

  function renderLicenseDetails() {
    const badge = $("licStatusBadge");
    if (!badge) return;
    const st = state.license;
    if (!st) {
      badge.className = "lic-badge neutral";
      badge.textContent = "读取中";
      if ($("licStatusTitle")) $("licStatusTitle").textContent = "授权状态";
      if ($("licStatusDesc")) $("licStatusDesc").textContent = "正在读取授权状态…";
      return;
    }
    const meta = licenseMeta(st.status);
    badge.className = "lic-badge " + meta.theme;
    badge.textContent = st.status_label || meta.title;
    badge.dataset.status = st.status || "";
    if ($("licStatusTitle")) $("licStatusTitle").textContent = meta.title;
    let desc = st.message || "";
    if (st.detail) desc += (desc ? " · " : "") + st.detail;
    if ($("licStatusDesc")) $("licStatusDesc").textContent = desc || "—";
    if ($("licMachineCode")) $("licMachineCode").textContent = st.machine_code || "—";
    const lic = st.license;
    const flagsHtml = (lic && lic.flag_labels && lic.flag_labels.length)
      ? lic.flag_labels.map((l) => `<span class="lic-flag-chip">${escMore(l)}</span>`).join("")
      : '<span class="lic-detail-muted">—</span>';
    if ($("licDetails")) {
      $("licDetails").innerHTML = `
        <div class="lic-detail-cell"><div class="lic-detail-label">授权状态</div><div class="lic-detail-value">${escMore(st.status_label || meta.title)}</div></div>
        <div class="lic-detail-cell"><div class="lic-detail-label">授权类型</div><div class="lic-detail-value">${escMore(lic ? lic.edition_name : "—")}</div></div>
        <div class="lic-detail-cell"><div class="lic-detail-label">到期日</div><div class="lic-detail-value" data-testid="lic-detail-expiry">${escMore(lic ? lic.expiry_date : "—")}</div></div>
        <div class="lic-detail-cell"><div class="lic-detail-label">剩余天数</div><div class="lic-detail-value" data-testid="lic-detail-remaining">${escMore(lic ? licenseRemainingText(lic) : "—")}</div></div>
        <div class="lic-detail-cell"><div class="lic-detail-label">最大窗口数</div><div class="lic-detail-value" data-testid="lic-detail-windows">${escMore(lic ? String(lic.max_windows) : "—")}</div></div>
        <div class="lic-detail-cell"><div class="lic-detail-label">签发日</div><div class="lic-detail-value">${escMore(lic ? lic.issue_date : "—")}</div></div>
        <div class="lic-detail-cell"><div class="lic-detail-label">序列号 / 密钥</div><div class="lic-detail-value">${escMore(lic ? `#${lic.serial} · kid=${lic.kid}` : "—")}</div></div>
        <div class="lic-detail-cell wide"><div class="lic-detail-label">功能位</div><div class="lic-detail-value" data-testid="lic-detail-flags">${flagsHtml}</div></div>`;
    }
    if ($("licWarnings")) {
      const warnings = (st.warnings || []).filter((w) => !(st.status === "expiring" && w.code === "expiry_reminder"));
      $("licWarnings").innerHTML = warnings.map((w) => `<div class="lic-warn-item">注意：${escMore(w.message || "")}</div>`).join("");
    }
  }

  function renderAuthStatus() {
    const el = $("authStatus");
    if (!el) return;
    const st = state.license;
    let text = "授权检查中…";
    let cls = "pending";
    let authorized = false;
    if (st) {
      if (st.status === "dev_mode") {
        text = "✔ 已授权  开发模式（授权校验已关闭）";
        cls = "ok";
        authorized = true;
      } else if (st.ok && st.license && (st.status === "valid" || st.status === "expiring")) {
        const lic = st.license;
        const days = (lic.days_remaining === null || lic.days_remaining === undefined) ? "?" : lic.days_remaining;
        text = `✔ 已授权  剩余 ${days} 天 0 小时（到期 ${lic.expiry_date || "—"}）`;
        cls = "ok";
        authorized = true;
      } else if (st.status === "valid") {
        text = "✔ 已授权";
        cls = "ok";
        authorized = true;
      } else {
        text = "⚠ " + (st.status_label || "未登录");
        cls = "bad";
      }
    }
    el.textContent = text;
    el.className = "ref-auth-status " + cls;
    for (const id of ["btnOpenLicense", "btnLogout"]) {
      const b = $(id);
      if (b) b.classList.toggle("d-none", authorized);
    }
  }

  function renderLicenseUI() {
    renderLicenseBadge();
    renderLicenseBanner();
    renderLicenseDetails();
    renderAuthStatus();
  }

  function updateLicCodeCount() {
    const input = $("licenseCodeInput");
    const count = $("licCodeCount");
    if (!input || !count) return;
    const len = licenseCleanCode(input.value).length;
    count.textContent = `已识别 ${len} / 160 字符`;
    count.classList.toggle("ok", len === 160);
    count.classList.toggle("bad", len > 0 && len !== 160);
  }

  function showLicMsg(kind, title, text) {
    const box = $("licActivationMsg");
    if (!box) return;
    box.className = "lic-msg " + (kind || "error");
    box.innerHTML = `<span class="lic-msg-title">${escMore(title || "")}</span>${escMore(text || "")}`;
  }

  function hideLicMsg() {
    const box = $("licActivationMsg");
    if (!box) return;
    box.className = "lic-msg hidden";
    box.innerHTML = "";
  }

  function setLicActivating(value) {
    state.licActivating = !!value;
    const btn = $("btnLicActivate");
    const input = $("licenseCodeInput");
    if (btn) {
      btn.disabled = !!value;
      btn.textContent = value ? "校验中…" : "激活授权";
    }
    if (input) input.disabled = !!value;
  }

  async function loadLicenseStatus(showToast) {
    if (state.licenseLoading) return;
    state.licenseLoading = true;
    try {
      const resp = await fetch("/api/license/status", { cache: "no-store" });
      let data = null;
      try { data = await resp.json(); } catch (e) { data = null; }
      if (!resp.ok || !data) throw new Error((data && (data.error || data.message)) || `HTTP ${resp.status}`);
      state.license = data;
      renderLicenseUI();
      if (showToast) toast("授权状态已刷新", "ok");
    } catch (e) {
      if (showToast) toast("刷新授权状态失败：" + e.message, "error", 4500);
      if (!state.license) {
        state.license = {
          ok: false, status: "error", status_label: "授权状态读取失败",
          message: "无法读取授权状态：" + e.message, detail: "", machine_code: "",
          license: null, warnings: [],
        };
        renderLicenseUI();
      }
    } finally {
      state.licenseLoading = false;
    }
  }

  async function handleLicenseActivate() {
    if (state.licActivating) return false;
    const input = $("licenseCodeInput");
    const raw = input ? input.value : "";
    if (!licenseCleanCode(raw)) {
      showLicMsg("error", "激活失败", "请先粘贴授权码后再点击激活。");
      if (input) input.focus();
      return false;
    }
    setLicActivating(true);
    hideLicMsg();
    try {
      const resp = await fetch("/api/license/activate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: raw }),
      });
      let data = null;
      try { data = await resp.json(); } catch (e) { data = null; }
      if (!resp.ok || !data) {
        const msg = (data && (data.error || data.detail)) || `服务器返回 ${resp.status}`;
        throw new Error(msg);
      }
      if (data.status) {
        state.license = data.status;
        renderLicenseUI();
      }
      const act = data.activation || {};
      if (act.ok) {
        const lic = data.status && data.status.license;
        const summary = lic ? `${lic.edition_name} · 到期 ${lic.expiry_date}（${licenseRemainingText(lic)}）` : "";
        showLicMsg("success", "激活成功", summary);
        if (input) input.value = "";
        updateLicCodeCount();
        toast("授权激活成功", "ok");
        return true;
      }
      const parts = [act.message || "授权码无效，请检查后重试。"];
      if (act.detail) parts.push("详情：" + act.detail);
      showLicMsg("error", "激活失败", parts.join("\n"));
      return false;
    } catch (e) {
      showLicMsg("error", "激活失败", "请求失败：" + (e && e.message ? e.message : String(e)));
      return false;
    } finally {
      setLicActivating(false);
    }
  }

  // ────────────────────────── 精简主界面（slim shell）：2×3 窗口区 + 紧凑日志 + 抽屉/设置弹窗/拍卖小窗 ──────────────────────────
  const SHELL_MORE_TABS = ["daily", "farm", "backpack", "transfer", "honor", "hub", "switch", "gift", "draw"];
  const SHELL_SP_LABELS = {
    daily: "日常设置", farm: "刷怪设置", backpack: "背包清理", transfer: "物品整理", honor: "荣誉兑换",
    hub: "中枢设置", switch: "自动换区", gift: "物品赠送", draw: "自动抽奖", window: "窗口与画面",
    auction: "拍卖许可", diamond: "钻石许可", license: "授权",
  };
  const SHELL_DRAWER_TABS = ["accounts", "tasks", "history", "mapping", "parallel", "safety"];

  function setSpStatus(text, cls) {
    const el = $("spFooterStatus");
    if (!el) return;
    el.textContent = text || "";
    el.className = "sp-status " + (cls || "meta");
  }

  function setSpTab(tab) {
    if (!["window", "auction", "diamond", "license"].includes(tab)) tab = "window";
    state.spActiveTab = tab;
    if ($("spFooterHint")) $("spFooterHint").textContent = tab === "license" ? "激活后立即生效，无需刷新" : "保存后下次运行生效";
    document.querySelectorAll("#settingsTabs .sp-tab").forEach((b) => {
      const on = b.dataset.spTab === tab;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    document.querySelectorAll(".settings-body .sp-panel").forEach((p) => {
      p.classList.toggle("hidden", p.dataset.spPanel !== tab);
    });
    if (tab === "window") {
      renderWindowLayoutCard();
      renderGameViewCard();
      refreshWindowLayoutPreview();
      setSpStatus("运行参数 / 窗口 2×3 默认平铺 / 纯净模式");
    } else if (tab === "auction") {
      renderAuctionPermitCard();
      setSpStatus("拍卖许可（威望）：默认提前 1000ms → 计划发送 20:30:59；调用 4~16ms 每轮随机；单件上限 0=不限；保留日预算闸");
    } else if (tab === "diamond") {
      renderSpendingCard();
      setSpStatus("钻石消费许可（默认关闭；开启需风险确认与逐项上限）");
    } else if (tab === "license") {
      renderLicenseDetails();
      loadLicenseStatus(false);
      setSpStatus("在本页粘贴授权码后点击「激活授权」立即生效；无需保存或刷新页面");
    }
  }

  async function reloadSettingsFromServer() {
    try { await refreshMoreSettings(); } catch (e) {}
    try {
      const d = await api("/api/auction-permit");
      if (d && d.config) {
        state.auctionPermit = d.config;
        state.auctionPlan = d.plan || state.auctionPlan;
        state.auctionCalibration = d.calibration || state.auctionCalibration;
        state.auctionCatalog = d.catalog || state.auctionCatalog;
        state.auctionRealData = d.real_data || state.auctionRealData;
        state.auctionItemsDraft = normalizeDraftItems(d.config);
      }
    } catch (e) {}
    renderAuctionPermitCard();
    renderWindowLayoutCard();
    renderGameViewCard();
    renderSpendingCard();
    renderSteps();
  }

  function openSettingsModal(tab) {
    const modal = $("settingsModal");
    if (!modal) return;
    modal.classList.remove("hidden");
    if ($("moreSettingsModal")) $("moreSettingsModal").classList.add("hidden");
    closeDrawer();
    setSpTab(tab || state.spActiveTab || "window");
    // 打开时后台刷新配置/拍卖/窗口预览，保持与服务器一致
    reloadSettingsFromServer().then(() => {
      if (modal.classList.contains("hidden")) return;
      setSpTab(state.spActiveTab || tab || "window");
    });
  }

  function closeSettingsModal(revert = true) {
    const modal = $("settingsModal");
    if (modal) modal.classList.add("hidden");
    if (revert) {
      state.hubAuctionDirty = false;
      state.hubAuctionEnable = undefined;
      state.hubFreqMinDraft = undefined;
      state.hubFreqMaxDraft = undefined;
      // 取消/关闭：丢弃未保存输入，按已保存状态重绘
      renderWindowLayoutCard();
      renderGameViewCard();
      renderAuctionPermitCard();
      renderSpendingCard();
      if ($("licenseCodeInput")) $("licenseCodeInput").value = "";
      updateLicCodeCount();
      hideLicMsg();
      refreshMoreSettings();
    }
  }

  async function saveSpTab() {
    const tab = state.spActiveTab || "window";
    if (tab === "window") {
      await saveWindowLayout();
      await saveGameView();
      saveOpts();
      setSpStatus("已保存窗口布局 / 纯净模式 / 运行参数（下次运行生效）", "sp-ok");
    } else if (tab === "auction") {
      if ($("btnSaveAuctionPermit")) $("btnSaveAuctionPermit").click();
      setSpStatus("保存拍卖许可…（首次开启会弹出风险提示，请先确认）", "sp-ok");
    } else if (tab === "diamond") {
      if ($("btnSaveSpending")) $("btnSaveSpending").click();
      setSpStatus("保存钻石许可…（首次开启会弹出风险提示，请先确认）", "sp-ok");
    } else if (tab === "license") {
      const ok = await handleLicenseActivate();
      setSpStatus(ok ? "授权已激活并立即生效" : "授权码校验未通过，请查看中文提示", ok ? "sp-ok" : "sp-err");
    }
  }

  async function resetSpTab() {
    const tab = state.spActiveTab || "daily";
    if (SHELL_MORE_TABS.includes(tab)) {
      await resetMoreTab();
      setSpStatus(`已恢复「${SHELL_SP_LABELS[tab]}」默认`, "sp-ok");
    } else if (tab === "window") {
      if ($("wlWidth")) $("wlWidth").value = 273;
      if ($("wlHeight")) $("wlHeight").value = 519;
      if ($("wlScale")) $("wlScale").value = "1";
      if ($("wlGap")) $("wlGap").value = 12;
      if ($("wlMargin")) $("wlMargin").value = 16;
      if ($("wlColumns")) $("wlColumns").value = 3;
      if ($("wlDirection")) $("wlDirection").value = "grid";
      if ($("wlRemember")) $("wlRemember").checked = true;
      if ($("optShowWindow")) $("optShowWindow").checked = true;
      if ($("optConcurrencyOv")) $("optConcurrencyOv").value = 2;
      if ($("optConcurrency")) $("optConcurrency").value = 2;
      if ($("optStepInterval")) $("optStepInterval").value = 0;
      if ($("optEntryRetries")) $("optEntryRetries").value = 2;
      if ($("optEntryDelay")) $("optEntryDelay").value = 5;
      state.concurrency = 2;
      syncConcurrencyUI();
      if ($("gvPureMode")) $("gvPureMode").checked = true;
      updateWlEffective();
      await saveWindowLayout();
      await saveGameView();
      saveOpts();
      setSpStatus("已恢复窗口布局 / 纯净模式 / 运行参数默认", "sp-ok");
    } else if (tab === "auction") {
      try {
        const data = await api("/api/auction-permit/reset", { method: "POST", body: "{}" });
        state.auctionPermit = data.config;
        state.auctionPlan = data.plan;
        state.auctionCalibration = data.calibration || state.auctionCalibration;
        state.auctionCatalog = data.catalog || state.auctionCatalog;
        state.auctionRealData = data.real_data || state.auctionRealData;
        state.auctionItemsDraft = [];
        renderAuctionPermitCard();
        renderSteps();
        setSpStatus("已恢复默认（拍卖许可全关，保留今日账本）", "sp-ok");
      } catch (e) { setSpStatus("恢复默认失败: " + e.message, "sp-err"); toast("恢复默认失败: " + e.message, "error", 5000); }
    } else if (tab === "diamond") {
      try {
        const data = await api("/api/spending-reset", { method: "POST", body: "{}" });
        applySpending(data);
        renderSpendingCard();
        setSpStatus("已恢复默认（钻石许可全关，保留今日账本）", "sp-ok");
      } catch (e) { setSpStatus("恢复默认失败: " + e.message, "sp-err"); toast("恢复默认失败: " + e.message, "error", 5000); }
    } else if (tab === "license") {
      if ($("licenseCodeInput")) $("licenseCodeInput").value = "";
      updateLicCodeCount();
      hideLicMsg();
      setSpStatus("已清空授权码输入（不会清除本机已有授权）", "sp-ok");
    }
  }

  function setDrawerTab(tab) {
    if (!SHELL_DRAWER_TABS.includes(tab)) tab = "accounts";
    state.drawerTab = tab;
    document.querySelectorAll("#drawerTabs .drawer-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.drawerTab === tab);
    });
    document.querySelectorAll("#sideDrawer .drawer-panel").forEach((p) => {
      p.classList.toggle("hidden", p.dataset.drawerPanel !== tab);
    });
    if (tab === "accounts") loadAccounts().then(() => { if ($("accGroupModal") && !$("accGroupModal").classList.contains("hidden")) renderGroupModal(); });
    else if (tab === "history") { if (state.job) renderJob(state.job); loadHistory(); }
    else if (tab === "mapping") { if (typeof loadTaskConfig === "function") loadTaskConfig(false); loadSchedule(); }
    else if (tab === "parallel") { if (state.job && state.job.parallel) renderParallel(state.job); updateAccSelectionMeta(); }
    else if (tab === "tasks") { renderSteps(); renderStepsCount(); renderStatusPreview(); }
  }

  function openDrawer(tab) {
    const overlay = $("drawerOverlay");
    if (!overlay) return;
    closeSettingsModal(false);
    closeAuctionModal();
    overlay.classList.remove("hidden");
    setDrawerTab(tab || "accounts");
  }

  function closeDrawer() {
    const overlay = $("drawerOverlay");
    if (overlay) overlay.classList.add("hidden");
  }

  function openAuctionModal() {
    const modal = $("auctionConsoleModal");
    if (!modal) return;
    closeDrawer();
    closeSettingsModal(false);
    modal.classList.remove("hidden");
    loadAuctionConsole();
  }

  function closeAuctionModal() {
    const modal = $("auctionConsoleModal");
    if (modal) modal.classList.add("hidden");
    stopAucConsolePolling();
  }

  // ── 左侧可折叠账号列表（树形分组；像原版窗口列表） ──
  const SIDEBAR_COLLAPSED_KEY = "replica_gui_sidebar_collapsed_v1";

  function accSideStateText(a) {
    const rt = a.runtime || {};
    if (rt.busy) return "运行中";
    if (!a.enabled) return "停用";
    const lr = a.last_run || {};
    if (!lr.status) return "";
    if (lr.status === "done") return lr.ok ? "完成" : "有失败";
    if (lr.status === "failed") return "异常";
    if (lr.status === "stopped") return "停止";
    return "";
  }

  function activeAccountRef() {
    const list = state.accounts || [];
    if (!list.length) return null;
    if (state.activeAccountId) {
      const hit = list.find((a) => a.id === state.activeAccountId);
      if (hit) return hit;
    }
    const sel = selectedAccounts();
    return sel[0] || list[0];
  }

  function renderLinkGroups() {
    const box = $("linkGroupList");
    if (!box) return;
    const groups = state.groups || [];
    if (!groups.length || (groups.length === 1 && groups[0].name === "默认分组" && !(state.accounts || []).length)) {
      box.innerHTML = '<div class="empty-hint">还没有分组，点「新建分组」</div>';
      return;
    }
    box.innerHTML = groups.map((g) => {
      const on = state.linkGroupFilter && state.linkGroupFilter === g.name;
      return `<button type="button" class="link-group-item${on ? " active" : ""}" data-link-group="${escMore(g.name)}">${escMore(g.name)} <span class="meta">${g.total || 0}</span></button>`;
    }).join("");
  }

  function renderAccSidebar() {
    const tree = $("accSideTree");
    if (!tree) return;
    const total = state.accounts.length;
    const enabled = state.accounts.filter((a) => a.enabled).length;
    const sel = selectedAccounts();
    const selEnabled = sel.filter((a) => a.enabled).length;
    const active = activeAccountRef();
    if ($("accSideCount")) $("accSideCount").textContent = `${sel.length} / ${total}`;
    if ($("linkStatTotal")) $("linkStatTotal").textContent = String(total);
    if ($("linkStatEnabled")) $("linkStatEnabled").textContent = String(enabled);
    if ($("linkStatSelected")) $("linkStatSelected").textContent = String(selEnabled);
    if ($("linkCheckMeta")) $("linkCheckMeta").textContent = `勾选 ${sel.length} / ${total}`;
    if ($("linkCurrentMain")) $("linkCurrentMain").textContent = active ? active.alias : "未选账号";
    if ($("linkCurrentSub")) {
      $("linkCurrentSub").textContent = active ? (active.link_masked || "已脱敏保存") : "在下方列表勾选账号";
      $("linkCurrentSub").title = active ? (active.link_masked || "") : "";
    }
    renderLinkGroups();
    tree.textContent = "";
    if (!total) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 2;
      td.className = "acc-pick-empty";
      td.textContent = "还没有链接";
      tr.appendChild(td);
      tree.appendChild(tr);
      return;
    }
    const q = String(state.linkQuery || "").trim().toLowerCase();
    const visible = state.accounts.filter((a) => {
      if (state.linkGroupFilter && (a.group || "默认分组") !== state.linkGroupFilter) return false;
      if (!q) return true;
      return `${a.alias || ""} ${a.link_masked || ""} ${a.group || ""}`.toLowerCase().includes(q);
    });
    if (!visible.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 2;
      td.className = "acc-pick-empty";
      td.textContent = "没有匹配的链接";
      tr.appendChild(td);
      tree.appendChild(tr);
      return;
    }
    for (const a of visible) {
      const tr = document.createElement("tr");
      const selected = state.selectedAccountIds.has(a.id) && !!a.enabled;
      if (active && active.id === a.id) tr.classList.add("is-active");
      if (!a.enabled) tr.classList.add("is-disabled");
      tr.dataset.accountId = a.id;
      tr.title = `${a.alias} · ${a.group || "默认分组"}${a.enabled ? "" : "（停用）"} · ${a.link_masked || ""}`;
      const tdName = document.createElement("td");
      const wrap = document.createElement("div");
      wrap.className = "lt-name-wrap";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = selected;
      cb.disabled = !a.enabled;
      cb.title = a.enabled ? "勾选/取消该账号" : "账号已停用";
      cb.addEventListener("click", (e) => e.stopPropagation());
      cb.addEventListener("change", () => {
        if (cb.checked) state.selectedAccountIds.add(a.id);
        else state.selectedAccountIds.delete(a.id);
        state.activeAccountId = a.id;
        saveAccountSelection();
        renderAccountsTable();
        renderOverviewAccounts();
        updateAccSelectionMeta();
        renderWindowList(state.job);
      });
      const nm = document.createElement("span");
      nm.className = "lt-name-text";
      nm.textContent = a.alias;
      wrap.append(cb, nm);
      tdName.appendChild(wrap);
      const tdLink = document.createElement("td");
      tdLink.className = "lt-link-cell";
      tdLink.textContent = a.link_masked || "（无链接明文）";
      tr.append(tdName, tdLink);
      tr.addEventListener("click", () => {
        state.activeAccountId = a.id;
        renderAccSidebar();
      });
      tr.addEventListener("dblclick", () => {
        if (typeof openAccountEdit === "function") openAccountEdit(a.id);
      });
      tree.appendChild(tr);
    }
  }

  function applySidebarCollapsed() {
    const ws = $("slimWorkspace");
    if (!ws) return;
    ws.classList.toggle("sidebar-collapsed", !!state.sidebarCollapsed);
    const ex = $("btnAccSidebarExpand");
    if (ex) ex.classList.toggle("hidden", !state.sidebarCollapsed);
  }

  function setSidebarCollapsed(v) {
    state.sidebarCollapsed = !!v;
    try { localStorage.setItem(SIDEBAR_COLLAPSED_KEY, state.sidebarCollapsed ? "1" : "0"); } catch (e) {}
    applySidebarCollapsed();
  }

  // ── 顶部账号选择器（v1.12 旧入口保留兼容；v1.13 账号改到左侧列表） ──
  function renderTopAccountPicker() {
    const label = $("accPickLabel");
    if (!label) return;
    const sel = selectedAccounts();
    const enabledAll = state.accounts.filter((a) => a.enabled);
    label.textContent = state.accounts.length ? `${sel.length} / ${state.accounts.length}` : "0 个";
    const list = $("accPickList");
    if (!list) return;
    list.textContent = "";
    if (!state.accounts.length) {
      const empty = document.createElement("div");
      empty.className = "acc-pick-empty";
      empty.textContent = "账号库为空：点下方「管理账号」新增 / 批量粘贴 / 导入 链接.txt";
      list.appendChild(empty);
      return;
    }
    for (const a of state.accounts) {
      const row = document.createElement("label");
      row.className = "acc-pick-row" + (a.enabled ? "" : " is-disabled");
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = state.selectedAccountIds.has(a.id) && !!a.enabled;
      cb.disabled = !a.enabled;
      cb.addEventListener("change", () => {
        if (cb.checked) state.selectedAccountIds.add(a.id);
        else state.selectedAccountIds.delete(a.id);
        saveAccountSelection();
        renderAccountsTable();
        renderOverviewAccounts();
        updateAccSelectionMeta();
      });
      const alias = document.createElement("span");
      alias.className = "acc-pick-alias";
      alias.textContent = a.alias + (a.enabled ? "" : "（停用）");
      alias.title = `${a.alias} · ${a.group || "默认分组"} · ${a.link_masked || ""}`;
      const group = document.createElement("span");
      group.className = "acc-pick-group";
      group.textContent = a.group || "默认分组";
      row.append(cb, alias, group);
      list.appendChild(row);
    }
    if (sel.length > 6) {
      const more = document.createElement("div");
      more.className = "acc-pick-empty";
      more.textContent = `已选 ${sel.length} 个账号（并发运行时按并发数排队/窗口区显示前 6 个）`;
      list.appendChild(more);
    }
  }

  // ── 主界面 2×3 窗口区（占位 / 实时缩略图） ──
  const WIN_GRID_COLS = 3;
  function initWindowGrid() {
    const grid = $("winGrid");
    if (!grid) return;
    grid.textContent = "";
    for (let i = 0; i < 6; i++) {
      const tile = document.createElement("div");
      tile.className = "win-tile";
      tile.dataset.idx = String(i);
      const thumb = document.createElement("div");
      thumb.className = "win-thumb";
      const ph = document.createElement("div");
      ph.className = "win-placeholder";
      const phTitle = document.createElement("div");
      phTitle.className = "win-ph-title";
      phTitle.textContent = `窗口 ${i + 1}`;
      const phSub = document.createElement("div");
      phSub.className = "win-ph-sub";
      const row = Math.floor(i / WIN_GRID_COLS) + 1;
      const col = (i % WIN_GRID_COLS) + 1;
      phSub.textContent = `第 ${row} 行 · 第 ${col} 列 · 273×519 占位`;
      ph.append(phTitle, phSub);
      const img = document.createElement("img");
      img.className = "win-shot hidden";
      img.alt = `窗口 ${i + 1} 实时缩略图`;
      thumb.append(ph, img);
      const meta = document.createElement("div");
      meta.className = "win-tile-meta";
      const alias = document.createElement("span");
      alias.className = "win-alias";
      alias.textContent = `窗口 ${i + 1}`;
      const step = document.createElement("span");
      step.className = "win-step";
      step.textContent = "空闲";
      const badge = document.createElement("span");
      badge.className = "win-badge";
      badge.textContent = "占位";
      meta.append(alias, step, badge);
      tile.append(thumb, meta);
      grid.appendChild(tile);
    }
  }

  function updateWindowGrid(job) {
    const grid = $("winGrid");
    if (!grid) return;
    if (!grid.children.length) initWindowGrid();
    const tiles = Array.from(grid.querySelectorAll(".win-tile"));
    const accounts = (job && job.parallel && Array.isArray(job.accounts)) ? job.accounts : [];
    const single = job ? [job] : [];
    const list = accounts.length ? accounts : single;
    tiles.forEach((tile, i) => {
      const a = list[i];
      const img = tile.querySelector(".win-shot");
      const ph = tile.querySelector(".win-placeholder");
      const phTitle = tile.querySelector(".win-ph-title");
      const phSub = tile.querySelector(".win-ph-sub");
      const aliasEl = tile.querySelector(".win-alias");
      const stepEl = tile.querySelector(".win-step");
      const badge = tile.querySelector(".win-badge");
      const row = Math.floor(i / WIN_GRID_COLS) + 1;
      const col = (i % WIN_GRID_COLS) + 1;
      tile.classList.remove("is-running", "is-paused", "is-done", "is-failed", "is-idle", "is-stopped");
      if (!a) {
        aliasEl.textContent = `窗口 ${i + 1}`;
        stepEl.textContent = "空闲";
        badge.textContent = "占位";
        badge.className = "win-badge";
        ph.classList.remove("hidden");
        phTitle.textContent = `窗口 ${i + 1}`;
        phSub.textContent = `第 ${row} 行 · 第 ${col} 列 · 273×519 占位`;
        img.classList.add("hidden");
        img.removeAttribute("src");
        img.dataset.src = "";
        tile.classList.add("is-idle");
        tile.title = `窗口 ${i + 1}（第 ${row} 行第 ${col} 列，2×3 平铺占位）`;
        return;
      }
      const isSingle = !accounts.length;
      const alias = isSingle ? "当前任务" : (a.alias || a.label || `窗口 ${i + 1}`);
      aliasEl.textContent = alias;
      aliasEl.title = `${alias}${a.group ? " · " + a.group : ""}${a.label ? " · " + a.label : ""}`;
      const st = a.status || "queued";
      let stText = a.status_text || statusLabel(st);
      if (a.paused || st === "paused") stText = "已暂停";
      badge.textContent = stText;
      badge.className = "win-badge st-" + st;
      const cs = a.current_step ? stepLabel(a.current_step) : (st === "queued" ? "排队" : (st === "done" ? "完成" : "—"));
      const prog = a.progress ? ` ${a.progress.done || 0}/${a.progress.total || 0}` : "";
      stepEl.textContent = `${cs}${prog}`;
      stepEl.title = a.current_step || "";
      tile.classList.add(st === "running" ? "is-running" : st === "paused" ? "is-paused" :
        st === "done" ? "is-done" : st === "failed" ? "is-failed" : st === "stopped" ? "is-stopped" : "is-idle");
      const shot = a.latest_shot || (isSingle ? job.latest_shot : null);
      const url = shot && shot.url ? shot.url : "";
      if (url) {
        ph.classList.add("hidden");
        img.classList.remove("hidden");
        if (img.dataset.src !== url) { img.dataset.src = url; img.src = url; }
        img.title = `${alias} · ${shot.name || "最近截图"}`;
      } else {
        img.classList.add("hidden");
        img.removeAttribute("src");
        img.dataset.src = "";
        ph.classList.remove("hidden");
        phTitle.textContent = alias;
        phSub.textContent = `${stText}${a.current_step ? " · " + stepLabel(a.current_step) : ""}（无截图）`;
      }
      tile.title = `${alias} · ${stText} · ${stepEl.textContent}`;
    });
  }

  function updateKernelDisplay() {
    const el = $("kernelDisplay");
    const refSel = $("refKernelSelect");
    const sel = $("optChannel");
    if (refSel && sel && document.activeElement !== refSel) refSel.value = sel.value || "";
    if (sel && refSel && document.activeElement === refSel) sel.value = refSel.value || "";
    if (!el) return;
    const src = refSel || sel;
    const label = src && src.options && src.selectedIndex >= 0 ? src.options[src.selectedIndex].textContent : "";
    const val = src ? (src.value || "") : "";
    el.textContent = label || (val ? val : "自动（内置 Chromium / 系统 Chrome）");
  }

  function accountStatusFromJob(a, ja) {
    if (!ja) {
      const lr = a.last_run || {};
      if (!a.enabled) return ["停用", "idle"];
      if (lr.status === "done") return lr.ok ? ["✓ 完成", "done"] : ["有失败", "failed"];
      if (lr.status === "failed") return ["失败", "failed"];
      if (lr.status === "stopped") return ["已停止", "idle"];
      return ["空闲", "idle"];
    }
    const st = ja.status || "queued";
    const txt = ja.status_text || statusLabel(st);
    if (st === "done") return [ja.ok === false ? "有失败" : "✓ 完成", ja.ok === false ? "failed" : "done"];
    if (st === "running") {
      const cs = ja.current_step ? stepLabel(ja.current_step) : "";
      return [`执行中${cs ? "：" + cs : ""}`, "running"];
    }
    if (st === "queued") return ["排队中", "queued"];
    if (st === "failed") return ["失败", "failed"];
    if (st === "stopped") return ["已停止", "idle"];
    if (st === "paused" || ja.paused) return ["已暂停", "queued"];
    return [txt || "等待", "queued"];
  }

  function renderWindowList(job) {
    const body = $("winTableBody");
    if (!body) return;
    const syncSel = $("syncMasterSelect");
    if (syncSel) {
      const prev = syncSel.value;
      const accs = (state.accounts || []).filter((a) => a.enabled);
      syncSel.innerHTML = '<option value="">主控</option>' + accs.map((a) => `<option value="${escMore(a.id)}">${escMore(a.alias)}</option>`).join("");
      if (prev && accs.some((a) => a.id === prev)) syncSel.value = prev;
    }
    const jobAccs = (job && Array.isArray(job.accounts)) ? job.accounts : [];
    const selected = state.accounts.filter((a) => state.selectedAccountIds.has(a.id) && a.enabled);
    const rows = [];
    if (jobAccs.length) {
      for (const ja of jobAccs) {
        const acc = (state.accounts || []).find((a) => a.id === (ja.account_id || ja.id) || a.alias === (ja.alias || ja.label));
        rows.push({ acc: acc || null, ja, alias: (acc && acc.alias) || ja.alias || ja.label || "账号" });
      }
    } else {
      for (const a of selected) rows.push({ acc: a, ja: null, alias: a.alias });
    }
    // 原版固定 6 个窗口槽位：不足补「空闲」占位行
    const slots = rows.slice(0, 6);
    while (slots.length < 6) slots.push(null);
    body.textContent = "";
    slots.forEach((item, idx) => {
      const tr = document.createElement("tr");
      const cb = document.createElement("input");
      cb.type = "checkbox";
      if (item && item.acc) {
        cb.checked = state.selectedAccountIds.has(item.acc.id) && !!item.acc.enabled;
        cb.disabled = !item.acc.enabled;
        cb.addEventListener("change", () => {
          if (cb.checked) state.selectedAccountIds.add(item.acc.id);
          else state.selectedAccountIds.delete(item.acc.id);
          saveAccountSelection();
          renderAccSidebar();
          updateAccSelectionMeta();
          renderWindowList(state.job);
        });
      } else {
        cb.disabled = true;
      }
      const tdCb = document.createElement("td"); tdCb.className = "wt-cb"; tdCb.appendChild(cb);
      const tdIdx = document.createElement("td"); tdIdx.className = "wt-idx"; tdIdx.textContent = String(idx + 1);
      const tdAcc = document.createElement("td"); tdAcc.className = "wt-acc";
      const tdTitle = document.createElement("td"); tdTitle.className = "wt-title";
      const tdState = document.createElement("td"); tdState.className = "wt-state";
      if (!item) {
        tdAcc.textContent = "-";
        tdTitle.textContent = "-";
        tdState.textContent = "空闲";
      } else {
        tdAcc.textContent = item.alias;
        tdTitle.textContent = item.alias;
        const [stTxt, stCls] = accountStatusFromJob(item.acc || {}, item.ja);
        tdState.textContent = stTxt;
        tdState.classList.add("st-" + stCls);
        tr.title = `${item.alias}${item.acc && item.acc.group ? " · " + item.acc.group : ""}`;
      }
      tr.append(tdCb, tdIdx, tdAcc, tdTitle, tdState);
      if (item && item.acc) tr.dataset.accountId = item.acc.id;
      body.appendChild(tr);
    });
  }

  function applyOriginalTasksToSteps() {
    if (!state.steps || !state.steps.length) return;
    for (const st of state.steps) st.checked = false;
    for (const t of (state.originalTasks || [])) {
      if (!t.checked) continue;
      for (const sid of (t.steps || [])) {
        const hit = state.steps.find((x) => x.id === sid);
        if (hit) hit.checked = true;
      }
    }
  }

  function renderTaskSideList() {
    const box = $("taskSideList");
    if (!box) return;
    box.textContent = "";
    const tasks = state.originalTasks || [];
    for (const t of tasks) {
      const row = document.createElement("label");
      row.className = "task-row" + (t.checked ? "" : " off");
      row.title = `${t.display}（${t.key}）`;
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = !!t.checked;
      cb.addEventListener("change", () => {
        t.checked = cb.checked;
        row.classList.toggle("off", !cb.checked);
        applyOriginalTasksToSteps();
        saveLayout();
        renderSteps();
        renderStepsCount();
        if (!state.job || !state.job.running) renderStatusPreview();
      });
      const label = document.createElement("span");
      label.className = "task-label";
      label.textContent = t.display;
      row.append(cb, label);
      box.appendChild(row);
    }
    renderCentralTaskList();
  }

  const CENTRAL_TASK_IDS = ["hub_boss_challenge", "item_transfer"];
  function renderCentralTaskList() {
    const box = $("centralTaskList");
    if (!box) return;
    const steps = state.steps || [];
    const items = CENTRAL_TASK_IDS.map((id) => steps.find((s) => s.id === id)).filter(Boolean);
    box.textContent = "";
    if (!items.length) {
      const p = document.createElement("p");
      p.className = "ref-note";
      p.textContent = "当前版本未提供中枢任务步骤。";
      box.appendChild(p);
      return;
    }
    items.forEach((s, i) => {
      const row = document.createElement("label");
      row.className = "task-row" + (s.checked ? "" : " off");
      row.title = `${s.label || s.id}（${s.id}${s.gated ? " · 未校准/默认不执行" : ""}）`;
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = !!s.checked;
      cb.addEventListener("change", () => {
        s.checked = cb.checked;
        saveLayout();
        renderSteps();
        renderStepsCount();
        if (!state.job || !state.job.running) renderStatusPreview();
      });
      const num = document.createElement("span");
      num.className = "task-num";
      num.textContent = `${i + 1}.`;
      const label = document.createElement("span");
      label.className = "task-label";
      const ht = (state.originalHubTasks || [])[i];
      label.textContent = (ht && ht.display) ? ht.display : `${s.label || s.id}`;
      row.append(cb, num, label);
      box.appendChild(row);
    });
    const p = document.createElement("p");
    p.className = "ref-note";
    p.textContent = "勾选状态与任务步骤配置同步（来源：任务步骤状态）；拍卖档位与计划发送时刻在「更多设置 → 中枢设置」配置；协议路径尚未实机验证，仅记录发送次数与回包观测。";
    box.appendChild(p);
  }

  function hubAuctionEnabledDraft() {
    if (state.hubAuctionEnable !== undefined && state.hubAuctionEnable !== null) return !!state.hubAuctionEnable;
    return !!(state.auctionPermit && state.auctionPermit.enabled);
  }
  function hubItemChecked(name, price, itemId) {
    return (state.auctionItemsDraft || []).some((it) => it.enabled !== false && String(it.name || "") === name
      && Number(it.max_unit_price || 0) === Number(price)
      && (!itemId || !String(it.item_id || "") || String(it.item_id || "") === String(itemId)));
  }
  function toggleHubItem(name, price, on, itemId) {
    const draft = state.auctionItemsDraft || (state.auctionItemsDraft = []);
    let hit = draft.find((it) => String(it.name || "") === name && Number(it.max_unit_price || 0) === Number(price)
      && (!itemId || !String(it.item_id || "") || String(it.item_id || "") === String(itemId)));
    if (on) {
      if (hit) hit.enabled = true;
      else {
        hit = { tier_id: "", item_id: String(itemId || ""), name: name, category: "中枢", enabled: true,
          max_unit_price: Number(price) || 0, priority: draft.reduce((m, x) => Math.max(m, Number(x.priority || 0)), 0) + 1 };
        draft.push(hit);
      }
    } else if (hit) {
      hit.enabled = false;
    }
    state.hubAuctionDirty = true;
  }
  function renderHubAuctionRefBlock(panel) {
    if (!panel) return;
    const cfg = state.auctionPermit || {};
    const freqMin = cfg.bid_interval_min_ms !== undefined ? cfg.bid_interval_min_ms : 4;
    const freqMax = cfg.bid_interval_max_ms !== undefined ? cfg.bid_interval_max_ms : 16;
    const enabled = hubAuctionEnabledDraft();
    const selectedCount = (state.auctionItemsDraft || []).filter((it) => it.enabled !== false).length;
    const rd = auctionRealData();
    const realGoods = (rd.available && Array.isArray(rd.goods)) ? rd.goods.filter((g) => g && (g.name || g.item_id || g.goods_id)) : [];
    const renderItem = (g) => {
      const name = String(g.name || g.item_id || g.goods_id || "");
      const hasPrice = g.unit_price !== null && g.unit_price !== undefined;
      const price = hasPrice ? Number(g.unit_price) : 0;
      const itemId = String(g.item_id || g.goods_id || "");
      const on = hubItemChecked(name, price, itemId);
      const subBits = [];
      if (itemId) subBits.push("ID " + itemId);
      if (g.leftMs !== null && g.leftMs !== undefined) subBits.push("剩余 " + g.leftMs);
      const sub = subBits.length ? `<span class="hub-item-sub">（${escMore(subBits.join(" · "))}）</span>` : "";
      return `<label class="hub-item${on ? " checked" : ""}" data-hub-name="${escMore(name)}" data-hub-price="${price}" data-hub-item-id="${escMore(itemId)}">` +
        `<input type="checkbox" ${on ? "checked" : ""}>` +
        `<span class="hub-item-name">${escMore(name)}</span>` +
        `<span class="hub-item-price">${hasPrice ? "一口价 " + price.toLocaleString("en-US") : "价格未读取"}</span>` +
        sub + `</label>`;
    };
    const left = realGoods.filter((_, i) => i % 2 === 0);
    const right = realGoods.filter((_, i) => i % 2 === 1);
    const statusLine = realGoods.length
      ? `已接入真实拍卖数据：${realGoods.length} 件（来源：${escMore(rd.source || "真实只读探测")}${rd.refreshed_at ? "，" + escMore(rd.refreshed_at) : ""}）`
      : "未接入真实拍卖数据";
    const itemsHtml = realGoods.length ? `
      <div class="hub-items-head" id="hubItemsHead">真实商品列表（${realGoods.length} 件，已勾选 ${selectedCount} 个）</div>
      <div class="hub-items-cols"><div class="hub-col">${left.map(renderItem).join("")}</div><div class="hub-col">${right.map(renderItem).join("")}</div></div>
      <div class="hub-ref-btns">
        <button type="button" class="ref-btn ref-btn-sm" id="hubSelectAll">全部全选</button>
        <button type="button" class="ref-btn ref-btn-sm" id="hubSelectNone">全部全不选</button>
        <button type="button" class="ref-btn ref-btn-sm" id="hubRunOnce">立即执行一次</button>
      </div>` : "";
    const note = realGoods.length
      ? `<div>列表来自游戏真实接口只读探测结果，每个价格档位独立一项；勾选后通过页面内 AuctionProtocol 发送一口价，发送前读取当前威望、超预算立即停。协议路径尚未实机验证，不点击界面坐标、不声称成交；保留单日预算上限与单件上限约束。</div>`
      : `<div class="hub-ref-data-banner warn-banner auc-data-banner">未接入真实拍卖数据</div>
         <div>当前没有来自游戏真实接口的商品/价格/记录；不生成任何示例商品、价格、倒计时、竞拍记录或成交结果，也不假装执行出价或一口价。请在拍卖开放时间运行只读探测以接入真实数据。</div>`;
    const html = `<div class="hub-ref-card" id="hubAuctionRef">
      <div class="hub-ref-title">中枢拍卖（跨服一口价）</div>
      <label class="hub-ref-enable${enabled ? " on" : ""}"><input type="checkbox" id="hubAuctionEnable" ${enabled ? "checked" : ""}> 启用中枢拍卖</label>
      <div class="hub-ref-actions">
        <button type="button" class="ref-btn ref-btn-sm" id="hubRefreshCatalog">刷新运行时商品表</button>
      </div>
      <div class="hub-ref-freq">调用频率：
        <span class="hub-freq-box"><input type="number" id="hubFreqMin" min="1" max="2000" step="1" value="${escMore(freqMin)}"><span>ms</span><span class="hub-step" data-hub-step="min+" title="增加">+</span><span class="hub-step" data-hub-step="min-" title="减少">−</span></span>
        <span class="hub-freq-sep">~</span>
        <span class="hub-freq-box"><input type="number" id="hubFreqMax" min="1" max="2000" step="1" value="${escMore(freqMax)}"><span>ms</span><span class="hub-step" data-hub-step="max+" title="增加">+</span><span class="hub-step" data-hub-step="max-" title="减少">−</span></span>
        <span class="hub-freq-hint">（每轮随机间隔）</span>
      </div>
      ${itemsHtml}
      <div class="hub-ref-status"><div id="hubRefStatus"><b>状态：</b>${statusLine}</div>
        ${note}</div>
    </div>`;
    panel.insertAdjacentHTML("beforeend", html);
    const wrap = $("hubAuctionRef");
    if (!wrap) return;
    const refreshHead = () => {
      const n = (state.auctionItemsDraft || []).filter((it) => it.enabled !== false).length;
      const h = $("hubItemsHead");
      if (h) h.textContent = `真实商品列表（${realGoods.length} 件，已勾选 ${n} 个）`;
    };
    wrap.querySelectorAll(".hub-item input[type=checkbox]").forEach((cb) => {
      cb.addEventListener("change", () => {
        const label = cb.closest(".hub-item");
        const name = label ? label.dataset.hubName : "";
        const price = Number(label ? label.dataset.hubPrice : 0) || 0;
        const itemId = label ? label.dataset.hubItemId : "";
        toggleHubItem(name, price, cb.checked, itemId);
        if (label) label.classList.toggle("checked", cb.checked);
        refreshHead();
      });
    });
    const enableCb = $("hubAuctionEnable");
    if (enableCb) enableCb.addEventListener("change", () => {
      state.hubAuctionEnable = enableCb.checked;
      state.hubAuctionDirty = true;
      const lab = enableCb.closest(".hub-ref-enable");
      if (lab) lab.classList.toggle("on", enableCb.checked);
    });
    const bindFreq = (inputId, key) => {
      const inp = $(inputId);
      if (!inp) return;
      inp.addEventListener("input", () => {
        const v = Math.max(1, Math.min(2000, Number(inp.value) || 1));
        state[key] = v; state.hubAuctionDirty = true;
        const target = $("aucIntervalMin") && inputId === "hubFreqMin" ? $("aucIntervalMin") : (inputId === "hubFreqMax" ? $("aucIntervalMax") : null);
        if (target) target.value = v;
      });
    };
    bindFreq("hubFreqMin", "hubFreqMinDraft");
    bindFreq("hubFreqMax", "hubFreqMaxDraft");
    if (state.hubFreqMinDraft === undefined) state.hubFreqMinDraft = Number(freqMin) || 4;
    if (state.hubFreqMaxDraft === undefined) state.hubFreqMaxDraft = Number(freqMax) || 16;
    const aMin = $("hubFreqMin"); const aMax = $("hubFreqMax");
    if (aMin) aMin.value = state.hubFreqMinDraft;
    if (aMax) aMax.value = state.hubFreqMaxDraft;
    wrap.querySelectorAll(".hub-step").forEach((el) => {
      el.addEventListener("click", () => {
        const which = el.dataset.hubStep || "";
        const inp = which.startsWith("min") ? $("hubFreqMin") : $("hubFreqMax");
        if (!inp) return;
        const delta = which.endsWith("+") ? 1 : -1;
        inp.value = Math.max(1, Math.min(2000, (Number(inp.value) || 0) + delta));
        inp.dispatchEvent(new Event("input", { bubbles: true }));
      });
    });
    const setAll = (on) => {
      realGoods.forEach((g) => {
        const name = String(g.name || g.item_id || g.goods_id || "");
        const price = (g.unit_price !== null && g.unit_price !== undefined) ? Number(g.unit_price) : 0;
        toggleHubItem(name, price, on, String(g.item_id || g.goods_id || ""));
      });
      wrap.querySelectorAll(".hub-item").forEach((lab) => {
        const cb = lab.querySelector("input");
        if (cb) { cb.checked = on; lab.classList.toggle("checked", on); }
      });
      refreshHead();
    };
    if ($("hubSelectAll")) $("hubSelectAll").addEventListener("click", () => setAll(true));
    if ($("hubSelectNone")) $("hubSelectNone").addEventListener("click", () => setAll(false));
    if ($("hubRefreshCatalog")) $("hubRefreshCatalog").addEventListener("click", async () => {
      try { await refreshAuctionCatalog(); } catch (e) { /* ignore */ }
      renderHUBRefresh();
    });
    if ($("hubRunOnce")) $("hubRunOnce").addEventListener("click", () => {
      if (!realGoods.length) {
        toast("未接入真实拍卖数据：不假装执行出价或一口价", "error", 5000);
        return;
      }
      toast("「立即执行一次」需开启拍卖许可且接入真实拍卖数据后通过协议路径执行；当前仅保存配置（协议路径尚未实机验证）", "ok", 5000);
    });
    function renderHUBRefresh() {
      const old = $("hubAuctionRef");
      if (old) old.remove();
      renderHubAuctionRefBlock(panel);
    }
  }

  async function saveHubAuctionDraft() {
    if (!state.hubAuctionDirty) return;
    const cfg = collectAuctionPermitConfig();
    if (state.hubAuctionEnable !== undefined && state.hubAuctionEnable !== null) cfg.enabled = !!state.hubAuctionEnable;
    if (state.hubFreqMinDraft !== undefined) cfg.bid_interval_min_ms = state.hubFreqMinDraft;
    if (state.hubFreqMaxDraft !== undefined) cfg.bid_interval_max_ms = state.hubFreqMaxDraft;
    if (cfg.enabled && !(state.auctionPermit && state.auctionPermit.risk_ack)) {
      const ok = await askAuctionRiskConfirm();
      if (!ok) { cfg.enabled = false; state.hubAuctionEnable = false; }
      else cfg.risk_ack = true;
    }
    await saveAuctionPermit({ risk_ack: !!cfg.risk_ack, silent: true });
    state.hubAuctionDirty = false;
    state.hubAuctionEnable = undefined;
    state.hubFreqMinDraft = undefined;
    state.hubFreqMaxDraft = undefined;
  }

  function wireShellEvents() {
    initWindowGrid();
    const refBind = (id, fn) => { const el = $(id); if (el) el.addEventListener("click", fn); };
    const refreshTaskPanel = () => { renderTaskSideList(); renderWindowList(state.job); };
    refBind("btnLinkAdd", () => { if ($("btnAccAdd")) $("btnAccAdd").click(); });
    refBind("btnLinkBatch", () => { if ($("btnAccBatch")) $("btnAccBatch").click(); });
    refBind("btnLinkEdit", () => {
      const a = activeAccountRef();
      if (!a) { toast("请先在列表中点击选择一个账号", "ok"); return; }
      if (typeof openAccountEdit === "function") openAccountEdit(a.id);
    });
    refBind("btnLinkDelete", async () => {
      const a = activeAccountRef();
      if (!a) { toast("请先在列表中点击选择一个账号", "ok"); return; }
      if (!confirm(`确认删除账号「${a.alias}」（${a.group || "默认分组"}）？链接密文将一并移除，不可恢复。`)) return;
      try {
        await api("/api/accounts/delete", { method: "POST", body: JSON.stringify({ id: a.id }) });
        state.selectedAccountIds.delete(a.id);
        if (state.activeAccountId === a.id) state.activeAccountId = "";
        saveAccountSelection();
        await loadAccounts();
        toast(`已删除账号「${a.alias}」`, "ok");
      } catch (e) { toast("删除失败: " + e.message, "error", 4500); }
    });
    refBind("btnLinkAll", () => {
      state.selectedAccountIds = new Set(state.accounts.filter((a) => a.enabled).map((a) => a.id));
      saveAccountSelection(); renderAccountsTable(); renderOverviewAccounts(); updateAccSelectionMeta();
      renderWindowList(state.job); toast("已全选启用账号", "ok");
    });
    refBind("btnLinkNone", () => {
      state.selectedAccountIds.clear();
      saveAccountSelection(); renderAccountsTable(); renderOverviewAccounts(); updateAccSelectionMeta();
      renderWindowList(state.job);
    });
    refBind("btnLinkAddGroup", () => openGroupModal());
    refBind("btnLinkGroups", () => openGroupModal());
    refBind("btnLinkRenameGroup", async () => {
      const g = state.linkGroupFilter || (activeAccountRef() || {}).group || "";
      if (!g || g === "默认分组") { toast("请先在分组列表中点击选择一个非默认分组", "ok"); return; }
      const v = prompt(`将分组「${g}」重命名为：`, g);
      if (!v || !v.trim() || v.trim() === g) return;
      try {
        await api("/api/groups", { method: "POST", body: JSON.stringify({ action: "rename", name: g, new_name: v.trim() }) });
        state.linkGroupFilter = v.trim();
        await loadAccounts();
        toast("分组已重命名", "ok");
      } catch (e) { toast("重命名失败: " + e.message, "error", 4500); }
    });
    refBind("btnLinkDeleteGroup", async () => {
      const g = state.linkGroupFilter || (activeAccountRef() || {}).group || "";
      if (!g || g === "默认分组") { toast("请先在分组列表中点击选择一个非默认分组", "ok"); return; }
      if (!confirm(`删除分组「${g}」？组内账号将移回默认分组。`)) return;
      try {
        const r = await api("/api/groups", { method: "POST", body: JSON.stringify({ action: "delete", name: g }) });
        state.linkGroupFilter = "";
        await loadAccounts();
        toast(r.message || "分组已删除", "ok");
      } catch (e) { toast("删除分组失败: " + e.message, "error", 4500); }
    });
    if ($("linkGroupList")) $("linkGroupList").addEventListener("click", (e) => {
      const b = e.target.closest ? e.target.closest("[data-link-group]") : null;
      if (!b) return;
      const name = b.dataset.linkGroup || "";
      state.linkGroupFilter = state.linkGroupFilter === name ? "" : name;
      renderAccSidebar();
    });
    if ($("linkSearchInput")) $("linkSearchInput").addEventListener("input", () => {
      state.linkQuery = $("linkSearchInput").value || "";
      renderAccSidebar();
    });
    refBind("btnBatchOpen", async () => {
      const sel = selectedAccounts().filter((a) => a.enabled);
      if (!sel.length) { toast("请先在链接管理列表中勾选至少 1 个启用的账号", "error", 4500); return; }
      try {
        const res = await api("/api/sync/launch", {
          method: "POST",
          body: JSON.stringify({
            account_ids: sel.map((a) => a.id), use_layout: true, light_mode: false,
            keep_title: false, x5game_path: "", launcher_path: "",
          }),
        });
        toast(res.message || (res.ok ? "已打开勾选窗口（游戏内状态未实机验证）" : "批量打开失败"),
          res.ok ? "ok" : "error", res.ok ? 4500 : 6000);
        if (typeof window.FullWindows?.refreshMainSyncSelect === "function") window.FullWindows.refreshMainSyncSelect();
      } catch (e) {
        toast("批量打开失败: " + e.message, "error", 5000);
      }
    });
    if ($("chkTimer")) $("chkTimer").addEventListener("change", async () => {
      const on = !!$("chkTimer").checked;
      const mc = (state.moreConfig && state.moreConfig.daily_schedule_cfg) || {};
      const autoStart = mc.auto_start || "08:00";
      const autoStop = mc.auto_stop || "";
      if (on) {
        if (!selectedIds().length) {
          $("chkTimer").checked = false;
          toast("定时启动/停止失败：请先至少勾选 1 个要运行的步骤", "error", 4500);
          return;
        }
        if (!(state.accounts || []).some((a) => a.enabled)) {
          $("chkTimer").checked = false;
          toast("定时启动/停止失败：账号库没有启用账号（无法登录游戏）", "error", 4500);
          return;
        }
      }
      try {
        const st = await api("/api/schedule", {
          method: "POST",
          body: JSON.stringify({
            enabled: on,
            times: [autoStart],
            stop_time: on ? autoStop : "",
            mode: "real",
            order: selectedIds(),
            headless: !showWindowChecked(),
            channel: (($("optChannel") && $("optChannel").value) || ""),
          }),
        });
        state.schedule = st;
        if (typeof renderSchedule === "function") renderSchedule(st);
        renderTimerStatus(st);
        toast(on ? `定时启动/停止已启用：每天 ${autoStart} 启动` + (autoStop ? `、${autoStop} 停止` : "（未设置停止时间）")
          : "定时启动/停止已关闭", "ok", 4200);
      } catch (e) {
        if ($("chkTimer")) $("chkTimer").checked = !on;
        toast("定时设置失败: " + e.message, "error", 4500);
      }
    });
    refBind("btnSpeedApply", async () => {
      const inp = $("speedInput");
      let v = Number(inp && inp.value);
      if (!Number.isFinite(v) || v < 1 || v > 150) {
        toast("倍速需为 1~150 之间的数字（1=还原）", "error", 3600);
        return;
      }
      try {
        const resp = await fetch("/api/game-speed", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ speed: v }) });
        const res = await resp.json().catch(() => ({ ok: false, error: `HTTP ${resp.status}` }));
        state.gameSpeed = res.speed || v;
        if (inp) inp.value = String(state.gameSpeed);
        renderSpeedStatus(res.speed || v, res);
        toast(res.message || (res.ok ? "倍速已应用" : "倍速未应用"), res.ok ? "ok" : "error", res.ok ? 4200 : 5500);
      } catch (e) {
        toast("应用倍速失败: " + e.message, "error", 5000);
      }
    });
    refBind("btnSpeedRestore", async () => {
      try {
        const resp = await fetch("/api/game-speed", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ speed: 1 }) });
        const res = await resp.json().catch(() => ({ ok: false, error: `HTTP ${resp.status}` }));
        state.gameSpeed = res.speed || 1;
        if ($("speedInput")) $("speedInput").value = String(state.gameSpeed);
        renderSpeedStatus(state.gameSpeed, res);
        toast(res.ok ? "倍速已还原为 1x 并应用到已打开窗口（页面计时器/Laya.timer 还原已实机验证）"
          : (res.message || "倍速配置已还原为 1x；当前没有已打开窗口未注入"), res.ok ? "ok" : "error", 4800);
      } catch (e) {
        toast("还原倍速失败: " + e.message, "error", 4500);
      }
    });
    if ($("refKernelSelect")) $("refKernelSelect").addEventListener("change", () => {
      updateKernelDisplay();
      saveOpts();
      toast("浏览器内核已切换（下次运行生效）", "ok");
    });
    refBind("btnLinkRefresh", async () => {
      await loadAccounts();
      refreshTaskPanel(); updateKernelDisplay();
      toast("账号列表已刷新", "ok");
    });
    refBind("btnAccSideManage2", () => { window.location.href = "/api/accounts/export"; });
    refBind("btnRefreshWindowList", async () => {
      await loadAccounts();
      try {
        const latest = await api("/api/job/latest");
        if (latest && latest.id && (!state.job || state.job.id !== latest.id)) {
          await attachJob(latest.id, false);
        }
      } catch (e) { /* 保留当前任务状态 */ }
      renderWindowList(state.job);
      renderTaskSideList();
      toast("已刷新本地窗口视图（账号库 + 最近任务状态）", "ok");
    });
    refBind("btnWinCloseAll", async () => {
      try {
        const resp = await fetch("/api/windows/close-all", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        const res = await resp.json().catch(() => ({ ok: false, error: `HTTP ${resp.status}` }));
        toast(res.message || (res.ok ? "已请求关闭所有游戏窗口" : "没有可关闭的游戏窗口"),
          res.ok ? "ok" : "error", res.ok ? 4200 : 4200);
        if (state.jobId) {
          if (state.pollTimer) { clearTimeout(state.pollTimer); state.pollTimer = null; }
          state.pollTimer = setTimeout(pollJob, 300);
        }
        if (typeof loadAccounts === "function") loadAccounts();
      } catch (e) {
        toast("批量关闭失败: " + e.message, "error", 4500);
      }
    });
    refBind("btnWinLayoutQuick", () => openSettingsModal("window"));
    refBind("btnWinPureQuick", () => openSettingsModal("window"));
    refBind("btnWinHistoryQuick", () => openDrawer("history"));
    refBind("btnTaskAll", () => {
      state.originalTasks.forEach((t) => { t.checked = true; });
      state.steps.forEach((s) => { s.checked = true; });
      saveLayout(); renderTaskSideList(); renderSteps(); renderStepsCount();
      if (!state.job || !state.job.running) renderStatusPreview();
    });
    refBind("btnTaskNone", () => {
      state.originalTasks.forEach((t) => { t.checked = false; });
      state.steps.forEach((s) => { s.checked = false; });
      saveLayout(); renderTaskSideList(); renderSteps(); renderStepsCount();
      if (!state.job || !state.job.running) renderStatusPreview();
    });
    refBind("btnKernelDetect", async () => {
      try {
        const b = await api("/api/bootstrap");
        state.boot = b;
        const sel = $("optChannel");
        if (sel && Array.isArray(b.channel_options)) {
          sel.textContent = "";
          for (const c of b.channel_options) {
            const opt = document.createElement("option");
            opt.value = c.value; opt.textContent = c.label; sel.appendChild(opt);
          }
          let saved = null;
          try { saved = JSON.parse(localStorage.getItem(OPTS_KEY) || "null"); } catch (e) {}
          if (saved && saved.channel !== undefined) sel.value = saved.channel || "";
          else if (b.default_channel === "chrome") sel.value = "chrome";
        }
        updateKernelDisplay();
        toast("内核检测完成：" + ($("refKernelSelect") && $("refKernelSelect").selectedIndex >= 0 ? $("refKernelSelect").options[$("refKernelSelect").selectedIndex].textContent : "自动"), "ok");
      } catch (e) { toast("内核检测失败: " + e.message, "error", 4500); }
    });
    if ($("optChannel")) $("optChannel").addEventListener("change", updateKernelDisplay);
    if ($("optShowWindow")) $("optShowWindow").addEventListener("change", () => { if ($("parShowWindow")) $("parShowWindow").checked = $("optShowWindow").checked; });
    try { state.sidebarCollapsed = localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === "1"; } catch (e) { state.sidebarCollapsed = false; }
    applySidebarCollapsed();
    if ($("btnSidebarToggle")) $("btnSidebarToggle").addEventListener("click", () => setSidebarCollapsed(!state.sidebarCollapsed));
    if ($("btnAccSidebarCollapse")) $("btnAccSidebarCollapse").addEventListener("click", () => setSidebarCollapsed(true));
    if ($("btnAccSidebarExpand")) $("btnAccSidebarExpand").addEventListener("click", () => setSidebarCollapsed(false));
    if ($("btnAccSideManage")) $("btnAccSideManage").addEventListener("click", () => openDrawer("accounts"));
    if ($("btnAccSideAdd")) $("btnAccSideAdd").addEventListener("click", () => {
      openDrawer("accounts");
      setTimeout(() => { if ($("btnAccAdd")) $("btnAccAdd").click(); }, 60);
    });
    // 顶部旧账号选择下拉（兼容保留；v1.13 使用左侧账号列表）
    const pickBtn = $("btnAccPicker");
    const pickMenu = $("accPickerMenu");
    if (pickBtn && pickMenu) {
      pickBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        pickMenu.classList.toggle("hidden");
        if (!pickMenu.classList.contains("hidden")) renderTopAccountPicker();
      });
      pickMenu.addEventListener("click", (e) => {
        const link = e.target.closest ? e.target.closest("[data-open-drawer]") : null;
        if (link) {
          pickMenu.classList.add("hidden");
          openDrawer(link.dataset.openDrawer);
        }
      });
      document.addEventListener("click", (e) => {
        if (!pickMenu.classList.contains("hidden") && !e.target.closest("#accPicker")) pickMenu.classList.add("hidden");
      });
    }
    if ($("btnAccPickAll")) $("btnAccPickAll").addEventListener("click", () => {
      state.selectedAccountIds = new Set(state.accounts.filter((a) => a.enabled).map((a) => a.id));
      saveAccountSelection(); renderAccountsTable(); renderOverviewAccounts(); updateAccSelectionMeta();
    });
    if ($("btnAccPickNone")) $("btnAccPickNone").addEventListener("click", () => {
      state.selectedAccountIds.clear();
      saveAccountSelection(); renderAccountsTable(); renderOverviewAccounts(); updateAccSelectionMeta();
    });
    if ($("btnMoreSettings")) $("btnMoreSettings").addEventListener("click", openMoreSettingsModal);
    if ($("btnOpenAdvanced")) $("btnOpenAdvanced").addEventListener("click", () => openSettingsModal("window"));
    if ($("btnOpenLicense")) $("btnOpenLicense").addEventListener("click", () => openSettingsModal("license"));
    if ($("btnLogout")) $("btnLogout").addEventListener("click", async () => {
      if (!confirm("退出当前授权并清除本机授权文件？")) return;
      try {
        const res = await api("/api/license/logout", { method: "POST", body: "{}" });
        if (res.license) state.license = res.license;
        renderLicenseUI();
        toast(res.message || "已退出授权", "ok");
      } catch (e) { toast("退出失败: " + e.message, "error", 4500); }
    });
    // 更多设置弹窗（原版 9 标签）
    if ($("moreTabs")) $("moreTabs").addEventListener("click", onMoreClick);
    if ($("morePanel")) {
      $("morePanel").addEventListener("click", onMoreClick);
      $("morePanel").addEventListener("change", onMoreChange);
      $("morePanel").addEventListener("input", onMoreInput);
    }
    if ($("btnCloseMoreSettings")) $("btnCloseMoreSettings").addEventListener("click", closeMoreSettingsModal);
    if ($("btnMoreCloseFoot")) $("btnMoreCloseFoot").addEventListener("click", closeMoreSettingsModal);
    if ($("moreSettingsModal")) $("moreSettingsModal").addEventListener("click", (e) => {
      if (e.target === $("moreSettingsModal")) closeMoreSettingsModal();
    });
    if ($("btnOpenAuction")) $("btnOpenAuction").addEventListener("click", openAuctionModal);
    if ($("btnLogDockHistory")) $("btnLogDockHistory").addEventListener("click", () => openDrawer("history"));
    if ($("btnLogDir")) $("btnLogDir").addEventListener("click", () => {
      openDrawer("history");
    });
    // 抽屉
    if ($("btnCloseDrawer")) $("btnCloseDrawer").addEventListener("click", closeDrawer);
    if ($("drawerTabs")) $("drawerTabs").addEventListener("click", (e) => {
      const b = e.target.closest ? e.target.closest("[data-drawer-tab]") : null;
      if (b) setDrawerTab(b.dataset.drawerTab);
    });
    if ($("drawerOverlay")) $("drawerOverlay").addEventListener("click", (e) => {
      if (e.target === $("drawerOverlay")) closeDrawer();
    });
    // 设置弹窗
    if ($("settingsTabs")) $("settingsTabs").addEventListener("click", (e) => {
      const b = e.target.closest ? e.target.closest("[data-sp-tab]") : null;
      if (b) setSpTab(b.dataset.spTab);
    });
    if ($("btnCloseSettings")) $("btnCloseSettings").addEventListener("click", () => closeSettingsModal(true));
    if ($("btnSpCancel")) $("btnSpCancel").addEventListener("click", () => closeSettingsModal(true));
    if ($("btnSpSave")) $("btnSpSave").addEventListener("click", saveSpTab);
    if ($("btnSpReset")) $("btnSpReset").addEventListener("click", resetSpTab);
    if ($("settingsModal")) $("settingsModal").addEventListener("click", (e) => {
      if (e.target === $("settingsModal")) closeSettingsModal(true);
    });
    // 授权：顶部徽标/横幅入口 + 「授权」标签页操作
    if ($("licenseBadge")) $("licenseBadge").addEventListener("click", () => openSettingsModal("license"));
    if ($("btnLicRefresh")) $("btnLicRefresh").addEventListener("click", () => loadLicenseStatus(true));
    if ($("btnLicCopy")) $("btnLicCopy").addEventListener("click", () => {
      const mc = (state.license && state.license.machine_code) || "";
      licenseCopyText(mc, "机器码已复制");
    });
    if ($("btnLicClear")) $("btnLicClear").addEventListener("click", () => {
      if ($("licenseCodeInput")) $("licenseCodeInput").value = "";
      updateLicCodeCount();
      hideLicMsg();
    });
    if ($("btnLicActivate")) $("btnLicActivate").addEventListener("click", handleLicenseActivate);
    if ($("licenseCodeInput")) {
      const input = $("licenseCodeInput");
      input.addEventListener("input", () => { updateLicCodeCount(); });
      input.addEventListener("blur", () => {
        const formatted = licenseFormatCode(input.value);
        if (formatted && formatted !== input.value) input.value = formatted;
        updateLicCodeCount();
      });
      input.addEventListener("paste", (e) => {
        const cd = e.clipboardData || window.clipboardData;
        if (!cd) return;
        const text = cd.getData("text/plain") || cd.getData("text");
        if (!text || !text.trim()) return;
        e.preventDefault();
        input.value = licenseFormatCode(text);
        updateLicCodeCount();
        hideLicMsg();
      });
    }
    // 拍卖控制台小窗
    if ($("btnCloseAuctionModal")) $("btnCloseAuctionModal").addEventListener("click", closeAuctionModal);
    if ($("auctionConsoleModal")) $("auctionConsoleModal").addEventListener("click", (e) => {
      if (e.target === $("auctionConsoleModal")) closeAuctionModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if ($("moreSettingsModal") && !$("moreSettingsModal").classList.contains("hidden")) closeMoreSettingsModal();
      else if ($("settingsModal") && !$("settingsModal").classList.contains("hidden")) closeSettingsModal(true);
      else if ($("auctionConsoleModal") && !$("auctionConsoleModal").classList.contains("hidden")) closeAuctionModal();
      else if ($("drawerOverlay") && !$("drawerOverlay").classList.contains("hidden")) closeDrawer();
    });
  }

  function wireEvents() {
    wireShellEvents();
    $("btnDryRun").addEventListener("click", () => runAccounts("dry_run", { switchToParallel: false }));
    $("btnRealRun").addEventListener("click", () => runAccounts("real", { switchToParallel: false }));
    $("btnGoAccounts").addEventListener("click", () => { if (window.setGuiView) window.setGuiView("accounts"); });
    $("btnImportLegacyOverview").addEventListener("click", importLegacyLinks);
    $("btnOverviewSelectAll").addEventListener("click", () => {
      state.selectedAccountIds = new Set(state.accounts.filter((a) => a.enabled).map((a) => a.id));
      saveAccountSelection();
      renderAccountsTable();
      renderOverviewAccounts();
      updateAccSelectionMeta();
      toast("已选择全部启用账号", "ok");
    });

    // 账号管理页
    $("btnAccAdd").addEventListener("click", () => openAccountEdit(null));
    $("btnAccBatch").addEventListener("click", openBatchModal);
    $("btnAccImport").addEventListener("click", importLegacyLinks);
    $("btnAccGroups").addEventListener("click", openGroupModal);
    $("btnAccExport").addEventListener("click", () => toast("已导出账号清单（不含链接明文）", "ok"));
    $("accGroupFilter").addEventListener("change", (e) => {
      state.accFilterGroup = e.target.value || "all";
      renderAccountsTable();
      renderOverviewAccounts();
      updateAccSelectionMeta();
    });
    $("accEnabledFilter").addEventListener("change", (e) => {
      state.accFilterEnabled = e.target.value || "";
      renderAccountsTable();
    });
    $("accSearch").addEventListener("input", (e) => {
      state.accQuery = e.target.value || "";
      renderAccountsTable();
    });
    $("btnAccSelectVisible").addEventListener("click", () => {
      for (const a of visibleAccounts()) state.selectedAccountIds.add(a.id);
      saveAccountSelection();
      renderAccountsTable();
      renderOverviewAccounts();
      updateAccSelectionMeta();
      toast("已全选当前分组显示的账号", "ok");
    });
    $("btnAccSelectNone").addEventListener("click", () => {
      state.selectedAccountIds.clear();
      saveAccountSelection();
      renderAccountsTable();
      renderOverviewAccounts();
      updateAccSelectionMeta();
    });
    $("btnAccEnable").addEventListener("click", async () => {
      const ids = Array.from(state.selectedAccountIds);
      if (!ids.length) return;
      try {
        const r = await api("/api/accounts/set-enabled", { method: "POST", body: JSON.stringify({ ids, enabled: true }) });
        await loadAccounts();
        toast(`已启用 ${r.updated} 个账号`, "ok");
      } catch (e) { toast("启用失败: " + e.message, "error", 4500); }
    });
    $("btnAccDisable").addEventListener("click", async () => {
      const ids = Array.from(state.selectedAccountIds);
      if (!ids.length) return;
      try {
        const r = await api("/api/accounts/set-enabled", { method: "POST", body: JSON.stringify({ ids, enabled: false }) });
        await loadAccounts();
        toast(`已停用 ${r.updated} 个账号`, "ok");
      } catch (e) { toast("停用失败: " + e.message, "error", 4500); }
    });
    $("btnAccDelete").addEventListener("click", async () => {
      const ids = Array.from(state.selectedAccountIds);
      if (!ids.length) return;
      if (!confirm(`确认删除选中的 ${ids.length} 个账号？链接密文将一并移除，不可恢复。`)) return;
      try {
        const r = await api("/api/accounts/delete-batch", { method: "POST", body: JSON.stringify({ ids }) });
        for (const id of ids) state.selectedAccountIds.delete(id);
        saveAccountSelection();
        await loadAccounts();
        toast(`已删除 ${r.deleted} 个账号`, "ok");
      } catch (e) { toast("删除失败: " + e.message, "error", 4500); }
    });
    $("accEditCancel").addEventListener("click", () => $("accEditModal").classList.add("hidden"));
    $("accEditSave").addEventListener("click", saveAccountEdit);
    $("accBatchCancel").addEventListener("click", () => $("accBatchModal").classList.add("hidden"));
    $("accBatchImport").addEventListener("click", importBatchAccounts);
    $("accGroupClose").addEventListener("click", () => $("accGroupModal").classList.add("hidden"));
    $("accAddGroup").addEventListener("click", addGroupFromModal);
    $("btnAccRunSelected").addEventListener("click", () => runAccounts("real", { switchToParallel: true }));
    $("btnAccDrySelected").addEventListener("click", () => runAccounts("dry_run", { switchToParallel: true }));
    $("btnAccRunGroup").addEventListener("click", () => runGroup("real", selectedGroupName(), true));

    // 并行运行页
    $("btnParGoAccounts").addEventListener("click", () => { if (window.setGuiView) window.setGuiView("accounts"); });
    $("btnParRunSelected").addEventListener("click", () => runAccounts("real", { switchToParallel: true }));
    $("btnParRunGroup").addEventListener("click", () => runGroup("real", selectedGroupName(), true));
    $("btnParDryRun").addEventListener("click", () => runAccounts("dry_run", { switchToParallel: true }));
    $("btnParPauseAll").addEventListener("click", () => jobAction("pause", "已请求全部暂停：各账号在步骤边界进入接管等待"));
    $("btnParResumeAll").addEventListener("click", () => jobAction("resume", "已请求全部继续：各账号从下一步重新读取状态"));
    $("btnParStopAll").addEventListener("click", () => jobAction("stop", "已请求全部停止"));
    $("btnParCloseAll").addEventListener("click", () => jobAction("close_browser", "已请求全部关闭账号窗口"));
    $("btnParRefreshDetail").addEventListener("click", async () => {
      if (!state.parDetailAccountId) { toast("请先点击账号卡片选择账号", "error"); return; }
      state.parDetailNextSeq = 0;
      const log = $("parDetailLog"); if (log) log.textContent = "";
      const steps = $("parDetailSteps"); if (steps) steps.textContent = "";
      await pollParallelDetail();
    });
    for (const id of ["btnParExport", "btnParExportCsv"]) {
      $(id).addEventListener("click", (e) => {
        if ($(id).getAttribute("aria-disabled") === "true") e.preventDefault();
      });
    }
    // 窗口布局
    for (const id of ["wlWidth", "wlHeight", "wlScale", "wlGap", "wlMargin", "wlColumns", "wlRemember"]) {
      const el = $(id);
      if (el) el.addEventListener("change", () => {
        updateWlEffective();
        if (state.wlPreviewTimer) clearTimeout(state.wlPreviewTimer);
        state.wlPreviewTimer = setTimeout(refreshWindowLayoutPreview, 250);
      });
    }
    $("wlDirection").addEventListener("change", () => {
      if (state.wlPreviewTimer) clearTimeout(state.wlPreviewTimer);
      state.wlPreviewTimer = setTimeout(refreshWindowLayoutPreview, 250);
    });
    $("btnSaveWindowLayout").addEventListener("click", () => saveWindowLayout());
    $("btnApplyWindowLayout").addEventListener("click", () => applyWindowLayout(false));
    $("btnRetileWindows").addEventListener("click", () => applyWindowLayout(true));
    if ($("btnParRetile")) $("btnParRetile").addEventListener("click", () => applyWindowLayout(true));
    // 游戏画面·纯净模式
    $("btnSaveGameView").addEventListener("click", saveGameView);
    $("btnQuickHideFloating").addEventListener("click", quickHideFloating);
    $("gvPureMode").addEventListener("change", () => {
      const on = $("gvPureMode").checked;
      const pill = $("gvPill");
      if (pill) { pill.textContent = on ? "纯净模式开启" : "纯净模式关闭（排查）"; pill.className = "badge " + (on ? "badge-ok" : "badge-muted"); }
    });
    // 更多设置（原版 9 品类）：列表事件统一在 wireShellEvents 注册，避免重复触发
    if ($("btnSaveMore")) $("btnSaveMore").addEventListener("click", saveMoreSettings);
    if ($("btnResetMore")) $("btnResetMore").addEventListener("click", resetMoreTab);
    // 拍卖许可（威望）
    $("aucEnabled").addEventListener("change", async () => {
      const want = $("aucEnabled").checked;
      if (want && !(state.auctionPermit && state.auctionPermit.risk_ack)) {
        const ok = await askAuctionRiskConfirm();
        if (!ok) { $("aucEnabled").checked = false; return; }
        await saveAuctionPermit({ enabled: true, risk_ack: true });
      } else {
        await saveAuctionPermit({ enabled: want });
      }
    });
    $("btnSaveAuctionPermit").addEventListener("click", async () => {
      const want = $("aucEnabled").checked;
      if (want && !(state.auctionPermit && state.auctionPermit.risk_ack)) {
        const ok = await askAuctionRiskConfirm();
        if (!ok) { $("aucEnabled").checked = false; return; }
        await saveAuctionPermit({ enabled: true, risk_ack: true });
      } else {
        await saveAuctionPermit({ enabled: want });
      }
    });
    $("btnResetAuctionPermit").addEventListener("click", async () => {
      if (!confirm("恢复默认（全关）？将关闭拍卖许可并清空道具规则/上限（保留今日拍卖威望账本）。")) return;
      try {
        const data = await api("/api/auction-permit/reset", { method: "POST", body: "{}" });
        state.auctionPermit = data.config;
        state.auctionPlan = data.plan;
        state.auctionCalibration = data.calibration || state.auctionCalibration;
        state.auctionCatalog = data.catalog || state.auctionCatalog;
        state.auctionRealData = data.real_data || state.auctionRealData;
        state.auctionItemsDraft = [];
        renderAuctionPermitCard();
        renderSteps();
        const saved = $("aucSaved");
        if (saved) saved.textContent = "已恢复默认（全关）";
        toast("已恢复默认：拍卖许可全关、道具与上限清零", "ok");
      } catch (e) { toast("恢复默认失败: " + e.message, "error", 5000); }
    });
    $("btnAucAddItem").addEventListener("click", () => {
      if (!state.auctionItemsDraft) state.auctionItemsDraft = [];
      state.auctionItemsDraft.push({ tier_id: "", item_id: "", name: "", category: "未分类", enabled: true,
        max_unit_price: aucIntField("aucMaxUnit", 0), priority: state.auctionItemsDraft.length + 1 });
      renderAuctionItemsTable();
    });
    if ($("aucAuctionTime")) $("aucAuctionTime").addEventListener("input", updateAuctionPlanPreview);
    if ($("aucStartEarly")) $("aucStartEarly").addEventListener("input", updateAuctionPlanPreview);
    $("btnAucRefreshCatalog").addEventListener("click", refreshAuctionCatalog);
    // 拍卖控制台
    if ($("btnAucConsolePreheat")) $("btnAucConsolePreheat").addEventListener("click", () => aucConsoleAction("preheat"));
    if ($("btnAucConsoleStart")) $("btnAucConsoleStart").addEventListener("click", () => aucConsoleAction("start"));
    if ($("btnAucConsoleStopAll")) $("btnAucConsoleStopAll").addEventListener("click", () => aucConsoleAction("stop-all"));
    if ($("btnAucConsoleReset")) $("btnAucConsoleReset").addEventListener("click", () => aucConsoleAction("reset"));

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
    $("btnClearLogView").addEventListener("click", () => { $("logView").textContent = ""; updateLogDockMeta(); });
    $("optShowWindow").addEventListener("change", () => syncShowWindow(false));
    $("parShowWindow").addEventListener("change", () => syncShowWindow(true));
    for (const id of ["optConcurrencyOv", "optConcurrency", "parConcurrency"]) {
      const el = $(id);
      if (el) el.addEventListener("change", () => updatedConcurrencyFrom(el));
    }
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
      MODE_TABLE = Object.assign({}, boot.mode_text || { dry_run: "演练", real: "运行" });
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
          if (o.concurrency !== undefined) state.concurrency = clampConcurrency(o.concurrency);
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
      if ($("refKernelSelect")) $("refKernelSelect").value = sel.value || "";
      updateKernelDisplay();

      state.spending = boot.spending_config || null;
      state.spendingPlan = boot.spending_plan || null;
      renderSpendingCard();
      state.windowLayout = boot.window_layout_config || null;
      state.windowLayoutPreview = boot.window_layout_preview || null;
      state.auctionPermit = boot.auction_permit_config || null;
      state.auctionPlan = boot.auction_permit_plan || null;
      state.auctionCalibration = boot.auction_permit_calibration || null;
      state.auctionCatalog = boot.auction_permit_catalog || null;
      state.auctionRealData = boot.auction_real_data || null;
      state.auctionConsole = boot.auction_console || null;
      state.auctionItemsDraft = normalizeDraftItems(state.auctionPermit || {});
      state.gameView = boot.game_view_config || { pure_mode: true };
      state.license = boot.license || null;
      renderLicenseUI();
      updateLicCodeCount();
      renderWindowLayoutCard();
      renderAuctionPermitCard();
      renderAuctionConsole(state.auctionConsole);
      renderGameViewCard();
      loadMoreSettings(boot.more_settings || null);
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
      const origTasks = Array.isArray(boot.original_tasks) ? boot.original_tasks : [];
      const savedTasks = (layout && layout.checkedTasks && typeof layout.checkedTasks === "object") ? layout.checkedTasks : null;
      state.originalHubTasks = Array.isArray(boot.original_hub_tasks) ? boot.original_hub_tasks : [];
      state.originalTasks = origTasks.map((t) => {
        const has = savedTasks && Object.prototype.hasOwnProperty.call(savedTasks, t.key);
        return Object.assign({}, t, {
          steps: Array.isArray(t.steps) ? t.steps.slice() : [],
          checked: has ? !!savedTasks[t.key] : !!t.default_checked,
        });
      });
      if (state.originalTasks.length) {
        const hasSavedSteps = !!(layout && layout.checked && typeof layout.checked === "object");
        if (!hasSavedSteps) {
          applyOriginalTasksToSteps();
          saveLayout();
        }
      }
      state.concurrency = clampConcurrency(state.concurrency || 2);
      syncConcurrencyUI();
      $("parShowWindow").checked = $("optShowWindow").checked;
      renderSteps();
      renderStepsCount();
      renderStatusPreview();
      await loadAccounts();
      renderTaskConfig(boot.task_config);
      if (boot.more_settings && boot.more_settings.config && !state.moreConfig) {
        state.moreConfig = JSON.parse(JSON.stringify(boot.more_settings.config));
        state.moreSchema = boot.more_settings.schema || [];
      }
      renderSchedule(boot.schedule || boot.scheduler);
      state.gameSpeed = Number(boot.game_speed || 1) || 1;
      if ($("speedInput")) $("speedInput").value = String(state.gameSpeed);
      renderSpeedStatus(state.gameSpeed);
      await loadHistory();
      renderTopAccountPicker();
      initWindowGrid();
      renderTaskSideList();
      renderWindowList(state.job);
      updateKernelDisplay();
      window.setGuiView = (v) => {
        if (v === "accounts") openDrawer("accounts");
        else if (v === "parallel") openDrawer("parallel");
        else if (v === "history") openDrawer("history");
        else if (v === "auction") openAuctionModal();
        else if (v === "settings") openMoreSettingsModal();
        else { closeDrawer(); closeSettingsModal(false); closeAuctionModal(); window.scrollTo(0, 0); }
      };
      document.title = "小璃日常 v" + (boot.version || "2.10.0");
      window.onGuiViewChange = (v) => {
        if (v === "accounts") loadAccounts();
        else if (v === "auction") loadAuctionConsole();
      };
      const hash = String(window.__slimHash || location.hash || "");
      if (hash === "#settings") openMoreSettingsModal();
      else if (hash === "#license") openSettingsModal("license");
      else if (hash === "#auction") openAuctionModal();
      else if (hash === "#accounts") openDrawer("accounts");
      else if (hash === "#history") openDrawer("history");

      if (!state.license) loadLicenseStatus(false);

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
