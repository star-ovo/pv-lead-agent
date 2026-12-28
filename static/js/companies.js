/* 客户列表、筛选、批量操作与详情抽屉 */
CRM.companyState = { items: [], total: 0, offset: 0, limit: 20, selected: new Set(), filters: {} };

function readCompanyFilters() {
  const filters = {};
  const q = qs('#f-q').value.trim();
  if (q) filters.q = q;
  const status = qs('#f-status').value;
  if (status && status !== 'all') filters.status = status;
  const country = qs('#f-country').value;
  if (country) filters.country = country;
  const tag = qs('#f-tag').value.trim();
  if (tag) filters.tag = tag;
  const score = qs('#f-score').value;
  if (score === 'unscored') {
    filters.unscored = '1';
  } else if (score) {
    const parts = score.split('-');
    filters.min_score = parts[0];
    filters.max_score = parts[1];
  }
  const sort = qs('#f-sort').value;
  if (sort) filters.sort = sort;
  return filters;
}

async function loadCompanies(offset) {
  const state = CRM.companyState;
  if (typeof offset === 'number') state.offset = offset;
  const params = new URLSearchParams();
  Object.keys(state.filters).forEach(function (key) {
    if (state.filters[key] !== '' && state.filters[key] !== null) params.set(key, state.filters[key]);
  });
  params.set('limit', state.limit);
  params.set('offset', state.offset);
  const wrap = qs('#company-table');
  wrap.innerHTML = '<div class="empty">加载中…</div>';
  try {
    const data = await api('/companies?' + params.toString());
    state.items = data.items;
    state.total = data.total;
    const pageIds = data.items.map(function (item) { return item.id; });
    state.selected = new Set(Array.from(state.selected).filter(function (id) { return pageIds.indexOf(id) >= 0; }));
    renderCompanies();
  } catch (err) {
    wrap.innerHTML = emptyBlock('加载失败：' + err.message);
  }
}

function renderCompanies() {
  const state = CRM.companyState;
  const wrap = qs('#company-table');
  qs('#company-sub').textContent = '共 ' + state.total + ' 家客户 · 当前筛选条件会同步用于导出';
  if (!state.items.length) {
    wrap.innerHTML = emptyBlock('没有符合条件的客户');
    qs('#company-pager').innerHTML = '';
    updateSelectedCount();
    return;
  }
  wrap.innerHTML = '<table class="data"><thead><tr>' +
    '<th style="width:34px"></th><th>公司</th><th>国家/地区</th><th>类型</th><th>评分</th>' +
    '<th>状态</th><th>下次跟进</th><th>来源</th><th>标签</th><th>操作</th></tr></thead><tbody>' +
    state.items.map(function (company) {
      const checked = state.selected.has(company.id) ? ' checked' : '';
      const website = company.website
        ? '<a href="' + esc(company.website) + '" target="_blank" rel="noopener">' + esc(company.domain || company.website) + '</a>'
        : '<span class="muted">' + esc(company.email || '暂无官网') + '</span>';
      return '<tr data-id="' + company.id + '">' +
        '<td><input type="checkbox" class="row-check" data-id="' + company.id + '"' + checked + '></td>' +
        '<td class="cell-company">' +
          '<div class="name" onclick="openCompany(' + company.id + ')">' + esc(company.name) + '</div>' +
          '<div class="sub">' + website + '</div>' +
        '</td>' +
        '<td>' + esc(company.country || '—') + '</td>' +
        '<td>' + esc(company.company_type || '未知') + '</td>' +
        '<td>' + scoreBadge(company.ai_score, company.ai_mode) + '</td>' +
        '<td>' + statusPill(company.status) + '</td>' +
        '<td>' + (company.next_follow_up ? '<span' + (company.next_follow_up < new Date().toISOString().slice(0, 10) ? ' style="color:#b91c1c"' : '') + '>' + fmtDate(company.next_follow_up) + '</span>' : '—') + '</td>' +
        '<td>' + esc(company.source_channel || '—') + '</td>' +
        '<td>' + tagsHtml(company.tags) + '</td>' +
        '<td class="cell-actions">' +
          '<button class="btn small" onclick="openCompany(' + company.id + ')">详情</button>' +
          '<button class="btn small" onclick="openEmailModalFor(' + company.id + ')">写信</button>' +
        '</td>' +
      '</tr>';
    }).join('') + '</tbody></table>';

  const totalPages = Math.max(1, Math.ceil(state.total / state.limit));
  const page = Math.floor(state.offset / state.limit) + 1;
  qs('#company-pager').innerHTML =
    '<span>第 ' + page + ' / ' + totalPages + ' 页</span>' +
    '<button class="btn small" data-page="prev"' + (page <= 1 ? ' disabled' : '') + '>上一页</button>' +
    '<button class="btn small" data-page="next"' + (page >= totalPages ? ' disabled' : '') + '>下一页</button>';
  updateSelectedCount();
}

