/* 应用外壳：视图切换、全局元数据、待办角标 */
CRM.view = CRM.view || 'todos';
CRM.meta = CRM.meta || {};

const VIEW_TITLES = {
  todos: '待办中心',
  companies: '客户库',
  agent: 'Agent 任务',
  dashboard: '看板',
  settings: '设置',
};

function viewFromHash() {
  const raw = (location.hash || '#todos').replace(/^#/, '');
  const name = raw.split(/[?/&]/)[0];
  return VIEW_TITLES[name] ? name : 'todos';
}

function goView(view) {
  if (!qs('#view-' + view)) view = 'todos';
  CRM.view = view;
  qsa('#nav button').forEach(function (btn) {
    btn.classList.toggle('active', btn.dataset.view === view);
  });
  qsa('.view').forEach(function (section) {
    section.classList.toggle('active', section.id === 'view-' + view);
  });
  if (location.hash !== '#' + view) {
    history.replaceState(null, '', '#' + view);
  }
  document.title = (VIEW_TITLES[view] || '待办中心') + ' · 光伏外贸获客 Agent';
  if (view !== 'agent') stopAgentPolling();

  const loaders = {
    todos: function () { return loadTodos(); },
    companies: function () { return loadCompanies(); },
    agent: function () { return loadAgent(); },
    dashboard: function () { return loadDashboard(); },
    settings: function () { return loadSettings(); },
  };
  const loader = loaders[view];
  if (loader) {
    Promise.resolve(loader()).catch(function (err) {
      toast(err.message || '加载失败', 'err');
    });
  }
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function applyMeta() {
  const meta = CRM.meta || {};
  const statusSelect = qs('#f-status');
  if (statusSelect) {
    fillSelect(statusSelect, meta.statuses || [], { placeholder: '全部状态', placeholderValue: 'all', keepValue: true });
  }
  const countrySelect = qs('#f-country');
  if (countrySelect) {
    fillSelect(countrySelect, meta.countries || [], { placeholder: '全部国家', keepValue: true });
  }
  const hasAI = !!meta.has_ai_key;
  qs('#ai-warning').classList.toggle('hidden', hasAI);
  qs('#mock-callout').classList.toggle('hidden', hasAI);
  if (meta.todo_counts) {
    const counts = meta.todo_counts;
    qs('#chip-todo').textContent = (counts.lead || 0) + (counts.email || 0) + (counts.followup || 0);
  }
}

async function refreshMeta() {
  try {
    const data = await api('/meta');
    CRM.meta = data;
    applyMeta();
  } catch (err) {
    /* 元数据失败不阻塞页面 */
  }
}

function bindShellEvents() {
  qs('#nav').addEventListener('click', function (event) {
    const btn = event.target.closest('[data-view]');
    if (btn) goView(btn.dataset.view);
  });
  document.addEventListener('click', function (event) {
    const trigger = event.target.closest('[data-go]');
    if (trigger) {
      event.preventDefault();
      goView(trigger.dataset.go);
    }
  });
  qs('#todo-chip').addEventListener('click', function () { goView('todos'); });
  window.addEventListener('hashchange', function () {
    goView(viewFromHash());
  });
}

document.addEventListener('DOMContentLoaded', async function () {
  bindShellEvents();
  await refreshMeta();
  goView(viewFromHash());
  setInterval(refreshTodoChip, 60000);
});
