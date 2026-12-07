'use strict';

const $ = id => document.getElementById(id);
const node = (tag, text, className) => {
  const element = document.createElement(tag);
  if (text !== undefined && text !== null) element.textContent = String(text);
  if (className) element.className = className;
  return element;
};

let selectedItem = null;
let aliases = [];
let searchTimer = null;
let searchVersion = 0;
let pendingDelete = null;
let previewItems = [];
let selectedPreview = null;
let htmlOptions = [];
let editorFiles = [];
let selectedFile = null;
let controlState = null;
let editorRevision = '';
let editorOriginal = '';
let toastTimer = null;

function toast(message) {
  const target = $('toast');
  target.textContent = message;
  target.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => target.classList.remove('show'), 2600);
}

async function api(path, method = 'GET', body) {
  const headers = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch('api/' + path, {
    method, headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: 'no-store'
  });
  let data = {};
  try { data = await response.json(); } catch (_) { /* keep a useful fallback */ }
  if (!response.ok) {
    const error = new Error(typeof data.detail === 'string' ? data.detail : '操作未成功，请重试。');
    error.status = response.status;
    throw error;
  }
  return data;
}

function showError(id, error) {
  $(id).textContent = error && error.message ? error.message : String(error);
}

function formatDuration(seconds) {
  const value = Number(seconds);
  if (!Number.isFinite(value) || value <= 0) return '—';
  return value < 1 ? (value * 1000).toFixed(0) + ' ms' : value.toFixed(2) + ' s';
}

function openView(view) {
  for (const section of document.querySelectorAll('.page-view')) {
    section.hidden = section.id !== view + '-view';
  }
  for (const button of document.querySelectorAll('[data-view]')) {
    button.classList.toggle('active', button.dataset.view === view);
  }
  if (view === 'dashboard') loadDashboard();
  if (view === 'groups') loadGroups();
  if (view === 'settings') loadSettings();
  if (view === 'ocr') loadOCR();
  if (view === 'updates') loadUpdates();
  if (view === 'aliases') loadAliases();
  if (view === 'arbitration') loadArbitration();
  if (view === 'previews') loadPreviews();
}

function enter() {
  $('console').hidden = false;
  openView('dashboard');
}

enter();

for (const button of document.querySelectorAll('[data-view]')) {
  button.addEventListener('click', () => openView(button.dataset.view));
}

/* Runtime settings */
const configFields = {
  'cfg-http-timeout': 'http_timeout',
  'cfg-network-proxy': 'network_proxy',
  'cfg-render-concurrency': 'render_concurrency',
  'cfg-riven-passive': 'riven_passive',
  'cfg-riven-threshold': 'riven_passive_threshold',
  'cfg-riven-cooldown': 'riven_passive_cooldown',
};
async function loadSubscriptions() {
  try {
    const data = await api('subscriptions');
    const body = $('subscription-list'); body.replaceChildren();
    for (const item of data.items) {
      const row = node('tr');
      row.append(node('td', item.group_id), node('td', item.user_id),
        node('td', item.kind), node('td', item.label),
        node('td', new Date(item.created_at).toLocaleString()));
      const action = node('td');
      const remove = node('button', '取消', 'button subtle');
      remove.type = 'button';
      remove.onclick = async () => {
        remove.disabled = true;
        try { await api('subscriptions', 'DELETE', {subscription_id:item.id}); await loadSubscriptions(); toast('订阅已取消'); }
        catch (error) { showError('subscriptions-error', error); remove.disabled = false; }
      };
      action.append(remove); row.append(action); body.append(row);
    }
    if (!data.items.length) { const row=node('tr'),cell=node('td','暂无订阅记录','empty');cell.colSpan=6;row.append(cell);body.append(row); }
    $('subscriptions-error').textContent = '';
  } catch (error) { showError('subscriptions-error', error); }
}
$('refresh-subscriptions').addEventListener('click', loadSubscriptions);