function updateSelectedCount() {
  const state = CRM.companyState;
  const count = state.selected.size;
  qs('#selected-count').textContent = '已选 ' + count + ' 家';
  const allChecked = state.items.length > 0 && state.items.every(function (item) { return state.selected.has(item.id); });
  qs('#select-all').checked = allChecked;
}

async function openCompanyForm() {
  const typeOptions = (CRM.meta.company_types || []).map(function (type) {
    return '<option value="' + esc(type) + '"' + (type === '未知' ? ' selected' : '') + '>' + esc(type) + '</option>';
  }).join('');
  const modal = openModal({
    title: '新建客户',
    width: '680px',
    body: '<div class="form-grid">' +
      '<label class="span-2">公司名称 *<input id="nc-name" placeholder="例如 Sun Power Trading GmbH"></label>' +
      '<label>官网<input id="nc-website" placeholder="https://example.com"></label>' +
      '<label>国家/地区<input id="nc-country" placeholder="Germany"></label>' +
      '<label>类型<select id="nc-type">' + typeOptions + '</select></label>' +
      '<label>状态<select id="nc-status">' + statusOptions() + '</select></label>' +
      '<label>主营产品<input id="nc-products"></label>' +
      '<label>规模线索<input id="nc-size" placeholder="例如 20-50 人"></label>' +
      '<label>邮箱<input id="nc-email"></label>' +
      '<label>电话<input id="nc-phone"></label>' +
      '<label>地址<input id="nc-address"></label>' +
      '<label>标签<input id="nc-tags" placeholder="用逗号分隔"></label>' +
      '<label>下次跟进<input id="nc-follow" type="date"></label>' +
      '<label class="span-2">备注<textarea id="nc-notes" rows="3"></textarea></label>' +
    '</div>',
    actions: [
      { label: '取消', onClick: function () { modal.close(); } },
      {
        label: '保存', class: 'primary', onClick: async function () {
          const name = modal.root.querySelector('#nc-name').value.trim();
          if (!name) return toast('请填写公司名称', 'err');
          const payload = {
            name: name,
            website: modal.root.querySelector('#nc-website').value.trim(),
            country: modal.root.querySelector('#nc-country').value.trim(),
            company_type: modal.root.querySelector('#nc-type').value,
            status: modal.root.querySelector('#nc-status').value,
            main_products: modal.root.querySelector('#nc-products').value.trim(),
            size_hint: modal.root.querySelector('#nc-size').value.trim(),
            email: modal.root.querySelector('#nc-email').value.trim(),
            phone: modal.root.querySelector('#nc-phone').value.trim(),
            address: modal.root.querySelector('#nc-address').value.trim(),
            tags: modal.root.querySelector('#nc-tags').value.trim(),
            next_follow_up: modal.root.querySelector('#nc-follow').value,
            notes: modal.root.querySelector('#nc-notes').value.trim(),
            source_channel: '手动',
          };
          try {
            const res = await api('/companies', { method: 'POST', body: payload });
            toast(res.message);
            modal.close();
            await loadCompanies(0);
            refreshMeta();
            refreshFollowupChip();
            if (res.duplicate) openCompany(res.id);
          } catch (err) {
            toast(err.message, 'err');
          }
        },
      },
    ],
  });
}

function statusOptions() {
  return (CRM.meta.statuses || []).map(function (status) {
    return '<option value="' + esc(status) + '">' + esc(status) + '</option>';
  }).join('');
}

