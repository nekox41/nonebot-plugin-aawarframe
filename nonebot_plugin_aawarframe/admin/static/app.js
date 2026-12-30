'use strict';

const byId = id => document.getElementById(id);
const navigation = [...document.querySelectorAll('nav [data-view]')];
const statusMessage = byId('status-message');
const settingsForm = byId('settings-form');
const subscriptionForm = byId('subscription-form');
let groups = [];
let subscriptions = [];
let configRevision = null;
let prewarmThemeOrder = [];
let currentView = null;
let messageTimer;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function request(path, method = 'GET', payload) {
  const options = { method, cache: 'no-store' };
  if (payload !== undefined) {
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(payload);
  }
  const response = await fetch('api/' + path, options);
  const data = await response.json();
  if (!response.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : '请求失败，请检查输入后重试。');
  }
  return data;
}

function notify(message, error = false) {
  clearTimeout(messageTimer);
  statusMessage.textContent = message;
  statusMessage.classList.toggle('error', error);
  if (!error) messageTimer = setTimeout(() => { statusMessage.textContent = ''; }, 4000);
}

function emptyList(target, message) {
  target.replaceChildren(element('li', message, 'empty'));
}

async function loadDashboard() {
  const [overview, active, config] = await Promise.all([request('overview'), request('subscriptions'), request('config')]);
  applyTheme(config.values.render_theme);
  byId('preview-theme').value = config.values.render_theme;
  updatePreview();
  byId('metric-groups').textContent = overview.groups;
  byId('metric-subscriptions').textContent = active.total;
  byId('metric-ocr').textContent = overview.ocr_running ? '运行中' : '未运行';
  byId('sidebar-version').textContent = overview.version;
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = ['relay', 'lacuna', 'slice'].includes(theme) ? theme : 'lacuna';
}

function updatePreview() {
  const url = 'api/config/render-preview?' + new URLSearchParams({ feature: byId('preview-feature').value, theme: byId('preview-theme').value });
  byId('card-preview').src = url + '&embedded=true';
  byId('preview-link').href = url;
}
byId('preview-feature').addEventListener('change', updatePreview);
byId('preview-theme').addEventListener('change', updatePreview);

const previewFrame = byId('card-preview');
new ResizeObserver(([entry]) => {
  if (!entry.contentRect.width) return;
  const scale = Math.min(1, entry.contentRect.width / previewFrame.offsetWidth);
  previewFrame.style.zoom = scale;
  previewFrame.style.height = Math.min(900, 545 / scale) + 'px';
}).observe(previewFrame.parentElement);

const groupKey = group => JSON.stringify([group.bot_id, group.group_id]);
const groupName = group => group.name || group.group_name || group.number || group.group_id;

function renderGroups() {
  const target = byId('groups-list');
  const query = byId('group-search').value.trim().toLocaleLowerCase();
  const visible = groups.filter(group =>
    [groupName(group), group.group_id].some(value => value.toLocaleLowerCase().includes(query)));
  if (!visible.length) {
    emptyList(target, groups.length ? '没有匹配的群组。' : '还没有发现群组。');
    return;
  }
  target.replaceChildren(...visible.map(group => {
    const row = element('li');
    const info = element('div');
    info.append(element('strong', groupName(group)), element('p', group.subscription_count + ' 项订阅'));
    const actions = element('div', undefined, 'entry-actions');
    actions.append(element('span', group.enabled ? '已启用' : '已停用', group.enabled ? 'enabled' : ''));
    const button = element('button', group.enabled ? '停用' : '启用', 'button');
    button.type = 'button';
    button.setAttribute('aria-label', button.textContent + ' ' + groupName(group));
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        await request('groups', 'PUT', {
          bot_id: group.bot_id, group_id: group.group_id, enabled: !group.enabled
        });
        group.enabled = !group.enabled;
        renderGroups();
        notify(group.enabled ? '群组已启用。' : '群组已停用。');
      } catch (error) {
        notify(error.message, true);
      } finally {
        button.disabled = false;
      }
    });
    actions.append(button);
    row.append(info, actions);
    return row;
  }));
}

async function loadGroups() {
  groups = (await request('groups')).items;
  renderGroups();
}

byId('group-search').addEventListener('input', renderGroups);

function fillGroups(select, entries, placeholder) {
  const selected = select.value;
  const first = new Option(placeholder, '');
  if (select.required) first.disabled = true;
  select.replaceChildren(first, ...entries.map(group => new Option(groupName(group), groupKey(group))));
  select.value = entries.some(group => groupKey(group) === selected) ? selected : '';
}

function renderSubscriptions() {
  const target = byId('subscriptions-list');
  const selected = byId('subscription-filter').value;
  const visible = subscriptions.filter(item => !selected || groupKey(item) === selected);
  if (!visible.length) {
    emptyList(target, '暂无有效订阅。');
    return;
  }
  target.replaceChildren(...visible.map(item => {
    const row = element('li');
    const info = element('div');
    const group = groups.find(group => groupKey(group) === groupKey(item));
    info.append(element('strong', item.label), element('p', [groupName(group || item), item.user_hint, item.read_only ? '旧版记录 · 已停用' : item.status].filter(Boolean).join(' · ')));
    const remove = element('button', '取消订阅', 'button');
    remove.type = 'button';
    remove.addEventListener('click', async () => {
      if (!window.confirm('取消「' + item.label + '」？')) return;
      remove.disabled = true;
      try {
        await request('subscriptions/' + encodeURIComponent(item.id), 'DELETE');
        await loadSubscriptions();
        notify('订阅已取消。');
      } catch (error) {
        notify(error.message, true);
      } finally {
        remove.disabled = false;
      }
    });
    if (item.read_only) row.append(info);
    else row.append(info, remove);
    return row;
  }));
}

