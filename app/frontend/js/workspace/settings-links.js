import { gotoEntry } from '../goto.js';
import { getSub } from '../navstate.js';
import { store } from '../store.js';

const destinations = {
  engines: ['models', 1, 'models', '模型引擎'],
  agents: ['agents', 1, 'agents', '智能体配置'],
  storage: ['models', 5, 'sub-queue', '存储管理'],
  monitor: ['monitor', undefined, 'sub-pulse', '运行监控'],
};
const targets = { ...destinations,
  policies: ['models', 2],
  workers: ['models', 3],
};
function allowed(to) {
  return to === 'monitor' || (store.can('system:config') && (to !== 'agents' || store.can('project:read')));
}

export function settingsLinks() {
  return `<nav id="ss-links" class="ss-links" aria-label="关联工作区">${Object.entries(destinations)
    .filter(([to]) => allowed(to)).map(([to, [, , icon, title]]) =>
      `<button type="button" class="btn sm" data-settings-to="${to}">
        <svg aria-hidden="true"><use href="#ic-${icon}"/></svg>${title}</button>`).join('')}</nav>`;
}

// 仅在本次跳转目标显示，切换账号、项目或二级页后失效。监控页有自己的来源导航。
let back;
export function bindSettingsLinks(root, signal, source) {
  const owner = store.user;
  const project = store.currentId;
  root.addEventListener('click', event => {
    const button = event.target.closest('[data-settings-to]');
    const to = button?.dataset.settingsTo;
    if (!button?.isConnected || button.disabled || button.closest('[hidden]') || !(to in targets)
        || store.user !== owner || project !== store.currentId || !allowed(to)) return;
    const [module, sub] = targets[to];
    const configLog = !!root.querySelector('.ss-history [data-ss-source=config][aria-pressed=true]');
    gotoEntry({ module, sub, onEnter: () => {
      if (to !== 'monitor') back = { owner, project, module, sub, to, source, configLog };
    } });
  }, { signal });

}

export function mountSettingsReturn(root, id) {
  const ref = back;
  if (!ref) return;
  const current = () => ref === back && ref.owner === store.user && ref.project === store.currentId
    && ref.module === id && getSub(id) === ref.sub && allowed(ref.to);
  if (!current()) {
    if (id === 'system-config' && ref.configLog && ref.owner === store.user && ref.project === store.currentId) {
      const history = root.querySelector('.ss-history');
      if (history) history.dataset.ssLog = 'config';
    }
    back = undefined;
    return;
  }
  const head = root.querySelector('.page-head .right') || root.querySelector('.page-head');
  if (!head || head.querySelector('[data-back-settings]')) return;
  const button = document.createElement('button');
  button.className = 'btn sm';
  button.type = 'button';
  button.dataset.backSettings = ref.source;
  button.textContent = '返回系统设置';
  button.onclick = () => {
    if (button.isConnected && current()) gotoEntry({ module: 'system-config', sub: ref.source });
  };
  head.append(button);
}