async function bulkAction(action) {
  const state = CRM.companyState;
  const ids = Array.from(state.selected);
  if (!ids.length) return toast('请先勾选客户', 'err');
  try {
    if (action === 'score') {
      const res = await api('/companies/score-batch', { method: 'POST', body: { ids: ids } });
      toast('已提交 AI 评分任务（' + ids.length + ' 家）');
      watchJob(res.job_id, afterBulk);
    } else if (action === 'crawl') {
      const res = await api('/companies/crawl-batch', { method: 'POST', body: { ids: ids, score: true } });
      toast('已提交官网深挖任务（' + ids.length + ' 家），完成后自动评分');
      watchJob(res.job_id, afterBulk);
    } else if (action === 'export') {
      window.location.href = '/api/export/companies.xlsx?ids=' + ids.join(',');
    } else if (action === 'delete') {
      const ok = await confirmBox('确定删除选中的 ' + ids.length + ' 家客户？关联的联系人、商机、跟进记录会一并删除。', true);
      if (!ok) return;
      for (let i = 0; i < ids.length; i += 1) {
        await api('/companies/' + ids[i], { method: 'DELETE' });
      }
      toast('已删除 ' + ids.length + ' 家客户');
      state.selected.clear();
      await loadCompanies(state.offset);
      refreshMeta();
      refreshFollowupChip();
    }
  } catch (err) {
    toast(err.message, 'err');
  }
}

function afterBulk() {
  loadCompanies(CRM.companyState.offset);
  refreshMeta();
  refreshFollowupChip();
  if (CRM.view === 'dashboard') loadDashboard();
}

/* ---------- 客户详情抽屉 ---------- */
function openDrawer() {
  document.body.classList.add('drawer-open');
  qs('#drawer').setAttribute('aria-hidden', 'false');
}

function closeDrawer() {
  document.body.classList.remove('drawer-open');
  qs('#drawer').setAttribute('aria-hidden', 'true');
  CRM.detail = null;
}

async function openCompany(companyId) {
  try {
    const data = await api('/companies/' + companyId);
    CRM.detail = data;
    CRM.detailTab = 'info';
    openDrawer();
    renderDrawer();
  } catch (err) {
    toast(err.message, 'err');
  }
}

async function refreshDetail() {
  if (!CRM.detail) return;
  const id = CRM.detail.company.id;
  try {
    const data = await api('/companies/' + id);
    CRM.detail = data;
    renderDrawer();
  } catch (err) {
    toast(err.message, 'err');
  }
}

function renderDrawer() {
  if (!CRM.detail) return;
  const company = CRM.detail.company;
  qs('#drawer-title').textContent = company.name;
  qs('#drawer-sub').innerHTML = [
    esc(company.country || '未填国家'),
    company.website ? '<a href="' + esc(company.website) + '" target="_blank" rel="noopener">' + esc(company.domain || company.website) + '</a>' : '无官网',
    statusPill(company.status),
    scoreBadge(company.ai_score, company.ai_mode),
  ].join(' · ');
  qsa('#drawer-tabs button').forEach(function (btn) {
    btn.classList.toggle('active', btn.dataset.dtab === CRM.detailTab);
  });
  const body = qs('#drawer-body');
  if (CRM.detailTab === 'contacts') {
    body.innerHTML = renderContactsTab();
  } else if (CRM.detailTab === 'deals') {
    body.innerHTML = renderDealsTab();
  } else if (CRM.detailTab === 'activities') {
    body.innerHTML = renderActivitiesTab();
  } else {
    body.innerHTML = renderInfoTab();
  }
}

function inputField(label, key, value, type, extra) {
  return '<label>' + esc(label) + '<input data-field="' + key + '" type="' + (type || 'text') + '" value="' +
    esc(value || '') + '" ' + (extra || '') + '></label>';
}

function selectField(label, key, value, options) {
  return '<label>' + esc(label) + '<select data-field="' + key + '">' + options.map(function (option) {
    return '<option value="' + esc(option) + '"' + (option === value ? ' selected' : '') + '>' + esc(option) + '</option>';
  }).join('') + '</select></label>';
}