async function loadControl() {
  const data = await api('control');
  controlState = data;
  const list = $('command-list');
  list.replaceChildren();
  for (const command of data.settings.commands) {
    const row = node('div', undefined, 'command-setting-row');
    const enabled = node('input'); enabled.type = 'checkbox'; enabled.checked = command.enabled;
    enabled.dataset.field = 'enabled';
    const toggle = node('label', undefined, 'command-enabled'); toggle.append(enabled, document.createTextNode('启用'));
    const name = node('input'); name.value = command.name; name.maxLength = 40; name.dataset.field = 'name'; name.setAttribute('aria-label', command.feature + ' 命令名称');
    const aliases = node('input'); aliases.value = (command.aliases || []).join(', '); aliases.dataset.field = 'aliases'; aliases.setAttribute('aria-label', command.feature + ' 命令别名');
    const prefix = node('select'); prefix.dataset.field = 'prefix';
    for (const value of ['nonebot', 'optional', 'none']) { const option = node('option', value); option.value = value; prefix.append(option); }
    prefix.value = command.prefix;
    row.dataset.feature = command.feature;
    row.append(toggle, node('code', command.feature), name, aliases, prefix);
    list.append(row);
  }
}
async function saveControl() {
  if (!controlState) return;
  const settings = structuredClone(controlState.settings);
  settings.commands = settings.commands.map(command => {
    const row = [...$('command-list').children].find(x => x.dataset.feature === command.feature);
    if (!row) return command;
    const value = field => row.querySelector('[data-field="' + field + '"]');
    return {...command, enabled:value('enabled').checked, name:value('name').value.trim(),
      aliases:value('aliases').value.split(',').map(x=>x.trim()).filter(Boolean), prefix:value('prefix').value};
  });
  const button = $('save-control'); button.disabled = true;
  try {
    const result = await api('control', 'PUT', {revision:controlState.revision, settings});
    controlState.settings = settings; controlState.revision = result.revision;
    $('control-error').textContent = ''; toast('命令配置已保存');
  } catch (error) { showError('control-error', error); }
  finally { button.disabled = false; }
}
$('save-control').addEventListener('click', saveControl);

async function loadSettings() {
  try {
    const [data] = await Promise.all([api('config'), loadControl(), loadSubscriptions()]);
    $('cfg-data-dir').value = data.values.data_dir || '';
    for (const [id, key] of Object.entries(configFields)) {
      const field = $(id), value = data.values[key];
      if (field.type === 'checkbox') field.checked = Boolean(value);
      else field.value = value ?? '';
    }
    $('settings-status').textContent = '配置已加载';
    $('settings-error').textContent = '';
  } catch (error) { showError('settings-error', error); }
}
$('settings-form').addEventListener('submit', async event => {
  event.preventDefault();
  const payload = {};
  for (const [id, key] of Object.entries(configFields)) {
    const field = $(id);
    payload[key] = field.type === 'checkbox' ? field.checked :
      field.type === 'number' ? Number(field.value) : field.value;
  }
  const button = $('save-settings');
  button.disabled = true;
  try {
    const result = await api('config', 'PUT', payload);
    const restart = result.restart_required || [];
    $('settings-status').textContent = restart.length
      ? '已保存；部分设置需要重启后生效'
      : '已保存并立即生效';
    $('settings-error').textContent = '';
    toast(restart.length ? '设置已保存，部分设置需要重启' : '设置已保存');
  } catch (error) { showError('settings-error', error); }
  finally { button.disabled = false; }
});

