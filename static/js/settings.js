/* 设置页 */
function populateProviderSelects() {
  const aiSelect = qs('#ai-provider');
  const searchSelect = qs('#search-provider');
  const aiPresets = CRM.meta.ai_presets || {};
  const searchPresets = CRM.meta.search_presets || {};
  if (aiSelect) {
    const current = aiSelect.value;
    aiSelect.innerHTML = Object.keys(aiPresets).map(function (key) {
      return '<option value="' + key + '">' + esc(aiPresets[key].label || key) + '</option>';
    }).join('');
    if (current) aiSelect.value = current;
  }
  if (searchSelect) {
    const current = searchSelect.value;
    searchSelect.innerHTML = Object.keys(searchPresets).map(function (key) {
      return '<option value="' + key + '">' + esc(searchPresets[key].label || key) + '</option>';
    }).join('');
    if (current) searchSelect.value = current;
  }
}

function updateModelOptions(resetModel) {
  const provider = qs('#ai-provider').value;
  const preset = (CRM.meta.ai_presets || {})[provider] || { models: [] };
  qs('#ai-models').innerHTML = (preset.models || []).map(function (model) {
    return '<option value="' + esc(model) + '"></option>';
  }).join('');
  if (resetModel && preset.models && preset.models.length) {
    qs('#ai-model').value = preset.models[0];
  }
  if (preset.base_url && !qs('#ai-base-url').value.trim()) {
    qs('#ai-base-url').value = preset.base_url;
  }
}

function updateSearchHint() {
  const provider = qs('#search-provider').value;
  const preset = (CRM.meta.search_presets || {})[provider];
  qs('#search-provider-hint').innerHTML = preset && preset.url
    ? 'Key 申请地址：<a href="' + esc(preset.url) + '" target="_blank" rel="noopener">' + esc(preset.url) + '</a>'
    : '';
}

async function loadSettings() {
  try {
    const data = await api('/settings');
    const settings = data.settings || {};
    populateProviderSelects();
    qsa('[name]', qs('#settings-form')).forEach(function (el) {
      if (el.name === 'crawl_respect_robots') {
        el.checked = settings.crawl_respect_robots === '1';
      } else if (settings[el.name] !== undefined && el.name !== 'ai_api_key' && el.name !== 'search_api_key') {
        el.value = settings[el.name];
      }
    });
    qs('#ai-api-key').value = '';
    qs('#search-api-key').value = '';
    qs('#ai-api-key').placeholder = settings.ai_api_key_set ? '已保存 Key，留空表示不修改' : '未配置 Key（留空即降级为本地规则）';
    qs('#search-api-key').placeholder = settings.search_api_key_set ? '已保存 Key，留空表示不修改' : '未配置 Key（可用手动导入替代）';
    qs('#btn-clear-ai').classList.toggle('hidden', !settings.ai_api_key_set);
    qs('#btn-clear-search').classList.toggle('hidden', !settings.search_api_key_set);
    qs('#ai-status').textContent = settings.ai_api_key_set ? 'AI Key 已配置' : '未配置 AI Key：评分/写信将使用本地降级模式';
    qs('#search-status').textContent = settings.search_api_key_set ? '搜索 Key 已配置' : '未配置搜索 Key';
    updateModelOptions(false);
    updateSearchHint();
  } catch (err) {
    toast(err.message, 'err');
  }
}

async function saveSettings() {
  const form = qs('#settings-form');
  const payload = {};
  qsa('[name]', form).forEach(function (el) {
    if (el.type === 'checkbox') {
      payload[el.name] = el.checked ? '1' : '0';
    } else if (el.name === 'ai_api_key' || el.name === 'search_api_key') {
      const value = el.value.trim();
      if (value) payload[el.name] = value;
    } else {
      payload[el.name] = el.value;
    }
  });
  try {
    const res = await api('/settings', { method: 'PUT', body: payload });
    toast(res.message || '设置已保存');
    await refreshMeta();
    await loadSettings();
  } catch (err) {
    toast(err.message, 'err');
  }
}

async function testAI() {
  const btn = qs('#btn-test-ai');
  const status = qs('#ai-status');
  btn.disabled = true;
  btn.textContent = '测试中…';
  status.textContent = '';
  const typedKey = qs('#ai-api-key').value.trim();
  try {
    const res = await api('/settings/test-ai', {
      method: 'POST',
      body: {
        provider: qs('#ai-provider').value,
        base_url: qs('#ai-base-url').value.trim(),
        model: qs('#ai-model').value.trim(),
        api_key: typedKey,
      },
    });
    let message = res.message || (res.ok ? '连接成功' : '连接失败');
    if (res.ok && typedKey) message += '。别忘了点右上角「保存设置」';
    status.textContent = message;
    status.style.color = res.ok ? '#047857' : '#b91c1c';
    toast(message, res.ok ? 'ok' : 'err');
  } catch (err) {
    status.textContent = err.message;
    status.style.color = '#b91c1c';
    toast(err.message, 'err');
  } finally {
    btn.disabled = false;
    btn.textContent = '测试连接';
  }
}

async function testSearch() {
  const btn = qs('#btn-test-search');
  const status = qs('#search-status');
  btn.disabled = true;
  btn.textContent = '测试中…';
  status.textContent = '';
  const typedKey = qs('#search-api-key').value.trim();
  try {
    const res = await api('/settings/test-search', {
      method: 'POST',
      body: {
        search_provider: qs('#search-provider').value,
        search_api_key: typedKey,
        search_cx: qs('#search-cx').value.trim(),
      },
    });
    let message = res.message || (res.ok ? '可用' : '不可用');
    if (res.ok && typedKey) message += '。别忘了点右上角「保存设置」';
    status.textContent = message;
    status.style.color = res.ok ? '#047857' : '#b91c1c';
    toast(message, res.ok ? 'ok' : 'err');
  } catch (err) {
    status.textContent = err.message;
    status.style.color = '#b91c1c';
    toast(err.message, 'err');
  } finally {
    btn.disabled = false;
    btn.textContent = '测试搜索';
  }
}

document.addEventListener('DOMContentLoaded', function () {
  const saveBtn = qs('#btn-save-settings');
  if (!saveBtn) return;
  saveBtn.addEventListener('click', saveSettings);
  qs('#btn-test-ai').addEventListener('click', testAI);
  qs('#btn-test-search').addEventListener('click', testSearch);
  qs('#ai-provider').addEventListener('change', function () {
    const preset = (CRM.meta.ai_presets || {})[qs('#ai-provider').value];
    if (preset && preset.base_url) qs('#ai-base-url').value = preset.base_url;
    updateModelOptions(true);
  });
  qs('#search-provider').addEventListener('change', updateSearchHint);

  qs('#btn-clear-ai').addEventListener('click', async function () {
    const ok = await confirmBox('确定清除已保存的 AI Key？', true);
    if (!ok) return;
    try {
      await api('/settings', { method: 'PUT', body: { ai_api_key: '__clear__' } });
      toast('AI Key 已清除');
      await loadSettings();
      await refreshMeta();
    } catch (err) { toast(err.message, 'err'); }
  });
  qs('#btn-clear-search').addEventListener('click', async function () {
    const ok = await confirmBox('确定清除已保存的搜索 Key？', true);
    if (!ok) return;
    try {
      await api('/settings', { method: 'PUT', body: { search_api_key: '__clear__' } });
      toast('搜索 Key 已清除');
      await loadSettings();
      await refreshMeta();
    } catch (err) { toast(err.message, 'err'); }
  });
});
