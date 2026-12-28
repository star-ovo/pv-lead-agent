/* Agent 任务：配置关键词/市场/频率，查看后台运行日志 */
CRM.agentState = CRM.agentState || {
  tasks: [],
  runs: [],
  currentRunId: null,
  currentRun: null,
  timer: null,
  schedulerReady: true,
};

const RUN_STATUS_CLASS = { '完成': 'job-done', '运行中': 'job-running', '失败': 'job-lost', '已中断': 'job-lost' };
const TOOL_LABEL = {
  step: '步骤', plan: '规划', search_web: '搜索', fetch_page: '抓取',
  extract_company_info: '抽取', check_duplicate: '查重', score_lead: '评分',
  draft_email: '写信', save_todo: '待办', check: '自检', ai: '模型',
  fallback: '降级', error: '异常', tool: '工具',
};

function scheduleText(task) {
  if (task.schedule_mode === 'daily') return '每天 ' + (task.daily_time || '08:00');
  if (task.schedule_mode === 'interval') return '每 ' + (task.interval_minutes || 60) + ' 分钟';
  return '仅手动';
}

function renderAgentTasks() {
  const box = qs('#agent-task-list');
  const tasks = CRM.agentState.tasks;
  if (!tasks.length) {
    box.innerHTML = '<div class="empty">还没有任务，点右上角「新建任务」配置关键词与市场</div>';
    return;
  }
  const rows = tasks.map(function (task) {
    const running = task.running;
    return '<tr>' +
      '<td><div class="strong">' + esc(task.name) + '</div>' +
        '<div class="muted small">' + esc(task.keywords || '未填关键词') + '</div>' +
        '<div class="muted small">市场：' + esc(task.markets || '未填') + '</div></td>' +
      '<td><span class="pill">' + esc(scheduleText(task)) + '</span>' +
        '<div class="muted small">上限 ' + task.max_steps + ' 步</div></td>' +
      '<td>' +
        '<label class="switch"><input type="checkbox" data-act="toggle" data-id="' + task.id + '"' +
          (task.enabled ? ' checked' : '') + '> <span>' + (task.enabled ? '已启用' : '已停用') + '</span></label>' +
        (running ? '<div><span class="pill job-running">运行中</span></div>' : '') +
      '</td>' +
      '<td class="muted small">' + (task.last_run_at ? esc(fmtDateTime(task.last_run_at)) : '从未运行') +
        (task.last_status ? '<div>' + esc(task.last_status) + '</div>' : '') + '</td>' +
      '<td class="muted small">' + esc(task.next_run || (task.schedule_mode === 'manual' ? '—' : '等待调度')) + '</td>' +
      '<td class="row-actions">' +
        '<button class="btn small primary" data-act="run" data-id="' + task.id + '"' + (running ? ' disabled' : '') + '>立即运行</button>' +
        '<button class="btn small" data-act="edit" data-id="' + task.id + '">编辑</button>' +
        '<button class="btn small danger" data-act="delete" data-id="' + task.id + '">删除</button>' +
      '</td>' +
    '</tr>';
  }).join('');
  box.innerHTML = '<table class="data"><thead><tr><th>任务</th><th>计划</th><th>状态</th><th>最近运行</th><th>下次运行</th><th>操作</th></tr></thead><tbody>' + rows + '</tbody></table>';
}

function renderAgentRuns() {
  const box = qs('#agent-run-list');
  const runs = CRM.agentState.runs;
  if (!runs.length) {
    box.innerHTML = '<div class="empty">还没有运行记录，点「立即运行」跑一次</div>';
    return;
  }
  box.innerHTML = runs.map(function (run) {
    const active = Number(run.id) === Number(CRM.agentState.currentRunId);
    return '<button class="mini-item' + (active ? ' active' : '') + '" data-run="' + run.id + '">' +
      '<div class="mini-main">' +
        '<div class="mini-title">' + esc(run.task_name || '未命名任务') + ' <span class="pill ' + (RUN_STATUS_CLASS[run.status] || '') + '">' + esc(run.status) + '</span></div>' +
        '<div class="mini-sub">' + esc(fmtDateTime(run.created_at)) + ' · ' + esc(run.mode === 'ai' ? 'DeepSeek' : 'mock') +
          ' · ' + (run.steps || 0) + ' 步 · 产出 ' + (run.todos_created || 0) + ' 条</div>' +
        '<div class="mini-sub">' + esc(run.summary || run.error || '') + '</div>' +
      '</div>' +
      '<span class="mini-time">' + (run.duration_ms ? fmtDuration(run.duration_ms) : '') + '</span>' +
    '</button>';
  }).join('');
  qsa('#agent-run-list .mini-item').forEach(function (item) {
    item.addEventListener('click', function () { selectRun(item.dataset.run); });
  });
}

