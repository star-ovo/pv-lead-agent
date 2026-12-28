/* 待办中心：Agent 产出的线索 / 开发信 / 跟进提醒，采纳后才进入客户库 */
CRM.todoState = CRM.todoState || {
  type: 'lead',
  q: '',
  items: [],
  selected: {},
  offset: 0,
  total: 0,
  limit: 30,
  counts: { lead: 0, email: 0, followup: 0 },
  accepted: 0,
  ignored: 0,
};

const TODO_TYPE_TEXT = { lead: '待审核线索', email: '待确认开发信', followup: '待跟进客户' };

function todoTypeText(type) {
  return TODO_TYPE_TEXT[type] || type || '待办';
}

function todoSelectedIds() {
  return Object.keys(CRM.todoState.selected).filter(function (id) {
    return CRM.todoState.selected[id];
  }).map(Number);
}

function updateTodoSelectionUI() {
  const ids = todoSelectedIds();
  qs('#todo-selected').textContent = '已选 ' + ids.length + ' 条';
  const boxes = qsa('#todo-list .todo-check');
  const allChecked = boxes.length > 0 && boxes.every(function (box) { return box.checked; });
  const selectAll = qs('#todo-select-all');
  if (selectAll) selectAll.checked = allChecked;
  qs('#btn-todo-accept-batch').disabled = ids.length === 0;
}

function todoReasonsHtml(raw) {
  const reasons = reasonsOf(raw);
  if (!reasons.length) return '';
  return '<ul class="todo-reasons">' + reasons.map(function (reason) {
    return '<li>' + esc(reason) + '</li>';
  }).join('') + '</ul>';
}

function todoContactHtml(todo) {
  const parts = [];
  if (todo.email) parts.push('<a href="mailto:' + esc(todo.email) + '">' + esc(todo.email) + '</a>');
  if (todo.phone) parts.push('<span>' + esc(todo.phone) + '</span>');
  return parts.length ? parts.join('<span class="dot">·</span>') : '<span class="muted">未抓到联系方式，采纳后需人工补充</span>';
}

function todoCard(todo) {
  const handled = todo.status !== 'pending';
  const statusPillHtml = handled
    ? '<span class="pill ' + (todo.status === 'accepted' ? 'job-done' : 'job-lost') + '">' +
      (todo.status === 'accepted' ? '已采纳' : '已忽略') + '</span>'
    : '';
  const checker = handled
    ? '<span class="todo-index">#' + todo.id + '</span>'
    : '<input type="checkbox" class="todo-check" data-id="' + todo.id + '"' + (CRM.todoState.selected[todo.id] ? ' checked' : '') + '>';

  let extra = '';
  if (todo.todo_type === 'email') {
    extra =
      '<div class="todo-mail">' +
        '<div class="todo-mail-subject">' + esc(todo.email_subject || '（无主题）') + '</div>' +
        '<div class="todo-mail-body">' + esc(todo.email_body || '') + '</div>' +
      '</div>';
  } else if (todo.todo_type === 'followup') {
    extra = '<div class="todo-note">' + esc(todo.note || '已到计划跟进日期') + '</div>';
  }

  let actions = '';
  if (!handled) {
    if (todo.todo_type === 'lead') {
      actions =
        '<button class="btn small primary" data-act="accept">采纳入库</button>' +
        '<button class="btn small" data-act="email">生成开发信</button>' +
        '<button class="btn small danger" data-act="ignore">忽略</button>';
    } else if (todo.todo_type === 'email') {
      actions =
        '<button class="btn small primary" data-act="accept">确认草稿</button>' +
        '<button class="btn small" data-act="copy">复制正文</button>' +
        '<button class="btn small danger" data-act="ignore">忽略</button>';
    } else {
      actions =
        '<button class="btn small primary" data-act="accept">确认已跟进</button>' +
        '<button class="btn small" data-act="email">生成跟进信</button>' +
        '<button class="btn small danger" data-act="ignore">忽略</button>';
    }
  }

  const source = todo.source_url || todo.website || '';
  return '<article class="todo-card' + (handled ? ' handled' : '') + '" data-id="' + todo.id + '">' +
    '<div class="todo-head">' +
      '<div class="todo-lead">' + checker +
        '<div class="todo-title">' +
          '<div class="todo-name">' + esc(todo.company_name) + '</div>' +
          '<div class="todo-meta">' +
            '<span>' + esc(todo.country || '未填国家') + '</span>' +
            '<span>' + esc(todo.company_type || '未知类型') + '</span>' +
            '<span>' + esc(todoTypeText(todo.todo_type)) + '</span>' +
          '</div>' +
        '</div>' +
      '</div>' +
      '<div class="todo-score">' + scoreBadge(todo.score) + statusPillHtml + '</div>' +
    '</div>' +
    (todo.main_products ? '<div class="todo-products">' + esc(todo.main_products) + '</div>' : '') +
    todoReasonsHtml(todo.reasons) +
    (todo.pitch && todo.todo_type === 'lead' ? '<div class="todo-pitch">切入话术：' + esc(todo.pitch) + '</div>' : '') +
    extra +
    '<div class="todo-contact">' + todoContactHtml(todo) + '</div>' +
    '<div class="todo-source">' +
      (source ? '来源：<a href="' + esc(source) + '" target="_blank" rel="noopener">' + esc(source) + '</a>' : '来源：—') +
      (todo.source_keyword ? '<span class="dot">·</span>关键词 ' + esc(todo.source_keyword) : '') +
      (todo.agent_run_id ? '<span class="dot">·</span>运行 #' + todo.agent_run_id : '') +
      (handled && todo.acted_at ? '<span class="dot">·</span>' + esc(fmtDateTime(todo.acted_at)) : '') +
    '</div>' +
    (actions ? '<div class="todo-actions">' + actions + '</div>' : '') +
  '</article>';
}

