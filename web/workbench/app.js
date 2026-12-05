/**
 * 招商工作台 · 公海线索页（工单 2801 联调用的最小页面）。
 * 对接点：真实工作台由 S3-SALES 提供，本页只复刻“公海列表 + 领取按钮 + 提示”这一段，
 * 接口约定见 docs/api.md（GET /api/v1/pool、POST /api/v1/leads/{id}/claim）。
 */
(function () {
  const API = '/api/v1';
  const params = new URLSearchParams(location.search);
  const actorId = params.get('actor') || params.get('user') || '';
  const actorName = params.get('name') || '顾问 A';

  const $ = (id) => document.getElementById(id);
  const state = { limit: null, active: 0 };

  function headers() {
    return { 'Content-Type': 'application/json', 'X-Actor-Id': actorId };
  }

  function toast(message, kind) {
    const layer = $('toast-layer');
    const el = document.createElement('div');
    el.className = 'toast ' + (kind || 'info');
    el.dataset.testid = 'toast';
    el.textContent = message;
    layer.appendChild(el);
    setTimeout(() => {
      el.classList.add('toast-out');
    }, 6000);
  }

  function renderBadge() {
    const badge = $('limit-badge');
    const reached = state.limit !== null && state.active >= state.limit;
    badge.textContent = reached
      ? `已达上限 ${state.active}/${state.limit}`
      : `还可领取 ${state.limit === null ? '-' : Math.max(state.limit - state.active, 0)} 条`;
    badge.classList.toggle('warning', reached);
    $('active-count').textContent = state.active;
    $('claim-limit').textContent = state.limit === null ? '-' : state.limit;
  }

  async function loadMe() {
    const response = await fetch(API + '/me/claims', { headers: headers() });
    if (!response.ok) {
      toast('加载在跟数量失败：' + response.status, 'error');
      return;
    }
    const body = await response.json();
    state.active = body.active_count;
    state.limit = body.limit;
    renderBadge();
  }

  async function loadMyLeads() {
    const response = await fetch(API + '/me/leads', { headers: headers() });
    if (!response.ok) return;
    const body = await response.json();
    const list = $('my-leads');
    list.innerHTML = '';
    $('my-leads-total').textContent = body.total + ' 条';
    $('my-leads-empty').hidden = body.total > 0;
    body.items.forEach((item) => {
      const li = document.createElement('li');
      li.className = 'lead-row';
      li.dataset.testid = 'my-lead-row';

      const info = document.createElement('div');
      info.className = 'lead-info';
      const name = document.createElement('div');
      name.className = 'lead-name';
      name.textContent = item.name;
      const meta = document.createElement('div');
      meta.className = 'lead-company';
      const last = item.last_effective_followup_at
        ? '最近有效跟进 ' + formatTime(item.last_effective_followup_at)
        : '尚无有效跟进（领取于 ' + formatTime(item.claimed_at) + '）';
      meta.textContent = `${item.company_name} · ${last} · 已闲置 ${item.idle_hours} 小时`;
      info.append(name, meta);
      li.append(info);
      list.appendChild(li);
    });
  }

  async function loadNotifications() {
    const response = await fetch(API + '/notifications', { headers: headers() });
    if (!response.ok) return;
    const body = await response.json();
    const list = $('notifications');
    list.innerHTML = '';
    $('notifications-empty').hidden = body.total > 0;
    body.items.forEach((item) => {
      const li = document.createElement('li');
      li.className = 'notice-row';
      li.dataset.testid = 'notification-row';
      const title = document.createElement('div');
      title.className = 'notice-title';
      title.textContent = `${item.title} · ${formatTime(item.created_at)}`;
      const bodyEl = document.createElement('div');
      bodyEl.className = 'notice-body';
      bodyEl.textContent = item.body;
      li.append(title, bodyEl);
      list.appendChild(li);
    });
  }

  function formatTime(iso) {
    if (!iso) return '-';
    return iso.slice(0, 16).replace('T', ' ');
  }

  async function loadPool() {
    const response = await fetch(API + '/pool', { headers: headers() });
    const body = await response.json();
    const list = $('pool-list');
    list.innerHTML = '';
    $('pool-empty').hidden = body.total > 0;
    body.items.forEach((item) => {
      const li = document.createElement('li');
      li.className = 'lead-row';
      li.dataset.testid = 'pool-row';

      const info = document.createElement('div');
      info.className = 'lead-info';
      const name = document.createElement('div');
      name.className = 'lead-name';
      name.textContent = item.name;
      const company = document.createElement('div');
      company.className = 'lead-company';
      company.textContent = item.company_name;
      info.append(name, company);

      const button = document.createElement('button');
      button.className = 'primary claim-button';
      button.dataset.testid = 'claim-button';
      button.dataset.leadId = item.lead_id;
      button.textContent = '领取';
      button.addEventListener('click', () => claim(item.lead_id, button));

      li.append(info, button);
      list.appendChild(li);
    });
  }

  async function claim(leadId, button) {
    button.disabled = true;
    button.textContent = '领取中…';
    try {
      const response = await fetch(API + '/leads/' + leadId + '/claim', {
        method: 'POST',
        headers: headers(),
      });
      const body = await response.json();
      if (response.status === 409 && body.code === 'LEAD_CLAIM_LIMIT') {
        // 平台验收点：第 31 条领取的页面提示
        toast(`领取失败：${body.message}`, 'error');
        state.active = body.active_count;
        state.limit = body.limit;
        renderBadge();
        return;
      }
      if (!response.ok) {
        toast(`领取失败（${body.code || response.status}）：${body.message || ''}`, 'error');
        return;
      }
      state.active = body.active_count;
      state.limit = body.limit;
      renderBadge();
      toast('领取成功，已加入我的在跟线索。', 'success');
      await Promise.all([loadPool(), loadMyLeads()]);
    } catch (error) {
      toast('网络异常：' + error.message, 'error');
    } finally {
      button.disabled = false;
      button.textContent = '领取';
    }
  }

  function boot() {
    $('current-user').textContent = actorName;
    if (!actorId) {
      toast('缺少 actor 参数，无法识别当前业务员。', 'error');
      return;
    }
    loadMe();
    loadMyLeads();
    loadNotifications();
    loadPool();
    $('refresh').addEventListener('click', () => {
      loadMe();
      loadMyLeads();
      loadPool();
    });
    $('refresh-notifications').addEventListener('click', loadNotifications);
  }

  boot();
})();