async function loadSubscriptions() {
  const [known, active] = await Promise.all([request('groups'), request('subscriptions')]);
  groups = known.items;
  subscriptions = active.items;
  const subscriptionGroups = new Map(subscriptions.map(item => [groupKey(item), item]));
  for (const group of groups) subscriptionGroups.set(groupKey(group), group);
  fillGroups(byId('subscription-filter'), [...subscriptionGroups.values()], '全部群组');
  fillGroups(byId('subscription-group'), groups, groups.length ? '选择群组' : '暂无可选群组');
  subscriptionForm.querySelector('button').disabled = !groups.length;
  renderSubscriptions();
}

byId('subscription-filter').addEventListener('change', renderSubscriptions);
subscriptionForm.addEventListener('submit', async event => {
  event.preventDefault();
  const button = subscriptionForm.querySelector('button');
  button.disabled = true;
  const values = new FormData(subscriptionForm);
  try {
    const [botId, groupId] = JSON.parse(values.get('group'));
    const result = await request('subscriptions', 'POST', {
      bot_id: botId, group_id: groupId, user_id: values.get('user').trim(), rule: values.get('rule').trim()
    });
    subscriptionForm.elements.rule.value = '';
    await loadSubscriptions();
    notify(result.message || '订阅已添加。');
  } catch (error) {
    notify(error.message, true);
  } finally {
    button.disabled = !groups.length;
  }
});

const numericSettings = ['http_timeout', 'render_concurrency', 'riven_passive_threshold', 'riven_passive_cooldown'];

async function loadSettings() {
  const fieldsets = settingsForm.querySelectorAll('fieldset');
  for (const fieldset of fieldsets) fieldset.disabled = true;
  byId('save-settings').disabled = true;
  const config = await request('config');
  const values = config.values;
  configRevision = config.revision;
  for (const field of numericSettings) settingsForm.elements[field].value = values[field];
  settingsForm.elements.riven_passive.checked = values.riven_passive;
  settingsForm.elements.render_theme.value = values.render_theme;
  settingsForm.elements.qq_native_keyboard.checked = values.qq_native_keyboard;
  settingsForm.elements.weekly_prewarm_enabled.checked = values.weekly_prewarm_enabled;
  prewarmThemeOrder = values.weekly_prewarm_themes;
  for (const field of settingsForm.querySelectorAll('input[name="weekly_prewarm_themes"]')) {
    field.checked = prewarmThemeOrder.includes(field.value);
  }
  applyTheme(values.render_theme);
  settingsForm.elements.network_proxy.value = '';
  settingsForm.elements.network_proxy.disabled = false;
  settingsForm.elements.clear_proxy.checked = false;
  byId('current-proxy').textContent = values.network_proxy_configured
    ? '当前代理 ' + values.network_proxy_display : '未配置代理。';
  for (const fieldset of fieldsets) fieldset.disabled = false;
  byId('save-settings').disabled = false;
}

settingsForm.elements.clear_proxy.addEventListener('change', event => {
  settingsForm.elements.network_proxy.disabled = event.target.checked;
});

settingsForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (configRevision === null) return;
  const button = byId('save-settings');
  button.disabled = true;
  const values = new FormData(settingsForm);
  const payload = { revision: configRevision, riven_passive: values.has('riven_passive'), render_theme: values.get('render_theme'), qq_native_keyboard: values.has('qq_native_keyboard') };
  payload.weekly_prewarm_enabled = values.has('weekly_prewarm_enabled');
  const selectedThemes = values.getAll('weekly_prewarm_themes');
  payload.weekly_prewarm_themes = [
    ...prewarmThemeOrder.filter(theme => selectedThemes.includes(theme)),
    ...selectedThemes.filter(theme => !prewarmThemeOrder.includes(theme)),
  ];
  for (const field of numericSettings) payload[field] = Number(values.get(field));
  const proxy = values.get('network_proxy')?.trim();
  if (values.has('clear_proxy')) payload.network_proxy = '';
  else if (proxy) payload.network_proxy = proxy;

  try {
    const result = await request('config', 'PUT', payload);
    configRevision = result.revision;
    await loadSettings();
    notify(result.restart_required.length ? '设置已保存，部分参数将在重启后生效。' : '设置已保存。');
  } catch (error) {
    notify(error.message, true);
  } finally {
    button.disabled = false;
  }
});

const loaders = { dashboard: loadDashboard, groups: loadGroups, subscriptions: loadSubscriptions, settings: loadSettings };

async function loadView(view) {
  try {
    await loaders[view]();
  } catch (error) {
    if (view === currentView) notify(error.message, true);
  }
}

function navigate() {
  const hash = location.hash.slice(1);
  const view = Object.hasOwn(loaders, hash) ? hash : 'dashboard';
  if (view === currentView) return;
  currentView = view;
  notify('');
  for (const link of navigation) {
    const active = link.dataset.view === view;
    byId(link.dataset.view + '-view').hidden = !active;
    if (active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  loadView(view);
}

for (const button of document.querySelectorAll('[data-refresh]')) {
  button.addEventListener('click', async () => {
    button.disabled = true;
    await loadView(button.dataset.refresh);
    button.disabled = false;
  });
}
window.addEventListener('hashchange', navigate);
navigate();