function renderAgentLog() {
  const box = qs('#agent-log');
  const run = CRM.agentState.currentRun;
  if (!run) {
    box.innerHTML = '<div class="empty">选择左侧一条运行记录查看每一步日志</div>';
    qs('#agent-log-note').textContent = '选择一条运行记录';
    return;
  }
  qs('#agent-log-note').textContent = '运行 #' + run.id + ' · ' + (run.trigger_type === 'schedule' ? '定时触发' : '手动触发');
  const logs = run.logs || [];
  const head = '<div class="run-head">' +
    '<span class="pill ' + (RUN_STATUS_CLASS[run.status] || '') + '">' + esc(run.status) + '</span>' +
    '<span class="pill">' + (run.mode === 'ai' ? 'DeepSeek' : 'mock') + '</span>' +
    '<span class="muted small">' + esc(fmtDateTime(run.created_at)) + ' · 共 ' + (run.steps || 0) +
      ' 步 · 产出 ' + (run.todos_created || 0) + ' 条</span>' +
    '</div>' +
    (run.summary ? '<div class="run-summary">' + esc(run.summary) + '</div>' : '') +
    (run.error ? '<div class="run-error">' + esc(run.error) + '</div>' : '');
  if (!logs.length) {
    box.innerHTML = head + '<div class="empty">' + (run.status === '运行中' ? '任务启动中，日志马上出现…' : '没有日志') + '</div>';
    return;
  }
  box.innerHTML = head + logs.map(function (item) {
    return '<div class="log-item ' + (item.ok ? 'ok' : 'fail') + '">' +
      '<div class="log-line">' +
        '<span class="log-step">' + (item.step || '-') + '</span>' +
        '<span class="log-title">' + esc(item.title || TOOL_LABEL[item.tool] || item.tool || '') + '</span>' +
        '<span class="log-tool">' + esc(TOOL_LABEL[item.tool] || item.tool || '') + '</span>' +
        '<span class="log-time">' + esc((item.ts || '').slice(11)) + '</span>' +
      '</div>' +
      (item.detail ? '<div class="log-detail">' + esc(item.detail) + '</div>' : '') +
    '</div>';
  }).join('');
}

async function selectRun(runId) {
  CRM.agentState.currentRunId = runId;
  try {
    const data = await api('/agent/runs/' + runId);
    CRM.agentState.currentRun = data.run;
    renderAgentRuns();
    renderAgentLog();
  } catch (err) {
    toast(err.message, 'err');
  }
}

function stopAgentPolling() {
  if (CRM.agentState.timer) {
    clearTimeout(CRM.agentState.timer);
    CRM.agentState.timer = null;
  }
}

function scheduleAgentPolling() {
  stopAgentPolling();
  if (CRM.view !== 'agent') return;
  const running = (CRM.agentState.tasks || []).some(function (task) { return task.running; });
  const currentRunning = CRM.agentState.currentRun && CRM.agentState.currentRun.status === '运行中';
  if (!running && !currentRunning) return;
  CRM.agentState.timer = setTimeout(pollAgent, 2500);
}

async function pollAgent() {
  if (CRM.view !== 'agent') return;
  try {
    const prevRun = CRM.agentState.currentRun;
    await loadAgentData();
    if (prevRun && prevRun.status === '运行中' && CRM.agentState.currentRun &&
        CRM.agentState.currentRun.id === prevRun.id && CRM.agentState.currentRun.status !== '运行中') {
      const run = CRM.agentState.currentRun;
      toast('运行结束：' + (run.summary || run.status));
      refreshTodoChip();
      refreshMeta();
    }
  } finally {
    scheduleAgentPolling();
  }
}