function renderInfoTab() {
  const company = CRM.detail.company;
  const reasons = reasonsOf(company.ai_reasons);
  const modeBadge = company.ai_mode === 'mock'
    ? '<span class="badge mock">本地规则评分</span>'
    : (company.ai_mode ? '<span class="badge ai">AI 评分</span>' : '<span class="badge">未评分</span>');
  let pages = [];
  try { pages = JSON.parse(company.crawl_pages || '[]'); } catch (err) { pages = []; }

  return '<div class="detail-section">' +
    '<div class="ai-panel">' +
      '<div class="ai-panel-top">' +
        '<div class="score-big">' + (company.ai_score === null || company.ai_score === undefined ? '—' : esc(company.ai_score)) + '<small> / 100</small></div>' +
        '<div>' + modeBadge + '<div class="muted small">类型：' + esc(company.company_type || '未知') +
          ' · 评分时间：' + fmtDateTime(company.ai_scored_at) + '</div></div>' +
      '</div>' +
      '<div class="small" style="color:#334155">' + esc(company.ai_summary || '尚未评分。点击下方按钮，让 AI 判断客户类型、匹配度并给出切入话术。') + '</div>' +
      (reasons.length ? '<ul class="ai-reasons">' + reasons.map(function (reason) { return '<li>' + esc(reason) + '</li>'; }).join('') + '</ul>' : '') +
      (company.ai_pitch ? '<div class="ai-pitch"><b>建议开场：</b>' + esc(company.ai_pitch) +
        ' <button class="btn small ghost" data-act="copy-pitch">复制</button></div>' : '') +
      '<div class="ai-actions">' +
        '<button class="btn small primary" data-act="score">' + (company.ai_score === null ? 'AI 评分' : '重新评分') + '</button>' +
        '<button class="btn small" data-act="crawl">官网深挖</button>' +
        '<button class="btn small" data-act="email">生成开发信</button>' +
        '<button class="btn small" data-act="linkedin">领英搜索</button>' +
      '</div>' +
    '</div>' +
  '</div>' +
  '<div class="detail-section">' +
    '<h4>基础信息</h4>' +
    '<div class="field-grid">' +
      '<label class="span-2">公司名称<input data-field="name" value="' + esc(company.name) + '"></label>' +
      inputField('官网', 'website', company.website) +
      inputField('国家/地区', 'country', company.country) +
      selectField('类型', 'company_type', company.company_type || '未知', CRM.meta.company_types || ['未知']) +
      selectField('状态', 'status', company.status, CRM.meta.statuses || []) +
      '<label class="span-2">主营产品 / 业务说明<input data-field="main_products" value="' + esc(company.main_products) + '"></label>' +
      inputField('规模线索', 'size_hint', company.size_hint) +
      inputField('标签（逗号分隔）', 'tags', company.tags) +
      inputField('邮箱', 'email', company.email) +
      inputField('电话', 'phone', company.phone) +
      '<label class="span-2">地址<input data-field="address" value="' + esc(company.address) + '"></label>' +
      inputField('下次跟进', 'next_follow_up', company.next_follow_up, 'date') +
      inputField('来源渠道', 'source_channel', company.source_channel, 'text', 'disabled') +
      '<label class="span-2">备注<textarea data-field="notes" rows="3">' + esc(company.notes) + '</textarea></label>' +
    '</div>' +
    '<div class="row" style="margin-top:12px">' +
      '<button class="btn primary" data-act="save">保存修改</button>' +
      '<span class="hint" id="detail-msg"></span>' +
      '<button class="btn danger small" data-act="delete" style="margin-left:auto">删除客户</button>' +
    '</div>' +
    '<div class="muted small" style="margin-top:10px">创建：' + fmtDateTime(company.created_at) +
      ' · 最近跟进：' + fmtDateTime(company.last_contact_at) +
      ' · 最近抓取：' + fmtDateTime(company.crawled_at) + '</div>' +
  '</div>' +
  '<div class="detail-section">' +
    '<h4>官网抓取记录</h4>' +
    (pages.length
      ? '<div class="muted small">已抓取 ' + pages.length + ' 个页面：</div><div class="sub-list" style="margin-top:6px">' +
        pages.map(function (page) {
          return '<div class="sub-item"><div class="sub-meta"><a href="' + esc(page.url) + '" target="_blank" rel="noopener">' + esc(page.url) + '</a> · ' + esc(page.type || '') + ' · HTTP ' + esc(page.status) + '</div></div>';
        }).join('') + '</div>'
      : '<div class="muted small">尚未抓取官网。点击「官网深挖」会读取首页、About、Contact 等公开页面（遵守 robots.txt）。</div>') +
  '</div>';
}