function renderTodoStats() {
  const counts = CRM.todoState.counts || {};
  qs('#todo-stat-lead').textContent = counts.lead || 0;
  qs('#todo-stat-email').textContent = counts.email || 0;
  qs('#todo-stat-followup').textContent = counts.followup || 0;
  qs('#todo-stat-accepted').textContent = CRM.todoState.accepted || 0;
  qs('#chip-todo').textContent = (counts.lead || 0) + (counts.email || 0) + (counts.followup || 0);
}

function renderTodoList() {
  const list = qs('#todo-list');
  const state = CRM.todoState;
  if (!state.items.length) {
    const emptyText = state.type === 'handled'
      ? '还没有处理过的待办'
      : '这个分类暂时没有待办。去「Agent 任务」点一次「立即运行」试试。';
    list.innerHTML = '<div class="empty" style="grid-column:1/-1">' + emptyText + '</div>';
  } else {
    list.innerHTML = state.items.map(todoCard).join('');
  }
  const from = state.total ? state.offset + 1 : 0;
  const to = Math.min(state.offset + state.items.length, state.total);
  qs('#todo-pager').innerHTML =
    '<span>共 ' + state.total + ' 条' + (state.total ? '，当前 ' + from + '-' + to : '') + '</span>' +
    (state.offset > 0 ? '<button class="btn small" id="todo-prev">上一页</button>' : '') +
    (to < state.total ? '<button class="btn small" id="todo-next">下一页</button>' : '');
  const prev = qs('#todo-prev');
  const next = qs('#todo-next');
  if (prev) prev.addEventListener('click', function () { state.offset = Math.max(0, state.offset - state.limit); loadTodos(); });
  if (next) next.addEventListener('click', function () { state.offset += state.limit; loadTodos(); });
  updateTodoSelectionUI();
}