/* Dashboard */
async function loadDashboard() {
  try { const d = await api('overview'); $('group-count').textContent=d.groups; $('plugin-version').textContent=d.version; $('ocr-state').textContent=d.ocr_running?'运行中':'未启动'; $('dashboard-error').textContent=''; } catch(e){showError('dashboard-error',e);}
}
let qqGroups=[];
async function loadGroups(){try{qqGroups=(await api('groups')).items; drawGroups(); $('groups-error').textContent='';}catch(e){showError('groups-error',e);}}
function drawGroups(){
  const q=$('group-search').value.trim().toLocaleLowerCase();
  const body=$('group-list');body.replaceChildren();
  for(const g of qqGroups.filter(g=>(g.name||'').toLocaleLowerCase().includes(q)||(g.number||'').includes(q))){
    const tr=node('tr'), identity=node('td'), action=node('td');
    const avatar=node('span',undefined,'group-avatar');
    if(g.avatar){
      const img=node('img');img.src=g.avatar;img.alt='';img.loading='lazy';
      img.onerror=()=>{img.remove();avatar.textContent=(g.name||'群').slice(0,1);};
      avatar.append(img);
    }else avatar.textContent=(g.name||'群').slice(0,1);
    const details=node('div',undefined,'group-identity');
    details.append(node('strong',g.name||'群名称暂不可用'));
    if(g.number) details.append(node('small','群号：'+g.number));
    identity.classList.add('group-identity-cell');identity.append(avatar,details);
    const b=node('button',undefined,'group-switch');b.type='button';b.setAttribute('role','switch');b.setAttribute('aria-label',(g.name||'QQ群')+' 群消息');b.setAttribute('aria-checked',String(g.enabled));
    b.onclick=async()=>{b.disabled=true;try{await api('groups','PUT',{bot_id:g.bot_id,group_id:g.group_id,enabled:!g.enabled});g.enabled=!g.enabled;b.setAttribute('aria-checked',String(g.enabled));toast('已保存');}catch(e){showError('groups-error',e);}finally{b.disabled=false;}};
    action.append(b);tr.append(identity,action);body.append(tr);
  }
  if(!body.children.length){const tr=node('tr'),td=node('td','暂无群组','empty');td.colSpan=2;tr.append(td);body.append(tr);}
}
$('group-search').addEventListener('input',drawGroups);
async function loadOCR() {
  try {
    const data = await api('ocr/status');
    const rows = [
      node('p', '运行状态：' + (data.ocr_running ? '运行中' : '未启动')),
      node('p', 'Python 解释器：' + (data.ocr_interpreter_available ? '可用' : '不可用或检查超时')),
      node('p', '依赖状态：' + (data.ocr_dependencies
        ? (Object.values(data.ocr_dependencies).every(Boolean) ? '完整' : '存在缺失')
        : '无法检查')),
    ];
    for (const [name, available] of Object.entries(data.ocr_dependencies || {})) {
      rows.push(node('p', name + ' · ' + (available ? '已安装' : '缺失')));
    }
    for (const model of data.models) {
      rows.push(node('p', model.name + ' · ' + (model.exists ? '文件就绪' : '缺失')));
    }
    $('ocr-files').replaceChildren(...rows);
  } catch (error) { showError('ocr-error', error); }
}
async function loadUpdates() {
  const button = $('check-updates');
  button.disabled = true;
  $('updates-error').textContent = '';
  $('update-status').textContent = '正在检查 GitHub 最新 Release…';
  try {
    const data = await api('updates');
    $('installed-version').textContent = data.installed_version;
    $('latest-version').textContent = data.latest_version || '暂无正式 Release';
    $('update-status').textContent = data.update_available === true
      ? '发现新版本，建议查看更新说明。'
      : data.update_available === false
        ? '当前已是最新版本。'
        : '无法自动比较版本，请查看 Release 页面。';
    $('release-published').textContent = data.published_at
      ? '发布时间：' + new Date(data.published_at).toLocaleString()
      : '';
    $('release-link').href = data.release_url || 'https://github.com/nekox41/nonebot-plugin-aawarframe/releases';
    $('release-notes').textContent = data.release_notes || '';
  } catch (error) {
    $('update-status').textContent = '版本检查失败。';
    showError('updates-error', error);
  } finally {
    button.disabled = false;
  }
}
$('check-updates').addEventListener('click', loadUpdates);
$('refresh-dashboard').addEventListener('click', loadDashboard);

