/* 通用工具：API 请求、提示、模态框、格式化 */
window.CRM = window.CRM || {
  meta: {},
  modals: [],
  detail: null,
  detailTab: 'info',
};

const STATUS_CLASS = {
  '新线索': 'st-new',
  '已联系': 'st-contacted',
  '有意向': 'st-interested',
  '报价中': 'st-quoted',
  '成交': 'st-won',
  '无效': 'st-lost',
};

const JOB_TYPE_LABEL = { search: '搜索获客', crawl: '官网深挖', score: 'AI 评分' };
const TEMPLATE_TYPE_LABEL = { inquiry: '询盘型', new_product: '新品推荐型', price_followup: '价格跟进型' };

async function api(path, options = {}) {
  const opts = Object.assign({}, options);
  opts.headers = Object.assign({}, options.headers || {});
  if (opts.body && !(opts.body instanceof FormData)) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(opts.body);
  }
  let resp;
  try {
    resp = await fetch('/api' + path, opts);
  } catch (err) {
    throw new Error('无法连接本地服务，请确认启动窗口仍在运行');
  }
  let data = {};
  try {
    data = await resp.json();
  } catch (err) {
    data = {};
  }
  if (!resp.ok) {
    throw new Error(data.error || ('请求失败（HTTP ' + resp.status + '）'));
  }
  if (data && data.ok === false && data.error) {
    throw new Error(data.error);
  }
  return data;
}

function esc(value) {
  return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, function (ch) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
  });
}

function qs(selector, root) {
  return (root || document).querySelector(selector);
}

function qsa(selector, root) {
  return Array.prototype.slice.call((root || document).querySelectorAll(selector));
}

function fmtDate(value) {
  return value ? String(value).slice(0, 10) : '—';
}

function fmtDateTime(value) {
  return value ? String(value).slice(0, 16) : '—';
}

function fmtDuration(ms) {
  if (!ms && ms !== 0) return '—';
  if (ms < 1000) return ms + ' ms';
  return (ms / 1000).toFixed(1) + ' 秒';
}

function fmtAmount(value) {
  const num = Number(value || 0);
  return num.toLocaleString('en-US', { maximumFractionDigits: 2 });
}

function scoreClass(score) {
  if (score === null || score === undefined || score === '') return 'cold';
  const n = Number(score);
  if (n >= 80) return 'high';
  if (n >= 60) return 'mid';
  if (n >= 40) return 'low';
  return 'cold';
}

function scoreBadge(score, mode) {
  if (score === null || score === undefined || score === '') {
    return '<span class="badge">未评分</span>';
  }
  const title = mode === 'mock' ? '本地规则评分（未配置 AI Key）' : 'AI 评分';
  return '<span class="score ' + scoreClass(score) + '" title="' + title + '">' + Number(score) + '</span>';
}

function statusPill(status) {
  const cls = STATUS_CLASS[status] || 'st-new';
  return '<span class="pill ' + cls + '">' + esc(status || '未知') + '</span>';
}

function reasonsOf(raw) {
  if (!raw) return [];
  if (Array.isArray(raw)) return raw;
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [String(raw)];
  } catch (err) {
    return String(raw).split('\n').filter(Boolean);
  }
}

function tagsHtml(raw) {
  if (!raw) return '<span class="muted">—</span>';
  return String(raw)
    .split(/[,，;；]/)
    .map(function (tag) { return tag.trim(); })
    .filter(Boolean)
    .map(function (tag) { return '<span class="tag">' + esc(tag) + '</span>'; })
    .join('');
}

function emptyBlock(text) {
  return '<div class="empty">' + esc(text) + '</div>';
}

function toast(message, type) {
  const root = qs('#toast-root');
  if (!root) return;
  const el = document.createElement('div');
  el.className = 'toast ' + (type || 'ok');
  el.textContent = message;
  root.appendChild(el);
  setTimeout(function () {
    el.style.opacity = '0';
    el.style.transition = 'opacity .25s';
    setTimeout(function () { el.remove(); }, 260);
  }, type === 'err' ? 5000 : 3200);
}

function openModal(opts) {
  opts = opts || {};
  const wrap = document.createElement('div');
  wrap.className = 'modal-mask';
  const width = opts.width || '560px';
  wrap.innerHTML =
    '<div class="modal" style="max-width:' + width + '">' +
      '<div class="modal-head"><h3>' + esc(opts.title || '') + '</h3>' +
        '<button class="icon-btn" data-close title="关闭">×</button></div>' +
      '<div class="modal-body"></div>' +
      '<div class="modal-foot"></div>' +
    '</div>';
  const bodyEl = wrap.querySelector('.modal-body');
  if (typeof opts.body === 'string') {
    bodyEl.innerHTML = opts.body;
  } else if (opts.body) {
    bodyEl.appendChild(opts.body);
  }
  const foot = wrap.querySelector('.modal-foot');
  const actions = opts.actions || [];
  if (!actions.length) {
    foot.style.display = 'none';
  }
  let closed = false;
  const close = function () {
    if (closed) return;
    closed = true;
    wrap.remove();
    CRM.modals = CRM.modals.filter(function (m) { return m !== handle; });
    if (opts.onClose) opts.onClose();
  };
  actions.forEach(function (action) {
    const btn = document.createElement('button');
    btn.className = 'btn ' + (action.class || '');
    btn.textContent = action.label;
    btn.addEventListener('click', function () {
      if (action.onClick) action.onClick(handle);
    });
    foot.appendChild(btn);
  });
  wrap.addEventListener('click', function (event) {
    if (event.target === wrap) close();
  });
  wrap.querySelector('[data-close]').addEventListener('click', close);
  qs('#modal-root').appendChild(wrap);
  const handle = { root: wrap, body: bodyEl, footer: foot, close: close };
  CRM.modals.push(handle);
  return handle;
}