async function loadTodos(resetOffset) {
  const state = CRM.todoState;
  if (resetOffset) state.offset = 0;
  const status = state.type === 'handled' ? 'handled' : 'pending';
  const type = state.type === 'handled' ? 'all' : state.type;
  const path = '/todos?status=' + status + '&type=' + type + '&limit=' + state.limit +
    '&offset=' + state.offset + (state.q ? '&q=' + encodeURIComponent(state.q) : '');
  const list = qs('#todo-list');
  list.innerHTML = '<div class="empty" style="grid-column:1/-1">加载中…</div>';
  try {
    const data = await api(path);
    state.items = data.items || [];
    state.total = data.total || 0;
    state.counts = data.counts || {};
    state.accepted = data.accepted || 0;
    state.ignored = data.ignored || 0;
    if (state.type === 'handled') {
      state.accepted = data.accepted || 0;
    }
    state.selected = {};
    renderTodoStats();
    renderTodoList();
  } catch (err) {
    list.innerHTML = '<div class="empty" style="grid-column:1/-1">加载失败：' + esc(err.message) + '</div>';
  }
}

function openTodoEmailModal(todo) {
  const modal = openModal({
    title: '生成英文开发信草稿',
    width: '640px',
    body:
      '<p class="muted small">收件方：' + esc(todo.company_name) + (todo.email ? '（' + esc(todo.email) + '）' : '（暂无邮箱）') + '</p>' +
      '<div class="form-grid">' +
        '<label>类型<select id="em-type">' +
          '<option value="inquiry">询盘型</option>' +
          '<option value="new_product">新品推荐型</option>' +
          '<option value="price_followup">价格跟进型</option>' +
        '</select></label>' +
        '<label>长度<select id="em-length">' +
          '<option value="short">短（80-110 词）</option>' +
          '<option value="medium" selected>中（130-180 词）</option>' +
          '<option value="long">长（220-280 词）</option>' +
        '</select></label>' +
        '<label>语气<select id="em-tone">' +
          '<option value="formal">专业正式</option>' +
          '<option value="friendly">友好自然</option>' +
          '<option value="concise">直接简洁</option>' +
        '</select></label>' +
        '<label class="span-2">额外要求<textarea id="em-extra" rows="2" placeholder="例如强调交期、MOQ、认证"></textarea></label>' +
      '</div>' +
      '<div id="em-result" class="mail-result hidden"></div>',
    actions: [
      { label: '关闭', onClick: function () { modal.close(); } },
      {
        label: '生成草稿', class: 'primary', onClick: async function () {
          const btn = modal.footer.querySelector('.primary');
          btn.disabled = true;
          btn.textContent = '生成中…';
          try {
            const res = await api('/todos/' + todo.id + '/email', {
              method: 'POST',
              body: {
                template_type: qs('#em-type').value,
                length: qs('#em-length').value,
                tone: qs('#em-tone').value,
                extra: qs('#em-extra').value.trim(),
              },
            });
            const box = qs('#em-result');
            box.classList.remove('hidden');
            box.innerHTML =
              '<div class="mail-subject">' + esc(res.subject) + '</div>' +
              '<pre class="mail-body">' + esc(res.body) + '</pre>' +
              '<div class="row"><button class="btn small" id="em-copy">复制正文</button>' +
              '<span class="hint">' + esc(res.message || '已放入「待确认开发信」') + '</span></div>';
            qs('#em-copy').addEventListener('click', async function () {
              const ok = await copyText(res.subject + '\n\n' + res.body);
              toast(ok ? '草稿已复制' : '复制失败，请手动选择', ok ? 'ok' : 'err');
            });
            toast('开发信草稿已生成，已放入待确认开发信');
            await loadTodos();
            await refreshTodoChip();
          } catch (err) {
            toast(err.message, 'err');
          } finally {
            btn.disabled = false;
            btn.textContent = '生成草稿';
          }
        },
      },
    ],
  });
}

async function acceptTodo(todoId) {
  try {
    const res = await api('/todos/' + todoId + '/accept', { method: 'POST' });
    toast(res.message || '已采纳');
    await loadTodos();
    await refreshTodoChip();
    await refreshMeta();
  } catch (err) {
    toast(err.message, 'err');
  }
}

