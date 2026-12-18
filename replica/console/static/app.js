/* ReaDouLuo 控制台前端逻辑（无框架依赖） */
(function () {
  'use strict';

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  const STATUS_META = {
    valid: { theme: 'ok', title: '授权有效' },
    expiring: { theme: 'warn', title: '授权即将到期' },
    expired: { theme: 'danger', title: '授权已过期' },
    unlicensed: { theme: 'neutral', title: '尚未激活授权' },
    revoked: { theme: 'danger', title: '授权已吊销' },
    mismatch: { theme: 'danger', title: '设备不匹配' },
    corrupted: { theme: 'danger', title: '授权码损坏' },
    invalid: { theme: 'danger', title: '授权码无效' },
    clock_error: { theme: 'danger', title: '系统时间异常' },
    error: { theme: 'danger', title: '授权异常' },
  };

  const FEATURE_REQUIRED = {
    login: ['login'],
    daily: ['daily'],
    multi: ['multi'],
  };

  let current = null;
  let catalogCache = null;
  let activating = false;
  let autoClear = true;
  let toastTimer = null;

  // ------------------------------------------------------------------
  // 工具函数
  // ------------------------------------------------------------------
  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    }[ch]));
  }

  function statusMeta(status) {
    return STATUS_META[status] || { theme: 'danger', title: '授权异常' };
  }

  function remainingText(lic) {
    if (!lic || lic.days_remaining == null) return '—';
    const d = lic.days_remaining;
    if (d > 0) return `剩余 ${d} 天`;
    if (d === 0) return '今天到期';
    return `已过期 ${Math.abs(d)} 天`;
  }

  function shortRemaining(lic) {
    if (!lic || lic.days_remaining == null) return '';
    const d = lic.days_remaining;
    if (d > 0) return `剩 ${d} 天`;
    if (d === 0) return '今天到期';
    return `过期 ${Math.abs(d)} 天`;
  }

  // 规范化：去空白/换行/连字符、去前缀、转大写
  function cleanCode(text) {
    let s = String(text || '').toUpperCase();
    s = s.replace(/[\s\-–—]+/g, '');
    if (s.indexOf('RDLC1') === 0) s = s.slice(5);
    return s;
  }

  // 把粘贴内容整理成 4 行 × 8 组（每组 5 字符）的规范分组格式
  function formatCodeFromText(text) {
    const clean = cleanCode(text);
    if (!clean) return '';
    const groups = clean.match(/.{1,5}/g) || [];
    const lines = [];
    for (let i = 0; i < groups.length; i += 8) {
      lines.push(groups.slice(i, i + 8).join('-'));
    }
    return lines.join('\n');
  }

  function toast(message, kind) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = message;
    el.className = 'toast' + (kind === 'error' ? ' toast-error' : '');
    el.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), 2200);
  }

  async function copyText(text, okMessage) {
    if (!text) {
      toast('没有可复制的内容', 'error');
      return false;
    }
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        toast(okMessage || '已复制');
        return true;
      }
      throw new Error('clipboard unavailable');
    } catch (err) {
      try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.top = '-1000px';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        const ok = document.execCommand('copy');
        ta.remove();
        if (!ok) throw new Error('execCommand failed');
        toast(okMessage || '已复制');
        return true;
      } catch (err2) {
        toast('复制失败，请手动选择文本复制', 'error');
        return false;
      }
    }
  }

  function copyMachineCode(okMessage) {
    if (!current || !current.machine_code) {
      toast('机器码尚未加载', 'error');
      return;
    }
    copyText(current.machine_code, okMessage || '机器码已复制');
  }

  // ------------------------------------------------------------------
  // 渲染：顶栏 / 首页
  // ------------------------------------------------------------------
  function renderTopbarChip() {
    const chip = $('#topbar-license-chip');
    const text = $('.chip-text', chip);
    if (!chip || !text) return;
    if (!current) {
      chip.className = 'license-chip theme-neutral';
      chip.dataset.status = 'loading';
      text.textContent = '检查授权…';
      return;
    }
    const meta = statusMeta(current.status);
    chip.className = 'license-chip theme-' + meta.theme;
    chip.dataset.status = current.status;
    if (current.ok && current.license) {
      text.textContent = `${current.license.edition_name} · ${shortRemaining(current.license)}`;
    } else {
      text.textContent = current.status_label || meta.title;
    }
  }

  function renderHeroDate() {
    const el = $('#hero-date');
    if (!el) return;
    el.textContent = current && current.today ? `北京时间 · ${current.today}` : '—';
  }

  function renderHomeAlert() {
    const slot = $('#home-alert');
    if (!slot) return;
    if (!current || current.status === 'valid') {
      slot.innerHTML = '';
      slot.classList.add('hidden');
      return;
    }
    const status = current.status;
    slot.classList.remove('hidden');

    if (status === 'unlicensed') {
      slot.innerHTML = `
        <div class="guide-card" data-testid="unlicensed-guide">
          <div class="guide-icon" aria-hidden="true">!</div>
          <div class="guide-body">
            <div class="guide-head">
              <h2>尚未激活授权</h2>
              <span class="status-badge theme-neutral">未授权</span>
            </div>
            <p class="guide-lead">激活后才能使用上号器、日常任务与多开窗口。按下面三步完成激活：</p>
            <ol class="steps">
              <li>
                <span class="step-num">1</span>
                <div class="step-body">
                  <strong>复制本机机器码</strong>
                  <div class="code-box">
                    <code data-testid="machine-code-home">${esc(current.machine_code)}</code>
                    <button type="button" class="btn btn-small" id="home-copy-mc" data-testid="copy-machine-code-home">复制</button>
                  </div>
                </div>
              </li>
              <li>
                <span class="step-num">2</span>
                <div class="step-body">
                  <strong>把机器码发给签发方</strong>
                  <span>签发方会为这台设备生成绑定授权码（续期、换机也走这一步）。</span>
                </div>
              </li>
              <li>
                <span class="step-num">3</span>
                <div class="step-body">
                  <strong>粘贴授权码并激活</strong>
                  <span>打开「设置 → 授权」粘贴授权码，点击「激活授权」后立即生效，无需重启。</span>
                  <button type="button" class="btn btn-primary btn-small" id="home-open-license" data-testid="open-license-tab">去激活</button>
                </div>
              </li>
            </ol>
          </div>
        </div>`;
      const copyBtn = $('#home-copy-mc');
      if (copyBtn) copyBtn.addEventListener('click', () => copyMachineCode('机器码已复制'));
      const goBtn = $('#home-open-license');
      if (goBtn) goBtn.addEventListener('click', openLicenseTab);
      return;
    }

    if (status === 'expiring' && current.alert) {
      slot.innerHTML = `
        <div class="alert-banner warn" data-testid="expiry-banner">
          <span class="alert-icon" aria-hidden="true">⏰</span>
          <div class="alert-text">
            <strong>授权即将到期</strong>
            <span>${esc(current.alert.message || current.message)}</span>
          </div>
          <button type="button" class="btn btn-small btn-warning-outline" id="expiry-view-license" data-testid="expiry-view-license">查看授权 / 续期</button>
        </div>`;
      const btn = $('#expiry-view-license');
      if (btn) btn.addEventListener('click', openLicenseTab);
      return;
    }

    const detail = current.detail ? `<small>详情：${esc(current.detail)}</small>` : '';
    slot.innerHTML = `
      <div class="alert-banner danger" data-testid="license-error-banner" data-status="${esc(status)}">
        <span class="alert-icon" aria-hidden="true">⚠️</span>
        <div class="alert-text">
          <strong>${esc(current.status_label || '授权异常')}</strong>
          <span>${esc(current.message || '')}</span>
          ${detail}
        </div>
        <button type="button" class="btn btn-small btn-danger-outline" id="error-view-license" data-testid="error-view-license">查看授权</button>
      </div>`;
    const btn = $('#error-view-license');
    if (btn) btn.addEventListener('click', openLicenseTab);
  }

  function renderStats() {
    if (!current) return;
    const meta = statusMeta(current.status);
    const lic = current.license;
    const badge = $('#stat-status-badge');
    badge.className = 'status-badge theme-' + meta.theme;
    badge.textContent = current.status_label || meta.title;
    $('#stat-status-sub').textContent = lic
      ? `${lic.edition_name} · serial #${lic.serial}`
      : (current.status === 'unlicensed' ? '激活后即可使用全部功能' : '请前往授权页查看详情');

    $('#stat-expiry-value').textContent = lic ? lic.expiry_date : '—';
    $('#stat-expiry-sub').textContent = lic ? remainingText(lic) : '—';

    $('#stat-flags-value').textContent = lic ? `${lic.flags.length} 项` : '—';
    $('#stat-flags-chips').innerHTML = lic
      ? lic.flag_labels.map((l) => `<span class="chip">${esc(l)}</span>`).join('')
      : '';

    $('#stat-windows-value').textContent = lic ? String(lic.max_windows) : '—';
  }

  function renderFeatureCards() {
    for (const card of $$('.feature-card')) {
      const name = card.dataset.feature;
      const req = FEATURE_REQUIRED[name] || [];
      const lic = current && current.license;
      const available = !!(current && current.ok && lic && req.every((f) => lic.flags.includes(f)));
      card.classList.toggle('is-available', available);
      card.classList.toggle('is-locked', !available);
      const badge = card.querySelector('[data-feature-badge]');
      if (badge) {
        if (available) {
          badge.textContent = (name === 'multi' && lic) ? `可用 · 上限 ${lic.max_windows} 个` : '可用';
        } else {
          badge.textContent = `需要 ${req.join(' / ')}`;
        }
      }
    }
  }

  function renderSidePanel() {
    $('#side-machine-code').textContent = current ? current.machine_code : '—';
    const info = $('#side-license-info');
    if (!current) {
      info.innerHTML = '';
      return;
    }
    const lic = current.license;
    const meta = statusMeta(current.status);
    info.innerHTML = `
      <div class="info-row"><span>授权状态</span><span data-testid="side-license-status" data-status="${esc(current.status)}">${esc(current.status_label || meta.title)}</span></div>
      <div class="info-row"><span>授权版本</span><span>${esc(lic ? lic.edition_name : '—')}</span></div>
      <div class="info-row"><span>到期日</span><span>${esc(lic ? lic.expiry_date : '—')}</span></div>
      <div class="info-row"><span>剩余天数</span><span>${esc(lic ? remainingText(lic) : '—')}</span></div>
      <div class="info-row"><span>窗口上限</span><span>${esc(lic ? String(lic.max_windows) : '—')}</span></div>`;
  }

  // ------------------------------------------------------------------
  // 渲染：设置弹窗「授权」页
  // ------------------------------------------------------------------
  function renderLicenseTab() {
    if (!current) return;
    const meta = statusMeta(current.status);
    const badge = $('#lic-status-badge');
    badge.className = 'status-badge theme-' + meta.theme;
    badge.textContent = current.status_label || meta.title;
    badge.dataset.status = current.status;

    $('#lic-status-title').textContent = meta.title;
    let desc = current.message || '';
    if (current.detail) desc += (desc ? ' · ' : '') + current.detail;
    $('#lic-status-desc').textContent = desc || '—';
    $('#lic-machine-code').textContent = current.machine_code || '—';

    const lic = current.license;
    const flagHtml = (lic && lic.flag_labels && lic.flag_labels.length)
      ? lic.flag_labels.map((l) => `<span class="chip">${esc(l)}</span>`).join('')
      : '<span class="muted">—</span>';
    $('#lic-details').innerHTML = `
      <div class="detail-cell">
        <div class="detail-label">授权类型</div>
        <div class="detail-value">${esc(lic ? lic.edition_name : '—')}</div>
      </div>
      <div class="detail-cell">
        <div class="detail-label">到期日</div>
        <div class="detail-value" data-testid="lic-detail-expiry">${esc(lic ? lic.expiry_date : '—')}</div>
      </div>
      <div class="detail-cell">
        <div class="detail-label">剩余天数</div>
        <div class="detail-value" data-testid="lic-detail-remaining">${esc(lic ? remainingText(lic) : '—')}</div>
      </div>
      <div class="detail-cell">
        <div class="detail-label">最大窗口数</div>
        <div class="detail-value" data-testid="lic-detail-windows">${esc(lic ? String(lic.max_windows) : '—')}</div>
      </div>
      <div class="detail-cell">
        <div class="detail-label">签发日</div>
        <div class="detail-value">${esc(lic ? lic.issue_date : '—')}</div>
      </div>
      <div class="detail-cell">
        <div class="detail-label">序列号 / 密钥</div>
        <div class="detail-value">${esc(lic ? `#${lic.serial} · kid=${lic.kid}` : '—')}</div>
      </div>
      <div class="detail-cell wide">
        <div class="detail-label">功能位</div>
        <div class="detail-value"><div class="chip-list" data-testid="lic-detail-flags">${flagHtml}</div></div>
      </div>`;

    const warnEl = $('#lic-warnings');
    const warnings = (current.warnings || []).filter((w) => !(current.status === 'expiring' && w.code === 'expiry_reminder'));
    warnEl.innerHTML = warnings.map((w) => `<div class="warn-item">⚠️ <span>${esc(w.message)}</span></div>`).join('');
  }

  function renderGeneralPaths() {
    const p = (current && current.paths) || {};
    $('#path-license-key').textContent = p.license_key || '—';
    $('#path-state').textContent = p.state || '—';
    $('#path-revocation').textContent = p.revocation || '—';
  }

  function renderAll() {
    renderTopbarChip();
    renderHeroDate();
    renderHomeAlert();
    renderStats();
    renderFeatureCards();
    renderSidePanel();
    renderLicenseTab();
    renderGeneralPaths();
  }

  // ------------------------------------------------------------------
  // 加载状态 & 激活
  // ------------------------------------------------------------------
  async function loadStatus(showRefreshToast) {
    try {
      const res = await fetch('/api/license/status', { cache: 'no-store' });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      current = await res.json();
      renderAll();
      if (showRefreshToast) toast('授权状态已刷新');
    } catch (err) {
      if (showRefreshToast) {
        toast('刷新失败：' + (err && err.message ? err.message : err), 'error');
        return;
      }
      renderLoadError(err);
    }
  }

  function renderLoadError(err) {
    const slot = $('#home-alert');
    slot.classList.remove('hidden');
    slot.innerHTML = `
      <div class="alert-banner danger" data-testid="license-error-banner">
        <span class="alert-icon" aria-hidden="true">⚠️</span>
        <div class="alert-text">
          <strong>无法读取授权状态</strong>
          <span>${esc(err && err.message ? err.message : String(err))}</span>
        </div>
        <button type="button" class="btn btn-small btn-danger-outline" id="retry-load">重试</button>
      </div>`;
    const btn = $('#retry-load');
    if (btn) btn.addEventListener('click', () => loadStatus(false));
  }

  function updateCodeCount() {
    const input = $('#license-code-input');
    const count = $('#code-count');
    if (!input || !count) return;
    const len = cleanCode(input.value).length;
    count.textContent = `已识别 ${len} / 160 字符`;
    count.classList.toggle('ok', len === 160);
    count.classList.toggle('bad', len > 0 && len !== 160);
  }

  function showActivationMessage(kind, title, text) {
    const box = $('#activation-message');
    box.className = `message ${kind}`;
    box.dataset.kind = kind;
    box.innerHTML = `<div class="message-title">${esc(title)}</div>` +
      (text ? `<div class="message-text">${esc(text)}</div>` : '');
  }

  function hideActivationMessage() {
    const box = $('#activation-message');
    if (!box) return;
    box.className = 'message hidden';
    box.removeAttribute('data-kind');
    box.innerHTML = '';
  }

  function setActivating(value) {
    activating = value;
    const btn = $('#activate-button');
    const input = $('#license-code-input');
    if (btn) {
      btn.disabled = value;
      btn.textContent = value ? '校验中…' : '激活授权';
    }
    if (input) input.disabled = value;
  }

  function handlePaste(e) {
    const cd = e.clipboardData || window.clipboardData;
    if (!cd) return;
    const text = cd.getData('text/plain') || cd.getData('text');
    if (!text || !text.trim()) return;
    e.preventDefault();
    const input = $('#license-code-input');
    input.value = formatCodeFromText(text);
    updateCodeCount();
    hideActivationMessage();
  }

  async function handleActivate(e) {
    if (e) e.preventDefault();
    if (activating) return;
    const input = $('#license-code-input');
    const raw = input.value;
    const cleaned = cleanCode(raw);
    if (!cleaned) {
      showActivationMessage('error', '激活失败', '请先粘贴授权码后再点击激活。');
      input.focus();
      return;
    }
    setActivating(true);
    hideActivationMessage();
    try {
      const res = await fetch('/api/license/activate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code: raw }),
      });
      let data = null;
      try { data = await res.json(); } catch (err) { data = null; }
      if (!res.ok || !data) {
        const msg = (data && (data.error || data.detail)) || `服务器返回 ${res.status}`;
        throw new Error(msg);
      }
      if (data.status) {
        current = data.status;
        renderAll();
      }
      const act = data.activation || {};
      if (act.ok) {
        const lic = data.status && data.status.license;
        const summary = lic ? `${lic.edition_name} · 到期 ${lic.expiry_date}（${remainingText(lic)}）` : '';
        showActivationMessage('success', '激活成功', summary);
        if (autoClear) {
          input.value = '';
          updateCodeCount();
        }
        toast('授权激活成功');
      } else {
        const parts = [act.message || '授权码无效，请检查后重试。'];
        if (act.detail) parts.push('详情：' + act.detail);
        showActivationMessage('error', '激活失败', parts.join('\n'));
      }
    } catch (err) {
      showActivationMessage('error', '激活失败', '请求失败：' + (err && err.message ? err.message : String(err)));
    } finally {
      setActivating(false);
    }
  }

  // ------------------------------------------------------------------
  // 弹窗 / 标签页 / 菜单
  // ------------------------------------------------------------------
  function syncBodyLock() {
    const settingsOpen = !$('#settings-modal').classList.contains('hidden');
    const catalogOpen = !$('#catalog-modal').classList.contains('hidden');
    document.body.classList.toggle('modal-open', settingsOpen || catalogOpen);
  }

  function selectTab(name) {
    for (const tab of $$('.tab')) {
      const active = tab.dataset.tab === name;
      tab.classList.toggle('active', active);
      tab.setAttribute('aria-selected', active ? 'true' : 'false');
    }
    for (const panel of $$('.tab-panel')) {
      panel.classList.toggle('hidden', panel.dataset.panel !== name);
    }
  }

  function openSettings(tab) {
    $('#settings-modal').classList.remove('hidden');
    selectTab(tab || 'general');
    syncBodyLock();
    closeToolMenu();
  }

  function closeSettings() {
    $('#settings-modal').classList.add('hidden');
    syncBodyLock();
  }

  function openLicenseTab() {
    openSettings('license');
  }

  function toggleToolMenu() {
    const menu = $('#tool-menu');
    const btn = $('#tool-menu-button');
    const willShow = menu.classList.contains('hidden');
    menu.classList.toggle('hidden', !willShow);
    btn.setAttribute('aria-expanded', willShow ? 'true' : 'false');
  }

  function closeToolMenu() {
    const menu = $('#tool-menu');
    const btn = $('#tool-menu-button');
    if (!menu || !btn) return;
    menu.classList.add('hidden');
    btn.setAttribute('aria-expanded', 'false');
  }

  async function openCatalog() {
    closeToolMenu();
    const modal = $('#catalog-modal');
    modal.classList.remove('hidden');
    syncBodyLock();
    const body = $('#catalog-body');
    if (catalogCache) {
      renderCatalog();
      return;
    }
    body.textContent = '正在加载平台目录…';
    try {
      const res = await fetch('/api/catalog', { cache: 'no-store' });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      catalogCache = await res.json();
      renderCatalog();
    } catch (err) {
      body.innerHTML = `<div class="notice"><strong>平台目录加载失败</strong><p>${esc(err && err.message ? err.message : String(err))}</p></div>`;
    }
  }

  function renderCatalog() {
    const data = catalogCache;
    if (!data) return;
    $('#catalog-sub').textContent = `共 ${data.count} 个平台 · ${data.drivable_count} 个可直接驱动`;
    const rows = (data.platforms || []).map((p) => `
      <tr>
        <td>${esc(p.name)}</td>
        <td><code>${esc(p.key)}</code></td>
        <td>${esc(p.family || '—')}</td>
        <td class="url">${esc(p.login || '—')}</td>
        <td>${p.drivable
          ? `<span class="catalog-badge yes">可驱动${p.confidence ? ' · ' + esc(p.confidence) : ''}</span>`
          : '<span class="catalog-badge">仅目录</span>'}</td>
      </tr>`).join('');
    $('#catalog-body').innerHTML = `
      <div class="catalog-table-wrap">
        <table class="catalog-table">
          <thead><tr><th>平台</th><th>标识</th><th>家族</th><th>登录入口</th><th>状态</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  }

  function closeCatalog() {
    $('#catalog-modal').classList.add('hidden');
    syncBodyLock();
  }

  // ------------------------------------------------------------------
  // 绑定事件 & 启动
  // ------------------------------------------------------------------
  function bindStaticEvents() {
    $('#settings-button').addEventListener('click', () => openSettings('general'));
    $('#topbar-license-chip').addEventListener('click', openLicenseTab);
    $('#side-open-license').addEventListener('click', openLicenseTab);
    $('#side-copy-mc').addEventListener('click', () => copyMachineCode('机器码已复制'));
    $('#lic-copy-mc').addEventListener('click', () => copyMachineCode('机器码已复制'));
    $('#lic-refresh').addEventListener('click', () => loadStatus(true));
    $('#modal-close').addEventListener('click', closeSettings);
    $('#settings-modal').addEventListener('click', (e) => {
      if (e.target === e.currentTarget) closeSettings();
    });
    for (const tab of $$('.tab')) {
      tab.addEventListener('click', () => selectTab(tab.dataset.tab));
    }
    const autoClearBox = $('#pref-autoclear');
    autoClearBox.addEventListener('change', () => {
      autoClear = !!autoClearBox.checked;
      try { localStorage.setItem('rd.pref.autoclear', autoClear ? '1' : '0'); } catch (err) { /* ignore */ }
    });

    $('#activate-form').addEventListener('submit', handleActivate);
    const input = $('#license-code-input');
    input.addEventListener('input', () => {
      updateCodeCount();
      const box = $('#activation-message');
      if (box && box.dataset.kind === 'error') hideActivationMessage();
    });
    input.addEventListener('paste', handlePaste);
    $('#clear-code').addEventListener('click', () => {
      input.value = '';
      updateCodeCount();
      hideActivationMessage();
      input.focus();
    });

    $('#tool-menu-button').addEventListener('click', (e) => {
      e.stopPropagation();
      toggleToolMenu();
    });
    $('#menu-license').addEventListener('click', () => { closeToolMenu(); openLicenseTab(); });
    $('#menu-copy-mc').addEventListener('click', () => { closeToolMenu(); copyMachineCode('机器码已复制'); });
    $('#menu-catalog').addEventListener('click', () => { closeToolMenu(); openCatalog(); });
    $('#menu-about').addEventListener('click', () => { closeToolMenu(); openSettings('about'); });

    $('#catalog-close').addEventListener('click', closeCatalog);
    $('#catalog-modal').addEventListener('click', (e) => {
      if (e.target === e.currentTarget) closeCatalog();
    });

    for (const btn of $$('.copy-cmd')) {
      btn.addEventListener('click', () => copyText(btn.dataset.copy || '', '命令已复制'));
    }

    document.addEventListener('click', (e) => {
      if (!e.target.closest || !e.target.closest('.menu-wrap')) closeToolMenu();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      if (!$('#catalog-modal').classList.contains('hidden')) { closeCatalog(); return; }
      if (!$('#settings-modal').classList.contains('hidden')) { closeSettings(); return; }
      closeToolMenu();
    });
  }

  function init() {
    bindStaticEvents();
    try {
      const saved = localStorage.getItem('rd.pref.autoclear');
      autoClear = saved !== '0';
    } catch (err) { autoClear = true; }
    const autoClearBox = $('#pref-autoclear');
    if (autoClearBox) autoClearBox.checked = autoClear;
    updateCodeCount();
    loadStatus(false);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