function renderAgentBanner() {
  const banner = qs('#agent-banner');
  const running = (CRM.agentState.tasks || []).filter(function (task) { return task.running; });
  if (!running.length) {
    banner.classList.add('hidden');
    banner.innerHTML = '';
    return;
  }
  banner.classList.remove('hidden');
  banner.innerHTML = '<span class="dot-live"></span> Agent 正在后台运行：' +
    running.map(function (task) { return '<b>' + esc(task.name) + '</b>'; }).join('、') +
    '。产出会实时进入待办中心，界面可以继续操作。';
}

async function loadAgentData() {
  const tasksData = await api('/agent/tasks');
  CRM.agentState.tasks = tasksData.items || [];
  CRM.agentState.schedulerReady = tasksData.scheduler_ready;
  const runsData = await api('/agent/runs?limit=30');
  CRM.agentState.runs = runsData.items || [];
  const runningTask = CRM.agentState.tasks.find(function (task) { return task.running; });
  const runningRun = CRM.agentState.runs.find(function (run) { return run.status === '运行中'; });
  let targetId = CRM.agentState.currentRunId;
  if (!targetId || !CRM.agentState.runs.some(function (run) { return Number(run.id) === Number(targetId); })) {
    targetId = runningRun ? runningRun.id : (CRM.agentState.runs[0] && CRM.agentState.runs[0].id);
  }
  renderAgentTasks();
  renderAgentBanner();
  qs('#scheduler-note').textContent = CRM.agentState.schedulerReady
    ? '定时器已就绪（应用内 APScheduler）'
    : '未安装 apscheduler，定时不可用，请 pip install apscheduler';
  if (targetId) {
    await selectRun(targetId);
  } else {
    CRM.agentState.currentRun = null;
    renderAgentRuns();
    renderAgentLog();
  }
  if (runningTask && !runningRun) {
    await refreshTodoChip();
  }
  scheduleAgentPolling();
}

async function loadAgent() {
  const box = qs('#agent-task-list');
  box.innerHTML = '<div class="empty">加载中…</div>';
  try {
    await loadAgentData();
  } catch (err) {
    box.innerHTML = '<div class="empty">加载失败：' + esc(err.message) + '</div>';
  }
}