async function ignoreTodo(todoId) {
  const ok = await confirmBox('忽略后不会再重复推荐这家公司（线索会进黑名单）。确定忽略？', true);
  if (!ok) return;
  try {
    const res = await api('/todos/' + todoId + '/ignore', { method: 'POST' });
    toast(res.message || '已忽略');
    await loadTodos();
    await refreshTodoChip();
  } catch (err) {
    toast(err.message, 'err');
  }
}

async function acceptBatch() {
  const ids = todoSelectedIds();
  if (!ids.length) {
    toast('请先勾选要采纳的待办', 'err');
    return;
  }
  const ok = await confirmBox('确定采纳选中的 ' + ids.length + ' 条待办？线索会进入客户库。', false);
  if (!ok) return;
  try {
    const res = await api('/todos/accept-batch', { method: 'POST', body: { ids: ids } });
    toast(res.message || '已批量采纳');
    await loadTodos();
    await refreshTodoChip();
    await refreshMeta();
  } catch (err) {
    toast(err.message, 'err');
  }
}

function bindTodoEvents() {
  qs('#todo-tabs').addEventListener('click', function (event) {
    const btn = event.target.closest('[data-type]');
    if (!btn) return;
    CRM.todoState.type = btn.dataset.type;
    qsa('#todo-tabs button').forEach(function (item) {
      item.classList.toggle('active', item === btn);
    });
    qs('#todo-select-all').checked = false;
    loadTodos(true);
  });

  qs('#todo-list').addEventListener('change', function (event) {
    const box = event.target.closest('.todo-check');
    if (!box) return;
    CRM.todoState.selected[box.dataset.id] = box.checked;
    updateTodoSelectionUI();
  });

  qs('#todo-list').addEventListener('click', function (event) {
    const btn = event.target.closest('[data-act]');
    if (!btn) return;
    const card = btn.closest('.todo-card');
    const todoId = Number(card.dataset.id);
    const todo = CRM.todoState.items.find(function (item) { return Number(item.id) === todoId; });
    const act = btn.dataset.act;
    if (act === 'accept') acceptTodo(todoId);
    else if (act === 'ignore') ignoreTodo(todoId);
    else if (act === 'email' && todo) openTodoEmailModal(todo);
    else if (act === 'copy' && todo) {
      copyText((todo.email_subject || '') + '\n\n' + (todo.email_body || '')).then(function (ok) {
        toast(ok ? '草稿已复制，可粘贴到邮箱' : '复制失败，请手动选择', ok ? 'ok' : 'err');
      });
    }
  });

  qs('#todo-select-all').addEventListener('change', function (event) {
    const checked = event.target.checked;
    CRM.todoState.selected = {};
    qsa('#todo-list .todo-check').forEach(function (box) {
      box.checked = checked;
      CRM.todoState.selected[box.dataset.id] = checked;
    });
    updateTodoSelectionUI();
  });

  qs('#btn-todo-accept-batch').addEventListener('click', acceptBatch);
  qs('#btn-todo-refresh').addEventListener('click', function () {
    loadTodos();
    refreshTodoChip();
  });
  const search = function () {
    CRM.todoState.q = qs('#todo-q').value.trim();
    loadTodos(true);
  };
  qs('#btn-todo-search').addEventListener('click', search);
  qs('#todo-q').addEventListener('keydown', function (event) {
    if (event.key === 'Enter') { event.preventDefault(); search(); }
  });
}

async function refreshTodoChip() {
  try {
    const data = await api('/todos?status=pending&limit=1&type=all');
    const counts = data.counts || {};
    CRM.todoState.counts = counts;
    CRM.todoState.accepted = data.accepted || 0;
    qs('#chip-todo').textContent = (counts.lead || 0) + (counts.email || 0) + (counts.followup || 0);
    if (CRM.view === 'todos') renderTodoStats();
  } catch (err) {
    /* 静默 */
  }
}

document.addEventListener('DOMContentLoaded', function () {
  bindTodoEvents();
});