/* Resource aliases */
function describeItem(item) {
  const box = node('div');
  box.append(node('strong', item.name));
  box.append(node('p', item.name_en || item.id));
  return box;
}
function tradeBadge(item) {
  return node('span', item.tradable ? '可交易' : '游戏物品', item.tradable ? 'badge trade' : 'badge');
}
function chooseItem(item) {
  selectedItem = item;
  $('item-results').replaceChildren();
  $('selected-item').replaceChildren(describeItem(item), tradeBadge(item));
  $('selected-item').hidden = false;
  $('add-alias').disabled = false;
  $('form-message').textContent = '已选定物品，保存后立即生效。';
}
async function findItems() {
  const version = ++searchVersion;
  const query = $('item-query').value.trim();
  selectedItem = null;
  $('selected-item').hidden = true;
  $('add-alias').disabled = true;
  $('item-results').replaceChildren();
  $('form-error').textContent = '';
  if (!query) return;
  try {
    const data = await api('items?' + new URLSearchParams({ q: query }));
    if (version !== searchVersion) return;
    for (const item of data.items || []) {
      const button = node('button', undefined, 'item-option');
      button.type = 'button';
      button.append(describeItem(item), tradeBadge(item));
      button.addEventListener('click', () => chooseItem(item));
      $('item-results').append(button);
    }
    if (!data.items || !data.items.length) {
      $('item-results').append(node('p', '未找到物品，请换一个名称搜索。', 'empty'));
    }
  } catch (error) {
    if (version === searchVersion) showError('form-error', error);
  }
}
$('item-query').addEventListener('input', () => {
  searchVersion++;
  selectedItem = null;
  $('selected-item').hidden = true;
  $('add-alias').disabled = true;
  $('item-results').replaceChildren();
  clearTimeout(searchTimer);
  searchTimer = setTimeout(findItems, 250);
});
function drawAliases() {
  const key = $('alias-filter').value.trim().toLocaleLowerCase();
  const rows = aliases.filter(item =>
    [item.alias, item.name, item.name_en].join(' ').toLocaleLowerCase().includes(key)
  );
  $('alias-count').textContent = aliases.length + ' 个别名';
  $('alias-total').textContent = aliases.length + ' 条';
  const list = $('alias-list');
  list.replaceChildren();
  for (const entry of rows) {
    const row = node('div', undefined, 'alias-row');
    const info = node('div');
    info.append(node('strong', entry.alias));
    info.append(node('p', entry.name + (entry.name_en ? ' · ' + entry.name_en : '')));
    const remove = node('button', '删除', 'text-button');
    remove.type = 'button';
    remove.addEventListener('click', () => {
      pendingDelete = entry;
      $('delete-message').textContent = '确定删除“' + entry.alias + '”与“' + entry.name + '”的对应关系？';
      $('delete-dialog').showModal();
    });
    row.append(info, remove);
    list.append(row);
  }
  if (!rows.length) {
    list.append(node('p', aliases.length ? '没有符合筛选条件的别名。' : '还没有别名，从左侧添加第一个吧。', 'empty'));
  }
}
async function loadAliases() {
  $('list-error').textContent = '';
  try {
    aliases = (await api('aliases')).items || [];
    drawAliases();
  } catch (error) {
    showError('list-error', error);
  }
}
$('alias-filter').addEventListener('input', drawAliases);
$('alias-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (!selectedItem) return;
  const button = $('add-alias');
  button.disabled = true;
  $('form-error').textContent = '';
  try {
    await api('aliases', 'POST', { item_id: selectedItem.id, alias: $('alias-name').value.trim() });
    $('alias-name').value = '';
    $('form-message').textContent = '别名已添加并立即生效。';
    toast('别名已保存。');
    await loadAliases();
  } catch (error) {
    showError('form-error', error);
  } finally {
    button.disabled = !selectedItem;
  }
});
$('delete-cancel').addEventListener('click', () => $('delete-dialog').close());
$('delete-confirm').addEventListener('click', async () => {
  if (!pendingDelete) return;
  const button = $('delete-confirm');
  button.disabled = true;
  $('list-error').textContent = '';
  try {
    await api('aliases', 'DELETE', { item_id: pendingDelete.item_id, alias: pendingDelete.alias });
    $('delete-dialog').close();
    toast('别名已删除。');
    await loadAliases();
  } catch (error) {
    showError('list-error', error);
    $('delete-dialog').close();
  } finally {
    button.disabled = false;
    pendingDelete = null;
  }
});