function renderContactsTab() {
  const contacts = CRM.detail.contacts || [];
  return '<div class="detail-section">' +
    '<h4>联系人（' + contacts.length + '）</h4>' +
    '<div class="sub-list">' +
      (contacts.length ? contacts.map(function (contact) {
        return '<div class="sub-item">' +
          '<div class="sub-title">' + esc(contact.name || '未命名') +
            (contact.title ? ' <span class="muted small">' + esc(contact.title) + '</span>' : '') + '</div>' +
          '<div class="sub-meta">' + esc(contact.email || '无邮箱') + ' · ' + esc(contact.phone || '无电话') +
            (contact.linkedin ? ' · <a href="' + esc(contact.linkedin) + '" target="_blank" rel="noopener">领英</a>' : '') + '</div>' +
          (contact.notes ? '<div class="sub-meta">' + esc(contact.notes) + '</div>' : '') +
          '<div class="sub-actions"><button class="btn small danger" data-act="contact-del" data-id="' + contact.id + '">删除</button></div>' +
        '</div>';
      }).join('') : emptyBlock('还没有联系人')) +
    '</div>' +
    '<div class="inline-form">' +
      '<label>姓名<input data-new="name"></label>' +
      '<label>职位<input data-new="title"></label>' +
      '<label>邮箱<input data-new="email"></label>' +
      '<label>电话<input data-new="phone"></label>' +
      '<label class="span-2">领英链接<input data-new="linkedin"></label>' +
      '<label class="span-2">备注<input data-new="notes"></label>' +
      '<div class="span-2"><button class="btn primary small" data-act="contact-add">添加联系人</button></div>' +
    '</div>' +
  '</div>';
}

function renderDealsTab() {
  const deals = CRM.detail.deals || [];
  const stageOptions = (CRM.meta.deal_stages || []).map(function (stage) {
    return '<option value="' + esc(stage) + '">' + esc(stage) + '</option>';
  }).join('');
  return '<div class="detail-section">' +
    '<h4>商机（' + deals.length + '）</h4>' +
    '<div class="sub-list">' +
      (deals.length ? deals.map(function (deal) {
        return '<div class="sub-item">' +
          '<div class="sub-title">' + esc(deal.name) + ' · ' + esc(deal.currency) + ' ' + fmtAmount(deal.amount) + '</div>' +
          '<div class="sub-meta">' + esc(deal.stage) + (deal.expected_close_date ? ' · 预计 ' + fmtDate(deal.expected_close_date) : '') + '</div>' +
          '<div class="sub-actions"><button class="btn small danger" data-act="deal-del" data-id="' + deal.id + '">删除</button></div>' +
        '</div>';
      }).join('') : emptyBlock('还没有商机')) +
    '</div>' +
    '<div class="inline-form">' +
      '<label class="span-2">商机名称<input data-new="deal_name" placeholder="例如 2026 Q1 组件采购"></label>' +
      '<label>金额<input data-new="amount" type="number" step="0.01" value="0"></label>' +
      '<label>币种<select data-new="currency"><option>USD</option><option>EUR</option><option>CNY</option></select></label>' +
      '<label>阶段<select data-new="stage">' + stageOptions + '</select></label>' +
      '<label>预计成交日<input data-new="expected_close_date" type="date"></label>' +
      '<div class="span-2"><button class="btn primary small" data-act="deal-add">添加商机</button></div>' +
    '</div>' +
  '</div>';
}

function renderActivitiesTab() {
  const activities = CRM.detail.activities || [];
  const typeOptions = (CRM.meta.activity_types || []).map(function (type) {
    return '<option value="' + esc(type) + '">' + esc(type) + '</option>';
  }).join('');
  return '<div class="detail-section">' +
    '<h4>跟进记录（' + activities.length + '）</h4>' +
    '<div class="sub-list">' +
      (activities.length ? activities.map(function (activity) {
        return '<div class="activity-row' + (activity.done ? ' activity-done' : '') + '">' +
          '<div class="act-check"><input type="checkbox" data-act="activity-toggle" data-id="' + activity.id + '"' + (activity.done ? ' checked' : '') + '></div>' +
          '<div class="activity-main">' +
            '<div class="activity-top"><span class="pill">' + esc(activity.type) + '</span>' +
              '<span class="muted small">' + fmtDateTime(activity.created_at) + '</span></div>' +
            '<div class="activity-content">' + esc(activity.content) + '</div>' +
            (activity.next_follow_up ? '<div class="activity-meta">下次跟进：' + fmtDate(activity.next_follow_up) + '</div>' : '') +
          '</div>' +
          '<button class="btn small danger" data-act="activity-del" data-id="' + activity.id + '">删除</button>' +
        '</div>';
      }).join('') : emptyBlock('还没有跟进记录')) +
    '</div>' +
    '<div class="inline-form">' +
      '<label>类型<select data-new="type">' + typeOptions + '</select></label>' +
      '<label>下次跟进<input data-new="next_follow_up" type="date"></label>' +
      '<label class="span-2">跟进内容<textarea data-new="content" rows="3" placeholder="例如：已发送开发信，等待回复"></textarea></label>' +
      '<div class="span-2"><button class="btn primary small" data-act="activity-add">添加跟进</button></div>' +
    '</div>' +
  '</div>';
}

