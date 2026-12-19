/* 四个原版独立窗口：上号器 / 同步器 / 物品统计 / 小璃抽奖（入口挂主窗口） */
(function () {
  "use strict";
  const $ = (id, root) => (root || document).getElementById(id);
  const esc = (s) => String(s === null || s === undefined ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  const H = esc;

  function fwToast(msg, type) {
    let box = document.getElementById("fwToastBox");
    if (!box) {
      box = document.createElement("div");
      box.id = "fwToastBox";
      box.style.cssText = "position:fixed;left:50%;bottom:26px;transform:translateX(-50%);z-index:10200;display:flex;flex-direction:column;gap:6px;align-items:center;pointer-events:none";
      document.body.appendChild(box);
    }
    const d = document.createElement("div");
    d.textContent = String(msg);
    const bg = type === "error" ? "#E67878" : (type === "ok" ? "#5EC28A" : "#4A4866");
    d.style.cssText = "background:" + bg + ";color:#fff;padding:8px 16px;border-radius:9px;font-size:12px;font-family:'Microsoft YaHei UI',sans-serif;box-shadow:0 6px 20px rgba(46,44,69,.28);max-width:70vw";
    box.appendChild(d);
    setTimeout(() => { try { box.removeChild(d); } catch (e) {} }, 3200);
  }

  async function apiGet(url, silent) {
    try {
      const r = await fetch(url, { cache: "no-store" });
      const d = await r.json().catch(() => ({ ok: false, error: "HTTP " + r.status }));
      if (!r.ok && d.ok !== false) d.ok = false;
      if (!silent && d && d.ok === false && d.error) fwToast(d.error, "error");
      return d;
    } catch (e) {
      if (!silent) fwToast("请求失败: " + e.message, "error");
      return { ok: false, error: String(e && e.message || e) };
    }
  }
  async function apiPost(url, body, silent) {
    try {
      const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
      const d = await r.json().catch(() => ({ ok: false, error: "HTTP " + r.status }));
      if (!r.ok && d.ok !== false) d.ok = false;
      if (!silent && d && d.ok === false && d.error) fwToast(d.error, "error");
      return d;
    } catch (e) {
      if (!silent) fwToast("请求失败: " + e.message, "error");
      return { ok: false, error: String(e && e.message || e) };
    }
  }
  function copyText(t) {
    const s = String(t === null || t === undefined ? "" : t);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(s).then(() => fwToast("已复制", "ok")).catch(() => fallbackCopy(s));
    } else fallbackCopy(s);
  }
  function fallbackCopy(s) {
    const ta = document.createElement("textarea");
    ta.value = s; ta.style.cssText = "position:fixed;left:-9999px;top:0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); fwToast("已复制", "ok"); } catch (e) { fwToast("复制失败", "error"); }
    document.body.removeChild(ta);
  }
  function showCtx(x, y, items) {
    document.querySelectorAll(".fw-ctx").forEach((n) => n.remove());
    const m = document.createElement("div");
    m.className = "fw-ctx";
    m.style.left = Math.min(x, window.innerWidth - 180) + "px";
    m.style.top = Math.min(y, window.innerHeight - items.length * 32 - 16) + "px";
    items.forEach((it) => {
      const d = document.createElement("div");
      d.textContent = it.label;
      d.addEventListener("click", (ev) => { ev.stopPropagation(); m.remove(); it.fn && it.fn(); });
      m.appendChild(d);
    });
    document.body.appendChild(m);
    const hide = (ev) => { if (!m.contains(ev.target)) { m.remove(); document.removeEventListener("mousedown", hide); } };
    setTimeout(() => document.addEventListener("mousedown", hide), 0);
  }

  // ── modal host ──
  const wins = {};
  function createModal(name, title, cls, sub) {
    closeWindow(name);
    const ov = document.createElement("div");
    ov.className = "fw-overlay";
    ov.dataset.fw = name;
    ov.innerHTML = `<div class="fw-window ${cls}">
      <div class="fw-titlebar"><span>${H(title)}</span>${sub ? `<span class="fw-tb-sub">${H(sub)}</span>` : ""}
        <span class="fw-spacer"></span><button class="fw-close" type="button">关闭 ✕</button></div>
      <div class="fw-body"></div></div>`;
    document.body.appendChild(ov);
    const rec = { ov, win: ov.querySelector(".fw-window"), body: ov.querySelector(".fw-body"), timer: null, timers: [], onClose: [] };
    ov.querySelector(".fw-close").addEventListener("click", () => closeWindow(name));
    wins[name] = rec;
    return rec;
  }
  function closeWindow(name) {
    const r = wins[name];
    if (!r) return;
    if (r.timer) clearInterval(r.timer);
    (r.timers || []).forEach((t) => clearInterval(t));
    (r.onClose || []).forEach((fn) => { try { fn(); } catch (e) {} });
    r.ov.remove();
    delete wins[name];
  }
  function fwDialog(title, bodyHtml, onOk, okLabel) {
    const d = document.createElement("div");
    d.className = "fw-dlg";
    d.innerHTML = `<div class="fw-dlg-box"><div class="fw-titlebar"><span>${H(title)}</span><span class="fw-spacer"></span><button class="fw-close" type="button">关闭 ✕</button></div>
      <div class="fw-dlg-body">${bodyHtml}</div>
      <div class="fw-dlg-foot"><button class="fw-btn" type="button" data-cancel>取消</button><button class="fw-btn primary" type="button" data-ok>${H(okLabel || "确定")}</button></div></div>`;
    document.body.appendChild(d);
    const close = () => d.remove();
    d.querySelector(".fw-close").onclick = close;
    d.querySelector("[data-cancel]").onclick = close;
    d.querySelectorAll("input").forEach((inp) => inp.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); d.querySelector("[data-ok]").click(); }
    }));
    d.querySelector("[data-ok]").onclick = async () => {
      try { const r = await onOk(d, close); if (r !== false) close(); } catch (e) { fwToast(String(e.message || e), "error"); }
    };
    return d;
  }
  function openAuthDialog(auth, after) {
    const st = auth || {};
    fwDialog("登录/验证（授权）",
      `<div class="fw-muted">当前状态：${H(st.label || st.status_label || st.status || "未知")}</div>
       <div class="fw-muted">本地授权通过现有 /api/license 接口验证；未激活时上号器/抽奖窗口仍可查看数据，但不会绕过授权。</div>
       <input id="fwAuthCode" class="fw-input" placeholder="输入授权码" style="width:100%">
       <div id="fwAuthMsg" class="fw-muted"></div>`,
      async (d) => {
        const code = d.querySelector("#fwAuthCode").value.trim();
        if (!code) { d.querySelector("#fwAuthMsg").textContent = "请输入授权码"; return false; }
        const r = await apiPost("/api/license/activate", { code }, true);
        d.querySelector("#fwAuthMsg").textContent = r.message || r.error || (r.ok ? "验证成功" : "验证失败");
        if (r.ok) { fwToast("授权已验证", "ok"); setTimeout(() => { document.querySelectorAll(".fw-dlg").forEach((x) => x.remove()); after && after(); }, 500); return true; }
        return false;
      }, "激活");
  }
  function showVerifyNote(root, texts) {
    if (!texts || !texts.length) return;
    const box = document.createElement("div");
    box.className = "fw-notice";
    box.innerHTML = `<span>📢</span><span>${texts.map(H).join("；")}</span>`;
    root.appendChild(box);
  }

  // ═══════════════════════════ 1. 上号器 ═══════════════════════════
  function openLogin() {
    const rec = createModal("login", "斗罗大陆H5上号器", "fw-login-win", "V1.2.2 (服务器版)");
    let st = null, selected = new Set(), resultSel = new Set(), showPwd = false, proxyDirty = false;
    let curPlatform = "", curGroup = "", logOpen = true, searchQ = "", pendingPlatformFill = false;
    rec.body.innerHTML = `<div class="fw-muted">加载中...</div>`;

    function renderShell() {
      const p = st;
      rec.body.innerHTML = `
      <div class="fw-row" style="align-items:center">
        <span class="fw-title">斗罗大陆H5上号器</span>
        <span class="fw-spacer"></span>
        <span class="fw-label">平台：</span>
        <select id="lmPlatform" class="fw-select" style="width:240px">${p.platforms.map((n) => `<option value="${H(n)}">${H(n)}</option>`).join("")}</select>
        <button id="lmDetectPlat" class="fw-btn mini" title="粘贴登录链接/直连链接/gid pid 自动识别平台">识别平台</button>
        <button id="lmAuthBtn" class="fw-hintTag" style="border:none;cursor:pointer">${H((p.auth && (p.auth.label || p.auth.status)) || "授权状态未知")}</button>
      </div>
      <div id="lmNoticeWrap"></div>
      <div class="fw-split fw-login-split fw-flex-1">
        <div class="fw-col">
          <div class="fw-card fw-col fw-grow">
            <div class="fw-row"><span class="fw-section">分组</span><span class="fw-muted">（普通账号）</span></div>
            <div class="fw-row" style="gap:6px">
              <button id="lmGrpNew" class="fw-btn mini" style="flex:1">新建</button>
              <button id="lmGrpRen" class="fw-btn mini" style="flex:1">重命名</button>
              <button id="lmGrpDel" class="fw-btn mini" style="flex:1">删除</button>
            </div>
            <div id="lmGroups" class="fw-list"></div>
            <div class="fw-muted">双击分组可重命名</div>
          </div>
        </div>
        <div class="fw-col">
          <div class="fw-card fw-col fw-grow">
            <div class="fw-row">
              <span class="fw-section">账号列表</span>
              <span class="fw-hintTag">双击底部空行可快速添加</span>
              <span class="fw-spacer"></span>
              <label class="fw-chk"><input type="checkbox" id="lmShowPwd"> 显示密码</label>
              <input id="lmSearch" class="fw-input" placeholder="搜索账号/备注" style="width:110px">
              <button id="lmImport" class="fw-btn">导入</button>
              <button id="lmDelSel" class="fw-btn">删除选中</button>
              <button id="lmAllInv" class="fw-btn">全选/反选</button>
            </div>
            <div class="fw-table-wrap"><table class="fw-table">
              <thead><tr><th style="width:44px">序号</th><th style="width:36px">勾选</th><th>账号</th><th>密码</th><th>小号</th><th>小号ID</th><th>备注</th><th>状态</th></tr></thead>
              <tbody id="lmAccBody"></tbody></table></div>
          </div>
        </div>
        <div class="fw-col">
          <div class="fw-card fw-col fw-grow">
            <div class="fw-row"><span class="fw-section">代理池</span><span class="fw-spacer"></span><span id="lmProxyTag" class="fw-hintTag">0 个</span></div>
            <label class="fw-chk"><input type="checkbox" id="lmUseProxy"> 使用代理 IP</label>
            <label class="fw-chk fw-muted"><input type="checkbox" id="lmRemoveProxy"> 使用后从代理池删除</label>
            <div class="fw-muted">每行一个，抓包按顺序取</div>
            <div class="fw-row" style="gap:6px">
              <span class="fw-muted" style="width:38px">用户名</span><input id="lmProxyUser" class="fw-input" style="flex:1;min-width:40px">
              <span class="fw-muted" style="width:28px">密码</span><input id="lmProxyPass" class="fw-input" style="flex:1;min-width:40px" type="password">
            </div>
            <div class="fw-muted">全局认证：代理只需填 host:port，自动带上用户名密码</div>
            <div class="fw-proxy-line"><input id="lmProxyApi" class="fw-input" style="flex:1" placeholder="提取 API 链接"><button id="lmProxyExtract" class="fw-btn mini">提取</button></div>
            <div class="fw-muted">支持快代理/青果网络等API，自动解析返回的IP列表</div>
            <textarea id="lmProxyText" class="fw-textarea" style="flex:1;min-height:70px" placeholder="host:port 或 user:pass@host:port，每行一个"></textarea>
            <div class="fw-row" style="gap:6px">
              <button id="lmProxyClear" class="fw-btn mini">清空</button>
              <button id="lmProxyTest" class="fw-btn mini">测试代理</button>
              <button id="lmProxyWhite" class="fw-btn mini">添加白名单</button>
              <span id="lmProxyUsed" class="fw-muted" style="margin-left:auto">已使用 0 条</span>
            </div>
            <div class="fw-row"><button id="lmProxyQuota" class="fw-btn mini">查询IP额度</button><span class="fw-muted">未实机验证：厂商接口需配置</span></div>
          </div>
        </div>
      </div>
      <div class="fw-card" style="height:228px;min-height:228px;display:flex;flex-direction:column;gap:6px">
        <div class="fw-row">
          <span class="fw-label">生成链接类型：</span>
          <select id="lmLinkType" class="fw-select" style="width:210px">${p.link_types.map((x) => `<option value="${H(x.value)}">${H(x.label)}</option>`).join("")}</select>
          <span class="fw-spacer"></span>
          <span class="fw-label">gid:</span><input id="lmGid" class="fw-input" style="width:76px" value="${H(p.default_gid || "")}">
          <span class="fw-label">pid:</span><input id="lmPid" class="fw-input" style="width:56px" value="${H(p.default_pid || "")}">
          <span class="fw-label">并发数:</span><input id="lmConc" class="fw-input fw-spin" type="number" min="1" max="10" value="2">
        </div>
        <div class="fw-row">
          <button id="lmStart" class="fw-btn primary" style="height:34px">登录抓包生成链接</button>
          <button id="lmStop" class="fw-btn danger" style="height:34px">停止</button>
          <span class="fw-label" style="margin-left:8px">导出目录：</span>
          <input id="lmExportDir" class="fw-input" style="width:230px" readonly value="${H(p.export_dir || "")}">
          <button id="lmChooseDir" class="fw-btn mini">选择…</button>
          <button id="lmExport" class="fw-btn">导出为TXT</button>
          <button id="lmClearRes" class="fw-btn">清空已生成链接</button>
          <span class="fw-spacer"></span>
          <button id="lmSync" class="fw-btn primary">同步器</button>
          <button id="lmClearCache" class="fw-btn">清除缓存</button>
        </div>
        <div class="fw-table-wrap" style="min-height:64px;max-height:72px"><table class="fw-table">
          <thead><tr><th style="width:48px">序号</th><th style="width:140px">账号</th><th style="width:140px">生成时间</th><th style="width:130px">到期时间</th><th>直连链接</th><th style="width:120px">操作</th></tr></thead>
          <tbody id="lmResBody"></tbody></table></div>
        <div class="fw-row" style="align-items:center">
          <span class="fw-section">运行日志</span><span id="lmLogDot" class="fw-muted">●</span>
          <span id="lmJobStat" class="fw-muted"></span>
          <span id="lmResMeta" class="fw-muted"></span><span class="fw-spacer"></span>
          <button id="lmLogToggle" class="fw-btn mini">▼ 展开 (0)</button>
        </div>
        <pre id="lmLog" class="fw-log" style="min-height:40px;max-height:86px">日志将显示在这里...</pre>
      </div>`;
      bindShell();
      syncForm();
      renderDynamic();
    }

    function bindShell() {
      $("lmPlatform").onchange = async (e) => {
        curPlatform = e.target.value; curGroup = ""; selected.clear(); pendingPlatformFill = true;
        await apiPost("/api/login-manager/select", { platform: curPlatform });
        refresh(true);
      };
      $("lmDetectPlat").onclick = async () => {
        let clip = "";
        try { clip = await navigator.clipboard.readText(); } catch (e) {}
        const txt = prompt("粘贴登录链接 / 直连链接 / 含 gid、pid 的文本以识别平台：", clip || "");
        if (!txt || !txt.trim()) return;
        const r = await apiPost("/api/login-manager/detect", { text: txt.trim() }, true);
        if (r.ok && r.platform) {
          curPlatform = r.platform; curGroup = ""; selected.clear(); pendingPlatformFill = true;
          await apiPost("/api/login-manager/select", { platform: curPlatform });
          fwToast("已识别平台：" + r.platform + "（" + (r.matches[0].reason || []).join("+") + "）", "ok");
          refresh(true);
        } else {
          fwToast((r && r.error) || "未识别到平台", "error");
        }
      };
      $("lmAuthBtn").onclick = () => openAuthDialog(st.auth, () => refresh(true));
      $("lmShowPwd").onchange = (e) => { showPwd = e.target.checked; renderAccounts(); };
      $("lmSearch").oninput = (e) => { searchQ = e.target.value.trim().toLowerCase(); renderAccounts(); };
      $("lmGrpNew").onclick = async () => {
        const name = prompt("新建分组名称："); if (!name || !name.trim()) return;
        const r = await apiPost("/api/login-manager/groups", { action: "create", platform: curPlatform, name });
        if (r.ok) { st = r; curGroup = name.trim(); renderDynamic(); }
      };
      $("lmGrpRen").onclick = () => renameGroup();
      $("lmGrpDel").onclick = async () => {
        if (!curGroup) return;
        if (!confirm(`确定删除分组「${curGroup}」？账号会移回默认分组。`)) return;
        const r = await apiPost("/api/login-manager/groups", { action: "delete", platform: curPlatform, name: curGroup });
        if (r.ok) { st = r; curGroup = st.selected_group; renderDynamic(); }
      };
      $("lmImport").onclick = () => openImport();
      $("lmDelSel").onclick = async () => {
        if (!selected.size) { fwToast("请先勾选要删除的账号", "error"); return; }
        if (!confirm(`确定删除选中的 ${selected.size} 个账号？`)) return;
        const r = await apiPost("/api/login-manager/accounts", { action: "delete", platform: curPlatform, group: curGroup, ids: [...selected] });
        if (r.ok) { selected.clear(); st = r; renderDynamic(); }
      };
      $("lmAllInv").onclick = () => {
        const all = (st.accounts || []).map((a) => a.id);
        if (all.every((id) => selected.has(id))) selected.clear(); else all.forEach((id) => selected.add(id));
        renderAccounts();
      };
      // proxy controls
      const saveProxy = debounce(async () => {
        const cfg = {
          use_proxy: $("lmUseProxy").checked, remove_after_use: $("lmRemoveProxy").checked,
          username: $("lmProxyUser").value, password: $("lmProxyPass").value,
          api_url: $("lmProxyApi").value, text: $("lmProxyText").value,
        };
        await apiPost("/api/login-manager/proxy", { action: "save", config: cfg }, true);
        proxyDirty = false;
      }, 500);
      ["lmUseProxy", "lmRemoveProxy", "lmProxyUser", "lmProxyPass", "lmProxyApi", "lmProxyText"].forEach((id) => {
        $(id).addEventListener("input", () => { proxyDirty = true; saveProxy(); });
        $(id).addEventListener("change", () => { proxyDirty = true; saveProxy(); });
      });
      $("lmProxyExtract").onclick = async () => {
        const r = await apiPost("/api/login-manager/proxy", { action: "extract", api_url: $("lmProxyApi").value });
        if (r.state) { st = r.state; proxyDirty = false; renderProxy(true); }
        if (r.result && r.result.ok) fwToast("已提取 " + r.result.added + " 条代理", "ok");
      };
      $("lmProxyClear").onclick = async () => {
        $("lmProxyText").value = "";
        const r = await apiPost("/api/login-manager/proxy", { action: "save", config: { text: "" } });
        if (r.state) { st = r.state; proxyDirty = false; renderProxy(true); }
      };
      $("lmProxyTest").onclick = async () => {
        const r = await apiPost("/api/login-manager/proxy", { action: "test" });
        if (r.state) { st = r.state; renderDynamic(); }
        if (r.result && r.result.ok) fwToast(`测试代理：${r.result.ok_count}/${r.result.total} 可连接`, r.result.ok_count ? "ok" : "error");
      };
      $("lmProxyWhite").onclick = async () => { const r = await apiPost("/api/login-manager/proxy", { action: "add_whitelist" }); if (r.result && !r.result.ok) fwToast(r.result.error, "error"); else fwToast(r.result.message || "已请求", "ok"); };
      $("lmProxyQuota").onclick = async () => { const r = await apiPost("/api/login-manager/proxy", { action: "query_quota" }); if (r.result && !r.result.ok) fwToast(r.result.error, "error"); else fwToast(r.result.message || "已请求", "ok"); };
      $("lmLinkType").onchange = () => {};
      $("lmStart").onclick = async () => {
        const ids = [...selected];
        if (!ids.length) { fwToast("请先在账号列表勾选要抓包的账号", "error"); return; }
        const r = await apiPost("/api/login-manager/capture/start", {
          platform: curPlatform, group: curGroup, account_ids: ids,
          link_type: $("lmLinkType").value, gid: $("lmGid").value.trim(), pid: $("lmPid").value.trim(),
          concurrency: Number($("lmConc").value || 3),
          use_proxy: $("lmUseProxy").checked, remove_after_use: $("lmRemoveProxy").checked,
        });
        if (r.ok) { fwToast("抓包任务已启动", "ok"); refresh(true); }
      };
      $("lmStop").onclick = async () => { await apiPost("/api/login-manager/capture/stop"); refresh(true); };
      $("lmChooseDir").onclick = async () => {
        const path = prompt("输入导出目录（服务器本机路径）：", st ? st.export_dir : "");
        if (!path || !path.trim()) return;
        const r = await apiPost("/api/login-manager/export_dir", { path: path.trim() });
        if (r.ok) { st = r.state || st; renderDynamic(); }
      };
      $("lmExport").onclick = async () => {
        const r = await apiPost("/api/login-manager/export_txt", { platform: curPlatform, group: curGroup, link_type: $("lmLinkType").value });
        if (r.ok) { fwToast(`已导出 ${r.count} 条：${r.path}`, "ok"); if (r.download_url) window.open(r.download_url, "_blank"); }
      };
      $("lmClearRes").onclick = async () => {
        if ((st.results || []).length && !confirm("确定清空所有已生成链接？")) return;
        const r = await apiPost("/api/login-manager/results", { action: "clear" });
        if (r.ok) { st = r.state; renderDynamic(); }
      };
      $("lmSync").onclick = () => openSync();
      $("lmClearCache").onclick = async () => { const r = await apiPost("/api/login-manager/clear_cache"); if (r.ok) { st = r.state; renderDynamic(); fwToast("已清理 " + r.removed + " 个缓存 profile", "ok"); } };
      $("lmLogToggle").onclick = () => { logOpen = !logOpen; applyLogToggle(); };
      $("lmLog").addEventListener("contextmenu", (ev) => {
        ev.preventDefault();
        const sel = String(window.getSelection ? (window.getSelection() || {}) : "");
        showCtx(ev.clientX, ev.clientY, [
          { label: "复制全部", fn: () => copyText((st && st.logs || []).join("\n")) },
          { label: "复制选中", fn: () => copyText(sel) },
        ]);
      });
      const body = $("lmAccBody");
      body.addEventListener("keydown", (e) => { if (e.key === "Enter") openAccountEdit(null); });
      body.addEventListener("dblclick", (e) => {
        const tr = e.target.closest("tr");
        if (!tr) return;
        if (tr.dataset.empty === "1") return openAccountEdit(null);
        const a = (st.accounts || []).find((x) => x.id === tr.dataset.id);
        if (a) openAccountEdit(a);
      });
    }

    function applyLogToggle() {
      const log = $("lmLog"); const btn = $("lmLogToggle");
      if (!log || !btn) return;
      log.style.display = logOpen ? "block" : "none";
      const n = st ? (st.logs || []).length : 0;
      btn.textContent = (logOpen ? "▼ 展开" : "▶ 折叠") + ` (${n})`;
    }
    function openImport() {
      fwDialog("批量导入账号",
        `<div class="fw-muted">每行一个：账号----密码----小号----备注（也支持 Tab / 逗号分隔）</div>
         <textarea id="lmImpText" class="fw-textarea" style="height:220px" placeholder="13800000000----password----小号2----备注"></textarea>`,
        async (d) => {
          const text = d.querySelector("#lmImpText").value;
          if (!text.trim()) { fwToast("请粘贴账号", "error"); return false; }
          const r = await apiPost("/api/login-manager/accounts", { action: "import", platform: curPlatform, group: curGroup, text });
          if (r.ok) { st = r; renderDynamic(); fwToast(`导入成功 ${r.added} 条` + ((r.errors || []).length ? `，${r.errors.length} 条失败` : ""), "ok"); return true; }
        }, "导入");
    }
    function openAccountEdit(acc) {
      fwDialog(acc ? "编辑账号" : "添加账号",
        `<div class="fw-field-row"><span style="width:60px">账号</span><input id="lmEdAcc" class="fw-input" style="flex:1" value="${H(acc ? acc.account : "")}"></div>
         <div class="fw-field-row"><span style="width:60px">密码</span><input id="lmEdPwd" class="fw-input" style="flex:1" value="${H(acc ? acc.password : "")}"></div>
         <div class="fw-field-row"><span style="width:60px">小号</span><input id="lmEdSmall" class="fw-input" style="flex:1" placeholder="名称/前缀/序号" value="${H(acc ? acc.small_account : "")}"></div>
         <div class="fw-field-row"><span style="width:60px">小号ID</span><input id="lmEdSid" class="fw-input" style="flex:1" value="${H(acc ? acc.small_id : "")}"></div>
         <div class="fw-field-row"><span style="width:60px">备注</span><input id="lmEdNote" class="fw-input" style="flex:1" value="${H(acc ? acc.note : "")}"></div>`,
        async (d) => {
          const payload = {
            action: acc ? "update" : "add", platform: curPlatform, group: curGroup, id: acc ? acc.id : undefined,
            account: d.querySelector("#lmEdAcc").value.trim(), password: d.querySelector("#lmEdPwd").value,
            small_account: d.querySelector("#lmEdSmall").value.trim(), small_id: d.querySelector("#lmEdSid").value.trim(),
            note: d.querySelector("#lmEdNote").value.trim(),
          };
          if (!payload.account) { fwToast("账号不能为空", "error"); return false; }
          const r = await apiPost("/api/login-manager/accounts", payload);
          if (r.ok) { st = r; renderDynamic(); return true; }
        }, acc ? "保存" : "添加");
    }
    async function renameGroup() {
      if (!curGroup) return;
      if (curGroup === "默认分组") { fwToast("默认分组不可重命名", "error"); return; }
      const newName = prompt("新分组名称：", curGroup);
      if (!newName || !newName.trim() || newName.trim() === curGroup) return;
      const r = await apiPost("/api/login-manager/groups", { action: "rename", platform: curPlatform, name: curGroup, new_name: newName.trim() });
      if (r.ok) { st = r; curGroup = newName.trim(); renderDynamic(); }
    }

    function syncForm() {
      if (!st) return;
      $("lmPlatform").value = curPlatform;
      $("lmAuthBtn").textContent = (st.auth && (st.auth.label || st.auth.status)) || "授权状态未知";
      $("lmExportDir").value = st.export_dir || "";
      $("lmLinkType").value = st.default_link_type || "7tu7tu";
      if (!$("lmProxyUser").matches(":focus")) $("lmProxyUser").value = st.proxy.username || "";
      if (!$("lmProxyPass").matches(":focus")) $("lmProxyPass").value = st.proxy.password || "";
      if (!$("lmProxyApi").matches(":focus")) $("lmProxyApi").value = st.proxy.api_url || "";
      $("lmUseProxy").checked = !!st.proxy.use_proxy;
      $("lmRemoveProxy").checked = !!st.proxy.remove_after_use;
      renderProxy(false);
      renderNotice();
    }
    function renderNotice() {
      const wrap = $("lmNoticeWrap"); if (!wrap) return;
      const n = st.notice;
      wrap.innerHTML = n ? `<div id="lmNotice" class="fw-notice"><span>📢</span><span>${H(n)}</span><button id="lmNoticeX" class="fw-btn mini" style="margin-left:auto">✕</button></div>` : "";
      if (n) {
        $("lmNoticeX").onclick = async () => { await apiPost("/api/login-manager/notice", {}); refresh(true); };
        $("lmNotice").addEventListener("contextmenu", (ev) => {
          ev.preventDefault();
          showCtx(ev.clientX, ev.clientY, [
            { label: "复制全部", fn: () => copyText(n) },
            { label: "复制（含前缀文字）", fn: () => copyText("📢 斗罗大陆H5上号器通知：" + n) },
          ]);
        });
      }
    }
    function renderProxy(forceText) {
      const p = st.proxy;
      $("lmProxyTag").textContent = (p.count || 0) + " 个";
      $("lmProxyUsed").textContent = "已使用 " + (p.used || 0) + " 条";
      const ta = $("lmProxyText");
      if (ta && (forceText || (!proxyDirty && !ta.matches(":focus")))) ta.value = p.text || "";
    }
    function renderAccounts() {
      const tb = $("lmAccBody"); if (!tb) return;
      const list = (st.accounts || []).filter((a) => !searchQ || (a.account + " " + (a.note || "")).toLowerCase().includes(searchQ));
      if (!list.length) {
        tb.innerHTML = `<tr data-empty="1"><td colspan="8" class="fw-muted" style="text-align:center;padding:26px">暂无账号，双击这里或点「导入」添加</td></tr>`;
        return;
      }
      tb.innerHTML = list.map((a) => `<tr data-id="${H(a.id)}" class="${selected.has(a.id) ? "sel" : ""}">
        <td>${a.index}</td><td><input type="checkbox" data-acc="${H(a.id)}" ${selected.has(a.id) ? "checked" : ""}></td>
        <td>${H(a.account)}</td><td>${showPwd ? H(a.password) : "••••••"}</td>
        <td>${H(a.small_account || "")}</td><td>${H(a.small_id || "")}</td><td class="ell">${H(a.note || "")}</td>
        <td class="${String(a.status || "").startsWith("失败") ? "err" : (a.status === "成功" ? "ok" : "muted")}">${H(a.status || "等待")}</td></tr>`).join("");
      tb.querySelectorAll("input[data-acc]").forEach((cb) => {
        cb.onchange = () => { if (cb.checked) selected.add(cb.dataset.acc); else selected.delete(cb.dataset.acc); renderAccounts(); };
      });
      tb.querySelectorAll("tr[data-id]").forEach((tr) => {
        tr.addEventListener("contextmenu", (ev) => {
          ev.preventDefault();
          const a = (st.accounts || []).find((x) => x.id === tr.dataset.id);
          if (!a) return;
          showCtx(ev.clientX, ev.clientY, [
            { label: "编辑账号", fn: () => openAccountEdit(a) },
            { label: "复制账号", fn: () => copyText(a.account) },
            { label: "复制密码", fn: () => copyText(a.password) },
          ]);
        });
      });
    }
    function renderGroups() {
      const box = $("lmGroups"); if (!box) return;
      const counts = {};
      // 当前分组账号数由后端仅返回当前分组；其他分组显示无计数
      box.innerHTML = (st.groups || []).map((g) => `<div class="fw-list-item ${g === curGroup ? "sel" : ""}" data-g="${H(g)}">${H(g)}${g === "默认分组" ? '<span class="fw-muted">（普通账号）</span>' : ""}</div>`).join("");
      box.querySelectorAll("[data-g]").forEach((it) => {
        it.onclick = async () => { curGroup = it.dataset.g; selected.clear(); await apiPost("/api/login-manager/select", { platform: curPlatform, group: curGroup }); refresh(true); };
        it.ondblclick = () => { curGroup = it.dataset.g; renameGroup(); };
      });
    }
    function renderResults() {
      const tb = $("lmResBody"); if (!tb) return;
      const rows = st.results || [];
      if (!rows.length) { tb.innerHTML = `<tr><td colspan="6" class="fw-muted" style="text-align:center">暂无已生成链接</td></tr>`; return; }
      tb.innerHTML = rows.map((r) => `<tr data-rid="${H(r.id)}" class="${resultSel.has(r.id) ? "sel" : ""}">
        <td>${r.index}</td><td>${H(r.account)}</td><td>${H(r.created || "")}</td><td>${H(r.expires || "—")}</td>
        <td class="ell" title="${H(r.link || "")}">${H(r.link || "")}</td>
        <td><button class="fw-btn link" data-copy="${H(r.id)}">复制</button><button class="fw-btn link" data-del="${H(r.id)}">删除</button></td></tr>`).join("");
      tb.querySelectorAll("[data-copy]").forEach((b) => b.onclick = () => {
        const r = rows.find((x) => x.id === b.dataset.copy); if (r) copyText(r.link);
      });
      tb.querySelectorAll("[data-del]").forEach((b) => b.onclick = async () => {
        const r = await apiPost("/api/login-manager/results", { action: "delete", id: b.dataset.del });
        if (r.ok) { st = r.state; renderDynamic(); }
      });
      tb.querySelectorAll("tr[data-rid]").forEach((tr) => {
        tr.onclick = () => { const id = tr.dataset.rid; if (resultSel.has(id)) resultSel.delete(id); else resultSel.add(id); renderResults(); };
        tr.addEventListener("contextmenu", (ev) => {
          ev.preventDefault();
          const r = rows.find((x) => x.id === tr.dataset.rid); if (!r) return;
          showCtx(ev.clientX, ev.clientY, [
            { label: "复制直连链接", fn: () => copyText(r.link) },
            { label: "复制账号", fn: () => copyText(r.account) },
            { label: "删除此条", fn: async () => { const rr = await apiPost("/api/login-manager/results", { action: "delete", id: r.id }); if (rr.ok) { st = rr.state; renderDynamic(); } } },
          ]);
        });
      });
    }
    function renderLog() {
      const pre = $("lmLog"); if (!pre) return;
      const logs = st.logs || [];
      pre.textContent = logs.length ? logs.join("\n") : "日志将显示在这里...";
      if (logOpen) pre.scrollTop = pre.scrollHeight;
      const job = st.job || {};
      $("lmJobStat").textContent = job.running ? `抓包中 ${job.done || 0}/${job.total || 0}（成功 ${job.ok || 0} 失败 ${job.failed || 0}）` : "";
      $("lmStart").disabled = !!job.running;
      $("lmStop").disabled = !job.running;
      applyLogToggle();
    }
    function renderDynamic() {
      if (!st) return;
      renderGroups(); renderAccounts(); renderResults(); renderLog(); renderProxy(false);
      const n = (st.results || []).length;
      if ($("lmResMeta")) $("lmResMeta").textContent = `共 ${n} 个链接，已选中 ${resultSel.size} 个`;
    }
    function debounce(fn, ms) { let t; return function () { clearTimeout(t); t = setTimeout(fn, ms); }; }

    async function refresh(force) {
      const q = new URLSearchParams();
      if (curPlatform) q.set("platform", curPlatform);
      if (curGroup) q.set("group", curGroup);
      const d = await apiGet("/api/login-manager/state?" + q.toString(), true);
      if (!d || d.ok === false) return;
      const first = !st;
      const changedPlatform = !curPlatform || curPlatform !== d.selected_platform;
      const changedGroup = !curGroup || curGroup !== d.selected_group;
      st = d;
      if (first) {
        curPlatform = d.selected_platform; curGroup = d.selected_group;
        renderShell();
      } else {
        if (force || changedPlatform) curPlatform = d.selected_platform;
        if (force || changedGroup) curGroup = d.selected_group;
        if (pendingPlatformFill && $("lmGid")) {
          $("lmGid").value = d.default_gid || "";
          $("lmPid").value = d.default_pid || "";
          pendingPlatformFill = false;
        }
        if (changedPlatform || changedGroup || force) { renderGroups(); syncForm(); }
        renderAccounts(); renderResults(); renderLog(); renderProxy(false);
      }
    }
    refresh(true);
    rec.timer = setInterval(() => refresh(false), 1200);
  }

  // ═══════════════════════════ 2. 同步器 ═══════════════════════════
  function openSync() {
    const rec = createModal("sync", "同步器", "fw-sync-win", "斗罗大陆H5窗口同步器");
    let st = null, selAccounts = new Set(), selWindows = new Set(), masterPort = "", logOpen = true;
    let editGroup = "";
    rec.body.innerHTML = `<div class="fw-muted">加载中...</div>`;

    function build() {
      rec.body.innerHTML = `
      <div class="fw-row">
        <span class="fw-title" style="font-size:18px">同步器</span>
        <span class="fw-muted">选择账号启动游戏，勾选跟随窗口，选择主控窗口后开始同步</span>
      </div>
      <div class="fw-split fw-sync-split fw-flex-1">
        <div class="fw-card fw-col" style="overflow:hidden">
          <div class="fw-row"><span class="fw-section">账号列表</span></div>
          <div class="fw-muted">（仅显示已生成链接的账号）</div>
          <span id="syAccCount" class="fw-hintTag">0 个</span>
          <div class="fw-row" style="gap:4px">
            <button id="syImportLink" class="fw-btn mini">导入链接</button>
            <button id="sySelAll" class="fw-btn mini">全选</button>
            <button id="sySelNone" class="fw-btn mini">全不选</button>
          </div>
          <div id="syAccList" class="fw-list"></div>
          <button id="syLaunch" class="fw-btn primary" style="padding:6px 4px;white-space:normal">启动选中账号游戏</button>
          <button id="syCloseAll" class="fw-btn danger" style="padding:6px 4px;white-space:normal">关闭所有游戏</button>
        </div>
        <div class="fw-col">
          <div class="fw-card fw-col" style="flex:1;min-height:0">
            <div class="fw-row">
              <span class="fw-section">窗口列表</span><span class="fw-spacer"></span>
              <label class="fw-chk"><input type="checkbox" id="syKeepTitle"> 不更改标题名</label>
              <button id="syRefreshWin" class="fw-btn mini">刷新窗口列表</button>
            </div>
            <div class="fw-table-wrap"><table class="fw-table">
              <thead><tr><th style="width:30px">勾选</th><th style="width:36px">序号</th><th style="width:66px">端口</th><th>账号 / 窗口标题</th><th style="width:62px">状态</th></tr></thead>
              <tbody id="syWinBody"></tbody></table></div>
            <div class="fw-row">
              <span class="fw-label">主控窗口：</span>
              <select id="syMaster" class="fw-select" style="flex:1"></select>
            </div>
            <div class="fw-row">
              <button id="syStart" class="fw-btn success" style="flex:1">启动同步</button>
              <button id="syStop" class="fw-btn danger" style="flex:1">停止同步</button>
              <button id="syEsc" class="fw-btn accent">ESC 急停</button>
            </div>
            <div id="syStatus" class="fw-muted"></div>
          </div>
        </div>
        <div class="fw-col fw-col-scroll" style="gap:8px">
          <div class="fw-card fw-col" style="flex:1;min-height:120px">
            <div class="fw-row" style="gap:4px;flex-wrap:wrap"><span class="fw-section">账号管理</span><span class="fw-spacer"></span>
              <select id="syGroup" class="fw-select" style="width:68px;padding:5px 6px"></select>
              <button id="syGrpNew" class="fw-btn mini" style="padding:4px 6px">新建</button>
              <button id="syGrpRen" class="fw-btn mini" style="padding:4px 6px">重命名</button>
              <button id="syGrpDel" class="fw-btn mini" style="padding:4px 6px">删除</button>
            </div>
            <div id="syMgrList" class="fw-list" style="min-height:60px"></div>
            <div class="fw-row" style="gap:4px">
              <button id="syAccAdd" class="fw-btn mini">添加账号</button>
              <button id="syAccDel" class="fw-btn mini">删除账号</button>
              <button id="syAccBatch" class="fw-btn mini">批量导入</button>
            </div>
          </div>
          <div class="fw-card fw-col" style="gap:5px">
            <span class="fw-section">启动方式</span>
            <label class="fw-chk"><input type="checkbox" id="syLight"> 轻量模式（Edge/Chrome）</label>
            <div class="fw-muted">勾选后使用 WebView2 (pywebview) 轻量启动器，内存 ~80MB/窗口；若无启动器则降级到 Edge/Chrome (~300MB/窗口)</div>
            <div class="fw-field-row"><span style="width:78px">X5Game 路径:</span><input id="syX5" class="fw-input" style="flex:1" placeholder="可选"><button id="syX5Pick" class="fw-btn mini">选择…</button><button id="syX5Auto" class="fw-btn mini">自动查找</button></div>
            <div class="fw-field-row"><span style="width:78px">启动器路径:</span><input id="syLauncher" class="fw-input" style="flex:1" placeholder="game_launcher.exe"><button id="syLaunchPick" class="fw-btn mini">选择…</button></div>
            <div class="fw-muted">（game_launcher.exe 路径，可选；无则降级到 Edge/Chrome 或系统浏览器）</div>
            <div id="syScreen" class="fw-muted">屏幕: 0×0</div>
            <div class="fw-row" style="gap:4px"><span class="fw-label">窗口宽:</span><input id="syW" class="fw-input fw-spin" type="number" value="273"><span class="fw-label">窗口高:</span><input id="syH" class="fw-input fw-spin" type="number" value="519"></div>
            <label class="fw-chk"><input type="checkbox" id="syRemember"> 以后使用此启动方式</label>
            <div class="fw-muted">未实机验证：轻量模式/游戏内同步注入需在真实游戏窗口验证</div>
          </div>
          <div class="fw-card fw-col" style="height:118px;min-height:118px">
            <div class="fw-row"><span class="fw-section">运行日志</span><span class="fw-spacer"></span><button id="syLogToggle" class="fw-btn mini">▼ 展开 (0)</button></div>
            <pre id="syLog" class="fw-log" style="min-height:48px">日志将显示在这里...</pre>
          </div>
        </div>
      </div>`;
      bind();
      syncForm();
      render();
    }

    function bind() {
      $("syImportLink").onclick = () => openLinkImport();
      $("sySelAll").onclick = () => { (st.accounts || []).forEach((a) => selAccounts.add(a.id)); render(); };
      $("sySelNone").onclick = () => { selAccounts.clear(); render(); };
      $("syLaunch").onclick = async () => {
        if (!selAccounts.size) { fwToast("请先勾选要启动的账号", "error"); return; }
        await saveCfg();
        const r = await apiPost("/api/sync/launch", { account_ids: [...selAccounts], ...cfgPayload() });
        if (r.ok) fwToast("已启动账号窗口（游戏内状态未实机验证）", "ok");
        refresh(true);
      };
      $("syCloseAll").onclick = async () => { if (!confirm("确定关闭所有游戏窗口？")) return; const r = await apiPost("/api/sync/close_all"); if (r.ok) fwToast("已关闭 " + r.closed + " 个窗口", "ok"); refresh(true); };
      $("syRefreshWin").onclick = async () => { const r = await apiPost("/api/sync/refresh"); if (r.state) { st = r.state; render(); } };
      $("syKeepTitle").onchange = async () => { await apiPost("/api/sync/config", { config: { keep_title: $("syKeepTitle").checked } }, true); refresh(true); };
      $("syStart").onclick = async () => {
        if (!masterPort) { fwToast("请先选择主控窗口", "error"); return; }
        const slaves = [...selWindows].map(Number).filter((p) => p !== Number(masterPort));
        if (!slaves.length) { const alt = (st.windows || []).map((w) => w.port).filter((p) => p !== Number(masterPort)); if (!alt.length) { fwToast("至少需要两个窗口（1 主控 + 1 跟随）", "error"); return; } slaves.push(...alt); }
        const r = await apiPost("/api/sync/start", { master_port: Number(masterPort), slave_ports: slaves, clipboard: true, skills: true, master_badge: true });
        if (r.ok) fwToast("已启动同步（未实机验证：需真实窗口观察）", "ok");
        refresh(true);
      };
      $("syStop").onclick = async () => { await apiPost("/api/sync/stop", { reason: "手动停止" }); refresh(true); };
      $("syEsc").onclick = async () => { await apiPost("/api/sync/stop", { reason: "ESC 急停" }); refresh(true); };
      $("syGroup").onchange = () => { editGroup = $("syGroup").value; refresh(true); };
      $("syGrpNew").onclick = async () => { const n = prompt("新建分组名称："); if (!n || !n.trim()) return; const r = await apiPost("/api/groups", { action: "add", name: n.trim() }); if (r.ok) { editGroup = n.trim(); refresh(true); } };
      $("syGrpRen").onclick = async () => { if (!editGroup || editGroup === "默认分组") { fwToast("默认分组不可重命名", "error"); return; } const n = prompt("新分组名称：", editGroup); if (!n || !n.trim()) return; const r = await apiPost("/api/groups", { action: "rename", name: editGroup, new_name: n.trim() }); if (r.ok) { editGroup = n.trim(); refresh(true); } };
      $("syGrpDel").onclick = async () => { if (!editGroup || editGroup === "默认分组") { fwToast("默认分组不可删除", "error"); return; } if (!confirm(`删除分组「${editGroup}」？`)) return; const r = await apiPost("/api/groups", { action: "delete", name: editGroup }); if (r.ok) { editGroup = "默认分组"; refresh(true); } };
      $("syAccAdd").onclick = () => fwDialog("添加账号",
        `<div class="fw-field-row"><span style="width:50px">别名</span><input id="syAddAlias" class="fw-input" style="flex:1"></div>
         <div class="fw-field-row"><span style="width:50px">链接</span><input id="syAddLink" class="fw-input" style="flex:1" placeholder="https://7tu7tu.com/dldl?..."></div>`,
        async (d) => {
          const r = await apiPost("/api/accounts", { link: d.querySelector("#syAddLink").value.trim(), alias: d.querySelector("#syAddAlias").value.trim(), group: editGroup || "默认分组" });
          if (r.ok) { refresh(true); return true; }
        }, "添加");
      $("syAccDel").onclick = async () => {
        const ids = [...(document.querySelectorAll("#syMgrList input[data-maid]:checked") || [])].map((x) => x.dataset.maid);
        if (!ids.length) { fwToast("请先勾选要删除的账号", "error"); return; }
        if (!confirm(`删除 ${ids.length} 个账号？`)) return;
        const r = await apiPost("/api/accounts/delete-batch", { ids });
        if (r.ok) refresh(true);
      };
      $("syAccBatch").onclick = () => fwDialog("批量导入链接",
        `<div class="fw-muted">每行一个链接，格式：名称|链接 或 纯链接</div>
         <textarea id="syBatchText" class="fw-textarea" style="height:200px" placeholder="示例：小号1|https://7tu7tu.com/dldl?...&#10;https://7tu7tu.com/dldl?..."></textarea>`,
        async (d) => {
          const r = await apiPost("/api/accounts/batch", { text: d.querySelector("#syBatchText").value, group: editGroup || "默认分组" });
          if (r.ok) { fwToast("导入完成", "ok"); refresh(true); return true; }
        }, "导入");
      const onCfg = debounce(() => saveCfg(), 400);
      ["syLight", "syX5", "syLauncher", "syW", "syH", "syRemember"].forEach((id) => {
        $(id).addEventListener("change", onCfg); $(id).addEventListener("input", onCfg);
      });
      $("syX5Pick").onclick = () => pickPath("syX5");
      $("syLaunchPick").onclick = () => pickPath("syLauncher");
      $("syX5Auto").onclick = async () => {
        const r = await apiPost("/api/sync/find_x5game", {}, true);
        if (r.ok && r.path) { $("syX5").value = r.path; saveCfg(); fwToast("找到 X5Game：" + r.path, "ok"); }
        else fwToast((r && r.error) || "未找到 X5Game 路径（未实机验证）", "error");
      };
      $("syLogToggle").onclick = () => { logOpen = !logOpen; renderLog(); };
      $("syMaster").onchange = (e) => { masterPort = e.target.value; };
    }
    function pickPath(inputId) {
      const cur = $(inputId).value || "";
      const v = prompt("输入本机可执行文件路径：", cur);
      if (v !== null) { $(inputId).value = v.trim(); saveCfg(); }
    }
    function cfgPayload() {
      return { light_mode: $("syLight").checked, x5game_path: $("syX5").value.trim(), launcher_path: $("syLauncher").value.trim(),
        width: Number($("syW").value || 273), height: Number($("syH").value || 519), keep_title: $("syKeepTitle").checked,
        remember_mode: $("syRemember").checked };
    }
    async function saveCfg() { await apiPost("/api/sync/config", { config: cfgPayload() }, true); }
    function syncForm() {
      const c = st.config || {};
      $("syLight").checked = !!c.light_mode; $("syX5").value = c.x5game_path || "";
      $("syLauncher").value = c.launcher_path || ""; $("syW").value = c.width || 273; $("syH").value = c.height || 519;
      $("syKeepTitle").checked = !!c.keep_title; $("syRemember").checked = !!c.remember_mode;
      if (!$("syGroup").options.length) {
        const groups = (st.groups || []).map((g) => g.name || g);
        if (!groups.includes("默认分组")) groups.unshift("默认分组");
        $("syGroup").innerHTML = groups.map((g) => `<option value="${H(g)}">${H(g)}</option>`).join("");
        editGroup = editGroup || groups[0];
      }
      $("syGroup").value = editGroup || "默认分组";
      if (st.screen) $("syScreen").textContent = `屏幕: ${st.screen.w || 0}×${st.screen.h || 0}`;
      else $("syScreen").textContent = "屏幕: 自动检测（未实机验证）";
    }
    function render() {
      if (!st) return;
      const accs = (st.accounts || []).filter((a) => a.has_link);
      $("syAccCount").textContent = accs.length + " 个";
      $("syAccList").innerHTML = accs.length ? accs.map((a) => `<div class="fw-list-item ${selAccounts.has(a.id) ? "sel" : ""}" data-aid="${H(a.id)}">
        <input type="checkbox" data-caaid="${H(a.id)}" ${selAccounts.has(a.id) ? "checked" : ""}>
        <span style="flex:1;overflow:hidden;text-overflow:ellipsis">${H(a.alias)}</span><span class="fw-muted">${H(a.group)}</span></div>`).join("")
        : `<div class="fw-list-item fw-muted">暂无已生成链接账号</div>`;
      $("syAccList").querySelectorAll("input[data-caaid]").forEach((cb) => cb.onchange = () => { if (cb.checked) selAccounts.add(cb.dataset.caaid); else selAccounts.delete(cb.dataset.caaid); render(); });
      $("syAccList").querySelectorAll("[data-aid]").forEach((row) => row.onclick = (ev) => { if (ev.target.tagName === "INPUT") return; const id = row.dataset.aid; if (selAccounts.has(id)) selAccounts.delete(id); else selAccounts.add(id); render(); });

      const wins2 = st.windows || [];
      if (masterPort && !wins2.some((w) => String(w.port) === String(masterPort))) masterPort = "";
      if (!masterPort && wins2.length) masterPort = String(wins2[0].port);
      $("syWinBody").innerHTML = wins2.length ? wins2.map((w) => {
        const checked = selWindows.has(w.port) || String(w.port) === String(masterPort);
        return `<tr class="${String(w.port) === String(masterPort) ? "sel" : ""}" data-port="${w.port}">
          <td><input type="checkbox" data-wchk="${w.port}" ${checked ? "checked" : ""} ${String(w.port) === String(masterPort) ? "disabled" : ""}></td>
          <td>${w.index}</td><td>${w.port}</td><td class="ell" title="${H(w.title)}">${H(w.account || "")} ${H(w.title || "")}</td>
          <td class="${w.account ? "ok" : "muted"}">${w.account ? "已启动" : "在线"}</td></tr>`;
      }).join("") : `<tr><td colspan="5" class="fw-muted" style="text-align:center;padding:20px">未检测到已打开的游戏窗口</td></tr>`;
      $("syWinBody").querySelectorAll("input[data-wchk]").forEach((cb) => cb.onchange = () => { const p = Number(cb.dataset.wchk); if (cb.checked) selWindows.add(p); else selWindows.delete(p); });
      $("syMaster").innerHTML = wins2.map((w) => `<option value="${w.port}">${w.port} · ${H(w.account || w.title || "窗口")}</option>`).join("") || `<option value="">（无窗口）</option>`;
      if (masterPort) $("syMaster").value = masterPort;
      const mgr = (st.accounts || []).filter((a) => !editGroup || a.group === editGroup);
      $("syMgrList").innerHTML = mgr.length ? mgr.map((a) => `<div class="fw-list-item"><input type="checkbox" data-maid="${H(a.id)}"><span style="flex:1">${H(a.alias)}</span><span class="fw-muted">${H(a.group)}</span></div>`).join("")
        : `<div class="fw-list-item fw-muted">该分组暂无账号</div>`;
      const sy = st.sync || {};
      $("syStatus").textContent = sy.running ? `同步运行中：主控 ${sy.master_port}，跟随 ${(sy.slave_ports || []).join(",")}${sy.hook_available ? "" : "（ESC 钩子未启用/未实机验证）"}`
        : "未运行" + (st.hook_supported ? "" : " · ESC/键鼠低层钩子仅 Windows（未实机验证）");
      $("syStart").disabled = !!sy.running; $("syStop").disabled = !sy.running;
      $("syLog").textContent = (st.logs || []).length ? st.logs.join("\n") : "日志将显示在这里...";
      renderLog();
    }
    function renderLog() {
      const pre = $("syLog"); if (!pre) return;
      pre.style.display = logOpen ? "block" : "none";
      $("syLogToggle").textContent = (logOpen ? "▼ 展开" : "▶ 折叠") + ` (${(st.logs || []).length})`;
      if (logOpen) pre.scrollTop = pre.scrollHeight;
    }
    function openLinkImport() {
      fwDialog("批量导入链接",
        `<div class="fw-muted">每行一个链接，格式：名称|链接 或 纯链接</div><textarea id="syLnkText" class="fw-textarea" style="height:200px" placeholder="示例：小号1|https://7tu7tu.com/dldl?..."></textarea>`,
        async (d) => {
          const r = await apiPost("/api/accounts/batch", { text: d.querySelector("#syLnkText").value, group: "默认分组" });
          if (r.ok) { fwToast("导入完成", "ok"); refresh(true); return true; }
        }, "导入");
    }
    function debounce(fn, ms) { let t; return function () { clearTimeout(t); t = setTimeout(fn, ms); }; }

    async function refresh(force) {
      const d = await apiGet("/api/sync/state" + (force ? "?refresh=1" : ""), true);
      if (!d || d.ok === false) return;
      const first = !st; st = d;
      if (first) build(); else { render(); }
    }
    refresh(true);
    rec.timer = setInterval(() => refresh(false), 1800);
  }

  // ═══════════════════════════ 3. 物品统计 ═══════════════════════════
  function openItemStats() {
    const rec = createModal("items", "物品统计", "fw-item-win", "5 Sheet · 读取真实背包/魂核/中枢数据");
    let st = null, tab = "魂核统计", busy = false;
    rec.body.innerHTML = `<div class="fw-muted">加载中...</div>`;

    function build() {
      rec.body.innerHTML = `
      <div class="fw-row">
        <span class="fw-title">物品统计</span>
        <span id="itMeta" class="fw-muted"></span><span class="fw-spacer"></span>
        <button id="itCollect" class="fw-btn primary">采集物品统计</button>
        <button id="itXlsx" class="fw-btn success">下载 Excel（5 Sheet）</button>
        <button id="itJson" class="fw-btn">下载 JSON</button>
        <button id="itRefresh" class="fw-btn">刷新</button>
      </div>
      <div class="fw-notice"><span>📢</span><span>未实机验证：采集依赖已进入游戏主界面的真实窗口（CDP）；未检测到窗口时不会生成占位假数据，会如实提示。</span></div>
      <div class="fw-row"><span id="itMsg" class="fw-muted"></span></div>
      <div class="fw-tabs" id="itTabs">${(st.sheets || ["魂核统计","中枢统计","背包统计","物品总统计","区服总统计"]).map((s) => `<div class="fw-tab ${s === tab ? "active" : ""}" data-tab="${H(s)}">${H(s)}</div>`).join("")}</div>
      <div class="fw-table-wrap" style="flex:1"><table class="fw-table" id="itTable"></table></div>
      <div id="itErrors" class="fw-muted"></div>`;
      bind();
      renderTab();
    }
    function bind() {
      $("itCollect").onclick = async () => {
        if (busy) return; busy = true; $("itCollect").disabled = true; $("itMsg").textContent = "正在采集已打开游戏窗口...";
        const r = await apiPost("/api/item-stats/collect", {}, true);
        busy = false; $("itCollect").disabled = false;
        if (r.ok) { st = r.state || st; if (st) { st.has_data = true; st.count = (r.stats || []).length; st.stats = r.stats || []; st.generated_at = new Date().toLocaleString(); } fwToast(r.message || "采集完成", "ok"); renderAll(); }
        else { fwToast(r.message || r.error || "采集失败", "error"); $("itMsg").textContent = (r.message || r.error || "采集失败") + ((r.errors || []).length ? "；" + r.errors.join("；") : ""); if (r.state) { st = r.state; renderAll(); } }
      };
      $("itRefresh").onclick = () => refresh(true);
      $("itXlsx").onclick = () => { if (!st || !st.has_data) { fwToast("尚未采集，无法下载 Excel", "error"); return; } window.open("/api/item-stats/download?fmt=xlsx", "_blank"); };
      $("itJson").onclick = () => { if (!st || !st.has_data) { fwToast("尚未采集，无法下载 JSON", "error"); return; } window.open("/api/item-stats/download?fmt=json", "_blank"); };
      $("itTabs").onclick = (e) => { const t = e.target.closest("[data-tab]"); if (!t) return; tab = t.dataset.tab; document.querySelectorAll("#itTabs .fw-tab").forEach((x) => x.classList.toggle("active", x.dataset.tab === tab)); renderTab(); };
    }
    function renderAll() {
      if (!st) return;
      $("itMeta").textContent = st.has_data ? `上次采集：${st.generated_at || "—"} · ${st.count || 0} 个账号` : "尚未采集";
      $("itMsg").textContent = st.has_data ? `已读取真实数据：${st.count} 个账号；Sheet：${(st.sheets || []).join(" / ")}` : (st.error || "点击「采集物品统计」读取当前已打开游戏窗口的真实数据");
      $("itErrors").textContent = (st.errors && st.errors.length) ? "采集失败窗口：" + st.errors.join("；") : "";
      renderTab();
    }
    function renderTab() {
      const tb = $("itTable"); if (!tb) return;
      const sheets = st.sheets_data || [];
      const sh = sheets.find((x) => x.title === tab);
      if (!st || !st.has_data || !sh) {
        const cols = tab === "区服总统计" ? "区服 / 账号数 / 钻石 / 威望·龙骸 / 威望·秘法 / 战力 / 各物品" : "区服 / 角色名 / VIP / 角色1~5 / 钻石 / 威望·龙骸 / 威望·秘法 / 战力 / 各物品";
        tb.innerHTML = `<tbody><tr><td class="fw-muted" style="padding:30px;text-align:center">尚无数据（${H(cols)}）。点击「采集物品统计」读取真实窗口数据。</td></tr></tbody>`;
        return;
      }
      const rows = sh.rows || [];
      tb.innerHTML = `<thead><tr>${(rows[0] || []).map((c) => `<th>${H(c)}</th>`).join("")}</tr></thead>
        <tbody>${rows.slice(1).map((r) => `<tr>${r.map((c) => `<td>${H(c)}</td>`).join("")}</tr>`).join("")}</tbody>`;
    }
    async function refresh(force) {
      const d = await apiGet("/api/item-stats/state", true);
      if (!d || d.ok === false) return;
      st = d;
      if (!$("itCollect")) build(); else renderAll();
      if (force) fwToast(d.has_data ? "已刷新物品统计" : "尚无采集结果", "ok");
    }
    refresh(false);
  }

  // ═══════════════════════════ 4. 小璃抽奖 ═══════════════════════════
  function openLottery() {
    const rec = createModal("lottery", "小璃抽奖 · 免费版", "fw-lottery-win", "原版独立窗口");
    let st = null, selAccounts = new Set(), curGroup = "", editMode = false;
    let collapsed = { tasks: false, pool: false, history: false };
    let winSel = new Set(), cfgDirty = false, saveTimer = null, browserPath = "";

    rec.body.innerHTML = `<div class="fw-muted">加载中...</div>`;

    function build() {
      const c = st.config;
      const pool = st.pool || { S: [], A: [], B: [] };
      const auth = st.auth || {};
      rec.body.innerHTML = `
      <div class="fw-banner-light"><span class="fw-title">小璃抽奖</span><span class="fw-lottery-badge">未实机验证：抽奖/赠送/切号需真实游戏窗口</span><span class="fw-spacer"></span><span class="fw-muted">免费版 · 本地运行</span></div>
      <div class="fw-card fw-row" style="padding:8px 14px;gap:10px">
        <span id="ltAuthLabel" class="fw-label">⚠ ${H(auth.label || auth.status_label || auth.status || "未登录")}</span>
        <span class="fw-muted">|</span><span id="ltAuthDetail" class="fw-muted">授权状态由本地 /api/license 提供</span>
        <span class="fw-spacer"></span>
        <button id="ltLoginBtn" class="fw-btn mini">登录/验证</button>
        <button id="ltExitBtn" class="fw-btn mini">退出</button>
      </div>
      <div class="fw-split fw-lottery-split fw-flex-1">
        <div class="fw-col" style="gap:8px">
          <div class="fw-row" style="gap:6px">
            <span class="fw-label">浏览器内核:</span>
            <input id="ltBrowser" class="fw-input" style="flex:1" placeholder="自动检测 Chrome（无需手动设置）">
            <button id="ltBrowserPick" class="fw-btn mini">选择…</button>
            <button id="ltBrowserDetect" class="fw-btn mini">检测浏览器</button>
          </div>
          <div class="fw-card fw-col" style="flex:1;min-height:0">
            <div class="fw-row"><span class="fw-section">链接管理</span><span class="fw-spacer"></span><span id="ltGroupTag" class="fw-hintTag">当前: —</span></div>
            <div style="display:grid;grid-template-columns:1fr 84px;gap:8px;min-height:0;flex:1">
              <div class="fw-col" style="gap:6px;min-height:0">
                <div id="ltGroups" class="fw-list" style="max-height:86px;min-height:60px"></div>
                <div class="fw-row" style="gap:4px;flex-wrap:wrap">
                  <button id="ltLinkAdd" class="fw-btn mini">+ 添加链接</button>
                  <button id="ltLinkBatch" class="fw-btn mini">批量导入</button>
                  <button id="ltLinkEdit" class="fw-btn mini">编辑</button>
                  <button id="ltLinkDel" class="fw-btn mini">删除链接</button>
                  <button id="ltLinkAll" class="fw-btn mini">全选</button>
                  <button id="ltLinkNone" class="fw-btn mini">取消</button>
                  <span id="ltChkMeta" class="fw-muted">勾选 0 / 0</span>
                </div>
                <div class="fw-table-wrap"><table class="fw-table">
                  <thead><tr><th style="width:28px">勾选</th><th>名称</th><th>链接</th></tr></thead><tbody id="ltAccBody"></tbody></table></div>
              </div>
              <div class="fw-col" style="gap:5px">
                <button id="ltGrpNew" class="fw-btn mini">+ 新建分组</button>
                <button id="ltGrpRen" class="fw-btn mini">重命名</button>
                <button id="ltGrpDel" class="fw-btn mini">删除分组</button>
                <button id="ltGrpRefresh" class="fw-btn mini">刷新</button>
              </div>
            </div>
          </div>
          <div class="fw-card" style="height:84px;min-height:84px">
            <div class="fw-section" style="margin-bottom:6px">窗口操作</div>
            <div class="fw-row" style="gap:6px">
              <button id="ltOpenChecked" class="fw-btn mini">批量打开勾选</button>
              <button id="ltCloseAll" class="fw-btn mini">批量关闭窗口</button>
              <button id="ltOpenLogin" class="fw-btn mini">打开上号器</button>
              <button id="ltOpenItems" class="fw-btn mini">物品统计</button>
            </div>
          </div>
        </div>
        <div class="fw-col" style="gap:8px">
          <div class="fw-card fw-col" style="flex:1;min-height:0">
            <div class="fw-row">
              <span class="fw-section">窗口列表</span><span class="fw-spacer"></span>
              <label class="fw-chk"><input type="checkbox" id="ltKeepTitle"> 不更改标题名</label>
              <button id="ltRefreshWin" class="fw-btn mini">刷新窗口列表</button>
            </div>
            <div class="fw-table-wrap"><table class="fw-table">
              <thead><tr><th style="width:30px">勾选</th><th style="width:36px">序号</th><th>账号 / 窗口标题</th><th style="width:60px">端口</th><th style="width:70px">状态</th></tr></thead>
              <tbody id="ltWinBody"></tbody></table></div>
            <div class="fw-row">
              <button id="ltStart" class="fw-btn success" style="flex:1;height:36px">启动脚本</button>
              <button id="ltStop" class="fw-btn danger" style="flex:1;height:36px">停止脚本</button>
            </div>
          </div>
          <div class="fw-card fw-col" style="height:150px;min-height:150px">
            <div class="fw-row"><span class="fw-section">运行日志</span><span class="fw-spacer"></span><button id="ltLogClear" class="fw-btn mini">清空</button></div>
            <pre id="ltLog" class="fw-log" style="min-height:70px">日志将显示在这里...</pre>
          </div>
        </div>
        <div class="fw-col" style="gap:8px;min-height:0">
          <div class="fw-card fw-col" style="flex:1;min-height:0">
            <div class="fw-row"><span class="fw-section">✦ 自动化任务（按顺序执行勾选项）</span><span class="fw-spacer"></span><button id="ltSaveCfg" class="fw-btn mini">保存配置</button></div>
            <div class="fw-col-scroll" style="flex:1;gap:8px;padding-right:2px">
              <div class="fw-card" style="padding:6px 8px;border-color:#E4E1F0">
                <div class="fw-group-head" data-grp="tasks"><span class="fw-group-arrow">${collapsed.tasks ? "▶" : "▼"}</span><span class="fw-group-title">自动化任务</span><span class="fw-group-count" id="ltTaskCount">1/3</span><span class="fw-switch ${collapsed.tasks ? "" : "on"}" data-switch="tasks"></span></div>
                <div data-body="tasks" style="display:${collapsed.tasks ? "none" : "block"};padding-top:6px">
                  <label class="fw-check-row"><input type="checkbox" data-task="enter" ${c.tasks.enter ? "checked" : ""}> 1. 进入游戏（功能1）</label>
                  <label class="fw-check-row"><input type="checkbox" data-task="draw" ${c.tasks.draw ? "checked" : ""}> 2. 大活动抽奖（功能2）</label>
                  <label class="fw-check-row"><input type="checkbox" data-task="gift" ${c.tasks.gift ? "checked" : ""}> 3. 赠送物品（功能3，本区送本区）</label>
                  <div class="fw-row" style="margin:3px 0 3px 10px"><span class="fw-muted" style="width:72px">接收号昵称：</span><input id="ltReceiver" class="fw-input" style="flex:1" placeholder="留空=自动送第一个角色" value="${H(c.receiver_nick || "")}"></div>
                  <div class="fw-muted" style="margin-bottom:5px">将按顺序执行勾选的任务；留空时，默认把所有物品送给勾选窗口里的【第一个】角色（本区同区服匹配；不能跨区）</div>
                  <div style="border-top:1px solid #ECEAF3;margin:6px 0"></div>
                  <label class="fw-check-row"><input type="checkbox" data-task="qiehhao" ${c.tasks.qiehhao ? "checked" : ""}> 4. 切号循环</label>
                  <div class="fw-muted">勾选后生效：按分组批量开窗口 → 跑勾选任务 → 关窗 → 下一组；从当前分组开始，跑完一轮回到第一组，无限循环，直到点停止</div>
                  <div class="fw-row" style="margin-top:4px"><span class="fw-label">每批开</span><input id="ltBatch" class="fw-input fw-spin" type="number" min="1" max="99" value="${c.batch_windows}"><span class="fw-label">个窗口</span></div>
                </div>
              </div>
              <div class="fw-card" style="padding:6px 8px;border-color:#E4E1F0">
                <div class="fw-group-head" data-grp="pool"><span class="fw-group-arrow">${collapsed.pool ? "▶" : "▼"}</span><span class="fw-group-title">大活动抽奖配置</span><span class="fw-group-count" id="ltPoolCount">0/8</span><span class="fw-switch ${collapsed.pool ? "" : "on"}" data-switch="pool"></span></div>
                <div data-body="pool" style="display:${collapsed.pool ? "none" : "block"};padding-top:6px">
                  <div class="fw-muted" style="margin-bottom:4px">按 S/A/B 分档勾选要抽的奖品（换月时改 DouroBot.LOTTERY_POOL）</div>
                  ${renderPoolHtml(pool, c.picks)}
                  <div class="fw-row" style="margin-top:6px">
                    <button id="ltAutoFill" class="fw-btn mini">自动选满名额</button>
                    <button id="ltClearPick" class="fw-btn mini">清空选择</button>
                    <button id="ltRefreshPool" class="fw-btn mini">刷新奖励池</button>
                    <span id="ltPickMeta" class="fw-muted" style="margin-left:auto">已选 0 种 / 上限 8</span>
                  </div>
                  <div class="fw-row" style="margin-top:6px">
                    <span class="fw-muted">钻石门槛 ≥</span>
                    <input id="ltDiamondMin" class="fw-input" style="width:90px" type="number" min="0" value="${c.diamond_min}">
                    <span class="fw-muted">钻</span>
                    <label class="fw-chk" style="margin-left:8px"><input type="checkbox" id="ltStopOnS" ${c.stop_on_s ? "checked" : ""}> 抽到 S 级就停</label>
                  </div>
                  <div class="fw-row" style="margin-top:3px"><span id="ltLivePool" class="fw-muted">在线奖励池：未刷新（点「刷新窗口列表」后启动抽奖会按真实在线池匹配）</span></div>
                </div>
              </div>
              <div class="fw-card" style="padding:6px 8px;border-color:#E4E1F0">
                <div class="fw-group-head" data-grp="history"><span class="fw-group-arrow">${collapsed.history ? "▶" : "▼"}</span><span class="fw-group-title">📊 抽奖历史</span><span class="fw-group-count" id="ltHistCount">${st.history_count || 0}</span><span class="fw-switch ${collapsed.history ? "" : "on"}" data-switch="history"></span></div>
                <div data-body="history" style="display:${collapsed.history ? "none" : "block"};padding-top:6px">
                  <div class="fw-row"><span class="fw-muted">自动追加到 Excel：douluo_auto/bp_records.xlsx</span><span class="fw-spacer"></span><a id="ltHistXlsx" class="fw-btn link" href="/api/lottery/history/download" target="_blank">下载</a></div>
                  <div id="ltHistory" class="fw-list" style="max-height:150px;min-height:60px;margin-top:4px"></div>
                </div>
              </div>
            </div>
            <div class="fw-row" style="margin-top:6px">
              <button id="ltTaskAll" class="fw-btn mini">全选</button><button id="ltTaskNone" class="fw-btn mini">全不选</button>
              <span class="fw-spacer"></span>
              <button id="ltExpandAll" class="fw-btn mini">展开全部</button><button id="ltCollapseAll" class="fw-btn mini">折叠全部</button>
            </div>
            <div class="fw-muted" style="margin-top:4px">进入游戏完成后会等待 4 秒（原版 15 秒）再执行后续任务；抽奖后可接着把物品赠送走。未实机验证。</div>
          </div>
        </div>
      </div>`;
      bind();
      renderDynamic();
    }

    function renderPoolHtml(pool, picks) {
      const labels = { S: "● S 档", A: "● A 档", B: "● B 档" };
      const lim = { S: 1, A: 2, B: 5 };
      const cnt = { S: 3, A: 23, B: 21 };
      return ["S", "A", "B"].map((lvl) => {
        const items = pool[lvl] || [];
        const chosen = picks[lvl] || [];
        return `<div style="margin-bottom:4px">
          <div class="fw-row"><span class="fw-label" style="font-weight:600">${labels[lvl]}</span><span class="fw-muted"> ${items.length || cnt[lvl]} 个 / 可选 ${lim[lvl]}</span></div>
          ${items.map((it) => `<label class="fw-check-row" data-pool-label="${H(lvl)}"><input type="checkbox" data-pick="${H(lvl)}" data-name="${H(it.name)}" ${chosen.includes(it.name) ? "checked" : ""}> ${H(it.label || ("  " + it.name + "  " + it.limit))}</label>`).join("")}
        </div>`;
      }).join("");
    }

    function currentPicks() {
      const picks = { S: [], A: [], B: [] };
      document.querySelectorAll("input[data-pick]").forEach((cb) => { if (cb.checked) picks[cb.dataset.pick].push(cb.dataset.name); });
      return picks;
    }
    function cfgPayload() {
      return {
        tasks: { enter: document.querySelector('[data-task="enter"]').checked, draw: document.querySelector('[data-task="draw"]').checked,
          gift: document.querySelector('[data-task="gift"]').checked, qiehhao: document.querySelector('[data-task="qiehhao"]').checked },
        picks: currentPicks(), receiver_nick: $("ltReceiver").value.trim(),
        batch_windows: Number($("ltBatch").value || 5), diamond_min: Number($("ltDiamondMin").value || 8100),
        stop_on_s: $("ltStopOnS").checked, browser_path: $("ltBrowser").value.trim(),
        launch: { light_mode: false, width: 273, height: 519, keep_title: $("ltKeepTitle") ? $("ltKeepTitle").checked : false },
      };
    }
    function scheduleSave(immediate) {
      cfgDirty = true; clearTimeout(saveTimer);
      saveTimer = setTimeout(saveCfg, immediate ? 0 : 500);
    }
    async function saveCfg() {
      const r = await apiPost("/api/lottery/config", { config: cfgPayload() }, true);
      if (r.ok) { if (st) st.config = r.config; cfgDirty = false; }
      return r;
    }
    function enforceLimits(lvl) {
      const boxes = [...document.querySelectorAll(`input[data-pick="${lvl}"]`)];
      const lim = { S: 1, A: 2, B: 5 }[lvl];
      let checked = boxes.filter((b) => b.checked);
      if (checked.length > lim) { for (const b of checked.slice(lim)) b.checked = false; checked = boxes.filter((b) => b.checked); }
      const full = checked.length >= lim;
      boxes.forEach((b) => { b.disabled = full && !b.checked; b.parentElement.style.opacity = (full && !b.checked) ? ".45" : "1"; });
      const total = Object.keys({ S: 1, A: 2, B: 5 }).reduce((n, k) => n + document.querySelectorAll(`input[data-pick="${k}"]:checked`).length, 0);
      if ($("ltPickMeta")) $("ltPickMeta").textContent = `已选 ${total} 种 / 上限 8`;
      if ($("ltPoolCount")) $("ltPoolCount").textContent = `${total}/8`;
      return checked.length;
    }
    function refreshTaskCounts() {
      const boxes = [...document.querySelectorAll("input[data-task]")];
      $("ltTaskCount").textContent = `${boxes.filter((b) => b.checked).length}/${boxes.length}`;
      ["S", "A", "B"].forEach(enforceLimits);
    }

    function bind() {
      $("ltLoginBtn").onclick = () => openAuthDialog((st && st.auth) || {}, () => refresh(true));
      $("ltExitBtn").onclick = () => { fwToast("本地授权状态由设置管理；已刷新授权显示", "ok"); refresh(true); };
      $("ltBrowser").value = (st.config && st.config.browser_path) || "";
      $("ltBrowser").addEventListener("change", () => scheduleSave());
      $("ltBrowserPick").onclick = () => { const v = prompt("浏览器内核可执行文件路径：", $("ltBrowser").value || ""); if (v !== null) { $("ltBrowser").value = v.trim(); scheduleSave(true); } };
      $("ltBrowserDetect").onclick = async () => {
        const r = await apiPost("/api/lottery/detect_browser", { path: $("ltBrowser").value.trim() }, true);
        if (r.ok) { $("ltBrowser").value = r.path || $("ltBrowser").value; scheduleSave(true); fwToast("检测浏览器：" + (r.label || r.path || "自动"), "ok"); }
        else fwToast(r.error || "未检测到浏览器", "error");
      };
      $("ltSaveCfg").onclick = async () => { const r = await saveCfg(); if (r.ok) fwToast("配置已保存", "ok"); };
      $("ltKeepTitle").checked = !!(st.config && st.config.launch && st.config.launch.keep_title);
      $("ltKeepTitle").onchange = () => scheduleSave();

      // tasks
      document.querySelectorAll("input[data-task]").forEach((cb) => cb.onchange = () => { refreshTaskCounts(); scheduleSave(); });
      $("ltReceiver").addEventListener("change", () => scheduleSave());
      $("ltBatch").addEventListener("change", () => scheduleSave());
      $("ltDiamondMin").addEventListener("change", () => scheduleSave());
      $("ltStopOnS").addEventListener("change", () => scheduleSave());
      $("ltTaskAll").onclick = () => { document.querySelectorAll("input[data-task]").forEach((b) => { b.checked = true; }); refreshTaskCounts(); scheduleSave(true); };
      $("ltTaskNone").onclick = () => { document.querySelectorAll("input[data-task]").forEach((b) => { b.checked = false; }); refreshTaskCounts(); scheduleSave(true); };
      $("ltExpandAll").onclick = () => { collapsed = { tasks: false, pool: false, history: false }; applyCollapse(); };
      $("ltCollapseAll").onclick = () => { collapsed = { tasks: true, pool: true, history: true }; applyCollapse(); };
      document.querySelectorAll(".fw-group-head").forEach((h) => h.onclick = (ev) => { if (ev.target.closest("button")) return; const k = h.dataset.grp; collapsed[k] = !collapsed[k]; applyCollapse(); });
      document.querySelectorAll("input[data-pick]").forEach((cb) => cb.onchange = () => { enforceLimits(cb.dataset.pick); scheduleSave(); });
      $("ltAutoFill").onclick = async () => { await saveCfg(); const r = await apiPost("/api/lottery/one_key"); if (r.ok) { fwToast("已按原版名额自动选满", "ok"); await refresh(true); } };
      $("ltRefreshPool").onclick = async () => {
        const r = await apiPost("/api/lottery/refresh_pool", {}, true);
        if (r.ok) {
          fwToast(`在线奖励池已刷新：${r.live_pool.count || 0} 个账号 / ${(r.live_pool.items || []).length} 个奖品`, "ok");
          if (st) st.live_pool = r.live_pool;
          renderDynamic();
        } else fwToast((r && r.error) || "刷新奖励池失败（需已进入游戏活动窗口）", "error");
      };
      $("ltClearPick").onclick = () => { document.querySelectorAll("input[data-pick]").forEach((b) => { b.checked = false; }); ["S", "A", "B"].forEach(enforceLimits); scheduleSave(true); };

      // links / account management (reuses existing /api/accounts)
      $("ltGrpNew").onclick = async () => { const n = prompt("新建分组名称："); if (!n || !n.trim()) return; const r = await apiPost("/api/groups", { action: "add", name: n.trim() }); if (r.ok) { curGroup = n.trim(); refresh(true); } };
      $("ltGrpRen").onclick = async () => { if (!curGroup || curGroup === "默认分组") { fwToast("默认分组不可重命名", "error"); return; } const n = prompt("新分组名称：", curGroup); if (!n || !n.trim()) return; const r = await apiPost("/api/groups", { action: "rename", name: curGroup, new_name: n.trim() }); if (r.ok) { curGroup = n.trim(); refresh(true); } };
      $("ltGrpDel").onclick = async () => { if (!curGroup || curGroup === "默认分组") { fwToast("默认分组不可删除", "error"); return; } if (!confirm(`删除分组「${curGroup}」？`)) return; const r = await apiPost("/api/groups", { action: "delete", name: curGroup }); if (r.ok) { curGroup = "默认分组"; refresh(true); } };
      $("ltGrpRefresh").onclick = () => refresh(true);
      $("ltLinkAdd").onclick = () => fwDialog("添加链接",
        `<div class="fw-field-row"><span style="width:56px">名称</span><input id="ltAddAlias" class="fw-input" style="flex:1"></div>
         <div class="fw-field-row"><span style="width:56px">链接</span><input id="ltAddLink" class="fw-input" style="flex:1" placeholder="https://..."></div>`,
        async (d) => { const r = await apiPost("/api/accounts", { link: d.querySelector("#ltAddLink").value.trim(), alias: d.querySelector("#ltAddAlias").value.trim(), group: curGroup || "默认分组" }); if (r.ok) { refresh(true); return true; } }, "添加");
      $("ltLinkBatch").onclick = () => fwDialog("批量导入链接",
        `<div class="fw-muted">每行一个链接，格式：名称|链接 或 纯链接</div><textarea id="ltBatchText" class="fw-textarea" style="height:220px" placeholder="示例：小号1|https://7tu7tu.com/dldl?...&#10;https://7tu7tu.com/dldl?..."></textarea>`,
        async (d) => { const r = await apiPost("/api/accounts/batch", { text: d.querySelector("#ltBatchText").value, group: curGroup || "默认分组" }); if (r.ok) { fwToast("导入完成", "ok"); refresh(true); return true; } }, "导入");
      $("ltLinkEdit").onclick = () => {
        const ids = [...selAccounts]; if (ids.length !== 1) { fwToast("请勾选 1 个账号后编辑", "error"); return; }
        const a = (st.accounts || []).find((x) => x.id === ids[0]); if (!a) return;
        fwDialog("编辑链接",
          `<div class="fw-field-row"><span style="width:56px">名称</span><input id="ltEdAlias" class="fw-input" style="flex:1" value="${H(a.alias || "")}"></div>
           <div class="fw-muted">链接保持原值（脱敏展示，避免泄露）；如需改链接请删除后重新添加。</div>`,
          async (d) => { const r = await apiPost("/api/accounts/update", { id: a.id, alias: d.querySelector("#ltEdAlias").value.trim() }); if (r.ok) { refresh(true); return true; } }, "保存");
      };
      $("ltLinkDel").onclick = async () => { if (!selAccounts.size) { fwToast("请先勾选要删除的链接", "error"); return; } if (!confirm(`删除 ${selAccounts.size} 个链接？`)) return; const r = await apiPost("/api/accounts/delete-batch", { ids: [...selAccounts] }); if (r.ok) { selAccounts.clear(); refresh(true); } };
      $("ltLinkAll").onclick = () => { (st.accounts || []).filter((a) => !curGroup || a.group === curGroup).forEach((a) => selAccounts.add(a.id)); renderLinks(); };
      $("ltLinkNone").onclick = () => { selAccounts.clear(); renderLinks(); };
      $("ltOpenChecked").onclick = async () => {
        if (!selAccounts.size) { fwToast("请先勾选要打开的链接", "error"); return; }
        const r = await apiPost("/api/sync/launch", { account_ids: [...selAccounts], ...(st.config.launch || {}) });
        if (r.ok) fwToast("已启动选中账号窗口", "ok"); refresh(true);
      };
      $("ltCloseAll").onclick = async () => { const r = await apiPost("/api/sync/close_all"); if (r.ok) { fwToast("已关闭 " + r.closed + " 个窗口", "ok"); refresh(true); } };
      $("ltOpenLogin").onclick = () => openLogin();
      $("ltOpenItems").onclick = () => openItemStats();

      // windows
      $("ltRefreshWin").onclick = async () => { await apiPost("/api/sync/refresh"); await refresh(true); };
      $("ltStart").onclick = async () => {
        await saveCfg();
        if (!confirm("确认启动脚本？将按勾选任务操作真实游戏窗口（未实机验证）。")) return;
        const r = await apiPost("/api/lottery/start", cfgPayload());
        if (r.ok) fwToast("脚本已启动", "ok"); refresh(true);
      };
      $("ltStop").onclick = async () => { await apiPost("/api/lottery/stop"); refresh(true); };
      $("ltLogClear").onclick = async () => { await apiPost("/api/lottery/logs/clear"); if (st) st.logs = []; renderLog(); };
    }
    function applyCollapse() {
      Object.keys(collapsed).forEach((k) => {
        const head = document.querySelector(`.fw-group-head[data-grp="${k}"]`); if (!head) return;
        head.querySelector(".fw-group-arrow").textContent = collapsed[k] ? "▶" : "▼";
        head.querySelector(".fw-switch").classList.toggle("on", !collapsed[k]);
        const body = document.querySelector(`[data-body="${k}"]`); if (body) body.style.display = collapsed[k] ? "none" : "block";
      });
    }
    function renderLinks() {
      const groups = (st.groups || []).map((g) => g.name || g);
      if (!groups.includes("默认分组")) groups.unshift("默认分组");
      if (!curGroup || !groups.includes(curGroup)) curGroup = groups[0];
      $("ltGroupTag").textContent = "当前: " + curGroup;
      $("ltGroups").innerHTML = groups.map((g) => `<div class="fw-list-item ${g === curGroup ? "sel" : ""}" data-lg="${H(g)}">${H(g)}<span class="fw-muted" style="margin-left:auto">${(st.groups || []).find((x) => (x.name || x) === g && x.total) ? ((st.groups || []).find((x) => (x.name || x) === g).total) : ""}</span></div>`).join("");
      $("ltGroups").querySelectorAll("[data-lg]").forEach((it) => it.onclick = () => { curGroup = it.dataset.lg; selAccounts.clear(); renderLinks(); });
      const accs = (st.accounts || []).filter((a) => a.group === curGroup);
      $("ltChkMeta").textContent = `勾选 ${[...selAccounts].filter((id) => accs.some((a) => a.id === id)).length} / ${accs.length}`;
      $("ltAccBody").innerHTML = accs.length ? accs.map((a) => `<tr class="${selAccounts.has(a.id) ? "sel" : ""}" data-laid="${H(a.id)}">
        <td><input type="checkbox" data-lchk="${H(a.id)}" ${selAccounts.has(a.id) ? "checked" : ""}></td>
        <td>${H(a.alias || "")}</td><td class="ell">${H(a.link_masked || (a.has_link ? "已生成链接" : "—"))}</td></tr>`).join("")
        : `<tr><td colspan="3" class="fw-muted" style="text-align:center;padding:18px">该分组暂无链接</td></tr>`;
      $("ltAccBody").querySelectorAll("[data-lchk]").forEach((cb) => cb.onchange = () => { if (cb.checked) selAccounts.add(cb.dataset.lchk); else selAccounts.delete(cb.dataset.lchk); renderLinks(); });
    }
    function renderWindows() {
      const wins2 = st.windows || [];
      $("ltWinBody").innerHTML = wins2.length ? wins2.map((w, i) => `<tr class="${winSel.has(w.port) ? "sel" : ""}">
        <td><input type="checkbox" data-lwin="${w.port}" ${winSel.has(w.port) ? "checked" : ""}></td><td>${i + 1}</td>
        <td class="ell" title="${H(w.title)}">${H(w.title || ("端口 " + w.port))}</td><td>${w.port}</td>
        <td class="ok">${st.running ? "运行中" : "在线"}</td></tr>`).join("")
        : `<tr><td colspan="5" class="fw-muted" style="text-align:center;padding:26px">未检测到已打开的游戏窗口</td></tr>`;
      $("ltWinBody").querySelectorAll("[data-lwin]").forEach((cb) => cb.onchange = () => { const p = Number(cb.dataset.lwin); if (cb.checked) winSel.add(p); else winSel.delete(p); });
    }
    function renderLog() {
      const pre = $("ltLog"); if (!pre) return;
      pre.textContent = (st.logs || []).length ? st.logs.join("\n") : "日志将显示在这里...";
      pre.scrollTop = pre.scrollHeight;
      $("ltStart").disabled = !!st.running; $("ltStop").disabled = !st.running;
      const p = st.progress || {};
      if (st.running && p.nick) pre.textContent += `\n[进度] ${p.nick} 十连 ${p.dials || 0} 次`;
    }
    function renderHistory() {
      const box = $("ltHistory"); if (!box) return;
      const hs = st.history || [];
      $("ltHistCount").textContent = st.history_count || hs.length;
      if (!hs.length) { box.innerHTML = `<div class="fw-list-item fw-muted">（暂无抽奖记录）</div>`; return; }
      box.innerHTML = hs.slice().reverse().slice(0, 60).map((h) => `<div class="fw-list-item" style="align-items:flex-start;flex-direction:column;gap:2px">
        <div>${H(h.time || "")} · ${H(h.server || "")} ${H(h.nick || "")} · 十连 ${h.dials || 0} 次 · 钻石 -${h.diamond_cost || 0}</div>
        <div class="fw-muted">${h.big_text ? "大奖：" + H(h.big_text) + "；" : ""}${h.rare_text ? "珍稀：" + H(h.rare_text) + "；" : ""}${H(h.reason || "")}</div></div>`).join("");
    }
    function renderDynamic() {
      if (!st) return;
      const auth = st.auth || {};
      $("ltAuthLabel").textContent = (auth.ok ? "✓ " : "⚠ ") + (auth.label || auth.status_label || auth.status || "未登录");
      $("ltAuthDetail").textContent = "授权状态由本地 /api/license 提供";
      renderLinks(); renderWindows(); renderLog(); renderHistory();
      const total = currentPicks().S.length + currentPicks().A.length + currentPicks().B.length;
      $("ltPickMeta").textContent = `已选 ${total} 种 / 上限 8`;
      $("ltPoolCount").textContent = `${total}/8`;
      refreshTaskCounts();
      if (st.live_pool) $("ltLivePool").textContent = `在线奖励池：${st.live_pool.count || 0} 个账号 / ${st.live_pool.count ? (st.live_pool.items || []).length + " 个奖品" : ""}（${st.live_pool.time || ""}）`;
      else $("ltLivePool").textContent = "在线奖励池：未刷新（点「刷新窗口列表」后启动抽奖会按真实在线池匹配）";
    }

    async function refresh(force) {
      const d = await apiGet("/api/lottery/state", true);
      if (!d || d.ok === false) return;
      const first = !st; st = d;
      if (first) build();
      else if (force || !cfgDirty) { renderDynamic(); if (force) build(); }
      else { renderWindows(); renderLog(); renderHistory(); }
    }
    refresh(true);
    rec.timer = setInterval(() => refresh(false), 1600);
  }

  // ═══════════════════════════ 主窗口入口 ═══════════════════════════
  async function refreshMainSyncSelect() {
    const sel = document.getElementById("mainSyncMaster");
    if (!sel) return;
    const d = await apiGet("/api/sync/state?refresh=1", true);
    const wins2 = (d && d.windows) || [];
    const cur = sel.value;
    sel.innerHTML = wins2.length ? wins2.map((w) => `<option value="${w.port}">${w.port} · ${esc(w.account || w.title || "窗口")}</option>`).join("") : `<option value="">（未检测到游戏窗口）</option>`;
    if (cur && wins2.some((w) => String(w.port) === cur)) sel.value = cur;
    const lbl = document.getElementById("mainSyncStatus");
    if (lbl) lbl.textContent = d && d.sync && d.sync.running ? `运行中（主控 ${d.sync.master_port}，跟随 ${(d.sync.slave_ports || []).length}）` : "未运行";
  }
  async function mainSyncStart() {
    const sel = document.getElementById("mainSyncMaster");
    if (!sel || !sel.value) { fwToast("请先刷新并选择主控窗口", "error"); return; }
    const d = await apiGet("/api/sync/state?refresh=1", true);
    const master = Number(sel.value);
    const slaves = ((d && d.windows) || []).map((w) => w.port).filter((p) => p !== master);
    if (!slaves.length) { fwToast("至少需要两个已打开的游戏窗口", "error"); return; }
    const r = await apiPost("/api/sync/start", { master_port: master, slave_ports: slaves });
    if (r.ok) { fwToast("已启动同步（未实机验证）", "ok"); refreshMainSyncSelect(); }
  }
  async function mainSyncStop(reason) {
    const r = await apiPost("/api/sync/stop", { reason: reason || "主窗口停止" });
    if (r.ok) { fwToast("已停止同步", "ok"); refreshMainSyncSelect(); }
  }

  window.FullWindows = {
    open(name) {
      if (name === "login") return openLogin();
      if (name === "sync") return openSync();
      if (name === "items") return openItemStats();
      if (name === "lottery") return openLottery();
    },
    close: closeWindow,
    refreshMainSyncSelect,
  };

  document.addEventListener("DOMContentLoaded", () => {
    const bind = (id, fn) => { const el = document.getElementById(id); if (el) el.addEventListener("click", fn); };
    bind("btnWinOpenChecked", async () => {
      let ids = [];
      try { ids = JSON.parse(localStorage.getItem("replica_gui_account_sel_v1") || "[]"); } catch (e) { ids = []; }
      if (!Array.isArray(ids) || !ids.length) { fwToast("请先在账号列表勾选要打开的账号", "error"); return; }
      if (!confirm(`将打开 ${ids.length} 个勾选的启用账号链接。\n窗口尺寸按「更多设置→日常设置→窗口大小」与窗口布局平铺，\n不会更改窗口标题名。\n\n确认继续？`)) return;
      const r = await apiPost("/api/sync/launch", {
        account_ids: ids, use_layout: true, light_mode: false,
        keep_title: false, x5game_path: "", launcher_path: "",
      }, true);
      if (r.ok) fwToast(r.message || "已打开勾选窗口（游戏内登录/进入状态未实机验证）", "ok");
      else fwToast((r && (r.message || r.error)) || "批量打开失败", "error");
      refreshMainSyncSelect();
    });
    bind("btnOpenLoginManager", () => openLogin());
    bind("btnItemStatsQuick", () => openItemStats());
    bind("btnOpenSyncWindow", () => openSync());
    bind("btnOpenLotteryWindow", () => openLottery());
    bind("btnMainSyncRefresh", refreshMainSyncSelect);
    bind("btnMainSyncStart", mainSyncStart);
    bind("btnMainSyncStop", () => mainSyncStop("主窗口停止"));
    bind("btnMainSyncEsc", () => mainSyncStop("ESC 急停"));
    refreshMainSyncSelect();
    const sel = document.getElementById("mainSyncMaster");
    if (sel) sel.addEventListener("focus", refreshMainSyncSelect);
  });
})();