/* Arbitration */
let arbitrationNodes = [];
async function loadArbitration() {
  $('arbitration-error').textContent = '';
  try {
    arbitrationNodes = (await api('arbitration/nodes')).items || [];
    $('arbitration-count').textContent = arbitrationNodes.length + ' 个节点';
    drawArbitration();
  } catch (error) {
    showError('arbitration-error', error);
  }
}
function drawArbitration() {
  const list = $('arbitration-list');
  list.replaceChildren();
  const key = $('arbitration-filter').value.trim().toLocaleLowerCase();
  const rows = arbitrationNodes.filter(item =>
    [item.id, item.name, item.systemName, item.missionName, item.factionName,
      item.arbitration.grade, item.arbitration.vitus_per_minute].join(' ').toLocaleLowerCase().includes(key)
  );
  for (const item of rows) {
    const row = node('form', undefined, 'arbitration-edit');
    row.dataset.node = item.id;
    const info = node('div');
    info.append(node('strong', item.name + ' / ' + item.systemName));
    info.append(node('p', item.missionName + ' · ' + item.factionName));
    row.append(info);
    const grade = node('select');
    grade.setAttribute('aria-label', item.name + '评级');
    for (const value of ['S', 'A', 'B', 'C', 'D', 'F']) {
      const option = node('option', value); option.value = value; grade.append(option);
    }
    grade.value = item.arbitration.grade;
    const vitus = node('input');
    vitus.type = 'number'; vitus.min = '0'; vitus.step = 'any'; vitus.required = true;
    vitus.value = item.arbitration.vitus_per_minute;
    vitus.setAttribute('aria-label', item.name + '每分钟生息精华');
    const save = node('button', '保存', 'button primary'); save.type = 'submit';
    row.append(grade, vitus, save);
    row.addEventListener('submit', async event => {
      event.preventDefault();
      save.disabled = true;
      $('arbitration-error').textContent = '';
      try {
        const value = Number(vitus.value);
        if (!Number.isFinite(value) || value < 0) throw new Error('掉落数量应为大于等于 0 的数值');
        await api('arbitration/nodes', 'PUT', { node_id: item.id, grade: grade.value, vitus_per_minute: value });
        item.arbitration = { grade: grade.value, vitus_per_minute: value };
        save.textContent = '已保存';
        toast(item.name + ' 的仲裁数据已更新。');
      } catch (error) {
        showError('arbitration-error', error);
      } finally {
        save.disabled = false;
      }
    });
    list.append(row);
  }
  if (!rows.length) list.append(node('p', '没有符合条件的仲裁节点。', 'empty'));
}
$('arbitration-filter').addEventListener('input', drawArbitration);

function fillSelect(select, options, selectedValue) {
  select.replaceChildren();
  for (const item of options || []) {
    const option = document.createElement('option');
    option.value = item.id;
    option.textContent = item.title || item.id;
    option.selected = item.id === selectedValue;
    select.append(option);
  }
  if (selectedValue && !(options || []).some(item => item.id === selectedValue)) {
    const option = document.createElement('option');
    option.value = selectedValue;
    option.textContent = selectedValue.split('/').pop();
    option.selected = true;
    select.append(option);
  }
}