function collectNewFields(root) {
  const data = {};
  qsa('[data-new]', root).forEach(function (el) { data[el.dataset.new] = el.value.trim(); });
  return data;
}

async function handleDrawerAction(action, target) {
  if (!CRM.detail) return;
  const company = CRM.detail.company;
  const companyId = company.id;

  if (action === 'score') {
    target.disabled = true;
    target.textContent = '评分中…';
    try {
      const res = await api('/companies/' + companyId + '/score', { method: 'POST', body: {} });
      toast(res.message || '评分完成', res.message ? 'ok' : 'ok');
      await refreshDetail();
      loadCompanies(CRM.companyState.offset);
      refreshFollowupChip();
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      target.disabled = false;
      target.textContent = '重新评分';
    }
    return;
  }

  if (action === 'crawl') {
    target.disabled = true;
    target.textContent = '抓取中…';
    try {
      const res = await api('/companies/' + companyId + '/crawl', { method: 'POST', body: {} });
      toast(res.message);
      await refreshDetail();
      loadCompanies(CRM.companyState.offset);
      refreshMeta();
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      target.disabled = false;
      target.textContent = '官网深挖';
    }
    return;
  }

  if (action === 'email') {
    openEmailModal(company);
    return;
  }

  if (action === 'linkedin') {
    openLinkedInModal({ keyword: company.main_products || company.name, country: company.country });
    return;
  }

  if (action === 'copy-pitch') {
    const ok = await copyText(company.ai_pitch || '');
    toast(ok ? '开场话术已复制' : '复制失败', ok ? 'ok' : 'err');
    return;
  }

  if (action === 'save') {
    const payload = {};
    qsa('[data-field]', qs('#drawer-body')).forEach(function (el) {
      if (el.disabled) return;
      payload[el.dataset.field] = el.value;
    });
    try {
      await api('/companies/' + companyId, { method: 'PUT', body: payload });
      toast('已保存');
      await refreshDetail();
      loadCompanies(CRM.companyState.offset);
      refreshMeta();
      refreshFollowupChip();
    } catch (err) {
      toast(err.message, 'err');
    }
    return;
  }

  if (action === 'delete') {
    const ok = await confirmBox('确定删除「' + company.name + '」？关联的联系人、商机、跟进记录会一并删除。', true);
    if (!ok) return;
    try {
      await api('/companies/' + companyId, { method: 'DELETE' });
      toast('已删除');
      closeDrawer();
      loadCompanies(CRM.companyState.offset);
      refreshMeta();
      refreshFollowupChip();
    } catch (err) {
      toast(err.message, 'err');
    }
    return;
  }

  if (action === 'contact-add') {
    const data = collectNewFields(qs('#drawer-body'));
    if (!data.name) return toast('请填写联系人姓名', 'err');
    try {
      await api('/companies/' + companyId + '/contacts', { method: 'POST', body: data });
      toast('联系人已添加');
      await refreshDetail();
    } catch (err) {
      toast(err.message, 'err');
    }
    return;
  }

  if (action === 'contact-del') {
    try {
      await api('/contacts/' + target.dataset.id, { method: 'DELETE' });
      await refreshDetail();
    } catch (err) { toast(err.message, 'err'); }
    return;
  }

  if (action === 'deal-add') {
    const data = collectNewFields(qs('#drawer-body'));
    if (!data.deal_name) return toast('请填写商机名称', 'err');
    try {
      await api('/deals', {
        method: 'POST',
        body: {
          name: data.deal_name,
          company_id: companyId,
          amount: Number(data.amount || 0),
          currency: data.currency || 'USD',
          stage: data.stage || '初步接洽',
          expected_close_date: data.expected_close_date || '',
        },
      });
      toast('商机已添加');
      await refreshDetail();
    } catch (err) { toast(err.message, 'err'); }
    return;
  }

  if (action === 'deal-del') {
    try {
      await api('/deals/' + target.dataset.id, { method: 'DELETE' });
      await refreshDetail();
    } catch (err) { toast(err.message, 'err'); }
    return;
  }

  if (action === 'activity-add') {
    const data = collectNewFields(qs('#drawer-body'));
    if (!data.content) return toast('请填写跟进内容', 'err');
    try {
      await api('/activities', {
        method: 'POST',
        body: {
          company_id: companyId,
          type: data.type || '其他',
          content: data.content,
          next_follow_up: data.next_follow_up || '',
        },
      });
      toast('跟进已记录');
      await refreshDetail();
      loadCompanies(CRM.companyState.offset);
      refreshFollowupChip();
    } catch (err) { toast(err.message, 'err'); }
    return;
  }

  if (action === 'activity-toggle') {
    try {
      await api('/activities/' + target.dataset.id, { method: 'PUT', body: { done: target.checked } });
      await refreshDetail();
      refreshFollowupChip();
    } catch (err) { toast(err.message, 'err'); }
    return;
  }

  if (action === 'activity-del') {
    try {
      await api('/activities/' + target.dataset.id, { method: 'DELETE' });
      await refreshDetail();
    } catch (err) { toast(err.message, 'err'); }
  }
}