function confirmBox(message, danger) {
  return new Promise(function (resolve) {
    const modal = openModal({
      title: '请确认',
      width: '460px',
      body: '<p style="margin:0;color:#334155">' + esc(message) + '</p>',
      onClose: function () { resolve(false); },
      actions: [
        { label: '取消', onClick: function () { modal.close(); } },
        {
          label: '确定',
          class: danger === false ? 'primary' : 'danger',
          onClick: function () { resolve(true); modal.close(); },
        },
      ],
    });
  });
}

function promptBox(title, label, defaultValue) {
  return new Promise(function (resolve) {
    let settled = false;
    const modal = openModal({
      title: title,
      width: '480px',
      body: '<label>' + esc(label) + '<input id="prompt-input" value="' + esc(defaultValue || '') + '"></label>',
      onClose: function () { if (!settled) resolve(null); },
      actions: [
        { label: '取消', onClick: function () { resolve(null); settled = true; modal.close(); } },
        {
          label: '确定',
          class: 'primary',
          onClick: function () {
            const value = modal.root.querySelector('#prompt-input').value.trim();
            resolve(value || null);
            settled = true;
            modal.close();
          },
        },
      ],
    });
    setTimeout(function () {
      const input = modal.root.querySelector('#prompt-input');
      if (input) { input.focus(); input.select(); }
    }, 50);
  });
}

async function copyText(text) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (err) { /* 退回到 execCommand */ }
  const area = document.createElement('textarea');
  area.value = text;
  area.style.position = 'fixed';
  area.style.opacity = '0';
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
  area.remove();
  return ok;
}

function fillSelect(select, items, options) {
  if (!select) return;
  options = options || {};
  const current = options.keepValue ? select.value : '';
  select.innerHTML = '';
  if (options.placeholder !== undefined) {
    const option = document.createElement('option');
    option.value = options.placeholderValue || '';
    option.textContent = options.placeholder;
    select.appendChild(option);
  }
  items.forEach(function (item) {
    const option = document.createElement('option');
    if (typeof item === 'string') {
      option.value = item;
      option.textContent = item;
    } else {
      option.value = item.value;
      option.textContent = item.label;
    }
    select.appendChild(option);
  });
  if (current) select.value = current;
}

function companyNameOption(company) {
  return { value: company.id, label: company.name + (company.country ? '（' + company.country + '）' : '') };
}

function linkedinUrl(keyword, country) {
  const words = [keyword || '', country || ''].filter(Boolean).join(' ');
  return 'https://www.linkedin.com/search/results/companies/?keywords=' + encodeURIComponent(words || 'solar');
}

function openLinkedInModal(prefill) {
  prefill = prefill || {};
  const modal = openModal({
    title: '生成领英公司搜索链接',
    width: '560px',
    body:
      '<p class="muted small">系统不会自动抓取领英。请在浏览器中打开链接自行浏览，再把公司名、网址、联系人复制回系统导入。</p>' +
      '<div class="form-grid">' +
        '<label>关键词<input id="li-m-keyword" value="' + esc(prefill.keyword || 'solar distributor') + '"></label>' +
        '<label>国家 / 地区<input id="li-m-country" value="' + esc(prefill.country || '') + '"></label>' +
        '<div class="span-2 link-result hidden" id="li-m-result"></div>' +
      '</div>',
    actions: [
      { label: '关闭', onClick: function () { modal.close(); } },
      {
        label: '生成链接', class: 'primary', onClick: function () {
          const keyword = modal.root.querySelector('#li-m-keyword').value.trim();
          const country = modal.root.querySelector('#li-m-country').value.trim();
          const url = linkedinUrl(keyword, country);
          const box = modal.root.querySelector('#li-m-result');
          box.classList.remove('hidden');
          box.innerHTML =
            '<a href="' + esc(url) + '" target="_blank" rel="noopener">' + esc(url) + '</a>' +
            '<div class="row" style="margin-top:8px">' +
              '<button class="btn small" data-copy>复制链接</button>' +
              '<a class="btn small" href="' + esc(url) + '" target="_blank" rel="noopener">打开领英</a>' +
            '</div>';
          box.querySelector('[data-copy]').addEventListener('click', async function () {
            const ok = await copyText(url);
            toast(ok ? '链接已复制' : '复制失败，请手动复制', ok ? 'ok' : 'err');
          });
        },
      },
    ],
  });
}