/* Feature-scoped live preview and inline template editing. */
let featureTemplateRevision = null;
function drawPreviewList() {
  const key = $('preview-filter').value.trim().toLocaleLowerCase();
  const list = $('preview-list');
  list.replaceChildren();
  const rows = previewItems.filter(item => item.title.toLocaleLowerCase().includes(key));
  for (const item of rows) {
    const button = node('button', undefined, 'preview-option' + (selectedPreview && selectedPreview.id === item.id ? ' active' : ''));
    button.type = 'button';
    button.append(node('strong', item.title));
    button.addEventListener('click', () => selectPreview(item.id));
    list.append(button);
  }
  if (!rows.length) list.append(node('p', '没有匹配的功能。', 'empty'));
}
async function loadPreviews() {
  $('preview-error').textContent = '';
  try {
    const data = await api('previews');
    previewItems = data.items || [];
    $('preview-count').textContent = previewItems.length + ' 项';
    drawPreviewList();
    const current = selectedPreview && previewItems.find(item => item.id === selectedPreview.id);
    if (current) await selectPreview(current.id);
    else if (previewItems.length) await selectPreview(previewItems[0].id);
  } catch (error) { showError('preview-error', error); }
}
async function renderPreview(id) {
  $('preview-error').textContent = '';
  try {
    const result = await api('previews', 'POST', { template: id });
    $('preview-image').src = 'data:' + (result.media_type || 'image/webp') + ';base64,' + result.images[0];
    $('preview-image').hidden = false;
    $('preview-image-wrap').querySelector('.preview-placeholder').hidden = true;
    $('preview-data-meta').textContent = result.data_source || '优先使用 data/render-data 中的真实数据；没有采集数据时使用内置样例。';
  } catch (error) { showError('preview-error', error); }
}
async function loadFeatureTemplate() {
  if (!selectedPreview) return;
  const name = ($('preview-template-select').value || selectedPreview.id + '/default.html').split('/').pop();
  try {
    const result = await api('previews/template?' + new URLSearchParams({feature:selectedPreview.id,template:name}));
    $('feature-template-content').value = result.content;
    featureTemplateRevision = result.revision;
    await api('previews/selection', 'PUT', {
      feature: selectedPreview.id,
      html_template: selectedPreview.id + '/' + name
    });
    selectedPreview.selected_template = selectedPreview.id + '/' + name;
    $('preview-template-status').textContent = result.overridden ? '使用数据目录中的自定义模板。' : '当前为内置模板；保存后会在数据目录创建覆盖版本。';
    await renderPreview(selectedPreview.id);
  } catch (error) { showError('preview-error', error); }
}
async function selectPreview(id) {
  selectedPreview = previewItems.find(item => item.id === id) || null;
  if (!selectedPreview) return;
  drawPreviewList();
  $('preview-title').textContent = selectedPreview.title;
  $('preview-description').textContent = selectedPreview.description || '';
  fillSelect($('preview-template-select'), selectedPreview.templates || [], selectedPreview.selected_template || selectedPreview.id + '/default.html');
  $('preview-image').hidden = true;
  $('preview-image-wrap').querySelector('.preview-placeholder').hidden = false;
  await loadFeatureTemplate();
  await renderPreview(id);
}
async function saveFeatureTemplate() {
  if (!selectedPreview) return;
  const button = $('save-feature-template');
  button.disabled = true;
  try {
    await api('previews/template', 'PUT', {
      feature: selectedPreview.id,
      template: $('preview-template-select').value.split('/').pop(),
      content: $('feature-template-content').value,
      revision: featureTemplateRevision
    });
    toast('模板已保存。');
    await loadPreviews();
    await renderPreview(selectedPreview.id);
    await loadFeatureTemplate();
  } catch (error) { showError('preview-error', error); }
  finally { button.disabled = false; }
}
async function createFeatureTemplate() {
  if (!selectedPreview) return;
  const name = window.prompt('输入新模板文件名（无需 .html）：');
  if (!name) return;
  const filename = name.trim().replace(/[^\\w-]+/g, '-').toLowerCase() + '.html';
  try {
    const content = $('feature-template-content').value;
    const result = await api('previews/template', 'POST', {
      feature: selectedPreview.id, template: filename, content
    });
    await loadPreviews();
    const full = selectedPreview.id + '/' + filename;
    fillSelect($('preview-template-select'), selectedPreview.templates || [], full);
    await loadFeatureTemplate();
    toast('已在当前功能目录创建模板。');
  } catch (error) { showError('preview-error', error); }
}
async function captureLivePreviewData() {
  const button = $('capture-live-previews');
  button.disabled = true;
  button.textContent = '正在获取真实数据…';
  try {
    const result = await api('previews/capture', 'POST', {});
    $('preview-data-meta').textContent = '已写入 ' + result.directory + '；成功 ' + result.success + '，失败 ' + result.errors + '，跳过 ' + result.skipped + '。';
    toast('真实功能数据已保存为 JSON。');
    await renderPreview(selectedPreview && selectedPreview.id || previewItems[0].id);
  } catch (error) { showError('preview-error', error); }
  finally { button.disabled = false; button.textContent = '获取真实数据'; }
}
$('capture-live-previews').addEventListener('click', captureLivePreviewData);
$('preview-filter').addEventListener('input', drawPreviewList);
$('preview-template-select').addEventListener('change', loadFeatureTemplate);
$('save-feature-template').addEventListener('click', saveFeatureTemplate);
$('new-feature-template').addEventListener('click', createFeatureTemplate);