/* ---------- 开发信 ---------- */
async function openEmailModalFor(companyId) {
  try {
    const data = await api('/companies/' + companyId);
    openEmailModal(data.company);
  } catch (err) {
    toast(err.message, 'err');
  }
}

function openEmailModal(company) {
  const modal = openModal({
    title: '生成英文开发信 · ' + company.name,
    width: '800px',
    body: '<div class="form-grid">' +
      '<label>模板类型<select id="em-type">' +
        '<option value="inquiry">询盘型（了解采购需求）</option>' +
        '<option value="new_product">新品推荐型</option>' +
        '<option value="price_followup">价格跟进型</option>' +
      '</select></label>' +
      '<label>长度<select id="em-length">' +
        '<option value="short">短（80-110 词）</option>' +
        '<option value="medium" selected>中（130-180 词）</option>' +
        '<option value="long">长（220-280 词）</option>' +
      '</select></label>' +
      '<label>语气<select id="em-tone">' +
        '<option value="formal">专业克制</option>' +
        '<option value="friendly">友好自然</option>' +
        '<option value="concise">直接简洁</option>' +
      '</select></label>' +
      '<label>额外要求<input id="em-extra" placeholder="例如强调储能产品或交期"></label>' +
      '<div class="span-2 form-actions">' +
        '<button class="btn primary" id="em-gen">生成开发信</button>' +
        '<span class="hint" id="em-hint">会引用该客户官网里抓取到的业务信息</span>' +
      '</div>' +
    '</div>' +
    '<div id="em-result" class="hidden" style="margin-top:16px">' +
      '<label>主题<input id="em-subject"></label>' +
      '<label style="margin-top:10px">正文<textarea id="em-body" rows="16"></textarea></label>' +
      '<div class="row" style="margin-top:8px">' +
        '<button class="btn small" id="em-copy-subject">复制主题</button>' +
        '<button class="btn small" id="em-copy">复制全文</button>' +
        '<button class="btn small primary" id="em-save">保存为模板</button>' +
        '<span class="hint" id="em-mode"></span>' +
      '</div>' +
    '</div>',
    actions: [{ label: '关闭', onClick: function () { modal.close(); } }],
  });

  const root = modal.root;
  root.querySelector('#em-gen').addEventListener('click', async function () {
    const btn = root.querySelector('#em-gen');
    btn.disabled = true;
    btn.textContent = '生成中…';
    try {
      const res = await api('/companies/' + company.id + '/email', {
        method: 'POST',
        body: {
          template_type: root.querySelector('#em-type').value,
          length: root.querySelector('#em-length').value,
          tone: root.querySelector('#em-tone').value,
          extra: root.querySelector('#em-extra').value.trim(),
        },
      });
      root.querySelector('#em-result').classList.remove('hidden');
      root.querySelector('#em-subject').value = res.subject;
      root.querySelector('#em-body').value = res.body;
      root.querySelector('#em-mode').innerHTML = res.mode === 'mock'
        ? '<span class="badge mock">本地模板</span> ' + esc(res.message || '')
        : '<span class="badge ai">AI 生成</span>';
      toast('开发信已生成，可编辑后复制');
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      btn.disabled = false;
      btn.textContent = '重新生成';
    }
  });

  root.querySelector('#em-copy-subject').addEventListener('click', async function () {
    const ok = await copyText(root.querySelector('#em-subject').value);
    toast(ok ? '主题已复制' : '复制失败', ok ? 'ok' : 'err');
  });

  root.querySelector('#em-copy').addEventListener('click', async function () {
    const text = root.querySelector('#em-subject').value + '\n\n' + root.querySelector('#em-body').value;
    const ok = await copyText(text);
    toast(ok ? '主题与正文已复制' : '复制失败', ok ? 'ok' : 'err');
  });

  root.querySelector('#em-save').addEventListener('click', async function () {
    const subject = root.querySelector('#em-subject').value.trim();
    const body = root.querySelector('#em-body').value.trim();
    if (!body) return toast('正文为空，无法保存', 'err');
    const name = await promptBox('保存为邮件模板', '模板名称', company.name + ' · ' + (TEMPLATE_TYPE_LABEL[root.querySelector('#em-type').value] || '开发信'));
    if (!name) return;
    try {
      await api('/email-templates', {
        method: 'POST',
        body: { name: name, subject: subject, body: body, template_type: root.querySelector('#em-type').value },
      });
      toast('已保存到邮件模板');
    } catch (err) {
      toast(err.message, 'err');
    }
  });
}

