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
  };

  const STATUS_TEXT = {
    queued: "排队中",
    running: "运行中",
    done: "已完成",
    failed: "运行异常",
    stopped: "已停止",
  };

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
    try { data = await resp.json(); } catch (e) { data = { ok: false, error: `HTTP ${resp.status}` }; }
    if (!resp.ok || data.ok === false) {
      throw new Error((data && data.error) || `HTTP ${resp.status}`);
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

  function saveOpts() {
    try {
      localStorage.setItem(OPTS_KEY, JSON.stringify({
        headless: $("optHeadless").checked,
        channel: $("optChannel").value || "",
        account_switch: $("optSwitch").checked,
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
      idx.textContent = a.label || `account_${String(a.index).padStart(2, "0")}`;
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

  function renderStepsCount() {
    const n = state.steps.filter((s) => s.checked).length;
    $("stepsCount").textContent = `已勾选 ${n} / ${state.steps.length} 步`;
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
    state.steps.forEach((s, i) => {
      const li = document.createElement("li");
      li.className = "step-item" + (s.checked ? "" : " unchecked");
      li.draggable = true;
      li.dataset.index = String(i);

      const handle = document.createElement("span");
      handle.className = "handle";
      handle.textContent = "⋮⋮";
      handle.title = "拖拽排序";

      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = !!s.checked;
      cb.setAttribute("aria-label", `勾选步骤 ${s.id}`);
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
      id.textContent = s.id;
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
        t.textContent = "gated";
        title.appendChild(t);
      }
      const label = document.createElement("span");
      label.className = "step-label";
      label.textContent = s.label || "";
      label.title = s.label || "";
      main.append(title, label);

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
  }

  // ── 逐步状态 ──
  function makeStatusRow(index, st) {
    const row = document.createElement("div");
    row.className = "st-row" + (st.status === "running" ? " running" : "");
    const idx = document.createElement("span");
    idx.className = "st-idx";
    idx.textContent = `${index + 1}`;
    const id = document.createElement("span");
    id.className = "st-id";
    id.textContent = st.id;
    id.title = st.label || st.id;
    const acc = document.createElement("span");
    acc.className = "st-acc";
    acc.textContent = st.account || "-";
    const badge = document.createElement("span");
    badge.className = "badge badge-" + statusKind(st.status);
    badge.textContent = st.status === "running" ? "执行中" : (st.status || "pending");
    const elapsed = document.createElement("span");
    elapsed.className = "st-elapsed";
    elapsed.textContent = (st.elapsed_s === null || st.elapsed_s === undefined) ? "-" : `${st.elapsed_s}s`;
    const reason = document.createElement("span");
    reason.className = "st-reason";
    reason.textContent = st.reason || "";
    reason.title = st.reason || "";
    row.append(idx, id, acc, badge, elapsed, reason);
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
        reason: s.gated ? "gated（未解锁时仅记 gated 跳过）" : "待运行",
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
    $("statusSummaryMeta").textContent = `${STATUS_TEXT[job.status] || job.status} · 已处理 ${done}/${steps.length} · 失败 ${failed}`;
    let activeAssigned = false;
    steps.forEach((st, i) => {
      let view = st;
      if (job.running && st.status === "pending" && !activeAssigned) {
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
    $("summaryMode").textContent = job.mode === "dry_run" ? "Dry-run 预览" : "真实运行";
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
      p.textContent = `失败步骤：${s.failed_ids.join(", ")}`;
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
        chip.append(`${k} `, b);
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
          a.label || "-",
          a.ok ? "通过" : "失败",
          `${a.steps_ok ?? 0}/${a.steps_total ?? 0}`,
          String(a.steps_failed ?? 0),
          String(a.steps_already_done ?? 0),
          `${Number(a.elapsed_s ?? 0).toFixed(1)}s`,
          (a.failed_ids || []).join(", ") || "-",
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
        : (job.mode === "dry_run" ? "dry-run 不启动浏览器，因此没有截图。" : "本次运行暂无步骤截图。");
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
      step.textContent = it.account ? `${it.account}/${it.step}` : (it.step || "root");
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
    $("lightboxCap").textContent = `${it.account ? it.account + " / " : ""}${it.step || "root"} / ${it.name}`;
    $("lightbox").classList.remove("hidden");
  }

  // ── 任务渲染与轮询 ──
  function appendLogs(logs) {
    if (!logs || !logs.length) return;
    const view = $("logView");
    const frag = document.createDocumentFragment();
    for (const item of logs) {
      const t = typeof item.t === "number" ? item.t.toFixed(1).padStart(7, " ") : "      -";
      frag.appendChild(document.createTextNode(`${t}s  ${item.line}\n`));
    }
    view.appendChild(frag);
    if ($("autoScroll").checked) view.scrollTop = view.scrollHeight;
  }

  function renderJob(job) {
    if (!job) return;
    const running = !!job.running;
    const modeBadge = $("jobModeBadge");
    modeBadge.textContent = (job.mode === "dry_run" ? "Dry-run" : "真实运行") + " · " + (STATUS_TEXT[job.status] || job.status);
    modeBadge.className = "badge " + (
      job.status === "failed" ? "badge-bad" :
      job.status === "stopped" ? "badge-warn" :
      running ? "badge-run" :
      job.status === "done" ? "badge-ok" : "badge-muted"
    );
    $("jobId").textContent = job.id;
    $("jobStatus").textContent = STATUS_TEXT[job.status] || job.status;
    $("jobElapsed").textContent = `${Number(job.elapsed_s || 0).toFixed(1)}s`;
    $("jobOutDir").textContent = job.out_dir_rel || job.out_dir || "-";
    $("btnDryRun").disabled = running;
    $("btnRealRun").disabled = running;
    $("btnStop").disabled = !running;
    $("btnStop").textContent = job.stop_requested ? "停止中..." : "停止";

    const steps = job.steps || [];
    const done = steps.filter((s) => s.status && s.status !== "pending").length;
    const failed = steps.filter((s) => s.ok === false).length;
    const bar = $("progressBar");
    const pct = steps.length ? Math.round((done / steps.length) * 100) : 0;
    bar.style.width = pct + "%";
    bar.className = "progress-bar" + (!running && job.status === "done" && failed === 0 ? " done" : (!running && failed > 0 ? " failed" : ""));

    renderStepsStatus(job);
    renderSummary(job);
    renderShots(job);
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
      renderJob(job);
      if (job.running) {
        state.pollTimer = setTimeout(pollJob, 700);
      } else {
        state.pollTimer = null;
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

  async function startRun(mode) {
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
      headless: $("optHeadless").checked,
      channel: $("optChannel").value || "",
      account_switch: $("optSwitch").checked,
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
      toast(mode === "dry_run" ? "已启动 Dry-run 预览" : "已启动真实运行", "ok");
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
    $("btnRealRun").addEventListener("click", () => {
      if (!confirm("确认开始真实运行？将读取已保存的 链接.txt，在游戏中按勾选步骤执行（固定不点钻石/付费/购买/复活）。")) return;
      startRun("real");
    });
    $("btnStop").addEventListener("click", stopRun);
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
    $("optHeadless").addEventListener("change", saveOpts);
    $("optSwitch").addEventListener("change", saveOpts);
    $("optChannel").addEventListener("change", saveOpts);
    $("lightbox").addEventListener("click", () => $("lightbox").classList.add("hidden"));
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") $("lightbox").classList.add("hidden");
    });
  }

  async function init() {
    wireEvents();
    try {
      const boot = await api("/api/bootstrap");
      state.boot = boot;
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
      try {
        const o = JSON.parse(localStorage.getItem(OPTS_KEY) || "null");
        if (o) {
          $("optHeadless").checked = o.headless !== false;
          $("optSwitch").checked = o.account_switch !== false;
          if (o.channel !== undefined) sel.value = o.channel || "";
          if (sel.value !== (o.channel || "")) sel.value = "";
        }
      } catch (e) { /* ignore */ }

      const layout = loadLayout();
      const checkedMap = (layout && layout.checked) || {};
      let ordered = boot.steps.slice();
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
      state.steps = ordered.map((s) => Object.assign({}, s, { checked: checkedMap[s.id] !== false }));
      renderSteps();
      renderStepsCount();
      renderStatusPreview();
      applyLinks(boot.links);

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
