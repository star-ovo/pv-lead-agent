/* 看板：本周新增、采纳率、待办与客户库状态 */
async function loadDashboard() {
  const grid = qs('#stat-grid');
  grid.innerHTML = '<div class="empty" style="grid-column:1/-1">加载中…</div>';
  try {
    const data = await api('/dashboard');
    renderDashboard(data);
  } catch (err) {
    grid.innerHTML = '<div class="empty" style="grid-column:1/-1">加载失败：' + esc(err.message) + '</div>';
  }
}

function dashStat(label, value, foot, cls) {
  return '<div class="stat-card ' + (cls || '') + '">' +
    '<div class="stat-label">' + esc(label) + '</div>' +
    '<div class="stat-value">' + value + '</div>' +
    '<div class="stat-foot">' + esc(foot || '') + '</div>' +
  '</div>';
}

function renderDashBars(selector, items) {
  const box = qs(selector);
  const total = items.reduce(function (sum, item) { return sum + Number(item.count || 0); }, 0);
  if (!total) {
    box.innerHTML = '<div class="empty">暂无数据</div>';
    return;
  }
  box.innerHTML = items.map(function (item) {
    const count = Number(item.count || 0);
    const percent = total ? Math.round(count * 100 / total) : 0;
    return '<div class="bar-row">' +
      '<div class="bar-label">' + esc(item.label) + '</div>' +
      '<div class="bar-track"><div class="bar-fill ' + (item.class || '') + '" style="width:' + percent + '%"></div></div>' +
      '<div class="bar-value">' + count + '</div>' +
    '</div>';
  }).join('');
}

function renderDashboard(data) {
  const counts = data.todo_counts || {};
  const rate = data.accept_rate === null || data.accept_rate === undefined ? '—' : (data.accept_rate + '%');
  qs('#stat-grid').innerHTML = [
    dashStat('本周新增线索', data.week_new_leads || 0, 'Agent 写入待办的线索', 'sun'),
    dashStat('待审核线索', counts.lead || 0, '采纳后才进客户库', ''),
    dashStat('待确认开发信', counts.email || 0, '发送前人工确认', 'purple'),
    dashStat('待跟进客户', counts.followup || 0, '已到计划跟进日期', 'green'),
    dashStat('客户库总数', data.total || 0, '累计 ' + (data.accepted_count || 0) + ' 条来自采纳', ''),
    dashStat('待办采纳率', rate, '采纳 ' + (data.accepted_count || 0) + ' / 忽略 ' + (data.ignored_count || 0), ''),
  ].join('');

  renderDashBars('#status-bars', (data.funnel || []).map(function (item) {
    return { label: item.status, count: item.count, class: 'bar-' + (STATUS_CLASS[item.status] || 'st-new') };
  }));
  qs('#status-note').textContent = '共 ' + (data.total || 0) + ' 家';

  const todoStatus = data.todo_status || {};
  renderDashBars('#todo-bars', [
    { label: '待处理', count: todoStatus.pending || 0, class: 'bar-sun' },
    { label: '已采纳', count: todoStatus.accepted || 0, class: 'bar-green' },
    { label: '已忽略', count: todoStatus.ignored || 0, class: 'bar-gray' },
  ]);
  qs('#todo-note').textContent = '本周 Agent 运行 ' + (data.runs_week || 0) + ' 次' +
    (data.running_runs ? '，当前 ' + data.running_runs + ' 个在跑' : '');

  loadRecentRuns();
  renderRecentCompanies(data.recent || []);
}

async function loadRecentRuns() {
  const box = qs('#recent-runs');
  try {
    const data = await api('/agent/runs?limit=5');
    const runs = data.items || [];
    if (!runs.length) {
      box.innerHTML = '<div class="empty">还没有运行记录，去「Agent 任务」点一次立即运行</div>';
      return;
    }
    box.innerHTML = runs.map(function (run) {
      return '<div class="mini-item static">' +
        '<div class="mini-main">' +
          '<div class="mini-title">' + esc(run.task_name || '未命名任务') +
            ' <span class="pill ' + (run.status === '完成' ? 'job-done' : run.status === '运行中' ? 'job-running' : 'job-lost') + '">' +
            esc(run.status) + '</span></div>' +
          '<div class="mini-sub">' + esc(fmtDateTime(run.created_at)) + ' · ' + (run.mode === 'ai' ? 'DeepSeek' : 'mock') +
            ' · 产出 ' + (run.todos_created || 0) + ' 条</div>' +
          '<div class="mini-sub">' + esc(run.summary || run.error || '') + '</div>' +
        '</div>' +
        '<span class="mini-time">' + (run.duration_ms ? fmtDuration(run.duration_ms) : '') + '</span>' +
      '</div>';
    }).join('');
  } catch (err) {
    box.innerHTML = '<div class="empty">读取运行记录失败：' + esc(err.message) + '</div>';
  }
}

function renderRecentCompanies(companies) {
  const box = qs('#recent-list');
  if (!companies.length) {
    box.innerHTML = '<div class="empty">客户库还是空的，先采纳几条待办线索</div>';
    return;
  }
  box.innerHTML = companies.slice(0, 6).map(function (company) {
    return '<button class="mini-item" data-company="' + company.id + '">' +
      '<div class="mini-main">' +
        '<div class="mini-title">' + esc(company.name) + ' ' + scoreBadge(company.ai_score) + '</div>' +
        '<div class="mini-sub">' + esc(company.country || '未填国家') + ' · ' + esc(company.company_type || '未知类型') + '</div>' +
      '</div>' +
      '<span class="mini-time">' + esc(fmtDate(company.created_at)) + '</span>' +
    '</button>';
  }).join('');
  qsa('#recent-list .mini-item').forEach(function (item) {
    item.addEventListener('click', function () { openCompany(item.dataset.company); });
  });
}

document.addEventListener('DOMContentLoaded', function () {
  const refresh = qs('#db-refresh');
  if (refresh) refresh.addEventListener('click', loadDashboard);
});