/* ---------- 初始化 ---------- */
document.addEventListener('DOMContentLoaded', function () {
  const tableWrap = qs('#company-table');
  if (!tableWrap) return;
  tableWrap.addEventListener('change', function (event) {
    if (!event.target.classList.contains('row-check')) return;
    const id = Number(event.target.dataset.id);
    if (event.target.checked) CRM.companyState.selected.add(id);
    else CRM.companyState.selected.delete(id);
    updateSelectedCount();
  });

  qs('#select-all').addEventListener('change', function (event) {
    const state = CRM.companyState;
    state.items.forEach(function (item) {
      if (event.target.checked) state.selected.add(item.id);
      else state.selected.delete(item.id);
    });
    qsa('.row-check', tableWrap).forEach(function (box) { box.checked = event.target.checked; });
    updateSelectedCount();
  });

  qs('#btn-filter').addEventListener('click', function () {
    CRM.companyState.filters = readCompanyFilters();
    loadCompanies(0);
  });
  qs('#btn-reset-filter').addEventListener('click', function () {
    qs('#f-q').value = '';
    qs('#f-status').value = 'all';
    qs('#f-country').value = '';
    qs('#f-score').value = '';
    qs('#f-tag').value = '';
    qs('#f-sort').value = 'created_desc';
    CRM.companyState.filters = {};
    loadCompanies(0);
  });
  qs('#f-q').addEventListener('keydown', function (event) {
    if (event.key === 'Enter') qs('#btn-filter').click();
  });

  qs('#btn-new-company').addEventListener('click', openCompanyForm);

  qsa('[data-bulk]').forEach(function (btn) {
    btn.addEventListener('click', function () { bulkAction(btn.dataset.bulk); });
  });

  qs('#btn-export-filtered').addEventListener('click', function () {
    const params = new URLSearchParams();
    Object.keys(CRM.companyState.filters).forEach(function (key) {
      params.set(key, CRM.companyState.filters[key]);
    });
    window.location.href = '/api/export/companies.xlsx?' + params.toString();
  });

  qs('#company-pager').addEventListener('click', function (event) {
    const btn = event.target.closest('[data-page]');
    if (!btn) return;
    const state = CRM.companyState;
    const step = btn.dataset.page === 'next' ? state.limit : -state.limit;
    loadCompanies(Math.max(0, state.offset + step));
  });

  qsa('#drawer-tabs button').forEach(function (btn) {
    btn.addEventListener('click', function () {
      CRM.detailTab = btn.dataset.dtab;
      renderDrawer();
    });
  });

  qs('#drawer-close').addEventListener('click', closeDrawer);
  qs('#drawer-mask').addEventListener('click', closeDrawer);

  qs('#drawer-body').addEventListener('click', function (event) {
    const target = event.target.closest('[data-act]');
    if (!target) return;
    const action = target.dataset.act;
    if (action === 'activity-toggle') return;
    handleDrawerAction(action, target);
  });

  qs('#drawer-body').addEventListener('change', function (event) {
    const target = event.target.closest('[data-act="activity-toggle"]');
    if (target) handleDrawerAction('activity-toggle', target);
  });
});