function openTaskModal(task) {
  const editing = !!task;
  const data = task || {
    name: '', keywords: '', markets: '', goal: '', max_steps: 15,
    schedule_mode: 'manual', interval_minutes: 60, daily_time: '08:00', enabled: 0,
  };
  const modal = openModal({
    title: editing ? '编辑 Agent 任务' : '新建 Agent 任务',
    width: '680px',
    body:
      '<div class="form-grid">' +
        '<label class="span-2">任务名称<input id="t-name" value="' + esc(data.name) + '" placeholder="例如：德国光伏渠道周更"></label>' +
        '<label class="span-2">产品关键词（英文，逗号分隔）<input id="t-keywords" value="' + esc(data.keywords) + '" placeholder="solar panel distributor, solar mounting system supplier"></label>' +
        '<label>目标市场（逗号分隔）<input id="t-markets" value="' + esc(data.markets) + '" placeholder="德国,美国,西班牙"></label>' +
        '<label>单次最大步数（≤15）<input id="t-steps" type="number" min="3" max="15" value="' + (data.max_steps || 15) + '"></label>' +
        '<label class="span-2">目标描述<textarea id="t-goal" rows="2" placeholder="例如：寻找当地光伏经销商 / EPC / 安装商，补充待审核线索">' + esc(data.goal || '') + '</textarea></label>' +
        '<label>运行方式<select id="t-mode">' +
          '<option value="manual"' + (data.schedule_mode === 'manual' ? ' selected' : '') + '>仅手动</option>' +
          '<option value="daily"' + (data.schedule_mode === 'daily' ? ' selected' : '') + '>每天定时</option>' +
          '<option value="interval"' + (data.schedule_mode === 'interval' ? ' selected' : '') + '>固定间隔</option>' +
        '</select></label>' +
        '<label id="t-daily-wrap">每天时间<input id="t-daily" type="time" value="' + esc(data.daily_time || '08:00') + '"></label>' +
        '<label id="t-interval-wrap">间隔（分钟）<input id="t-interval" type="number" min="1" max="1440" value="' + (data.interval_minutes || 60) + '"></label>' +
        '<label class="check span-2"><input type="checkbox" id="t-enabled"' + (data.enabled ? ' checked' : '') + '> 保存后启用定时</label>' +
      '</div>' +
      '<p class="muted small">同一任务不会并发重跑；运行结果全部进入待办中心，不会直接写入客户库。</p>',
    actions: [
      { label: '取消', onClick: function () { modal.close(); } },
      {
        label: editing ? '保存' : '创建', class: 'primary', onClick: async function () {
          const payload = {
            name: qs('#t-name').value.trim(),
            keywords: qs('#t-keywords').value.trim(),
            markets: qs('#t-markets').value.trim(),
            goal: qs('#t-goal').value.trim(),
            max_steps: Number(qs('#t-steps').value) || 15,
            schedule_mode: qs('#t-mode').value,
            daily_time: qs('#t-daily').value || '08:00',
            interval_minutes: Number(qs('#t-interval').value) || 60,
            enabled: qs('#t-enabled').checked ? 1 : 0,
          };
          if (!payload.name) {
            toast('请填写任务名称', 'err');
            return;
          }
          try {
            await api('/agent/tasks' + (editing ? '/' + task.id : ''), {
              method: editing ? 'PUT' : 'POST',
              body: payload,
            });
            toast(editing ? '任务已保存' : '任务已创建');
            modal.close();
            await loadAgent();
          } catch (err) {
            toast(err.message, 'err');
          }
        },
      },
    ],
  });

  const syncMode = function () {
    const mode = qs('#t-mode').value;
    qs('#t-daily-wrap').style.display = mode === 'daily' ? '' : 'none';
    qs('#t-interval-wrap').style.display = mode === 'interval' ? '' : 'none';
  };
  qs('#t-mode').addEventListener('change', syncMode);
  syncMode();
}

function bindAgentEvents() {
  qs('#agent-task-list').addEventListener('click', async function (event) {
    const btn = event.target.closest('[data-act]');
    if (!btn) return;
    const taskId = Number(btn.dataset.id);
    const task = CRM.agentState.tasks.find(function (item) { return Number(item.id) === taskId; });
    if (btn.dataset.act === 'run') {
      btn.disabled = true;
      try {
        const res = await api('/agent/tasks/' + taskId + '/run', { method: 'POST' });
        toast(res.message || '任务已启动');
        await loadAgent();
      } catch (err) {
        toast(err.message, 'err');
        btn.disabled = false;
      }
    } else if (btn.dataset.act === 'edit' && task) {
      openTaskModal(task);
    } else if (btn.dataset.act === 'delete' && task) {
      const ok = await confirmBox('删除任务「' + task.name + '」？历史运行记录会保留。', true);
      if (!ok) return;
      try {
        await api('/agent/tasks/' + taskId, { method: 'DELETE' });
        toast('任务已删除');
        await loadAgent();
      } catch (err) {
        toast(err.message, 'err');
      }
    }
  });

  qs('#agent-task-list').addEventListener('change', async function (event) {
    const box = event.target.closest('[data-act="toggle"]');
    if (!box) return;
    const taskId = Number(box.dataset.id);
    try {
      await api('/agent/tasks/' + taskId, { method: 'PUT', body: { enabled: box.checked ? 1 : 0 } });
      toast(box.checked ? '已启用定时' : '已停用定时');
      await loadAgent();
    } catch (err) {
      toast(err.message, 'err');
      box.checked = !box.checked;
    }
  });

  qs('#btn-new-agent-task').addEventListener('click', function () { openTaskModal(null); });
  qs('#btn-agent-refresh').addEventListener('click', function () { loadAgent(); });
}

document.addEventListener('DOMContentLoaded', function () {
  bindAgentEvents();
});
